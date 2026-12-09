"""Internal allowlist packager. This tool and its tests are never exported."""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import sys
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecm.manifest import load_manifest
from ecm.catalog import catalog_entries, NEW_LDCONF


MAX_BINARY_BYTES = 128 * 1024 * 1024
MAX_TEXT_BYTES = 2 * 1024 * 1024
REQUIRED_MODULES = {"__init__.py", "cli.py", "common.py", "manifest.py", "environment.py", "deploy.py", "transaction.py", "diagnostics.py"}
REQUIRED_GATES = {"terminal_hardware_deployment", "restore_on_hardware", "partner_binary_metadata_review", "licenses_and_source_offer_review"}
FORBIDDEN_PATH_PARTS = {".git", ".hg", ".svn", "__pycache__", "source", "sources", "cache", "build", "keys", "private", "records", "tests", "tools"}
PRIVATE_KEY = re.compile(br"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _safe_regular(bundle, relative, limit):
    if not isinstance(relative, str) or "\\" in relative or "\0" in relative:
        raise ValueError("Invalid package member path")
    parts = PurePosixPath(relative)
    if parts.is_absolute() or not parts.parts or str(parts) != relative or ".." in parts.parts:
        raise ValueError("Package member path must be canonical and relative")
    path = bundle.joinpath(*parts.parts)
    for candidate in (path, *list(path.parents)[:len(parts.parts) - 1]):
        if candidate.is_symlink():
            raise ValueError("Package member cannot be a symlink: " + relative)
    try:
        path.resolve().relative_to(bundle.resolve())
    except ValueError:
        raise ValueError("Package member escapes bundle")
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Package member is not a regular file: " + relative)
    if path.stat().st_size > limit:
        raise ValueError("Package member exceeds size limit: " + relative)
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Package member grew beyond size limit: " + relative)
    if PRIVATE_KEY.search(data):
        raise ValueError("Private key material is forbidden: " + relative)
    return data


def _text(data, relative):
    try:
        value = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("UTF-8 text required: " + relative) from error
    if "\0" in value:
        raise ValueError("NUL in text member: " + relative)
    return value.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")


def _elf_debug_sections(data):
    """Validate the AArch64 ELF section table and return debug-bearing sections."""
    if len(data) < 64 or data[:4] != b"\x7fELF" or data[4:7] != b"\x02\x01\x01":
        raise ValueError("Expected little-endian ELF64 binary")
    if struct.unpack_from("<H", data, 18)[0] != 183:
        raise ValueError("Expected AArch64 ELF machine")
    offset = struct.unpack_from("<Q", data, 40)[0]
    stride, count, index = struct.unpack_from("<HHH", data, 58)
    if offset == 0:
        if count or index:
            raise ValueError("Invalid absent ELF section table")
        return []
    if stride < 64 or offset > len(data) - stride:
        raise ValueError("Invalid ELF section header table")
    if count == 0:
        count = struct.unpack_from("<Q", data, offset + 32)[0]
    if index == 0xFFFF:
        index = struct.unpack_from("<I", data, offset + 40)[0]
    if not count or count > 65536 or index >= count or offset + count * stride > len(data):
        raise ValueError("Invalid ELF section count or string table")
    if index == 0:
        # Section names are needed to establish the no-debug-sections release check.
        raise ValueError("ELF section names unavailable for metadata audit")
    name_table = offset + index * stride
    start, length = struct.unpack_from("<QQ", data, name_table + 24)
    if start > len(data) or length > len(data) - start:
        raise ValueError("ELF section name table exceeds file")
    names = data[start:start + length]
    found = []
    for number in range(count):
        position = struct.unpack_from("<I", data, offset + number * stride)[0]
        if position >= len(names):
            raise ValueError("Invalid ELF section name offset")
        stop = names.find(b"\0", position)
        if stop < 0:
            raise ValueError("Unterminated ELF section name")
        name = names[position:stop].decode("ascii", errors="replace")
        if name.startswith((".debug", ".zdebug", ".gnu_debug")):
            found.append(name)
    return found


def _payload_type(source, target, data):
    path = PurePosixPath(source)
    name = path.name
    if path.parts[0] not in {"payload", "runtime"}:
        raise ValueError("Payload must be under payload/ or runtime/: " + source)
    if any(part.lower() in FORBIDDEN_PATH_PARTS for part in path.parts):
        raise ValueError("Forbidden payload directory: " + source)
    if name != PurePosixPath(target).name:
        raise ValueError("Payload basename must match its deployed target: " + source)
    elf = None
    if re.fullmatch(r"(?:gc2093|imx675)\.ko\.xz", name):
        if path.parts[0] != "payload":
            raise ValueError("Driver must be under payload/")
        decompressor = lzma.LZMADecompressor()
        try:
            elf = decompressor.decompress(data, max_length=MAX_BINARY_BYTES + 1)
        except lzma.LZMAError as error:
            raise ValueError("Invalid compressed kernel module") from error
        if len(elf) > MAX_BINARY_BYTES or not decompressor.eof or decompressor.unused_data:
            raise ValueError("Compressed kernel module exceeds bounds or has trailing streams")
    elif re.fullmatch(r"(?:gc2093|imx675)_transcend\.dtbo", name):
        if path.parts[0] != "payload" or len(data) < 40 or data[:4] != b"\xd0\x0d\xfe\xed":
            raise ValueError("Expected compiled Device Tree overlay: " + source)
        total = struct.unpack_from(">I", data, 4)[0]
        if total < 40 or total != len(data):
            raise ValueError("Invalid DTBO total size")
    elif re.fullmatch(r"libcamera(?:-base)?\.so(?:\.\d+)*", name) or name in {"ipa_rpi_pisp.so", "raspberrypi_ipa_proxy"}:
        if path.parts[0] != "runtime":
            raise ValueError("Userspace ELF must be under runtime/")
        elf = data
    elif name == PurePosixPath(NEW_LDCONF).name:
        if path.parts[0] != 'runtime' or target != NEW_LDCONF or len(data) > 512:
            raise ValueError('Invalid runtime loader configuration')
    elif name == "ipa_rpi_pisp.so.sign":
        if path.parts[0] != "runtime" or not data or len(data) > 65536:
            raise ValueError("Invalid IPA signature payload")
    elif name in {"gc2093.json", "imx675.json"}:
        if path.parts[0] != "runtime":
            raise ValueError("Tuning must be under runtime/")
        from ecm import official_runtime
        original_ecm300 = (source == 'runtime/official-0.8/imx675.json' and target == official_runtime.TUNING
                           and _digest(data) == official_runtime.DIGEST)
        if b"\r" in data and not original_ecm300:
            raise ValueError("Tuning payload must already use LF; do not alter its verified hash")
        try:
            if not isinstance(json.loads(data.decode("utf-8")), dict):
                raise ValueError("Tuning payload must be a JSON object")
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Invalid tuning JSON payload") from error
    else:
        raise ValueError("Payload basename/type is not allowed: " + source)
    if elf is not None:
        if PRIVATE_KEY.search(elf):
            raise ValueError("Private key material found inside binary: " + source)
        debug = _elf_debug_sections(elf)
        if debug:
            raise ValueError("Debug sections forbidden in all export modes: " + source + ": " + ", ".join(debug))


def _release_gate(manifest, engineering):
    gates = manifest.get("release_gates")
    if not isinstance(gates, dict) or not REQUIRED_GATES.issubset(gates):
        raise ValueError("Required release gates are missing")
    if any(type(value) is not bool for value in gates.values()):
        raise ValueError("Release gates must contain explicit booleans")
    pending = [name for name, complete in gates.items() if not complete]
    if not engineering and (manifest.get("partner_release_ready") is not True or pending):
        raise ValueError("Partner release is not approved; pending gates: " + ", ".join(pending))
    return pending


def _members(bundle, manifest, engineering):
    files = {}
    for relative in ("install.sh", "launcher.py", "README_zh-TW.txt", "README_en.txt"):
        data = _text(_safe_regular(bundle, relative, MAX_TEXT_BYTES), relative)
        if engineering and relative.startswith("README_"):
            banner = ("工程候選版：僅供內部驗證，尚未核准交付合作方。\n\n" if "zh-TW" in relative else
                      "ENGINEERING CANDIDATE: internal validation only; not approved for partner delivery.\n\n")
            data = banner.encode("utf-8") + data
        files[relative] = (data, 0o755 if relative == "install.sh" else 0o644)
    module_root = bundle / "ecm"
    names = {p.name for p in module_root.glob("*.py")}
    if not REQUIRED_MODULES.issubset(names):
        raise ValueError("Required installer modules are missing: " + ", ".join(sorted(REQUIRED_MODULES - names)))
    for name in sorted(names):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.py", name):
            raise ValueError("Invalid installer module name")
        relative = "ecm/" + name
        files[relative] = (_text(_safe_regular(bundle, relative, MAX_TEXT_BYTES), relative), 0o644)
    license_root = bundle / "licenses"
    license_files = list(license_root.iterdir()) if license_root.is_dir() else []
    included = 0
    for path in sorted(license_files):
        name = path.name
        if not (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*\.(?:txt|md)", name) or name in {"LICENSE", "COPYING", "NOTICE"}):
            continue
        relative = "licenses/" + name
        files[relative] = (_text(_safe_regular(bundle, relative, MAX_TEXT_BYTES), relative), 0o644)
        included += 1
    if not included:
        raise ValueError("No allowlisted license/notice files")
    from ecm import hello_runtime
    if any(row['id'] == hello_runtime.CHOICE for row in manifest.get('manager', {}).get('runtimes', [])):
        library = _safe_regular(bundle, hello_runtime.SOURCE, MAX_BINARY_BYTES)
        if _digest(library) != hello_runtime.SHA256:
            raise ValueError('Private hello library checksum differs')
        files[hello_runtime.SOURCE] = (library, 0o644)
    entries = catalog_entries(manifest)
    for entry in entries:
        if "source" not in entry:
            continue
        relative = entry["source"]
        data = _safe_regular(bundle, relative, MAX_BINARY_BYTES)
        if _digest(data) != entry["sha256"]:
            raise ValueError("Payload changed after manifest validation: " + relative)
        _payload_type(relative, entry["target"], data)
        if relative in files and files[relative][0] != data:
            raise ValueError("Conflicting duplicate archive member")
        files[relative] = (data, 0o644)
    exported_manifest = dict(manifest)
    if engineering:
        exported_manifest["release_status"] = "engineering_candidate"
        exported_manifest["partner_release_ready"] = False
    files["manifest.json"] = ((json.dumps(exported_manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o644)
    return files


def package_release(bundle: Path, output_dir: Path, engineering=False):
    bundle, output_dir = Path(bundle), Path(output_dir)
    if bundle.is_symlink():
        raise ValueError("Bundle root cannot be a symlink")
    manifest = load_manifest(bundle, verify=True)
    pending = _release_gate(manifest, engineering)
    members = _members(bundle, manifest, engineering)
    label = "ENGINEERING-CANDIDATE-NOT-FOR-PARTNER" if engineering else "PARTNER"
    basename = manifest["release_id"] + "-" + label
    archive = output_dir / (basename + ".zip")
    checksum = output_dir / (basename + ".zip.sha256")
    report = output_dir / (basename + ".report.json")
    for path in (output_dir, *output_dir.parents):
        if path.is_symlink():
            raise ValueError("Output directory cannot contain symlinks")
    output_dir.mkdir(parents=True, exist_ok=True)
    if any(p.exists() or p.is_symlink() for p in (archive, checksum, report)):
        raise ValueError("Refusing to overwrite an existing release artifact")
    temporary = output_dir / (".package-" + uuid.uuid4().hex + ".tmp")
    try:
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
            for relative, (data, mode) in sorted(members.items()):
                info = zipfile.ZipInfo(relative, (2026, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | mode) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                output.writestr(info, data)
        # Reopen the exact archive and verify its inventory, bytes, modes, and CRCs.
        with zipfile.ZipFile(temporary) as check:
            if set(check.namelist()) != set(members) or len(check.namelist()) != len(members) or check.testzip():
                raise ValueError("Exported archive inventory or CRC verification failed")
            for name, (expected, mode) in members.items():
                info = check.getinfo(name)
                if check.read(name) != expected or stat.S_IMODE(info.external_attr >> 16) != mode:
                    raise ValueError("Exported archive content/mode differs: " + name)
        digest = _digest(temporary.read_bytes())
        record = {"schema_version": 1, "release_id": manifest["release_id"], "mode": "engineering" if engineering else "partner",
                  "partner_release_ready": not engineering, "pending_gates": pending, "archive": archive.name,
                  "sha256": digest, "size": temporary.stat().st_size,
                  "files": [{"path": name, "sha256": _digest(data), "size": len(data), "mode": oct(mode)}
                            for name, (data, mode) in sorted(members.items())]}
        # Exclusive creation also protects against a second concurrent packager.
        with archive.open("xb") as final, temporary.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                final.write(chunk)
        with checksum.open("x", encoding="utf-8", newline="\n") as target:
            target.write(digest + "  " + archive.name + "\n")
        with report.open("x", encoding="utf-8", newline="\n") as target:
            json.dump(record, target, ensure_ascii=False, indent=2)
            target.write("\n")
        return {"archive": str(archive), "checksum": str(checksum), "report": str(report),
                "sha256": digest, "mode": record["mode"], "pending_gates": pending}
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--engineering", action="store_true", help="Clearly labelled internal engineering export; integrity/debug checks still apply")
    args = parser.parse_args()
    try:
        result = package_release(args.bundle, args.output_dir, args.engineering)
    except (OSError, ValueError) as error:
        parser.exit(2, "PACKAGE STOPPED: " + str(error) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
