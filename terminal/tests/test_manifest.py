"""Reject unsafe/incomplete partner payload manifests before deployment."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from ecm.manifest import load_manifest


BUNDLE = Path(__file__).resolve().parents[1]


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.original = json.loads((BUNDLE / "manifest.json").read_text(encoding="utf-8"))
        self.temp = tempfile.TemporaryDirectory()
        self.bundle = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def load(self, document):
        (self.bundle / "manifest.json").write_text(json.dumps(document), encoding="utf-8")
        return load_manifest(self.bundle, verify=False)

    def test_delivery_payload_hashes_and_no_sensor_source_files(self):
        manifest = load_manifest(BUNDLE, verify=True)
        self.assertTrue(manifest["profiles"]["gc2093"]["available"])
        forbidden = {".c", ".cpp", ".cc", ".cxx", ".h", ".hpp", ".dts", ".dtsi"}
        for name in ("payload", "runtime"):
            for path in (BUNDLE / name).rglob("*"):
                self.assertNotIn(path.suffix.lower(), forbidden, str(path))
                self.assertNotIn(path.name, {"Makefile", "CMakeLists.txt", ".git"}, str(path))

    def test_source_parent_traversal_is_rejected(self):
        manifest = copy.deepcopy(self.original)
        manifest["profiles"]["gc2093"]["files"][0]["source"] = "../private-driver.ko.xz"
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_absolute_source_is_rejected(self):
        manifest = copy.deepcopy(self.original)
        manifest["profiles"]["gc2093"]["files"][0]["source"] = "/tmp/driver.ko.xz"
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_target_traversal_is_rejected(self):
        manifest = copy.deepcopy(self.original)
        manifest["profiles"]["gc2093"]["files"][0]["target"] = "/lib/modules/../../etc/ld.so.preload"
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_duplicate_target_is_rejected(self):
        manifest = copy.deepcopy(self.original)
        manifest["runtime"]["files"].append(copy.deepcopy(manifest["runtime"]["files"][0]))
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_driver_missing_dtbo_is_rejected(self):
        manifest = copy.deepcopy(self.original)
        manifest["profiles"]["gc2093"]["files"] = manifest["profiles"]["gc2093"]["files"][:1]
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_original_imx675_explicit_unversioned_policy_is_accepted(self):
        loaded = self.load(copy.deepcopy(self.original))
        profile = loaded["profiles"]["imx675"]
        self.assertEqual(profile["version_policy"], "srcversion_and_payload")
        self.assertIsNone(profile["module_version"])
        self.assertTrue(profile["module_srcversion"])

    def test_unversioned_policy_requires_known_srcversion(self):
        manifest = copy.deepcopy(self.original)
        manifest["profiles"]["imx675"]["module_srcversion"] = ""
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_available_runtime_requires_complete_stack(self):
        manifest = copy.deepcopy(self.original)
        manifest["runtime"]["files"] = [next(entry for entry in manifest["runtime"]["files"]
                                              if entry["target"].endswith("gc2093.json"))]
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_missing_ipa_signature_is_rejected(self):
        manifest = copy.deepcopy(self.original)
        manifest["runtime"]["files"] = [entry for entry in manifest["runtime"]["files"]
                                          if not entry["target"].endswith(".sign")]
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_runtime_cannot_claim_undeclared_sensor(self):
        manifest = copy.deepcopy(self.original)
        manifest["runtime"]["supported_profiles"] = ["unknown-sensor"]
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_regular_payload_cannot_be_world_writable(self):
        manifest = copy.deepcopy(self.original)
        manifest["profiles"]["gc2093"]["files"][0]["mode"] = 0o777
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_runtime_link_cycle_is_rejected(self):
        manifest = copy.deepcopy(self.original)
        links = [entry for entry in manifest["runtime"]["files"]
                 if "source_symlink" in entry and "/libcamera.so" in entry["target"]]
        self.assertGreaterEqual(len(links), 2)
        links[0]["source_symlink"] = Path(links[1]["target"]).name
        links[1]["source_symlink"] = Path(links[0]["target"]).name
        with self.assertRaises(ValueError):
            self.load(manifest)

    def test_runtime_link_referent_hash_must_match(self):
        manifest = copy.deepcopy(self.original)
        entry = next(entry for entry in manifest["runtime"]["files"] if "source_symlink" in entry)
        entry["sha256"] = "f" * 64
        with self.assertRaises(ValueError):
            self.load(manifest)


if __name__ == "__main__":
    unittest.main()
