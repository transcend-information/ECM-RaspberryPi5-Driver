import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ecm import common
from ecm.environment import _Reader, detect_sensor_state, inspect_environment


KERNEL = "6.12.25+rpt-rpi-2712"
MODULE = "/lib/modules/" + KERNEL + "/updates/transcend/gc2093.ko.xz"
OVERLAY = "/boot/firmware/overlays/gc2093_transcend.dtbo"
LIB = "/usr/local/lib/aarch64-linux-gnu/libcamera.so.0.5.2"
BASE = "/usr/local/lib/aarch64-linux-gnu/libcamera-base.so.0.5.2"
APP = "/usr/bin/libcamera-hello"


def digest(value):
    return hashlib.sha256(value).hexdigest()


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.responses = {
            ("uname", "-m"): (0, "aarch64\n"),
            ("uname", "-r"): (0, KERNEL + "\n"),
            ("getconf", "GNU_LIBC_VERSION"): (0, "glibc 2.36\n"),
            ("modinfo", "-F", "filename", "gc2093"): (0, MODULE),
            ("modinfo", "-F", "version", "gc2093"): (0, "reference-660"),
            ("modinfo", "-F", "srcversion", "gc2093"): (0, "ABCDEF"),
            ("modinfo", "-F", "vermagic", "gc2093"): (0, KERNEL + " aarch64"),
            (APP, "--version"): (0, "rpicam-apps build: v1.7.0 abc\nlibcamera build: v0.5.2+99-dirty"),
            ("ldd", APP): (0, "libcamera.so.0.5 => " + LIB + " (0x100)\nlibcamera-base.so.0.5 => " + BASE + " (0x200)\n"),
            ("ps", "-eo", "pid=,comm="): (0, "1 systemd\n20 sshd\n"),
        }

    def __call__(self, args, timeout=15, env=None):
        self.calls.append(tuple(args))
        value = self.responses.get(tuple(args), (1, ""))
        if isinstance(value, Exception):
            raise value
        if isinstance(value, dict):
            return value
        return {"returncode": value[0], "stdout": value[1], "stderr": "",
                "missing": False, "timed_out": False}


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.runner = FakeRunner()
        self.manifest = {
            "schema_version": 1, "release_id": "terminal-test", "baseline": {
                "model_prefix": "Raspberry Pi 5", "architecture": "aarch64",
                "kernel": KERNEL, "os_id": "debian", "os_version": "12",
                "glibc": "2.36", "app_version": "1.7.0"},
            "profiles": {"gc2093": {
                "sensor": "gc2093", "available": True, "architecture": "aarch64",
                "kernel": KERNEL, "module_name": "gc2093", "overlay_name": "gc2093_transcend",
                "module_version": "reference-660", "module_srcversion": "ABCDEF",
                "link_frequency_hz": 660000000, "files": [
                    {"target": MODULE, "source": "module", "sha256": digest(b"driver"), "mode": 420},
                    {"target": OVERLAY, "source": "overlay", "sha256": digest(b"overlay"), "mode": 420}]},
                "imx675": {"sensor": "imx675", "available": False, "files": [],
                           "architecture": "aarch64", "kernel": KERNEL, "module_name": "imx675"}},
            "runtime": {"available": True, "stack_id": "stack-test", "supported_profiles": ["gc2093"],
                        "app_soname": "libcamera.so.0.5", "files": [
                {"target": LIB, "source": "lib", "sha256": digest(b"camera"), "mode": 493},
                {"target": BASE, "source": "base", "sha256": digest(b"base"), "mode": 493}]}}
        self.write("/proc/device-tree/model", b"Raspberry Pi 5 Model B Rev 1.1\x00")
        self.write("/proc/sys/kernel/osrelease", KERNEL)
        self.write("/etc/os-release", 'ID=debian\nVERSION_ID="12"\nPRETTY_NAME="Debian GNU/Linux 12"\n')
        self.write("/boot/firmware/config.txt", "[all]\ndtoverlay=gc2093_transcend\n")

    def tearDown(self):
        self.temp.cleanup()

    def path(self, name):
        return self.root.joinpath(*Path(name).as_posix().lstrip("/").split("/"))

    def write(self, name, value):
        path = self.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else value.encode())
        return path

    def complete(self):
        for name, value in ((MODULE, b"driver"), (OVERLAY, b"overlay"), (LIB, b"camera"), (BASE, b"base"), (APP, b"app")):
            self.write(name, value)

    def loaded(self, version="reference-660"):
        self.write("/sys/module/gc2093/version", version)
        self.write("/sys/module/gc2093/srcversion", "ABCDEF")
        self.write("/sys/bus/i2c/drivers/gc2093/11-0037", "")
        node = "/proc/device-tree/axi/rp1/i2c@80000/gc2093@37/"
        self.write(node + "status", b"okay\x00")
        self.write(node + "port/endpoint/link-frequencies", (660000000).to_bytes(8, "big"))

    def inspect(self, action="check", sensor="gc2093"):
        return inspect_environment(self.manifest, sensor=sensor, action=action, root=self.root, runner=self.runner)

    @staticmethod
    def finding(report, code):
        return next(item for item in report["findings"] if item["code"] == code)

    def receipt(self):
        files = []
        for entry in self.manifest["profiles"]["gc2093"]["files"] + self.manifest["runtime"]["files"]:
            files.append({key: entry[key] for key in ("target", "sha256", "source_symlink") if key in entry})
        state = {"schema_version": 1, "release_id": "terminal-test", "operation_id": "op-1",
                 "sensor": "gc2093", "action": "install", "status": "deployed_pending_reboot",
                 "kernel": KERNEL, "runtime_stack_id": "stack-test", "files": files}
        self.write("/var/lib/transcend-ecm/state.json", json.dumps(state))
        self.write("/var/lib/transcend-ecm/receipts/op-1.json", json.dumps(state))
        return state

    def test_first_install_without_camera_is_not_blocked(self):
        report = self.inspect("install")
        self.assertEqual(report["summary"]["block_count"], 0)
        self.assertEqual(self.finding(report, "DRIVER_PAYLOAD_DIFF")["severity"], "REPAIR")
        self.assertEqual(self.finding(report, "SENSOR_BINDING_NOT_OBSERVED")["severity"], "INFO")
        self.assertEqual(report["management"]["status"], "not_installed")
        self.assertFalse(any("list-cameras" in argument for args in self.runner.calls for argument in args))
        self.assertFalse(any(args[0] in ("i2cdetect", "modprobe", "dmesg", "env") for args in self.runner.calls))

    def test_kernel_difference_only_blocks_driver_deployment(self):
        self.runner.responses[("uname", "-r")] = (0, "different-kernel")
        self.assertEqual(self.finding(self.inspect(), "KERNEL")["severity"], "WARN")
        self.assertEqual(self.finding(self.inspect("install"), "KERNEL")["severity"], "BLOCK")
        self.assertEqual(self.finding(self.inspect("runtime"), "KERNEL")["severity"], "WARN")

    def test_os_app_difference_warns_and_retains_runtime_evidence(self):
        self.complete()
        self.write("/etc/os-release", "ID=other\nVERSION_ID=99\n")
        self.runner.responses[(APP, "--version")] = (0, "rpicam-apps build: v1.8.0 abc\nlibcamera build: v0.5.2-test")
        report = self.inspect("install")
        self.assertEqual(report["summary"]["block_count"], 0)
        self.assertEqual(self.finding(report, "OS_ID")["severity"], "WARN")
        self.assertEqual(self.finding(report, "APP_VERSION")["severity"], "WARN")
        self.assertTrue(report["actual"]["app_abi_matches"])
        self.assertTrue(report["actual"]["runtime_resolution_matches"])

    def test_changed_hash_is_repair_not_false_match_even_same_version(self):
        self.complete()
        self.loaded()
        self.write(MODULE, b"different driver same version")
        report = self.inspect("install")
        self.assertTrue(report["module"]["loaded_identity_matches"])
        self.assertFalse(report["module"]["disk_payload_matches"])
        self.assertEqual(self.finding(report, "DRIVER_PAYLOAD_DIFF")["severity"], "REPAIR")
        self.assertEqual(self.finding(self.inspect("switch"), "DRIVER_PAYLOAD_DIFF")["severity"], "BLOCK")

    def test_disk_and_loaded_identities_are_separate(self):
        self.complete()
        self.loaded("older-version")
        report = self.inspect()
        self.assertTrue(report["module"]["disk_payload_matches"])
        self.assertFalse(report["module"]["loaded_identity_matches"])
        self.assertEqual(self.finding(report, "MODULE_PENDING_ACTIVATION")["severity"], "INFO")
        self.assertTrue(report["boot"]["target_live_matches"])

    def test_approved_unversioned_module_requires_explicit_policy_and_srcversion(self):
        self.complete()
        self.write("/sys/module/gc2093/srcversion", "ABCDEF")
        profile = self.manifest["profiles"]["gc2093"]
        profile["module_version"] = None
        self.assertFalse(self.inspect()["module"]["loaded_identity_matches"])
        profile["version_policy"] = "srcversion_and_payload"
        report = self.inspect()
        self.assertTrue(report["module"]["loaded_identity_matches"])
        self.assertTrue(report["module"]["disk_payload_matches"])
        self.write(MODULE, b"different disk artifact")
        report = self.inspect()
        self.assertTrue(report["module"]["loaded_identity_matches"])
        self.assertFalse(report["module"]["disk_payload_matches"])

    def test_unversioned_policy_rejects_missing_or_wrong_srcversion(self):
        profile = self.manifest["profiles"]["gc2093"]
        profile.update(module_version=None, version_policy="srcversion_and_payload")
        self.assertFalse(self.inspect()["module"]["loaded_identity_matches"])
        profile["module_srcversion"] = None
        self.assertFalse(self.inspect()["module"]["loaded_identity_matches"])
        profile["module_srcversion"] = "ABCDEF"
        self.write("/sys/module/gc2093/srcversion", "DIFFERENT")
        self.assertFalse(self.inspect()["module"]["loaded_identity_matches"])

    def test_unversioned_policy_does_not_accept_unexpected_version_or_implicit_null(self):
        profile = self.manifest["profiles"]["gc2093"]
        profile.update(module_version=None, version_policy="srcversion_and_payload")
        self.loaded("unexpected-version")
        self.assertFalse(self.inspect()["module"]["loaded_identity_matches"])
        self.path("/sys/module/gc2093/version").unlink()
        profile.pop("module_version")
        self.assertFalse(self.inspect()["module"]["loaded_identity_matches"])

    def test_versioned_policy_also_requires_nonempty_srcversion(self):
        self.write("/sys/module/gc2093/version", "reference-660")
        self.manifest["profiles"]["gc2093"]["module_srcversion"] = None
        self.assertFalse(self.inspect()["module"]["loaded_identity_matches"])

    def test_matching_artifacts_without_receipt_do_not_claim_origin(self):
        self.complete()
        report = self.inspect()
        self.assertEqual(report["management"]["status"], "content_matches_origin_unknown")
        self.assertFalse(report["management"]["origin_confirmed"])

    def test_receipt_and_artifacts_agree_then_external_modification(self):
        self.complete()
        self.receipt()
        report = self.inspect()
        self.assertEqual(report["management"]["status"], "managed_matching")
        self.assertTrue(report["management"]["receipt_valid"])
        self.write(OVERLAY, b"changed")
        self.assertEqual(self.inspect()["management"]["status"], "managed_changed")

    def test_noop_receipt_retained_files_remain_managed_and_are_rechecked(self):
        self.complete()
        state = self.receipt()
        state["status"] = "verified_unchanged"
        state["needs_reboot"] = False
        for entry in state["files"]:
            entry["status"] = "retained"
        self.write("/var/lib/transcend-ecm/state.json", json.dumps(state))
        self.write("/var/lib/transcend-ecm/receipts/op-1.json", json.dumps(state))
        report = self.inspect()
        self.assertEqual(report["management"]["status"], "managed_matching")
        self.assertTrue(report["management"]["receipt_valid"])
        self.assertFalse(report["management"]["origin_confirmed"])
        self.assertEqual(report["summary"]["capture_validation"], "not_performed")
        self.write(MODULE, b"externally changed after noop check")
        report = self.inspect()
        self.assertTrue(report["management"]["receipt_valid"])
        self.assertEqual(report["management"]["status"], "managed_changed")

    def test_state_and_receipt_success_status_must_agree(self):
        self.complete()
        state = self.receipt()
        state["status"] = "verified_unchanged"
        self.write("/var/lib/transcend-ecm/state.json", json.dumps(state))
        report = self.inspect()
        self.assertEqual(report["management"]["status"], "receipt_unverified")
        self.assertFalse(report["management"]["receipt_valid"])

    def test_receipt_alone_or_forged_state_does_not_certify_content(self):
        self.complete()
        state = self.receipt()
        state["files"][0]["sha256"] = "wrong"
        self.write("/var/lib/transcend-ecm/state.json", json.dumps(state))
        report = self.inspect()
        self.assertEqual(report["management"]["status"], "receipt_unverified")
        self.assertFalse(report["management"]["receipt_valid"])

    def test_unknown_include_prevents_management_whole_config_claim(self):
        self.complete()
        self.receipt()
        self.write("/boot/firmware/config.txt", "[all]\ndtoverlay=gc2093_transcend\ninclude other.txt\n")
        report = self.inspect()
        self.assertEqual(report["boot"]["includes"], ["other.txt"])
        self.assertEqual(report["management"]["status"], "managed_changed")

    def test_conflicting_sensor_overlay_prevents_managed_matching(self):
        self.complete()
        self.receipt()
        self.write("/boot/firmware/config.txt", "[all]\ndtoverlay=gc2093_transcend\ndtoverlay=gc2093-396-test\n")
        self.assertEqual(self.inspect()["management"]["status"], "managed_changed")

    def test_fixture_does_not_collect_host_environment_overrides(self):
        with patch.dict(os.environ, {"LIBCAMERA_RPI_TUNING_FILE": "/home/private/tuning.json"}):
            report = self.inspect()
        self.assertEqual(report["actual"]["runtime_override_names"], [])
        self.assertNotIn("/home/private", json.dumps(report))

    def test_wrong_library_resolution_is_visible_despite_matching_disk(self):
        self.complete()
        self.write("/usr/lib/old/libcamera.so.0.5", b"oldcamera")
        self.runner.responses[("ldd", APP)] = (0, "libcamera.so.0.5 => /usr/lib/old/libcamera.so.0.5 (0x100)\nlibcamera-base.so.0.5 => " + BASE + " (0x200)\n")
        report = self.inspect()
        self.assertTrue(report["actual"]["runtime_payload_matches"])
        self.assertFalse(report["actual"]["runtime_resolution_matches"])
        self.assertEqual(self.finding(report, "RUNTIME_RESOLUTION_UNCONFIRMED")["severity"], "WARN")

    def test_missing_tool_timeout_and_invalid_json_keep_report(self):
        self.complete()
        self.runner.responses[("modinfo", "-F", "version", "gc2093")] = FileNotFoundError("modinfo")
        self.runner.responses[(APP, "--version")] = TimeoutError("timeout")
        self.write("/var/lib/transcend-ecm/state.json", "invalid json")
        report = self.inspect()
        self.assertTrue(report["summary"]["environment_check_complete"])
        self.assertTrue(report["collection_status"]["app_version"]["timed_out"])
        self.assertTrue(report["collection_status"]["module_version"]["missing"])
        self.assertEqual(self.finding(report, "PARTIAL_COLLECTION")["severity"], "WARN")

    def test_busy_camera_is_scoped_without_collecting_arguments(self):
        self.runner.responses[("ps", "-eo", "pid=,comm=")] = (0, "12 rpicam-hello\n13 bash\n")
        report = self.inspect("install")
        self.assertEqual(report["busy"], [{"pid": 12, "name": "rpicam-hello"}])
        self.assertEqual(self.finding(report, "CAMERA_BUSY")["severity"], "BLOCK")
        self.assertEqual(self.finding(self.inspect(), "CAMERA_BUSY")["severity"], "WARN")

    def test_unavailable_imx675_blocks_install_and_unapproved_runtime(self):
        report = self.inspect("install", "imx675")
        self.assertEqual(self.finding(report, "PROFILE_UNAVAILABLE")["severity"], "BLOCK")
        report = self.inspect("runtime", "imx675")
        self.assertEqual(self.finding(report, "RUNTIME_PROFILE_UNSUPPORTED")["severity"], "BLOCK")

    def test_fixture_default_runner_cannot_probe_host(self):
        with patch("ecm.common.subprocess.Popen", side_effect=AssertionError("host command executed")):
            report = inspect_environment(self.manifest, root=self.root)
        self.assertIsNone(report["actual"]["architecture"])
        self.assertEqual(report["actual"]["kernel"], KERNEL)
        self.assertTrue(report["collection_status"]["architecture"]["missing"])

    def test_fixture_absolute_symlink_resolution_stays_inside_root(self):
        expected = self.write("/usr/lib/inside", b"inside fixture")
        link = self.path("/usr/lib/alias")
        real_lstat = Path.lstat
        real_readlink = os.readlink

        class LinkStat:
            st_mode = 0o120777

        def fake_lstat(path, *args, **kwargs):
            if path == link:
                return LinkStat()
            return real_lstat(path, *args, **kwargs)

        def fake_readlink(path, *args, **kwargs):
            if path == link:
                return "/usr/lib/inside"
            return real_readlink(path, *args, **kwargs)

        with patch.object(Path, "lstat", fake_lstat), patch("os.readlink", fake_readlink):
            reader = _Reader(self.root)
            self.assertEqual(reader.path("/usr/lib/alias"), expected)
            self.assertEqual(reader.read("/usr/lib/alias", binary=True), b"inside fixture")

    def test_warning_counts_match_visible_unique_findings(self):
        report = self.inspect()
        warning = [item for item in report["findings"] if item["severity"] in ("WARN", "REPAIR")]
        self.assertEqual(report["summary"]["warning_count"], len(warning))
        self.assertEqual([item["finding_id"] for item in warning], ["W%02d" % (i + 1) for i in range(len(warning))])
        self.assertEqual(report["summary"]["capture_validation"], "not_performed")

    def test_conditional_usb_overlay_does_not_invalidate_camera_management(self):
        self.complete()
        self.receipt()
        self.write("/boot/firmware/config.txt", "[cm5]\ndtoverlay=dwc2,dr_mode=host\n[all]\ndtoverlay=gc2093_transcend\n")
        report = self.inspect()
        self.assertFalse(report["boot"]["conditional_overlays"])
        self.assertEqual(report["management"]["status"], "managed_matching")
        self.assertEqual(report["sensor_state"]["configured_sensor"], "gc2093")

    def test_conditional_camera_overlay_remains_unresolved(self):
        self.complete()
        self.receipt()
        self.write("/boot/firmware/config.txt", "[cm5]\ndtoverlay=gc2093_transcend\n")
        report = self.inspect()
        self.assertTrue(report["boot"]["conditional_overlays"])
        self.assertEqual(report["management"]["status"], "managed_changed")
        self.assertIsNone(report["sensor_state"]["configured_sensor"])
        self.assertIsNone(report["sensor_state"]["selected_sensor"])

    def test_tool_release_update_retains_content_based_management_identity(self):
        self.complete()
        self.receipt()
        self.manifest["release_id"] = "terminal-test-ui-update"
        self.assertEqual(self.inspect()["management"]["status"], "managed_matching")
        self.write(MODULE, b"driver changed with tool update")
        self.assertEqual(self.inspect()["management"]["status"], "managed_changed")

    def imx_loaded(self, binding=True):
        self.manifest["profiles"]["imx675"].update(overlay_name="imx675_transcend", link_frequency_hz=594000000)
        self.write("/sys/module/imx675/srcversion", "ORIGINALIMX")
        if binding:
            self.write("/sys/bus/i2c/drivers/imx675/11-001a", "")
        node = "/proc/device-tree/axi/rp1/i2c@80000/imx675@1a/"
        self.write(node + "status", b"okay\x00")
        self.write(node + "port/endpoint/link-frequencies", (594000000).to_bytes(8, "big"))

    def test_auto_selects_bound_imx_over_prior_gc_receipt_and_pending_gc_config(self):
        self.receipt()
        self.imx_loaded()
        state = detect_sensor_state(self.manifest, root=self.root)
        self.assertEqual(state["active_sensor"], "imx675")
        self.assertEqual(state["selected_sensor"], "imx675")
        self.assertEqual(state["selection_source"], "active_binding")
        self.assertEqual(state["configured_sensor"], "gc2093")
        self.assertEqual(state["pending_sensor"], "gc2093")
        self.assertTrue(state["needs_reboot"])
        report = self.inspect(sensor="auto")
        self.assertEqual(report["sensor"], "imx675")
        self.assertEqual(report["module"]["bindings"], ["11-001a"])
        self.assertTrue(report["boot"]["target_live_matches"])

    def test_loaded_module_without_binding_does_not_claim_active_sensor(self):
        self.imx_loaded(binding=False)
        state = detect_sensor_state(self.manifest, root=self.root)
        self.assertIsNone(state["active_sensor"])
        self.assertEqual(state["selected_sensor"], "imx675")
        self.assertEqual(state["selection_source"], "live_device_tree")

    def test_pending_receipt_does_not_remain_pending_after_live_tree_matches(self):
        self.receipt()
        self.loaded()
        state = detect_sensor_state(self.manifest, root=self.root)
        self.assertEqual(state["active_sensor"], "gc2093")
        self.assertFalse(state["needs_reboot"])
        self.assertIsNone(state["pending_sensor"])

    def test_both_bound_or_conflicting_live_sensors_require_explicit_selection(self):
        self.imx_loaded()
        self.loaded()
        state = detect_sensor_state(self.manifest, root=self.root)
        self.assertTrue(state["ambiguous"])
        self.assertIsNone(state["active_sensor"])
        self.assertIsNone(state["selected_sensor"])
        report = self.inspect(sensor="auto", action="test")
        self.assertIsNone(report["sensor"])
        self.assertEqual(self.finding(report, "SENSOR_SELECTION_UNKNOWN")["severity"], "BLOCK")

    def test_first_install_without_evidence_has_no_gc_default(self):
        self.write("/boot/firmware/config.txt", "[all]\ndtoverlay=vc4-kms-v3d\n")
        with patch("ecm.common.subprocess.Popen", side_effect=AssertionError("host command executed")):
            state = detect_sensor_state(self.manifest, root=self.root)
        self.assertIsNone(state["selected_sensor"])
        self.assertIsNone(state["needs_reboot"])
        self.assertEqual(state["selection_source"], "unknown")
        report = self.inspect(sensor="auto")
        self.assertIsNone(report["sensor"])
        self.assertTrue(report["summary"]["environment_check_complete"])

    def test_no_active_sensor_uses_boot_config_without_claiming_probe(self):
        state = detect_sensor_state(self.manifest, root=self.root)
        self.assertEqual(state["selected_sensor"], "gc2093")
        self.assertEqual(state["selection_source"], "boot_configuration")
        self.assertIsNone(state["active_sensor"])
        self.assertIsNone(state["needs_reboot"])

    def test_receipt_fallback_requires_paired_record_and_no_conflicting_config(self):
        self.write("/boot/firmware/config.txt", "[all]\n")
        state = self.receipt()
        selected = detect_sensor_state(self.manifest, root=self.root)
        self.assertEqual(selected["selection_source"], "management_receipt")
        self.write("/boot/firmware/config.txt", "[all]\ninclude another.txt\n")
        self.assertIsNone(detect_sensor_state(self.manifest, root=self.root)["selected_sensor"])
        self.write("/boot/firmware/config.txt", "[all]\n")
        state["sensor"] = "imx675"
        self.write("/var/lib/transcend-ecm/state.json", json.dumps(state))
        self.assertIsNone(detect_sensor_state(self.manifest, root=self.root)["selected_sensor"])

    def test_unreadable_receipt_does_not_hide_active_sensor(self):
        self.complete()
        self.loaded()
        original_read = _Reader.read

        def unreadable(reader, logical, *args, **kwargs):
            if logical == "/var/lib/transcend-ecm/state.json":
                reader.error(logical, PermissionError("root only"))
                return None
            return original_read(reader, logical, *args, **kwargs)

        with patch.object(_Reader, "read", unreadable):
            state = detect_sensor_state(self.manifest, root=self.root)
            report = self.inspect()
        self.assertEqual(state["active_sensor"], "gc2093")
        self.assertEqual(state["selected_sensor"], "gc2093")
        self.assertFalse(state["receipt_valid"])
        self.assertEqual(state["collection_failures"][0]["reason"], "PermissionError")
        self.assertEqual(state["management_access"], "restricted")
        self.assertEqual(report["management"]["status"], "record_access_restricted")
        self.assertIsNone(report["management"]["state_present"])
        self.assertEqual(self.finding(report, "MANAGEMENT_RECORD_RESTRICTED")["severity"], "INFO")
        self.assertFalse(any(item["code"] == "PARTIAL_COLLECTION" for item in report["findings"]))
        self.assertTrue(report["module"]["loaded_identity_matches"])

    def test_corrupt_management_record_is_still_a_warning(self):
        self.receipt()
        self.write("/var/lib/transcend-ecm/receipts/op-1.json", "not json")
        report = self.inspect()
        self.assertEqual(report["management"]["status"], "receipt_unverified")
        self.assertEqual(self.finding(report, "PARTIAL_COLLECTION")["severity"], "WARN")


if __name__ == "__main__":
    unittest.main()
