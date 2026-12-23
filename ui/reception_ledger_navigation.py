"""Navigate from a ledger detail to the recorded platform conversation."""
import time

from PyQt6.QtCore import QTimer

from core.reception_dom import build_focus_snapshot_script
from ui.reception_store_focus import build_review_selection
from ui.reply_quality_history import ReconciliationConversation


_UNAVAILABLE = "暂未打开原会话，请在平台聊天中查找。"
_INTERRUPTED = "会话定位已停止，可返回原记录重试。"
_TIMEOUT_SECONDS = 12


def open_ledger_conversation(host, link, navigation_current, *, report=None):
    if not isinstance(link, ReconciliationConversation) or host._disposed or not navigation_current():
        return

    def notify(message, *, notice_only=False):
        if not navigation_current():
            return
        if not notice_only:
            host.status.setText(message)
        if report is not None and navigation_current():
            report(message)

    target = link.target
    scope = (target.platform, target.shop_id, link.operator_id)
    try:
        sessions = [session for session in host.registry.list_sessions()
                    if session.get("identity_verified") is True
                    and (session.get("platform"), session.get("shop_id"), session.get("user_id")) == scope]
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        sessions = []
    if not navigation_current():
        return
    if len(sessions) != 1 or not sessions[0].get("session_id"):
        notify("无法核验原店铺和客服账号，请检查店铺登录状态。")
        return

    session = sessions[0]
    sid = session["session_id"]
    try:
        binding = host._shop_card_binding(session)
        identity_epoch = host._identity_epochs.get(sid, 0)

        def bound():
            return (navigation_current() and not host._disposed and sid not in host._deleting_sessions
                    and host.account_states.get(sid) == "verified"
                    and host._shop_card_binding(host.registry.get(sid)) == binding
                    and host._identity_epochs.get(sid, 0) == identity_epoch and navigation_current())

        if not bound():
            notify("原客服账号尚未核验，请在店铺接待页登录后重试。")
            return
        if host.open_session(sid, guard=bound) is not True or not bound():
            notify(_INTERRUPTED, notice_only=True)
            return
        ids = dict(platform=target.platform, shop_id=target.shop_id, operator_id=link.operator_id,
                   buyer_id=target.customer_uid, conversation_id=link.conversation_id)
        _LedgerConversationNavigation(host, sid, ids, bound, notify).start()
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError):
        notify(_UNAVAILABLE)


class _LedgerConversationNavigation:
    def __init__(self, host, sid, target, bound, notify):
        self.host, self.sid, self.target, self.bound = host, sid, target, bound
        self.notify = notify
        self.navigation = host._shop_navigation_epoch
        self.browser = host.browsers[sid]
        self.controller = host.auto_controller
        self.page = self.controller._page(self.browser)
        profile = self.controller._profile(host.registry.get(sid))
        if not isinstance(profile, dict):
            raise ValueError("unverified platform reader")
        self.profile = dict(profile)
        # A dispatch snapshot can identify a background buyer. Read the selection instead.
        self.profile.pop("sdk_target", None)
        self.reader = build_focus_snapshot_script(target["platform"], self.profile)
        self.deadline = time.monotonic() + _TIMEOUT_SECONDS
        self.document_epoch = None
        self.selection_requested = False
        self.done = False

    def _current(self):
        h = self.host
        try:
            return (not self.done and self.bound() and h._shop_navigation_epoch == self.navigation
                    and h.current_session_id == self.sid and h.browsers.get(self.sid) is self.browser
                    and h.pages.currentWidget() is self.browser and h.auto_controller is self.controller
                    and self.controller._page(self.browser) is self.page)
        except (AttributeError, OSError, RuntimeError, ValueError):
            return False

    def _finish(self, message):
        if self.done:
            return
        current = self._current()
        self.done = True
        self.notify(message if current else _INTERRUPTED, notice_only=not current)

    def _ready(self):
        if not self._current():
            self._finish(_INTERRUPTED)
            return False
        if time.monotonic() < self.deadline:
            return True
        self._finish(_UNAVAILABLE)
        return False

    def start(self):
        if self._ready():
            self.notify("正在核对原买家会话…")
            QTimer.singleShot(_TIMEOUT_SECONDS * 1000, lambda: self._finish(_UNAVAILABLE))
            self._read_page()

    def _read_page(self):
        if not self._ready():
            return
        if self.page is None:
            self._finish(_UNAVAILABLE)
            return
        if self.host.page_states.get(self.sid, ("",))[0] != "ready":
            QTimer.singleShot(300, self._read_page)
            return
        try:
            self.page.runJavaScript(self.reader, self._check_selection)
        except RuntimeError:
            self._finish(_UNAVAILABLE)

    def _check_selection(self, result):
        if not self._ready():
            return
        data = result if isinstance(result, dict) else {}
        identity, account, baseline = (data.get(key) for key in ("identity", "account_state", "baseline"))
        if not all(isinstance(value, dict) for value in (identity, account, baseline)):
            QTimer.singleShot(300, self._read_page)
            return
        epoch = baseline.get("document_epoch")
        target = self.target
        if (data.get("platform") != target["platform"] or data.get("adapter_verified") is not True
                or data.get("account_identity_verified") is not True or data.get("account_diagnostics") != []
                or (identity.get("shop_id"), identity.get("operator_id")) != (target["shop_id"], target["operator_id"])
                or account.get("login_expired") is not False or account.get("network_error") is not False
                or not isinstance(epoch, str) or not epoch):
            QTimer.singleShot(300, self._read_page)
            return
        if self.document_epoch is not None and self.document_epoch != epoch:
            self._finish("平台页面已变化，请回到原记录重新打开会话。")
            return
        self.document_epoch = epoch
        position = (identity.get("customer_id"), identity.get("conversation_id"))
        if data.get("render_pending") is False and position == (target["buyer_id"], target["conversation_id"]):
            self._finish("已打开平台原会话，可核对原消息与回复。")
            return
        if data.get("attachments_present") is True or (any(position) and data.get("composer_empty") is False):
            self._finish("当前平台输入框有草稿或附件，请处理后再打开原会话。")
            return
        try:
            if (self.selection_requested or data.get("render_pending") is not False
                    or self.controller.dispatch_pending(self.sid)):
                QTimer.singleShot(300, self._read_page)
                return
            script = build_review_selection(target, self.profile, epoch)
            if self._ready():
                self.selection_requested = True
                self.page.runJavaScript(script, self._after_selection)
        except (RuntimeError, ValueError):
            self._finish(_UNAVAILABLE)

    def _after_selection(self, result):
        if not self._ready():
            return
        if isinstance(result, dict) and (result.get("invoked") is True or result.get("reason") == "FOCUS_OPEN_DISPATCHED"):
            QTimer.singleShot(300, self._read_page)
        else:
            self._finish(_UNAVAILABLE)
