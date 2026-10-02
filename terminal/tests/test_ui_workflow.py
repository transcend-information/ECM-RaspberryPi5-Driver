"""User-visible workflows: automatic selection, read-only no-op, and camera lifecycle."""
import copy
import io
import json
import signal
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from ecm import camera, cli, preferences


class UiWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {
            "release_id": "test-release",
            "profiles": {
                "gc2093": {"product": "ECM100", "sensor": "gc2093", "available": True,
                           "module_version": "660-verified", "module_srcversion": "GC-SRC"},
                "imx675": {"product": "ECM300", "sensor": "imx675", "available": True,
                          "module_version": None, "module_srcversion": "IMX-SRC",
                          "version_policy": "srcversion_and_payload"},
            },
            "runtime": {"available": True, "supported_profiles": ["gc2093", "imx675"]},
        }
        self.report = {
            "sensor": "imx675", "findings": [], "busy": [],
            "actual": {
                "model": "Raspberry Pi 5 Model B", "kernel": "6.12.25+rpt-rpi-2712",
                "libcamera_version": "0.5.2+verified", "runtime_payload_matches": True,
                "runtime_resolution_matches": True, "app_abi_matches": True,
                "runtime_override_names": [],
            },
            "module": {
                "loaded_version": None, "loaded_srcversion": "IMX-SRC",
                "loaded_identity_matches": True, "disk_payload_matches": True,
                "bindings": ["11-001a"],
            },
            "boot": {"target_live_matches": True},
            "sensor_state": {
                "active_sensor": "imx675", "configured_sensor": "imx675",
                "selected_sensor": "imx675", "needs_reboot": False,
            },
            "summary": {"warning_count": 0, "block_count": 0},
        }

    def args(self, command, *extra):
        return cli.parser().parse_args([command, "--lang", "en", "--json", *extra])

    def test_default_auto_checks_and_verifies_detected_imx_not_fixed_gc(self):
        for command, bound in (("check", True), ("verify", True), ("verify", False)):
            with self.subTest(command=command, bound=bound):
                args = self.args(command)
                report = copy.deepcopy(self.report)
                if not bound:
                    report["module"]["bindings"] = []
                output = io.StringIO()
                with patch.object(cli, "scan", return_value=report) as scan, \
                     patch("ecm.environment.detect_sensor_state",
                           return_value=report["sensor_state"]), \
                     patch.object(cli, "save_log", return_value=None), \
                     redirect_stdout(output):
                    rc = cli.execute(args, Path("."), self.manifest)
                self.assertEqual(scan.call_args.args[1], "auto" if command == "check" else "imx675")
                self.assertEqual(json.loads(output.getvalue())["sensor"], "imx675")
                self.assertEqual(rc, 0 if command == "check" or bound else 2)
        # Absence of evidence must never silently select GC2093.
        with patch("ecm.environment.detect_sensor_state",
                   return_value={"selected_sensor": None}), \
             patch.object(cli, "scan") as scan, \
             patch.object(cli.sys.stdin, "isatty", return_value=False):
            with self.assertRaises(ValueError):
                cli.execute(self.args("verify"), Path("."), self.manifest)
            scan.assert_not_called()

    def test_verify_does_not_pass_old_active_camera_while_switch_awaits_reboot(self):
        report = copy.deepcopy(self.report)
        report["sensor_state"].update(configured_sensor="gc2093", needs_reboot=True)
        with patch.object(cli, "scan", return_value=report):
            result = cli.verify(self.manifest, "imx675")
        # All driver/runtime identities still match IMX, but next boot differs.
        self.assertFalse(result["verification"]["passed"])
        self.assertTrue(result["sensor_state"]["needs_reboot"])

    def test_runtime_without_changes_still_checks_health_and_never_elevates(self):
        cases = (
            ("healthy", {}, False, None, True),
            ("blocked", {}, True, None, False),
            ("wrong_resolution", {"runtime_resolution_matches": False}, False, None, False),
            ("wrong_abi", {"app_abi_matches": False}, False, None, False),
            ("override", {"runtime_override_names": ["LIBCAMERA_IPA_MODULE_PATH"]}, False, None, False),
            ("probe_failed", {}, False, RuntimeError("runtime probe failed"), False),
        )
        for name, actual, blocked, failure, expected_ok in cases:
            with self.subTest(case=name):
                report = copy.deepcopy(self.report)
                report["actual"].update(actual)
                args = self.args("update-runtime", "--sensor", "imx675", "--yes")
                with patch.object(cli.sys, "platform", "linux"), \
                     patch.object(cli.os, "geteuid", return_value=1000, create=True), \
                     patch.object(cli, "scan", return_value=report), \
                     patch("ecm.deploy.make_plan", return_value={
                         "blocked": blocked, "entries": [], "findings": []}), \
                     patch("ecm.deploy._runtime_check", side_effect=failure) as check, \
                     patch("ecm.deploy.apply_plan") as apply, \
                     patch.object(cli, "elevate") as elevate, \
                     patch.object(cli, "save_log", return_value=None), \
                     redirect_stdout(io.StringIO()):
                    try:
                        rc = cli.mutate(args, Path("."), self.manifest)
                    except (OSError, ValueError, RuntimeError):
                        rc = 2
                self.assertEqual(rc == 0, expected_ok)
                apply.assert_not_called()
                elevate.assert_not_called()
                if expected_ok:
                    check.assert_called_once()
                if blocked:
                    check.assert_not_called()

    def test_preview_is_continuous_and_capture_preserves_desktop_preview(self):
        for kind, desktop in (("preview", True), ("capture", True), ("capture", False)):
            with self.subTest(kind=kind, desktop=desktop), tempfile.TemporaryDirectory() as folder:
                args = self.args("test", "--sensor", "imx675", "--kind", kind,
                                 "--yes", "--output", folder)
                output = io.StringIO()
                def capture(argv, timeout):
                    Path(argv[argv.index("-o") + 1]).write_bytes(
                        b"\xff\xd8\xff\xe0test image\xff\xd9")
                    return {"returncode": 0, "stdout": "", "stderr": "", "timed_out": False}
                with patch.dict(cli.os.environ, {"DISPLAY": ":0"} if desktop else {}, clear=True), \
                     patch.object(cli.sys, "platform", "linux"), \
                     patch.object(cli, "scan", return_value=copy.deepcopy(self.report)), \
                     patch.object(cli.shutil, "which", return_value="/usr/bin/camera-app"), \
                     patch.object(cli, "run", side_effect=capture) as run, \
                     patch.object(cli, "run_preview", return_value={
                         "returncode": -2, "stdout": "", "stderr": "",
                         "timed_out": False, "user_stopped": True}) as preview, \
                     patch.object(cli, "save_log", return_value=None), redirect_stdout(output):
                    rc = cli.camera_test(args, self.manifest)
                self.assertEqual(rc, 0)
                if kind == "preview":
                    run.assert_not_called()
                    preview.assert_called_once_with(["/usr/bin/camera-app", "-t", "0"])
                    self.assertTrue(json.loads(output.getvalue())["test_result"]["user_stopped"])
                else:
                    preview.assert_not_called()
                    argv = run.call_args.args[0]
                    self.assertEqual(argv[argv.index("-t") + 1], "5000")
                    self.assertEqual("-n" in argv, not desktop)
                    self.assertTrue(json.loads(output.getvalue())["test_result"]["capture_file_valid"])

    def test_ctrl_c_reaps_stubborn_preview_process_group_and_retains_output(self):
        child = MagicMock()
        child.pid = 43210
        child.stdout = io.BytesIO(b"preview started\n")
        child.stderr = io.BytesIO(b"shutdown details\n")
        child.returncode = -9
        child.poll.return_value = -9
        child.wait.side_effect = [
            KeyboardInterrupt(), subprocess.TimeoutExpired(["camera"], 5),
            subprocess.TimeoutExpired(["camera"], 3), -9,
        ]
        # Mock the POSIX process group path on every test host; no child is launched.
        with patch.object(camera.subprocess, "Popen", return_value=child) as popen, \
             patch.object(camera.os, "name", "posix"), \
             patch.object(camera.os, "killpg", create=True) as killpg, \
             patch.object(camera.signal, "SIGKILL", 9, create=True):
            result = camera.preview(["camera", "-t", "0"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        self.assertEqual(child.wait.call_args_list, [
            call(), call(timeout=5), call(timeout=3), call(timeout=3)])
        self.assertEqual(killpg.call_args_list, [
            call(child.pid, signal.SIGINT), call(child.pid, signal.SIGTERM), call(child.pid, 9)])
        self.assertTrue(result["user_stopped"])
        self.assertFalse(result["timed_out"])
        self.assertIn("shutdown details", result["stderr"])
        self.assertTrue(child.stdout.closed)
        self.assertTrue(child.stderr.closed)

    def test_menu_groups_dispatch_selected_function_and_persist_language(self):
        with tempfile.TemporaryDirectory() as folder:
            preference = Path(folder) / "preferences.json"
            args = cli.parser().parse_args(["--lang", "zh-TW"])
            output = io.StringIO()
            # Invalid 8 and subgroup Back do nothing. Each selected operation
            # waits for Enter before showing the refreshed main dashboard.
            choices = [
                "8", "9", "2", "1", "0",
                "3", "1", "",           # Maintenance -> check
                "1", "1", "2", "1", "", # Hidden IMX option rejected; choose GC2093
                "1", "2", "1", "",      # Setup -> switch -> GC2093
                "2", "1", "",           # Test -> continuous preview
                "2", "2", "",           # Test -> capture
                "3", "3", "",           # Maintenance -> update runtime
                "0",
            ]
            with patch.object(cli.sys.stdin, "isatty", return_value=True), \
                 patch("builtins.input", side_effect=choices) as prompt, \
                 patch.object(cli, "scan", return_value=copy.deepcopy(self.report)), \
                 patch.object(cli, "execute", return_value=0) as execute, \
                 patch.object(preferences, "preference_path", return_value=preference), \
                 redirect_stdout(output):
                self.assertEqual(cli.menu(args, Path("."), self.manifest), 0)
            dispatched = [invocation.args[0] for invocation in execute.call_args_list]
            self.assertEqual([(item.command, item.sensor) for item in dispatched], [
                ("check", "auto"), ("install", "gc2093"), ("switch", "gc2093"),
                ("test", "auto"), ("test", "auto"), ("update-runtime", "auto")])
            self.assertTrue(all(item.lang == "en" for item in dispatched))
            self.assertEqual([item.kind for item in dispatched if item.command == "test"],
                             ["preview", "capture"])
            self.assertTrue(all(item.yes for item in dispatched if item.command == "test"))
            self.assertFalse(dispatched[1].yes)  # Installation still asks to start.
            self.assertEqual(preferences.load_language(preference), "en")
            self.assertEqual(prompt.call_args_list.count(
                call(cli.tr("return_menu", "en"))), len(dispatched))
            self.assertNotRegex(output.getvalue(), r"(?m)^8\s")

    def test_sensor_picker_only_offers_gc_and_reprompts_hidden_option(self):
        for lang in ("en", "zh-TW"):
            with self.subTest(language=lang), \
                 patch("builtins.input", side_effect=["2", "1"]) as prompt, \
                 redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.select_sensor(self.manifest, lang), "gc2093")
            self.assertEqual(prompt.call_count, 2)
            self.assertIn("1 ECM100 / GC2093", output.getvalue())
            self.assertIn("0 " + cli.tr("back", lang), output.getvalue())
            self.assertIn(cli.tr("invalid", lang), output.getvalue())
            self.assertNotIn("ECM300", output.getvalue())
            self.assertNotIn("IMX675", output.getvalue())
        self.assertTrue(self.manifest["profiles"]["imx675"]["available"])

    def test_interactive_fallback_never_offers_hidden_sensor(self):
        for command in ("install", "switch", "plan", "update-runtime", "verify", "test"):
            args = cli.parser().parse_args([command, "--lang", "en"])
            with self.subTest(command=command), \
                 patch("ecm.environment.detect_sensor_state", return_value={"selected_sensor": None}), \
                 patch.object(cli.sys.stdin, "isatty", return_value=True), \
                 patch("builtins.input", side_effect=["2", "0"]) as prompt, \
                 patch.object(cli, "mutate") as mutate, \
                 patch.object(cli, "scan") as scan, \
                 patch.object(cli, "camera_test") as test_camera, \
                 redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.execute(args, Path("."), self.manifest), 0)
            self.assertEqual(prompt.call_count, 2)
            self.assertNotIn("ECM300", output.getvalue())
            self.assertNotIn("IMX675", output.getvalue())
            mutate.assert_not_called()
            scan.assert_not_called()
            test_camera.assert_not_called()

    def test_explicit_imx_cli_install_and_switch_bypass_visibility_filter(self):
        for command in ("install", "switch", "update-runtime"):
            args = self.args(command, "--sensor", "imx675", "--yes")
            with self.subTest(command=command), \
                 patch.object(cli, "select_sensor") as select, \
                 patch.object(cli, "mutate", return_value=0) as mutate:
                self.assertEqual(cli.execute(args, Path("."), self.manifest), 0)
            select.assert_not_called()
            mutate.assert_called_once()
            self.assertEqual(mutate.call_args.args[0].sensor, "imx675")

    def test_render_and_log_failure_default_to_english(self):
        with redirect_stdout(io.StringIO()) as output:
            cli.render(self.manifest, self.report)
        self.assertIn("ECM300 / IMX675", output.getvalue())
        self.assertFalse(any("\u4e00" <= c <= "\u9fff" for c in output.getvalue()))
        with patch("ecm.diagnostics.save_operation", side_effect=OSError("disk unavailable")), \
             redirect_stderr(io.StringIO()) as error:
            self.assertIsNone(cli.save_log(self.report))
        self.assertIn("Warning:", error.getvalue())
        self.assertFalse(any("\u4e00" <= c <= "\u9fff" for c in error.getvalue()))

    def test_restricted_records_elevate_only_interactive_check_or_verify(self):
        cases = (
            ("check", True, False, 1000, True),
            ("verify", True, False, 1000, True),
            ("check", False, False, 1000, False),
            ("verify", False, True, 1000, False),
            ("check", True, True, 1000, False),
            ("check", True, False, 0, False),
            ("menu", True, False, 1000, False),
        )
        for command, interactive, json_output, uid, expected_sudo in cases:
            with self.subTest(command=command, interactive=interactive,
                              json=json_output, uid=uid):
                args = cli.parser().parse_args(
                    [command, "--lang", "en"] + (["--json"] if json_output else []))
                report = copy.deepcopy(self.report)
                report["management"] = {"status": "record_access_restricted"}
                with patch.object(cli.sys, "platform", "linux"), \
                     patch.object(cli.os, "geteuid", return_value=uid, create=True), \
                     patch.object(cli.sys.stdin, "isatty", return_value=interactive), \
                     patch.object(cli, "scan", return_value=report), \
                     patch("ecm.environment.detect_sensor_state",
                           return_value=report["sensor_state"]), \
                     patch.object(cli.subprocess, "run", return_value=MagicMock(returncode=0)) as run, \
                     patch.object(cli, "save_log", return_value=None), \
                     patch("builtins.input", return_value="0"), \
                     redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.execute(args, Path("."), self.manifest), 0)
                if expected_sudo:
                    run.assert_called_once()
                    argv = run.call_args.args[0]
                    self.assertEqual(argv[:2], ["sudo", "--"])
                    launcher = next(i for i, item in enumerate(argv)
                                    if item.endswith("launcher.py"))
                    self.assertEqual(argv[launcher + 1], command)
                    self.assertEqual(argv[argv.index("--sensor") + 1],
                                     "auto" if command == "check" else "imx675")
                    self.assertFalse({"install", "switch", "update-runtime", "restore"} & set(argv))
                else:
                    run.assert_not_called()
    def test_next_launch_loads_saved_language_but_explicit_language_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            preference = Path(folder) / "preferences.json"
            preferences.save_language("en", preference)
            with patch.object(preferences, "preference_path", return_value=preference), \
                 patch.object(cli, "load_manifest", return_value=self.manifest), \
                 patch.object(cli, "execute", return_value=0) as execute:
                self.assertEqual(cli.main(["check"]), 0)
                self.assertEqual(execute.call_args.args[0].lang, "en")
                self.assertEqual(cli.main(["check", "--lang", "zh-TW"]), 0)
                self.assertEqual(execute.call_args.args[0].lang, "zh-TW")
            # A one-run override must not overwrite the stored preference.
            self.assertEqual(preferences.load_language(preference), "en")

    def test_dashboard_shows_live_and_next_boot_sensor_with_localized_status(self):
        report = copy.deepcopy(self.report)
        report["sensor_state"].update(configured_sensor="gc2093", needs_reboot=True)
        for lang in ("en", "zh-TW"):
            with self.subTest(language=lang), redirect_stdout(io.StringIO()) as output:
                cli.dashboard(self.manifest, report, lang)
                text = output.getvalue()
                self.assertIn("Transcend", text)
                self.assertIn(cli.__version__, text)
                self.assertIn(report["actual"]["kernel"], text)
                self.assertIn(report["actual"]["libcamera_version"], text)
                self.assertIn("ECM300 / IMX675", text)
                self.assertIn("ECM100 / GC2093", text)
                self.assertIn(cli.tr("reboot_pending", lang), text)
                self.assertNotIn("engineering", text.lower())
                self.assertNotIn("\u5de5\u7a0b\u6e2c\u8a66", text)
                if lang == "en":
                    self.assertFalse(any("\u4e00" <= c <= "\u9fff" for c in text))
                else:
                    self.assertTrue(any("\u4e00" <= c <= "\u9fff" for c in text))


if __name__ == "__main__":
    unittest.main()


