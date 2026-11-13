# -*- coding: utf-8 -*-
"""登录框 Tab 模式（OneDesk loginstyles PhoneTab/AccountTab 1:1）单元测试。"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from ui.membership_login import MembershipLoginDialog  # noqa: E402


class LoginTabModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self):
        dialog = MembershipLoginDialog()
        self.assertEqual(dialog.mode_tabs.count(), 2)
        self.assertEqual(dialog.mode_tabs.tabText(0), "验证码登录")
        self.assertEqual(dialog.mode_tabs.tabText(1), "账号登录")
        return dialog

    def test_default_tab_is_code_register(self):
        """默认验证码登录 Tab：验证码行可见、按钮为「注册并登录」。"""
        dialog = self._dialog()
        self.assertEqual(dialog.mode_tabs.currentIndex(), 0)
        self.assertTrue(dialog._register_mode)
        self.assertFalse(dialog.code_edit.isHidden())
        self.assertFalse(dialog.code_button.isHidden())
        self.assertEqual(dialog.login_button.text(), "注册并登录")
        self.assertIn("设置密码", dialog.password_edit.placeholderText())

    def test_account_tab_switches_fields(self):
        """账号登录 Tab：验证码行隐藏、按钮「登录」、密码占位为「密码」。"""
        dialog = self._dialog()
        dialog.mode_tabs.setCurrentIndex(1)
        self.assertFalse(dialog._register_mode)
        self.assertFalse(dialog.code_edit.isVisible())
        self.assertEqual(dialog.login_button.text(), "登录")
        self.assertEqual(dialog.password_edit.placeholderText(), "密码")

    def test_support_link_present(self):
        """登录支持链接（loginsupportwindow 语义）存在且不抛异常。"""
        dialog = self._dialog()
        self.assertEqual(dialog.support_label.text(), "遇到问题？获取登录支持")
        dialog._show_support()  # InfoBar 通知，不弹窗


if __name__ == "__main__":
    unittest.main()
