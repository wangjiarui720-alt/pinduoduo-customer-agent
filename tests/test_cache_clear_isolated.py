"""Cache clear status regression using a disposable Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import importlib.util, os, platform, socket, sqlite3, subprocess, sys, types, unittest
from pathlib import Path
root = Path(__file__).resolve().parent
platform.release = lambda: '10'
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
    os.environ[key] = str(root)
def blocked(*args, **kwargs):
    raise AssertionError('unexpected external operation')
sqlite3.connect = blocked
socket.create_connection = blocked
socket.getaddrinfo = blocked
socket.socket.connect = blocked
socket.socket.connect_ex = blocked
subprocess.Popen = blocked
from PyQt6.QtNetwork import QNetworkAccessManager
for method in ('get', 'post', 'put', 'head', 'deleteResource', 'sendCustomRequest'):
    setattr(QNetworkAccessManager, method, blocked)
dark = types.ModuleType('darkdetect'); dark.theme = lambda: 'Light'; sys.modules['darkdetect'] = dark
core = types.ModuleType('core'); core.__path__ = []; sys.modules['core'] = core
quota = types.ModuleType('core.quota_client'); quota.quota_client = lambda: None; sys.modules['core.quota_client'] = quota
spec = importlib.util.spec_from_file_location('candidate', root / 'ui' / 'onedesk_settings_cards.py')
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication
app = QApplication([])
class CacheTests(unittest.TestCase):
    def setUp(self):
        from qfluentwidgets import InfoBar
        self.calls = []
        InfoBar.warning = lambda *a, **k: self.calls.append(('warning', a))
        InfoBar.success = lambda *a, **k: self.calls.append(('success', a))
        mod._store_names = lambda: ['假店甲', '假店乙']
        mod.CacheManageCard._update_sizes = lambda self: None
        self.card = mod.CacheManageCard(); self.card.show(); app.processEvents()
    def tearDown(self):
        self.card.close(); self.card.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    def test_selected_rows_remain_checked_and_no_false_success(self):
        selected = self.card._store_checks['假店甲']; selected.setChecked(True)
        before = self.card._store_box.count()
        self.card._on_clear(); app.processEvents()
        self.assertEqual(self.card._store_box.count(), before)
        self.assertEqual(set(self.card._store_checks), {'假店甲', '假店乙'})
        self.assertTrue(selected.isChecked()); self.assertEqual([c[0] for c in self.calls], ['warning'])
        self.assertIn('暂未接入', self.calls[0][1][1]); self.assertNotIn('清理完成', str(self.calls))
    def test_no_selection_does_not_claim_success_or_change_rows(self):
        before = self.card._store_box.count(); self.card._on_clear(); app.processEvents()
        self.assertEqual(self.card._store_box.count(), before); self.assertFalse(self.calls)
        self.assertFalse(any(c.isChecked() for c in self.card._store_checks.values()))
if __name__ == '__main__': unittest.main(verbosity=2)
'''
class CacheClearIsolatedTests(unittest.TestCase):
    def test_cache_clear_two_scales(self):
        source = Path(__file__).resolve().parents[1] / 'ui' / 'onedesk_settings_cards.py'
        with tempfile.TemporaryDirectory(prefix='cache-qt-test-') as tmp:
            root = Path(tmp); (root / 'ui').mkdir()
            shutil.copy2(source, root / 'ui' / 'onedesk_settings_cards.py')
            script = root / 'run_tests.py'; script.write_text(_RUNNER, encoding='utf-8')
            env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'PATH', 'COMSPEC') if key in os.environ}
            env.update({'QT_QPA_PLATFORM':'offscreen', 'PYTHONUTF8':'1', 'PYTHONDONTWRITEBYTECODE':'1'})
            for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
                env[key] = str(root)
            for scale in ('1', '1.5'):
                with self.subTest(scale=scale):
                    env['QT_SCALE_FACTOR'] = scale
                    run = subprocess.run([sys.executable, str(script)], cwd=root, env=env, capture_output=True,
                                         text=True, encoding='utf-8', errors='replace', timeout=45)
                    self.assertEqual(run.returncode, 0, run.stdout + '\n' + run.stderr)
                    self.assertIn('Ran 2 tests', run.stderr)
if __name__ == '__main__': unittest.main()
