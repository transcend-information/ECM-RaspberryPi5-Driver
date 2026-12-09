"""Passive environment and installed-component inventory.

This module never loads a module, opens a camera, scans an I2C bus, or writes a
system file. A non-root filesystem argument is a test fixture: the default
command runner is disabled and all absolute symlinks stay inside the fixture.
"""

import json
import os
import posixpath
import re
import stat
from pathlib import Path, PurePosixPath

from . import common
from .catalog import select_target
from .camera_apps import select_applications


MAX_TEXT = 128 * 1024
WRITE_ACTIONS = ("install", "switch", "runtime")
CAMERA_PROCESSES = {
    "libcamera-hello", "libcamera-still", "libcamera-vid", "libcamera-jpeg",
    "libcamera-raw", "rpicam-hello", "rpicam-still", "rpicam-vid",
    "rpicam-jpeg", "rpicam-raw",
}
RECEIPT_STATUSES = {
    "deployed_pending_reboot", "runtime_updated", "deployed", "verified",
    "switched_pending_reboot", "verified_unchanged",
}


class _Reader:
    def __init__(self, root):
        self.root = Path(root)
        self.failures = []

    def resolve(self, logical, follow_final=True):
        """Resolve Linux symlinks without escaping a fixture root."""
        logical = posixpath.normpath(str(logical))
        if not logical.startswith("/"):
            raise ValueError("Expected absolute Linux path")
        remaining = list(PurePosixPath(logical).parts[1:])
        completed = []
        count = 0
        while remaining:
            part = remaining.pop(0)
            candidate = self.root.joinpath(*completed, part)
            try:
                is_link = stat.S_ISLNK(candidate.lstat().st_mode)
            except (FileNotFoundError, NotADirectoryError):
                is_link = False
            if is_link and (remaining or follow_final):
                count += 1
                if count > 40:
                    raise OSError("Too many symlinks")
                destination = os.readlink(candidate).replace("\\", "/")
                if not destination.startswith("/"):
                    destination = posixpath.join("/", *completed, destination)
                destination = posixpath.normpath(destination)
                remaining = list(PurePosixPath(destination).parts[1:]) + remaining
                completed = []
            else:
                completed.append(part)
        return self.root.joinpath(*completed), "/" + "/".join(completed)

    def path(self, logical, follow_final=True):
        return self.resolve(logical, follow_final)[0]

    def error(self, logical, exc):
        self.failures.append({"path": str(logical), "reason": type(exc).__name__})

    def read(self, logical, binary=False, limit=MAX_TEXT):
        try:
            path = self.path(logical)
            with path.open("rb") as handle:
                content = handle.read(limit + 1)
            if len(content) > limit:
                self.failures.append({"path": str(logical), "reason": "size_limit"})
                content = content[:limit]
            return content if binary else content.decode("utf-8", "replace").rstrip("\x00\n")
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as exc:
            self.error(logical, exc)
            return None

    def json(self, logical):
        value = self.read(logical)
        if value is None:
            return None
        try:
            result = json.loads(value)
            if not isinstance(result, dict):
                raise ValueError("Expected object")
            return result
        except (ValueError, TypeError):
            self.failures.append({"path": str(logical), "reason": "invalid_json"})
            return None

    def exists(self, logical):
        try:
            return self.path(logical).is_file()
        except OSError as exc:
            self.error(logical, exc)
            return False

    def digest(self, logical):
        try:
            return common.sha256(self.path(logical))
        except (OSError, ValueError) as exc:
            self.error(logical, exc)
            return None

    def listdir(self, logical):
        try:
            return sorted(self.path(logical).iterdir(), key=lambda item: item.name)
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError as exc:
            self.error(logical, exc)
            return []


def _probe(runner, root, args, timeout=15):
    if Path(root) != Path("/") and runner is common.run:
        return {"returncode": None, "stdout": "", "stderr": "fixture: no host command",
                "missing": True, "timed_out": False}
    try:
        result = runner(args, timeout=timeout)
        return {"returncode": result.get("returncode"),
                "stdout": str(result.get("stdout", ""))[:MAX_TEXT],
                "stderr": str(result.get("stderr", ""))[:4096],
                "missing": bool(result.get("missing", False)),
                "timed_out": bool(result.get("timed_out", False))}
    except (OSError, TimeoutError) as exc:
        return {"returncode": None, "stdout": "", "stderr": type(exc).__name__,
                "missing": isinstance(exc, FileNotFoundError),
                "timed_out": isinstance(exc, TimeoutError)}


def _value(probe):
    return probe["stdout"].strip() if probe["returncode"] == 0 else None


def _os_release(reader):
    result = {}
    for line in (reader.read("/etc/os-release") or "").splitlines():
        match = re.match(r"^([A-Z_]+)=(.*)$", line)
        if match:
            value = match.group(2).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            result[match.group(1)] = value
    return result


def _files(reader, manifest, profile):
    results = []
    components = [("driver", profile.get("files", [])),
                  ("runtime", manifest.get("runtime", {}).get("files", []))]
    for component, entries in components:
        for entry in entries:
            target = entry["target"]
            item = {"component": component, "target": target,
                    "exists": False, "match": False, "actual_sha256": None,
                    "actual_link": None, "expected_sha256": entry.get("sha256"),
                    "expected_link": entry.get("source_symlink")}
            try:
                direct = reader.path(target, follow_final=False)
                meta = direct.lstat()
                item["exists"] = True
                item["mode"] = stat.S_IMODE(meta.st_mode)
                item["is_symlink"] = stat.S_ISLNK(meta.st_mode)
                if item["is_symlink"]:
                    item["actual_link"] = os.readlink(direct)
                if stat.S_ISREG(meta.st_mode) or item["is_symlink"]:
                    resolved = reader.path(target)
                    if resolved.is_file():
                        item["actual_sha256"] = reader.digest(target)
                if "source_symlink" in entry:
                    item["match"] = (item["is_symlink"] and
                                     item["actual_link"] == entry["source_symlink"] and
                                     item["actual_sha256"] is not None and
                                     (not entry.get("sha256") or item["actual_sha256"] == entry["sha256"]))
                else:
                    item["match"] = (stat.S_ISREG(meta.st_mode) and
                                     item["actual_sha256"] == entry.get("sha256") and
                                     item["actual_sha256"] is not None)
            except (FileNotFoundError, NotADirectoryError):
                pass
            except OSError as exc:
                reader.error(target, exc)
                item["error"] = type(exc).__name__
            results.append(item)
    return results


def _boot(reader, profiles):
    config = reader.read("/boot/firmware/config.txt")
    if config is None:
        config = reader.read("/boot/config.txt")
    overlays = []
    # This is an inventory, not the deployment parser: conditional applicability
    # and includes are reported explicitly rather than guessed.
    conditional = False
    section = "all"
    includes = []
    model = reader.read("/proc/device-tree/model") or reader.read("/sys/firmware/devicetree/base/model")
    known_sections = {"all", "pi5"} if model and model.startswith("Raspberry Pi 5") else {"all"}
    for line in (config or "").splitlines():
        stripped = line.split("#", 1)[0].strip()
        match = re.fullmatch(r"\[([^]]+)\]", stripped)
        if match:
            section = match.group(1).lower()
        if stripped.startswith("include "):
            includes.append(stripped[8:].strip())
        match = re.match(r"^dtoverlay\s*=\s*([^,\s]+)", stripped)
        if match:
            overlays.append(match.group(1))
            # A conditional USB/display overlay does not make the camera
            # selection ambiguous. Only camera declarations affect this flag.
            if re.match(r"^(?:gc2093|imx675)(?:$|[-_])", match.group(1)) and section not in known_sections:
                conditional = True
    result = {"config": config, "overlays": overlays, "includes": includes,
              "overlays_are_declarations": True,
              "conditional_overlays": conditional, "live_sensor": [],
              "live_frequency_hz": [], "live_nodes": []}
    dt_root = "/proc/device-tree"
    try:
        physical = reader.path(dt_root)
        if not physical.is_dir():
            dt_root = "/sys/firmware/devicetree/base"
            physical = reader.path(dt_root)
        count = 0
        # os.walk does not follow directory symlinks. Read individual files via
        # Reader so an injected fixture symlink can never target the host.
        for directory, names, files in os.walk(physical, followlinks=False):
            count += 1
            if count > 10000:
                reader.failures.append({"path": dt_root, "reason": "node_limit"})
                break
            node_name = Path(directory).name
            sensor = next((key for key, data in profiles.items()
                           if node_name.startswith(data.get("sensor", key) + "@")), None)
            if sensor is None:
                continue
            relative = Path(directory).relative_to(physical).as_posix()
            logical = dt_root + "/" + relative
            status = reader.read(logical + "/status")
            if status not in (None, "okay", "ok"):
                continue
            result["live_sensor"].append(sensor)
            raw = reader.read(logical + "/port/endpoint/link-frequencies", binary=True)
            frequencies = []
            if raw and len(raw) % 8 == 0:
                frequencies = [int.from_bytes(raw[index:index + 8], "big")
                               for index in range(0, len(raw), 8)]
                result["live_frequency_hz"].extend(frequencies)
            lanes_raw = reader.read(logical + "/port/endpoint/data-lanes", binary=True)
            lanes = [int.from_bytes(lanes_raw[i:i+4], "big") for i in range(0, len(lanes_raw), 4)] if lanes_raw and len(lanes_raw) % 4 == 0 else []
            result["live_nodes"].append({"sensor": sensor, "path": logical, "data_lanes": lanes,
                                         "link_frequency_hz": frequencies})
    except (OSError, ValueError) as exc:
        reader.error(dt_root, exc)
    result["live_sensor"] = sorted(set(result["live_sensor"]))
    return result


def _read_management_record(reader):
    """Read a consistent local receipt without treating it as hardware proof."""
    state = reader.json("/var/lib/transcend-ecm/state.json")
    if not state:
        return state, False
    operation_id = state.get("operation_id", "")
    receipt = None
    if isinstance(operation_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", operation_id):
        receipt = reader.json("/var/lib/transcend-ecm/receipts/" + operation_id + ".json")
    valid = (isinstance(receipt, dict) and state.get("schema_version") == 1 and
             receipt.get("schema_version") == 1 and isinstance(state.get("status"), str) and
             state.get("status") in RECEIPT_STATUSES and
             isinstance(state.get("files"), list) and
             all(isinstance(item, dict) for item in state["files"]) and
             all(state.get(key) == receipt.get(key) for key in (
                 "operation_id", "release_id", "sensor", "runtime_stack_id", "status", "files", "boot")))
    return state, valid


def _restricted_record(item):
    path = item.get("path", "")
    return item.get("reason") == "PermissionError" and (
        path == "/var/lib/transcend-ecm/state.json" or
        path.startswith("/var/lib/transcend-ecm/receipts/"))


def _sensor_state(reader, manifest, boot):
    """Distinguish bound sensors, live DT declarations, and next-boot intent."""
    profiles = manifest.get("profiles", {})
    bindings = {}
    for sensor, profile in profiles.items():
        module_name = profile.get("module_name", sensor)
        bindings[sensor] = [entry.name for entry in reader.listdir("/sys/bus/i2c/drivers/" + module_name)
                            if re.fullmatch(r"\d+-[0-9a-fA-F]{4}", entry.name)]
    bound = sorted(sensor for sensor, devices in bindings.items() if devices)
    live = sorted(set(boot.get("live_sensor", [])))
    live_sensor = live[0] if len(live) == 1 else None
    # A loaded module alone is insufficient: it might be left loaded after its
    # device was unbound. A conflicting live tree must not be silently ignored.
    conflict = (len(bound) > 1 or len(live) > 1 or
                (bool(bound) and bool(live) and bound != live))
    active = bound[0] if len(bound) == 1 and not conflict else None
    declarations = [name for name in boot["overlays"]
                    if re.match(r"^(?:gc2093|imx675)(?:$|[-_])", name)]
    known_overlays = {name: sensor for sensor, profile in profiles.items()
                      for name in (profile.get("overlay_name"), profile.get("sensor", sensor)) if name}
    configured = None
    if boot["config"] is None:
        config_status = "unavailable"
    elif boot["includes"] or boot["conditional_overlays"]:
        config_status = "unresolved"
    elif len(declarations) > 1:
        config_status = "conflicting"
    elif len(declarations) == 1:
        configured = known_overlays.get(declarations[0])
        config_status = "confirmed" if configured else "unrecognized_overlay"
    else:
        config_status = "not_configured"
    state, record_valid = _read_management_record(reader)
    receipt_sensor = state.get("sensor") if record_valid else None
    if receipt_sensor not in profiles:
        receipt_sensor = None
    # An older installer release may legitimately manage identical payloads.
    # A receipt suggests an inspection target only; verification still checks
    # the loaded module, bindings, disk hashes and actual runtime separately.
    selected, source = None, "unknown"
    if active:
        selected, source = active, "active_binding"
    elif not conflict and live_sensor:
        selected, source = live_sensor, "live_device_tree"
    elif not conflict and configured:
        selected, source = configured, "boot_configuration"
    elif not conflict and receipt_sensor and config_status in ("unavailable", "not_configured"):
        selected, source = receipt_sensor, "management_receipt"
    current = active or live_sensor
    needs_reboot = (configured != current) if configured and current and not conflict else None
    pending = configured if needs_reboot else None
    return {"active_sensor": active, "live_sensor": live_sensor, "live_sensors": live,
            "configured_sensor": configured, "pending_sensor": pending,
            "selected_sensor": selected, "selection_source": source,
            "needs_reboot": needs_reboot, "ambiguous": conflict or config_status in (
                "unresolved", "conflicting", "unrecognized_overlay"),
            "bindings": bindings, "receipt_sensor": receipt_sensor,
            "receipt_valid": record_valid, "configuration_status": config_status,
            "management_access": "restricted" if any(_restricted_record(item) for item in reader.failures)
                                 else "readable" if state else "absent"}


def detect_sensor_state(manifest, root=Path("/")):
    """Return passive selection evidence for every supplied sensor profile.

    ``selected_sensor`` is None when evidence is absent or contradictory; it
    never defaults to GC2093. This does not open a camera or certify capture.
    ``needs_reboot`` is None when current-vs-configured cannot be established.
    """
    reader = _Reader(root)
    boot = _boot(reader, manifest.get("profiles", {}))
    result = _sensor_state(reader, manifest, boot)
    result["collection_failures"] = reader.failures
    return result


def _management(reader, manifest, sensor, file_states, boot):
    state, valid = _read_management_record(reader)
    result = {"status": "not_installed", "receipt": None,
              "state_present": state is not None, "receipt_valid": False,
              "origin_confirmed": False}
    complete = bool(file_states) and all(item["match"] for item in file_states)
    any_present = any(item["exists"] for item in file_states)
    result["status"] = "content_matches_origin_unknown" if complete else (
        "existing_origin_unknown" if any_present else "not_installed")
    if any(_restricted_record(item) for item in reader.failures):
        result.update(status="record_access_restricted", state_present=None if state is None else True,
                      content_matches=complete, record_access="restricted")
        return result
    if not state:
        return result
    result["receipt"] = {key: state.get(key) for key in (
        "schema_version", "release_id", "operation_id", "sensor", "action",
        "status", "backup_id", "kernel", "runtime_stack_id", "boot")}
    if not valid:
        result["status"] = "receipt_unverified"
        return result
    # A receipt is a local management record, not cryptographic proof of author.
    result["receipt_valid"] = True
    recorded = {item.get("target"): item for item in state.get("files", []) if isinstance(item, dict)}
    identity_ok = (state.get("sensor") == sensor and
                   state.get("runtime_stack_id") == manifest.get("runtime", {}).get("stack_id"))
    records_match = bool(file_states) and all(
        item["target"] in recorded and
        recorded[item["target"]].get("sha256") == item.get("expected_sha256") and
        recorded[item["target"]].get("source_symlink") == item.get("expected_link")
        for item in file_states)
    overlay = manifest["profiles"][sensor].get("overlay_name")
    camera_declarations = [name for name in boot["overlays"]
                           if re.match(r"^(?:gc2093|imx675)(?:$|[-_])", name)]
    config_ok = (not boot["includes"] and not boot["conditional_overlays"] and
                 camera_declarations == [overlay])
    result["status"] = ("managed_matching" if complete and identity_ok and records_match and config_ok
                        else "managed_changed")
    result["content_matches"] = complete
    result["record_matches"] = identity_ok and records_match
    result["configuration_matches"] = config_ok
    return result


def inspect_environment(manifest, sensor="gc2093", action="check", root=Path("/"), runner=common.run):
    """Return a complete passive report, including failures and unknown values."""
    reader = _Reader(root)
    findings, comparisons, probes = [], [], {}

    def add(severity, code, zh, en, stages=None, evidence=None):
        finding = common.issue(severity, code, zh, en, stages=stages, evidence=evidence)
        findings.append(finding)
        return finding

    def compare(field, expected, actual, code, zh, en, stages=(), repair=False):
        different = expected != actual
        severity = ("REPAIR" if repair else "BLOCK" if action in stages else "WARN") if different else "PASS"
        if expected is None:
            severity = "INFO"
        evidence = {"baseline": expected, "actual": actual}
        add(severity, code if different else code + "_MATCH", zh, en,
            stages=list(stages) if different else [], evidence=evidence)
        comparisons.append({"field": field, "baseline": expected, "actual": actual,
                            "different": different, "severity": severity,
                            "reason_code": code if different else code + "_MATCH",
                            "blocked_stages": list(stages) if different else [],
                            "planned_action": "repair" if repair and different else "review" if different else "retain",
                            "engineering_validation_needed": bool(different)})

    def command(key, args, timeout=15):
        result = _probe(runner, root, args, timeout)
        probes[key] = {"returncode": result["returncode"], "missing": result["missing"],
                       "timed_out": result["timed_out"]}
        return result

    architecture = _value(command("architecture", ["uname", "-m"]))
    kernel = _value(command("kernel", ["uname", "-r"])) or reader.read("/proc/sys/kernel/osrelease")
    if not manifest.get("selection", {}).get("package_target"):
        manifest = select_target(manifest, kernel)
    boot = _boot(reader, manifest.get("profiles", {}))
    sensor_state = _sensor_state(reader, manifest, boot)
    if sensor in (None, "auto"):
        sensor = sensor_state["selected_sensor"]
    baseline = manifest.get("baseline", {})
    profile = manifest.get("profiles", {}).get(sensor, {})
    runtime = manifest.get("runtime", {})
    model = reader.read("/proc/device-tree/model") or reader.read("/sys/firmware/devicetree/base/model")
    os_info = _os_release(reader)
    glibc_text = _value(command("glibc", ["getconf", "GNU_LIBC_VERSION"]))
    glibc = glibc_text.split()[-1] if glibc_text else None
    actual = {"model": model, "kernel": kernel, "architecture": architecture,
              "os_id": os_info.get("ID"), "os_version": os_info.get("VERSION_ID"),
              "os_name": os_info.get("PRETTY_NAME"), "glibc": glibc,
              "app": None, "app_version": None, "libcamera_version": None,
              "libraries": {}, "app_dependencies_missing": [], "app_abi_matches": None}
    compare("architecture", profile.get("architecture", baseline.get("architecture")), architecture,
            "ARCHITECTURE", "處理器架構比對", "Processor architecture comparison", WRITE_ACTIONS)
    compare("kernel", profile.get("kernel", baseline.get("kernel")), kernel,
            "KERNEL", "Kernel 與所附 Driver 的相容性", "Kernel compatibility with the supplied driver", ("install", "switch"))
    expected_model = baseline.get("model_prefix", "Raspberry Pi 5")
    model_ok = isinstance(model, str) and model.startswith(expected_model)
    compare("model_family", expected_model, expected_model if model_ok else model,
            "BOARD_MODEL", "板型與所附 DTBO 的支援範圍", "Board support in the supplied DTBO", ("install", "switch"))
    # Keep the observed revision visible even though compatibility uses a family
    # prefix rather than requiring an identical board-revision string.
    comparisons[-1]["actual"] = model
    findings[-1]["evidence"]["actual"] = model
    findings[-1]["evidence"]["comparison"] = "model_family_prefix"
    for field in ("os_id", "os_version", "glibc"):
        compare(field, baseline.get(field), actual.get(field), field.upper(),
                "系統版本比對（差異保留供工程驗證）", "System baseline comparison; differences require engineering validation")
    if not profile.get("available", False):
        add("BLOCK" if action in ("install", "switch") else "WARN", "PROFILE_UNAVAILABLE",
            "此 Sensor 尚無完成驗證的交付配套，暫不可安裝或切換。",
            "This sensor has no qualified delivery payload; installation and switching are unavailable.",
            ["install", "switch"], {"sensor": sensor})
    if sensor is None:
        add("BLOCK" if action in WRITE_ACTIONS or action in ("verify", "test") else "WARN", "SENSOR_SELECTION_UNKNOWN",
            "目前沒有足夠資料自動選擇 Sensor；請確認相機設定或明確指定要檢查的 Sensor。",
            "Insufficient evidence to select a sensor automatically; check camera configuration or select a sensor explicitly.",
            list(WRITE_ACTIONS) + ["verify", "test"], sensor_state)
    if sensor not in runtime.get("supported_profiles", []):
        add("BLOCK" if action == "runtime" else "WARN", "RUNTIME_PROFILE_UNSUPPORTED",
            "所附影像軟體配套尚未核准用於此 Sensor。",
            "The supplied camera runtime is not qualified for this sensor.",
            ["runtime"], {"sensor": sensor, "stack_id": runtime.get("stack_id")})

    module_name = profile.get("module_name", sensor)
    module = {"disk_path": None, "version": None, "srcversion": None, "vermagic": None,
              "loaded_version": reader.read("/sys/module/" + module_name + "/version") if module_name else None,
              "loaded_srcversion": reader.read("/sys/module/" + module_name + "/srcversion") if module_name else None,
              "bindings": sensor_state["bindings"].get(sensor, [])}
    for field, flag in (("disk_path", "filename"), ("version", "version"),
                        ("srcversion", "srcversion"), ("vermagic", "vermagic")):
        if module_name:
            module[field] = _value(command("module_" + field, ["modinfo", "-F", flag, "-k", kernel, module_name] if kernel else ["modinfo", "-F", flag, module_name]))
    expected_srcversion = profile.get("module_srcversion")
    srcversion_matches = (isinstance(expected_srcversion, str) and bool(expected_srcversion.strip()) and
                          module["loaded_srcversion"] == expected_srcversion)
    if profile.get("version_policy") == "srcversion_and_payload":
        # Legacy approved binaries can lack MODULE_VERSION. This must be an
        # explicit profile policy, never an accidental None == None match.
        version_matches = ("module_version" in profile and profile["module_version"] is None and
                           module["loaded_version"] in (None, ""))
    else:
        version_matches = (bool(profile.get("module_version")) and
                           module["loaded_version"] == profile.get("module_version"))
    module["loaded_identity_matches"] = bool(srcversion_matches and version_matches)
    if module["disk_path"] and module["disk_path"].startswith("/"):
        module["disk_sha256"] = reader.digest(module["disk_path"])
    else:
        module["disk_sha256"] = None

    states = _files(reader, manifest, profile)
    for component in ("driver", "runtime"):
        subset = [item for item in states if item["component"] == component]
        match = bool(subset) and all(item["match"] for item in subset)
        if component == "driver":
            module["disk_payload_matches"] = match
        else:
            actual["runtime_payload_matches"] = match
        for item in subset:
            comparisons.append({"field": component + ":" + item["target"],
                "baseline": {"sha256": item["expected_sha256"], "symlink": item["expected_link"]},
                "actual": {"sha256": item["actual_sha256"], "symlink": item["actual_link"]},
                "different": not item["match"], "severity": "PASS" if item["match"] else "REPAIR",
                "reason_code": "FILE_MATCH" if item["match"] else "FILE_DIFF",
                "planned_action": "retain" if item["match"] else "backup_and_replace",
                "blocked_stages": [], "engineering_validation_needed": False})
        if not subset:
            continue
        if match:
            add("PASS", component.upper() + "_PAYLOAD_MATCH", "已安裝成品與此發行清單一致。",
                "Installed artifacts match this release manifest.", evidence={"component": component})
        else:
            supported = component == "driver" or (runtime.get("available") and sensor in runtime.get("supported_profiles", []))
            stages = ["switch"] if supported else ["install", "switch", "runtime"]
            severity = "BLOCK" if action in stages else "REPAIR" if supported else "WARN"
            label_zh = "Driver／DTBO" if component == "driver" else "libcamera 影像軟體配套"
            label_en = "Driver / DTBO" if component == "driver" else "libcamera runtime"
            add(severity, component.upper() + "_PAYLOAD_DIFF",
                label_zh + " 缺少或與基準不同；安裝時可備份後修復，切換前須先具備完整配套。",
                label_en + " artifacts are missing or differ; installation can repair them after backup, while switching needs the complete stack.",
                stages, {"component": component, "different": [item["target"] for item in subset if not item["match"]]})

    actual["applications"] = select_applications(reader.exists)
    if runtime.get('host_files'):
        from .runtime_selection import check_host, optional_still
        observed = check_host(runtime, root, runner)
        actual['applications'] = {'hello': runtime['hello'] if reader.exists(runtime['hello']) else None,
                                  'still': None}
        if observed.get('provider') == 'raspberry-pi-os':
            from . import official_runtime
            actual['applications']['hello'] = official_runtime.APP if observed.get('deployable') else None
            if observed.get('ready') and reader.exists('/usr/bin/rpicam-still'):
                still_spec = dict(runtime, hello=official_runtime.APP,
                                  resolved={name: official_runtime.LIB + name for name in official_runtime.LIBRARIES},
                                  version_strings=['v1.15.', 'v0.8.0'])
                actual['applications']['still'] = optional_still(still_spec, reader, root, runner)
        else:
            actual['applications']['still'] = optional_still(runtime, reader, root, runner)
    elif manifest.get('selection', {}).get('choice'):
        from .runtime_selection import compatibility_apps
        actual['applications'] = compatibility_apps(runtime, reader, root, runner)
    actual["app"] = actual["applications"]["hello"]
    if actual["app"]:
        version_result = command("app_version", [actual["app"], "--version"], timeout=15)
        text = version_result["stdout"] + "\n" + version_result["stderr"]
        match = re.search(r"rpicam-apps (?:build|version):?\s*v?([^\s]+)", text)
        actual["app_version"] = match.group(1) if match else None
        match = re.search(r"libcamera (?:build|version):?\s*(v?[^\s]+)", text)
        actual["libcamera_version"] = match.group(1) if match else None
        actual["app_version_exit"] = version_result["returncode"]
        ldd = command("app_dependencies", ["ldd", actual["app"]])
        missing = re.findall(r"^\s*(\S+)\s+=>\s+not found\s*$", ldd["stdout"], re.M)
        actual["app_dependencies_missing"] = missing
        for name, path in re.findall(r"^\s*(\S+)\s+=>\s+(/\S+)", ldd["stdout"], re.M):
            if name.startswith(("libcamera.so", "libcamera-base.so", "libpisp.so", "rpicam_app.so")):
                resolved, logical = reader.resolve(path)
                actual["libraries"][name] = {"path": path, "resolved_path": logical,
                                             "sha256": reader.digest(path)}
        actual["app_abi_matches"] = (runtime.get("app_soname", "libcamera.so.0.5") in actual["libraries"] and
                                       ldd["returncode"] == 0 and not missing and version_result["returncode"] == 0)
        if missing:
            add("BLOCK" if action in ("verify", "test") else "WARN", "APP_DEPENDENCY_MISSING",
                "影像程式缺少動態庫；需完成配套修復再測試影像。",
                "Camera application dependencies are missing; repair the runtime before testing capture.",
                ["verify", "test"], {"libraries": missing})
        if version_result["returncode"] != 0 or ldd["returncode"] != 0:
            add("WARN", "APP_RUNTIME_CHECK_INCOMPLETE", "無法完整確認影像程式的載入配套。",
                "The camera application's runtime could not be fully inspected.", evidence={
                    "version_exit": version_result["returncode"], "ldd_exit": ldd["returncode"]})
    else:
        add("BLOCK" if action in ("verify", "test") else "WARN", "APP_MISSING",
            "尚未找到 libcamera-hello 或 rpicam-hello；Driver 檢查仍可繼續，影像測試工具待補。",
            "libcamera-hello/rpicam-hello was not found; driver inspection continues, but capture tools are missing.",
            ["verify", "test"])
    still = actual["applications"]["still"]
    if still:
        version_result = command("still_version", [still, "--version"], timeout=15)
        ldd = command("still_dependencies", ["ldd", still])
        missing = re.findall(r"^\s*(\S+)\s+=>\s+not found\s*$", ldd["stdout"], re.M)
        actual["still_check"] = {"path": still, "version_exit": version_result["returncode"],
                                 "ldd_exit": ldd["returncode"], "dependencies_missing": missing}
        if missing or version_result["returncode"] != 0 or ldd["returncode"] != 0:
            add("WARN", "STILL_RUNTIME_CHECK_INCOMPLETE", "無法完整確認拍照程式的載入配套。",
                "The still application's runtime could not be fully inspected.",
                evidence=actual["still_check"])
    if actual["app_version"]:
        compare("app_version", str(baseline.get("app_version", "")).lstrip("v") or None,
                actual["app_version"].lstrip("v"), "APP_VERSION", "影像應用程式版本比對", "Camera application version comparison")
    else:
        comparisons.append({"field": "app_version", "baseline": baseline.get("app_version"),
                            "actual": None, "different": True, "severity": "WARN",
                            "reason_code": "APP_VERSION_UNKNOWN", "planned_action": "inspect_runtime",
                            "blocked_stages": [], "engineering_validation_needed": True})
    expected_library_hashes = {entry.get("sha256") for entry in runtime.get("files", [])
                              if re.search(r"/libcamera(?:-base)?\.so", entry.get("target", ""))}
    resolved_camera = [value for name, value in actual["libraries"].items()
                       if name.startswith(("libcamera.so", "libcamera-base.so"))]
    actual["runtime_resolution_matches"] = (len(resolved_camera) == 2 and
        all(item["sha256"] and item["sha256"] in expected_library_hashes for item in resolved_camera))
    override_names = ("LD_LIBRARY_PATH", "LD_PRELOAD", "LIBCAMERA_IPA_MODULE_PATH",
                      "LIBCAMERA_IPA_PROXY_PATH", "LIBCAMERA_IPA_CONFIG_PATH",
                      "LIBCAMERA_RPI_TUNING_FILE")
    actual["runtime_override_names"] = ([name for name in override_names if os.environ.get(name)]
                                        if Path(root) == Path("/") else [])
    if actual["runtime_override_names"]:
        add("WARN", "RUNTIME_ENVIRONMENT_OVERRIDES", "目前工作階段有影像載入路徑覆寫；需另外確認實际配套。紀錄只保留變數名稱。",
            "This session overrides camera runtime loading; effective paths need additional verification. Only variable names are recorded.",
            evidence={"names": actual["runtime_override_names"]})
    if not runtime.get("host_files") and actual.get("runtime_payload_matches") and not actual["runtime_resolution_matches"]:
        add("WARN", "RUNTIME_RESOLUTION_UNCONFIRMED", "磁碟成品符合，但程式實際解析的 libcamera 身分尚未符合。",
            "Disk artifacts match, but the application's resolved libcamera identity is not confirmed.",
            evidence={"app": actual["app"], "libraries": actual["libraries"]})

    if runtime.get('host_files'):
        if (action == 'verify' and observed.get('provider') == 'raspberry-pi-os'
                and observed['ready'] and module.get('bindings') and module.get('loaded_identity_matches')):
            from .mode_preview import camera_index
            listing = official_runtime.list_camera(observed['hello'], sensor, runner, 15, root=root, kernel=kernel)
            probes['official_camera_enumeration'] = {k: listing.get(k) for k in ('returncode','missing','timed_out')}
            try:
                if listing['returncode']:
                    raise ValueError('Distribution hello could not enumerate the camera')
                camera_index(listing['stdout'] + '\n' + listing['stderr'], sensor)
            except ValueError as exc:
                observed = dict(observed, ready=False, reason=str(exc))
        actual.update(host_runtime=observed, runtime_payload_matches=observed['ready'],
                      runtime_resolution_matches=observed['ready'], app_abi_matches=observed['ready'])
        if not observed['ready']:
            add("WARN", "HOST_RUNTIME_UNAVAILABLE", "系統影像配套不符", observed['reason'], ["runtime"])
    busy_result = command("camera_processes", ["ps", "-eo", "pid=,comm="])
    busy = []
    if busy_result["returncode"] == 0:
        for line in busy_result["stdout"].splitlines():
            match = re.fullmatch(r"\s*(\d+)\s+(\S+)\s*", line)
            if match and match.group(2) in CAMERA_PROCESSES:
                busy.append({"pid": int(match.group(1)), "name": match.group(2)})
    else:
        add("WARN", "BUSY_CHECK_UNAVAILABLE", "無法確認是否有相機程式正在執行；部署前需重新確認。",
            "Camera process occupancy could not be inspected; it must be checked before deployment.")
    if busy:
        add("BLOCK" if action in WRITE_ACTIONS or action == "test" else "WARN", "CAMERA_BUSY",
            "相機程式正在執行；請先關閉再部署或測試。檢查與匯出仍可使用。",
            "Camera applications are running; close them before deployment or testing. Inspection and export remain available.",
            list(WRITE_ACTIONS) + ["test"], {"processes": busy})
    actual["tools"] = {tool: any(reader.exists(directory + tool) for directory in ("/usr/bin/", "/bin/", "/usr/local/bin/"))
                       for tool in ("gcc", "make", "dtc", "git", "meson")}
    add("INFO", "BUILD_TOOLS_OPTIONAL", "預編譯安裝不需要 GCC、headers、Git、Meson 或 dtc。",
        "Precompiled installation does not require GCC, headers, Git, Meson, or dtc.", evidence={"tools": actual["tools"]})

    if module.get("disk_payload_matches") and not module["loaded_identity_matches"]:
        add("INFO", "MODULE_PENDING_ACTIVATION", "磁碟已備妥指定 Driver，但目前載入身分不同或尚未載入；需確認開機設定並重開機。",
            "The intended driver is on disk but is not loaded with the expected identity; verify boot configuration and reboot.")
    elif module["loaded_identity_matches"]:
        add("PASS", "MODULE_LOADED_IDENTITY", "目前載入的 module 身分符合此配套指定的校驗規則。",
            "The loaded module identity matches this profile's declared verification policy.")
    if not module["bindings"]:
        add("INFO", "SENSOR_BINDING_NOT_OBSERVED", "本次未觀察到目標 Sensor 的 Driver 綁定；不阻擋首次安裝。",
            "No target sensor binding was observed; this does not block first installation.")
    target_live = [item for item in boot["live_nodes"] if item["sensor"] == sensor]
    live_frequencies = [frequency for item in target_live for frequency in item["link_frequency_hz"]]
    boot["target_live_matches"] = bool(target_live) and profile.get("link_frequency_hz") in live_frequencies
    if target_live and not boot["target_live_matches"]:
        add("WARN", "LIVE_DT_DIFF", "目前生效的 Device Tree 與目標配套不同；部署後需重開再驗證。",
            "The live Device Tree differs from the target profile; reboot after deployment and verify again.",
            evidence={"expected_hz": profile.get("link_frequency_hz"), "actual_hz": live_frequencies})
    management = _management(reader, manifest, sensor, states, boot) if profile else {
        "status": "profile_unknown", "receipt": None, "receipt_valid": False, "origin_confirmed": False}
    add("WARN" if management["status"] in ("managed_changed", "receipt_unverified") else "INFO",
        "MANAGEMENT_STATUS", "安裝管理紀錄與成品身分比對", "Management records and installed artifact identity", evidence=management)
    restricted = [item for item in reader.failures if _restricted_record(item)]
    if restricted:
        add("INFO", "MANAGEMENT_RECORD_RESTRICTED",
            "管理紀錄需管理員權限；Driver／影像配套的基本檢查已完成，這項限制不代表安裝失敗。",
            "Administrator permission is needed to read management records; basic driver/runtime inspection is complete. This restriction does not indicate an installation failure.",
            evidence={"items": restricted})
    other_failures = [item for item in reader.failures if not _restricted_record(item)]
    if other_failures:
        add("WARN", "PARTIAL_COLLECTION", "部分資料讀不到或格式無法辨識；這些項目保持未確認。",
            "Some information could not be read or parsed and remains unconfirmed.", evidence={"items": other_failures})
    incomplete_probes = {name: status for name, status in probes.items()
                         if status["missing"] or status["timed_out"]}
    if incomplete_probes:
        add("WARN", "PROBE_COLLECTION_PARTIAL", "部分檢查工具不存在或逾時；報告保留未確認項目。",
            "Some inspection tools were missing or timed out; their results remain unconfirmed.",
            evidence={"probes": incomplete_probes})
    findings, counts = common.normalize_findings(findings)
    return {"schema_version": 1, "timestamp": common.utc_now(), "sensor": sensor,
            "action": action, "actual": actual, "module": module, "boot": boot,
            "selection": manifest.get('selection'), "runtime_stack_id": runtime.get('stack_id'),
            "sensor_state": sensor_state,
            "file_states": states, "management": management, "findings": findings,
            "comparisons": comparisons, "busy": busy, "collection_status": probes,
            "collection_failures": reader.failures,
            "summary": {"environment_check_complete": True, **counts, "capture_validation": "not_performed"}}
