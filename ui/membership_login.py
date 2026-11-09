# -*- coding: utf-8 -*-
"""Membership login/register dialog against the Vutide server.

Two states in one dialog (login / register) to keep OneDesk-style visuals.
Skippable during the rollout window (VUTIDE_MEMBERSHIP_ENFORCE=0): skipping
keeps the app in local mode (no quota gating). Once the product goes live
the env goes to 1 and the skip button hides.

Error details from the server are mapped to fixed Chinese copy — raw
English details never reach the user.
"""
import os
import re

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout
from qfluentwidgets import PrimaryPushButton, PushButton

from core.quota_client import quota_client

_PHONE_RE = re.compile(r"^1\d{10}$")

_ERROR_COPY = {
    "phone_registered": "该手机号已注册，请直接登录",
    "code_unverified": "验证码不正确或已过期，请重新获取",
    "credentials_unverified": "手机号或密码不正确",
    "account_disabled": "该账号已被停用，请联系客服",
    "phone_format_invalid": "手机号格式不正确",
    "password_too_weak": "密码需 8-64 位",
}


def _friendly(exc_text):
    return _ERROR_COPY.get(str(exc_text), "网络异常，请稍后重试")


class MembershipLoginDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("观潮工作台 · 账户登录")
        self.setModal(True)
        self.setFixedWidth(360)
        self.skip_login = False
        self._code_timer = QTimer(self)
        self._code_timer.setInterval(1000)
        self._code_timer.timeout.connect(self._tick_countdown)
        self._countdown = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(10)

        self.title_label = QLabel("登录会员账户")
        self.title_label.setStyleSheet("font-size: 17px; font-weight: 600; color: #173353;")
        layout.addWidget(self.title_label)

        self.hint_label = QLabel("登录后按套餐额度自动接待；跳过则以本地模式运行（不限制额度）。")
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("font-size: 12px; color: #6B7A90;")
        layout.addWidget(self.hint_label)

        self.phone_edit = QLineEdit(self)
        self.phone_edit.setPlaceholderText("手机号")
        self.phone_edit.setMaxLength(11)
        layout.addWidget(self.phone_edit)

        # Register-only widgets (hidden in login state).
        self.code_row = QHBoxLayout()
        self.code_edit = QLineEdit(self)
        self.code_edit.setPlaceholderText("验证码")
        self.code_edit.setMaxLength(6)
        self.code_button = PushButton("获取验证码", self)
        self.code_button.clicked.connect(self._on_request_code)
        self.code_row.addWidget(self.code_edit, 1)
        self.code_row.addWidget(self.code_button)
        layout.addLayout(self.code_row)

        self.password_edit = QLineEdit(self)
        self.password_edit.setPlaceholderText("密码")
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.password_edit)

        self.message_label = QLabel("")
        self.message_label.setStyleSheet("font-size: 12px; color: #D54343;")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        buttons = QHBoxLayout()
        self.login_button = PrimaryPushButton("登录", self)
        self.skip_button = PushButton("暂不登录", self)
        buttons.addWidget(self.login_button, 1)
        buttons.addWidget(self.skip_button, 1)
        layout.addLayout(buttons)

        self.switch_label = PushButton("没有账号？注册", self)
        self.switch_label.setStyleSheet("font-size: 12px; color: #2C87F2; border: none; background: transparent;")
        layout.addWidget(self.switch_label)

        self.login_button.clicked.connect(self._on_primary)
        self.skip_button.clicked.connect(self._on_skip)
        self.switch_label.clicked.connect(self._toggle_mode)
        self.password_edit.returnPressed.connect(self._on_primary)

        enforce = os.environ.get("VUTIDE_MEMBERSHIP_ENFORCE", "0") == "1"
        self.skip_button.setVisible(not enforce)

        self._register_mode = False
        self._show(self.code_row, False)

    # ---- state switching ---------------------------------------------------

    def _toggle_mode(self):
        self._register_mode = not self._register_mode
        if self._register_mode:
            self.title_label.setText("注册会员账户")
            self.hint_label.setText("注册即赠 7 天试用：每日 50 条 AI 回复、可绑 1 家店铺。")
            self.password_edit.setPlaceholderText("设置密码（8-64 位）")
            self._show(self.code_row, True)
            self.login_button.setText("注册")
            self.switch_label.setText("已有账号？返回登录")
        else:
            self.title_label.setText("登录会员账户")
            self.hint_label.setText("登录后按套餐额度自动接待；跳过则以本地模式运行（不限制额度）。")
            self.password_edit.setPlaceholderText("密码")
            self._show(self.code_row, False)
            self.login_button.setText("登录")
            self.switch_label.setText("没有账号？注册")
        self.message_label.setText("")

    def _show(self, widget_layout, visible):
        for i in range(widget_layout.count()):
            w = widget_layout.itemAt(i).widget()
            if w is not None:
                w.setVisible(visible)

    # ---- actions -------------------------------------------------------------

    def _on_skip(self):
        self._code_timer.stop()
        self.skip_login = True
        self.reject()

    def _on_primary(self):
        if self._register_mode:
            self._on_register()
        else:
            self._on_login()

    def _on_login(self):
        phone = self.phone_edit.text().strip()
        password = self.password_edit.text()
        if not phone or not password:
            self.message_label.setText("请输入手机号和密码")
            return
        self.login_button.setEnabled(False)
        self.message_label.setText("登录中…")
        try:
            quota_client().login(phone, password)
        except Exception as exc:
            self.login_button.setEnabled(True)
            self.message_label.setText(_friendly(exc))
            return
        self.accept()

    def _on_request_code(self):
        phone = self.phone_edit.text().strip()
        if not _PHONE_RE.match(phone):
            self.message_label.setText("请输入正确的 11 位手机号")
            return
        self.code_button.setEnabled(False)
        self.message_label.setText("发送中…")
        try:
            quota_client().request_code(phone)
        except Exception as exc:
            self.code_button.setEnabled(True)
            self.message_label.setText(_friendly(exc))
            return
        self.message_label.setText("验证码已发送，请查收短信")
        self._countdown = 60
        self.code_button.setText("重新发送(60s)")
        self._code_timer.start()

    def _tick_countdown(self):
        self._countdown -= 1
        if self._countdown <= 0:
            self._code_timer.stop()
            self.code_button.setText("获取验证码")
            self.code_button.setEnabled(True)
        else:
            self.code_button.setText("重新发送(%ds)" % self._countdown)

    def _on_register(self):
        phone = self.phone_edit.text().strip()
        code = self.code_edit.text().strip()
        password = self.password_edit.text()
        if not _PHONE_RE.match(phone):
            self.message_label.setText("请输入正确的 11 位手机号")
            return
        if not re.match(r"^\d{6}$", code):
            self.message_label.setText("请输入 6 位短信验证码")
            return
        if not (8 <= len(password) <= 64):
            self.message_label.setText("密码需 8-64 位")
            return
        self.login_button.setEnabled(False)
        self.message_label.setText("注册中…")
        try:
            quota_client().register(phone, code, password)
        except Exception as exc:
            self.login_button.setEnabled(True)
            text = str(exc)
            if text in _ERROR_COPY:
                self.message_label.setText(_ERROR_COPY[text])
            else:
                self.message_label.setText(_friendly(text))
            return
        self._code_timer.stop()
        self.accept()


def ensure_membership_login(parent=None):
    """Show the dialog when no valid session exists; refresh on autologin.

    Returns True when generation may proceed (logged in, or skipped in
    rollout mode). Never raises.
    """
    try:
        client = quota_client()
        if client.logged_in():
            client.refresh_quota()
            return True
        dialog = MembershipLoginDialog(parent)
        dialog.exec_()
        if dialog.skip_login:
            return not os.environ.get("VUTIDE_MEMBERSHIP_ENFORCE", "0") == "1"
        return client.logged_in()
    except Exception:
        # Login must never block app startup.
        return True
