"""Keyboard actions in the overwrite dialog, using fake shops and callback."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent, QRect, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from ui.reception_shop_copy import ReceptionShopCopyDialog


class ShopCopyKeyboardConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_dialog(self, width=1920, height=1080, result=False):
        callback = Mock(return_value=result)
        with patch.object(ReceptionShopCopyDialog, '_available_screen_rect',
                          return_value=QRect(0, 0, width, height)):
            dialog = ReceptionShopCopyDialog('模拟来源', [
                {'label': '模拟店一', 'scope': ('douyin', 'shop-1')},
                {'label': '模拟店二', 'scope': ('pinduoduo', 'shop-2'), 'blocked': True},
            ], callback)
        dialog.show()
        dialog.activateWindow()
        QTest.qWait(40)
        self.addCleanup(self.close_dialog, dialog)
        return dialog, callback

    def close_dialog(self, dialog):
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def check_target(self, dialog):
        dialog.targets.item(0).setCheckState(Qt.CheckState.Checked)
        self.app.processEvents()
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertEqual(dialog.selected_scopes(), [('douyin', 'shop-1')])

    def press(self, widget, key, modifiers=Qt.KeyboardModifier.NoModifier):
        widget.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        self.assertTrue(widget.hasFocus())
        QTest.keyClick(widget, key, modifiers)
        self.app.processEvents()

    def test_enter_in_target_list_or_select_all_neither_cancels_nor_copies(self):
        for width, height in ((1920, 1080), (320, 400)):
            for control in ('targets', 'select_all'):
                for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    with self.subTest(screen=(width, height), control=control, key=key):
                        dialog, callback = self.make_dialog(width, height)
                        self.check_target(dialog)
                        self.press(getattr(dialog, control), key)
                        self.assertTrue(dialog.isVisible())
                        self.assertEqual(dialog.selected_scopes(), [('douyin', 'shop-1')])
                        callback.assert_not_called()
                        dialog.close()

    def test_focused_confirm_supports_enter_keypad_and_space(self):
        for key, modifiers in (
            (Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier),
            (Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier),
            (Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier),
        ):
            with self.subTest(key=key, modifiers=modifiers):
                dialog, callback = self.make_dialog(320, 400)
                self.check_target(dialog)
                self.press(dialog.confirm, key, modifiers)
                callback.assert_called_once_with([('douyin', 'shop-1')])
                self.assertTrue(dialog.isVisible())  # fake failure retains the selection
                self.assertEqual(dialog.selected_scopes(), [('douyin', 'shop-1')])
                dialog.close()

    def test_focused_cancel_enter_or_space_only_cancels(self):
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            with self.subTest(key=key):
                dialog, callback = self.make_dialog()
                self.check_target(dialog)
                self.press(dialog.cancel_button, key)
                self.assertFalse(dialog.isVisible())
                callback.assert_not_called()

    def test_modified_enter_and_auto_repeat_do_not_copy(self):
        dialog, callback = self.make_dialog()
        self.check_target(dialog)
        self.press(dialog.confirm, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        callback.assert_not_called()
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                          Qt.KeyboardModifier.NoModifier, '', True, 1)
        self.app.sendEvent(dialog.confirm, event)
        self.app.processEvents()
        callback.assert_not_called()
        self.assertTrue(dialog.isVisible())

    def test_success_callback_remains_single_and_uses_only_enabled_targets(self):
        dialog, callback = self.make_dialog(result=True)
        self.check_target(dialog)
        dialog.targets.item(1).setCheckState(Qt.CheckState.Checked)
        self.assertEqual(dialog.selected_scopes(), [('douyin', 'shop-1')])
        self.press(dialog.confirm, Qt.Key.Key_Return)
        callback.assert_called_once_with([('douyin', 'shop-1')])
        self.assertFalse(dialog.isVisible())
        self.assertFalse(dialog.copy())
        callback.assert_called_once()


if __name__ == '__main__':
    unittest.main()
