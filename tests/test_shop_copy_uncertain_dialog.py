"""Copy dialog protects unknown outcomes using temporary data only."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from ui.reception_shop_copy import ReceptionShopCopyDialog


class ShopCopyUncertainDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.target_file = Path(self.temp.name) / 'result.json'
        self.callback = Mock(return_value=False)
        self.dialog = ReceptionShopCopyDialog('来源店', [
            {'scope': ('douyin', 'a'), 'label': '抖音 · A'},
            {'scope': ('pinduoduo', 'b'), 'label': '拼多多 · B'},
            {'scope': ('douyin', 'c'), 'label': '抖音 · C', 'blocked': True},
        ], self.callback)
        self.dialog.targets.item(0).setCheckState(Qt.CheckState.Checked)

    def tearDown(self):
        if not sip.isdeleted(self.dialog):
            self.dialog.close()
            self.dialog.deleteLater()
        self.app.processEvents()

    def test_written_then_exception_is_unknown_and_cannot_retry(self):
        def write_then_raise(scopes):
            self.assertEqual(scopes, [('douyin', 'a')])
            self.target_file.write_text('committed', encoding='utf-8')
            # A nested callback can change items even though user input is
            # disabled; the dialog must still show the attempted selection.
            self.dialog.targets.item(0).setCheckState(Qt.CheckState.Unchecked)
            self.dialog.targets.item(1).setCheckState(Qt.CheckState.Checked)
            raise RuntimeError('private details')
        self.callback.side_effect = write_then_raise
        self.assertFalse(self.dialog.copy())
        self.assertEqual(self.target_file.read_text(encoding='utf-8'), 'committed')
        self.assertEqual(self.dialog.selected_scopes(), [('douyin', 'a')])
        self.assertIn('结果未确认', self.dialog.status.text())
        self.assertIn('可能已修改', self.dialog.status.text())
        self.assertNotIn('private details', self.dialog.status.text())
        self.assertFalse(self.dialog.confirm.isEnabled())
        self.assertFalse(self.dialog.targets.isEnabled())
        self.assertFalse(self.dialog.select_all.isEnabled())
        self.assertTrue(self.dialog.cancel_button.isEnabled())
        self.dialog._select_all(True)
        self.dialog.targets.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.dialog.targets.item(1).setCheckState(Qt.CheckState.Checked)
        self.dialog._update()
        self.assertFalse(self.dialog.copy())
        self.assertEqual(self.dialog.selected_scopes(), [('douyin', 'a')])
        self.assertFalse(self.dialog.confirm.isEnabled())
        self.assertIn('结果未确认', self.dialog.status.text())
        self.assertEqual(self.callback.call_count, 1)

    def test_missing_callback_result_requires_verification_before_retry(self):
        self.callback.return_value = None
        self.assertFalse(self.dialog.copy())
        self.assertIn("结果未确认", self.dialog.status.text())
        self.assertEqual(self.dialog.selected_scopes(), [("douyin", "a")])
        self.assertFalse(self.dialog.confirm.isEnabled())
        self.assertFalse(self.dialog.copy())
        self.callback.assert_called_once_with([("douyin", "a")])

    def test_definite_false_preserves_selection_and_allows_retry(self):
        self.callback.side_effect = [False, True]
        self.assertFalse(self.dialog.copy())
        self.assertIn('未完成复制', self.dialog.status.text())
        self.assertEqual(self.dialog.selected_scopes(), [('douyin', 'a')])
        self.assertTrue(self.dialog.targets.isEnabled())
        self.assertTrue(self.dialog.confirm.isEnabled())
        self.assertTrue(self.dialog.copy())
        self.assertFalse(self.dialog.copy())
        self.assertEqual(self.callback.call_count, 2)

    def test_reentry_and_close_during_callback_cannot_double_submit(self):
        def reenter(scopes):
            self.assertEqual(scopes, [('douyin', 'a')])
            self.assertFalse(self.dialog.cancel_button.isEnabled())
            self.assertFalse(self.dialog.copy())
            self.dialog.reject()
            self.assertIn('正在提交', self.dialog.status.text())
            return False
        self.callback.side_effect = reenter
        self.assertFalse(self.dialog.copy())
        self.assertEqual(self.callback.call_count, 1)
        self.assertTrue(self.dialog.confirm.isEnabled())
        self.assertTrue(self.dialog.cancel_button.isEnabled())
        self.assertEqual(self.dialog.selected_scopes(), [('douyin', 'a')])

    def test_blocked_reason_and_default_are_visible_without_enabling_items(self):
        dialog = ReceptionShopCopyDialog('来源店', [
            {'scope': ('douyin', 'a'), 'label': '目标 A', 'blocked': True,
             'blocked_reason': '上次操作结果未确认，请先核对'},
            {'scope': ('douyin', 'b'), 'label': '目标 B', 'blocked': True},
        ], self.callback)
        self.addCleanup(dialog.deleteLater)
        first, second = dialog.targets.item(0), dialog.targets.item(1)
        self.assertIn('上次操作结果未确认', first.text())
        self.assertIn('上次操作结果未确认', first.toolTip())
        self.assertIn('有未保存草稿', second.text())
        self.assertFalse(first.flags() & Qt.ItemFlag.ItemIsEnabled)
        self.assertFalse(second.flags() & Qt.ItemFlag.ItemIsEnabled)
        dialog._select_all(True)
        self.assertEqual(dialog.selected_scopes(), [])
        self.callback.assert_not_called()

    def test_dialog_destroyed_during_callback_does_not_touch_deleted_widgets(self):
        def destroy(_scopes):
            sip.delete(self.dialog)
            raise RuntimeError('result unknown')
        self.callback.side_effect = destroy
        self.assertFalse(self.dialog.copy())
        self.assertEqual(self.callback.call_count, 1)


if __name__ == '__main__':
    unittest.main()
