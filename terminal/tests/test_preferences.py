"""First-run English and saved language precedence."""
import io
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from ecm.preferences import load_language, save_language

BUNDLE = Path(__file__).resolve().parents[1]


class LanguageDefaultsTests(unittest.TestCase):
    def test_new_or_invalid_preferences_use_english(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'preferences.json'
            self.assertEqual(load_language(path), 'en')
            for content in ('{', '[]', '{"language":"fr"}', 'x'*4097):
                path.write_text(content, encoding='utf-8')
                self.assertEqual(load_language(path), 'en')

    def test_saved_choices_are_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'preferences.json'
            for language in ('zh-TW', 'en'):
                save_language(language, path)
                self.assertEqual(load_language(path), language)

    def test_desktop_messages_follow_default_saved_and_explicit_language(self):
        cases = [('en', [], 'Desktop font size', 'Press Enter'),
                 ('zh-TW', [], '無法套用', '操作未完成'),
                 ('zh-TW', ['--lang', 'en'], 'Desktop font size', 'Press Enter'),
                 ('en', ['--lang=zh-TW'], '無法套用', '操作未完成')]
        for saved, args, warning, closing in cases:
            with self.subTest(saved=saved, args=args):
                output = io.StringIO()
                with patch('ecm.preferences.load_language', return_value=saved), \
                     patch('sys.argv', ['ecm-camera', '--desktop-child', '--desktop-font-warning', *args]), \
                     patch('subprocess.call', return_value=2), \
                     patch('sys.stdin.isatty', return_value=True), \
                     patch('sys.stdout', output), patch('builtins.input', return_value='') as prompt:
                    with self.assertRaises(SystemExit) as stop:
                        runpy.run_path(str(BUNDLE/'packaging/ecm-camera'), run_name='__main__')
                self.assertEqual(stop.exception.code, 2)
                self.assertIn(warning, output.getvalue())
                self.assertIn(closing, prompt.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
