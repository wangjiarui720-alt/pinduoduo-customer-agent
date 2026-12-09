"""Injectable automatic-reply coordinator for an already verified reception page.

The owning/UI thread supplies snapshots and reserves/completes sends. A worker
may await ``prepare(job)``: it only calls the injected reply engine (or text
generator plus JEV), never Qt, a browser, an old background service or Titan.
The UI adapter must revalidate the reservation and its exact snapshot inside
its own final page transaction, then report the asynchronous send callback.
No adapter invocation, DOM observation or platform authentication lives here.
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from contextlib import contextmanager
from pathlib import Path
from typing import Mapping

from utils.logger_loguru import get_logger


DEFAULT_LEDGER_PATH = Path(__file__).resolve().parents[1] / "runtime" / "reception_auto_reply.sqlite3"
_ENGINE_REASONS = {"ready", "empty_source", "invalid_context", "llm_unavailable", "empty_candidate",
                   "knowledge_unavailable", "identity_unverified", "jev_unavailable", "jev_error", "jev_rejected",
                   "ai_disabled", "auto_reply_disabled", "strategy_unavailable", "policy_rejected", "shop_settings_unavailable",
                   "unverified_action_claim", "image_reference_unverified", "image_download_failed",
                   "image_recognition_unavailable", "risk_handoff", "human_handoff", "repeat_answer_unavailable"}
# 这些 reason 表示商家配置/策略/安全门禁决定"本轮不发送"，兜底也不应代答：
#   human_handoff          = 商家规则明确转人工
#   auto_reply_disabled    = 商家关闭了自动回复
#   ai_disabled            = 商家关闭了 AI 生成且没有命中的固定回复规则
#   strategy_unavailable   = 策略层无法给出可用固定回复（规则冲突/解析异常）
#   policy_rejected        = 当前回复范围禁止自动发送
#   unverified_action_claim= 候选声称已执行未核实的平台操作
# 以上用固定兜底文案代答都等于绕过商家配置/安全门禁，因此 fail-closed：
# 状态 SKIPPED（无候选）或 DRAFT_REVIEW（候选保留人工核对），绝不自动发送。
# 只有真正的技术性失败（llm_unavailable / empty_candidate 等）才兜底先回复。
_NO_FALLBACK_REASONS = {"human_handoff", "auto_reply_disabled", "ai_disabled", "strategy_unavailable",
                        "policy_rejected", "unverified_action_claim", "repeat_answer_unavailable"}
# 技术性失败导致的兜底（身份未核验/知识库挂/LLM 连接失败）才有「二次复核」
# 重试价值：环境恢复后可能能正常回答。DeepSeek「不理解」（empty_candidate）
# 属于问题本身难，重试无意义，直接交人工。
_RETRYABLE_FALLBACK_REASONS = {"llm_unavailable", "identity_unverified", "knowledge_unavailable"}
_FALLBACK_RETRY_DELAY_SECONDS = 60.0
# pending ticket 复活 CANCELLED 的行龄上限：调度器的 pending 证据是实时
# 证明，只对近期作废的决定有追溯力（事件过期/调度作废都发生在当次扫描
# 附近）；超过窗口的 CANCELLED 视为来源不明，与 ownerless legacy 行同等
# 拒绝（claim Owned 原始规格）。
_PENDING_CANCELLED_MAX_AGE_SECONDS = 86400

# 2026-11-25 提醒驱动闭环：同一买家消息在「发送成功后平台提醒仍在」场景下
# 的回访重发上限。每次重发都要求 pending ticket 的实时三重证据（尾部仍是
# 买家消息=回复未生效），重新理解生成而非机械重发；耗尽后停止自动重发，
# 由扫描 watchdog 观察路径接管（转人工可见）。
_REMINDER_RECHECK_MAX = max(0, int(os.environ.get("VUTIDE_REMINDER_RECHECK_MAX", "3") or 3))


@dataclass(frozen=True)
class ReceptionSnapshot:
    platform: str
    session_id: str
    shop_id: str
    operator_id: str
    customer_uid: str
    conversation_id: str
    message_id: str
    source_text: str
    page_epoch: str | int
    observed_at: float
    identity_verified: bool = False
    direction: str = ""
    is_latest: bool = False
    is_unreplied: bool = False
    page_ready: bool = False
    observation_complete: bool = False
    draft_text: str = ""
    manual: bool = False
    platform_label: str = ""
    shop_name: str = ""
    goods_id: str = ""
    history: tuple = ()
    knowledge_context: str = ""
    policy_context: str = ""
    ai_enabled: bool = True
    auto_reply_enabled: bool = True
    sender_is_automated: bool = False
    suppress_auto_reply: bool = False
    baseline_complete: bool = True
    # Target observations come from a separately verified, trusted reader. A
    # loaded-cache first sighting is not such a proof or a new-message event.
    route_mode: str = "selected"
    target_proof: bool = False
    baseline_message_ids: tuple = ()
    # Only a scheduler-owned official pending ticket may grant this target
    # admission; it is not a new-delivery or message-age assertion.
    pending_reply_authorized: bool = False
    # Keep the original platform placeholder and ID for freshness/deduplication.
    # Recognition text is supplied separately to the reply engine.
    source_kind: str = "text"
    image_url: str = field(default="", repr=False)
    # 候选类型："" 普通回复 / "card" 系统卡尾收尾（走收尾语而非 AI 生成）。
    kind: str = ""
    repeat_answer_notice_id: str = ""


@dataclass(frozen=True)
class AutoReplyJob:
    job_id: str
    snapshot: ReceptionSnapshot
    created_at: float
    generation: int
    message_key: str = field(repr=False)
    target_generation: int = 0
    # Read-only hints for the reply engine. A timeout-fallback job carries the
    # shop's own sentence here; the engine still applies every hard gate.
    metadata: Mapping | None = None


@dataclass(frozen=True)
class PreparedReply:
    job: AutoReplyJob
    candidate_text: str
    status: str
    jev_available: bool = False
    may_auto_send: bool = False
    reason: str = "jev_unavailable"
    verdict_summary: str = ""
    risk_review: bool = False
    note: str = ""
    compensation: object = None
    followup_reason: str = ""
    retry_after: float = 0.0


@dataclass(frozen=True)
class SendReservation:
    reservation_id: str
    job: AutoReplyJob
    candidate_text: str
    created_at: float
    expires_at: float
    risk_review: bool = False
    note: str = ""
    compensation: object = None
    followup_reason: str = ""
    retry_after: float = 0.0


@dataclass(frozen=True)
class SendAdapterResult:
    status: str = "SENT_UNVERIFIED"
    reservation_id: str = ""
    platform_confirmed: bool = False
    outgoing_message_id: str = ""
    side_effect_started: bool | None = None


@dataclass(frozen=True)
class ReplyOutcome:
    status: str
    reason: str
    job_id: str = ""
    candidate_text: str = ""


@dataclass
class _SessionState:
    enabled: bool = False
    manual: bool = False
    generation: int = 0
    context: tuple | None = None
    # 上次「完整」快照的页面上下文。用于同会话判定：incomplete 快照无法确定
    # 页面状态，若用它推进同会话判定，会把「会话切换回来（先 incomplete 后
    # complete）」误判成「同会话重启用」而误复活历史消息。见 observe 分支。
    last_complete_context: tuple | None = None
    baseline_needed: bool = True
    target_epoch_generation: int = 0
    target_scope: tuple | None = None


@dataclass
class _TargetState:
    generation: int = 0
    baseline_needed: bool = True


def _identity(snapshot):
    return snapshot.platform, snapshot.session_id, snapshot.shop_id, snapshot.operator_id


def _page_context(snapshot):
    # Polling observes only the conversation currently opened in the owned page.
    # Entering another conversation can expose old messages without a page load.
    return (*_identity(snapshot), snapshot.page_epoch,
            snapshot.customer_uid, snapshot.conversation_id)


def _source(snapshot):
    return snapshot.customer_uid, snapshot.conversation_id, snapshot.message_id, snapshot.source_text


def _target_key(snapshot):
    return (*_identity(snapshot), snapshot.page_epoch,
            snapshot.customer_uid, snapshot.conversation_id)


def _target_id(value):
    if not (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and value.lower() not in {"0", "-1", "none", "null", "undefined", "unknown"}
            and not any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return False
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError:
        return False
    return True


def _message_key(snapshot, *, message_id=None):
    # The page/session can be reopened. Official message identity, rather than
    # the browser UUID or the text, keeps deduplication valid across restarts.
    identity = (snapshot.platform, snapshot.shop_id, snapshot.customer_uid,
                snapshot.conversation_id, snapshot.message_id if message_id is None else message_id)
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


# 收尾语：系统卡尾（card_replies）与客服尾（agent_tails）会话本身无需再回复，
# 但飞鸽把它们计入「超时未回复」考核。发一条玫瑰花表情让客服成为会话最后一条
# 即可。emoji 属纯文本，走抖店 sendText 通道可直接发送。
CARD_SIGNOFF = "🌹"

# AI 失败/不放行时的默认确认语：区别于收尾语，需要明确的「收到」语义，
# 让买家知道消息已被接收、正在处理，而非一个表情。
DEFAULT_FALLBACK_REPLY = "好的，收到～"


def _load_timing(platform, shop_id):
    from core.reception_reply_timing import cached_timing
    return cached_timing(platform, shop_id)


def _store_key(platform, shop_id):
    # 2026-11-18 快语/微信小店接入：台账 store_key 平台白名单扩展（此前
    # 仅 douyin/pinduoduo，新平台店铺触发 store_enable_guard 时抛
    # ValueError 被吞成 STORE_GUARD_UNAVAILABLE，AI 开关回弹）。
    # 2026-11-20 小红书接入骨架：同批纳入（reader 落地前不会走到这里）。
    if platform not in {"douyin", "pinduoduo", "kuaishou", "weixin_store", "xiaohongshu"} or not _target_id(shop_id):
        raise ValueError("store_guard_identity_invalid")
    return hashlib.sha256(json.dumps((platform, shop_id), ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


class _Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._pilot_capability = object()
        with self._connect() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS reception_messages (message_key TEXT PRIMARY KEY, status TEXT NOT NULL, updated_at REAL NOT NULL)")
            # Separate random job ownership from the existing three-column
            # ledger. No customer, message, credential or reply is stored.
            connection.execute("CREATE TABLE IF NOT EXISTS reception_message_owners_v1 (message_key TEXT PRIMARY KEY, owner TEXT NOT NULL)")
            connection.execute("CREATE TABLE IF NOT EXISTS reception_local_unsent_retry_v1 (message_key TEXT PRIMARY KEY, state TEXT NOT NULL)")
            connection.execute("CREATE TABLE IF NOT EXISTS reception_store_unverified_v1 (store_key TEXT PRIMARY KEY, message_key TEXT NOT NULL UNIQUE, owner TEXT NOT NULL, reservation_id TEXT NOT NULL UNIQUE)")
            connection.execute("""CREATE TABLE IF NOT EXISTS reception_pdd_delivery_holds_v1 (
                store_key TEXT NOT NULL, message_key TEXT PRIMARY KEY, owner TEXT NOT NULL,
                reservation_id TEXT NOT NULL UNIQUE)""")
            connection.execute("""CREATE VIEW IF NOT EXISTS reception_unverified_guards_v1 AS
                SELECT store_key,message_key,owner,reservation_id FROM reception_store_unverified_v1
                UNION ALL
                SELECT store_key,message_key,owner,reservation_id FROM reception_pdd_delivery_holds_v1""")
            # Only transitions proven by a new-version owned job write this
            # separate marker. A legacy status alone never proves no send.
            connection.execute("CREATE TABLE IF NOT EXISTS reception_unsent_origin_v1 (message_key TEXT PRIMARY KEY, status TEXT NOT NULL, origin TEXT NOT NULL)")
            # TTL 结算审计（纯追加，只读消费方使用）：刻意**不**写
            # reception_unsent_origin_v1——origin 是 reclaim_cancelled_target
            # 的重发栅栏，而 TTL 结算的发送恰是"可能已送达"的不确定场景，
            # 一旦带 origin 就能被重新认领，打开重复发送漏洞。
            connection.execute("CREATE TABLE IF NOT EXISTS reception_settlement_audit_v1 (message_key TEXT PRIMARY KEY, settled_at REAL NOT NULL, ttl_seconds REAL NOT NULL, status_before TEXT NOT NULL)")
            # When an eligible buyer message was first seen, and whether the
            # optional shop timeout fallback was already spent on it. No text,
            # identity or reply is stored; the key is the existing digest.
            connection.execute("CREATE TABLE IF NOT EXISTS reception_reply_timing_v1 (message_key TEXT PRIMARY KEY, first_seen_at REAL NOT NULL, fallback_done INTEGER NOT NULL DEFAULT 0)")
            connection.execute("CREATE TABLE IF NOT EXISTS reception_reply_wall_timing_v1"
                               " (message_key TEXT PRIMARY KEY, first_seen_at REAL NOT NULL)")
            # 2026-11-25 提醒驱动闭环（用户权威标准）：发送成功≠完成——平台
            # 待回复提醒（页内信号=扫描器「最后业务消息是买家」候选仍在）消失
            # 才算完成。本表登记每次成功发送的回访预算：pending ticket 三重
            # 实时证据（官方待回复授权+新鲜聚焦+扫描器尾买家判定）证明回复
            # 未生效时，允许有界复活重发（重新理解生成，非机械重发）。持久化
            # 防重启绕过上限；上限由 _REMINDER_RECHECK_MAX 控制，耗尽后转人工
            # 观察路径。
            connection.execute("CREATE TABLE IF NOT EXISTS reception_reminder_recheck_v1 (message_key TEXT PRIMARY KEY, attempts INTEGER NOT NULL, updated_at REAL NOT NULL)")

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def note_first_seen(self, key, now):
        """Record when an eligible buyer message was first observed, once."""
        if not isinstance(now, (int, float)) or not math.isfinite(now):
            return
        observed_at = time.time()
        with self.lock, self._connect() as connection:
            inserted = connection.execute("INSERT OR IGNORE INTO reception_reply_timing_v1"
                                          " (message_key, first_seen_at, fallback_done) VALUES (?, ?, 0)",
                                          (key, float(now)))
            # Old rows have only a monotonic timestamp. A replay cannot
            # recover the wall-clock time at which they were first seen.
            if inserted.rowcount == 1:
                connection.execute("INSERT INTO reception_reply_wall_timing_v1"
                                   " (message_key, first_seen_at) VALUES (?, ?)", (key, observed_at))

    def timing_state(self, key):
        with self.lock, self._connect() as connection:
            row = connection.execute("SELECT first_seen_at, fallback_done"
                                     " FROM reception_reply_timing_v1 WHERE message_key=?", (key,)).fetchone()
        if row is None:
            return None, False
        return row[0], row[1] == 1

    def mark_fallback_used(self, key):
        """Spend the one allowed timeout fallback. Returns False if already spent."""
        with self.lock, self._connect() as connection:
            cursor = connection.execute("UPDATE reception_reply_timing_v1 SET fallback_done=1"
                                        " WHERE message_key=? AND fallback_done=0", (key,))
            return cursor.rowcount == 1

    @staticmethod
    def _has_single_retry_marker(connection, key):
        # The feature is not installed or enabled by the application. If a
        # future version installs its table, every legacy generation entry
        # must respect all of its markers, even when that feature is disabled
        # on a later restart. Unknown/corrupt marker states fail closed too.
        installed = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                       ("douyin_single_retry_v1",)).fetchone()
        return bool(installed and connection.execute(
            "SELECT 1 FROM douyin_single_retry_v1 WHERE message_key=? LIMIT 1", (key,)).fetchone())

    @staticmethod
    def _has_owner(connection, key):
        return connection.execute("SELECT 1 FROM reception_message_owners_v1 WHERE message_key=?", (key,)).fetchone() is not None

    @staticmethod
    def _local_retry_state(connection, key):
        return connection.execute("SELECT state FROM reception_local_unsent_retry_v1 WHERE message_key=?", (key,)).fetchone()

    @staticmethod
    def _unsent_origin_for_status(connection, key, status):
        row = connection.execute("SELECT status,origin FROM reception_unsent_origin_v1 WHERE message_key=?", (key,)).fetchone()
        allowed = {"OWNED_PRE_SEND": {"CANCELLED", "DRAFT_REVIEW", "ERROR", "SKIPPED"},
                   "OWNED_RECOVERY": {"DRAFT_REVIEW"}, "OWNED_NOT_SENT": {"CANCELLED"}}
        return row[1] if row and row[0] == status and status in allowed.get(row[1], ()) else None

    @staticmethod
    def _write_unsent_origin(connection, key, status, origin):
        connection.execute("INSERT OR REPLACE INTO reception_unsent_origin_v1 VALUES (?,?,?)", (key, status, origin))

    def claim_owned(self, key, owner, *, pending=False, cancelled_target=False, fresh_only=False,
                    revive_unreplied=False, retry_verified_not_sent=False):
        """Claim and fence one generation in a single transaction.

        A newer process may recover a pre-send generation, but the displaced
        worker can no longer advance it. A version without this fence must not
        run concurrently with this version against the same ledger.
        """
        if not isinstance(owner, str) or len(owner) != 32 or any(c not in '0123456789abcdef' for c in owner):
            return False
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if (self._has_single_retry_marker(connection, key)
                    or connection.execute("SELECT 1 FROM reception_settlement_audit_v1 WHERE message_key=?",
                                          (key,)).fetchone()):
                return False
            if self._has_owner(connection, key):
                # 2026-11-19 孤儿 owner 泄漏修复：owner fence 只为防「被置换的
                # 旧 worker 推进未决代」。消息已终态（非 GENERATING/PREPARED/
                # SENT_UNVERIFIED）时 owner 已无意义——transition_owned 的
                # release 在带守卫行等条件下会跳过删除，遗留 owner 把后续
                # claim 永久拦成 duplicate（实测 149 行孤儿把积压会话全部
                # 锁死）。终态行的重复发送防护由下方 allowed 状态集合承担，
                # 这里安全清除后继续正常判定。
                status_row = connection.execute("SELECT status FROM reception_messages WHERE message_key=?", (key,)).fetchone()
                if status_row is not None and status_row[0] in {"GENERATING", "PREPARED", "SENT_UNVERIFIED"}:
                    return False
                connection.execute("DELETE FROM reception_message_owners_v1 WHERE message_key=?", (key,))
            retry = self._local_retry_state(connection, key)
            if retry is not None and (retry != ("AVAILABLE",) or not pending):
                return False
            row = connection.execute("SELECT status, updated_at FROM reception_messages WHERE message_key=?", (key,)).fetchone()
            if fresh_only is True and row is not None:
                return False
            if row is None:
                if retry is not None:
                    return False
                connection.execute("INSERT INTO reception_messages VALUES (?, 'GENERATING', ?)", (key, time.time()))
            else:
                if retry is not None and row[0] != 'DRAFT_REVIEW':
                    return False
                allowed = {'SKIPPED', 'ERROR', 'DRAFT_REVIEW', 'PREPARED'}
                if pending:
                    allowed.add('BASELINE')
                # 2026-11-19 历史未回复消息修复：实时未回复的最新买家消息
                # （is_latest + is_unreplied）即便此前被登记为页面基线（店铺
                # 停用/页面变化期间买家发来、从未被回复）也可复活。这是
                # selected 模式观察的实时证据，不是 target 官方 ticket；它与
                # pending 的官方待回复授权并列，但语义是「此刻确未回复」。
                if revive_unreplied:
                    allowed.add('BASELINE')
                origin = self._unsent_origin_for_status(connection, key, row[0])
                fresh_cancelled = (pending and row[0] == 'CANCELLED' and origin is None
                                   and isinstance(row[1], (int, float))
                                   and time.time() - row[1] <= _PENDING_CANCELLED_MAX_AGE_SECONDS)
                verified_cancelled = (pending and retry_verified_not_sent is True
                                      and origin in ('OWNED_NOT_SENT', 'OWNED_PRE_SEND'))
                if cancelled_target or fresh_cancelled or verified_cancelled:
                    allowed.add('CANCELLED')
                if row[0] not in allowed:
                    return False
                if row[0] != 'BASELINE' and not fresh_cancelled and retry is None and origin is None:
                    return False
                changed = connection.execute("UPDATE reception_messages SET status='GENERATING', updated_at=? WHERE message_key=? AND status=?", (time.time(), key, row[0]))
                if changed.rowcount != 1:
                    return False
            if retry is not None:
                consumed = connection.execute("UPDATE reception_local_unsent_retry_v1 SET state='CONSUMED' WHERE message_key=? AND state='AVAILABLE'", (key,))
                if consumed.rowcount != 1:
                    raise sqlite3.IntegrityError("local_retry_atomicity_failed")
            connection.execute("DELETE FROM reception_unsent_origin_v1 WHERE message_key=?", (key,))
            connection.execute("INSERT INTO reception_message_owners_v1 VALUES (?, ?)", (key, owner))
            return True

    def cleanup_owned_before_send(self, key, owner, *, expected, pending_retry):
        """Release only our unsent generation; at most one fresh Douyin recheck.

        A Douyin retry is eligible only from the pending scanner with a new
        account/target/latest proof. Existing unknown or unowned rows cannot
        create a permit. Any preexisting permit means the budget is exhausted.
        """
        if not expected:
            return False
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            owned = connection.execute("SELECT owner FROM reception_message_owners_v1 WHERE message_key=?", (key,)).fetchone()
            row = connection.execute("SELECT status FROM reception_messages WHERE message_key=?", (key,)).fetchone()
            if (owned != (owner,) or row is None or row[0] not in expected
                    or row[0] not in {"GENERATING", "PREPARED"}
                    or connection.execute("SELECT 1 FROM reception_unverified_guards_v1 WHERE message_key=?", (key,)).fetchone()):
                return False
            marker = self._local_retry_state(connection, key)
            eligible = pending_retry is True and marker is None and not self._has_single_retry_marker(connection, key)
            status = "DRAFT_REVIEW" if eligible else "CANCELLED"
            changed = connection.execute("UPDATE reception_messages SET status=?, updated_at=? WHERE message_key=? AND status=?",
                                         (status, time.time(), key, row[0]))
            if changed.rowcount != 1:
                return False
            if eligible:
                connection.execute("INSERT INTO reception_local_unsent_retry_v1 VALUES (?, 'AVAILABLE')", (key,))
            else:
                self._write_unsent_origin(connection, key, status, "OWNED_PRE_SEND")
            connection.execute("DELETE FROM reception_message_owners_v1 WHERE message_key=? AND owner=?", (key, owner))
            return True

    def transition_owned(self, key, owner, status, *, expected, release=False):
        """Atomically advance only this job's current ledger generation."""
        if not expected:
            return False
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            owned = connection.execute("SELECT owner FROM reception_message_owners_v1 WHERE message_key=?", (key,)).fetchone()
            if owned != (owner,):
                return False
            previous = connection.execute("SELECT status FROM reception_messages WHERE message_key=?", (key,)).fetchone()
            marks = ','.join('?' for _ in expected)
            changed = connection.execute("UPDATE reception_messages SET status=?, updated_at=? WHERE message_key=? AND status IN (" + marks + ")", (status, time.time(), key, *expected))
            if changed.rowcount != 1:
                return False
            if release:
                if (previous and previous[0] in {"GENERATING", "PREPARED"}
                        and status in {"CANCELLED", "DRAFT_REVIEW", "ERROR", "SKIPPED"}
                        and not connection.execute("SELECT 1 FROM reception_unverified_guards_v1 WHERE message_key=?", (key,)).fetchone()):
                    self._write_unsent_origin(connection, key, status, "OWNED_PRE_SEND")
                connection.execute("DELETE FROM reception_message_owners_v1 WHERE message_key=? AND owner=?", (key, owner))
            return True

    @staticmethod
    def _legacy_unverified_present(connection, *, allow_valid_legacy_orphans=False, allowed_orphans=None):
        # A three-column legacy message cannot be associated with any store.
        # Block *all* stores until every unknown row has a valid new guard and
        # matching owner or is independently reconciled by existing receipts.
        # Trial can waive only an intact old message hash with neither owner
        # nor guard. Any partial or malformed binding is still a hard block.
        invalid_owner = connection.execute("""
            SELECT 1 FROM reception_message_owners_v1 o
            LEFT JOIN reception_messages m ON m.message_key=o.message_key
            WHERE m.message_key IS NULL OR typeof(o.message_key) != 'text'
              OR length(o.message_key) != 64 OR o.message_key GLOB '*[^0-9a-f]*'
              OR typeof(o.owner) != 'text' OR length(o.owner) != 32 OR o.owner GLOB '*[^0-9a-f]*'
            LIMIT 1
        """).fetchone() is not None
        if allow_valid_legacy_orphans and invalid_owner:
            return True
        orphan_message = connection.execute("""
            SELECT 1 FROM reception_messages m
            LEFT JOIN reception_unverified_guards_v1 g ON g.message_key=m.message_key
            LEFT JOIN reception_message_owners_v1 o ON o.message_key=m.message_key
            WHERE m.status='SENT_UNVERIFIED' AND (
                (g.message_key IS NULL AND (o.owner IS NOT NULL OR ? = 0
                  OR typeof(m.message_key) != 'text' OR length(m.message_key) != 64 OR m.message_key GLOB '*[^0-9a-f]*'))
                OR (g.message_key IS NOT NULL AND (o.owner IS NULL OR g.owner IS NULL OR g.owner != o.owner
                OR typeof(g.store_key) != 'text' OR length(g.store_key) != 64 OR g.store_key GLOB '*[^0-9a-f]*'
                OR typeof(g.owner) != 'text' OR length(g.owner) != 32 OR g.owner GLOB '*[^0-9a-f]*'
                OR typeof(g.reservation_id) != 'text' OR length(g.reservation_id) != 32 OR g.reservation_id GLOB '*[^0-9a-f]*')))
            LIMIT 1
        """, (int(allow_valid_legacy_orphans),)).fetchone() is not None
        if orphan_message:
            return True
        if allow_valid_legacy_orphans:
            # A permit covers only old orphan hashes captured at explicit
            # opt-in. A newly orphaned send must never become a waived old row.
            if type(allowed_orphans) is not frozenset:
                return True
            rows = connection.execute("""
                SELECT m.message_key FROM reception_messages m
                LEFT JOIN reception_unverified_guards_v1 g ON g.message_key=m.message_key
                LEFT JOIN reception_message_owners_v1 o ON o.message_key=m.message_key
                WHERE m.status='SENT_UNVERIFIED' AND g.message_key IS NULL AND o.message_key IS NULL
                LIMIT 4097
            """).fetchall()
            if len(rows) > 4096 or any(row[0] not in allowed_orphans for row in rows):
                return True
        # Also reject corrupted guard rows in the reverse direction; otherwise
        # a guard detached from its ledger row would silently disappear from
        # queries for every other store.
        inconsistent = connection.execute("""
            SELECT 1 FROM reception_unverified_guards_v1 g
            LEFT JOIN reception_messages m ON m.message_key=g.message_key
            LEFT JOIN reception_message_owners_v1 o ON o.message_key=g.message_key
            WHERE m.message_key IS NULL OR m.status IS NULL OR m.status != 'SENT_UNVERIFIED'
                OR o.owner IS NULL OR g.owner IS NULL OR o.owner != g.owner
                OR typeof(g.store_key) != 'text' OR length(g.store_key) != 64 OR g.store_key GLOB '*[^0-9a-f]*'
                OR typeof(g.message_key) != 'text' OR length(g.message_key) != 64 OR g.message_key GLOB '*[^0-9a-f]*'
                OR typeof(g.owner) != 'text' OR length(g.owner) != 32 OR g.owner GLOB '*[^0-9a-f]*'
                OR typeof(g.reservation_id) != 'text' OR length(g.reservation_id) != 32 OR g.reservation_id GLOB '*[^0-9a-f]*'
            LIMIT 1
        """).fetchone() is not None
        if inconsistent:
            return True
        # An isolated record is usable only while its complete receipt still
        # proves which buyer it protects. An inconsistent scope blocks sends.
        try:
            from core.reception_receipts import isolated_pdd_buyers
            isolated_pdd_buyers(connection)
        except (ValueError, TypeError, KeyError, IndexError, RuntimeError, sqlite3.Error):
            return True
        return False

    def legacy_unverified_present(self):
        with self.lock, self._connect() as connection:
            return self._legacy_unverified_present(connection)

    def pilot_legacy_snapshot(self):
        """Capture only intact legacy orphans before issuing a pilot permit."""
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN")
            # Validate corruption independently before accepting any waiver.
            rows = connection.execute("""
                SELECT m.message_key FROM reception_messages m
                LEFT JOIN reception_unverified_guards_v1 g ON g.message_key=m.message_key
                LEFT JOIN reception_message_owners_v1 o ON o.message_key=m.message_key
                WHERE m.status='SENT_UNVERIFIED' AND g.message_key IS NULL AND o.message_key IS NULL
                LIMIT 4097
            """).fetchall()
            if len(rows) > 4096:
                raise sqlite3.IntegrityError("pilot_legacy_limit")
            keys = frozenset(row[0] for row in rows)
            if self._legacy_unverified_present(connection, allow_valid_legacy_orphans=True, allowed_orphans=keys):
                raise sqlite3.IntegrityError("pilot_legacy_corrupt")
            return keys

    def store_guarded(self, platform, shop_id, *, _pilot_capability=None, _pilot_allowed_keys=None):
        """Check this store and conservatively block any unmapped unknown."""
        store_key = _store_key(platform, shop_id)
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN")
            pilot = platform == "douyin" and _pilot_capability is self._pilot_capability
            if self._legacy_unverified_present(connection, allow_valid_legacy_orphans=pilot,
                                               allowed_orphans=_pilot_allowed_keys):
                return True
            return connection.execute("SELECT 1 FROM reception_store_unverified_v1 WHERE store_key=?", (store_key,)).fetchone() is not None

    @staticmethod
    def _pdd_buyer_delivery_held(connection, store_key, buyer_id, conversation_id, *, source_message_id=None):
        from core.reception_receipts import isolated_pdd_buyers
        target_verified = _target_id(buyer_id) and _target_id(conversation_id) and buyer_id == conversation_id
        holds = isolated_pdd_buyers(connection, source_message_id=source_message_id if target_verified else None)
        if not any(key == store_key for key, _ in holds):
            return False
        return not target_verified or (store_key, buyer_id) in holds

    def pdd_buyer_delivery_held(self, shop_id, buyer_id, conversation_id, *, source_message_id=None):
        with self.lock, self._connect() as connection:
            return self._pdd_buyer_delivery_held(connection, _store_key("pinduoduo", shop_id),
                                                buyer_id, conversation_id, source_message_id=source_message_id)

    @staticmethod
    def _douyin_buyer_delivery_held(connection, shop_id, buyer_id, conversation_id, *, source_message_id=None):
        from core.reception_douyin_attempts import isolated_douyin_buyers
        if not _target_id(buyer_id) or not _target_id(conversation_id):
            source_message_id = None
        buyers = isolated_douyin_buyers(connection, shop_id, conversation_id=conversation_id,
                                       source_message_id=source_message_id)
        return bool(buyers and (not _target_id(buyer_id) or not _target_id(conversation_id) or buyer_id in buyers))

    def verified_later_buyer_source(self, scope, message, previous, new_dispatch_key):
        """Read one consistent snapshot of the original unresolved send and the new source's boundary."""
        platform = scope.platform
        source = message.message_id
        expected = (platform, scope.shop_id, scope.operator_id, message.buyer_id,
                    message.conversation_id, previous.message_key)
        if (platform not in {"pinduoduo", "douyin"} or source == previous.message_key
                or not all(_target_id(value) for value in (*expected, source))):
            return False
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN")
            store = _store_key(platform, scope.shop_id)
            if connection.execute("SELECT 1 FROM reception_store_unverified_v1 WHERE store_key=?", (store,)).fetchone():
                return False
            new_state = connection.execute("SELECT status FROM reception_messages WHERE message_key=?",
                                           (new_dispatch_key,)).fetchone()
            if new_state and new_state[0] != "BASELINE":
                return False
            if platform == "pinduoduo":
                if message.buyer_id != message.conversation_id:
                    return False
                contexts = connection.execute(
                    "SELECT r.context_json FROM reception_pdd_delivery_holds_v1 h JOIN reception_receipts_v1 r "
                    "ON r.message_key=h.message_key AND r.reservation_id=h.reservation_id "
                    "WHERE h.message_key=? AND h.store_key=? AND r.state='SUBMITTED'",
                    (previous.dispatch_key, store)).fetchall()
                held = self._pdd_buyer_delivery_held
                owner = store
            else:
                from core.reception_douyin_attempts import _AGED_ROWS
                contexts = [(row[2],) for row in connection.execute(
                    _AGED_ROWS + " AND a.message_key=? LIMIT 65", (previous.dispatch_key,))]
                held = self._douyin_buyer_delivery_held
                owner = scope.shop_id
            if not contexts or len(contexts) > 64:
                return False
            fields = ("platform", "shop_id", "operator_id", "customer_id", "conversation_id", "source_message_id")
            for raw, in contexts:
                data = json.loads(raw)
                if not isinstance(data, dict) or tuple(data.get(k) for k in fields) != expected:
                    return False
            # The native guard validates each receipt. For PDD it needs a later
            # completed exchange. For Douyin it checks the entire recorded send baseline.
            target = (connection, owner, message.buyer_id, message.conversation_id)
            return held(*target, source_message_id=previous.message_key) and not held(*target, source_message_id=source)

    def buyer_delivery_held(self, platform, shop_id, buyer_id, conversation_id, *, source_message_id=None):
        if platform == "pinduoduo":
            return self.pdd_buyer_delivery_held(shop_id, buyer_id, conversation_id, source_message_id=source_message_id)
        if platform == "douyin":
            with self.lock, self._connect() as connection:
                return self._douyin_buyer_delivery_held(connection, shop_id, buyer_id, conversation_id,
                                                       source_message_id=source_message_id)
        return False

    def reserve_owned_store(self, key, owner, reservation_id, platform, shop_id, *, buyer_id=None, conversation_id=None,
                            source_message_id=None, _pilot_capability=None, _pilot_allowed_keys=None):
        """Atomically fence the job and reserve one send per stable store."""
        store_key = _store_key(platform, shop_id)
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            owned = connection.execute("SELECT owner FROM reception_message_owners_v1 WHERE message_key=?", (key,)).fetchone()
            if owned != (owner,):
                return "NOT_OWNER"
            current = connection.execute("SELECT status FROM reception_messages WHERE message_key=?", (key,)).fetchone()
            if current != ("PREPARED",):
                return "NOT_OWNER"
            pilot = platform == "douyin" and _pilot_capability is self._pilot_capability
            if self._legacy_unverified_present(connection, allow_valid_legacy_orphans=pilot,
                                               allowed_orphans=_pilot_allowed_keys):
                return "LEGACY_UNVERIFIED"
            if connection.execute("SELECT 1 FROM reception_store_unverified_v1 WHERE store_key=?", (store_key,)).fetchone():
                return "STORE_BLOCKED"
            if platform == "pinduoduo":
                if source_message_id is not None:
                    from core.reception_receipts import receipt_message_key
                    try:
                        expected_key = receipt_message_key(platform=platform, shop_id=shop_id, customer_id=buyer_id,
                            conversation_id=conversation_id, source_message_id=source_message_id)
                    except ValueError:
                        expected_key = None
                    if expected_key != key:
                        source_message_id = None
                if self._pdd_buyer_delivery_held(connection, store_key, buyer_id, conversation_id,
                                                source_message_id=source_message_id):
                    return "BUYER_BLOCKED"
            if platform == "douyin":
                if all(_target_id(value) for value in (buyer_id, conversation_id, source_message_id)):
                    identity = (platform, shop_id, buyer_id, conversation_id, source_message_id)
                    expected_key = hashlib.sha256(json.dumps(identity, ensure_ascii=False,
                        separators=(",", ":")).encode("utf-8")).hexdigest()
                    if expected_key != key:
                        source_message_id = None
                else:
                    source_message_id = None
                if self._douyin_buyer_delivery_held(connection, shop_id, buyer_id, conversation_id,
                                                    source_message_id=source_message_id):
                    return "BUYER_BLOCKED"
            changed = connection.execute("UPDATE reception_messages SET status='SENT_UNVERIFIED',updated_at=? WHERE message_key=? AND status='PREPARED'", (time.time(), key))
            if changed.rowcount != 1:
                return "NOT_OWNER"
            connection.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)", (store_key, key, owner, reservation_id))
            return "RESERVED"

    def complete_owned_store(self, key, owner, reservation_id, platform, shop_id, status, *,
                             douyin_outgoing_id=None):
        """Settle only the exact reserved message; unknown stays blocked."""
        if status not in {"SENT", "CANCELLED", "SENT_UNVERIFIED"}:
            return False
        if douyin_outgoing_id is not None and (platform != "douyin" or status != "SENT"):
            return False
        store_key = _store_key(platform, shop_id)
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            guard = connection.execute("SELECT 1 FROM reception_store_unverified_v1 WHERE store_key=? AND message_key=? AND owner=? AND reservation_id=?", (store_key, key, owner, reservation_id)).fetchone()
            owned = connection.execute("SELECT owner FROM reception_message_owners_v1 WHERE message_key=?", (key,)).fetchone()
            if guard is None or owned != (owner,):
                return False
            changed = connection.execute("UPDATE reception_messages SET status=?,updated_at=? WHERE message_key=? AND status='SENT_UNVERIFIED'", (status, time.time(), key))
            if changed.rowcount != 1:
                return False
            if douyin_outgoing_id is not None:
                from core.reception_douyin_attempts import persist_douyin_confirmation

                persist_douyin_confirmation(connection, key, reservation_id, shop_id, douyin_outgoing_id)
            elif platform == "douyin" and status == "CANCELLED":
                from core.reception_douyin_attempts import persist_douyin_not_sent

                persist_douyin_not_sent(connection, key, reservation_id, shop_id)
            if status != "SENT_UNVERIFIED":
                deleted = connection.execute("DELETE FROM reception_store_unverified_v1 WHERE store_key=? AND message_key=? AND owner=? AND reservation_id=?", (store_key, key, owner, reservation_id))
                if deleted.rowcount != 1:
                    raise sqlite3.IntegrityError("store_guard_settlement_failed")
                if status == "CANCELLED":
                    self._write_unsent_origin(connection, key, status, "OWNED_NOT_SENT")
                if status == "SENT":
                    # 2026-11-25 提醒驱动闭环：成功发送登记回访预算（attempts=0）。
                    # 平台待回复提醒仍在（下一轮扫描候选重现=尾部仍是买家消息=
                    # 回复未生效）时，pending ticket 可凭预算复活重发，上限
                    # _REMINDER_RECHECK_MAX；提醒消失（候选不再出现）即自然完成。
                    connection.execute("INSERT OR IGNORE INTO reception_reminder_recheck_v1 VALUES (?, 0, ?)", (key, time.time()))
                connection.execute("DELETE FROM reception_message_owners_v1 WHERE message_key=? AND owner=?", (key, owner))
            return True

    def settle_owned_answer_present(self, key, owner, reservation_id):
        """Settle only a matching durable PDD history receipt; never claim SENT."""
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT 1 FROM reception_messages m JOIN reception_message_owners_v1 o ON o.message_key=m.message_key "
                "JOIN reception_receipts_v1 r ON r.message_key=m.message_key "
                "WHERE m.message_key=? AND m.status='ANSWER_PRESENT' AND o.owner=? "
                "AND r.reservation_id=? AND r.state='CONFIRMED' AND r.platform='pinduoduo'",
                (key, owner, reservation_id)).fetchone()
            if row is None:
                return False
            removed = connection.execute("DELETE FROM reception_message_owners_v1 WHERE message_key=? AND owner=?", (key, owner))
            return removed.rowcount == 1

    def claim(self, key, status):
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._has_owner(connection, key) or status == "GENERATING" and (self._has_single_retry_marker(connection, key) or self._local_retry_state(connection, key) is not None):
                return False
            result = connection.execute("INSERT OR IGNORE INTO reception_messages VALUES (?, ?, ?)", (key, status, time.time()))
            return result.rowcount == 1

    def claim_pending(self, key):
        """Atomic first claim or BASELINE-only promotion; terminal rows stay."""
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._has_owner(connection, key) or self._has_single_retry_marker(connection, key) or self._local_retry_state(connection, key) is not None:
                return False
            created = connection.execute("INSERT OR IGNORE INTO reception_messages VALUES (?, 'GENERATING', ?)",
                                         (key, time.time()))
            if created.rowcount == 1:
                return True
            row = connection.execute("SELECT status FROM reception_messages WHERE message_key=?", (key,)).fetchone()
            if not row or (row[0] != 'BASELINE' and not self._unsent_origin_for_status(connection, key, row[0])):
                return False
            changed = connection.execute("UPDATE reception_messages SET status='GENERATING', updated_at=? "
                "WHERE message_key=? AND status IN ('BASELINE', 'SKIPPED', 'ERROR', 'DRAFT_REVIEW', 'PREPARED')",
                (time.time(), key))
            if changed.rowcount == 1:
                connection.execute("DELETE FROM reception_unsent_origin_v1 WHERE message_key=?", (key,))
            return changed.rowcount == 1

    def update(self, key, status):
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._has_owner(connection, key) or self._local_retry_state(connection, key) is not None or status == 'GENERATING' and self._has_single_retry_marker(connection, key):
                return
            # This generic helper is not a generation lease and may not turn
            # an unproven old row into a baseline or an active generation.
            if status in {'BASELINE', 'GENERATING'}:
                return
            # Legacy unknown rows have no trustworthy reservation owner. The
            # generic update helper cannot establish delivery or non-delivery.
            # Only a correlated receipt transaction can reconcile them.
            changed = connection.execute("UPDATE reception_messages SET status=?, updated_at=? WHERE message_key=? AND status NOT IN ('SENT', 'ANSWER_PRESENT', 'SENT_UNVERIFIED')", (status, time.time(), key))
            # A generic update does not carry provenance. Never allow an old
            # marker to become valid again after arbitrary status changes.
            if changed.rowcount:
                connection.execute("DELETE FROM reception_unsent_origin_v1 WHERE message_key=?", (key,))

    def reclaim_cancelled_target(self, key):
        """Only an explicitly unsent cancellation, atomically; never unknown."""
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._has_owner(connection, key) or self._has_single_retry_marker(connection, key) or self._local_retry_state(connection, key) is not None:
                return False
            if not self._unsent_origin_for_status(connection, key, 'CANCELLED'):
                return False
            result = connection.execute("UPDATE reception_messages SET status='GENERATING', updated_at=? "
                "WHERE message_key=? AND status='CANCELLED'", (time.time(), key))
            if result.rowcount == 1:
                connection.execute("DELETE FROM reception_unsent_origin_v1 WHERE message_key=?", (key,))
            return result.rowcount == 1

    def reclaim_generation(self, key):
        """Atomically reclaim only legacy unsent generation states."""
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._has_owner(connection, key) or self._has_single_retry_marker(connection, key) or self._local_retry_state(connection, key) is not None:
                return False
            row = connection.execute("SELECT status FROM reception_messages WHERE message_key=?", (key,)).fetchone()
            if not row or not self._unsent_origin_for_status(connection, key, row[0]):
                return False
            changed = connection.execute("UPDATE reception_messages SET status='GENERATING', updated_at=? "
                "WHERE message_key=? AND status IN ('SKIPPED','ERROR','DRAFT_REVIEW','PREPARED')", (time.time(), key))
            if changed.rowcount == 1:
                connection.execute("DELETE FROM reception_unsent_origin_v1 WHERE message_key=?", (key,))
            return changed.rowcount == 1

    def _consume_single_retry(self, key, operator_digest):
        """Storage primitive only, not wired to reception or an authorization.

        No production path creates a permit or calls this method. A future
        owner must independently establish a fresh owned ticket and a trusted
        permit before using it; a bare digest is never sufficient authorization.
        """
        if (type(key) is not str or len(key) != 64 or any(c not in '0123456789abcdef' for c in key)
                or type(operator_digest) is not str or len(operator_digest) != 64
                or any(c not in '0123456789abcdef' for c in operator_digest)):
            return False
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self._has_owner(connection, key) or self._local_retry_state(connection, key) is not None or not self._has_single_retry_marker(connection, key):
                return False
            row = connection.execute("SELECT operator_digest,state FROM douyin_single_retry_v1 WHERE message_key=?", (key,)).fetchone()
            if row != (operator_digest, "AVAILABLE"):
                return False
            changed = connection.execute("UPDATE reception_messages SET status='GENERATING', updated_at=? "
                "WHERE message_key=? AND status='CANCELLED'", (time.time(), key))
            if changed.rowcount != 1:
                return False
            consumed = connection.execute("UPDATE douyin_single_retry_v1 SET state='CONSUMED' "
                "WHERE message_key=? AND state='AVAILABLE' AND operator_digest=?", (key, operator_digest))
            if consumed.rowcount != 1:
                raise sqlite3.IntegrityError("single_retry_atomicity_failed")
            return True

    def baseline(self, keys):
        with self.lock, self._connect() as connection:
            connection.executemany("INSERT OR IGNORE INTO reception_messages VALUES (?, 'BASELINE', ?)",
                                   ((key, time.time()) for key in keys))

    def recover_in_flight(self):
        """Fence pre-send generations and hold them for fresh observation.

        This may also fence a live *new-version* worker when another controller
        starts; atomic owner checks prevent that worker from subsequently
        reserving a send. A legacy binary cannot honor the fence and must not
        share the database during migration. Unknown sends are left untouched.
        """
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # Fence pre-send workers before making their rows claimable. This
            # is safe even if another *new-version* controller is still alive:
            # its subsequent transitions require the removed owner token.
            # Never revoke an owner after reservation: that attempt may have
            # reached the platform, and remains SENT_UNVERIFIED.
            # Only an existing owner proves this was a new-version pre-send
            # generation. Capture that evidence and revoke it atomically;
            # ownerless legacy rows retain their original untrusted state.
            recoverable = connection.execute(
                "SELECT m.message_key FROM reception_messages m "
                "JOIN reception_message_owners_v1 o ON o.message_key=m.message_key "
                "WHERE m.status IN ('PREPARED','GENERATING') "
                "AND typeof(o.owner)='text' AND length(o.owner)=32 AND o.owner NOT GLOB '*[^0-9a-f]*' "
                "AND typeof(m.message_key)='text' AND length(m.message_key)=64 AND m.message_key NOT GLOB '*[^0-9a-f]*' "
                "AND NOT EXISTS "
                "(SELECT 1 FROM reception_unverified_guards_v1 g WHERE g.message_key=m.message_key)").fetchall()
            for (key,) in recoverable:
                changed = connection.execute("UPDATE reception_messages SET status='DRAFT_REVIEW',updated_at=? "
                    "WHERE message_key=? AND status IN ('PREPARED','GENERATING')", (time.time(), key))
                if changed.rowcount != 1:
                    raise sqlite3.IntegrityError("owned_recovery_transition_failed")
                self._write_unsent_origin(connection, key, 'DRAFT_REVIEW', 'OWNED_RECOVERY')
                connection.execute("DELETE FROM reception_message_owners_v1 WHERE message_key=?", (key,))
            # The experimental single-retry primitive can leave an ownerless
            # consumed row. Demotion remains safe only while its CONSUMED
            # marker stays in place and continues to reject every claim.
            # 2026-11-23：实验表（douyin_retry_experimental_v1）同样纳入——
            # 崩溃后其 CONSUMED 行的 PREPARED/GENERATING 也必须降级为
            # DRAFT_REVIEW（规格：consumed permit never reclaimed）。
            for retry_table in ("douyin_single_retry_v1", "douyin_retry_experimental_v1"):
                installed = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (retry_table,)).fetchone()
                if not installed:
                    continue
                demoted = connection.execute(
                    "SELECT message_key FROM reception_messages WHERE status IN ('PREPARED','GENERATING') "
                    "AND message_key IN "
                    f"(SELECT message_key FROM {retry_table} WHERE state='CONSUMED') "
                    "AND NOT EXISTS (SELECT 1 FROM reception_unverified_guards_v1 g WHERE g.message_key=reception_messages.message_key)").fetchall()
                if not demoted:
                    continue
                connection.execute("UPDATE reception_messages SET status='DRAFT_REVIEW',updated_at=? "
                    "WHERE status IN ('PREPARED','GENERATING') AND message_key IN "
                    f"(SELECT message_key FROM {retry_table} WHERE state='CONSUMED') "
                    "AND NOT EXISTS (SELECT 1 FROM reception_unverified_guards_v1 g WHERE g.message_key=reception_messages.message_key)", (time.time(),))
                for (key,) in demoted:
                    # 降级携带来源（OWNED_RECOVERY）：无 provenance 的 DRAFT_REVIEW
                    # 不可被 claim_pending 再认领（规格：现有生产入口仍可绕过
                    # 原型的前提是降级行有可核验的 unsent origin）。
                    self._write_unsent_origin(connection, key, 'DRAFT_REVIEW', 'OWNED_RECOVERY')
            # 2026-11-19 孤儿 owner 泄漏修复（启动清理）：终态消息（SENT/
            # CANCELLED/BASELINE/…）的 owner 已无 fence 意义，但历史
            # transition_owned(release) 在带守卫行等条件下跳过删除，遗留
            # 行会把 claim 永久拦成 duplicate。与 claim_owned 的即时清除
            # 同口径：保留 GENERATING/PREPARED/SENT_UNVERIFIED（真在途）
            # 的 owner，其余一律清除。
            connection.execute("""
                DELETE FROM reception_message_owners_v1 WHERE message_key IN (
                    SELECT o.message_key FROM reception_message_owners_v1 o
                    LEFT JOIN reception_messages m ON m.message_key=o.message_key
                    WHERE m.message_key IS NULL OR m.status NOT IN ('GENERATING','PREPARED','SENT_UNVERIFIED'))
            """)

    def settle_stale_unverified(self, ttl_seconds):
        """Lift expired store guards without declaring the original send absent.

        PDD reservations with retained receipt context stay eligible for verified
        history recovery. Other expired messages remain blocked by the audit key.
        """
        if type(ttl_seconds) not in (int, float) or not ttl_seconds > 0:
            return 0
        cutoff = time.time() - ttl_seconds
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            has_receipts = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                                              " AND name='reception_receipts_v1'").fetchone()
            receipt_guard = (" AND NOT EXISTS (SELECT 1 FROM reception_receipts_v1 r"
                             " WHERE r.message_key=m.message_key AND r.state IN ('RESERVED','SUBMITTED'))"
                             if has_receipts else "")
            rows = connection.execute(
                "SELECT m.message_key FROM reception_messages m "
                "WHERE m.status='SENT_UNVERIFIED' AND m.updated_at<?"
                " AND NOT EXISTS (SELECT 1 FROM reception_pdd_delivery_holds_v1 h WHERE h.message_key=m.message_key)"
                + receipt_guard, (cutoff,)).fetchall()
            if not rows:
                return 0
            keys = [row[0] for row in rows]
            marks = ",".join("?" * len(keys))
            settled_at = time.time()
            changed = connection.execute(
                "UPDATE reception_messages SET status='CANCELLED',updated_at=? "
                f"WHERE message_key IN ({marks}) AND status='SENT_UNVERIFIED'",
                (settled_at, *keys)).rowcount
            connection.execute(
                f"DELETE FROM reception_store_unverified_v1 WHERE message_key IN ({marks})", keys)
            # 审计留痕：对账可区分"超时自动结算"与"人工核销"（后者走
            # complete_owned_store，不写本表）。
            for key in keys:
                connection.execute("INSERT OR IGNORE INTO reception_settlement_audit_v1 "
                                   "VALUES (?,?,?,?)", (key, settled_at, ttl_seconds,
                                                        "SENT_UNVERIFIED"))
            return changed

    def followup_outcomes(self, keys):
        """Receipt recovery can settle a send after its original window closed."""
        keys = tuple(dict.fromkeys(keys))
        results = {}
        with self.lock, self._connect() as connection:
            for start in range(0, len(keys), 250):
                batch = keys[start:start + 250]
                slots = ",".join("?" for _ in batch)
                results.update(connection.execute(f"SELECT message_key,status FROM reception_messages WHERE message_key IN ({slots}) "
                    "AND status IN ('SENT','ANSWER_PRESENT','CANCELLED','SENT_UNVERIFIED')", batch))
        return results

    def status(self, key):
        with self.lock, self._connect() as connection:
            row = connection.execute("SELECT status FROM reception_messages WHERE message_key=?", (key,)).fetchone()
            return row[0] if row else None

    def dispatch_evidence(self, key, *, include_unsettled=False):
        """Read the existing ledger settlement, including its legacy timeout value."""
        return self._dispatch_evidence(key, include_unsettled, require_native_receipt=False)

    def obligation_dispatch_evidence(self, key, *, include_unsettled=False):
        """Reconcile a live obligation only with the captured Douyin attempt's result."""
        return self._dispatch_evidence(key, include_unsettled, require_native_receipt=True)

    def _dispatch_evidence(self, key, include_unsettled, *, require_native_receipt):
        with self.lock, self._connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT m.status, o.origin FROM reception_messages m"
                " LEFT JOIN reception_unsent_origin_v1 o ON o.message_key=m.message_key AND o.status=m.status"
                " WHERE m.message_key=?", (key,),
            ).fetchone()
            settled_unverified = bool(row is not None and row[0] == "CANCELLED" and connection.execute(
                "SELECT 1 FROM reception_settlement_audit_v1 WHERE message_key=? AND status_before='SENT_UNVERIFIED'",
                (key,),
            ).fetchone())
            if row is not None and include_unsettled and (
                    row[0] in {"GENERATING", "PREPARED", "SENT_UNVERIFIED"}
                    or settled_unverified):
                return "unsettled"
            if (require_native_receipt and settled_unverified and connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='douyin_attempt_evidence_v1'"
            ).fetchone() and connection.execute(
                    "SELECT 1 FROM douyin_attempt_evidence_v1 WHERE message_key=? LIMIT 1", (key,)
            ).fetchone()):
                # Expiry released the shop. The captured Douyin send still lacks a result.
                return "unsettled"
        if row is None:
            return None
        if row[0] == "SENT":
            return "platform_confirmed"
        if row[0] == "ANSWER_PRESENT":
            return "answer_present"
        # Legacy consumers use this value to reopen work after the shop guard expires.
        # A retained Douyin receipt has its own outcome for live reconciliation above.
        if row[0] == "CANCELLED" and (row[1] in ("OWNED_NOT_SENT", "OWNED_PRE_SEND") or settled_unverified):
            return "verified_not_sent"
        return None

    def verified_not_sent_douyin_source(self, shop_id, operator_id, conversation_id, source_message_id):
        """Read terminal native evidence for one original source; never grant a send."""
        from core.reception_douyin_attempts import _restore
        with self.lock, self._connect() as connection:
            if not connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='douyin_attempt_evidence_v1'"
            ).fetchone():
                return False
            rows = connection.execute(
                "SELECT message_key,reservation_id,context_json,created_at,state FROM douyin_attempt_evidence_v1"
                " WHERE json_extract(context_json,'$.shop_id')=?"
                " AND json_extract(context_json,'$.conversation_id')=?"
                " AND json_extract(context_json,'$.source_message_id')=? LIMIT 65",
                (shop_id, conversation_id, source_message_id),
            ).fetchall()
        if not rows or len(rows) > 64 or any(row[4] != "NOT_SENT" for row in rows):
            return False
        try:
            attempts = [_restore(row[:4]) for row in rows]
        except ValueError:
            return False
        keys = {attempt.message_key for attempt in attempts}
        if (len(keys) != 1 or any(attempt.context["operator_id"] != operator_id
                                or attempt.context.get("card_tail", False) for attempt in attempts)):
            return False
        return self.dispatch_evidence(next(iter(keys)), include_unsettled=True) == "verified_not_sent"

    def aged_delivery_unverified(self, key):
        with self.lock, self._connect() as connection:
            return connection.execute(
                "SELECT 1 FROM reception_messages m JOIN reception_settlement_audit_v1 a"
                " ON a.message_key=m.message_key AND a.settled_at=m.updated_at"
                " WHERE m.message_key=? AND m.status='CANCELLED' AND a.status_before='SENT_UNVERIFIED'",
                (key,),
            ).fetchone() is not None

    def unsent_origin(self, key):
        """只读诊断：未发出证明（reception_unsent_origin_v1 的 origin）。"""
        with self.lock, self._connect() as connection:
            row = connection.execute("SELECT status, origin FROM reception_unsent_origin_v1 WHERE message_key=?", (key,)).fetchone()
            return f"{row[0]}:{row[1]}" if row else None


def _sent_unverified_ttl_seconds():
    """TTL（秒）用于老化超时的 SENT_UNVERIFIED 结算；0 表示关闭。

    启动结算与 store_guarded 读取路径共用同一口径，env 改动即时生效。
    默认 3 分钟：守卫期间整店暂停扫描，每多一分钟都是漏回的买家消息；
    15 分钟的观望期会让一次 SDK 发送 unsettled 就锁店 15 分钟，直接打穿
    3 分钟回复率。重复发送由三道闸兜底——会话最新位、未回复证明（我方
    回复一旦落到页面尾部，扫描器不再产生候选）、账本去重——因此模糊
    确认的观望期
    不需要按小时计。
    """
    try:
        ttl_hours = float(os.environ.get("PDD_SENT_UNVERIFIED_TTL_HOURS", "0.05"))
    except ValueError:
        ttl_hours = 0.25
    return ttl_hours * 3600.0 if ttl_hours > 0 else 0.0


class ReceptionAutoReply:
    """Fail-closed, one-worker-per-shop coordinator with a durable dedupe ledger.

    ``observe/set_enabled/reserve_send/validate_reservation/complete_send`` are
    synchronous and confined to the construction thread. ``prepare`` is async
    and may run in a worker; injected engines receive only an immutable job.
    A combined reply_engine returns text/jev_available/may_auto_send/reason;
    alternatively generator(job) returns text and jev_gate is evaluated here.
    JEV availability is diagnostic only; the engine's independent eligibility
    result and the fresh account/conversation checks remain authoritative.

    The send adapter owns its final target/identity/draft/source/expiry checks.
    reserve_send records SENT_UNVERIFIED *before* any side effect; ambiguous or
    abandoned sends are never automatically retried. complete_send upgrades to
    SENT only for a matched reservation with an explicit platform message ID.

    ``route_mode='target'`` isolates bounded per-conversation baselines/latest
    observations while retaining the real session and the same shop worker and
    ledger. Its exact-True target_proof and complete baseline_message_ids cohort
    must be supplied by a trusted target reader. This core does not infer them
    from cache first-seen data, select conversations or enable a target sender.
    """

    def __init__(self, *, ledger_path=DEFAULT_LEDGER_PATH, reply_engine=None, generator=None,
                 jev_gate=None, clock=time.monotonic, max_snapshot_age=15.0, max_job_age=60.0,
                 max_target_states=256, timing_loader=None, risk_review_path=None,
                 compensation_path=None, chat_record_bridge=None):
        if reply_engine is None and generator is None:
            raise ValueError("reply_engine_or_generator_required")
        if reply_engine is not None and generator is not None:
            raise ValueError("choose_one_reply_engine")
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0
               for value in (max_snapshot_age, max_job_age)):
            raise ValueError("positive_expiry_required")
        if type(max_target_states) is not int or not 1 <= max_target_states <= 1024:
            raise ValueError("target_state_limit_required")
        self.reply_engine, self.generator, self.jev_gate = reply_engine, generator, jev_gate
        self._risk_review_path = risk_review_path
        self._compensation_path = compensation_path
        # 统一入库桥（P-003）：默认 None=禁用；应用装配注入后，新买家消息与
        # 平台确认送达的回复幂等写入 chat_records，供学习链与工作区消费。
        self._chat_bridge = chat_record_bridge
        self.clock, self.max_snapshot_age, self.max_job_age = clock, max_snapshot_age, max_job_age
        self.timing_loader = timing_loader if timing_loader is not None else _load_timing
        # Process-local bootstrap restriction. Capture it once: later changes
        # to the environment cannot silently broaden this core's capabilities.
        self._douyin_pilot_only = os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"
        self._owner = threading.get_ident()
        self._lock = threading.RLock()
        self._ledger = _Ledger(ledger_path)
        # Recover crash orphans before any observe: a PREPARED/GENERATING row
        # left by the previous process has no live worker; demote it to
        # DRAFT_REVIEW (human hold) instead of letting the next observe re-claim
        # it straight into a freshness-CANCELLED terminal state.
        try:
            self._ledger.recover_in_flight()
        except Exception:
            pass
        # A SENT_UNVERIFIED settlement lost to a hard kill used to block the
        # shop's auto-reception forever via its durable guard row. Age it out
        # at construction: after the TTL the operator has long been able to
        # see the platform side. Env PDD_SENT_UNVERIFIED_TTL_HOURS, 0 disables.
        try:
            self._ledger.settle_stale_unverified(_sent_unverified_ttl_seconds())
        except Exception:
            pass
        self._states = {}
        self._latest = {}
        self.max_target_states = max_target_states
        self._target_states = {}
        self._target_latest = {}
        self._jobs = {}
        self._active_shops = {}
        self._preparing = set()
        self._prepared = {}
        self._reservations = {}
        # Opt-in lives only in this core instance. It is never persisted.
        self._douyin_pilots = {}
        # Blocks reentrant enable while a bounded pilot permit is issued.
        self._bounded_pilot_issues = {}
        self._bounded_pilot_permits = {}
        self._bounded_pilot_reservations = set()
        self._pilot_jobs = {}
        self.last_outcomes = {}

    def _assert_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("reception_owner_thread_required")

    def _state(self, session_id):
        return self._states.setdefault(session_id, _SessionState())

    def _retire_targets(self, session_id):
        state = self._state(session_id)
        state.target_epoch_generation += 1
        state.target_scope = None
        for key in tuple(self._target_states):
            if key[1] == session_id:
                self._target_states.pop(key, None)
                self._target_latest.pop(key, None)

    def release_idle_target(self, *, platform, session_id, shop_id, operator_id,
                            page_epoch, customer_uid, conversation_id):
        """Release one finished target's in-memory observations, leaving the ledger intact."""
        self._assert_owner()
        key = (platform, session_id, shop_id, operator_id, page_epoch, customer_uid, conversation_id)
        if not all(_target_id(value) for value in key):
            return False
        with self._lock:
            if key not in self._target_states and key not in self._target_latest:
                return True
            if any(job.snapshot.route_mode == "target" and _target_key(job.snapshot) == key
                   for job in self._jobs.values()):
                return False
            if any(reservation.job.snapshot.route_mode == "target" and _target_key(reservation.job.snapshot) == key
                   for reservation in self._reservations.values()):
                return False
            self._target_states.pop(key, None)
            self._target_latest.pop(key, None)
            return True

    def _sync_target_scope(self, snapshot, base_reason):
        state = self._state(snapshot.session_id)
        if base_reason in {"identity_unverified", "invalid_identity", "invalid_page_epoch", "page_not_ready",
                           "manual_takeover", "draft_nonempty", "invalid_draft", "auto_reply_disabled", "invalid_policy"}:
            state.generation += 1
            self._retire_targets(snapshot.session_id)
            return
        # snapshot_stale is checked only after the structural account/page and
        # policy fields. It cannot authorize a task, but an observed structural
        # change must still retire work from the preceding document/account.
        if base_reason and base_reason != "snapshot_stale":
            return
        # A conversation change is local to a route; account, document and
        # shop policy changes invalidate every target owned by this page.
        scope = (*_identity(snapshot), snapshot.page_epoch, snapshot.ai_enabled, snapshot.auto_reply_enabled)
        if state.target_scope != scope:
            if state.target_scope is not None:
                state.generation += 1
                self._retire_targets(snapshot.session_id)
            if not base_reason:
                state.target_scope = scope

    def _note_message(self, snapshot):
        """Remember when this buyer message first became eligible.

        Called for every non-baseline frame so the optional timeout fallback is
        measured from the message's own arrival, not from a later retry.
        """
        if snapshot.platform not in {"pinduoduo", "douyin"} or not snapshot.shop_id:
            return
        # Only well-formed official identifiers are hashed. A malformed id is
        # rejected upstream anyway, and hashing it must never raise into the
        # observation path that is deciding whether to reject it.
        if not all(_target_id(value) for value in (snapshot.shop_id, snapshot.customer_uid,
                                                   snapshot.conversation_id, snapshot.message_id)):
            return
        try:
            key = _message_key(snapshot)
            self._ledger.note_first_seen(key, self.clock())
            bridge = self._chat_bridge
            if bridge is not None:
                bridge.record_buyer_message(snapshot, message_key=key)
            if snapshot.direction == "incoming":
                try:
                    from core.reception_notifier import notify_new_buyer_message
                    notify_new_buyer_message(snapshot.platform, snapshot.shop_id, key)
                except Exception:
                    pass
                # 物流工单旁路（P1，双平台）：催派/拦截/改地址建单供人工跟进，
                # 只记录不发送；同单同类型 24h 去重在存储层，与 pdd API 入口
                # 共用去重键，重复命中不会多建。
                try:
                    from core.logistics_tickets import (create_ticket_from_text,
                                                         logistics_tickets_active)
                    if logistics_tickets_active():
                        create_ticket_from_text(
                            snapshot.source_text, platform=snapshot.platform,
                            shop_id=snapshot.shop_id, session_id=snapshot.session_id,
                            customer_uid=snapshot.customer_uid)
                except Exception:
                    pass
        except Exception:
            return

    def _consume_fallback(self, snapshot, key):
        """Return the shop's timeout sentence once per unanswered message.

        Empty unless the shop armed the fallback, the message waited past its
        timeout, and no fallback was spent on it yet. Spending happens here so
        a later failure can never send the fallback twice.
        """
        if snapshot.repeat_answer_notice_id or snapshot.platform not in {"pinduoduo", "douyin"} or not snapshot.shop_id:
            return ""
        try:
            from core.reception_reply_timing import fallback_due, fallback_text
            timing = self.timing_loader(snapshot.platform, snapshot.shop_id)
            text = fallback_text(timing)
            if text:
                first_seen, used = self._ledger.timing_state(key)
                if used or first_seen is None or not fallback_due(timing, first_seen, self.clock()):
                    return ""
                if not self._ledger.mark_fallback_used(key):
                    return ""
                return text
            # 无单店超时兜底：回落全局 global_fallback（enabled + content + delay），
            # 用 delay 作超时秒数（一条消息最多一次）。
            from core.reception_settings import global_fallback
            gf = global_fallback()
            if not gf["enabled"] or not gf["content"]:
                return ""
            first_seen, used = self._ledger.timing_state(key)
            if used or first_seen is None or self.clock() - first_seen < gf["delay"]:
                return ""
            if not self._ledger.mark_fallback_used(key):
                return ""
            return gf["content"][:500]
        except sqlite3.Error:
            return ""

    def _fallback_reply(self, snapshot):
        """AI 失败/不放行时的兜底文案：店铺配置的优先，否则默认确认语。

        保证「先回复」：任何技术性失败（LLM/JEV/知识库/策略不可用）都不应
        让买家消息沉默超时，先回一句确认，回复质量与人工提醒后续再优化。
        """
        try:
            from core.reply_quality_check import claims_unperformed_action
            from core.shop_fallback_config import clarification_text
            configured = clarification_text(snapshot.session_id)
            if configured and not claims_unperformed_action(configured):
                return configured
            from core.reception_reply_timing import fallback_text
            timing = self.timing_loader(snapshot.platform, snapshot.shop_id)
            text = fallback_text(timing)
            if isinstance(text, str) and text.strip():
                return text.strip()
        except Exception:
            pass
        return DEFAULT_FALLBACK_REPLY

    def _apply_auto_reply_marker(self, text):
        """自动回复标识（全局 auto_reply_marker）：对候选文本幂等前置。

        覆盖 AI/规则/兜底/卡片收尾全部候选；空文本或未启用时原样返回。
        """
        if not isinstance(text, str) or not text.strip():
            return text
        try:
            from core.reception_settings import auto_reply_marker
            marker = auto_reply_marker()
            if marker["enabled"] and marker["text"] and not text.startswith(marker["text"]):
                return marker["text"] + text
        except Exception:
            pass
        return text

    def _job_latest(self, job):
        if job.snapshot.route_mode == "target":
            return self._target_latest.get(_target_key(job.snapshot))
        return self._latest.get(job.snapshot.session_id)

    def set_enabled(self, session_id, enabled):
        self._assert_owner()
        if not isinstance(enabled, bool):
            raise ValueError("enabled_must_be_boolean")
        with self._lock:
            if enabled and session_id in self._bounded_pilot_issues:
                raise ValueError("pilot_issue_in_progress")
            if enabled is False:
                self._bounded_pilot_issues.pop(session_id, None)
                bounded = self._bounded_pilot_permits.pop(session_id, None)
                entry = self._douyin_pilots.get(session_id)
                if bounded is not None and entry is not None and entry[3] is bounded:
                    self._douyin_pilots.pop(session_id, None)
            if enabled and self._douyin_pilot_only:
                entry = self._douyin_pilots.get(session_id)
                if entry is None or not self.pilot_binding_valid(session_id, "douyin", entry[0], entry[1]):
                    raise ValueError("pilot_only_requires_authority")
            state = self._state(session_id)
            if enabled is False and state.enabled is True:
                self._douyin_pilots.pop(session_id, None)
            if state.enabled != enabled:
                state.enabled = enabled
                state.generation += 1
                state.baseline_needed = True
                self._retire_targets(session_id)

    def pause(self, session_id):
        self.set_enabled(session_id, False)

    def set_manual(self, session_id, manual=True):
        self._assert_owner()
        if not isinstance(manual, bool):
            raise ValueError("manual_must_be_boolean")
        with self._lock:
            state = self._state(session_id)
            if state.manual != manual:
                state.manual = manual
                state.generation += 1
                state.baseline_needed = True
                self._retire_targets(session_id)

    def mark_manual(self, session_id):
        self.set_manual(session_id, True)

    def invalidate_page(self, session_id):
        self._assert_owner()
        with self._lock:
            state = self._state(session_id)
            state.generation += 1
            state.baseline_needed = True
            state.context = None
            self._retire_targets(session_id)

    def _observation_reason(self, snapshot, *, require_message=True):
        if not isinstance(snapshot, ReceptionSnapshot):
            return "invalid_snapshot"
        if (type(snapshot.pending_reply_authorized) is not bool
                or snapshot.pending_reply_authorized is True and
                (snapshot.platform != "douyin" or snapshot.route_mode != "target" or snapshot.target_proof is not True)):
            return "pending_reply_proof_unverified"
        if type(snapshot.route_mode) is not str or snapshot.route_mode not in {"selected", "target"}:
            return "invalid_route_mode"
        if snapshot.route_mode == "target":
            if snapshot.target_proof is not True:
                return "target_proof_unverified"
            if not all(_target_id(value) for value in (*_identity(snapshot), snapshot.customer_uid, snapshot.conversation_id)):
                return "invalid_target_identity"
        if snapshot.identity_verified is not True:
            return "identity_unverified"
        for value in _identity(snapshot):
            if not isinstance(value, str) or not value.strip() or value.strip() in {"0", "-1", "unknown"}:
                return "invalid_identity"
        epoch = snapshot.page_epoch
        if isinstance(epoch, bool) or not isinstance(epoch, (str, int)) or (isinstance(epoch, str) and not epoch.strip()) or (isinstance(epoch, int) and epoch < 0):
            return "invalid_page_epoch"
        if snapshot.page_ready is not True or snapshot.observation_complete is not True:
            return "page_not_ready"
        if snapshot.auto_reply_enabled is not True:
            return "auto_reply_disabled"
        if not isinstance(snapshot.ai_enabled, bool):
            return "invalid_policy"
        now = self.clock()
        if (isinstance(snapshot.observed_at, bool) or not isinstance(snapshot.observed_at, (int, float))
                or not math.isfinite(snapshot.observed_at) or snapshot.observed_at > now + 1
                or now - snapshot.observed_at > self.max_snapshot_age):
            return "snapshot_stale"
        if not isinstance(snapshot.draft_text, str):
            return "invalid_draft"
        if snapshot.manual is not False:
            return "manual_takeover"
        if snapshot.draft_text.strip():
            return "draft_nonempty"
        if require_message:
            # 2026-11-26 权威判定标准（用户截图「服务态度预警·当前会话已
            # 长时间未回」2/3 小时不消失）：官方待回复快照候选已在上方经
            # _identity/route_mode/target_proof/identity_verified/page_ready/
            # observation_complete 全链核验，平台预警本身即「必须回复」的
            # 权威信号，与买家最后消息是不是纯文本无关。聚焦打开会话后
            # DOM 快照把表情/卡片/引用气泡标 kind=unverified（model text
            # 与渲染文本不完全一致），原实现一律 image_reference_unverified
            # 跳过 → 两条预警候选放行后仍 0 GENERATING/0 SENT、提醒永存。
            # 官方候选豁免该拦截；图片 OCR 路径（source_kind=="image"）与
            # 任何 image_url 保留原校验，不下载未经核验的图片。
            official_pending = (snapshot.pending_reply_authorized is True
                                and snapshot.platform == "douyin"
                                and snapshot.route_mode == "target"
                                and snapshot.target_proof is True)
            if snapshot.source_kind == "image":
                from core.reception_media import image_reference_from_snapshot
                try:
                    image_reference_from_snapshot(snapshot)
                except ValueError:
                    return "image_reference_unverified"
            elif snapshot.source_kind == "video":
                if snapshot.platform != "pinduoduo" or snapshot.source_text != "[视频]" or snapshot.image_url:
                    return "media_reference_unverified"
            elif snapshot.source_kind != "text" or snapshot.image_url:
                if not official_pending or snapshot.image_url:
                    return "image_reference_unverified"
            if snapshot.baseline_complete is not True:
                return "baseline_incomplete"
            if snapshot.sender_is_automated is not False or snapshot.suppress_auto_reply is not False:
                return "automated_or_suppressed_message"
            # 2026-11-25 权威判定标准：官方待回复快照候选（pending_reply_
            # authorized=True，production _target_snapshot 对聚焦 ticket 事件
            # 注入）豁免「买家消息是尾部」（is_unreplied）要求——尾部商家
            # 消息可能是平台自动回复（欢迎语/自动应答，不构成人工回复），平台
            # 仍提示红点/超时要求人工回复；视口要求（is_latest，纯视口判定）
            # 保留（视口异常仍拒绝）。防重复发送由 records 状态机（SENT→
            # DUPLICATE）与官方快照消失机制兜底；事件流普通消息保持原拦截
            #（人工刚回复的消息不再重复回复）。
            if (snapshot.direction != "incoming"
                    or (snapshot.kind != "card"
                        and (snapshot.is_latest is not True
                             or (snapshot.pending_reply_authorized is not True
                                 and snapshot.is_unreplied is not True)))):
                return "message_not_eligible"
            if any(not isinstance(value, str) or not value.strip() for value in _source(snapshot)):
                return "invalid_source"
            if snapshot.route_mode == "target" and not _target_id(snapshot.message_id):
                return "invalid_source"
            if len(snapshot.source_text) > 12000:
                return "source_too_long"
        return ""

    def _freshness_reason(self, job, current):
        state = self._state(job.snapshot.session_id)
        if not state.enabled:
            return "paused"
        if state.manual:
            return "manual_takeover"
        target_route = job.snapshot.route_mode == "target"
        generation = state.target_epoch_generation if target_route else state.generation
        if generation != job.generation:
            return "context_invalidated"
        if target_route:
            target = self._target_states.get(_target_key(job.snapshot))
            if target is None or target.generation != job.target_generation:
                return "context_invalidated"
        if self.clock() - job.created_at > self.max_job_age:
            return "job_expired"
        reason = self._observation_reason(current)
        if reason:
            return reason
        # 系统卡收尾候选（kind='card'）：尾部系统卡 + 聚焦锚点 message 由
        # controller 层 _snapshot 兜底校验。这里只保身份/策略/时间一致性，
        # 容忍 page_epoch / target_key / 文本源因飞鸽页面刷新而变化——否则
        # 页面刷新会让 before_send 复核的 _freshness_reason 返回 page_changed，
        # 触发 _observe_target 的 target.generation bump，令收尾 job 被
        # context_invalidated，收尾语永远发不出。
        if job.snapshot.kind == "card":
            if _identity(current) != _identity(job.snapshot):
                return "identity_changed"
            if current.ai_enabled != job.snapshot.ai_enabled or current.auto_reply_enabled != job.snapshot.auto_reply_enabled:
                return "policy_changed"
            if current.observed_at < job.snapshot.observed_at:
                return "snapshot_stale"
            return ""
        if current.route_mode != job.snapshot.route_mode:
            return "route_changed"
        if current.pending_reply_authorized is not job.snapshot.pending_reply_authorized:
            return "source_changed"
        if _identity(current) != _identity(job.snapshot):
            return "identity_changed"
        if current.page_epoch != job.snapshot.page_epoch:
            return "page_changed"
        if target_route and _target_key(current) != _target_key(job.snapshot):
            return "target_changed"
        if _source(current) != _source(job.snapshot):
            return "source_changed"
        if (current.repeat_answer_notice_id != job.snapshot.repeat_answer_notice_id
                or (current.repeat_answer_notice_id and current.history != job.snapshot.history)):
            return "source_changed"
        if current.source_kind != job.snapshot.source_kind or current.image_url != job.snapshot.image_url:
            return "source_changed"
        if current.ai_enabled != job.snapshot.ai_enabled or current.auto_reply_enabled != job.snapshot.auto_reply_enabled:
            return "policy_changed"
        if current.observed_at < job.snapshot.observed_at:
            return "snapshot_stale"
        return ""

    def _outcome(self, session_id, status, reason, job=None, candidate=""):
        outcome = ReplyOutcome(status, reason, job.job_id if job else "", candidate)
        self.last_outcomes[session_id] = outcome
        return outcome

    def _release(self, job):
        shop = job.snapshot.platform, job.snapshot.shop_id
        if self._active_shops.get(shop) == job.job_id:
            self._active_shops.pop(shop, None)
        self._jobs.pop(job.job_id, None)
        self._prepared.pop(job.job_id, None)
        self._pilot_jobs.pop(job.job_id, None)

    def _advance_job(self, job, status, *, expected, release=False):
        try:
            return self._ledger.transition_owned(job.message_key, job.job_id, status,
                                                  expected=expected, release=release)
        except sqlite3.Error:
            return False

    def store_guarded(self, platform, shop_id):
        """Whether this store or a globally unmapped send remains unsettled.

        Raises on invalid identity or inaccessible/corrupt database. Old
        unknown messages block all stores because their store is not known.

        A guard held only by SENT_UNVERIFIED rows older than the settle TTL
        is settled here (same bounded-TTL argument as the boot settle: after
        the TTL the operator has long been able to see the platform side),
        so an admission or recovery tick can lift the store without waiting
        for a restart. Fresh guards stay blocked.
        """
        if self._douyin_pilot_only:
            return True
        if not self._ledger.store_guarded(platform, shop_id):
            return False
        ttl = _sent_unverified_ttl_seconds()
        if ttl <= 0:
            return True
        try:
            self._ledger.settle_stale_unverified(ttl)
        except sqlite3.Error:
            pass
        return self._ledger.store_guarded(platform, shop_id)

    def settle_stale_sends(self):
        """Periodic settlement of aged unverified sends.

        Same TTL semantics as the boot settle and the guard read path, but
        driven by the fleet tick: an aged guard must not depend on the affected
        store happening to re-run an admission — a preflight that keeps failing
        upstream never reaches the guard check, and the operator's enable
        toggle stays disabled until restart.
        """
        ttl = _sent_unverified_ttl_seconds()
        if ttl <= 0:
            return
        try:
            self._ledger.settle_stale_unverified(ttl)
        except sqlite3.Error:
            pass

    def recheck_retryable_fallbacks(self, *, now=None, engine=None):
        """二次复核：对到期的技术故障兜底单例重跑引擎重新理解（one-shot）。

        技术故障类兜底（llm_unavailable / identity_unverified /
        knowledge_unavailable）发送兜底文案时打了 retry_after 标记。环境恢复
        后本方法对到期单例重跑引擎：重新理解成功（引擎给出可自动发送的真实
        答复且不同于兜底文案）则返回该答复供上层发送；无论成败都一次性清除
        retry_after 标记（one-shot），不再反复重试。

        返回 [{case_key, platform, shop_id, operator_id, buyer_id,
               conversation_id, source_id, source_kind, question, goods_id,
               fallback, fallback_id, reunderstood, text, reason}, ...]，
        每项对应一个到期单例；reunderstood=False 表示重理解未成功（该单例
        保留在人工复核队列，retry_after 已清除）。
        """
        if self._chat_bridge is None:
            return []
        followups = getattr(self._chat_bridge, "followups", None)
        if followups is None:
            return []
        clock = now if now is not None else self.clock()
        try:
            cases = followups.retryable(clock)
        except Exception:
            return []
        if not cases:
            return []
        engine = engine if engine is not None else self.reply_engine
        if engine is None:
            return []

        async def _reunderstand(case):
            snapshot = ReceptionSnapshot(
                platform=case["platform"], session_id=f"{case['platform']}:{case['shop_id']}",
                shop_id=case["shop_id"], operator_id=case["operator_id"],
                customer_uid=case["buyer_id"], conversation_id=case["conversation_id"],
                message_id=case["source_id"], source_text=case["question"],
                page_epoch="", observed_at=clock, identity_verified=True,
                direction="incoming", is_latest=True, is_unreplied=False,
                page_ready=True, observation_complete=True,
                goods_id=case["goods_id"] or "", source_kind=case["source_kind"] or "text",
                auto_reply_enabled=True, ai_enabled=True)
            job = AutoReplyJob(job_id="recheck:" + case["case_key"], snapshot=snapshot,
                               created_at=clock, generation=0, message_key=case["case_key"])
            result = engine(job)
            if inspect.isawaitable(result):
                result = await result
            reunderstood, text, reason = False, "", ""
            if isinstance(result, Mapping):
                candidate = result.get("text", "")
                reason = result.get("reason") if isinstance(result.get("reason"), str) else ""
                may_auto_send = result.get("may_auto_send") is True
                fallback = case.get("fallback", "") or ""
                if (may_auto_send and isinstance(candidate, str) and candidate.strip()
                        and candidate.strip() != fallback.strip()):
                    reunderstood, text = True, candidate.strip()
            return {"case_key": case["case_key"], "platform": case["platform"],
                    "shop_id": case["shop_id"], "operator_id": case["operator_id"],
                    "buyer_id": case["buyer_id"], "conversation_id": case["conversation_id"],
                    "source_id": case["source_id"], "source_kind": case["source_kind"],
                    "question": case["question"], "goods_id": case["goods_id"],
                    "fallback": case["fallback"], "fallback_id": case["fallback_id"],
                    "reunderstood": reunderstood, "text": text, "reason": reason}

        async def _recheck_all():
            return [await _reunderstand(case) for case in cases]

        try:
            results = asyncio.run(_recheck_all())
        except Exception:
            results = [{"case_key": case["case_key"], "platform": case["platform"],
                        "shop_id": case["shop_id"], "operator_id": case["operator_id"],
                        "buyer_id": case["buyer_id"], "conversation_id": case["conversation_id"],
                        "source_id": case["source_id"], "source_kind": case["source_kind"],
                        "question": case["question"], "goods_id": case["goods_id"],
                        "fallback": case["fallback"], "fallback_id": case["fallback_id"],
                        "reunderstood": False, "text": "", "reason": "recheck_error"}
                       for case in cases]
        # One-shot: clear the marker whether or not re-understanding succeeded.
        for case in cases:
            try:
                followups.mark_retried(case["case_key"])
            except Exception:
                pass
        # 存下重理解答案，供 auto_send_recheck 自动补发（仍留人工面板兜底）。
        for result in results:
            if result.get("reunderstood"):
                try:
                    followups.store_recheck_text(result["case_key"], result["text"])
                except Exception:
                    pass
        return results

    def auto_send_recheck(self, *, now=None, sender=None):
        """二次复核自动补发：对 recheck_ready 单例在仍无人处理时发送。

        ``sender(case, text)`` 由接入层注入，返回 ``SendAdapterResult`` 或
        含 ``status`` / ``outgoing_message_id`` 的 Mapping；只有 ``status=='SENT'``
        且带非空 ``outgoing_message_id`` 才标记处理（mark_recheck_sent）。
        发送前逐条重查 ``handled IS NULL``，并发窗口内已被人工回复的跳过，
        避免重复打扰买家。发送失败/未确认的保留在人工复核面板。

        返回 [{case_key, sent, detail}, ...]，不携带文案原文（隐私纪律）。
        """
        if sender is None:
            return []
        followups = getattr(self._chat_bridge, "followups", None)
        if followups is None:
            return []
        clock = now if now is not None else self.clock()
        try:
            cases = followups.recheck_ready()
        except Exception:
            return []
        results = []
        for case in cases:
            text = (case.get("recheck_text") or "").strip()
            if not text:
                continue
            try:
                current = followups.get(case["case_key"])
            except Exception:
                current = None
            if current is None or current.get("handled") is not None:
                results.append({"case_key": case["case_key"], "sent": False, "detail": "already_handled"})
                continue
            try:
                outcome = sender(case, text)
            except Exception as exc:
                results.append({"case_key": case["case_key"], "sent": False,
                                "detail": "send_error:" + type(exc).__name__})
                continue
            status = outcome.get("status") if isinstance(outcome, Mapping) else getattr(outcome, "status", None)
            outgoing_id = outcome.get("outgoing_message_id") if isinstance(outcome, Mapping) else getattr(outcome, "outgoing_message_id", "")
            if status == "SENT" and isinstance(outgoing_id, str) and outgoing_id.strip():
                try:
                    marked = followups.mark_recheck_sent(case["case_key"], outgoing_id, text)
                except Exception:
                    marked = False
                results.append({"case_key": case["case_key"], "sent": bool(marked),
                                "detail": "sent" if marked else "mark_failed"})
            else:
                results.append({"case_key": case["case_key"], "sent": False,
                                "detail": "status:" + (str(status) if status is not None else "none")})
        return results

    def recheck_ready_cases(self):
        """返回 recheck_ready 单例（重理解答案已就绪、等待自动补发）。"""
        followups = getattr(self._chat_bridge, "followups", None)
        if followups is None:
            return []
        try:
            return followups.recheck_ready()
        except Exception:
            return []

    def enable_douyin_pilot(self, sid, shop_id, operator_id, authority):
        """Opt in to a process-local, bound trial; never persist this choice.

        The authority is provided by the owned reception controller, not by a
        page, message or plain boolean. It validates both the live binding and
        the scheduler's actual ticket before a new message can be claimed.
        """
        self._assert_owner()
        if not all(_target_id(value) for value in (sid, shop_id, operator_id)):
            raise ValueError("pilot_identity_invalid")
        if not self._pilot_authority_valid(sid, shop_id, operator_id, authority):
            raise ValueError("pilot_authority_required")
        with self._lock:
            if sid in self._bounded_pilot_issues:
                raise ValueError("pilot_issue_in_progress")
            if sid in self._bounded_pilot_permits:
                raise ValueError("pilot_store_already_running")
            if self._state(sid).enabled or ("douyin", shop_id) in self._active_shops:
                raise ValueError("pilot_store_already_running")
            if authority.binding_valid(sid, shop_id, operator_id) is not True:
                raise ValueError("pilot_binding_unverified")
            legacy_keys = self._ledger.pilot_legacy_snapshot()
            if legacy_keys:
                raise ValueError("pilot_approved_snapshot_required")
            permit = object()
            self._douyin_pilots[sid] = (shop_id, operator_id, authority, permit, legacy_keys)
            return permit

    def enable_bounded_douyin_pilot(self, sid, shop_id, operator_id, authority, approved_legacy_keys):
        """Issue a pilot-only permit without expanding an approved orphan set.

        The caller must supply the user's previously approved immutable keys;
        this method does not itself establish their provenance. The existing
        manual opt-in method remains separate and unchanged for normal callers.
        """
        self._assert_owner()
        if self._douyin_pilot_only is not True:
            raise ValueError("pilot_only_mode_required")
        if (type(approved_legacy_keys) is not frozenset or len(approved_legacy_keys) > 4096
                or any(type(key) is not str or re.fullmatch(r"[0-9a-f]{64}", key) is None
                       for key in approved_legacy_keys)):
            raise ValueError("approved_legacy_keys_invalid")
        with self._lock:
            if sid in self._bounded_pilot_issues:
                raise ValueError("pilot_issue_in_progress")
            marker = object()
            self._bounded_pilot_issues[sid] = marker
            try:
                if (not all(_target_id(value) for value in (sid, shop_id, operator_id))
                        or self._state(sid).enabled or sid in self._douyin_pilots
                        or ("douyin", shop_id) in self._active_shops
                        or not self._pilot_authority_valid(sid, shop_id, operator_id, authority)
                        or self._bounded_pilot_issues.get(sid) is not marker):
                    raise ValueError("pilot_authority_required")
                # Keep other database writers out while comparing the current
                # valid orphans to the immutable, previously approved ceiling.
                with self._ledger.lock, self._ledger._connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    rows = db.execute("""
                        SELECT m.message_key FROM reception_messages m
                        LEFT JOIN reception_unverified_guards_v1 g ON g.message_key=m.message_key
                        LEFT JOIN reception_message_owners_v1 o ON o.message_key=m.message_key
                        WHERE m.status='SENT_UNVERIFIED' AND g.message_key IS NULL AND o.message_key IS NULL
                        LIMIT 4097
                    """).fetchall()
                    if len(rows) > 4096:
                        raise sqlite3.IntegrityError("pilot_legacy_limit")
                    keys = frozenset(row[0] for row in rows)
                    if self._ledger._legacy_unverified_present(db, allow_valid_legacy_orphans=True,
                                                               allowed_orphans=keys):
                        raise sqlite3.IntegrityError("pilot_legacy_corrupt")
                    if not keys <= approved_legacy_keys:
                        raise ValueError("approved_pilot_scope_unverified")
                # New rows after this snapshot are not in keys and remain
                # blocked by the existing guarded send-reservation transaction.
                if (self._bounded_pilot_issues.get(sid) is not marker or self._state(sid).enabled
                        or sid in self._douyin_pilots or ("douyin", shop_id) in self._active_shops
                        or not self._pilot_authority_valid(sid, shop_id, operator_id, authority)
                        or self._bounded_pilot_issues.get(sid) is not marker):
                    raise ValueError("pilot_binding_unverified")
                permit = object()
                try:
                    self._bounded_pilot_permits[sid] = permit
                    self._douyin_pilots[sid] = (shop_id, operator_id, authority, permit, keys)
                except Exception:
                    self._bounded_pilot_permits.pop(sid, None)
                    self._douyin_pilots.pop(sid, None)
                    raise
                return permit
            finally:
                if self._bounded_pilot_issues.get(sid) is marker:
                    self._bounded_pilot_issues.pop(sid, None)

    def _pilot_authority_valid(self, sid, shop_id, operator_id, authority):
        # Lazy UI import keeps ordinary core users independent of Qt. A page,
        # snapshot or caller-supplied bool cannot supply its own authority.
        try:
            from ui.reception_store_production import _DouyinPilotAuthority, StoreProductionNativeAutoReplyController
            from core.reception_store_dispatch import StoreDispatchScheduler
            if type(authority) is not _DouyinPilotAuthority:
                return False
            controller = authority.controller
            if (type(controller) is not StoreProductionNativeAutoReplyController
                    or controller.core is not self or authority.sid != sid
                    or type(controller.scheduler) is not StoreDispatchScheduler):
                return False
            runtime = controller.host.store_runtime
            return (runtime is not None and runtime.controller is controller
                    and runtime.scheduler is controller.scheduler
                    and authority.binding_valid(sid, shop_id, operator_id) is True)
        except Exception:
            return False

    def disable_douyin_pilot(self, sid):
        self._assert_owner()
        with self._lock:
            self._bounded_pilot_issues.pop(sid, None)
            self._bounded_pilot_permits.pop(sid, None)
            removed = self._douyin_pilots.pop(sid, None) is not None
            if removed and self._state(sid).enabled:
                # Revoking the exceptional mode must never silently fall
                # through into ordinary automatic reception for this session.
                self.set_enabled(sid, False)
            return removed

    def pilot_active(self, sid):
        self._assert_owner()
        return sid in self._douyin_pilots

    def pilot_binding_valid(self, sid, platform, shop_id, operator_id):
        self._assert_owner()
        entry = self._douyin_pilots.get(sid)
        if entry is None or platform != "douyin" or (shop_id, operator_id) != entry[:2]:
            return False
        return (self._pilot_authority_valid(sid, shop_id, operator_id, entry[2])
                and self._douyin_pilots.get(sid) is entry)

    def pilot_guarded(self, sid, platform, shop_id, operator_id):
        self._assert_owner()
        if not self.pilot_binding_valid(sid, platform, shop_id, operator_id):
            return True
        entry = self._douyin_pilots.get(sid)
        if entry is None:
            return True
        return self._ledger.store_guarded(platform, shop_id, _pilot_capability=self._ledger._pilot_capability,
                                          _pilot_allowed_keys=entry[4])

    def _pilot_ticket_valid(self, snapshot, ticket, permit):
        from core.reception_store_dispatch import (StoreDispatchTicket, event_delivery_contract,
            SDK_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT, CDP_BINARY_DELIVERY_CONTRACT, CDP_DUAL_DELIVERY_CONTRACT)
        from core.reception_ingress import _scope_reason
        if not isinstance(snapshot, ReceptionSnapshot) or type(ticket) is not StoreDispatchTicket:
            return False
        entry = self._douyin_pilots.get(snapshot.session_id)
        if (entry is None or entry[3] is not permit or snapshot.platform != "douyin"
                or not self.pilot_binding_valid(snapshot.session_id, snapshot.platform, snapshot.shop_id, snapshot.operator_id)
                or snapshot.route_mode != "target" or snapshot.target_proof is not True
                or snapshot.pending_reply_authorized is not False):
            return False
        try:
            event, proof = ticket.request.event, ticket.proof
            scope, message = event.scope, event.message
            if (_scope_reason(scope) or ticket.baseline_kind != "nonreplaying_registration_cut"
                    or event.pending_reply_verified is not False or event.direction != "buyer"
                    or event_delivery_contract(event) not in {SDK_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT,
                        CDP_BINARY_DELIVERY_CONTRACT, CDP_DUAL_DELIVERY_CONTRACT}
                    or (scope.platform, scope.session_id, scope.shop_id, scope.operator_id, scope.document_epoch)
                       != (snapshot.platform, snapshot.session_id, snapshot.shop_id, snapshot.operator_id, snapshot.page_epoch)
                    or (message.buyer_id, message.conversation_id, message.message_id)
                       != (snapshot.customer_uid, snapshot.conversation_id, snapshot.message_id)
                    or proof.scope != scope or proof.generation != event.generation or proof.message != message):
                return False
            scheduler = entry[2].controller.scheduler
            return (scheduler.owns_ticket(ticket) is True and entry[2].validate(snapshot, ticket) is True
                    and self._douyin_pilots.get(snapshot.session_id) is entry)
        except Exception:
            return False

    def legacy_unverified_present(self):
        return self._ledger.legacy_unverified_present()

    def _cleanup_unsent_job(self, job, *, expected, allow_fresh_pending=False):
        try:
            return self._ledger.cleanup_owned_before_send(job.message_key, job.job_id, expected=expected,
                pending_retry=allow_fresh_pending is True and job.snapshot.platform == "douyin")
        except sqlite3.Error:
            return False

    def _start_job(self, snapshot, *, allow_new_job, target=None, revive_unreplied=False):
        state = self._state(snapshot.session_id)
        if not state.enabled or state.manual:
            self._outcome(snapshot.session_id, "SKIPPED", "paused" if not state.enabled else "manual_takeover")
            return None
        if self._douyin_pilot_only and snapshot.session_id not in self._douyin_pilots:
            self._outcome(snapshot.session_id, "SKIPPED", "pilot_only_requires_authority")
            return None
        reason = self._observation_reason(snapshot)
        if reason:
            self._outcome(snapshot.session_id, "SKIPPED", reason)
            return None
        shop = snapshot.platform, snapshot.shop_id
        if not allow_new_job or shop in self._active_shops:
            self._outcome(snapshot.session_id, "SKIPPED", "shop_worker_busy")
            return None
        # 系统卡收尾用会话级独立去重键（message_id 固定标记），不复用买家消息
        # 的 claim 键：系统卡尾的「最后买家消息」通常已回复（status=SENT），复用
        # 会被 duplicate 拦截而永远不收尾。同一会话的系统卡尾只收尾一次。
        key = (_message_key(snapshot) if snapshot.kind != "card"
               else _message_key(snapshot, message_id="__card_tail__"))
        job_id = uuid.uuid4().hex
        pilot = self._douyin_pilots.get(snapshot.session_id)
        ticket = None
        if pilot is not None:
            try:
                ticket = pilot[2].capture(snapshot)
            except Exception:
                ticket = None
            if not self._pilot_ticket_valid(snapshot, ticket, pilot[3]):
                self._outcome(snapshot.session_id, "SKIPPED", "pilot_ticket_unverified")
                return None
        try:
            source_context = ({"source_message_id": snapshot.message_id}
                              if snapshot.platform in {"pinduoduo", "douyin"} and snapshot.kind != "card" else {})
            if self._ledger.buyer_delivery_held(
                    snapshot.platform, snapshot.shop_id, snapshot.customer_uid, snapshot.conversation_id, **source_context):
                self._outcome(snapshot.session_id, "DRAFT_REVIEW", "buyer_delivery_held")
                return None
            pending = snapshot.pending_reply_authorized is True
            # Preserve the existing PDD target-only cancellation admission;
            # a platform-unknown result is never treated as CANCELLED.
            cancelled_target = (not pending and snapshot.platform == "pinduoduo"
                                and snapshot.route_mode == "target" and snapshot.target_proof is True)
            # Official pending（平台「待回复」信号）是权威信号：平台的红点/
            # 倒计时已证明买家仍在等待，即使买家消息之后跟着商家自动回复或
            # 平台系统卡（is_unreplied=False——production _snapshot 已用
            # latest_inbound==anchor 校验「买家仍是最新入站消息」，字面尾可
            # 为商家/平台侧消息）。dispatch 的 focus 校验（already_replied+
            # official）同样豁免 is_unreplied。此处只要求 pending 权威信号 +
            # 账本 OWNED_NOT_SENT/OWNED_PRE_SEND 证明；非官方实时候选
            # （pending=False）不受影响，仍保持原「买家消息是字面尾」拦截，
            # 避免对已回复消息重复发送。
            retry_verified_not_sent = (pending and snapshot.kind != "card")
            claimed = self._ledger.claim_owned(key, job_id, pending=pending, cancelled_target=cancelled_target,
                                               fresh_only=pilot is not None, revive_unreplied=revive_unreplied,
                                               retry_verified_not_sent=retry_verified_not_sent)
            if not claimed and pending and self._ledger.aged_delivery_unverified(key):
                self._outcome(snapshot.session_id, "DRAFT_REVIEW", "delivery_unverified_no_retry")
                return None
        except (ValueError, TypeError, KeyError, IndexError, RuntimeError, sqlite3.Error):
            self._outcome(snapshot.session_id, "ERROR", "ledger_unavailable")
            return None
        if not claimed:
            # A duplicate outcome is sufficient here; do not write customer,
            # shop or message identifiers to an ad-hoc diagnostic file.
            # 2026-11-19 根因诊断：duplicate 时透出账本状态、pending 授权与
            # 未发出证明（origin），区分「CANCELLED 无证明（TTL 结算，
            # 保持关闭）」vs「CANCELLED 带 OWNED_* 证明（应复活）」。
            try:
                ledger_status = self._ledger.status(key)
                origin = self._ledger.unsent_origin(key)
            except sqlite3.Error:
                ledger_status, origin = None, None
            get_logger(__name__).warning(
                "[auto_reply] duplicate_detail sid={} status={} pending={} route={} origin={}",
                snapshot.session_id[:12], ledger_status, pending,
                snapshot.route_mode, origin)
            self._outcome(snapshot.session_id, "SKIPPED", "duplicate_message")
            return None
        generation = state.target_epoch_generation if target is not None else state.generation
        # 系统卡收尾直接用固定收尾语（跳过 AI）；普通候选仍走超时兜底。
        fallback = CARD_SIGNOFF if snapshot.kind == "card" else self._consume_fallback(snapshot, key)
        job = AutoReplyJob(job_id, snapshot, self.clock(), generation, key,
                           target.generation if target is not None else 0,
                           {"fallback_text": fallback} if fallback else None)
        self._jobs[job.job_id] = job
        if pilot is not None:
            self._pilot_jobs[job.job_id] = (pilot[3], ticket)
        self._active_shops[shop] = job.job_id
        self._outcome(snapshot.session_id, "GENERATING", "new_incoming_message", job)
        return job

    def _observe_target(self, snapshot, *, allow_new_job, base_reason):
        if base_reason:
            if base_reason in {"target_proof_unverified", "invalid_target_identity"}:
                self._retire_targets(snapshot.session_id)
            elif base_reason == "snapshot_stale":
                key = _target_key(snapshot)
                target = self._target_states.get(key)
                if target is not None:
                    self._target_latest[key] = snapshot
                    target.generation += 1
            self._outcome(snapshot.session_id, "SKIPPED", base_reason)
            return None
        key = _target_key(snapshot)
        target = self._target_states.get(key)
        if target is None:
            if len(self._target_states) >= self.max_target_states:
                self._outcome(snapshot.session_id, "SKIPPED", "target_state_limit")
                return None
            target = _TargetState()
        if target.baseline_needed:
            cohort = snapshot.baseline_message_ids
            # The trusted reader promises this is its complete historical ID
            # cohort, not an arbitrary cache sample. Validate the entire cohort
            # before any ledger write or admission to the bounded target set.
            valid = (snapshot.baseline_complete is True and snapshot.target_proof is True
                     and type(cohort) is tuple and len(cohort) <= 1000
                     and all(_target_id(value) for value in cohort)
                     and len(set(cohort)) == len(cohort)
                     and type(snapshot.message_id) is str
                     and (snapshot.message_id == "" or (_target_id(snapshot.message_id) and snapshot.message_id in cohort)))
            if not valid:
                self._outcome(snapshot.session_id, "SKIPPED", "target_baseline_unverified")
                return None
            try:
                self._ledger.baseline(_message_key(snapshot, message_id=value) for value in cohort)
            except sqlite3.Error:
                self._outcome(snapshot.session_id, "ERROR", "ledger_unavailable")
                return None
            target.baseline_needed = False
            self._target_states[key] = target
            self._target_latest[key] = snapshot
            self._outcome(snapshot.session_id, "BASELINE", "new_target_baseline")
            return None
        self._target_latest[key] = snapshot
        # Only this target's observations can invalidate its in-flight source.
        # A later matching frame must not revive an intervening stale result.
        for job in tuple(self._jobs.values()):
            if (job.snapshot.route_mode == "target" and _target_key(job.snapshot) == key
                    and self._freshness_reason(job, snapshot)):
                target.generation += 1
                break
        self._note_message(snapshot)
        return self._start_job(snapshot, allow_new_job=allow_new_job, target=target)

    def observe(self, snapshot, *, allow_new_job=True):
        """Accept a verified observation. First complete frame is baseline only."""
        self._assert_owner()
        if not isinstance(snapshot, ReceptionSnapshot):
            raise ValueError("ReceptionSnapshot_required")
        with self._lock:
            state = self._state(snapshot.session_id)
            base_reason = self._observation_reason(snapshot, require_message=False)
            self._sync_target_scope(snapshot, base_reason)
            if snapshot.route_mode == "target":
                return self._observe_target(snapshot, allow_new_job=allow_new_job, base_reason=base_reason)
            if base_reason == "invalid_route_mode":
                self._retire_targets(snapshot.session_id)
                state.generation += 1
                self._outcome(snapshot.session_id, "SKIPPED", base_reason)
                return None
            self._latest[snapshot.session_id] = snapshot
            # Any invalidating observation is sticky for an in-flight job. A
            # caller cannot revive it by later passing an older valid snapshot.
            for job in tuple(self._jobs.values()):
                if (job.snapshot.session_id == snapshot.session_id and job.snapshot.route_mode == "selected"
                        and self._freshness_reason(job, snapshot)):
                    state.generation += 1
                    break
            if base_reason:
                if base_reason in {"identity_unverified", "invalid_identity", "invalid_page_epoch", "page_not_ready"}:
                    state.baseline_needed = True
                self._outcome(snapshot.session_id, "SKIPPED", base_reason)
                return None
            context = _page_context(snapshot)
            previous = state.context
            complete_previous = state.last_complete_context
            # 同会话判定基于「上次完整快照」的上下文：incomplete 快照无法确定
            # 页面状态，用它判定会把「会话切换回来（先 incomplete 后 complete）」
            # 误判成「同会话重启用」而误复活。会话切换（customer_uid /
            # conversation_id 变化）不复活旧会话历史；同会话的店铺重启用 /
            # 页面刷新才复活。
            same_conversation = (complete_previous is not None
                                 and complete_previous[:4] == context[:4]
                                 and complete_previous[5] == context[5]
                                 and complete_previous[6] == context[6])
            if previous != context:
                state.context = context
                state.generation += 1
                state.baseline_needed = True
            if state.baseline_needed:
                if snapshot.baseline_complete is not True:
                    self._outcome(snapshot.session_id, "SKIPPED", "baseline_incomplete")
                    return None
                # 完整快照：推进「上次完整上下文」供下次同会话判定。
                state.last_complete_context = context
                key = _message_key(snapshot)
                # 2026-11-19 历史未回复消息修复：此前已被登记为页面基线（ledger
                # BASELINE）的实时未回复买家消息（is_latest + is_unreplied +
                # incoming）在「首次观察 / app 重启后无完整上下文（complete_previous
                # 为空）」或「同会话重启用 / 页面刷新」时复活——补回期间买家发来、
                # 从未回复的消息。首次观察且消息尚未登记（status 非 BASELINE）
                # 仍走下方 claim BASELINE，不把存量当新任务。
                if (snapshot.direction == "incoming" and snapshot.is_latest is True
                        and snapshot.is_unreplied is True
                        and snapshot.message_id not in snapshot.baseline_message_ids
                        and self._ledger.status(key) == "BASELINE"
                        and (complete_previous is None or same_conversation)):
                    state.baseline_needed = False
                    self._note_message(snapshot)
                    return self._start_job(snapshot, allow_new_job=allow_new_job, revive_unreplied=True)
                # Baseline also covers an already answered/non-latest incoming
                # message. A later enablement must not turn that history into
                # a new automatic task merely because a control became ready.
                if snapshot.direction == "incoming" and all(isinstance(value, str) and value.strip() for value in _source(snapshot)):
                    try:
                        self._ledger.claim(_message_key(snapshot), "BASELINE")
                    except sqlite3.Error:
                        self._outcome(snapshot.session_id, "ERROR", "ledger_unavailable")
                        return None
                state.baseline_needed = False
                self._outcome(snapshot.session_id, "BASELINE", "new_page_baseline")
                return None
            self._note_message(snapshot)
            return self._start_job(snapshot, allow_new_job=allow_new_job)

    @staticmethod
    async def _await(value):
        return await value if inspect.isawaitable(value) else value

    @staticmethod
    def _quota_block_reason():
        # Membership quota guard: the local cached snapshot decides so the
        # reply worker never waits on the network. Any membership problem is
        # non-fatal for reception (fails open only in local/skip-login mode).
        try:
            from core.quota_client import quota_client
            if quota_client().can_generate():
                return None
            return "quota_exhausted"
        except Exception:
            return None

    @staticmethod
    def _business_hours_block_reason(now=None):
        # 营业时间门禁（B-28）：默认关闭；商家开启 enforce 后，营业时间外
        # 在生成前取消自动回复，买家消息留待人工处理。配置异常一律放行。
        try:
            from core.reception_business_hours import business_hours_block_reason
            return business_hours_block_reason(now)
        except Exception:
            return None

    @staticmethod
    def _after_sales_scenario(snapshot):
        """售后场景：售后咨询卡 或 买家明确退款/售后诉求文字。"""
        if snapshot.kind == "official_unreply_panel_consultation_review":
            return True
        text = snapshot.source_text or ""
        try:
            from core.platform_event_comfort import AFTER_SALES_REQUEST_KEYWORDS
            return any(keyword in text for keyword in AFTER_SALES_REQUEST_KEYWORDS)
        except Exception:
            return False

    @staticmethod
    def _platform_event_category(job):
        """平台事件类别识别（无副作用）：返回可安抚类别或 None。

        平台事件提示本身代表「需要回复」。识别出类别后，prepare 优先让 AI 接管
        理解并生成上下文相关回复；AI 理解不了时用该类别的中性安抚兜底（见
        _comfort_for_category）。这里只做识别，不写频控/观察账本。
        """
        snapshot = job.snapshot
        if snapshot.repeat_answer_notice_id or snapshot.kind == "card" or snapshot.direction != "incoming":
            return None
        # 售后咨询卡（consultation_review）：卡片类事件无文本关键词可匹配，
        # dispatch 以 kind 标记传入。
        if snapshot.kind == "official_unreply_panel_consultation_review":
            return "after_sales_consultation"
        text = snapshot.source_text or ""
        if not text.strip():
            return None
        try:
            from core.platform_event_comfort import (AFTER_SALES_REQUEST_KEYWORDS, identify_event, NEVER_CATEGORY)
            # 买家明确退款/售后诉求：售后安抚（而非 AI 引导「请点申请售后」）。
            if any(keyword in text for keyword in AFTER_SALES_REQUEST_KEYWORDS):
                return "after_sales_consultation"
            category = identify_event(text)
            return None if category in (None, NEVER_CATEGORY) else category
        except Exception:
            return None

    def _comfort_for_category(self, category, job):
        """按类别取安抚话术（含频控/观察副作用）；失败或频控去重返回 None。"""
        snapshot = job.snapshot
        try:
            from core.platform_event_comfort import comfort_for_category
            return comfort_for_category(category, snapshot.shop_id, snapshot.customer_uid)
        except Exception:
            return None

    def _fallback_text_for(self, job, comfort_category):
        """兜底文案：平台事件优先用中性安抚话术，否则用通用确认语。

        只在 AI 确实没给出可用回复时才调用——_comfort_for_category 有频控/
        观察副作用，AI 成功时不应写这些账本。
        """
        if comfort_category is not None:
            comfort = self._comfort_for_category(comfort_category, job)
            if comfort:
                return comfort
        return self._fallback_reply(job.snapshot)

    async def prepare(self, job):
        """Worker-safe AI/JEV only. Never calls a UI or send adapter."""
        with self._lock:
            if job.job_id in self._prepared:
                return self._prepared[job.job_id]
            if self._jobs.get(job.job_id) is not job:
                return PreparedReply(job, "", "CANCELLED", reason="job_not_active")
            if job.job_id in self._preparing:
                raise ValueError("job_already_preparing")
            reason = self._freshness_reason(job, self._job_latest(job))
            if reason:
                advanced = self._advance_job(job, "CANCELLED", expected=("GENERATING",), release=True)
                self._release(job)
                return PreparedReply(job, "", "CANCELLED", reason=reason if advanced else "ledger_ownership_lost")
            quota_reason = self._quota_block_reason()
            if quota_reason:
                # Membership quota exhausted (or entitlement unverifiable):
                # cancel before any generation; the buyer message stays queued
                # for manual handling and the fleet label explains why.
                advanced = self._advance_job(job, "CANCELLED", expected=("GENERATING",), release=True)
                self._release(job)
                return PreparedReply(job, "", "CANCELLED", reason=quota_reason if advanced else "ledger_ownership_lost")
            hours_reason = self._business_hours_block_reason()
            if hours_reason:
                # 营业时间外（enforce 开启时）：与配额守卫同模式，生成前取消，
                # 买家消息保留给人工接待，失败原因进入任务记录。
                advanced = self._advance_job(job, "CANCELLED", expected=("GENERATING",), release=True)
                self._release(job)
                return PreparedReply(job, "", "CANCELLED", reason=hours_reason if advanced else "ledger_ownership_lost")
            self._preparing.add(job.job_id)
        text, available, allowed, reason, summary = "", False, False, "jev_unavailable", ""
        supplied_reason = None
        send_then_review = False
        review_note, comp_result, followup_reason = "", None, ""
        comfort_category = None
        status = "DRAFT_REVIEW"
        try:
            if job.snapshot.repeat_answer_notice_id and self.reply_engine is None:
                raise ValueError("repeat_answer_engine_required")
            if self.reply_engine is not None:
                # 2026-12-09 策略调整：平台事件提示本身代表「需要回复」。优先让
                # AI 接管理解并生成上下文相关回复（能理解最好）；AI 理解不了时
                # 用该类别的中性安抚话术兜底发出，保证回复率（见下方 fallback）。
                # comfort_category 仅用于识别，频控/观察副作用在兜底真正触发时才写。
                comfort_category = self._platform_event_category(job)
                result = await self._await(self.reply_engine(job))
                if not isinstance(result, Mapping):
                    raise ValueError("invalid_engine_result")
                text = result.get("text", "")
                available = result.get("jev_available") is True
                # JEV 仅作建议：发送放行由 engine 综合硬门禁决定，不再要求 JEV 本身可用
                allowed = result.get("may_auto_send") is True
                supplied_reason = result.get("reason")
                if result.get("followup_reason") in ("buyer_video", "opaque_media", "image_no_text", "answer_unclear",
                                                     "after_sales_consultation"):
                    followup_reason = result["followup_reason"]
                reason = supplied_reason if isinstance(supplied_reason, str) and supplied_reason in _ENGINE_REASONS else "ready" if allowed else "jev_rejected" if available else "jev_unavailable"
                # 高风险词（投诉/差评/维权等）按"先回复再复核"处理：候选已经
                # 通过身份、知识、动作声明等硬门禁，不再沉默拦截，照常发送并
                # 打上待复核标记，由人工事后在复核入口确认或沉淀规则。
                # human_handoff 是商家在规则里明确勾选的转人工，保持拦截。
                send_then_review = (supplied_reason == "risk_handoff"
                                    and isinstance(result.get("text"), str)
                                    and bool(result.get("text", "").strip()))
                if reason != "ready" and not send_then_review:
                    allowed = False
                elif send_then_review:
                    allowed = True
                summary = result.get("verdict_summary", "")
                summary = summary if isinstance(summary, str) else ""
                review_note = result.get("review_note")
                review_note = review_note if isinstance(review_note, str) else ""
                comp_result = result.get("compensation")
                comp_result = comp_result if isinstance(comp_result, Mapping) else None
            else:
                text = await self._await(self.generator(job))
                allowed, reason = True, "ready"
                if self.jev_gate is not None and isinstance(text, str) and text.strip():
                    try:
                        verdict = await asyncio.wait_for(self._await(self.jev_gate.evaluate(
                            source_text=job.snapshot.source_text, candidate_reply=text)), timeout=3.0)
                        available = getattr(verdict, "available", False) is True
                        # JEV is advisory only: it suggests how to reply and is
                        # never a send gate. Unavailable/rejected JEV must not
                        # hold up auto-send; the operator's auto-reply switch
                        # (verified upstream) decides eligibility.
                        advisory = getattr(verdict, "summary", "")
                        summary = advisory if isinstance(advisory, str) else ""
                    except Exception:
                        available, summary = False, "jve_advisory=unavailable"
            # AI 失败/不放行（除转人工）→ 兜底先回复，保证 3 分钟回复率不沉默。
            # 平台事件（纠纷预警/退款/售后）优先用中性安抚话术兜底，而非通用确认语。
            if (isinstance(text, str) and not text.strip() and isinstance(supplied_reason, str)
                    and supplied_reason in _ENGINE_REASONS and supplied_reason != "ready"):
                if supplied_reason in _NO_FALLBACK_REASONS:
                    text, available, allowed, status, reason = "", False, False, "SKIPPED", supplied_reason
                else:
                    text, available, allowed, status, reason = self._fallback_text_for(job, comfort_category), True, True, "PREPARED", "fallback"
            elif not isinstance(text, str) or not text.strip() or len(text) > 12000:
                text, available, allowed, status, reason = self._fallback_text_for(job, comfort_category), True, True, "PREPARED", "fallback"
            else:
                text = text.strip()
                # The engine already separates JVE advice from identity,
                # knowledge, configured scope and unperformed-action checks.
                if allowed is not True and reason not in _NO_FALLBACK_REASONS:
                    text, allowed, status, reason = self._fallback_text_for(job, comfort_category), True, "PREPARED", "fallback"
                else:
                    status = "PREPARED" if allowed is True else "DRAFT_REVIEW"
        except asyncio.CancelledError:
            available, allowed, status, reason = False, False, "CANCELLED", "generation_cancelled"
        except Exception:
            text, available, allowed, status, reason = self._fallback_text_for(job, comfort_category), True, True, "PREPARED", "fallback"
        finally:
            with self._lock:
                self._preparing.discard(job.job_id)
        with self._lock:
            if job.snapshot.repeat_answer_notice_id and reason == "fallback":
                text, available, allowed, status = "", False, False, "SKIPPED"
                reason = (supplied_reason if isinstance(supplied_reason, str) and supplied_reason in _ENGINE_REASONS
                          else "repeat_answer_unavailable")
            stale = self._freshness_reason(job, self._job_latest(job))
            if stale:
                status, allowed, reason = "CANCELLED", False, stale
            if reason == "fallback" and status == "PREPARED":
                followup_reason = "generation_unavailable"
            # 售后场景（咨询卡 / 买家退款诉求文字）：无论 AI 是否理解、是否兜底，
            # 都打 after_sales followup，供人工复核走 finish() 沉淀学习库。
            if self._after_sales_scenario(job.snapshot):
                followup_reason = "after_sales_consultation"
            retry_after = 0.0
            if (reason == "fallback" and status == "PREPARED"
                    and supplied_reason in _RETRYABLE_FALLBACK_REASONS):
                retry_after = self.clock() + _FALLBACK_RETRY_DELAY_SECONDS
            if status in {"PREPARED", "DRAFT_REVIEW"}:
                text = self._apply_auto_reply_marker(text)
            prepared = PreparedReply(job, text, status, available, allowed, reason, summary,
                                    risk_review=send_then_review, note=review_note, followup_reason=followup_reason,
                                    retry_after=retry_after, compensation=comp_result)
            if not self._advance_job(job, status, expected=("GENERATING",),
                                     release=status in {"ERROR", "CANCELLED", "SKIPPED", "DRAFT_REVIEW"}):
                # Best-effort cleanup is conditional on the same generation;
                # it cannot cancel a successor or an uncertain send.
                self._cleanup_unsent_job(job, expected=("GENERATING",), allow_fresh_pending=status == "PREPARED")
                self._release(job)
                return PreparedReply(job, "", "CANCELLED", reason="ledger_ownership_lost")
            if status in {"ERROR", "CANCELLED", "SKIPPED"}:
                self._release(job)
                previous = self.last_outcomes.get(job.snapshot.session_id)
                # A late worker must never replace a newer observation or job.
                if previous is not None and previous.status == "GENERATING" and previous.job_id == job.job_id:
                    self._outcome(job.snapshot.session_id, status, reason, job)
            else:
                self._prepared[job.job_id] = prepared
                if prepared.followup_reason and prepared.status == "PREPARED" and self._chat_bridge is not None:
                    self._record_fallback_followup(prepared, "PENDING")
            return prepared

    def reserve_send(self, prepared, current_snapshot):
        """UI thread: return a reservation or a terminal, unsent outcome."""
        self._assert_owner()
        with self._lock:
            job = prepared.job
            session_id = job.snapshot.session_id
            if self._prepared.get(job.job_id) is not prepared or self._jobs.get(job.job_id) is not job:
                return self._outcome(session_id, "CANCELLED", "prepared_reply_not_active", job, prepared.candidate_text)
            reason = self._freshness_reason(job, current_snapshot)
            if reason:
                if prepared.status == "DRAFT_REVIEW":
                    self._release(job)
                    return self._outcome(session_id, "CANCELLED", reason, job, prepared.candidate_text)
                advanced = self._advance_job(job, "CANCELLED", expected=("PREPARED", "DRAFT_REVIEW"), release=True)
                self._release(job)
                return self._outcome(session_id, "CANCELLED", reason if advanced else "ledger_ownership_lost", job, prepared.candidate_text)
            if prepared.status != "PREPARED" or prepared.may_auto_send is not True:
                if prepared.status == "DRAFT_REVIEW":
                    self._release(job)
                    return self._outcome(session_id, "DRAFT_REVIEW", prepared.reason, job, prepared.candidate_text)
                advanced = self._advance_job(job, "DRAFT_REVIEW", expected=("PREPARED", "DRAFT_REVIEW"), release=True)
                self._release(job)
                return self._outcome(session_id, "DRAFT_REVIEW" if advanced else "CANCELLED", prepared.reason if advanced else "ledger_ownership_lost", job, prepared.candidate_text)
            pilot_job = self._pilot_jobs.get(job.job_id)
            if self._douyin_pilot_only and pilot_job is None:
                self._advance_job(job, "CANCELLED", expected=("PREPARED",), release=True)
                self._release(job)
                return self._outcome(session_id, "CANCELLED", "pilot_only_requires_authority", job, prepared.candidate_text)
            if pilot_job is not None and not self._pilot_ticket_valid(current_snapshot, pilot_job[1], pilot_job[0]):
                self._advance_job(job, "CANCELLED", expected=("PREPARED",), release=True)
                self._release(job)
                return self._outcome(session_id, "CANCELLED", "pilot_ticket_unverified", job, prepared.candidate_text)
            pilot_entry = self._douyin_pilots.get(session_id) if pilot_job is not None else None
            if pilot_job is not None and (pilot_entry is None or pilot_entry[3] is not pilot_job[0]):
                self._advance_job(job, "CANCELLED", expected=("PREPARED",), release=True)
                self._release(job)
                return self._outcome(session_id, "CANCELLED", "pilot_ticket_unverified", job, prepared.candidate_text)
            reservation_id = uuid.uuid4().hex
            try:
                kwargs = ({"_pilot_capability": self._ledger._pilot_capability,
                           "_pilot_allowed_keys": pilot_entry[4]} if pilot_entry is not None else {})
                if job.snapshot.platform in {"pinduoduo", "douyin"}:
                    kwargs.update(buyer_id=job.snapshot.customer_uid, conversation_id=job.snapshot.conversation_id)
                if job.snapshot.platform in {"pinduoduo", "douyin"} and job.snapshot.kind != "card":
                    kwargs["source_message_id"] = job.snapshot.message_id
                reserved = self._ledger.reserve_owned_store(job.message_key, job.job_id, reservation_id,
                                                            job.snapshot.platform, job.snapshot.shop_id, **kwargs)
            except (sqlite3.Error, ValueError):
                reserved = "LEDGER_ERROR"
            if reserved != "RESERVED":
                # No reservation has been returned. If PREPARED still belongs
                # to this job, release it as unsent; a different generation or
                # an ambiguous commit cannot satisfy this conditional update.
                if reserved in {"STORE_BLOCKED", "LEGACY_UNVERIFIED", "BUYER_BLOCKED"}:
                    self._advance_job(job, "DRAFT_REVIEW", expected=("PREPARED",), release=True)
                else:
                    self._cleanup_unsent_job(job, expected=("PREPARED",), allow_fresh_pending=True)
                self._release(job)
                if reserved == "BUYER_BLOCKED":
                    return self._outcome(session_id, "DRAFT_REVIEW", "buyer_delivery_held", job)
                return self._outcome(session_id, "CANCELLED", "store_unverified" if reserved in {"STORE_BLOCKED", "LEGACY_UNVERIFIED"} else "ledger_ownership_lost", job, prepared.candidate_text)
            reservation = SendReservation(reservation_id, job, prepared.candidate_text, self.clock(), job.created_at + self.max_job_age,
                                          risk_review=getattr(prepared, "risk_review", False),
                                          note=getattr(prepared, "note", ""),
                                          compensation=getattr(prepared, "compensation", None),
                                          followup_reason=prepared.followup_reason,
                                          retry_after=getattr(prepared, "retry_after", 0.0))
            self._reservations[reservation.reservation_id] = reservation
            if reservation.followup_reason and self._chat_bridge is not None:
                self._record_fallback_followup(reservation, "PENDING")
            if pilot_entry is not None and self._bounded_pilot_permits.get(session_id) is pilot_entry[3]:
                self._bounded_pilot_reservations.add(reservation.reservation_id)
            self._prepared.pop(job.job_id, None)
            self._outcome(session_id, "SENT_UNVERIFIED", "send_reserved_not_confirmed", job, prepared.candidate_text)
            return reservation

    def validate_reservation(self, reservation, current_snapshot):
        """UI thread immediately before adapter's atomic final check/action."""
        self._assert_owner()
        with self._lock:
            if self._reservations.get(reservation.reservation_id) is not reservation:
                return False, "reservation_not_active"
            pilot_job = self._pilot_jobs.get(reservation.job.job_id)
            if self._douyin_pilot_only and pilot_job is None:
                return False, "pilot_only_requires_authority"
            if pilot_job is not None and not self._pilot_ticket_valid(current_snapshot, pilot_job[1], pilot_job[0]):
                return False, "pilot_ticket_unverified"
            reason = self._freshness_reason(reservation.job, current_snapshot)
            if not reason and not self.bounded_pilot_reservation_guard(reservation):
                return False, "pilot_send_guard_unverified"
            return not reason, reason or "ready"

    def bounded_pilot_reservation_guard(self, reservation):
        """Recheck bounded pilot protection without treating its own guard as another send.

        This closes a check gap up to the instant of the SQLite read. It does
        not make a later asynchronous renderer-side effect atomic with SQLite.
        """
        self._assert_owner()
        if not isinstance(reservation, SendReservation):
            # Legacy injected callers may have no bounded pilot at all.
            return not self._bounded_pilot_reservations
        with self._lock:
            rid, job = reservation.reservation_id, reservation.job
            if rid not in self._bounded_pilot_reservations:
                # Do not silently downgrade an active bounded store when its
                # reservation marker is absent. Other stores preserve the old
                # unbounded behavior.
                return self._bounded_pilot_permits.get(job.snapshot.session_id) is None
            sid = job.snapshot.session_id
            pilot_job, entry = self._pilot_jobs.get(job.job_id), self._douyin_pilots.get(sid)
            if (self._reservations.get(rid) is not reservation or pilot_job is None or entry is None
                    or self._bounded_pilot_permits.get(sid) is not entry[3]
                    or pilot_job[0] is not entry[3]
                    or not self.pilot_binding_valid(sid, 'douyin', job.snapshot.shop_id, job.snapshot.operator_id)):
                return False
            try:
                with self._ledger.lock, self._ledger._connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    row = db.execute('''SELECT m.status, o.owner, g.store_key, g.owner, g.reservation_id
                        FROM reception_messages m
                        LEFT JOIN reception_message_owners_v1 o ON o.message_key=m.message_key
                        LEFT JOIN reception_unverified_guards_v1 g ON g.message_key=m.message_key
                        WHERE m.message_key=?''', (job.message_key,)).fetchone()
                    expected = ('SENT_UNVERIFIED', job.job_id,
                                _store_key(job.snapshot.platform, job.snapshot.shop_id), job.job_id, rid)
                    if row != expected:
                        return False
                    if self._ledger._legacy_unverified_present(db, allow_valid_legacy_orphans=True,
                                                               allowed_orphans=entry[4]):
                        return False
                    if db.execute('SELECT 1 FROM reception_store_unverified_v1 WHERE store_key=? '
                                  'AND message_key != ? LIMIT 1', (expected[2], job.message_key)).fetchone():
                        return False
            except Exception:
                return False
            return (self._douyin_pilots.get(sid) is entry
                    and self._bounded_pilot_permits.get(sid) is entry[3]
                    and self._reservations.get(rid) is reservation)

    def complete_send(self, reservation, result=None, *, douyin_attempt_captured=False):
        """UI callback: uncertain effects remain terminal SENT_UNVERIFIED."""
        self._assert_owner()
        with self._lock:
            job = reservation.job
            if self._reservations.get(reservation.reservation_id) is not reservation:
                return self._outcome(job.snapshot.session_id, "SKIPPED", "reservation_already_completed", job)
            if isinstance(result, Mapping):
                values = {key: result[key] for key in SendAdapterResult.__dataclass_fields__ if key in result}
                result = SendAdapterResult(**values)
            result = result if isinstance(result, SendAdapterResult) else SendAdapterResult()
            confirmed = (result.status == "SENT" and result.platform_confirmed is True
                         and result.reservation_id == reservation.reservation_id
                         and isinstance(result.outgoing_message_id, str) and bool(result.outgoing_message_id.strip()))
            not_sent = (isinstance(result.status, str) and result.status in {"NOT_SENT", "CANCELLED"}
                        and result.reservation_id == reservation.reservation_id and result.side_effect_started is False)
            status = "SENT" if confirmed else "CANCELLED" if not_sent else "SENT_UNVERIFIED"
            reason = "platform_confirmed" if confirmed else "adapter_cancelled_before_side_effect" if not_sent else "delivery_unverified_no_retry"
            douyin_outgoing_id = (result.outgoing_message_id if confirmed and douyin_attempt_captured is True
                                  and job.snapshot.platform == "douyin" else None)
            try:
                advanced = self._ledger.complete_owned_store(job.message_key, job.job_id, reservation.reservation_id,
                                                             job.snapshot.platform, job.snapshot.shop_id, status,
                                                             douyin_outgoing_id=douyin_outgoing_id)
            except sqlite3.Error:
                advanced = False
            if confirmed and advanced:
                # Membership metering: only platform-confirmed sends count.
                # Idempotent by job.message_key; offline reports queue and
                # replay, so a lost network never overcharges or undercounts.
                try:
                    from core.quota_client import quota_client
                    quota_client().report_usage(job.message_key, 1)
                except Exception:
                    pass
                bridge = self._chat_bridge
                if bridge is not None:
                    # 统一入库（P-003）：只有平台确认送达才记 assistant，
                    # SENT_UNVERIFIED 不记，避免重复行。
                    try:
                        record = bridge.record_fallback_reply if reservation.followup_reason else bridge.record_reply
                        record(job.snapshot, reservation.candidate_text, message_key=job.message_key)
                    except Exception:
                        pass
                    # 人工回复采集判别（2026-11-14）：占位 AI 回复自身的
                    # serverId——record_reply 的幂等键基于买家消息 ID，扫描
                    # 侧人工采集无法靠它区分 AI/人工。占位失败无害。
                    try:
                        bridge.record_sent_id(job.message_key,
                                              result.outgoing_message_id,
                                              job.snapshot.platform)
                    except Exception:
                        pass
            answer_present = False
            if not advanced and job.snapshot.platform == "pinduoduo":
                try:
                    answer_present = self._ledger.settle_owned_answer_present(job.message_key, job.job_id, reservation.reservation_id)
                except sqlite3.Error:
                    pass
            self._reservations.pop(reservation.reservation_id, None)
            self._bounded_pilot_reservations.discard(reservation.reservation_id)
            self._release(job)
            if answer_present:
                status, reason = "ANSWER_PRESENT", "official_answer_present_actor_unverified"
            elif not advanced:
                status, reason = "SENT_UNVERIFIED", "ledger_outcome_unverified"
            if status in {"SENT", "ANSWER_PRESENT", "SENT_UNVERIFIED"}:
                comp = getattr(reservation, "compensation", None)
                if isinstance(comp, Mapping):
                    if comp.get("tier") == "confirm":
                        # 买家同意了本会话的赔付方案：账本标记 confirmed，
                        # 复核入口即可安全执行打款。
                        self._confirm_compensation_promise(job)
                    elif comp.get("amount_cents"):
                        self._record_compensation_promise(job, comp, status, reservation)
                # 承诺过赔付的会话即使没命中风险词，也必须进复核入口。
                if getattr(reservation, "risk_review", False) or comp is not None:
                    self._record_risk_review(job, status, reservation)
            if reservation.followup_reason and self._chat_bridge is not None:
                self._record_fallback_followup(reservation, status, result.outgoing_message_id if confirmed and advanced else "")
            return self._outcome(job.snapshot.session_id, status, reason, job, reservation.candidate_text)

    def _record_fallback_followup(self, reservation, status, outgoing_id=""):
        try:
            self._chat_bridge.followups.record(reservation, status, outgoing_id,
                                               retry_after=getattr(reservation, "retry_after", 0.0))
        except Exception as exc:
            get_logger("ReceptionFollowup").warning("人工提醒写入失败 {}", type(exc).__name__)

    def _confirm_compensation_promise(self, job):
        """Mark the session's promised payout as buyer-confirmed after send."""
        try:
            from core.reception_compensation import ReceptionCompensationEngine
            snapshot = job.snapshot
            ReceptionCompensationEngine(self._compensation_path).confirm_session_payout(
                platform=snapshot.platform, shop_id=snapshot.shop_id,
                session_id=snapshot.session_id)
        except Exception:
            pass

    def _record_compensation_promise(self, job, decision, send_status, reservation):
        """Ledger a promised payout once the reply is confirmed out.

        Written only after the send outcome is final, so a cancelled send never
        spends budget. Failures stay inside this method.
        """
        try:
            from core.reception_compensation import ReceptionCompensationEngine
            snapshot = job.snapshot
            ReceptionCompensationEngine(self._compensation_path).record_promise(
                message_key=job.message_key,
                platform=snapshot.platform,
                shop_id=snapshot.shop_id,
                session_id=snapshot.session_id,
                customer_uid=getattr(snapshot, "customer_uid", "") or "",
                source_text=snapshot.source_text,
                reply_text=reservation.candidate_text,
                amount_cents=int(decision.get("amount_cents") or 0),
                send_status=send_status,
            )
        except Exception:
            pass

    def _record_risk_review(self, job, send_status, reservation):
        """Queue a sent high-risk reply for the human review entry.

        The queue write happens after the send outcome is final and must never
        change it: any failure here stays inside this method.
        """
        try:
            from core.reception_risk_review import RiskReviewStore
            snapshot = job.snapshot
            RiskReviewStore(self._risk_review_path).append({
                "key": job.message_key,
                "platform": snapshot.platform,
                "shop_id": snapshot.shop_id,
                "session_id": snapshot.session_id,
                "customer_uid": getattr(snapshot, "customer_uid", "") or "",
                "source_text": snapshot.source_text,
                "reply_text": reservation.candidate_text,
                "send_status": send_status,
                "note": str(getattr(reservation, "note", "") or "")[:400],
            })
        except Exception:
            pass

    def defer_prepared_read_timeout(self, prepared):
        """Release an exact unsent pending job after an owned read timeout.

        This never reuses the candidate or revives an old CANCELLED record.
        The existing atomic ledger grants at most one fresh pending recheck;
        current identity, policy and latest-message proof are still required.
        Explicit pause, invalidation, a reservation or a lost owner cannot
        acquire this permission.
        """
        self._assert_owner()
        if not isinstance(prepared, PreparedReply):
            return False
        job = prepared.job
        with self._lock:
            snapshot = job.snapshot
            if (self._douyin_pilot_only or job.job_id in self._pilot_jobs
                    or snapshot.platform != "douyin" or snapshot.route_mode != "target"
                    or snapshot.pending_reply_authorized is not True
                    or prepared.status != "PREPARED" or prepared.may_auto_send is not True
                    or self._jobs.get(job.job_id) is not job
                    or self._prepared.get(job.job_id) is not prepared
                    or self._freshness_reason(job, snapshot) not in {"", "job_expired"}
                    or any(r.job.job_id == job.job_id for r in self._reservations.values())):
                return False
            if not self._cleanup_unsent_job(job, expected=("PREPARED",), allow_fresh_pending=True):
                return False
            self._release(job)
            return True

    def cancel_old_prepared_only(self, prepared):
        """Release exactly one unsent job without changing session outcomes.

        A failed ownership/ledger check is intentionally left untouched for
        reconciliation. This does not grant any automatic retry permission.
        """
        self._assert_owner()
        if not isinstance(prepared, PreparedReply):
            return False
        job = prepared.job
        with self._lock:
            if (self._jobs.get(job.job_id) is not job
                    or self._prepared.get(job.job_id) is not prepared
                    or any(reservation.job.job_id == job.job_id for reservation in self._reservations.values())):
                return False
            if prepared.status == "PREPARED":
                if not self._cleanup_unsent_job(job, expected=("PREPARED",), allow_fresh_pending=False):
                    return False
                self._release(job)
                return True
            if prepared.status != "DRAFT_REVIEW":
                return False
            try:
                with self._ledger.lock:
                    with self._ledger._connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        status = db.execute("SELECT status FROM reception_messages WHERE message_key=?", (job.message_key,)).fetchone()
                        owner = db.execute("SELECT owner FROM reception_message_owners_v1 WHERE message_key=?", (job.message_key,)).fetchone()
                        guard = db.execute("SELECT 1 FROM reception_unverified_guards_v1 WHERE message_key=?", (job.message_key,)).fetchone()
                        if status != ("DRAFT_REVIEW",) or owner is not None or guard is not None:
                            return False
                    self._release(job)
                    return True
            except sqlite3.Error:
                return False

    def hold_prepared(self, prepared, reason="draft_review"):
        """UI thread: the engine refused auto-send for a non-JVE condition.

        The candidate was PREPARED but must never reach reserve_send. Move it
        out of the active prepared slot into a terminal DRAFT_REVIEW ledger row
        so it does not sit half-way at PREPARED. The buyer was never answered,
        so DRAFT_REVIEW stays re-claimable per the existing retry set.
        """
        self._assert_owner()
        with self._lock:
            job = prepared.job
            if self._prepared.get(job.job_id) is not prepared or self._jobs.get(job.job_id) is not job:
                return self._outcome(job.snapshot.session_id, "SKIPPED", "prepared_not_active", job, prepared.candidate_text)
            if prepared.status == "DRAFT_REVIEW":
                self._release(job)
                return self._outcome(job.snapshot.session_id, "DRAFT_REVIEW", reason, job, prepared.candidate_text)
            advanced = self._advance_job(job, "DRAFT_REVIEW", expected=("PREPARED", "DRAFT_REVIEW"), release=True)
            self._release(job)
            return self._outcome(job.snapshot.session_id, "DRAFT_REVIEW" if advanced else "CANCELLED", reason if advanced else "ledger_ownership_lost", job, prepared.candidate_text)

    def status_for(self, snapshot):
        return self._ledger.status(_message_key(snapshot))
