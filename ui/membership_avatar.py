# -*- coding: utf-8 -*-
"""Member avatar for the title bar.

Generates a stable per-member gradient disc from the phone number (each
account lands on a different palette entry, so the header no longer shows
a fixed "客" placeholder). Falls back to the neutral placeholder when no
account is signed in.
"""
import hashlib

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import QGraphicsDropShadowEffect, QWidget

# Curated pairs: light -> deep, all readable behind white glyphs.
_PALETTE = (
    (QColor("#6E8BFF"), QColor("#4E6EF2")),
    (QColor("#A78BFA"), QColor("#7C3AED")),
    (QColor("#38BDF8"), QColor("#0284C7")),
    (QColor("#34D399"), QColor("#059669")),
    (QColor("#2DD4BF"), QColor("#0D9488")),
)


def _palette_for(seed):
    """Deterministic palette pick so one account always gets one color."""
    try:
        digest = hashlib.md5(str(seed).encode("utf-8")).hexdigest()
        return _PALETTE[int(digest[:8], 16) % len(_PALETTE)]
    except Exception:
        return _PALETTE[0]


class MemberAvatar(QWidget):
    """36px gradient avatar with the member's initial."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._top = QColor("#E8F0FF")
        self._bottom = QColor("#D6E4FF")
        self._glyph = "客"
        self._member = False
        self.setFixedSize(36, 36)
        halo = QGraphicsDropShadowEffect(self)
        halo.setBlurRadius(6)
        halo.setOffset(0, 1)
        halo.setColor(QColor(36, 62, 140, 40))
        self.setGraphicsEffect(halo)

    def set_member(self, phone, glyph="会"):
        """Gradient disc derived from the phone number."""
        top, bottom = _palette_for(phone)
        self._top, self._bottom = top, bottom
        self._glyph = glyph or "会"
        self._member = True
        self.setToolTip("会员：" + self._glyph)
        self.update()

    def set_placeholder(self, glyph="客"):
        self._top = QColor("#E8F0FF")
        self._bottom = QColor("#D6E4FF")
        self._glyph = glyph or "客"
        self._member = False
        self.setToolTip("")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1.0, 1.0, 34.0, 34.0)

        grad = QLinearGradient(QPointF(6, 4), QPointF(30, 32))
        grad.setColorAt(0.0, self._top)
        grad.setColorAt(1.0, self._bottom)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(rect)

        if self._member:
            # Thin white inner ring keeps the disc crisp on any background.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 200), 1.6))
            painter.drawEllipse(QRectF(2.2, 2.2, 31.6, 31.6))

        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(14 if len(self._glyph) > 1 else 15)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF") if self._member else QColor("#4E6EF2"))
        painter.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter,
                         self._glyph[:1])
