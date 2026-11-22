"""Cross-store empty-state regression using a disposable Qt subprocess."""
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
class NoticeTests(unittest.TestCase):
    def setUp(self):
        self.names = []
        mod._store_names = lambda: list(self.names)
        self.card = mod.CrossShopNoticeCard(); self.card.show(); app.processEvents()
    def tearDown(self):
        self.card.close(); self.card.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    def test_empty_connected_empty_refresh(self):
        label = self.card.empty_label
        self.assertTrue(label.isVisible()); self.assertEqual(label.text(), '暂无店铺记录')
        self.names[:] = ['假店铺']; self.card.refresh(); app.processEvents()
        self.assertFalse(label.isVisible())
        self.names.clear(); self.card.refresh(); app.processEvents()
        self.assertTrue(label.isVisible()); self.assertEqual(label.text(), '暂无店铺记录')
    def test_unavailable_snapshot_recovers_to_populated_or_empty(self):
        label = self.card.empty_label
        mod._store_names = lambda: None
        self.card.refresh()
        self.assertTrue(label.isVisible())
        self.assertEqual(label.text(), '店铺状态暂不可核验')
        mod._store_names = lambda: ['假店铺']
        self.card.refresh()
        self.assertTrue(label.isHidden())
        mod._store_names = lambda: []
        self.card.refresh()
        self.assertTrue(label.isVisible())
        self.assertEqual(label.text(), '暂无店铺记录')
    def test_repeated_empty_and_multiple_shops(self):
        label = self.card.empty_label
        self.names[:] = ['甲店', '乙店']; self.card.refresh()
        self.assertTrue(label.isHidden())
        self.names.clear(); self.card.refresh(); self.card.refresh(); app.processEvents()
        self.assertTrue(label.isVisible()); self.assertEqual(label.text(), '暂无店铺记录')
if __name__ == '__main__': unittest.main(verbosity=2)
'''
class CrossShopNoticeIsolatedTests(unittest.TestCase):
    def test_empty_state_two_scales(self):
        source = Path(__file__).resolve().parents[1] / 'ui' / 'onedesk_settings_cards.py'
        with tempfile.TemporaryDirectory(prefix='crossshop-qt-test-') as tmp:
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
                    self.assertIn('Ran 3 tests', run.stderr)
if __name__ == '__main__': unittest.main()
