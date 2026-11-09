# -*- coding: utf-8 -*-
"""Membership account card for the settings page (P2).

Shows plan/quota state and a simple reconciliation of local sent replies
against server-side metering. Data loading happens on a worker thread and
lands back on the UI thread via a Qt signal; failures degrade to a hint,
never an error dialog.
"""
import sqlite3
import threading
import time

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout
from qfluentwidgets import BodyLabel, CardWidget, PrimaryPushButton, PushButton, StrongBodyLabel

from core.quota_client import quota_client

_LEDGER = "runtime/reception_auto_reply.sqlite3"
_SENT_STATUSES = ("SENT", "SENT_UNVERIFIED")


def _local_sent_today():
    """Count replies this machine actually sent today (ledger, best-effort)."""
    try:
        midnight = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
        con = sqlite3.connect(_LEDGER)
        try:
            marks = ",".join("?" * len(_SENT_STATUSES))
            row = con.execute(
                "SELECT COUNT(*) FROM reception_messages WHERE status IN (%s) AND updated_at >= ?" % marks,
                (*_SENT_STATUSES, midnight)).fetchone()
            return int(row[0])
        finally:
            con.close()
    except Exception:
        return None


class MembershipAccountCard(CardWidget):
    """会员账户：套餐额度 + 本机/服务端用量对账。"""

    _updated = pyqtSignal(dict, object)  # snapshot, local_count(None on error)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        layout.addWidget(StrongBodyLabel("会员账户"))

        self._status_label = BodyLabel("加载中…")
        self._status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._status_label)

        self._reconcile_label = BodyLabel("对账：—")
        self._reconcile_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._reconcile_label)

        row = QHBoxLayout()
        self._refresh_button = PushButton("刷新", self)
        self._refresh_button.clicked.connect(self.refresh)
        self._action_button = PrimaryPushButton("登录", self)
        self._action_button.clicked.connect(self._on_action)
        row.addWidget(self._refresh_button)
        row.addWidget(self._action_button, 1)
        layout.addLayout(row)

        self._updated.connect(self._apply)
        quota_client().add_listener(lambda _snapshot: self.refresh())
        self.refresh()

    # ---- data ------------------------------------------------------------

    def refresh(self):
        if self._busy:
            return
        self._busy = True

        def worker():
            snapshot = quota_client().refresh_quota() or quota_client().snapshot()
            local_count = _local_sent_today() if quota_client().logged_in() else None
            try:
                self._updated.emit(snapshot or {}, local_count)
            except RuntimeError:
                # 卡片已销毁（窗口关闭/测试拆除与后台刷新竞态），静默收场。
                pass
            self._busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply(self, snapshot, local_count):
        client = quota_client()
        self._action_button.setText("退出登录" if client.logged_in() else "登录")
        if not snapshot:
            self._status_label.setText("未登录（本地模式，不限制额度）")
            self._reconcile_label.setText("对账：登录后可用")
            return
        self._status_label.setText(
            "%s · 今日已用 %s/%s · 店铺 %s 家上限 · %s" % (
                snapshot.get("plan", "?"), snapshot.get("used_today", "?"),
                snapshot.get("daily_limit", "?"), snapshot.get("shop_limit", "?"),
                client.phone() or ""))
        if local_count is None:
            self._reconcile_label.setText("对账：本地账本不可读")
            return
        server_used = int(snapshot.get("used_today", 0))
        diff = server_used - int(local_count)
        note = "一致" if diff == 0 else ("服务端多 %d（离线重放在途或他机使用）" % diff if diff > 0 else "本地多 %d（服务端上报未达，将自动重放）" % -diff)
        self._reconcile_label.setText("对账：本机已发 %d · 服务端计 %d · %s" % (local_count, server_used, note))

    def _on_action(self):
        from ui.membership_login import MembershipLoginDialog
        if quota_client().logged_in():
            quota_client().logout()
            self._apply({}, None)
            return
        dialog = MembershipLoginDialog(self.window())
        dialog.exec_()
        if not dialog.skip_login:
            self.refresh()
