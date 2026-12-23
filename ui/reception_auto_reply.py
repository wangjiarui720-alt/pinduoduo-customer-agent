"""Qt orchestration for explicitly armed, already-owned reception pages.

Only an injected transport touches a page. AI workers receive immutable core
jobs; every browser call and send reservation/completion stays on the UI thread.
The default transport has no production selector guesses and therefore reports
an unverified adapter until the host supplies an evidence-backed profile.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
import math
from dataclasses import replace

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.reception_auto_reply import (PreparedReply, ReplyOutcome, ReceptionAutoReply, ReceptionSnapshot,
                                       SendAdapterResult, SendReservation)
from core import reception_dom
from core.reception_dom import (build_sdk_send_outcome_script, build_send_script, build_snapshot_script, confirm_outbound,
                                normalize_send_result, normalize_snapshot)
from ui.reception_workers import CancellableReceptionThread


_DOUYIN_SDK_CONFIRMATION_SECONDS = 30.0
_SDK_TRANSPORT_CODES = frozenset('''EXPECTED_SNAPSHOT_OR_TEXT_INVALID SDK_MODE_UNSUPPORTED SDK_SEND_NONCE_ALREADY_CONSUMED
SDK_OFFICIAL_WORKSPACE_REQUIRED SDK_PROFILE_UNVERIFIED SDK_SEND_NOT_APPROVED
SDK_SEND_LEASE_EXPIRED SDK_SEND_TEXT_INVALID SDK_SEND_CONTEXT_CHANGED
SDK_DISCOVERY_BUDGET_EXHAUSTED SDK_DISCOVERY_UNVERIFIED SDK_MULTIPLE_SERVICE_OWNERS
SDK_MODERN_SERVICE_NOT_FOUND SDK_SERVICE_CHANGED SDK_NONCE_STATE_UNAVAILABLE
SDK_NONCE_BUDGET_EXHAUSTED SDK_CONVERSATION_NOT_SENDABLE SDK_CHECK_UNVERIFIED
SDK_CHECK_UNCERTAIN SDK_CONTEXT_CHANGED_AFTER_CHECK SDK_SERVICE_CHANGED_AFTER_CHECK
SDK_SEND_DISPATCHED SDK_SEND_UNCERTAIN SDK_NATIVE_CONTEXT_PATH_UNVERIFIED
SDK_NATIVE_CONTEXT_INSTANCE_REQUIRED SDK_NATIVE_CONTEXT_SHAPE_CHANGED
SDK_NATIVE_CONTEXT_REQUIRED SDK_SEND_PREFLIGHT_TIMEOUT SDK_SEND_PREFLIGHT_UNVERIFIED
SDK_HISTORY_INITIALIZATION_FAILED SDK_INITIALIZATION_PENDING'''.split())
_SDK_CONTEXT_STAGES = {
    ("BLOCKED", "SDK_SEND_CONTEXT_CHANGED"): {"BEFORE_DISCOVERY", "AFTER_DISCOVERY", "BEFORE_NONCE"},
    ("SENT_UNVERIFIED", "SDK_CONTEXT_CHANGED_AFTER_CHECK"): {"AFTER_PLATFORM_CHECK"},
}
_SDK_CONTEXT_DETAILS = frozenset("""
    SNAPSHOT_UNAVAILABLE SNAPSHOT_INVALID ACCOUNT_UNVERIFIED PAGE_NOT_READY BASELINE_INVALID SOURCE_INVALID
    EXPECTED_INVALID ACCOUNT_CHANGED CONVERSATION_CHANGED DOCUMENT_CHANGED SOURCE_CHANGED MODEL_CHANGED
    ROUTE_CHANGED LEASE_EXPIRED TARGET_HISTORY_LOADING
""".split())
_PDD_NATIVE_REJECTIONS = frozenset({
    "SEND_PREFLIGHT_CHANGED", "SEND_DISPATCH_LEASE_EXPIRED", "SEND_PROFILE_OR_TEXT_INVALID",
    "SEND_CONTEXT_CHANGED_AFTER_INPUT", "COMPOSER_UNAVAILABLE", "SEND_CONTROL_UNVERIFIED",
    "SEND_ATTEMPT_LIMIT", "SEND_NATIVE_CONTEXT_CHANGED", "SEND_NATIVE_FOCUS_UNAVAILABLE",
    "SEND_NATIVE_CANCELLED",
})
_PDD_PREFLIGHT_DETAILS = frozenset({
    "PDD_SEND_ACCOUNT_CHANGED", "PDD_SEND_CONVERSATION_CHANGED", "PDD_SEND_DOCUMENT_CHANGED",
    "PDD_SEND_TAIL_CHANGED", "PDD_SEND_HISTORY_CHANGED", "PDD_SEND_DRAFT_OR_ATTACHMENT",
    "PDD_SEND_CONTROL_UNAVAILABLE", "PDD_SEND_SNAPSHOT_UNVERIFIED",
})
_PDD_NATIVE_CANCEL_STAGES = frozenset({"BEFORE_PREPARE", "WAIT_PREPARE", "BEFORE_NATIVE_INPUT"})
_PDD_NATIVE_CANCEL_REASONS = frozenset({
    "authorization_revoked", "owned_browser_input_changed", "SEND_NATIVE_PREPARE_UNAVAILABLE",
    "SEND_NATIVE_TIMEOUT", "SEND_NATIVE_INPUT_UNCERTAIN",
})
_SEND_TRANSPORT_CODES = _SDK_TRANSPORT_CODES | _PDD_NATIVE_REJECTIONS


def effective_session(host, core, sid):
    """Overlay only the current verified pilot's run switch; never persist it."""
    record = host.registry.get(sid)
    if type(record) is not dict:
        return record
    active = getattr(core, "pilot_active", None)
    binding = getattr(core, "pilot_binding_valid", None)
    if callable(active):
        try:
            is_active = active(sid)
            if type(is_active) is not bool:
                raise ValueError("pilot_state_unverified")
            if is_active is True:
                result = dict(record)
                result["auto_reply_enabled"] = (record.get("platform") == "douyin" and callable(binding)
                    and binding(sid, record.get("platform"), record.get("shop_id"), record.get("user_id")) is True)
                return result
        except Exception:
            result = dict(record)
            result["auto_reply_enabled"] = False
            return result
    return record


def store_enable_guard_reason(host, core, sid):
    """Guard new admissions using a stable verified store binding.

    This deliberately does not inspect or stop an already active send. The
    existing receipt path may need to finish while its durable guard is held.
    A missing capability, malformed identity, DB error or non-boolean answer
    cannot be interpreted as an unguarded store.
    """
    try:
        record = host.registry.get(sid)
        # A selected single-shop pilot keeps every other store disabled in
        # this host, even if an ordinary bulk-start or direct enable occurs.
        if (getattr(host, "_pilot_guard_token", None) is not None
                and getattr(host, "_pilot_guard_sid", "") != sid):
            return "PILOT_OTHER_STORE_DISABLED"
        if (type(sid) is not str or not sid or type(record) is not dict
                or record.get("session_id") != sid or record.get("identity_verified") is not True
                # 2026-11-18 快语/微信小店接入：内嵌页契约平台加入 enable
                # guard 白名单（否则卡片 AI 开关回弹，用户实测）。
                # 2026-11-20 小红书接入骨架：同批纳入。
                or record.get("platform") not in {"douyin", "pinduoduo", "kuaishou", "weixin_store", "xiaohongshu"}
                or type(record.get("shop_id")) is not str or not record["shop_id"].strip()):
            return "STORE_GUARD_IDENTITY_UNVERIFIED"
        active = getattr(core, "pilot_active", None)
        is_pilot = False
        if callable(active):
            is_pilot = active(sid)
            if type(is_pilot) is not bool:
                return "STORE_GUARD_UNAVAILABLE"
        if is_pilot:
            query = getattr(core, "pilot_guarded", None)
            if not callable(query) or record["platform"] != "douyin" or type(record.get("user_id")) is not str:
                return "STORE_GUARD_UNAVAILABLE"
            result = query(sid, record["platform"], record["shop_id"], record["user_id"])
        else:
            query = getattr(core, "store_guarded", None)
            if not callable(query):
                return "STORE_GUARD_UNAVAILABLE"
            result = query(record["platform"], record["shop_id"])
        if result is True:
            return "STORE_DELIVERY_UNVERIFIED"
        return "" if result is False else "STORE_GUARD_UNAVAILABLE"
    except Exception:
        return "STORE_GUARD_UNAVAILABLE"

def _safe_send_diagnostic(raw):
    """Fixed vocabulary only: never log customer text, IDs or platform errors."""
    if type(raw) is not dict:
        return 'INVALID_RESULT', 'OTHER'
    status = raw.get('status')
    if type(status) is not str or status not in ('BLOCKED', 'CANCELLED', 'SENT_UNVERIFIED'):
        status = 'OTHER'
    diagnostics = raw.get('diagnostics')
    if type(diagnostics) is not list or len(diagnostics) != 1:
        return status, 'OTHER'
    code = diagnostics[0]
    return status, code if type(code) is str and code in _SEND_TRANSPORT_CODES else 'OTHER'


def _safe_sdk_context_trace(raw, status, code):
    """Project SDK context detail onto fixed labels for the transport trace."""
    stages = _SDK_CONTEXT_STAGES.get((status, code))
    if not stages:
        return {}
    stage, detail = raw.get("context_stage"), raw.get("context_detail")
    if type(stage) is not str or stage not in stages or type(detail) is not str or detail not in _SDK_CONTEXT_DETAILS:
        return {"context_stage": "UNREPORTED", "context_detail": "UNREPORTED"}
    return {"context_stage": stage, "context_detail": detail}


def _safe_pdd_preflight_detail(raw):
    if _safe_send_diagnostic(raw) != ("BLOCKED", "SEND_PREFLIGHT_CHANGED"):
        return "NONE"
    detail = raw.get("preflight_detail")
    return detail if type(detail) is str and detail in _PDD_PREFLIGHT_DETAILS else "UNREPORTED"


def _safe_pdd_native_cancel_trace(raw, status, code):
    """Only log local cancellations that the transport verified before input."""
    if (status, code) != ("BLOCKED", "SEND_NATIVE_CANCELLED") or raw.get("verified_not_sent") is not True:
        return {}
    stage, reason = raw.get("cancel_stage"), raw.get("reason")
    if type(stage) is not str or stage not in _PDD_NATIVE_CANCEL_STAGES:
        stage = "UNREPORTED"
    if type(reason) is not str or reason not in _PDD_NATIVE_CANCEL_REASONS:
        reason = "UNREPORTED"
    return {"cancel_stage": stage, "cancel_reason": reason}


def _sdk_local_rejection(script):
    """Recognize only the builder's fixed JSON rejection, before JS is queued."""
    if type(script) is not str or not 2 <= len(script) <= 1024:
        return None
    expression = script.strip()
    if not expression.startswith('(') or not expression.endswith(')'):
        return None
    try:
        result = json.loads(expression[1:-1])
    except (ValueError, TypeError):
        return None
    if (type(result) is not dict or set(result) != {'status', 'submitted', 'confirmed', 'diagnostics'}
            or result['status'] != 'BLOCKED' or result['submitted'] is not False or result['confirmed'] is not False
            or type(result['diagnostics']) is not list or len(result['diagnostics']) != 1
            or type(result['diagnostics'][0]) is not str
            or result['diagnostics'][0] not in {'EXPECTED_SNAPSHOT_OR_TEXT_INVALID',
                                                'SDK_PROFILE_UNVERIFIED', 'SDK_SEND_NOT_APPROVED'}):
        return None
    return {**result, 'side_effect_started': False, 'verified_not_sent': True}


def _douyin_initialization_not_sent(raw, nonce, expected):
    if (set(raw) != {"status", "submitted", "confirmed", "diagnostics", "dispatch_nonce", "before_sdk_call"}
            or raw["status"] != "BLOCKED" or raw["submitted"] is not False or raw["confirmed"] is not False
            or raw["diagnostics"] != ["SDK_INITIALIZATION_PENDING"] or raw["dispatch_nonce"] != nonce):
        return False
    try:
        scope = {key: expected["identity"][key] for key in ("shop_id", "operator_id", "customer_id", "conversation_id")}
        scope["document_epoch"] = expected["baseline"]["document_epoch"]
        scope["source_message_id"] = expected["latest_inbound"]["message_id"]
    except (KeyError, TypeError):
        return False
    return all(type(value) is str and value for value in scope.values()) and raw["before_sdk_call"] == scope


class OwnedPageTransport:
    """Callback transport; it never discovers another browser or platform page."""

    def __init__(self, *, authorized=None, react_poll_ms=25, react_timeout=1.0,
                 operation_timeout=5.0, clock=time.monotonic):
        self.authorized = authorized
        self.react_poll_ms = max(20, min(50, int(react_poll_ms)))
        self.react_timeout = max(0.01, min(1.0, float(react_timeout)))
        self.operation_timeout = max(0.01, min(5.0, float(operation_timeout)))
        self._sdk_preflight_read_timeout = self.operation_timeout
        self.clock = clock

    def _sdk_preflight_read_budget(self):
        value = self._sdk_preflight_read_timeout
        if type(value) not in (int, float) or not math.isfinite(value):
            return self.operation_timeout
        return max(self.operation_timeout, min(30.0, value))

    def snapshot(self, page, session, profile, callback):
        script = build_snapshot_script(session["platform"], profile)
        if session["platform"] == "pinduoduo":
            self._pdd_read(page, script, callback)
        else:
            page.runJavaScript(script, callback)

    def _pdd_read(self, page, script, callback):
        from ui.reception_native_input import hold_owned_page_active
        release = hold_owned_page_active(page)
        QTimer.singleShot(max(1, int(self.operation_timeout * 1000)), release)
        def received(raw):
            release()
            callback(raw)
        try:
            page.runJavaScript(script, received)
        except Exception:
            release()
            raise

    def confirm(self, page, session, profile, expected, text, callback):
        if session["platform"] == "pinduoduo":
            self._pdd_read(page, reception_dom.build_pdd_confirmation_script(expected, text, profile), callback)
        else:
            self.snapshot(page, session, profile, callback)

    def send(self, page, session, profile, expected, text, callback, *, authorized=None, dispatch_nonce=None,
             before_dispatch=None):
        protocol = reception_dom.send_protocol(session["platform"], profile)
        verified, _ = reception_dom.validate_profile(
            profile if profile is not None else reception_dom.DEFAULT_PROFILES.get(session["platform"]))
        if protocol != "native_sdk_v1" and verified is not None and verified.get("read_only") is True:
            # 只读 profile（小红书 CDP 托管、抖音默认只读等）绝不能把通用 DOM
            # 脚本交给页面执行：本地即拒，并显式声明「可证明没有排入渲染器命令」
            # (verified_not_sent)，避免收尾把本地拒绝记成 SENT_UNVERIFIED 保护行。
            callback({"status": "BLOCKED", "submitted": False, "confirmed": False,
                      "side_effect_started": False, "verified_not_sent": True,
                      "diagnostics": ["READ_ONLY_PROFILE_CANNOT_SEND"]})
            return
        if protocol == "native_sdk_v1":
            options = {} if before_dispatch is None else {"before_dispatch": before_dispatch}
            self._send_douyin_sdk(page, session, profile, expected, text, callback, authorized, dispatch_nonce,
                                  **options)
            return
        if before_dispatch is not None:
            callback({"status": "BLOCKED", "submitted": False, "confirmed": False,
                      "side_effect_started": False, "verified_not_sent": True,
                      "diagnostics": ["SDK_SEND_PREFLIGHT_UNVERIFIED"]})
            return  # A staged SDK request cannot become another send protocol.
        if protocol == "single":
            if session["platform"] == "pinduoduo":
                self._send_pdd_native(page, session, profile, expected, text, callback, authorized)
                return
            if session["platform"] == "kuaishou":
                self._send_kuaishou_two_phase(page, session, profile, expected, text, callback, dispatch_nonce)
                return
            page.runJavaScript(build_send_script(session["platform"], expected, text, profile), callback)
            return
        if protocol != "two_phase_react":
            callback({"status": "BLOCKED", "submitted": False, "confirmed": False,
                      "diagnostics": ["unsupported_send_protocol"]})
            return
        self._send_two_phase(page, session, profile, expected, text, callback, authorized)

    def _send_douyin_sdk(self, page, session, profile, expected, text, callback, authorized, dispatch_nonce,
                         before_dispatch=None):
        nonce = dispatch_nonce if (isinstance(dispatch_nonce, str)
                                   and re.fullmatch(r"[0-9a-f]{32}", dispatch_nonce)) else uuid.uuid4().hex
        read_budget = self._sdk_preflight_read_budget()
        deadline = self.clock() + read_budget
        stage = "PREFLIGHT"
        probes = 0

        def permitted():
            try:
                return ((authorized is not None or self.authorized is not None)
                        and (authorized is None or authorized() is True)
                        and (self.authorized is None or self.authorized(session["session_id"], page) is True))
            except Exception:
                return False

        def block(code, **detail):
            nonlocal stage
            if stage in {"PREFLIGHT", "WAIT_HISTORY"}:
                stage = "DONE"
                # Python has not queued any renderer command that can send.
                callback({"status": "BLOCKED", "submitted": False, "confirmed": False,
                          "side_effect_started": False, "verified_not_sent": True,
                          "diagnostics": [code], **detail})

        def received(raw):
            nonlocal stage
            if stage != "SEND":
                return
            stage = "DONE"
            if type(raw) is dict:
                raw = dict(raw)
                raw.pop("verified_not_sent", None)
                # The owned script issues this scoped receipt only before touching
                # the SDK. Generic rejections and already consumed nonces stay unknown.
                if (before_dispatch is not None and
                        _douyin_initialization_not_sent(raw, nonce, expected) and permitted()):
                    raw.update(verified_not_sent=True, side_effect_started=False)
            callback(raw)

        def preflight_received(raw, attempt):
            nonlocal stage
            if stage != "PREFLIGHT" or attempt != probes:
                return
            if self.clock() >= deadline:
                block("SDK_SEND_PREFLIGHT_TIMEOUT")
                return
            if (type(raw) is not dict or raw.get("status") != "READY" or raw.get("submitted") is not False
                    or raw.get("confirmed") is not False or raw.get("dispatch_nonce") != nonce
                    or raw.get("diagnostics") != ["SDK_SEND_PREFLIGHT_READY"]):
                status, code = _safe_send_diagnostic(raw)
                context = _safe_sdk_context_trace(raw, status, code)
                waiting_on_native_read = (
                    code == "SDK_SEND_CONTEXT_CHANGED" and context == {
                        "context_stage": "BEFORE_DISCOVERY", "context_detail": "TARGET_HISTORY_LOADING"}
                    or code == "SDK_INITIALIZATION_PENDING" and raw.get("diagnostics") == [code])
                if (waiting_on_native_read and status == "BLOCKED" and raw.get("submitted") is False
                        and raw.get("confirmed") is False and raw.get("dispatch_nonce") == nonce and probes < 3):
                    stage = "WAIT_HISTORY"
                    remaining = max(0.0, deadline - self.clock())
                    # Try a brief refresh first. A slow history load may use
                    # half the remaining budget before the last read.
                    delay = min(0.5, remaining / 3) if probes == 1 else remaining / 2
                    QTimer.singleShot(max(1, int(delay * 1000)), lambda: probe_page(attempt))
                    return
                block(code if status == "BLOCKED" and code != "OTHER" else "SDK_SEND_PREFLIGHT_UNVERIFIED", **context)
                return
            try:
                script = build_send_script(session["platform"], expected, text, profile, dispatch_nonce=nonce)
            except Exception:
                block("SDK_SEND_PREFLIGHT_UNVERIFIED")
                return
            local_rejection = _sdk_local_rejection(script)
            if local_rejection is not None:
                block(local_rejection["diagnostics"][0])
                return
            if self.clock() >= deadline:
                block("SDK_SEND_PREFLIGHT_TIMEOUT")
                return
            if not permitted():
                block("authorization_revoked")
                return
            if before_dispatch is not None:
                try:
                    if before_dispatch() is not True:
                        block("authorization_revoked")
                        return
                except Exception:
                    block("authorization_revoked")
                    return
            stage = "SEND"
            try:
                page.runJavaScript(script, received)
            except Exception:
                received(None)

        def probe_page(previous):
            nonlocal stage, probes
            if previous != probes or stage != ("WAIT_HISTORY" if previous else "PREFLIGHT"):
                return
            if self.clock() >= deadline:
                block("SDK_SEND_PREFLIGHT_TIMEOUT")
                return
            if not permitted():
                block("authorization_revoked")
                return
            probes += 1
            attempt = probes
            stage = "PREFLIGHT"
            try:
                probe = reception_dom.build_sdk_send_preflight_script(
                    session["platform"], expected, text, profile, dispatch_nonce=nonce)
                local_rejection = _sdk_local_rejection(probe)
                if local_rejection is not None:
                    block(local_rejection["diagnostics"][0])
                    return
                page.runJavaScript(probe, lambda raw: preflight_received(raw, attempt))
            except Exception:
                block("SDK_SEND_PREFLIGHT_UNVERIFIED")

        QTimer.singleShot(max(1, int(read_budget * 1000)), lambda: block("SDK_SEND_PREFLIGHT_TIMEOUT"))
        probe_page(0)

    def _send_kuaishou_two_phase(self, page, session, profile, expected, text, callback, dispatch_nonce):
        # 2026-11-22 快语两步发送：QtWebEngine.runJavaScript 不 await Promise
        # （实测返回空 dict），且 execCommand 填入后 React 受控状态（「发送 Enter」
        # 按钮 disabled）异步翻 false，无法单脚本同步完成。拆 prepare（前置校验
        # + 填入编辑器）与 commit（组合点击）两次同步 runJavaScript，中间 QTimer
        # 延迟让 React 同步按钮状态后再点。
        from core.reception_dom import build_kuaishou_send_prepare_script, build_kuaishou_send_commit_script
        nonce = dispatch_nonce if (isinstance(dispatch_nonce, str)
                                   and re.fullmatch(r"[0-9a-f]{32}", dispatch_nonce)) else uuid.uuid4().hex
        done = False

        def finish(receipt):
            nonlocal done
            if done:
                return
            done = True
            callback(receipt)

        def commit():
            if done:
                return
            try:
                page.runJavaScript(
                    build_kuaishou_send_commit_script(session["platform"], expected, text, profile,
                                                      dispatch_nonce=nonce), received)
            except Exception:
                finish({"status": "BLOCKED", "submitted": False, "confirmed": False,
                        "diagnostics": ["SEND_COMMIT_UNAVAILABLE"]})

        def received(raw):
            if done:
                return
            if type(raw) is not dict:
                finish(raw)
                return
            receipt = dict(raw)
            if receipt.get("status") == "PREPARED":
                # 让出主线程 350ms，等 React 把发送按钮 disabled 翻 false 再点。
                QTimer.singleShot(350, commit)
                return
            finish(receipt)

        try:
            script = build_kuaishou_send_prepare_script(session["platform"], expected, text, profile,
                                                        dispatch_nonce=nonce)
        except Exception as _exc:
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[kuaishou_send] prepare_build_failed sid={} err={} expected_keys={}",
                    session["session_id"][:12], repr(_exc)[:160],
                    list(expected.keys()) if type(expected) is dict else type(expected).__name__)
            except Exception:
                pass
            finish({"status": "BLOCKED", "submitted": False, "confirmed": False,
                    "diagnostics": ["SEND_PREPARE_UNAVAILABLE"]})
            return
        local_rejection = _sdk_local_rejection(script)
        if local_rejection is not None:
            finish(local_rejection)
            return
        try:
            page.runJavaScript(script, received)
        except Exception as _exc:
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[kuaishou_send] prepare_runjs_failed sid={} err={}",
                    session["session_id"][:12], repr(_exc)[:160])
            except Exception:
                pass
            finish({"status": "BLOCKED", "submitted": False, "confirmed": False,
                    "diagnostics": ["SEND_PREPARE_UNAVAILABLE"]})

    def _send_pdd_native(self, page, session, profile, expected, text, callback, authorized):
        from ui.reception_native_input import owned_input_target, send_owned_enter, hold_owned_page_active

        nonce = uuid.uuid4().hex
        deadline = self.clock() + self.operation_timeout
        state = {"done": False, "key_started": False, "stage": "BEFORE_PREPARE"}
        release_activity = lambda: None
        def permitted():
            try:
                return ((authorized is not None or self.authorized is not None)
                        and (authorized is None or authorized() is True)
                        and (self.authorized is None or self.authorized(session["session_id"], page) is True))
            except Exception:
                return False

        def abort():
            try:
                page.runJavaScript(reception_dom.build_pdd_native_input_result_script(nonce, abort=True), lambda _: None)
            except Exception:
                pass

        def finish(raw):
            if state["done"]:
                return
            state["done"] = True
            release_activity()
            receipt = dict(raw) if type(raw) is dict else {}
            receipt.pop("verified_not_sent", None)
            diagnostics = receipt.get("diagnostics")
            if (receipt.get("status") == "BLOCKED" and receipt.get("submitted") is False
                    and receipt.get("side_effect_started") is False and receipt.get("dispatch_nonce") == nonce
                    and isinstance(diagnostics, list) and len(diagnostics) == 1
                    and type(diagnostics[0]) is str and diagnostics[0] in _PDD_NATIVE_REJECTIONS):
                receipt["verified_not_sent"] = True
            callback(receipt)

        def stop(reason):
            if not state["key_started"]:
                abort()
                # Python never invoked native input. A late prepare can only
                # fill a draft, and is cancelled again by prepared().
                finish({"status":"BLOCKED", "submitted":False, "confirmed":False,
                        "side_effect_started":False, "dispatch_nonce":nonce,
                        "diagnostics":["SEND_NATIVE_CANCELLED"], "reason":reason, "cancel_stage":state["stage"]})
            else:
                finish({"status":"SENT_UNVERIFIED", "submitted":True, "confirmed":False,
                        "diagnostics":[reason]})

        def received(raw):
            if state["done"]:
                return
            if (type(raw) is dict and raw.get("dispatch_nonce") == nonce
                    and raw.get("status") in {"BLOCKED", "SENT_UNVERIFIED"}):
                finish(raw)
            elif self.clock() >= deadline:
                stop("SEND_NATIVE_RECEIPT_UNAVAILABLE")
            else:
                QTimer.singleShot(25, read_result)

        def read_result():
            if state["done"]:
                return
            try:
                page.runJavaScript(reception_dom.build_pdd_native_input_result_script(nonce), received)
            except Exception:
                stop("SEND_NATIVE_RECEIPT_UNAVAILABLE")

        def commit():
            if state["done"] or state["key_started"]:
                return
            if not permitted():
                stop("authorization_revoked")
                return
            try:
                if owned_input_target(page) != target:
                    stop("owned_browser_input_changed")
                    return
                # Under Qt event-loop stalls this zero-delay commit can run
                # before the deadline callback, even after the deadline.
                if state["done"] or state["key_started"]:
                    return
                if self.clock() >= deadline:
                    stop("SEND_NATIVE_TIMEOUT")
                    return
                state["key_started"] = True
                send_owned_enter(page, target)
                QTimer.singleShot(25, read_result)
            except Exception:
                stop("SEND_NATIVE_INPUT_UNCERTAIN")

        def prepared(raw):
            if state["done"]:
                abort()
                return
            if (type(raw) is dict and raw.get("status") == "PREPARED_NATIVE_INPUT"
                    and raw.get("dispatch_nonce") == nonce and raw.get("submitted") is False
                    and raw.get("side_effect_started") is False and raw.get("diagnostics") == []):
                state["stage"] = "BEFORE_NATIVE_INPUT"
                QTimer.singleShot(0, commit)
            else:
                abort()
                finish(raw)

        if not permitted():
            stop("authorization_revoked")
            return
        # The builder can reject an unverified snapshot entirely in Python.
        # Recognize only its fixed rejection before acquiring a page activity
        # hold or queueing any renderer script; only then is NOT_SENT proven.
        try:
            script = build_send_script("pinduoduo", expected, text, profile, dispatch_nonce=nonce)
        except Exception:
            stop("SEND_NATIVE_PREPARE_UNAVAILABLE")
            return
        local_rejection = _sdk_local_rejection(script)
        if local_rejection is not None:
            state["done"] = True
            callback(local_rejection)
            return
        try:
            target = owned_input_target(page)
            release_activity = hold_owned_page_active(page)
            QTimer.singleShot(max(1, int(self.operation_timeout * 1000)),
                              lambda: None if state["done"] else stop("SEND_NATIVE_TIMEOUT"))
            state["stage"] = "WAIT_PREPARE"
            page.runJavaScript(script, prepared)
        except Exception:
            stop("SEND_NATIVE_PREPARE_UNAVAILABLE")

    def _send_two_phase(self, page, session, profile, expected, text, callback, authorized):
        """Yield between React input and click; each delayed step is revocable.

        Once runJavaScript is queued, Python cannot physically recall that IPC.
        DOM guards/lease validate the final transaction; callback results are not
        platform delivery confirmation.
        """
        state = {"operation_id": "", "done": False, "started": self.clock(), "prepared_at": None,
                 "commit_inflight": False}

        def permitted():
            try:
                return ((authorized is not None or self.authorized is not None)
                        and (authorized is None or authorized() is True)
                        and (self.authorized is None or self.authorized(session["session_id"], page) is True))
            except Exception:
                return False

        def abort():
            if state["operation_id"]:
                try:
                    page.runJavaScript(reception_dom.build_send_abort_script(
                        session["platform"], state["operation_id"], profile), lambda _: None)
                except Exception:
                    pass  # Best effort; never claim that queued work was recalled.

        def finish(raw, *, cleanup=False):
            if state["done"]:
                return
            state["done"] = True
            if cleanup:
                abort()
            callback(raw)

        def blocked(reason):
            unknown = state["commit_inflight"]
            finish({"status": "SENT_UNVERIFIED" if unknown else "BLOCKED", "submitted": unknown,
                    "confirmed": False, "diagnostics": [reason]}, cleanup=not unknown)

        def expired():
            now = self.clock()
            return (now - state["started"] >= self.operation_timeout
                    or (state["prepared_at"] is not None
                        and now - state["prepared_at"] >= self.react_timeout))

        def commit_result(raw):
            if state["done"]:
                return
            if isinstance(raw, dict) and raw.get("submitted") is True:
                # The renderer result wins over a later authorization change.
                # Pausing cannot turn an already queued click into NOT_SENT.
                state["commit_inflight"] = False
                finish(normalize_send_result(raw))
                return
            waiting = (isinstance(raw, dict) and raw.get("status") == "WAITING_FOR_REACT"
                       and raw.get("operation_id") == state["operation_id"]
                       and raw.get("submitted") is False)
            explicitly_blocked = (isinstance(raw, dict) and raw.get("status") in {"BLOCKED", "CANCELLED"}
                                  and raw.get("submitted") is False)
            if waiting or explicitly_blocked:
                state["commit_inflight"] = False
            else:
                blocked("commit_result_unknown")
                return
            if not permitted():
                blocked("authorization_revoked")
                return
            if waiting:
                if expired():
                    blocked("react_state_timeout")
                else:
                    QTimer.singleShot(self.react_poll_ms, commit)
                return
            result = normalize_send_result(raw)
            finish(raw, cleanup=not result["submitted"])

        def commit():
            if state["done"]:
                return
            if not permitted():
                blocked("authorization_revoked")
                return
            if expired():
                blocked("react_state_timeout")
                return
            try:
                script = reception_dom.build_send_commit_script(session["platform"], state["operation_id"], profile)
                state["commit_inflight"] = True
                page.runJavaScript(script, commit_result)
            except Exception:
                # The renderer may have accepted a click before the transport
                # failed; do not represent an exception as proof of NOT_SENT.
                finish({"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False,
                        "diagnostics": ["commit_result_unknown"]})

        def prepared(raw):
            if isinstance(raw, dict) and raw.get("status") == "PREPARED":
                operation_id = raw.get("operation_id")
                if isinstance(operation_id, str) and operation_id.strip() and len(operation_id) <= 256:
                    state["operation_id"] = operation_id
            if state["done"]:
                abort()  # A late prepare may have left only this operation's draft.
                return
            if not permitted():
                blocked("authorization_revoked")
                return
            if (not state["operation_id"] or not isinstance(raw, dict)
                    or raw.get("submitted") is not False or raw.get("confirmed") is not False
                    or raw.get("diagnostics") != []):
                finish(raw, cleanup=True)
                return
            if expired():
                blocked("operation_timeout")
                return
            state["prepared_at"] = self.clock()
            QTimer.singleShot(max(1, int(self.react_timeout * 1000)), react_timeout)
            QTimer.singleShot(self.react_poll_ms, commit)

        def react_timeout():
            if not state["done"]:
                blocked("react_state_timeout")

        def operation_timeout():
            if not state["done"]:
                blocked("operation_timeout")

        if not permitted():
            blocked("authorization_revoked")
            return
        QTimer.singleShot(max(1, int(self.operation_timeout * 1000)), operation_timeout)
        script = reception_dom.build_send_prepare_script(session["platform"], expected, text, profile)
        page.runJavaScript(script, prepared)


class _PrepareWorker(CancellableReceptionThread):
    ready = pyqtSignal(object)

    def __init__(self, core, job, parent=None):
        super().__init__(parent)
        self.core, self.job = core, job

    def run(self):
        try:
            prepared = self.run_async(lambda: self.core.prepare(self.job))
        except Exception:
            prepared = PreparedReply(self.job, "", "ERROR", reason="core_prepare_unavailable")
        if prepared is not None and not self.stop_requested:
            self.ready.emit(prepared)


class NativeAutoReplyController(QObject):
    status_changed = pyqtSignal(str, str, str)
    draft_ready = pyqtSignal(str, str, str, str)
    receipt_confirmed = pyqtSignal(str, object)
    _transport_result = pyqtSignal(str, str, object)

    def __init__(self, host, *, profiles=None, profile_provider=None, transport=None, core=None,
                 engine=None, poll_ms=1000, clock=time.monotonic, js_timeout=8.0,
                 confirmation_timeout=5.0, pdd_confirmation_timeout=None, autostart=True, receipt_store=None,
                 douyin_attempt_store=None, recover_douyin_attempts=False, max_snapshot_age=None, max_job_age=None):
        super().__init__(host)
        self.host, self.clock = host, clock
        self.profiles, self.profile_provider = profiles if profiles is not None else {}, profile_provider
        self.transport = transport or OwnedPageTransport()
        if core is None:
            if engine is None:
                from core.reception_reply_engine import ReceptionReplyEngine
                engine = ReceptionReplyEngine()
            from core.reception_chat_record_bridge import default_bridge
            core = ReceptionAutoReply(ledger_path=host.registry.path.parent / "reception_auto_reply.sqlite3",
                                      reply_engine=engine, clock=clock,
                                      chat_record_bridge=default_bridge(),
                                      **{name: value for name, value in
                                         (("max_snapshot_age", max_snapshot_age), ("max_job_age", max_job_age))
                                         if value is not None})
        self.core = core
        self.js_timeout, self.confirmation_timeout = js_timeout, confirmation_timeout
        self.pdd_confirmation_timeout = (confirmation_timeout if pdd_confirmation_timeout is None
                                         else pdd_confirmation_timeout)
        self._disposed = False
        self._armed = set()  # Never restored from a persisted UI preference.
        self._bindings = {}
        self._epochs = {}
        self._pending = {}
        self._prepared = {}
        self._sends = {}
        # {sid: {reservation_id: marked_at_monotonic}}：发送未获平台确认的
        # 不确定性账。此前只由回执恢复清除——页面重载后回执永远不来，恢复
        # 证据（_recovery_proof）因此永久拒绝，掉线的店只能人工重开。
        # 现按有界 TTL 老化（与 store-source 的 RECEIVE_UNVERIFIED_TTL 同先
        # 例）：到期即视为"回调早已不可能在途"，允许自愈；防重发安全网
        # （douyin attempt 账本 + core 终态账本）不受影响。TTL=0 关闭老化。
        self._unverified_dispatches = {}
        # {sid: unsettled_probe_count}：SDK 发送 Promise 在派发后多次读数
        # 仍未落定 = 页面内 SDK 会话已死（既不送达也不报错）。连续两次
        # 读数 unsettled 即请求一次受控页面重载恢复 SDK；确认成功即清零。
        self._workers = {}
        # 2026-11-22 通用补偿：{sid: remaining_retries}。core.observe 在
        # shop_worker_busy 时于 ledger claim 之前就返回 SKIPPED（消息未登记、
        # 未创建 job），而各平台 reader 对已 emit 的消息不重发 → 该消息永久
        # 丢失（实测抖音 15:55 msg_id=1882544242519123 连续 3 次 busy 后
        # dy_poll events=0 持续数小时，会话 3 小时未回复）。此处在 busy 时
        # 记待补偿，worker 结束后重新驱动 _pump 读最新页面快照再观测。
        self._busy_retry = {}
        self._cursor = 0
        self._receipt_recovery = None
        self._douyin_attempt_store = douyin_attempt_store
        self._douyin_recovery = None
        self._douyin_recovery_permits = {}
        self._douyin_recovery_required = recover_douyin_attempts is True
        if self._douyin_recovery_required:
            try:
                from core.reception_douyin_attempts import DouyinAttemptStore
                from ui.reception_douyin_recovery import DouyinAnswerRecovery
                if self._douyin_attempt_store is None:
                    self._douyin_attempt_store = DouyinAttemptStore(self.core._ledger.path)
                self._douyin_recovery = DouyinAnswerRecovery(self, self._douyin_attempt_store, autostart=autostart)
            except Exception:
                pass  # A failed store blocks Douyin dispatch before transport.
        self._receipt_recovery_required = isinstance(self.transport, OwnedPageTransport) or receipt_store is not None
        self._receipt_recovery_init = "NOT_REQUIRED"
        if self._receipt_recovery_required:
            self._receipt_recovery_init = "INITIALIZING"
            try:
                from ui.reception_receipt_recovery import PddReceiptRecovery
                self._receipt_recovery = PddReceiptRecovery(self, store=receipt_store, autostart=autostart)
                self._receipt_recovery.receipt_confirmed.connect(self._receipt_recovered)
                self._receipt_recovery_init = "CREATED"
            except Exception:
                self._receipt_recovery_init = "INIT_FAILED"
                pass  # A PDD send is blocked below if durable context is unavailable.
        self._transport_result.connect(self._receive)
        self.timer = QTimer(self)
        self.timer.setInterval(poll_ms)
        self.timer.timeout.connect(self.tick)
        if not hasattr(host, "workers"):
            host.workers = []
        if autostart:
            self.timer.start()

    def _assert_ui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("native_auto_reply_ui_thread_required")

    def _confirmation_limit(self, state):
        if state["reservation"].job.snapshot.platform == "pinduoduo":
            return self.pdd_confirmation_timeout
        if state.get("sdk_confirmation") is True:
            return max(self.confirmation_timeout, _DOUYIN_SDK_CONFIRMATION_SECONDS)
        return self.confirmation_timeout

    def _can_retry_sdk_confirmation(self, pending, state, now):
        if (state is None or state.get("sdk_confirmation") is not True
                or pending["kind"] != "confirm" or pending["payload"] is not state):
            return False
        started = state.get("confirmation_started")
        return (type(now) in (float, int) and type(started) in (float, int)
                and 0 <= now - started < self._confirmation_limit(state))

    def _status(self, sid, kind, text):
        if not self._disposed:
            self.status_changed.emit(sid, kind, text)

    def _receipt_recovered(self, sid, receipt):
        self._assert_ui()
        if self._disposed or type(receipt) is not dict or receipt.get("status") != "CONFIRMED":
            return
        reservation_id = receipt.get("reservation_id")
        if reservation_id:
            self._unverified_dispatches.get(sid, {}).pop(reservation_id, None)
        state = self._sends.get(sid)
        reservation = state.get("reservation") if type(state) is dict else None
        if isinstance(reservation, SendReservation) and reservation_id == reservation.reservation_id:
            snapshot = reservation.job.snapshot
            if ((receipt.get("platform"), receipt.get("shop_id"), receipt.get("operator_id"),
                 receipt.get("customer_id"), receipt.get("conversation_id"), receipt.get("source_message_id"))
                    == (snapshot.platform, snapshot.shop_id, snapshot.operator_id, snapshot.customer_uid,
                        snapshot.conversation_id, snapshot.message_id)):
                # A history receipt can arrive while the original send callback
                # is still outstanding. Revoke only that callback, then settle
                # the same reservation against the durable receipt. This does
                # not assert that this software sent the observed answer.
                pending = self._pending.get(sid)
                if type(pending) is dict and pending.get("kind") in {"send", "confirm"} and pending.get("payload") is state:
                    self._pending.pop(sid, None)
                self._finish_send(sid, "SENT_UNVERIFIED")
        # Ordinary SENT would complete the production controller's current
        # ticket, which may belong to a different, newer buyer message.
        message = ("官方出站记录与本机飞鸽发送回执一致"
                   if receipt.get("platform") == "douyin" and receipt.get("sdk_attribution_verified") is True
                   else "官方历史已确认原问题已有答复")
        self._status(sid, "RECEIPT_CONFIRMED", message)
        self.receipt_confirmed.emit(sid, receipt)

    @staticmethod
    def _trace(event, **fields):
        # Failure-silent branch probe: never touches the registry, never writes
        # stderr (pythonw runs with stderr=None and would crash), and every
        # error path swallows. It only appends one line to temp for diagnosis.
        try:
            from pathlib import Path
            import time as _time
            path = Path(__file__).resolve().parents[1] / "temp" / "_reception_trace.log"
            parts = [_time.strftime("%H:%M:%S"), event]
            parts.extend("%s=%s" % (key, value) for key, value in fields.items())
            with path.open("a", encoding="utf-8", errors="replace") as handle:
                handle.write(" ".join(parts) + "\n")
        except Exception:
            pass

    def is_enabled(self, sid):
        return not self._disposed and sid in self._armed

    def has_unverified_dispatch(self, sid):
        entries = self._unverified_dispatches.get(sid)
        if entries and self._prune_unverified(sid):
            entries = self._unverified_dispatches.get(sid)
        return bool(entries or self._sends.get(sid, {}).get("committed"))

    @staticmethod
    def _dispatch_uncertainty_ttl():
        """有界老化窗口（秒）；VUTIDE_DISPATCH_UNVERIFIED_TTL_MINUTES=0 关闭。

        依据：发送回调超时上限是 js_timeout/confirmation_timeout 的个位数秒，
        10 分钟后任何在途回调都不可能仍在等回执；回执恢复若迟到仍可照常
        确认（RECEIPT_CONFIRMED），只是不再阻塞自动恢复。
        """
        try:
            minutes = float(os.environ.get("VUTIDE_DISPATCH_UNVERIFIED_TTL_MINUTES", "10"))
        except (TypeError, ValueError):
            return 600.0
        return max(0.0, minutes * 60.0)

    def _prune_unverified(self, sid):
        """老化到期的不确定性条目；返回是否发生了清理。"""
        entries = self._unverified_dispatches.get(sid)
        if not entries:
            return False
        ttl = self._dispatch_uncertainty_ttl()
        if ttl <= 0:
            return False
        now = self.clock()
        if not isinstance(now, (int, float)) or not math.isfinite(now):
            return False
        for key, marked_at in list(entries.items()):
            if isinstance(marked_at, (int, float)) and math.isfinite(marked_at) \
                    and now - marked_at >= ttl:
                entries.pop(key, None)
        if not entries:
            self._unverified_dispatches.pop(sid, None)
        return True

    def dispatch_pending(self, sid):
        """An owned, live send/confirmation is pending, never delivery proof.

        The fleet must let this existing transaction finish. Explicit stop and
        shutdown still use has_unverified_dispatch, including committed IPC.
        Terminal uncertainty, stale callbacks and expired waits never qualify.
        """
        self._assert_ui()
        if self._disposed or sid not in self._armed or self._unverified_dispatches.get(sid):
            return False
        state = self._sends.get(sid)
        if (type(state) is not dict or (state.get("committed") is not True
                and state.get("sdk_preflight_only") is not True)):
            return False
        reservation = state.get("reservation")
        if type(reservation) is not SendReservation or reservation.job.snapshot.session_id != sid:
            return False
        now = self.clock()
        if type(now) not in (int, float) or not math.isfinite(now):
            return False
        if state.get("submitted") is True:
            confirmation_started = state.get("confirmation_started")
            if (type(confirmation_started) not in (int, float) or not math.isfinite(confirmation_started)
                    or not 0 <= now - confirmation_started < self._confirmation_limit(state)):
                return False
        pending = self._pending.get(sid)
        if pending is not None:
            if (type(pending) is not dict or pending.get("kind") not in {"send", "confirm"}
                    or pending.get("payload") is not state or not self._context_valid(sid, pending)):
                return False
            started, limit = pending.get("started"), self._request_read_budget(pending)
            if pending["kind"] == "confirm" and state.get("submitted") is not True:
                return False
        else:
            if (state.get("submitted") is not True or self._bindings.get(sid) is not self.host.browsers.get(sid)
                    or self._bindings.get(sid) is None):
                return False
            started, limit = state.get("confirmation_started"), self._confirmation_limit(state)
        if type(started) not in (int, float) or not math.isfinite(started):
            return False
        elapsed = now - started
        return math.isfinite(elapsed) and 0 <= elapsed < limit

    def shutdown_state(self, sid):
        """Exact per-shop business proof; transport ownership is separate."""
        self._assert_ui()
        worker = self._workers.get(sid)
        return {"enabled": self.is_enabled(sid),
                "pending": sid in self._pending or sid in self._prepared,
                "in_flight": sid in self._sends or bool(worker and worker.isRunning()),
                "unverified_dispatch": self.has_unverified_dispatch(sid)}

    def release_session(self, sid):
        """Revoke one page binding, retaining any uncertain delivery evidence."""
        self._assert_ui()
        self.set_enabled(sid, False)
        worker = self._workers.get(sid)
        if worker is not None:
            worker.request_stop()
        if any(self.shutdown_state(sid).values()):
            return False
        self._bindings.pop(sid, None)
        self._epochs[sid] = self._epochs.get(sid, 0) + 1
        self.core.invalidate_page(sid)
        return True

    @staticmethod
    def _committed_warning():
        return "先前已提交的操作仍可能完成，结果待核验，请核对平台，避免重复发送"

    def set_enabled(self, sid, enabled):
        """Arm only this run; the host owns persisting its independent switches."""
        self._assert_ui()
        if self._disposed:
            return
        if not isinstance(enabled, bool):
            raise ValueError("enabled_must_be_boolean")
        if enabled:
            if sid not in self._armed:
                reason = store_enable_guard_reason(self.host, self.core, sid)
                if reason:
                    # The production read-only observer freezes its profile and
                    # identity on arm, rejects sending, and pauses on any scope
                    # change. Preserve that isolated observer for an unbound
                    # login; the store runtime and all send-capable arms still
                    # require an exact identity and clear durable guard.
                    read_only = False
                    if reason == "STORE_GUARD_IDENTITY_UNVERIFIED":
                        try:
                            from ui.reception_production import ProductionNativeAutoReplyController
                            frozen = self._armed_profiles.get(sid) if type(self) is ProductionNativeAutoReplyController else None
                            verified, _ = reception_dom.validate_profile(frozen)
                            read_only = (type(verified) is dict and verified.get("read_only") is True)
                        except Exception:
                            pass
                    if read_only:
                        reason = ""
                if reason:
                    # Do not retire an existing committed ticket merely to
                    # display the denial: its receipt may still be arriving.
                    if not self.has_unverified_dispatch(sid):
                        self._status(sid, "UNAVAILABLE", "本店存在待核验发送或店铺保护无法读取，自动接待未启动")
                    return
            self.core.set_manual(sid, False)
            self.core.set_enabled(sid, True)
            self._armed.add(sid)
            browser = self.host.browsers.get(sid)
            if browser is not None:
                self.bind_browser(sid, browser)
            self._status(sid, "ARMED", "本次已启用：仅观察本店页面当前打开的会话，先建立基线")
        else:
            self._armed.discard(sid)
            self.core.pause(sid)
            self._cancel_pending(sid)
            self._discard_prepared(sid)
            self._status(sid, "PAUSED", "本店原生自动回复已暂停；" + self._committed_warning()
                         if self.has_unverified_dispatch(sid) else "本店原生自动回复已暂停")

    def set_ai_enabled(self, sid, enabled):
        """Call after the host saved its AI preference; reread it on every frame."""
        self._assert_ui()
        if not isinstance(enabled, bool):
            raise ValueError("enabled_must_be_boolean")
        self.core.invalidate_page(sid)
        self._cancel_pending(sid)
        self._discard_prepared(sid)

    def manual_intervention(self, sid):
        self._assert_ui()
        if self._disposed:
            return
        self.core.set_manual(sid, True)
        self.set_enabled(sid, False)
        self._status(sid, "PAUSED", "人工介入，已暂停后续自动回复；" + self._committed_warning()
                     if self.has_unverified_dispatch(sid) else "人工介入，本店后续自动回复已暂停；需要时重新启用")

    @staticmethod
    def _page(browser):
        try:
            # 2026-11-20 小红书：这个位置传入的是 CDP 端点（EvaEndpoint），
            # 没有 .view；用鸭子类型 page 适配器复用整条发送链路。
            if getattr(browser, "port", None) is not None and not hasattr(browser, "view"):
                from core.reception_xiaohongshu_cdp import CdpPageAdapter
                return CdpPageAdapter(browser.port)
            return browser.view.page()
        except (AttributeError, RuntimeError):
            return None

    def bind_browser(self, sid, browser):
        self._assert_ui()
        if self._disposed or self._bindings.get(sid) is browser:
            return
        self._bindings[sid] = browser
        self._epochs[sid] = self._epochs.get(sid, 0) + 1
        self.core.invalidate_page(sid)
        page = self._page(browser)
        if page is None:
            self._status(sid, "UNAVAILABLE", "当前店铺没有可用的原生接待页面")
            return
        try:
            browser.view.loadStarted.connect(lambda sid=sid, browser=browser: self._page_changed(sid, browser))
        except (AttributeError, RuntimeError):
            self._status(sid, "UNAVAILABLE", "接待页面生命周期不可核验，自动发送保持关闭")
            self.set_enabled(sid, False)

    def _page_changed(self, sid, browser):
        if self._disposed or self._bindings.get(sid) is not browser:
            return
        self._epochs[sid] = self._epochs.get(sid, 0) + 1
        self.core.invalidate_page(sid)
        self._cancel_pending(sid)
        self._discard_prepared(sid)
        self._status(sid, "SENT_UNVERIFIED" if self.has_unverified_dispatch(sid) else "BASELINE",
                     "页面已变化；" + self._committed_warning() if self.has_unverified_dispatch(sid)
                     else "页面已变化，撤销旧候选并重新建立基线")

    def _session(self, sid):
        session = effective_session(self.host, self.core, sid)
        if not session:
            raise ValueError("session_missing")
        return session

    def _profile(self, session):
        if self.profile_provider is not None:
            return self.profile_provider(session)
        return self.profiles.get(session["session_id"], self.profiles.get(session["platform"]))

    def capability(self, sid):
        """Describe the effective profile without arming or touching a page.

        This is profile capability, never proof that the current page's
        identity, conversation, JEV decision, or platform delivery is ready.
        """
        unavailable = {"mode": "unavailable", "can_observe": False, "can_send": False}
        if self._disposed:
            return unavailable
        try:
            session = self._session(sid)
            platform = session["platform"]
            if platform not in reception_dom.PLATFORM_ROUTES:
                return unavailable
            profile = self._profile(session)
            if profile is None:
                profile = reception_dom.DEFAULT_PROFILES.get(platform)
            verified, _ = reception_dom.validate_profile(profile)
            if verified is None:
                return unavailable
            readonly = verified.get("read_only") is True
            return {"mode": "read_only" if readonly else "send", "can_observe": True,
                    "can_send": not readonly}
        except Exception:
            return unavailable

    def _context_valid(self, sid, pending):
        browser = self.host.browsers.get(sid)
        return (not self._disposed and sid in self._armed and browser is pending["browser"]
                and self._page(browser) is pending["page"] and self._epochs.get(sid) == pending["epoch"])

    def _send_authorized(self, sid, pending, initial_session, token):
        """Authorization for one queued operation, never for its successor."""
        if (self._pending.get(sid) is not pending or pending.get("token") != token
                or pending["kind"] != "send" or not self._context_valid(sid, pending)):
            return False
        try:
            current = self._session(sid)
        except (ValueError, OSError):
            return False
        reservation = pending.get("payload", {}).get("reservation")
        if not (self._scope_permits(reservation)
                and current.get("auto_reply_enabled") is True
                and current.get("ai_enabled") is initial_session.get("ai_enabled")
                and all(current.get(key) == initial_session.get(key)
                        for key in ("session_id", "platform", "shop_id", "user_id"))):
            return False
        if isinstance(self.core, ReceptionAutoReply):
            try:
                return self.core.bounded_pilot_reservation_guard(reservation) is True
            except Exception:
                return False
        return True  # Legacy injected controllers have no bounded pilot mode.

    @staticmethod
    def _scope_permits(reservation):
        try:
            from core.auto_reply_policy import check_configured_reply_scope
            return check_configured_reply_scope(reservation.job.snapshot.source_text).allowed is True
        except Exception:
            return False

    def recheck_reply(self, sid, case, text):
        """二次复核自动补发：新鲜快照复核「仍待回复」后走 transport.send（异步）。

        定时器触发：先 transport.snapshot 读一次页面，回调里核对买家身份一致
        且最新入站消息仍是原兜底对应的那条（无新买家消息），才以该新鲜快照为
        expected 走 transport.send；发送成功回调里 mark_recheck_sent。任何一步
        核验不过则安全跳过，单例留在人工复核面板（fail-closed）。返回是否已
        发起只读核验（非发送结果）。
        """
        if sid is None or sid not in self._armed or sid in self._pending:
            return False
        browser = self.host.browsers.get(sid)
        if browser is None:
            return False
        page = self._page(browser)
        if page is None:
            return False
        try:
            session = self._session(sid)
            profile = self._profile(session)
        except (ValueError, OSError):
            return False

        def on_sent(case, text):
            def cb(raw):
                from core.reception_dom import normalize_send_result
                result = normalize_send_result(raw)
                if result.get("status") == "SENT" and result.get("outgoing_message_id"):
                    try:
                        bridge = getattr(self.core, "_chat_bridge", None)
                        followups = getattr(bridge, "followups", None)
                        if followups is not None:
                            followups.mark_recheck_sent(case["case_key"],
                                                       result["outgoing_message_id"], text)
                    except Exception:
                        pass
            return cb

        def on_read(raw):
            try:
                data, snapshot = self._snapshot(sid, raw)
            except Exception:
                return
            # 仍待回复：同一买家 + 最新入站消息仍是原兜底对应的那一条（无新
            # 买家消息）。handled IS NULL 已由 recheck_ready 兜底（无人工回复）。
            if (str(snapshot.customer_uid) != str(case.get("buyer_id"))
                    or str(snapshot.message_id) != str(case.get("source_id"))):
                return
            try:
                self.transport.send(page, session, profile, data, text, on_sent(case, text))
            except Exception:
                pass

        try:
            self.transport.snapshot(page, session, profile, on_read)
            return True
        except Exception:
            return False

    def _request(self, sid, kind, payload=None, *, read_retried=False):
        if self._disposed or sid not in self._armed or sid in self._pending:
            return False
        browser = self.host.browsers.get(sid)
        if browser is None:
            return False
        self.bind_browser(sid, browser)
        if sid not in self._armed:
            return False
        page = self._page(browser)
        if page is None:
            self._status(sid, "UNAVAILABLE", "当前店铺没有可用的原生接待页面")
            return False
        try:
            session = self._session(sid)
            profile = self._profile(session)
            if kind == "send" and not self._scope_permits(payload.get("reservation")):
                self._trace("send_scope_rejected", sid=sid)
                self._status(sid, "DRAFT_REVIEW", "自动回复范围已变化，候选保留供人工核对")
                return False
            native_transport = isinstance(self.transport, OwnedPageTransport)
            if kind == "send" and native_transport:
                payload["dispatch_nonce"] = uuid.uuid4().hex
            if kind == "send" and session.get("platform") == "pinduoduo" and self._receipt_recovery_required:
                try:
                    if self._receipt_recovery is None:
                        raise RuntimeError("receipt_store_unavailable")
                    if not payload.get("receipt_id"):
                        self._receipt_recovery.capture_before_send(sid, payload)
                except Exception:
                    self._status(sid, "ERROR", "发送核验上下文未能保存，本轮未提交回复")
                    return False
            if (kind == "send" and session.get("platform") == "douyin"
                    and (self._douyin_attempt_store is not None or self._douyin_recovery_required)):
                try:
                    self._douyin_attempt_store.capture(payload["reservation"], payload["expected"],
                                                       dispatch_nonce=payload.get("dispatch_nonce"))
                    payload["douyin_attempt_captured"] = True
                except Exception:
                    self._status(sid, "ERROR", "发送核验上下文未能保存，本轮未提交回复")
                    return False
                capture = getattr(getattr(self.host, "fleet", None), "capture_receipt_resume_permit", None)
                if self._douyin_recovery is not None and callable(capture):
                    try:
                        self._douyin_recovery_permits[sid] = (payload["reservation"].reservation_id, capture(sid))
                    except Exception:
                        pass  # Proof recovery does not depend on the auto-resume permit.
            # Freeze the account contract used for this read. Generic selector
            # profiles do not emit native account metadata; sdk_target does
            # use the native target reader even when the profile is generic.
            native_account_required = False
            if kind in {"observe", "before_send"}:
                selected = reception_dom.DEFAULT_PROFILES.get(session.get("platform")) if profile is None else profile
                checked, _ = reception_dom.validate_profile(selected)
                native_account_required = (checked is None or checked.get("reader") in {
                    "douyin_mobx_backing_schema_v1", "douyin_native_mst_v1", "pdd_native_delivery"
                } or (session.get("platform") == "douyin" and "sdk_target" in checked))
            token = uuid.uuid4().hex
            pending = {"token": token, "kind": kind, "browser": browser, "page": page,
                       "epoch": self._epochs.get(sid), "started": self.clock(), "payload": payload,
                       "native_account_required": native_account_required}
            if (kind in {"observe", "before_send"} and native_account_required
                    and native_transport and session.get("platform") == "douyin"
                    and reception_dom.send_protocol("douyin", profile) == "native_sdk_v1"
                    and self.transport._sdk_preflight_read_budget() > self.transport.operation_timeout):
                # The same loaded page must also answer the two original
                # read-only target checks before it can reach SDK preflight.
                pending["read_budget"] = self.transport._sdk_preflight_read_budget()
            if native_account_required and session.get("platform") == "pinduoduo":
                # Qt may deliver the read callback before the next timer tick.
                # Apply the same deadline in either order.
                pending["read_budget"] = self.js_timeout
            if (kind == "send" and native_transport and session.get("platform") == "douyin"
                    and reception_dom.send_protocol("douyin", profile) == "native_sdk_v1"
                    and self.transport._sdk_preflight_read_budget() > self.transport.operation_timeout):
                # Only the read-only preflight gets extra time. The send script
                # is built afterwards with a fresh dispatch lease and repeats
                # account, source and authorization checks before any send.
                pending["read_budget"] = self.transport._sdk_preflight_read_budget() + self.js_timeout
            if read_retried:
                pending["read_retried"] = True
            self._pending[sid] = pending
            attempt_ref = None
            def callback(raw):
                if kind == 'send':
                    status, code = _safe_send_diagnostic(raw)
                    bound = ({"attempt_ref": attempt_ref,
                              "host_stage": "READ_ONLY" if payload["sdk_preflight_only"] else "DISPATCH_AUTHORIZED"}
                             if attempt_ref is not None else {})
                    self._trace('send_transport_result', sid=sid[:8], status=status, code=code,
                                **bound,
                                **_safe_sdk_context_trace(raw, status, code),
                                **_safe_pdd_native_cancel_trace(raw, status, code))
                if not self._disposed:
                    try:
                        self._transport_result.emit(sid, token, raw)
                    except RuntimeError:
                        pass  # Qt may have destroyed the host after shutdown.
            if kind == "send":
                # Crossing this boundary may queue renderer-side effects. A
                # later pause cannot physically recall that IPC transaction,
                # including a transport that queues it and then raises.
                staged_sdk = (native_transport and session.get("platform") == "douyin"
                    and reception_dom.send_protocol("douyin", profile) == "native_sdk_v1"
                    and getattr(self.transport.send, "__func__", None) is OwnedPageTransport.send
                    and getattr(self.transport._send_douyin_sdk, "__func__", None) is OwnedPageTransport._send_douyin_sdk)
                payload["committed"] = not staged_sdk
                commit_options = {}
                if staged_sdk:
                    # This Python-owned flag is never read from a renderer.
                    # Until the real send script is queued, cancellation can
                    # prove no send, even if the read-only probe returns later.
                    payload["sdk_preflight_only"] = True
                    if payload.get("douyin_attempt_captured") is True:
                        attempt_ref = hashlib.sha256(payload["reservation"].reservation_id.encode("utf-8")).hexdigest()
                    def before_dispatch():
                        if not self._send_authorized(sid, pending, session, token):
                            return False
                        payload["sdk_preflight_only"] = False
                        payload["committed"] = True
                        return True
                    commit_options["before_dispatch"] = before_dispatch
                if native_transport:
                    if (session.get("platform") == "pinduoduo"
                            and reception_dom.send_protocol("pinduoduo", profile) == "single"):
                        # Native Enter has no bound send ACK. Use the durable
                        # history comparison for this live reservation too.
                        payload["pdd_history_confirmation"] = True
                    self.transport.send(page, session, profile, payload["expected"], payload["reservation"].candidate_text,
                                        callback, authorized=lambda: self._send_authorized(sid, pending, session, token),
                                        dispatch_nonce=payload["dispatch_nonce"], **commit_options)
                else:
                    self.transport.send(page, session, profile, payload["expected"], payload["reservation"].candidate_text, callback)
            elif kind == "confirm" and isinstance(self.transport, OwnedPageTransport):
                self.transport.confirm(page, session, profile, payload["expected"], payload["reservation"].candidate_text, callback)
            else:
                self.transport.snapshot(page, session, profile, callback)
            return True
        except Exception:
            self._pending.pop(sid, None)
            if sid in self._sends:
                self._finish_send(sid, "SENT_UNVERIFIED")
            self._status(sid, "SENT_UNVERIFIED" if self.has_unverified_dispatch(sid) else "ERROR",
                         self._committed_warning() if self.has_unverified_dispatch(sid)
                         else "原生接待观测或发送结果不可核验，未尝试重发")
            return False

    def _retry_expired_read(self, sid, pending):
        return False

    def _request_read_budget(self, pending):
        value = pending.get("read_budget", self.js_timeout)
        kind = pending.get("kind")
        native_read = kind in {"observe", "before_send"} and pending.get("native_account_required") is True
        if ((kind != "send" and not native_read) or type(value) not in (int, float)
                or not math.isfinite(value)):
            return self.js_timeout
        ceiling = 30.0 if native_read else 30.0 + self.js_timeout
        return max(self.js_timeout, min(ceiling, value))

    def tick(self):
        self._assert_ui()
        if self._disposed:
            return
        for sid, pending in tuple(self._pending.items()):
            now = self.clock()
            if (self._pending.get(sid) is pending
                    and now - pending["started"] >= self._request_read_budget(pending)):
                self._pending.pop(sid, None)
                if self._can_retry_sdk_confirmation(pending, self._sends.get(sid), now):
                    self._trace("sdk_confirm_poll_timeout", sid=sid[:8])
                    continue  # Only the read expired, not the original send.
                if self._retry_expired_read(sid, pending):
                    continue
                had_send = sid in self._sends
                self._trace("page_request_timeout", sid=sid[:8], kind=pending["kind"],
                            read_retried=pending.get("read_retried") is True, had_send=had_send)
                if had_send:
                    self._finish_send(sid, "SENT_UNVERIFIED")
                message = ("页面响应超时；如发送结果尚未确认，请核对平台，避免重复发送"
                           if had_send else "页面响应超时；接待状态待核验，请检查平台会话")
                self._status(sid, "ERROR", message)
        for sid, state in tuple(self._sends.items()):
            if state.get("submitted") and self.clock() - state["confirmation_started"] >= self._confirmation_limit(state):
                self._pending.pop(sid, None)
                self._trace("send_confirm_timeout", sid=sid[:8], limit=self._confirmation_limit(state))
                self._finish_send(sid, "SENT_UNVERIFIED")
        candidates = sorted(sid for sid in self._armed if sid in self.host.browsers)
        if not candidates:
            return
        for offset in range(len(candidates)):
            sid = candidates[(self._cursor + offset) % len(candidates)]
            if sid in self._pending:
                continue
            self._cursor = (self._cursor + offset + 1) % len(candidates)
            self._pump(sid)
            break

    def _sdk_send_outcome_probe(self, sid, state, dispatch_context):
        """Read the local promise for the current dispatch without reissuing it."""
        if self._sends.get(sid) is not state or not self._context_valid(sid, dispatch_context):
            return
        try:
            nonce = state["dispatch_nonce"]
            document_epoch = None
            if state.get("douyin_attempt_captured") is True:
                document_epoch = state["expected"]["baseline"]["document_epoch"]
            script = (build_sdk_send_outcome_script(nonce, document_epoch=document_epoch)
                      if document_epoch is not None else build_sdk_send_outcome_script(nonce))
        except Exception:
            return

        def received(raw):
            if self._sends.get(sid) is not state or not self._context_valid(sid, dispatch_context):
                return
            consumed = (type(raw) is dict and raw.get("status") == "SENT_UNVERIFIED"
                        and raw.get("submitted") is True and raw.get("confirmed") is False
                        and raw.get("diagnostics") == ["SDK_SEND_NONCE_ALREADY_CONSUMED"])
            outcome = raw.get("sdk_outcome") if consumed else None
            if outcome not in ("pending", "fulfilled", "rejected"):
                outcome = "unavailable"
            self._trace("sdk_send_outcome", sid=sid[:8], outcome=outcome)
            if outcome == "fulfilled" and document_epoch is not None and raw.get("sdk_receipt_id"):
                try:
                    self._douyin_attempt_store.remember_sdk_receipt(state["reservation"],
                        dispatch_nonce=nonce, document_epoch=document_epoch, outgoing_id=raw["sdk_receipt_id"])
                except Exception:
                    # Failure to save a hint does not settle the live send.
                    self._trace("sdk_receipt_hint_save_failed", sid=sid[:8])

        try:
            dispatch_context["page"].runJavaScript(script, received)
        except Exception:
            pass

    def _pump(self, sid):
        if sid in self._pending or sid not in self._armed or self._disposed:
            return
        if sid in self._sends:
            state = self._sends[sid]
            if state.get("submitted") and state.get("pdd_history_confirmation") is not True:
                self._request(sid, "confirm", state)
        elif sid in self._prepared:
            if self._pacing_pending(sid, self._prepared[sid]):
                # Keep observing while waiting: a human answer, a new buyer
                # message or any page change during the wait must still be able
                # to cancel the queued candidate through the normal freshness
                # checks instead of it going out unattended.
                self._request(sid, "observe")
                return
            self._request(sid, "before_send", self._prepared[sid])
        else:
            self._request(sid, "observe")

    def _pacing_pending(self, sid, prepared):
        """True while a shop-configured wait/delay window is still open.

        Fails open: any error or unknown shop keeps the previous immediate
        behaviour rather than stalling reception. 无单店节奏配置时回落到全局
        reply_time + human_coop（OneDesk 全局默认）。
        """
        try:
            from core.reception_reply_strategies import buyer_turn_count
            from core.reception_reply_timing import cached_timing, earliest_send_at
            snapshot = prepared.job.snapshot
            if snapshot.platform not in {"pinduoduo", "douyin"} or not snapshot.shop_id:
                return False
            is_first = buyer_turn_count(snapshot) == 0
            timing = cached_timing(snapshot.platform, snapshot.shop_id)
            if timing.get("enabled") is not True:
                earliest = self._global_earliest_send_at(snapshot.observed_at, is_first)
                return self.clock() < earliest
            earliest = earliest_send_at(timing, snapshot.observed_at, is_first=is_first)
            return self.clock() < earliest
        except Exception:
            return False

    def _global_earliest_send_at(self, observed_at, is_first):
        """全局 reply_time + human_coop 的发送时刻（无单店节奏配置时回落）。"""
        try:
            from core.reception_settings import global_earliest_send_at
            return global_earliest_send_at(observed_at, is_first)
        except Exception:
            return observed_at

    def _snapshot(self, sid, raw):
        session = self._session(sid)
        data = normalize_snapshot(raw, session["platform"])
        incoming, latest = data.get("latest_inbound") or {}, data.get("latest_message") or {}
        identity = data.get("identity", {})
        verified = data.get("adapter_verified") is True and not data["diagnostics"]
        for field, value in (("shop_id", session.get("shop_id")), ("operator_id", session.get("user_id"))):
            if value and value != identity.get(field):
                verified = False
        history = ()
        if verified:
            # The page reader supplies a dedicated short history. Falling back
            # to "messages" keeps the previous behaviour on readers that do not.
            rows = data.get("history")
            if isinstance(rows, list) and rows:
                prior_text = [message for message in rows
                    if isinstance(message, dict) and message.get("kind") == "text"
                    and message.get("direction") in {"inbound", "outbound"}
                    and message.get("message_id") != incoming.get("message_id")
                    and isinstance(message.get("text"), str) and message["text"].strip()]
            else:
                prior_text = [message for message in data["messages"]
                    if message.get("conversation_id") == identity.get("conversation_id")
                    and message.get("message_id") != incoming.get("message_id")
                    and message.get("kind") == "text" and message.get("direction") in {"inbound", "outbound"}
                    and isinstance(message.get("text"), str) and message["text"].strip()]
            history = tuple({"role": "user" if message["direction"] == "inbound" else "assistant",
                             "content": message["text"].strip()[:2000]} for message in prior_text[-12:])
        # 2026-11-25 权威判定标准（用户最终确认）：is_latest 拆分为纯视口/
        # 渲染判定（滚动到底+渲染尾==模型尾），不再混入「最后买家消息==会话
        # 最后一条消息」的尾部成分——商家的平台自动回复（欢迎语/自动应答）
        # 在买家消息之后时，平台仍提示红点/超时并要求人工回复，旧判定会把该
        # 会话误判为已回复（真机 ...21804 误跳过根因）。尾部成分保留在
        # is_unreplied（普通事件流消息路径防重复发送）；官方待回复快照候选
        # （pending_reply_authorized）在 core 决策层豁免尾部成分。防重发由
        # records 状态机（SENT→DUPLICATE）与官方快照消失机制兜底。
        at_latest = data.get("at_latest") is True and bool(incoming)
        at_tail = at_latest and incoming == latest
        snapshot = ReceptionSnapshot(platform=session["platform"], session_id=sid,
            shop_id=identity.get("shop_id", ""), operator_id=identity.get("operator_id", ""),
            customer_uid=identity.get("customer_id", ""), conversation_id=identity.get("conversation_id", ""),
            message_id=incoming.get("message_id", ""), source_text=incoming.get("text", ""),
            page_epoch=f"{self._epochs.get(sid, 0)}:{data.get('baseline', {}).get('document_epoch', '')}",
            observed_at=self.clock(), identity_verified=verified,
            direction="incoming" if incoming.get("direction") == "inbound" else "",
            is_latest=at_latest, is_unreplied=at_tail and incoming.get("kind") in {"text", "image", "video"},
            page_ready=self.host.page_states.get(sid, ("", ""))[0] == "ready",
            observation_complete=not data["diagnostics"],
            baseline_complete=data.get("render_pending", False) is False,
            draft_text="" if data.get("composer_empty") is True else "<manual-input-or-attachment>",
            platform_label=session.get("platform_name", ""), shop_name=session.get("display_name", ""),
            goods_id=str(data.get("goods_id") or ""),
            history=history,
            repeat_answer_notice_id=(data["baseline"].get("repeat_answer_notice_id", "")
                                    if verified and session["platform"] == "pinduoduo" else ""),
            ai_enabled=session.get("ai_enabled") is True, auto_reply_enabled=session.get("auto_reply_enabled") is True,
            sender_is_automated=incoming.get("is_automated_sender") is True,
            suppress_auto_reply=incoming.get("suppress_auto_reply") is True,
            source_kind=incoming.get("kind", "text"), image_url=incoming.get("image_url", "") if incoming.get("kind") == "image" else "")
        return data, snapshot

    def _consume_read_followup(self, sid, pending, raw):
        """Return True when the current read has already settled a store target."""
        return False

    def _receive(self, sid, token, raw):
        self._assert_ui()
        pending = self._pending.get(sid)
        if not pending or pending["token"] != token:
            return
        self._pending.pop(sid, None)
        if not self._context_valid(sid, pending):
            self.core.invalidate_page(sid)
            self._cancel_pending(sid, pending)
            self._discard_prepared(sid)
            return
        if pending["kind"] in {"send", "confirm"} or "read_budget" in pending:
            # Callback delivery and timer ticks can be reordered by Qt. A late
            # callback must not restart the original bounded confirmation wait.
            now, started = self.clock(), pending.get("started")
            expired = (type(now) not in (int, float) or not math.isfinite(now)
                or type(started) not in (int, float) or not math.isfinite(started)
                or not 0 <= now - started < self._request_read_budget(pending))
            state = self._sends.get(sid)
            if state is not None and state.get("submitted") is True:
                confirmation_started = state.get("confirmation_started")
                expired = expired or (type(confirmation_started) not in (int, float)
                    or not math.isfinite(confirmation_started)
                    or not 0 <= now - confirmation_started < self._confirmation_limit(state))
            if expired:
                if self._can_retry_sdk_confirmation(pending, state, now):
                    self._trace("sdk_confirm_poll_timeout", sid=sid[:8])
                    return
                if self._retry_expired_read(sid, pending):
                    return
                if sid in self._sends:
                    self._finish_send(sid, "SENT_UNVERIFIED")
                message = ("页面读取已超时，本轮未提交回复；接待将重新核验"
                           if pending["kind"] in {"observe", "before_send"} else
                           "发送或回执等待已超时；如发送结果尚未确认，请核对平台，避免重复发送")
                self._status(sid, "ERROR", message)
                return
        try:
            if pending["kind"] == "send":
                result = normalize_send_result(raw)
                if result["submitted"]:
                    state = self._sends[sid]
                    state.update(submitted=True, confirmation_started=self.clock())
                    platform = state["reservation"].job.snapshot.platform
                    sdk_confirmation = (isinstance(self.transport, OwnedPageTransport) and type(raw) is dict
                                        and platform == "douyin" and raw.get("diagnostics") == ["SDK_SEND_DISPATCHED"])
                    if sdk_confirmation:
                        state["sdk_confirmation"] = True
                    if self._receipt_recovery is not None:
                        try:
                            self._receipt_recovery.mark_submitted(state)
                        except Exception:
                            pass  # The pre-send context remains recoverable as uncertain.
                    self._status(sid, "SENT_UNVERIFIED", "已提交平台操作，等待新增平台消息 ID 核验；请核对平台，避免重复发送")
                    # Start the SDK receipt read without waiting for the
                    # next fleet round-robin.
                    if sdk_confirmation:
                        self._pump(sid)
                        # The SDK promise typically settles with its server ack a
                        # few seconds after dispatch; read twice before the
                        # confirmation window closes.
                        for delay in (4000, 9000):
                            QTimer.singleShot(delay, lambda: self._sdk_send_outcome_probe(sid, state, pending))
                elif isinstance(raw, dict) and raw.get("submitted") is False and raw.get("status") in {"BLOCKED", "CANCELLED"}:
                    status, code = _safe_send_diagnostic(raw)
                    self._trace("send_receipt_not_sent", sid=sid[:8], status=status, code=code,
                                detail=_safe_pdd_preflight_detail(raw), confirmed=raw.get("confirmed") is True)
                    self._finish_send(sid, "NOT_SENT", verified_not_sent=(
                        isinstance(self.transport, OwnedPageTransport) and raw.get("verified_not_sent") is True),
                        pre_send_code=code)
                else:
                    # 2026-11-19 诊断：else 分支此前无日志。raw 既非
                    # submitted=True，也非 (submitted=False + BLOCKED/CANCELLED)
                    # ——典型为 runJavaScript 返回 None/非 dict，或字段缺失。
                    status, code = _safe_send_diagnostic(raw)
                    self._trace("send_result_unrecognized", sid=sid[:8], status=status, code=code)
                    self._finish_send(sid, "SENT_UNVERIFIED")
                return
            if pending["kind"] == "confirm":
                state = self._sends.get(sid)
                if state:
                    if state.get("pdd_history_confirmation") is True:
                        return
                    result = confirm_outbound(raw, state["expected"], state["reservation"].candidate_text)
                    confirmed = result.get("confirmed") is True
                    # A missing confirmation is otherwise silent: the send just
                    # ages out into SENT_UNVERIFIED. Record whether the page
                    # produced a new platform message id.
                    self._trace("send_confirm_result", sid=sid[:8], confirmed=confirmed,
                                has_id=bool(result.get("platform_message_id")),
                                diagnostics=result.get("diagnostics"))
                    if confirmed:
                        self._finish_send(sid, "SENT", result["platform_message_id"])
                return
            if self._consume_read_followup(sid, pending, raw):
                return
            data, snapshot = self._snapshot(sid, raw)
            if pending.get("native_account_required") is True and data.get("account_identity_verified") is not True:
                snapshot = replace(snapshot, identity_verified=False)
            if pending["kind"] == "before_send":
                prepared = self._prepared.pop(sid, pending["payload"])
                self.core.observe(snapshot)
                # JVE advice never changes engine eligibility. A refusal here
                # represents an independent policy/context/content condition.
                refused = prepared.may_auto_send is not True
                if prepared.status == "DRAFT_REVIEW" or refused:
                    self._trace("draft_review_hold", sid=sid,
                                reason=getattr(prepared, "reason", "?"))
                    # Transition the in-flight PREPARED ledger row to
                    # DRAFT_REVIEW (not leave it half-way at PREPARED, which is
                    # never re-claimed and would pin the buyer forever).
                    worker_tickets = getattr(self, "_store_worker_tickets", None)
                    owner = worker_tickets.get(sid) if worker_tickets is not None else None
                    tickets = getattr(self, "_store_tickets", None)
                    ticket = tickets.get(sid) if tickets is not None else None
                    try:
                        held = self.core.hold_prepared(prepared, reason=getattr(prepared, "reason", "draft_review"))
                    except Exception:
                        held = None
                    failed_hold = (not isinstance(held, ReplyOutcome) or held.status != "DRAFT_REVIEW"
                                   or held.job_id != prepared.job.job_id)
                    cleanup_verified = False
                    if failed_hold:
                        try:
                            cleanup_verified = self.core.cancel_old_prepared_only(prepared) is True
                        except Exception:
                            pass  # Preserve unknown ownership; surface ERROR below.
                    # A synchronous callback may already have changed ownership.
                    # Never apply an old completion to its successor.
                    if (not self._context_valid(sid, pending)
                            or sid in self._pending or sid in self._prepared
                            or (worker_tickets is not None and worker_tickets.get(sid) is not owner)
                            or (tickets is not None and tickets.get(sid) is not ticket)):
                        return
                    if failed_hold:
                        message = ("候选处理异常，旧任务已停止，请核对该会话；本轮未自动发送"
                                   if cleanup_verified else
                                   "候选处理及旧任务清理状态未核验，请核对店铺及会话；本轮未自动发送")
                        self._status(sid, "ERROR", message)
                        # Store controller handles ERROR by pausing; the base
                        # controller needs an explicit pause. Guard re-entry.
                        if (self._context_valid(sid, pending)
                                and sid not in self._pending
                                and sid not in self._prepared
                                and (worker_tickets is None or worker_tickets.get(sid) is owner)
                                and (tickets is None or tickets.get(sid) is ticket)):
                            self.set_enabled(sid, False)
                        return
                    self._status(sid, "DRAFT_REVIEW", "AI 候选未获发送放行，需人工核对；本轮未自动发送")
                    return
                reserved = self.core.reserve_send(prepared, snapshot)
                if not isinstance(reserved, SendReservation):
                    self._trace("reserve_rejected", sid=sid,
                                status=getattr(reserved, "status", "?"),
                                reason=getattr(reserved, "reason", "?"))
                    text = ("该买家有发送结果待核验，请人工处理当前会话"
                            if getattr(reserved, "reason", None) == "buyer_delivery_held"
                            else "候选保留待核对，当前条件未允许自动发送")
                    self._status(sid, reserved.status, text)
                    return
                valid, reason = self.core.validate_reservation(reserved, snapshot)
                if not valid or not self._scope_permits(reserved):
                    self._trace("pre_send_cancel", sid=sid, valid=valid,
                                scope=self._scope_permits(reserved), reason=reason)
                    outcome = self.core.complete_send(reserved, SendAdapterResult(status="NOT_SENT",
                        reservation_id=reserved.reservation_id, side_effect_started=False))
                    if outcome.status == "CANCELLED":
                        self._status(sid, "CANCELLED", "发送前条件已变化，自动发送已撤销")
                    else:
                        # Nothing was dispatched by this branch, but a failed
                        # durable settlement can leave the reservation unknown.
                        # Keep its exact guard and prevent later sends until it
                        # can be reconciled, instead of claiming cancellation.
                        self._unverified_dispatches.setdefault(sid, {})[reserved.reservation_id] = self.clock()
                        self._status(sid, "SENT_UNVERIFIED", "发送保护状态待核验，自动接待已暂停")
                    return
                state = {"reservation": reserved, "expected": data, "submitted": False, "committed": False}
                self._sends[sid] = state
                if not self._request(sid, "send", state):
                    self._trace("send_request_rejected", sid=sid)
                    self._finish_send(sid, "NOT_SENT")
                return
            job = self.core.observe(snapshot, allow_new_job=sid not in self._workers)
            if data["diagnostics"]:
                text = ("只读观察：仅查看本店当前打开的会话，不生成自动回复或发送"
                        if self.capability(sid)["mode"] == "read_only" else
                        "平台身份、消息或页面适配尚未核验：只显示诊断，不生成或发送")
                self._status(sid, "DIAGNOSTIC", text)
            elif job is not None:
                # 补偿成功：busy 期间被跳过的消息已取得 job，停止复查链。
                if self._busy_retry.pop(sid, None):
                    self._trace("busy_retry_drained", sid=sid, msg_id=snapshot.message_id)
                self._start_worker(sid, job)
            else:
                outcome = self.core.last_outcomes.get(sid)
                # 2026-11-19 微信店 SKIPPED 根因观测：observe 返回 None 时记录
                # outcome 的 status/reason + 触发消息 id + 是否已在 baseline。
                try:
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning(
                        "[auto_reply] observe_none sid={} msg_id={} status={} reason={} "
                        "kind={} source_len={} pending={}",
                        sid[:12], snapshot.message_id,
                        getattr(outcome, "status", None), getattr(outcome, "reason", None),
                        snapshot.source_kind, len(snapshot.source_text or ""),
                        snapshot.pending_reply_authorized)
                except Exception:
                    pass
                # 2026-11-22 busy 补偿：core 在 ledger claim 之前就 SKIPPED，
                # 消息未登记且各平台 reader 不重发 → 启动定时复查链，待
                # worker/发送释放后重新读页面快照处理该消息。非 busy 的
                # SKIPPED 表示消息已处理或本就不该处理，清除待补偿。
                if getattr(outcome, "reason", None) == "shop_worker_busy":
                    if sid not in self._busy_retry:
                        self._busy_retry[sid] = 12
                        QTimer.singleShot(1500, lambda: self._drain_busy_retry(sid))
                    self._trace("busy_deferred", sid=sid, msg_id=snapshot.message_id,
                                remaining=self._busy_retry[sid])
                else:
                    self._busy_retry.pop(sid, None)
                if outcome:
                    latest = data.get("latest_message") or {}
                    followup_outbound = (snapshot.identity_verified is True
                        and snapshot.observation_complete is True and snapshot.baseline_complete is True
                        and data.get("account_identity_verified") is True and data.get("at_latest") is True
                        and snapshot.direction == "incoming" and bool(snapshot.message_id)
                        and bool(snapshot.conversation_id) and latest.get("direction") == "outbound"
                        and latest.get("id_kind") == "platform" and bool(latest.get("message_id"))
                        and latest.get("conversation_id") == snapshot.conversation_id)
                    text = ("本店自动回复已关闭，本轮未生成或发送回复" if outcome.reason == "auto_reply_disabled"
                            else "等待当前会话的完整消息帧，当前未生成或发送回复" if outcome.reason == "baseline_incomplete"
                            else "已建立当前页面基线，不处理历史消息" if outcome.status == "BASELINE"
                            else "已检测到店铺侧后续回复，本轮跳过以免重复；继续等待新消息"
                                if outcome.reason == "message_not_eligible" and followup_outbound
                            else "本轮未取得此消息的处理权，未发起发送。请在平台会话中核对是否已有回复。"
                                if outcome.reason == "duplicate_message"
                            else "该买家有发送结果待核验，请人工处理当前会话"
                                if outcome.reason == "buyer_delivery_held"
                            else "原发送结果待核验，请在平台会话中检查原回复"
                                if outcome.reason == "delivery_unverified_no_retry"
                            else "仅观察本店页面当前打开的会话；没有可处理的新消息")
                    self._status(sid, outcome.status, text)
        except Exception:
            # 2026-11-19 微信店 CONTROLLER_PAUSED 根因：观测/发送确认流程抛
            # 异常被静默吞掉，只落 ERROR。此处补完整 traceback，定位具体
            # 是哪一步（_snapshot / observe / validate_reservation / _request）
            # 抛异常。
            try:
                import traceback as _tb
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[auto_reply] observe_or_send_exception sid={}\n{}",
                    sid[:12], _tb.format_exc())
            except Exception:
                pass
            self.core.invalidate_page(sid)
            self._discard_prepared(sid)
            if sid in self._sends:
                self._finish_send(sid, "SENT_UNVERIFIED")
            self._status(sid, "SENT_UNVERIFIED" if self.has_unverified_dispatch(sid) else "ERROR",
                         "观测或发送核验失败；" + self._committed_warning() if self.has_unverified_dispatch(sid)
                         else "观测或发送核验失败，未提交的候选已撤销")

    def _start_worker(self, sid, job):
        if sid in self._workers:
            return
        worker = _PrepareWorker(self.core, job, self)
        self._workers[sid] = worker
        self.host.workers.append(worker)
        worker.ready.connect(self._worker_ready)
        worker.finished.connect(lambda sid=sid, worker=worker: self._worker_finished(sid, worker))
        self._status(sid, "GENERATING", "DeepSeek 正在生成回复，JVE 提供辅助建议")
        worker.start()

    def _worker_ready(self, prepared):
        sid = prepared.job.snapshot.session_id
        if self._disposed or sid not in self._armed:
            if prepared.status in {"PREPARED", "DRAFT_REVIEW"}:
                self.core.reserve_send(prepared, prepared.job.snapshot)
            return
        if prepared.status not in {"PREPARED", "DRAFT_REVIEW"}:
            blocked = {
                "ai_disabled": "AI 生成未开启，且没有命中的固定回复规则；本轮未生成回复",
                "auto_reply_disabled": "本店自动回复已关闭，本轮未生成或发送回复",
                "strategy_unavailable": "没有可用的固定回复规则，本轮未生成或发送回复",
                "empty_source": "当前没有可核验的客户消息，本轮跳过",
                "invalid_context": "当前接待上下文未通过核验，本轮跳过",
                "identity_unverified": "平台身份尚未核验，暂不生成或发送回复",
                "llm_unavailable": "AI 配置或模型服务暂不可用，本轮未生成回复",
                "empty_candidate": "本轮没有生成可用候选，未发送",
                "knowledge_unavailable": "本店知识资料未能核验，暂不自动回复",
                "jev_unavailable": "该条记录使用旧版 JVE 状态；当前 JVE 仅提供建议",
                "jev_error": "该条记录使用旧版 JVE 状态；当前 JVE 仅提供建议",
                "jev_rejected": "该条记录使用旧版 JVE 状态；当前 JVE 仅提供建议",
                "unverified_action_claim": "回复声称已执行尚未核实的平台操作，保留供人工核对",
                "policy_rejected": "当前回复范围禁止自动发送，候选保留供人工核对",
                "shop_settings_unavailable": "店铺 AI 配置读取失败，本轮未生成或发送回复",
                "repeat_answer_unavailable": "重复答复提醒仍待处理，尚未生成有新内容的答复",
                "image_reference_unverified": "买家图片来源未通过核验，本轮未生成或发送回复",
                "image_download_failed": "买家图片下载失败，本轮未生成或发送回复",
                "image_recognition_unavailable": "买家图片识别暂不可用，本轮未生成或发送回复",
                "human_handoff": "命中转人工规则或关键词，本轮不自动回复，请人工处理",
            }
            self._status(sid, prepared.status, blocked.get(prepared.reason, "候选已失效或生成失败，未发送"))
            return
        if not isinstance(prepared.candidate_text, str) or not prepared.candidate_text.strip():
            self._status(sid, "SKIPPED", "本轮没有可核对的候选，未生成或发送回复")
            return
        draft_note = prepared.verdict_summary or "请核对候选内容；JVE 建议不影响发送许可"
        if prepared.reason == "fallback":
            draft_note = "通用兜底候选，发送结果以平台回执为准。"
            if prepared.verdict_summary:
                draft_note += "\n兜底前的评估记录：\n" + prepared.verdict_summary
        elif (type(prepared.job.metadata) is dict and prepared.job.snapshot.kind != "card"
              and prepared.job.metadata.get("fallback_text") == prepared.candidate_text):
            draft_note = "未答超时兜底候选，发送结果以平台回执为准。\n" + draft_note
        self.draft_ready.emit(sid, prepared.job.snapshot.source_text, prepared.candidate_text, draft_note)
        self._prepared[sid] = prepared
        self._pump(sid)

    def _drain_busy_retry(self, sid):
        """shop_worker_busy 补偿链（通用，覆盖所有平台）。

        每 1.5s 复查一次：worker/发送/确认都释放后，用 _pump 重新读当前
        页面最新快照并观测（不重放旧 snapshot，避免回复过时消息）。job 成功
        创建时 _receive 会清除标记、链自然终止；12 次（约 18s）仍未释放则
        放弃并留痕，绝不无限循环。
        """
        if self._disposed or sid not in self._busy_retry:
            return
        remaining = self._busy_retry.get(sid, 0)
        if remaining <= 0:
            self._busy_retry.pop(sid, None)
            self._trace("busy_retry_exhausted", sid=sid)
            return
        self._busy_retry[sid] = remaining - 1
        if sid in self._armed and sid not in self._pending and sid not in self._workers:
            self._trace("busy_retry_pump", sid=sid, remaining=self._busy_retry[sid])
            try:
                self._pump(sid)
            except Exception:
                pass
        QTimer.singleShot(1500, lambda: self._drain_busy_retry(sid))

    def _worker_finished(self, sid, worker):
        if self._workers.get(sid) is worker:
            self._workers.pop(sid, None)
        if worker in self.host.workers:
            self.host.workers.remove(worker)
        worker.deleteLater()

    def _discard_prepared(self, sid):
        prepared = self._prepared.pop(sid, None)
        if prepared is not None:
            self.core.reserve_send(prepared, prepared.job.snapshot)

    def _cancel_pending(self, sid, previous=None):
        pending = self._pending.pop(sid, None) or previous
        if sid in self._sends:
            state = self._sends[sid]
            unknown = (state.get("committed") or state.get("submitted")
                       or (pending and pending["kind"] == "send" and state.get("sdk_preflight_only") is not True))
            self._finish_send(sid, "SENT_UNVERIFIED" if unknown else "NOT_SENT")

    def _finish_send(self, sid, status, outgoing_id="", *, verified_not_sent=False, pre_send_code=""):
        state = self._sends.pop(sid, None)
        if not state:
            return
        if (status == "SENT_UNVERIFIED" and state.get("sdk_preflight_only") is True
                and state.get("committed") is not True and state.get("submitted") is not True):
            status = "NOT_SENT"  # Only Python can prove the send script was never queued.
        reservation = state["reservation"]
        if state.get("committed") and status == "NOT_SENT" and not verified_not_sent:
            status = "SENT_UNVERIFIED"
        result = SendAdapterResult(status=status, reservation_id=reservation.reservation_id,
            platform_confirmed=status == "SENT", outgoing_message_id=outgoing_id,
            side_effect_started=False if status == "NOT_SENT" else True if status == "SENT" else None)
        douyin_attempt_captured = state.get("douyin_attempt_captured") is True
        outcome = self.core.complete_send(reservation, result, douyin_attempt_captured=douyin_attempt_captured)
        if outcome.status in {"SENT", "CANCELLED"} and douyin_attempt_captured:
            self._douyin_recovery_permits.pop(sid, None)
        if self._receipt_recovery is not None:
            try:
                if (state.get("receipt_id") and result.status == "NOT_SENT" and result.side_effect_started is False
                        and outcome.status == "CANCELLED"
                        and getattr(outcome, "reason", None) == "adapter_cancelled_before_side_effect"):
                    state["not_sent_reservation_id"] = reservation.reservation_id
                self._receipt_recovery.finish_attempt(state)
            except Exception:
                pass  # Never downgrade a platform-confirmed ledger result.
        if state.get("committed") and outcome.status == "SENT_UNVERIFIED":
            self._unverified_dispatches.setdefault(sid, {})[reservation.reservation_id] = self.clock()
        elif outcome.status in {"SENT", "ANSWER_PRESENT"}:
            self._unverified_dispatches.get(sid, {}).pop(reservation.reservation_id, None)
        text = ("平台新增消息 ID 已确认" if outcome.status == "SENT" else
                "平台历史已确认存在回复，发送方未核实" if outcome.status == "ANSWER_PRESENT" else
                "发送状态未核验，请核对平台，避免重复发送" if outcome.status == "SENT_UNVERIFIED" else
                "已在发送前取消，候选回复保留待核对"
                if outcome.status == "CANCELLED" and outcome.reason == "adapter_cancelled_before_side_effect" else
                "发送前条件未通过，候选保留待核对")
        if outcome.status == "CANCELLED" and outcome.reason == "adapter_cancelled_before_side_effect":
            detail = {
                "SDK_INITIALIZATION_PENDING": "平台消息组件仍在初始化",
                "SDK_SEND_CONTEXT_CHANGED": "发送前会话状态已变化",
                "SDK_SEND_PREFLIGHT_TIMEOUT": "发送前平台检查超时",
                "SDK_SEND_LEASE_EXPIRED": "发送前核验已过期",
                "SEND_PREFLIGHT_CHANGED": "发送前会话状态已变化",
                "SEND_DISPATCH_LEASE_EXPIRED": "发送前核验已过期",
            }.get(pre_send_code)
            if detail:
                text = f"{detail}，本轮未发送，候选回复保留待核对"
        self._status(sid, outcome.status, text)

    def dispose(self):
        self._assert_ui()
        if self._disposed:
            return
        self.timer.stop()
        for sid in tuple(self._armed):
            self.core.pause(sid)
            self._cancel_pending(sid)
            self._discard_prepared(sid)
        self._armed.clear()
        self._disposed = True
        if self._receipt_recovery is not None:
            self._receipt_recovery.dispose()
        if self._douyin_recovery is not None:
            self._douyin_recovery.dispose()
        self._douyin_recovery_permits.clear()
        for worker in tuple(self._workers.values()):
            worker.request_stop()

    def wait_for_workers(self, timeout_ms=2000):
        """Bounded shutdown wait; False means the host must retain live workers."""
        self._assert_ui()
        deadline = time.monotonic() + max(0, timeout_ms) / 1000
        for worker in tuple(self._workers.values()):
            if worker.isRunning():
                remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
                if not worker.wait(remaining_ms):
                    return False
        return True
