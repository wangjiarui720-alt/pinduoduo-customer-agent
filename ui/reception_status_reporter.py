"""Local, read-only health reporting without account IDs or customer content."""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import time
import uuid

from core.reception_decision_diagnostics import project_reply_decision

from PyQt6.QtCore import QTimer, Qt


DEFAULT_STATUS_PATH = Path(__file__).resolve().parents[1] / "runtime/reception_fleet_status.json"


def reception_preparing_detail(page_state, account_state, reason=None):
    """Describe the current prerequisite without implying listener readiness."""
    if page_state == "loading":
        return "接待页加载中 · 尚未建立消息监听"
    if page_state == "error":
        return "接待页加载失败 · 尚未建立消息监听"
    if page_state == "ready":
        if account_state == "mismatch":
            return "当前账号与店铺绑定不一致 · 请核对登录账号"
        if account_state == "unverified":
            return "接待页已加载 · 当前账号尚未核验"
        if account_state == "verified":
            if reason == "BACKEND_BASELINE_PENDING":
                return "本店账号已核验 · 正在建立消息监听基线"
            return "本店账号已核验 · 等待消息源就绪"
    return ""


def reception_status_category(state, session, *, receive_warning=None, account_state=None):
    """Classify a fleet snapshot for the store list and overview."""
    if account_state == "mismatch" or type(state) is not dict:
        return "attention"
    phase, reason = state.get("phase"), state.get("reason")
    if (type(phase) is not str or type(reason) is not str
            or any(type(state.get(key)) is not bool for key in ("enabled", "ready"))
            or any(key in state and type(state[key]) is not bool for key in (
                "desired", "reconnecting", "stop_unverified", "unverified_dispatch", "dispatch_pending"))
            or any(key in state and type(state[key]) is not str for key in (
                "recovery_phase", "preflight_phase", "last_reply_phase"))
            or state.get("platform", "") not in ("", session.get("platform"))):
        return "attention"
    if (phase in {"STOP_UNVERIFIED", "SEND_UNVERIFIED"}
            or reason in {"STORE_DELIVERY_UNVERIFIED", "STORE_GUARD_UNAVAILABLE", "RECEIVE_RESULT_UNVERIFIED",
                          "STOP_UNVERIFIED", "DELIVERY_UNVERIFIED", "LOGIN_REQUIRED", "ACCOUNT_MISMATCH",
                          "LIVE_IDENTITY_UNVERIFIED", "PAGE_LOAD_FAILED", "PDD_AUTH_EXPIRED", "PDD_AUTH_FAILED"}
            or state.get("last_reply_phase") in ("SENT_UNVERIFIED", "SEND_UNVERIFIED")
            or state.get("preflight_reason") == "STOP_UNVERIFIED"
            or state.get("stop_unverified") is True
            or (state.get("unverified_dispatch") is True and state.get("dispatch_pending") is not True)
            or state.get("recovery_phase") == "BLOCKED"):
        return "attention"
    if phase == "RECONNECTING" or state.get("reconnecting") is True:
        return "reconnecting"
    if phase in {"STARTING", "PREPARING"} or (
            phase in {"OFF", "PAUSED"} and state.get("preflight_phase") == "CHECKING"):
        if callable(receive_warning) and receive_warning(session.get("session_id")):
            return "attention"
        return "preparing"
    if (phase == "RUNNING" and state["enabled"] and state["ready"]
            and session.get("identity_verified") is True):
        if session.get("platform") == "douyin" and account_state == "unverified":
            return "attention"
        return "ready"
    if not state["enabled"] and not state["ready"]:
        if phase == "PAUSED" and reason == "EXPLICIT_PAUSE":
            return "off"
        if reason in {"PILOT_OTHER_STORE_DISABLED", "DUPLICATE_ACCOUNT", "SHOP_ALREADY_ACTIVE"}:
            return "off"
        if (phase == "OFF" and reason == "NOT_ENABLED" and state.get("desired") is not True
                and session.get("auto_reply_enabled") is False and state.get("preflight_phase") != "FAILED"):
            return "off"
    return "attention"


def count_requested_reception_stores(report, total):
    """Count each store once across preparing, reconnecting and admitted requests."""
    stores = report.get("stores")
    if type(stores) is not dict or len(stores) != total:
        return None
    if any(type(row) is not dict or type(row.get("requested")) is not bool
           or type(row.get("desired", False)) is not bool for row in stores.values()):
        return None
    return sum(row["requested"] or row.get("desired", False) for row in stores.values())


# Explicit codebook, never an uppercase-pattern pass-through for private data.
_CODES = frozenset("""
    ACCOUNT_AND_SOURCE_READY ACCOUNT_CHANGED ACCOUNT_MISMATCH ACK ACTIVE ANSWER_PRESENT ARMED RECEIVE_RESULT_UNVERIFIED
    LOGIN_REQUIRED
    ATTEMPT_LEDGER_LIMIT AUTHENTICATED_SOURCE_PENDING AUTH_EXPIRED AUTH_FAILED AUTH_OK
    AUTH_OR_SOURCE_FAILED AUTH_PENDING AUTH_TIMEOUT AUTOMATIC_SEND_UNSUPPORTED BACKEND_BASELINE_PENDING
    BACKEND_DELIVERY_PENDING BACKEND_ENABLE_FAILED BACKEND_NOT_ENABLED BACKEND_READY BACKEND_STATE_UNVERIFIED BASELINE
    BASELINE_CONTRACT_MISMATCH BASELINE_OR_EVENTS_PENDING BASELINE_PENDING BASELINE_READY BASELINE_REJECTED
    BASELINE_UNVERIFIED BINARY_BUFFERED BINARY_BUFFER_CAPACITY BINARY_CANDIDATE_UNVERIFIED BINARY_DEADLINE_EXPIRED
    BINARY_DECODER_FAILED BINARY_DECODER_REJECTED BINARY_FORMAT_UNVERIFIED BINARY_FRAME_EXPIRED BINARY_JOIN_PENDING
    BINARY_RESULT_STALE BINARY_SCOPE_OR_DEADLINE BINARY_UNVERIFIED BINDING_CHANGED BLOCKED
    BOUND_REFERENCE_ONLY BUDGET_EXCEEDED BUSY BUYER_OBSERVATION_LIMIT CACHE_NOT_READY
    CANCELLED CANDIDATE_QUEUED CANDIDATE_UNVERIFIED CAPACITY CDP_BINARY_DELIVERY_READY CDP_DUAL_DELIVERY_READY
    CDP_DUAL_DELIVERY_UNVERIFIED VERIFIED_CDP_DUAL_TEXT_DELIVERY VERIFIED_CDP_DUAL_BINARY_DELIVERY
    CDP_TEXT_DELIVERY_READY CHANGED_BEFORE_NETWORK CHECKED CHECKING CLEANUP_UNCONFIRMED
    CLOCK_UNVERIFIED CONFIG_INVALID CONFIRMED CONTEXT_SCOPE_MISMATCH CONTROLLER_HANDOFF_REJECTED
    CONTROLLER_PAUSED CUSTOMER_ID_UNVERIFIED DEADLINE_FALSE DECODER_CAPACITY_CHANGED DECODER_CLEANUP_UNCONFIRMED
    DECODER_FAILED DECODER_UNAVAILABLE DELIVERY_CONTRACT_MISMATCH DELIVERY_UNVERIFIED DIAGNOSTIC
    DIAGNOSTIC_UNVERIFIED DISCONNECTED DISPOSED DOCUMENT_CHANGED DRAFT_REVIEW
    DUPLICATE_ACCOUNT ENABLE_REVOKED ENGINE_RESULT_INVALID ERROR EVENT_NOT_ADMITTED
    EVENT_OR_QUEUE_REJECTED EVENT_QUEUED EXCLUDED EXISTING_CONTROLLER_OWNS_REPLY EXPIRED
    CONTROLLER_REJECTED CONTROLLER_COMPLETED_SYNCHRONOUSLY OBLIGATION_LEDGER_UNAVAILABLE
    OBLIGATION_AWAITING_CONFIRMATION OBLIGATION_AWAITING_BUYER_RECEIPT OBLIGATION_MESSAGE_CHANGED OBLIGATION_NEEDS_HUMAN
    OBLIGATION_CLOSED OBLIGATION_RETRY_WAIT PDD_CONSULTATION_CARD_NEEDS_HUMAN PDD_ORDER_CONFIRMATION_NEEDS_HUMAN
    PDD_SILENT_RECOMMENDATION_NEEDS_HUMAN
    EXPLICIT_ENABLE EXPLICIT_PAUSE EXPLICIT_STOP FAILED FOCUS_ENABLE_FAILED
    FOCUS_ENABLE_REJECTED FOCUS_PENDING FOCUS_RECHECK_REJECTED FOCUS_START_FAILED FOCUS_START_REJECTED
    FOCUS_SUPERSEDED_OR_REJECTED FRAME_BEFORE_CUT GENERATING HELD IDENTITY_CONFLICT
    IDENTITY_UNVERIFIED     INBOX_CONVERSATION_UNVERIFIED INBOX_RESERVATION_UNAVAILABLE INBOX_SEND_RESERVATION_UNAVAILABLE INSPECTION_FAILED
    INITIALIZING INVALID JOINED JOIN_EXPIRED LIVE LIVE_IDENTITY_UNVERIFIED
    LOGIN_AND_SOURCE_CHECK LOGIN_OR_SOURCE_NOT_READY MONITORING NEWER_INBOUND_RECEIVED NONE
    NOT_ATTACHED NOT_ENABLED NOT_SENT NOT_STARTED NO_VERIFIED_RESULT PENDING_REPLY_QUEUED
    PENDING_REPLY_UNVERIFIED PENDING_REPLY_SEPARATE_ADMISSION_REQUIRED PENDING_PROOF_EXPIRED
    PENDING_FRESH_PROOF_UNVERIFIED
    PENDING_TARGET_BUSY VERIFIED_PENDING_REPLY PENDING_CANDIDATE_CHANGED PENDING_CONTEXT_UNVERIFIED
    OBSERVATION_ONLY OBSERVER_SCOPE_UNVERIFIED OBSERVER_UNKNOWN_ERROR OFF ONE_ATTEMPT
    OWNED_PAGE_CHANGED OWNED_SLOT_STOPPED PARSED_FRAME_MISMATCH PARTIAL PAUSED PAGE_LOAD_FAILED
    PDD_ACCOUNT_ENGINE_CONFLICT PDD_ACCOUNT_IDENTITY_INVALID PDD_ACCOUNT_MISSING_OR_AMBIGUOUS PDD_ACCOUNT_SCOPE_CHANGED PDD_ACCOUNT_SESSION_CONFLICT
    PDD_ADAPTER_DISPOSED PDD_ALREADY_PREPARED PDD_AUTH_EXPIRED PDD_AUTH_PENDING PDD_BINDING_CHANGED
    PDD_BUSINESS_SOURCE_NOT_READY PDD_CONNECTION_FAILED PDD_CONNECTION_STOPPED PDD_CONSUMER_ALREADY_OWNED PDD_INSPECTION_FAILED
    PDD_LEGACY_BINDING_REQUIRED PDD_NOT_READY PDD_OBSERVER_NOT_PREPARED PDD_OBSERVER_STARTING PDD_PREPARE_FAILED
    PDD_QUEUE_SCOPE_CHANGED PDD_RECONNECTING PDD_SOURCE_AUTH_FAILED PDD_SOURCE_AUTH_TIMEOUT PDD_STOP_PENDING
    PDD_UNVERIFIED_DISPATCH_RETAINED PDD_WORKER_NOT_RUNNING PDD_WORKER_START_REJECTED PENDING PENDING_LIVE_ERROR
    PDD_NATIVE_DELIVERY_UNVERIFIED
    PENDING_LIVE_FALSE PHYSICAL_OWNER_UNVERIFIED PLATFORM_UNSUPPORTED PREFLIGHT_EXPIRED PREFLIGHT_FAILED
    PREFLIGHT_READY PREFLIGHT_REJECTED PREPARING PREVIOUS_SUBMISSION_PENDING PROCESSING
    INGRESS_CACHE_NOT_READY INGRESS_CACHE_UNVERIFIED INGRESS_ROUTE_UNVERIFIED
    INGRESS_DOCUMENT_UNVERIFIED INGRESS_ACCOUNT_UNVERIFIED INGRESS_SOURCE_UNVERIFIED
    PROOF_SHAPE_INVALID QUEUED QUEUE_CAPACITY READY READ_UNVERIFIED
    RECEIVED RECONNECTING REPLIED REQUEST_FAILED REQUEST_TIMEOUT
    RUNNING SCHEDULER_NOT_ARMABLE SCHEDULER_PAUSED SCOPE_CHANGED SCOPE_OR_CONTROLLER_CHANGED
    SCOPE_UNVERIFIED SENDING SEND_UNVERIFIED SENT SENT_UNVERIFIED
    SELLER_OUTBOUND_NEWER
    SERVER_HISTORY_CONFIRMED SERVER_HISTORY_UNVERIFIED RECORD_LIMIT SESSION_LIMIT SESSION_RELEASED SESSION_UNVERIFIED
    SHOP_ALREADY_ACTIVE SHOP_LIMIT SHOP_REMOVAL_PENDING SKIPPED SLOT_UNOWNED SOURCE_CHANGED
    SOURCE_LEASE_EXPIRED SOURCE_NOT_READY SOURCE_OR_PAGE_NOT_READY SOURCE_OR_SCOPE_UNVERIFIED SOURCE_PREFLIGHT_QUEUED SOURCE_START_FAILED
    SOURCE_START_REJECTED SOURCE_STATUS_UNVERIFIED SOURCE_UNVERIFIED STALE STARTED
    STARTING STATUS_UNAVAILABLE STOPPED STOPPING STOP_UNVERIFIED
    STORE_DELIVERY_UNVERIFIED STORE_GUARD_UNAVAILABLE STORE_GUARD_IDENTITY_UNVERIFIED
    SDK_NEW_DELIVERY_READY SUBSCRIPTION_PENDING
    STRICT_HANDLER_ERROR SUBMISSION_ACK_UNVERIFIED SUBMISSION_SCOPE_CHANGED SUBMISSION_SERVER_ID_INVALID SUBMISSION_TICKET_INVALID
    SUPPRESSED TEXT_OBSERVED TEXT_REPLY_ONLY TOKEN_RETIRED TRANSPORT_ATTACHED
    TRANSPORT_NOT_STARTED TRANSPORT_REPLACED UNAVAILABLE UNKNOWN_SEND_RESULT UNREPORTED
    UNVERIFIED VERIFIED WIRE_IDENTITY_UNVERIFIED WIRE_SCHEMA_UNVERIFIED
""".split())
_OUTCOMES = frozenset("ARMED BASELINE PAUSED GENERATING SENT SENT_UNVERIFIED ANSWER_PRESENT DRAFT_REVIEW NOT_SENT CANCELLED ERROR UNAVAILABLE SKIPPED".split())
_ENGINE_CODES = frozenset("""ready invalid_context auto_reply_disabled strategy_unavailable ai_disabled
    empty_source shop_settings_unavailable llm_unavailable empty_candidate jev_unavailable jev_rejected
    identity_unverified knowledge_unavailable policy_rejected unverified_action_claim jev_error""".split())
_SOURCE_CONTRACT_CODES = frozenset("""owned_store_sdk_delivery_v3 owned_store_cdp_text_delivery_v4
    owned_store_cdp_binary_delivery_v5 owned_store_cdp_dual_delivery_v6 sdk_message_receive
    owned_store_pdd_native_delivery_v1 pdd_native_delivery
    owned_cdp_websocket_text owned_cdp_websocket_binary owned_cdp_websocket_text_or_binary""".split())
_FOCUS_CODES = frozenset("""IDLE ACTION READ WAIT NORMALIZED PENDING READ_RESULT_UNVERIFIED
    EXPIRED FOCUS_UNVERIFIED ACCOUNT_UNVERIFIED SCOPE_CHANGED MANUAL_INTERVENTION FOCUS_CHANGED TARGET_BUYER_UNVERIFIED
    FOCUS_REJECTION_UNREPORTED LOCAL_REVOKED PENDING_RETIRED REQUEST_EXPIRED DEADLINE_EXPIRED
    CAPTURE_FAILED STAMP_CHANGED FOCUS_INVOKED FOCUS_ACTION_UNKNOWN FOCUS_SNAPSHOT_REQUIRED
    FOCUS_TARGET_UNVERIFIED FOCUS_CURRENT_PAGE_UNVERIFIED FOCUS_CACHE_NOT_READY FOCUS_READ_FAILED
    FOCUS_DISABLED FOCUS_ROUTE_UNVERIFIED FOCUS_LEASE_EXPIRED FOCUS_PRECOMMIT_CHANGED
    FOCUS_ALREADY_INVOKED FOCUS_NONCE_UNVERIFIED
    focus_ownership_unverified focus_scope_unverified focus_binding_unverified
    focus_held_page_unverified focus_profile_unverified focus_scope_changed OTHER""".split())
# Recovery metadata has its own fixed vocabulary; a code allowed elsewhere is
# not automatically a valid recovery phase or cause.
_RECOVERY_PHASES = frozenset("OFF ACTIVE WAIT_CLEANUP WAIT_PROOF RETRY_WAIT PREPARING BLOCKED".split())
_RECOVERY_REASONS = frozenset("""ACCOUNT_CHECK_TIMEOUT SOCKET_DISCONNECTED SOCKET_ERROR SOCKET_TIMEOUT
    PDD_TITAN_STREAM_ENDED PDD_TITAN_CONNECTION_CLOSED
    COMMAND_TIMEOUT OFF EXPLICIT_START BACKEND_READY BACKEND_BASELINE_PENDING WAIT_CLEANUP WAIT_PROOF RETRY_WAIT RECONNECT_PREPARING
    RECOVERY_BINDING_CHANGED RECOVERY_IDENTITY_REJECTED RECOVERY_STOP_UNVERIFIED
    RECOVERY_CLEANUP_UNCONFIRMED RECOVERY_CAUSE_REJECTED RECOVERY_BACKEND_STOPPED RECOVERY_RETRY_FAILED
    RECOVERY_BACKEND_STALLED STARTUP_WAIT_RETRY
    SHOP_ALREADY_ACTIVE DUPLICATE_ACCOUNT SHOP_REMOVAL_PENDING START_CACHE_NOT_READY
    STORE_DELIVERY_UNVERIFIED STOP_UNVERIFIED""".split())
_BOOL_FIELDS = ("enabled", "requested", "ready", "desired", "reconnecting", "stop_unverified", "unverified_dispatch", "dispatch_pending",
    "in_flight", "pending",
    "source_started", "focus_pending", "transport_present", "transport_started", "network_enabled",
    "account_bound", "cleanup_done", "cleanup_confirmed", "preflight_ready", "draft_available", "receive_result_unverified",
    "decoder_failed", "binary_cleanup_done", "binary_cleanup_confirmed", "cleanup_requires_binary", "invoked", "can_send")
_COUNT_FIELDS = ("queued", "in_flight", "total", "ready", "preparing", "checking", "checked", "preflight_count",
    "last_frame_sequence", "pending_count", "joined_events", "buffered_frames", "buffered_bytes",
    "idle_local_checks", "fresh_capture_checks", "retry_count", "receive_unverified_marked_seconds",
    "preflight_checked_seconds", "realtime_buyer_callback_count")
_RECHECK_CODES = frozenset("""STORE_RUNTIME_OWNERSHIP_UNVERIFIED STORE_RUNTIME_SOURCE_UNVERIFIED
    STORE_RUNTIME_SCOPE_UNVERIFIED STORE_RUNTIME_DOCUMENT_EPOCH_UNVERIFIED STORE_RUNTIME_BINDING_UNVERIFIED
    STORE_RUNTIME_PAGE_UNVERIFIED STORE_RUNTIME_SCOPE_CHANGED STORE_RUNTIME_CONTROLLER_PAUSED
    STORE_RUNTIME_ROUTE_UNVERIFIED STORE_RUNTIME_RECHECK_FAILED""".split())
_CODE_FIELDS = ("phase", "reason", "preflight_phase", "preflight_reason", "last_reply_phase", "last_reply_reason", "last_recheck_failure",
    "last_focus_rejection", "last_read_result", "status", "capture_reason", "contract", "delivery_contract", "delivery_origin")
_BINARY_COUNTS = frozenset("""receipt receipt_verified precut buffered decode_submitted decode_callbacks
    decode_unknown decode_candidates join_submitted join_callbacks joined pending busy excluded deadline_checks
    deadline_failed pending_checks pending_failed first_failures_dropped expired""".split())
# These are the fixed metadata codebooks of OwnedBinaryCandidateDecoder.
# Do not pass through worker reasons, wire metadata, samples or arbitrary keys.
_DECODER_COUNTS = frozenset("accepted decoded candidates unknown stale rejected failures".split())
_DECODER_CANDIDATE_CODES = frozenset("""METADATA_UNVERIFIED COMPRESSION_UNVERIFIED DECOMPRESSION_UNVERIFIED
    DECOMPRESSED_LIMIT OPERATION_LIMIT FIELD_LIMIT PROTOBUF_INVALID PROTOBUF_WIRE_UNVERIFIED
    DUPLICATE_PATH_FIELD MULTIPLE_PATHS_UNVERIFIED CONTENT_UNVERIFIED DUPLICATE_CONTENT
    METADATA_LIMIT METADATA_ENTRY_UNVERIFIED DUPLICATE_METADATA_KEY METADATA_VALUE_UNVERIFIED
    REQUIRED_METADATA_MISSING IDENTITY_UNVERIFIED CONVERSATION_CONFLICT ROLE_UNVERIFIED
    TYPE_UNVERIFIED READ_FAILED OTHER""".split())
_DECODER_LAYOUT_CODES = frozenset("""INPUT_INVALID FRAME_LIMIT FRAME_TOO_SHORT DECOMPRESSION_UNVERIFIED
    DECOMPRESSED_LIMIT OPERATION_LIMIT FIELD_LIMIT PROTOBUF_INVALID PROTOBUF_WIRE_UNVERIFIED
    METADATA_LIMIT SCHEMA_PATH_NOT_FOUND READ_FAILED OTHER""".split())
_FOCUS_CHECKS = frozenset("""platform_matches session_matches shop_matches operator_matches document_matches
    account_verified composer_empty attachments_absent manual_absent customer_matches conversation_matches
    trigger_message_matches identity_verified page_ready observation_complete baseline_complete at_latest is_unreplied""".split())
_PENDING_REPLY_PHASES = frozenset("""OFF WAIT READING READY PARTIAL READ_TIMEOUT UNVERIFIED
    VERIFYING ADMITTING WAIT_IO SOURCE_MANAGED UNSUPPORTED""".split())
_PENDING_COVERAGE = frozenset({"LOADED_CACHE", "PANEL_FIRST_PAGE", "PARTIAL_SAMPLE"})


def _code(value):
    return value if type(value) is str and value in (
        _CODES | _ENGINE_CODES | _FOCUS_CODES | _SOURCE_CONTRACT_CODES | _RECOVERY_REASONS | _RECHECK_CODES) else "UNREPORTED"


def _fixed_decoder_state(raw):
    if type(raw) is not dict:
        return None
    # This worker belongs to the shared source instance. Repeating its metadata
    # in a shop row does not make any of these counts attributable to that shop.
    state = {"scope": "source_instance"}
    state.update({key: raw[key] for key in ("worker_ready", "closed") if type(raw.get(key)) is bool})
    if type(raw.get("pending")) is int and 0 <= raw["pending"] <= 4:
        state["pending"] = raw["pending"]
    if type(raw.get("capacity")) is int and raw["capacity"] == 4:
        state["capacity"] = raw["capacity"]
    counts = raw.get("counts")
    if type(counts) is dict:
        state["counts"] = {key: counts[key] for key in _DECODER_COUNTS
            if type(counts.get(key)) is int and 0 <= counts[key] <= 1000000000}
    raw_diagnostics, diagnostics = raw.get("diagnostics"), {}
    if type(raw_diagnostics) is dict:
        for field, codebook in (("candidate_diagnostics", _DECODER_CANDIDATE_CODES),
                                ("layout_diagnostics", _DECODER_LAYOUT_CODES)):
            values = raw_diagnostics.get(field)
            if type(values) is dict:
                diagnostics[field] = {key: values[key] for key in codebook
                    if type(values.get(key)) is int and 0 <= values[key] <= 1000000000}
    if diagnostics:
        state["diagnostics"] = diagnostics
    return state


def _fixed_source_retirement(raw):
    """Source-local first failure is a diagnostic, never recovery authority."""
    if (type(raw) is not dict or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1
            or type(raw.get("scope")) is not str or raw["scope"] != "source_run" or raw.get("diagnostic_only") is not True
            or raw.get("values_redacted") is not True):
        return None
    # Lazy import: the production source already owns this codebook; importing
    # the reporter itself must not eagerly construct the source/factory graph.
    from ui.reception_store_binary_source import (SOURCE_RUN_RETIRE_REASONS, SOURCE_RUN_REQUEST_ACTIONS,
        SOURCE_RUN_RESPONSE_ACTIONS, SOURCE_RUN_RESPONSE_STATUSES, SOURCE_RUN_RESPONSE_DIAGNOSTICS)
    result = {"schema_version": 1, "scope": "source_run", "diagnostic_only": True, "values_redacted": True}
    for key in ("run_sequence", "retire_count"):
        if type(raw.get(key)) is int and 0 <= raw[key] <= 1000000000:
            result[key] = raw[key]
    if type(raw.get("current_run")) is bool:
        result["current_run"] = raw["current_run"]
    for key in ("first_retire", "first_failure"):
        value = raw.get(key)
        if type(value) is not dict:
            result[key] = None
            continue
        stage = value.get("stage")
        row = {"stage": "SOURCE_RETIRE" if type(stage) is str and stage == "SOURCE_RETIRE" else "UNREPORTED"}
        for name, codes in (("reason", SOURCE_RUN_RETIRE_REASONS), ("request_action", SOURCE_RUN_REQUEST_ACTIONS),
                ("response_action", SOURCE_RUN_RESPONSE_ACTIONS), ("response_status", SOURCE_RUN_RESPONSE_STATUSES),
                ("first_diagnostic", SOURCE_RUN_RESPONSE_DIAGNOSTICS)):
            item = value.get(name)
            row[name] = item if type(item) is str and item in codes else "UNREPORTED"
        for name in ("run_present", "run_active", "run_acknowledged", "context_ready", "context_stopping",
                "request_pending", "response_observed"):
            if type(value.get(name)) is bool:
                row[name] = value[name]
        for name in ("run_sequence", "queue_count", "binary_pending_count"):
            if type(value.get(name)) is int and 0 <= value[name] <= 1000000000:
                row[name] = value[name]
        result[key] = row
    return result


def _fixed_state(raw, *, aggregate=False):
    if type(raw) is not dict:
        return {"phase": "UNAVAILABLE", "reason": "STATUS_UNAVAILABLE"}
    state = {key: raw[key] for key in _BOOL_FIELDS
             if type(raw.get(key)) is bool and (key != "reconnecting" or not aggregate)}
    state.update({key: raw[key] for key in _COUNT_FIELDS
                  if type(raw.get(key)) is int and 0 <= raw[key] <= 100000000})
    if aggregate and type(raw.get("reconnecting")) is int and 0 <= raw["reconnecting"] <= 100000000:
        state["reconnecting"] = raw["reconnecting"]
    state.update({key: _code(raw[key]) if raw[key] is not None else None for key in _CODE_FIELDS if key in raw})
    if "receive_unverified_cause" in raw:
        from ui.reception_store_source import RECEIVE_UNVERIFIED_CAUSES, project_receive_unverified_detail

        cause = raw["receive_unverified_cause"]
        state["receive_unverified_cause"] = (cause if cause is None or
            (type(cause) is str and cause in RECEIVE_UNVERIFIED_CAUSES) else "UNREPORTED")
        if state.get("receive_result_unverified") is True:
            detail = project_receive_unverified_detail(raw.get("receive_unverified_detail"))
            if detail is not None:
                state["receive_unverified_detail"] = detail
    start_rejection = raw.get("start_rejection")
    if type(start_rejection) is str and start_rejection in {
            "SOURCE_UNAVAILABLE", "RECEIVE_RESULT_UNVERIFIED", "SOURCE_CONTEXT_MISSING",
            "SOURCE_START_BUSY", "SOURCE_PREFLIGHT_NOT_READY"}:
        state["start_rejection"] = start_rejection
    failure = raw.get("last_source_failure")
    if type(failure) is dict:
        from ui.reception_store_source import _DIAGNOSTICS, _RESPONSE_CHECKS

        action, check, codes = failure.get("action"), failure.get("check"), failure.get("diagnostics")
        if (type(action) is str and action in {"preflight", "start", "poll"}
                and type(check) is str and check in _RESPONSE_CHECKS):
            state["last_source_failure"] = {"action": action, "check": check,
                "diagnostics": [code for code in codes[:16] if type(code) is str and code in _DIAGNOSTICS]
                if type(codes) is list else []}
    if state.get("reason") == "CONTROLLER_PAUSED":
        signal = raw.get("controller_pause_signal")
        if type(signal) is str and signal in {"PAUSED", "ERROR", "UNAVAILABLE"}:
            state["controller_pause_signal"] = signal
    for key, codebook in (("recovery_phase", _RECOVERY_PHASES), ("recovery_reason", _RECOVERY_REASONS)):
        if key in raw:
            value = raw[key]
            state[key] = value if type(value) is str and value in codebook else "UNREPORTED"
    delay = raw.get("retry_in_seconds")
    if type(delay) in (int, float) and 0 <= delay <= 30 and math.isfinite(delay):
        state["retry_in_seconds"] = delay
    diagnostics = raw.get("diagnostics")
    if type(diagnostics) is dict and diagnostics.get("scope") == "source_instance":
        counts = diagnostics.get("counts")
        if type(counts) is dict:
            state["binary_diagnostics"] = {"scope": "source_instance", "counts": {
                key: counts[key] for key in _BINARY_COUNTS
                if type(counts.get(key)) is int and 0 <= counts[key] <= 1000000000}}
    decoder = _fixed_decoder_state(raw.get("binary_decoder"))
    if decoder is not None:
        state["binary_decoder"] = decoder
    for key in ("last_failure", "last_action_result"):
        if key in raw:
            value = raw[key]
            state[key] = (_fixed_state({k: value[k] for k in ("phase", "reason", "status", "capture_reason", "invoked", "can_send")
                                      if k in value}) if type(value) is dict else None)
    read_diagnostics = raw.get("last_read_diagnostics")
    if type(read_diagnostics) is list:
        state["last_read_diagnostics"] = [
            code for code in read_diagnostics[:16]
            if type(code) is str and code in {"COMPOSER_UNAVAILABLE", "MANUAL_INPUT_PRESENT",
                "SDK_TARGET_BUYER_CHANGED", "SDK_TARGET_MESSAGE_SCOPE_CHANGED", "CONVERSATION_NATIVE_HISTORY_EMPTY",
                "CONVERSATION_LAST_MESSAGE_UNAVAILABLE", "LATEST_MESSAGE_NOT_UNREPLIED_BUYER_TEXT",
                "CONVERSATION_MODEL_BASELINE_UNVERIFIED", "SEND_CONTROL_UNVERIFIED"}
        ]
    checks = raw.get("last_read_checks")
    if type(checks) is dict:
        state["last_read_checks"] = {key: checks[key] for key in _FOCUS_CHECKS if type(checks.get(key)) is bool}
    pending = raw.get("pending_replies")
    if type(pending) is dict:
        phase = pending.get("phase")
        state["pending_replies"] = {
            "phase": phase if type(phase) is str and phase in _PENDING_REPLY_PHASES else "UNREPORTED",
            "can_send": False,
            **{key: pending[key] for key in ("candidate_count", "queued_total", "read_count", "blocked_count", "scanned_count", "total_count")
               if type(pending.get(key)) is int and 0 <= pending[key] <= 1000000000}}
        target = state["pending_replies"]
        coverage = pending.get("coverage")
        if target["phase"] in {"READY", "PARTIAL", "SOURCE_MANAGED"} and type(coverage) is str and coverage in _PENDING_COVERAGE:
            target["coverage"] = coverage
        if target["phase"] in {"READY", "PARTIAL"}:
            from ui.reception_pending import pending_submission_summary
            summary = pending_submission_summary(pending)
            if summary is not None:
                submitted, blocked, reasons = summary
                target["last_blocked_count"] = blocked
                if "last_submission_count" in pending:
                    target.update(last_submission_count=submitted, last_blocked_reasons=reasons)
        if "skipped" in pending or "diagnostics" in pending:
            from ui.reception_pending import (PENDING_DIAGNOSTICS, PENDING_SKIP_COUNTS,
                _system_cards_ok, _watchdog_ok, _stuck_ok, _card_replies_ok, _agent_tails_ok)
            skipped, diagnostics = pending.get("skipped"), pending.get("diagnostics")
            if type(skipped) is dict:
                target["skipped"] = {key: skipped[key] for key in PENDING_SKIP_COUNTS
                    if type(skipped.get(key)) is int and 0 <= skipped[key] <= 32}
            if type(diagnostics) is list:
                target["diagnostics"] = [code for code in diagnostics[:len(PENDING_DIAGNOSTICS)]
                    if type(code) is str and code in PENDING_DIAGNOSTICS]
            # Keep only aggregate diagnostics in the persisted status snapshot.
            for key, limit, validate in (
                    ("system_cards", 8, _system_cards_ok), ("watchdog", 8, _watchdog_ok),
                    ("stuck", 16, _stuck_ok), ("card_replies", 8, _card_replies_ok),
                    ("agent_tails", 8, _agent_tails_ok)):
                rows = pending.get(key)
                if type(rows) is list:
                    kept = [row for row in rows[:limit]
                            if type(row) is dict and all(type(v) is str for k, v in row.items()
                                if key != "watchdog" or k != "first_seen") and validate([{
                                k: v for k, v in row.items() if key != "watchdog" or k != "first_seen"
                            }])]
                    # 校验器只放行脱敏描述符（模板名/scene/role-4 平台文本
                    # 短头）。透传仅限 system_cards（合法行供 UI 展示）；
                    # card_replies/agent_tails/watchdog/stuck 含会话/消息
                    # 标识符与预览文本，只出计数（防泄漏规格）。
                    if kept and key == 'system_cards':
                        target[key] = kept
                    target[f"{key}_sample_count"] = len(kept)
        for key in ("io_busy", "armed", "running", "disposed"):
            if type(pending.get(key)) is bool:
                target[key] = pending[key]
        if type(pending.get("page")) is int and 1 <= pending["page"] <= 256:
            target["page"] = pending["page"]
        if "reason" in pending or "last_failure" in pending:
            from core.reception_pdd_pending_runtime import PDD_PENDING_RUNTIME_REASONS
            for key in ("reason", "last_failure"):
                if key in pending:
                    value = pending[key]
                    target[key] = value if type(value) is str and value in PDD_PENDING_RUNTIME_REASONS else "UNREPORTED"
    source_retirement = _fixed_source_retirement(raw.get("source_run_retirement"))
    if source_retirement is not None:
        state["source_run_retirement"] = source_retirement
    dispatch = raw.get("dispatch_diagnostics")
    if type(dispatch) is dict and type(dispatch.get("transitions")) is list:
        statuses = {"BASELINE", "QUEUED", "FOCUS", "FOCUSED", "HANDOFF", "HANDOFF_UNVERIFIED",
                    "CANCELLED", "COMPLETED", "ANSWER_PRESENT", "SKIPPED", "NOT_SENT", "UNVERIFIED", "SUPERSEDED",
                    "PENDING_PROOF_EXPIRED", "PENDING_FOCUS_RETRY_EXHAUSTED", "WAITING_BUYER_RECEIPT"}
        state["dispatch_diagnostics"] = {"transitions": [
            {"status": item["status"], "previous": item.get("previous") if item.get("previous") in statuses else None}
            for item in dispatch["transitions"][-12:] if type(item) is dict
            and type(item.get("status")) is str and item["status"] in statuses
            and (item.get("previous") is None or type(item.get("previous")) is str)]}
        used, capacity = dispatch.get("record_count"), dispatch.get("record_capacity")
        if (dispatch.get("record_scope") == "scheduler" and type(used) is int and type(capacity) is int
                and 1 <= capacity <= 65536 and 0 <= used <= capacity):
            state["dispatch_diagnostics"].update(record_scope="scheduler", record_count=used, record_capacity=capacity)
    return state


def _read(component, method, sid=None, *, aggregate=False):
    try:
        callback = getattr(component, method)
        return _fixed_state(callback() if sid is None else callback(sid), aggregate=aggregate)
    except Exception:
        return {"phase": "UNAVAILABLE", "reason": "STATUS_UNAVAILABLE"}


def _receipt_recovery_state(controller):
    """Project only fixed diagnostic data; never start a recovery read here."""
    allowed_init = {"NOT_REQUIRED", "INITIALIZING", "CREATED", "INIT_FAILED"}
    allowed_states = {"NOT_SCANNED", "NO_UNRESOLVED", "NO_MATCHING_ACCOUNT", "MATCHED_ACCOUNT_NOT_READY",
                      "AMBIGUOUS_ACCOUNT_BINDING", "SOME_SEND_IN_PROGRESS",
                      "SOME_RETRY_DELAY", "CHECKING_ACCOUNT", "CHECKING_HISTORY", "WAITING_PLATFORM",
                      "CONFIRMED", "READ_UNVERIFIED", "STORE_OR_SESSION_UNAVAILABLE"}
    try:
        init = getattr(controller, "_receipt_recovery_init", None)
        result = {"initialization": init if type(init) is str and init in allowed_init else "NOT_REPORTED"}
        if result["initialization"] != "CREATED":
            return result
        recovery = getattr(controller, "_receipt_recovery", None)
        raw = recovery.diagnostic_snapshot()
        if type(raw) is not dict:
            raise ValueError("invalid_recovery_diagnostic")
        from ui.reception_receipt_recovery import RECEIPT_DIAGNOSTIC_DETAILS, RECEIPT_DIAGNOSTIC_REASONS
        state, last = raw.get("state"), raw.get("last_result")
        result["state"] = state if type(state) is str and state in allowed_states else "UNREPORTED"
        result["last_result"] = last if type(last) is str and last in {"NONE", "CONFIRMED", "UNVERIFIED"} else "UNREPORTED"
        if "last_reason" in raw:
            reason = raw["last_reason"]
            result["last_reason"] = (reason if type(reason) is str and
                                     (reason in RECEIPT_DIAGNOSTIC_REASONS or reason in {"NONE", "UNREPORTED"})
                                     else "UNREPORTED")
        for key, codes in (("last_detail", RECEIPT_DIAGNOSTIC_DETAILS),
                           ("last_stage", {"NONE", "identity", "history", "final_identity", "UNREPORTED"})):
            if key in raw:
                value = raw[key]
                result[key] = value if type(value) is str and value in codes else "UNREPORTED"
        for key in ("last_waiting", "last_final_identity_inline"):
            if type(raw.get(key)) is bool:
                result[key] = raw[key]
        elapsed = raw.get("last_elapsed_ms")
        if type(elapsed) is int and 0 <= elapsed <= 600000:
            result["last_elapsed_ms"] = elapsed
        for key in ("timer_active", "disposed"):
            if type(raw.get(key)) is bool:
                result[key] = raw[key]
        count = raw.get("last_scan_batch_count")
        if type(count) is int and 0 <= count <= 100000000:
            result["last_scan_batch_count"] = count
        return result
    except Exception:
        return {"initialization": "STATUS_UNAVAILABLE"}


def _pilot_active_state(core, sid):
    """Report only an explicit boolean; no inference about reception health."""
    try:
        probe = getattr(core, "pilot_active", None)
        if not callable(probe):
            return None
        active = probe(sid)
        return active if type(active) is bool else None
    except Exception:
        return None


def _pilot_button_diagnostics(host, sid):
    """Read-only, non-identifying facts used by the selected pilot button."""
    controller = getattr(host, "auto_controller", None)
    core = getattr(controller, "core", None)
    record, record_error = None, None
    try:
        record = host.registry.get(sid)
    except Exception as exc:
        record_error = exc

    def get_record():
        if record_error is not None:
            raise record_error
        return record

    predicates = {
        "selected": lambda: bool(sid),
        "host_not_disposed": lambda: not host._disposed,
        "fleet_present": lambda: host.fleet is not None,
        "runtime_present": lambda: host.store_runtime is not None,
        "controller_present": lambda: controller is not None,
        "record_valid": lambda: type(get_record()) is dict,
        "record_matches": lambda: get_record().get("session_id") == sid,
        "douyin": lambda: get_record().get("platform") == "douyin",
        "saved_identity_verified": lambda: get_record().get("identity_verified") is True,
        "ai_enabled": lambda: get_record().get("ai_enabled") is True,
        "live_identity_verified": lambda: host.account_states.get(sid) == "verified",
        "page_ready": lambda: host.page_states.get(sid, (None,))[0] == "ready",
        "browser_present": lambda: host.browsers.get(sid) is not None,
        "chat_route": lambda: getattr(host.browsers.get(sid), "current_route_kind", None) == "chat_url",
        "not_deleting": lambda: sid not in host._deleting_sessions,
        "pilot_active_callable": lambda: callable(getattr(core, "pilot_active", None)),
        "pilot_enable_callable": lambda: callable(getattr(core, "enable_douyin_pilot", None)),
        "pilot_disable_callable": lambda: callable(getattr(core, "disable_douyin_pilot", None)),
        "authority_callable": lambda: callable(getattr(controller, "prepare_douyin_pilot_authority", None)),
        "guard_not_held": lambda: getattr(host, "_pilot_guard_token", None) is None,
        "button_enabled": lambda: host.pilot_button.isEnabled() is True,
    }
    result = {}
    errors = {}
    allowed_errors = {"AttributeError", "KeyError", "TypeError", "ValueError", "RuntimeError", "IndexError"}
    for name, predicate in predicates.items():
        try:
            result[name] = predicate() is True
        except Exception as exc:
            result[name] = False
            kind = type(exc).__name__
            errors[name] = kind if kind in allowed_errors else "other"
    if errors:
        result["errors"] = errors
    return result


_RECEPTION_STATES = frozenset({"INITIALIZING", "AWAITING_LOGIN", "LISTENING", "RECONNECTING", "FAILED",
                               "PAUSED", "OFF", "BLOCKED", "UNAVAILABLE"})


def _reception_state(fleet, source=None):
    """归一化单一离散接待状态（对齐 OneDesk MonitoringRestoreState）。

    使用同一 fleet 快照中的接待与恢复状态。启动超时后，接待阶段可以回到
    OFF，但恢复阻断仍属于本次启动，诊断界面应继续提示需要核对的店铺。
    """
    if not isinstance(fleet, dict):
        return "UNAVAILABLE"
    phase, reason = fleet.get("phase"), fleet.get("reason")
    if reason == "LOGIN_REQUIRED":
        return "AWAITING_LOGIN"
    if reason in {"PAGE_LOAD_FAILED", "RECEIVE_RESULT_UNVERIFIED"}:
        return "FAILED"
    if (phase in {"PREPARING", "STARTING", "RUNNING"} and isinstance(source, dict)
            and source.get("phase") == "BLOCKED" and source.get("reason") == "RECEIVE_RESULT_UNVERIFIED"):
        return "FAILED"
    if phase == "RUNNING":
        return "LISTENING"
    if phase in ("OFF", "PAUSED", "BLOCKED") and fleet.get("recovery_phase") == "BLOCKED":
        return "BLOCKED"
    if phase == "RECONNECTING":
        return "RECONNECTING"
    if reason == "INITIALIZING" or phase in {"PREPARING", "STARTING"}:
        return "INITIALIZING"
    if reason == "EXPLICIT_PAUSE" or phase == "PAUSED":
        return "PAUSED"
    if phase == "OFF":
        return "OFF"
    if phase == "BLOCKED":
        return "BLOCKED"
    return "UNAVAILABLE"


def _workspace_presentation(host):
    """Report the selected stack page and last rendered heading without UI text."""
    valid_routes = {"chat_url", "login", "merchant", "other"}
    try:
        sid = host.current_session_id
        page = host.pages.currentWidget()
        route = getattr(page, "current_route_kind", None)
        heading = getattr(host, "_workspace_heading_state", None)
        heading_state, heading_route = "unobserved", None
        if (type(heading) is tuple and len(heading) == 4
                and heading[:2] == (sid, host._embedded_page_epoch)):
            _, _, state, last_route = heading
            if type(state) is str and state in {"empty", "settings", "verified", "unverified"}:
                heading_state = state
                if type(last_route) is str and last_route in valid_routes:
                    heading_route = last_route
        return {
            "widget_visible": host.isVisible() is True,
            "shows_selected_browser": page is not None and page is host.browsers.get(sid),
            "page_route": route if type(route) is str and route in valid_routes else None,
            "heading_state": heading_state,
            "heading_route": heading_route,
        }
    except (AttributeError, RuntimeError):
        return None


def _sidebar_presentation(host):
    """Read the existing badge and accessibility counts without rebuilding rows."""
    try:
        tabs = host.session_filter
        rendered = {}
        for index in range(tabs.count()):
            key = tabs.tabData(index)
            if key not in ("duty", "verified", "pending"):
                continue
            painted = tabs._counts.get(index)
            accessible = tabs.accessibleTabName(index).rsplit(" ", 1)[-1]
            rendered[key] = {
                "badge": painted if type(painted) is int and painted >= 0 else None,
                "accessible": int(accessible) if accessible.isascii() and accessible.isdecimal()
                and len(accessible) <= 10 else None,
            }
        return rendered or None
    except (AttributeError, RuntimeError):
        return None


def _reply_pacing_navigation(host):
    """Report whether the active Reply Pacing entry is selected and in view."""
    try:
        window = host.window()
        page = window.reception_pacing_view
        if page is None:
            return {"mode": "unavailable"}
        if window.isMinimized():
            return {"mode": "minimized",
                    "page_active": window.stackedWidget.currentWidget() is page,
                    "entry_visible": False}
        if window.stackedWidget.currentWidget() is not page:
            return {"mode": "inactive"}
        route = window._ai_workspace_routes[page]
        selector = window._compact_ai_selector
        if selector.isVisible():
            bounds = selector.rect()
            visible = selector.visibleRegion().intersected(bounds)
            in_view = not bounds.isEmpty() and visible.rectCount() == 1 and visible.boundingRect() == bounds
            return {"mode": "compact", "selected": selector.currentData() == route,
                    "entry_visible": in_view}
        navigation = window.navigationInterface
        item = navigation.widget(route)
        viewport = navigation.panel.scrollArea.viewport()
        bounds = item.rect().translated(item.mapTo(viewport, item.rect().topLeft()))
        return {"mode": "rail", "selected": item.isSelected is True,
                "entry_visible": (item.isVisible()
                                  and viewport.rect().contains(bounds))}
    except (AttributeError, KeyError, RuntimeError):
        return {"mode": "unavailable"}


def _sidebar_avatar_counts(host, sessions):
    """Summarize avatar states for the shop rows in the current sidebar filter."""
    platforms = {row["session_id"]: row["platform"] for row in sessions
                 if row.get("platform") in ("douyin", "pinduoduo")}
    counts = {}
    try:
        shop_list = host.shop_list
        for index in range(shop_list.count()):
            item = shop_list.item(index)
            sid = item.data(Qt.ItemDataRole.UserRole)
            platform = platforms.get(sid) if isinstance(sid, str) else None
            if platform is None:
                continue
            label = item.data(Qt.ItemDataRole.AccessibleTextRole)
            suffix = label.rsplit(" · ", 1)[-1] if isinstance(label, str) else ""
            state = {"头像图片已载入": "loaded", "头像占位": "placeholder"}.get(suffix, "unknown")
            bucket = counts.setdefault(platform, {"loaded": 0, "placeholder": 0, "unknown": 0})
            bucket[state] += 1
        return counts or None
    except (AttributeError, RuntimeError):
        return None


def reception_health_snapshot(host, *, host_state="running"):
    """Only read existing state. Never probe pages, prepare or enable a sender."""
    from core.reception_reply_obligation import (SUPPORTED_PLATFORMS, obligation_store_key,
                                                shared_obligation_ledger)
    sessions = sorted(host.registry.list_sessions(), key=lambda row: (row["created_at"], row["session_id"]))
    store_keys = {session["session_id"]: obligation_store_key(session["platform"], session["shop_id"])
                  for session in sessions if session.get("platform") in SUPPORTED_PLATFORMS
                  and session.get("identity_verified") is True
                  and type(session.get("shop_id")) is str and session["shop_id"]}
    obligations, totals = {}, None
    try:
        ledger = shared_obligation_ledger()
        obligations = ledger.backlog_counts(store_keys.values())
        totals = ledger.counts()
    except Exception:
        pass
    rows, selected = [], ""
    for index, session in enumerate(sessions, start=1):
        sid = session["session_id"]
        alias = f"shop-{index}"
        if sid == host.current_session_id:
            selected = alias
        browser = host.browsers.get(sid)
        page_state = host.page_states.get(sid, ("not_opened",))[0]
        route = getattr(browser, "current_route_kind", "not_opened")
        account = host.account_states.get(sid, "unverified")
        platform = session["platform"] if session["platform"] in SUPPORTED_PLATFORMS else "other"
        row = {"alias": alias, "platform": platform, "page_open": browser is not None,
            "renderer_suspended": getattr(browser, "_suspended", False) is True,
            "official_pending_support": {"douyin": "LOADED_CACHE", "pinduoduo": "PARTIAL_SAMPLE"}.get(platform, "UNSUPPORTED"),
            "obligations": obligations.get(store_keys.get(sid)),
            "page_state": page_state if page_state in {"ready", "loading", "error", "not_opened"} else "unknown",
            "route": route if route in {"chat_url", "login", "merchant", "other", "not_opened"} else "other",
            "saved_identity_verified": session.get("identity_verified") is True,
            "live_browser_identity": account if account in {"verified", "unverified", "mismatch"} else "unverified",
            "auto_preference": session.get("auto_reply_enabled") is True,
            "ai_preference": session.get("ai_enabled") is True,
            "deleting": sid in getattr(host, "_deleting_sessions", ())}
        if host.fleet is not None:
            row["fleet"] = _read(host.fleet, "store_metadata", sid)
            if session["platform"] == "pinduoduo":
                row["backend"] = _read(host.fleet.pdd, "metadata", sid)
        # The owned-store runtime/source/focus blocks serve both embedded
        # platforms; pinduoduo additionally keeps the legacy backend block
        # above, which honestly shows the Titan backend not started.
        # 2026-11-21 小红书/快语/微信小店：托管与内嵌页平台共用同一套
        # store_runtime/source/focus 状态块；此前只对 douyin/pinduoduo 暴露，
        # 新平台的 enable 失败在现场完全不可见（只能靠日志猜）。
        if session["platform"] in {"douyin", "pinduoduo", "kuaishou", "weixin_store",
                                   "xiaohongshu"}:
            if host.store_runtime is not None:
                row["runtime"] = _read(host.store_runtime, "metadata", sid)
            if host.store_source is not None:
                row["source"] = _read(host.store_source, "metadata", sid)
            if getattr(host, "store_focus", None) is not None:
                row["focus"] = _read(host.store_focus, "metadata", sid)
        # 单一真相源：fleet/runtime/source 三套并列之外，归一化出一个离散接待状态。
        row["reception_state"] = _reception_state(row.get("fleet"), row.get("source"))
        outcomes = getattr(host, "auto_outcomes", {}).get(sid)
        if type(outcomes) is tuple and len(outcomes) == 2:
            kind = outcomes[0]
            row["last_outcome"] = kind if type(kind) is str and kind in _OUTCOMES else "UNREPORTED"
        controller_core = getattr(getattr(host, "auto_controller", None), "core", None)
        pilot_active = _pilot_active_state(controller_core, sid)
        if pilot_active is not None:
            # This is the process-local selection, not proof that the source is
            # listening or that an actual message has been sent. The separate
            # runtime/pending status above remains the observed state.
            row["douyin_realtime_pilot"] = pilot_active
        if sid == getattr(host, "current_session_id", None):
            row["pilot_button_readiness"] = _pilot_button_diagnostics(host, sid)
        core_outcomes = getattr(controller_core, "last_outcomes", None)
        cached_candidates = getattr(host, "auto_candidates", None)
        candidate = cached_candidates.get(sid) if type(cached_candidates) is dict else None
        decision = project_reply_decision(core_outcomes.get(sid) if type(core_outcomes) is dict else None,
            candidate[2] if type(candidate) is tuple and len(candidate) == 3 else None)
        if decision is not None:
            row["decision"] = decision
        rows.append(row)
    result = {"schema_version": 1, "host_state": host_state if host_state in
        {"running", "closing", "stopped"} else "unknown", "pid": os.getpid(),
        "shop_count": len(rows), "open_pages": len(host.browsers), "selected_shop": selected,
        "read_only_reporter": True, "stores": rows}
    workspace = _workspace_presentation(host)
    if workspace is not None:
        result["workspace"] = workspace
    result["reply_pacing_navigation"] = _reply_pacing_navigation(host)
    sidebar = _sidebar_presentation(host)
    if sidebar is not None:
        result["sidebar"] = sidebar
    avatar_counts = _sidebar_avatar_counts(host, sessions)
    if avatar_counts is not None:
        result["sidebar_avatars"] = avatar_counts
        try:
            tabs = host.session_filter
            selected_filter = tabs.tabData(tabs.currentIndex())
            if selected_filter in ("all", "duty", "verified", "pending"):
                result["sidebar_selected_filter"] = selected_filter
        except (AttributeError, RuntimeError):
            pass
    result["pdd_receipt_recovery"] = _receipt_recovery_state(getattr(host, "auto_controller", None))
    try:
        recovery = getattr(getattr(host, "auto_controller", None), "_douyin_recovery", None)
        deferred = recovery.deferred_history_count() if recovery is not None else None
        if type(deferred) is int and 0 <= deferred <= 4096:
            result["douyin_receipt_recovery"] = {"cached_source_absent_deferred": deferred}
            missing = recovery.deferred_history_count(conversation_missing=True)
            if type(missing) is int and 0 <= missing <= 4096:
                result["douyin_receipt_recovery"]["cached_conversation_absent_deferred"] = missing
            refreshes = recovery.requested_history_count()
            if type(refreshes) is int and 0 <= refreshes <= 4096:
                result["douyin_receipt_recovery"]["history_refresh_requested"] = refreshes
    except Exception:
        pass
    result["reply_obligations"] = totals
    # The bootstrap restriction is captured by the core at construction. It
    # describes the process mode only, not a live listener or delivered reply.
    try:
        core = getattr(getattr(host, "auto_controller", None), "core", None)
        pilot_only = getattr(core, "_douyin_pilot_only", None)
        if type(pilot_only) is bool:
            result["douyin_pilot_only"] = pilot_only
    except Exception:
        pass
    # Only a fixed, non-identifying one-shot state is reported.  In
    # particular REQUESTED does not prove that the platform is receiving.
    try:
        once = getattr(host, "_pilot_once", None)
        if once is not None:
            state = getattr(once, "state", None)
            allowed = {"NEW", "WAIT_READY", "CANCELLED", "TIMEOUT", "MODE_OR_HOST_INVALID",
                "BINDING_INVALID", "FLEET_UNVERIFIED", "SELECTION_FAILED", "SELECTION_CHANGED",
                "NAVIGATION_CHANGED", "NAVIGATION_UNVERIFIED", "UI_NOT_READY", "BINDING_CHANGED",
                "NOT_STARTED", "REQUESTED", "ERROR"}
            result["pilot_once_state"] = state if type(state) is str and state in allowed else "UNREPORTED"
    except Exception:
        result["pilot_once_state"] = "UNREPORTED"
    if host.fleet is not None:
        result["fleet"] = _read(host.fleet, "metadata", aggregate=True)
    config = getattr(host.store_source, "config", None)
    port = getattr(config, "port", None)
    if type(port) is int and 1 <= port <= 65534:
        result["owned_debugging_port"] = port
    return result


class ReceptionStatusReporter:
    def __init__(self, host, path=DEFAULT_STATUS_PATH, *, interval_ms=2000, clock=time.monotonic):
        self.host, self.path, self.clock = host, Path(path), clock
        self._last, self._written_at = None, 0.0
        self.timer = QTimer(host)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self.poll()

    def poll(self, host_state=None):
        state = host_state or ("closing" if self.host._disposed else "running")
        temporary = None
        try:
            snapshot = reception_health_snapshot(self.host, host_state=state)
            now = self.clock()
            if snapshot == self._last and now - self._written_at < 5.0:
                return True
            snapshot["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + "." + uuid.uuid4().hex + ".tmp")
            temporary.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", "utf-8")
            os.replace(temporary, self.path)
            snapshot.pop("updated_at_utc")
            self._last, self._written_at = snapshot, now
            return True
        except Exception:
            return False  # Never log a raw page/account object or break reception.
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def stop(self):
        self.timer.stop()
        return self.poll("stopped")
