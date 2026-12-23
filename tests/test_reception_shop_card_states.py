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

    def test_auto_reception_toggle_and_reception_state_are_independent(self):
        for auto_enabled, state in (
            (False, "接待已暂停"),
            (True, "值班中"),
            (True, "结果待核验"),
            (False, "自动回复未开"),
        ):
            with self.subTest(auto=auto_enabled, state=state):
                card = _ShopCard(QIcon(), "测试店铺", True, "", state == "值班中",
                                 auto_reply_enabled=auto_enabled,
                                 reception_state=state)
                # 卡片开关现在显示本店自动接待状态；未提供回调时开关禁用（仅供展示）
                self.assertEqual(card.toggle.isChecked(), auto_enabled)
                self.assertFalse(card.toggle.isEnabled())
                self.assertEqual(card.toggle.accessibleName(), "本店自动接待已开启" if auto_enabled else "本店自动接待已关闭")
                self.assertIn("本店自动接待开关", card.toggle.toolTip())
                button = card.findChild(QPushButton, "receptionCardState")
                self.assertEqual(button.text(), "自动未开" if state == "自动回复未开" else state)
                self.assertEqual(button.accessibleName(), state)
                requested = QSignalSpy(card.manage_requested)
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                self.assertEqual(len(requested), 1)
                self.assertEqual(card.toggle.isChecked(), auto_enabled)
                card.close()

    def test_auto_reply_toggle_callback_is_wired(self):
        toggled = []
        card = _ShopCard(QIcon(), "测试店铺", True, "", True,
                         auto_reply_enabled=False,
                         on_auto_reply_toggled=lambda checked: toggled.append(checked))
        self.assertTrue(card.toggle.isEnabled())
        card.toggle.click()
        self.assertEqual(toggled, [True])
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

    def test_expired_chat_route_shows_login_action_with_unresolved_receipt(self):
        card = _ShopCard(QIcon(), '测试店铺', False, '等待平台回执', False,
                         login_required=True, identity_status='登录过期')
        self.addCleanup(card.close)
        label = next(x for x in card.findChildren(_ShopElidedLabel) if '等待平台回执' in x.full_text)
        self.assertTrue(label.full_text.startswith('登录过期'))
        self.assertEqual(label.display_text, '登录过期 · 请重新登录')
        self.assertIn('重新扫码登录', label.toolTip())
        self.assertNotIn('已跳到平台登录页', label.toolTip())


if __name__ == "__main__":
    unittest.main()
