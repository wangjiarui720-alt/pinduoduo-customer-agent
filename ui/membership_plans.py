# -*- coding: utf-8 -*-
"""
套餐购买页（OneDesk「选择适合您的套餐」1:1，价格为其 50%）
==========================================================

内置导航页（不弹窗）：轻享版 / 专业版（推荐）/ 企业版 / 自定义额度
四列卡片，风格与软件 QFluentWidgets 卡片一致。

定价（原 OneDesk 标价 × 50%）：
- 轻享版 ¥198/月  → ¥99/月
- 专业版 ¥3398/年 → ¥1699/年
- 企业版 ¥6798/年 → ¥3399/年
- 自定义额度：¥50 / 1 万次回复。换算依据：折后单价介于专业版
  （¥1699/25W ≈ ¥68/万）与企业版（¥3399/75W ≈ ¥45.3/万）之间取整，
  用户可按需充值任意万次数量，总价 = 数量 × ¥50。

购买动作：未登录先跳登录（登录框是必要交互，保留）；已登录向服务端
提交订单（POST /api/orders），结果用 InfoBar 页面内浮动通知反馈。
"""
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget, QDialog, QScrollArea
from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget,
                            InfoBar, PrimaryPushButton, PushButton,
                            StrongBodyLabel, SubtitleLabel)


class _WechatPayDialog(QDialog):
    """微信扫码支付弹窗：展示 Native 下单二维码，每 2 秒轮询订单状态。

    支付成功（服务端回调激活）→ accept；关闭/超时（5 分钟）→ reject，
    订单保留 pending 供后续重试。二维码本地生成（qrcode→PIL→QImage），
    不落盘、不上传任何支付数据。
    """

    POLL_MS = 2000
    TIMEOUT_MS = 5 * 60 * 1000

    def __init__(self, parent, order_id, item_name, price, code_url):
        super().__init__(parent)
        self.setWindowTitle("微信扫码支付")
        self.setModal(True)
        self.setFixedSize(340, 440)
        self._order_id = order_id
        self._paid = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 16)
        layout.setSpacing(10)
        title = QLabel("微信扫码支付")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size:16px;font-weight:600;color:#1D2129;")
        layout.addWidget(title)
        price_text = f"{float(price):.2f}".removesuffix(".00")
        amount = QLabel(f"{str(item_name)[:20]} · ¥{price_text}")
        amount.setTextFormat(Qt.TextFormat.PlainText)
        amount.setAlignment(Qt.AlignmentFlag.AlignCenter)
        amount.setStyleSheet("font-size:14px;color:#4E5969;")
        layout.addWidget(amount)
        self._qr_label = QLabel()
        self._qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._render_qr(code_url)
        layout.addWidget(self._qr_label)
        self._status = QLabel("请使用微信扫一扫，扫码后完成支付")
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status.setStyleSheet("font-size:13px;color:#D4380D;")
        layout.addWidget(self._status)
        layout.addStretch(1)
        close = PushButton("取消支付")
        close.clicked.connect(self.reject)
        layout.addWidget(close)
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._check_status)
        self._poll.start(self.POLL_MS)
        QTimer.singleShot(self.TIMEOUT_MS, self._on_timeout)

    def _render_qr(self, code_url):
        import qrcode
        image = qrcode.make(code_url).convert("RGB")
        image = image.resize((220, 220))
        buffer = image.tobytes("raw", "RGB")
        qt_image = QImage(buffer, image.width, image.height,
                          image.width * 3, QImage.Format.Format_RGB888)
        self._qr_label.setPixmap(QPixmap.fromImage(qt_image))

    def _check_status(self):
        if self._paid or not self.isVisible():
            return
        from core.quota_client import quota_client
        order = quota_client().order_status(self._order_id)
        if order is not None and order.get("status") == "paid":
            self._paid = True
            self._poll.stop()
            self._status.setText("支付成功，权益已开通")
            self._status.setStyleSheet("font-size:13px;color:#00B42A;font-weight:600;")
            QTimer.singleShot(600, self.accept)

    def _on_timeout(self):
        if not self._paid and self.isVisible():
            self._poll.stop()
            self.reject()

# 套餐功能清单（原程序套餐页转录后按运营要求调整：删「深度驻场」；
# 轻享版除高级配置师外全部勾选；店铺数量 10 个）
PLAN_FEATURES = {
    "light": [
        (True, "全自动接待"),
        (True, "店铺 1W 算力，预计 1W 次回复"),
        (True, "店铺数量：10 个"),
        (True, "上下文记忆识别、情绪识别"),
        (True, "边回复边搭建知识库"),
        (True, "约 3 分钟完成训练"),
        (True, "AI 自动学习商品：100 个"),
        (True, "自动转接客服"),
        (True, "商品参数自动学习"),
        (True, "买家图片识别"),
        (True, "添加订单备注"),
        (True, "抽线自动登录"),
        (True, "专属客服服务群，AI 配置无忧"),
        (True, "专员 1V1 深度配置"),
        (False, "高级配置师"),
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

_CHECK_STYLE = "QLabel { color:#13835A; font-size:13px; font-weight:700; }"
_CROSS_STYLE = "QLabel { color:#A7B4C3; font-size:13px; }"
_FEATURE_OK = "QLabel { color:#142235; font-size:12px; }"
_FEATURE_NO = "QLabel { color:#A7B4C3; font-size:12px; }"


class _PlanCard(CardWidget):
    """单列套餐卡：名称/价格/描述/功能清单/立即购买。"""

    def __init__(self, name, price, subtitle, features, recommended=False,
                 on_buy=None, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(210)
        self.setMaximumWidth(280)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(8)

        top = QHBoxLayout()
        name_label = SubtitleLabel(name)
        name_label.setStyleSheet("font-size:16px;")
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
        price_label.setStyleSheet("QLabel { color:#4265F5; font-size:22px; font-weight:700; }")
        layout.addWidget(price_label)

        sub_label = CaptionLabel(subtitle)
        sub_label.setStyleSheet("QLabel { color:#66758A; }")
        sub_label.setWordWrap(True)
        layout.addWidget(sub_label)

        layout.addSpacing(4)
        for ok, text in features:
            row = QHBoxLayout()
            row.setSpacing(6)
            mark = QLabel("✓" if ok else "✕")
            mark.setStyleSheet(_CHECK_STYLE if ok else _CROSS_STYLE)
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
        from qfluentwidgets import SpinBox
        self.setMinimumWidth(210)
        self.setMaximumWidth(280)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(8)

        name_label = SubtitleLabel("自定义额度")
        name_label.setStyleSheet("font-size:16px;")
        layout.addWidget(name_label)
        self._price_label = QLabel("¥%d /万次" % CUSTOM_UNIT_PRICE)
        self._price_label.setStyleSheet("QLabel { color:#4265F5; font-size:22px; font-weight:700; }")
        layout.addWidget(self._price_label)
        sub_label = CaptionLabel("按需充值，算力按回复条数消耗")
        sub_label.setStyleSheet("QLabel { color:#66758A; }")
        sub_label.setWordWrap(True)
        layout.addWidget(sub_label)
        layout.addSpacing(4)

        row = QHBoxLayout()
        row.addWidget(BodyLabel("购买"))
        self._units = SpinBox()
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


class MembershipPlansView(QWidget):
    """「选择适合您的套餐」内置页：3 个会员 + 1 个自定义额度，四列。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("membershipPlansView")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = SubtitleLabel("选择适合您的套餐")
        title.setStyleSheet("font-size:18px; font-weight:600;")
        header.addWidget(title)
        header.addStretch(1)
        orders_button = PushButton("我的订单")
        orders_button.clicked.connect(self._open_orders)
        header.addWidget(orders_button)
        layout.addLayout(header)

        hint = CaptionLabel("根据您的业务需求选择合适的套餐，所有套餐均提供基础功能支持")
        hint.setStyleSheet("QLabel { color:#66758A; }")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        grid_host = QFrame()
        grid = QGridLayout(grid_host)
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
        plans_scroll = QScrollArea()
        plans_scroll.setObjectName('membership-plans-scroll')
        plans_scroll.setWidgetResizable(True)
        plans_scroll.setFrameShape(QFrame.Shape.NoFrame)
        plans_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        plans_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        plans_scroll.setMinimumWidth(0)
        plans_scroll.setWidget(grid_host)
        layout.addWidget(plans_scroll)
        layout.addStretch(1)

        note = CaptionLabel(
            "以上价格仅为原版 50%%（限时优惠）；自定义额度 ¥%d/万次，多买多惠。"
            % CUSTOM_UNIT_PRICE)
        note.setStyleSheet("QLabel { color:#66758A; }")
        note.setWordWrap(True)
        layout.addWidget(note)

    def _open_orders(self):
        window = self.window()
        view = getattr(window, "membership_orders_view", None)
        if view is not None:
            window.switchTo(view)

    def _buy(self, plan_key, plan_name, plan_price, payload=None):
        """立即购买：未登录先跳登录；已登录确认后提交订单。"""
        from core.quota_client import quota_client
        client = quota_client()
        if not client.logged_in():
            from ui.membership_login import MembershipLoginDialog
            MembershipLoginDialog(self.window()).exec()
            if not client.logged_in():
                return
        if payload is None:
            payload = {"kind": "plan", "plan": plan_key}
        self._submit_order(plan_name, plan_price, payload)

    def _submit_order(self, name, price, payload):
        """提交订单（QuotaClient 统一凭证）；微信支付通道就绪时弹二维码
        等待扫码，支付成功服务端即时计费生效并由 refresh_quota 联动刷新
        余额卡与徽章；通道未配置/下单失败保持"联系客服"兜底。"""
        from core.quota_client import quota_client
        order = quota_client().create_order(name, price, payload)
        if order is None:
            self._notify("订单信息已生成：%s（%s）。支付通道暂不可用，请联系客服完成购买。"
                         % (name, price), success=False)
            return
        code_url = str(order.get("code_url") or "")
        if not code_url:
            self._notify("订单已提交：%s（%s）。支付通道开通前，请联系客服完成购买。"
                         % (name, price), success=False)
            return
        paid = _WechatPayDialog(self.window(), order.get("id"), name, price,
                                code_url).exec()
        if paid:
            self._notify("%s 支付成功，权益已开通并刷新。感谢购买！" % name, success=True)
        else:
            self._notify("订单尚未支付：%s（%s）。可稍后重新购买或在订单页继续支付。"
                         % (name, price), success=False)

    def _notify(self, text, success=True):
        """页面内浮动通知（软件 UI 同款 InfoBar，不用弹窗）。"""
        from qfluentwidgets import InfoBarPosition
        factory = InfoBar.success if success else InfoBar.warning
        factory(title="购买", content=text, orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP,
                duration=5000, parent=self.window())
