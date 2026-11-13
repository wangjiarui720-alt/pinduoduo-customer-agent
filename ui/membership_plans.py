# -*- coding: utf-8 -*-
"""
套餐选择页（OneDesk「选择适合您的套餐」1:1，价格为其 50%）
==========================================================

四列卡片：轻享版 / 专业版（推荐）/ 企业版 / 自定义额度。

定价（原 OneDesk 标价 × 50%）：
- 轻享版 ¥198/月  → ¥99/月
- 专业版 ¥3398/年 → ¥1699/年
- 企业版 ¥6798/年 → ¥3399/年
- 自定义额度：¥50 / 1 万次回复。换算依据：折后单价介于专业版
  （¥1699/25W ≈ ¥68/万）与企业版（¥3399/75W ≈ ¥45.3/万）之间取整，
  用户可按需充值任意万次数量，总价 = 数量 × ¥50。

购买动作：未登录先走会员登录；已登录向服务端提交订单
（POST /api/orders，服务端实现就绪前失败时提示联系客服）。
"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout,
                             QLabel, QScrollArea, QSpinBox, QVBoxLayout,
                             QWidget)
from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget,
                            PrimaryPushButton, PushButton, StrongBodyLabel,
                            SubtitleLabel)

# 原程序套餐功能清单（views__dialogs 套餐页截图转录，仅前 3 个套餐）
PLAN_FEATURES = {
    "light": [
        (True, "全自动接待"),
        (True, "店铺 1W 算力，预计 1W 次回复"),
        (True, "店铺数量：8 个"),
        (True, "上下文记忆识别、情绪识别"),
        (True, "边回复边搭建知识库"),
        (True, "约 3 分钟完成训练"),
        (True, "AI 自动学习商品：100 个"),
        (False, "自动转接客服"),
        (False, "商品参数自动学习"),
        (False, "买家图片识别"),
        (True, "添加订单备注"),
        (True, "抽线自动登录"),
        (True, "专属客服服务群，AI 配置无忧"),
        (False, "专员 1V1 深度配置"),
        (False, "高级配置师"),
        (False, "深度驻场"),
    ],
    "pro": [
        (True, "全自动接待"),
        (True, "陶檀 25W 算力，预计 25W 次回复"),
        (True, "店铺数量：无限"),
        (True, "上下文记忆识别、情绪识别"),
        (True, "边回复边搭建知识库"),
        (True, "约 3 分钟完成训练"),
        (True, "AI 自动学习商品：10000 个"),
        (True, "自动转接客服"),
        (True, "自动接待客服"),
        (True, "商品参数自动学习"),
        (True, "买家图片识别"),
        (True, "添加订单备注"),
        (True, "抽线自动登录"),
        (True, "专属客服服务群，AI 配置无忧"),
        (True, "专员 1V1 深度配置"),
        (False, "高级配置师"),
        (False, "深度驻场"),
    ],
    "enterprise": [
        (True, "全自动接待"),
        (True, "陶檀 75W 算力，预计 75W 次回复"),
        (True, "店铺数量：无限"),
        (True, "上下文记忆识别、情绪识别"),
        (True, "边回复边搭建知识库"),
        (True, "约 3 分钟完成训练"),
        (True, "AI 自动学习商品：无限"),
        (True, "自动转接客服"),
        (True, "自动接待客服"),
        (True, "商品参数自动学习"),
        (True, "买家图片识别"),
        (True, "添加订单备注"),
        (True, "抽线自动登录"),
        (True, "专属客服服务群，AI 配置无忧"),
        (True, "专员 1V1 深度配置"),
        (True, "高级配置师"),
        (False, "深度驻场"),
    ],
}

# （key, 名称, 折后价格文本, 适合描述, 推荐角标）
PLANS = [
    ("light", "轻享版", "¥99 /月", "适合新店铺和轻量客服自动化", False),
    ("pro", "专业版", "¥1699 /年", "适合成长型商家和多店运营", True),
    ("enterprise", "企业版", "¥3399 /年", "适合中大型团队和高咨询量店铺", False),
]

CUSTOM_UNIT_PRICE = 50      # ¥ / 1 万次回复（换算见模块 docstring）
CUSTOM_MAX_UNITS = 1000     # 单笔上限：1000 万次

_CHECK_SVG = ("QLabel { color:#13835A; font-size:13px; font-weight:700; }")
_CROSS_SVG = ("QLabel { color:#B8C0CC; font-size:13px; }")
_FEATURE_OK = "QLabel { color:#33415C; font-size:12px; }"
_FEATURE_NO = "QLabel { color:#B8C0CC; font-size:12px; }"


class _PlanCard(CardWidget):
    """单列套餐卡：名称/价格/描述/功能清单/立即购买。"""

    def __init__(self, name, price, subtitle, features, recommended=False,
                 on_buy=None, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(210)
        self.setMaximumWidth(260)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(8)

        top = QHBoxLayout()
        name_label = SubtitleLabel(name)
        name_label.setStyleSheet("font-size:17px;")
        top.addWidget(name_label)
        top.addStretch(1)
        if recommended:
            badge = CaptionLabel("推荐")
            badge.setStyleSheet(
                "QLabel { background:#4265F5; color:#FFFFFF; border-radius:8px;"
                " padding:2px 10px; font-weight:700; }")
            top.addWidget(badge)
        layout.addLayout(top)

        price_label = QLabel(price)
        price_label.setStyleSheet("QLabel { color:#4265F5; font-size:22px; font-weight:800; }")
        layout.addWidget(price_label)

        sub_label = CaptionLabel(subtitle)
        sub_label.setStyleSheet("QLabel { color:#8A94A6; }")
        sub_label.setWordWrap(True)
        layout.addWidget(sub_label)

        layout.addSpacing(4)
        for ok, text in features:
            row = QHBoxLayout()
            row.setSpacing(6)
            mark = QLabel("✓" if ok else "✕")
            mark.setStyleSheet(_CHECK_SVG if ok else _CROSS_SVG)
            row.addWidget(mark)
            body = QLabel(text)
            body.setStyleSheet(_FEATURE_OK if ok else _FEATURE_NO)
            body.setWordWrap(True)
            row.addWidget(body, 1)
            layout.addLayout(row)

        layout.addStretch(1)
        buy_button = PrimaryPushButton("立即购买")
        buy_button.setFixedHeight(38)
        if on_buy is not None:
            buy_button.clicked.connect(on_buy)
        layout.addWidget(buy_button)


class _CustomQuotaCard(CardWidget):
    """第四列：自定义额度（¥50/万次，用户自选数量）。"""

    def __init__(self, on_buy, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(210)
        self.setMaximumWidth(260)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(8)

        name_label = SubtitleLabel("自定义额度")
        name_label.setStyleSheet("font-size:17px;")
        layout.addWidget(name_label)
        self._price_label = QLabel("¥%d /万次" % CUSTOM_UNIT_PRICE)
        self._price_label.setStyleSheet("QLabel { color:#4265F5; font-size:22px; font-weight:800; }")
        layout.addWidget(self._price_label)
        sub_label = CaptionLabel("按需充值，算力按回复条数消耗")
        sub_label.setStyleSheet("QLabel { color:#8A94A6; }")
        sub_label.setWordWrap(True)
        layout.addWidget(sub_label)
        layout.addSpacing(4)

        row = QHBoxLayout()
        row.addWidget(BodyLabel("购买"))
        self._units = QSpinBox()
        self._units.setRange(1, CUSTOM_MAX_UNITS)
        self._units.setValue(10)
        self._units.setSuffix(" 万次")
        self._units.setFixedHeight(32)
        self._units.valueChanged.connect(self._update_total)
        row.addWidget(self._units, 1)
        layout.addLayout(row)

        self._total_label = StrongBodyLabel("")
        self._total_label.setStyleSheet("QLabel { color:#4265F5; font-size:15px; }")
        layout.addWidget(self._total_label)
        self._update_total(self._units.value())

        layout.addStretch(1)
        buy_button = PrimaryPushButton("立即购买")
        buy_button.setFixedHeight(38)
        buy_button.clicked.connect(lambda: on_buy(self._order_summary()))
        layout.addWidget(buy_button)

    def _update_total(self, units):
        self._total_label.setText("合计：¥%d" % (units * CUSTOM_UNIT_PRICE))

    def _order_summary(self):
        units = self._units.value()
        return ("自定义额度 %d 万次回复" % units,
                "¥%d" % (units * CUSTOM_UNIT_PRICE),
                {"kind": "custom_quota", "units_wan": units,
                 "unit_price": CUSTOM_UNIT_PRICE})


class MembershipPlansDialog(QDialog):
    """「选择适合您的套餐」：3 个会员 + 1 个自定义额度，四列。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择适合您的套餐")
        self.resize(1080, 720)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        header = QHBoxLayout()
        back_button = PushButton("← 返回")
        back_button.clicked.connect(self.reject)
        header.addWidget(back_button)
        header.addStretch(1)
        title = SubtitleLabel("选择适合您的套餐")
        title.setStyleSheet("font-size:20px; font-weight:700;")
        header.addWidget(title)
        header.addStretch(1)
        orders_button = PushButton("我的订单")
        orders_button.clicked.connect(self._show_orders_hint)
        header.addWidget(orders_button)
        layout.addLayout(header)

        hint = CaptionLabel("根据您的业务需求选择合适的套餐，所有套餐均提供基础功能支持")
        hint.setStyleSheet("QLabel { color:#8A94A6; }")
        layout.addWidget(hint)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(14)
        for index, (key, name, price, subtitle, recommended) in enumerate(PLANS):
            card = _PlanCard(name, price, subtitle, PLAN_FEATURES[key],
                             recommended=recommended,
                             on_buy=lambda _checked=False, k=key, n=name, p=price:
                             self._buy(k, n, p))
            grid.addWidget(card, 0, index)
            grid.setColumnStretch(index, 1)
        grid.addWidget(_CustomQuotaCard(self._buy), 0, 3)
        grid.setColumnStretch(3, 1)
        scroll.setWidget(inner)
        layout.addWidget(scroll, 1)

        note = CaptionLabel(
            "以上价格仅为原版 50%%（限时优惠）；自定义额度 ¥%d/万次，多买多惠。"
            % CUSTOM_UNIT_PRICE)
        note.setStyleSheet("QLabel { color:#8A94A6; }")
        layout.addWidget(note)

    def _buy(self, plan_key, plan_name, plan_price, payload=None):
        """立即购买：未登录先登录；已登录确认后提交订单。

        服务端订单接口（POST /api/orders）就绪前提交失败仅提示，不影响浏览。
        """
        from core.quota_client import quota_client
        client = quota_client()
        if not client.logged_in():
            from ui.membership_login import MembershipLoginDialog
            MembershipLoginDialog(self.window()).exec()
            if not client.logged_in():
                return
        if payload is None:
            payload = {"kind": "plan", "plan": plan_key}
        summary = (plan_name, plan_price, payload)
        self._submit_order(*summary)

    def _submit_order(self, name, price, payload):
        try:
            import httpx
            from core.quota_client import _base_url
            client = quota_client()
            response = httpx.post(_base_url() + "/api/orders", json={
                "item": name, "price": price, **payload,
            }, headers=client.auth_headers() if hasattr(client, "auth_headers") else None,
                timeout=10)
            if response.status_code in (200, 201):
                self._show_result("订单已提交，请按提示完成支付。")
                return
        except Exception:
            pass
        self._show_result(
            "订单信息已生成：%s（%s）。支付通道开通前，请联系客服完成购买。"
            % (name, price))

    def _show_orders_hint(self):
        self._show_result("订单列表将在服务端订单接口就绪后开放。")

    def _show_result(self, text):
        from PyQt6.QtWidgets import QMessageBox
        QMessageBox.information(self, "购买", text)
