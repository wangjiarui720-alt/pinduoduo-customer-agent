# -*- coding: utf-8 -*-
"""Membership login dialog: phone + password against the Vutide server.

Skippable during the rollout window (VUTIDE_MEMBERSHIP_ENFORCE=0): skipping
keeps the app in local mode (no quota gating). Once the product goes live
the env goes to 1 and the skip button hides.
"""
import os

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout
from qfluentwidgets import PrimaryPushButton, PushButton

from core.quota_client import quota_client


class MembershipLoginDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("观潮工作台 · 账户登录")
        self.setModal(True)
        self.setFixedWidth(360)
        self.skip_login = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(10)

        title = QLabel("登录会员账户")
        title.setStyleSheet("font-size: 17px; font-weight: 600; color: #173353;")
        layout.addWidget(title)

        hint = QLabel("登录后按套餐额度自动接待；跳过则以本地模式运行（不限制额度）。")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size: 12px; color: #6B7A90;")
        layout.addWidget(hint)

        self.phone_edit = QLineEdit(self)
        self.phone_edit.setPlaceholderText("手机号")
        self.phone_edit.setMaxLength(11)
        layout.addWidget(self.phone_edit)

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

        self.login_button.clicked.connect(self._on_login)
        self.skip_button.clicked.connect(self._on_skip)
        self.password_edit.returnPressed.connect(self._on_login)

        enforce = os.environ.get("VUTIDE_MEMBERSHIP_ENFORCE", "0") == "1"
        self.skip_button.setVisible(not enforce)

    def _on_skip(self):
        self.skip_login = True
        self.reject()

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
            self.message_label.setText("登录失败：%s" % exc)
            return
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
