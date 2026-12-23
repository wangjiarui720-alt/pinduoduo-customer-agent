"""Check the last-step footer transition without real shop data or services."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from ui.reception_shop_setup import ReceptionShopSetupDialog


class ShopSetupFooterTransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_dialog(self, width=360):
        callback = Mock(return_value=False)
        with patch.object(ReceptionShopSetupDialog, '_available_screen_rect',
                          return_value=QRect(0, 0, width, 500)):
            dialog = ReceptionShopSetupDialog('模拟店铺', {'reply_style': '简短自然'}, callback)
        dialog.show()
        QTest.qWait(30)
        dialog.set_step(4)
        QTest.qWait(20)
        dialog.footer_scroll.ensureWidgetVisible(dialog.next_button, 0, 0)
        QTest.qWait(20)
        self.addCleanup(self.safe_close, dialog)
        return dialog, callback

    @staticmethod
    def safe_close(dialog):
        try:
            dialog.close()
        except RuntimeError:
            pass  # A lifetime test may already have deleted the Qt object.

    @staticmethod
    def fully_visible(strip, button):
        rect = QRect(button.mapTo(strip.viewport(), QPoint()), button.size())
        return strip.viewport().rect().contains(rect)

    def test_mouse_next_reveals_save_at_small_widths(self):
        for width in (360, 400):
            with self.subTest(width=width):
                dialog, callback = self.make_dialog(width)
                self.assertTrue(self.fully_visible(dialog.footer_scroll, dialog.next_button))
                QTest.mouseClick(dialog.next_button, Qt.MouseButton.LeftButton)
                QTest.qWait(30)
                self.assertEqual(dialog.pages.currentIndex(), 5)
                self.assertEqual(dialog.pages.accessibleName(), f"店铺设置，第 6 / 6 步：{dialog.STEPS[5]}")
                self.assertTrue(self.fully_visible(dialog.footer_scroll, dialog.save_button))
                callback.assert_not_called()
                dialog.close()

    def test_keyboard_next_reveals_save_and_keeps_draft(self):
        for width in (360, 400):
            with self.subTest(width=width):
                dialog, callback = self.make_dialog(width)
                dialog.controls['origins'].setPlainText('测试仓库')
                dialog.activateWindow()
                dialog.next_button.setFocus(Qt.FocusReason.TabFocusReason)
                QTest.keyClick(dialog.next_button, Qt.Key.Key_Space)
                QTest.qWait(30)
                self.assertEqual(dialog.pages.currentIndex(), 5)
                self.assertTrue(self.fully_visible(dialog.footer_scroll, dialog.save_button))
                self.assertEqual(dialog.controls['origins'].toPlainText(), '测试仓库')
                callback.assert_not_called()
                QTest.mouseClick(dialog.save_button, Qt.MouseButton.LeftButton)
                callback.assert_called_once()
                self.assertTrue(dialog.isVisible())
                self.assertEqual(dialog.controls['origins'].toPlainText(), '测试仓库')
                dialog.close()

    def test_manual_scroll_before_deferred_reveal_is_respected(self):
        dialog, callback = self.make_dialog()
        bar = dialog.footer_scroll.horizontalScrollBar()
        self.assertGreater(bar.value(), 0)
        dialog.next_button.click()
        self.assertEqual(dialog.pages.currentIndex(), 5)
        bar.setValue(0)
        QTest.qWait(30)
        self.assertEqual(bar.value(), 0)
        callback.assert_not_called()

    def test_existing_left_scroll_is_not_forced_to_the_right(self):
        dialog, callback = self.make_dialog()
        bar = dialog.footer_scroll.horizontalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(0)
        dialog.next_button.click()
        QTest.qWait(30)
        self.assertEqual(dialog.pages.currentIndex(), 5)
        self.assertEqual(bar.value(), 0)
        callback.assert_not_called()

    def test_manual_footer_focus_before_deferred_reveal_remains_visible(self):
        for width in (360, 400):
            for name in ('cancel_button', 'previous_button'):
                with self.subTest(width=width, focused=name):
                    dialog, callback = self.make_dialog(width)
                    dialog.activateWindow()
                    QTest.qWait(10)
                    dialog.next_button.click()
                    self.assertEqual(dialog.pages.currentIndex(), 5)
                    focused = getattr(dialog, name)
                    focused.setFocus(Qt.FocusReason.TabFocusReason)
                    self.assertTrue(focused.hasFocus())
                    bar = dialog.footer_scroll.horizontalScrollBar()
                    selected_scroll = bar.value()
                    QTest.qWait(30)
                    self.assertTrue(focused.hasFocus())
                    self.assertEqual(bar.value(), selected_scroll)
                    self.assertTrue(self.fully_visible(dialog.footer_scroll, focused))
                    callback.assert_not_called()
                    dialog.close()

    def test_rapid_return_cancels_pending_reveal(self):
        dialog, callback = self.make_dialog()
        bar = dialog.footer_scroll.horizontalScrollBar()
        before = bar.value()
        dialog.next_button.click()
        dialog.set_step(4)
        QTest.qWait(30)
        self.assertEqual(dialog.pages.currentIndex(), 4)
        self.assertEqual(bar.value(), before)
        callback.assert_not_called()

    def test_destroy_with_pending_reveal_is_safe(self):
        dialog, callback = self.make_dialog()
        dialog.next_button.click()
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QTest.qWait(30)
        callback.assert_not_called()


if __name__ == '__main__':
    unittest.main()
