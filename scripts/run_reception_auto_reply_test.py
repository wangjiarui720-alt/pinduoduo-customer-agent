"""Developer-only, explicitly authorized one-attempt native Douyin acceptance.

Creating this entry does not authorize running it or sending anything. The
operator must review the supplied candidate and arm the selected shop, or give
explicit --arm-once authorization. Normal reception safety guards remain.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys
import threading
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.run_native_reception import _session_reference, choose_session, configure_environment

EXPECTED_SOURCE = "自动回复测试2"
RESULT_PATH = PROJECT_ROOT / "temp" / "onedesk-rea" / "live-auto-reply-test2.json"
PERMIT_DIR = PROJECT_ROOT / "temp" / "onedesk-rea" / "qa-permits"
QA_STATUS_KINDS = {"ARMED", "PAUSED", "UNAVAILABLE", "BASELINE", "DIAGNOSTIC", "SKIPPED", "GENERATING",
                   "PREPARED", "DRAFT_REVIEW", "ERROR", "CANCELLED", "SENT", "SENT_UNVERIFIED", "NOT_OBSERVED"}
QA_DIAGNOSTIC_KINDS = {"IDENTITY_UNVERIFIED", "NOT_AT_LATEST", "INPUT_NOT_EMPTY", "SEND_CONTROL_UNVERIFIED",
                       "MESSAGE_UNVERIFIED", "AUTHENTICATION_UNVERIFIED", "PAGE_UNVERIFIED", "ADAPTER_UNVERIFIED",
                       "OTHER_GUARD"}
QA_TRANSPORT_STATUSES = {"BLOCKED", "CANCELLED", "PREPARED", "WAITING_FOR_REACT", "ABORTED", "SENT_UNVERIFIED", "CONFIRMED"}
QA_TRANSPORT_DIAGNOSTICS = {
    "react_state_timeout", "operation_timeout", "commit_result_unknown", "authorization_revoked",
    "unsupported_send_protocol", "EXPECTED_SNAPSHOT_OR_TEXT_INVALID", "TWO_PHASE_REACT_REQUIRED",
    "NATIVE_SEND_NOT_APPROVED", "NATIVE_SEND_PLATFORM_UNSUPPORTED", "PAGE_ROUTE_MISMATCH",
    "OPERATION_ID_INVALID", "OPERATION_STATE_UNAVAILABLE", "OPERATION_NOT_FOUND", "OPERATION_NOT_PREPARED",
    "SEND_PREPARE_LEASE_EXPIRED", "SEND_PREPARE_ALREADY_CONSUMED", "SEND_PREPARE_CONTEXT_CHANGED",
    "SEND_PREPARE_MANUAL_INPUT_OR_CONTROL_CHANGED", "SEND_PREPARE_CHANGED_AFTER_INPUT", "SEND_PREPARE_INPUT_FAILED",
    "SEND_TEXT_INVALID", "ANOTHER_SEND_PREPARED", "SEND_COMMIT_LEASE_EXPIRED", "SEND_COMMIT_CONTEXT_CHANGED",
    "SEND_COMMIT_GUARD_FAILED", "REACT_CONTROLLED_DRAFT_CHANGED", "SEND_DISPATCH_ALREADY_CONSUMED",
    "SEND_DISPATCH_UNCERTAIN", "SEND_RESULT_INVALID", "OTHER",
    "SDK_MODE_UNSUPPORTED", "SDK_SEND_NONCE_ALREADY_CONSUMED", "SDK_OFFICIAL_WORKSPACE_REQUIRED",
    "SDK_PROFILE_UNVERIFIED", "SDK_SEND_NOT_APPROVED", "SDK_SEND_LEASE_EXPIRED", "SDK_SEND_TEXT_INVALID",
    "SDK_SEND_CONTEXT_CHANGED", "SDK_DISCOVERY_BUDGET_EXHAUSTED", "SDK_DISCOVERY_UNVERIFIED",
    "SDK_MULTIPLE_SERVICE_OWNERS", "SDK_MODERN_SERVICE_NOT_FOUND", "SDK_SERVICE_CHANGED",
    "SDK_NONCE_STATE_UNAVAILABLE", "SDK_NONCE_BUDGET_EXHAUSTED", "SDK_CONVERSATION_NOT_SENDABLE",
    "SDK_CHECK_UNVERIFIED", "SDK_CHECK_UNCERTAIN", "SDK_CONTEXT_CHANGED_AFTER_CHECK",
    "SDK_SERVICE_CHANGED_AFTER_CHECK", "SDK_SEND_DISPATCHED", "SDK_SEND_UNCERTAIN",
    "SDK_NATIVE_CONTEXT_PATH_UNVERIFIED", "SDK_NATIVE_CONTEXT_INSTANCE_REQUIRED", "SDK_NATIVE_CONTEXT_SHAPE_CHANGED",
    "SDK_NATIVE_CONTEXT_REQUIRED",
}
QA_SEND_PROTOCOLS = ("two_phase_react", "native_sdk_v1")
QA_PIN_PHASES = {"not_requested", "checking", "rejected", "locked", "retired"}
QA_PIN_CODES = {"PIN_EARLY_REJECTED", "PIN_REGISTRY_UNVERIFIED", "PIN_REQUEST_EXCEPTION", "PIN_READ_TIMEOUT",
    "PIN_OWNED_PAGE_CHANGED", "PIN_SNAPSHOT_GUARD_REJECTED", "PIN_CALLBACK_EXCEPTION",
    "PIN_RUNTIME_NOT_ARMED", "PIN_BASELINE_NOT_ESTABLISHED", "PIN_RETIRED"}
QA_PIN_GUARDS = ("owned_target_ready", "registry_account_verified", "account_binding_matches",
    "snapshot_identity_verified", "observation_complete", "baseline_complete", "account_identity_verified",
    "at_latest", "composer_empty", "attachments_absent", "render_complete")
QA_READER_CODES = {
    "PAGE_ROUTE_MISMATCH", "ACCOUNT_PAGE_ROUTE_MISMATCH", "CURRENT_OPERATOR_UNVERIFIED",
    "CURRENT_SHOP_ID_UNVERIFIED", "ACCOUNT_IDENTITY_UNVERIFIED", "ACCOUNT_LOGIN_EXPIRED",
    "ACCOUNT_LOGIN_STATE_UNVERIFIED", "ACCOUNT_NETWORK_ERROR", "ACCOUNT_NETWORK_STATE_UNVERIFIED",
    "NATIVE_MESSAGE_LIST_UNAVAILABLE", "NATIVE_MESSAGE_MODELS_UNAVAILABLE",
    "SELECTED_CONVERSATION_ID_AMBIGUOUS", "NATIVE_MESSAGE_DIRECTION_UNVERIFIED",
    "RENDERED_MESSAGE_MODEL_MISMATCH", "NATIVE_MESSAGE_ID_OR_CONTEXT_UNVERIFIED",
    "CURRENT_CUSTOMER_ID_AMBIGUOUS", "NATIVE_MST_READ_FAILED", "NATIVE_COMPOSER_AMBIGUOUS",
    "MANUAL_INPUT_PRESENT", "MANUAL_ATTACHMENT_PRESENT", "SEND_CONTROL_UNVERIFIED",
    "READ_ONLY_NATIVE_ADAPTER", "LATEST_POSITION_UNVERIFIED", "NATIVE_RENDER_PENDING", "OTHER",
    "NATIVE_FIBER_CURRENT_UNVERIFIED", "NATIVE_FIBER_CURRENT_BUDGET_EXHAUSTED", "NATIVE_FIBER_CURRENT_CHANGED",
}
QA_READER_ACCOUNT_CODES = {"CURRENT_OPERATOR_UNVERIFIED", "CURRENT_SHOP_ID_UNVERIFIED",
    "ACCOUNT_IDENTITY_UNVERIFIED", "ACCOUNT_LOGIN_EXPIRED", "ACCOUNT_LOGIN_STATE_UNVERIFIED",
    "ACCOUNT_NETWORK_ERROR", "ACCOUNT_NETWORK_STATE_UNVERIFIED"}
QA_READER_FRAME_KINDS = {"not_observed", "invalid_result", "route_unverified", "account_unverified",
    "list_unavailable", "models_unavailable", "mst_read_failed", "render_pending",
    "reader_guard_failed", "no_fixed_reader_error", "unknown"}
QA_RETIREMENT_TRIGGERS = {"not_retired", "unknown", "snapshot_registry_guard", "snapshot_context_guard",
    "snapshot_bound_account_guard"}
QA_RETIREMENT_REASONS = {"not_retired", "unknown", "registry_binding_guard_failed",
    "verified_account_identity_mismatch", "verified_conversation_identity_mismatch",
    "observed_page_context_difference", "observed_selected_session_difference", "reader_invalid_result",
    "reader_route_unverified", "reader_account_unverified", "reader_list_unavailable",
    "reader_models_unavailable", "reader_mst_read_failed", "reader_render_pending",
    "snapshot_context_unverified"}
QA_RETIREMENT_CHECKS = ("registry_account_verified", "registry_binding_matches", "selected_session_matches",
    "owned_page_matches", "controller_epoch_matches", "document_epoch_matches", "shop_id_matches",
    "operator_id_matches", "customer_id_matches", "conversation_id_matches", "snapshot_identity_verified",
    "account_identity_verified", "observation_complete", "baseline_complete", "context_matches")


def _fixed_reader_codes(values):
    if not isinstance(values, list):
        return []
    return sorted({value if isinstance(value, str) and value in QA_READER_CODES else "OTHER"
                   for value in values[:64]})


def sanitized_reader_observation(raw):
    """Describe the raw reader result, never infer why its page became unreadable."""
    present = isinstance(raw, dict)
    raw = raw if present else {}
    identity = raw.get("identity") if isinstance(raw.get("identity"), dict) else {}
    baseline = raw.get("baseline") if isinstance(raw.get("baseline"), dict) else {}
    codes = _fixed_reader_codes(raw.get("diagnostics"))
    account = _fixed_reader_codes(raw.get("account_diagnostics"))
    eligibility = _fixed_reader_codes(raw.get("eligibility_diagnostics"))
    known = set(codes + account + eligibility)
    if not present:
        kind = "invalid_result"
    elif known & {"PAGE_ROUTE_MISMATCH", "ACCOUNT_PAGE_ROUTE_MISMATCH"}:
        kind = "route_unverified"
    elif "NATIVE_MST_READ_FAILED" in known:
        kind = "mst_read_failed"
    elif "NATIVE_MESSAGE_LIST_UNAVAILABLE" in known:
        kind = "list_unavailable"
    elif "NATIVE_MESSAGE_MODELS_UNAVAILABLE" in known:
        kind = "models_unavailable"
    elif known & QA_READER_ACCOUNT_CODES:
        kind = "account_unverified"
    elif "NATIVE_RENDER_PENDING" in known:
        kind = "render_pending"
    elif codes or account:
        kind = "unknown" if known == {"OTHER"} else "reader_guard_failed"
    else:
        kind = "no_fixed_reader_error"
    return {"frame_kind": kind, "raw_result_present": present,
        "diagnostic_codes": codes, "account_diagnostic_codes": account,
        "eligibility_diagnostic_codes": eligibility,
        "account_identity_verified": raw.get("account_identity_verified")
            if type(raw.get("account_identity_verified")) is bool else None,
        "identity_fields_present": {field: isinstance(identity.get(field), str) and bool(identity[field].strip())
            for field in ("shop_id", "operator_id", "customer_id", "conversation_id")},
        "document_epoch_present": isinstance(baseline.get("document_epoch"), str) and bool(baseline["document_epoch"]),
        "model_baseline_present": isinstance(baseline.get("model_message_ids"), list),
        "position_proof_present": isinstance(raw.get("position_proof"), dict)}


def _safe_reader_observation(value):
    """Re-sanitize cached diagnostics before acceptance JSON/console output."""
    if not isinstance(value, dict):
        return None
    fields = value.get("identity_fields_present")
    fields = fields if isinstance(fields, dict) else {}
    kind = value.get("frame_kind")
    return {"frame_kind": kind if isinstance(kind, str) and kind in QA_READER_FRAME_KINDS else "unknown",
        **{key: value.get(key) if type(value.get(key)) is bool else None
           for key in ("raw_result_present", "account_identity_verified", "document_epoch_present",
                       "model_baseline_present", "position_proof_present")},
        **{key: _fixed_reader_codes(value.get(key)) for key in
           ("diagnostic_codes", "account_diagnostic_codes", "eligibility_diagnostic_codes")},
        "identity_fields_present": {key: fields.get(key) if type(fields.get(key)) is bool else None
            for key in ("shop_id", "operator_id", "customer_id", "conversation_id")}}


def sanitized_retirement_observation(value, *, retired=False):
    value = value if isinstance(value, dict) else {}
    checks = value.get("checks") if isinstance(value.get("checks"), dict) else {}
    fallback = "unknown" if retired else "not_retired"
    trigger, reason = value.get("trigger"), value.get("reason")
    return {"trigger": trigger if isinstance(trigger, str) and trigger in QA_RETIREMENT_TRIGGERS else fallback,
        "reason": reason if isinstance(reason, str) and reason in QA_RETIREMENT_REASONS else fallback,
        # A guard trigger is evidence, not attribution to rendering/user/process failure.
        "root_cause": "unknown",
        "checks": {key: checks.get(key) if type(checks.get(key)) is bool else None for key in QA_RETIREMENT_CHECKS},
        "reader": _safe_reader_observation(value.get("reader"))}


def sanitized_transport_result(raw):
    raw = raw if isinstance(raw, dict) else {}
    status = raw.get("status")
    codes = raw.get("diagnostic_codes", raw.get("diagnostics"))
    codes = codes[:64] if isinstance(codes, list) else ["OTHER"]
    return {"status": status if isinstance(status, str) and status in QA_TRANSPORT_STATUSES else "OTHER",
            "submitted": raw.get("submitted") if type(raw.get("submitted")) is bool else None,
            "confirmed": raw.get("confirmed") if type(raw.get("confirmed")) is bool else None,
            "diagnostic_codes": sorted({code if isinstance(code, str) and code in QA_TRANSPORT_DIAGNOSTICS
                                        else "OTHER" for code in codes})}


def sanitized_position_proof(raw):
    if not isinstance(raw, dict):
        return {}
    proof = {}
    for key in ("scroller_count", "rendered_message_count", "model_count"):
        value = raw.get(key)
        if type(value) is int and 0 <= value <= 1_000_000:
            proof[key] = value
    for key in ("scroll_height", "client_height", "scroll_top", "gap_to_bottom"):
        value = raw.get(key)
        if type(value) in (int, float) and -1e9 <= value <= 1e9 and math.isfinite(value):
            proof[key] = value
    for key in ("rendered_tail_matches_model", "last_model_server_id_present"):
        if type(raw.get(key)) is bool:
            proof[key] = raw[key]
    if raw.get("rendered_tail_kind") in ("text", "unverified", "none"):
        proof["rendered_tail_kind"] = raw["rendered_tail_kind"]
    return proof


def diagnostic_categories(codes):
    """Only fixed categories may leave memory; never forward raw diagnostics."""
    categories = set()
    for code in codes:
        code = code if isinstance(code, str) else ""
        if "IDENTITY" in code:
            category = "IDENTITY_UNVERIFIED"
        elif "LATEST" in code:
            category = "NOT_AT_LATEST"
        elif "MANUAL_INPUT" in code or "ATTACHMENT" in code or "COMPOSER" in code:
            category = "INPUT_NOT_EMPTY"
        elif "AUTH" in code or "LOGIN" in code:
            category = "AUTHENTICATION_UNVERIFIED"
        elif "ADAPTER" in code or "PROFILE" in code:
            category = "ADAPTER_UNVERIFIED"
        elif "MESSAGE" in code or "INBOUND" in code or "BASELINE" in code:
            category = "MESSAGE_UNVERIFIED"
        elif "SEND" in code or "CONTROL" in code:
            category = "SEND_CONTROL_UNVERIFIED"
        elif "PAGE" in code or "ROUTE" in code or "NETWORK" in code or "SCHEMA" in code:
            category = "PAGE_UNVERIFIED"
        else:
            category = "OTHER_GUARD"
        categories.add(category)
    return sorted(categories)


def build_parser():
    parser = argparse.ArgumentParser(description="开发验收：人工启用后，仅尝试一次指定飞鸽测试消息")
    parser.add_argument("--session-id", required=True, type=_session_reference, help="已有飞鸽店铺会话 UUID")
    parser.add_argument("--candidate-file", required=True, type=Path, help="已生成并供操作者审阅的 UTF-8 纯文本候选，最多800字")
    parser.add_argument("--permit-id", required=True, type=_session_reference, help="本次明确授权提供的固定 UUID，不自动生成或重用")
    parser.add_argument("--arm-once", action="store_true", help="仅DOM验收：明确授权后目标页面就绪即启用一次；SDK必须亲自锁定当前测试会话")
    parser.add_argument("--send-protocol", choices=QA_SEND_PROTOCOLS, default="two_phase_react",
                        help="本次指定传输路径；不会授权发送、创建许可或改写生产默认")
    return parser


def permit_path(permit_id, directory=None):
    return Path(PERMIT_DIR if directory is None else directory) / (uuid.UUID(permit_id).hex + ".used")


def permit_available(path):
    try:
        Path(path).lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False  # Existing, empty, damaged and symlink records all refuse reuse.


def consume_permit(path):
    """Reserve durably before JVE; never remove even a partial/failed record."""
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(b'{"schema_version":1,"scope":"douyin_auto_test2","state":"consumed"}\n')
            stream.flush()
            os.fsync(stream.fileno())
        return True
    except OSError:
        return False


def read_candidate(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("candidate_too_large")
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip()
    if (not text or len(text) > 800
            or any(ord(char) < 32 and char not in "\n\t" for char in text)):
        raise ValueError("candidate_invalid")
    return text


def choose_existing_douyin(registry, session_id):
    return choose_session(registry, "douyin", session_id=session_id, create_if_missing=False)


def _skip(reason="strategy_unavailable"):
    return {"text": "", "jev_available": False, "may_auto_send": False,
            "reason": reason, "verdict_summary": ""}


class OneShotEngine:
    """One exact message may evaluate the approved direct reply, at most once."""

    def __init__(self, session_id, candidate, *, permit_id, permit_dir=None, reply_engine=None):
        self.session_id, self.candidate = session_id, candidate
        self.permit_path = permit_path(permit_id, permit_dir)
        self.permit_state = "available" if permit_available(self.permit_path) else "blocked"
        self._reply_engine = reply_engine
        self._lock = threading.Lock()
        self._attempted = threading.Event()
        self.snapshot = None  # In memory only; never serialized to acceptance JSON.
        self.jev_available = self.may_auto_send = self.candidate_unchanged = False
        self.require_context_pin = False
        self._context_pin = None
        self._pin_retired = threading.Event()

    @staticmethod
    def context_key(snapshot):
        return tuple(getattr(snapshot, field, None) for field in
            ("session_id", "platform", "shop_id", "operator_id", "customer_uid", "conversation_id", "page_epoch"))

    def lock_context(self, snapshot):
        key = self.context_key(snapshot)
        with self._lock:
            if (self.attempted or self._pin_retired.is_set() or self._context_pin is not None
                    or any(not isinstance(value, str) or not value for value in key)):
                return False
            self._context_pin = key  # Official IDs stay in memory, never acceptance output.
            return True

    def context_matches(self, snapshot):
        return not self._pin_retired.is_set() and self._context_pin == self.context_key(snapshot)

    def retire_context(self):
        self._pin_retired.set()

    @property
    def attempted(self):
        return self._attempted.is_set()

    async def __call__(self, job):
        snapshot = job.snapshot
        if (snapshot.session_id != self.session_id or snapshot.platform != "douyin"
                or snapshot.source_text != EXPECTED_SOURCE):
            return _skip()
        if snapshot.identity_verified is not True:
            return _skip("identity_unverified")
        if snapshot.auto_reply_enabled is not True:
            return _skip("auto_reply_disabled")
        with self._lock:
            if self.require_context_pin and not self.context_matches(snapshot):
                return _skip("invalid_context")
            if self._attempted.is_set():
                return _skip()
            self.snapshot = snapshot
            self._attempted.set()
            if not consume_permit(self.permit_path):
                self.permit_state = "blocked"
                return _skip("invalid_context")
            self.permit_state = "consumed"
        try:
            if self._reply_engine is None:
                from core.reception_reply_engine import ReceptionReplyEngine
                self._reply_engine = ReceptionReplyEngine()
            result = await self._reply_engine.prepare(
                source_text=snapshot.source_text, platform=snapshot.platform,
                platform_label=snapshot.platform_label or "抖音", shop_id=snapshot.shop_id,
                customer_uid=snapshot.customer_uid, identity_verified=snapshot.identity_verified,
                shop_name=snapshot.shop_name, goods_id=snapshot.goods_id, history=snapshot.history,
                knowledge_context=snapshot.knowledge_context, policy_context=snapshot.policy_context,
                ai_enabled=snapshot.ai_enabled, auto_reply_enabled=snapshot.auto_reply_enabled,
                direct_reply=self.candidate,
            )
            self.candidate_unchanged = isinstance(result, dict) and result.get("text") == self.candidate
            if not self.candidate_unchanged:
                return _skip("invalid_context")
            self.jev_available = result.get("jev_available") is True
            self.may_auto_send = (self.jev_available and result.get("may_auto_send") is True
                                  and result.get("reason") == "ready")
            return result
        except Exception:
            return _skip("jev_error")


def make_controller_factory(engine, *, arm_once=False, send_protocol="two_phase_react"):
    """Only the exact selected session receives the experimental send profile."""
    if send_protocol not in QA_SEND_PROTOCOLS:
        raise ValueError("qa_send_protocol_unsupported")
    sdk_mode = send_protocol == "native_sdk_v1"
    if sdk_mode and arm_once:
        raise ValueError("sdk_requires_current_conversation_lock")
    if sdk_mode:
        engine.require_context_pin = True
    from PyQt6.QtCore import QTimer, pyqtSignal
    from core.reception_dom import DEFAULT_PROFILES
    from ui.reception_auto_reply import NativeAutoReplyController

    def profile_provider(session):
        profile = copy.deepcopy(DEFAULT_PROFILES.get(session["platform"]))
        if session["session_id"] == engine.session_id and session["platform"] == "douyin":
            if not isinstance(profile, dict) or profile.get("reader") != "douyin_native_mst_v1":
                raise ValueError("native_profile_unavailable")
            profile.update(read_only=False, allow_send=True, send_protocol=send_protocol)
            return profile
        # Only the selected session above may hold send authority. The shipped
        # Pinduoduo default is now an approved production send profile, and
        # validate_profile rejects a read-only pdd reader outright, so the only
        # safe answer for any other session is "no profile at all": a QA run
        # must never inherit production delivery authority by default.
        if isinstance(profile, dict) and profile.get("reader") == "pdd_native_delivery":
            return None
        return profile

    class OneShotController(NativeAutoReplyController):
        _qa_engine_sid = engine.session_id
        qa_pin_changed = pyqtSignal(bool, str)
        _qa_pin_result = pyqtSignal(str, object)
        qa_send_protocol = send_protocol
        qa_observation = None
        qa_observation_epoch = None
        qa_last_status = "NOT_OBSERVED"
        qa_last_transport_result = None
        _qa_runtime_auto = False
        _qa_runtime_started = False
        _qa_runtime_retired = False

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._qa_pin_pending = None
            self._qa_pin_arming = False
            self._qa_pin_page = None
            self.qa_pin_phase, self.qa_pin_reject_code = "not_requested", None
            self.qa_pin_requests, self.qa_pin_last_checks = 0, {}
            self.qa_reader_observation, self.qa_reader_observation_epoch = None, None
            self.qa_retirement_observation = None
            self._qa_pin_result.connect(self._pin_receive)

        def _record_snapshot_retirement(self, trigger, *, data=None, snapshot=None, bound=None):
            """Capture the first observed guard trigger; never change its decision."""
            if self.qa_retirement_observation is not None:
                return
            try:
                pin = engine._context_pin
                pin = pin if isinstance(pin, tuple) and len(pin) == 7 else None
                data = data if isinstance(data, dict) else {}
                identity = data.get("identity") if isinstance(data.get("identity"), dict) else {}
                baseline = data.get("baseline") if isinstance(data.get("baseline"), dict) else {}
                errors = data.get("diagnostics") if isinstance(data.get("diagnostics"), list) else []
                account_verified = data.get("account_identity_verified") is True
                keys = ("shop_id", "operator_id", "customer_id", "conversation_id")
                matches = {}
                for index, field in enumerate(keys, 2):
                    value = identity.get(field)
                    proven = (pin is not None and account_verified and isinstance(value, str) and bool(value)
                              and "IDENTITY_UNVERIFIED:" + field not in errors)
                    matches[field + "_matches"] = value == pin[index] if proven else None
                current_sid = getattr(self.host, "current_session_id", None)
                browser = self.host.browsers.get(engine.session_id)
                page = self._page(browser) if browser is not None else None
                current_epoch = self._epochs.get(engine.session_id)
                pin_epoch = pin[6].partition(":") if pin is not None else ("", "", "")
                doc_epoch = baseline.get("document_epoch")
                registry = bound if isinstance(bound, dict) else None
                registry_matches = (registry.get("identity_verified") is True
                    and tuple(registry.get(key) for key in ("session_id", "platform", "shop_id", "user_id")) == pin[:4]) \
                    if registry is not None and pin is not None else None
                checks = {**matches,
                    "registry_account_verified": registry.get("identity_verified")
                        if registry is not None and type(registry.get("identity_verified")) is bool else None,
                    "registry_binding_matches": False if trigger == "snapshot_registry_guard" else registry_matches,
                    "selected_session_matches": current_sid == engine.session_id
                        if isinstance(current_sid, str) and bool(current_sid) else None,
                    "owned_page_matches": page is self._qa_pin_page
                        if page is not None and self._qa_pin_page is not None else None,
                    "controller_epoch_matches": str(current_epoch) == pin_epoch[0]
                        if current_epoch is not None and pin_epoch[1] else None,
                    "document_epoch_matches": doc_epoch == pin_epoch[2]
                        if isinstance(doc_epoch, str) and bool(doc_epoch) and pin_epoch[1] else None,
                    "snapshot_identity_verified": getattr(snapshot, "identity_verified", None),
                    "account_identity_verified": data.get("account_identity_verified"),
                    "observation_complete": getattr(snapshot, "observation_complete", None),
                    "baseline_complete": getattr(snapshot, "baseline_complete", None),
                    "context_matches": engine.context_matches(snapshot) if snapshot is not None else None}
                reader = _safe_reader_observation(self.qa_reader_observation)
                kind = reader.get("frame_kind") if reader else "unknown"
                if trigger == "snapshot_registry_guard":
                    reason = "registry_binding_guard_failed"
                elif account_verified and any(checks[key] is False for key in ("shop_id_matches", "operator_id_matches")):
                    reason = "verified_account_identity_mismatch"
                elif account_verified and any(checks[key] is False for key in ("customer_id_matches", "conversation_id_matches")):
                    reason = "verified_conversation_identity_mismatch"
                elif any(checks[key] is False for key in ("owned_page_matches", "controller_epoch_matches", "document_epoch_matches")):
                    reason = "observed_page_context_difference"
                elif checks["selected_session_matches"] is False:
                    reason = "observed_selected_session_difference"
                elif "reader_" + kind in QA_RETIREMENT_REASONS:
                    reason = "reader_" + kind
                else:
                    reason = "snapshot_context_unverified"
                self.qa_retirement_observation = sanitized_retirement_observation(
                    {"trigger": trigger, "reason": reason, "checks": checks, "reader": reader}, retired=True)
            except Exception:
                # Diagnostics may never interrupt the existing fail-closed guard.
                self.qa_retirement_observation = sanitized_retirement_observation(None, retired=True)

        def _pin_note(self, phase, code=None):
            # Diagnostics only; retirement cannot be hidden by an old callback.
            if self.qa_pin_phase == "retired" and phase != "retired":
                return
            self.qa_pin_phase = phase
            self.qa_pin_reject_code = code

        def _sdk_current_page(self):
            sid = engine.session_id
            browser = self.host.browsers.get(sid)
            return (not self._disposed and not getattr(self.host, "_disposed", False)
                    and getattr(self.host, "current_session_id", "") == sid and browser is not None
                    and browser.session.get("session_id") == sid and browser.session.get("platform") == "douyin"
                    and self.host.page_states.get(sid, ("", ""))[0] == "ready"
                    and self._page(browser) is not None)

        def _sdk_bound_account_matches_pin(self):
            # Always read the registry itself: the runtime auto-policy overlay
            # cannot supply verification or replace a revoked official binding.
            try:
                bound = self.host.registry.get(engine.session_id)
                pin = engine._context_pin
                return (isinstance(bound, dict) and pin is not None
                        and bound.get("identity_verified") is True
                        and (bound.get("session_id"), bound.get("platform"), bound.get("shop_id"), bound.get("user_id")) == pin[:4])
            except (OSError, ValueError):
                return False

        def lock_current_test_conversation(self):
            """One owned-page read; no business call, no permit consumption."""
            self._assert_ui()
            if self.qa_pin_phase != "retired":
                self.qa_pin_requests = min(1000, self.qa_pin_requests + 1)
                self.qa_pin_last_checks = {}
            if (not sdk_mode or self._qa_pin_pending is not None or self._qa_runtime_started
                    or self._qa_runtime_retired or engine.attempted or not self._sdk_current_page()):
                self._pin_note("checking" if self._qa_pin_pending else "rejected", "PIN_EARLY_REJECTED")
                self.qa_pin_changed.emit(False, "当前不能开始；请选择目标店铺，打开自己的测试会话并滚动到底部。")
                return False
            sid = engine.session_id
            reject_code = "PIN_REQUEST_EXCEPTION"
            try:
                session = super()._session(sid)
                self.qa_pin_last_checks = {"owned_target_ready": True,
                    "registry_account_verified": session.get("identity_verified") is True}
                if (session.get("identity_verified") is not True or not session.get("shop_id")
                        or not session.get("user_id") or session.get("platform") != "douyin"):
                    reject_code = "PIN_REGISTRY_UNVERIFIED"
                    raise ValueError("official_account_required")
                browser = self.host.browsers[sid]
                self.bind_browser(sid, browser)
                page, token = self._page(browser), uuid.uuid4().hex
                self._qa_pin_pending = {"token": token, "browser": browser, "page": page,
                    "epoch": self._epochs.get(sid), "bound": (session["shop_id"], session["user_id"]),
                    "deadline": self.clock() + 5.0}
                self._pin_note("checking")
                self.qa_pin_changed.emit(False, "正在只读核验当前测试会话；尚未启用或占用许可。")
                self.transport.snapshot(page, session, self._profile(session),
                    lambda raw: self._qa_pin_result.emit(token, raw) if not self._disposed else None)
                QTimer.singleShot(5000, lambda: self._pin_expired(token))
                return True
            except Exception:
                self._qa_pin_pending = None
                self._pin_note("rejected", reject_code)
                self.qa_pin_changed.emit(False, "当前官方身份或页面无法核验；本次未启用、未占用许可。")
                return False

        def _pin_expired(self, token):
            if self._qa_pin_pending and self._qa_pin_pending["token"] == token:
                self._qa_pin_pending = None
                self._pin_note("rejected", "PIN_READ_TIMEOUT")
                self.qa_pin_changed.emit(False, "只读核验超时；本次未启用，迟到结果不会启动。")

        def _pin_receive(self, token, raw):
            pending = self._qa_pin_pending
            if not pending or pending["token"] != token:
                return
            self._qa_pin_pending = None
            sid = engine.session_id
            reject_code = "PIN_CALLBACK_EXCEPTION"
            try:
                if (not self._sdk_current_page() or self._qa_runtime_retired
                        or self.clock() >= pending["deadline"]
                        or self.host.browsers.get(sid) is not pending["browser"]
                        or self._page(pending["browser"]) is not pending["page"]
                        or self._epochs.get(sid) != pending["epoch"]):
                    reject_code = "PIN_READ_TIMEOUT" if self.clock() >= pending["deadline"] else "PIN_OWNED_PAGE_CHANGED"
                    self.qa_pin_last_checks["owned_target_ready"] = False
                    raise ValueError("owned_page_changed")
                bound = super()._session(sid)
                data, snapshot = self._snapshot(sid, raw)
                self.qa_pin_last_checks = {
                    "owned_target_ready": True, "registry_account_verified": bound.get("identity_verified") is True,
                    "account_binding_matches": pending["bound"] == (bound.get("shop_id"), bound.get("user_id"))
                        and (snapshot.shop_id, snapshot.operator_id) == pending["bound"],
                    "snapshot_identity_verified": snapshot.identity_verified is True,
                    "observation_complete": snapshot.observation_complete is True,
                    "baseline_complete": snapshot.baseline_complete is True,
                    "account_identity_verified": data.get("account_identity_verified") is True,
                    "at_latest": data.get("at_latest") is True, "composer_empty": data.get("composer_empty") is True,
                    "attachments_absent": data.get("attachments_present") is False,
                    "render_complete": data.get("render_pending") is False}
                if (bound.get("identity_verified") is not True
                        or pending["bound"] != (bound.get("shop_id"), bound.get("user_id"))
                        or (snapshot.shop_id, snapshot.operator_id) != pending["bound"]
                        or snapshot.identity_verified is not True or snapshot.observation_complete is not True
                        or snapshot.baseline_complete is not True or data.get("account_identity_verified") is not True
                        or data.get("at_latest") is not True or data.get("composer_empty") is not True
                        or data.get("attachments_present") is not False or data.get("render_pending") is not False
                        or not engine.lock_context(snapshot)):
                    reject_code = "PIN_SNAPSHOT_GUARD_REJECTED"
                    raise ValueError("current_conversation_unverified")
                self._qa_pin_page = pending["page"]
                self._qa_pin_arming = True
                try:
                    self.set_enabled(sid, True)
                finally:
                    self._qa_pin_arming = False
                if not self.is_enabled(sid):
                    reject_code = "PIN_RUNTIME_NOT_ARMED"
                    raise ValueError("runtime_not_armed")
                _, baseline = self._snapshot(sid, raw)
                self.core.observe(baseline)  # First complete pinned frame is history, even an old marker.
                if self.core._states[sid].baseline_needed:
                    reject_code = "PIN_BASELINE_NOT_ESTABLISHED"
                    raise ValueError("baseline_not_established")
                self._status(sid, "BASELINE", "已锁定自己的当前测试会话并建立历史基线；仅等待此会话的新指定测试消息")
                self._pin_note("locked")
                self.qa_pin_changed.emit(True, "当前测试会话已锁定且基线已建立；现在仅等待新消息“" + EXPECTED_SOURCE + "”。切客、暂停或换页后不再启动。")
            except Exception:
                self._pin_note("rejected", reject_code)
                if self._qa_runtime_started or engine._context_pin is not None:
                    self.set_enabled(sid, False)
                self.qa_pin_changed.emit(False, "当前会话、位置或输入条件未通过核验；本次未启用，不占用许可。")
            restore = getattr(self.host, "_restore_auto_controls", None)
            if callable(restore):
                restore()

        def _page_changed(self, sid, browser):
            if sdk_mode and sid == engine.session_id and (self._qa_pin_pending or self._qa_runtime_started):
                self.set_enabled(sid, False)
            super()._page_changed(sid, browser)

        def tick(self):
            if sdk_mode and self._qa_runtime_started and not self._sdk_current_page() and not self._qa_runtime_retired:
                self.set_enabled(engine.session_id, False)
            super().tick()

        def _send_authorized(self, sid, pending, initial_session, token):
            if sdk_mode:
                if not self._sdk_bound_account_matches_pin():
                    self.set_enabled(engine.session_id, False)
                    return False
                reservation = (pending.get("payload") or {}).get("reservation")
                source = getattr(getattr(reservation, "job", None), "snapshot", None)
                if (not self._sdk_current_page() or self._qa_pin_page is not pending.get("page")
                        or source is None or not engine.context_matches(source)):
                    return False
            return super()._send_authorized(sid, pending, initial_session, token)

        def _session(self, sid):
            session = super()._session(sid)
            if ((arm_once or sdk_mode) and sid == engine.session_id and self._qa_runtime_auto and self.is_enabled(sid)):
                session = {**session, "auto_reply_enabled": True}
            return session

        def _status(self, sid, kind, text):
            if sid == engine.session_id:
                self.qa_last_status = kind if kind in QA_STATUS_KINDS else "OTHER"
            super()._status(sid, kind, text)

        def _receive(self, sid, token, raw):
            pending = self._pending.get(sid)
            if (sid == engine.session_id and pending and pending.get("token") == token
                    and pending.get("kind") == "send"):
                self.qa_last_transport_result = sanitized_transport_result(raw)
            super()._receive(sid, token, raw)

        def _snapshot(self, sid, raw):
            if sid == engine.session_id:
                self.qa_reader_observation = sanitized_reader_observation(raw)
                self.qa_reader_observation_epoch = self._epochs.get(sid)
            if (sdk_mode and sid == engine.session_id and self._qa_runtime_started
                    and not self._qa_runtime_retired and not self._sdk_bound_account_matches_pin()):
                self._record_snapshot_retirement("snapshot_registry_guard")
                self.set_enabled(sid, False)
            data, snapshot = super()._snapshot(sid, raw)
            if sid == engine.session_id:
                bound = super()._session(sid)
                if sdk_mode and self._qa_runtime_started and not self._qa_runtime_retired and (
                        not self._sdk_bound_account_matches_pin()
                        or not self._sdk_current_page() or not engine.context_matches(snapshot)
                        or snapshot.identity_verified is not True or data.get("account_identity_verified") is not True):
                    self._record_snapshot_retirement("snapshot_context_guard", data=data, snapshot=snapshot, bound=bound)
                    self.set_enabled(sid, False)
                if self._qa_runtime_auto and any(
                    bound.get(key) and data.get("identity", {}).get(field)
                    and bound[key] != data["identity"][field]
                    for key, field in (("shop_id", "shop_id"), ("user_id", "operator_id"))
                ):
                    self._record_snapshot_retirement("snapshot_bound_account_guard", data=data, snapshot=snapshot, bound=bound)
                    self.set_enabled(sid, False)
                self.qa_observation_epoch = self._epochs.get(sid)
                self.qa_observation = {
                    "identity_verified": snapshot.identity_verified is True,
                    "at_latest": snapshot.is_latest is True,
                    "is_unreplied": snapshot.is_unreplied is True,
                    "composer_empty": data.get("composer_empty") is True,
                    "exact_marker_observed": ("yes" if snapshot.source_text == EXPECTED_SOURCE else "no")
                        if snapshot.message_id else "unknown",
                    "diagnostic_codes": diagnostic_categories(data.get("diagnostics", [])
                        + data.get("account_diagnostics", []) + data.get("eligibility_diagnostics", [])),
                    "position_proof": sanitized_position_proof(data.get("position_proof")),
                }
            return data, snapshot

        def set_enabled(self, sid, enabled):
            if sdk_mode and enabled and not (sid == engine.session_id and self._qa_pin_arming
                    and not self._qa_runtime_started and not self._qa_runtime_retired and not engine.attempted):
                self._status(sid, "PAUSED", "SDK单次验收须使用锁定当前测试会话按钮；不能从本店自动回复或启动参数绕过")
                return
            if sid == engine.session_id and not enabled:
                self._qa_pin_pending = None
                self._qa_runtime_auto = False
                if arm_once or sdk_mode:
                    self._qa_runtime_retired = True
                if sdk_mode:
                    engine.retire_context()
                    self._pin_note("retired", self.qa_pin_reject_code or "PIN_RETIRED")
                    self.qa_pin_changed.emit(False, "本次验收已停止；不会重新锁定、启用或重发。")
            if enabled and (sid != engine.session_id or engine.attempted
                            or (arm_once and self._qa_runtime_retired)):
                if sid == engine.session_id:
                    self._qa_runtime_auto = False
                super().set_enabled(sid, False)
                self._status(sid, "PAUSED", "单次验收仅允许指定店铺的一次测试，当前没有新的发送授权")
                return
            if (arm_once or sdk_mode) and sid == engine.session_id and enabled:
                self._qa_runtime_auto = self._qa_runtime_started = True
            super().set_enabled(sid, enabled)

        def dispose(self):
            self._qa_pin_pending = None
            self._qa_runtime_auto = False
            self._qa_runtime_retired = True
            if sdk_mode:
                engine.retire_context()
                self._pin_note("retired", self.qa_pin_reject_code or "PIN_RETIRED")
            super().dispose()

    def factory(host):
        return OneShotController(host, engine=engine, profile_provider=profile_provider,
                                 **({"confirmation_timeout": 12.0} if sdk_mode else {}))

    return factory


class ArmOnceWhenReady:
    """A single explicit startup arm; never retry after pause/reload/close."""

    def __init__(self, ui, engine, *, enabled=False):
        self.ui, self.engine, self.done = ui, engine, not enabled

    def poll(self):
        if self.done:
            return
        if (getattr(self.ui, "_disposed", False) or self.engine.attempted
                or getattr(self.ui.auto_controller, "_qa_runtime_retired", False)):
            self.done = True
            return
        sid = self.engine.session_id
        browser = self.ui.browsers.get(sid)
        if browser is None or self.ui.page_states.get(sid, ("not_opened", ""))[0] != "ready":
            return
        self.done = True
        if browser.session.get("platform") == "douyin" and browser.session.get("session_id") == sid:
            self.ui.auto_controller.set_enabled(sid, True)
            self.ui._restore_auto_controls()


class OneShotAcceptance:
    """Observe one ledger item; keep confirmation polling after submission."""

    def __init__(self, ui, engine, path=RESULT_PATH, *, output=None, arm_once=False):
        self.ui, self.engine, self.path = ui, engine, Path(path)
        self.output = sys.stdout if output is None else output
        self.done = False
        self.result = None
        self.armer = ArmOnceWhenReady(ui, engine, enabled=arm_once)
        self._save("waiting", "awaiting_operator_arm_and_new_exact_message")

    def _target_state(self):
        """Read existing controller state only; never add a page observation."""
        controller, sid = self.ui.auto_controller, self.engine.session_id
        is_enabled = getattr(controller, "is_enabled", None)
        armed = callable(is_enabled) and is_enabled(sid) is True
        page_state = getattr(self.ui, "page_states", {}).get(sid, ("not_opened", ""))[0]
        if page_state not in {"not_opened", "loading", "ready", "error"}:
            page_state = "unknown"
        state = getattr(controller.core, "_states", {}).get(sid)
        context_known = state is not None and state.context is not None
        same_page = getattr(controller, "qa_observation_epoch", None) == getattr(controller, "_epochs", {}).get(sid)
        observation = getattr(controller, "qa_observation", None) if same_page else None
        observation = observation if isinstance(observation, dict) else {}
        last_status = getattr(controller, "qa_last_status", "NOT_OBSERVED")
        marker = observation.get("exact_marker_observed", "unknown")
        pin_phase = getattr(controller, "qa_pin_phase", "not_requested")
        pin_code = getattr(controller, "qa_pin_reject_code", None)
        checks = getattr(controller, "qa_pin_last_checks", {})
        checks = checks if isinstance(checks, dict) else {}
        count = getattr(controller, "qa_pin_requests", 0)
        reader = (getattr(controller, "qa_reader_observation", None)
                  if getattr(controller, "qa_reader_observation_epoch", None) == getattr(controller, "_epochs", {}).get(sid)
                  else None)
        return {"armed": armed, "page_state": page_state,
            "pin_phase": pin_phase if isinstance(pin_phase, str) and pin_phase in QA_PIN_PHASES else "not_requested",
            "pin_reject_code": pin_code if isinstance(pin_code, str) and pin_code in QA_PIN_CODES else None,
            "pin_pending": getattr(controller, "_qa_pin_pending", None) is not None,
            "pin_runtime_retired": getattr(controller, "_qa_runtime_retired", False) is True,
            "pin_request_count": count if type(count) is int and 0 <= count <= 1000 else 0,
            "last_pin_guard_checks": {key: checks.get(key) if type(checks.get(key)) is bool else None
                                      for key in QA_PIN_GUARDS},
            "test_conversation_locked": bool(getattr(controller, "_qa_runtime_started", False)
                                              and not getattr(controller, "_qa_runtime_retired", False)
                                              and getattr(self.engine, "_context_pin", None) is not None),
            "last_status": last_status if last_status in QA_STATUS_KINDS else "OTHER",
            "baseline_ready": bool(armed and page_state == "ready" and same_page and context_known and not state.baseline_needed),
            **{key: observation.get(key) if type(observation.get(key)) is bool else None
               for key in ("identity_verified", "at_latest", "is_unreplied", "composer_empty")},
            "exact_marker_observed": marker if marker in {"unknown", "yes", "no"} else "unknown",
            "position_proof": sanitized_position_proof(observation.get("position_proof")),
            "last_reader_observation": _safe_reader_observation(reader),
            "retirement_observation": sanitized_retirement_observation(
                getattr(controller, "qa_retirement_observation", None),
                retired=getattr(controller, "_qa_runtime_retired", False) is True),
            "diagnostic_codes": sorted({code if code in QA_DIAGNOSTIC_KINDS else "OTHER_GUARD"
                                        for code in observation.get("diagnostic_codes", [])})}

    def _save(self, state, reason, *, confirmed=False, submitted=False):
        transport_result = getattr(self.ui.auto_controller, "qa_last_transport_result", None)
        result = {"schema_version": 1, "platform": "douyin", "mode": "one_shot_qa",
            "send_protocol": getattr(self.ui.auto_controller, "qa_send_protocol", "two_phase_react")
                if getattr(self.ui.auto_controller, "qa_send_protocol", "two_phase_react") in QA_SEND_PROTOCOLS else "OTHER",
            "state": state, "reason": reason, "attempts": int(self.engine.attempted),
            "exact_test_message_matched": self.engine.attempted,
            "candidate_unchanged": self.engine.candidate_unchanged,
            "jev_available": self.engine.jev_available, "may_auto_send": self.engine.may_auto_send,
            "send_submitted_or_unknown": submitted, "platform_message_confirmed": confirmed,
            "permit_state": getattr(self.engine, "permit_state", "unknown"),
            "last_transport_result": sanitized_transport_result(transport_result) if transport_result is not None else None,
            "target": self._target_state()}
        if result == self.result:
            return
        self.result = result
        temporary = self.path.with_name(self.path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(self.result, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError:
            print('{"event":"qa_result_unavailable","state":"error"}', file=self.output, flush=True)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        print(json.dumps({"event": "native_one_shot_qa", **self.result}, ensure_ascii=False), file=self.output, flush=True)

    def _finish(self, state, reason, *, confirmed=False, submitted=False):
        self.done = True
        self.ui.auto_controller.set_enabled(self.engine.session_id, False)
        self.ui._restore_auto_controls()
        self._save(state, reason, confirmed=confirmed, submitted=submitted)

    def poll(self):
        if self.done:
            return
        self.armer.poll()
        if not self.engine.attempted:
            controller = self.ui.auto_controller
            if (getattr(controller, "qa_send_protocol", "") == "native_sdk_v1"
                    and getattr(controller, "_qa_runtime_retired", False) is True):
                self._finish("stopped", "test_context_retired_before_attempt")
                return
            self._save("waiting", "awaiting_operator_arm_and_new_exact_message")
            return
        controller = self.ui.auto_controller
        status = controller.core.status_for(self.engine.snapshot)
        if status == "SENT":
            self._finish("passed", "platform_outbound_id_confirmed", confirmed=True, submitted=True)
        elif status == "SENT_UNVERIFIED":
            if self.engine.session_id not in controller._sends:
                self._finish("unverified", "final_delivery_unverified_no_retry", submitted=True)
        elif status in {"DRAFT_REVIEW", "CANCELLED", "ERROR", "SKIPPED"}:
            self._finish("stopped", {"DRAFT_REVIEW": "jev_draft_requires_manual_review", "CANCELLED": "attempt_cancelled",
                "ERROR": "attempt_failed", "SKIPPED": "attempt_blocked"}[status])
        if not self.done:
            self._save("running", "awaiting_platform_confirmation" if status == "SENT_UNVERIFIED" else "attempt_in_progress",
                       submitted=status == "SENT_UNVERIFIED")

    def cancel(self):
        if self.done:
            return
        self.armer.done = True
        self.poll()
        if not self.done:
            uncertain = self.engine.attempted and self.ui.auto_controller.core.status_for(self.engine.snapshot) == "SENT_UNVERIFIED"
            self._finish("unverified" if uncertain else "stopped", "operator_closed_before_final_confirmation",
                         submitted=bool(uncertain))


def add_qa_review(ui, candidate, *, arm_once=False, send_protocol="two_phase_react"):
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QKeySequence, QShortcut
    from PyQt6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget
    panel = QWidget(ui)
    layout = QVBoxLayout(panel)
    sdk_mode = send_protocol == "native_sdk_v1"
    activation = ("请先打开自己的测试会话并滚动到底部，审阅候选后点击下方锁定按钮；" if sdk_mode else
                  "本次依据明确授权，在目标页面就绪后启用一次；" if arm_once
                  else "请审阅下方候选后，亲自点击本店自动回复；")
    label = QLabel("单次验收：仅等待新消息“" + EXPECTED_SOURCE + "”。" + activation
                   + "先等待‘已建立当前页面基线’，再从买家端发送测试文字。基线前出现的测试文字不回补，一次尝试后停止。")
    label.setWordWrap(True)
    layout.addWidget(label)
    reply = QPlainTextEdit(candidate, panel)
    reply.setReadOnly(True)
    reply.setMaximumHeight(105)
    layout.addWidget(reply)
    if sdk_mode:
        controller = ui.auto_controller
        original_restore = ui._restore_auto_controls
        button = ui.auto_reply_button
        try:
            button.toggled.disconnect(ui._auto_reply_toggled)
        except (TypeError, RuntimeError):
            pass

        def restore_sdk_controls():
            original_restore()
            button.setEnabled(False)
            button.setToolTip("SDK单次验收须在下方锁定自己的当前会话；此开关不会参与本次验收")

        ui._restore_auto_controls = restore_sdk_controls
        restore_sdk_controls()
        start = QPushButton("锁定当前测试会话并开始本次验收（Ctrl+Alt+L）", panel)
        start.setObjectName("qa-lock-current-test-conversation")
        stop = QPushButton("停止本次验收", panel)
        stop.setObjectName("qa-stop-current-test-conversation")
        pin_status = QLabel("尚未锁定；不会自动启用、占用许可或补发历史消息。", panel)
        pin_status.setWordWrap(True)

        def pin_changed(locked, text):
            pin_status.setText(text)
            start.setEnabled(not locked and not controller._qa_runtime_started
                             and not controller._qa_runtime_retired and controller._qa_pin_pending is None)
            restore_sdk_controls()

        controller.qa_pin_changed.connect(pin_changed)
        start.clicked.connect(controller.lock_current_test_conversation)
        shortcut = QShortcut(QKeySequence("Ctrl+Alt+L"), panel)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.activated.connect(start.click)
        panel.qa_start_shortcut = shortcut
        stop.clicked.connect(lambda: controller.set_enabled(controller._qa_engine_sid, False))
        layout.addWidget(start)
        layout.addWidget(stop)
        layout.addWidget(pin_status)
    ui.layout().insertWidget(1, panel)


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.send_protocol == "native_sdk_v1" and args.arm_once:
        print('{"event":"qa_sdk_requires_current_conversation_lock","state":"blocked"}', flush=True)
        return 2
    if not permit_available(permit_path(args.permit_id)):
        print('{"event":"qa_permit_unavailable","state":"blocked"}', flush=True)
        return 2
    try:
        candidate = read_candidate(args.candidate_file)
    except (OSError, UnicodeError, ValueError):
        print('{"event":"qa_candidate_unavailable","state":"blocked"}', flush=True)
        return 2
    configure_environment()
    from PyQt6.QtCore import Qt, QTimer, QCoreApplication, QEvent
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QApplication
    from scripts.reception_runtime_diagnostics import RuntimeDiagnostics
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    runtime_diagnostics = RuntimeDiagnostics(RESULT_PATH.with_name("sdk-qa-runtime-lifecycle.jsonl"),
        project_root=PROJECT_ROOT).install(qt=True, python=False,
            fault_path=RESULT_PATH.with_name("sdk-qa-runtime-python-stacks.log"))
    app = ui = monitor = timer = None
    try:
        app = QApplication([str(Path(__file__).resolve())])
        runtime_diagnostics.bind_application(app)
        runtime_diagnostics.lifecycle("startup")
        app.setApplicationName("多多智能客服 · 单次验收")
        app.setFont(QFont("Microsoft YaHei" if os.name == "nt" else "sans-serif", 9))
        from ui.native_reception import NativeReceptionUI
        engine = OneShotEngine(args.session_id, candidate, permit_id=args.permit_id)
        ui = NativeReceptionUI(import_legacy=False, auto_controller_factory=make_controller_factory(
            engine, arm_once=args.arm_once, send_protocol=args.send_protocol))
        if ui._host_lock_failed:
            print('{"event":"host_already_running","state":"blocked"}', flush=True)
            return 3
        if ui._registry_error or ui._catalog_error or ui.auto_controller is None:
            print('{"event":"qa_reception_unavailable","state":"blocked"}', flush=True)
            return 2
        try:
            session = choose_existing_douyin(ui.registry, args.session_id)
        except ValueError:
            print('{"event":"requested_douyin_session_unavailable","state":"blocked"}', flush=True)
            return 2
        ui._restored = True
        add_qa_review(ui, candidate, arm_once=args.arm_once, send_protocol=args.send_protocol)
        ui.setWindowTitle("多多智能客服 · 单次自动回复验收")
        available = app.primaryScreen().availableGeometry()
        ui.resize(min(1500, max(600, available.width() - 40)), min(950, max(450, available.height() - 60)))
        monitor = OneShotAcceptance(ui, engine, arm_once=args.arm_once)
        timer = QTimer(ui)
        timer.setInterval(100)
        timer.timeout.connect(monitor.poll)
        timer.start()
        ui.show()
        def open_target():
            ui.open_session(session["session_id"])
            browser = ui.browsers.get(session["session_id"])
            if browser is not None:
                runtime_diagnostics.bind_renderer(browser.view)

        QTimer.singleShot(0, open_target)
        runtime_diagnostics.lifecycle("event_loop_start")
        exit_code = app.exec()
        runtime_diagnostics.lifecycle("event_loop_exit", exit_code=exit_code)
        return exit_code
    except Exception:
        runtime_diagnostics.python_exception(sys.exc_info()[0], sys.exc_info()[2])
        print('{"event":"qa_startup_failed","state":"error"}', flush=True)
        return 2
    finally:
        try:
            runtime_diagnostics.lifecycle("shutdown")
            if timer is not None:
                timer.stop()
            if ui is not None:
                ui.dispose()
            if monitor is not None:
                monitor.cancel()
            if app is not None:
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
        finally:
            runtime_diagnostics.close()


if __name__ == "__main__":
    raise SystemExit(main())
