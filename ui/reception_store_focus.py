"""Default-off, owned-page focus through the recovered native buyer action.

The formal MainWindow store factory installs this adapter default-off. The
runtime explicitly enables it after controller arm; this adapter never arms the
reply controller itself, clears a draft, clicks, sends, fetches history or builds
source qualification. Its only platform action is the explicitly enabled three-argument
setCurrentTalkingBuyer action. A subsequent original reader must independently
prove the current target before a StoreFocusProof can reach the scheduler.

The recovered action contract is static evidence, not live focus acceptance.
Cancellation can discard callbacks; it cannot retract an already dispatched
renderer action. Pinduoduo may use one alternative conversation open after a
stalled selection. It never extends the scheduler lease.
The shared V3 source validator means SDK delivery after registration, possibly
offline/reconnect delivery; it does not certify message creation time or a
human buyer. Focus never substitutes those assertions with legacy booleans.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import copy
import json
import math
from pathlib import Path
import time
import uuid

from PyQt6.QtCore import QObject, QThread, QTimer

from core.reception_dom import build_focus_snapshot_script, validate_profile, sdk_target_profile
from core.reception_ingress import _identifier, _scope_reason
from core.reception_store_dispatch import (PDD_NATIVE_DELIVERY_CONTRACT, PENDING_REPLY_CONTRACT, StoreFocusAnswer, StoreFocusProof,
    StoreDispatchScheduler, StoreFocusRequest, StoreFocusFailure, StoreInboundEvent, StoreMessageRef, event_delivery_contract)
from ui.reception_auto_reply import NativeAutoReplyController, effective_session
from ui.reception_native_input import hold_owned_page_active
from ui.reception_store_production import StoreProductionNativeAutoReplyController
from ui.store_trace import store_trace


_SOURCE = Path(__file__).resolve().parents[1] / "core" / "reception_douyin_focus.js"
_CAPTURE_REASONS = frozenset(("focus_ownership_unverified", "focus_scope_unverified",
    "focus_binding_unverified", "focus_held_page_unverified", "focus_profile_unverified",
    "focus_scope_changed"))
_PHASES = frozenset(("ACTION", "WAIT", "READ", "SCROLL", "IDLE"))
_RENDERER_REASONS = frozenset(("FOCUS_UNVERIFIED", "FOCUS_NONCE_UNVERIFIED",
    "FOCUS_ALREADY_INVOKED", "FOCUS_DISABLED", "FOCUS_ROUTE_UNVERIFIED",
    "FOCUS_LEASE_EXPIRED", "FOCUS_CURRENT_PAGE_UNVERIFIED", "FOCUS_CACHE_NOT_READY",
    "FOCUS_TARGET_UNVERIFIED", "FOCUS_PRECOMMIT_CHANGED", "FOCUS_ACTION_UNKNOWN",
    "FOCUS_SNAPSHOT_REQUIRED", "FOCUS_READ_FAILED", "FOCUS_OPEN_DISPATCHED"))
_RENDERER_STATUSES = frozenset(("BLOCKED", "FOCUS_UNVERIFIED", "FOCUS_INVOKED"))
_PDD_REOPEN_DELAY = 3.2  # Allow the initial action and the renderer's 3s cooldown to settle.
_MAX_FOCUS_ATTEMPTS = 4096
_PDD_EMPTY_HISTORY = "CONVERSATION_NATIVE_HISTORY_EMPTY"


def _pdd_answer_panel(event):
    return (event.scope.platform == "pinduoduo" and event.kind == "official_unreply_panel"
            and event.message.buyer_id == event.message.conversation_id
            and event_delivery_contract(event) == PDD_NATIVE_DELIVERY_CONTRACT)

# View-only: scroll the native message viewport to the latest message. This
# never changes data, the composer, attachments or sends; it only normalizes
# the scroll position so the unchanged reader can prove its at_latest state.
# Mirrors the reader's scroller discovery (visible .scroller, or the
# .messageList itself when it is the scroll viewport).
_SCROLL_TO_LATEST_SCRIPT = r"""
(function(){
  function visible(n){try{var s=getComputedStyle(n);
    return n.getClientRects&&n.getClientRects().length>0&&s.display!=='none'
      &&s.visibility!=='hidden'&&s.opacity!=='0';}catch(_){return false;}}
  var lists=Array.prototype.slice.call(document.querySelectorAll('.messageList')).filter(visible);
  var results=[];
  lists.forEach(function(l){
    var cands=Array.prototype.slice.call(l.querySelectorAll('.scroller')).filter(visible);
    var oy=getComputedStyle(l).overflowY;
    if(oy==='scroll'||oy==='auto')cands.push(l);
    cands.forEach(function(c){
      try{
        c.scrollTop=c.scrollHeight;
        var gap=c.scrollHeight-c.clientHeight-c.scrollTop;
        results.push(gap<=3);
      }catch(_){results.push(false);}
    });
  });
  return JSON.stringify({scrolled:results.length>0,
    atBottom:results.length>0&&results.every(Boolean)});
})()
"""


def _request_valid(request, now):
    if type(request) is not StoreFocusRequest:
        return False
    event = request.event
    # 2026-11-19 快语/微信小店接入：focus 请求白名单必须与 source/focus
    # 契约平台对齐（此前仅 douyin/pinduoduo，导致新平台事件入队后
    # focus 恒被拒 → FOCUS_START_REJECTED → RUNNING 后数秒内 PAUSED）。
    return (type(event) is StoreInboundEvent and not _scope_reason(event.scope)
        and event.scope.platform in {"douyin", "pinduoduo", "kuaishou", "weixin_store", "xiaohongshu"}
        and type(event.generation) is int and 1 <= event.generation <= 2147483647
        and type(request.scheduler_epoch) is int and request.scheduler_epoch > 0
        and type(request.token) is str and len(request.token) == 32
        and all(char in "0123456789abcdef" for char in request.token)
        and type(request.expires_at) in (int, float) and math.isfinite(request.expires_at)
        and now < request.expires_at and type(event.observed_at) in (int, float)
        and math.isfinite(event.observed_at) and event.observed_at <= now
        and type(event.message) is StoreMessageRef
        and all(_identifier(value) for value in (event.message.buyer_id,
            event.message.conversation_id, event.message.message_id))
        and event_delivery_contract(event) is not None)


def build_focus_script(request, profile, controller_epoch, *, enabled=False, now_ms=None,
                       nonce=None, lease_ms=5000, pdd_reopen_from=None):
    """Build the action for an explicitly authorized held page; default is off.

    The snapshot expression is the existing reader, evaluated inside the same
    renderer immediately before selecting. No target identity is patched into it.
    """
    verified, _ = validate_profile(profile)
    platform = request.event.scope.platform
    if (type(request) is not StoreFocusRequest or type(controller_epoch) is not int
            or not verified or platform not in {"douyin", "pinduoduo", "kuaishou", "weixin_store", "xiaohongshu"}
            or (platform == "douyin" and verified.get("reader") != "douyin_native_mst_v1")
            or (platform != "douyin" and verified.get("reader") != "pdd_native_delivery")):
        raise ValueError("owned_native_focus_contract_required")
    prefix = str(controller_epoch) + ":"
    scope, message = request.event.scope, request.event.message
    if not scope.document_epoch.startswith(prefix) or not scope.document_epoch[len(prefix):]:
        raise ValueError("owned_native_focus_document_required")
    issued = int(time.time() * 1000) if now_ms is None else now_ms
    if type(issued) is not int or type(lease_ms) is not int or not 1 <= lease_ms <= 5000:
        raise ValueError("focus_clock_required")
    config = {"schema_version": 1, "platform": platform, "enabled": enabled is True,
        "shop_id": scope.shop_id, "operator_id": scope.operator_id,
        "buyer_id": message.buyer_id, "conversation_id": message.conversation_id,
        "document_epoch": scope.document_epoch[len(prefix):],
        "nonce": uuid.uuid4().hex if nonce is None else nonce,
        "issued_ms": issued, "expires_ms": issued + lease_ms}
    if pdd_reopen_from is not None:
        if (platform != "pinduoduo" or type(pdd_reopen_from) is not tuple or len(pdd_reopen_from) != 2
                or not all(_identifier(value) for value in pdd_reopen_from)):
            raise ValueError("pdd_reopen_selection_required")
        config["pdd_reopen_from"] = pdd_reopen_from
        if pdd_reopen_from == (message.buyer_id, message.conversation_id):
            if request.event.kind != "official_unreply_panel":
                raise ValueError("pdd_reopen_anchor_unverified")
            config["pdd_reopen_anchor"] = message.message_id
    return _selection_script(config, verified)


def _selection_script(config, profile):
    reader = build_focus_snapshot_script(config["platform"], profile)
    from core.reception_media import bind_pdd_video_reader
    selector = _SOURCE.read_text(encoding="utf-8")
    if config["platform"] == "pinduoduo":
        selector = bind_pdd_video_reader(selector)
    return "(" + selector + ")(" + json.dumps(config,
        ensure_ascii=True, allow_nan=False) + ",function(){return " + reader + ";})"


def build_review_selection(target, profile, document_epoch):
    """Navigate an operator to an identified conversation without creating a dispatch ticket."""
    verified, _ = validate_profile(profile)
    platform = target.get("platform")
    reader = {"douyin": "douyin_native_mst_v1", "pinduoduo": "pdd_native_delivery"}.get(platform)
    ids = {name: target.get(name) for name in ("shop_id", "operator_id", "buyer_id", "conversation_id")}
    if (not reader or not verified or verified.get("reader") != reader or not _identifier(document_epoch)
            or not all(_identifier(value) for value in ids.values())):
        raise ValueError("manual_navigation_scope_invalid")
    now = int(time.time() * 1000)
    return _selection_script(dict(ids, schema_version=1, platform=platform, enabled=True,
        document_epoch=document_epoch, nonce=uuid.uuid4().hex, issued_ms=now, expires_ms=now + 5000), verified)


@dataclass(repr=False)
class _Pending:
    request: StoreFocusRequest
    callback: object
    held: tuple
    profile: dict
    deadline: float
    phase: str = "ACTION"
    serial: int = 0
    retry_at: float = 0.0
    need_scroll: bool = False
    # 2026-11-25 积压回补修复：SDK 直读（native_target）模式下，积压会话
    # 不是当前打开会话时 SDK_TARGET_MODEL_PENDING 会循环到超时（真机铁证：
    # failures 连续退避 12s→24s→48s→96s）。直读重试超过该阈值后降级执行
    # 会话选择脚本（把目标会话点开），之后 SDK 读指向已加载模型。
    sdk_pending_reads: int = 0
    sdk_select_dispatched: bool = False
    # 2026-11-25 拉取聊天记录：锚点不在会话模型（懒加载滞后）时的滚动
    # 拉取次数上限（防无效滚动刷屏，deadline 兜底）。
    anchor_scroll_attempts: int = 0
    pdd_reopen_at: float | None = None
    pdd_reopen_from: tuple[str, str] | None = None
    pdd_reopen_used: bool = False
    diagnostics: dict | None = None
    failure_reason: str | None = None
    release_activity: Callable[[], None] | None = None

    def release_page(self):
        release, self.release_activity = self.release_activity, None
        if release is not None:
            release()


class OwnedStoreFocusAdapter(QObject):
    """Explicit per-session enable, one active request per shop, no send path.

    Call set_enabled(sid, True) only after the existing production controller
    has been explicitly armed. It captures ownership but does not arm it. Pause,
    page/account changes and disposal retire old callbacks and require a fresh
    explicit enable. StoreRuntime continues to own scheduler admission/handoff.
    """

    def __init__(self, host, *, controller, scope_provider, clock=time.monotonic, autostart=True):
        super().__init__(host)
        if (type(controller) is not StoreProductionNativeAutoReplyController or controller.host is not host
                or not callable(scope_provider)):
            raise ValueError("owned_store_focus_controller_required")
        self.host, self.controller, self.scope_provider, self.clock = host, controller, scope_provider, clock
        self._enabled, self._pending, self._attempted = {}, {}, {}
        self._diagnostics = {}
        self._disposed = False
        if isinstance(controller.scheduler, StoreDispatchScheduler):
            controller.scheduler.douyin_pending_reader_enabled = self._native_reader_enabled
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.timer.start()

    def _native_reader_enabled(self, scope, generation):
        stamp = self._enabled.get(scope.session_id)
        return (not self._disposed and self.controller._store_sdk_target_mode is True
                and stamp is not None and stamp[:2] == (scope, generation))

    def _assert_ui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("store_focus_owner_thread_required")

    def _capture(self, sid):
        if (self._disposed or self.host._disposed or self.host._host_lock_failed
                or self.host._host_lock is None or self.host._host_lock.isLocked() is not True
                or self.controller.is_enabled(sid) is not True or not self.controller._scope_valid(sid)):
            raise ValueError("focus_ownership_unverified")
        value = self.scope_provider(sid)
        if (type(value) is not tuple or len(value) != 2 or _scope_reason(value[0])
                or value[0].platform not in {"douyin", "pinduoduo", "kuaishou", "weixin_store", "xiaohongshu"}
                or type(value[1]) is not int or not 1 <= value[1] <= 2147483647):
            raise ValueError("focus_scope_unverified")
        scope, generation = value
        # Match the runtime's process-local pilot overlay; a verified pilot is
        # not persisted as an ordinary per-shop automatic-reply preference.
        record, browser = effective_session(self.host, self.controller.core, sid), self.host.browsers.get(sid)
        epoch = self.controller._epochs.get(sid)
        if (scope.session_id != sid or type(epoch) is not int
                or not scope.document_epoch.startswith(str(epoch) + ":")
                or type(record) is not dict or record.get("identity_verified") is not True
                or (record.get("session_id"), record.get("platform"), record.get("shop_id"), record.get("user_id"))
                != (sid, scope.platform, scope.shop_id, scope.operator_id)
                or record.get("auto_reply_enabled") is not True or type(record.get("ai_enabled")) is not bool
                or self.host.account_states.get(sid) != "verified"
                or self.host.page_states.get(sid, (None,))[0] != "ready"
                or browser is None or browser._disposed or browser.current_route_kind != "chat_url"
                or type(browser.session) is not dict or browser.session.get("session_id") != sid
                or browser.session.get("platform") != scope.platform):
            raise ValueError("focus_binding_unverified")
        page, profile = browser.view.page(), browser.profile
        # 2026-11-22 快语是 hash 路由 SPA：点开会话后 URL 从 /pc 变 /pc#ud=<buyer>，
        # 严格字符串比较会判 focus_held_page_unverified。URL 比较忽略 hash 段。
        if (page is None or profile is None or page.profile() is not profile
                or (browser.view.url().toString() or "").split("#")[0]
                    != (scope.page_url or "").split("#")[0]
                or not profile.persistentStoragePath()
                or Path(profile.persistentStoragePath()).resolve() != Path(record["profile_dir"]).resolve()):
            raise ValueError("focus_held_page_unverified")
        selected, _ = validate_profile(self.controller._profile(record))
        # 2026-11-18 快语/微信小店：focus 契约 reader 对齐——所有非 douyin
        # 内嵌页平台（pinduoduo/kuaishou/weixin_store）都骑 pdd_native_delivery
        # reader，此前对 kuaishou/weixin_store 计算成 "" 导致
        # focus_profile_unverified → _focus_enabled False → _enable_once
        # FOCUS_ENABLE_REJECTED → core fleet _stop(BACKEND_NOT_ENABLED)，
        # 预检 ready=False 永远卡在 LOGIN_AND_SOURCE_CHECK。
        reader = ("douyin_native_mst_v1" if scope.platform == "douyin"
                  else "pdd_native_delivery")
        if (not selected or selected.get("reader") != reader
                or selected.get("read_only") is not False or selected.get("allow_send") is not True):
            raise ValueError("focus_profile_unverified")
        selected.pop("schema_diagnostics", None)
        selected.pop("function_sources", None)
        stamp = (scope, generation, browser, page, profile, epoch,
            self.host._identity_epochs.get(sid, 0), json.dumps(selected, sort_keys=True, allow_nan=False))
        # Recheck external scope after looking up the owned page/profile.
        if self.scope_provider(sid) != value:
            raise ValueError("focus_scope_changed")
        return stamp, selected

    def set_enabled(self, sid, enabled):
        self._assert_ui()
        if type(enabled) is not bool:
            raise ValueError("focus_boolean_required")
        if not _identifier(sid):
            return False
        self._retire(sid)
        if not enabled or self._disposed:
            return False
        try:
            stamp, _ = self._fresh_capture(sid)
        except Exception as error:
            self._failure(sid, "CAPTURE_FAILED", "IDLE", self._capture_reason(error))
            return False
        self._enabled[sid] = stamp
        # Only a successful explicit enable begins a new diagnostic cycle.
        self._diagnostics[sid] = {"idle_local_checks": 0, "fresh_capture_checks": 1,
            "last_failure": None, "last_action_result": None, "last_read_result": None,
            "last_read_checks": None}
        return True

    def _retire(self, sid):
        pending = self._pending.pop(sid, None)
        self._enabled.pop(sid, None)
        if pending is not None:
            self._failure(sid, "PENDING_RETIRED", pending.phase, pending=pending)
            pending.release_page()

    @staticmethod
    def _capture_reason(error):
        value = error.args[0] if type(error) is ValueError and len(error.args) == 1 else None
        return value if type(value) is str and value in _CAPTURE_REASONS else "OTHER"

    def _failure(self, sid, reason, phase, capture_reason=None, *, pending=None):
        diagnostic = self._diagnostics.setdefault(sid, {"idle_local_checks": 0,
            "fresh_capture_checks": 0, "last_failure": None})
        # A callback from a retired cycle cannot replace a new cycle's status.
        if pending is not None and diagnostic is not pending.diagnostics:
            return
        if pending is not None:
            pending.failure_reason = reason
        diagnostic["last_failure"] = {"reason": reason,
            "phase": phase if phase in _PHASES else "IDLE", "capture_reason": capture_reason}

    def _fresh_capture(self, sid):
        diagnostic = self._diagnostics.setdefault(sid, {"idle_local_checks": 0,
            "fresh_capture_checks": 0, "last_failure": None})
        diagnostic["fresh_capture_checks"] = min(1000000000, diagnostic["fresh_capture_checks"] + 1)
        return self._capture(sid)

    def metadata(self, sid):
        """Fixed, detached diagnostic values; no ownership IO or private IDs."""
        pending, diagnostic = self._pending.get(sid), self._diagnostics.get(sid, {})
        return {"schema_version": 1, "values_redacted": True, "can_send": False,
            "enabled": sid in self._enabled, "pending": pending is not None,
            "phase": pending.phase if pending is not None and pending.phase in _PHASES else "IDLE",
            "idle_local_checks": diagnostic.get("idle_local_checks", 0),
            "fresh_capture_checks": diagnostic.get("fresh_capture_checks", 0),
            "last_failure": copy.deepcopy(diagnostic.get("last_failure")),
            "last_action_result": copy.deepcopy(diagnostic.get("last_action_result")),
            "last_read_result": diagnostic.get("last_read_result"),
            "last_read_diagnostics": copy.deepcopy(diagnostic.get("last_read_diagnostics", [])),
            "last_read_checks": copy.deepcopy(diagnostic.get("last_read_checks"))}

    def _record_detail(self, pending, key, value):
        """Keep only fixed metadata from the current request, never page values."""
        sid = pending.request.event.scope.session_id
        if (self._pending.get(sid) is pending
                and self._diagnostics.get(sid) is pending.diagnostics):
            pending.diagnostics[key] = value

    def _record_action_result(self, pending, raw):
        shape = (type(raw) is dict and set(raw) ==
            {"schema_version", "status", "invoked", "can_send", "reason"}
            and type(raw.get("schema_version")) is int and raw["schema_version"] == 1
            and type(raw.get("status")) is str and raw["status"] in _RENDERER_STATUSES
            and type(raw.get("invoked")) is bool and raw.get("can_send") is False
            and type(raw.get("reason")) is str and raw["reason"] in _RENDERER_REASONS)
        self._record_detail(pending, "last_action_result", {
            "shape_verified": shape,
            "status": raw["status"] if shape else "UNVERIFIED",
            "invoked": raw["invoked"] if shape else None,
            "reason": raw["reason"] if shape else "ACTION_RESULT_UNVERIFIED"})

    def _local_valid(self, pending, now):
        """No registry, path resolution or source-provider reads while waiting."""
        sid = pending.request.event.scope.session_id
        reason = None
        if self._pending.get(sid) is not pending or self._enabled.get(sid) != pending.held:
            reason = "PENDING_RETIRED"
        else:
            scope, _, browser, page, profile, epoch, identity_epoch, _ = pending.held

            def current_local_state():
                return (not self._disposed and not self.host._disposed
                    and not self.host._host_lock_failed and self.host._host_lock is not None
                    and self._pending.get(sid) is pending and self._enabled.get(sid) == pending.held
                    and self._diagnostics.get(sid) is pending.diagnostics
                    and self.controller.is_enabled(sid) is True
                    and not self.controller._disposed
                    and self.host.browsers.get(sid) is browser and not browser._disposed
                    and browser.profile is profile and browser.current_route_kind == "chat_url"
                    and type(browser.session) is dict
                    and browser.session.get("session_id") == sid
                    and browser.session.get("platform") == scope.platform
                    and self.controller._epochs.get(sid) == epoch
                    and self.host._identity_epochs.get(sid, 0) == identity_epoch
                    and self.host.account_states.get(sid) == "verified"
                    and self.host.page_states.get(sid, (None,))[0] == "ready")

            try:
                view = browser.view
                valid = (current_local_state() and self.host._host_lock.isLocked() is True
                    and view.page() is page and page.profile() is profile
                    and (view.url().toString() or "").split("#")[0] == (scope.page_url or "").split("#")[0]
                    and browser.view is view and current_local_state())
                if not valid:
                    reason = "LOCAL_REVOKED"
                elif not _request_valid(pending.request, now):
                    reason = ("REQUEST_EXPIRED" if type(now) in (int, float)
                              and math.isfinite(now) and now >= pending.request.expires_at
                              else "LOCAL_REVOKED")
                elif now >= pending.deadline:
                    reason = "DEADLINE_EXPIRED"
            except Exception:
                reason = "LOCAL_REVOKED"
        if reason is not None:
            self._failure(sid, reason, pending.phase, pending=pending)
            return False
        return True

    def _valid(self, pending):
        sid = pending.request.event.scope.session_id
        if not self._local_valid(pending, self.clock()):
            return False
        try:
            current, _ = self._fresh_capture(sid)
        except Exception as error:
            now = self.clock()
            if self._pending.get(sid) is not pending or self._enabled.get(sid) != pending.held:
                self._failure(sid, "PENDING_RETIRED", pending.phase, pending=pending)
            else:
                self._failure(sid, "CAPTURE_FAILED", pending.phase, self._capture_reason(error), pending=pending)
            return False
        # External IO can consume the remaining lease or synchronously retire
        # the request. Never adopt its result using the pre-capture clock.
        if current != pending.held:
            self._failure(sid, "STAMP_CHANGED", pending.phase, pending=pending)
            return False
        if not self._local_valid(pending, self.clock()):
            return False
        return True

    def focus(self, request, callback):
        self._assert_ui()
        if not _request_valid(request, self.clock()) or not callable(callback):
            return False
        sid = request.event.scope.session_id
        if self._disposed or sid not in self._enabled or sid in self._pending or request.token in self._attempted:
            # 2026-11-19 微信店 FOCUS_START_REJECTED 根因观测：非门控落日志，
            # 区分 disabled/残留 pending/token 重放三种早期拒绝。
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[store_focus] focus_early_reject sid={} disposed={} enabled={} pending={} attempted={}",
                    sid[:12], self._disposed, sid in self._enabled, sid in self._pending,
                    request.token in self._attempted)
            except Exception:
                pass
            return False
        pending = None
        try:
            held, profile = self._fresh_capture(sid)
            if held != self._enabled.get(sid) or (held[0], held[1]) != (request.event.scope, request.event.generation):
                # 2026-11-19 微信店 FOCUS_START_REJECTED 根因观测。
                try:
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning(
                        "[store_focus] focus_stamp_changed sid={} held_match={} scope_match={} "
                        "held_epoch={} cap_epoch={} cap_page={}",
                        sid[:12], held == self._enabled.get(sid),
                        (held[0], held[1]) == (request.event.scope, request.event.generation),
                        str(getattr(held[0], "document_epoch", ""))[:40],
                        str(getattr(request.event.scope, "document_epoch", ""))[:40],
                        str(getattr(held[3], "current_route_kind", ""))[:20] if len(held) > 3 and held[3] is not None else "?")
                except Exception:
                    pass
                self._failure(sid, "STAMP_CHANGED", "IDLE")
                self._retire(sid)
                return False
            if len(self._attempted) >= _MAX_FOCUS_ATTEMPTS:
                # An expired scheduler request cannot be dispatched again.
                # Keep live claims even after success, cancellation, or re-arm.
                now = self.clock()
                self._attempted = {token: expires_at for token, expires_at in self._attempted.items()
                                   if expires_at > now}
            if (sid in self._pending or request.token in self._attempted
                    or len(self._attempted) >= _MAX_FOCUS_ATTEMPTS):
                return False
            native_target = profile.get("store_sdk_target_mode") is True and request.event.scope.platform == "douyin"
            deadline = min(request.expires_at, self.clock() + 10.0)
            if native_target and event_delivery_contract(request.event) == PENDING_REPLY_CONTRACT:
                # No row click or input lease is involved in this owned, read-only SDK lookup.
                deadline = request.expires_at
            pending = _Pending(request, callback, held, copy.deepcopy(profile),
                deadline, diagnostics=self._diagnostics.get(sid))
            lease_ms = min(5000, int((pending.deadline - self.clock()) * 1000))
            if lease_ms < 1:
                # 2026-11-19 微信店 FOCUS_START_REJECTED 根因观测。
                try:
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning(
                        "[store_focus] focus_lease_too_short sid={} lease_ms={} "
                        "expires_in_ms={}", sid[:12], lease_ms,
                        int((request.expires_at - self.clock()) * 1000))
                except Exception:
                    pass
                return False
            pdd_page = request.event.scope.platform == "pinduoduo"
            # 直读（不聚焦）：拼多多官方面板候选用 ingress 的 held（/plateau/chat/list
            # 直读 + historyTailMatches 校验）替代「聚焦点击」，从根上避免目标会话
            # 不在 chatList 导致的 focus_deadline_exhausted。
            pdd_direct_read = (pdd_page and request.event.kind == "official_unreply_panel")
            script = None
            if not native_target and not pdd_page:
                script = build_focus_script(request, profile, held[5], enabled=True, lease_ms=lease_ms)
            self._pending[sid] = pending
            self._record_detail(pending, "last_action_result", None)
            self._record_detail(pending, "last_read_result", None)
            self._record_detail(pending, "last_read_checks", None)
            self._attempted[request.token] = request.expires_at  # before renderer dispatch/reentry
            if not self._valid(pending):
                self._fail(pending)
                return False
            if pdd_page or native_target:
                # Both target readers may wait for asynchronous history.
                # Keep the owned page runnable until the existing deadline.
                release = hold_owned_page_active(held[3])
                if self._pending.get(sid) is not pending:
                    release()
                    return False
                pending.release_activity = release
                if not self._local_valid(pending, self.clock()):
                    self._fail(pending)
                    return False
            if native_target:
                # SDK sends address the requested conversation directly. The
                # subsequent owned-model read proves it without a UI selection.
                pending.phase = "WAIT"
                self._record_detail(pending, "last_action_result", {"status": "SDK_TARGET_READ", "invoked": False})
                self._read(pending)
            elif pdd_direct_read:
                # 直读（不聚焦）：不点击目标会话，直接进入读取循环，用 ingress 的
                # held（/plateau/chat/list 直读 + historyTailMatches）产生 proof。
                pending.phase = "WAIT"
                self._record_detail(pending, "last_action_result", {"status": "PDD_DIRECT_READ", "invoked": False})
                self._read(pending)
            else:
                if pdd_page:
                    # Page activation and the fresh ownership check can outlast a
                    # renderer lease. Issue it once at dispatch, inside the same
                    # scheduler deadline and the original five-second action cap.
                    issued_ms = int(time.time() * 1000)
                    lease_ms = min(lease_ms, int((pending.deadline - self.clock()) * 1000))
                    if lease_ms < 1:
                        self._failure(sid, "DEADLINE_EXPIRED", pending.phase, pending=pending)
                        self._fail(pending)
                        return False
                    script = build_focus_script(request, profile, held[5], enabled=True,
                                                now_ms=issued_ms, lease_ms=lease_ms)
                    if not self._local_valid(pending, self.clock()):
                        self._fail(pending)
                        return False
                self._run_action(pending, script)
            return True
        except Exception as error:
            # 2026-11-19 微信店 FOCUS_START_REJECTED 根因观测：异常发生在
            # _pending 登记前时 _fail 不会触发，失败完全静默。
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[store_focus] focus_exception sid={} err={} pending={}",
                    sid[:12], str(error)[:120], sid in self._pending)
            except Exception:
                pass
            if pending is not None and self._pending.get(sid) is pending:
                self._fail(pending)
            return False

    def _run_action(self, pending, script):
        pending.phase, pending.serial = "ACTION", pending.serial + 1
        serial = pending.serial
        pending.held[3].runJavaScript(script, lambda raw: self._selected(pending, serial, raw))

    def _selected(self, pending, serial, raw):
        self._assert_ui()
        scope = pending.request.event.scope
        if (self._pending.get(scope.session_id) is not pending or pending.phase != "ACTION"
                or pending.serial != serial):
            return
        # Diagnostics are detached from admission: the original validation below
        # remains authoritative, including its ownership/deadline rechecks.
        self._record_action_result(pending, raw)
        if (not self._valid(pending) or type(raw) is not dict or set(raw) !=
                {"schema_version", "status", "invoked", "can_send", "reason"}
                or raw.get("schema_version") != 1 or raw.get("status") != "FOCUS_INVOKED"
                or raw.get("invoked") is not True or raw.get("can_send") is not False
                or raw.get("reason") != "FOCUS_SNAPSHOT_REQUIRED"):
            # 2026-11-26 打开列表外会话：官方面板候选可能未被页面渲染，
            # 选择脚本已通过官方 store 发起打开动作（fetch 历史 → 写入
            # chatList → 官方切换），仍未声称任何选择。等待落定后回到
            # 读取循环验证；打开失败由原 deadline 兜底，不提前判死。
            if (scope.platform == "pinduoduo" and self._valid(pending) and type(raw) is dict and set(raw) ==
                    {"schema_version", "status", "invoked", "can_send", "reason"}
                    and raw.get("schema_version") == 1 and raw.get("status") == "BLOCKED"
                    and raw.get("invoked") is False and raw.get("can_send") is False
                    and raw.get("reason") == "FOCUS_OPEN_DISPATCHED"):
                if pending.pdd_reopen_at is None:
                    pending.pdd_reopen_at = self.clock() + _PDD_REOPEN_DELAY
                pending.phase, pending.retry_at = "WAIT", self.clock() + 1.0
                return
            self._fail(pending)
            return
        if scope.platform == "pinduoduo" and pending.pdd_reopen_at is None:
            pending.pdd_reopen_at = self.clock() + _PDD_REOPEN_DELAY
        pending.phase = "WAIT"
        self._read(pending)

    def _pdd_reopen_if_stalled(self, pending, selection, target_matches, *, empty_history=False):
        if pending.pdd_reopen_at is None or pending.pdd_reopen_used:
            return False
        if pending.pdd_reopen_from is None and all(_identifier(value) for value in selection):
            pending.pdd_reopen_from = selection
        if ((target_matches and not empty_history) or (not target_matches
                and pending.pdd_reopen_from is not None and pending.pdd_reopen_from != selection)):
            pending.pdd_reopen_used = True
            return False
        now = self.clock()
        lease_ms = min(5000, int((pending.deadline - now) * 1000))
        if pending.pdd_reopen_from is None or now < pending.pdd_reopen_at or lease_ms < 1000:
            return False
        pending.pdd_reopen_used = True
        script = build_focus_script(pending.request, pending.profile, pending.held[5], enabled=True,
                                    lease_ms=lease_ms, pdd_reopen_from=selection)
        if self._local_valid(pending, self.clock()):
            self._run_action(pending, script)
        else:
            self._fail(pending)
        return True

    def _scroll_to_latest(self, pending):
        """View-only: normalize the native message viewport to the latest message.

        Runs the scroll script, then re-enters the read loop. Never changes
        data, the composer, attachments or sends. The subsequent unchanged
        reader independently proves at_latest; the scroll result is not proof.
        """
        if not self._valid(pending):
            self._fail(pending)
            return
        pending.need_scroll = False
        pending.phase = "SCROLL"
        try:
            pending.held[3].runJavaScript(_SCROLL_TO_LATEST_SCRIPT,
                lambda raw, p=pending: self._scroll_done(p, raw))
        except Exception:
            self._fail(pending)

    def _scroll_done(self, pending, raw):
        sid = pending.request.event.scope.session_id
        if self._pending.get(sid) is not pending or pending.phase != "SCROLL":
            return
        if not self._valid(pending):
            self._fail(pending)
            return
        # Give the virtualized list a brief moment to commit the tail window,
        # then re-enter the unchanged read loop. at_latest is proven by the
        # reader, never by the scroll result.
        pending.phase = "WAIT"
        pending.retry_at = self.clock() + 0.15

    def _read(self, pending):
        if not self._valid(pending):
            self._fail(pending)
            return
        pending.phase, pending.serial = "READ", pending.serial + 1
        serial = pending.serial
        self._record_detail(pending, "last_read_result", "PENDING")
        # Keep the most recent completed read's diagnostics if this read times out.
        try:
            event = pending.request.event
            platform = event.scope.platform
            profile = pending.profile
            if profile.get("store_sdk_target_mode") is True and platform == "douyin":
                profile = sdk_target_profile(profile, event.scope, event.message, pending.held[5])
            page = pending.held[3]
            source = {"pdd_panel_source": event.message.message_id} if _pdd_answer_panel(event) else {}
            direct_read = None
            if platform == "pinduoduo" and event.kind == "official_unreply_panel":
                direct_read = {"buyer_id": event.message.buyer_id,
                               "conversation_id": event.message.conversation_id,
                               "message_id": event.message.message_id}
            script = build_focus_snapshot_script(platform, profile, **source, direct_read=direct_read)
            callback = lambda raw: self._read_done(pending, serial, raw)
            page.runJavaScript(script, callback)
        except Exception:
            self._fail(pending)

    def _read_done(self, pending, serial, raw):
        self._assert_ui()
        sid = pending.request.event.scope.session_id
        if self._pending.get(sid) is not pending or pending.phase != "READ" or pending.serial != serial:
            return
        if not self._valid(pending):
            self._fail(pending)
            return
        try:
            scope = pending.request.event.scope
            codes = raw.get("diagnostics") if type(raw) is dict else None
            known = {"SDK_TARGET_MODEL_PENDING", "SDK_TARGET_ACCOUNT_CHANGED", "SDK_TARGET_SCHEMA_CHANGED",
                     "SDK_TARGET_ASSOCIATION_CHANGED", "SDK_TARGET_TAIL_CHANGED",
                     "SDK_TARGET_CHANGED_DURING_READ", "SDK_TARGET_MESSAGES_UNAVAILABLE",
                     "SDK_TARGET_BUYER_CHANGED", "SDK_TARGET_MESSAGE_SCOPE_CHANGED",
                     "COMPOSER_UNAVAILABLE", "MANUAL_INPUT_PRESENT",
                     "CONVERSATION_LAST_MESSAGE_UNAVAILABLE", "LATEST_MESSAGE_NOT_UNREPLIED_BUYER_TEXT",
                     "CONVERSATION_MODEL_BASELINE_UNVERIFIED", "SEND_CONTROL_UNVERIFIED",
                     _PDD_EMPTY_HISTORY}
            self._record_detail(pending, "last_read_diagnostics",
                [code if type(code) is str and code in known else "OTHER_READER_DIAGNOSTIC"
                 for code in codes[:16]] if type(codes) is list else [])
            if (pending.profile.get("store_sdk_target_mode") is True and scope.platform == "douyin"
                    and type(raw) is dict and type(raw.get("schema_version")) is int and raw["schema_version"] == 1
                    and raw.get("platform") == "douyin" and raw.get("observation_source") == "native_sdk_target"
                    and raw.get("adapter_verified") is True and raw.get("render_pending") is True
                    and raw.get("replyable") is False and raw.get("account_identity_verified") is True
                    and raw.get("account_diagnostics") == [] and type(raw.get("identity")) is dict
                    and (raw["identity"].get("shop_id"), raw["identity"].get("operator_id"))
                        == (scope.shop_id, scope.operator_id)
                    and type(raw.get("target_read_document_epoch")) is str
                    and f"{pending.held[5]}:{raw['target_read_document_epoch']}" == scope.document_epoch
                    and codes == ["SDK_TARGET_BUYER_CHANGED"]):
                self._record_detail(pending, "last_read_result", "TARGET_BUYER_UNVERIFIED")
                self._failure(sid, "TARGET_BUYER_UNVERIFIED", pending.phase, pending=pending)
                self._fail(pending)
                return
            # A dirty/lazy MobX model is not an account failure. The target
            # reader has verified the account but has not produced a baseline
            # or composer proof yet. Retry only this exact transient result,
            # within the original lease, without selecting or sending.
            if (pending.profile.get("store_sdk_target_mode") is True and scope.platform == "douyin"
                    and type(raw) is dict and type(raw.get("schema_version")) is int
                    and raw["schema_version"] == 1 and raw.get("platform") == "douyin"
                    and raw.get("observation_source") == "native_sdk_target"
                    and raw.get("adapter_verified") is True and raw.get("render_pending") is True
                    and raw.get("account_identity_verified") is True and raw.get("account_diagnostics") == []
                    and type(raw.get("identity")) is dict
                    and raw["identity"].get("shop_id") == scope.shop_id
                    and raw["identity"].get("operator_id") == scope.operator_id
                    and codes == ["SDK_TARGET_MODEL_PENDING"]):
                self._record_detail(pending, "last_read_result", "SDK_MODEL_PENDING")
                pending.sdk_pending_reads += 1
                # 2026-11-25 积压回补修复：直读重试超阈值（≈2.5s）仍模型未
                # 就绪，说明目标会话不是当前打开会话（积压场景）——降级执行
                # 会话选择脚本把会话点开，SDK 读随后指向已加载模型。一次性
                # 降级（sdk_select_dispatched 防重复选择）；选择走既有
                # _selected 校验链，成功后回到 _read。
                # 软件渲染下每次读常 >100ms，25 次会拖到 deadline 才降级、来不及
                # 点开会话，故阈值降到 12（约 1.2~2.4s），在 deadline 前留出选择窗口。
                if (pending.sdk_pending_reads >= 12 and not pending.sdk_select_dispatched
                        and self.clock() < pending.deadline):
                    pending.sdk_select_dispatched = True
                    try:
                        script = build_focus_script(pending.request, pending.profile,
                                                    pending.held[5], enabled=True,
                                                    lease_ms=max(1, int((pending.deadline - self.clock()) * 1000)))
                    except Exception:
                        pending.phase, pending.retry_at = "WAIT", self.clock() + 0.1
                        return
                    self._run_action(pending, script)
                    return
                pending.phase, pending.retry_at = "WAIT", self.clock() + 0.1
                return
            # Bypass StoreProduction's ticket admission override. This is the
            # unchanged selected-page normalization, with no core observation.
            data, snapshot = NativeAutoReplyController._snapshot(self.controller, sid, raw)
            event = pending.request.event
            answer = raw.get("pdd_panel_answer") if type(raw) is dict else None
            if (type(answer) is dict and set(answer) == {"source_message_id", "outgoing_message_id"}
                    and _pdd_answer_panel(event) and answer["source_message_id"] == event.message.message_id
                    and data.get("adapter_verified") is True and data.get("account_identity_verified") is True
                    and data.get("render_pending") is False and data.get("replyable") is False
                    and snapshot.page_ready is True
                    and (snapshot.platform, snapshot.session_id, snapshot.shop_id, snapshot.operator_id,
                         snapshot.customer_uid, snapshot.conversation_id, snapshot.page_epoch)
                        == (event.scope.platform, sid, event.scope.shop_id, event.scope.operator_id,
                            event.message.buyer_id, event.message.conversation_id, event.scope.document_epoch)):
                observed = self.clock()
                if self._local_valid(pending, observed):
                    self._finish(pending, StoreFocusAnswer(pending.request, answer["outgoing_message_id"], observed))
                else:
                    self._fail(pending)
                return
            # 2026-11-26 官方预警收尾：聚焦时刻验证帧的尾 id 交给控制器——
            # followup 检测据此区分「聚焦前已存在的平台自动回复尾」与「聚焦
            # 后新出现的商家消息」（registration-cut/pending 店铺的调度器
            # 基线为空，ticket 无法携带聚焦时刻的尾）。
            try:
                self.controller.note_focus_tail(sid,
                    ((data.get("latest_message") or {}).get("message_id")
                     if type(data) is dict else None))
            except Exception:
                pass
            self._record_detail(pending, "last_read_result", "NORMALIZED")
            scope = pending.request.event.scope
            identity = (snapshot.platform, snapshot.session_id, snapshot.shop_id, snapshot.operator_id)
            expected = pending.request.event.message
            checks = {
                "platform_matches": snapshot.platform == scope.platform,
                "session_matches": snapshot.session_id == scope.session_id,
                "shop_matches": snapshot.shop_id == scope.shop_id,
                "operator_matches": snapshot.operator_id == scope.operator_id,
                "document_matches": snapshot.page_epoch == scope.document_epoch,
                "account_verified": data.get("account_identity_verified") is True,
                "composer_empty": data.get("composer_empty") is True,
                "attachments_absent": data.get("attachments_present") is False,
                "manual_absent": snapshot.manual is False and not snapshot.draft_text,
                "customer_matches": snapshot.customer_uid == expected.buyer_id,
                "conversation_matches": snapshot.conversation_id == expected.conversation_id,
                "trigger_message_matches": snapshot.message_id == expected.message_id,
                "identity_verified": snapshot.identity_verified is True,
                "page_ready": snapshot.page_ready is True,
                "observation_complete": snapshot.observation_complete is True,
                "baseline_complete": snapshot.baseline_complete is True,
                "at_latest": snapshot.is_latest is True,
                "is_unreplied": snapshot.is_unreplied is True}
            # 2026-11-26 官方预警收尾：deadline 警告打在 _read 派发后（checks
            # 已被重置为 None），必须保留上一轮已完成读取的校验结果才能定位
            # PDD READ 死循环卡在哪一项。
            self._record_detail(pending, "last_read_checks", checks)
            if (identity != (scope.platform, scope.session_id, scope.shop_id, scope.operator_id)
                    or data.get("account_identity_verified") is not True or snapshot.page_epoch != scope.document_epoch
                    or data.get("composer_empty") is not True or data.get("attachments_present") is not False
                    or snapshot.manual is not False or snapshot.draft_text):
                self._fail(pending)
                return
            selection = (snapshot.customer_uid, snapshot.conversation_id)
            target_matches = selection == (expected.buyer_id, expected.conversation_id)
            empty_history = (scope.platform == "pinduoduo" and target_matches
                and pending.request.event.kind == "official_unreply_panel"
                and snapshot.page_ready is True and not snapshot.message_id
                and type(codes) is list and _PDD_EMPTY_HISTORY in codes)
            if self._pdd_reopen_if_stalled(pending, selection, target_matches, empty_history=empty_history):
                return
            complete = (snapshot.identity_verified is True and snapshot.page_ready is True
                and snapshot.observation_complete is True and snapshot.baseline_complete is True
                and (not pending.request.event.verified_media_kind or snapshot.source_kind == pending.request.event.verified_media_kind))
            # Rendering the action is asynchronous. Wait for a new read before
            # issuing proof. An unsettled target tail never triggers reopening.
            # The target and model tail can commit before the native scroll
            # viewport settles. Wait within the original deadline for the
            # unchanged reader to prove its position. A later official reply
            # remains ineligible rather than being mistaken for this case.
            # 2026-11-25 积压回补「拉取聊天记录」（用户授权语义）：候选锚点
            # 消息不在会话模型里且视口未到底（懒加载滞后——真机铁证：候选
            # ...936755 比 proof 锚点 ...733856 新，模型里没有那条新消息且
            # at_latest=False）→ 执行滚动拉取并重读，直到模型包含锚点或
            # deadline 超时。视口已在最新位置（at_latest=True）时模型已加载
            # 完整、锚点确实不在本会话视图——不滚动，直接产出 proof 交
            # scheduler 层判定（supersede/锚点刷新语义）。
            anchor_missing = (snapshot.message_id != expected.message_id
                              and snapshot.is_latest is not True
                              and expected.message_id not in set(
                                  data.get("baseline", {}).get("model_message_ids") or ()))
            position_pending = (snapshot.is_latest is not True
                and bool(data.get("latest_inbound"))
                and data.get("latest_inbound") == data.get("latest_message"))
            if anchor_missing:
                pending.anchor_scroll_attempts += 1
            if (not target_matches or not complete or position_pending
                    or (anchor_missing and pending.anchor_scroll_attempts <= 6)):
                pending.phase, pending.retry_at = "WAIT", self.clock() + 0.1
                # The native viewport does not always auto-scroll to the
                # latest message after selection. Normalize the view-only
                # scroll position before the next read; other failures are
                # not a scroll issue and must not trigger this action.
                # anchor_missing 同样触发滚动（滚动触发懒加载 = 拉取聊天记录）。
                pending.need_scroll = bool(target_matches and complete
                                           and (position_pending or anchor_missing))
                if anchor_missing and pending.anchor_scroll_attempts > 6:
                    self._record_detail(pending, "last_read_result", "ANCHOR_LAZY_LOAD_EXHAUSTED")
                return
            proof = StoreFocusProof(scope, pending.request.event.generation,
                StoreMessageRef(snapshot.customer_uid, snapshot.conversation_id, snapshot.message_id),
                self.clock(), account_verified=data["account_identity_verified"] is True,
                association_verified=target_matches, page_ready=snapshot.page_ready is True,
                observation_complete=complete, composer_empty=data["composer_empty"] is True,
                attachments_present=data["attachments_present"], at_latest=snapshot.is_latest,
                is_unreplied=snapshot.is_unreplied, manual=snapshot.manual)
            if not self._local_valid(pending, self.clock()):
                self._fail(pending)
                return
            self._finish(pending, proof)
        except Exception:
            self._record_detail(pending, "last_read_result", "READ_RESULT_UNVERIFIED")
            self._fail(pending)

    def _finish(self, pending, proof):
        sid = pending.request.event.scope.session_id
        if self._pending.get(sid) is not pending:
            return
        self._pending.pop(sid, None)
        pending.release_page()
        pending.callback(proof)

    def _fail(self, pending):
        sid = pending.request.event.scope.session_id
        # Field diagnosis (failure-silent, locals only): write the exact
        # read/action checks that failed, so the pinduoduo FOCUS_RECHECK_REJECTED
        # case can be pinned to a concrete check instead of the generic
        # ACCOUNT_UNVERIFIED that a fabricated fallback proof later reports.
        diagnostics = pending.diagnostics or {}
        store_trace("_focus_trace.log",
                    "FAIL sid=%s phase=%s reason=%s checks=%s action=%s diagnostics=%s" % (
                        sid, pending.phase, pending.failure_reason,
                        diagnostics.get("last_read_checks"), diagnostics.get("last_action_result"),
                        diagnostics.get("last_read_diagnostics", [])))
        # 2026-11-26 官方预警收尾：trace 文件需 VUTIDE_STORE_TRACE 门控，生产
        # 拿不到 PDD FOCUS 失败证据（真机 DEADLINE_EXPIRED 无处可查）。对
        # deadline 类失败加 app.log 节流 warning，透出读取校验快照。
        if pending.failure_reason in {"DEADLINE_EXPIRED", "REQUEST_EXPIRED"}:
            try:
                import time as _t
                last = getattr(type(self), "_fail_warn_last", None)
                if last is None:
                    last = {}
                    type(self)._fail_warn_last = last
                now = _t.monotonic()
                if now - last.get(sid, 0.0) >= 30.0:
                    last[sid] = now
                    scope = pending.request.event.scope
                    from utils.logger_loguru import get_logger
                    checks = diagnostics.get("last_read_checks") or {}
                    get_logger(__name__).warning(
                        "[focus] deadline sid={} platform={} phase={} result={} failed_checks={} action={} reader_codes={}",
                        sid[:12], scope.platform, pending.phase, diagnostics.get("last_read_result"),
                        [name for name, passed in checks.items() if not passed], diagnostics.get("last_action_result"),
                        diagnostics.get("last_read_diagnostics", []))
            except Exception:
                pass
        if self._pending.get(sid) is pending and pending.failure_reason is None:
            self._failure(sid, "LOCAL_REVOKED", pending.phase, pending=pending)
        if pending.failure_reason in {"DEADLINE_EXPIRED", "REQUEST_EXPIRED", "TARGET_BUYER_UNVERIFIED"}:
            self._finish(pending, StoreFocusFailure(pending.request, pending.failure_reason))
        else:
            self._finish(pending, StoreFocusProof(pending.request.event.scope, pending.request.event.generation,
                pending.request.event.message, self.clock()))

    def cancel(self, request):
        self._assert_ui()
        if type(request) is StoreFocusRequest:
            sid = request.event.scope.session_id
            pending = self._pending.get(sid)
            if pending is not None and pending.request is request:
                self._failure(sid, "PENDING_RETIRED", pending.phase, pending=pending)
                self._pending.pop(sid, None)
                pending.release_page()

    def tick(self):
        self._assert_ui()
        for sid, pending in tuple(self._pending.items()):
            diagnostic = self._diagnostics.get(sid)
            if diagnostic is pending.diagnostics:
                diagnostic["idle_local_checks"] = min(1000000000, diagnostic["idle_local_checks"] + 1)
            now = self.clock()
            if not self._local_valid(pending, now):
                self._fail(pending)
                if (self._diagnostics.get(sid) is pending.diagnostics
                        and pending.failure_reason not in {"DEADLINE_EXPIRED", "REQUEST_EXPIRED"}):
                    self._enabled.pop(sid, None)
            elif pending.phase == "WAIT" and now >= pending.retry_at:
                if pending.need_scroll:
                    self._scroll_to_latest(pending)
                else:
                    self._read(pending)

    def dispose(self):
        self._assert_ui()
        self._disposed = True
        scheduler = self.controller.scheduler
        if getattr(scheduler, "douyin_pending_reader_enabled", None) == self._native_reader_enabled:
            scheduler.douyin_pending_reader_enabled = None
        self.timer.stop()
        pending, self._pending = self._pending, {}
        self._enabled.clear()
        self._attempted.clear()
        for work in pending.values():
            work.release_page()
