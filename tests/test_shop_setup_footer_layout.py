"""Offscreen layout and interaction checks for the setup footer."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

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
