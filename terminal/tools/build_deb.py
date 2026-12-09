"""Internal builder: Debian installs the tool and launcher, never a live camera."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecm.manifest import load_manifest
from tools.package_release import _members, _release_gate, _safe_regular, _text, MAX_TEXT_BYTES

PACKAGE = "transcend-ecm-terminal"
VERSION = "0.2.0~rc6-5"
PREFIX = "usr/lib/" + PACKAGE


def prepare(bundle, stage, engineering):
    bundle, stage = Path(bundle), Path(stage)
    if stage.exists():
        raise ValueError("Debian staging directory must be new")
    manifest = load_manifest(bundle, verify=True)
    pending = _release_gate(manifest, engineering)
    members = _members(bundle, manifest, engineering)
    files = {PREFIX + "/" + name: value for name, value in members.items()}
    for source, target, mode in (
        ("packaging/ecm-camera", "usr/bin/ecm-camera", 0o755),
        ("packaging/debian/ecm-selected-target.service", "usr/lib/systemd/system/ecm-selected-target.service", 0o644),
        ("packaging/debian/ecm-selected-target-generator", "usr/lib/systemd/system-generators/ecm-selected-target-generator", 0o755),
        ("packaging/terminal-hello", PREFIX + "/terminal-hello", 0o755),
        ("packaging/terminal-hello.bash", PREFIX + "/terminal-hello.bash", 0o644),
        ("packaging/debian/ecm-for-raspberry-pi.desktop", "usr/share/applications/transcend-ecm-terminal.desktop", 0o644),
        ("packaging/DEB_USAGE_zh-TW.txt", "usr/share/doc/" + PACKAGE + "/DEB_USAGE_zh-TW.txt", 0o644),
    ):
        files[target] = (_text(_safe_regular(bundle, source, MAX_TEXT_BYTES), source), mode)
    icon = "packaging/icons/transcend-ecm-camera.png"
    files["usr/share/icons/hicolor/128x128/apps/transcend-ecm-camera.png"] = (_safe_regular(bundle, icon, 128 * 1024), 0o644)
    control = _text(_safe_regular(bundle, "packaging/debian/control", MAX_TEXT_BYTES), "control").decode()
    expected = {"Package": PACKAGE, "Version": VERSION, "Architecture": "arm64"}
    for key, value in expected.items():
        if not re.search(r"^" + key + r": " + re.escape(value) + r"$", control, re.M):
            raise ValueError("Debian control identity differs: " + key)
    for field in ('Conflicts','Replaces'):
        if re.findall(r'^'+field+r': (.+)$',control,re.M)!=['transcend-ecm100-partner']:
            raise ValueError('Only the Partner Edition can be replaced')
    if re.search(r"^(Pre-Depends|Breaks):",control,re.M):
        raise ValueError("Unexpected Debian transition")
    installed_kib = (sum(len(data) for data, _ in files.values()) + 1023) // 1024
    control = control.rstrip() + "\nInstalled-Size: " + str(installed_kib) + "\n"
    files["DEBIAN/control"] = (control.encode(), 0o644)
    notice = members.get("licenses/NOTICE.txt")
    if notice is None:
        raise ValueError("Component license notice is required")
    files["usr/share/doc/" + PACKAGE + "/copyright"] = notice
    checksums = "".join(
        hashlib.md5(data).hexdigest() + "  " + name + "\n"
        for name, (data, _) in sorted(files.items()) if not name.startswith("DEBIAN/")
    )
    files["DEBIAN/md5sums"] = (checksums.encode(), 0o644)
    # The allowlist intentionally contains no maintainer scripts, boot targets,
    # live modules, live runtime, apt hooks or legacy package paths.
    for relative, (data, mode) in files.items():
        path = stage / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.chmod(path, mode)
    return {"package": PACKAGE, "version": VERSION, "architecture": "arm64",
            "engineering": engineering, "pending_gates": pending,
            "files": [{"path": name, "sha256": hashlib.sha256(data).hexdigest(),
                       "mode": oct(mode), "size": len(data)}
                      for name, (data, mode) in sorted(files.items())]}


def build(bundle, output_dir, engineering):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    if any(p.is_symlink() for p in (output_dir, *output_dir.parents)):
        raise ValueError("Output directory cannot contain symlinks")
    label = ""  # Candidate status is carried by the Debian ~rc version and release report.
    basename = PACKAGE + "_" + VERSION + "_arm64" + label
    output = output_dir / (basename + ".deb")
    if any(p.exists() for p in (output, Path(str(output) + ".sha256"), output_dir / (basename + ".report.json"))):
        raise ValueError("Refusing to overwrite an existing Debian package")
    with tempfile.TemporaryDirectory(prefix="transcend-ecm-deb-") as temp:
        stage = Path(temp) / "root"
        record = prepare(bundle, stage, engineering)
        desktop = stage / "usr/share/applications/transcend-ecm-terminal.desktop"
        subprocess.run(["desktop-file-validate", str(desktop)], check=True)
        built = Path(temp) / "package.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(stage), str(built)], check=True)
        readback = Path(temp) / "readback"
        subprocess.run(["dpkg-deb", "--raw-extract", str(built), str(readback)], check=True)
        actual = {p.relative_to(readback).as_posix() for p in readback.rglob("*") if p.is_file()}
        if actual != {item["path"] for item in record["files"]}:
            raise ValueError("Debian package inventory differs after round trip")
        for item in record["files"]:
            path = readback / item["path"]
            if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
                raise ValueError("Debian package content differs: " + item["path"])
            if oct(path.stat().st_mode & 0o777) != item["mode"]:
                raise ValueError("Debian package mode differs: " + item["path"])
        data = built.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        with output.open("xb") as target:
            target.write(data)
    record.update(sha256=digest, size=len(data), archive=output.name)
    Path(str(output) + ".sha256").write_text(digest + "  " + output.name + "\n", encoding="utf-8")
    (output_dir / (basename + ".report.json")).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return {"deb": str(output), "sha256": digest, "pending_gates": record["pending_gates"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--engineering", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(args.bundle, args.output_dir, args.engineering), indent=2))


if __name__ == "__main__":
    main()
