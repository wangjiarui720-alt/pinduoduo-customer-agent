"""Shop management for the one existing native reception host."""
from __future__ import annotations
import os
from copy import deepcopy
from html import escape
from weakref import ref

from PyQt6 import sip
from PyQt6.QtCore import Qt, QTimer, QSignalBlocker, QEvent, pyqtSignal, QSize, QPoint, QRectF, QItemSelectionModel
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLayout, QScrollArea,
    QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QComboBox, QCheckBox, QWidget, QMessageBox, QApplication, QSizePolicy, QToolTip,
    QStyledItemDelegate, QStyleOptionViewItem, QStyle,
)
from ui.reception_visual import ReceptionSwitch
from ui.reception_status_reporter import count_requested_reception_stores, reception_preparing_detail, reception_status_category
from core.reception_reply_strategies import official_id_present


class _ManagerFilterComboBox(QComboBox):
    """Draw the reference's understated chevron without external assets."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor('#A4B1C4' if self.isEnabled() else '#D2D8E2'))
        pen.setWidthF(1.2)
        painter.setPen(pen)
        center = 11 if self.layoutDirection() == Qt.LayoutDirection.RightToLeft else self.width() - 11
        middle = self.height() // 2
        painter.drawLine(center - 3, middle - 1, center, middle + 2)
        painter.drawLine(center, middle + 2, center + 3, middle - 1)
        painter.end()


def _rounded_manager_avatar(source, *, device_pixel_ratio=1.0):
    """Center-crop a 28px logical avatar at the target screen's density."""
    if source is None or source.isNull():
        return QPixmap()
    try:
        ratio = float(device_pixel_ratio)
        if not 0 < ratio <= 8:
            ratio = 1.0
    except (TypeError, ValueError, OverflowError):
        ratio = 1.0
    side = min(source.width(), source.height())
    if side <= 0:
        return QPixmap()
    square = source.copy((source.width()-side)//2, (source.height()-side)//2, side, side)
    square.setDevicePixelRatio(1.0)
    pixels = max(1, round(28 * ratio))
    square = square.scaled(pixels, pixels, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    result = QPixmap(pixels, pixels)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, pixels, pixels), 8 * ratio, 8 * ratio)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, square)
    painter.end()
    result.setDevicePixelRatio(ratio)
    return result


def _show_manager_platform_avatar(label, icon):
    label._manager_avatar_identity = None
    label.setPixmap(icon.pixmap(18, 18))
    if not sip.isdeleted(label):
        label.setAccessibleName("平台头像占位：" + (label.property("avatarPlatformName") or "平台待核验"))


class _ManagerAvatarLabel(QLabel):
    """Remeasure through the existing verified avatar path on screen changes."""
    def __init__(self, owner):
        super().__init__()
        self._owner_ref = ref(owner)

    def setAccessibleName(self, name):
        super().setAccessibleName(name)
        self.setToolTip(_platform_tooltip(name))

    def event(self, event):
        result = super().event(event)
        if event.type() == QEvent.Type.DevicePixelRatioChange and hasattr(self, '_owner_ref'):
            owner = self._owner_ref()
            if owner is not None and not sip.isdeleted(owner) and not getattr(owner, '_disposed', True):
                owner._schedule_avatar_scroll()
        return result


class _ScopedWidePolicySwitch(ReceptionSwitch):
    """Bind a physical press to the store row visible when it began."""

    def __init__(self, label, owner, sid, binding, box, column, identity_epoch, *, size, policy):
        super().__init__(label, size=size)
        self.setProperty("showAiMark", policy == "ai")
        self._owner = owner
        self._policy = policy
        self._identity = (sid, binding, box, column, identity_epoch)
        self._press_scope = None
        self._dispatch_scope = None
        self._press_pilot = None
        self._dispatch_pilot = None
        self.pressed.connect(self._capture)

    def _capture(self):
        sid = self._identity[0]
        if not self._owner._acquire_wide_policy(sid):
            return
        try:
            # A nested press must not overwrite the outer press's mode or
            # ownership before it fails to acquire the per-store lock.
            self._press_scope = None
            self._press_pilot = os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1'
            self._press_scope = self._owner._capture_wide_policy_scope(self, self._identity)
        finally:
            self._owner._release_wide_policy(sid)

    def nextCheckState(self):
        if getattr(self, '_policy_pending', False):
            return
        scope, self._press_scope = self._press_scope, None
        pressed_pilot, self._press_pilot = self._press_pilot, None
        sid = self._identity[0]
        if not self._owner._acquire_wide_policy(sid):
            # Reentrant click while the outer click holds the lock: the outer
            # nextCheckState still needs its pending press values after this
            # inner click unwinds, so restore what was just consumed.
            self._press_scope, self._press_pilot = scope, pressed_pilot
            return
        try:
            if scope is None or not self._owner._wide_policy_scope_current(self, scope, scope[-2]):
                self._owner._reject_wide_policy(sid)
                return
            if not self._owner._ai_preference_matches_switch(self, self._identity):
                self._owner._row_snapshot = None
                self._owner._reject_wide_policy(sid)
                return
            if not self._owner._wide_policy_scope_current(self, scope, scope[-2]):
                self._owner._reject_wide_policy(sid)
                return
            if self._policy == 'auto' and not self.isChecked() and pressed_pilot != (os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1'):
                self._owner._reject_pilot_policy_change(sid)
                return
            if self._policy == 'auto' and not self.isChecked() and os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1':
                self._owner._reject_pilot_policy_start(sid)
                return
            self._dispatch_scope = scope
            self._dispatch_pilot = pressed_pilot
            try:
                super().nextCheckState()
            finally:
                self._dispatch_scope = None
                self._dispatch_pilot = None
        finally:
            self._owner._release_wide_policy(sid)

    def focusOutEvent(self, event):
        self._press_scope = None
        self._press_pilot = None
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._press_scope = None
        self._press_pilot = None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and (event.modifiers() != Qt.KeyboardModifier.NoModifier or event.isAutoRepeat()):
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and (event.modifiers() != Qt.KeyboardModifier.NoModifier or event.isAutoRepeat()):
            if not event.isAutoRepeat():
                self.setDown(False)
                self._press_scope = None
            event.accept()
            return
        super().keyReleaseEvent(event)
        self._press_scope = None
        self._press_pilot = None


class _ScopedCompactPolicySwitch(_ScopedWidePolicySwitch):
    """Bind a compact-row press to its store and current UI context."""

    def _capture(self):
        sid = self._identity[0]
        if not self._owner._acquire_wide_policy(sid):
            return
        try:
            self._press_scope = None
            self._press_pilot = os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1'
            self._press_scope = self._owner._capture_compact_policy_scope(self, self._identity)
        finally:
            self._owner._release_wide_policy(sid)

    def nextCheckState(self):
        if getattr(self, '_policy_pending', False):
            return
        scope, self._press_scope = self._press_scope, None
        pressed_pilot, self._press_pilot = self._press_pilot, None
        sid = self._identity[0]
        if not self._owner._acquire_wide_policy(sid):
            # Same reentrant-click restore as the wide switch above.
            self._press_scope, self._press_pilot = scope, pressed_pilot
            return
        try:
            if scope is None or not self._owner._compact_policy_scope_current(self, scope, scope[-2]):
                self._owner._reject_wide_policy(sid)
                return
            if not self._owner._ai_preference_matches_switch(self, self._identity):
                self._owner._row_snapshot = None
                self._owner._reject_wide_policy(sid)
                return
            if not self._owner._compact_policy_scope_current(self, scope, scope[-2]):
                self._owner._reject_wide_policy(sid)
                return
            if self._policy == 'auto' and not self.isChecked() and pressed_pilot != (os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1'):
                self._owner._reject_pilot_policy_change(sid)
                return
            if self._policy == 'auto' and not self.isChecked() and os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1':
                self._owner._reject_pilot_policy_start(sid)
                return
            self._dispatch_scope = scope
            self._dispatch_pilot = pressed_pilot
            try:
                ReceptionSwitch.nextCheckState(self)
            finally:
                self._dispatch_scope = None
                self._dispatch_pilot = None
        finally:
            self._owner._release_wide_policy(sid)


# The search and batch controls live inside separately styled scroll areas.
# Apply their visual roles on the controls themselves so nested styles do not
# replace the intended primary and destructive states.
_PRIMARY_ACTION_STYLE = """
    QPushButton { font-size:13px; padding:0 12px; background:#4265F5;
                  border:1px solid #4265F5; border-radius:4px; color:white; }
    QPushButton:hover { background:#3D5BD6; border-color:#3D5BD6; }
    QPushButton:pressed { background:#304ABF; border-color:#304ABF; }
    QPushButton:focus { border:1px solid #1B45B5; }
    QPushButton:disabled { background:#F3F7FC; color:#9AA5B1; border-color:#D7E3F0; }
"""
_DANGER_ACTION_STYLE = """
    QPushButton { font-size:13px; padding:0 12px; background:white;
                  border:1px solid #F5222D; border-radius:4px; color:#F5222D; }
    QPushButton:hover { background:#FFF1F0; }
    QPushButton:pressed { background:#FFE2E1; }
    QPushButton:focus { border:1px solid #B91C27; }
    QPushButton:disabled { background:#F3F7FC; color:#9AA5B1; border-color:#D7E3F0; }
"""
_SECONDARY_ACTION_STYLE = """
    QPushButton { font-size:13px; padding:0 12px; background:#E9F2FD;
                  border:1px solid #E9F2FD; border-radius:4px; color:#142235; }
    QPushButton:hover { background:#DCEBFC; border-color:#DCEBFC; }
    QPushButton:pressed { background:#D0E2FA; border-color:#D0E2FA; }
    QPushButton:focus { border:1px solid #3D5BD6; }
    QPushButton:disabled { background:#F3F7FC; color:#9AA5B1; border-color:#D7E3F0; }
"""
_ROW_ACTION_STYLE = """
    QPushButton { padding:0; border:1px solid transparent; border-radius:4px;
                  background:transparent; color:#66758A; }
    QPushButton:hover { background:#E8F1FB; color:#2864E8; }
    QPushButton:focus { border:1px solid #3D5BD6; }
    QPushButton:disabled { background:transparent; color:#9AA5B1; border-color:transparent; }
"""
_ROW_DELETE_ACTION_STYLE = """
    QPushButton { padding:0; border:1px solid transparent; border-radius:4px;
                  background:transparent; color:#F5222D; }
    QPushButton:hover { background:#FFF1F0; }
    QPushButton:focus { border:1px solid #B42318; }
    QPushButton:disabled { background:transparent; color:#9AA5B1; border-color:transparent; }
"""

_STATUS_PROOF_FIELDS = ('phase', 'reason', 'enabled', 'ready', 'desired', 'in_flight',
                        'dispatch_pending', 'reconnecting', 'recovery_phase', 'recovery_reason',
                        'stop_unverified', 'unverified_dispatch', 'last_reply_phase', 'last_reply_reason',
                        'preflight_phase', 'preflight_reason', 'preflight_ready')

_LOGIN_STATUS_EXPLANATION = '显示本软件的账号登录核验结果，不代表平台客服在线或自动接待正在运行。'


class _StatusFilterUnavailable(Exception):
    """The live store status used by the active filter could not be read."""


def _manager_platform_name(session):
    """Name used by the manager; retain configured non-default platform names."""
    name = str(session.get("platform_name") or session.get("platform") or "")
    if session.get("platform") == "douyin" and name == "抖音":
        return "抖音飞鸽"
    return name


def _compact_strategy_status(text):
    """Short visible summary; full conservative scope is available in tooltip."""
    return {
        "已配置候选策略 · 实际命中待核验": "候选·命中待核验",
        "已配置候选策略 · 店铺身份及命中待核验": "身份/命中待核验",
        "店铺身份待核验 · 策略范围未确认": "身份/范围待核验",
        "店铺平台待核验 · 策略范围未确认": "平台/范围待核验",
        "无适用策略 · 按本店配置处理": "无适用策略",
        "未设置": "未设置",
        "策略状态暂未核验": "策略状态待核验",
    }.get(text, "策略状态待核验")


def _platform_tooltip(text):
    """Keep platform names literal even if Qt detects HTML-like text."""
    return '<qt>' + escape(text, quote=True).replace('\n', '<br>') + '</qt>'


def _confirm_delete(parent, title, text, buttons, default_button):
    """Show store identities literally, including HTML-like names."""
    dialog = QMessageBox(parent)
    dialog.setIcon(QMessageBox.Icon.Question)
    dialog.setWindowTitle(title)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(text)
    dialog.setStandardButtons(buttons)
    dialog.setDefaultButton(default_button)
    dialog.setEscapeButton(QMessageBox.StandardButton.Cancel)
    return dialog.exec()


def _reception_status_proof(state):
    """Only compare the bounded fields used by the existing status formatter."""
    if type(state) is not dict or type(state.get('phase')) is not str:
        return None
    if state['phase'] not in {'OFF', 'PAUSED', 'BLOCKED', 'RUNNING', 'PREPARING', 'STARTING',
                              'RECONNECTING', 'STOP_UNVERIFIED', 'SEND_UNVERIFIED', 'PARTIAL', 'DISPOSED'}:
        return None
    if type(state.get('enabled')) is not bool or type(state.get('ready')) is not bool:
        return None
    result = {}
    for key in _STATUS_PROOF_FIELDS:
        value = state.get(key)
        if value is not None and type(value) not in (str, bool):
            return None
        if value is not None:
            result[key] = value
    return result


class _WidgetCellDelegate(QStyledItemDelegate):
    """有内嵌控件的单元格不再绘制 item 文本。

    行选中时 Qt 用 HighlightedText 调色板色绘制 item 文本并忽略
    透明前景（setForeground(QColor(transparent)) 只对非选中态生效），
    导致底层数据文本以蓝色透出、与上层内嵌控件文字重叠。这里沿用
    Knowledge_ui 委托的模式：控件存在的单元格置空 opt.text 后交给
    基类绘制（保留选中背景与焦点框）。
    """

    def __init__(self, table, parent=None):
        super().__init__(parent)
        self._table = table

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        if self._table.cellWidget(index.row(), index.column()) is not None:
            opt.text = ''
            opt.icon = QIcon()
        # 手动 drawControl：QStyledItemDelegate.paint 会重新 initStyleOption
        # 从而覆盖 opt.text，必须绕过它才能隐藏底层数据文本。
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)


class _ElidingLabel(QLabel):
    """Show clipping explicitly while retaining the complete status in the tooltip."""
    def __init__(self, text, parent=None):
        super().__init__(parent)
        self._full_text = str(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setToolTip(_platform_tooltip(self._full_text))
        self.setAccessibleName(self._full_text)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._update_text()

    def _update_text(self):
        self.setText(self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, max(0, self.width())))

    def set_full_text(self, text):
        self._full_text = str(text)
        self.setToolTip(_platform_tooltip(self._full_text))
        self.setAccessibleName(self._full_text)
        self._update_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, '_full_text'):
            self._update_text()


class _HorizontalToolBar(QScrollArea):
    """Keep a complete action row reachable when the configuration pane is narrow."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("QScrollArea {border:0; background:transparent;}")
        content = QWidget()
        stack = QVBoxLayout(content)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(8)
        self.row = QHBoxLayout()
        self.second_row = QHBoxLayout()
        for row in (self.row, self.second_row):
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            stack.addLayout(row)
        stack.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.setWidget(content)
        # QScrollArea enables a system-colored fill on setWidget(). Keep the
        # reference card/page background visible through each tool row.
        content.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        content.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        content.installEventFilter(self)
        self._focus_reveal_generation = 0
        self.viewport().installEventFilter(self)
        self.horizontalScrollBar().installEventFilter(self)
        self.horizontalScrollBar().rangeChanged.connect(self._fit_height)

    def _fit_height(self, *_):
        height = self.widget().sizeHint().height()
        if self.horizontalScrollBar().maximum() > 0:
            height += self.horizontalScrollBar().sizeHint().height()
        if self.height() != height:
            self.setFixedHeight(height)

    def eventFilter(self, watched, event):
        if (watched in (self.viewport(), self.horizontalScrollBar()) and
                event.type() in (QEvent.Type.Wheel, QEvent.Type.MouseButtonPress)):
            # A later correction must not undo an explicit user scroll.
            self._focus_reveal_generation += 1
        if watched is self.widget() and event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Show):
            self._fit_height()
        elif isinstance(watched, QWidget) and event.type() == QEvent.Type.FocusIn:
            # Qt's own FocusIn handling may scroll again after this filter.
            # Apply the final correction only if the same control still has
            # focus; weak refs avoid retaining a closed panel through the timer.
            self._focus_reveal_generation += 1
            generation = self._focus_reveal_generation
            toolbar_ref, control_ref = ref(self), ref(watched)
            def reveal():
                toolbar, control = toolbar_ref(), control_ref()
                if toolbar is None or control is None:
                    return
                try:
                    if not control.hasFocus() or toolbar._focus_reveal_generation != generation:
                        return
                    visible = toolbar.viewport().rect()
                    area = control.rect().translated(control.mapTo(toolbar.viewport(),
                                                                  control.rect().topLeft()))
                    bar = toolbar.horizontalScrollBar()
                    if area.left() < visible.left():
                        bar.setValue(bar.value() + area.left() - visible.left())
                    elif area.right() > visible.right():
                        bar.setValue(bar.value() + area.right() - visible.right())
                except RuntimeError:  # Qt may have already destroyed either widget.
                    pass
            QTimer.singleShot(0, reveal)
        return super().eventFilter(watched, event)

    def arrange(self, rows):
        """Move the existing widgets between rows without reparenting them."""
        for row in (self.row, self.second_row):
            while row.count():
                row.takeAt(0)
        for layout, widgets in zip((self.row, self.second_row), rows):
            for widget, stretch in widgets:
                layout.addWidget(widget, stretch)
                widget.installEventFilter(self)
            # A row with an expanding control already consumes spare width;
            # adding another stretch would split the space and pull the
            # filter actions away from the right edge of the reference layout.
            if widgets and not any(stretch for _widget, stretch in widgets):
                layout.addStretch(1)
        self.widget().layout().invalidate()
        self.widget().updateGeometry()
        self._fit_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_height()


class ReceptionShopManagerUI(QFrame):
    activate_reception = pyqtSignal()
    store_reconciliation_requested = pyqtSignal(object, object)
    # OneDesk 1:1（ShopReplyStrategyDialogWindow）：店铺卡「策略」→ 先弹绑定对话框
    store_binding_requested = pyqtSignal(str)

    def __init__(self, native_reception, parent=None):
        super().__init__(parent)
        if native_reception is None:
            raise ValueError("native_reception_required")
        self.native_reception = native_reception
        self._disposed = False
        self._read_failed = False
        self._scope_validation_depth = 0
        self._selected_session_id = ""
        self._selected_session_binding = None
        self._selection_binding_notice = None
        self._shop_action_generation = 0
        self._row_action_scopes = []
        self._login_navigation_notice = None
        self._policy_operation_notice = None
        self._policy_uncertain_notices = []
        self._policy_queue_pending = 0
        self._policy_queue_active = False
        self._policy_refresh_pending = False
        self._superseded_operation_notice = ""
        self._row_snapshot = None
        self._status_refresh_epoch = 0
        self._status_bindings = {}
        self._status_proofs = {}
        self._reconciliation_shop_ids = set()
        self._local_ids = {}
        self._directory_error = False
        self._compact_mode = False
        self._updating_table_layout = False
        self.setObjectName("原生店铺管理")
        self.setStyleSheet("""
            QFrame#原生店铺管理 { background:#F3F7FC; color:#142235; }
            QTableWidget { background:white; alternate-background-color:#F9FBFF; border:1px solid #D7E3F0; border-radius:8px; gridline-color:#EDF0F6; selection-background-color:#E8F0FF; selection-color:#275BDD; }
            QHeaderView::section { background:#F1F5FC; color:#66758A; border:0; border-bottom:1px solid #D7E3F0; padding:10px 4px; font-size:12px; font-weight:500; }
            QTableWidget::item { padding:0; border:0; border-bottom:1px solid #F3F7FC; }
        """)
        root = QVBoxLayout(self)
        from ui.reception_visual import apply_reception_palette
        apply_reception_palette(self)
        # The reference shop-management canvas is white; the shared palette
        # appends a gray frame rule, so override only this page after it.
        self.setStyleSheet(self.styleSheet() + "\nQFrame#原生店铺管理 { background:#FFFFFF; }")
        # ShopManageControl BAML: filter margin 24,20,24,12; card padding 16,
        # radius 8; controls 13 logical pixels and minimum height 32.
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        self.filter_card = QFrame()
        self.filter_card.setObjectName("shop-manager-filter-card")
        self.filter_card.setStyleSheet("""
            QFrame#shop-manager-filter-card {background:#F3F4F6; border-radius:8px;}
            QLabel {font-size:13px; color:#142235;}
            QLineEdit, QComboBox {
                background:#FFFFFF; border:1px solid #E1E6EF; border-radius:4px;
                color:#142235; font-size:13px; padding:0 8px;
            }
            QLineEdit:focus, QComboBox:focus {border-color:#326BFF;}
            QComboBox {padding-right:24px;}
            QComboBox::drop-down {border:0; width:22px;}
            QPushButton {font-size:13px; padding:0 12px;}
        """)
        filter_layout = QVBoxLayout(self.filter_card)
        filter_layout.setContentsMargins(16, 16, 16, 16)
        filter_layout.setSpacing(0)
        self.filter_scroll = _HorizontalToolBar()
        toolbar = self.filter_scroll.row
        self._platform_label = QLabel("平台")
        toolbar.addWidget(self._platform_label)
        self.platform_filter = _ManagerFilterComboBox()
        self.platform_filter.setFixedWidth(120)
        self.platform_filter.setMinimumHeight(32)
        self.platform_filter.setAccessibleName("平台筛选")
        self.platform_filter.addItem("全部平台", "")
        for key, spec in self.registry.platforms().items():
            self.platform_filter.addItem(_manager_platform_name({"platform": key, "platform_name": spec["name"]}), key)
        self.platform_filter.currentTextChanged.connect(self._update_platform_filter_description)
        self._update_platform_filter_description(self.platform_filter.currentText())
        self._platform_filter_deferred = False
        self._platform_filter_updating = False
        self._platform_filter_expected = None
        self._platform_filter_interfered = False
        self.platform_filter.installEventFilter(self)
        self._platform_filter_view = self.platform_filter.view()
        self._platform_filter_view.installEventFilter(self)
        self._platform_filter_view.viewport().installEventFilter(self)
        toolbar.addWidget(self.platform_filter)
        toolbar.addSpacing(8)
        self._shop_name_label = QLabel("搜索店铺")
        toolbar.addWidget(self._shop_name_label)
        self.search_edit = QLineEdit()
        self.search_edit.setMinimumSize(120, 32)
        self.search_edit.setPlaceholderText("店铺名或店铺 ID")
        self.search_edit.setAccessibleName("按店铺名、官方 ID 或本机编号搜索")
        self._shop_name_label.setBuddy(self.search_edit)
        self.search_edit.setToolTip("支持店铺名称、本机编号及完整的已核验官方店铺 ID。跨平台同 ID 请结合平台筛选。")
        self.search_edit.setAccessibleDescription(self.search_edit.toolTip())
        self.search_edit.setMaxLength(256)
        self.search_edit.textChanged.connect(self.refresh_sessions)
        toolbar.addWidget(self.search_edit, 1)
        toolbar.addSpacing(8)
        self._status_filter_label = QLabel("状态")
        toolbar.addWidget(self._status_filter_label)
        self.status_filter = _ManagerFilterComboBox()
        self.status_filter.setFixedWidth(128)
        self.status_filter.setMinimumHeight(32)
        for text, key in (("全部状态", ""), ("值班中", "duty"), ("已登录", "verified"),
                          ("待平台登录", "login_required"), ("未通过核验", "pending"),
                          ("接待待核对", "reception_attention")):
            self.status_filter.addItem(text, key)
        pending_help = "未通过核验包括未登录、待核验和账号不匹配；不代表已退出平台。"
        duty_help = "值班中按本店接待运行状态筛选。发送结果请查看店铺的接待状态。"
        verified_help = "已登录按店铺账号核验状态筛选。接待是否运行请查看本行状态。"
        attention_help = "接待待核对包括等待登录、正在重连、接待受阻及接待状态待核验的店铺。"
        login_help = "待平台登录仅显示已进入平台登录页或有明确登录过期证据的店铺。"
        filter_help = "\n".join((duty_help, verified_help, login_help, pending_help, attention_help))
        self.status_filter.setToolTip(filter_help)
        self.status_filter.setAccessibleName("店铺状态筛选")
        self.status_filter.setAccessibleDescription(filter_help)
        for key, help_text in (("duty", duty_help), ("verified", verified_help), ("login_required", login_help),
                               ("pending", pending_help),
                               ("reception_attention", attention_help)):
            self.status_filter.setItemData(self.status_filter.findData(key), help_text, Qt.ItemDataRole.ToolTipRole)
        toolbar.addWidget(self.status_filter)
        self.platform_filter.currentIndexChanged.connect(self._platform_filter_changed)
        self.status_filter.currentIndexChanged.connect(self.refresh_sessions)
        self.refresh_button = QPushButton("搜索")
        self.refresh_button.setObjectName("shop-search")
        self.refresh_button.setToolTip("按当前搜索条件和筛选重新读取店铺。也可在搜索框按回车。")
        self.search_edit.returnPressed.connect(self.refresh_sessions)
        self.refresh_button.setStyleSheet(_PRIMARY_ACTION_STYLE)
        self.refresh_button.setMinimumHeight(32)
        self.refresh_button.clicked.connect(self.refresh_sessions)
        toolbar.addSpacing(8)
        toolbar.addWidget(self.refresh_button)
        self.reset_button = QPushButton("重置")
        self.reset_button.setToolTip("清空搜索内容和筛选，显示全部店铺。")
        self.reset_button.setStyleSheet(_SECONDARY_ACTION_STYLE)
        self.reset_button.setMinimumHeight(32)
        self.reset_button.clicked.connect(self.reset_filters)
        toolbar.addWidget(self.reset_button)
        filter_layout.addWidget(self.filter_scroll)
        # 当前界面只提供单店删除；2.3.9 参考页面可见勾选和顶部删除，
        # 实际批量删除语义及店铺身份绑定仍待核验，不能仅按外观接入。
        # 新增店铺入口并入操作工具栏（actions_scroll）。
        self.add_button = QPushButton("新增")
        self.add_button.setObjectName("shop-add")
        self.add_button.clicked.connect(self._add_shop)
        self.add_button.setMinimumHeight(32)
        self.add_button.setStyleSheet(_PRIMARY_ACTION_STYLE)
        # 不在此直接加入工具栏：arrange() 会 takeAt 清空重排，新增入口在
        # _arrange_toolbars 的 action_rows 里随操作按钮一起编排。
        root.addWidget(self.filter_card)
        self.table = QTableWidget(0, 8)
        self._rename_selection_revision = 0
        self.table.selectionModel().currentChanged.connect(self._note_rename_selection_change)
        self.table.selectionModel().selectionChanged.connect(self._note_rename_selection_change)
        self.table.setIconSize(QSize(20, 20))
        self.table.setShowGrid(False)
        # 修复（2026-11-12 用户截图）：选中行文字重叠。行选中时 Qt 用
        # HighlightedText 重绘 item 文本并忽略透明前景，数据文本透出到
        # 内嵌控件之下；委托让有控件的单元格不再绘制 item 文本。
        self.table.setItemDelegate(_WidgetCellDelegate(self.table, self.table))
        # OneDesk 卡片式行列表：圆角容器 + 行间分隔线（核查自 OneDesk
        # ShopManageControl 的 BAML：列表区 CornerRadius=8，每行底部 1px 分隔）。
        self.table.setStyleSheet("""
            QTableWidget { border: 0; background: #FFFFFF; }
            QTableWidget::item { border-bottom: 1px solid #EBEEF2; padding: 0; }
        """)
        from utils.runtime_path import get_resource_path
        self._platform_icons = {
            name: QIcon(str(get_resource_path(f"resources/onedesk_ref/images_{name}.png")))
            for name in ("douyin", "pinduoduo")
        }
        # OneDesk 1:1（shopmanagecontrol L3324）：第 7 列「在线状态」。
        self.table.setHorizontalHeaderLabels(["平台", "店铺名称", "隶属客服", "自动回复", "自动回复策略", "AI自动回复", "在线状态", "操作"])
        # Name and operator are text columns; align their headers with the
        # corresponding row content as in the reference shop-management page.
        for column in (0, 1, 2):
            self.table.horizontalHeaderItem(column).setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeaderItem(6).setToolTip(_LOGIN_STATUS_EXPLANATION)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setAccessibleName("店铺管理列表")
        self.table.horizontalScrollBar().setAccessibleName("横向查看店铺操作列")
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(self._wide_row_height())
        self.table.setAlternatingRowColors(False)
        # OneDesk-style light blue header
        self.table.horizontalHeader().setStyleSheet("""
            QHeaderView::section {
                background-color: #EFF6FE;
                color: #66758A;
                padding: 8px 12px;
                border: none;
                border-bottom: 1px solid #E4ECFF;
                font-weight: 500;
            }
        """)
        self.table.horizontalHeader().setFixedHeight(40)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        # Stretch can shrink the name/ID/copy cell to a few pixels on small
        # windows. Preserve its usable width and let the existing table scroll.
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 200)
        # Leave room for the dot and full “账号不匹配” status; narrower panes
        # retain the table's existing horizontal scrollbar.
        for column, width in ((0, 140), (2, 100), (3, 70), (4, 120), (5, 80), (6, 120), (7, 120)):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.cellDoubleClicked.connect(lambda *_: self.open_selected())
        root.addWidget(self.table, 1)
        self.table.installEventFilter(self)
        self.table.viewport().installEventFilter(self)
        self.table.horizontalHeader().sectionResized.connect(self._fit_name_column)
        self.actions_scroll = _HorizontalToolBar()
        actions = self.actions_scroll.row
        self.open_button = QPushButton("进入接待")
        self.open_button.setToolTip("打开所选店铺的接待页。")
        self.open_button.clicked.connect(self.open_selected)
        self.reload_button = QPushButton("重新加载")
        self.reload_button.setObjectName("managerReloadShopPage")
        self.reload_button.setAccessibleName("重新加载所选店铺的接待页")
        self.reload_button.setToolTip("重新加载所选店铺出错或已超时的接待页，进入接待查看结果。")
        self.reload_button.clicked.connect(self.reload_selected)
        self.reload_button.hide()
        self.login_button = QPushButton("扫码登录")
        self.login_button.clicked.connect(self.login_selected)
        self.rename_button = QPushButton("修改备注")
        self.rename_button.clicked.connect(self.rename_selected)
        self.settings_button = QPushButton("设置")
        self.settings_button.clicked.connect(self.settings_selected)
        self.strategy_button = QPushButton("回复策略")
        self.strategy_button.clicked.connect(self.strategy_selected)
        for button in (self.open_button, self.reload_button, self.login_button, self.rename_button,
                       self.settings_button, self.strategy_button):
            button.setMinimumHeight(32)
            button.setStyleSheet(_SECONDARY_ACTION_STYLE)
            actions.addWidget(button)
        actions.addStretch(1)
        root.insertWidget(root.indexOf(self.table), self.actions_scroll)
        self.policy_uncertain_label = QLabel('')
        self.policy_uncertain_label.setTextFormat(Qt.TextFormat.PlainText)
        self.policy_uncertain_label.setWordWrap(True)
        self.policy_uncertain_label.setMinimumWidth(0)
        self.policy_uncertain_scroll = QScrollArea()
        self.policy_uncertain_scroll.setWidgetResizable(True)
        self.policy_uncertain_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.policy_uncertain_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.policy_uncertain_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.policy_uncertain_scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.policy_uncertain_scroll.setAccessibleName('店铺开关结果待核验，可滚动查看')
        self.policy_uncertain_scroll.setFixedHeight(self.policy_uncertain_label.fontMetrics().lineSpacing() * 3 + 8)
        self.policy_uncertain_scroll.setWidget(self.policy_uncertain_label)
        self.policy_uncertain_label.hide()
        self.policy_uncertain_scroll.hide()
        root.addWidget(self.policy_uncertain_scroll)
        self.status_label = QLabel("AI 偏好参与接待检查。实际运行状态请查看各店状态。")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.binding_notice_label = QLabel()
        self.binding_notice_label.setObjectName("managerShopBindingNotice")
        self.binding_notice_label.setTextFormat(Qt.TextFormat.PlainText)
        self.binding_notice_label.setWordWrap(True)
        self.binding_notice_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.binding_notice_label.hide()
        status_labels = QVBoxLayout()
        status_labels.setSpacing(4)
        status_labels.addWidget(self.status_label)
        status_labels.addWidget(self.binding_notice_label)
        status_row = QHBoxLayout()
        status_row.addLayout(status_labels, 1)
        self.reconciliation_button = QPushButton("本店对账")
        self.reconciliation_button.setObjectName("managerOpenShopReconciliation")
        self.reconciliation_button.setAccessibleName("查看所选店铺发送对账")
        self.reconciliation_button.setToolTip("按所选店铺查询待核验的发送记录。")
        self.reconciliation_button.setMinimumHeight(32)
        self.reconciliation_button.setStyleSheet(_SECONDARY_ACTION_STYLE)
        self.reconciliation_button.clicked.connect(self.reconciliation_selected)
        status_row.addWidget(self.reconciliation_button, 0, Qt.AlignmentFlag.AlignBottom)
        root.addLayout(status_row)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(5000)
        self.refresh_timer.timeout.connect(self._refresh_if_visible)
        self._platform_filter_refresh_timer = QTimer(self)
        self._platform_filter_refresh_timer.setSingleShot(True)
        self._platform_filter_refresh_timer.timeout.connect(self.refresh_sessions)
        self.refresh_sessions()
        self.refresh_timer.start()
        self.source_refresh_timer = QTimer(self)
        self.source_refresh_timer.setSingleShot(True)
        self.source_refresh_timer.setInterval(100)
        self.source_refresh_timer.timeout.connect(self._refresh_if_visible)
        self._manager_avatar_sessions = getattr(self, "_manager_avatar_sessions", ())
        self._avatar_update_timer = QTimer(self)
        self._avatar_update_timer.setSingleShot(True)
        self._avatar_update_timer.setInterval(100)
        self._avatar_update_timer.timeout.connect(self._refresh_visible_manager_avatars)
        # A screen-change event may precede timer creation during setup.
        if getattr(self, '_avatar_update_pending', False):
            self._avatar_update_pending = False
            self._schedule_avatar_scroll()
        self.table.verticalScrollBar().valueChanged.connect(self._schedule_avatar_scroll)
        avatar_invalidated = getattr(self.native_reception, 'manager_avatar_invalidated', None)
        if avatar_invalidated is not None and callable(getattr(avatar_invalidated, 'connect', None)):
            avatar_invalidated.connect(self._clear_stale_manager_avatar, Qt.ConnectionType.QueuedConnection)
        avatar_ready = getattr(self.native_reception, 'manager_avatar_ready', None)
        if avatar_ready is not None and callable(getattr(avatar_ready, 'connect', None)):
            avatar_ready.connect(self._schedule_avatar_scroll)
        source = getattr(self.native_reception, "store_source", None)
        signal = getattr(source, "capability_changed", None)
        if callable(getattr(signal, "connect", None)):
            signal.connect(self._source_changed)
        self._toolbar_layout_state = None
        self._toolbar_layout_timer = QTimer(self)
        self._toolbar_layout_timer.setSingleShot(True)
        self._toolbar_layout_timer.timeout.connect(self._arrange_toolbars)
        self.actions_scroll.widget().installEventFilter(self)
        self._arrange_toolbars()

    def _action_row_break(self, buttons):
        """Fit two rows when they can keep an entire shop row in view."""
        margins = self.layout().contentsMargins()
        available_width = self.contentsRect().width() - margins.left() - margins.right()
        gap = self.actions_scroll.row.spacing()
        widths = [max(button.minimumWidth(), button.minimumSizeHint().width()) for button in buttons]

        def row_width(group):
            return sum(group) + gap * (len(group) - 1)

        single_row = len(buttons)
        if row_width(widths) <= available_width:
            return single_row

        def widest_row(index):
            return max(row_width(widths[:index]), row_width(widths[index:]))

        split = min(range(1, single_row), key=widest_row)
        if widest_row(split) > available_width:
            return single_row
        heights = [max(button.minimumHeight(), button.sizeHint().height()) for button in buttons]
        two_rows_height = (max(heights[:split]) + max(heights[split:])
                           + self.actions_scroll.widget().layout().spacing())
        combined_height = self.table.viewport().height() + self.actions_scroll.height()
        shop_row_height = self.table.rowHeight(0) if self.table.rowCount() else self._wide_row_height()
        return split if combined_height - two_rows_height >= shop_row_height else single_row

    def _arrange_toolbars(self):
        if not hasattr(self, '_toolbar_layout_state') or self._disposed:
            return
        compact_filter = self.width() < 850
        horizontal_margin = 12 if compact_filter else 16
        vertical_margin = 10 if self.height() < 450 else 16
        self.filter_card.layout().setContentsMargins(horizontal_margin, vertical_margin,
                                                      horizontal_margin, vertical_margin)
        show_reload = not self.reload_button.isHidden()
        buttons = [self.add_button, self.open_button]
        if show_reload:
            buttons.append(self.reload_button)
        buttons.extend((self.login_button, self.rename_button, self.settings_button, self.strategy_button))
        split = self._action_row_break(buttons)
        state = (compact_filter, split, show_reload)
        previous = self._toolbar_layout_state
        if state == previous:
            return
        self._toolbar_layout_state = state
        if compact_filter:
            filter_rows = (
                [(self._platform_label, 0), (self.platform_filter, 0),
                 (self._status_filter_label, 0), (self.status_filter, 0)],
                [(self._shop_name_label, 0), (self.search_edit, 1),
                 (self.refresh_button, 0), (self.reset_button, 0)],
            )
            tab_order = (self.platform_filter, self.status_filter, self.search_edit,
                         self.refresh_button, self.reset_button)
        else:
            filter_rows = ([(self._platform_label, 0), (self.platform_filter, 0),
                            (self._shop_name_label, 0), (self.search_edit, 1),
                            (self._status_filter_label, 0), (self.status_filter, 0),
                            (self.refresh_button, 0), (self.reset_button, 0)], [])
            tab_order = (self.platform_filter, self.search_edit, self.status_filter,
                         self.refresh_button, self.reset_button)
        if previous is None or previous[0] != compact_filter:
            self.filter_scroll.arrange(filter_rows)
            for first, second in zip(tab_order, tab_order[1:]):
                QWidget.setTabOrder(first, second)
        if previous is None or previous[1:] != state[1:]:
            actions = [(button, 0) for button in buttons]
            self.actions_scroll.arrange((actions[:split], actions[split:]))
        # Match keyboard traversal to the visual order above the table.
        action_tab_order = (self.reset_button, *buttons, self.table)
        for first, second in zip(action_tab_order, action_tab_order[1:]):
            QWidget.setTabOrder(first, second)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_toolbars()

    def _refresh_if_visible(self):
        if not self._disposed and self.isVisible():
            self.refresh_sessions()

    def _source_changed(self, _sid):
        if not self._disposed and self.isVisible() and not self.source_refresh_timer.isActive():
            self.source_refresh_timer.start()

    def eventFilter(self, watched, event):
        timer = getattr(self, '_toolbar_layout_timer', None)
        if timer is not None and not self._disposed and (
                (event.type() == QEvent.Type.LayoutRequest and watched is self.actions_scroll.widget())
                or (event.type() == QEvent.Type.Resize and watched is self.table.viewport())):
            timer.start()
        if (event.type() == QEvent.Type.FocusIn and self._compact_mode
                and isinstance(watched, QWidget)
                and getattr(watched, "_compact_focus_sid", None)
                and event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)):
            viewport = self.table.viewport()
            top = watched.mapTo(viewport, QPoint()).y()
            bottom = top + watched.height()
            bar = self.table.verticalScrollBar()
            if top < 0:
                bar.setValue(bar.value() + top)
            elif bottom > viewport.height():
                bar.setValue(bar.value() + bottom - viewport.height())
        if (event.type() == QEvent.Type.FocusIn and isinstance(watched, QPushButton)
                and getattr(watched, '_wide_action_sid', None)):
            table = self.table
            sid = watched._wide_action_sid
            row = table.rowAt(watched.mapTo(table.viewport(), QPoint(0, 0)).y())
            epoch = self._status_refresh_epoch
            action_generation = self._shop_action_generation
            position = (table.horizontalScrollBar().value(), table.verticalScrollBar().value())
            owner_ref, button_ref = ref(self), ref(watched)
            def reveal_wide_action():
                owner, button = owner_ref(), button_ref()
                if owner is None or button is None or sip.isdeleted(owner) or sip.isdeleted(button):
                    return
                try:
                    table = owner.table
                    if (owner._disposed or owner._compact_mode or not button.hasFocus()
                            or owner._status_refresh_epoch != epoch
                            or owner._shop_action_generation != action_generation
                            or (table.horizontalScrollBar().value(), table.verticalScrollBar().value()) != position
                            or not owner._row_is_current(row, sid)):
                        return
                    cell = table.cellWidget(row, 7)
                    if cell is None or not cell.isAncestorOf(button):
                        return
                    rect = button.rect().translated(button.mapTo(table.viewport(), QPoint()))
                    visible = table.viewport().rect()
                    bar = table.horizontalScrollBar()
                    if rect.left() < visible.left():
                        bar.setValue(bar.value() + rect.left() - visible.left())
                    elif rect.right() > visible.right():
                        bar.setValue(bar.value() + rect.right() - visible.right())
                except RuntimeError:
                    return
            QTimer.singleShot(0, reveal_wide_action)
        view = getattr(self, '_platform_filter_view', None)
        if (view is not None and not sip.isdeleted(view)
                and watched is view.viewport() and event.type() == QEvent.Type.ToolTip):
            index = view.indexAt(event.pos())
            name = index.data(Qt.ItemDataRole.DisplayRole) if index.isValid() else None
            if isinstance(name, str) and name:
                QToolTip.showText(event.globalPos(), _platform_tooltip(name), watched)
            else:
                QToolTip.hideText()
            return True
        if (getattr(self, '_platform_filter_deferred', False) and not self._disposed
                and ((watched is getattr(self, 'platform_filter', None) and event.type() == QEvent.Type.FocusOut)
                     or (watched is getattr(self, '_platform_filter_view', None) and event.type() == QEvent.Type.Hide))):
            timer = getattr(self, '_platform_filter_refresh_timer', None)
            if timer is not None:
                timer.start(0)
        if not hasattr(self, 'table'):
            return super().eventFilter(watched, event)
        if watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_name_column()
        return super().eventFilter(watched, event)

    def _wide_row_height(self):
        # A shop name and one detail line match the denser reference table.
        # Grow for larger inherited fonts while retaining room for the avatar.
        return max(60, self.fontMetrics().height() + 30)

    def _compact_row_height(self):
        # Name, policy labels and action buttons inherit the application font.
        # Reserve space for all three lines and a possible horizontal scrollbar.
        return max(160, 104 + 3 * self.fontMetrics().height())

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == QEvent.Type.FontChange and hasattr(self, 'table')
                and not self._disposed):
            table = self.table
            scroll = table.verticalScrollBar()
            anchor = table.rowAt(0)
            offset = -table.rowViewportPosition(anchor) if anchor >= 0 else 0
            generation = getattr(self, '_font_layout_generation', 0) + 1
            self._font_layout_generation = generation
            compact_mode = self._compact_mode
            scope = (self._status_refresh_epoch, self._shop_action_generation,
                     self._selected_sid(), getattr(self.native_reception, 'current_session_id', None))
            moved = []
            def note_scroll(_value):
                moved.append(True)
            scroll.valueChanged.connect(note_scroll)
            try:
                table.verticalHeader().setDefaultSectionSize(
                    self._compact_row_height() if self._compact_mode else self._wide_row_height())
                if self._disposed or sip.isdeleted(table) or sip.isdeleted(scroll):
                    return
                table.doItemsLayout()
            except RuntimeError:
                if self._disposed or sip.isdeleted(table) or sip.isdeleted(scroll):
                    return
                raise
            finally:
                if not sip.isdeleted(scroll):
                    try:
                        scroll.valueChanged.disconnect(note_scroll)
                    except (RuntimeError, TypeError):
                        pass
            if (self._disposed or sip.isdeleted(table) or sip.isdeleted(scroll)
                    or self._compact_mode != compact_mode or moved
                    or self._font_layout_generation != generation
                    or scope != (self._status_refresh_epoch, self._shop_action_generation,
                                 self._selected_sid(), getattr(self.native_reception, 'current_session_id', None))):
                return
            if 0 <= anchor < table.rowCount():
                offset = min(offset, max(0, table.rowHeight(anchor) - 1))
                scroll.setValue(scroll.value() + table.rowViewportPosition(anchor) + offset)

    def _retry_fit_name_column(self):
        if not self._disposed and not sip.isdeleted(self):
            self._fit_name_column(_allow_retry=False)

    def _queue_fit_name_column(self):
        timer = getattr(self, '_fit_name_retry_timer', None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._retry_fit_name_column)
            self._fit_name_retry_timer = timer
        if not timer.isActive():
            timer.start(0)

    def _fit_name_column(self, column=-1, *_, _allow_retry=True):
        if column == 1 or self._disposed or self._updating_table_layout:
            return
        self._updating_table_layout = True
        scroll, note_scroll = None, None
        try:
            table = self.table
            compact = self.width() < 850
            changing = compact != self._compact_mode
            anchor = table.rowAt(0) if changing else -1
            offset = -table.rowViewportPosition(anchor) if anchor >= 0 else 0
            scope = (self._status_refresh_epoch, self._shop_action_generation,
                     self._selected_sid(), getattr(self.native_reception, 'current_session_id', None),
                     getattr(self, '_font_layout_generation', 0))
            moved = []
            scroll = table.verticalScrollBar()
            def note_scroll(_value):
                moved.append(True)
            scroll.valueChanged.connect(note_scroll)
            self._compact_mode = compact
            table.setTabKeyNavigation(not compact)
            if changing or not table.accessibleDescription():
                table.setAccessibleDescription("设置和接待操作位于每个店铺行内。" if compact
                                               else "可横向滚动查看最右侧的操作列。")
            current = table.currentIndex()
            if compact and current.isValid() and current.column() in (2, 3, 4, 5, 6, 7):
                table.selectionModel().setCurrentIndex(table.model().index(current.row(), 1),
                                                       QItemSelectionModel.SelectionFlag.NoUpdate)
            for index in (2, 3, 4, 5, 6, 7):
                table.setColumnHidden(index, compact)
            table.setColumnWidth(0, 110 if compact else 140)
            table.verticalHeader().setDefaultSectionSize(self._compact_row_height() if compact else self._wide_row_height())
            table.horizontalHeaderItem(1).setText('店铺信息与操作' if compact else '店铺名称')
            for row in range(table.rowCount()):
                box = table.cellWidget(row, 1)
                panel = getattr(box, '_compact_panel', None)
                if panel is not None:
                    panel.setVisible(compact)
                status = box.findChild(_ElidingLabel, 'wide-shop-reception-status') if box is not None else None
                if status is not None:
                    status.setVisible(not compact)
            if compact:
                # The original operation widgets remain bound in their hidden
                # column; the compact row provides the visible actions.
                width = max(200, table.viewport().width() - table.columnWidth(0))
            else:
                other_width = sum(table.columnWidth(index) for index in range(table.columnCount())
                                  if index != 1 and not table.isColumnHidden(index))
                width = max(200, table.viewport().width() - other_width)
            if table.columnWidth(1) != width:
                table.setColumnWidth(1, width)
            table.doItemsLayout()
            if not self._disposed and not sip.isdeleted(table):
                changed = (self.width() < 850) != compact
                if changed and _allow_retry and not getattr(self, '_fit_name_retry_used', False):
                    # One queued correction per unstable burst; only a stable
                    # pass rearms it. Never turn resize feedback into a timer loop.
                    self._fit_name_retry_used = True
                    self._queue_fit_name_column()
                elif not changed:
                    self._fit_name_retry_used = False
            if (self._disposed or sip.isdeleted(table) or sip.isdeleted(scroll)
                    or moved or self._compact_mode != compact or (self.width() < 850) != compact
                    or scope != (self._status_refresh_epoch, self._shop_action_generation,
                                 self._selected_sid(), getattr(self.native_reception, 'current_session_id', None),
                                 getattr(self, '_font_layout_generation', 0))):
                return
            if 0 <= anchor < table.rowCount():
                offset = min(offset, max(0, table.rowHeight(anchor) - 1))
                scroll.setValue(scroll.value() + table.rowViewportPosition(anchor) + offset)
        except RuntimeError:
            if not (self._disposed or sip.isdeleted(table) or (scroll is not None and sip.isdeleted(scroll))):
                raise
        finally:
            if scroll is not None and note_scroll is not None and not sip.isdeleted(scroll):
                try:
                    scroll.valueChanged.disconnect(note_scroll)
                except (RuntimeError, TypeError):
                    pass
            self._updating_table_layout = False

    @property
    def registry(self):
        # Native add-platform can replace its registry; never retain a second
        # stale registry or create another profile/lock owner here.
        return self.native_reception.registry

    def _host_available(self):
        return (not self._disposed and not getattr(self.native_reception, "_disposed", False)
                and not getattr(self.native_reception, "_host_lock_failed", False))

    def _available(self):
        return self._host_available() and self._scope_validation_depth == 0

    def _selected_sid(self):
        item = self.table.item(self.table.currentRow(), 0)
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else ""

    def _remember_selection(self, sid):
        self._selected_session_id = sid
        self._selected_session_binding = self._status_bindings.get(sid)
        if sid and self._selection_binding_notice is not None:
            self._selection_binding_notice = None
            self.binding_notice_label.hide()

    def _update_selection_binding_notice(self, registry, sessions, visible_bindings):
        notice = self._selection_binding_notice
        if notice is None:
            return
        original_registry, sid = notice
        session = (next((item for item in sessions if item["session_id"] == sid), None)
                   if original_registry is registry else None)
        if session is None:
            self._selection_binding_notice = None
            self.binding_notice_label.hide()
            return
        name = " ".join(str(session.get("display_name") or "未命名店铺").split())
        label = f"{_manager_platform_name(session)} · {name}"
        local_id = self._local_ids.get(sid)
        if local_id is not None:
            label += f"（本机编号 {local_id}）"
        instruction = ("请核对后重新选择。" if sid in visible_bindings
                       else "不在当前筛选结果，请调整筛选后重新选择。")
        self.binding_notice_label.setText(f"{label}的绑定已变化，{instruction}")
        self.binding_notice_label.show()

    def _row_action_selected_sid(self):
        # QTableWidget can retain its current row after clearSelection().
        # A row action requires both a current row and an actual selection.
        try:
            row = self.table.currentRow()
            selection = self.table.selectionModel()
            if row < 0 or selection is None or not any(index.row() == row for index in selection.selectedRows(0)):
                return ""
            return self._selected_sid()
        except (AttributeError, RuntimeError):
            return ""

    def reset_filters(self):
        with QSignalBlocker(self.platform_filter), QSignalBlocker(self.status_filter), QSignalBlocker(self.search_edit):
            self.platform_filter.setCurrentIndex(0)
            self.status_filter.setCurrentIndex(0)
            self.search_edit.clear()
        self._update_platform_filter_description(self.platform_filter.currentText())
        self.refresh_sessions()

    def show_reception_attention(self, *, login_only=False):
        with QSignalBlocker(self.platform_filter), QSignalBlocker(self.status_filter), QSignalBlocker(self.search_edit):
            self.platform_filter.setCurrentIndex(0)
            filter_key = "login_required" if login_only else "reception_attention"
            self.status_filter.setCurrentIndex(self.status_filter.findData(filter_key))
            self.search_edit.clear()
        self._update_platform_filter_description(self.platform_filter.currentText())
        self.refresh_sessions()

    def select_current_shop(self, session_id=None):
        """Select only the requested shop; never retain an unrelated old row."""
        self._shop_action_generation += 1
        for scope in self._row_action_scopes:
            scope["valid"] = False
        self._superseded_operation_notice = ""
        target = (getattr(self.native_reception, "current_session_id", "")
                  if session_id is None else session_id)
        target = target if isinstance(target, str) else ""
        notice = self._login_navigation_notice
        if notice is not None and notice[0] != target:
            self._login_navigation_notice = None
        notice = self._policy_operation_notice
        if notice is not None and notice[0] != target:
            self._policy_operation_notice = None
        if getattr(self, "_selecting_shop_navigation", False):
            # Coalesce nested requests; the latest distinct target wins.
            if (target != self._active_shop_navigation_target
                    or self._pending_shop_navigation is not None):
                self._pending_shop_navigation = (target,)
            return False
        self._pending_shop_navigation = (target,)
        self._selecting_shop_navigation = True
        try:
            self._update_controls()
            # Bound pathological mutually reentrant navigation. A failure
            # leaves no shop selected instead of freezing or choosing one.
            for _ in range(4):
                target = self._pending_shop_navigation[0]
                self._pending_shop_navigation = None
                self._active_shop_navigation_target = target
                # Refresh normally preserves the current row. Clear it before
                # refresh so a missing target cannot leave another actionable.
                self._remember_selection("")
                with QSignalBlocker(self.table):
                    self.table.clearSelection()
                    self.table.setCurrentCell(-1, -1)
                self.reset_filters()
                if self._pending_shop_navigation is not None:
                    continue
                if self._read_failed:
                    return False
                found = False
                for row in range(self.table.rowCount()):
                    item = self.table.item(row, 0)
                    if target and item is not None and item.data(Qt.ItemDataRole.UserRole) == target:
                        self.table.selectRow(row)
                        self._remember_selection(target)
                        self.table.scrollToItem(item)
                        found = True
                        break
                if self._pending_shop_navigation is not None:
                    continue
                if found:
                    return True
                self._remember_selection("")
                self.status_label.setText("目标店铺已移除或暂不可用，请从列表重新选择。" if target
                                          else "尚未选择当前店铺，请从列表选择。")
                return False
            self._pending_shop_navigation = None
            self._remember_selection("")
            with QSignalBlocker(self.table):
                self.table.clearSelection()
                self.table.setCurrentCell(-1, -1)
            self.status_label.setText("店铺选择变化过快，请重新选择。")
            return False
        finally:
            self._pending_shop_navigation = None
            self._active_shop_navigation_target = None
            self._selecting_shop_navigation = False
            self._update_controls()

    def _matches_status(self, session):
        key = self.status_filter.currentData()
        if not key:
            return True
        flags = getattr(self.native_reception, "_session_flags", None)
        if callable(flags):
            result = flags(session)
            if result.get("_status_read_failed") is True:
                raise _StatusFilterUnavailable()
            if key == "login_required" and getattr(self.native_reception, "account_states", {}).get(
                    session["session_id"]) == "mismatch":
                return False
            return result.get(key) is True
        # Without live account evidence a saved profile is never logged in.
        return key == "pending"

    def _note_rename_selection_change(self, *_):
        self._rename_selection_revision += 1

    def _selection_changed(self):
        # A selection round trip (A -> B -> A) must still retire in-flight
        # actions that started for the first A selection.
        self._shop_action_generation += 1
        self._superseded_operation_notice = ""
        selection = self.table.selectionModel()
        selected_rows = selection.selectedRows(0)
        # Accessible row selection can leave the current cell on another row.
        if len(selected_rows) == 1 and selected_rows[0].row() != self.table.currentRow():
            selection.setCurrentIndex(selected_rows[0], QItemSelectionModel.SelectionFlag.NoUpdate)
        sid = self._selected_sid()
        # This is the manager's original signal slot, connected before row
        # actions and external slots. Observe nested selections here rather
        # than in a late listener that can miss A -> B -> A reentrancy.
        row_action_sid = self._row_action_selected_sid() if self._row_action_scopes else ""
        for scope in self._row_action_scopes:
            if row_action_sid == scope["sid"]:
                scope["target_seen"] = True
            elif row_action_sid or scope["target_seen"]:
                scope["valid"] = False
        notice = self._login_navigation_notice
        if notice is not None and sid != notice[0]:
            self._login_navigation_notice = None
        notice = self._policy_operation_notice
        if notice is not None and sid and sid != notice[0]:
            self._policy_operation_notice = None
        self._remember_selection(sid if self._row_action_selected_sid() else "")
        self._update_controls()

    def _set_login_navigation_notice(self, sid, text):
        if self._selected_sid() != sid:
            self._login_navigation_notice = None
            return
        self._login_navigation_notice = (sid, text)
        if not self._read_failed and not self._directory_error:
            self.status_label.setText(text)

    def _update_controls(self):
        base_available = self._available() and not self._read_failed
        available = base_available and not getattr(self, "_selecting_shop_navigation", False)
        self.add_button.setEnabled(available)
        selected_sid = self._row_action_selected_sid() if available else ""
        selected = bool(selected_sid)
        for button in (self.open_button, self.login_button, self.rename_button, self.settings_button, self.strategy_button):
            button.setEnabled(selected)
        browser = getattr(self.native_reception, "browsers", {}).get(selected_sid) if selected else None
        open_login = (getattr(browser, "current_route_kind", "") == "login"
                      and getattr(self.native_reception, "page_states", {}).get(selected_sid, ("", ""))[0] == "ready")
        self.open_button.setText("打开登录" if open_login else "进入接待")
        if selected:
            open_hint = "继续使用当前平台登录页。" if open_login else "打开所选店铺的接待页。"
            login_hint = ("重新请求平台登录。当前二维码可用时，可直接点「打开登录」。"
                          if open_login else "为所选店铺请求平台扫码登录。"
                          "完成扫码后，请核对店铺身份和接待状态。")
        elif self._read_failed:
            open_hint = login_hint = "店铺列表读取失败，请点「搜索」重新读取。"
        else:
            open_hint = login_hint = ("请先选择要操作的店铺。" if available
                                      else "当前无法操作店铺，请检查列表状态。")
        for button, hint in ((self.open_button, open_hint), (self.login_button, login_hint)):
            button.setToolTip(hint)
            button.setAccessibleDescription(hint)
        can_reconcile = selected_sid in self._reconciliation_shop_ids
        self.reconciliation_button.setEnabled(can_reconcile)
        if can_reconcile:
            reconciliation_hint = "按所选店铺查询待核验的发送记录。"
        elif selected:
            reconciliation_hint = "本店对账需要已核验的抖音或拼多多店铺及平台编号。"
        else:
            reconciliation_hint = open_hint
        self.reconciliation_button.setToolTip(reconciliation_hint)
        self.reconciliation_button.setAccessibleDescription(reconciliation_hint)
        can_reload = self._reloadable_browser(selected_sid) is not None
        self.reload_button.setEnabled(can_reload)
        reload_visible = not self.reload_button.isHidden()
        if reload_visible != can_reload:
            self.reload_button.setVisible(can_reload)
            self._arrange_toolbars()
        # Row controls must follow the same read-failure guard as the toolbar.
        # Disable their containing widgets so individually disabled switches
        # and actions retain their original permissions when the guard clears.
        for row in range(self.table.rowCount()):
            for column in (1, 3, 4, 5, 7):
                widget = self.table.cellWidget(row, column)
                if widget is not None:
                    widget.setEnabled(available)
            box = self.table.cellWidget(row, 1)
            if box is None:
                continue
            item = self.table.item(row, 3)
            identity_item = self.table.item(row, 0)
            sid = identity_item.data(Qt.ItemDataRole.UserRole) if identity_item is not None else None
            proof = self._status_proofs.get(sid) or {}
            verified = getattr(box, '_wide_status_verified', False)
            current_text = item.text() if not self._read_failed and item is not None else ''
            if current_text and not verified and proof.get('phase') == 'RUNNING':
                preserve = getattr(self.native_reception, '_preserve_delivery_status', None)
                if proof.get('in_flight') is not True and not (callable(preserve) and preserve(proof)):
                    # A receive warning can replace the running message.
                    # Keep the warning while withholding unverified readiness.
                    running_text = self.native_reception._fleet_store_text(proof)
                    if running_text and running_text in current_text:
                        current_text = ''
            visible_status = current_text or '状态待核验'
            if item is not None:
                with QSignalBlocker(self.table):
                    item.setToolTip(_platform_tooltip(visible_status))
                    item.setData(Qt.ItemDataRole.AccessibleTextRole, visible_status)
            switch_box = self.table.cellWidget(row, 3)
            switch = switch_box.findChild(_ScopedWidePolicySwitch) if switch_box is not None else None
            if switch is not None:
                switch_tip = self._pilot_policy_tip(switch.isChecked()) or visible_status
                switch.setToolTip(switch_tip)
                switch.setAccessibleDescription(switch_tip)
            for name, may_display in (
                    ('wide-shop-reception-status', verified),
                    ('compact-shop-status', True)):
                status = box.findChild(_ElidingLabel, name)
                if status is None:
                    continue
                text = current_text if may_display else ''
                full_text = '接待：' + (text or '状态待核验')
                if status._full_text != full_text:
                    status.set_full_text(full_text)
                status.setAccessibleDescription(full_text)
                compact_account = box.findChild(_ElidingLabel, 'compact-shop-account') if name == 'compact-shop-status' else None
                account_tip = (' · ' + compact_account._full_text
                               if compact_account is not None and not self._read_failed else '')
                status.setToolTip(_platform_tooltip(full_text + account_tip + '\n最近一次读取，状态可能随平台页面变化。'))

    @staticmethod
    def _delete_target_identity(session):
        # These fields identify the record and the account shown to the user.
        # Opening a page or changing a reply preference does not change this
        # confirmation; binding a new account or renaming the shop does.
        return tuple(session.get(key) for key in (
            "session_id", "platform", "display_name", "created_at", "profile_dir",
            "cache_dir", "identity_verified", "shop_id", "user_id", "verified_at",
            "legacy_account",
        ))

    def _delete_sessions(self, session_ids, guard=None):
        delete = getattr(self.native_reception, "delete_session", None)
        if (not self._available() or self._read_failed or not callable(delete)
                or getattr(self, "_selecting_shop_navigation", False)):
            return
        try:
            requested_ids = sorted(set(session_ids))
            registry = self.registry
            epoch = self._status_refresh_epoch
            targets = [registry.get(sid) for sid in requested_ids]
        except Exception:
            self.status_label.setText("无法核对待删除店铺，请刷新后重试。")
            return
        if not targets:
            return
        if (not self._available() or self._read_failed or self.registry is not registry
                or self._status_refresh_epoch != epoch
                or any(not isinstance(session, dict) or session.get('session_id') != sid
                       for sid, session in zip(requested_ids, targets))):
            self.status_label.setText("待删除店铺已变化或无法核对，请刷新后重新选择。")
            return
        names = "\n".join(f"• {s.get('platform_name') or s['platform']} · {s['display_name']}\n  记录 {s['session_id']}" for s in targets)
        answer = _confirm_delete(self, "删除店铺", f"确定删除以下 {len(targets)} 个店铺？\n\n{names}\n\n将停止这些店铺的接待并清理本机登录绑定。知识库和 AI 配置保留。发送结果或接待停止状态未确认时，删除可能暂时无法完成；请先核对平台状态。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if (answer != QMessageBox.StandardButton.Yes or not self._available() or self._read_failed
                or (guard is not None and not guard())):
            return
        requested = []
        skipped = 0
        uncertain = 0
        try:
            for session in targets:
                sid = session["session_id"]
                # A login can bind an unverified session while the confirmation
                # is open. Only submit the record whose identity was shown.
                if guard is not None and not guard():
                    skipped += 1
                    continue
                current = self.registry.get(sid)
                if (not self._available() or self._read_failed or current is None
                        or self._delete_target_identity(current) != self._delete_target_identity(session)):
                    skipped += 1
                    continue
                result = delete(sid)
                if (type(result) is not dict
                        or type(result.get('status')) is not str
                        or result.get('status') not in {'BLOCKED', 'DELETED', 'DELETED_LOCAL_CLEANUP_PENDING',
                                                        'NOT_FOUND', 'RECOVERY_REQUIRED'}
                        or type(result.get('deleted')) is not bool
                        or type(result.get('retryable')) is not bool):
                    uncertain += 1
                else:
                    requested.append(sid)
        except Exception:
            self.status_label.setText("店铺删除请求结果待核验，可能已有店铺处理；请检查店铺列表和接待状态后再操作。")
            self._row_snapshot = None
            return
        self._row_snapshot = None
        self.refresh_sessions()
        notice = (f"已提交 {len(requested)} 个店铺的删除请求；仍在列表中的店铺尚未完成停止或发送结果核验。"
                  if requested else "")
        if uncertain:
            notice += f" {uncertain} 个店铺的删除请求结果待核验，请先检查店铺列表和接待状态。"
        if skipped:
            notice += f" {skipped} 个店铺身份或状态已变化，请重新核对后操作。"
        self.status_label.setText(notice.strip())

    def _local_reception_text(self, session, status):
        """Describe confirmed local startup and pause states before platform verification."""
        phase, reason = status.get('phase'), status.get('reason')
        preserve = getattr(self.native_reception, '_preserve_delivery_status', None)
        if (session.get('platform') == 'douyin' and phase == 'RUNNING' and status.get('ready') is True
                and getattr(self.native_reception, 'account_states', {}).get(session['session_id']) == 'unverified'
                and status.get('in_flight') is not True and not (callable(preserve) and preserve(status))):
            return '当前账号待核验 · 接待状态待核对'
        # A current blocker belongs to this registered session even when
        # its browser identity cannot be verified. It is not readiness proof.
        if (status.get('enabled') is False and status.get('ready') is False
                and self.status_filter.currentData() == "reception_attention"
                and (phase in ('BLOCKED', 'PAUSED', 'STOP_UNVERIFIED', 'SEND_UNVERIFIED')
                     or (phase == 'OFF' and (status.get('preflight_phase') == 'FAILED'
                                            or status.get('recovery_phase') == 'BLOCKED')))):
            if (phase == 'BLOCKED' and reason == 'LOGIN_REQUIRED'
                    and status.get('in_flight') is not True
                    and not (callable(preserve) and preserve(status))):
                return '本店等待平台登录核验'
            return self.native_reception._fleet_store_text(status)
        if (type(status.get('enabled')) is not bool or status.get('ready') is not False
                or status.get('recovery_phase') == 'BLOCKED'
                or (callable(preserve) and preserve(status))
                or any(key in status and status[key] is not False for key in
                       ('in_flight', 'dispatch_pending', 'stop_unverified', 'unverified_dispatch', 'reconnecting'))):
            return ''
        if phase in ('PREPARING', 'STARTING'):
            host = self.native_reception
            sid = session['session_id']
            page_state = getattr(host, 'page_states', {}).get(sid, ('', ''))[0]
            account_state = getattr(host, 'account_states', {}).get(sid)
            return reception_preparing_detail(page_state, account_state, reason) or '正在核对账号、建立本店消息监听'
        if status['enabled'] is True:
            return ''
        if phase == 'BLOCKED' and reason == 'LOGIN_REQUIRED':
            host = self.native_reception
            sid = session['session_id']
            browser = getattr(host, 'browsers', {}).get(sid)
            if (getattr(browser, 'current_route_kind', '') == 'login'
                    and getattr(host, 'page_states', {}).get(sid, ('', ''))[0] == 'ready'
                    and getattr(host, 'account_states', {}).get(sid) != 'mismatch'):
                return '本店等待平台登录核验'
        if status.get('preflight_phase') or status.get('preflight_ready') is True:
            return ''
        if phase == 'PAUSED' and reason == 'EXPLICIT_PAUSE':
            return '本店接待已暂停'
        if (phase == 'OFF' and reason == 'NOT_ENABLED' and status.get('desired') is not True
                and session.get('auto_reply_enabled') is True):
            return '本店接待尚未启动 · 已保存开启偏好'
        return ''

    def _row_reception_text(self, sid, status, *, local_text=''):
        """Use the existing reception and receive-warning formatting for a snapshot."""
        host = self.native_reception
        preference = local_text or host._fleet_store_text(status)
        outcomes = getattr(host, "auto_outcomes", {})
        outcome = outcomes.get(sid) if isinstance(outcomes, dict) else None
        outcome_epochs = getattr(host, "_auto_outcome_identity_epochs", {})
        identity_epochs = getattr(host, "_identity_epochs", {})
        last_unverified = (isinstance(outcome, tuple) and bool(outcome) and outcome[0] == "SENT_UNVERIFIED"
                           and sid in outcome_epochs and outcome_epochs[sid] == identity_epochs.get(sid, 0))
        if last_unverified:
            preference += " · 最近一次发送结果待核验"
        display = getattr(host, "_receive_display_text", None)
        if not callable(display):
            return preference
        preserve = last_unverified or host._preserve_delivery_status(status)
        phase, reason = status.get("phase"), status.get("reason")
        inflight = status.get("in_flight") is True
        recovery = (phase in {"OFF", "BLOCKED", "PAUSED"} and status.get("recovery_phase") == "BLOCKED"
                    and isinstance(status.get("recovery_reason"), str) and bool(status.get("recovery_reason")))
        failed_preflight = (status.get("preflight_phase") == "FAILED"
                            and isinstance(status.get("preflight_reason"), str)
                            and bool(status.get("preflight_reason")))
        stale_ready = status.get("preflight_ready") is True
        if recovery and not preserve and not inflight and phase == "PAUSED" and reason == "EXPLICIT_PAUSE":
            display_status = dict(status)
            display_status["preflight_ready"] = False
            display_status["preflight_phase"] = ""
            preference = host._fleet_store_text(display_status)
        if (not preserve and not inflight and not recovery and phase == "PAUSED"
                and reason == "EXPLICIT_PAUSE" and (stale_ready or not failed_preflight)):
            warning = display(sid, "", preserve=False)
            return warning + "；本店接待已暂停" if isinstance(warning, str) and warning else preference
        blocker = phase in {"BLOCKED", "PAUSED"} and isinstance(reason, str) and bool(reason)
        reconnecting = status.get("reconnecting") is True or phase == "RECONNECTING"
        if recovery and status.get("recovery_reason") == "STARTUP_WAIT_RETRY" and not preserve and not inflight:
            page_state = getattr(host, "page_states", {}).get(sid, ("",))[0]
            browser = getattr(host, "browsers", {}).get(sid)
            if page_state == "error":
                preference += " · 接待页加载失败"
            elif page_state == "ready" and getattr(browser, "current_route_kind", None) == "chat_url":
                account_state = getattr(host, "account_states", {}).get(sid)
                detail = (reception_preparing_detail(page_state, account_state)
                          if account_state in {"unverified", "mismatch"} else "接待页已加载，接待仍未启动")
                preference += " · " + detail
        if reconnecting and not preserve and not inflight:
            page_state = getattr(host, "page_states", {}).get(sid, ("",))[0]
            account_state = getattr(host, "account_states", {}).get(sid)
            detail = reception_preparing_detail(page_state, account_state, reason)
            if detail:
                preference += " · " + detail
        return display(sid, preference, preserve=preserve or inflight or blocker or recovery or reconnecting)

    def _controller_reception_text(self, session):
        """Describe independent controller evidence without implying source readiness."""
        unknown = "接待状态待核验"
        try:
            host, registry = self.native_reception, self.registry
            sid = session.get("session_id")
            controller = getattr(host, "auto_controller", None)
            enabled = getattr(controller, "is_enabled", None)
            unverified = getattr(controller, "has_unverified_dispatch", None)
            if (type(sid) is not str or not sid or controller is None
                    or not callable(enabled) or not callable(unverified)
                    or getattr(host, "fleet", None) is not None):
                return unknown
            epoch = self._status_refresh_epoch
            identity_epochs = getattr(host, "_identity_epochs", None)
            identity_epoch = (identity_epochs or {}).get(sid, 0)
            binding = self._delete_target_identity(session)

            def unchanged():
                return (self.registry is registry and getattr(host, "auto_controller", None) is controller
                        and getattr(host, "fleet", None) is None and self._status_refresh_epoch == epoch
                        and getattr(host, "_identity_epochs", None) is identity_epochs
                        and (identity_epochs or {}).get(sid, 0) == identity_epoch)

            before = registry.get(sid)
            if (not unchanged() or not isinstance(before, dict)
                    or self._delete_target_identity(before) != binding):
                return unknown
            pending = unverified(sid)
            armed = enabled(sid)
            after = registry.get(sid)
            if (type(pending) is not bool or type(armed) is not bool or not unchanged()
                    or not isinstance(after, dict) or self._delete_target_identity(after) != binding):
                return unknown
            if pending:
                return "发送结果待核验，请核对平台"
            return ("本店控制器已启用；接待状态待核验" if armed
                    else "本店控制器未启用；接待状态待核验")
        except Exception:
            return unknown

    def _row(self, session, *, fleet_snapshot=None):
        sid = session["session_id"]
        host = self.native_reception
        state = getattr(host, "page_states", {}).get(sid, ("", ""))[0]
        browser = getattr(host, "browsers", {}).get(sid)
        route = getattr(browser, "current_route_kind", "")
        page = {"loading": "加载中", "error": "页面异常", "ready": "页面已加载"}.get(state, "未打开")
        if state == "ready":
            page = {"login": "登录页面", "merchant": "店铺后台", "chat_url": "接待页面"}.get(route, page)
        elif state == "error" and route == "login":
            page = "登录页异常"
        if sid == getattr(host, "current_session_id", "") and browser is not None:
            page = "当前接待 · " + page
        account = getattr(host, "account_states", {}).get(sid)
        verification = {"verified": "当前账号已核验", "mismatch": "账号不匹配 · 请核对所选店铺和扫码账号",
                        "unverified": "当前账号待核验"}.get(account)
        if verification is None:
            verification = "已有绑定 · 待页面核验" if session.get("identity_verified") is True else "尚未核验"
        preference = "开启（偏好）" if session.get("ai_enabled") is True else "关闭（偏好）"
        fleet = getattr(host, "fleet", None)
        desired = False
        proof = None
        if fleet is not None:
            status = fleet.store_metadata(sid) if fleet_snapshot is None else fleet_snapshot
            proof = _reception_status_proof(status)
            # The switch represents the requested state, which may change
            # without changing the displayed blocking/status message.
            desired = status.get("desired", status.get("enabled")) is True
            if fleet_snapshot is not None and (proof is None or status.get("platform", "") not in
                                              ("", session.get("platform"))):
                proof = None
                preference = "接待状态待核验"
            else:
                local_text = self._local_reception_text(session, status) if proof is not None else ''
                preference = self._row_reception_text(sid, status, local_text=local_text)
        account_status = self._account_status(session)
        open_hint = "双击进入接待"
        if route == "login" and state == "ready" and account_status in ("未登录", "登录过期"):
            open_hint = "双击打开平台登录页"
            verification = "在当前平台登录页完成店铺核验"
            if session.get("identity_verified") is True:
                verification = "已有店铺绑定 · " + verification
        elif account_status == "登录过期":
            verification = "选中店铺后点「扫码登录」重新登录"
        elif (route == 'chat_url' and state == 'ready' and account_status == '待核验'
              and proof is not None and proof.get('phase') == 'BLOCKED'
              and proof.get('reason') == 'LOGIN_REQUIRED'
              and proof.get('platform', '') in ('', session.get('platform'))):
            verification = '接待等待登录核验 · 选中店铺可点「扫码登录」'
        elif account == "verified" and account_status != "已登录":
            verification = "历史状态：当前账号已核验（页面待核验）"
        elif (session.get("platform") == "pinduoduo" and account_status == "已登录"
                and (account != "verified" or state != "ready" or route != "chat_url")):
            # Native flags have verified the full backend-to-embedded binding.
            verification = "原消息引擎账号已核验"
        ai_value = session.get("ai_enabled")
        ai = ("开启（偏好）" if ai_value is True else
              "关闭（偏好）" if ai_value is False else "偏好待核验")
        return (sid, _manager_platform_name(session),
                str(session.get("display_name") or "") + (f"\n本机编号：{self._local_ids[sid]}" if sid in self._local_ids else ""), str(session.get("user_id") or "尚未核验"),
                preference if fleet is not None else self._controller_reception_text(session),
                self._strategy_cell_text(session), ai,
                page + " · " + verification + " · " + account_status, open_hint, desired, proof)

    def _strategy_cell_text(self, session):
        """Show only strategy data read from the current verified file."""
        def current_store():
            store = getattr(self.reception_strategy_editor_view, "store", None) if hasattr(
                self, "reception_strategy_editor_view") else None
            return store if store is not None else getattr(self.native_reception, "_strategy_store", None)

        def signature(path):
            try:
                stat = path.stat()
            except FileNotFoundError:
                return ("missing",)
            return ("file", stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

        try:
            from pathlib import Path as _Path
            store = current_store()
            if store is None:
                return "策略状态暂未核验"
            path = _Path(store.path)
            key = (str(path), signature(path))
            epoch = getattr(self, "_status_refresh_epoch", None)
            if (getattr(self, "_strategy_cache_store", None) is not store
                    or getattr(self, "_strategy_cache_key", None) != key):
                rules = store.list_rules()
                if not isinstance(rules, list) or not all(isinstance(rule, dict) for rule in rules):
                    return "策略状态暂未核验"
                # A nested refresh, store replacement or file mutation must not
                # publish obsolete rules under the new file's cache key.
                if (epoch != getattr(self, "_status_refresh_epoch", None)
                        or current_store() is not store or _Path(store.path) != path
                        or (str(path), signature(path)) != key):
                    return "策略状态暂未核验"
                self._strategy_cache_store = store
                self._strategy_cache_key = key
                self._strategy_cache_rules = rules
            rules = self._strategy_cache_rules
        except Exception:
            return "策略状态暂未核验"
        if not rules:
            return "未设置"
        # This page has no buyer message, so scope eligibility is not a
        # confirmed keyword match, direct reply, handoff, or send outcome.
        from core.reception_reply_strategies import official_id_present
        shop_key = session.get("shop_id")
        platform_key = session.get("platform")
        if platform_key not in {"douyin", "pinduoduo", "kuaishou", "weixin_store", "xiaohongshu"}:
            return "店铺平台待核验 · 策略范围未确认"
        identity_known = session.get("identity_verified") is True and official_id_present(shop_key)
        scope_unknown = False
        for rule in rules:
            if rule.get("enabled") is not True:
                continue
            rule_shop = rule.get("shop_id", "")
            rule_platform = rule.get("platform")
            if (not isinstance(rule_shop, str) or rule_platform not in {"all", "douyin", "pinduoduo"}
                    or (rule_shop and (rule_platform == "all" or not official_id_present(rule_shop)))):
                return "策略状态暂未核验"
            if rule_platform not in {"all", platform_key}:
                continue
            if rule_shop:
                if not identity_known:
                    scope_unknown = True
                    continue
                if rule_shop != shop_key:
                    continue
            if identity_known:
                return "已配置候选策略 · 实际命中待核验"
            return "已配置候选策略 · 店铺身份及命中待核验"
        if scope_unknown:
            return "店铺身份待核验 · 策略范围未确认"
        return "无适用策略 · 按本店配置处理"

    def _account_status(self, session):
        """Show login evidence separately from automatic reception readiness."""
        sid = session.get("session_id")
        host = self.native_reception
        # A valid backend account does not resolve a different account open
        # in the visible browser, so never hide a known mismatch with green.
        if getattr(host, "account_states", {}).get(sid) == "mismatch":
            return "账号不匹配"
        flags_fn = getattr(host, "_session_flags", None)
        try:
            flags = flags_fn(session) if callable(flags_fn) else None
            if isinstance(flags, dict) and flags.get("verified") is True:
                return "已登录"
            if isinstance(flags, dict) and flags.get("verified") is False and flags.get("login_expired") is True:
                return "登录过期"
            if callable(flags_fn) and (not isinstance(flags, dict) or flags.get("verified") is not False):
                return "待核验"
            if not callable(flags_fn):
                browser = getattr(host, "browsers", {}).get(sid)
                page_state = getattr(host, "page_states", {}).get(sid, ("", ""))[0]
                if (session.get("identity_verified") is True
                        and getattr(host, "account_states", {}).get(sid) == "verified"
                        and page_state == "ready"
                        and getattr(browser, "current_route_kind", "") == "chat_url"
                        and isinstance(getattr(browser, "session", None), dict)
                        and all(session.get(key) and browser.session.get(key) == session.get(key)
                                for key in ("session_id", "platform", "shop_id", "user_id"))):
                    return "已登录"
        except Exception:
            # Unknown evidence is not an expired login.
            return "待核验"
        browser = getattr(host, "browsers", {}).get(sid)
        page_state = getattr(host, "page_states", {}).get(sid, ("", ""))[0]
        if page_state == "ready" and getattr(browser, "current_route_kind", "") == "login":
            return "未登录"
        return "待核验"

    def settings_selected(self, *, _scope_guard=None):
        session = self._target()
        if session is None or (_scope_guard is not None and not _scope_guard()):
            return
        self.native_reception.settings_session_id = session["session_id"]
        self.native_reception.tool_requested.emit("shop_settings")

    def strategy_selected(self, *, _scope_guard=None):
        session = self._target()
        if session is None or (_scope_guard is not None and not _scope_guard()):
            return
        sid = session["session_id"]
        host = self.native_reception
        generation = self._shop_action_generation
        identity = deepcopy(self._delete_target_identity(session))
        host.strategy_session_id = sid
        # OneDesk 1:1：点店铺卡「策略」先弹绑定对话框（勾选普通策略绑定
        # 本店），再进入规则列表。信号由 main_ui 接到策略编辑器。
        self.store_binding_requested.emit(sid)
        if generation != self._shop_action_generation or host is not self.native_reception:
            return
        latest = self._target()
        if (latest is None or self._delete_target_identity(latest) != identity
                or host.strategy_session_id != sid or (_scope_guard is not None and not _scope_guard())):
            return
        host.tool_requested.emit("shop_strategy")

    def _copy_local_id(self, sid, local_id):
        if not self._available() or self._read_failed:
            return
        try:
            from core.reception_shop_directory import ReceptionShopDirectory
            session = ReceptionShopDirectory(self.registry).resolve(local_id)
            if session["session_id"] != sid:
                raise ValueError("店铺记录已变化")
            clipboard = QApplication.clipboard()
            if clipboard is None:
                raise RuntimeError("clipboard_unavailable")
            text = str(local_id)
            clipboard.setText(text)
            if clipboard.text() != text:
                self.status_label.setText("复制结果未确认，请检查剪贴板后重试。")
                return
            name = session.get("display_name") or "所选店铺"
            self.status_label.setText(f"已复制「{name}」的本机编号 {local_id}。可用于店铺搜索和回复策略模板。")
        except Exception:
            self.status_label.setText("本机编号复制失败。请点击「搜索」重新核对店铺和编号。")

    @staticmethod
    def _has_reconciliation_identity(session):
        return (isinstance(session, dict) and session.get("identity_verified") is True
                and session.get("platform") in ("douyin", "pinduoduo")
                and official_id_present(session.get("shop_id")))

    def reconciliation_selected(self):
        """Open the displayed shop's historical send ledger using its platform identity."""
        from ui.reply_quality_history import ConfirmedReplyScope

        if not self.reconciliation_button.isEnabled():
            return
        sid = self._row_action_selected_sid()
        generation = self._shop_action_generation
        registry = self.registry
        binding = self._status_bindings.get(sid)

        def target():
            if (sip.isdeleted(self) or generation != self._shop_action_generation
                    or registry is not self.registry or binding is None):
                return None
            session = self._target()
            if (self._has_reconciliation_identity(session) and binding == self._compact_binding(session)
                    and registry is self.registry and generation == self._shop_action_generation):
                return session
            return None

        session = target()
        if session is None:
            if (not sip.isdeleted(self) and generation == self._shop_action_generation
                    and self._available() and not self._read_failed):
                self.status_label.setText("店铺身份已变化或待核验，请刷新店铺列表后查看对账。")
            return
        try:
            scope = ConfirmedReplyScope(None, None, (session["platform"], session["shop_id"]),
                                        shop_label=session.get("display_name") or session["shop_id"])
        except ValueError:
            self.status_label.setText("平台店铺编号待核验，请核对店铺身份后查看对账。")
            return
        self.store_reconciliation_requested.emit(scope, lambda: target() is not None)

    def _refresh_after_policy(self):
        # Keep other already-queued user actions alive until they have had a
        # chance to validate their original shop and current state. External
        # refreshes still run normally and invalidate stale row controls.
        if self._policy_queue_active and self._policy_queue_pending > 1:
            self._policy_refresh_pending = True
            return
        self._policy_refresh_pending = False
        self.refresh_sessions()

    def _change_policy(self, sid, policy, enabled, guard=None, expected_pilot=None):
        if (not self._available() or self._read_failed
                or getattr(self, "_selecting_shop_navigation", False)):
            return
        self._policy_operation_notice = None
        try:
            session = self.registry.get(sid)
        except Exception:
            session = None
        if not session:
            self._set_policy_operation_notice(sid, "店铺记录暂无法核对；请检查店铺状态后重试。")
            self._row_snapshot = None
            self._refresh_after_policy()
            return
        try:
            original_binding = deepcopy(self._delete_target_identity(session))
            original_name = str(session.get('display_name') or '名称待核验')
        except Exception:
            self._set_policy_operation_notice(sid, '店铺记录暂无法核对；请检查店铺状态后重试。')
            return
        if guard is not None and not guard():
            self._row_snapshot = None
            self._refresh_after_policy()
            return
        host = self.native_reception
        if sid in getattr(host, "_deleting_sessions", set()):
            self._refresh_after_policy()
            return
        fleet = getattr(host, "fleet", None)
        setter = getattr(fleet, "set_ai_enabled" if policy == "ai" else "set_enabled", None)
        if not callable(setter):
            return
        # Registry/Qt callbacks above may reenter the UI and change the
        # operating mode after the switch initially checked it. Revalidate
        # ownership and the mode immediately before submitting a start.
        if guard is not None and not guard():
            self._row_snapshot = None
            self._refresh_after_policy()
            return
        if policy == "auto" and enabled and expected_pilot is not None and expected_pilot != (os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"):
            self._reject_pilot_policy_change(sid)
            self._row_snapshot = None
            self._refresh_after_policy()
            return
        if policy == "auto" and enabled and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
            self._reject_pilot_policy_start(sid)
            self._row_snapshot = None
            self._refresh_after_policy()
            return
        try:
            if policy == "ai" and not enabled:
                fleet.pause([sid])
                if guard is not None and not guard():
                    self._set_policy_operation_notice(sid, "接待暂停请求已提交，AI 偏好结果待核验。")
                    self._record_policy_uncertain(sid, original_binding, original_name,
                                                  '接待暂停请求已提交，AI 偏好结果待核验。')
                    return
            setter(sid, bool(enabled))
            if guard is not None and not guard():
                self._record_policy_uncertain(sid, original_binding, original_name,
                                              '店铺开关请求已提交，但身份或页面已变化；结果待核验。')
        except Exception:
            self._set_policy_operation_notice(sid, "店铺开关操作结果未确认；请核对该店接待状态后重试。")
            self._record_policy_uncertain(sid, original_binding, original_name,
                                          '店铺开关操作结果未确认；请核对该店接待状态后重试。')
        finally:
            self._row_snapshot = None
            self._refresh_after_policy()

    def _set_policy_operation_notice(self, sid, text):
        self._policy_operation_notice = (sid, text)
        if not self._read_failed and not self._directory_error:
            self.status_label.setText(self._policy_notice_text(sid, text))

    def _record_policy_uncertain(self, sid, binding, name, detail):
        """Keep unknown results as UI notices; retry is not confirmation."""
        notices = self._policy_uncertain_notices
        for entry in notices:
            if entry['sid'] == sid and entry['binding'] == binding and entry['detail'] == detail:
                entry['count'] += 1
                break
        else:
            notices.append({'sid': sid, 'binding': deepcopy(binding), 'name': name,
                            'detail': detail, 'count': 1})
        lines, full_lines = [], []
        for entry in notices:
            label = entry['name'] if len(entry['name']) <= 80 else entry['name'][:80] + '…'
            count = f"（{entry['count']} 次）" if entry['count'] > 1 else ''
            lines.append(f"操作时店铺 {label}（{entry['sid']}）{count}：{entry['detail']}")
            full_lines.append(f"操作时店铺 {entry['name']}（{entry['sid']}）{count}：{entry['detail']}")
        if sip.isdeleted(self):
            return
        text = '\n'.join(lines)
        full_text = '\n'.join(full_lines)
        self.policy_uncertain_label.setText(text)
        self.policy_uncertain_label.setToolTip(_platform_tooltip(full_text))
        self.policy_uncertain_label.setAccessibleName(full_text)
        self.policy_uncertain_label.show()
        self.policy_uncertain_scroll.show()

    def _policy_notice_text(self, sid, text):
        # Resolve the number from the current successful directory read. An
        # old number must not be presented as verified while the sidecar fails.
        local_id = self._local_ids.get(sid) if not self._directory_error else None
        prefix = f"本地店铺 ID {local_id}：" if local_id is not None else "原店："
        return prefix + text

    def _select_and_act(self, sid, action, guard=None):
        if (self._row_action_scopes or not self._available() or self._read_failed
                or getattr(self, "_selecting_shop_navigation", False)):
            return
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == sid:
                # Selecting a row can synchronously invoke slots that change
                # the selection before this action continues. Track it in
                # the original selection handler, including nested changes.
                scope = {"sid": sid, "valid": True, "target_seen": self._row_action_selected_sid() == sid}
                self._row_action_scopes.append(scope)
                try:
                    self.table.selectRow(row)
                    if (not scope["valid"] or not self._available() or self._read_failed
                            or getattr(self, "_selecting_shop_navigation", False)
                            or self._row_action_selected_sid() != sid or (guard is not None and not guard())):
                        return
                    if action == "settings":
                        if guard is None:
                            self.settings_selected()
                        else:
                            self.settings_selected(_scope_guard=guard)
                    elif action == "delete":
                        if guard is None:
                            self._delete_sessions([sid])
                        else:
                            self._delete_sessions([sid], guard=guard)
                    elif action == "strategy":
                        if guard is None:
                            self.strategy_selected()
                        else:
                            self.strategy_selected(_scope_guard=guard)
                    else:
                        self.open_selected()
                finally:
                    self._row_action_scopes[:] = [active for active in self._row_action_scopes
                                                  if active is not scope]
                return

    def _wide_account_conflict(self, sid):
        host = self.native_reception
        browser = getattr(host, "browsers", {}).get(sid)
        page_state = getattr(host, "page_states", {}).get(sid, ("", ""))[0]
        return (getattr(host, "account_states", {}).get(sid) == "mismatch"
                or (page_state == "ready" and getattr(browser, "current_route_kind", "") == "login"))

    def _wide_status_matches(self, sid, session, state):
        """Check that the visible text and identity still match sampled state."""
        fleet = getattr(self.native_reception, "fleet", None)
        expected = self._status_bindings.get(sid)
        proof = self._status_proofs.get(sid)
        if (fleet is None or not isinstance(session, dict) or expected is None
                or self._compact_binding(session) != expected or proof is None
                or _reception_status_proof(state) != proof
                or state.get("platform", "") not in ("", session.get("platform"))):
            return False
        try:
            local_text = self._local_reception_text(session, state)
            binding_parts = expected[:2] if local_text else expected
            if not all(type(part) is str and bool(part.strip()) for part in binding_parts):
                return False
            if not local_text and (self._wide_account_conflict(sid) or self._account_status(session) != "已登录"):
                return False
            current_text = self._row_reception_text(sid, state, local_text=local_text)
            latest = self.registry.get(sid)
            if not isinstance(latest, dict) or self._compact_binding(latest) != expected:
                return False
            if local_text:
                if self._local_reception_text(latest, state) != local_text:
                    return False
            elif (self._wide_account_conflict(sid) or self._account_status(latest) != "已登录"
                  or self._wide_account_conflict(sid)):
                return False
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == sid:
                    text_item = self.table.item(row, 3)
                    return (text_item is not None and type(current_text) is str
                            and current_text == text_item.text())
        except Exception:
            pass
        return False

    def _row_is_current(self, row, sid):
        item = self.table.item(row, 0)
        return item is not None and item.data(Qt.ItemDataRole.UserRole) == sid

    def _status_refresh_current(self, epoch):
        """A nested read may close the page or start a newer refresh."""
        return (not sip.isdeleted(self) and not sip.isdeleted(self.table)
                and not sip.isdeleted(self.status_label) and not self._disposed
                and epoch == self._status_refresh_epoch)

    def _focus_identity_epoch(self, sid):
        epochs = getattr(self.native_reception, '_identity_epochs', None)
        return epochs.get(sid, 0) if isinstance(epochs, dict) else None

    def _park_rebuilt_row_focus(self, sessions, epoch):
        """Park a focused row button while a changed snapshot is rebuilt."""
        app = QApplication.instance()
        focused = app.focusWidget() if app is not None else None
        if not isinstance(focused, (QPushButton, QCheckBox)):
            return None
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            for column in (1, 3, 4, 5, 7):
                cell = self.table.cellWidget(row, column)
                if cell is None or not cell.isAncestorOf(focused):
                    continue
                sid = item.data(Qt.ItemDataRole.UserRole)
                session = next((s for s in sessions if s.get('session_id') == sid), None)
                if session is None:
                    return None
                binding = self._delete_target_identity(session)
                identity_epoch = self._focus_identity_epoch(sid)
                if (identity_epoch is None or getattr(focused, '_manager_focus_binding', None) != binding
                        or getattr(focused, '_manager_identity_epoch', None) != identity_epoch):
                    return None
                matches = [button for button in cell.findChildren(QAbstractButton)
                           if type(button) is type(focused) and button.text() == focused.text()
                           and button.objectName() == focused.objectName()]
                if len(matches) != 1:
                    return None
                guard = {'sid': sid, 'binding': binding,
                         'column': column, 'text': focused.text(), 'name': focused.objectName(),
                         'button_type': type(focused),
                         'selected': self._selected_sid() or self._selected_session_id,
                         'host_selected': getattr(self.native_reception, 'current_session_id', None),
                         'selection_generation': self._shop_action_generation,
                         'identity_epoch': identity_epoch,
                         'scope': (self.platform_filter.currentData(), self.status_filter.currentData(),
                                   self.search_edit.text(), self._compact_mode),
                         'epoch': epoch, 'changes': 0}
                def changed(old, new):
                    guard['changes'] += 1
                    if guard['changes'] == 1:
                        guard['first'] = (old, new)
                guard['changed'] = changed
                app.focusChanged.connect(changed)
                try:
                    self.table.setFocus(Qt.FocusReason.OtherFocusReason)
                    if (guard['changes'] != 1 or guard.get('first') != (focused, self.table)
                            or app.focusWidget() is not self.table):
                        app.focusChanged.disconnect(changed)
                        return None
                    return guard
                except Exception:
                    try:
                        app.focusChanged.disconnect(changed)
                    except (RuntimeError, TypeError):
                        pass
                    return None
        return None

    def _restore_rebuilt_row_focus(self, guard, success):
        if guard is None:
            return
        app = QApplication.instance()
        try:
            def current():
                return (success and app is not None and app.focusWidget() is self.table
                        and guard['changes'] == 1 and self._status_refresh_current(guard['epoch'])
                        and self._available() and not self._read_failed
                        and self._shop_action_generation == guard['selection_generation']
                        and self._focus_identity_epoch(guard['sid']) == guard['identity_epoch']
                        and (self._selected_sid() or self._selected_session_id) == guard['selected']
                        and getattr(self.native_reception, 'current_session_id', None) == guard['host_selected']
                        and (self.platform_filter.currentData(), self.status_filter.currentData(),
                             self.search_edit.text(), self._compact_mode) == guard['scope'])
            if not current():
                return
            session = self.registry.get(guard['sid'])
            if (session is None or self._delete_target_identity(session) != guard['binding']
                    or not current()):
                return
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is None or item.data(Qt.ItemDataRole.UserRole) != guard['sid']:
                    continue
                cell = self.table.cellWidget(row, guard['column'])
                matches = ([] if cell is None else [button for button in cell.findChildren(QAbstractButton)
                    if type(button) is guard['button_type'] and button.text() == guard['text']
                    and button.objectName() == guard['name']])
                if (len(matches) == 1 and matches[0].isVisible() and matches[0].isEnabled()
                        and self.table.viewport().rect().contains(
                            matches[0].rect().translated(matches[0].mapTo(self.table.viewport(), matches[0].rect().topLeft())))):
                    matches[0].setFocus(Qt.FocusReason.OtherFocusReason)
                return
        except Exception:
            return
        finally:
            if app is not None:
                try:
                    app.focusChanged.disconnect(guard['changed'])
                except (RuntimeError, TypeError):
                    pass

    def _acquire_wide_policy(self, sid):
        active = getattr(self, '_wide_policy_active', None)
        if active is None:
            active = self._wide_policy_active = set()
        if sid in active:
            return False
        active.add(sid)
        return True

    def _release_wide_policy(self, sid):
        self._wide_policy_active.discard(sid)

    def _ai_preference_matches_switch(self, switch, identity):
        """Check the saved preference before interpreting the user's press."""
        if getattr(switch, '_policy', None) != 'ai':
            return True
        try:
            session = self.registry.get(identity[0])
            if type(session) is not dict:
                return False
            value = session.get('ai_enabled')
            unknown = switch.property('aiPreferenceUnknown') is True
            return (type(value) is not bool if unknown else
                    type(value) is bool and value == switch.isChecked())
        except Exception:
            return False

    def _capture_wide_policy_scope(self, button, identity):
        try:
            scope = (identity, self._shop_action_generation,
                     self._selected_sid(), getattr(self.native_reception, 'current_session_id', None),
                     getattr(self.native_reception, 'fleet', None), button.isChecked(),
                     (self.platform_filter.currentData(), self.status_filter.currentData(), self.search_edit.text()))
            if not self._ai_preference_matches_switch(button, identity):
                self._row_snapshot = None
                return None
            return scope if self._wide_policy_scope_current(button, scope, scope[-2]) else None
        except Exception:
            return None

    def _wide_policy_target_current(self, scope):
        try:
            (sid, binding, _box, _column, identity_epoch), generation, selected, host_selected, fleet, _old, filters = scope
            epoch = self._status_refresh_epoch
            def unchanged():
                return (not sip.isdeleted(self) and self._available() and not self._read_failed
                        and not self._compact_mode and not getattr(self, '_selecting_shop_navigation', False)
                        and self._status_refresh_epoch == epoch and self._shop_action_generation == generation
                        and self._selected_sid() == selected
                        and getattr(self.native_reception, 'current_session_id', None) == host_selected
                        and self._focus_identity_epoch(sid) == identity_epoch
                        and sid not in getattr(self.native_reception, '_deleting_sessions', ())
                        and getattr(self.native_reception, 'fleet', None) is fleet
                        and (self.platform_filter.currentData(), self.status_filter.currentData(), self.search_edit.text()) == filters)
            if not unchanged():
                return False
            session = self.registry.get(sid)
            return bool(isinstance(session, dict) and self._delete_target_identity(session) == binding and unchanged())
        except Exception:
            return False

    def _wide_policy_scope_current(self, button, scope, expected_checked):
        try:
            (sid, _binding, box, column, _identity_epoch) = scope[0]
            if (sip.isdeleted(button) or sip.isdeleted(box) or not button.isEnabled()
                    or button.isChecked() != expected_checked or not self._wide_policy_target_current(scope)):
                return False
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == sid:
                    return (self.table.cellWidget(row, column) is box and box.isAncestorOf(button)
                            and self._wide_policy_target_current(scope))
            return False
        except Exception:
            return False

    def _reject_wide_policy(self, sid):
        # Never replace an earlier unconfirmed operation with a transient warning.
        if self._policy_operation_notice is None:
            self._set_policy_operation_notice(sid, '店铺记录暂无法核对或列表已变化，请检查店铺状态后重试。')

    def _reject_pilot_policy_start(self, sid):
        self._set_policy_operation_notice(sid, '当前仅抖音可在接待页单店试运行；此开关不能启动接待，拼多多及历史待回复暂未开放。')

    def _reject_pilot_policy_change(self, sid):
        self._set_policy_operation_notice(sid, '接待模式（含试运行）已变化，未启动；请重新确认后操作。')

    @staticmethod
    def _pilot_policy_tip(checked):
        if os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') != '1':
            return None
        return ('当前为抖音单店试运行；可请求暂停，结果请逐店核验。' if checked else
                '当前仅抖音可在接待页单店试运行；此开关不能启动接待，拼多多及历史待回复暂未开放。')

    def _wide_policy(self, sid, policy, checked, switch):
        if getattr(switch, '_policy_dispatching', False):
            with QSignalBlocker(switch):
                switch.setChecked(not checked)
            return
        switch._policy_dispatching = True
        try:
            self._wide_policy_inner(sid, policy, checked, switch)
        finally:
            switch._policy_dispatching = False

    def _wide_policy_inner(self, sid, policy, checked, switch):
        scope = switch._dispatch_scope
        if scope is None or not self._wide_policy_scope_current(switch, scope, checked):
            if not sip.isdeleted(switch):
                with QSignalBlocker(switch):
                    switch.setChecked(not checked)
            if not sip.isdeleted(self) and not self._disposed:
                self._reject_wide_policy(sid)
            return
        self._change_policy(sid, policy, checked, guard=lambda: self._wide_policy_target_current(scope),
                            expected_pilot=switch._dispatch_pilot)

    def _queue_policy(self, sid, policy, checked, switch, *, compact, binding=None, box=None):
        """Submit after Qt's native click stack, with the original press scope."""
        def dispatch():
            if compact:
                self._compact_policy(sid, binding, box, policy, checked, switch)
            else:
                self._wide_policy(sid, policy, checked, switch)

        # Reentrant and programmatic changes are rejected immediately by the
        # existing handler; only an actual scoped user press is queued.
        scope, pilot = switch._dispatch_scope, switch._dispatch_pilot
        if scope is None or getattr(switch, '_policy_dispatching', False):
            dispatch()
            return
        switch._policy_pending = True
        self._policy_queue_pending += 1

        def run_action():
            if sip.isdeleted(self) or self._disposed:
                return
            if sip.isdeleted(switch):
                self._reject_wide_policy(sid)
                return
            switch._policy_pending = False
            try:
                if policy == 'auto':
                    state = self.native_reception.fleet.store_metadata(sid)
                    value = state.get('desired', state.get('enabled')) if type(state) is dict else None
                    matched = type(value) is bool and value == scope[-2]
                else:
                    unknown = switch.property('aiPreferenceUnknown') is True
                    current = self.registry.get(sid)
                    value = current.get('ai_enabled') if type(current) is dict else None
                    matched = type(current) is dict and (type(value) is not bool if unknown else
                                                        type(value) is bool and value == scope[-2])
            except Exception:
                matched = False
            if not matched or sip.isdeleted(switch):
                if not sip.isdeleted(self) and not self._disposed:
                    if not sip.isdeleted(switch):
                        switch.setEnabled(False)
                    if sip.isdeleted(self) or self._disposed:
                        return
                    self._row_snapshot = None
                    self._reject_wide_policy(sid)
                    if not sip.isdeleted(self) and not self._disposed:
                        self.source_refresh_timer.start()
                return
            if sip.isdeleted(self) or self._disposed:
                return
            switch._dispatch_scope, switch._dispatch_pilot = scope, pilot
            try:
                dispatch()
            finally:
                switch._dispatch_scope = switch._dispatch_pilot = None

        def run():
            if sip.isdeleted(self) or self._disposed:
                return
            try:
                if self._policy_queue_active:
                    # A nested event loop must not run a second setter inside
                    # the first one; require the user to retry that action.
                    if not sip.isdeleted(switch):
                        switch._policy_pending = False
                        switch.setEnabled(False)
                    self._reject_wide_policy(sid)
                    self._row_snapshot = None
                    self._policy_refresh_pending = True
                    return
                self._policy_queue_active = True
                try:
                    run_action()
                finally:
                    if not sip.isdeleted(self):
                        self._policy_queue_active = False
            finally:
                if not sip.isdeleted(self) and not self._disposed:
                    self._policy_queue_pending -= 1
                    if not self._policy_queue_pending and self._policy_refresh_pending:
                        self._policy_refresh_pending = False
                        self.refresh_sessions()

        QTimer.singleShot(0, run)

    def _schedule_avatar_scroll(self, *_):
        if self._disposed:
            return
        timer = getattr(self, '_avatar_update_timer', None)
        if timer is None:
            self._avatar_update_pending = True
        elif not sip.isdeleted(timer) and not timer.isActive():
            timer.start()

    def _refresh_visible_manager_avatars(self):
        if self._disposed or self._read_failed or not self.isVisible():
            return
        epoch = self._status_refresh_epoch
        self._sync_manager_avatars(self._manager_avatar_sessions, epoch)

    def _clear_stale_manager_avatar(self, sid):
        """An old queued invalidation must not erase a newly verified image."""
        if self._disposed or sip.isdeleted(self.table):
            return
        try:
            for row in range(self.table.rowCount()):
                if not self._row_is_current(row, sid):
                    continue
                box = self.table.cellWidget(row, 1)
                label = box.findChild(QLabel, 'managerShopAvatar') if box is not None else None
                if label is None or sip.isdeleted(label):
                    continue
                identity = getattr(label, '_manager_avatar_identity', None)
                native = self.native_reception
                versions = getattr(native, '_manager_avatar_versions', {})
                epochs = getattr(native, '_identity_epochs', {})
                states = getattr(native, 'account_states', {})
                can_keep = (not self._read_failed and isinstance(identity, tuple) and len(identity) == 4
                            and isinstance(versions, dict) and isinstance(epochs, dict) and isinstance(states, dict)
                            and identity[2] is not None and versions.get(sid) is identity[2]
                            and epochs.get(sid, 0) == identity[1] and states.get(sid) == 'verified')
                if can_keep:
                    try:
                        current = self.registry.get(sid)
                        can_keep = bool(type(current) is dict and current.get('identity_verified') is True
                                        and self._manager_avatar_binding(current) == identity[3])
                    except Exception:
                        can_keep = False
                # Registry reads may re-enter and replace the row or its image.
                # A stale queued event must not clear that newly drawn image.
                if (self._disposed or sip.isdeleted(self.table) or sip.isdeleted(label)
                        or self.native_reception is not native or not self._row_is_current(row, sid)
                        or self.table.cellWidget(row, 1) is not box
                        or getattr(label, '_manager_avatar_identity', None) is not identity):
                    return
                if can_keep:
                    # Row/widget checks can re-enter; repeat the registry read
                    # after them before deciding that this exact image is safe.
                    try:
                        current = self.registry.get(sid)
                        can_keep = bool(type(current) is dict and current.get('identity_verified') is True
                                        and self._manager_avatar_binding(current) == identity[3])
                    except Exception:
                        can_keep = False
                    if (self._disposed or sip.isdeleted(self.table) or sip.isdeleted(label)
                            or self.native_reception is not native
                            or getattr(label, '_manager_avatar_identity', None) is not identity):
                        return
                if (can_keep and not self._read_failed and versions.get(sid) is identity[2]
                        and epochs.get(sid, 0) == identity[1] and states.get(sid) == 'verified'):
                    continue
                label._manager_avatar_identity = None
                platform = label.property('avatarPlatform') or ''
                label.setPixmap(self._platform_icons.get(platform, QIcon()).pixmap(18, 18))
                if not sip.isdeleted(label):
                    label.setAccessibleName('平台头像：' + str(platform))
        except RuntimeError:
            return

    def _clear_manager_avatar(self, sid):
        if self._disposed or sip.isdeleted(self.table):
            return
        try:
            for row in range(self.table.rowCount()):
                if not self._row_is_current(row, sid):
                    continue
                box = self.table.cellWidget(row, 1)
                label = box.findChild(QLabel, 'managerShopAvatar') if box is not None else None
                if label is not None and not sip.isdeleted(label):
                    platform = label.property('avatarPlatform') or ''
                    _show_manager_platform_avatar(label, self._platform_icons.get(platform, QIcon()))
        except RuntimeError:
            return

    def _clear_all_manager_avatars(self):
        if self._disposed or sip.isdeleted(self.table):
            return
        try:
            for row in range(self.table.rowCount()):
                box = self.table.cellWidget(row, 1)
                label = box.findChild(QLabel, 'managerShopAvatar') if box is not None else None
                if label is not None and not sip.isdeleted(label):
                    platform = label.property('avatarPlatform') or ''
                    _show_manager_platform_avatar(label, self._platform_icons.get(platform, QIcon()))
        except RuntimeError:
            return

    def _sync_manager_avatars(self, sessions, epoch):
        # Update only the image label.  Rebuilding rows here can destroy a
        # switch while its signal is being delivered.
        if not self.isVisible():
            return
        native = self.native_reception
        getter = getattr(native, '_manager_avatar_for', None)
        if not callable(getter):
            return
        by_sid = {s.get('session_id'): s for s in sessions if type(s) is dict}
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            sid = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            session = by_sid.get(sid)
            box = self.table.cellWidget(row, 1)
            label = box.findChild(QLabel, 'managerShopAvatar') if box is not None else None
            if not session or label is None or sip.isdeleted(label):
                continue
            if not self._status_refresh_current(epoch) or not self._row_is_current(row, sid):
                return
            top = self.table.rowViewportPosition(row)
            height = self.table.rowHeight(row)
            if top + height <= 0 or top >= self.table.viewport().height():
                # The label is already available; do not scan the full table
                # again per offscreen row.
                label._manager_avatar_identity = None
                _show_manager_platform_avatar(label, self._platform_icons.get(session.get('platform'), QIcon()))
                continue
            try:
                binding = self._compact_binding(session)
                avatar_binding = ReceptionShopManagerUI._manager_avatar_binding(session)
                identity_epoch = getattr(native, '_identity_epochs', {}).get(sid, 0)
                old = getattr(label, '_manager_avatar_identity', None)
                versions = getattr(native, '_manager_avatar_versions', {})
                if (not isinstance(old, tuple) or len(old) != 4 or old[:2] != (binding, identity_epoch)
                        or old[3] != avatar_binding or versions.get(sid) is not old[2]):
                    self._clear_manager_avatar(sid)
                result = getter(session)
                pixmap, version = result if isinstance(result, tuple) and len(result) == 2 else (None, None)
                current = self.registry.get(sid)
                if (not self._status_refresh_current(epoch) or not self._row_is_current(row, sid)
                        or sip.isdeleted(label) or self.table.cellWidget(row, 1) is not box
                        or self.native_reception is not native
                        or getattr(native, '_identity_epochs', {}).get(sid, 0) != identity_epoch
                        or type(current) is not dict or self._compact_binding(current) != binding
                        or ReceptionShopManagerUI._manager_avatar_binding(current) != avatar_binding
                        or (version is not None and getattr(native, '_manager_avatar_versions', {}).get(sid) is not version)):
                    self._clear_manager_avatar(sid)
                    return
                if pixmap is not None and not pixmap.isNull():
                    label.setPixmap(_rounded_manager_avatar(pixmap, device_pixel_ratio=label.devicePixelRatioF()))
                    if getattr(native, '_manager_avatar_versions', {}).get(sid) is not version:
                        self._clear_manager_avatar(sid)
                        return
                    label._manager_avatar_identity = (binding, identity_epoch, version, avatar_binding)
                    label.setAccessibleName('店铺头像：' + str(session.get('display_name') or ''))
                else:
                    self._clear_manager_avatar(sid)
            except Exception:
                self._clear_manager_avatar(sid)
                continue

    def _row_controls(self, row, sid):
        epoch = self._status_refresh_epoch
        if not self._status_refresh_current(epoch) or not self._row_is_current(row, sid):
            return
        session = self.registry.get(sid)
        if (not self._status_refresh_current(epoch)
                or not self._row_is_current(row, sid)):
            return
        for column in (1, 3, 4, 5, 6, 7):
            old_widget = self.table.cellWidget(row, column)
            if old_widget is not None:
                old_widget.hide()
                if (not self._status_refresh_current(epoch)
                        or not self._row_is_current(row, sid)
                        or self.table.cellWidget(row, column) is not old_widget):
                    return
                self.table.removeCellWidget(row, column)
                if (not self._status_refresh_current(epoch)
                        or not self._row_is_current(row, sid)):
                    return
        if session is None:
            # A store may disappear between the list read and control binding.
            # Keep the remaining snapshot readable; do not bind stale actions.
            return
        ai_value = session.get('ai_enabled')
        current_ai = ('开启（偏好）' if ai_value is True else
                      '关闭（偏好）' if ai_value is False else '偏好待核验')
        ai_item = self.table.item(row, 5)
        ai_disputed = ai_item is not None and ai_item.text() != current_ai
        if ai_disputed:
            # The list snapshot and the fresh row read disagree. Do not let a
            # checked switch act on either observation until the next refresh.
            self._row_controls_mismatch = True
            self._row_snapshot = None
            ai_item.setText('偏好待核验')
            ai_item.setToolTip('店铺 AI 偏好读取不一致，请等待刷新后核对。')
            session = dict(session, ai_enabled=None)
        fleet = getattr(self.native_reception, "fleet", None)
        state = fleet.store_metadata(sid) if fleet is not None else {}
        if not self._status_refresh_current(epoch) or not self._row_is_current(row, sid):
            return
        status_verified = self._wide_status_matches(sid, session, state)
        if (not self._status_refresh_current(epoch)
                or not self._row_is_current(row, sid)):
            return
        # Platform column: icon + platform name side by side
        platform_item = self.table.item(row, 0)
        platform_item.setIcon(self._platform_icons.get(session.get("platform"), QIcon()))
        platform_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        # Preserve searchable/accessibility text without painting it underneath
        # the embedded controls, whose backgrounds can be transparent.
        for column in (1, 3, 4, 5, 6, 7):
            self.table.item(row, column).setForeground(QColor(Qt.GlobalColor.transparent))
        name_box = QWidget()
        name_layout = QVBoxLayout(name_box)
        name_layout.setContentsMargins(10, 4, 10, 4)
        name_layout.setSpacing(2)
        # 先显示平台图标；可见行随后通过 _sync_manager_avatars 使用
        # 已核验店铺身份绑定的头像，无法核验时继续保留平台图标。
        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        avatar = _ManagerAvatarLabel(self)
        avatar.setObjectName("managerShopAvatar")
        avatar.setProperty("avatarPlatform", session.get("platform") or "")
        avatar.setProperty("avatarPlatformName", _manager_platform_name(session))
        avatar.setFixedSize(28, 28)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setStyleSheet("background:#F3F7FC; border-radius:14px;")
        _show_manager_platform_avatar(avatar, self._platform_icons.get(session.get("platform"), QIcon()))
        header_row.addWidget(avatar, 0, Qt.AlignmentFlag.AlignVCenter)
        name = _ElidingLabel(session["display_name"])
        name.setObjectName("manager-shop-name")
        name.setToolTip(_platform_tooltip(session["display_name"]))
        header_row.addWidget(name, 1)
        name_layout.addLayout(header_row)
        local_id = self._local_ids.get(sid)
        number_row = QHBoxLayout()
        number_row.setSpacing(6)
        if local_id is not None:
            number_label = _ElidingLabel(f"本机编号：{local_id}")
            number_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            number_label.setStyleSheet("font-size:12px;color:#66758A")
            number_row.addWidget(number_label)
            copy = QPushButton("复制")
            copy.setAccessibleName("复制本机编号")
            # OneDesk 1:1（shopmanagecontrol L5296-5303）：复制按钮 tooltip。
            copy.setToolTip("复制本机编号，可用于店铺搜索和当前客户端回复策略模板的店铺 ID 列。")
            copy.setStyleSheet("QPushButton {font-size:12px; min-height:18px; padding:0 4px; border:0; color:#4265F5; background:transparent;}")
            copy.clicked.connect(lambda _=False, sid=sid, number=local_id: self._copy_local_id(sid, number))
            number_row.addWidget(copy)
        status = _ElidingLabel('接待：状态待核验')
        status.setObjectName('wide-shop-reception-status')
        status.setStyleSheet('font-size:12px;color:#66758A;')
        number_row.addWidget(status, 1)
        name_layout.addLayout(number_row)
        status.setVisible(not self._compact_mode)
        name_box._wide_status_verified = status_verified
        self.table.setCellWidget(row, 1, name_box)
        if (not self._status_refresh_current(epoch)
                or not self._row_is_current(row, sid)):
            return
        for col, policy, checked in ((3, "auto", state.get("desired", state.get("enabled")) is True),
                                     (5, "ai", session.get("ai_enabled") is True)):
            box = QWidget()
            check = _ScopedWidePolicySwitch("自动回复" if policy == "auto" else "AI自动回复", self,
                                            sid, deepcopy(self._delete_target_identity(session)), box,
                                            col, self._focus_identity_epoch(sid),
                                            size=(36, 20) if policy == "auto" else (40, 22), policy=policy)
            check.setChecked(checked)
            tip = self._pilot_policy_tip(checked) if policy == 'auto' else None
            unknown_ai = policy == 'ai' and type(session.get('ai_enabled')) is not bool
            check.setProperty('aiPreferenceUnknown', unknown_ai)
            if unknown_ai:
                check.setAccessibleName('AI 生成偏好待核验')
            ai_tip = ('AI 生成偏好待核验；请核对后重新设置。' if unknown_ai else
                      self.table.item(row, col).text() + '。此设置参与该店的自动接待检查，实际运行状态请查看本行状态。')
            if policy == 'ai':
                ai_tip += '切换可能请求暂停本店接待，请操作后核对接待状态。'
            check.setToolTip(ai_tip if policy == 'ai' else tip or self.table.item(row, col).text())
            if policy == 'ai':
                check.setAccessibleDescription(ai_tip)
            unsupported_start = (policy == "auto" and not checked
                                 and state.get("reason") == "PLATFORM_UNSUPPORTED")
            check.setEnabled(not unsupported_start and not (policy == 'ai' and ai_disputed) and
                             callable(getattr(fleet, "set_ai_enabled" if policy == "ai" else "set_enabled", None)))
            check.toggled.connect(lambda value, sid=sid, policy=policy, check=check:
                                  self._queue_policy(sid, policy, value, check, compact=False))
            switch_layout = QHBoxLayout(box)
            switch_layout.setContentsMargins(8, 0, 8, 0)
            switch_layout.addWidget(check, 0, Qt.AlignmentFlag.AlignCenter)
            self.table.setCellWidget(row, col, box)
            if (not self._status_refresh_current(epoch)
                    or not self._row_is_current(row, sid)):
                return
        # This is a navigation entry, not evidence of a saved strategy.
        strategy_status = self.table.item(row, 4).text()
        strategy = QPushButton("查看策略\n" + _compact_strategy_status(strategy_status))
        strategy.setCursor(Qt.CursorShape.PointingHandCursor)
        strategy.setStyleSheet(_ROW_ACTION_STYLE + "\nQPushButton { font-size:12px; }")
        strategy.setFixedWidth(108)
        strategy.setMinimumHeight(44)
        strategy.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        strategy.setToolTip(_platform_tooltip("进入策略设置查看。\n" + strategy_status))
        identity = str(session.get("display_name") or "店铺")
        if local_id is not None:
            identity += f"（本地店铺 ID：{local_id}）"
        strategy.setAccessibleName(f"查看策略：{identity}；{strategy_status}")
        strategy.clicked.connect(lambda _=False, sid=sid: self._select_and_act(sid, "strategy"))
        strategy_box = QWidget()
        strategy_layout = QHBoxLayout(strategy_box)
        strategy_layout.setContentsMargins(0, 4, 0, 4)
        strategy_layout.addWidget(strategy, 0, Qt.AlignmentFlag.AlignCenter)
        self.table.setCellWidget(row, 4, strategy_box)
        if (not self._status_refresh_current(epoch)
                or not self._row_is_current(row, sid)):
            return
        # Login evidence is independent of the auto-reception running switch.
        account_status = self.table.item(row, 6).text().rsplit(" · ", 1)[-1]
        if account_status not in {"已登录", "未登录", "登录过期", "待核验", "账号不匹配"}:
            account_status = "待核验"
        is_online = account_status == "已登录"
        status_box = QWidget()
        status_layout = QHBoxLayout(status_box)
        status_layout.setContentsMargins(8, 0, 8, 0)
        status_layout.setSpacing(6)
        dot = QLabel("●")
        dot_color = "#52C41A" if is_online else "#D58A27" if account_status in {"登录过期", "待核验", "账号不匹配"} else "#BFBFBF"
        dot.setStyleSheet(f"color: {dot_color}; font-size: 12px;")
        status_text = QLabel(account_status)
        details = self.table.item(row, 6).text()
        login_hint = self.table.item(row, 7).text() if account_status == "未登录" else ""
        status_help = "\n".join(filter(None, (login_hint, _LOGIN_STATUS_EXPLANATION)))
        status_box.setAccessibleName(details)
        status_box.setAccessibleDescription(status_help)
        status_box.setToolTip(_platform_tooltip(details + '\n' + status_help))
        status_text.setAccessibleName(details)
        status_text.setAccessibleDescription(status_help)
        status_text.setToolTip(_platform_tooltip(details + '\n' + status_help))
        status_text.setStyleSheet("font-size: 13px; color: #142235;" if is_online else "font-size: 13px; color: #999999;")
        status_layout.addWidget(dot)
        status_layout.addWidget(status_text)
        status_layout.addStretch(1)
        self.table.setCellWidget(row, 6, status_box)
        if (not self._status_refresh_current(epoch)
                or not self._row_is_current(row, sid)):
            return
        actions = QWidget()
        layout = QHBoxLayout(actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for title, key in (("设置", "settings"), ("删除", "delete")):
            button = QPushButton(title)
            button.setFixedSize(52, 28)
            button._wide_action_sid = sid
            button.installEventFilter(self)
            button.setStyleSheet(_ROW_DELETE_ACTION_STYLE if key == "delete" else _ROW_ACTION_STYLE)
            local_id = self._local_ids.get(sid)
            identity = str(session.get("display_name") or "店铺")
            if local_id is not None:
                identity += f"（本地店铺 ID：{local_id}）"
            button.setAccessibleName(f"{title}店铺：{identity}")
            if key == "delete":
                button.setEnabled(callable(getattr(self.native_reception, "delete_session", None)))
            button.clicked.connect(lambda _=False, sid=sid, key=key: self._select_and_act(sid, key))
            layout.addWidget(button)
        self.table.setCellWidget(row, 7, actions)
        if (not self._status_refresh_current(epoch)
                or not self._row_is_current(row, sid)):
            return
        self._build_compact_row(row, name_box, name_layout, session, state, account_status, ai_disputed=ai_disputed)
        if (not self._status_refresh_current(epoch)
                or not self._row_is_current(row, sid)):
            return
        # Bind each button to the record from which it was built. The list
        # read at the next refresh may already describe a different binding.
        binding = self._delete_target_identity(session)
        identity_epoch = self._focus_identity_epoch(sid)
        for column in (1, 3, 4, 5, 7):
            cell = self.table.cellWidget(row, column)
            if cell is not None:
                for button in cell.findChildren(QAbstractButton):
                    button._manager_focus_binding = binding
                    button._manager_identity_epoch = identity_epoch

    @staticmethod
    def _manager_avatar_binding(session):
        return tuple(session.get(key) for key in
                     ('session_id', 'platform', 'identity_verified', 'shop_id', 'user_id', 'profile_dir'))

    @staticmethod
    def _compact_binding(session):
        return tuple(session.get(key) for key in ("session_id", "platform", "shop_id", "user_id"))

    def _compact_scope_valid(self, sid, binding, box):
        def row_is_current():
            if (not self._compact_mode or not self._available() or self._read_failed
                    or getattr(self, "_selecting_shop_navigation", False)):
                return False
            if (self._row_action_scopes and
                    (self._row_action_selected_sid() != sid or
                     any(not scope['valid'] or scope['sid'] != sid for scope in self._row_action_scopes))):
                return False
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if (item is not None and item.data(Qt.ItemDataRole.UserRole) == sid
                        and self.table.cellWidget(row, 1) is box):
                    return True
            return False
        if not row_is_current():
            return False
        try:
            session = self.registry.get(sid)
        except Exception:
            return False
        return bool(session and self._compact_binding(session) == binding and row_is_current())

    def _compact_action(self, sid, binding, box, action):
        guard = lambda: self._compact_scope_valid(sid, binding, box)
        if not guard():
            self.status_label.setText("店铺记录或列表已变化，请刷新后重新选择。")
            return
        self._select_and_act(sid, action, guard=guard)

    def _capture_compact_policy_scope(self, switch, identity):
        try:
            scope = (identity, self._shop_action_generation,
                     self._selected_sid(), getattr(self.native_reception, 'current_session_id', None),
                     getattr(self.native_reception, 'fleet', None), switch.isChecked(),
                     (self.platform_filter.currentData(), self.status_filter.currentData(), self.search_edit.text()))
            if not self._ai_preference_matches_switch(switch, identity):
                self._row_snapshot = None
                return None
            return scope if self._compact_policy_scope_current(switch, scope, scope[-2]) else None
        except Exception:
            return None

    def _compact_policy_target_current(self, scope):
        try:
            (sid, binding, _box, _column, identity_epoch), generation, selected, host_selected, fleet, _old, filters = scope
            epoch = self._status_refresh_epoch
            def unchanged():
                return (not sip.isdeleted(self) and self._available() and not self._read_failed
                        and self._compact_mode and not getattr(self, '_selecting_shop_navigation', False)
                        and self._status_refresh_epoch == epoch and self._shop_action_generation == generation
                        and self._selected_sid() == selected
                        and getattr(self.native_reception, 'current_session_id', None) == host_selected
                        and self._focus_identity_epoch(sid) == identity_epoch
                        and sid not in getattr(self.native_reception, '_deleting_sessions', ())
                        and getattr(self.native_reception, 'fleet', None) is fleet
                        and (not self._row_action_scopes or
                             (self._row_action_selected_sid() == sid and
                              all(item['valid'] and item['sid'] == sid for item in self._row_action_scopes)))
                        and (self.platform_filter.currentData(), self.status_filter.currentData(), self.search_edit.text()) == filters)
            if not unchanged():
                return False
            session = self.registry.get(sid)
            return bool(isinstance(session, dict) and self._delete_target_identity(session) == binding and unchanged())
        except Exception:
            return False

    def _compact_policy_scope_current(self, switch, scope, expected_checked):
        try:
            (sid, _binding, box, _column, _identity_epoch) = scope[0]
            if (sip.isdeleted(switch) or sip.isdeleted(box) or not switch.isEnabled()
                    or switch.isChecked() != expected_checked or not self._compact_policy_target_current(scope)):
                return False
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == sid:
                    return (self.table.cellWidget(row, 1) is box and box.isAncestorOf(switch)
                            and self._compact_policy_target_current(scope))
            return False
        except Exception:
            return False

    def _compact_policy(self, sid, binding, box, policy, checked, switch):
        if getattr(switch, '_policy_dispatching', False):
            with QSignalBlocker(switch):
                switch.setChecked(not checked)
            return
        switch._policy_dispatching = True
        try:
            self._compact_policy_inner(sid, policy, checked, switch)
        finally:
            switch._policy_dispatching = False

    def _compact_policy_inner(self, sid, policy, checked, switch):
        scope = switch._dispatch_scope
        if scope is None or not self._compact_policy_scope_current(switch, scope, checked):
            if not sip.isdeleted(switch):
                with QSignalBlocker(switch):
                    switch.setChecked(not checked)
            if not sip.isdeleted(self) and not self._disposed:
                self._reject_wide_policy(sid)
            return
        self._change_policy(sid, policy, checked, guard=lambda: self._compact_policy_target_current(scope),
                            expected_pilot=switch._dispatch_pilot)

    def _build_compact_row(self, row, name_box, name_layout, session, state, account_status, *, ai_disputed=False):
        """Mirror existing row controls while keeping the original table model."""
        from ui.reception_visual import ReceptionSwitch
        sid = session['session_id']
        binding = self._compact_binding(session)
        panel = QWidget()
        panel.setObjectName('compact-shop-actions')
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(1)
        status = _ElidingLabel('接待：状态待核验')
        status.setObjectName('compact-shop-status')
        status.setStyleSheet('font-size:12px; color:#66758A;')
        panel_layout.addWidget(status)
        account = _ElidingLabel(f"账号：{account_status}")
        account.setObjectName('compact-shop-account')
        page_details = self.table.item(row, 6).text().rsplit(" · ", 1)[0]
        login_hint = self.table.item(row, 7).text() if account_status == "未登录" else ""
        account_details = "\n".join(filter(None, (f"账号：{account_status}", page_details,
                                                   login_hint, _LOGIN_STATUS_EXPLANATION)))
        account.setToolTip(_platform_tooltip(account_details))
        account.setAccessibleDescription(account_details)
        account.setStyleSheet('font-size:12px; color:#66758A;')
        panel_layout.addWidget(account)
        toolbar = _HorizontalToolBar(panel)
        switches = toolbar.row
        switches.setSpacing(5)
        fleet = getattr(self.native_reception, 'fleet', None)
        for label, policy, checked in (("接待", "auto", state.get('desired', state.get('enabled')) is True),
                                       ("AI 偏好", "ai", session.get('ai_enabled') is True)):
            switches.addWidget(QLabel(label))
            switch = _ScopedCompactPolicySwitch(label, self, sid, self._delete_target_identity(session),
                                               name_box, 1, self._focus_identity_epoch(sid), size=(36, 20), policy=policy)
            switch.setObjectName(f'compact-shop-{policy}')
            switch.installEventFilter(toolbar)
            switch._compact_focus_sid = sid
            switch.installEventFilter(self)
            switch.setChecked(checked)
            tip = self._pilot_policy_tip(checked) if policy == 'auto' else None
            unknown_ai = policy == 'ai' and type(session.get('ai_enabled')) is not bool
            switch.setProperty('aiPreferenceUnknown', unknown_ai)
            if unknown_ai:
                switch.setAccessibleName('AI 生成偏好待核验')
            ai_tip = ('AI 生成偏好待核验；请核对后重新设置。' if unknown_ai else
                      'AI 偏好参与该店的自动接待检查。实际运行状态请查看本行状态。')
            if policy == 'ai':
                ai_tip += '切换可能请求暂停本店接待，请操作后核对接待状态。'
            switch.setToolTip(ai_tip if policy == 'ai' else tip or '开关表示接待请求，实际状态请查看本行状态。')
            if policy == 'ai':
                switch.setAccessibleDescription(ai_tip)
            unsupported_start = (policy == "auto" and not checked
                                 and state.get("reason") == "PLATFORM_UNSUPPORTED")
            switch.setEnabled(not unsupported_start and not (policy == 'ai' and ai_disputed) and
                              callable(getattr(fleet, 'set_ai_enabled' if policy == 'ai' else 'set_enabled', None)))
            switch.toggled.connect(lambda value, sid=sid, binding=binding, box=name_box, policy=policy, switch=switch:
                                   self._queue_policy(sid, policy, value, switch, compact=True, binding=binding, box=box))
            switches.addWidget(switch)
        switches.addStretch(1)
        actions = toolbar.second_row
        actions.setSpacing(8)
        identity = str(session.get('display_name') or '店铺')
        local_id = self._local_ids.get(sid)
        if local_id is not None:
            identity += f'（本地店铺 ID：{local_id}）'
        for text, key in (("查看策略", "strategy"), ("设置", "settings"), ("删除", "delete")):
            button = QPushButton(text)
            button.setObjectName(f'compact-shop-{key}')
            button.installEventFilter(toolbar)
            button._compact_focus_sid = sid
            button.installEventFilter(self)
            button.setMinimumHeight(26)
            button.setStyleSheet(_ROW_DELETE_ACTION_STYLE if key == 'delete' else _ROW_ACTION_STYLE)
            button.setAccessibleName(f'{text}店铺：{identity}')
            if key == 'strategy':
                strategy_status = self.table.item(row, 4).text()
                button.setToolTip(_platform_tooltip("进入策略设置查看。\n" + strategy_status))
                button.setAccessibleName(f'{text}店铺：{identity}；{strategy_status}')
            if key == 'delete':
                button.setEnabled(callable(getattr(self.native_reception, 'delete_session', None)))
            button.clicked.connect(lambda _=False, sid=sid, binding=binding, box=name_box, key=key:
                                   self._compact_action(sid, binding, box, key))
            actions.addWidget(button)
        actions.addStretch(1)
        panel_layout.addWidget(toolbar)
        name_box._compact_panel = panel
        name_layout.addWidget(panel)
        panel.setVisible(self._compact_mode)

    def refresh_sessions(self, *_):
        focus_guard = [None]
        success = False
        self._scope_validation_depth += 1
        try:
            success = self._refresh_sessions_impl(focus_guard) is True
        finally:
            self._scope_validation_depth -= 1
            if (not self._scope_validation_depth and not sip.isdeleted(self) and not self._disposed
                    and not sip.isdeleted(self.table) and not sip.isdeleted(self.status_label)):
                self._update_controls()
            self._restore_rebuilt_row_focus(focus_guard[0], success)

    def _sync_platform_filter(self, registry, epoch):
        """Refresh platform choices without replacing an active user's scope."""
        if self._platform_filter_updating:
            self._platform_filter_interfered = True
            self._invalidate_platform_scope()
            self._platform_filter_refresh_timer.start(100)
            return None
        self._platform_filter_interfered = False
        try:
            definitions = registry.platforms()
            if type(definitions) is not dict:
                raise ValueError('invalid_platforms')
            choices = [('', '全部平台')]
            for key, spec in definitions.items():
                if (type(key) is not str or not key or type(spec) is not dict
                        or type(spec.get('name')) is not str or not spec['name'].strip()):
                    raise ValueError('invalid_platforms')
                choices.append((key, _manager_platform_name({"platform": key, "platform_name": spec['name']})))
        except Exception:
            return '平台筛选暂无法核验，已保留现有选项。'
        if not self._status_refresh_current(epoch) or self.registry is not registry:
            return None
        current = self.platform_filter.currentData()
        if type(current) is not str:
            self._invalidate_platform_scope()
            self.status_label.setText('平台筛选选项异常，请主动选择有效选项并刷新。')
            return None
        available = {key for key, _name in choices}
        missing = bool(current and current not in available)
        if missing:
            label = self.platform_filter.currentText()
            suffix = '（不可用）'
            choices.append((current, label if label.endswith(suffix) else label + suffix))
        present = [(self.platform_filter.itemData(i), self.platform_filter.itemText(i))
                   for i in range(self.platform_filter.count())]
        if (any(type(key) is not str for key, _name in present)
                or len({key for key, _name in present}) != len(present)):
            self._invalidate_platform_scope()
            self.status_label.setText('平台筛选选项异常，请检查选项后刷新。')
            return None
        desired = dict(choices)
        if dict(present) != desired:
            if self.platform_filter.hasFocus() or self.platform_filter.view().isVisible():
                self._platform_filter_deferred = True
                return ('当前筛选平台已不可用，请主动选择其他平台。' if missing else
                        '平台列表已变化，结束筛选操作后更新。')
            self._platform_filter_updating = True
            self._platform_filter_expected = current
            self._platform_filter_interfered = False
            try:
                # Model callbacks can run before any selection-change signal.
                # The refresh-scope guard already rejects actions during these
                # callbacks without disabling a focused, still-valid row.
                if not self._platform_filter_update_current(registry, epoch, current):
                    return None
                # Keep the active key in place. Full clear/rebuild temporarily
                # changes the filter and can expand a bulk operation's scope.
                for key, name in choices:
                    index = self.platform_filter.findData(key)
                    if index < 0:
                        self.platform_filter.addItem(name, key)
                    elif self.platform_filter.itemText(index) != name:
                        self.platform_filter.setItemText(index, name)
                    if not self._platform_filter_update_current(registry, epoch, current):
                        return None
                for index in range(self.platform_filter.count() - 1, -1, -1):
                    key = self.platform_filter.itemData(index)
                    if key not in desired and key != current:
                        self.platform_filter.removeItem(index)
                    if not self._platform_filter_update_current(registry, epoch, current):
                        return None
            except Exception:
                if self._status_refresh_current(epoch):
                    self._invalidate_platform_scope()
                    self._platform_filter_refresh_timer.start(100)
                return None
            finally:
                self._platform_filter_updating = False
                self._platform_filter_expected = None
        self._platform_filter_deferred = False
        return '当前筛选平台已不可用，请主动选择其他平台。' if missing else ''

    def _platform_filter_update_current(self, registry, epoch, key):
        if (not self._status_refresh_current(epoch) or self.registry is not registry
                or self._platform_filter_interfered or self.platform_filter.currentData() != key):
            if self._status_refresh_current(epoch):
                self._invalidate_platform_scope()
                self._platform_filter_refresh_timer.start(100)
            return False
        if self.platform_filter.hasFocus() or self.platform_filter.view().isVisible():
            self._platform_filter_deferred = True
            return False
        return True

    def _platform_filter_changed(self, *_):
        if self._platform_filter_updating:
            # Even an A→B→A selection during model callbacks must invalidate
            # this refresh. Index-only movement with the same key is harmless.
            if self.platform_filter.currentData() != self._platform_filter_expected:
                self._platform_filter_interfered = True
                self._invalidate_platform_scope()
            return
        self.refresh_sessions()

    def _update_platform_filter_description(self, text):
        """Expose the full selected name without modifying the filter model."""
        name = str(text or '')
        if sip.isdeleted(self.platform_filter) or self.platform_filter.currentText() != name:
            return
        description = f"当前平台：{name}" if name else "当前未选择平台"
        self.platform_filter.setToolTip(_platform_tooltip(description))
        if not sip.isdeleted(self.platform_filter) and self.platform_filter.currentText() == name:
            self.platform_filter.setAccessibleDescription(description)

    def _invalidate_platform_scope(self):
        """Disable stale rows immediately while their filter is being rebuilt."""
        if sip.isdeleted(self) or self._disposed:
            return
        self._read_failed = True
        self._row_snapshot = None
        self._clear_all_manager_avatars()
        if not sip.isdeleted(self.status_label):
            self.status_label.setText('平台筛选或店铺记录已变化，正在重新核验。')
        if not sip.isdeleted(self.table):
            self._update_controls()

    def _platform_registry_changed(self, registry, epoch):
        if not self._status_refresh_current(epoch):
            return True
        if self.registry is registry:
            return False
        # A synchronous read may install a replacement registry without
        # emitting an option signal. Retry from the new snapshot, without
        # applying the obsolete snapshot to the table.
        self._invalidate_platform_scope()
        self._platform_filter_refresh_timer.start(100)
        return True

    def _refresh_sessions_impl(self, focus_guard):
        if sip.isdeleted(self) or self._disposed:
            return
        self._status_refresh_epoch += 1
        epoch = self._status_refresh_epoch
        visible_selection = self._row_action_selected_sid()
        selected = visible_selection or self._selected_session_id
        selected_binding = (self._status_bindings.get(visible_selection) if visible_selection
                            else self._selected_session_binding)
        was_read_failed = self._read_failed
        rebuilt = False
        selection_binding_changed = False
        platform_notice = ''
        registry = None
        try:
            registry = self.registry
            sessions = registry.list_sessions()
            if self._platform_registry_changed(registry, epoch):
                return
            self._directory_error = False
            try:
                from core.reception_shop_directory import ReceptionShopDirectory
                self._local_ids = ReceptionShopDirectory(registry).synchronize(sessions) if self._host_available() else {}
            except Exception:
                if not self._status_refresh_current(epoch):
                    return
                # An unavailable numbering sidecar must not disable reception
                # or hide stores. Never substitute official IDs or rebuild it.
                self._local_ids = {}
                self._directory_error = True
            if self._platform_registry_changed(registry, epoch):
                return
            search_text = self.search_edit.text().strip()
            query = search_text.casefold()
            platform = self.platform_filter.currentData()
            if type(platform) is not str:
                self._invalidate_platform_scope()
                self.status_label.setText('平台筛选选项异常，请主动选择有效选项并刷新。')
                return
            attention_filter = self.status_filter.currentData() == "reception_attention"
            matching = [session for session in sessions
                        if (not platform or session.get("platform") == platform)
                        and (attention_filter or self._matches_status(session))
                        and (not query or query in str(session.get("display_name", "")).casefold()
                             or search_text == str(self._local_ids.get(session["session_id"], ""))
                             or (session.get("identity_verified") is True
                                 and official_id_present(session.get("shop_id"))
                                 and search_text == session.get("shop_id")))]
            if attention_filter:
                fleet = getattr(self.native_reception, "fleet", None)
                states = {}
                if fleet is None and matching:
                    raise _StatusFilterUnavailable()
                if fleet is not None:
                    for session in matching:
                        sid = session["session_id"]
                        try:
                            state = fleet.store_metadata(sid)
                        except (OSError, RuntimeError, ValueError) as error:
                            raise _StatusFilterUnavailable() from error
                        if type(state) is not dict:
                            raise _StatusFilterUnavailable()
                        states[sid] = state
                if getattr(self.native_reception, "fleet", None) is not fleet:
                    raise _StatusFilterUnavailable()
                receive_warning = getattr(self.native_reception, "_receive_display_warning", None)
                account_states = getattr(self.native_reception, "account_states", {})
                visible_sessions = []
                for session in matching:
                    sid = session["session_id"]
                    category = reception_status_category(
                        states[sid], session, receive_warning=receive_warning,
                        account_state=account_states.get(sid) if isinstance(account_states, dict) else None,
                    )
                    if category in {"attention", "reconnecting"}:
                        visible_sessions.append(session)
                rows = [self._row(session, fleet_snapshot=states.get(session["session_id"]))
                        for session in visible_sessions]
            else:
                visible_sessions = matching
                rows = [self._row(session) for session in visible_sessions]
            bindings = {session['session_id']: self._compact_binding(session) for session in visible_sessions}
            if self._platform_registry_changed(registry, epoch):
                return
            selection_binding_changed = (selected_binding is not None and selected in bindings
                                         and bindings[selected] != selected_binding)
            snapshot = (tuple(rows), tuple(bindings.items()))
            if snapshot != self._row_snapshot or selection_binding_changed:
                # Preserve the keyboard's column only for an actually selected
                # row while the table itself owns focus.
                focused_column = None
                current_index = self.table.currentIndex()
                if (self.table.hasFocus() and current_index.isValid() and selected
                        and self._row_action_selected_sid() == selected):
                    focused_column = (selected, current_index.column(), self._shop_action_generation)
                scope_before_park = (self.platform_filter.currentData(), self.status_filter.currentData(),
                                     self.search_edit.text(), self._compact_mode,
                                     self._shop_action_generation,
                                     getattr(self.native_reception, 'current_session_id', None))
                focus_guard[0] = self._park_rebuilt_row_focus(visible_sessions, epoch)
                # Focus handlers can scroll or reenter during parking. Preserve
                # the latest scroll position and abandon an obsolete rebuild.
                vertical_scroll = self.table.verticalScrollBar()
                vertical = vertical_scroll.value()
                horizontal = self.table.horizontalScrollBar().value()
                if not self._status_refresh_current(epoch):
                    return
                if scope_before_park != (self.platform_filter.currentData(), self.status_filter.currentData(),
                                         self.search_edit.text(), self._compact_mode,
                                         self._shop_action_generation,
                                         getattr(self.native_reception, 'current_session_id', None)):
                    QTimer.singleShot(0, self.refresh_sessions)
                    return
                # Keep the top visible store when rows move around it. At the
                # top of the list, let newly promoted stores appear normally.
                anchor_before = self.table.rowAt(0) if vertical else -1
                anchor_item = self.table.item(anchor_before, 0) if anchor_before >= 0 else None
                anchor_after = -1
                anchor_offset = 0
                if anchor_item is not None:
                    anchor_sid = anchor_item.data(Qt.ItemDataRole.UserRole)
                    if anchor_sid in bindings and bindings[anchor_sid] == self._status_bindings.get(anchor_sid):
                        anchor_after = next(index for index, row in enumerate(rows) if row[0] == anchor_sid)
                        anchor_offset = -self.table.rowViewportPosition(anchor_before)
                if selection_binding_changed:
                    self._selection_binding_notice = (registry, selected)
                    selected = ""
                    self._remember_selection("")
                self._status_bindings = bindings
                self._status_proofs = {row[0]: row[-1] for row in rows}
                self._row_controls_mismatch = False
                self.table.blockSignals(True)
                try:
                    # Qt defers deletion of replaced index widgets. Hide them
                    # before rebuilding so they cannot paint over the new rows.
                    for old_row in range(self.table.rowCount()):
                        for column in (1, 3, 4, 5, 6, 7):
                            old_widget = self.table.cellWidget(old_row, column)
                            if old_widget is not None:
                                old_widget.hide()
                    self.table.setRowCount(len(rows))
                    self.table.clearSelection()
                    self.table.setCurrentCell(-1, -1)
                    for row_index, row in enumerate(rows):
                        # The last fields track the switch and the state proof;
                        # neither is a visible column.
                        for column, value in enumerate(row[1:-2]):
                            item = QTableWidgetItem(value)
                            # Qt interprets tooltip text that looks like HTML;
                            # preserve store and operator identities literally.
                            item.setToolTip(_platform_tooltip(value))
                            if column == 0:
                                item.setData(Qt.ItemDataRole.UserRole, row[0])
                            self.table.setItem(row_index, column, item)
                        self._row_controls(row_index, row[0])
                        if self._platform_registry_changed(registry, epoch):
                            return
                        if row[0] == selected:
                            self.table.selectRow(row_index)
                    if focused_column is not None and self.table.hasFocus():
                        sid, column, selection_generation = focused_column
                        current_index = self.table.currentIndex()
                        if (self._status_refresh_current(epoch)
                                and selection_generation == self._shop_action_generation
                                and scope_before_park == (self.platform_filter.currentData(), self.status_filter.currentData(),
                                    self.search_edit.text(), self._compact_mode, self._shop_action_generation,
                                    getattr(self.native_reception, 'current_session_id', None))
                                and current_index.isValid() and self._row_action_selected_sid() == sid
                                and 0 <= column < self.table.columnCount()
                                and not self.table.isColumnHidden(column)):
                            self.table.setCurrentCell(current_index.row(), column, QItemSelectionModel.SelectionFlag.NoUpdate)
                    self._row_snapshot = None if self._row_controls_mismatch else snapshot
                    self.table.doItemsLayout()
                    if anchor_after >= 0:
                        offset = min(anchor_offset, max(0, self.table.rowHeight(anchor_after) - 1))
                        vertical = vertical_scroll.value() + self.table.rowViewportPosition(anchor_after) + offset
                    vertical_scroll.setValue(vertical)
                    self.table.horizontalScrollBar().setValue(horizontal)
                    rebuilt = True
                finally:
                    if not sip.isdeleted(self.table):
                        self.table.blockSignals(False)
            else:
                self._status_bindings = bindings
                self._status_proofs = {row[0]: row[-1] for row in rows}
            if not rebuilt and not was_read_failed:
                # A transient second read must not make an unchanged row stay
                # unknown forever. Recheck only unknown rows; keep existing
                # buttons, selection and focus when the snapshot is unchanged.
                fleet = getattr(self.native_reception, "fleet", None)
                for row in range(self.table.rowCount()):
                    item = self.table.item(row, 0)
                    if item is None:
                        continue
                    sid = item.data(Qt.ItemDataRole.UserRole)
                    box = self.table.cellWidget(row, 1)
                    if box is None:
                        session = self.registry.get(sid)
                        if (not self._status_refresh_current(epoch)
                                or not self._row_is_current(row, sid)):
                            return
                        if session is not None:
                            self._row_controls(row, sid)
                    elif not getattr(box, "_wide_status_verified", False) and fleet is not None:
                        try:
                            session = self.registry.get(sid)
                            state = fleet.store_metadata(sid)
                            verified = self._wide_status_matches(sid, session, state)
                        except Exception:
                            verified = False
                        if not self._status_refresh_current(epoch):
                            return
                        box._wide_status_verified = verified
                    if not self._status_refresh_current(epoch):
                        return
            self._reconciliation_shop_ids = {session["session_id"] for session in visible_sessions
                                             if self._has_reconciliation_identity(session)}
            self._manager_avatar_sessions = tuple(dict(session) for session in visible_sessions)
            self._sync_manager_avatars(self._manager_avatar_sessions, epoch)
            if not self._status_refresh_current(epoch):
                return
            self._read_failed = False
            if not sessions:
                visible_summary = "暂无店铺，可通过添加店铺开始。"
            elif not rows and attention_filter and matching:
                visible_summary = "当前筛选范围内没有待核对的店铺。"
            elif not rows:
                visible_summary = "没有符合当前筛选条件的店铺。点击「重置」可查看全部店铺。"
            elif attention_filter:
                visible_summary = f"当前筛选范围内显示 {len(rows)} 家待核对店铺。"
            else:
                visible_summary = f"共 {len(sessions)} 个店铺，当前显示 {len(rows)} 个。"
            if rows:
                visible_summary += " AI 偏好参与接待检查。实际运行状态请查看各店状态。"
            self.status_label.setText(visible_summary)
            fleet = getattr(self.native_reception, "fleet", None)
            if fleet is not None:
                try:
                    report = fleet.metadata()
                    if not self._status_refresh_current(epoch):
                        return
                    if type(report) is not dict:
                        raise ValueError("invalid_fleet_metadata")
                    ready, preparing = report.get("ready"), report.get("preparing")
                    if (type(ready) is not int or ready < 0
                            or type(preparing) is not int or preparing < 0):
                        raise ValueError("invalid_fleet_counts")
                    source, total = report.get("source_ready"), report.get("total")
                    valid_total = type(total) is int and total >= 0
                    if valid_total and (ready > total or preparing > total):
                        raise ValueError("inconsistent_fleet_counts")
                    source_valid = (valid_total and type(source) is int
                                    and 0 <= source <= total)
                    live_accounts = getattr(self.native_reception, "account_states", {})
                    mismatched = {session["session_id"] for session in sessions
                                  if isinstance(live_accounts, dict)
                                  and live_accounts.get(session["session_id"]) == "mismatch"}
                    ready_valid = valid_total
                    if mismatched:
                        stores = report.get("stores")
                        ready_valid = (valid_total and isinstance(stores, dict) and len(stores) == total
                                       and all(isinstance(state, dict) and type(state.get("enabled")) is bool
                                               and type(state.get("ready")) is bool for state in stores.values()))
                        if ready_valid:
                            ready = sum(state["enabled"] and state["ready"] for sid, state in stores.items()
                                        if sid not in mismatched)
                        if not ready_valid or mismatched.intersection(stores):
                            # The fleet does not expose the per-store source counts used in this total.
                            source_valid = source_valid and source == 0
                    source_text = (f"已确认消息源就绪 {source} 店（未核验不计入）" if source_valid
                                   else "消息源状态待核验")
                    ready_text = f"接待状态就绪 {ready} 店" if ready_valid else "接待状态待核验"
                    requested = count_requested_reception_stores(report, total) if valid_total else None
                    if requested is not None and (not ready_valid or requested > ready):
                        ready_text += f" · 已请求接待 {requested} 店"
                    preparing_text = f"准备中 {preparing} 店" if valid_total else "准备状态待核验"
                    reconnecting = report.get("reconnecting")
                    if not valid_total or type(reconnecting) is not int or not 0 <= reconnecting <= total:
                        preparing_text += " · 重连状态待核验"
                    elif reconnecting:
                        preparing_text += f" · 重连中 {reconnecting} 店"
                    self.status_label.setText(f"{visible_summary}\n全部店铺：{ready_text} · "
                        f"{source_text} · {preparing_text}。就绪不代表消息接收或回复送达。")
                except Exception:
                    if not self._status_refresh_current(epoch):
                        return
                    # Preserve the existing conservative disable behavior;
                    # distinguish summary failure from a failed store read.
                    self._read_failed = True
                    self.status_label.setText("接待状态读取失败，已保留店铺列表。请点击「搜索」重新读取。")
            if was_read_failed and not self._read_failed and not rebuilt:
                # The display-text snapshot may be unchanged even when a
                # backend switch changed during the outage. Rebind controls
                # from current state before re-enabling the preserved rows.
                with QSignalBlocker(self.table):
                    for row in range(self.table.rowCount()):
                        item = self.table.item(row, 0)
                        if item is not None:
                            self._row_controls(row, item.data(Qt.ItemDataRole.UserRole))
                            if not self._status_refresh_current(epoch):
                                return
            if self._directory_error and not self._read_failed:
                self.status_label.setText("店铺列表已保留。本地编号暂不可用，请保留编号文件并检查；现有接待和官方店铺关联不受影响。")
        except Exception as error:
            if not self._status_refresh_current(epoch):
                return
            self._read_failed = True
            self._clear_all_manager_avatars()
            # A failure can occur after some rows were already replaced. The
            # old snapshot no longer describes the table; force a complete
            # rebuild when the data source recovers.
            self._row_snapshot = None
            self.status_label.setText(
                "店铺状态读取失败，筛选结果待核验，操作已禁用。请点击「搜索」重试。"
                if isinstance(error, _StatusFilterUnavailable) else
                "店铺列表读取失败，显示可能不完整，操作已禁用。请点击「搜索」重新读取。")
        if not self._status_refresh_current(epoch):
            return
        # Do not replace choices when the table or fleet read failed. The
        # current key and bulk-operation scope must remain visible and stable.
        if not self._read_failed and registry is not None:
            if self._platform_registry_changed(registry, epoch):
                return
            platform_notice = self._sync_platform_filter(registry, epoch)
            if self._platform_registry_changed(registry, epoch) or platform_notice is None:
                return
        notice = self._login_navigation_notice
        if notice is not None and not self._read_failed and not self._directory_error:
            if self._selected_sid() == notice[0]:
                self.status_label.setText(notice[1])
            else:
                self._login_navigation_notice = None
        if self._superseded_operation_notice and not self._read_failed and not self._directory_error:
            self.status_label.setText(self._superseded_operation_notice)
        if self._policy_operation_notice and not self._read_failed:
            text = self._policy_notice_text(*self._policy_operation_notice)
            if self._directory_error:
                text = self.status_label.text() + "\n" + text
            elif self._superseded_operation_notice:
                text = self._superseded_operation_notice + "\n" + text
            self.status_label.setText(text)
        if platform_notice:
            self.status_label.setText(self.status_label.text() + "\n" + platform_notice)
        if self._read_failed:
            self.binding_notice_label.hide()
        else:
            self._update_selection_binding_notice(registry, sessions, bindings)
        return self._status_refresh_current(epoch) and not self._read_failed

    def _target(self):
        if (not self._available() or self._read_failed
                or getattr(self, "_selecting_shop_navigation", False)):
            return None
        generation = getattr(self, "_shop_action_generation", 0)
        sid = self._row_action_selected_sid()
        binding = self._status_bindings.get(sid)
        registry = self.registry
        if generation != getattr(self, "_shop_action_generation", 0):
            return None
        try:
            session = registry.get(sid) if sid else None
        except Exception:
            session = None
        # Registry access can synchronously reenter selection.  Do not return
        # the old shop or put its error on a newer selection, including an
        # A -> B -> A round trip that leaves the same ID selected.
        if (not self._available() or self._read_failed
                or getattr(self, "_selecting_shop_navigation", False)):
            return None
        selected_sid = self._row_action_selected_sid()
        if (generation != getattr(self, "_shop_action_generation", 0)
                or selected_sid != sid or self.registry is not registry):
            return None
        if not isinstance(session, dict) or not session:
            self.status_label.setText("请先选择一个仍存在的店铺。")
            return None
        if (binding is None or self._compact_binding(session) != binding
                or self._status_bindings.get(sid) != binding):
            self.status_label.setText("所选店铺绑定已变化，请点击「搜索」刷新，再重新选择。")
            return None
        return session

    def _add_shop(self, *_):
        if not self._available() or self._read_failed:
            return
        host = self.native_reception
        previous = getattr(host, "current_session_id", "")
        try:
            sidebar = getattr(host, "_show_add_shop_sidebar", None)
            if callable(sidebar):
                shown = sidebar()
                if (shown is not True or self.native_reception is not host
                        or not self._available() or self._read_failed):
                    self.status_label.setText("添加店铺暂不可用，请在平台接待页重试。")
                    return
                self.activate_reception.emit()
                return
            # Older injected hosts may still provide the original modal path.
            host.open_add_shop()
            self.refresh_sessions()
            current = getattr(host, "current_session_id", "")
            if current and current != previous and current in host.browsers:
                self.activate_reception.emit()
        except Exception:
            self.status_label.setText("添加店铺暂不可用，请在平台接待页重试。")

    def _reloadable_browser(self, sid):
        host = self.native_reception
        if (not sid or sid in getattr(host, "_deleting_sessions", ())
                or not callable(getattr(host, "reload_page", None))):
            return None
        state = getattr(host, "page_states", {}).get(sid)
        if not state or state[0] not in {"error", "loading"}:
            return None
        browser = getattr(host, "browsers", {}).get(sid)
        if state[0] == "loading":
            if getattr(browser, "current_route_kind", None) != "chat_url":
                return None
            try:
                fleet = host.fleet.store_metadata(sid)
                runtime = host.store_runtime.metadata(sid)
                activity = ("in_flight", "focus_pending", "source_started", "queued")
                no_runtime = (runtime.get("phase") == "OFF" and runtime.get("reason") == "NOT_ENABLED"
                              and runtime.get("ready") is False and runtime.get("can_send") is False
                              and not any(key in runtime for key in activity))
                idle_runtime = (all(runtime.get(key) is False for key in activity[:-1])
                                and type(runtime.get("queued")) is int and runtime["queued"] == 0)
                if (fleet.get("phase") not in {"OFF", "PAUSED"}
                        or fleet.get("recovery_phase") != "BLOCKED"
                        or fleet.get("recovery_reason") != "STARTUP_WAIT_RETRY"
                        or any(fleet.get(key) is not False for key in
                               ("enabled", "requested", "desired", "reconnecting", "stop_unverified", "dispatch_pending"))
                        or runtime.get("enabled") is not False or not (no_runtime or idle_runtime)):
                    return None
            except Exception:
                return None
        return browser if not getattr(browser, "_disposed", False) else None

    def _open_target(self, login=False, *, refresh_page=False):
        self._shop_action_generation += 1
        self._superseded_operation_notice = ""
        generation = self._shop_action_generation
        session = self._target()
        if session is None:
            return
        sid = session["session_id"]
        reload_browser = self._reloadable_browser(sid) if refresh_page else None
        if refresh_page and reload_browser is None:
            self.status_label.setText("该店页面状态已变化，请核对当前接待页。")
            self._update_controls()
            return
        if login:
            self._login_navigation_notice = None

        def intent_is_current():
            try:
                return (self._shop_action_generation == generation
                        and self._available() and not self._read_failed
                        and not getattr(self, "_selecting_shop_navigation", False)
                        and self._row_action_selected_sid() == sid
                        and self._shop_action_generation == generation)
            except Exception:
                return False

        def report_superseded():
            if not self._available() or self._read_failed or self._directory_error:
                return
            # The previous store may already have been paused or sent a page
            # request. Do not imply that a reentrant change cancelled it.
            self._superseded_operation_notice = (
                ("上一项操作的目标已变化；原店的刷新请求可能已执行，" if refresh_page else
                 "上一项操作的目标已变化；原店的暂停或登录请求可能已执行，") +
                "无法确认已撤回，请核对原店状态。"
            )
            self.status_label.setText(self._superseded_operation_notice)

        try:
            if not intent_is_current():
                report_superseded()
                return
            binding_keys = ("session_id", "platform", "browser_engine", "profile_dir", "cache_dir",
                            "created_at", "identity_verified", "verified_at", "shop_id", "user_id",
                            "legacy_account")
            binding = deepcopy({key: session.get(key) for key in binding_keys})
            if not intent_is_current():
                report_superseded()
                return
            if refresh_page:
                def selected_reload_current():
                    return intent_is_current() and self._reloadable_browser(sid) is reload_browser

                self.native_reception.open_session(sid, guard=selected_reload_current)
            else:
                self.native_reception.open_session(sid)
            browser = self.native_reception.browsers.get(sid)
            pages = getattr(self.native_reception, "pages", None)
            current_page = getattr(pages, "currentWidget", None)
            def target_is_current():
                try:
                    record = self.registry.get(sid)
                    return (intent_is_current()
                            and not getattr(self.native_reception, "_shop_switch_faulted", False)
                            and sid not in getattr(self.native_reception, "_deleting_sessions", set())
                            and self.native_reception.current_session_id == sid
                            and self.native_reception.browsers.get(sid) is browser
                            and browser is not None and callable(current_page)
                            and current_page() is browser and isinstance(record, dict)
                            and record.get("session_id") == sid
                            and {key: record.get(key) for key in binding_keys} == binding
                            and intent_is_current())
                except Exception:
                    return False
            if not target_is_current():
                if not intent_is_current():
                    report_superseded()
                    return
                raise RuntimeError("target_not_opened")
            if login:
                navigate = getattr(self.native_reception, "_navigate_platform", None)
                result = (navigate("login", context_guard=intent_is_current)
                          if callable(navigate) else "NOT_REQUESTED")
                if not intent_is_current():
                    report_superseded()
                    return
                if result not in {"REQUESTED", "AUTHORIZATION_UNVERIFIED"}:
                    self._set_login_navigation_notice(sid, "上次登录请求未能确认完成；请核对当前接待和平台页面状态后重试。")
                    return
                if not target_is_current():
                    self._set_login_navigation_notice(sid, "上次已请求登录，但店铺或页面状态无法确认；请重新核对目标店铺。")
                    return
                if result == "AUTHORIZATION_UNVERIFIED":
                    self.refresh_sessions()
                    self._set_login_navigation_notice(sid, "上次已请求打开登录页，但当时平台账号核验准备未完成；请进入接待查看当前登录状态。")
                    return
            elif refresh_page:
                def reload_is_current():
                    return browser is reload_browser and target_is_current() and selected_reload_current()

                if not reload_is_current():
                    if intent_is_current():
                        self.status_label.setText("所选店铺的页面或状态已变化，请核对后重试。")
                    else:
                        report_superseded()
                    return
                self.native_reception.reload_page(context_guard=reload_is_current)
                if not target_is_current():
                    report_superseded()
                    return
            self.activate_reception.emit()
            self.refresh_sessions()
        except Exception:
            if not intent_is_current():
                report_superseded()
            elif login:
                self._set_login_navigation_notice(sid, "上次未能确认打开所选店铺页面；请在平台接待页核对后重试。")
            elif refresh_page:
                self.status_label.setText("所选店铺页面刷新请求未完成，请核对当前接待页。")
            else:
                self.status_label.setText("所选店铺页面未能打开，请在平台接待页核对后重试。")

    def open_selected(self, *_):
        self._open_target()

    def reload_selected(self, *_):
        self._open_target(refresh_page=True)

    def login_selected(self, *_):
        self._open_target(login=True)

    def rename_selected(self, *_):
        if getattr(self, '_rename_in_progress', False):
            return
        self._rename_in_progress = True
        submitted = False
        try:
            revision = self._rename_selection_revision
            generation = self._shop_action_generation
            host, registry = self.native_reception, self.registry
            session = self._target()
            if session is None:
                return
            sid = session['session_id']
            binding = deepcopy(self._delete_target_identity(session))
            filters = (self.platform_filter.currentData(), self.status_filter.currentData(), self.search_edit.text())
            identity_epoch = self._focus_identity_epoch(sid)
            browser = host.browsers.get(sid)

            def current(expected_binding):
                def unchanged():
                    return (not sip.isdeleted(self) and self._available() and not self._read_failed
                            and not getattr(self, '_selecting_shop_navigation', False)
                            and sid not in getattr(host, '_deleting_sessions', ())
                            and self.native_reception is host and self.registry is registry
                            and self._rename_selection_revision == revision
                            and self._shop_action_generation == generation
                            and self._row_action_selected_sid() == sid
                            and self._focus_identity_epoch(sid) == identity_epoch
                            and (self.platform_filter.currentData(), self.status_filter.currentData(),
                                 self.search_edit.text()) == filters
                            and host.browsers.get(sid) is browser
                            and self._rename_selection_revision == revision
                            and self._shop_action_generation == generation)
                if not unchanged():
                    return False
                record = registry.get(sid)
                return isinstance(record, dict) and self._delete_target_identity(record) == expected_binding and unchanged()

            if not current(binding):
                self.status_label.setText("店铺或选择已变化，请重新核对后修改备注。")
                return
            name, accepted = QInputDialog.getText(self, "修改店铺备注", "店铺备注（最多80字）", text=session["display_name"])
            if not accepted or not name.strip():
                return
            if len(name.strip()) > 80:
                self.status_label.setText("备注未保存，请填写有效备注后重试。")
                return
            if not current(binding):
                self.status_label.setText("店铺或选择已变化，请重新核对后修改备注。")
                return
            submitted = True
            saved = registry.rename(sid, name.strip())
            expected = dict(session, display_name=name.strip())
            if (not isinstance(saved, dict) or saved.get('display_name') != name.strip()
                    or not current(self._delete_target_identity(expected))):
                self.status_label.setText("备注已提交，店铺或保存结果待核验，请重新核对。")
                return
            if browser is not None and isinstance(getattr(browser, "session", None), dict):
                browser.session["display_name"] = saved["display_name"]
            host.refresh_sessions()
            self.refresh_sessions()
        except Exception:
            if not sip.isdeleted(self):
                self.status_label.setText("备注保存结果待核验，请重新核对。" if submitted else
                                          "备注未保存，请填写有效备注后重试。")
        finally:
            self._rename_in_progress = False

    def dispose(self):
        self._disposed = True
        timer = getattr(self, '_fit_name_retry_timer', None)
        if timer is not None:
            timer.stop()
        self.refresh_timer.stop()
        self.source_refresh_timer.stop()
        self._avatar_update_timer.stop()
        self._platform_filter_refresh_timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_sessions()

    def closeEvent(self, event):
        self.dispose()
        super().closeEvent(event)
