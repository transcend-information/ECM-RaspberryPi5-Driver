#!/usr/bin/env python3
"""Plan camera boot configuration and apply a backed-up file transaction.

No driver loads, reboots, depmod, ldconfig or package manager actions occur here.
Explicit allowed_roots is intended for callers' isolated fixture tests only.
"""
import hashlib
import errno
import json
import os
from pathlib import Path
from .official_runtime import TUNING, GC_IPA, GC_TUNING
import re
import stat
import tempfile
import time


OVERLAYS = {"gc2093", "gc2093-396-test", "gc2093-396", "gc2093-660", "imx675",
            "gc2093_transcend", "imx675_transcend", "gc2093-ecm100-660", "gc2093-ecm100-linear4"}
BEGIN = "# BEGIN Transcend ECM managed camera"
END = "# END Transcend ECM managed camera"
OLD_BEGIN = "# BEGIN camera-installer managed camera"
OLD_END = "# END camera-installer managed camera"
DEFAULT_ROOTS = ("/boot", "/lib/modules", "/usr/lib/modules", "/usr/local/lib",
                 "/usr/local/libexec", "/usr/local/share/libcamera",
                 "/etc/depmod.d", "/etc/modprobe.d", "/etc/ld.so.conf.d", "/var/lib/transcend-ecm",
                 "/var/lib/transcend-ecm-prepared", TUNING, GC_IPA, GC_TUNING)


class TransactionError(RuntimeError):
    def __init__(self, message, backup_path):
        super().__init__(message)
        self.backup_path = str(backup_path)


def _inside(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _absolute(value):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Expected absolute path without '..': " + str(value))
    return path


def _check_parents(path, permit_lib_alias=False):
    for parent in reversed(path.parents):
        if parent.is_symlink():
            if permit_lib_alias and str(parent) == "/lib" and parent.resolve() == Path("/usr/lib"):
                continue
            raise ValueError("Symlink parent is not allowed: " + str(parent))
        if parent.exists() and not parent.is_dir():
            raise ValueError("Non-directory parent: " + str(parent))


def plan_config(config_path, overlay_name):
    """Return complete replacement text for affected config/include files.

    Examine every include and section (including currently inactive sections),
    because boot conditions can change. Only the two supported sensor families
    and camera_auto_detect are changed. cam0/cam1 parameters are carried forward;
    ambiguous connectors require an explicit configuration correction first.
    """
    if overlay_name not in OVERLAYS:
        raise ValueError("Unsupported overlay: " + overlay_name)
    config = _absolute(config_path)
    _check_parents(config)
    root = config.parent.resolve()
    texts, notes, connectors = {}, [], set()
    visiting = set()

    def visit(path):
        if path in visiting:
            raise ValueError("Config include cycle: " + str(path))
        if path in texts:
            return
        _check_parents(path)
        if path.is_symlink() or not path.is_file() or not _inside(path.resolve(), root):
            raise ValueError("Unsafe or missing boot config/include: " + str(path))
        visiting.add(path)
        with path.open("r", encoding="utf-8", newline="") as stream:
            raw = stream.read()
        lines = raw.splitlines(keepends=True)
        output, managed = [], False
        for number, line in enumerate(lines, 1):
            stripped = line.strip()
            if stripped in (BEGIN, OLD_BEGIN):
                if managed or path != config:
                    raise ValueError("Unexpected managed block in " + str(path))
                managed = True
                continue
            if stripped in (END, OLD_END):
                if not managed:
                    raise ValueError("Unmatched managed block end in " + str(path))
                managed = False
                continue
            active = stripped.split("#", 1)[0].strip()
            prefix = re.fullmatch(r"(overlay_prefix|os_prefix)\s*=\s*(.*)", active)
            if prefix:
                key, value = prefix.groups()
                if (key == "overlay_prefix" and value not in ("overlays/", "overlays")) or (key == "os_prefix" and value):
                    raise ValueError("Custom boot prefix requires explicit deployment support at %s:%d: %s" %
                                     (path, number, active))
            include = re.fullmatch(r"include\s+(.+)", active)
            if include:
                include_name = Path(include.group(1).strip())
                if include_name.is_absolute() or ".." in include_name.parts:
                    raise ValueError("Include must stay beneath boot directory: " + active)
                visit(root / include_name)
            sensor = re.fullmatch(r"dtoverlay\s*=\s*([^,\s]+)\s*(.*)", active)
            changes = False
            if sensor:
                name, params = sensor.groups()
                if name.rsplit("/", 1)[-1].lower().startswith(("gc2093", "imx675")):
                    if name not in OVERLAYS:
                        raise ValueError("Unknown sensor overlay at %s:%d: %s" % (path, number, name))
                    external = {"gc2093-ecm100-660": "33522350d564c2d3ff003817d737adf7b76e4a5c9861f127f78448383ba0edd2",
                                "gc2093-ecm100-linear4": "0e3fc0c96be8806314d82641bfcb32fc84c235efd308883ddb561bc9432ac024"}
                    if name in external:
                        dtbo = root / "overlays" / (name + ".dtbo")
                        _check_parents(dtbo)
                        if dtbo.is_symlink() or not dtbo.is_file() or hashlib.sha256(dtbo.read_bytes()).hexdigest() != external[name]:
                            raise ValueError("External camera overlay identity unverified: " + str(dtbo))
                    tokens = [p.strip() for p in params.lstrip(",").split(",") if p.strip()]
                    for token in tokens:
                        raise ValueError("Camera overlay parameters require a validated profile at %s:%d: %s" %
                                         (path, number, token))
                    changes = True
                elif name.lower().startswith(("imx", "ov", "gc", "arducam", "camera", "tc358")):
                    raise ValueError("Other camera overlay requires explicit review at %s:%d: %s" %
                                     (path, number, name))
            if re.fullmatch(r"camera_auto_detect\s*=.*", active):
                changes = True
            if managed:
                if active and active != "[all]" and not changes:
                    raise ValueError("Unexpected setting in managed camera block: " + active)
                continue
            if changes:
                output.append("# Transcend ECM replaced: " + line.rstrip("\r\n") + "\n")
            else:
                output.append(line)
        if managed:
            raise ValueError("Unterminated managed block in " + str(path))
        visiting.remove(path)
        texts[path] = (raw, "".join(output))

    visit(config)
    if len(connectors) > 1:
        raise ValueError("Conflicting camera connector parameters: " + ", ".join(sorted(connectors)))
    suffix = "," + next(iter(connectors)) if connectors else ""
    raw, changed = texts[config]
    changed = changed.rstrip("\r\n") + "\n\n" + "\n".join([
        BEGIN, "[all]", "camera_auto_detect=0", "dtoverlay=" + overlay_name + suffix, END, ""])
    texts[config] = (raw, changed)
    return {"files": [{"target": str(path), "content": content}
                      for path, (old, content) in texts.items() if old != content],
            "configuration_files": [{"target": str(path), "sha256": _sha(content.encode("utf-8"))}
                                    for path, (_, content) in texts.items()],
            "notes": notes}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _policy(allowed_roots):
    fixture = allowed_roots is not None
    if not fixture and (not hasattr(os, "geteuid") or os.geteuid() != 0):
        raise PermissionError("System deployment requires root")
    roots = tuple(_absolute(p) for p in (allowed_roots if fixture else DEFAULT_ROOTS))
    if not roots:
        raise ValueError("No allowed target roots")
    return roots, fixture


def _target(value, roots, fixture):
    path = _absolute(value)
    _check_parents(path, permit_lib_alias=not fixture)
    # The PiSP directory belongs to libcamera. Authorize only our one tuning file.
    if not any((path == root if root.name in {Path(p).name for p in (TUNING, GC_IPA, GC_TUNING)}
                else path != root and _inside(path, root)) for root in roots):
        raise ValueError("Target is outside allowed deployment directories: " + str(path))
    resolved = path.parent.resolve() / path.name
    if not any(_inside(resolved, root.resolve()) for root in roots):
        raise ValueError("Target parent escapes allowed directories: " + str(path))
    if path.exists() and not path.is_file() and not path.is_symlink():
        raise ValueError("Target is not a regular file or symlink: " + str(path))
    return path


def _link(value, path, roots):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Invalid symlink target")
    link = Path(value)
    resolved = (link if link.is_absolute() else path.parent / link).resolve()
    if not any(_inside(resolved, root.resolve()) for root in roots):
        raise ValueError("Symlink target escapes deployment directories: " + value)
    return value


def _secure(path, fixture):
    _check_parents(path)
    if path.is_symlink():
        raise ValueError("Backup/manifest must not be a symlink: " + str(path))
    if not fixture:
        for item in (path, *path.parents):
            info = item.stat()
            if info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o022:
                raise PermissionError("Backup path must be root-owned and not writable by others: " + str(item))


def _metadata(path):
    info = path.lstat()
    return {"mode": stat.S_IMODE(info.st_mode), "uid": getattr(info, "st_uid", 0),
            "gid": getattr(info, "st_gid", 0), "atime_ns": info.st_atime_ns, "mtime_ns": info.st_mtime_ns}


def _sync_directory(path):
    if os.name != "posix":
        return
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            os.fsync(descriptor)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
    finally:
        os.close(descriptor)


def _atomic(path, data=None, link=None, metadata=None):
    """Replace a file without following an existing target symlink."""
    fd, tempname = tempfile.mkstemp(prefix=".camera-installer-", dir=str(path.parent))
    temporary = Path(tempname)
    try:
        if link is not None:
            os.close(fd)
            temporary.unlink()
            os.symlink(link, temporary)
        else:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        if metadata:
            if hasattr(os, "chown"):
                os.chown(temporary, metadata["uid"], metadata["gid"], follow_symlinks=False)
            if link is None:
                os.chmod(temporary, metadata["mode"])
            if "mtime_ns" in metadata:
                if link is None:
                    os.utime(temporary, ns=(metadata["atime_ns"], metadata["mtime_ns"]))
                elif os.utime in os.supports_follow_symlinks:
                    os.utime(temporary, ns=(metadata["atime_ns"], metadata["mtime_ns"]), follow_symlinks=False)
        elif link is None:
            os.chmod(temporary, 0o644)
        os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        if temporary.exists() or temporary.is_symlink():
            temporary.unlink()


def apply_files(entries, backup_root, metadata, *, allowed_roots=None, on_prepared=None, resume_from=None):
    """Validate every input, back up every target, then replace each atomically.

    A caught deployment failure restores every original before it is re-raised.
    The durable manifest also permits recovery after a process/power interruption.
    entries use exactly one of content, source (with sha256), source_symlink.
    Returns the absolute backup directory. Caller performs cache refresh/reload.
    """
    roots, fixture = _policy(allowed_roots)
    prepared, seen = [], set()
    for entry in entries:
        target = _target(entry["target"], roots, fixture)
        canonical = str(target.parent.resolve() / target.name)
        if canonical in seen:
            raise ValueError("Duplicate transaction target: " + str(target))
        seen.add(canonical)
        choices = [key for key in ("content", "source", "source_symlink") if key in entry]
        if len(choices) != 1:
            raise ValueError("Entry requires exactly one content/source/source_symlink")
        link, data = None, None
        if choices[0] == "source":
            source = _absolute(entry["source"])
            if source.is_symlink() or not source.is_file():
                raise ValueError("Source must be a regular non-symlink file: " + str(source))
            data = source.read_bytes()
            if _sha(data) != entry.get("sha256", "").lower():
                raise ValueError("Source SHA256 mismatch: " + str(source))
            mode = stat.S_IMODE(source.stat().st_mode)
        elif choices[0] == "content":
            data = entry["content"].encode("utf-8")
            mode = _metadata(target)["mode"] if target.exists() and not target.is_symlink() else 0o644
        else:
            link = _link(entry["source_symlink"], target, roots)
            mode = 0o777
        mode = entry.get("mode", mode)
        if not isinstance(mode, int) or mode < 0 or mode > 0o777:
            raise ValueError("Unsafe deployment mode")
        prepared.append((target, data, link, mode))
    if not prepared and resume_from is None:
        raise ValueError("Empty transaction")
    base = _absolute(backup_root)
    _check_parents(base)
    if base.is_symlink():
        raise ValueError("Backup root must not be a symlink")
    if not fixture:
        for parent in (base, *base.parents):
            if parent.exists():
                info = parent.stat()
                if parent.is_symlink() or not parent.is_dir() or info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o022:
                    raise PermissionError("Unsafe existing backup ancestor: " + str(parent))
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    _secure(base, fixture)
    if resume_from is not None:
        backup = _absolute(resume_from)
        if backup.parent != base:
            raise ValueError("Backup is outside the ECM backup directory")
        manifest = restore_backup(backup, allowed_roots=allowed_roots, validate_only=True)
        remaining = {str(path):(data,link) for path,data,link,mode in prepared}
        for record in manifest['files']:
            path = Path(record['target'])
            after = ('symlink',record['new_symlink']) if record.get('new_symlink') is not None else ('file',record['new_sha256'])
            original = record['original']
            before = (original['kind'],original.get('sha256') or original.get('link'))
            if path.is_symlink():
                current = ('symlink',os.readlink(path))
            elif path.is_file():
                current = ('file',_sha(path.read_bytes()))
            else:
                current = ('other' if path.exists() else 'absent',None)
            if str(path) in remaining:
                data,link = remaining.pop(str(path))
                wanted = ('symlink',link) if link is not None else ('file',_sha(data))
                if wanted != after or current not in (before,after):
                    raise ValueError("Interrupted target changed independently: "+str(path))
            elif current != after:
                raise ValueError("Rechecked plan does not complete the original backup: "+str(path))
        if remaining:
            raise ValueError("Rechecked plan includes additional targets. Restore the original backup first.")
    else:
        backup = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%dT%H%M%S-"), dir=str(base)))
        os.chmod(backup, 0o700)
        manifest = {"schema": 1, "metadata": metadata, "status": "prepared", "files": []}
        for index, (target, data, link, mode) in enumerate(prepared):
            record = {"target": str(target), "new_sha256": _sha(data) if data is not None else None,
                      "new_symlink": link}
            if target.is_symlink():
                oldlink = _link(os.readlink(target), target, roots)
                record["original"] = {"kind": "symlink", "link": oldlink, **_metadata(target)}
            elif target.exists():
                oldmeta = _metadata(target)
                oldbytes = target.read_bytes()
                oldname = "%04d.original" % index
                original = backup / oldname
                _atomic(original, oldbytes,
                        metadata={"mode": 0o600, "uid": os.getuid() if hasattr(os, "getuid") else 0,
                                  "gid": os.getgid() if hasattr(os, "getgid") else 0})
                record["original"] = {"kind": "file", "backup": oldname, "sha256": _sha(oldbytes), **oldmeta}
            else:
                record["original"] = {"kind": "absent"}
            manifest["files"].append(record)
    manifest_path = backup / "manifest.json"

    def save_manifest():
        _atomic(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                metadata={"mode": 0o600, "uid": os.getuid() if hasattr(os, "getuid") else 0,
                          "gid": os.getgid() if hasattr(os, "getgid") else 0})

    save_manifest()
    if on_prepared is not None:
        on_prepared(str(backup))
    try:
        for target, data, link, mode in prepared:
            try:
                _target(str(target), roots, fixture)
                target.parent.mkdir(parents=True, exist_ok=True)
                _atomic(target, data, link, {"mode": mode,
                                           "uid": os.getuid() if fixture and hasattr(os, "getuid") else 0,
                                           "gid": os.getgid() if fixture and hasattr(os, "getgid") else 0})
            except (OSError, ValueError) as exc:
                raise RuntimeError("Cannot write " + str(target) + ": " + str(exc)) from exc
        manifest["status"] = "installed"
        save_manifest()
    except BaseException as failure:
        try:
            restore_backup(backup, allowed_roots=allowed_roots)
        except BaseException as restoration:
            raise TransactionError("Deployment failed (%s); rollback also failed (%s). Backup: %s" %
                                   (failure, restoration, backup), backup) from failure
        raise TransactionError("Deployment failed: " + str(failure) + "; original files restored. Backup: " + str(backup), backup) from failure
    return str(backup)


def restore_backup(backup_path, *, allowed_roots=None, validate_only=False):
    """Validate all backup files before restoring; return the validated manifest.

    The returned metadata/files allow the coordinator to refresh the correct
    kernel's depmod cache. No external command runs during restoration.
    """
    roots, fixture = _policy(allowed_roots)
    backup = _absolute(backup_path)
    _secure(backup, fixture)
    if not backup.is_dir():
        raise ValueError("Backup is not a directory")
    manifest_path = backup / "manifest.json"
    _secure(manifest_path, fixture)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != 1 or not isinstance(manifest.get("files"), list) or not manifest["files"]:
        raise ValueError("Unsupported or empty backup manifest")
    checked, seen = [], set()
    for record in manifest["files"]:
        target = _target(record["target"], roots, fixture)
        canonical = str(target.parent.resolve() / target.name)
        if canonical in seen:
            raise ValueError("Duplicate backup target")
        seen.add(canonical)
        original = record["original"]
        kind = original["kind"]
        data, link = None, None
        if kind == "file":
            name = original["backup"]
            if not isinstance(name, str) or not re.fullmatch(r"[0-9]+\.original", name):
                raise ValueError("Invalid backup member path")
            member = backup / name
            _secure(member, fixture)
            if not member.is_file():
                raise ValueError("Missing regular backup file")
            data = member.read_bytes()
            if _sha(data) != original["sha256"]:
                raise ValueError("Backup SHA256 mismatch: " + str(member))
        elif kind == "symlink":
            link = _link(original["link"], target, roots)
        elif kind != "absent":
            raise ValueError("Unknown original file type")
        if kind != "absent":
            for key in ("mode", "uid", "gid", "atime_ns", "mtime_ns"):
                if not isinstance(original.get(key), int) or original[key] < 0:
                    raise ValueError("Invalid original metadata: " + key)
            if original["mode"] > 0o7777:
                raise ValueError("Invalid original mode")
        checked.append((target, original, data, link))
    if validate_only:
        return manifest
    for target, original, data, link in reversed(checked):
        _target(str(target), roots, fixture)
        if original["kind"] == "absent":
            if target.exists() or target.is_symlink():
                target.unlink()
                _sync_directory(target.parent)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            _atomic(target, data, link, original)
    manifest["status"] = "restored"
    _atomic(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
            metadata={"mode": 0o600, "uid": os.getuid() if hasattr(os, "getuid") else 0,
                      "gid": os.getgid() if hasattr(os, "getgid") else 0})
    return {"backup_path": str(backup), **manifest}
