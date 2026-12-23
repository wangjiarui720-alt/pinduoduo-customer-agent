"""数据概览：回执账本趋势、店铺收发排行、发送状态和算力。"""
from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from datetime import datetime, time as clock_time, timedelta
from html import escape
from pathlib import Path

from weakref import ref

from PyQt6 import sip
from PyQt6.QtCore import QDate, QEvent, Qt, QTimer, QPointF, QRectF, QSize, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF,
                         QKeySequence, QShortcut, QTextLayout, QTextOption, QWheelEvent)
from PyQt6.QtWidgets import (QApplication, QBoxLayout, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QGridLayout, QWidget, QSizePolicy, QComboBox, QDateEdit, QScrollArea)
from qfluentwidgets import BodyLabel, CaptionLabel, FluentIcon, PrimaryPushButton, Theme

from ui.reception_dashboard_operator_stats import operator_overview_stats, receipt_operator
from ui.reception_dashboard_response_stats import confirmation_response_stats
from ui.reception_status_reporter import reception_status_category

_ROOT = Path(__file__).resolve().parents[1]
_WATCHDOG_PATH = _ROOT / "runtime" / "unreplied_watchdog.jsonl"
_NO_HISTORY_IN_RANGE = "所选日期暂无可显示的回执记录"
_RECEIPT_LEDGER_MISSING = "回执账本尚未建立"
_RECEIPT_LEDGER_ERROR = "收发统计读取失败"
_UNSUPPORTED_SCOPE = "当前筛选暂无可用统计。可选择已核验的拼多多或飞鸽店铺。"
_SHOP_BINDING_UNVERIFIED = "当前筛选的店铺绑定待核验，请重新选择店铺。"
_OPERATOR_BINDING_UNVERIFIED = "当前筛选的客服账号待核验，请重新选择客服。"
_ALL_OPERATORS = "全部客服"
_SHOP_BINDING_ROLE = Qt.ItemDataRole.UserRole + 1
_RECEIPT_PLATFORMS = {"pinduoduo": "拼多多", "douyin": "飞鸽"}
_TREND_SCOPE = "按小时或按天显示本地回执或发送尝试关联的买家消息。"
_RANK_INITIAL_ROWS = 8


class _WrappingLabel(QLabel):
    """Display complete labels and numbers even when they have no spaces."""

    def __init__(self, text, *, preferred_width=False):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred if preferred_width else QSizePolicy.Policy.Ignored)
        self.setSizePolicy(policy)

    def minimumSizeHint(self):
        return QSize(0, self.fontMetrics().height())

    def _layout_text(self, width):
        layout = QTextLayout(self.text(), self.font(), self)
        options = QTextOption()
        options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(options)
        layout.beginLayout()
        line = layout.createLine()
        height = 0
        while line.isValid():
            line.setLineWidth(max(1, width))
            line.setPosition(QPointF(0, height))
            height += line.height()
            line = layout.createLine()
        layout.endLayout()
        return layout, math.ceil(height)

    def heightForWidth(self, width):
        return max(self.fontMetrics().height(), self._layout_text(width)[1])

    def paintEvent(self, _event):
        layout, _height = self._layout_text(self.width())
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        layout.draw(painter, QPointF())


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
        self.value_label = _WrappingLabel("—")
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
            freshness = row.get('snapshot_state') if isinstance(row, dict) else None
            if (type(ts) not in (int, float) or not math.isfinite(ts) or not 0 < ts < 253402300800
                    or 'candidates' not in row
                    or count is not None and (type(count) is not int or count < 0)
                    or not isinstance(alias, str) or not alias
                    or 'snapshot_state' in row and freshness not in
                       ('fresh', 'stale', 'unverified', 'clock_unverified')
                    or freshness in ('stale', 'unverified', 'clock_unverified') and count is not None):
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
    buckets: dict[int, int | None] = {}
    for row in rows:
        hour = int(row["ts"]) // 3600 * 3600
        count = row['candidates']
        if count is None:
            buckets[hour] = None
        elif hour not in buckets:
            buckets[hour] = count
        elif buckets[hour] is not None:
            buckets[hour] += count
    series = []
    hours = sorted(buckets)
    if show_gaps and window is not None:
        hours = range(hours[0], hours[-1] + 3600, 3600)
    for hour in hours:
        label = time.strftime("%m-%d %H:00", time.localtime(hour))
        series.append((label, buckets.get(hour)))
    return series


def _day_stats(root: str, start_ts: float, end_ts: float, *, shop_id=None, operator=None):
    """按日期与已核验的店铺或客服范围读取本地统计。"""
    from core.reception_dashboard_stats import overview_message_stats
    if operator is None:
        stats = overview_message_stats(root, start_ts, end_ts, shop=shop_id)
    else:
        if shop_id is not None and operator[:2] != shop_id:
            raise ValueError("operator outside shop scope")
        stats = operator_overview_stats(root, start_ts, end_ts, operator=operator)
    if stats["source"] == "missing":
        raise FileNotFoundError("receipt ledger missing")
    if stats["source"] != "ready":
        raise ValueError("receipt ledger unavailable")
    return stats


def _read_dashboard_sessions(registry):
    try:
        sessions = registry.list_sessions()
    except Exception:
        return None
    return sessions if isinstance(sessions, (list, tuple)) else None


def _verified_receipt_shop(session):
    if not isinstance(session, dict) or session.get("identity_verified") is not True:
        return None
    platform, shop_id = session.get("platform"), session.get("shop_id")
    if (isinstance(platform, str) and platform in _RECEIPT_PLATFORMS
            and isinstance(shop_id, str) and shop_id.strip()):
        return platform, shop_id
    return None


def _shop_option_binding(session):
    """Capture the account that was shown when a selector option was issued."""
    return (session["session_id"], session.get("platform"), session.get("shop_id"),
            session.get("user_id"), session.get("identity_verified") is True)


def _shop_selection_verified(dashboard, session_id):
    if session_id is None:
        return True
    binding = dashboard.shop_filter.currentData(_SHOP_BINDING_ROLE)
    return (isinstance(binding, tuple) and binding == getattr(dashboard, "_selected_shop_binding", None)
            and binding == getattr(dashboard, "_shop_option_bindings", {}).get(session_id))


def _selected_history_operator(dashboard, shop_id):
    if dashboard.phase_filter.currentText() in ("", _ALL_OPERATORS):
        return None, ""
    operator = dashboard.phase_filter.currentData()
    if (type(operator) is not tuple or operator not in getattr(dashboard, "_operator_labels", {})
            or (shop_id is not None and operator[:2] != shop_id)):
        return None, _OPERATOR_BINDING_UNVERIFIED
    return operator, ""


def _trim_series(points):
    """去掉单日趋势首尾的零值小时，保留中间空档。"""
    indexes = [i for i, (_, value) in enumerate(points) if value]
    if not indexes:
        return []
    return points[indexes[0]:indexes[-1] + 1]


def _day_range(key):
    """返回以本地日历日为起点的半开统计窗口。"""
    now = time.time()
    today = datetime.fromtimestamp(math.floor(now)).date()
    days_back = {"today": 0, "yesterday": 1, "week": 6}[key]
    start = datetime.combine(today - timedelta(days=days_back), clock_time.min).timestamp()
    # 查询使用 created_at < end，包含当前时点所需的最小上界。
    end = (datetime.combine(today, clock_time.min).timestamp() if key == "yesterday"
           else math.nextafter(now, math.inf))
    return start, end


def _history_interval(range_key, custom_day):
    if range_key != "custom":
        return _day_range(range_key)
    try:
        start = datetime.combine(custom_day, clock_time.min).timestamp()
        next_midnight = datetime.combine(custom_day + timedelta(days=1), clock_time.min).timestamp()
    except OSError:
        # Windows mktime can reject local midnights near the Unix epoch.
        day = QDate(custom_day.year, custom_day.month, custom_day.day)
        start = day.startOfDay().toSecsSinceEpoch()
        next_midnight = day.addDays(1).startOfDay().toSecsSinceEpoch()
    return max(0.0, start), min(next_midnight, math.nextafter(time.time(), math.inf))


def _shop_ranking(*, rows=None):
    """按巡查历史聚合各店待回复峰值，返回 [(alias, peak), ...] 按峰值降序。"""
    if rows is None:
        rows, _ = _read_watchdog_history()
    peak: dict[str, int] = {}
    for row in rows:
        if row['candidates'] is None:
            continue
        peak[row["alias"]] = max(peak.get(row["alias"], 0), row['candidates'])
    return sorted(peak.items(), key=lambda item: item[1], reverse=True)


class _LineChart(QFrame):
    """买家消息趋势折线图。"""

    def __init__(self, object_name, parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._points: list[tuple[str, int | None]] = []
        self._empty_message = _NO_HISTORY_IN_RANGE
        self._selected_index = 0
        self._axis_font = QFont("Microsoft YaHei UI", 8)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName("买家消息趋势")
        self.setAccessibleDescription(self._empty_message)
        self.setMouseTracking(True)
        self.setMinimumHeight(300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet(
            "QFrame#%s { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }" % object_name
        )

    def set_series(self, points, empty_message=_NO_HISTORY_IN_RANGE):
        points = list(points)
        if points == self._points and empty_message == self._empty_message:
            return
        selected_label = self._points[self._selected_index][0] if self._points else None
        self._points = points
        self._empty_message = empty_message
        self.setToolTip("")
        index = next((i for i, (label, _) in enumerate(points) if label == selected_label), 0)
        self._select_point(index)

    def _point_text(self, index, separator=" "):
        label, value = self._points[index]
        detail = "该时段无回执记录" if value is None else f"买家消息 {value} 条"
        return f"{label}{separator}{detail}"

    def _select_point(self, index):
        self._selected_index = index
        description = (f"{self._point_text(index)}。用左右方向键查看数据。"
                       if self._points else self._empty_message)
        self.setAccessibleDescription(description)
        self.update()

    def keyPressEvent(self, event):
        if self._points:
            last = len(self._points) - 1
            destinations = {
                Qt.Key.Key_Left: max(0, self._selected_index - 1),
                Qt.Key.Key_Right: min(last, self._selected_index + 1),
                Qt.Key.Key_Home: 0,
                Qt.Key.Key_End: last,
            }
            index = destinations.get(event.key())
            if index is not None:
                self._select_point(index)
                event.accept()
                return
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def _axis_ticks(self):
        maximum = max((value for _, value in self._points if value is not None), default=0) or 1
        return (0, maximum // 2, maximum) if maximum > 1 else (0, maximum)

    def _plot_area(self):
        metrics = QFontMetrics(self._axis_font, self)
        label_width = max(metrics.horizontalAdvance(str(tick)) for tick in self._axis_ticks())
        right_margin = 44
        left_margin = max(52, min(label_width + 14, self.width() - right_margin - 64))
        bottom_margin = max(32, metrics.height() + 12)
        return QRectF(left_margin, 44, max(self.width() - left_margin - right_margin, 10),
                      max(self.height() - 44 - bottom_margin, 10))

    def _time_axis_labels(self, area, metrics):
        """Keep the first and last labels ahead of the optional middle label."""
        if not self._points:
            return []
        margin = 8
        gap = 8
        last = len(self._points) - 1
        available = max(0, self.width() - 2 * margin)
        if not available:
            return []

        def label_at(index):
            text = metrics.elidedText(self._points[index][0], Qt.TextElideMode.ElideRight, available)
            width = min(metrics.horizontalAdvance(text) + 2, available)
            center = area.left() + area.width() * index / last if last else area.center().x()
            left = max(margin, min(center - width / 2, self.width() - margin - width))
            return text, QRectF(left, area.bottom() + 6, width, metrics.height())

        first_label = label_at(0)
        if not last:
            return [first_label]
        last_label = label_at(last)
        first_rect, last_rect = first_label[1], last_label[1]
        if first_rect.right() + gap > last_rect.left():
            if first_rect.width() + last_rect.width() + gap > available:
                return [first_label]
            first_rect.moveLeft(max(margin, last_rect.left() - gap - first_rect.width()))
            last_rect.moveLeft(max(last_rect.left(), first_rect.right() + gap))
        if last > 1:
            middle_label = label_at(len(self._points) // 2)
            if (first_rect.right() + gap <= middle_label[1].left()
                    and middle_label[1].right() + gap <= last_rect.left()):
                return [first_label, middle_label, last_label]
        return [first_label, last_label]

    def mouseMoveEvent(self, event):
        """悬停数据点时显示日期或时间及消息数。"""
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
        self.setToolTip(self._point_text(idx, "\n"))
        super().mouseMoveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.hasFocus():
            painter.setPen(QPen(QColor("#4265F5"), 2))
            painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 7, 7)
        title_font = painter.font()
        title_font.setPointSize(10)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#142235"))
        title = (self._point_text(self._selected_index)
                 if self.hasFocus() and self._points else "消息数（条）")
        painter.drawText(self.rect().adjusted(16, 10, -16, 0),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop |
                         Qt.TextFlag.TextWordWrap, title)
        if not self._points:
            painter.setFont(QFont("Microsoft YaHei UI", 9))
            painter.setPen(QColor("#596A7E"))
            painter.drawText(self.rect().adjusted(16, 42, -16, -16),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                             self._empty_message)
            return
        area = self._plot_area()
        ticks = self._axis_ticks()
        max_v = ticks[-1]
        axis_pen = QPen(QColor("#D7E3F0"), 1)
        painter.setFont(self._axis_font)
        metrics = painter.fontMetrics()
        label_width = int(area.left()) - 10
        for tick in ticks:
            y = area.bottom() - area.height() * tick / max_v
            painter.setPen(axis_pen)
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.setPen(QColor("#596A7E"))
            label = metrics.elidedText(str(tick), Qt.TextElideMode.ElideRight, label_width)
            painter.drawText(QRectF(6, y - 8, label_width, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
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
        if self.hasFocus():
            x = area.left() + step_x * self._selected_index if n > 1 else area.center().x()
            painter.setPen(QPen(QColor("#4265F5"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        painter.setPen(QColor("#9AA5B1"))
        for label, rect in self._time_axis_labels(area, metrics):
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)


class _RankIdentityLabel(QLabel):
    """Keep the ranking row compact and retain the whole identity on hover."""

    def __init__(self, name):
        super().__init__(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setToolTip(name)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        area = self.contentsRect()
        label = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, area.width())
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)


class _RankRow(QFrame):
    """店铺排名及回执账本收、回计数。"""

    _ROW_SPACING = 10

    def __init__(self, rank, name, received, replied, on_click, parent=None, *, compact=False):
        super().__init__(parent)
        self.setObjectName("dashboardRankRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor if on_click else Qt.CursorShape.ArrowCursor)
        style = "QFrame#dashboardRankRow { background:#FDFEFF; border-radius:6px; }"
        if on_click:
            style += "QFrame#dashboardRankRow:hover, QFrame#dashboardRankRow:focus { background:#DCEBFF; }"
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setAccessibleName(f"筛选 {name}")
            self.setAccessibleDescription(f"收 {received}，回 {replied}。按回车或空格查看本店趋势。")
        self.setStyleSheet(style)
        row_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        row_layout.setContentsMargins(12, 8, 12, 8)
        identity = QHBoxLayout()
        identity.setSpacing(self._ROW_SPACING)
        row_layout.addLayout(identity, 1)
        badge = self._badge = QLabel(str(rank))
        badge.setFixedSize(22, 22)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet("background:%s;color:#FFFFFF;border-radius:11px;font-size:12px;font-weight:700;"
                            % ("#4265F5" if rank <= 3 else "#9AA5B1"))
        identity.addWidget(badge)
        name_label = self._name_label = _RankIdentityLabel(name)
        name_label.setStyleSheet("font-size:13px;color:#142235;border:none;font-weight:600;")
        identity.addWidget(name_label, 1)
        received_label = _WrappingLabel(f"收 {received}", preferred_width=True)
        received_label.setStyleSheet("font-size:13px;color:#66758A;border:none;font-weight:500;")
        received_label.setToolTip("回执账本中出现的买家消息数")
        replied_label = _WrappingLabel(f"回 {replied}", preferred_width=True)
        replied_label.setStyleSheet("font-size:13px;color:#4265F5;border:none;font-weight:700;")
        replied_label.setToolTip("平台已确认有答复的买家消息数，发送方可能未知")
        counts = self._counts_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._count_labels = (received_label, replied_label)
        for label in self._count_labels:
            counts.addWidget(label)
        row_layout.addLayout(counts)
        self._on_click = on_click
        self.set_compact(compact)

    def set_compact(self, compact):
        self._compact = compact
        self._arrange_contents()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_contents()

    def _arrange_contents(self):
        layout = self.layout()
        margins = layout.contentsMargins()
        name_space = self._name_label.fontMetrics().horizontalAdvance("店铺名称")
        count_space = sum(label.fontMetrics().horizontalAdvance(label.text()) for label in self._count_labels)
        needed = (margins.left() + margins.right() + self._badge.width()
                  + 3 * self._ROW_SPACING + name_space + count_space)
        compact = self._compact or self.width() < needed
        direction = (QBoxLayout.Direction.TopToBottom if compact
                     else QBoxLayout.Direction.LeftToRight)
        layout.setDirection(direction)
        layout.setSpacing(4 if compact else self._ROW_SPACING)
        self._counts_layout.setDirection(direction)
        self._counts_layout.setSpacing(2 if compact else self._ROW_SPACING)
        # Stacked counts span the content width. Give each label its own
        # wrapped height so the vertical layout cannot clip a long number.
        content_width = max(1, self.width() - margins.left() - margins.right())
        for label in self._count_labels:
            height = label.heightForWidth(content_width) if compact else 0
            if label.minimumHeight() != height:
                label.setMinimumHeight(height)
        # The parent may still give this row its previous horizontal height.
        # Reserve space for the current wrapping before the next layout pass.
        minimum_height = max(0, layout.minimumHeightForWidth(self.width()))
        if self.minimumHeight() != minimum_height:
            self.setMinimumHeight(minimum_height)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._on_click is not None:
            self._on_click()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self._on_click is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self._on_click()
            event.accept()
            return
        super().keyPressEvent(event)


class _TrendPanel(QFrame):
    def event(self, event):
        handled = super().event(event)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            layout = self.layout()
            if layout is not None:
                # A wrapped coverage note can grow after the grid has chosen its row height.
                minimum = layout.totalHeightForWidth(self.width())
                if minimum >= 0 and self.minimumHeight() != minimum:
                    self.setMinimumHeight(minimum)
        return handled


class ReceptionDashboard(QFrame):
    """数据概览首页。"""

    enter_reception = pyqtSignal()
    open_shop = pyqtSignal(str)
    open_pending_reviews = pyqtSignal()
    open_scoped_reconciliation = pyqtSignal(object)
    open_reception_attention = pyqtSignal()
    open_confirmed_replies = pyqtSignal(object)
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

        title = QLabel("数据概览")
        title.setStyleSheet("font-size:20px;font-weight:700;color:#142235;")
        root.addWidget(title)

        # 汇总指标卡（OneDesk SummaryMetrics）
        cards = QGridLayout()
        self._metric_grid = cards
        cards.setSpacing(12)
        self.shop_total = _MetricCard("店铺总数", "metricShopTotal")
        self.shop_total.setToolTip("店铺总数来自本机已添加的记录。数据概览显示当前客户端的运行状态，网络诊断显示带时间的快照。消息送达请查平台回执。")
        self.shop_attention_button = QPushButton("核对店铺")
        self.shop_attention_button.setObjectName("dashboardReceptionAttention")
        self.shop_attention_button.setAccessibleName("查看接待待核对的店铺")
        self.shop_attention_button.setToolTip("在店铺管理查看等待登录、接待受阻或状态待核对的店铺。")
        self.shop_attention_button.clicked.connect(self.open_reception_attention)
        self.shop_attention_button.hide()
        self.shop_total.layout().insertWidget(3, self.shop_attention_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.shop_verified = _MetricCard("已记录身份", "metricShopVerified")
        self.shop_verified.setToolTip("仅统计已保存身份绑定，不表示当前平台已登录或自动接待运行中。")
        self.shop_verified.set_subtitle("本地身份记录 · 平台在线待核验")
        self.platform_total = _MetricCard("已添加平台", "metricPlatformTotal")
        self.platform_total.setToolTip("统计已添加店铺所属的平台，不表示平台接待已接通。")
        cards.addWidget(self.shop_total, 0, 0)
        cards.addWidget(self.shop_verified, 0, 1)
        cards.addWidget(self.platform_total, 0, 2)
        self.learned_products = _MetricCard("已学习商品", "metricLearnedProducts")
        self.learned_products.setToolTip(
            "显示本地知识库的当前累计数量，切换统计日期时此卡片口径保持为全部日期。"
            "同一商品在不同店铺分别计数。"
        )
        cards.addWidget(self.learned_products, 0, 3)
        self._reply_grid = QGridLayout()
        self._reply_grid.setSpacing(12)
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
        # 累计汇总由本地回执账本提供。
        self.total_replied = _MetricCard("累计已确认答复", "metricTotalReplied")
        self.total_replied.setToolTip("累计统计回执账本中已确认有答复的买家消息，发送方可能未知。")
        self.total_received = _MetricCard("买家消息数", "metricTotalReceived")
        self.total_received.setToolTip("回执账本中出现过的买家消息总数；漏回且未生成回执的消息不计入，为下界口径。")
        self.ai_avg_latency = _MetricCard("平均确认耗时", "metricAiAvgLatency")
        self.ai_avg_latency.setToolTip("统计有完整时间的本机自动发送，从首次收到买家消息到平台确认出站。"
                                      "包含排队、回复准备和回执用时，也包含符合条件的兜底回复。")

        self.review_button = QPushButton("查看待对账")
        self.review_button.setToolTip("打开学习工作台的待对账页，查看当前账本记录。")
        self.review_button.clicked.connect(self.open_pending_reviews)
        self.scoped_review_button = QPushButton("按筛选查待对账")
        self.scoped_review_button.setToolTip("沿用概览的日期、店铺及客服，按账本更新时间查询发送记录。")
        self.scoped_review_button.clicked.connect(self._open_scoped_reconciliation)
        self.review_action_note = CaptionLabel("")
        self.review_action_note.setWordWrap(True)
        self.review_action_note.hide()

        # 算力指标卡（OneDesk PowerMetrics，数据来自 QuotaClient 服务端快照）
        section_title = QLabel("算力概览")
        section_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
        self.power_status = QLabel()
        self.power_status.setWordWrap(True)
        self.power_status.setStyleSheet("font-size:12px;color:#66758A;border:none;")
        self.power_status.hide()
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

        # 已核验的店铺身份可关联本地账本，接待导航仍按会话身份定位。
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
        shop_help = "已核验的拼多多和飞鸽店铺可筛选趋势和排行，也可直接进入接待。"
        self.shop_filter.setToolTip(shop_help)
        self.shop_filter.setAccessibleDescription(shop_help)
        self.shop_filter.setMinimumWidth(120)
        self.shop_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.shop_filter.addItem("全部店铺", None)
        self._selected_shop_binding = None
        self._shop_selection_revision = 0
        self.shop_filter.currentIndexChanged.connect(self._shop_selection_changed)
        self.shop_filter.activated.connect(self._confirm_shop_selection)
        filter_layout.addWidget(self.shop_filter, 0, 1)
        agent_label = QLabel("客服")
        filter_layout.addWidget(agent_label, 1, 0)
        self.phase_filter = QComboBox()
        self.phase_filter.setObjectName("dashboardPhaseFilter")
        self.phase_filter.setAccessibleName("客服")
        agent_label.setBuddy(self.phase_filter)
        self.phase_filter.setMinimumWidth(120)
        self.phase_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        phase_help = "按客服账号筛选趋势和排行，统计来自该账号的本地接待账本。"
        self.phase_filter.setToolTip(phase_help)
        self.phase_filter.setAccessibleDescription(phase_help)
        self.phase_filter.addItem(_ALL_OPERATORS, None)
        self._operator_labels = {}
        self.phase_filter.setEnabled(False)
        self.phase_filter.currentIndexChanged.connect(self._refresh_chart_rank)
        filter_layout.addWidget(self.phase_filter, 1, 1)
        self.shop_binding_notice = QLabel(_SHOP_BINDING_UNVERIFIED)
        self.shop_binding_notice.setObjectName("dashboardShopBindingNotice")
        self.shop_binding_notice.setWordWrap(True)
        self.shop_binding_notice.setStyleSheet("color:#8C5018;font-size:12px;")
        self.shop_binding_notice.hide()
        filter_layout.addWidget(self.shop_binding_notice, 2, 0, 1, 4)
        filter_layout.setColumnStretch(1, 1)
        self._dashboard_filters = (filter_layout, agent_label)
        root.addWidget(filter_bar)
        scope_note = QLabel("数据汇总覆盖全部店铺。累计答复和买家消息按账本全部日期统计。"
                            "近 24 小时发送统计按账本更新时间计算。"
                            "店铺、客服和日期筛选适用于趋势及排行。")
        scope_note.setObjectName("dashboardSummaryScope")
        scope_note.setWordWrap(True)
        scope_note.setStyleSheet("color:#66758A;font-size:12px;")

        date_bar = QHBoxLayout()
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
        self.reset_history_scope_button = QPushButton("重置店铺和客服")
        self.reset_history_scope_button.setObjectName("dashboardResetHistoryScope")
        self.reset_history_scope_button.setMinimumHeight(32)
        self.reset_history_scope_button.setToolTip("恢复全部店铺和全部客服，保留当前统计日期。")
        self.reset_history_scope_button.setAccessibleDescription(self.reset_history_scope_button.toolTip())
        self.reset_history_scope_button.setStyleSheet("""
            QPushButton#dashboardResetHistoryScope {
                background:#FFFFFF; color:#142235; border:1px solid #D5E1EE;
                border-radius:8px; padding:0 12px;
            }
            QPushButton#dashboardResetHistoryScope:hover { background:#EDF4FF; }
            QPushButton#dashboardResetHistoryScope:focus { border-color:#4265F5; }
        """)
        self.reset_history_scope_button.clicked.connect(self._reset_history_scope)
        self.reset_history_scope_button.hide()
        calendar_bar = QGridLayout()
        calendar_label = QLabel("指定日期")
        calendar_label.setObjectName("dashboardHistoryDateLabel")
        self.history_date_picker = QDateEdit(QDate.currentDate(), self)
        self.history_date_picker.setObjectName("dashboardHistoryDate")
        self.history_date_picker.setAccessibleName("指定统计日期")
        filter_arrow = FluentIcon.ARROW_DOWN.path(Theme.LIGHT)
        filter_style = f"""
            QDateEdit, QComboBox {{
                background:#FFFFFF; color:#142235; border:1px solid #D5E1EE;
                border-radius:8px; padding:0 24px 0 8px;
            }}
            QDateEdit:focus, QComboBox:focus {{ border-color:#4265F5; }}
            QComboBox:disabled {{ color:#66758A; background:#F2F5F9; }}
            QDateEdit::drop-down, QComboBox::drop-down {{
                width:23px; border:0; background:transparent;
            }}
            QDateEdit::down-arrow, QComboBox::down-arrow {{
                image:url({filter_arrow}); width:10px; height:10px;
            }}
        """
        for control in (self.shop_filter, self.phase_filter, self.history_date_picker):
            control.setMinimumHeight(32)
            control.setStyleSheet(filter_style)
        self.history_date_picker.setCalendarPopup(True)
        self.history_date_picker.setDisplayFormat("yyyy-MM-dd")
        self.history_date_picker.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.history_date_picker.setMinimumWidth(120)
        first_day = datetime.fromtimestamp(0).date()
        self.history_date_picker.setMinimumDate(QDate(first_day.year, first_day.month, first_day.day))
        self.history_date_picker.setMaximumDate(QDate.currentDate())
        calendar_label.setBuddy(self.history_date_picker)
        self._wheel_scroll_controls = (
            self.shop_filter, self.phase_filter, self.history_date_picker, self.history_date_picker.lineEdit())
        for control in self._wheel_scroll_controls:
            control.installEventFilter(self)
        calendar_button = QPushButton("查看")
        calendar_button.setObjectName("dashboardApplyHistoryDate")
        calendar_button.setAccessibleName("查看指定统计日期")
        calendar_button.setMinimumHeight(32)
        calendar_button.setToolTip("应用日期框中的日期，刷新当日趋势和排行。")
        calendar_button.setAccessibleDescription(calendar_button.toolTip())
        calendar_button.setStyleSheet("""
            QPushButton#dashboardApplyHistoryDate {
                background:#EDF4FF; color:#284EAB; border:1px solid #B9CFF5;
                border-radius:8px; padding:0 12px;
            }
            QPushButton#dashboardApplyHistoryDate:hover { background:#E1EDFF; }
            QPushButton#dashboardApplyHistoryDate:focus { border-color:#4265F5; }
        """)
        calendar_button.clicked.connect(self._apply_history_date)
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.history_date_picker)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._apply_history_date)
        self._calendar_controls = (calendar_bar, calendar_label, self.history_date_picker, calendar_button)
        root.addLayout(calendar_bar)
        self.applied_history_date = QLabel()
        self.applied_history_date.setWordWrap(True)
        root.addWidget(self.applied_history_date)
        self._style_trend_range_buttons()
        root.addWidget(self.reset_history_scope_button, alignment=Qt.AlignmentFlag.AlignLeft)
        root.addWidget(section_title)
        root.addWidget(self.power_status)
        root.addLayout(power_cards)

        # 图表 + 消息排名（OneDesk Grid MinHeight=380 两列）
        chart_rank = QGridLayout()
        self._chart_grid = chart_rank
        chart_rank.setSpacing(12)
        # 趋势卡与右侧排行共用上方日期控件。
        trend_panel = _TrendPanel()
        self.trend_panel = trend_panel
        trend_panel.setObjectName("dashboardTrendPanel")
        trend_panel.setStyleSheet(
            "QFrame#dashboardTrendPanel { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }"
        )
        trend_wrap = QVBoxLayout(trend_panel)
        trend_wrap.setContentsMargins(16, 14, 16, 14)
        trend_wrap.setSpacing(8)
        trend_header = QHBoxLayout()
        trend_title = QLabel("买家消息趋势")
        trend_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
        trend_header.addWidget(trend_title)
        trend_header.addStretch(1)
        trend_wrap.addLayout(trend_header)
        trend_wrap.addLayout(date_bar)
        self.trend_note = trend_note = QLabel(_TREND_SCOPE)
        trend_note.setWordWrap(True)
        trend_note.setStyleSheet("font-size:12px;color:#66758A;border:none;")
        trend_wrap.addWidget(trend_note)
        self.trend_scope_note = _WrappingLabel("")
        self.trend_scope_note.setStyleSheet(trend_note.styleSheet())
        self.trend_scope_note.hide()
        trend_wrap.addWidget(self.trend_scope_note)
        self.trend_chart = _LineChart("dashboardTrendChart")
        trend_wrap.addWidget(self.trend_chart, 1)
        self.rank_panel = QFrame()
        self.rank_panel.setObjectName("dashboardRankPanel")
        self.rank_panel.setStyleSheet(
            "QFrame#dashboardRankPanel { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }"
        )
        rank_wrap = QVBoxLayout(self.rank_panel)
        rank_wrap.setContentsMargins(16, 14, 16, 14)
        rank_wrap.setSpacing(8)
        rank_title = QLabel("店铺消息排行榜")
        rank_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;border:none;")
        rank_wrap.addWidget(rank_title)
        self.rank_date_range = CaptionLabel("")
        self.rank_date_range.setObjectName("dashboardRankDateRange")
        self.rank_date_range.setWordWrap(True)
        self.rank_date_range.setStyleSheet("color:#66758A;border:none;")
        rank_wrap.addWidget(self.rank_date_range)
        self.rank_scope_note = _WrappingLabel("")
        self.rank_scope_note.setStyleSheet(trend_note.styleSheet())
        self.rank_scope_note.hide()
        rank_wrap.addWidget(self.rank_scope_note)
        rank_scope = QLabel("收为本地账本关联的买家消息数，回为平台已确认有答复的消息数，发送方可能未知。")
        rank_scope.setWordWrap(True)
        rank_scope.setStyleSheet("font-size:12px;color:#66758A;border:none;")
        rank_wrap.addWidget(rank_scope)
        self.confirmed_history_button = QPushButton("查看已确认发送")
        self.confirmed_history_button.setObjectName("dashboardConfirmedHistory")
        self.confirmed_history_button.setToolTip(
            "查看本机发送且已获得平台确认的记录。沿用当前店铺、客服及已应用的统计日期。")
        self.confirmed_history_button.setAccessibleDescription(self.confirmed_history_button.toolTip())
        self.confirmed_history_button.clicked.connect(self._open_confirmed_reply_history)
        rank_wrap.addWidget(self.confirmed_history_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.rank_more_button = QPushButton("展开全部")
        self.rank_more_button.setObjectName("dashboardRankMore")
        self.rank_more_button.setCheckable(True)
        self.rank_more_button.setAccessibleDescription("展开或收起所选日期的店铺排行榜")
        self.rank_more_button.toggled.connect(self._toggle_rank_rows)
        self.rank_more_button.hide()
        rank_wrap.addWidget(self.rank_more_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.rank_action_note = CaptionLabel("")
        self.rank_action_note.setWordWrap(True)
        self.rank_action_note.hide()
        rank_wrap.addWidget(self.rank_action_note)
        self.rank_rows = QVBoxLayout()
        self.rank_rows.setSpacing(6)
        rank_wrap.addLayout(self.rank_rows)
        rank_wrap.addStretch(1)
        chart_rank.addWidget(trend_panel, 0, 0)
        chart_rank.addWidget(self.rank_panel, 0, 1)
        chart_rank.setColumnStretch(0, 3)
        chart_rank.setColumnStretch(1, 2)
        root.addLayout(chart_rank)

        summary_title = QLabel("数据汇总")
        summary_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        root.addWidget(summary_title)
        root.addWidget(scope_note)
        root.addLayout(cards)
        root.addLayout(self._reply_grid)
        review_actions = QHBoxLayout()
        review_actions.addWidget(self.review_button)
        review_actions.addWidget(self.scoped_review_button)
        review_actions.addStretch()
        root.addLayout(review_actions)
        root.addWidget(self.review_action_note)
        self._dashboard_compact = None
        self._dashboard_narrow = None
        self._arrange_dashboard(self.width() < 800)
        self._arrange_narrow_controls(self.width() < 360)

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

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel and watched in self._wheel_scroll_controls:
            # The filters sit inside a scrollable page. The wheel belongs to
            # the page while the separate dropdowns and calendar keep native input.
            viewport = self.dashboard_scroll.viewport()
            page_event = QWheelEvent(
                viewport.mapFromGlobal(event.globalPosition()), event.globalPosition(),
                event.pixelDelta(), event.angleDelta(), event.buttons(), event.modifiers(),
                event.phase(), event.inverted(), device=event.pointingDevice())
            QApplication.sendEvent(viewport, page_event)
            event.accept()
            return True
        return super().eventFilter(watched, event)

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
            columns = 2 if compact else 4
            for column in range(len(cards)):
                grid.setColumnStretch(column, int(column < columns))
            if grid is self._reply_grid and compact:
                # 游标式布局：reply_confirm 跨整行后，后续卡从下一行起排
                # （索引公式会让第 6 张卡撞上被跨列占据的格子而被丢弃）。
                row = column = 0
                for card in cards:
                    if card in (self.reply_confirm, self.ai_avg_latency):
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
        self._arrange_power_cards()
        self._chart_grid.addWidget(self.trend_panel, 0, 0)
        self._chart_grid.addWidget(self.rank_panel, 1 if compact else 0, 0 if compact else 1)
        self.rank_panel.setSizePolicy(QSizePolicy.Policy.Preferred,
                                      QSizePolicy.Policy.Maximum if compact else QSizePolicy.Policy.Preferred)
        self._chart_grid.setColumnStretch(0, 1 if compact else 3)
        self._chart_grid.setColumnStretch(1, 0 if compact else 2)

    def _arrange_power_cards(self):
        columns = 1 if self._dashboard_narrow else (2 if self._dashboard_compact else 3)
        for column in range(3):
            self._power_grid.setColumnStretch(column, int(column < columns))
        for index, card in enumerate((self.power_remaining, self.power_used, self.power_plan)):
            span = 2 if columns == 2 and card is self.power_plan else 1
            self._power_grid.addWidget(card, index // columns, index % columns, 1, span)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_dashboard_filters'):
            layout, label = self._dashboard_filters
            stacked = event.size().width() < 560
            margin = 16 if stacked else 24
            self._dashboard_body_layout.setContentsMargins(margin, 20, margin, 20)
            row, column = (1, 0) if stacked else (0, 2)
            if layout.itemAtPosition(row, column) is None:
                layout.addWidget(label, row, column)
                layout.addWidget(self.phase_filter, row, column + 1)
                layout.setColumnStretch(3, int(not stacked))
        if hasattr(self, '_dashboard_compact'):
            self._arrange_dashboard(event.size().width() < 800)
            self._arrange_narrow_controls(event.size().width() < 360)

    def _arrange_narrow_controls(self, narrow):
        if self._dashboard_narrow == narrow:
            return
        self._dashboard_narrow = narrow
        self._arrange_power_cards()
        calendar, label, picker, button = self._calendar_controls
        if narrow:
            calendar.addWidget(label, 0, 0, 1, 3)
            calendar.addWidget(picker, 1, 0)
            calendar.addWidget(button, 1, 1)
        else:
            calendar.addWidget(label, 0, 0)
            calendar.addWidget(picker, 0, 1)
            calendar.addWidget(button, 0, 2)
        calendar.setColumnStretch(2, int(narrow))
        calendar.setColumnStretch(3, int(not narrow))
        for index in range(self.rank_rows.count()):
            row = self.rank_rows.itemAt(index).widget()
            if isinstance(row, _RankRow):
                row.set_compact(narrow)

    def refresh(self):
        """刷新店铺汇总、算力卡、筛选下拉、消息趋势与排行。"""
        today = QDate.currentDate()
        if self.history_date_picker.maximumDate() != today:
            self.history_date_picker.setMaximumDate(today)
        sessions = _read_dashboard_sessions(self._reception.registry)
        self._refresh_shops(sessions)
        self._refresh_learned_products()
        self._refresh_power()
        self._refresh_shop_filter(sessions)
        self._refresh_operator_filter()
        self._refresh_chart_rank()
        self._refresh_reply_stats()

    def _refresh_reply_stats(self):
        """近 24h 回复发送统计（reception_messages 账本，OneDesk DataOverview）。"""
        try:
            from core.reception_dashboard_stats import confirm_rate, reply_send_stats
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            stats = reply_send_stats(root)
            source = stats.get("source")
            if source == "missing":
                for card in (self.reply_sent, self.reply_pending, self.reply_failed,
                             self.reply_confirm, self.reply_unverified):
                    card.set_value("—")
                    card.set_subtitle("全部店铺 · 发送账本尚未建立")
                return
            if source not in ("ready", None):
                raise ValueError("reply ledger unavailable")
            counts = tuple(stats[key] for key in ("sent", "pending", "failed", "total"))
            if any(type(count) is not int or count < 0 for count in counts) or sum(counts[:3]) != counts[3]:
                raise ValueError("invalid reply stats")
            unverified = stats.get("unverified")
            has_unverified_count = type(unverified) is int and unverified >= 0
            if has_unverified_count:
                self.reply_unverified.set_value(unverified)
                self.reply_unverified.set_subtitle(
                    "全部店铺 · 等待平台确认" if unverified else "全部店铺 · 暂无待核验发送"
                )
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
                if source == "ready" and stats["total"] == 0 and unverified == 0:
                    for card in (self.reply_sent, self.reply_pending, self.reply_failed):
                        card.set_subtitle("全部店铺 · 近 24 小时暂无发送账本记录")
                if sample:
                    confirmation_note = f"{stats['sent']} / {sample} 条 · 不含待核验、待处理记录"
                else:
                    confirmation_note = "暂无已处理样本"
                    waiting = []
                    if stats["pending"]:
                        waiting.append(f"{stats['pending']} 条待处理")
                    if has_unverified_count and unverified:
                        waiting.append(f"{unverified} 条待核验")
                    if waiting:
                        confirmation_note += " · " + "、".join(waiting)
                self.reply_confirm.set_subtitle("全部店铺 · " + confirmation_note)
        except Exception:
            for card in (self.reply_sent, self.reply_pending, self.reply_failed, self.reply_confirm,
                         self.reply_unverified):
                card.set_value("—")
                card.set_subtitle("全部店铺 · 数据读取失败")
        finally:
            self._refresh_totals()

    def _refresh_totals(self):
        """从本地账本聚合累计收发和本机响应时长。"""
        cards = (self.total_replied, self.total_received)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        before = math.nextafter(time.time(), math.inf)
        try:
            totals = _day_stats(root, 0.0, before)
            replied, received = totals["replied"], totals["received"]
        except FileNotFoundError:
            for card in cards:
                card.set_value("—")
                card.set_subtitle(_RECEIPT_LEDGER_MISSING)
        except Exception:
            for card in cards:
                card.set_value("—")
                card.set_subtitle(_RECEIPT_LEDGER_ERROR)
        else:
            platforms = totals.get("platforms", _RECEIPT_PLATFORMS)
            coverage = "、".join(_RECEIPT_PLATFORMS[value] for value in platforms)
            self.total_replied.set_value(replied)
            self.total_replied.set_subtitle(f"{coverage}账本 · 发送方可能未知")
            self.total_received.set_value(received)
            self.total_received.set_subtitle(f"{coverage}账本 · 已记录的消息")

        latency = "—"
        try:
            timing = confirmation_response_stats(root, before)
            if timing["source"] == "missing":
                detail = "响应时长账本尚未建立"
            elif timing["source"] == "ready":
                avg = timing["average_seconds"]
                if avg is not None:
                    latency = f"{avg:.1f}秒" if avg < 60 else f"{avg / 60:.1f}分"
                coverage = ["累计确认样本"]
                for name, label in _RECEIPT_PLATFORMS.items():
                    count = timing["samples_by_platform"].get(name)
                    if count is None:
                        suffix = "读取失败" if name in timing.get("unreadable_platforms", ()) else "账本未建立"
                    else:
                        suffix = f" {count} 条" if count else "暂无样本"
                    coverage.append(label + suffix)
                detail = " · ".join(coverage)
            else:
                detail = "响应时长读取失败"
        except Exception:
            latency = "—"
            detail = "响应时长读取失败"
        self.ai_avg_latency.set_value(latency)
        self.ai_avg_latency.set_subtitle(detail)

    def _refresh_shop_filter(self, sessions):
        """Use session identity, not display names, and preserve the chosen scope."""
        try:
            if sessions is None:
                raise ValueError('invalid shop list')
            entries = []
            seen = set()
            receipt_names = {}
            receipt_shop_ids = {}
            bindings = {}
            for session in sessions:
                sid = session.get('session_id') if isinstance(session, dict) else None
                if not isinstance(sid, str) or not sid or sid in seen:
                    raise ValueError('invalid shop identity')
                seen.add(sid)
                name = str(session.get('display_name') or sid)
                platform = str(session.get('platform') or '')
                platform_label = _RECEIPT_PLATFORMS.get(platform, platform)
                binding = bindings[sid] = _shop_option_binding(session)
                entries.append((sid, f'{name} · {platform_label}' if platform_label else name, binding))
                display_name = session.get('display_name')
                shop = _verified_receipt_shop(session)
                if shop is not None:
                    receipt_shop_ids[sid] = shop
                    if isinstance(display_name, str) and display_name.strip():
                        receipt_names.setdefault(shop, set()).add(display_name)
            label_counts = Counter(label for _, label, _ in entries)
            suffix_counts = Counter((label, sid[-6:]) for sid, label, _ in entries)
            entries = [(sid, f'{label} · {sid if suffix_counts[(label, sid[-6:])] > 1 else sid[-6:]}', binding)
                       if label_counts[label] > 1 else (sid, label, binding)
                       for sid, label, binding in entries]
        except Exception:
            self._receipt_shop_names = {}
            self._receipt_shop_ids = {}
            self._shop_option_bindings = {}
            self._operator_labels = {}
            self.shop_filter.setToolTip('店铺列表读取失败，保留上次选择；请稍后重试。')
            return False
        self._receipt_shop_ids = receipt_shop_ids
        self._receipt_shop_names = {shop_id: next(iter(names)) for shop_id, names in receipt_names.items()
                                    if len(names) == 1}
        self._shop_option_bindings = bindings
        labels = {}
        for binding in bindings.values():
            identity = receipt_operator(*binding[1:4]) if binding[-1] else None
            if identity is not None:
                platform, shop_id, operator_id = identity
                name = self._receipt_shop_names.get(identity[:2], f"店铺 {shop_id[-6:]}")
                labels[identity] = f"客服 {operator_id[-6:]} · {name} · {_RECEIPT_PLATFORMS[platform]}"
        counts = Counter(labels.values())
        self._operator_labels = {key: f"{label}（{key[1]} / {key[2]}）" if counts[label] > 1 else label
                                 for key, label in labels.items()}
        current = self.shop_filter.currentData()
        current_label = self.shop_filter.currentText()
        if current and current not in seen:
            suffix = '（当前列表未找到）'
            label = current_label if current_label.endswith(suffix) else current_label + suffix
            entries.append((current, label, self.shop_filter.currentData(_SHOP_BINDING_ROLE)))
        desired = [(None, '全部店铺', None)] + entries
        existing = [(self.shop_filter.itemData(i), self.shop_filter.itemText(i),
                     self.shop_filter.itemData(i, _SHOP_BINDING_ROLE))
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
            for sid, label, binding in entries:
                self.shop_filter.addItem(label, sid)
                self.shop_filter.setItemData(self.shop_filter.count() - 1, binding, _SHOP_BINDING_ROLE)
            idx = self.shop_filter.findData(current) if current else 0
            self.shop_filter.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.shop_filter.blockSignals(previous_signal_state)
        self.shop_filter.setToolTip(self.shop_filter.accessibleDescription())
        return True

    def _refresh_operator_filter(self, *, shop_changed=False):
        combo = self.phase_filter
        session_id = self.shop_filter.currentData()
        shop = getattr(self, "_receipt_shop_ids", {}).get(session_id)
        if not _shop_selection_verified(self, session_id):
            shop = None
        selected = combo.currentData()
        if shop_changed and shop is not None and selected is not None and selected[:2] != shop:
            selected = None
        options = {key: label for key, label in self._operator_labels.items()
                   if session_id is None or key[:2] == shop}
        entries = [(None, _ALL_OPERATORS)] + sorted(options.items(), key=lambda entry: (entry[1], entry[0]))
        if selected is not None and selected not in options:
            label = combo.currentText().removesuffix("（待核验）")
            entries.append((selected, f"{label}（待核验）"))
        if entries != [(combo.itemData(i), combo.itemText(i)) for i in range(combo.count())]:
            if combo.view().isVisible():
                return
            blocked = combo.blockSignals(True)
            try:
                combo.clear()
                for key, label in entries:
                    combo.addItem(label, key)
                combo.setCurrentIndex(next(i for i, (key, _) in enumerate(entries) if key == selected))
            finally:
                combo.blockSignals(blocked)
        combo.setEnabled(bool(options) or selected is not None)

    def _shop_selection_changed(self, index):
        self._shop_selection_revision += 1
        self._selected_shop_binding = self.shop_filter.itemData(index, _SHOP_BINDING_ROLE)
        self._refresh_operator_filter(shop_changed=True)
        self._refresh_chart_rank()

    def _confirm_shop_selection(self, index):
        # Choosing the same row after a rebind emits activated without an index change.
        if (index == self.shop_filter.currentIndex()
                and self.shop_filter.itemData(index, _SHOP_BINDING_ROLE) != self._selected_shop_binding):
            self.reception_note.hide()
            self._shop_selection_changed(index)

    def _enter_selected_reception(self):
        self.reception_note.hide()
        session_id = self.shop_filter.currentData()
        operator_value = self.phase_filter.currentData()
        shop = getattr(self, "_receipt_shop_ids", {}).get(session_id)
        operator, operator_error = _selected_history_operator(self, shop)
        if operator_error:
            self.reception_note.setText(operator_error)
            self.reception_note.show()
            return
        if session_id is None and operator is None:
            self.enter_reception.emit()
            return
        selected_binding = self._selected_shop_binding
        revision = self._shop_selection_revision
        registry = self._reception.registry
        sessions = _read_dashboard_sessions(registry)
        if (revision != self._shop_selection_revision or self.shop_filter.currentData() != session_id
                or self.phase_filter.currentData() != operator_value
                or self._reception.registry is not registry):
            return
        if sessions is None or any(not isinstance(row, dict) or not isinstance(row.get("session_id"), str)
                                   or not row["session_id"] for row in sessions):
            self.reception_note.setText("无法核对店铺，请稍后重试。")
            self.reception_note.show()
            return
        matches = [row for row in sessions if row["session_id"] == session_id]
        if session_id is not None and len(matches) != 1:
            self.reception_note.setText("当前店铺已不可用，请重新选择店铺。")
            self.reception_note.show()
            return
        if session_id is not None and (selected_binding != _shop_option_binding(matches[0])
                or selected_binding != self.shop_filter.currentData(_SHOP_BINDING_ROLE)):
            self._refresh_shop_filter(sessions)
            self._refresh_operator_filter()
            self._refresh_chart_rank()
            self.reception_note.setText(_SHOP_BINDING_UNVERIFIED)
            self.reception_note.show()
            return
        if operator is not None:
            targets = [row["session_id"] for row in sessions if _verified_receipt_shop(row) == operator[:2]
                       and row.get("user_id") == operator[2]]
            if session_id not in targets:
                if len(targets) != 1 or sum(row["session_id"] == targets[0] for row in sessions) != 1:
                    self.reception_note.setText(_OPERATOR_BINDING_UNVERIFIED)
                    self.reception_note.show()
                    return
                session_id = targets[0]
        self.open_shop.emit(session_id)

    def _reset_history_scope(self):
        self.reception_note.hide()
        shop_signals = self.shop_filter.blockSignals(True)
        phase_signals = self.phase_filter.blockSignals(True)
        try:
            self.shop_filter.setCurrentIndex(self.shop_filter.findData(None))
            self._selected_shop_binding = None
            self._shop_selection_revision += 1
            self.phase_filter.setCurrentIndex(0)
        finally:
            self.shop_filter.blockSignals(shop_signals)
            self.phase_filter.blockSignals(phase_signals)
        self._refresh_operator_filter()
        self._refresh_chart_rank()

    def _open_confirmed_reply_history(self):
        scope = self._dashboard_reply_scope(self.rank_action_note)
        if scope is not None:
            self.open_confirmed_replies.emit(scope)

    def focus_history_shortcut(self, *, reconciliation=False):
        button = self.scoped_review_button if reconciliation else self.confirmed_history_button
        self._focus_dashboard_button(button)

    def focus_pending_review_shortcut(self):
        self._focus_dashboard_button(self.review_button)

    def _focus_dashboard_button(self, button):
        if button.isVisible() and button.isEnabled():
            self.dashboard_scroll.ensureWidgetVisible(button, 0, 0)
            button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _open_scoped_reconciliation(self):
        scope = self._dashboard_reply_scope(self.review_action_note)
        if scope is not None:
            self.open_scoped_reconciliation.emit(scope)

    def _dashboard_reply_scope(self, note):
        from ui.reply_quality_history import ConfirmedReplyScope

        note.hide()
        session_id = self.shop_filter.currentData()
        shop = self._receipt_shop_ids.get(session_id)
        operator, operator_error = _selected_history_operator(self, shop)
        if self.shop_filter.currentIndex() < 0 or not _shop_selection_verified(self, session_id):
            error = _SHOP_BINDING_UNVERIFIED
        elif session_id is not None and shop is None:
            error = _UNSUPPORTED_SCOPE
        elif self.phase_filter.currentIndex() < 0:
            error = _OPERATOR_BINDING_UNVERIFIED
        else:
            error = operator_error
        if error:
            note.setText(error)
            note.show()
            return

        shop_label = self.shop_filter.currentText() if shop is not None else ""
        operator_label = f"客服 {operator[2][-6:]}" if operator else ""
        if session_id is not None or operator is not None:
            registry = self._reception.registry
            epoch = self._history_refresh_epoch
            binding = self._selected_shop_binding
            sessions = _read_dashboard_sessions(registry)
            if (self._history_refresh_epoch != epoch or self._reception.registry is not registry
                    or self.shop_filter.currentData() != session_id
                    or _selected_history_operator(self, shop) != (operator, "")
                    or not _shop_selection_verified(self, session_id)):
                return
            if sessions is None:
                note.setText("无法核对当前店铺与客服，请稍后重试。")
                note.show()
                return
            rows = [row for row in sessions if isinstance(row, dict)]
            if session_id is not None:
                matches = [row for row in rows if row.get("session_id") == session_id]
                if len(matches) != 1 or _shop_option_binding(matches[0]) != binding:
                    note.setText(_SHOP_BINDING_UNVERIFIED)
                    note.show()
                    return
            if operator is not None:
                matches = [row for row in rows if _verified_receipt_shop(row) == operator[:2]
                           and row.get("user_id") == operator[2]]
                if not matches:
                    note.setText(_OPERATOR_BINDING_UNVERIFIED)
                    note.show()
                    return
                shop = operator[:2]
                if not shop_label:
                    name = str(matches[0].get("display_name") or shop[1])
                    shop_label = f"{name} · {_RECEIPT_PLATFORMS[shop[0]]}"
        custom_day = self._custom_history_date if self.trend_range == "custom" else None
        window_key = (self._history_refresh_epoch, self.trend_range, custom_day)
        applied = getattr(self, "_applied_history_window", None)
        if applied is not None and applied[0] == window_key:
            _, (start, end), error = applied
            if error:
                note.setText(f"{error}。请刷新看板后重试。")
                note.show()
                return
        else:
            start, end = _history_interval(self.trend_range, custom_day)
        try:
            scope = ConfirmedReplyScope(start, end, shop, operator[2] if operator else None,
                                        shop_label, operator_label)
        except ValueError:
            note.setText("统计范围无法核对，请重新选择店铺、客服或日期。")
            note.show()
            return
        return scope

    def _refresh_chart_rank(self):
        """在同一日期范围内刷新买家消息趋势与店铺排行。"""
        epoch = self._history_refresh_epoch = getattr(self, "_history_refresh_epoch", 0) + 1
        selected = self.shop_filter.currentData()
        phase = self.phase_filter.currentText()
        agent_selected = bool(phase and phase != _ALL_OPERATORS)
        shop_id = getattr(self, '_receipt_shop_ids', {}).get(selected)
        operator, operator_error = _selected_history_operator(self, shop_id)
        range_key = self.trend_range
        custom_day = self._custom_history_date if range_key == "custom" else None
        start, end = _history_interval(range_key, custom_day)
        first_day = datetime.fromtimestamp(start).date()
        last_day = first_day
        period = first_day.isoformat()
        if range_key == "week":
            # Use the last included whole second so the exclusive upper bound
            # can't round forward across midnight when converted to a datetime.
            last_second = math.floor(math.nextafter(end, -math.inf))
            last_day = datetime.fromtimestamp(last_second).date()
            period = f"{period} 至 {last_day.isoformat()}"
        scope = {'shop_id': shop_id} if shop_id is not None else {}
        if operator is not None:
            scope = {"shop_id": operator[:2], "operator": operator}
        stats = None
        points = []
        error = ""
        if not _shop_selection_verified(self, selected):
            error = _SHOP_BINDING_UNVERIFIED
        elif operator_error:
            error = operator_error
        elif selected is not None and shop_id is None:
            error = _UNSUPPORTED_SCOPE
        else:
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            try:
                stats = _day_stats(root, start, end, **scope)
                if range_key == "week":
                    counts = stats["by_day"]
                    day = first_day
                    while day <= last_day:
                        points.append((day.strftime("%m-%d"), int(counts.get(day.isoformat(), 0))))
                        day += timedelta(days=1)
                else:
                    points = [(f"{hour:02d}:00", int(stats["by_hour"][hour])) for hour in range(24)]
            except FileNotFoundError:
                error = _RECEIPT_LEDGER_MISSING
            except Exception:
                error = _RECEIPT_LEDGER_ERROR

        if (self._history_refresh_epoch != epoch or self.shop_filter.currentData() != selected
                or self.phase_filter.currentText() != phase or self.trend_range != range_key
                or (custom_day is not None and self._custom_history_date != custom_day)):
            return
        if not _shop_selection_verified(self, selected):
            error = _SHOP_BINDING_UNVERIFIED
        elif _selected_history_operator(self, shop_id) != (operator, operator_error):
            error = _OPERATOR_BINDING_UNVERIFIED

        binding_notice = getattr(self, "shop_binding_notice", None)
        if binding_notice is not None:
            binding_error = error in (_SHOP_BINDING_UNVERIFIED, _OPERATOR_BINDING_UNVERIFIED)
            if binding_error:
                binding_notice.setText(error)
            binding_notice.setVisible(binding_error)
        rank_action_note = getattr(self, "rank_action_note", None)
        if rank_action_note is not None:
            rank_action_note.hide()
        reset_button = getattr(self, 'reset_history_scope_button', None)
        if reset_button is not None:
            reset_button.setVisible(selected is not None or agent_selected)
        coverage_note = ""
        missing = (stats or {}).get("missing_platforms", ()) if not error else ()
        if missing:
            names = "、".join(_RECEIPT_PLATFORMS[platform] for platform in missing)
            coverage_note = f"{names}账本尚未建立。"
        unattributed = (stats or {}).get("unattributed", 0) if not error else 0
        if unattributed:
            coverage_note += f"另有 {unattributed} 条客服归属待核验。"
        scope_text = ""
        if not error:
            if operator is not None:
                scope_text = f"统计范围 {phase}"
            elif selected is not None:
                scope_text = f"统计范围 {self.shop_filter.currentText()}"
        for scope_note in (getattr(self, "trend_scope_note", None), getattr(self, "rank_scope_note", None)):
            if scope_note is not None:
                scope_note.setText(scope_text)
                scope_note.setVisible(bool(scope_text))
        rank_date_range = getattr(self, "rank_date_range", None)
        if rank_date_range is not None:
            rank_date_range.setText(f"统计日期 {period}" + (f"\n{coverage_note}" if coverage_note else ""))
        trend_note = getattr(self, "trend_note", None)
        if trend_note is not None:
            trend_lines = [f"统计日期 {period}"]
            if not error and stats is not None:
                received, replied = stats.get("received"), stats.get("replied")
                if type(received) is int and type(replied) is int and 0 <= replied <= received:
                    trend_lines.append(f"买家消息 {received:,} 条 · 已确认有答复 {replied:,} 条")
            trend_lines.append(_TREND_SCOPE + coverage_note)
            trend_note.setText("\n".join(trend_lines))
        chart_message = f"{error}，请检查数据文件。" if error == _RECEIPT_LEDGER_ERROR else error
        series = [] if error else _trim_series(points)
        if series and range_key == "week":
            series = points
        self.trend_chart.set_series(series, chart_message or _NO_HISTORY_IN_RANGE)
        if self._history_refresh_epoch != epoch:
            return
        self._applied_history_window = ((epoch, range_key, custom_day), (start, end), error)
        if error:
            self._refresh_rank(None, error=error, **scope)
        else:
            self._refresh_rank(stats, **scope)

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
        self.applied_history_date.setText(f"统计日期 {self._custom_history_date:%Y-%m-%d}" if custom else "")
        self.applied_history_date.setVisible(custom)
        for key, button in self.trend_range_buttons:
            checked = key == self.trend_range
            button.setChecked(checked)
            button.setStyleSheet(
                "QPushButton { background:%s; color:%s; border:1px solid #C8DDF4;"
                " border-radius:6px; padding:2px 12px; font-size:12px; }"
                % ("#4265F5" if checked else "#F2F7FF",
                   "#FFFFFF" if checked else "#4265F5"))

    def _toggle_rank_rows(self, _expanded):
        """Reuse the result already shared by the trend and ranking."""
        if hasattr(self, "_rank_snapshot"):
            stats, error, shop_id, operator = self._rank_snapshot
            self._refresh_rank(stats, error, shop_id=shop_id, operator=operator)

    def _select_ranked_shop(self, shop, session_id, signature):
        def current():
            return (getattr(self, "_rank_signature", None) == signature
                    and self.shop_filter.currentData() is None and self.phase_filter.currentData() is None
                    and not self.shop_filter.view().isVisible())

        if not current():
            return
        sessions = _read_dashboard_sessions(self._reception.registry)
        if not current():
            return
        matches = [_shop_option_binding(row) for row in (sessions or ()) if _verified_receipt_shop(row) == shop
                   and isinstance(row.get("session_id"), str) and row["session_id"]]
        index = self.shop_filter.findData(session_id)
        if (index < 0 or matches != [self.shop_filter.itemData(index, _SHOP_BINDING_ROLE)]
                or self._receipt_shop_ids.get(session_id) != shop):
            self.rank_action_note.setText("店铺绑定待核验。刷新后可在店铺列表中选择账号。")
            self.rank_action_note.show()
            def reveal_binding_warning():
                if (not sip.isdeleted(self) and self._rank_signature == signature
                        and self.rank_action_note.isVisible()):
                    self.dashboard_scroll.ensureWidgetVisible(self.rank_action_note, 0, 8)

            QTimer.singleShot(0, reveal_binding_warning)
            return
        self.shop_filter.setCurrentIndex(index)
        self.shop_filter.setFocus(Qt.FocusReason.OtherFocusReason)

    def _refresh_rank(self, stats=None, error='', *, shop_id=None, operator=None):
        """Keep the full ranking available while showing a compact initial view."""
        selected = self.shop_filter.currentData()
        selected_shop = getattr(self, '_receipt_shop_ids', {}).get(selected)
        selected_operator, operator_error = _selected_history_operator(self, selected_shop)
        if not _shop_selection_verified(self, selected):
            error = _SHOP_BINDING_UNVERIFIED
        elif operator_error or operator != selected_operator:
            error = _OPERATOR_BINDING_UNVERIFIED
        elif selected is not None and (shop_id is None or selected_shop != shop_id):
            error = _UNSUPPORTED_SCOPE
        available = [] if error else (stats or {}).get("by_shop") or []
        ranking = [row for row in available if shop_id is None or row[0] == shop_id]
        self._rank_snapshot = stats, error, shop_id, operator
        more_button = getattr(self, "rank_more_button", None)
        expandable = len(ranking) > _RANK_INITIAL_ROWS
        expanded = more_button is not None and expandable and more_button.isChecked()
        if more_button is not None:
            more_button.setVisible(expandable)
            if expandable:
                more_button.setText(f"收起 · 共 {len(ranking)} 家" if expanded else f"展开全部 {len(ranking)} 家")
                visible_count = len(ranking) if expanded else _RANK_INITIAL_ROWS
                more_button.setAccessibleDescription(
                    f"当前显示 {visible_count} 家，共 {len(ranking)} 家。沿用所选统计日期。")
        message = error or (_NO_HISTORY_IN_RANGE if not ranking else "")
        shop_names = getattr(self, "_receipt_shop_names", {})
        names = [shop_names.get(shop, shop[1]) for shop, _, _ in ranking]
        name_counts = Counter(names)
        platform_name_counts = Counter((shop[0], name) for (shop, _, _), name in zip(ranking, names))
        suffix_counts = Counter((shop[0], name, shop[1][-6:]) for (shop, _, _), name in zip(ranking, names))
        select_shop = getattr(self, "_select_ranked_shop", None)
        session_ids = {}
        if selected is None and operator is None and callable(select_shop):
            for session_id, shop in getattr(self, "_receipt_shop_ids", {}).items():
                session_ids.setdefault(shop, []).append(session_id)
        rows = []
        for ((platform, sid), received, replied), name in zip(ranking, names):
            label = name
            if name_counts[name] > 1:
                label = f"{name} · {_RECEIPT_PLATFORMS[platform]}"
            if platform_name_counts[(platform, name)] > 1:
                suffix = sid[-6:]
                distinct_id = sid if suffix_counts[(platform, name, suffix)] > 1 else suffix
                label = f"编号 {distinct_id} · {label}"
            targets = session_ids.get((platform, sid), ())
            target = targets[0] if len(targets) == 1 and self.shop_filter.findData(targets[0]) >= 0 else None
            rows.append(((platform, sid), label, received, replied, target))
        if not expanded:
            rows = rows[:_RANK_INITIAL_ROWS]
        signature = (message, tuple(rows))
        if signature == getattr(self, "_rank_signature", None):
            return

        previous_focus = QApplication.focusWidget()
        focused_shop = None
        while self.rank_rows.count():
            item = self.rank_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                if widget is previous_focus:
                    focused_shop = getattr(widget, "_rank_shop", None)
                widget.hide()
                widget.deleteLater()
        if message:
            empty = QLabel(message)
            empty.setWordWrap(True)
            if not error:
                empty.setStyleSheet("color:#9AA5B1;border:none;")
            self.rank_rows.addWidget(empty)
        focus_target = None
        for rank, (shop, name, received, replied, target) in enumerate(rows, start=1):
            platform, sid = shop
            on_click = (lambda k=shop, s=target: select_shop(k, s, signature)) if target else None
            row = _RankRow(rank, name, received, replied, on_click,
                           compact=getattr(self, "_dashboard_narrow", False))
            row._rank_shop = shop
            details = _RECEIPT_PLATFORMS[platform]
            if name != sid:
                details += f" · 店铺 ID {escape(sid)}"
            if on_click:
                details += "<br>筛选本店趋势与排行"
            row._name_label.setToolTip(f"<p>{escape(name)}<br>{details}</p>")
            self.rank_rows.addWidget(row)
            if on_click and shop == focused_shop:
                focus_target = row
        self._rank_signature = signature
        if focused_shop is not None:
            if focus_target is not None:
                focus_target.show()
            target = focus_target or self.shop_filter
            target.setFocus(Qt.FocusReason.OtherFocusReason)
            self.dashboard_scroll.ensureWidgetVisible(target, 0, 8)

    def _refresh_shops(self, sessions):
        readiness = "接待状态待核验"
        attention = 0
        try:
            if (sessions is None or any(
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
        else:
            try:
                fleet = self._reception.fleet
                report = fleet.metadata()
                total, ready, reconnecting = (report[key] for key in ("total", "ready", "reconnecting"))
                stores = report["stores"]
                registered = {session.get("session_id") for session in sessions}
                if (report.get("phase") != "DISPOSED"
                        and all(type(count) is int for count in (total, ready, reconnecting))
                        and 0 <= ready <= total and 0 <= reconnecting <= total
                        and len(registered) == len(sessions)
                        and all(type(sid) is str and sid for sid in registered)
                        and isinstance(stores, dict) and len(stores) == total
                        and stores.keys() <= registered):
                    counts = Counter()
                    processing = 0
                    waiting_login = 0
                    receive_unverified = 0
                    receive_warning = getattr(self._reception, "_receive_display_warning", None)
                    account_states = getattr(self._reception, "account_states", {})
                    for session in sessions:
                        sid = session["session_id"]
                        if sid in stores:
                            state = stores[sid]
                        else:
                            try:
                                state = fleet.store_metadata(sid)
                            except Exception:
                                state = None
                        account_state = account_states.get(sid) if isinstance(account_states, dict) else None
                        category = reception_status_category(
                            state, session, receive_warning=receive_warning,
                            account_state=account_state,
                        )
                        counts[category] += 1
                        if (category == "attention" and account_state != "mismatch" and type(state) is dict
                                and state.get("phase") == "BLOCKED" and state.get("reason") == "LOGIN_REQUIRED"
                                and state.get("enabled") is False and state.get("ready") is False
                                and state.get("platform", session["platform"]) == session["platform"]):
                            waiting_login += 1
                        if (category == "attention" and account_state != "mismatch" and type(state) is dict
                                and state.get("reason") == "RECEIVE_RESULT_UNVERIFIED"
                                and state.get("platform", session["platform"]) == session["platform"]):
                            receive_unverified += 1
                        if (type(state) is dict and state.get("phase") == "RUNNING"
                                and state.get("enabled") is True
                                and (state.get("in_flight") is True or state.get("dispatch_pending") is True)):
                            processing += 1
                    if self._reception.fleet is fleet:
                        readiness = f"接待就绪 {counts['ready']} 店"
                        for category, label in (("preparing", "准备中"), ("reconnecting", "重连中"),
                                                ("off", "未接待"), ("attention", "待核对")):
                            if counts[category]:
                                readiness += f" · {label} {counts[category]} 店"
                        if waiting_login:
                            readiness += f"\n其中 {waiting_login} 店等待平台登录核验"
                        if receive_unverified:
                            readiness += f"\n其中 {receive_unverified} 店接收结果待核验"
                        if processing:
                            readiness += f"\n有接待任务处理中 {processing} 店"
                        attention = counts["attention"] + counts["reconnecting"]
            except Exception:
                # A fleet read can fail independently of the saved registration list.
                pass
        self.shop_total.set_subtitle(readiness)
        self.shop_attention_button.setText(f"核对 {attention} 家店铺" if attention else "核对店铺")
        self.shop_attention_button.setAccessibleName(
            f"查看 {attention} 家接待待核对的店铺" if attention else "查看接待待核对的店铺")
        self.shop_attention_button.setVisible(attention > 0)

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
            self.learned_products.set_subtitle(f"全部日期 · 知识库共 {total} 件")
        except Exception:
            self.learned_products.set_value("—")
            self.learned_products.set_subtitle("本地学习记录读取失败")

    def _refresh_power(self):
        """从 QuotaClient 服务端快照刷新算力卡；未登录/不可读时回退占位。"""
        state = "算力暂不可读"
        try:
            client = self._quota
            logged_in = client.logged_in() if client is not None else None
            snapshot = client.snapshot() if logged_in is True else None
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
                self.power_plan.set_value(snapshot.get("plan") or "—")
                shop_limit = snapshot.get("shop_limit")
                self.power_plan.set_subtitle(f"店铺上限 {shop_limit}" if shop_limit is not None else "")
                self.power_status.hide()
                for card in (self.power_remaining, self.power_used, self.power_plan):
                    card.show()
                return
            if logged_in is False:
                state = "本地模式"
            elif logged_in is True:
                state = "服务端暂不可读"
        except Exception:  # noqa: BLE001 - 算力快照异常回退占位
            pass
        for card in (self.power_remaining, self.power_used, self.power_plan):
            card.set_value("—")
            card.set_subtitle(state)
            card.hide()
        self.power_status.setText(state)
        self.power_status.show()
