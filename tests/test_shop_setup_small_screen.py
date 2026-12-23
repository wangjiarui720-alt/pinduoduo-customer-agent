"""Keep the six-step shop setup usable on small, high-DPI displays."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel

from ui.reception_shop_setup import ReceptionShopSetupDialog


class ShopSetupSmallScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_dialog(self, available):
        save = Mock(return_value=False)
        copy = Mock(return_value=True)
        with patch.object(ReceptionShopSetupDialog, '_available_screen_rect',
                          return_value=available, create=True):
            dialog = ReceptionShopSetupDialog('模拟店铺', {'reply_style': '简短自然'},
                                              save, copy_callback=copy)
        dialog.show()
        QTest.qWait(30)
        self.addCleanup(dialog.close)
        return dialog, save, copy

    @staticmethod
    def rect_in(widget, parent):
        return QRect(widget.mapTo(parent, QPoint(0, 0)), widget.size())

    def test_small_screen_keeps_all_steps_and_actions_reachable(self):
        d, save, copy = self.make_dialog(QRect(0, 0, 533, 533))
        self.assertLessEqual(d.width(), 533)
        self.assertLessEqual(d.height(), 533)
        self.assertEqual(d.step_scroll.horizontalScrollBar().maximum(), 0)
        viewport = d.step_scroll.viewport()
        for button in d.step_buttons:
            self.assertTrue(viewport.rect().contains(self.rect_in(button, viewport)))
        d.controls['origins'].setPlainText('测试仓库')
        for index in range(6):
            d.set_step(index)
            QTest.qWait(10)
            self.assertEqual(d.pages.currentIndex(), index)
            current = d.step_buttons[index]
            self.assertTrue(d.step_scroll.viewport().rect().contains(
                self.rect_in(current, d.step_scroll.viewport())), current.accessibleName())
            for button in (d.cancel_button, d.previous_button, d.next_button, d.save_button):
                if button.isVisible():
                    self.assertTrue(d.rect().contains(self.rect_in(button, d)), button.text())
                    self.assertGreaterEqual(button.height(), 40)
            self.assertEqual(d.controls['origins'].toPlainText(), '测试仓库')
        summary_view = d.pages.currentWidget().viewport()
        for button in (d.restore_policy_defaults_button, d.copy_button):
            self.assertTrue(summary_view.rect().contains(self.rect_in(button, summary_view)), button.text())
            self.assertGreaterEqual(button.height(), 32)
        save.assert_not_called()
        copy.assert_not_called()

    def test_failed_save_and_copy_keep_the_original_contract(self):
        d, save, copy = self.make_dialog(QRect(0, 0, 533, 533))
        d.controls['origins'].setPlainText('测试仓库')
        d.set_step(5)
        QTest.qWait(10)
        QTest.mouseClick(d.save_button, Qt.MouseButton.LeftButton)
        save.assert_called_once()
        self.assertEqual(d.controls['origins'].toPlainText(), '测试仓库')
        self.assertTrue(d.isVisible())
        self.assertIn('当前填写内容仍保留', d.status.text())
        self.assertFalse(d.copy_settings())
        copy.assert_not_called()
        d.controls['origins'].setPlainText('')
        self.assertTrue(d.copy_settings())
        copy.assert_called_once_with()

    def test_tighter_screen_can_scroll_to_each_footer_action(self):
        d, save, copy = self.make_dialog(QRect(0, 0, 360, 500))
        self.assertLessEqual(d.width(), 360)
        self.assertLessEqual(d.height(), 500)
        d.set_step(1)
        QTest.qWait(10)
        style_scroll = d.pages.currentWidget()
        self.assertEqual(style_scroll.horizontalScrollBar().maximum(), 0)
        for card in d.style_buttons.values():
            for label in card.findChildren(QLabel):
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), label.text())
        style_scroll.ensureWidgetVisible(d.style_preview_reply)
        QTest.qWait(10)
        viewport = style_scroll.viewport()
        self.assertTrue(viewport.rect().contains(self.rect_in(d.style_preview_reply, viewport)))
        d.set_step(5)
        QTest.qWait(30)
        d.activateWindow()
        QTest.qWait(20)
        self.assertGreater(d.step_scroll.horizontalScrollBar().maximum(), 0)
        step_viewport = d.step_scroll.viewport()
        self.assertTrue(step_viewport.rect().contains(self.rect_in(d.step_buttons[-1], step_viewport)))
        self.assertGreater(d.footer_scroll.horizontalScrollBar().maximum(), 0)
        for button in (d.cancel_button, d.previous_button, d.save_button):
            button.setFocus(Qt.FocusReason.TabFocusReason)
            QTest.qWait(10)
            self.assertTrue(d.footer_scroll.viewport().rect().contains(
                self.rect_in(button, d.footer_scroll.viewport())), button.text())
        QTest.keyClick(d.save_button, Qt.Key.Key_Space)
        save.assert_called_once()
        copy.assert_not_called()

    def test_successful_save_uses_the_original_callback_and_values(self):
        save = Mock(return_value=True)
        with patch.object(ReceptionShopSetupDialog, '_available_screen_rect',
                          return_value=QRect(0, 0, 533, 533), create=True):
            d = ReceptionShopSetupDialog('模拟店铺', {'reply_style': '简短自然'}, save)
        d.show()
        QTest.qWait(30)
        self.addCleanup(d.close)
        d.controls['origins'].setPlainText('测试仓库')
        for index in range(5):
            QTest.mouseClick(d.next_button, Qt.MouseButton.LeftButton)
            self.assertEqual(d.pages.currentIndex(), index + 1)
        QTest.mouseClick(d.save_button, Qt.MouseButton.LeftButton)
        save.assert_called_once()
        profile, style = save.call_args.args
        self.assertEqual(profile['origins'], ['测试仓库'])
        self.assertEqual(style, '简短自然')
        self.assertFalse(d.isVisible())

    def test_negative_origin_and_long_shop_name_stay_within_screen(self):
        available = QRect(-1024, -100, 533, 533)
        save = Mock(return_value=False)
        with patch.object(ReceptionShopSetupDialog, '_available_screen_rect',
                          return_value=available, create=True):
            d = ReceptionShopSetupDialog('模拟店铺名称用于测试换行' * 8,
                                         {'reply_style': '简短自然'}, save)
        d.show()
        QTest.qWait(30)
        self.addCleanup(d.close)
        self.assertTrue(available.contains(d.geometry()))
        self.assertTrue(available.contains(d.frameGeometry()))
        d.controls['origins'].setPlainText('测试仓库')
        d.set_step(5)
        QTest.qWait(20)
        self.assertTrue(d.rect().contains(self.rect_in(d.save_button, d)))
        self.assertEqual(d.controls['origins'].toPlainText(), '测试仓库')
        save.assert_not_called()

    def test_actual_qt_screen_bounds_are_respected(self):
        available = self.app.primaryScreen().availableGeometry()
        d = ReceptionShopSetupDialog('模拟店铺', {'reply_style': '简短自然'}, Mock())
        d.show()
        QTest.qWait(30)
        self.addCleanup(d.close)
        self.assertLessEqual(d.width(), available.width())
        self.assertLessEqual(d.height(), available.height())

    def test_wide_screen_retains_default_window_and_unscrolled_steps(self):
        d, save, copy = self.make_dialog(QRect(0, 0, 2560, 1400))
        self.assertEqual((d.width(), d.height()), (960, 680))
        self.assertEqual(d.step_scroll.horizontalScrollBar().maximum(), 0)
        self.assertFalse(d.step_scroll.horizontalScrollBar().isVisible())
        save.assert_not_called()
        copy.assert_not_called()


if __name__ == '__main__':
    unittest.main()
