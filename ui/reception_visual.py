"""Measured OneDesk shell colors, from 2026-10-26 ColorResources BAML.

Only UI appearance. No login, model, account or send-state changes.
"""

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QCheckBox


class ReceptionSwitch(QCheckBox):
    """Measured shop-management switches, with native checkbox semantics."""
    def __init__(self, label, parent=None, *, size=(36, 20)):
        super().__init__(parent)
        self.setFixedSize(*size)
        self.setAccessibleName(label)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setOpacity(1.0 if self.isEnabled() else 0.5)
        painter.setBrush(QColor(PALETTE['StatusOnline'] if self.isChecked() else PALETTE['StatusOffline']))
        width, height = self.width(), self.height()
        radius = height / 2
        thumb = height - 4
        painter.drawRoundedRect(QRectF(0, 0, width, height), radius, radius)
        painter.setBrush(QColor('white'))
        painter.drawEllipse(QRectF(width - thumb - 2 if self.isChecked() else 2, 2, thumb, thumb))
        if self.property("showAiMark") is True:
            # The label distinguishes the AI preference from the adjacent
            # auto-reception switch, without changing checkbox semantics.
            mark_width = width - thumb - 4
            mark_left = 2 if self.isChecked() else thumb + 2
            font = painter.font()
            font.setPixelSize(8)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor('white'))
            painter.drawText(QRectF(mark_left, 0, mark_width, height),
                             Qt.AlignmentFlag.AlignCenter,
                             '?' if self.property('aiPreferenceUnknown') is True else 'AI')
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor(PALETTE['BrandDarkColor']))
            painter.drawRoundedRect(QRectF(0.5, 0.5, width - 1, height - 1), radius, radius)

PALETTE = {'BrandColor': '#4265F5', 'BrandLightColor': '#7489F7', 'BrandDarkColor': '#3D5BD6', 'BgPrimary': '#F3F7FC', 'BgSecondary': '#FFFFFF', 'BgSidebar': '#FFFFFF', 'BgTopBar': '#FFFFFF', 'BgHover': '#E8F1FB', 'BgSelected': '#D6E7F8', 'BgPlatformHover': '#EBF8F2', 'TextPlatformHover': '#3DBD7D', 'BorderDivider': '#F0F0F0', 'TextPrimary': '#142235', 'TextSecondary': '#66758A', 'TextMuted': '#9AA5B1', 'StatusOnline': '#52C41A', 'StatusDuty': '#FAAD14', 'StatusOffline': '#BFBFBF', 'StatusError': '#F5222D', 'BorderColor': '#D7E3F0'}

def apply_reception_palette(widget):
    p = PALETTE
    widget.setStyleSheet(widget.styleSheet() + f"""
        QFrame#{widget.objectName()} {{ background:{p['BgPrimary']}; color:{p['TextPrimary']}; }}
        QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {{
            background:{p['BgSecondary']}; color:{p['TextPrimary']};
            border:1px solid {p['BorderColor']}; border-radius:4px;
        }}
        QTableWidget, QListWidget {{ background:{p['BgSecondary']}; color:{p['TextPrimary']};
            border:1px solid {p['BorderColor']}; selection-background-color:{p['BgSelected']}; }}
        QHeaderView::section {{ background:{p['BgPrimary']}; color:{p['TextPrimary']};
            border-bottom:1px solid {p['BorderColor']}; }}
        QPushButton {{ color:{p['TextPrimary']}; background:{p['BgSecondary']};
            border:1px solid {p['BorderColor']}; border-radius:4px; }}
        QPushButton:hover {{ background:{p['BgHover']}; }}
        QPushButton:disabled {{ color:{p['TextMuted']}; }}
        QPushButton#save-reception-rule {{ background:{p['BrandColor']}; color:white; }}
    """)
