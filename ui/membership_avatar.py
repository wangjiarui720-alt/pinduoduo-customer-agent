# -*- coding: utf-8 -*-
"""Member avatar for the title bar.

A self-contained set of twelve drawn characters (cat / bear / bunny
variants with different palettes and expressions) so every member gets a
recognisable, stable face without any network fetch or third-party asset
licensing. The character is picked by hashing the phone number; the
neutral placeholder is a plain disc with the old glyph.
"""
import hashlib

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QLinearGradient, QPainter, QPainterPath,
                         QPen, QPixmap)
from PyQt6.QtWidgets import QGraphicsDropShadowEffect, QWidget

# (bg_top, bg_bottom, ears, eyes, mouth, blush)
_CHARACTERS = (
    ("#FFE0B2", "#F5A623", "cat",  "dot",   "smile", True),    # 橘猫
    ("#EDD9C6", "#C89F7B", "bear", "dot",   "o",     False),   # 棕熊
    ("#FFE3EE", "#F7A4C4", "bunny", "dot",  "smile", True),    # 粉兔
    ("#DDE7F7", "#8FA9D9", "cat",  "happy", "smile", False),   # 灰蓝猫
    ("#E9DEFF", "#A78BFA", "bear", "dot",   "smile", True),    # 紫熊
    ("#DCF1FF", "#6FB6F0", "none", "dot",   "smile", False),   # 蓝脸
    ("#DFF7E4", "#6FCF97", "cat",  "happy", "o",     True),    # 绿猫
    ("#E0F4FF", "#61C3E8", "bunny", "dot",  "wave",  False),   # 天蓝兔
    ("#FFE1E1", "#F58C8C", "bear", "happy", "smile", True),    # 珊瑚熊
    ("#E4E9FF", "#7C93FF", "none", "wide",  "smile", False),   # 靛蓝脸
    ("#D9F7F3", "#4FC3B8", "cat",  "dot",   "wave",  True),    # 青猫
    ("#FFEDD5", "#F2B26B", "bear", "dot",   "o",     True),    # 奶熊
)


def _character_for(seed):
    try:
        digest = hashlib.md5(str(seed).encode("utf-8")).hexdigest()
        return _CHARACTERS[int(digest[:8], 16) % len(_CHARACTERS)]
    except Exception:
        return _CHARACTERS[0]


class MemberAvatar(QWidget):
    """Character avatar; grows/shrinks with its fixed size."""

    # 点击（本地模式下用于弹出内置头像选择器，2026-11-12 用户需求）。
    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._char = None
        self._glyph = "客"
        self._member = False
        self._image = None  # QPixmap，选中内置头像后优先绘制
        self.setFixedSize(64, 64)
        halo = QGraphicsDropShadowEffect(self)
        halo.setBlurRadius(8)
        halo.setOffset(0, 1)
        halo.setColor(QColor(36, 62, 140, 40))
        self.setGraphicsEffect(halo)

    # ---- public -----------------------------------------------------------

    def set_member(self, phone, glyph="会"):
        self._char = _character_for(phone)
        self._member = True
        self._glyph = glyph or "会"
        self._image = None
        self.setToolTip("会员：" + self._glyph)
        self.update()

    def set_placeholder(self, glyph="客"):
        self._char = None
        self._glyph = glyph or "客"
        self._member = False
        self._image = None
        self.setToolTip("")
        self.update()

    def set_image(self, path):
        """显示内置图片头像（圆形裁剪）；path 为 None 时回退到占位/会员样式。"""
        if not path:
            self._image = None
            self.update()
            return
        try:
            self._image = QPixmap(path)
        except Exception:
            self._image = None
        self.update()

    def current_image(self):
        return self._image

    # ---- painting ---------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = float(min(self.width(), self.height()))
        if self._image is not None and not self._image.isNull():
            self._paint_image(painter, s)
            return
        if self._char is None:
            self._paint_placeholder(painter, s)
            return
        bg_top, bg_bottom, ears, eyes, mouth, blush = self._char
        cx, cy = s / 2.0, s / 2.0 + s * 0.03
        r = s * 0.40                      # face radius (room for ears above)

        # Ears behind the head.
        self._paint_ears(painter, ears, cx, cy, r, QColor(bg_bottom))

        # Face disc.
        face = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        grad = QLinearGradient(QPointF(cx - r * 0.6, cy - r), QPointF(cx + r * 0.6, cy + r))
        grad.setColorAt(0.0, QColor(bg_top))
        grad.setColorAt(1.0, QColor(bg_bottom))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(face)

        # Muzzle: lighter oval, keeps faces friendly.
        painter.setBrush(QColor(255, 255, 255, 62))
        painter.drawEllipse(QRectF(cx - r * 0.52, cy + r * 0.02, r * 1.04, r * 0.72))

        self._paint_eyes(painter, eyes, cx, cy, r)
        self._paint_mouth(painter, mouth, cx, cy, r)
        if blush:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 120, 140, 70))
            painter.drawEllipse(QRectF(cx - r * 0.72, cy + r * 0.10, r * 0.30, r * 0.20))
            painter.drawEllipse(QRectF(cx + r * 0.42, cy + r * 0.10, r * 0.30, r * 0.20))

    def _paint_image(self, painter, s):
        """圆形裁剪绘制内置头像；原图等比缩放覆盖圆形区域。"""
        target = int(s)
        scaled = self._image.scaled(
            target, target,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation)
        clip = QPainterPath()
        clip.addEllipse(QRectF(0, 0, s, s))
        painter.save()
        painter.setClipPath(clip)
        # 居中绘制，让裁掉的是边缘而非主体。
        x = (scaled.width() - target) / 2.0
        y = (scaled.height() - target) / 2.0
        painter.drawPixmap(int(-x), int(-y), scaled)
        painter.restore()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def _paint_placeholder(self, painter, s):
        rect = QRectF(s * 0.02, s * 0.02, s * 0.96, s * 0.96)
        grad = QLinearGradient(QPointF(s * 0.2, s * 0.15), QPointF(s * 0.8, s * 0.85))
        grad.setColorAt(0.0, QColor("#E8F0FF"))
        grad.setColorAt(1.0, QColor("#D6E7F8"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(rect)
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(int(s * 0.36))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#4265F5"))
        painter.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self._glyph[:1])

    def _paint_ears(self, painter, ears, cx, cy, r, color):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        if ears == "none":
            path = QPainterPath()
            path.moveTo(QPointF(cx - r * 0.16, cy - r * 0.96))
            path.quadTo(QPointF(cx, cy - r * 1.34), QPointF(cx + r * 0.20, cy - r * 0.94))
            path.closeSubpath()
            painter.drawPath(path)
            return
        if ears == "cat":
            for sx in (-1, 1):
                path = QPainterPath()
                base_x = cx + sx * r * 0.62
                path.moveTo(QPointF(base_x - r * 0.30, cy - r * 0.66))
                path.lineTo(QPointF(base_x + r * 0.02, cy - r * 1.12))
                path.lineTo(QPointF(base_x + r * 0.36, cy - r * 0.60))
                path.closeSubpath()
                painter.drawPath(path)
        elif ears == "bear":
            for sx in (-1, 1):
                painter.drawEllipse(QRectF(cx + sx * r * 0.74 - r * 0.26,
                                           cy - r * 0.96, r * 0.52, r * 0.52))
        elif ears == "bunny":
            for sx in (-1, 1):
                painter.drawEllipse(QRectF(cx + sx * r * 0.38 - r * 0.13,
                                           cy - r * 1.24, r * 0.26, r * 0.62))

    def _paint_eyes(self, painter, eyes, cx, cy, r):
        ink = QColor("#2B2F3A")
        eye_y = cy - r * 0.10
        offset = r * 0.40
        if eyes == "happy":
            pen = QPen(ink, max(1.6, r * 0.12))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for sx in (-1, 1):
                rect = QRectF(cx + sx * offset - r * 0.18, eye_y - r * 0.02,
                              r * 0.36, r * 0.30)
                painter.drawArc(rect, 20 * 16, 140 * 16)
            return
        size = r * 0.22 if eyes != "wide" else r * 0.30
        painter.setPen(Qt.PenStyle.NoPen)
        for sx in (-1, 1):
            painter.setBrush(ink)
            painter.drawEllipse(QRectF(cx + sx * offset - size / 2, eye_y - size / 2,
                                       size, size))
            painter.setBrush(QColor(255, 255, 255, 200))
            painter.drawEllipse(QRectF(cx + sx * offset - size * 0.42,
                                       eye_y - size * 0.44,
                                       size * 0.30, size * 0.30))

    def _paint_mouth(self, painter, mouth, cx, cy, r):
        ink = QColor("#2B2F3A")
        if mouth == "o":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(90, 60, 60, 150))
            painter.drawEllipse(QRectF(cx - r * 0.10, cy + r * 0.30, r * 0.20, r * 0.16))
            return
        pen = QPen(ink, max(1.5, r * 0.10))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if mouth == "wave":
            path = QPainterPath()
            path.moveTo(cx - r * 0.22, cy + r * 0.34)
            path.quadTo(cx - r * 0.08, cy + r * 0.46, cx, cy + r * 0.34)
            path.quadTo(cx + r * 0.08, cy + r * 0.22, cx + r * 0.22, cy + r * 0.34)
            painter.drawPath(path)
            return
        painter.drawArc(QRectF(cx - r * 0.22, cy + r * 0.16, r * 0.44, r * 0.34),
                        200 * 16, 140 * 16)
