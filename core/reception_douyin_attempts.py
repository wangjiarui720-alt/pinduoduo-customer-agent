"""Durable evidence for new Douyin attempts; never sends.

History finds answers independently. Same-document SDK evidence can attribute
one of those answers to the original local invocation.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path

from core.reception_auto_reply import SendReservation, _message_key, _store_key
from core.reception_dom import normalize_snapshot


_AGED_ROWS = """SELECT a.message_key,a.reservation_id,a.context_json,a.created_at
    FROM douyin_attempt_evidence_v1 a
    JOIN reception_messages m ON m.message_key=a.message_key
    JOIN reception_settlement_audit_v1 s ON s.message_key=a.message_key
    WHERE a.state='RESERVED' AND m.status='CANCELLED' AND s.status_before='SENT_UNVERIFIED'
      AND s.settled_at=m.updated_at AND s.settled_at>=a.created_at
      AND NOT EXISTS (SELECT 1 FROM reception_store_unverified_v1 g
                      WHERE g.message_key=a.message_key OR g.reservation_id=a.reservation_id)"""


def isolated_douyin_buyers(connection, shop_id, *, conversation_id=None, source_message_id=None):
    """Retained unknown attempts whose ordinary store guard has expired."""
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='douyin_attempt_evidence_v1'").fetchone() is None:
        return set()
    rows = connection.execute(_AGED_ROWS + " LIMIT 4097").fetchall()
    if len(rows) > 4096:
        raise ValueError("douyin_attempt_read_limit")
    contexts = (_restore(row).context for row in rows)
    return {context["customer_id"] for context in contexts if context["shop_id"] == shop_id
            and not _source_after_recorded_history(context, conversation_id, source_message_id)}


def _source_after_recorded_history(context, conversation_id, source_message_id):
    """A later question cannot have been part of this old send's input."""
    if context["conversation_id"] != conversation_id:
        return False
    previous = [context["source_message_id"], *context["baseline_message_ids"]]
    ids = [source_message_id, *previous]
    if any(type(value) is not str or re.fullmatch(r"[1-9][0-9]{0,31}", value) is None for value in ids):
        return False
    return all(int(source_message_id) > int(value) for value in previous)


def _valid_id(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and value.lower() not in {'0', '-1', 'null', 'none', 'undefined', 'unknown'}
            and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value))


def _valid_dispatch_nonce(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{32}", value) is not None


@dataclass(frozen=True)
class DouyinUnresolvedAttempt:
    message_key: str = field(repr=False)
    reservation_id: str = field(repr=False)
    context: dict = field(repr=False)
    created_at: float
    # Scheduling hint only. Transactional resolution checks the actual claim.
    holds_store_guard: bool = field(default=False, compare=False, repr=False)
    sdk_outgoing_message_id: str | None = field(default=None, compare=False, repr=False)


def _restore(row):
    message_key, reservation_id, encoded, created_at = row
    try:
        context = json.loads(encoded)
        keys = {'platform', 'shop_id', 'operator_id', 'customer_id', 'conversation_id',
                'source_message_id', 'document_epoch', 'baseline_message_ids', 'candidate_sha256'}
        optional = {'official_pending', 'card_tail'}
        if (type(context) is not dict or set(context) - optional - {'dispatch_nonce'} != keys
                or any(type(context.get(flag, False)) is not bool for flag in optional)
                or ('dispatch_nonce' in context and not _valid_dispatch_nonce(context['dispatch_nonce']))
                or context['platform'] != 'douyin'
                or any(not _valid_id(context[k]) for k in
                       ('shop_id', 'operator_id', 'customer_id', 'conversation_id', 'source_message_id'))
                or not _valid_id(reservation_id)
                or not _valid_id(context['document_epoch']) or len(context['document_epoch']) > 128
                or type(context['candidate_sha256']) is not str
                or re.fullmatch(r'[a-f0-9]{64}', context['candidate_sha256']) is None
                or type(context['baseline_message_ids']) is not list
                or not 1 <= len(context['baseline_message_ids']) <= 4096
                or any(not _valid_id(i) for i in context['baseline_message_ids'])
                or context['baseline_message_ids'] != sorted(set(context['baseline_message_ids']))
                or context['source_message_id'] not in context['baseline_message_ids']
                or type(created_at) not in (float, int) or not math.isfinite(created_at) or created_at <= 0):
            raise ValueError('invalid')
        identity = ('douyin', context['shop_id'], context['customer_id'],
                    context['conversation_id'],
                    '__card_tail__' if context.get('card_tail') else context['source_message_id'])
        expected = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()
        if message_key != expected or json.dumps(context, sort_keys=True, ensure_ascii=False, separators=(',', ':')) != encoded:
            raise ValueError('invalid')
        return DouyinUnresolvedAttempt(message_key, reservation_id, context, float(created_at))
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise ValueError('douyin_stored_attempt_invalid') from None


def persist_douyin_confirmation(connection, key, reservation_id, shop_id, outgoing_message_id):
    """Write the verified outbound identifier inside the owning send transaction."""
    row = connection.execute('''SELECT message_key,reservation_id,context_json,created_at
        FROM douyin_attempt_evidence_v1 WHERE reservation_id=? AND message_key=?
        AND state='RESERVED' AND outgoing_message_id IS NULL''', (reservation_id, key)).fetchone()
    try:
        attempt = _restore(row) if row is not None else None
    except ValueError:
        raise sqlite3.IntegrityError('douyin_confirmation_context_invalid') from None
    if (attempt is None or attempt.context['shop_id'] != shop_id or not _valid_id(outgoing_message_id)
            or outgoing_message_id in attempt.context['baseline_message_ids']):
        raise sqlite3.IntegrityError('douyin_confirmation_context_invalid')
    result = connection.execute('''UPDATE douyin_attempt_evidence_v1 SET state='SENT',outgoing_message_id=?,
        sdk_outgoing_message_id=CASE WHEN sdk_outgoing_message_id=? THEN sdk_outgoing_message_id ELSE NULL END
        WHERE reservation_id=? AND message_key=? AND state='RESERVED' AND outgoing_message_id IS NULL''',
        (outgoing_message_id, outgoing_message_id, reservation_id, key))
    if result.rowcount != 1:
        raise sqlite3.IntegrityError('douyin_confirmation_write_failed')


def persist_douyin_not_sent(connection, key, reservation_id, shop_id):
    """Close a captured attempt inside the owning ledger's verified cancellation."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='douyin_attempt_evidence_v1'").fetchone():
        return False
    rows = connection.execute("""SELECT message_key,reservation_id,context_json,created_at,
            state,outgoing_message_id,sdk_outgoing_message_id FROM douyin_attempt_evidence_v1
        WHERE reservation_id=? OR (message_key=? AND state='RESERVED') LIMIT 2""",
        (reservation_id, key)).fetchall()
    if not rows:
        return False  # Other transports and older clients do not always capture an attempt.
    if len(rows) != 1 or rows[0][:2] != (key, reservation_id):
        raise sqlite3.IntegrityError('douyin_cancellation_scope_conflict')
    row = rows[0]
    try:
        attempt = _restore(row[:4])
    except ValueError:
        raise sqlite3.IntegrityError('douyin_cancellation_context_invalid') from None
    if (attempt.context['shop_id'] != shop_id or row[4] not in ('RESERVED', 'NOT_SENT')
            or row[5:] != (None, None)):
        raise sqlite3.IntegrityError('douyin_cancellation_receipt_conflict')
    if row[4] == 'RESERVED':
        changed = connection.execute("UPDATE douyin_attempt_evidence_v1 SET state='NOT_SENT' "
                                     "WHERE reservation_id=? AND message_key=? AND state='RESERVED'",
                                     (reservation_id, key))
        if changed.rowcount != 1:
            raise sqlite3.IntegrityError('douyin_cancellation_write_failed')
    return True


class DouyinAttemptStore:
    """Persist a verified pre-send context in the existing reception ledger."""

    def __init__(self, path, *, clock=time.time):
        self.path, self.clock = Path(path), clock
        if not self.path.is_file() or not callable(clock):
            raise ValueError('douyin_existing_ledger_required')
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            fields = {row[1] for row in db.execute('PRAGMA table_info(reception_messages)')}
            if not {'message_key', 'status', 'updated_at'} <= fields:
                raise ValueError('douyin_existing_ledger_required')
            db.execute('''CREATE TABLE IF NOT EXISTS douyin_attempt_evidence_v1 (
                message_key TEXT NOT NULL, reservation_id TEXT PRIMARY KEY,
                context_json TEXT NOT NULL, created_at REAL NOT NULL, state TEXT NOT NULL)''')
            db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS douyin_attempt_unresolved_v1
                ON douyin_attempt_evidence_v1(message_key) WHERE state='RESERVED' ''')
            columns = {row[1] for row in db.execute('PRAGMA table_info(douyin_attempt_evidence_v1)')}
            if 'outgoing_message_id' not in columns:
                db.execute("ALTER TABLE douyin_attempt_evidence_v1 ADD COLUMN outgoing_message_id TEXT")
            if 'sdk_outgoing_message_id' not in columns:
                db.execute("ALTER TABLE douyin_attempt_evidence_v1 ADD COLUMN sdk_outgoing_message_id TEXT")

    def list_unresolved(self, *, shop_id=None):
        """Read pending evidence only; never alter the ledger or send."""
        if shop_id is not None and not _valid_id(shop_id):
            raise ValueError('douyin_shop_invalid')
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            rows = db.execute('''SELECT a.message_key,a.reservation_id,a.context_json,a.created_at,a.sdk_outgoing_message_id,
                    (SELECT g.store_key FROM reception_store_unverified_v1 g
                     JOIN reception_message_owners_v1 o ON o.message_key=g.message_key AND o.owner=g.owner
                     WHERE m.status='SENT_UNVERIFIED' AND g.message_key=a.message_key
                       AND g.reservation_id=a.reservation_id LIMIT 1)
                FROM douyin_attempt_evidence_v1 a JOIN reception_messages m ON m.message_key=a.message_key
                WHERE a.state='RESERVED' AND (m.status='SENT_UNVERIFIED'
                    OR (m.status='CANCELLED' AND EXISTS (
                        SELECT 1 FROM reception_settlement_audit_v1 s
                        WHERE s.message_key=m.message_key AND s.status_before='SENT_UNVERIFIED'
                          AND s.settled_at=m.updated_at AND s.settled_at>=a.created_at)))
                ORDER BY a.created_at,a.reservation_id LIMIT 4097''').fetchall()
        if len(rows) > 4096:
            raise ValueError('douyin_attempt_read_limit')
        records = []
        for *evidence, sdk_outgoing_id, guarding_store in rows:
            attempt = _restore(evidence)
            attempt_shop = attempt.context['shop_id']
            if shop_id is None or attempt_shop == shop_id:
                guarded = guarding_store == _store_key('douyin', attempt_shop)
                records.append(replace(attempt, holds_store_guard=guarded, sdk_outgoing_message_id=sdk_outgoing_id))
        return tuple(records)

    def capture(self, reservation, expected, *, dispatch_nonce=None):
        if type(reservation) is not SendReservation:
            raise ValueError('douyin_reservation_required')
        if dispatch_nonce is not None and not _valid_dispatch_nonce(dispatch_nonce):
            raise ValueError('douyin_attempt_sdk_binding_invalid')
        source = reservation.job.snapshot
        frame = normalize_snapshot(expected, 'douyin')
        identity, baseline = frame['identity'], frame['baseline']
        ids = tuple(dict.fromkeys((*baseline.get('message_ids', ()), *baseline.get('model_message_ids', ()))))
        at = self.clock()
        text = reservation.candidate_text
        pending = (source.target_proof is True and source.pending_reply_authorized is True
                   and frame.get('pending_reply_signoff') is True)
        card = (source.target_proof is True and source.kind == 'card' and frame.get('card_reply') is True)
        if (source.platform != 'douyin' or source.identity_verified is not True
                or source.direction != 'incoming' or source.is_latest is not True
                or (source.is_unreplied is not True and not (pending or card))
                or frame.get('account_identity_verified') is not True or frame.get('replyable') is not True
                or frame.get('diagnostics') or frame.get('account_diagnostics')
                or (source.shop_id, source.operator_id, source.customer_uid, source.conversation_id)
                != tuple(identity.get(k) for k in ('shop_id', 'operator_id', 'customer_id', 'conversation_id'))
                or type(source.page_epoch) is not str or not source.page_epoch.partition(':')[0].isdigit()
                or source.page_epoch.partition(':')[2] != baseline.get('document_epoch')
                or not _valid_id(baseline.get('document_epoch')) or len(baseline['document_epoch']) > 128
                or baseline.get('latest_inbound_id') != source.message_id
                or baseline.get('latest_inbound_text') != source.source_text
                or frame.get('latest_inbound', {}).get('kind') != source.source_kind
                or not 1 <= len(ids) <= 4096 or any(not _valid_id(i) for i in ids)
                or source.message_id not in ids or not _valid_id(reservation.reservation_id)
                or type(text) is not str or not text.strip() or len(text) > 12000
                or type(at) not in (float, int) or not math.isfinite(at) or at <= 0
                or reservation.job.message_key != _message_key(source, message_id='__card_tail__' if card else None)):
            raise ValueError('douyin_attempt_context_unverified')
        context = {'platform': 'douyin', 'shop_id': source.shop_id, 'operator_id': source.operator_id,
            'customer_id': source.customer_uid, 'conversation_id': source.conversation_id,
            'source_message_id': source.message_id, 'document_epoch': baseline.get('document_epoch'),
            'baseline_message_ids': sorted(ids),
            'candidate_sha256': hashlib.sha256(text.encode('utf-8', errors='strict')).hexdigest()}
        if pending:
            context['official_pending'] = True
        if card:
            context['card_tail'] = True
        if dispatch_nonce is not None:
            context['dispatch_nonce'] = dispatch_nonce
        serialized = json.dumps(context, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status FROM reception_messages WHERE message_key=?',
                             (reservation.job.message_key,)).fetchone()
            if row is None or row[0] != 'SENT_UNVERIFIED':
                raise ValueError('douyin_attempt_ledger_not_unverified')
            existing = db.execute('SELECT message_key,context_json,state FROM douyin_attempt_evidence_v1 WHERE reservation_id=?',
                                  (reservation.reservation_id,)).fetchone()
            if existing is not None:
                if existing != (reservation.job.message_key, serialized, 'RESERVED'):
                    raise ValueError('douyin_attempt_conflict')
                return
            try:
                db.execute('INSERT INTO douyin_attempt_evidence_v1 '
                           '(message_key,reservation_id,context_json,created_at,state) VALUES (?,?,?,?,?)',
                           (reservation.job.message_key, reservation.reservation_id, serialized, float(at), 'RESERVED'))
            except sqlite3.IntegrityError as exc:
                raise ValueError('douyin_attempt_conflict') from exc

    def is_buyer_isolated(self, attempt):
        if type(attempt) is not DouyinUnresolvedAttempt:
            return False
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            row = db.execute(_AGED_ROWS + " AND a.reservation_id=?", (attempt.reservation_id,)).fetchone()
        return row is not None and _restore(row) == attempt

    def remember_sdk_receipt(self, reservation, *, dispatch_nonce, document_epoch, outgoing_id):
        """Keep the native result as a correlation hint while the original send is guarded."""
        if (type(reservation) is not SendReservation or not _valid_dispatch_nonce(dispatch_nonce)
                or not _valid_id(document_epoch) or not _valid_id(outgoing_id)):
            return False
        job, rid = reservation.job, reservation.reservation_id
        if job.snapshot.platform != 'douyin':
            return False
        store_key = _store_key('douyin', job.snapshot.shop_id)
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('''SELECT a.message_key,a.reservation_id,a.context_json,a.created_at,a.sdk_outgoing_message_id
                FROM douyin_attempt_evidence_v1 a JOIN reception_messages m USING(message_key)
                JOIN reception_message_owners_v1 o USING(message_key)
                JOIN reception_store_unverified_v1 g
                  ON g.message_key=a.message_key AND g.reservation_id=a.reservation_id AND g.owner=o.owner
                WHERE a.message_key=? AND a.reservation_id=? AND a.state='RESERVED'
                  AND m.status='SENT_UNVERIFIED' AND o.owner=? AND g.store_key=?''',
                (job.message_key, rid, job.job_id, store_key)).fetchone()
            if row is None:
                return False
            context = _restore(row[:4]).context
            if ((context.get('dispatch_nonce'), context['document_epoch']) != (dispatch_nonce, document_epoch)
                    or outgoing_id in context['baseline_message_ids']):
                return False
            if row[4] is not None:
                return row[4] == outgoing_id
            db.execute('UPDATE douyin_attempt_evidence_v1 SET sdk_outgoing_message_id=? WHERE reservation_id=?',
                       (outgoing_id, rid))
            return True

    def resolve_answer(self, attempt, raw, identity_before, identity_after, *,
                       reader_verified=False, report_unverified=False, sdk_receipt=None):
        """Record a proven answer and release only the original reservation."""
        from core.reception_douyin_answer_proof import assess_answer_presence

        result = assess_answer_presence(attempt, raw, identity_before, identity_after,
                                        reader_verified=reader_verified, sdk_receipt=sdk_receipt)
        if result['status'] != 'ANSWER_PRESENT':
            return result if report_unverified is True else None
        sdk_outgoing_id = result['outgoing_message_id'] if result.get('sdk_attribution_verified') is True else None
        key, reservation = attempt.message_key, attempt.reservation_id
        store = _store_key('douyin', attempt.context['shop_id'])
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            evidence = db.execute('''SELECT message_key,reservation_id,context_json,created_at,sdk_outgoing_message_id
                FROM douyin_attempt_evidence_v1 WHERE reservation_id=? AND state='RESERVED' ''',
                (reservation,)).fetchone()
            if (evidence is None or _restore(evidence[:4]) != attempt
                    or evidence[4] != attempt.sdk_outgoing_message_id):
                return None
            row = db.execute('SELECT status,updated_at FROM reception_messages WHERE message_key=?',
                             (key,)).fetchone()
            guard = db.execute('SELECT message_key,owner,reservation_id FROM reception_store_unverified_v1 '
                               'WHERE store_key=?', (store,)).fetchone()
            if row is None:
                return None
            if row[0] == 'SENT_UNVERIFIED':
                if guard is None or (guard[0], guard[2]) != (key, reservation):
                    return None
                owner = db.execute('SELECT owner FROM reception_message_owners_v1 WHERE message_key=?',
                                   (key,)).fetchone()
                if owner != (guard[1],):
                    return None
                db.execute('DELETE FROM reception_store_unverified_v1 WHERE store_key=?', (store,))
            elif row[0] == 'CANCELLED':
                expired = db.execute('SELECT 1 FROM reception_settlement_audit_v1 WHERE message_key=? '
                                     "AND status_before='SENT_UNVERIFIED' AND settled_at=? AND settled_at>=?",
                                     (key, row[1], attempt.created_at)).fetchone()
                if expired is None or (guard is not None and (guard[0] == key or guard[2] == reservation)):
                    return None
            else:
                return None
            db.execute("UPDATE reception_messages SET status='ANSWER_PRESENT',updated_at=? WHERE message_key=?",
                       (self.clock(), key))
            db.execute('DELETE FROM reception_message_owners_v1 WHERE message_key=?', (key,))
            db.execute("UPDATE douyin_attempt_evidence_v1 SET state='ANSWER_PRESENT',outgoing_message_id=?,"
                       " sdk_outgoing_message_id=? WHERE reservation_id=?",
                       (result['outgoing_message_id'], sdk_outgoing_id, reservation))
        return result

    def mark_not_sent(self, reservation):
        """Retire evidence only after the original ledger proves cancellation."""
        if type(reservation) is not SendReservation:
            raise ValueError('douyin_reservation_required')
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            key = reservation.job.message_key
            row = db.execute("""SELECT 1 FROM reception_messages m JOIN reception_unsent_origin_v1 u
                ON u.message_key=m.message_key AND u.status=m.status
                WHERE m.message_key=? AND m.status='CANCELLED' AND u.origin='OWNED_NOT_SENT'
                  AND NOT EXISTS (SELECT 1 FROM reception_settlement_audit_v1 s
                      WHERE s.message_key=m.message_key AND s.settled_at=m.updated_at)""", (key,)).fetchone()
            if not row:
                raise ValueError('douyin_attempt_not_proven_unsent')
            if not persist_douyin_not_sent(db, key, reservation.reservation_id, reservation.job.snapshot.shop_id):
                raise ValueError('douyin_attempt_not_found')
