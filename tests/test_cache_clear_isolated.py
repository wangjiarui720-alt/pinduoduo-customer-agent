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
from unittest.mock import Mock, patch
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
from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox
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
        maintenance = Mock()
        maintenance.targets.return_value = [
            dict(id=index, binding='fixture', name=name, platform='抖音', status='可清理',
                 enabled=True, usage_bytes=0, storage_bytes=0, usage_pending=False,
                 usage_unavailable=False, storage_unavailable=False)
            for index, name in enumerate(('假店甲', '假店乙'))
        ]
        maintenance.database_usage.return_value = (0, False)
        maintenance.request.side_effect = OSError('fixture write failure')
        self.card.bind_maintenance(maintenance)
        self.card.refresh()
        key = (0, 'fixture')
        selected = self.card._store_checks[key]
        selected.setFocus()
        QTest.keyClick(selected, Qt.Key.Key_Space)
        self.assertEqual(self.card._clear_btn.text(), '清理缓存（1 家）')
        before = self.card._store_box.count()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Ok):
            self.card._on_clear()
        app.processEvents()
        maintenance.request.assert_called_once_with((key,))
        self.assertEqual(self.card._store_box.count(), before)
        self.assertTrue(selected.isChecked())
        self.assertEqual(self.card._clear_btn.text(), '清理缓存（1 家）')
        self.assertIn('清理请求未能保存', self.card._summary.text())
        self.assertFalse(self.calls)
        maintenance.request.side_effect = None
        maintenance.request.return_value = (1, 1)
        self.card._store_checks[(1, 'fixture')].setChecked(True)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Ok):
            self.card._on_clear()
        self.assertIn('已登记 1 家的清理请求', self.card._summary.text())
        self.assertIn('处理结果见店铺状态', self.card._summary.text())
        self.assertIn('另有 1 家的身份或目录无法核对', self.card._summary.text())

        maintenance.request.reset_mock()
        def rebind_during_confirmation(*_args):
            maintenance.targets.return_value[0] = dict(maintenance.targets.return_value[0], binding='new-binding')
            self.card.refresh()
            return QMessageBox.StandardButton.Ok

        with patch.object(QMessageBox, 'question', side_effect=rebind_during_confirmation):
            self.card._on_clear()
        maintenance.request.assert_not_called()
        self.assertIn('所选店铺已变化', self.card._summary.text())
        self.assertFalse(self.card._store_checks[(0, 'new-binding')].isChecked())
        self.assertTrue(self.card._store_checks[(1, 'fixture')].isChecked())

    def test_roster_changes_keep_focus_for_the_same_binding(self):
        maintenance = Mock()
        first, second, added = [
            dict(id=index, binding='fixture', name=name, platform='抖音', status='可清理',
                 enabled=True, usage_bytes=0, storage_bytes=0, usage_pending=False,
                 usage_unavailable=False, storage_unavailable=False)
            for index, name in enumerate(('示例店甲', '示例店乙', '示例店丙'))
        ]
        maintenance.targets.return_value = [first, second]
        maintenance.database_usage.return_value = (0, False)
        self.card.bind_maintenance(maintenance)
        self.card.refresh()
        first_key, second_key = (0, 'fixture'), (1, 'fixture')
        focused = self.card._store_checks[first_key]
        other = self.card._store_checks[second_key]

        def directions():
            layout = self.card._actions
            result = []
            for width in range(220, 420):
                self.card._fit_actions(width)
                result.append(layout.direction())
            return result

        unchecked_directions = directions()
        focused.setFocus()
        QTest.keyClick(focused, Qt.Key.Key_Space)
        self.assertEqual(directions(), unchecked_directions)
        other.setChecked(True)
        maintenance.targets.return_value = [second, added, first]
        self.card.refresh()
        app.processEvents()
        self.assertIs(self.card._store_box.itemAt(2).widget(), focused)
        self.assertIs(self.card._store_box.itemAt(0).widget(), other)
        self.assertTrue(focused.hasFocus())
        self.card.resize(270, 340)
        font = focused.font()
        font.setPointSize(17)
        focused.setFont(font)
        app.processEvents()
        line_spacing = focused.fontMetrics().lineSpacing()
        self.assertGreaterEqual(focused.height(), line_spacing * (focused.text().count('\n') + 1))
        self.assertTrue(focused.hasFocus())
        QTest.keyClick(focused, Qt.Key.Key_Tab)
        self.assertTrue(self.card._refresh_btn.hasFocus())
        QTest.keyClick(self.card._refresh_btn, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(focused.hasFocus())
        QTest.keyClick(focused, Qt.Key.Key_Space)
        self.assertEqual(self.card._selected_targets(), (second_key,))
        QTest.keyClick(focused, Qt.Key.Key_Space)

        replacement = dict(first, binding='replacement')
        maintenance.targets.return_value = [second, replacement]
        self.card.refresh()
        app.processEvents()
        self.assertIs(self.card._store_box.itemAt(0).widget(), other)
        self.assertTrue(self.card._refresh_btn.hasFocus())
        self.assertEqual(self.card._selected_targets(), (second_key,))
        maintenance.refresh_usage.reset_mock()
        QTest.keyClick(self.card._refresh_btn, Qt.Key.Key_Space)
        maintenance.refresh_usage.assert_called_once_with()

        other.setFocus()
        maintenance.targets.return_value = [dict(second, enabled=False), replacement]
        self.card.refresh()
        self.assertIs(self.card._store_box.itemAt(0).widget(), other)
        self.assertTrue(self.card._refresh_btn.hasFocus())
        self.assertFalse(self.card._clear_btn.isEnabled())
        maintenance.request.assert_not_called()

    def test_no_selection_does_not_claim_success_or_change_rows(self):
        self.assertFalse(self.card._clear_btn.isEnabled())
        for row in self.card._store_checks.values():
            self.assertFalse(row.isEnabled())
            row.click()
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
                    self.assertIn('Ran 3 tests', run.stderr)
if __name__ == '__main__': unittest.main()
