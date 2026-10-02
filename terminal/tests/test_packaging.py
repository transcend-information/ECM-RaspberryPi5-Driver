import copy
import hashlib
import json
import lzma
from pathlib import Path
import stat
import struct
import tempfile
import unittest
import zipfile

from tools.package_release import package_release, REQUIRED_MODULES, REQUIRED_GATES


def elf(debug=False, machine=183):
    names = b"\0.shstrtab\0.text\0" + (b".debug_info\0" if debug else b"")
    count = 4 if debug else 3
    header = bytearray(64)
    header[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHI", header, 16, 1, machine, 1)
    struct.pack_into("<Q", header, 40, 64)
    struct.pack_into("<HHHHHH", header, 52, 64, 0, 0, 64, count, 1)
    sections = bytearray(count * 64)
    struct.pack_into("<II", sections, 64, 1, 3)
    struct.pack_into("<QQ", sections, 64 + 24, 64 + len(sections), len(names))
    struct.pack_into("<II", sections, 128, 11, 1)
    if debug:
        struct.pack_into("<II", sections, 192, names.index(b".debug_info"), 1)
    return bytes(header + sections) + names


def dtbo():
    return struct.pack(">10I", 0xD00DFEED, 40, 40, 40, 40, 17, 16, 0, 0, 0)


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bundle = Path(self.temp.name) / "bundle"
        self.out = Path(self.temp.name) / "artifacts"
        self.bundle.mkdir()
        for name, content in (("install.sh", b"#!/bin/sh\r\npython3 launcher.py\r\n"),
                              ("launcher.py", b"print('fixture')\r\n"),
                              ("README_zh-TW.txt", "測試安裝包\r\n".encode()),
                              ("README_en.txt", b"Test installer\r\n"),
                              ("licenses/NOTICE.txt", b"Licenses and source offer fixture\r\n")):
            self.write(name, content)
        for name in REQUIRED_MODULES:
            self.write("ecm/" + name, b"# fixture module\r\n")
        self.manifest = {"schema_version": 1, "release_id": "ecm-test-1.0.0", "partner_release_ready": True,
                         "release_status": "partner_release", "release_gates": {key: True for key in REQUIRED_GATES},
                         "profiles": {"gc2093": {"available": True, "sensor": "gc2093", "module_name": "gc2093",
                                    "overlay_name": "gc2093_transcend", "kernel": "6.12-test", "files": []},
                                      "imx675": {"available": False, "files": []}},
                         "runtime": {"available": True, "supported_profiles": ["gc2093"], "files": []}}
        profile = self.manifest["profiles"]["gc2093"]["files"]
        self.entry(profile, "payload/6.12-test/gc2093/gc2093.ko.xz", "/lib/modules/6.12-test/updates/transcend/gc2093.ko.xz", lzma.compress(elf()))
        self.entry(profile, "payload/6.12-test/gc2093/gc2093_transcend.dtbo", "/boot/firmware/overlays/gc2093_transcend.dtbo", dtbo())
        self.runtime = self.manifest["runtime"]["files"]
        self.entry(self.runtime, "runtime/stack/libcamera.so.0.5.2", "/usr/local/lib/aarch64-linux-gnu/libcamera.so.0.5.2", elf())
        self.entry(self.runtime, "runtime/stack/ipa_rpi_pisp.so.sign", "/usr/local/lib/aarch64-linux-gnu/libcamera/ipa/ipa_rpi_pisp.so.sign", b"BINARY-SIGNATURE")
        self.entry(self.runtime, "runtime/stack/gc2093.json", "/usr/local/share/libcamera/ipa/rpi/pisp/gc2093.json", b'{"version":2}\n')
        self.entry(self.runtime, "runtime/stack/libcamera-base.so.0.5.2", "/usr/local/lib/aarch64-linux-gnu/libcamera-base.so.0.5.2", elf())
        self.entry(self.runtime, "runtime/stack/ipa_rpi_pisp.so", "/usr/local/lib/aarch64-linux-gnu/libcamera/ipa/ipa_rpi_pisp.so", elf())
        self.entry(self.runtime, "runtime/stack/raspberrypi_ipa_proxy", "/usr/local/libexec/libcamera/raspberrypi_ipa_proxy", elf())
        for library in ("libcamera", "libcamera-base"):
            for name, referent in ((library + ".so", library + ".so.0.5"), (library + ".so.0.5", library + ".so.0.5.2")):
                self.runtime.append({"target": "/usr/local/lib/aarch64-linux-gnu/" + name, "source_symlink": referent,
                                     "sha256": hashlib.sha256(elf()).hexdigest()})
        self.save()

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, data):
        path = self.bundle / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def entry(self, entries, source, target, data):
        self.write(source, data)
        entries.append({"source": source, "target": target, "mode": 0o644, "sha256": hashlib.sha256(data).hexdigest()})

    def save(self):
        self.write("manifest.json", (json.dumps(self.manifest, indent=2) + "\r\n").encode())

    def change_payload(self, entry, content):
        self.write(entry["source"], content)
        entry["sha256"] = hashlib.sha256(content).hexdigest()
        # Update declared runtime links too, since they refer to the same bytes.
        if entry is self.runtime[0]:
            for other in self.runtime:
                if "source_symlink" in other and other["target"].startswith("/usr/local/lib/aarch64-linux-gnu/libcamera.so"):
                    other["sha256"] = entry["sha256"]
        self.save()

    def test_partner_allowlist_modes_lf_and_sidecars(self):
        for name in ("tests/internal_test.py", "tools/assembler.py", "records/private.json", "CONTRACT.md", "ecm/__pycache__/code.pyc",
                     "payload/6.12-test/gc2093/gc2093.c", "runtime/stack/gc2093.dts", ".git/config", "licenses/private.key",
                     "licenses/driver.c", "docs/internal-plan.md"):
            self.write(name, b"MUST-NOT-EXPORT")
        result = package_release(self.bundle, self.out)
        archive = Path(result["archive"])
        self.assertTrue(archive.name.endswith("-PARTNER.zip"))
        with zipfile.ZipFile(archive) as content:
            names = content.namelist()
            for name in names:
                self.assertNotIn(b"MUST-NOT-EXPORT", content.read(name))
                mode = stat.S_IMODE(content.getinfo(name).external_attr >> 16)
                self.assertEqual(mode, 0o755 if name == "install.sh" else 0o644)
                self.assertEqual(content.getinfo(name).create_system, 3)
                if name.endswith((".sh", ".py", ".txt", ".json")):
                    self.assertNotIn(b"\r", content.read(name))
            self.assertNotIn("runtime/stack/libcamera.so.0.5", names)
            self.assertIn("runtime/stack/libcamera.so.0.5.2", names)
            self.assertTrue(json.loads(content.read("manifest.json"))["partner_release_ready"])
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertEqual(digest, result["sha256"])
        self.assertTrue(Path(result["checksum"]).read_text().startswith(digest))
        record = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
        self.assertEqual(record["sha256"], digest)
        self.assertEqual(record["mode"], "partner")
        with self.assertRaisesRegex(ValueError, "overwrite"):
            package_release(self.bundle, self.out)

    def test_partner_gate_fails_engineering_clearly_labelled(self):
        self.manifest["release_gates"]["terminal_hardware_deployment"] = False
        self.manifest["partner_release_ready"] = False
        self.save()
        with self.assertRaisesRegex(ValueError, "not approved"):
            package_release(self.bundle, self.out)
        self.assertFalse(self.out.exists())
        result = package_release(self.bundle, self.out, engineering=True)
        self.assertIn("ENGINEERING-CANDIDATE-NOT-FOR-PARTNER", result["archive"])
        with zipfile.ZipFile(result["archive"]) as content:
            self.assertIn(b"not approved for partner", content.read("README_en.txt"))
            self.assertIn("尚未核准交付合作方", content.read("README_zh-TW.txt").decode())
            exported = json.loads(content.read("manifest.json"))
            self.assertFalse(exported["partner_release_ready"])
            self.assertEqual(exported["release_status"], "engineering_candidate")

    def test_partner_ready_flag_alone_is_not_sufficient(self):
        self.manifest["release_gates"]["restore_on_hardware"] = False
        self.save()
        with self.assertRaisesRegex(ValueError, "not approved"):
            package_release(self.bundle, self.out)

    def test_missing_or_string_gates_rejected_even_engineering(self):
        del self.manifest["release_gates"]["restore_on_hardware"]
        self.save()
        with self.assertRaisesRegex(ValueError, "missing"):
            package_release(self.bundle, self.out, True)
        self.manifest["release_gates"]["restore_on_hardware"] = "true"
        self.save()
        with self.assertRaisesRegex(ValueError, "booleans"):
            package_release(self.bundle, self.out, True)

    def test_payload_tamper_rejected_all_modes(self):
        self.write(self.runtime[0]["source"], b"tampered")
        for engineering in (False, True):
            with self.assertRaisesRegex(ValueError, "hash differs"):
                package_release(self.bundle, self.out, engineering)

    def test_manifest_traversal_rejected(self):
        entry = self.manifest["profiles"]["gc2093"]["files"][0]
        outside = self.bundle.parent / "gc2093.ko.xz"
        outside.write_bytes(lzma.compress(elf()))
        entry["source"] = "../gc2093.ko.xz"
        entry["sha256"] = hashlib.sha256(outside.read_bytes()).hexdigest()
        self.save()
        with self.assertRaisesRegex(ValueError, "inside bundle"):
            package_release(self.bundle, self.out, True)

    def test_manifest_source_extension_rejected_even_when_hash_matches(self):
        entry = self.manifest["profiles"]["gc2093"]["files"][0]
        entry["source"] = "payload/6.12-test/gc2093/gc2093.c"
        self.change_payload(entry, b"int driver_source(void) { return 0; }")
        with self.assertRaisesRegex(ValueError, "basename"):
            package_release(self.bundle, self.out, True)

    def test_elf_debug_rejected_in_all_modes(self):
        self.change_payload(self.runtime[0], elf(debug=True))
        for engineering in (False, True):
            with self.assertRaisesRegex(ValueError, "Debug sections"):
                package_release(self.bundle, self.out, engineering)

    def test_compressed_module_debug_rejected(self):
        entry = self.manifest["profiles"]["gc2093"]["files"][0]
        self.change_payload(entry, lzma.compress(elf(debug=True)))
        with self.assertRaisesRegex(ValueError, "Debug sections"):
            package_release(self.bundle, self.out, True)

    def test_fake_binary_and_wrong_architecture_rejected(self):
        self.change_payload(self.runtime[0], b"int source_disguised_as_library;")
        with self.assertRaisesRegex(ValueError, "ELF64"):
            package_release(self.bundle, self.out, True)
        self.change_payload(self.runtime[0], elf(machine=62))
        with self.assertRaisesRegex(ValueError, "AArch64"):
            package_release(self.bundle, self.out, True)

    def test_private_key_material_rejected(self):
        self.write("licenses/NOTICE.txt", b"-----BEGIN OPENSSH PRIVATE KEY-----\nsecret\n-----END OPENSSH PRIVATE KEY-----")
        with self.assertRaisesRegex(ValueError, "Private key"):
            package_release(self.bundle, self.out, True)

    def test_tuning_crlf_not_silently_modified(self):
        self.change_payload(self.runtime[2], b'{"version":2}\r\n')
        with self.assertRaisesRegex(ValueError, "already use LF"):
            package_release(self.bundle, self.out, True)


if __name__ == "__main__":
    unittest.main()
