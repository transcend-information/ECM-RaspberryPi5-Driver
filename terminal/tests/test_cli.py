"""Acceptance gates for passive verification and explicit camera testing."""
import argparse
import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ecm import cli


class CliVerificationTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {"profiles": {"gc2093": {
            "product": "ECM100", "sensor": "gc2093", "available": True,
            "hardware_validated": True, "mode": "1928 x 1088 / RAW10", "port": "CSI1",
            "module_version": "660-verified", "module_srcversion": "ABC123",
            "link_frequency_hz": 660000000, "overlay_name": "gc2093_transcend"}},
            "runtime": {"available": True, "supported_profiles": ["gc2093"]}}
        self.snapshot = {
            "sensor": "gc2093", "findings": [], "busy": [],
            "actual": {"model": "Raspberry Pi 5 Model B", "architecture": "aarch64",
                       "kernel": "6.12.25+rpt-rpi-2712", "os_id": "debian", "os_version": "12",
                       "runtime_payload_matches": True, "runtime_resolution_matches": True,
                       "app_abi_matches": True, "runtime_override_names": []},
            "module": {"loaded_version": "660-verified", "loaded_srcversion": "ABC123",
                       "bindings": ["11-0037"], "loaded_identity_matches": True,
                       "disk_payload_matches": True},
            "boot": {"overlays": ["gc2093_transcend"], "target_live_matches": True,
                     "live_frequency_hz": [660000000], "live_sensor": ["gc2093"],
                     "live_nodes": [{"sensor": "gc2093", "link_frequency_hz": [660000000]}]},
            "management": {"status": "managed_matching"},
            "file_states": [{"component": "driver", "match": True}, {"component": "runtime", "match": True}],
            "summary": {"capture_validation": "not_performed"},
        }

    def verify(self):
        with patch.object(cli, "scan", return_value=copy.deepcopy(self.snapshot)):
            return cli.verify(self.manifest, "gc2093")["verification"]

    def test_healthy_passive_verification_does_not_claim_image_test(self):
        result = self.verify()
        self.assertTrue(result["passed"])
        self.assertIn(result["image_test"], ("not_run", "not_performed"))

    def test_loaded_module_without_device_binding_cannot_pass(self):
        self.snapshot["module"]["bindings"] = []
        self.assertFalse(self.verify()["passed"])

    def test_correct_files_but_other_loaded_runtime_cannot_pass(self):
        self.snapshot["actual"]["runtime_resolution_matches"] = False
        self.assertFalse(self.verify()["passed"])

    def test_loaded_driver_with_changed_disk_files_cannot_pass(self):
        self.snapshot["module"]["disk_payload_matches"] = False
        self.snapshot["file_states"][0]["match"] = False
        self.assertFalse(self.verify()["passed"])

    def test_matching_frequency_from_other_sensor_does_not_prove_target(self):
        self.snapshot["boot"].update(target_live_matches=False, live_sensor=["imx675"],
            live_nodes=[{"sensor": "imx675", "link_frequency_hz": [660000000]}])
        self.assertFalse(self.verify()["passed"])

    def test_missing_expected_module_identity_is_not_a_match(self):
        for name in ("module_version", "module_srcversion"):
            self.manifest["profiles"]["gc2093"].pop(name)
        self.snapshot["module"].update(loaded_version=None, loaded_srcversion=None,
                                     loaded_identity_matches=False)
        self.assertFalse(self.verify()["passed"])

    def test_runtime_override_needs_confirmation_before_verify_pass(self):
        self.snapshot["actual"]["runtime_override_names"] = ["LIBCAMERA_RPI_TUNING_FILE"]
        self.assertFalse(self.verify()["passed"])

    def test_unavailable_profile_is_not_reported_as_verified(self):
        self.manifest["profiles"]["gc2093"]["available"] = False
        self.assertFalse(self.verify()["passed"])

    def test_explicit_unversioned_profile_uses_known_srcversion_and_payload(self):
        profile = self.manifest["profiles"]["gc2093"]
        profile.update(module_version=None, version_policy="srcversion_and_payload")
        self.snapshot["module"].update(loaded_version=None)
        self.assertTrue(self.verify()["passed"])
        self.snapshot["module"]["disk_payload_matches"] = False
        self.assertFalse(self.verify()["passed"])

    def test_unversioned_profile_without_policy_or_srcversion_cannot_pass(self):
        profile = self.manifest["profiles"]["gc2093"]
        profile.update(module_version=None)
        self.snapshot["module"].update(loaded_version=None)
        self.assertFalse(self.verify()["passed"])
        profile.update(version_policy="srcversion_and_payload", module_srcversion=None)
        self.snapshot["module"]["loaded_srcversion"] = None
        self.assertFalse(self.verify()["passed"])

    def test_render_english_is_english_and_image_is_not_run(self):
        output = io.StringIO()
        with redirect_stdout(output):
            cli.render(self.manifest, self.snapshot, "en")
        text = output.getvalue()
        self.assertIn("Not run", text)
        self.assertFalse(any("\u4e00" <= character <= "\u9fff" for character in text))
        self.assertNotIn("managed_matching", text)

    def test_chinese_summary_translates_management_state(self):
        output = io.StringIO()
        with redirect_stdout(output):
            cli.render(self.manifest, self.snapshot, "zh-TW")
        self.assertIn("尚未執行", output.getvalue())
        self.assertNotIn("managed_matching", output.getvalue())


class CliCaptureTests(unittest.TestCase):
    setUp = CliVerificationTests.setUp

    def capture(self, output, runner):
        args = argparse.Namespace(sensor="gc2093", lang="en", kind="capture", yes=True,
                                  output=output, json=True)
        stream = io.StringIO()
        with patch.object(cli.sys, "platform", "linux"), \
             patch.object(cli, "scan", return_value=copy.deepcopy(self.snapshot)), \
             patch.object(cli.shutil, "which", return_value="/usr/bin/rpicam-still"), \
             patch.object(cli, "run", side_effect=runner), \
             patch.object(cli, "save_log", return_value=None), redirect_stdout(stream):
            result = cli.camera_test(args, self.manifest)
        return result, stream.getvalue()

    def test_capture_exit_zero_without_file_cannot_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            result, output = self.capture(Path(directory), lambda *args, **kwargs: {
                "returncode": 0, "stdout": "", "stderr": "", "timed_out": False})
        self.assertNotEqual(result, 0)
        self.assertNotEqual(json.loads(output).get("result"), "passed")

    def test_capture_exit_zero_with_non_jpeg_cannot_pass(self):
        def fake_camera(argv, timeout):
            Path(argv[argv.index("-o") + 1]).write_bytes(b"not a JPEG")
            return {"returncode": 0, "stdout": "", "stderr": "", "timed_out": False}
        with tempfile.TemporaryDirectory() as directory:
            result, output = self.capture(Path(directory), fake_camera)
        self.assertNotEqual(result, 0)
        self.assertNotEqual(json.loads(output).get("result"), "passed")

    def test_camera_failure_details_survive_operation_log_redaction(self):
        from ecm.diagnostics import save_operation
        with tempfile.TemporaryDirectory() as directory:
            result, output = self.capture(Path(directory), lambda *args, **kwargs: {
                "returncode": 2, "stdout": "", "stderr": "GC2093 start streaming failed: Invalid argument",
                "timed_out": False})
            self.assertNotEqual(result, 0)
            path = save_operation(json.loads(output), Path(directory) / "logs")
            saved = path.read_text(encoding="utf-8")
        self.assertIn("start streaming failed", saved)
        self.assertIn("Invalid argument", saved)

    def test_capture_does_not_overwrite_existing_same_second_image(self):
        captured = []
        def fake_camera(argv, timeout):
            target = Path(argv[argv.index("-o") + 1])
            captured.append(target)
            target.write_bytes(b"\xff\xd8\xff\xe0" + bytes(30) + b"\xff\xd9")
            return {"returncode": 0, "stdout": "", "stderr": "", "timed_out": False}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            existing = output / "capture-20260101-000000.jpg"
            existing.write_bytes(b"existing user image")
            with patch.object(cli.time, "strftime", return_value="capture-20260101-000000"):
                self.capture(output, fake_camera)
            self.assertTrue(captured)
            self.assertNotEqual(captured[0], existing)
            self.assertEqual(existing.read_bytes(), b"existing user image")


if __name__ == "__main__":
    unittest.main()
