"""Bounded current unanswered scans feeding the original store scheduler.

The read time is a proof timestamp, never the message creation time or a wire
receipt. Construction/startup cannot enable a store or select any customer.
"""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import time

from loguru import logger

from core.reception_ingress import _identifier, _scope_reason
from core.reception_auto_reply import CARD_SIGNOFF
from core.reception_store_dispatch import StorePendingCandidate, StoreMessageRef
from ui.store_trace import store_trace

SOURCE = Path(__file__).resolve().parents[1] / "core/reception_douyin_pending.js"
_TARGET_SOURCE = SOURCE.with_name("reception_douyin_target.js")
_RESULT = frozenset({"schema_version", "platform", "source", "readonly", "can_send", "status",
                     "account_verified", "document_matches", "candidates", "diagnostics", "system_cards",
                     "watchdog", "stuck", "card_replies", "agent_tails", "human_replies",
                     "next_cursor", "scanned_count", "total_count", "skipped"})
_RESULT_WITH_CLOSURES = _RESULT | {"closed_conversations"}
_REF = frozenset({"shop_id", "buyer_id", "conversation_id", "message_id"})
PENDING_MESSAGE_EVIDENCE_REASONS = {
    "PENDING_MESSAGE_ID_UNVERIFIED": "消息编号未核实",
    "PENDING_MESSAGE_SCOPE_UNVERIFIED": "店铺或会话归属未核实",
    "PENDING_MESSAGE_STATE_UNVERIFIED": "平台消息状态未核实",
    "PENDING_MESSAGE_SENDER_UNVERIFIED": "买家发送者未核实",
    "PENDING_MESSAGE_BODY_UNVERIFIED": "消息正文未核实",
    "PENDING_MESSAGE_ROLE_UNVERIFIED": "发送方角色未核实",
}
PENDING_READ_DIAGNOSTICS = frozenset(PENDING_MESSAGE_EVIDENCE_REASONS) | frozenset({
    "PENDING_LATEST_UNVERIFIED", "PENDING_CONVERSATION_UNVERIFIED",
    "PENDING_UNSUPPORTED_TYPE", "PENDING_MESSAGE_UNVERIFIED", "PENDING_HISTORY_UNVERIFIED",
    "PENDING_HISTORY_REQUESTED", "PENDING_HISTORY_LOADING",
    "PENDING_HISTORY_LIMIT", "PENDING_MESSAGE_AMBIGUOUS", "PENDING_SYSTEM_TAIL_UNVERIFIED"})
PENDING_DIAGNOSTICS = PENDING_READ_DIAGNOSTICS | frozenset({"PENDING_ACCOUNT_UNVERIFIED", "PENDING_CACHE_NOT_READY",
    "PENDING_BATCH_LIMIT", "PENDING_BUDGET_EXCEEDED", "PENDING_STATE_CHANGED", "PENDING_RESULT_UNVERIFIED"})
PENDING_SKIP_COUNTS = frozenset({"inactive", "conversation_unverified", "latest_unverified", "not_buyer",
    "unsupported_type", "message_unverified", "history_unverified", "history_limit", "message_ambiguous", "system_tail_unverified"})
PENDING_ADMISSION_BLOCKERS = {
    "OBLIGATION_NEEDS_HUMAN": "需人工复核",
    "OBLIGATION_AWAITING_CONFIRMATION": "已有发送待确认",
    "OBLIGATION_AWAITING_BUYER_RECEIPT": "同一买家的旧回复等待核验",
    "OBLIGATION_RETRY_WAIT": "等待下一次重试",
    "OBLIGATION_CLOSED": "已有结案记录",
    "OBLIGATION_MESSAGE_CHANGED": "等待核对更新的消息",
    "OBLIGATION_LEDGER_UNAVAILABLE": "回复账本暂不可用",
    "PENDING_PROOF_EXPIRED": "待回复核验已超时",
    "PENDING_FOCUS_RETRY_EXHAUSTED": "选客正在退避",
    "PENDING_CONTEXT_UNVERIFIED": "店铺或页面需要重新核对",
    "PENDING_TARGET_BUSY": "当前会话正在处理",
    "PENDING_QUEUE_BUSY": "等待派发队列腾出空间",
    "OTHER": "其他提交限制",
}
_MAX_CACHE_ENTRIES = 1000000
_MAX_WATCHDOG_HISTORY = 64
_MAX_EXTRA_BATCH_SUBMISSIONS = 8 + 8  # 卡片尾、客服尾
_MAX_SENDER_REVIEW_ANCHORS = 8

_VERIFY_SENDER_HISTORY = r"""
const batch=scan(cfg,account);
if(batch.status!=='READ'||batch.account_verified!==true||batch.document_matches!==true)return batch;
const wanted=batch.candidates.filter(row=>review.some(([conv,id])=>conv===row.conversation_id&&id===row.message_id));
if(!wanted.length)return batch;
// At most one extra owned-model read per scan, with no SDK history pull.
const row=wanted[cfg.historyOffset%wanted.length];
const binding={shop_id:cfg.shopId,operator_id:cfg.operatorId,buyer_id:row.buyer_id,
    conversation_id:row.conversation_id,document_epoch:cfg.documentEpoch,source_message_id:row.message_id};
try{
    const snapshot=target({platform:'douyin',profile:{send_protocol:'native_sdk_v1',
        read_only:true,allow_send:false,sdk_target:binding}},'snapshot',account);
    const anchor=snapshot.messages.indexOf(snapshot.latest_inbound);
    if(snapshot.position_proof?.verified_sender_history===true&&snapshot.read_only===true&&
        snapshot.account_identity_verified===true&&snapshot.replyable===true&&snapshot.diagnostics.length===0&&
        snapshot.identity.shop_id===binding.shop_id&&snapshot.identity.operator_id===binding.operator_id&&
        snapshot.identity.customer_id===binding.buyer_id&&snapshot.identity.conversation_id===binding.conversation_id&&
        snapshot.baseline.document_epoch===binding.document_epoch&&snapshot.latest_inbound?.message_id===row.message_id&&
        anchor>=0&&!snapshot.messages.slice(anchor+1).some(message=>message.direction==='outbound'))
        batch.verified_sender_history=[row.message_id];
}catch{
    // A redraw or a failed extra proof cannot discard the ordinary scan.
}
return batch;
"""


def _page_span_ok(raw, cursor):
    next_cursor, scanned, total = raw["next_cursor"], raw["scanned_count"], raw["total_count"]
    if (type(next_cursor) is not int or type(scanned) is not int or type(total) is not int
            or not 0 <= scanned <= min(32, total) or not 0 <= total <= _MAX_CACHE_ENTRIES):
        return False
    if total == 0:
        return next_cursor == 0
    end = cursor % total + scanned
    return scanned > 0 and end <= total and next_cursor == (0 if end == total else end)


def _closed_conversations_ok(raw):
    closed = raw.get("closed_conversations", [])
    return (type(closed) is list and len(closed) <= raw["skipped"]["inactive"]
            and all(_identifier(conv) for conv in closed) and len(set(closed)) == len(closed)
            and all(type(row) is not dict or row.get("conversation_id") not in closed
                    for field in ("candidates", "card_replies", "agent_tails") for row in raw[field]))


def pending_submission_summary(batch):
    """Validate the last completed batch, including optional legacy snapshots."""
    candidates = batch.get("candidate_count")
    count = batch.get("last_submission_count", candidates)
    blocked = batch.get("last_blocked_count")
    reasons = batch.get("last_blocked_reasons")
    if (type(candidates) is not int or not 0 <= candidates <= 32
            or type(count) is not int or not candidates <= count <= candidates + _MAX_EXTRA_BATCH_SUBMISSIONS
            or type(blocked) is not int or not 0 <= blocked <= count):
        return None
    if "last_submission_count" not in batch and "last_blocked_reasons" not in batch:
        return count, blocked, {}
    if ("last_submission_count" not in batch or type(reasons) is not dict
            or len(reasons) > len(PENDING_ADMISSION_BLOCKERS)
            or any(type(key) is not str or key not in PENDING_ADMISSION_BLOCKERS
                   or type(value) is not int or not 1 <= value <= blocked for key, value in reasons.items())
            or sum(reasons.values()) != blocked):
        return None
    return count, blocked, reasons


def _system_cards_ok(rows):
    """Bounded platform-template descriptors only (scene/template names, or a
    short head of a role-4 platform text). Customer content never qualifies."""
    if type(rows) is not list or len(rows) > 4:
        return False
    for row in rows:
        if type(row) is not dict:
            return False
        if row.get("t") == "card":
            if set(row) != {"t", "scene", "tpl"}:
                return False
            values = (row["scene"], row["tpl"])
        elif row.get("t") == "text":
            if set(row) != {"t", "head"}:
                return False
            values = (row["head"],)
        else:
            return False
        if any(type(value) is not str or len(value) > 64 for value in values):
            return False
    return True


def _watchdog_ok(rows):
    """超时未回复巡查行：仅消息形态（会话前缀/角色/类型/内容头 16 字），
    用于排查"平台计入回复率但扫描器无法候选"的会话。客户完整内容与
    身份不入内。m=锚点消息 id（2026-11-26 人工介入弹窗「点击直达会话」
    的数据前提；旧页面 reader 无 m 的行仍合法）。"""
    if type(rows) is not list or len(rows) > 8:
        return False
    for row in rows:
        if type(row) is not dict or set(row) not in ({"c", "r", "t", "h"},
                                                     {"c", "r", "t", "h", "m"}):
            return False
        if any(type(value) is not str for value in row.values()):
            return False
        if len(row["c"]) > 16 or len(row["r"]) > 4 or len(row["t"]) > 8 or len(row["h"]) > 24:
            return False
        if "m" in row and len(row["m"]) > 24:
            return False
    return True


def _stuck_ok(rows):
    """平台侧积压标记行：被关闭/他人接待跳过、但尾部仍是买家消息的会话。
    只含会话前缀与标记，不含任何内容。"""
    if type(rows) is not list or len(rows) > 16:
        return False
    for row in rows:
        if type(row) is not dict or set(row) != {"c", "s"}:
            return False
        if type(row["c"]) is not str or not row["c"] or len(row["c"]) > 16:
            return False
        if row["s"] not in {"closed", "chatting"}:
            return False
    return True


def _card_replies_ok(rows):
    """系统卡尾收尾候选：会话级身份恒合法，message_id 指向最后一条买家消息
    （聚焦锚点，恒为合法 id）。只做身份与形态校验，不承载客户内容。"""
    if type(rows) is not list or len(rows) > 8:
        return False
    for row in rows:
        if type(row) is not dict or set(row) != {"conversation_id", "buyer_id", "message_id"}:
            return False
        if (not _identifier(row["conversation_id"]) or not _identifier(row["buyer_id"])
                or not _identifier(row["message_id"])):
            return False
    return True


def _agent_tails_ok(rows):
    """客服尾主动收尾候选：会话级身份恒合法，message_id 指向最后一条买家消息
    （聚焦锚点，恒为合法 id）。只做身份与形态校验，不承载客户内容。"""
    if type(rows) is not list or len(rows) > 8:
        return False
    for row in rows:
        if type(row) is not dict or set(row) != {"conversation_id", "buyer_id", "message_id"}:
            return False
        if (not _identifier(row["conversation_id"]) or not _identifier(row["buyer_id"])
                or not _identifier(row["message_id"])):
            return False
    return True


def _human_replies_ok(rows):
    """人工回复采集行（2026-11-14）：客服尾消息的 serverId+文本。只做形态
    校验（身份 id + 有界文本），AI/人工判别与入库在桥（幂等占位）。"""
    if type(rows) is not list or len(rows) > 16:
        return False
    for row in rows:
        if type(row) is not dict or set(row) != {"conversation_id", "message_id", "content"}:
            return False
        if not _identifier(row["conversation_id"]) or not _identifier(row["message_id"]):
            return False
        if type(row["content"]) is not str or not row["content"].strip():
            return False
        if len(row["content"]) > 2000:
            return False
    return True


def build_pending_script(scope, *, cursor=0, history_offset=0, reader_source=None, account_script=None,
                         signoff_text=CARD_SIGNOFF, sender_review_anchors=()):
    """Build a page read, with history_offset counting completed scan sweeps."""
    if type(cursor) is not int or not 0 <= cursor < _MAX_CACHE_ENTRIES:
        raise ValueError("pending_cursor_unverified")
    if type(history_offset) is not int or not 0 <= history_offset < 2**53:
        raise ValueError("pending_history_offset_unverified")
    if _scope_reason(scope) or scope.platform != "douyin":
        raise ValueError("pending_scope_unverified")
    prefix, separator, document = scope.document_epoch.partition(":")
    if not separator or not prefix.isdecimal() or not document or len(document) > 32:
        raise ValueError("pending_document_unverified")
    if account_script is None:
        from core.reception_dom import build_account_identity_script
        account_script = build_account_identity_script("douyin")
    cfg = {"shopId": scope.shop_id, "operatorId": scope.operator_id, "documentEpoch": document,
           "cursor": cursor, "historyOffset": history_offset, "historyOffsetUnit": "sweep", "diagnosticsVersion": 1,
           "observeClosed": True, "messageEvidenceDetails": True, "signoff_text": signoff_text}
    source = SOURCE.read_text("utf-8") if reader_source is None else reader_source
    if sender_review_anchors:
        if (type(sender_review_anchors) is not tuple or len(sender_review_anchors) > _MAX_SENDER_REVIEW_ANCHORS
                or any(type(item) is not tuple or len(item) != 2 or not all(_identifier(v) for v in item)
                       for item in sender_review_anchors)):
            raise ValueError("pending_sender_review_anchors_invalid")
        return ("/* current_official_pending_reply */((cfg,account,scan,target,review)=>{"
                + _VERIFY_SENDER_HISTORY + "})(" + json.dumps(cfg, ensure_ascii=True)
                + ",()=>" + account_script + ",(" + source + "),(" + _TARGET_SOURCE.read_text("utf-8") + "),"
                + json.dumps(sender_review_anchors, ensure_ascii=True) + ");")
    return "/* current_official_pending_reply */(" + source + ")(" + json.dumps(cfg, ensure_ascii=True) + ",()=>" + account_script + ");"


def _env_positive_float(name, default):
    """Operator override for a cadence; an unusable value keeps the default."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) and value > 0 else default


class PendingReplyScanner:
    # Measured pending probes take 1.8-5.7s (see pending_scan_probe callback and
    # timeout entries in logs/app.log). A 5s read budget expired ordinary reads
    # and pushed the store into READ_TIMEOUT, which callers treat like
    # UNVERIFIED and which marks the store receive-unverified -- a process-level
    # mark with no clearing path. Keep the budget clear of the measured
    # duration; the check below only requires a positive finite value.
    def __init__(self, runtime, *, clock=time.monotonic, interval=None, read_timeout=20.0,
                 chat_bridge=None):
        # 15s suits a normally loaded machine. On a host where page probes
        # stretch out, the gap between scans can be widened without a code
        # change; the shipped default must stay exactly the measured one.
        interval = _env_positive_float("VUTIDE_PENDING_SCAN_INTERVAL",
                                       15.0 if interval is None else interval)
        for value in (interval, read_timeout):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("pending_scan_limit_invalid")
        if not all(callable(getattr(runtime, name, None)) for name in ("pending_context", "submit_pending")):
            raise ValueError("pending_runtime_contract_required")
        self.runtime, self.clock, self.interval, self.read_timeout = runtime, clock, interval, read_timeout
        # 人工回复采集桥（2026-11-14）：None 时采集为空操作，不影响扫描。
        self.chat_bridge = chat_bridge
        self._pending, self._next, self._metadata = {}, {}, {}
        self._last_reads, self._next_due_check = {}, {}
        self._cursors, self._cursor_contexts = {}, {}
        # (Verified store binding, next page, completed sweeps). These are
        # positions only. Every request gets fresh proof from its owned page.
        self._scan_progress = {}
        self._read_versions = {}
        self._disposed, self._next_tick = False, 0.0
        # 主动收尾：客服尾连续扫描轮次计数（会话级）。达到阈值才补发收尾语，
        # 避免客服刚回复就立即补发。默认 120 轮 × 15s ≈ 30 分钟。
        self._agent_tail_counts = {}
        # 2026-11-14 队列结案：系统卡尾收尾候选（kind='card'）在派发不活跃
        # 的店铺上会永久挂队（调度器只在派发轮询时过期条目，不轮询就永远
        # 占位，且每次扫描重新入队——观测实况 queued=1 挂 2.8 小时）。同一
        # 会话的卡尾超过 TTL 仍未被消费，即定性为无需收尾，停止重复提交；
        # 可见性由 watchdog 行保持，派发恢复后新扫描自然重新入队。
        self._card_job_seen = {}
        # First observation of each reminder for the same bound store. A
        # different page in the loaded cache does not resolve that reminder.
        self._watchdog_seen = {}
        try:
            self._card_job_ttl = max(60.0, float(os.environ.get("RECEPTION_CARD_JOB_TTL_SECONDS", "1800")))
        except ValueError:
            self._card_job_ttl = 1800.0
        try:
            self._agent_tail_threshold = max(1, int(os.environ.get("PDD_AGENT_TAIL_ROUNDS", "120")))
        except ValueError:
            self._agent_tail_threshold = 120
        # A sampled request gets an anonymous process-local serial, never a
        # platform/session identifier. Logging is best effort and rate limited.
        self._diag_serial = 0
        self._diag_next_sample = 0.0
        self._diag_next_timeout = 0.0
        self._diag_window_started = None
        self._diag_window_count = 0

    @staticmethod
    def _scan_owner(scope):
        return scope.platform, scope.shop_id, scope.operator_id

    @staticmethod
    def _diag_ms(value):
        return int(min(600000, max(0, value * 1000)))



    def _diag_log(self, event, pending, now, tick_late=0.0):
        try:
            if self._diag_window_started is None or now - self._diag_window_started >= 60.0:
                self._diag_window_started = now
                self._diag_window_count = 0
            if self._diag_window_count >= 5:
                return
            self._diag_window_count += 1
            logger.info("pending_scan_probe event={} sample={} elapsed_ms={} tick_late_ms={}",
                        event, pending["diag_serial"], self._diag_ms(now - pending["started"]),
                        self._diag_ms(max(pending["diag_tick_late"], tick_late)))
        except Exception:
            pass  # Diagnostics never control the reception state machine.

    def metadata(self, sid):
        return copy.deepcopy(self._metadata.get(sid, {"phase": "OFF", "candidate_count": 0, "queued_total": 0,
            "read_count": 0, "blocked_count": 0, "last_blocked_count": None, "scanned_count": 0, "can_send": False,
            "diagnostics": [], "skipped": {}, "system_cards": [], "watchdog": [], "stuck": [],
            "card_replies": [], "agent_tails": [], "total_count": 0, "card_jobs_closed": 0,
            "watchdog_clock": 0.0}))

    def _state(self, sid, phase, **fields):
        if self._disposed:
            return
        state = self.metadata(sid)
        if phase not in {"READY", "PARTIAL"}:
            state["last_blocked_count"] = None
            state.pop("last_submission_count", None)
            state.pop("last_blocked_reasons", None)
        state.update(phase=phase, **fields)
        self._metadata[sid] = state

    def tick(self):
        if self._disposed:
            return
        now = self.clock()
        if type(now) not in (float, int) or not math.isfinite(now) or now < self._next_tick:
            return
        tick_late = max(0.0, now - self._next_tick) if self._next_tick else 0.0
        self._next_tick = now + 1.0
        for sid, pending in tuple(self._pending.items()):
            pending["diag_tick_late"] = max(pending["diag_tick_late"], tick_late)
            if now - pending["started"] >= self.read_timeout:
                if pending["diag_sampled"]:
                    self._diag_log("timeout", pending, now, tick_late)
                elif now >= self._diag_next_timeout:
                    self._diag_next_timeout = now + 60.0
                    self._diag_log("timeout_unsampled", pending, now, tick_late)
                # A logging callback can re-enter the scanner. Expire only
                # the request observed before logging, never its successor.
                if self._pending.get(sid) is not pending:
                    continue
                self._pending.pop(sid, None)
                self._state(sid, "READ_TIMEOUT", candidate_count=0)
        for sid in tuple(self._scan_progress):
            if sid not in self.runtime._runs:
                self._scan_progress.pop(sid, None)
                self._cursor_contexts.pop(sid, None)
                self._watchdog_seen.pop(sid, None)
        for sid, run in tuple(self.runtime._runs.items()):
            if not run.enabled:
                self._read_versions[sid] = self._read_versions.get(sid, 0) + 1
                self._pending.pop(sid, None)
                self._cursors.pop(sid, None)
                self._cursor_contexts.pop(sid, None)
                self._next.pop(sid, None)
                self._state(sid, "OFF", candidate_count=0, scanned_count=0)
                continue
            # One store's unavailable context must not starve later stores.
            # Context lookup can also synchronously re-enter; on failure do
            # not discard a newer read or a replacement run.
            previous_pending = self._pending.get(sid)
            previous_version = self._read_versions.get(sid, 0)
            try:
                context = self.runtime.pending_context(sid)
            except Exception:
                if (not self._disposed and self.runtime._runs.get(sid) is run
                        and self._pending.get(sid) is previous_pending
                        and self._read_versions.get(sid, 0) == previous_version):
                    self._read_versions[sid] = previous_version + 1
                    self._pending.pop(sid, None)
                    self._cursors.pop(sid, None)
                    self._cursor_contexts.pop(sid, None)
                    self._next.pop(sid, None)
                    self._state(sid, "UNVERIFIED", candidate_count=0, scanned_count=0,
                                diagnostics=["PENDING_RESULT_UNVERIFIED"])
                continue
            if self._disposed:
                return
            if context is None:
                self._read_versions[sid] = self._read_versions.get(sid, 0) + 1
                self._pending.pop(sid, None)
                self._cursors.pop(sid, None)
                self._cursor_contexts.pop(sid, None)
                self._next.pop(sid, None)
                self._state(sid, "WAIT", candidate_count=0, scanned_count=0)
                continue
            if self._cursor_contexts.get(sid) != context:
                self._read_versions[sid] = self._read_versions.get(sid, 0) + 1
                self._pending.pop(sid, None)
                owner = self._scan_owner(context[0])
                progress = self._scan_progress.get(sid)
                if progress is None or progress[0] != owner:
                    progress = self._scan_progress[sid] = (owner, 0, 0)
                    self._watchdog_seen.pop(sid, None)
                self._cursors[sid] = progress[1]
                self._cursor_contexts[sid] = context
                self._next.pop(sid, None)
            if sid in self._pending:
                continue
            scope, generation, run_token, page = context
            if now < self._next.get(sid, 0.0):
                eligible = (now >= self._next_due_check.get(sid, 0.0)
                            and now - self._last_reads.get(sid, now) >= min(8.0, self.interval))
                if not eligible:
                    continue
                self._next_due_check[sid] = now + 5.0
                due = getattr(self.runtime.scheduler, "recovery_due", None)
                try:
                    if not callable(due) or due(scope) is not True:
                        continue
                except Exception:
                    continue  # Normal scan cadence remains in effect.
            version_before_check = self._read_versions.get(sid, 0)
            try:
                scheduler = self.runtime.scheduler
                state = scheduler.metadata(scope)
                queued, limit = state.get("queued"), getattr(scheduler, "pending_queue_limit", None)
                queue_full = bool(queued)
                if type(queued) is int and queued >= 0 and type(limit) is int and limit > 0:
                    queue_full = queued >= limit
                in_flight_busy = bool(state.get("in_flight"))
                can_accept = bool(self.runtime.controller.can_accept_target(sid))
            except Exception:
                if (not self._disposed and self.runtime._runs.get(sid) is run and run.enabled
                        and sid not in self._pending
                        and self._read_versions.get(sid, 0) == version_before_check):
                    self._read_versions[sid] = version_before_check + 1
                    self._cursors.pop(sid, None)
                    self._cursor_contexts.pop(sid, None)
                    self._next.pop(sid, None)
                    self._state(sid, "UNVERIFIED", candidate_count=0, scanned_count=0,
                                diagnostics=["PENDING_RESULT_UNVERIFIED"])
                continue
            # Both metadata and the controller can synchronously re-enter.
            if (self._disposed or self.runtime._runs.get(sid) is not run or not run.enabled
                    or sid in self._pending or self._read_versions.get(sid, 0) != version_before_check
                    or self._cursor_contexts.get(sid) != context):
                continue
            if queue_full or in_flight_busy or not can_accept:
                store_trace("_pending_outcome_trace.log",
                            "WAIT_BUSY sid=%s shop=%s queue_full=%s in_flight=%s can_accept=%s"
                            % (sid, getattr(scope, "shop_id", "?"),
                               queue_full, in_flight_busy, can_accept))
                self._state(sid, "WAIT", candidate_count=0)
                continue
            self._last_reads[sid] = now
            self._next[sid] = now + self.interval
            self._diag_serial += 1
            sampled = now >= self._diag_next_sample
            if sampled:
                self._diag_next_sample = now + 60.0
            cursor = self._cursors.get(sid, 0)
            history_offset = self._scan_progress[sid][2]
            pending = {"context": context, "started": self.clock(), "cursor": cursor,
                       "history_offset": history_offset,
                       "diag_serial": self._diag_serial, "diag_sampled": sampled,
                       "diag_tick_late": tick_late, "diag_callback_logged": False}
            version = self._read_versions.get(sid, 0) + 1
            self._read_versions[sid] = pending["version"] = version
            self._pending[sid] = pending
            self._state(sid, "READING", candidate_count=0)
            try:
                lookup = getattr(self.runtime.scheduler, "sender_history_review_anchors", None)
                try:
                    anchors = lookup(scope, generation) if callable(lookup) else ()
                except Exception:
                    anchors = ()  # The ordinary unanswered scan remains available.
                script_options = {"cursor": pending["cursor"], "history_offset": pending["history_offset"]}
                if anchors:
                    pending["sender_review_anchors"] = anchors
                    script_options["sender_review_anchors"] = anchors
                script = build_pending_script(scope, **script_options)
                if self.runtime.pending_context(sid) != context or self._disposed or self._pending.get(sid) is not pending:
                    # Context checks may synchronously install a newer read.
                    # Only the request created by this stack frame is ours to remove.
                    if self._pending.get(sid) is pending:
                        self._pending.pop(sid, None)
                    continue
                if sampled:
                    self._diag_log("submit", pending, now)
                # A diagnostic callback may synchronously invalidate this request.
                if (self._disposed or self.runtime._runs.get(sid) is not run or not run.enabled
                        or self._pending.get(sid) is not pending):
                    if self._pending.get(sid) is pending:
                        self._pending.pop(sid, None)
                        current_run = self.runtime._runs.get(sid)
                        phase = "OFF" if current_run is None or not current_run.enabled else "WAIT"
                        self._state(sid, phase, candidate_count=0)
                    continue
                pending["observed_before"] = time.time()
                page.runJavaScript(script, lambda raw, sid=sid, pending=pending: self._received(sid, pending, raw))
            except Exception:
                if sampled:
                    self._diag_log("submit_error", pending, now)
                if self._pending.get(sid) is pending:
                    self._pending.pop(sid, None)
                    self._state(sid, "UNVERIFIED", candidate_count=0, diagnostics=["PENDING_RESULT_UNVERIFIED"])

    def _received(self, sid, pending, raw):
        try:
            if pending["diag_sampled"] and not pending["diag_callback_logged"]:
                pending["diag_callback_logged"] = True
                diag_now = self.clock()
                late = max(0.0, diag_now - self._next_tick) if self._next_tick else 0.0
                self._diag_log("callback" if self._pending.get(sid) is pending else "late_callback", pending, diag_now, late)
        except Exception:
            pass
        if self._disposed or self._pending.get(sid) is not pending:
            return
        self._pending.pop(sid, None)
        context = pending["context"]
        if not self._still_current(sid, pending):
            if self._response_owns_cursor(sid, pending):
                self._state(sid, "UNVERIFIED", candidate_count=0, diagnostics=["PENDING_RESULT_UNVERIFIED"])
            return
        scope, generation, run_token, page = context
        if (type(raw) is not dict or set(raw) - {"verified_sender_history"} not in (_RESULT, _RESULT_WITH_CLOSURES)
                or type(raw["schema_version"]) is not int
                or raw["schema_version"] != 1 or raw["platform"] != "douyin"
                or raw["source"] != "official_pending_reply_snapshot" or raw["readonly"] is not True
                or raw["can_send"] is not False or raw["status"] != "READ"
                or raw["account_verified"] is not True or raw["document_matches"] is not True
                or not _page_span_ok(raw, pending["cursor"])
                or type(raw["candidates"]) is not list or len(raw["candidates"]) > raw["scanned_count"]
                or type(raw["skipped"]) is not dict or set(raw["skipped"]) != PENDING_SKIP_COUNTS
                or any(type(value) is not int or not 0 <= value <= 32 for value in raw["skipped"].values())
                or sum(raw["skipped"].values()) + len(raw["candidates"]) > raw["scanned_count"]
                or type(raw["diagnostics"]) is not list or len(raw["diagnostics"]) > len(PENDING_READ_DIAGNOSTICS)
                or any(type(code) is not str or code not in PENDING_READ_DIAGNOSTICS for code in raw["diagnostics"])
                or not _system_cards_ok(raw["system_cards"])
                or not _watchdog_ok(raw["watchdog"])
                or not _stuck_ok(raw["stuck"])
                or not _card_replies_ok(raw["card_replies"])
                or not _agent_tails_ok(raw["agent_tails"])
                or not _human_replies_ok(raw["human_replies"])
                or not _closed_conversations_ok(raw)):
            codes = raw.get("diagnostics") if type(raw) is dict else None
            codes = ([code for code in codes[:len(PENDING_DIAGNOSTICS)]
                      if type(code) is str and code in PENDING_DIAGNOSTICS] if type(codes) is list else [])
            # 2026-11-25 积压回补诊断：快照校验失败的原始分量（字段不齐/
            # 核验位 false）不进 UI，trace 记录核验位实际值供现场定位。
            suspect = ""
            if type(raw) is dict:
                parts = []
                for key in ("readonly", "can_send", "status", "account_verified", "document_matches"):
                    if key in raw:
                        parts.append("%s=%r" % (key, raw[key]))
                suspect = " ".join(parts)
            store_trace("_pending_outcome_trace.log",
                        "SNAPSHOT_REJECT sid=%s shop=%s codes=%s suspect=%s"
                        % (sid, getattr(scope, "shop_id", "?"), codes, suspect or "n/a"))
            self._state(sid, "UNVERIFIED", candidate_count=0,
                        diagnostics=codes or ["PENDING_RESULT_UNVERIFIED"])
            return
        closed = raw.get("closed_conversations")
        reconcile = getattr(self.runtime.scheduler, "reconcile_closed_douyin", None)
        if closed and callable(reconcile) and self._still_current(sid, pending):
            count = reconcile(scope, generation, closed, observed_before=pending["observed_before"])
            if type(count) is int and count > 0:
                logger.info("pending_platform_conversation_closed count={}", count)
        # 人工回复采集（2026-11-14）：快照校验通过后，把客服尾消息交给桥——
        # 桥凭 AI 发送占位判别人工/AI，人工的入库 chat_records 进学习闭环。
        # 任何异常都不影响扫描主链（旁路原则）。
        if raw["human_replies"] and self.chat_bridge is not None:
            try:
                shop_name = str(getattr(scope, "shop_name", "") or "")
                for row in raw["human_replies"]:
                    self.chat_bridge.record_assistant_message(
                        shop_key=str(scope.shop_id), shop_name=shop_name,
                        customer_uid=str(row["conversation_id"]),
                        content=row["content"], server_id=row["message_id"],
                        platform="douyin")
            except Exception:
                pass
        refs, seen = [], set()
        for row in raw["candidates"]:
            if (type(row) is not dict or set(row) != _REF or row["shop_id"] != scope.shop_id
                    or any(not _identifier(value) for value in row.values())
                    or row["message_id"] in seen):
                self._state(sid, "UNVERIFIED", candidate_count=0, diagnostics=["PENDING_RESULT_UNVERIFIED"])
                return
            seen.add(row["message_id"])
            refs.append(StoreMessageRef(row["buyer_id"], row["conversation_id"], row["message_id"]))
        # 系统卡尾收尾候选：message_id 指向最后一条买家消息（聚焦锚点），仅以
        # kind='card' 标记「用收尾语而非 AI 生成」；普通候选 kind 为空串。
        jobs = [(ref, "") for ref in refs]
        review_ids = raw.get("verified_sender_history")
        verified_history_id = (review_ids[0] if type(review_ids) is list and len(review_ids) == 1
                               and _identifier(review_ids[0]) else None)
        for row in raw["card_replies"]:
            jobs.append((StoreMessageRef(row["buyer_id"], row["conversation_id"], row["message_id"]), "card"))
        # 主动收尾：客服尾候选按「连续扫描轮次」计数，达到阈值才补发收尾语，
        # 避免客服刚回复就立即补发打扰买家。收尾语发出后尾部文本变为
        # signoff_text，JS 层文本判断不再产出该会话，计数随之在下一次扫描被
        # 清空，形成闭环（每个会话只补发一次）。submit_pending 的 DUPLICATE
        # 去重兜底并发下的重复提交。
        tail_seen = {(sid, row["conversation_id"]): row for row in raw["agent_tails"]}
        for key in tail_seen:
            self._agent_tail_counts[key] = self._agent_tail_counts.get(key, 0) + 1
        for key in list(self._agent_tail_counts):
            if key[0] == sid and key not in tail_seen:
                self._agent_tail_counts.pop(key)
        for key, row in tail_seen.items():
            if self._agent_tail_counts[key] >= self._agent_tail_threshold:
                jobs.append((StoreMessageRef(row["buyer_id"], row["conversation_id"], row["message_id"]), "card"))
        state = self.metadata(sid)
        queued, blocked, closed, submitted = 0, 0, 0, 0
        blocked_reasons = {}
        # 2026-11-14 队列结案：卡尾会话超过 TTL 仍未消费（派发不活跃）则
        # 跳过提交并计入 card_jobs_closed；会话消失时清理追踪表。
        now = self.clock()
        card_convs = {(sid, ref.conversation_id) for ref, kind in jobs if kind == "card"}
        for key in list(self._card_job_seen):
            if key[0] == sid and key not in card_convs:
                self._card_job_seen.pop(key)
        for key in card_convs:
            self._card_job_seen.setdefault(key, now)
        for ref, kind in jobs:
            if kind == "card" and now - self._card_job_seen[(sid, ref.conversation_id)] > self._card_job_ttl:
                closed += 1
                continue
            # An earlier admission can synchronously pause/change this run.
            if not self._still_current(sid, pending):
                if self._response_owns_cursor(sid, pending):
                    self._state(sid, "OFF", candidate_count=0)
                return
            # The page may have captured the snapshot at any point after the
            # read was requested.  Treat its oldest possible time as evidence;
            # the callback timestamp cannot establish that a read happened
            # after a concurrently expiring focus attempt.
            candidate = StorePendingCandidate(scope, generation, ref, pending["started"],
                account_verified=True, message_identity_verified=True, association_verified=True,
                direction_verified=True, generation_verified=True, latest_incoming_verified=True,
                pending_reply_verified=True, observation_complete=True, kind=kind,
                verified_sender_history=(kind == "" and ref.message_id == verified_history_id
                    and (ref.conversation_id, ref.message_id) in pending.get("sender_review_anchors", ())))
            # A live dispatch may have started since the read. The scheduler
            # guards that target and rechecks capacity at admission.
            outcome = self.runtime.submit_pending(sid, run_token, candidate)
            submitted += 1
            # 2026-11-25 积压回补诊断：submit 结果（QUEUED/DUPLICATE/REJECTED/
            # SKIPPED/PAUSED + reason）逐条落 trace——积压候选卡在哪一关的
            # 唯一客观证据。量级：每次扫描 × 每店几条，可接受。
            store_trace("_pending_outcome_trace.log",
                        "SUBMIT sid=%s shop=%s msg=%s kind=%r status=%s reason=%s"
                        % (sid, getattr(scope, "shop_id", "?"),
                           getattr(getattr(candidate, "message", None), "message_id", "?"),
                           kind, getattr(outcome, "status", "?"),
                           getattr(outcome, "reason", "")))
            status = getattr(outcome, "status", None)
            queued += int(status == "QUEUED")
            if status not in {"QUEUED", "DUPLICATE"}:
                blocked += 1
                reason = getattr(outcome, "reason", None)
                if type(reason) is not str or reason not in PENDING_ADMISSION_BLOCKERS:
                    reason = "OTHER"
                blocked_reasons[reason] = blocked_reasons.get(reason, 0) + 1
            if not self._still_current(sid, pending):
                if self._response_owns_cursor(sid, pending):
                    self._state(sid, "OFF", candidate_count=0)
                return
        if not self._still_current(sid, pending):
            if self._response_owns_cursor(sid, pending):
                self._state(sid, "OFF", candidate_count=0)
            return
        capacity_deferred = "PENDING_QUEUE_BUSY" in blocked_reasons
        if not capacity_deferred:
            next_cursor = raw["next_cursor"]
            self._cursors[sid] = next_cursor
            history_offset = pending["history_offset"]
            if next_cursor == 0 and raw["scanned_count"] > 0:
                history_offset = (history_offset + 1) % (2**53)
            self._scan_progress[sid] = (self._scan_owner(scope), next_cursor, history_offset)
        incomplete = bool(capacity_deferred or raw["diagnostics"] or any(value for key, value in raw["skipped"].items()
            if key not in {"inactive", "not_buyer"}))
        coverage = ("LOADED_CACHE" if not incomplete and pending["cursor"] == 0
                    and raw["next_cursor"] == 0 and raw["scanned_count"] == raw["total_count"]
                    else "PARTIAL_SAMPLE")
        now = self.clock()
        seen = self._watchdog_seen.setdefault(sid, {})
        current_keys, watchdog = set(), []
        for row in raw["watchdog"]:
            item = dict(row)
            if item.get("c"):
                key = (item["c"], item.get("m") or (item["r"], item["t"], item["h"]))
                first_seen = seen.pop(key, now)
                seen[key] = item["first_seen"] = first_seen
                current_keys.add(key)
            watchdog.append(item)
        if coverage == "LOADED_CACHE" and len(watchdog) < 8:
            for key in seen.keys() - current_keys:
                del seen[key]
        while len(seen) > _MAX_WATCHDOG_HISTORY:
            del seen[next(iter(seen))]
        self._state(sid, "PARTIAL" if incomplete else "READY", candidate_count=len(refs), scanned_count=raw["scanned_count"],
                    watchdog_clock=now, coverage=coverage,
                    total_count=raw["total_count"], skipped=dict(raw["skipped"]), diagnostics=list(raw["diagnostics"]),
                    system_cards=list(raw["system_cards"]), watchdog=watchdog,
                    stuck=list(raw["stuck"]), card_replies=list(raw["card_replies"]),
                    agent_tails=list(raw["agent_tails"]), human_replies=list(raw["human_replies"]),
                    queued_total=state["queued_total"] + queued,
                    card_jobs_closed=state.get("card_jobs_closed", 0) + closed,
                    blocked_count=state["blocked_count"] + blocked, last_blocked_count=blocked,
                    last_submission_count=submitted, last_blocked_reasons=blocked_reasons,
                    read_count=state["read_count"] + 1)

    def _response_owns_cursor(self, sid, pending):
        return (not self._disposed and self._pending.get(sid) is None
                and self._read_versions.get(sid) == pending["version"])

    def _still_current(self, sid, pending):
        if self._disposed:
            return False
        # Read time before the current context: even an injected clock may
        # re-enter the lifecycle and change the active session.
        elapsed = self.clock() - pending["started"]
        try:
            current = self.runtime.pending_context(sid)
        except Exception:
            # A callback whose account/scope cannot be read is not evidence
            # that its snapshot is current; let the caller mark it unknown.
            return False
        # A callback can start and even finish another read synchronously.
        # In either case, this older snapshot no longer owns the cursor.
        return (not self._disposed and current == pending["context"]
                and self._cursor_contexts.get(sid) == pending["context"]
                and self._response_owns_cursor(sid, pending)
                and 0 <= elapsed < self.read_timeout)

    def dispose(self):
        self._disposed = True
        self._pending.clear()
        self._cursors.clear()
        self._cursor_contexts.clear()
        self._scan_progress.clear()
        self._watchdog_seen.clear()
        self._next.clear()
