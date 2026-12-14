"""Bounded, default-off store routing before the existing reply controller.

This module has no database, Qt, generator or sender. It does not derive new
messages from cache first-seen, local arrival time or a completed cache sweep.
All proof fields below are assertions of an independently verified adapter;
current cache/CDP observations cannot manufacture the required facts.

An explicit arm needs either a complete store cohort or an independently
verified nonreplaying subscription registration cut before qualified realtime
buyer events can queue. A registration cut never claims historical completeness.
V3 separately admits SDK MessageReceive deliveries after that registration.
They can include offline/reconnect deliveries: callback-after-registration is
not creation-after-enable. Excluding merchant echoes/system protocol messages
does not certify that a buyer is human or is not using automation. V3 never
fills the older realtime/history/nonbot proof fields with invented booleans.
V4 independently admits owned-page CDP text frames after their registration
cut and exact current-model association. It is not an SDK callback contract:
loaded IDs are excluded, while other history and automation remain unknown.
V5 separately admits CDP binary frames with independently proven official
current-model association. It is binary-only, never a V4 text/SDK fallback.
V6 separately admits text or binary deliveries from one owned stream/cut. Each
event retains its exact format proof; both formats share official-ID dedupe.
Explicit official pending snapshots have a separate admission method/contract;
their read time is never relabelled as a wire receipt or creation timestamp.
They share these same queues/focus leases and the durable production ledger.
A focus lease authorizes only a fresh target recheck. Its
ticket is handed to an adapter of ProductionNativeAutoReplyController, which
continues to own target baselines, generation/JEV, durable dedupe and delivery.
The adapter must never call a separate sender. An accepted handoff is not a
send receipt. Ambiguous handoffs are retained and never automatically retried.

All calls belong to the construction thread (normally the UI thread). Async
focus/controller callbacks must return to that thread. IDs remain only in
private in-memory objects; repr/metadata contain fixed codes and counts.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
import hashlib
import inspect
import math
import os
import sqlite3
import threading
import time
import uuid

from core.reception_ingress import OwnedIngressScope, _identifier, _scope_reason
from core.reception_reply_obligation import (
    OfficialPendingSignal, PDD_CONSULTATION_REVIEW_REASON, PDD_ORDER_CONFIRMATION_REVIEW_REASON,
    PDD_SILENT_RECOMMENDATION_REVIEW_REASON,
    PDD_SOURCE_CARD_RECOVERY_PENDING,
    PDD_IMAGE_TAIL_RECOVERY_PENDING, PDD_VIDEO_TAIL_RECOVERY_PENDING,
    json_canonical, obligation_store_key)


def dispatch_event_age_seconds(default=300.0):
    """How long one queued store event stays admissible.

    A page reload wave (or a paused store) can push a conversation's event
    behind several others; the old 120s ceiling then expired the whole queue
    with CANCELLED and the buyer was never answered even though the message
    was still the latest unreplied one. Widening this only bounds queue
    lifetime: every send still needs the fresh identity, at-latest and
    unreplied proofs plus the durable ledger. Env override for field tuning.
    """
    try:
        value = float(os.environ.get("VUTIDE_DISPATCH_EVENT_AGE_SECONDS", str(default)))
    except ValueError:
        return default
    return value if math.isfinite(value) and value > 0 else default


_PAUSE_REASONS = frozenset({"EXPLICIT_PAUSE", "MANUAL_INTERVENTION", "ACCOUNT_UNVERIFIED",
    "POLICY_DISABLED", "SCOPE_CHANGED", "GENERATION_CHANGED", "EXPIRED", "QUEUE_OVERFLOW",
    "RECORD_LIMIT", "MESSAGE_ID_CONFLICT", "FOCUS_UNVERIFIED", "FOCUS_CHANGED", "ADAPTER_FAILED",
    "DELIVERY_UNVERIFIED"})
WAITING_BUYER_RECEIPT = "WAITING_BUYER_RECEIPT"
SKIPPED_DUPLICATE = "SKIPPED_DUPLICATE"
_COMPLETIONS = frozenset({"COMPLETED", "ANSWER_PRESENT", "NEEDS_HUMAN", "SKIPPED", "CANCELLED",
                          "NOT_SENT", "UNVERIFIED", WAITING_BUYER_RECEIPT, SKIPPED_DUPLICATE})
SDK_DELIVERY_CONTRACT = "owned_store_sdk_delivery_v3"
CDP_DELIVERY_CONTRACT = "owned_store_cdp_text_delivery_v4"
CDP_BINARY_DELIVERY_CONTRACT = "owned_store_cdp_binary_delivery_v5"
CDP_DUAL_DELIVERY_CONTRACT = "owned_store_cdp_dual_delivery_v6"
PENDING_REPLY_CONTRACT = "official_pending_reply_v1"
PENDING_REPLY_BASELINE_KIND = "verified_pending_reply_snapshot"
# Embedded-page Pinduoduo reader delivery: same nonreplaying registration-cut
# semantics as the SDK contract, but the proof is the owned merchant page's
# DOM stream, not an SDK callback. source is "verified_pdd_native_delivery".
PDD_NATIVE_DELIVERY_CONTRACT = "owned_store_pdd_native_delivery_v1"
PDD_NATIVE_EVENT_SOURCE = "verified_pdd_native_delivery"
PDD_CONSULTATION_REVIEW_KIND = "official_unreply_panel_consultation_review"
PDD_ORDER_CONFIRMATION_REVIEW_KIND = "official_unreply_panel_order_confirmation_review"
PDD_SILENT_RECOMMENDATION_REVIEW_KIND = "official_page_silent_recommendation_review"
PDD_PANEL_REVIEW_REASONS = {
    PDD_CONSULTATION_REVIEW_KIND: PDD_CONSULTATION_REVIEW_REASON,
    PDD_ORDER_CONFIRMATION_REVIEW_KIND: PDD_ORDER_CONFIRMATION_REVIEW_REASON,
    PDD_SILENT_RECOMMENDATION_REVIEW_KIND: PDD_SILENT_RECOMMENDATION_REVIEW_REASON,
}
_PDD_PANEL_KINDS = {"official_unreply_panel", *PDD_PANEL_REVIEW_REASONS}


class _Private:
    def __repr__(self):
        return type(self).__name__ + "(private=True, can_send=False)"


@dataclass(frozen=True, repr=False)
class StoreMessageRef(_Private):
    buyer_id: str = ""
    conversation_id: str = ""
    message_id: str = ""


def _pdd_official_panel(event):
    return (type(event) is StoreInboundEvent and type(event.scope) is OwnedIngressScope
            and event.scope.platform == "pinduoduo" and type(event.kind) is str and event.kind in _PDD_PANEL_KINDS
            and event_delivery_contract(event) == PDD_NATIVE_DELIVERY_CONTRACT)


def _official_pending_event(event):
    return (type(event) is StoreInboundEvent and (event.pending_reply_verified is True
            or _pdd_official_panel(event)
            or event.kind == "official_unreply_panel" and event.delivery_contract == ""))


def _can_wait_for_buyer_receipt(event):
    """An ordinary text reply may wait on a different send for this buyer."""
    if event.kind in ("", "reply"):
        return event.scope.platform in {"douyin", "pinduoduo"}
    return event.kind == "official_unreply_panel" and _pdd_official_panel(event)


@dataclass(frozen=True, repr=False)
class StoreInboundEvent(_Private):
    scope: OwnedIngressScope
    generation: int
    message: StoreMessageRef
    observed_at: float
    source: str = "unknown"
    realtime_verified: bool = False
    message_identity_verified: bool = False
    association_verified: bool = False
    direction_verified: bool = False
    generation_verified: bool = False
    direction: str = "unknown"
    history: bool | None = None
    automated_source: bool | None = None
    suppressed: bool | None = None
    registration_sequence: int | None = None
    delivery_contract: str = ""
    sdk_delivery_verified: bool = False
    protocol_buyer_verified: bool = False
    loaded_id_exclusion_verified: bool = False
    cdp_delivery_verified: bool = False
    cdp_binary_delivery_verified: bool = False
    pending_reply_verified: bool = False
    kind: str = ""
    verified_source_card_history: bool = False
    verified_buyer_image_tail: bool = False
    verified_buyer_video_tail: bool = False
    can_send: bool = field(default=False, init=False)

    @property
    def verified_media_kind(self):
        if self.verified_buyer_video_tail:
            return "video"
        return "image" if self.verified_buyer_image_tail else ""


@dataclass(frozen=True, repr=False)
class StorePendingCandidate(_Private):
    """Current official pending state, never a wire/new-message assertion.

    observed_at is a conservative lower bound on when the pending proof was
    read, normally the read request's start. It says nothing about when the
    buyer message was created or delivered.
    """
    scope: OwnedIngressScope
    generation: int
    message: StoreMessageRef
    observed_at: float
    source: str = "verified_official_pending_snapshot"
    account_verified: bool = False
    message_identity_verified: bool = False
    association_verified: bool = False
    direction_verified: bool = False
    generation_verified: bool = False
    latest_incoming_verified: bool = False
    pending_reply_verified: bool = False
    observation_complete: bool = False
    kind: str = ""
    verified_sender_history: bool = False
    can_send: bool = field(default=False, init=False)


@dataclass(frozen=True, repr=False)
class StoreCohort(_Private):
    """Complete historical cohort OR an explicitly nonhistorical stream cut.

    A registration cut has no message/association cohort and cannot claim
    complete=True. Its sequence is local to the held subscription generation,
    not a server timestamp, cache watermark or business-history boundary.
    """
    scope: OwnedIngressScope
    generation: int
    observed_at: float
    messages: tuple[StoreMessageRef, ...] = ()
    source: str = "unknown"
    complete: bool = False
    message_identity_verified: bool = False
    association_verified: bool = False
    generation_verified: bool = False
    baseline_kind: str = "complete_store_cohort"
    registration_sequence: int | None = None
    delivery_contract: str = ""


@dataclass(frozen=True, repr=False)
class StoreFocusProof(_Private):
    scope: OwnedIngressScope
    generation: int
    message: StoreMessageRef
    observed_at: float
    account_verified: bool = False
    association_verified: bool = False
    page_ready: bool = False
    observation_complete: bool = False
    composer_empty: bool | None = None
    attachments_present: bool | None = None
    at_latest: bool | None = None
    is_unreplied: bool | None = None
    manual: bool | None = None


@dataclass(frozen=True, repr=False)
class StoreFocusRequest(_Private):
    event: StoreInboundEvent
    token: str
    scheduler_epoch: int
    expires_at: float


@dataclass(frozen=True, repr=False)
class StoreFocusFailure(_Private):
    """A retired selection lease, never an account proof or send ticket."""
    request: StoreFocusRequest
    reason: str
    can_send: bool = field(default=False, init=False)


@dataclass(frozen=True, repr=False)
class StoreFocusAnswer(_Private):
    """An already answered panel source, never a send ticket."""
    request: StoreFocusRequest
    outgoing_message_id: str
    observed_at: float


@dataclass(frozen=True, repr=False)
class StoreDispatchTicket(_Private):
    request: StoreFocusRequest
    proof: StoreFocusProof
    baseline_message_ids: tuple[str, ...]
    baseline_kind: str = "complete_store_cohort"
    # 2026-11-25 积压回补授权语义：聚焦校验放行锚点漂移后，发送/生成层
    # 以「点开会话后拉到的实时快照消息」为准（不再用扫描候选的旧锚点）。
    # 默认等于 request.event.message（无漂移时不变）。
    anchor_message: object = None
    can_send: bool = field(default=False, init=False)


@dataclass(frozen=True)
class StoreDispatchOutcome:
    status: str
    reason: str
    queued: int = 0
    in_flight: bool = False
    can_send: bool = field(default=False, init=False)

    def metadata(self):
        return {"status": self.status, "reason": self.reason, "queued": self.queued,
                "in_flight": self.in_flight, "can_send": False}


@dataclass
class _Shop:
    scope: OwnedIngressScope
    generation: int
    epoch: int
    armed_at: float
    status: str = "BASELINE_PENDING"
    reason: str = "COMPLETE_COHORT_REQUIRED"
    queues: dict = field(default_factory=dict)
    turns: deque = field(default_factory=deque)
    baseline: dict = field(default_factory=dict)
    active: StoreFocusRequest | StoreDispatchTicket | None = None
    phase: str = ""
    adapter: object = None
    baseline_kind: str = "complete_store_cohort"
    registration_sequence: int | None = None
    target_sequences: dict = field(default_factory=dict)
    delivery_contract: str = ""


def _generation(value):
    return type(value) is int and 1 <= value <= 2147483647


def _ref(value):
    if type(value) is not StoreMessageRef:
        return False
    for item in (value.buyer_id, value.conversation_id, value.message_id):
        if not _identifier(item):
            return False
        try:
            item.encode("utf-8", errors="strict")
        except UnicodeError:
            return False
    return True


def event_delivery_contract(event):
    """Classify exact, independently asserted proofs; never create proof.

    Empty string is the unchanged v1/v2 realtime contract. V3 is an SDK
    delivery, V4 an owned CDP text frame and V5 an owned CDP binary frame. V6
    retains mutually exclusive text/binary proofs under one stream contract.
    None is a human-buyer, message-age or business-history claim. Their proofs
    cannot be mixed, and a client ID never becomes an official message ID here.
    None rejects unknown, mixed or truthy-only proof shapes. Scope/freshness
    and the owning shop's installed contract are checked by their caller.
    """
    if (type(event) is not StoreInboundEvent or not _ref(event.message)
            or any(getattr(event, key) is not True for key in
                ("message_identity_verified", "association_verified", "direction_verified", "generation_verified"))
            or type(event.direction) is not str or event.direction != "buyer"
            or type(event.source) is not str or type(event.delivery_contract) is not str
            or type(event.kind) is not str):
        return None
    if event.kind in PDD_PANEL_REVIEW_REASONS and (
            type(event.scope) is not OwnedIngressScope or event.scope.platform != "pinduoduo"
            or event.delivery_contract != PDD_NATIVE_DELIVERY_CONTRACT):
        return None
    if (event.kind in (PDD_ORDER_CONFIRMATION_REVIEW_KIND, PDD_SILENT_RECOMMENDATION_REVIEW_KIND)
            and event.message.buyer_id != event.message.conversation_id):
        return None
    proofs = (event.verified_source_card_history, event.verified_buyer_image_tail, event.verified_buyer_video_tail)
    if (any(type(flag) is not bool for flag in proofs) or sum(proofs) > 1
            or any(proofs) and (
                type(event.scope) is not OwnedIngressScope or event.scope.platform != "pinduoduo"
                or event.delivery_contract != PDD_NATIVE_DELIVERY_CONTRACT
                or event.kind != "official_unreply_panel"
                or event.message.buyer_id != event.message.conversation_id)):
        return None
    if event.delivery_contract == PENDING_REPLY_CONTRACT:
        if (event.source == "verified_official_pending_reply" and event.pending_reply_verified is True
                and event.realtime_verified is False and event.history is None
                and event.automated_source is None and event.suppressed is None
                and event.registration_sequence is None and event.sdk_delivery_verified is False
                and event.protocol_buyer_verified is False and event.loaded_id_exclusion_verified is False
                and event.cdp_delivery_verified is False and event.cdp_binary_delivery_verified is False):
            return PENDING_REPLY_CONTRACT
        return None
    if event.pending_reply_verified is not False:
        return None
    if event.delivery_contract == SDK_DELIVERY_CONTRACT:
        if (event.source == "verified_sdk_new_delivery" and event.realtime_verified is False
                and event.history is None and event.automated_source is None and event.suppressed is None
                and event.sdk_delivery_verified is True and event.protocol_buyer_verified is True
                and event.loaded_id_exclusion_verified is True and event.cdp_delivery_verified is False
                and event.cdp_binary_delivery_verified is False
                and type(event.registration_sequence) is int and 1 <= event.registration_sequence <= 2147483647):
            return SDK_DELIVERY_CONTRACT
        return None
    if event.delivery_contract == PDD_NATIVE_DELIVERY_CONTRACT:
        # Embedded-page Pinduoduo delivery mirrors the SDK admission: a
        # protocol buyer delivery after the registration cut with loaded IDs
        # excluded. It is neither an SDK callback nor a CDP frame, so the SDK
        # and CDP proof booleans must all be False.
        if (event.source == PDD_NATIVE_EVENT_SOURCE and event.realtime_verified is False
                and event.history is None and event.automated_source is None and event.suppressed is None
                and event.sdk_delivery_verified is False and event.protocol_buyer_verified is True
                and event.loaded_id_exclusion_verified is True and event.cdp_delivery_verified is False
                and event.cdp_binary_delivery_verified is False
                and type(event.registration_sequence) is int and 1 <= event.registration_sequence <= 2147483647):
            return PDD_NATIVE_DELIVERY_CONTRACT
        return None
    if event.delivery_contract == CDP_DELIVERY_CONTRACT:
        if (event.source == "verified_cdp_text_delivery" and event.realtime_verified is False
                and event.history is None and event.automated_source is None and event.suppressed is None
                and event.cdp_delivery_verified is True and event.sdk_delivery_verified is False
                and event.cdp_binary_delivery_verified is False
                and event.protocol_buyer_verified is True and event.loaded_id_exclusion_verified is True
                and type(event.registration_sequence) is int and 1 <= event.registration_sequence <= 2147483647):
            return CDP_DELIVERY_CONTRACT
        return None
    if event.delivery_contract == CDP_BINARY_DELIVERY_CONTRACT:
        if (event.source == "verified_cdp_binary_delivery" and event.realtime_verified is False
                and event.history is None and event.automated_source is None and event.suppressed is None
                and event.cdp_binary_delivery_verified is True and event.cdp_delivery_verified is False
                and event.sdk_delivery_verified is False and event.protocol_buyer_verified is True
                and event.loaded_id_exclusion_verified is True
                and type(event.registration_sequence) is int and 1 <= event.registration_sequence <= 2147483647):
            return CDP_BINARY_DELIVERY_CONTRACT
        return None
    if event.delivery_contract == CDP_DUAL_DELIVERY_CONTRACT:
        text = (event.source == "verified_cdp_dual_text_delivery"
                and event.cdp_delivery_verified is True and event.cdp_binary_delivery_verified is False)
        binary = (event.source == "verified_cdp_dual_binary_delivery"
                  and event.cdp_binary_delivery_verified is True and event.cdp_delivery_verified is False)
        if ((text or binary) and event.realtime_verified is False
                and event.history is None and event.automated_source is None and event.suppressed is None
                and event.sdk_delivery_verified is False and event.protocol_buyer_verified is True
                and event.loaded_id_exclusion_verified is True
                and type(event.registration_sequence) is int and 1 <= event.registration_sequence <= 2147483647):
            return CDP_DUAL_DELIVERY_CONTRACT
        return None
    if (event.delivery_contract == "" and event.source == "verified_realtime_event"
            and event.realtime_verified is True and event.history is False
            and event.automated_source is False and event.suppressed is False
            and event.sdk_delivery_verified is False and event.protocol_buyer_verified is False
            and event.loaded_id_exclusion_verified is False and event.cdp_delivery_verified is False
            and event.cdp_binary_delivery_verified is False):
        return ""
    return None


def _shop_key(scope):
    if (type(scope) is OwnedIngressScope and type(scope.platform) is str
            and _identifier(scope.shop_id)):
        return scope.platform, scope.shop_id
    return None


def _target(message):
    return message.buyer_id, message.conversation_id


def _dispatch_message_key(scope, message, kind):
    identity = (scope.platform, scope.shop_id, message.buyer_id, message.conversation_id,
                "__card_tail__" if kind == "card" else message.message_id)
    return hashlib.sha256(json_canonical(identity).encode("utf-8")).hexdigest()


class StoreDispatchScheduler:
    """RAM routing only; a caller must explicitly arm every store this run.

    ``adapter.submit_target(ticket) -> bool`` delegates to the existing
    ProductionNativeAutoReplyController/ReceptionAutoReply pipeline. True
    means accepted, never SENT. False must mean no work was started. Once any
    work starts, adapter cancellation must pause that existing controller via
    ``adapter.cancel_scope(scope)``; it cannot claim a queued send was recalled.
    Every accepted/ambiguous handoff requires ``complete(ticket, outcome)``.
    An unresolved handoff blocks re-arm of that shop, including after pause.
    Queue/event TTL defaults to a finite 15 seconds and is configurable (for
    example 120 seconds for model latency). This never lengthens the separate
    five-second focus-proof freshness check or existing final sender guards.
    """

    def __init__(self, *, clock=time.monotonic, max_queue=128, max_records=4096,
                 max_shops=16, max_event_age=15.0, focus_timeout=25.0, max_focus_age=5.0,
                 obligation_ledger=None):
        for value, upper in ((max_queue, 4096), (max_records, 65536), (max_shops, 256)):
            if type(value) is not int or not 1 <= value <= upper:
                raise ValueError("invalid_dispatch_limit")
        for value in (max_event_age, focus_timeout, max_focus_age):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("invalid_dispatch_expiry")
        self.clock, self.max_queue, self.max_records, self.max_shops = clock, max_queue, max_records, max_shops
        self.max_event_age, self.focus_timeout, self.max_focus_age = max_event_age, focus_timeout, max_focus_age
        self.douyin_pending_reader_enabled = None
        self._owner = threading.get_ident()
        self._shops, self._records = {}, {}
        self._transitions = deque(maxlen=64)
        self._pending_retry_after = {}
        self._pending_focus_failures = {}
        self._epoch = 0
        # 2026-11-26 强制回复闭环：持久回复义务账本（可选注入）。所有
        # official-pending 事件的未完成分支都落账留痕（重启不清零），
        # 平台确认/官方回执才算完成；None=不记账（既有测试零影响）。
        self._obligation_ledger = obligation_ledger
        self._dispatch_evidence_lookup = None
        self._buyer_delivery_hold_lookup = None
        self._later_source_lookup = None
        self._buyer_hold_accepts_source = False
        self._dispatch_status_lookup = None
        self._verified_unsent_source_lookup = None
        self._confirmation_cursor = {}
        # needs_human 自动恢复冷却期（秒）：连续失败(failed)到点后重开，避免永久积压。
        # 只作用于无在途发送(dispatch_key='')的 failed 记录；带 dispatch_key 的
        # 发送确认与人工/面板复核不在此列。
        self.needs_human_reopen_cooldown = 1800.0
        # Retain the age threshold for diagnostic compatibility only. A quiet
        # source is not evidence of a platform reply or conversation closure.
        self.session_unread_retire_ttl = 86400.0

    def _assert_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("store_dispatch_owner_thread_required")

    @property
    def pending_queue_limit(self):
        # One pending scan can discover up to 32 conversations and 16 tail
        # candidates. Keep that batch bound and reserve a live slot when
        # the configured queue has room for both kinds of work.
        return min(48, max(1, self.max_queue - 1))

    def _fresh(self, observed_at, limit):
        now = self.clock()
        return (type(observed_at) in (int, float) and math.isfinite(observed_at)
                and 0 <= now - observed_at <= limit)

    @staticmethod
    def _count(state):
        return sum(len(values) for values in state.queues.values())

    def _out(self, state, status=None, reason=None):
        return StoreDispatchOutcome(status or state.status, reason or state.reason,
                                    self._count(state), state.active is not None)

    @staticmethod
    def _key(scope, message, kind=""):
        # 系统卡收尾候选（kind='card'）与普通回复共享「最后买家消息」作聚焦锚点，
        # 但去重键必须独立：买家消息一旦被普通回复处理（SENT/COMPLETED），复用
        # message_id 会被 MESSAGE_ALREADY_OBSERVED 永久拦截。会话级 key 以
        # conversation_id 区分，不复用 message_id；同会话自然只收尾一次。
        if kind == "card":
            return scope.platform, scope.shop_id, "__card_tail__", message.conversation_id
        return scope.platform, scope.shop_id, message.message_id

    def _record(self, event_or_scope, message=None, status="QUEUED"):
        if message is None:
            scope = event_or_scope.scope
            message = event_or_scope.message
            kind = getattr(event_or_scope, "kind", "")
        else:
            scope = event_or_scope
            kind = ""
        key = self._key(scope, message, kind)
        previous = self._records.get(key)
        self._transitions.append((_shop_key(scope), {"status": status,
            "previous": previous[1] if previous else None,
            "observed_at": self.clock()}))
        self._records[key] = (_target(message), status, scope)
        if status != "PENDING_PROOF_EXPIRED":
            self._pending_retry_after.pop(key, None)

    def _record_unhanded_expiry(self, event, now):
        """Require a new read after expiry, without changing PDD replay."""
        self._record(event, status="PENDING_PROOF_EXPIRED" if event.pending_reply_verified is True else "CANCELLED")
        if event.scope.platform == "douyin":
            self._pending_retry_after[self._key(event.scope, event.message, event.kind)] = now

    def _obligation_signal(self, event, reason):
        message = event.message
        signal_type = ("official_unreply_panel" if type(event.kind) is str and event.kind in _PDD_PANEL_KINDS
                       else "session_unread" if event.scope.platform == "douyin"
                       else "official_page_pending")
        return OfficialPendingSignal(event.scope.platform, event.scope.shop_id,
            message.conversation_id, signal_type,
            time.time() - max(0.0, self.clock() - event.observed_at),
            message.message_id, reason)

    def _obligation_target(self, event):
        ledger = self._obligation_ledger
        if ledger is None or not _official_pending_event(event):
            return None, None
        try:
            key = ledger.tracking_key(self._obligation_signal(event, ""))
        except (ValueError, RuntimeError, sqlite3.Error, OSError):
            key = None
        return ledger, key

    def pending_review_counts(self, store_keys):
        """Read persisted review counts from this runtime's existing ledger."""
        self._assert_owner()
        if self._obligation_ledger is None:
            return {}
        return {key: counts["needs_human"]
                for key, counts in self._obligation_ledger.backlog_counts(store_keys).items()}

    def pending_review_reasons(self, store_keys):
        """Read reason counts from this runtime's existing ledger."""
        self._assert_owner()
        return self._obligation_ledger.review_reason_counts(store_keys) if self._obligation_ledger is not None else {}

    def bind_dispatch_evidence_lookup(self, lookup):
        """Read durable settlement from the existing reply controller's ledger."""
        self._assert_owner()
        if not callable(lookup):
            raise ValueError("dispatch_evidence_lookup_required")
        self._dispatch_evidence_lookup = lookup

    def bind_later_source_lookup(self, lookup):
        self._assert_owner()
        if not callable(lookup):
            raise ValueError("later_source_lookup_required")
        self._later_source_lookup = lookup

    def bind_buyer_delivery_hold_lookup(self, lookup):
        """Reuse the sender's durable buyer guard before selecting a target."""
        self._assert_owner()
        if not callable(lookup):
            raise ValueError("buyer_delivery_hold_lookup_required")
        self._buyer_delivery_hold_lookup = lookup
        try:
            self._buyer_hold_accepts_source = "source_message_id" in inspect.signature(lookup).parameters
        except (TypeError, ValueError):
            self._buyer_hold_accepts_source = False

    def bind_verified_unsent_source_lookup(self, lookup):
        """Bind a read-only native proof for a closed conversation's exact source."""
        self._assert_owner()
        if not callable(lookup):
            raise ValueError("verified_unsent_source_lookup_required")
        self._verified_unsent_source_lookup = lookup

    def bind_dispatch_status_lookup(self, lookup):
        """Check whether the existing durable sender has ever claimed the source."""
        self._assert_owner()
        if not callable(lookup):
            raise ValueError("dispatch_status_lookup_required")
        self._dispatch_status_lookup = lookup

    def sender_history_review_anchors(self, scope, generation):
        self._assert_owner()
        if self._obligation_ledger is None or _scope_reason(scope) or scope.platform != "douyin":
            return ()
        state = self._shops.get(_shop_key(scope))
        if state is None or state.scope != scope or state.generation != generation or state.status != "READY":
            return ()
        return self._obligation_ledger.sender_history_review_anchors(
            obligation_store_key(scope.platform, scope.shop_id), now=time.time())

    def _unclaimed_source_for_recovery(self, event):
        if self._dispatch_status_lookup is None:
            return False
        scope, message = event.scope, event.message
        dispatch_key = _dispatch_message_key(scope, message, event.kind)
        try:
            return self._dispatch_status_lookup(dispatch_key) is None and self._buyer_hold_state(event) is False
        except (ValueError, TypeError, RuntimeError, sqlite3.Error, OSError):
            return False

    def _buyer_hold_state(self, event):
        if self._buyer_delivery_hold_lookup is None:
            return None
        scope, message = event.scope, event.message
        source_aware = scope.platform == "pinduoduo" or (scope.platform == "douyin" and self._buyer_hold_accepts_source)
        source = ({"source_message_id": message.message_id}
                  if source_aware and _can_wait_for_buyer_receipt(event) else {})
        try:
            held = self._buyer_delivery_hold_lookup(scope.platform, scope.shop_id,
                                                   message.buyer_id, message.conversation_id, **source)
        except (ValueError, TypeError, RuntimeError, sqlite3.Error, OSError):
            return None
        return held if type(held) is bool else None

    def _obligation_gate(self, event, *, observe=False, verified_sender_history=False, before_handoff=False):
        ledger = self._obligation_ledger
        if ledger is None or not _official_pending_event(event):
            return ""
        try:
            signal = self._obligation_signal(event, "official_pending") if observe else None
            key = ledger.upsert_signal(signal) if signal else ledger.tracking_key(self._obligation_signal(event, ""))
            row = ledger.get(key)
            if (signal and row and row.dispatch_key and row.status in {"in_flight", "needs_human"}
                    and row.message_key != event.message.message_id and _can_wait_for_buyer_receipt(event)
                    and self._later_source_lookup is not None):
                new_key = _dispatch_message_key(event.scope, event.message, event.kind)
                old_message = replace(event.message, message_id=row.message_key)
                if (_dispatch_message_key(event.scope, old_message, "reply") == row.dispatch_key
                        and self._later_source_lookup(event.scope, event.message, row, new_key) is True):
                    separate = ledger.open_later_source(row, signal)
                    if separate is not None:
                        row = ledger.get(separate)
                        key = separate
            # A durable answer can precede the pending signal or arrive after
            # failed attempts moved the source to review. A retained dispatch
            # key must still settle through that dispatch's confirmation path.
            if (signal is not None and row is not None and row.status in {"open", "needs_human"}
                    and not row.dispatch_key and row.message_key == event.message.message_id
                    and ((event.scope.platform == "douyin" and event.kind in ("", "reply"))
                         or (event.kind == "official_unreply_panel" and _pdd_official_panel(event)))
                    and self._dispatch_evidence_lookup is not None):
                dispatch_key = _dispatch_message_key(event.scope, event.message, event.kind)
                evidence = self._dispatch_evidence_lookup(dispatch_key)
                if evidence in ("platform_confirmed", "answer_present"):
                    if ledger.complete(key, evidence=evidence, now=time.time(),
                                       message_key=row.message_key, dispatch_key=""):
                        return "OBLIGATION_CLOSED"
                    row = ledger.get(key)
            if (signal is not None and row is not None and row.status == "needs_human"
                    and row.last_result == "failed" and not row.dispatch_key):
                douyin_pending = event.scope.platform == "douyin" and event.pending_reply_verified is True
                pdd_tail_proven = ((event.verified_source_card_history or event.verified_media_kind)
                                   and _pdd_official_panel(event))
                recovered = (verified_sender_history is True and douyin_pending and event.kind in ("", "reply")
                             and self._unclaimed_source_for_recovery(event)
                             and ledger.reopen_focus_failure(signal, verified_sender_history=True))
                if (pdd_tail_proven and row.message_key == event.message.message_id
                        and self._unclaimed_source_for_recovery(event)):
                    recovered = ledger.reopen_focus_failure(signal,
                        verified_source_card_history=event.verified_source_card_history,
                        verified_buyer_image_tail=event.verified_buyer_image_tail,
                        verified_buyer_video_tail=event.verified_buyer_video_tail)
                if (recovered or ((douyin_pending and event.kind == "reply")
                                  or (event.kind == "official_unreply_panel" and _pdd_official_panel(event)))
                        and ledger.reopen_focus_failure(signal)):
                    row = ledger.get(key)
            # 官方面板重新出现时，重开 focus 超时耗尽（focus_deadline_exhausted）的
            # needs_human，让它重新走 focus（不聚焦直读）。
            if (signal is not None and row is not None and row.status == "needs_human"
                    and row.last_result == "focus_deadline_exhausted" and not row.dispatch_key
                    and event.kind == "official_unreply_panel" and _pdd_official_panel(event)
                    and self._unclaimed_source_for_recovery(event)
                    and ledger.reopen_focus_deadline_exhausted(signal)):
                row = ledger.get(key)
        except (ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error, OSError):
            return "OBLIGATION_LEDGER_UNAVAILABLE"
        if row is None:
            return "OBLIGATION_LEDGER_UNAVAILABLE"
        if row.status == "in_flight" or row.status == "needs_human" and row.dispatch_key:
            return "OBLIGATION_AWAITING_CONFIRMATION"
        if row.message_key != event.message.message_id:
            return "OBLIGATION_MESSAGE_CHANGED"
        if row.status != "open":
            return "OBLIGATION_NEEDS_HUMAN" if row.status == "needs_human" else "OBLIGATION_CLOSED"
        if row.last_result in (PDD_SOURCE_CARD_RECOVERY_PENDING, PDD_IMAGE_TAIL_RECOVERY_PENDING, PDD_VIDEO_TAIL_RECOVERY_PENDING):
            tail_verified = {PDD_SOURCE_CARD_RECOVERY_PENDING: event.verified_source_card_history,
                             PDD_IMAGE_TAIL_RECOVERY_PENDING: event.verified_buyer_image_tail,
                             PDD_VIDEO_TAIL_RECOVERY_PENDING: event.verified_buyer_video_tail}[row.last_result]
            if tail_verified is not True:
                return "OBLIGATION_NEEDS_HUMAN"
            # The send reservation runs after the controller has claimed the
            # source. Check absence before entering that controller, not then.
            if (observe or before_handoff) and not self._unclaimed_source_for_recovery(event):
                return "OBLIGATION_RECOVERY_OWNERSHIP_UNVERIFIED"
        if row.retry_after is not None and row.retry_after > time.time():
            return "OBLIGATION_RETRY_WAIT"
        if (observe and _can_wait_for_buyer_receipt(event)
                and self._buyer_delivery_hold_lookup is not None):
            # Leave this source open so the next official scan can proceed
            # once the prior receipt is resolved. The sender rechecks its guard.
            held = self._buyer_hold_state(event)
            if held is None:
                return "OBLIGATION_LEDGER_UNAVAILABLE"
            if held:
                return "OBLIGATION_AWAITING_BUYER_RECEIPT"
        return ""

    def _route_pdd_panel_review(self, state, event, key, target, previous_gate, reason):
        ledger, obligation_key = self._obligation_target(event)
        try:
            if ledger is None:
                return self._out(state, "SKIPPED", "OBLIGATION_LEDGER_UNAVAILABLE")
            marked = ledger.needs_human(obligation_key, reason=reason,
                 now=time.time(), message_key=event.message.message_id, dispatch_key="")
            if not marked:
                return self._out(state, "SKIPPED", previous_gate or "OBLIGATION_LEDGER_UNAVAILABLE")
        except (ValueError, sqlite3.Error, OSError):
            return self._out(state, "SKIPPED", "OBLIGATION_LEDGER_UNAVAILABLE")
        if key in self._records or len(self._records) < self.max_records:
            self._record(event, status="NEEDS_HUMAN")
            state.target_sequences[target] = (event.registration_sequence, event.message.message_id)
        return self._out(state, "SKIPPED", reason)

    def recovery_due(self, scope):
        """Advisory only: a due record may request a new scan, never a send."""
        self._assert_owner()
        if self._obligation_ledger is None or _scope_reason(scope):
            return False
        return bool(self._obligation_ledger.due(now=time.time(), platform=scope.platform,
            store_key=obligation_store_key(scope.platform, scope.shop_id), limit=1, open_only=True))

    def reconcile_closed_douyin(self, scope, generation, conversations, *, observed_before):
        """Apply explicit closure only on the generation that read the official page."""
        self._assert_owner()
        if self._obligation_ledger is None or _scope_reason(scope) or scope.platform != "douyin":
            return 0
        state = self._shops.get(_shop_key(scope))
        if (state is None or state.status != "READY" or state.scope != scope
                or not _generation(generation) or state.generation != generation
                or state.active is not None or self._count(state)):
            return 0
        retired = 0
        try:
            retired = self._obligation_ledger.retire_douyin_closed(
                scope.shop_id, conversations, observed_before=observed_before)
            lookup = self._verified_unsent_source_lookup
            if lookup is None:
                return retired
            reviews = self._obligation_ledger.failed_closed_douyin_reviews(
                scope.shop_id, conversations, observed_before=observed_before)
            for record in reviews:
                verified = lookup(scope.shop_id, scope.operator_id, record.conversation_key, record.message_key)
                if (self._shops.get(_shop_key(scope)) is not state or state.status != "READY"
                        or state.scope != scope or state.generation != generation
                        or state.active is not None or self._count(state)):
                    return retired
                if verified is True:
                    retired += int(self._obligation_ledger.retire_verified_unsent_closed_review(
                        record, observed_before=observed_before))
            return retired
        except (ValueError, TypeError, RuntimeError, sqlite3.Error, OSError):
            return retired

    def reconcile_legacy_panel(self, evidence_for, *, coverage_for=None, isolated_submission_for=None):
        """PDD panel identities use buyer == conversation; old keys can be joined exactly."""
        self._assert_owner()
        ledger = self._obligation_ledger
        if ledger is None or not callable(evidence_for):
            return
        states = [state for state in self._shops.values() if state.status == "READY"
                  and state.scope.platform == "pinduoduo" and not _scope_reason(state.scope)]
        if not states:
            return
        from core.reception_receipts import ReceiptRecord, receipt_message_key
        cursor = self._confirmation_cursor.get("legacy_store", 0) % len(states)
        self._confirmation_cursor["legacy_store"] = cursor + 1
        state = states[cursor]
        store_key = obligation_store_key(state.scope.platform, state.scope.shop_id)
        after = self._confirmation_cursor.get(store_key, "")
        try:
            coverage = (coverage_for(state.scope.session_id) if callable(coverage_for)
                        and state.active is None and not any(state.queues.values()) else None)
            cutoff, present = (coverage[1:] if coverage is not None and coverage[0] == state.scope
                               else (None, ()))
            rows = ledger.legacy_panel_obligations(store_key, after=after, limit=8)
        except (ValueError, sqlite3.Error, OSError):
            return
        self._confirmation_cursor[store_key] = rows[-1].obligation_key if len(rows) == 8 else ""
        for row in rows:
            try:
                key = receipt_message_key(platform="pinduoduo", shop_id=state.scope.shop_id,
                    customer_id=row.conversation_key, conversation_id=row.conversation_key,
                    source_message_id=row.message_key)
                evidence = evidence_for(key)
                if evidence in {"platform_confirmed", "answer_present"}:
                    ledger.complete(row.obligation_key, evidence=evidence, now=time.time(),
                                    message_key=row.message_key, dispatch_key="")
                elif (evidence == "unsettled" and row.last_result == "verified_not_sent"
                        and callable(isolated_submission_for)):
                    receipt = isolated_submission_for(key)
                    if type(receipt) is ReceiptRecord and receipt.state == "SUBMITTED":
                        context = receipt.context
                        if ((context.platform, context.shop_id, context.operator_id, context.customer_id,
                             context.conversation_id, context.source_message_id, context.message_key)
                            == ("pinduoduo", state.scope.shop_id, state.scope.operator_id, row.conversation_key,
                                row.conversation_key, row.message_key, key)):
                            ledger.restore_pdd_unverified_dispatch(row, dispatch_key=key, receipt_created_at=context.created_at)
                elif cutoff is not None and evidence != "unsettled" and row.conversation_key not in present:
                    ledger.retire_pdd_panel_signal(row, observed_before=cutoff)
            except (ValueError, sqlite3.Error, OSError):
                continue

    def reconcile_obligations(self, evidence_for):
        self._assert_owner()
        ledger = self._obligation_ledger
        if ledger is None or not callable(evidence_for):
            return
        now = time.time()
        for status in ("in_flight", "needs_human"):
            after = self._confirmation_cursor.get(status, "")
            try:
                rows = ledger.pending_confirmations(status, after=after, limit=8)
            except (ValueError, sqlite3.Error, OSError):
                continue
            self._confirmation_cursor[status] = rows[-1].obligation_key if len(rows) == 8 else ""
            for record in rows:
                try:
                    evidence = evidence_for(record.dispatch_key)
                    if evidence not in (None, "unsettled"):
                        ledger.resolve_confirmation(record, evidence=evidence, now=now)
                    elif (status == "in_flight" and record.last_attempt_at is not None
                            and now - record.last_attempt_at >= 900.0):
                        ledger.needs_human(record.obligation_key, reason="delivery_unverified", now=now,
                            message_key=record.message_key, dispatch_key=record.dispatch_key)
                except (ValueError, sqlite3.Error, OSError):
                    # Keep the original dispatch protected and let the next
                    # page sweep retry this row. Other buyers can settle now.
                    continue
        # 自动恢复（1.2）：连续失败(failed)且无在途发送的 needs_human，冷却期后
        # 重开，让下轮 _obligation_gate 放行重新走完整回复链。人工/面板复核
        # （reason 非 failed）与带 dispatch_key 的发送确认不在此列（防重复发送）。
        reopen_after = self._confirmation_cursor.get("reopen", "")
        try:
            stale = ledger.stale_needs_human(now, self.needs_human_reopen_cooldown,
                                             after=reopen_after, limit=8)
        except (ValueError, sqlite3.Error, OSError):
            stale = []
        self._confirmation_cursor["reopen"] = stale[-1].obligation_key if len(stale) == 8 else ""
        for record in stale:
            try:
                ledger.reopen(record.obligation_key, now=now)
            except (ValueError, sqlite3.Error, OSError):
                continue
        # Repair the previous age-only retirement without manufacturing a
        # reply or a new send permission. Explicit platform closure is handled
        # by reconcile_closed_douyin with its own account/generation proof.
        try:
            ledger.recover_age_retirements(now=now, limit=8)
        except (ValueError, sqlite3.Error, OSError):
            pass

    def _note_focus_failure(self, event, reason):
        try:
            self._obligation_attempt(event, "failed", detail=reason)
        except (ValueError, sqlite3.Error, OSError):
            pass

    def _obligation_attempt(self, event, result, detail="", *, dispatch_key=""):
        ledger, key = self._obligation_target(event)
        if ledger is None:
            return True
        return ledger.mark_attempt(key, result=result, channel="store_dispatch", detail=detail,
            now=time.time(), message_key=event.message.message_id, dispatch_key=dispatch_key)

    def reserve_obligation(self, ticket, dispatch_key):
        """Fence the exact production reservation before any renderer side effect."""
        if not self.owns_ticket(ticket) or self._obligation_gate(ticket.request.event):
            return False
        if not _official_pending_event(ticket.request.event) or self._obligation_ledger is None:
            return True
        if dispatch_key != self._dispatch_key(ticket):
            return False
        try:
            return self._obligation_attempt(ticket.request.event, "sent_unverified", dispatch_key=dispatch_key)
        except (ValueError, sqlite3.Error, OSError):
            return False

    @staticmethod
    def _dispatch_key(ticket):
        event = ticket.request.event
        anchor = ticket.anchor_message or event.message
        return _dispatch_message_key(event.scope, anchor, event.kind)

    def _obligation_terminal(self, ticket, outcome):
        event = ticket.request.event
        ledger, key = self._obligation_target(event)
        if ledger is None:
            return
        dispatch_key = self._dispatch_key(ticket)
        now = time.time()
        try:
            # 售后咨询卡（consultation_review）：安抚发送成功后不直接结案，转
            # needs_human 保留人工复核（弹窗核查售后），避免「已回复但售后未
            # 处理」被误判为完成。
            if event.kind == PDD_CONSULTATION_REVIEW_KIND and outcome in {"COMPLETED", "ANSWER_PRESENT"}:
                ledger.needs_human(key, reason=PDD_CONSULTATION_REVIEW_REASON, now=now,
                    message_key=event.message.message_id, dispatch_key="")
                return
            if outcome in {"COMPLETED", "ANSWER_PRESENT"}:
                ledger.complete(key, evidence="platform_confirmed" if outcome == "COMPLETED" else "answer_present",
                    now=now, message_key=event.message.message_id, dispatch_key=dispatch_key)
            elif outcome == "NOT_SENT":
                record = ledger.get(key)
                if (record is not None and record.message_key == event.message.message_id
                        and record.dispatch_key == dispatch_key):
                    ledger.resolve_confirmation(record, evidence="verified_not_sent", now=now)
                else:
                    self._obligation_attempt(event, "failed", detail="NOT_SENT")
            elif outcome == "NEEDS_HUMAN":
                ledger.needs_human(key, reason="manual_review", now=now,
                    message_key=event.message.message_id, dispatch_key="")
            elif outcome in {"SKIPPED", SKIPPED_DUPLICATE}:
                detail = "duplicate_message" if outcome == SKIPPED_DUPLICATE else "SKIPPED"
                # 环境性跳过（队列过期/暂停/去重）不构成发送失败，记 skipped
                # 而非 failed：既不计入「连续 failed≥阈值转人工」，也打断连败。
                self._obligation_attempt(event, "skipped", detail=detail)
            elif outcome == "CANCELLED":
                self._obligation_attempt(event, "skipped", detail="CANCELLED")
        except (ValueError, sqlite3.Error, OSError):
            pass


    def _pause(self, state, reason):
        state.status, state.reason = "PAUSED", reason
        self._epoch += 1
        state.epoch = self._epoch
        for values in state.queues.values():
            for event in values:
                self._record(event, status="CANCELLED")
        state.queues.clear()
        state.turns.clear()
        if state.active is not None:
            if state.phase in {"HANDOFF", "HANDOFF_UNVERIFIED"}:
                state.phase = "HANDOFF_UNVERIFIED"
                ticket, adapter = state.active, state.adapter
                # Cancellation can emit a synchronous PAUSED signal back into
                # this scheduler. Clear the callback target before invoking it.
                state.adapter = None
                self._record(ticket.request.event, status="HANDOFF_UNVERIFIED")
                if adapter is not None:
                    try:
                        adapter.cancel_scope(state.scope)
                    except Exception:
                        pass
            else:
                event = state.active.request.event if type(state.active) is StoreDispatchTicket else state.active.event
                self._record(event, status="CANCELLED")
                state.active, state.phase, state.adapter = None, "", None
        return self._out(state)

    def _context(self, scope, generation, *, stale_is_noop=False):
        key = _shop_key(scope)
        state = self._shops.get(key)
        if state is None:
            return None, StoreDispatchOutcome("OFF", "NOT_ARMED")
        if _scope_reason(scope):
            return state, self._pause(state, "ACCOUNT_UNVERIFIED")
        if not _generation(generation):
            return state, self._pause(state, "GENERATION_CHANGED")
        if stale_is_noop and generation < state.generation:
            return state, self._out(state, "REJECTED", "STALE_GENERATION")
        if generation != state.generation:
            return state, self._pause(state, "GENERATION_CHANGED")
        if scope != state.scope:
            return state, self._pause(state, "SCOPE_CHANGED")
        if state.status not in {"READY", "BASELINE_PENDING"}:
            return state, self._out(state)
        return state, None

    def arm(self, scope, generation):
        self._assert_owner()
        if _scope_reason(scope) or not _generation(generation):
            return StoreDispatchOutcome("REJECTED", "SCOPE_UNVERIFIED")
        key = _shop_key(scope)
        previous = self._shops.get(key)
        if previous is not None:
            if previous.active is not None and previous.phase in {"HANDOFF", "HANDOFF_UNVERIFIED"}:
                ticket = previous.active
                event = ticket.request.event if type(ticket) is StoreDispatchTicket else ticket.event
                if self._fresh(event.observed_at, self.max_event_age):
                    return self._out(previous, "PAUSED", "HANDOFF_PENDING")
                # 已提交的派发无法撤回，但其证据已老化：三道闸（会话最新位、
                # 未回复证明、账本去重）保证不会重复发送，而永久挂起的回合
                # 会把这个店锁在 HANDOFF_PENDING 里直到重启（2026-11-11 实测：
                # 两次确认送达后 EXPLICIT_PAUSE 冻结整店、开关禁用、积压
                # 无法回复）。退役陈旧回合，允许重新武装。
                self._record(event, status="CANCELLED")
                previous.active, previous.phase, previous.adapter = None, "", None
            if generation < previous.generation:
                return self._out(previous, "REJECTED", "STALE_GENERATION")
            if previous.status in {"READY", "BASELINE_PENDING"}:
                if previous.scope == scope and previous.generation == generation:
                    return self._out(previous, reason="ALREADY_ARMED")
                # The same shop's current assembly carries a different scope
                # (a pinduoduo page reload / new owned browser yields a new
                # session_id and connection_epoch; the old sid is retiring).
                # Retire the prior armed slot -- cancelling its queue/handoff
                # and marking it PAUSED -- and fall through to arm under the new
                # scope. Returning PAUSED here left the new runtime with no
                # BASELINE_PENDING state of its own, so its nonreplaying cut
                # cohort could never install and every buyer event was stuck
                # EVENT_NOT_ADMITTED.
                self._pause(previous, "SCOPE_CHANGED")
        elif len(self._shops) >= self.max_shops:
            return StoreDispatchOutcome("REJECTED", "SHOP_LIMIT")
        self._epoch += 1
        state = _Shop(scope, generation, self._epoch, self.clock())
        self._shops[key] = state
        return self._out(state)

    def install_baseline(self, cohort):
        self._assert_owner()
        if type(cohort) is not StoreCohort:
            return StoreDispatchOutcome("REJECTED", "COHORT_UNVERIFIED")
        state, failure = self._context(cohort.scope, cohort.generation, stale_is_noop=True)
        if failure:
            return failure
        if state.status != "BASELINE_PENDING":
            return self._out(state, "REJECTED", "BASELINE_ALREADY_INSTALLED")
        if type(cohort.baseline_kind) is not str:
            return self._out(state, reason="COHORT_UNVERIFIED")
        if cohort.baseline_kind == "nonreplaying_registration_cut":
            if (type(cohort.source) is not str or cohort.source != "verified_nonreplaying_registration_cut"
                    or cohort.complete is not False or type(cohort.messages) is not tuple or cohort.messages != ()
                    or cohort.message_identity_verified is not False or cohort.association_verified is not False
                    or cohort.generation_verified is not True
                    or type(cohort.delivery_contract) is not str
                    or cohort.delivery_contract not in {"", SDK_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT,
                                                        CDP_BINARY_DELIVERY_CONTRACT, CDP_DUAL_DELIVERY_CONTRACT,
                                                        PDD_NATIVE_DELIVERY_CONTRACT}
                    or type(cohort.registration_sequence) is not int
                    or not 0 <= cohort.registration_sequence <= 2147483647):
                return self._out(state, reason="REGISTRATION_CUT_UNVERIFIED")
            if not self._fresh(cohort.observed_at, self.max_event_age) or cohort.observed_at < state.armed_at:
                return self._pause(state, "EXPIRED")
            state.baseline, state.baseline_kind = {}, cohort.baseline_kind
            state.registration_sequence = cohort.registration_sequence
            state.delivery_contract = cohort.delivery_contract
            state.status, state.reason = "READY", "REGISTRATION_CUT_INSTALLED"
            return self._out(state)
        if (cohort.baseline_kind != "complete_store_cohort" or cohort.registration_sequence is not None
                or type(cohort.delivery_contract) is not str or cohort.delivery_contract != ""
                or type(cohort.source) is not str or cohort.source != "verified_store_cohort" or cohort.complete is not True
                or cohort.message_identity_verified is not True or cohort.association_verified is not True
                or cohort.generation_verified is not True or type(cohort.messages) is not tuple
                or len(cohort.messages) > self.max_records):
            return self._out(state, reason="COMPLETE_COHORT_REQUIRED")
        if not self._fresh(cohort.observed_at, self.max_event_age) or cohort.observed_at < state.armed_at:
            return self._pause(state, "EXPIRED")
        pending, baseline = {}, {}
        for message in cohort.messages:
            if not _ref(message):
                return self._out(state, reason="COHORT_UNVERIFIED")
            key, target = self._key(cohort.scope, message), _target(message)
            if ((key in pending and pending[key] != target)
                    or (key in self._records and self._records[key][0] != target)):
                return self._pause(state, "MESSAGE_ID_CONFLICT")
            pending[key] = target
            baseline.setdefault(target, set()).add(message.message_id)
        if len(self._records) + sum(key not in self._records for key in pending) > self.max_records:
            return self._pause(state, "RECORD_LIMIT")
        # All-or-nothing cohort validation: no partial baseline is committed.
        for key, target in pending.items():
            self._records.setdefault(key, (target, "BASELINE"))
        state.baseline = {target: tuple(sorted(ids)) for target, ids in baseline.items()}
        state.baseline_kind, state.registration_sequence = "complete_store_cohort", None
        state.delivery_contract = ""
        state.status, state.reason = "READY", "BASELINE_INSTALLED"
        return self._out(state)

    def observe_pending(self, candidate):
        """Admit an explicitly authorized current pending proof, not history."""
        self._assert_owner()
        if (type(candidate) is not StorePendingCandidate or _scope_reason(candidate.scope)
                or candidate.scope.platform != "douyin" or not _generation(candidate.generation)
                or not _ref(candidate.message) or type(candidate.source) is not str
                or candidate.source != "verified_official_pending_snapshot"
                or type(candidate.verified_sender_history) is not bool
                or any(getattr(candidate, key) is not True for key in ("account_verified",
                    "message_identity_verified", "association_verified", "direction_verified", "generation_verified",
                    "latest_incoming_verified", "pending_reply_verified", "observation_complete"))):
            return StoreDispatchOutcome("REJECTED", "PENDING_REPLY_UNVERIFIED")
        event = StoreInboundEvent(candidate.scope, candidate.generation, candidate.message,
            candidate.observed_at, source="verified_official_pending_reply", message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True, direction="buyer",
            delivery_contract=PENDING_REPLY_CONTRACT, pending_reply_verified=True, kind=candidate.kind)
        return self._observe(event, pending=True, verified_sender_history=candidate.verified_sender_history)

    def observe(self, event):
        self._assert_owner()
        if type(event) is StoreInboundEvent and event.pending_reply_verified is not False:
            return StoreDispatchOutcome("REJECTED", "PENDING_REPLY_SEPARATE_ADMISSION_REQUIRED")
        return self._observe(event)

    def _observe(self, event, *, pending=False, verified_sender_history=False):
        if type(event) is not StoreInboundEvent:
            return StoreDispatchOutcome("REJECTED", "EVENT_UNVERIFIED")
        # An unknown/cache observation must not mutate an armed baseline.
        contract = event_delivery_contract(event)
        if contract is None:
            reason = "REALTIME_INBOUND_UNVERIFIED"
            if type(event.source) is str:
                reason = {"verified_sdk_new_delivery": "SDK_DELIVERY_UNVERIFIED",
                          PDD_NATIVE_EVENT_SOURCE: "PDD_NATIVE_DELIVERY_UNVERIFIED",
                          "verified_cdp_text_delivery": "CDP_DELIVERY_UNVERIFIED",
                          "verified_cdp_binary_delivery": "CDP_BINARY_DELIVERY_UNVERIFIED",
                          "verified_cdp_dual_text_delivery": "CDP_DUAL_DELIVERY_UNVERIFIED",
                          "verified_cdp_dual_binary_delivery": "CDP_DUAL_DELIVERY_UNVERIFIED"}.get(event.source, reason)
            return StoreDispatchOutcome("REJECTED", reason)
        state, failure = self._context(event.scope, event.generation, stale_is_noop=True)
        if failure:
            return failure
        if state.status != "READY":
            return self._out(state)
        if contract != state.delivery_contract and not pending:
            return self._out(state, "REJECTED", "DELIVERY_CONTRACT_MISMATCH")
        if not pending and state.baseline_kind == "nonreplaying_registration_cut" and (
                type(event.registration_sequence) is not int
                or not state.registration_sequence < event.registration_sequence <= 2147483647):
            return self._out(state, "REJECTED", "REGISTRATION_SEQUENCE_UNVERIFIED")
        key, target = self._key(event.scope, event.message, event.kind), _target(event.message)
        if not pending and state.baseline_kind == "nonreplaying_registration_cut":
            watermark = state.target_sequences.get(target)
            if watermark is not None:
                sequence, message_id = watermark
                if event.registration_sequence <= sequence:
                    if event.registration_sequence == sequence and event.message.message_id != message_id:
                        return self._out(state, "REJECTED", "REGISTRATION_SEQUENCE_CONFLICT")
                    if key in self._records:
                        if self._records[key][0] != target:
                            return self._pause(state, "MESSAGE_ID_CONFLICT")
                        return self._out(state, "DUPLICATE", "MESSAGE_ALREADY_OBSERVED")
                    # Cache joins may finish out of callback order, including
                    # after the old event expires. Retain its ID when bounded
                    # space permits; otherwise the watermark itself continues
                    # to suppress every repeat without retiring newer work.
                    if len(self._records) < self.max_records:
                        self._record(event, status="SUPERSEDED")
                    return self._out(state, "SUPERSEDED", "OLDER_TARGET_REGISTRATION_SEQUENCE")
        if not self._fresh(event.observed_at, self.max_event_age) or event.observed_at < state.armed_at:
            return (self._out(state, "REJECTED", "PENDING_PROOF_EXPIRED") if pending
                    else self._pause(state, "EXPIRED"))
        previous = self._records.get(key)
        if previous is not None and previous[0] != target:
            return self._pause(state, "MESSAGE_ID_CONFLICT")
        if previous is not None and previous[1] in {"QUEUED", "FOCUS", "HANDOFF", "HANDOFF_UNVERIFIED"}:
            return self._out(state, "DUPLICATE", "MESSAGE_ALREADY_OBSERVED")
        obligation_block = self._obligation_gate(event, observe=True, verified_sender_history=verified_sender_history)
        review_reason = PDD_PANEL_REVIEW_REASONS.get(event.kind)
        # 售后咨询卡（consultation_review）改为「先安抚回复 + 发送后转人工复核」：
        # 走正常 focus→prepare→send 链（engine 用售后安抚文案回复掉会话，避免
        # 「已等待」超时），发送后由 complete 侧转 needs_human 进人工弹窗；其余
        # 面板复核（订单确认/静默推荐）维持直接转人工。
        if review_reason and review_reason != PDD_CONSULTATION_REVIEW_REASON and obligation_block in (
                "", "OBLIGATION_RETRY_WAIT", "OBLIGATION_NEEDS_HUMAN"):
            return self._route_pdd_panel_review(state, event, key, target, obligation_block, review_reason)
        if obligation_block:
            return self._out(state, "SKIPPED", obligation_block)
        if key in self._records:
            if self._records[key][1] == WAITING_BUYER_RECEIPT:
                if not (_can_wait_for_buyer_receipt(event) and (pending or _pdd_official_panel(event))):
                    return self._out(state, "DUPLICATE", "MESSAGE_ALREADY_OBSERVED")
                if self._buyer_hold_state(event) is not False:
                    return self._out(state, "SKIPPED", "OBLIGATION_AWAITING_BUYER_RECEIPT")
                if event.observed_at <= self._pending_retry_after.get(key, float("-inf")):
                    return self._out(state, "REJECTED", "PENDING_PROOF_EXPIRED")
            if pending and self._records[key][1] == "PENDING_FOCUS_RETRY_EXHAUSTED":
                # 判死不是永久死亡：聚焦连续失败的主因是输入框人工草稿
                # （适配器不得打扰人工输入）。长退避（5 分钟）到期后，
                # 更新的官方读取允许重新准入并开新一轮有界预算；退避期内
                # 维持 SKIPPED，读取节奏仍有界。
                if event.observed_at <= self._pending_retry_after.get(key, float("-inf")):
                    return self._out(state, "SKIPPED", "PENDING_FOCUS_RETRY_EXHAUSTED")
            # A CANCELLED record means the message was queued but its slot was
            # retired (scope change / re-arm / focus timeout) before a send ever
            # ran -- it is genuinely unanswered. The pinduoduo reader re-emits
            # the same message when its lastMessage is still the buyer's, so a
            # rebuilt assembly (new session/epochs) AND a same-assembly loading
            # jitter (gen bump without page reload) must both be re-admissible
            # instead of being a permanent duplicate. Once re-admitted the record
            # becomes QUEUED again, so a same-tick second replay still dedupes.
            if self._records[key][1] == "CANCELLED":
                # A pending read launched before a realtime Douyin focus
                # timeout is not proof that the buyer still needs a reply
                # after the attempt ended. Require a strictly later read;
                # PDD cancellation behavior is unchanged. A stale realtime
                # replay can also be rejected by the cutoff check below.
                if (pending and event.scope.platform == "douyin" and key in self._pending_retry_after
                        and event.observed_at <= self._pending_retry_after[key]):
                    return self._out(state, "DUPLICATE", "MESSAGE_ALREADY_OBSERVED")
            elif (not pending or self._records[key][1] not in {"BASELINE", "PENDING_PROOF_EXPIRED",
                    "PENDING_FOCUS_RETRY_EXHAUSTED", "NOT_SENT", "SKIPPED", WAITING_BUYER_RECEIPT}) and not (
                    # 2026-11-26 用户权威标准（监测层与抖音对齐）：页面/官方待回
                    # 复提示为标准，有就必须回复。PDD 官方面板候选 deadline 失败
                    # （PENDING_PROOF_EXPIRED/PENDING_FOCUS_RETRY_EXHAUSTED）后，
                    # reader 按 PANEL_REEMIT_MS 重投同一官方候选（非 pending 通
                    # 道），此前被本分支永久 DUPLICATE 拦截——真机 3926389128
                    # 「请尽快解决售后问题」12:55-13:02 seq=2..5 全部 MESSAGE_
                    # ALREADY_OBSERVED，回复永不发出（11:06 的 4705316197 案例被
                    # 面板行消失掩盖）。官方候选失败态（genuinely unanswered）
                    # 与 CANCELLED/NOT_SENT 同类，重新接纳；退避期由下方
                    # _pending_retry_after 时间闸统一拦截（判死 5 分钟），重发
                    # 防护由 UNVERIFIED/COMPLETED 白名单外 DUPLICATE 保持。
                    not pending and _official_pending_event(event)
                    and self._records[key][1] in {"CANCELLED", "PENDING_PROOF_EXPIRED",
                        "PENDING_FOCUS_RETRY_EXHAUSTED", "NOT_SENT", "SKIPPED", WAITING_BUYER_RECEIPT}):
                # 2026-11-25 积压回补诊断：DUPLICATE 时记录的历史状态是
                # 判定链的最后谜底（QUEUED 白名单外/EXPIRED 清除路径/pause
                # CANCELLED 路径三者的区分证据）。
                try:
                    from ui.store_trace import store_trace
                    store_trace("_pending_outcome_trace.log",
                                "DUP sid=%s shop=%s msg=%s record_status=%s retry_after=%s "
                                "observed_delta=%.1f"
                                % (getattr(event.scope, "sid", "?")[:20],
                                   getattr(event.scope, "shop_id", "?"),
                                   event.message.message_id, self._records[key][1],
                                   self._pending_retry_after.get(key),
                                   self.clock() - event.observed_at))
                except Exception:
                    pass
                # 2026-11-22 NOT_SENT（complete("NOT_SENT")）表示发送从未发生：
                # focus 成功后 submit_target 被 store controller 拒绝
                # （can_accept_target/_ticket_context 不满足）时，ticket 以
                # NOT_SENT 结算，消息仍未回复。旧白名单不含它，导致 reader
                # 重新 emit 的同一条消息被 MESSAGE_ALREADY_OBSERVED 永久拦截
                # （实测"测试14" 18:14 QUEUED→NOT_SENT 后 18:24 重 emit 判
                # DUPLICATE 卡死）。与 CANCELLED 同类（genuinely unanswered），
                # 纳入重新接纳；UNVERIFIED/COMPLETED 保持去重（防重复发送）。
                return self._out(state, "DUPLICATE", "MESSAGE_ALREADY_OBSERVED")
            if pending and key in self._pending_retry_after and event.observed_at <= self._pending_retry_after[key]:
                return self._out(state, "REJECTED", "PENDING_PROOF_EXPIRED")
            if event.observed_at < self._pending_retry_after.get(key, float("-inf")):
                return self._out(state, "REJECTED", "PENDING_PROOF_EXPIRED")
        if pending and (target in state.queues or state.active is not None
                and _target((state.active.request.event if type(state.active) is StoreDispatchTicket
                             else state.active.event).message) == target):
            return self._out(state, "SKIPPED", "PENDING_TARGET_BUSY")
        # Buyer bursts coalesce before admission, not by pretending A1 is
        # still latest after A2 arrives. Already handed-off work is cancelled
        # by the existing controller's fresh-source guard, never recalled here.
        active_event = None
        if state.active is not None:
            active_event = (state.active.request.event if type(state.active) is StoreDispatchTicket
                            else state.active.event)
        replacing = target in state.queues
        replaces_focus = (active_event is not None and _target(active_event.message) == target
                          and state.phase in {"FOCUS", "FOCUSED"})
        # Pinduoduo panel candidates share the native transport with live
        # events. A deferred panel candidate remains an open obligation and
        # can be admitted on its next verified read without spending an attempt.
        if (not replacing and not replaces_focus and (pending or _pdd_official_panel(event))
                and self._count(state) + int(state.active is not None) >= self.pending_queue_limit):
            return self._out(state, "SKIPPED", "PENDING_QUEUE_BUSY")
        if key not in self._records and len(self._records) >= self.max_records:
            return self._pause(state, "RECORD_LIMIT")
        if replaces_focus:
            self._record(active_event, status="SUPERSEDED")
            state.active, state.phase, state.adapter = None, "", None
        if not replacing and self._count(state) + int(state.active is not None) >= self.max_queue:
            return self._pause(state, "QUEUE_OVERFLOW")
        if target not in state.queues:
            state.queues[target] = deque()
            state.turns.append(target)
        else:
            for prior in state.queues[target]:
                self._record(prior, status="SUPERSEDED")
            state.queues[target].clear()
        state.queues[target].append(event)
        self._record(event)
        if not pending and state.baseline_kind == "nonreplaying_registration_cut":
            state.target_sequences[target] = (event.registration_sequence, event.message.message_id)
        if pending:
            return self._out(state, "QUEUED", "VERIFIED_PENDING_REPLY")
        if contract == CDP_DUAL_DELIVERY_CONTRACT:
            reason = ("VERIFIED_CDP_DUAL_TEXT_DELIVERY" if event.source == "verified_cdp_dual_text_delivery"
                      else "VERIFIED_CDP_DUAL_BINARY_DELIVERY")
            return self._out(state, "QUEUED", reason)
        return self._out(state, "QUEUED", "VERIFIED_CDP_BINARY_DELIVERY" if contract == CDP_BINARY_DELIVERY_CONTRACT
                         else "VERIFIED_CDP_TEXT_DELIVERY" if contract == CDP_DELIVERY_CONTRACT
                         else "VERIFIED_REALTIME_INBOUND")

    def validate_context(self, scope, generation, *, account_verified=False,
                         composer_empty=None, manual=None, policy_enabled=False):
        self._assert_owner()
        state, failure = self._context(scope, generation)
        if failure:
            return failure
        if account_verified is not True:
            return self._pause(state, "ACCOUNT_UNVERIFIED")
        if manual is not False or composer_empty is not True:
            return self._pause(state, "MANUAL_INTERVENTION")
        if policy_enabled is not True:
            return self._pause(state, "POLICY_DISABLED")
        return self._out(state)

    def pause(self, scope, reason="EXPLICIT_PAUSE"):
        self._assert_owner()
        state = self._shops.get(_shop_key(scope))
        if state is None:
            return StoreDispatchOutcome("OFF", "NOT_ARMED")
        if scope != state.scope:
            return self._out(state, "REJECTED", "STALE_SCOPE")
        return self._pause(state, reason if type(reason) is str and reason in _PAUSE_REASONS else "EXPLICIT_PAUSE")

    def next_target(self, scope, generation, *, realtime_excluding=None):
        """Claim a fresh target. During a focus backoff, leave pending work queued."""
        self._assert_owner()
        state, failure = self._context(scope, generation)
        if failure or state.status != "READY" or state.active is not None or not state.turns:
            return None
        while state.turns:
            if realtime_excluding is None:
                target = state.turns.popleft()
            else:
                target = next((candidate for candidate in state.turns
                    if candidate not in realtime_excluding
                    and not _official_pending_event(state.queues[candidate][0])), None)
                if target is None:
                    return None
                state.turns.remove(target)
            event = state.queues[target].popleft()
            if state.queues[target]:
                state.turns.append(target)
            else:
                del state.queues[target]
            if not self._fresh(event.observed_at, self.max_event_age):
                self._record_unhanded_expiry(event, self.clock())
                if event.pending_reply_verified is True:
                    state.reason = "PENDING_PROOF_EXPIRED"
                else:
                    state.reason = "QUEUED_CANDIDATE_EXPIRED"
                continue  # Expired evidence never becomes a new wire event.
            read_timeout = self.focus_timeout
            if (event.scope.platform == "douyin" and event_delivery_contract(event) == PENDING_REPLY_CONTRACT
                    and self.douyin_pending_reader_enabled is not None
                    and self.douyin_pending_reader_enabled(event.scope, event.generation) is True):
                read_timeout = max(read_timeout, 30.0)
            request = StoreFocusRequest(event, uuid.uuid4().hex, state.epoch,
                min(self.clock() + read_timeout, event.observed_at + self.max_event_age))
            state.active, state.phase = request, "FOCUS"
            self._record(event, status="FOCUS")
            return request
        return None

    def _focus_valid(self, state, request, proof):
        if (state.status != "READY" or request.scheduler_epoch != state.epoch
                or self.clock() >= request.expires_at
                or not self._fresh(request.event.observed_at, self.max_event_age)):
            return "EXPIRED"
        if type(proof) is not StoreFocusProof or not _ref(proof.message):
            return "FOCUS_UNVERIFIED"
        if (_scope_reason(proof.scope) or proof.account_verified is not True):
            return "ACCOUNT_UNVERIFIED"
        if proof.scope != state.scope or proof.generation != state.generation or not _generation(proof.generation):
            return "SCOPE_CHANGED"
        if proof.manual is not False or proof.composer_empty is not True or proof.attachments_present is not False:
            return "MANUAL_INTERVENTION"
        # 系统卡收尾候选（kind='card'）聚焦的是「尾部是系统卡」的会话：快照的
        # at_latest/is_unreplied 天然为 False（尾部不是买家消息、买家消息已回复），
        # 这是预期状态而非「候选已变化」。故只按聚焦锚点 message 是否变化判定；
        # 尾部是否确为系统卡由 controller 层 _snapshot 兜底校验。
        card = request.event.kind == "card"
        # 全平台统一：PDD 官方面板候选与抖音 pending 快照享同一权威判定。
        official = _official_pending_event(request.event)
        panel = _pdd_official_panel(request.event)
        if (request.event.verified_source_card_history or request.event.verified_media_kind) and (
                proof.message != request.event.message or proof.at_latest is not True or proof.is_unreplied is not True):
            return "PENDING_CANDIDATE_CHANGED"
        if (panel and proof.association_verified is True and proof.page_ready is True
                and proof.observation_complete is True
                and _target(proof.message) == _target(request.event.message)
                and self._fresh(proof.observed_at, self.max_focus_age)
                and proof.observed_at >= request.event.observed_at
                and (proof.message != request.event.message or proof.at_latest is not True
                     or proof.is_unreplied is not True)):
            return "PENDING_CANDIDATE_CHANGED"
        if (proof.association_verified is True
                and proof.page_ready is True and proof.observation_complete is True
                and _target(proof.message) == _target(request.event.message)
                and self._fresh(proof.observed_at, self.max_focus_age)
                and proof.observed_at >= request.event.observed_at):
            drift = proof.message != request.event.message
            already_replied = not card and proof.is_unreplied is False
            not_latest = not card and official and proof.at_latest is False
            if drift or already_replied or not_latest:
                # 2026-11-25 权威判定标准（用户最终确认）：官方待回复快照
                # （扫描候选的存在，source=official_pending_reply_snapshot）
                # 是唯一权威信号——平台红点/未读数/超时提示就是要求人工回复
                # 的表达；**商家的平台自动回复（欢迎语/自动应答）不构成人工
                # 回复**，会话内「最后消息是商家发的」（is_unreplied=False）
                # 不再否决官方提示。
                # · already_replied：放行（最后买家消息仍是候选锚点 = 买家
                #   没发新的；尾部商家消息可能是平台自动回复）。
                # · message_drift：放行 + 锚点刷新（拉取后模型同步），条件
                #   是页面确认「未回复 + 在最新位置」。
                # · not_latest：保留拒绝（适配器滚动重试失败说明页面异常）。
                # 防重发由 records 状态机兜底：发送成功后 key=SENT → 后续
                # 扫描 DUPLICATE；聚焦失败由 runtime 退避节流。
                try:
                    from ui.store_trace import store_trace
                    store_trace("_focus_runtime_trace.log",
                                "CANDIDATE_CHECK sid=%s verdict=%s candidate=%s proof=%s "
                                "unreplied=%s at_latest=%s"
                                % (getattr(request.event.scope, "sid", "?")[:20],
                                   ("anchor_refresh" if (drift and official
                                                         and proof.is_unreplied is True
                                                         and proof.at_latest is True)
                                    else ("official_override" if (already_replied
                                                                  and proof.message == request.event.message)
                                         else "reject")),
                                   request.event.message.message_id,
                                   proof.message.message_id,
                                   proof.is_unreplied, proof.at_latest))
                except Exception:
                    pass
                if already_replied and official and proof.message == request.event.message:
                    return None  # 官方提示权威：平台自动回复不构成人工回复
                    # （仅限官方候选：抖音 pending 快照 / PDD 官方 unreply
                    # 面板；普通候选无官方背书，保持原拒绝契约。）
                if drift and official:
                    # 2026-11-26 真机实锤（用户截图「服务态度预警·长时间未回」
                    # 2/3 小时两条一直挂着）：官方待回复快照候选聚焦打开会话
                    # 后，SDK 拉到的最后买家消息 B 与扫描锚点 A 不同（打开
                    # 会话补全历史/买家又发一条），且 B 之后有商家消息
                    # （is_unreplied=False，平台自动回复/欢迎语）。按用户权威
                    # 标准：官方预警是唯一权威信号、平台自动回复不构成人工
                    # 回复——必须与「无漂移+商家尾」的 official_override 一样
                    # 放行发送，锚点刷新为 B（focus_complete L1034 正是为此
                    # 设计，发送层 latest_inbound==anchor 校验以 B 为准）。
                    # 上一版把此组合一律退役（PENDING_CANDIDATE_CHANGED），
                    # 导致两条预警候选每 5 分钟退役一次、永不生成/发送、
                    # 提醒永不消失——本修复纠正之。防重发由 records 状态机
                    # （SENT→DUPLICATE）与官方快照消失机制兜底。
                    # 仅当视口不在最新位置（at_latest=False，页面异常/滚动
                    # 拉取失败）时退役本候选：绝不返回 FOCUS_CHANGED，那会
                    # pause 整个店（epoch 重置+队列清空+source.stop），
                    # 多候选轮换店将回到 30s 一轮拆除死循环。
                    if proof.at_latest is not True:
                        return "PENDING_CANDIDATE_CHANGED"
                    return None  # 官方预警权威：以实时快照 B 为锚点放行发送
                return "PENDING_CANDIDATE_CHANGED" if official else "FOCUS_SUPERSEDED"
        if (proof.association_verified is not True
                or proof.page_ready is not True or proof.observation_complete is not True
                or (not card and (proof.at_latest is not True or proof.is_unreplied is not True))):
            return "FOCUS_CHANGED"
        if (not self._fresh(proof.observed_at, self.max_focus_age)
                or proof.observed_at < request.event.observed_at):
            return "EXPIRED"
        if proof.message != request.event.message:
            if _target(proof.message) == _target(request.event.message):
                return "FOCUS_SUPERSEDED"
            return "FOCUS_CHANGED"
        return None

    def _settle_focused_pdd_answer(self, state, request, proof):
        event = request.event
        outgoing = proof.outgoing_message_id
        source = event.message.message_id
        identifiers = (source, outgoing)
        if (proof.request is not request or event.kind != "official_unreply_panel" or not _pdd_official_panel(event)
                or event.message.buyer_id != event.message.conversation_id
                or any(type(value) is not str or not 0 < len(value) <= 256 or not value.isascii()
                       or not value.isdecimal() or value.startswith("0") for value in identifiers)
                or (len(outgoing), outgoing) <= (len(source), source)
                or state.status != "READY" or state.scope != event.scope or state.generation != event.generation
                or request.scheduler_epoch != state.epoch or self.clock() >= request.expires_at
                or not self._fresh(proof.observed_at, self.max_focus_age) or proof.observed_at < event.observed_at):
            self._pause(state, "FOCUS_UNVERIFIED")
            return
        ledger, obligation_key = self._obligation_target(event)
        closed = False
        try:
            if ledger is not None and self._unclaimed_source_for_recovery(event):
                closed = ledger.complete(obligation_key, evidence="answer_present", now=time.time(),
                                         message_key=source, dispatch_key="")
        except (ValueError, sqlite3.Error, OSError):
            pass
        key = self._key(event.scope, event.message, event.kind)
        if closed:
            self._record(event, status="ANSWER_PRESENT")
            self._pending_retry_after.pop(key, None)
            self._pending_focus_failures.pop(key, None)
        else:
            self._record(event, status="PENDING_PROOF_EXPIRED")
            self._pending_retry_after[key] = self.clock() + 300.0
        state.active, state.phase, state.adapter = None, "", None
        state.reason = "OBLIGATION_CLOSED" if closed else "OBLIGATION_AWAITING_CONFIRMATION"

    def focus_complete(self, request, proof):
        self._assert_owner()
        if type(request) is not StoreFocusRequest:
            return None
        state = self._shops.get(_shop_key(request.event.scope))
        if state is None or state.active is not request or state.phase != "FOCUS":
            if request.event.scope.platform in ("kuaishou", "weixin_store"):
                try:
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning(
                        "[dispatch] focus_stale sid={} state_none={} active_is_req={} phase={} "
                        "expired={} ev_msg={}",
                        _shop_key(request.event.scope)[:12], state is None,
                        state is not None and state.active is request,
                        state.phase if state is not None else "-",
                        self.clock() >= request.expires_at,
                        request.event.message.message_id if getattr(request.event, "message", None) else "-")
                except Exception:
                    pass
            return None
        if type(proof) is StoreFocusAnswer:
            self._settle_focused_pdd_answer(state, request, proof)
            return None
        if type(proof) is StoreFocusFailure:
            now = self.clock()
            finite_clock = type(now) in (int, float) and math.isfinite(now)
            expired = (finite_clock and type(proof.reason) is str
                       and proof.reason in {"DEADLINE_EXPIRED", "REQUEST_EXPIRED"} and now >= request.expires_at)
            target_conflict = (finite_clock and type(proof.reason) is str and proof.reason == "TARGET_BUYER_UNVERIFIED"
                               and request.event.scope.platform == "douyin" and now < request.expires_at)
            if (proof.request is request and (expired or target_conflict)
                    and state.status == "READY" and request.scheduler_epoch == state.epoch
                    and request.event.scope == state.scope and request.event.generation == state.generation):
                # No handoff or send occurred. Only a fresh official signal
                # can retry this candidate after the failed read.
                if _official_pending_event(request.event):
                    # 2026-11-26 全平台统一：PDD 官方 unreply 面板候选与抖音
                    # pending 快照候选同享失败计数/退避语义（deadline 前未
                    # 取得处理权=未发送，面板行仍在即重投）。
                    key = self._key(request.event.scope, request.event.message, request.event.kind)
                    failures = self._pending_focus_failures.get(key, 0) + 1
                    # Bound repeated reads of an unsupported/hidden tail. A
                    # different incoming message has its own identity/budget.
                    # 判死进入 5 分钟长退避而非永久死亡：主因是输入框人工
                    # 草稿（会清除），退避到期后更新的官方读取重新准入并
                    # 获得新一轮有界预算。
                    if failures >= 3:
                        self._record(request.event, status="PENDING_FOCUS_RETRY_EXHAUSTED")
                        reason = "target_buyer_unverified" if target_conflict else "focus_deadline_retry_exhausted"
                        self._note_focus_failure(request.event, reason)
                        # 止损：聚焦 3 次失败（列表外会话，页面无此行）直接转人工，
                        # 不再等 6 次 failed 才转（省掉反复重试 + 5 分钟退避刷屏）。
                        if not target_conflict:
                            try:
                                ledger, ob_key = self._obligation_target(request.event)
                                if ledger is not None:
                                    ledger.needs_human(ob_key, reason="focus_deadline_exhausted",
                                        now=time.time(), message_key=request.event.message.message_id, dispatch_key="")
                            except (ValueError, sqlite3.Error, OSError):
                                pass
                        self._pending_retry_after[key] = now + 300.0
                        self._pending_focus_failures[key] = 0
                    else:
                        self._pending_focus_failures[key] = failures
                        self._record(request.event, status="PENDING_PROOF_EXPIRED")
                        self._note_focus_failure(request.event,
                            "target_buyer_unverified" if target_conflict else "focus_deadline_failed")
                        self._pending_retry_after[key] = now + self.focus_timeout if target_conflict else now
                else:
                    self._record(request.event, status="CANCELLED")
                    if request.event.scope.platform == "douyin":
                        key = self._key(request.event.scope, request.event.message, request.event.kind)
                        self._pending_retry_after[key] = now
                state.active, state.phase, state.adapter = None, "", None
                state.reason = "TARGET_BUYER_UNVERIFIED" if target_conflict else "FOCUS_CANDIDATE_EXPIRED"
                return None
            self._pause(state, "FOCUS_UNVERIFIED")
            return None
        reason = self._focus_valid(state, request, proof)
        # 2026-11-25 douyin 加入：shop-3 FOCUS_RECHECK_REJECTED 循环需逐项
        # 定位 proof 失败字段（assoc/page_ready/obs/at_latest/unreplied）。
        # 2026-11-26：PDD 官方预警候选的 FOCUS 失败此前无日志（真机
        # FOCUS→CANCELLED 循环查不到原因），纳入逐项诊断。
        if request.event.scope.platform in ("kuaishou", "weixin_store", "douyin", "pinduoduo"):
            try:
                from utils.logger_loguru import get_logger
                p = proof
                get_logger(__name__).warning(
                    "[dispatch] focus_valid sid={} reason={} proof_type={} ev_msg={} "
                    "proof_msg={} assoc={} page_ready={} obs={} at_latest={} unreplied={} "
                    "expired={}",
                    _shop_key(request.event.scope)[:12], reason, type(p).__name__,
                    getattr(request.event.message, "message_id", "-"),
                    getattr(p.message, "message_id", "-") if type(p) is StoreFocusProof else "-",
                    getattr(p, "association_verified", "-") if type(p) is StoreFocusProof else "-",
                    getattr(p, "page_ready", "-") if type(p) is StoreFocusProof else "-",
                    getattr(p, "observation_complete", "-") if type(p) is StoreFocusProof else "-",
                    getattr(p, "at_latest", "-") if type(p) is StoreFocusProof else "-",
                    getattr(p, "is_unreplied", "-") if type(p) is StoreFocusProof else "-",
                    self.clock() >= request.expires_at)
            except Exception:
                pass
        if reason == "PENDING_ALREADY_REPLIED":
            # 2026-11-25 防御分支：权威语义（官方快照权威）下 _focus_valid
            # 不再产生该 reason；万一其它路径产生，按「可重新准入」处理
            # （PENDING_PROOF_EXPIRED 白名单内 + retry_after 节流），绝不
            # 终态跳过官方提示的待回复候选。
            key = self._key(request.event.scope, request.event.message, request.event.kind)
            self._record(request.event, status="PENDING_PROOF_EXPIRED")
            self._note_focus_failure(request.event, "pending_already_replied_guard")
            self._pending_retry_after[key] = self.clock()
            state.active, state.phase, state.adapter = None, "", None
            state.reason = "PENDING_CANDIDATE_CHANGED"
            return None
        if reason in {"FOCUS_SUPERSEDED", "PENDING_CANDIDATE_CHANGED"}:
            # A2 may become visible before its independently verified event
            # reaches us. Retire A1 locally, without claiming/enqueueing A2 or
            # cancelling another buyer's queue.
            # 2026-11-25 积压回补修复：pending 候选的聚焦失败不能记
            # SUPERSEDED（白名单外）——真机铁证（_pending_outcome_trace
            # record_status=SUPERSEDED + DUPLICATE 永久卡死）：聚焦校验失败
            # 的候选被重新提交时永远 MESSAGE_ALREADY_OBSERVED。改为
            # PENDING_PROOF_EXPIRED（与上方 DEADLINE_EXPIRED 分支同语义：
            # 新的官方读取可重新准入），runtime 的聚焦退避负责节流。
            if _official_pending_event(request.event):
                key = self._key(request.event.scope, request.event.message, request.event.kind)
                self._record(request.event, status="PENDING_PROOF_EXPIRED")
                self._note_focus_failure(request.event, reason)
                # 2026-11-26 同锚点连续校验失败 3 次 → 5 分钟长退避（与上方
                # DEADLINE_EXPIRED 分支同语义）：防止「官方读取→聚焦→退役→
                # 重新准入」以聚焦退避节奏空转（真机 shop-3 每 30s 一轮）。
                # 新锚点候选有独立 key，不受旧锚点退避影响。
                failures = self._pending_focus_failures.get(key, 0) + 1
                if failures >= 3:
                    self._pending_retry_after[key] = self.clock() + 300.0
                    self._pending_focus_failures[key] = 0
                else:
                    self._pending_focus_failures[key] = failures
                    self._pending_retry_after[key] = self.clock()
                state.active, state.phase, state.adapter = None, "", None
                state.reason = reason
                return None
            if (reason == "FOCUS_SUPERSEDED" and request.event.scope.platform == "douyin"
                    and proof.message == request.event.message
                    and proof.at_latest is True and proof.is_unreplied is False):
                # A platform notice can follow the same buyer message before handoff.
                # Only an official pending read started after this check can reclaim it.
                key = self._key(request.event.scope, request.event.message, request.event.kind)
                self._record(request.event, status="PENDING_PROOF_EXPIRED")
                self._pending_retry_after[key] = self.clock()
            else:
                self._record(request.event, status="SUPERSEDED")
            state.active, state.phase, state.adapter = None, "", None
            state.reason = reason
            return None
        if reason:
            self._pause(state, reason)
            return None
        # 2026-11-25 积压回补授权语义：聚焦校验放行锚点漂移（message_drift）
        # 后，发送/生成层锚点更新为实时快照消息（proof.message 与候选同
        # target 且不同 → 锚点刷新；否则维持原候选锚点）。
        official = _official_pending_event(request.event)
        anchor = proof.message if (official
                                   and proof.message != request.event.message
                                   and _target(proof.message) == _target(request.event.message)) \
            else request.event.message
        ticket = StoreDispatchTicket(request, proof, state.baseline.get(_target(anchor), ()),
                                     baseline_kind=PENDING_REPLY_BASELINE_KIND if official
                                     else state.baseline_kind,
                                     anchor_message=anchor)
        state.active, state.phase = ticket, "FOCUSED"
        return ticket

    def owns_focus_request(self, request):
        self._assert_owner()
        if type(request) is not StoreFocusRequest:
            return False
        state = self._shops.get(_shop_key(request.event.scope))
        return (state is not None and state.status == "READY" and state.active is request
                and state.phase == "FOCUS" and state.epoch == request.scheduler_epoch
                and state.scope == request.event.scope and state.generation == request.event.generation)

    def handoff(self, ticket, adapter):
        self._assert_owner()
        if type(ticket) is not StoreDispatchTicket:
            return StoreDispatchOutcome("REJECTED", "STALE_TICKET")
        state = self._shops.get(_shop_key(ticket.request.event.scope))
        if state is None or state.active is not ticket or state.phase != "FOCUSED":
            return StoreDispatchOutcome("REJECTED", "STALE_TICKET")
        reason = self._focus_valid(state, ticket.request, ticket.proof)
        if reason:
            return self._pause(state, reason)
        if ticket.request.event.verified_source_card_history or ticket.request.event.verified_media_kind:
            reason = self._obligation_gate(ticket.request.event, before_handoff=True)
            if reason:
                self._record(ticket.request.event, status="PENDING_PROOF_EXPIRED")
                self._note_focus_failure(ticket.request.event, reason.lower())
                state.active, state.phase, state.adapter = None, "", None
                return self._out(state, "SKIPPED", reason)
        if not callable(getattr(adapter, "submit_target", None)) or not callable(getattr(adapter, "cancel_scope", None)):
            return self._pause(state, "ADAPTER_FAILED")
        # Commit before calling external code: it can synchronously re-enter,
        # complete, pause, queue a generation task, or raise after accepting.
        state.phase, state.adapter = "HANDOFF", adapter
        self._record(ticket.request.event, status="HANDOFF")
        try:
            accepted = adapter.submit_target(ticket)
        except Exception:
            return self._pause(state, "ADAPTER_FAILED")
        if state.active is not ticket:
            return self._out(state, "DELEGATED", "CONTROLLER_COMPLETED_SYNCHRONOUSLY")
        if state.status != "READY" or state.phase != "HANDOFF":
            return self._out(state)
        if accepted is not True:
            if accepted is False:
                # 2026-11-26 官方预警收尾诊断：控制器静默拒绝（无
                # submit_target_rejected 日志的 owns_ticket/pilot 分支）曾让
                # 官方预警候选 SKIPPED 后无任何证据可查。带状态落盘。
                try:
                    from utils.logger_loguru import get_logger
                    _sk = _shop_key(ticket.request.event.scope)
                    get_logger(__name__).warning(
                        "[dispatch] controller_rejected sid={} status={} phase={} epoch_match={} kind={}",
                        _sk[:16] if _sk else "-",
                        state.status, state.phase,
                        state.epoch == ticket.request.scheduler_epoch, ticket.baseline_kind)
                except Exception:
                    pass
                self._record(ticket.request.event, status="CANCELLED")
                state.active, state.phase, state.adapter = None, "", None
                return self._out(state, "SKIPPED", "CONTROLLER_REJECTED")
            return self._pause(state, "ADAPTER_FAILED")
        return self._out(state, "DELEGATED", "EXISTING_CONTROLLER_OWNS_REPLY")

    def owns_ticket(self, ticket):
        """Identity lease for the existing controller adapter, never send permission."""
        self._assert_owner()
        if type(ticket) is not StoreDispatchTicket:
            return False
        state = self._shops.get(_shop_key(ticket.request.event.scope))
        return (state is not None and state.status == "READY" and state.active is ticket
                and state.phase == "HANDOFF" and state.epoch == ticket.request.scheduler_epoch
                and state.scope == ticket.request.event.scope and state.generation == ticket.request.event.generation)

    def complete(self, ticket, outcome):
        self._assert_owner()
        if type(ticket) is not StoreDispatchTicket or type(outcome) is not str or outcome not in _COMPLETIONS:
            return StoreDispatchOutcome("REJECTED", "COMPLETION_UNVERIFIED")
        state = self._shops.get(_shop_key(ticket.request.event.scope))
        if state is None or state.active is not ticket or state.phase not in {"HANDOFF", "HANDOFF_UNVERIFIED"}:
            return StoreDispatchOutcome("REJECTED", "STALE_TICKET")
        if outcome == "UNVERIFIED":
            return self._pause(state, "DELIVERY_UNVERIFIED")
        if state.phase == "HANDOFF_UNVERIFIED" and outcome not in {"COMPLETED", "ANSWER_PRESENT", "NOT_SENT"}:
            return self._out(state, reason="HANDOFF_PENDING")
        event = ticket.request.event
        if outcome == WAITING_BUYER_RECEIPT and not _can_wait_for_buyer_receipt(event):
            return self._out(state, "REJECTED", "COMPLETION_UNVERIFIED")
        status = {"ANSWER_PRESENT": "COMPLETED", SKIPPED_DUPLICATE: "SKIPPED"}.get(outcome, outcome)
        self._record(event, status=status)
        if outcome == WAITING_BUYER_RECEIPT:
            # A snapshot from before this failed pre-send attempt cannot retry it.
            self._pending_retry_after[self._key(event.scope, event.message, event.kind)] = self.clock()
        self._obligation_terminal(ticket, outcome)
        state.active, state.phase, state.adapter = None, "", None
        return self._out(state, reason="CONTROLLER_TERMINAL_OBSERVED")

    def can_release_isolated_handoff(self, ticket):
        """Check ownership of a paused handoff without granting send permission."""
        self._assert_owner()
        if type(ticket) is not StoreDispatchTicket or ticket.request.event.scope.platform not in {"douyin", "pinduoduo"}:
            return False
        state = self._shops.get(_shop_key(ticket.request.event.scope))
        return (state is not None and state.active is ticket and state.status == "PAUSED"
                and state.phase == "HANDOFF_UNVERIFIED")

    def release_isolated_handoff(self, ticket):
        """Release scheduling capacity after the controller checks the durable buyer hold."""
        if not self.can_release_isolated_handoff(ticket):
            return False
        state = self._shops[_shop_key(ticket.request.event.scope)]
        # Keep the original event and its obligation unverified until a receipt.
        state.active, state.phase, state.adapter = None, "", None
        return True

    def expire(self):
        self._assert_owner()
        for state in tuple(self._shops.values()):
            if state.status != "READY":
                continue
            for target, values in tuple(state.queues.items()):
                retained = deque()
                for event in values:
                    if not self._fresh(event.observed_at, self.max_event_age):
                        self._record_unhanded_expiry(event, self.clock())
                        state.reason = "PENDING_PROOF_EXPIRED" if event.pending_reply_verified is True else "QUEUED_CANDIDATE_EXPIRED"
                    else:
                        retained.append(event)
                if retained:
                    state.queues[target] = retained
                else:
                    del state.queues[target]
            state.turns = deque(target for target in state.turns if target in state.queues)
            request = state.active.request if type(state.active) is StoreDispatchTicket else state.active
            if (type(state.active) is StoreFocusRequest and state.phase == "FOCUS"
                    and self.clock() >= state.active.expires_at):
                self.focus_complete(state.active, StoreFocusFailure(state.active, "REQUEST_EXPIRED"))
                request = None
            queued = (event for values in state.queues.values() for event in values)
            if ((request is not None and (not self._fresh(request.event.observed_at, self.max_event_age)
                    or (state.phase not in {"HANDOFF", "HANDOFF_UNVERIFIED"} and self.clock() >= request.expires_at)))
                    or any(not self._fresh(event.observed_at, self.max_event_age) for event in queued)):
                self._pause(state, "EXPIRED")

    def metadata(self, scope):
        self._assert_owner()
        state = self._shops.get(_shop_key(scope))
        return (self._out(state) if state else StoreDispatchOutcome("OFF", "NOT_ARMED")).metadata()

    def registration_sequence(self, scope):
        """Current registration watermark (int | None), no customer data.

        2026-11-26 manual-intervention synthesis needs the watermark to
        register its synthetic official-panel candidate above the cut.
        """
        self._assert_owner()
        state = self._shops.get(_shop_key(scope))
        return state.registration_sequence if state else None

    def diagnostics(self, scope):
        """Bounded lifecycle evidence, without customer IDs or message text."""
        self._assert_owner()
        key = _shop_key(scope)
        state = self._shops.get(key)
        return {"phase": state.phase if state else "", "reason": state.reason if state else "NOT_ARMED",
                "record_count": len(self._records), "record_capacity": self.max_records, "record_scope": "scheduler",
                "transitions": [dict(item) for shop, item in self._transitions if shop == key][-12:]}
