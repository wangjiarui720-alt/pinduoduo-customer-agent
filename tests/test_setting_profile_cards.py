# -*- coding: utf-8 -*-
"""设置页「用户信息/设置密码」1:1 卡片测试（OneDesk 原程序截图对齐）。"""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from ui.avatar_prefs import (load_custom_avatar, load_nickname,  # noqa: E402
                             load_profile, save_custom_avatar,
                             save_nickname, user_profile_path)
from ui.setting_profile_cards import (_AVATAR_NOTE,  # noqa: E402
                                      PasswordChangeCard, UserProfileCard)


class AvatarPrefsTests(unittest.TestCase):
    def setUp(self):
        import ui.avatar_prefs as prefs
        self._orig_path = prefs._PROFILE_PATH
        prefs._PROFILE_PATH = user_profile_path().parent / "user_profile_test.json"
        if prefs._PROFILE_PATH.exists():
            prefs._PROFILE_PATH.unlink()

    def tearDown(self):
        import ui.avatar_prefs as prefs
        if prefs._PROFILE_PATH.exists():
            prefs._PROFILE_PATH.unlink()
        prefs._PROFILE_PATH = self._orig_path

    def test_avatar_and_nickname_roundtrip(self):
        save_custom_avatar("icon_01.png")
        self.assertEqual(load_custom_avatar(), "icon_01.png")
        save_nickname("小店客服")
        self.assertEqual(load_nickname(), "小店客服")
        # 恢复默认：avatar 键移除但 nickname 保留
        save_custom_avatar(None)
        self.assertIsNone(load_custom_avatar())
        self.assertEqual(load_nickname(), "小店客服")
        data = load_profile()
        self.assertNotIn("avatar", data)

    def test_invalid_avatar_name_rejected(self):
        save_custom_avatar("../evil.png")
        self.assertIsNone(load_custom_avatar())  # 路径穿越校验


class UserProfileCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import ui.avatar_prefs as prefs
        self._orig_path = prefs._PROFILE_PATH
        prefs._PROFILE_PATH = user_profile_path().parent / "user_profile_card_test.json"
        if prefs._PROFILE_PATH.exists():
            prefs._PROFILE_PATH.unlink()

    def tearDown(self):
        import ui.avatar_prefs as prefs
        if prefs._PROFILE_PATH.exists():
            prefs._PROFILE_PATH.unlink()
        prefs._PROFILE_PATH = self._orig_path

    def _card(self):
        import ui.avatar_prefs as prefs
        return UserProfileCard(), prefs._PROFILE_PATH

    def test_texts_and_buttons(self):
        card, _ = self._card()
        from PyQt6.QtWidgets import QLabel, QPushButton
        texts = [w.text() for w in card.findChildren(QLabel)]
        self.assertIn("用户昵称", texts)
        self.assertIn("绑定手机号", texts)
        self.assertIn(_AVATAR_NOTE, texts)
        buttons = [w.text() for w in card.findChildren(QPushButton)]
        self.assertIn("更换头像", buttons)
        self.assertIn("恢复默认", buttons)

    def test_nickname_persists_on_editing_finished(self):
        card, path = self._card()
        card.nickname_edit.setText("测试昵称")
        card.nickname_edit.editingFinished.emit()
        self.assertEqual(load_nickname(), "测试昵称")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["nickname"], "测试昵称")

    def test_reset_avatar_emits_signal_and_clears(self):
        card, _ = self._card()
        save_custom_avatar("icon_02.png")
        signals = []
        card.avatar_changed.connect(lambda: signals.append(1))
        card._reset_avatar()
        self.assertEqual(signals, [1])
        self.assertIsNone(load_custom_avatar())

    def test_phone_row_reflects_login_state(self):
        card, _ = self._card()
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=True), \
                patch.object(QuotaClient, "phone", return_value="18813965334"):
            card.refresh_profile()
        self.assertEqual(card.phone_value.text(), "18813965334")


class PasswordChangeCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _card(self):
        return PasswordChangeCard()

    def test_texts_and_fields(self):
        card = self._card()
        self.assertEqual(card.old_edit.placeholderText(), "旧密码（首次设置可不填）")
        from PyQt6.QtWidgets import QLabel, QPushButton
        texts = [w.text() for w in card.findChildren(QLabel)]
        self.assertIn("设置密码", texts)
        self.assertIn("新密码", texts)
        self.assertIn("确认密码", texts)
        buttons = [w.text() for w in card.findChildren(QPushButton)]
        self.assertIn("修改密码", buttons)
        # 密码框都是回显模式
        for edit in (card.old_edit, card.new_edit, card.confirm_edit):
            self.assertEqual(edit.echoMode(), edit.echoMode().Password)

    def test_submit_requires_login(self):
        card = self._card()
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=False):
            card._on_submit()
        self.assertIn("登录", card.message_label.text())

    def test_submit_validates_lengths_and_match(self):
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=True), \
                patch.object(QuotaClient, "phone", return_value="18813965334"):
            card = self._card()
            card.new_edit.setText("short")
            card.confirm_edit.setText("short")
            card._on_submit()
            self.assertIn("8-64 位", card.message_label.text())
            card.new_edit.setText("a" * 10)
            card.confirm_edit.setText("b" * 10)
            card._on_submit()
            self.assertIn("不一致", card.message_label.text())

    def test_submit_success_clears_and_reports(self):
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=True), \
                patch.object(QuotaClient, "phone", return_value="FAKE_PHONE"), \
                patch.object(QuotaClient, "change_password",
                             return_value=True) as change:
            card = self._card()
            card.new_edit.setText("newpassword1")
            card.confirm_edit.setText("newpassword1")
            card.old_edit.setText("oldpassword1")
            card._on_submit()
        change.assert_called_once_with("oldpassword1", "newpassword1")
        self.assertIn("密码已更新", card.message_label.text())
        self.assertEqual(card.new_edit.text(), "")

    def test_submit_error_from_server_is_unconfirmed_and_not_exposed(self):
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=True), \
                patch.object(QuotaClient, "phone", return_value="FAKE_PHONE"), \
                patch.object(QuotaClient, "change_password",
                             side_effect=ValueError("fake_sensitive_error")):
            card = self._card()
            card.new_edit.setText("newpassword1")
            card.confirm_edit.setText("newpassword1")
            card._on_submit()
        # A request exception may be ambiguous and must not echo sensitive text.
        self.assertIn("未能确认", card.message_label.text())
        self.assertNotIn("fake_sensitive_error", card.message_label.text())
        self.assertEqual(card.new_edit.text(), "newpassword1")
        self.assertTrue(card.submit_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
