"""Multi-shop shell around actual platform reception pages."""
import time
import os
from hashlib import sha256
from html import escape
from PyQt6.QtCore import (QElapsedTimer, QEvent, Qt, QTimer, QLockFile, QSize, QPoint, QPointF, QRect, QRectF, QSettings, QBuffer, QFile, QSaveFile, QIODevice, QAbstractListModel, QModelIndex,
    QSignalBlocker, pyqtSignal)
from PyQt6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QFontMetrics, QPen, QContextMenuEvent, QImageReader
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QVBoxLayout, QBoxLayout, QLabel, QWidget,
    QSplitter, QStackedWidget, QListWidget, QListWidgetItem, QListView, QLineEdit, QPushButton,
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QPlainTextEdit, QInputDialog, QTabBar, QSizePolicy,
    QMenu, QStyle, QStyleOptionTab, QStyleOptionComboBox, QStyleOptionButton, QStylePainter, QWidgetAction, QScrollArea, QCheckBox, QGridLayout, QToolButton, QMessageBox, QLayout)
from core.embedded_sessions import EmbeddedSessionRegistry, DEFAULT_PATH as EMBEDDED_SESSION_PATH
from core.platform_catalog import PlatformCatalog
from core.reception_store_dispatch import (PDD_CONSULTATION_REVIEW_REASON, PDD_ORDER_CONFIRMATION_REVIEW_REASON,
    PDD_SILENT_RECOMMENDATION_REVIEW_REASON)
from ui.reception_login_state import has_confirmed_login_expiry
from ui.reception_workers import CancellableReceptionThread
from ui.reception_page_stack import ReceptionPageStack
from ui.reception_status_reporter import count_requested_reception_stores, reception_preparing_detail


_FLEET_START_HELP = ("向所有已添加的本地店铺请求接待，不受当前筛选限制；"
                     "各店是否启动请逐店核验，JVE 仅提供建议。")
_FLEET_PILOT_START_HELP = ("当前仅允许所选抖音店实时试运行，全部接待不可用；"
                           "历史待回复和拼多多未开放。")
_FLEET_PAUSE_HELP = ("请求暂停当前多店接待及已打开页面的接待控制器，不受当前筛选限制；"
                     "停止结果请逐店核验。")
_SHOP_LIST_COALESCE_MS = 1_000
_SHOP_LIST_REFRESH_SPACING_MS = 2_500
_AVATAR_IMAGE_REFRESH_SECONDS = 600


def _verified_avatar_store_key(platform, session_id, shop_id, user_id):
    parts = (session_id, shop_id, user_id)
    digest = sha256("".join(f"{len(part)}:{part}" for part in parts).encode("utf-8")).hexdigest()
    return f"{platform}:{digest}"
_AVATAR_IMAGE_RETRY_SECONDS = 120
_AVATAR_IMAGE_REFRESH_MAX_INFLIGHT = 2
_SIDEBAR_AVATAR_BASE_ROLE = int(Qt.ItemDataRole.UserRole) + 51
_ACCOUNT_PROBE_PERIOD_MS = 30_000
_ACCOUNT_PROBE_SPREAD_MS = 10_000
_ACCOUNT_PROBE_TIMEOUT_MS = 8_000
_PRODUCTION_ACCOUNT_PROBE_TIMEOUT_MS = 30_000
_DOUYIN_START_IDENTITY_RECHECK_MS = 4_000
_PERIODIC_ACCOUNT_PROBE_MAX_PENDING = 2
_PERIODIC_ACCOUNT_PROBE_RETRY_MS = 250
_PERIODIC_ACCOUNT_POLL_MAX_AGE_SECONDS = 3.0


def _account_probe_read_timeout_ms(host, sid, page, platform):
    """Bound a real production read; custom transports and pilots keep 8s."""
    try:
        if platform not in {"douyin", "pinduoduo"} or NativeReceptionUI._strict_account_probe(host, sid):
            return _ACCOUNT_PROBE_TIMEOUT_MS
        from PyQt6.QtWebEngineCore import QWebEnginePage
        from ui.reception_auto_reply import OwnedPageTransport
        transport = getattr(getattr(host, "auto_controller", None), "transport", None)
        if (isinstance(page, QWebEnginePage) and type(transport) is OwnedPageTransport
                and transport._sdk_preflight_read_budget() == 30.0):
            return _PRODUCTION_ACCOUNT_PROBE_TIMEOUT_MS
    except Exception:
        pass
    return _ACCOUNT_PROBE_TIMEOUT_MS

def _shop_avatar_cache_key(platform, url):
    if not url:
        return ''
    return (('pdd:' if platform == 'pinduoduo' else 'douyin:' if platform == 'douyin' else '') + url)

def _avatar_retry_delay(failures):
    """Back off repeated image failures; only a visible verified card retries."""
    delays = (30, 120, 600, 1800)
    return delays[min(max(failures, 1) - 1, len(delays) - 1)]


def _with_ai_preference_notice(text, session, running):
    """Show only the stored AI preference; never infer a rule or delivery."""
    if not running or type(session) is not dict:
        return text
    value = session.get('ai_enabled')
    if value is False:
        return text + ' · AI 生成偏好关闭，规则与发送状态需另行核对'
    if value is not True:
        return text + ' · AI 生成偏好待核验'
    return text

def _mark_shop_avatar_dirty(host, *, sid=None, key=None):
    for name, value in (('_avatar_dirty_sids', sid), ('_avatar_dirty_keys', key)):
        dirty = getattr(host, name, None)
        if isinstance(dirty, set) and isinstance(value, str) and value:
            dirty.add(value)
    host._avatar_dirty_retry_used = False
    schedule = getattr(host, '_schedule_refresh', None)
    if callable(schedule):
        schedule()


def _set_sidebar_avatar_accessibility(item, pixmap):
    """Describe the displayed image without exposing its URL or identity."""
    base = item.data(_SIDEBAR_AVATAR_BASE_ROLE)
    if not isinstance(base, str):
        base = item.data(Qt.ItemDataRole.AccessibleTextRole)
        base = base if isinstance(base, str) else ''
        item.setData(_SIDEBAR_AVATAR_BASE_ROLE, base)
    loaded = pixmap is not None and not pixmap.isNull()
    suffix = '头像图片已载入' if loaded else '头像占位'
    text = f'{base} · {suffix}' if base else suffix
    item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
    item.setToolTip(_literal_tooltip(text))


_PENDING_DETAIL_UNKNOWN = "扫描详情暂未核验，请检查平台待回复。"
_PAGE_PROBE_GUIDANCE = ("只读检查当前页面的消息容器、输入框和发送按钮等结构线索；"
                        "检测结果不证明实时消息接收、发送或买家送达，仍需平台实际验收。")


def _literal_tooltip(text):
    """Show names literally even when Qt detects rich text in a tooltip."""
    return '<qt>' + escape(str(text), quote=True).replace('\n', '<br>') + '</qt>'


def _confirm_shop_delete(parent, text):
    """Confirm the exact local store without interpreting its name as HTML."""
    dialog = QMessageBox(parent)
    dialog.setIcon(QMessageBox.Icon.Question)
    dialog.setWindowTitle("删除店铺")
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(text)
    dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
    dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
    dialog.setEscapeButton(QMessageBox.StandardButton.Cancel)
    return dialog.exec()


_PENDING_DETAIL_REASONS = {
    "conversation_unverified": "会话信息未核实",
    "latest_unverified": "最新消息未核实",
    "unsupported_type": "消息类型暂不支持",
    "message_unverified": "消息身份未核实",
    "history_unverified": "历史消息未核实",
    "history_limit": "历史读取范围受限",
    "message_ambiguous": "消息关联不明确",
    "system_tail_unverified": "系统提示后的消息状态未核实",
}
_PENDING_DETAIL_SKIP_KEYS = frozenset(_PENDING_DETAIL_REASONS) | {"inactive", "not_buyer"}
_PDD_LOGO_CACHE_SECONDS = 60.0
_PDD_LOGO_ERROR_RETRY_SECONDS = 15.0


class _ReceptionStatusScrollArea(QScrollArea):
    """Allow keyboard users to reach the start or end of the complete status."""

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if event.key() == Qt.Key.Key_Home:
                self.verticalScrollBar().setValue(self.verticalScrollBar().minimum())
                event.accept()
                return
            if event.key() == Qt.Key.Key_End:
                self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
                event.accept()
                return
        super().keyPressEvent(event)


def _shop_card_menu_icon(name):
    """Use the reference glyph when available; actions stay usable without it."""
    if name not in {"shop", "setup", "ai", "strategy", "refresh", "user", "delete-danger"}:
        return QIcon()
    try:
        from utils.runtime_path import get_resource_path
        image = QPixmap(str(get_resource_path(f"resources/onedesk_ref/images_icons_{name}.png")))
        return QIcon(image) if not image.isNull() else QIcon()
    except Exception:
        return QIcon()


def _sidebar_scan_clue_count(store):
    """Count only a structurally valid scan snapshot; None means unknown."""
    if not isinstance(store, (dict, MappingProxyType)):
        return None
    pending = store.get("pending_replies")
    if (not isinstance(pending, (dict, MappingProxyType))
            or type(pending.get("phase")) is not str
            or pending.get("phase") not in {"READY", "PARTIAL"}):
        return None
    candidates = pending.get("candidate_count")
    watchdog = pending.get("watchdog")
    if (type(candidates) is not int or candidates < 0 or type(watchdog) is not list
            or any(type(row) is not dict for row in watchdog)):
        return None
    return candidates + len(watchdog)


_PENDING_PROGRESS_TEXT = {
    "READING": "正在扫描已加载会话",
    "WAIT": "等待下一轮待回复扫描",
    "OFF": "待回复扫描未开启",
}


def _pending_scan_detail(store):
    """Format a single validated loaded batch; never infer platform backlog."""
    from ui.reception_pending import (PENDING_ADMISSION_BLOCKERS, PENDING_MESSAGE_EVIDENCE_REASONS,
                                      PENDING_READ_DIAGNOSTICS, pending_submission_summary)

    if type(store) is not dict or store.get("enabled") is not True or store.get("ready") is not True:
        return _PENDING_DETAIL_UNKNOWN
    pending = store.get("pending_replies")
    if (type(pending) is not dict or type(pending.get("phase")) is not str
            or pending.get("phase") not in {"READY", "PARTIAL"}):
        return _PENDING_DETAIL_UNKNOWN
    scanned = pending.get("scanned_count")
    candidate = pending.get("candidate_count")
    read_count = pending.get("read_count")
    total = pending.get("total_count")
    submission = pending_submission_summary(pending)
    skipped = pending.get("skipped")
    codes = pending.get("diagnostics")
    if (type(scanned) is not int or not 0 <= scanned <= 32
            or type(candidate) is not int or not 0 <= candidate <= scanned
            or type(read_count) is not int or read_count < 1
            or type(total) is not int or not scanned <= total <= 1000000
            or submission is None
            or type(skipped) is not dict or set(skipped) != _PENDING_DETAIL_SKIP_KEYS
            or any(type(v) is not int or not 0 <= v <= 32 for v in skipped.values())
            or sum(skipped.values()) + candidate > scanned
            or type(codes) is not list or len(codes) > len(PENDING_READ_DIAGNOSTICS)
            or any(type(code) is not str or code not in PENDING_READ_DIAGNOSTICS for code in codes)):
        return _PENDING_DETAIL_UNKNOWN
    incomplete = bool(codes or any(skipped[key] for key in _PENDING_DETAIL_REASONS))
    if (pending["phase"] == "PARTIAL") != incomplete:
        return _PENDING_DETAIL_UNKNOWN
    submitted, blocked, blockers = submission
    lines = ["最近一次已加载批次，非平台全部；状态可能变化。",
             f"本批扫描 {scanned} 个会话，买家候选 {candidate} 个。"]
    if scanned < total:
        lines.append(f"当前页面缓存 {total} 个会话，其中 {total - scanned} 个未纳入本批。")
    lines.append(f"本批尝试入队 {submitted} 条，受阻 {blocked} 条（不含去重）。")
    if submitted > candidate:
        lines.append(f"另有 {submitted - candidate} 条来自卡片尾或客服尾。")
    lines.extend(f"{label}：{blockers[key]} 条。"
                 for key, label in PENDING_ADMISSION_BLOCKERS.items() if key in blockers)
    queued_total = pending.get("queued_total")
    if type(queued_total) is int and queued_total > 0:
        lines.append(f"扫描累计入队 {queued_total} 条，当前排队数请查看接待状态。")
    if skipped["inactive"]:
        lines.append(f"平台会话已关闭或由其他客服接待：{skipped['inactive']} 个。")
        marks = pending.get("stuck")
        if (type(marks) is list and 0 < len(marks) <= min(16, skipped["inactive"])
                and all(type(mark) is dict and mark.get("s") in ("closed", "chatting") for mark in marks)):
            closed = sum(mark["s"] == "closed" for mark in marks)
            lines.append(f"其中记录了 {len(marks)} 个末条仍为买家消息的线索"
                         f"（平台已关闭 {closed}，其他客服接待 {len(marks) - closed}），请到平台核对。")
    if skipped["not_buyer"]:
        lines.append(f"末条消息非买家消息：{skipped['not_buyer']} 个。")
    lines.extend(f"{label}：{skipped[key]}" for key, label in _PENDING_DETAIL_REASONS.items() if skipped[key])
    evidence_hints = [label for code, label in PENDING_MESSAGE_EVIDENCE_REASONS.items() if code in codes]
    if skipped["message_unverified"] and evidence_hints:
        lines.append("本批消息核验线索包括" + "、".join(evidence_hints) + "。")
    if "PENDING_HISTORY_REQUESTED" in codes:
        lines.append("已请求平台补读一条待回复会话的历史消息。")
    if "PENDING_HISTORY_LOADING" in codes:
        lines.append("平台正在加载会话历史，本轮尚未核验。")
    if not any(skipped[key] for key in _PENDING_DETAIL_REASONS):
        lines.append("本批未记录可显示的跳过原因，不代表没有待回复。")
    if codes:
        lines.append("本批另有扫描诊断，请结合平台会话核对。")
    dispatch = store.get("dispatch_diagnostics")
    transitions = dispatch.get("transitions") if type(dispatch) is dict else None
    if type(transitions) is list and transitions and type(transitions[-1]) is dict:
        status = transitions[-1].get("status")
        label = {
            "HANDOFF_UNVERIFIED": "交接结果待核验",
            "SKIPPED": "任务已跳过",
            "CANCELLED": "任务已取消",
        }.get(status) if type(status) is str else None
        if label:
            lines.append(f"最近调度记录：{label}。平台送达请另行核对。")
    return "\n".join(lines)


def _pdd_avatar_event(event):
    try:
        from ui.pdd_shop_avatar import pdd_avatar_diagnostic
        pdd_avatar_diagnostic(event)
    except Exception:
        pass  # Diagnostics must never interrupt image loading or reception.


def _douyin_avatar_event(event):
    """Log only a fixed diagnostic vocabulary, never platform data."""
    if type(event) is not str or event not in {'started', 'request_failed', 'request_timeout', 'probe_deadline', 'rejected',
                     'start_callback_deadline', 'read_callback_deadline', 'lookup_verified', 'lookup_rejected',
                     'ready_queued', 'probe_scheduled', 'disk_image_reused',
                     'image_received', 'image_fetch_failed', 'image_decoded', 'image_decode_failed', 'MISSING', 'EMPTY',
                     'NON_HTTPS', 'HTTPS_DOUYINPIC', 'HTTPS_BYTEIMG', 'HTTPS_JINRITEMAI',
                     'HTTPS_SNSSDK', 'HTTPS_DOUYIN', 'HTTPS_ECOMBDIMG', 'HTTPS_OTHER'}:
        return
    try:
        from loguru import logger
        logger.info('DY_AVATAR {}', event)
    except Exception:
        pass


def _sidebar_avatar_bound(platform):
    """Record only the platform when a fresh verified image reaches a card."""
    if type(platform) is not str or platform not in ('pinduoduo', 'douyin'):
        return
    try:
        from loguru import logger
        logger.info('SIDEBAR_AVATAR {} bound', platform)
    except Exception:
        pass


class ReceptionDraftWorker(CancellableReceptionThread):
    ready = pyqtSignal(str, int, object)
    failed = pyqtSignal(str, int, str)

    def __init__(self, session, revision, source, parent=None):
        super().__init__(parent)
        self.session, self.revision, self.source = session, revision, source

    def run(self):
        try:
            from core.reception_drafts import generate_reception_draft
            result = self.run_async(lambda: generate_reception_draft(self.source, self.session["platform_name"], self.session["display_name"]))
            if result is not None and not self.stop_requested:
                self.ready.emit(self.session["session_id"], self.revision, result)
        except Exception:
            if not self.stop_requested:
                self.failed.emit(self.session["session_id"], self.revision, "草稿生成失败，请检查 AI 配置后重试")


class _ShopSearchEdit(QLineEdit):
    """Store search with a DPI-independent, non-interactive search glyph."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTextMargins(19, 0, 0, 0)
        self.setToolTip("搜索店铺名称")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_placeholder()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._update_placeholder()

    def _update_placeholder(self):
        available = self.width() - self.textMargins().left() - 16
        metrics = self.fontMetrics()
        for hint in ("搜索店铺名称", "搜索店铺", "找店", ""):
            if not hint or metrics.horizontalAdvance(hint) <= available:
                if hint != self.placeholderText():
                    self.setPlaceholderText(hint)
                break

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#999999"), 1.3, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        top = (self.height() - 14) / 2
        painter.drawEllipse(QRectF(8, top + 1, 8, 8))
        painter.drawLine(QPointF(15, top + 8), QPointF(18, top + 11))
        painter.end()


class _ShopToolsViewport(QScrollArea):
    """Keep the existing tools reachable on the screen that owns the button."""

    def __init__(self, menu, trigger):
        super().__init__(menu)
        self._menu = menu
        self._trigger = trigger
        self._screen = None
        self._owner_window = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFrameShape(QFrame.Shape.NoFrame)
        # A bounded fallback while the menu is hidden and no screen is known.
        self.setFixedSize(374, 560)
        menu.aboutToShow.connect(self._menu_show)
        menu.aboutToHide.connect(self._menu_hide)

    def watch_focus(self, content):
        for widget in content.findChildren(QWidget):
            widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        try:
            if event.type() == QEvent.Type.FocusIn and self._menu.isVisible():
                self.ensureWidgetVisible(watched, 4, 4)
        except RuntimeError:
            pass  # A disappearing menu must not affect reception.
        return super().eventFilter(watched, event)

    def _screen_for_button(self):
        try:
            point = self._trigger.mapToGlobal(self._trigger.rect().center())
            screen = QApplication.screenAt(point)
            if screen is not None:
                return screen
            handle = self._trigger.window().windowHandle()
            if handle is not None and handle.screen() is not None:
                return handle.screen()
            return QApplication.primaryScreen()
        except RuntimeError:
            return None

    def _disconnect_screen(self):
        if self._screen is not None:
            try:
                self._screen.availableGeometryChanged.disconnect(self._geometry_changed)
            except (AttributeError, TypeError, RuntimeError):
                pass
        self._screen = None

    def _apply_screen(self):
        screen = self._screen_for_button()
        if screen is not self._screen:
            self._disconnect_screen()
            self._screen = screen
            if screen is not None:
                try:
                    screen.availableGeometryChanged.connect(self._geometry_changed)
                except (AttributeError, TypeError, RuntimeError):
                    pass
        if screen is None:
            return
        try:
            area = screen.availableGeometry()
            if area.width() <= 0 or area.height() <= 0:
                return
            # Reserve space for menu borders and OS decoration, in logical px.
            self.setFixedSize(min(374, max(1, area.width() - 16)),
                              min(560, max(1, area.height() - 16)))
            if self._menu.isVisible():
                margins = self._menu.contentsMargins()
                self._menu.resize(self.width() + margins.left() + margins.right(),
                                  self.height() + margins.top() + margins.bottom())
                frame = self._menu.frameGeometry()
                x = max(area.left(), min(frame.left(), area.right() - frame.width() + 1))
                y = max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1))
                self._menu.move(self._menu.pos() + QPoint(x - frame.left(), y - frame.top()))
        except RuntimeError:
            pass

    def _geometry_changed(self, *_):
        self._apply_screen()

    def _menu_show(self):
        self._apply_screen()
        try:
            window = self._trigger.window().windowHandle()
            if window is not None and window is not self._owner_window:
                if self._owner_window is not None:
                    try:
                        self._owner_window.screenChanged.disconnect(self._geometry_changed)
                    except (TypeError, RuntimeError):
                        pass
                window.screenChanged.connect(self._geometry_changed)
                self._owner_window = window
        except (TypeError, RuntimeError):
            pass

    def _menu_hide(self):
        self._disconnect_screen()
        if self._owner_window is not None:
            try:
                self._owner_window.screenChanged.disconnect(self._geometry_changed)
            except (TypeError, RuntimeError):
                pass
        self._owner_window = None


class _WorkspaceTitleLabel(QLabel):
    """Keep a readable compact heading while exposing its complete text."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full_text = ''
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_heading(self, text):
        from html import escape
        self._full_text = str(text)
        self.setToolTip('<qt>' + escape(self._full_text) + '</qt>')
        self.setAccessibleName(self._full_text)
        self._fit_heading()

    def _fit_heading(self):
        self.setText(self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight,
                                                   max(0, self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_heading()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "_full_text"):
            self._fit_heading()


_ZOOM_REMEASURE = 'remeasure_page_zoom'


class _WorkspaceZoomComboBox(QComboBox):
    """Bind each user interaction to the shop whose page was visible."""

    def __init__(self, owner):
        super().__init__(owner)
        self._workspace_owner = owner
        self.interaction_scope = None
        self.navigation_only = False
        self._compact_header = False
        self._normal_size_policy = self.sizePolicy()

    def _capture_scope(self):
        self.interaction_scope = self._workspace_owner._workspace_zoom_scope() or (None,)

    def ensure_text_width(self):
        # Reserve the drop-down arrow and style padding in addition to the
        # longest possible automatic-scale caption.
        metrics = self.fontMetrics()
        width = max(metrics.horizontalAdvance('适应宽度 (125%)'),
                    metrics.horizontalAdvance(self.currentText())) + 48
        minimum = 0 if self._compact_header else width
        if self.minimumWidth() != minimum:
            self.setMinimumWidth(minimum)
        scale_help = ("文字太小时，可收起店铺栏或关闭 JVE 辅助面板扩大接待区，也可选择较高的固定缩放比例。"
                      "固定缩放可能让订单栏超出窗口；选择「适应宽度」可尽量显示全部栏位，自动适应最低为 50%。"
                      "页面布局变化后，可选择「重新适应宽度」。")
        self.setToolTip(f"当前缩放：{self.currentText()}。{scale_help}")
        self.setAccessibleName('客服页面缩放：' + self.currentText())
        self.setAccessibleDescription(scale_help)

    def set_compact_header(self, compact):
        compact = bool(compact)
        if compact == self._compact_header:
            return
        self._compact_header = compact
        if compact:
            self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        else:
            self.setSizePolicy(self._normal_size_policy)
        self.ensure_text_width()

    def paintEvent(self, event):
        if not self._compact_header:
            return super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        text_rect = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                                QStyle.SubControl.SC_ComboBoxEditField, self)
        option.currentText = self.fontMetrics().elidedText(option.currentText, Qt.TextElideMode.ElideRight,
                                                           max(0, text_rect.width()))
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self.ensure_text_width()

    def showPopup(self):
        self._capture_scope()
        super().showPopup()

    def keyPressEvent(self, event):
        navigating = event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp,
                                     Qt.Key.Key_PageDown, Qt.Key.Key_Home, Qt.Key.Key_End)
        if navigating:
            self._capture_scope()
        previous = self.navigation_only
        self.navigation_only = navigating and not self.view().isVisible()
        try:
            super().keyPressEvent(event)
        finally:
            self.navigation_only = previous

    def wheelEvent(self, event):
        self._capture_scope()
        previous = self.navigation_only
        self.navigation_only = not self.view().isVisible()
        try:
            super().wheelEvent(event)
        finally:
            self.navigation_only = previous


class _WorkspaceHeader(QFrame):
    """Keep the original title and zoom control reachable in a narrow pane."""

    def __init__(self):
        super().__init__()
        self._compact = None
        self._stacked_controls = None
        self._zoom = None
        self._assistant = None
        self._assistant_full_text = ""
        self.header_layout = QHBoxLayout(self)
        self.header_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.header_layout.setContentsMargins(16, 2, 12, 2)
        self.header_layout.setSpacing(8)

    def set_contents(self, title, zoom, assistant=None):
        self._zoom = zoom
        self.header_layout.addWidget(title, 1)
        controls = QWidget(self)
        self._controls = controls
        controls_layout = QHBoxLayout(controls)
        controls_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        controls.setMinimumWidth(0)
        controls.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._controls_layout = controls_layout
        self._assistant = assistant
        self._assistant_full_text = assistant.text() if assistant is not None else ""
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(6)
        controls_layout.addWidget(zoom)
        if assistant is not None:
            controls_layout.addWidget(assistant)
        self.header_layout.addWidget(controls)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange(event.size().width())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._arrange(self.width())

    def _arrange(self, width):
        if getattr(self, '_zoom', None) is None:
            return
        if self._assistant is not None:
            full_width = self._assistant.fontMetrics().horizontalAdvance(self._assistant_full_text) + 32
            caption = 'JVE' if width < full_width + 8 else self._assistant_full_text
            if self._assistant.text() != caption:
                self._assistant.setText(caption)
        assistant_width = self._assistant.sizeHint().width() if self._assistant is not None else 0
        zoom_width = self._zoom.fontMetrics().horizontalAdvance('适应宽度 (125%)') + 48
        normal_width = zoom_width + assistant_width + 96
        compact = width < max(340, normal_width)
        stacked_controls = self._assistant is not None and width < max(340, assistant_width + zoom_width + 14)
        if compact == self._compact and stacked_controls == self._stacked_controls:
            return
        self._compact = compact
        self._stacked_controls = stacked_controls
        self._controls.setSizePolicy(QSizePolicy.Policy.Ignored if compact else QSizePolicy.Policy.Preferred,
                                     QSizePolicy.Policy.Preferred)
        self.header_layout.setDirection(QBoxLayout.Direction.TopToBottom if compact
                                        else QBoxLayout.Direction.LeftToRight)
        if compact:
            self.header_layout.setContentsMargins(4, 3, 4, 3)
        else:
            self.header_layout.setContentsMargins(16, 2, 12, 2)
        self.header_layout.setSpacing(2 if compact else 8)
        self._zoom.set_compact_header(compact)
        self._controls_layout.setDirection(QBoxLayout.Direction.TopToBottom if stacked_controls
                                           else QBoxLayout.Direction.LeftToRight)


class _ScopedShopActionButton(QPushButton):
    """Authorize the action against the exact shop and page at press time."""

    scoped_clicked = pyqtSignal(object)

    def __init__(self, text, owner):
        super().__init__(text, owner)
        self._owner = owner
        self._scope = None
        self.pressed.connect(self._capture)
        self.clicked.connect(self._dispatch)

    def _capture(self):
        self._scope = self._owner._capture_shop_action_scope()

    def _dispatch(self, _checked=False):
        scope, self._scope = self._scope, None
        if scope is not None and self._owner._shop_action_scope_current(scope):
            self._owner._clear_shop_action_warning()
            self.scoped_clicked.emit(scope)
        else:
            self._owner._reject_stale_shop_action()

    def focusOutEvent(self, event):
        self._scope = None
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._scope = None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and (event.modifiers() != Qt.KeyboardModifier.NoModifier or event.isAutoRepeat()):
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and (event.modifiers() != Qt.KeyboardModifier.NoModifier or event.isAutoRepeat()):
            if not event.isAutoRepeat():
                self.setDown(False)
                self._scope = None
            event.accept()
            return
        super().keyReleaseEvent(event)
        self._scope = None


class _ScopedDeleteButton(_ScopedShopActionButton):
    """Bind deletion to the selected store without requiring a loaded page."""

    def _capture(self):
        self._scope = None
        if getattr(self._owner, "_delete_confirmation_in_progress", False):
            return
        self._owner._delete_confirmation_in_progress = True
        try:
            self._scope = self._owner._capture_delete_scope()
        finally:
            self._owner._delete_confirmation_in_progress = False

    def _dispatch(self, _checked=False):
        scope, self._scope = self._scope, None
        if getattr(self._owner, "_delete_confirmation_in_progress", False):
            return
        self._owner._delete_confirmation_in_progress = True
        try:
            valid = scope is not None and self._owner._delete_scope_current(scope)
            if valid:
                self._owner._clear_shop_action_warning()
            else:
                self._owner._reject_stale_shop_action()
        finally:
            self._owner._delete_confirmation_in_progress = False
        if valid:
            self.scoped_clicked.emit(scope)


class _ScopedReceptionButton(QPushButton):
    """Keep a physical press bound to the shop visible when it began."""

    def __init__(self, text, owner):
        super().__init__(text, owner)
        self._reception_owner = owner
        self._press_scope = None
        self.pressed.connect(self._capture_scope)
        self.released.connect(self._clear_scope)

    def _capture_scope(self):
        self._press_scope = self._reception_owner._capture_reception_press()

    def _clear_scope(self):
        self._press_scope = None

    def nextCheckState(self):
        scope, self._press_scope = self._press_scope, None
        if scope is None or not self._reception_owner._reception_press_is_current(scope):
            self._reception_owner._reject_stale_reception_press()
            return
        super().nextCheckState()

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_Space
                and (event.modifiers() != Qt.KeyboardModifier.NoModifier or event.isAutoRepeat())):
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if (event.key() == Qt.Key.Key_Space
                and (event.modifiers() != Qt.KeyboardModifier.NoModifier or event.isAutoRepeat())):
            if not event.isAutoRepeat():
                self.setDown(False)
                self._clear_scope()
            event.accept()
            return
        super().keyReleaseEvent(event)


class _ScopedAIGenerationButton(_ScopedReceptionButton):
    """Bind AI policy changes to the shop and button state at press time."""

    def _capture_scope(self):
        checked = self.isChecked()
        scope = self._reception_owner._capture_reception_press()
        self._press_scope = (scope, checked) if self.isChecked() == checked else None

    def focusOutEvent(self, event):
        self._clear_scope()
        super().focusOutEvent(event)

    def nextCheckState(self):
        captured, self._press_scope = self._press_scope, None
        if captured is None:
            self._reception_owner._reject_stale_reception_press()
            return
        scope, checked = captured
        owner = self._reception_owner
        try:
            valid = (self.isEnabled() and self.isChecked() == checked
                     and scope[4] is not None
                     and not getattr(owner, '_shop_switch_faulted', False)
                     and scope[0] not in owner._deleting_sessions
                     and owner._reception_press_is_current(scope)
                     and self.isEnabled() and self.isChecked() == checked
                     and not getattr(owner, '_shop_switch_faulted', False)
                     and scope[0] not in owner._deleting_sessions)
        except (RuntimeError, AttributeError, TypeError, IndexError):
            valid = False
        if not valid:
            owner._reject_stale_reception_press()
            return
        QPushButton.nextCheckState(self)


class _AddShopPlatformButton(QPushButton):
    """Let keyboard users select a platform with Enter as well as Space."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The full label remains in text()/accessibility; its length must not
        # widen the hidden-horizontal-scroll platform list.
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def _visible_text(self, option):
        # 2026-11-18 状态语义已移出按钮文本（「待开发」角标 + 置灰承载），
        # 这里只保留防截断的中间省略。
        contents = self.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, self)
        width = contents.width()
        if not option.icon.isNull():
            width -= option.iconSize.width() + 6
        width = max(0, width)
        metrics = self.fontMetrics()
        return metrics.elidedText(option.text, Qt.TextElideMode.ElideMiddle, width)

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = self._visible_text(option)
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            if (event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)
                    and not event.isAutoRepeat() and self.isEnabled()):
                self.click()
            return
        if (event.key() == Qt.Key.Key_Space
                and (event.modifiers() != Qt.KeyboardModifier.NoModifier or event.isAutoRepeat())):
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if (event.key() == Qt.Key.Key_Space
                and (event.modifiers() != Qt.KeyboardModifier.NoModifier or event.isAutoRepeat())):
            # An operator may press a modifier while holding Space. Cancel the
            # partially pressed button on the real release, without turning a
            # repeated release into a click.
            if not event.isAutoRepeat():
                self.setDown(False)
            event.accept()
            return
        super().keyReleaseEvent(event)


class _SessionFilterTabs(QTabBar):
    """Paint compact counts without changing tab text or selection behavior."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._counts = {}

    def set_count(self, index, count):
        changed = self._counts.get(index) != count
        self._counts[index] = count
        if changed:
            # QTabBar caches size hints; reapply the unchanged label only when
            # the painted badge changed. Avoid moving a manually scrolled bar
            # on routine state refreshes with identical counts.
            self.setTabText(index, self.tabText(index))
            self.updateGeometry()
        # Even when zero is hidden visually or a large count is shortened,
        # assistive technology must receive the unabridged tab text.
        self.setAccessibleTabName(index, self.tabText(index))
        self.update(self.tabRect(index))

    def _visual_metrics(self, index):
        title, sep, _ = self.tabText(index).rpartition(" ")
        if not sep:
            title = self.tabText(index)
        count = self._counts.get(index, 0)
        badge = ("99+" if count > 99 else str(count)) if count > 0 else ""
        badge_font = QFont(self.font())
        badge_font.setPixelSize(10)
        badge_font.setBold(True)
        # 胶囊内白字禁用抗锯齿：Windows ClearType 子像素渲染会在白字与
        # 灰蓝底之间产生蓝偏过渡色（b-r>35），落进「label 文字」的像素
        # 判定带，把 badge 轮廓误判成文字墨迹、破坏墨迹分离断言（offscreen
        # 的灰度 AA 无此色偏故通过）。10px bold 数字无 AA 在小胶囊内更清晰。
        badge_font.setStyleStrategy(QFont.StyleStrategy.NoAntialias)
        badge_width = max(14, QFontMetrics(badge_font).horizontalAdvance(badge) + 4) if badge else 0
        return title, badge, badge_font, badge_width

    def tabSizeHint(self, index):
        size = super().tabSizeHint(index)
        title, badge, _, badge_width = self._visual_metrics(index)
        width = self.fontMetrics().horizontalAdvance(title) + (8 if badge else 0) + badge_width + 4
        return QSize(width, size.height())

    def minimumTabSizeHint(self, index):
        return self.tabSizeHint(index)

    def paintEvent(self, event):
        painter = QStylePainter(self)
        for index in range(self.count()):
            option = QStyleOptionTab()
            self.initStyleOption(option, index)
            painter.drawControl(QStyle.ControlElement.CE_TabBarTabShape, option)
            text, badge, badge_font, badge_width = self._visual_metrics(index)
            text_width = self.fontMetrics().horizontalAdvance(text)
            # The tab's stylesheet can render its label with a different
            # font from QTabBar.fontMetrics(); keep enough visual separation
            # for that difference rather than touching the final glyph.
            spacing = 8 if badge else 0
            content_width = text_width + spacing + badge_width
            left = option.rect.center().x() - content_width // 2
            # QStyleSheetStyle can ignore a modified tab-label rect and paint
            # the original centered label over the badge. Draw only the label
            # in the measured text rect; the native style still paints the
            # full selected/hover shape above.
            painter.save()
            painter.setFont(self.font())
            label_color = ("#9AA5B1" if not self.isEnabled() else
                           "#4265F5" if index == self.currentIndex() else "#66758A")
            painter.setPen(QColor(label_color))
            painter.drawText(QRect(left, option.rect.top(), text_width, option.rect.height()),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
            painter.restore()
            if badge:
                painter.save()
                # 不开抗锯齿：AA 过渡像素（badge 色与浅背景之间的中间色）
                # 会落进 label 文字的像素判定带（b-r>35），让 badge 轮廓被
                # 误认为文字墨迹、破坏「label 与 badge 分离 ≥2px」的墨迹
                # 检查（windows 渲染下 -18px 假重叠）。关闭 AA 后胶囊只有
                # 纯 badge 色与背景色两种像素，14px 小胶囊的圆角锯齿不可见。
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#8493A4" if self.tabData(index) == "pending" else "#35BC78"))
                rect = QRectF(left + text_width + spacing, option.rect.center().y() - 11, badge_width, 14)
                painter.drawRoundedRect(rect, 7, 7)
                painter.setPen(QColor("#FFFFFF"))
                painter.setFont(badge_font)
                painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), badge)
                painter.restore()
            if self.hasFocus() and index == self.currentIndex():
                # The stylesheet-selected underline conveys selection, not
                # keyboard focus. Keep a separate focus outline above it.
                painter.save()
                painter.setPen(QPen(QColor("#3D5BD6"), 1, Qt.PenStyle.DotLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(option.rect.adjusted(3, 2, -3, -4))
                painter.restore()


class _ShopList(QListWidget):
    """Keep mouse coordinates separate from the keyboard's selected row."""

    context_requested = pyqtSignal(QPoint, bool)

    def contextMenuEvent(self, event):
        self.context_requested.emit(event.pos(), event.reason() == QContextMenuEvent.Reason.Keyboard)
        event.accept()


class _ReceptionStatusLabel(QLabel):
    """Keep the full changing status accessible when the sidebar wraps it."""

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)
        self._fit_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_height()

    def _fit_height(self):
        # Reveal the wrapped lines the layout allows, but never fight an
        # explicit maximumHeight: compact layouts keep the label capped and
        # longer statuses stay reachable through the tooltip.
        if self.width() > 0 and self.maximumHeight() >= self.minimumHeight():
            required = max(self.fontMetrics().height(), self.heightForWidth(self.width()))
            required = min(required, self.maximumHeight())
            if self.minimumHeight() != required:
                self.setMinimumHeight(required)


class _DraftStatusLabel(_ReceptionStatusLabel):
    """Keep the entire wrapped judgement reachable inside its scroll area."""

    def setText(self, text):
        super().setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def _fit_height(self):
        if self.width() > 0:
            required = max(self.fontMetrics().height(), self.heightForWidth(self.width()))
            if self.minimumHeight() != required:
                self.setMinimumHeight(required)


class _PlatformGroupChevron(QWidget):
    """Font-independent disclosure indicator for a platform group."""

    def __init__(self, collapsed, parent=None):
        super().__init__(parent)
        self.collapsed = bool(collapsed)
        self.setObjectName("receptionGroupChevron")
        self.setFixedSize(10, 14)
        self.setAccessibleName("已折叠" if self.collapsed else "已展开")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        from PyQt6.QtCore import QPointF
        from PyQt6.QtGui import QPen, QPolygonF

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#9AA0A6"), 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        points = ([(3.0, 3.0), (7.0, 7.0), (3.0, 11.0)] if self.collapsed else
                  [(1.5, 5.0), (5.0, 9.0), (8.5, 5.0)])
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
        painter.end()


from contextvars import ContextVar
from types import MappingProxyType

# Nested refreshes restore the outer per-host snapshot without mixing stores.
_SHOP_FLEET_RENDER_SNAPSHOT = ContextVar('shop_fleet_render_snapshot', default=None)
_SHOP_FLEET_RENDER_FIELDS = (
    'phase', 'reason', 'recovery_phase', 'enabled', 'ready', 'stop_unverified',
    'last_reply_phase', 'last_reply_reason', 'unverified_dispatch', 'dispatch_pending',
    'in_flight', 'reconnecting', 'preflight_phase', 'preflight_ready',
    'preflight_reason', 'recovery_reason',
)

class NativeReceptionUI(QFrame):
    tool_requested = pyqtSignal(str)
    avatar_loaded = pyqtSignal(str)
    avatar_download_done = pyqtSignal(object)
    avatar_refresh_loaded = pyqtSignal(object)
    manager_avatar_loaded = pyqtSignal(object)
    manager_avatar_invalidated = pyqtSignal(str)
    manager_avatar_ready = pyqtSignal(str)
    def __init__(self, parent=None, *, registry=None, browser_factory=None, import_legacy=False,
                 enable_auto_reply=True, auto_controller_factory=None, enable_identity_probe=True,
                 enable_cache_observer=False, store_runtime_factory=None):
        super().__init__(parent)
        self._disposed = False
        self._resources_disposed = False
        self._fleet_start_timer = QTimer(self)
        self._fleet_start_timer.setSingleShot(True)
        self._fleet_start_timer.setInterval(10000)
        # 空闲预创建：周期性补建缺失/已销毁的浏览器，让首次切店也接近秒切。
        self._idle_prewarm_timer = QTimer(self)
        self._idle_prewarm_timer.setInterval(10000)
        self._idle_prewarm_timer.timeout.connect(self._idle_prewarm_missing_browsers)
        self._prewarming = False
        self._host_lock = None
        self._host_lock_failed = False
        if registry is None:
            try:
                EMBEDDED_SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
                self._host_lock = QLockFile(str(EMBEDDED_SESSION_PATH.parent / "native_reception_host.lock"))
                self._host_lock.setStaleLockTime(0)
                self._host_lock_failed = not self._host_lock.tryLock(0)
            except OSError:
                self._host_lock_failed = True
        self.setObjectName("平台接待")
        self.catalog = PlatformCatalog() if registry is None else None
        self._catalog_error = False
        try:
            self.registry = registry or EmbeddedSessionRegistry(platforms=self.catalog.load())
        except ValueError:
            self._catalog_error = True
            self.registry = EmbeddedSessionRegistry()
        self.browser_factory = browser_factory
        self.browsers = {}
        self.current_session_id = ""
        self.page_states = {}
        self.draft_states = {}
        self.workers = []
        self.auto_controller = None
        self.store_runtime = None
        self._human_alert_initializing = True
        self.store_source = None
        self.store_focus = None
        self.fleet = None
        self._fleet_factory = None
        self.shop_login = None
        self.shop_labels = None
        self.pdd_avatars = None
        self.douyin_avatar_probe = None
        self._douyin_avatar_bindings = {}
        self._deferred_douyin_avatar_sids = set()
        self._douyin_avatar_ready_sids = set()
        self._douyin_page_avatars = {}
        self._pdd_avatar_bindings = {}
        self._pdd_page_avatars = {}
        self._label_authorizations = {}
        self._deleting_sessions = set()
        self.cache_maintenance = None
        if self._host_lock is not None and not self._host_lock_failed and not self._catalog_error:
            from ui.shop_http_cache import ShopHttpCache
            self.cache_maintenance = ShopHttpCache(self)
        self._shop_actions = None
        self.status_reporter = None
        self._store_factory_requested = store_runtime_factory is not None
        self.cache_observer = None
        self.auto_states = {}
        self.auto_outcomes = {}
        # 人工编辑中已暂停自动回复的店（幂等守卫，避免每次打字都写盘）。
        self._manual_edit_paused = set()
        self._auto_outcome_identity_epochs = {}
        # The current event contract has no trustworthy dispatch identifier.
        # Keep a run-level historical notice rather than assigning an old
        # ambiguous event to a potentially replaced shop binding.
        self._unverified_send_seen_this_run = False
        self.auto_candidates = {}
        self._auto_candidate_bindings = {}
        self.account_states = {}
        self._pilot_once = None
        self._pilot_once_timer = None
        self._pilot_guard_token = None
        self._pilot_guard_sid = ""
        self._pilot_running_sid = ""
        self._identity_pending = {}
        self._identity_epochs = {}
        self._identity_probe_enabled = enable_identity_probe
        # 身份探针连续失败计数（{sid: streak}）：一次瞬态超时/失败不立即
        # 判账号失效并掉线，连续两次失败才降级（OneDesk「稳定不掉线」宽限）。
        self._identity_fail_streak = {}
        self._restored = False
        # 平台分组折叠状态（内存内保持；刷新列表不清空）
        self._collapsed_platforms = set()
        # Only choose an initial non-empty filter until a user or explicit
        # navigation has selected one. An empty startup is not a decision.
        self._auto_filter_done = False
        # 店铺头像：URL -> QPixmap 内存缓存 / 失败集合 / 拉取中的 URL
        self._avatar_pixmaps = {}
        self._avatar_dirty_sids = set()
        self._avatar_dirty_keys = set()
        self._avatar_dirty_retry_used = False
        self._avatar_failed = set()
        self._avatar_fetching = set()
        self._avatar_fetch_tokens = {}
        self._avatar_refresh_due = {}
        self._avatar_refresh_inflight = {}
        # PDD image failures get one delayed retry, never an endless refresh loop.
        self._pdd_avatar_retries = {}
        self._douyin_avatar_retries = {}
        self._avatar_store = None
        self._shop_logos = {}
        self._shop_logos_loaded = False
        self._shop_logos_next_refresh = 0.0
        self._shop_logos_generation = 0
        self._shop_logos_loading = None
        self.avatar_loaded.connect(self._on_avatar_loaded)
        self.avatar_download_done.connect(self._on_avatar_download_done)
        self.avatar_refresh_loaded.connect(self._on_avatar_refreshed)
        self._manager_avatar_cache = {}
        self._manager_avatar_pending = {}
        self._manager_avatar_retry = {}
        self._manager_avatar_versions = {}
        self.manager_avatar_loaded.connect(self._on_manager_avatar_loaded)
        self.setStyleSheet("""
            QFrame#平台接待 { background:#F5F6FA; }
            QFrame#reception-shops { background:#FFFFFF; border:0; border-right:1px solid #E7EAF1; border-radius:0; }
            QFrame#reception-shop-tools { background:#FFFFFF; }
            QFrame#reception-shop-restore { background:#F5F7FD; border-right:1px solid #E7EAF1; }
            QFrame#reception-ai { background:#FFFFFF; border:1px solid #E7EAF1; border-radius:4px; }
            QLabel#reception-title { color:#142235; font-size:18px; font-weight:600; }
            QLabel#reception-note { color:#66758A; }
            QLabel#reception-reply-flow { color:#175BB2; background:#EDF4FE; border-radius:6px; padding:6px 10px; }
            QListWidget { background:transparent; border:0; color:#142235; outline:none; }
            QListWidget::item { padding:0; border-bottom:1px solid #EEF0F3; border-radius:0; }
            QWidget#receptionPlatformGroup { background:#F3F7FC; border-radius:9px; }
            QWidget#receptionGroupChevron { background:transparent; }
            QLabel#receptionGroupName { color:#142235; font-size:14px; font-weight:600; background:transparent; }
            QLabel#receptionGroupCount { background:#EEF2FF; color:#4F5BF7; border:1px solid transparent; border-radius:11px; font-size:12px; font-weight:600; }
            QListWidget::item:selected { background:#EDF3FF; color:#175BB2; }
            QListWidget::item:hover { background:#F4F7FD; }
            QTabBar::tab { color:#66758A; background:transparent; padding:8px 4px; border-bottom:2px solid transparent; font-size:12px; }
            QTabBar::tab:selected { color:#4265F5; border-bottom:2px solid #4265F5; }
            QPushButton { min-height:30px; padding:0 9px; border:1px solid #CBD8E7; border-radius:8px; background:#FFFFFF; color:#142235; }
            QPushButton:hover { background:#EDF4FE; }
            QPushButton:checked { background:#EDF3FF; border-color:#4E6EFF; color:#3159F5; }
            QPushButton:focus { border-color:#4265F5; }
            QPushButton:disabled { color:#A7B4C3; background:#F3F7FC; }
            QPushButton#receptionAddShop { background:#4D6AFF; border-color:#4D6AFF; }
            QPushButton#receptionAddShop:hover { background:#3B59ED; }
            QPushButton#receptionShopTools { padding:0; border-color:#D9E2EE; background:#FFFFFF; color:#66758A; font-size:17px; }
            QPushButton#receptionShopTools::menu-indicator { image:none; width:0px; height:0px; }
            QPushButton#receptionShopToggle, QPushButton#receptionShopToggle:checked { padding:0; border:1px solid #D9E2EE; border-radius:5px; background:#FFFFFF; }
            QPushButton#receptionShopToggle:hover, QPushButton#receptionShopToggle:checked:hover { background:#F4F7FD; }
            QPushButton#receptionShopToggle:focus { border-color:#4265F5; }
            QPushButton#receptionShopRestore { padding:0; border-color:transparent; background:transparent; }
            QLineEdit, QPlainTextEdit, QComboBox { background:#FFFFFF; color:#142235; border:1px solid #CAD8E8; border-radius:6px; padding:6px; }
        """)
        root = QHBoxLayout(self)
        from ui.reception_visual import PALETTE, apply_reception_palette
        apply_reception_palette(self)
        self.setStyleSheet(self.styleSheet() + f"""
            QListWidget {{ border:0; background:{PALETTE['BgSidebar']}; }}
            QListWidget::item:selected {{ background:{PALETTE['BgSelected']}; }}
            QListWidget::item:hover {{ background:{PALETTE['BgHover']}; }}
            QTabBar::tab {{ color:{PALETTE['TextSecondary']}; font-size:12px; }}
            QTabBar::tab:selected {{ color:{PALETTE['BrandColor']}; border-bottom:2px solid {PALETTE['BrandColor']}; }}
            QPushButton#receptionAddShop {{ background:{PALETTE['BrandColor']}; border-color:{PALETTE['BrandColor']}; color:white; font-size:22px; }}
        """)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.shops_button = QPushButton()
        self.shops_button.setObjectName("receptionShopToggle")
        self.shops_button.setAccessibleName("收起店铺")
        from pathlib import Path as _P2
        _icon_dir2 = _P2(__file__).resolve().parents[1] / "icon" / "onedesk_icons"
        self.shops_button.setIcon(QIcon(str(_icon_dir2 / "back.png")))
        self.shops_button.setFixedSize(34, 34)
        self.shops_button.setCheckable(True)
        self.shops_button.setChecked(True)
        self.shops_button.setToolTip("收起店铺列表，为客服聊天和订单栏腾出空间")
        self.shops_button.toggled.connect(self._toggle_shops)
        self.status = QLabel("选择店铺，或添加店铺后在页面内扫码登录")
        self.status.setObjectName("reception-note")
        self.status.setMinimumWidth(0)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setWordWrap(True)
        self.page_zoom = _WorkspaceZoomComboBox(self)
        self.page_zoom.setObjectName("receptionPageZoom")
        self.page_zoom.setAccessibleName("客服页面缩放")
        self.page_zoom.setToolTip("如页面仍被截断，可收起店铺栏扩大接待区，或选择「重新适应宽度」。")
        self.page_zoom.addItem("适应宽度", None)
        for percent in (50, 60, 70, 75, 80, 90, 100, 110, 125):
            self.page_zoom.addItem(f"{percent}%", percent / 100)
        self.page_zoom.addItem("重新适应宽度", _ZOOM_REMEASURE)
        self.page_zoom.setMinimumContentsLength(10)
        self.page_zoom.ensure_text_width()
        self.page_zoom.setEnabled(False)
        self.page_zoom.currentIndexChanged.connect(self._page_zoom_selected)
        self.page_zoom.activated.connect(self._page_zoom_activated)
        self.login_button = _ScopedShopActionButton("重新登录", self)
        self.login_button.setEnabled(False)
        self.login_button.setToolTip("请求暂停本店接待并打开平台登录页；是否需要扫码以平台页面为准。")
        self.login_button.scoped_clicked.connect(lambda scope: self._navigate_platform(
            "login", context_guard=lambda: self._shop_action_scope_current(scope)))
        self.logout_button = _ScopedShopActionButton("暂停接待并打开登录页", self)
        self.logout_button.setEnabled(False)
        self.logout_button.setToolTip("请求暂停本店接待并打开平台登录页；这不代表已退出平台或清除登录状态。")
        self.logout_button.scoped_clicked.connect(lambda scope: self._logout_current(
            context_guard=lambda: self._shop_action_scope_current(scope)))
        self.workbench_button = _ScopedShopActionButton("进入客服聊天", self)
        self.workbench_button.setEnabled(False)
        self.workbench_button.scoped_clicked.connect(lambda scope: self._navigate_platform(
            "open_workbench", context_guard=lambda: self._shop_action_scope_current(scope)))
        self.refresh_button = _ScopedShopActionButton("刷新页面", self)
        self.refresh_button.scoped_clicked.connect(lambda scope: self.reload_page(
            context_guard=lambda: self._shop_action_scope_current(scope)))
        self.refresh_button.setEnabled(False)
        self.ai_button = QPushButton("JVE 辅助")
        self.ai_button.setCheckable(True)
        self.ai_button.toggled.connect(self._toggle_ai)
        self.auto_reply_button = _ScopedReceptionButton("本店自动回复", self)
        self.auto_reply_button.setCheckable(True)
        self.auto_reply_button.setEnabled(False)
        self.auto_reply_button.setAccessibleName("本店接待启停")
        self.auto_reply_button.toggled.connect(self._auto_reply_toggled)
        self.ai_generation_button = _ScopedAIGenerationButton("AI 生成", self)
        self.ai_generation_button.setCheckable(True)
        self.ai_generation_button.setEnabled(False)
        self.ai_generation_button.toggled.connect(self._ai_generation_toggled)
        self.auto_status_label = _ReceptionStatusLabel("选择店铺后查看接待能力；自动发送按平台分别核验")
        self.auto_status_label.setObjectName("receptionAutoStatus")
        self.auto_status_label.setWordWrap(True)
        self.auto_status_label.setMinimumWidth(0)
        self.auto_status_label.setMaximumHeight(self.auto_status_label.fontMetrics().lineSpacing() * 3 + 4)
        self.auto_status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.auto_status_label.setToolTip(self.auto_status_label.text())
        self.auto_review_button = QPushButton("查看本店最近草稿")
        self.auto_review_button.setToolTip("这是本店最近留存的草稿，不一定属于当前买家，也不代表已发送或送达。")
        self.auto_review_button.setEnabled(False)
        self.auto_review_button.clicked.connect(self._show_auto_candidate)
        self.risk_review_button = QPushButton("风险复核")
        self.risk_review_button.setToolTip(
            "查看风险记录及发送状态；结果未确认时请核对平台。"
            "复核和规则保存操作暂不可用。")
        self.risk_review_button.clicked.connect(self._show_risk_reviews)
        self.reply_flow_label = QLabel(
            "1 买家消息  →  2 DeepSeek 思考生成（商品知识作参考）  →  "
            "3 JVE 辅助建议（不拦截发送）"
        )
        self.reply_flow_label.setObjectName("reception-reply-flow")
        self.reply_flow_label.setWordWrap(True)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        shops = QFrame()
        self.shops_panel = shops
        shops.setObjectName("reception-shops")
        # MainWindow.baml: SessionPaneHost.Width = 280 logical pixels.
        shops.setFixedWidth(280)
        self.shop_sidebar_stack = QStackedWidget(shops)
        sidebar_layout = QVBoxLayout(shops)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.addWidget(self.shop_sidebar_stack)
        self.shop_sidebar_list = QWidget(self.shop_sidebar_stack)
        self.shop_sidebar_stack.addWidget(self.shop_sidebar_list)
        shop_layout = QVBoxLayout(self.shop_sidebar_list)
        shop_layout.setContentsMargins(8, 10, 8, 10)
        shop_layout.setSpacing(6)
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.search = _ShopSearchEdit()
        self.search.setObjectName("receptionShopSearch")
        self.search.setStyleSheet(
            "QLineEdit#receptionShopSearch { background:#F0F0F0; color:#142235; "
            "border:1px solid transparent; border-radius:6px; padding:0 6px; }"
            "QLineEdit#receptionShopSearch:focus { border:1px solid #4265F5; }"
        )
        self.search.setPlaceholderText("搜索店铺名称")
        self.search.setAccessibleName("搜索店铺")
        self.search.setMinimumWidth(0)
        self.search.setFixedHeight(34)
        self.search.textEdited.connect(self._shop_search_edited)
        self.search.textChanged.connect(self.refresh_sessions)
        search_row.addWidget(self.search, 1)
        add = QPushButton()
        self.add_shop_button = add
        add.setObjectName("receptionAddShop")
        add.setAccessibleName("添加店铺 / 扫码登录")
        add.setToolTip("添加店铺 / 扫码登录")
        from pathlib import Path as _P
        _icon_dir = _P(__file__).resolve().parents[1] / "icon" / "onedesk_icons"
        add.setText("+")
        add.setAccessibleName("添加店铺 / 扫码登录")
        add.setToolTip("添加店铺 / 扫码登录")
        add.setFixedSize(35, 34)
        add.clicked.connect(self._show_add_shop_sidebar)
        self.add_shop_button = add
        # Keep the existing right-click shortcut, and expose the same tools
        # menu as a visible button for mouse, touch and keyboard users.
        add.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        add.customContextMenuRequested.connect(self._show_shop_tools_menu)
        add.setToolTip("添加店铺 / 扫码登录（右键打开店铺工具）")
        search_row.addWidget(add)
        self.shop_tools_button = QPushButton("...", self)
        self.shop_tools_button.setObjectName("receptionShopTools")
        self.shop_tools_button.setAccessibleName("店铺工具")
        self.shop_tools_button.setToolTip("店铺工具：登录、自动回复、检查店铺等")
        self.shop_tools_button.setFixedSize(30, 34)
        search_row.addWidget(self.shop_tools_button)
        search_row.addWidget(self.shops_button)
        shop_layout.addLayout(search_row)
        other = QPushButton("接入其他平台")
        self.other_platform_button = other
        other.clicked.connect(self.add_platform)
        other.setEnabled(self.catalog is not None and not self._catalog_error)
        self.platform_filter = QComboBox(shops)
        self.platform_filter.addItem("全部平台", "")
        for key, spec in self.registry.platforms().items():
            self.platform_filter.addItem(spec["name"], key)
        self.platform_filter.currentIndexChanged.connect(self._shop_platform_changed)
        self.platform_filter.setFixedHeight(26)
        self.platform_filter.setToolTip("按平台筛选店铺；平台多时用来快速定位")
        self.platform_filter.setStyleSheet(
            "QComboBox{background:#F3F7FC;border:1px solid #E6EAF2;border-radius:6px;"
            "padding:0 8px;font-size:12px;color:#66758A;}"
            "QComboBox::drop-down{border:0;width:16px;}")
        self.platform_filter.installEventFilter(self)
        self._platform_filter_view = self.platform_filter.view()
        self._platform_filter_view.installEventFilter(self)
        # 平台少的时候这行是纯噪声，多于两个平台才出现。
        self.platform_filter.setVisible(len(self.registry.platforms()) > 2)
        shop_layout.addWidget(self.platform_filter)
        self.session_filter = _SessionFilterTabs()
        self.session_filter.setExpanding(True)
        self.session_filter.setDrawBase(False)
        self._session_filters = (("duty", "值班中"),
                                 ("verified", "已登录"), ("pending", "未通过核验"))
        for key, label in self._session_filters:
            index = self.session_filter.addTab(label + " 0")
            self.session_filter.setTabData(index, key)
        self.session_filter.setTabToolTip(0, "本软件已核验账号且正在运行的自动接待；不代表平台客服在线状态")
        self.session_filter.setTabToolTip(1, "接待页面或后台账号已通过身份核验；不代表自动接待已就绪")
        self.session_filter.setTabToolTip(2, "尚未通过本软件账号身份核验，包括未登录、待核验和账号不匹配；不代表已退出平台。")
        self.session_filter.setCurrentIndex(2)
        self.session_filter.installEventFilter(self)
        # Clicking the already-selected tab does not emit currentChanged, but
        # is still an explicit choice that later refreshes must respect.
        self.session_filter.tabBarClicked.connect(self._session_filter_clicked)
        self.session_filter.currentChanged.connect(self._session_filter_changed)
        shop_layout.addWidget(self.session_filter)
        self._embedded_shop_setup = None
        self.embedded_setup_resume = QPushButton("继续店铺基础设置", self.shop_sidebar_list)
        self.embedded_setup_resume.setToolTip("继续查看未完成的店铺基础设置；切店后需重新核对身份。")
        self.embedded_setup_resume.clicked.connect(self._resume_embedded_shop_setup)
        self.embedded_setup_resume.hide()
        shop_layout.addWidget(self.embedded_setup_resume)
        # This is a read-only mirror of the existing per-store status. Keep
        # the list usable by allowing the summary to be collapsed; never use
        # it as evidence of the platform's complete pending-message count.
        self._visible_auto_status_context = None
        self._workspace_context = None
        self._visible_status_refresh_serial = 0
        self._visible_pending_context = None
        self._pending_status_candidate = None
        self._pending_status_sync_serial = 0
        self._reception_status_overflows = False
        self.reception_status_summary = QFrame(self.shop_sidebar_list)
        self.reception_status_summary.setObjectName("receptionVisibleStatus")
        self.reception_status_summary.setStyleSheet(
            "QFrame#receptionVisibleStatus {background:#F3F7FC; border:1px solid #E3EBF6; border-radius:5px;}"
            "QLabel {color:#66758A; font-size:12px;}"
            "QToolButton {color:#142235; border:0; background:transparent; text-align:left; font-size:12px;}"
        )
        summary_layout = QVBoxLayout(self.reception_status_summary)
        summary_layout.setContentsMargins(7, 4, 7, 4)
        summary_layout.setSpacing(2)
        self.reception_status_toggle = QToolButton(self.reception_status_summary)
        self.reception_status_toggle.setText("接待状态 · 待回复")
        self.reception_status_toggle.setCheckable(True)
        self.reception_status_toggle.setChecked(True)
        self.reception_status_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.reception_status_toggle.setArrowType(Qt.ArrowType.DownArrow)
        self.reception_status_toggle.setAccessibleName("展开或收起待回复扫描详情，本店接待状态始终显示")
        self.reception_status_toggle.setAccessibleDescription("接待状态始终显示；状态较长时可以滚动查看。")
        summary_layout.addWidget(self.reception_status_toggle)
        # Keep the original control visible even when the detail is folded.
        # The switch requests reception; the status below reports its result.
        summary_layout.addWidget(self.auto_reply_button)
        self.reception_pending_notice = QLabel("待回复情况以平台页面为准", self.reception_status_summary)
        self.reception_pending_notice.setObjectName("receptionPendingNotice")
        self.reception_pending_notice.setWordWrap(True)
        # 2026-11-12 用户截图「这里优化一下」：原占位文案「请核对平台待回复」
        # 语义生硬且默认 10px 黑字突兀；改为 12px 灰的辅助说明，弱于按钮主体。
        self.reception_pending_notice.setStyleSheet("color:#66758A; font-size:12px; border:none;")
        summary_layout.addWidget(self.reception_pending_notice)
        self.reception_run_send_warning = QLabel("本次运行曾有发送待核验（不限店铺）", self.reception_status_summary)
        self.reception_run_send_warning.setObjectName("receptionRunSendWarning")
        self.reception_run_send_warning.setWordWrap(True)
        self.reception_run_send_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.reception_run_send_warning.setStyleSheet("color:#B87916; font-size:12px; border:none;")
        self.reception_run_send_warning.setToolTip("本次运行曾收到发送结果待核验事件，不限定当前店铺；请核对相关记录。重启后该提示不保留。")
        self.reception_run_send_warning.setAccessibleName(self.reception_run_send_warning.toolTip())
        self.reception_run_send_warning.hide()
        summary_layout.addWidget(self.reception_run_send_warning)
        self.reception_review_button = QPushButton("查看待对账", self.reception_status_summary)
        self.reception_review_button.clicked.connect(lambda: self.tool_requested.emit("pending_reviews"))
        self.reception_review_button.hide()
        summary_layout.addWidget(self.reception_review_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.reception_press_warning = QLabel("", self.reception_status_summary)
        self.reception_press_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.reception_press_warning.setWordWrap(True)
        self.reception_press_warning.setMinimumWidth(0)
        self.reception_press_warning.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.reception_press_warning.setStyleSheet("color:#B87916; font-size:12px;")
        self.reception_press_warning.hide()
        self.reception_warning_scroll = QScrollArea(self.reception_status_summary)
        self.reception_warning_scroll.setWidgetResizable(True)
        self.reception_warning_scroll.setFrameShape(QFrame.Shape.NoFrame)
        # A shop session ID is a single 32-character token.  Qt can keep a
        # wrapped QLabel wider than its viewport for such tokens; make the
        # overflow reachable rather than silently clipping its right-hand side.
        self.reception_warning_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.reception_warning_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.reception_warning_scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.reception_warning_scroll.setAccessibleName("接待操作待核验提示，可上下左右滚动查看全部")
        self.reception_warning_scroll.setStyleSheet("QScrollArea {border:0; background:transparent;}")
        self.reception_warning_scroll.setFixedHeight(self.reception_press_warning.fontMetrics().lineSpacing() * 3 + 8)
        self.reception_warning_scroll.setWidget(self.reception_press_warning)
        # setWidget reparents and can unhide the child; leave it explicitly
        # hidden so an initial transient warning uses the primary label.
        self.reception_press_warning.hide()
        self.reception_warning_scroll.hide()
        summary_layout.addWidget(self.reception_warning_scroll)
        self._reception_result_warnings = {}
        self.reception_scope_warning = QLabel("", self.reception_status_summary)
        self.reception_scope_warning.setWordWrap(True)
        self.reception_scope_warning.setStyleSheet("color:#B87916; font-size:12px;")
        self.reception_scope_warning.hide()
        summary_layout.addWidget(self.reception_scope_warning)
        self.shop_action_warning = QLabel("", self.reception_status_summary)
        self.shop_action_warning.setWordWrap(True)
        self.shop_action_warning.setStyleSheet("color:#B87916; font-size:12px;")
        self.shop_action_warning.hide()
        summary_layout.addWidget(self.shop_action_warning)
        self.reception_status_scroll = _ReceptionStatusScrollArea(self.reception_status_summary)
        self.reception_status_scroll.setWidgetResizable(True)
        self.reception_status_scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.reception_status_scroll.setAccessibleName("本店接待状态，长文本可滚动")
        self.reception_status_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.reception_status_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reception_status_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.reception_status_scroll.setStyleSheet("QScrollArea {border:0; background:transparent;}")
        self.reception_status_detail = _ReceptionStatusLabel("接待状态待核验，请检查平台待回复")
        self.reception_status_detail.setTextFormat(Qt.TextFormat.PlainText)
        self.reception_status_detail.setWordWrap(True)
        self.reception_status_detail.setMinimumWidth(0)
        self.reception_status_detail.setStyleSheet("background:transparent;")
        self.reception_status_overflow = QLabel("状态较长，向下滚动查看全部", self.reception_status_summary)
        self.reception_status_overflow.setStyleSheet("color:#66758A; font-size:12px;")
        self.reception_status_overflow.hide()
        summary_layout.addWidget(self.reception_status_overflow)
        self.reception_status_scroll.setWidget(self.reception_status_detail)
        self.reception_status_scroll.viewport().setAutoFillBackground(False)
        self.reception_status_detail.setAutoFillBackground(False)
        self._reception_overflow_timer = QTimer(self)
        self._reception_overflow_timer.setSingleShot(True)
        self._reception_overflow_timer.timeout.connect(self._apply_status_scroll_range)
        self.reception_status_scroll.verticalScrollBar().rangeChanged.connect(self._status_scroll_range_changed)
        summary_layout.addWidget(self.reception_status_scroll)
        self.reception_pending_toggle = QToolButton(self.reception_status_summary)
        self.reception_pending_toggle.setText("待回复扫描详情")
        self.reception_pending_toggle.setAccessibleName("展开或收起待回复扫描详情")
        self.reception_pending_toggle.setToolTip("仅查看最近一次已加载批次；不能代表平台全部待回复。")
        self.reception_pending_toggle.setCheckable(True)
        self.reception_pending_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.reception_pending_toggle.setArrowType(Qt.ArrowType.RightArrow)
        summary_layout.addWidget(self.reception_pending_toggle)
        self.reception_pending_scroll = QScrollArea(self.reception_status_summary)
        self.reception_pending_scroll.setWidgetResizable(True)
        self.reception_pending_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.reception_pending_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reception_pending_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.reception_pending_scroll.setStyleSheet("QScrollArea {border:0; background:transparent;}")
        self.reception_pending_detail = QLabel("扫描详情暂未核验，请检查平台待回复。")
        self.reception_pending_detail.setTextFormat(Qt.TextFormat.PlainText)
        self.reception_pending_detail.setWordWrap(True)
        self.reception_pending_detail.setMinimumWidth(0)
        self.reception_pending_detail.setStyleSheet("background:transparent;")
        self.reception_pending_scroll.setWidget(self.reception_pending_detail)
        self.reception_pending_scroll.viewport().setAutoFillBackground(False)
        self.reception_pending_scroll.setFixedHeight(55)
        self.reception_pending_scroll.hide()
        summary_layout.addWidget(self.reception_pending_scroll)
        self.reception_pending_toggle.toggled.connect(self._toggle_pending_diagnostic)
        self.reception_status_toggle.toggled.connect(self._toggle_reception_status_summary)
        self.reception_status_summary.hide()
        automation = QHBoxLayout()
        automation.setSpacing(6)
        automation.addWidget(self.ai_generation_button, 2)
        automation.addWidget(self.ai_button, 2)
        self.shop_list = _ShopList()
        self._workspace_selection_revision = 0
        self._workspace_selection_title_syncing = False
        self._workspace_selection_mismatch_displayed = False
        self._workspace_selection_title_timer = QTimer(self)
        self._workspace_selection_title_timer.setSingleShot(True)
        self._workspace_selection_title_timer.timeout.connect(self._refresh_workspace_selection_title)
        self.shop_list.selectionModel().currentChanged.connect(self._note_workspace_selection_change)
        self.shop_list.selectionModel().selectionChanged.connect(self._note_workspace_selection_change)
        self._shop_card_menu_epoch = 0
        self._shop_card_menu = None
        self._shop_list_read_failed = False
        self._displayed_receive_warnings = {}
        self._shop_list_failed_scroll = None
        self.shop_list.context_requested.connect(self._shop_list_context_menu)
        self.shop_list.setIconSize(QSize(20, 20))
        self.shop_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.shop_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.shop_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._platform_icons = {}
        self._avatar_cache = {}
        self.shop_list.currentItemChanged.connect(self._selection_changed)
        self.shop_list.itemClicked.connect(self._request_reception_item)
        self.shop_list.itemActivated.connect(self._request_reception_item)
        self.shop_list_error = QFrame(self.shop_sidebar_list)
        self.shop_list_error.setObjectName("receptionShopListError")
        self.shop_list_error.setStyleSheet(
            "QFrame#receptionShopListError { background:#FFF4E8; border:1px solid #F4CC8F; border-radius:6px; }"
            "QLabel { color:#75450C; font-size:12px; }"
            "QPushButton { min-height:26px; padding:0 7px; }"
        )
        error_layout = QHBoxLayout(self.shop_list_error)
        error_layout.setContentsMargins(8, 5, 8, 5)
        self.shop_list_error_label = QLabel("店铺列表读取失败，列表和数量可能不完整。", self.shop_list_error)
        self.shop_list_error_label.setWordWrap(True)
        self.shop_list_error_label.setAccessibleName("店铺列表读取失败，列表和数量可能不完整")
        error_layout.addWidget(self.shop_list_error_label, 1)
        self.shop_list_error_retry = QPushButton("重试", self.shop_list_error)
        self.shop_list_error_retry.setAccessibleName("重试读取店铺列表")
        self.shop_list_error_retry.clicked.connect(self.refresh_sessions)
        error_layout.addWidget(self.shop_list_error_retry)
        self.shop_list_error.hide()
        shop_layout.addWidget(self.shop_list_error)
        self._shop_menu_notice = QFrame(self.shop_sidebar_list)
        self._shop_menu_notice_serial = 0
        self._shop_menu_notice.setObjectName("shopMenuStaleNotice")
        self._shop_menu_notice.setStyleSheet(
            "QFrame#shopMenuStaleNotice { background:#FFF4E8; border:1px solid #F4CC8F; border-radius:6px; }"
            "QLabel { color:#75450C; font-size:12px; } QPushButton { min-height:26px; padding:0 7px; }")
        notice_layout = QHBoxLayout(self._shop_menu_notice)
        notice_layout.setContentsMargins(8, 5, 8, 5)
        self._shop_menu_notice_label = QLabel("店铺状态已变化，请刷新列表后重新打开菜单。", self._shop_menu_notice)
        self._shop_menu_notice_label.setWordWrap(True)
        self._shop_menu_notice_label.setAccessibleName(self._shop_menu_notice_label.text())
        notice_layout.addWidget(self._shop_menu_notice_label, 1)
        self._shop_menu_notice_retry = QPushButton("刷新列表", self._shop_menu_notice)
        self._shop_menu_notice_retry.setAccessibleName("刷新店铺列表后重新打开菜单")
        self._shop_menu_notice_retry.clicked.connect(self._retry_stale_shop_menu)
        notice_layout.addWidget(self._shop_menu_notice_retry)
        self._shop_menu_notice.hide()
        shop_layout.addWidget(self._shop_menu_notice)
        self.shop_search_empty = QLabel("当前筛选下没有匹配的店铺。", self.shop_sidebar_list)
        self.shop_search_empty.setWordWrap(True)
        self.shop_search_empty.setStyleSheet("color:#66758A; padding:8px 4px;")
        self.shop_search_empty.hide()
        shop_layout.addWidget(self.shop_search_empty)
        shop_layout.addWidget(self.shop_list, 1)
        # Keep the platform groups directly beneath the filters, as in the
        # reference sidebar, while preserving the reception controls and status.
        shop_layout.addWidget(self.reception_status_summary)
        rename = QPushButton("修改店铺备注")
        self.rename_shop_button = rename
        rename.clicked.connect(self.rename_shop)
        self.delete_shop_button = _ScopedDeleteButton("删除店铺", self)
        self.delete_shop_button.setEnabled(False)
        self.delete_shop_button.scoped_clicked.connect(lambda scope: self.delete_shop(
            context_guard=lambda: self._delete_scope_current(scope)))
        management = QHBoxLayout()
        management.setSpacing(6)
        management.addWidget(rename, 1)
        management.addWidget(self.delete_shop_button, 1)
        note = QLabel("每店独立保存登录状态。\n商品、订单、历史消息和工单均由平台页面提供。")
        note.setWordWrap(True)
        note.setObjectName("reception-note")
        self.cache_scope_label = QLabel("会话缓存：选择店铺后查看", shops)
        self.cache_scope_label.setObjectName("reception-note")
        self.cache_scope_label.setWordWrap(True)
        self.cache_scope_label.setToolTip("仅观察当前账号已加载的会话缓存，不代表全店实时接待；不会据此生成或发送回复。")
        self.cache_scope_label.setVisible(enable_cache_observer)
        self.shop_tools_menu = QMenu(self.shop_tools_button)
        tools = QFrame()
        tools.setObjectName("reception-shop-tools")
        tools.setMinimumWidth(320)
        tools.setMaximumWidth(360)
        tools_layout = QVBoxLayout(tools)
        tools_layout.setContentsMargins(12, 12, 12, 12)
        tools_layout.setSpacing(8)
        title = QLabel("店铺工具")
        title.setObjectName("reception-title")
        tools_layout.addWidget(title)
        tools_layout.addLayout(automation)
        tools_layout.addWidget(self.auto_status_label)
        tools_layout.addWidget(self.auto_review_button)
        tools_layout.addWidget(self.risk_review_button)
        tools_layout.addLayout(management)
        navigation = QGridLayout()
        for index, button in enumerate((self.login_button, self.logout_button,
                                        self.workbench_button, self.refresh_button)):
            navigation.addWidget(button, index // 2, index % 2)
        tools_layout.addLayout(navigation)
        tools_layout.addWidget(other)
        tools_layout.addWidget(self.status)
        tools_layout.addWidget(self.reply_flow_label)
        tools_layout.addWidget(note)
        tools_layout.addWidget(self.cache_scope_label)
        self.page_probe_button = QPushButton("检测页面结构", tools)
        self.page_probe_button.setToolTip(_PAGE_PROBE_GUIDANCE)
        self.page_probe_button.clicked.connect(self.probe_page_structure)
        tools_layout.addWidget(self.page_probe_button)
        self.remember_page_button = QPushButton("记住此页", tools)
        self.remember_page_button.setToolTip(
            "把当前页面记为这个店铺的接待页：千牛/视频号这类后台把客服面板藏在页面里，"
            "走到客服对话后再点这里，下次打开直接进这一页")
        self.remember_page_button.clicked.connect(self.remember_reception_page)
        tools_layout.addWidget(self.remember_page_button)
        self.fleet_check_button = QPushButton("检查店铺", tools)
        self.fleet_start_button = QPushButton("全部接待", tools)
        self.fleet_pause_button = QPushButton("全部暂停", tools)
        self.fleet_summary = _ReceptionStatusLabel("店铺消息源待检查")
        self.fleet_summary.setWordWrap(True)
        self.fleet_summary.setObjectName("receptionFleetSummary")
        self.fleet_check_button.setToolTip("检查所有已添加店铺的登录及消息源，检查本身不启用自动回复")
        self.fleet_check_button.clicked.connect(lambda: self.fleet.preflight() if self.fleet else None)
        self.fleet_start_button.setToolTip(_FLEET_PILOT_START_HELP if os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1" else _FLEET_START_HELP)
        self.fleet_start_button.clicked.connect(self.start_native_auto)
        self.fleet_pause_button.setToolTip(_FLEET_PAUSE_HELP)
        self.fleet_pause_button.clicked.connect(lambda _checked=False: self.pause_native_auto(persist=True))
        fleet_row = QHBoxLayout()
        fleet_row.setSpacing(4)
        fleet_row.addWidget(self.fleet_check_button)
        fleet_row.addWidget(self.fleet_start_button)
        fleet_row.addWidget(self.fleet_pause_button)
        # Keep fleet controls near the top, within the menu's initial viewport.
        # Fleet initialization later shows the already-mounted widgets.
        tools_layout.insertLayout(5, fleet_row)
        tools_layout.insertWidget(6, self.fleet_summary)
        for widget in (self.fleet_check_button, self.fleet_start_button, self.fleet_pause_button, self.fleet_summary):
            widget.hide()
        self._shop_tools_action = QWidgetAction(self.shop_tools_menu)
        tools_scroll = _ShopToolsViewport(self.shop_tools_menu, self.shop_tools_button)
        tools_scroll.setWidget(tools)
        self._shop_tools_action.setDefaultWidget(tools_scroll)
        self.shop_tools_menu.addAction(self._shop_tools_action)
        self.shop_tools_button.setMenu(self.shop_tools_menu)
        self.all_shops_start_button = QPushButton("全部店铺接待", shops)
        self.all_shops_start_button.setObjectName("receptionAllShopsStart")
        self.all_shops_start_button.setToolTip("开启所有可接待店铺；逐店核验，发送结果待核验的店铺保持暂停。当前店铺开关只控制本店。")
        self.all_shops_start_button.clicked.connect(self.start_native_auto)
        self.all_shops_start_button.hide()
        self.pilot_button = QPushButton("抖音实时试运行", shops)
        self.pilot_button.setObjectName("receptionDouyinPilot")
        self.pilot_button.setToolTip("仅本店抖音实时入站；平台可能重投旧消息，同一客户不同消息可能重复回复。历史待回复和拼多多不开放。")
        self._pilot_default_tooltip = self.pilot_button.toolTip()
        self.pilot_button.setEnabled(False)
        self.pilot_button.clicked.connect(self._toggle_douyin_pilot)
        self.pilot_notice = QLabel("抖音试运行：可能重投旧消息或重复回复；历史待回复和拼多多未开放。", shops)
        self.pilot_notice.setObjectName("receptionPilotNotice")
        self.pilot_notice.setWordWrap(True)
        self.pilot_notice.setStyleSheet("color:#B87916;background:#FFF2E4;border-radius:4px;padding:5px;")
        self.pilot_notice.hide()
        # 试运行开关与提示并入店铺工具菜单，侧栏底部保持留白。
        tools_layout.addWidget(self.pilot_button)
        tools_layout.addWidget(self.pilot_notice)
        tools_scroll.watch_focus(tools)
        self._build_add_shop_sidebar()
        splitter.addWidget(shops)
        self.workspace_panel = QFrame()
        self.workspace_panel.setMinimumWidth(0)
        self.workspace_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        workspace_layout = QVBoxLayout(self.workspace_panel)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)
        self.workspace_header = _WorkspaceHeader()
        self.workspace_header.setObjectName('receptionWorkspaceHeader')
        self.workspace_header.setStyleSheet(
            'QFrame#receptionWorkspaceHeader {background:#EAF3FE; border:0;}'
            'QLabel#receptionWorkspaceTitle {color:#142235; font-size:14px; font-weight:600;}')
        self.workspace_title = _WorkspaceTitleLabel(self.workspace_header)
        self.workspace_title.setObjectName('receptionWorkspaceTitle')
        self.workspace_title.set_heading('请选择店铺 · 客服工作台')
        self.jve_shortcut = QPushButton("JVE 辅助", self.workspace_header)
        self.jve_shortcut.setCheckable(True)
        self.jve_shortcut.setToolTip("打开或收起 JVE 辅助面板；不会自动发送消息。")
        self.jve_shortcut.setAccessibleName("打开或收起 JVE 辅助面板")
        self.jve_shortcut.clicked.connect(self.ai_button.setChecked)
        self.ai_button.toggled.connect(self.jve_shortcut.setChecked)
        self.workspace_header.set_contents(self.workspace_title, self.page_zoom, self.jve_shortcut)
        workspace_layout.addWidget(self.workspace_header)
        self.pages = ReceptionPageStack()
        self._embedded_page_epoch = 0
        self.pages.currentChanged.connect(self._embedded_page_changed)
        self.shop_context_warning = QLabel(
            "店铺页面切换未完成，页面与草稿操作已暂停。请重新选择店铺；仍可通过店铺工具停止接待。", self)
        self.shop_context_warning.setObjectName("shopContextWarning")
        self.shop_context_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.shop_context_warning.setWordWrap(True)
        self.shop_context_warning.setAccessibleName(self.shop_context_warning.text())
        self.shop_context_warning.setToolTip(self.shop_context_warning.text())
        self.shop_context_warning.setStyleSheet(
            "QLabel#shopContextWarning{background:#FFF2E4;color:#8C3B06;"
            "border:1px solid #F3B379;border-radius:5px;padding:8px;font-size:13px;}")
        self.shop_context_warning.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.shop_context_warning.hide()
        self.pages.installEventFilter(self)
        # Background stores need real viewport layout and Chromium frames for
        # virtualized conversations. Keep their widgets shown below the current
        # page; this changes neither the selected shop nor any conversation.
        self.pages.setMinimumWidth(0)
        self.pages.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        from ui.reception_empty import ReceptionEmptyPage
        self.empty = ReceptionEmptyPage(self._show_add_shop_sidebar)
        self.pages.addWidget(self.empty)
        self.pages.set_empty_page(self.empty)
        workspace_layout.addWidget(self.pages, 1)
        splitter.addWidget(self.workspace_panel)
        self.ai_panel = self._build_ai_panel()
        self.ai_panel.hide()
        splitter.addWidget(self.ai_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([280, 1000, 285])
        self.shops_restore_panel = QFrame()
        self.shops_restore_panel.setObjectName("reception-shop-restore")
        self.shops_restore_panel.setFixedWidth(32)
        restore_layout = QVBoxLayout(self.shops_restore_panel)
        restore_layout.setContentsMargins(0, 8, 0, 0)
        self.shops_restore_button = QPushButton()
        self.shops_restore_button.setObjectName("receptionShopRestore")
        self.shops_restore_button.setFixedSize(32, 34)
        self.shops_restore_button.setAccessibleName("展开店铺")
        self.shops_restore_button.setToolTip("展开店铺")
        self.shops_restore_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight))
        self.shops_restore_button.clicked.connect(lambda: self.shops_button.setChecked(True))
        restore_layout.addWidget(self.shops_restore_button)
        restore_layout.addStretch()
        self.shops_restore_panel.hide()
        root.addWidget(self.shops_restore_panel)
        root.addWidget(splitter, 1)
        self._splitter = splitter
        self._ai_sidebar_width = 285
        self._registry_error = False
        if import_legacy and not self._host_lock_failed:
            try:
                self._import_legacy_accounts()
            except Exception:
                self.status.setText("原店铺账号暂不可用，仍可添加平台接待店铺")
        try:
            self.refresh_sessions()
        except Exception:
            self._registry_error = True
            self.status.setText("店铺列表读取失败，请检查登录资料目录后重试")
        app = QApplication.instance()
        if app:
            app.aboutToQuit.connect(self.dispose)
        if self._host_lock_failed:
            self.status.setText("平台接待已在另一个窗口运行，请先关闭该窗口")
            self.setEnabled(False)
        elif enable_auto_reply:
            try:
                if store_runtime_factory is not None:
                    if auto_controller_factory is not None:
                        raise ValueError("single_reception_factory_required")
                    bundle = store_runtime_factory(self)
                    self.auto_controller = bundle.controller
                    self.store_runtime = bundle.runtime
                    self.store_source = bundle.source
                    self.store_focus = bundle.focus
                    self._fleet_factory = getattr(bundle, "fleet_factory", None)
                    self.store_runtime.status_changed.connect(self._store_status_changed)
                    self.store_source.capability_changed.connect(self._store_source_changed)
                else:
                    if auto_controller_factory is None:
                        from ui.reception_production import ProductionNativeAutoReplyController
                        auto_controller_factory = ProductionNativeAutoReplyController
                    self.auto_controller = auto_controller_factory(self)
                self.auto_controller.status_changed.connect(self._auto_status_changed)
                self.auto_controller.draft_ready.connect(self._auto_draft_ready)
                if self.store_source is not None:
                    self.store_source.start_preflight()
            except Exception as _bundle_exc:
                try:
                    from pathlib import Path as _P
                    import time as _t
                    _p = _P(__file__).resolve().parents[1] / "temp" / "_bundle_trace.log"
                    with _p.open("a", encoding="utf-8") as _fh:
                        _fh.write("%s bundle EXCEPTION: %r\n" % (_t.strftime("%H:%M:%S"), _bundle_exc))
                except Exception:
                    pass
                if self._store_factory_requested:
                    for component in (self.store_runtime, self.store_focus, self.store_source, self.auto_controller):
                        if component is not None:
                            try:
                                component.dispose()
                            except Exception:
                                pass
                    self.store_runtime = self.store_focus = self.store_source = self.auto_controller = None
                self.auto_status_label.setText("自动回复组件暂不可用，仍可使用平台接待和 JVE 草稿")
        # The initial sidebar refresh happens before the runtime factory.
        # Check alert status only after the factory has succeeded or failed.
        self._human_alert_initializing = False
        self._human_alert_refresh_due = 0
        try:
            self._refresh_human_intervention()
        except Exception:
            self._update_human_intervention([], 1)
        self.identity_timer = QTimer(self)
        self.identity_timer.setInterval(_ACCOUNT_PROBE_PERIOD_MS)
        self.identity_timer.timeout.connect(self._probe_open_accounts)
        # Coalesce high-frequency backend status/source/fleet signals into one
        # shop-list rebuild. Each inbound CDP frame publishes status; rebuilding
        # the whole list (and re-reading the registry/DB per shop) on every
        # frame starved the Qt main thread and froze live message dispatch.
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._refresh_timer.timeout.connect(self._flush_scheduled_refresh)
        self._last_background_refresh = QElapsedTimer()
        self._last_receive_warning_refresh = QElapsedTimer()
        self._checking_displayed_receive_warning = False
        self._refresh_pending = False
        if enable_identity_probe and not self._host_lock_failed:
            self.identity_timer.start()
            from ui.reception_shop_login import PddNativeLoginController
            self.shop_login = PddNativeLoginController(self)
            self.shop_login.completed.connect(self._shop_login_completed)
            self.shop_login.failed.connect(self._shop_login_failed)
            from ui.reception_douyin_login import DouyinShopLabelController
            self.shop_labels = DouyinShopLabelController(self)
            self.shop_labels.completed.connect(self._shop_label_completed)
            # Metadata only: failure must never affect reception or login.
            try:
                from ui.pdd_shop_avatar import PddShopAvatarController
                # The page has its own 8-second request limit. Leave time for
                # WebEngine to start the request and return its result on busy pages.
                self.pdd_avatars = PddShopAvatarController(self, timeout_ms=15_000,
                                                           retry_after_cooldown=True)
                self.pdd_avatars.completed.connect(self._on_pdd_avatar_verified)
            except Exception:
                self.pdd_avatars = None
            try:
                from ui.douyin_shop_avatar import DouyinShopAvatarController
                # The page request has its own deadline. Allow the same
                # callback budget as production account verification when
                # WebEngine is rendering multiple stores in the background.
                self.douyin_avatar_probe = DouyinShopAvatarController(
                    self, timeout_ms=_PRODUCTION_ACCOUNT_PROBE_TIMEOUT_MS)
                self.douyin_avatar_probe.completed.connect(self._on_douyin_avatar_verified)
                self.douyin_avatar_probe.completed.connect(self._schedule_douyin_avatar_drain)
                self.douyin_avatar_probe.status.connect(self._douyin_avatar_probe_status)
            except Exception:
                self.douyin_avatar_probe = None
        try:
            from pathlib import Path as _P
            import time as _t
            _p = _P(__file__).resolve().parents[1] / "temp" / "_autostart_trace.log"
            with _p.open("a", encoding="utf-8") as _fh:
                _fh.write("%s fleet_branch: factory=%s lock_failed=%s disposed=%s\n" % (
                    _t.strftime("%H:%M:%S"),
                    callable(self._fleet_factory), self._host_lock_failed, self._disposed))
        except Exception:
            pass
        if callable(self._fleet_factory) and not self._host_lock_failed:
            try:
                self.fleet = self._fleet_factory(self)
                self.fleet.changed.connect(self._fleet_changed)
                # 全部接待入口只在店铺工具菜单中提供，侧栏不再显示底部按钮。
                for widget in (self.fleet_check_button, self.fleet_start_button, self.fleet_pause_button, self.fleet_summary):
                    widget.show()
                # AUTOSTART: 就绪后自动开启所有已核验店铺的接待（未就绪店自动跳过）
                def _autostart_fleet():
                    try:
                        if (self.fleet is not None and not self._disposed
                                and getattr(self, "_startup_session_id", None) is None
                                and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") != "1"):
                            # Delayed startup must not revoke a per-store pause
                            # made while the platform pages were loading.
                            self.fleet.start_on_launch()
                            try:
                                from pathlib import Path as _P
                                import time as _t
                                _p = _P(__file__).resolve().parents[1] / "temp" / "_autostart_trace.log"
                                with _p.open("a", encoding="utf-8") as _fh:
                                    _fh.write("%s autostart start_on_launch() called\n" % _t.strftime("%H:%M:%S"))
                            except Exception:
                                pass
                    except Exception as _exc:
                        try:
                            from pathlib import Path as _P
                            import time as _t
                            _p = _P(__file__).resolve().parents[1] / "temp" / "_autostart_trace.log"
                            with _p.open("a", encoding="utf-8") as _fh:
                                _fh.write("%s autostart EXCEPTION: %r\n" % (_t.strftime("%H:%M:%S"), _exc))
                        except Exception:
                            pass
                self._fleet_start_timer.timeout.connect(_autostart_fleet)
                if (getattr(self, "_startup_session_id", None) is None
                        and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") != "1"):
                    self._fleet_start_timer.start()
            except Exception as _fleet_exc:
                try:
                    import traceback as _tb
                    from pathlib import Path as _P
                    import time as _t
                    _p = _P(__file__).resolve().parents[1] / "temp" / "_autostart_trace.log"
                    with _p.open("a", encoding="utf-8") as _fh:
                        _fh.write("%s fleet_init EXCEPTION: %r\n  %s\n" % (
                            _t.strftime("%H:%M:%S"), _fleet_exc,
                            _tb.format_exc()[-600:]))
                except Exception:
                    pass
                self.fleet_summary.setText("多店协调器未能初始化；当前平台接待仍可使用")
                self.fleet_summary.show()
        if enable_cache_observer and not self._host_lock_failed:
            try:
                from ui.reception_cache_observer import ReadonlyCacheObserver
                self.cache_observer = ReadonlyCacheObserver(self, autostart=True)
                self.cache_observer.status_changed.connect(self._cache_status_changed)
            except Exception:
                self.cache_scope_label.setText("会话缓存：观察暂不可用")
        if registry is None and not self._host_lock_failed:
            from ui.reception_status_reporter import DEFAULT_STATUS_PATH, ReceptionStatusReporter
            status_path = EMBEDDED_SESSION_PATH.with_name(DEFAULT_STATUS_PATH.name)
            self.status_reporter = ReceptionStatusReporter(self, status_path)

    def _cache_status_changed(self, session_id, metadata):
        if not self._disposed and session_id == self.current_session_id:
            self._restore_cache_status()

    def _restore_cache_status(self):
        if self.cache_observer is None:
            return
        try:
            session = self.registry.get(self.current_session_id)
        except Exception:
            session = None
        if not isinstance(session, dict):
            self.cache_scope_label.setText("会话缓存：选择店铺后查看")
            return
        if session.get("platform") != "douyin":
            self.cache_scope_label.setText("会话缓存：此平台待接入")
            return
        state = self.cache_observer.states.get(self.current_session_id, {})
        scan = state.get("cache_scan")
        if (state.get("status") in {"CACHE_READ", "CACHE_PARTIAL"} and state.get("can_schedule") is False
                and type(scan) is dict and scan.get("persistent") is True):
            target, finished = scan.get("groups_target"), scan.get("groups_finished")
            if (type(target) is int and type(finished) is int and 0 <= finished <= target <= 1000000
                    and type(scan.get("finished")) is bool):
                suffix = " · 本轮结束" if scan["finished"] else " · 续读中"
                if scan["finished"] and state.get("truncated") is True:
                    suffix += "（部分读取）"
                self.cache_scope_label.setText(f"会话缓存：已扫描 {finished}/{target} 个 · 只读{suffix}")
                return
        total, sampled = state.get("total_groups"), state.get("sampled_groups")
        messages = state.get("sampled_messages")
        if (state.get("status") in {"CACHE_READ", "CACHE_PARTIAL"}
                and type(total) is int and type(sampled) is int and type(messages) is int
                and total >= sampled > 0 and messages > 0 and state.get("can_schedule") is False):
            suffix = " · 部分读取" if state.get("truncated") is True else ""
            self.cache_scope_label.setText(f"会话缓存：已读取 {sampled}/{total} 个会话 · 只读{suffix}")
        else:
            self.cache_scope_label.setText("会话缓存：等待页面核验")

    def _probe_open_accounts(self):
        if (self._disposed or not self._identity_probe_enabled
                or getattr(self, "_identity_probe_round", None) is not None):
            return
        browsers = tuple(self.browsers.items())
        if not browsers:
            return
        round_token = self._identity_probe_round = object()
        try:
            from pathlib import Path as _P
            import time as _t
            _lp = _P(__file__).resolve().parents[1] / "temp" / "_identity_trace.log"
            _parts = [_t.strftime("%H:%M:%S"), "probe_open"]
            for _sid, _br in browsers:
                _ps = self.page_states.get(_sid, ("", ""))[0]
                _rt = getattr(_br, "current_route_kind", "")
                _parts.append(str(_sid)[:8] + ":" + _ps + "/" + str(_rt))
            with open(_lp, "a", encoding="utf-8") as _f:
                _f.write(" ".join(_parts) + "\n")
        except Exception:
            pass

        def probe(sid, browser):
            def current():
                return (not self._disposed and self._identity_probe_enabled
                        and self._identity_probe_round is round_token and self.browsers.get(sid) is browser)

            if not current():
                return True
            evidence = NativeReceptionUI._periodic_account_source_evidence(self, sid)
            if not current():
                return True
            if evidence == "VERIFIED":
                self._identity_fail_streak.pop(sid, None)
                session = getattr(browser, "session", None)
                avatar_probe = getattr(self, "_probe_douyin_shop_avatar", None)
                if isinstance(session, dict) and session.get("platform") == "douyin" and callable(avatar_probe):
                    avatar_probe(sid, browser)
            elif evidence == "START_PENDING":
                from utils.logger_loguru import get_logger
                get_logger(__name__).info("douyin_periodic_account_probe_deferred_live_start")
            elif sid not in self._identity_pending:
                if len(self._identity_pending) >= _PERIODIC_ACCOUNT_PROBE_MAX_PENDING:
                    return False
                self._probe_account_identity(sid, browser)
            return True

        # Schedule only the next dispatch. If the GUI stalls past several
        # nominal times, it cannot submit all of them in one burst.
        delay = max(1, _ACCOUNT_PROBE_SPREAD_MS // len(browsers))

        def dispatch(index):
            if self._identity_probe_round is not round_token:
                return
            if self._disposed or not self._identity_probe_enabled:
                self._identity_probe_round = None
                return
            next_index, next_delay = index + 1, delay
            try:
                if not probe(*browsers[index]):
                    next_index, next_delay = index, _PERIODIC_ACCOUNT_PROBE_RETRY_MS
            finally:
                if self._identity_probe_round is round_token:
                    if next_index < len(browsers) and not self._disposed and self._identity_probe_enabled:
                        QTimer.singleShot(next_delay, lambda: dispatch(next_index))
                    else:
                        self._identity_probe_round = None

        dispatch(0)

    def _strict_account_probe(self, sid):
        guarded = (getattr(self, "_pilot_guard_sid", "") == sid
                   and getattr(self, "_pilot_guard_token", None) is not None)
        once = getattr(self, "_pilot_once", None)
        try:
            active = getattr(self._pilot_core(), "pilot_active", None)
            pilot = callable(active) and active(sid) is True
        except Exception:
            pilot = False
        return guarded or pilot or (once is not None and getattr(once, "sid", None) == sid)

    def _periodic_account_source_evidence(self, sid):
        """Keep a background probe from competing with the owned source's startup."""
        source = getattr(self, "store_source", None)

        def eligible():
            return (sid != self.current_session_id and self.account_states.get(sid) == "verified"
                    and self.page_states.get(sid, (None,))[0] == "ready"
                    and sid not in self._identity_pending
                    and not NativeReceptionUI._strict_account_probe(self, sid))

        try:
            if not eligible():
                return ""
            now = time.monotonic()
            poll = getattr(source, "has_fresh_account_poll", None)
            if callable(poll) and poll(sid, now - _PERIODIC_ACCOUNT_POLL_MAX_AGE_SECONDS) is True:
                return "VERIFIED" if eligible() else ""
            startup = getattr(source, "startup_account_observation", None)
            if callable(startup) and eligible():
                observation = startup(sid, now)
                if (type(observation) is tuple and len(observation) == 3
                        and observation[0] == "PENDING" and eligible()):
                    return "START_PENDING"
        except Exception:
            pass
        return ""

    def _probe_account_identity(self, sid, browser):
        """Account-only reads never arm AI or inspect customer message bodies."""
        if (self._disposed or sid in self._deleting_sessions or self._host_lock_failed or not self._identity_probe_enabled
                or getattr(browser, "_disposed", False) or sid in self._identity_pending
                or self.browsers.get(sid) is not browser
                or self.page_states.get(sid, ("", ""))[0] not in {"ready", "loading"}
                or getattr(browser, "current_route_kind", "") != "chat_url"):
            return
        try:
            from core.reception_dom import build_account_identity_script, normalize_account_identity
            from core.reception_routes import reception_page_kind
            session = self.registry.get(sid)
            if type(session) is not dict:
                return
            # The embedded merchant page is now itself the identity source:
            # build_account_identity_script("pinduoduo") reads the live window
            # globals, so DOM identity probing must run for pinduoduo too. This
            # is what flips account_states[sid] to "verified" and lets the
            # owned store source/runtime admit the embedded-page delivery.
            requested_loading = self.page_states[sid][0] == "loading"
            binding_keys = ("platform", "identity_verified", "shop_id", "user_id")
            binding = tuple(session.get(key) for key in binding_keys)
            verified_at_request = (not requested_loading and self.account_states.get(sid) == "verified"
                                   and binding[1] is True and all(isinstance(v, str) and v.strip() for v in binding[2:]))
            if requested_loading and (session.get("identity_verified") is not True
                    or any(type(session.get(key)) is not str or not session[key].strip() for key in ("shop_id", "user_id"))):
                return
            page = browser.view.page()
            profile = getattr(browser, "profile", None)
            if (requested_loading or profile is not None) and (profile is None or page.profile() is not profile):
                return
            # Production pages expose their actual URL/profile. Older injected
            # ready-only test browsers can omit them; loading recovery cannot.
            url = page.url().toString() if callable(getattr(page, "url", None)) else None
            if (requested_loading or url is not None) and reception_page_kind(session, url) != "chat_url":
                return
            epoch = self._identity_epochs.get(sid, 0)
            probe_timeout_ms = _account_probe_read_timeout_ms(self, sid, page, session["platform"])
            requested_at = time.monotonic()
            token = object()
            self._identity_pending[sid] = token

            def current():
                return (not self._disposed and not self._host_lock_failed and self._identity_probe_enabled
                    and not getattr(browser, "_disposed", False) and self.browsers.get(sid) is browser
                    and browser.view.page() is page and self._identity_epochs.get(sid, 0) == epoch
                    and self.page_states.get(sid, ("", ""))[0] in {"ready", "loading"}
                    and (profile is None or (getattr(browser, "profile", None) is profile and page.profile() is profile))
                    and (url is None or (page.url().toString() == url and reception_page_kind(session, url) == "chat_url"))
                    and getattr(browser, "current_route_kind", "") == "chat_url")

            def cancel_pending_avatar():
                # Identity grace keeps reception running, but an in-flight
                # avatar lookup must not publish after this probe failed.
                try:
                    platform = session.get("platform")
                    if platform == "pinduoduo":
                        bindings = getattr(self, "_pdd_avatar_bindings", {})
                        cancel = getattr(self, "_cancel_pdd_shop_avatar", None)
                        if sid in bindings and callable(cancel):
                            bindings.pop(sid, None)
                            cancel(sid, clear_cached=False, transient=True)
                    elif platform == "douyin":
                        bindings = getattr(self, "_douyin_avatar_bindings", {})
                        cancel = getattr(self, "_cancel_douyin_shop_avatar", None)
                        if sid in bindings and callable(cancel):
                            bindings.pop(sid, None)
                            cancel(sid, transient=True)
                except Exception:
                    pass  # Optional avatar work must not change reception state.

            def probe_failed(stage, state_before, waiting_start=None, *, conflicting_identity=False):
                cancel_pending_avatar()
                strict = NativeReceptionUI._strict_account_probe(self, sid)
                if stage == "DEADLINE" and not strict and self.account_states.get(sid) == "verified":
                    confirmation = None
                    start_wait = None
                    try:
                        store_source = getattr(self, "store_source", None)
                        check = getattr(store_source, "has_fresh_account_poll", None)
                        if callable(check) and check(sid, requested_at) is True:
                            confirmation = "poll"
                        elif session["platform"] == "douyin":
                            read_start = getattr(store_source, "startup_account_observation", None)
                            observation = read_start(sid, requested_at, waiting_start) if callable(read_start) else None
                            if observation is not None:
                                status, run_token, remaining = observation
                                if status == "VERIFIED":
                                    confirmation = "start"
                                elif (status == "PENDING" and waiting_start is None and run_token is not None
                                        and remaining > 0 and self._identity_fail_streak.get(sid, 0) >= 1):
                                    start_wait = (run_token, min(_DOUYIN_START_IDENTITY_RECHECK_MS,
                                                                max(1, int(remaining * 1000))))
                        if confirmation is not None or start_wait is not None:
                            stored = self.registry.get(sid)
                            if type(stored) is not dict or tuple(stored.get(key) for key in binding_keys) != binding:
                                confirmation = start_wait = None
                    except Exception:
                        confirmation = start_wait = None
                    if not current() or sid in self._identity_pending:
                        return
                    strict = NativeReceptionUI._strict_account_probe(self, sid)
                    verified = self.account_states.get(sid) == "verified" and not strict
                    if confirmation is not None and verified:
                        self._identity_fail_streak.pop(sid, None)
                        try:
                            from utils.logger_loguru import get_logger
                            get_logger(__name__).info("account_probe_deadline_confirmed_by_{} platform={}",
                                                      confirmation, session["platform"])
                        except Exception:
                            pass
                        return
                    if start_wait is not None and verified:
                        run_token, delay = start_wait
                        recheck_token = object()
                        self._identity_pending[sid] = recheck_token

                        def recheck_start():
                            if self._identity_pending.get(sid) is not recheck_token:
                                return
                            self._identity_pending.pop(sid, None)
                            if current():
                                probe_failed(stage, state_before, run_token)

                        # The original probe token stays retired. This one
                        # rechecks proof without issuing another page call.
                        QTimer.singleShot(delay, recheck_start)
                        try:
                            from utils.logger_loguru import get_logger
                            get_logger(__name__).info("douyin_account_probe_waiting_for_start wait_ms={}", delay)
                        except Exception:
                            pass
                        return
                build_failed = stage == "SCRIPT_BUILD"
                streak = 2 if strict or conflicting_identity or build_failed else self._identity_fail_streak.get(sid, 0) + 1
                keep_previous = False
                if streak == 1 and verified_at_request and self.account_states.get(sid) == "verified":
                    try:
                        stored = self.registry.get(sid)
                        keep_previous = type(stored) is dict and tuple(stored.get(k) for k in binding_keys) == binding
                    except Exception:
                        keep_previous = False
                    if not current() or sid in self._identity_pending:
                        return
                    keep_previous = (keep_previous and self.account_states.get(sid) == "verified"
                                     and not NativeReceptionUI._strict_account_probe(self, sid))
                self._identity_fail_streak[sid] = streak
                # Record the first signal before a synchronous pause or stop
                # can replace it with the resulting receive state.
                try:
                    from utils.logger_loguru import get_logger
                    event = "account_probe_build_error" if build_failed else "account_probe_timeout"
                    get_logger(__name__).warning(
                        "{} platform={} stage={} streak={} kept_verified={}",
                        event, session["platform"], stage, streak, keep_previous)
                except Exception:
                    pass
                if not keep_previous:
                    if self.fleet is not None:
                        self.fleet.capture_page_resume(sid, identity_timeout=True)
                    self._probe_identity_unverified(sid)
                if self.cache_observer:
                    self.cache_observer.invalidate(sid)
                if (not self._disposed
                        and (self.account_states.get(sid), self.page_states.get(sid)) != state_before):
                    self._schedule_refresh()

            def received(raw):
                if self._identity_pending.get(sid) is not token:
                    return
                self._identity_pending.pop(sid, None)
                # 探针回调里只有店铺状态真正变化才重建列表，避免每 15 秒
                # 一次的全量重建与用户切店产生 selection 竞争（抖音店回弹）。
                state_before = (self.account_states.get(sid), self.page_states.get(sid))
                try:
                    if not current():
                        return
                    account_state = raw.get("account_state") if isinstance(raw, dict) else None
                    logged_out = isinstance(account_state, dict) and account_state.get("login_expired") is True
                    if time.monotonic() - requested_at >= probe_timeout_ms / 1000:
                        # A late result can invalidate an old account, but cannot verify one.
                        late_identity = normalize_account_identity(raw, session["platform"])
                        conflict = (late_identity.get("verified") is True
                                    and (late_identity.get("shop_id"), late_identity.get("user_id")) != binding[2:])
                        probe_failed("LATE_CALLBACK", state_before, conflicting_identity=logged_out or conflict)
                        return
                    stored = self.registry.get(sid)
                    if (type(stored) is not dict or stored.get("identity_verified") is not session.get("identity_verified")
                            or tuple(stored.get(key) for key in binding_keys) != binding):
                        self._probe_identity_unverified(sid)
                        if self.cache_observer:
                            self.cache_observer.invalidate(sid)
                        if (self.account_states.get(sid), self.page_states.get(sid)) != state_before:
                            self._schedule_refresh()
                        return
                    identity = normalize_account_identity(raw, session["platform"])
                    prior_expiry = getattr(browser, "_sidebar_expired_login", None)
                    if (logged_out and session["platform"] == "douyin" and binding[1] is True
                            and (identity.get("shop_id"), identity.get("user_id")) == binding[2:]
                            and set(identity.get("diagnostics", ())) ==
                                {"ACCOUNT_LOGIN_EXPIRED", "ACCOUNT_LOGIN_STATE_UNVERIFIED"}):
                        # Feige may keep the chat URL and both account IDs after its login expires.
                        browser._sidebar_expired_login = (page, epoch, *binding[2:])
                    elif prior_expiry is not None and identity.get("verified") is True:
                        browser._sidebar_expired_login = None
                    expiry_changed = prior_expiry != getattr(browser, "_sidebar_expired_login", None)
                    try:
                        from pathlib import Path as _P
                        import time as _t
                        _lp = _P(__file__).resolve().parents[1] / "temp" / "_identity_trace.log"
                        _st = (raw or {})
                        _as = _st.get("account_state", {}) if isinstance(_st, dict) else {}
                        _line = (_t.strftime("%H:%M:%S") + " identity_probe sid=" + str(sid)[:8]
                                 + " verified=" + str(identity.get("verified"))
                                 + " shop=" + str(identity.get("shop_id"))
                                 + " op=" + str(identity.get("user_id"))
                                 + " login_expired=" + repr(_as.get("login_expired"))
                                 + " net_error=" + repr(_as.get("network_error"))
                                 + " diag=" + ",".join(str(d) for d in identity.get("diagnostics", [])) + "\n")
                        with open(_lp, "a", encoding="utf-8") as _f:
                            _f.write(_line)
                    except Exception:
                        pass
                    if identity.get("verified") is not True:
                        cancel_pending_avatar()
                        # 探针返回「未核验」也做宽限：连续两次才降级，避免
                        # 页面/脚本瞬态失败导致的抖动掉线；pilot 守卫期间
                        # 保持立即降级。
                        if logged_out or NativeReceptionUI._strict_account_probe(self, sid):
                            streak = self._identity_fail_streak[sid] = 2
                        else:
                            streak = self._identity_fail_streak.get(sid, 0) + 1
                            self._identity_fail_streak[sid] = streak
                        if streak >= 2:
                            self._probe_identity_unverified(sid)
                    else:
                        # 探针成功，清连续失败计数。
                        self._identity_fail_streak.pop(sid, None)
                        mismatch = ((stored.get("shop_id") and stored["shop_id"] != identity["shop_id"])
                                    or (stored.get("user_id") and stored["user_id"] != identity["user_id"]))
                        if mismatch:
                            # 以扫码登录结果为准（WebView2 迁移重登）：页面里已
                            # 核验的账号就是权威身份，换号重登直接重绑 shop_id/
                            # user_id 而不是判 mismatch 卡死；仅重绑失败（ID
                            # 无效等）才退回旧 mismatch 语义。
                            try:
                                self.registry.rebind_identity(
                                    sid, shop_id=identity["shop_id"], user_id=identity["user_id"])
                                self.account_states[sid] = "verified"
                                # Clear the visual credential before a potentially
                                # reentrant fleet pause; do not change its semantics.
                                try:
                                    self._invalidate_manager_avatar(sid)
                                except Exception:
                                    pass
                            except Exception:
                                self.account_states[sid] = "mismatch"
                                try:
                                    self._invalidate_manager_avatar(sid)
                                except Exception:
                                    pass
                                if self.fleet is not None:
                                    # 重绑失败才按旧语义：只停运行时、保留
                                    # 「想自动回复」偏好，避免把偏好写死 False。
                                    self.fleet.pause([sid], explicit=False)
                                if self.auto_controller:
                                    self._set_auto_enabled(sid, False)
                        elif self.page_states.get(sid, ("", ""))[0] == "loading":
                            if (stored.get("identity_verified") is True
                                    and (stored.get("shop_id"), stored.get("user_id")) == (identity["shop_id"], identity["user_id"])
                                    and type(raw) is dict and raw.get("document_ready") is True):
                                self.page_states[sid] = ("ready", "平台页面与当前账号已独立核验")
                                self.account_states[sid] = "verified"
                            else:
                                self._probe_identity_unverified(sid)
                        else:
                            if not stored.get("identity_verified"):
                                self.registry.bind_verified_identity(sid, {"success": True,
                                    "platform": session["platform"], "shop_id": identity["shop_id"],
                                    "user_id": identity["user_id"]})
                            self.account_states[sid] = "verified"
                    confirmed = identity.get("verified") is True and self.account_states.get(sid) == "verified"
                    if confirmed and self.fleet is not None:
                        self.fleet.identity_probe_verified(sid)
                    if (confirmed and self.shop_labels is not None and current()
                            and self.account_states.get(sid) == "verified"):
                        label_key = (epoch, identity.get("shop_id"), identity.get("user_id"))
                        if self._label_authorizations.get(sid) != label_key:
                            self._label_authorizations[sid] = label_key
                            self.shop_labels.authorize(sid)
                        self.shop_labels.probe(sid, browser)
                    if (identity.get("verified") is True and self.account_states.get(sid) == "verified"
                            and session.get("platform") == "pinduoduo"):
                        try:
                            self._probe_pdd_shop_avatar(sid, browser)
                        except Exception:
                            pass  # Avatar metadata cannot affect account/reception state.
                    if (identity.get("verified") is True and self.account_states.get(sid) == "verified"
                            and session.get("platform") == "douyin"):
                        avatar_probe = getattr(self, "_probe_douyin_shop_avatar", None)
                        if callable(avatar_probe):
                            avatar_probe(sid, browser)
                    elif self.account_states.get(sid) != "verified":
                        avatar_cancel = getattr(self, "_cancel_douyin_shop_avatar", None)
                        if callable(avatar_cancel):
                            avatar_cancel(sid)
                    if self.cache_observer and self.account_states[sid] != "verified":
                        self.cache_observer.invalidate(sid)
                    if sid == self.current_session_id:
                        # A repeated proof may confirm the same account after
                        # the workspace last painted a login or merchant page.
                        # Refresh this presentation independently of the list's
                        # "account or page state changed" rule below.
                        heading_timer = getattr(self, "_workspace_selection_title_timer", None)
                        if (heading_timer is not None and not self._disposed
                                and self.browsers.get(sid) is browser
                                and self._identity_epochs.get(sid, 0) == epoch):
                            heading_timer.start(0)
                        if self.account_states[sid] == "verified":
                            self.status.setText("平台店铺与当前客服身份已核验")
                        elif self.account_states[sid] == "mismatch":
                            self.status.setText("当前账号与本店绑定不一致；自动回复状态待核验，请检查接待状态并为新账号添加独立店铺。")
                            self._restore_auto_controls()
                        elif has_confirmed_login_expiry(browser, self._identity_epochs.get(sid, 0), stored):
                            self.status.setText("飞鸽登录已过期，请在店铺工具中重新登录")
                        else:
                            self.status.setText("当前平台账号状态待核验，请以原生接待页为准")
                    if expiry_changed or (self.account_states.get(sid), self.page_states.get(sid)) != state_before:
                        self._schedule_refresh()
                except Exception:
                    self._probe_identity_unverified(sid)
                    if self.cache_observer:
                        self.cache_observer.invalidate(sid)
                    if (self.account_states.get(sid), self.page_states.get(sid)) != state_before:
                        self._schedule_refresh()

            def expired():
                if self._identity_pending.get(sid) is token:
                    self._identity_pending.pop(sid, None)
                    if not current():
                        return
                    expired_state_before = (self.account_states.get(sid), self.page_states.get(sid))
                    probe_failed("DEADLINE", expired_state_before)

            try:
                source = build_account_identity_script(session["platform"])
                if type(source) is not str or not source.strip():
                    raise ValueError("invalid account identity script")
            except Exception:
                if self._identity_pending.get(sid) is token:
                    self._identity_pending.pop(sid, None)
                    if current():
                        state_before = (self.account_states.get(sid), self.page_states.get(sid))
                        probe_failed("SCRIPT_BUILD", state_before)
                return
            script = "(()=>{try{const r=" + source + ";if(!r||typeof r!=='object')return null;" \
                "const out={};for(const k of ['schema_version','platform','account_identity_verified','identity'," \
                "'identity_sources','account_state','account_diagnostics']){const d=Object.getOwnPropertyDescriptor(r,k);" \
                "if(d&&'value'in d)out[k]=d.value;}out.document_ready=document.readyState==='interactive'||" \
                "document.readyState==='complete';return out;}catch(_){return null;}})()"
            from ui.reception_native_input import run_owned_page_script
            run_owned_page_script(page, script, received, timeout_ms=probe_timeout_ms)
            QTimer.singleShot(probe_timeout_ms, expired)
        except Exception as _err:
            self._identity_pending.pop(sid, None)
            # 同步派发失败（page.runJavaScript 抛异常 = renderer 停顿/页面 busy，
            # 软件渲染下周期性发生）与「探针返回未核验」是两回事：账号已核验时
            # 不能据此立即降级。与账号探测 DEADLINE 路径对齐，用
            # _identity_fail_streak 累计，连续 ≥2 次才降级，避免 ~5 分钟一次的
            # renderer 停顿把 RUNNING 店误判掉线（shop-9 SOURCE_OR_PAGE_NOT_READY）。
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "account_probe_dispatch_error sid={} err={}:{} streak={}",
                    sid[:12], type(_err).__name__, str(_err)[:80],
                    self._identity_fail_streak.get(sid, 0) + 1)
            except Exception:
                pass
            _streak = self._identity_fail_streak.get(sid, 0) + 1
            self._identity_fail_streak[sid] = _streak
            if _streak >= 2 or self.account_states.get(sid) != "verified":
                self._probe_identity_unverified(sid)
            if self.cache_observer:
                self.cache_observer.invalidate(sid)

    def _probe_identity_unverified(self, sid):
        """A transient identity failure must not revive an old pilot permit."""
        cancel_douyin_avatar = getattr(self, "_cancel_douyin_shop_avatar", None)
        if callable(cancel_douyin_avatar):
            cancel_douyin_avatar(sid, transient=True)
        cancel_avatar = getattr(self, "_cancel_pdd_shop_avatar", None)
        if callable(cancel_avatar):
            cancel_avatar(sid, clear_cached=False, transient=True)
        once = getattr(self, "_pilot_once", None)
        if once is not None and sid == once.sid and self.account_states.get(sid) == "verified":
            once.cancel()
        # Deny the current account first, before any synchronous shutdown
        # callback can re-enter an authorization check.
        self.account_states[sid] = "unverified"
        core = self._pilot_core()
        guarded = (getattr(self, "_pilot_guard_sid", "") == sid
                   and getattr(self, "_pilot_guard_token", None) is not None)
        try:
            active = getattr(core, "pilot_active", None)
            pilot = callable(active) and active(sid) is True
        except Exception:
            pilot = guarded
        if not (pilot or guarded):
            return
        # The epoch is monotonic even if a later probe becomes verified again.
        self._identity_epochs[sid] = self._identity_epochs.get(sid, 0) + 1
        self._identity_pending.pop(sid, None)
        try:
            self._set_auto_enabled(sid, False)
        except Exception:
            pass
        finally:
            revoke = getattr(core, "disable_douyin_pilot", None)
            if callable(revoke):
                try:
                    revoke(sid)
                except Exception:
                    pass
        # Reuse the existing stopped/unknown status logic and guard ownership.
        self._refresh_pilot_controls()

    def _auto_capability(self):
        unavailable = {"mode": "unavailable", "can_observe": False, "can_send": False}
        if not self.auto_controller or not self.current_session_id or self._disposed:
            return unavailable
        query = getattr(self.auto_controller, "capability", None)
        if not callable(query):
            return unavailable  # Older injected controllers cannot attest capability.
        try:
            capability = query(self.current_session_id)
            if (not isinstance(capability, dict)
                    or capability.get("mode") not in {"read_only", "send"}
                    or capability.get("can_observe") is not True
                    or capability.get("can_send") is not (capability["mode"] == "send")):
                return unavailable
            if self._store_factory_requested:
                if self.store_runtime is None or self.store_runtime._capable(self.current_session_id) is not True:
                    return unavailable
            return capability
        except Exception:
            return unavailable

    def _pilot_core(self):
        return getattr(getattr(self, "auto_controller", None), "core", None)

    def _pilot_receive_unverified(self, sid):
        source = getattr(self, "store_source", None)
        metadata = getattr(source, "metadata", None)
        if not sid or not callable(metadata):
            return False
        try:
            state = metadata(sid)
            if type(state) is not dict:
                return True
            flag = state.get("receive_result_unverified", False)
            return type(flag) is not bool or flag
        except Exception:
            return True

    def _release_pilot_guard_if_idle(self):
        token, sid = getattr(self, "_pilot_guard_token", None), getattr(self, "_pilot_guard_sid", "")
        if token is None or not sid:
            return True
        try:
            core = self._pilot_core()
            active = getattr(core, "pilot_active", None)
            if not callable(active) or active(sid) is not False:
                return False
            shutdown = getattr(self.auto_controller, "shutdown_state", None)
            state = shutdown(sid) if callable(shutdown) else None
            stopped = type(state) is dict and all(state.get(key) is False for key in
                ("enabled", "pending", "in_flight", "unverified_dispatch"))
            interrupted = (getattr(self, "_pilot_running_sid", "") == sid
                           and not getattr(self, "_disposed", False))
            uncertain = "抖音试运行停止状态或发送结果待核验；确认后再重新开启。 旧消息可能重投或重复回复。"
            if interrupted and (not getattr(self, "_pilot_failure", "") or self._pilot_failure == uncertain):
                self._pilot_failure = ("抖音试运行当前未运行；请检查页面和账号，需接待时重新开启。 旧消息可能重投或重复回复。"
                                       if stopped else uncertain)
                if sid == getattr(self, "current_session_id", ""):
                    self.status.setText(self._pilot_failure)
            if not stopped:
                return False
            from ui.auto_reply.manager import auto_reply_manager
            if auto_reply_manager.release_reception_pilot_guard(token) is not True:
                return False
            self._pilot_guard_token, self._pilot_guard_sid = None, ""
            self._pilot_running_sid = ""
            return True
        except Exception:
            # Failure to read shutdown state is not proof of a completed stop.
            if (getattr(self, "_pilot_running_sid", "") == sid
                    and not getattr(self, "_disposed", False)
                    and not getattr(self, "_pilot_failure", "")):
                self._pilot_failure = "抖音试运行停止状态或发送结果待核验；确认后再重新开启。 旧消息可能重投或重复回复。"
                if sid == getattr(self, "current_session_id", ""):
                    self.status.setText(self._pilot_failure)
            return False

    def _refresh_pilot_controls(self):
        button, notice = getattr(self, "pilot_button", None), getattr(self, "pilot_notice", None)
        if button is None or notice is None:
            return
        # A failed shop transition leaves the visible page association
        # uncertain. Retain the guard until explicit stop or recovery.
        if not getattr(self, "_shop_switch_faulted", False):
            self._release_pilot_guard_if_idle()
        try:
            sid = self.current_session_id
            core = self._pilot_core()
            active = getattr(core, "pilot_active", None)
            running = callable(active) and bool(sid) and active(sid) is True
            held = getattr(self, "_pilot_guard_token", None) is not None
            failure = getattr(self, "_pilot_failure", "")
            receive_unverified = self._pilot_receive_unverified(sid)
            receive_notice = ("实时消息接收结果待核验，请检查平台待回复并核对接待状态。"
                              "状态可能变化，提示消失不代表消息完整。")
            if receive_unverified:
                try:
                    query = getattr(self.auto_controller, "has_unverified_dispatch", None)
                    send_unverified = held or (callable(query) and query(sid) is True)
                except Exception:
                    send_unverified = True
                if send_unverified:
                    receive_notice += " 停止或发送结果待核验；已提交的发送可能完成，不要重复发送。"
            if receive_unverified and failure:
                receive_notice += " " + failure
            notice.setText(receive_notice if receive_unverified else
                           failure or "抖音试运行：可能重投旧消息或重复回复；历史待回复和拼多多未开放。")
            pilot_only = os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"
            fleet_start = getattr(self, "fleet_start_button", None)
            if fleet_start is not None:
                fleet_start.setToolTip(_FLEET_PILOT_START_HELP if pilot_only else _FLEET_START_HELP)
            notice.setVisible(receive_unverified or held or running or bool(failure) or pilot_only)
            if receive_unverified:
                self.status.setText(receive_notice)
            for control in (getattr(self, "all_shops_start_button", None), getattr(self, "fleet_start_button", None)):
                if control is not None and pilot_only:
                    control.setEnabled(False)
            button.setText("停止本店实时试运行" if running else "抖音实时试运行")
            record = self.registry.get(sid) if sid else None
            browser = self.browsers.get(sid) if sid else None
            available = (not self._disposed and self.fleet is not None and self.store_runtime is not None
                and self.auto_controller is not None and type(record) is dict and record.get("session_id") == sid
                and record.get("platform") == "douyin" and record.get("identity_verified") is True
                and record.get("ai_enabled") is True and self.account_states.get(sid) == "verified"
                and self.page_states.get(sid, (None,))[0] == "ready" and browser is not None
                and getattr(browser, "current_route_kind", None) == "chat_url"
                and sid not in self._deleting_sessions and callable(active)
                and callable(getattr(core, "enable_douyin_pilot", None))
                and callable(getattr(core, "disable_douyin_pilot", None))
                and callable(getattr(self.auto_controller, "prepare_douyin_pilot_authority", None)))
            button.setEnabled(bool(running or (not getattr(self, "_shop_switch_faulted", False)
                                              and available and not held and not receive_unverified)))
        except Exception:
            button.setEnabled(False)
            notice.setVisible(getattr(self, "_pilot_guard_token", None) is not None)

    def _stop_douyin_pilot(self, sid):
        self._cancel_pilot_once()
        # An explicit stop must not be reported as an unexpected interruption.
        if getattr(self, "_pilot_running_sid", "") == sid:
            self._pilot_running_sid = ""
        try:
            if self.fleet is not None:
                self.fleet.pause([sid])
        finally:
            core = self._pilot_core()
            revoke = getattr(core, "disable_douyin_pilot", None)
            if callable(revoke):
                revoke(sid)
            self._release_pilot_guard_if_idle()

    def _toggle_douyin_pilot(self):
        if getattr(self, "_shop_switch_faulted", False):
            # This path can also be called by the one-shot controller. Only
            # stop an already active pilot; do not cancel/release its guard
            # merely because a start was requested while the page is locked.
            sid = self.current_session_id
            try:
                active = getattr(self._pilot_core(), "pilot_active", None)
                if sid and callable(active) and active(sid) is True:
                    self._stop_douyin_pilot(sid)
                    self.status.setText("已请求停止本店试运行，请核验停止及发送状态。")
                else:
                    self.status.setText("店铺页面状态未恢复，试运行暂不能启动。")
            except Exception:
                self.status.setText("试运行停止状态待核验，请先核对。")
            return
        once = getattr(self, "_pilot_once", None)
        controlled = once is not None and once._toggling and not once._toggle_entered
        if controlled:
            once._toggle_entered = True
        else:
            self._cancel_pilot_once()
        sid, core = self.current_session_id, self._pilot_core()
        try:
            if not sid or self._disposed or self.fleet is None or self.store_runtime is None:
                return
            active = getattr(core, "pilot_active", None)
            if not callable(active):
                return
            if active(sid) is True:
                self._stop_douyin_pilot(sid)
                if getattr(self, "_pilot_guard_token", None) is not None:
                    self.status.setText("停止请求已提交；已提交的操作仍待核验，可能继续完成")
                else:
                    self.status.setText("本店抖音实时试运行已停止")
                self._refresh_pilot_controls()
                return
            if not controlled:
                # A button click cannot establish the previously approved
                # orphan set or its approved store binding.
                self.status.setText("试运行授权范围未核验，请使用已授权的单店启动流程")
                self._refresh_pilot_controls()
                return
            if self._pilot_receive_unverified(sid):
                self._refresh_pilot_controls()
                return
            record = self.registry.get(sid)
            browser = self.browsers.get(sid)
            if (type(record) is not dict or record.get("session_id") != sid or record.get("platform") != "douyin"
                    or record.get("identity_verified") is not True or record.get("ai_enabled") is not True
                    or self.account_states.get(sid) != "verified" or self.page_states.get(sid, (None,))[0] != "ready"
                    or browser is None or getattr(browser, "current_route_kind", None) != "chat_url"
                    or sid in self._deleting_sessions or self._pilot_guard_token is not None):
                self.status.setText("请先核验抖音店铺、打开聊天页并启用本店 AI")
                return
            matches = [item for item in self.registry.list_sessions() if type(item) is dict
                and item.get("identity_verified") is True
                and (item.get("platform"), item.get("shop_id"), item.get("user_id"))
                    == ("douyin", record.get("shop_id"), record.get("user_id"))]
            if len(matches) != 1 or matches[0].get("session_id") != sid:
                self.status.setText("店铺账号绑定不唯一，试运行未启动")
                return
            from ui.auto_reply.manager import auto_reply_manager
            self._pilot_failure = ""
            token = object()
            if auto_reply_manager.acquire_reception_pilot_guard(token) is not True:
                self.status.setText("旧版客服仍在运行，试运行未启动")
                return
            self._pilot_guard_token, self._pilot_guard_sid = token, sid
            authority = self.auto_controller.prepare_douyin_pilot_authority(sid)
            if authority is None:
                raise ValueError("pilot_authority_unavailable")
            if controlled:
                if not once.permits_enable(sid):
                    raise ValueError("pilot_intent_invalid")
                core.enable_bounded_douyin_pilot(sid, record.get("shop_id"), record.get("user_id"),
                                                  authority, once.intent.approved_legacy_keys)
                if not once.permits_enable(sid):
                    raise ValueError("pilot_intent_cancelled")
            else:
                core.enable_douyin_pilot(sid, record.get("shop_id"), record.get("user_id"), authority)
            if active(sid) is not True:
                raise ValueError("pilot_not_active")
            if controlled and not once.permits_enable(sid):
                raise ValueError("pilot_intent_cancelled")
            self._pilot_running_sid = sid
            self.fleet.start([sid])
            state = self.fleet.store_metadata(sid)
            if (type(state) is not dict or state.get("phase") in {"BLOCKED", "STOP_UNVERIFIED"}
                    and state.get("requested") is not True):
                self._stop_douyin_pilot(sid)
                self.status.setText("本店试运行未启动，请核对账号与发送保护")
                return
            self.status.setText("正在核验本店抖音实时试运行；可能重投旧消息或重复回复")
        except Exception:
            try:
                revoke = getattr(core, "disable_douyin_pilot", None)
                if callable(revoke):
                    revoke(sid)
                self._release_pilot_guard_if_idle()
            except Exception:
                pass
            self.status.setText("抖音实时试运行未启动，请核对店铺连接和保护状态")
        finally:
            self._refresh_pilot_controls()

    def _restore_auto_controls(self):
        self._visible_status_refresh_serial = getattr(self, "_visible_status_refresh_serial", 0) + 1
        serial = self._visible_status_refresh_serial
        sid = self.current_session_id
        epoch = getattr(self, "_shop_card_menu_epoch", None)
        page_epoch = getattr(self, "_embedded_page_epoch", None)
        identity_epoch = getattr(self, "_identity_epochs", {}).get(sid, 0)
        page = getattr(self, "browsers", {}).get(sid)
        binding = self._reception_status_binding(sid) if sid else None
        self._pending_status_candidate = None
        self.reception_review_button.setVisible(self._unverified_send_seen_this_run)
        completed = False
        try:
            result = self._restore_auto_controls_for_shop()
            completed = True
            return result
        finally:
            # Periodic refreshes must not re-enable starts while the visible
            # page and the selected shop cannot be shown consistently.
            if getattr(self, "_shop_switch_faulted", False):
                if not self.auto_reply_button.isChecked():
                    self.auto_reply_button.setEnabled(False)
                self.ai_generation_button.setEnabled(False)
                self._disable_inconsistent_shop_actions()
                self._update_shop_context_warning()
            if (serial == self._visible_status_refresh_serial and sid == self.current_session_id
                    and epoch == getattr(self, "_shop_card_menu_epoch", None)):
                current_binding = self._reception_status_binding(sid) if sid else None
                if (serial == self._visible_status_refresh_serial and sid == self.current_session_id
                        and epoch == getattr(self, "_shop_card_menu_epoch", None)):
                    self._workspace_context = ((sid, epoch, binding)
                                               if binding is not None and current_binding == binding else None)
                    self._visible_auto_status_context = ((sid, epoch, binding, self.auto_status_label.text())
                                                         if completed and binding is not None and current_binding == binding else None)
                    candidate = self._pending_status_candidate
                    try:
                        valid_page = (page is not None and self.browsers.get(sid) is page
                                      and self.pages.currentWidget() is page
                                      and page_epoch == getattr(self, "_embedded_page_epoch", None)
                                      and identity_epoch == getattr(self, "_identity_epochs", {}).get(sid, 0))
                    except (AttributeError, RuntimeError):
                        valid_page = False
                    if (serial == self._visible_status_refresh_serial and sid == self.current_session_id
                            and epoch == getattr(self, "_shop_card_menu_epoch", None)
                            and page_epoch == getattr(self, "_embedded_page_epoch", None)
                            and identity_epoch == getattr(self, "_identity_epochs", {}).get(sid, 0)):
                        if (completed and binding is not None and current_binding == binding and valid_page
                                and type(candidate) is tuple and candidate[:2] == (serial, sid)):
                            self._visible_pending_context = (sid, epoch, page_epoch, identity_epoch, binding, page, candidate[2])
                        else:
                            self._visible_pending_context = None
            self._sync_reception_status_summary()

    def _reception_status_binding(self, sid):
        try:
            from copy import deepcopy
            binding = deepcopy(self._shop_card_binding(self.registry.get(sid)))
            return binding if binding is not None and binding[0] == sid else None
        except Exception:
            return None

    def _toggle_reception_status_summary(self, expanded):
        # The already shop-bound status remains readable in either state.
        # Folding only hides scan details, never the reception warning itself.
        self.reception_status_scroll.setVisible(True)
        self.reception_status_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        if hasattr(self, "reception_pending_toggle"):
            self.reception_pending_toggle.setVisible(bool(expanded))
            self.reception_pending_scroll.setVisible(bool(expanded) and self.reception_pending_toggle.isChecked())

    def _toggle_pending_diagnostic(self, expanded):
        self.reception_pending_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.reception_pending_scroll.setVisible(bool(expanded) and self.reception_status_toggle.isChecked())

    def _status_scroll_range_changed(self, minimum, maximum):
        # Defer layout changes until Qt has finished the rangeChanged event.
        # The timer reads the *current* range, not these possibly stale values.
        if (not getattr(self, '_disposed', False)
                and (maximum > minimum) != self._reception_status_overflows):
            self._reception_overflow_timer.start(0)

    def _apply_status_scroll_range(self):
        if getattr(self, '_disposed', False):
            return
        bar = self.reception_status_scroll.verticalScrollBar()
        self._reception_status_overflows = bar.maximum() > bar.minimum()
        self.reception_status_overflow.setVisible(self._reception_status_overflows)

    def _note_workspace_selection_change(self, *_):
        # The selection model still signals current-item and selection changes
        # when only the list widget's signals are blocked. Do not navigate.
        self._workspace_selection_revision += 1
        if not self._disposed and not self._workspace_selection_title_syncing:
            self._workspace_selection_title_timer.start(0)

    def _refresh_workspace_selection_title(self):
        if self._disposed or self._workspace_selection_title_syncing:
            return
        self._workspace_selection_title_syncing = True
        try:
            mismatch = bool(self.current_session_id and
                            not self._workspace_selection_matches(self.current_session_id))
            if mismatch or self._workspace_selection_mismatch_displayed:
                self._workspace_selection_mismatch_displayed = mismatch
                self._sync_reception_status_summary()
            else:
                self._sync_workspace_title()
        finally:
            self._workspace_selection_title_syncing = False

    def _workspace_selection_matches(self, sid):
        try:
            item = self.shop_list.currentItem()
            if item is None or not item.isSelected():
                return True
            selected = item.data(Qt.ItemDataRole.UserRole)
            return isinstance(selected, str) and (selected == sid or selected.startswith('group:'))
        except (AttributeError, RuntimeError):
            return False

    def _workspace_bound_record(self):
        """Return only the page and record bound to the current status epoch."""
        sid = self.current_session_id
        epoch = getattr(self, '_shop_card_menu_epoch', None)
        context = self._workspace_context
        selection_revision = self._workspace_selection_revision
        if (not sid or self._disposed or getattr(self, '_shop_switch_faulted', False)
                or context is None or context[0] != sid or context[1] != epoch):
            return None
        try:
            if not self._workspace_selection_matches(sid):
                return None
            page = self.browsers.get(sid)
            if page is None or self.pages.currentWidget() is not page:
                return None
            record = self.registry.get(sid)
            binding = self._shop_card_binding(record)
            browser_record = getattr(page, 'session', None)
            if (type(browser_record) is dict and browser_record.get('identity_verified') is True
                    and type(record) is dict and record.get('identity_verified') is True
                    and any(browser_record.get(key) != record.get(key)
                            for key in ('session_id', 'platform', 'shop_id', 'user_id'))):
                return None
            if (binding is None or binding != context[2]
                    or sid != self.current_session_id or epoch != self._shop_card_menu_epoch
                    or self._workspace_context is not context
                    or self.browsers.get(sid) is not page or self.pages.currentWidget() is not page
                    or not self._workspace_selection_matches(sid)
                    or self._workspace_selection_revision != selection_revision
                    or self._disposed or getattr(self, '_shop_switch_faulted', False)):
                return None
            return sid, epoch, page, record
        except Exception:
            return None

    def _sync_workspace_title(self):
        if not hasattr(self, 'workspace_title'):
            return
        sid = self.current_session_id
        epoch = getattr(self, '_shop_card_menu_epoch', None)
        record = self._workspace_bound_record() if sid else None
        # A registry read can synchronously switch shops. The newer refresh is
        # responsible for its own heading; don't overwrite it on return.
        if sid != self.current_session_id or epoch != getattr(self, '_shop_card_menu_epoch', None):
            return
        route, heading_state = None, 'unverified'
        if not sid:
            title = '请选择店铺 · 客服工作台'
            heading_state = 'empty'
        elif (getattr(self, '_embedded_shop_setup', None)
              and self.pages.currentWidget() is self._embedded_shop_setup.get('dialog')):
            title = '店铺基础设置'
            heading_state = 'settings'
        elif record is None:
            title = '店铺状态待核验 · 客服工作台'
        else:
            browser_record = getattr(record[2], 'session', None)
            route = getattr(record[2], 'current_route_kind', '')
            browser_verified = (type(browser_record) is dict and browser_record.get('identity_verified') is True
                                and record[3].get('identity_verified') is True
                                and self.account_states.get(sid) == 'verified'
                                and self.page_states.get(sid, ('', ''))[0] == 'ready'
                                and route == 'chat_url'
                                and all(browser_record.get(key) == record[3].get(key)
                                        for key in ('session_id', 'platform', 'shop_id', 'user_id')))
            name = str(record[3].get('display_name') or '').strip()
            if browser_verified:
                title = (name if name else '店铺名称待核验') + ' · 客服工作台'
                heading_state = 'verified'
            else:
                route_note = {
                    'login': '平台登录页',
                    'merchant': '商家后台',
                    'other': '接待入口待核验',
                }.get(route)
                shop_note = '店铺备注：' + name if name else '客服工作台'
                title = ' · '.join(filter(None, (route_note, '身份待核验', shop_note)))
        self.workspace_title.set_heading(title)
        self._workspace_heading_state = (sid, self._embedded_page_epoch, heading_state, route)
        # Cached pages may not emit titleChanged when selected again.
        view = getattr(record[2], 'view', None) if record else None
        page_title = getattr(view, 'title', None)
        try:
            tooltip = page_title() if callable(page_title) else ''
        except RuntimeError:
            tooltip = ''
        self.status.setToolTip(_literal_tooltip(tooltip) if tooltip else '')
        supported = bool(record and all(callable(getattr(record[2], name, None)) for name in
                                       ('set_page_zoom', 'page_zoom_mode', 'page_zoom_factor')))
        self.page_zoom.setEnabled(supported)
        if hasattr(self, 'generate_button') and hasattr(self, 'copy_button'):
            self._sync_draft_generate_button(bool(record))
            self._sync_draft_copy_button(bool(record))

    def _workspace_zoom_scope(self):
        record = self._workspace_bound_record()
        if record is None:
            return None
        return record[0], record[1], record[2], self._workspace_context[2]

    def _sync_reception_status_summary(self):
        if not hasattr(self, "reception_status_summary"):
            return
        self._pending_status_sync_serial = getattr(self, "_pending_status_sync_serial", 0) + 1
        pending_serial = self._pending_status_sync_serial
        self._sync_workspace_title()
        if pending_serial != self._pending_status_sync_serial:
            return
        sid = self.current_session_id
        epoch = getattr(self, "_shop_card_menu_epoch", None)
        # 「接待状态·待回复」面板已整体隐藏（见 __init__ 的 hide()）：
        # 本店自动接待开关已并入店铺卡片顶行的 AI 开关，此处只同步状态
        # 文本，不再控制面板可见性。
        if (pending_serial != self._pending_status_sync_serial or sid != self.current_session_id
                or epoch != getattr(self, "_shop_card_menu_epoch", None)):
            return
        if not sid:
            self._visible_pending_context = None
            self.reception_pending_detail.setText(_PENDING_DETAIL_UNKNOWN)
            return
        text = "接待状态待核验，请检查平台待回复"
        diagnostic = _PENDING_DETAIL_UNKNOWN
        selection_revision = self._workspace_selection_revision
        if getattr(self, "_shop_switch_faulted", False):
            text = "店铺页面状态待核验，请检查平台待回复"
        elif not self._workspace_selection_matches(sid):
            text = "店铺选择与当前页面不一致，请核对平台"
        else:
            try:
                page = self.browsers.get(sid)
                context = self._visible_auto_status_context
                if page is None or self.pages.currentWidget() is not page:
                    text = "店铺页面未确认，请检查平台待回复"
                elif (context is not None and context[0] == sid
                      and context[1] == epoch):
                    binding = self._reception_status_binding(sid)
                    # Registry reads may synchronously switch shops; never
                    # overwrite a newer shop's summary on return.
                    if (pending_serial != self._pending_status_sync_serial
                            or sid != self.current_session_id or epoch != getattr(self, "_shop_card_menu_epoch", None)
                            or self._visible_auto_status_context is not context):
                        return
                    if (binding is not None and binding == context[2]
                            and self.browsers.get(sid) is page and self.pages.currentWidget() is page):
                        text = context[3]
                        pending = self._visible_pending_context
                        if (type(pending) is tuple and len(pending) == 7
                                and pending[:2] == (sid, epoch)
                                and pending[2] == getattr(self, "_embedded_page_epoch", None)
                                and pending[3] == getattr(self, "_identity_epochs", {}).get(sid, 0)
                                and pending[4] == binding and pending[5] is page):
                            diagnostic = pending[6]
            except (AttributeError, RuntimeError):
                pass
        if pending_serial != self._pending_status_sync_serial or sid != self.current_session_id:
            return
        if (selection_revision != self._workspace_selection_revision
                or not self._workspace_selection_matches(sid)):
            text = "店铺选择或页面状态已变化，请核对平台"
            diagnostic = _PENDING_DETAIL_UNKNOWN
        if diagnostic == _PENDING_DETAIL_UNKNOWN:
            self._visible_pending_context = None
        self.reception_pending_detail.setText(diagnostic)
        if (pending_serial != self._pending_status_sync_serial or sid != self.current_session_id
                or epoch != getattr(self, "_shop_card_menu_epoch", None)):
            return
        detail_width = max(80, self.shops_panel.width() - 52)
        detail_metrics = self.reception_pending_detail.fontMetrics()
        detail_height = detail_metrics.boundingRect(QRect(0, 0, detail_width, 10000),
                                                    int(Qt.TextFlag.TextWordWrap), diagnostic).height() + 6
        self.reception_pending_detail.setMinimumHeight(detail_height)
        self.reception_pending_scroll.setFixedHeight(min(detail_height, detail_metrics.lineSpacing() * 4 + 8))
        if (pending_serial != self._pending_status_sync_serial or sid != self.current_session_id
                or epoch != getattr(self, "_shop_card_menu_epoch", None)):
            return
        self.reception_pending_detail.setToolTip(diagnostic)
        old_text = self.reception_status_detail.text()
        old_shop = getattr(self, '_reception_status_scroll_shop_id', None)
        self.reception_status_detail.setText(text)
        # Keep the complete status available in the panel itself, including
        # multiple independent blockers. Bound its height to retain space for
        # the shop list and clearly disclose when scrolling is needed.
        width = max(80, self.shops_panel.width() - 52)
        metrics = self.reception_status_detail.fontMetrics()
        needed = metrics.boundingRect(QRect(0, 0, width, 10000), int(Qt.TextFlag.TextWordWrap), text).height() + 6
        limit = metrics.lineSpacing() * 4 + 8
        self.reception_status_detail.setMinimumHeight(needed)
        self.reception_status_scroll.setFixedHeight(min(needed, limit))
        if (pending_serial != self._pending_status_sync_serial or sid != self.current_session_id
                or epoch != getattr(self, '_shop_card_menu_epoch', None)):
            return
        self._reception_status_scroll_shop_id = sid
        if old_text != text or old_shop != sid:
            self.reception_status_scroll.verticalScrollBar().setValue(0)
        self.reception_status_toggle.setToolTip(
            text + "\n展开或收起待回复扫描详情；接待状态始终显示。"
            "\n待回复以平台页面为准；显示内容不代表全店覆盖或送达。")

    def _restore_auto_controls_for_shop(self):
        self._refresh_pilot_controls()
        if self.fleet is not None:
            session = self.registry.get(self.current_session_id) if self.current_session_id else None
            # Embedded PDD uses the same owned-store runtime as Douyin. Only
            # older hosts without that runtime read the legacy backend state.
            if (isinstance(session, dict) and session.get("platform") == "pinduoduo"
                    and self.store_runtime is None):
                return self._restore_pdd_fleet_controls(session)
        available = bool(self.auto_controller and self.current_session_id and not self._disposed)
        metadata_sid = self.current_session_id
        metadata_serial = getattr(self, "_visible_status_refresh_serial", None)
        metadata_selection = getattr(self, "_workspace_selection_revision", None)
        metadata_page_epoch = getattr(self, "_embedded_page_epoch", None)
        metadata_identity_epoch = getattr(self, "_identity_epochs", {}).get(metadata_sid, 0)
        def metadata_current():
            return (metadata_sid == self.current_session_id
                    and metadata_serial == getattr(self, "_visible_status_refresh_serial", None)
                    and metadata_selection == getattr(self, "_workspace_selection_revision", None))
        try:
            session = self.registry.get(metadata_sid) if metadata_sid else {}
            if not metadata_current():
                return
            capability = self._auto_capability()
            if not metadata_current():
                return
            mode = capability["mode"]
            platform_name = (session or {}).get("platform_name", "本平台")
            store = self.store_runtime.metadata(metadata_sid) if self.store_runtime else None
            if not metadata_current():
                return
            active_pilot = getattr(self._pilot_core(), "pilot_active", None)
            pilot = callable(active_pilot) and bool(metadata_sid) and active_pilot(metadata_sid) is True
            if not metadata_current():
                return
            armed = (store.get("enabled") is True) if store is not None else (
                available and self.auto_controller.is_enabled(metadata_sid))
            if not metadata_current():
                return
            fleet_state = self.fleet.store_metadata(metadata_sid) if self.fleet is not None else None
            if not metadata_current():
                return
            fleet_unknown = type(fleet_state) is dict and self._fleet_terminal_unknown(fleet_state)
            fleet_running = (type(fleet_state) is dict and not fleet_unknown
                             and fleet_state.get("enabled") is True and fleet_state.get("ready") is True
                             and fleet_state.get("phase") in ("RUNNING", "READY", "ACTIVE"))
            runtime_ready = (type(store) is dict and store.get("enabled") is True and store.get("ready") is True
                             and store.get("phase", "RUNNING") in ("RUNNING", "READY", "ACTIVE"))
            desired = self._fleet_desired(metadata_sid, fleet_state, fallback=armed)
            if not metadata_current():
                return
            self.auto_reply_button.blockSignals(True)
            self.auto_reply_button.setChecked(bool(desired))
            self.auto_reply_button.blockSignals(False)
            self.auto_reply_button.setText("本店自动接待" if self._store_factory_requested else (
                "观察当前会话" if mode == "read_only" else "本店自动回复"))
            # Readiness is the result of a start/preflight, not a prerequisite
            # for requesting it. An authenticated stopped shop must retain its
            # retry entry; the fleet still owns cleanup and send admission.
            unsupported = (type(fleet_state) is dict
                           and fleet_state.get("reason") == "PLATFORM_UNSUPPORTED")
            retryable_source = bool(not unsupported and self._store_factory_requested and self.fleet is not None
                and (session or {}).get("identity_verified") is True
                and self.account_states.get(self.current_session_id) == "verified"
                and type(fleet_state) is dict and not self._fleet_terminal_unknown(fleet_state)
                and self.current_session_id not in self._deleting_sessions)
            self.auto_reply_button.setEnabled(
                available and (desired or (not unsupported and (capability["can_observe"] or retryable_source))))
            self.auto_reply_button.setToolTip(
                "仅本店抖音实时入站；可能重投旧消息或在同一会话重复回复，不处理历史待回复。"
                if pilot else
                ("接收新咨询并核对当前待回复会话；逐客检查最新消息、人工输入和重复发送，JVE 仅提供建议。"
                 if store is not None and type(store.get("pending_replies")) is dict else
                 "接待启用后接收新投递的买家消息；可能包含断线补投，逐条复核最新未回复，JVE 仅提供建议。")
                if self._store_factory_requested else ("仅观察本店当前打开的会话，不自动发送"
                if mode == "read_only" else "按当前平台能力核验；仅处理本店已打开会话的新消息"))
            if unsupported and not desired:
                self.auto_reply_button.setToolTip("该平台尚未接入自动接待，可在平台页面人工处理。")
            elif retryable_source and not desired and (
                    not capability["can_observe"] or (
                        type(store) is dict and store.get("phase") == "PAUSED"
                        and store.get("reason") == "CONTROLLER_PAUSED")):
                self.auto_reply_button.setText("重试本店接待")
                self.auto_reply_button.setToolTip("重新核对本店登录、旧连接清理和消息源；核验通过后才开始接待。发送结果尚未确认时，请核对平台后再操作，避免重复发送。")
            if store is not None and type(store.get("enabled")) is not bool:
                self.auto_reply_button.setText("本店状态待核验")
                self.auto_reply_button.setToolTip("接待状态无法确认；开关仅反映可获取的请求状态，未勾选不代表已关闭，请核对本店接待与平台状态。")
            self.ai_generation_button.blockSignals(True)
            ai_value = (session or {}).get("ai_enabled")
            self.ai_generation_button.setChecked(ai_value is True)
            self.ai_generation_button.blockSignals(False)
            self.ai_generation_button.setEnabled(available and capability["can_send"])
            self.ai_generation_button.setText("AI 生成" if type(ai_value) is bool else "AI 生成（待核验）")
            ai_tip = ("此开关控制 AI 生成偏好。固定规则和兜底另行配置。要停止自动回复，请在接待状态中停止本店接待。"
                if type(ai_value) is bool else "AI 生成偏好未能核验，开关显示不代表当前设置；请核对后重新设置。")
            if self.fleet is not None or self.store_runtime is not None:
                ai_tip += "切换可能请求暂停本店接待，请操作后核对接待状态。"
            self.ai_generation_button.setToolTip(ai_tip)
            self.ai_generation_button.setAccessibleDescription(ai_tip)
            runtime = self.auto_states.get(self.current_session_id, "")
            last_kind, last_detail = self.auto_outcomes.get(metadata_sid, ("", ""))
            if not self._auto_outcome_matches_identity(metadata_sid):
                if runtime == last_detail:
                    runtime = ""
                last_kind, last_detail = "", ""
            # A GENERATING signal records that preparation began, not that a
            # model is still running. Preserve any newer, different status.
            if last_kind == "GENERATING" and runtime == last_detail:
                runtime = ""
            last_unverified_visible = False
            pending_counts = ""
            if not self.current_session_id:
                text = "选择店铺后查看接待能力；自动发送按平台分别核验"
            elif mode == "unavailable":
                if self._store_factory_requested and (session or {}).get("platform") in {"douyin", "pinduoduo"}:
                    text = "全店接待待核验 · 正在核对店铺登录和消息源；可继续平台人工接待"
                else:
                    text = f"{platform_name}原生自动回复尚未接入；可在平台页面人工接待或使用 JVE 辅助"
                uncertain = getattr(self.auto_controller, "has_unverified_dispatch", None)
                has_uncertain = callable(uncertain) and uncertain(metadata_sid) is True
                if not metadata_current():
                    return
                if has_uncertain:
                    text += "；先前已提交操作的结果仍待核验，请核对平台，避免重复发送"
            elif mode == "read_only":
                text = f"{platform_name}只读观察，不自动发送；仅查看本店已打开的当前会话"
                if runtime:
                    text += " · " + runtime
            else:
                if store is not None:
                    pending_replies = store.get("pending_replies")
                    pending_supported = type(pending_replies) is dict and not pilot
                    running = runtime_ready and (fleet_state is None or fleet_running)
                    enabled = store.get("enabled")
                    ready = store.get("ready")
                    if type(enabled) is not bool or (enabled is True and type(ready) is not bool):
                        text = "本店接待状态待核验 · 请检查平台待回复及本店接待状态"
                    elif store.get("phase") == "PAUSED":
                        text = "本店自动接待已暂停 · 请核对登录、人工输入或发送状态后再开启"
                    elif enabled is False:
                        text = ("本店自动接待未开启 · 开启后接收新咨询并核验待回复" if pending_supported else
                                "本店自动接待未开启 · 开启后接收新投递，已加载消息不回补")
                    elif not running:
                        # A soft pause keeps fleet intent and the runtime phase.
                        # Describe the listener without implying a stop or start.
                        text = ("本店接待已开启 · 消息监听待核验"
                                if fleet_running and store.get("phase") == "RUNNING"
                                and store.get("source_started") is False else
                                "本店接待启动中 · 正在建立消息监听")
                    else:
                        text = ("本店接待运行中 · 待回复覆盖范围待核验，JVE 仅提供建议" if pending_supported else
                                "本店接待运行中 · 新投递消息自动处理，JVE 仅提供建议")
                        kind, detail = last_kind, last_detail
                        if store.get("focus_pending") is True:
                            text = "本店接待运行中 · 正在核对客户会话"
                        elif store.get("in_flight") is True:
                            # In-flight includes session focus and preparation;
                            # neither it nor an old GENERATING event proves a
                            # model is still running on the current task.
                            text = "本店接待运行中 · 消息处理中"
                        elif store.get("reason") == PDD_CONSULTATION_REVIEW_REASON:
                            text = "本店接待运行中 · 有售后咨询卡待人工核对，请查看平台待回复"
                        elif store.get("reason") == PDD_ORDER_CONFIRMATION_REVIEW_REASON:
                            text = "本店接待运行中 · 有订单确认卡待人工核对，请查看平台待回复"
                        elif store.get("reason") == PDD_SILENT_RECOMMENDATION_REVIEW_REASON:
                            text = "本店接待运行中 · 有会话受平台回复限制，请到拼多多工作台查看"
                        elif kind == "SENT":
                            text = "本店接待运行中 · 最近一次回复已获平台确认"
                        elif kind == "SENT_UNVERIFIED":
                            # Guard expiry permits recovery, not a delivery confirmation.
                            text = "本店接待运行中 · 最近一次发送或保护结果待核验，请核对平台"
                            last_unverified_visible = True
                        elif kind == "ANSWER_PRESENT":
                            text = "本店接待运行中 · 平台已有回复，发送方未核实，请核对"
                        elif kind in {"DRAFT_REVIEW", "NOT_SENT", "CANCELLED", "ERROR", "SKIPPED"}:
                            # The shared legacy controller also formats a
                            # current-chat idle message. In an owned-store run
                            # that wording does not describe the source scope.
                            detail = ("没有可处理的新消息" if detail == "仅观察本店页面当前打开的会话；没有可处理的新消息"
                                      else detail)
                            text = "本店接待运行中 · 最近一轮：" + detail
                        # A confirmed single reply never proves that all
                        # platform pending conversations were enumerated.
                        if not pilot and "待回复覆盖范围待核验" not in text:
                            text += " · 待回复覆盖范围待核验"
                        if pending_supported:
                            count, queued = pending_replies.get("candidate_count"), store.get("queued")
                            pending_phase = pending_replies.get("phase")
                            batch_valid = _pending_scan_detail(store) != _PENDING_DETAIL_UNKNOWN
                            if pending_phase == "SOURCE_MANAGED":
                                text += " · 平台页面待回复由消息源逐条核验（仅已加载部分）"
                            elif isinstance(pending_phase, str) and pending_phase in {"UNVERIFIED", "READ_TIMEOUT"}:
                                text += " · 待回复状态暂未核实"
                            elif isinstance(pending_phase, str) and pending_phase in _PENDING_PROGRESS_TEXT:
                                text += f" · {_PENDING_PROGRESS_TEXT[pending_phase]}"
                            elif isinstance(pending_phase, str) and pending_phase in {"PARTIAL", "PARTIAL_UNIDENTIFIED_SCAN"}:
                                text += " · 已加载会话部分待回复状态未核实"
                            elif (pending_phase == "READY" and batch_valid and type(count) is int and count >= 0
                                    and type(queued) is int and queued >= 0):
                                pending_counts = f" · 已加载会话待回复候选 {count} · 当前队列 {queued}"
                            else:
                                text += " · 已加载会话待回复状态暂未核实"
                            blocked = pending_replies.get("last_blocked_count")
                            if (batch_valid and isinstance(pending_phase, str)
                                    and pending_phase in {"READY", "PARTIAL"}
                                    and type(blocked) is int and blocked > 0):
                                pending_counts += f" · 上次扫描 {blocked} 条候选提交受阻（不含去重），状态可能已变化，请核对"
                else:
                    text = runtime or "自动回复未开启 · 仅处理本店已打开会话的新消息，发送前仍需核验"
            if type(fleet_state) is dict and (fleet_state.get("reconnecting") is True
                    or fleet_state.get("phase") == "RECONNECTING"
                    or fleet_unknown
                    or fleet_state.get("dispatch_pending") is True
                    or fleet_state.get("in_flight") is True
                    or fleet_state.get("enabled") is not True
                    or fleet_state.get("ready") is not True
                    or fleet_state.get("recovery_phase") == "BLOCKED"):
                text = self._fleet_store_text(fleet_state)
            if isinstance(store, dict) and store.get("phase") == "PAUSED":
                pause_reason = store.get("reason")
                if pause_reason in {"FOCUS_RECHECK_REJECTED", "FOCUS_START_REJECTED", "FOCUS_START_FAILED"}:
                    text = self._focus_pause_text()
                elif pause_reason == "SCOPE_OR_CONTROLLER_CHANGED":
                    text += " · 接待范围或控制状态复核未通过，请核对当前店铺和接待页"
                elif pause_reason == "SOURCE_START_REJECTED":
                    text += " · 消息源未能启动，接待已暂停"
                elif pause_reason == "CONTROLLER_PAUSED":
                    signal = store.get("controller_pause_signal")
                    detail = {
                        "ERROR": "接待控制器报告错误，接待已暂停",
                        "UNAVAILABLE": "接待控制器暂不可用，接待已暂停",
                        "PAUSED": "接待控制器已发出暂停信号",
                    }.get(signal) if type(signal) is str else None
                    text += " · " + (detail or "接待控制器已暂停，具体原因待核验")
            unverified_now = False
            unverified_unknown = False
            late_result = None
            if self.store_runtime is not None:
                uncertain = getattr(self.auto_controller, "has_unverified_dispatch", None)
                if not callable(uncertain):
                    uncertain = lambda _sid: None
                pending = (type(fleet_state) is dict and fleet_state.get("dispatch_pending") is True
                           and not self._fleet_terminal_unknown(fleet_state))
                unverified_result = uncertain(metadata_sid)
                unverified_now = unverified_result is True
                unverified_unknown = type(unverified_result) is not bool
                if not metadata_current():
                    return
                if unverified_now and not pending:
                    text = "已提交的操作结果待核验，可能仍会完成，无法保证撤回；请核对平台，避免重复发送。后续接待等待核验。"
                    # Keep pause available while armed; an unresolved stopped
                    # run cannot be presented as an ordinary restart action.
                    self.auto_reply_button.setEnabled(bool(desired) and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") != "1")
                    if not desired:
                        self.auto_reply_button.setText("本店待核验")
                        self.auto_reply_button.setToolTip("本店上一条发送结果尚未确认，当前暂不能重新开启；请核对平台，避免重复发送。其他店铺的接待状态请分别核对。")
            if unverified_now or (type(fleet_state) is dict and (
                    self._fleet_terminal_unknown(fleet_state)
                    or fleet_state.get("reason") == "STORE_DELIVERY_UNVERIFIED")):
                self.reception_review_button.show()
                if not metadata_current():
                    return
            if last_kind == "SENT_UNVERIFIED":
                # Fleet state can change without confirming the last outcome.
                warning = "最近一次发送或保护结果待核验"
                if warning not in text:
                    text += " · " + warning + "，请核对平台"
                last_unverified_visible = True
            if pilot:
                text = "抖音实时试运行（可能重投旧消息或重复回复；不处理历史待回复） · " + text
            if os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
                self.auto_reply_button.setEnabled(False)
            self.auto_reply_button.setAccessibleDescription(self.auto_reply_button.toolTip())
            preserve = (last_unverified_visible or
                        (type(fleet_state) is dict and self._preserve_delivery_status(fleet_state)))
            if type(fleet_state) is dict:
                # Keep an independently observed, actionable blocker or
                # processing state alongside the receive warning. Do not add
                # an old preflight "ready" result for an explicit pause.
                phase, reason = fleet_state.get("phase"), fleet_state.get("reason")
                blocked = (type(phase) is str and phase in {"PAUSED", "BLOCKED"}
                           and type(reason) is str and bool(reason)
                           and reason != "EXPLICIT_PAUSE"
                           and (fleet_state.get("enabled") is not True
                                or fleet_state.get("ready") is not True))
                reconnecting = fleet_state.get("reconnecting") is True or phase == "RECONNECTING"
                preserve = preserve or blocked or reconnecting or fleet_state.get("in_flight") is True
            if self.store_runtime is not None:
                preserve = preserve or unverified_now or unverified_unknown
            text = self._receive_display_text(metadata_sid, text, preserve=preserve)
            if not metadata_current():
                return
            if self.store_runtime is not None:
                late_result = uncertain(metadata_sid)
                unverified_after_receive = late_result is True
                if not metadata_current():
                    return
                if unverified_unknown or type(late_result) is not bool:
                    text = text.replace("最近一次回复已获平台确认", "先前回复已确认，当前发送状态待核验")
                    text += "；发送状态待核验，请核对平台，避免重复发送。"
                    if not desired:
                        self.auto_reply_button.setEnabled(False)
                        self.auto_reply_button.setText("本店待核验")
                        self.auto_reply_button.setToolTip("发送状态无法确认，请核对平台后再操作，避免重复发送。")
                    self.auto_reply_button.setAccessibleDescription(self.auto_reply_button.toolTip())
                elif unverified_after_receive and not unverified_now and not pending:
                    text = text.replace("最近一次回复已获平台确认", "先前回复已确认，新的发送结果待核验")
                    text += "；已提交的操作结果待核验，可能仍会完成，无法保证撤回；请核对平台，避免重复发送。后续接待等待核验。"
                    self.auto_reply_button.setEnabled(bool(desired) and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") != "1")
                    if not desired:
                        self.auto_reply_button.setText("本店待核验")
                        self.auto_reply_button.setToolTip("本店上一条发送结果尚未确认，当前暂不能重新开启；请核对平台后再操作，避免重复发送。")
                    self.auto_reply_button.setAccessibleDescription(self.auto_reply_button.toolTip())
            if "最近一次回复已获平台确认" in text:
                text += "（平台出站，买家收件待核对）"
            text = _with_ai_preference_notice(
                text, session, type(store) is dict and store.get("enabled") is True and store.get("ready") is True)
            self.auto_status_label.setText(text)
            self._sync_auto_review_button(metadata_sid)
            self._refresh_risk_review_badge()
            # Read the source after the existing controls are refreshed. The
            # extra read can switch pages or re-enter with a newer snapshot.
            if metadata_current():
                try:
                    source_state = self.store_source.metadata(metadata_sid) if self.store_source is not None else {}
                except Exception:
                    source_state = None
                # Retain compatibility with older sources that omit these
                # fields, while respecting explicit source transitions.
                source_ready = (type(source_state) is dict and source_state.get("phase", "ACTIVE") == "ACTIVE"
                                and source_state.get("ready", True) is True
                                and source_state.get("receive_result_unverified", False) is False)
                healthy = (fleet_running and runtime_ready and source_ready
                           and fleet_state.get("reconnecting") is not True
                           and fleet_state.get("recovery_phase") != "BLOCKED"
                           and fleet_state.get("in_flight") is not True
                           and fleet_state.get("dispatch_pending") is not True
                           and not unverified_now and not unverified_unknown
                           and (self.store_runtime is None or late_result is False))
                if (metadata_current() and metadata_page_epoch == getattr(self, "_embedded_page_epoch", None)
                        and metadata_identity_epoch == getattr(self, "_identity_epochs", {}).get(metadata_sid, 0)):
                    diagnostic = (_pending_scan_detail(store)
                                  if (session or {}).get("platform") == "douyin" and not pilot and healthy
                                  else _PENDING_DETAIL_UNKNOWN)
                    if (healthy and not pilot and (session or {}).get("platform") == "douyin"
                            and type(store) is dict and store.get("enabled") is True and store.get("ready") is True):
                        pending = store.get("pending_replies")
                        phase = pending.get("phase") if type(pending) is dict else None
                        if isinstance(phase, str) and phase in _PENDING_PROGRESS_TEXT:
                            diagnostic = _PENDING_PROGRESS_TEXT[phase] + "。当前无本轮扫描统计。"
                    self._pending_status_candidate = (metadata_serial, metadata_sid, diagnostic)
                    if self.auto_status_label.text() == text:
                        display = text
                        if not source_ready and display.startswith("本店接待运行中"):
                            detail = display.removeprefix("本店接待运行中").removeprefix(" · 新投递消息自动处理")
                            display = "本店接待已开启 · 消息监听待核验" + detail
                        if pending_counts and healthy:
                            display += pending_counts
                        elif pending_counts and display.startswith(("本店接待运行中", "本店接待已开启")):
                            display += " · 已加载会话待回复状态暂未核实"
                        if display != text:
                            self.auto_status_label.setText(display)
        except Exception:
            if not metadata_current():
                return
            self.auto_reply_button.setEnabled(False)
            self.ai_generation_button.setEnabled(False)
            self.auto_reply_button.setText("本店状态待核验")
            self.ai_generation_button.setText("AI 生成（待核验）")
            error_tip = "接待状态暂不可用，请核对本店接待和平台页面。"
            for button in (self.auto_reply_button, self.ai_generation_button):
                button.setToolTip(error_tip)
                button.setAccessibleDescription(error_tip)
            self.auto_status_label.setText("本店自动回复设置暂不可用，平台页面保持打开")

    def _capture_shop_action_scope(self):
        """Capture navigation ownership without the reception stop-only exception."""
        from copy import deepcopy
        sid = self.current_session_id
        epoch = getattr(self, "_shop_card_menu_epoch", None)
        page_epoch = getattr(self, "_embedded_page_epoch", None)
        selection_revision = self._workspace_selection_revision
        try:
            if (self._disposed or getattr(self, "_shop_switch_faulted", False)
                    or type(sid) is not str or not sid or sid in self._deleting_sessions):
                return None
            page = self.pages.currentWidget()
            browser = self.browsers.get(sid)
            record = self.registry.get(sid)
            if (type(record) is not dict or record.get("session_id") != sid
                    or type(record.get("platform")) is not str or not record["platform"]
                    or browser is None or page is not browser):
                return None
            binding = deepcopy(self._shop_card_binding(record))
            scope = (sid, epoch, page_epoch, page, browser, binding, selection_revision)
            return scope if self._shop_action_scope_current(scope) else None
        except Exception:
            return None

    def _shop_action_scope_current(self, scope):
        try:
            sid, epoch, page_epoch, page, browser, binding, selection_revision = scope
            def unchanged():
                def fields_match():
                    return (not self._disposed and not getattr(self, "_shop_switch_faulted", False)
                            and self.current_session_id == sid and sid not in self._deleting_sessions
                            and self._shop_card_menu_epoch == epoch and self._embedded_page_epoch == page_epoch
                            and self._workspace_selection_revision == selection_revision
                            and self._workspace_selection_matches(sid))
                if not fields_match() or page is not browser:
                    return False
                if self.browsers.get(sid) is not browser or not fields_match():
                    return False
                if self.pages.currentWidget() is not page or not fields_match():
                    return False
                return self.browsers.get(sid) is browser and fields_match()
            if binding is None or not unchanged():
                return False
            record = self.registry.get(sid)
            return (type(record) is dict and record.get("session_id") == sid
                    and type(record.get("platform")) is str and bool(record["platform"])
                    and self._shop_card_binding(record) == binding and unchanged())
        except Exception:
            return False

    def _capture_reception_press(self):
        """Capture only UI ownership; this never starts or stops reception."""
        sid = self.current_session_id
        epoch = getattr(self, "_shop_card_menu_epoch", None)
        page_epoch = getattr(self, "_embedded_page_epoch", None)
        checked = self.auto_reply_button.isChecked()
        selection_revision = self._workspace_selection_revision
        try:
            page = self.pages.currentWidget()
        except Exception:
            return (None, None, None, None, None, checked, selection_revision)
        try:
            binding = self._shop_card_binding(self.registry.get(sid)) if sid else None
        except Exception:
            binding = None
        if hasattr(self, "reception_scope_warning"):
            self.reception_scope_warning.hide()
        if (hasattr(self, "reception_press_warning")
                and self.reception_press_warning.property("warningKind") == "stale"):
            self.reception_press_warning.hide()
            self.reception_warning_scroll.hide()
        try:
            same_page = self.pages.currentWidget() is page
        except Exception:
            same_page = False
        if (sid != self.current_session_id or epoch != getattr(self, "_shop_card_menu_epoch", None)
                or page_epoch != getattr(self, "_embedded_page_epoch", None) or not same_page
                or selection_revision != self._workspace_selection_revision
                or not self._workspace_selection_matches(sid)):
            return (None, None, None, None, None, checked, selection_revision)
        return (sid, epoch, page_epoch, page, binding, checked, selection_revision)

    def _reception_press_is_current(self, scope):
        sid, epoch, page_epoch, page, binding, checked, selection_revision = scope
        if (not sid or self._disposed or sid != self.current_session_id
                or epoch != getattr(self, "_shop_card_menu_epoch", None)
                or page_epoch != getattr(self, "_embedded_page_epoch", None)
                or selection_revision != self._workspace_selection_revision
                or not self._workspace_selection_matches(sid)
                or checked != self.auto_reply_button.isChecked()):
            return False
        try:
            current_page = self.pages.currentWidget()
        except Exception:
            return False
        try:
            current_binding = self._shop_card_binding(self.registry.get(sid))
        except Exception:
            current_binding = None
        try:
            final_page = self.pages.currentWidget()
        except Exception:
            return False
        if (sid != self.current_session_id or epoch != getattr(self, "_shop_card_menu_epoch", None)
                or page_epoch != getattr(self, "_embedded_page_epoch", None)
                or self._disposed or current_page is not page or final_page is not page
                or selection_revision != self._workspace_selection_revision
                or not self._workspace_selection_matches(sid)
                or checked != self.auto_reply_button.isChecked()):
            return False
        # A known binding must remain identical. When it cannot be read,
        # preserve the existing stop-only path for the same sid/page/epoch;
        # it remains a request, not confirmation that reception stopped.
        if binding is None:
            return checked and current_binding is None
        return current_binding == binding

    def _reject_stale_reception_press(self):
        warning = self.reception_press_warning
        # A result requiring verification must not be replaced by a transient
        # press warning, including a warning supplied by another UI caller.
        if not warning.isHidden() and warning.property("warningKind") != "stale":
            warning = self.reception_scope_warning
        warning.setProperty("warningKind", "stale")
        warning.setText("店铺或接待状态已变化，请重新确认后操作。")
        warning.show()
        if warning is self.reception_press_warning:
            self.reception_warning_scroll.show()

    def _report_reception_result_uncertain(self, session_id, detail, binding=None):
        # These are UI notices only: retrying an operation cannot verify a
        # previously ambiguous result, even if another shop is now selected.
        sid = session_id if type(session_id) is str and session_id else "未知店铺"
        name = ""
        try:
            record = self.registry.get(sid)
            if (binding is not None and isinstance(record, dict)
                    and record.get("session_id") == sid and self._shop_card_binding(record) == binding
                    and isinstance(record.get("display_name"), str)):
                name = " ".join(record["display_name"].split())
                if len(name) > 80:
                    name = name[:79] + "…"
        except Exception:
            pass
        label = f"{name}（{sid}）" if name else f"店铺标识 {sid}（名称待核验）"
        notices = self._reception_result_warnings.setdefault(sid, [])
        notice = (label, detail)
        if notice not in notices:
            notices.append(notice)
        lines = [f"{label}: {message}" for messages in self._reception_result_warnings.values()
                 for label, message in messages]
        text = "\n".join(lines)
        self.reception_press_warning.setProperty("warningKind", "uncertain")
        self.reception_press_warning.setText(text)
        from html import escape
        self.reception_press_warning.setToolTip("<qt>" + escape(text, quote=True).replace("\n", "<br>") + "</qt>")
        self.reception_press_warning.show()
        self.reception_warning_scroll.show()

    def _reject_stale_shop_action(self):
        self.shop_action_warning.setText("店铺或页面已变化，请重新确认后操作。")
        self.shop_action_warning.show()

    def _clear_shop_action_warning(self):
        self.shop_action_warning.hide()

    def _auto_reply_toggled(self, enabled):
        if enabled and getattr(self, "_shop_switch_faulted", False):
            with QSignalBlocker(self.auto_reply_button):
                self.auto_reply_button.setChecked(False)
            self.auto_reply_button.setEnabled(False)
            self.status.setText("店铺页面状态未恢复，请重新选择店铺后启动接待。")
            return
        self._cancel_pilot_once()
        if enabled and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
            self.status.setText("当前仅允许所选抖音店实时试运行；历史待回复和拼多多未开放")
            self._restore_auto_controls()
            return
        if self.current_session_id in self._deleting_sessions:
            self.status.setText("本店正在删除，自动接待保持暂停")
            self._restore_auto_controls()
            return
        if self.fleet is not None:
            if self.current_session_id and not self._disposed:
                setter = getattr(self.fleet, "set_enabled", None)
                if callable(setter):
                    setter(self.current_session_id, bool(enabled))
                elif enabled:
                    self.fleet.start([self.current_session_id])  # Older injected fleet only.
                else:
                    self.fleet.pause([self.current_session_id])
                self._restore_auto_controls()
            return
        if self._disposed or not self.current_session_id or self.auto_controller is None:
            return
        sid = self.current_session_id
        if enabled and self._auto_capability()["can_observe"] is not True:
            self._restore_auto_controls()
            return
        try:
            self.registry.set_reply_policy(sid, auto_reply_enabled=bool(enabled))
            self._set_auto_enabled(sid, bool(enabled))
        except Exception:
            self._set_auto_enabled(sid, False)
            self.auto_states[sid] = "本店自动回复未启动，请检查配置后重试"
        self._restore_auto_controls()
        self.refresh_sessions()

    def _toggle_shop_auto_reply(self, sid, enabled):
        """店铺卡片上的「本店自动接待」开关：直接启停该店接待。"""
        if self._disposed or not sid or sid in self._deleting_sessions:
            return
        session = self.registry.get(sid)
        if not session:
            return
        active = getattr(self._pilot_core(), "pilot_active", None)
        try:
            pilot = callable(active) and active(sid) is True
            allowed = not enabled or self._session_flags(session).get("verified") is True
        except Exception:
            pilot, allowed = True, False
        if pilot or not allowed:
            self.refresh_sessions()
            return
        if enabled:
            # 重新启用本店：清除人工编辑暂停标记，恢复后再打字可再次暂停。
            self._manual_edit_paused.discard(sid)
        if self.fleet is not None:
            setter = getattr(self.fleet, "set_enabled", None)
            if callable(setter):
                setter(sid, bool(enabled))
            elif enabled:
                self.fleet.start([sid])
            else:
                self.fleet.pause([sid])
        else:
            try:
                self.registry.set_reply_policy(sid, auto_reply_enabled=bool(enabled))
                self._set_auto_enabled(sid, bool(enabled))
            except Exception:
                self._set_auto_enabled(sid, False)
        self.refresh_sessions()

    def _ai_generation_toggled(self, enabled):
        if getattr(self, "_ai_policy_change_in_flight", False):
            return
        self._ai_policy_change_in_flight = True
        try:
            self._apply_ai_generation_toggled(enabled)
        finally:
            self._ai_policy_change_in_flight = False

    def _apply_ai_generation_toggled(self, enabled):
        if getattr(self, "_shop_switch_faulted", False):
            try:
                session = self.registry.get(self.current_session_id)
                if isinstance(session, dict) and type(session.get("ai_enabled")) is bool:
                    with QSignalBlocker(self.ai_generation_button):
                        self.ai_generation_button.setChecked(session["ai_enabled"])
            except Exception:
                pass
            self.ai_generation_button.setEnabled(False)
            self.status.setText("店铺页面状态未恢复，请重新选择店铺后修改 AI 设置。")
            return
        scope = self._capture_reception_press()
        fleet = self.fleet

        def policy_scope_current():
            # Pausing reception may synchronously update its check state.  The
            # shop, page and binding must still be the same afterwards.
            current_scope = (*scope[:5], self.auto_reply_button.isChecked(), scope[6])
            return (scope[4] is not None and self.fleet is fleet
                    and not getattr(self, "_shop_switch_faulted", False)
                    and scope[0] not in self._deleting_sessions
                    and self._reception_press_is_current(current_scope))

        def pause_result_unknown():
            self._restore_auto_controls()
            self._report_reception_result_uncertain(
                scope[0], "已尝试暂停原店铺接待，结果待确认；AI 设置未更改，请重新确认。", scope[4])

        def policy_result_unknown():
            self._restore_auto_controls()
            self._report_reception_result_uncertain(
                scope[0], "AI 设置提交结果及实际生效状态待确认；请重新选择店铺核对。", scope[4])

        def precommit_unknown(detail):
            self._restore_auto_controls()
            self._report_reception_result_uncertain(scope[0], detail, scope[4])

        if not policy_scope_current():
            self._reject_stale_reception_press()
            self._restore_auto_controls()
            return
        try:
            self._cancel_pilot_once()
        except Exception:
            precommit_unknown("AI 设置未提交；接待状态待确认，请重新核对。")
            return
        if not policy_scope_current():
            self._reject_stale_reception_press()
            self._restore_auto_controls()
            return
        if self.current_session_id in self._deleting_sessions:
            self.status.setText("本店正在删除，请等待清理完成")
            self._restore_auto_controls()
            return
        if fleet is not None:
            sid = scope[0]
            if sid and not self._disposed:
                if not enabled:
                    try:
                        fleet.pause([sid])
                    except Exception:
                        pause_result_unknown()
                        return
                    if not policy_scope_current():
                        pause_result_unknown()
                        return
                try:
                    fleet.set_ai_enabled(sid, bool(enabled))
                except Exception:
                    policy_result_unknown()
                    return
                if not policy_scope_current():
                    policy_result_unknown()
                    return
                self._restore_auto_controls()
            return
        if self._disposed or not self.current_session_id or self.auto_controller is None:
            return
        sid = scope[0]
        controller = self.auto_controller
        if enabled:
            try:
                can_send = self._auto_capability()["can_send"] is True
            except Exception:
                precommit_unknown("AI 设置未提交；能力核验暂不可用，请重新核对。")
                return
            if not policy_scope_current() or self.auto_controller is not controller:
                self._reject_stale_reception_press()
                self._restore_auto_controls()
                return
            if not can_send:
                self._restore_auto_controls()
                return
        pause_attempted = False
        policy_attempted = False
        try:
            if self.store_runtime is not None:
                pause_attempted = True
                self._set_auto_enabled(sid, False)
                if not policy_scope_current() or self.auto_controller is not controller:
                    pause_result_unknown()
                    return
            policy_attempted = True
            self.registry.set_reply_policy(sid, ai_enabled=bool(enabled))
            if not policy_scope_current() or self.auto_controller is not controller:
                policy_result_unknown()
                return
            controller.set_ai_enabled(sid, bool(enabled))
            if not policy_scope_current() or self.auto_controller is not controller:
                policy_result_unknown()
                return
        except Exception:
            if policy_attempted:
                policy_result_unknown()
            elif pause_attempted:
                pause_result_unknown()
            else:
                self._restore_auto_controls()
                self._reject_stale_reception_press()
            return
        self._restore_auto_controls()
        self.refresh_sessions()

    def _auto_outcome_matches_identity(self, sid):
        return self._auto_outcome_identity_epochs.get(sid, 0) == self._identity_epochs.get(sid, 0)

    def _has_recent_unverified_outcome(self, sid):
        return (self._auto_outcome_matches_identity(sid)
                and self.auto_outcomes.get(sid, ("", ""))[0] == "SENT_UNVERIFIED")

    def _auto_status_changed(self, session_id, kind, text):
        if self._disposed:
            return
        if kind == "STORE_RECEIPT_CONFIRMED":
            if not self._has_recent_unverified_outcome(session_id):
                return
            kind = "ANSWER_PRESENT"
        first_unverified = kind == "SENT_UNVERIFIED" and not self._unverified_send_seen_this_run
        if kind == "SENT_UNVERIFIED":
            self._unverified_send_seen_this_run = True
            if first_unverified:
                self.reception_run_send_warning.show()
                self.reception_review_button.show()
        self.auto_states[session_id] = str(text)[:500]
        previous_kind = self.auto_outcomes.get(session_id, ("", ""))[0]
        preserve_reply_outcome = kind in {"ARMED", "BASELINE", "PAUSED"} and (
            previous_kind == "SENT_UNVERIFIED"
            or (previous_kind == "ANSWER_PRESENT" and self._auto_outcome_matches_identity(session_id)))
        if not preserve_reply_outcome and kind in {"ARMED", "BASELINE", "PAUSED", "GENERATING", "SENT", "SENT_UNVERIFIED", "ANSWER_PRESENT",
                    "DRAFT_REVIEW", "NOT_SENT", "CANCELLED", "ERROR", "UNAVAILABLE", "SKIPPED"}:
            self.auto_outcomes[session_id] = (kind, str(text)[:500])
            self._auto_outcome_identity_epochs[session_id] = self._identity_epochs.get(session_id, 0)
        if session_id == self.current_session_id or first_unverified:
            self._restore_auto_controls()
        self._schedule_refresh()

    def _focus_pause_text(self):
        reason = ""
        data = {}
        try:
            query = getattr(getattr(self, "store_focus", None), "metadata", None)
            data = query(self.current_session_id) if callable(query) else {}
            failure = data.get("last_failure") if isinstance(data, dict) else None
            value = failure.get("reason", "") if isinstance(failure, dict) else ""
            reason = value if type(value) is str else ""
        except Exception:
            pass
        if reason in {"DEADLINE_EXPIRED", "REQUEST_EXPIRED"}:
            return "会话复核超时，接待已暂停 · 本轮未生成或发送回复"
        action = data.get("last_action_result") if isinstance(data, dict) else None
        if (reason == "LOCAL_REVOKED" and isinstance(failure, dict) and failure.get("phase") == "ACTION"
                and isinstance(action, dict) and action.get("status") == "BLOCKED"
                and action.get("invoked") is False and action.get("reason") == "FOCUS_CURRENT_PAGE_UNVERIFIED"):
            return "当前接待页未通过会话定位校验，接待已暂停 · 本轮未发送"
        checks = data.get("last_read_checks") if isinstance(data, dict) else None
        if (reason == "LOCAL_REVOKED" and failure.get("phase") == "READ"
                and data.get("last_read_result") == "NORMALIZED" and isinstance(checks, dict)
                and all(checks.get(key) is True for key in (
                    "account_verified", "shop_matches", "operator_matches", "document_matches",
                    "customer_matches", "conversation_matches"))
                and (checks.get("composer_empty") is False or checks.get("manual_absent") is False)):
            diagnostics = data.get("last_read_diagnostics")
            if type(diagnostics) is list:
                missing = "COMPOSER_UNAVAILABLE" in diagnostics
                nonempty = "MANUAL_INPUT_PRESENT" in diagnostics
                if missing and not nonempty:
                    return "未读取到回复输入框，接待已暂停 · 请核对当前会话"
                if nonempty and not missing:
                    return "检测到回复输入框有内容，接待已暂停 · 请核对当前会话"
            return "无法确认输入框为空且无人编辑，接待已暂停 · 请核对当前会话"
        if reason in {"LOCAL_REVOKED", "STAMP_CHANGED"}:
            return "店铺或接待页面已变化，接待已暂停 · 请核对当前接待页"
        if reason == "CAPTURE_FAILED":
            return "接待页面状态核验未通过，接待已暂停 · 请核对当前接待页"
        # Preserve an explicit focus failure, even when its private or newer
        # code has no public wording. Runtime rejection is a fallback only.
        if not reason:
            try:
                query = getattr(getattr(self, "store_runtime", None), "metadata", None)
                runtime = query(self.current_session_id) if callable(query) else None
                checks = data.get("last_read_checks") if type(data) is dict else None
                if (type(runtime) is dict and runtime.get("last_focus_rejection") == "ACCOUNT_UNVERIFIED"
                        and type(checks) is dict and checks.get("account_verified") is False):
                    return "发送前账号复核未通过，接待已暂停 · 本轮未发送"
                if (type(runtime) is dict and runtime.get("last_focus_rejection") == "FOCUS_CHANGED"
                        and type(checks) is dict):
                    if checks.get("customer_matches") is False:
                        return "当前客户与待回复客户不一致，接待已暂停 · 本轮未发送"
                    if checks.get("conversation_matches") is False:
                        return "当前会话与待回复会话不一致，接待已暂停 · 本轮未发送"
                    if checks.get("at_latest") is False:
                        return "聊天位置待核验，接待已暂停 · 本轮未发送"
                    if checks.get("is_unreplied") is False:
                        return "当前会话不满足待回复条件，接待已暂停 · 本轮未发送"
            except Exception:
                pass
        return "会话复核未通过，接待已暂停 · 本轮未生成或发送回复"

    def _set_auto_enabled(self, sid, enabled):
        # Backend entry used by DouyinFleetAdapter as well as legacy fakes.
        # UI intent must call fleet.set_enabled, never recurse through here.
        if enabled:
            self._manual_edit_paused.discard(sid)
        if self.store_runtime is not None:
            return self.store_runtime.enable(sid, bool(enabled))
        if self.auto_controller is not None:
            return self.auto_controller.set_enabled(sid, bool(enabled))

    def _fleet_desired(self, sid, state=None, *, fallback=False):
        query = getattr(self.fleet, "desired", None)
        if callable(query):
            return query(sid) is True
        if type(state) is dict and type(state.get("desired")) is bool:
            return state["desired"]
        return fallback is True  # Older injected fleet/controller only.

    def _restore_pdd_fleet_controls(self, session):
        sid = session["session_id"]
        serial = getattr(self, "_visible_status_refresh_serial", None)
        selection = getattr(self, "_workspace_selection_revision", None)
        def current():
            return (getattr(self, "current_session_id", None) == sid
                    and serial == getattr(self, "_visible_status_refresh_serial", None)
                    and selection == getattr(self, "_workspace_selection_revision", None))
        if not current():
            return
        try:
            state = self.fleet.store_metadata(sid)
            if type(state) is not dict:
                raise ValueError("invalid store state")
        except Exception:
            if not current():
                return
            tip = "拼多多接待状态待核验，请核对本店接待和平台页面。"
            for button in (self.auto_reply_button, self.ai_generation_button):
                button.setEnabled(False)
                button.setToolTip(tip)
                button.setAccessibleDescription(tip)
            self.auto_reply_button.setText("本店状态待核验")
            self.ai_generation_button.setText("AI 生成（待核验）")
            self.auto_status_label.setText(tip)
            return
        if not current():
            return
        if self._fleet_terminal_unknown(state) or state.get("reason") == "STORE_DELIVERY_UNVERIFIED":
            self.reception_review_button.show()
            if not current():
                return
        reply_state = {}
        reply_detail_unknown = pending_detail_unknown = True
        try:
            query = getattr(getattr(self.fleet, "pdd", None), "metadata", None)
            raw = query(sid) if callable(query) else None
            if type(raw) is dict:
                expected_types = {"last_reply_phase": str, "last_reply_reason": str,
                                  "draft_available": bool, "in_flight": bool, "pending_replies": dict}
                reply_state = {key: raw[key] for key in expected_types if key in raw}
                phase, reason = raw.get("last_reply_phase"), raw.get("last_reply_reason")
                recognized = (type(phase) is str and type(reason) is str and bool(reason.strip())
                    and (phase in {"HELD", "SENT_UNVERIFIED", "SEND_UNVERIFIED"}
                         or (phase == "SEND_FAILED" and reason == "SUBMISSION_FAILED")
                         or (phase == "CONFIRMED" and reason == "SERVER_HISTORY_CONFIRMED")))
                reply_detail_unknown = not (recognized and all(
                    key not in raw or type(raw[key]) is bool for key in ("draft_available", "in_flight")))
                pending = raw.get("pending_replies")
                pending_detail_unknown = not (type(pending) is dict
                    and type(pending.get("phase")) is str and pending["phase"].strip())
        except Exception:
            pass
        if not current():
            return
        active = self._fleet_desired(sid, state, fallback=state.get("requested") is True)
        if not current():
            return
        for button, checked in ((self.auto_reply_button, active),
                                (self.ai_generation_button, session.get("ai_enabled") is True)):
            button.blockSignals(True)
            button.setChecked(checked)
            button.blockSignals(False)
        bound = isinstance(session.get("legacy_account"), dict)
        self.auto_reply_button.setText("拼多多全店接待")
        self.auto_reply_button.setEnabled(not self._disposed and (bound or active))
        self.ai_generation_button.setEnabled(not self._disposed and bound)
        ai_value = session.get("ai_enabled")
        self.ai_generation_button.setText("AI 生成" if type(ai_value) is bool else "AI 生成（待核验）")
        ai_tip = (("此开关控制 AI 生成偏好。固定规则和兜底另行配置。要停止自动回复，请在接待状态中停止本店接待。"
            if type(ai_value) is bool else "AI 生成偏好未能核验，开关显示不代表当前设置；请核对后重新设置。")
            + "切换可能请求暂停本店接待，请操作后核对接待状态。")
        self.ai_generation_button.setToolTip(ai_tip)
        self.ai_generation_button.setAccessibleDescription(ai_tip)
        text = self._fleet_store_text(state, reply_state)
        if reply_detail_unknown or pending_detail_unknown:
            warning = ("回复及待回复详情暂未核验" if reply_detail_unknown and pending_detail_unknown
                       else "回复详情暂未核验" if reply_detail_unknown
                       else "待回复扫描详情暂未核验")
            text += " · " + warning + "，请核对平台"
        pending_replies = reply_state.get("pending_replies")
        if type(pending_replies) is dict:
            self.auto_reply_button.setToolTip("开启后尝试接收本店新咨询并逐页核对平台待回复；页面候选不代表全部待回复，状态可能变化。DeepSeek 生成回复，JVE 仅提供建议，不拦截发送")
            if state.get("enabled") is True and state.get("ready") is True:
                phase, count = pending_replies.get("phase"), pending_replies.get("candidate_count")
                if type(phase) is str and phase in {"UNVERIFIED", "READ_TIMEOUT"}:
                    if "待回复状态暂未核实" not in text:
                        text += " · 待回复状态暂未核实"
                elif type(phase) is str and phase in {"READING", "VERIFYING", "ADMITTING", "WAIT_IO"}:
                    text += " · 正在核对待回复"
                elif type(phase) is str and phase in {"READY", "WAIT"} and type(count) is int and 0 <= count <= 100:
                    reason = pending_replies.get("reason")
                    if count > 0 and reason == "PDD_PENDING_RUNTIME_NO_ELIGIBLE":
                        text += f" · 单页候选缓存 {count}（非全店待回复） · 本轮无可入队候选"
                    elif count > 0 and reason == "PDD_PENDING_RUNTIME_ELIGIBILITY_REJECTED":
                        text += f" · 单页候选缓存 {count}（非全店待回复） · 最近一次筛选未入队"
                    else:
                        text += f" · 单页候选缓存 {count}（非全店待回复，状态可能变化）"
                        if count == 0:
                            text += " · 请在拼多多接待页查看待回复"
                else:
                    text += " · 待回复状态暂未核实"
        text = _with_ai_preference_notice(
            text, session, type(state) is dict and state.get("enabled") is True and state.get("ready") is True)
        self.auto_status_label.setText(text)
        self._sync_auto_review_button(sid)
        self._refresh_risk_review_badge()

    def _receive_display_warning(self, sid):
        # Display only: never changes admission or resumes the source.
        if self.store_runtime is None:
            return ""
        try:
            metadata = self.store_source.metadata(sid)
            if type(metadata) is not dict:
                raise ValueError("receive_metadata_invalid")
            value = metadata.get("receive_result_unverified", False)
            if type(value) is not bool:
                raise ValueError("receive_metadata_invalid")
            if value:
                failure = metadata.get("last_source_failure")
                detail = ""
                if isinstance(failure, dict):
                    action = failure.get("action")
                    check = failure.get("check")
                    if check == "native_source_callback_timeout":
                        step = {"preflight": "预检", "start": "启动", "poll": "轮询", "stop": "停止"}.get(
                            action if isinstance(action, str) else ""
                        )
                        if step:
                            detail = f"（最近一次{step}回调超时）"
                    elif action == "poll" and check == "native_source_poll_renderer_rejected":
                        diagnostics = failure.get("diagnostics")
                        if isinstance(diagnostics, (list, tuple)) and "INGRESS_NOT_STARTED" in diagnostics:
                            detail = "（最近一次轮询时，当前页面的消息监听尚未启动）"
                        else:
                            detail = "（最近一次轮询被平台页面拒绝）"
                first_failure = metadata.get("receive_unverified_detail")
                if (metadata.get("receive_unverified_cause") == "RECEIVE_MARK_RETIRE"
                        and type(first_failure) is dict and first_failure.get("action") == "stop"):
                    check = first_failure.get("check")
                    if check == "scope_changed":
                        detail = "（接待范围变更）"
                    elif check == "cleanup_scope_unverified":
                        detail = "（停止旧连接时无法核对原接待范围）"
                elif (metadata.get("receive_unverified_cause") == "RECEIVE_MARK_RECEIVED"
                      and type(first_failure) is dict and first_failure.get("action") == "stop"):
                    check = first_failure.get("check")
                    if check == "renderer_panel_pending":
                        detail = "（停止旧连接时，平台待回复列表仍在读取）"
                    elif check == "native_source_result_unverified" and not detail:
                        detail = "（停止接收时返回的消息源状态无法核对）"
                cleanup = ""
                if metadata.get("phase") == "BLOCKED" and metadata.get("cleanup_confirmed") is False:
                    cleanup = "；原接收连接清理尚未确认"
                elif metadata.get('phase') == 'BLOCKED' and metadata.get('cleanup_confirmed') is True:
                    cleanup = '；原接收连接已清理，新接收仍待核验'
                return (f"实时消息接收结果待核验{detail}{cleanup}，请检查平台待回复；"
                        "状态可能变化，提示消失不代表消息完整")
            if metadata.get("ready") is False:
                reason = metadata.get("reason")
                if reason == "CLEANUP_UNCONFIRMED":
                    return "旧接收连接清理待核验，请检查平台待回复"
                if reason == "DECODER_CLEANUP_UNCONFIRMED":
                    return "消息解码连接清理待核验，请检查平台待回复"
            runtime = self.store_runtime.metadata(sid)
            if (type(runtime) is dict and runtime.get("enabled") is False
                    and runtime.get("phase") == "PAUSED"
                    and runtime.get("reason") == "SOURCE_STATUS_UNVERIFIED"):
                return "接收状态读取失败，自动接待已暂停，请检查平台待回复"
            if (type(runtime) is dict and runtime.get("enabled") is False
                    and runtime.get("phase") == "PAUSED"
                    and runtime.get("reason") == "SOURCE_START_REJECTED"):
                rejection = metadata.get("start_rejection")
                if type(rejection) is str:
                    return {
                        "SOURCE_UNAVAILABLE": "消息源暂不可用，请检查平台待回复",
                        "SOURCE_CONTEXT_MISSING": "消息源启动上下文已失效，请核对接待页",
                        "SOURCE_START_BUSY": "消息源已有运行或待完成的请求，请核对接待状态",
                    }.get(rejection, "")
            return ""
        except Exception:
            return "消息接收状态暂不可读取，请检查平台待回复"

    def _receive_display_text(self, sid, base, *, preserve=False):
        warning = self._receive_display_warning(sid)
        return (warning + ("；" + base if preserve else "")) if warning else base

    @staticmethod
    def _preserve_delivery_status(state):
        return (NativeReceptionUI._fleet_terminal_unknown(state)
                or state.get("dispatch_pending") is True
                or (state.get("phase") in {"BLOCKED", "PAUSED", "OFF"}
                    and state.get("recovery_phase") == "BLOCKED")
                or state.get("reason") in {"STORE_DELIVERY_UNVERIFIED", "STORE_GUARD_UNAVAILABLE", "RECORD_LIMIT"})

    @staticmethod
    def _fleet_terminal_unknown(state):
        # A committed send can be pending normal confirmation. Only the fixed
        # pending contract distinguishes it from the unresolved terminal state.
        from types import MappingProxyType
        if type(state) not in (dict, MappingProxyType):
            return True
        for key in ("phase", "reason", "last_reply_phase", "last_reply_reason",
                    "recovery_phase", "recovery_reason", "preflight_phase", "preflight_reason"):
            value = state.get(key)
            if value is not None and type(value) is not str:
                return True
        for key in ("stop_unverified", "unverified_dispatch", "dispatch_pending", "in_flight", "reconnecting"):
            if key in state and type(state[key]) is not bool:
                return True
        return (state.get("stop_unverified") is True
                or state.get("phase") in {"STOP_UNVERIFIED", "SEND_UNVERIFIED"}
                or state.get("last_reply_phase") in {"SENT_UNVERIFIED", "SEND_UNVERIFIED"}
                or state.get("reason") in {"STOP_UNVERIFIED", "DELIVERY_UNVERIFIED"}
                or state.get("preflight_reason") == "STOP_UNVERIFIED"
                or state.get("unverified_dispatch") is True and state.get("dispatch_pending") is not True)

    @staticmethod
    def _fleet_store_text(state, reply_state=None):
        state = dict(state)
        for key in ("phase", "reason", "last_reply_phase", "last_reply_reason",
                    "recovery_phase", "recovery_reason", "preflight_phase", "preflight_reason"):
            value = state.get(key)
            if value is not None and type(value) is not str:
                return "本店接待状态待核验；请核对平台，避免重复发送"
        for key in ("stop_unverified", "unverified_dispatch", "dispatch_pending", "in_flight", "reconnecting"):
            if key in state and type(state[key]) is not bool:
                return "本店接待状态待核验；请核对平台，避免重复发送"
        if state.get("reason") == "DELIVERY_UNVERIFIED":
            detail = "发送结果待核验"
            if state.get("stop_unverified") is True or state.get("phase") == "STOP_UNVERIFIED":
                detail += "，停止状态也待核验"
            return f"{detail}；请核对平台，避免重复发送"
        # A separate reply snapshot cannot resolve an unknown fleet result.
        if NativeReceptionUI._fleet_terminal_unknown(state):
            return "已提交结果或停止状态待核验；请核对平台，避免重复发送"
        reply_conflict = False
        reply_incomplete = False
        if type(reply_state) is dict:
            reply_keys = ("last_reply_phase", "last_reply_reason")
            reply_incomplete = (any(key in reply_state for key in reply_keys)
                                and not all(type(reply_state.get(key)) is str and reply_state[key].strip()
                                            for key in reply_keys))
            reply_conflict = any(
                type(state.get(key)) is str and bool(state[key].strip())
                and type(reply_state.get(key)) is str and bool(reply_state[key].strip())
                and state[key] != reply_state[key]
                for key in ("last_reply_phase", "last_reply_reason")
            )
            for key in ("last_reply_phase", "last_reply_reason"):
                if type(reply_state.get(key)) is str:
                    state[key] = reply_state[key]
            for key in ("draft_available", "in_flight"):
                if type(reply_state.get(key)) is bool and not (key == "in_flight" and state.get(key) is True):
                    state[key] = reply_state[key]
        phase, reason = state.get("phase"), state.get("reason")
        reply_phase, reply_reason = state.get("last_reply_phase"), state.get("last_reply_reason")
        if NativeReceptionUI._fleet_terminal_unknown(state):
            return "已提交结果或停止状态待核验；请核对平台，避免重复发送"
        if reason == "STORE_DELIVERY_UNVERIFIED":
            return "存在发送结果待核验，自动接待暂不启动"
        if reason == "STORE_GUARD_UNAVAILABLE":
            return "发送保护状态暂不可读取，自动接待未启动"
        if reason == "PILOT_OTHER_STORE_DISABLED":
            return "单店试运行期间，其他店铺自动接待暂停"
        if state.get("dispatch_pending") is True:
            if reason == "BACKEND_DELIVERY_PENDING":
                return "本轮接待任务处理中 · 尚未确认送达，请核对平台，避免重复发送"
            return "本轮回复等待平台回执 · 尚未确认送达，请核对平台，避免重复发送"
        if state.get("in_flight") is True:
            if state.get("enabled") is True:
                return "本轮消息处理中 · 未确认前请核对平台，避免重复发送"
            if state.get("enabled") is False:
                return "本轮消息处理状态仍在核对 · 后续接待未启用，请核对平台，避免重复发送"
            return "本轮消息处理状态待核验 · 请核对平台，避免重复发送"
        if state.get("reconnecting") is True or phase == "RECONNECTING":
            detail = {"WAIT_CLEANUP": "等待原连接退出",
                      "WAIT_PROOF": "正在重新核对店铺登录与消息源",
                      "RETRY_WAIT": "等待稍后重连",
                      "PREPARING": "正在重新建立消息连接",
                      "BLOCKED": "恢复条件未通过，请核对店铺状态"}.get(
                          state.get("recovery_phase"), "正在核对连接状态")
            return "本店正在重连 · " + detail + "；可关闭本店接待停止重连"
        if phase in {"OFF", "PAUSED", "BLOCKED"} and state.get("recovery_phase") == "BLOCKED":
            # A previous preflight cannot clear a later recovery blocker.
            phase = "BLOCKED"
        # A stored preflight belongs to an earlier check and must not mask a
        # newer fleet blocker. An explicitly paused store may be checked again.
        use_preflight = ((phase == "OFF" and reason == "NOT_ENABLED")
                         or (phase == "PAUSED" and reason == "EXPLICIT_PAUSE"))
        if use_preflight and state.get("preflight_phase") == "CHECKING":
            return "正在检查本店账号及消息源 · 尚未启用自动回复"
        capacity_reason = (state.get("preflight_reason") if use_preflight
                           and state.get("preflight_phase") == "FAILED" else reason)
        if (state.get("enabled") is not True and type(capacity_reason) is str
                and capacity_reason in {"SESSION_LIMIT", "SHOP_LIMIT", "RECORD_LIMIT"}):
            return ("本店自动接待已暂停 · 当前接待调度器的消息记录容量不足，请核对未回复会话"
                    if capacity_reason == "RECORD_LIMIT" else
                    "本店自动接待未启动 · 当前进程接待容量已满，请核对待确认状态")
        if use_preflight and state.get("preflight_ready") is True and state.get("enabled") is not True:
            return "账号与消息源已就绪 · 可开启本店自动回复"
        if use_preflight and state.get("preflight_phase") == "FAILED" and state.get("enabled") is not True:
            phase, reason = "BLOCKED", state.get("preflight_reason")
        if phase == "PAUSED" and reason in {"FOCUS_RECHECK_REJECTED", "FOCUS_START_REJECTED", "FOCUS_START_FAILED"}:
            return "本店发送前会话复核未通过，接待已暂停 · 请核对平台接待页"
        if phase == "RUNNING" and (state.get("enabled") is not True or state.get("ready") is not True):
            return "本店接待状态待核验 · 请检查平台待回复和接待状态"
        if phase == "RUNNING" and state.get("enabled") is True and state.get("ready") is True:
            if reply_incomplete:
                return "消息监听运行 · 回复详情待核验，请核对平台会话"
            if reply_conflict:
                return "消息监听运行 · 回复状态来源不一致，请核对平台会话"
            if reply_phase == "HELD":
                if reply_reason == "jev_rejected":
                    return "消息监听运行 · 上条为旧版 JVE 留审记录；当前 JVE 仅提供建议"
                detail = {"jev_unavailable": "上条为旧版 JVE 不可用记录；当前 JVE 仅提供建议",
                          "jev_error": "上条为旧版 JVE 异常记录；当前 JVE 仅提供建议",
                          "unverified_action_claim": "候选声称已执行尚未核实的平台操作，未自动发送",
                          "knowledge_unavailable": "上一条候选的商品知识待核对，未自动发送",
                          "policy_rejected": "上一条候选未通过自动回复范围检查，未自动发送",
                          "identity_unverified": "上一条候选的身份待核验，未自动发送",
                          "PENDING_FRESH_PROOF_UNVERIFIED": "待回复状态暂未核实，本轮未自动发送",
                          "SELLER_OUTBOUND_NEWER": "会话已有较新的客服消息，本轮未发送",
                          "NEWER_INBOUND_RECEIVED": "旧候选已因新消息作废，等待最新消息核验",
                          "SCOPE_CHANGED": "上一条候选已因会话状态变化取消，未自动发送",
                          "SCOPE_CHANGED_WHILE_QUEUED": "上一条候选已因接待状态变化取消，未自动发送",
                          "TEXT_REPLY_ONLY": "上一条消息需人工处理，本轮未自动发送"}.get(
                              reply_reason, "上一条处理需人工核对，本轮未自动发送")
                return "消息监听运行 · " + detail
            if reply_phase == "SEND_FAILED" and reply_reason == "SUBMISSION_FAILED":
                return "消息监听运行 · 上一轮发送结果异常，请核对平台会话并人工跟进"
            if reply_phase == "CONFIRMED" and reply_reason == "SERVER_HISTORY_CONFIRMED":
                return "消息监听运行 · 上一条回复已获平台历史确认（平台出站，买家收件待核对）"
            if state.get("draft_available") is True:
                return "消息监听运行 · 有回复草稿可供人工核对"
            return "本店接待运行中 · 生成及送达需另行验证，JVE 仅提供建议"
        if phase in {"PREPARING", "STARTING"}:
            return "正在核对账号、建立本店消息监听；尚未开始自动发送"
        if reason in {"DUPLICATE_ACCOUNT", "SHOP_ALREADY_ACTIVE"}:
            return "同店已有 AI 接待账号，本账号作为备用"
        if phase in {"BLOCKED", "PAUSED"}:
            if state.get("recovery_phase") == "BLOCKED":
                reason = state.get("recovery_reason") or reason
            detail = {"PILOT_OTHER_STORE_DISABLED": "单店试运行期间，其他店铺自动接待暂停",
                      "STORE_DELIVERY_UNVERIFIED": "存在发送结果待核验，自动接待暂不启动",
                      "STORE_GUARD_UNAVAILABLE": "发送保护状态暂不可读取，自动接待未启动",
                      "SOURCE_START_REJECTED": "消息源未能启动，接待已暂停",
                      "CONTROLLER_PAUSED": "接待控制器已暂停，具体原因待核验",
                      "EXPLICIT_PAUSE": "本店接待已暂停",
                      "STORE_GUARD_IDENTITY_UNVERIFIED": "店铺身份尚未核验，自动接待未启动",
                      "PDD_LEGACY_BINDING_REQUIRED": "请在本页面完成店铺扫码登录",
                      "PDD_AUTH_EXPIRED": "拼多多登录已过期，请点重新扫码登录",
                      "PDD_AUTH_FAILED": "拼多多认证未通过，请重新扫码登录",
                      "PDD_ACCOUNT_ENGINE_CONFLICT": "原接待引擎仍在运行，请先暂停该账号",
                      "LOGIN_OR_SOURCE_NOT_READY": "账号或消息来源未就绪，请核对登录",
                      "PDD_ACCOUNT_MISSING_OR_AMBIGUOUS": "登录账号不存在或绑定不唯一，请重新扫码",
                      "SOURCE_OR_PAGE_NOT_READY": "接待页面或消息来源未就绪",
                      "PAGE_LOAD_FAILED": "接待页面加载失败，请重新打开页面",
                      "PLATFORM_UNSUPPORTED": "该平台尚未接入自动接待，可在平台页面人工处理",
                      "IDENTITY_UNVERIFIED": "账号尚未核验",
                      "LIVE_IDENTITY_UNVERIFIED": "当前页面的登录身份未通过核验，请核对店铺与客服账号",
                      "PREFLIGHT_FAILED": "接待预检失败，请检查账号配置",
                      "RECOVERY_BINDING_CHANGED": "店铺绑定已变化，请重新核对账号",
                      "RECOVERY_IDENTITY_REJECTED": "当前登录身份未通过核验",
                      "RECOVERY_STOP_UNVERIFIED": "原接待停止状态待核验，不自动重连",
                      "RECOVERY_CLEANUP_UNCONFIRMED": "原连接退出未确认，不自动重连",
                      "RECOVERY_CAUSE_REJECTED": "本轮暂停需要人工核对，不自动重连",
                      # 2026-11-14 补齐新分类码文案（此前落入兜底文案，用户
                      # 看不到真实被拒原因）；RETRY_WAIT 是自动重试语义。
                      "ACCOUNT_MISMATCH": "当前登录账号与店铺绑定不符，请人工核对",
                      "LOGIN_REQUIRED": "等待平台登录核验 · 选中本店，在店铺工具中打开登录页",
                      "RECEIVE_RESULT_UNVERIFIED": "消息接收结果待核验，自动接待已暂停。请先查看平台待回复列表",
                      "INITIALIZING": "正在初始化接待环境，请稍候",
                      "RECOVERY_RETRY_FAILED": "上次接入尝试失败 · 正在自动重试，无需人工操作",
                      "STARTUP_WAIT_RETRY": "消息源启动超时，接待尚未恢复，请核对接待页",
                      "PREFLIGHT_REJECTED": "接入预检未通过 · 正在自动重试"}.get(reason, "需要核对账号和消息源")
            return "本店未运行 · " + detail
        return "本店自动接待未开启 · 扫码核验后可开启接待"

    def _fleet_changed(self, metadata):
        if self._disposed:
            return
        self._stop_failed_pilot(metadata)
        self._render_fleet_summary(metadata)
        stores = metadata.get("stores", {}) if isinstance(metadata, dict) else {}
        if isinstance(stores, dict):
            ready = {sid for sid, state in stores.items()
                     if isinstance(state, dict) and state.get("platform") == "douyin"
                     and state.get("ready") is True}
            previous = getattr(self, "_douyin_avatar_ready_sids", set())
            self._douyin_avatar_ready_sids = ready
            deferred = getattr(self, "_deferred_douyin_avatar_sids", set())
            newly_ready = ready - previous
            if newly_ready:
                _douyin_avatar_event("ready_queued")
                deferred.update(newly_ready)
            NativeReceptionUI._drain_douyin_avatar_queue(self)
        if self.current_session_id:
            self._restore_auto_controls()
        self._schedule_refresh()

    def _stop_failed_pilot(self, metadata):
        """Retire a definitively failed preflight; never interrupt a live send."""
        sid = getattr(self, "_pilot_guard_sid", "")
        core = self._pilot_core()
        try:
            state = metadata.get("stores", {}).get(sid, {})
            active = getattr(core, "pilot_active", None)
            if (not sid or self._pilot_guard_token is None or not callable(active) or active(sid) is not True
                    or state.get("phase") not in {"BLOCKED", "FAILED"}
                    or state.get("requested") is not False or state.get("enabled") is not False
                    or state.get("ready") is not False or state.get("desired") is not False):
                return
            shutdown = self.auto_controller.shutdown_state(sid)
            if type(shutdown) is not dict or any(shutdown.get(key) is not False for key in
                    ("enabled", "pending", "in_flight", "unverified_dispatch")):
                return
            self._pilot_failure = "本店试运行未启动：接待预检失败，请检查账号和连接。"
            # Revoke first: pause can synchronously emit changed again.
            core.disable_douyin_pilot(sid)
            # A failed preflight is a fault, not the operator's choice: pause
            # without persisting the preference so the self-heal scan retries
            # once the page/source recovers.
            self.fleet.pause([sid], explicit=False)
            self._release_pilot_guard_if_idle()
            self.status.setText(self._pilot_failure)
        except Exception:
            # Preserve the guard if either stop or state cannot be proved.
            return

    def _render_fleet_summary(self, metadata):
        # These are runtime observations, not evidence of received or
        # delivered messages. In particular, a preflight check count is not a
        # substitute for the independent message-source observation.
        report = metadata if type(metadata) is dict else {}
        def count(name):
            value = report.get(name)
            return value if type(value) is int and value >= 0 else None

        ready, total = count("ready"), count("total")
        if total is None or ready is None or ready > total:
            parts = ["接待状态待核验"]
        else:
            parts = [f"接待状态就绪 {ready} / {total} 店"]
            requested = count_requested_reception_stores(report, total)
            if requested is not None and requested > ready:
                parts.append(f"已请求接待 {requested} 店")
        source = count("source_ready")
        if total is None or source is None or source > total:
            parts.append("消息源状态待核验")
        else:
            parts.append(f"已确认消息源就绪 {source} 店（未核验不计入）")
        # Checking and preparing may refer to the same store. Never add the
        # two counters or represent an invalid count as a number of stores.
        for key, text, unknown in (("reconnecting", "重连中", "重连状态待核验"),
                                   ("checking", "检查中", "检查状态待核验"),
                                   ("preparing", "准备中", "准备状态待核验")):
            value = count(key)
            if total is None or value is None or value > total:
                parts.append(unknown)
            elif value:
                parts.append(f"{text} {value} 店")
        parts.append("就绪不代表消息接收或回复送达")
        self.fleet_summary.setText(" · ".join(parts))

    def _store_status_changed(self, session_id, _metadata):
        if not self._disposed:
            if session_id == self.current_session_id:
                self._restore_auto_controls()
            self._schedule_refresh(receive_session=session_id)

    def _store_source_changed(self, session_id):
        if not self._disposed:
            if session_id == self.current_session_id:
                self._restore_auto_controls()
            self._schedule_refresh(receive_session=session_id)

    def _auto_draft_ready(self, session_id, source, candidate, summary):
        if self._disposed:
            return
        binding = self._reception_status_binding(session_id)
        if binding is None or session_id in self._deleting_sessions:
            return
        self._auto_candidate_bindings[session_id] = binding
        self.auto_candidates[session_id] = (str(source)[:12000], str(candidate)[:12000], str(summary)[:1000])
        if session_id == self.current_session_id and not getattr(self, "_shop_switch_faulted", False):
            self.auto_review_button.setEnabled(True)

    def _sync_auto_review_button(self, sid):
        if sid != self.current_session_id:
            return
        candidate = self.auto_candidates.get(sid)
        binding = self._auto_candidate_bindings.get(sid)
        current = self._reception_status_binding(sid) if candidate and binding is not None else None
        if (self._disposed or sid != self.current_session_id
                or self.auto_candidates.get(sid) is not candidate
                or self._auto_candidate_bindings.get(sid) != binding):
            return
        self.auto_review_button.setEnabled(
            current is not None and current == binding and sid not in self._deleting_sessions
            and not getattr(self, "_shop_switch_faulted", False))

    def _show_auto_candidate(self):
        if self._shop_context_blocked():
            return
        sid = self.current_session_id
        candidate = self.auto_candidates.get(sid)
        if not candidate:
            return
        binding = self._auto_candidate_bindings.get(sid)
        current = self._reception_status_binding(sid)
        if self.current_session_id != sid or self.auto_candidates.get(sid) is not candidate:
            return
        if binding is None or binding != current:
            self.auto_candidates.pop(sid, None)
            self._auto_candidate_bindings.pop(sid, None)
            self.auto_review_button.setEnabled(False)
            self.status.setText("店铺绑定已变化或无法核验，请等待本店的新草稿。")
            return
        epoch = self._shop_card_menu_epoch
        dialog = self._build_auto_candidate_dialog(*candidate)
        current = self._reception_status_binding(sid)
        if (self._shop_context_blocked() or self.current_session_id != sid
                or self._shop_card_menu_epoch != epoch or sid in self._deleting_sessions
                or self.auto_candidates.get(sid) is not candidate or current != binding):
            dialog.deleteLater()
            return
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _build_auto_candidate_dialog(self, source, reply, summary):
        """Build the copy-only review surface without opening a modal loop."""
        from PyQt6 import sip
        from ui.theme import TOKENS

        sid = self.current_session_id
        epoch = self._shop_card_menu_epoch
        binding = self._reception_status_binding(sid) if sid else None

        dialog = QDialog(self)
        dialog.setObjectName("autoCandidateDialog")
        dialog.setWindowTitle("本店最近留存草稿 / JVE 建议")
        dialog.resize(640, 520)
        dialog.setMinimumSize(400, 440)
        dialog.setAutoFillBackground(True)
        dialog.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # The application theme makes dialogs transparent; this review surface
        # needs its own opaque background and explicit text contrast.
        dialog.setStyleSheet(f"""
            QDialog#autoCandidateDialog {{ background: {TOKENS.panel}; color: {TOKENS.text}; }}
            QDialog#autoCandidateDialog QLabel {{
                background: transparent; color: {TOKENS.deep_sea_2};
                font-size: 13px; font-weight: 600;
            }}
            QDialog#autoCandidateDialog QPlainTextEdit {{
                background: {TOKENS.mist}; color: {TOKENS.text};
                border: 1px solid {TOKENS.border}; border-radius: 8px;
                padding: 9px; font-size: 14px;
                selection-background-color: {TOKENS.mist_blue};
            }}
            QDialog#autoCandidateDialog QPlainTextEdit#autoCandidateSummary {{
                background: {TOKENS.mist_blue};
            }}
            QDialog#autoCandidateDialog QPushButton {{
                background: {TOKENS.mist_blue}; color: {TOKENS.deep_sea_2};
                border: 1px solid {TOKENS.border}; border-radius: 8px;
                padding: 8px 12px; font-size: 13px;
            }}
            QDialog#autoCandidateDialog QPushButton#autoCandidateCopyReply {{
                background: {TOKENS.blue}; color: {TOKENS.panel}; border-color: {TOKENS.blue};
            }}
            QDialog#autoCandidateDialog QPushButton:focus {{ border-color: {TOKENS.cyan}; }}
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)
        source_label = QLabel("客户问题（可能不是当前买家）")
        source_label.setWordWrap(True)
        layout.addWidget(source_label)
        source_view = QPlainTextEdit(source)
        source_view.setObjectName("autoCandidateSource")
        source_view.setAccessibleName("客户问题")
        source_view.setReadOnly(True)
        source_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        source_view.setMinimumHeight(64)
        layout.addWidget(source_view, 2)
        reply_title = "回复草稿"
        for label in ("未答超时兜底候选", "通用兜底候选"):
            if isinstance(summary, str) and summary.startswith(label + "，发送结果以平台回执为准。"):
                reply_title += " · " + label
                break
        reply_label = QLabel(reply_title + "（不代表已发送或送达）")
        reply_label.setWordWrap(True)
        layout.addWidget(reply_label)
        reply_view = QPlainTextEdit(reply)
        reply_view.setObjectName("autoCandidateReply")
        reply_view.setAccessibleName(reply_title)
        reply_view.setReadOnly(True)
        reply_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        reply_view.setMinimumHeight(84)
        layout.addWidget(reply_view, 2)
        note_title = "草稿说明与 JVE 建议"
        layout.addWidget(QLabel(note_title))
        verdict = QPlainTextEdit(summary or "请结合当前平台会话核对草稿")
        verdict.setObjectName("autoCandidateSummary")
        verdict.setAccessibleName(note_title)
        verdict.setAccessibleDescription("JVE 仅提供建议。发送状态以平台回执为准。")
        verdict.setReadOnly(True)
        verdict.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        verdict.setMinimumHeight(96)
        layout.addWidget(verdict, 3)
        copy_feedback = QLabel()
        copy_feedback.setObjectName("autoCandidateScopeWarning")
        copy_feedback.setTextFormat(Qt.TextFormat.PlainText)
        copy_feedback.setWordWrap(True)
        copy_feedback.hide()
        layout.addWidget(copy_feedback)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        copy_reply = QPushButton("复制草稿，由我核对发送")
        copy_reply.setObjectName("autoCandidateCopyReply")
        actions.addWidget(copy_reply, 1)
        copy_summary = QPushButton("复制草稿说明")
        copy_summary.setObjectName("autoCandidateCopySummary")
        copy_summary.setEnabled(bool(summary))
        actions.addWidget(copy_summary)
        layout.addLayout(actions)

        def scope_is_current():
            if (sip.isdeleted(self) or sip.isdeleted(dialog) or not dialog.isVisible()
                    or self._disposed or not sid or binding is None
                    or self._host_lock_failed or getattr(self, "_shop_switch_faulted", False)
                    or self.current_session_id != sid or self._shop_card_menu_epoch != epoch
                    or sid in self._deleting_sessions):
                return False
            current = self._reception_status_binding(sid)
            return (not sip.isdeleted(self) and not sip.isdeleted(dialog) and dialog.isVisible()
                    and not self._disposed and not self._host_lock_failed
                    and not getattr(self, "_shop_switch_faulted", False)
                    and self.current_session_id == sid and self._shop_card_menu_epoch == epoch
                    and sid not in self._deleting_sessions and current == binding)

        def copy_if_current(text, success):
            try:
                clipboard = QApplication.clipboard()
                if scope_is_current():
                    clipboard.setText(text)
                    copy_feedback.setText(success)
                    copy_feedback.show()
                    return
                copy_reply.setEnabled(False)
                copy_summary.setEnabled(False)
                copy_feedback.setText("店铺选择或绑定状态已变化，请重新打开本店草稿后复制。")
                copy_feedback.show()
            except RuntimeError:
                # The host or dialog can disappear while its modal loop runs.
                return

        copy_reply.clicked.connect(lambda: copy_if_current(reply, "回复草稿已复制。请在平台会话中核对后发送。"))
        copy_summary.clicked.connect(lambda: copy_if_current(summary, "草稿说明已复制。"))
        return dialog

    def _show_risk_reviews(self, *, review_key=None):
        from PyQt6 import sip

        dialog = self._build_risk_review_dialog(review_key=review_key)
        if dialog is not None:
            try:
                dialog.exec()
            finally:
                if not sip.isdeleted(dialog):
                    dialog.deleteLater()

    def _refresh_risk_review_badge(self):
        try:
            from core.reception_risk_review import RiskReviewStore
            count = RiskReviewStore().pending_count()
            self.risk_review_button.setText("风险复核" if not count else f"风险复核 {count}")
        except Exception:
            pass

    @staticmethod
    def _suggest_review_keywords(text):
        """Prefill editable keywords from the buyer's own words."""
        import re as _re
        segments = [s for s in _re.split(r"[\s，。！？,.!?；;：:、]+", str(text or "")) if 2 <= len(s) <= 8]
        return segments[:5] or [str(text)[:8]]

    def _build_risk_review_dialog(self, *, review_key=None):
        """Sent-first review inbox for high-risk replies; rules close the loop."""
        import time as _time
        from ui.theme import TOKENS
        from core.reception_risk_review import RiskReviewStore

        store = RiskReviewStore()
        dialog = QDialog(self)
        dialog.setObjectName("riskReviewDialog")
        dialog.setWindowTitle("风险复核")
        dialog.resize(780, 560)
        dialog.setMinimumSize(520, 420)
        dialog.setStyleSheet(f"""
            QDialog#riskReviewDialog {{ background: {TOKENS.panel}; color: {TOKENS.text}; }}
            QDialog#riskReviewDialog QLabel {{ background: transparent; color: {TOKENS.deep_sea_2};
                font-size: 13px; font-weight: 600; }}
            QDialog#riskReviewDialog QListWidget {{ background: {TOKENS.mist}; color: {TOKENS.text};
                border: 1px solid {TOKENS.border}; border-radius: 8px; padding: 4px; font-size: 13px; }}
            QDialog#riskReviewDialog QListWidget::item {{ padding: 8px; border-radius: 6px; }}
            QDialog#riskReviewDialog QListWidget::item:selected {{ background: {TOKENS.mist_blue}; }}
            QDialog#riskReviewDialog QPlainTextEdit {{ background: {TOKENS.mist}; color: {TOKENS.text};
                border: 1px solid {TOKENS.border}; border-radius: 8px; padding: 9px; font-size: 14px; }}
            QDialog#riskReviewDialog QPushButton {{ background: {TOKENS.mist_blue}; color: {TOKENS.deep_sea_2};
                border: 1px solid {TOKENS.border}; border-radius: 8px; padding: 8px 12px; font-size: 13px; }}
            QDialog#riskReviewDialog QPushButton#riskReviewDone,
            QDialog#riskReviewDialog QPushButton#riskReviewPayout {{ background: {TOKENS.blue};
                color: {TOKENS.panel}; border-color: {TOKENS.blue}; }}
            QDialog#riskReviewDialog QPushButton:focus {{ border-color: {TOKENS.cyan}; }}
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)
        layout.addWidget(QLabel("待复核消息（记录时间倒序）"))
        listing = QListWidget()
        listing.setAccessibleName("待复核消息")
        layout.addWidget(listing, 3)
        layout.addWidget(QLabel("客户消息"))
        source_view = QPlainTextEdit()
        source_view.setAccessibleName("客户消息")
        source_view.setReadOnly(True)
        source_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        layout.addWidget(source_view, 2)
        layout.addWidget(QLabel("回复内容（请结合下方发送状态核对）"))
        reply_view = QPlainTextEdit()
        reply_view.setAccessibleName("回复内容")
        reply_view.setReadOnly(True)
        reply_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        layout.addWidget(reply_view, 2)
        note_label = QLabel("")
        note_label.setTextFormat(Qt.TextFormat.PlainText)
        note_label.setStyleSheet(f"background: {TOKENS.mist_blue}; color: {TOKENS.deep_sea_2}; "
                                 "border-radius: 6px; padding: 8px; font-weight: 700;")
        note_label.setWordWrap(True)
        note_scroll = QScrollArea()
        note_scroll.setAccessibleName("复核备注")
        note_scroll.setFrameShape(QFrame.Shape.NoFrame)
        note_scroll.setWidgetResizable(True)
        note_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        note_scroll.setFixedHeight(64)
        note_scroll.setWidget(note_label)
        note_scroll.setVisible(False)
        layout.addWidget(note_scroll)
        stats_label = QLabel("")
        stats_label.setWordWrap(True)
        layout.addWidget(stats_label)
        status_label = QLabel("")
        status_label.setObjectName("riskReviewStatus")
        status_label.setWordWrap(True)
        layout.addWidget(status_label)

        def reload_stats():
            stats_label.setText("赔付统计待核验，请以平台及原始账本为准。")

        pending = {"items": {}, "conflicts": set()}
        send_status_label = QLabel("")
        send_status_label.setObjectName("riskReviewSendStatus")
        send_status_label.setWordWrap(True)
        layout.insertWidget(layout.indexOf(note_scroll), send_status_label)

        def current_item():
            selected = listing.currentItem()
            key = selected.data(Qt.ItemDataRole.UserRole) if selected else None
            return pending["items"].get(key)

        def show_selection():
            item = current_item()
            key = item.get("key") if item else None
            source_view.setPlainText(item.get("source_text") or "" if item else "")
            reply_view.setPlainText(item.get("reply_text") or "" if item else "")
            note = str(item.get("note") or "") if item else ""
            note_label.setText(note)
            note_scroll.setVisible(bool(note))
            note_scroll.verticalScrollBar().setValue(0)
            send_status = str(item.get("send_status") or "") if item else ""
            send_status_label.setText({
                "SENT": "发送状态：系统记录为已发送；请结合平台记录核对。",
                "SENT_UNVERIFIED": "发送状态：结果待核验，请查看平台会话。",
                "ANSWER_PRESENT": "发送状态：平台已有回复，请核对回复来源及内容。",
            }.get(send_status, "发送状态未知，请查看平台会话核对。") if item else "")
            listing.setEnabled(bool(pending["items"]))
            refresh_button.setEnabled(True)
            # The compensation store may replace an unreadable ledger with an
            # empty one. Keep this entry disabled until the service is fixed.
            payout_button.setEnabled(False)
            done_button.setEnabled(False)
            rule_button.setEnabled(False)
            status_label.setText(("记录标识重复，操作已停用；请核对原始复核记录。"
                                  if key in pending["conflicts"] else
                                  "复核与赔付记录服务待核验，操作暂不可用；请核对原始记录和平台到账。")
                                 if item else "没有可显示的待复核记录；记录服务待核验，请核对数据来源。")

        def reload():
            old = current_item()
            old_key = old.get("key") if old else review_key
            try:
                items = sorted(store.list_items("pending"),
                               key=lambda item: item.get("sent_at") or 0, reverse=True)
            except Exception:
                status_label.setText("读取待复核记录失败，请稍后核对。")
                return
            # Replace the data before changing the selection; row-change signals must
            # never pair an old detail with the next record's action target.
            blocker = QSignalBlocker(listing)
            listing.clear()
            pending["items"] = {}
            keys = [item.get("key") for item in items if isinstance(item.get("key"), str)]
            pending["conflicts"] = {key for key in keys if keys.count(key) > 1}
            selected_row = 0 if review_key is None else -1
            for item in items:
                key = item.get("key")
                if not isinstance(key, str) or not key.strip() or key in pending["items"]:
                    continue
                pending["items"][key] = item
                when = _time.strftime("%m-%d %H:%M", _time.localtime(item.get("sent_at") or 0))
                preview = (item.get("source_text") or "")[:24]
                row = QListWidgetItem(f"[{item.get('platform') or '?'}] {when}  {preview}")
                row.setData(Qt.ItemDataRole.UserRole, key)
                listing.addItem(row)
                if key == old_key and (review_key is None or key not in pending["conflicts"]):
                    selected_row = listing.count() - 1
            if listing.count():
                listing.setCurrentRow(selected_row)
            del blocker
            show_selection()
            if review_key is not None and selected_row < 0:
                status_label.setText("这条复核记录已变化，请从当前列表重新选择。")
            self._refresh_risk_review_badge()
            reload_stats()

        actions = QHBoxLayout()
        actions.setSpacing(8)
        payout_button = QPushButton("已打款")
        payout_button.setObjectName("riskReviewPayout")
        payout_button.setToolTip("赔付记录服务待核验，暂不可操作；请在平台核对到账")
        payout_button.setEnabled(False)
        actions.addWidget(payout_button, 1)
        done_button = QPushButton("标记已处理")
        done_button.setObjectName("riskReviewDone")
        done_button.setToolTip("复核记录服务待核验，暂不可操作")
        done_button.setEnabled(False)
        actions.addWidget(done_button, 1)
        rule_button = QPushButton("存为回复规则（学习）")
        rule_button.setObjectName("riskReviewRule")
        rule_button.setToolTip("复核记录服务待核验，暂不可操作")
        rule_button.setEnabled(False)
        actions.addWidget(rule_button, 1)
        refresh_button = QPushButton("刷新")
        refresh_button.setObjectName("riskReviewRefresh")
        refresh_button.clicked.connect(reload)
        actions.addWidget(refresh_button)
        layout.addLayout(actions)
        listing.currentRowChanged.connect(show_selection)
        reload()
        return dialog

    def _open_review_rule_form(self, item, review_store):
        """Prefill a strategy rule from a reviewed reply; returns True on save."""
        import re as _re
        import time as _time
        import uuid as _uuid
        from ui.theme import TOKENS
        from core.reception_reply_strategies import ReceptionReplyStrategyStore

        form = QDialog(self)
        form.setObjectName("riskReviewRuleForm")
        form.setWindowTitle("存为回复规则")
        form.resize(560, 420)
        form.setStyleSheet(f"""
            QDialog#riskReviewRuleForm {{ background: {TOKENS.panel}; color: {TOKENS.text}; }}
            QDialog#riskReviewRuleForm QLabel {{ background: transparent; color: {TOKENS.deep_sea_2};
                font-size: 13px; font-weight: 600; }}
            QDialog#riskReviewRuleForm QLineEdit, QDialog#riskReviewRuleForm QPlainTextEdit {{
                background: {TOKENS.mist}; color: {TOKENS.text}; border: 1px solid {TOKENS.border};
                border-radius: 8px; padding: 8px; font-size: 14px; }}
            QDialog#riskReviewRuleForm QPushButton {{ background: {TOKENS.mist_blue};
                color: {TOKENS.deep_sea_2}; border: 1px solid {TOKENS.border}; border-radius: 8px;
                padding: 8px 12px; font-size: 13px; }}
            QDialog#riskReviewRuleForm QPushButton#riskReviewRuleSave {{ background: {TOKENS.blue};
                color: {TOKENS.panel}; border-color: {TOKENS.blue}; }}
        """)
        layout = QVBoxLayout(form)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)
        layout.addWidget(QLabel("触发关键词（逗号分隔，可改）"))
        keywords_edit = QLineEdit("，".join(self._suggest_review_keywords(item.get("source_text"))))
        layout.addWidget(keywords_edit)
        layout.addWidget(QLabel("命中后回复的内容"))
        reply_edit = QPlainTextEdit(item.get("reply_text") or "")
        layout.addWidget(reply_edit, 2)
        # 人工确认过的答案默认直接发出：规则只作参考时每轮仍要调一次模型，
        # 措辞还会漂，确定性的问题没必要再走生成。
        direct = QCheckBox("命中后直接发送（不再交给 AI 改写）")
        direct.setChecked(True)
        layout.addWidget(direct)
        status_label = QLabel("规则对本平台所有店铺生效；勾选直接发送后，命中即原样发出。")
        layout.addWidget(status_label)
        result = {"saved": False, "uncertain": False}

        def save():
            keywords = [word for word in _re.split(r"[,，\s]+", keywords_edit.text()) if word]
            reply = reply_edit.toPlainText().strip()
            if not keywords or not reply:
                status_label.setText("至少一个关键词，且回复内容不能为空。")
                return
            platform = item.get("platform") if item.get("platform") in {"pinduoduo", "douyin"} else "all"
            rule = {"id": _uuid.uuid4().hex,
                    "name": f"复核沉淀 {_time.strftime('%m%d')}",
                    "enabled": True, "platform": platform, "shop_id": "",
                    "keywords": keywords, "excluded_keywords": [], "priority": 0,
                    "reply": reply, "direct_reply": direct.isChecked(), "goods_ids": [],
                    "match_mode": "contains", "turn_scope": "any", "handoff": False}
            try:
                ReceptionReplyStrategyStore().save_rule(rule)
            except Exception:
                result["uncertain"] = True
                save_button.setEnabled(False)
                status_label.setText("规则保存未确认，请关闭后核对规则列表，避免重复创建。")
                return
            result["saved"] = True
            form.accept()

        buttons = QHBoxLayout()
        save_button = QPushButton("保存规则")
        save_button.setObjectName("riskReviewRuleSave")
        save_button.clicked.connect(save)
        buttons.addWidget(save_button, 1)
        cancel_button = QPushButton("取消")
        cancel_button.clicked.connect(form.reject)
        buttons.addWidget(cancel_button)
        layout.addLayout(buttons)
        form.exec()
        return None if result["uncertain"] else result["saved"]

    def _pause_for_manual_edit(self):
        sid = self.current_session_id
        if not sid or self._disposed:
            return
        # 幂等守卫：人工编辑中已暂停的店不再重复执行暂停/写盘。否则每次敲字
        # 都触发 registry.set_reply_policy -> _write 全量 JSON 写盘，导致打字
        # 卡顿。重新启用该店时 _manual_edit_paused 会清除，允许再次暂停。
        if sid in self._manual_edit_paused:
            return
        active = bool(self.auto_controller and self.auto_controller.is_enabled(sid))
        if not active and not self._fleet_desired(sid):
            return
        if self.fleet is not None:
            self.fleet.pause([sid])
        if self.store_runtime is not None:
            self._set_auto_enabled(sid, False)
        if self.auto_controller:
            self.auto_controller.manual_intervention(sid)
        try:
            self.registry.set_reply_policy(sid, auto_reply_enabled=False)
        except Exception:
            pass
        uncertain = getattr(self.auto_controller, "has_unverified_dispatch", lambda _sid: False)(sid)
        self.auto_states[sid] = ("正在手动编辑 JVE 草稿，本店后续自动回复已暂停；先前已提交的操作仍可能完成，结果待核验，请核对平台，避免重复发送"
                                if uncertain else "正在手动编辑 JVE 草稿，本店自动回复已暂停")
        self._manual_edit_paused.add(sid)
        self._restore_auto_controls()

    def start_native_auto(self):
        # An explicit click supersedes the pending startup action.
        self._fleet_start_timer.stop()
        if os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
            self.status.setText("当前仅允许所选抖音店实时试运行；历史待回复和拼多多未开放")
            return
        # 全部接待重新启用：清除人工编辑暂停标记，恢复后再打字可再次暂停。
        self._manual_edit_paused.clear()
        if self.fleet is not None and not self._disposed:
            self.fleet.start()

    def pause_native_auto(self, *, persist=False):
        self._cancel_pilot_once()
        self._fleet_start_timer.stop()
        if self.fleet is not None:
            if persist:
                self.fleet.pause(persist=True)
            else:
                # Closing the application/rule maintenance revokes this run;
                # only the operator's pause button saves a shop-off preference.
                self.fleet.pause(explicit=False)
        if self.auto_controller:
            for sid in list(self.browsers):
                self._set_auto_enabled(sid, False)
        sid = getattr(self, "_pilot_guard_sid", "")
        if sid:
            revoke = getattr(self._pilot_core(), "disable_douyin_pilot", None)
            if callable(revoke):
                revoke(sid)
            self._release_pilot_guard_if_idle()

    def pause_native_scope(self, platform, shop_id):
        """A saved AI preference cancels only tasks using that official shop."""
        self._cancel_pilot_once()
        if (not self.auto_controller and self.fleet is None) or self._disposed:
            return
        try:
            sessions = self.registry.list_sessions()
        except Exception:
            self.pause_native_auto()
            return
        targets = [session["session_id"] for session in sessions
            if session.get("identity_verified") is True and session.get("platform") == platform
                and session.get("shop_id") == shop_id]
        if self.fleet is not None:
            self.fleet.pause(targets)
        for sid in targets:
            self._set_auto_enabled(sid, False)
        self._restore_auto_controls()
        self.refresh_sessions()

    def add_platform(self):
        if self.catalog is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("接入其他平台")
        layout = QFormLayout(dialog)
        name = QLineEdit(dialog)
        name.setMaxLength(80)
        address = QLineEdit(dialog)
        address.setPlaceholderText("https://平台官方客服网页地址")
        layout.addRow("平台名称", name)
        layout.addRow("官方接待网页", address)
        tip = QLabel("填写平台提供的客服网页地址。登录与接待功能由该平台提供。")
        tip.setWordWrap(True)
        layout.addRow(tip)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            key, definitions = self.catalog.add(name.text().strip(), address.text().strip())
            self.registry = EmbeddedSessionRegistry(path=self.registry.path,
                profile_root=self.registry.profile_root, platforms=definitions)
            self.platform_filter.blockSignals(True)
            self.platform_filter.clear()
            self.platform_filter.addItem("全部平台", "")
            for platform, spec in self.registry.platforms().items():
                self.platform_filter.addItem(spec["name"], platform)
            self.platform_filter.setCurrentIndex(self.platform_filter.findData(key))
            self.platform_filter.blockSignals(False)
            self.platform_filter.setVisible(len(definitions) > 2)
            session = self.registry.create(key, name.text().strip())
            self.refresh_sessions()
            self.open_session(session["session_id"])
        except Exception:
            self.status.setText("平台地址未保存或店铺未能创建，请填写有效的 HTTPS 官方接待网址后重试")

    def _import_legacy_accounts(self):
        # References are display-only; Chrome cookies are never copied into Qt.
        from database.db_manager import db_manager
        existing = {self._legacy_key(s.get("legacy_account")) for s in self.registry.list_sessions()}
        for account in db_manager.get_all_accounts_with_details():
            if account.get("channel_name") != "pinduoduo":
                continue
            reference = {k: str(account.get(k) or "") for k in ("channel_name", "shop_id", "user_id", "username")}
            if self._legacy_key(reference) not in existing:
                self.registry.create("pinduoduo", account.get("shop_name") or "拼多多店铺", legacy_account=reference)
                existing.add(self._legacy_key(reference))

    @staticmethod
    def _legacy_key(reference):
        if not isinstance(reference, dict):
            return None
        return tuple(reference.get(k) for k in ("channel_name", "shop_id", "user_id"))

    def _session_flags(self, session):
        """Use current page evidence; saved profiles alone never count as online."""
        sid = session["session_id"]
        page_state = self.page_states.get(sid, ("", ""))[0]
        browser = self.browsers.get(sid)
        route = getattr(browser, "current_route_kind", "other")
        browser_verified = (session.get("identity_verified") is True
            and self.account_states.get(sid) == "verified"
            and page_state == "ready" and route == "chat_url")
        if self.fleet is not None and session.get("platform") == "pinduoduo":
            status_read_failed = False
            try:
                scope = _SHOP_FLEET_RENDER_SNAPSHOT.get()
                if scope is not None and scope[0] is self and scope[1] is self.fleet and sid in scope[2]:
                    state = scope[2][sid]
                else:
                    state = self.fleet.store_metadata(sid)
                if not isinstance(state, (dict, MappingProxyType)):
                    state = {}
                    status_read_failed = True
            except Exception:
                state = {}
                status_read_failed = True
            try:
                proof = self.fleet.pdd.backend_session_binding(sid)
            except Exception:
                proof = None
                # A legacy account depends on this proof when there is no
                # separately verified browser. Failure is unknown, not an
                # affirmative unverified/login state.
                if isinstance(session.get("legacy_account"), dict) and not browser_verified:
                    status_read_failed = True
            reference = session.get("legacy_account")
            backend_verified = (isinstance(proof, dict) and isinstance(reference, dict)
                and proof.get("identity_verified") is True
                and proof.get("session_id") == sid and proof.get("platform") == "pinduoduo"
                and reference.get("channel_name") == "pinduoduo"
                and all(isinstance(proof.get(key), str) and proof[key]
                        and str(reference.get(key) or "") == proof[key] for key in ("shop_id", "user_id"))
                and (session.get("identity_verified") is not True
                     or all(session.get(key) == proof[key] for key in ("shop_id", "user_id"))))
            # A separate valid backend must not hide a known mismatch in the
            # currently open browser account in the sidebar.
            verified = (backend_verified or browser_verified) and self.account_states.get(sid) != "mismatch"
            return {"all": True, "verified": verified, "pending": not verified,
                    "duty": (verified and state.get("enabled") is True and state.get("ready") is True
                             and state.get("reconnecting") is not True
                             and state.get("phase") != "RECONNECTING"),
                    "observing": False, "login_required": not verified and route == "login",
                    # PDD's source manages its own loaded pending rows; it
                    # does not provide the comparable candidate+watchdog
                    # snapshot used by the Douyin sidebar badge.
                    "backlog": None if verified else 0,
                    "_status_read_failed": status_read_failed}
        verified = browser_verified
        duty = observing = False
        status_read_failed = False
        if verified and self.auto_controller:
            try:
                capability = self.auto_controller.capability(sid)
                active = self.auto_controller.is_enabled(sid) is True
                # 用 fleet 的离散状态（120s 防抖）判断值班，而非 store_runtime 的
                # 即时 ready——消息源短暂抖动（_soft_pause 置 ready=False）会让
                # 「值班中」闪烁；仅在无 fleet 时回退到 runtime 即时态。
                if self.fleet is not None:
                    fleet_state = self.fleet.store_metadata(sid)
                    if isinstance(fleet_state, dict):
                        active = (fleet_state.get("enabled") is True and fleet_state.get("ready") is True
                                  and fleet_state.get("reconnecting") is not True
                                  and fleet_state.get("phase") != "RECONNECTING")
                elif self.store_runtime is not None:
                    state = self.store_runtime.metadata(sid)
                    active = (state.get("enabled") is True and state.get("ready") is True
                              and state.get("reconnecting") is not True
                              and state.get("phase") != "RECONNECTING")
                duty = capability.get("can_send") is True and active
                observing = capability.get("mode") == "read_only" and active
            except Exception:
                duty = observing = False
                status_read_failed = True
        # The displayed value sums AI candidates and watchdog entries. It is
        # not a deduplicated count of customers or confirmed human work.
        backlog = 0
        if verified and self.store_runtime is not None:
            try:
                backlog = _sidebar_scan_clue_count(self.store_runtime.metadata(sid))
            except Exception:
                backlog = None
        expired = (not verified and session.get("platform") == "douyin" and route == "chat_url" and page_state == "ready"
                   and self.account_states.get(sid) == "unverified"
                   and has_confirmed_login_expiry(browser, getattr(self, "_identity_epochs", {}).get(sid, 0), session))
        return {"all": True, "verified": verified, "pending": not verified,
                "duty": duty, "observing": observing,
                "login_required": route == "login" or expired, "login_expired": expired, "backlog": backlog,
                "_status_read_failed": status_read_failed}

    def _shop_icon(self, platform):
        if platform not in self._platform_icons:
            name = (self.registry.platforms().get(platform) or {}).get("name", "")
            self._platform_icons[platform] = _reference_platform_icon(
                platform, lambda: platform_icon(platform, name))
        return self._platform_icons[platform]

    def _probe_douyin_shop_avatar(self, sid, browser):
        try:
            probe = getattr(self, 'douyin_avatar_probe', None)
            binding = self._douyin_avatar_binding(sid, browser)
            if probe is not None and binding is not None:
                if sid not in getattr(probe, '_pending', {}):
                    read_state = getattr(getattr(self, 'fleet', None), 'store_metadata', None)
                    state = read_state(sid) if callable(read_state) else None
                    if isinstance(state, dict) and state.get('phase') in ('PREPARING', 'STARTING', 'RECONNECTING'):
                        getattr(self, '_deferred_douyin_avatar_sids', set()).add(sid)
                        return False
                    self._douyin_avatar_bindings[sid] = binding
                started = probe.probe(sid, browser)
                if started:
                    if sid in getattr(self, '_deferred_douyin_avatar_sids', ()):
                        _douyin_avatar_event('probe_scheduled')
                    getattr(self, '_deferred_douyin_avatar_sids', set()).discard(sid)
                if not started and sid not in getattr(probe, '_pending', {}):
                    self._douyin_avatar_bindings.pop(sid, None)
                return started
        except Exception:
            _douyin_avatar_event('request_failed')
        return False

    def _douyin_avatar_probe_status(self, event):
        _douyin_avatar_event(event)
        if event != "started":
            self._schedule_douyin_avatar_drain()

    def _schedule_douyin_avatar_drain(self):
        if self._deferred_douyin_avatar_sids and not self._disposed:
            QTimer.singleShot(0, self._drain_douyin_avatar_queue)

    def _drain_douyin_avatar_queue(self):
        if self._disposed:
            return
        deferred = getattr(self, "_deferred_douyin_avatar_sids", set())
        ready = getattr(self, "_douyin_avatar_ready_sids", set())
        for sid in sorted(ready & deferred):
            browser = self.browsers.get(sid)
            if browser is not None:
                self._probe_douyin_shop_avatar(sid, browser)

    def _cancel_douyin_shop_avatar(self, sid, *, transient=False):
        getattr(self, '_deferred_douyin_avatar_sids', set()).discard(sid)
        invalidate = getattr(self, '_invalidate_manager_avatar', None)
        if callable(invalidate):
            invalidate(sid)
        try:
            probe = getattr(self, 'douyin_avatar_probe', None)
            if probe is not None:
                probe.cancel(sid, transient=transient)
        except Exception:
            pass
        getattr(self, '_douyin_avatar_bindings', {}).pop(sid, None)
        if not transient:
            removed = getattr(self, '_douyin_page_avatars', {}).pop(sid, None)
            if removed is not None:
                _mark_shop_avatar_dirty(self, sid=sid)

    def _douyin_avatar_binding(self, sid, browser):
        """Bind a shop logo to the verified browser, account and page."""
        try:
            import weakref
            from pathlib import Path
            from ui.douyin_avatar_probe import _route
            record = self.registry.get(sid)
            if (self._disposed or self._host_lock_failed or sid in self._deleting_sessions
                    or type(record) is not dict or record.get('session_id') != sid
                    or record.get('platform') != 'douyin' or record.get('identity_verified') is not True
                    or not all(type(record.get(k)) is str and record[k] for k in ('shop_id', 'user_id', 'profile_dir'))
                    or self.browsers.get(sid) is not browser or getattr(browser, '_disposed', True)
                    or self.account_states.get(sid) != 'verified'
                    or self.page_states.get(sid, (None,))[0] != 'ready'
                    or getattr(browser, 'current_route_kind', None) != 'chat_url'
                    or type(browser.session) is not dict or browser.session.get('session_id') != sid
                    or browser.session.get('platform') != 'douyin'
                    or (browser.session.get('identity_verified') is True
                        and any(browser.session.get(key) != record.get(key) for key in ('shop_id', 'user_id')))):
                return None
            page, profile = browser.view.page(), browser.profile
            url = page.url().toString()
            if (page.profile() is not profile or browser.view.url().toString() != url or not _route(url)
                    or not profile.persistentStoragePath()
                    or Path(profile.persistentStoragePath()).resolve() != Path(record['profile_dir']).resolve()):
                return None
            epoch = self._identity_epochs.get(sid, 0)
            if type(epoch) is not int:
                return None
            return (weakref.ref(browser), weakref.ref(page), weakref.ref(profile), epoch,
                    record['shop_id'], record['user_id'], record['profile_dir'], url)
        except Exception:
            return None

    def _douyin_avatar_binding_current(self, sid, binding):
        try:
            if not binding or len(binding) != 8:
                return False
            browser, page, profile = (binding[i]() for i in range(3))
            if browser is None or page is None or profile is None:
                return False
            current = self._douyin_avatar_binding(sid, browser)
            return (current is not None and current[0]() is browser and current[1]() is page
                    and current[2]() is profile and current[3:] == binding[3:])
        except Exception:
            return False

    def _on_douyin_avatar_verified(self, sid, shop, user, epoch, url):
        try:
            from ui.douyin_shop_avatar import valid_douyin_logo_url
            binding = self._douyin_avatar_bindings.pop(sid, None)
            if (not self._douyin_avatar_binding_current(sid, binding)
                    or (binding[3], binding[4], binding[5]) != (epoch, shop, user)
                    or not valid_douyin_logo_url(url)):
                _douyin_avatar_event('lookup_rejected')
                return
            self._douyin_page_avatars[sid] = (binding, url)
            _douyin_avatar_event('lookup_verified')
            key = _shop_avatar_cache_key('douyin', url)
            if key not in getattr(self, '_douyin_avatar_retries', {}):
                self._avatar_failed.discard(key)
            if "?" not in url and "#" not in url:
                self._remember_avatar(_verified_avatar_store_key('douyin', sid, shop, user), url)
            _mark_shop_avatar_dirty(self, sid=sid)
        except Exception:
            pass

    def _pdd_avatar_binding(self, sid, browser):
        """Capture a weak, fully verified page binding for metadata only."""
        try:
            import weakref
            from pathlib import Path
            from ui.pdd_shop_avatar import _chat_url
            record = self.registry.get(sid)
            if (self._disposed or self._host_lock_failed or sid in self._deleting_sessions
                    or type(record) is not dict or record.get("session_id") != sid
                    or record.get("platform") != "pinduoduo" or record.get("identity_verified") is not True
                    or not all(type(record.get(k)) is str and record[k] for k in ("shop_id", "user_id", "profile_dir"))
                    or self.browsers.get(sid) is not browser or getattr(browser, "_disposed", True)
                    or self.account_states.get(sid) != "verified"
                    or self.page_states.get(sid, (None,))[0] != "ready"
                    or getattr(browser, "current_route_kind", None) != "chat_url"
                    or type(browser.session) is not dict or browser.session.get("session_id") != sid
                    or browser.session.get("platform") != "pinduoduo"
                    or (browser.session.get("identity_verified") is True
                        and any(browser.session.get(key) != record.get(key) for key in ("shop_id", "user_id")))):
                return None
            page, profile = browser.view.page(), browser.profile
            url = page.url().toString()
            if (page.profile() is not profile or browser.view.url().toString() != url or not _chat_url(url)
                    or not profile.persistentStoragePath()
                    or Path(profile.persistentStoragePath()).resolve() != Path(record["profile_dir"]).resolve()):
                return None
            epoch = self._identity_epochs.get(sid, 0)
            if type(epoch) is not int:
                return None
            return (weakref.ref(browser), weakref.ref(page), weakref.ref(profile), epoch,
                    record["shop_id"], record["user_id"], record["profile_dir"], url)
        except Exception:
            return None

    def _pdd_avatar_binding_current(self, sid, binding):
        try:
            if not binding or len(binding) != 8:
                return False
            browser, page, profile = (binding[i]() for i in range(3))
            if browser is None or page is None or profile is None:
                return False
            current = self._pdd_avatar_binding(sid, browser)
            return (current is not None and current[0]() is browser and current[1]() is page
                    and current[2]() is profile and current[3:] == binding[3:])
        except Exception:
            return False

    def _probe_pdd_shop_avatar(self, sid, browser):
        controller = getattr(self, "pdd_avatars", None)
        if controller is None:
            return False
        binding = self._pdd_avatar_binding(sid, browser)
        if binding is None:
            return False
        pending = getattr(controller, "_pending", {})
        if sid not in pending:
            self._pdd_avatar_bindings[sid] = binding
        try:
            started = controller.probe(sid, browser)
        except Exception:
            started = False
        if not started and sid not in getattr(controller, "_pending", {}):
            self._pdd_avatar_bindings.pop(sid, None)
        return started

    def _cancel_pdd_shop_avatar(self, sid, *, clear_cached=True, transient=False):
        invalidate = getattr(self, '_invalidate_manager_avatar', None)
        if callable(invalidate):
            invalidate(sid)
        try:
            controller = getattr(self, "pdd_avatars", None)
            if controller is not None:
                if transient:
                    controller.cancel(sid, transient=True)
                else:
                    controller.cancel(sid)
        except Exception:
            pass
        getattr(self, "_pdd_avatar_bindings", {}).pop(sid, None)
        if clear_cached:
            removed = getattr(self, "_pdd_page_avatars", {}).pop(sid, None)
            if removed is not None:
                _mark_shop_avatar_dirty(self, sid=sid)

    def _on_pdd_avatar_verified(self, sid, shop, user, epoch, url):
        """Accept only a result for the original, still-owned verified page."""
        try:
            from ui.pdd_shop_avatar import valid_pdd_logo_url
            binding = self._pdd_avatar_bindings.pop(sid, None)
            if (not self._pdd_avatar_binding_current(sid, binding)
                    or (binding[3], binding[4], binding[5]) != (epoch, shop, user)
                    or not valid_pdd_logo_url(url)):
                return
            self._pdd_page_avatars[sid] = (binding, url)
            key = _shop_avatar_cache_key('pinduoduo', url)
            if key not in getattr(self, "_pdd_avatar_retries", {}):
                self._avatar_failed.discard(key)
            if "?" not in url and "#" not in url:
                self._remember_avatar(_verified_avatar_store_key('pinduoduo', sid, shop, user), url)
            _mark_shop_avatar_dirty(self, sid=sid)
        except Exception:
            pass  # Never let optional metadata interrupt reception.

    def _load_shop_logos(self):
        """Read official PDD logos, rejecting conflicting entries for one shop."""
        now = time.monotonic()
        if (self._shop_logos_loaded and (getattr(self, '_shop_logos_loading', None) is not None
                or now < getattr(self, '_shop_logos_next_refresh', 0.0))):
            return self._shop_logos
        # Natural list refreshes can occur for every inbound frame. Bound both
        # successful and failed reads without scheduling extra database work.
        self._shop_logos_loaded = True
        self._shop_logos_next_refresh = now + _PDD_LOGO_ERROR_RETRY_SECONDS
        self._shop_logos = {}
        generation = getattr(self, '_shop_logos_generation', 0) + 1
        self._shop_logos_generation = generation
        self._shop_logos_loading = generation
        try:
            from database.db_manager import db_manager
            from ui.pdd_shop_avatar import normalize_pdd_logo_url, valid_pdd_logo_url
            shops = {}
            for account in db_manager.get_shops_by_channel("pinduoduo"):
                if account.get("channel_name") != "pinduoduo":
                    continue
                logo = normalize_pdd_logo_url(account.get("shop_logo") or "")
                shop_id = str(account.get("shop_id") or "").strip()
                if shop_id:
                    shops.setdefault(shop_id, []).append(logo)
            logos = {shop_id: rows[0] for shop_id, rows in shops.items()
                     if len(rows) == 1 and valid_pdd_logo_url(rows[0])}
            if getattr(self, '_shop_logos_generation', None) != generation:
                return self._shop_logos
            self._shop_logos = logos
            self._shop_logos_next_refresh = time.monotonic() + _PDD_LOGO_CACHE_SECONDS
        except Exception:
            if getattr(self, '_shop_logos_generation', None) == generation:
                self._shop_logos = {}
                self._shop_logos_next_refresh = time.monotonic() + _PDD_LOGO_ERROR_RETRY_SECONDS
        finally:
            if getattr(self, '_shop_logos_loading', None) == generation:
                self._shop_logos_loading = None
        return self._shop_logos

    def _avatar_url_for(self, session):
        """Select shop artwork from sources allowed for the current identity."""
        if session.get('platform') == 'douyin':
            sid = session.get('session_id')
            if (session.get('identity_verified') is not True
                    or getattr(self, 'account_states', {}).get(sid) != 'verified'):
                return ''
            page_avatars = getattr(self, '_douyin_page_avatars', {})
            entry = page_avatars.get(sid)
            if entry:
                binding, url = entry
                current = getattr(self, '_douyin_avatar_binding_current', None)
                valid = callable(current) and current(sid, binding)
                # Binding checks can re-enter and publish a newer image.
                if (page_avatars.get(sid) is not entry
                        or getattr(self, '_douyin_page_avatars', None) is not page_avatars
                        or getattr(self, 'account_states', {}).get(sid) != 'verified'):
                    return ''
                if valid:
                    if (binding[4], binding[5]) == (session.get('shop_id'), session.get('user_id')):
                        return url
                else:
                    page_avatars.pop(sid, None)
            browser = getattr(self, 'browsers', {}).get(sid)
            binding = self._douyin_avatar_binding(sid, browser) if browser is not None else None
            if binding is not None and binding[4:6] == (session.get('shop_id'), session.get('user_id')):
                from ui.douyin_shop_avatar import valid_douyin_logo_url
                key = _verified_avatar_store_key('douyin', sid, binding[4], binding[5])
                cached = self._load_avatar_store().get(key, '')
                if (valid_douyin_logo_url(cached) and '?' not in cached and '#' not in cached
                        and self._douyin_avatar_binding_current(sid, binding)):
                    return cached
            return ''
        if session.get("platform") == "pinduoduo":
            if (session.get("identity_verified") is not True or not session.get("session_id")
                    or not session.get("shop_id") or not session.get("user_id")):
                return ""
            sid = session["session_id"]
            # A saved registry binding alone does not prove the currently
            # displayed account. Hide both page and DB logos while live
            # identity is unverified or mismatched, without destroying the
            # already-bound page result on a transient probe failure.
            def binding_is_current():
                try:
                    states = getattr(self, "account_states", None)
                    if (getattr(self, "_disposed", False) or getattr(self, "_host_lock_failed", False)
                            or sid in getattr(self, "_deleting_sessions", ())
                            or type(sid) is not str or not sid
                            or not isinstance(states, dict) or states.get(sid) != "verified"):
                        return False
                    record = self.registry.get(sid)
                    browsers = getattr(self, 'browsers', {})
                    browser = browsers.get(sid)
                    browser_record = getattr(browser, 'session', None) if browser is not None else None
                    if browser is not None and (type(browser_record) is not dict or
                            (browser_record.get('identity_verified') is True and
                             (browser_record.get('session_id') != sid or
                              browser_record.get('platform') != 'pinduoduo' or
                              any(browser_record.get(k) != record.get(k) for k in ('shop_id', 'user_id'))))):
                        return False
                    return (type(record) is dict and record.get("session_id") == sid
                            and record.get("platform") == "pinduoduo"
                            and record.get("identity_verified") is True
                            and all(type(record.get(k)) is str and record[k].strip()
                                    for k in ("shop_id", "user_id"))
                            and (record["shop_id"], record["user_id"]) ==
                                (session.get("shop_id"), session.get("user_id"))
                            and states.get(sid) == "verified" and browsers.get(sid) is browser)
                except Exception:
                    return False
            if not binding_is_current():
                return ""
            page_avatars = getattr(self, "_pdd_page_avatars", {})
            entry = page_avatars.get(sid)
            if entry:
                binding, url = entry
                current = getattr(self, "_pdd_avatar_binding_current", None)
                valid = callable(current) and current(sid, binding)
                if (getattr(self, "_pdd_page_avatars", None) is not page_avatars
                        or page_avatars.get(sid) is not entry or not binding_is_current()
                        or getattr(self, "_pdd_page_avatars", None) is not page_avatars
                        or page_avatars.get(sid) is not entry):
                    return ""
                if valid and (binding[4], binding[5]) == (session["shop_id"], session["user_id"]):
                    return url
                page_avatars.pop(sid, None)
            url = self._load_shop_logos().get(str(session.get("shop_id") or ""), "")
            if not url:
                from ui.pdd_shop_avatar import valid_pdd_logo_url
                load_store = getattr(self, "_load_avatar_store", None)
                if callable(load_store):
                    key = _verified_avatar_store_key('pinduoduo', sid, session["shop_id"], session["user_id"])
                    cached = load_store().get(key, "")
                    if valid_pdd_logo_url(cached) and "?" not in cached and "#" not in cached:
                        url = cached
            return url if binding_is_current() else ""
        sid = session.get("session_id") or ""
        url = str(self._avatar_cache.get(sid) or session.get("_avatar_url")
                  or self._load_avatar_store().get(sid) or "").strip()
        return url if url.startswith(("http://", "https://")) else ""

    def _avatar_store_path(self):
        from pathlib import Path as _Path
        return _Path(__file__).resolve().parents[1] / "runtime" / "shop_avatars.json"

    def _load_avatar_store(self):
        if self._avatar_store is None:
            store = {}
            try:
                import json
                path = self._avatar_store_path()
                if path.exists():
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        store = {str(k): str(v) for k, v in data.items()
                                 if str(v).startswith(("http://", "https://"))}
            except Exception:
                store = {}
            self._avatar_store = store
        return self._avatar_store

    def _remember_avatar(self, session_id, url):
        """记住每家店的真实头像 URL，重启后不必等页面重新渲染。"""
        store = self._load_avatar_store()
        if not session_id or store.get(session_id) == url:
            return
        store[session_id] = url
        try:
            import json
            path = self._avatar_store_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(store, ensure_ascii=False, indent=1).encode("utf-8")
            output = QSaveFile(str(path))
            if output.open(QIODevice.OpenModeFlag.WriteOnly):
                if output.write(data) == len(data):
                    output.commit()
                else:
                    output.cancelWriting()
        except Exception:
            pass

    @staticmethod
    def _avatar_disk_path(url):
        import hashlib
        from pathlib import Path as _Path
        digest = hashlib.sha1(str(url).encode("utf-8", "ignore")).hexdigest()
        directory = _Path(__file__).resolve().parents[1] / "runtime" / "avatars"
        old_path = directory / (digest + ".img")
        versioned_path = directory / (digest + ".v2.img")
        # The old downloader cut responses at exactly 400,000 bytes. Even a
        # truncated JPEG can decode, so bypass that particular legacy cache.
        # Do not delete it: a separate versioned path allows an equally sized
        # *complete* new image to be reused without repeated invalidation.
        try:
            # A new, verified download takes precedence over a legacy cache.
            if versioned_path.is_file():
                return versioned_path
            if old_path.is_file() and old_path.stat().st_size == 400_000:
                return versioned_path
        except OSError:
            pass
        return old_path

    @staticmethod
    def _avatar_cached_pixmap(path):
        """Load a cache image; retain an eligible legacy fallback if v2 is bad."""
        candidates = [path]
        is_versioned = path.name.endswith(".v2.img")
        if is_versioned:
            legacy = path.with_name(path.name[:-7] + ".img")
            try:
                if legacy.is_file() and legacy.stat().st_size != 400_000:
                    candidates.append(legacy)
            except OSError:
                pass
        for candidate in candidates:
            try:
                if not candidate.is_file():
                    continue
                # Qt can decode a GIF whose trailer is missing. Ignore such
                # legacy files so a verified download can replace them.
                image_file = QFile(str(candidate))
                if not image_file.open(QIODevice.OpenModeFlag.ReadOnly):
                    continue
                try:
                    header = bytes(image_file.read(6))
                    if header in (b'GIF87a', b'GIF89a'):
                        if (image_file.size() < 7 or not image_file.seek(image_file.size() - 1)
                                or bytes(image_file.read(1)) != b';'):
                            continue
                    elif header.startswith(b'\xff\xd8'):
                        if (image_file.size() < 4 or not image_file.seek(image_file.size() - 2)
                                or bytes(image_file.read(2)) != b'\xff\xd9'):
                            continue
                    if not image_file.seek(0):
                        continue
                    reader = QImageReader(image_file)
                    size = reader.size()
                    if not size.isValid() or size.width() > 2048 or size.height() > 2048:
                        continue
                    pixmap = QPixmap.fromImage(reader.read())
                finally:
                    image_file.close()
                if not pixmap.isNull():
                    return pixmap
            except OSError:
                continue
        return None

    def _avatar_refresh_context_current(self, context):
        """Only a still-owned, verified page may publish refreshed image bytes."""
        try:
            sid, url, platform, binding = context
            check = (self._pdd_avatar_binding_current if platform == 'pinduoduo'
                     else self._douyin_avatar_binding_current if platform == 'douyin' else None)
            if check is None or not check(sid, binding):
                return False
            record = self.registry.get(sid)
            return (type(record) is dict and record.get('session_id') == sid
                    and record.get('platform') == platform and self._avatar_url_for(record) == url
                    and check(sid, binding))
        except Exception:
            return False

    @staticmethod
    def _verified_avatar_image_path(platform, sid, binding):
        key = _verified_avatar_store_key(platform, sid, binding[4], binding[5])
        return NativeReceptionUI._avatar_disk_path(key).with_suffix('.png')

    @staticmethod
    def _load_verified_avatar_image(platform, sid, binding):
        if len(binding) != 8:
            return None
        try:
            path = NativeReceptionUI._verified_avatar_image_path(platform, sid, binding)
            if 0 < path.stat().st_size <= 100_000:
                pixmap = NativeReceptionUI._avatar_cached_pixmap(path)
                if pixmap is not None and pixmap.width() <= 112 and pixmap.height() <= 112:
                    return pixmap
        except OSError:
            pass
        return None

    def _maybe_refresh_avatar(self, url, key, session, pdd, douyin):
        """Keep a good image visible while rechecking a verified logo URL."""
        due = getattr(self, '_avatar_refresh_due', None)
        pending = getattr(self, '_avatar_refresh_inflight', None)
        if not isinstance(due, dict) or not isinstance(pending, dict) or not (pdd or douyin):
            return
        now = time.monotonic()
        if key not in due:
            due[key] = now + _AVATAR_IMAGE_REFRESH_SECONDS
            return
        if (now < due[key] or key in pending or key in self._avatar_fetching
                or len(pending) >= _AVATAR_IMAGE_REFRESH_MAX_INFLIGHT):
            return
        token = None
        try:
            sid = session.get('session_id') if type(session) is dict else None
            platform = 'pinduoduo' if pdd else 'douyin'
            browser = self.browsers.get(sid)
            binding = (self._pdd_avatar_binding(sid, browser) if pdd
                       else self._douyin_avatar_binding(sid, browser))
            context = (sid, url, platform, binding)
            if not binding or not self._avatar_refresh_context_current(context):
                return
            token = object()
            pending[key] = (token, context)
            # A second render cannot start a duplicate while this runs.
            due[key] = now + _AVATAR_IMAGE_REFRESH_SECONDS
            import threading
            threading.Thread(target=self._download_avatar_refresh,
                             args=(key, token, url, pdd, douyin), daemon=True).start()
        except Exception:
            current = pending.get(key)
            if token is not None and current is not None and current[0] is token:
                pending.pop(key, None)
                due[key] = now + _AVATAR_IMAGE_RETRY_SECONDS
            elif token is None and current is None:
                due[key] = now + _AVATAR_IMAGE_RETRY_SECONDS

    @staticmethod
    def _read_avatar_refresh_bytes(url, pdd, douyin):
        import urllib.request
        from ui.pdd_shop_avatar import valid_pdd_logo_url
        from ui.douyin_shop_avatar import valid_douyin_logo_url
        if not (valid_pdd_logo_url(url) if pdd else valid_douyin_logo_url(url) if douyin else False):
            return b''
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        deadline = time.monotonic() + 15
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=6) as response:
            code = getattr(response, 'getcode', lambda: None)()
            if type(code) is int and code != 200:
                return b''
            limit = 2 * 1024 * 1024
            parts, total = [], 0
            # read1 makes at most one buffered read, allowing the total
            # deadline to be checked even when a peer slowly trickles bytes.
            read = getattr(response, 'read1', None)
            if not callable(read):
                return b''
            while total <= limit:
                if time.monotonic() >= deadline:
                    return b''
                part = read(min(64 * 1024, limit + 1 - total))
                # A single blocking read may itself run past the overall
                # deadline, including the final read which returns EOF.
                if time.monotonic() >= deadline:
                    return b''
                if not part:
                    break
                parts.append(part)
                total += len(part)
            data = b''.join(parts)
            header = getattr(response, 'getheader', None)
            declared = header('Content-Length') if callable(header) else None
            if (len(data) > limit or not data or
                    (isinstance(declared, str) and declared.isascii() and declared.isdigit()
                     and (len(declared) > 20 or int(declared) != len(data)))):
                return b''
            return data

    @staticmethod
    def _avatar_image_complete(data, format_name):
        """Reject common truncated image containers before replacing a cache."""
        if format_name in (b'jpeg', b'jpg'):
            return data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9')
        if format_name == b'png':
            return (data.startswith(b'\x89PNG\r\n\x1a\n')
                    and data.endswith(b'\x00\x00\x00\x00IEND\xaeB`\x82'))
        if format_name == b'webp':
            return (len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WEBP'
                    and int.from_bytes(data[4:8], 'little') + 8 == len(data))
        if format_name == b'gif':
            return data.startswith((b'GIF87a', b'GIF89a')) and data.endswith(b';')
        # Preserve the previously usable image for unsupported formats.
        return False

    def _download_avatar_refresh(self, key, token, url, pdd, douyin):
        try:
            data = self._read_avatar_refresh_bytes(url, pdd, douyin)
        except Exception:
            data = b''
        try:
            self.avatar_refresh_loaded.emit((key, token, data))
        except RuntimeError:
            pass

    def _on_avatar_refreshed(self, result):
        """Publish a verified refresh in memory, retaining the old offline file."""
        try:
            key, token, data = result
            pending = self._avatar_refresh_inflight.get(key)
            if pending is None or pending[0] is not token:
                return
            self._avatar_refresh_inflight.pop(key, None)
            if self._disposed:
                return
            if not self._avatar_refresh_context_current(pending[1]):
                self._avatar_refresh_due[key] = time.monotonic()
                return
            now = time.monotonic()
            self._avatar_refresh_due[key] = now + _AVATAR_IMAGE_RETRY_SECONDS
            if not isinstance(data, bytes) or not 0 < len(data) <= 2 * 1024 * 1024:
                return
            buffer = QBuffer()
            buffer.setData(data)
            if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                return
            reader = QImageReader(buffer)
            if not self._avatar_image_complete(data, bytes(reader.format()).lower()):
                return
            size = reader.size()
            if not size.isValid() or size.width() > 2048 or size.height() > 2048:
                return
            image = reader.read()
            if image.isNull() or not self._avatar_refresh_context_current(pending[1]):
                return
            pixmap = QPixmap.fromImage(image)
            if pixmap.isNull() or not self._avatar_refresh_context_current(pending[1]):
                return
            # Disk is deliberately left intact: there is no atomic contract
            # coupling a filesystem write to account/identity rebinding.
            # The old, still-decodable image remains the offline fallback.
            self._avatar_pixmaps[key] = pixmap
            self._avatar_refresh_due[key] = time.monotonic() + _AVATAR_IMAGE_REFRESH_SECONDS
            _mark_shop_avatar_dirty(self, key=key)
        except Exception:
            # Avatar failures never interrupt reception or discard good cache.
            return

    def _avatar_pixmap_for(self, url, *, pdd=False, douyin=False, session=None):
        """头像由磁盘/内存缓存提供；缺失时后台拉取一次，不阻塞界面。"""
        if not url and not ((pdd or douyin) and callable(getattr(self, '_manager_avatar_for', None))):
            return None
        # Platform store logos must be scoped to the verified store and page,
        # not just the image URL. Reuse the manager's bounded, identity-bound
        # in-memory loader; it discards late results after account rebinding.
        manager_loader = getattr(self, '_manager_avatar_for', None)
        if (pdd or douyin) and type(session) is dict and callable(manager_loader):
            sid = session.get('session_id')
            expected_platform = 'pinduoduo' if pdd and not douyin else 'douyin' if douyin and not pdd else None
            if expected_platform is None or session.get('platform') != expected_platform:
                return None
            result = manager_loader(session)
            if isinstance(result, tuple) and len(result) == 2:
                cache = getattr(self, '_manager_avatar_cache', {})
                entry = cache.get(sid)
                context = entry[0] if isinstance(entry, tuple) and len(entry) == 3 else None
                if (isinstance(context, tuple) and len(context) == 4
                        and context[:3] == (sid, url, expected_platform)
                        and entry[1] is result[0] and entry[2] is result[1]
                        and self._avatar_refresh_context_current(context)
                        and getattr(self, '_manager_avatar_cache', {}).get(sid) is entry):
                    return result[0]
                # The requested URL or identity changed during lookup.  A
                # new pass must obtain the current URL before painting a row.
                _mark_shop_avatar_dirty(self, sid=sid)
                return None
            waiting = getattr(self, '_sidebar_avatar_waiting', None)
            if waiting is None:
                waiting = self._sidebar_avatar_waiting = set()
            if isinstance(waiting, set) and isinstance(sid, str) and sid and len(waiting) < 512:
                waiting.add(sid)
            retry = getattr(self, '_manager_avatar_retry', {}).get(sid)
            if isinstance(retry, tuple) and len(retry) == 2:
                deadline = retry[1]
                scheduled = getattr(self, '_sidebar_avatar_retry_timers', None)
                if scheduled is None:
                    scheduled = self._sidebar_avatar_retry_timers = {}
                if isinstance(scheduled, dict) and scheduled.get(sid) != deadline:
                    try:
                        import weakref
                        owner = weakref.ref(self)
                        scheduled[sid] = deadline
                        def wake_sidebar_avatar():
                            host = owner()
                            if host is None or getattr(host, '_disposed', True):
                                return
                            timers = getattr(host, '_sidebar_avatar_retry_timers', {})
                            if timers.get(sid) != deadline:
                                return
                            timers.pop(sid, None)
                            _mark_shop_avatar_dirty(host, sid=sid)
                        QTimer.singleShot(max(1, int((deadline - time.monotonic()) * 1000) + 1),
                                          wake_sidebar_avatar)
                    except (TypeError, RuntimeError, ValueError, OverflowError):
                        scheduled.pop(sid, None)
            return None
        if pdd:
            from ui.pdd_shop_avatar import valid_pdd_logo_url
            if not valid_pdd_logo_url(url):
                return None
        if douyin:
            from ui.douyin_shop_avatar import valid_douyin_logo_url
            if not valid_douyin_logo_url(url):
                return None
        key = _shop_avatar_cache_key('pinduoduo' if pdd else 'douyin' if douyin else '', url)
        cached = self._avatar_pixmaps.get(key)
        if cached is not None and not cached.isNull():
            if hasattr(self, '_avatar_refresh_due'):
                self._maybe_refresh_avatar(url, key, session, pdd, douyin)
            return cached
        if key in self._avatar_failed:
            retries = getattr(self, '_pdd_avatar_retries' if pdd else '_douyin_avatar_retries', {}) if (pdd or douyin) else {}
            retry = retries.get(key)
            if not retry or retry[0] <= 0 or time.monotonic() < retry[1] + _avatar_retry_delay(retry[0]):
                return None
            # A cached URL alone is not permission to retry: it must still be
            # the current, verified identity's logo at the time of rendering.
            try:
                if not isinstance(session, dict) or self._avatar_url_for(session) != url:
                    return None
            except Exception:
                return None
            self._avatar_failed.discard(key)
            retries[key] = (-retry[0], retry[1])
        try:
            path = self._avatar_disk_path(key)
            pixmap = NativeReceptionUI._avatar_cached_pixmap(path)
            if pixmap is not None:
                self._avatar_pixmaps[key] = pixmap
                due = getattr(self, '_avatar_refresh_due', None)
                if isinstance(due, dict) and key not in due:
                    try:
                        age = time.time() - path.stat().st_mtime
                        if age < 0:
                            age = _AVATAR_IMAGE_REFRESH_SECONDS
                    except OSError:
                        age = _AVATAR_IMAGE_REFRESH_SECONDS
                    due[key] = time.monotonic() + max(0, _AVATAR_IMAGE_REFRESH_SECONDS - age)
                if hasattr(self, '_avatar_refresh_due'):
                    self._maybe_refresh_avatar(url, key, session, pdd, douyin)
                if pdd:
                    getattr(self, "_pdd_avatar_retries", {}).pop(key, None)
                    _pdd_avatar_event("image_decoded")
                elif douyin:
                    getattr(self, '_douyin_avatar_retries', {}).pop(key, None)
                return pixmap
        except OSError:
            pass
        if key not in self._avatar_fetching:
            self._avatar_fetching.add(key)
            tokens = getattr(self, '_avatar_fetch_tokens', None)
            token = object() if isinstance(tokens, dict) else None
            if token is not None:
                tokens[key] = token
            try:
                import threading
                args = (url, pdd, douyin, token) if token is not None else (url, pdd, douyin)
                threading.Thread(target=self._fetch_avatar, args=args, daemon=True).start()
            except Exception:
                # No worker will emit completion. Reuse the normal failure
                # path so the in-flight marker and retry timer are restored.
                if token is not None and tokens.get(key) is token:
                    tokens.pop(key, None)
                NativeReceptionUI._on_avatar_loaded(self, key)
        return None

    def _fetch_avatar(self, url, pdd=False, douyin=False, token=None):
        key = _shop_avatar_cache_key('pinduoduo' if pdd else 'douyin' if douyin else '', url)
        data = b""
        publish_failed = False
        try:
            import urllib.request
            if pdd or douyin:
                from ui.pdd_shop_avatar import valid_pdd_logo_url
                from ui.douyin_shop_avatar import valid_douyin_logo_url
                if not (valid_pdd_logo_url(url) if pdd else valid_douyin_logo_url(url)):
                    raise ValueError("invalid_shop_logo")
                class _NoRedirect(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self, req, fp, code, msg, headers, newurl):
                        return None
            request = urllib.request.Request(str(url), headers={"User-Agent": "Mozilla/5.0"})
            opener = urllib.request.build_opener(_NoRedirect()) if (pdd or douyin) else None
            deadline = time.monotonic() + 15
            with (opener.open(request, timeout=6) if opener else urllib.request.urlopen(request, timeout=6)) as response:
                status = getattr(response, 'getcode', lambda: None)()
                if type(status) is int and status != 200:
                    raise ValueError('avatar_http_status')
                # Keep a strict per-download memory bound, but never cache the
                # first 400 kB of an otherwise valid larger image as if it were
                # complete. The extra byte distinguishes an exact-limit image
                # from an oversized one even when Content-Length is absent.
                max_avatar_bytes = 2 * 1024 * 1024
                chunks = []
                total = 0
                read = getattr(response, 'read1', None)
                if not callable(read):
                    raise ValueError('avatar_stream_unbounded')
                while total <= max_avatar_bytes:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('avatar_download_deadline')
                    chunk = read(min(64 * 1024, max_avatar_bytes + 1 - total))
                    if time.monotonic() >= deadline:
                        raise TimeoutError('avatar_download_deadline')
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                data = b"".join(chunks)
                if len(data) > max_avatar_bytes:
                    data = b""
                    try:
                        from loguru import logger
                        logger.info("SHOP_AVATAR image_size_exceeded")
                    except Exception:
                        pass
                else:
                    # A truncated response with a declared length must not be
                    # cached; chunked/lengthless responses are bounded above.
                    header = getattr(response, "getheader", None)
                    declared = header("Content-Length") if callable(header) else None
                    if isinstance(declared, str) and declared.isascii() and declared.isdigit():
                        if len(declared) > 20 or int(declared) != len(data):
                            data = b""
        except Exception:
            data = b""
        if data:
            # Validate before publishing: an HTTP success can still contain an
            # error page or a damaged image, and must not replace a good cache.
            try:
                buffer = QBuffer()
                buffer.setData(data)
                if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                    data = b""
                else:
                    reader = QImageReader(buffer)
                    image_format = bytes(reader.format()).lower()
                    size = reader.size()
                    if (image_format in (b'jpeg', b'jpg', b'gif')
                            and not NativeReceptionUI._avatar_image_complete(data, image_format)):
                        data = b""
                    elif (not size.isValid() or size.width() > 2048 or size.height() > 2048
                            or reader.read().isNull()):
                        data = b""
            except Exception:
                data = b""
        if pdd:
            _pdd_avatar_event("image_received" if data else "image_fetch_failed")
        if douyin:
            _douyin_avatar_event('image_received' if data else 'image_fetch_failed')
        if data:
            temp_path = None
            try:
                import os
                import tempfile
                path = self._avatar_disk_path(key)
                # All new downloads publish to the same versioned path,
                # independent of length; legacy images remain available for
                # reading and concurrent fetches cannot split across paths.
                if path.name.endswith(".img") and not path.name.endswith(".v2.img"):
                    path = path.with_name(path.name[:-4] + ".v2.img")
                path.parent.mkdir(parents=True, exist_ok=True)
                # Readers must only observe complete images, even if another
                # process is loading the same URL while this one downloads it.
                with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".avatar-", suffix=".tmp", delete=False) as temp:
                    temp_path = temp.name
                    temp.write(data)
                # Windows may briefly deny replacement while a QFile reader
                # holds the cache open. Retry only that sharing symptom and
                # leave the existing file untouched if the window persists.
                for attempt in range(3):
                    try:
                        os.replace(temp_path, path)
                        break
                    except PermissionError as exc:
                        if getattr(exc, 'winerror', None) != 5 or attempt == 2:
                            raise
                        time.sleep(0.05)
                temp_path = None
            except OSError:
                publish_failed = True
            finally:
                if temp_path:
                    try:
                        os.unlink(temp_path)
                    except OSError:
                        pass
        try:
            if token is None:
                self.avatar_loaded.emit(str(key))
            else:
                self.avatar_download_done.emit((str(key), token, publish_failed))
        except RuntimeError:
            pass

    def _on_avatar_download_done(self, result):
        """Handle only the current download and retry a failed cache publish."""
        try:
            key, token, publish_failed = result
            tokens = self._avatar_fetch_tokens
            if self._disposed or tokens.get(key) is not token:
                return
            tokens.pop(key, None)
            self._on_avatar_loaded(key)
            due = self._avatar_refresh_due
            if (not publish_failed or key in tokens or key in self._avatar_fetching
                    or key in self._avatar_refresh_inflight or key not in self._avatar_pixmaps):
                return
            deadline = time.monotonic() + _AVATAR_IMAGE_RETRY_SECONDS
            due[key] = deadline
            import weakref
            owner = weakref.ref(self)
            def refresh_after_publish_failure():
                host = owner()
                if (host is None or getattr(host, '_disposed', True)
                        or getattr(host, '_avatar_refresh_due', {}).get(key) != deadline):
                    return
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    QTimer.singleShot(max(1, int(remaining * 1000) + 1), refresh_after_publish_failure)
                    return
                _mark_shop_avatar_dirty(host, key=key)
            QTimer.singleShot(_AVATAR_IMAGE_RETRY_SECONDS * 1000, refresh_after_publish_failure)
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return

    def _invalidate_manager_avatar(self, sid):
        # Remove the token as well as the image: an old request must not
        # become valid again if the same identity is later reverified.
        had_cached = sid in getattr(self, '_manager_avatar_cache', {})
        had = had_cached or sid in getattr(self, '_manager_avatar_pending', {})
        for name in ('_manager_avatar_cache', '_manager_avatar_retry'):
            bucket = getattr(self, name, None)
            if isinstance(bucket, dict):
                bucket.pop(sid, None)
        versions = getattr(self, '_manager_avatar_versions', None)
        if isinstance(versions, dict):
            versions[sid] = object()
            while len(versions) > 512:
                oldest = next(iter(versions))
                if oldest == sid and len(versions) > 1:
                    oldest = next(key for key in versions if key != sid)
                versions.pop(oldest, None)
        pending = getattr(self, '_manager_avatar_pending', None)
        if isinstance(pending, dict) and sid in pending:
            # Keep the slot occupied until the physical worker returns.
            pending[sid] = (pending[sid][0], None, pending[sid][2])
        if had:
            try:
                self.manager_avatar_invalidated.emit(sid)
            except (AttributeError, RuntimeError):
                pass
        if had_cached:
            _mark_shop_avatar_dirty(self, sid=sid)

    def _clear_manager_avatar_state(self):
        # A failed overall dispose may leave this object alive. Retain in-flight
        # slots until their workers return, but invalidate their tokens now.
        cache = getattr(self, '_manager_avatar_cache', {})
        pending = getattr(self, '_manager_avatar_pending', {})
        for sid in set(cache) | set(pending):
            self._invalidate_manager_avatar(sid)
        for name in ('_manager_avatar_cache', '_manager_avatar_retry', '_manager_avatar_versions'):
            getattr(self, name, {}).clear()

    def _manager_avatar_for(self, session):
        """Use only bytes fetched for this store's currently verified page."""
        try:
            if self._disposed or getattr(self, '_manager_avatar_close_depth', 0) or type(session) is not dict:
                return None
            sid, platform = session.get('session_id'), session.get('platform')
            if not sid or platform not in ('pinduoduo', 'douyin'):
                return None
            versions = self._manager_avatar_versions
            version = versions.setdefault(sid, object())
            while len(versions) > 512:
                oldest = next(key for key in versions if key != sid)
                versions.pop(oldest, None)
            url = self._avatar_url_for(session)
            browser = self.browsers.get(sid)
            binding = (self._pdd_avatar_binding(sid, browser) if platform == 'pinduoduo'
                       else self._douyin_avatar_binding(sid, browser))
            context = (sid, url, platform, binding)
            if versions.get(sid) is not version:
                return None
            valid = bool(binding and self._avatar_refresh_context_current(context))
            if versions.get(sid) is not version:
                return None
            if not valid:
                self._invalidate_manager_avatar(sid)
                return None
            record = self.registry.get(sid)
            fields = ('session_id', 'platform', 'identity_verified', 'shop_id', 'user_id', 'profile_dir')
            if versions.get(sid) is not version:
                return None
            if type(record) is not dict or any(record.get(k) != session.get(k) for k in fields):
                self._invalidate_manager_avatar(sid)
                return None
            entry = self._manager_avatar_cache.get(sid)
            old_pixmap = None
            if (entry and entry[0] == context and entry[2] is version
                    and self._avatar_refresh_context_current(context) and versions.get(sid) is version):
                # Keep the last verified image visible while a refresh runs.
                self._manager_avatar_cache.pop(sid, None)
                self._manager_avatar_cache[sid] = entry
                old_pixmap = entry[1]
            if versions.get(sid) is not version:
                return None
            if entry and old_pixmap is None:
                self._manager_avatar_cache.pop(sid, None)
            if old_pixmap is None:
                pixmap = NativeReceptionUI._load_verified_avatar_image(platform, sid, binding)
                if pixmap is not None:
                    if not self._avatar_refresh_context_current(context) or versions.get(sid) is not version:
                        return None
                    while len(self._manager_avatar_cache) >= 256:
                        self._manager_avatar_cache.pop(next(iter(self._manager_avatar_cache)))
                    old_pixmap = pixmap
                    entry = (context, pixmap, version)
                    self._manager_avatar_cache[sid] = entry
                    event = _pdd_avatar_event if platform == 'pinduoduo' else _douyin_avatar_event
                    event('disk_image_reused')
            if not url:
                return (old_pixmap, version) if old_pixmap is not None else None
            pending = self._manager_avatar_pending.get(sid)
            if pending and pending[1] != context:
                self._manager_avatar_pending[sid] = (pending[0], None, pending[2])
            retry = self._manager_avatar_retry.get(sid)
            if retry and retry[0] != context:
                self._manager_avatar_retry.pop(sid, None)
                retry = None
            if pending or len(self._manager_avatar_pending) >= 2 or (retry and time.monotonic() < retry[1]):
                return (old_pixmap, version) if old_pixmap is not None else None
            # Bound retry records independently of the number of stores.
            while len(self._manager_avatar_retry) >= 512:
                self._manager_avatar_retry.pop(next(iter(self._manager_avatar_retry)))
            token = object()
            if versions.get(sid) is not version:
                return None
            self._manager_avatar_pending[sid] = (token, context, version)
            try:
                import threading
                threading.Thread(target=self._download_manager_avatar,
                    args=(sid, token, url, platform), daemon=True).start()
            except Exception:
                if self._manager_avatar_pending.get(sid, (None,))[0] is token:
                    self._manager_avatar_pending.pop(sid, None)
                    self._manager_avatar_retry[sid] = (context, time.monotonic() + 30)
            if (old_pixmap is not None and versions.get(sid) is version
                    and self._manager_avatar_cache.get(sid) == entry):
                return (old_pixmap, version)
            return None
        except Exception:
            return None

    def _download_manager_avatar(self, sid, token, url, platform):
        try:
            data = self._read_avatar_refresh_bytes(url, platform == 'pinduoduo', platform == 'douyin')
        except Exception:
            data = b''
        try:
            self.manager_avatar_loaded.emit((sid, token, data))
        except RuntimeError:
            pass

    def _on_manager_avatar_loaded(self, result):
        sid = token = None
        completed = False
        try:
            sid, token, data = result
            pending = self._manager_avatar_pending.get(sid)
            if not pending or pending[0] is not token or pending[1] is None:
                return
            context, version = pending[1], pending[2]
            def current():
                nonlocal version
                active = self._manager_avatar_pending.get(sid)
                if (self._disposed or active is None or active[0] is not token
                        or active[1] != context
                        or self._manager_avatar_versions.get(sid) is not active[2]
                        or not self._avatar_refresh_context_current(context)):
                    return False
                # The page/registry check can re-enter a same-page rebase.
                # Re-read the pending record after it returns; only the exact
                # same physical token and page context may adopt that version.
                latest = self._manager_avatar_pending.get(sid)
                if (self._disposed or latest is None or latest[0] is not token
                        or latest[1] != context
                        or self._manager_avatar_versions.get(sid) is not latest[2]):
                    return False
                version = latest[2]
                return True
            if not current():
                return
            while len(self._manager_avatar_retry) >= 512 and sid not in self._manager_avatar_retry:
                self._manager_avatar_retry.pop(next(iter(self._manager_avatar_retry)))
            self._manager_avatar_retry[sid] = (context, time.monotonic() + 30)
            if not isinstance(data, bytes) or not 0 < len(data) <= 2 * 1024 * 1024:
                return
            buffer = QBuffer(); buffer.setData(data)
            if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                return
            reader = QImageReader(buffer)
            if not self._avatar_image_complete(data, bytes(reader.format()).lower()):
                return
            size = reader.size()
            if not size.isValid() or size.width() > 2048 or size.height() > 2048:
                return
            image = reader.read()
            if image.isNull() or not current():
                return
            side = min(image.width(), image.height())
            image = image.copy((image.width() - side) // 2, (image.height() - side) // 2, side, side)
            # Cache at most four times the 28px logical manager avatar.
            # Never enlarge a small source; keep 256 cached entries bounded.
            cache_side = min(side, 112)
            pixmap = QPixmap.fromImage(image.scaled(cache_side, cache_side, Qt.AspectRatioMode.IgnoreAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation))
            if pixmap.isNull() or not current():
                return
            self._manager_avatar_cache.pop(sid, None)
            while len(self._manager_avatar_cache) >= 256:
                self._manager_avatar_cache.pop(next(iter(self._manager_avatar_cache)))
            self._manager_avatar_cache[sid] = (context, pixmap, version)
            self._manager_avatar_retry[sid] = (context, time.monotonic() + 600)
            completed = True
            if '?' in context[1] or '#' in context[1]:
                path = NativeReceptionUI._verified_avatar_image_path(context[2], sid, context[3])
                path.parent.mkdir(parents=True, exist_ok=True)
                output = QSaveFile(str(path))
                if output.open(QIODevice.OpenModeFlag.WriteOnly):
                    if pixmap.save(output, 'PNG'):
                        output.commit()
                    else:
                        output.cancelWriting()
        except Exception:
            return
        finally:
            pending = getattr(self, '_manager_avatar_pending', {}).get(sid)
            if pending is not None and pending[0] is token:
                self._manager_avatar_pending.pop(sid, None)
                # Wake only after the physical slot is free. A transient
                # context failure must not become an immediate retry loop.
                if not self._disposed and not getattr(self, '_manager_avatar_close_depth', 0):
                    wake = True
                    if not completed and pending[1] is not None:
                        try:
                            if self._manager_avatar_versions.get(sid) is pending[2]:
                                while len(self._manager_avatar_retry) >= 512 and sid not in self._manager_avatar_retry:
                                    self._manager_avatar_retry.pop(next(iter(self._manager_avatar_retry)))
                                self._manager_avatar_retry[sid] = (pending[1], time.monotonic() + 30)
                        except Exception:
                            wake = False
                    if wake:
                        try:
                            self.manager_avatar_ready.emit(sid)
                        except Exception:
                            pass
                        # A freed shared slot may let another visible sidebar
                        # store start its first identity-bound image request.
                        waiting = getattr(self, '_sidebar_avatar_waiting', None)
                        if isinstance(waiting, set):
                            pending_sids = set(waiting)
                            waiting.clear()
                            pending_sids.add(sid)
                            for pending_sid in pending_sids:
                                _mark_shop_avatar_dirty(self, sid=pending_sid)

    def _on_avatar_loaded(self, url):
        if self._disposed:
            return
        self._avatar_fetching.discard(url)
        loaded = False
        try:
            path = self._avatar_disk_path(url)
            pixmap = NativeReceptionUI._avatar_cached_pixmap(path)
            if pixmap is not None:
                self._avatar_pixmaps[url] = pixmap
                loaded = True
                due = getattr(self, '_avatar_refresh_due', None)
                if isinstance(due, dict):
                    due[url] = time.monotonic() + _AVATAR_IMAGE_REFRESH_SECONDS
        except Exception:
            loaded = False
        if not loaded:
            self._avatar_failed.add(url)
            if isinstance(url, str) and url.startswith(('pdd:', 'douyin:')):
                retry_attr = '_pdd_avatar_retries' if url.startswith('pdd:') else '_douyin_avatar_retries'
                retries = getattr(self, retry_attr, None)
                previous = retries.get(url) if retries is not None else None
                if retries is not None and (previous is None or previous[0] < 0):
                    failures = 1 if previous is None else min(-previous[0] + 1, 4)
                    record = (failures, time.monotonic())
                    retries[url] = record
                    # The timer only requests a normal UI refresh. No network
                    # request is made unless a verified current card needs it.
                    try:
                        import weakref
                        owner = weakref.ref(self)
                        def refresh_after_delay():
                            host = owner()
                            if host is not None and not getattr(host, "_disposed", True):
                                current = getattr(host, retry_attr, {}).get(url)
                                if current != record:
                                    return
                                remaining = current[1] + _avatar_retry_delay(current[0]) - time.monotonic()
                                if remaining > 0:
                                    QTimer.singleShot(max(1, int(remaining * 1000) + 1), refresh_after_delay)
                                    return
                                _mark_shop_avatar_dirty(host, key=url)
                        QTimer.singleShot(_avatar_retry_delay(failures) * 1000, refresh_after_delay)
                    except (TypeError, RuntimeError):
                        pass
        elif isinstance(url, str) and url.startswith(('pdd:', 'douyin:')):
            self._avatar_failed.discard(url)
            retry_attr = '_pdd_avatar_retries' if url.startswith('pdd:') else '_douyin_avatar_retries'
            getattr(self, retry_attr, {}).pop(url, None)
        if isinstance(url, str) and url.startswith("pdd:"):
            _pdd_avatar_event("image_decoded" if loaded else "image_decode_failed")
        elif isinstance(url, str) and url.startswith('douyin:'):
            _douyin_avatar_event('image_decoded' if loaded else 'image_decode_failed')
        if loaded:
            _mark_shop_avatar_dirty(self, key=url)
        else:
            self._schedule_refresh()

    def _platform_group_card(self, platform, name, count, collapsed):
        """平台分组头：圆角浅灰卡片 + 灰箭头 + 平台图标 + 名称 + 右侧数量胶囊。"""
        wrap = QWidget()
        wrap.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        outer = QHBoxLayout(wrap)
        outer.setContentsMargins(8, 5, 8, 5)
        outer.setSpacing(0)
        card = QWidget(wrap)
        card.setObjectName("receptionPlatformGroup")
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(8)
        chevron = _PlatformGroupChevron(collapsed)
        icon = QLabel()
        icon.setFixedSize(28, 28)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setPixmap(_rounded_pixmap(self._shop_icon(platform).pixmap(28, 28), 28, radius=8)
                       or self._shop_icon(platform).pixmap(28, 28))
        title = _ShopElidedLabel(name)
        title.setObjectName("receptionGroupName")
        # Count the stores in the active filter. This does not establish
        # the platform's online status, particularly in the unverified tab.
        badge = QLabel(str(count))
        badge.setObjectName("receptionGroupCount")
        badge.setAccessibleName(f"当前筛选下 {count} 家店铺，不代表平台在线状态")
        badge.setToolTip("当前筛选下的店铺数量，不代表平台在线状态")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setMinimumWidth(22)
        badge.setFixedHeight(22)
        badge.setContentsMargins(4, 0, 4, 0)
        row.addWidget(chevron)
        row.addWidget(icon)
        row.addWidget(title, 1)
        row.addWidget(badge)
        outer.addWidget(card)
        return wrap

    def _schedule_refresh(self, *, receive_session=None):
        """Request a coalesced shop-list rebuild from a high-frequency signal."""
        if self._disposed:
            return
        self._refresh_pending = True
        # Bound the wait from the FIRST signal: continuous message-source
        # events must not postpone the visible shop status indefinitely.
        if not self._refresh_timer.isActive():
            delay = _SHOP_LIST_COALESCE_MS
            if self._last_background_refresh.isValid():
                remaining = _SHOP_LIST_REFRESH_SPACING_MS - self._last_background_refresh.elapsed()
                delay = max(delay, remaining)
            self._refresh_timer.start(delay)
        # A warning already on screen can become stale before the next full
        # refresh. Shorten that wait once per refresh interval if it changed.
        displayed = self._displayed_receive_warnings
        previous_warning = displayed.get(receive_session)
        if (not previous_warning or self._checking_displayed_receive_warning
                or self._refresh_timer.remainingTime() <= _SHOP_LIST_COALESCE_MS
                or (self._last_receive_warning_refresh.isValid()
                    and self._last_receive_warning_refresh.elapsed() < _SHOP_LIST_REFRESH_SPACING_MS)):
            return
        self._checking_displayed_receive_warning = True
        try:
            warning = self._receive_display_warning(receive_session)
        finally:
            self._checking_displayed_receive_warning = False
        if (not self._disposed and displayed is self._displayed_receive_warnings
                and warning != previous_warning
                and self._refresh_timer.remainingTime() > _SHOP_LIST_COALESCE_MS):
            self._last_receive_warning_refresh.start()
            self._refresh_timer.start(_SHOP_LIST_COALESCE_MS)

    def _refresh_dirty_shop_avatars(self):
        """Update only changed visible avatars without rebuilding the list."""
        from PyQt6 import sip
        if self._disposed or sip.isdeleted(self):
            return
        sids, keys = set(self._avatar_dirty_sids), set(self._avatar_dirty_keys)
        self._avatar_dirty_sids.difference_update(sids)
        self._avatar_dirty_keys.difference_update(keys)
        # A failed list read preserves old rows: the normal recovery rebuild
        # will read the current avatar. Never retry against those stale rows.
        if self._shop_list_read_failed:
            self._avatar_dirty_retry_used = False
            return
        retry = set()
        for row in range(self.shop_list.count()):
            sid = None
            try:
                item = self.shop_list.item(row)
                sid = item.data(Qt.ItemDataRole.UserRole)
                card = self.shop_list.itemWidget(item)
                if not isinstance(sid, str) or card is None or sip.isdeleted(card):
                    continue
                if sid not in sids and getattr(card, '_avatar_key', '') not in keys:
                    continue
                capture, current = card._management_capture, card._management_current
                scope = capture()
                if scope is None or current(scope) is not True:
                    retry.add(sid)
                    continue
                record = self.registry.get(sid)
                if type(record) is not dict or record.get('session_id') != sid:
                    retry.add(sid)
                    continue
                platform = record.get('platform')
                url = self._avatar_url_for(record)
                if not isinstance(url, str) or current(scope) is not True:
                    retry.add(sid)
                    continue
                next_key = _shop_avatar_cache_key(platform, url)
                if (getattr(card, '_avatar_key', '') != next_key
                        and current(scope) is True and self.shop_list.itemWidget(item) is card):
                    label = card.findChild(_ShopAvatarLabel, 'shop-card-avatar')
                    if label is not None and not sip.isdeleted(label):
                        label.set_avatar_source(None)
                        _set_sidebar_avatar_accessibility(item, None)
                pixmap = self._avatar_pixmap_for(url, pdd=platform == 'pinduoduo',
                                                douyin=platform == 'douyin', session=record)
                if sip.isdeleted(self):
                    return
                if sip.isdeleted(card) or current(scope) is not True or self.shop_list.itemWidget(item) is not card:
                    retry.add(sid)
                    continue
                latest = self.registry.get(sid)
                if (type(latest) is not dict or latest.get('session_id') != sid
                        or latest.get('platform') != platform or self._avatar_url_for(latest) != url
                        or current(scope) is not True or self.shop_list.itemWidget(item) is not card):
                    # While the same card is still current, retire the old
                    # image immediately; the scheduled refresh will replace
                    # the placeholder with the newly verified avatar.
                    if (not sip.isdeleted(card) and current(scope) is True
                            and self.shop_list.itemWidget(item) is card):
                        label = card.findChild(_ShopAvatarLabel, 'shop-card-avatar')
                        if label is not None and not sip.isdeleted(label):
                            label.set_avatar_source(None)
                            _set_sidebar_avatar_accessibility(item, None)
                    retry.add(sid)
                    continue
                label = card.findChild(_ShopAvatarLabel, 'shop-card-avatar')
                if label is not None and not sip.isdeleted(label):
                    card._avatar_key = _shop_avatar_cache_key(platform, url)
                    previous = getattr(label, '_avatar_source', None)
                    label.set_avatar_source(pixmap)
                    if sip.isdeleted(self):
                        return
                    if (sip.isdeleted(card) or sip.isdeleted(label)
                            or current(scope) is not True or self.shop_list.itemWidget(item) is not card):
                        # A nested event can change the row's identity while
                        # Qt paints. Clear only the image from this stale pass;
                        # never erase a newer image installed by the callback.
                        if (not sip.isdeleted(card) and not sip.isdeleted(label)
                                and self.shop_list.itemWidget(item) is card
                                and getattr(label, '_avatar_source', None) is pixmap):
                            label.set_avatar_source(None)
                            _set_sidebar_avatar_accessibility(item, None)
                        retry.add(sid)
                        continue
                    _set_sidebar_avatar_accessibility(item, pixmap)
                    if (pixmap is not None and not pixmap.isNull()
                            and (previous is None or previous.cacheKey() != pixmap.cacheKey())
                            and getattr(label, '_avatar_source', None) is pixmap):
                        _sidebar_avatar_bound(platform)
            except Exception:
                if isinstance(sid, str):
                    retry.add(sid)
        if sip.isdeleted(self):
            return
        if retry and not self._avatar_dirty_retry_used:
            self._avatar_dirty_retry_used = True
            self._avatar_dirty_sids.update(retry)
            self._schedule_refresh()
        elif not self._avatar_dirty_sids and not self._avatar_dirty_keys:
            self._avatar_dirty_retry_used = False

    def _flush_scheduled_refresh(self):
        if self._refresh_pending:
            self._refresh_pending = False
            self._last_background_refresh.start()
            self.refresh_sessions()
            from PyQt6 import sip
            if sip.isdeleted(self):
                return
            if self._avatar_dirty_sids or self._avatar_dirty_keys:
                self._refresh_dirty_shop_avatars()
            if sip.isdeleted(self):
                return
            if self.current_session_id:
                self._restore_auto_controls()
            query = getattr(self.fleet, "metadata", None)
            if callable(query):
                self._render_fleet_summary(query())

    def eventFilter(self, watched, event):
        if (watched is getattr(self, "pages", None)
                and event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show)):
            self._position_shop_context_warning()
        platform_filter = getattr(self, "platform_filter", None)
        if (platform_filter is not None and hasattr(self, "_refresh_timer")
                and ((watched is platform_filter and event.type() == QEvent.Type.FocusOut)
                     or (watched is getattr(self, "_platform_filter_view", None)
                         and event.type() == QEvent.Type.Hide))):
            # Reconsider a deferred hide after the user leaves the control.
            self._schedule_refresh()
        if (watched is getattr(self, "session_filter", None)
                and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)):
            # Activating the current tab via keyboard also expresses a choice,
            # even though QTabBar does not emit either change or click signals.
            # Modified shortcuts (for example Ctrl+Space for an input method)
            # are not tab choices; keypad Enter remains a normal activation.
            self._auto_filter_done = True
        return super().eventFilter(watched, event)

    def _shop_search_edited(self, _text):
        # A user search is an explicit filter choice. Keep the selected tab
        # even when the query temporarily contains only other-status shops.
        self._auto_filter_done = True

    def _shop_platform_changed(self, _index):
        # currentIndexChanged precedes activated for keyboard/mouse choices.
        self._auto_filter_done = True
        self.refresh_sessions()

    def _session_filter_clicked(self, _index):
        self._auto_filter_done = True

    def _session_filter_changed(self, _index):
        self._auto_filter_done = True
        self.refresh_sessions()

    def _park_shop_card_focus(self, sessions, scope, revision):
        """Park only a card action's focus while its row is rebuilt."""
        app = QApplication.instance()
        focused = app.focusWidget() if app is not None else None
        if (not isinstance(focused, QPushButton)
                or focused.objectName() != "receptionCardState"):
            return None
        for row in range(self.shop_list.count()):
            item = self.shop_list.item(row)
            card = self.shop_list.itemWidget(item)
            if card is None or not card.isAncestorOf(focused):
                continue
            sid = item.data(Qt.ItemDataRole.UserRole)
            session = next((s for s in sessions if s.get("session_id") == sid), None)
            binding = self._shop_card_binding(session)
            if binding is None:
                return None
            guard = {"sid": sid, "binding": binding, "scope": scope,
                     "revision": revision, "selected": self.current_session_id,
                     "menu_epoch": self._shop_card_menu_epoch,
                     "identity_epoch": self._identity_epochs.get(sid, 0), "changes": 0}

            def changed(old, new):
                guard["changes"] += 1
                if guard["changes"] == 1:
                    guard["first_change"] = (old, new)

            guard["changed"] = changed
            app.focusChanged.connect(changed)
            try:
                self.shop_list.setFocus(Qt.FocusReason.OtherFocusReason)
            except Exception:
                app.focusChanged.disconnect(changed)
                raise
            guard["parked_changes"] = guard["changes"]
            if (guard["changes"] != 1 or guard.get("first_change") != (focused, self.shop_list)
                    or app.focusWidget() is not self.shop_list):
                app.focusChanged.disconnect(changed)
                return None
            return guard
        return None

    def _finish_shop_card_focus(self, guard):
        if guard is None:
            return
        app = QApplication.instance()
        try:
            def still_current():
                return not (app is None or app.focusWidget() is not self.shop_list
                    or guard["changes"] != guard["parked_changes"]
                    or guard["revision"] != self._shop_focus_refresh_revision
                    or self._disposed or self._shop_list_read_failed
                    or self.current_session_id != guard["selected"]
                    or self._shop_card_menu_epoch != guard["menu_epoch"]
                    or self._identity_epochs.get(guard["sid"], 0) != guard["identity_epoch"]
                    or guard["sid"] in self._deleting_sessions
                    or (self.platform_filter.currentData(), self.search.text(),
                        self.session_filter.tabData(self.session_filter.currentIndex())) != guard["scope"])

            if not still_current():
                return
            record = self.registry.get(guard["sid"])
            if self._shop_card_binding(record) != guard["binding"] or not still_current():
                return
            for row in range(self.shop_list.count()):
                item = self.shop_list.item(row)
                if item.data(Qt.ItemDataRole.UserRole) != guard["sid"]:
                    continue
                card = self.shop_list.itemWidget(item)
                button = card.findChild(QPushButton, "receptionCardState") if card else None
                if button is not None and button.isVisible() and button.isEnabled():
                    button.setFocus(Qt.FocusReason.OtherFocusReason)
                return
        except Exception:
            return
        finally:
            if app is not None:
                try:
                    app.focusChanged.disconnect(guard["changed"])
                except (RuntimeError, TypeError):
                    pass

    def refresh_sessions(self, *_):
        # Background page events must not move the operator's shop list.
        self._shop_focus_refresh_revision = getattr(self, "_shop_focus_refresh_revision", 0) + 1
        revision = self._shop_focus_refresh_revision
        focus_guard = None
        scroll = self.shop_list.verticalScrollBar().value()
        scope = None
        selection_model = selection_observer = None
        rebuilding_selection = [None]
        selection_changed = []
        selected_store_item = None
        try:
            scope = (self.platform_filter.currentData(), self.search.text(),
                     self.session_filter.tabData(self.session_filter.currentIndex()))
            # A keyboard user can be positioned on a non-selectable platform
            # heading while a different store remains open. Preserve that
            # position through a background rebuild without changing the store.
            focus_item = self.shop_list.currentItem()
            focus_key = focus_item.data(Qt.ItemDataRole.UserRole) if focus_item else None
            group_focus = (focus_key, self.current_session_id, self._shop_card_menu_epoch) if (
                not self._shop_list_read_failed and self.shop_list.hasFocus()
                and not getattr(self, '_shop_open_refresh_depth', 0)
                and isinstance(focus_key, str) and focus_key.startswith('group:')) else None
            if (self._shop_list_read_failed and self._shop_list_failed_scroll is not None
                    and self._shop_list_failed_scroll[0] == scope):
                scroll = self._shop_list_failed_scroll[1]
            # The human-attention view covers all stores, not only the
            # operator's current sidebar filter. Refresh even when the store
            # list's visual signature has not changed.
            # Alert aggregation can cover many shops. Throttle only this
            # presentation work; store reception itself is not delayed.
            alert_now = time.monotonic()
            if (not getattr(self, '_human_alert_initializing', False)
                    and alert_now >= getattr(self, '_human_alert_refresh_due', 0)):
                interval = getattr(self, '_human_alert_refresh_interval', 5.0)
                self._human_alert_refresh_due = alert_now + max(0.0, interval)
                self._refresh_human_intervention()
            sessions = self.registry.list_sessions(platform=self.platform_filter.currentData() or None, query=self.search.text())
            # The no-op signature and the later rows must use the same immutable
            # fleet fields; otherwise e.g. OFF -> PAUSED or reconnecting can
            # leave an old card visible despite a refresh request.
            fleet_owner = self.fleet
            fleet_rows, fleet_pilots = {}, {}
            def snapshot_fleet(sid):
                import math
                raw = fleet_owner.store_metadata(sid)
                if not isinstance(raw, dict):
                    raise ValueError('shop_fleet_state_invalid')
                selected = {}
                for key in _SHOP_FLEET_RENDER_FIELDS:
                    if key not in raw:
                        continue
                    value = raw.get(key)
                    if (type(value) not in (str, bool, int, float, type(None))
                            or (type(value) is float and not math.isfinite(value))):
                        raise ValueError('shop_fleet_field_invalid')
                    selected[key] = value
                return MappingProxyType(selected)
            if fleet_owner is not None:
                # PDD flags already depend on this state even when filtered
                # out; don't introduce fleet reads for hidden Douyin rows.
                for session in sessions:
                    if session.get("platform") == "pinduoduo":
                        sid = session["session_id"]
                        fleet_rows[sid] = snapshot_fleet(sid)
                        if self.fleet is not fleet_owner or revision != self._shop_focus_refresh_revision:
                            return
            token = _SHOP_FLEET_RENDER_SNAPSHOT.set((self, fleet_owner, fleet_rows))
            try:
                flags = {session["session_id"]: self._session_flags(session) for session in sessions}
            finally:
                _SHOP_FLEET_RENDER_SNAPSHOT.reset(token)
            if self.fleet is not fleet_owner or revision != self._shop_focus_refresh_revision:
                return
            # A failed status read is unknown, not evidence that zero shops
            # are on duty. Keep the partial list visibly unavailable instead.
            if any(row.get("_status_read_failed") is True for row in flags.values()):
                raise RuntimeError("shop_status_read_failed")
            def count_scope_current():
                return (revision == self._shop_focus_refresh_revision and self.fleet is fleet_owner
                        and scope == (self.platform_filter.currentData(), self.search.text(),
                                      self.session_filter.tabData(self.session_filter.currentIndex())))
            for index, (key, label) in enumerate(self._session_filters):
                count = sum(row[key] for row in flags.values())
                text = f"{label} {count}"
                if self.session_filter.tabText(index) != text:
                    self.session_filter.setTabText(index, text)
                    if not count_scope_current():
                        return
                self.session_filter.set_count(index, count)
                if not count_scope_current():
                    return
            # Avoid a blank initial list when all shops have finished login.
            # Once the operator has chosen a tab, background changes never
            # replace that choice (even if it currently has no rows).
            if not self._auto_filter_done:
                counts = {key: sum(row[key] for row in flags.values())
                          for key, _ in self._session_filters}
                target = ("duty" if counts.get("duty", 0) > 0 else
                          "verified" if counts.get("verified", 0) > 0 else None)
                if counts.get("pending", 0) == 0 and target is not None:
                    target_index = next(i for i, (key, _) in enumerate(self._session_filters)
                                        if key == target)
                    with QSignalBlocker(self.session_filter):
                        self.session_filter.setCurrentIndex(target_index)
                    self._auto_filter_done = True
            active_filter = self.session_filter.tabData(self.session_filter.currentIndex()) or "all"
            if fleet_owner is not None:
                for session in sessions:
                    sid = session["session_id"]
                    if not flags[sid].get(active_filter, False):
                        continue
                    if sid not in fleet_rows:
                        fleet_rows[sid] = snapshot_fleet(sid)
                    try:
                        active = getattr(self._pilot_core(), "pilot_active", None)
                        fleet_pilots[sid] = (session.get("platform") == "douyin"
                            and getattr(self, "_pilot_guard_sid", "") == sid
                            and callable(active) and active(sid) is True)
                    except Exception:
                        fleet_pilots[sid] = False
                    if self.fleet is not fleet_owner or revision != self._shop_focus_refresh_revision:
                        return
            # Capture only the displayed receive-warning string once. It is
            # also part of the row signature, so a source-only status change
            # cannot leave the previous "paused"/"ready" card on screen.
            receive_owners = (self.store_source, self.store_runtime)
            receive_warnings = {}
            for session in sessions:
                sid = session["session_id"]
                if not flags[sid].get(active_filter, False):
                    continue
                warning = self._receive_display_warning(sid)
                if type(warning) is not str:
                    raise ValueError('shop_receive_warning_invalid')
                receive_warnings[sid] = warning
                if (self.store_source is not receive_owners[0] or self.store_runtime is not receive_owners[1]
                        or self.fleet is not fleet_owner or revision != self._shop_focus_refresh_revision):
                    return
            focus_scope = (self.platform_filter.currentData(), self.search.text(),
                           self.session_filter.tabData(self.session_filter.currentIndex()))
            # Capability is part of the visible card state. Sample it once per
            # platform so a failed reader recovering (or becoming unavailable)
            # invalidates the same snapshot used to render every matching row.
            platform_support = {platform: _auto_reply_platform_support(platform)
                                for platform in dict.fromkeys(session['platform'] for session in sessions)}
            if (revision != self._shop_focus_refresh_revision or
                    focus_scope != (self.platform_filter.currentData(), self.search.text(),
                                    self.session_filter.tabData(self.session_filter.currentIndex())) or
                    self.store_source is not receive_owners[0] or self.store_runtime is not receive_owners[1]
                    or self.fleet is not fleet_owner):
                return
            # 2026-11-14 切换卡顿/回弹优化：切换会话不改变任何卡片内容，
            # 但此前的全量 clear+逐卡重建（每店十几个 widget + 头像磁盘
            # 读取）既造成掉帧，又让列表瞬间清空再逐卡长回——操作者感知
            # 为列表跳动（回弹感）。签名覆盖卡片全部动态来源（过滤范围 +
            # 各店完整状态行 + 当前会话），无变化时跳过重建；选中项已由
            # open_session 的 setCurrentItem 就位。重建失败后签名必须作废
            # （见 except），保证下次恢复重建。
            list_signature = (focus_scope, self.current_session_id, frozenset(self._collapsed_platforms),
                              tuple((session["session_id"], tuple(sorted(session.items())),
                                     platform_support[session['platform']],
                                     self._identity_epochs.get(session["session_id"], 0),
                                     tuple(sorted(flags[session["session_id"]].items())),
                                     (tuple((key, type(value), value) for key, value in fleet_rows[session["session_id"]].items())
                                      if fleet_owner is not None and flags[session["session_id"]].get(active_filter, False) else None),
                                     fleet_pilots.get(session["session_id"], False),
                                     receive_warnings.get(session["session_id"], None),
                                     self._has_recent_unverified_outcome(session["session_id"]),
                                     self.page_states.get(session["session_id"], ("", "")),
                                     self.account_states.get(session["session_id"], ""),
                                     getattr(self.browsers.get(session["session_id"]),
                                             "current_route_kind", "other"))
                                    for session in sessions))
            if (list_signature == getattr(self, "_shop_list_signature", None)
                    and not self._shop_list_read_failed):
                # The filtered row signature can stay unchanged while the
                # full fleet or the focus/popup state changes.
                self._update_platform_filter_visibility(sessions, focus_scope, revision)
                return
            # Do not publish a new signature or revoke the old cards while
            # parking focus: a focus callback may synchronously refresh and
            # must be able to rebuild from the previously committed state.
            scroll_before_parking = self.shop_list.verticalScrollBar().value()
            focus_guard = self._park_shop_card_focus(sessions, focus_scope, revision)
            scroll_after_parking = self.shop_list.verticalScrollBar().value()
            if scroll_after_parking != scroll_before_parking:
                # A synchronous focus handler may have moved the list. Do not
                # replace that newer position with the entry-time snapshot.
                scroll = scroll_after_parking
            if (revision != self._shop_focus_refresh_revision
                    or focus_scope != (self.platform_filter.currentData(), self.search.text(),
                        self.session_filter.tabData(self.session_filter.currentIndex()))):
                self._finish_shop_card_focus(focus_guard)
                return
            # Focus parking completed without a newer refresh or filter.
            # Revoke old cards at the point where their rows will be rebuilt.
            self._shop_list_signature = list_signature
            self._shop_card_generation = getattr(self, "_shop_card_generation", 0) + 1
            card_generation = self._shop_card_generation
            current_item = self.shop_list.currentItem()
            if (group_focus is not None and (not self.shop_list.hasFocus()
                    or current_item is None or current_item.data(Qt.ItemDataRole.UserRole) != group_focus[0]
                    or self.current_session_id != group_focus[1]
                    or self._shop_card_menu_epoch != group_focus[2])):
                group_focus = None
            self.shop_list.blockSignals(True)
            self.shop_list.clear()
            if group_focus is not None:
                # QListWidget's signals are blocked during rebuilding, but its
                # selection model can still observe a newer synchronous choice.
                selection_model = self.shop_list.selectionModel()
                def selection_observer(current, _previous):
                    key = current.data(Qt.ItemDataRole.UserRole) if current.isValid() else None
                    if key != rebuilding_selection[0]:
                        selection_changed.append(True)
                selection_model.currentChanged.connect(selection_observer)
            # 按平台分组，参照 OneDesk：抖音飞鸽 / 拼多多
            by_platform = {}
            for session in sessions:
                if not flags[session["session_id"]].get(active_filter, False):
                    continue
                by_platform.setdefault(session["platform"], []).append(session)
            # 分组顺序与名称跟随平台定义：抖音飞鸽/拼多多在前，其余按接入顺序
            definitions = self.registry.platforms()
            platform_names = {key: spec["name"] for key, spec in definitions.items()}
            platform_names["douyin"] = "抖音飞鸽"
            platform_order = [p for p in ("douyin", "pinduoduo") if p in definitions]
            platform_order += [p for p in definitions if p not in platform_order]
            # 会话里出现的其他平台（自定义平台）也要显示，不能被丢掉
            ordered = [p for p in platform_order if p in by_platform]
            ordered += [p for p in by_platform if p not in ordered]
            displayed_receive_warnings = {}
            for plat in ordered:
                group = by_platform.get(plat, [])
                if not group:
                    continue
                # 分组标题：1:1 对齐 OneDesk 的圆角卡片 + 右侧数量胶囊
                collapsed = plat in self._collapsed_platforms
                gitem = QListWidgetItem()
                gitem.setData(Qt.ItemDataRole.UserRole, f"group:{plat}")
                gitem.setData(Qt.ItemDataRole.AccessibleTextRole,
                              f"{platform_names.get(plat, plat)}，{len(group)} 家店铺，"
                              + ("已折叠" if collapsed else "已展开"))
                gitem.setSizeHint(QSize(0, 52))
                gitem.setFlags(Qt.ItemFlag.ItemIsEnabled)
                gitem.setToolTip(_literal_tooltip(
                    f"{platform_names.get(plat, plat)}\n当前筛选下 {len(group)} 家店铺，不代表平台在线状态；点击折叠或展开"))
                self.shop_list.addItem(gitem)
                self.shop_list.setItemWidget(
                    gitem, self._platform_group_card(
                        plat, platform_names.get(plat, plat), len(group), collapsed))
                if collapsed:
                    continue
                for session in group:
                    state = self.page_states.get(session["session_id"], ("", ""))[0]
                    route = getattr(self.browsers.get(session["session_id"]), "current_route_kind", "other")
                    if state == "error":
                        status_text = "页面异常 · 可刷新重试"
                    elif state == "loading":
                        status_text = "加载中"
                    elif state == "ready":
                        if route == "login":
                            status_text = ("后台账号已核验 · 接待页待登录"
                                if session["platform"] == "pinduoduo"
                                and flags[session["session_id"]]["verified"] else "待扫码登录")
                        elif route == "chat_url" and self.account_states.get(session["session_id"]) == "verified":
                            status_text = "接待页面 · 账号已核验"
                        elif route == "chat_url":
                            status_text = "聊天页面 · 待核验"
                        else:
                            status_text = "接待页面"
                    else:
                        status_text = ""
                    is_verified = flags[session["session_id"]]["verified"]
                    is_duty = flags[session["session_id"]]["duty"]
                    observing = flags[session["session_id"]]["observing"]
                    login_required = bool(flags[session["session_id"]].get("login_required"))
                    login_expired = flags[session["session_id"]].get("login_expired") is True
                    if login_expired:
                        status_text = "请在店铺工具中重新登录"
                    identity_status = ("登录过期" if login_expired else
                        "账号不匹配" if self.account_states.get(session["session_id"]) == "mismatch"
                        else "已登录" if is_verified else "未登录" if login_required else "待核验")
                    reception_state = "值班中" if is_duty else ("只读观察中" if observing else "自动回复未开")
                    blocker_text = ""
                    if fleet_owner is not None:
                        fleet_state = fleet_rows[session["session_id"]]
                        pilot = fleet_pilots[session["session_id"]]
                        if self._fleet_terminal_unknown(fleet_state):
                            reception_state = "结果待核验"
                            status_text = self._fleet_store_text(fleet_state)
                        elif fleet_state.get("reason") == "STORE_DELIVERY_UNVERIFIED":
                            reception_state = "结果待核验"
                            status_text = self._fleet_store_text(fleet_state)
                        elif fleet_state.get("dispatch_pending") is True:
                            reception_state = ("处理中" if fleet_state.get("reason") == "BACKEND_DELIVERY_PENDING"
                                               else "等待平台回执")
                            status_text = self._fleet_store_text(fleet_state)
                        elif fleet_state.get("in_flight") is True:
                            # A task can be in flight while selecting a chat or
                            # generating, before a send has been attempted.
                            reception_state = "处理中"
                            status_text = "本轮消息处理中 · 未确认前请核对平台，避免重复发送"
                        elif (type(fleet_state.get("enabled")) is not bool
                              or type(fleet_state.get("ready")) is not bool
                              or type(fleet_state.get("phase")) is not str
                              or not fleet_state.get("phase")):
                            reception_state = "状态待核验"
                            blocker_text = "本店接待状态待核验；请核对平台及接待状态"
                            status_text = blocker_text
                        elif (fleet_state.get("reconnecting") is True
                              or fleet_state.get("phase") == "RECONNECTING"):
                            reception_state = "重连中"
                            status_text = self._fleet_store_text(fleet_state)
                        elif (fleet_state.get("phase") in {"PREPARING", "STARTING"}
                              and not pilot and not login_expired):
                            reception_state = "接待准备中"
                            blocker_text = (reception_preparing_detail(
                                state, self.account_states.get(session["session_id"]), fleet_state.get("reason"))
                                            or self._fleet_store_text(fleet_state))
                            status_text = blocker_text
                        elif (fleet_state.get("phase") == "OFF"
                              and fleet_state.get("recovery_phase") == "BLOCKED"):
                            reception_state = "接待受阻"
                            blocker_text = self._fleet_store_text(fleet_state)
                            status_text = blocker_text
                        else:
                            if fleet_state.get("phase") == "PAUSED":
                                reception_state = "接待已暂停"
                                if (fleet_state.get("reason") not in (None, "", "EXPLICIT_PAUSE")
                                        or fleet_state.get("recovery_phase") == "BLOCKED"):
                                    blocker_text = self._fleet_store_text(fleet_state)
                                    status_text = blocker_text
                            elif pilot and fleet_state.get("phase") in {"BLOCKED", "FAILED"}:
                                reception_state = "试运行未启动"
                                if fleet_state.get("phase") == "BLOCKED":
                                    blocker_text = self._fleet_store_text(fleet_state)
                                    status_text = blocker_text
                            elif fleet_state.get("phase") == "BLOCKED":
                                reception_state = "接待受阻"
                                blocker_text = self._fleet_store_text(fleet_state)
                                status_text = blocker_text
                            elif pilot:
                                ready = (fleet_state.get("enabled") is True
                                         and fleet_state.get("ready") is True)
                                reception_state = ("状态待核验" if not is_verified else
                                                   "实时试运行" if ready else "试运行准备中")
                    warning = receive_warnings[session["session_id"]]
                    if warning:
                        displayed_receive_warnings[session["session_id"]] = warning
                        if fleet_owner is not None and self._preserve_delivery_status(fleet_state):
                            status_text = warning + "；" + self._fleet_store_text(fleet_state)
                        elif fleet_owner is not None and fleet_state.get("in_flight") is True:
                            status_text = warning + "；" + status_text
                        elif reception_state == "重连中":
                            status_text = warning + "；" + status_text
                        elif blocker_text:
                            reception_state = "接收待核验" if "待核验" in warning else "接收状态未知"
                            status_text = warning + "；" + blocker_text
                        else:
                            reception_state = "接收待核验" if "待核验" in warning else "接收状态未知"
                            status_text = warning
                    # A valid legacy backend account and the embedded login
                    # page are separate facts; preserve both when an alert
                    # replaces the normal page description.
                    if (state == "ready" and route == "login" and is_verified
                            and session["platform"] == "pinduoduo"
                            and "接待页待登录" not in status_text):
                        status_text = "后台账号已核验 · 接待页待登录；" + status_text
                    if (self._has_recent_unverified_outcome(session["session_id"])
                            and "发送结果待核验" not in status_text
                            and "已提交结果或停止状态待核验" not in status_text):
                        status_text = "；".join(filter(None, (status_text, "最近一次发送结果待核验，请核对平台")))
                    item = QListWidgetItem()
                    item.setSizeHint(QSize(0, 80))
                    item.setData(Qt.ItemDataRole.UserRole, session["session_id"])
                    auto_supported = platform_support[session["platform"]]
                    ai_value = session.get("ai_enabled")
                    ai_preference = ("AI 生成偏好开" if ai_value is True else
                                     "AI 生成偏好关" if ai_value is False else "AI 生成偏好待核验")
                    capability_text = ("接入能力待核验" if auto_supported is None else
                                       "未配置消息接入路径" if auto_supported is False else "")
                    accessible_text = " · ".join(
                        part for part in (session["display_name"], identity_status, status_text,
                                          ai_preference, reception_state, capability_text) if part)
                    # Keep the actionable step visible in the narrow sidebar;
                    # status_text itself remains unchanged for accessibility
                    # and hover, including any unverified-send warning.
                    compact_status = status_text.removeprefix("本店未运行 · ")
                    if state == "ready" and route == "login":
                        compact_status = ("接待页待登录" if is_verified
                                          and session["platform"] == "pinduoduo"
                                          else "待扫码登录")
                    elif warning:
                        compact_status = "请检查平台待回复"
                    avatar_url = self._avatar_url_for(session)
                    avatar_pixmap = self._avatar_pixmap_for(
                        avatar_url, pdd=session["platform"] == "pinduoduo",
                        douyin=session["platform"] == "douyin", session=session)
                    card = _ShopCard(
                        self._shop_icon(session["platform"]),
                        session["display_name"],
                        is_verified,
                        status_text,
                        is_duty,
                        status_display_text=compact_status,
                        observing=observing,
                        ai_enabled=ai_value,
                        auto_reply_enabled=session.get("auto_reply_enabled") is True,
                        on_auto_reply_toggled=(
                            (lambda checked, sid=session["session_id"]: self._toggle_shop_auto_reply(sid, checked))
                            if not fleet_pilots.get(session["session_id"], False)
                            and (is_verified or session.get("auto_reply_enabled") is True) else None),
                        reception_state=reception_state,
                        auto_supported=auto_supported,
                        avatar_pixmap=avatar_pixmap,
                        login_required=login_required,
                        identity_status=identity_status,
                        backlog=flags.get(session["session_id"], {}).get("backlog", 0),
                        # 2026-11-25 误报修复：此前对拼多多无条件传 True，
                        # 使店铺卡永远显示红色「平台待回复」——与平台实际
                        # 待办任务无关（真机：平台「待办任务 · 0」、会话列表
                        # 仅「已回复」，无任何可回复消息）。PDD 由页内原生
                        # source 发现消息（SOURCE_MANAGED），无需用「未核验」
                        # 占位标签代替事实；改为普通的「线索 待核验」（仅在
                        # backlog=None 时显示，不断言有待回复）。
                        pending_in_platform=False,
                        fallback_mode=self._shop_fallback_mode(session),
                    )
                    card.global_fallback_requested.connect(
                        lambda: self.tool_requested.emit("global_fallback_settings"))
                    clue = card.findChild(QLabel, "receptionCardScanClues")
                    if clue is not None:
                        accessible_text += " · " + clue.accessibleName()
                    item.setData(Qt.ItemDataRole.AccessibleTextRole, accessible_text)
                    _set_sidebar_avatar_accessibility(item, avatar_pixmap)
                    card._avatar_key = _shop_avatar_cache_key(session["platform"], avatar_url)
                    # Capture the card's original binding and list generation;
                    # a rebuilt row or a re-bound session must not redirect an
                    # already pressed state button to a different shop.
                    from copy import deepcopy
                    card_sid = session["session_id"]
                    card_binding = deepcopy(self._shop_card_binding(session))
                    card_identity_epoch = self._identity_epochs.get(card_sid, 0)
                    def card_current(sid=card_sid, binding=card_binding, it=item, widget=card,
                                     identity_epoch=card_identity_epoch, card_generation=card_generation,
                                     card_scope=focus_scope):
                        try:
                            def unchanged():
                                return (not self._disposed and not self._shop_list_read_failed
                                        and not getattr(self, "_shop_switch_faulted", False)
                                        and sid not in self._deleting_sessions
                                        and self._shop_card_generation == card_generation
                                        and card_scope == (self.platform_filter.currentData(), self.search.text(),
                                            self.session_filter.tabData(self.session_filter.currentIndex()))
                                        and self._identity_epochs.get(sid, 0) == identity_epoch
                                        and self.shop_list.row(it) >= 0
                                        and it.data(Qt.ItemDataRole.UserRole) == sid
                                        and self.shop_list.itemWidget(it) is widget)
                            if binding is None or not unchanged():
                                return False
                            record = self.registry.get(sid)
                            return (isinstance(record, dict) and record.get("session_id") == sid
                                    and self._shop_card_binding(record) == binding and unchanged())
                        except (RuntimeError, AttributeError, TypeError):
                            return False
                    def capture_management_scope(guard=card_current):
                        selected, epoch = self.current_session_id, self._shop_card_menu_epoch
                        press_revision = self._shop_focus_refresh_revision
                        if (guard() and selected == self.current_session_id and epoch == self._shop_card_menu_epoch
                                and press_revision == self._shop_focus_refresh_revision):
                            return (selected, epoch, press_revision)
                        return None
                    def management_scope_current(scope, guard=card_current):
                        if scope is None:
                            return False
                        selected, epoch, press_revision = scope
                        return (selected == self.current_session_id and epoch == self._shop_card_menu_epoch
                                and press_revision == self._shop_focus_refresh_revision and guard()
                                and selected == self.current_session_id and epoch == self._shop_card_menu_epoch
                                and press_revision == self._shop_focus_refresh_revision)
                    card.set_management_scope(capture_management_scope, management_scope_current,
                                              self._reject_stale_shop_action)
                    card.manage_requested.connect(
                        lambda sid=card_sid, widget=card: self._open_shop_management(
                            sid, context_guard=widget.management_scope_current))
                    card.context_requested.connect(
                        lambda pos, sid=session["session_id"], it=item, widget=card:
                        self._show_shop_card_menu(sid, it, widget, pos))
                    card.clicked.connect(
                        lambda sid=session["session_id"], it=item: self._activate_shop_item(it, sid))
                    self.shop_list.addItem(item)
                    self.shop_list.setItemWidget(item, card)
                    if session["session_id"] == self.current_session_id:
                        selected_store_item = item
                        if group_focus is None:
                            self.shop_list.setCurrentItem(item)
            def group_scope_valid():
                return (not self._disposed and group_focus is not None
                        and revision == self._shop_focus_refresh_revision
                        and self.current_session_id == group_focus[1]
                        and self._shop_card_menu_epoch == group_focus[2]
                        and focus_scope == (self.platform_filter.currentData(), self.search.text(),
                                            self.session_filter.tabData(self.session_filter.currentIndex())))
            if group_scope_valid() and self.shop_list.hasFocus() and not selection_changed:
                current_item = self.shop_list.currentItem()
                current_key = current_item.data(Qt.ItemDataRole.UserRole) if current_item else None
                if current_key is None or current_key == self.current_session_id:
                    for row in range(self.shop_list.count()):
                        item = self.shop_list.item(row)
                        if item.data(Qt.ItemDataRole.UserRole) == group_focus[0]:
                            self.shop_list.setCurrentItem(item)
                            break
            # If the previously focused group disappeared, retain the open
            # store as the fallback only when no newer selection was observed.
            if (group_scope_valid() and not selection_changed
                    and self.shop_list.currentItem() is None and selected_store_item is not None
                    and selected_store_item.data(Qt.ItemDataRole.UserRole) == self.current_session_id):
                rebuilding_selection[0] = self.current_session_id
                try:
                    self.shop_list.setCurrentItem(selected_store_item)
                finally:
                    rebuilding_selection[0] = None
            if group_scope_valid() and selection_changed:
                current_item = self.shop_list.currentItem()
                current_key = current_item.data(Qt.ItemDataRole.UserRole) if current_item else None
                if (isinstance(current_key, str) and not current_key.startswith('group:')
                        and current_key != self.current_session_id):
                    # Signals were blocked during rebuilding: a synchronous
                    # selection of another row has not switched its page.
                    # Do not leave that row presented as the open store.
                    current_store = next((self.shop_list.item(i) for i in range(self.shop_list.count())
                                          if self.shop_list.item(i).data(Qt.ItemDataRole.UserRole)
                                          == self.current_session_id), None)
                    self.shop_list.setCurrentItem(current_store)
            self.shop_list.blockSignals(False)
            self.shop_list.doItemsLayout()
            self._shop_list_failed_scroll = None
            self._set_shop_list_read_failed(False)
            self._update_platform_filter_visibility(sessions, focus_scope, revision)
            if (revision != self._shop_focus_refresh_revision
                    or focus_scope != (self.platform_filter.currentData(), self.search.text(),
                                       self.session_filter.tabData(self.session_filter.currentIndex()))):
                self._finish_shop_card_focus(focus_guard)
                return
            self._displayed_receive_warnings = displayed_receive_warnings
            self.shop_list.verticalScrollBar().setValue(scroll)
        except Exception:
            self.shop_list.blockSignals(False)
            # 重建中断：签名作废，下次必须恢复完整重建。
            self._shop_list_signature = None
            self._displayed_receive_warnings = {}
            if (not self._shop_list_read_failed or self._shop_list_failed_scroll is None
                    or self._shop_list_failed_scroll[0] != scope):
                self._shop_list_failed_scroll = (scope, scroll)
            self._set_shop_list_read_failed(True)
            self.status.setText("店铺列表暂不可用，当前平台页面保持打开")
        finally:
            if selection_model is not None and selection_observer is not None:
                try:
                    selection_model.currentChanged.disconnect(selection_observer)
                except (RuntimeError, TypeError):
                    pass
        try:
            self._sync_workspace_title()
        finally:
            self._finish_shop_card_focus(focus_guard)

    def _update_platform_filter_visibility(self, sessions, scope, revision):
        """Hide the extra filter for small fleets without hiding an active choice."""
        try:
            # The displayed rows may already be filtered; a search result is
            # not evidence that the rest of the fleet has disappeared.
            all_sessions = sessions if not scope[0] and not scope[1] else self.registry.list_sessions()
            if not isinstance(all_sessions, (list, tuple)):
                return
            platforms = set()
            for item in all_sessions:
                platform = item.get("platform") if isinstance(item, dict) else None
                if not isinstance(platform, str) or not platform.strip():
                    return
                platforms.add(platform)
            if (self._disposed or revision != self._shop_focus_refresh_revision
                    or scope != (self.platform_filter.currentData(), self.search.text(),
                                 self.session_filter.tabData(self.session_filter.currentIndex()))):
                return
            keep_visible = bool(scope[0]) or self.platform_filter.hasFocus() or self.platform_filter.view().isVisible()
            self.platform_filter.setVisible(len(platforms) > 2 or keep_visible)
        except Exception:
            # An optional aggregate must not hide the existing control or make
            # the actual shop list appear to have failed.
            return

    def _set_shop_list_read_failed(self, failed):
        """A partially rebuilt sidebar must not look complete or be actionable."""
        was_failed = self._shop_list_read_failed
        if failed and not was_failed:
            sid = self.current_session_id
            context = self._workspace_context
            page = self.pages.currentWidget()
            if (sid and context is not None and context[0] == sid
                    and context[1] == self._shop_card_menu_epoch
                    and self.browsers.get(sid) is page):
                self._workspace_list_failure_snapshot = (context, sid, page, self._embedded_page_epoch,
                                                         self._identity_epochs.get(sid, 0),
                                                         self._shop_card_menu_epoch)
            else:
                self._workspace_list_failure_snapshot = None
        self._shop_list_read_failed = failed
        if failed:
            snapshot = getattr(self, '_workspace_list_failure_snapshot', None)
            if snapshot is not None and snapshot[5] != self._shop_card_menu_epoch:
                snapshot = None
            self._shop_card_menu_epoch += 1
            self._workspace_list_failure_snapshot = ((*snapshot[:5], self._shop_card_menu_epoch)
                                                     if snapshot is not None else None)
            menu = self._shop_card_menu
            if menu is not None:
                menu.close()
        self.shop_list.setEnabled(not failed)
        self.shop_list_error.setVisible(failed)
        self.shop_search_empty.setVisible(
            not failed and bool(self.search.text().strip()) and self.shop_list.count() == 0
        )
        restore = getattr(self, "shops_restore_button", None)
        if restore is not None:
            restore.setAccessibleName("展开店铺，列表读取失败" if failed else "展开店铺")
            restore.setToolTip("店铺列表读取失败，请展开后重试" if failed else "展开店铺")
            restore.setStyleSheet(
                "QPushButton#receptionShopRestore { border:1px solid #C35616; background:#FFF4E8; }"
                if failed else "")
        if not failed and self.status.text() == "店铺列表暂不可用，当前平台页面保持打开":
            self.status.setText("店铺列表已恢复；各店接待状态请分别核对。")
        if not failed and was_failed:
            snapshot, self._workspace_list_failure_snapshot = getattr(self, '_workspace_list_failure_snapshot', None), None
            if snapshot is not None and snapshot[5] == self._shop_card_menu_epoch:
                context, sid, page, page_epoch, identity_epoch, _ = snapshot
                self._revalidate_unchanged_workspace(context, context[1], sid, page, page_epoch, identity_epoch)

    def _cancel_pilot_once(self):
        once = getattr(self, "_pilot_once", None)
        if once is not None:
            once.cancel()

    def _step_pilot_once(self):
        once = getattr(self, "_pilot_once", None)
        if once is None:
            return
        state = once.step()
        if state not in {"NEW", "WAIT_READY"}:
            if self._pilot_once_timer is not None:
                self._pilot_once_timer.stop()
            reasons = {
                "CANCELLED": "操作或页面已变化",
                "TIMEOUT": "页面核验超时",
                "MODE_OR_HOST_INVALID": "受控模式或窗口状态不可用",
                "BINDING_INVALID": "目标店铺身份或绑定未通过核验",
                "FLEET_UNVERIFIED": "其他店铺状态或发送清理待核验",
                "SELECTION_FAILED": "目标店铺页面未能打开",
                "SELECTION_CHANGED": "目标店铺已切换",
                "NAVIGATION_CHANGED": "聊天页面已变化",
                "NAVIGATION_UNVERIFIED": "聊天页面地址待核验",
                "UI_NOT_READY": "试运行控件尚未就绪",
                "BINDING_CHANGED": "店铺身份或接待状态已变化",
                "NOT_STARTED": "试运行许可未建立",
                "ERROR": "启动核验出错",
            }
            if state != "REQUESTED":
                reason = reasons.get(state, "启动状态未知")
                self.status.setText("本次指定店试运行未启动：" + reason)
            # Fixed state only: no account, message or ledger identifiers.
            print("pilot_once_state=" + (state if state in reasons or state == "REQUESTED" else "UNKNOWN"), flush=True)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._restored:
            self._restored = True
            if getattr(self, "_startup_session_id", None) is not None:
                # The integrated single-shop launcher opens the requested page.
                return
            sessions = self.registry.list_sessions() if not self._registry_error else []
            if self._pilot_once is not None:
                # This explicit launch is target-only; background-opening other
                # stores can create lifecycle signals during the attempt.
                self._pilot_once_timer = QTimer(self)
                self._pilot_once_timer.setInterval(500)
                self._pilot_once_timer.timeout.connect(self._step_pilot_once)
                self._step_pilot_once()
                if self._pilot_once.state in {"NEW", "WAIT_READY"}:
                    self._pilot_once_timer.start()
                return
            if sessions:
                selected = max(sessions, key=lambda s: float(s.get("last_opened_at") or 0))
                self.open_session(selected["session_id"])
                # Background-open every other shop on restart. Previously only the
                # single MRU page was opened, so douyin shops had no browser in
                # self.browsers and the 15s identity timer never probed them --
                # live identity stayed "unverified" even though login was valid.
                # open() is a no-op when the page already has a URL, so this is
                # safe to call alongside the foreground open_session above.
                # 2026-11-14 切换卡顿优化：PlatformBrowser 构造在 UI 线程，
                # 多店串行预热会让启动后的首次交互卡顿数秒；改为逐帧调度，
                # 每帧只建一店，余店让出事件循环。
                _warm_queue = [s["session_id"] for s in sessions
                               if s["session_id"] != selected["session_id"]]

                def _warm_next():
                    if self._disposed or not _warm_queue:
                        return
                    sid = _warm_queue.pop(0)
                    try:
                        self.ensure_session_browser(sid)
                        br = self.browsers.get(sid)
                        if br is not None:
                            br.open()
                    except Exception:
                        pass
                    QTimer.singleShot(50, _warm_next)

                QTimer.singleShot(50, _warm_next)
                # 启动预热之后，周期性补建缺失/已销毁的浏览器（首次切店兜底）。
                self._idle_prewarm_timer.start()

    def _toggle_platform_group(self, platform):
        if platform in self._collapsed_platforms:
            self._collapsed_platforms.discard(platform)
        else:
            self._collapsed_platforms.add(platform)
        self.refresh_sessions()

    def _selection_changed(self, current, previous):
        # A menu action belongs to the context in which the menu was opened,
        # even if the selection subsequently returns to the same shop.
        old_epoch = self._shop_card_menu_epoch
        context = self._workspace_context
        sid_before = self.current_session_id
        page_before = self.browsers.get(sid_before)
        page_epoch = self._embedded_page_epoch
        identity_epoch = self._identity_epochs.get(sid_before, 0)
        self._shop_card_menu_epoch += 1
        if self._shop_list_read_failed:
            self._workspace_context = None
            self._sync_reception_status_summary()
            return
        sid = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        group = isinstance(sid, str) and sid.startswith("group:")
        if sid and not group:
            epoch = self._shop_card_menu_epoch
            if not self._shop_selection_item_valid(current, sid):
                if (not self._disposed and self._shop_card_menu_epoch == epoch
                        and self.current_session_id == sid_before
                        and self.shop_list.currentItem() is current):
                    self._restore_failed_shop_selection(sid_before)
                    self._revalidate_unchanged_workspace(context, old_epoch, sid_before, page_before,
                                                         page_epoch, identity_epoch)
                    if (not self._disposed and self._shop_card_menu_epoch == epoch
                            and self.current_session_id == sid_before):
                        self.status.setText("店铺状态已变化，请刷新列表后重新选择。")
                return
            if (self._disposed or self._shop_card_menu_epoch != epoch
                    or self.current_session_id != sid_before
                    or self.shop_list.currentItem() is not current):
                return
        if sid and not group and sid != sid_before:
            self.delete_shop_button.setEnabled(not getattr(self, "_shop_switch_faulted", False))
            self.open_session(sid)
            return
        # A page or registry read can synchronously change the selection. A
        # nested no-op selection still invalidates old action epochs, but must
        # not recursively enter the same page lookup again.
        if getattr(self, "_workspace_selection_revalidating", False):
            return
        self._workspace_selection_revalidating = True
        try:
            if sid and not group:
                self.delete_shop_button.setEnabled(not getattr(self, "_shop_switch_faulted", False))
                self.open_session(sid)
            if self._shop_card_menu_epoch == old_epoch + 1:
                self._revalidate_unchanged_workspace(context, old_epoch, sid_before, page_before,
                                                     page_epoch, identity_epoch)
        finally:
            if (not self._disposed and sid_before == self.current_session_id
                    and context is not None and self._workspace_context is context
                    and context[1] != self._shop_card_menu_epoch):
                # A nested selection invalidated the old scope without
                # installing a newer one. Fail closed rather than leaving an
                # apparently usable heading and zoom bound to an old epoch.
                self._workspace_context = None
                if hasattr(self, 'reception_status_detail'):
                    self._visible_auto_status_context = None
                    self._sync_reception_status_summary()
                else:
                    self._sync_workspace_title()
            self._workspace_selection_revalidating = False

    def _revalidate_unchanged_workspace(self, context, old_epoch, sid, page, page_epoch, identity_epoch):
        """Renew only the current page scope after a selection that did not switch it."""
        epoch = self._shop_card_menu_epoch
        def current():
            return (not self._disposed and not self._shop_list_read_failed
                    and not getattr(self, "_shop_switch_faulted", False)
                    and sid and sid == self.current_session_id
                    and self._shop_card_menu_epoch == epoch
                    and self._embedded_page_epoch == page_epoch
                    and self._identity_epochs.get(sid, 0) == identity_epoch
                    and self._workspace_context is context
                    and self.browsers.get(sid) is page and self.pages.currentWidget() is page)
        def retire_if_owned():
            # A nested refresh or selection owns any newer context. Only
            # downgrade the still-unclaimed old one after a page/identity
            # change during our read, never overwrite a newer shop's state.
            if (not self._disposed and sid == self.current_session_id
                    and self._shop_card_menu_epoch == epoch and self._workspace_context is context):
                self._workspace_context = None
                self._sync_reception_status_summary()
                self._restore_page_zoom()
        if not current():
            retire_if_owned()
            return
        valid = (context is not None and context[0] == sid and context[1] == old_epoch)
        if valid:
            first = self._reception_status_binding(sid)
            valid = current() and first is not None and first == context[2]
        if valid:
            second = self._reception_status_binding(sid)
            valid = current() and second == context[2]
        if not current():
            retire_if_owned()
            return
        self._workspace_context = (sid, epoch, context[2]) if valid else None
        self._sync_reception_status_summary()
        self._restore_page_zoom()

    def _shop_selection_item_valid(self, item, sid):
        try:
            card = self.shop_list.itemWidget(item)
            capture = getattr(card, '_management_capture', None)
            current = getattr(card, '_management_current', None)
            if not callable(capture) or not callable(current):
                return False
            scope = capture()
            return (scope is not None and current(scope) is True
                    and self.shop_list.row(item) >= 0
                    and item.data(Qt.ItemDataRole.UserRole) == sid
                    and self.shop_list.itemWidget(item) is card)
        except Exception:
            return False

    def _request_reception_item(self, item):
        if self._shop_list_read_failed:
            return
        sid = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if isinstance(sid, str) and sid.startswith("group:"):
            self._toggle_platform_group(sid.split(":", 1)[1])
            return
        if sid:
            scope = (self.current_session_id, self._shop_card_menu_epoch)
            if not self._shop_selection_item_valid(item, sid):
                if (not self._disposed and sid == scope[0]
                        and getattr(self, "_shop_switch_faulted", False)
                        and sid in self.browsers):
                    # faulted 锁死态下卡片 scope 校验必然失败（unchanged()
                    # 把 faulted 列为失效条件 → capture_management_scope
                    # 返回 None）——若在此早退，键盘激活当前店的恢复入口
                    # 被堵死（死锁循环）。键盘激活是显式恢复意图，绕过
                    # scope 校验直达 open_session 的恢复链。
                    self.open_session(sid)
                    if (getattr(self, "_shop_switch_faulted", False)
                            or self.current_session_id != sid):
                        return
                    self.tool_requested.emit("reception")
                    return
                if not self._disposed and scope == (self.current_session_id, self._shop_card_menu_epoch):
                    if sid == scope[0]:
                        self._sync_workspace_title()
                    if not self._disposed and scope == (self.current_session_id, self._shop_card_menu_epoch):
                        self.status.setText("店铺状态已变化，请刷新列表后重新选择。")
                return
        if not self._disposed and sid and sid == self.current_session_id and sid in self.browsers:
            if getattr(self, "_shop_switch_faulted", False):
                self.open_session(sid)
                if getattr(self, "_shop_switch_faulted", False) or self.current_session_id != sid:
                    return
            self.tool_requested.emit("reception")

    def _show_shop_tools_menu(self, pos):
        """「+」右键弹出店铺工具菜单：登录、自动回复、检查店铺、检测页面结构。"""
        if self._disposed:
            return
        menu = getattr(self, "shop_tools_menu", None)
        if menu is None or not menu.actions():
            return
        menu.popup(self.add_shop_button.mapToGlobal(pos))

    def _shop_fallback_mode(self, session):
        """Describe the saved fallback configuration for a verified store."""
        try:
            if not isinstance(session, dict) or session.get("identity_verified") is not True:
                return None
            sid = session.get("shop_id")
            if not isinstance(sid, str) or not sid.strip():
                return None
            from core.reception_settings import global_fallback
            from core.shop_fallback_config import fallback_mode
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            policy = global_fallback()
            mode = fallback_mode(root, sid, policy["enabled"] and bool(policy["content"]))
            if mode is None and policy["enabled"] and not policy["content"]:
                return "missing"
            return mode
        except Exception:
            return None

    @staticmethod
    def _shop_card_binding(session):
        if not isinstance(session, dict):
            return None
        keys = ("session_id", "platform", "browser_engine", "profile_dir", "cache_dir",
                "created_at", "identity_verified", "verified_at", "shop_id", "user_id", "legacy_account")
        return tuple(session.get(key) for key in keys)

    def _shop_list_context_menu(self, pos, keyboard=False):
        # Keyboard context-menu events are delivered to the focused list;
        # mouse events on an embedded card are delivered to that card.
        item = self.shop_list.currentItem() if keyboard else self.shop_list.itemAt(pos)
        if item is None:
            return
        sid = item.data(Qt.ItemDataRole.UserRole)
        card = self.shop_list.itemWidget(item)
        anchor = self.shop_list.visualItemRect(item).center() if keyboard else pos
        self._show_shop_card_menu(sid, item, card, self.shop_list.viewport().mapToGlobal(anchor))

    def _shop_card_is_visible(self, sid):
        # Status refreshes rebuild card widgets. A still-visible row with the
        # same session may keep its menu; filtered or removed rows may not.
        if self._shop_list_read_failed:
            return False
        for row in range(self.shop_list.count()):
            item = self.shop_list.item(row)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == sid:
                return self.shop_list.itemWidget(item) is not None
        return False

    def _show_stale_shop_menu_notice(self, serial):
        """Tell the operator to refresh; never retarget an old menu action."""
        try:
            from PyQt6 import sip
            if sip.isdeleted(self) or self._disposed or serial != self._shop_menu_notice_serial:
                return
            self._shop_menu_notice_label.setText("店铺状态已变化，请刷新列表后重新打开菜单。")
            self._shop_menu_notice_label.setAccessibleName(self._shop_menu_notice_label.text())
            self._shop_menu_notice.show()
        except (RuntimeError, AttributeError):
            pass

    def _retry_stale_shop_menu(self):
        try:
            from PyQt6 import sip
            if sip.isdeleted(self) or self._disposed:
                return
            serial = self._shop_menu_notice_serial
            self.refresh_sessions()
            if (sip.isdeleted(self) or self._disposed or serial != self._shop_menu_notice_serial
                    or sip.isdeleted(self._shop_menu_notice_label)):
                return
            self._shop_menu_notice_label.setText("已请求刷新，请重新打开店铺菜单核对。")
            self._shop_menu_notice_label.setAccessibleName(self._shop_menu_notice_label.text())
        except RuntimeError:
            return

    def _show_shop_card_menu(self, sid, item, card, global_pos):
        if self._disposed or not isinstance(sid, str) or not sid or sid.startswith("group:"):
            return
        self._shop_menu_notice_serial += 1
        serial = self._shop_menu_notice_serial
        # A new menu request retires the old menu even when the requested row
        # is stale, so an old shop's actions cannot be mistaken for this shop.
        from PyQt6 import sip
        def request_current():
            return (not sip.isdeleted(self) and not self._disposed
                    and serial == self._shop_menu_notice_serial)
        previous = self._shop_card_menu
        if previous is not None:
            try:
                previous.close()
            except RuntimeError:
                pass
            if sip.isdeleted(self):
                return
            newer_menu = self._shop_card_menu is not previous and self._shop_card_menu is not None
            if self._shop_card_menu is previous:
                self._shop_card_menu = None
            try:
                previous.deleteLater()
            except RuntimeError:
                pass
            if newer_menu or serial != self._shop_menu_notice_serial:
                return
        try:
            if sid in self._deleting_sessions or self.shop_list.itemWidget(item) is not card or card is None:
                self._show_stale_shop_menu_notice(serial)
                return
            # A visible row may outlive the binding from which it was built.
            # Capture its existing, guarded management scope before reading
            # the registry; otherwise a stale card can target a rebound shop.
            capture = getattr(card, "_management_capture", None)
            current = getattr(card, "_management_current", None)
            if not callable(capture) or not callable(current):
                self._show_stale_shop_menu_notice(serial)
                return
            scope = capture()
            if not request_current():
                return
            binding = self._shop_card_binding(self.registry.get(sid))
            if not request_current():
                return
            valid_scope = current(scope) if scope is not None else False
            if not request_current():
                return
            if scope is None or binding is None or binding[0] != sid or valid_scope is not True:
                self._show_stale_shop_menu_notice(serial)
                return
        except Exception:
            self._show_stale_shop_menu_notice(serial)
            return
        try:
            if current(scope) is not True:
                self._show_stale_shop_menu_notice(serial)
                return
            if not request_current():
                return
        except Exception:
            self._show_stale_shop_menu_notice(serial)
            return
        menu = QMenu(self)
        if not request_current() or self._shop_card_menu is not None:
            if not sip.isdeleted(menu):
                menu.deleteLater()
            return
        try:
            menu.setObjectName("receptionShopCardMenu")
            menu.setToolTipsVisible(True)
            menu.setStyleSheet("""
            QMenu#receptionShopCardMenu { background:#FFFFFF; color:#142235;
                border:1px solid #DCE4EF; border-radius:6px; padding:4px; }
            QMenu#receptionShopCardMenu::item { padding:8px 18px 8px 34px; border-radius:4px; font-size:13px; }
            QMenu#receptionShopCardMenu::icon { left:9px; }
            QMenu#receptionShopCardMenu::item:selected { background:#ECF4FF; color:#315FDB; }
            QMenu#receptionShopCardMenu::separator { height:1px; background:#E4EAF2; margin:4px 8px; }
            """)
        except RuntimeError:
            if not sip.isdeleted(menu):
                menu.deleteLater()
            return
        if not request_current() or self._shop_card_menu is not None or sip.isdeleted(menu):
            if not sip.isdeleted(menu):
                menu.deleteLater()
            return
        self._shop_card_menu = menu
        def menu_objects_alive(*objects):
            if sip.isdeleted(self):
                return False
            if (not request_current() or self._shop_card_menu is not menu
                    or sip.isdeleted(menu) or any(sip.isdeleted(obj) for obj in objects)):
                if self._shop_card_menu is menu:
                    self._shop_card_menu = None
                if not sip.isdeleted(menu):
                    menu.deleteLater()
                return False
            return True
        epoch = self._shop_card_menu_epoch
        identity_epoch = self._identity_epochs.get(sid, 0)
        current_sid = self.current_session_id
        reload_browser = self.browsers.get(sid)
        token = {"used": False}
        setup_scope = {"embedded": False}

        def setup_context_valid():
            """The menu target must remain the same across navigation."""
            try:
                current_binding = self._shop_card_binding(self.registry.get(sid))
                visible = self._shop_card_is_visible(sid)
                # Before the form is embedded, a replaced menu retires the
                # one-shot request. Once embedded, the form can safely outlive
                # that menu while all store and identity checks remain active.
                return (visible and current_binding == binding and not self._disposed
                        and not getattr(self, "_shop_switch_faulted", False)
                        and (setup_scope["embedded"] or self._shop_card_menu is menu)
                        and self._shop_card_menu_epoch == epoch
                        and self.current_session_id == current_sid
                        and self._identity_epochs.get(sid, 0) == identity_epoch
                        and sid not in self._deleting_sessions)
            except Exception:
                return False

        def promote_setup_context():
            # Promotion must be synchronous and only after the still-current
            # menu's exact store has successfully been embedded.
            if setup_context_valid() is not True:
                return False
            setup_scope["embedded"] = True
            return True

        def page_context_valid():
            """Page actions apply only to the current, still-owned platform page."""
            try:
                if (self._disposed or getattr(self, "_shop_switch_faulted", False)
                        or self._shop_card_menu is not menu or self._shop_card_menu_epoch != epoch
                        or current_sid != sid or self.current_session_id != sid
                        or self._identity_epochs.get(sid, 0) != identity_epoch
                        or sid in self._deleting_sessions or reload_browser is None
                        or getattr(reload_browser, "_disposed", False)
                        or self.browsers.get(sid) is not reload_browser):
                    return False
                record = self.registry.get(sid)
                owned_page = self.pages.currentWidget()
                browser_session = getattr(reload_browser, "session", None)
                if (not isinstance(record, dict) or not isinstance(browser_session, dict)
                        or any(record.get(k) != browser_session.get(k)
                               for k in ("session_id", "platform", "shop_id", "user_id"))):
                    return False
                # Registry and page lookups can synchronously change filters,
                # even if the selected session and identity stay unchanged.
                visible = self._shop_card_is_visible(sid)
                # Recheck identity and selection after the visibility lookup,
                # which can itself reenter Qt selection or identity handling.
                return (visible and self._shop_card_binding(record) == binding and owned_page is reload_browser
                        and not self._disposed and not getattr(self, "_shop_switch_faulted", False)
                        and self._shop_card_menu is menu and self._shop_card_menu_epoch == epoch
                        and self.current_session_id == sid and self.browsers.get(sid) is reload_browser
                        and self._identity_epochs.get(sid, 0) == identity_epoch
                        and sid not in self._deleting_sessions)
            except Exception:
                return False

        def execute(tool):
            if token["used"]:
                return
            token["used"] = True
            try:
                current_binding = self._shop_card_binding(self.registry.get(sid))
                # Registry and Qt access may synchronously reenter selection.
                # Check the context again after both reads.
                visible = self._shop_card_is_visible(sid)
                valid = (not self._disposed and self._shop_card_menu is menu
                         and self._shop_card_menu_epoch == epoch
                         and self.current_session_id == current_sid
                         and self._identity_epochs.get(sid, 0) == identity_epoch
                         and sid not in self._deleting_sessions
                         and visible and current_binding == binding)
            except Exception:
                valid = False
            if not valid:
                self.status.setText("店铺状态已变化，请重新打开该店菜单。")
                if self._shop_card_menu is menu:
                    self._show_stale_shop_menu_notice(serial)
                return
            if tool == "delete":
                # The existing confirmation owns the deletion workflow. Bind
                # it to the selected card and recheck after the modal dialog.
                def delete_context_valid():
                    try:
                        return (not self._disposed and not self._shop_list_read_failed
                                and not getattr(self, "_shop_switch_faulted", False)
                                and self._shop_card_menu_epoch == epoch
                                and self.current_session_id == current_sid
                                and self._identity_epochs.get(sid, 0) == identity_epoch
                                and self.shop_list.currentItem() is item
                                and self._shop_card_is_visible(sid)
                                and self._shop_card_binding(self.registry.get(sid)) == binding)
                    except Exception:
                        return False
                if delete_context_valid():
                    self.delete_shop(context_guard=delete_context_valid)
                return
            if tool == "reload":
                if not page_context_valid() or not callable(getattr(reload_browser, "reload", None)):
                    if self.current_session_id == sid:
                        self.status.setText("店铺页面状态已变化，未请求重新加载；请重新选择店铺。")
                    return
                try:
                    reload_browser.reload()
                except Exception:
                    if page_context_valid():
                        self.status.setText("重新加载请求结果未确认，请核对页面与接待状态。")
                else:
                    if page_context_valid():
                        self.status.setText("已请求重新加载；页面和接待状态请核对。")
                return
            if tool == "login":
                if not page_context_valid() or not callable(getattr(reload_browser, "login", None)):
                    if not self._disposed and self.current_session_id == sid:
                        self.status.setText("店铺页面状态已变化，未请求登录；请重新选择店铺。")
                    return
                try:
                    self._navigate_platform("login", context_guard=page_context_valid)
                except Exception:
                    if not self._disposed:
                        self.status.setText("上一项登录操作结果待核验，请核对原店接待及登录状态。")
                    return
                # Pausing or authorizing can already have taken effect even if
                # the context changes before the platform page is opened.
                if not self._disposed and not page_context_valid():
                    self.status.setText("上一项登录操作可能已暂停原店或请求登录，请核对原店状态。")
                return
            if tool == "shop_setup":
                # One-shot request retains the exact card identity across the
                # synchronous tool signal. Never fall back to the active shop.
                request = (sid, binding, setup_context_valid, promote_setup_context)
                self._pending_shop_setup_request = request
                try:
                    self.tool_requested.emit(tool)
                finally:
                    if getattr(self, "_pending_shop_setup_request", None) is request:
                        self._pending_shop_setup_request = None
                return
            if tool == "shop_fallback":
                # Navigation carries the original card binding; it must never
                # default to the currently selected or first available shop.
                request = (sid, binding, identity_epoch, setup_context_valid)
                self._pending_shop_fallback_request = request
                try:
                    self.tool_requested.emit(tool)
                finally:
                    if getattr(self, "_pending_shop_fallback_request", None) is request:
                        self._pending_shop_fallback_request = None
                return
            if tool == "shop_manager":
                self.management_session_id = sid
            elif tool == "shop_settings":
                self.settings_session_id = sid
            else:
                self.strategy_session_id = sid
            self.tool_requested.emit(tool)

        card_actions = {}
        for title, tool, icon_name in (("店铺管理", "shop_manager", "shop"),
                                      ("基础设置", "shop_setup", "setup"),
                                      ("AI设置", "shop_settings", "ai"),
                                      ("回复策略", "shop_strategy", "strategy"),
                                      ("单店兜底回复", "shop_fallback", "strategy")):
            action = menu.addAction(title)
            if not menu_objects_alive(action):
                return
            action.setObjectName("shopCardMenu_" + tool)
            card_actions[tool] = action
            if not menu_objects_alive(action):
                return
            action.setIcon(_shop_card_menu_icon(icon_name))
            if not menu_objects_alive(action):
                return
            if tool in ("shop_setup", "shop_settings", "shop_strategy"):
                action.setToolTip("打开右键店铺的" + title + "。")
                if not menu_objects_alive(action):
                    return
            if tool == "shop_fallback":
                action.setEnabled(binding[6] is True and isinstance(binding[8], str) and bool(binding[8]))
                if not menu_objects_alive(action):
                    return
                action.setToolTip("打开本店未答超时兜底设置；不会自动保存或修改接待状态。")
                if not menu_objects_alive(action):
                    return
            action.triggered.connect(lambda _checked=False, key=tool: execute(key))
            if not menu_objects_alive(action):
                return
        separator = menu.addSeparator()
        if not menu_objects_alive(separator):
            return
        first_separator = separator
        reload_action = menu.addAction("重新加载当前接待页")
        if not menu_objects_alive(reload_action):
            return
        reload_action.setObjectName("shopCardMenu_reload")
        if not menu_objects_alive(reload_action):
            return
        reload_action.setIcon(_shop_card_menu_icon("refresh"))
        if not menu_objects_alive(reload_action):
            return
        reload_enabled = page_context_valid() and callable(getattr(reload_browser, "reload", None))
        if not menu_objects_alive(reload_action):
            return
        reload_action.setEnabled(reload_enabled)
        if not menu_objects_alive(reload_action):
            return
        reload_action.setToolTip("重新加载平台页面后请核对接待状态；非当前店铺请先选店。")
        if not menu_objects_alive(reload_action):
            return
        reload_action.triggered.connect(lambda _checked=False: execute("reload"))
        if not menu_objects_alive(reload_action):
            return
        separator = menu.addSeparator()
        if not menu_objects_alive(separator):
            return
        login_action = menu.addAction("暂停接待并打开登录页")
        if not menu_objects_alive(login_action):
            return
        login_action.setObjectName("shopCardMenu_login")
        if not menu_objects_alive(login_action):
            return
        login_action.setIcon(_shop_card_menu_icon("user"))
        if not menu_objects_alive(login_action):
            return
        login_enabled = page_context_valid() and callable(getattr(reload_browser, "login", None))
        if not menu_objects_alive(login_action):
            return
        login_action.setEnabled(login_enabled)
        if not menu_objects_alive(login_action):
            return
        login_action.setToolTip("将请求暂停本店接待并打开平台登录页，是否退出或需要扫码以平台页面为准；非当前店铺请先选店。")
        if not menu_objects_alive(login_action):
            return
        login_action.triggered.connect(lambda _checked=False: execute("login"))
        if not menu_objects_alive(login_action):
            return
        delete_action = menu.addAction("删除店铺…")
        if not menu_objects_alive(delete_action):
            return
        delete_action.setObjectName("shopCardMenu_delete")
        if not menu_objects_alive(delete_action):
            return
        delete_action.setIcon(_shop_card_menu_icon("delete-danger"))
        if not menu_objects_alive(delete_action):
            return
        delete_action.setEnabled(self.shop_list.currentItem() is item)
        if not menu_objects_alive(delete_action):
            return
        delete_action.setToolTip("删除当前选中的店铺前会再次确认；其他店铺请先选中。")
        if not menu_objects_alive(delete_action):
            return
        delete_action.triggered.connect(lambda _checked=False: execute("delete"))
        if not menu_objects_alive(delete_action):
            return
        # Place the existing actions in the reference menu's visual sequence;
        # the extra shop-management entry remains available after reload.
        anchor = card_actions["shop_manager"]
        for moving in (card_actions["shop_setup"], card_actions["shop_settings"], reload_action):
            menu.insertAction(anchor, moving)
            if not menu_objects_alive(anchor, moving):
                return
        menu.insertAction(reload_action, first_separator)
        if not menu_objects_alive(reload_action, first_separator):
            return
        # Popup construction and action creation can synchronously reenter Qt.
        try:
            still_current = current(scope) is True and self._shop_card_menu is menu
        except Exception:
            still_current = False
        if not menu_objects_alive():
            return
        if not still_current:
            if self._shop_card_menu is menu:
                self._shop_card_menu = None
                self._show_stale_shop_menu_notice(serial)
            menu.deleteLater()
            return
        try:
            menu.popup(global_pos)
        except RuntimeError:
            return
        if not sip.isdeleted(self) and not sip.isdeleted(menu) and self._shop_card_menu is menu and serial == self._shop_menu_notice_serial:
            self._shop_menu_notice.hide()

    def _activate_shop_item(self, item, sid):
        """点店铺卡片 = 选中该店铺并打开它的接待页。"""
        if self._disposed or self._shop_list_read_failed or not sid:
            return
        scope = (self.current_session_id, self._shop_card_menu_epoch)
        if not self._shop_selection_item_valid(item, sid):
            if not self._disposed and scope == (self.current_session_id, self._shop_card_menu_epoch):
                if sid == scope[0]:
                    self._sync_workspace_title()
                if not self._disposed and scope == (self.current_session_id, self._shop_card_menu_epoch):
                    self.status.setText("店铺状态已变化，请刷新列表后重新选择。")
            return
        if self.shop_list.currentItem() is not item:
            self.shop_list.setCurrentItem(item)
            # The selection signal already attempts the switch. A failed
            # switch restores the previous selection; do not attempt it twice.
            return
        self.open_session(sid)

    def _open_shop_management(self, sid, context_guard=None):
        def guard_valid():
            try:
                return context_guard is None or context_guard() is True
            except Exception:
                return False
        if self._disposed or self._shop_list_read_failed:
            return
        if not guard_valid() or not self.registry.get(sid) or self._disposed or self._shop_list_read_failed or not guard_valid():
            return
        self.management_session_id = sid
        self.tool_requested.emit("shop_manager")

    def _shop_context_blocked(self):
        """A visible page of uncertain ownership must not drive shop actions."""
        if not getattr(self, "_shop_switch_faulted", False):
            return False
        self.status.setText("店铺页面状态未恢复，请重新选择店铺后操作；仍可停止接待。")
        return True

    def _update_shop_context_warning(self):
        """Identify stop scope without trusting the currently visible page."""
        from html import escape

        def tooltip(text):
            # Qt tooltips auto-detect rich text. Wrap and escape the entire
            # message so a store name such as "<b>店名</b>" remains literal.
            return "<qt>" + escape(text, quote=True) + "</qt>"

        name = ""
        try:
            session = self.registry.get(self.current_session_id) if self.current_session_id else None
            if isinstance(session, dict) and isinstance(session.get("display_name"), str):
                name = " ".join(session["display_name"].split())
        except Exception:
            pass
        if name:
            short = name if len(name) <= 20 else name[:20] + "…"
            short_target, full_target = "“" + short + "”", "“" + name + "”"
        else:
            short_target = full_target = "上一家店（名称待核验）"
        prefix = "店铺页面切换未完成，请重新选择店铺。页面与草稿操作已暂停；单店停止作用于"
        suffix = "；全部暂停会向当前接待目标和已打开页面请求暂停，请逐店核验状态。"
        self.shop_context_warning.setText(prefix + short_target + suffix)
        self.shop_context_warning.setAccessibleName(prefix + full_target + suffix)
        self.shop_context_warning.setToolTip(tooltip(prefix + full_target + suffix))
        self.auto_reply_button.setToolTip(tooltip("当前页面未恢复；单店停止作用于" + full_target + "，不会停止其他店铺。"))
        self.pilot_button.setToolTip(tooltip("当前页面未恢复；试运行停止作用于" + full_target + "。"))
        self.fleet_pause_button.setToolTip(_FLEET_PAUSE_HELP)
        self._position_shop_context_warning()

    def _position_shop_context_warning(self):
        warning = getattr(self, "shop_context_warning", None)
        pages = getattr(self, "pages", None)
        if warning is None or pages is None or warning.isHidden():
            return
        origin = pages.mapTo(self, QPoint(0, 0))
        width = max(1, pages.width() - 16)
        height = max(40, warning.heightForWidth(width) + 4)
        warning.setGeometry(origin.x() + 8, origin.y() + 8, width, height)
        warning.raise_()

    def _disable_inconsistent_shop_actions(self):
        for name in ("refresh_button", "login_button", "logout_button", "workbench_button",
                     "delete_shop_button", "rename_shop_button", "page_zoom",
                     "page_probe_button", "remember_page_button", "auto_review_button"):
            control = getattr(self, name, None)
            if control is not None:
                control.setEnabled(False)

    def _recovered_shop_action_capabilities(self, session_id):
        """Resolve actions only after the restored page and store agree."""
        session = self.registry.get(session_id)
        browser = self.browsers.get(session_id)
        if (not session or session_id in self._deleting_sessions or browser is None
                or self.pages.currentWidget() is not browser):
            raise RuntimeError("shop_context_not_recovered")
        view = getattr(browser, "view", None)
        return {
            "refresh_button": callable(getattr(browser, "reload", None)),
            "login_button": callable(getattr(browser, "login", None)),
            "logout_button": callable(getattr(browser, "login", None)),
            "workbench_button": callable(getattr(browser, "open_workbench", None)),
            "delete_shop_button": True,
            "rename_shop_button": callable(getattr(self.registry, "rename", None)),
            "page_probe_button": callable(getattr(browser, "run_page_script", None)),
            "remember_page_button": (callable(getattr(view, "url", None))
                                     and callable(getattr(browser, "adopt_chat_url", None))
                                     and callable(getattr(self.registry, "set_custom_chat_url", None))),
        }

    def _restore_failed_shop_selection(self, session_id):
        """Keep the list selection consistent without triggering another open."""
        scroll = self.shop_list.verticalScrollBar().value()
        with QSignalBlocker(self.shop_list):
            found = None
            for index in range(self.shop_list.count()):
                item = self.shop_list.item(index)
                if session_id and item.data(Qt.ItemDataRole.UserRole) == session_id:
                    found = item
                    break
            self.shop_list.setCurrentItem(found)
            if found is None:
                self.shop_list.clearSelection()
        self.shop_list.verticalScrollBar().setValue(scroll)

    @staticmethod
    def _shop_editor_view(editor):
        cursor = editor.textCursor()
        return (editor.toPlainText(), cursor.anchor(), cursor.position(),
                editor.verticalScrollBar().value(), editor.horizontalScrollBar().value())

    @staticmethod
    def _restore_shop_editor_view(editor, view):
        text, anchor, position, vertical, horizontal = view
        with QSignalBlocker(editor):
            if editor.toPlainText() != text:
                editor.setPlainText(text)
            cursor = editor.textCursor()
            cursor.setPosition(anchor)
            cursor.setPosition(position, cursor.MoveMode.KeepAnchor)
            editor.setTextCursor(cursor)
            editor.verticalScrollBar().setValue(vertical)
            editor.horizontalScrollBar().setValue(horizontal)

    def _rollback_failed_shop_open(self, previous_id, previous_page, previous_editors, previous_stop):
        """Restore the old visible context, or lock unsafe editing until retry."""
        self.current_session_id = previous_id
        self._sync_reception_status_summary()
        restored = False
        try:
            if previous_page is not None:
                self.pages.setCurrentWidget(previous_page)
                if self.pages.currentWidget() is not previous_page:
                    raise RuntimeError("previous_shop_page_unavailable")
            elif self.pages.currentWidget() is not None:
                raise RuntimeError("previous_empty_page_unavailable")
            self._restore_shop_editor_view(self.source_text, previous_editors[0])
            self._restore_shop_editor_view(self.draft_text, previous_editors[1])
            self.draft_status.setText(previous_editors[2])
            self.generate_button.setEnabled(previous_editors[3])
            self.copy_button.setEnabled(previous_editors[4])
            restored = True
        except Exception:
            # Keep the previous store identity for its stop controls, but do
            # not allow actions in a page/editor whose association is unknown.
            self.pages.setEnabled(False)
            self.ai_panel.setEnabled(False)
            self._shop_switch_faulted = True
            self._disable_inconsistent_shop_actions()
            self._update_shop_context_warning()
            self.shop_context_warning.show()
            self._position_shop_context_warning()
        if restored and previous_editors[5] is not None:
            try:
                previous_editors[5].setFocus(Qt.FocusReason.OtherFocusReason)
            except RuntimeError:
                # A list rebuild may have destroyed the prior focused widget.
                # Its loss does not invalidate the restored shop and draft.
                pass
        try:
            self._restore_auto_controls()
            self._restore_cache_status()
            self._restore_page_zoom()
        except Exception:
            # The global pause button remains available. Never enable a
            # per-store start on the strength of an unreadable status; an
            # already enabled stop for the previous store remains available.
            with QSignalBlocker(self.auto_reply_button):
                self.auto_reply_button.setChecked(previous_stop[0])
            self.auto_reply_button.blockSignals(previous_stop[3])
            self.auto_reply_button.setText(previous_stop[2])
            self.auto_reply_button.setEnabled(previous_stop[0] and previous_stop[1])
            self.ai_generation_button.setEnabled(False)
        try:
            self._restore_failed_shop_selection(previous_id)
        except Exception:
            pass
        return restored

    def _embedded_page_changed(self, *_):
        if hasattr(self, 'page_zoom') and self.page_zoom.view().isVisible():
            # Keep the interaction scope from the old popup; a queued choice
            # must not adjust the newly selected store.
            self.page_zoom.hidePopup()
        self._embedded_page_epoch += 1
        self._sync_embedded_shop_setup()
        self._sync_reception_status_summary()

    def _show_embedded_shop_setup(self, sid, dialog, context_guard, rearm, resume_sequence):
        """Host the existing wizard without replacing or reopening the chat page."""
        if self._disposed or self._embedded_shop_setup is not None:
            return False
        previous = self.pages.currentWidget()
        state = {"sid": sid, "dialog": dialog, "previous": previous, "guard": context_guard,
                 "rearm": rearm, "resume_sequence": resume_sequence}
        self._embedded_shop_setup = state
        try:
            dialog.setParent(self.pages, Qt.WindowType.Widget)
            dialog.setMinimumSize(0, 0)
            dialog.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
            dialog._embedded_defer_callback = lambda entry=state: self._defer_embedded_shop_setup(entry)
            dialog.cancel_button.setToolTip("返回聊天并保留本次填写，可从侧栏继续。")
            discard = QPushButton("放弃本次设置", dialog)
            discard.setToolTip("放弃本次未保存的设置；已有修改时会先确认。")
            discard.setMinimumHeight(40)
            discard.clicked.connect(self._discard_embedded_shop_setup)
            dialog.cancel_button.parentWidget().layout().insertWidget(1, discard)
            state["discard_button"] = discard
            dialog.finished.connect(lambda _result, entry=state: self._finish_embedded_shop_setup(entry))
            self.pages.addWidget(dialog)
            self.pages.setCurrentWidget(dialog)
            dialog.show()
            self._sync_embedded_shop_setup()
            if self.pages.currentWidget() is not dialog:
                raise RuntimeError("setup_page_changed")
            return True
        except Exception:
            if self._embedded_shop_setup is state:
                self._embedded_shop_setup = None
            restore_previous = self.pages.currentWidget() is dialog
            if self.pages.indexOf(dialog) >= 0:
                self.pages.removeWidget(dialog)
            if restore_previous and previous is not None and self.pages.indexOf(previous) >= 0:
                self.pages.setCurrentWidget(previous)
            dialog.deleteLater()
            self._sync_embedded_shop_setup()
            return False

    def _defer_embedded_shop_setup(self, state):
        if self._embedded_shop_setup is not state:
            return
        if self.pages.currentWidget() is state["dialog"]:
            current = self.browsers.get(self.current_session_id)
            fallback = current if current is not None and self.pages.indexOf(current) >= 0 else state["previous"]
            self.pages.setCurrentWidget(fallback if fallback is not None and self.pages.indexOf(fallback) >= 0 else self.empty)
        self._sync_embedded_shop_setup()

    def _discard_embedded_shop_setup(self, *_args, force=False):
        state = self._embedded_shop_setup
        if not state:
            return False
        dialog = state["dialog"]
        try:
            dirty = dialog.values() != dialog.profile or dialog.style_combo.currentText() != dialog.initial_style
        except Exception:
            dirty = True
        if (not force and dirty and QMessageBox.question(self, "放弃店铺设置",
                "本次填写尚未保存，确定放弃吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes):
            return False
        dialog._embedded_defer_callback = None
        dialog.reject()
        return True

    def _sync_embedded_shop_setup(self, *_):
        state = getattr(self, "_embedded_shop_setup", None)
        button = getattr(self, "embedded_setup_resume", None)
        if button is None:
            return
        try:
            visible = bool(state and self.pages.currentWidget() is not state["dialog"])
            if state and not visible:
                visible = state["guard"]() is not True
            button.setText("继续店铺基础设置" if not state or self.pages.currentWidget() is not state["dialog"]
                           else "重新核对并继续设置")
            button.setVisible(visible)
        except RuntimeError:
            button.hide()

    def _resume_embedded_shop_setup(self, *_):
        state = self._embedded_shop_setup
        if not state or self._disposed:
            return False
        dialog = state["dialog"]
        try:
            if self.pages.indexOf(dialog) < 0:
                return False
            sequence = state["resume_sequence"]()
            self.pages.setCurrentWidget(dialog)
            dialog.show()
            state["rearm"](sequence)
            if state["guard"]() is not True:
                dialog.status.setText("店铺或页面状态已变化；填写内容仍保留，请复制所需内容后取消并重新打开。")
            self._sync_embedded_shop_setup()
            restore_focus = getattr(dialog, "_restore_draft_focus_on_show", None)
            if (callable(restore_focus) and self._embedded_shop_setup is state
                    and self.pages.currentWidget() is dialog and state["guard"]() is True
                    and self._embedded_shop_setup is state and self.pages.currentWidget() is dialog):
                try:
                    restore_focus(immediate=True)
                except (RuntimeError, TypeError):
                    pass  # An optional focus restore must not fail resume.
            return True
        except Exception:
            return False

    def _notify_embedded_shop_setup_context(self):
        state = self._embedded_shop_setup
        if not state:
            return
        try:
            if self.pages.currentWidget() is state["dialog"] and state["guard"]() is not True:
                state["dialog"].status.setText("店铺或页面状态已变化；填写内容仍保留，请先重新核对。")
                self.embedded_setup_resume.setText("重新核对并继续设置")
                self.embedded_setup_resume.show()
        except Exception:
            pass

    def _finish_embedded_shop_setup(self, state):
        if self._embedded_shop_setup is not state:
            return
        dialog = state["dialog"]
        self._embedded_shop_setup = None
        try:
            if self.pages.currentWidget() is dialog:
                current = self.browsers.get(self.current_session_id)
                fallback = current if current is not None and self.pages.indexOf(current) >= 0 else state["previous"]
                if fallback is not None and self.pages.indexOf(fallback) >= 0:
                    self.pages.setCurrentWidget(fallback)
                else:
                    self.pages.setCurrentWidget(self.empty)
            if self.pages.indexOf(dialog) >= 0:
                self.pages.removeWidget(dialog)
            dialog.deleteLater()
        finally:
            self._sync_embedded_shop_setup()

    def _confirm_embedded_setup_close(self):
        state = self._embedded_shop_setup
        if not state:
            return True
        dialog = state["dialog"]
        try:
            signature = (dialog.values(), dialog.style_combo.currentText())
            dirty = signature[0] != dialog.profile or signature[1] != dialog.initial_style
        except Exception:
            signature = None
            dirty = True
        if not dirty:
            return True
        if signature is not None and state.get("close_signature") == signature:
            return True
        approved = QMessageBox.question(self, "未保存的店铺设置",
            "店铺基础设置还有未保存的内容，关闭软件会丢失这些内容。确定关闭吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes
        if approved and signature is not None:
            state["close_signature"] = signature
        return approved

    @staticmethod
    def _human_watchdog_valid(rows):
        import math
        from ui.reception_pending import _watchdog_ok

        if type(rows) is not list or len(rows) > 8:
            return False
        samples = []
        for row in rows:
            if type(row) is not dict:
                return False
            sample = dict(row)
            if row.get('c'):
                first_seen = sample.pop('first_seen', None)
                if type(first_seen) not in (int, float) or not math.isfinite(first_seen):
                    return False
            samples.append(sample)
        return _watchdog_ok(samples)

    @staticmethod
    def _human_review_store_key(session):
        from core.reception_reply_obligation import SUPPORTED_PLATFORMS, obligation_store_key
        platform = session.get('platform')
        if session.get('identity_verified') is True and type(platform) is str and platform in SUPPORTED_PLATFORMS:
            shop = session.get('shop_id')
            if type(shop) is str and shop:
                return obligation_store_key(platform, shop)
        return None

    def _fallback_followups(self):
        from inspect import getattr_static
        core = getattr(getattr(self, "auto_controller", None), "core", None)
        bridge = getattr(core, "_chat_bridge", None)
        if getattr_static(bridge, "followups", None) is None:
            return None
        return bridge.followups

    @staticmethod
    def _answered_followup_link(case):
        from ui.reply_quality_history import ReconciliationConversation, ReconciliationTarget

        if not isinstance(case, dict) or case.get("delivery") != "ANSWER_PRESENT":
            return None
        try:
            target = ReconciliationTarget(case["case_key"], case["platform"], case["shop_id"], case["buyer_id"])
            return ReconciliationConversation(target, case["operator_id"], case["conversation_id"], case["source_id"])
        except (KeyError, ValueError):
            return None

    def _answered_followup_rows(self, followups, owners):
        """Project existing cases with their exact account binding, including historical accounts."""
        from core.reception_followup import REASON_LABELS

        rows = []
        for owner, cases in followups.items():
            match = owners.get(owner)
            for case in cases:
                if case.get("delivery") != "ANSWER_PRESENT":
                    continue
                link = self._answered_followup_link(case)
                sid, binding, epoch = "", None, None
                shop = f"店铺尾号 {str(case['shop_id'])[-6:]}"
                account_note = "原客服账号未匹配"
                if match is not None:
                    sid, binding, epoch, shop = match
                    account_note = "" if self.account_states.get(sid) == "verified" else "登录待核验"
                detail = "原会话标识待核验" if link is None else account_note
                rows.append({
                    "sid": sid, "shop": shop, "platform": owner[0],
                    "conversation_id": str(case.get("conversation_id") or ""),
                    "message_id": case.get("source_id"), "_case_key": case["case_key"],
                    "headline": REASON_LABELS.get(case.get("reason"), "需要人工核实"),
                    "_answered": True, "_answer_link": link, "_answer_note": detail,
                    "_binding": binding, "_identity_epoch": epoch,
                    "_stale": bool(detail),
                })
        return rows

    def _refresh_human_intervention(self):
        """Collect all stores independently of the visible sidebar filter.

        A failed read is not an empty queue. Keep only last-known rows whose
        store binding still matches, mark them stale, and never use them to
        navigate. The cache is in-memory UI state, not a delivery ledger.
        """
        if self._disposed or getattr(self, '_human_alert_initializing', False):
            return
        import math
        from collections import Counter

        revision = getattr(self, '_human_intervention_revision', 0) + 1
        self._human_intervention_revision = revision
        runtime = self.store_runtime
        registry = self.registry
        scheduler = getattr(runtime, 'scheduler', None)
        review_reader = getattr(scheduler, 'pending_review_reasons', None)
        previous = getattr(self, '_human_intervention_cache', {})
        if not isinstance(previous, dict):
            previous = {}

        def current():
            return (not self._disposed and self._human_intervention_revision == revision
                    and self.registry is registry and self.store_runtime is runtime
                    and getattr(runtime, 'scheduler', None) is scheduler)

        try:
            sessions = registry.list_sessions()
            if type(sessions) is not list:
                raise ValueError('invalid store list')
        except Exception:
            if current():
                stale = [dict(row, _stale=True) for _binding, _epoch, rows in previous.values() for row in rows]
                self._update_human_intervention(stale, 1, review_unknown=callable(review_reader), answered_rows=None)
            return

        def index_sessions(items):
            if type(items) is not list:
                raise ValueError('invalid store list')
            result = {}
            for item in items:
                if type(item) is not dict or type(item.get('session_id')) is not str or not item['session_id']:
                    raise ValueError('invalid store identity')
                if item['session_id'] in result:
                    raise ValueError('duplicate store identity')
                result[item['session_id']] = item
            return result

        try:
            before = index_sessions(sessions)
        except Exception:
            if current():
                stale = [dict(row, _stale=True) for _binding, _epoch, rows in previous.values() for row in rows]
                self._update_human_intervention(stale, 1, review_unknown=callable(review_reader), answered_rows=None)
            return

        observations = {}
        for sid, session in before.items():
            try:
                binding = self._shop_card_binding(session)
                epoch = getattr(self, '_identity_epochs', {}).get(sid, 0)
                if runtime is None or binding is None or sid in self._deleting_sessions:
                    raise ValueError('store unavailable')
                data = runtime.metadata(sid)
                if (type(data) is not dict or type(data.get('enabled')) is not bool
                        or type(data.get('ready')) is not bool or type(data.get('phase')) is not str
                        or data['phase'] not in ('OFF', 'PAUSED', 'BLOCKED', 'STARTING', 'RUNNING')):
                    raise ValueError('invalid runtime status')
                if ((data['enabled'] and data['phase'] not in ('STARTING', 'RUNNING'))
                        or (not data['enabled'] and data['phase'] in ('STARTING', 'RUNNING'))
                        or (data['ready'] and (not data['enabled'] or data['phase'] != 'RUNNING'))):
                    raise ValueError('contradictory runtime status')
                if not data['enabled'] or data['phase'] != 'RUNNING' or not data['ready']:
                    state = data['phase'] if not data['enabled'] else 'WAIT'
                    observations[sid] = (binding, epoch, None, state)
                    if not current():
                        return
                    continue
                if type(data) is not dict or type(data.get('pending_replies')) is not dict:
                    raise ValueError('missing pending data')
                pending = data['pending_replies']
                rows = pending.get('watchdog')
                phase = pending.get('phase')
                if phase in ('OFF', 'WAIT', 'READING', 'SOURCE_MANAGED'):
                    observations[sid] = (binding, epoch, None, phase)
                    if not current():
                        return
                    continue
                if not self._human_watchdog_valid(rows) or phase not in ('READY', 'PARTIAL'):
                    raise ValueError('pending scan unavailable')
                clock_now = pending.get('watchdog_clock')
                if (type(clock_now) not in (int, float) or not math.isfinite(clock_now)
                        or any(row['first_seen'] > clock_now for row in rows if row['c'])):
                    raise ValueError('invalid scan clock')
                prepared = []
                for row in rows:
                    if not row['c']:
                        # The scanner allows unknown conversation identity, but
                        # it cannot be linked or timestamped as a real buyer.
                        continue
                    first_seen, clock_now = row.get('first_seen'), pending.get('watchdog_clock')
                    wait = (int(max(0, clock_now - first_seen))
                            if type(clock_now) in (int, float) and type(first_seen) in (int, float)
                            and math.isfinite(clock_now) and math.isfinite(first_seen) else 0)
                    prepared.append({'sid': sid, 'shop': str(session.get('display_name') or ''),
                                     'headline': str(row.get('h') or '未读会话'), 'wait': wait // 60 * 60,
                                     'conversation_id': row['c'],
                                     # 2026-11-26 锚点消息 id：人工介入弹窗「点击
                                     # 直达会话」的数据前提（合成聚焦请求用）。
                                     'message_id': str(row.get('m') or ''),
                                     '_binding': binding,
                                     '_identity_epoch': epoch, '_stale': False})
                if any(not row['c'] for row in rows):
                    phase = 'PARTIAL_UNIDENTIFIED_SCAN' if phase == 'PARTIAL' else 'PARTIAL_UNIDENTIFIED'
                observations[sid] = (binding, epoch, prepared, phase)
            except Exception:
                # Capture the original binding even if metadata itself failed.
                try:
                    binding = self._shop_card_binding(session)
                    epoch = getattr(self, '_identity_epochs', {}).get(sid, 0)
                except Exception:
                    binding, epoch = None, None
                observations[sid] = (binding, epoch, None, 'ERROR')
            if not current():
                return

        review_keys, review_counts = {}, {}
        if callable(review_reader):
            review_keys = {sid: key for sid, session in before.items()
                           if sid not in self._deleting_sessions
                           and (key := self._human_review_store_key(session)) is not None}
            if review_keys:
                try:
                    data = review_reader(tuple(dict.fromkeys(review_keys.values())))
                    if type(data) is dict:
                        review_counts = data
                except Exception:
                    pass  # A failed ledger read cannot supply a zero count.
        key_uses = Counter(review_keys.values())
        case_store = NativeReceptionUI._fallback_followups(self)
        followups, followup_error = {}, False
        if case_store is not None:
            try:
                ledger = getattr(getattr(self.auto_controller, "core", None), "_ledger", None)
                for case in case_store.pending(getattr(ledger, "followup_outcomes", None)):
                    key = (case["platform"], case["shop_id"], case["operator_id"])
                    followups.setdefault(key, []).append(case)
            except Exception:
                followup_error = True

        # One second full snapshot verifies every store without an O(N²)
        # sequence of registry.get() calls on each high-frequency UI refresh.
        try:
            after = index_sessions(registry.list_sessions())
        except Exception:
            if current():
                stale = [dict(row, _stale=True) for _binding, _epoch, rows in previous.values() for row in rows]
                self._update_human_intervention(stale, 1, review_unknown=callable(review_reader), answered_rows=None)
            return
        if not current():
            return
        result, next_cache, unknown, unknown_stores = [], {}, 0, []
        review_stores, review_unknown = [], followup_error
        verified_owners = ((s.get("platform"), s.get("shop_id"), s.get("user_id"))
                           for s in after.values() if s.get("identity_verified") is True)
        owner_counts = Counter(owner for owner in verified_owners
                               if all(isinstance(part, str) and part for part in owner))
        answer_owners = {}
        prior_overflow = getattr(self, '_human_intervention_overflow', {})
        if type(prior_overflow) is not dict:
            prior_overflow = {}
        next_overflow = {}
        prior_unidentified = getattr(self, '_human_intervention_unidentified', {})
        if type(prior_unidentified) is not dict:
            prior_unidentified = {}
        next_unidentified = {}
        for sid, (binding, epoch, prepared, phase) in observations.items():
            if sid not in after:
                continue  # Store removed; never reassign its previous rows.
            if (self._shop_card_binding(after[sid]) != binding
                    or getattr(self, '_identity_epochs', {}).get(sid, 0) != epoch
                    or sid in self._deleting_sessions):
                unknown += 1
                review_unknown |= sid in review_keys
                continue
            session = after[sid]
            owner = (session.get("platform"), session.get("shop_id"), session.get("user_id"))
            scoped = all(isinstance(part, str) and part for part in owner)
            if scoped and binding is not None and session.get("identity_verified") is True and owner_counts[owner] == 1:
                answer_owners[owner] = sid, binding, epoch, str(session.get("display_name") or "未命名店铺")
            if scoped and owner in followups:
                from core.reception_followup import REASON_LABELS
                import time as wall_clock
                for case in followups[owner]:
                    if case.get("delivery") == "ANSWER_PRESENT":
                        continue  # 已有答复集中在复核页签。
                    name = REASON_LABELS.get(case["reason"], "需要人工核实")
                    delivery = {"SENT": "兜底已送达", "CANCELLED": "兜底未发出"}.get(case["delivery"], "兜底待确认")
                    result.append({"sid": sid, "shop": str(session.get("display_name") or "未命名店铺"),
                        "conversation_id": case["conversation_id"], "message_id": case["source_id"],
                        "_case_key": case["case_key"], "headline": f"{name} · {delivery}",
                        "wait": int(max(0, wall_clock.time() - case["created"])) // 60 * 60,
                        "_binding": binding, "_identity_epoch": epoch, "_stale": (self.account_states.get(sid) != "verified"
                        or session.get("identity_verified") is not True)})
            if sid in review_keys:
                key = review_keys[sid]
                reasons = review_counts.get(key)
                if (type(reasons) is not dict
                        or any(reason not in _REVIEW_REASON_LABELS or type(n) is not int or n <= 0
                               for reason, n in reasons.items())
                        or (reasons and key_uses[key] != 1)):
                    review_unknown = True
                elif reasons:
                    review_stores.append({'sid': sid, 'shop': str(after[sid].get('display_name') or '未命名店铺'),
                        '_review_count': sum(reasons.values()), '_binding': binding, '_identity_epoch': epoch,
                        '_review_focus_timeout': 'focus_timeout' in reasons,
                        '_review_reasons': tuple(f"{label} {reasons[code]}" for code, label in _REVIEW_REASON_LABELS.items()
                                                 if code in reasons),
                        '_stale': self.account_states.get(sid) != 'verified'})
            unidentified = (prior_unidentified.get(sid) == (binding, epoch)
                            or phase in {'PARTIAL_UNIDENTIFIED', 'PARTIAL_UNIDENTIFIED_SCAN'})
            if unidentified:
                # A later batch without the unidentifiable row cannot prove it
                # was resolved; retain uncertainty for this bound shop identity.
                next_unidentified[sid] = (binding, epoch)
            if prepared is not None:
                old = previous.get(sid)
                old_rows = old[2] if old is not None and old[0] == binding and old[1] == epoch else []
                current_ids = {(row['conversation_id'], row['headline']) for row in prepared}
                retained = [dict(row, _stale=True, _reason='本批未见') for row in old_rows
                            if (row['conversation_id'], row['headline']) not in current_ids]
                combined = prepared + retained
                overflow = prior_overflow.get(sid) == (binding, epoch) or len(combined) > 64
                if overflow:
                    next_overflow[sid] = (binding, epoch)
                    combined = combined[:64]
                next_cache[sid] = (binding, epoch, combined)
                result.extend(combined)
                store_unknown = phase in {'PARTIAL', 'PARTIAL_UNIDENTIFIED_SCAN'} or overflow or unidentified
                unknown += int(store_unknown)
            else:
                store_unknown = phase in {'ERROR', 'SOURCE_MANAGED', 'PAUSED', 'BLOCKED'} or unidentified
                unknown += int(store_unknown)
                old = previous.get(sid)
                if old is not None and old[0] == binding and old[1] == epoch:
                    if prior_overflow.get(sid) == (binding, epoch):
                        next_overflow[sid] = (binding, epoch)
                        if not store_unknown:
                            unknown += 1
                            store_unknown = True
                    next_cache[sid] = old
                    reason = {'OFF': '未扫描', 'WAIT': '等待扫描', 'READING': '扫描中',
                              'SOURCE_MANAGED': '平台管理范围待核验'}.get(phase, '读取待核验')
                    result.extend(dict(row, _stale=True, _reason=reason) for row in old[2])
            if store_unknown:
                reasons = []
                if phase == 'ERROR': reasons.append('读取异常')
                if phase in {'PAUSED', 'BLOCKED'}: reasons.append('接待未运行，待回复范围待核验')
                if phase == 'SOURCE_MANAGED': reasons.append('消息源覆盖范围待核验')
                if phase in {'PARTIAL', 'PARTIAL_UNIDENTIFIED_SCAN'}: reasons.append('扫描不完整')
                if unidentified: reasons.append('会话身份待核验')
                if sid in next_overflow: reasons.append('历史提醒超出显示上限')
                unknown_stores.append({'sid': sid,
                    'shop': str(after[sid].get('display_name') or '未命名店铺'),
                    'headline': '、'.join(reasons) or '状态待核验',
                    '_binding': binding, '_stale': True, '_status_only': True})
        # 按会话的待复核（RiskReviewStore：先回复 → 待人工二次复核）。与
        # review_stores（义务账本 needs_human 按店铺聚合）区分：这里逐条展示
        # 已发送自动回复的买家 / 时间 / 回复摘要，用于「已被自动回复」区。
        risk_conversations = []
        try:
            from core.reception_risk_review import RiskReviewStore
            import time as wall_clock
            shop_names = {}
            for _sid, _session in after.items():
                _key = (_session.get("platform"), _session.get("shop_id"))
                if _key not in shop_names:
                    shop_names[_key] = str(_session.get("display_name") or "未命名店铺")
            for item in RiskReviewStore().list_items("pending"):
                summary = str(item.get("reply_text") or item.get("source_text") or "").strip()
                if not summary:
                    continue
                risk_conversations.append({
                    "_risk_key": item.get("key"),
                    "send_status": item.get("send_status"),
                    "platform": item.get("platform"),
                    "shop": shop_names.get((item.get("platform"), item.get("shop_id")), "未命名店铺"),
                    "customer_uid": str(item.get("customer_uid") or "")[:256],
                    "headline": summary,
                    "wait": int(max(0, wall_clock.time() - (item.get("sent_at") or 0))),
                    "sent_at": item.get("sent_at"),
                    "_risk_review": True,
                })
        except Exception:
            pass
        unknown += len(set(after) - set(before))
        if current():
            self._human_intervention_cache = next_cache
            self._human_intervention_overflow = next_overflow
            self._human_intervention_unidentified = next_unidentified
            answered_rows = (self._answered_followup_rows(followups, answer_owners)
                             if case_store is not None and not followup_error else None)
            self._update_human_intervention(result, unknown, unknown_stores,
                review_stores=review_stores, review_unknown=review_unknown, answered_rows=answered_rows,
                risk_conversations=risk_conversations)

    def _human_intervention_row_current(self, row, followup_link=None):
        """Recheck store ownership and current evidence before navigation."""
        try:
            import math
            sid, binding, epoch = row['sid'], row['_binding'], row['_identity_epoch']
            runtime, registry = self.store_runtime, self.registry
            revision = self._human_intervention_revision
            def unchanged():
                return (not self._disposed and self.registry is registry and self.store_runtime is runtime
                        and self._human_intervention_revision == revision and sid not in self._deleting_sessions
                        and getattr(self, '_identity_epochs', {}).get(sid, 0) == epoch)
            if row.get('_stale') is True or runtime is None or not unchanged():
                return False
            is_review = '_review_count' in row
            if not is_review and (type(row.get('conversation_id')) is not str or not row['conversation_id']):
                return False
            before = registry.get(sid)
            if self._shop_card_binding(before) != binding or not unchanged():
                return False
            if row.get("_case_key"):
                store = NativeReceptionUI._fallback_followups(self)
                case = store.get(row["_case_key"]) if store is not None else None
                return bool(case and self.account_states.get(sid) == "verified"
                            and before.get("identity_verified") is True
                            and (case["platform"], case["shop_id"], case["operator_id"], case["conversation_id"], case["source_id"])
                            == (before.get("platform"), before.get("shop_id"), before.get("user_id"), row["conversation_id"], row["message_id"])
                            and (row.get("_answered") is not True
                                 or (row["_answer_link"] is not None
                                     and self._answered_followup_link(case) == row["_answer_link"]))
                            and (followup_link is None or followup_link.matches_case(case))
                            and self._shop_card_binding(registry.get(sid)) == binding and unchanged())
            if is_review:
                if self.account_states.get(sid) != 'verified':
                    return False
                key = self._human_review_store_key(before)
                scheduler = runtime.scheduler
                count = scheduler.pending_review_counts((key,)).get(key) if key else None
                return (type(count) is int and count > 0
                        and self._shop_card_binding(registry.get(sid)) == binding
                        and runtime.scheduler is scheduler
                        and self.account_states.get(sid) == 'verified' and unchanged())
            data = runtime.metadata(sid)
            if (type(data) is not dict or data.get('enabled') is not True
                    or data.get('phase') != 'RUNNING' or data.get('ready') is not True):
                return False
            pending = data.get('pending_replies') if type(data) is dict else None
            rows = pending.get('watchdog') if type(pending) is dict else None
            if (not self._human_watchdog_valid(rows) or pending.get('phase') not in ('READY', 'PARTIAL')
                    or type(pending.get('watchdog_clock')) not in (int, float)
                    or not math.isfinite(pending['watchdog_clock'])
                    or any(item['first_seen'] > pending['watchdog_clock'] for item in rows if item['c'])
                    or not any(type(item) is dict and item.get('c') == row['conversation_id']
                               and str(item.get('h') or '未读会话') == row['headline']
                               and (item.get('m') or '') == row.get('message_id', '') for item in rows)
                    or not unchanged()):
                return False
            after = registry.get(sid)
            return self._shop_card_binding(after) == binding and unchanged()
        except Exception:
            return False

    def _update_human_intervention(self, entries, unknown_count=0, unknown_stores=(),
                                   *, review_stores=(), review_unknown=False, answered_rows=(),
                                   risk_conversations=()):
        """Show current alerts separately from last-known, unverified rows."""
        if self._disposed:
            return
        self._notify_new_handoff_cases(entries)
        try:
            if getattr(self, "_human_popup", None) is None:
                self._human_popup = _HumanInterventionPopup(
                    self, on_jump=self._jump_to_pending_conversation,
                    is_current=self._human_intervention_row_current,
                    on_answer=self._open_answered_followup,
                    on_review=self._show_risk_reviews)
            self._human_popup.set_rows(entries, unknown_count, unknown_stores,
                review_stores=review_stores, review_unknown=review_unknown, answered_rows=answered_rows,
                risk_conversations=risk_conversations)
        except Exception:
            pass

    def _open_answered_followup(self, link, current, *, report):
        from PyQt6 import sip
        from ui.reception_ledger_navigation import open_ledger_conversation

        def visible():
            return not sip.isdeleted(self) and not self._disposed and self.isVisible()

        if not visible():
            report("请先进入接待页，再打开原会话。")
            return
        open_ledger_conversation(self, link, lambda: visible() and current(), report=report)

    def show_human_followups(self):
        from PyQt6 import sip

        if sip.isdeleted(self) or self._disposed or self._host_lock_failed or self._human_alert_initializing:
            return False
        self._refresh_human_intervention()
        if sip.isdeleted(self) or self._disposed:
            return False
        popup = getattr(self, "_human_popup", None)
        if popup is None or sip.isdeleted(popup):
            return False
        popup.show_queue()
        return True

    def dismiss_settings_human_followups(self):
        from PyQt6 import sip

        popup = getattr(self, "_human_popup", None)
        if popup is not None and not sip.isdeleted(popup):
            popup.dismiss_settings_queue()

    def _notify_new_handoff_cases(self, entries):
        """出现新的 needs_human/兜底复核行时按 handoff_notify.voice_enabled 播报。"""
        try:
            known = getattr(self, "_human_intervention_notified", set())
            changed = False
            for row in entries:
                if not isinstance(row, dict):
                    continue
                case_key = row.get("_case_key")
                if not case_key or case_key in known:
                    continue
                known.add(case_key)
                changed = True
                sid = row.get("sid", "")
                session = self.registry.get(sid) if sid else None
                if not isinstance(session, dict):
                    continue
                from core.reception_notifier import notify_handoff
                notify_handoff(session.get("platform", ""),
                               session.get("shop_id", ""), case_key)
            if changed:
                if len(known) > 4096:
                    known = set(list(known)[-2048:])
                self._human_intervention_notified = known
        except Exception:
            pass

    def open_confirmed_followup(self, link):
        from ui.reply_quality_history import ConfirmedFollowup

        if not isinstance(link, ConfirmedFollowup) or link.handled or self._disposed:
            return
        try:
            sessions = [
                session for session in self.registry.list_sessions()
                if session.get("identity_verified") is True
                and (session.get("platform"), session.get("shop_id"), session.get("user_id"))
                == (link.platform, link.shop_id, link.operator_id)
            ]
        except Exception:
            self.status.setText("店铺身份暂时不可读取，请稍后重试。")
            return
        if len(sessions) != 1 or not sessions[0].get("session_id"):
            self.status.setText("无法核验原店铺和客服账号，请检查店铺登录状态。")
            return
        session = sessions[0]
        sid = session["session_id"]
        if self.account_states.get(sid) != "verified":
            self.status.setText("原客服账号尚未核验，请在店铺接待页登录后重试。")
            return
        row = {"sid": sid, "_binding": self._shop_card_binding(session),
               "_identity_epoch": self._identity_epochs.get(sid, 0),
               "_case_key": link.case_key, "conversation_id": link.conversation_id,
               "message_id": link.source_id}
        self._jump_to_pending_conversation(
            sid, lambda: self._human_intervention_row_current(row, link),
            link.conversation_id, link.source_id, link.case_key, followup_link=link,
        )

    def _jump_to_pending_conversation(self, sid, guard=None,
                                      conversation_id=None, message_id=None, case_key=None,
                                      *, followup_link=None):
        """Open the current shop for review without treating a reminder as a send request."""
        try:
            result = self.open_session(sid, guard=guard)
            if result is False or (guard is not None and result is not True):
                return
            navigation = self._shop_navigation_epoch

            def still_selected():
                return (not self._disposed and self.current_session_id == sid
                        and self._shop_navigation_epoch == navigation)

            if not still_selected():
                return
            window = self.window()
            if window.isMinimized():
                window.showNormal()
            window.raise_()
            window.activateWindow()
            if case_key and still_selected():
                store = self._fallback_followups()
                case = store.get(case_key) if store is not None else None
                if not still_selected():
                    return
                if (not case or (case["conversation_id"], case["source_id"]) != (conversation_id, message_id)
                        or (followup_link is not None and not followup_link.matches_case(case))):
                    self.status.setText("这条提醒已变化。")
                    return
                if followup_link is not None and not case.get("fallback_id"):
                    case = dict(case, fallback_id=followup_link.outgoing_id)
                from ui.reception_human_followup import HumanFollowup
                old = getattr(self, "_active_staff_followup", None)
                if old is not None:
                    old.stop()
                if not still_selected() or getattr(self, "_active_staff_followup", None) is not None:
                    return
                self._active_staff_followup = HumanFollowup(self, sid, case, store)
                self.status.setText("正在核对并打开原买家会话…")
                self._active_staff_followup.start()
        except Exception:
            if case_key:
                self.status.setText("原会话暂时无法打开，提醒已保留。")

    def open_session(self, session_id, guard=None):
        self._shop_navigation_epoch = getattr(self, '_shop_navigation_epoch', 0) + 1
        navigation_epoch = self._shop_navigation_epoch
        expected_session = self.current_session_id
        def verified():
            try:
                if guard is None:
                    return True
                def context_current():
                    return (self._shop_navigation_epoch == navigation_epoch
                            and self.current_session_id == expected_session)
                return context_current() and guard() is True and context_current()
            except Exception:
                return False
        if not verified():
            self.status.setText("提醒已变化，请核对店铺接待页。")
            return False
        once = getattr(self, "_pilot_once", None)
        # A guarded alert must not stop an unrelated live pilot. The original
        # unguarded user-initiated store switch remains unchanged.
        if guard is not None and ((once is not None and not (once._selecting and session_id == once.sid))
                or (self.current_session_id and self.current_session_id != session_id
                    and self.current_session_id == getattr(self, "_pilot_guard_sid", ""))):
            self.status.setText("当前店铺试运行中，请先手动切换并核对提醒。")
            return False
        if once is not None and not (once._selecting and session_id == once.sid):
            once.cancel()
        if (self._disposed or (session_id in self._deleting_sessions
                and (getattr(self, "_shop_switch_faulted", False) or session_id not in self.browsers))):
            if not self._disposed:
                self._restore_failed_shop_selection(self.current_session_id)
                if session_id in self._deleting_sessions:
                    self.status.setText("该店铺正在删除，请选择其他店铺恢复页面。")
            return
        if self._host_lock_failed:
            self._restore_failed_shop_selection(self.current_session_id)
            self.status.setText("平台接待已在另一个窗口运行，请先关闭该窗口")
            return
        if (session_id == self.current_session_id and session_id in self.browsers
                and not getattr(self, "_shop_switch_faulted", False)):
            state = self._embedded_shop_setup
            if state and self.pages.currentWidget() is state["dialog"]:
                self.pages.setCurrentWidget(self.browsers[session_id])
            return True if guard is not None else None
        old = self.current_session_id
        if old != session_id:
            # Programmatic page switches may block QListWidget signals. Retire
            # any card-scoped action even if selection later returns to old.
            self._shop_card_menu_epoch += 1
        if old and old != session_id and old == getattr(self, "_pilot_guard_sid", ""):
            try:
                self._stop_douyin_pilot(old)
            except Exception:
                self._restore_failed_shop_selection(old)
                self.status.setText("试运行停止状态待核验，请先核对")
                return
        previous_page = self.pages.currentWidget()
        focus = QApplication.focusWidget()
        if focus is not None and not self.isAncestorOf(focus):
            focus = None
        _t0 = time.perf_counter()
        _marks = {}
        previous_editors = (self._shop_editor_view(self.source_text), self._shop_editor_view(self.draft_text),
                            self.draft_status.text(), self.generate_button.isEnabled(),
                            self.copy_button.isEnabled(), focus)
        previous_stop = (self.auto_reply_button.isChecked(), self.auto_reply_button.isEnabled(),
                         self.auto_reply_button.text(), self.auto_reply_button.signalsBlocked())
        try:
            # While the page/editor is locked after a failed rollback, its
            # contents have unknown ownership. The prior per-shop draft was
            # already saved before that failure and must not be overwritten.
            if not getattr(self, "_shop_switch_faulted", False):
                self._save_ai_state()
            session = self.registry.get(session_id)
            if not session:
                raise ValueError("session_missing")
            if not verified():
                raise ValueError("pending_alert_changed")
            self.ensure_session_browser(session_id)
            # 页面池：操作员切到已挂起的店时，恢复渲染壳并让 fleet 重新准入。
            wake_parked = getattr(getattr(self, "fleet", None), "wake_parked_store", None)
            if callable(wake_parked):
                wake_parked(session_id)
            if not verified():
                raise ValueError("pending_alert_changed")
            _marks["ensure"] = time.perf_counter() - _t0
            self.current_session_id = session_id
            expected_session = session_id
            self._sync_reception_status_summary()
            self._restore_ai_state()
            self._restore_auto_controls()
            self._restore_cache_status()
            _marks["panels"] = time.perf_counter() - _t0
            if not verified():
                raise ValueError("pending_alert_changed")
            self.pages.setCurrentWidget(self.browsers[session_id])
            if not verified():
                raise ValueError("pending_alert_changed")
            _marks["set_page"] = time.perf_counter() - _t0
            self._restore_page_zoom()
            try:
                self.registry.touch(session_id)
            except Exception:
                # MRU bookkeeping must never prevent the new shop's draft
                # from replacing the old shop's editor contents.
                pass
            actions_available = not getattr(self, "_shop_switch_faulted", False)
            self.refresh_button.setEnabled(actions_available)
            self.login_button.setEnabled(actions_available)
            self.logout_button.setEnabled(actions_available)
            self.workbench_button.setEnabled(actions_available)
            self.delete_shop_button.setEnabled(actions_available)
            self.status.setText(session["platform_name"] + " · " + session["display_name"] + " · 登录状态以平台页面为准")
            if not verified():
                raise ValueError("pending_alert_changed")
            self.browsers[session_id].open()
            if not verified():
                raise ValueError("pending_alert_changed")
            # An explicit shop switch takes precedence over a group previously
            # focused by the keyboard, including during a nested list rebuild.
            self._shop_open_refresh_depth = getattr(self, '_shop_open_refresh_depth', 0) + 1
            try:
                self.refresh_sessions()
            finally:
                self._shop_open_refresh_depth -= 1
            if not verified() or (guard is not None and self.current_session_id != session_id):
                raise ValueError("pending_alert_changed")
            # A direct navigation may leave the old row selected until the
            # list has refreshed. Restore zoom after the target is consistent.
            if self.current_session_id == session_id and self._workspace_bound_record() is not None:
                self._restore_page_zoom()
                self._sync_draft_generate_button()
                self._sync_draft_copy_button()
            try:
                from pathlib import Path as _P
                _marks["refresh"] = time.perf_counter() - _t0
                _lp = _P(__file__).resolve().parents[1] / "temp" / "_switch_trace.log"
                import traceback as _tb
                _frames = _tb.extract_stack()[:-1]
                _callers = "<-".join("%s:%s" % (f.filename.replace("\\", "/").rsplit("/", 1)[-1], f.lineno)
                                     for f in _frames[-4:])
                _parts = [time.strftime("%H:%M:%S"), "switch", str(session_id)[:8],
                          "total=%.0fms" % (_marks["refresh"] * 1000),
                          "via=" + _callers] + \
                         ["%s=%.0fms" % (k, v * 1000) for k, v in sorted(_marks.items())]
                with open(_lp, "a", encoding="utf-8") as _f:
                    _f.write(" ".join(_parts) + "\n")
            except Exception:
                pass
            if getattr(self, "_shop_switch_faulted", False):
                capabilities = self._recovered_shop_action_capabilities(session_id)
                try:
                    for name, supported in capabilities.items():
                        getattr(self, name).setEnabled(supported)
                    self.pages.setEnabled(True)
                    self.ai_panel.setEnabled(True)
                    self._shop_switch_faulted = False
                    self._restore_auto_controls()
                    self._restore_page_zoom()
                except Exception:
                    self._shop_switch_faulted = True
                    self.pages.setEnabled(False)
                    self.ai_panel.setEnabled(False)
                    self._disable_inconsistent_shop_actions()
                    raise
                self.shop_context_warning.hide()
                self.pilot_button.setToolTip(self._pilot_default_tooltip)
            return True
        except ImportError:
            if guard is not None and (self._shop_navigation_epoch != navigation_epoch
                                      or self.current_session_id not in (old, session_id)):
                self.status.setText("提醒或店铺已变化，请在当前页面核对。")
                return False
            restored = self._rollback_failed_shop_open(old, previous_page, previous_editors, previous_stop)
            restored = restored and not getattr(self, "_shop_switch_faulted", False)
            self.status.setText("平台接待内核不可用，请联系维护人员安装接待内核" if restored else
                                "平台接待内核不可用；页面与草稿操作已暂停，请联系维护人员。")
            self._trace_switch_fault(session_id, old, "ImportError")
            return False
        except Exception as error:
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).exception(
                    "open_session_failed sid={} from={} type={}: {}",
                    session_id, old, type(error).__name__, error)
            except Exception:
                pass
            if guard is not None and (self._shop_navigation_epoch != navigation_epoch
                                      or self.current_session_id not in (old, session_id)):
                self.status.setText("提醒或店铺已变化，请在当前页面核对。")
                return False
            restored = self._rollback_failed_shop_open(old, previous_page, previous_editors, previous_stop)
            restored = restored and not getattr(self, "_shop_switch_faulted", False)
            self.status.setText(("提醒状态或店铺绑定已变化，请重新核对。" if guard is not None else "店铺页面暂无法打开，请重试；原登录资料已保留") if restored else
                                "店铺页面切换失败，页面与草稿操作已暂停；请重新选择店铺。")
            self._trace_switch_fault(session_id, old, "rollback")
            return False

    def _trace_switch_fault(self, session_id, old, tag):
        """切换失败/回滚也留痕：回弹（切走又弹回旧店）可能经由此路径。"""
        try:
            import traceback as _tb
            from pathlib import Path as _P
            _lp = _P(__file__).resolve().parents[1] / "temp" / "_switch_trace.log"
            _frames = _tb.extract_stack()[:-1]
            _callers = "<-".join("%s:%s" % (f.filename.replace("\\", "/").rsplit("/", 1)[-1], f.lineno)
                                 for f in _frames[-4:])
            with open(_lp, "a", encoding="utf-8") as _f:
                _f.write("%s FAULT %s from=%s tag=%s restored=%s via=%s\n"
                         % (time.strftime("%H:%M:%S"), str(session_id)[:8], str(old)[:8], tag,
                            getattr(self, "_shop_switch_faulted", False), _callers))
        except Exception:
            pass

    def _idle_prewarm_missing_browsers(self):
        """空闲时补建缺失/已销毁的浏览器，让首次切店也接近秒切。

        启动预热（showEvent 的 _warm_next）只跑一次；此后若某店浏览器被
        dispose（页面崩溃/暂停重建）或未在预热队列，本方法周期补建，避免
        下次点击该店时触发 ensure_session_browser 的首次建页（几百 ms~数秒）。
        逐帧调度，每帧只建一店，不让出主线程造成卡顿。
        """
        if self._disposed or self._host_lock_failed or self._prewarming:
            return
        try:
            sessions = self.registry.list_sessions()
        except Exception:
            return
        missing = []
        for session in sessions:
            sid = session.get("session_id")
            if not isinstance(sid, str) or not sid:
                continue
            browser = self.browsers.get(sid)
            if (browser is None or getattr(browser, "_disposed", False)
                    or getattr(browser, "disposed", False)):
                missing.append(sid)
        if not missing:
            return
        self._prewarming = True

        def _build_next():
            if self._disposed:
                self._prewarming = False
                return
            if not missing:
                self._prewarming = False
                return
            sid = missing.pop(0)
            try:
                stale = self.browsers.get(sid)
                if stale is not None:
                    # 已销毁的残留浏览器先摘除，否则 ensure 会原样返回它。
                    self.browsers.pop(sid, None)
                    try:
                        self.pages.removeWidget(stale)
                    except Exception:
                        pass
                    try:
                        stale.deleteLater()
                    except Exception:
                        pass
                self.ensure_session_browser(sid)
                br = self.browsers.get(sid)
                if br is not None:
                    br.open()
            except Exception:
                pass
            QTimer.singleShot(50, _build_next)

        QTimer.singleShot(50, _build_next)

    def ensure_session_browser(self, session_id):
        """Create an owned background page without moving selection or drafts."""
        if self._disposed or self._host_lock_failed:
            raise RuntimeError("reception_host_unavailable")
        if session_id in self._deleting_sessions:
            if session_id in self.browsers:
                return self.browsers[session_id]
            raise RuntimeError("reception_shop_removal_pending")
        session = self.registry.get(session_id)
        if not session:
            raise ValueError("session_missing")
        if session_id not in self.browsers:
            maintenance = getattr(self, "cache_maintenance", None)
            if maintenance is not None:
                maintenance.process_pending(session)
            factory = self.browser_factory
            if factory is None:
                # 生产浏览器创建点：WebView2 白名单平台 + 开关开启 → WebView2Browser
                # （对齐 OneDesk 内核，解决抖店扫码二维码在 QtWebEngine --disable-gpu
                # 下无法渲染的问题）；否则回退 QtWebEngine PlatformBrowser。小红书
                # 走外部客户端 CDP 托管，本就不会进这里。
                from ui.webview2_browser import webview2_browser_class_for
                factory = webview2_browser_class_for(session)
                if factory is None:
                    from ui.platform_browser import PlatformBrowser
                    factory = PlatformBrowser
            browser = factory(session, self.pages)
            self.browsers[session_id] = browser
            self.pages.addWidget(browser)
            # Newly added background widgets must never cover the selection.
            self.pages.currentWidget().raise_()
            if self.shop_login:
                self.shop_login.bind_browser(session_id, browser)
                if session.get("platform") == "pinduoduo" and session.get("identity_verified") is True:
                    self.shop_login.authorize(session_id)
            if self.auto_controller:
                self.auto_controller.bind_browser(session_id, browser)
            location_signal = getattr(browser, "location_observed", None)
            if callable(getattr(location_signal, "connect", None)):
                location_signal.connect(lambda url, sid=session_id, owned_browser=browser:
                                        self._pilot_location_observed(sid, owned_browser, url))
            browser.page_state.connect(lambda kind, text, sid=session_id, owned_browser=browser:
                                       self._owned_page_state_changed(sid, owned_browser, kind, text))
            # Legacy page extraction must be bound to the owned browser both
            # when the request starts and when its async result arrives.
            browser._avatar_guard_factory = lambda sid=session_id, owned_browser=browser: self._avatar_request_guard(sid, owned_browser)
            browser.avatar_ready.connect(lambda reported_sid, url, sid=session_id, owned_browser=browser:
                                         self._owned_avatar_ready(sid, owned_browser, reported_sid, url))
            # 2026-11-22 快手/视频号店铺名同步：提取结果由 host 决策。
            # 2026-11-23 防御：夹具/旧浏览器实例可能无该信号——缺失时跳过连接
            # 而不是让整个 open_session 回滚（曾导致切店失败连锁假象）。
            shop_name_signal = getattr(browser, "shop_name_ready", None)
            if callable(getattr(shop_name_signal, "connect", None)):
                shop_name_signal.connect(lambda reported_sid, name, sid=session_id, owned_browser=browser:
                                         self._on_shop_name_ready(sid, owned_browser, reported_sid, name))
            browser.page_title.connect(lambda title, sid=session_id, owned_browser=browser:
                                       self._title_changed(sid, owned_browser, title))
            zoom_signal = getattr(browser, "page_zoom_changed", None)
            if callable(getattr(zoom_signal, "connect", None)):
                zoom_signal.connect(lambda _factor, sid=session_id, owned_browser=browser:
                                    self._page_zoom_changed(sid, owned_browser))
        return self.browsers[session_id]

    def _avatar_request_guard(self, sid, browser):
        """Capture a store binding; fail closed if it or the owned page changes."""
        from copy import deepcopy
        from PyQt6 import sip
        stable_keys = ('session_id', 'platform', 'browser_engine', 'profile_dir', 'cache_dir', 'created_at')

        def owned():
            return (not self._disposed and not self._host_lock_failed
                    and sid not in self._deleting_sessions and self.browsers.get(sid) is browser
                    and not sip.isdeleted(browser) and not getattr(browser, '_disposed', False)
                    and not getattr(browser, 'disposed', False))
        try:
            if not owned():
                return None
            record = self.registry.get(sid)
            page_session = getattr(browser, 'session', None)
            if (type(record) is not dict or type(page_session) is not dict
                    or record.get('session_id') != sid
                    or any(record.get(k) != page_session.get(k) for k in stable_keys)
                    or not isinstance(record.get('display_name'), str)
                    or record['display_name'] != page_session.get('display_name')):
                return None
            binding = deepcopy(self._shop_card_binding(record))
            name = record['display_name']
            epoch = self._identity_epochs.get(sid, 0)
            if not owned():
                return None
        except Exception:
            return None

        def current():
            try:
                if not owned() or self._identity_epochs.get(sid, 0) != epoch:
                    return False
                record = self.registry.get(sid)
                return (type(record) is dict and self._shop_card_binding(record) == binding
                        and record.get('display_name') == name
                        and browser.session.get('display_name') == name
                        and owned() and self._identity_epochs.get(sid, 0) == epoch)
            except Exception:
                return False
        return current

    def _on_shop_name_ready(self, sid, browser, reported_sid, name):
        """快手/视频号：页面店铺名就绪后，仅当 registry 仍为占位名时自动识别。

        2026-11-22 pdd（登录回执）/douyin（ShopLabelController）各有店名识别，
        H5 平台此前缺失——占位名"快手店铺 xxxxxx"永不更新。用户手填备注
        优先，非占位名绝不覆盖（与既有识别语义一致）。
        """
        if reported_sid != sid or self._disposed:
            return
        name = str(name or "").strip()
        if len(name) < 2:
            return
        try:
            record = self.registry.get(sid)
        except Exception:
            return
        if type(record) is not dict or record.get("platform") not in ("kuaishou", "weixin_store"):
            return
        spec = (self.registry.platforms().get(record.get("platform")) or {})
        placeholder = f"{spec.get('name', '')}店铺 {sid[:6]}"
        if str(record.get("display_name") or "") != placeholder:
            return
        try:
            self.registry.rename(sid, name[:80])
        except Exception:
            return
        self.refresh_sessions()

    def _owned_avatar_ready(self, sid, browser, reported_sid, url):
        if reported_sid != sid:
            return
        guard = self._avatar_request_guard(sid, browser)
        if guard is not None and guard() is True:
            self._on_avatar_ready(sid, url, guard=guard)

    def _on_avatar_ready(self, session_id, url, guard=None):
        if self._disposed or not url:
            return
        try:
            session = self.registry.get(session_id)
        except Exception:
            # A stale signal or unreadable registry must not escape the Qt slot.
            return
        if (type(session) is not dict or session.get("platform") == "pinduoduo"
                or (guard is not None and guard() is not True)):
            return
        # 缓存头像 URL，并落盘，重启后直接复用
        self._avatar_cache[session_id] = url
        self._remember_avatar(session_id, url)
        # 头像就绪是后台异步回调（多店可同时到达），合并刷新，避免与切店竞争。
        _mark_shop_avatar_dirty(self, sid=session_id)

    def _invalidate_pilot_navigation(self, session_id, observed_url=None):
        """Revoke only this store when its bound page URL is no longer proven.

        ``observed_url`` is the actual location event, which may differ from a
        later view.url(); neither URL is persisted or reported by this method.
        """
        core = self._pilot_core()
        guarded = (getattr(self, "_pilot_guard_sid", "") == session_id
                   and getattr(self, "_pilot_guard_token", None) is not None)
        try:
            active = getattr(core, "pilot_active", None)
            pilot = callable(active) and active(session_id) is True
            if not (pilot or guarded):
                return False
            browser = self.browsers.get(session_id)
            authorities = getattr(self.auto_controller, "_pilot_authorities", {})
            authority = authorities.get(session_id) if type(authorities) is dict else None
            expected = getattr(authority, "page_url", None)
            try:
                current = browser.view.url().toString() if browser is not None else None
            except Exception:
                current = None
            changed = (browser is None or getattr(browser, "_disposed", True)
                or getattr(browser, "current_route_kind", None) != "chat_url"
                or type(expected) is not str or not expected
                or type(current) is not str or current != expected
                or (observed_url is not None and
                    (type(observed_url) is not str or observed_url != expected)))
        except Exception:
            changed = guarded
        if not changed:
            return False
        # Advance the epoch first so old async candidates cannot re-enter with
        # a valid page identity during the following cleanup callbacks.
        self._identity_epochs[session_id] = self._identity_epochs.get(session_id, 0) + 1
        self._identity_pending.pop(session_id, None)
        self.account_states.pop(session_id, None)
        try:
            self._set_auto_enabled(session_id, False)
        except Exception:
            pass
        finally:
            revoke = getattr(core, "disable_douyin_pilot", None)
            if callable(revoke):
                try:
                    revoke(session_id)
                except Exception:
                    pass
        return True

    def _pilot_location_observed(self, session_id, browser, observed_url):
        # A replaced browser can emit a queued late navigation signal. It may
        # not revoke the authority of the newer page for the same session.
        if (self._disposed or session_id in self._deleting_sessions
                or self.browsers.get(session_id) is not browser
                or getattr(browser, "_disposed", True)):
            return
        # A popup can replace QWebEnginePage while keeping the same URL.
        # Avatar work is bound to the page object, not just its address.
        probe = getattr(self, 'douyin_avatar_probe', None)
        pending = getattr(probe, '_pending', {}).get(session_id)
        dy_cached = getattr(self, '_douyin_page_avatars', {}).get(session_id)
        if ((pending is not None and observed_url != getattr(pending, 'url', None))
                or (dy_cached and observed_url != dy_cached[0][7])):
            cancel_douyin = getattr(self, '_cancel_douyin_shop_avatar', None)
            if callable(cancel_douyin):
                cancel_douyin(session_id)
        binding = getattr(self, "_pdd_avatar_bindings", {}).get(session_id)
        cached = getattr(self, "_pdd_page_avatars", {}).get(session_id)
        if ((binding and observed_url != binding[7]) or (cached and observed_url != cached[0][7])):
            check = getattr(self, "_pdd_avatar_binding_current", None)
            try:
                affected = ([binding] if binding else []) + ([cached[0]] if cached else [])
                # Cancellation clears both the pending binding and cached
                # image. Preserve both if either is current; the normal image
                # reader separately rejects any stale cached binding.
                keep_current = bool(affected and callable(check)
                                    and any(check(session_id, item) for item in affected))
            except Exception:
                keep_current = False
            # A binding check can re-enter and replace the browser or image.
            # Never cancel a newer result that this event did not inspect.
            unchanged = (not self._disposed and session_id not in self._deleting_sessions
                         and self.browsers.get(session_id) is browser
                         and not getattr(browser, '_disposed', True)
                         and getattr(self, '_pdd_avatar_bindings', {}).get(session_id) is binding
                         and getattr(self, '_pdd_page_avatars', {}).get(session_id) is cached)
            if unchanged and not keep_current:
                cancel_avatar = getattr(self, "_cancel_pdd_shop_avatar", None)
                if callable(cancel_avatar):
                    cancel_avatar(session_id)
        once = getattr(self, "_pilot_once", None)
        if once is not None:
            once.observed_location(session_id, browser, observed_url)
        if self._invalidate_pilot_navigation(session_id, observed_url):
            self._show_pilot_page_interruption(session_id)

        # URL equality alone does not prove that a popup did not replace the
        # bound QWebEnginePage. Preserve the established different-URL behavior
        # above; below we only invalidate same-URL work bound to an older page.
        if (self._disposed or session_id in self._deleting_sessions
                or self.browsers.get(session_id) is not browser
                or getattr(browser, '_disposed', True)):
            return
        probe = getattr(self, 'douyin_avatar_probe', None)
        pending = getattr(probe, '_pending', {}).get(session_id)
        dy_cached = getattr(self, '_douyin_page_avatars', {}).get(session_id)
        dy_binding = getattr(self, '_douyin_avatar_bindings', {}).get(session_id)
        pdd_probe = getattr(self, 'pdd_avatars', None)
        pdd_pending = getattr(pdd_probe, '_pending', {}).get(session_id)
        binding = getattr(self, '_pdd_avatar_bindings', {}).get(session_id)
        cached = getattr(self, '_pdd_page_avatars', {}).get(session_id)
        manager = getattr(self, '_manager_avatar_cache', {}).get(session_id)
        manager_pending = getattr(self, '_manager_avatar_pending', {}).get(session_id)
        try:
            page = browser.view.page()
        except Exception:
            page = None
        if (self._disposed or session_id in self._deleting_sessions
                or self.browsers.get(session_id) is not browser
                or getattr(browser, '_disposed', True)):
            return
        def stale_bound_page(value):
            if not value:
                return False
            try:
                if observed_url != value[7]:
                    return False
                old_page = value[1]()
                return page is None or old_page is None or old_page is not page
            except Exception:
                return True
        def stale_probe(value):
            return bool(value is not None and observed_url == getattr(value, 'url', None)
                        and (page is None or getattr(value, 'page', None) is not page))
        def current_page_matches_observation():
            try:
                return (page is not None and type(observed_url) is str and bool(observed_url)
                        and browser.view.page() is page
                        and page.url().toString() == observed_url
                        and browser.view.url().toString() == observed_url)
            except Exception:
                return False
        def stale_context(value, pending_value=False):
            if value is None:
                return False
            try:
                context = value[1] if pending_value else value[0]
                if context is None:
                    return False
                binding = context[3]
                if stale_bound_page(binding):
                    return True
                # For PDD a manager image can outlive the separate page-avatar
                # cache. Only revoke its old URL when the live page and view
                # both confirm this exact navigation; queued old URL signals
                # must not revoke a newer image.
                return (context[2] == 'pinduoduo' and binding is not None
                        and type(binding[7]) is str and binding[7] != observed_url
                        and current_page_matches_observation())
            except Exception:
                return True
        dy_pending_stale = stale_probe(pending)
        pdd_pending_stale = stale_probe(pdd_pending)
        dy_cache_stale = bool(dy_cached and stale_bound_page(dy_cached[0]))
        pdd_cache_stale = bool(cached and stale_bound_page(cached[0]))
        dy_binding_stale = stale_bound_page(dy_binding)
        pdd_binding_stale = stale_bound_page(binding)
        manager_stale = stale_context(manager)
        manager_pending_stale = stale_context(manager_pending, True)
        def cross_url_context(value, pending_value=False):
            try:
                context = value[1] if pending_value else value[0]
                return bool(context is not None and context[2] == 'pinduoduo'
                            and context[3] is not None and context[3][7] != observed_url)
            except Exception:
                return False
        manager_cross_url = ((manager_stale and cross_url_context(manager))
                             or (manager_pending_stale and cross_url_context(manager_pending, True)))
        cross_url_confirmed = not manager_cross_url or current_page_matches_observation()
        try:
            confirmed_page = browser.view.page()
        except Exception:
            confirmed_page = None
        snapshots_current = (confirmed_page is page
                and not self._disposed and session_id not in self._deleting_sessions
                and self.browsers.get(session_id) is browser
                and not getattr(browser, '_disposed', True)
                and getattr(probe, '_pending', {}).get(session_id) is pending
                and getattr(self, '_douyin_page_avatars', {}).get(session_id) is dy_cached
                and getattr(self, '_douyin_avatar_bindings', {}).get(session_id) is dy_binding
                and getattr(pdd_probe, '_pending', {}).get(session_id) is pdd_pending
                and getattr(self, '_pdd_avatar_bindings', {}).get(session_id) is binding
                and getattr(self, '_pdd_page_avatars', {}).get(session_id) is cached
                and getattr(self, '_manager_avatar_cache', {}).get(session_id) is manager
                and getattr(self, '_manager_avatar_pending', {}).get(session_id) is manager_pending)
        if snapshots_current and cross_url_confirmed:
            # Revoke only matching old-page results before controller cancel,
            # which can re-enter and produce a newer result for this store.
            if dy_cache_stale:
                getattr(self, '_douyin_page_avatars', {}).pop(session_id, None)
            if dy_binding_stale:
                getattr(self, '_douyin_avatar_bindings', {}).pop(session_id, None)
            if pdd_cache_stale:
                getattr(self, '_pdd_page_avatars', {}).pop(session_id, None)
            if dy_cache_stale or pdd_cache_stale:
                _mark_shop_avatar_dirty(self, sid=session_id)
            if pdd_binding_stale:
                getattr(self, '_pdd_avatar_bindings', {}).pop(session_id, None)
            notify = False
            if manager_stale or manager_pending_stale:
                cache = getattr(self, '_manager_avatar_cache', {})
                pending_map = getattr(self, '_manager_avatar_pending', {})
                versions = getattr(self, '_manager_avatar_versions', {})
                if manager_stale:
                    cache.pop(session_id, None)
                if manager_pending_stale:
                    pending_map[session_id] = (manager_pending[0], None, manager_pending[2])
                if manager_stale or (manager is None and manager_pending_stale):
                    new_version = object()
                    versions[session_id] = new_version
                    while len(versions) > 512:
                        oldest = next(key for key in versions if key != session_id)
                        versions.pop(oldest, None)
                    if manager_pending is not None and not manager_pending_stale:
                        pending_map[session_id] = (manager_pending[0], manager_pending[1], new_version)
                    getattr(self, '_manager_avatar_retry', {}).pop(session_id, None)
                    notify = True
            if dy_pending_stale and probe is not None:
                try: probe.cancel(session_id, transient=False)
                except Exception: pass
            if (pdd_pending_stale and pdd_probe is not None
                    and self.browsers.get(session_id) is browser
                    and getattr(pdd_probe, '_pending', {}).get(session_id) is pdd_pending):
                try: pdd_probe.cancel(session_id)
                except Exception: pass
            if notify:
                try: self.manager_avatar_invalidated.emit(session_id)
                except (AttributeError, RuntimeError): pass
        if (self._disposed or session_id in self._deleting_sessions
                or self.browsers.get(session_id) is not browser
                or getattr(browser, '_disposed', True)):
            return

    def _show_pilot_page_interruption(self, session_id):
        try:
            state = self.auto_controller.shutdown_state(session_id)
            active = getattr(self._pilot_core(), "pilot_active", None)
            stopped = (callable(active) and active(session_id) is False and type(state) is dict
                and all(state.get(key) is False for key in
                        ("enabled", "pending", "in_flight", "unverified_dispatch")))
        except Exception:
            stopped = False
        self._pilot_failure = (
            "页面已变化，抖音试运行当前未运行；页面及账号核验后请重新开启。"
            if stopped else
            "页面已变化，试运行停止状态或发送结果待核验；确认后再重新开启。")
        self._pilot_failure += " 旧消息可能重投或重复回复。"
        self._refresh_pilot_controls()
        if session_id == self.current_session_id:
            self.status.setText(self._pilot_failure)

    def _owned_page_state_changed(self, session_id, browser, kind, text):
        # Ignore queued lifecycle events from a replaced/destroyed browser.
        if (self._disposed or session_id in self._deleting_sessions
                or self.browsers.get(session_id) is not browser
                or getattr(browser, "_disposed", False)):
            return
        self._page_state_changed(session_id, kind, text)

    def _page_state_changed(self, session_id, kind, text):
        if self._disposed or session_id in self._deleting_sessions:
            return
        once = getattr(self, "_pilot_once", None)
        if once is not None and session_id == once.sid and kind != "ready" and self.account_states.get(session_id) == "verified":
            once.cancel()
        core = self._pilot_core()
        interrupted_pilot = (kind == "ready" and self._invalidate_pilot_navigation(session_id))
        # A pilot is bound to the old page/identity epoch. Record its presence
        # before the normal invalidation revokes it, so a reload cannot look
        # like routine page loading while realtime reception has stopped.
        if kind != "ready" and session_id == getattr(self, "_pilot_guard_sid", ""):
            try:
                active = getattr(core, "pilot_active", None)
                interrupted_pilot = callable(active) and active(session_id) is True
            except Exception:
                interrupted_pilot = False
        if kind in ("loading", "error"):
            # OneDesk 稳定对齐：WebView 崩溃（error）也记录恢复许可，这样
            # 崩溃→自动重载→loading→ready 全链路都能走 permit 快速恢复，
            # 而不是等 30 秒自愈扫描。error 必须先于下方 pop(account_states)
            # 记录，否则随后的 loading 会因账号态已清空而记不到 permit。
            capture = getattr(getattr(self, "fleet", None), "capture_page_resume", None)
            if callable(capture):
                capture(session_id)
        if kind != "ready":
            # Diagnostic only; no cookies/tokens/message bodies are written.
            try:
                import time as _time
                from pathlib import Path
                path = Path(__file__).resolve().parents[1] / "temp" / "_page_state_trace.log"
                with path.open("a", encoding="utf-8", errors="replace") as fh:
                    fh.write("%s sid=%s kind=%s text=%s auto_enabled=%s\n"
                             % (_time.strftime("%H:%M:%S"), session_id, kind, text,
                                 self.registry.get(session_id, {}).get("auto_reply_enabled")))
            except Exception:
                pass
        self.page_states[session_id] = (kind, text)
        if self.shop_login:
            self.shop_login.page_state_changed(session_id, kind)
        if kind != "ready":
            cancel_douyin = getattr(self, '_cancel_douyin_shop_avatar', None)
            if callable(cancel_douyin):
                cancel_douyin(session_id)
            cancel_avatar = getattr(self, "_cancel_pdd_shop_avatar", None)
            if callable(cancel_avatar):
                cancel_avatar(session_id)
            if self.shop_labels is not None:
                self.shop_labels.cancel(session_id)
            self._label_authorizations.pop(session_id, None)
            # 页面真崩（error）才立即停自动回复（离散 Failed）；loading 是瞬时
            # 导航/重载，交给 fleet 的 120s 防抖决定，不再无条件 _set_auto_enabled(False)
            # 触发 pause_runtime 绕过防抖。
            if kind == "error" and self.store_runtime is not None:
                self._set_auto_enabled(session_id, False)
            if self.cache_observer:
                self.cache_observer.invalidate(session_id)
            self._identity_epochs[session_id] = self._identity_epochs.get(session_id, 0) + 1
            # Diagnosis trace for the recurring pinduoduo SCOPE_CHANGED epoch
            # bump. Deliberately minimal (locals only, no registry access) and
            # failure-silent: any exception here must never escape a Qt slot.
            try:
                import time as _time
                from pathlib import Path
                path = Path(__file__).resolve().parents[1] / "temp" / "_page_state_trace.log"
                with path.open("a", encoding="utf-8", errors="replace") as fh:
                    fh.write("%s sid=%s kind=%s text=%s\n"
                             % (_time.strftime("%H:%M:%S"), session_id, kind, text))
            except Exception:
                pass
            self._identity_pending.pop(session_id, None)
            self.account_states.pop(session_id, None)
        if session_id == self.current_session_id:
            self.status.setText(text)
            self._workspace_selection_title_timer.start(0)
        if interrupted_pilot:
            self._show_pilot_page_interruption(session_id)
        # 页面 loading/ready/error 跳变是高频信号（切店激活页面、平台重定向、
        # WebView 崩溃重载都会连发），直接全量重建列表会与用户切店竞争
        # selection（拼多多/抖音切店「回弹」来源之一）。改走 300ms 合并刷新，
        # 连续跳变合并成一次重建，也不在信号关键路径上阻塞切店。
        self._schedule_refresh()
        if kind == "ready" and self._identity_probe_enabled:
            browser = self.browsers.get(session_id)
            if browser is not None:
                QTimer.singleShot(700, lambda: self._probe_account_identity(session_id, browser))

    def _title_changed(self, session_id, browser, title):
        if (not self._disposed and session_id == self.current_session_id
                and self.browsers.get(session_id) is browser):
            self.status.setToolTip(_literal_tooltip(title) if title else "")

    def reload_page(self, context_guard=None):
        def guard_valid():
            try:
                return context_guard is None or (callable(context_guard) and context_guard() is True)
            except Exception:
                return False
        if not guard_valid() or self._shop_context_blocked():
            return
        sid = self.current_session_id
        browser = self.browsers.get(sid)
        if (browser and guard_valid() and sid == self.current_session_id
                and self.browsers.get(sid) is browser and guard_valid()):
            browser.reload()

    def _logout_current(self, context_guard=None):
        """Request the existing pause and login navigation, not cookie removal."""
        if self._shop_context_blocked():
            return
        if not self.current_session_id:
            self.status.setText("请先选择要重新登录的店铺")
            return
        if self.current_session_id in self._deleting_sessions:
            self.status.setText("本店正在删除，暂不能打开登录页")
            return
        self._navigate_platform("login", context_guard=context_guard, pause_reception=True)

    def _navigate_platform(self, action, context_guard=None, *, pause_reception=False):
        def guard_valid():
            try:
                return context_guard is None or (callable(context_guard) and context_guard() is True)
            except Exception:
                return False

        if not guard_valid():
            return "NOT_REQUESTED"
        if self._shop_context_blocked():
            return "NOT_REQUESTED"
        if self.current_session_id in self._deleting_sessions:
            self.status.setText("本店正在删除，暂不能重新登录或导航")
            return "NOT_REQUESTED"
        sid = self.current_session_id
        browser = self.browsers.get(sid)
        if browser is None:
            if guard_valid() and self.current_session_id == sid and self.browsers.get(sid) is None:
                self.status.setText("当前店铺页面不可用，未请求打开平台页面；请先重新选择店铺。")
            return "NOT_REQUESTED"

        def record_binding(record):
            # Retain only ownership/identity fields. Display names, timestamps
            # and reply preferences can change without changing this binding.
            if (type(record) is not dict or record.get("session_id") != sid
                    or type(record.get("platform")) is not str or not record["platform"]):
                return None
            from copy import deepcopy
            return deepcopy({key: record.get(key) for key in (
                "session_id", "platform", "browser_engine", "profile_dir", "cache_dir",
                "created_at", "identity_verified", "verified_at", "shop_id", "user_id", "legacy_account")})

        try:
            binding = record_binding(self.registry.get(sid))
        except Exception:
            binding = None
        if binding is None:
            if (guard_valid() and not self._disposed and self.current_session_id == sid
                    and self.browsers.get(sid) is browser and guard_valid()):
                self.status.setText("当前店铺记录不可核对，未继续打开平台页面；请重新选择店铺。")
            return "NOT_REQUESTED"

        def current_context():
            try:
                if (not guard_valid() or self._disposed or getattr(self, "_shop_switch_faulted", False)
                        or self.current_session_id != sid or self.browsers.get(sid) is not browser
                        or self.pages.currentWidget() is not browser or sid in self._deleting_sessions):
                    return False
                current_binding = record_binding(self.registry.get(sid))
                # Registry/page access can synchronously reenter the manager,
                # including an A -> B -> A selection round trip.
                return (guard_valid() and not self._disposed
                        and not getattr(self, "_shop_switch_faulted", False)
                        and self.current_session_id == sid and self.browsers.get(sid) is browser
                        and self.pages.currentWidget() is browser and sid not in self._deleting_sessions
                        and current_binding == binding and guard_valid())
            except Exception:
                return False

        def report(text):
            if current_context():
                self.status.setText(text)

        def reject_changed_context():
            # Do not overwrite another shop's status after a reentrant switch.
            # If the same selected shop now has a mismatched page, explain why
            # the request was not continued and require a fresh selection.
            if (guard_valid() and not self._disposed and not getattr(self, "_shop_switch_faulted", False)
                    and self.current_session_id == sid and self.browsers.get(sid) is browser and guard_valid()):
                self.status.setText("店铺页面或操作条件已变化，未继续打开平台页面；请重新选择店铺并核对接待状态。")
            return "NOT_REQUESTED"

        login_probe_hold = None
        try:
            if not current_context():
                return reject_changed_context()
            pdd_auth_failed = False
            if action == "login":
                keep_duty = getattr(self.fleet, "keeps_reception_on_login", None)
                temporary_stop = not pause_reception and callable(keep_duty) and keep_duty(sid) is True
                if not current_context():
                    return reject_changed_context()
                if temporary_stop:
                    # Ignore completions from the previous login while the stop
                    # and navigation can synchronously re-enter the UI.
                    login_probe_hold = object()
                    self._identity_pending[sid] = login_probe_hold
                    self.account_states.pop(sid, None)
                if self.fleet is not None:
                    if temporary_stop:
                        self.fleet.pause([sid], explicit=False)
                    else:
                        self.fleet.pause([sid])
                    if not current_context():
                        return reject_changed_context()
                self._set_auto_enabled(sid, False)
                if not current_context():
                    return reject_changed_context()
                if not temporary_stop:
                    self.registry.set_reply_policy(sid, auto_reply_enabled=False)
                    if not current_context():
                        return reject_changed_context()
                    self.account_states.pop(sid, None)
                authorized = None
                if self.shop_login:
                    authorized = self.shop_login.authorize(sid)
                session = self.registry.get(sid)
                pdd_auth_failed = (type(session) is dict and session.get("platform") == "pinduoduo"
                                   and authorized is not True)
            # Pause or authorization can synchronously change the selected
            # shop or its owned browser. Never navigate an outdated context.
            if not current_context():
                return reject_changed_context()
            result = getattr(browser, action)()
            if result is False:
                report("平台页面请求未完成；请核对本店接待及登录状态后重试。")
                return "NOT_REQUESTED"
            elif action == "login":
                if pdd_auth_failed:
                    report("已请求打开平台登录页，但拼多多账号核验准备未完成；请检查登录状态。")
                elif temporary_stop:
                    report("已请求打开平台登录页，已保留本店自动接待设置。原店铺和客服通过核验后按原设置接待。")
                else:
                    report("已请求暂停本店接待并打开平台登录页；是否退出或需要扫码，请以平台页面为准。")
                return "AUTHORIZATION_UNVERIFIED" if pdd_auth_failed else "REQUESTED"
            return "REQUESTED"
        except Exception:
            report("平台页面请求未完成；本店接待和登录状态请核对后重试。")
            return "NOT_REQUESTED"
        finally:
            if login_probe_hold is not None and self._identity_pending.get(sid) is login_probe_hold:
                self._identity_pending.pop(sid, None)

    def remember_reception_page(self):
        """把当前页记为该店铺的接待页，解决"打开就落在商家后台"的问题。"""
        if self._shop_context_blocked():
            return
        sid = self.current_session_id
        session = self.registry.get(sid) if sid else None
        browser = self.browsers.get(sid) if sid else None
        if session is None or browser is None:
            self.status.setText("请先打开一个店铺，再记住接待页")
            return
        try:
            url = browser.view.url().toString()
        except RuntimeError:
            url = ""
        if not url.startswith("https://"):
            self.status.setText("当前页面还不是平台页面，无法记住")
            return
        remembered = session.get("custom_chat_url") or ""
        forget = remembered == url
        try:
            self.registry.set_custom_chat_url(sid, "" if forget else url)
        except Exception:
            self.status.setText("记住接待页失败：地址无效或店铺记录已变化")
            return
        if forget:
            browser.adopt_chat_url("")
            self.status.setText("已恢复默认入口 · 下次打开走平台默认页")
        else:
            browser.adopt_chat_url(url)
            self.status.setText("已记住当前页 · 下次打开这个店铺会直接进这一页（再点一次可撤销）")
        self.refresh_sessions()

    def _discard_page_probe(self, request=None):
        """Retire one pending probe and detach its temporary invalidators."""
        current = getattr(self, "_page_probe_request", None)
        if current is None or (request is not None and current is not request):
            return
        self._page_probe_request = None
        for signal in current["signals"]:
            try:
                signal.disconnect(current["invalidate"])
            except (TypeError, RuntimeError):
                pass

    def _page_probe_snapshot(self, sid, browser):
        """Read page ownership without exposing the URL or account binding."""
        try:
            if (self._disposed or self._host_lock_failed
                    or getattr(self, "_shop_switch_faulted", False)
                    or self.current_session_id != sid or sid in self._deleting_sessions
                    or self.browsers.get(sid) is not browser
                    or self.pages.currentWidget() is not browser
                    or getattr(browser, "_disposed", True)
                    or getattr(browser, "_page_loading", True)):
                return None
            session = self.registry.get(sid)
            if type(session) is not dict:
                return None
            page = browser.view.page()
            url = page.url().toString()
            generation = getattr(browser, "_zoom_generation", None)
            route = getattr(browser, "current_route_kind", None)
            if not page or type(url) is not str or not url or type(generation) is not int or type(route) is not str:
                return None
            binding = tuple(session.get(key) for key in
                            ("platform", "identity_verified", "shop_id", "user_id", "profile_dir"))
            live_account_state = self.account_states.get(sid)
            if live_account_state is not None and type(live_account_state) is not str:
                return None
            return (page, url, generation, self._identity_epochs.get(sid, 0), route, binding,
                    live_account_state)
        except Exception:
            return None

    def probe_page_structure(self):
        """只读探测当前店铺页面结构，判断这个平台能否接入自动回复。"""
        # A new attempt supersedes the old one even if this attempt cannot be
        # started; never let an older result update the page after an error.
        self._discard_page_probe()
        if self._shop_context_blocked():
            return
        sid = self.current_session_id
        session = self.registry.get(sid) if sid else None
        browser = self.browsers.get(sid) if sid else None
        if session is None or browser is None:
            self.status.setText("请先打开一个店铺，再检测页面结构")
            return
        snapshot = self._page_probe_snapshot(sid, browser)
        if snapshot is None:
            self.status.setText("当前页面状态无法核验，未执行结构检测；请重新打开店铺页面")
            return
        from core.reception_page_adapters import build_probe_script
        from core.reception_qianniu import build_qn_probe_script, supports as qn_supported
        platform = snapshot[5][0]
        verified = snapshot[6] == "verified"
        try:
            script = build_probe_script(platform, session_verified=verified)
            if qn_supported(platform):
                # 淘宝/天猫页面没有稳定 CSS 结构，额外探测千牛宿主接口
                script = ("(()=>{const general=(" + script + ");const qianniu=("
                          + build_qn_probe_script(platform, session_verified=verified)
                          + ");return {general:general,qianniu:qianniu};})()")
        except ValueError:
            self.status.setText("该平台暂不支持页面结构检测")
            return
        signals = (getattr(self.shop_list, "currentItemChanged", None),
                   getattr(self.pages, "currentChanged", None),
                   getattr(browser, "page_state", None), getattr(browser, "location_observed", None))
        if any(not callable(getattr(signal, "connect", None))
               or not callable(getattr(signal, "disconnect", None)) for signal in signals):
            self.status.setText("当前页面状态无法核验，未执行结构检测；请重新打开店铺页面")
            return
        request = {"signals": [], "invalidate": None}

        def report_if_current(message):
            try:
                if (not self._disposed and self.current_session_id == sid
                        and not getattr(self, "_shop_switch_faulted", False)):
                    self.status.setText(message)
            except RuntimeError:
                # A queued signal may arrive after Qt has destroyed the view.
                pass

        def invalidate(*_args):
            if getattr(self, "_page_probe_request", None) is not request:
                return
            self._discard_page_probe(request)
            report_if_current("店铺或页面已变化，本次检测已取消；请重新检测")

        request["invalidate"] = invalidate
        self._page_probe_request = request
        try:
            for signal in signals:
                signal.connect(invalidate)
                request["signals"].append(signal)
        except Exception:
            self._discard_page_probe(request)
            self.status.setText("当前页面状态无法核验，未执行结构检测；请重新打开店铺页面")
            return

        def done(raw):
            if getattr(self, "_page_probe_request", None) is not request:
                return
            current = self._page_probe_snapshot(sid, browser)
            self._discard_page_probe(request)
            if current is None or current[0] is not snapshot[0] or current[1:] != snapshot[1:]:
                return
            self._page_probe_done(platform, raw, snapshot[4] or "other")

        try:
            scheduled = browser.run_page_script(script, done)
        except Exception:
            current_request = getattr(self, "_page_probe_request", None) is request
            self._discard_page_probe(request)
            if current_request and self.current_session_id == sid:
                self.status.setText("页面结构检测未能启动，请稍后重试")
            return
        if not scheduled:
            current_request = getattr(self, "_page_probe_request", None) is request
            self._discard_page_probe(request)
            if current_request and self.current_session_id == sid:
                self.status.setText("页面还没就绪，等店铺页面加载完成后再检测")
            return
        if getattr(self, "_page_probe_request", None) is request:
            self.status.setText("正在检测页面结构…")
            # Do not retain signal connections forever if the page never calls back.
            def expire():
                if getattr(self, "_page_probe_request", None) is request:
                    self._discard_page_probe(request)
                    report_if_current("页面结构检测超时，请重新检测")
            QTimer.singleShot(15000, expire)

    def _page_probe_done(self, platform, raw, route_kind="chat_url"):
        if self._shop_context_blocked():
            return
        import json
        from pathlib import Path as _Path
        from core.reception_page_adapters import (diagnose, parse_probe, save_probe,
                                                  suggest_profile)
        from core.reception_qianniu import diagnose_qn, next_step_text, parse_qn_probe
        qn_raw = None
        if isinstance(raw, dict) and "general" in raw:
            qn_raw, raw = raw.get("qianniu"), raw.get("general")
        probe = parse_probe(raw, platform)
        if probe is None:
            self.status.setText("页面结构检测失败：回包无效（页面可能未加载完或已跳转）")
            return
        result = diagnose(probe)
        profile = suggest_profile(probe)
        lines = list(result["lines"])
        blockers = list(result["blockers"])
        if route_kind != "chat_url":
            # 停在商家后台/工作台首页时结构必然对不上，先说清怎么走到客服页
            if platform in ("taobao", "tmall"):
                blockers.insert(0, "当前停在千牛工作台/商家后台：左侧「客户服务」→「在线客服」"
                                   "打开聊天窗口，再点「记住此页」，然后重新检测")
            else:
                blockers.insert(0, "当前不在客服聊天页：先在页面里打开客服对话，"
                                   "再点「记住此页」，然后重新检测")
        qn_ok = True
        if qn_raw is not None:
            qn_data = parse_qn_probe(qn_raw, platform)
            if qn_data is None:
                qn_ok = False
                blockers.append("千牛接口探测回包无效（页面可能已跳转）")
            else:
                qn_result = diagnose_qn(qn_data)
                qn_ok = qn_result["ok"]
                lines.append("千牛接口：" + ("已找到入口" if qn_ok else "未找到入口"))
                lines.extend(qn_result["lines"])
                blockers.extend(qn_result["blockers"])
                # 落盘时带上接口探测结果，便于后续按真实入口写 reader
                probe["qianniu"] = qn_data
                profile["notes"].append("千牛下一步：" + next_step_text(qn_data))
        name = (self.registry.platforms().get(platform) or {}).get("name", platform)
        ready = result["ok"] and qn_ok and route_kind == "chat_url"
        head = f"{name}：" + ("已检测到页面结构；消息接收和发送仍需平台验收" if ready else (
            "当前不在客服聊天页" if route_kind != "chat_url" else "页面暂不能自动读取"))
        try:
            target = save_probe(_Path(__file__).resolve().parents[1], platform, probe)
            saved = f"诊断已保存 {target.name}"
        except Exception:
            saved = "诊断未能保存"
        detail = "\n".join(lines + ["· " + item for item in blockers])
        self.status.setText(f"{head} · {saved}")
        self.page_probe_button.setToolTip(_PAGE_PROBE_GUIDANCE + ("\n\n" + detail if detail else ""))
        from PyQt6.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setWindowTitle("页面结构检测")
        box.setText(head)
        box.setInformativeText(detail + "\n\n" + "\n".join(profile["notes"]))
        box.setDetailedText(json.dumps({"probe": probe, "profile": profile},
                                       ensure_ascii=False, indent=2))
        box.exec()

    def create_shop(self, platform, display_name=""):
        """One new isolated profile, followed only by the platform's own login."""
        session = self.registry.create(platform, display_name)
        sid = session["session_id"]
        if self.shop_login and platform == "pinduoduo":
            self.shop_login.authorize(sid)
        # A user-created shop must not disappear behind an old query or duty
        # filter. This is only the explicit add flow, never a background refresh.
        self._auto_filter_done = True
        with QSignalBlocker(self.search), QSignalBlocker(self.platform_filter), QSignalBlocker(self.session_filter):
            self.search.clear()
            self.platform_filter.setCurrentIndex(max(0, self.platform_filter.findData(platform)))
            index = next(i for i, (key, _) in enumerate(self._session_filters) if key == "pending")
            self.session_filter.setCurrentIndex(index)
        self.refresh_sessions()
        self.open_session(sid)
        return session

    @staticmethod
    def _add_shop_settings():
        return QSettings("Vutide", "ReceptionAddShop")

    def _last_added_platform(self):
        """上次添加的平台；有的话下次打开弹窗直接选中。"""
        try:
            value = self._add_shop_settings().value("last_platform", "")
        except Exception:
            return None
        return value if isinstance(value, str) and value in self.registry.platforms() else None

    def _remember_added_platform(self, platform):
        try:
            self._add_shop_settings().setValue("last_platform", platform)
        except Exception:
            pass

    def _build_add_shop_sidebar(self):
        """Keep the platform chooser in the shop sidebar without touching the active chat."""
        panel = QWidget(self.shop_sidebar_stack)
        panel.setObjectName("receptionAddShopSidebar")
        panel.setStyleSheet("""
            QWidget#receptionAddShopSidebar { background:#FFFFFF; }
            QPushButton#addShopSidebarPlatform { text-align:left; padding:0 14px;
                background:#F7F8FA; border:1px solid #E6EAF2; border-radius:8px;
                color:#142235; font-size:14px; min-height:62px; max-height:62px; }
            QPushButton#addShopSidebarPlatform:hover { background:#EDF3FF; border-color:#A6BAFF; }
            QPushButton#addShopSidebarPlatform:focus { border:1px solid #3B6CFF; }
            QPushButton#addShopSidebarPlatform:disabled { color:#A7B4C3; background:#F7F8FA; }
        """)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        title_row = QHBoxLayout()
        title_row.setSpacing(0)
        # Equal-sized side slots keep the heading centered within the panel.
        title_row.addSpacing(28)
        title = QLabel("添加店铺", panel)
        title.setObjectName("addShopSidebarTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setMinimumWidth(0)
        title.setStyleSheet("font-size:16px;font-weight:600;color:#142235;")
        title_row.addWidget(title, 1)
        self.add_shop_sidebar_close = QPushButton("×", panel)
        self.add_shop_sidebar_close.setObjectName("addShopSidebarClose")
        self.add_shop_sidebar_close.setFixedSize(28, 28)
        self.add_shop_sidebar_close.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.add_shop_sidebar_close.setStyleSheet("""
            QPushButton#addShopSidebarClose { background:transparent; border:1px solid transparent;
                border-radius:5px; color:#8999AF; font-size:19px; padding:0; }
            QPushButton#addShopSidebarClose:hover { background:#F2F5FA; color:#405678; }
            QPushButton#addShopSidebarClose:focus { border:1px solid #3B6CFF; }
            QPushButton#addShopSidebarClose:disabled { color:#A7B4C3; }
        """)
        self.add_shop_sidebar_close.setAccessibleName("返回店铺列表")
        self.add_shop_sidebar_close.setToolTip("返回店铺列表，不创建店铺")
        self.add_shop_sidebar_close.clicked.connect(self._close_add_shop_sidebar)
        title_row.addWidget(self.add_shop_sidebar_close)
        layout.addLayout(title_row)
        subtitle = QLabel("选择平台类型", panel)
        subtitle.setObjectName("addShopSidebarSubtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # OneDesk「选择平台类型」面板标题为 16 号字。
        subtitle.setStyleSheet("font-size:16px;font-weight:500;color:#66758A;")
        layout.addWidget(subtitle)
        self.add_shop_sidebar_note = QLineEdit(panel)
        self.add_shop_sidebar_note.setAccessibleName("新店铺备注，可留空")
        self.add_shop_sidebar_note.setPlaceholderText("店铺备注（可留空）")
        self.add_shop_sidebar_note.setMaxLength(80)
        self.add_shop_sidebar_note.setFixedHeight(34)
        layout.addWidget(self.add_shop_sidebar_note)
        scroll = QScrollArea(panel)
        self.add_shop_sidebar_scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(scroll)
        content.setObjectName("addShopSidebarList")
        content.setStyleSheet("QWidget#addShopSidebarList { background:#FFFFFF; }")
        scroll.viewport().setAutoFillBackground(False)
        self.add_shop_sidebar_platforms = QVBoxLayout(content)
        self.add_shop_sidebar_platforms.setContentsMargins(0, 0, 0, 0)
        self.add_shop_sidebar_platforms.setSpacing(12)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.add_shop_sidebar_status = QLabel("选择平台后请求打开官方接待页，登录由平台完成。", panel)
        self.add_shop_sidebar_status.setWordWrap(True)
        self.add_shop_sidebar_status.setStyleSheet("color:#66758A;font-size:12px;")
        layout.addWidget(self.add_shop_sidebar_status)
        self.add_shop_sidebar = panel
        self._add_shop_sidebar_busy = False
        self._add_shop_sidebar_uncertain = False
        self._add_shop_sidebar_generation = 0
        self.shop_sidebar_stack.addWidget(panel)

    def _show_add_shop_sidebar(self, *_):
        if self._disposed or self._add_shop_sidebar_busy:
            return False
        if self.shop_sidebar_stack.currentWidget() is self.add_shop_sidebar:
            return True
        try:
            definitions = self.registry.platforms()
        except Exception:
            self.status.setText("平台列表暂不可用，请稍后重试。")
            return False
        if not isinstance(definitions, dict):
            self.status.setText("平台列表暂不可用，请稍后重试。")
            return False
        self._add_shop_sidebar_generation += 1
        generation = self._add_shop_sidebar_generation
        box = self.add_shop_sidebar_platforms
        while box.count():
            item = box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 2026-11-18 平台名去后缀后新旧按钮 text 相同，deleteLater
                # 挂起期间 findChildren 仍会命中旧按钮——立即摘除 parent，
                # 保证重建后查找到的一定是新行。
                widget.setParent(None)
                widget.deleteLater()
        self._add_shop_sidebar_uncertain = False
        self.add_shop_sidebar_note.clear()
        self.add_shop_sidebar_status.setText("选择平台后请求打开官方接待页，登录由平台完成。")
        # Match the reference chooser's visible order without inventing platforms
        # or changing the registered names and supported capabilities.
        reference_order = ("douyin", "pinduoduo", "kuaishou", "weixin_store",
                           "taobao", "tmall", "xiaohongshu", "jd")
        keys = [key for key in reference_order if key in definitions]
        keys.extend(key for key in definitions if key not in keys)
        for key in keys:
            spec = definitions[key]
            if not isinstance(key, str) or not isinstance(spec, dict):
                continue
            name = str(spec.get("name") or key)
            if key == "douyin" and name == "抖音":
                name = "抖音飞鸽"
            automatic = _auto_reply_platform_support(key)
            # 2026-11-18 对齐参考设计（图2）：按钮只显示完整平台名，状态
            # 语义改由「待开发」角标 + 置灰承载——此前"· 路径未配置"拼进
            # 文本被按钮宽度截断成"抖..鸽"，平台名反而不可读。未配置平台
            # 置灰禁用（点击无意义），角标直观区分可用/未开放。
            pending = automatic is False
            button = _AddShopPlatformButton(name, self.add_shop_sidebar)
            button.setObjectName("addShopSidebarPlatform")
            button.setAccessibleName(f"添加{name}店铺"
                                     + ("，功能待开发，暂不可添加" if pending else
                                        "，接入能力待核验" if automatic is None else ""))
            button.setIcon(self._shop_icon(key))
            # OneDesk 平台入口图标为 28×28。
            button.setIconSize(QSize(28, 28))
            button.setFixedHeight(64)
            if pending:
                button.setEnabled(False)
                button.setToolTip(_literal_tooltip(
                    name + "\n该平台接待功能待开发，暂不可添加店铺。"))
            else:
                tip = ("已配置接收路径，需核验登录与接待状态。" if automatic is True else
                       "接入能力暂无法核验，请稍后重新打开此面板。")
                button.setToolTip(_literal_tooltip(
                    name + "\n" + "选择后请求打开平台官方接待页；登录状态以平台页面为准。" + tip))
            button.clicked.connect(lambda _checked=False, platform=key, epoch=generation:
                                   self._add_shop_sidebar_select(platform)
                                   if epoch == self._add_shop_sidebar_generation else None)
            row = QWidget(self.add_shop_sidebar)
            row.setStyleSheet("background:transparent;")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)
            row_layout.addWidget(button, 1)
            if pending:
                badge = QLabel("待开发", row)
                badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
                badge.setFixedWidth(52)
                badge.setStyleSheet("""
                    QLabel { background:#EDF0F4; border-radius:9px; color:#8B98AB;
                             font-size:12px; padding:2px 0; }
                """)
                badge.setAccessibleName(name + "待开发")
                row_layout.addWidget(badge)
            box.addWidget(row)
        box.addStretch(1)
        if not self.shops_button.isChecked():
            self.shops_button.setChecked(True)
        self.shop_sidebar_stack.setCurrentWidget(self.add_shop_sidebar)
        # A new visit starts with the primary platforms at the top. Reopening
        # the already visible chooser returns above and leaves its position.
        self.add_shop_sidebar_scroll.verticalScrollBar().setValue(0)
        self.add_shop_sidebar_close.setFocus()
        return True

    def _close_add_shop_sidebar(self, *_):
        if not self._add_shop_sidebar_busy:
            self._add_shop_sidebar_generation += 1
            self.shop_sidebar_stack.setCurrentWidget(self.shop_sidebar_list)
            self.add_shop_button.setFocus()

    def _add_shop_sidebar_select(self, platform):
        if (self._disposed or self._add_shop_sidebar_busy or self._add_shop_sidebar_uncertain
                or self.shop_sidebar_stack.currentWidget() is not self.add_shop_sidebar):
            return
        generation = self._add_shop_sidebar_generation
        try:
            if platform not in self.registry.platforms():
                self.add_shop_sidebar_status.setText("平台已不可用，请返回后重新选择。")
                return
        except Exception:
            self.add_shop_sidebar_status.setText("平台列表暂不可用，请返回后重试。")
            return
        if _auto_reply_platform_support(platform) is False:
            self.add_shop_sidebar_status.setText("该平台接待功能暂不可用，请返回后重新选择。")
            return
        if (self._disposed or generation != self._add_shop_sidebar_generation
                or self.shop_sidebar_stack.currentWidget() is not self.add_shop_sidebar):
            return
        note = self.add_shop_sidebar_note.text().strip()
        self._add_shop_sidebar_busy = True
        self.add_shop_sidebar_close.setEnabled(False)
        created = False

        def lock_platforms():
            self._add_shop_sidebar_uncertain = True
            try:
                for button in self.add_shop_sidebar.findChildren(QPushButton, "addShopSidebarPlatform"):
                    button.setEnabled(False)
            except RuntimeError:
                # The attempt remains consumed even if Qt has destroyed the view.
                pass

        try:
            session = self.create_shop(platform, note)
            if (not isinstance(session, dict) or not session.get("session_id")
                    or session.get("platform") != platform):
                raise ValueError("shop_result_unverified")
            created = True
            # Once creation returns, this click is consumed even if a later
            # presentation or navigation step fails or synchronously reenters.
            lock_platforms()
            try:
                self._remember_added_platform(platform)
            except Exception:
                pass
            self.shop_sidebar_stack.setCurrentWidget(self.shop_sidebar_list)
            self.tool_requested.emit("reception")
            label = session.get("platform_name") or ""
            supported = _auto_reply_platform_support(platform)
            suffix = ("（请核验接待状态）" if supported is True else
                      "（未配置消息接入路径）" if supported is False else "（接入能力待核验）")
            sid = session["session_id"]
            browser = self.browsers.get(sid)
            page_matches = (browser is not None and self.current_session_id == sid
                            and self.pages.currentWidget() is browser)
            if page_matches:
                self.status.setText(f"{label}店铺已添加，请在平台页面核对登录状态{suffix}")
            else:
                self.status.setText("店铺记录已创建，接待页面未确认；请从店铺列表重新打开并核对。")
        except Exception:
            # Creation may have taken effect before a later step failed. Do
            # not silently retry and create a second profile for the same click.
            lock_platforms()
            warning = ("店铺已创建，页面打开状态未确认，请返回店铺列表核对。" if created
                       else "店铺创建结果未确认，请返回店铺列表核对后再试。")
            self.add_shop_sidebar_status.setText(warning)
            self.status.setText(warning)
            return
        finally:
            self._add_shop_sidebar_busy = False
            self.add_shop_sidebar_close.setEnabled(True)

    def open_add_shop(self, checked=False, platform=None):
        """添加店铺：平台图片卡片选择 + 备注，随后打开平台真实接待页。"""
        if platform is None:
            platform = self._last_added_platform()
        dialog, picker, name = self._build_add_shop_dialog(platform)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            selected = picker.platform() if hasattr(picker, "platform") else ""
            note = name.text().strip()
        finally:
            dialog.deleteLater()
        if not selected:
            self.status.setText("请先选择平台后再添加店铺")
            return
        created = False
        try:
            session = self.create_shop(selected, note)
            if (not isinstance(session, dict) or not session.get("session_id")
                    or session.get("platform") != selected):
                raise ValueError("shop_result_unverified")
            created = True
            try:
                self._remember_added_platform(selected)
            except Exception:
                pass
            self.tool_requested.emit("reception")
            sid = session["session_id"]
            browser = self.browsers.get(sid)
            if (browser is None or self.current_session_id != sid
                    or self.pages.currentWidget() is not browser):
                self.status.setText("店铺记录已创建，接待页面未确认；请从店铺列表重新打开并核对。")
                return
            label = session.get("platform_name") or ""
            supported = _auto_reply_platform_support(selected)
            suffix = ("请核验登录和接待状态" if supported is True else
                      "未配置消息接入路径" if supported is False else "接入能力待核验")
            self.status.setText(f"{label}店铺已添加，请在平台页面核对登录状态（{suffix}）")
        except Exception:
            self.status.setText("店铺已创建，页面打开状态未确认，请返回店铺列表核对。" if created else
                                "店铺创建结果未确认，请返回店铺列表核对后再试。")
            return

    def _add_shop_from_platform(self, dialog, platform):
        """兼容旧调用：直接按平台创建店铺。"""
        dialog.accept()
        created = False
        try:
            session = self.create_shop(platform, "")
            if (not isinstance(session, dict) or not session.get("session_id")
                    or session.get("platform") != platform):
                raise ValueError("shop_result_unverified")
            created = True
            self.tool_requested.emit("reception")
            sid = session["session_id"]
            browser = self.browsers.get(sid)
            if (browser is None or self.current_session_id != sid
                    or self.pages.currentWidget() is not browser):
                self.status.setText("店铺记录已创建，接待页面未确认；请从店铺列表重新打开并核对。")
            else:
                self.status.setText("店铺已添加，请在平台页面核对登录和接待状态。")
        except Exception:
            self.status.setText("店铺已创建，页面打开状态未确认，请返回店铺列表核对。" if created else
                                "店铺创建结果未确认，请返回店铺列表核对后再试。")

    def _build_add_shop_dialog(self, platform=None):
        """添加店铺弹窗：平台图片卡片 + 备注。构建无副作用，便于预览与测试。"""
        definitions = self.registry.platforms()
        dialog = QDialog(self)
        dialog.setObjectName("receptionAddShopDialog")
        dialog.setWindowTitle("添加店铺")
        dialog.setFixedWidth(420)
        dialog.setStyleSheet("""
            QDialog#receptionAddShopDialog { background:#FFFFFF; color:#142235; }
            QDialog#receptionAddShopDialog QLabel { font-size:13px; color:#66758A; }
            QDialog#receptionAddShopDialog QLabel#addShopTitle {
                font-size:14px; font-weight:600; color:#142235;
            }
            QDialog#receptionAddShopDialog QLineEdit {
                min-height:34px; border:1px solid #E2E7EF; border-radius:8px;
                padding:0 10px; background:#FFFFFF; color:#142235; font-size:13px;
            }
            QDialog#receptionAddShopDialog QLineEdit:focus { border:1px solid #3B6CFF; }
            QDialog#receptionAddShopDialog QFrame#platformPickCard {
                border:1px solid #E6EAF2; border-radius:10px; background:#FFFFFF;
            }
            QDialog#receptionAddShopDialog QFrame#platformPickCard:hover {
                border:1px solid #9EB4FF; background:#F7F9FF;
            }
            QDialog#receptionAddShopDialog QFrame#platformPickCard[selected="true"] {
                border:1px solid #3B6CFF; background:#F0F4FF;
            }
            QDialog#receptionAddShopDialog QLabel#platformPickName {
                font-size:12px; color:#66758A;
            }
            QDialog#receptionAddShopDialog QFrame#platformPickCard[selected="true"] QLabel#platformPickName {
                font-size:12px; font-weight:600; color:#2B4FD8;
            }
            QDialog#receptionAddShopDialog QLabel#platformPickBadge {
                font-size:12px; min-height:16px; max-height:16px; border-radius:8px;
                color:#17A34A; background:#E8F8EE; padding:0 2px;
            }
            QDialog#receptionAddShopDialog QLabel#platformPickBadgeMuted {
                font-size:12px; min-height:16px; max-height:16px; border-radius:8px;
                color:#A7B4C3; background:#F2F4F7; padding:0 2px;
            }
            QDialog#receptionAddShopDialog QLabel#addShopAddress {
                font-size:12px; color:#6B7280;
            }
            QDialog#receptionAddShopDialog QPushButton {
                min-width:84px; min-height:34px; border:1px solid #E2E7EF;
                border-radius:8px; background:#FFFFFF; color:#66758A; font-size:13px;
            }
            QDialog#receptionAddShopDialog QPushButton#addShopProceed {
                background:#3B6CFF; color:#FFFFFF; border:1px solid #3B6CFF;
            }
            QScrollArea { border:none; background:transparent; }
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        title = QLabel("选择平台")
        title.setObjectName("addShopTitle")
        layout.addWidget(title)
        picker = _PlatformPicker(definitions, platform, dialog)
        picker.setStyleSheet("background:transparent;")
        scroll = QScrollArea(dialog)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}"
                             "QScrollArea > QWidget > QWidget{background:transparent;}")
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(picker)
        rows = max(1, (len(definitions) + 2) // 3)
        scroll.setFixedHeight(min(4, rows) * 100 + 4)
        layout.addWidget(scroll)
        address = QLabel(dialog)
        address.setObjectName("addShopAddress")
        address.setWordWrap(True)
        address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(address)

        def _show_address(key):
            entry = (definitions.get(key) or {}).get("entry_url", "")
            address.setText(f"将打开官方接待页：{entry}" if entry else "")

        picker.valueChanged.connect(_show_address)
        picker.accepted.connect(dialog.accept)
        _show_address(picker.platform())
        hint = QLabel("没有你要的平台？可在 ⋯「接入其他平台」填写官方接待地址。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#A7B4C3;font-size:12px;")
        layout.addWidget(hint)
        name = QLineEdit(dialog)
        name.setMaxLength(80)
        name.setPlaceholderText("店铺备注（可留空，扫码后自动识别店铺名）")
        layout.addWidget(name)
        tip = QLabel("登录由平台页面完成，软件不保存账号密码。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#A7B4C3;font-size:12px;")
        layout.addWidget(tip)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("添加并去扫码")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("addShopProceed")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog, picker, name

    def _shop_login_completed(self, sid, result):
        if self._disposed or sid in self._deleting_sessions:
            return
        browser = self.browsers.get(sid)
        session = self.registry.get(sid)
        identity_epoch = getattr(self, '_identity_epochs', {}).get(sid, 0)
        def matches_completion(record):
            return (type(record) is dict and record.get("session_id") == sid
                    and record.get("platform") == "pinduoduo"
                    and record.get("identity_verified") is True and type(result) is dict
                    and result.get("platform") == "pinduoduo"
                    and result.get("success") is True and result.get("identity_verified") is True
                    and result.get("session_id") == sid
                    and all(type(record.get(key)) is str and record[key].strip()
                            and result.get(key) == record[key] for key in ("shop_id", "user_id")))
        verified_completion = matches_completion(session)
        if verified_completion:
            # Only a completion bound to this exact shop/operator may reset
            # the shared metadata cache or release its failed-image marker.
            self._shop_logos_generation = getattr(self, '_shop_logos_generation', 0) + 1
            self._shop_logos_loading = None
            self._shop_logos_loaded = False
            self._shop_logos = {}
            logo = self._avatar_url_for(session)
            if logo and "pdd:" + logo not in getattr(self, "_pdd_avatar_retries", {}):
                self._avatar_failed.discard("pdd:" + logo)
        if browser is not None and session is not None:
            browser.session.update({key: session[key] for key in
                ("display_name", "shop_id", "user_id", "identity_verified", "legacy_account")})
        if sid == self.current_session_id:
            try:
                current = self.registry.get(sid)
                confirmed = (verified_completion and matches_completion(current)
                             and self.account_states.get(sid) == 'verified'
                             and getattr(self, '_identity_epochs', {}).get(sid, 0) == identity_epoch)
            except Exception:
                confirmed = False
            if not self._disposed and sid == self.current_session_id and sid not in self._deleting_sessions:
                self.status.setText("拼多多账号已核验，登录资料已保存；请核对接待状态。"
                                    if confirmed else
                                    "本次账号核验结果待确认，请核对平台页面及店铺绑定。")
        self.refresh_sessions()
        self._restore_auto_controls()

    def _shop_login_failed(self, sid, reason):
        if self._disposed or sid in self._deleting_sessions:
            return
        if reason in {"PDD_EXISTING_BINDING_MISMATCH", "PDD_OFFICIAL_SHOP_MISMATCH"}:
            if self.fleet is not None:
                # 绑定不一致是故障而非用户操作：保留「想自动回复」偏好，
                # 重新扫码登录正确后自愈恢复，不再写死偏好（OneDesk 对齐）。
                self.fleet.pause([sid], explicit=False)
            self._set_auto_enabled(sid, False)
        if sid == self.current_session_id:
            text = {"PDD_AUTH_COOKIE_MISSING": "请先在平台页面完成扫码登录",
                    "PDD_EXISTING_BINDING_MISMATCH": "登录的店铺或客服与原绑定不同，请添加新店铺",
                    "PDD_OFFICIAL_SHOP_MISMATCH": "平台账号核验不一致，请重新扫码登录"}.get(
                        reason, "扫码后账号暂未核验，请点重新扫码登录再试")
            self.status.setText(text)
        self.refresh_sessions()

    def _shop_label_completed(self, sid, name):
        if self._disposed or sid in self._deleting_sessions:
            return
        self.refresh_sessions()

    def _capture_delete_scope(self):
        try:
            selected = self.shop_list.currentItem()
            sid = selected.data(Qt.ItemDataRole.UserRole) if selected is not None else None
            if (selected is None or not selected.isSelected()
                    or type(sid) is not str or not sid or sid.startswith("group:") or self._disposed
                    or self._shop_list_read_failed or getattr(self, "_shop_switch_faulted", False)
                    or sid in self._deleting_sessions):
                return None
            current_sid = self.current_session_id
            epoch = self._shop_card_menu_epoch
            identity_epoch = self._identity_epochs.get(sid, 0)
            selection_revision = self._workspace_selection_revision
            record = self.registry.get(sid)
            if not isinstance(record, dict) or record.get("session_id") != sid:
                return None
            from copy import deepcopy
            binding = deepcopy(self._shop_card_binding(record))
            name = record.get("display_name")
            if binding is None or not isinstance(name, str) or not name:
                return None
            scope = (sid, current_sid, epoch, identity_epoch, binding, name, selection_revision)
            return scope if self._delete_scope_current(scope) else None
        except Exception:
            return None

    def _delete_scope_current(self, scope):
        try:
            sid, current_sid, epoch, identity_epoch, binding, name, selection_revision = scope
            def same_selection():
                item = self.shop_list.currentItem()
                return (not self._disposed and not self._shop_list_read_failed
                        and not getattr(self, "_shop_switch_faulted", False)
                        and self.current_session_id == current_sid and item is not None and item.isSelected()
                        and item.data(Qt.ItemDataRole.UserRole) == sid
                        and sid not in self._deleting_sessions and self._shop_card_menu_epoch == epoch
                        and self._workspace_selection_revision == selection_revision
                        and self._identity_epochs.get(sid, 0) == identity_epoch)
            if not same_selection():
                return False
            current = self.registry.get(sid)
            return (isinstance(current, dict) and current.get("session_id") == sid
                    and current.get("display_name") == name
                    and self._shop_card_binding(current) == binding and same_selection())
        except Exception:
            return False

    def delete_shop(self, checked=False, context_guard=None):
        if getattr(self, "_delete_confirmation_in_progress", False):
            return
        # Registry reads and deletion callbacks may reenter the Qt event loop.
        # Keep one operation in flight from the first scope read through the
        # deletion request, not only while the confirmation dialog is visible.
        self._delete_confirmation_in_progress = True
        try:
            if self._shop_context_blocked():
                return
            scope = self._capture_delete_scope()
            if scope is None:
                return
            sid, _current_sid, _epoch, _identity_epoch, _binding, name, _selection_revision = scope

            def still_current():
                try:
                    return (self._delete_scope_current(scope)
                            and (context_guard is None or context_guard() is True)
                            and self._delete_scope_current(scope))
                except Exception:
                    return False

            if not still_current():
                return
            answer = _confirm_shop_delete(self, f"确定删除店铺「{name}」？\n店铺记录：{sid}\n\n"
                "将停止该店接待并清理本机登录绑定，知识库和 AI 配置保留。"
                "发送结果或接待停止状态未确认时，删除可能暂时无法完成；请先核对平台状态。")
            if answer != QMessageBox.StandardButton.Yes:
                return
            if not still_current():
                if not self._disposed and self.current_session_id == sid:
                    self.status.setText("店铺身份或页面已变化，未提交删除；请重新核对。")
                return
            try:
                return self.delete_session(sid)
            except Exception:
                if not self._disposed:
                    try:
                        self.status.setText("店铺删除请求结果待核验，请检查店铺列表和接待状态后再操作。")
                    except RuntimeError:
                        pass
                return None
        finally:
            self._delete_confirmation_in_progress = False

    def delete_session(self, sid):
        """Delete the exact managed profile without changing the active chat."""
        if self._disposed or not sid or not self.registry.get(sid):
            return
        cancel_douyin = getattr(self, '_cancel_douyin_shop_avatar', None)
        if callable(cancel_douyin):
            cancel_douyin(sid)
        cancel_avatar = getattr(self, "_cancel_pdd_shop_avatar", None)
        if callable(cancel_avatar):
            cancel_avatar(sid)
        actions = self._shop_actions
        in_progress = getattr(actions, "deletion_in_progress", None)
        if callable(in_progress) and in_progress(sid) is True:
            return actions.delete(sid)
        if self.fleet is not None:
            self.fleet.pause([sid])
        if self._shop_actions is None:
            from ui.reception_shop_actions import NativeShopActions
            self._shop_actions = NativeShopActions(self)
        return self._shop_actions.delete(sid)

    def rename_shop(self):
        if self._shop_context_blocked() or getattr(self, '_rename_shop_in_progress', False):
            return
        self._rename_shop_in_progress = True
        submitted = False
        try:
            scope = self._capture_delete_scope()
            if scope is None or scope[0] != scope[1]:
                self._reject_stale_shop_action()
                return
            sid, current_sid, epoch, identity_epoch, binding, _name, selection_revision = scope
            browser = self.browsers.get(sid)
            session = self.registry.get(sid)
            if (not isinstance(session, dict) or not isinstance(session.get('display_name'), str)
                    or not self._delete_scope_current(scope)):
                self._reject_stale_shop_action()
                return
            original_name = session['display_name']
            name, ok = QInputDialog.getText(self, "修改店铺备注", "店铺备注（最多80字）", text=session["display_name"])
            if ok and name.strip():
                if len(name.strip()) > 80:
                    self.status.setText("备注未保存，请使用80字以内的名称后重试；店铺页面保持打开")
                    return
                current = self.registry.get(sid)
                if (not isinstance(current, dict) or current.get('display_name') != original_name
                        or not self._delete_scope_current(scope)):
                    self._reject_stale_shop_action()
                    return
                submitted = True
                updated = self.registry.rename(sid, name.strip())
                saved = self.registry.get(sid)
                saved_scope = (sid, current_sid, epoch, identity_epoch, binding, name.strip(), selection_revision)
                if (not isinstance(updated, dict) or updated.get('display_name') != name.strip()
                        or not isinstance(saved, dict) or saved.get('display_name') != name.strip()
                        or not self._delete_scope_current(saved_scope)
                        or self.browsers.get(sid) is not browser):
                    self.status.setText("备注已提交，店铺或保存结果待核验；请重新核对。")
                    return
                if browser is not None:
                    browser.session["display_name"] = updated["display_name"]
                self.refresh_sessions()
        except Exception:
            self.status.setText("备注保存结果待核验，请重新核对。" if submitted else
                                "备注未保存，请使用80字以内的名称后重试；店铺页面保持打开")
        finally:
            self._rename_shop_in_progress = False

    def _build_ai_panel(self):
        panel = QFrame()
        panel.setObjectName("reception-ai")
        panel.setMinimumWidth(255)
        panel.setMaximumWidth(390)
        layout = QVBoxLayout(panel)
        panel_header = QHBoxLayout()
        panel_header.addWidget(QLabel("JVE 辅助回复"), 1)
        self.jve_collapse_shops_button = QPushButton("收起店铺栏")
        self.jve_collapse_shops_button.setToolTip("收起店铺栏以扩大聊天区；可从左侧重新展开。")
        self.jve_collapse_shops_button.clicked.connect(lambda: self.shops_button.setChecked(False))
        self.shops_button.toggled.connect(self.jve_collapse_shops_button.setVisible)
        self.jve_collapse_shops_button.setVisible(self.shops_button.isChecked())
        panel_header.addWidget(self.jve_collapse_shops_button)
        layout.addLayout(panel_header)
        configure = _ScopedShopActionButton("本店 AI 配置", self)
        configure.setObjectName('jveShopSettings')
        configure.scoped_clicked.connect(lambda _scope: self.tool_requested.emit("ai_settings"))
        layout.addWidget(configure)
        resources = QHBoxLayout()
        for title, route in (("商品知识", "knowledge"), ("聊天学习", "learning")):
            button = QPushButton(title)
            button.setToolTip("打开后请核对所选店铺和数据来源；此入口不自动绑定当前买家。")
            button.clicked.connect(lambda checked=False, key=route: self.tool_requested.emit(key))
            resources.addWidget(button)
        layout.addLayout(resources)
        note = QLabel("读取选中文字或补充上下文；切换买家后请重新核对，草稿不会自动关联会话。")
        note.setObjectName("jveConversationScopeNote")
        note.setToolTip("草稿按店铺保留，不会自动识别当前买家。切换买家后，请重新读取并核对内容再复制。")
        note.setWordWrap(True)
        layout.addWidget(note)
        read = QPushButton("读取页面选中文字")
        read.clicked.connect(self.read_selected_text)
        layout.addWidget(read)
        self.source_text = QPlainTextEdit()
        self.source_text.setPlaceholderText("客户问题、订单或商品的已确认信息")
        self.source_text.textChanged.connect(self._source_changed)
        layout.addWidget(self.source_text, 1)
        self.generate_button = QPushButton("生成回复草稿")
        self.generate_button.clicked.connect(self.generate_draft)
        self.generate_button.setEnabled(False)
        layout.addWidget(self.generate_button)
        self.draft_text = QPlainTextEdit()
        self.draft_text.setPlaceholderText("JVE / AI 回复草稿")
        self.draft_text.textChanged.connect(self._draft_edited)
        layout.addWidget(self.draft_text, 1)
        self.copy_button = QPushButton("复制草稿")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self.copy_draft)
        layout.addWidget(self.copy_button)
        self.draft_status_scroll = _ReceptionStatusScrollArea()
        self.draft_status_scroll.setWidgetResizable(True)
        self.draft_status_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.draft_status_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.draft_status_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.draft_status_scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.draft_status_scroll.setAccessibleName("JVE 判断状态，可上下左右滚动查看")
        self.draft_status_scroll.setFixedHeight(self.fontMetrics().lineSpacing() * 2 + 4)
        self.draft_status = _DraftStatusLabel("仅辅助，不自动操作平台")
        self.draft_status.setTextFormat(Qt.TextFormat.PlainText)
        self.draft_status.setWordWrap(True)
        self.draft_status_scroll.setWidget(self.draft_status)
        layout.addWidget(self.draft_status_scroll)
        tools = QHBoxLayout()
        for title, route in (("自动回复策略", "strategy"), ("人工审核", "review")):
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, key=route: self.tool_requested.emit(key))
            tools.addWidget(button)
        layout.addLayout(tools)
        return panel

    def mount_shared_shop_sidebar(self, parent):
        """Keep the one existing store list available beside configuration pages."""
        current = getattr(self, "_shared_shop_sidebar", None)
        if current is not None:
            return current
        sidebar = QFrame(parent)
        sidebar.setObjectName("shared-shop-sidebar")
        sidebar.setStyleSheet(self.styleSheet())
        layout = QHBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.shops_panel)
        layout.addWidget(self.shops_restore_panel)
        self._shared_shop_sidebar = sidebar
        self.shops_panel.setVisible(self.shops_button.isChecked())
        self.shops_restore_panel.setVisible(not self.shops_button.isChecked())
        self._splitter.setStretchFactor(self._splitter.indexOf(self.workspace_panel), 1)
        self._splitter.setStretchFactor(self._splitter.indexOf(self.ai_panel), 0)
        self._resize_side_panels()
        return sidebar

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "_splitter") or self._disposed:
            return
        # Base the breakpoint on both panes, including a reparented sidebar.
        available = event.size().width()
        shared = getattr(self, "_shared_shop_sidebar", None)
        if shared is not None:
            available += shared.width()
        width = 280 if available >= 1200 else 236 if available >= 980 else 220
        if self.shops_panel.maximumWidth() != width:
            self.shops_panel.setFixedWidth(width)
            self._resize_side_panels()

    def _resize_side_panels(self, *, shops_visible=None, ai_visible=None):
        """Only change pane geometry; keep the existing browsers and drafts."""
        if self._disposed:
            return
        sizes = self._splitter.sizes()
        shop_index = self._splitter.indexOf(self.shops_panel)
        ai_index = self._splitter.indexOf(self.ai_panel)
        if ai_index >= 0 and not self.ai_panel.isHidden() and sizes[ai_index] > 0:
            self._ai_sidebar_width = sizes[ai_index]
        if shops_visible is not None:
            self.shops_panel.setVisible(shops_visible)
        if ai_visible is not None:
            self.ai_panel.setVisible(ai_visible)
        shared = getattr(self, "_shared_shop_sidebar", None)
        if shared is not None:
            shared.setFixedWidth(self.shops_restore_panel.width() if self.shops_panel.isHidden()
                                 else self.shops_panel.width())
            if shared.parentWidget() is not None and shared.parentWidget().layout() is not None:
                shared.parentWidget().layout().activate()
        shop_width = 0 if shop_index < 0 or self.shops_panel.isHidden() else self.shops_panel.maximumWidth()
        ai_width = 0 if self.ai_panel.isHidden() else self._ai_sidebar_width
        visible = sum(not self._splitter.widget(i).isHidden() for i in range(self._splitter.count()))
        available = self._splitter.width() - max(0, visible - 1) * self._splitter.handleWidth()
        widths = []
        for index in range(self._splitter.count()):
            child = self._splitter.widget(index)
            widths.append(shop_width if child is self.shops_panel else ai_width if child is self.ai_panel
                          else max(1, available - shop_width - ai_width))
        self._splitter.setSizes(widths)

    def _toggle_shops(self, visible):
        self._resize_side_panels(shops_visible=visible)
        self.shops_button.setAccessibleName("收起店铺" if visible else "展开店铺")
        self.shops_restore_panel.setVisible(not visible)
        self.layout().activate()
        # The recovery rail takes width only while collapsed. Reapply the
        # remembered pane widths after its parent layout has changed size.
        self._resize_side_panels()

    def _toggle_ai(self, visible):
        self._resize_side_panels(ai_visible=visible)

    def _restore_page_zoom(self):
        sid = self.current_session_id
        epoch = getattr(self, '_shop_card_menu_epoch', None)
        record = self._workspace_bound_record()
        if sid != self.current_session_id or epoch != getattr(self, '_shop_card_menu_epoch', None):
            return
        browser = record[2] if record else None
        scope = (record[0], record[1], record[2], self._workspace_context[2]) if record else None
        supported = all(callable(getattr(browser, name, None)) for name in
                        ("set_page_zoom", "page_zoom_mode", "page_zoom_factor"))
        mode = browser.page_zoom_mode() if supported else None
        factor = browser.page_zoom_factor() if supported else 1.0
        if (sid != self.current_session_id or epoch != getattr(self, '_shop_card_menu_epoch', None)
                or (supported and self._workspace_zoom_scope() != scope)):
            return
        self.page_zoom.setEnabled(supported and not self._disposed
                                  and not getattr(self, "_shop_switch_faulted", False))
        with QSignalBlocker(self.page_zoom):
            self.page_zoom.setItemText(0, f"适应宽度 ({factor:.0%})" if supported and mode is None else "适应宽度")
            action_index = self.page_zoom.findData(_ZOOM_REMEASURE)
            action_item = self.page_zoom.model().item(action_index)
            if action_item is not None:
                action_item.setEnabled(supported and callable(getattr(browser, 'remeasure_page_zoom', None)))
            index = self.page_zoom.findData(mode)
            self.page_zoom.setCurrentIndex(max(0, index))
        self.page_zoom.ensure_text_width()

    def _page_zoom_changed(self, session_id, browser):
        if (not self._disposed and session_id == self.current_session_id
                and self.browsers.get(session_id) is browser):
            self._restore_page_zoom()

    def _page_zoom_selected(self, index):
        # QComboBox also emits -1 when it has no current item. Only an
        # actual "适应宽度" item is allowed to clear a manual zoom.
        if not 0 <= index < self.page_zoom.count():
            return
        if self.page_zoom.itemData(index) == _ZOOM_REMEASURE:
            # It is an action, not a persistent zoom mode.  Only activated
            # (click/Enter) may run it; merely moving through the list cannot.
            return
        if self._disposed or self._shop_context_blocked():
            return
        scope = self._workspace_zoom_scope()
        if scope is None:
            self._sync_workspace_title()
            return
        if self.page_zoom.interaction_scope is not None and self.page_zoom.interaction_scope != scope:
            self._restore_page_zoom()
            return
        browser = scope[2]
        setter = getattr(browser, "set_page_zoom", None)
        if callable(setter) and self._workspace_zoom_scope() == scope:
            setter(self.page_zoom.itemData(index))
            self._restore_page_zoom()

    def _page_zoom_activated(self, index):
        if self.page_zoom.itemData(index) != _ZOOM_REMEASURE:
            return
        action_item = self.page_zoom.model().item(index)
        if (self._disposed or not self.page_zoom.isEnabled() or self.page_zoom.navigation_only or action_item is None
                or not action_item.isEnabled() or self._shop_context_blocked()):
            self._restore_page_zoom()
            return
        scope = self._workspace_zoom_scope()
        if scope is None or (self.page_zoom.interaction_scope is not None
                             and self.page_zoom.interaction_scope != scope):
            self._restore_page_zoom()
            return
        remeasure = getattr(scope[2], 'remeasure_page_zoom', None)
        if callable(remeasure) and self._workspace_zoom_scope() == scope:
            remeasure()
        self._restore_page_zoom()

    def _save_ai_state(self):
        if self.current_session_id:
            state = self.draft_states.setdefault(self.current_session_id, {"revision": 0})
            state.update(source=self.source_text.toPlainText(), draft=self.draft_text.toPlainText(), status=self.draft_status.text())

    def _sync_draft_generate_button(self, verified=None):
        sid = self.current_session_id
        state = self.draft_states.get(sid, {})
        active = any(isinstance(getattr(worker, 'session', None), dict)
                     and worker.session.get('session_id') == sid
                     and getattr(worker, 'revision', None) == state.get('revision')
                     for worker in self.workers)
        context = self._workspace_context
        current_context = (context is not None and context[0] == sid
                           and context[1] == self._shop_card_menu_epoch)
        if verified is False:
            current_context = False
        source_matches = (current_context and state.get('source_binding') is not None
                          and state['source_binding'] == context[2])
        enabled = (bool(sid and self.source_text.toPlainText().strip()) and not active
                   and not self._disposed and sid not in self._deleting_sessions
                   and not getattr(self, '_shop_switch_faulted', False) and source_matches)
        self.generate_button.setEnabled(enabled)
        if current_context and self.source_text.toPlainText().strip() and not source_matches:
            state['status'] = '问题所属店铺身份已变化或无法核验，请检查并重新编辑'
            self.draft_status.setText(state['status'])

    def _sync_draft_copy_button(self, verified=None):
        sid = self.current_session_id
        state = self.draft_states.get(sid, {})
        context = self._workspace_context
        same_binding = (context is not None and context[0] == sid
                        and context[1] == self._shop_card_menu_epoch
                        and state.get('draft_binding') is not None and state['draft_binding'] == context[2]
                        and verified is not False)
        self.copy_button.setEnabled(bool(state.get('draft', '').strip() and not state.get('draft_stale', False)
                                         and same_binding))
        if (verified is not False and context is not None and context[0] == sid and context[1] == self._shop_card_menu_epoch
                and state.get('draft', '').strip() and not state.get('draft_stale', False) and not same_binding):
            state['status'] = '草稿所属店铺身份已变化或无法核验，请检查并重新编辑或生成'
            self.draft_status.setText(state['status'])

    def _restore_ai_state(self):
        state = self.draft_states.setdefault(self.current_session_id, {"revision": 0})
        # Keep the original signal state even if an editor restoration fails.
        # Otherwise a failed shop switch can leave edits permanently silent.
        with QSignalBlocker(self.source_text):
            self.source_text.setPlainText(state.get("source", ""))
        with QSignalBlocker(self.draft_text):
            self.draft_text.setPlainText(state.get("draft", ""))
        self.draft_status.setText(state.get("status", "仅辅助，不自动操作平台"))
        self._sync_draft_generate_button()
        self._sync_draft_copy_button()

    def _source_changed(self):
        if getattr(self, "_shop_switch_faulted", False):
            return
        sid = self.current_session_id
        epoch = self._shop_card_menu_epoch
        selection_revision = self._workspace_selection_revision
        text = self.source_text.toPlainText()
        state_before = self.draft_states.setdefault(sid, {"revision": 0}) if sid else None
        if state_before is not None:
            state_before['revision'] += 1
            state_before['source'] = text
            context = self._workspace_context
            state_before['source_binding'] = (context[2] if context is not None and context[0] == sid
                                              and context[1] == epoch else None)
            state_before['draft_stale'] = True
            state_before['status'] = "问题已更新，原草稿保留供参考；请重新生成或手动核对修改"
            self.draft_status.setText(state_before['status'])
            self.copy_button.setEnabled(False)
        revision_before = state_before.get('revision') if state_before is not None else None
        self._pause_for_manual_edit()
        if (self._disposed or sid != self.current_session_id or epoch != self._shop_card_menu_epoch
                or selection_revision != self._workspace_selection_revision
                or self.draft_states.get(sid) is not state_before
                or (state_before is not None and state_before.get('revision') != revision_before)
                or self.source_text.toPlainText() != text):
            return
        if sid:
            self.draft_status.setText(state_before["status"])
        self.copy_button.setEnabled(False)
        self._sync_draft_generate_button()

    def read_selected_text(self):
        if self._shop_context_blocked():
            return
        sid_before = self.current_session_id
        epoch_before = self._shop_card_menu_epoch
        selection_before = self._workspace_selection_revision
        scope = self._capture_shop_action_scope()
        if scope is None:
            if (not self._disposed and sid_before == self.current_session_id
                    and epoch_before == self._shop_card_menu_epoch
                    and selection_before == self._workspace_selection_revision):
                self.draft_status.setText("店铺页面状态待核验，请重新选择店铺后读取")
            return
        sid, browser = scope[0], scope[4]
        state = self.draft_states.setdefault(sid, {'revision': 0})
        revision = state.get('revision')
        before = self.source_text.toPlainText()
        try:
            text = browser.selected_text()
        except Exception:
            text = None
        if (not self._shop_action_scope_current(scope) or self.draft_states.get(sid, {}) is not state
                or state.get('revision') != revision or self.source_text.toPlainText() != before):
            return
        if not isinstance(text, str):
            self.draft_status.setText("无法读取平台选中文字，请重试或手工粘贴上下文")
            return
        if text.strip():
            self.source_text.setPlainText(text[:12000])
        else:
            self.draft_status.setText("请先在平台页面中选中需要回复的消息，或手工粘贴上下文")

    def _draft_edited(self):
        if getattr(self, "_shop_switch_faulted", False):
            return
        sid = self.current_session_id
        epoch = self._shop_card_menu_epoch
        selection_revision = self._workspace_selection_revision
        text = self.draft_text.toPlainText()
        state_before = self.draft_states.setdefault(sid, {"revision": 0}) if sid else None
        if state_before is not None:
            state_before['revision'] += 1
            state_before['draft'] = text
            state_before['draft_stale'] = False
            context = self._workspace_context
            state_before['draft_binding'] = (context[2] if context is not None and context[0] == sid
                                             and context[1] == epoch else None)
            state_before['status'] = "草稿已手动修改，请核对后复制"
            self.draft_status.setText(state_before['status'])
        revision_before = state_before.get('revision') if state_before is not None else None
        self._pause_for_manual_edit()
        if (self._disposed or sid != self.current_session_id or epoch != self._shop_card_menu_epoch
                or selection_revision != self._workspace_selection_revision
                or self.draft_states.get(sid) is not state_before
                or (state_before is not None and state_before.get('revision') != revision_before)
                or self.draft_text.toPlainText() != text):
            return
        if sid:
            self.draft_status.setText(state_before["status"])
            self._sync_draft_copy_button()
        self._sync_draft_generate_button()

    def copy_draft(self):
        if self._shop_context_blocked():
            return
        sid_before = self.current_session_id
        epoch_before = self._shop_card_menu_epoch
        selection_before = self._workspace_selection_revision
        scope = self._capture_shop_action_scope()
        if scope is None:
            if (not self._disposed and sid_before == self.current_session_id
                    and epoch_before == self._shop_card_menu_epoch
                    and selection_before == self._workspace_selection_revision):
                self.draft_status.setText("店铺页面状态待核验，请重新选择店铺后复制")
            return
        sid = scope[0]
        state = self.draft_states.get(sid)
        if not isinstance(state, dict) or state.get('draft_stale', False):
            return
        if state.get('draft_binding') is None or state['draft_binding'] != scope[5]:
            self.copy_button.setEnabled(False)
            self.draft_status.setText('草稿所属店铺身份已变化或无法核验，请检查并重新编辑或生成')
            return
        revision = state.get('revision')
        text = self.draft_text.toPlainText()
        if not text.strip() or state.get('draft') != text:
            return
        clipboard = QApplication.clipboard()
        if (self._shop_action_scope_current(scope) and self.draft_states.get(sid) is state
                and state.get('revision') == revision and not state.get('draft_stale', False)
                and state.get('draft_binding') == scope[5]
                and state.get('draft') == text and self.draft_text.toPlainText() == text):
            clipboard.setText(text)

    def generate_draft(self):
        if self._shop_context_blocked():
            return
        if self.current_session_id in self._deleting_sessions:
            self.status.setText("本店正在删除，暂不能启动新的草稿任务")
            return
        if not self.current_session_id or not self.source_text.toPlainText().strip():
            return
        self._sync_draft_generate_button()
        if not self.generate_button.isEnabled():
            return
        sid_before = self.current_session_id
        epoch_before = self._shop_card_menu_epoch
        selection_before = self._workspace_selection_revision
        scope = self._capture_shop_action_scope()
        if scope is None or self.draft_states.get(scope[0], {}).get('source_binding') != scope[5]:
            if (not self._disposed and sid_before == self.current_session_id
                    and epoch_before == self._shop_card_menu_epoch
                    and selection_before == self._workspace_selection_revision):
                self.draft_status.setText('店铺信息暂无法核验，请刷新后重新生成')
            return
        if len(self.source_text.toPlainText().strip()) > 12000:
            self.draft_status.setText("上下文超过 12000 字，请只保留本轮客户问题和必要信息")
            return
        self._save_ai_state()
        sid = self.current_session_id
        state = self.draft_states[sid]
        state["revision"] += 1
        revision = state['revision']
        try:
            session = self.registry.get(sid)
        except Exception:
            session = None
        if (self._disposed or self.current_session_id != sid or self.draft_states.get(sid) is not state
                or state.get('revision') != revision or not self._shop_action_scope_current(scope)
                or self._disposed or self.current_session_id != sid or self.draft_states.get(sid) is not state
                or state.get('revision') != revision or state.get('source_binding') != scope[5]):
            return
        if not isinstance(session, dict) or session.get('session_id') != sid:
            self.draft_status.setText("店铺信息暂无法核验，请刷新后重新生成")
            return
        from copy import deepcopy
        binding = deepcopy((self._shop_card_binding(session), session.get('platform_name'), session.get('display_name')))
        worker = ReceptionDraftWorker(session, state["revision"], state["source"], self)
        self.workers.append(worker)
        self.generate_button.setEnabled(False)
        self.draft_status.setText("正在生成草稿…")
        worker.ready.connect(lambda sid, revision, result: self._draft_result_for_binding(sid, revision, binding, result=result))
        worker.failed.connect(lambda sid, revision, reason: self._draft_result_for_binding(sid, revision, binding, reason=reason))
        worker.finished.connect(lambda w=worker: self._draft_finished(w))
        try:
            worker.start()
        except Exception:
            self._draft_failed(sid, revision, '草稿任务未能启动，请稍后重试')
            self._draft_finished(worker)

    def _draft_result_for_binding(self, session_id, revision, binding, *, result=None, reason=None):
        """Accept a worker result only for the same store identity it used."""
        state = self.draft_states.get(session_id, {})
        if self._disposed or state.get('revision') != revision:
            return
        try:
            current = self.registry.get(session_id)
            valid = (isinstance(current, dict) and session_id not in self._deleting_sessions
                     and (self._shop_card_binding(current), current.get('platform_name'),
                          current.get('display_name')) == binding)
        except Exception:
            valid = False
        if self._disposed or self.draft_states.get(session_id) is not state or state.get('revision') != revision:
            return
        if not valid:
            state['draft_stale'] = True
            state['status'] = '店铺身份已变化或无法核验，请核对店铺后重新生成草稿'
            if session_id == self.current_session_id:
                self.draft_status.setText(state['status'])
                self.copy_button.setEnabled(False)
            return
        if reason is not None:
            self._draft_failed(session_id, revision, reason)
        else:
            state['draft_binding'] = binding[0]
            self._draft_ready(session_id, revision, result)

    def _draft_ready(self, session_id, revision, result):
        state = self.draft_states.get(session_id, {})
        if state.get("revision") != revision:
            return
        state.update(draft=result["text"], status=result.get("jev_summary") or "草稿已生成，请核对后复制", draft_stale=False)
        if session_id == self.current_session_id:
            with QSignalBlocker(self.draft_text):
                self.draft_text.setPlainText(state["draft"])
            self.draft_status.setText(state["status"])
            self._sync_draft_copy_button()

    def _draft_failed(self, session_id, revision, reason):
        state = self.draft_states.get(session_id, {})
        if state.get("revision") == revision:
            state["status"] = reason
            if session_id == self.current_session_id:
                self.draft_status.setText(reason)

    def _draft_finished(self, worker):
        if worker in self.workers:
            self.workers.remove(worker)
        self._sync_draft_generate_button()
        worker.deleteLater()

    def dispose(self):
        # A nested Qt loop in the close sequence must not start new avatar work.
        # Keep a depth so a re-entrant or failed close restores the prior state.
        self._manager_avatar_close_depth = getattr(self, '_manager_avatar_close_depth', 0) + 1
        try:
            self._cancel_pilot_once()
            self._fleet_start_timer.stop()
            self._idle_prewarm_timer.stop()
            self._refresh_timer.stop()
            self._refresh_pending = False
            self.shop_tools_menu.hide()
            if self._resources_disposed:
                return True
            if self.fleet is not None:
                # Closing the window is not the operator turning shops off: do not
                # persist auto_reply_enabled=False for every store on dispose.
                self.fleet.pause(explicit=False)
        finally:
            self._manager_avatar_close_depth -= 1
        self._disposed = True
        self._clear_manager_avatar_state()
        if self.status_reporter is not None:
            self.status_reporter.poll("closing")
        self.identity_timer.stop()
        self._identity_pending.clear()
        probe = getattr(self, 'douyin_avatar_probe', None)
        if probe is not None:
            try:
                probe.dispose()
            except Exception:
                pass
        getattr(self, '_douyin_avatar_bindings', {}).clear()
        getattr(self, '_douyin_page_avatars', {}).clear()
        if self.pdd_avatars is not None:
            self.pdd_avatars.dispose()
        self._pdd_avatar_bindings.clear()
        self._pdd_page_avatars.clear()
        if self.shop_labels is not None:
            self.shop_labels.dispose()
        if self.shop_login is not None and self.shop_login.dispose() is not True:
            self.status.setText("扫码核验正在退出，保留页面等待完成")
            return False
        if self.fleet is not None and self.fleet.dispose() is not True:
            self.status.setText("多店接待仍在退出，保留账号与页面等待清理")
            return False
        if self.cache_observer:
            self.cache_observer.dispose()
        if self.store_runtime is not None:
            self.store_runtime.dispose()
        if self.store_focus is not None:
            self.store_focus.dispose()
        if self.store_source is not None and self.store_source.dispose() is not True:
            self.status.setText("正在退出全店消息监听，页面和登录资料保持占用")
            return False
        if self.auto_controller:
            self.auto_controller.dispose()
        for worker in list(self.workers):
            request_stop = getattr(worker, "request_stop", None)
            if callable(request_stop):
                request_stop()
        deadline = time.monotonic() + 2.0
        for worker in list(self.workers):
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            if worker.isRunning() and (not remaining_ms or not worker.wait(remaining_ms)):
                self.status.setText("后台请求仍在退出，页面和登录资料保持占用，请稍候关闭")
                return False
        for browser in self.browsers.values():
            browser.dispose()
        self.browsers.clear()
        self._resources_disposed = True
        if self.status_reporter is not None:
            self.status_reporter.stop()
        if self._host_lock is not None:
            self._host_lock.unlock()
            self._host_lock = None
        return True

    def closeEvent(self, event):
        if not self._confirm_embedded_setup_close():
            event.ignore()
            return
        self.pause_native_auto()
        if any(worker.isRunning() for worker in self.workers):
            event.ignore()
            return
        if not self.dispose():
            event.ignore()


class _ShopElidedLabel(QLabel):
    """Single-line card text with full accessible and hover content."""
    def __init__(self, text, parent=None, *, display_text=None):
        super().__init__(parent)
        self.full_text = str(text)
        self.display_text = self.full_text if display_text is None else str(display_text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setToolTip(_literal_tooltip(self.full_text) if any(c in self.full_text for c in '<>&')
                        else self.full_text)
        self.setAccessibleName(self.full_text)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(self.display_text)

    def _refresh_elided_text(self):
        self.setText(self.fontMetrics().elidedText(
            self.display_text, Qt.TextElideMode.ElideRight, max(0, self.contentsRect().width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_elided_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "full_text"):
            self._refresh_elided_text()


class _ShopClueLabel(_ShopElidedLabel):
    """Keep the clue count legible when the shop card is narrow."""
    def __init__(self, text, compact_text):
        self.compact_text = compact_text
        super().__init__(text)

    def _refresh_elided_text(self):
        available = max(0, self.contentsRect().width())
        shown = self.display_text
        if self.fontMetrics().horizontalAdvance(shown) > available:
            shown = self.compact_text
        self.setText(self.fontMetrics().elidedText(shown, Qt.TextElideMode.ElideRight, available))


class ToggleSwitch(QPushButton):
    """标准开关：绿色/灰色背景 + 白色圆形滑块。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(38, 20)
        self.setStyleSheet("QPushButton { min-width:38px; max-width:38px; min-height:20px; max-height:20px; padding:0; border:0; }")
        self.setText("")

    def paintEvent(self, event):
        from PyQt6.QtGui import QPainter, QColor, QBrush, QPen
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # 背景
        bg_color = QColor("#22c55e") if self.isChecked() else QColor("#c8d2e0")
        painter.setBrush(QBrush(bg_color))
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        painter.drawRoundedRect(0, 0, 38, 20, 10, 10)
        # The reference card places the AI marker inside the status switch.
        # Its accessibility text remains supplied by the owning shop card.
        font = QFont(painter.font())
        font.setPixelSize(9)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(QRect(1 if self.isChecked() else 19, 0, 18, 20),
                         Qt.AlignmentFlag.AlignCenter, "?" if self.property("aiPreferenceUnknown") else "AI")
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        # 白色滑块
        slider_x = 20 if self.isChecked() else 1
        painter.setBrush(QBrush(QColor("white")))
        painter.drawEllipse(slider_x, 1, 18, 18)
        painter.end()


def _rounded_pixmap(source, size, radius=10, *, device_pixel_ratio=1.0):
    """1:1 with OneDesk: 店铺头像是圆角方形（44×44，圆角约 10）。"""
    if source is None or source.isNull():
        return None
    try:
        from PyQt6.QtGui import QPainterPath
        from PyQt6.QtCore import QRectF
        ratio = float(device_pixel_ratio)
        if not 0 < ratio <= 8:
            ratio = 1.0
        physical_size = max(1, round(size * ratio))
        # Treat source dimensions as image pixels even when the input has a
        # device pixel ratio, then crop the expanded image about its centre.
        pixels = source.copy()
        pixels.setDevicePixelRatio(1.0)
        scaled = pixels.scaled(physical_size, physical_size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
        target = QPixmap(physical_size, physical_size)
        target.fill(Qt.GlobalColor.transparent)
        painter = QPainter(target)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, physical_size, physical_size), radius * ratio, radius * ratio)
        painter.setClipPath(path)
        painter.drawPixmap((physical_size - scaled.width()) // 2,
                           (physical_size - scaled.height()) // 2, scaled)
        painter.end()
        target.setDevicePixelRatio(ratio)
        return target
    except Exception:
        return None


# 平台图标：优先用真实的平台图片，缺失时按品牌色画圆角块
_PLATFORM_ICON_FILES = {
    "pinduoduo": "platform_pinduoduo.png",
    "douyin": "platform_douyin.png",
    "taobao": "platform_taobao.png",
    "tmall": "platform_tmall.png",
    "jd": "platform_jd.png",
    "xiaohongshu": "platform_xhs.png",
    "weidian": "platform_weidian.png",
    "kuaishou": "platform_kuaishou.png",
    "weixin_store": "platform_weixin_store.png",
    "youzan": "platform_youzan.png",
}
_PLATFORM_COLORS = {
    "pinduoduo": "#E84C55",
    "douyin": "#26304B",
    "taobao": "#FF5000",
    "tmall": "#FF0036",
    "jd": "#E1251B",
    "xiaohongshu": "#FF2442",
    "weidian": "#12B7A6",
    "kuaishou": "#FF4A26",
    "weixin_store": "#07C160",
    "youzan": "#FF9F00",
}
_PLATFORM_ICON_CACHE = {}

_ADD_SHOP_REFERENCE_ICONS = {
    "douyin": "douyin", "pinduoduo": "pinduoduo", "kuaishou": "kuaishou",
    "weixin_store": "weixin", "taobao": "taobao", "tmall": "tianmao",
    "xiaohongshu": "xhs",
}


def _reference_platform_icon(platform, fallback):
    """Use bundled reference artwork for platform glyphs when decodable."""
    name = _ADD_SHOP_REFERENCE_ICONS.get(platform)
    if name:
        try:
            from utils.runtime_path import get_resource_path
            image = QPixmap(str(get_resource_path(f"resources/onedesk_ref/images_{name}.png")))
            if not image.isNull():
                return QIcon(image)
        except Exception:
            pass
    return fallback()


def platform_icon(platform, name=""):
    """平台图片图标（带缓存）；没有图片时退回品牌色圆角块 + 首字。"""
    if platform in _PLATFORM_ICON_CACHE:
        return _PLATFORM_ICON_CACHE[platform]
    from pathlib import Path
    icon_file = _PLATFORM_ICON_FILES.get(platform)
    if icon_file:
        path = Path(__file__).resolve().parents[1] / "icon" / icon_file
        if path.exists():
            icon = QIcon(str(path))
            _PLATFORM_ICON_CACHE[platform] = icon
            return icon
    pixmap = QPixmap(96, 96)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(_PLATFORM_COLORS.get(platform, "#4E6EFF")))
    painter.drawRoundedRect(0, 0, 96, 96, 22, 22)
    label = (name or platform or "?")[:1]
    font = QFont(painter.font())
    font.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei UI", "SimHei"])
    font.setPixelSize(44)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#FFFFFF"))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, label)
    painter.end()
    icon = QIcon(pixmap)
    _PLATFORM_ICON_CACHE[platform] = icon
    return icon


_AUTO_REPLY_PLATFORMS = None


def auto_reply_platforms():
    """Return reader-configured platforms; configuration alone is not readiness.

    A failed import is not cached or converted into assumed support. Callers
    presenting a status should use _auto_reply_platform_support instead.
    """
    global _AUTO_REPLY_PLATFORMS
    if _AUTO_REPLY_PLATFORMS is None:
        import os
        from ui.reception_store_source import _READER_FILES
        if not isinstance(_READER_FILES, dict):
            raise ValueError("消息接收路径配置不可核验")
        for key, value in _READER_FILES.items():
            if not isinstance(key, str) or not key.strip() or not isinstance(value, (str, os.PathLike)):
                raise ValueError("消息接收路径配置不可核验")
            path = os.fspath(value)
            if not isinstance(path, str) or not path.strip() or path.strip() == "." or "\0" in path:
                raise ValueError("消息接收路径配置不可核验")
        # 2026-11-18 P0 泛化：能力聚合两个来源——内嵌路线（ingress reader
        # JS 文件表 _READER_FILES）与托管路线（core.reception_qianniu_host
        # 的 HOSTED_AUTO_REPLY_PLATFORMS，模块存在才计入）。托管模块未落地
        # 时 ImportError 按空集处理（诚实：无该来源，不假定为支持）。
        platforms = set(_READER_FILES)
        try:
            from core.reception_qianniu_host import HOSTED_AUTO_REPLY_PLATFORMS
        except ImportError:
            HOSTED_AUTO_REPLY_PLATFORMS = ()
        if isinstance(HOSTED_AUTO_REPLY_PLATFORMS, (set, frozenset, tuple, list)):
            platforms |= {str(key) for key in HOSTED_AUTO_REPLY_PLATFORMS
                          if isinstance(key, str) and key.strip()}
        _AUTO_REPLY_PLATFORMS = platforms
    return _AUTO_REPLY_PLATFORMS


# 2026-11-18 接入中平台：reader 编写期临时放开为「接入待核验」（可点，
# 可添加店铺并登录 Web 工作台供 DOM 实测）——按钮可点不等于自动回复
# 可用（fleet 预检仍会如实拒绝直到 reader 注册进 _READER_FILES）。reader
# 交付后从本集合移除，状态自动转为已配置（kuaishou 快语已于 2026-11-18
# 完成接入并真机验证）。淘宝/天猫经用户决策延后（聊天页为千牛桌面本地
# 资源，内嵌 WebEngine 无页可开；千牛 webui 注入机制已留档待后续实验）。
# 2026-11-18 微信小店完成接入并真机验证（store.weixin.qq.com/shop/kf）。
# 2026-11-20 小红书完成接入并真机验证（千帆客服工作台 Electron 客户端
# walle.xiaohongshu.com/cstools，reader 已注册进 _READER_FILES，注入通道为
# CDP 而非 QtWebEngine）。至此接入中集合为空。
_ONBOARDING_PLATFORMS = frozenset()


def _auto_reply_platform_support(platform):
    """True/False for known reader configuration; None when unavailable."""
    if platform in _ONBOARDING_PLATFORMS:
        return None
    try:
        return platform in auto_reply_platforms()
    except Exception:
        return None


class _PlatformCard(QFrame):
    """平台卡片：显示接收路径配置，状态不等同于自动接待已就绪。"""

    clicked = pyqtSignal(str)
    double_clicked = pyqtSignal(str)

    def __init__(self, key, spec):
        super().__init__()
        self.key = key
        self.setObjectName("platformPickCard")
        self.setProperty("selected", "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumSize(92, 88)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"{spec.get('name', key)}\n{spec.get('entry_url', '')}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 8, 4, 6)
        layout.setSpacing(3)
        icon = QLabel(self)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setPixmap(platform_icon(key, spec.get("name", "")).pixmap(QSize(36, 36)))
        layout.addWidget(icon)
        name = QLabel(spec.get("name", key), self)
        name.setObjectName("platformPickName")
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(name)
        supported = _auto_reply_platform_support(key)
        badge = QLabel("已配置接入路径" if supported is True else
                       "路径未配置" if supported is False else "接入待核验", self)
        badge.setAccessibleName(badge.text())
        badge.setToolTip("接收路径配置不代表登录或自动接待已就绪。" if supported is True else
                         "当前未配置消息接收路径。" if supported is False else "接入能力暂无法核验，请稍后重试。")
        badge.setObjectName("platformPickBadge" if supported is True else "platformPickBadgeMuted")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(badge)

    def set_selected(self, selected):
        if (self.property("selected") == "true") == bool(selected):
            return
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.double_clicked.emit(self.key)
        super().mouseDoubleClickEvent(event)


class _PlatformPicker(QWidget):
    """添加店铺用的平台选择：平台图标卡片网格，单选中。"""

    valueChanged = pyqtSignal(str)
    accepted = pyqtSignal(str)

    def __init__(self, definitions, current=None, parent=None, columns=3):
        super().__init__(parent)
        self._current = ""
        self._cards = {}
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        for index, (key, spec) in enumerate(definitions.items()):
            card = _PlatformCard(key, spec)
            card.clicked.connect(self.select)
            card.double_clicked.connect(self._finish)
            grid.addWidget(card, index // columns, index % columns)
            self._cards[key] = card
        for column in range(columns):
            grid.setColumnStretch(column, 1)
        fallback = next(iter(definitions), "")
        self.select(current if current in self._cards else fallback)

    def _finish(self, key):
        self.select(key)
        self.accepted.emit(key)

    def select(self, key):
        if not key or key not in self._cards:
            return
        self._current = key
        for candidate, card in self._cards.items():
            card.set_selected(candidate == key)
        self.valueChanged.emit(key)

    def platform(self):
        return self._current


def _text_avatar_pixmap(text, size=44, radius=10, bg="#EAF0FF", fg="#3B6CFF", *, device_pixel_ratio=1.0):
    """店铺没上传 logo 时按平台自己的做法生成文字头像（取前两个字）。"""
    label = "".join(ch for ch in str(text).strip() if not ch.isspace())[:2]
    if not label:
        return None
    try:
        ratio = float(device_pixel_ratio)
        if not 0 < ratio <= 8:
            ratio = 1.0
        physical_size = max(1, round(size * ratio))
        target = QPixmap(physical_size, physical_size)
        target.setDevicePixelRatio(ratio)
        target.fill(Qt.GlobalColor.transparent)
        painter = QPainter(target)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(0, 0, size, size, radius, radius)
        font = QFont(painter.font())
        # 显式给出中文字体族，避免在某些环境退化成方块
        font.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei UI", "SimHei",
                          "PingFang SC", "Noto Sans CJK SC", font.family()])
        font.setPixelSize(max(12, int(size * 0.34)))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(fg))
        painter.drawText(QRect(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, label)
        painter.end()
        return target
    except Exception:
        return None


class _ShopAvatarLabel(QLabel):
    """Render the same identity-bound image at the screen's pixel density."""

    def __init__(self, icon, name, avatar_pixmap, parent=None):
        super().__init__(parent)
        self.setObjectName("shop-card-avatar")
        self.setFixedSize(44, 44)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._avatar_source = avatar_pixmap
        self._avatar_name = name
        self._avatar_icon = icon
        self._rendered_ratio = None
        self._render_avatar()

    def set_avatar_source(self, pixmap):
        old = self._avatar_source
        if old is None and pixmap is None:
            return
        if old is not None and pixmap is not None and old.cacheKey() == pixmap.cacheKey():
            return
        self._avatar_source = pixmap
        self._rendered_ratio = None
        self._render_avatar()

    def _render_avatar(self):
        ratio = self.devicePixelRatioF()
        if ratio == self._rendered_ratio:
            return
        avatar = _rounded_pixmap(self._avatar_source, 44, device_pixel_ratio=ratio)
        self.setAccessibleName("店铺头像" if avatar is not None else "店铺头像占位")
        if avatar is None:
            avatar = _text_avatar_pixmap(self._avatar_name, 44, device_pixel_ratio=ratio)
        if avatar is None:
            # Request a physically detailed icon before clipping it.
            avatar = _rounded_pixmap(self._avatar_icon.pixmap(QSize(44, 44), ratio), 44,
                                     device_pixel_ratio=ratio)
        if avatar is not None:
            self.setPixmap(avatar)
        else:
            self.clear()
        self._rendered_ratio = ratio

    def event(self, event):
        result = super().event(event)
        # The initial card can be created before it is attached to a window.
        # Re-render when shown or moved to a screen with a different DPR.
        if (event.type() in (QEvent.Type.Show, QEvent.Type.ParentChange,
                             QEvent.Type.DevicePixelRatioChange)
                and hasattr(self, "_rendered_ratio")):
            self._render_avatar()
        return result


class _PendingRowFrame(QFrame):
    """可点击的待人工行。

    PyQt 的 C++ 虚函数分派（mousePressEvent 等事件处理器）只查找类层级
    方法，向实例赋值普通函数不会被 Qt 事件分发调用——点击直达必须通过
    子类重写实现。
    """

    def __init__(self, parent=None, sid=None, on_jump=None, guard=None, on_rejected=None):
        super().__init__(parent)
        self._sid = sid
        self._on_jump = on_jump
        self._guard = guard
        self._on_rejected = on_rejected

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled() and self._sid and callable(self._on_jump):
            try:
                valid = self._guard is None or self._guard() is True
            except Exception:
                valid = False
            if valid:
                self._on_jump(self._sid)
            elif callable(self._on_rejected):
                self._on_rejected()
        super().mousePressEvent(event)


_REVIEW_REASON_LABELS = {
    'delivery_unverified': '发送待核验',
    'target_unverified': '会话待核验',
    'focus_timeout': '发送前会话定位超时',
    'verified_not_sent': '已核实未发送',
    'duplicate_message': '去重拦截待核对',
    'processing_incomplete': '处理未完成',
    'manual_review': '人工确认',
    'consultation_review': '咨询卡复核',
    'order_confirmation_review': '订单确认卡复核',
    'silent_recommendation_review': '平台限制回复',
    'reason_unverified': '原因待核验',
}


class _HumanAlertModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.generation = 0
        self._index_revision = 0

    def replace(self, rows, generation):
        self.beginResetModel()
        self.rows = rows
        self.generation = generation
        self._index_revision += 1
        self.endResetModel()

    def update_waits(self, rows):
        self.rows = rows
        if rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, 0),
                                  [Qt.ItemDataRole.DisplayRole])

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def index(self, row, column, parent=QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        return self.createIndex(row, column, self._index_revision)

    def _has_current_index(self, index):
        return (index.isValid() and index.model() is self and index.internalId() == self._index_revision
                and 0 <= index.row() < len(self.rows))

    @staticmethod
    def _review_send_label(row):
        return {
            "SENT": "记录为已发送",
            "SENT_UNVERIFIED": "发送结果待核验",
            "ANSWER_PRESENT": "平台已有回复",
        }.get(row.get("send_status"), "发送状态未知")

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not self._has_current_index(index):
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return (self.generation, index.row())
        if role == Qt.ItemDataRole.SizeHintRole:
            return QSize(300, 48)
        if role == Qt.ItemDataRole.DecorationRole:
            if row.get("_answered"):
                return None
            # 会话（case/线索）显示红色圆点提示；按会话待复核（_risk_review）
            # 是「已自动回复待复核」，非待核验线索，不显示红点。
            actionable = (bool(row.get("_case_key"))
                          or (row.get('_status_only') is not True and '_review_count' not in row
                              and not row.get("_risk_review")))
            if actionable and row.get('_stale') is not True:
                from PyQt6.QtGui import QPixmap, QPainter, QColor, QIcon
                pm = QPixmap(8, 8)
                pm.fill(Qt.GlobalColor.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.setBrush(QColor("#FF4D4F"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(0, 0, 8, 8)
                p.end()
                return QIcon(pm)
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            if row.get("_answered"):
                suffix = f" · {row['_answer_note']}" if row["_answer_note"] else ""
                platform = {"douyin": "抖音", "pinduoduo": "拼多多"}.get(row["platform"], "平台待核验")
                return f"{platform} · {row['shop']} · 会话尾号 {row['conversation_id'][-5:]}\n{row['headline']}{suffix}"
            if row.get("_risk_review"):
                buyer = str(row.get("customer_uid") or "")
                buyer_mask = (buyer[0] + "***" + buyer[-1]) if len(buyer) >= 3 else (
                    buyer[0] + "***" if len(buyer) >= 1 else "买家")
                sent_at = row.get("sent_at")
                if isinstance(sent_at, (int, float)) and sent_at > 0:
                    from datetime import datetime as _dt
                    when = _dt.fromtimestamp(sent_at).strftime("%H:%M")
                else:
                    wait = row.get('wait') or 0
                    when = '刚刚' if wait < 60 else f"{wait // 60} 分钟前"
                platform = {"douyin": "抖音", "pinduoduo": "拼多多"}.get(row.get("platform"), "平台待核验")
                shop = row.get("shop") or "未命名店铺"
                return f"{platform} · {shop} · {buyer_mask} · {when}\n{self._review_send_label(row)} · {row.get('headline') or ''}"
            if '_review_count' in row:
                login = " · 登录待核验" if row.get('_stale') is True else ""
                detail = ' · '.join(row.get('_review_reasons', ('原因待核验',)))
                return f"【人工复核】{row['shop']} · {row['_review_count']} 条{login}\n{detail}"
            if row.get("_case_key"):
                suffix = " · 待登录" if row.get("_stale") else ""
                return f"【待跟进】{row['shop']} · 会话尾号 {row['conversation_id'][-5:]}{suffix}\n{row['headline']}"
            if row.get('_status_only') is True:
                return f"【状态】店铺记录：{row.get('shop') or '未命名店铺'}\n{row.get('headline') or '状态待核验'}"
            wait = row.get('wait') or 0
            when = '刚发现' if wait < 60 else f'{wait // 60} 分钟前发现'
            tip = str(row.get('headline') or '')
            if row.get('_stale') is True:
                tip = '上次发现（' + str(row.get('_reason') or '当前状态待核验') + '）：' + tip
            return f"【待核验】{row.get('shop') or ''} · {when}\n{tip}"
        if role == Qt.ItemDataRole.ToolTipRole:
            if row.get("_risk_review"):
                return _literal_tooltip(f"{self._review_send_label(row)} · {row.get('shop') or '未命名店铺'}。{row.get('headline') or ''}。等待人工二次复核。")
            if row.get("_answered"):
                detail = row["_answer_note"] or "打开原会话核对平台答复"
                return _literal_tooltip(f"{row['shop']} · {row['headline']}。{detail}。")
            if row.get("_case_key"):
                return _literal_tooltip("待跟进 · " + row["headline"] + "。重新登录后可打开。" if row.get("_stale") else "待跟进 · " + row["headline"] + "。点击进入原买家会话，平台确认人工回复后会保存。")
            if '_review_count' in row:
                detail = '、'.join(row.get('_review_reasons', ('原因待核验',)))
                next_action = ('店铺登录待核验，请先核对店铺身份。' if row.get('_stale') is True
                               else '点击进入店铺，核对平台会话和发送记录。')
                if row.get('_review_focus_timeout') is True and row.get('_stale') is not True:
                    next_action += '定位超时的会话，请在平台「待回复」列表中查找。'
                return _literal_tooltip(f"人工复核 · {row['shop']} {row['_review_count']} 条。{detail}。{next_action}")
            if row.get('_status_only') is True:
                return '状态 · 店铺记录的扫描状态待核验，请在店铺接待页检查；此项不代表具体客户。'
            return ('待核验 · 上次观察结果，当前状态待核验；请核对店铺接待页。' if row.get('_stale') is True else
                    _literal_tooltip(f"待核验 · 点击进入「{row.get('shop')}」接待页，再手动定位会话；会话标识仅为前缀。"))
        return None

    def flags(self, index):
        if not self._has_current_index(index):
            return Qt.ItemFlag.NoItemFlags
        row = self.rows[index.row()]
        if row.get('_stale') is True or row.get('_status_only') is True:
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


class _HumanAlertList(QListView):
    keyboardActivated = pyqtSignal(object)

    def item(self, row):
        return self.model().index(row, 0)

    def count(self):
        return self.model().rowCount()

    def setCurrentItem(self, item):
        self.setCurrentIndex(item)

    def scrollToItem(self, item):
        self.scrollTo(item)

    def visualItemRect(self, item):
        return self.visualRect(item)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            item = self.currentIndex()
            modifiers = event.modifiers()
            allowed = (modifiers == Qt.KeyboardModifier.NoModifier or
                       (event.key() == Qt.Key.Key_Enter and modifiers == Qt.KeyboardModifier.KeypadModifier))
            if (allowed and not event.isAutoRepeat() and item.isValid()
                    and bool(item.flags() & Qt.ItemFlag.ItemIsEnabled)):
                self.keyboardActivated.emit(item)
            event.accept()
            return
        super().keyPressEvent(event)


class _HumanInterventionPopup(QFrame):
    """OneDesk 风格人工介入提示弹窗：右下角胶囊 + 可展开会话列表。

    当系统检测到无法自动回复的会话（卡片/图片/平台通知等无候选形态，
    由 pending 扫描的看门狗行承载）时自动弹出；每行展示店铺来源、提示
    内容与等待时长，可核验线索点击后打开店铺接待页，仍需人工定位客户。
    无当前或历史线索且没有待核验状态时隐藏，隐藏不代表平台已全部回复；
    窗口为无框 Tool 窗，置顶但不抢焦点（WA_ShowWithoutActivating）。
    """

    def __init__(self, parent=None, on_jump=None, is_current=None, *, on_answer=None, on_review=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._on_jump = on_jump
        self._on_answer = on_answer
        self._on_review = on_review
        self._is_current = is_current
        self._rows = []
        self._risk_conversations = []
        self._answered_rows = []
        self._answered_unknown = False
        self._review_stores = []
        self._review_unknown = False
        self._unknown_stores = []
        self._unknown_count = 0
        self._generation = 0
        self._expanded = False
        self._opened_from_settings = False
        self._anchor = None
        self._anchor_handle = None
        self._anchor_screen = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setStyleSheet("QFrame{background:#FFFFFF;border:none;border-radius:10px;}")
        self.setFixedWidth(340)  # 固定宽度，收起/展开尺寸一致
        # 蓝色标题栏（OneDesk「AI智能辅助」样式）
        header = QFrame(self)
        header.setStyleSheet("background:#3D7EFF;border:none;border-top-left-radius:10px;border-top-right-radius:10px;")
        h = QHBoxLayout(header)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(8)
        self._title = QLabel("AI智能辅助")
        self._title.setStyleSheet("color:#FFFFFF;font-weight:700;font-size:14px;background:none;border:none;")
        h.addWidget(self._title)
        self._count_badge = QLabel("0")
        self._count_badge.setStyleSheet("background:#FF4D4F;color:#FFFFFF;border-radius:10px;"
                                        "font-size:12px;font-weight:600;padding:0 4px;")
        self._count_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._count_badge.setMinimumWidth(20)
        self._count_badge.setFixedHeight(20)
        h.addWidget(self._count_badge)
        h.addStretch(1)
        btn_style = ("QPushButton{color:#FFFFFF;background:rgba(255,255,255,0.18);"
                     "border:none;border-radius:14px;"
                     "font-size:12px;padding:3px 12px;}"
                     "QPushButton:hover{background:rgba(255,255,255,0.32);}")
        self._toggle = QPushButton("收起")
        self._toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle.setStyleSheet(btn_style)
        self._toggle.clicked.connect(self._toggle_rows)
        h.addWidget(self._toggle)
        self._clear = QPushButton("清除巡查线索")
        self._clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear.setStyleSheet(btn_style)
        self._clear.setToolTip("清除当前筛选下的巡查线索。待人工跟进和发送复核继续显示。")
        self._clear.setEnabled(False)
        self._clear.clicked.connect(self._clear_rows)
        h.addWidget(self._clear)
        outer.addWidget(header)
        # 副标题行：保留「待核验线索 N / 人工复核 N」语义
        sub = QFrame(self)
        sub.setStyleSheet("background:#FFFFFF;border:none;")
        s = QVBoxLayout(sub)
        s.setContentsMargins(12, 6, 12, 6)
        s.setSpacing(3)
        self._badge = QLabel("待核验线索 0")
        self._badge.setStyleSheet("color:#D4380D;font-weight:600;font-size:13px;background:none;border:none;")
        s.addWidget(self._badge)
        self._review_badge = QLabel()
        self._review_badge.setStyleSheet("color:#D4380D;font-weight:600;font-size:13px;background:none;border:none;")
        self._review_badge.setToolTip("已绑定店铺的历史人工复核，请核对相关会话和发送状态。")
        self._review_badge.setAccessibleDescription(self._review_badge.toolTip())
        self._review_badge.hide()
        s.addWidget(self._review_badge)
        self._subtitle = sub
        outer.addWidget(sub)
        self._list_tabs = QTabBar(self)
        self._list_tabs.setAccessibleName("提醒类别")
        self._list_tabs.setUsesScrollButtons(False)
        self._list_tabs.setStyleSheet(
            "QTabBar::tab{background:#F2F3F5;color:#4E5969;padding:7px 12px;}"
            "QTabBar::tab:selected{background:#E8F1FF;color:#165DFF;font-weight:600;}"
        )
        self._list_tabs.addTab("当前提醒")
        self._list_tabs.addTab("平台已有答复")
        self._list_tabs.currentChanged.connect(self._select_list)
        outer.addWidget(self._list_tabs)
        # 平台筛选标签
        self._filters = QFrame(self)
        self._filters.setStyleSheet("background:#FFFFFF;border:none;")
        fl = QGridLayout(self._filters)
        fl.setContentsMargins(12, 4, 12, 6)
        fl.setHorizontalSpacing(6)
        fl.setVerticalSpacing(4)
        self._filter_buttons = {}
        self._active_filter = None
        self._dismissed = set()
        filter_off = ("QPushButton{color:#4E5969;background:#F2F3F5;border:none;"
                      "border-radius:14px;font-size:12px;padding:3px 12px;}"
                      "QPushButton:hover{color:#1D2129;}")
        filter_on = ("QPushButton{color:#FFFFFF;background:#3D7EFF;border:none;"
                     "border-radius:14px;font-size:12px;padding:3px 12px;}")
        self._filter_style_off = filter_off
        self._filter_style_on = filter_on
        platforms = (("全部", None), ("拼多多", "pinduoduo"), ("抖店", "douyin"),
                     ("微信", "weixin_store"), ("快手", "kuaishou"), ("小红书", "xiaohongshu"))
        for index, (label, key) in enumerate(platforms):
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(filter_on if key is None else filter_off)
            btn.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            self._filter_buttons[key] = btn
            fl.addWidget(btn, index // 3, index % 3)
        for column in range(3):
            fl.setColumnStretch(column, 1)
        outer.addWidget(self._filters)
        self._scope_note = QLabel(self)
        self._scope_note.setTextFormat(Qt.TextFormat.PlainText)
        self._scope_note.setWordWrap(True)
        self._scope_note.setStyleSheet("color:#86909C;font-size:11px;padding:0 12px 6px;background:none;border:none;")
        outer.addWidget(self._scope_note)
        self._answer_status = QLabel(self)
        self._answer_status.setTextFormat(Qt.TextFormat.PlainText)
        self._answer_status.setWordWrap(True)
        self._answer_status.setStyleSheet("color:#4E5969;padding:0 12px 6px;")
        self._answer_status.hide()
        outer.addWidget(self._answer_status)
        from PyQt6.QtWidgets import QLineEdit
        self._staff_question = QLineEdit(self)
        self._staff_question.setMaxLength(500)
        self._staff_question.setPlaceholderText("可填图片或视频里的问题，填“仅测试”可跳过学习")
        self._staff_question.setAccessibleName(self._staff_question.placeholderText())
        self._staff_question.editingFinished.connect(self._save_staff_question)
        self._staff_question.hide()
        self._staff_case, self._save_description = None, None
        self._staff_question_drafts: dict[str, str] = {}
        outer.addWidget(self._staff_question)
        self._scroll = _HumanAlertList(self)
        self._scroll.setAccessibleDescription("用方向键选择记录，按回车打开。")
        self._model = _HumanAlertModel(self._scroll)
        self._scroll.setModel(self._model)
        self._scroll.setUniformItemSizes(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet('QListView{border:none;background:transparent;font-size:12px;color:#4E5969;} QListView::item{padding:5px 6px;border-bottom:1px solid #f0f1f3;} QListView::item:selected{background:#EEF3FF;color:#1D2129;}')
        self._scroll.clicked.connect(self._activate_item)
        self._scroll.keyboardActivated.connect(self._activate_item)
        outer.addWidget(self._scroll)
        self._empty = QLabel()
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        self._empty.setStyleSheet("color:#86909C;font-size:13px;background:none;border:none;padding:24px 0;")
        self._empty.hide()
        outer.addWidget(self._empty)
        self.hide()
        # 2026-11-18 用户需求：提示条支持鼠标长按拖拽移动（在标题行按住
        # 拖动即可）。拖拽产生的偏移记入 _manual_offset，reposition（跟随
        # 父窗口）时保持该相对偏移，父窗口移动后浮层仍贴在用户放的位置。
        self._drag_offset = None
        self._manual_offset = QPoint(0, 0)
        self._last_anchor_pos = None
        self._drag_header = header
        header.installEventFilter(self)
        header.setCursor(Qt.CursorShape.SizeAllCursor)
        if parent is not None:
            parent.installEventFilter(self)
        self._bind_anchor()

    def _bind_anchor(self):
        """Track the actual top-level window, even if reception is reparented."""
        parent = self.parentWidget()
        try:
            anchor = parent.window() if parent is not None else None
            if anchor is not self._anchor:
                if self._anchor is not None and self._anchor is not parent:
                    try:
                        self._anchor.removeEventFilter(self)
                    except RuntimeError:
                        pass
                self._anchor = anchor
                if anchor is not None and anchor is not parent:
                    anchor.installEventFilter(self)
            handle = anchor.windowHandle() if anchor is not None else None
            if handle is not self._anchor_handle:
                if self._anchor_handle is not None:
                    try:
                        self._anchor_handle.screenChanged.disconnect(self._anchor_screen_changed)
                    except (TypeError, RuntimeError):
                        pass
                    try:
                        self._anchor_handle.xChanged.disconnect(self._anchor_position_changed)
                        self._anchor_handle.yChanged.disconnect(self._anchor_position_changed)
                    except (TypeError, RuntimeError):
                        pass
                self._anchor_handle = handle
                if handle is not None:
                    handle.screenChanged.connect(self._anchor_screen_changed)
                    # windows 原生窗口的 Move 不经 QWidget 事件过滤器派发
                    # （WM_WINDOWPOSCHANGED 由 QWindow 内部消化），必须监听
                    # windowHandle 的 x/yChanged 才能在所有平台跟随。
                    handle.xChanged.connect(self._anchor_position_changed)
                    handle.yChanged.connect(self._anchor_position_changed)
            self._watch_screen(anchor.screen() if anchor is not None else None)
        except RuntimeError:
            # The parent may be disappearing while an event is delivered.
            return

    def _watch_screen(self, screen):
        if screen is self._anchor_screen:
            return
        if self._anchor_screen is not None:
            for signal in ('availableGeometryChanged', 'geometryChanged'):
                try:
                    getattr(self._anchor_screen, signal).disconnect(self._anchor_geometry_changed)
                except (TypeError, RuntimeError):
                    pass
        self._anchor_screen = screen
        if screen is not None:
            screen.availableGeometryChanged.connect(self._anchor_geometry_changed)
            screen.geometryChanged.connect(self._anchor_geometry_changed)

    def _anchor_screen_changed(self, screen):
        self._watch_screen(screen)
        self.reposition()

    def _anchor_position_changed(self, _position):
        self.reposition()

    def _anchor_geometry_changed(self, _geometry):
        self.reposition()

    def set_rows(self, rows, unknown_count=0, unknown_stores=(), *, review_stores=(), review_unknown=False,
                 answered_rows=(), risk_conversations=()):
        rows = self._undismissed([dict(row) for row in (rows or [])])
        unknown_stores = self._undismissed([dict(row) for row in (unknown_stores or [])])
        review_stores = self._undismissed([dict(row) for row in review_stores])
        risk_conversations = self._undismissed([dict(row) for row in risk_conversations])
        answered_unknown = answered_rows is None
        answers = ([dict(row, _stale=True, _answer_note="记录待核验") for row in self._answered_rows]
                   if answered_unknown else [dict(row) for row in answered_rows])
        unknown_count = max(0, unknown_count) if type(unknown_count) is int else 1
        review_count = sum(row['_review_count'] for row in review_stores)
        risk_count = len(risk_conversations)
        if review_count or risk_count:
            review_text = f"人工复核 {review_count + risk_count}" + (" · 部分待核验" if review_unknown else "")
        else:
            review_text = "人工复核待核验" if review_unknown else ""
        if (rows == self._rows and unknown_count == self._unknown_count and unknown_stores == self._unknown_stores
                and review_stores == self._review_stores and review_unknown == self._review_unknown
                and answers == self._answered_rows and answered_unknown == self._answered_unknown
                and risk_conversations == self._risk_conversations
                and self._review_badge.text() == review_text):
            return
        # This key is only for retaining the viewport, never for customer
        # navigation or asserting that a truncated conversation ID is unique.
        def anchor_key(row):
            if row.get("_risk_review"):
                return ("risk", row.get("_risk_key"))
            if row.get("_answered"):
                return (row["platform"], row["_case_key"], row["_binding"], row["_identity_epoch"])
            if (type(row.get('sid')) is not str or not row['sid']
                    or type(row.get('_binding')) is not tuple
                    or type(row.get('_identity_epoch')) is not int):
                return None
            if '_review_count' in row:
                return (row['sid'], row['_binding'], row['_identity_epoch'])
            if type(row.get('conversation_id')) is not str or not row['conversation_id']:
                return None
            if row.get("_case_key"):
                return (row["sid"], row["_case_key"], row["_binding"], row["_identity_epoch"])
            return (row['sid'], row['conversation_id'], row.get('headline'),
                    row['_binding'], row['_identity_epoch'])
        old_rows = self._model.rows
        top = self._scroll.indexAt(QPoint(4, 4))
        anchor = anchor_key(old_rows[top.row()]) if top.isValid() and top.row() < len(old_rows) else None
        showing_answers = self._list_tabs.currentIndex() == 1
        display_rows = self._filtered(answers if showing_answers else rows + review_stores + risk_conversations + unknown_stores)
        anchor_row = None
        if anchor is not None:
            old_matches = [i for i, row in enumerate(old_rows) if anchor_key(row) == anchor]
            new_matches = [i for i, row in enumerate(display_rows) if anchor_key(row) == anchor]
            if len(old_matches) == 1 and len(new_matches) == 1:
                anchor_row = new_matches[0]
        # A ticking wait duration changes presentation, not the identity of a
        # clue. Keep an in-progress navigation valid only for that change;
        # adding, removing, reordering or changing any other field retires it.
        def without_wait(items):
            return [{key: value for key, value in row.items() if key != 'wait'} for row in items]
        structural_change = (without_wait(self._rows) != without_wait(rows)
                or without_wait(self._unknown_stores) != without_wait(unknown_stores)
                 or self._review_stores != review_stores or self._review_unknown != review_unknown
                or without_wait(self._risk_conversations) != without_wait(risk_conversations)
                or self._unknown_count != unknown_count)
        if showing_answers:
            structural_change = answers != self._answered_rows or answered_unknown != self._answered_unknown
        if structural_change:
            self._generation += 1
        self._rows = rows
        self._answered_rows = answers
        self._answered_unknown = answered_unknown
        self._review_stores = review_stores
        self._risk_conversations = risk_conversations
        self._review_unknown = review_unknown
        self._unknown_stores = unknown_stores
        self._unknown_count = unknown_count
        answer_title = "平台已有答复"
        if answers and not answered_unknown:
            answer_title += f" {len(answers)}"
        self._list_tabs.setTabText(1, answer_title)
        self._update_filter_badges()
        self._update_queue_badges()
        self._review_badge.setText(review_text)
        self._review_badge.setAccessibleName(review_text)
        self._review_badge.setVisible(bool(review_text))
        self._toggle.setText("收起" if self._expanded else "展开")
        if structural_change:
            self._model.replace(display_rows, self._generation)
        else:
            self._model.update_waits(display_rows)
        self._apply_visibility()
        if not (rows or unknown_count or review_text or
                (self.isVisible() and self._expanded and (showing_answers or self._opened_from_settings))):
            self.hide()
            return
        self.reposition()
        self.show()
        if structural_change and anchor_row is not None and self._expanded:
            self._scroll.doItemsLayout()
            self._scroll.scrollTo(self._model.index(anchor_row, 0), QListView.ScrollHint.PositionAtTop)
        self.raise_()

    def _update_queue_badges(self):
        rows = self._rows
        cases = sum(bool(row.get("_case_key")) for row in rows)
        clues = sum(row.get("_stale") is not True and not row.get("_case_key") for row in rows)
        label = self._badge_text(rows, self._unknown_count)
        self._badge.setText(label)
        self._badge.setAccessibleName(label)
        self._badge.setToolTip("点击人工跟进提醒进入原买家会话。平台确认人工回复后保存处理记录。" if cases else
                               "巡查线索可能包含无需回复的平台通知，也可能包含需要人工回复的会话，不等于待回复客户数量。仅显示本批扫描及有限历史；请到平台核对。会话前缀不能确认买家身份。")
        self._badge.setAccessibleDescription(self._badge.toolTip())
        self._badge.setVisible(bool(rows or self._unknown_count))
        count = cases + clues
        description = f"待人工跟进 {cases} · 待核验线索 {clues}"
        self._count_badge.setText(str(count))
        self._count_badge.setToolTip(description)
        self._count_badge.setAccessibleName(description)
        self._count_badge.setVisible(bool(count))

    def _badge_text(self, rows, unknown_count):
        """主标题文案：单遍计算，避免多个 setText 互相覆盖导致语义混乱。

        优先级：待人工跟进 case 数 > 待核验线索数 > 状态待核验 > 历史线索。
        状态后缀只叠加必要的项（case 主标签本身已是最明确、最可操作的提示）。
        """
        current_count = sum(row.get('_stale') is not True for row in rows)
        cases = sum(bool(row.get("_case_key")) for row in rows)
        if cases:
            return f"待人工跟进 {cases} 条"
        if current_count:
            text = f"待核验线索 {current_count}"
            if unknown_count:
                text += " · 状态待核验"
            else:
                if self._is_current is not None:
                    text += " · 本批扫描"
                if current_count < len(rows):
                    text += " · 历史待核验"
            return text
        return "提醒状态待核验" if unknown_count else "历史线索待核验"

    def _activate_item(self, item):
        data = item.data(Qt.ItemDataRole.UserRole)
        display_rows = self._model.rows
        if (type(data) is not tuple or len(data) != 2 or data[0] != self._generation
                or type(data[1]) is not int or not 0 <= data[1] < len(display_rows)):
            return
        row = display_rows[data[1]]
        if row.get('_status_only') is True:
            return
        if row.get("_risk_review"):
            # 点击「已自动回复」行：打开风险复核入口（待复核详情），不跳转会话。
            if callable(self._on_review):
                try:
                    self._on_review(review_key=row.get("_risk_key"))
                except Exception:
                    pass
            return
        generation = self._generation
        needs_check = '_review_count' in row or row.get("_answered")
        stale = row.get('_stale') is True or (needs_check and not callable(self._is_current))
        def guard():
            return (not stale and self._generation == generation
                    and (self._is_current is None or self._is_current(row) is True)
                    and self._generation == generation)
        if not guard():
            if self._generation == generation:
                if row.get("_answered"):
                    self._show_answer_status("这条记录的店铺、账号或会话状态已变化，请重新核对。")
                    return
                badge = self._review_badge if '_review_count' in row else self._badge
                badge.setText("提醒已变化，请核对店铺接待页")
                badge.setAccessibleName(badge.text())
            return
        if row.get("_answered"):
            if callable(self._on_answer) and row["_answer_link"] is not None:
                self._on_answer(row["_answer_link"], guard, report=self._show_answer_status)
            return
        if callable(self._on_jump):
            if not row.get("_case_key") and '_review_count' not in row:
                self._dismissed.add(self._clue_key(row))
                self._rows = self._undismissed(self._rows)
                self._update_queue_badges()
                self._update_filter_badges()
                display_rows = self._filtered(self._selected_rows())
                self._model.replace(display_rows, self._generation)
                self._apply_visibility()
                if self._generation != generation:
                    return
                if not (self._selected_rows() or self._unknown_count
                        or self._review_unknown or self._opened_from_settings):
                    self.hide()
            if row.get("_case_key"):
                self._on_jump(row.get("sid"), guard=guard, conversation_id=row["conversation_id"],
                              message_id=row["message_id"], case_key=row["_case_key"])
            elif self._is_current is None:
                self._on_jump(row.get('sid'),
                              conversation_id=row.get('conversation_id'),
                              message_id=row.get('message_id'))
            else:
                self._on_jump(row.get('sid'), guard=guard,
                              conversation_id=row.get('conversation_id'),
                              message_id=row.get('message_id'))

    def _save_staff_question(self):
        field = self._staff_question
        if not self._staff_case or not field.isModified() or self._save_description is None:
            return
        try:
            saved = self._save_description(self._staff_case, field.text())
        except Exception:
            saved = False
        if saved:
            self._staff_question_drafts.pop(self._staff_case['case_key'], None)
            field.setModified(False)
        notice = '' if saved else '问题说明暂未保存，请在处理前核对。'
        field.setToolTip(notice)
        field.setAccessibleDescription(notice)

    def staff_question(self, key):
        return self._staff_question.text().strip() if self._staff_case and self._staff_case["case_key"] == key else ""

    def edit_staff_question(self, case, save=None):
        self._save_staff_question()
        if self._staff_case and self._staff_question.isModified():
            self._staff_question_drafts[self._staff_case['case_key']] = self._staff_question.text()
        self._staff_case, self._save_description = case, save
        self._staff_question.setToolTip("")
        self._staff_question.setAccessibleDescription("")
        draft = self._staff_question_drafts.get(case['case_key']) if case is not None else None
        self._staff_question.setText(draft if draft is not None else (case or {}).get('learned_question') or '')
        if draft is not None:
            self._staff_question.setModified(True)
            self._staff_question.setToolTip('已恢复未保存的问题说明。')
            self._staff_question.setAccessibleDescription('已恢复未保存的问题说明。')
        self._staff_question.setVisible(case is not None and self._expanded and self._list_tabs.currentIndex() == 0)
        self.reposition()

    def _show_answer_status(self, text):
        self._answer_status.setText(text)
        self._answer_status.setVisible(bool(text) and self._expanded and self._list_tabs.currentIndex() == 1
                                       and not self._answered_unknown)
        self.reposition()

    def _select_list(self, _index):
        self._generation += 1
        self._answer_status.clear()
        self._update_filter_badges()
        self._refilter()

    def _selected_rows(self):
        if self._list_tabs.currentIndex() == 1:
            return self._answered_rows
        return self._rows + self._review_stores + self._risk_conversations + self._unknown_stores

    @staticmethod
    def _row_platform(row):
        if row.get("_risk_review"):
            return row.get("platform")
        if row.get("_answered"):
            return row["platform"]
        binding = row.get("_binding")
        return binding[1] if isinstance(binding, tuple) and len(binding) > 1 else None

    def _filtered(self, rows):
        """按当前平台筛选过滤列表；「全部」返回原列表。"""
        if self._active_filter is None:
            return rows
        return [row for row in rows if self._row_platform(row) == self._active_filter]

    @staticmethod
    def _clue_key(row):
        return (row["sid"], row.get("conversation_id"), row.get("headline"))

    def _undismissed(self, rows):
        return [row for row in rows if row.get("_case_key") or '_review_count' in row
                or row.get('_status_only') is True or row.get("_risk_review")
                or self._clue_key(row) not in self._dismissed]

    def _set_filter(self, key):
        """切换平台筛选；筛选变化会使旧行失效（generation 递增）。"""
        if key == self._active_filter:
            return
        self._active_filter = key
        self._generation += 1
        for k, btn in self._filter_buttons.items():
            btn.setStyleSheet(self._filter_style_on if k == key else self._filter_style_off)
        self._refilter()

    def _refilter(self):
        display_rows = self._filtered(self._selected_rows())
        self._model.replace(display_rows, self._generation)
        self._apply_visibility()
        self.reposition()

    def _update_filter_badges(self):
        """把各平台消息数落到筛选标签上（圆形徽标计数）；「全部」不显示计数。"""
        labels = {None: "全部", "pinduoduo": "拼多多", "douyin": "抖店",
                  "weixin_store": "微信", "kuaishou": "快手", "xiaohongshu": "小红书"}
        counts = {}
        for row in self._selected_rows():
            platform = self._row_platform(row)
            if platform is not None:
                counts[platform] = counts.get(platform, 0) + 1
        for key, btn in self._filter_buttons.items():
            if key is None:
                btn.setText(labels[key])
                continue
            n = counts.get(key, 0)
            btn.setText(f"{labels[key]} {n}" if n else labels[key])

    def _clear_rows(self):
        """Discard visible scan clues while retaining follow-up and review records."""
        if self._list_tabs.currentIndex() == 1:
            return
        clues = [self._clue_key(row) for row in self._filtered(self._rows) if not row.get("_case_key")]
        if not clues:
            return
        self._dismissed.update(clues)
        self.set_rows(self._rows, self._unknown_count, self._unknown_stores,
                      review_stores=self._review_stores, review_unknown=self._review_unknown,
                      answered_rows=None if self._answered_unknown else self._answered_rows,
                      risk_conversations=self._risk_conversations)
        if len(self._dismissed) > 500:
            self._dismissed = set(list(self._dismissed)[-300:])

    def _apply_visibility(self):
        """按展开状态、筛选结果与是否有内容统一控制各区域可见性。"""
        display_rows = self._model.rows
        has_rows = bool(self._rows or self._review_stores or self._unknown_stores)
        showing_answers = self._list_tabs.currentIndex() == 1
        self._scroll.setAccessibleName("平台已有答复列表" if showing_answers else "当前提醒列表")
        self._clear.setVisible(not showing_answers)
        self._clear.setEnabled(not showing_answers and any(not row.get("_case_key") for row in self._filtered(self._rows)))
        self._subtitle.setVisible(False)  # 「待人工跟进/人工复核」文字去掉，改用圆形徽标
        if showing_answers:
            if self._answered_unknown:
                note = "暂时无法核验平台答复记录。"
            else:
                available = sum(row.get("_stale") is not True for row in display_rows)
                note = f"可尝试定位原会话 {available} 条，待核验 {len(display_rows) - available} 条。打开前会再次核验会话。"
            self._scope_note.setText(note)
        else:
            self._scope_note.setText("巡查线索可能包含平台通知，不一定需要回复。部分会话仍需要人工回复，请到平台核对。当前仅列本批及有限历史，未完整列出。")
        show_note = bool(display_rows) if showing_answers else bool(self._rows or self._unknown_count)
        self._scope_note.setVisible(self._expanded and show_note)
        self._answer_status.setVisible(self._expanded and showing_answers
                                       and not self._answered_unknown and bool(self._answer_status.text()))
        self._staff_question.setVisible(self._expanded and not showing_answers and self._staff_case is not None)
        self._list_tabs.setVisible(self._expanded)
        self._filters.setVisible(self._expanded)
        self._scroll.setVisible(self._expanded and bool(display_rows))
        if self._expanded and not display_rows:
            if showing_answers:
                text = "答复记录读取待核验。" if self._answered_unknown else "当前筛选下暂无平台已有答复的跟进记录。"
            elif self._unknown_count or self._review_unknown:
                text = "部分提醒状态待核验，请查看店铺接待页。"
            elif has_rows:
                text = "当前筛选下暂无提醒。"
            else:
                text = "本机暂无待人工跟进或复核提醒。"
            self._empty.setText(text)
            self._empty.show()
        else:
            self._empty.hide()

    def show_queue(self):
        self._opened_from_settings = True
        if not self._expanded:
            self._toggle_rows()
        else:
            self.reposition()
        self.show()
        self.raise_()

    def dismiss_settings_queue(self):
        if self._opened_from_settings and self._expanded:
            self._toggle_rows()

    def _toggle_rows(self):
        self._expanded = not self._expanded
        if not self._expanded:
            self._opened_from_settings = False
        self._toggle.setText("收起" if self._expanded else "展开")
        self._apply_visibility()
        if not self._expanded and not (self._rows or self._review_stores or self._unknown_stores
                                       or self._unknown_count or self._review_unknown):
            self.hide()
            return
        self.updateGeometry()  # 强制重算布局几何，收起/展开后立即更新尺寸
        self.reposition()

    def eventFilter(self, watched, event):
        # 2026-11-18 标题行长按拖拽移动：按下记录抓取点，移动即重定位
        # 窗口；松开后由 reposition 记录相对锚点偏移。
        if watched is getattr(self, "_drag_header", None):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if (event.type() == QEvent.Type.MouseMove and self._drag_offset is not None
                    and event.buttons() & Qt.MouseButton.LeftButton):
                new_pos = event.globalPosition().toPoint() - self._drag_offset
                self.move(new_pos)
                # 2026-11-18 拖拽即同步相对锚点偏移（reposition 记录的
                # _last_anchor_pos），松开后的自动重定位保持用户摆放。
                if self._last_anchor_pos is not None:
                    self._manual_offset = new_pos - self._last_anchor_pos
                return True
            if event.type() == QEvent.Type.MouseButtonRelease and self._drag_offset is not None:
                self._drag_offset = None
                return True
        # 窗口跟随：父部件/锚点顶层窗口的显示、移动、重设大小与 reparent
        # 都触发锚点重绑与重定位（2026-11-18 拖拽合并时曾整段丢失）。
        parent = self.parentWidget()
        if watched is parent or watched is self._anchor:
            if event.type() == QEvent.Type.ParentChange and watched is parent:
                self._bind_anchor()
            if event.type() in (QEvent.Type.Show, QEvent.Type.Move, QEvent.Type.Resize,
                                QEvent.Type.WindowStateChange):
                self._bind_anchor()
                self.reposition()
        return super().eventFilter(watched, event)

    def reposition(self):
        parent = self.parentWidget()
        if parent is None:
            return
        geo = parent.window().frameGeometry()
        screen = parent.window().screen()
        available_geo = screen.availableGeometry() if screen is not None else geo
        available = available_geo.height()
        # 内容尺寸（滚动区高/宽 + adjustSize）开销大，仅在内容或可用区域变化时
        # 重算；位置跟随每次执行——主窗口拖拽时不再反复 adjustSize，消除掉帧。
        review_sig = sum(len(' · '.join(row.get('_review_reasons', ()))) for row in self._review_stores)
        content_sig = (self._model.rowCount(), self._expanded, available, geo.height(),
                       available_geo.width(), available_geo.left(), available_geo.top(), review_sig,
                       self._list_tabs.currentIndex(), self._scope_note.text(),
                       "" if self._answer_status.isHidden() else self._answer_status.text())
        if content_sig != getattr(self, '_last_content_sig', None):
            self._last_content_sig = content_sig
            self._scroll.setMaximumHeight(max(80, min(480, available - 120, geo.height() - 100)))
            self._scroll.setMinimumHeight(min(self._scroll.maximumHeight(), max(58, 58 * self._model.rowCount())))
            self.adjustSize()
        margin = 16
        x = geo.right() - self.width() - margin
        y = geo.top() + margin  # 往下展开：顶边固定、向下生长
        x = min(max(available_geo.left(), x), max(available_geo.left(), available_geo.right() - self.width() + 1))
        y = min(max(available_geo.top(), y), max(available_geo.top(), available_geo.bottom() - self.height() + 1))
        # 拖拽偏移：用户手动挪过的相对位置在自动重定位时保留，并夹回屏幕可见范围。
        x += self._manual_offset.x()
        y += self._manual_offset.y()
        anchor_x = min(max(available_geo.left(), geo.right() - self.width() - margin),
                       max(available_geo.left(), available_geo.right() - self.width() + 1))
        anchor_y = min(max(available_geo.top(), geo.top() + margin),
                       max(available_geo.top(), available_geo.bottom() - self.height() + 1))
        x = min(max(available_geo.left(), x), max(available_geo.left(), available_geo.right() - self.width() + 1))
        y = min(max(available_geo.top(), y), max(available_geo.top(), available_geo.bottom() - self.height() + 1))
        self._last_anchor_pos = QPoint(anchor_x, anchor_y)
        self.move(x, y)
        self._manual_offset = QPoint(x - anchor_x, y - anchor_y)


class _ShopCard(QWidget):
    """OneDesk 风格店铺卡片：原账号头像 + 店铺名 + AI toggle + 状态 + 标签。"""
    manage_requested = pyqtSignal()
    global_fallback_requested = pyqtSignal()
    # 卡片是用 setItemWidget 铺满列表项的，鼠标事件落在卡片上，
    # QListWidget.itemClicked 收不到；这里自己把点击转发出去。
    clicked = pyqtSignal()
    context_requested = pyqtSignal(QPoint)

    def set_management_scope(self, capture, current, reject):
        self._management_capture = capture
        self._management_current = current
        self._management_reject = reject

    def _capture_management_scope(self):
        capture = getattr(self, "_management_capture", None)
        try:
            self._management_press_scope = capture() if callable(capture) else None
        except Exception:
            self._management_press_scope = None

    def management_scope_current(self):
        current = getattr(self, "_management_current", None)
        try:
            return callable(current) and current(getattr(self, "_management_press_scope", None)) is True
        except Exception:
            return False

    def _request_management(self):
        try:
            if not hasattr(self, "_management_current") or self.management_scope_current():
                self.manage_requested.emit()
            else:
                reject = getattr(self, "_management_reject", None)
                if callable(reject):
                    reject()
        finally:
            self._management_press_scope = None

    def contextMenuEvent(self, event):
        self.context_requested.emit(event.globalPos())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            # The click already selects the intended row. Propagating the
            # original press to the list after a synchronous rebuild can
            # select a different row at the same coordinates.
            event.accept()
            return
        super().mousePressEvent(event)
    def __init__(self, icon, name, verified, status_text, duty, parent=None, *, observing=False, ai_enabled=False, reception_state=None, avatar_url=None, auto_reply_enabled=False, login_required=False, avatar_pixmap=None, auto_supported=True, identity_status=None, status_display_text=None, backlog=0, pending_in_platform=False, fallback_mode=None, on_auto_reply_toggled=None):
        super().__init__(parent)
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 5, 8, 5)
        root.setSpacing(10)
        # 左图标：原账号头像优先，缺失时回退平台图标（均为 44×44 圆角方形）
        icon_lbl = _ShopAvatarLabel(icon, name, avatar_pixmap, self)
        root.addWidget(icon_lbl, 0)
        # 中列
        col = QVBoxLayout()
        col.setSpacing(2)
        # 第一行：店铺名 + AI 状态开关
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        name_lbl = _ShopElidedLabel(name)
        name_lbl.setToolTip(_literal_tooltip(name))
        name_lbl.setMinimumWidth(0)
        f = name_lbl.font(); f.setBold(True); f.setPixelSize(14); name_lbl.setFont(f)
        name_lbl.setStyleSheet("color:#142235;font-size:14px;font-weight:600;padding:0;")
        name_lbl.setFixedHeight(22)
        row1.addWidget(name_lbl, 1)
        # AI toggle（标准开关样式：绿色/灰色背景 + 白色圆形滑块）
        self.toggle = ToggleSwitch()
        self.toggle.setChecked(auto_reply_enabled is True)
        self.toggle.setProperty("aiPreferenceUnknown", type(auto_reply_enabled) is not bool)
        # 本店自动接待开关：直接在此启停该店自动接待（原「接待状态·待回复」
        # 面板里的「本店自动接待」已并入此开关，面板整体隐藏）。
        self.toggle.setEnabled(on_auto_reply_toggled is not None)
        self.toggle.setAccessibleName("本店自动接待已开启" if auto_reply_enabled is True else
                                      "本店自动接待已关闭" if auto_reply_enabled is False else "本店自动接待待核验")
        toggle_hint = ('本店自动接待开关：开启后自动接收并回复本店买家咨询'
                       if type(auto_reply_enabled) is bool else '本店自动接待待核验')
        toggle_scope = f'{name}\n{toggle_hint}'
        if isinstance(reception_state, str) and reception_state:
            toggle_scope += f'\n当前接待状态：{reception_state}'
        self.toggle.setToolTip(_literal_tooltip(toggle_scope))
        self.toggle.setAccessibleDescription(toggle_scope)
        if on_auto_reply_toggled is not None:
            self.toggle.toggled.connect(on_auto_reply_toggled)
        row1.addWidget(self.toggle, 0)
        col.addLayout(row1)
        # 第二行：状态
        state_text = identity_status if identity_status in {"已登录", "未登录", "登录过期", "待核验", "账号不匹配"} else ("已登录" if verified else "未登录")
        dot_color = "#22c55e" if state_text == "已登录" else "#ef4444" if state_text in {"未登录", "登录过期", "账号不匹配"} else "#D58A27"
        state_row = QHBoxLayout()
        state_row.setSpacing(4)
        dot = QLabel("●")
        dot.setFixedWidth(8)
        dot.setStyleSheet(f"color:{dot_color};font-size:12px;")
        state_row.addWidget(dot)
        visible_status = status_text if status_display_text is None else status_display_text
        if state_text == "登录过期":
            visible_status = "请重新登录"
        state_lbl = _ShopElidedLabel(
            state_text + (" · " + status_text if status_text else ""),
            display_text=state_text + (" · " + visible_status if visible_status else ""))
        state_lbl.setStyleSheet("font-size:12px;color:#66758A;padding:0;")
        state_lbl.setMinimumWidth(state_lbl.fontMetrics().horizontalAdvance(state_text + "…") + 16)
        state_lbl.setFixedHeight(18)
        if login_required:
            state_lbl.setToolTip(_literal_tooltip(state_lbl.full_text + "\n请在店铺工具中重新扫码登录"))
            state_lbl.setStyleSheet("font-size:12px;color:#D58A27;padding:0;")
        state_row.addWidget(state_lbl, 1)
        # This is a sum of AI candidates and watchdog entries, not a count of
        # distinct customers or confirmed unanswered conversations.
        if backlog is None or (type(backlog) is int and backlog > 0):
            clue_text = "待核验" if backlog is None else str(backlog) if backlog <= 99 else "99+"
            platform_pending = backlog is None and pending_in_platform
            if platform_pending:
                tag_backlog = _ShopClueLabel("平台待回复", "看平台")
            else:
                tag_backlog = _ShopClueLabel(f"线索 {clue_text}", "待核验" if backlog is None else f"线索{clue_text}")
            tag_backlog.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            tag_backlog.setObjectName("receptionCardScanClues")
            tag_backlog.setAccessibleName("最近扫描线索待核验" if backlog is None else f"最近扫描线索 {backlog} 条")
            tag_backlog.setToolTip("扫描线索暂无法核验，请选择店铺查看接待状态，并到平台检查待回复；此提示不代表没有待回复。" if backlog is None else f"最近扫描线索 {backlog} 条。上次可得扫描中的自动回复候选与巡查线索之和，可能重复或包含平台通知；其中可能有需要人工回复的会话，不等于未回复客户数量，请到平台核对。")
            if platform_pending:
                tag_backlog.setAccessibleName("待回复请查看拼多多接待页")
                tag_backlog.setToolTip("请在拼多多接待页查看「待回复」列表和等待时长。店铺卡未显示待回复数量。")
            tag_backlog.setAccessibleDescription(tag_backlog.toolTip())
            tag_backlog.setStyleSheet("background:#FFF1F0;color:#D4380D;border-radius:5px;padding:0 2px;font-size:12px;")
            tag_backlog.setFixedHeight(22)
            state_row.addWidget(tag_backlog, 0)
        col.addLayout(state_row)
        # 第三行：标签（接待方式 + 运行状态）
        row3 = QHBoxLayout()
        row3.setSpacing(4)
        if auto_supported is True:
            # No per-store strategy proof is supplied to this card.
            tag_global = _ShopClueLabel("策略待核验", "策略")
            tag_global.setToolTip("侧栏未读取具体策略；请在店铺管理查看实际配置。此提示不代表自动接待已开启")
            tag_global.setStyleSheet(
                "background:#EEF3FF;color:#3B6CFF;border-radius:5px;padding:0 3px;font-size:12px;")
        elif auto_supported is False:
            tag_global = _ShopClueLabel("路径未配置", "路径")
            tag_global.setToolTip("当前未配置消息接收路径；请核验实际接待状态。")
            tag_global.setStyleSheet(
                "background:#F2F4F7;color:#66758A;border-radius:5px;padding:0 3px;font-size:12px;")
        else:
            tag_global = _ShopClueLabel("接入待核验", "接入")
            tag_global.setToolTip("消息接收路径暂无法核验；请稍后查看，不能据此判断自动接待能力。")
            tag_global.setStyleSheet(
                "background:#F2F4F7;color:#66758A;border-radius:5px;padding:0 3px;font-size:12px;")
        tag_global.setObjectName("receptionCardStrategyState")
        tag_global.setAccessibleName(tag_global.full_text)
        tag_global.setFixedHeight(22)
        tag_global.setMinimumWidth(tag_global.fontMetrics().horizontalAdvance(tag_global.compact_text) + 6)
        tag_global.setMaximumWidth(tag_global.fontMetrics().horizontalAdvance(tag_global.full_text) + 6)
        row3.addWidget(tag_global, 1)
        # 兜底徽标（OneDesk V2.5.4 店铺卡：店铺专属兜底 / 全局兜底）
        if fallback_mode == "shop":
            tag_fallback = _ShopClueLabel("店铺专属兜底", "本店")
            tag_fallback.setToolTip("本店已配置专属兜底话术。触发条件以接待设置为准。")
            tag_fallback.setStyleSheet("background:#FFF4E5;color:#E08A00;border-radius:5px;padding:0 3px;font-size:12px;")
        elif fallback_mode == "global":
            tag_fallback = _ShopClueLabel("全局兜底", "全局")
            tag_fallback.setToolTip("未答超时采用全局等待时长和固定话术。")
            tag_fallback.setAccessibleDescription(tag_fallback.toolTip())
            tag_fallback.setStyleSheet("background:#EEF3FF;color:#3B6CFF;border-radius:5px;padding:0 3px;font-size:12px;")
        elif fallback_mode == "missing":
            configure = QPushButton("待配置")
            configure.setObjectName("receptionCardFallbackState")
            configure.setAccessibleName("兜底待配置，打开全局兜底设置")
            configure.setToolTip("打开全局兜底设置，填写并保存固定回复。")
            configure.setCursor(Qt.CursorShape.PointingHandCursor)
            configure.setFixedHeight(22)
            configure.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            configure.setStyleSheet(
                "QPushButton{background:#FFF4E5;color:#935300;border:1px solid transparent;"
                "border-radius:5px;min-height:0;min-width:0;padding:0 6px;font-size:12px;}"
                "QPushButton:hover,QPushButton:focus{border-color:#C77D17;}")
            configure.clicked.connect(self.global_fallback_requested.emit)
            row3.addWidget(configure)
            tag_fallback = None
        else:
            tag_fallback = None
        if tag_fallback is not None:
            tag_fallback.setObjectName("receptionCardFallbackState")
            tag_fallback.setAccessibleName(tag_fallback.full_text)
            tag_fallback.setFixedHeight(22)
            tag_fallback.setMinimumWidth(tag_fallback.fontMetrics().horizontalAdvance(tag_fallback.compact_text) + 6)
            tag_fallback.setMaximumWidth(tag_fallback.fontMetrics().horizontalAdvance(tag_fallback.full_text) + 6)
            row3.addWidget(tag_fallback, 1)
        # 运行状态标签
        tag2_text = reception_state or ("值班中" if duty else ("只读观察中" if observing else "自动回复未开"))
        tag2_tip = "前往店铺管理；不会直接启停接待"
        tag2_color = "#17A34A" if tag2_text in {"值班中", "实时试运行"} else "#E08A00"
        tag2_bg = "#E8F8EE" if tag2_text in {"值班中", "实时试运行"} else "#FFF4E5"
        tag2 = QPushButton("自动未开" if tag2_text == "自动回复未开" else tag2_text)
        tag2.setObjectName("receptionCardState")
        tag2.setAccessibleName(tag2_text)
        tag2.setFixedHeight(22)
        tag2.setCursor(Qt.CursorShape.PointingHandCursor)
        tag2.setToolTip(f"{tag2_text} · {tag2_tip}")
        tag2.pressed.connect(self._capture_management_scope)
        tag2.clicked.connect(self._request_management)
        tag2.setStyleSheet(f"background:{tag2_bg};color:{tag2_color};border:0;border-radius:5px;min-height:0;min-width:0;padding:0 6px;font-size:12px;")
        tag2.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        row3.addWidget(tag2)
        row3.addStretch(0)
        col.addLayout(row3)
        root.addLayout(col, 1)
        self.setStyleSheet("background:transparent;")

    def _style_toggle(self):
        on = self.toggle.isChecked()
        bg = "#22c55e" if on else "#c8d2e0"
        # 标准开关：背景 + 白色圆形滑块
        # 用 padding 模拟滑块位置
        self.toggle.setText("")
        if on:
            # 开启：滑块在右边
            self.toggle.setStyleSheet(
                f"QPushButton{{background:{bg};border-radius:10px;border:none;min-height:20px;min-width:38px;padding:0 0 0 20px;}}"
                f"QPushButton::before{{content:'';background:white;border-radius:9px;width:18px;height:18px;position:absolute;right:1px;}}")
        else:
            # 关闭：滑块在左边
            self.toggle.setStyleSheet(
                f"QPushButton{{background:{bg};border-radius:10px;border:none;min-height:20px;min-width:38px;padding:0 20px 0 0;}}"
                f"QPushButton::before{{content:'';background:white;border-radius:9px;width:18px;height:18px;position:absolute;left:1px;}}")
