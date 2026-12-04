"""Small shared helpers; no shell invocation and no camera actions."""
import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def sha256(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def read_text(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip("\x00\r\n")
    except (OSError, ValueError):
        return default


def mapped(root, absolute_linux_path):
    value = PurePosixPath(str(absolute_linux_path))
    if not value.is_absolute() or ".." in value.parts or "\x00" in str(value):
        raise ValueError("Expected absolute Linux path without traversal")
    return Path(root).joinpath(*value.parts[1:])


def atomic_json(path, obj, *, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refusing JSON symlink destination")
    fd, name = tempfile.mkstemp(prefix=".ecm-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(obj, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
        if os.name == 'posix':
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def issue(severity, code, zh, en, stages=None, evidence=None):
    if severity not in {"PASS", "INFO", "WARN", "REPAIR", "BLOCK"}:
        raise ValueError("Unknown severity")
    return {"severity": severity, "code": code,
            "message": {"zh-TW": zh, "en": en},
            "stages": list(stages or []), "evidence": evidence or {}}


def normalize_findings(items):
    """Return copied, unique findings and counts used by reports and the UI."""
    findings, seen = [], set()
    counts = {"W": 0, "B": 0, "I": 0}
    for item in items:
        key = (item.get("code"), item.get("severity"),
               tuple(sorted(item.get("stages", []))),
               json.dumps(item.get("evidence", {}), sort_keys=True, default=str))
        if key in seen:
            continue
        seen.add(key)
        finding = dict(item)
        severity = finding.get("severity")
        prefix = "B" if severity == "BLOCK" else "W" if severity in ("WARN", "REPAIR") else "I"
        counts[prefix] += 1
        finding["finding_id"] = "%s%02d" % (prefix, counts[prefix])
        findings.append(finding)
    return findings, {"warning_count": counts["W"], "block_count": counts["B"]}


def run(args, timeout=15, env=None, stdout_filter=None):
    """Drain both pipes while retaining at most 256 KiB per stream.

    Output is never spooled to disk. On POSIX the child owns a new session, so a
    timeout can also terminate descendants that retain a pipe after the direct
    child exits. Reader cleanup is bounded; no ``communicate`` buffer grows with
    total command output. The API intentionally preserves partial output.
    An optional stdout_filter receives complete text lines and retains only
    matching lines. Filtering is streaming with a 64 KiB line limit; stderr and
    retained output keep the same limits. Oversized lines fail closed.
    """
    args = [str(a) for a in args]
    # Non-interactive SSH sessions often omit /usr/sbin. Resolve only missing
    # bare command names using fixed system directories; never change PATH or
    # rewrite an explicit path supplied by the caller.
    if (args and sys.platform.startswith("linux") and "/" not in args[0] and
            shutil.which(args[0]) is None):
        fallback = shutil.which(args[0], path="/usr/sbin:/sbin:/usr/bin:/bin:/usr/local/sbin:/usr/local/bin")
        if fallback:
            args[0] = fallback
    result = {"returncode": None, "stdout": "", "stderr": "",
              "timed_out": False, "missing": False}
    deadline = time.monotonic() + max(0.0, float(timeout))
    limit = 256 * 1024
    try:
        child = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 stdin=subprocess.DEVNULL, env=env, bufsize=0,
                                 start_new_session=(os.name == "posix"))
    except FileNotFoundError as exc:
        result.update(returncode=127, missing=True, stderr=str(exc))
        return result
    except OSError as exc:
        result.update(returncode=126, stderr=str(exc))
        return result

    captured = {key: {"data": bytearray(), "truncated": False, "error": False}
                for key in ("stdout", "stderr")}

    def drain(stream, record, line_filter=None):
        pending = bytearray()
        discard_line = False

        def retain(chunk):
            room = limit - len(record["data"])
            if room:
                record["data"].extend(chunk[:room])
            if len(chunk) > room:
                record["truncated"] = True

        def filtered(chunk):
            nonlocal discard_line
            # split only the fixed 8 KiB chunk, never the whole command output.
            fragments = chunk.split(b"\n")
            for index, fragment in enumerate(fragments):
                ended = index < len(fragments) - 1
                if not discard_line:
                    if len(pending) + len(fragment) > 64 * 1024:
                        pending.clear()
                        discard_line = True
                        record["truncated"] = True
                    else:
                        pending.extend(fragment)
                if ended:
                    if not discard_line:
                        line = bytes(pending)
                        if line_filter(line.decode("utf-8", errors="replace")):
                            retain(line + b"\n")
                    pending.clear()
                    discard_line = False
        try:
            descriptor = stream.fileno()
            while True:
                chunk = os.read(descriptor, 8192)
                if not chunk:
                    break
                if line_filter is None:
                    retain(chunk)
                else:
                    filtered(chunk)
            if line_filter is not None and pending and not discard_line:
                line = bytes(pending)
                if line_filter(line.decode("utf-8", errors="replace")):
                    retain(line)
        except Exception:
            record["error"] = True
        finally:
            # Reader owns this pipe. Closing it elsewhere while an OS read is
            # blocked can itself block on some platforms.
            stream.close()

    readers = []
    for key in ("stdout", "stderr"):
        reader = threading.Thread(target=drain, args=(getattr(child, key), captured[key],
                                                      stdout_filter if key == "stdout" else None),
                                  name="ecm-command-" + key, daemon=True)
        reader.start()
        readers.append(reader)

    def kill_group():
        if os.name == "posix":
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                if child.poll() is None:
                    child.kill()
        elif child.poll() is None:
            child.kill()

    def finish_readers(end):
        for reader in readers:
            reader.join(max(0.0, end - time.monotonic()))
        return all(not reader.is_alive() for reader in readers)

    try:
        try:
            result["returncode"] = child.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            result.update(returncode=124, timed_out=True)
        if result["timed_out"] or not finish_readers(deadline):
            result.update(returncode=124, timed_out=True)
            kill_group()
            cleanup_deadline = time.monotonic() + 1.0
            try:
                child.wait(timeout=max(0.0, cleanup_deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                result["cleanup_incomplete"] = True
            if not finish_readers(cleanup_deadline):
                # A descendant that deliberately escaped its POSIX session, or
                # a Windows descendant, may still own a handle. Daemon readers
                # remain bounded and close their own pipes when EOF arrives.
                result["cleanup_incomplete"] = True
    except BaseException:
        kill_group()
        cleanup_deadline = time.monotonic() + 1.0
        try:
            child.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
        finish_readers(cleanup_deadline)
        raise

    for key, record in captured.items():
        result[key] = bytes(record["data"]).decode("utf-8", errors="replace")
        if record["truncated"]:
            result[key] += "\n[output truncated]\n"
            result["truncated"] = True
        if record["error"]:
            result[key] += "\n[pipe read incomplete]\n"
            result["cleanup_incomplete"] = True
    return result


def message(item, lang="zh-TW"):
    value = item.get("message", item.get("code", ""))
    return value.get(lang, value.get("en", "")) if isinstance(value, dict) else str(value)
