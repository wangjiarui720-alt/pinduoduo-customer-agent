# -*- coding: utf-8 -*-
"""设置页「用户信息设置」两张 1:1 卡片（OneDesk 原程序截图对齐）。

- UserProfileCard「用户信息」：圆形头像 + 用户昵称输入框 + 绑定手机号
  + 「更换头像」「恢复默认」小按钮 + 提示「头像更换后立即保存，仅用于
  本机当前账号，不上传服务器。」
- PasswordChangeCard「设置密码」：账号/手机号 + 旧密码（首次设置可不
  填）+ 新密码 + 确认密码 + 「修改密码」主按钮；走
  quota_client.change_password（server /api/auth/change_password）。

头像/昵称持久化 = ui/avatar_prefs.py（runtime/user_profile.json，与
顶栏头像共用；avatar_changed 信号供 main_ui 同步顶栏）。
"""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QVBoxLayout
from qfluentwidgets import CaptionLabel, CardWidget, LineEdit, PrimaryPushButton, PushButton, StrongBodyLabel

from core.quota_client import quota_client
from ui.avatar_prefs import (apply_avatar_to, load_custom_avatar,
                             load_nickname, save_custom_avatar,
                             save_nickname)
from ui.membership_avatar import MemberAvatar

_AVATAR_NOTE = "头像更换后立即保存，仅用于本机当前账号，不上传服务器。"
_PASSWORD_LOGIN_REQUIRED = "登录后才能设置密码，请在「更多功能」的会员账户卡登录。"


class UserProfileCard(CardWidget):
    """用户信息卡（OneDesk 1:1）：头像/昵称/绑定手机号。"""

    avatar_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("userProfileCard")

        root = QHBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(18)

        # 左列：头像 + 更换/恢复按钮（原程序竖排布局）
        left = QVBoxLayout()
        left.setSpacing(8)
        self.avatar = MemberAvatar(self)
        apply_avatar_to(self.avatar, load_custom_avatar())
        self.avatar.clicked.connect(self._change_avatar)
        left.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignHCenter)
        self.change_button = PushButton("更换头像", self)
        self.change_button.setFixedHeight(28)
        self.change_button.clicked.connect(self._change_avatar)
        left.addWidget(self.change_button)
        self.reset_button = PushButton("恢复默认", self)
        self.reset_button.setFixedHeight(28)
        self.reset_button.clicked.connect(self._reset_avatar)
        left.addWidget(self.reset_button)
        root.addLayout(left, 0)

        # 右列：昵称 + 绑定手机号 + 提示
        right = QVBoxLayout()
        right.setSpacing(6)
        title = StrongBodyLabel("用户信息")
        right.addWidget(title)
        nick_label = CaptionLabel("用户昵称")
        right.addWidget(nick_label)
        self.nickname_edit = LineEdit(self)
        self.nickname_edit.setPlaceholderText("输入本机显示的昵称")
        self.nickname_edit.setAccessibleName("用户昵称")
        nick_label.setBuddy(self.nickname_edit)
        self.nickname_edit.setText(load_nickname())
        self.nickname_edit.setFixedHeight(34)
        self.nickname_edit.editingFinished.connect(self._save_nickname)
        right.addWidget(self.nickname_edit)
        nickname_note = CaptionLabel("按回车或离开输入框后保存到本机。")
        nickname_note.setWordWrap(True)
        self.nickname_edit.setAccessibleDescription(nickname_note.text())
        right.addWidget(nickname_note)
        phone_label = CaptionLabel("绑定手机号")
        right.addWidget(phone_label)
        self.phone_value = QLabel()
        self.phone_value.setTextFormat(Qt.TextFormat.PlainText)
        self.phone_value.setWordWrap(True)
        self.phone_value.setStyleSheet("font-size:13px;color:#142235;border:none;")
        right.addWidget(self.phone_value)
        note = CaptionLabel(_AVATAR_NOTE)
        note.setWordWrap(True)
        right.addWidget(note)
        self._profile_errors = set()
        self.profile_message = CaptionLabel("")
        self.profile_message.setWordWrap(True)
        self.profile_message.setStyleSheet("color:#B87916;")
        right.addWidget(self.profile_message)
        right.addStretch(1)
        root.addLayout(right, 1)
        self.refresh_profile()

    def _change_avatar(self):
        from PyQt6.QtWidgets import QDialog
        from ui.avatar_picker import AvatarPicker
        picker = AvatarPicker(current_name=load_custom_avatar(), parent=self)
        if picker.exec() == QDialog.DialogCode.Accepted:
            name = picker.result_name()
            if not save_custom_avatar(name):
                self._set_profile_error("avatar", True)
                return
            self._set_profile_error("avatar", False)
            apply_avatar_to(self.avatar, name)
            self.avatar_changed.emit()

    def _reset_avatar(self):
        if not save_custom_avatar(None):
            self._set_profile_error("avatar", True)
            return
        self._set_profile_error("avatar", False)
        apply_avatar_to(self.avatar, None)
        self.avatar_changed.emit()

    def _save_nickname(self):
        if not save_nickname(self.nickname_edit.text().strip()):
            self._set_profile_error("nickname", True)
            return
        self._set_profile_error("nickname", False)

    def _set_profile_error(self, field, failed):
        if failed:
            self._profile_errors.add(field)
        else:
            self._profile_errors.discard(field)
        labels = [name for key, name in (("avatar", "头像"), ("nickname", "昵称"))
                  if key in self._profile_errors]
        self.profile_message.setText("、".join(labels) + "保存状态未确认，请检查本地资料后重试。" if labels else "")

    def sync_avatar_from_titlebar(self, name):
        """Apply the avatar already confirmed by the title bar, without reloading drafts."""
        apply_avatar_to(self.avatar, name)
        self._set_profile_error("avatar", False)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_profile()

    def refresh_profile(self):
        """登录态变化后刷新手机号行（重新进入设置页时调用）。"""
        unavailable = "账号状态待核验"
        try:
            client = quota_client()
            if client.logged_in():
                phone = client.phone()
                label = phone.strip() if isinstance(phone, str) and phone.strip() else unavailable
            else:
                label = "未登录（本地模式）"
        except Exception:
            label = unavailable
        self.phone_value.setText(label)


class PasswordChangeCard(CardWidget):
    """设置密码卡（OneDesk 1:1）。服务端 /api/auth/change_password。"""

    membership_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("passwordChangeCard")

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(8)
        title = StrongBodyLabel("设置密码")
        root.addWidget(title)

        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        def _add(label, edit):
            caption = CaptionLabel(label)
            caption.setBuddy(edit)
            edit.setAccessibleName(label)
            edit.setMinimumWidth(120)
            form.addRow(caption, edit)

        self.account_edit = LineEdit(self)
        self.account_edit.setFixedHeight(34)
        self.account_edit.setReadOnly(True)
        self.account_edit.setToolTip("显示当前已登录账号；密码修改仅作用于该账号。")
        try:
            client = quota_client()
            self.account_edit.setText(client.phone() or "" if client.logged_in() else "")
        except Exception:
            pass
        self.account_edit.setPlaceholderText("登录后显示绑定手机号")
        _add("账号/手机号", self.account_edit)

        self.old_edit = self._password_edit("旧密码（首次设置可不填）")
        _add("旧密码（首次设置可不填）", self.old_edit)
        self.new_edit = self._password_edit("8-64 位")
        _add("新密码", self.new_edit)
        self.confirm_edit = self._password_edit("再次输入新密码")
        _add("确认密码", self.confirm_edit)
        root.addLayout(form)

        self.message_label = QLabel("")
        self.message_label.setStyleSheet("font-size:12px;color:#9A6414;border:none;")
        self.message_label.setWordWrap(True)
        root.addWidget(self.message_label)

        button_row = QHBoxLayout()
        self.submit_button = PrimaryPushButton("修改密码", self)
        self.submit_button.setFixedHeight(34)
        self.submit_button.clicked.connect(self._on_submit)
        button_row.addWidget(self.submit_button)
        button_row.addStretch(1)
        root.addLayout(button_row)
        self.membership_button = PushButton("前往会员账户", self)
        self.membership_button.setFixedHeight(34)
        self.membership_button.clicked.connect(self.membership_requested.emit)
        self.membership_button.hide()
        root.addWidget(self.membership_button, 0, Qt.AlignmentFlag.AlignLeft)

    def showEvent(self, event):
        super().showEvent(event)
        unavailable = "当前登录账号暂无法核验，请稍后重试。"
        try:
            client = quota_client()
            logged_in = client.logged_in()
            phone = client.phone() if logged_in else ""
            if logged_in and (not isinstance(phone, str) or not phone.strip()):
                self._set_password_editable(False)
                self._set_message(unavailable)
                return
        except Exception:
            self._set_password_editable(False)
            self._set_message(unavailable)
            return
        self._set_password_editable(bool(logged_in))
        phone = phone.strip()
        if phone != self.account_edit.text().strip():
            self.account_edit.setText(phone)
            self._clear_password_fields()
            self._set_message("" if logged_in else _PASSWORD_LOGIN_REQUIRED)
        elif not logged_in:
            self._set_message(_PASSWORD_LOGIN_REQUIRED)
        elif self.message_label.text() in (unavailable, _PASSWORD_LOGIN_REQUIRED):
            self._set_message("")

    def _set_password_editable(self, editable):
        for control in (self.old_edit, self.new_edit, self.confirm_edit, self.submit_button):
            control.setEnabled(editable)

    @staticmethod
    def _password_edit(placeholder):
        edit = LineEdit()
        edit.setEchoMode(LineEdit.EchoMode.Password)
        edit.setPlaceholderText(placeholder)
        edit.setFixedHeight(34)
        return edit

    def _on_submit(self):
        try:
            client = quota_client()
            if client is None or not client.logged_in():
                self.account_edit.clear()
                self._clear_password_fields()
                self._set_message(_PASSWORD_LOGIN_REQUIRED)
                return
            phone = client.phone()
            if not isinstance(phone, str) or not phone.strip():
                self._set_message("当前登录账号无法核验，未提交修改。")
                return
            phone = phone.strip()
        except Exception:
            self._set_message("当前登录账号无法核验，未提交修改。")
            return
        if self.account_edit.text().strip() != phone:
            self.account_edit.setText(phone)
            self._clear_password_fields()
            self._set_message("登录账号已变化，请核对新账号并重新输入密码。")
            return
        new_password = self.new_edit.text()
        if not (8 <= len(new_password) <= 64):
            self._set_message("新密码长度需为 8-64 位。")
            return
        if new_password != self.confirm_edit.text():
            self._set_message("两次输入的新密码不一致。")
            return
        self.submit_button.setEnabled(False)
        self._set_message("正在提交…")
        try:
            # Check again immediately before calling the existing token-bound API.
            current_phone = client.phone()
            if (not client.logged_in() or not isinstance(current_phone, str)
                    or current_phone.strip() != phone):
                self.submit_button.setEnabled(True)
                self.account_edit.clear()
                self._clear_password_fields()
                self._set_message("登录账号已变化，请核对新账号并重新输入密码。")
                return
        except Exception:
            self.submit_button.setEnabled(True)
            self._set_message("当前登录账号无法核验，未提交修改。")
            return
        try:
            result = client.change_password(self.old_edit.text(), new_password)
        except Exception:
            self.submit_button.setEnabled(True)
            self._set_message("未能确认密码修改结果，请先核对账户状态后再决定是否重试。")
            return
        self.submit_button.setEnabled(True)
        if result is not True:
            self._set_message("未能确认密码修改结果，请先核对账户状态后再决定是否重试。")
            return
        self._clear_password_fields()
        self._set_message("密码已更新。", ok=True)

    def _clear_password_fields(self):
        self.old_edit.clear()
        self.new_edit.clear()
        self.confirm_edit.clear()

    def _set_message(self, text, ok=False):
        self.message_label.setText(text)
        self.membership_button.setVisible(text == _PASSWORD_LOGIN_REQUIRED)
        self.message_label.setStyleSheet(
            "font-size:12px;color:%s;border:none;" % ("#197A67" if ok else "#9A6414"))
