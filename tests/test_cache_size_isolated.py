"""Cache statistics regression using a disposable Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import importlib.util, os, platform, socket, sqlite3, subprocess, sys, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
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
class CacheSizeTests(unittest.TestCase):
    def setUp(self):
        self.names = []
        mod._store_names = lambda: list(self.names)
        (root / 'runtime').mkdir(exist_ok=True)
        (root / 'runtime' / 'fake-log.txt').write_text('synthetic', encoding='utf-8')
        self.old_rglob = Path.rglob
        Path.rglob = lambda *a, **k: (_ for _ in ()).throw(AssertionError('runtime scan forbidden'))
        self.card = mod.CacheManageCard(); self.card.show(); app.processEvents()
    def tearDown(self):
        Path.rglob = self.old_rglob
        self.card.close(); self.card.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    def test_totals_are_not_claimed_or_scanned(self):
        self.assertEqual(self.card._db_label.text(), '数据库缓存：暂无法统计')
        self.assertEqual(self.card._account_label.text(), '账号缓存：暂无法统计')
        self.card._update_sizes()
        self.assertEqual(self.card._db_label.text(), '数据库缓存：暂无法统计')
        self.assertEqual(self.card._account_label.text(), '账号缓存：暂无法统计')
    def test_empty_and_shop_labels_and_selection_remain_truthful(self):
        from PyQt6.QtWidgets import QLabel
        texts = [w.text() for w in self.card.findChildren(QLabel)]
        self.assertIn('运行数据目录', texts); self.assertIn('店铺记录', texts)
        self.assertIn('暂未提供按店铺的缓存统计与清理', texts)
        self.assertEqual(self.card.empty_label.text(), '暂无店铺记录')
        self.names[:] = ['假店甲', '假店乙']; self.card.refresh(); app.processEvents()
        self.assertEqual(self.card._store_box.count(), 2)
        self.card._store_checks['假店甲'].setChecked(True)
        self.assertTrue(self.card._store_checks['假店甲'].isChecked())
    def test_open_directory_uses_the_configured_runtime_path(self):
        runtime = mod._ROOT / 'runtime'
        runtime.mkdir(exist_ok=True)
        with patch.object(mod.QDesktopServices, 'openUrl', return_value=True) as open_url:
            self.card._open_directory_btn.click()
        self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), runtime)
    def test_missing_data_directory_reports_failure(self):
        from qfluentwidgets import InfoBar
        with tempfile.TemporaryDirectory() as empty_root:
            with patch.object(mod, '_ROOT', Path(empty_root)), patch.object(InfoBar, 'warning') as warning:
                self.card._open_directory_btn.click()
        warning.assert_called_once()
if __name__ == '__main__': unittest.main(verbosity=2)
'''
class CacheSizeIsolatedTests(unittest.TestCase):
    def test_cache_size_two_scales(self):
        source = Path(__file__).resolve().parents[1] / 'ui' / 'onedesk_settings_cards.py'
        with tempfile.TemporaryDirectory(prefix='cache-size-qt-test-') as tmp:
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
