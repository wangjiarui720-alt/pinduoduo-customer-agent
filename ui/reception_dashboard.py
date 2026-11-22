"""数据概览仪表盘，对齐 OneDesk AI 的 DashboardControl 布局。

OneDesk DashboardControl（views__controls__dashboardcontrol.baml.json）结构：
- 欢迎横幅：Border CornerRadius=10 高度约 100，WelcomeTitle + WelcomeSubtitle
- 筛选行：两个下拉框和独立日期选择器；下拉框含义与联动待对照
- 算力指标卡：PowerMetrics（每卡 CornerRadius=8，图标 + 标题 + 数值）
- 图表（LiveChartsCore CartesianChart）+ 消息排名（MessageRankList）
- 汇总指标卡：SummaryMetrics（每卡 CornerRadius=8，图标 + 数值）

图表与消息排名本地无服务端消息聚合，改用本地可得的巡查历史
（runtime/unreplied_watchdog.jsonl：待回复候选按小时聚合趋势）。
"""
from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from datetime import datetime, time as clock_time, timedelta
from pathlib import Path

from weakref import ref

from PyQt6.QtCore import QDate, Qt, QTimer, QPointF, QRectF, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QGridLayout, QWidget, QSizePolicy, QComboBox, QDateEdit, QScrollArea)
from qfluentwidgets import BodyLabel, CaptionLabel, PrimaryPushButton

_ROOT = Path(__file__).resolve().parents[1]
_WATCHDOG_PATH = _ROOT / "runtime" / "unreplied_watchdog.jsonl"
_NO_HISTORY_IN_RANGE = "所选日期暂无巡查记录"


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
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet("font-size:13px;color:#66758A;border:none;")
        self.value_label = QLabel("—")
        self.value_label.setStyleSheet("font-size:26px;font-weight:700;color:#142235;border:none;")
        self.value_label.setAccessibleName(title)
        self.sub_label = QLabel("")
        self.sub_label.setStyleSheet("font-size:12px;color:#9AA5B1;border:none;")
        self.sub_label.setWordWrap(True)
        self.sub_label.setMinimumWidth(0)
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
        self.value_label.setAccessibleDescription(text)


def _read_watchdog_history():
    """Read one consistent snapshot; malformed records are not an empty history."""
    try:
        text = _WATCHDOG_PATH.read_text(encoding='utf-8')
    except FileNotFoundError:
        return [], ''
    except (OSError, UnicodeError):
        return [], '巡查记录读取失败，请检查数据文件。'
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            ts = row.get('ts') if isinstance(row, dict) else None
            count = row.get('candidates') if isinstance(row, dict) else None
            alias = row.get('alias') if isinstance(row, dict) else None
            if (type(ts) not in (int, float) or not math.isfinite(ts) or not 0 < ts < 253402300800
                    or type(count) is not int or count < 0 or not isinstance(alias, str) or not alias):
                raise ValueError('invalid record')
            time.localtime(ts)
        except (ValueError, TypeError, OverflowError, OSError):
            return [], '巡查记录不完整或格式异常，请检查数据文件。'
        rows.append(row)
    return rows, ''


def _watchdog_series(alias_filter=None, window=None, *, rows=None, show_gaps=False):
    """按小时聚合待回复候选总数，返回 [(label, value), ...]（按时间升序）。

    巡查历史（runtime/unreplied_watchdog.jsonl）每行 {ts, alias, candidates, ...}；
    同一小时的 candidates 求和，得到待回复压力趋势。alias_filter 非空时只统计该店。
    window=(start_ts, end_ts) 时按左闭右开统计，避免相邻日期重复计数。
    无数据/不可读时返回空列表。
    """
    if rows is None:
        rows, _ = _read_watchdog_history()
    rows = [row for row in rows if (not alias_filter or row['alias'] == alias_filter)
            and (not window or window[0] <= row['ts'] < window[1])]
    if not rows:
        return []
    buckets: dict[int, int] = {}
    for row in rows:
        hour = int(row["ts"]) // 3600 * 3600
        buckets[hour] = buckets.get(hour, 0) + int(row.get("candidates", 0) or 0)
    series = []
    hours = sorted(buckets)
    if show_gaps and window is not None:
        hours = range(hours[0], hours[-1] + 3600, 3600)
    for hour in hours:
        label = time.strftime("%m-%d %H:00", time.localtime(hour))
        series.append((label, buckets.get(hour)))
    return series


def _day_stats(root: str, start_ts: float, end_ts: float):
    """按日窗口取回执账本收发聚合（core.reception_dashboard_stats.day_message_stats）。"""
    from core.reception_dashboard_stats import day_message_stats
    return day_message_stats(root, start_ts, end_ts)


def _trim_series(points):
    """去掉首尾零值小时/日（保留中间空档，与旧趋势图口径一致）；全零返回空。"""
    indexes = [i for i, (_, value) in enumerate(points) if value]
    if not indexes:
        return []
    return points[indexes[0]:indexes[-1] + 1]


def _day_range(key):
    """OneDesk TimeRange 三档的日历日窗口（本地时区 0 点边界）。

    近 7 天包含今天及之前 6 个本地日历日。
    """
    now = time.time()
    today = datetime.fromtimestamp(now).date()
    days_back = {"today": 0, "yesterday": 1, "week": 6}[key]
    start = datetime.combine(today - timedelta(days=days_back), clock_time.min).timestamp()
    end = datetime.combine(today, clock_time.min).timestamp() if key == "yesterday" else now + 1
    return start, end


def _shop_ranking(*, rows=None):
    """按巡查历史聚合各店待回复峰值，返回 [(alias, peak), ...] 按峰值降序。"""
    if rows is None:
        rows, _ = _read_watchdog_history()
    peak: dict[str, int] = {}
    for row in rows:
        peak[row["alias"]] = max(peak.get(row["alias"], 0), row['candidates'])
    return sorted(peak.items(), key=lambda item: item[1], reverse=True)


class _LineChart(QFrame):
    """自绘待回复趋势折线图，对齐 OneDesk CartesianChart（免 QtCharts 依赖）。"""

    def __init__(self, object_name, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._points: list[tuple[str, int | None]] = []
        self._empty_message = "暂无巡查记录"
        self.setMouseTracking(True)
        self.setMinimumHeight(300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet(
            "QFrame#%s { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }" % object_name
        )

    def set_series(self, points, empty_message="暂无巡查记录"):
        points = list(points)
        if points == self._points and empty_message == self._empty_message:
            return
        self._points = points
        self._empty_message = empty_message
        self.setToolTip("")
        self.update()

    def _plot_area(self):
        # Reserve room for the candidate totals and both endpoint labels.
        return QRectF(52, 44, max(self.width() - 96, 10), max(self.height() - 76, 10))

    def mouseMoveEvent(self, event):
        """悬停数据点时以 tooltip 显示该小时的时间与候选数。"""
        if not self._points:
            self.setToolTip("")
            super().mouseMoveEvent(event)
            return
        area = self._plot_area()
        pos = event.position()
        if not area.contains(pos):
            self.setToolTip("")
            super().mouseMoveEvent(event)
            return
        n = len(self._points)
        step_x = area.width() / (n - 1) if n > 1 else 0
        idx = round((pos.x() - area.left()) / step_x) if step_x else 0
        idx = max(0, min(n - 1, idx))
        label, value = self._points[idx]
        self.setToolTip(f"{label}\n该小时无巡查记录" if value is None else
                        f"{label}\n巡查候选累计 {value}（可能重复采样）")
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
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, "巡查候选次数（重复采样累加）")
        if not self._points:
            painter.setFont(QFont("Microsoft YaHei UI", 9))
            painter.setPen(QColor("#9AA5B1"))
            painter.drawText(self.rect().adjusted(16, 35, -16, -16),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             getattr(self, '_empty_message', '暂无巡查记录'))
            return
        area = self._plot_area()
        values = [value for _, value in self._points if value is not None]
        max_v = max(values, default=0) or 1
        axis_pen = QPen(QColor("#D7E3F0"), 1)
        # y 轴网格与刻度（3 档）
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        for step in (0, 1, 2):
            y = area.bottom() - area.height() * step / 2
            painter.setPen(axis_pen)
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            tick = int(round(max_v * step / 2))
            painter.setPen(QColor("#9AA5B1"))
            painter.drawText(QRectF(6, y - 8, area.left() - 10, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(tick))
        # 折线与渐变填充
        n = len(self._points)
        step_x = area.width() / (n - 1) if n > 1 else 0
        segments = []
        segment = []
        for i, (_, value) in enumerate(self._points):
            if value is None:
                if segment:
                    segments.append(segment)
                    segment = []
                continue
            x = area.left() + step_x * i if n > 1 else area.center().x()
            segment.append(QPointF(x, area.bottom() - area.height() * value / max_v))
        if segment:
            segments.append(segment)
        for points in segments:
            if len(points) > 1:
                fill = QPolygonF([QPointF(points[0].x(), area.bottom())] + points
                                 + [QPointF(points[-1].x(), area.bottom())])
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(66, 101, 245, 28))
                painter.drawPolygon(fill)
                painter.setPen(QPen(QColor("#4265F5"), 2))
                painter.drawPolyline(QPolygonF(points))
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor("#4265F5"), 1.5))
            for point in points:
                painter.drawEllipse(point, 3, 3)
        # x 轴标签（首 / 中 / 尾）
        painter.setPen(QColor("#9AA5B1"))
        for idx in sorted({0, n // 2, n - 1}):
            label, _ = self._points[idx]
            x = area.left() + step_x * idx if n > 1 else area.center().x()
            painter.drawText(QRectF(x - 40, area.bottom() + 6, 80, 16),
                             Qt.AlignmentFlag.AlignCenter, label)


class _RankRow(QFrame):
    """可点击的排名行：点击发出进入该店接待的信号。"""

    def __init__(self, rank, name, peak, on_click, parent=None,
                 caption="回复", tooltip="所选日期回执账本确认回复数（按稳定店铺标识）"):
        super().__init__(parent)
        self.setObjectName("dashboardRankRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor if on_click else Qt.CursorShape.ArrowCursor)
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
        name_label.setTextFormat(Qt.TextFormat.PlainText)
        name_label.setWordWrap(True)
        name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        name_label.setStyleSheet("font-size:13px;color:#142235;border:none;font-weight:600;")
        row_layout.addWidget(name_label, 1)
        caption_label = QLabel(caption)
        caption_label.setStyleSheet("font-size:13px;color:#66758A;border:none;font-weight:500;")
        value = QLabel(str(peak))
        value.setStyleSheet("font-size:13px;color:#4265F5;border:none;font-weight:700;")
        for label in (caption_label, value):
            label.setToolTip(tooltip)
            row_layout.addWidget(label)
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
    open_pending_reviews = pyqtSignal()
    _quota_changed = pyqtSignal()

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
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.dashboard_scroll = QScrollArea(self)
        self.dashboard_scroll.setObjectName('dashboardScroll')
        self.dashboard_scroll.setWidgetResizable(True)
        self.dashboard_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.dashboard_scroll.setAccessibleName('数据概览内容，可滚动查看')
        self.dashboard_scroll.setStyleSheet('QScrollArea#dashboardScroll { background:transparent; border:0; }')
        content = QWidget()
        content.setObjectName('dashboardContent')
        content.setStyleSheet('QWidget#dashboardContent { background:transparent; }')
        self.dashboard_scroll.setWidget(content)
        outer.addWidget(self.dashboard_scroll)
        root = self._dashboard_body_layout = QVBoxLayout(content)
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
        subtitle.setWordWrap(True)
        banner_layout.addWidget(title)
        banner_layout.addWidget(subtitle)
        root.addWidget(banner)

        # 汇总指标卡（OneDesk SummaryMetrics）
        cards = QGridLayout()
        self._metric_grid = cards
        cards.setSpacing(12)
        self.shop_total = _MetricCard("店铺总数", "metricShopTotal")
        self.shop_total.setToolTip("统计本机已添加的店铺接待记录，包括尚未完成身份核验的记录。")
        self.shop_verified = _MetricCard("已记录身份", "metricShopVerified")
        self.shop_verified.setToolTip("仅统计已保存身份绑定，不表示当前平台已登录或自动接待运行中。")
        self.shop_verified.set_subtitle("本地身份记录 · 平台在线待核验")
        self.platform_total = _MetricCard("已添加平台", "metricPlatformTotal")
        self.platform_total.setToolTip("统计已添加店铺所属的平台，不表示平台接待已接通。")
        cards.addWidget(self.shop_total, 0, 0)
        cards.addWidget(self.shop_verified, 0, 1)
        cards.addWidget(self.platform_total, 0, 2)
        self.learned_products = _MetricCard("已学习商品", "metricLearnedProducts")
        self.learned_products.setToolTip("统计本地知识库中标记为已学习的商品记录。同一商品在不同店铺分别计数。")
        cards.addWidget(self.learned_products, 0, 3)
        root.addLayout(cards)
        self._reply_grid = QGridLayout()
        self._reply_grid.setSpacing(12)
        root.addLayout(self._reply_grid)
        # OneDesk 1:1（DataOverview）：近 24h 回复发送统计（真实账本口径）
        self.reply_sent = _MetricCard("账本已发送（24h）", "metricReplySent")
        self.reply_sent.setToolTip("统计本地账本标为已发送的记录。买家收件仍需通过平台核对。")
        self.reply_pending = _MetricCard("待处理（24h）", "metricReplyPending")
        self.reply_pending.setToolTip("近 24 小时账本中的待处理、排队、已准备和准备中记录；不含发送结果待核验记录。")
        self.reply_failed = _MetricCard("失败及取消（24h）", "metricReplyFailed")
        self.reply_failed.setToolTip("近 24 小时账本中的失败、未发送、取消和过期记录；不表示每条都已尝试发送。")
        self.reply_confirm = _MetricCard("账本发送比例（24h）", "metricReplyConfirm")
        self.reply_confirm.setToolTip("已发送 /（已发送 + 失败、未发送、取消和过期）。待处理、待核验及已有回复但来源未确认的记录不计入。")
        self.reply_unverified = _MetricCard("发送待核验（24h）", "metricReplyUnverified")
        self.reply_unverified.setToolTip("统计发送结果尚未获得平台确认的记录。若当前账本接口未提供该计数，则显示为不可用。")
        # OneDesk 汇总口径：累计回复 / 买家消息数 / AI 平均响应时长
        # （数据源 = 回执账本 reception_receipts_v1，见 day_message_stats）
        self.total_replied = _MetricCard("累计回复", "metricTotalReplied")
        self.total_replied.setToolTip("回执账本中确认发送的回复总数（全部时间累计）。")
        self.total_received = _MetricCard("买家消息数", "metricTotalReceived")
        self.total_received.setToolTip("回执账本中出现过的买家消息总数；漏回且未生成回执的消息不计入，为下界口径。")
        self.ai_avg_latency = _MetricCard("AI平均响应时长", "metricAiAvgLatency")
        self.ai_avg_latency.setToolTip("AI 回复从买家消息首见至发送确认的平均耗时（秒）。无样本时显示为不可用。")

        self.review_button = QPushButton("查看待对账")
        self.review_button.setToolTip("打开学习工作台的待对账页，查看当前账本记录。")
        self.review_button.clicked.connect(self.open_pending_reviews)
        root.addWidget(self.review_button, alignment=Qt.AlignmentFlag.AlignLeft)

        # 算力指标卡（OneDesk PowerMetrics，数据来自 QuotaClient 服务端快照）
        section_title = QLabel("算力概览")
        section_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
        root.addWidget(section_title)
        power_cards = QGridLayout()
        self._power_grid = power_cards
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

        # 店铺选择用于接待导航。历史巡查尚无客服归属。
        filter_bar = QFrame()
        filter_bar.setObjectName("dashboardFilterBar")
        filter_bar.setStyleSheet(
            "QFrame#dashboardFilterBar { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }"
        )
        filter_layout = QGridLayout(filter_bar)
        filter_layout.setContentsMargins(16, 10, 16, 10)
        filter_layout.setSpacing(10)
        shop_label = QLabel("店铺")
        filter_layout.addWidget(shop_label, 0, 0)
        self.shop_filter = QComboBox()
        self.shop_filter.setObjectName("dashboardShopFilter")
        self.shop_filter.setAccessibleName("店铺")
        shop_label.setBuddy(self.shop_filter)
        shop_help = "用于选择要打开的店铺接待页。历史巡查缺少稳定店铺身份，查看趋势和排名请选择「全部店铺」。"
        self.shop_filter.setToolTip(shop_help)
        self.shop_filter.setAccessibleDescription(shop_help)
        self.shop_filter.setMinimumWidth(120)
        self.shop_filter.addItem("全部店铺", None)
        self.shop_filter.currentIndexChanged.connect(self._refresh_chart_rank)
        filter_layout.addWidget(self.shop_filter, 0, 1)
        agent_label = QLabel("客服")
        filter_layout.addWidget(agent_label, 1, 0)
        self.phase_filter = QComboBox()
        self.phase_filter.setObjectName("dashboardPhaseFilter")
        self.phase_filter.setAccessibleName("客服")
        agent_label.setBuddy(self.phase_filter)
        self.phase_filter.setMinimumWidth(120)
        phase_help = "暂缺历史消息的客服归属，当前无法按客服筛选。"
        self.phase_filter.setToolTip(phase_help)
        self.phase_filter.setAccessibleDescription(phase_help)
        self.phase_filter.addItem("全部客服")
        self.phase_filter.setEnabled(False)
        self.phase_filter.currentIndexChanged.connect(self._refresh_chart_rank)
        filter_layout.addWidget(self.phase_filter, 1, 1)
        filter_layout.setColumnStretch(1, 1)
        self._dashboard_filters = (filter_layout, agent_label)
        root.addWidget(filter_bar)
        scope_note = QLabel("回复统计覆盖全部店铺最近 24 小时更新的本地账本记录；累计汇总与趋势/排行来自回执账本（稳定店铺标识）。实际送达以平台回执为准。统计日期只影响趋势和排行。")
        scope_note.setWordWrap(True)
        scope_note.setStyleSheet("color:#66758A;font-size:12px;")
        root.addWidget(scope_note)

        date_bar = QHBoxLayout()
        date_bar.addWidget(QLabel("巡查日期"))
        self.trend_range = "today"
        self.trend_range_buttons = []
        for key, label in (("today", "今天"), ("yesterday", "昨天"), ("week", "近7天")):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setFixedHeight(26)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=key: self._on_trend_range(k))
            self.trend_range_buttons.append((key, button))
            date_bar.addWidget(button)
        date_bar.addStretch(1)
        self.reset_history_scope_button = QPushButton("查看全部店铺")
        self.reset_history_scope_button.clicked.connect(self._reset_history_scope)
        self.reset_history_scope_button.hide()
        root.addLayout(date_bar)
        calendar_bar = QHBoxLayout()
        calendar_bar.addWidget(QLabel("指定日期"))
        self.history_date_picker = QDateEdit(QDate.currentDate(), self)
        self.history_date_picker.setAccessibleName("指定巡查日期")
        self.history_date_picker.setCalendarPopup(True)
        self.history_date_picker.setDisplayFormat("yyyy-MM-dd")
        self.history_date_picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.history_date_picker.setMinimumWidth(120)
        self.history_date_picker.setMaximumDate(QDate.currentDate())
        calendar_bar.addWidget(self.history_date_picker)
        calendar_button = QPushButton("查看")
        calendar_button.setObjectName("dashboardApplyHistoryDate")
        calendar_button.setAccessibleName("查看指定巡查日期")
        calendar_button.clicked.connect(self._apply_history_date)
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.history_date_picker)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._apply_history_date)
        calendar_bar.addWidget(calendar_button)
        calendar_bar.addStretch(1)
        root.addLayout(calendar_bar)
        self.applied_history_date = QLabel()
        self.applied_history_date.setWordWrap(True)
        root.addWidget(self.applied_history_date)
        self._style_trend_range_buttons()
        root.addWidget(self.reset_history_scope_button, alignment=Qt.AlignmentFlag.AlignLeft)

        # 图表 + 消息排名（OneDesk Grid MinHeight=380 两列）
        chart_rank = QGridLayout()
        self._chart_grid = chart_rank
        chart_rank.setSpacing(12)
        # 巡查趋势卡与右侧排行共用上方日期控件。
        trend_panel = QFrame()
        self.trend_panel = trend_panel
        trend_panel.setObjectName("dashboardTrendPanel")
        trend_panel.setStyleSheet(
            "QFrame#dashboardTrendPanel { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }"
        )
        trend_wrap = QVBoxLayout(trend_panel)
        trend_wrap.setContentsMargins(16, 14, 16, 14)
        trend_wrap.setSpacing(8)
        trend_header = QHBoxLayout()
        trend_title = QLabel("消息收发趋势")
        trend_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
        trend_header.addWidget(trend_title)
        trend_header.addStretch(1)
        trend_wrap.addLayout(trend_header)
        trend_note = QLabel("按小时统计回执账本中的买家消息数（漏回且未生成回执的消息不计入，为下界口径）。空档表示该小时无记录。")
        trend_note.setWordWrap(True)
        trend_note.setStyleSheet("font-size:12px;color:#66758A;border:none;")
        trend_wrap.addWidget(trend_note)
        self.trend_chart = _LineChart("dashboardTrendChart")
        self.trend_chart.setAccessibleDescription(trend_note.text())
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
        rank_title = QLabel("店铺消息排行（所选日期）")
        rank_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
        rank_wrap.addWidget(rank_title)
        rank_scope = QLabel("按回执账本稳定店铺标识汇总收/回消息数（OneDesk 消息排行榜口径）")
        rank_scope.setWordWrap(True)
        rank_scope.setStyleSheet("font-size:12px;color:#66758A;border:none;")
        rank_wrap.addWidget(rank_scope)
        self.rank_rows = QVBoxLayout()
        self.rank_rows.setSpacing(6)
        rank_wrap.addLayout(self.rank_rows)
        rank_wrap.addStretch(1)
        chart_rank.addWidget(trend_panel, 0, 0)
        chart_rank.addWidget(self.rank_panel, 0, 1)
        chart_rank.setColumnStretch(0, 3)
        chart_rank.setColumnStretch(1, 2)
        root.addLayout(chart_rank)
        self._dashboard_compact = None
        self._arrange_dashboard(self.width() < 800)

        # 进入客户接待的入口（数据概览与接待同属首页，保留一键跳转）
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.enter_button = PrimaryPushButton("进入客户接待")
        self.enter_button.clicked.connect(self._enter_selected_reception)
        actions.addWidget(self.enter_button)
        actions.addStretch(1)
        root.addLayout(actions)

        self.reception_note = CaptionLabel("")
        self.reception_note.setWordWrap(True)
        self.reception_note.hide()
        self.shop_filter.currentIndexChanged.connect(self.reception_note.hide)
        root.addWidget(self.reception_note)

        self.refresh_note = CaptionLabel("")
        self.refresh_note.setWordWrap(True)
        self.refresh_note.setStyleSheet("color:#66758A;")
        root.addWidget(self.refresh_note)
        root.addStretch(1)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(10000)
        self._refresh_timer.timeout.connect(self.refresh)
        try:
            from core.quota_client import quota_client
            self._quota = quota_client()
            self._quota_changed.connect(self._refresh_power, Qt.ConnectionType.QueuedConnection)
            dashboard_ref = ref(self)

            def notify_dashboard(_snapshot):
                dashboard = dashboard_ref()
                if dashboard is not None:
                    dashboard._quota_changed.emit()

            self._quota.add_listener(notify_dashboard)
        except Exception:  # noqa: BLE001 - 算力数据源可选，缺失不影响店铺汇总
            self._quota = None
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_timer.start()
        self.refresh()

    def hideEvent(self, event):
        self._refresh_timer.stop()
        super().hideEvent(event)

    def _arrange_dashboard(self, compact):
        if self._dashboard_compact == compact:
            return
        self._dashboard_compact = compact
        shop_cards = (self.shop_total, self.shop_verified, self.platform_total, self.learned_products)
        reply_cards = (self.reply_sent, self.reply_pending, self.reply_unverified,
                       self.reply_failed, self.reply_confirm,
                       self.total_replied, self.total_received, self.ai_avg_latency)
        for grid, cards in ((self._metric_grid, shop_cards), (self._reply_grid, reply_cards)):
            columns = 2 if compact else len(cards)
            for column in range(len(cards)):
                grid.setColumnStretch(column, int(column < columns))
            if grid is self._reply_grid and compact:
                # 游标式布局：reply_confirm 跨整行后，后续卡从下一行起排
                # （索引公式会让第 6 张卡撞上被跨列占据的格子而被丢弃）。
                row = column = 0
                for card in cards:
                    if card is self.reply_confirm:
                        grid.addWidget(card, row, 0, 1, columns)
                        row += 1
                        column = 0
                        continue
                    grid.addWidget(card, row, column)
                    column += 1
                    if column >= columns:
                        row += 1
                        column = 0
            else:
                for index, card in enumerate(cards):
                    grid.addWidget(card, index // columns, index % columns)
        for column in range(3):
            self._power_grid.setColumnStretch(column, 1 if column < (2 if compact else 3) else 0)
        for index, card in enumerate((self.power_remaining, self.power_used, self.power_plan)):
            self._power_grid.addWidget(card, index // 2 if compact else 0, index % 2 if compact else index)
        self._chart_grid.addWidget(self.trend_panel, 0, 0)
        self._chart_grid.addWidget(self.rank_panel, 1 if compact else 0, 0 if compact else 1)
        self._chart_grid.setColumnStretch(0, 1 if compact else 3)
        self._chart_grid.setColumnStretch(1, 0 if compact else 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_dashboard_filters'):
            layout, label = self._dashboard_filters
            stacked = event.size().width() < 440
            margin = 16 if stacked else 24
            self._dashboard_body_layout.setContentsMargins(margin, 20, margin, 20)
            row, column = (1, 0) if stacked else (0, 2)
            if layout.itemAtPosition(row, column) is None:
                layout.addWidget(label, row, column)
                layout.addWidget(self.phase_filter, row, column + 1)
                layout.setColumnStretch(3, int(not stacked))
        if hasattr(self, '_dashboard_compact'):
            self._arrange_dashboard(event.size().width() < 800)

    def refresh(self):
        """刷新店铺汇总、算力卡、筛选下拉、待回复趋势与峰值排名。"""
        today = QDate.currentDate()
        if self.history_date_picker.maximumDate() != today:
            self.history_date_picker.setMaximumDate(today)
        self._refresh_shops()
        self._refresh_learned_products()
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
            counts = tuple(stats[key] for key in ("sent", "pending", "failed", "total"))
            if any(type(count) is not int or count < 0 for count in counts) or sum(counts[:3]) != counts[3]:
                raise ValueError("invalid reply stats")
            unverified = stats.get("unverified")
            has_unverified_count = type(unverified) is int and unverified >= 0
            if has_unverified_count:
                self.reply_unverified.set_value(unverified)
                self.reply_unverified.set_subtitle("全部店铺 · 等待平台确认")
            else:
                self.reply_unverified.set_value("—")
                self.reply_unverified.set_subtitle("全部店铺 · 计数不可用")
            if stats['total'] == 0 and not has_unverified_count:
                # The current service returns the same zeros for no records and
                # an unreadable database; it also excludes unverified states.
                for card in (self.reply_sent, self.reply_pending, self.reply_failed, self.reply_confirm):
                    card.set_value("—")
                    card.set_subtitle("全部店铺 · 无记录或数据源待核验")
            else:
                self.reply_sent.set_value(stats["sent"])
                self.reply_pending.set_value(stats["pending"])
                self.reply_failed.set_value(stats["failed"])
                sample = stats["sent"] + stats["failed"]
                self.reply_confirm.set_value(f"{confirm_rate(stats)}%" if sample else "—")
                for card in (self.reply_sent, self.reply_pending, self.reply_failed, self.reply_confirm):
                    card.set_subtitle("全部店铺 · 不含待核验记录")
                self.reply_confirm.set_subtitle(
                    f"全部店铺 · {stats['sent']} / {sample} 条 · 不含待核验记录"
                    if sample else "全部店铺 · 暂无已处理样本"
                )
        except Exception:
            for card in (self.reply_sent, self.reply_pending, self.reply_failed, self.reply_confirm,
                         self.reply_unverified):
                card.set_value("—")
                card.set_subtitle("全部店铺 · 数据读取失败")
        self._refresh_totals()

    def _refresh_totals(self):
        """累计汇总（OneDesk SummaryMetrics 口径）：回执账本全时间聚合。"""
        for card in (self.total_replied, self.total_received, self.ai_avg_latency):
            card.set_value("—")
            card.set_subtitle("全部店铺 · 无记录或数据源待核验")
        try:
            from core.reception_dashboard_stats import day_message_stats
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            totals = day_message_stats(root, 0.0, time.time() + 1)
            if not isinstance(totals, dict):
                raise ValueError("invalid totals")
            if totals["replied"] or totals["received"]:
                self.total_replied.set_value(totals["replied"])
                self.total_replied.set_subtitle("全部店铺 · 回执账本累计")
                self.total_received.set_value(totals["received"])
                self.total_received.set_subtitle("全部店铺 · 回执账本下界口径")
                avg = totals.get("ai_avg_seconds")
                if avg is not None:
                    self.ai_avg_latency.set_value(
                        f"{avg:.1f}秒" if avg < 60 else f"{avg / 60:.1f}分")
                    self.ai_avg_latency.set_subtitle("全部店铺 · 首见至确认")
        except Exception:
            for card in (self.total_replied, self.total_received, self.ai_avg_latency):
                card.set_value("—")
                card.set_subtitle("全部店铺 · 数据读取失败")

    def _refresh_shop_filter(self):
        """Use session identity, not display names, and preserve the chosen scope."""
        try:
            sessions = self._reception.registry.list_sessions()
            if not isinstance(sessions, (list, tuple)):
                raise ValueError('invalid shop list')
            entries = []
            seen = set()
            for session in sessions:
                sid = session.get('session_id') if isinstance(session, dict) else None
                if not isinstance(sid, str) or not sid or sid in seen:
                    raise ValueError('invalid shop identity')
                seen.add(sid)
                name = str(session.get('display_name') or sid)
                platform = str(session.get('platform') or '')
                entries.append((sid, f'{name} · {platform}' if platform else name))
            label_counts = Counter(label for _, label in entries)
            suffix_counts = Counter((label, sid[-6:]) for sid, label in entries)
            entries = [(sid, f'{label} · {sid if suffix_counts[(label, sid[-6:])] > 1 else sid[-6:]}')
                       if label_counts[label] > 1 else (sid, label) for sid, label in entries]
        except Exception:
            self.shop_filter.setToolTip('店铺列表读取失败，保留上次选择；请稍后重试。')
            return False
        current = self.shop_filter.currentData()
        current_label = self.shop_filter.currentText()
        if current and current not in seen:
            suffix = '（当前列表未找到）'
            label = current_label if current_label.endswith(suffix) else current_label + suffix
            entries.append((current, label))
        desired = [(None, '全部店铺')] + entries
        existing = [(self.shop_filter.itemData(i), self.shop_filter.itemText(i))
                    for i in range(self.shop_filter.count())]
        if desired == existing:
            self.shop_filter.setToolTip(self.shop_filter.accessibleDescription())
            return True
        if self.shop_filter.view().isVisible():
            self.shop_filter.setToolTip('店铺列表有更新，关闭后将在下次刷新时更新。')
            return False
        previous_signal_state = self.shop_filter.blockSignals(True)
        try:
            self.shop_filter.clear()
            self.shop_filter.addItem("全部店铺", None)
            for sid, label in entries:
                self.shop_filter.addItem(label, sid)
            idx = self.shop_filter.findData(current) if current else 0
            self.shop_filter.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.shop_filter.blockSignals(previous_signal_state)
        self.shop_filter.setToolTip(self.shop_filter.accessibleDescription())
        return True

    def _enter_selected_reception(self):
        self.reception_note.hide()
        session_id = self.shop_filter.currentData()
        if session_id is None:
            self.enter_reception.emit()
            return
        try:
            sessions = self._reception.registry.list_sessions()
            if not isinstance(sessions, (list, tuple)) or any(
                    not isinstance(row, dict) or not isinstance(row.get("session_id"), str)
                    or not row["session_id"] for row in sessions):
                raise ValueError("invalid shop list")
            matches = [row for row in sessions if row["session_id"] == session_id]
        except Exception:
            self.reception_note.setText("无法核对店铺，请稍后重试。")
            self.reception_note.show()
            return
        if len(matches) != 1:
            self.reception_note.setText("当前店铺已不可用，请重新选择店铺。")
            self.reception_note.show()
            return
        self.open_shop.emit(session_id)

    def _reset_history_scope(self):
        self.reception_note.hide()
        shop_signals = self.shop_filter.blockSignals(True)
        phase_signals = self.phase_filter.blockSignals(True)
        try:
            self.shop_filter.setCurrentIndex(self.shop_filter.findData(None))
            self.phase_filter.setCurrentIndex(0)
        finally:
            self.shop_filter.blockSignals(shop_signals)
            self.phase_filter.blockSignals(phase_signals)
        self._refresh_chart_rank()

    def _refresh_chart_rank(self):
        """在同一日期范围内刷新收发趋势与店铺消息排行（回执账本口径）。"""
        selected = self.shop_filter.currentData()
        phase = self.phase_filter.currentText()
        scoped = selected is not None or bool(phase and phase != '全部客服')
        reset_button = getattr(self, 'reset_history_scope_button', None)
        if reset_button is not None:
            reset_button.setVisible(scoped)
        if self.trend_range == "custom":
            day = self._custom_history_date
            start = datetime.combine(day, clock_time.min).timestamp()
            end = min(datetime.combine(day + timedelta(days=1), clock_time.min).timestamp(), time.time() + 1)
        else:
            start, end = _day_range(self.trend_range)
        if scoped:
            # 回执账本的 shop_id 是店铺标识而非会话 id，跨源匹配未核验前
            # 不提供店铺/客服筛选（fail-closed，不把错误数据当筛选结果）。
            self.trend_chart.set_series([], "收发统计暂不支持按店铺或客服筛选，已展示全部店铺口径")
            self._refresh_rank()
            return
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            if self.trend_range == "week":
                stats = None
                points = []
                day0 = datetime.fromtimestamp(start).date()
                last = datetime.fromtimestamp(max(end - 1, start)).date()
                cursor = day0
                while cursor <= last:
                    day_start = datetime.combine(cursor, clock_time.min).timestamp()
                    day_end = min(day_start + 86400, end)
                    if day_end > day_start:
                        daily = _day_stats(root, day_start, day_end)
                        points.append((cursor.strftime("%m-%d"), int(daily["received"])))
                    cursor += timedelta(days=1)
            else:
                stats = _day_stats(root, start, end)
                points = [(f"{hour:02d}:00", int(stats["by_hour"][hour]))
                          for hour in range(24)]
        except Exception:
            self.trend_chart.set_series([], "收发统计读取失败，请检查数据文件。")
            self._refresh_rank(None, error="收发统计读取失败")
            return
        self.trend_chart.set_series(_trim_series(points), _NO_HISTORY_IN_RANGE)
        self._refresh_rank(stats)

    def _apply_history_date(self):
        self.history_date_picker.interpretText()
        self._custom_history_date = self.history_date_picker.date().toPyDate()
        self.trend_range = "custom"
        self._style_trend_range_buttons()
        self._refresh_chart_rank()

    def _on_trend_range(self, key):
        """OneDesk TimeRange 三档切换（今天/昨天/近7天）。"""
        changed = key != self.trend_range
        self.trend_range = key
        self._style_trend_range_buttons()
        if changed:
            self._refresh_chart_rank()

    def _style_trend_range_buttons(self):
        custom = self.trend_range == "custom"
        self.applied_history_date.setText(f"当前巡查日期：{self._custom_history_date:%Y-%m-%d}" if custom else "")
        self.applied_history_date.setVisible(custom)
        for key, button in self.trend_range_buttons:
            checked = key == self.trend_range
            button.setChecked(checked)
            button.setStyleSheet(
                "QPushButton { background:%s; color:%s; border:1px solid #C8DDF4;"
                " border-radius:6px; padding:2px 12px; font-size:12px; }"
                % ("#4265F5" if checked else "#F2F7FF",
                   "#FFFFFF" if checked else "#4265F5"))

    def _refresh_rank(self, stats=None, error=''):
        """按确认回复数降序显示前 8 个店铺（回执账本口径）。"""
        phase_selected = self.phase_filter.currentText()
        if (phase_selected and phase_selected != "全部客服") or self.shop_filter.currentData() is not None:
            error = "收发统计暂不支持按店铺或客服筛选，已展示全部店铺口径。"
        ranking = [] if error else list((stats or {}).get("by_shop") or [])[:8]
        message = error or (_NO_HISTORY_IN_RANGE if not ranking else "")
        signature = (message, tuple(ranking))
        if signature == getattr(self, "_rank_signature", None):
            return

        while self.rank_rows.count():
            item = self.rank_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        if message:
            empty = QLabel(message)
            empty.setWordWrap(True)
            if not error:
                empty.setStyleSheet("color:#9AA5B1;border:none;")
            self.rank_rows.addWidget(empty)
        for rank, (shop_id, received, replied) in enumerate(ranking, start=1):
            tooltip = (f"所选日期：收 {received} · 回（确认）{replied}"
                       "（回执账本稳定店铺标识）")
            row = _RankRow(rank, str(shop_id), replied, None,
                           caption="回复", tooltip=tooltip)
            self.rank_rows.addWidget(row)
        self._rank_signature = signature

    def _refresh_shops(self):
        try:
            sessions = self._reception.registry.list_sessions()
            if (not isinstance(sessions, (list, tuple)) or any(
                    not isinstance(row, dict) or type(row.get('identity_verified')) is not bool
                    or not isinstance(row.get('platform'), str) or not row['platform'] for row in sessions)):
                raise ValueError('invalid shop status')
            self.shop_total.set_value(len(sessions))
            self.shop_verified.set_value(sum(1 for s in sessions if s['identity_verified'] is True))
            # 接入平台 = 已添加店铺实际出现的平台种类，不是平台目录总数。
            self.platform_total.set_value(len({s.get("platform") for s in sessions}))
            self.refresh_note.setText("")
        except Exception:  # noqa: BLE001 - 页面需在数据源异常时仍可展示
            for card in (self.shop_total, self.shop_verified, self.platform_total):
                card.set_value('—')
            self.refresh_note.setText("店铺汇总读取失败，稍后自动重试。")

    def _refresh_learned_products(self):
        try:
            from sqlalchemy import case, func, select
            from core.di_container import container
            from database.knowledge_service import KnowledgeService
            from database.models import ProductKnowledge
            service = container.get(KnowledgeService)
            with service.get_session() as session:
                learned = case((ProductKnowledge.learn_status == "learned", ProductKnowledge.id))
                count, total = session.execute(select(
                    func.count(learned), func.count(ProductKnowledge.id)
                )).one()
            if type(count) is not int or type(total) is not int or not 0 <= count <= total:
                raise ValueError("invalid learned product count")
            self.learned_products.set_value(count)
            self.learned_products.set_subtitle(f"当前知识库 · 共 {total} 件")
        except Exception:
            self.learned_products.set_value("—")
            self.learned_products.set_subtitle("本地学习记录读取失败")

    def _refresh_power(self):
        """从 QuotaClient 服务端快照刷新算力卡；未登录/不可读时回退占位。"""
        if self._quota is None:
            return
        try:
            client = self._quota
            logged_in = client.logged_in()
            snapshot = client.snapshot() if logged_in else None
            if snapshot:
                limit = snapshot.get("daily_limit")
                used = snapshot.get("used_today")
                if type(limit) is int and type(used) is int and min(limit, used) >= 0:
                    self.power_remaining.set_value(max(0, limit - used))
                    self.power_remaining.set_subtitle(f"服务端计费 · 今日上限 {limit}")
                    self.power_used.set_value(f"{used} / {limit}")
                    self.power_used.set_subtitle("今日已用 / 上限")
                else:
                    self.power_remaining.set_value("—")
                    self.power_remaining.set_subtitle("服务端用量数据不完整")
                    self.power_used.set_value("—")
                    self.power_used.set_subtitle("")
                self.power_plan.set_value(snapshot.get("plan", "—"))
                self.power_plan.set_subtitle("店铺上限 %s" % snapshot.get("shop_limit", "—"))
            else:
                state = "本地模式" if not logged_in else "服务端暂不可读"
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
