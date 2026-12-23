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

from PyQt6.QtWidgets import QApplication, QDialog  # noqa: E402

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

    def test_cancel_avatar_picker_keeps_current_profile(self):
        self.assertTrue(save_custom_avatar("icon_02.png"))
        self.assertTrue(save_nickname("测试昵称"))
        card, path = self._card()
        self.addCleanup(card.deleteLater)
        before = path.read_bytes()
        signals = []
        card.avatar_changed.connect(lambda: signals.append(True))
        with patch("ui.avatar_picker.AvatarPicker") as picker:
            picker.return_value.exec.return_value = QDialog.DialogCode.Rejected
            card._change_avatar()
            picker.assert_called_once_with(current_name="icon_02.png", parent=card)
            picker.return_value.result_name.assert_not_called()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(signals, [])

    def test_phone_row_reflects_login_state(self):
        card, _ = self._card()
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=True), \
                patch.object(QuotaClient, "phone", return_value="13800000000"):
            card.refresh_profile()
        self.assertEqual(card.phone_value.text(), "13800000000")
        self.assertEqual(card.nickname_edit.placeholderText(), "输入本机显示的昵称")
        self.assertEqual(card.nickname_edit.accessibleName(), "用户昵称")

    def test_profile_read_failure_is_distinct_from_logout_and_keeps_nickname(self):
        card, _ = self._card()
        card.nickname_edit.setText("原昵称")
        with patch("ui.setting_profile_cards.quota_client", side_effect=OSError):
            card.refresh_profile()
        self.assertEqual(card.phone_value.text(), "账号状态待核验")
        self.assertEqual(card.nickname_edit.text(), "原昵称")
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=False):
            card.refresh_profile()
        self.assertEqual(card.phone_value.text(), "未登录（本地模式）")
        self.assertEqual(card.nickname_edit.text(), "原昵称")
        self.assertEqual(card.nickname_edit.placeholderText(), "输入本机显示的昵称")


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
        self.assertEqual(card.new_edit.accessibleName(), "新密码")
        self.assertEqual(card.confirm_edit.accessibleName(), "确认密码")
        # 密码框都是回显模式
        for edit in (card.old_edit, card.new_edit, card.confirm_edit):
            self.assertEqual(edit.echoMode(), edit.echoMode().Password)

    def test_local_mode_offers_membership_before_allowing_password_entry(self):
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=False) as logged_in, \
                patch.object(QuotaClient, "phone", return_value="test-account"):
            card = self._card()
            self.addCleanup(card.close)
            card.show()
            self.assertFalse(card.new_edit.isEnabled())
            self.assertFalse(card.submit_button.isEnabled())
            self.assertTrue(card.membership_button.isVisible())
            card.hide()
            logged_in.return_value = True
            card.show()
            self.assertTrue(card.new_edit.isEnabled())
            self.assertTrue(card.submit_button.isEnabled())
            self.assertFalse(card.membership_button.isVisible())

    def test_password_fields_wrap_when_space_is_tight(self):
        from PyQt6.QtWidgets import QLabel
        card = self._card()
        self.addCleanup(card.close)
        card.resize(270, 500)
        card.show()
        self.app.processEvents()
        caption = next(label for label in card.findChildren(QLabel) if label.buddy() is card.old_edit)
        self.assertGreater(card.old_edit.y(), caption.y())
        self.assertLessEqual(card.width(), 270)
        self.assertGreaterEqual(card.old_edit.width(), 120)

    def test_reopening_password_card_refreshes_account_and_discards_old_inputs(self):
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=True), \
                patch.object(QuotaClient, "phone", return_value="old-account") as phone:
            card = self._card()
            self.addCleanup(card.close)
            card.show()
            card.new_edit.setText("password-draft")
            card.hide()
            card.show()
            self.assertEqual(card.new_edit.text(), "password-draft")
            card.hide()
            phone.return_value = "new-account"
            card.show()
            self.assertEqual(card.account_edit.text(), "new-account")
            self.assertEqual(card.new_edit.text(), "")

    def test_temporary_account_read_failure_does_not_discard_password_draft(self):
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=True), \
                patch.object(QuotaClient, "phone", return_value="test-account") as phone, \
                patch.object(QuotaClient, "change_password") as change:
            card = self._card()
            self.addCleanup(card.close)
            card.new_edit.setText("password-draft")
            phone.side_effect = OSError("temporary")
            card.show()
            self.assertIn("暂无法核验", card.message_label.text())
            self.assertEqual(card.new_edit.text(), "password-draft")
            card._on_submit()
            change.assert_not_called()
            card.hide()
            phone.side_effect = None
            card.show()
            self.assertEqual(card.new_edit.text(), "password-draft")
            self.assertEqual(card.account_edit.text(), "test-account")

    def test_submit_requires_login(self):
        card = self._card()
        self.addCleanup(card.close)
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=False):
            card.show()
            self.assertIn("会员账户卡登录", card.message_label.text())
            card._on_submit()
        self.assertIn("登录", card.message_label.text())

    def test_account_change_discards_passwords_from_previous_account(self):
        from core.quota_client import QuotaClient
        with patch.object(QuotaClient, "logged_in", return_value=True), \
                patch.object(QuotaClient, "phone", return_value="old-account") as phone, \
                patch.object(QuotaClient, "change_password") as change:
            card = self._card()
            card.old_edit.setText("old-password")
            card.new_edit.setText("new-password")
            card.confirm_edit.setText("new-password")
            phone.return_value = "new-account"
            card._on_submit()
        change.assert_not_called()
        self.assertEqual(card.account_edit.text(), "new-account")
        self.assertTrue(all(not edit.text() for edit in (card.old_edit, card.new_edit, card.confirm_edit)))
        self.assertIn("重新输入密码", card.message_label.text())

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
