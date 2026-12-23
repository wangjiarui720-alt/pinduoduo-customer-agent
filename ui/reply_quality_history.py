"""Read reply history and reconcile it with local or platform evidence."""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect, text


_PDD_CONFIRMED = """
    SELECT m.message_key, 'pinduoduo', r.shop_id, m.updated_at, r.context_json, r.outgoing_message_id
    FROM reception_messages AS m JOIN reception_receipts_v1 AS r USING(message_key)
    WHERE m.status = 'SENT' AND r.platform = 'pinduoduo'
      AND r.state = 'SETTLED_SENT' AND r.outgoing_message_id IS NOT NULL
"""
_DOUYIN_CONFIRMED = """
    SELECT m.message_key, 'douyin', NULL, m.updated_at, a.context_json, a.outgoing_message_id
    FROM reception_messages AS m JOIN douyin_attempt_evidence_v1 AS a USING(message_key)
    WHERE m.status = 'SENT' AND a.state = 'SENT' AND a.outgoing_message_id IS NOT NULL
"""
_CHAT_EVENTS = text("""
    SELECT i.message_key, i.role, i.platform AS ingest_platform,
           c.shop_key, c.customer_uid, c.platform, c.role AS record_role, c.content
    FROM reception_ingest_v1 AS i JOIN chat_records AS c ON c.id = i.chat_record_id
    WHERE i.role IN ('customer', 'assistant')
      AND i.message_key IN (SELECT value FROM json_each(:message_keys))
""")
_FOLLOWUP_CASES = text("""
    SELECT case_key, platform, shop_id, operator_id, buyer_id, conversation_id, source_id,
           reason, delivery, fallback, fallback_id, handled
    FROM reception_followup_v1
    WHERE case_key IN (SELECT value FROM json_each(:message_keys))
""")
_UNKNOWN_IDS = {"0", "-1", "null", "none", "undefined", "unknown"}
RECONCILIATION_HISTORY_LABELS = {
    "cancelled": "取消与超时结算",
    "unverified": "发送待核验",
    "missing_outbound": "已发送缺出站编号",
    "answer_present": "平台已有答复",
}
_RECONCILIATION_HISTORY_STATES = {
    "cancelled": "CANCELLED",
    "unverified": "SENT_UNVERIFIED",
    "missing_outbound": "SENT",
    "answer_present": "ANSWER_PRESENT",
}


@dataclass(frozen=True)
class ReconciliationTarget:
    message_key: str
    platform: str
    shop_id: str
    customer_uid: str

    def __post_init__(self):
        if (not isinstance(self.message_key, str) or not re.fullmatch(r"[0-9a-f]{64}", self.message_key)
                or self.platform not in ("douyin", "pinduoduo")
                or not _official_id(self.shop_id) or not _official_id(self.customer_uid)):
            raise ValueError("invalid reconciliation target")

    @classmethod
    def from_review(cls, record):
        try:
            return cls(*(record.get(field) for field in ("key", "platform", "shop_id", "customer_uid")))
        except ValueError:
            return None


@dataclass(frozen=True)
class ReconciliationConversation:
    target: ReconciliationTarget
    operator_id: str
    conversation_id: str
    source_id: str

    def __post_init__(self):
        if (not isinstance(self.target, ReconciliationTarget)
                or not all(_official_id(value) for value in (
                    self.operator_id, self.conversation_id, self.source_id))):
            raise ValueError("invalid reconciliation conversation")


@dataclass(frozen=True)
class ConfirmedReplyConversation:
    conversation: ReconciliationConversation
    outgoing_id: str
    reply_digest: str


@dataclass(frozen=True)
class ReconciliationHistoryEntry:
    target: ReconciliationTarget
    updated_at: float
    ttl_settled: bool
    source_text: str
    reply_text: str
    kind: str = "cancelled"
    conversation: ReconciliationConversation | None = None


# Keep the original cancellation-only reader and row type usable by its callers.
CancelledReply = ReconciliationHistoryEntry


@dataclass(frozen=True)
class ConfirmedReplyScope:
    """The date and account filters carried between reply-history views."""

    start: float | None
    end: float | None
    shop: tuple[str, str] | None = None
    operator_id: str | None = None
    shop_label: str = ""
    operator_label: str = ""
    platform: str | None = None

    def __post_init__(self):
        if ((self.start, self.end) != (None, None)
                and (not all(type(stamp) in (int, float) and math.isfinite(stamp) for stamp in (self.start, self.end))
                     or not 0 <= self.start < self.end)):
            raise ValueError("invalid confirmation interval")
        if self.shop is not None and (type(self.shop) is not tuple or len(self.shop) != 2
                or self.shop[0] not in ("douyin", "pinduoduo") or not _official_id(self.shop[1])):
            raise ValueError("invalid confirmation shop")
        if self.operator_id is not None and (self.shop is None or not _official_id(self.operator_id)):
            raise ValueError("invalid confirmation operator")
        if (self.platform is not None and (self.platform not in ("douyin", "pinduoduo")
                or (self.shop is not None and self.shop[0] != self.platform))):
            raise ValueError("invalid confirmation platform")

    def _includes(self, stamp, platform, shop_id):
        return (type(stamp) in (int, float) and math.isfinite(stamp) and stamp >= 0
                and (self.start is None or self.start <= stamp < self.end)
                and (self.platform is None or self.platform == platform)
                and (self.shop is None or self.shop == (platform, shop_id)))

    def includes(self, record):
        return (self._includes(record.get("sent_at"), record.get("platform"), record.get("shop_id"))
                and (self.operator_id is None or self.operator_id == record.get("operator_id")))

    def includes_reconciliation(self, record):
        conversation = record.conversation
        return (self._includes(record.updated_at, record.target.platform, record.target.shop_id)
                and (self.operator_id is None or (
                    isinstance(conversation, ReconciliationConversation)
                    and conversation.target == record.target and conversation.operator_id == self.operator_id)))

    def description(self, title="概览筛选"):
        dates = "全部时间"
        if self.start is not None:
            first_day = datetime.fromtimestamp(self.start).date()
            last_second = math.floor(math.nextafter(self.end, -math.inf))
            last_day = datetime.fromtimestamp(last_second).date()
            dates = str(first_day) if first_day == last_day else f"{first_day} 至 {last_day}"
        shop = self.shop_label or (self.shop[1] if self.shop else "全部店铺")
        if self.platform is not None and self.shop is None:
            shop = f"{'抖音' if self.platform == 'douyin' else '拼多多'} · {shop}"
        return f"{title} · {dates} · {shop} · {self.operator_label or '全部客服'}"


@dataclass(frozen=True)
class ConfirmedFollowup:
    case_key: str
    platform: str
    shop_id: str
    operator_id: str
    buyer_id: str
    conversation_id: str
    source_id: str
    outgoing_id: str
    reply_digest: str
    reason: str
    handled: bool

    def matches_case(self, case):
        if case is None or case.get("delivery") != "SENT":
            return False
        fields = ("case_key", "platform", "shop_id", "operator_id", "buyer_id",
                  "conversation_id", "source_id", "reason")
        if any(case.get(field) != getattr(self, field) for field in fields):
            return False
        reply = case.get("fallback")
        return ((case.get("handled") is not None) == self.handled
                and case.get("fallback_id") in ("", self.outgoing_id)
                and isinstance(reply, str)
                and hashlib.sha256(reply.encode("utf-8")).hexdigest() == self.reply_digest)


@dataclass(frozen=True)
class _Confirmation:
    key: str
    platform: str
    shop: str
    buyer: str
    timestamp: float
    outgoing: str
    context: dict

    @property
    def outbound_identity(self):
        return self.platform, self.shop, self.outgoing


def _official_id(value):
    return (isinstance(value, str) and value.casefold() not in _UNKNOWN_IDS
            and re.fullmatch(r"[^\s\x00-\x1f\x7f]{1,256}", value) is not None)


def _confirmation(row):
    key, platform, receipt_shop, timestamp, encoded, outgoing = row
    try:
        context = json.loads(encoded)
    except (TypeError, ValueError):
        return None
    if (not isinstance(context, dict) or context.get("platform") != platform
            or not isinstance(key, str) or re.fullmatch(r"[0-9a-f]{64}", key) is None
            or type(timestamp) not in (int, float) or not math.isfinite(timestamp) or timestamp <= 0):
        return None
    shop = context.get("shop_id")
    buyer = context.get("customer_id")
    source_id = context.get("source_message_id")
    baseline = context.get("baseline_message_ids")
    if (not all(_official_id(value) for value in (shop, buyer, source_id, outgoing, context.get("conversation_id")))
            or not isinstance(baseline, list) or outgoing == source_id or outgoing in baseline):
        return None
    if platform == "pinduoduo" and (receipt_shop != shop or context.get("message_key") != key):
        return None
    return _Confirmation(key, platform, shop, buyer, timestamp, outgoing, context)


def _read_confirmations(ledger_path):
    path = Path(ledger_path)
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as connection:
        connection.execute("BEGIN")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        sources = [
            query for table, query in (("douyin_attempt_evidence_v1", _DOUYIN_CONFIRMED),
                                       ("reception_receipts_v1", _PDD_CONFIRMED))
            if table in tables and any(row[1] == "outgoing_message_id"
                                      for row in connection.execute(f"PRAGMA table_info({table})"))
        ]
        if "reception_messages" not in tables or not sources:
            return None
        rows = [row for query in sources for row in connection.execute(query)]
    counts = Counter(row[0] for row in rows)
    confirmations = [item for row in rows if counts[row[0]] == 1
                     and (item := _confirmation(row)) is not None]
    outgoing_counts = Counter(item.outbound_identity for item in confirmations)
    return [item for item in confirmations if outgoing_counts[item.outbound_identity] == 1]


def _read_chat_events(session, message_keys):
    events = defaultdict(dict)
    for row in session.execute(_CHAT_EVENTS, {"message_keys": json.dumps(message_keys)}).mappings():
        # The bridge is unique by key and role. A conflicting legacy row
        # must not win merely because it was read last.
        pair = events[row["message_key"]]
        role = row["role"]
        pair[role] = None if role in pair else row
    return events


def _read_followups(session, message_keys):
    exists = session.execute(text(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_followup_v1'"
    )).scalar()
    if not exists:
        return {}
    return {row["case_key"]: row for row in session.execute(
        _FOLLOWUP_CASES, {"message_keys": json.dumps(message_keys)}).mappings()}


def _confirmed_followup(proof, reply_digest, case):
    operator_id = proof.context.get("operator_id")
    if case is None or not _official_id(operator_id) or not isinstance(case.get("reason"), str):
        return None
    link = ConfirmedFollowup(
        case_key=proof.key, platform=proof.platform, shop_id=proof.shop, operator_id=operator_id,
        buyer_id=proof.buyer, conversation_id=proof.context["conversation_id"],
        source_id=proof.context["source_message_id"], outgoing_id=proof.outgoing,
        reply_digest=reply_digest, reason=case["reason"], handled=case["handled"] is not None,
    )
    return link if link.matches_case(case) else None


def _chat_scope_matches(pair, platform, shop, buyer):
    return all(row is not None and row["platform"] == row["ingest_platform"] == platform
               and row["shop_key"] == shop and row["customer_uid"] == buyer and row["record_role"] == role
               for role, row in pair.items())


def _default_session_factory():
    from core.di_container import container
    from database.db_manager import DatabaseManager

    return container.get(DatabaseManager).get_session


def _reconciliation_attempt_targets(connection, tables, condition, params, *, missing_outbound_only,
                                    include_conversations):
    from core.reception_douyin_attempts import _restore as restore_douyin
    from core.reception_receipts import _restore as restore_pdd

    targets = defaultdict(set)
    conversations = defaultdict(set)
    missing_outbound, has_outbound = set(), set()
    for table, final_states in (
        ("douyin_attempt_evidence_v1", ("SENT",)),
        ("reception_receipts_v1", ("CONFIRMED", "SETTLED_SENT")),
    ):
        if table not in tables:
            continue
        rows = connection.execute(
            f"SELECT a.* FROM {table} AS a JOIN reception_messages AS m USING(message_key) {condition}",
            params,
        )
        for row in rows:
            key = row["message_key"]
            final = (missing_outbound_only and "outgoing_message_id" in row.keys()
                     and "state" in row.keys() and row["state"] in final_states)
            if final and row["outgoing_message_id"] not in (None, ""):
                has_outbound.add(key)
            try:
                if table == "douyin_attempt_evidence_v1":
                    attempt = restore_douyin((key, row["reservation_id"], row["context_json"], row["created_at"]))
                    context = attempt.context
                    target = ReconciliationTarget(key, context["platform"], context["shop_id"], context["customer_id"])
                    operator, conversation, source = (context[name] for name in (
                        "operator_id", "conversation_id", "source_message_id"))
                else:
                    context = restore_pdd(row).context
                    target = ReconciliationTarget(key, context.platform, context.shop_id, context.customer_id)
                    operator, conversation, source = context.operator_id, context.conversation_id, context.source_message_id
            except (IndexError, KeyError, TypeError, ValueError):
                continue
            targets[key].add(target)
            if include_conversations:
                try:
                    conversations[key].add(ReconciliationConversation(target, operator, conversation, source))
                except ValueError:
                    # Keep the existing record view for older evidence with unusable navigation IDs.
                    pass
            if final and row["outgoing_message_id"] in (None, ""):
                missing_outbound.add(key)
    if missing_outbound_only:
        targets = {key: targets[key] for key in missing_outbound - has_outbound}
    return targets, conversations


def _reconciliation_reply_target(key, pair, attempts):
    targets = set(attempts)
    for role, event in pair.items():
        if event is None or event["record_role"] != role:
            return None
        platform = event["ingest_platform"] or event["platform"]
        if event["platform"] not in (None, "", platform):
            return None
        try:
            targets.add(ReconciliationTarget(key, platform, event["shop_key"], event["customer_uid"]))
        except ValueError:
            return None
    return next(iter(targets)) if len(targets) == 1 else None


def read_reconciliation_history(session_factory, ledger_path, platform, shop_id, *, kind, message_key=None,
                                scope=None):
    """Read matching ledger rows. A dashboard scope uses the local update time."""
    state = _RECONCILIATION_HISTORY_STATES.get(kind)
    if state is None:
        raise ValueError("invalid reconciliation history kind")
    shop_filter = (platform, shop_id)
    if scope is not None:
        if not isinstance(scope, ConfirmedReplyScope) or (scope.shop or (None, None)) != shop_filter:
            raise ValueError("invalid reconciliation scope")
        shop_filter = scope.shop
    if ledger_path is None:
        from core.reception_auto_reply import DEFAULT_LEDGER_PATH

        ledger_path = DEFAULT_LEDGER_PATH
    condition = "WHERE m.status=?"
    params = (state,)
    if scope is not None and scope.start is not None:
        condition += " AND m.updated_at>=? AND m.updated_at<?"
        params += (scope.start, scope.end)
    if message_key is not None:
        condition += " AND m.message_key=?"
        params += (message_key,)
    with closing(sqlite3.connect(Path(ledger_path).resolve().as_uri() + "?mode=ro",
                                  uri=True, timeout=2)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if kind == "answer_present" and "reception_receipts_v1" in tables and any(
                row[1] == "outgoing_message_id" for row in connection.execute("PRAGMA table_info(reception_receipts_v1)")):
            condition = condition.replace("WHERE m.status=?", """WHERE (m.status=? OR (
                m.status='SENT' AND EXISTS (
                    SELECT 1 FROM reception_receipts_v1 AS r
                    WHERE r.message_key=m.message_key AND r.platform='pinduoduo'
                      AND r.state='CONFIRMED' AND TRIM(r.outgoing_message_id)<>''
                ) AND NOT EXISTS (
                    SELECT 1 FROM reception_receipts_v1 AS r
                    WHERE r.message_key=m.message_key AND r.platform='pinduoduo' AND r.state='SETTLED_SENT'
                )))""", 1)
        audited = ("EXISTS (SELECT 1 FROM reception_settlement_audit_v1 AS s "
                   "WHERE s.message_key=m.message_key AND s.status_before='SENT_UNVERIFIED' "
                   "AND s.settled_at=m.updated_at)"
                   if kind == "cancelled" and "reception_settlement_audit_v1" in tables else "0")
        rows = connection.execute(
            f"SELECT m.message_key, m.updated_at, {audited} AS ttl_settled FROM reception_messages AS m "
            f"{condition} ORDER BY m.updated_at DESC, m.message_key DESC", params
        ).fetchall()
        if not rows:
            return []
        attempts, conversations = _reconciliation_attempt_targets(
            connection, tables, condition, params, missing_outbound_only=kind == "missing_outbound",
            include_conversations=message_key is not None or (scope is not None and scope.operator_id is not None))
    if kind == "missing_outbound":
        rows = [row for row in rows if row["message_key"] in attempts]
        if not rows:
            return []

    with (session_factory or _default_session_factory())() as session:
        events = (_read_chat_events(session, [row["message_key"] for row in rows])
                  if inspect(session.connection()).has_table("reception_ingest_v1") else {})

    records = []
    for key, updated_at, ttl_settled in rows:
        if type(updated_at) not in (int, float) or not math.isfinite(updated_at) or updated_at <= 0:
            continue
        pair = events.get(key, {})
        target = _reconciliation_reply_target(key, pair, attempts.get(key, ()))
        if target is None or (shop_filter is not None and (target.platform, target.shop_id) != shop_filter):
            continue
        question = pair.get("customer", {}).get("content")
        reply = pair.get("assistant", {}).get("content") if message_key is not None else ""
        if isinstance(question, str) and message_key is None:
            question = question[:120]
        links = conversations.get(key, ())
        conversation = next(iter(links)) if len(links) == 1 else None
        if conversation is not None and conversation.target != target:
            conversation = None
        record = ReconciliationHistoryEntry(
            target, updated_at, bool(ttl_settled),
            question if isinstance(question, str) else "",
            reply if isinstance(reply, str) else "",
            kind, conversation,
        )
        if scope is None or scope.includes_reconciliation(record):
            records.append(record)
    return records


def read_cancelled_history(session_factory, ledger_path, platform, shop_id, *, message_key=None):
    """Read cancelled sends using the original cancellation-only entry point."""
    return read_reconciliation_history(session_factory, ledger_path, platform, shop_id,
                                       kind="cancelled", message_key=message_key)


def read_reconciliation_message(session_factory, ledger_path, target):
    """Read the current ledger state for a review without changing its status."""
    with closing(sqlite3.connect(Path(ledger_path).resolve().as_uri() + "?mode=ro",
                                  uri=True, timeout=2)) as connection:
        connection.execute("BEGIN")
        row = connection.execute(
            "SELECT status, updated_at FROM reception_messages WHERE message_key=?",
            (target.message_key,),
        ).fetchone()
        if row is None:
            return None
        status, updated_at = row
        submitted = False
        if status == "SENT_UNVERIFIED" and target.platform == "pinduoduo" and connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_receipts_v1'").fetchone():
            receipt = connection.execute(
                "SELECT context_json FROM reception_receipts_v1 "
                "WHERE message_key=? AND platform=? AND shop_id=? AND state='SUBMITTED'",
                (target.message_key, target.platform, target.shop_id),
            ).fetchone()
            if receipt is not None:
                try:
                    context = json.loads(receipt[0])
                except (TypeError, ValueError):
                    context = None
                submitted = (isinstance(context, dict) and context.get("platform") == target.platform
                             and context.get("shop_id") == target.shop_id
                             and context.get("message_key") == target.message_key
                             and context.get("customer_id") == target.customer_uid)
        ttl_settled = False
        if status == "CANCELLED" and connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_settlement_audit_v1'").fetchone():
            ttl_settled = connection.execute(
                "SELECT 1 FROM reception_settlement_audit_v1 WHERE message_key=? AND status_before='SENT_UNVERIFIED'",
                (target.message_key,),
            ).fetchone() is not None

    record = dict(status=status, updated_at=updated_at, ttl_settled=ttl_settled, submitted=submitted,
                  source_text="", chat_state="missing")
    try:
        with (session_factory or _default_session_factory())() as session:
            pair = _read_chat_events(session, [target.message_key]).get(target.message_key, {})
    except Exception:
        record["chat_state"] = "unavailable"
        return record

    if not _chat_scope_matches(pair, target.platform, target.shop_id, target.customer_uid):
        record["chat_state"] = "conflict"
    else:
        question = pair.get("customer", {}).get("content")
        if isinstance(question, str) and question.strip():
            record.update(source_text=question, chat_state="matched")
    return record


def _verified_reply(proof, pair):
    if not _chat_scope_matches(pair, proof.platform, proof.shop, proof.buyer):
        return None
    reply = pair.get("assistant", {}).get("content")
    if not isinstance(reply, str) or not reply.strip():
        return None
    digest = hashlib.sha256(reply.encode("utf-8")).hexdigest()
    if proof.platform == "douyin":
        if digest != proof.context.get("candidate_sha256"):
            return None
    elif reply != proof.context.get("candidate_text"):
        return None
    return reply, digest


def _confirmed_conversation(proof, reply_digest):
    operator_id = proof.context.get("operator_id")
    if not _official_id(operator_id):
        return None
    target = ReconciliationTarget(proof.key, proof.platform, proof.shop, proof.buyer)
    conversation = ReconciliationConversation(
        target, operator_id, proof.context["conversation_id"], proof.context["source_message_id"],
    )
    return ConfirmedReplyConversation(conversation, proof.outgoing, reply_digest)


def read_current_confirmed_conversation(session_factory, ledger_path, expected):
    """Return the original conversation only while the selected receipt still matches."""
    if (not isinstance(expected, ConfirmedReplyConversation)
            or not isinstance(expected.conversation, ReconciliationConversation)):
        return None
    key = expected.conversation.target.message_key
    confirmations = _read_confirmations(ledger_path)
    proof = next((item for item in confirmations or () if item.key == key), None)
    if proof is None:
        return None
    with session_factory() as session:
        pair = _read_chat_events(session, [key])[key]
    verified = _verified_reply(proof, pair)
    if verified is None:
        return None
    current = _confirmed_conversation(proof, verified[1])
    return current.conversation if current == expected else None


def read_confirmed_replies(session_factory, ledger_path):
    """Return local history, or None when the confirmation tables are unavailable."""
    confirmations = _read_confirmations(ledger_path)
    if not confirmations:
        return confirmations
    keys = [item.key for item in confirmations]
    with session_factory() as session:
        events = _read_chat_events(session, keys)
        cases = _read_followups(session, keys)

    history = []
    for item in confirmations:
        pair = events[item.key]
        verified = _verified_reply(item, pair)
        if verified is None:
            continue
        reply, reply_digest = verified
        question = pair.get("customer", {}).get("content")
        operator_id = item.context.get("operator_id")
        record = {
            "key": item.key, "platform": item.platform, "shop_id": item.shop, "customer_uid": item.buyer,
            "source_text": question if isinstance(question, str) else "", "reply_text": reply,
            "sent_at": item.timestamp, "send_status": "SENT",
            "operator_id": operator_id if _official_id(operator_id) else None,
        }
        reference = _confirmed_conversation(item, reply_digest)
        if reference is not None:
            record["confirmed_conversation"] = reference
        followup = _confirmed_followup(item, reply_digest, cases.get(item.key))
        if followup is not None:
            record["followup"] = followup
        history.append(record)
    return sorted(history, key=lambda row: (row["sent_at"], row["key"]), reverse=True)
