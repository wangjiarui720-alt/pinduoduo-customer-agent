# 账号卡片组件模块
from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QRectF, QLineF, QSize
from PyQt6.QtWidgets import QLabel, QWidget, QFrame, QHBoxLayout, QVBoxLayout, QSizePolicy
from PyQt6.QtGui import QFont, QPixmap, QPainter, QColor, QPen, QIcon, QPainterPath, QLinearGradient
from qfluentwidgets import CardWidget, StrongBodyLabel, CaptionLabel, BodyLabel, PushButton, PrimaryPushButton, InfoBadge, FluentIcon as FIF, ComboBox
from .threads import LogoLoaderThread
from ui.platform_brand import pinduoduo_logo
from ui.theme import preferred_font, get_ui_asset


class _ConnectionStatusIcon(QFrame):
    """实体状态图标：用形状表达在线/离线，文字通过 tooltip 保留。"""

    _STATES = {
        "ONLINE": ("在线", "#1A9B76"),
        "OFFLINE": ("离线", "#8EA4B9"),
        "AUTH_EXPIRED": ("需重新登录", "#D58A27"),
        "DEGRADED": ("平台同步受限", "#D58A27"),
        "RECOVERING": ("正在恢复", "#A16A19"),
        "CRITICAL": ("异常", "#D14A5A"),
    }

    def __init__(self, state: str, parent=None):
        super().__init__(parent)
        self.setFixedSize(28, 28)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.set_state(state)

    def set_state(self, state: str):
        self.state = str(state or "OFFLINE").upper()
        label, _ = self._STATES.get(self.state, ("未知状态", "#8EA4B9"))
        self.setToolTip(f"平台连接状态：{label}")
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        label, color = self._STATES.get(self.state, ("未知状态", "#8EA4B9"))
        tint = QColor(color)
        tint.setAlpha(34)
        bounds = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawEllipse(bounds)
        inner = bounds.adjusted(4, 4, -4, -4)
        gradient = QLinearGradient(inner.topLeft(), inner.bottomRight())
        gradient.setColorAt(0.0, QColor(color).lighter(125))
        gradient.setColorAt(1.0, QColor(color).darker(112))
        painter.setBrush(gradient)
        painter.drawEllipse(inner)

        white = QColor(255, 255, 255, 248)
        painter.setBrush(white)
        if self.state == "ONLINE":
            check = QPainterPath()
            check.moveTo(8, 14)
            check.lineTo(11, 17)
            check.lineTo(19, 9)
            check.lineTo(20.5, 11)
            check.lineTo(11, 20)
            check.lineTo(6.5, 15.5)
            check.closeSubpath()
            painter.drawPath(check)
        elif self.state == "OFFLINE":
            painter.drawRoundedRect(QRectF(8, 12, 12, 4), 2, 2)
        elif self.state == "AUTH_EXPIRED":
            triangle = QPainterPath()
            triangle.moveTo(14, 6)
            triangle.lineTo(21, 20)
            triangle.lineTo(7, 20)
            triangle.closeSubpath()
            painter.drawPath(triangle)
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(14, 11, 14, 15)
            painter.drawPoint(14, 17)
        else:
            painter.drawRoundedRect(QRectF(8, 8, 12, 12), 3, 3)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QRectF(11, 11, 2.5, 2.5))
            painter.drawEllipse(QRectF(14.75, 11, 2.5, 2.5))
            painter.drawEllipse(QRectF(11, 15, 2.5, 2.5))
            painter.drawEllipse(QRectF(14.75, 15, 2.5, 2.5))
        painter.end()


class _ElidedLabel(QLabel):
    """Keep account identifiers readable without expanding a store card."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._refresh_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_text()

    def _refresh_text(self):
        self.setText(self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, max(0, self.width())
        ))


class AutoReplyCard(CardWidget):
    """自动回复卡片组件"""

    # 定义信号 - PyQt6 正确方式：类级别定义
    online_clicked = pyqtSignal(dict)
    offline_clicked = pyqtSignal(dict)
    auto_reply_clicked = pyqtSignal(dict)
    transfer_target_changed = pyqtSignal(dict, object, str)

    def __init__(self, account_data: dict, parent=None):
        super().__init__(parent)

        self.account_data = account_data
        self.shop_id = account_data.get("shop_id", "")
        self.shop_name = account_data.get("shop_name", "")
        self.shop_logo = account_data.get("shop_logo")
        self.account_name = account_data.get("username", "")
        self.platform = account_data.get("channel_name", "")
        self.status = self.getStatusText(account_data.get("status", 0))
        self.auto_reply_status = False  # 自动回复状态
        # Local worker state and platform business-stream health are separate.
        # A worker can still be alive while Titan authentication is unavailable.
        self.platform_health_state = None
        self.setupUI()
        self.connectSignals()
        self.loadLogo()

    @staticmethod
    def getStatusText(status_code: int) -> str:
        """将状态码转换为文本"""
        status_map = {
            0: "离线",
            1: "在线",
            3: "离线",
            None: "未验证"
        }
        return status_map.get(status_code, "未知")

    def setupUI(self):
        """设置卡片UI"""
        self.setFixedHeight(140)
        self.setFixedWidth(220)
        self.setObjectName("account-card")
        self.setToolTip(f"店铺：{self.shop_name}\n店铺ID：{self.shop_id}\n账号：{self.account_name}")
        self.setStyleSheet("""
            CardWidget#account-card { background: transparent; border: none; border-radius: 15px; }
            CardWidget#account-card QLabel { color: #536A83; }
            CardWidget#account-card PushButton { min-height: 28px; border-radius: 8px; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(4)

        header = QHBoxLayout()
        header.setSpacing(6)
        header.addWidget(self.createLogoWidget())
        header.addWidget(self.createInfoWidget(), 1)
        self._connection_layout = QHBoxLayout()
        self._connection_layout.setContentsMargins(0, 0, 0, 0)
        self.status_badge = self.createStatusBadge()
        self._connection_layout.addWidget(self.status_badge)
        header.addLayout(self._connection_layout)
        layout.addLayout(header)

        self.account_summary_label = _ElidedLabel(f"账号  {self.account_name or '未提供'}")
        self.account_summary_label.setFont(preferred_font(9))
        self.account_summary_label.setFixedHeight(18)
        self.account_summary_label.setStyleSheet("color: #6A829C; background: transparent; border: none; font-size: 11px;")
        # The account identifier remains available in the card tooltip.  Do
        # keep the compact rail focused on store identity and actions.
        self.account_summary_label.hide()
        self.action_widget = self.createActionWidget()
        layout.addWidget(self.action_widget)
        # 店铺指标行：今日消息 / 待回复 / AI回复率
        self.shop_stats_label = QLabel("今日 0 · 待回 0 · AI率 —")
        self.shop_stats_label.setFont(preferred_font(8))
        self.shop_stats_label.setFixedHeight(16)
        self.shop_stats_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shop_stats_label.setStyleSheet("color: #7A96B4; background: transparent; border: none; font-size: 10px;")
        layout.addWidget(self.shop_stats_label)
        layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

    def paintEvent(self, event):
        """Static clear glass; the blue gradient belongs to the page behind it."""
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75)
            painter.setBrush(QColor(255, 255, 255, 118))
            painter.setPen(QPen(QColor(255, 255, 255, 218), 1.0))
            painter.drawRoundedRect(rect, 15, 15)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(134, 175, 214, 78), 0.8))
            painter.drawRoundedRect(rect.adjusted(0.8, 0.8, -0.8, -0.8), 14, 14)
            painter.setPen(QPen(QColor(255, 255, 255, 244), 1.3))
            painter.drawLine(QLineF(17, 1.5, self.width() - 17, 1.5))
        finally:
            painter.end()

    def createLogoWidget(self):
        """创建Logo显示区域"""
        self.logo_label = QLabel()
        self.logo_label.setFixedSize(30, 30)
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_label.setScaledContents(True)
        self.logo_label.setStyleSheet("border-radius: 10px; border: 1px solid rgba(178,205,230,0.70); background: rgba(255,255,255,0.44); color: #527BA4; font-size: 10px;")
        self._setDefaultPlatformLogo()
        return self.logo_label

    def _setDefaultPlatformLogo(self):
        """Use the local platform artwork when an account has no remote logo."""
        from pathlib import Path

        asset = Path(__file__).resolve().parents[2] / "icon" / "PddWorkbench.ico"
        if asset.exists():
            pixmap = QIcon(str(asset)).pixmap(28, 28)
            if not pixmap.isNull():
                self.logo_label.setPixmap(pixmap)
                self.logo_label.setToolTip("拼多多店铺")
                return
        self.logo_label.setText("拼")

    def createInfoWidget(self):
        """创建信息显示区域"""
        info_widget = QWidget()
        info_layout = QVBoxLayout(info_widget)
        info_widget.setMinimumWidth(0)
        info_widget.setFixedHeight(34)
        info_layout.setSpacing(1)
        info_layout.setContentsMargins(0, 0, 0, 0)

        self.shop_name_label = _ElidedLabel(self.shop_name or "未命名店铺")
        self.shop_name_label.setFont(preferred_font(10, QFont.Weight.DemiBold))
        self.shop_name_label.setStyleSheet("color: #173B61; background: transparent; border: none; font-size: 13px; font-weight: 600;")
        self.shop_name_label.setToolTip(f"{self.shop_name}\n店铺ID：{self.shop_id}")
        # The platform name is represented by the real local Pinduoduo mark;
        # keep the full Chinese name in the tooltip instead of rendering the
        # English channel slug (for example, ``pinduoduo``) on every card.
        platform_label = pinduoduo_logo(info_widget)
        platform_label.setFixedSize(18, 18)
        platform_label.setScaledContents(True)
        platform_label.setStyleSheet(
            "QLabel#pinduoduo-logo { background: rgba(255,255,255,0.48); "
            "border: 1px solid rgba(224, 155, 164, 0.46); border-radius: 5px; padding: 1px; }"
        )
        info_layout.addWidget(self.shop_name_label)
        info_layout.addWidget(platform_label)

        return info_widget

    def createInfoRow(self, label_text: str, value_text: str):
        """创建信息行"""
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)

        label = CaptionLabel(label_text)
        label.setFixedWidth(52)
        label.setStyleSheet("color: #8A9AB3; font-weight: 500; font-size: 11px;")

        value = BodyLabel(value_text)
        value.setStyleSheet("color: #29456F; font-size: 12px;")
        value.setToolTip(value_text)

        row_layout.addWidget(label)
        row_layout.addWidget(value)
        row_layout.addStretch()

        return row_widget

    def createActionWidget(self):
        """创建操作区域"""
        action_widget = QWidget()
        action_widget.setMinimumWidth(0)
        action_layout = QVBoxLayout(action_widget)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(5)
        action_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.auto_reply_label = CaptionLabel("自动回复未启动")
        self.auto_reply_label.setFixedHeight(19)
        self.auto_reply_label.setStyleSheet("color: #75889D; background: transparent; border: none; font-size: 11px;")
        self.auto_reply_label.setToolTip("本地自动回复运行状态；平台同步状态请查看系统状态区。")

        buttons_widget = QWidget()
        buttons_layout = QHBoxLayout(buttons_widget)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        # The card has a deliberately compact 220px rail; keep the three
        # actions inside its inner width instead of letting labels/icons clip.
        buttons_layout.setSpacing(4)

        self.online_btn = PushButton("上线")
        self.online_btn.setObjectName("online-action")
        self.online_btn.setFixedSize(46, 30)

        self.offline_btn = PushButton("离线")
        self.offline_btn.setObjectName("offline-action")
        self.offline_btn.setFixedSize(46, 30)
        secondary_style = """
            PushButton { color: #446788; background: rgba(255,255,255,0.38);
                border: 1px solid rgba(159,190,218,0.54); border-radius: 8px; padding: 0 5px; font-size: 11px; }
            PushButton:hover { color: #176CCE; border-color: #8AB8E5; background: rgba(255,255,255,0.66); }
            PushButton:disabled { color: #98ADC1; border-color: rgba(172,192,210,0.36); }
        """
        self.online_btn.setStyleSheet(secondary_style)
        self.offline_btn.setStyleSheet(secondary_style)

        self.auto_reply_btn = PrimaryPushButton("开始回复")
        self.auto_reply_btn.setObjectName("auto-reply-action")
        # The card is deliberately compact; keeping the action text-only
        # prevents the robot glyph and label from colliding at narrow widths.
        self.auto_reply_btn.setIcon(QIcon(str(get_ui_asset("toolbar_play.svg"))))
        self.auto_reply_btn.setIconSize(QSize(14, 14))
        self.auto_reply_btn.setFixedHeight(30)
        self.auto_reply_btn.setMinimumWidth(92)
        # Keep the primary action visually anchored to Vutide's blue rail.
        self.auto_reply_btn.setStyleSheet("""
            PrimaryPushButton#auto-reply-action { color: white; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2675D8, stop:1 #216BD6);
                border: 1px solid #1677E8; border-radius: 8px; padding: 0 8px 0 26px;
                font-weight: 600; }
            PrimaryPushButton#auto-reply-action:hover { background: #2B8BF0; border-color: #2B8BF0; }
            PrimaryPushButton#auto-reply-action:pressed { background: #0F63C8; border-color: #0F63C8; }
            PrimaryPushButton#auto-reply-action:disabled { color: #AFC8E4; background: #DDEAF8; border-color: #DDEAF8; }
        """)
        self._apply_auto_reply_button_style(False)

        buttons_layout.addWidget(self.auto_reply_btn, 1)
        buttons_layout.addWidget(self.online_btn)
        buttons_layout.addWidget(self.offline_btn)

        transfer_widget = QWidget()
        transfer_layout = QHBoxLayout(transfer_widget)
        transfer_layout.setContentsMargins(0, 0, 0, 0)
        transfer_layout.setSpacing(6)

        transfer_label = CaptionLabel("转人工")
        transfer_label.setStyleSheet("color: #758BA2; background: transparent; border: none; font-size: 11px;")
        transfer_label.setFixedWidth(40)

        self.transfer_combo = ComboBox()
        self.transfer_combo.setFixedHeight(28)
        self.transfer_combo.setMinimumWidth(0)
        self.transfer_combo.setStyleSheet("""
            ComboBox { color: #446788; background: rgba(255,255,255,0.28);
                border: 1px solid rgba(159,190,218,0.44); border-radius: 8px; padding: 0 9px;
                font-size: 11px; }
            ComboBox:hover { border-color: #8AB8E5; background: rgba(255,255,255,0.50); }
        """)

        transfer_layout.addWidget(transfer_label)
        transfer_layout.addWidget(self.transfer_combo, 1)
        self.transfer_widget = transfer_widget
        # Transfer targets are still populated and preserved in the data
        # layer, but the selector is intentionally out of the compact shop
        # rail.  Operators can use the workspace/manual-review flow when a
        # handoff is required.
        self.transfer_widget.hide()

        action_layout.addWidget(self.auto_reply_label)
        action_layout.addWidget(buttons_widget)
        action_layout.addWidget(transfer_widget)

        return action_widget

    def createStatusBadge(self):
        """创建实体连接状态图标；文字状态通过 tooltip 提供。"""
        state = self.platform_health_state or {
            "在线": "ONLINE",
            "离线": "OFFLINE",
            "未验证": "AUTH_EXPIRED",
        }.get(self.status, "CRITICAL")
        return _ConnectionStatusIcon(state, self)

    def connectSignals(self):
        """连接信号"""
        self.online_btn.clicked.connect(lambda: self.online_clicked.emit(self.account_data))
        self.offline_btn.clicked.connect(lambda: self.offline_clicked.emit(self.account_data))
        self.auto_reply_btn.clicked.connect(lambda: self.auto_reply_clicked.emit(self.account_data))
        self.transfer_combo.currentIndexChanged.connect(self._onTransferTargetChanged)

    def setButtonsEnabled(self, enabled: bool):
        """设置按钮是否可用"""
        self.online_btn.setEnabled(enabled)
        self.offline_btn.setEnabled(enabled)

    def setButtonLoading(self, button_type: str, loading: bool):
        """设置按钮加载状态"""
        if button_type == "online":
            if loading:
                self.online_btn.setText("设置中...")
                self.online_btn.setEnabled(False)
            else:
                self.online_btn.setText("上线")
                self.online_btn.setEnabled(True)
        elif button_type == "offline":
            if loading:
                self.offline_btn.setText("设置中...")
                self.offline_btn.setEnabled(False)
            else:
                self.offline_btn.setText("离线")
                self.offline_btn.setEnabled(True)

    def _apply_auto_reply_button_style(self, is_running: bool):
        """Use a blue play action when idle and a red stop action when running."""
        if is_running:
            self.auto_reply_btn.setIcon(QIcon(str(get_ui_asset("reply_stop.svg"))))
            self.auto_reply_btn.setStyleSheet("""
                PrimaryPushButton#auto-reply-action { color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #E35C70, stop:1 #C9344B);
                    border: 1px solid #C9344B; border-radius: 8px; padding: 0 8px 0 26px; font-weight: 650; }
                PrimaryPushButton#auto-reply-action:hover { background: #EA6A7D; border-color: #C9344B; }
                PrimaryPushButton#auto-reply-action:pressed { background: #B92D43; border-color: #B92D43; }
                PrimaryPushButton#auto-reply-action:disabled { color: #F2C8CF; background: #F3DDE1; border-color: #F3DDE1; }
            """)
        else:
            self.auto_reply_btn.setIcon(QIcon(str(get_ui_asset("toolbar_play.svg"))))
            self.auto_reply_btn.setStyleSheet("""
                PrimaryPushButton#auto-reply-action { color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2675D8, stop:1 #216BD6);
                    border: 1px solid #1677E8; border-radius: 8px; padding: 0 8px 0 26px; font-weight: 650; }
                PrimaryPushButton#auto-reply-action:hover { background: #2B8BF0; border-color: #2B8BF0; }
                PrimaryPushButton#auto-reply-action:pressed { background: #0F63C8; border-color: #0F63C8; }
                PrimaryPushButton#auto-reply-action:disabled { color: #AFC8E4; background: #DDEAF8; border-color: #DDEAF8; }
            """)
        self.auto_reply_btn.setIconSize(QSize(14, 14))

    def _render_auto_reply_label(self):
        """Render local worker state without hiding platform auth failures."""
        health = str(self.platform_health_state or "").upper()
        if self.auto_reply_status and health == "AUTH_EXPIRED":
            self.auto_reply_btn.setText("停止回复")
            self._apply_auto_reply_button_style(True)
            self.auto_reply_label.setText("自动回复受限 · 需重新登录")
            self.auto_reply_label.setStyleSheet("color: #A16A19; background: transparent; border: none; font-size: 11px;")
            self.auto_reply_label.setToolTip("本地自动回复线程仍在运行；Titan 平台认证未通过，暂不能确认消息收发。")
            return
        if self.auto_reply_status and health in {"CRITICAL", "DEGRADED", "RECOVERING", "OFFLINE"}:
            self.auto_reply_btn.setText("停止回复")
            self._apply_auto_reply_button_style(True)
            self.auto_reply_label.setText("自动回复受限 · 平台未确认")
            self.auto_reply_label.setStyleSheet("color: #A16A19; background: transparent; border: none; font-size: 11px;")
            self.auto_reply_label.setToolTip("本地自动回复线程仍在运行；平台连接或业务流未确认，暂不能确认消息收发。")
            return
        if self.auto_reply_status:
            self.auto_reply_btn.setText("停止回复")
            self._apply_auto_reply_button_style(True)
            self.auto_reply_label.setText("自动回复运行中")
            self.auto_reply_label.setStyleSheet("color: #197A67; background: transparent; border: none; font-size: 11px;")
            self.auto_reply_label.setToolTip("本地自动回复线程正在运行；平台连接状态见右侧徽章。")
        else:
            self.auto_reply_btn.setText("开始回复")
            self._apply_auto_reply_button_style(False)
            self.auto_reply_label.setText("自动回复未启动")
            self.auto_reply_label.setStyleSheet("color: #75889D; background: transparent; border: none; font-size: 11px;")
            self.auto_reply_label.setToolTip("本地自动回复线程未启动；平台同步状态见右侧徽章。")

    def setAutoReplyStatus(self, is_running: bool, health_state: str = None):
        """设置本地自动回复状态，同时保留平台健康提示。"""
        self.auto_reply_status = bool(is_running)
        if health_state is not None:
            self.setPlatformHealth(health_state, render_label=False)
        self._render_auto_reply_label()

    def setPlatformHealth(self, health_state: str, *, render_label: bool = True):
        """Apply platform/Titan health without stopping the local worker."""
        state = str(health_state or "").upper()
        if state not in {"ONLINE", "OFFLINE", "AUTH_EXPIRED", "DEGRADED", "RECOVERING", "CRITICAL"}:
            state = "CRITICAL"
        self.platform_health_state = state
        old_badge = self._connection_layout.takeAt(0).widget()
        if old_badge:
            old_badge.deleteLater()
        new_badge = self.createStatusBadge()
        self.status_badge = new_badge
        self._connection_layout.addWidget(new_badge)
        if render_label:
            self._render_auto_reply_label()

    def updateStatus(self, new_status: int):
        """更新账号状态"""
        self.account_data["status"] = new_status
        self.status = self.getStatusText(new_status)
        # An explicit local offline transition must override a previously
        # cached Titan/online badge.  When the account comes back online, let
        # the next health poll decide whether Titan has authenticated again.
        if new_status in {0, 3}:
            self.platform_health_state = "OFFLINE"
        elif new_status == 1 and self.platform_health_state == "OFFLINE":
            self.platform_health_state = None

        old_badge = self._connection_layout.takeAt(0).widget()
        if old_badge:
            old_badge.deleteLater()

        new_badge = self.createStatusBadge()
        self.status_badge = new_badge
        self._connection_layout.addWidget(new_badge)

    def setTransferOptions(self, options: list, selected_cs_uid=None):
        """设置转人工账号选项。"""
        self.transfer_combo.blockSignals(True)
        self.transfer_combo.clear()

        self.transfer_combo.addItem("自动选择", userData={"cs_uid": None, "username": ""})

        selected_index = 0
        for index, item in enumerate(options, start=1):
            username = item.get("username", "")
            status_text = item.get("status_text", "")
            label = username if not status_text else f"{username}（{status_text}）"
            self.transfer_combo.addItem(
                label,
                userData={
                    "cs_uid": item.get("cs_uid"),
                    "username": username,
                },
            )
            if selected_cs_uid and str(item.get("cs_uid")) == str(selected_cs_uid):
                selected_index = index

        self.transfer_combo.setCurrentIndex(selected_index)
        self.transfer_combo.blockSignals(False)

    def _onTransferTargetChanged(self, index: int):
        """转人工目标变更回调。"""
        data = self.transfer_combo.itemData(index)
        if not isinstance(data, dict):
            data = {"cs_uid": None, "username": ""}
        self.transfer_target_changed.emit(
            self.account_data,
            data.get("cs_uid"),
            data.get("username", ""),
        )

    def loadLogo(self):
        """异步加载Logo"""
        if self.shop_logo:
            def _start():
                self.logo_loader_thread = LogoLoaderThread(self.shop_logo)
                self.logo_loader_thread.logo_loaded.connect(self.setLogo)
                self.logo_loader_thread.start()
            QTimer.singleShot(200, _start)
        else:
            self._setDefaultPlatformLogo()

    def setLogo(self, pixmap: QPixmap):
        """设置Logo"""
        if not pixmap.isNull():
            self.logo_label.setPixmap(pixmap)
        else:
            self.logo_label.setText("加载失败")


__all__ = ['AutoReplyCard']
