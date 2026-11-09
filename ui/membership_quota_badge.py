# -*- coding: utf-8 -*-
"""Quota ring badge for the title bar.

A 34px ring that visualizes the remaining daily quota as a percentage:
a conical-gradient arc (color shifts green -> amber -> red as the quota
drains) around the remaining-percentage text. Ratio changes animate
smoothly (~350ms ease-out). Local mode / no data renders a dim neutral
ring so the block never looks broken.
"""
from PyQt6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    QVariantAnimation,
    Qt,
)
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QConicalGradient
from PyQt6.QtWidgets import QWidget


def _palette(ratio_left):
    """Arc colors by remaining ratio (used 0..1)."""
    if ratio_left >= 0.3:
        return QColor("#10B981"), QColor("#0EA5E9")   # emerald -> sky
    if ratio_left >= 0.12:
        return QColor("#F59E0B"), QColor("#F97316")   # amber -> orange
    return QColor("#EF4444"), QColor("#DC2626")       # red


class QuotaRingBadge(QWidget):
    """Title-bar quota ring; set_quota_usage drives it, never raises."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ratio_left = 1.0          # animated value (0..1 remaining)
        self._target_left = 1.0
        self._text = "--"
        self._color_a = QColor("#10B981")
        self._color_b = QColor("#0EA5E9")
        self._active = False            # False = local mode / no data
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(350)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setFixedSize(34, 34)

    # ---- public -----------------------------------------------------------

    def set_quota_usage(self, used, limit, plan="", detail=""):
        """used/limit are ints (0 limit -> neutral full ring)."""
        try:
            used = max(0, int(used or 0))
            limit = int(limit or 0)
            if limit <= 0:
                self._set_active(False)
                return
            left = max(0.0, min(1.0, 1.0 - used / limit))
            self._set_active(True)
            self._color_a, self._color_b = _palette(left)
            self._text = "%d%%" % round(left * 100)
            if detail:
                self.setToolTip("%s\n%s" % (plan, detail))
                self.setAccessibleName("会员额度：" + plan + "，" + detail)
            elif plan:
                self.setToolTip(plan)
            if abs(left - self._target_left) > 0.001:
                self._animate_to(left)
            else:
                self.update()
        except Exception:
            pass

    def set_local_mode(self):
        self._set_active(False)

    # ---- internals ----------------------------------------------------------

    def _set_active(self, active):
        if active != self._active:
            self._active = active
            self._target_left = 1.0 if active else self._target_left
            self._text = self._text if active else "--"
            self.update()

    def _animate_to(self, left):
        self._anim.stop()
        self._anim.setStartValue(float(self._ratio_left))
        self._anim.setEndValue(float(left))
        self._anim.start()
        self._target_left = left

    def _on_anim(self, value):
        self._ratio_left = float(value)
        self.update()

    # ---- painting -------------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(3.0, 3.0, 28.0, 28.0)

        if not self._active:
            dim = QColor(202, 209, 219, 170)
            pen = QPen(dim, 3.5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(rect, 0, 360 * 16)
            painter.setPen(QColor("#8A94A6"))
            self._draw_center(painter)
            return

        # Track ring.
        track = QPen(QColor(233, 237, 244), 3.5)
        track.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(track)
        painter.drawArc(rect, 0, 360 * 16)

        # Progress arc: conical gradient sweep, drawn from the top
        # clockwise proportional to the remaining ratio.
        span = int(360 * 16 * max(0.005, self._ratio_left))
        grad = QConicalGradient(rect.center(), 90)
        grad.setColorAt(0.0, self._color_a)
        grad.setColorAt(1.0, self._color_b)
        pen = QPen(grad, 3.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        # drawArc angles run counter-clockwise; sweep the remaining share.
        painter.drawArc(rect, 90 * 16, -span)

        painter.setPen(self._color_a.darker(115))
        self._draw_center(painter)

    def _draw_center(self, painter):
        font = QFont()
        font.setPixelSize(10 if len(self._text) > 3 else 11)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter,
                         self._text)
