import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon, QTextDocument
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QPushButton

from ui.native_reception import _ShopCard, _ShopElidedLabel


class ShopCardStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_ai_preference_and_reception_state_are_independent(self):
        for ai_enabled, auto_enabled, state in (
            (True, False, "接待已暂停"),
            (False, True, "值班中"),
            (True, True, "结果待核验"),
            (False, False, "自动回复未开"),
        ):
            with self.subTest(ai=ai_enabled, auto=auto_enabled, state=state):
                card = _ShopCard(QIcon(), "测试店铺", True, "", state == "值班中",
                                 ai_enabled=ai_enabled, auto_reply_enabled=auto_enabled,
                                 reception_state=state)
                self.assertEqual(card.toggle.isChecked(), ai_enabled)
                self.assertFalse(card.toggle.isEnabled())
                self.assertEqual(card.toggle.accessibleName(), "AI 生成偏好已开启" if ai_enabled else "AI 生成偏好已关闭")
                self.assertIn("并不代表自动接待正在运行", card.toggle.toolTip())
                button = card.findChild(QPushButton, "receptionCardState")
                self.assertEqual(button.text(), state)
                requested = QSignalSpy(card.manage_requested)
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                self.assertEqual(len(requested), 1)
                self.assertEqual(card.toggle.isChecked(), ai_enabled)
                card.close()

    def test_login_required_tooltip_preserves_platform_text_literally(self):
        card = _ShopCard(QIcon(), '测试店铺', False, '<b>平台提示</b> &amp;', False,
                         login_required=True, identity_status='未登录')
        state = next(label for label in card.findChildren(_ShopElidedLabel)
                     if label.full_text.startswith('未登录'))
        document = QTextDocument()
        document.setHtml(state.toolTip())
        self.assertIn('<b>平台提示</b> &amp;', document.toPlainText())
        self.assertIn('重新扫码登录', document.toPlainText())
        card.close()


if __name__ == "__main__":
    unittest.main()
