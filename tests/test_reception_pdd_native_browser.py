import json
from pathlib import Path
import subprocess
import sys
import unittest


class NativeBrowserInputTests(unittest.TestCase):
    def test_real_chromium_accepts_native_input_and_blocks_changed_context(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([sys.executable, '-X', 'utf8',
            str(root / 'tests/fixtures/pdd_native_input_browser.py')], cwd=root,
            capture_output=True, text=True, encoding='utf-8', timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertTrue(data['real_chromium'])
        self.assertEqual(len(data['scenarios']), 12)

