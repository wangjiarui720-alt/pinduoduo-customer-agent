"""数据概览仪表盘，对齐 OneDesk AI 的 DashboardControl 布局。

OneDesk DashboardControl（views__controls__dashboardcontrol.baml.json）结构：
- 欢迎横幅：Border CornerRadius=10 高度约 100，WelcomeTitle + WelcomeSubtitle
- 筛选行：店铺 / 客服 / 月份
- 算力指标卡：PowerMetrics（每卡 CornerRadius=8，图标 + 标题 + 数值）
- 图表（LiveChartsCore CartesianChart）+ 消息排名（MessageRankList）
- 汇总指标卡：SummaryMetrics（每卡 CornerRadius=8，图标 + 数值）

图表与消息排名本地无服务端消息聚合，改用本地可得的巡查历史
（runtime/unreplied_watchdog.jsonl：待回复候选按小时聚合趋势）与值班状态
（runtime/reception_fleet_status.json：各店 fleet 阶段）。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QPointF, QRectF, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QGridLayout, QWidget, QSizePolicy, QComboBox)
from qfluentwidgets import BodyLabel, CaptionLabel, PrimaryPushButton

_ROOT = Path(__file__).resolve().parents[1]
_WATCHDOG_PATH = _ROOT / "runtime" / "unreplied_watchdog.jsonl"
_FLEET_PATH = _ROOT / "runtime" / "reception_fleet_status.json"


class _MetricCard(QFrame):
    """单张指标卡：标题 + 大数字 + 可选副标题，圆角浅底，对应 OneDesk 指标卡。"""

    def __init__(self, title, object_name, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setMinimumHeight(96)
        self.setStyleSheet(
            "QFrame#%s { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }" % object_name
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(4)
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet("font-size:13px;color:#66758A;border:none;")
        self.value_label = QLabel("—")
        self.value_label.setStyleSheet("font-size:26px;font-weight:700;color:#142235;border:none;")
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


def _watchdog_series(alias_filter=None, window=None):
    """按小时聚合待回复候选总数，返回 [(label, value), ...]（按时间升序）。

    巡查历史（runtime/unreplied_watchdog.jsonl）每行 {ts, alias, candidates, ...}；
    同一小时的 candidates 求和，得到待回复压力趋势。alias_filter 非空时只统计该店。
    window=(start_ts, end_ts) 时只统计该时间窗（OneDesk「今天/昨天/近7天」口径）。
    无数据/不可读时返回空列表。
    """
    if not _WATCHDOG_PATH.exists():
        return []
    rows = []
    try:
        for line in _WATCHDOG_PATH.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and isinstance(row.get("ts"), (int, float)):
                if alias_filter and row.get("alias") != alias_filter:
                    continue
                if window and not (window[0] <= row["ts"] <= window[1]):
                    continue
                rows.append(row)
    except OSError:
        return []
    if not rows:
        return []
    buckets: dict[int, int] = {}
    for row in rows:
        hour = int(row["ts"]) // 3600 * 3600
        buckets[hour] = buckets.get(hour, 0) + int(row.get("candidates", 0) or 0)
    series = []
    for hour in sorted(buckets):
        label = time.strftime("%m-%d %H:00", time.localtime(hour))
        series.append((label, buckets[hour]))
    return series


def _day_range(key):
    """OneDesk TimeRange 三档的日历日窗口（本地时区 0 点边界）。

    返回 (start_ts, end_ts)：今天=当天 0 点起；昨天=昨日 0 点至 24 点；
    近7天=7 天前 0 点至今。
    """
    midnight = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")))
    if key == "today":
        return (midnight, time.time() + 1)
    if key == "yesterday":
        return (midnight - 86400, midnight)
    return (midnight - 6 * 86400, time.time() + 1)


def _shop_ranking():
    """按巡查历史聚合各店待回复峰值，返回 [(alias, peak), ...] 按峰值降序。"""
    if not _WATCHDOG_PATH.exists():
        return []
    peak: dict[str, int] = {}
    try:
        for line in _WATCHDOG_PATH.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict) or not isinstance(row.get("alias"), str):
                continue
            value = int(row.get("candidates", 0) or 0)
            peak[row["alias"]] = max(peak.get(row["alias"], 0), value)
    except OSError:
        return []
    return sorted(peak.items(), key=lambda item: item[1], reverse=True)


def _fleet_phase_counts():
    """读车队状态，返回 {"值班中": int, "待核验": int, "离线": int}。"""
    counts = {"值班中": 0, "待核验": 0, "离线": 0}
    if not _FLEET_PATH.exists():
        return counts
    try:
        raw = json.loads(_FLEET_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return counts
    stores = raw.get("stores") if isinstance(raw, dict) else None
    if not isinstance(stores, list):
        return counts
    for store in stores:
        if not isinstance(store, dict):
            continue
        fleet = store.get("fleet") if isinstance(store.get("fleet"), dict) else {}
        phase = fleet.get("phase")
        if phase in {"RUNNING", "STARTING", "PARTIAL"}:
            counts["值班中"] += 1
        elif phase in {"BLOCKED", "STOP_UNVERIFIED", "PAUSED"}:
            counts["待核验"] += 1
        else:
            counts["离线"] += 1
    return counts


def _fleet_phase_by_alias():
    """读车队状态，返回 {alias: phase_category}，供值班状态筛选联动。"""
    result: dict[str, str] = {}
    if not _FLEET_PATH.exists():
        return result
    try:
        raw = json.loads(_FLEET_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return result
    stores = raw.get("stores") if isinstance(raw, dict) else None
    if not isinstance(stores, list):
        return result
    for store in stores:
        if not isinstance(store, dict) or not isinstance(store.get("alias"), str):
            continue
        fleet = store.get("fleet") if isinstance(store.get("fleet"), dict) else {}
        phase = fleet.get("phase")
        if phase in {"RUNNING", "STARTING", "PARTIAL"}:
            category = "值班中"
        elif phase in {"BLOCKED", "STOP_UNVERIFIED", "PAUSED"}:
            category = "待核验"
        else:
            category = "离线"
        result[store["alias"]] = category
    return result


class _LineChart(QFrame):
    """自绘待回复趋势折线图，对齐 OneDesk CartesianChart（免 QtCharts 依赖）。"""

    def __init__(self, object_name, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._points: list[tuple[str, int]] = []
        self.setMinimumHeight(300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet(
            "QFrame#%s { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }" % object_name
        )

    def set_series(self, points):
        self._points = list(points)
        self.update()

    def mouseMoveEvent(self, event):
        """悬停数据点时以 tooltip 显示该小时的时间与候选数。"""
        if len(self._points) < 2:
            self.setToolTip("")
            super().mouseMoveEvent(event)
            return
        area = QRectF(16, 44, max(self.width() - 32, 10), max(self.height() - 76, 10))
        pos = event.position()
        if not area.contains(pos):
            self.setToolTip("")
            super().mouseMoveEvent(event)
            return
        n = len(self._points)
        step_x = area.width() / (n - 1)
        idx = round((pos.x() - area.left()) / step_x)
        idx = max(0, min(n - 1, idx))
        label, value = self._points[idx]
        self.setToolTip("%s\n待回复候选 %s 条" % (label, value))
        super().mouseMoveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        title_font = painter.font()
        title_font.setPointSize(10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#142235"))
        painter.drawText(self.rect().adjusted(16, 14, -16, 0),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, "待回复趋势")
        if len(self._points) < 2:
            painter.setFont(QFont("Microsoft YaHei UI", 9))
            painter.setPen(QColor("#9AA5B1"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "暂无巡查历史，开始接待后这里展示待回复趋势")
            return
        area = QRectF(16, 44, max(self.width() - 32, 10), max(self.height() - 76, 10))
        values = [value for _, value in self._points]
        max_v = max(values) or 1
        axis_pen = QPen(QColor("#D7E3F0"), 1)
        # y 轴网格与刻度（3 档）
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        for step in (0, 1, 2):
            y = area.bottom() - area.height() * step / 2
            painter.setPen(axis_pen)
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            tick = int(round(max_v * step / 2))
            painter.setPen(QColor("#9AA5B1"))
            painter.drawText(QRectF(area.left() - 34, y - 8, 30, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(tick))
        # 折线与渐变填充
        n = len(self._points)
        step_x = area.width() / (n - 1)
        pts = [QPointF(area.left() + step_x * i,
                       area.bottom() - area.height() * (v / max_v)) for i, (_, v) in enumerate(self._points)]
        # 填充
        fill = QPolygonF([QPointF(area.left(), area.bottom())] + pts + [QPointF(area.right(), area.bottom())])
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(66, 101, 245, 28))
        painter.drawPolygon(fill)
        # 折线
        painter.setPen(QPen(QColor("#4265F5"), 2))
        painter.drawPolyline(QPolygonF(pts))
        # 数据点
        painter.setBrush(QColor("#FFFFFF"))
        for point in pts:
            painter.setPen(QPen(QColor("#4265F5"), 1.5))
            painter.drawEllipse(point, 3, 3)
        # x 轴标签（首 / 中 / 尾）
        painter.setPen(QColor("#9AA5B1"))
        for idx in (0, n // 2, n - 1):
            label, _ = self._points[idx]
            x = area.left() + step_x * idx
            painter.drawText(QRectF(x - 40, area.bottom() + 6, 80, 16),
                             Qt.AlignmentFlag.AlignCenter, label)


class _RankRow(QFrame):
    """可点击的峰值排名行：点击发出进入该店接待的信号。"""

    def __init__(self, rank, name, peak, on_click, parent=None, replied=0):
        super().__init__(parent)
        self.setObjectName("dashboardRankRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "QFrame#dashboardRankRow { background:#FDFEFF; border-radius:6px; }"
            "QFrame#dashboardRankRow:hover { background:#DCEBFF; }"
        )
        row_layout = QHBoxLayout(self)
        row_layout.setContentsMargins(12, 8, 12, 8)
        row_layout.setSpacing(10)
        badge = QLabel(str(rank))
        badge.setFixedSize(22, 22)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet("background:%s;color:#FFFFFF;border-radius:11px;font-size:12px;font-weight:700;"
                            % ("#4265F5" if rank <= 3 else "#9AA5B1"))
        row_layout.addWidget(badge)
        name_label = QLabel(name)
        name_label.setStyleSheet("font-size:13px;color:#142235;border:none;font-weight:600;")
        row_layout.addWidget(name_label, 1)
        # OneDesk 1:1：行右侧「收 N / 回 M」双值。回值来自 receipts 账本
        # 的店铺数字 ID，alias 映射不可得时不显示（避免误导性 0）。
        cells = [("收", str(peak), "#4265F5",
                  "巡查期间各店待回复候选峰值（本地口径）")]
        if replied is not None:
            cells.append(("回", str(replied), "#13835A", "近24h 已确认发送的回复数"))
        for caption, value, color, tip in cells:
            cap_label = QLabel(caption)
            cap_label.setStyleSheet("font-size:13px;color:#66758A;border:none;font-weight:500;")
            val_label = QLabel(value)
            val_label.setStyleSheet(f"font-size:13px;color:{color};border:none;font-weight:700;")
            for w in (cap_label, val_label):
                w.setToolTip(tip)
            row_layout.addWidget(cap_label)
            row_layout.addWidget(val_label)
        self._on_click = on_click

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._on_click is not None:
            self._on_click()
            event.accept()
            return
        super().mousePressEvent(event)


class ReceptionDashboard(QFrame):
    """数据概览首页：欢迎横幅 + 店铺汇总指标。"""

    enter_reception = pyqtSignal()
    open_shop = pyqtSignal(str)

    def __init__(self, native_reception_view, parent=None):
        super().__init__(parent)
        self.setObjectName("receptionDashboard")
        self._reception = native_reception_view
        self.setStyleSheet("""
            QFrame#receptionDashboard {
                background:qlineargradient(x1:0,y1:0,x2:1,y2:1,
                    stop:0 #F3F7FC,stop:0.55 #FDFEFF,stop:1 #E8F1FB);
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
                    stop:0 #4265F5,stop:1 #2D82EE);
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
        # OneDesk 1:1（DataOverview）：近 24h 回复发送统计（真实账本口径）
        self.reply_sent = _MetricCard("近24h已发送", "metricReplySent")
        self.reply_pending = _MetricCard("待发送", "metricReplyPending")
        self.reply_failed = _MetricCard("发送失败", "metricReplyFailed")
        self.reply_confirm = _MetricCard("回复确认率", "metricReplyConfirm")
        cards.addWidget(self.reply_sent, 1, 0)
        cards.addWidget(self.reply_pending, 1, 1)
        cards.addWidget(self.reply_failed, 1, 2)
        cards.addWidget(self.reply_confirm, 1, 3)
        root.addLayout(cards)

        # 算力指标卡（OneDesk PowerMetrics，数据来自 QuotaClient 服务端快照）
        section_title = QLabel("算力概览")
        section_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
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

        # 筛选行（OneDesk：店铺 / 客服 / 月份；本地以店铺 + 值班状态筛选概览数据）
        filter_bar = QFrame()
        filter_bar.setObjectName("dashboardFilterBar")
        filter_bar.setStyleSheet(
            "QFrame#dashboardFilterBar { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }"
        )
        filter_layout = QHBoxLayout(filter_bar)
        filter_layout.setContentsMargins(16, 10, 16, 10)
        filter_layout.setSpacing(10)
        filter_layout.addWidget(QLabel("店铺"))
        self.shop_filter = QComboBox()
        self.shop_filter.setObjectName("dashboardShopFilter")
        self.shop_filter.setMinimumWidth(180)
        self.shop_filter.currentIndexChanged.connect(self._refresh_chart_rank)
        filter_layout.addWidget(self.shop_filter)
        filter_layout.addSpacing(8)
        filter_layout.addWidget(QLabel("值班状态"))
        self.phase_filter = QComboBox()
        self.phase_filter.setObjectName("dashboardPhaseFilter")
        self.phase_filter.setMinimumWidth(140)
        self.phase_filter.addItems(["全部", "值班中", "待核验", "离线"])
        self.phase_filter.currentIndexChanged.connect(self._refresh_chart_rank)
        filter_layout.addWidget(self.phase_filter)
        filter_layout.addStretch(1)
        root.addWidget(filter_bar)

        # 图表 + 消息排名（OneDesk Grid MinHeight=380 两列）
        chart_rank = QGridLayout()
        chart_rank.setSpacing(12)
        # OneDesk 1:1「会话趋势」卡：标题 + 今天/昨天/近7天三档切换
        trend_panel = QFrame()
        trend_panel.setObjectName("dashboardTrendPanel")
        trend_panel.setStyleSheet(
            "QFrame#dashboardTrendPanel { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }"
        )
        trend_wrap = QVBoxLayout(trend_panel)
        trend_wrap.setContentsMargins(16, 14, 16, 14)
        trend_wrap.setSpacing(8)
        trend_header = QHBoxLayout()
        trend_title = QLabel("会话趋势")
        trend_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
        trend_header.addWidget(trend_title)
        trend_header.addStretch(1)
        self.trend_range = "today"
        self.trend_range_buttons = []
        for key, label in (("today", "今天"), ("yesterday", "昨天"), ("week", "近7天")):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(key == self.trend_range)
            button.setFixedHeight(26)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=key: self._on_trend_range(k))
            self.trend_range_buttons.append((key, button))
            trend_header.addWidget(button)
        self._style_trend_range_buttons()
        trend_wrap.addLayout(trend_header)
        self.trend_chart = _LineChart("dashboardTrendChart")
        trend_wrap.addWidget(self.trend_chart, 1)
        self.rank_panel = QFrame()
        self.rank_panel.setObjectName("dashboardRankPanel")
        self.rank_panel.setMinimumHeight(300)
        self.rank_panel.setStyleSheet(
            "QFrame#dashboardRankPanel { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }"
        )
        rank_wrap = QVBoxLayout(self.rank_panel)
        rank_wrap.setContentsMargins(16, 14, 16, 14)
        rank_wrap.setSpacing(8)
        rank_title = QLabel("消息排行榜")
        rank_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
        rank_wrap.addWidget(rank_title)
        self.rank_rows = QVBoxLayout()
        self.rank_rows.setSpacing(6)
        rank_wrap.addLayout(self.rank_rows)
        rank_wrap.addStretch(1)
        chart_rank.addWidget(trend_panel, 0, 0)
        chart_rank.addWidget(self.rank_panel, 0, 1)
        chart_rank.setColumnStretch(0, 3)
        chart_rank.setColumnStretch(1, 2)
        root.addLayout(chart_rank)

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
        self.refresh_note.setStyleSheet("color:#66758A;")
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
        """刷新店铺汇总、算力卡、筛选下拉、待回复趋势与峰值排名。"""
        self._refresh_shops()
        self._refresh_power()
        self._refresh_shop_filter()
        self._refresh_chart_rank()
        self._refresh_reply_stats()

    def _refresh_reply_stats(self):
        """近 24h 回复发送统计（reception_messages 账本，OneDesk DataOverview）。"""
        try:
            from core.reception_dashboard_stats import confirm_rate, reply_send_stats
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            stats = reply_send_stats(root)
            self.reply_sent.set_value(stats["sent"])
            self.reply_pending.set_value(stats["pending"])
            self.reply_failed.set_value(stats["failed"])
            self.reply_confirm.set_value(f"{confirm_rate(stats)}%")
        except Exception:
            self.reply_sent.set_value(0)
            self.reply_pending.set_value(0)
            self.reply_failed.set_value(0)
            self.reply_confirm.set_value("—")

    def _refresh_shop_filter(self):
        """填充店铺下拉（registry 店名），保留当前选择。"""
        current = self.shop_filter.currentText()
        self.shop_filter.blockSignals(True)
        try:
            self.shop_filter.clear()
            self.shop_filter.addItem("全部店铺")
            try:
                sessions = self._reception.registry.list_sessions()
            except Exception:  # noqa: BLE001 - registry 不可读时不阻塞页面
                sessions = []
            for session in sessions:
                name = session.get("display_name") or session.get("session_id") or ""
                if name and self.shop_filter.findText(name) < 0:
                    self.shop_filter.addItem(name)
            idx = self.shop_filter.findText(current)
            self.shop_filter.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.shop_filter.blockSignals(False)

    def _alias_names(self):
        """fleet 内部别名 shop-N -> 真实店名（与 status reporter 同序：created_at, session_id）。"""
        try:
            sessions = sorted(self._reception.registry.list_sessions(),
                              key=lambda row: (row["created_at"], row["session_id"]))
        except Exception:  # noqa: BLE001 - registry 不可读时回退空映射
            return {}
        return {f"shop-{i}": session.get("display_name") or session.get("session_id") or f"shop-{i}"
                for i, session in enumerate(sessions, start=1)}

    def _name_to_alias(self):
        """真实店名 -> 内部别名（shop-N）反向映射。"""
        return {name: alias for alias, name in self._alias_names().items()}

    def _alias_to_session(self):
        """fleet 内部别名 shop-N -> registry session_id（与 status reporter 同序）。"""
        try:
            sessions = sorted(self._reception.registry.list_sessions(),
                              key=lambda row: (row["created_at"], row["session_id"]))
        except Exception:  # noqa: BLE001
            return {}
        return {f"shop-{i}": session.get("session_id")
                for i, session in enumerate(sessions, start=1) if session.get("session_id")}

    def _alias_shop_ids(self):
        """fleet 内部别名 shop-N -> 店铺数字 ID（receipts 账本同键，与 status reporter 同序）。"""
        try:
            sessions = sorted(self._reception.registry.list_sessions(),
                              key=lambda row: (row["created_at"], row["session_id"]))
        except Exception:  # noqa: BLE001
            return {}
        return {f"shop-{i}": str(session.get("shop_id"))
                for i, session in enumerate(sessions, start=1) if session.get("shop_id")}

    def _refresh_chart_rank(self):
        """刷新待回复趋势折线图与峰值排名（按店铺筛选与时间档联动）。"""
        selected = self.shop_filter.currentText()
        alias_filter = self._name_to_alias().get(selected) if selected and selected != "全部店铺" else None
        self.trend_chart.set_series(
            _watchdog_series(alias_filter, window=_day_range(self.trend_range)))
        self._refresh_rank()

    def _on_trend_range(self, key):
        """OneDesk TimeRange 三档切换（今天/昨天/近7天）。"""
        self.trend_range = key
        self._style_trend_range_buttons()
        self._refresh_chart_rank()

    def _style_trend_range_buttons(self):
        for key, button in self.trend_range_buttons:
            checked = key == self.trend_range
            button.setStyleSheet(
                "QPushButton { background:%s; color:%s; border:1px solid #C8DDF4;"
                " border-radius:6px; padding:2px 12px; font-size:12px; }"
                % ("#4265F5" if checked else "#F2F7FF",
                   "#FFFFFF" if checked else "#4265F5"))

    def _refresh_rank(self):
        """重建峰值排名行；别名显示为真实店名，按峰值降序取前 8，支持值班状态筛选。"""
        names = self._alias_names()
        while self.rank_rows.count():
            item = self.rank_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        ranking = _shop_ranking()
        phase_selected = self.phase_filter.currentText()
        if phase_selected and phase_selected != "全部":
            phase_by_alias = _fleet_phase_by_alias()
            ranking = [(alias, peak) for alias, peak in ranking
                       if phase_by_alias.get(alias) == phase_selected]
        if not ranking:
            empty = QLabel("暂无待回复巡查数据")
            empty.setStyleSheet("color:#9AA5B1;border:none;")
            self.rank_rows.addWidget(empty)
            return
        session_by_alias = self._alias_to_session()
        # OneDesk 1:1「消息排行榜」：receipts 确认回执经店铺数字 ID 对齐别名；
        # 无法对齐的行只显示「收」，不显示误导性 0。
        replied_by_shop = {}
        try:
            from core.reception_dashboard_stats import shop_message_ranking
            import os as _os
            _root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
            replied_by_shop = {shop_id: replied for shop_id, _received, replied
                               in shop_message_ranking(_root)}
        except Exception:  # noqa: BLE001
            replied_by_shop = {}
        alias_shops = self._alias_shop_ids()
        for rank, (alias, peak) in enumerate(ranking[:8], start=1):
            session_id = session_by_alias.get(alias)
            on_click = (lambda sid=session_id: self.open_shop.emit(sid)) if session_id else None
            shop_id = alias_shops.get(alias)
            replied = replied_by_shop.get(shop_id) if shop_id else None
            row = _RankRow(rank, names.get(alias, alias), peak, on_click, replied=replied)
            self.rank_rows.addWidget(row)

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
