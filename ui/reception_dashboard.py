"""数据概览仪表盘，对齐 OneDesk AI 的 DashboardControl 布局。

OneDesk DashboardControl（views__controls__dashboardcontrol.baml.json）结构：
- 欢迎横幅：Border CornerRadius=10 高度约 100，WelcomeTitle + WelcomeSubtitle
- 筛选行：店铺 / 客服 / 月份
- 算力指标卡：PowerMetrics（每卡 CornerRadius=8，图标 + 标题 + 数值）
- 图表（LiveChartsCore CartesianChart）+ 消息排名（MessageRankList）
- 汇总指标卡：SummaryMetrics（每卡 CornerRadius=8，图标 + 数值）

本页落地欢迎横幅、算力指标卡（QuotaClient 服务端快照）与店铺汇总指标；
图表与消息排名依赖时间序列/消息聚合数据源，暂以占位保留。
"""
from PyQt6.QtCore import Qt, QTimer, QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QGridLayout, QWidget, QSizePolicy)
from qfluentwidgets import BodyLabel, CaptionLabel, PrimaryPushButton


class _MetricCard(QFrame):
    """单张指标卡：标题 + 大数字 + 可选副标题，圆角浅底，对应 OneDesk 指标卡。"""

    def __init__(self, title, object_name, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setMinimumHeight(96)
        self.setStyleSheet(
            "QFrame#%s { background:#FFFFFF; border:1px solid #E4ECFF; border-radius:8px; }" % object_name
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(4)
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-size:13px;color:#7F8C8D;border:none;")
        self.value_label = QLabel("—")
        self.value_label.setStyleSheet("font-size:26px;font-weight:700;color:#1F2D3D;border:none;")
        self.value_label.setAccessibleName(title)
        self.sub_label = QLabel("")
        self.sub_label.setStyleSheet("font-size:12px;color:#9AA5B1;border:none;")
        self.sub_label.hide()
        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.sub_label)
        layout.addStretch(1)

    def set_value(self, value):
        self.value_label.setText(str(value))

    def set_subtitle(self, text):
        self.sub_label.setText(text)
        self.sub_label.setVisible(bool(text))


class ReceptionDashboard(QFrame):
    """数据概览首页：欢迎横幅 + 店铺汇总指标。"""

    enter_reception = pyqtSignal()

    def __init__(self, native_reception_view, parent=None):
        super().__init__(parent)
        self.setObjectName("receptionDashboard")
        self._reception = native_reception_view
        self.setStyleSheet("""
            QFrame#receptionDashboard {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:1,
                    stop:0 #EFF7FF,stop:0.55 #F7FAFF,stop:1 #EEF2FF);
            }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        # 欢迎横幅（OneDesk：CornerRadius=10，WelcomeTitle + WelcomeSubtitle）
        banner = QFrame()
        banner.setObjectName("dashboardWelcomeBanner")
        banner.setMinimumHeight(100)
        banner.setStyleSheet("""
            QFrame#dashboardWelcomeBanner {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,
                    stop:0 #4E6EF2,stop:1 #3F78E8);
                border-radius:10px;
            }
        """)
        banner_layout = QVBoxLayout(banner)
        banner_layout.setContentsMargins(24, 18, 24, 18)
        banner_layout.setSpacing(4)
        title = QLabel("欢迎使用观潮")
        title.setStyleSheet("font-size:20px;font-weight:700;color:#FFFFFF;border:none;")
        subtitle = QLabel("多店接待与 AI 回复工作台，店铺状态一目了然")
        subtitle.setStyleSheet("font-size:13px;color:rgba(255,255,255,0.85);border:none;")
        banner_layout.addWidget(title)
        banner_layout.addWidget(subtitle)
        root.addWidget(banner)

        # 汇总指标卡（OneDesk SummaryMetrics）
        cards = QGridLayout()
        cards.setSpacing(12)
        self.shop_total = _MetricCard("店铺总数", "metricShopTotal")
        self.shop_verified = _MetricCard("已核验店铺", "metricShopVerified")
        self.platform_total = _MetricCard("接入平台", "metricPlatformTotal")
        cards.addWidget(self.shop_total, 0, 0)
        cards.addWidget(self.shop_verified, 0, 1)
        cards.addWidget(self.platform_total, 0, 2)
        for i in range(3):
            cards.setColumnStretch(i, 1)
        root.addLayout(cards)

        # 算力指标卡（OneDesk PowerMetrics，数据来自 QuotaClient 服务端快照）
        section_title = QLabel("算力概览")
        section_title.setStyleSheet("font-size:15px;font-weight:600;color:#1F2D3D;border:none;")
        root.addWidget(section_title)
        power_cards = QGridLayout()
        power_cards.setSpacing(12)
        self.power_remaining = _MetricCard("剩余算力", "metricPowerRemaining")
        self.power_used = _MetricCard("今日用量", "metricPowerUsed")
        self.power_plan = _MetricCard("套餐", "metricPowerPlan")
        power_cards.addWidget(self.power_remaining, 0, 0)
        power_cards.addWidget(self.power_used, 0, 1)
        power_cards.addWidget(self.power_plan, 0, 2)
        for i in range(3):
            power_cards.setColumnStretch(i, 1)
        root.addLayout(power_cards)

        # 进入客户接待的入口（数据概览与接待同属首页，保留一键跳转）
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.enter_button = PrimaryPushButton("进入客户接待")
        self.enter_button.clicked.connect(self.enter_reception)
        actions.addWidget(self.enter_button)
        actions.addStretch(1)
        root.addLayout(actions)

        self.refresh_note = CaptionLabel("")
        self.refresh_note.setWordWrap(True)
        self.refresh_note.setStyleSheet("color:#7F8C8D;")
        root.addWidget(self.refresh_note)
        root.addStretch(1)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(10000)
        self._refresh_timer.timeout.connect(self.refresh)
        self._refresh_timer.start()
        try:
            from core.quota_client import quota_client
            self._quota = quota_client()
            self._quota.add_listener(lambda _snapshot: self._refresh_power())
        except Exception:  # noqa: BLE001 - 算力数据源可选，缺失不影响店铺汇总
            self._quota = None
        self.refresh()

    def refresh(self):
        """刷新店铺汇总与算力卡；读失败时保持上次数值并提示。"""
        self._refresh_shops()
        self._refresh_power()

    def _refresh_shops(self):
        try:
            sessions = self._reception.registry.list_sessions()
            self.shop_total.set_value(len(sessions))
            self.shop_verified.set_value(sum(1 for s in sessions if s.get("identity_verified")))
            # 接入平台 = 已添加店铺实际出现的平台种类，不是平台目录总数。
            self.platform_total.set_value(len({s.get("platform") for s in sessions}))
            self.refresh_note.setText("")
        except Exception:  # noqa: BLE001 - 页面需在数据源异常时仍可展示
            self.refresh_note.setText("店铺汇总读取失败，稍后自动重试。")

    def _refresh_power(self):
        """从 QuotaClient 服务端快照刷新算力卡；未登录/不可读时回退占位。"""
        if self._quota is None:
            return
        try:
            client = self._quota
            snapshot = client.snapshot() or {}
            if snapshot:
                try:
                    remaining = int(snapshot.get("daily_limit", 0)) - int(snapshot.get("used_today", 0))
                except (TypeError, ValueError):
                    remaining = "—"
                self.power_remaining.set_value(remaining)
                self.power_remaining.set_subtitle("服务端计费 · 今日上限 %s" % snapshot.get("daily_limit", "—"))
                self.power_used.set_value("%s / %s" % (
                    snapshot.get("used_today", "—"), snapshot.get("daily_limit", "—")))
                self.power_used.set_subtitle("今日已用 / 上限")
                self.power_plan.set_value(snapshot.get("plan", "—"))
                self.power_plan.set_subtitle("店铺上限 %s" % snapshot.get("shop_limit", "—"))
            else:
                state = "本地模式" if not client.logged_in() else "服务端暂不可读"
                self.power_remaining.set_value("—")
                self.power_remaining.set_subtitle(state)
                self.power_used.set_value("—")
                self.power_used.set_subtitle("")
                self.power_plan.set_value("—")
                self.power_plan.set_subtitle("")
        except Exception:  # noqa: BLE001 - 算力快照异常回退占位
            self.power_remaining.set_value("—")
            self.power_remaining.set_subtitle("算力暂不可读")
            self.power_used.set_value("—")
            self.power_used.set_subtitle("")
            self.power_plan.set_value("—")
            self.power_plan.set_subtitle("")
