# 自动回复主界面模块
from PyQt6.QtCore import Qt, QTimer, QDateTime, QRectF, QPointF, QSize, QSettings, QTime
from PyQt6.QtWidgets import (QFrame, QWidget, QMessageBox, QVBoxLayout, QDialog,
                             QHBoxLayout, QSpacerItem, QSizePolicy,
                             QTableWidget, QTableWidgetItem, QHeaderView,
                             QAbstractItemView, QTextEdit, QLabel, QScrollArea, QLineEdit, QGridLayout)
from PyQt6.QtWidgets import QToolButton
from PyQt6.QtGui import QFont, QColor, QPixmap, QPainter, QPen, QPainterPath, QLinearGradient, QRadialGradient, QConicalGradient, QIcon, QBrush
from qfluentwidgets import (CaptionLabel, BodyLabel, PushButton, PrimaryPushButton,
                            ScrollArea as FluentScrollArea, FluentIcon as FIF, InfoBar, InfoBarPosition)
from utils.logger_loguru import get_logger
from utils.transfer_target import build_transfer_candidates, normalize_cs_uid
from database.db_manager import db_manager
from .card import AutoReplyCard
from .manager import auto_reply_manager
from .threads import SetStatusThread
from Channel.pinduoduo.core.pdd_utils import get_pdd_heartbeat_status_all
from ui.theme import GlassPanel, StatusBadge, TOKENS, get_ui_asset


_REVIEW_COUNT_UNSET = object()


class _HorizontalStoreScrollArea(QScrollArea):
    """让单行店铺栏可用鼠标滚轮横向浏览。"""

    def wheelEvent(self, event):  # noqa: N802 - Qt API
        scrollbar = self.horizontalScrollBar()
        delta = event.angleDelta().x() or event.angleDelta().y()
        if delta and scrollbar.maximum() > 0:
            scrollbar.setValue(scrollbar.value() - delta)
            event.accept()
            return
        super().wheelEvent(event)


class _ReferenceTrend(QFrame):
    """轻量趋势图壳层，绘制本地消息数据的可读占位，不伪造平台统计。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(98)
        self.setObjectName("reference-trend")
        self.values = [0] * 7
        self.values_human = [0] * 7
        self.values_ai = [0] * 7

    def set_values(self, values, human=None, ai=None):
        values = [max(0, int(v or 0)) for v in list(values or [])[-7:]]
        self.values = ([0] * (7 - len(values)) + values) if values else [0] * 7
        h = [max(0, int(v or 0)) for v in list(human or [])[-7:]]
        self.values_human = ([0] * (7 - len(h)) + h) if h else [0] * 7
        a = [max(0, int(v or 0)) for v in list(ai or [])[-7:]]
        self.values_ai = ([0] * (7 - len(a)) + a) if a else [0] * 7
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        # 顶部留出图例空间，左侧留出 Y 轴空间
        legend_height = 20
        y_axis_width = 30
        rect = self.rect().adjusted(y_axis_width + 4, legend_height + 4, -8, -24)
        
        painter.setPen(QPen(QColor(215, 231, 247, 150), 1))
        for row in range(1, 4):
            y = rect.top() + rect.height() * row / 4
            painter.drawLine(rect.left(), int(y), rect.right(), int(y))
        for col in range(1, 7):
            x = rect.left() + rect.width() * col / 7
            painter.drawLine(int(x), rect.top(), int(x), rect.bottom())

        max_value = max(self.values + self.values_human + self.values_ai)
        if max_value <= 0:
            painter.setPen(QPen(QColor(124, 166, 211, 170), 1.5, Qt.PenStyle.DashLine))
            y = rect.center().y()
            painter.drawLine(rect.left(), y, rect.right(), y)
            painter.setPen(QColor("#66758A"))
            painter.drawText(rect.adjusted(0, 0, 0, -2), Qt.AlignmentFlag.AlignCenter, "等待真实消息")
            painter.end()
            return

        def draw_line(vals, color, width, fill_alpha=0):
            path = QPainterPath()
            for index, value in enumerate(vals):
                x = rect.left() + rect.width() * index / 6
                y = rect.bottom() - rect.height() * value / max_value
                if index == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            if fill_alpha > 0:
                # 折线下方渐变填充
                area = QPainterPath(path)
                area.lineTo(rect.right(), rect.bottom())
                area.lineTo(rect.left(), rect.bottom())
                area.closeSubpath()
                c = QColor(color)
                gradient = QLinearGradient(0, rect.top(), 0, rect.bottom())
                gradient.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), fill_alpha))
                gradient.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(gradient)
                painter.drawPath(area)
            painter.setPen(QPen(QColor(color), width))
            painter.drawPath(path)

        def draw_dots(vals, color):
            """在每个数据点上画圆点。"""
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            for index, value in enumerate(vals):
                if value <= 0:
                    continue
                x = rect.left() + rect.width() * index / 6
                y = rect.bottom() - rect.height() * value / max_value
                painter.drawEllipse(QPointF(x, y), 3, 3)

        draw_line(self.values_ai, "#7668E8", 1.6, 40)
        draw_line(self.values_human, "#23B8C6", 1.6, 35)
        draw_line(self.values, "#2C87F2", 2.2, 70)
        
        # 画数据点圆点
        draw_dots(self.values_ai, "#7668E8")
        draw_dots(self.values_human, "#23B8C6")
        draw_dots(self.values, "#2C87F2")
        
        # 在总消息线的每个数据点上方加上数值标签
        painter.setPen(QColor("#1A5DB4"))
        painter.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold))
        for index, value in enumerate(self.values):
            if value <= 0:
                continue
            x = rect.left() + rect.width() * index / 6
            y = rect.bottom() - rect.height() * value / max_value
            painter.drawText(int(x - 15), int(y - 16), 30, 14,
                           Qt.AlignmentFlag.AlignCenter, str(value))
        
        painter.setPen(QPen(QColor("#23B8C6"), 1.4))
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())
        
        # Y 轴刻度标签
        painter.setPen(QColor("#66758A"))
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        y_max = max_value
        for i in range(5):
            value = int(y_max * i / 4)
            y = rect.bottom() - rect.height() * i / 4
            painter.drawText(0, int(y - 7), y_axis_width - 6, 14,
                           Qt.AlignmentFlag.AlignRight, str(value))
        
        # X 轴日期标签（近7天 MM-DD）
        from datetime import datetime, timedelta
        painter.setPen(QColor("#66758A"))
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        today = datetime.now()
        for i in range(7):
            d = today - timedelta(days=6 - i)
            label = d.strftime("%m-%d")
            x = rect.left() + rect.width() * i / 6
            painter.drawText(int(x - 20), rect.bottom() + 6, 40, 16,
                           Qt.AlignmentFlag.AlignCenter, label)
        
        painter.end()


class _MetricIconBadge(QFrame):
    """KPI 右侧的实心徽章，避免 QFluent 线性图标在玻璃卡片上发黑。"""

    def __init__(self, kind: str, color: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.color = QColor(color)
        self.setFixedSize(46, 46)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        tint = QColor(self.color)
        tint.setAlpha(38)
        painter.setBrush(tint)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(rect)
        inner = rect.adjusted(4, 4, -4, -4)
        gradient = QLinearGradient(inner.topLeft(), inner.bottomRight())
        gradient.setColorAt(0.0, QColor(self.color).lighter(125))
        gradient.setColorAt(1.0, QColor(self.color).darker(105))
        painter.setBrush(gradient)
        painter.drawEllipse(inner)

        white = QColor(255, 255, 255, 245)
        painter.setBrush(white)
        painter.setPen(Qt.PenStyle.NoPen)
        cx, cy = inner.center().x(), inner.center().y()
        if self.kind in {"chat", "message"}:
            painter.drawRoundedRect(QRectF(cx - 10, cy - 8, 20, 15), 4, 4)
            tail = QPainterPath()
            tail.moveTo(cx - 4, cy + 6)
            tail.lineTo(cx - 8, cy + 11)
            tail.lineTo(cx + 1, cy + 7)
            tail.closeSubpath()
            painter.drawPath(tail)
            painter.setPen(QPen(QColor(self.color), 2))
            painter.drawPoint(int(cx - 5), int(cy - 1))
            painter.drawPoint(int(cx), int(cy - 1))
            painter.drawPoint(int(cx + 5), int(cy - 1))
        elif self.kind == "clock":
            painter.drawEllipse(QRectF(cx - 9, cy - 9, 18, 18))
            painter.setPen(QPen(QColor(self.color), 2))
            painter.drawLine(int(cx), int(cy), int(cx), int(cy - 6))
            painter.drawLine(int(cx), int(cy), int(cx + 5), int(cy + 3))
        elif self.kind == "robot":
            painter.drawRoundedRect(QRectF(cx - 10, cy - 7, 20, 15), 4, 4)
            painter.drawEllipse(QRectF(cx - 5, cy - 2, 3, 3))
            painter.drawEllipse(QRectF(cx + 2, cy - 2, 3, 3))
            painter.drawRect(QRectF(cx - 1, cy - 12, 2, 5))
            painter.drawEllipse(QRectF(cx - 2, cy - 14, 4, 4))
        elif self.kind == "order":
            painter.drawRoundedRect(QRectF(cx - 8, cy - 10, 16, 20), 2, 2)
            painter.setPen(QPen(QColor(self.color), 2))
            painter.drawLine(int(cx - 4), int(cy - 4), int(cx + 4), int(cy - 4))
            painter.drawLine(int(cx - 4), int(cy + 1), int(cx + 4), int(cy + 1))
        elif self.kind == "like":
            path = QPainterPath()
            path.moveTo(cx - 8, cy - 1)
            path.lineTo(cx - 2, cy - 1)
            path.lineTo(cx + 2, cy - 10)
            path.lineTo(cx + 6, cy - 8)
            path.lineTo(cx + 4, cy - 2)
            path.lineTo(cx + 10, cy - 2)
            path.lineTo(cx + 8, cy + 9)
            path.lineTo(cx - 8, cy + 9)
            path.closeSubpath()
            painter.drawPath(path)
        elif self.kind == "people":
            painter.drawEllipse(QRectF(cx - 4, cy - 9, 8, 8))
            painter.drawRoundedRect(QRectF(cx - 10, cy + 1, 20, 10), 5, 5)
        elif self.kind == "play":
            path = QPainterPath()
            path.moveTo(cx - 4, cy - 9)
            path.lineTo(cx + 9, cy)
            path.lineTo(cx - 4, cy + 9)
            path.closeSubpath()
            painter.drawPath(path)
        elif self.kind == "sync":
            painter.drawEllipse(QRectF(cx - 9, cy - 9, 18, 18))
            painter.setBrush(gradient)
            painter.drawEllipse(QRectF(cx - 4, cy - 4, 8, 8))
            painter.setBrush(white)
            painter.drawRect(QRectF(cx - 1, cy - 11, 3, 6))
        elif self.kind == "message_legacy":
            painter.drawRoundedRect(QRectF(cx - 10, cy - 8, 20, 15), 4, 4)
            tail = QPainterPath()
            tail.moveTo(cx - 4, cy + 6)
            tail.lineTo(cx - 8, cy + 11)
            tail.lineTo(cx + 1, cy + 7)
            tail.closeSubpath()
            painter.drawPath(tail)
            painter.setPen(QPen(QColor(self.color), 2))
            painter.drawPoint(int(cx - 5), int(cy - 1))
            painter.drawPoint(int(cx), int(cy - 1))
            painter.drawPoint(int(cx + 5), int(cy - 1))
        elif self.kind == "send":
            path = QPainterPath()
            path.moveTo(cx - 11, cy - 2)
            path.lineTo(cx + 11, cy - 9)
            path.lineTo(cx + 3, cy + 10)
            path.lineTo(cx - 1, cy + 2)
            path.closeSubpath()
            painter.drawPath(path)
        else:  # warning / attention
            path = QPainterPath()
            path.moveTo(cx, cy - 11)
            path.lineTo(cx + 11, cy + 9)
            path.lineTo(cx - 11, cy + 9)
            path.closeSubpath()
            painter.drawPath(path)
            painter.setPen(QPen(QColor(self.color), 2))
            painter.drawLine(int(cx), int(cy - 4), int(cx), int(cy + 3))
            painter.drawPoint(int(cx), int(cy + 6))
        painter.end()


class _ReferenceDonut(QFrame):
    """消息分类环形图，5 类渐变弧，中心显示总数。"""

    SEG_COLORS = ["#2D8CF0", "#23B8C6", "#7668E8", "#F5A623", "#B8C4D6"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(128, 126)
        self.values = [0] * 5

    def set_values(self, values):
        vals = [max(0, int(v or 0)) for v in list(values or [])[:5]]
        self.values = vals + [0] * (5 - len(vals))
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height()) - 22
        bounds = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        total = sum(self.values)
        if total:
            start = 90 * 16
            for value, color in zip(self.values, self.SEG_COLORS):
                if value <= 0:
                    continue
                span = int(-360 * 16 * value / total)
                c = QColor(color)
                gradient = QConicalGradient(bounds.center(), start / 16.0)
                gradient.setColorAt(0.0, c.lighter(120))
                gradient.setColorAt(1.0, c.darker(105))
                pen = QPen(QBrush(gradient), 16)
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                painter.setPen(pen)
                painter.drawArc(bounds, start, span)
                start += span
        else:
            painter.setPen(QPen(QColor(222, 235, 249), 16))
            painter.drawEllipse(bounds)
        painter.setPen(QColor("#142235"))
        painter.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.DemiBold))
        painter.drawText(bounds, Qt.AlignmentFlag.AlignCenter, "暂无数据" if not total else f"{total}")
        painter.end()


class AutoReplyUI(QFrame):
    """自动回复主界面"""

    def __init__(self, parent=None, *, automatic_restore=False):
        super().__init__(parent=parent)
        self.logger = get_logger()
        # Native platform reception is the default mode. Opening this view or
        # restoring an online account must not silently start the old sender.
        # Explicit start/stop buttons remain independent of this recovery flag.
        self._automatic_restore_enabled = bool(automatic_restore)
        self.accounts_data = []
        self._store_filter_mode = "all"
        self._loaded_once = False
        self._auto_reply_starting = False
        self._startup_initialization_pending = True
        self._last_health_alert_signature = None
        # 保留旧属性，兼容已有测试/外部调用方。
        self._startup_recovery_pending = False
        self._last_review_count = 0
        self._last_review_alert_at = 0.0
        self._review_alert_enabled = True
        self.setupUI()
        QTimer.singleShot(300, self._maybeLoadOnShow)

        self.stats_timer = QTimer()
        self.stats_timer.timeout.connect(lambda: self._refresh_ui_if_visible("stats"))
        self.stats_timer.start(5000)

        self.sync_timer = QTimer()
        self.sync_timer.timeout.connect(lambda: self._refresh_ui_if_visible("status"))
        self.sync_timer.start(10000)

        self.heartbeat_timer = QTimer(self)
        self.heartbeat_timer.timeout.connect(lambda: self._refresh_ui_if_visible("heartbeat"))
        self.heartbeat_timer.start(5000)
        QTimer.singleShot(1200, lambda: self._refresh_ui_if_visible("heartbeat"))

        # 低频只读健康巡检；不访问平台接口，不触发重试或发送。
        self.health_timer = QTimer(self)
        self.health_timer.timeout.connect(self._log_runtime_health_snapshot)
        self.health_timer.start(60000)

        # Only an explicitly selected legacy recovery mode may restart a
        # stopped account; native reception never arms this watchdog.
        self.auto_reply_watchdog = QTimer(self)
        self.auto_reply_watchdog.timeout.connect(self.start_all_silent)
        if self._automatic_restore_enabled:
            self.auto_reply_watchdog.start(180000)

        # 卡片和按钮共用 5 秒统计刷新，避免两条轮询显示不同的人工待办数。
        QTimer.singleShot(2000, lambda: self._refresh_ui_if_visible("review"))

    def closeEvent(self, event):
        """窗口关闭时清理定时器"""
        try:
            if hasattr(self, 'stats_timer'):
                self.stats_timer.stop()
            if hasattr(self, 'sync_timer'):
                self.sync_timer.stop()
            if hasattr(self, 'heartbeat_timer'):
                self.heartbeat_timer.stop()
            event.accept()
        except Exception as e:
            self.logger.error(f"清理定时器失败: {e}")
            event.accept()

    def showEvent(self, event):
        super().showEvent(event)
        loaded = self._loaded_once
        self._maybeLoadOnShow()
        # Initial account loading already refreshes statistics. Subsequent
        # navigation back to this page needs one immediate catch-up refresh.
        if loaded:
            self._refresh_ui_if_visible("stats")
        self._refresh_ui_if_visible("status")
        self._refresh_ui_if_visible("heartbeat")

    def _refresh_ui_if_visible(self, kind):
        """Gate only display polling; background workers and health stay live."""
        try:
            if self.isVisible() is not True:
                return False
        except (RuntimeError, AttributeError):
            return False
        callback = {"stats": self.updateStats, "status": self._sync_auto_reply_status,
                    "heartbeat": self._refresh_heartbeat_summary,
                    "review": self._refresh_manual_review_badge}.get(kind)
        if callback is None:
            return False
        callback()
        return True

    def _maybeLoadOnShow(self):
        if not self._loaded_once and self.isVisible():
            self._loaded_once = True
            self.loadAccountsFromDB()

    def setupUI(self):
        """设置主界面UI"""
        from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout, QToolButton
        # Keep the action toolbar fixed while putting the page body in a
        # transparent vertical scroller.  The dashboard contains a 190px store
        # card rail and an embedded log panel; without this outer scroller the
        # QVBoxLayout compresses the rail to a few pixels at 1280x720.
        shell_layout = QVBoxLayout(self)
        shell_layout.setContentsMargins(12, 8, 12, 0)
        shell_layout.setSpacing(8)
        self.shell_layout = shell_layout
        # 参考图首屏是“工具栏 → 横幅 → 指标 → 分析”连续节奏，
        # 收紧外围间距可以让 1366/1536 宽度下的首屏信息密度接近参考图。
        self.setStyleSheet("""
            QFrame#自动回复 { background: transparent; }
            QFrame#hero-banner {
                background: #DCEBFF;
                border: 1px solid #C6DDF7;
                border-radius: 16px;
            }
            QLabel#empty-title { color: #142235; font-size: 18px; font-weight:600; }
            QLabel#empty-copy { color: #667085; }
            QFrame#empty-state { background: #FFFFFF; border: 1px solid #E2E7EF; border-radius: 12px; }
            QLabel#section-title { color: #142235; font-size:14px; font-weight:600; }
            QLabel#section-caption { color: #66758A; font-size:12px; }
            QFrame#reference-panel { background: rgba(255,255,255,0.42); border: 1px solid rgba(214,231,248,0.68); border-radius: 14px; }
            QFrame#system-row { background: rgba(232, 245, 255, 0.28); border: 1px solid rgba(190, 218, 243, 0.58); border-radius: 8px; }
            QLabel#system-row-label { color: #66758A; font-size: 12px; }
            QLabel#system-row-value { color: #142235; font-size: 12px; font-weight:600; }
            QLabel#store-overview-title { color: #142235; font-size: 16px; font-weight: 700; }
            QLabel#metric-label { color: #66758A; font-size: 13px; }
            QLabel#metric-value { color: #142235; font-size: 22px; font-weight:700; }
            QLabel#greeting { color: #2E5A88; font-size: 13px; font-weight: 600; }
            QLabel#slogan { color: #66758A; font-size: 12px; }
            QLineEdit#hero-greeting-edit { color: #123B75; background: transparent; border: none; font-size: 26px; font-weight:700; padding: 0; }
            QLineEdit#hero-slogan-edit { color: #47749F; background: transparent; border: none; font-size: 14px; padding: 0; }
            QWidget#auto-toolbar { background: transparent; }
            QLabel#heartbeat-summary {
                color: #5E748D; background: rgba(255,255,255,0.60);
                border: 1px solid #D5E5F5; border-radius: 9px; padding: 5px 10px;
            }
            /* QFluentWidgets 自带状态层会覆盖普通 QPushButton QSS，这里显式定义实际类。 */
            PushButton, QPushButton {
                color: #1F5EA8; background: #EAF3FF;
                border: 1px solid #C8DDF4; border-radius: 9px; padding: 6px 12px;
            }
            PushButton:hover, QPushButton:hover {
                color: #164D8F; background: #DCEBFF; border-color: #6FA5E3;
            }
            PushButton:pressed, QPushButton:pressed { color: #123F77; background: #C7DEFA; border-color: #4F8ED4; }
            PrimaryPushButton {
                color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2675D8, stop:1 #216BD6); border: 1px solid #216BD6;
                border-radius: 9px; padding: 6px 10px 6px 30px; font-weight:600;
            }
            PrimaryPushButton:hover { color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #5AA2F8, stop:1 #2C78DE); border-color: #2C78DE; }
            PrimaryPushButton:pressed { color: #FFFFFF; background: #1D5EBE; border-color: #1D5EBE; }
            QFrame#reference-panel { border: 1px solid rgba(204,225,246,0.82); }
            QFrame#metric-card { background: rgba(255,255,255,0.42); border: 1px solid rgba(204,225,246,0.70); border-radius: 14px; }
            QLabel#metric-label { color: #66758A; font-size: 12px; font-weight: 500; }
            QLabel#metric-value { color: #142235; font-size:22px; font-weight:700; }
            QLabel#metric-state { color: #66758A; font-size:12px; }
        """)

        header_widget = self.createHeaderWidget()
        hero_widget = self.createHeroBanner()
        content_widget = self.createContentWidget()

        self.refresh_btn.clicked.connect(self.reloadAccounts)
        self.start_all_btn.clicked.connect(self.onStartAllAutoReply)
        self.stop_all_btn.clicked.connect(self.stopAllAutoReply)

        shell_layout.addWidget(header_widget, 0)

        self.body_scroll_area = FluentScrollArea(self)
        self.body_scroll_area.setObjectName("auto-body-scroll")
        self.body_scroll_area.setWidgetResizable(True)
        self.body_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.body_scroll_area.setStyleSheet("""
            ScrollArea#auto-body-scroll {
                border: none;
                background: transparent;
            }
            ScrollArea#auto-body-scroll QWidget#auto-body-content {
                background: transparent;
                border: none;
            }
        """)
        body_scrollbar = self.body_scroll_area.verticalScrollBar()
        body_scrollbar.setStyleSheet("""
            QScrollBar:vertical {
                width: 6px;
                background: rgba(255,255,255,0.12);
                border: none;
                margin: 4px 2px 4px 0;
            }
            QScrollBar::handle:vertical {
                min-height: 54px;
                background: rgba(52,126,215,0.30);
                border-radius: 3px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(52,126,215,0.48);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                height: 0px;
                background: transparent;
            }
        """)
        body_content = QWidget()
        body_content.setObjectName("auto-body-content")
        body_layout = QVBoxLayout(body_content)
        body_layout.setContentsMargins(0, 0, 0, 16)
        body_layout.setSpacing(8)
        body_layout.addWidget(hero_widget, 0)
        body_layout.addWidget(content_widget, 0)
        self.body_scroll_area.setWidget(body_content)
        self.body_content = body_content
        self.body_scroll_area.verticalScrollBar().rangeChanged.connect(
            lambda *_: QTimer.singleShot(0, self._fit_body_content_width)
        )
        QTimer.singleShot(0, self._fit_body_content_width)
        # set_log_panel() is called after this method by MainWindow.  Keep the
        # public attribute pointing at the scroll-body layout so its existing
        # addWidget call remains unchanged.
        self.main_layout = body_layout
        shell_layout.addWidget(self.body_scroll_area, 1)
        self.setObjectName("自动回复")

    def _fit_body_content_width(self):
        """Keep the vertical page body inside the available content width.

        The hero artwork has a large native pixmap size hint.  A fixed body
        width prevents that hint from making the outer scroll area wider than
        the 1280px window while preserving the inner horizontal store rail.
        """
        area = getattr(self, "body_scroll_area", None)
        body = getattr(self, "body_content", None)
        if area is None or body is None:
            return
        width = area.viewport().width()
        if width > 0 and body.width() != width:
            body.setFixedWidth(width)

    def createHeroBanner(self):
        """铺满横幅，并提供可编辑、按时间自动变化的问候语。"""
        hero = QFrame()
        hero.setObjectName("hero-banner")
        hero.setMinimumHeight(164)
        hero.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        hero_layout = QGridLayout(hero)
        hero_layout.setContentsMargins(0, 0, 0, 0)

        image = QLabel(hero)
        image.setObjectName("hero-art")
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setScaledContents(True)
        # 参考图为完整连续横幅，文案由底图统一呈现，避免覆盖层造成左右色块分割。
        pixmap = QPixmap(str(get_ui_asset("vutide_hero_reference.png")))
        if not pixmap.isNull():
            image.setPixmap(pixmap)
        else:
            image.setText("观潮 Vutide · 运行总览")
            image.setStyleSheet("color: #174D91; font-size: 18px; font-weight:600;")
        image.setMinimumHeight(162)
        image.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        image.setStyleSheet("background: transparent; border-radius: 16px;")
        hero_layout.addWidget(image, 0, 0)

        return hero

    @staticmethod
    def _time_greeting() -> str:
        hour = QTime.currentTime().hour()
        if hour < 6:
            return "夜深了，辛苦了。"
        if hour < 11:
            return "早上好，"
        if hour < 14:
            return "中午好，"
        if hour < 18:
            return "下午好，"
        return "晚上好，"

    def _refresh_hero_greeting(self):
        """仅在用户未自定义时更新问候语，避免覆盖编辑内容。"""
        edit = getattr(self, "hero_greeting_edit", None)
        if edit is not None and edit.text().strip() in {"", getattr(self, "_hero_auto_greeting", "")}:
            value = self._time_greeting()
            edit.setText(value)
            self._hero_auto_greeting = value

    def createHeaderWidget(self):
        """创建紧凑操作栏；欢迎语和品牌文案统一由参考横幅承载。"""
        from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout
        header_widget = QWidget()
        header_widget.setObjectName("auto-toolbar")
        header_widget.setFixedHeight(36)
        header_layout = QHBoxLayout(header_widget)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(12)

        self.stats_label = CaptionLabel("")
        self.running_stats_label = CaptionLabel("")
        self.running_stats_label.setStyleSheet("color: #4D6A59; font-weight: 600;")
        self.heartbeat_label = CaptionLabel("本地连接：检查中")
        self.heartbeat_label.setObjectName("heartbeat-summary")
        self.heartbeat_label.setStyleSheet("color: #687789;")

        title_area = QWidget()
        title_layout = QVBoxLayout(title_area)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(0)
        # 欢迎语、品牌和 KPI 由横幅与运行概览承载，操作栏不再复制这些文案。
        self.stats_label.hide()
        self.running_stats_label.hide()
        # Connection health remains available in the dashboard/system status;
        # keep this toolbar focused on actions instead of repeating a local
        # connection label on the far left.
        self.heartbeat_label.hide()

        self.log_toggle_btn = PushButton("收起日志")
        self.log_toggle_btn.setIcon(QIcon(str(get_ui_asset("toolbar_history.svg"))))
        self.log_toggle_btn.setIconSize(QSize(16, 16))
        self.log_toggle_btn.setFixedSize(104, 34)
        self.log_toggle_btn.clicked.connect(self._toggle_log_panel)

        self.refresh_btn = PushButton("刷新")
        self.refresh_btn.setIcon(QIcon(str(get_ui_asset("toolbar_refresh.svg"))))
        self.refresh_btn.setIconSize(QSize(16, 16))
        self.refresh_btn.setFixedSize(82, 34)

        self.start_all_btn = PrimaryPushButton("开始所有")
        self.start_all_btn.setIcon(QIcon(str(get_ui_asset("toolbar_play.svg"))))
        self.start_all_btn.setIconSize(QSize(16, 16))
        self.start_all_btn.setFixedSize(120, 34)

        self.stop_all_btn = PushButton("停止所有")
        self.stop_all_btn.setIcon(QIcon(str(get_ui_asset("toolbar_stop.svg"))))
        self.stop_all_btn.setIconSize(QSize(16, 16))
        self.stop_all_btn.setFixedSize(120, 34)
        # QFluentStyleSheet.BUTTON 会给每个实例安装内联 QSS，覆盖父级样式；
        # 在实例上再次声明主按钮颜色，确保参考图的蓝色主操作不会回退为青色。
        self.start_all_btn.setStyleSheet("""
            PrimaryPushButton {
                color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2675D8, stop:1 #216BD6);
                border: 1px solid #2D82EE; border-radius: 9px;
                padding: 6px 10px 6px 30px; font-weight:600;
            }
            PrimaryPushButton:hover { color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #5AA2F8, stop:1 #2C78DE); border-color: #2C78DE; }
            PrimaryPushButton:pressed { color: #FFFFFF; background: #1D5EBE; border-color: #1D5EBE; }
        """)

        neutral_toolbar_style = """
            PushButton {
                color: #285F9E; background: rgba(255,255,255,0.62);
                border: 1px solid rgba(146,184,221,0.72); border-radius: 9px;
                padding: 5px 8px 5px 30px; font-weight: 600;
            }
            PushButton:hover { color: #174D91; background: rgba(255,255,255,0.90); border-color: #6FA5E3; }
            PushButton:pressed { color: #174D91; background: rgba(219,235,253,0.94); border-color: #4F8ED4; }
            PushButton:disabled { color: #9CB4CC; background: rgba(241,247,253,0.52); border-color: #D8E5F2; }
        """
        for toolbar_button in (self.refresh_btn, self.log_toggle_btn, self.stop_all_btn):
            toolbar_button.setStyleSheet(neutral_toolbar_style)

        self.review_btn = PushButton("人工队列")
        self.review_btn.setObjectName("manual-review-button")
        self.review_btn.setIcon(QIcon(str(get_ui_asset("toolbar_queue.svg"))))
        self.review_btn.setIconSize(QSize(16, 16))
        self.review_btn.setFixedSize(110, 34)
        self._apply_manual_review_button_style(False)
        self.review_btn.setToolTip("打开人工复核队列，处理需要人工确认的回复")
        self.review_btn.clicked.connect(self._open_manual_review_dialog)

        buttons_widget = QWidget()
        buttons_layout = QHBoxLayout(buttons_widget)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(8)
        buttons_layout.addWidget(self.review_btn)
        buttons_layout.addWidget(self.refresh_btn)
        buttons_layout.addWidget(self.log_toggle_btn)
        buttons_layout.addWidget(self.start_all_btn)
        buttons_layout.addWidget(self.stop_all_btn)

        header_layout.addStretch()
        header_layout.addWidget(buttons_widget)

        return header_widget

    def _refresh_heartbeat_summary(self):
        """将后台心跳汇总为低频、可读的连接状态提示。"""
        try:
            statuses = get_pdd_heartbeat_status_all()
            self._sync_card_health(statuses)
            accounts = list(self.accounts_data or [])
            total = len(accounts) or len(statuses)
            if not total:
                self.heartbeat_label.setText("本地连接：暂无账号")
                self.heartbeat_label.setStyleSheet("color: #687789;")
                if hasattr(self, "system_rows"):
                    self.system_rows["local"].set_state("OFFLINE")
                    self.system_rows["sync"].set_state("PLATFORM_SYNC_UNKNOWN")
                    self.system_rows["send"].set_state("SENT_UNVERIFIED")
                    self.system_rows["db"].set_state("ONLINE")
                return

            account_keys = {
                (str(item.get("shop_id", "")), str(item.get("user_id", "")))
                for item in accounts
            }
            connected = sum(
                1 for key, item in statuses.items()
                if item.get("connection_state") == "connected"
                and (not account_keys or tuple(str(part) for part in key.split("_", 1)) in account_keys)
            )
            offline = sum(1 for item in accounts if item.get("status") != 1)
            errors = sum(
                1 for key, item in statuses.items()
                if item.get("connection_state") == "error"
                and (not account_keys or tuple(str(part) for part in key.split("_", 1)) in account_keys)
            )
            titan_auth_failures = sum(
                1 for key, item in statuses.items()
                if str(item.get("titan_state", "")).upper() in {
                    "AUTH_TIMEOUT", "AUTH_FAILED", "AUTH_NOT_CONFIRMED"
                }
                and (not account_keys or tuple(str(part) for part in key.split("_", 1)) in account_keys)
            )
            titan_unavailable = sum(
                1 for key, item in statuses.items()
                if str(item.get("titan_state", "")).upper() in {"UNAVAILABLE", "STREAM_ENDED"}
                and (not account_keys or tuple(str(part) for part in key.split("_", 1)) in account_keys)
            )
            if offline or errors or titan_auth_failures or titan_unavailable:
                details = []
                if offline:
                    details.append(f"{offline} 个离线")
                if errors:
                    details.append(f"{errors} 个异常")
                if titan_auth_failures:
                    details.append(f"{titan_auth_failures} 个 Titan 认证超时")
                if titan_unavailable:
                    details.append(f"{titan_unavailable} 个 Titan 业务流不可用")
                # Keep the warning visible without using an alarm-red accent.
                # Red is reserved for destructive confirmations; connection
                # drift is an operational state and reads better as amber.
                text, color = f"本地连接：{connected}/{total} 在线 · " + " · ".join(details), "#9A6414"
                local_state = "DEGRADED" if connected else "OFFLINE"
            elif connected == total:
                text, color = f"本地连接：{connected}/{total} 在线 · 心跳正常", "#4D6A59"
                local_state = "ONLINE"
            else:
                text, color = f"本地连接：{connected}/{total} 在线 · 正在连接", "#A16A19"
                local_state = "RECOVERING"
            self.heartbeat_label.setText(text)
            self.heartbeat_label.setStyleSheet(f"color: {color}; font-weight: 600;")
            if hasattr(self, "system_rows"):
                self.system_rows["local"].set_state(local_state)
                self.system_rows["sync"].set_state("PLATFORM_SYNC_UNKNOWN")
                self.system_rows["send"].set_state("SENT_UNVERIFIED")
                self.system_rows["db"].set_state("ONLINE")
        except Exception as exc:
            self.logger.debug(f"刷新心跳状态失败: {exc}")

    def _apply_manual_review_button_style(self, pending: bool):
        """Keep the human-review action visibly red without icon/text collisions."""
        background = "rgba(255, 234, 238, 0.96)" if pending else "rgba(255, 247, 248, 0.84)"
        border = "#E06A7A" if pending else "#E8AAB5"
        self.review_btn.setStyleSheet(f"""
            PushButton#manual-review-button {{
                color: #B72D43; background: {background};
                border: 1px solid {border}; border-radius: 9px;
                padding: 5px 8px 5px 30px; font-weight:600;
            }}
            PushButton#manual-review-button:hover {{
                color: #9F2036; background: #FFE3E8; border-color: #D94F63;
            }}
            PushButton#manual-review-button:pressed {{
                color: #FFFFFF; background: #C83A50; border-color: #C83A50;
            }}
            PushButton#manual-review-button:disabled {{
                color: #C9959E; background: rgba(255,247,248,0.52); border-color: #EBCBD0;
            }}
        """)

    @staticmethod
    def _manual_review_display(total):
        """Return honest labels for a review count, including an unavailable read."""
        if total is None:
            return {
                "button_text": "人工队列 —",
                "metric_value": "—",
                "badge_state": "PLATFORM_SYNC_UNKNOWN",
                "badge_text": "数据不可用",
                "pending": False,
            }
        total = max(0, int(total))
        pending = total > 0
        return {
            "button_text": f"人工队列 {total}" if pending else "人工队列",
            "metric_value": str(total),
            "badge_state": "DEGRADED" if pending else "ONLINE",
            "badge_text": "需人工" if pending else "正常",
            "pending": pending,
        }

    @staticmethod
    def _manual_review_count_snapshot():
        """读取人工复核表的真实待办数；数据库不可用时返回 ``None``。"""
        try:
            from core.manual_review import pending_count
            return pending_count(strict=True)
        except Exception as exc:
            get_logger().warning(f"人工复核数量暂不可用：{exc}")
            return None

    def _refresh_manual_review_badge(self, *, total=_REVIEW_COUNT_UNSET):
        """轮询人工复核表，更新角标；收件箱未处理数由首页 Inbox KPI 单独负责。"""
        try:
            previous_total = int(getattr(self, "_last_review_count", 0) or 0)
            if total is _REVIEW_COUNT_UNSET:
                total = self._manual_review_count_snapshot()
            display = self._manual_review_display(total)
            if hasattr(self, "review_btn"):
                self.review_btn.setText(display["button_text"])
                self.review_btn.setToolTip(
                    "人工复核数量暂不可用，请稍后重试"
                    if total is None else (
                        "打开人工复核队列，处理需要人工确认的回复"
                        if total > 0 else "当前没有待人工复核记录"
                    )
                )
                self._apply_manual_review_button_style(display["pending"])
            if hasattr(self, "metric_risk"):
                self.metric_risk.metric_value.setText(display["metric_value"])
                self.metric_risk.metric_badge.set_state(display["badge_state"])
                self.metric_risk.metric_badge.setText(display["badge_text"])
                if display["pending"]:
                    self.metric_risk.metric_value.setStyleSheet(
                        "color: #8B5A12; font-size: 22px; font-weight:700;"
                    )
                elif total is None:
                    self.metric_risk.metric_value.setStyleSheet(
                        "color: #9A6414; font-size: 22px; font-weight:700;"
                    )
                else:
                    self.metric_risk.metric_value.setStyleSheet(
                        "color: #142235; font-size: 22px; font-weight:700;"
                    )
            if total is not None and total > previous_total and self._review_alert_enabled:
                now = QDateTime.currentMSecsSinceEpoch() / 1000.0
                if now - self._last_review_alert_at >= 600:
                    self._last_review_alert_at = now
                    InfoBar.warning(
                        title="有新的人工复核任务",
                        content=f"当前有 {total} 条人工复核记录，点击「人工队列」查看并处理。",
                        parent=self,
                        position=InfoBarPosition.TOP_RIGHT,
                        duration=10000,
                    )
            # Preserve the last confirmed count during a transient DB failure;
            # recovery should compare against the last trustworthy snapshot.
            if total is not None:
                self._last_review_count = total
        except Exception as exc:
            self.logger.debug(f"待人工角标刷新失败: {exc}")

    def _goto_customer_workspace(self):
        """跳转到客户工作台并刷新会话。"""
        try:
            main_window = self.window()
            workspace = getattr(main_window, "customer_workspace_view", None)
            if workspace is not None and hasattr(main_window, "switchTo"):
                main_window.switchTo(workspace)
                # 切过去后立即刷新一次待回复列表
                if hasattr(workspace, "_load_recent_records"):
                    workspace._load_recent_records()
            else:
                # 找不到工作台就退回打开人工复核弹窗
                self._open_manual_review_dialog()
        except Exception as exc:
            self.logger.warning(f"跳转到客户工作台失败: {exc}")
            self._open_manual_review_dialog()

    def _open_manual_review_dialog(self):
        """打开待人工复核队列：查看、填写人工回复、标记已处理。"""
        try:
            from core.manual_review import list_pending_reviews, dismiss_review, resolve_review, send_human_reply
            rows = list_pending_reviews(limit=100, strict=True)
            dialog = QDialog(self)
            dialog.setWindowTitle("待人工处理 · 含糊/无法直接回答")
            dialog.resize(1100, 800)
            dialog.setStyleSheet("""
                QDialog {
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #EEF7FF, stop:0.5 #F7FAFF, stop:1 #EEF2FF);
                }
                QLabel#review-hint {
                    color: #142235; background: rgba(255, 255, 255, 0.92);
                    border: 1px solid #D7E3F0; border-radius: 10px; padding: 10px 14px;
                }
                QLabel#review-section {
                    color: #142235; font-size: 14px; font-weight:600;
                    background: transparent; border: none; padding: 0px;
                }
                QTableWidget {
                    background: rgba(255, 255, 255, 0.95);
                    border: 1px solid #D7E3F0; border-radius: 10px;
                    gridline-color: transparent;
                    color: #142235;
                    selection-background-color: #E3EEFC;
                    selection-color: #142235;
                }
                QHeaderView::section {
                    background: #F2F7FD; color: #142235; font-weight:600;
                    border: none; border-bottom: 1px solid #D7E3F0;
                    padding: 8px 6px;
                }
                QTextEdit {
                    background: rgba(255, 255, 255, 0.95);
                    border: 1px solid #D7E3F0; border-radius: 10px;
                }
            """)
            layout = QVBoxLayout(dialog)
            layout.setContentsMargins(20, 18, 20, 18)
            layout.setSpacing(10)

            hint = QLabel(
                "以下 AI 回复被判定为含糊或无法直接回答。选中一条后可查看该买家完整对话上下文"
                "（含买家发的图片缩略图），在下方填写你的回复：\n"
                "「保存并回复买家」= 直接发给该买家并记录为人工案例；「保存为案例」= 只记录不发送。\n"
                "「存为回复规则」= 把这条答案变成关键词规则，下次同样的问题直接命中，不必再等 AI 生成。\n"
                "「暂不处理」= 将选中记录移出人工队列，保留聊天记录。"
            )
            if not rows:
                hint.setText("当前没有待人工复核记录。新任务出现后，首页人工队列会自动更新。")
            hint.setObjectName("review-hint")
            hint.setWordWrap(True)
            layout.addWidget(hint)

            table = QTableWidget(0, 6)
            table.setHorizontalHeaderLabels(["时间", "店铺", "买家ID", "买家问题", "AI回复", "原因"])
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.verticalHeader().setVisible(False)
            header = table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
            for row_data in rows:
                r = table.rowCount()
                table.insertRow(r)
                time_text = ""
                if row_data.get("created_at"):
                    time_text = str(row_data["created_at"])[:19]
                values = [
                    time_text,
                    str(row_data.get("shop_name") or row_data.get("shop_key") or ""),
                    str(row_data.get("buyer_uid") or ""),
                    str(row_data.get("question") or ""),
                    str(row_data.get("ai_reply") or ""),
                    str(row_data.get("reason") or ""),
                ]
                for c, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if c in (3, 4):
                        item.setToolTip(value)
                    table.setItem(r, c, item)
            layout.addWidget(table, 2)

            ctx_label = QLabel("对话上下文（选中列表记录后自动加载）：")
            ctx_label.setObjectName("review-section")
            layout.addWidget(ctx_label)
            context_view = QTextEdit()
            context_view.setReadOnly(True)
            context_view.setMaximumHeight(220)
            context_view.setPlaceholderText("请选中上方一条记录，这里会显示该买家最近的完整聊天记录。")
            layout.addWidget(context_view, 1)

            reply_label = QLabel("人工回复（保存后作为学习案例）：")
            reply_label.setObjectName("review-section")
            layout.addWidget(reply_label)
            editor = QTextEdit()
            editor.setPlaceholderText("在这里输入你对该买家的真实回复，例如：亲，这款腰头是松紧带设计哦，可拉伸，具体以收到实物为准～")
            editor.setMaximumHeight(90)
            layout.addWidget(editor)

            actions = QHBoxLayout()
            actions.addStretch()
            skip_all_btn = PushButton("全部暂不处理")
            skip_all_btn.setToolTip("将所有待人工处理记录一次性移出队列")
            skip_btn = PushButton("暂不处理")
            skip_btn.setToolTip("将选中记录移出待人工处理列表，继续处理下一条")
            rule_btn = PushButton("存为回复规则")
            rule_btn.setToolTip("把这条人工答案存成关键词规则，下次同样的问题直接命中，不再等 AI 生成")
            save_btn = PushButton("保存为案例")
            send_btn = PrimaryPushButton("保存并回复买家")
            if not rows:
                editor.setEnabled(False)
                rule_btn.setEnabled(False)
                save_btn.setEnabled(False)
                send_btn.setEnabled(False)
                skip_btn.setText("关闭")
                skip_btn.setToolTip("关闭人工队列")
                skip_all_btn.setEnabled(False)
            send_btn.setStyleSheet("""
                PrimaryPushButton {
                    color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2675D8, stop:1 #216BD6);
                    border: 1px solid #2D82EE; border-radius: 9px;
                    padding: 6px 14px; font-weight:600;
                }
                PrimaryPushButton:hover { color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #5AA2F8, stop:1 #2C78DE); border-color: #2C78DE; }
                PrimaryPushButton:pressed { color: #FFFFFF; background: #1D5EBE; border-color: #1D5EBE; }
            """)
            actions.addWidget(skip_all_btn)
            actions.addWidget(skip_btn)
            actions.addWidget(rule_btn)
            actions.addWidget(save_btn)
            actions.addWidget(send_btn)
            layout.addLayout(actions)

            def load_conversation(row, _col):
                """选中列表记录后，加载该买家完整对话上下文。"""
                if row < 0 or row >= len(rows):
                    context_view.setHtml("")
                    return
                record = rows[row]
                try:
                    from database.chat_record_service import ChatRecordService
                    records = ChatRecordService().get_conversation(
                        record.get("shop_key", ""), record.get("buyer_uid", ""), limit=30
                    )
                    if not records:
                        context_view.setHtml(
                            "<p style='color:#66758A;font-family:Microsoft YaHei;'>暂无历史聊天记录"
                            "（该买家此前可能没有产生记录，或消息尚在传输中）。</p>"
                        )
                        return
                    parts = []
                    for rec in records:
                        ts = str(rec.created_at)[:19] if rec.created_at else ""
                        role = str(rec.role or "")
                        if role == "assistant":
                            color, label = "#2E7D32", "AI"
                        elif role == "human":
                            color, label = "#B26A00", "人工"
                        else:
                            color, label = "#1B2938", "买家"
                        raw_content = str(rec.content or "")
                        img_html = ""
                        content_display = None
                        try:
                            import json as _json
                            parsed = _json.loads(raw_content)
                            if isinstance(parsed, dict) and parsed.get("type") == "image":
                                urls = [u for u in (parsed.get("urls") or []) if str(u).startswith("http")]
                                if urls:
                                    img_html = "".join(
                                        f"<img src='{u}' width='110' style='border-radius:8px;"
                                        f"margin:4px 6px 4px 0;border:1px solid #D7E3F0;"
                                        f"vertical-align:top;' loading='lazy'>"
                                        for u in urls[:2]
                                    )
                                    content_display = "[图片消息]"
                                else:
                                    content_display = "[图片消息（无缩略图）]"
                        except Exception:
                            pass
                        if content_display is None:
                            content_display = (
                                raw_content.replace("&", "&amp;").replace("<", "&lt;")
                                .replace(">", "&gt;").replace("\n", "<br>")
                            )
                        parts.append(
                            f"<div style='margin:4px 0;'><span style='color:#66758A;font-size:12px;'>[{ts}]</span> "
                            f"<span style='color:{color};font-weight:600;'>{label}：</span>"
                            f"<span style='color:#1B2938;'>{content_display}</span>{img_html}</div>"
                        )
                    context_view.setHtml(
                        "<div style='font-family:Microsoft YaHei;font-size:14px;'>"
                        + "".join(parts) + "</div>"
                    )
                except Exception as exc:
                    context_view.setHtml(
                        f"<p style='color:#9A6414;font-family:Microsoft YaHei;'>加载上下文失败: {exc}</p>"
                    )

            table.currentCellChanged.connect(load_conversation)

            def on_save():
                selected = table.selectedItems()
                if not selected:
                    QMessageBox.information(dialog, "提示", "请先在列表中选择一条记录。")
                    return
                review_id = rows[selected[0].row()]["id"]
                human_reply = editor.toPlainText().strip()
                if not human_reply:
                    QMessageBox.warning(dialog, "提示", "请填写人工回复内容后再保存。")
                    return
                if resolve_review(review_id, human_reply):
                    InfoBar.success(
                        title="已记录学习案例",
                        content="该条已标记为人工处理，后续相似问题会自动参考此回复。",
                        parent=dialog,
                        position=InfoBarPosition.TOP_RIGHT,
                        duration=6000,
                    )
                    dialog.accept()
                    self._refresh_manual_review_badge()
                else:
                    QMessageBox.warning(dialog, "保存失败", "保存失败，请重试。")

            save_btn.clicked.connect(on_save)

            def on_send():
                """人工回复直接发送给买家，并保存为学习案例。"""
                selected = table.selectedItems()
                if not selected:
                    QMessageBox.information(dialog, "提示", "请先在列表中选择一条记录。")
                    return
                review_id = rows[selected[0].row()]["id"]
                human_reply = editor.toPlainText().strip()
                if not human_reply:
                    QMessageBox.warning(dialog, "提示", "请填写人工回复内容后再发送。")
                    return
                ok, message = send_human_reply(review_id, human_reply)
                if ok:
                    InfoBar.success(
                        title="已回复买家",
                        content=message,
                        parent=dialog,
                        position=InfoBarPosition.TOP_RIGHT,
                        duration=6000,
                    )
                    dialog.accept()
                    self._refresh_manual_review_badge()
                else:
                    QMessageBox.warning(dialog, "发送失败", message)

            send_btn.clicked.connect(on_send)

            def on_save_rule():
                """把人工答案沉淀为知识案例：下次同类问题可直接检索命中。

                三模块精简：原「回复规则」编辑器已删除，人工复核产物统一
                进知识库（与自主学习同一入口），AI 回复时照常检索注入。
                """
                selected = table.selectedItems()
                if not selected:
                    QMessageBox.information(dialog, "提示", "请先在列表中选择一条记录。")
                    return
                record = rows[selected[0].row()]
                # 优先用刚填的人工回复；没填就用当时那条 AI 回复当底稿再改
                text = editor.toPlainText().strip() or str(record.get("ai_reply") or "")
                question = str(record.get("question") or "").strip()
                if not text or not question:
                    QMessageBox.warning(dialog, "提示", "这条记录缺少问题或回复，无法沉淀。")
                    return
                try:
                    from sqlalchemy import select
                    from database.knowledge_service import KnowledgeService
                    from database.models import Shop
                    service = KnowledgeService()
                    shop_key = str(record.get("shop_key") or "")
                    with service.get_session() as session:
                        shop = next((s for s in session.scalars(select(Shop))
                                     if str(s.shop_id) == shop_key), None)
                        shop_db_id = shop.id if shop is not None else None
                    if shop_db_id is None:
                        QMessageBox.warning(dialog, "无法保存", "未找到该店铺，请先在店铺管理中确认店铺。")
                        return
                    service.add_customer_service(shop_db_id, title=question,
                                                 content=text, tags="人工复核")
                except Exception as exc:
                    QMessageBox.warning(dialog, "保存失败", str(exc))
                    return
                InfoBar.success(
                    title="已存入知识库",
                    content="下次买家问到同类问题，AI 会检索到这条人工答案。",
                    parent=dialog,
                    position=InfoBarPosition.TOP_RIGHT,
                    duration=6000,
                )
                self._refresh_manual_review_badge()

            rule_btn.clicked.connect(on_save_rule)

            def on_skip():
                if not rows:
                    dialog.reject()
                    return
                selected = table.selectedItems()
                if not selected:
                    QMessageBox.information(dialog, "提示", "请先在列表中选择一条记录。")
                    return
                row_index = selected[0].row()
                if not dismiss_review(rows[row_index]["id"]):
                    QMessageBox.warning(dialog, "移出失败", "未能将该记录移出人工队列，请重新打开列表或稍后重试。")
                    return

                # 移除该行并保持弹窗打开，便于连续处理剩余记录
                rows.pop(row_index)
                table.removeRow(row_index)
                editor.clear()
                context_view.clear()
                self._refresh_manual_review_badge()
                if not rows:
                    hint.setText("当前列表已处理完")
                    editor.setEnabled(False)
                    rule_btn.setEnabled(False)
                    save_btn.setEnabled(False)
                    send_btn.setEnabled(False)
                    skip_btn.setText("关闭")
                    skip_btn.setToolTip("关闭人工队列")
                    skip_all_btn.setEnabled(False)
                    return
                table.selectRow(min(row_index, len(rows) - 1))

            def on_skip_all():
                """将所有待人工处理记录一次性移出队列。"""
                if not rows:
                    dialog.reject()
                    return
                # 确认提示
                reply = QMessageBox.question(
                    dialog, "确认",
                    f"确定要将全部 {len(rows)} 条待人工处理记录都标记为「暂不处理」吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return

                # 批量处理所有记录
                success_count = 0
                for record in list(rows):
                    if dismiss_review(record["id"]):
                        success_count += 1

                # 刷新角标并关闭弹窗
                self._refresh_manual_review_badge()
                dialog.accept()

            skip_btn.clicked.connect(on_skip)
            skip_all_btn.clicked.connect(on_skip_all)
            dialog.exec()
        except Exception as exc:
            self.logger.warning(f"打开待人工队列失败: {exc}")
            QMessageBox.warning(self, "提示", f"打开待人工队列失败：{exc}")

    def set_log_panel(self, log_panel):
        """Keep the single runtime log viewer inside the primary workbench."""
        self.log_panel = log_panel
        log_panel.setParent(self)
        log_panel.setMinimumHeight(190)
        log_panel.setMaximumHeight(300)
        # Logs remain available from the toolbar, but should not consume the
        # first viewport on every launch.  This is deliberately done at the
        # attachment boundary so lazy loading cannot briefly flash the panel.
        log_panel.setVisible(False)
        self.main_layout.addWidget(log_panel, 0)
        self.log_toggle_btn.setText("展开日志")

    def _toggle_log_panel(self):
        panel = getattr(self, "log_panel", None)
        if panel is None:
            return
        panel.setVisible(not panel.isVisible())
        self.log_toggle_btn.setText("收起日志" if panel.isVisible() else "展开日志")

    def createContentWidget(self):
        """创建内容区域"""
        from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout
        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(12)
        content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        content_layout.addWidget(self.createOverviewWidget())
        content_layout.addWidget(self.createReferenceDashboard())

        store_header = QHBoxLayout()
        store_title = BodyLabel("店铺概览")
        store_title.setObjectName("store-overview-title")
        store_header.addWidget(store_title)
        store_header.addWidget(CaptionLabel("真实账号状态 · 本地连接与平台同步分开呈现"))
        store_header.itemAt(1).widget().setObjectName("section-caption")
        # Reference-style compact status chips keep the shop rail scannable
        # without adding another row or changing the account data model.
        self.store_filter_all = self._store_filter_button("全部店铺  0", "all")
        self.store_filter_online = self._store_filter_button("● 在线  0", "online")
        self.store_filter_offline = self._store_filter_button("● 离线  0", "offline")
        self.store_filter_issue = self._store_filter_button("● 异常  0", "issue")
        for chip in (self.store_filter_all, self.store_filter_online,
                     self.store_filter_offline, self.store_filter_issue):
            store_header.addWidget(chip)
        store_header.addStretch(1)
        # 店铺管理跳转按钮，跟筛选按钮同一行
        shop_manage_btn = QToolButton()
        shop_manage_btn.setText("店铺管理 →")
        shop_manage_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        shop_manage_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        shop_manage_btn.setStyleSheet(
            "QToolButton { padding: 4px 9px; border-radius: 10px; "
            "background: rgba(255,255,255,0.68); color: #56708D; "
            "border: 1px solid rgba(167,199,235,0.72); font-size:12px; }"
            "QToolButton:hover { background: rgba(225,241,255,0.95); "
            "color: #176CCE; border-color: #72AEE5; }"
        )
        shop_manage_btn.clicked.connect(self._goto_shop_management)
        store_header.addWidget(shop_manage_btn)
        content_layout.addLayout(store_header)

        # Use the native Qt scroll area here: QFluent's ScrollArea intentionally
        # disables horizontal scrolling, while this rail must remain one row.
        self.scroll_area = _HorizontalStoreScrollArea()
        self.scroll_area.setObjectName("store-scroll-area")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.scroll_area.setWidgetResizable(True)
        # Keep every shop on one compact rail.  Extra shops remain reachable
        # through the native horizontal scrollbar instead of wrapping and
        # pushing the rest of the dashboard down.
        self.scroll_area.setFixedHeight(160)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("""
            QScrollArea#store-scroll-area {
                border: none;
                background: transparent;
                padding: 0px;
            }
            QScrollArea#store-scroll-area > QWidget { background: transparent; border: none; }
            QScrollBar:horizontal {
                height: 8px;
                margin: 2px 8px 0 8px;
                background: rgba(214, 233, 250, 0.48);
                border-radius: 4px;
            }
            QScrollBar::handle:horizontal {
                min-width: 54px;
                background: rgba(61, 137, 218, 0.46);
                border-radius: 4px;
            }
            QScrollBar::handle:horizontal:hover {
                background: rgba(42, 119, 209, 0.70);
            }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
                width: 0px;
                background: transparent;
            }
        """)
        # QFluentWidgets can reapply its native dark rail after the parent
        # stylesheet is set.  Style the concrete bar as well so the store
        # rail stays a quiet glass affordance instead of a black divider.
        self._store_scrollbar = self.scroll_area.horizontalScrollBar()
        self._store_scrollbar.setStyleSheet("""
            QScrollBar:horizontal {
                height: 6px;
                background: rgba(255,255,255,0.10);
                border: none;
                margin: 2px 8px 0 8px;
            }
            QScrollBar::handle:horizontal {
                min-width: 60px;
                background: rgba(52, 126, 215, 0.28);
                border-radius: 3px;
            }
            QScrollBar::handle:horizontal:hover {
                background: rgba(52, 126, 215, 0.46);
            }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
                width: 0px;
                background: transparent;
            }
        """)

        self._store_prev_button = QToolButton(self.scroll_area.viewport())
        self._store_prev_button.setObjectName("store-prev-button")
        self._store_prev_button.setText("‹")
        self._store_prev_button.setToolTip("查看上一组店铺")
        self._store_prev_button.setFixedSize(34, 34)
        self._store_prev_button.setCursor(Qt.CursorShape.PointingHandCursor)

        self._store_next_button = QToolButton(self.scroll_area.viewport())
        self._store_next_button.setObjectName("store-next-button")
        self._store_next_button.setText("›")
        self._store_next_button.setToolTip("查看下一组店铺")
        self._store_next_button.setFixedSize(34, 34)
        self._store_next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._store_prev_button.setStyleSheet("""
            QToolButton#store-prev-button, QToolButton#store-next-button {
                color: #176CCE;
                background: rgba(255,255,255,0.88);
                border: 1px solid rgba(137,186,233,0.82);
                border-radius: 17px;
                font-size: 25px;
                font-weight: 500;
                padding: 0 0 3px 1px;
            }
            QToolButton#store-prev-button:hover, QToolButton#store-next-button:hover {
                color: #0E58B3;
                background: rgba(255,255,255,0.98);
                border-color: #70AAE4;
            }
            QToolButton#store-prev-button:pressed, QToolButton#store-next-button:pressed {
                background: rgba(225,240,255,0.98);
            }
        """)
        self._store_next_button.setStyleSheet(self._store_prev_button.styleSheet())
        self._store_prev_button.clicked.connect(self._scroll_store_prev)
        self._store_next_button.clicked.connect(self._scroll_store_next)
        self._store_scrollbar.rangeChanged.connect(lambda *_: self._update_store_nav())
        self._store_scrollbar.valueChanged.connect(lambda *_: self._update_store_nav())
        self._store_prev_button.hide()
        self._store_next_button.hide()

        self.accounts_container = QWidget()
        self.accounts_layout = QHBoxLayout(self.accounts_container)
        self.accounts_layout.setSpacing(8)
        self.accounts_layout.setContentsMargins(4, 4, 4, 4)
        self.accounts_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.accounts_container.setMinimumHeight(128)

        self.accounts_container.setStyleSheet("""
            QWidget {
                background-color: transparent;
                border: none;
            }
        """)

        self.scroll_area.setWidget(self.accounts_container)
        self.scroll_area.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.scroll_area.viewport().setAutoFillBackground(False)
        self.scroll_area.viewport().setStyleSheet("background: transparent; border: none;")
        # QFluent's ScrollArea may restore its default policy during setWidget;
        # reassert the single-row rail behavior after the content is attached.
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._position_store_next_button()
        self._update_store_nav()

        self.empty_state = QFrame()
        self.empty_state.setObjectName("empty-state")
        empty_layout = QVBoxLayout(self.empty_state)
        empty_layout.setContentsMargins(28, 30, 28, 30)
        empty_layout.setSpacing(8)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_title = CaptionLabel("还没有店铺账号")
        empty_title.setObjectName("empty-title")
        empty_copy = CaptionLabel("前往“账号管理”添加拼多多店铺，完成登录后即可开启自动回复。")
        empty_copy.setObjectName("empty-copy")
        empty_copy.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_title, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_copy, 0, Qt.AlignmentFlag.AlignCenter)
        content_layout.addWidget(self.empty_state)
        content_layout.addWidget(self.scroll_area)
        self.empty_state.setVisible(True)

        return content_widget

    def _store_filter_button(self, text: str, mode: str) -> QToolButton:
        """创建真实店铺筛选按钮，不改变账号数据入口。"""
        button = QToolButton()
        button.setObjectName(f"store-filter-{mode}")
        button.setText(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.clicked.connect(lambda _checked=False, value=mode: self._set_store_filter(value))
        button.setStyleSheet(
            "QToolButton { padding: 4px 9px; border-radius: 10px; "
            "background: rgba(255,255,255,0.68); color: #56708D; "
            "border: 1px solid rgba(167,199,235,0.72); font-size:12px; }"
            "QToolButton:hover, QToolButton:checked { background: rgba(225,241,255,0.95); "
            "color: #176CCE; border-color: #72AEE5; }"
        )
        button.setCheckable(True)
        button.setChecked(mode == "all")
        return button

    def _set_store_filter(self, mode: str):
        self._store_filter_mode = mode if mode in {"all", "online", "offline", "issue"} else "all"
        for key, button in (("all", self.store_filter_all), ("online", self.store_filter_online),
                            ("offline", self.store_filter_offline), ("issue", self.store_filter_issue)):
            button.setChecked(key == self._store_filter_mode)
        self.refreshAccountList()

    def createReferenceDashboard(self):
        """补齐参考图中的趋势、消息分布与系统状态三块信息层。"""
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(12)
        row.setFixedHeight(212)

        trend = GlassPanel(accent=TOKENS.blue)
        trend.setObjectName("reference-panel")
        trend_layout = QVBoxLayout(trend)
        trend_layout.setContentsMargins(16, 12, 16, 12)
        trend_layout.setSpacing(8)
        title_row = QHBoxLayout()
        title = BodyLabel("近 7 日消息趋势")
        title.setObjectName("section-title")
        title_row.addWidget(title)
        title_row.addStretch(1)
        
        # 图例（标题行右侧）
        legend_widget = QWidget()
        legend_layout = QHBoxLayout(legend_widget)
        legend_layout.setContentsMargins(0, 0, 0, 0)
        legend_layout.setSpacing(12)
        
        # 全部消息
        all_item = QWidget()
        all_layout = QHBoxLayout(all_item)
        all_layout.setContentsMargins(0, 0, 0, 0)
        all_layout.setSpacing(4)
        all_dot = QLabel("●")
        all_dot.setStyleSheet("color: #2C87F2; font-size:12px;")
        all_label = CaptionLabel("全部消息")
        all_layout.addWidget(all_dot)
        all_layout.addWidget(all_label)
        legend_layout.addWidget(all_item)
        
        # 人工回复
        human_item = QWidget()
        human_layout = QHBoxLayout(human_item)
        human_layout.setContentsMargins(0, 0, 0, 0)
        human_layout.setSpacing(4)
        human_dot = QLabel("●")
        human_dot.setStyleSheet("color: #23B8C6; font-size:12px;")
        human_label = CaptionLabel("人工回复")
        human_layout.addWidget(human_dot)
        human_layout.addWidget(human_label)
        legend_layout.addWidget(human_item)
        
        # AI回复
        ai_item = QWidget()
        ai_layout = QHBoxLayout(ai_item)
        ai_layout.setContentsMargins(0, 0, 0, 0)
        ai_layout.setSpacing(4)
        ai_dot = QLabel("●")
        ai_dot.setStyleSheet("color: #7668E8; font-size:12px;")
        ai_label = CaptionLabel("AI回复")
        ai_layout.addWidget(ai_dot)
        ai_layout.addWidget(ai_label)
        legend_layout.addWidget(ai_item)
        
        title_row.addWidget(legend_widget)
        trend_layout.addLayout(title_row)
        self.trend_widget = _ReferenceTrend()
        self.trend_widget.setMinimumHeight(140)
        trend_layout.addWidget(self.trend_widget)
        row_layout.addWidget(trend, 2)

        distribution = GlassPanel(accent=TOKENS.violet)
        distribution.setObjectName("reference-panel")
        distribution_layout = QVBoxLayout(distribution)
        distribution_layout.setContentsMargins(16, 12, 16, 12)
        distribution_layout.setSpacing(8)
        distribution_layout.addWidget(BodyLabel("消息类型分布"))
        distribution.layout().itemAt(0).widget().setObjectName("section-title")
        distribution_body = QWidget()
        distribution_body_layout = QHBoxLayout(distribution_body)
        distribution_body_layout.setContentsMargins(0, 0, 0, 0)
        distribution_body_layout.setSpacing(8)
        self.distribution_widget = _ReferenceDonut()
        distribution_body_layout.addWidget(self.distribution_widget, 0, Qt.AlignmentFlag.AlignCenter)
        legend = QVBoxLayout()
        legend.setContentsMargins(0, 2, 0, 0)
        legend.setSpacing(6)
        self.distribution_legend_items = []
        self.distribution_legend_names = ["商品咨询", "物流问题", "售后服务", "退款退换", "其他"]
        legend_colors = ["#2D8CF0", "#23B8C6", "#7668E8", "#F5A623", "#B8C4D6"]
        for label, color in zip(self.distribution_legend_names, legend_colors):
            item = QHBoxLayout()
            item.setSpacing(6)
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {color}; font-size:12px;")
            item.addWidget(dot)
            item.addWidget(CaptionLabel(label))
            item.addStretch(1)
            value = CaptionLabel("—")
            value.setObjectName("section-caption")
            item.addWidget(value)
            legend.addLayout(item)
            self.distribution_legend_items.append(value)
        legend.addStretch(1)
        distribution_body_layout.addLayout(legend, 1)
        distribution_layout.addWidget(distribution_body, 1)
        row_layout.addWidget(distribution, 1)

        # 右侧系统状态区承载平台同步/发送确认等容易混淆的状态，使用
        # 淡蓝科技底图强化“状态面板”层级，同时保持状态文字本身不变。
        system = GlassPanel(accent=TOKENS.cyan)
        system.setObjectName("reference-panel")
        system_layout = QVBoxLayout(system)
        system_layout.setContentsMargins(16, 12, 16, 12)
        system_layout.setSpacing(7)
        system_layout.addWidget(BodyLabel("系统状态"))
        system.layout().itemAt(0).widget().setObjectName("section-title")
        self.system_rows = {}
        for key, label, state in (
            ("local", "本地连接", "OFFLINE"),
            ("sync", "平台同步", "PLATFORM_SYNC_UNKNOWN"),
            ("send", "发送确认", "SENT_UNVERIFIED"),
            ("db", "数据库", "ONLINE"),
        ):
            frame = QFrame()
            frame.setObjectName("system-row")
            frame.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            frame_layout = QHBoxLayout(frame)
            frame_layout.setContentsMargins(8, 5, 8, 5)
            label_widget = CaptionLabel(label)
            label_widget.setObjectName("system-row-label")
            frame_layout.addWidget(label_widget)
            frame_layout.addStretch(1)
            badge = StatusBadge(state)
            frame_layout.addWidget(badge)
            self.system_rows[key] = badge
            system_layout.addWidget(frame)
        row_layout.addWidget(system, 1)
        return row

    def _goto_shop_management(self):
        """跳转到店铺管理页面。"""
        try:
            main_window = self.window()
            workspace = getattr(main_window, "user_manager_view", None)
            if workspace is not None and hasattr(main_window, "switchTo"):
                main_window.switchTo(workspace)
        except Exception as exc:
            self.logger.warning(f"跳转到店铺管理失败: {exc}")

    def createOverviewWidget(self):
        """创建首页真实业务指标带；所有数值仍来自本地 Inbox/人工队列。"""
        from PyQt6.QtWidgets import QHBoxLayout, QVBoxLayout
        wrapper = QWidget()
        # Keep the KPI band at the compact height used by the reference
        # console.  Without an explicit height QFluent's expanding GlassPanel
        # policy consumes the spare viewport and pushes the analysis row below
        # the fold on 1280/720 windows.
        wrapper.setFixedHeight(132)
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.metric_today = self._metric_card("今日接待客户", "—", "ONLINE", "chat")
        self.metric_pending = self._metric_card("未处理消息", "—", "PLATFORM_SYNC_UNKNOWN", "clock", "收件箱")
        self.metric_ai_rate = self._metric_card("已确认回复率", "—", "ONLINE", "robot")
        self.metric_risk = self._metric_card("人工复核", "—", "DEGRADED", "warning")
        self.metric_orders = self._metric_card("客服转化率", "—", "PLATFORM_SYNC_UNKNOWN", "order")
        self.metric_satisfaction = self._metric_card("客户满意度", "—", "ONLINE", "like")
        for card in (
            self.metric_today, self.metric_pending, self.metric_ai_rate,
            self.metric_risk, self.metric_orders, self.metric_satisfaction,
        ):
            cards.addWidget(card, 1)
        layout.addLayout(cards)
        return wrapper

    @staticmethod
    def _metric_card(label_text, value_text, state, icon_enum=None, badge_text=None):
        accent = {
            "ONLINE": TOKENS.cyan,
            "PLATFORM_SYNC_UNKNOWN": TOKENS.violet,
            "SENT_UNVERIFIED": TOKENS.pending,
            "DEGRADED": TOKENS.pending,
        }.get(state, TOKENS.blue)
        card = GlassPanel(accent=accent)
        card.setObjectName("metric-card")
        card.setFixedHeight(108)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 11, 12, 11)
        layout.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(4)
        label = CaptionLabel(label_text)
        label.setObjectName("metric-label")
        top.addWidget(label)
        top.addStretch(1)
        badge = StatusBadge(state)
        if badge_text:
            badge.setText(badge_text)
        badge.setObjectName("metric-state")
        badge.setFixedHeight(21)
        badge.setMinimumWidth(0)
        # 状态词必须完整可读（例如 PLATFORM_SYNC_UNKNOWN 对应“平台同步未知”）。
        badge.setMaximumWidth(92)
        top.addWidget(badge)
        layout.addLayout(top)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 2, 0, 0)
        bottom.setSpacing(4)
        value = BodyLabel(value_text)
        value.setObjectName("metric-value")
        value.setWordWrap(False)
        # Keep the two long operational values readable when six cards share a
        # 1280px content area; the remaining values retain the reference scale.
        value_size = 18 if label_text == "自动回复" else 17 if label_text == "发送确认" else 21
        value.setStyleSheet(f"color: #142235; font-size: {value_size}px; font-weight:700;")
        value.setToolTip(value_text)
        bottom.addWidget(value, 1, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        kind = icon_enum if isinstance(icon_enum, str) else "message"
        bottom.addWidget(
            _MetricIconBadge(kind, accent),
            0,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        )
        layout.addLayout(bottom, 1)
        card.metric_value = value
        card.metric_badge = badge
        return card

    def loadAccountsFromDB(self):
        """从数据库加载账号数据"""
        try:
            # 使用批量查询一次性获取所有账号数据，减少N+1查询
            all_accounts = db_manager.get_all_accounts_with_details()
            if not all_accounts:
                if hasattr(self, "empty_state"):
                    self.empty_state.setVisible(not bool(self.accounts_data))
                if self.accounts_data:
                    self.logger.warning("账号查询返回空结果，保留当前账号快照，不刷新账号列表")
                    return False
                self.logger.warning("账号查询返回空结果，暂不启动自动回复巡检")
                return False

            self.accounts_data[:] = list(all_accounts)
            if hasattr(self, "empty_state"):
                self.empty_state.setVisible(False)

            self.refreshAccountList()
            self.logger.info(f"账号快照已加载：{len(self.accounts_data)} 个账号")
            return True

        except Exception as e:
            self.logger.error(f"加载账号数据失败: {e}")
            return False

    def refreshAccountList(self):
        """刷新账号列表"""
        self.clearAccountList()
        if hasattr(self, "empty_state"):
            self.empty_state.setVisible(not bool(self.accounts_data))

        visible_accounts = [account for account in self.accounts_data if self._store_filter_mode == "all" or (
            self._store_filter_mode == "online" and account.get("status") == 1
        ) or (
            self._store_filter_mode == "offline" and account.get("status") in {0, 3}
        ) or (
            self._store_filter_mode == "issue" and account.get("status") not in {0, 1, 3}
        )]
        try:
            heartbeat_statuses = get_pdd_heartbeat_status_all()
        except Exception:
            heartbeat_statuses = {}
        for index, account_data in enumerate(visible_accounts):
            account_card = AutoReplyCard(account_data)

            account_card.online_clicked.connect(self.onAccountOnline)
            account_card.offline_clicked.connect(self.onAccountOffline)
            account_card.auto_reply_clicked.connect(self.onAutoReplyToggle)
            account_card.transfer_target_changed.connect(self.onTransferTargetChanged)

            is_running = auto_reply_manager.is_running(account_data)
            self.logger.debug(f"账号 {account_data['username']} 状态检查: running={is_running}")
            health_state = self._platform_health_state(account_data, heartbeat_statuses)
            account_card.setPlatformHealth(health_state, render_label=False)
            account_card.setAutoReplyStatus(is_running)
            # 首屏只使用本地账号/已保存目标，避免同步阻塞查询平台客服列表。
            # 手动刷新或上线后仍会走完整的平台候选刷新。
            self._apply_transfer_target_options(account_card, include_platform=False)

            # 按 shop_id 查今日消息/待回复/AI回复率
            self._update_shop_stats(account_card, account_data.get("shop_id", ""))

            self.accounts_layout.addWidget(account_card)

        self.accounts_layout.addItem(
            QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        )
        self._fit_store_cards()
        QTimer.singleShot(0, self._fit_store_cards)
        self.updateStats()
        QTimer.singleShot(2000, lambda: self._refresh_ui_if_visible("status"))

    @staticmethod
    def _platform_health_state(account_data: dict, statuses: dict) -> str:
        """Map local/Titan status to an honest card state.

        The m-ws control socket can stay connected while Titan business auth
        times out.  Keep that distinction visible without changing the local
        auto-reply manager's running state.
        """
        if account_data.get("status") in {0, 3}:
            return "OFFLINE"
        key = f"{account_data.get('shop_id', '')}_{account_data.get('user_id', '')}"
        item = (statuses or {}).get(key) or {}
        snapshot_status = str(item.get("status", "") or "").upper()
        if snapshot_status in {"AUTH_EXPIRED", "CRITICAL", "DEGRADED", "RECOVERING", "OFFLINE", "ONLINE"}:
            return snapshot_status
        connection_state = str(item.get("connection_state", "")).lower()
        if connection_state in {"error", "disconnected"}:
            return "CRITICAL"
        titan_state = str(item.get("titan_state", "UNKNOWN") or "UNKNOWN").upper()
        if titan_state in {"AUTH_TIMEOUT", "AUTH_FAILED", "AUTH_NOT_CONFIRMED"}:
            return "AUTH_EXPIRED"
        if titan_state in {"UNAVAILABLE", "STREAM_ENDED"}:
            return "CRITICAL"
        if item.get("titan_enabled") and titan_state not in {"AUTH_OK", "MESSAGE_RECEIVED"}:
            return "DEGRADED"
        if connection_state in {"connecting", "reconnecting"}:
            return "RECOVERING"
        if connection_state == "connected":
            return "ONLINE"
        return "RECOVERING" if account_data.get("status") == 1 else "OFFLINE"

    def _sync_card_health(self, statuses: dict):
        """Refresh card health and local worker state without stopping workers."""
        layout = getattr(self, "accounts_layout", None)
        if layout is None:
            return
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if isinstance(widget, AutoReplyCard):
                health_state = self._platform_health_state(widget.account_data, statuses)
                health_changed = health_state != getattr(widget, "platform_health_state", None)
                current_status = widget.auto_reply_status
                widget.setPlatformHealth(health_state, render_label=False)
                is_running = auto_reply_manager.is_running(widget.account_data)
                if health_changed or is_running != current_status:
                    widget.setAutoReplyStatus(is_running)

    def _update_shop_stats(self, card, shop_id: str):
        """按 shop_id 查今日消息数、待回复数、AI回复率，更新到卡片。"""
        try:
            from datetime import datetime
            from sqlalchemy import select, func, distinct
            from database.db_manager import db_manager
            from database.models import MessageInbox, ChatRecord
            if not shop_id:
                return
            today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            with db_manager.session_scope() as session:
                # 今日消息数（按 shop_id 过滤）
                today_count = session.execute(
                    select(func.count(MessageInbox.id))
                    .where(
                        MessageInbox.channel == "pinduoduo",
                        MessageInbox.shop_id == shop_id,
                        MessageInbox.received_at >= today,
                    )
                ).scalar() or 0
                # 未完成消息数，与客户工作台/人工队列保持同一口径。
                pending_count = session.execute(
                    select(func.count(MessageInbox.id))
                    .where(
                        MessageInbox.channel == "pinduoduo",
                        MessageInbox.shop_id == shop_id,
                        MessageInbox.status.in_(("RECEIVED", "PROCESSING", "RETRY")),
                    )
                ).scalar() or 0
                # AI回复率（AI回复数 / 今日总消息数）。ChatRecord 本身已带店铺键，
                # 不再与 Inbox 按 shop_id 连接，避免每条 AI 回复被每条收件箱消息重复计数。
                ai_count = session.execute(
                    select(func.count(ChatRecord.id))
                    .where(
                        ChatRecord.shop_key == shop_id,
                        ChatRecord.role == "assistant",
                        ChatRecord.created_at >= today,
                    )
                ).scalar() or 0
                # 没有今日收件箱消息时没有可解释的分母，保持与首页
                # dashboard_snapshot 的 None -> "—" 语义一致；不要把
                # “没有数据”伪装成 0% 的 AI 回复率。
                ai_rate = self._format_ai_rate(ai_count, today_count)
                card.shop_stats_label.setText(f"今日 {today_count} · 待回 {pending_count} · AI率 {ai_rate}")
        except Exception as exc:
            self.logger.debug(f"店铺 {shop_id} 统计查询失败: {exc}")

    @staticmethod
    def _format_ai_rate(ai_count, total_count) -> str:
        """Format an AI reply rate without inventing a value for zero denominator."""
        try:
            total = int(total_count or 0)
            ai = max(0, int(ai_count or 0))
        except (TypeError, ValueError):
            return "—"
        if total <= 0:
            return "—"
        return f"{round(ai * 100 / total)}%"

    def _refresh_shop_stats(self):
        """Refresh statistics on already rendered store cards.

        Account status and message metrics have different refresh cadences.  The
        existing five-second ``updateStats`` timer updates the dashboard KPI but
        historically left card labels frozen until the whole account rail was
        rebuilt.  Reuse the same shop-scoped query for visible cards so their
        pending count and AI rate follow the dashboard refresh.
        """
        layout = getattr(self, "accounts_layout", None)
        if layout is None:
            return
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if isinstance(widget, AutoReplyCard):
                self._update_shop_stats(widget, str(getattr(widget, "shop_id", "") or ""))

    def _fit_store_cards(self):
        """让店铺列表保持单行，并按内容宽度启用横向滚动。"""
        scroll_area = getattr(self, "scroll_area", None)
        layout = getattr(self, "accounts_layout", None)
        if scroll_area is None or layout is None:
            return
        viewport_width = scroll_area.viewport().width()
        if viewport_width < 360:
            return
        card_items = [
            layout.itemAt(index).widget()
            for index in range(layout.count())
            if isinstance(layout.itemAt(index).widget(), AutoReplyCard)
        ]
        gap = max(0, layout.spacing())
        margins = layout.contentsMargins()
        horizontal_padding = margins.left() + margins.right()
        card_width = 220
        for card in card_items:
            card.setFixedWidth(card_width)
        content_width = horizontal_padding + len(card_items) * card_width + max(0, len(card_items) - 1) * gap
        self.accounts_container.setMinimumWidth(max(viewport_width, content_width))
        self.accounts_container.setMinimumHeight(128)
        self.scroll_area.setFixedHeight(160)
        self._update_store_nav()

    def _position_store_next_button(self):
        """Place the reference-style next affordance over the rail edge."""
        if not hasattr(self, "scroll_area"):
            return
        viewport = self.scroll_area.viewport()
        y = max(0, (viewport.height() - 34) // 2)
        prev_button = getattr(self, "_store_prev_button", None)
        next_button = getattr(self, "_store_next_button", None)
        if prev_button is not None:
            prev_button.move(10, y)
            prev_button.raise_()
        if next_button is not None:
            next_button.move(max(0, viewport.width() - next_button.width() - 10), y)
            next_button.raise_()

    def _update_store_nav(self):
        """Keep arrow overlays hidden; native scrollbar provides the clear affordance."""
        button = getattr(self, "_store_next_button", None)
        scrollbar = getattr(self, "_store_scrollbar", None)
        if button is None or scrollbar is None:
            return
        prev_button = getattr(self, "_store_prev_button", None)
        if prev_button is not None:
            prev_button.setVisible(False)
        button.setVisible(False)

    def _store_page_step(self):
        """Advance by a complete visible group of cards."""
        viewport_width = self.scroll_area.viewport().width()
        gap = max(0, self.accounts_layout.spacing())
        card_width = 0
        for index in range(self.accounts_layout.count()):
            widget = self.accounts_layout.itemAt(index).widget()
            if widget is not None:
                card_width = widget.width()
                break
        if card_width <= 0:
            card_width = 220
        margins = self.accounts_layout.contentsMargins()
        usable_width = max(0, viewport_width - margins.left() - margins.right())
        columns = max(1, (usable_width + gap) // (card_width + gap))
        return columns * (card_width + gap)

    def _scroll_store_prev(self):
        """Return one visible group of store cards."""
        scrollbar = getattr(self, "_store_scrollbar", None)
        if scrollbar is None:
            return
        scrollbar.setValue(max(0, scrollbar.value() - self._store_page_step()))

    def _scroll_store_next(self):
        """Advance one visible page while retaining the native scroll range."""
        scrollbar = getattr(self, "_store_scrollbar", None)
        if scrollbar is None:
            return
        scrollbar.setValue(min(scrollbar.maximum(), scrollbar.value() + self._store_page_step()))

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._fit_body_content_width()
        if hasattr(self, "scroll_area"):
            QTimer.singleShot(0, self._fit_store_cards)
            QTimer.singleShot(0, self._position_store_next_button)

    def clearAccountList(self):
        """清空账号列表"""
        while self.accounts_layout.count():
            child = self.accounts_layout.takeAt(0)
            if child.widget():
                # Detach and hide before deferred deletion.  A refresh can
                # otherwise paint the old card for one frame over the new
                # rail, which is especially noticeable while refreshing the
                # horizontal shop list.
                widget = child.widget()
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _refresh_reference_panels(self):
        """从本地 DB 拉真实数据填充趋势图、消息分布和系统状态，不虚构。"""
        try:
            from datetime import datetime, timedelta
            from sqlalchemy import select, func, distinct
            from database.db_manager import db_manager
            from database.models import MessageInbox, ChatRecord
            try:
                registered_shop_ids = {
                    str(item.get("shop_id"))
                    for item in db_manager.get_shops_by_channel("pinduoduo")
                    if item.get("shop_id")
                }
            except Exception:
                self.logger.warning("读取拼多多店铺注册表失败，暂停趋势与消息分布刷新")
                return
            with db_manager.session_scope() as session:
                since = datetime.now() - timedelta(days=6)
                since = since.replace(hour=0, minute=0, second=0, microsecond=0)
                # 近7天每日 inbox 全部消息数
                inbox_scope = [
                    MessageInbox.channel == "pinduoduo",
                    MessageInbox.source != "cdp_dom",
                    MessageInbox.received_at >= since,
                ]
                inbox_scope.append(MessageInbox.shop_id.in_(registered_shop_ids))
                day_rows = session.execute(
                    select(
                        func.date(MessageInbox.received_at).label("d"),
                        func.count(distinct(MessageInbox.buyer_id))
                    )
                    .where(*inbox_scope)
                    .group_by(func.date(MessageInbox.received_at))
                ).all()
                day_map = {str(r[0]): int(r[1]) for r in day_rows}
                # 近7天每日 chat_records 人工/AI 数
                chat_scope = [ChatRecord.created_at >= since]
                chat_scope.append(ChatRecord.shop_key.in_(registered_shop_ids))
                chat_rows = session.execute(
                    select(func.date(ChatRecord.created_at).label("d"), ChatRecord.role, func.count(ChatRecord.id))
                    .where(*chat_scope)
                    .group_by(func.date(ChatRecord.created_at), ChatRecord.role)
                ).all()
                human_map, ai_map = {}, {}
                for d, role, n in chat_rows:
                    if role == "human":
                        human_map[str(d)] = int(n)
                    elif role == "assistant":
                        ai_map[str(d)] = int(n)
                # 消息分类：按客户(buyer_id)去重，一个客户只算一次
                CATEGORY_RULES = [
                    ("商品咨询", ["材质", "面料", "尺寸", "衣长", "袖长", "袖子", "颜色", "尺码", "多大", "身高", "体重", "款式", "有没有", "什么料", "纯棉", "涤纶", "聚酯", "大小", "合适", "穿多大", "码数", "卡码", "斤", "宽松", "版型", "布料", "什么布"]),
                    ("物流问题", ["发货", "快递", "物流", "多久到", "几天发", "单号", "邮费", "运费", "什么时候发", "发了吗", "到货", "派送", "顺丰", "指定快递", "哪里发", "从哪发", "邮政"]),
                    ("售后服务", ["质量", "做工", "破", "坏", "起球", "掉色", "瑕疵", "脱线", "开线", "皱", "脏", "色差", "不对版", "次品"]),
                    ("退款退换", ["退款", "退货", "换货", "退钱", "仅退款", "退掉", "不想要了", "七天无理由", "拒收", "尺码没选好"]),
                ]
                # 按 buyer_id 分组，每个客户收集所有消息
                buyer_msgs = {}
                all_inbox = session.execute(
                    select(MessageInbox.buyer_id, MessageInbox.message_content)
                    .where(*inbox_scope)
                ).all()
                for bid, content in all_inbox:
                    if not bid:
                        continue
                    buyer_msgs.setdefault(bid, []).append(str(content or "").strip())
                counts = [0, 0, 0, 0, 0]
                for bid, msgs in buyer_msgs.items():
                    joined = " ".join(msgs)
                    # 商品卡片直接归商品咨询
                    if any(c.startswith("{") and "goods_id" in c for c in msgs):
                        counts[0] += 1
                        continue
                    matched_idx = -1
                    for idx, (_, kws) in enumerate(CATEGORY_RULES):
                        if any(kw in joined for kw in kws):
                            matched_idx = idx
                            break
                    if matched_idx >= 0:
                        counts[matched_idx] += 1
                    else:
                        counts[4] += 1
            # 生成近7天日期序列
            days = [(since + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
            all_vals = [day_map.get(d, 0) for d in days]
            human_vals = [human_map.get(d, 0) for d in days]
            ai_vals = [ai_map.get(d, 0) for d in days]
            if hasattr(self, "trend_widget"):
                self.trend_widget.set_values(all_vals, human_vals, ai_vals)
            if hasattr(self, "distribution_widget"):
                self.distribution_widget.set_values(counts)
            # 图例文字更新为具体数量
            if hasattr(self, "distribution_legend_items"):
                for i, item in enumerate(self.distribution_legend_items):
                    item.setText(f"{counts[i]} 条")
        except Exception as exc:
            self.logger.debug(f"数据看板刷新失败: {exc}")

    def updateStats(self):
        """更新统计信息"""
        count = len(self.accounts_data)
        online_count = sum(1 for account in self.accounts_data if account.get("status") == 1)
        offline_count = sum(1 for account in self.accounts_data if account.get("status") in {0, 3})
        issue_count = max(0, count - online_count - offline_count)
        if hasattr(self, "store_filter_all"):
            self.store_filter_all.setText(f"全部店铺  {count}")
            self.store_filter_online.setText(f"● 在线  {online_count}")
            self.store_filter_offline.setText(f"● 离线  {offline_count}")
            self.store_filter_issue.setText(f"● 异常  {issue_count}")
        running_count = auto_reply_manager.get_running_count()
        try:
            from database.inbox_service import message_inbox_service
            dashboard = message_inbox_service.dashboard_snapshot()
        except Exception as exc:
            self.logger.warning(f"首页消息指标读取失败，显示未知: {exc}")
            dashboard = {}
        self.stats_label.setText(f"拼多多店铺账号  ·  共 {count} 个")
        self.running_stats_label.setText(f"自动回复运行中  ·  {running_count} 个")
        if hasattr(self, "metric_accounts"):
            self.metric_accounts.metric_value.setText(f"{count} 个")
            self.metric_accounts.metric_badge.set_state("ONLINE" if count else "OFFLINE")
        if hasattr(self, "metric_running"):
            self.metric_running.metric_value.setText(f"{running_count} 个运行中")
            self.metric_running.metric_badge.set_state("ONLINE" if running_count else "OFFLINE")
        if hasattr(self, "metric_issue"):
            issue_count = sum(
                1 for account in self.accounts_data
                if account.get("status") is None
                or account.get("status") not in {0, 1, 3}
            )
            self.metric_issue.metric_value.setText(f"{issue_count} 个")
            self.metric_issue.metric_badge.set_state("DEGRADED" if issue_count else "ONLINE")
            self.metric_issue.metric_badge.setText("需关注" if issue_count else "状态正常")
        if hasattr(self, "metric_today"):
            self.metric_today.metric_value.setText(str(dashboard.get("today_received", "—")))
        if hasattr(self, "metric_pending"):
            pending = dashboard.get("pending")
            self.metric_pending.metric_value.setText(str(pending) if pending is not None else "—")
            if pending is None:
                self.metric_pending.metric_badge.set_state("PLATFORM_SYNC_UNKNOWN")
                self.metric_pending.metric_badge.setText("数据不可用")
            elif int(pending or 0) > 0:
                self.metric_pending.metric_badge.set_state("DEGRADED")
                self.metric_pending.metric_badge.setText("待处理")
            else:
                self.metric_pending.metric_badge.set_state("ONLINE")
                self.metric_pending.metric_badge.setText("已清空")
        if hasattr(self, "metric_ai_rate"):
            rate = dashboard.get("ai_reply_rate")
            self.metric_ai_rate.metric_value.setText(f"{rate}%" if rate is not None else "—")
        self._refresh_manual_review_badge(total=dashboard.get("high_risk"))
        if hasattr(self, "metric_orders"):
            value = dashboard.get("order_inquiries")
            self.metric_orders.metric_value.setText(str(value) if value is not None else "—")
        if hasattr(self, "metric_satisfaction"):
            value = dashboard.get("satisfaction")
            self.metric_satisfaction.metric_value.setText(f"{value}%" if value is not None else "—")
        # 填充近7日趋势、消息分布、系统状态三块真实数据
        self._refresh_reference_panels()
        # Keep per-store KPI cards in step with the dashboard timer.  This is
        # deliberately after the global snapshot so a transient card query
        # failure can retain its previous label without affecting the page KPI.
        self._refresh_shop_stats()

    @staticmethod
    def _status_text(status_value) -> str:
        status_map = {
            0: "离线",
            1: "在线",
            3: "离线",
            None: "未验证"
        }
        return status_map.get(status_value, "未知")

    def _get_transfer_candidates_for_account(self, account_data: dict, include_platform: bool = True) -> list:
        """获取转人工候选；首屏可关闭平台查询以避免阻塞 UI。"""
        online_candidates = []
        shop_id = str(account_data.get("shop_id", ""))
        user_id = str(account_data.get("user_id", ""))
        channel_name = account_data.get("channel_name", "pinduoduo")

        if include_platform:
            try:
                from Channel.pinduoduo.utils.API.send_message import SendMessage

                sender = SendMessage(shop_id, user_id, channel_name)
                cs_list = sender.getAssignCsList()
                if cs_list and isinstance(cs_list, dict):
                    for candidate in build_transfer_candidates(shop_id, user_id, cs_list):
                        online_candidates.append(
                            {
                                "cs_uid": candidate["cs_uid"],
                                "username": candidate["username"],
                                "status_text": "在线",
                            }
                        )
            except Exception as e:
                self.logger.warning(f"获取平台在线客服列表失败，回退本地账号: {e}")

        if not online_candidates:
            same_shop_accounts = [
                item for item in self.accounts_data
                if item.get("channel_name") == channel_name
                and str(item.get("shop_id")) == shop_id
                and str(item.get("user_id")) != user_id
                and item.get("status") == 1
            ]
            for item in same_shop_accounts:
                online_candidates.append(
                    {
                        "cs_uid": f"cs_{shop_id}_{item.get('user_id')}",
                        "username": item.get("username"),
                        "status_text": "本地在线",
                    }
                )

        configured = db_manager.get_transfer_target(
            channel_name,
            shop_id,
            user_id,
        )
        configured_cs_uid = (
            normalize_cs_uid(shop_id, configured.get("target_user_id"))
            if configured else None
        )

        if configured and configured_cs_uid and not any(
            str(item.get("cs_uid")) == str(configured_cs_uid) for item in online_candidates
        ):
            online_candidates.append(
                {
                    "cs_uid": configured_cs_uid,
                    "username": configured.get("target_username") or str(configured_cs_uid),
                    "status_text": "当前不可选",
                }
            )

        return online_candidates

    def _apply_transfer_target_options(self, account_card: AutoReplyCard, include_platform: bool = True):
        """将转人工账号选项应用到卡片。"""
        account_data = account_card.account_data
        configured = db_manager.get_transfer_target(
            account_data.get("channel_name", "pinduoduo"),
            str(account_data.get("shop_id", "")),
            str(account_data.get("user_id", "")),
        )
        selected_cs_uid = (
            normalize_cs_uid(str(account_data.get("shop_id", "")), configured.get("target_user_id"))
            if configured else None
        )
        options = self._get_transfer_candidates_for_account(
            account_data, include_platform=include_platform
        )
        account_card.setTransferOptions(options, selected_cs_uid)

    def _sync_auto_reply_status(self):
        """同步自动回复状态"""
        try:
            updated_count = 0
            persisted_accounts = {
                (str(item.get("shop_id")), str(item.get("user_id"))): item
                for item in db_manager.get_all_accounts_with_details()
            }
            try:
                heartbeat_statuses = get_pdd_heartbeat_status_all()
            except Exception:
                heartbeat_statuses = {}

            for i in range(self.accounts_layout.count() - 1):
                widget = self.accounts_layout.itemAt(i).widget()
                if isinstance(widget, AutoReplyCard):
                    persisted = persisted_accounts.get((
                        str(widget.account_data.get("shop_id")),
                        str(widget.account_data.get("user_id")),
                    ))
                    if persisted and persisted.get("status") != widget.account_data.get("status"):
                        widget.updateStatus(persisted.get("status"))
                        updated_count += 1

                    is_running = auto_reply_manager.is_running(widget.account_data)
                    current_status = widget.auto_reply_status
                    health_state = self._platform_health_state(widget.account_data, heartbeat_statuses)
                    health_changed = health_state != getattr(widget, "platform_health_state", None)
                    widget.setPlatformHealth(
                        health_state,
                        render_label=False,
                    )
                    # Keep the worker state independent, but always refresh
                    # the label after a platform health transition.  Avoid
                    # resetting an in-progress start/stop label every poll.
                    if is_running != current_status or health_changed:
                        widget.setAutoReplyStatus(is_running)

                    if is_running != current_status:
                        if current_status and not is_running:
                            account_key = auto_reply_manager.account_key(widget.account_data)
                            if account_key in auto_reply_manager.running_accounts:
                                thread = auto_reply_manager.running_accounts[account_key]
                                if hasattr(thread, 'isRunning') and thread.isRunning():
                                    continue

                        self.logger.info(f"同步状态: {widget.account_data['username']} 从 {current_status} 更新为 {is_running}")
                        widget.setAutoReplyStatus(is_running)
                        self._apply_transfer_target_options(widget, include_platform=False)
                        updated_count += 1

            if updated_count > 0:
                self.logger.info(f"状态同步完成，更新了 {updated_count} 个账号的状态")
                self.updateStats()

        except Exception as e:
            self.logger.error(f"同步自动回复状态失败: {str(e)}")

    def reloadAccounts(self):
        """重新加载账号"""
        self.loadAccountsFromDB()

    def onTransferTargetChanged(self, account_data: dict, target_cs_uid, target_username: str):
        """保存转人工目标配置。"""
        try:
            shop_id = str(account_data.get("shop_id", ""))
            normalized_target_cs_uid = normalize_cs_uid(shop_id, target_cs_uid) if target_cs_uid else None
            success = db_manager.set_transfer_target(
                account_data.get("channel_name", "pinduoduo"),
                shop_id,
                str(account_data.get("user_id", "")),
                normalized_target_cs_uid,
                target_username,
            )
            if success:
                if normalized_target_cs_uid:
                    self.logger.info(
                        f"账号 '{account_data['username']}' 已设置优先转人工到 '{target_username}' ({normalized_target_cs_uid})"
                    )
                else:
                    self.logger.info(f"账号 '{account_data['username']}' 已清除优先转人工账号，恢复自动选择")
        except Exception as e:
            self.logger.error(f"保存转人工目标配置失败: {e}")

    def onStartAllAutoReply(self):
        """开始所有符合条件的账号的自动回复"""
        try:
            if not self._shipping_policy_ready():
                QMessageBox.warning(self, "基础发货规则未完成", "请先在设置中填写发货地、现货发出时限、预售规则和默认快递。")
                return
            eligible_accounts = [
                acc_data for acc_data in self.accounts_data
                if acc_data.get("status") == 1 and not auto_reply_manager.is_running(acc_data)
            ]

            if not eligible_accounts:
                QMessageBox.information(self, "提示", "没有符合条件的账号可以启动自动回复。\n\n(需要账号状态为'在线'且当前未在回复中)")
                return

            reply = QMessageBox.question(
                self,
                "确认开始",
                f"找到 {len(eligible_accounts)} 个可启动的账号。确定要全部开始自动回复吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )

            if reply == QMessageBox.StandardButton.No:
                return

            started_count = 0
            for account_data in eligible_accounts:
                success = auto_reply_manager.start_auto_reply(account_data)
                if success:
                    started_count += 1
                    self._connect_auto_reply_signals(account_data)

            self._update_all_cards_auto_reply_status()
            self.updateStats()

            QMessageBox.information(self, "操作完成", f"已成功为 {started_count} / {len(eligible_accounts)} 个账号启动自动回复。")

        except Exception as e:
            self.logger.error(f"开始所有自动回复失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"开始所有自动回复失败：{str(e)}")

    def start_all_silent(self):
        """启动所有已在线且未运行的账号，不弹窗。

        用于应用启动恢复：启动过程不能阻塞主界面，也不能打断用户操作。
        """
        if not getattr(self, "_automatic_restore_enabled", False):
            return 0
        if self._auto_reply_starting:
            self.logger.debug("自动回复巡检正在执行，跳过本次重复触发")
            return 0
        self._auto_reply_starting = True
        try:
            if not self._shipping_policy_ready():
                self.logger.warning("自动回复巡检：基础发货规则未完成，跳过启动")
                return 0
            # 自动回复页面通常不是启动时的默认页面，不能依赖 showEvent 才加载账号。
            persisted = db_manager.get_all_accounts_with_details()
            if persisted:
                persisted_by_key = {
                    (str(item.get("shop_id", "")), str(item.get("user_id", ""))): item
                    for item in persisted
                }
                if not self.accounts_data:
                    self.accounts_data[:] = list(persisted)
                    self.refreshAccountList()
                else:
                    for account_data in self.accounts_data:
                        latest = persisted_by_key.get(
                            (str(account_data.get("shop_id", "")), str(account_data.get("user_id", "")))
                        )
                        if latest:
                            account_data.update(latest)
                    known_keys = {
                        (str(item.get("shop_id", "")), str(item.get("user_id", "")))
                        for item in self.accounts_data
                    }
                    added = False
                    for key, latest in persisted_by_key.items():
                        if key not in known_keys:
                            self.accounts_data.append(dict(latest))
                            known_keys.add(key)
                            added = True
                    if added:
                        self.refreshAccountList()
            elif not self.accounts_data:
                self.logger.warning("自动回复巡检：数据库未返回账号，跳过本轮，不视为恢复成功")
                return 0
            else:
                self.logger.warning(
                    f"自动回复巡检：数据库暂时无账号结果，继续使用现有 {len(self.accounts_data)} 个账号快照"
                )
            eligible_accounts = [
                acc_data for acc_data in self.accounts_data
                if acc_data.get("status") == 1 and not auto_reply_manager.is_running(acc_data)
            ]
            started_count = 0
            for account_data in eligible_accounts:
                try:
                    if auto_reply_manager.start_auto_reply(account_data):
                        started_count += 1
                        self._connect_auto_reply_signals(account_data)
                except Exception as exc:
                    self.logger.warning(
                        f"启动账号自动回复失败（启动恢复继续处理其他账号）: "
                        f"{account_data.get('username', '')}, {exc}"
                    )
            # 巡检的职责是补启动意外停止的账号。所有账号都已运行时，
            # 不要再次刷新每张卡片的“转人工”平台列表，避免每 3 分钟
            # 对每个店铺重复请求 getAssignCsList 造成卡顿和无效日志。
            if started_count:
                self._update_all_cards_auto_reply_status(include_platform=False)
            self.updateStats()
            running_count = sum(1 for account in self.accounts_data
                                if auto_reply_manager.is_running(account))
            recovered_count = started_count
            failed_count = max(0, len(eligible_accounts) - started_count)
            if getattr(self, "_startup_initialization_pending", False):
                self.logger.info(
                    "自动回复启动任务已发起：账号总数 %s，任务已发起 %s，"
                    "认证/在线结果见健康快照"
                    % (len(self.accounts_data), recovered_count)
                )
                self._startup_initialization_pending = False
            elif eligible_accounts or recovered_count or failed_count:
                self.logger.info(
                    "自动回复恢复任务已发起：账号总数 %s，任务已发起 %s，"
                    "认证/在线结果见健康快照"
                    % (len(self.accounts_data), recovered_count)
                )
            else:
                self.logger.info(
                    "自动回复巡检完成：账号总数 %s，运行中 %s，需要恢复 %s，本轮恢复成功 %s，恢复失败 %s"
                    % (len(self.accounts_data), running_count, len(eligible_accounts),
                       recovered_count, failed_count)
                )
            self._startup_recovery_pending = False
            # 只有本轮确实发起了自动回复启动/恢复任务，才记录一次详细
            # 健康快照。周期巡检在所有账号已运行时保持安静，避免每几分钟
            # 重复写入整批店铺详情。
            if recovered_count or failed_count:
                QTimer.singleShot(3000, self._log_startup_health_snapshot)
            return started_count
        except Exception as exc:
            self.logger.error(f"启动恢复失败: {exc}")
            return 0
        finally:
            self._auto_reply_starting = False

    @staticmethod
    def _shipping_policy_ready() -> bool:
        """启动自动回复前确认公共发货规则完整有效。"""
        from config import get_config
        from core.shipping_policy import get_shipping_policy
        raw = get_config("shipping_policy", {})
        if not isinstance(raw, dict):
            return False
        policy = get_shipping_policy(raw)
        required = ("origin", "presale_rule", "carrier")
        return all(str(policy.get(key, "")).strip() for key in required) and 1 <= int(policy.get("dispatch_hours", 0)) <= 720

    def _log_startup_health_snapshot(self):
        """记录启动后的只读健康快照，不发送、不重试。"""
        try:
            from core.message_watchdog import inspect_accounts
            snapshot = inspect_accounts(self.accounts_data)
            self.logger.info(
                f"P0启动健康快照 total={snapshot['total']} counts={snapshot['counts']} "
                f"critical={snapshot['critical_shops']} errors={len(snapshot['errors'])}"
            )
        except Exception as exc:
            self.logger.warning(f"P0启动健康快照失败（不影响自动回复）: {exc}")

    def _log_runtime_health_snapshot(self):
        """运行中低频记录健康状态，避免异常静默。"""
        if not self.accounts_data:
            return
        try:
            from core.message_watchdog import inspect_accounts
            snapshot = inspect_accounts(self.accounts_data, log_details=False, log_snapshot=False)
            if snapshot["critical_shops"] or snapshot["errors"]:
                # Keep the first alert and any state transition, but avoid
                # rewriting the same warning every minute while an account
                # remains offline.  A changed shop list/error/count is still
                # emitted immediately for operator visibility.
                signature = (
                    tuple(snapshot["critical_shops"]),
                    tuple((item.get("shop_id"), item.get("error")) for item in snapshot["errors"]),
                    tuple(sorted(snapshot["counts"].items())),
                )
                if signature != self._last_health_alert_signature:
                    self.logger.warning(
                        f"P0运行健康告警 critical={snapshot['critical_shops']} "
                        f"errors={snapshot['errors']} counts={snapshot['counts']}"
                    )
                self._last_health_alert_signature = signature
            else:
                if self._last_health_alert_signature is not None:
                    self.logger.info(f"P0运行健康恢复 counts={snapshot['counts']}")
                self._last_health_alert_signature = None
                self.logger.debug(f"P0运行健康巡检 counts={snapshot['counts']}")
        except Exception as exc:
            self.logger.warning(f"P0运行健康巡检失败（不影响自动回复）: {exc}")

    def stopAllAutoReply(self):
        """停止所有自动回复"""
        try:
            running_count = auto_reply_manager.get_running_count()

            if running_count == 0:
                QMessageBox.information(self, "提示", "当前没有正在运行的自动回复")
                return

            reply = QMessageBox.question(
                self,
                "确认停止",
                f"确定要停止所有 {running_count} 个正在运行的自动回复吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )

            if reply == QMessageBox.StandardButton.Yes:
                auto_reply_manager.stop_all()
                self._update_all_cards_auto_reply_status()
                self.updateStats()
                QMessageBox.information(self, "成功", "已停止所有自动回复")

        except Exception as e:
            self.logger.error(f"停止所有自动回复失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"停止所有自动回复失败：{str(e)}")

    def _update_all_cards_auto_reply_status(self, include_platform: bool = True):
        """更新所有卡片的自动回复状态。

        启动巡检只更新本地状态，避免在后台连接建立阶段重复请求平台客服列表；
        手动上下线路径保留默认的完整刷新行为。
        """
        try:
            try:
                heartbeat_statuses = get_pdd_heartbeat_status_all()
            except Exception:
                heartbeat_statuses = {}
            for i in range(self.accounts_layout.count() - 1):
                widget = self.accounts_layout.itemAt(i).widget()
                if isinstance(widget, AutoReplyCard):
                    is_running = auto_reply_manager.is_running(widget.account_data)
                    if hasattr(widget, "setPlatformHealth"):
                        widget.setPlatformHealth(
                            self._platform_health_state(widget.account_data, heartbeat_statuses),
                            render_label=False,
                        )
                    widget.setAutoReplyStatus(is_running)
                    self._apply_transfer_target_options(widget, include_platform=include_platform)

        except Exception as e:
            self.logger.error(f"更新卡片状态失败: {str(e)}")

    def onAccountOnline(self, account_data: dict):
        """账号上线回调：扫码成功后才尝试设置平台在线。"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("online", True)

            db_manager.update_account_status(
                account_data["channel_name"],
                account_data["shop_id"],
                account_data["user_id"],
                3,
            )
            if account_card:
                account_card.updateStatus(3)

            from ui.user_ui import LoginThread
            self.qr_thread = LoginThread({**account_data, "password": ""})
            self.qr_thread.login_finished.connect(
                lambda result, current=account_data: self.onQRReloginFinished(current, result)
            )
            self.qr_thread.start()

        except Exception as e:
            self.logger.error(f"启动上线操作失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"启动上线操作失败：{str(e)}")

    def onQRReloginFinished(self, account_data: dict, result):
        """扫码登录完成后更新 cookies，再请求平台上线。"""
        if not result or not result.get("cookies"):
            self.onQRReloginFailed(account_data, "扫码登录未成功")
            return

        try:
            cookies_updated = db_manager.update_account_cookies(
                channel_name=account_data["channel_name"],
                shop_id=account_data["shop_id"],
                user_id=account_data["user_id"],
                cookies=result["cookies"],
            )
            if not cookies_updated:
                self.onQRReloginFailed(account_data, "cookies 保存失败")
                return

            account_data["cookies"] = result["cookies"]
            self.status_thread = SetStatusThread(account_data, 1)
            self.status_thread.status_set_success.connect(self.onStatusSetSuccess)
            self.status_thread.status_set_failed.connect(self.onStatusSetFailed)
            self.status_thread.start()
        except Exception as e:
            self.onQRReloginFailed(account_data, str(e))

    def onQRReloginFailed(self, account_data: dict, error_message: str):
        """扫码失败时保持离线。"""
        db_manager.update_account_status(
            account_data["channel_name"],
            account_data["shop_id"],
            account_data["user_id"],
            3,
        )
        account_card = self.findAccountCard(account_data)
        if account_card:
            account_card.setButtonLoading("online", False)
            account_card.updateStatus(3)
        self.logger.warning(f"账号 '{account_data.get('username')}' 扫码登录失败，已保持离线: {error_message}")
        QMessageBox.warning(self, "登录失败", f"扫码登录失败，账号保持离线：{error_message}")

    def onAccountOffline(self, account_data: dict):
        """账号离线回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("offline", True)

            self.status_thread = SetStatusThread(account_data, 3)
            self.status_thread.status_set_success.connect(self.onStatusSetSuccess)
            self.status_thread.status_set_failed.connect(self.onStatusSetFailed)
            self.status_thread.start()

        except Exception as e:
            self.logger.error(f"启动离线操作失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"启动离线操作失败：{str(e)}")

    def findAccountCard(self, account_data: dict):
        """查找对应的账号卡片"""
        for i in range(self.accounts_layout.count() - 1):
            widget = self.accounts_layout.itemAt(i).widget()
            if isinstance(widget, AutoReplyCard) and widget.account_data == account_data:
                return widget
        return None

    def onStatusSetSuccess(self, account_data: dict, new_status: int):
        """状态设置成功回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("online", False)
                account_card.setButtonLoading("offline", False)

            self.updateCardStatus(account_data, new_status)
            self._refresh_transfer_options_for_all_cards()

            status_text = "在线" if new_status == 1 else "离线"
            self.logger.info(f"账号 '{account_data['username']}' 已成功设置为{status_text}状态")

        except Exception as e:
            self.logger.error(f"处理状态设置成功回调失败: {str(e)}")

    def onStatusSetFailed(self, account_data: dict, error_message: str):
        """状态设置失败回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("online", False)
                account_card.setButtonLoading("offline", False)
                account_card.updateStatus(3)

            db_manager.update_account_status(
                account_data["channel_name"],
                account_data["shop_id"],
                account_data["user_id"],
                3,
            )

            self.logger.error(f"设置账号 '{account_data['username']}' 状态失败：{error_message}")
            QMessageBox.warning(self, "失败", f"设置账号 '{account_data['username']}' 状态失败：{error_message}")

        except Exception as e:
            self.logger.error(f"处理状态设置失败回调失败: {str(e)}")

    def _refresh_transfer_options_for_all_cards(self):
        """刷新所有卡片的转人工账号选项。"""
        for i in range(self.accounts_layout.count() - 1):
            widget = self.accounts_layout.itemAt(i).widget()
            if isinstance(widget, AutoReplyCard):
                self._apply_transfer_target_options(widget)

    def onAutoReplyToggle(self, account_data: dict):
        """自动回复开关回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if not account_card:
                self.logger.error("找不到对应的账号卡片")
                return

            current_status = auto_reply_manager.is_running(account_data)

            if current_status:
                self._stop_auto_reply(account_data, account_card)
            else:
                self._start_auto_reply(account_data, account_card)

        except Exception as e:
            self.logger.error(f"自动回复开关操作失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"自动回复操作失败：{str(e)}")

    def _start_auto_reply(self, account_data: dict, account_card):
        """启动自动回复"""
        try:
            if account_data.get("status") != 1:
                QMessageBox.warning(self, "提示", "账号必须先上线才能开始自动回复！")
                return

            account_card.auto_reply_btn.setText("启动中...")
            account_card.auto_reply_btn.setEnabled(False)

            success = auto_reply_manager.start_auto_reply(account_data)

            if success:
                account_card.setAutoReplyStatus(True)
                self.logger.info(f"账号 '{account_data['username']}' 自动回复启动成功")
                self._connect_auto_reply_signals(account_data)
            else:
                account_card.auto_reply_btn.setText("开始回复")
                account_card.auto_reply_btn.setEnabled(True)
                QMessageBox.warning(self, "失败", f"启动账号 '{account_data['username']}' 自动回复失败！")

        except Exception as e:
            self.logger.error(f"启动自动回复失败: {str(e)}")
            account_card.auto_reply_btn.setText("开始回复")
            account_card.auto_reply_btn.setEnabled(True)
            QMessageBox.critical(self, "错误", f"启动自动回复失败：{str(e)}")

    def _stop_auto_reply(self, account_data: dict, account_card):
        """停止自动回复"""
        try:
            account_card.auto_reply_btn.setText("停止中...")
            account_card.auto_reply_btn.setEnabled(False)

            success = auto_reply_manager.stop_auto_reply(account_data)
            account_card.setAutoReplyStatus(False)

            if success:
                self.logger.info(f"账号 '{account_data['username']}' 自动回复停止成功")
            else:
                self.logger.warning(f"账号 '{account_data['username']}' 自动回复停止可能未完全成功")

            self.updateStats()

        except Exception as e:
            self.logger.error(f"停止自动回复失败: {str(e)}")
            account_card.setAutoReplyStatus(False)
            QMessageBox.critical(self, "错误", f"停止自动回复失败：{str(e)}")
            self.updateStats()

    def _connect_auto_reply_signals(self, account_data: dict):
        """连接自动回复相关信号"""
        try:
            account_key = auto_reply_manager.account_key(account_data)

            if account_key in auto_reply_manager.running_accounts:
                thread = auto_reply_manager.running_accounts[account_key]

                thread.connection_success.connect(
                    lambda: self._on_auto_reply_success(account_data)
                )
                thread.connection_failed.connect(
                    lambda error: self._on_auto_reply_failed(account_data, error)
                )

        except Exception as e:
            self.logger.error(f"连接自动回复信号失败: {str(e)}")

    def _on_auto_reply_success(self, account_data: dict):
        """自动回复连接成功回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.auto_reply_btn.setText("停止回复")
                account_card.auto_reply_btn.setEnabled(True)

            self.logger.info(f"账号 '{account_data['username']}' 自动回复连接成功")
            self.updateStats()

        except Exception as e:
            self.logger.error(f"处理自动回复成功回调失败: {str(e)}")

    def _on_auto_reply_failed(self, account_data: dict, error: str):
        """自动回复连接失败回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setAutoReplyStatus(False)
                account_card.auto_reply_btn.setText("开始回复")
                account_card.auto_reply_btn.setEnabled(True)
                if "AUTH_EXPIRED" in str(error):
                    account_data["status"] = 3
                    db_manager.update_account_status(
                        account_data.get("channel_name", "pinduoduo"),
                        account_data.get("shop_id"),
                        account_data.get("user_id"),
                        3,
                    )
                    account_card.updateStatus(3)

            self.logger.error(f"账号 '{account_data['username']}' 自动回复连接失败: {error}")
            QMessageBox.warning(self, "连接失败", f"账号 '{account_data['username']}' 自动回复连接失败：{error}")
            self.updateStats()

        except Exception as e:
            self.logger.error(f"处理自动回复失败回调失败: {str(e)}")

    def updateCardStatus(self, account_data: dict, new_status: int):
        """更新卡片状态"""
        for i in range(self.accounts_layout.count() - 1):
            widget = self.accounts_layout.itemAt(i).widget()
            if isinstance(widget, AutoReplyCard) and widget.account_data == account_data:
                widget.updateStatus(new_status)
                break


__all__ = ['AutoReplyUI']
