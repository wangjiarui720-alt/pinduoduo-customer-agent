"""Durable evidence for new Douyin attempts; never sends or declares delivery.

This store is intentionally not a recovery reader. Its records cannot prove
which actor sent an outbound message and cannot resolve historical ledger rows.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from core.reception_auto_reply import SendReservation, _message_key
from core.reception_dom import normalize_snapshot


def _valid_id(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and value.lower() not in {'0', '-1', 'null', 'none', 'undefined', 'unknown'}
            and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value))


@dataclass(frozen=True)
class DouyinUnresolvedAttempt:
    message_key: str = field(repr=False)
    reservation_id: str = field(repr=False)
    context: dict = field(repr=False)
    created_at: float


def _restore(row):
    message_key, reservation_id, encoded, created_at = row
    try:
        context = json.loads(encoded)
        keys = {'platform', 'shop_id', 'operator_id', 'customer_id', 'conversation_id',
                'source_message_id', 'document_epoch', 'baseline_message_ids', 'candidate_sha256'}
        if (type(context) is not dict or set(context) != keys or context['platform'] != 'douyin'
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
                    context['conversation_id'], context['source_message_id'])
        expected = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()
        if message_key != expected or json.dumps(context, sort_keys=True, ensure_ascii=False, separators=(',', ':')) != encoded:
            raise ValueError('invalid')
        return DouyinUnresolvedAttempt(message_key, reservation_id, context, float(created_at))
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise ValueError('douyin_stored_attempt_invalid') from None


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

    def list_unresolved(self, *, shop_id=None):
        """Read pending evidence only; never alter the ledger or send."""
        if shop_id is not None and not _valid_id(shop_id):
            raise ValueError('douyin_shop_invalid')
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            rows = db.execute('''SELECT a.message_key,a.reservation_id,a.context_json,a.created_at
                FROM douyin_attempt_evidence_v1 a JOIN reception_messages m ON m.message_key=a.message_key
                WHERE a.state='RESERVED' AND m.status='SENT_UNVERIFIED'
                ORDER BY a.created_at,a.reservation_id LIMIT 4097''').fetchall()
        if len(rows) > 4096:
            raise ValueError('douyin_attempt_read_limit')
        records = tuple(_restore(row) for row in rows)
        return tuple(row for row in records if shop_id is None or row.context['shop_id'] == shop_id)

    def capture(self, reservation, expected):
        if type(reservation) is not SendReservation:
            raise ValueError('douyin_reservation_required')
        source = reservation.job.snapshot
        frame = normalize_snapshot(expected, 'douyin')
        identity, baseline = frame['identity'], frame['baseline']
        ids = tuple(dict.fromkeys((*baseline.get('message_ids', ()), *baseline.get('model_message_ids', ()))))
        at = self.clock()
        text = reservation.candidate_text
        if (source.platform != 'douyin' or source.identity_verified is not True
                or source.direction != 'incoming' or source.is_latest is not True or source.is_unreplied is not True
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
                or reservation.job.message_key != _message_key(source)):
            raise ValueError('douyin_attempt_context_unverified')
        context = {'platform': 'douyin', 'shop_id': source.shop_id, 'operator_id': source.operator_id,
            'customer_id': source.customer_uid, 'conversation_id': source.conversation_id,
            'source_message_id': source.message_id, 'document_epoch': baseline.get('document_epoch'),
            'baseline_message_ids': sorted(ids),
            'candidate_sha256': hashlib.sha256(text.encode('utf-8', errors='strict')).hexdigest()}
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
                db.execute('INSERT INTO douyin_attempt_evidence_v1 VALUES (?,?,?,?,?)',
                           (reservation.job.message_key, reservation.reservation_id, serialized, float(at), 'RESERVED'))
            except sqlite3.IntegrityError as exc:
                raise ValueError('douyin_attempt_conflict') from exc

    def mark_not_sent(self, reservation):
        """Retire evidence only after the original ledger proves cancellation."""
        if type(reservation) is not SendReservation:
            raise ValueError('douyin_reservation_required')
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status FROM reception_messages WHERE message_key=?',
                             (reservation.job.message_key,)).fetchone()
            if row is None or row[0] != 'CANCELLED':
                raise ValueError('douyin_attempt_not_proven_unsent')
            changed = db.execute('''UPDATE douyin_attempt_evidence_v1 SET state='NOT_SENT'
                WHERE reservation_id=? AND message_key=? AND state='RESERVED' ''',
                (reservation.reservation_id, reservation.job.message_key))
            if changed.rowcount != 1:
                raise ValueError('douyin_attempt_not_found')
