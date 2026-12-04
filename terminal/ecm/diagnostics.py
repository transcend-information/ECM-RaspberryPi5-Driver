"""Bounded, passive partner diagnostics. No sources, images, or backups are copied."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import time
import uuid
import zipfile

from . import common
from .catalog import select_target


_DEFAULT_RUNNER = common.run
MAX_OPERATIONS = 20
MAX_FAILURES = 20
MAX_FAILURE_BYTES = 20 * 1024 * 1024
MAX_OPERATION_BYTES = 20 * 1024 * 1024
MAX_REPORT_BYTES = 25 * 1024 * 1024
MAX_MEMBER_BYTES = 1024 * 1024
MAX_READ_BYTES = 1024 * 1024
COLLECTION_SECONDS = 60
COMMAND_SECONDS = 15
OPERATION_PATTERN = re.compile(r"ecm-operation-\d{8}T\d{6}Z-[0-9a-f]{12}\Z")
CAMERA_LOG = re.compile(
    r"gc2093|imx675|rp1[-_]cfe|\bcsi(?:[-_0-9]|\b)|\bcfe\b|\bpisp\b|\bi2c\b|"
    r"undervoltage|under-voltage|voltage normali[sz]ed|throttl", re.I)
SECRET_KEY = re.compile(
    r"password|passwd|secret|private.?key|credential|access.?token|auth.?token|"
    r"(^|_)(env|environment_variables|source_code|raw_log|image|photo|serial|hostname|username|user|mac|ip)(_|$)", re.I)
SAFE_OPERATION_KEYS = ("preflight", "edition", "trigger", "previous_report",
    "schema_version", "timestamp", "operation_id", "action", "release_id", "sensor", "result", "status",
    "selection", "runtime_validation", "backup_id", "needs_reboot", "findings", "actual", "module", "boot", "file_states", "management",
    "comparison", "comparisons", "checks", "changes", "verification", "test_result", "collection_status",
    "collection_failures", "summary", "busy", "runtime_stack_id", "error", "rollback", "rollback_error",
)
ACTUAL_KEYS = ("model", "kernel", "architecture", "os_id", "os_version", "glibc", "app", "app_version",
               "disk_free_bytes", "boot_writable", "module_writable", "sudo_available", "needs_reboot",
               "tools", "libcamera_version", "runtime", "dependencies", "power_status", "os_name", "libraries",
               "app_dependencies_missing", "app_abi_matches", "app_version_exit", "runtime_payload_matches",
               "runtime_resolution_matches", "driver_payload_matches", "runtime_override_names")
MODULE_KEYS = ("disk_path", "version", "srcversion", "vermagic", "loaded_version", "loaded_srcversion",
               "bindings", "loaded", "module_name", "probe_only", "chip_id", "chip_id_source",
               "loaded_identity_matches", "disk_sha256", "disk_payload_matches")
BOOT_KEYS = ("overlays", "live_sensor", "live_frequency_hz", "live_lanes", "live_status", "live_raw_hex",
             "config_path", "config_paths", "effective_sensor", "pending_sensor", "needs_reboot", "includes",
             "overlays_are_declarations", "conditional_overlays", "live_nodes", "overlay_name", "target_live_matches")
FILE_KEYS = ("component", "target", "exists", "match", "actual_sha256", "expected_sha256", "sha256",
             "actual_link", "expected_link", "mode", "version", "build_id", "status", "reason")
RECEIPT_KEYS = ("schema_version", "operation_id", "timestamp", "action", "sensor", "release_id", "status",
                "result", "backup_id", "kernel", "architecture", "stack_id", "manifest_sha256",
                "selection", "runtime_validation", "needs_reboot", "previous_sensor", "next_sensor", "verification", "findings", "runtime_stack_id",
                "error", "rollback", "rollback_error", "loaded_verification", "install_boot_id")
PROFILE_KEYS = ("product", "sensor", "available", "hardware_validated", "terminal_validated", "kernel",
                "architecture", "overlay_name", "module_name", "module_version", "module_srcversion",
                "link_frequency_hz", "lanes", "port", "mode", "chip_id")


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _select(value, keys):
    return {k: value[k] for k in keys if k in value} if isinstance(value, dict) else {}


def _timestamp():
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def _inside(path, root):
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _read(path, root, limit=MAX_READ_BYTES):
    """Fixed allowlisted callers only; never follow a leaf symlink or escape fixtures."""
    if path.is_symlink() or not _inside(path, root):
        raise ValueError("Symlink or path outside collection root")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Input exceeded bounded read limit")
    return data


class _Redactor:
    def __init__(self, root=None, seed=None):
        self.salt = uuid.uuid4().hex
        self.identifiers = []
        self.truncated = False
        if root is not None:
            for name in ("/etc/hostname", "/sys/firmware/devicetree/base/serial-number"):
                try:
                    text = _read(common.mapped(root, name), root, 512).decode("utf-8", "replace").strip("\0\r\n ")
                    if len(text) >= 3:
                        self.identifiers.append(text)
                except (OSError, ValueError):
                    pass
        actual = seed.get("actual", {}) if isinstance(seed, dict) else {}
        for key in ("hostname", "username", "serial"):
            if isinstance(actual, dict) and isinstance(actual.get(key), str) and len(actual[key]) >= 3:
                self.identifiers.append(actual[key])

    def boot_token(self, value):
        return "boot-" + hashlib.sha256((self.salt + str(value)).encode()).hexdigest()[:12]

    def text(self, value):
        value = str(value).replace("\0", "")
        value = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?(?:-----END [^-]*PRIVATE KEY-----|\Z)",
                       "[PRIVATE KEY EXCLUDED]", value, flags=re.S)
        value = re.sub(r"(?i)(?:/home/)[^/\s\"'<>]+", "/home/[USER]", value)
        value = re.sub(r"(?i)(?:[A-Z]:[\\/]Users[\\/])[^\\/\s\"'<>]+", "[HOME]", value)
        value = re.sub(r"(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b", "[MAC]", value)
        value = re.sub(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])", self._ipv4, value)
        value = re.sub(r"(?<![\w:])(?:[0-9a-fA-F]{0,4}:){2,}[0-9a-fA-F:.%]+", self._ipv6, value)
        value = re.sub(r"(?i)\b(?:https?|ssh)://[^/\s]+", "[REMOTE]", value)
        value = re.sub(r"(?i)\b(?:git@)[^:\s]+:[^\s]+", "[REMOTE REPOSITORY]", value)
        value = re.sub(r"(?im)\b(password|passwd|secret|token|private[_ -]?key|serial(?: number)?|hostname|username)"
                       r"\s*[=:]\s*[^\r\n]+", r"\1=[REDACTED]", value)
        for identifier in self.identifiers:
            value = re.sub(r"(?<![\w])" + re.escape(identifier) + r"(?![\w])", "[IDENTIFIER]", value)
        # Strip terminal control characters, including ANSI escapes, from exported logs.
        value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
        return "".join(c for c in value if c in "\n\t" or ord(c) >= 32)

    @staticmethod
    def _ipv4(match):
        try:
            ipaddress.IPv4Address(match.group())
            return "[IP]"
        except ValueError:
            return match.group()

    @staticmethod
    def _ipv6(match):
        try:
            ipaddress.IPv6Address(match.group().split("%")[0])
            return "[IP]"
        except ValueError:
            return match.group()

    def clean(self, value, depth=0):
        if depth > 10:
            self.truncated = True
            return "[DEPTH LIMIT]"
        if isinstance(value, dict):
            out = {}
            for key, item in list(value.items())[:5000]:
                key = str(key)
                if "boot_id" in key.lower():
                    out[key.replace("boot_id", "boot_token")] = self.boot_token(item)
                elif not SECRET_KEY.search(key) and key not in ("source", "source_symlink", "files", "config", "environment", "receipt", "stdout", "stderr"):
                    out[self.text(key)] = self.clean(item, depth + 1)
            if len(value) > 5000:
                out["_truncated_keys"] = len(value) - 5000
                self.truncated = True
            return out
        if isinstance(value, (list, tuple)):
            out = [self.clean(x, depth + 1) for x in value[:5000]]
            if len(value) > 5000:
                out.append({"_truncated_items": len(value) - 5000})
                self.truncated = True
            return out
        if isinstance(value, str):
            if len(value) > 32768:
                self.truncated = True
            return self.text(value[:32768]) + ("\n[STRING TRUNCATED]" if len(value) > 32768 else "")
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return "[UNSUPPORTED VALUE]"


def _safe_snapshot(snapshot, redactor):
    result = _select(snapshot, SAFE_OPERATION_KEYS)
    for name, keys in (("actual", ACTUAL_KEYS), ("module", MODULE_KEYS), ("boot", BOOT_KEYS)):
        if name in result:
            result[name] = _select(result[name], keys)
    if "file_states" in result:
        result["file_states"] = [_select(v, FILE_KEYS) for v in (result["file_states"] or []) if isinstance(v, dict)]
    if "management" in result:
        item = result["management"]
        result["management"] = _select(item, ("status", "reason", "content_status", "record_status", "runtime_status",
                                              "state_present", "receipt_valid", "origin_confirmed", "content_matches",
                                              "record_matches", "configuration_matches"))
        if isinstance(item, dict) and isinstance(item.get("receipt"), dict):
            result["management"]["receipt_summary"] = _safe_receipt(item["receipt"])
    if isinstance(result.get("changes"), list):
        result["changes"] = [_select(item, ("component", "target", "action", "before_sha256", "after_sha256", "reason"))
                             for item in result["changes"] if isinstance(item, dict)]
    if isinstance(result.get("test_result"), dict):
        test = result["test_result"]
        result["test_result"] = _select(test, ("status", "returncode", "timed_out", "missing", "type", "kind", "mode",
                                             "duration", "first_frame_seen", "capture_file", "path", "sha256", "width", "height",
                                             "format", "exposure_us", "gain", "metadata", "result", "capture_file_valid",
                                             "human_confirmation", "application_stdout", "application_stderr"))
        for field in ("stdout", "stderr"):
            if isinstance(test.get(field), str):
                result["test_result"]["application_" + field] = test[field]
    return redactor.clean(result)


def _safe_receipt(value):
    receipt = _select(value, RECEIPT_KEYS)
    if isinstance(value.get("files"), list):
        receipt["artifact_identities"] = [_select(item, FILE_KEYS) for item in value["files"] if isinstance(item, dict)]
    if isinstance(value.get("boot"), dict):
        receipt["boot"] = _select(value["boot"], BOOT_KEYS)
    return receipt


def _bounded_json(value, limit=MAX_MEMBER_BYTES):
    data = _json_bytes(value)
    if len(data) <= limit:
        return data, False
    # Preserve valid JSON and an explicit truncation marker instead of cutting bytes.
    def compact(item, cap):
        if isinstance(item, list):
            kept = [compact(v, cap) for v in item[:cap]]
            if len(item) > cap:
                kept.append({"_truncated_items": len(item) - cap})
            return kept
        if isinstance(item, dict):
            return {k: compact(v, cap) for k, v in item.items()}
        if isinstance(item, str) and len(item) > cap * 64:
            return item[:cap * 64] + " [TRUNCATED]"
        return item
    for cap in (200, 50, 10, 1):
        candidate = {"_collection_truncated": True, "original_bytes": len(data), "data": compact(value, cap)}
        encoded = _json_bytes(candidate)
        if len(encoded) <= limit:
            return encoded, True
    return _json_bytes({"_collection_truncated": True, "original_bytes": len(data), "reason": "JSON exceeded report limit"}), True


def _render(snapshot, language):
    zh = language == "zh-TW"
    lines = ["ECM 診斷摘要" if zh else "ECM diagnostics summary",
             ("目標 Sensor: " if zh else "Target sensor: ") + str(snapshot.get("sensor", "unknown")),
             ("操作: " if zh else "Action: ") + str(snapshot.get("action", "check")),
             ("狀態: " if zh else "Status: ") + str(snapshot.get("status", snapshot.get("result", "recorded"))),
             ("時間: " if zh else "Time: ") + str(snapshot.get("timestamp", "unknown")), ""]
    findings = snapshot.get("findings", [])
    if not isinstance(findings, list):
        findings = []
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        message = finding.get("message", {})
        message = message.get(language, message.get("en", "")) if isinstance(message, dict) else str(message)
        lines.append("[{severity}] {code}: {message}".format(severity=finding.get("severity", "INFO"),
                                                              code=finding.get("code", "UNKNOWN"), message=message))
        for field in ("stages", "action", "evidence"):
            if field in finding:
                lines.append("  " + field + ": " + json.dumps(finding[field], ensure_ascii=False, sort_keys=True))
    if not findings:
        lines.append("未記錄差異；不代表影像驗證已完成。" if zh else "No findings recorded; this does not establish successful image validation.")
    lines.extend(["", "目前設定、磁碟成品及執行中狀態分開記錄；未收集不等於通過。" if zh else
                  "Configured, on-disk and running states are separate. Unavailable evidence is not a pass.",
                  "此報告不包含影像或工程原始碼。壓縮檔未加密，請自行決定傳送。" if zh else
                  "This report excludes images and engineering sources. The archive is not encrypted and is not uploaded automatically."])
    return "\n".join(lines) + "\n"


def _mkdir_private(path):
    for candidate in (path, *path.parents):
        if candidate.is_symlink():
            raise ValueError("Output directory must not use symbolic links")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)


def _write_private(path, data):
    descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _operation_dirs(base):
    if base.is_symlink():
        return []
    return sorted((p for p in base.iterdir() if OPERATION_PATTERN.fullmatch(p.name) and p.is_dir() and not p.is_symlink()),
                  key=lambda p: (p.stat().st_mtime_ns, p.name))


def _failed_snapshot(data):
    if not isinstance(data, dict):
        return False
    status = str(data.get("result") or data.get("status") or "").lower()
    if status in ("cancelled", "canceled"):
        return False
    check = data.get("verification")
    return (status in ("failed", "error", "failure", "interrupted") or bool(data.get("error"))
            or isinstance(check, dict) and check.get("passed") is False)


def _prune_operations(base, newest):
    allowed = {"operation.json", "summary_zh-TW.txt", "summary_en.txt"}
    groups = {True: [], False: []}
    for directory in _operation_dirs(base):
        try:
            children = list(directory.iterdir())
            if any(p.name not in allowed or p.is_symlink() or not p.is_file() for p in children):
                continue
            if {p.name for p in children} != allowed:
                continue  # A concurrent writer may still be completing this record.
            try:
                data = json.loads(_read(directory / "operation.json", base, MAX_MEMBER_BYTES))
            except (ValueError, RecursionError):
                data = None
            groups[bool(_failed_snapshot(data))].append((directory, sum(p.stat().st_size for p in children)))
        except OSError:
            continue
    _rotate(groups[False], MAX_OPERATIONS, MAX_OPERATION_BYTES, newest, base, allowed)
    _rotate(groups[True], MAX_FAILURES, MAX_FAILURE_BYTES, newest, base, allowed)


def _rotate(candidates, limit, budget, newest, base, allowed):
    total = sum(size for _, size in candidates)
    count = len(candidates)
    for directory, size in candidates:
        if count <= limit and total <= budget:
            break
        if directory == newest or not _inside(directory, base):
            continue
        for name in allowed:
            (directory / name).unlink(missing_ok=True)
        try:
            directory.rmdir()
        except FileNotFoundError:
            pass
        count -= 1
        total -= size


def save_operation(snapshot, base: Path) -> Path:
    """Store a redacted operation plus bilingual summaries; rotate only our own records."""
    base = Path(base)
    _mkdir_private(base)
    redactor = _Redactor(seed=snapshot)
    safe = _safe_snapshot(snapshot, redactor)
    safe.setdefault("timestamp", common.utc_now())
    safe.setdefault("operation_id", uuid.uuid4().hex)
    directory = base / ("ecm-operation-" + _timestamp() + "-" + uuid.uuid4().hex[:12])
    directory.mkdir(mode=0o700)
    data, truncated = _bounded_json(safe)
    if truncated or redactor.truncated:
        if not isinstance(safe.get("collection_status"), list):
            safe["collection_status"] = []
        safe["collection_status"].append({"item": "operation.json", "status": "truncated"})
        data, _ = _bounded_json(safe)
    _write_private(directory / "operation.json", data)
    for language in ("zh-TW", "en"):
        summary = _render(safe, language).encode("utf-8")
        if len(summary) > MAX_MEMBER_BYTES:
            summary = summary[:MAX_MEMBER_BYTES - 64].decode("utf-8", "ignore").encode("utf-8") + b"\n[SUMMARY TRUNCATED]\n"
        _write_private(directory / ("summary_" + language + ".txt"), summary)
    _prune_operations(base, directory)
    return directory / "operation.json"


class _Collection:
    def __init__(self, redactor):
        self.redactor = redactor
        self.members = {}
        self.status = []
        self.used = 0
        self.started = time.monotonic()

    def note(self, item, status, **fields):
        self.status.append(self.redactor.clean({"item": item, "status": status, **fields}))

    def add(self, name, value, is_json=False):
        if is_json:
            data, truncated = _bounded_json(self.redactor.clean(value))
        else:
            data = self.redactor.text(value).encode("utf-8")
            truncated = len(data) > MAX_MEMBER_BYTES
            if truncated:
                data = data[:MAX_MEMBER_BYTES - 48].decode("utf-8", "ignore").encode("utf-8") + b"\n[OUTPUT TRUNCATED]\n"
        # Reserve room for final collection status, archive manifest and ZIP headers.
        if self.used + len(data) > MAX_REPORT_BYTES - 3 * MAX_MEMBER_BYTES:
            self.note(name, "skipped_size_limit")
            return
        self.members[name] = data
        self.used += len(data)
        if truncated:
            self.note(name, "truncated")

    def command(self, item, args, runner, enabled=True):
        remaining = COLLECTION_SECONDS - (time.monotonic() - self.started)
        if not enabled:
            self.note(item, "skipped_fixture_host_probe")
            return ""
        if remaining <= 0:
            self.note(item, "skipped_time_limit")
            return ""
        started = common.utc_now()
        try:
            result = runner(args, timeout=min(COMMAND_SECONDS, remaining))
            if result.get("missing"):
                status = "missing"
            elif result.get("timed_out"):
                status = "timeout"
            elif result.get("returncode", 1) != 0:
                status = "denied" if re.search(r"permission|not permitted|access denied", result.get("stderr", ""), re.I) else "failed"
            else:
                status = "collected"
            self.note(item, status, started=started, finished=common.utc_now(), returncode=result.get("returncode"),
                      error=result.get("stderr", "")[:4096], output_truncated=bool(result.get("truncated", False)))
            return str(result.get("stdout", ""))
        except Exception as error:
            self.note(item, "failed", started=started, finished=common.utc_now(), error=str(error)[:4096])
            return ""


def _collect_records(collection, root):
    locations = (("receipts", "/var/lib/transcend-ecm/receipts"), ("operations", "/var/lib/transcend-ecm/logs"))
    for label, location in locations:
        directory = common.mapped(root, location)
        records = []
        try:
            if directory.is_symlink() or not _inside(directory, root):
                raise ValueError("Record directory is a symlink or outside root")
            if label == "receipts":
                paths = sorted(directory.glob("*.json"), key=lambda p: p.name)[-MAX_OPERATIONS:] if directory.exists() else []
            else:
                paths = [p / "operation.json" for p in _operation_dirs(directory)][-(MAX_OPERATIONS + MAX_FAILURES):] if directory.exists() else []
            for path in paths:
                try:
                    value = json.loads(_read(path, root))
                    if not isinstance(value, dict):
                        raise ValueError("Expected JSON object")
                    value = _safe_receipt(value) if label == "receipts" else _safe_snapshot(value, collection.redactor)
                    records.append(collection.redactor.clean(value))
                    collection.note(label + "/" + path.name, "collected")
                except (OSError, ValueError, json.JSONDecodeError) as error:
                    collection.note(label + "/" + path.name, "failed", error=str(error))
            collection.add("logs/" + label + ".json", records, True)
            if not directory.exists():
                collection.note(label, "not_present", explanation="No stored records were available at the tool-managed path.")
        except OSError as error:
            collection.note(label, "denied" if isinstance(error, PermissionError) else "failed", error=str(error))
        except ValueError as error:
            collection.note(label, "failed", error=str(error))


def _passwd_record(uid=None, name=None):
    # Import only for a real POSIX account lookup. Fixtures never enter here.
    import pwd
    return pwd.getpwnam(name) if name is not None else pwd.getpwuid(uid)


_POSIX_ACCOUNTS = os.name == "posix"


def _calling_account(root):
    """Resolve one real account. Never trust HOME, or consult host accounts for fixtures."""
    if Path(root) != Path("/") or not _POSIX_ACCOUNTS:
        return None
    uid = os.geteuid()
    sudo = uid == 0 and any(os.environ.get(k) for k in ("SUDO_USER", "SUDO_UID", "SUDO_GID"))
    if sudo:
        name, raw_uid, raw_gid = (os.environ.get(k, "") for k in ("SUDO_USER", "SUDO_UID", "SUDO_GID"))
        if not name or not raw_uid.isdecimal() or not raw_gid.isdecimal():
            raise ValueError("Calling account metadata is incomplete")
        account = _passwd_record(name=name)
        if account.pw_name != name or account.pw_uid <= 0 or int(raw_uid) != account.pw_uid or int(raw_gid) != account.pw_gid:
            raise ValueError("Calling account metadata does not match the account database")
    else:
        account = _passwd_record(uid=uid)
    home = Path(account.pw_dir)
    if not home.is_absolute() or home == Path("/") or ".." in home.parts:
        raise ValueError("Calling account has no safe absolute home directory")
    return {"uid": account.pw_uid, "gid": account.pw_gid, "name": account.pw_name,
            "home": str(home), "sudo": sudo}


def _no_symlink_path(path, boundary):
    """Check lexical containment and each existing component, without resolving a symlink."""
    path, boundary = Path(os.path.abspath(path)), Path(os.path.abspath(boundary))
    try:
        path.relative_to(boundary)
    except ValueError:
        raise ValueError("Path is outside the allowed account directory")
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError("Account path must not contain symbolic links")
    return path


def _account_record(path, root, account):
    """Read only a bounded regular record owned by the account, with Linux openat guards."""
    home = common.mapped(root, account["home"])
    path = _no_symlink_path(path, home)
    if Path(root) != Path("/"):
        return _read(path, root)
    directory_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = path.parts[1:]
        for part in parts[:-1]:
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = following
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != account["uid"]:
                raise ValueError("Account log is not an account-owned regular file")
            if info.st_size > MAX_READ_BYTES:
                raise ValueError("Account log exceeds size limit")
            stream = os.fdopen(descriptor, "rb")
            descriptor = None
            with stream:
                data = stream.read(MAX_READ_BYTES + 1)
                if len(data) > MAX_READ_BYTES:
                    raise ValueError("Account log exceeded bounded read limit")
                return data
        finally:
            if descriptor is not None:
                os.close(descriptor)
    finally:
        os.close(directory_fd)


def _collect_account_records(collection, root, account):
    if account is None:
        collection.note("account-operations", "not_applicable", explanation="No verified calling account was selected.")
        return
    home = common.mapped(root, account["home"])
    directory = home / ".local/state/transcend-ecm/logs"
    records = []
    try:
        _no_symlink_path(directory, home)
        if not directory.exists():
            collection.note("account-operations", "not_present", explanation="No operation logs exist in the calling account's exact tool log directory.")
            return
        candidates = []
        with os.scandir(directory) as entries:
            for number, entry in enumerate(entries):
                if time.monotonic() - collection.started >= COLLECTION_SECONDS:
                    collection.note("account-operations", "skipped_time_limit")
                    break
                if number >= 1000:
                    collection.note("account-operations", "truncated", explanation="Account log directory entry limit reached.")
                    break
                if OPERATION_PATTERN.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False):
                    candidates.append((entry.stat(follow_symlinks=False).st_mtime_ns, Path(entry.path) / "operation.json"))
        for _, path in sorted(candidates)[-(MAX_OPERATIONS + MAX_FAILURES):]:
            if time.monotonic() - collection.started >= COLLECTION_SECONDS:
                collection.note("account-operations", "skipped_time_limit")
                break
            try:
                value = json.loads(_account_record(path, root, account))
                if not isinstance(value, dict):
                    raise ValueError("Expected JSON object")
                records.append(_safe_snapshot(value, collection.redactor))
                collection.note("account-operations/" + path.parent.name, "collected")
            except (OSError, ValueError) as error:
                collection.note("account-operations/" + path.parent.name, "failed", error=str(error))
        count = {True:0, False:0}
        bounded = []
        for record in reversed(records):
            failed = bool(_failed_snapshot(record))
            if count[failed] < (MAX_FAILURES if failed else MAX_OPERATIONS):
                bounded.append(record)
                count[failed] += 1
        records = bounded[::-1]
        collection.add("logs/account-operations.json", {"provenance": "calling-account operation logs; not proof of installation origin",
                        "records": records}, True)
    except (OSError, ValueError) as error:
        collection.note("account-operations", "denied" if isinstance(error, PermissionError) else "failed", error=str(error))


def _handoff_allowed(output_dir, root, account):
    if (Path(root) != Path("/") or not account or not account.get("sudo")
            or account.get("uid", 0) <= 0 or getattr(os, "geteuid", lambda: -1)() != 0):
        return False
    home = Path(account["home"])
    try:
        _no_symlink_path(output_dir, home)
        if not home.is_dir() or home.stat().st_uid != account["uid"]:
            return False
    except (OSError, ValueError):
        return False
    return True


def _write_report_files(members, output_dir, name):
    # This function runs as the calling account for a verified sudo home export.
    # In particular, do not create output directories as root before dropping privileges.
    _mkdir_private(output_dir)
    archive = output_dir / name
    temporary = output_dir / ("." + name + ".tmp")
    try:
        descriptor = os.open(str(temporary), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
                for item, data in sorted(members.items()):
                    output.writestr(item, data)
        temporary.chmod(0o600)
        if temporary.stat().st_size > MAX_REPORT_BYTES:
            raise ValueError("Diagnostics archive exceeds size limit")
        os.replace(temporary, archive)
    finally:
        temporary.unlink(missing_ok=True)
    _write_private(output_dir / (name + ".sha256"), (common.sha256(archive) + "  " + name + "\n").encode("ascii"))
    return archive


def _child_export(account, output_dir, name, members):
    os.setgroups([])
    os.setgid(account["gid"])
    os.setuid(account["uid"])
    if os.geteuid() != account["uid"] or os.getegid() != account["gid"]:
        raise PermissionError("Could not drop privileges for the calling account export")
    _no_symlink_path(output_dir, Path(account["home"]))
    return _write_report_files(members, output_dir, name)


def _write_as_calling_account(account, output_dir, name, members):
    """Only a forked writer drops privileges. The passive collector and parent retain theirs."""
    read_fd, write_fd = os.pipe()
    try:
        pid = os.fork()
    except BaseException:
        os.close(read_fd)
        os.close(write_fd)
        raise
    if pid == 0:
        os.close(read_fd)
        exit_code = 0
        try:
            _child_export(account, output_dir, name, members)
            result = b'{"ok":true}'
        except BaseException as error:
            exit_code = 1
            result = json.dumps({"ok": False, "error": str(error)[:1000]}).encode("utf-8")
        try:
            remaining = memoryview(result)
            while remaining:
                remaining = remaining[os.write(write_fd, remaining):]
        finally:
            os.close(write_fd)
            os._exit(exit_code)
    os.close(write_fd)
    deadline = time.monotonic() + 60
    response = bytearray()
    waited = False
    try:
        while time.monotonic() < deadline:
            readable, _, _ = select.select([read_fd], [], [], min(0.5, max(0, deadline - time.monotonic())))
            if readable:
                block = os.read(read_fd, 8192 - len(response))
                if not block:
                    break
                response.extend(block)
                if len(response) >= 8192:
                    raise RuntimeError("Account export response exceeded limit")
        else:
            raise TimeoutError("Account export timed out")
        while True:
            completed, status = os.waitpid(pid, os.WNOHANG)
            if completed:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Account export writer did not exit within the time limit")
            time.sleep(0.01)
        waited = True
        result = json.loads(response or b"{}")
        if status != 0 or result.get("ok") is not True:
            raise RuntimeError("Calling-account export failed: " + result.get("error", "writer did not complete"))
        return output_dir / name
    finally:
        os.close(read_fd)
        if not waited:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)


def export_diagnostics(manifest, snapshot, output_dir: Path, root=Path("/"), runner=_DEFAULT_RUNNER) -> Path:
    manifest = select_target(manifest, snapshot.get("actual", {}).get("kernel"))
    """Create a local ZIP using passive allowlisted evidence; individual failures are reported."""
    root, output_dir = Path(root), Path(output_dir)
    redactor = _Redactor(root=root, seed=snapshot)
    collection = _Collection(redactor)
    account = None
    try:
        account = _calling_account(root)
    except (KeyError, OSError, ValueError) as error:
        collection.note("calling-account", "failed", error=str(error))
    if account and account["name"]:
        redactor.identifiers.append(account["name"])
    handoff = _handoff_allowed(output_dir, root, account)
    if not handoff:
        _mkdir_private(output_dir)
    safe = _safe_snapshot(snapshot, redactor)
    safe.setdefault("timestamp", common.utc_now())
    safe["release_id"] = redactor.text(manifest.get("release_id", "unknown"))
    collection.add("environment.json", safe.get("actual", {}), True)
    collection.add("snapshot.json", safe, True)
    collection.add("comparison.json", {"baseline": manifest.get("baseline", {}), "actual": safe.get("actual", {}),
                    "findings": safe.get("findings", []), "comparisons": safe.get("comparisons", safe.get("comparison", []))}, True)
    collection.add("artifact-comparison.json", safe.get("file_states", []), True)
    collection.add("boot-selection.json", safe.get("boot", {}), True)
    sensor = safe.get("sensor", "unknown")
    profile = manifest.get("profiles", {}).get(sensor, {})
    collection.add("sensor-state.json", {"selected_sensor": sensor, "package_profile": _select(profile, PROFILE_KEYS),
                    "module": safe.get("module", {}), "boot": safe.get("boot", {}),
                    "management": safe.get("management", {}), "image_test": safe.get("test_result", "not_recorded")}, True)
    test_result = safe.get("test_result")
    if isinstance(test_result, dict):
        app_log = "\n".join(str(test_result.get(field, "")) for field in ("application_stdout", "application_stderr"))
        if app_log.strip():
            collection.add("logs/camera-test.txt", app_log)
    collection.add("target-selection.json", manifest.get("selection", {}), True)
    collection.add("runtime-baseline.json", _select(manifest.get("runtime", {}),
                    ("available", "stack_id", "supported_profiles", "libcamera_commit", "libcamera_version", "app_soname", "layout", "native_dependency_baseline")), True)
    prior_probes = safe.get("collection_status", {})
    if isinstance(prior_probes, dict):
        for name, result in prior_probes.items():
            if not isinstance(result, dict):
                continue
            status = "missing" if result.get("missing") else "timeout" if result.get("timed_out") else (
                "collected" if result.get("returncode") == 0 else "failed")
            collection.note("environment/" + name, status, returncode=result.get("returncode"))
    for failure in safe.get("collection_failures", []) or []:
        collection.note("environment/read", "failed", evidence=failure)
    timing = {"collected_utc": common.utc_now(), "timezone": time.tzname[0], "kernel_timestamp_basis": "seconds since this boot"}
    for key, name in (("uptime_seconds", "/proc/uptime"), ("boot_token", "/proc/sys/kernel/random/boot_id")):
        try:
            value = _read(common.mapped(root, name), root, 512).decode().strip()
            timing[key] = float(value.split()[0]) if key == "uptime_seconds" else redactor.boot_token(value)
            collection.note(name, "collected")
        except (OSError, ValueError) as error:
            collection.note(name, "failed", error=str(error))
    collection.add("timing.json", timing, True)
    probe_enabled = root == Path("/") or runner is not _DEFAULT_RUNNER
    kernel = collection.command("kernel-camera", ["dmesg", "--color=never"], runner, probe_enabled)
    lines = kernel.splitlines()
    selected = [line for line in lines if CAMERA_LOG.search(line)]
    collection.add("logs/kernel-camera.txt", "\n".join(selected) + ("\n" if selected else ""))
    power = collection.command("power-status", ["vcgencmd", "get_throttled"], runner, probe_enabled)
    collection.add("power-status.txt", power)
    media_root = common.mapped(root, "/dev")
    topology = []
    try:
        media = sorted(p for p in media_root.glob("media*") if re.fullmatch(r"media\d+", p.name) and not p.is_symlink())[:8]
        if not media:
            collection.note("camera-topology", "not_present", explanation="No media device node was available.")
        for node in media:
            logical = "/dev/" + node.name
            text = collection.command("topology-" + node.name, ["media-ctl", "-d", logical, "-p"], runner, probe_enabled)
            if re.search(r"\b(?:gc2093|imx675)\b", text, re.I):
                topology.append(logical + "\n" + text)
    except OSError as error:
        collection.note("camera-topology", "failed", error=str(error))
    collection.add("camera-topology.txt", "\n".join(topology))
    _collect_records(collection, root)
    _collect_account_records(collection, root, account)
    # Include current operation from the caller, even when its logs live in a user state directory.
    collection.add("logs/current-operation.json", safe, True)
    comparison_text = _render(safe, "zh-TW") + "\n" + _render(safe, "en")
    comparison_text += "\nBASELINE / ACTUAL\n" + _json_bytes({"baseline": redactor.clean(manifest.get("baseline", {})),
                                                            "actual": safe.get("actual", {})}).decode()
    collection.add("comparison-summary.txt", comparison_text)
    if redactor.truncated:
        collection.note("structured-input", "truncated", explanation="A bounded field, nesting or item limit was reached.")
    def is_partial():
        return any(s["status"] in ("missing", "timeout", "denied", "failed", "truncated", "skipped_size_limit", "skipped_time_limit", "skipped_fixture_host_probe")
                   or s.get("output_truncated") for s in collection.status)
    partial = is_partial()
    summary = {**safe, "collection_result": "partial" if partial else "complete", "collected_at": common.utc_now(),
               "privacy": {"images_included": False, "sources_included": False, "backups_included": False, "uploaded": False}}
    for language in ("zh-TW", "en"):
        heading = ("收集結果: " if language == "zh-TW" else "Collection result: ") + summary["collection_result"] + "\n"
        collection.add("summary_" + language + ".txt", heading + _render(safe, language))
    collection.add("summary.json", summary, True)
    if is_partial() and not partial:
        partial = True
        summary["collection_result"] = "partial"
        for language in ("zh-TW", "en"):
            heading = ("收集結果: partial\n" if language == "zh-TW" else "Collection result: partial\n")
            data = (heading + _render(safe, language)).encode("utf-8")
            collection.members["summary_" + language + ".txt"] = data[:MAX_MEMBER_BYTES].decode("utf-8", "ignore").encode("utf-8")
        collection.members["summary.json"] = _bounded_json(summary)[0]
    status_payload = {"schema_version": 1, "result": "partial" if partial else "complete", "items": collection.status,
                      "limits": {"command_seconds": COMMAND_SECONDS, "collection_seconds": COLLECTION_SECONDS,
                                 "report_bytes": MAX_REPORT_BYTES, "member_bytes": MAX_MEMBER_BYTES}}
    status_bytes, status_truncated = _bounded_json(status_payload)
    collection.members["collection-status.json"] = status_bytes
    if status_truncated:
        # This only occurs under extreme injected input; still make incompleteness explicit.
        collection.members["summary.json"] = _bounded_json({**summary, "collection_result": "partial"})[0]
    entries = [{"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
               for name, data in sorted(collection.members.items())]
    collection.members["manifest.json"] = _json_bytes({"schema_version": 1, "files": entries,
                                                       "manifest_excludes_itself": True})
    name = "ECM-diagnostics-" + _timestamp() + "-" + uuid.uuid4().hex[:12] + ".zip"
    if handoff:
        return _write_as_calling_account(account, output_dir, name, collection.members)
    return _write_report_files(collection.members, output_dir, name)
