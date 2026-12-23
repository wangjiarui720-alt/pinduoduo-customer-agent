"""Duplicate shop cache selection regression using a disposable Qt subprocess."""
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
class CacheDuplicateTests(unittest.TestCase):
    def setUp(self):
        from qfluentwidgets import InfoBar
        self.calls = []
        InfoBar.warning = lambda *a, **k: self.calls.append(('warning', a))
        InfoBar.success = lambda *a, **k: self.calls.append(('success', a))
        mod._store_names = lambda: ['同名假店', '同名假店']
        self.card = mod.CacheManageCard(); self.card.show(); app.processEvents()
    def tearDown(self):
        self.card.close(); self.card.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    def rows(self):
        return [self.card._store_box.itemAt(i).widget() for i in range(self.card._store_box.count())]
    def test_duplicate_first_cannot_trigger_clear_without_maintenance(self):
        first, second = self.rows(); self.assertEqual(len(self.card._store_checks), 1)
        self.assertFalse(first.isEnabled()); self.assertFalse(second.isEnabled())
        self.assertFalse(self.card._clear_btn.isEnabled())
        first.setChecked(True); self.card._on_clear(); app.processEvents()
        self.assertEqual(self.calls, [])
        self.assertTrue(first.isChecked()); self.assertFalse(second.isChecked())
        self.assertEqual(self.rows(), [first, second])
    def test_empty_selection_is_noop(self):
        rows = self.rows(); self.card._on_clear(); app.processEvents()
        self.assertEqual(self.calls, []); self.assertEqual(self.rows(), rows)
    def test_refresh_discards_removed_rows_and_keeps_clear_disabled(self):
        old_first, old_second = self.rows(); old_first.setChecked(True)
        self.card.refresh(); new_first, new_second = self.rows()
        self.assertIsNot(old_first, new_first); self.card._on_clear(); self.assertEqual(self.calls, [])
        new_first.setChecked(True); self.card._on_clear(); app.processEvents()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.card._clear_btn.isEnabled())
        self.assertEqual(self.rows(), [new_first, new_second]); self.assertTrue(new_first.isChecked())
    def test_second_duplicate_cannot_trigger_clear_without_maintenance(self):
        first, second = self.rows(); second.setChecked(True)
        self.card._on_clear(); app.processEvents()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.card._clear_btn.isEnabled())
        self.assertFalse(first.isChecked()); self.assertTrue(second.isChecked())
if __name__ == '__main__': unittest.main(verbosity=2)
'''
class CacheDuplicateIsolatedTests(unittest.TestCase):
    def test_duplicate_selection_two_scales(self):
        source = Path(__file__).resolve().parents[1] / 'ui' / 'onedesk_settings_cards.py'
        with tempfile.TemporaryDirectory(prefix='cache-duplicate-qt-test-') as tmp:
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
                    self.assertIn('Ran 4 tests', run.stderr)
if __name__ == '__main__': unittest.main()
