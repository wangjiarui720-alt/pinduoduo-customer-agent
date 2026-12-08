"""Visual-only empty state for the platform reception workspace."""
from PyQt6.QtCore import Qt, QRectF, QSize, QElapsedTimer, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget, QSizePolicy


class _AddShopButton(QPushButton):
    """Support Enter as well as the standard Space activation when focused."""
    def keyPressEvent(self, event):
        if (self.hasFocus() and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class _ReceptionDiagram(QWidget):
    # OneDesk 空态实测规格（mainwindow.baml，2026-11-09 提取）：
    # FlowLineOne/Two/Three 虚线 10/12 漂移，周期 4s/5s/3.6s；AiPulse 透明度
    # 0.18↔0.46、缩放 1.12，1.8s 往返。这里按同参数驱动本示意图，布局不变。
    _FLOW_PERIODS = (4.0, 5.0, 3.6)
    _DASH_PATTERN = (10.0, 12.0)
    _PULSE_PERIOD = 1.8
    _PULSE_OPACITY = (0.18, 0.46)
    _PULSE_SCALE = 0.12

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(164)
        self.setMaximumHeight(360)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.setMinimumWidth(200)
        self.setAccessibleName("客服工作台示意图：抖音、拼多多；不表示接待状态")
        self._clock = QElapsedTimer()
        self._animator = QTimer(self)
        self._animator.setInterval(33)
        self._animator.timeout.connect(self.update)

    def showEvent(self, event):  # noqa: N802 - Qt API
        if not self._clock.isValid():
            self._clock.start()
        self._animator.start()
        super().showEvent(event)

    def hideEvent(self, event):  # noqa: N802 - Qt API
        self._animator.stop()
        super().hideEvent(event)

    def _flow_offset(self, index):
        """虚线相位：dash 周期 22px，按实测周期匀速前移。"""
        if not self._clock.isValid():
            return 0.0
        seconds = self._clock.elapsed() / 1000.0
        period = self._FLOW_PERIODS[index % len(self._FLOW_PERIODS)]
        span = sum(self._DASH_PATTERN)
        return (seconds / period % 1.0) * span

    def _pulse(self):
        """返回 (透明度, 缩放)：1.8s 三角波往返，对应 AiPulse 实测参数。"""
        if not self._clock.isValid():
            return self._PULSE_OPACITY[1], 1.0
        phase = (self._clock.elapsed() / 1000.0 / self._PULSE_PERIOD) % 1.0
        tri = 1.0 - abs(1.0 - 2.0 * phase)
        low, high = self._PULSE_OPACITY
        return low + (high - low) * tri, 1.0 + self._PULSE_SCALE * tri

    def sizeHint(self):
        return QSize(200, 164)

    def _scale(self):
        return min(1.7, max(1.0, self.width() / 700.0), self.height() / 164.0)

    def _offset(self):
        return (self.height() - 164 * self._scale()) / 2

    def _vertical_spread(self):
        # Tall workspaces spread the outer cards; short ones remain compact.
        return min(30.0, max(0.0, (self.height() / self._scale() - 164) / 2))

    def _map_rect(self, rect):
        scale = self._scale()
        return QRectF(rect.x() * scale, rect.y() * scale + self._offset(),
                      rect.width() * scale, rect.height() * scale)

    def _hub_rect(self):
        width = self.width() / self._scale()
        return self._map_rect(QRectF(width / 2 - 65, 14, 130, 130))

    def _logical_pills(self):
        """Static illustration labels; hidden when there is insufficient room."""
        if self.width() < 380:
            return ()
        cx = self.width() / self._scale() / 2
        if self._reference_spread_enabled():
            # In the reference, the AI badge sits on the upper edge of the
            # hub; the knowledge badge is farther right and lower down.
            return ((QRectF(cx - 16, -2, 76, 26), "AI 匹配", "#4675EE"),
                    (QRectF(cx + 145, 90, 76, 26), "知识库", "#9370E7"))
        return ((QRectF(cx + 78, 20, 76, 26), "AI 匹配", "#4675EE"),
                (QRectF(cx + 78, 116, 76, 26), "知识库", "#9370E7"))

    def _reference_spread_enabled(self):
        return self.width() >= 700 and self.height() >= 300

    def _decorative_pills(self):
        return tuple((self._map_rect(rect), label, color)
                     for rect, label, color in self._logical_pills())

    def _logical_cards(self):
        """Only draw the extra illustration when enough space is available."""
        w = self.width()
        if w < 380:
            return ()
        cx = w / self._scale() / 2
        if w < 520:
            return ((QRectF(max(8, cx - 210), 64, 74, 34), "抖音", "#2864E8"),
                    (QRectF(min(w / self._scale() - 82, cx + 130), 64, 74, 34), "拼多多", "#E84D5D"))
        logical_width = w / self._scale()
        spread = self._vertical_spread()
        right_y = 4 if self._reference_spread_enabled() else 63
        return ((QRectF(max(8, logical_width * .08), 18 - spread / 2, 125, 36), "抖音 · 咨询", "#2864E8"),
                (QRectF(min(logical_width - 106, logical_width * .76), right_y, 98, 36), "拼多多 · 咨询", "#E84D5D"),
                (QRectF(max(8, logical_width * .10), 115 + spread, 110, 36), "订单咨询", "#3BA67B"))

    def _consultation_cards(self):
        return tuple((self._map_rect(rect), label, color)
                     for rect, label, color in self._logical_cards())

    @staticmethod
    def _card_text_layout(rect, label):
        """Keep platform marks and captions inside the illustration cards."""
        if label.startswith("抖音"):
            mark, caption = "抖", "新消息"
        elif label.startswith("拼多多"):
            mark, caption = "拼", "商品问题"
        else:
            return None
        inset = 6 if rect.width() < 90 else 10
        mark_width = 15 if rect.width() < 90 else 20
        mark_rect = QRectF(rect.x() + inset, rect.y(), mark_width, rect.height())
        caption_x = mark_rect.right() + 3
        caption_rect = QRectF(caption_x, rect.y(), max(0, rect.right() - inset - caption_x), rect.height())
        return mark, caption, mark_rect, caption_rect

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = self._scale()
        painter.translate(0, self._offset())
        painter.scale(scale, scale)
        w = self.width() / scale
        cx = w / 2
        # FlowLine：OneDesk 实测品牌色 20% 透明度 + 10/12 虚线按 4s/5s/3.6s 漂移。
        flow_color = QColor(0x4E, 0x6E, 0xF2, 0x33)
        pen = QPen(flow_color, 2)
        pen.setDashPattern(list(self._DASH_PATTERN))
        pen.setDashOffset(-self._flow_offset(0))
        painter.setPen(pen)
        arc_width = min(w - 24, max(400, w * .84))
        painter.drawArc(QRectF(cx - arc_width / 2, 25, arc_width, 108), 8 * 16, 164 * 16)
        pen.setDashOffset(-self._flow_offset(1))
        painter.setPen(pen)
        painter.drawArc(QRectF(cx - arc_width / 2, 42, arc_width, 105), 190 * 16, 150 * 16)
        pen.setWidthF(1.5)
        pen.setDashOffset(-self._flow_offset(2))
        painter.setPen(pen)
        path = QPainterPath()
        spread = self._vertical_spread() if self.width() >= 520 else 0
        path.moveTo(cx - arc_width / 2, 133 + spread)
        path.cubicTo(cx - 60, 160 + spread, cx + 48, 8, cx + arc_width / 2, 25)
        painter.drawPath(path)
        # AiPulse：实测 1.8s 往返，透明度 0.18↔0.46、缩放 1.12，只作用于底环装饰。
        pulse_alpha, pulse_scale = self._pulse()
        ring = QColor(0x4E, 0x6E, 0xF2)
        ring.setAlphaF(pulse_alpha)
        hub = QRectF(cx - 65, 14, 130, 130)
        grown = QRectF(0, 0, hub.width() * pulse_scale, hub.height() * pulse_scale)
        grown.moveCenter(hub.center())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ring)
        painter.drawEllipse(grown)
        painter.setBrush(QColor("#D9E4FF"))
        painter.drawEllipse(hub)
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(QRectF(cx - 48, 31, 96, 96), 20, 20)
        painter.setPen(QColor("#3269EF"))
        font = QFont(self.font()); font.setPixelSize(24); font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(cx - 44, 44, 88, 34), Qt.AlignmentFlag.AlignCenter, "AI")
        font.setPixelSize(13); font.setBold(False); painter.setFont(font)
        painter.setPen(QColor("#536B89"))
        painter.drawText(QRectF(cx - 46, 80, 92, 25), Qt.AlignmentFlag.AlignCenter, "接待中枢")
        font.setPixelSize(12); font.setBold(False); painter.setFont(font)
        for rect, label, color in self._logical_cards():
            painter.setBrush(QColor("#FFFFFF")); painter.setPen(QPen(QColor("#DCE5FA"), 1))
            painter.drawRoundedRect(rect, 8, 8)
            layout = self._card_text_layout(rect, label)
            if layout is None:
                painter.setPen(QColor(color))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
            else:
                mark, caption, mark_rect, caption_rect = layout
                mark_font = QFont(self.font())
                mark_font.setPixelSize(12 if rect.width() < 90 else 15)
                mark_font.setBold(True)
                painter.setFont(mark_font)
                painter.setPen(QColor(color))
                painter.drawText(mark_rect, Qt.AlignmentFlag.AlignCenter, mark)
                caption_font = QFont(self.font())
                caption_font.setPixelSize(10 if rect.width() < 90 else 12)
                painter.setFont(caption_font)
                painter.setPen(QColor("#536B89"))
                text = painter.fontMetrics().elidedText(caption, Qt.TextElideMode.ElideRight,
                                                        int(caption_rect.width()))
                painter.drawText(caption_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        painter.setFont(font)
        for rect, label, color in self._logical_pills():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(rect, 13, 13)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        painter.end()


class ReceptionEmptyPage(QScrollArea):
    """Keep the add-store action and login-state wording explicit."""
    def __init__(self, add_shop, parent=None):
        super().__init__(parent)
        self.setObjectName("reception-empty")
        self.setAutoFillBackground(True)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        content = QWidget(); content.setObjectName("reception-empty-content")
        self.setWidget(content)
        self.setStyleSheet("QWidget#reception-empty-content { background: #F3F7FD; color: #19365B; }")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 20, 16, 20); layout.setSpacing(8)
        layout.addStretch(1)
        self.diagram = _ReceptionDiagram(); layout.addWidget(self.diagram, 3)
        # OneDesk 空态实测规格（sessionlistcontrol.baml / mainwindow.baml）：
        # 标题「暂无店铺」15 号字，副文案 12 号字，按钮 124×34。
        title = QLabel("暂无店铺")
        title.setObjectName("reception-title"); title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 15px; font-weight: 600; color: #19365B;")
        layout.addWidget(title)
        note = QLabel("先添加一个平台店铺，扫码登录后即可开始聚合接待和 AI 回复。登录失效后需要重新登录。")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter); note.setWordWrap(True)
        note.setStyleSheet("color:#647C9B;font-size:12px;")
        layout.addWidget(note)
        # OneDesk 主窗口引导步骤（mainwindow.baml），放在空态工作区而非窄侧栏。
        guide = QLabel("01 添加店铺\n"
                       "注册登录 → 添加店铺 → 右键基础设置 → AI 与兜底 → 商品导入学习 → 检查店铺开关与策略 → 查看质检与算力\n"
                       "1 添加店铺并完成平台登录\n"
                       "2. 在平台页面完成扫码或账号登录，按要求处理安全验证。")
        guide.setObjectName("receptionGuide")
        guide.setAlignment(Qt.AlignmentFlag.AlignCenter)
        guide.setWordWrap(True)
        guide.setStyleSheet("color:#647C9B;font-size:12px;")
        layout.addWidget(guide)
        self.add_button = _AddShopButton("添加店铺")
        self.add_button.setObjectName("receptionEmptyAddShop")
        self.add_button.setAccessibleName("添加店铺 / 扫码登录")
        self.add_button.setToolTip("添加店铺并完成平台扫码登录")
        self.add_button.setFixedSize(124, 34)
        self.add_button.setStyleSheet(
            "QPushButton { background:#FFFFFF; color:#4265F5; border:1px solid #4265F5;"
            " border-radius:6px; padding:4px 16px; }"
            "QPushButton:hover { background:#EEF3FF; }"
            "QPushButton:pressed { background:#DFE9FF; }"
            "QPushButton:focus { border:2px solid #315FCE; }"
            "QPushButton:disabled { color:#9AA5B1; border-color:#D7E3F0; background:#F3F7FC; }"
        )
        self.add_button.clicked.connect(add_shop)
        layout.addWidget(self.add_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
