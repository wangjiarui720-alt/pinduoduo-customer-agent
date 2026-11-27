"""Durable PDD receipt recovery. This module never sends or retries a message.

Use the existing reception_messages SQLite file: confirmed receipt evidence and
the original SENT_UNVERIFIED -> ANSWER_PRESENT compare-and-set share one
transaction. Without a bound send ACK, history proves an answer exists, not
which actor sent it. ANSWER_PRESENT is terminal deduplication, not a new send.
Three-column legacy rows alone cannot reconstruct an attempt. A recovery import
requires the complete context captured from our own renderer attempt.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from core.reception_auto_reply import _store_key


_UNRESOLVED = ("RESERVED", "SUBMITTED")
_SOURCE = Path(__file__).with_name("reception_pdd_receipt_reconcile.js")
_ENVELOPE = frozenset({"schema_version", "platform", "source", "status", "can_send", "read_token",
    "request_id", "document_epoch", "identity", "account_verified", "raw"})


def _id(value):
    if type(value) is int and 0 < value <= 9007199254740991:
        value = str(value)
    return (value if type(value) is str and 0 < len(value) <= 256 and value == value.strip()
        and not any(char.isspace() or ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)
        and value.lower() not in {"0", "-1", "null", "undefined", "none", "unknown"} else None)


def _text(value, maximum):
    if type(value) is not str or not value.strip() or len(value) > maximum or "\x00" in value:
        return False
    try:
        return len(value.encode("utf-8")) <= maximum * 4
    except UnicodeError:
        return False


def _time(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def _stamp(value):
    if type(value) is str and re.fullmatch(r"[0-9]{1,16}", value):
        value = int(value)
    return value if type(value) is int and 0 < value <= 9007199254740991 else None


def _epoch(value):
    return type(value) is str and len(value) <= 32 and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value) is not None


def _identity(value, *, document=False):
    if (type(value) is not dict or any(_id(value.get(key)) != value.get(key) or value.get(key) is None
            for key in ("shop_id", "operator_id")) or value.get("platform", "pinduoduo") != "pinduoduo"
            or document and not _epoch(value.get("document_epoch"))):
        raise ValueError("receipt_identity_invalid")
    return {key: value[key] for key in ("shop_id", "operator_id", "document_epoch") if key != "document_epoch" or document}


def receipt_message_key(*, platform, shop_id, customer_id, conversation_id, source_message_id):
    """Identical identity serialization to ReceptionAutoReply._message_key."""
    if platform != "pinduoduo" or any(_id(value) != value or value is None
            for value in (shop_id, customer_id, conversation_id, source_message_id)):
        raise ValueError("receipt_message_identity_invalid")
    identity = (platform, shop_id, customer_id, conversation_id, source_message_id)
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PddReceiptContext:
    message_key: str = field(repr=False)
    reservation_id: str | None = field(repr=False)
    platform: str
    shop_id: str = field(repr=False)
    operator_id: str = field(repr=False)
    customer_id: str = field(repr=False)
    conversation_id: str = field(repr=False)
    source_message_id: str = field(repr=False)
    source_text: str = field(repr=False)
    candidate_text: str = field(repr=False)
    baseline_message_ids: tuple[str, ...] = field(repr=False)
    created_at: float
    baseline_document_epoch: str = field(default="", repr=False)


@dataclass(frozen=True)
class ReceiptRecord:
    receipt_id: str = field(repr=False)
    context: PddReceiptContext = field(repr=False)
    state: str
    submitted_at: float | None
    outgoing_message_id: str | None = field(repr=False)
    confirmed_at: float | None


@dataclass(frozen=True)
class PddReceiptRead:
    receipt_id: str = field(repr=False)
    read_token: str = field(repr=False)
    request_id: int = field(repr=False)
    shop_id: str = field(repr=False)
    operator_id: str = field(repr=False)
    customer_id: str = field(repr=False)
    document_epoch: str = field(repr=False)
    started_at: float
    expires_at: float


@dataclass(frozen=True)
class ReceiptResult:
    status: str
    reason: str
    outgoing_message_id: str | None = field(default=None, repr=False)


class ReceiptConflict(ValueError):
    pass


def _validate_context(context):
    if type(context) is not PddReceiptContext:
        raise ValueError("receipt_context_invalid")
    if (context.message_key != receipt_message_key(platform=context.platform, shop_id=context.shop_id,
            customer_id=context.customer_id, conversation_id=context.conversation_id, source_message_id=context.source_message_id)
            or _id(context.operator_id) != context.operator_id or context.operator_id is None
            or context.customer_id != context.conversation_id
            or context.reservation_id is not None and (_id(context.reservation_id) != context.reservation_id)
            or not _text(context.source_text, 20000) or not _text(context.candidate_text, 8000)
            or type(context.baseline_message_ids) is not tuple or not 1 <= len(context.baseline_message_ids) <= 4096
            or any(_id(value) != value or value is None for value in context.baseline_message_ids)
            or len(set(context.baseline_message_ids)) != len(context.baseline_message_ids)
            or context.source_message_id not in context.baseline_message_ids or not _time(context.created_at)
            or context.baseline_document_epoch and not _epoch(context.baseline_document_epoch)):
        raise ValueError("receipt_context_invalid")
    return replace(context, baseline_message_ids=tuple(sorted(context.baseline_message_ids)))


def _serialize(context):
    return json.dumps(asdict(context), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _restore(row):
    raw = json.loads(row["context_json"])
    raw["baseline_message_ids"] = tuple(raw["baseline_message_ids"])
    context = _validate_context(PddReceiptContext(**raw))
    if (row["message_key"] != context.message_key or row["platform"] != context.platform or row["shop_id"] != context.shop_id
            or row["reservation_id"] != context.reservation_id or row["created_at"] != context.created_at):
        raise ReceiptConflict("receipt_stored_context_invalid")
    return ReceiptRecord(row["receipt_id"], context, row["state"], row["submitted_at"],
        row["outgoing_message_id"], row["confirmed_at"])


class PddReceiptStore:
    def __init__(self, db_path, *, clock=time.time, read_timeout=15.0):
        if not callable(clock) or not _time(read_timeout) or not 1 <= read_timeout <= 30:
            raise ValueError("receipt_read_limit_invalid")
        self.path, self.clock, self.read_timeout = Path(db_path), clock, float(read_timeout)
        self._lock, self._reads, self._last_request_id = threading.RLock(), {}, 0
        # Do not create an unrelated ledger or copy credentials/configuration.
        if not self.path.is_file():
            raise ValueError("receipt_existing_ledger_required")
        with self._connection() as connection:
            fields = {row[1] for row in connection.execute("PRAGMA table_info(reception_messages)")}
            if not {"message_key", "status", "updated_at"} <= fields:
                raise ValueError("receipt_existing_ledger_required")
            connection.execute("""CREATE TABLE IF NOT EXISTS reception_receipts_v1 (
                receipt_id TEXT PRIMARY KEY, message_key TEXT NOT NULL UNIQUE,
                reservation_id TEXT UNIQUE, renderer_attempt_id TEXT, platform TEXT NOT NULL,
                shop_id TEXT NOT NULL, context_json TEXT NOT NULL, state TEXT NOT NULL,
                created_at REAL NOT NULL, submitted_at REAL, confirmed_at REAL, outgoing_message_id TEXT)""")
            connection.execute("""CREATE UNIQUE INDEX IF NOT EXISTS receipt_unique_confirmed_outbound_v1
                ON reception_receipts_v1(platform, shop_id, outgoing_message_id)
                WHERE state='CONFIRMED'""")

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _now(self):
        value = self.clock()
        if not _time(value):
            raise ValueError("receipt_clock_invalid")
        return float(value)

    @staticmethod
    def _ledger_status(connection, key):
        row = connection.execute("SELECT status FROM reception_messages WHERE message_key=?", (key,)).fetchone()
        return row[0] if row else None

    def get(self, receipt_id):
        with self._lock, self._connection() as connection:
            row = connection.execute("SELECT * FROM reception_receipts_v1 WHERE receipt_id=?", (receipt_id,)).fetchone()
            return _restore(row) if row else None

    def save_before_send(self, context):
        context = _validate_context(context)
        if context.reservation_id is None or context.created_at > self._now() + 5:
            raise ValueError("receipt_reservation_required")
        return self._save(context)

    def _save(self, context, *, renderer_attempt_id=None, submitted_at=None):
        encoded = _serialize(context)
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._ledger_status(connection, context.message_key) != "SENT_UNVERIFIED":
                raise ReceiptConflict("receipt_ledger_not_unverified")
            old = connection.execute("SELECT * FROM reception_receipts_v1 WHERE message_key=?", (context.message_key,)).fetchone()
            if old is not None:
                held = _restore(old)
                if renderer_attempt_id is None:
                    matches = old["context_json"] == encoded
                else:
                    left, right = asdict(held.context), asdict(context)
                    for key in ("reservation_id", "created_at"):
                        left.pop(key); right.pop(key)
                    matches = left == right and old["renderer_attempt_id"] in (None, renderer_attempt_id)
                if not matches or held.state not in _UNRESOLVED:
                    raise ReceiptConflict("receipt_context_conflict")
                if renderer_attempt_id is not None:
                    connection.execute("UPDATE reception_receipts_v1 SET renderer_attempt_id=?,state='SUBMITTED',submitted_at=? WHERE receipt_id=?",
                        (renderer_attempt_id, submitted_at, held.receipt_id))
                receipt_id = held.receipt_id
            else:
                receipt_id = uuid.uuid4().hex
                try:
                    connection.execute("""INSERT INTO reception_receipts_v1
                        (receipt_id,message_key,reservation_id,renderer_attempt_id,platform,shop_id,context_json,state,created_at,submitted_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?)""", (receipt_id, context.message_key, context.reservation_id,
                        renderer_attempt_id, context.platform, context.shop_id, encoded,
                        "SUBMITTED" if submitted_at is not None else "RESERVED", context.created_at, submitted_at))
                except sqlite3.IntegrityError as error:
                    raise ReceiptConflict("receipt_reservation_conflict") from error
            return _restore(connection.execute("SELECT * FROM reception_receipts_v1 WHERE receipt_id=?", (receipt_id,)).fetchone())

    def mark_submitted(self, receipt_id, *, submitted_at=None):
        at = self._now() if submitted_at is None else submitted_at
        if not _time(at) or at > self._now() + 5:
            raise ValueError("receipt_submission_time_invalid")
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM reception_receipts_v1 WHERE receipt_id=?", (receipt_id,)).fetchone()
            if row is None or row["state"] not in _UNRESOLVED or self._ledger_status(connection, row["message_key"]) != "SENT_UNVERIFIED":
                raise ReceiptConflict("receipt_not_unresolved")
            if at < row["created_at"]:
                raise ValueError("receipt_submission_time_invalid")
            connection.execute("UPDATE reception_receipts_v1 SET state='SUBMITTED',submitted_at=COALESCE(submitted_at,?) WHERE receipt_id=?", (at, receipt_id))
            return _restore(connection.execute("SELECT * FROM reception_receipts_v1 WHERE receipt_id=?", (receipt_id,)).fetchone())

    def register_recovery(self, record, *, captured_identity):
        identity = _identity(captured_identity)
        if type(record) is not dict or type(record.get("identity")) is not dict or type(record.get("baseline")) is not dict:
            raise ValueError("receipt_recovery_context_invalid")
        target, baseline = record["identity"], record["baseline"]
        if _identity(target) != identity:
            raise ValueError("receipt_recovery_account_mismatch")
        renderer_id = record.get("renderer_attempt_id")
        if type(renderer_id) is not str or not 0 < len(renderer_id) <= 8192 or "\x00" in renderer_id:
            raise ValueError("receipt_renderer_attempt_invalid")
        submitted = record.get("submitted_at")
        if not _time(submitted) or not 100000000000 <= submitted <= 9007199254740991:
            raise ValueError("receipt_renderer_submission_time_invalid")
        submitted = float(submitted) / 1000.0
        if submitted > self._now() + 5:
            raise ValueError("receipt_renderer_submission_time_invalid")
        ids = []
        for key in ("message_ids", "model_message_ids"):
            values = baseline.get(key, [])
            if type(values) is not list or len(values) > 4096:
                raise ValueError("receipt_baseline_invalid")
            ids.extend(values)
        if any(_id(value) != value or value is None for value in ids):
            raise ValueError("receipt_baseline_invalid")
        if baseline.get("latest_inbound_kind") != "text":
            raise ValueError("receipt_source_text_required")
        key = receipt_message_key(platform="pinduoduo", shop_id=target.get("shop_id"),
            customer_id=target.get("customer_id"), conversation_id=target.get("conversation_id"),
            source_message_id=baseline.get("latest_inbound_id"))
        context = _validate_context(PddReceiptContext(key, None, "pinduoduo", target["shop_id"], target["operator_id"],
            target["customer_id"], target["conversation_id"], baseline.get("latest_inbound_id"), baseline.get("latest_inbound_text"),
            record.get("candidate_text"), tuple(dict.fromkeys(ids)), submitted, baseline.get("document_epoch", "")))
        with self._lock, self._connection() as connection:
            if self._ledger_status(connection, key) != "SENT_UNVERIFIED":
                return None
        # cached_confirmation_present, cached snapshots and old three-column
        # rows are deliberately not receipt evidence.
        return self._save(context, renderer_attempt_id=renderer_id, submitted_at=submitted)

    def settle_from_ledger(self, receipt_id):
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM reception_receipts_v1 WHERE receipt_id=?", (receipt_id,)).fetchone()
            if row is None:
                raise ValueError("receipt_not_found")
            state = self._ledger_status(connection, row["message_key"])
            if row["state"] in _UNRESOLVED and state in {"SENT", "ANSWER_PRESENT", "CANCELLED"}:
                connection.execute("UPDATE reception_receipts_v1 SET state=? WHERE receipt_id=?",
                    ({"SENT": "SETTLED_SENT", "ANSWER_PRESENT": "SETTLED_ANSWER_PRESENT", "CANCELLED": "CANCELLED"}[state], receipt_id))
            return _restore(connection.execute("SELECT * FROM reception_receipts_v1 WHERE receipt_id=?", (receipt_id,)).fetchone())

    def list_unresolved(self, shop_id=None):
        if shop_id is not None and (_id(shop_id) != shop_id):
            raise ValueError("receipt_shop_invalid")
        with self._lock, self._connection() as connection:
            rows = connection.execute("SELECT * FROM reception_receipts_v1 WHERE state IN ('RESERVED','SUBMITTED')"
                + (" AND shop_id=?" if shop_id is not None else "") + " ORDER BY created_at,receipt_id LIMIT 4096",
                (shop_id,) if shop_id is not None else ()).fetchall()
        return [_restore(row) for row in rows]

    def begin_history_read(self, receipt_id, *, live_identity):
        identity = _identity(live_identity, document=True)
        with self._lock:
            record = self.settle_from_ledger(receipt_id)
            if record.state not in _UNRESOLVED or (record.context.shop_id, record.context.operator_id) != (identity["shop_id"], identity["operator_id"]):
                raise ReceiptConflict("receipt_read_scope_rejected")
            with self._connection() as connection:
                if self._ledger_status(connection, record.context.message_key) != "SENT_UNVERIFIED":
                    raise ReceiptConflict("receipt_ledger_not_unverified")
            now = self._now()
            self._reads = {key: value for key, value in self._reads.items()
                if value.receipt_id != receipt_id and now < value.expires_at}
            if len(self._reads) >= 64:
                raise ReceiptConflict("receipt_read_capacity")
            request_id = max(int(now * 1000), self._last_request_id + 1)
            if not 0 < request_id <= 9007199254740991:
                raise ValueError("receipt_clock_invalid")
            self._last_request_id = request_id
            ticket = PddReceiptRead(receipt_id, uuid.uuid4().hex, request_id, identity["shop_id"], identity["operator_id"],
                record.context.customer_id, identity["document_epoch"], now, now + self.read_timeout)
            self._reads[ticket.read_token] = ticket
            return ticket

    def confirm_history(self, ticket, envelope, *, live_identity):
        with self._lock:
            if type(ticket) is not PddReceiptRead or self._reads.get(ticket.read_token) is not ticket:
                return ReceiptResult("REJECTED", "RECEIPT_READ_UNKNOWN")
            try:
                identity, now = _identity(live_identity, document=True), self._now()
            except ValueError:
                self._reads.pop(ticket.read_token, None)
                return ReceiptResult("REJECTED", "RECEIPT_CURRENT_SCOPE_INVALID")
            if (not ticket.started_at <= now < ticket.expires_at or identity != {"shop_id": ticket.shop_id,
                    "operator_id": ticket.operator_id, "document_epoch": ticket.document_epoch}):
                self._reads.pop(ticket.read_token, None)
                return ReceiptResult("REJECTED", "RECEIPT_READ_EXPIRED_OR_CHANGED")
            if (type(envelope) is not dict or set(envelope) != _ENVELOPE
                    or type(envelope["schema_version"]) is not int or envelope["schema_version"] != 1
                    or envelope["platform"] != "pinduoduo" or envelope["source"] != "official_pdd_receipt_reconcile"
                    or envelope["can_send"] is not False or envelope["account_verified"] is not True
                    or envelope["read_token"] != ticket.read_token or type(envelope["request_id"]) is not int
                    or envelope["request_id"] != ticket.request_id or envelope["document_epoch"] != ticket.document_epoch
                    or envelope["identity"] != {"shop_id": ticket.shop_id, "operator_id": ticket.operator_id}):
                self._reads.pop(ticket.read_token, None)
                return ReceiptResult("REJECTED", "RECEIPT_RESPONSE_SCOPE_INVALID")
            if envelope["status"] == "PENDING" and envelope["raw"] is None:
                return ReceiptResult("PENDING", "RECEIPT_HISTORY_PENDING")
            self._reads.pop(ticket.read_token, None)
            if envelope["status"] != "READY":
                return ReceiptResult("REJECTED", "RECEIPT_HISTORY_READ_REJECTED")
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute("SELECT * FROM reception_receipts_v1 WHERE receipt_id=?", (ticket.receipt_id,)).fetchone()
                if row is None or row["state"] not in _UNRESOLVED:
                    return ReceiptResult("REJECTED", "RECEIPT_NOT_UNRESOLVED")
                record = _restore(row)
                if (record.context.shop_id, record.context.operator_id, record.context.customer_id) != (ticket.shop_id, ticket.operator_id, ticket.customer_id):
                    return ReceiptResult("REJECTED", "RECEIPT_CONTEXT_CHANGED")
                proof = _history_proof(record.context, envelope["raw"], ticket.request_id)
                if proof.status != "CONFIRMED":
                    return proof
                if self._ledger_status(connection, record.context.message_key) != "SENT_UNVERIFIED":
                    return ReceiptResult("REJECTED", "RECEIPT_LEDGER_CHANGED")
                # New-version guards are bound to the exact reservation and
                # owner. Legacy receipts have no guard table or guard row and
                # retain their historical confirmation semantics.
                has_guards = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_store_unverified_v1'").fetchone()
                guard = (connection.execute("SELECT store_key,owner,reservation_id FROM reception_store_unverified_v1 WHERE message_key=?", (record.context.message_key,)).fetchone()
                         if has_guards else None)
                if guard is not None:
                    owner = connection.execute("SELECT owner FROM reception_message_owners_v1 WHERE message_key=?", (record.context.message_key,)).fetchone()
                    if (guard["store_key"] != _store_key("pinduoduo", record.context.shop_id)
                            or guard["reservation_id"] != record.context.reservation_id or owner is None or owner["owner"] != guard["owner"]):
                        return ReceiptResult("REJECTED", "RECEIPT_GUARD_MISMATCH")
                try:
                    connection.execute("UPDATE reception_receipts_v1 SET state='CONFIRMED',confirmed_at=?,outgoing_message_id=? WHERE receipt_id=?",
                        (now, proof.outgoing_message_id, ticket.receipt_id))
                except sqlite3.IntegrityError:
                    return ReceiptResult("REJECTED", "RECEIPT_OUTBOUND_ALREADY_CLAIMED")
                changed = connection.execute("UPDATE reception_messages SET status='ANSWER_PRESENT',updated_at=? WHERE message_key=? AND status='SENT_UNVERIFIED'",
                    (now, record.context.message_key))
                if changed.rowcount != 1:
                    raise ReceiptConflict("receipt_ledger_compare_and_set_failed")
                if guard is not None:
                    removed = connection.execute("DELETE FROM reception_store_unverified_v1 WHERE store_key=? AND message_key=? AND owner=? AND reservation_id=?",
                        (guard["store_key"], record.context.message_key, guard["owner"], guard["reservation_id"]))
                    if removed.rowcount != 1:
                        raise ReceiptConflict("receipt_store_guard_compare_and_set_failed")
                return proof


def _history_proof(context, raw, request_id):
    reject = lambda reason: ReceiptResult("REJECTED", reason)
    if type(raw) is not dict or raw.get("success") is not True or type(raw.get("result")) is not dict:
        return reject("RECEIPT_HISTORY_ENVELOPE_INVALID")
    data = raw["result"]
    if (data.get("response") != "list" or data.get("result") != "ok" or _id(data.get("request_id")) != str(request_id)
            or any(key in value and (type(value[key]) is not int or value[key] != 0)
                   for value in (raw, data) for key in ("error_code", "errorCode"))):
        return reject("RECEIPT_HISTORY_ENVELOPE_INVALID")
    rows = data.get("messages")
    # The reconcile reader merges at most six pages of eleven rows while
    # hunting for a source message that scrolled out of the newest page.
    if type(rows) is not list or len(rows) > 66 or any(type(row) is not dict for row in rows):
        return reject("RECEIPT_HISTORY_ROWS_INVALID")
    sources = [row for row in rows if _id(row.get("msg_id")) == context.source_message_id]
    if len(sources) != 1:
        return reject("RECEIPT_SOURCE_MISSING_OR_AMBIGUOUS")
    source = sources[0]
    sender, target = source.get("from"), source.get("to")
    if (type(sender) is not dict or type(target) is not dict or sender.get("role") != "user"
            or _id(sender.get("uid")) != context.customer_id or target.get("role") != "mall_cs"
            or not any(_id(target.get(key)) == context.shop_id for key in ("mall_id", "uid"))
            or any(key in target and _id(target[key]) != context.shop_id for key in ("mall_id", "uid"))
            or type(source.get("type")) is not int or source["type"] != 0 or source.get("content") != context.source_text):
        return reject("RECEIPT_SOURCE_SCOPE_OR_BODY_MISMATCH")
    candidates = []
    for row in rows:
        mid, sender, target = _id(row.get("msg_id")), row.get("from"), row.get("to")
        if mid is None or mid in context.baseline_message_ids or type(sender) is not dict or type(target) is not dict:
            continue
        if (type(row.get("type")) is int and row["type"] == 0 and row.get("content") == context.candidate_text
                and sender.get("role") == "mall_cs" and _id(sender.get("mall_id")) == context.shop_id
                and _id(sender.get("uid")) == context.shop_id and _id(sender.get("csid")) is not None
                and target.get("role") == "user" and _id(target.get("uid")) == context.customer_id
                and type(row.get("manual_reply")) is int and row["manual_reply"] == 1
                and type(row.get("is_aut")) is int and row["is_aut"] == 0 and rows.index(row) < rows.index(source)):
            candidates.append(row)
    if len(candidates) != 1:
        return reject("RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS")
    sent = candidates[0]
    mid = _id(sent["msg_id"])
    if sum(_id(row.get("msg_id")) == mid for row in rows) != 1:
        return reject("RECEIPT_OUTBOUND_ID_AMBIGUOUS")
    # Require an adjacent/direct predecessor shape; timestamps alone do not
    # establish which buyer message a later answer addresses.
    sent_at, source_at = _stamp(sent.get("ts")), _stamp(source.get("ts"))
    if (_id(sent.get("pre_msg_id")) != context.source_message_id
            or rows.index(source) != rows.index(sent) + 1
            or (sent.get("ts") is not None and sent_at is None)
            or (source.get("ts") is not None and source_at is None)
            or (sent_at is not None and source_at is not None and sent_at < source_at)):
        return reject("RECEIPT_OUTBOUND_ORDER_UNVERIFIED")
    # The browser click has no bound send ACK. An identical manual answer is
    # enough to stop duplicate replies, but must never count as our own send.
    return ReceiptResult("CONFIRMED", "RECEIPT_OFFICIAL_ANSWER_PRESENT", mid)


def build_pdd_receipt_reconcile_script(ticket, *, account_script=None):
    if (type(ticket) is not PddReceiptRead or not _epoch(ticket.document_epoch)
            or re.fullmatch(r"[a-f0-9]{32}", ticket.read_token) is None):
        raise ValueError("receipt_read_ticket_invalid")
    if account_script is None:
        from core.reception_dom import build_account_identity_script
        account_script = build_account_identity_script("pinduoduo")
    started_ms, expires_ms = int(ticket.started_at * 1000), int(ticket.expires_at * 1000)
    cfg = {"readToken": ticket.read_token, "requestId": ticket.request_id, "shopId": ticket.shop_id,
        "operatorId": ticket.operator_id, "customerId": ticket.customer_id, "documentEpoch": ticket.document_epoch,
        "timeoutMs": 4000, "startedAtMs": started_ms, "expiresAtMs": expires_ms,
        "ttlMs": expires_ms - started_ms}
    return "/* readonly_pdd_receipt_reconcile */(" + _SOURCE.read_text("utf-8") + ")(" + json.dumps(cfg, ensure_ascii=True) + ",()=>" + account_script + ");"
