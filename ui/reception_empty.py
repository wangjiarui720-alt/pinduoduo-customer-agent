"""Visual-only empty state for the platform reception workspace."""
from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget


class _ReceptionDiagram(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(164)
        self.setMinimumWidth(200)
        self.setAccessibleName("客服工作台示意图：抖音、拼多多；不表示接待状态")

    def _decorative_pills(self):
        """Static illustration labels; hidden when there is insufficient room."""
        if self.width() < 380:
            return ()
        x = self.width() / 2 + 78
        return ((QRectF(x, 20, 76, 26), "AI 匹配", "#4675EE"),
                (QRectF(x, 116, 76, 26), "知识库", "#9370E7"))

    def _consultation_cards(self):
        """Only draw the extra illustration when enough space is available."""
        w = self.width()
        if w < 380:
            return ()
        cx = w / 2
        if w < 520:
            return ((QRectF(max(8, cx - 210), 64, 74, 34), "抖音", "#2864E8"),
                    (QRectF(min(w - 82, cx + 130), 64, 74, 34), "拼多多", "#E84D5D"))
        return ((QRectF(cx - 240, 18, 125, 36), "抖音 · 咨询", "#2864E8"),
                (QRectF(cx + 140, 63, 98, 36), "拼多多 · 咨询", "#E84D5D"),
                (QRectF(cx - 225, 115, 110, 36), "商品咨询", "#3BA67B"))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        cx = w / 2
        pen = QPen(QColor("#C9D7FC"), 2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawArc(QRectF(max(12, cx - 200), 25, min(400, w - 24), 108), 8 * 16, 164 * 16)
        painter.drawArc(QRectF(max(12, cx - 200), 42, min(400, w - 24), 105), 190 * 16, 150 * 16)
        painter.setPen(QPen(QColor("#D5EAE5"), 1.5, Qt.PenStyle.DashLine))
        path = QPainterPath()
        path.moveTo(max(12, cx - 192), 133)
        path.cubicTo(cx - 60, 160, cx + 48, 8, min(w - 12, cx + 192), 25)
        painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#D9E4FF"))
        painter.drawEllipse(QRectF(cx - 65, 14, 130, 130))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(QRectF(cx - 48, 31, 96, 96), 20, 20)
        painter.setPen(QColor("#3269EF"))
        font = QFont(self.font()); font.setPixelSize(24); font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(cx - 44, 44, 88, 34), Qt.AlignmentFlag.AlignCenter, "AI")
        font.setPixelSize(13); font.setBold(False); painter.setFont(font)
        painter.setPen(QColor("#536B89"))
        painter.drawText(QRectF(cx - 46, 80, 92, 25), Qt.AlignmentFlag.AlignCenter, "客服工作台")
        font.setPixelSize(12); font.setBold(False); painter.setFont(font)
        for rect, label, color in self._consultation_cards():
            painter.setBrush(QColor("#FFFFFF")); painter.setPen(QPen(QColor("#DCE5FA"), 1))
            painter.drawRoundedRect(rect, 8, 8)
            painter.setPen(QColor(color)); painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        for rect, label, color in self._decorative_pills():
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
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(); content.setObjectName("reception-empty-content")
        self.setWidget(content)
        self.setStyleSheet("QWidget#reception-empty-content { background: #F3F7FD; color: #19365B; }")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 20, 16, 20); layout.setSpacing(8)
        layout.addStretch(1)
        self.diagram = _ReceptionDiagram(); layout.addWidget(self.diagram)
        title = QLabel("请选择或添加一个店铺")
        title.setObjectName("reception-title"); title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 20px; font-weight: 600; color: #19365B;")
        layout.addWidget(title)
        note = QLabel("选择抖音或拼多多并登录后，打开平台客服聊天。\n登录状态有效时可恢复；失效后需要重新登录。")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter); note.setWordWrap(True)
        note.setStyleSheet("color:#647C9B;")
        layout.addWidget(note)
        self.add_button = QPushButton("添加店铺 / 扫码登录")
        self.add_button.setObjectName("receptionEmptyAddShop")
        self.add_button.setMaximumWidth(240)
        self.add_button.clicked.connect(add_shop)
        layout.addWidget(self.add_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
