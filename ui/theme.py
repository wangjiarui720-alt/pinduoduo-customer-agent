# -*- coding: utf-8 -*-
"""多多智能客服全局视觉主题与公共 UI 组件。

本模块只负责视觉层：颜色、字体、玻璃面板和状态标签。
它不读取业务状态，也不触碰消息、数据库或平台连接逻辑。
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
import os

from PyQt6.QtCore import Qt, QRectF, QLineF, QEvent, QPointF
from PyQt6.QtGui import (QColor, QFont, QFontDatabase, QLinearGradient, QRadialGradient,
                         QPainter, QPainterPath, QPen, QPixmap)
from PyQt6.QtWidgets import QFrame, QLabel, QGraphicsDropShadowEffect, QSizePolicy, QWidget
from qfluentwidgets import setThemeColor, setTheme, Theme
from utils.runtime_path import get_resource_path


@dataclass(frozen=True)
class ThemeTokens:
    """集中管理的主题 token，供页面和组件复用。"""

    deep_sea: str = "#102A43"
    deep_sea_2: str = "#142235"
    mist: str = "#F3F7FC"
    mist_blue: str = "#E8F1FB"
    panel: str = "#FDFEFF"
    panel_glass: str = "rgba(255, 255, 255, 0.68)"
    text: str = "#142235"
    muted: str = "#66758A"
    subtle: str = "#9AA5B1"  # 最浅副文本 / 空态占位 / 图表刻度
    border: str = "#D7E3F0"
    cyan: str = "#2D82EE"  # 兼容旧 token 名称，视觉统一蓝色。
    blue: str = "#4265F5"
    violet: str = "#7668E8"
    online: str = "#197A67"
    success: str = "#197A67"  # 成功 / 已处理 / 已学习（与在线态同源）
    pending: str = "#B87916"
    # Operational warnings use a calm amber rather than alarm red.  The
    # wording/state still carries severity, while the dashboard remains
    # readable when several offline shops are present.
    danger: str = "#9A6414"
    shadow: str = "rgba(17, 48, 84, 0.14)"


TOKENS = ThemeTokens()

__all__ = [
    "APP_QSS",
    "TOKENS",
    "ThemeTokens",
    "GlassPanel",
    "WorkbenchBackground",
    "StatusBadge",
    "apply_theme",
    "preferred_font",
    "get_ui_asset",
]


STATE_STYLES = {
    "ONLINE": (TOKENS.online, "在线"),
    "OFFLINE": (TOKENS.muted, "离线"),
    "AUTH_EXPIRED": (TOKENS.danger, "需重新登录"),
    "PLATFORM_SYNC_UNKNOWN": (TOKENS.pending, "平台同步未知"),
    "SENT_UNVERIFIED": (TOKENS.pending, "待确认发送"),
    "DEGRADED": (TOKENS.pending, "服务降级"),
    "RECOVERING": (TOKENS.blue, "正在恢复"),
    "CRITICAL": (TOKENS.danger, "严重异常"),
}


APP_QSS = f"""
QMainWindow, FluentWindow, QDialog {{
    background: transparent;
    color: {TOKENS.text};
}}
VutideTitleBar {{
    background: rgba(241, 248, 255, 0.94);
    border-bottom: 1px solid #D6E7F8;
}}
VutideTitleBar QLineEdit#global-search {{
    background: rgba(255, 255, 255, 0.84);
    border: 1px solid #C8DDF4;
    border-radius: 10px;
    color: #142235;
    padding: 7px 12px;
}}
VutideTitleBar QPushButton#titlebar-ai {{
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid #C6DDF7;
    border-radius: 10px;
    color: #174D91;
    font-weight:600;
}}
VutideTitleBar QLabel#titlebar-sync {{ color: #B87916; font-weight:600; }}
VutideTitleBar QLabel#titlebar-account {{ color: #142235; font-weight:600; }}
NavigationInterface {{
    background: #F0F4FD;
    border-right: 1px solid #E1E7F0;
}}
NavigationInterface NavigationPanel {{
    background: #F0F4FD;
}}
NavigationInterface NavigationTreeWidget {{ background: transparent; }}
NavigationInterface NavigationTreeWidget::item {{
    color: #66758A; border-radius: 5px; margin: 3px 6px; padding: 8px 6px;
}}
NavigationInterface NavigationTreeWidget::item:hover {{
    background: #E6EDFC; color: #2864E8;
}}
NavigationInterface NavigationTreeWidget::item:selected {{
    background: #E2EBFF; color: #2864E8; font-weight:600;
    border: 1px solid #CEDBFC;
}}
QToolTip {{
    color: {TOKENS.text}; background: #FFFFFF; border: 1px solid {TOKENS.border};
    padding: 6px 8px;
}}
QMessageBox {{
    background: #FFFFFF; color: #1B2938;
}}
QMessageBox QLabel {{ color: #1B2938; background: transparent; }}
QMessageBox QPushButton {{
    background: #4265F5; color: white; border: none;
    padding: 6px 16px; border-radius: 4px; min-width: 60px;
}}
QMessageBox QPushButton:hover {{ background: #1A75E0; }}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox {{
    color: {TOKENS.text}; background: rgba(255, 255, 255, 0.92);
    border: 1px solid {TOKENS.border}; border-radius: 9px; padding: 7px 9px;
    selection-background-color: #BFD8FA;
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border: 1px solid {TOKENS.blue}; background: #FFFFFF;
}}
QPushButton {{
    color: #1F5EA8; background: #EAF3FF;
    border: 1px solid #A7C7EB; border-radius: 8px; padding: 7px 12px; font-size: 13px;
}}
QPushButton:hover {{ color: #164D8F; background: #DCEBFF; border-color: #6FA5E3; }}
QPushButton:pressed {{ background: #C7DEFA; border-color: #4F8ED4; }}
QPushButton:disabled {{ color: #A7B4C3; background: #F1F4F8; border-color: #E2E8EF; }}
/* QFluentWidgets 的具体控件类需要单独声明，确保主操作按钮稳定呈蓝色。 */
PushButton, PushButton#pushButton {{
    color: #1F5EA8; background: #EAF3FF;
    border: 1px solid #A7C7EB; border-radius: 8px; padding: 7px 12px; font-size: 13px;
}}
PushButton:hover {{ color: #164D8F; background: #DCEBFF; border-color: #6FA5E3; }}
PushButton:pressed {{ background: #C7DEFA; border-color: #4F8ED4; }}
PrimaryPushButton {{
    color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2675D8, stop:1 #216BD6); border: 1px solid #216BD6;
    border-radius: 8px; padding: 7px 14px; font-weight:600; font-size: 13px;
}}
PrimaryPushButton:hover {{ color: #FFFFFF; background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #5AA2F8, stop:1 #2C78DE); border-color: #2C78DE; }}
PrimaryPushButton:pressed {{ color: #FFFFFF; background: #1D5EBE; border-color: #1D5EBE; }}
QScrollBar:vertical {{ width: 8px; background: transparent; margin: 4px 0; }}
QScrollBar::handle:vertical {{ background: #B8CDE3; border-radius: 4px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: #7EA7D2; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}

/* 次级业务页共享观潮工作台的背景与控件语言；不触碰页面的数据/提交逻辑。 */
QFrame#补偿策略, QFrame#自动回复策略, QFrame#关键词管理,
QFrame#聊天学习, QFrame#设置, QFrame#评价恢复任务 {{
    background: transparent;
    color: {TOKENS.text};
}}
QFrame#补偿策略 QLabel, QFrame#自动回复策略 QLabel,
QFrame#关键词管理 QLabel, QFrame#聊天学习 QLabel, QFrame#设置 QLabel,
QFrame#评价恢复任务 QLabel {{ color: #142235; }}
QFrame#补偿策略 QLineEdit, QFrame#自动回复策略 QLineEdit,
QFrame#关键词管理 QLineEdit, QFrame#聊天学习 QLineEdit,
QFrame#设置 QLineEdit, QFrame#评价恢复任务 QLineEdit,
QFrame#聊天学习 QTableWidget, QFrame#关键词管理 QTableWidget {{
    background: rgba(255,255,255,0.68);
    border: 1px solid #D7E3F0;
    border-radius: 10px;
}}
QFrame#补偿策略 QPushButton, QFrame#自动回复策略 QPushButton,
QFrame#关键词管理 QPushButton, QFrame#聊天学习 QPushButton,
QFrame#设置 QPushButton {{ min-height: 32px; border-radius: 8px; }}
"""


@cache
def _register_windows_chinese_font() -> tuple[str, ...]:
    windows_dir = os.environ.get("WINDIR")
    if os.name != "nt" or not windows_dir:
        return ()
    path = Path(windows_dir) / "Fonts" / "msyh.ttc"
    if not path.is_file():
        return ()
    font_id = QFontDatabase.addApplicationFont(str(path))
    return tuple(QFontDatabase.applicationFontFamilies(font_id)) if font_id >= 0 else ()


def preferred_font(size: int = 10, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """Choose a Chinese UI font, including on Windows offscreen surfaces."""
    families = QFontDatabase.families()
    for name in ("PingFang SC", "PingFang HK", "Microsoft YaHei UI", "Microsoft YaHei", "DengXian", "SimSun",
                 "Noto Sans CJK SC"):
        if name in families:
            return QFont(name, size, weight)
    registered = _register_windows_chinese_font()
    return QFont(registered[0] if registered else "Segoe UI", size, weight)


def get_ui_asset(name: str):
    """Resolve a bundled UI asset in source and PyInstaller runtimes."""
    return get_resource_path(f"assets/{name}")


def apply_theme(widget) -> None:
    """把全局 QSS 和字体应用到窗口或 QApplication。"""
    # QFluent 的图标、选中态和新建控件使用同一强调色，避免回退到默认青色。
    setTheme(Theme.LIGHT, save=False)
    setThemeColor(TOKENS.blue, save=False)
    widget.setFont(preferred_font(10))
    widget.setStyleSheet(APP_QSS)


class GlassPanel(QFrame):
    """兼容既有组件名的白色工作面板。"""

    def __init__(self, parent=None, *, accent: str = TOKENS.cyan):
        super().__init__(parent)
        self.accent = QColor(accent)
        self.setObjectName("glass-panel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor("#E3E8F0"), 1))
            painter.drawRoundedRect(rect, 6, 6)
            # 不调用 QFrame 默认背景绘制，避免重复绘制和离屏闪烁。
        finally:
            painter.end()


class WorkbenchBackground(QWidget):
    """观潮工作台共享大画布。

    画布位于 QFluent 的 stacked view 底层，所有页面卡片使用半透明白色
    玻璃层透出它。这里仅绘制静态渐变、宽幅潮汐流线和低对比科技网格，
    不使用动画，窗口缩放时按内容区重绘即可。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("vutide-workbench-background")
        self._content_image = QPixmap(str(get_ui_asset("vutide_content_background.png")))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        if parent is not None:
            parent.installEventFilter(self)
            self.setGeometry(parent.rect())
        self.lower()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
            self.update()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        if self.width() <= 0 or self.height() <= 0:
            return
        rect = QRectF(self.rect())
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

            # 优先使用提供的浅蓝波纹素材，按 cover/center crop 等比铺满；
            # 素材不可用时再回退到同色系渐变。
            # The supplied wave artwork is intentionally subdued so the
            # content hierarchy remains as light as the reference board.
            painter.fillRect(rect, QColor(248, 252, 255, 255))
            if not self._content_image.isNull():
                scale = max(self.width() / self._content_image.width(),
                            self.height() / self._content_image.height())
                source_width = self.width() / scale
                source_height = self.height() / scale
                source = QRectF((self._content_image.width() - source_width) / 2,
                                (self._content_image.height() - source_height) / 2,
                                source_width, source_height)
                painter.setOpacity(0.30)
                painter.drawPixmap(QRectF(self.rect()), self._content_image, source)
                painter.setOpacity(1.0)
            else:
                base = QLinearGradient(rect.topLeft(), rect.bottomRight())
                base.setColorAt(0.0, QColor(239, 248, 255, 255))
                base.setColorAt(0.42, QColor(249, 252, 255, 255))
                base.setColorAt(0.74, QColor(230, 244, 255, 255))
                base.setColorAt(1.0, QColor(233, 237, 255, 255))
                painter.fillRect(rect, base)

            # 顶部冷青光晕与右下淡紫光晕，形成参考图的广域空气感。
            for center, radius, inner, outer in (
                (QPointF(rect.width() * 0.68, rect.height() * 0.03), rect.width() * 0.72,
                 QColor(122, 205, 255, 26), QColor(122, 205, 255, 0)),
                (QPointF(rect.width() * 0.92, rect.height() * 0.88), rect.width() * 0.58,
                 QColor(140, 133, 246, 18), QColor(140, 133, 246, 0)),
            ):
                glow = QRadialGradient(center, max(160.0, radius))
                glow.setColorAt(0.0, inner)
                glow.setColorAt(1.0, outer)
                painter.fillRect(rect, glow)

            # 右下宽幅科技网格，透明度很低，保持内容可读性。
            tech_left = rect.width() * 0.48
            tech_top = rect.height() * 0.48
            tech_rect = QRectF(tech_left, tech_top, rect.width() - tech_left, rect.height() - tech_top)
            grid_pen = QPen(QColor(82, 155, 224, 12), 1)
            painter.setPen(grid_pen)
            step = 30
            x = tech_rect.left()
            while x <= tech_rect.right():
                painter.drawLine(int(x), int(tech_rect.top()), int(x), int(tech_rect.bottom()))
                x += step
            y = tech_rect.top()
            while y <= tech_rect.bottom():
                painter.drawLine(int(tech_rect.left()), int(y), int(tech_rect.right()), int(y))
                y += step

            # 轻量电路线和节点，只落在右下空白区。
            route_pen = QPen(QColor(50, 147, 224, 30), 1.2)
            painter.setPen(route_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for idx in range(4):
                path = QPainterPath()
                start_x = tech_rect.left() + 28 + idx * 62
                start_y = tech_rect.bottom() - 34 - idx * 27
                path.moveTo(start_x, start_y)
                path.lineTo(start_x + 74, start_y)
                path.lineTo(start_x + 96, start_y - 20)
                path.lineTo(min(tech_rect.right() - 22, start_x + 170), start_y - 20)
                painter.drawPath(path)
                node_x = min(tech_rect.right() - 25, start_x + 170)
                painter.setBrush(QColor(50, 147, 224, 46))
                painter.drawEllipse(QRectF(node_x - 3, start_y - 23, 6, 6))
                painter.setBrush(Qt.BrushStyle.NoBrush)

            # 宽幅潮汐流线，作为背景的主识别元素而不是卡片装饰。
            for idx, alpha in enumerate((34, 22, 14)):
                wave = QPainterPath()
                y = rect.bottom() - 110 - idx * 44
                wave.moveTo(rect.left() + rect.width() * 0.30, y + 24)
                wave.cubicTo(rect.left() + rect.width() * 0.48, y - 54,
                             rect.left() + rect.width() * 0.61, y + 70,
                             rect.left() + rect.width() * 0.79, y - 2)
                wave.cubicTo(rect.left() + rect.width() * 0.88, y - 36,
                             rect.left() + rect.width() * 0.95, y + 28,
                             rect.right() - 18, y - 2)
                painter.setPen(QPen(QColor(66, 152, 239, alpha), 1.35))
                painter.drawPath(wave)

            # 远处半环/雷达构图，呼应观潮 Logo 的旋涡形态。
            arc_rect = QRectF(rect.right() - 220, rect.top() + 66, 132, 132)
            painter.setPen(QPen(QColor(88, 121, 224, 16), 1.4))
            painter.drawArc(arc_rect, 26 * 16, 220 * 16)
            painter.setPen(QPen(QColor(51, 163, 228, 12), 1))
            painter.drawArc(arc_rect.adjusted(18, 18, -18, -18), 198 * 16, 214 * 16)
        finally:
            painter.end()


class StatusBadge(QLabel):
    """统一显示真实状态词典，颜色之外始终保留文字。"""

    def __init__(self, state: str, parent=None):
        super().__init__(parent)
        self.set_state(state)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(26)
        self.setContentsMargins(9, 2, 9, 2)

    def set_state(self, state: str) -> None:
        key = str(state or "PLATFORM_SYNC_UNKNOWN").upper()
        color, label = STATE_STYLES.get(key, (TOKENS.muted, key))
        self.setText(label)
        self.setProperty("state", key)
        rgb = QColor(color)
        self.setStyleSheet(
            f"QLabel {{ color: {color}; background: rgba({rgb.red()}, {rgb.green()}, {rgb.blue()}, 24); "
            f"border: 1px solid rgba({rgb.red()}, {rgb.green()}, {rgb.blue()}, 85); "
            "border-radius: 13px; padding: 3px 9px; }"
        )
