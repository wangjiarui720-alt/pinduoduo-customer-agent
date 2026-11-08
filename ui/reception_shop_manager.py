"""Shop management for the one existing native reception host."""
from __future__ import annotations
import os
from copy import deepcopy
from html import escape
from weakref import ref

from PyQt6 import sip
from PyQt6.QtCore import Qt, QTimer, QSignalBlocker, QEvent, pyqtSignal, QSize, QPoint, QItemSelectionModel
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLayout, QScrollArea,
    QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QComboBox, QCheckBox, QWidget, QMessageBox, QApplication, QSizePolicy, QToolTip,
)
from ui.reception_visual import ReceptionSwitch


class _ScopedWidePolicySwitch(ReceptionSwitch):
    """Bind a physical press to the store row visible when it began."""

    def __init__(self, label, owner, sid, binding, box, column, identity_epoch, *, size, policy):
        super().__init__(label, size=size)
        self._owner = owner
        self._policy = policy
        self._identity = (sid, binding, box, column, identity_epoch)
        self._press_scope = None
        self._dispatch_scope = None
        self._press_pilot = None
        self._dispatch_pilot = None
        self.pressed.connect(self._capture)

    def _capture(self):
        self._press_scope = None
        self._press_pilot = os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1'
        sid = self._identity[0]
        if not self._owner._acquire_wide_policy(sid):
            return
        try:
            self._press_scope = self._owner._capture_wide_policy_scope(self, self._identity)
        finally:
            self._owner._release_wide_policy(sid)

    def nextCheckState(self):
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
        self._press_scope = None
        self._press_pilot = os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1'
        sid = self._identity[0]
        if not self._owner._acquire_wide_policy(sid):
            return
        try:
            self._press_scope = self._owner._capture_compact_policy_scope(self, self._identity)
        finally:
            self._owner._release_wide_policy(sid)

    def nextCheckState(self):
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
    QPushButton { font-size:13px; padding:0 12px; background:#4E6EF2;
                  border:1px solid #4E6EF2; border-radius:4px; color:white; }
    QPushButton:hover { background:#3A54CC; border-color:#3A54CC; }
    QPushButton:pressed { background:#304ABF; border-color:#304ABF; }
    QPushButton:focus { border:1px solid #1B45B5; }
    QPushButton:disabled { background:#F5F7FA; color:#B0B8C1; border-color:#E4E7ED; }
"""
_DANGER_ACTION_STYLE = """
    QPushButton { font-size:13px; padding:0 12px; background:white;
                  border:1px solid #F5222D; border-radius:4px; color:#F5222D; }
    QPushButton:hover { background:#FFF1F0; }
    QPushButton:pressed { background:#FFE2E1; }
    QPushButton:focus { border:1px solid #B91C27; }
    QPushButton:disabled { background:#F5F7FA; color:#B0B8C1; border-color:#E4E7ED; }
"""
_SECONDARY_ACTION_STYLE = """
    QPushButton { font-size:13px; padding:0 12px; background:#E9F2FD;
                  border:1px solid #E9F2FD; border-radius:4px; color:#263A57; }
    QPushButton:hover { background:#DCEBFC; border-color:#DCEBFC; }
    QPushButton:pressed { background:#D0E2FA; border-color:#D0E2FA; }
    QPushButton:focus { border:1px solid #315FCE; }
    QPushButton:disabled { background:#F5F7FA; color:#B0B8C1; border-color:#E4E7ED; }
"""
_ROW_ACTION_STYLE = """
    QPushButton { padding:0; border:1px solid transparent; border-radius:4px;
                  background:transparent; color:#52647D; }
    QPushButton:hover { background:#ECF5FF; color:#2864E8; }
    QPushButton:focus { border:1px solid #315FCE; }
    QPushButton:disabled { background:transparent; color:#B0B8C1; border-color:transparent; }
"""
_ROW_DELETE_ACTION_STYLE = """
    QPushButton { padding:0; border:1px solid transparent; border-radius:4px;
                  background:transparent; color:#F5222D; }
    QPushButton:hover { background:#FFF1F0; }
    QPushButton:focus { border:1px solid #B42318; }
    QPushButton:disabled { background:transparent; color:#B0B8C1; border-color:transparent; }
"""

_STATUS_PROOF_FIELDS = ('phase', 'reason', 'enabled', 'ready', 'desired', 'in_flight',
                        'dispatch_pending', 'reconnecting', 'recovery_phase', 'recovery_reason',
                        'stop_unverified', 'unverified_dispatch', 'last_reply_phase', 'last_reply_reason',
                        'preflight_phase', 'preflight_reason', 'preflight_ready')

_LOGIN_STATUS_EXPLANATION = '显示本软件的账号登录核验结果，不代表平台客服在线或自动接待正在运行。'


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
                              'RECONNECTING', 'STOP_UNVERIFIED', 'SEND_UNVERIFIED'}:
        return None
    if type(state.get('enabled')) is not bool or type(state.get('ready')) is not bool:
        return None
    result = []
    for key in _STATUS_PROOF_FIELDS:
        value = state.get(key)
        if value is not None and type(value) not in (str, bool):
            return None
        result.append(value)
    return tuple(result)


class _ElidingLabel(QLabel):
    """Show clipping explicitly while retaining the complete status in the tooltip."""
    def __init__(self, text, parent=None):
        super().__init__(parent)
        self._full_text = str(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setToolTip(self._full_text)
        self.setAccessibleName(self._full_text)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._update_text()

    def _update_text(self):
        self.setText(self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, max(0, self.width())))

    def set_full_text(self, text):
        self._full_text = str(text)
        self.setToolTip(self._full_text)
        self.setAccessibleName(self._full_text)
        self._update_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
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
            if widgets:
                layout.addStretch(1)
        self.widget().layout().invalidate()
        self.widget().updateGeometry()
        self._fit_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_height()


class ReceptionShopManagerUI(QFrame):
    activate_reception = pyqtSignal()

    def __init__(self, native_reception, parent=None):
        super().__init__(parent)
        if native_reception is None:
            raise ValueError("native_reception_required")
        self.native_reception = native_reception
        self._disposed = False
        self._read_failed = False
        self._scope_validation_depth = 0
        self._selected_session_id = ""
        self._shop_action_generation = 0
        self._row_action_scopes = []
        self._login_navigation_notice = None
        self._policy_operation_notice = None
        self._policy_uncertain_notices = []
        self._superseded_operation_notice = ""
        self._row_snapshot = None
        self._status_refresh_epoch = 0
        self._status_bindings = {}
        self._status_proofs = {}
        self._checked_sessions = set()
        self._local_ids = {}
        self._directory_error = False
        self._compact_mode = False
        self._updating_table_layout = False
        self.setObjectName("原生店铺管理")
        self.setStyleSheet("""
            QFrame#原生店铺管理 { background:#F7F9FC; color:#263A57; }
            QTableWidget { background:white; alternate-background-color:#F9FBFF; border:1px solid #E1E7EF; border-radius:8px; gridline-color:#EDF0F6; selection-background-color:#E8F0FF; selection-color:#275BDD; }
            QHeaderView::section { background:#F1F5FC; color:#52647D; border:0; border-bottom:1px solid #E1E7EF; padding:10px 4px; font-size:12px; font-weight:500; }
            QTableWidget::item { padding:0; border:0; border-bottom:1px solid #EBEEF2; }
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
            QFrame#shop-manager-filter-card {background:#F4F5F8; border-radius:8px;}
            QLabel {font-size:13px; color:#2C3E50;}
            QLineEdit, QComboBox {font-size:13px; padding:0 8px;}
            QPushButton {font-size:13px; padding:0 12px;}
        """)
        filter_layout = QVBoxLayout(self.filter_card)
        filter_layout.setContentsMargins(16, 16, 16, 16)
        filter_layout.setSpacing(0)
        self.filter_scroll = _HorizontalToolBar()
        toolbar = self.filter_scroll.row
        self._platform_label = QLabel("平台")
        toolbar.addWidget(self._platform_label)
        self.platform_filter = QComboBox()
        self.platform_filter.setFixedWidth(120)
        self.platform_filter.setMinimumHeight(32)
        self.platform_filter.setAccessibleName("平台筛选")
        self.platform_filter.addItem("全部平台", "")
        for key, spec in self.registry.platforms().items():
            self.platform_filter.addItem(spec["name"], key)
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
        self._shop_name_label = QLabel("店铺名称")
        toolbar.addWidget(self._shop_name_label)
        self.search_edit = QLineEdit()
        self.search_edit.setMinimumSize(120, 32)
        self.search_edit.setPlaceholderText("搜索店铺名称、平台或本地 ID")
        self.search_edit.setMaxLength(256)
        self.search_edit.textChanged.connect(self.refresh_sessions)
        toolbar.addWidget(self.search_edit, 1)
        toolbar.addSpacing(8)
        self._status_filter_label = QLabel("状态")
        toolbar.addWidget(self._status_filter_label)
        self.status_filter = QComboBox()
        self.status_filter.setFixedWidth(110)
        self.status_filter.setMinimumHeight(32)
        for text, key in (("全部状态", ""), ("值班中", "duty"), ("已登录", "verified"), ("未通过核验", "pending")):
            self.status_filter.addItem(text, key)
        pending_help = "未通过核验包括未登录、待核验和账号不匹配；不代表已退出平台。"
        self.status_filter.setToolTip(pending_help)
        self.status_filter.setAccessibleName("店铺状态筛选")
        self.status_filter.setAccessibleDescription(pending_help)
        self.status_filter.setItemData(self.status_filter.findData("pending"), pending_help, Qt.ItemDataRole.ToolTipRole)
        toolbar.addWidget(self.status_filter)
        self.platform_filter.currentIndexChanged.connect(self._platform_filter_changed)
        self.status_filter.currentIndexChanged.connect(self.refresh_sessions)
        self.refresh_button = QPushButton("搜索")
        self.refresh_button.setObjectName("shop-search")
        self.refresh_button.setStyleSheet(_PRIMARY_ACTION_STYLE)
        self.refresh_button.setMinimumHeight(32)
        self.refresh_button.clicked.connect(self.refresh_sessions)
        toolbar.addSpacing(8)
        toolbar.addWidget(self.refresh_button)
        self.reset_button = QPushButton("重置")
        self.reset_button.setStyleSheet(_SECONDARY_ACTION_STYLE)
        self.reset_button.setMinimumHeight(32)
        self.reset_button.clicked.connect(self.reset_filters)
        toolbar.addWidget(self.reset_button)
        filter_layout.addWidget(self.filter_scroll)
        root.addWidget(self.filter_card)
        self.batch_scroll = _HorizontalToolBar()
        batch = self.batch_scroll.row
        self.select_all_check = QCheckBox()
        self.select_all_check.setObjectName("shop-header-select-all")
        self.select_all_check.setAccessibleName("全选当前列表")
        self.select_all_check.setToolTip("全选或取消当前筛选列表中的店铺")
        self.select_all_check.setFixedSize(24, 24)
        self.select_all_check.clicked.connect(self._check_visible)
        self.add_button = QPushButton("新增")
        self.add_button.setObjectName("shop-add")
        self.add_button.clicked.connect(self._add_shop)
        batch.addWidget(self.add_button)
        self.delete_button = QPushButton("删除")
        self.delete_button.setObjectName("shop-delete")
        self.delete_button.clicked.connect(self.delete_checked)
        batch.addWidget(self.delete_button)
        batch.addStretch(1)
        self.start_all_button = QPushButton("全部接待")
        self.start_all_button.setToolTip("向所有本地店铺请求启动接待，不受当前筛选或勾选限制；具体接待状态请逐店核验。")
        self.start_all_button.clicked.connect(self._start_all)
        batch.addWidget(self.start_all_button)
        self.pause_all_button = QPushButton("全部暂停")
        self.pause_all_button.setToolTip("请求暂停当前多店接待目标及已打开页面的接待控制器，不受当前筛选或勾选限制；停止结果请逐店核验。")
        self.pause_all_button.clicked.connect(self._pause_all)
        batch.addWidget(self.pause_all_button)
        for button in (self.add_button, self.delete_button, self.start_all_button, self.pause_all_button):
            button.setMinimumHeight(34)
            button.setStyleSheet(_PRIMARY_ACTION_STYLE if button is self.add_button else
                                 _DANGER_ACTION_STYLE if button is self.delete_button else
                                 "font-size:13px; padding:0 12px;")
        root.addWidget(self.batch_scroll)
        self.table = QTableWidget(0, 8)
        self.table.setIconSize(QSize(20, 20))
        self.table.setShowGrid(False)
        from utils.runtime_path import get_resource_path
        self._platform_icons = {
            name: QIcon(str(get_resource_path(f"resources/onedesk_ref/images_{name}.png")))
            for name in ("douyin", "pinduoduo")
        }
        self.table.setHorizontalHeaderLabels(["平台", "店铺名称", "隶属客服", "自动回复", "自动回复策略", "AI自动回复", "登录状态", "操作"])
        # Name and operator are text columns; align their headers with the
        # corresponding row content as in the reference shop-management page.
        for column in (1, 2):
            self.table.horizontalHeaderItem(column).setTextAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeaderItem(6).setToolTip(_LOGIN_STATUS_EXPLANATION)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(self._wide_row_height())
        self.table.setAlternatingRowColors(False)
        # OneDesk-style light blue header
        self.table.horizontalHeader().setStyleSheet("""
            QHeaderView::section {
                background-color: #EFF6FE;
                color: #52647D;
                padding: 8px 12px;
                border: none;
                border-bottom: 1px solid #E4ECFF;
                font-weight: 500;
            }
        """)
        self.table.horizontalHeader().setFixedHeight(40)
        header = self.table.horizontalHeader()
        self.select_all_check.setParent(header.viewport())
        self.select_all_check.installEventFilter(self)
        header.viewport().installEventFilter(self)
        header.sectionResized.connect(self._position_select_all)
        header.sectionMoved.connect(self._position_select_all)
        header.geometriesChanged.connect(self._position_select_all)
        self.table.horizontalScrollBar().valueChanged.connect(self._position_select_all)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        # Stretch can shrink the name/ID/copy cell to a few pixels on small
        # windows. Preserve its usable width and let the existing table scroll.
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 200)
        # The selection checkbox remains combined with the 100px platform
        # column for now. Other widths follow the original resource grid.
        # Leave room for the dot and full “账号不匹配” status; narrower panes
        # retain the table's existing horizontal scrollbar.
        for column, width in ((0, 140), (2, 100), (3, 70), (4, 120), (5, 80), (6, 120), (7, 120)):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.itemChanged.connect(self._check_changed)
        self.table.cellDoubleClicked.connect(lambda *_: self.open_selected())
        root.addWidget(self.table, 1)
        QWidget.setTabOrder(self.pause_all_button, self.select_all_check)
        QWidget.setTabOrder(self.select_all_check, self.table)
        self.table.installEventFilter(self)
        self.table.viewport().installEventFilter(self)
        self.table.horizontalHeader().sectionResized.connect(self._fit_name_column)
        self.actions_scroll = _HorizontalToolBar()
        actions = self.actions_scroll.row
        self.open_button = QPushButton("进入接待")
        self.open_button.clicked.connect(self.open_selected)
        self.login_button = QPushButton("扫码登录")
        self.login_button.clicked.connect(self.login_selected)
        self.rename_button = QPushButton("修改备注")
        self.rename_button.clicked.connect(self.rename_selected)
        self.settings_button = QPushButton("设置")
        self.settings_button.clicked.connect(self.settings_selected)
        self.strategy_button = QPushButton("回复策略")
        self.strategy_button.clicked.connect(self.strategy_selected)
        for button in (self.open_button, self.login_button, self.rename_button, self.settings_button, self.strategy_button):
            button.setMinimumHeight(32)
            button.setStyleSheet("font-size:13px; padding:0 12px;")
            actions.addWidget(button)
        actions.addStretch(1)
        root.addWidget(self.actions_scroll)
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
        self.status_label = QLabel("AI 偏好仅为已保存设置，不代表自动回复已启用。")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(5000)
        self.refresh_timer.timeout.connect(self.refresh_sessions)
        self._platform_filter_refresh_timer = QTimer(self)
        self._platform_filter_refresh_timer.setSingleShot(True)
        self._platform_filter_refresh_timer.timeout.connect(self.refresh_sessions)
        self.refresh_sessions()
        self.refresh_timer.start()
        self.source_refresh_timer = QTimer(self)
        self.source_refresh_timer.setSingleShot(True)
        self.source_refresh_timer.setInterval(100)
        self.source_refresh_timer.timeout.connect(self.refresh_sessions)
        source = getattr(self.native_reception, "store_source", None)
        signal = getattr(source, "capability_changed", None)
        if callable(getattr(signal, "connect", None)):
            signal.connect(self._source_changed)
        self._toolbar_layout_state = None
        self._arrange_toolbars()

    def _arrange_toolbars(self):
        if not hasattr(self, '_toolbar_layout_state'):
            return
        compact_filter = self.width() < 850
        wrap_actions = self.width() < 460 and self.height() >= 650
        state = (compact_filter, wrap_actions)
        if state == getattr(self, '_toolbar_layout_state', None):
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
        self.filter_scroll.arrange(filter_rows)
        for first, second in zip(tab_order, tab_order[1:]):
            QWidget.setTabOrder(first, second)
        if wrap_actions:
            batch_rows = ([(self.add_button, 0), (self.delete_button, 0)],
                          [(self.start_all_button, 0), (self.pause_all_button, 0)])
            action_rows = ([(self.open_button, 0), (self.login_button, 0), (self.rename_button, 0)],
                           [(self.settings_button, 0), (self.strategy_button, 0)])
        else:
            batch_rows = ([(self.add_button, 0), (self.delete_button, 0),
                           (self.start_all_button, 0), (self.pause_all_button, 0)], [])
            action_rows = ([(self.open_button, 0), (self.login_button, 0), (self.rename_button, 0),
                            (self.settings_button, 0), (self.strategy_button, 0)], [])
        self.batch_scroll.arrange(batch_rows)
        self.actions_scroll.arrange(action_rows)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_toolbars()

    def _source_changed(self, _sid):
        if not self._disposed and not self.source_refresh_timer.isActive():
            self.source_refresh_timer.start()

    def eventFilter(self, watched, event):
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
        if not hasattr(self, 'table') or not hasattr(self, 'select_all_check'):
            return super().eventFilter(watched, event)
        if watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_name_column()
        if watched is self.table.horizontalHeader().viewport() and event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Paint):
            self._position_select_all()
        if watched is self.select_all_check and event.type() == QEvent.Type.FocusIn:
            header = self.table.horizontalHeader()
            if not header.viewport().rect().contains(self.select_all_check.geometry()):
                # Scroll only horizontally; selecting row 0 would also move
                # the merchant's vertically scrolled shop list to the top.
                bar = self.table.horizontalScrollBar()
                if self.table.horizontalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel:
                    bar.setValue(header.sectionPosition(0))
                else:
                    target = header.visualIndex(0)
                    bar.setValue(sum(not header.isSectionHidden(header.logicalIndex(i))
                                     for i in range(max(0, target))))
        if watched is self.select_all_check and event.type() == QEvent.Type.KeyPress:
            # Header viewports can trap Tab inside their child widget. Keep
            # this control in the same keyboard order as the surrounding UI.
            if event.key() == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.NoModifier:
                self.table.setFocus(Qt.FocusReason.TabFocusReason)
                return True
            if event.key() == Qt.Key.Key_Backtab and not (event.modifiers() &
                    (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier)):
                for control in (self.pause_all_button, self.start_all_button, self.delete_button, self.add_button):
                    if control.isEnabled() and control.isVisible():
                        control.setFocus(Qt.FocusReason.BacktabFocusReason)
                        return True
        if (watched is self.table and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Backtab
                and not (event.modifiers() & (Qt.KeyboardModifier.ControlModifier |
                                              Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier))):
            index = self.table.currentIndex()
            if (self.select_all_check.isEnabled() and not self.select_all_check.isHidden()
                    and (not index.isValid() or (index.row() == 0 and index.column() == 0))):
                self.select_all_check.setFocus(Qt.FocusReason.BacktabFocusReason)
                return True
        return super().eventFilter(watched, event)

    def _position_select_all(self, *_):
        """Keep the single selection control in its scrolling header section."""
        header = self.table.horizontalHeader()
        visible = not header.isSectionHidden(0)
        if self.select_all_check.isHidden() == visible:
            self.select_all_check.setVisible(visible)
        if visible:
            self.select_all_check.move(header.sectionViewportPosition(0) + 8,
                                       (header.viewport().height() - self.select_all_check.height()) // 2)

    def _wide_row_height(self):
        # Three lines remain visible at larger application fonts. The other
        # two lines use the existing 12px status and 18px copy controls.
        return max(76, self.fontMetrics().height() + 47)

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
                self._selected_session_id = ""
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
                        self._selected_session_id = target
                        self.table.scrollToItem(item)
                        found = True
                        break
                if self._pending_shop_navigation is not None:
                    continue
                if found:
                    return True
                self._selected_session_id = ""
                self.status_label.setText("目标店铺已移除或暂不可用，请从列表重新选择。" if target
                                          else "尚未选择当前店铺，请从列表选择。")
                return False
            self._pending_shop_navigation = None
            self._selected_session_id = ""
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
            return flags(session).get(key) is True
        # Without live account evidence a saved profile is never logged in.
        return key == "pending"

    def _selection_changed(self):
        # A selection round trip (A -> B -> A) must still retire in-flight
        # actions that started for the first A selection.
        self._shop_action_generation += 1
        self._superseded_operation_notice = ""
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
        if sid:
            self._selected_session_id = sid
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
        coordinated = available and getattr(self.native_reception, "fleet", None) is not None
        pilot_only = os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"
        self.start_all_button.setEnabled(coordinated and not pilot_only)
        start_help = ("当前仅允许单店抖音实时试运行；全部接待不可用，历史待回复和拼多多未开放。"
                      if pilot_only else
                      "向所有本地店铺请求启动接待，不受当前筛选或勾选限制；具体接待状态请逐店核验。")
        self.start_all_button.setToolTip(start_help)
        self.start_all_button.setAccessibleDescription(start_help)
        self.pause_all_button.setEnabled(base_available and getattr(self.native_reception, "fleet", None) is not None)
        visible = self._visible_sessions()
        checked = visible & self._checked_sessions
        with QSignalBlocker(self.select_all_check):
            self.select_all_check.setCheckState(
                Qt.CheckState.Checked if visible and checked == visible else
                Qt.CheckState.PartiallyChecked if checked else Qt.CheckState.Unchecked)
        self.select_all_check.setEnabled(available and bool(visible))
        can_delete = callable(getattr(self.native_reception, "delete_session", None))
        self.delete_button.setEnabled(available and can_delete and bool(checked))
        self.delete_button.setText(f"删除（{len(checked)}）" if checked else "删除")
        selected = bool(available and self._selected_sid())
        for button in (self.open_button, self.login_button, self.rename_button, self.settings_button, self.strategy_button):
            button.setEnabled(selected)
        # Row controls must follow the same read-failure guard as the toolbar.
        # Disable their containing widgets so individually disabled switches
        # and actions retain their original permissions when the guard clears.
        for row in range(self.table.rowCount()):
            for column in (1, 3, 4, 5, 7):
                widget = self.table.cellWidget(row, column)
                if widget is not None:
                    widget.setEnabled(available)
            box = self.table.cellWidget(row, 1)
            status = box.findChild(_ElidingLabel, 'wide-shop-reception-status') if box is not None else None
            if status is not None:
                item = self.table.item(row, 3)
                valid = not self._read_failed and getattr(box, '_wide_status_verified', False) and item is not None
                text = item.text() if valid else '状态待核验'
                status.set_full_text('接待：' + (text or '状态待核验'))
                status.setToolTip(status._full_text + '\n最近一次读取，状态可能变化；请以当前平台页面和接待状态为准。')

    def _visible_sessions(self):
        return {self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                for row in range(self.table.rowCount()) if self.table.item(row, 0) is not None}

    def _check_changed(self, item):
        if item.column() != 0:
            return
        sid = item.data(Qt.ItemDataRole.UserRole)
        if not self._available() or self._read_failed:
            # Do not change the saved selection while rows/filter are stale.
            with QSignalBlocker(self.table):
                item.setCheckState(Qt.CheckState.Checked if sid in self._checked_sessions
                                   else Qt.CheckState.Unchecked)
            return
        if item.checkState() == Qt.CheckState.Checked:
            self._checked_sessions.add(sid)
        else:
            self._checked_sessions.discard(sid)
        self._update_controls()

    def _check_visible(self, checked):
        if not self._available() or self._read_failed:
            visible = self._visible_sessions()
            selected = visible & self._checked_sessions
            with QSignalBlocker(self.select_all_check):
                self.select_all_check.setCheckState(
                    Qt.CheckState.Checked if visible and selected == visible else
                    Qt.CheckState.PartiallyChecked if selected else Qt.CheckState.Unchecked)
            return
        with QSignalBlocker(self.table):
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                sid = item.data(Qt.ItemDataRole.UserRole)
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                if checked:
                    self._checked_sessions.add(sid)
                else:
                    self._checked_sessions.discard(sid)
        self._update_controls()

    def delete_checked(self, *_):
        # Hidden selections are never included in a destructive operation.
        self._delete_sessions(self._visible_sessions() & self._checked_sessions)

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
            targets = [session for sid in sorted(set(session_ids))
                       if (session := self.registry.get(sid)) is not None]
        except Exception:
            self.status_label.setText("无法核对待删除店铺，请刷新后重试。")
            return
        if not targets:
            return
        names = "\n".join(f"• {s.get('platform_name') or s['platform']} · {s['display_name']}\n  记录 {s['session_id']}" for s in targets)
        answer = _confirm_delete(self, "删除店铺", f"确定删除以下 {len(targets)} 个店铺？\n\n{names}\n\n将停止这些店铺的接待并清理本机登录绑定。知识库和 AI 配置保留。发送结果或接待停止状态未确认时，删除可能暂时无法完成；请先核对平台状态。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if (answer != QMessageBox.StandardButton.Yes or not self._available() or self._read_failed
                or (guard is not None and not guard())):
            return
        requested = []
        skipped = 0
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
                delete(sid)
                requested.append(sid)
        except Exception:
            self.status_label.setText("部分店铺未完成删除，请核对接待状态后重试。")
            self._checked_sessions.difference_update(requested)
            self._row_snapshot = None
            return
        self._checked_sessions.difference_update(requested)
        self._row_snapshot = None
        self.refresh_sessions()
        notice = f"已提交 {len(requested)} 个店铺的删除请求；仍在列表中的店铺尚未完成停止或发送结果核验。"
        if skipped:
            notice += f" {skipped} 个店铺身份或状态已变化，请重新核对后操作。"
        self.status_label.setText(notice)

    def _row_reception_text(self, sid, status):
        """Use the existing reception and receive-warning formatting for a snapshot."""
        host = self.native_reception
        preference = host._fleet_store_text(status)
        display = getattr(host, "_receive_display_text", None)
        if not callable(display):
            return preference
        preserve = host._preserve_delivery_status(status)
        phase, reason = status.get("phase"), status.get("reason")
        inflight = status.get("in_flight") is True
        recovery = (phase in {"BLOCKED", "PAUSED"} and status.get("recovery_phase") == "BLOCKED"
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
        return display(sid, preference, preserve=preserve or inflight or blocker or recovery)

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
                return "已提交操作结果待核验，请核对平台"
            return ("本店控制器已启用；接待状态待核验" if armed
                    else "本店控制器未启用；接待状态待核验")
        except Exception:
            return unknown

    def _row(self, session):
        sid = session["session_id"]
        host = self.native_reception
        state = getattr(host, "page_states", {}).get(sid, ("", ""))[0]
        browser = getattr(host, "browsers", {}).get(sid)
        route = getattr(browser, "current_route_kind", "")
        page = {"loading": "加载中", "error": "页面异常", "ready": "页面已加载"}.get(state, "未打开")
        if state == "ready":
            page = {"login": "登录页面", "merchant": "店铺后台", "chat_url": "接待页面"}.get(route, page)
        if sid == getattr(host, "current_session_id", "") and browser is not None:
            page = "当前接待 · " + page
        account = getattr(host, "account_states", {}).get(sid)
        verification = {"verified": "当前账号已核验", "mismatch": "账号不匹配 · 请核对接待状态",
                        "unverified": "当前账号待核验"}.get(account)
        if verification is None:
            verification = "已有绑定 · 待页面核验" if session.get("identity_verified") is True else "尚未核验"
        preference = "开启（偏好）" if session.get("ai_enabled") is True else "关闭（偏好）"
        fleet = getattr(host, "fleet", None)
        desired = False
        proof = None
        if fleet is not None:
            status = fleet.store_metadata(sid)
            proof = _reception_status_proof(status)
            # The switch represents the requested state, which may change
            # without changing the displayed blocking/status message.
            desired = status.get("desired", status.get("enabled")) is True
            preference = self._row_reception_text(sid, status)
        account_status = self._account_status(session)
        if account == "verified" and account_status != "已登录":
            verification = "历史状态：当前账号已核验（页面待核验）"
        elif (session.get("platform") == "pinduoduo" and account_status == "已登录"
                and (account != "verified" or state != "ready" or route != "chat_url")):
            # Native flags have verified the full backend-to-embedded binding.
            verification = "原消息引擎账号已核验"
        ai = "开启（偏好）" if session.get("ai_enabled") is True else "关闭（偏好）"
        return (sid, str(session.get("platform_name") or session.get("platform") or ""),
                str(session.get("display_name") or "") + (f"\n本地ID：{self._local_ids[sid]}" if sid in self._local_ids else ""), str(session.get("user_id") or "尚未核验"),
                preference if fleet is not None else self._controller_reception_text(session), "查看回复策略", ai,
                page + " · " + verification + " · " + account_status, "双击进入接待", desired, proof)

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
        self.native_reception.strategy_session_id = session["session_id"]
        self.native_reception.tool_requested.emit("shop_strategy")

    def _copy_local_id(self, sid, local_id):
        if not self._available() or self._read_failed:
            return
        try:
            from core.reception_shop_directory import ReceptionShopDirectory
            session = ReceptionShopDirectory(self.registry).resolve(local_id)
            if session["session_id"] != sid:
                raise ValueError("店铺记录已变化")
            QApplication.clipboard().setText(str(local_id))
            self.status_label.setText(f"已复制本地店铺 ID：{local_id}。可在回复规则中定位该店铺；这不是平台店铺 ID。")
        except Exception:
            self.status_label.setText("本地 ID 未复制：店铺已移除或编号异常，请刷新后检查。")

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
            self.refresh_sessions()
            return
        try:
            original_binding = deepcopy(self._delete_target_identity(session))
            original_name = str(session.get('display_name') or '名称待核验')
        except Exception:
            self._set_policy_operation_notice(sid, '店铺记录暂无法核对；请检查店铺状态后重试。')
            return
        if guard is not None and not guard():
            self._row_snapshot = None
            self.refresh_sessions()
            return
        host = self.native_reception
        if sid in getattr(host, "_deleting_sessions", set()):
            self.refresh_sessions()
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
            self.refresh_sessions()
            return
        if policy == "auto" and enabled and expected_pilot is not None and expected_pilot != (os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"):
            self._reject_pilot_policy_change(sid)
            self._row_snapshot = None
            self.refresh_sessions()
            return
        if policy == "auto" and enabled and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
            self._reject_pilot_policy_start(sid)
            self._row_snapshot = None
            self.refresh_sessions()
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
            self.refresh_sessions()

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
                or not all(type(part) is str and bool(part.strip()) for part in expected)
                or self._compact_binding(session) != expected or proof is None
                or _reception_status_proof(state) != proof):
            return False
        try:
            if self._wide_account_conflict(sid) or self._account_status(session) != "已登录":
                return False
            current_text = self._row_reception_text(sid, state)
            latest = self.registry.get(sid)
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == sid:
                    text_item = self.table.item(row, 3)
                    return (isinstance(latest, dict) and self._compact_binding(latest) == expected
                            and not self._wide_account_conflict(sid)
                            and self._account_status(latest) == "已登录"
                            and not self._wide_account_conflict(sid)
                            and text_item is not None and type(current_text) is str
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

    def _capture_wide_policy_scope(self, button, identity):
        try:
            scope = (identity, self._shop_action_generation,
                     self._selected_sid(), getattr(self.native_reception, 'current_session_id', None),
                     getattr(self.native_reception, 'fleet', None), button.isChecked(),
                     (self.platform_filter.currentData(), self.status_filter.currentData(), self.search_edit.text()))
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
            with QSignalBlocker(switch):
                switch.setChecked(not checked)
            self._reject_wide_policy(sid)
            return
        self._change_policy(sid, policy, checked, guard=lambda: self._wide_policy_target_current(scope),
                            expected_pilot=switch._dispatch_pilot)

    def _row_controls(self, row, sid):
        epoch = self._status_refresh_epoch
        if not self._status_refresh_current(epoch) or not self._row_is_current(row, sid):
            return
        session = self.registry.get(sid)
        if (not self._status_refresh_current(epoch)
                or not self._row_is_current(row, sid)):
            return
        if session is None:
            # A store may disappear between the list read and control binding.
            # Keep the remaining snapshot readable; do not bind stale actions.
            for column in (1, 3, 4, 5, 6, 7):
                self.table.removeCellWidget(row, column)
                if (not self._status_refresh_current(epoch)
                        or not self._row_is_current(row, sid)):
                    return
            return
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
        platform_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        # Preserve searchable/accessibility text without painting it underneath
        # the embedded controls, whose backgrounds can be transparent.
        for column in (1, 3, 4, 5, 6, 7):
            self.table.item(row, column).setForeground(QColor(Qt.GlobalColor.transparent))
        name_box = QWidget()
        name_layout = QVBoxLayout(name_box)
        name_layout.setContentsMargins(10, 6, 10, 6)
        name_layout.setSpacing(2)
        name = QLabel(session["display_name"])
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setToolTip(_platform_tooltip(session["display_name"]))
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        name_layout.addWidget(name)
        local_id = self._local_ids.get(sid)
        number_row = QHBoxLayout()
        number_row.setSpacing(6)
        if local_id is not None:
            number_label = QLabel(f"本地ID：{local_id}")
            number_label.setStyleSheet("font-size:12px;color:#7F8C8D")
            number_row.addWidget(number_label)
            copy = QPushButton("复制")
            copy.setAccessibleName("复制本地店铺ID")
            copy.setToolTip("复制本机店铺编号，用于回复规则中的本地 ID 定位；不是平台店铺 ID，也不是 OneDesk 的原编号。")
            copy.setStyleSheet("QPushButton {font-size:11px; min-height:18px; padding:0 4px; border:0; color:#4E6EF2; background:transparent;}")
            copy.clicked.connect(lambda _=False, sid=sid, number=local_id: self._copy_local_id(sid, number))
            number_row.addWidget(copy)
        status = _ElidingLabel('接待：状态待核验')
        status.setObjectName('wide-shop-reception-status')
        status.setStyleSheet('font-size:12px;color:#52647D;')
        if local_id is not None:
            name_layout.addLayout(number_row)
        name_layout.addWidget(status)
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
            check.setToolTip(tip or self.table.item(row, col).text())
            check.setEnabled(callable(getattr(fleet, "set_ai_enabled" if policy == "ai" else "set_enabled", None)))
            check.toggled.connect(lambda value, sid=sid, policy=policy, check=check: self._wide_policy(sid, policy, value, check))
            switch_layout = QHBoxLayout(box)
            switch_layout.setContentsMargins(8, 0, 8, 0)
            switch_layout.addWidget(check, 0, Qt.AlignmentFlag.AlignCenter)
            self.table.setCellWidget(row, col, box)
            if (not self._status_refresh_current(epoch)
                    or not self._row_is_current(row, sid)):
                return
        # This is a navigation entry, not evidence of a saved strategy.
        strategy = QPushButton("查看策略")
        strategy.setCursor(Qt.CursorShape.PointingHandCursor)
        strategy.setStyleSheet(_ROW_ACTION_STYLE + "\nQPushButton { font-size:12px; }")
        strategy.setMaximumWidth(80)
        strategy.setMinimumHeight(28)
        strategy.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        strategy.setToolTip("进入策略设置查看；此入口不表示店铺已配置或未配置策略。")
        identity = str(session.get("display_name") or "店铺")
        if local_id is not None:
            identity += f"（本地店铺 ID：{local_id}）"
        strategy.setAccessibleName(f"查看策略：{identity}；配置状态未核验")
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
        if account_status not in {"已登录", "未登录", "待核验", "账号不匹配"}:
            account_status = "待核验"
        is_online = account_status == "已登录"
        status_box = QWidget()
        status_layout = QHBoxLayout(status_box)
        status_layout.setContentsMargins(8, 0, 8, 0)
        status_layout.setSpacing(6)
        dot = QLabel("●")
        dot_color = "#52C41A" if is_online else "#D58A27" if account_status in {"待核验", "账号不匹配"} else "#BFBFBF"
        dot.setStyleSheet(f"color: {dot_color}; font-size: 12px;")
        status_text = QLabel(account_status)
        details = self.table.item(row, 6).text()
        status_box.setAccessibleName(details)
        status_box.setAccessibleDescription(_LOGIN_STATUS_EXPLANATION)
        status_box.setToolTip(details + '\n' + _LOGIN_STATUS_EXPLANATION)
        status_text.setAccessibleName(details)
        status_text.setAccessibleDescription(_LOGIN_STATUS_EXPLANATION)
        status_text.setToolTip(details + '\n' + _LOGIN_STATUS_EXPLANATION)
        status_text.setStyleSheet("font-size: 13px; color: #333333;" if is_online else "font-size: 13px; color: #999999;")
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
        self._build_compact_row(row, name_box, name_layout, session, state, account_status)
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
            with QSignalBlocker(switch):
                switch.setChecked(not checked)
            self._reject_wide_policy(sid)
            return
        self._change_policy(sid, policy, checked, guard=lambda: self._compact_policy_target_current(scope),
                            expected_pilot=switch._dispatch_pilot)

    def _build_compact_row(self, row, name_box, name_layout, session, state, account_status):
        """Mirror existing row controls while keeping the original table model."""
        from ui.reception_visual import ReceptionSwitch
        sid = session['session_id']
        binding = self._compact_binding(session)
        panel = QWidget()
        panel.setObjectName('compact-shop-actions')
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(1)
        # Use the existing snapshot's display text, never derive reception
        # readiness from the saved AI preference.
        state_text = self.table.item(row, 3).text()
        details = f"接待：{state_text or '状态待核验'} · 账号：{account_status}"
        status = _ElidingLabel(f"接待：{state_text or '状态待核验'}")
        status.setObjectName('compact-shop-status')
        status.setToolTip(details)
        status.setStyleSheet('font-size:12px; color:#52647D;')
        panel_layout.addWidget(status)
        account = _ElidingLabel(f"账号：{account_status}")
        account.setObjectName('compact-shop-account')
        account.setToolTip(details + '\n' + _LOGIN_STATUS_EXPLANATION)
        account.setAccessibleDescription(_LOGIN_STATUS_EXPLANATION)
        account.setStyleSheet('font-size:12px; color:#52647D;')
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
            switch.setChecked(checked)
            tip = self._pilot_policy_tip(checked) if policy == 'auto' else None
            switch.setToolTip(tip or ('开关表示接待请求，实际状态请查看本行状态。' if policy == 'auto'
                              else '仅为已保存的 AI 偏好，不表示自动回复已运行。'))
            switch.setEnabled(callable(getattr(fleet, 'set_ai_enabled' if policy == 'ai' else 'set_enabled', None)))
            switch.toggled.connect(lambda value, sid=sid, binding=binding, box=name_box, policy=policy, switch=switch:
                                   self._compact_policy(sid, binding, box, policy, value, switch))
            switches.addWidget(switch)
        switches.addStretch(1)
        actions = toolbar.second_row
        actions.setSpacing(2)
        identity = str(session.get('display_name') or '店铺')
        local_id = self._local_ids.get(sid)
        if local_id is not None:
            identity += f'（本地店铺 ID：{local_id}）'
        for text, key in (("查看策略", "strategy"), ("设置", "settings"), ("删除", "delete")):
            button = QPushButton(text)
            button.setObjectName(f'compact-shop-{key}')
            button.installEventFilter(toolbar)
            button.setMinimumHeight(26)
            button.setStyleSheet(_ROW_DELETE_ACTION_STYLE if key == 'delete' else _ROW_ACTION_STYLE)
            button.setAccessibleName(f'{text}店铺：{identity}')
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

    def _start_all(self):
        if not self._available() or self._read_failed:
            return
        if os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
            self.status_label.setText("当前仅允许单店抖音实时试运行；全部接待不可用，历史待回复和拼多多未开放。")
            return
        fleet = getattr(self.native_reception, "fleet", None)
        if fleet is not None:
            getattr(self.native_reception, "start_native_auto", fleet.start)()
            self.refresh_sessions()

    def _pause_all(self):
        fleet = getattr(self.native_reception, "fleet", None)
        if self._host_available() and fleet is not None:
            getattr(self.native_reception, "pause_native_auto", fleet.pause)()
            self.refresh_sessions()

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
                choices.append((key, spec['name']))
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
        selected = self._selected_sid() or self._selected_session_id
        vertical = self.table.verticalScrollBar().value()
        horizontal = self.table.horizontalScrollBar().value()
        was_read_failed = self._read_failed
        rebuilt = False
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
            query = self.search_edit.text().strip().casefold()
            platform = self.platform_filter.currentData()
            if type(platform) is not str:
                self._invalidate_platform_scope()
                self.status_label.setText('平台筛选选项异常，请主动选择有效选项并刷新。')
                return
            visible_sessions = [session for session in sessions
                                if (not platform or session.get("platform") == platform)
                                and self._matches_status(session)
                                and (not query or query in str(session.get("display_name", "")).casefold()
                                or query in str(session.get("platform_name", session.get("platform", ""))).casefold()
                                or query == str(self._local_ids.get(session["session_id"], "")))]
            bindings = {session['session_id']: self._compact_binding(session) for session in visible_sessions}
            rows = [self._row(session) for session in visible_sessions]
            if self._platform_registry_changed(registry, epoch):
                return
            snapshot = (tuple(rows), tuple(bindings.items()))
            if snapshot != self._row_snapshot:
                scope_before_park = (self.platform_filter.currentData(), self.status_filter.currentData(),
                                     self.search_edit.text(), self._compact_mode,
                                     self._shop_action_generation,
                                     getattr(self.native_reception, 'current_session_id', None))
                focus_guard[0] = self._park_rebuilt_row_focus(visible_sessions, epoch)
                # Focus handlers can scroll or reenter during parking. Preserve
                # the latest scroll position and abandon an obsolete rebuild.
                vertical = self.table.verticalScrollBar().value()
                horizontal = self.table.horizontalScrollBar().value()
                if not self._status_refresh_current(epoch):
                    return
                if scope_before_park != (self.platform_filter.currentData(), self.status_filter.currentData(),
                                         self.search_edit.text(), self._compact_mode,
                                         self._shop_action_generation,
                                         getattr(self.native_reception, 'current_session_id', None)):
                    QTimer.singleShot(0, self.refresh_sessions)
                    return
                self._status_bindings = bindings
                self._status_proofs = {row[0]: row[-1] for row in rows}
                self.table.blockSignals(True)
                try:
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
                                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                                item.setCheckState(Qt.CheckState.Checked if row[0] in self._checked_sessions else Qt.CheckState.Unchecked)
                            self.table.setItem(row_index, column, item)
                        self._row_controls(row_index, row[0])
                        if self._platform_registry_changed(registry, epoch):
                            return
                        if row[0] == selected:
                            self.table.selectRow(row_index)
                    self._row_snapshot = snapshot
                    self.table.doItemsLayout()
                    self.table.verticalScrollBar().setValue(vertical)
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
            self._read_failed = False
            self.status_label.setText(f"共 {len(sessions)} 个店铺，当前显示 {len(rows)} 个。AI 偏好不代表自动回复已启用。")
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
                    source_text = (f"已确认消息源就绪 {source} 店（未核验不计入）" if source_valid
                                   else "消息源状态待核验")
                    ready_text = f"接待状态就绪 {ready} 店" if valid_total else "接待状态待核验"
                    preparing_text = f"准备中 {preparing} 店" if valid_total else "准备状态待核验"
                    self.status_label.setText(f"共 {len(sessions)} 个店铺 · {ready_text} · "
                        f"{source_text} · {preparing_text}。就绪不代表消息接收或回复送达。")
                except Exception:
                    if not self._status_refresh_current(epoch):
                        return
                    # Preserve the existing conservative disable behavior;
                    # distinguish summary failure from a failed store read.
                    self._read_failed = True
                    self.status_label.setText("接待状态读取失败，已保留店铺列表，请刷新重试。")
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
        except Exception:
            if not self._status_refresh_current(epoch):
                return
            self._read_failed = True
            # A failure can occur after some rows were already replaced. The
            # old snapshot no longer describes the table; force a complete
            # rebuild when the data source recovers.
            self._row_snapshot = None
            self.status_label.setText("店铺列表读取失败，显示可能不完整，操作已禁用，请刷新重试。")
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
            # Prune only after the entire registry snapshot and filter update
            # succeeded; an abandoned old snapshot must not alter selection.
            self._checked_sessions.intersection_update(s["session_id"] for s in sessions)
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
        return self._status_refresh_current(epoch) and not self._read_failed

    def _target(self):
        if (not self._available() or self._read_failed
                or getattr(self, "_selecting_shop_navigation", False)):
            return None
        generation = getattr(self, "_shop_action_generation", 0)
        sid = self._selected_sid()
        if generation != getattr(self, "_shop_action_generation", 0):
            return None
        try:
            session = self.registry.get(sid) if sid else None
        except Exception:
            session = None
        # Registry access can synchronously reenter selection.  Do not return
        # the old shop or put its error on a newer selection, including an
        # A -> B -> A round trip that leaves the same ID selected.
        if (not self._available() or self._read_failed
                or getattr(self, "_selecting_shop_navigation", False)):
            return None
        selected_sid = self._selected_sid()
        if (generation != getattr(self, "_shop_action_generation", 0)
                or selected_sid != sid):
            return None
        if not session:
            self.status_label.setText("请先选择一个仍存在的店铺。")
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

    def _open_target(self, login=False):
        self._shop_action_generation += 1
        self._superseded_operation_notice = ""
        generation = self._shop_action_generation
        session = self._target()
        if session is None:
            return
        sid = session["session_id"]
        if login:
            self._login_navigation_notice = None

        def intent_is_current():
            try:
                return (self._shop_action_generation == generation
                        and self._available() and not self._read_failed
                        and not getattr(self, "_selecting_shop_navigation", False)
                        and self._selected_sid() == sid
                        and self._shop_action_generation == generation)
            except Exception:
                return False

        def report_superseded():
            if not self._available() or self._read_failed or self._directory_error:
                return
            # The previous store may already have been paused or sent a page
            # request. Do not imply that a reentrant change cancelled it.
            self._superseded_operation_notice = (
                "上一项操作的目标已变化；原店的暂停或登录请求可能已执行，"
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
            self.activate_reception.emit()
            self.refresh_sessions()
        except Exception:
            if not intent_is_current():
                report_superseded()
            elif login:
                self._set_login_navigation_notice(sid, "上次未能确认打开所选店铺页面；请在平台接待页核对后重试。")
            else:
                self.status_label.setText("所选店铺页面未能打开，请在平台接待页核对后重试。")

    def open_selected(self, *_):
        self._open_target()

    def login_selected(self, *_):
        self._open_target(login=True)

    def rename_selected(self, *_):
        session = self._target()
        if session is None:
            return
        name, accepted = QInputDialog.getText(self, "修改店铺备注", "店铺备注（最多80字）", text=session["display_name"])
        if not accepted:
            return
        try:
            saved = self.registry.rename(session["session_id"], name.strip())
            browser = self.native_reception.browsers.get(session["session_id"])
            if browser is not None and isinstance(getattr(browser, "session", None), dict):
                browser.session["display_name"] = saved["display_name"]
            self.native_reception.refresh_sessions()
            self.refresh_sessions()
        except Exception:
            self.status_label.setText("备注未保存，请填写有效备注后重试。")

    def dispose(self):
        self._disposed = True
        timer = getattr(self, '_fit_name_retry_timer', None)
        if timer is not None:
            timer.stop()
        self.refresh_timer.stop()
        self.source_refresh_timer.stop()
        self._platform_filter_refresh_timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_sessions()

    def closeEvent(self, event):
        self.dispose()
        super().closeEvent(event)
