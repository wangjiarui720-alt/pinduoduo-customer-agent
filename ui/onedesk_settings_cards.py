"""OneDesk 风格设置卡片：网络诊断 / AI算力购买 / 我的订单。

内容与 OneDesk AI 的通用设置菜单 1:1 对齐（用户要求），数据全部来自
现有真实来源：QuotaClient（服务端连通/登录态/额度/对账）与车队状态
快照（各店页面就绪情况）。不做任何假数据。
"""
from __future__ import annotations

import json

from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget, PrimaryPushButton,
                            StrongBodyLabel)
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout

from core.quota_client import quota_client


def _fleet_store_states():
    """各店页面/运行状态（只读快照；读取失败返回空列表）。"""
    try:
        with open("runtime/reception_fleet_status.json", encoding="utf-8") as handle:
            data = json.load(handle)
        return [(store.get("alias", "?"), store.get("platform", "?"),
                 store.get("page_state", "?"), (store.get("fleet") or {}).get("phase", "?"),
                 (store.get("fleet") or {}).get("reason", ""))
                for store in data.get("stores", [])]
    except Exception:
        return []


class NetworkDiagnosticsCard(CardWidget):
    """网络诊断：服务端连通性、登录态与各店页面就绪状态。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        title = StrongBodyLabel("网络诊断")
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        self._server_label = BodyLabel("服务端：检测中…")
        self._account_label = BodyLabel("账户：—")
        self._stores_label = BodyLabel("店铺页面：—")
        for label in (self._server_label, self._account_label, self._stores_label):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(label)
        self._detail = CaptionLabel("诊断只读，不发送任何请求以外的数据。")
        self._detail.setStyleSheet("color:#8A94A6;")
        layout.addWidget(self._detail)
        row = QHBoxLayout()
        row.addStretch(1)
        self._probe_btn = PrimaryPushButton("重新检测")
        self._probe_btn.clicked.connect(self.refresh)
        row.addWidget(self._probe_btn)
        layout.addLayout(row)
        self.refresh()

    def refresh(self):
        client = quota_client()
        try:
            client.refresh_quota()
            self._server_label.setText("服务端：已连通 · 额度接口正常")
        except Exception as error:
            self._server_label.setText("服务端：不可达（额度走本地账本兜底）")
            self._detail.setToolTip(str(error)[:200])
        try:
            if client.logged_in():
                self._account_label.setText("账户：已登录 · " + (client.phone() or ""))
            else:
                self._account_label.setText("账户：本地模式（未登录）")
        except Exception:
            self._account_label.setText("账户：状态未知")
        states = _fleet_store_states()
        if states:
            ready = sum(1 for _, _, page, _, _ in states if page == "ready")
            lines = ["%s(%s)：页面%s · %s" % (alias, platform, page, phase)
                     for alias, platform, page, phase, _ in states]
            self._stores_label.setText("店铺页面：%d/%d 就绪\n%s" % (ready, len(states), "\n".join(lines)))
            self._stores_label.setStyleSheet("line-height:1.5;")
        else:
            self._stores_label.setText("店铺页面：暂无状态快照")


class QuotaPurchaseCard(CardWidget):
    """AI算力购买：当前套餐剩余额度与购买入口。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        title = StrongBodyLabel("AI算力购买")
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        self._quota_label = BodyLabel("剩余算力：—")
        self._quota_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._quota_label)
        self._note = CaptionLabel("算力按回复条数消耗；本地模式不限制额度。")
        self._note.setStyleSheet("color:#8A94A6;")
        layout.addWidget(self._note)
        row = QHBoxLayout()
        row.addStretch(1)
        self._buy_btn = PrimaryPushButton("购买算力")
        self._buy_btn.clicked.connect(self._open_purchase)
        row.addWidget(self._buy_btn)
        layout.addLayout(row)
        self.refresh()

    def refresh(self):
        try:
            snapshot = quota_client().snapshot() or {}
            if snapshot:
                try:
                    remaining = int(snapshot.get("daily_limit", 0)) - int(snapshot.get("used_today", 0))
                except (TypeError, ValueError):
                    remaining = "—"
                self._quota_label.setText("剩余算力：%s · 套餐：%s · 今日上限：%s" % (
                    remaining, snapshot.get("plan", "—"), snapshot.get("daily_limit", "—")))
            else:
                self._quota_label.setText("剩余算力：登录后可见")
        except Exception:
            self._quota_label.setText("剩余算力：暂时不可读（服务端不可达）")

    def _open_purchase(self):
        """内置跳转到套餐页（不弹窗），返回设置时刷新额度快照。"""
        window = self.window()
        view = getattr(window, "membership_plans_view", None)
        if view is None:
            return
        window.switchTo(view)
        self.refresh()


class MyOrdersCard(CardWidget):
    """我的订单：套餐用量对账（本机已发 vs 服务端计）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        title = StrongBodyLabel("我的订单")
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        self._plan_label = BodyLabel("当前套餐：—")
        self._usage_label = BodyLabel("今日用量：—")
        self._reconcile_label = BodyLabel("对账：—")
        for label in (self._plan_label, self._usage_label, self._reconcile_label):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(label)
        self._note = CaptionLabel("对账口径：本机发送账本 vs 服务端计费计数。")
        self._note.setStyleSheet("color:#8A94A6;")
        layout.addWidget(self._note)
        row = QHBoxLayout()
        row.addStretch(1)
        self._orders_btn = PrimaryPushButton("查看订单")
        self._orders_btn.clicked.connect(self._open_orders)
        row.addWidget(self._orders_btn)
        layout.addLayout(row)
        self.refresh()

    def _open_orders(self):
        """内置跳转到我的订单页（不弹窗），返回时刷新额度快照。"""
        window = self.window()
        view = getattr(window, "membership_orders_view", None)
        if view is None:
            return
        window.switchTo(view)
        self.refresh()

    def refresh(self):
        from ui.membership_panel import _local_sent_today
        try:
            client = quota_client()
            snapshot = client.snapshot() or {}
            if snapshot:
                self._plan_label.setText("当前套餐：%s · 店铺上限：%s" % (
                    snapshot.get("plan", "—"), snapshot.get("shop_limit", "—")))
                self._usage_label.setText("今日用量：服务端计 %s / %s" % (
                    snapshot.get("used_today", "—"), snapshot.get("daily_limit", "—")))
            else:
                self._plan_label.setText("当前套餐：未登录（本地模式）")
                self._usage_label.setText("今日用量：本地账本统计")
            local_count = _local_sent_today()
            self._reconcile_label.setText("对账：本机已发 %s 条 · 服务端计 %s" % (
                local_count, snapshot.get("used_today", "—")))
        except Exception:
            self._reconcile_label.setText("对账：本地账本不可读")
