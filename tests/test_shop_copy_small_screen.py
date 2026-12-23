"""Verify small-screen copy review without touching real shops or services."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from ui.reception_shop_copy import ReceptionShopCopyDialog


class ShopCopySmallScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_dialog(self, screen, callback, name='模拟来源店'):
        targets = [
            {'label': '抖音 · 同名目标店', 'scope': ('douyin', 'same')},
            {'label': '拼多多 · 同名目标店', 'scope': ('pinduoduo', 'same'), 'blocked': True},
            {'label': '抖音 · 另一个目标店', 'scope': ('douyin', 'other')},
        ]
        with patch.object(ReceptionShopCopyDialog, '_available_screen_rect',
                          return_value=screen, create=True):
            dialog = ReceptionShopCopyDialog(name, targets, callback)
        dialog.show()
        QTest.qWait(50)
        self.addCleanup(self.destroy_dialog, dialog)
        return dialog

    def destroy_dialog(self, dialog):
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def assert_inside_dialog(self, dialog, widget):
        rect = QRect(widget.mapTo(dialog, QPoint()), widget.size())
        self.assertTrue(widget.isVisible())
        self.assertTrue(dialog.rect().contains(rect), (widget.objectName(), rect, dialog.rect()))

    def test_small_screens_keep_review_and_actions_reachable(self):
        for screen in (QRect(0, 0, 533, 533), QRect(-800, -100, 360, 500)):
            with self.subTest(screen=screen):
                callback = Mock(return_value=False)
                dialog = self.make_dialog(screen, callback, name='模拟店铺' * 20)
                self.assertTrue(screen.contains(dialog.frameGeometry()), (screen, dialog.frameGeometry()))
                notice = next(label for label in dialog.findChildren(QLabel)
                              if label.text().startswith('将覆盖所选店铺'))
                cancel = next(button for button in dialog.findChildren(QPushButton)
                              if button.text() == '取消')
                for widget in (dialog.body_scroll, dialog.status, dialog.footer_scroll, cancel, dialog.confirm):
                    self.assert_inside_dialog(dialog, widget)
                self.assertTrue(dialog.body_scroll.widget().rect().contains(
                    QRect(notice.mapTo(dialog.body_scroll.widget(), QPoint()), notice.size())))
                self.assertGreaterEqual(notice.height(), notice.heightForWidth(notice.width()))
                self.assertGreater(dialog.targets.height(), 0)
                self.assertGreaterEqual(cancel.height(), 32)
                self.assertGreaterEqual(dialog.confirm.height(), 32)
                self.assertFalse(dialog.confirm.isEnabled())
                callback.assert_not_called()

    def test_small_screen_difference_preview_switches_with_the_list_selection(self):
        callback = Mock(return_value=False)
        targets = [
            {"label": "抖音 · 第一家", "scope": ("douyin", "one"),
             "differences": [("发货时效", "两天内", "一个工作日内")]},
            {"label": "拼多多 · 第二家", "scope": ("pinduoduo", "two"),
             "differences": [("发货地", "外地仓", "本地仓"),
                             ("换货条件", "旧政策", "请和客服确认具体商品状态。" * 18)]},
        ]
        with patch.object(ReceptionShopCopyDialog, "_available_screen_rect", return_value=QRect(0, 0, 360, 500)):
            dialog = ReceptionShopCopyDialog("模拟来源店", targets, callback)
        self.addCleanup(self.destroy_dialog, dialog)
        dialog.show()
        dialog.targets.setCurrentRow(0)
        dialog.show_changes.setChecked(True)
        QTest.qWait(60)
        self.assertIn("一个工作日内", dialog.change_details.toPlainText())
        dialog.targets.setCurrentRow(1)
        QTest.qWait(40)
        viewport = dialog.body_scroll.viewport()
        details_rect = QRect(dialog.change_details.mapTo(viewport, QPoint()), dialog.change_details.size())
        self.assertTrue(viewport.rect().contains(details_rect), details_rect)
        self.assertIn("拼多多 · 第二家", dialog.change_details.toPlainText())
        self.assertIn("本地仓", dialog.change_details.toPlainText())
        self.assertNotIn("一个工作日内", dialog.change_details.toPlainText())
        self.assertTrue(dialog.change_details.isReadOnly())
        self.assertGreater(dialog.change_details.verticalScrollBar().maximum(), 0)
        self.assertEqual(dialog.body_scroll.horizontalScrollBar().maximum(), 0)
        self.assert_inside_dialog(dialog, dialog.confirm)
        self.assertEqual(dialog.selected_scopes(), [])
        callback.assert_not_called()

    def test_failure_keeps_review_selection_and_success_runs_once(self):
        callback = Mock(side_effect=[False, True])
        dialog = self.make_dialog(QRect(0, 0, 360, 500), callback, name='W' * 200)
        dialog._select_all(True)
        expected = [('douyin', 'same'), ('douyin', 'other')]
        self.assertEqual(dialog.selected_scopes(), expected)
        self.assertFalse(bool(dialog.targets.item(1).flags() & Qt.ItemFlag.ItemIsEnabled))
        dialog.confirm.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(dialog.confirm, Qt.Key.Key_Space)
        QTest.qWait(30)
        callback.assert_called_once_with(expected)
        self.assertEqual(dialog.selected_scopes(), expected)
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertIn('未完成复制', dialog.status.text())
        self.assert_inside_dialog(dialog, dialog.status)
        self.assertGreaterEqual(dialog.status.height(), dialog.status.heightForWidth(dialog.status.width()))
        self.assert_inside_dialog(dialog, dialog.confirm)
        dialog.confirm.click()
        self.assertEqual(callback.call_count, 2)
        self.assertFalse(dialog.copy())
        self.assertEqual(callback.call_count, 2)

    def test_large_screen_preserves_default_size(self):
        dialog = self.make_dialog(QRect(0, 0, 1920, 1080), Mock())
        self.assertEqual((dialog.width(), dialog.height()), (640, 560))

    def test_long_source_and_warning_keep_matching_text_insets_after_font_change(self):
        for source_name in ('模拟来源店铺' * 20, 'W' * 200):
            with self.subTest(source=source_name[:8]):
                dialog = self.make_dialog(QRect(0, 0, 360, 500), Mock(), name=source_name)
                source = dialog.findChild(QLabel, 'copy-source-label')
                notice = next(label for label in dialog.findChildren(QLabel)
                              if label.text().startswith('将覆盖所选店铺'))
                self.assertEqual(source.text(), '复制来源：' + source_name)
                self.assertEqual(source.textFormat(), Qt.TextFormat.PlainText)
                for label in (source, notice):
                    self.assertGreaterEqual(label.contentsMargins().right(), 8)
                    self.assertLessEqual(label.contentsRect().right(), label.rect().right() - 8)
                    expected = label.fontMetrics().boundingRect(
                        QRect(0, 0, max(1, label.contentsRect().width()), 1_000_000),
                        label._FLAGS, label.text()).height()
                    self.assertEqual(label.heightForWidth(label.width()), expected)
                    label.setStyleSheet('font-size:18px;color:#2C3E50')
                    QTest.qWait(20)
                    expected = label.fontMetrics().boundingRect(
                        QRect(0, 0, max(1, label.contentsRect().width()), 1_000_000),
                        label._FLAGS, label.text()).height()
                    self.assertEqual(label.heightForWidth(label.width()), expected)
                    self.assertGreaterEqual(label.height(), expected)

    def test_large_font_keeps_complete_button_text_and_keyboard_access(self):
        original_font = self.app.font()
        self.addCleanup(self.app.setFont, original_font)
        self.app.setFont(QFont('Microsoft YaHei', 18))
        callback = Mock(return_value=False)
        dialog = self.make_dialog(QRect(0, 0, 360, 500), callback)
        dialog._select_all(True)
        cancel = next(button for button in dialog.findChildren(QPushButton)
                      if button.text() == '取消')
        cancel.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(cancel, Qt.Key.Key_Tab)
        QTest.qWait(30)
        self.assertTrue(dialog.confirm.hasFocus())
        self.assertGreaterEqual(dialog.confirm.width(), dialog.confirm.sizeHint().width())
        viewport = dialog.footer_scroll.viewport()
        rect = QRect(dialog.confirm.mapTo(viewport, QPoint()), dialog.confirm.size())
        self.assertTrue(viewport.rect().contains(rect), (rect, viewport.rect()))
        self.assertGreater(dialog.footer_scroll.horizontalScrollBar().maximum(), 0)
        callback.assert_not_called()

    def test_short_screens_allow_full_warning_and_failure_status_to_be_read(self):
        for screen, font_size in ((QRect(0, 0, 320, 400), 10),
                                  (QRect(0, 0, 533, 300), 10),
                                  (QRect(0, 0, 360, 500), 24)):
            with self.subTest(screen=screen, font_size=font_size):
                original_font = self.app.font()
                self.app.setFont(QFont('Microsoft YaHei', font_size))
                try:
                    callback = Mock(return_value=False)
                    dialog = self.make_dialog(screen, callback, name='模拟来源店铺' * 12)
                    dialog._select_all(True)
                    self.assertFalse(dialog.copy())
                    QTest.qWait(50)
                    notice = next(label for label in dialog.findChildren(QLabel)
                                  if label.text().startswith('将覆盖所选店铺'))
                    self.assertGreaterEqual(notice.height(), notice.heightForWidth(notice.width()))
                    self.assertGreaterEqual(dialog.status.height(),
                                            dialog.status.heightForWidth(dialog.status.width()))
                    self.assertTrue(screen.contains(dialog.frameGeometry()))
                    self.assertGreater(dialog.body_scroll.verticalScrollBar().maximum(), 0)
                    dialog.body_scroll.ensureWidgetVisible(notice, 0, 0)
                    QTest.qWait(20)
                    notice_rect = QRect(notice.mapTo(dialog.body_scroll.viewport(), QPoint()), notice.size())
                    self.assertGreaterEqual(notice_rect.top(), 0)
                    self.assertLess(notice_rect.bottom(), dialog.body_scroll.viewport().height())
                    horizontal = dialog.body_scroll.horizontalScrollBar()
                    if horizontal.maximum() > 0:
                        self.assertTrue(horizontal.isVisible())
                        horizontal.setValue(horizontal.maximum())
                        self.assertEqual(horizontal.value(), horizontal.maximum())
                    self.assert_inside_dialog(dialog, dialog.status)
                    self.assert_inside_dialog(dialog, dialog.footer_scroll)
                    self.assertEqual(dialog.selected_scopes(), [('douyin', 'same'), ('douyin', 'other')])
                    callback.assert_called_once_with([('douyin', 'same'), ('douyin', 'other')])
                finally:
                    self.app.setFont(original_font)


if __name__ == '__main__':
    unittest.main()
