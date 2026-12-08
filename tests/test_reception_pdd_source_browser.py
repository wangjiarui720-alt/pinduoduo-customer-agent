"""Hidden-source lifecycle in real Chromium, without accounts or network."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


class HiddenPddSourceTests(unittest.TestCase):
    def test_hidden_source_preflight_poll_and_stop_use_real_browser_bridge(self):
        root = Path(__file__).resolve().parents[1]
        run = subprocess.run([sys.executable, '-X', 'utf8',
            str(root / 'tests/fixtures/pdd_source_background_browser.py')],
            cwd=root, capture_output=True, text=True, encoding='utf8', timeout=45)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        result = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertTrue(result['real_chromium'])
        self.assertTrue(result['network_disabled'])
        self.assertTrue(result['cleanup_confirmed'])
        self.assertEqual(result['timeout_stop_proof'], 'owned-pdd-idle-stop-v1')
        self.assertTrue(result['restarted_with_new_owner'])
        self.assertEqual(result['send_actions'], 0)

