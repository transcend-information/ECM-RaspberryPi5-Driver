"""Validate only declared binary/tuning payloads, not arbitrary target paths."""
import json
from pathlib import Path, PurePosixPath
import re
from .common import sha256
from .catalog import runtime_paths, digest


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


def _validate_target(bundle, data, verify):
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
    paths = runtime_paths(runtime)
    allowed = {paths['libdir'] + '/' + name + suffix
               for name in ('libcamera.so', 'libcamera-base.so')
               for suffix in ('', '.' + paths['abi'], '.' + paths['version'])}
    allowed.update({paths['ipa_dir'] + '/ipa_rpi_pisp.so',
                    paths['ipa_dir'] + '/ipa_rpi_pisp.so.sign',
                    paths['proxy_dir'] + '/raspberrypi_ipa_proxy',
                    paths['tuning_dir'] + '/gc2093.json',
                    paths['tuning_dir'] + '/imx675.json'})
    if paths['ldconf']:
        allowed.add(paths['ldconf'])
        config = [entry for entry in files if entry['target'] == paths['ldconf']]
        expected = (paths['libdir'] + '\n').encode()
        import hashlib
        if len(config) != 1 or 'source' not in config[0] or config[0]['sha256'] != hashlib.sha256(expected).hexdigest():
            raise ValueError('Isolated runtime needs its exact loader configuration')
    if not targets.issubset(allowed):
        raise ValueError("Runtime target outside this release scope")
    if runtime.get("available") and (not files or not runtime.get("supported_profiles")):
        raise ValueError("Empty available runtime")
    profiles = runtime.get("supported_profiles", [])
    if not isinstance(profiles, list) or len(profiles) != len(set(profiles)) or not set(profiles).issubset(data["profiles"]):
        raise ValueError("Unknown or duplicate runtime profile")
    if runtime.get("available"):
        required = allowed - {
            paths['tuning_dir'] + '/' + name + '.json'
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


def load_manifest(bundle, verify=True):
    bundle = Path(bundle)
    path = bundle / 'manifest.json'
    if path.is_symlink() or path.stat().st_size > 1024 * 1024:
        raise ValueError('Unsafe manifest')
    data = json.loads(path.read_text(encoding='utf-8'))
    if 'selection' in data:
        raise ValueError('Deployment selections cannot be supplied in a catalog')
    _validate_target(bundle, data, verify)
    targets = data.get('kernel_targets', {})
    if not isinstance(targets, dict):
        raise ValueError('Kernel targets must be a mapping')
    for kernel, target in targets.items():
        if (not re.fullmatch(r'[A-Za-z0-9._+-]+', kernel) or
                not isinstance(target, dict) or set(target) != {'baseline', 'profiles', 'runtime'} or
                kernel == data.get('baseline', {}).get('kernel')):
            raise ValueError('Invalid or duplicate kernel target')
        if target['baseline'].get('kernel') != kernel:
            raise ValueError('Target baseline kernel differs')
        for profile in target['profiles'].values():
            if profile.get('available') and profile.get('kernel') != kernel:
                raise ValueError('Target driver kernel differs')
        _validate_target(bundle, dict(data, **target), verify)
    for kernel, driver in data.get('manager', {}).get('linear4', {}).items():
        base = data if kernel == data['baseline']['kernel'] else targets[kernel]
        if driver.get('kernel') != kernel or driver.get('sensor') != 'gc2093':
            raise ValueError('Four-mode driver target differs')
        view = dict(data)
        view.update(baseline=base['baseline'], runtime=base['runtime'],
                    profiles={**base['profiles'], 'gc2093': driver})
        _validate_target(bundle, view, verify)
    pairs = set()
    for option in data.get('manager', {}).get('runtimes', []):
        if not re.fullmatch(r'[a-z0-9][a-z0-9.-]*', option['id']):
            raise ValueError('Invalid package choice')
        if 'official_gc2093' in option:
            from . import official_runtime
            entries = option['official_gc2093']
            expected = official_runtime.GC_FILES
            if (option['id'] != 'system-08' or option['kernels'] != [official_runtime.GC_KERNEL]
                    or 'gc2093' not in option['sensors'] or len(entries) != len(expected)
                    or {e['target']: e['sha256'] for e in entries} != expected):
                raise ValueError('Invalid ECM100 official userspace extension')
            for entry in entries:
                if entry.get('source') != 'runtime/official-0.8/' + Path(entry['target']).name:
                    raise ValueError('Unexpected source for ECM100 official userspace extension')
                _entry(bundle, entry, set(expected), verify)
        if 'official_tuning' in option:
            from . import ecm300_preview, official_runtime
            entry = option['official_tuning']
            if (option['id'] != ecm300_preview.CHOICE or option['kernels'] != [ecm300_preview.KERNEL]
                    or option['sensors'] != ['imx675'] or 'source' not in entry
                    or entry['sha256'] != official_runtime.DIGEST):
                raise ValueError('Invalid ECM300 official tuning target')
            _entry(bundle, entry, {official_runtime.TUNING}, verify)
        for kernel in option['kernels']:
            if (kernel, option['id']) in pairs or kernel not in {data['baseline']['kernel'], *targets}:
                raise ValueError('Ambiguous or unknown package target')
            pairs.add((kernel, option['id']))
        for kernel, profiles in option.get('driver_profiles', {}).items():
            base = data if kernel == data['baseline']['kernel'] else targets[kernel]
            if kernel not in option['kernels'] or not all(
                    name in option['sensors'] and p['sensor'] == name and p['kernel'] == kernel
                    for name, p in profiles.items()):
                raise ValueError('Driver variant differs from package target')
            _validate_target(bundle, dict(data, baseline=base['baseline'], runtime=base['runtime'],
                             profiles={**base['profiles'], **profiles}), verify)
    return data


def verify_choice(bundle, manifest, sensor):
    for entry in all_entries(manifest, sensor):
        if 'source' in entry:
            path = _relative(bundle, entry['source'])
            if not path.is_file() or sha256(path) != entry['sha256']:
                raise ValueError('Selected payload missing or changed: ' + entry['source'])


def all_entries(manifest, sensor, with_runtime=True):
    profile = manifest["profiles"][sensor]
    result = [dict(e) for e in profile.get("files", [])]
    if with_runtime:
        result += [dict(e) for e in manifest.get("runtime", {}).get("files", [])]
    return result
