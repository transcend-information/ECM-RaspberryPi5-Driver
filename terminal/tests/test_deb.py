"""Keep the Debian wrapper scoped to the tool, without activating cameras."""
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from tools.build_deb import prepare, PACKAGE

BUNDLE = Path(__file__).resolve().parents[1]


class DebianToolTests(unittest.TestCase):
    def test_deb_contains_only_tool_and_launchers_without_lifecycle_scripts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "root"
            record = prepare(BUNDLE, root, engineering=True)
            names = {item["path"] for item in record["files"]}
            self.assertEqual({name for name in names if name.startswith("DEBIAN/")},
                             {"DEBIAN/control", "DEBIAN/md5sums"})
            self.assertTrue(all(name.startswith(("DEBIAN/", "usr/bin/ecm-camera",
                                                "usr/lib/" + PACKAGE + "/",
                                                "usr/share/applications/", "usr/share/doc/"))
                                for name in names))
            self.assertFalse(any(name.endswith((".c", ".cpp", ".dts", ".dtsi")) for name in names))
            self.assertFalse(any("/tests/" in name or "/records/" in name for name in names))
            self.assertTrue(any("imx675_transcend.dtbo" in name for name in names))
            self.assertTrue(any("gc2093_transcend.dtbo" in name for name in names))
            desktop = (root / "usr/share/applications/transcend-ecm-terminal.desktop").read_text(encoding="utf-8")
            self.assertIn("Terminal=false", desktop)
            self.assertIn("usr/lib/" + PACKAGE + "/ecm/desktop.py", names)
            self.assertIn("Exec=/usr/bin/ecm-camera --desktop", desktop)
            self.assertNotIn("sudo", desktop)

    def test_partner_deb_is_blocked_until_release_approved(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                prepare(BUNDLE, Path(temp) / "root", engineering=False)

    def test_launcher_preserves_sensor_and_language_without_elevating(self):
        argv = ["ecm-camera", "--sensor", "imx675", "--lang", "en"]
        with patch("sys.argv", argv), patch("subprocess.call", return_value=0) as call:
            with self.assertRaises(SystemExit) as stop:
                runpy.run_path(str(BUNDLE / "packaging/ecm-camera"), run_name="__main__")
        self.assertEqual(stop.exception.code, 0)
        command = call.call_args.args[0]
        self.assertEqual(command[1:], ["-B", "/usr/lib/transcend-ecm-terminal/launcher.py",
                                      "--sensor", "imx675", "--lang", "en"])

    def test_desktop_error_is_visible_until_enter(self):
        with patch("sys.argv", ["ecm-camera", "--desktop-child", "--lang", "en"]), \
             patch("subprocess.call", return_value=2), patch("sys.stdin.isatty", return_value=True), \
             patch("builtins.input", return_value="") as prompt:
            with self.assertRaises(SystemExit) as stop:
                runpy.run_path(str(BUNDLE / "packaging/ecm-camera"), run_name="__main__")
        self.assertEqual(stop.exception.code, 2)
        prompt.assert_called_once_with("Press Enter to close this window.")


if __name__ == "__main__":
    unittest.main()
