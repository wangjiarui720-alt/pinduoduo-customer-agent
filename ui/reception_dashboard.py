"""数据概览仪表盘，对齐 OneDesk AI 的 DashboardControl 布局（欢迎横幅 + 汇总指标卡）。

OneDesk DashboardControl（views__controls__dashboardcontrol.baml.json）结构：
- 欢迎横幅：Border CornerRadius=10 高度约 100，WelcomeTitle + WelcomeSubtitle
- 筛选行：店铺 / 客服 / 月份（本页先以店铺数接入，不做筛选）
- 汇总指标卡：SummaryMetrics（每卡 CornerRadius=8，图标 + 数值）
图表（LiveChartsCore CartesianChart）与算力卡（PowerMetrics）依赖专门数据源，
后续按需接入；本页先落地首页最直观的欢迎横幅与店铺汇总指标。
"""
from PyQt6.QtCore import Qt, QTimer, QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QGridLayout, QWidget, QSizePolicy)
from qfluentwidgets import BodyLabel, CaptionLabel, PrimaryPushButton


class _MetricCard(QFrame):
    """单张汇总指标卡：标题 + 大数字，圆角浅底，对应 OneDesk SummaryMetrics 卡。"""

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
        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        layout.addStretch(1)

    def set_value(self, value):
        self.value_label.setText(str(value))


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
        self.refresh()

    def refresh(self):
        """从接待 registry 汇总店铺与平台数量；读失败时保持上次数值并提示。"""
        try:
            sessions = self._reception.registry.list_sessions()
            platforms = self._reception.registry.platforms()
            self.shop_total.set_value(len(sessions))
            self.shop_verified.set_value(sum(1 for s in sessions if s.get("identity_verified")))
            self.platform_total.set_value(len(platforms))
            self.refresh_note.setText("")
        except Exception as exc:  # noqa: BLE001 - 页面需在数据源异常时仍可展示
            self.refresh_note.setText("店铺汇总读取失败，稍后自动重试。")
