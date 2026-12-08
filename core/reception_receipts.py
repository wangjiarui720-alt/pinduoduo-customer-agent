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
from core.reception_media import observed_image_url, pdd_video_row


_UNRESOLVED = ("RESERVED", "SUBMITTED")
_PDD_HOLD_MIN_AGE_SECONDS = 180
PDD_AGED_RECEIPT_SECONDS = 300
PDD_MAX_HISTORY_READ_SECONDS = 30
_OUTBOUND_UNPROVEN = frozenset({"RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS", "RECEIPT_OUTBOUND_ORDER_UNVERIFIED"})
PDD_ALTERNATE_ANSWER_PRESENT = "RECEIPT_OFFICIAL_ALTERNATE_ANSWER_PRESENT"
PDD_NEWER_EXCHANGE_VERIFIED = "RECEIPT_NEWER_EXCHANGE_VERIFIED"
_SOURCE = Path(__file__).with_name("reception_pdd_receipt_reconcile.js")
_PAYMENT_SAFETY_TEXT = (
    "为保障您的购物权益和资金安全，请联系商家客服使用小额打款或小额收款。"
    "请勿在其他平台与商家进行资金往来！"
)
_ENVELOPE = frozenset({"schema_version", "platform", "source", "status", "can_send", "read_token",
    "request_id", "document_epoch", "identity", "account_verified", "raw"})
PDD_OUTBOUND_PROOF_DETAILS = frozenset({
    "OUTBOUND_MULTIPLE_CANDIDATES", "OUTBOUND_BODY_METADATA_MISMATCH",
    "OUTBOUND_EXPECTED_BODY_IN_BASELINE", "OUTBOUND_DIFFERENT_SHOP_TEXT", "OUTBOUND_NO_NEW_SHOP_TEXT",
})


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
    source_kind: str = "text"
    source_image_url: str = field(default="", repr=False)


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
    source_message_id: str = field(repr=False)
    document_epoch: str = field(repr=False)
    started_at: float
    expires_at: float
    slow_history_retry: bool = False


@dataclass(frozen=True)
class ReceiptResult:
    status: str
    reason: str
    outgoing_message_id: str | None = field(default=None, repr=False)
    diagnostic_detail: str = "NONE"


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
            or not (context.source_kind == "text" and context.source_image_url == ""
                    or context.platform == "pinduoduo" and context.source_kind == "video"
                    and context.source_text == "[视频]" and context.source_image_url == ""
                    or observed_image_url(context.platform, context.source_kind, context.source_text, context.source_image_url))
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


def _message_number(value):
    value = _id(value)
    return int(value) if value and re.fullmatch(r"[1-9][0-9]{0,19}", value) else None


def isolated_pdd_buyers(connection, *, source_message_id=None):
    """Return validated holds that still apply to this source or an unknown source."""
    if connection.execute("SELECT 1 FROM reception_pdd_delivery_holds_v1 LIMIT 1").fetchone() is None:
        return frozenset()
    cursor = connection.execute("""
        SELECT r.*, h.store_key AS held_store_key, h.reservation_id AS held_reservation,
               a.message_key AS active_message_key
        FROM reception_pdd_delivery_holds_v1 h
        LEFT JOIN reception_receipts_v1 r ON r.message_key=h.message_key
        LEFT JOIN reception_store_unverified_v1 a
               ON a.message_key=h.message_key OR a.reservation_id=h.reservation_id
        LIMIT 257
    """)
    cursor.row_factory = sqlite3.Row
    rows = cursor.fetchall()
    if len(rows) > 256:
        raise ReceiptConflict("receipt_hold_capacity")
    source_number = _message_number(source_message_id)
    has_boundaries = source_number is not None and connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_pdd_hold_boundaries_v1'").fetchone()
    targets = set()
    for row in rows:
        if row["receipt_id"] is None or row["active_message_key"] is not None:
            raise ReceiptConflict("receipt_hold_context_missing_or_ambiguous")
        record = _restore(row)
        context = record.context
        if (context.platform != "pinduoduo" or record.state != "SUBMITTED" or not _time(record.submitted_at)
                or record.submitted_at < context.created_at or record.confirmed_at is not None
                or record.outgoing_message_id is not None
                or context.reservation_id != row["held_reservation"]
                or _store_key("pinduoduo", context.shop_id) != row["held_store_key"]):
            raise ReceiptConflict("receipt_hold_context_invalid")
        if has_boundaries:
            boundary = connection.execute(
                "SELECT later_source_id,later_outgoing_id,checked_at FROM reception_pdd_hold_boundaries_v1 "
                "WHERE message_key=? AND reservation_id=?", (context.message_key, context.reservation_id),
            ).fetchone()
            if boundary:
                original = _message_number(context.source_message_id)
                later_source, later_outgoing = map(_message_number, boundary[:2])
                if (None not in (original, later_source, later_outgoing)
                        and _time(boundary[2]) and boundary[2] >= record.submitted_at
                        and original < later_source < later_outgoing < source_number):
                    continue
        targets.add((row["held_store_key"], context.customer_id))
    return frozenset(targets)


class PddReceiptStore:
    def __init__(self, db_path, *, clock=time.time, read_timeout=15.0):
        if not callable(clock) or not _time(read_timeout) or not 1 <= read_timeout <= PDD_MAX_HISTORY_READ_SECONDS:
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
            connection.execute("""CREATE TABLE IF NOT EXISTS reception_pdd_hold_boundaries_v1 (
                message_key TEXT PRIMARY KEY, reservation_id TEXT NOT NULL, later_source_id TEXT NOT NULL,
                later_outgoing_id TEXT NOT NULL, checked_at REAL NOT NULL)""")
            # Keep the exact cancelled generation readable by its original ID.
            # Existing ledger joins continue to see a single current receipt per message.
            connection.execute("""CREATE TABLE IF NOT EXISTS reception_pdd_not_sent_receipts_v1 (
                receipt_id TEXT PRIMARY KEY, reservation_id TEXT NOT NULL UNIQUE, message_key TEXT NOT NULL,
                platform TEXT NOT NULL, shop_id TEXT NOT NULL, context_json TEXT NOT NULL, created_at REAL NOT NULL,
                recorded_at REAL NOT NULL, evidence_digest TEXT)""")
            connection.execute("""CREATE INDEX IF NOT EXISTS pdd_not_sent_message_v1
                ON reception_pdd_not_sent_receipts_v1(message_key)""")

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
            return _restore(row) if row else self._recorded_cancellation(connection, receipt_id)

    @staticmethod
    def _recorded_cancellation(connection, receipt_id):
        row = connection.execute("""SELECT *, 'CANCELLED' AS state, NULL AS submitted_at,
            NULL AS confirmed_at, NULL AS outgoing_message_id FROM reception_pdd_not_sent_receipts_v1
            WHERE receipt_id=?""", (receipt_id,)).fetchone()
        return _restore(row) if row is not None else None

    def record_owned_not_sent(self, receipt_id, reservation_id, *, evidence_digest=None):
        """Record a positively verified, pre-effect adapter result for this reservation.

        A legacy receipt already marked CANCELLED requires independently matched
        original adapter evidence. A message-level cancellation alone is never imported.
        """
        if (not reservation_id or (evidence_digest is not None and
                (type(evidence_digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", evidence_digest)))):
            raise ReceiptConflict("receipt_not_sent_evidence_invalid")
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = self._recorded_cancellation(connection, receipt_id)
            if prior is not None and prior.context.reservation_id == reservation_id:
                return prior
            row = connection.execute("SELECT * FROM reception_receipts_v1 WHERE receipt_id=?", (receipt_id,)).fetchone()
            if (row is None or row["reservation_id"] != reservation_id or
                    row["state"] != ("RESERVED" if evidence_digest is None else "CANCELLED") or
                    any(row[k] is not None for k in ("renderer_attempt_id", "submitted_at", "confirmed_at", "outgoing_message_id"))):
                raise ReceiptConflict("receipt_not_sent_generation_mismatch")
            record = _restore(row)
            key = record.context.message_key
            settled = connection.execute("""SELECT 1 FROM reception_messages m
                JOIN reception_unsent_origin_v1 u ON u.message_key=m.message_key AND u.status=m.status
                WHERE m.message_key=? AND m.status='CANCELLED' AND u.origin='OWNED_NOT_SENT'
                AND NOT EXISTS (SELECT 1 FROM reception_unverified_guards_v1 WHERE message_key=m.message_key OR reservation_id=?)
                AND NOT EXISTS (SELECT 1 FROM reception_message_owners_v1 WHERE message_key=m.message_key)
                AND NOT EXISTS (SELECT 1 FROM reception_settlement_audit_v1 WHERE message_key=m.message_key)
                AND NOT EXISTS (SELECT 1 FROM reception_reminder_recheck_v1 WHERE message_key=m.message_key)""",
                (key, reservation_id)).fetchone()
            if settled is None:
                raise ReceiptConflict("receipt_not_sent_ledger_mismatch")
            connection.execute("""INSERT INTO reception_pdd_not_sent_receipts_v1
                (receipt_id,reservation_id,message_key,platform,shop_id,context_json,created_at,recorded_at,evidence_digest)
                SELECT receipt_id,reservation_id,message_key,platform,shop_id,context_json,created_at,?,?
                FROM reception_receipts_v1 WHERE receipt_id=?""", (self._now(), evidence_digest, receipt_id))
            connection.execute("UPDATE reception_receipts_v1 SET state='CANCELLED' WHERE receipt_id=?", (receipt_id,))
            return replace(record, state="CANCELLED")

    def _retire_for_retry(self, connection, row, context):
        old = _restore(row)
        recorded = self._recorded_cancellation(connection, old.receipt_id)
        identity = ("platform", "shop_id", "operator_id", "customer_id", "conversation_id", "source_message_id",
                    "source_kind", "source_text", "source_image_url")
        if (old.state != "CANCELLED" or old != recorded or row["renderer_attempt_id"] is not None
                or context.reservation_id == old.context.reservation_id or context.created_at < old.context.created_at
                or any(getattr(context, k) != getattr(old.context, k) for k in identity)):
            raise ReceiptConflict("receipt_context_conflict")
        # The live store fence must belong to this new generation, not to the
        # cancelled generation or another buyer. Share the transaction with the swap.
        guard = connection.execute("""SELECT 1 FROM reception_store_unverified_v1 g
            JOIN reception_message_owners_v1 o ON o.message_key=g.message_key AND o.owner=g.owner
            WHERE g.store_key=? AND g.message_key=? AND g.reservation_id=?
            AND NOT EXISTS (SELECT 1 FROM reception_pdd_delivery_holds_v1 WHERE message_key=g.message_key)
            AND NOT EXISTS (SELECT 1 FROM reception_settlement_audit_v1 WHERE message_key=g.message_key)
            AND NOT EXISTS (SELECT 1 FROM reception_reminder_recheck_v1 WHERE message_key=g.message_key)""",
            (_store_key(context.platform, context.shop_id), context.message_key, context.reservation_id)).fetchone()
        if guard is None:
            raise ReceiptConflict("receipt_retry_guard_mismatch")
        connection.execute("DELETE FROM reception_receipts_v1 WHERE receipt_id=?", (old.receipt_id,))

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
            if context.reservation_id is not None and connection.execute(
                    "SELECT 1 FROM reception_pdd_not_sent_receipts_v1 WHERE reservation_id=?",
                    (context.reservation_id,)).fetchone():
                raise ReceiptConflict("receipt_reservation_retired")
            if renderer_attempt_id is not None and connection.execute(
                    "SELECT 1 FROM reception_pdd_not_sent_receipts_v1 WHERE message_key=?",
                    (context.message_key,)).fetchone():
                # An imported renderer attempt has no Python reservation ID.
                raise ReceiptConflict("receipt_renderer_generation_ambiguous")
            old = connection.execute("SELECT * FROM reception_receipts_v1 WHERE message_key=?", (context.message_key,)).fetchone()
            if old is not None and old["state"] == "CANCELLED" and renderer_attempt_id is None:
                self._retire_for_retry(connection, old, context)
                old = None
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
        source_kind = baseline.get("latest_inbound_kind")
        if source_kind not in ("text", "image", "video"):
            raise ValueError("receipt_source_text_required")
        key = receipt_message_key(platform="pinduoduo", shop_id=target.get("shop_id"),
            customer_id=target.get("customer_id"), conversation_id=target.get("conversation_id"),
            source_message_id=baseline.get("latest_inbound_id"))
        context = _validate_context(PddReceiptContext(key, None, "pinduoduo", target["shop_id"], target["operator_id"],
            target["customer_id"], target["conversation_id"], baseline.get("latest_inbound_id"), baseline.get("latest_inbound_text"),
            record.get("candidate_text"), tuple(dict.fromkeys(ids)), submitted, baseline.get("document_epoch", ""),
            source_kind, baseline.get("latest_inbound_image_url", "")))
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
                retired = self._recorded_cancellation(connection, receipt_id)
                if retired is not None:
                    return retired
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
        return self._begin_history_read(receipt_id, live_identity, slow_retry=False)

    def begin_aged_history_retry(self, receipt_id, *, live_identity):
        """Create a fresh read-only ticket for a repeatedly delayed, aged submission."""
        return self._begin_history_read(receipt_id, live_identity, slow_retry=True)

    def _begin_history_read(self, receipt_id, live_identity, *, slow_retry):
        identity = _identity(live_identity, document=True)
        with self._lock:
            record = self.settle_from_ledger(receipt_id)
            if record.state not in _UNRESOLVED or (record.context.shop_id, record.context.operator_id) != (identity["shop_id"], identity["operator_id"]):
                raise ReceiptConflict("receipt_read_scope_rejected")
            with self._connection() as connection:
                if self._ledger_status(connection, record.context.message_key) != "SENT_UNVERIFIED":
                    raise ReceiptConflict("receipt_ledger_not_unverified")
            now = self._now()
            if slow_retry and (record.state != "SUBMITTED" or record.submitted_at is None
                               or now - record.submitted_at < PDD_AGED_RECEIPT_SECONDS):
                raise ReceiptConflict("receipt_read_scope_rejected")
            duration = min(2 * self.read_timeout, PDD_MAX_HISTORY_READ_SECONDS) if slow_retry else self.read_timeout
            self._reads = {key: value for key, value in self._reads.items()
                if value.receipt_id != receipt_id and now < value.expires_at}
            if len(self._reads) >= 64:
                raise ReceiptConflict("receipt_read_capacity")
            request_id = max(int(now * 1000), self._last_request_id + 1)
            if not 0 < request_id <= 9007199254740991:
                raise ValueError("receipt_clock_invalid")
            self._last_request_id = request_id
            ticket = PddReceiptRead(receipt_id, uuid.uuid4().hex, request_id, identity["shop_id"], identity["operator_id"],
                record.context.customer_id, record.context.source_message_id, identity["document_epoch"],
                now, now + duration, slow_history_retry=slow_retry)
            self._reads[ticket.read_token] = ticket
            return ticket

    def confirm_history(self, ticket, envelope, *, live_identity):
        return self._finish_history(ticket, envelope, live_identity=live_identity, isolate_unverified=False)

    def reconcile_idle_store_history(self, ticket, envelope, *, live_identity):
        """Reconcile an idle store's aged dispatch, retaining its buyer fence."""
        return self._finish_history(ticket, envelope, live_identity=live_identity, isolate_unverified=True)

    def is_buyer_isolated(self, record):
        """Recheck the exact persistent buyer hold before releasing an in-memory handoff."""
        if type(record) is not ReceiptRecord or record.state != "SUBMITTED" or not record.context.reservation_id:
            return False
        return self.isolated_submission(record.context.message_key) == record

    def isolated_submission(self, message_key):
        """Return the unresolved submission evidenced by this exact durable buyer hold."""
        with self._connection() as connection:
            row = connection.execute("""
                SELECT r.*, h.store_key AS held_store_key FROM reception_receipts_v1 r
                JOIN reception_pdd_delivery_holds_v1 h
                     ON h.message_key=r.message_key AND h.reservation_id=r.reservation_id
                JOIN reception_messages m ON m.message_key=r.message_key AND m.status='SENT_UNVERIFIED'
                JOIN reception_message_owners_v1 o ON o.message_key=h.message_key AND o.owner=h.owner
                WHERE r.message_key=? AND r.state='SUBMITTED' AND r.confirmed_at IS NULL
                  AND r.outgoing_message_id IS NULL AND NOT EXISTS (
                    SELECT 1 FROM reception_store_unverified_v1 a
                    WHERE a.message_key=h.message_key OR a.reservation_id=h.reservation_id
                )
            """, (message_key,)).fetchone()
            if row is None:
                return None
            record = _restore(row)
            if (row["held_store_key"] != _store_key("pinduoduo", record.context.shop_id)
                    or not _time(record.submitted_at) or record.submitted_at < record.context.created_at):
                return None
            return record

    def _finish_history(self, ticket, envelope, *, live_identity, isolate_unverified):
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
                if (record.context.shop_id, record.context.operator_id, record.context.customer_id,
                        record.context.source_message_id) != (ticket.shop_id, ticket.operator_id, ticket.customer_id,
                                                               ticket.source_message_id):
                    return ReceiptResult("REJECTED", "RECEIPT_CONTEXT_CHANGED")
                submission = (record.submitted_at, now) if record.state == "SUBMITTED" else None
                proof = _history_proof(record.context, envelope["raw"], ticket.request_id, submission_window=submission)
                # These failures already prove the exact incoming source. A
                # matching but unlinked answer still leaves this buyer unverified.
                if proof.status != "CONFIRMED" and proof.reason not in _OUTBOUND_UNPROVEN:
                    return proof
                if self._ledger_status(connection, record.context.message_key) != "SENT_UNVERIFIED":
                    return ReceiptResult("REJECTED", "RECEIPT_LEDGER_CHANGED")
                # New-version guards are bound to the exact reservation and
                # owner. Legacy receipts have no guard table or guard row and
                # retain their historical confirmation semantics.
                has_holds = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_pdd_delivery_holds_v1'").fetchone()
                original_table = ("reception_unverified_guards_v1" if has_holds else
                                  "reception_store_unverified_v1")
                has_guards = connection.execute("SELECT 1 FROM sqlite_master WHERE name=? AND type IN ('table','view')", (original_table,)).fetchone()
                if has_holds and not has_guards:
                    return ReceiptResult("REJECTED", "RECEIPT_GUARD_MISMATCH")
                guard_rows = (connection.execute(f"SELECT store_key,owner,reservation_id FROM {original_table} WHERE message_key=?",
                                                  (record.context.message_key,)).fetchall() if has_guards else [])
                if len(guard_rows) > 1:
                    return ReceiptResult("REJECTED", "RECEIPT_GUARD_MISMATCH")
                guard = guard_rows[0] if guard_rows else None
                if guard is not None:
                    owner = connection.execute("SELECT owner FROM reception_message_owners_v1 WHERE message_key=?", (record.context.message_key,)).fetchone()
                    if (guard["store_key"] != _store_key("pinduoduo", record.context.shop_id)
                            or guard["reservation_id"] != record.context.reservation_id or owner is None or owner["owner"] != guard["owner"]):
                        return ReceiptResult("REJECTED", "RECEIPT_GUARD_MISMATCH")
                fields = ((guard["store_key"], record.context.message_key, guard["owner"], guard["reservation_id"])
                          if guard is not None else None)
                held = (has_holds and fields is not None and connection.execute(
                    "SELECT 1 FROM reception_pdd_delivery_holds_v1 "
                    "WHERE store_key=? AND message_key=? AND owner=? AND reservation_id=?", fields).fetchone())
                aged_submission = (record.state == "SUBMITTED" and _time(record.submitted_at)
                    and record.context.created_at <= record.submitted_at <= now - _PDD_HOLD_MIN_AGE_SECONDS
                    and record.confirmed_at is None and record.outgoing_message_id is None)
                if proof.status != "CONFIRMED" and held and aged_submission:
                    # Only a previously isolated send can use evidence that
                    # another linked merchant answer already covered the source.
                    proof = _history_proof(record.context, envelope["raw"], ticket.request_id,
                                           alternate_window=(record.submitted_at, now))
                    if proof.reason in _OUTBOUND_UNPROVEN:
                        boundary = _newer_exchange(record, envelope["raw"]["result"]["messages"], now)
                        if boundary:
                            saved = connection.execute(
                                "INSERT OR IGNORE INTO reception_pdd_hold_boundaries_v1 VALUES (?,?,?,?,?)",
                                (record.context.message_key, record.context.reservation_id, *boundary, now))
                            if saved.rowcount == 1:
                                return ReceiptResult("BOUNDED", PDD_NEWER_EXCHANGE_VERIFIED)
                if proof.status != "CONFIRMED":
                    if not isolate_unverified:
                        return proof
                    if held:
                        return ReceiptResult("ISOLATED", "RECEIPT_BUYER_DELIVERY_HELD",
                                             diagnostic_detail=proof.diagnostic_detail)
                    if (not has_holds or fields is None or not aged_submission
                            or connection.execute("SELECT count(*) FROM reception_pdd_delivery_holds_v1").fetchone()[0] >= 256):
                        return proof
                    connection.execute("INSERT INTO reception_pdd_delivery_holds_v1 VALUES (?,?,?,?)", fields)
                    self._remove_guard(connection, "reception_store_unverified_v1", fields)
                    return ReceiptResult("ISOLATED", "RECEIPT_BUYER_DELIVERY_HELD",
                                         diagnostic_detail=proof.diagnostic_detail)
                try:
                    connection.execute("UPDATE reception_receipts_v1 SET state='CONFIRMED',confirmed_at=?,outgoing_message_id=? WHERE receipt_id=?",
                        (now, proof.outgoing_message_id, ticket.receipt_id))
                except sqlite3.IntegrityError:
                    return ReceiptResult("REJECTED", "RECEIPT_OUTBOUND_ALREADY_CLAIMED")
                changed = connection.execute("UPDATE reception_messages SET status='ANSWER_PRESENT',updated_at=? WHERE message_key=? AND status='SENT_UNVERIFIED'",
                    (now, record.context.message_key))
                if changed.rowcount != 1:
                    raise ReceiptConflict("receipt_ledger_compare_and_set_failed")
                if fields is not None:
                    table = "reception_pdd_delivery_holds_v1" if held else "reception_store_unverified_v1"
                    self._remove_guard(connection, table, fields)
                    if held:
                        connection.execute("DELETE FROM reception_pdd_hold_boundaries_v1 "
                                           "WHERE message_key=? AND reservation_id=?", (fields[1], fields[3]))
                return proof

    @staticmethod
    def _remove_guard(connection, table, fields):
        removed = connection.execute(f"DELETE FROM {table} WHERE store_key=? AND message_key=? AND owner=? AND reservation_id=?",
                                     fields)
        if removed.rowcount != 1:
            raise ReceiptConflict("receipt_store_guard_compare_and_set_failed")


def _history_buyer_to_shop(row, context):
    sender, target = row.get("from"), row.get("to")
    return (type(sender) is dict and type(target) is dict and sender.get("role") == "user"
            and _id(sender.get("uid")) == context.customer_id and target.get("role") == "mall_cs"
            and any(_id(target.get(key)) == context.shop_id for key in ("mall_id", "uid"))
            and all(_id(target[key]) == context.shop_id for key in ("mall_id", "uid") if key in target))


def _history_shop_to_buyer(row, context):
    sender, target = row.get("from"), row.get("to")
    return (type(sender) is dict and type(target) is dict and sender.get("role") == "mall_cs"
            and _id(sender.get("mall_id")) == context.shop_id and _id(sender.get("uid")) == context.shop_id
            and target.get("role") == "user" and _id(target.get("uid")) == context.customer_id)


def _payment_safety_notice(row, context):
    info = row.get("info")
    return ("template_name" not in row and "manual_reply" not in row
            and type(row.get("is_aut")) is int and row["is_aut"] == 0
            and row.get("content") == _PAYMENT_SAFETY_TEXT and type(info) is dict
            and type(info.get("version")) is int and info["version"] == 1
            and type(info.get("mall_item_content")) is list
            and any(type(item) is dict and item.get("type") == "menu_item" for item in info["mall_item_content"])
            and _history_shop_to_buyer(row, context))


def _plain_buyer_message(row):
    hint_fields = ("is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
                   "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system")
    return (type(row.get("is_aut")) is int and row["is_aut"] == 0 and row.get("template_name") is None
            and row.get("manual_reply", 0) == 0 and row.get("conv_silent", False) is False
            and "context" not in row and "mall_context" not in row and not any(row.get(key, 0) != 0 for key in hint_fields))


def _merchant_reply_prompt(row):
    info = row.get("info")
    if type(info) is not dict or type(info.get("version")) is not int or info["version"] != 1:
        return False
    body, parts = row.get("content"), info.get("mall_item_content")
    if type(body) is not str or type(parts) is not list or any(type(item) is not dict for item in parts):
        return False
    kinds = [item.get("type") for item in parts]
    if row.get("template_name") == "mall_robot_same_answer":
        return (kinds == ["text"] and body == "机器人反复出现相同的答案内容，请人工检查并跟进"
                and info.get("mall_content") == body)
    if row.get("template_name") == "remind_customer_service_mall":
        return kinds == ["text"] and body.rstrip() == "消费者催促您，请尽快回复！"
    return (row.get("template_name") == "guide_merchant_tips" and kinds == ["text", "menu_item"]
            and body == "您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置")


def _prior_robot_answer(context, rows, source_index, source_at):
    if source_index + 1 >= len(rows):
        return False
    prior = rows[source_index + 1]
    expected = _id(rows[source_index].get("pre_msg_id"))
    if prior.get("type") == 74 and prior.get("template_name") == "merchant_robot_open_guide_hint":
        guide, guide_id, guide_at = prior, _id(prior.get("msg_id")), _stamp(prior.get("ts"))
        info, body = guide.get("info"), guide.get("content")
        if (source_index + 2 >= len(rows) or guide_id is None or guide_id != expected
                or guide_id not in context.baseline_message_ids or sum(_id(r.get("msg_id")) == guide_id for r in rows) != 1
                or guide_at is None or guide_at > source_at or not _history_shop_to_buyer(guide, context)
                or type(guide.get("type")) is not int or type(guide.get("no_unreply_hint")) is not int or guide["no_unreply_hint"] != 1
                or type(guide.get("is_aut")) is not int or guide["is_aut"] != 0 or "manual_reply" in guide
                or guide.get("conv_silent", False) is not False or type(info) is not dict
                or type(info.get("content")) is not list or not info["content"]
                or type(body) is not str or "机器人" not in body or "接待" not in body):
            return False
        prior, expected, source_at = rows[source_index + 2], _id(guide.get("pre_msg_id")), guide_at
    prior_id, prior_at = _id(prior.get("msg_id")), _stamp(prior.get("ts"))
    return (prior_id is not None and prior_id == expected and prior_id in context.baseline_message_ids
            and sum(_id(row.get("msg_id")) == prior_id for row in rows) == 1
            and prior_at is not None and prior_at <= source_at and _history_shop_to_buyer(prior, context)
            and type(prior.get("type")) is int and prior["type"] == 0
            and prior.get("template_name") == "mall_robot_text_msg" and prior.get("conv_silent", False) is False
            and type(prior.get("is_aut")) is int and prior["is_aut"] == 0
            and type(prior.get("manual_reply")) is int and prior["manual_reply"] == 1
            and _text(prior.get("content"), 8000) and prior["content"].strip() != context.candidate_text.strip())


def _shipping_delay_notice(row, context):
    buyer_text = "已催促商家尽快发货，请您耐心等待"
    merchant_text = "订单已发货延误，消费者催促尽快发货，请您尽快发出，若库存不足，建议您申请缺货。"
    info = row.get("info")
    if type(info) is not dict or type(info.get("version")) is not int or info["version"] != 0:
        return False

    def one_text(items, text):
        return (type(items) is list and len(items) == 1 and type(items[0]) is dict
                and items[0].get("type") == "text" and items[0].get("text") == text)

    flags = ("is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
             "no_reply_hint", "is_system_message", "is_system")
    return (row.get("content") == buyer_text and info.get("mall_content") == merchant_text
            and one_text(info.get("item_content"), buyer_text) and one_text(info.get("mall_item_content"), merchant_text)
            and all(type(row.get(key, 0)) is int and row.get(key, 0) == 0 for key in flags)
            and type(row.get("is_aut")) is int and row["is_aut"] == 0 and _history_shop_to_buyer(row, context))


def _service_ticket_notice(ticket):
    notice = "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理"
    info = ticket.get("info")
    if type(info) is not dict:
        return False
    parts = info.get("mall_item_content")
    return (ticket.get("content") == notice and type(info.get("version")) is int and info["version"] == 1
            and info.get("mall_content") == notice and type(parts) is list and len(parts) == 2
            and all(type(part) is dict for part in parts)
            and [part.get("type") for part in parts] == ["text", "menu_item"]
            and "manual_reply" not in ticket and type(ticket.get("is_aut")) is int and ticket["is_aut"] == 0)


def _hosted_work_order_notices(warning, ticket):
    card = warning.get("info")
    return (_service_ticket_notice(ticket) and type(card) is dict
            and warning.get("content") == "请尽快解决售后问题，避免平台介入退款"
            and type(card.get("title")) is str and type(card.get("goods_info")) is dict
            and type(card.get("text_list")) is list and type(card.get("mbtn_list")) is list
            and "no_unreply_hint" not in warning and "manual_reply" not in warning
            and type(warning.get("is_aut")) is int and warning["is_aut"] == 0)


def _robot_handoff_notice(row):
    info, body = row.get("info"), row.get("content")
    return (type(info) is dict and type(info.get("version")) is int and info["version"] == 0
            and type(body) is str and "机器人" in body and "人工" in body and info.get("mall_content") == body
            and type(info.get("mall_complaint_ts")) is int and "manual_reply" not in row
            and type(row.get("is_aut")) is int and row["is_aut"] == 0)


def _history_notice_link(context, rows, sent_index, source_index, sent_at, source_at):
    """Verify an observed chain of adjacent non-reply platform notices."""
    if source_index - sent_index not in (2, 3, 4) or source_at is None or sent_at is None:
        return False
    hints = rows[sent_index + 1:source_index]
    kinds = tuple((hint.get("type"), hint.get("template_name")) for hint in hints)
    if any(type(kind) is not int for kind, _ in kinds):
        return False
    mediation_chain = context.source_kind == "text" and kinds == (
        (8, "no_aftersales_hosting_warning_card"),
        (64, "aftersale_mediate_process_chat_v2"),
        (8, "dispute_warning"),
    )
    hosting_warning = kinds == ((8, "aftersales_hosting_warning_card"),)
    non_hosted_warning = kinds == ((8, "no_aftersales_hosting_warning_card"),)
    service_warning = kinds == ((8, "service_todo_warning"),)
    hosted_work_order = kinds == ((8, "aftersales_hosting_warning_card"), (31, "service_todo_system_hint"))
    transfer_tickets = (len(hints) >= 2 and kinds[-1] == (31, "merchant_robot_system_hint_to_merchant_alone_text")
                        and all(kind == (31, "service_todo_system_hint") for kind in kinds[:-1]))
    merchant_notice = None
    if hosting_warning or non_hosted_warning or service_warning:
        hint = hints[0]
        info = hint.get("info")
        fields = {"goods_info", "text_list", "title"}
        if (context.source_kind != "text" or type(info) is not dict or not fields <= info.keys()
                or "manual_reply" in hint or "no_unreply_hint" in hint or "is_aut" not in hint):
            return False
        if hosting_warning and "mbtn_list" not in info:
            return False
        if service_warning:
            source = rows[source_index]
            if (info.keys() != fields | {"mbtn_list"} or type(info["goods_info"]) is not dict
                    or type(info["title"]) is not str or type(info["text_list"]) is not list
                    or type(info["mbtn_list"]) is not list or source.get("template_name") is not None
                    or rows[sent_index].get("content") != context.candidate_text
                    or rows[sent_index].get("conv_silent", False) is not False):
                return False
        # A standalone non-hosted warning was observed with a visible, exact
        # draft and no action buttons. A different answer is still unverified.
        if non_hosted_warning and (info.keys() != fields or type(info["goods_info"]) is not dict
                or type(info["text_list"]) is not list or type(info["title"]) is not str
                or rows[sent_index].get("content") != context.candidate_text
                or rows[sent_index].get("conv_silent", False) is not False):
            return False
    elif hosted_work_order or transfer_tickets:
        sent = rows[sent_index]
        if (context.source_kind != "text" or not _plain_buyer_message(rows[source_index])
                or sent.get("content") != context.candidate_text or sent.get("conv_silent", False) is not False):
            return False
        if hosted_work_order and not _hosted_work_order_notices(*hints):
            return False
        if transfer_tickets and not (_robot_handoff_notice(hints[-1]) and all(_service_ticket_notice(h) for h in hints[:-1])):
            return False
    elif kinds in (((31, "guide_merchant_tips"),), ((31, "guide_merchant_tips"), (41, "user_source")),
                   ((31, "remind_customer_service_mall"),), ((31, "remind_customer_service_mall"), (41, "user_source")),
                   ((31, "mall_robot_same_answer"),)):
        prompt, source = hints[0], rows[source_index]
        if (context.source_kind != "text" or not _plain_buyer_message(source)
                or rows[sent_index].get("content") != context.candidate_text or rows[sent_index].get("conv_silent", False) is not False
                or type(prompt.get("is_aut")) is not int or prompt["is_aut"] != 0 or not _merchant_reply_prompt(prompt)):
            return False
        # The extra goods-entry card was verified before dispatch. Require its
        # explicit origin flag as well as the scope, baseline and links below.
        if len(hints) == 2 and type(hints[1].get("is_aut")) is not int:
            return False
        if prompt.get("template_name") == "mall_robot_same_answer" and not _prior_robot_answer(context, rows, source_index, source_at):
            return False
    elif kinds in (((31, "delay_ship_3_d_urge_mall_b_c"),),
                   ((31, "delay_ship_3_d_urge_mall_b_c"), (31, "service_todo_system_hint"),
                    (31, "merchant_robot_system_hint_to_merchant_alone_text"))):
        prompt = hints[0]
        if (context.source_kind != "text" or not _plain_buyer_message(rows[source_index])
                or rows[sent_index].get("content") != context.candidate_text
                or rows[sent_index].get("conv_silent", False) is not False or not _shipping_delay_notice(prompt, context)):
            return False
        if len(hints) == 3 and not (_service_ticket_notice(hints[1]) and _robot_handoff_notice(hints[2])):
            return False
        merchant_notice = prompt
    elif kinds == ((41, "user_source"), (31, None)) and _payment_safety_notice(hints[-1], context):
        merchant_notice = hints[-1]
    elif kinds in (((51, "mall_goods_recommend"),), ((51, "mall_goods_recommend"), (41, "user_source"))):
        info = hints[0].get("info")
        source = rows[source_index]
        if (context.source_kind != "text" or source.get("template_name") is not None
                or (len(hints) == 1 and not _plain_buyer_message(source))
                or rows[sent_index].get("content") != context.candidate_text
                or rows[sent_index].get("conv_silent", False) is not False
                or type(info) is not dict or type(info.get("title")) is not str
                or type(info.get("goods_list")) is not list or type(info.get("params")) is not dict
                or type(info.get("valid_time")) not in (int, float)):
            return False
    elif not mediation_chain and kinds not in (
        ((41, "user_source"),),
        ((31, "merchant_robot_system_hint_to_merchant_alone_text"),),
        ((64, "merchant_robot_confirming_option_card"),),
        ((64, "merchant_robot_confirming_option_card"), (41, "user_source")),
    ):
        return False
    previous, previous_at = rows[sent_index], sent_at
    for index, hint in enumerate(hints):
        hint_id, hint_at = _id(hint.get("msg_id")), _stamp(hint.get("ts"))
        manual_reply, is_aut = hint.get("manual_reply", 0), hint.get("is_aut", 0)
        reminder = hint.get("no_unreply_hint", 0)
        warning_row = hosting_warning or non_hosted_warning or service_warning or (hosted_work_order and index == 0)
        expected_reminder = 0 if warning_row or (mediation_chain and index != 1) else 1
        if (hint_id is None or hint_id not in context.baseline_message_ids
                or sum(_id(row.get("msg_id")) == hint_id for row in rows) != 1
                or _id(previous.get("pre_msg_id")) != hint_id
                or type(reminder) is not int or reminder != expected_reminder
                or type(manual_reply) is not int or manual_reply != 0
                or type(is_aut) is not int or is_aut != 0 or hint.get("conv_silent", False) is not False
                or hint is not merchant_notice and not _history_buyer_to_shop(hint, context)
                or hint_at is None or not source_at <= hint_at <= previous_at):
            return False
        previous, previous_at = hint, hint_at
    return _id(previous.get("pre_msg_id")) == context.source_message_id


def _linked_answer(context, rows, sent_index, source_index):
    sent, source = rows[sent_index], rows[source_index]
    sent_at, source_at = _stamp(sent.get("ts")), _stamp(source.get("ts"))
    if ((sent.get("ts") is not None and sent_at is None)
            or (source.get("ts") is not None and source_at is None)
            or (sent_at is not None and source_at is not None and sent_at < source_at)):
        return False
    direct = source_index == sent_index + 1 and _id(sent.get("pre_msg_id")) == context.source_message_id
    if context.source_kind == "video":
        return direct
    return direct or _history_notice_link(context, rows, sent_index, source_index, sent_at, source_at)


def _same_second_following_photo(context, rows, sent_index, source_index, window):
    """Use the platform's parent links when it returns an answer before its same-second child."""
    if context.source_kind != "image" or window is None or sent_index < 1 or source_index != sent_index + 2:
        return False
    follow, sent, photo, source = rows[sent_index - 1:source_index + 1]
    if (type(photo.get("type")) is not int or photo["type"] != 1
            or not observed_image_url("pinduoduo", "image", "[图片]", photo.get("content"))
            or type(follow.get("type")) is not int or follow["type"] != 0 or not _text(follow.get("content"), 20000)
            or sent.get("template_name") is not None or sent.get("conv_silent", False) is not False
            or not all(_history_buyer_to_shop(row, context) and _plain_buyer_message(row)
                       for row in (source, photo, follow))):
        return False
    second = _stamp(sent.get("ts"))
    source_at, follow_at = _wall_timestamp(source.get("ts")), _wall_timestamp(follow.get("ts"))
    submitted, observed = window
    if (second is None or second >= 10**12 or _stamp(photo.get("ts")) != second
            or source_at is None or follow_at is None or not _time(submitted) or not _time(observed)
            or not source_at <= context.created_at <= submitted or not second <= submitted < second + 1
            or not second + 1 <= follow_at <= observed):
        return False
    # The platform order is source -> answer -> new image -> later question.
    # Every ID and each outgoing edge must occur once in this official history.
    chain = [source, sent, photo, follow]
    chain_ids = [_id(row.get("msg_id")) for row in chain]
    all_ids = [_id(row.get("msg_id")) for row in rows]
    parents = [_id(row.get("pre_msg_id")) for row in rows]
    return (len(set(chain_ids)) == len(chain) and
            all(mid and mid.isascii() and mid.isdecimal() and all_ids.count(mid) == 1 for mid in chain_ids)
            and chain_ids[0] in context.baseline_message_ids
            and not any(mid in context.baseline_message_ids for mid in chain_ids[1:])
            and _id(source.get("pre_msg_id")) not in chain_ids
            and all(_id(child.get("pre_msg_id")) == parent and parents.count(parent) == 1
                    for child, parent in zip(chain[1:], chain_ids)))


def _photos_during_submission(context, rows, sent_index, source_index, window):
    """Match the original text when buyer photos arrived between reservation and submission."""
    if window is None or context.source_kind != "text" or source_index <= sent_index + 1:
        return False
    submitted, observed = window
    sent, source = rows[sent_index], rows[source_index]
    sent_at, source_at = _wall_timestamp(sent.get("ts")), _wall_timestamp(source.get("ts"))
    if (not _plain_buyer_message(source) or sent.get("template_name") is not None
            or sent.get("conv_silent", False) is not False or not _time(submitted)
            or source_at is None or sent_at is None
            or not source_at <= context.created_at <= submitted <= sent_at <= observed):
        return False

    previous_id = context.source_message_id
    previous_time = context.created_at
    ids = [_id(row.get("msg_id")) for row in rows]
    for photo in reversed(rows[sent_index + 1:source_index]):
        mid, stamp = _id(photo.get("msg_id")), _stamp(photo.get("ts"))
        if (mid is None or ids.count(mid) != 1 or mid in context.baseline_message_ids
                or _id(photo.get("pre_msg_id")) != previous_id or stamp is None
                or type(photo.get("type")) is not int or photo["type"] != 1
                or not _history_buyer_to_shop(photo, context) or not _plain_buyer_message(photo)
                or not observed_image_url("pinduoduo", "image", "[图片]", photo.get("content"))):
            return False
        at = _wall_timestamp(stamp)
        # A seconds-only platform timestamp must fall wholly inside the send window.
        resolution = 0.001 if stamp >= 10**12 else 1
        if at < previous_time or at + resolution > submitted:
            return False
        previous_id, previous_time = mid, at
    return _id(sent.get("pre_msg_id")) == previous_id


def _wall_timestamp(value):
    stamp = _stamp(value)
    return stamp / 1000 if stamp is not None and stamp >= 10**12 else stamp


def _is_closed_exchange(context, answer, later_source, submitted, now):
    for row in (answer, later_source):
        if (type(row.get("type")) is not int or row["type"] != 0 or not _text(row.get("content"), 20000)
                or row.get("template_name") is not None or row.get("conv_silent", False) is not False
                or type(row.get("is_aut")) is not int or row["is_aut"] != 0
                or row.get("no_unreply_hint", 0) != 0):
            return False
    sent_at = _wall_timestamp(answer.get("ts"))
    received_at = _wall_timestamp(later_source.get("ts"))
    return (sent_at is not None and received_at is not None and submitted < received_at <= sent_at <= now
            and not any(key in later_source for key in ("context", "mall_context"))
            and type(later_source.get("manual_reply", 0)) is int and later_source.get("manual_reply", 0) == 0
            and _history_buyer_to_shop(later_source, context) and _history_shop_to_buyer(answer, context)
            and type(answer.get("manual_reply")) is int and answer["manual_reply"] == 1
            and _id(answer["from"].get("csid")) is not None
            and _id(answer.get("pre_msg_id")) == _id(later_source.get("msg_id"))
            and all(_id(row.get("msg_id")) not in context.baseline_message_ids for row in (answer, later_source)))


def _buyer_after_submitted_card(record, rows, source_index, now):
    """Recognize a new buyer turn after a matching merchant reply without settling the old card."""
    if source_index < 4 or record.context.source_kind != "text":
        return None
    context = record.context
    follow, answer, notice, question, card = rows[source_index - 4:source_index + 1]
    if (card.get("template_name") != "user_goods_card" or card.get("type") != 0
            or card.get("content") != context.source_text or not _history_buyer_to_shop(card, context)
            or type(card.get("manual_reply")) is not int or card["manual_reply"] != 1):
        return None
    for row in (card, notice, answer):
        if type(row.get("is_aut")) is not int or row["is_aut"] != 0 or row.get("conv_silent", False) is not False:
            return None
    for row in (question, follow):
        if (type(row.get("type")) is not int or row["type"] != 0 or not _text(row.get("content"), 20000)
                or not _plain_buyer_message(row) or type(row.get("manual_reply", 0)) is not int
                or not _history_buyer_to_shop(row, context)):
            return None
    if (notice.get("template_name") != "user_source" or notice.get("type") != 41
            or type(notice.get("no_unreply_hint")) is not int or notice["no_unreply_hint"] != 1
            or type(notice.get("manual_reply", 0)) is not int or notice.get("manual_reply", 0) != 0
            or not _history_buyer_to_shop(notice, context)):
        return None
    matching = [row for row in rows if type(row.get("type")) is int and row["type"] == 0
                and row.get("content") == context.candidate_text and _history_shop_to_buyer(row, context)]
    if (len(matching) != 1 or matching[0] is not answer or answer.get("template_name") is not None
            or type(answer.get("manual_reply")) is not int or answer["manual_reply"] != 1
            or _id(answer["from"].get("csid")) is None):
        return None
    previous = context.source_message_id
    for row in (question, notice, answer, follow):
        current = _id(row.get("msg_id"))
        if current in context.baseline_message_ids or _id(row.get("pre_msg_id")) != previous:
            return None
        previous = current

    stamps = [_stamp(row.get("ts")) for row in (card, question, notice, answer, follow)]
    if any(stamp is None for stamp in stamps):
        return None
    card_at, question_at, notice_at, answer_at, follow_at = map(_wall_timestamp, stamps)
    # Times in seconds describe a whole second. The notice must precede submission
    # and the next buyer message must follow the merchant reply even at that precision.
    notice_end = notice_at + (0.001 if stamps[2] >= 10**12 else 1)
    answer_end = answer_at + (0.001 if stamps[3] >= 10**12 else 1)
    if not (card_at <= context.created_at <= question_at <= notice_at <= answer_at
            and notice_end <= record.submitted_at < answer_end <= follow_at <= now):
        return None
    return _id(question["msg_id"]), _id(answer["msg_id"])


def _newer_exchange(record, rows, now):
    """A closed later exchange can constrain a hold without settling its old send."""
    context = record.context
    ids = [_message_number(row.get("msg_id")) for row in rows]
    original = _message_number(context.source_message_id)
    if (len(ids) < 3 or original is None or original not in ids[2:] or None in ids
            or any(newer <= older for newer, older in zip(ids, ids[1:]))):
        return None
    source_index = ids.index(original)
    original_at = _wall_timestamp(rows[source_index].get("ts"))
    if original_at is None or original_at > record.submitted_at:
        return None
    for answer, later_source in zip(rows[:source_index - 1], rows[1:source_index]):
        if _is_closed_exchange(context, answer, later_source, record.submitted_at, now):
            return _id(later_source["msg_id"]), _id(answer["msg_id"])
    # A buyer can send again while the original draft is being submitted.
    # Recognize the closed intervening exchange only to admit later questions.
    if context.source_kind == "text" and source_index >= 3:
        follow, answer, intervening, source = rows[source_index - 3:source_index + 1]
        received_at = _wall_timestamp(intervening.get("ts"))
        answered_at = _wall_timestamp(answer.get("ts"))
        follow_at = _wall_timestamp(follow.get("ts"))
        if (received_at is not None and answered_at is not None and follow_at is not None
                and original_at <= context.created_at < received_at < record.submitted_at <= answered_at < follow_at <= now
                and _history_buyer_to_shop(source, context) and source.get("content") == context.source_text
                and _plain_buyer_message(source) and _plain_buyer_message(follow)
                and _history_buyer_to_shop(follow, context)
                and _id(follow.get("msg_id")) not in context.baseline_message_ids
                and _id(intervening.get("pre_msg_id")) == context.source_message_id
                and _id(follow.get("pre_msg_id")) == _id(answer.get("msg_id"))
                and answer.get("content") == context.candidate_text
                and sum(row.get("content") == context.candidate_text
                        and _history_shop_to_buyer(row, context) for row in rows) == 1
                and _is_closed_exchange(context, answer, intervening, context.created_at, now)):
            return _id(intervening["msg_id"]), _id(answer["msg_id"])
    return _buyer_after_submitted_card(record, rows, source_index, now)


def _alternate_answer(context, rows, indices, source_index, window):
    if window is None:
        return None
    submitted, observed = window
    source_at = _wall_timestamp(rows[source_index].get("ts"))
    if source_at is None or source_at > submitted:
        return None
    ids = [_id(row.get("msg_id")) for row in rows]
    matches = []
    for index in indices:
        sent_at = _wall_timestamp(rows[index].get("ts"))
        if (sent_at is not None and submitted <= sent_at <= observed
                and ids.count(ids[index]) == 1 and _linked_answer(context, rows, index, source_index)):
            matches.append(ids[index])
    if len(matches) == 1:
        return ReceiptResult("CONFIRMED", PDD_ALTERNATE_ANSWER_PRESENT, matches[0])
    return None


def _history_proof(context, raw, request_id, *, alternate_window=None, submission_window=None):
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
    image_source = context.source_kind == "image"
    source_type = 1 if image_source else 0
    source_body = context.source_image_url if image_source else context.source_text
    body_matches = (pdd_video_row(source) if context.source_kind == "video" else
                    type(source.get("type")) is int and source["type"] == source_type and source.get("content") == source_body)
    if not _history_buyer_to_shop(source, context) or not body_matches:
        return reject("RECEIPT_SOURCE_SCOPE_OR_BODY_MISMATCH")
    source_index = rows.index(source)
    candidates, alternatives = [], []
    other_shop_text = body_metadata_mismatch = body_in_baseline = False
    for index, row in enumerate(rows[:source_index]):
        mid, sender = _id(row.get("msg_id")), row.get("from")
        if mid is None:
            continue
        scoped = _history_shop_to_buyer(row, context)
        text = row.get("content")
        text_type = type(row.get("type")) is int and row["type"] == 0
        expected = text == context.candidate_text
        if mid in context.baseline_message_ids:
            body_in_baseline |= scoped and text_type and expected
            continue
        merchant_answer = (scoped and text_type and _id(sender.get("csid")) is not None
                           and type(row.get("manual_reply")) is int and row["manual_reply"] == 1
                           and type(row.get("is_aut")) is int and row["is_aut"] == 0)
        if merchant_answer and expected:
            candidates.append(index)
        elif expected:
            body_metadata_mismatch = True
        elif scoped and text_type and type(text) is str:
            other_shop_text = True
            if (alternate_window is not None and merchant_answer and _text(text, 8000)
                    and row.get("conv_silent", False) is False):
                alternatives.append(index)
    alternate = _alternate_answer(context, rows, alternatives, source_index, alternate_window)
    if len(candidates) != 1:
        # A fixed observation for support. The outcome and retry policy do
        # not depend on which of these conditions made the proof incomplete.
        if candidates:
            detail = "OUTBOUND_MULTIPLE_CANDIDATES"
        elif body_metadata_mismatch:
            detail = "OUTBOUND_BODY_METADATA_MISMATCH"
        elif other_shop_text:
            detail = "OUTBOUND_DIFFERENT_SHOP_TEXT"
        elif body_in_baseline:
            detail = "OUTBOUND_EXPECTED_BODY_IN_BASELINE"
        else:
            detail = "OUTBOUND_NO_NEW_SHOP_TEXT"
        return alternate or ReceiptResult("REJECTED", "RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS", diagnostic_detail=detail)
    sent_index = candidates[0]
    mid = _id(rows[sent_index]["msg_id"])
    if sum(_id(row.get("msg_id")) == mid for row in rows) != 1:
        return reject("RECEIPT_OUTBOUND_ID_AMBIGUOUS")
    # Match the exact buyer turn through its platform predecessor links.
    if not (_linked_answer(context, rows, sent_index, source_index)
            or _photos_during_submission(context, rows, sent_index, source_index, submission_window)
            or _same_second_following_photo(context, rows, sent_index, source_index, submission_window)):
        return alternate or reject("RECEIPT_OUTBOUND_ORDER_UNVERIFIED")
    # The browser click has no bound send ACK. An identical manual answer is
    # enough to stop duplicate replies, but must never count as our own send.
    return ReceiptResult("CONFIRMED", "RECEIPT_OFFICIAL_ANSWER_PRESENT", mid)


def build_pdd_receipt_reconcile_script(ticket, *, account_script=None, extended_timeout=False):
    if (type(ticket) is not PddReceiptRead or not _epoch(ticket.document_epoch)
            or _id(ticket.source_message_id) != ticket.source_message_id or ticket.source_message_id is None
            or re.fullmatch(r"[a-f0-9]{32}", ticket.read_token) is None):
        raise ValueError("receipt_read_ticket_invalid")
    if account_script is None:
        from core.reception_dom import build_account_identity_script
        account_script = build_account_identity_script("pinduoduo")
    started_ms, expires_ms = int(ticket.started_at * 1000), int(ticket.expires_at * 1000)
    timeout_ms = 12000 if extended_timeout else 8000
    if ticket.slow_history_retry:
        timeout_ms = min(24000, (expires_ms - started_ms) * 4 // 5)
    cfg = {"readToken": ticket.read_token, "requestId": ticket.request_id, "shopId": ticket.shop_id,
        "operatorId": ticket.operator_id, "customerId": ticket.customer_id, "sourceMessageId": ticket.source_message_id,
        "documentEpoch": ticket.document_epoch, "timeoutMs": timeout_ms,
        "startedAtMs": started_ms, "expiresAtMs": expires_ms,
        "ttlMs": expires_ms - started_ms}
    return "/* readonly_pdd_receipt_reconcile */(" + _SOURCE.read_text("utf-8") + ")(" + json.dumps(cfg, ensure_ascii=True) + ",()=>" + account_script + ");"
