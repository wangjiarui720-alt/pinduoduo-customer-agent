"""Offscreen layout and interaction checks for the setup footer."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from core.reception_service_profile import DEFAULT_PROFILE
from ui.reception_shop_setup import ReceptionShopSetupDialog


class ShopSetupFooterLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.save = Mock(return_value=False)
        self.copy = Mock(return_value=True)
        self.dialog = ReceptionShopSetupDialog("模拟店铺", {"reply_style": "简短自然"},
                                               self.save, copy_callback=self.copy)
        self.dialog.show()
        self.addCleanup(self.dialog.close)

    def rect(self, widget):
        return QRect(widget.mapTo(self.dialog, widget.rect().topLeft()), widget.size())

    def test_platform_badge_is_plain_text_and_does_not_change_shop_or_draft(self):
        dialog = ReceptionShopSetupDialog("模拟店铺 · 官方店铺 A", {"reply_style": "简短自然"},
                                          self.save, platform_label="抖音")
        self.addCleanup(dialog.close)
        dialog.resize(720, 480)
        dialog.show()
        badge = dialog.findChild(QLabel, "setup-platform-badge")
        self.assertEqual(badge.text(), "抖音")
        self.assertEqual(badge.textFormat(), Qt.TextFormat.PlainText)
        self.assertTrue(dialog.rect().contains(QRect(badge.mapTo(dialog, badge.rect().topLeft()), badge.size())))
        self.assertIn("官方店铺 A", dialog.findChild(QLabel, "setup-shop-label").text())
        dialog.controls["origins"].setPlainText("模拟仓库")
        dialog.set_step(5)
        self.assertEqual(dialog.controls["origins"].toPlainText(), "模拟仓库")
        self.save.assert_not_called()

    def test_finish_copy_action_is_readable_and_reachable(self):
        self.dialog.set_step(5)
        for width, height in ((960, 680), (720, 480)):
            with self.subTest(width=width, height=height):
                self.dialog.resize(width, height)
                QTest.qWait(30)
                scroll = self.dialog.pages.widget(5)
                scroll.ensureWidgetVisible(self.dialog.copy_button)
                self.app.processEvents()
                self.assertGreaterEqual(self.dialog.copy_button.height(), 32)
                position = self.dialog.copy_button.mapTo(scroll.viewport(), self.dialog.copy_button.rect().topLeft())
                self.assertTrue(scroll.viewport().rect().contains(QRect(position, self.dialog.copy_button.size())))
        self.save.assert_not_called()
        self.copy.assert_not_called()

    def test_long_shipping_label_is_legible_and_does_not_touch_field(self):
        QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc')
        self.dialog.setFont(QFont('Microsoft YaHei UI', 9))
        self.dialog.set_step(3)
        page = self.dialog.pages.widget(3).widget()
        label = next(item for item in page.findChildren(QLabel) if item.text() == '运费险超额承担方')
        field = self.dialog.controls['insurance_overage']
        for width in (400, 720):
            with self.subTest(width=width):
                self.dialog.resize(width, 480)
                QTest.qWait(30)
                self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                label_rect = QRect(label.mapTo(page, label.rect().topLeft()), label.size())
                field_rect = QRect(field.mapTo(page, field.rect().topLeft()), field.size())
                self.assertFalse(label_rect.intersects(field_rect))
                if label_rect.top() <= field_rect.bottom() and field_rect.top() <= label_rect.bottom():
                    self.assertGreaterEqual(field_rect.left() - label_rect.right() - 1, 8)

    def test_setup_inputs_have_usable_height_and_keep_draft(self):
        self.dialog.resize(720, 480)
        self.dialog.controls['origins'].set_values(['虚构仓库'])
        expected = self.dialog.values()
        controls = (
            (0, next(button for button in self.dialog.pages.widget(0).findChildren(QPushButton)
                     if button.text() == '开始设置')),
            (1, self.dialog.legacy_style_button),
            (2, self.dialog.controls['custom_courier']),
            (3, self.dialog.controls['shipping_time']),
            (3, self.dialog.controls['insurance']),
            (4, self.dialog.controls['refund']),
            (4, self.dialog.controls['compensation_limit']),
        )
        for step, control in controls:
            with self.subTest(step=step):
                self.dialog.set_step(step)
                scroll = self.dialog.pages.widget(step)
                QTest.qWait(30)
                scroll.ensureWidgetVisible(control)
                self.app.processEvents()
                self.assertGreaterEqual(control.height(), 32)
                point = control.mapTo(scroll.viewport(), control.rect().topLeft())
                self.assertTrue(scroll.viewport().rect().contains(QRect(point, control.size())))
        self.assertEqual(self.dialog.values(), expected)
        self.save.assert_not_called()
        self.copy.assert_not_called()

    def test_long_platform_name_is_elided_but_kept_accessible(self):
        name = "自定义平台名称" * 10
        dialog = ReceptionShopSetupDialog("模拟店铺", {"reply_style": "简短自然"},
                                          self.save, platform_label=name)
        self.addCleanup(dialog.close)
        dialog.show()
        badge = dialog.findChild(QLabel, "setup-platform-badge")
        self.assertLess(len(badge.text()), len(name))
        self.assertEqual(badge.toolTip(), name)
        self.assertEqual(badge.accessibleName(), name)

    def test_summary_uses_available_space_and_long_policy_still_scrolls(self):
        profile = dict(DEFAULT_PROFILE, origins=["模拟仓库"], couriers=["快递 A", "快递 B"],
                       shipping_time="48小时内", custom_courier=False, insurance=True,
                       exchange=True, exchange_note="核对商品情况", refund=True, refund_note="按平台规则",
                       review_gift=False, compensation=False, reply_length="适中")
        settings = {"reply_style": "简短自然", "service_profile": profile}
        dialog = ReceptionShopSetupDialog("模拟店铺", settings, self.save, copy_callback=self.copy)
        self.addCleanup(dialog.close)
        dialog.resize(1400, 800)
        dialog.show()
        dialog.set_step(5)
        self.app.processEvents()
        self.assertGreater(dialog.summary.height(), dialog.summary.minimumHeight())
        self.assertEqual(dialog.summary.verticalScrollBar().maximum(), 0)
        self.assertIn("模拟仓库", dialog.summary.toPlainText())

        policy = "模拟退货政策，请核对商品与订单。" * 30
        dialog.set_step(4)
        dialog.controls["refund_note"].setPlainText(policy)
        dialog.resize(720, 480)
        dialog.set_step(5)
        self.app.processEvents()
        self.assertGreater(dialog.summary.verticalScrollBar().maximum(), 0)
        self.assertTrue(dialog.save_button.isVisible())
        self.assertEqual(dialog.controls["refund_note"].toPlainText(), policy)
        self.save.assert_not_called()
        self.copy.assert_not_called()

    def test_footer_fits_viewports_and_preserves_draft(self):
        d = self.dialog
        d.controls["origins"].setPlainText("隔离测试仓库")
        for width, height in ((720, 480), (960, 680), (1100, 700)):
            with self.subTest(width=width):
                d.resize(width, height)
                for step in (0, 1, 5):
                    d.set_step(step)
                    d.status.setText("模拟提示：" + "请核对配置并保留草稿。" * 5)
                    self.app.processEvents()
                    self.assertEqual((d.width(), d.height()), (width, height))
                    visible = [b for b in (d.cancel_button, d.previous_button,
                                           d.next_button, d.save_button) if b.isVisible()]
                    for button in visible:
                        self.assertGreaterEqual(button.height(), 40)
                        self.assertTrue(d.rect().contains(self.rect(button)), button.text())
                    for left, right in zip(visible, visible[1:]):
                        self.assertFalse(self.rect(left).intersects(self.rect(right)))
                    self.assertEqual(d.controls["origins"].toPlainText(), "隔离测试仓库")
                    self.assertEqual(d.save_button.isVisible(), step == 5)
        self.save.assert_not_called()
        self.copy.assert_not_called()

    def test_keyboard_navigation_and_failed_save_keep_draft(self):
        d = self.dialog
        d.controls["origins"].setPlainText("隔离仓库")
        d.next_button.setFocus()
        QTest.keyClick(d.next_button, Qt.Key.Key_Space)
        self.assertEqual(d.pages.currentIndex(), 1)
        d.set_step(5)
        d.save_button.setFocus()
        self.app.processEvents()
        self.assertTrue(d.save_button.hasFocus())
        QTest.keyClick(d.save_button, Qt.Key.Key_Space)
        self.save.assert_called_once()
        self.assertEqual(d.controls["origins"].toPlainText(), "隔离仓库")
        self.assertIn("当前填写内容仍保留", d.status.text())

    def test_larger_font_and_disabled_buttons_remain_legible_and_contained(self):
        d = self.dialog
        font = QFont(d.font())
        font.setPointSize(max(font.pointSize(), 12) + 3)
        d.setFont(font)
        d.resize(720, 480)
        d.set_step(0)
        self.app.processEvents()
        self.assertFalse(d.previous_button.isEnabled())
        self.assertTrue(d.rect().contains(self.rect(d.previous_button)))
        d.set_step(5)
        d.save_button.setEnabled(False)
        self.app.processEvents()
        self.assertFalse(d.save_button.isEnabled())
        self.assertTrue(d.rect().contains(self.rect(d.save_button)))
        self.save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
