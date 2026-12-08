"""Network diagnostic feedback regression using a disposable Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import importlib.util, os, platform, socket, sqlite3, subprocess, sys, threading, types, unittest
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
diagnostics = types.ModuleType('core.network_diagnostics'); diagnostics.check_jev_api = lambda: {}; sys.modules['core.network_diagnostics'] = diagnostics
spec = importlib.util.spec_from_file_location('candidate', root / 'ui' / 'onedesk_settings_cards.py')
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication
app = QApplication([])
class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.card = mod.NetworkDiagnosticsCard(); self.card.show(); app.processEvents()
        mod._fleet_store_states = lambda: [{'alias': '假店', 'platform': '假平台', 'page_state': '已登录', 'fleet': {'phase': 'RUNNING'}}]
        diagnostics.check_jev_api = lambda: {'detail': '样本结果'}
    def tearDown(self):
        self.card.close(); self.card.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    def check_unknown(self):
        label = self.card._result_label
        self.assertIn('未确认', label.text())
        self.assertNotIn('已连通', label.text()); self.assertNotIn('接口正常', label.text())
        self.assertIn('店铺状态快照', label.text()); self.assertIn('不代表平台网络检测结果', label.text())
        self.assertIn('假店', label.text())
    def refresh(self):
        with_result = QSignalSpy(self.card._result_ready)
        self.card.refresh()
        self.assertTrue(bool(with_result) or with_result.wait(3000))
        app.processEvents()
        self.assertTrue(self.card._probe_btn.isEnabled())
    def test_none_empty_and_non_mapping_are_unconfirmed(self):
        for value in (None, {}, False, 'not a snapshot'):
            with self.subTest(value=value):
                mod.quota_client = lambda value=value: types.SimpleNamespace(check_quota_response=lambda: value)
                self.refresh(); self.check_unknown()
    def test_confirmed_probe_only_reports_response(self):
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: True)
        label = self.card._result_label; self.refresh()
        self.assertIs(self.card._result_label, label)
        self.assertIn('已返回数据', label.text()); self.assertNotIn('接口正常', label.text())
        self.assertIn('店铺状态快照', label.text())
    def test_factory_or_request_exception_is_unconfirmed(self):
        def fail(): raise RuntimeError('synthetic failure')
        mod.quota_client = fail; self.refresh(); self.check_unknown()
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=fail)
        self.refresh(); self.check_unknown()
    def test_empty_stores_stays_unconfirmed(self):
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: False)
        mod._fleet_store_states = lambda: []
        self.refresh(); self.assertIn('暂无可用店铺状态快照', self.card._result_label.text())
        self.assertIn('不代表平台网络检测结果', self.card._result_label.text())
    def test_invalid_rows_are_safe_and_marked_incomplete(self):
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: False)
        mod._fleet_store_states = lambda: [None, 123, {'alias':'假店','platform':'假平台','page_state':'已登录','fleet':'invalid'}, {'alias':[],'platform':{},'page_state':3,'fleet':{'phase':[]}}]
        self.refresh(); text = self.card._result_label.text()
        self.assertIn('假店', text); self.assertIn('待核验', text)
        self.assertIn('部分店铺状态快照无法完整读取', text)
        self.assertNotIn('暂无已接入店铺', text)
    def test_invalid_snapshot_container_or_read_error_stays_unknown(self):
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: False)
        def fail(): raise RuntimeError('synthetic read failure')
        for factory in (lambda: None, lambda: {}, lambda: 'broken', fail):
            with self.subTest(factory=factory):
                mod._fleet_store_states = factory; self.refresh(); text = self.card._result_label.text()
                self.assertIn('暂无可用店铺状态快照', text)
                self.assertIn('部分店铺状态快照无法完整读取', text)
                self.assertNotIn('暂无已接入店铺', text)
    def test_initial_copy_describes_a_snapshot(self):
        self.assertIn('状态快照', self.card._result_label.text())
        self.assertNotIn('检查各平台网络连通性', self.card._result_label.text())
    def test_button_keeps_ui_responsive_and_reports_jev_rejection(self):
        began = threading.Event()
        finish = threading.Event()
        workers = []
        gui_thread = threading.get_ident()
        completions = []
        def completed(text):
            on_gui = threading.get_ident() == gui_thread
            completions.append((on_gui, on_gui and self.card._probe_btn.isEnabled(),
                                on_gui and self.card._result_label.text() == text))
        self.card._result_ready.connect(completed, Qt.ConnectionType.DirectConnection)
        mod.quota_client = lambda: types.SimpleNamespace(check_quota_response=lambda: False)
        def check():
            workers.append(threading.get_ident())
            began.set()
            finish.wait(3)
            return {'status': 'error', 'detail': '服务可达，决策请求被拒绝（HTTP 403）'}
        diagnostics.check_jev_api = check
        result = QSignalSpy(self.card._result_ready)
        self.assertFalse(began.is_set())
        try:
            self.card._probe_btn.click()
            self.assertTrue(began.wait(2))
            self.assertFalse(self.card._probe_btn.isEnabled())
            self.assertIn('正在检测', self.card._result_label.text())
            self.card.refresh()
        finally:
            finish.set()
        self.assertTrue(bool(result) or result.wait(3000))
        app.processEvents()
        self.assertEqual(len(workers), 1)
        self.assertNotEqual(workers[0], threading.get_ident())
        self.assertIn('决策请求被拒绝（HTTP 403）', self.card._result_label.text())
        self.assertIn('假店', self.card._result_label.text())
        self.assertTrue(self.card._probe_btn.isEnabled())
        self.assertEqual(completions, [(True, True, True)])
if __name__ == '__main__': unittest.main(verbosity=2)
'''
class NetworkDiagnosticsIsolatedTests(unittest.TestCase):
    def test_page_description_does_not_claim_platform_network_test(self):
        source = (Path(__file__).resolve().parents[1] / 'ui' / 'setting_ui.py').read_text(encoding='utf-8')
        self.assertIn('查看服务端响应及店铺状态快照', source)
        self.assertNotIn('检测各平台网络连通性', source)

    def test_network_status_two_scales(self):
        source = Path(__file__).resolve().parents[1] / 'ui' / 'onedesk_settings_cards.py'
        with tempfile.TemporaryDirectory(prefix='network-status-qt-test-') as tmp:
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
                    self.assertIn('Ran 8 tests', run.stderr)
if __name__ == '__main__': unittest.main()
