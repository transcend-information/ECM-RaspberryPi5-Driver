"""Validate only declared binary/tuning payloads, not arbitrary target paths."""
import json
from pathlib import Path, PurePosixPath
import re
from .common import sha256


def _relative(bundle, value):
    if not isinstance(value, str) or "\\" in value or "\x00" in value:
        raise ValueError("Invalid payload path")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or any(p in ("..", ".") for p in path.parts):
        raise ValueError("Payload must stay inside bundle")
    result = Path(bundle).joinpath(*path.parts)
    if any(p.is_symlink() for p in (result, *list(result.parents)[:len(path.parts) - 1])):
        raise ValueError("Payload cannot use symlinks")
    if not result.resolve().is_relative_to(Path(bundle).resolve()):
        raise ValueError("Payload escapes bundle")
    return result


def _target(value):
    if not isinstance(value, str) or "\\" in value or "\x00" in value:
        raise ValueError("Invalid target")
    path = PurePosixPath(value)
    if not path.is_absolute() or ".." in path.parts or str(path) != value:
        raise ValueError("Target must be canonical absolute Linux path")
    return path


def _entry(bundle, entry, targets, verify):
    target = str(_target(entry.get("target")))
    if target not in targets:
        raise ValueError("Undeclared target: " + target)
    kinds = [key for key in ("source", "source_symlink") if key in entry]
    if len(kinds) != 1:
        raise ValueError("Payload entry needs source or source_symlink")
    allowed_modes = (0o644, 0o755) if "source" in entry else (0o644, 0o755, 0o777)
    if not isinstance(entry.get("mode", 0o644), int) or entry.get("mode", 0o644) not in allowed_modes:
        raise ValueError("Invalid payload mode")
    if not re.fullmatch(r"[0-9a-f]{64}", entry.get("sha256", "")):
        raise ValueError("Payload SHA256 required")
    if "source" in entry:
        path = _relative(bundle, entry["source"])
        if verify and (not path.is_file() or sha256(path) != entry["sha256"]):
            raise ValueError("Payload missing or hash differs: " + entry["source"])
    else:
        link = entry["source_symlink"]
        if not isinstance(link, str) or PurePosixPath(link).name != link or link in (".", ".."):
            raise ValueError("Only same-directory runtime links are accepted")
        if str(PurePosixPath(target).parent / link) not in targets:
            raise ValueError("Symlink target not declared in stack")
    return target


def load_manifest(bundle, verify=True):
    bundle = Path(bundle)
    manifest_path = bundle / "manifest.json"
    if manifest_path.is_symlink() or manifest_path.stat().st_size > 1024 * 1024:
        raise ValueError("Unsafe manifest")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("profiles"), dict):
        raise ValueError("Unsupported manifest schema")
    if set(data["profiles"]) != {"gc2093", "imx675"}:
        raise ValueError("Only the declared GC2093 / IMX675 profiles are supported")
    if not re.fullmatch(r"[A-Za-z0-9._+-]+", data.get("release_id", "")):
        raise ValueError("Invalid release ID")
    seen = set()
    for sensor, profile in data["profiles"].items():
        if not profile.get("available"):
            if profile.get("files"):
                raise ValueError("Unavailable profile cannot include deployable files")
            continue
        kernel = profile.get("kernel", "")
        if not re.fullmatch(r"[A-Za-z0-9._+-]+", kernel):
            raise ValueError("Invalid kernel")
        if profile.get("module_name") != sensor or profile.get("overlay_name") != sensor + "_transcend":
            raise ValueError("Profile identity differs from supported names")
        policy = profile.get("version_policy", "version_and_srcversion")
        if policy not in ("version_and_srcversion", "srcversion_and_payload"):
            raise ValueError("Unknown module identity policy")
        if policy == "srcversion_and_payload" and (
                profile.get("module_version") is not None or
                not re.fullmatch(r"[A-Fa-f0-9]{16,24}", profile.get("module_srcversion", ""))):
            raise ValueError("Unversioned module requires a declared srcversion and null version")
        expected = {"/lib/modules/" + kernel + "/updates/transcend/" + sensor + ".ko.xz",
                    "/boot/firmware/overlays/" + sensor + "_transcend.dtbo"}
        found = set()
        for entry in profile.get("files", []):
            if "source_symlink" in entry:
                raise ValueError("Driver and DTBO must be regular files")
            target = _entry(bundle, entry, expected, verify)
            if target in seen:
                raise ValueError("Duplicate target")
            seen.add(target)
            found.add(target)
        if found != expected:
            raise ValueError("Profile missing module or DTBO")
    runtime = data.get("runtime", {})
    files = runtime.get("files", [])
    targets = {str(_target(e.get("target"))) for e in files}
    allowed = {
        "/usr/local/lib/aarch64-linux-gnu/" + name
        for name in ("libcamera.so", "libcamera.so.0.5", "libcamera.so.0.5.2",
                     "libcamera-base.so", "libcamera-base.so.0.5", "libcamera-base.so.0.5.2")}
    allowed.update({"/usr/local/lib/aarch64-linux-gnu/libcamera/ipa/ipa_rpi_pisp.so",
                    "/usr/local/lib/aarch64-linux-gnu/libcamera/ipa/ipa_rpi_pisp.so.sign",
                    "/usr/local/libexec/libcamera/raspberrypi_ipa_proxy",
                    "/usr/local/share/libcamera/ipa/rpi/pisp/gc2093.json",
                    "/usr/local/share/libcamera/ipa/rpi/pisp/imx675.json"})
    if not targets.issubset(allowed):
        raise ValueError("Runtime target outside this release scope")
    if runtime.get("available") and (not files or not runtime.get("supported_profiles")):
        raise ValueError("Empty available runtime")
    profiles = runtime.get("supported_profiles", [])
    if not isinstance(profiles, list) or len(profiles) != len(set(profiles)) or not set(profiles).issubset(data["profiles"]):
        raise ValueError("Unknown or duplicate runtime profile")
    if runtime.get("available"):
        required = allowed - {
            "/usr/local/share/libcamera/ipa/rpi/pisp/" + name + ".json"
            for name in data["profiles"] if name not in profiles}
        if targets != required:
            raise ValueError("Incomplete runtime stack")
    for entry in files:
        target = _entry(bundle, entry, targets, verify)
        if target in seen:
            raise ValueError("Duplicate target")
        seen.add(target)
    # Resolve each declared link without following host file system links.
    mapping = {e["target"]: e for e in files}
    for entry in files:
        chain = set()
        current = entry
        while "source_symlink" in current:
            if current["target"] in chain:
                raise ValueError("Runtime symlink cycle")
            chain.add(current["target"])
            next_target = str(PurePosixPath(current["target"]).parent / current["source_symlink"])
            current = mapping[next_target]
        if "source_symlink" in entry and current["sha256"] != entry["sha256"]:
            raise ValueError("Symlink hash does not match its declared referent")
    return data


def all_entries(manifest, sensor, with_runtime=True):
    profile = manifest["profiles"][sensor]
    result = [dict(e) for e in profile.get("files", [])]
    if with_runtime:
        result += [dict(e) for e in manifest.get("runtime", {}).get("files", [])]
    return result
