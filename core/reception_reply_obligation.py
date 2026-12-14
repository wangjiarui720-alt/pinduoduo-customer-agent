# -*- coding: utf-8 -*-
"""回复义务账本状态机（强制回复闭环的持久化权威层）。

以平台官方待回复提示为唯一权威：任何被平台标记为待回复/超时/纠纷预警/
未读倒计时的会话，都必须完成理解回复或安慰回复后才能结清。本模块只记账，
不发送、不生成、不碰 DOM——发送编排仍走既有 dispatch/auto_reply 链路。

设计约束（与 _Ledger / dispatch 既有约定对齐）：
- SQLite + RLock + 独立连接 + 条件 UPDATE（rowcount 乐观栅栏）+ 幂等写；
- 隐私纪律：绝不落买家正文/客服文案，只存平台元数据、会话/消息键、
  信号类型、通道与结果码；文案只存短指纹（hash）；
- fail-closed：complete() 必须携带合法落地证据（官方信号消失或发送确认），
  否则拒绝——不伪造"已完成"；
- 重启安全：状态全部持久化，重启后 due()/needs_human 仍可被巡检续跑。

状态机：
    open --mark_attempt(sent/sent_unverified)--> in_flight
    open --mark_attempt(failed)--> open（指数退避 retry_after；
        连续 failed 达阈值自动 --> needs_human）
    open/in_flight --complete(evidence)--> completed
    open/in_flight --needs_human(reason)--> needs_human
    * --retire(reason)--> retired（会话被平台关闭/移除等）
    completed/needs_human/retired --upsert_signal(新官方信号)--> open（重新拉起）
"""

from __future__ import annotations

import hashlib
import math
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

__all__ = [
    "OfficialPendingSignal",
    "ObligationRecord",
    "ReplyObligationLedger",
    "OBLIGATION_EVIDENCE_KINDS",
    "OBLIGATION_SIGNAL_TYPES",
    "OBLIGATION_STATUS_OPEN",
    "OBLIGATION_STATUS_IN_FLIGHT",
    "OBLIGATION_STATUS_COMPLETED",
    "OBLIGATION_STATUS_NEEDS_HUMAN",
    "OBLIGATION_STATUS_RETIRED",
]

SUPPORTED_PLATFORMS = frozenset(
    {"douyin", "pinduoduo", "kuaishou", "weixin_store", "xiaohongshu"}
)

OBLIGATION_STATUS_OPEN = "open"
OBLIGATION_STATUS_IN_FLIGHT = "in_flight"
OBLIGATION_STATUS_COMPLETED = "completed"
OBLIGATION_STATUS_NEEDS_HUMAN = "needs_human"
OBLIGATION_STATUS_RETIRED = "retired"
PDD_CONSULTATION_REVIEW_REASON = "PDD_CONSULTATION_CARD_NEEDS_HUMAN"
PDD_ORDER_CONFIRMATION_REVIEW_REASON = "PDD_ORDER_CONFIRMATION_NEEDS_HUMAN"
PDD_SILENT_RECOMMENDATION_REVIEW_REASON = "PDD_SILENT_RECOMMENDATION_NEEDS_HUMAN"
_PDD_PANEL_REVIEW_REASONS = (PDD_CONSULTATION_REVIEW_REASON, PDD_ORDER_CONFIRMATION_REVIEW_REASON,
                            PDD_SILENT_RECOMMENDATION_REVIEW_REASON)

# 进程级共享账本（runtime/reply_obligations.sqlite3）。测试可用
# VUTIDE_REPLY_OBLIGATIONS_PATH 指向临时库隔离。
_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_LEDGER_PATH = _ROOT / "runtime" / "reply_obligations.sqlite3"
_SHARED: Optional["ReplyObligationLedger"] = None
_SHARED_LOCK = threading.Lock()


def shared_obligation_ledger() -> "ReplyObligationLedger":
    global _SHARED
    with _SHARED_LOCK:
        if _SHARED is None:
            import os

            override = os.environ.get("VUTIDE_REPLY_OBLIGATIONS_PATH", "")
            _SHARED = ReplyObligationLedger(Path(override) if override else _DEFAULT_LEDGER_PATH)
        return _SHARED


def reset_shared_obligation_ledger() -> None:
    """测试隔离入口：丢弃进程级缓存实例（文件本身不受影响）。"""
    global _SHARED
    with _SHARED_LOCK:
        _SHARED = None

# 官方信号类型白名单：来源必须是平台官方提示（面板行/页面待回复标记/
# 未读倒计时/平台超时/纠纷预警），不是我们自己推断的"最后一条是买家"。
OBLIGATION_SIGNAL_TYPES = frozenset(
    {
        "official_unreply_panel",   # 拼多多官方 unreply 面板行
        "official_page_pending",    # 页面「待回复」提示（unReplyTs / unTimeout / timeout 分组）
        "session_unread",           # 会话未读（抖音 unreadCount>0）
        "session_countdown",        # 会话倒计时已过期（countdownTime 过期）
        "dispute_warning",          # 纠纷/售后托管预警卡
        "platform_timeout",         # 平台超时未回复提示
    }
)

# 落地证据白名单：complete() 只认这几种，语义各自对齐既有结算层。
OBLIGATION_EVIDENCE_KINDS = frozenset(
    {
        "platform_confirmed",       # complete_send confirmed（SENT + platform_confirmed）
        "answer_present",           # settle_owned_answer_present（PDD 官方回执）
        "official_signal_cleared",  # 官方待回复信号从平台页面消失（扫描器/面板不再报告）
        "reminder_cleared",         # 页内提醒消失（提醒驱动闭环的完成判定）
    }
)

_RETRY_BACKOFF_BASE_SECONDS = 5.0
_RETRY_BACKOFF_MAX_SECONDS = 300.0
# 连续 failed（未产生发送）达到阈值自动转人工：全部方法/通道耗尽的账本级
# 判定，needs_human 经 watchdog obligations 摘要给人工介入弹窗消费。
# 只统计 failed——skipped 是环境性跳过（店铺暂停/队列过期），不代表方法链
# 耗尽，不计入升级序列。新官方信号到达会按 upsert_signal 语义重新拉起。
_NEEDS_HUMAN_AFTER_FAILURES = 6
_FOCUS_RECOVERY_PENDING = "focus_recovery_pending"
PDD_SOURCE_CARD_RECOVERY_PENDING = "pdd_source_card_recovery_pending"
PDD_IMAGE_TAIL_RECOVERY_PENDING = "pdd_image_tail_recovery_pending"
PDD_VIDEO_TAIL_RECOVERY_PENDING = "pdd_video_tail_recovery_pending"
_FOCUS_ONLY_FAILURES = frozenset({"focus_deadline_failed", "focus_deadline_retry_exhausted"})


def _finite_time(value) -> Optional[float]:
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    return None


def _short_text(value, limit: int = 64) -> str:
    if value is None:
        return ""
    text = str(value)
    return text if len(text) <= limit else text[:limit]


def fingerprint_text(text: str) -> str:
    """文案指纹：只落 hash，不落原文（隐私纪律）。"""
    if not isinstance(text, str) or not text:
        return ""
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:32]


@dataclass(frozen=True)
class OfficialPendingSignal:
    """一次官方待回复信号的发现记录（由平台发现层上报）。"""

    platform: str
    shop_id: str
    conversation_key: str
    signal_type: str
    observed_at: float
    message_key: str = ""
    evidence: str = ""  # 仅平台元数据（模板/分组/计数），绝不含买家正文

    def validated(self) -> "OfficialPendingSignal":
        if self.platform not in SUPPORTED_PLATFORMS:
            raise ValueError("obligation_platform_unsupported")
        if not isinstance(self.shop_id, str) or not self.shop_id:
            raise ValueError("obligation_shop_id_required")
        if not isinstance(self.conversation_key, str) or not self.conversation_key:
            raise ValueError("obligation_conversation_required")
        if self.signal_type not in OBLIGATION_SIGNAL_TYPES:
            raise ValueError("obligation_signal_type_unrecognized")
        if _finite_time(self.observed_at) is None:
            raise ValueError("obligation_observed_at_invalid")
        return self

    @property
    def obligation_key(self) -> str:
        raw = json_canonical((self.platform, self.shop_id, self.conversation_key))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @property
    def source_key(self) -> str:
        raw = json_canonical(("pending_source", self.platform, self.shop_id, self.conversation_key, self.message_key))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @property
    def store_key(self) -> str:
        return obligation_store_key(self.platform, self.shop_id)


def obligation_store_key(platform, shop_id) -> str:
    return hashlib.sha256(json_canonical((platform, shop_id)).encode("utf-8")).hexdigest()


def json_canonical(value) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class ObligationRecord:
    obligation_key: str
    platform: str
    store_key: str
    conversation_key: str
    signal_type: str
    status: str
    message_key: str
    evidence: str
    first_seen_at: float
    last_signal_at: float
    attempts: int
    last_attempt_at: Optional[float]
    last_result: str
    retry_after: Optional[float]
    dispatch_key: str = ""


class ReplyObligationLedger:
    """持久回复义务账本。读取错误由调用方与空队列区分。"""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS reply_obligations_v1 ("
                " obligation_key TEXT PRIMARY KEY,"
                " platform TEXT NOT NULL,"
                " store_key TEXT NOT NULL,"
                " conversation_key TEXT NOT NULL,"
                " signal_type TEXT NOT NULL,"
                " status TEXT NOT NULL,"
                " message_key TEXT NOT NULL DEFAULT '',"
                " evidence TEXT NOT NULL DEFAULT '',"
                " first_seen_at REAL NOT NULL,"
                " last_signal_at REAL NOT NULL,"
                " attempts INTEGER NOT NULL DEFAULT 0,"
                " last_attempt_at REAL,"
                " last_result TEXT NOT NULL DEFAULT '',"
                " retry_after REAL,"
                " dispatch_key TEXT NOT NULL DEFAULT '')"
            )
            if "dispatch_key" not in {row[1] for row in connection.execute("PRAGMA table_info(reply_obligations_v1)")}:
                connection.execute("ALTER TABLE reply_obligations_v1 ADD COLUMN dispatch_key TEXT NOT NULL DEFAULT ''")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS reply_obligations_due_idx"
                " ON reply_obligations_v1 (status, retry_after)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS reply_obligations_store_due_idx"
                " ON reply_obligations_v1 (store_key, status, retry_after)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS reply_obligations_confirmation_idx"
                " ON reply_obligations_v1 (status, obligation_key) WHERE dispatch_key<>''"
            )
            # 纯追加尝试流水：通道/文案指纹/结果码，只作对账与防刷屏，
            # 不含任何文案原文。
            connection.execute(
                "CREATE TABLE IF NOT EXISTS reply_attempts_v1 ("
                " attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " obligation_key TEXT NOT NULL,"
                " at REAL NOT NULL,"
                " channel TEXT NOT NULL DEFAULT '',"
                " copy_kind TEXT NOT NULL DEFAULT '',"
                " copy_fingerprint TEXT NOT NULL DEFAULT '',"
                " result TEXT NOT NULL DEFAULT '',"
                " detail TEXT NOT NULL DEFAULT '')"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS reply_attempts_obligation_idx"
                " ON reply_attempts_v1 (obligation_key, at)"
            )

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    # ------------------------------------------------------------------
    # 信号入账

    @staticmethod
    def _tracking_key(connection, signal):
        if signal.message_key and connection.execute(
                "SELECT 1 FROM reply_obligations_v1 WHERE obligation_key=?", (signal.source_key,)
        ).fetchone():
            return signal.source_key
        return signal.obligation_key

    def tracking_key(self, signal: OfficialPendingSignal) -> str:
        with self._connect() as connection:
            return self._tracking_key(connection, signal)

    def open_later_source(self, previous, signal: OfficialPendingSignal):
        """Keep the earlier dispatch and audit intact when its sender has proved a separate later turn."""
        checked = signal.validated()
        if (not checked.message_key or checked.message_key == previous.message_key
                or previous.obligation_key != checked.obligation_key or not previous.dispatch_key
                or previous.status not in {"in_flight", "needs_human"}):
            return None
        with self.lock, self._connect() as connection:
            inserted = connection.execute(
                "INSERT OR IGNORE INTO reply_obligations_v1 "
                "(obligation_key,platform,store_key,conversation_key,signal_type,status,message_key,"
                "evidence,first_seen_at,last_signal_at) "
                "SELECT ?,platform,store_key,conversation_key,?,'open',?,?,?,? FROM reply_obligations_v1 "
                "WHERE obligation_key=? AND platform=? AND store_key=? AND conversation_key=? "
                "AND message_key=? AND dispatch_key=? AND status IN ('in_flight','needs_human') "
                "AND attempts=? AND last_attempt_at=? AND last_signal_at<=?",
                (checked.source_key, checked.signal_type, checked.message_key, _short_text(checked.evidence),
                 checked.observed_at, checked.observed_at, previous.obligation_key, checked.platform,
                 checked.store_key, checked.conversation_key, previous.message_key, previous.dispatch_key,
                 previous.attempts, previous.last_attempt_at, checked.observed_at))
            return checked.source_key if inserted.rowcount == 1 else None

    def upsert_signal(self, signal: OfficialPendingSignal, now=None) -> str:
        """Only a newer, different message can reset a live obligation's budget."""
        checked = signal.validated()
        at = _finite_time(now)
        if at is None:
            at = checked.observed_at
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            key = self._tracking_key(connection, checked)
            connection.execute(
                "INSERT INTO reply_obligations_v1"
                " (obligation_key, platform, store_key, conversation_key,"
                "  signal_type, status, message_key, evidence, first_seen_at, last_signal_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(obligation_key) DO UPDATE SET"
                "  status=CASE WHEN message_key<>excluded.message_key OR status='retired'"
                "    THEN 'open' ELSE status END,"
                "  attempts=CASE WHEN message_key<>excluded.message_key OR status='retired'"
                "    THEN 0 ELSE attempts END,"
                "  last_attempt_at=CASE WHEN message_key<>excluded.message_key OR status='retired'"
                "    THEN NULL ELSE last_attempt_at END,"
                "  last_result=CASE WHEN message_key<>excluded.message_key OR status='retired'"
                "    THEN '' ELSE last_result END,"
                "  retry_after=CASE WHEN message_key<>excluded.message_key OR status='retired'"
                "    THEN NULL ELSE retry_after END,"
                "  signal_type=excluded.signal_type, message_key=excluded.message_key,"
                "  evidence=CASE WHEN status='completed' AND message_key=excluded.message_key"
                "    THEN evidence ELSE excluded.evidence END,"
                "  dispatch_key=CASE WHEN message_key<>excluded.message_key OR status='retired'"
                "    THEN '' ELSE dispatch_key END,"
                "  last_signal_at=excluded.last_signal_at"
                " WHERE excluded.last_signal_at>=last_signal_at AND status<>'in_flight'"
                "   AND NOT (status='needs_human' AND dispatch_key<>'')"
                "   AND (excluded.message_key<>'' OR message_key='')",
                (key, checked.platform, checked.store_key, checked.conversation_key,
                 checked.signal_type, OBLIGATION_STATUS_OPEN, checked.message_key,
                 _short_text(checked.evidence), at, at),
            )
        return key

    # ------------------------------------------------------------------
    # 查询

    def get(self, obligation_key: str) -> Optional[ObligationRecord]:
        with self.lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM reply_obligations_v1 WHERE obligation_key=?",
                (obligation_key,),
            ).fetchone()
        return self._record(row) if row is not None else None

    def due(self, now=None, platform: str = "", store_key: str = "",
            limit: int = 64, in_flight_ttl: float = 900.0,
            *, open_only=False) -> List[ObligationRecord]:
        """到期义务；in_flight 仅供对账，不能视作重发许可。"""
        at = _finite_time(now)
        deadline = at if at is not None else math.inf
        params: List[object] = [OBLIGATION_STATUS_OPEN, deadline]
        condition = "(status=? AND (retry_after IS NULL OR retry_after<=?))"
        if not open_only:
            condition = "(" + condition + " OR (status=? AND last_attempt_at<=?))"
            params.extend((OBLIGATION_STATUS_IN_FLIGHT, deadline - max(0.0, float(in_flight_ttl))))
        clauses = [condition]
        if platform:
            clauses.append("platform=?")
            params.append(platform)
        if store_key:
            clauses.append("store_key=?")
            params.append(store_key)
        query = ("SELECT * FROM reply_obligations_v1 WHERE " + " AND ".join(clauses)
                 + " ORDER BY first_seen_at, obligation_key LIMIT ?")
        params.append(max(1, int(limit)))
        with self.lock, self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [self._record(row) for row in rows]

    def pending_confirmations(self, status, *, after="", limit=8):
        if status not in {OBLIGATION_STATUS_IN_FLIGHT, OBLIGATION_STATUS_NEEDS_HUMAN}:
            raise ValueError("obligation_confirmation_status_invalid")
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM reply_obligations_v1 WHERE status=? AND dispatch_key<>''"
                " AND obligation_key>? ORDER BY obligation_key LIMIT ?",
                (status, after, max(1, min(int(limit), 64))),
            ).fetchall()
        return [self._record(row) for row in rows]

    def legacy_panel_obligations(self, store_key, *, after="", limit=8):
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM reply_obligations_v1 WHERE store_key=? AND platform='pinduoduo'"
                " AND signal_type='official_unreply_panel' AND dispatch_key='' AND message_key<>''"
                " AND status IN ('open','needs_human','in_flight') AND obligation_key>?"
                " ORDER BY obligation_key LIMIT ?",
                (store_key, after, max(1, min(int(limit), 64))),
            ).fetchall()
        return [self._record(row) for row in rows]

    def by_status(self, status: str, limit: int = 64) -> List[ObligationRecord]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM reply_obligations_v1 WHERE status=?"
                " ORDER BY last_signal_at DESC LIMIT ?",
                (status, max(1, int(limit))),
            ).fetchall()
        return [self._record(row) for row in rows]

    def counts(self, *, store_key=None) -> dict:
        where, params = (" WHERE store_key=?", (store_key,)) if store_key is not None else ("", ())
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) FROM reply_obligations_v1" + where + " GROUP BY status", params,
            ).fetchall()
        return {row[0]: int(row[1]) for row in rows}

    def backlog_counts(self, store_keys):
        keys = tuple(dict.fromkeys(store_keys))
        if not keys:
            return {}
        counts = {key: dict.fromkeys(("open", "in_flight", "needs_human"), 0) for key in keys}
        with self.lock, self._connect() as connection:
            for start in range(0, len(keys), 256):
                batch = keys[start:start + 256]
                marks = ",".join("?" * len(batch))
                rows = connection.execute(
                    "SELECT store_key, status, COUNT(*) FROM reply_obligations_v1"
                    f" WHERE store_key IN ({marks}) AND status IN ('open','in_flight','needs_human')"
                    " GROUP BY store_key, status", batch,
                )
                for key, status, count in rows:
                    counts[key][status] = count
        return counts

    def review_reason_counts(self, store_keys):
        """Group persisted manual reviews using fixed codes and exact attempt evidence."""
        keys = tuple(dict.fromkeys(store_keys))
        counts = {key: {} for key in keys}
        if not keys:
            return counts
        focus_details = tuple(sorted(_FOCUS_ONLY_FAILURES))
        focus_marks = ",".join("?" * len(focus_details))
        with self.lock, self._connect() as connection:
            for start in range(0, len(keys), 256):
                batch = keys[start:start + 256]
                marks = ",".join("?" * len(batch))
                rows = connection.execute(f"""
                    SELECT o.store_key,
                        CASE
                            WHEN o.dispatch_key<>'' OR o.last_result='delivery_unverified'
                                THEN 'delivery_unverified'
                            WHEN o.last_result=? THEN 'consultation_review'
                            WHEN o.last_result=? THEN 'order_confirmation_review'
                            WHEN o.last_result=? THEN 'silent_recommendation_review'
                            WHEN o.last_result='manual_review' THEN 'manual_review'
                            WHEN o.last_result='verified_not_sent' THEN 'verified_not_sent'
                            WHEN o.platform='pinduoduo' AND o.signal_type='official_unreply_panel'
                                 AND o.last_result='focus_deadline_exhausted' THEN 'focus_timeout'
                            WHEN o.last_result='failed' AND a.channel='store_dispatch' AND a.result='failed'
                                 AND (a.detail IN ({focus_marks})
                                      OR (o.platform='pinduoduo' AND a.detail='focus_retry_exhausted'))
                                THEN 'focus_timeout'
                            WHEN o.last_result='failed' AND a.channel='store_dispatch' AND a.result='failed'
                                 AND a.detail='target_buyer_unverified' THEN 'target_unverified'
                            WHEN o.last_result='failed' AND a.channel='store_dispatch' AND a.result='failed'
                                 AND a.detail='duplicate_message' THEN 'duplicate_message'
                            WHEN o.last_result IN ('failed', 'skipped') THEN 'processing_incomplete'
                            ELSE 'reason_unverified'
                        END AS reason_code,
                        COUNT(*)
                    FROM reply_obligations_v1 o
                    LEFT JOIN reply_attempts_v1 a ON a.attempt_id=(
                        SELECT id.attempt_id FROM reply_attempts_v1 id
                        WHERE id.obligation_key=o.obligation_key AND id.at=o.last_attempt_at
                        ORDER BY id.attempt_id DESC LIMIT 1
                    )
                    WHERE o.store_key IN ({marks}) AND o.status='needs_human'
                    GROUP BY o.store_key, reason_code
                    """, (*_PDD_PANEL_REVIEW_REASONS, *focus_details, *batch))
                for key, reason, count in rows:
                    counts[key][reason] = count
        return counts

    @staticmethod
    def retry_delay(attempts: int) -> float:
        """指数退避：5s 起步，封顶 300s。"""
        return min(_RETRY_BACKOFF_BASE_SECONDS * (2 ** min(6, max(0, attempts - 1))),
                   _RETRY_BACKOFF_MAX_SECONDS)

    @staticmethod
    def _failed_streak(connection, obligation_key: str, attempts: int) -> int:
        """只数当前消息产生的连续失败。"""
        rows = connection.execute(
            "SELECT result FROM reply_attempts_v1 WHERE obligation_key=?"
            " ORDER BY attempt_id DESC LIMIT ?",
            (obligation_key, min(attempts, _NEEDS_HUMAN_AFTER_FAILURES - 1)),
        ).fetchall()
        streak = 0
        for (result,) in rows:
            if result != "failed":
                break
            streak += 1
        return streak

    # ------------------------------------------------------------------
    # 状态推进

    def mark_attempt(self, obligation_key: str, *, result: str,
                     channel: str = "", copy_kind: str = "", copy_text: str = "",
                     detail: str = "", now=None, retry_after: Optional[float] = None,
                     message_key=None, dispatch_key="") -> bool:
        """Record an attempt for the exact message; unknown sends need reconciliation."""
        at = _finite_time(now)
        if at is None:
            raise ValueError("obligation_attempt_time_invalid")
        if result not in {"sent", "sent_unverified", "failed", "skipped"}:
            raise ValueError("obligation_attempt_result_unrecognized")
        dispatched = result in {"sent", "sent_unverified"}
        if dispatch_key and (not dispatched or len(dispatch_key) != 64
                             or any(c not in "0123456789abcdef" for c in dispatch_key)):
            raise ValueError("obligation_dispatch_key_invalid")
        new_status = OBLIGATION_STATUS_IN_FLIGHT if dispatched else OBLIGATION_STATUS_OPEN
        fp = fingerprint_text(copy_text) if copy_text else ""
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT attempts, message_key, last_attempt_at, last_result FROM reply_obligations_v1"
                " WHERE obligation_key=? AND status='open'", (obligation_key,),
            ).fetchone()
            if (row is None or message_key is not None and row[1] != message_key
                    or row[2] is not None and at < row[2]):
                return False
            previous_attempts = int(row[0])
            delay = (self.retry_delay(previous_attempts + 1) if retry_after is None
                     else max(0.0, float(retry_after)))
            recovery_ended = row[3] in (
                _FOCUS_RECOVERY_PENDING, PDD_SOURCE_CARD_RECOVERY_PENDING, PDD_IMAGE_TAIL_RECOVERY_PENDING,
                PDD_VIDEO_TAIL_RECOVERY_PENDING
            ) and not dispatched
            failures_exhausted = (result == "failed"
                and self._failed_streak(connection, obligation_key, previous_attempts) + 1 >= _NEEDS_HUMAN_AFTER_FAILURES)
            if recovery_ended or failures_exhausted:
                new_status = OBLIGATION_STATUS_NEEDS_HUMAN
            connection.execute(
                "UPDATE reply_obligations_v1 SET attempts=attempts+1, last_attempt_at=?,"
                " last_result=?, status=?, retry_after=?, dispatch_key=? WHERE obligation_key=?",
                (at, result, new_status, at + delay if new_status == OBLIGATION_STATUS_OPEN else None,
                 dispatch_key, obligation_key),
            )
            connection.execute(
                "INSERT INTO reply_attempts_v1"
                " (obligation_key, at, channel, copy_kind, copy_fingerprint,"
                "  result, detail) VALUES (?,?,?,?,?,?,?)",
                (
                    obligation_key,
                    at,
                    _short_text(channel, 48),
                    _short_text(copy_kind, 48),
                    fp,
                    _short_text(result, 48),
                    _short_text(detail, 96),
                ),
            )
        return True

    def sender_history_review_anchors(self, store_key, *, now):
        """Bounded candidates for an owned, read-only check. Does not reopen a review."""
        with self.lock, self._connect() as connection:
            return tuple(connection.execute(
                "SELECT o.conversation_key, o.message_key FROM reply_obligations_v1 AS o"
                " WHERE o.store_key=? AND o.platform='douyin' AND o.signal_type='session_unread'"
                " AND o.status='needs_human' AND o.last_result='failed' AND o.dispatch_key=''"
                " AND o.attempts=? AND o.last_attempt_at<=? AND o.message_key<>''"
                " AND (SELECT COUNT(*) FROM (SELECT a.channel, a.result, a.detail FROM reply_attempts_v1 AS a"
                " WHERE a.obligation_key=o.obligation_key ORDER BY a.attempt_id DESC LIMIT ?)"
                " WHERE channel='store_dispatch' AND result='failed' AND detail='target_buyer_unverified')=?"
                " ORDER BY o.last_signal_at DESC, o.obligation_key LIMIT 8",
                (store_key, _NEEDS_HUMAN_AFTER_FAILURES, now - _RETRY_BACKOFF_MAX_SECONDS,
                 _NEEDS_HUMAN_AFTER_FAILURES, _NEEDS_HUMAN_AFTER_FAILURES),
            ).fetchall())

    def reopen_focus_failure(self, signal: OfficialPendingSignal, *, verified_sender_history=False,
                             verified_source_card_history=False, verified_buyer_image_tail=False,
                             verified_buyer_video_tail=False) -> bool:
        """Allow one fresh focus attempt after exclusively pre-handoff timeouts."""
        checked = signal.validated()
        if (not checked.message_key or (checked.platform, checked.signal_type) not in {
                ("pinduoduo", "official_unreply_panel"), ("douyin", "session_unread")}):
            return False
        # Older Douyin exhaustion records can hide a buyer mismatch.
        details = (_FOCUS_ONLY_FAILURES | {"focus_retry_exhausted"} if checked.platform == "pinduoduo"
                   else _FOCUS_ONLY_FAILURES)
        attempt_count, recovery_state = _NEEDS_HUMAN_AFTER_FAILURES, _FOCUS_RECOVERY_PENDING
        proofs = (verified_source_card_history, verified_buyer_image_tail, verified_buyer_video_tail)
        if any(proofs):
            if checked.platform != "pinduoduo" or verified_sender_history or sum(flag is True for flag in proofs) != 1:
                return False
            # The seventh attempt was the original one-shot focus recovery.
            # The newly supported tail must be proved before one more attempt.
            attempt_count += 1
            details = _FOCUS_ONLY_FAILURES
            recovery_state = (PDD_VIDEO_TAIL_RECOVERY_PENDING if verified_buyer_video_tail else
                              PDD_IMAGE_TAIL_RECOVERY_PENDING if verified_buyer_image_tail else PDD_SOURCE_CARD_RECOVERY_PENDING)
        if verified_sender_history is True:
            if checked.platform != "douyin":
                return False
            details = {"target_buyer_unverified"}
        key, at = checked.obligation_key, checked.observed_at
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            attempts = connection.execute(
                "SELECT channel, result, detail FROM reply_attempts_v1 WHERE obligation_key=?"
                " ORDER BY attempt_id DESC LIMIT ?", (key, attempt_count),
            ).fetchall()
            if (len(attempts) != attempt_count
                    or any(channel != "store_dispatch" or result != "failed" or detail not in details
                           for channel, result, detail in attempts)):
                return False
            changed = connection.execute(
                "UPDATE reply_obligations_v1 SET status='open', last_result=?, retry_after=NULL"
                " WHERE obligation_key=? AND platform=? AND signal_type=? AND message_key=?"
                " AND last_signal_at=? AND last_attempt_at<=? AND dispatch_key=''"
                " AND status='needs_human' AND last_result='failed' AND attempts=?",
                (recovery_state, key, checked.platform, checked.signal_type, checked.message_key,
                 at, at - _RETRY_BACKOFF_MAX_SECONDS, attempt_count),
            )
            return changed.rowcount == 1

    def reopen_focus_deadline_exhausted(self, signal: OfficialPendingSignal) -> bool:
        """官方面板重新出现时，重开 focus 超时耗尽（focus_deadline_exhausted）的
        needs_human，让它重新走 focus（不聚焦直读）。只重开一次（last_result 改
        focus_recovery_pending），防止无限重开；重开后的 focus 由 dispatch 的正常
        链路接续（直读 held 新鲜则成功，过期则再次聚焦失败、回到 needs_human 但
        不再重开）。"""
        checked = signal.validated()
        if (not checked.message_key or (checked.platform, checked.signal_type) not in {
                ("pinduoduo", "official_unreply_panel"), ("douyin", "session_unread")}):
            return False
        key = checked.obligation_key
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT last_result FROM reply_obligations_v1"
                " WHERE obligation_key=? AND status='needs_human' AND dispatch_key=''"
                " AND last_result='focus_deadline_exhausted'",
                (key,),
            ).fetchone()
            if row is None:
                return False
            # 最后一条 attempt 必须是 focus_deadline_retry_exhausted（focus 重试
            # 耗尽），防止误重开其他 focus 超时的 needs_human。
            last = connection.execute(
                "SELECT detail FROM reply_attempts_v1 WHERE obligation_key=?"
                " ORDER BY attempt_id DESC LIMIT 1",
                (key,),
            ).fetchone()
            if last is None or last[0] != "focus_deadline_retry_exhausted":
                return False
            changed = connection.execute(
                "UPDATE reply_obligations_v1 SET status='open', last_result=?, retry_after=NULL"
                " WHERE obligation_key=? AND status='needs_human' AND last_result='focus_deadline_exhausted'"
                " AND dispatch_key=''",
                (_FOCUS_RECOVERY_PENDING, key),
            )
            return changed.rowcount == 1

    def complete(self, obligation_key: str, *, evidence: str, now=None,
                 message_key=None, dispatch_key=None) -> bool:
        """Settle only matching platform evidence, never a timeout or a generic skip."""
        if evidence not in OBLIGATION_EVIDENCE_KINDS:
            raise ValueError("obligation_evidence_unrecognized")
        if _finite_time(now) is None:
            raise ValueError("obligation_complete_time_invalid")
        where = "status IN ('open','in_flight')"
        params = []
        if message_key is not None:
            where = "status IN ('open','in_flight','needs_human') AND message_key=?"
            params.append(message_key)
        if dispatch_key:
            where += " AND (dispatch_key=? OR (status IN ('open','needs_human') AND dispatch_key=''))"
            params.append(dispatch_key)
        elif message_key is not None:
            where += " AND dispatch_key=''"
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                "UPDATE reply_obligations_v1 SET status='completed', last_result=?,"
                " retry_after=NULL, evidence=?, dispatch_key='' WHERE obligation_key=? AND " + where,
                (evidence, evidence, obligation_key, *params),
            )
            return cursor.rowcount == 1

    def resolve_confirmation(self, record: ObligationRecord, *, evidence: str, now) -> bool:
        """Apply exact durable confirmation or a verified no-send result."""
        if not record.dispatch_key or record.status not in {"in_flight", "needs_human"}:
            return False
        if evidence in {"platform_confirmed", "answer_present"}:
            return self.complete(record.obligation_key, evidence=evidence, now=now,
                                 message_key=record.message_key, dispatch_key=record.dispatch_key)
        if evidence != "verified_not_sent" or _finite_time(now) is None:
            return False
        exhausted = record.attempts >= _NEEDS_HUMAN_AFTER_FAILURES
        with self.lock, self._connect() as connection:
            changed = connection.execute(
                "UPDATE reply_obligations_v1 SET status=?, dispatch_key='',"
                " last_result=?, retry_after=? WHERE obligation_key=? AND message_key=?"
                " AND dispatch_key=? AND attempts=? AND last_attempt_at=? AND status IN ('in_flight','needs_human')",
                (OBLIGATION_STATUS_NEEDS_HUMAN if exhausted else OBLIGATION_STATUS_OPEN,
                 evidence, None if exhausted else now + self.retry_delay(record.attempts),
                 record.obligation_key, record.message_key, record.dispatch_key, record.attempts, record.last_attempt_at),
            )
            return changed.rowcount == 1

    def restore_pdd_unverified_dispatch(self, record, *, dispatch_key, receipt_created_at):
        """Repair the previous no-send conclusion when the exact submitted receipt was retained."""
        attempted = _finite_time(record.last_attempt_at)
        created = _finite_time(receipt_created_at)
        if (attempted is None or created is None or not 0 < attempted <= created
                or type(dispatch_key) is not str or len(dispatch_key) != 64
                or any(char not in "0123456789abcdef" for char in dispatch_key)):
            return False
        with self.lock, self._connect() as connection:
            changed = connection.execute("""
                UPDATE reply_obligations_v1
                SET status='in_flight', last_result='sent_unverified', retry_after=NULL, dispatch_key=?
                WHERE obligation_key=? AND platform='pinduoduo' AND signal_type='official_unreply_panel'
                  AND status=? AND status IN ('open','needs_human') AND last_result='verified_not_sent'
                  AND store_key=? AND conversation_key=? AND message_key=? AND dispatch_key=''
                  AND attempts=? AND last_attempt_at=? AND last_signal_at=?
                  AND EXISTS (
                    SELECT 1 FROM reply_attempts_v1 a
                    WHERE a.attempt_id=(SELECT max(attempt_id) FROM reply_attempts_v1
                        WHERE obligation_key=reply_obligations_v1.obligation_key)
                      AND a.at=reply_obligations_v1.last_attempt_at
                      AND a.channel='store_dispatch' AND a.result='sent_unverified'
                  )
            """, (dispatch_key, record.obligation_key, record.status, record.store_key, record.conversation_key,
                  record.message_key, record.attempts, attempted, record.last_signal_at))
            return changed.rowcount == 1

    def needs_human(self, obligation_key: str, *, reason: str, now=None,
                    message_key=None, dispatch_key=None) -> bool:
        """Escalate without losing the exact outstanding confirmation key."""
        if _finite_time(now) is None:
            raise ValueError("obligation_human_time_invalid")
        review_failed_card = (reason in _PDD_PANEL_REVIEW_REASONS
                              and message_key is not None and dispatch_key == "")
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                "UPDATE reply_obligations_v1 SET status='needs_human', last_result=?, retry_after=NULL"
                " WHERE obligation_key=? AND (status IN ('open','in_flight') OR"
                " (? AND platform='pinduoduo' AND signal_type='official_unreply_panel'"
                " AND status='needs_human' AND last_result='failed'))"
                " AND (? IS NULL OR message_key=?) AND (? IS NULL OR dispatch_key=?)",
                (_short_text(reason, 96), obligation_key, review_failed_card,
                 message_key, message_key, dispatch_key, dispatch_key),
            )
            return cursor.rowcount == 1

    def stale_needs_human(self, now, cooldown, *, after="", limit=64):
        """可自动重开的 needs_human：连续失败(failed/verified_not_sent)或发送未确认
        (delivery_unverified)且无在途发送(dispatch_key='')，距上次尝试超过冷却期。
        人工复核/面板卡复核(reason 非上述)不在此列。"""
        at = _finite_time(now)
        if at is None:
            return []
        cutoff = at - max(0.0, float(cooldown))
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM reply_obligations_v1 WHERE status='needs_human'"
                " AND dispatch_key='' AND last_result IN ('failed','verified_not_sent','delivery_unverified')"
                " AND last_attempt_at IS NOT NULL AND last_attempt_at<=?"
                " AND obligation_key>? ORDER BY obligation_key LIMIT ?",
                (cutoff, after, max(1, min(int(limit), 64))),
            ).fetchall()
        return [self._record(row) for row in rows]

    def reopen(self, obligation_key: str, *, now, reason="auto_reopen") -> bool:
        """自动恢复：needs_human → open，清空 retry_after，保留 attempts。
        仅对「连续失败(failed/verified_not_sent)或发送未确认(delivery_unverified)且无
        在途发送」生效，绝不重开带 dispatch_key 的发送确认，避免重复打扰买家。"""
        at = _finite_time(now)
        if at is None:
            return False
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                "UPDATE reply_obligations_v1 SET status='open', retry_after=NULL,"
                " last_result=? WHERE obligation_key=? AND status='needs_human'"
                " AND dispatch_key='' AND last_result IN ('failed','verified_not_sent','delivery_unverified')",
                (_short_text(reason, 96), obligation_key),
            )
            return cursor.rowcount == 1

    def retire(self, obligation_key: str, *, reason: str, now=None) -> bool:
        """会话被平台关闭/移除等：义务退役（不再重规划，也不算完成）。"""
        at = _finite_time(now)
        if at is None:
            raise ValueError("obligation_retire_time_invalid")
        if reason == "stale_session_unread":
            raise ValueError("obligation_retire_requires_platform_evidence")
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                "UPDATE reply_obligations_v1 SET"
                " status=?, last_result=?, retry_after=NULL"
                " WHERE obligation_key=? AND status IN ('open','needs_human') AND dispatch_key=''",
                (OBLIGATION_STATUS_RETIRED, _short_text(reason, 96), obligation_key),
            )
            return cursor.rowcount == 1

    def stale_session_unread(self, now, ttl, *, after="", limit=64):
        """Read aged signals for diagnosis; absence and age never prove closure."""
        at = _finite_time(now)
        if at is None:
            return []
        cutoff = at - max(0.0, float(ttl))
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM reply_obligations_v1 WHERE platform='douyin'"
                " AND signal_type='session_unread' AND status IN ('open','needs_human')"
                " AND dispatch_key='' AND last_signal_at IS NOT NULL AND last_signal_at<?"
                " AND (last_attempt_at IS NULL OR last_attempt_at<?)"
                " AND obligation_key>? ORDER BY obligation_key LIMIT ?",
                (cutoff, cutoff, after, max(1, min(int(limit), 64))),
            ).fetchall()
        return [self._record(row) for row in rows]

    def recover_age_retirements(self, *, now, limit=8):
        """Expose incorrectly age-retired obligations, without authorizing a send.

        The previous rule overwrote the original review reason. Preserve that
        uncertainty as needs_human rather than guessing it was safe to reopen.
        Exact source IDs, attempt counts and all existing attempts are retained.
        """
        at = _finite_time(now)
        if at is None:
            return 0
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT obligation_key FROM reply_obligations_v1"
                " WHERE platform='douyin' AND signal_type='session_unread'"
                " AND status='retired' AND last_result='stale_session_unread' AND dispatch_key=''"
                " AND last_signal_at<=? ORDER BY obligation_key LIMIT ?",
                (at, max(1, min(int(limit), 64))),
            ).fetchall()
            for (key,) in rows:
                connection.execute(
                    "UPDATE reply_obligations_v1 SET status='needs_human',"
                    " last_result='age_retirement_unverified', retry_after=NULL"
                    " WHERE obligation_key=? AND status='retired'"
                    " AND last_result='stale_session_unread' AND dispatch_key=''", (key,),
                )
                connection.execute(
                    "INSERT INTO reply_attempts_v1 (obligation_key,at,channel,result,detail)"
                    " VALUES (?,?,'ledger_recovery','review_required','age_retirement_unverified')",
                    (key, at),
                )
            return len(rows)

    @staticmethod
    def _has_pre_dispatch_attempts(connection, key, attempts, last_attempt_at):
        if attempts <= 0 or last_attempt_at is None:
            return False
        # The counter resets for a new source. Match only the current round
        # while retaining earlier messages and any unresolved send evidence.
        recent = connection.execute(
            "SELECT at, channel, result FROM reply_attempts_v1 WHERE obligation_key=?"
            " ORDER BY attempt_id DESC LIMIT ?", (key, attempts),
        ).fetchall()
        return (len(recent) == attempts and recent[0][0] == last_attempt_at
                and all(channel == "store_dispatch" and result in {"failed", "skipped"}
                        for _, channel, result in recent))

    def retire_pdd_panel_signal(self, record, *, observed_before):
        """Retire this exact old signal after verified complete coverage."""
        checked = _finite_time(observed_before)
        buyer = record.conversation_key
        # Older than both reads, with one panel delivery retry interval as grace.
        failed_review = record.status == OBLIGATION_STATUS_NEEDS_HUMAN and record.last_result == "failed"
        clearable = failed_review or record.status == OBLIGATION_STATUS_OPEN or (
            record.status == OBLIGATION_STATUS_NEEDS_HUMAN and record.last_result in _PDD_PANEL_REVIEW_REASONS)
        if (checked is None or record.last_signal_at >= checked - 120 or not clearable
                or not 0 < len(buyer) <= 256 or not buyer.isascii() or not buyer.isdecimal()
                or buyer.startswith("0")):
            return False
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if failed_review and (record.last_attempt_at is None or record.last_attempt_at >= checked
                    or not self._has_pre_dispatch_attempts(
                        connection, record.obligation_key, record.attempts, record.last_attempt_at)):
                return False
            result = connection.execute(
                "UPDATE reply_obligations_v1 SET status='retired', last_result='official_signal_cleared',"
                " retry_after=NULL, last_signal_at=?"
                " WHERE obligation_key=? AND platform='pinduoduo' AND signal_type='official_unreply_panel'"
                " AND status=? AND (status='open' OR last_result=?)"
                " AND dispatch_key='' AND last_signal_at=? AND message_key=? AND message_key<>''"
                " AND attempts=? AND last_attempt_at IS ?",
                (checked, record.obligation_key, record.status, record.last_result,
                 record.last_signal_at, record.message_key, record.attempts, record.last_attempt_at),
            )
            return result.rowcount == 1

    def retire_douyin_closed(self, shop_id, conversations, *, observed_before):
        """Retire stale obligations when the platform explicitly closes their conversation."""
        at = _finite_time(observed_before)
        if (at is None or not isinstance(shop_id, str) or not shop_id
                or type(conversations) not in (list, tuple) or not 1 <= len(conversations) <= 32
                or any(not isinstance(conv, str) or not 0 < len(conv) <= 256 for conv in conversations)):
            return 0
        placeholders = ",".join("?" for _ in conversations)
        scope = (
            "platform='douyin' AND store_key=? AND signal_type='session_unread'"
            " AND dispatch_key='' AND last_signal_at<?"
            " AND (last_attempt_at IS NULL OR last_attempt_at<?)"
            f" AND conversation_key IN ({placeholders})"
        )
        params = (obligation_store_key("douyin", shop_id), at, at, *conversations)
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            reviews = connection.execute(
                f"SELECT obligation_key, attempts, last_attempt_at FROM reply_obligations_v1 WHERE {scope}"
                " AND status='needs_human' AND last_result='failed' AND message_key<>'' AND attempts>0",
                params,
            ).fetchall()
            clearable = [key for key, attempts, last_attempt_at in reviews
                         if self._has_pre_dispatch_attempts(connection, key, attempts, last_attempt_at)]
            status = "status='open'"
            if clearable:
                marks = ",".join("?" for _ in clearable)
                status = f"({status} OR obligation_key IN ({marks}))"
            result = connection.execute(
                "UPDATE reply_obligations_v1 SET status='retired', last_result='platform_conversation_closed',"
                f" retry_after=NULL, last_signal_at=? WHERE {scope} AND {status}",
                (at, *params, *clearable),
            )
            return result.rowcount

    def failed_closed_douyin_reviews(self, shop_id, conversations, *, observed_before):
        """Read only the original failed reviews covered by an explicit closure."""
        if (_finite_time(observed_before) is None or not isinstance(shop_id, str) or not shop_id
                or type(conversations) not in (list, tuple) or not 1 <= len(conversations) <= 32
                or any(not isinstance(value, str) or not 0 < len(value) <= 256 for value in conversations)):
            return ()
        marks = ",".join("?" for _ in conversations)
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM reply_obligations_v1 WHERE platform='douyin' AND store_key=?"
                " AND signal_type='session_unread' AND status='needs_human' AND last_result='failed'"
                " AND dispatch_key='' AND message_key<>'' AND attempts>0 AND last_signal_at<?"
                f" AND last_attempt_at<? AND conversation_key IN ({marks}) ORDER BY obligation_key LIMIT 32",
                (obligation_store_key("douyin", shop_id), observed_before, observed_before, *conversations),
            ).fetchall()
        return tuple(self._record(row) for row in rows)

    def retire_verified_unsent_closed_review(self, record, *, observed_before):
        """Retire the exact closed-source snapshot after independent unsent proof."""
        if (type(record) is not ObligationRecord or record.platform != "douyin"
                or record.signal_type != "session_unread" or record.status != "needs_human"
                or record.last_result != "failed" or record.dispatch_key or not record.message_key
                or record.attempts <= 0 or _finite_time(observed_before) is None
                or record.last_attempt_at is None or record.last_attempt_at >= observed_before
                or record.last_signal_at >= observed_before):
            return False
        with self.lock, self._connect() as connection:
            result = connection.execute(
                "UPDATE reply_obligations_v1 SET status='retired', last_result='platform_conversation_closed',"
                " retry_after=NULL, last_signal_at=? WHERE obligation_key=? AND platform='douyin'"
                " AND signal_type='session_unread' AND status='needs_human' AND last_result='failed'"
                " AND dispatch_key='' AND store_key=? AND conversation_key=? AND message_key=?"
                " AND attempts=? AND last_attempt_at=? AND last_signal_at=?",
                (observed_before, record.obligation_key, record.store_key, record.conversation_key,
                 record.message_key, record.attempts, record.last_attempt_at, record.last_signal_at),
            )
            return result.rowcount == 1

    def recent_attempts(self, obligation_key: str, limit: int = 20) -> List[dict]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT attempt_id, at, channel, copy_kind, copy_fingerprint,"
                " result, detail FROM reply_attempts_v1"
                " WHERE obligation_key=? ORDER BY attempt_id DESC LIMIT ?",
                (obligation_key, max(1, int(limit))),
            ).fetchall()
        return [
            {
                "attempt_id": row[0],
                "at": row[1],
                "channel": row[2],
                "copy_kind": row[3],
                "copy_fingerprint": row[4],
                "result": row[5],
                "detail": row[6],
            }
            for row in rows
        ]

    def has_recent_fingerprint(self, obligation_key: str, fingerprint: str,
                               within_seconds: float, now) -> bool:
        """文案指纹去重：同义务近期已发过同样文案 → 护栏拒绝再发。"""
        at = _finite_time(now)
        if at is None or not fingerprint:
            return False
        with self.lock, self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM reply_attempts_v1 WHERE obligation_key=?"
                " AND copy_fingerprint=? AND at>=? LIMIT 1",
                (obligation_key, fingerprint, at - float(within_seconds)),
            ).fetchone()
        return row is not None

    # ------------------------------------------------------------------

    @staticmethod
    def _record(row) -> ObligationRecord:
        return ObligationRecord(
            obligation_key=row[0],
            platform=row[1],
            store_key=row[2],
            conversation_key=row[3],
            signal_type=row[4],
            status=row[5],
            message_key=row[6],
            evidence=row[7],
            first_seen_at=row[8],
            last_signal_at=row[9],
            attempts=row[10],
            last_attempt_at=row[11],
            last_result=row[12],
            retry_after=row[13],
            dispatch_key=row[14],
        )
