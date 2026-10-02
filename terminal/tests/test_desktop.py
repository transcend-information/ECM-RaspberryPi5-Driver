import io
import os
from pathlib import Path
import runpy
import shlex
import tempfile
import unittest
from unittest.mock import patch

from ecm import desktop as d

BUNDLE = Path(__file__).resolve().parents[1]


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / "home with spaces"
        self.home.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def config(self, text, base=None):
        path = (base or self.home / ".config") / "lxterminal/lxterminal.conf"
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_original_preferences_untouched_and_font_family_style_preserved(self):
        text = "# User preference\n[general]\nfontname=Liberation Mono Bold 10.5\nbgcolor=#112233\n[shortcut]\nfontname=unrelated\n"
        source = self.config(text)
        private = d._prepare_config(self.home, {}, ())
        self.assertEqual(source.read_text(encoding="utf-8"), text)
        modified = (private / "lxterminal/lxterminal.conf").read_text(encoding="utf-8")
        self.assertEqual(modified, text.replace("Liberation Mono Bold 10.5", "Liberation Mono Bold 12"))
        self.assertNotIn("Noto", modified)

    def test_explicit_xdg_config_is_used_and_restored_with_quoted_argv(self):
        original = self.home / "custom config's"
        self.config("[general]\nfontname=DejaVu Sans Mono 11\n", original)
        env = {"XDG_CONFIG_HOME": str(original), "DISPLAY": ":0", "UNCHANGED": "fixture"}
        calls = []
        args = ["--output", "a file's name; $(touch nope)", "--lang", "en"]
        child = ["/staged wrapper/entry", "--desktop-child"]
        status = d.launch(args, child, environment=env, home=self.home, system_configs=(),
                          which=lambda name: "/usr/bin/lxterminal" if name == "lxterminal" else None,
                          runner=lambda command, **kw: calls.append((command, kw)) or 0)
        self.assertEqual(status, 0)
        command, kw = calls[0]
        self.assertIn("--no-remote", command)
        self.assertEqual(shlex.split(command[-1].removeprefix("--command=")),
                         ["/usr/bin/env", "XDG_CONFIG_HOME=" + str(original), *child, *args])
        self.assertNotEqual(kw["env"]["XDG_CONFIG_HOME"], str(original))
        self.assertEqual(env["XDG_CONFIG_HOME"], str(original))
        self.assertEqual(kw["env"]["UNCHANGED"], "fixture")

    def test_unset_xdg_restored_and_default_font_is_generic_monospace(self):
        calls = []
        d.launch([], environment={}, home=self.home, system_configs=(), which=lambda name: "/bin/lxterminal",
                 runner=lambda command, **kw: calls.append(command) or 0)
        child = shlex.split(calls[0][-1].removeprefix("--command="))
        self.assertEqual(child[:3], ["/usr/bin/env", "-u", "XDG_CONFIG_HOME"])
        text = (self.home / ".config/transcend-ecm/terminal-profile/lxterminal/lxterminal.conf").read_text()
        self.assertIn("fontname=Monospace 12", text)

    def test_fallback_warns_in_child_keeps_argv_environment_and_does_not_edit_preferences(self):
        calls = []
        original = self.config("[general]\nfontname=Monospace 10\n")
        env = {"XDG_CONFIG_HOME": "", "DISPLAY": ":0"}
        d.launch(["--lang", "en"], environment=env, home=self.home, system_configs=(),
                 which=lambda name: "/bin/x-terminal-emulator" if name == "x-terminal-emulator" else None,
                 runner=lambda command, **kw: calls.append((command, kw)) or 0)
        self.assertEqual(calls[0][0], ["/bin/x-terminal-emulator", "-e", "/usr/bin/ecm-camera",
                                     "--desktop-child", "--desktop-font-warning", "--lang", "en"])
        self.assertEqual(calls[0][1]["env"], env)
        self.assertIn("Monospace 10", original.read_text())
        self.assertFalse((self.home / ".config/transcend-ecm").exists())

    def test_invalid_private_path_falls_back_and_missing_emulator_returns_error(self):
        with patch.object(d, "_prepare_config", side_effect=ValueError("symlink")):
            calls = []
            d.launch([], environment={}, home=self.home, which=lambda name: "/bin/" + name,
                     runner=lambda command, **kw: calls.append(command) or 0)
        self.assertEqual(calls[0][0], "/bin/x-terminal-emulator")
        with patch("sys.stderr", new_callable=io.StringIO) as errors:
            self.assertEqual(d.launch([], environment={}, home=self.home, which=lambda name: None), 127)
        self.assertIn("existing terminal", errors.getvalue())

    def test_font_size_forms_and_missing_general_section(self):
        for name, expected in (("Monospace 10", "Monospace 12"), ("Fira Mono Bold 16px", "Fira Mono Bold 12"),
                               ("Liberation Mono", "Liberation Mono 12")):
            self.assertEqual(d._font_at_12(name), expected)
        self.assertEqual(d._resize_config("[shortcut]\nfoo=bar\n"),
                         "[shortcut]\nfoo=bar\n\n[general]\nfontname=Monospace 12\n")

    def test_wrapper_desktop_delegates_once_without_spawning_cli(self):
        with patch("sys.argv", ["ecm-camera", "--desktop", "--sensor", "imx675", "--lang", "en"]), \
                patch.object(d, "launch", return_value=0) as launch, patch("subprocess.call") as call:
            with self.assertRaises(SystemExit) as stop:
                runpy.run_path(str(BUNDLE / "packaging/ecm-camera"), run_name="__main__")
        self.assertEqual(stop.exception.code, 0)
        launch.assert_called_once_with(["--sensor", "imx675", "--lang", "en"],
                                       child_argv=["/usr/bin/ecm-camera", "--desktop-child"])
        call.assert_not_called()

    def test_wrapper_child_warns_and_preserves_cli_arguments(self):
        argv = ["ecm-camera", "--desktop-child", "--desktop-font-warning", "--lang", "en", "--sensor", "gc2093"]
        with patch("sys.argv", argv), patch("subprocess.call", return_value=0) as call, \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            with self.assertRaises(SystemExit):
                runpy.run_path(str(BUNDLE / "packaging/ecm-camera"), run_name="__main__")
        self.assertIn("could not be set to 12 pt", output.getvalue())
        self.assertEqual(call.call_args.args[0][3:], ["--lang", "en", "--sensor", "gc2093"])


if __name__ == "__main__":
    unittest.main()
