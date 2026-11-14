# -*- coding: utf-8 -*-
"""Quota badge for the title bar, matched to OneDesk's PowerArea.

OneDesk evidence (decoded views/controls/topbarcontrol.baml.json):
  * 40x40 Border with CornerRadius=20 (circle)
  * DropShadowEffect BlurRadius=6, ShadowDepth=0, Opacity=0.2
  * Centered white bold 12px text bound to AiPower.RemainingPercentText
    ("剩余比例")
  * Cursor=Hand; click opens a Fade popup below the badge (offset 6px)
    with remaining ratio / remaining power / plan details.

Our badge keeps that silhouette (solid brand disc, white percentage,
soft shadow, click popup) and adds the quota ring around the disc so
the remaining share reads at a glance. Color shifts to amber/red as the
quota drains; local mode renders a muted neutral disc.
"""
from PyQt6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen, QConicalGradient
from PyQt6.QtWidgets import QGraphicsDropShadowEffect, QWidget

_BRAND = QColor("#4265F5")        # matches title-bar brand accents
_BRAND_LIGHT = QColor("#6E8BFF")
_TRACK = QColor(78, 110, 242, 46)  # translucent brand for the ring track


def _theme(left):
    """(disc_a, disc_b, arc_a, arc_b) by remaining ratio 0..1."""
    if left >= 0.30:
        return _BRAND, _BRAND_LIGHT, QColor("#22D3EE"), QColor("#60A5FA")
    if left >= 0.12:
        return QColor("#F59E0B"), QColor("#FBBF24"), QColor("#FDE68A"), QColor("#FBBF24")
    return QColor("#EF4444"), QColor("#F87171"), QColor("#FCA5A5"), QColor("#F87171")


class QuotaRingBadge(QWidget):
    """40px title-bar badge; set_quota_usage drives it and never raises."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ratio_left = 1.0
        self._target_left = 1.0
        self._text = "--"
        self._active = False
        self._popup_lines = []
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(350)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setFixedSize(40, 40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # OneDesk shadow: blur 6, depth 0, opacity 0.2.
        halo = QGraphicsDropShadowEffect(self)
        halo.setBlurRadius(6)
        halo.setOffset(0, 0)
        halo.setColor(QColor(36, 62, 140, 51))
        self.setGraphicsEffect(halo)

    # ---- public ---------------------------------------------------------------

    def set_quota_usage(self, used, limit, plan="", detail=""):
        try:
            used = max(0, int(used or 0))
            limit = int(limit or 0)
            if limit <= 0:
                self._set_local_mode()
                return
            left = max(0.0, min(1.0, 1.0 - used / limit))
            self._active = True
            # Floor, never round up: 999978/1000000 must read 99%, not 100%.
            pct = int(left * 100 + 1e-9)
            if pct == 100 and used > 0:
                pct = 99
            self._text = "%d%%" % pct
            self._popup_lines = [x for x in (plan, detail,
                                             "剩余 %s / %s 条" % (max(0, limit - used), limit))
                                 if x]
            tip = "\n".join(self._popup_lines) or plan
            self.setToolTip(tip + "\n（点击查看额度详情）")
            self.setAccessibleName("会员额度：" + "；".join(self._popup_lines))
            if abs(left - self._target_left) > 0.001:
                self._animate_to(left)
            else:
                self.update()
        except Exception:
            pass

    def set_local_mode(self):
        self._set_local_mode()

    # ---- internals --------------------------------------------------------------

    def _set_local_mode(self):
        self._active = False
        self._text = "--"
        self._popup_lines = []
        self.setToolTip("本地模式：未登录会员账户")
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

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._popup_lines:
            self._show_popup()
        super().mousePressEvent(event)

    def _show_popup(self):
        """OneDesk PowerPopup: opens 6px below, Fade-in (RoundMenu animates)."""
        try:
            from qfluentwidgets import RoundMenu
            menu = RoundMenu(parent=self)
            for line in self._popup_lines:
                menu.addAction(line)
            menu.exec(self.mapToGlobal(QPoint(-9, self.height() + 6)))
        except Exception:
            pass

    # ---- painting -----------------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if not self._active:
            disc = QColor("#E3E8F1")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(disc)
            painter.drawEllipse(QRectF(6.0, 6.0, 28.0, 28.0))
            painter.setPen(QColor("#66758A"))
            self._draw_center(painter)
            return

        # Theme follows the target ratio (no color flicker mid-animation);
        # only the arc length animates.
        disc_a, disc_b, arc_a, arc_b = _theme(self._target_left)

        # Ring track + remaining arc (thin, sits on the disc edge).
        ring = QRectF(1.5, 1.5, 37.0, 37.0)
        track = QPen(_TRACK, 2.4)
        track.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(track)
        painter.drawArc(ring, 0, 360 * 16)

        span = int(360 * 16 * max(0.01, self._ratio_left))
        grad = QConicalGradient(ring.center(), 90)
        grad.setColorAt(0.0, arc_a)
        grad.setColorAt(1.0, arc_b)
        arc_pen = QPen(grad, 2.4)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc_pen)
        painter.drawArc(ring, 90 * 16, -span)

        # Solid disc (OneDesk silhouette): diagonal brand gradient.
        painter.setPen(Qt.PenStyle.NoPen)
        disc_grad = QLinearGradient(10, 8, 30, 32)
        disc_grad.setColorAt(0.0, disc_a.lighter(112))
        disc_grad.setColorAt(1.0, disc_b)
        painter.setBrush(disc_grad)
        painter.drawEllipse(QRectF(5.5, 5.5, 29.0, 29.0))

        painter.setPen(QColor(255, 255, 255))
        self._draw_center(painter)

    def _draw_center(self, painter):
        # Fit the text to the 31px disc; OneDesk uses bold white 12px on 40px.
        size = 12
        probe = QFont("Microsoft YaHei UI")
        probe.setWeight(QFont.Weight.Bold)
        while size > 8:
            probe.setPixelSize(size)
            if QFontMetrics(probe).horizontalAdvance(self._text) <= 25:
                break
            size -= 1
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(size)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        painter.drawText(QRectF(0, 0, 40, 40), Qt.AlignmentFlag.AlignCenter, self._text)
