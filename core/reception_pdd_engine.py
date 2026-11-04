"""Opt-in PDD fleet reception over the existing authenticated account engine.

The native browser profile is not an account credential. This module reuses
the old account receiver, durable Inbox ingress and sender, while replacing
its permissive reply handlers with the same fail-closed reply engine used by
native Douyin. No alternate fallback or keyword sender is installed.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
import inspect
import math
import time
import threading
import weakref
from contextvars import ContextVar
from types import SimpleNamespace

from bridge.context import ChannelType, ContextType
from Channel.pinduoduo.pdd_channel import PDDChannel
from core.connection_status import ConnectionState
from core.customer_query import extract_goods_id, extract_customer_question, has_goods_context, is_card_only_context
from core.reception_reply_engine import ReceptionReplyEngine


MODE = "pdd_native_strict_v1"


def _identifier(value):
    return (type(value) is str and value == value.strip() and 0 < len(value) <= 256
            and value.lower() not in {"0", "-1", "none", "null", "undefined", "unknown"}
            and not any(char.isspace() or ord(char) < 32 for char in value))


def _official_message_ids(context):
    kwargs = getattr(context, "kwargs", None)
    ids = getattr(kwargs, "inbox_message_ids", None)
    if ids is not None:
        if (not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= 64
                or not all(_identifier(value) for value in ids)
                or len(set(ids)) != len(ids)):
            return ()
        return tuple(ids)
    value = getattr(kwargs, "msg_id", None)
    return (value,) if _identifier(value) else ()


def _state_writer(context, shop_id, status, **fields):
    from core.inbox_status import update_context_status
    return update_context_status(context, shop_id, status, **fields)


def _sender_factory(shop_id, user_id):
    from Channel.pinduoduo.utils.API.send_message import SendMessage
    return SendMessage(shop_id, user_id, "pinduoduo")


def _parse_send_ack(raw, *, request_id):
    from core.reception_pdd_confirmation import parse_send_ack
    return parse_send_ack(raw, request_id=request_id)


def _confirm_delivery(*args, **kwargs):
    from core.reception_pdd_confirmation import confirm_pdd_delivery
    return confirm_pdd_delivery(*args, **kwargs)


def _review_writer(**fields):
    from core.manual_review import enqueue_review
    return enqueue_review(**fields)


def _policy(shop_id, user_id):
    from core.shop_reply_policy import automatic_reply_allowed
    return automatic_reply_allowed(shop_id, user_id)


def _paused(shop_id, buyer_id, conversation_id):
    from core.conversation_pause import is_paused
    return is_paused(shop_id, buyer_id, conversation_id)


def _record_writer(shop_id, buyer_id, shop_name, text):
    """Default chat-history persistence for delivered replies."""
    from database.chat_record_service import ChatRecordService
    ChatRecordService().add_record(
        shop_key=str(shop_id), shop_name=str(shop_name or ""),
        customer_uid=str(buyer_id), role="assistant", content=str(text or ""))


def _conversation_from_inbox(shop_id, buyer_id, message_ids):
    """Use the same canonical key as the manual-takeover UI, never a name.

    The old kwargs omit conversation_id. Inbox has already persisted the
    receiver's normalized value. Every member of a merged cohort must agree.
    """
    from sqlalchemy import select
    from database.db_manager import db_manager
    from database.models import MessageInbox
    with db_manager.session_scope() as session:
        rows = session.execute(select(MessageInbox.platform_message_id, MessageInbox.conversation_id).where(
            MessageInbox.channel == "pinduoduo", MessageInbox.shop_id == shop_id,
            MessageInbox.buyer_id == buyer_id, MessageInbox.platform_message_id.in_(message_ids))).all()
    conversations = {row[1] for row in rows}
    if (len(rows) != len(message_ids) or {row[0] for row in rows} != set(message_ids)
            or len(conversations) != 1):
        return None
    value = next(iter(conversations))
    return value if _identifier(value) else None


class StrictPddReplyHandler:
    """One terminal handler; every network attempt needs the strict engine.

    A sender exception/ambiguous response is retained as UNKNOWN_SEND_RESULT.
    API success remains SENT_UNVERIFIED until an independent server history
    read matches its exact ticket. Neither an unknown send nor a read retries
    the submission.
    The outer receiver owns official-message Inbox deduplication; the local
    attempted set additionally prevents accidental repeated handler dispatch.
    """

    def __init__(self, shop_id, user_id, *, scope, engine=None, state_writer=None,
                 sender_factory=None, review_writer=None, policy=None, paused=None,
                 event=None, latest=None, conversation_loader=None,
                 ack_parser=None, confirmer=None, submission_timeout=12.0,
                  confirmed_delivery=False, receipt_guard=None, pending_context=None,
                  pending_reverify=None, context_done=None, claim_backed=False, candidate_latest=None,
                  binding_guard=None, seller_guard=None, record_writer=None):
        if not all(_identifier(value) for value in (shop_id, user_id)):
            raise ValueError("PDD_ACCOUNT_IDENTITY_INVALID")
        self.shop_id, self.user_id = shop_id, user_id
        self.scope = scope
        self.engine = engine if engine is not None else ReceptionReplyEngine()
        self.state_writer = state_writer or _state_writer
        self.sender_factory = sender_factory or _sender_factory
        self.review_writer = review_writer or _review_writer
        self.policy = policy or _policy
        self.paused = paused or _paused
        self.event = event or (lambda **fields: None)
        self._attempted = set()
        self._processing = set()
        self._latest_local = {}
        self._latest = latest
        self.receipt_guard = receipt_guard
        self.pending_context = pending_context or (lambda context: False)
        self.pending_reverify = pending_reverify
        self.context_done = context_done or (lambda context: None)
        self.claim_backed = claim_backed is True
        self.candidate_latest = candidate_latest
        self.binding_guard = binding_guard
        self.seller_guard = seller_guard
        self.record_writer = record_writer or _record_writer
        self._reserved_message = None
        self._in_flight = False
        self._submission_done = asyncio.Event()
        self._submission_done.set()
        self.ack_parser = ack_parser or _parse_send_ack
        self.confirmer = confirmer or _confirm_delivery
        self.submission_timeout = max(0.01, min(float(submission_timeout), 20.0))
        # True  = the production factory: a submitted message must be
        #          independently proven in server history; an unproven submission
        #          trips the one-shot reservation and halts the shop (no repeat).
        # False = existing standalone compatibility: independent confirmation
        #          is not requested, so a resolved HTTP result is the terminal
        #          verdict. Per-message idempotency is already held
        #          by the inbound DB duplicate guard and ``_attempted``; a
        #          resolved result therefore releases the reservation and keeps
        #          the shop receiving instead of going silent after the first
        #          reply. Only an indeterminate exception still trips.
        self.confirmed_delivery = confirmed_delivery is True
        self.conversation_loader = conversation_loader or _conversation_from_inbox

    def can_handle(self, context):
        return getattr(context, "channel_type", None) == ChannelType.PINDUODUO

    def _scope(self):
        value = self.scope()
        return value if isinstance(value, Mapping) else {}

    def _allowed(self, scope, buyer_id, conversation_id, *, own_reservation=None):
        dispatch_held = (scope.get("unverified_dispatch") is True or self._reserved_message is not None)
        return (scope.get("ready") is True and scope.get("enabled") is True
                and (not dispatch_held or (own_reservation is not None and own_reservation == self._reserved_message))
                and self.policy(self.shop_id, self.user_id) is True
                and self.paused(self.shop_id, buyer_id, conversation_id) is False)

    def _is_latest(self, buyer_id, message_id):
        # A receipt sequence suppresses a stale candidate after another
        # official inbound delivery. It does not claim server history order.
        value = self._latest(buyer_id) if self._latest is not None else self._latest_local.get(buyer_id)
        return value == message_id

    def _candidate_current(self, context, buyer_id, message_id):
        if self.pending_context(context):
            return True  # A private fresh-tail proof is checked separately.
        if self.candidate_latest is not None:
            return self.candidate_latest(context, buyer_id, message_id) is True
        return self._is_latest(buyer_id, message_id)

    def _stale_reason(self, context, default):
        return ("SELLER_OUTBOUND_NEWER" if self.seller_guard is not None
                and self.seller_guard(context) is False else default)

    async def _wait_for_in_flight(self):
        # A new inbound stays queued while the previous one is being verified;
        # it must not vanish merely because the one-shot reservation is busy.
        while self._reserved_message is not None and self._in_flight:
            try:
                await asyncio.wait_for(self._submission_done.wait(), self.submission_timeout + 0.5)
            except asyncio.TimeoutError:
                return False
        return True

    def _write(self, context, status, **fields):
        return self.state_writer(context, self.shop_id, status, **fields)

    @staticmethod
    def _is_goods_card_context(context, source):
        if getattr(context, "type", None) == ContextType.GOODS_CARD:
            return True
        text = str(source or "").strip()
        if text.startswith("{") and "goods_id" in text:
            return True
        return False

    def _after_delivered(self, context, metadata, buyer_id, reply_text):
        """Best-effort bookkeeping after a buyer-visible reply was committed.

        1) Persist the assistant reply into chat history so the workspace shows
           what the AI actually sent (the strict engine previously only wrote
           Inbox status). 2) Clear same-burst non-text siblings (product cards,
           images, videos) that arrived with the answered text but are context,
           not questions, so they stop counting as pending. Never raises into
           the send flow — delivery already happened.
        """
        text = str(reply_text or "")
        try:
            kwargs = getattr(context, "kwargs", None)
            shop_name = str(
                metadata.get("shop_name")
                or getattr(kwargs, "shop_name", "")
                or ""
            )
            if text:
                self.record_writer(self.shop_id, buyer_id, shop_name, text)
        except Exception as exc:
            self.event(phase="BOOKKEEPING", reason="chat_record_failed")
        if self.claim_backed:
            return  # Unclaimed siblings must never be rewritten by legacy bookkeeping.
        try:
            from core.inbox_status import mark_same_burst_sibling_replied
            mark_same_burst_sibling_replied(
                context, self.shop_id, window_seconds=120,
                reply_status="SENT_UNVERIFIED",
            )
        except Exception:
            pass


    def _hold(self, context, source, buyer_id, reason, candidate=""):
        # Candidate remains visible in the existing manual review queue.
        try:
            self._write(context, "RECEIVED", last_error="pdd_strict:" + reason[:120])
            self.review_writer(shop_id=self.shop_id, buyer_uid=buyer_id,
                question=source, ai_reply=candidate, reason="pdd_strict:" + reason[:120],
                shop_name=str(getattr(getattr(context, "kwargs", None), "shop_name", "") or ""))
        except Exception:
            pass
        self.event(phase="HELD", reason=reason, draft_available=bool(candidate))

    async def handle(self, context, metadata):
        kwargs = getattr(context, "kwargs", None)
        ids = _official_message_ids(context)
        message_id = ids[-1] if ids else ""
        buyer_id = str(getattr(kwargs, "from_uid", "") or "")
        if (not all(_identifier(value) for value in (message_id, buyer_id))
                or not self.can_handle(context)
                or getattr(kwargs, "shop_id", None) != self.shop_id
                or getattr(kwargs, "user_id", None) != self.user_id
                or getattr(kwargs, "from_user", None) != "user"
                or getattr(kwargs, "to_user", None) != "mall_cs"
                or getattr(kwargs, "to_uid", None) != self.shop_id):
            self.context_done(context)
            return True
        if any(value in self._processing for value in ids):
            return True  # The first dispatch still owns this exact context/proof.
        if any(value in self._attempted for value in ids):
            self.context_done(context)
            return True
        # Reserve before the first possible pending revalidation await; duplicate
        # dispatches cannot both refresh/generate this same official cohort.
        self._processing.update(ids)
        try:
            if self.receipt_guard is not None and self.receipt_guard(context, ids) is not True:
                if not self.pending_context(context):
                    if (self._stale_reason(context, "") == "SELLER_OUTBOUND_NEWER"
                            and self.binding_guard is not None and self.binding_guard(context, ids) is True):
                        self._hold(context, str(getattr(context, "content", "") or ""), buyer_id,
                            "SELLER_OUTBOUND_NEWER")
                    return True
                if self.pending_reverify is None or await self.pending_reverify(context) is not True:
                    self._hold(context, str(getattr(context, "content", "") or ""), buyer_id,
                        self._stale_reason(context, "PENDING_FRESH_PROOF_UNVERIFIED"))
                    return True
                if self.receipt_guard(context, ids) is not True:
                    if self._stale_reason(context, "") == "SELLER_OUTBOUND_NEWER":
                        self._hold(context, str(getattr(context, "content", "") or ""), buyer_id,
                            "SELLER_OUTBOUND_NEWER")
                    return True
            if len(self._latest_local) >= 10000 and buyer_id not in self._latest_local:
                self.event(phase="HELD", reason="BUYER_OBSERVATION_LIMIT")
                return True
            if not self.pending_context(context):
                self._latest_local[buyer_id] = message_id
            return await self._handle(context, metadata)
        finally:
            self._processing.difference_update(ids)
            self.context_done(context)

    async def _handle(self, context, metadata):
        kwargs = getattr(context, "kwargs", None)
        buyer_id = str(getattr(kwargs, "from_uid", "") or "")
        official_ids = _official_message_ids(context)
        msg_id = official_ids[-1] if official_ids else ""
        source = str(getattr(context, "content", "") or "").strip()
        conversation_id = str(getattr(kwargs, "conversation_id", "") or "")
        if (not self.can_handle(context)
                or getattr(kwargs, "shop_id", None) != self.shop_id
                or getattr(kwargs, "user_id", None) != self.user_id
                or not all(_identifier(value) for value in (buyer_id, msg_id))
                or any(str(metadata.get(key) or expected) != expected for key, expected in
                       (("shop_id", self.shop_id), ("user_id", self.user_id), ("from_uid", buyer_id)))):
            self.event(phase="HELD", reason="CONTEXT_SCOPE_MISMATCH")
            return True
        try:
            conversation_id = self.conversation_loader(self.shop_id, buyer_id, official_ids)
            if not _identifier(conversation_id):
                self._hold(context, source, buyer_id, "INBOX_CONVERSATION_UNVERIFIED")
                return True
            arrival = self._scope()
            if arrival.get("ready") is not True or arrival.get("enabled") is not True:
                return True
            if not await self._wait_for_in_flight():
                return True
            initial = self._scope()
            if initial.get("generation") != arrival.get("generation"):
                self._hold(context, source, buyer_id, "SCOPE_CHANGED_WHILE_QUEUED")
                return True
            if not self._allowed(initial, buyer_id, conversation_id):
                return True
            if not self._candidate_current(context, buyer_id, msg_id):
                self._hold(context, source, buyer_id, self._stale_reason(context, "NEWER_INBOUND_RECEIVED"))
                return True
            if context.type != ContextType.TEXT or not source:
                # A product card is context (buyers usually follow with text),
                # not a standalone question: skip it so it never counts as
                # pending and never opens a manual review. Images/videos that
                # the AI cannot read are still held for a human.
                if self._is_goods_card_context(context, source):
                    self._write(context, "SKIPPED", last_error="pdd_strict:goods_card_context")
                    self.event(phase="SKIPPED", reason="GOODS_CARD_CONTEXT")
                    return True
                self._hold(context, source, buyer_id, "TEXT_REPLY_ONLY")
                return True
            # 合并后的纯卡片消息类型是 TEXT（卡片+文字拼成一条），上面的
            # 类型分支挡不住。卡片只是上下文，买家随后才发问题，这里不建
            # 人工复核，避免买家每点一次商品就堆一条待处理。
            if is_card_only_context(source):
                self._write(context, "SKIPPED", last_error="pdd_strict:goods_card_context")
                self.event(phase="SKIPPED", reason="GOODS_CARD_CONTEXT")
                return True
            if msg_id in self._attempted:
                return True
            if len(self._attempted) >= 10000:
                self._hold(context, source, buyer_id, "ATTEMPT_LEDGER_LIMIT")
                return True
            written = self._write(context, "PROCESSING", last_error="pdd_strict:generating")
            if type(written) is not int or written != len(official_ids):
                self.event(phase="HELD", reason="INBOX_RESERVATION_UNAVAILABLE")
                return True
            snapshot = SimpleNamespace(platform="pinduoduo", platform_label="拼多多",
                session_id=initial.get("session_id", ""), shop_id=self.shop_id,
                operator_id=self.user_id, customer_uid=buyer_id, conversation_id=conversation_id,
                message_id=msg_id, source_text=source, identity_verified=True,
                ai_enabled=True, auto_reply_enabled=True,
                shop_name=str(getattr(kwargs, "shop_name", "") or ""),
                # 买家发的卡片里带着官方商品ID。写死空会让知识库退化成
                # 全店检索，模型只能答「详情页没标注」并反问是哪一款。
                goods_id=extract_goods_id(source),
                history=(), knowledge_context="", policy_context="")
            job = SimpleNamespace(snapshot=snapshot, metadata={"ai_enabled": True, "auto_reply_enabled": True})
            result = self.engine(job)
            if inspect.isawaitable(result):
                result = await result
            if (not isinstance(result, Mapping)
                    or result.get("may_auto_send") is not True or result.get("reason") != "ready"
                    or not isinstance(result.get("text"), str) or not result["text"].strip()):
                self._hold(context, source, buyer_id,
                    str(result.get("reason") or "ENGINE_RESULT_INVALID") if isinstance(result, Mapping) else "ENGINE_RESULT_INVALID",
                    result.get("text", "") if isinstance(result, Mapping) and isinstance(result.get("text"), str) else "")
                return True
            if not await self._wait_for_in_flight():
                self._hold(context, source, buyer_id, "PREVIOUS_SUBMISSION_PENDING", result["text"])
                return True
            if self.pending_context(context):
                if self.pending_reverify is None or await self.pending_reverify(context) is not True:
                    self._hold(context, source, buyer_id,
                        self._stale_reason(context, "PENDING_FRESH_PROOF_UNVERIFIED"), result["text"])
                    return True
            current = self._scope()
            if (current.get("generation") != initial.get("generation")
                    or not self._allowed(current, buyer_id, conversation_id)
                    or self.receipt_guard is not None and self.receipt_guard(context, official_ids) is not True
                    or not self._candidate_current(context, buyer_id, msg_id)):
                self._hold(context, source, buyer_id, self._stale_reason(context, "SCOPE_CHANGED"), result["text"])
                return True
            # Persist ambiguity before the network call. A crash never creates
            # a locally retryable send; this message is not re-enqueued here.
            written = self._write(context, "PROCESSING", reply_status="UNKNOWN_SEND_RESULT",
                                  last_error="pdd_strict:send_reserved")
            if type(written) is not int or written != len(official_ids):
                self.event(phase="HELD", reason="INBOX_SEND_RESERVATION_UNAVAILABLE")
                return True
            self._attempted.update(official_ids)
            self._reserved_message = msg_id
            self._in_flight = True
            self._submission_done.clear()
            cancelled = threading.Event()
            finalized = False
            self.event(phase="SENDING", reason="ONE_ATTEMPT", in_flight=True, unverified_dispatch=False)
            try:
                def binding_current():
                    guard = self.binding_guard if self.binding_guard is not None else self.receipt_guard
                    if guard is not None and guard(context, official_ids) is not True:
                        return False
                    final = self._scope()
                    allowed = (not cancelled.is_set() and self._in_flight
                        and final.get("generation") == initial.get("generation")
                        and self._allowed(final, buyer_id, conversation_id, own_reservation=msg_id))
                    # Policy/registry checks can themselves block. A timeout
                    # or stop that arrived during them must still win before
                    # entering the ordinary HTTP sender.
                    fresh = self._scope()
                    return (allowed and not cancelled.is_set() and self._in_flight
                        and fresh.get("generation") == initial.get("generation")
                        and fresh.get("ready") is True and fresh.get("enabled") is True
                        and (guard is None or guard(context, official_ids) is True)
                        and not cancelled.is_set() and self._in_flight)

                def may_submit():
                    # Freshness authorizes only the next irreversible submission.
                    # Own outbox echoes/new inbound after that point cannot undo
                    # an already submitted ticket's independent confirmation.
                    return (binding_current()
                        and (self.receipt_guard is None or self.receipt_guard(context, official_ids) is True)
                        and self._candidate_current(context, buyer_id, msg_id)
                        and binding_current()
                        and (self.receipt_guard is None or self.receipt_guard(context, official_ids) is True)
                        and self._candidate_current(context, buyer_id, msg_id))

                def send_once():
                    # Recheck inside the executor immediately before the
                    # actual network call; a queued executor job is not a
                    # permission to send after the operator pressed stop.
                    if not may_submit():
                        return {"strict_not_submitted": True}
                    sender = self.sender_factory(self.shop_id, self.user_id)
                    if not may_submit():
                        return {"strict_not_submitted": True}
                    ticket_sender = getattr(sender, "send_text_ticket", None)
                    if not self.confirmed_delivery:
                        # Standalone compatibility channel:
                        # submit once, no independent server-history proof. The
                        # non-retrying ticket sender is preferred when present;
                        # otherwise fall back to the legacy sender.
                        if callable(ticket_sender):
                            ticket = ticket_sender(buyer_id, result["text"], is_current=may_submit)
                            if isinstance(ticket, Mapping) and ticket.get("not_submitted") is True:
                                return {"strict_not_submitted": True}
                            return {"best_effort_raw": ticket.get("raw")
                                    if isinstance(ticket, Mapping) else None}
                        return {"legacy_raw": sender.send_text(buyer_id, result["text"])}
                    if not callable(ticket_sender):
                        # Compatibility for injected legacy transports. This
                        # branch can never produce a confirmed receipt.
                        return {"legacy_raw": sender.send_text(buyer_id, result["text"])}
                    ticket = ticket_sender(buyer_id, result["text"], is_current=may_submit)
                    if isinstance(ticket, Mapping) and ticket.get("not_submitted") is True:
                        return {"strict_not_submitted": True}
                    if (not isinstance(ticket, Mapping)
                            or (ticket.get("shop_id"), ticket.get("user_id"), ticket.get("buyer_id"))
                               != (self.shop_id, self.user_id, buyer_id)
                            or not isinstance(ticket.get("operator_name"), str)
                            or not ticket["operator_name"].strip()):
                        return {"reason": "SUBMISSION_TICKET_INVALID"}
                    ack = self.ack_parser(ticket.get("raw"), request_id=ticket.get("request_id"))
                    if not isinstance(ack, Mapping) or ack.get("state") != "ACK":
                        return {"raw": ticket.get("raw"), "reason": "SUBMISSION_ACK_UNVERIFIED"}
                    server_id = ack.get("server_message_id")
                    if not _identifier(server_id):
                        return {"reason": "SUBMISSION_SERVER_ID_INVALID"}
                    if not binding_current():
                        return {"server_message_id": server_id, "reason": "SUBMISSION_SCOPE_CHANGED"}
                    from core.reception_pdd_confirmation import bind_submitted_text
                    submission = bind_submitted_text(ticket, shop_id=self.shop_id, user_id=self.user_id,
                        buyer_id=buyer_id, text=result['text'])
                    if submission is None or submission.server_message_id != server_id:
                        return {"server_message_id": server_id, "reason": "SUBMISSION_TICKET_INVALID"}
                    proof = self.confirmer(self.shop_id, self.user_id, buyer_id, server_id,
                        operator_name=ticket["operator_name"], is_current=binding_current, submission=submission)
                    return {"raw": ticket.get("raw"), "server_message_id": server_id,
                            "confirmed": isinstance(proof, Mapping) and proof.get("state") == "CONFIRMED"
                                and proof.get("server_message_id") == server_id,
                            "reason": "SERVER_HISTORY_CONFIRMED" if isinstance(proof, Mapping)
                                and proof.get("state") == "CONFIRMED" else "SERVER_HISTORY_UNVERIFIED"}

                outcome = await asyncio.wait_for(asyncio.to_thread(send_once), self.submission_timeout)
                if isinstance(outcome, Mapping) and outcome.get("strict_not_submitted") is True:
                    written = self._write(context, "RECEIVED", reply_status="NOT_SENT",
                                          last_error="pdd_strict:changed_before_network")
                    if type(written) is int and written == len(official_ids):
                        self._reserved_message = None
                        self.event(phase="HELD", reason="CHANGED_BEFORE_NETWORK", in_flight=False,
                                   unverified_dispatch=False)
                        finalized = True
                    return True
                if (isinstance(outcome, Mapping) and outcome.get("confirmed") is True
                        and binding_current()):
                    written = self._write(context, "REPLIED", reply_status="VERIFIED",
                        reply_message_id=outcome["server_message_id"], last_error=None)
                    if type(written) is int and written == len(official_ids) and binding_current():
                        self._reserved_message = None
                        self._after_delivered(context, metadata, buyer_id, result["text"])
                        self.event(phase="CONFIRMED", reason="SERVER_HISTORY_CONFIRMED",
                                   in_flight=False, unverified_dispatch=False)
                        finalized = True
                        return True
                best_effort = (not self.confirmed_delivery
                    and isinstance(outcome, Mapping)
                    and ("best_effort_raw" in outcome or "legacy_raw" in outcome))
                response = (outcome.get("best_effort_raw") or outcome.get("legacy_raw")
                            or outcome.get("raw")) if isinstance(outcome, Mapping) else None
                success = (isinstance(response, Mapping) and response.get("success") is True
                           and not (isinstance(response.get("result"), Mapping)
                                    and response["result"].get("error_code") not in (None, 0)))
                reply_id = outcome.get("server_message_id") if isinstance(outcome, Mapping) else None
                if best_effort and success:
                    from Message.handlers.ai_handler import AIReplyHandler
                    reply_id = AIReplyHandler._extract_reply_message_id(response)
                if best_effort:
                    # Best-effort channel: a resolved HTTP result is terminal.
                    # Per-message idempotency is already held by the inbound DB
                    # duplicate guard and ``_attempted`` (a same inbound id never
                    # re-enters generation), so releasing the one-shot
                    # reservation here keeps the shop receiving later messages
                    # instead of going silent after the first reply. The stored
                    # status stays honest: SENT_UNVERIFIED on success, FAILED on
                    # a definite negative. Only an indeterminate exception keeps
                    # the trip (handled in finally).
                    if success:
                        written = self._write(context, "REPLIED",
                            reply_status="SENT_UNVERIFIED",
                            reply_message_id=reply_id,
                            last_error="pdd_strict:send_unverified_no_retry")
                        if self.claim_backed and (type(written) is not int or written != len(official_ids)):
                            return True
                        self._after_delivered(context, metadata, buyer_id, result["text"])
                        self._reserved_message = None
                        finalized = True
                        self.event(phase="SEND_UNVERIFIED", reason="DELIVERED_UNVERIFIED_NO_RETRY",
                                   in_flight=False, unverified_dispatch=False)
                    else:
                        # Definite failure: the message was not delivered. Mark
                        # FAILED for manual/retry handling and release the
                        # reservation so a single failed send cannot disable the
                        # whole shop; a confirmed failure is not an uncertain
                        # dispatch and needs no duplicate-send trip.
                        written = self._write(context, "FAILED",
                            reply_status="UNKNOWN_SEND_RESULT",
                            last_error="pdd_strict:send_failed_reservation_released")
                        if self.claim_backed and (type(written) is not int or written != len(official_ids)):
                            return True
                        self._reserved_message = None
                        finalized = True
                        self.event(phase="SEND_FAILED", reason="SUBMISSION_FAILED",
                                   in_flight=False, unverified_dispatch=False)
                else:
                    # Strict channel: every non-CONFIRMED result leaves the
                    # one-shot reservation held; ``finalized`` stays False so the
                    # finally block trips unverified_dispatch and halts the shop
                    # until an operator verifies/clears it.
                    self._write(context, "REPLIED" if success else "FAILED",
                        reply_status="SENT_UNVERIFIED" if success else "UNKNOWN_SEND_RESULT",
                        reply_message_id=reply_id, last_error="pdd_strict:send_unverified_no_retry")
                    if success:
                        self._after_delivered(context, metadata, buyer_id, result["text"])
            except asyncio.CancelledError:
                # A stopped executor may still have submitted. Persist and
                # expose uncertainty before allowing the worker to shut down.
                cancelled.set()
                raise
            except Exception:
                pass
            finally:
                cancelled.set()
                self._in_flight = False
                if not finalized:
                    self.event(phase="SEND_UNVERIFIED", reason="NO_VERIFIED_RESULT",
                               in_flight=False, unverified_dispatch=True)
                self._submission_done.set()
            return True
        except Exception:
            # A terminal strict handler never falls through to a permissive
            # handler, regenerates a fallback or attempts a second send.
            if msg_id not in self._attempted:
                self._hold(context, source, buyer_id, "STRICT_HANDLER_ERROR")
            else:
                self.event(phase="HELD", reason="STRICT_HANDLER_ERROR", unverified_dispatch=True)
            return True


class StrictPddReceptionChannel(PDDChannel):
    """Existing PDD transport with a single strict, account-bound consumer."""

    def __init__(self, shop_id, user_id, *, session_id="", engine_factory=None,
                 reply_policy=None, claim_session_factory=None, pending_owner=None,
                 pending_discovery=None, pending_tail=None, pending_runtime_factory=None,
                 confirmed_delivery=False, **kwargs):
        if not all(_identifier(value) for value in (shop_id, user_id)):
            raise ValueError("PDD_ACCOUNT_IDENTITY_INVALID")
        super().__init__(**kwargs)
        self.reception_mode = MODE
        self._strict_shop, self._strict_user = shop_id, user_id
        self._strict_sid = session_id
        self._strict_lock = threading.RLock()
        self._strict_enabled = False
        self._strict_generation = 1
        self._strict_ack = False
        self._strict_terminal = None
        self._strict_stopped = False
        self._strict_event = {"phase": "STARTING", "reason": "AUTH_PENDING",
                              "unverified_dispatch": False, "in_flight": False}
        self._strict_engine_factory = engine_factory or ReceptionReplyEngine
        self._strict_reply_policy = reply_policy
        self._strict_confirmed_delivery = confirmed_delivery is True
        self._strict_latest = {}
        self._strict_seller_ids = {}
        self._strict_owner = object()
        self._strict_mws_socket, self._strict_mws_epoch = None, 0
        self._strict_titan_socket, self._strict_titan_epoch = None, 0
        self._strict_loss_seq, self._strict_loss_reason = 0, ""
        self._strict_retired_socket = None
        self._strict_receipt_serial, self._strict_receipt_cut = 0, 0
        self._strict_context_receipts = {}
        self._strict_receipt_context = ContextVar("pdd_native_receipt", default=None)
        self._strict_receipt_enforced = False
        self._strict_handler = None
        self._claim_sessions = claim_session_factory
        self._pending_owner = pending_owner
        self._pending_discovery, self._pending_tail = pending_discovery, pending_tail
        self._pending_runtime_factory = pending_runtime_factory
        self._claim_gate, self._claim_generation, self._claim_owner = None, None, None
        self._context_claims, self._pending_contexts = {}, {}
        self._pending_run, self._pending_runtime, self._pending_monitor_task = None, None, None
        self._pending_loop, self._pending_queue, self._pending_operator = None, None, ""

    def set_reply_enabled(self, enabled):
        with self._strict_lock:
            self._stop_pending_run()
            self._strict_generation += 1
            self._strict_enabled = enabled is True
            if enabled is True:
                self._strict_receipt_cut = self._strict_receipt_serial
                self._strict_context_receipts.clear()
                self._strict_latest.clear()

    def _reception_titan_authenticated(self, websocket):
        with self._strict_lock:
            if (self.titan_ws is not websocket or self._is_ws_closed(websocket)
                    or not self._strict_ack or self.ws is not self._strict_mws_socket):
                return
            if self._strict_enabled:
                self._strict_loss_seq += 1
                self._strict_loss_reason = "PDD_TITAN_REPLACED_UNKNOWN"
                self._strict_enabled = False
                self._strict_generation += 1
            self._strict_titan_socket = websocket
            self._strict_titan_epoch += 1

    def _reception_titan_retired(self, websocket, reason):
        with self._strict_lock:
            if self.titan_ws is not websocket:
                return  # A late old socket cannot retire the replacement.
            known = {"stream_ended": "PDD_TITAN_STREAM_ENDED",
                     "ConnectionClosedOK": "PDD_TITAN_CONNECTION_CLOSED",
                     "ConnectionClosedError": "PDD_TITAN_CONNECTION_CLOSED"}
            self._strict_loss_seq += 1
            self._strict_loss_reason = known.get(reason, "PDD_TITAN_AUTH_FAILED" if
                reason in {"auth_timeout", "auth_failed", "auth_not_confirmed"}
                else "PDD_TITAN_UNAVAILABLE")
            self._strict_retired_socket = websocket
            self._strict_enabled = False
            self._strict_generation += 1

    def recovery_snapshot(self):
        meta = self.reception_metadata()
        with self._strict_lock:
            handler = self._strict_handler
            mws = (meta.get("identity_verified") is True and self._strict_mws_epoch > 0
                   and self.ws is self._strict_mws_socket)
            titan = (self._strict_titan_epoch > 0 and self.titan_ws is self._strict_titan_socket)
            idle = (handler is not None and not handler._processing and not handler._in_flight
                    and handler._reserved_message is None and handler._submission_done.is_set()
                    and not self._pending_busy())
            return {"owner": self._strict_owner, "generation": self._strict_generation,
                "handler": handler, "engine": getattr(handler, "engine", None),
                "mws_socket": self._strict_mws_socket, "mws_epoch": self._strict_mws_epoch,
                "mws_continuous": mws, "titan_epoch": self._strict_titan_epoch,
                "loss_sequence": self._strict_loss_seq, "loss_reason": self._strict_loss_reason,
                "retired_closed": self._strict_retired_socket is not None
                    and self._is_ws_closed(self._strict_retired_socket),
                "ready": mws and titan and meta.get("ready") is True,
                "enabled": self._strict_enabled, "idle": idle,
                "unverified_dispatch": meta.get("unverified_dispatch") is True,
                "in_flight": meta.get("in_flight") is True,
                "terminal": meta.get("phase") in {"AUTH_EXPIRED", "FAILED", "STOPPED"}}

    def arm_reply_if_current(self, generation, titan_epoch, is_current):
        with self._strict_lock:
            before = self.recovery_snapshot()
            if (before["generation"] != generation or before["titan_epoch"] != titan_epoch
                    or not before["ready"] or not before["idle"]
                    or before["unverified_dispatch"] or before["in_flight"]
                    or before["terminal"] or is_current() is not True):
                return False
            after = self.recovery_snapshot()
            if (after["generation"] != generation or after["titan_epoch"] != titan_epoch
                    or not after["ready"] or not after["idle"] or after["unverified_dispatch"]
                    or after["in_flight"] or after["terminal"]):
                return False
            self.set_reply_enabled(True)  # Atomic new generation and ingress cut.
            return True

    def _reception_capture_frame(self, source, websocket, *, preloaded=False):
        # Called synchronously at physical receipt, before ACK awaits/semaphore.
        # Handshake-buffered frames have no original receipt and cannot be armed.
        if preloaded:
            return None
        with self._strict_lock:
            physical = ((source == "m_ws" and websocket is self.ws is self._strict_mws_socket)
                or (source == "titan" and websocket is self.titan_ws is self._strict_titan_socket))
            if not physical:
                return None
            self._strict_receipt_serial += 1
            meta = self.reception_metadata()
            return (self._strict_owner, self._strict_mws_epoch, self._strict_titan_epoch,
                    self._strict_generation, self._strict_receipt_serial, source, websocket,
                    meta.get("ready") is True and meta.get("enabled") is True)

    def _reception_bind_receipt(self, coroutine, stamp):
        async def run():
            token = self._strict_receipt_context.set(stamp)
            try:
                return await coroutine
            finally:
                self._strict_receipt_context.reset(token)
        return run()

    def _receipt_current(self, stamp):
        if not isinstance(stamp, tuple) or len(stamp) != 8:
            return False
        return (stamp[0] is self._strict_owner and stamp[1] == self._strict_mws_epoch
            and stamp[2] == self._strict_titan_epoch and stamp[3] == self._strict_generation
            and stamp[4] > self._strict_receipt_cut and stamp[7] is True and self._strict_enabled
            and ((stamp[5] == "m_ws" and stamp[6] is self.ws is self._strict_mws_socket)
                 or (stamp[5] == "titan" and stamp[6] is self.titan_ws is self._strict_titan_socket)))

    def _remember_receipts(self, context, receipts):
        key = id(context)
        def removed(reference):
            with self._strict_lock:
                held = self._strict_context_receipts.get(key)
                if held is not None and held[0] is reference:
                    self._strict_context_receipts.pop(key, None)
        try:
            reference = weakref.ref(context, removed)
        except TypeError:
            reference = lambda: context  # Bounded compatibility for injected contexts.
        self._strict_context_receipts[key] = (reference, tuple(receipts))

    def _held_receipts(self, context):
        held = self._strict_context_receipts.get(id(context))
        return held[1] if held is not None and held[0]() is context else ()

    def _receipts_admitted(self, context, message_ids):
        with self._strict_lock:
            meta = self.reception_metadata()
            held = self._held_receipts(context)
            return (meta.get("ready") is True and meta.get("enabled") is True
                and bool(message_ids) and tuple(mid for mid, _ in held) == tuple(message_ids)
                and all(self._receipt_current(stamp) for _, stamp in held))

    def _merge_contexts_for_queue(self, key, contexts):
        merged = super()._merge_contexts_for_queue(key, contexts)
        with self._strict_lock:
            originals = contexts
            if self._claim_sessions is not None:
                texts = [item for item in contexts if item.type == ContextType.TEXT]
                if texts:
                    for item in contexts:
                        if item.type != ContextType.TEXT:
                            self._claim_write(item, self._strict_shop, "SKIPPED")
                    originals = texts
                    ids = tuple(mid for item in originals for mid in _official_message_ids(item))
                    merged = self._copy_context(merged, content=merged.content, context_type=ContextType.TEXT,
                        msg_id=ids[-1], inbox_message_ids=list(ids))
                records = [self._claims_for(item) for item in originals]
                if records and all(record is not None for record in records):
                    gate = records[0]["gate"]
                    permits = tuple(p for record in records for p in record["permits"])
                    owners = tuple(item for item, record in zip(originals, records) for _ in record["permits"])
                    if (all(record["gate"] is gate for record in records)
                            and gate.rebind_cohort(permits, contexts=owners, context=merged,
                                owner=self._strict_owner, generation=self._strict_generation)):
                        self._remember_claims(merged, gate, permits)
                        merged_claim = self._claims_for(merged)
                        merged_claim["recency_id"] = _official_message_ids(contexts[-1])[-1]
                        merged_claim["recency_ids"] = tuple(mid for item in contexts for mid in _official_message_ids(item))
                        merged_claim["cohort_receipts"] = tuple(pair for item in contexts for pair in self._held_receipts(item))
            receipts = tuple(pair for context in originals for pair in self._held_receipts(context))
            if tuple(mid for mid, _ in receipts) == _official_message_ids(merged):
                self._remember_receipts(merged, receipts)
        return merged

    def _record_strict_event(self, **fields):
        with self._strict_lock:
            self._strict_event.update(fields)

    def reception_metadata(self):
        with self._strict_lock:
            state = self.status_manager.get_status(self._strict_shop, self._strict_user)
            authenticated = (self._strict_ack is True and state is not None
                and state.state == ConnectionState.CONNECTED and self.ws is not None
                and not self._is_ws_closed(self.ws))
            ready = (authenticated and state.titan_state == "AUTH_OK"
                     and self.titan_ws is not None and not self._is_ws_closed(self.titan_ws))
            terminal = self._strict_terminal
            if terminal is None and state is not None and state.state == ConnectionState.ERROR:
                terminal = (("AUTH_EXPIRED", "PDD_AUTH_EXPIRED") if
                    "AUTH_EXPIRED" in str(state.last_error or "").upper()
                    else ("FAILED", "PDD_CONNECTION_FAILED"))
            if terminal is None and state is not None and state.titan_state in {"AUTH_FAILED", "AUTH_TIMEOUT"}:
                terminal = ("FAILED", "PDD_SOURCE_" + state.titan_state)
            if terminal is None and (self._strict_stopped or (state is not None and state.state == ConnectionState.DISCONNECTED)):
                terminal = ("STOPPED", "PDD_CONNECTION_STOPPED")
            if terminal is not None:
                ready = False
                phase, reason = terminal
            elif ready:
                phase, reason = ("RUNNING" if self._strict_enabled else "MONITORING"), "READY"
            elif state is not None and state.state == ConnectionState.RECONNECTING:
                phase, reason = "RECONNECTING", "PDD_RECONNECTING"
            else:
                phase = "AUTHENTICATED_SOURCE_PENDING" if authenticated else "STARTING"
                reason = "PDD_BUSINESS_SOURCE_NOT_READY"
            if not ready and self._strict_enabled:
                self._strict_enabled = False
                self._strict_generation += 1
            return {**self._strict_event, "session_id": self._strict_sid,
                "ready": ready, "identity_verified": authenticated,
                "enabled": self._strict_enabled, "generation": self._strict_generation,
                "last_reply_phase": self._strict_event.get("phase", ""),
                "last_reply_reason": self._strict_event.get("reason", ""),
                "phase": phase, "reason": reason,
                **({"pending_replies": self._pending_runtime.metadata()} if self._pending_runtime is not None else {})}

    def _titan_register_enabled(self, shop_id):
        return str(shop_id) == self._strict_shop

    def _owner_scope(self):
        """RAM identity only; the adapter callback never calls Qt methods."""
        if self._pending_owner is None:
            return None
        try:
            value = self._pending_owner(self)
            return value if type(value) is tuple and len(value) == 6 and all(x is not None for x in value) else None
        except Exception:
            return None

    @staticmethod
    def _same_refs(left, right):
        return (type(left) is tuple and type(right) is tuple and len(left) == len(right)
                and all(a is b for a, b in zip(left, right)))

    def _claim_current(self, generation, expected_owner=None):
        with self._strict_lock:
            before = (not self._strict_stopped and generation == self._strict_generation)
            owner = self._owner_scope()
            return (before and owner is not None and self._same_refs(owner, expected_owner)
                    and not self._strict_stopped
                    and generation == self._strict_generation)

    def _gate(self):
        if self._claim_sessions is None:
            return None
        with self._strict_lock:
            generation = self._strict_generation
            if self._claim_generation != generation:
                owner = self._owner_scope()
                if owner is None:
                    return None
                if self._claim_gate is not None:
                    self._claim_gate.dispose()
                from core.reception_pdd_claim import PddInboxClaimGate
                self._claim_gate = PddInboxClaimGate(self._claim_sessions, owner=self._strict_owner,
                    generation=generation, is_current=lambda: self._claim_current(generation, owner),
                    fresh_proof_check=self._registered_fresh_proof)
                self._claim_generation = generation
                self._claim_owner = owner
            return self._claim_gate

    def _remember_claims(self, context, gate, permits, *, baseline=False):
        key = id(context)
        def removed(reference):
            with self._strict_lock:
                record = self._context_claims.get(key)
                if record is not None and record["context"] is reference:
                    self._context_claims.pop(key, None)
        try:
            reference = weakref.ref(context, removed)
        except TypeError:
            reference = lambda: context
        self._context_claims[key] = {"context": reference, "gate": gate,
            "permits": tuple(permits), "generation": self._strict_generation,
            "owner": self._claim_owner, "baseline": baseline}

    def _claims_for(self, context):
        record = self._context_claims.get(id(context))
        return record if record is not None and record["context"]() is context else None

    def _reception_insert_event(self, event, context):
        """The actual upstream INSERT point; a BASELINE context never queues."""
        if self._claim_sessions is None:
            return NotImplemented  # Existing directly constructed strict channels retain their old ingress.
        kwargs = getattr(context, "kwargs", None)
        with self._strict_lock:
            if (getattr(kwargs, "shop_id", None) != self._strict_shop
                    or getattr(kwargs, "user_id", None) != self._strict_user
                    or getattr(kwargs, "from_user", None) != "user"
                    or getattr(kwargs, "to_user", None) != "mall_cs"
                    or getattr(kwargs, "to_uid", None) != self._strict_shop
                    or getattr(kwargs, "from_uid", None) != event.buyer_id
                    or event.shop_id != self._strict_shop or event.message_id not in _official_message_ids(context)
                    or len(self._context_claims) >= 20000):
                return False
            text = context.type == ContextType.TEXT
            stamp = self._strict_receipt_context.get()
            live = self._strict_receipt_enforced and self._receipt_current(stamp)
            # Unknown-direction events and non-TEXT unarmed payloads get no authority.
            if not live and not text:
                return False
            gate = self._gate()
            if gate is None:
                return False
            permit = gate.insert_first(event, context=context, owner=self._strict_owner,
                generation=self._strict_generation, text_verified=text, baseline=not live)
            if permit is None:
                return False
            self._remember_claims(context, gate, (permit,), baseline=not live)
            if live:
                self._remember_receipts(context, ((event.message_id, stamp),))
            return True

    def _claim_write(self, context, shop_id, status, **fields):
        from core.reception_pdd_claim import GENERATING, QUEUED
        with self._strict_lock:
            record = self._claims_for(context)
            if (shop_id != self._strict_shop or record is None or record["baseline"]
                    or record["generation"] != self._strict_generation):
                return 0
            gate, permits = record["gate"], record["permits"]
            scope = dict(context=context, owner=self._strict_owner, generation=self._strict_generation)
            reply = fields.get("reply_status")
            if status == "PROCESSING" and reply == "UNKNOWN_SEND_RESULT":
                ok = gate.reserve_send(permits, **scope)
            elif status == "PROCESSING":
                stages = [gate.stage(p) for p in permits]
                ok = (all(stage == GENERATING for stage in stages) if self._is_pending_context(context)
                      else gate.begin_generating(permits, **scope))
            elif status == "RECEIVED" and reply != "NOT_SENT":
                ok = gate.hold(permits, **scope)
            elif status == "SKIPPED":
                ok = gate.cancel(permits, **scope)
            elif reply in {"SENT", "VERIFIED", "SENT_UNVERIFIED", "UNKNOWN_SEND_RESULT"}:
                ok = gate.finish_send(permits, outcome=reply, reply_message_id=fields.get("reply_message_id"), **scope)
            else:
                # A pre-network cancellation after durable reservation remains
                # unknown rather than inventing a retryable terminal transition.
                ok = False
            return len(permits) if ok is True else 0

    def _mark_card_echo_skipped(self, context):
        if self._claim_sessions is not None:
            return self._claim_write(context, self._strict_shop, "SKIPPED") > 0
        return super()._mark_card_echo_skipped(context)

    def _pending_busy(self):
        runtime = self._pending_runtime
        if runtime is None:
            return False
        metadata = runtime.metadata()
        return metadata.get("busy") is True or metadata.get("in_flight") is True or bool(self._pending_contexts)

    def _stop_pending_run(self):
        old, self._pending_run = self._pending_run, None
        self._pending_contexts.clear()
        if self._pending_runtime is not None and old is not None:
            self._pending_runtime.stop(old)

    def _pending_current(self, run):
        with self._strict_lock:
            if type(run) is not dict or self._pending_run is not run:
                return False
            def local():
                return (self._pending_run is run and self._strict_enabled and not self._strict_stopped
                    and self._strict_handler is run["handler"]
                    and run["engine"] is getattr(self._strict_handler, "engine", None)
                    and run["generation"] == self._strict_generation
                    and run["mws"] is self.ws is self._strict_mws_socket
                    and run["titan"] is self.titan_ws is self._strict_titan_socket
                    and run["mws_epoch"] == self._strict_mws_epoch
                    and run["titan_epoch"] == self._strict_titan_epoch)
            meta = self.reception_metadata()
            owner = self._owner_scope()
            valid = (meta.get("ready") is True and meta.get("enabled") is True
                and meta.get("unverified_dispatch") is not True and self._strict_handler is run["handler"]
                and run["engine"] is getattr(self._strict_handler, "engine", None)
                and self._same_refs(owner, run["owner"])
                and run["generation"] == self._strict_generation
                and run["mws"] is self.ws is self._strict_mws_socket
                and run["titan"] is self.titan_ws is self._strict_titan_socket
                and run["mws_epoch"] == self._strict_mws_epoch
                and run["titan_epoch"] == self._strict_titan_epoch
                and not self._strict_stopped)
            try:
                if valid and self._strict_reply_policy is not None:
                    valid = self._strict_reply_policy(self._strict_shop, self._strict_user) is True
            except Exception:
                valid = False
            same = self._same_refs(owner, self._owner_scope())
            final = self.reception_metadata()
            return (valid and same and local() and final.get("ready") is True
                    and final.get("enabled") is True and final.get("unverified_dispatch") is not True)

    def _pending_record(self, context):
        record = self._pending_contexts.get(id(context))
        return record if record is not None and record["context"] is context else None

    def _is_pending_context(self, context):
        return self._pending_record(context) is not None

    def _registered_fresh_proof(self, proof):
        for record in tuple(self._pending_contexts.values()):
            if record["proof"] is proof and self._pending_proof_current(record):
                return True
        return False

    def _pending_proof_current(self, record):
        from core.reception_pdd_pending import PddPendingReference
        from core.reception_pdd_pending_tail import FreshPddPendingProof
        proof, run, reference = record["proof"], record["run"], record["reference"]
        valid = (type(proof) is FreshPddPendingProof and type(reference) is PddPendingReference
            and proof.reference is reference
            and all(type(value) in (int, float) and math.isfinite(value)
                for value in (proof.started_at, proof.observed_at, proof.expires_at))
            and type(proof.receipt_watermark) is int and 0 <= proof.receipt_watermark <= 9007199254740991
            and type(proof.history_message_count) is int and 1 <= proof.history_message_count <= 11
            and 0 < proof.expires_at - proof.started_at <= 12
            and reference.shop_id == self._strict_shop and reference.user_id == self._strict_user
            and reference.operator_name == self._pending_operator and reference.generation == run["generation"]
            and proof.receipt_watermark == self._strict_receipt_serial
            and proof.started_at <= proof.observed_at <= time.monotonic() < proof.expires_at
            and self._pending_current(run))
        return (valid and self._pending_run is run and proof.receipt_watermark == self._strict_receipt_serial
                and time.monotonic() < proof.expires_at)

    def _binding_admitted(self, context, ids):
        """An already-submitted ticket keeps its original identity, not a tail lease."""
        claims = self._claims_for(context)
        if self._claim_sessions is not None and (claims is None or claims["baseline"]
                or not self._claim_current(claims["generation"], claims["owner"])):
            return False
        if claims is not None and any(not self._receipt_current(stamp)
                for _, stamp in claims.get("cohort_receipts", ())):
            return False
        record = self._pending_record(context)
        if record is not None:
            return (tuple(ids) == (record["reference"].server_message_id,)
                    and self._pending_current(record["run"]))
        return self._receipts_admitted(context, ids)

    def _source_admitted(self, context, ids):
        if not self._binding_admitted(context, ids) or not self._seller_allows(context):
            return False
        record = self._pending_record(context)
        return self._pending_proof_current(record) if record is not None else True

    @staticmethod
    def _decimal_message_id(value):
        if type(value) is int and value > 0:
            value = str(value)
        return value if (type(value) is str and 0 < len(value) <= 128 and value.isascii()
            and value.isdecimal() and value[0] != "0") else None

    @staticmethod
    def _raw_peer_id(value):
        if type(value) is int and value > 0:
            value = str(value)
        return value if _identifier(value) else None

    def _seller_allows(self, context):
        buyer = str(getattr(getattr(context, "kwargs", None), "from_uid", "") or "")
        with self._strict_lock:
            seller = self._strict_seller_ids.get(buyer)
            if seller is None:
                return True
            claims = self._claims_for(context)
            ids = claims.get("recency_ids", _official_message_ids(context)) if claims is not None else _official_message_ids(context)
            values = tuple(self._decimal_message_id(value) for value in ids)
            return bool(values) and all(values) and int(seller) <= max(int(value) for value in values)

    def _reception_observe_seller(self, payload, shop_id, user_id):
        """Observe only current physical ordinary text outbox, never dispatch it.

        Binary Titan's original push is inspected before buyer normalization;
        ordinary MWS requires its original push envelope. No role/ID aliases,
        nickname, body similarity, time or optimistic local history is used.
        """
        with self._strict_lock:
            stamp = self._strict_receipt_context.get()
            meta = self.reception_metadata()
            if ((str(shop_id), str(user_id)) != (self._strict_shop, self._strict_user)
                    or not self._strict_receipt_enforced or not self._receipt_current(stamp)
                    or meta.get("ready") is not True or meta.get("enabled") is not True
                    or type(payload) is not dict):
                return False
            if stamp[5] == "titan" and type(payload.get("push_type")) is int and payload["push_type"] == 2:
                if self._raw_peer_id(payload.get("target_id")) != self._strict_user:
                    return False
                data = payload.get("push_data")
                items = data.get("data") if type(data) is dict else None
                if type(items) is not list or not 1 <= len(items) <= 256:
                    return False
                messages = tuple(item.get("message") for item in items if type(item) is dict)
            elif stamp[5] == "m_ws" and payload.get("response") == "push":
                messages = (payload.get("message"),)
            else:
                return False
            observed = False
            for message in messages:
                if type(message) is not dict:
                    continue
                # A real history marker or an unknown marker never becomes a
                # newly observed seller event just because it was delivered late.
                if any(key in obj and not (obj[key] is False or type(obj[key]) is int and obj[key] == 0)
                       for obj in (payload, message) for key in ("is_history", "history")):
                    continue
                if type(message.get("type")) is not int or message["type"] != 0:
                    continue
                subtype = message.get("sub_type")
                if (subtype is not None and (type(subtype) is not int or subtype in (0, 1))
                        or type(message.get("content")) is not str
                        or not message["content"].strip() or len(message["content"]) > 20000):
                    continue
                if any(key in message and not (type(message[key]) is int and message[key] == 0)
                       for key in ("is_system_hint", "is_system_hint_mall", "is_system_hint_user",
                                   "system_hint", "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system")):
                    continue
                sender, recipient = message.get("from"), message.get("to")
                if (type(sender) is not dict or type(recipient) is not dict
                        or sender.get("role") != "mall_cs" or recipient.get("role") != "user"):
                    continue
                shops = [self._raw_peer_id(sender[key]) for key in ("uid", "mall_id") if key in sender]
                buyer, mid = self._raw_peer_id(recipient.get("uid")), self._decimal_message_id(message.get("msg_id"))
                if not shops or any(value != self._strict_shop for value in shops) or buyer is None or mid is None:
                    continue
                if len(self._strict_seller_ids) >= 10000 and buyer not in self._strict_seller_ids:
                    self._strict_enabled = False
                    self._strict_generation += 1
                    return False
                old = self._strict_seller_ids.get(buyer)
                if old is None or int(mid) > int(old):
                    self._strict_seller_ids[buyer] = mid
                    observed = True
            return observed

    def _candidate_latest(self, context, buyer_id, message_id):
        claims = self._claims_for(context)
        recency = claims.get("recency_id", message_id) if claims is not None else message_id
        return self._latest_received(buyer_id) == recency and self._seller_allows(context)

    def _pending_work_available(self, run):
        handler = self._strict_handler
        return (self._pending_current(run) and handler is not None and not self._pending_contexts
            and not handler._processing and not handler._in_flight and handler._reserved_message is None
            and not any(buffer.get("contexts") for buffer in getattr(self, "_pdd_reply_buffers", {}).values())
            and not any(record["generation"] == self._strict_generation and not record["baseline"]
                and any(record["gate"].stage(p) == "PDD_QUEUED_V1" for p in record["permits"])
                for record in tuple(self._context_claims.values())))

    def _pending_eligible(self, reference, run):
        if not self._pending_work_available(run):
            return False
        from sqlalchemy import select
        from database.models import MessageInbox
        with self._claim_sessions() as session:
            row = session.execute(select(MessageInbox.reply_status, MessageInbox.last_error,
                MessageInbox.buyer_id, MessageInbox.message_content).where(MessageInbox.channel == "pinduoduo",
                MessageInbox.shop_id == self._strict_shop,
                MessageInbox.platform_message_id == reference.server_message_id)).one_or_none()
        return (self._pending_current(run) and (row is None or (row[0] == "PDD_BASELINE_V1"
            and row[1] == "pdd_claim:baseline_text_v1" and row[2] == reference.buyer_id
            and row[3] == reference.content)))

    async def _admit_pending(self, reference, proof, run):
        from bridge.context import Context
        from core.message_source import WebSocketSource
        if not self._pending_eligible(reference, run):
            return False
        context = Context.create_pinduoduo_context(content=reference.content,
            msg_id=reference.server_message_id, from_user="user", from_uid=reference.buyer_id,
            to_user="mall_cs", to_uid=self._strict_shop, timestamp=None, user_msg_type=ContextType.TEXT,
            shop_id=self._strict_shop, user_id=self._strict_user, username=self._pending_operator,
            channel_type=ChannelType.PINDUODUO)
        record = {"context": context, "reference": reference, "proof": proof, "run": run}
        self._pending_contexts[id(context)] = record
        gate, permit, scope = None, None, None
        try:
            if not self._pending_proof_current(record):
                return False
            event = WebSocketSource().to_event(shop_id=self._strict_shop, buyer_id=reference.buyer_id,
                message_id=reference.server_message_id, content=reference.content, sender="buyer", timestamp=None)
            gate = self._gate()
            if gate is None:
                return False
            scope = dict(context=context, owner=self._strict_owner, generation=run["generation"])
            permit = gate.insert_first(event, text_verified=True, **scope)
            if permit is not None:
                if not gate.begin_generating((permit,), **scope):
                    return False
            else:
                permit = gate.promote_baseline(event, proof, **scope)
            if permit is None or not self._pending_proof_current(record):
                return False
            self._remember_claims(context, gate, (permit,))
            from Message import put_message
            accepted = await put_message(self._pending_queue, context)
            if not accepted or not self._pending_current(run):
                self._claim_write(context, self._strict_shop, "SKIPPED")
                return False
            record["queued"] = True
            return True
        finally:
            if record.get("queued") is not True:
                if gate is not None and permit is not None and scope is not None:
                    gate.cancel((permit,), **scope)
                self._pending_contexts.pop(id(context), None)

    async def _reverify_pending(self, context):
        record = self._pending_record(context)
        if record is None or not self._pending_current(record["run"]):
            return False
        result = await self._pending_runtime.reverify(record["reference"], record["run"])
        if (self._pending_record(context) is not record or not self._pending_current(record["run"])
                or result is None or result.state != "VERIFIED" or result.proof is None
                or result.proof.reference is not record["reference"]):
            return False
        record["proof"] = result.proof
        return self._pending_proof_current(record)

    def _context_done(self, context):
        self._pending_contexts.pop(id(context), None)

    async def _monitor_pending(self):
        try:
            while not self._strict_stopped:
                if self._pending_run is not None and not self._pending_current(self._pending_run):
                    self._stop_pending_run()
                if self._pending_run is None and self._pending_runtime is not None:
                    meta, owner = self.reception_metadata(), self._owner_scope()
                    if (meta.get("ready") is True and meta.get("enabled") is True and owner is not None
                            and meta.get("unverified_dispatch") is not True):
                        run = {"owner": owner, "handler": self._strict_handler,
                            "engine": self._strict_handler.engine, "generation": self._strict_generation,
                            "mws": self.ws, "titan": self.titan_ws,
                            "mws_epoch": self._strict_mws_epoch, "titan_epoch": self._strict_titan_epoch}
                        self._pending_run = run
                        if self._pending_current(run):
                            self._pending_runtime.arm(run)
                        else:
                            self._pending_run = None
                await asyncio.sleep(0.5)
        finally:
            self._stop_pending_run()

    async def init(self, shop_id, user_id, username, on_success, on_failure):
        if (str(shop_id), str(user_id)) != (self._strict_shop, self._strict_user):
            raise ValueError("PDD_ACCOUNT_SCOPE_CHANGED")
        with self._strict_lock:
            self._pending_operator = username
            self._strict_ack = False
            self._strict_terminal = None
            self._strict_stopped = False
        self.set_reply_enabled(False)
        def acknowledged():
            with self._strict_lock:
                self._strict_ack = True
                self._strict_mws_socket = self.ws
                self._strict_mws_epoch += 1
                self._strict_receipt_enforced = True
            on_success()
        def failed(error):
            with self._strict_lock:
                self._strict_ack = False
                self._strict_terminal = (("AUTH_EXPIRED", "PDD_AUTH_EXPIRED") if
                    "AUTH_EXPIRED" in str(error).upper() else ("FAILED", "PDD_CONNECTION_FAILED"))
            self.set_reply_enabled(False)
            on_failure(error)
        try:
            return await super().init(shop_id, user_id, username, acknowledged, failed)
        finally:
            with self._strict_lock:
                self._strict_ack = False
            self.set_reply_enabled(False)
            if self._pending_runtime is not None:
                self._pending_runtime.dispose()
            monitor = self._pending_monitor_task
            if monitor is not None and monitor is not asyncio.current_task():
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)

    async def _setup_message_consumer(self, queue_name):
        from Message import message_consumer_manager, queue_manager
        if queue_name != self._build_queue_name(self._strict_shop, self._strict_user):
            raise ValueError("PDD_QUEUE_SCOPE_CHANGED")
        if message_consumer_manager.get_consumer(queue_name) is not None:
            raise RuntimeError("PDD_CONSUMER_ALREADY_OWNED")
        queue_manager.recreate_queue(queue_name)
        consumer = message_consumer_manager.create_consumer(queue_name, max_concurrent=4)
        handler = StrictPddReplyHandler(self._strict_shop, self._strict_user,
            scope=self.reception_metadata, engine=self._strict_engine_factory(), event=self._record_strict_event,
            policy=self._strict_reply_policy, latest=self._latest_received, receipt_guard=self._source_admitted,
            state_writer=self._claim_write if self._claim_sessions is not None else None,
            pending_context=self._is_pending_context, pending_reverify=self._reverify_pending,
            context_done=self._context_done, claim_backed=self._claim_sessions is not None,
            candidate_latest=self._candidate_latest, binding_guard=self._binding_admitted,
            seller_guard=self._seller_allows,
            confirmed_delivery=self._strict_confirmed_delivery)
        self._strict_handler = handler
        consumer.add_handler(handler)
        await message_consumer_manager.start_consumer(queue_name)
        if self._claim_sessions is not None and self._pending_owner is not None:
            from core.reception_pdd_pending import PddPendingDiscoveryAdapter
            from core.reception_pdd_pending_tail import PddPendingTailAdapter
            from core.reception_pdd_pending_runtime import PddPendingRuntime
            discovery = self._pending_discovery or PddPendingDiscoveryAdapter()
            tail = self._pending_tail or PddPendingTailAdapter()
            factory = self._pending_runtime_factory or PddPendingRuntime
            self._pending_loop, self._pending_queue = asyncio.get_running_loop(), queue_name
            self._pending_runtime = factory(is_current=self._pending_current,
                discover_page=lambda page, run: discovery.read_once(self._strict_shop, self._strict_user,
                    operator_name=self._pending_operator, generation=run["generation"], page=page,
                    is_current=lambda: self._pending_current(run)),
                verify_tail=lambda reference, run: tail.read_once(reference,
                    is_current=lambda: self._pending_current(run),
                    receipt_watermark=lambda: self._strict_receipt_serial),
                eligible=self._pending_eligible, admit=self._admit_pending,
                work_available=self._pending_work_available)
            self._pending_monitor_task = asyncio.create_task(self._monitor_pending())

    def _latest_received(self, buyer_id):
        with self._strict_lock:
            return self._strict_latest.get(buyer_id)

    async def _queue_message_with_debounce(self, queue_name, context):
        # Classify with the original debounce before advancing the receipt
        # sequence. Its explicitly skipped same-product echo is not a new
        # candidate; admitted messages invalidate older generation immediately.
        kwargs = getattr(context, "kwargs", None)
        buyer_id, message_id = str(getattr(kwargs, "from_uid", "") or ""), str(getattr(kwargs, "msg_id", "") or "")
        with self._strict_lock:
            claims = self._claims_for(context)
            if self._claim_sessions is not None and (claims is None or claims["baseline"]
                    or claims["generation"] != self._strict_generation):
                return  # This original BASELINE context cannot become a live candidate.
            if (getattr(kwargs, "shop_id", None) != self._strict_shop
                    or getattr(kwargs, "user_id", None) != self._strict_user
                    or getattr(kwargs, "from_user", None) != "user"
                    or getattr(kwargs, "to_user", None) != "mall_cs"
                    or getattr(kwargs, "to_uid", None) != self._strict_shop
                    or not all(_identifier(value) for value in (buyer_id, message_id))):
                return
            if len(self._strict_latest) >= 10000 and buyer_id not in self._strict_latest:
                self._strict_enabled = False
                self._strict_generation += 1
                return
            if self._strict_receipt_enforced:
                stamp = self._strict_receipt_context.get()
                if not self._receipt_current(stamp):
                    return  # Inbox/history persistence already happened upstream.
                if len(self._strict_context_receipts) >= 20000:
                    self._strict_enabled = False
                    self._strict_generation += 1
                    return
                self._remember_receipts(context, ((message_id, stamp),))
                key = self._conversation_key(queue_name, context)
                old = getattr(self, "_pdd_reply_buffers", {}).get(key)
                if old and any(not self._receipts_admitted(item, _official_message_ids(item))
                               for item in old.get("contexts", ())):
                    task = old.get("task")
                    if task is not None and not task.done():
                        task.cancel()
                    self._pdd_reply_buffers.pop(key, None)
        result = await super()._queue_message_with_debounce(queue_name, context)
        key = self._conversation_key(queue_name, context)
        buffer = getattr(self, "_pdd_reply_buffers", {}).get(key, {})
        if any(item is context for item in buffer.get("contexts", ())):
            with self._strict_lock:
                self._strict_latest[buyer_id] = message_id
        return result

    async def _handle_immediate_message(self, context, shop_id, user_id):
        # Legacy immediate emotion/transfer replies bypass the AI/JVE gate.
        # Strict reception never invokes that sender.
        return None

    def request_stop(self):
        with self._strict_lock:
            self._strict_stopped = True
        self.set_reply_enabled(False)
        return super().request_stop()
