# -*- coding: utf-8 -*-
"""
我的订单（OneDesk 套餐页「我的订单」入口 1:1）
================================================

GET /api/orders 列出当前账号订单（套餐名/价格/状态/时间）；服务端
接口就绪前显示「暂无订单 + 接口未就绪」空状态，不阻塞页面。
"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QScrollArea,
                             QVBoxLayout, QWidget)
from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget,
                            PrimaryPushButton, StrongBodyLabel, SubtitleLabel)

_STATUS_COLORS = {
    "paid": ("已支付", "#13835A"),
    "pending": ("待支付", "#B25E02"),
    "cancelled": ("已取消", "#8A94A6"),
    "refunded": ("已退款", "#B42318"),
}


def _fmt_time(value):
    import datetime
    raw = value if isinstance(value, (int, float)) else None
    if raw is None:
        return str(value or "—")
    try:
        ts = float(raw)
        if ts > 1e12:  # 毫秒时间戳
            ts /= 1000.0
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(value)


class _OrderRow(CardWidget):
    """单条订单：套餐名 + 金额 + 状态 + 时间。"""

    def __init__(self, order, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        name_box = QVBoxLayout()
        name_box.setSpacing(2)
        name_label = StrongBodyLabel(str(order.get("item") or "未命名订单"))
        name_label.setWordWrap(True)
        name_box.addWidget(name_label)
        time_label = CaptionLabel(_fmt_time(order.get("created_at") or order.get("time")))
        time_label.setStyleSheet("QLabel { color:#8A94A6; }")
        name_box.addWidget(time_label)
        layout.addLayout(name_box, 1)

        status_key = str(order.get("status") or "pending").lower()
        status_text, status_color = _STATUS_COLORS.get(status_key, (status_key, "#8A94A6"))
        status_label = QLabel(status_text)
        status_label.setStyleSheet(
            "QLabel { color:%s; font-weight:700; font-size:13px; }" % status_color)
        layout.addWidget(status_label)

        price_label = BodyLabel(str(order.get("price") or ""))
        price_label.setStyleSheet("QLabel { color:#4265F5; font-weight:800; font-size:15px; }")
        layout.addWidget(price_label)


class MembershipOrdersDialog(QDialog):
    """「我的订单」：当前账号的订单列表。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("我的订单")
        self.resize(560, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        header = QHBoxLayout()
        back_button = PrimaryPushButton("← 返回")
        back_button.clicked.connect(self.reject)
        header.addWidget(back_button)
        header.addStretch(1)
        title = SubtitleLabel("我的订单")
        title.setStyleSheet("font-size:20px; font-weight:700;")
        header.addWidget(title)
        header.addStretch(1)
        refresh_button = PrimaryPushButton("刷新")
        refresh_button.clicked.connect(self.reload)
        header.addWidget(refresh_button)
        layout.addLayout(header)

        self._empty_label = BodyLabel("")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setStyleSheet("QLabel { color:#8A94A6; }")
        self._empty_label.setWordWrap(True)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._list_host = QWidget()
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(8)
        self._scroll.setWidget(self._list_host)
        layout.addWidget(self._scroll, 1)

        self.reload()

    def reload(self):
        """拉取订单列表；未登录/接口未就绪时展示空状态提示。"""
        from core.quota_client import quota_client
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        client = quota_client()
        if not client.logged_in():
            self._empty_label.setText("尚未登录会员账号，登录后即可查看订单。")
            self._list_layout.addWidget(self._empty_label)
            return
        orders = client.orders()
        if orders is None:
            self._empty_label.setText(
                "暂时无法读取订单（服务端订单接口未就绪或网络不可达）。\n"
                "接口开通后这里将展示全部购买记录。")
            self._list_layout.addWidget(self._empty_label)
            return
        if not orders:
            self._empty_label.setText("暂无订单。前往套餐页选购后，订单会显示在这里。")
            self._list_layout.addWidget(self._empty_label)
            return
        for order in orders:
            if isinstance(order, dict):
                self._list_layout.addWidget(_OrderRow(order))
        self._list_layout.addStretch(1)
