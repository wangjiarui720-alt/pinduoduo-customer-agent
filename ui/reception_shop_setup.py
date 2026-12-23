"""Six-step merchant setup using the existing official-shop settings store."""
import copy
import re

from PyQt6 import sip
from PyQt6.QtCore import Qt, QRect, QRectF, QEvent, QTimer
from PyQt6.QtGui import QColor, QPalette, QPainter, QPen, QFont, QFontMetrics, QPixmap
from PyQt6.QtWidgets import (QBoxLayout, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
    QSlider, QStackedWidget, QVBoxLayout, QWidget, QApplication)

from core.reception_service_profile import DEFAULT_PROFILE, TEXT_FIELDS, normalize_service_profile, service_profile_context
from core.reception_shop_settings import REPLY_STYLES, LEGACY_REPLY_STYLES
from ui.reception_visual import apply_reception_palette
from ui.reception_multi_select import ReceptionMultiSelect, COMMON_COURIERS
from utils.runtime_path import get_resource_path


# Static display samples recovered from OneDesk's PreviewReply dictionary.
# They NEVER enter settings, service facts or the reply engine's context.
_STYLE_SAMPLES = {
    "萝莉型": ("软萌可爱，语气亲切", "亲亲~这款目前是有货哒😆 拍下就能尽快发货哦~"),
    "可爱型": ("活泼俏皮，轻松友好", "有的哦😜 库存足足哒，下单很快就能安排发货啦~"),
    "实用性": ("简洁高效，直奔主题", "有货，正常发货。"),
    "专业型": ("严谨规范，商务正式", "您好，该商品目前有现货，可正常下单发货。"),
    "热情型": ("主动积极，情绪饱满", "有的有的～现货充足，现在下单马上就能安排发货啦！"),
    "高冷型": ("简洁克制，不多废话", "有货。"),
    "幽默型": ("轻松风趣，拉近距离", "货源管够，放心拍哈😉"),
    "温柔型": ("轻声细语，耐心体贴", "有的哦，商品目前有库存，您可以安心下单呢。"),
    "霸气型": ("果断自信，气场强大", "现货充足，尽管下单！"),
    "文艺型": ("清新雅致，有格调", "货品齐备，静待您的挑选。"),
    "耿直型": ("实话实说，不绕弯子", "有货，直接拍就行。"),
    "佛系型": ("平和随缘，不急不躁", "有的呢，不急的话慢慢挑选哦。"),
    "御姐型": ("成熟稳重，气场十足", "现货齐全，下单即可安排发出。"),
}
_LEGACY_STYLE_SAMPLES = {
    "简短自然": ("自然交流，简短直接", "您想问哪款、什么颜色和尺码呀？"),
    "耐心说明": ("温和回应，说明清楚", "您看中的是哪一款呢？可以告诉我颜色和尺码，具体库存还需要以对应规格的信息为准。"),
    "专业简洁": ("信息明确，表达利落", "请提供商品款式、颜色及尺码，以便核对对应规格的库存信息。"),
}


class _PlainWrapLabel(QLabel):
    """Display the unchanged plain text, including long words, within the available width."""

    _FLAGS = int(Qt.TextFlag.TextWordWrap) | int(Qt.TextFlag.TextWrapAnywhere)

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)

    def heightForWidth(self, width):
        area = QRect(0, 0, max(1, width), 1_000_000)
        return self.fontMetrics().boundingRect(area, self._FLAGS, self.text()).height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        required = self.heightForWidth(event.size().width())
        if self.minimumHeight() != required:
            self.setMinimumHeight(required)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            required = self.heightForWidth(self.width())
            if self.minimumHeight() != required:
                self.setMinimumHeight(required)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.drawText(self.contentsRect(), self._FLAGS, self.text())


class _StyleStep(QWidget):
    """Keep the source's options/preview pairing usable in a narrow wizard."""
    def __init__(self):
        super().__init__()
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.columns.setContentsMargins(0, 0, 0, 0)
        self.columns.setSpacing(20)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.columns.setDirection(QBoxLayout.Direction.LeftToRight if self.width() >= 700
                                  else QBoxLayout.Direction.TopToBottom)


class _SetupFinishPage(QWidget):
    """Decorative reference artwork, independent of all shop settings."""
    def __init__(self):
        super().__init__()
        self._background = QPixmap(str(get_resource_path("resources/onedesk_ref/images_bg.png")))

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._background.isNull():
            # Published builds may not include the optional reference image.
            # Draw a quiet local equivalent; it contains no shop data.
            width, height = self.width(), self.height()
            painter.fillRect(self.rect(), QColor('#F3F7FC'))
            painter.setPen(QPen(QColor('#E1EDFA'), max(4.0, min(12.0, width * 0.012)),
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            center_x, center_y = width * 0.13, height * 0.93
            unit = float(min(width, height))
            for factor in (1.0, 1.45, 1.9, 2.35):
                diameter = unit * factor
                painter.drawArc(QRectF(center_x - diameter / 2, center_y - diameter / 2,
                                       diameter, diameter), 0, 155 * 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#DFEAF9'))
            for x, y, radius in ((0.08, 0.78, 0.04), (0.73, 0.31, 0.055), (0.93, 0.70, 0.035)):
                r = unit * radius
                painter.drawEllipse(QRectF(width * x - r, height * y - r, 2 * r, 2 * r))
            painter.end()
            return
        # The reference PNG already carries very low alpha (up to 32/255).
        painter.setOpacity(0.85)
        painter.drawPixmap(self.rect(), self._background)
        painter.end()


class _SetupStepButton(QPushButton):
    """Keyboard-accessible step, displaying a numbered circle and connector."""
    def __init__(self, index, text, parent=None):
        super().__init__(parent)
        self.index, self.label, self.progress = index, text, 0
        self.setCheckable(True)
        self.setAccessibleName(f"第 {index + 1} 步：{text}")
        self.setToolTip(text)
        label_font = QFont(self.font())
        label_font.setPixelSize(13)
        label_font.setBold(True)
        self.setMinimumWidth(max(56, QFontMetrics(label_font).horizontalAdvance(text) + 16))
        self.setFixedHeight(68)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_progress(self, index):
        self.progress = index
        self.setChecked(self.index == index)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.index <= self.progress
        blue, muted = QColor('#4265F5'), QColor('#D7E3F0')
        center_x, center_y = self.width() / 2, 22.0
        painter.setPen(QPen(blue if self.index <= self.progress else muted, 1.5))
        if self.index > 0:
            painter.drawLine(QRectF(0, center_y, center_x - 15, 0).topLeft(),
                             QRectF(0, center_y, center_x - 15, 0).topRight())
        if self.index < 5:
            painter.setPen(QPen(blue if self.index < self.progress else muted, 1.5))
            painter.drawLine(QRectF(center_x + 15, center_y, self.width() - center_x - 15, 0).topLeft(),
                             QRectF(center_x + 15, center_y, self.width() - center_x - 15, 0).topRight())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(blue if active else QColor('#D7E3F0'))
        painter.drawEllipse(QRectF(center_x - 15, center_y - 15, 30, 30))
        font = QFont(self.font()); font.setPixelSize(14); font.setBold(self.index == self.progress)
        painter.setFont(font)
        painter.setPen(QColor('#FFFFFF') if active else QColor('#66758A'))
        painter.drawText(QRectF(center_x - 15, center_y - 15, 30, 30), Qt.AlignmentFlag.AlignCenter, str(self.index + 1))
        font.setPixelSize(13); painter.setFont(font)
        painter.setPen(blue if self.index == self.progress else QColor('#142235'))
        painter.drawText(QRectF(0, 43, self.width(), 22), Qt.AlignmentFlag.AlignCenter, self.label)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor('#3D5BD6'), 1, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(QRectF(2, 2, self.width() - 4, self.height() - 4), 4, 4)


class _SetupHorizontalStrip(QScrollArea):
    """Retain the existing controls while exposing overflow on small screens."""

    def __init__(self, content, height, name, parent=None):
        super().__init__(parent)
        self._content_height = height
        self.setObjectName(name)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumWidth(0)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(content)
        self.setFixedHeight(height)
        self.horizontalScrollBar().rangeChanged.connect(self._update_height)
        for control in content.findChildren(QPushButton):
            control.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.FocusIn
                and event.reason() != Qt.FocusReason.MouseFocusReason):
            self.ensureWidgetVisible(watched, 0, 0)
        return super().eventFilter(watched, event)

    def _update_height(self, _minimum, maximum):
        height = self._content_height
        if maximum > 0:
            height += self.horizontalScrollBar().sizeHint().height()
        if self.height() != height:
            self.setFixedHeight(height)


class ReceptionShopSetupDialog(QDialog):
    STEPS = ("引导界面", "客服风格", "物流设置", "发货政策", "售后政策", "完成设置")

    def reject(self):
        # In the embedded workbench, "稍后再说" and Escape return to chat
        # without destroying the unsaved form. The ordinary modal keeps the
        # original reject behavior.
        defer = getattr(self, "_embedded_defer_callback", None)
        if callable(defer):
            try:
                defer()
            except Exception:
                self.status.setText("暂时无法返回聊天；当前填写内容仍保留。")
            return
        super().reject()

    def _available_screen_rect(self):
        screen = self.screen()
        return screen.availableGeometry() if screen else QRect()

    def __init__(self, shop_label, settings, save_callback, parent=None, *, copy_callback=None, platform_label=""):
        super().__init__(parent)
        self.save_callback = save_callback
        self.copy_callback = copy_callback
        self.initial_style = settings["reply_style"]
        self.profile = copy.deepcopy(settings.get("service_profile", DEFAULT_PROFILE))
        self.controls = {}
        self._save_succeeded = False
        self._draft_focus = None
        self._draft_selection = None
        self._draft_user_focus_serial = 0
        self.setWindowTitle("店铺信息助手")
        self.setObjectName("shopSetupWizard")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#F3F7FC"))
        self.setPalette(palette)
        self.setAutoFillBackground(True)
        available = self._available_screen_rect()
        if available.isValid():
            # Leave space for the native window frame on each side. Preserve
            # the existing desktop size when it already fits the screen.
            width = max(1, available.width() - 32)
            height = max(1, available.height() - 48)
            self.setMinimumSize(min(720, width), min(480, height))
            self.resize(min(960, width), min(680, height))
            if width < 960 or height < 680:
                self.move(available.x() + (available.width() - self.width()) // 2,
                          available.y() + (available.height() - self.height()) // 2)
        else:
            self.setMinimumSize(720, 480)
            self.resize(960, 680)
        apply_reception_palette(self)
        self.setStyleSheet(self.styleSheet() + """
            QDialog#shopSetupWizard {background:#F3F7FC;color:#142235;}
            QFrame#setup-heading-bar {background:#F3F7FC;border:0;border-radius:4px;}
            QScrollArea#setup-step-scroll, QScrollArea#setup-footer-scroll,
            QWidget#setup-step-content, QWidget#setup-footer-content {background:transparent;border:0;}
            QLabel {color:#142235;font-size:14px;background:transparent;}
            QScrollArea, QWidget#setupPage {background:#FFFFFF;}
            QLineEdit,QPlainTextEdit,QComboBox {font-size:14px;}
            QPushButton {font-size:13px;}
            QPushButton:checked {background:#D6E7F8;color:#3D5BD6;border-color:#4265F5;}
            QPushButton#setup-save {background:#4265F5;color:#FFFFFF;border:1px solid #4265F5;}
            QPushButton#setup-save:hover {background:#3D5BD6;}
            QPushButton#setup-save:focus {border:2px solid #4265F5;}
            QPushButton#setup-save:disabled {background:#D7E3F0;color:#66758A;border-color:#D7E3F0;}
            QFrame#setup-summary-card {background:#F3F7FC;border:1px solid #D7E3F0;border-radius:6px;}
            QPlainTextEdit#setup-summary-text {background:#F3F7FC;border:none;color:#142235;}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        heading_bar = QFrame()
        heading_bar.setObjectName("setup-heading-bar")
        heading_policy = heading_bar.sizePolicy()
        heading_policy.setHeightForWidth(True)
        heading_bar.setSizePolicy(heading_policy)
        heading_layout = QVBoxLayout(heading_bar)
        heading_layout.setContentsMargins(14, 10, 14, 10)
        heading_layout.setSpacing(4)
        heading = QLabel("店铺信息助手")
        heading.setStyleSheet("font-size:20px;font-weight:600;color:#142235")
        heading_row = QHBoxLayout()
        heading_row.setContentsMargins(0, 0, 0, 0)
        heading_row.setSpacing(10)
        heading_row.addWidget(heading)
        if type(platform_label) is str and platform_label.strip():
            full_platform_label = platform_label.strip()
            badge = QLabel()
            badge.setObjectName("setup-platform-badge")
            badge.setTextFormat(Qt.TextFormat.PlainText)
            badge.setStyleSheet("background:#2464F7;color:white;font-size:12px;font-weight:600;"
                                "border-radius:4px;padding:3px 8px;")
            badge.setText(badge.fontMetrics().elidedText(full_platform_label, Qt.TextElideMode.ElideRight, 120))
            badge.setToolTip(full_platform_label)
            badge.setAccessibleName(full_platform_label)
            heading_row.addWidget(badge)
        heading_row.addStretch(1)
        heading_layout.addLayout(heading_row)
        shop = _PlainWrapLabel(shop_label)
        shop.setObjectName("setup-shop-label")
        heading_layout.addWidget(shop)
        outer.addWidget(heading_bar)
        rail_content = QWidget()
        rail_content.setObjectName('setup-step-content')
        rail = QHBoxLayout(rail_content)
        rail.setContentsMargins(0, 0, 0, 0)
        rail.setSpacing(0)
        self.step_buttons = []
        for index, text in enumerate(self.STEPS):
            button = _SetupStepButton(index, text)
            button.clicked.connect(lambda _=False, page=index: self.set_step(page))
            self.step_buttons.append(button)
            rail.addWidget(button)
        self.step_scroll = _SetupHorizontalStrip(rail_content, 68, 'setup-step-scroll', self)
        self.step_scroll.setAccessibleName('配置步骤，可水平滚动')
        outer.addWidget(self.step_scroll)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        forms = []
        for index, title in enumerate(self.STEPS):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            page = _SetupFinishPage() if index == len(self.STEPS) - 1 else QWidget()
            page.setObjectName("setupPage")
            page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            layout = QVBoxLayout(page)
            label = QLabel(title)
            label.setStyleSheet("font-size:16px;font-weight:600;color:#142235")
            layout.addWidget(label)
            form = QFormLayout()
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setHorizontalSpacing(12)
            form.setVerticalSpacing(14)
            layout.addLayout(form, 1 if index == len(self.STEPS) - 1 else 0)
            layout.addStretch(0 if index == len(self.STEPS) - 1 else 1)
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
            forms.append(form)
        intro = QLabel("完成客服风格、物流、发货与售后设置，让 AI 依据本店实际政策回答。\n\n只填写已确认的内容。未知选“未配置”；最后保存前不会修改店铺设置或开启接待。")
        intro.setWordWrap(True)
        forms[0].addRow(intro)
        start = QPushButton("开始设置")
        start.setMinimumHeight(32)
        start.clicked.connect(lambda: self.set_step(1))
        forms[0].addRow(start)
        self._build_style_step(forms[1], settings)
        self._text(forms[2], "origins", "从哪里发货", "每行一个发货地，可填写实际仓库地址")
        self._text(forms[2], "couriers", "合作快递／物流", "每行一个物流名称，可填写自定义物流")
        self._bool(forms[2], "custom_courier", "支持客户指定快递")
        self._text(forms[2], "allowed_couriers", "可指定的快递", "每行一个名称；支持指定快递时至少填写一项")
        shipping = QComboBox()
        shipping.setMinimumHeight(32)
        shipping.setEditable(True)
        shipping.addItems(["", "24小时内", "48小时内", "72小时内", "14点前下单，当天发货"])
        shipping.setCurrentText(self.profile["shipping_time"])
        shipping.lineEdit().setMaxLength(300)
        shipping.lineEdit().setPlaceholderText("选择通常发货时间，或填写其他发货政策")
        self.controls["shipping_time"] = shipping
        forms[3].addRow("一般多久发货", shipping)
        self._bool(forms[3], "insurance", "提供运费险")
        self._combo(forms[3], "insurance_overage", "运费险超额承担方", [("未配置", "")] + [(x, x) for x in ("商家承担", "买家承担", "双方协商")])
        self._text(forms[3], "insurance_note", "运费险其他说明")
        for toggle, title, note in (("exchange", "支持换货", "exchange_note"), ("refund", "支持退货退款", "refund_note")):
            self._bool(forms[4], toggle, title)
            self._text(forms[4], note, TEXT_FIELDS[note][0])
        self._bool(forms[4], "review_gift", "好评有礼活动")
        self._text(forms[4], "gift_description", "活动权益说明")
        self._text(forms[4], "gift_process", "参与／领取流程")
        self._bool(forms[4], "compensation", "支持小额补偿")
        amount = QLineEdit(self.profile["compensation_limit"])
        amount.setMinimumHeight(32)
        amount.setMaxLength(13)
        amount.setPlaceholderText("金额上限，最多两位小数；具体赔付仍由人工处理")
        self.controls["compensation_limit"] = amount
        forms[4].addRow("小额补偿上限（元）", amount)
        self._text(forms[4], "compensation_note", "补偿说明")
        summary_wrap = QWidget()
        summary_wrap.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        summary_row = QHBoxLayout(summary_wrap)
        summary_row.setContentsMargins(0, 8, 0, 8)
        self.summary_card = QFrame()
        self.summary_card.setObjectName("setup-summary-card")
        self.summary_card.setMaximumWidth(540)
        card_layout = QVBoxLayout(self.summary_card)
        card_layout.setContentsMargins(20, 16, 20, 16)
        summary_title = QLabel("你的店铺信息摘要：")
        summary_title.setStyleSheet("font-size:16px;font-weight:600;color:#142235;")
        card_layout.addWidget(summary_title)
        self.summary = QPlainTextEdit()
        self.summary.setObjectName("setup-summary-text")
        self.summary.setAccessibleName("本店待保存信息摘要")
        self.summary.setReadOnly(True)
        self.summary.setMinimumHeight(220)
        card_layout.addWidget(self.summary)
        summary_row.addStretch(1)
        summary_row.addWidget(self.summary_card, 3)
        summary_row.addStretch(1)
        self.restore_policy_defaults_button = QPushButton("填入默认物流和售后配置")
        self.restore_policy_defaults_button.setMinimumHeight(32)
        self.restore_policy_defaults_button.clicked.connect(self._stage_policy_defaults)
        forms[5].addRow(self.restore_policy_defaults_button)
        self.copy_button = QPushButton("复制配置到其他店铺")
        self.copy_button.setMinimumHeight(32)
        self.copy_button.setEnabled(callable(copy_callback))
        self.copy_button.clicked.connect(self.copy_settings)
        forms[5].addRow(self.copy_button)
        forms[5].addRow(summary_wrap)
        self.draft_guard_note = QLabel("")
        self.draft_guard_note.setWordWrap(True)
        self.draft_guard_note.setTextFormat(Qt.TextFormat.PlainText)
        self.draft_guard_note.hide()
        outer.addWidget(self.draft_guard_note)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        footer_content = QWidget()
        footer_content.setObjectName('setup-footer-content')
        buttons = QHBoxLayout(footer_content)
        buttons.setContentsMargins(0, 0, 0, 0)
        self.cancel_button = QPushButton("稍后再说")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)
        self.previous_button = QPushButton("上一步")
        self.previous_button.clicked.connect(lambda: self.set_step(self.pages.currentIndex() - 1))
        self.next_button = QPushButton("下一步")
        self.next_button.clicked.connect(self._next_step)
        self.save_button = QPushButton("保存并完成")
        self.save_button.setObjectName("setup-save")
        self.save_button.clicked.connect(self.save)
        # Keep the bottom actions easy to identify and use at each step.
        for button in (self.cancel_button, self.previous_button, self.next_button, self.save_button):
            button.setMinimumHeight(40)
            button.setMinimumWidth(88)
        self.save_button.setMinimumWidth(144)
        self.next_button.setMinimumWidth(120)
        for button in (self.previous_button, self.next_button, self.save_button):
            buttons.addWidget(button)
        self.footer_scroll = _SetupHorizontalStrip(footer_content, 40, 'setup-footer-scroll', self)
        self.footer_scroll.setAccessibleName('配置操作，可水平滚动')
        outer.addWidget(self.footer_scroll)
        self._pending_footer_scroll = None
        self._footer_reveal_timer = QTimer(self)
        self._footer_reveal_timer.setSingleShot(True)
        self._footer_reveal_timer.timeout.connect(self._reveal_final_action)
        for key in ("custom_courier", "insurance", "exchange", "refund", "review_gift", "compensation"):
            self.controls[key].currentIndexChanged.connect(self._update_dependencies)
        self._update_dependencies()
        self.set_step(0)
        for widget in self.findChildren(QWidget):
            widget.installEventFilter(self)

    def set_draft_guard_note(self, text):
        self.draft_guard_note.setText(text)
        self.draft_guard_note.setVisible(bool(text))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress):
            self._draft_user_focus_serial += 1
        if isinstance(watched, (QLineEdit, QPlainTextEdit)):
            if event.type() == QEvent.Type.FocusIn and not watched.isReadOnly():
                self._draft_focus = watched
                self._draft_selection = None
            elif event.type() == QEvent.Type.FocusOut and self._draft_focus is watched:
                if isinstance(watched, QLineEdit):
                    self._draft_selection = (watched.cursorPosition(), watched.selectionStart(),
                                             len(watched.selectedText()))
                else:
                    cursor = watched.textCursor()
                    self._draft_selection = (cursor.position(), cursor.anchor())
        return super().eventFilter(watched, event)

    def _restore_draft_focus_on_show(self, *, immediate=False):
        editor, selection = self._draft_focus, self._draft_selection
        serial = self._draft_user_focus_serial
        if editor is None or sip.isdeleted(editor):
            return
        def restore():
            if (sip.isdeleted(self) or sip.isdeleted(editor) or serial != self._draft_user_focus_serial
                    or not self.isVisible()
                    or not editor.isVisibleTo(self) or not editor.isEnabled()):
                return
            editor.setFocus(Qt.FocusReason.OtherFocusReason)
            if selection is None:
                return
            if isinstance(editor, QLineEdit):
                cursor, start, length = selection
                if start >= 0 and length:
                    editor.setSelection(start, length)
                else:
                    editor.setCursorPosition(cursor)
            else:
                position, anchor = selection
                cursor = editor.textCursor()
                cursor.setPosition(anchor)
                cursor.setPosition(position, cursor.MoveMode.KeepAnchor)
                editor.setTextCursor(cursor)
        if immediate:
            restore()
        else:
            QTimer.singleShot(0, restore)

    def _raw_draft_state(self):
        """Capture unvalidated control contents, not normalized service values."""
        result = []
        for key, control in self.controls.items():
            if isinstance(control, ReceptionMultiSelect):
                value = (tuple(control.selected_values()), control.search.text())
            elif isinstance(control, QPlainTextEdit):
                value = control.toPlainText()
            elif isinstance(control, QComboBox):
                value = (control.currentIndex(), control.currentText())
            else:
                value = control.text()
            result.append((key, value))
        return (tuple(result), self.style_combo.currentText(), self.length_slider.value())

    def _build_style_step(self, form, settings):
        self.style_step = _StyleStep()
        options = QWidget()
        options.setMaximumWidth(376)
        options.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(options)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        label = QLabel("选择基础风格（必选）")
        label.setStyleSheet("font-size:13px")
        layout.addWidget(label)
        # Retain the existing draft/save interface without exposing a second
        # selection control. Its parent is explicit; it cannot become a popup.
        self.style_combo = QComboBox(options)
        self.style_combo.addItems(REPLY_STYLES)
        self.legacy_style_button = None
        if settings["reply_style"] in LEGACY_REPLY_STYLES:
            self.style_combo.addItem(settings["reply_style"])
            self.legacy_style_button = QPushButton("保留已有风格：" + settings["reply_style"] + "（兼容）", options)
            self.legacy_style_button.setMinimumHeight(32)
            self.legacy_style_button.setCheckable(True)
            self.legacy_style_button.setAutoExclusive(True)
            self.legacy_style_button.clicked.connect(lambda: self.style_combo.setCurrentText(self.initial_style))
            layout.addWidget(self.legacy_style_button)
        self.style_combo.setCurrentText(settings["reply_style"])
        self.style_combo.hide()
        choices = QGridLayout()
        choices.setContentsMargins(0, 4, 0, 0)
        choices.setSpacing(4)
        self.style_buttons = {}
        for index, style in enumerate(REPLY_STYLES):
            button = QPushButton()
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setMaximumWidth(180)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            button.setMinimumHeight(60)
            button.setAccessibleName(style + "，" + _STYLE_SAMPLES[style][0])
            button.setStyleSheet("""
                QPushButton {background:#FFFFFF;border:1px solid #DCE4EF;border-radius:8px;padding:0;}
                QPushButton:hover {background:#F3F6FF;border-color:#4265F5;}
                QPushButton:checked {background:#EAF0FF;border:2px solid #4265F5;}
                QPushButton:focus {border:2px solid #3D5BD6;}
            """)
            contents = QVBoxLayout(button)
            contents.setContentsMargins(10, 8, 10, 8)
            contents.setSpacing(1)
            for text, css in ((style, "font-size:13px;font-weight:500"),
                              (_STYLE_SAMPLES[style][0], "font-size:12px;color:#52647A")):
                text_label = QLabel(text)
                text_label.setWordWrap(True)
                text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                text_label.setStyleSheet(css)
                contents.addWidget(text_label)
            button.clicked.connect(lambda _=False, value=style: self.style_combo.setCurrentText(value))
            choices.addWidget(button, index // 2, index % 2)
            self.style_buttons[style] = button
        layout.addLayout(choices)
        layout.addSpacing(8)
        length_title = QLabel("回复热度（长度控制）")
        length_title.setStyleSheet("font-size:14px;font-weight:500")
        layout.addWidget(length_title)
        length = QComboBox(options)
        for value in ("", "精简", "适中", "自由"):
            length.addItem(value or "未配置", value)
        length.setCurrentIndex(length.findData(self.profile["reply_length"]))
        length.hide()
        self.controls["reply_length"] = length
        self.length_unconfigured = QCheckBox("保留未配置", options)
        self.length_unconfigured.setAccessibleName("回复长度未配置，保留原规则")
        layout.addWidget(self.length_unconfigured)
        slider_row = QHBoxLayout()
        slider_row.setSpacing(8)
        slider_row.addWidget(QLabel("精简"))
        self.length_slider = QSlider(Qt.Orientation.Horizontal)
        self.length_slider.setRange(0, 2)
        self.length_slider.setSingleStep(1)
        self.length_slider.setPageStep(1)
        self.length_slider.setAccessibleName("回复热度：0精简、1适中、2自由")
        slider_row.addWidget(self.length_slider, 1)
        slider_row.addWidget(QLabel("自由"))
        layout.addLayout(slider_row)
        self.length_value = QLabel()
        self.length_value.setStyleSheet("font-size:12px;color:#52647A")
        layout.addWidget(self.length_value)
        self.length_slider.valueChanged.connect(self._change_length)
        self.length_unconfigured.toggled.connect(self._toggle_length_unconfigured)
        length.currentIndexChanged.connect(self._sync_length)
        self._sync_length()
        note = QLabel("预览按基础风格展示固定样例；长度设置保存后用于实际回复。")
        note.setWordWrap(True)
        note.setStyleSheet("font-size:12px;color:#52647A")
        layout.addWidget(note)
        layout.addStretch(1)
        self.style_step.columns.addWidget(options, 1, Qt.AlignmentFlag.AlignTop)

        self.style_preview = QFrame()
        self.style_preview.setObjectName("stylePreview")
        self.style_preview.setMaximumWidth(480)
        self.style_preview.setStyleSheet("QFrame#stylePreview {background:#F3F7FC;border:1px solid #DCE4EF;border-radius:8px;}")
        preview = QVBoxLayout(self.style_preview)
        preview.setContentsMargins(12, 8, 12, 14)
        preview.setSpacing(12)
        heading = QLabel("对话预览 · 本地样例")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.setStyleSheet("font-size:14px;font-weight:500")
        preview.addWidget(heading)
        self.style_preview_question = self._preview_message(preview, "客户", "客", "这个有货吗？", False)
        self.style_preview_reply = self._preview_message(preview, "AI", "AI", "", True)
        self.style_preview_note = QLabel("仅展示表达方式，不代表商品库存，也不会发送给客户。")
        self.style_preview_note.setWordWrap(True)
        self.style_preview_note.setStyleSheet("font-size:12px;color:#52647A")
        preview.addWidget(self.style_preview_note)
        self.style_step.columns.addWidget(self.style_preview, 1, Qt.AlignmentFlag.AlignTop)
        form.addRow(self.style_step)
        self.style_combo.currentTextChanged.connect(self._update_style_preview)
        self._update_style_preview()

    @staticmethod
    def _preview_message(layout, role, initials, text, outgoing):
        role_label = QLabel(role)
        role_label.setAlignment(Qt.AlignmentFlag.AlignRight if outgoing else Qt.AlignmentFlag.AlignLeft)
        role_label.setStyleSheet("font-size:12px;font-weight:500;color:#52647A")
        layout.addWidget(role_label)
        row = QHBoxLayout()
        row.setSpacing(8)
        avatar = QLabel(initials)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setFixedSize(28, 28)
        avatar.setStyleSheet("font-size:12px;color:#3D5BD6;background:#E3EBFF;border-radius:14px")
        bubble = QLabel(text)
        bubble.setTextFormat(Qt.TextFormat.PlainText)
        bubble.setWordWrap(True)
        bubble.setMaximumWidth(150)
        bubble.setStyleSheet("font-size:12px;background:" + ("#E3EBFF" if outgoing else "#FFFFFF")
                            + ";color:#142235;padding:10px 8px;border-radius:10px")
        if outgoing:
            row.addStretch(1)
            row.addWidget(bubble)
            row.addWidget(avatar, 0, Qt.AlignmentFlag.AlignBottom)
        else:
            row.addWidget(avatar, 0, Qt.AlignmentFlag.AlignBottom)
            row.addWidget(bubble)
            row.addStretch(1)
        layout.addLayout(row)
        return bubble

    def _update_style_preview(self, *_):
        style = self.style_combo.currentText()
        for value, button in self.style_buttons.items():
            button.setChecked(value == style)
        if self.legacy_style_button is not None:
            self.legacy_style_button.setChecked(style == self.initial_style)
        sample = (_STYLE_SAMPLES if style in _STYLE_SAMPLES else _LEGACY_STYLE_SAMPLES)[style][1]
        self.style_preview_reply.setText(sample)
        self.style_preview_reply.setAccessibleName(style + "回复样例：" + sample)

    def _sync_length(self, *_):
        value = self.controls["reply_length"].currentData()
        self.length_unconfigured.blockSignals(True)
        self.length_slider.blockSignals(True)
        try:
            self.length_unconfigured.setChecked(value == "")
            self.length_slider.setEnabled(value != "")
            self.length_slider.setValue(("精简", "适中", "自由").index(value) if value else 1)
            self.length_value.setText(value or "未配置：保存时保留原规则")
        finally:
            self.length_unconfigured.blockSignals(False)
            self.length_slider.blockSignals(False)

    def _change_length(self, index):
        if not self.length_unconfigured.isChecked():
            self.controls["reply_length"].setCurrentIndex(index + 1)

    def _toggle_length_unconfigured(self, unconfigured):
        self.controls["reply_length"].setCurrentIndex(0 if unconfigured else self.length_slider.value() + 1)

    def _update_dependencies(self, *_):
        dependencies = {"custom_courier": ("allowed_couriers",),
                        "insurance": ("insurance_overage", "insurance_note"),
                        "exchange": ("exchange_note",), "refund": ("refund_note",),
                        "review_gift": ("gift_description", "gift_process"),
                        "compensation": ("compensation_limit", "compensation_note")}
        for parent, children in dependencies.items():
            for key in children:
                self.controls[key].setEnabled(self.controls[parent].currentData() is True)

    def _combo(self, form, key, label, choices):
        combo = QComboBox()
        combo.setMinimumHeight(32)
        for title, value in choices:
            combo.addItem(title, value)
        # findData(None) is unreliable on some Qt bindings; compare in Python.
        combo.setCurrentIndex(next(i for i in range(combo.count()) if combo.itemData(i) == self.profile[key]))
        self.controls[key] = combo
        form.addRow(label, combo)

    def _bool(self, form, key, label):
        self._combo(form, key, label, (("未配置", None), ("是", True), ("否", False)))

    def _text(self, form, key, label, placeholder="只填写本店已确认的政策，未知可留空"):
        value = self.profile[key]
        if isinstance(value, list):
            edit = ReceptionMultiSelect(value, options=COMMON_COURIERS if key != "origins" else (),
                                        label={"origins": "发货地", "couriers": "物流", "allowed_couriers": "可指定快递"}[key],
                                        split_commas=key != "origins")
            self.controls[key] = edit
            form.addRow(label, edit)
            return
        edit = QPlainTextEdit("\n".join(value) if isinstance(value, list) else value)
        edit.setMaximumHeight(78)
        edit.setPlaceholderText(placeholder)
        self.controls[key] = edit
        form.addRow(label, edit)

    def values(self):
        result = {}
        for key, control in self.controls.items():
            if isinstance(control, ReceptionMultiSelect):
                result[key] = control.selected_values()
            elif isinstance(control, QPlainTextEdit):
                text = control.toPlainText()
                result[key] = [x.strip() for x in re.split(r"[\n,，、]+", text) if x.strip()] if isinstance(DEFAULT_PROFILE[key], list) else text
            elif isinstance(control, QComboBox):
                result[key] = control.currentText() if key == "shipping_time" else control.currentData()
            else:
                result[key] = control.text()
        return normalize_service_profile(result)

    def _next_step(self):
        previous_step = self.pages.currentIndex()
        scrollbar = self.footer_scroll.horizontalScrollBar()
        previous_scroll = scrollbar.value()
        was_at_end = previous_scroll == scrollbar.maximum()
        self.set_step(previous_step + 1)
        if previous_step == 4 and self.pages.currentIndex() == 5 and was_at_end:
            # The newly visible save button is wider than Next; its geometry
            # and the scrollbar range settle on the next Qt event-loop turn.
            self._pending_footer_scroll = previous_scroll
            self._footer_reveal_timer.start(0)

    def _reveal_final_action(self):
        previous_scroll, self._pending_footer_scroll = self._pending_footer_scroll, None
        if (previous_scroll is None or not self.isVisible() or self.pages.currentIndex() != 5
                or not self.save_button.isVisible()):
            return
        if self.footer_scroll.horizontalScrollBar().value() != previous_scroll:
            return  # Do not override a scroll made while the update was pending.
        focus = QApplication.focusWidget()
        if focus is not None and focus is not self.save_button and self.footer_scroll.isAncestorOf(focus):
            return  # Keep a newly focused footer action visible.
        self.footer_scroll.ensureWidgetVisible(self.save_button, 0, 0)

    def set_step(self, index):
        self._footer_reveal_timer.stop()
        self._pending_footer_scroll = None
        index = max(0, min(index, len(self.STEPS) - 1))
        self.status.clear()
        if index == 5:
            try:
                facts = service_profile_context(self.values())
            except ValueError as exc:
                self.status.setText(str(exc))
                for i, button in enumerate(self.step_buttons):
                    button.setChecked(i == self.pages.currentIndex())
                return
            self.summary.setPlainText("客服风格：" + self.style_combo.currentText() + "\n\n" + (facts or "尚未填写物流或售后事实。") + "\n\n未配置的项目不会被解释为支持或不支持。保存不会开启自动回复。")
        self.pages.setCurrentIndex(index)
        self.pages.setAccessibleName(f"店铺设置，第 {index + 1} / {len(self.STEPS)} 步：{self.STEPS[index]}")
        for i, button in enumerate(self.step_buttons):
            button.set_progress(index)
        self.step_scroll.ensureWidgetVisible(self.step_buttons[index], 0, 0)
        self.previous_button.setEnabled(index > 0)
        self.next_button.setVisible(index < 5)
        self.save_button.setVisible(index == 5)

    def _stage_policy_defaults(self):
        before = self._raw_draft_state()
        answer = QMessageBox.question(
            self, "填入默认配置", "将物流、售后政策和回复长度改为未配置？请检查摘要后再保存。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if (answer != QMessageBox.StandardButton.Yes or sip.isdeleted(self)
                or self.pages.currentIndex() != 5 or self._raw_draft_state() != before):
            return
        for key, control in self.controls.items():
            default = DEFAULT_PROFILE[key]
            if isinstance(control, ReceptionMultiSelect):
                control.set_values(default)
                control.search.clear()
            elif isinstance(control, QComboBox) and key != "shipping_time":
                control.setCurrentIndex(next(i for i in range(control.count()) if control.itemData(i) == default))
            elif isinstance(control, QPlainTextEdit):
                control.setPlainText(default)
            elif isinstance(control, QComboBox):
                control.setCurrentText(default)
            else:
                control.setText(default)
        self.set_step(5)
        self.status.setText("默认配置已填入草稿，保存后生效。")

    def save(self):
        if self.pages.currentIndex() != 5:
            return False
        self._save_succeeded = False
        self.failure_detail = ""
        try:
            before = self._raw_draft_state()
            profile = self.values()
            saved = self.save_callback(profile, self.style_combo.currentText())
        except Exception:
            saved = False
        if sip.isdeleted(self):
            # The callback may destroy the containing UI after the service
            # returns. Do not touch deleted Qt children or retry the write.
            return bool(saved)
        if not saved:
            self.status.setText(self.failure_detail or "保存未完成，请核对店铺身份和字段。当前填写内容仍保留。")
            return False
        try:
            changed_after_submit = self._raw_draft_state() != before
        except RuntimeError:
            self.status.setText("保存结果已提交，但页面状态无法确认；请核对配置后再操作。")
            return False
        if changed_after_submit:
            self.status.setText("提交时的配置已保存；之后的新修改仍未保存。请复制并核对后重新设置。")
            return False
        self._save_succeeded = True
        self.accept()
        return True

    def copy_settings(self):
        self.failure_detail = ""
        try:
            if self.values() != self.profile or self.style_combo.currentText() != self.initial_style:
                self.status.setText("请先保存本次修改，再从店铺 AI 配置页复制基础配置。")
                return False
            if not callable(self.copy_callback) or self.copy_callback() is not True:
                self.status.setText(self.failure_detail or "请先保存本店六步配置，并核对目标店铺后再复制。")
                return False
        except Exception:
            self.status.setText("复制入口暂不可用；当前填写内容保留。")
            return False
        return True
