"""Unwired PDD Inbox INSERT-first ownership and atomic cohort transitions.

Uses the existing MessageInbox table only. Construction performs no IO/DDL.
The injected worker owns source identity, TEXT classification, current scope
and fresh-proof validation. A platform dictionary cannot mint a RAM permit.
No method queues, generates, sends, retries, or reopens an old ordinary row.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import math
import threading
import time

from sqlalchemy import and_, select, update
from sqlalchemy.dialects.sqlite import insert

from core.message_source import MessageEvent, WebSocketSource
from core.reception_pdd_confirmation import _id


QUEUED = "PDD_QUEUED_V1"
BASELINE = "PDD_BASELINE_V1"
GENERATING = "GENERATING"
DRAFT = "DRAFT_REVIEW"
CANCELLED = "CANCELLED"
RESERVED = "UNKNOWN_SEND_RESULT"
FINAL_SENT = frozenset({"SENT", "VERIFIED", "SENT_UNVERIFIED"})
_MARKERS = {QUEUED: "pdd_claim:queued_v1", BASELINE: "pdd_claim:baseline_text_v1",
    GENERATING: "pdd_claim:generating_v1", DRAFT: "pdd_claim:draft_v1", CANCELLED: "pdd_claim:cancelled_v1",
    RESERVED: "pdd_claim:send_reserved_v1"}


@dataclass(frozen=True)
class PddInboxPermit:
    """An opaque identity. Only its original gate registry recognizes it."""

    _gate: object = field(repr=False)
    _token: object = field(repr=False)


def canonical_pdd_event(event):
    """Reuse the original internal route fallback; never call it a server ID."""
    if type(event) is not MessageEvent:
        return None
    if any(_id(value) is None or _id(value) != value for value in
           (event.shop_id, event.buyer_id, event.message_id)):
        return None
    if (event.sender != "buyer" or type(event.source) is not str or not 0 < len(event.source) <= 30
            or any(ord(char) < 32 for char in event.source)
            or type(event.content) is not str or len(event.content) > 50000
            or event.timestamp is not None and type(event.timestamp) is not datetime):
        return None
    # This is exactly WebSocketSource.to_event's existing local canonical key.
    route = event.conversation_id or WebSocketSource().to_event(
        shop_id=event.shop_id, buyer_id=event.buyer_id).conversation_id
    if _id(route) is None or _id(route) != route:
        return None
    return replace(event, conversation_id=route)


class PddInboxClaimGate:
    def __init__(self, session_factory, *, owner, generation, is_current,
                 fresh_proof_check=None, clock=time.monotonic):
        if (not callable(session_factory) or owner is None or type(generation) is not int
                or not 0 < generation <= 1000000000 or not callable(is_current) or not callable(clock)
                or fresh_proof_check is not None and not callable(fresh_proof_check)):
            raise ValueError("PDD_CLAIM_CONFIGURATION_INVALID")
        self._sessions, self._owner, self._generation = session_factory, owner, generation
        self._current, self._fresh, self._clock = is_current, fresh_proof_check, clock
        self._identity, self._permits, self._lock = object(), {}, threading.RLock()
        self._disposed, self.last_reason = False, "IDLE"

    @staticmethod
    def _table():
        # Importing the mapped class does not construct DatabaseManager/DDL.
        from database.models import MessageInbox
        return MessageInbox.__table__

    def _authorized(self, owner, generation, context):
        def local():
            return (not self._disposed and owner is self._owner and type(generation) is int
                    and generation == self._generation and context is not None)
        try:
            return local() and self._current() is True and local()
        except Exception:
            return False

    @staticmethod
    def _key(table, event):
        return and_(table.c.channel == "pinduoduo", table.c.shop_id == event.shop_id,
                    table.c.platform_message_id == event.message_id)

    @staticmethod
    def _revision(table, snapshot):
        return and_(*(column.is_(None) if snapshot[column.name] is None else column == snapshot[column.name]
                      for column in table.c))

    @staticmethod
    def _snapshot(session, table, predicate):
        row = session.execute(select(table).where(predicate)).mappings().one_or_none()
        return dict(row) if row is not None else None

    def _mint(self, event, snapshot, stage, *, context, text_verified):
        permit = PddInboxPermit(self._identity, object())
        self._permits[id(permit)] = {"permit": permit, "event": event, "snapshot": snapshot,
            "stage": stage, "context": context, "text": text_verified, "terminal": False}
        return permit

    def _record(self, permit, context):
        record = self._permits.get(id(permit))
        return (record if type(permit) is PddInboxPermit and permit._gate is self._identity
                and record is not None and record["permit"] is permit and record["context"] is context else None)

    def stage(self, permit):
        with self._lock:
            record = self._permits.get(id(permit))
            return record["stage"] if record is not None and record["permit"] is permit else None

    def insert_first(self, event, *, context, owner, generation, text_verified, baseline=False):
        """Only this INSERT's winner obtains a permit. Existing rows untouched.

        baseline is selected before any queue/generation, from the worker's
        trusted TEXT/cut classification. There is no QUEUED->BASELINE API.
        """
        with self._lock:
            event = canonical_pdd_event(event)
            if (event is None or type(text_verified) is not bool or type(baseline) is not bool
                    or baseline and text_verified is not True):
                self.last_reason = "PDD_CLAIM_INPUT_INVALID"
                return None
            if not self._authorized(owner, generation, context):
                self.last_reason = "PDD_CLAIM_REVOKED"
                return None
            session = None
            try:
                table, stage = self._table(), BASELINE if baseline else QUEUED
                session = self._sessions()
                now = datetime.now()
                statement = insert(table).values(channel="pinduoduo", shop_id=event.shop_id,
                    buyer_id=event.buyer_id, conversation_id=event.conversation_id,
                    platform_message_id=event.message_id, message_content=event.content,
                    message_timestamp=event.timestamp, source=event.source, status="RECEIVED",
                    reply_status=stage, reply_message_id=None, retry_count=0, processed_at=None,
                    last_error=_MARKERS[stage], received_at=now, created_at=now, updated_at=now
                ).on_conflict_do_nothing(index_elements=["channel", "shop_id", "platform_message_id"])
                outcome = session.execute(statement)
                if type(outcome.rowcount) is not int or outcome.rowcount != 1:
                    session.rollback()
                    self.last_reason = "PDD_CLAIM_EXISTS"
                    return None
                snapshot = self._snapshot(session, table, self._key(table, event))
                if snapshot is None or not self._authorized(owner, generation, context):
                    session.rollback()
                    self.last_reason = "PDD_CLAIM_REVOKED"
                    return None
                session.commit()
                if not self._authorized(owner, generation, context):
                    self.last_reason = "PDD_CLAIM_REVOKED_AFTER_COMMIT"
                    return None
                permit = self._mint(event, snapshot, stage, context=context, text_verified=text_verified)
                self.last_reason = "PDD_CLAIM_INSERTED"
                return permit
            except Exception:
                if session is not None:
                    session.rollback()
                self.last_reason = "PDD_CLAIM_DATABASE_FAILED"
                return None
            finally:
                if session is not None:
                    session.close()

    def _fresh_matches(self, proof, event, *, context, owner, generation):
        from core.reception_pdd_pending_tail import FreshPddPendingProof
        from core.reception_pdd_pending import PddPendingReference
        if type(proof) is not FreshPddPendingProof or self._fresh is None:
            return False
        try:
            reference = proof.reference
            if (type(reference) is not PddPendingReference
                    or any(type(value) not in (int, float) or not math.isfinite(value)
                           for value in (proof.started_at, proof.observed_at, proof.expires_at))
                    or type(proof.receipt_watermark) is not int or not 0 <= proof.receipt_watermark <= 9007199254740991
                    or type(proof.history_message_count) is not int or not 1 <= proof.history_message_count <= 11):
                return False
            now = self._clock()
            valid = (reference.shop_id == event.shop_id and reference.buyer_id == event.buyer_id
                and reference.server_message_id == event.message_id and reference.content == event.content
                and type(reference.generation) is int and reference.generation == generation
                and type(now) in (int, float) and math.isfinite(now)
                and proof.started_at <= proof.observed_at <= now < proof.expires_at
                and 0 < proof.expires_at - proof.started_at <= 12
                # The trusted worker callback must bind its actual proof
                # registry/account/operator/source epochs/generation/watermark.
                and self._authorized(owner, generation, context) and self._fresh(proof) is True)
            if not valid or not self._authorized(owner, generation, context):
                return False
            after = self._clock()
            return (type(after) in (int, float) and math.isfinite(after)
                    and now <= after < proof.expires_at)
        except Exception:
            return False

    def promote_baseline(self, event, proof, *, context, owner, generation):
        """Only a new-version TEXT baseline can acquire a fresh GENERATING claim."""
        with self._lock:
            event = canonical_pdd_event(event)
            if event is None or not self._authorized(owner, generation, context):
                self.last_reason = "PDD_CLAIM_REVOKED"
                return None
            if not self._fresh_matches(proof, event, context=context, owner=owner, generation=generation):
                self.last_reason = "PDD_CLAIM_FRESH_PROOF_REJECTED"
                return None
            session = None
            try:
                table, session = self._table(), self._sessions()
                snapshot = self._snapshot(session, table, self._key(table, event))
                if (snapshot is None or snapshot["status"] != "RECEIVED" or snapshot["reply_status"] != BASELINE
                        or snapshot["last_error"] != _MARKERS[BASELINE] or snapshot["buyer_id"] != event.buyer_id
                        or snapshot["conversation_id"] != event.conversation_id or snapshot["message_content"] != event.content
                        or snapshot["reply_message_id"] is not None or snapshot["processed_at"] is not None
                        or snapshot["retry_count"] != 0):
                    session.rollback()
                    self.last_reason = "PDD_CLAIM_BASELINE_REJECTED"
                    return None
                count = session.execute(update(table).where(self._revision(table, snapshot)).values(
                    status="PROCESSING", reply_status=GENERATING, last_error=_MARKERS[GENERATING], updated_at=datetime.now())).rowcount
                if type(count) is not int or count != 1:
                    session.rollback()
                    self.last_reason = "PDD_CLAIM_ROW_CHANGED"
                    return None
                after = self._snapshot(session, table, table.c.id == snapshot["id"])
                if not self._fresh_matches(proof, event, context=context, owner=owner, generation=generation):
                    session.rollback()
                    self.last_reason = "PDD_CLAIM_REVOKED"
                    return None
                session.commit()
                if not self._fresh_matches(proof, event, context=context, owner=owner, generation=generation):
                    self.last_reason = "PDD_CLAIM_REVOKED_AFTER_COMMIT"
                    return None
                # Existing BASELINE permits can never follow the promoted row.
                for key, record in tuple(self._permits.items()):
                    if record["snapshot"]["id"] == snapshot["id"]:
                        self._permits.pop(key)
                permit = self._mint(event, after, GENERATING, context=context, text_verified=True)
                self.last_reason = "PDD_CLAIM_BASELINE_PROMOTED"
                return permit
            except Exception:
                if session is not None:
                    session.rollback()
                self.last_reason = "PDD_CLAIM_DATABASE_FAILED"
                return None
            finally:
                if session is not None:
                    session.close()

    def rebind_cohort(self, permits, *, contexts, context, owner, generation):
        """Explicit original-debounce handoff; old contexts lose RAM authority."""
        with self._lock:
            if not self._authorized(owner, generation, context):
                return False
            if (type(permits) not in (list, tuple) or type(contexts) not in (list, tuple)
                    or not permits or len(permits) != len(contexts) or len({id(p) for p in permits}) != len(permits)):
                return False
            records = [self._record(permit, original) for permit, original in zip(permits, contexts)]
            if any(record is None or record["stage"] != QUEUED or record["terminal"] for record in records):
                return False
            snapshots = [record["snapshot"] for record in records]
            if not self._authorized(owner, generation, context):
                return False
            if any(self._record(permit, original) is not record or record["snapshot"] is not snapshot
                   or record["stage"] != QUEUED or record["terminal"]
                   for permit, original, record, snapshot in zip(permits, contexts, records, snapshots)):
                return False
            for record in records:
                record["context"] = context
            return True

    def _transition(self, permits, *, context, owner, generation, allowed, stage, terminal=False, reply_id=None):
        with self._lock:
            if (type(permits) not in (list, tuple) or not 1 <= len(permits) <= 64
                    or len({id(permit) for permit in permits}) != len(permits)
                    or not self._authorized(owner, generation, context)):
                self.last_reason = "PDD_CLAIM_REVOKED"
                return False
            records = [self._record(permit, context) for permit in permits]
            if any(record is None or record["stage"] not in allowed or record["terminal"]
                   or stage == GENERATING and record["text"] is not True for record in records):
                self.last_reason = "PDD_CLAIM_PERMIT_REJECTED"
                return False
            routes = {(r["event"].shop_id, r["event"].buyer_id, r["event"].conversation_id) for r in records}
            if len(routes) != 1:
                self.last_reason = "PDD_CLAIM_COHORT_REJECTED"
                return False
            originals = [(record["snapshot"], record["stage"]) for record in records]

            def still_owned():
                return all(self._record(record["permit"], context) is record
                    and record["snapshot"] is snapshot and record["stage"] == old_stage
                    and not record["terminal"] for record, (snapshot, old_stage) in zip(records, originals))

            session = None
            try:
                table, session = self._table(), self._sessions()
                snapshots, now = [], datetime.now()
                for record in records:
                    if not self._authorized(owner, generation, context) or not still_owned():
                        session.rollback()
                        self.last_reason = "PDD_CLAIM_REVOKED"
                        return False
                    status = ("PROCESSING" if stage in {GENERATING, RESERVED} and not terminal else
                              "REPLIED" if stage in FINAL_SENT else "RECEIVED" if stage == DRAFT else
                              "SKIPPED" if stage == CANCELLED else "FAILED")
                    marker = (_MARKERS.get(stage) or "pdd_claim:delivered_v1")
                    if stage == RESERVED and terminal:
                        marker = "pdd_claim:unknown_terminal_v1"
                    values = {"status": status, "reply_status": stage, "last_error": marker, "updated_at": now}
                    if terminal:
                        values["processed_at"] = now
                    if reply_id is not None:
                        values["reply_message_id"] = reply_id
                    count = session.execute(update(table).where(self._revision(table, record["snapshot"])).values(**values)).rowcount
                    if type(count) is not int or count != 1:
                        session.rollback()
                        self.last_reason = "PDD_CLAIM_ROW_CHANGED"
                        return False
                    snapshots.append(self._snapshot(session, table, table.c.id == record["snapshot"]["id"]))
                if not self._authorized(owner, generation, context) or not still_owned():
                    session.rollback()
                    self.last_reason = "PDD_CLAIM_REVOKED"
                    return False
                session.commit()
                for record, snapshot in zip(records, snapshots):
                    record.update(snapshot=snapshot, stage=stage, terminal=terminal)
                if (not self._authorized(owner, generation, context)
                        or any(self._record(record["permit"], context) is not record
                               or record["snapshot"] is not snapshot or record["stage"] != stage
                               for record, snapshot in zip(records, snapshots))):
                    for record in records:
                        self._permits.pop(id(record["permit"]), None)
                    self.last_reason = "PDD_CLAIM_REVOKED_AFTER_COMMIT"
                    return False
                self.last_reason = "PDD_CLAIM_TRANSITIONED"
                return True
            except Exception:
                if session is not None:
                    session.rollback()
                self.last_reason = "PDD_CLAIM_DATABASE_FAILED"
                return False
            finally:
                if session is not None:
                    session.close()

    def begin_generating(self, permits, **scope):
        return self._transition(permits, allowed={QUEUED}, stage=GENERATING, **scope)

    def hold(self, permits, **scope):
        return self._transition(permits, allowed={QUEUED, GENERATING}, stage=DRAFT, terminal=True, **scope)

    def cancel(self, permits, **scope):
        return self._transition(permits, allowed={QUEUED, GENERATING}, stage=CANCELLED, terminal=True, **scope)

    def reserve_send(self, permits, **scope):
        return self._transition(permits, allowed={GENERATING}, stage=RESERVED, **scope)

    def finish_send(self, permits, *, outcome, reply_message_id=None, **scope):
        if type(outcome) is not str or outcome not in FINAL_SENT | {RESERVED}:
            self.last_reason = "PDD_CLAIM_OUTCOME_REJECTED"
            return False
        reply_id = _id(reply_message_id) if reply_message_id is not None else None
        if ((outcome in {"SENT", "VERIFIED"} and reply_id is None)
                or reply_message_id is not None and reply_id is None
                or outcome == RESERVED and reply_message_id is not None):
            self.last_reason = "PDD_CLAIM_OUTCOME_REJECTED"
            return False
        return self._transition(permits, allowed={RESERVED}, stage=outcome, terminal=True, reply_id=reply_id, **scope)

    def dispose(self):
        with self._lock:
            self._disposed = True
            self._permits.clear()
