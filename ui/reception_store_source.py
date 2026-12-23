"""Default-off, owned native SDK delivery source; no generator or sender.

The SDK contract classifies its delivery channel, not server creation time or
human authorship. A local listener generation is not a physical WS generation.
The private bridge carries association IDs, callback sequences and bounded
Pinduoduo panel coverage. Public metadata omits IDs, URLs, tokens and content.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sys
import time
import uuid

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.reception_ingress import OwnedIngressScope, _identifier, _scope_reason
from core.reception_store_dispatch import (StoreCohort, StoreInboundEvent, StoreMessageRef,
    PDD_CONSULTATION_REVIEW_KIND, PDD_ORDER_CONFIRMATION_REVIEW_KIND, PDD_SILENT_RECOMMENDATION_REVIEW_KIND,
    PDD_NATIVE_DELIVERY_CONTRACT, PDD_NATIVE_EVENT_SOURCE)
from ui.reception_store_runtime import SOURCE_CAPABILITY_V3, SOURCE_CAPABILITY_PDD
from ui.store_trace import store_trace


RECEIVE_UNVERIFIED_CAUSES = frozenset({
    "RECEIVE_MARK_REQUEST", "RECEIVE_MARK_REQUEST_CURRENT_AFTER_DROP",
    "RECEIVE_MARK_DROP_REQUEST_FAILED", "RECEIVE_MARK_FAILED_REQUEST",
    "RECEIVE_MARK_RECEIVED", "RECEIVE_MARK_RETIRE", "RECEIVE_MARK_UNKNOWN",
})

_SOURCE = Path(__file__).resolve().parents[1] / "core/reception_douyin_native_ingress_v2.js"
# Per-platform reader JS, account-identity expression contract and the exact
# ``source`` string the embedded reader returns. Douyin keeps its v3 contract;
# Pinduoduo uses the embedded-page delivery contract shared with the reader JS.
_READER_FILES = {
    "douyin": Path(__file__).resolve().parents[1] / "core/reception_douyin_native_ingress_v2.js",
    "pinduoduo": Path(__file__).resolve().parents[1] / "core/reception_pinduoduo_native_ingress.js",
    # 2026-11-18 快手（快语客服工作台 im.kwaixiaodian.com/pc）接入：与
    # pinduoduo 同构的内嵌页契约（IIFE (action,cfg,readAccount)）。
    "kuaishou": Path(__file__).resolve().parents[1] / "core/reception_kuaishou_native_ingress.js",
    # 2026-11-18 微信小店（store.weixin.qq.com/shop/kf 客服页）接入：同构
    # 内嵌页契约，身份走 __INITIAL_STATE__（acctInfo.appId + kfInfo.openid）。
    "weixin_store": Path(__file__).resolve().parents[1] / "core/reception_weixin_store_native_ingress.js",
    # 2026-11-20 小红书（千帆客服工作台 Electron 客户端 walle.xiaohongshu.com/
    # cstools）接入：同一份 reader 契约，但注入通道是 CDP（见 _dispatch_xhs），
    # 不是 QtWebEngine page.runJavaScript。
    "xiaohongshu": Path(__file__).resolve().parents[1] / "core/reception_xiaohongshu_native_ingress.js",
}
_PLATFORM_CONTRACTS = {"douyin": "owned_store_sdk_delivery_v3",
                       "pinduoduo": PDD_NATIVE_DELIVERY_CONTRACT,
                       "kuaishou": PDD_NATIVE_DELIVERY_CONTRACT,
                       "weixin_store": PDD_NATIVE_DELIVERY_CONTRACT,
                       "xiaohongshu": PDD_NATIVE_DELIVERY_CONTRACT}
_PLATFORM_RAW_SOURCES = {"douyin": "native_sdk_new_delivery",
                         "pinduoduo": "pdd_native_delivery",
                         "kuaishou": "pdd_native_delivery",
                         "weixin_store": "pdd_native_delivery",
                         "xiaohongshu": "pdd_native_delivery"}
_PLATFORM_EVENT_SOURCES = {"douyin": "verified_sdk_new_delivery",
                           "pinduoduo": PDD_NATIVE_EVENT_SOURCE,
                           "kuaishou": PDD_NATIVE_EVENT_SOURCE,
                           "weixin_store": PDD_NATIVE_EVENT_SOURCE,
                           "xiaohongshu": PDD_NATIVE_EVENT_SOURCE}
_BOOLS = ("private_payload", "readonly", "text_exported", "can_send", "account_verified",
    "source_verified", "document_matches", "subscription_installed", "handle_verified",
    "unsubscribe_called", "cleanup_verified", "start_acknowledged", "loaded_id_exclusion_verified", "active")
_HEADER = {"schema_version", "platform", "source", "delivery_contract", "action", "status",
    "owner_token", "document_epoch", "loaded_id_count", "registration_cut", "last_sequence",
    "pending_count", "events", "diagnostics", "cleanup_reason", *_BOOLS}
_STATUSES = {"READY", "STARTED", "ACTIVE", "STOPPED", "EXPIRED", "BLOCKED", "ERROR"}
_CONTRACT = "owned_store_sdk_delivery_v3"
# Receive ambiguity survives source/controller reconstruction in this Python
# process. It is deliberately not presented as persisted across restart.
_PROCESS_RECEIVE_UNVERIFIED_SESSIONS = set()
_PROCESS_RECEIVE_UNVERIFIED_SHOPS = set()
# Original PDD listener -> (session, shop) while its interrupted poll awaits STOP proof.
_PDD_PENDING_POLL_STOPS: dict[str, tuple[str, str]] = {}
# First-mark wall-clock timestamps keyed by session id: the receive guard is
# process-lifetime by design, but a plain page navigation (loadStarted bumps
# the identity epoch) marks healthy shops for the rest of the process. After
# the TTL the next preflight proves the rebuilt page identity and the guard
# lifts itself; 0 keeps the old never-forget behaviour.
_PROCESS_RECEIVE_UNVERIFIED_AT = {}
# 2026-11-14 准入循环退避：连续「打标→TTL 到期→准入失败→再打标」周期的累计
# 次数。跨 lift 保留（TTL 到期的 lift 只清打标本身），成功签发 scope 或持有
# 新鲜身份证明的显式 lift 时清零——否则页面波会让准入预检反复失败，把店铺
# 打回「接收待核验」无限循环（TTL 每个周期都从满值重来）。
_PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS = {}
_EVENT_KEYS = {"shop_id", "buyer_id", "conversation_id", "message_id", "seq"}
# 2026-11-26 官方预警收尾全平台统一：PDD 官方面板（unreply_conversations）
# 候选带 official_pending='1'，实时送达事件 '0'。事件键精确相等校验按平台
# 分支（抖音 reader 不带该键），Python 侧据此把面板候选标为官方待回复，
# 享受与抖音 pending 快照同等的权威判定（商家自动回复尾不否决）。
_PDD_EVENT_KEYS = _EVENT_KEYS | {"official_pending"}
_PDD_SOURCE_CARD_RECOVERY = "source_card_recovery"
_PDD_IMAGE_TAIL_RECOVERY = "image_tail_recovery"
_PDD_VIDEO_TAIL_RECOVERY = "video_tail_recovery"
_PDD_ORDER_CONFIRMATION_REVIEW = "order_confirmation_review"
_PDD_SILENT_RECOMMENDATION_REVIEW = "silent_recommendation_review"
_PDD_PENDING_KINDS = {"0": "", "1": "official_unreply_panel",
    _PDD_SOURCE_CARD_RECOVERY: "official_unreply_panel",
    _PDD_IMAGE_TAIL_RECOVERY: "official_unreply_panel",
    _PDD_VIDEO_TAIL_RECOVERY: "official_unreply_panel",
    "consultation_review": PDD_CONSULTATION_REVIEW_KIND,
    _PDD_ORDER_CONFIRMATION_REVIEW: PDD_ORDER_CONFIRMATION_REVIEW_KIND,
    _PDD_SILENT_RECOMMENDATION_REVIEW: PDD_SILENT_RECOMMENDATION_REVIEW_KIND}
_PDD_SAME_CONVERSATION_KINDS = (_PDD_IMAGE_TAIL_RECOVERY, _PDD_VIDEO_TAIL_RECOVERY, _PDD_ORDER_CONFIRMATION_REVIEW,
                               _PDD_SILENT_RECOMMENDATION_REVIEW)
# 面板轮询观测字段：仅 pinduoduo 的 poll 透出（数字/字符串，能过投影类型
# 白名单）。projected_header 与 expected_header 必须同步包含，否则
# set(raw) != expected_header 精确相等校验会拒绝响应。
_PANEL_POLL_FIELDS = {"panel_candidates", "panel_known", "panel_verified", "panel_busy", "panel_diag", "panel_coverage"}


def _parse_pdd_panel_coverage(value):
    if type(value) is not str or len(value) > 52000:
        return None
    try:
        payload = json.loads(value)
    except (ValueError, RecursionError):
        return None
    if type(payload) is not list or len(payload) != 2:
        return None
    cutoff, buyers = payload
    if (type(cutoff) is not int or not 0 < cutoff <= 2**53 - 1
            or type(buyers) is not list or len(buyers) > 200
            or any(type(buyer) is not str or not 0 < len(buyer) <= 256 or not buyer.isascii()
                   or not buyer.isdecimal() or buyer.startswith("0") for buyer in buyers)
            or len(set(buyers)) != len(buyers)):
        return None
    return cutoff / 1000, tuple(buyers)


# 抖音积压扫描观测字段：仅 douyin poll 透出（backlog_diag 为字符串）。
_DY_POLL_FIELDS = {"backlog_diag"}
# 抖音 poll 观测日志节流：sid -> 上次打日志的 monotonic 时间。
_DY_POLL_LOG_AT = {}
_CLEANUP_REASONS = {"none", "not_started", "explicit_stop", "expired", "account_changed",
    "source_changed", "document_changed", "install_failed", "capacity", "invalid_state"}
_DIAGNOSTICS = frozenset("INGRESS_" + code for code in (
    "ACTION_INVALID", "CONFIG_INVALID", "ROUTE_UNVERIFIED", "ACCOUNT_UNVERIFIED", "DOCUMENT_UNVERIFIED",
    "SOURCE_UNVERIFIED", "CACHE_NOT_READY", "CACHE_UNVERIFIED", "BASELINE_LIMIT", "SLOT_NOT_OWNED",
    "TOKEN_RETIRED", "SUBSCRIBE_FAILED", "HANDLE_UNVERIFIED", "CLEANUP_UNVERIFIED", "UNSUBSCRIBE_FAILED",
    "CLOCK_UNVERIFIED", "ACCOUNT_CHANGED", "SOURCE_CHANGED", "DOCUMENT_CHANGED", "CAPACITY_EXCEEDED",
    "READ_FAILED", "BUDGET_EXCEEDED", "JOIN_PENDING", "JOIN_EXPIRED", "MESSAGE_CONFLICT", "TIMER_FAILED",
    "NOT_STARTED", "START_CALLBACK_UNVERIFIED"))
_SOFT_DIAGNOSTICS = frozenset({"INGRESS_JOIN_PENDING", "INGRESS_JOIN_EXPIRED"})
_ACCOUNT_POLL_MAX_READ_AGE = 8.0
_ACCOUNT_POLL_MAX_RESULT_AGE = 3.0
_MAX_SOURCE_DELIVERY_RECORDS = 4096
_PDD_RECENT_DELIVERY_RECORDS = 2048
_PDD_IDLE_STOP_INSPECTION = "owned-pdd-idle-stop-v1"
_PDD_CANCELLED_PANEL_STOP_INSPECTION = "owned-pdd-panel-read-cancelled-stop-v1"
_PDD_NON_IDLE_STOP_INSPECTIONS = {
    "pdd-stop-document-changed-v1": "renderer_document_changed",
    "pdd-stop-account-unverified-v1": "renderer_account_unverified",
    "pdd-stop-observer-unverified-v1": "renderer_observer_unverified",
    "pdd-stop-events-pending-v1": "renderer_events_pending",
    "pdd-stop-history-pending-v1": "renderer_history_pending",
    "pdd-stop-panel-pending-v1": "renderer_panel_pending",
    "pdd-stop-mutations-pending-v1": "renderer_mutations_pending",
    "pdd-stop-inspection-failed-v1": "renderer_inspection_failed",
}
_DOUYIN_START_CACHE_WAIT = "owned-start-cache-not-installed-v1"
_PDD_START_LIST_WAIT = "owned-pdd-list-not-installed-v1"
_DOUYIN_POLL_REPLAY = "owned-poll-replay-v1"
_DOUYIN_POLL_LEASE_EXPIRED = "native_source_poll_lease_expired"
_DOUYIN_EXPIRED_STOP_INSPECTION = "owned-expired-stop-inspection-v3"
_RESPONSE_CHECKS = frozenset({
    "native_source_result_unverified", "native_source_document_changed",
    "native_source_ownership_unverified", "native_source_preflight_unverified",
    "native_source_run_retired", "native_source_subscription_unverified",
    "native_source_cut_changed", "native_source_event_unverified",
    "native_source_sequence_conflict", "native_source_event_limit", "native_source_join_expired",
    "native_source_start_callback_unverified", "native_source_request_not_submitted",
    "native_source_callback_timeout", "native_source_dispatch_unverified",
    "native_source_cache_wait_before_install", "native_source_list_wait_before_install",
    "native_source_poll_receipt_unverified",
    "native_source_poll_receipt_missing", "native_source_poll_renderer_rejected",
    _DOUYIN_POLL_LEASE_EXPIRED, "unclassified",
})
_RECEIVE_FAILURE_CHECKS = _RESPONSE_CHECKS | frozenset({
    "original_run_unverified", "unsubscribe_unverified", "renderer_events_pending",
    "renderer_inspection_missing", "handoff_sequence_unverified", "handoff_export_unverified",
    "scope_changed", "cleanup_scope_unverified", "stop_cleanup_unverified", *_PDD_NON_IDLE_STOP_INSPECTIONS.values(),
})
# Budget for one page request in production. A loaded host stalls the page for
# 14s and more; anything inside that range expires ordinary requests and turns
# an unconfirmed cleanup into a permanent receive-unverified mark.
PRODUCTION_REQUEST_TIMEOUT = 45.0
# A numbered Douyin poll and its one retained-result retry must fit inside
# the same listener lease. Keep margin for the loaded host's callback queue.
# The generic source's 30s default and actual send/receipt leases stay intact.
PRODUCTION_INGRESS_LEASE_MS = 120_000
# Preflight is a pure "can we start yet?" probe. Before the seller workspace
# finishes its initial pull it legitimately reports one of these instead of
# READY; that is "wait and re-probe", not an ownership fault, so the context
# must stay alive rather than being retired.
_PREFLIGHT_WAIT_DIAGNOSTICS = frozenset({"INGRESS_CACHE_NOT_READY", "INGRESS_CACHE_UNVERIFIED",
    "INGRESS_ROUTE_UNVERIFIED", "INGRESS_DOCUMENT_UNVERIFIED",
    "INGRESS_ACCOUNT_UNVERIFIED", "INGRESS_SOURCE_UNVERIFIED"})


def _int(value, maximum=2147483647):
    return type(value) is int and 0 <= value <= maximum


def project_receive_unverified_detail(raw):
    """Keep only the first blocked receive step and non-identifying evidence."""
    if type(raw) is not dict:
        return None
    action, check = raw.get("action"), raw.get("check")
    if (type(action) is not str or action not in {"start", "poll", "stop"}
            or type(check) is not str or check not in _RECEIVE_FAILURE_CHECKS):
        return None
    detail = {"action": action, "check": check}
    diagnostics = raw.get("diagnostics")
    if type(diagnostics) is list:
        detail["diagnostics"] = [code for code in diagnostics[:16]
                                 if type(code) is str and code in _DIAGNOSTICS]
    if action == "stop":
        reason, pending = raw.get("cleanup_reason"), raw.get("pending_count")
        if type(reason) is str and reason in _CLEANUP_REASONS:
            detail["cleanup_reason"] = reason
        if _int(pending):
            detail["pending_count"] = pending
        for key in ("start_acknowledged", "cleanup_verified"):
            if type(raw.get(key)) is bool:
                detail[key] = raw[key]
    return detail


def build_source_script(action, shop_id, operator_id, owner_token, document_epoch=None,
                        *, duration_ms=30000, reader_source=None, account_script=None,
                        platform="douyin", poll_id=None, cancel_panel_read_on_identity_stop=False):
    """Project the private result in the renderer, before the Qt IPC bridge."""
    if (action not in {"preflight", "start", "poll", "stop"}
            or not all(_identifier(v) for v in (shop_id, operator_id))
            or type(owner_token) is not str or len(owner_token) != 32
            or any(c not in "0123456789abcdef" for c in owner_token)
            or (document_epoch is not None and not _identifier(document_epoch))
            or type(duration_ms) is not int or not 1000 <= duration_ms <= 300000
            or platform not in _READER_FILES):
        raise ValueError("native_source_arguments_unverified")
    if action != "preflight" and document_epoch is None:
        raise ValueError("native_source_document_required")
    if poll_id is not None and (platform != "douyin" or not _int(poll_id)
            or not (action == "start" and poll_id == 0 or action == "poll" and poll_id > 0)):
        raise ValueError("native_source_poll_receipt_unverified")
    if (type(cancel_panel_read_on_identity_stop) is not bool
            or (cancel_panel_read_on_identity_stop and (platform != "pinduoduo" or action != "stop"))):
        raise ValueError("native_source_arguments_unverified")
    if account_script is None:
        from core.reception_dom import build_account_identity_script
        account_script = build_account_identity_script(platform)
    reader = reader_source if reader_source is not None else _READER_FILES[platform].read_text("utf-8")
    review_reader = ""
    if platform == "pinduoduo":
        from core.reception_media import bind_pdd_video_reader
        reader = bind_pdd_video_reader(reader)
    if platform == "pinduoduo" and action == "poll":
        snapshot = _READER_FILES[platform].with_name("reception_pinduoduo_snapshot.js").read_text("utf-8")
        review_reader = (",function(target,mode){return (" + bind_pdd_video_reader(snapshot) + ")"
                         "({schema_version:1,profile:{read_only:true}},mode,target,'');}")
    cfg = json.dumps({"shopId": shop_id, "operatorId": operator_id, "ownerToken": owner_token,
        "documentEpoch": document_epoch, "durationMs": duration_ms,
        **({"pollId": poll_id} if poll_id is not None else {}),
        **({"inspectExpiredStop": True} if platform == "douyin" and action == "stop" else {}),
        **({"cancelPanelReadOnIdentityStop": True} if cancel_panel_read_on_identity_stop else {}),
        **({"consultationReview": True, "orderConfirmationReview": True, "silentRecommendationReview": True}
           if platform == "pinduoduo" else {})}, ensure_ascii=True)
    # Unknown result members and diagnostic strings never cross the bridge.
    projected_header = _HEADER | ({"stop_inspection"} if platform == "douyin" and action == "stop" else set()) | ({"start_inspection"} if platform == "douyin" and action == "start" else set()) | (_PANEL_POLL_FIELDS if platform == "pinduoduo" and action == "poll" else set()) | (_DY_POLL_FIELDS if platform == "douyin" and action == "poll" else set())
    if platform == "douyin":
        projected_header |= {"start": {"poll_replay"}, "poll": {"poll_id"}, "stop": {"exported_count"}}.get(action, set())
    elif platform == "pinduoduo" and action == "stop":
        projected_header = projected_header | {"stop_inspection"}
    elif platform == "pinduoduo" and action == "start":
        projected_header = projected_header | {"start_inspection"}
    return ("/* owned_native_store_source:" + action + " */(()=>{'use strict';const cfg=" + cfg + ";"
        + ("cfg.documentEpoch=String(performance.timeOrigin);" if action == "preflight" else "")
        + "const own=(o,k)=>{if(!o||(typeof o!=='object'&&typeof o!=='function'))return undefined;"
          "const d=Object.getOwnPropertyDescriptor(o,k);return d&&'value'in d?d.value:undefined;};"
          "try{const r=(" + reader + ")(" + json.dumps(action) + ",cfg,function(){return " + account_script + ";}"
          + review_reader + ");"
          "const out={};for(const k of " + json.dumps(sorted(projected_header - {"events", "diagnostics"})) + ")"
          "{const v=own(r,k);out[k]=(typeof v==='string'||typeof v==='boolean'||typeof v==='number'||v===null)?v:null;}"
          "const es=own(r,'events'),ds=own(r,'diagnostics');out.events=[];out.diagnostics=[];"
          "if(!Array.isArray(es)||es.length>16)return null;for(let i=0;i<es.length;i++){const e=own(es,String(i)),v={};"
          "for(const k of " + json.dumps(sorted(_EVENT_KEYS
              | ({"official_pending"} if platform == "pinduoduo" else set())))
          + "){const x=own(e,k);"
          "v[k]=(typeof x==='string'||typeof x==='number')?x:null;}out.events.push(v);}"
          "if(!Array.isArray(ds)||ds.length>16)return null;for(let i=0;i<ds.length;i++)"
          "{const d=own(ds,String(i));out.diagnostics.push(" + json.dumps(sorted(_DIAGNOSTICS))
        + ".includes(d)?d:'INGRESS_READ_FAILED');}return out;}catch(_){return null;}})()")


@dataclass(repr=False)
class _Context:
    owned: tuple
    generation: int
    owner_token: str = field(default_factory=lambda: uuid.uuid4().hex)
    renderer_epoch: str = ""
    ready: bool = False
    last_checked: float = float("-inf")
    run: object = None
    attempted: bool = False
    cleanup_done: bool = True
    cleanup_confirmed: bool = True
    stop_dispatched: bool = False
    cleanup_finished_at: float = float("-inf")
    retire_reason: str = ""
    start_retries: int = 0
    poll_retries: int = 0
    probing_block: bool = False
    # Most recent validated poll's callbacks still awaiting model association.
    pending_association: bool = False
    # A full export may have left additional events in the renderer queue.
    exported_batch_full: bool = False
    panel_sample: tuple[float, int] | None = None
    panel_coverage: tuple[float, tuple[str, ...]] | None = None
    identity_timeout_stop_until: float = float("-inf")


@dataclass(repr=False)
class _Run:
    token: object
    scope: OwnedIngressScope
    generation: int
    acknowledged: bool = False
    retired: bool = False
    cut: int | None = None
    last_sequence: int = 0
    delivered: dict = field(default_factory=dict)
    last_account_poll: tuple[float, float] | None = None
    poll_callback_timed_out: bool = False
    last_account_start: tuple[float, float] | None = None
    handed_off_through: int | None = None
    retired_through: int = 0
    retired_count: int = 0
    interrupted_poll: bool = False
    expired_poll_sequence: int | None = None
    handed_off_events: int = 0
    next_poll_id: int | None = None
    receiving_numbered_result: bool = False


@dataclass(repr=False)
class _Request:
    action: str
    context: _Context
    deadline: float
    token: object = field(default_factory=object)
    timer: object = None
    release_activity: object = None
    submitted: bool = False
    submitted_at: float | None = None
    identity_timeout_stop: bool = False
    poll_id: int | None = None
    owner_run: object = field(init=False)

    def __post_init__(self):
        # Callback processing must not attribute an old receipt to a newer run
        # subsequently installed into the same context object.
        self.owner_run = self.context.run


class _SourceSignals(QObject):
    baseline = pyqtSignal(str, object, object)
    message = pyqtSignal(str, object, object)
    status = pyqtSignal(str, object, str)
    capability_changed = pyqtSignal(str)
    cleanup_finished = pyqtSignal(str)


class OwnedNativeStoreSource:
    # ``event`` is part of the runtime's public signal contract. Keep the bus
    # separate so this name cannot override the QObject.event virtual method.
    def __init__(self, host, *, autostart=False, clock=time.monotonic, timeout=20.0,
                 poll_ms=500, lease_ms=30000, reader_source=None, account_script=None,
                 platforms=("douyin",)):
        self._signals = _SourceSignals(host)
        self.baseline, self.event, self.status = self._signals.baseline, self._signals.message, self._signals.status
        self.capability_changed, self.cleanup_finished = self._signals.capability_changed, self._signals.cleanup_finished
        self.host, self.clock = host, clock
        # Measured page probes take 5-7s and stretch past 14s while the host is
        # loaded (see pending_scan_probe timeout and late_callback entries in
        # logs/app.log). Both the old 8s value and a 20s ceiling sat inside that
        # range, so ordinary load expired requests mid-flight: an unconfirmed
        # stop then marks the store receive-unverified, which no path clears
        # short of restarting -- the shop silently stopped serving. Callers may
        # still pass a shorter timeout deliberately.
        self.timeout = max(0.1, min(90.0, float(timeout)))
        if type(lease_ms) is not int or not 1000 <= lease_ms <= 300000:
            raise ValueError("native_source_lease_unverified")
        self.lease_ms = lease_ms
        # platforms gates which embedded records this source will own. Reader
        # JS and the account-identity expression are chosen per session platform
        # at request time; an injected reader_source/account_script overrides all
        # platforms (test fakes), otherwise the platform-specific defaults are
        # loaded by build_source_script.
        self._platforms = tuple(platforms)
        if any(platform not in _READER_FILES for platform in self._platforms):
            raise ValueError("native_source_platform_unverified")
        self._reader_source = reader_source
        self._account_script = account_script
        self.controller = None
        self._disposed = self._preflight_started = False
        self._tick_in_progress = False
        self._contexts, self._pending, self._blocked, self.states = {}, {}, set(), {}
        # A destructive Douyin poll may have consumed a batch even when its
        # callback times out. Keep a distinct process-local receive warning;
        # unsubscribe confirmation must never turn that uncertainty into a
        # claim that all messages were received. This is not a send guard.
        self._receive_unverified_sessions = _PROCESS_RECEIVE_UNVERIFIED_SESSIONS
        self._receive_unverified_shops = _PROCESS_RECEIVE_UNVERIFIED_SHOPS
        # 最近一次打标的 (原因码, 打标时刻)：metadata() 报告给 fleet_status，
        # 仅诊断用途，lift 时清除。
        self._receive_unverified_cause = {}
        self._response_failures = {}
        # Opaque, bounded proof handles for a *specific* acknowledged run.
        # They do not alter source lifecycle, grant reception, or authorize sends.
        self._cleanup_witnesses = {}
        self._generation, self._cursor = 0, 0
        self._bound_pages = {}
        # 2026-11-20 小红书 CDP 托管：owned 视图不来自 QtWebEngine page。
        # _same() 用 ``is`` 比较 owned[0..2]，因此同一 sid 必须复用同一组
        # 对象，否则每个 tick 都会被判成 scope 漂移并 retire。
        self._xhs_owned = {}
        self._released_sessions = set()
        self._tick_diag_count = 0
        self.timer = QTimer(self._signals)
        self.timer.setInterval(max(250, min(5000, int(poll_ms))))
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.start_preflight()

    def _assert_ui(self):
        if QThread.currentThread() != self._signals.thread():
            raise RuntimeError("native_source_owner_thread_required")

    def bind_controller(self, controller):
        self._assert_ui()
        if (self.controller is not None or getattr(controller, "host", None) is not self.host
                or type(getattr(controller, "_epochs", None)) is not dict
                or not callable(getattr(controller, "is_enabled", None))):
            raise ValueError("native_source_controller_binding_unverified")
        self.controller = controller

    def start_preflight(self):
        self._assert_ui()
        if self._disposed:
            return False
        self._preflight_started = True
        self.timer.start()
        return True

    def _gate_log(self, sid, gate):
        """托管/新平台 owned 为空时落查是哪个前置守卫拦下的（5s 节流）。

        ``_same(None, ...)`` 让 _tick_drift 的 diff 为空、current_scope 只报
        same=False，无法区分「controller 未就绪」/「host 锁未持有」/「已释放」。
        这里把守卫名直接写进日志，避免反复靠猜。
        """
        try:
            now = time.time()
            # 按 sid 独立节流：共用时间戳会让一个平台的日志把另一个平台的
            # 关键诊断挤掉（实测 douyin 抢先，xhs 的 gate 一直看不到）。
            stamps = getattr(self, "_owned_gate_ts", None)
            if not isinstance(stamps, dict):
                stamps = {}
                self._owned_gate_ts = stamps
            # 键用 (sid, gate)：同一 sid 的不同守卫各自节流，避免一条日志把
            # 另一条挤掉（这曾让我误判成「没有日志」）。
            key = (sid, " ".join(gate.split(" ")[:2]).split(":")[0])
            if now - stamps.get(key, 0) < 5.0:
                return
            stamps[key] = now
            from utils.logger_loguru import get_logger
            get_logger(__name__).warning(
                "[store_source] owned_gate sid={} gate={} self_id={} disposed={} host_disposed={} "
                "lock_failed={} released={}",
                sid[:12], gate, id(self), self._disposed, self.host._disposed,
                getattr(self.host, "_host_lock_failed", None),
                sid in self._released_sessions)
        except Exception:
            pass

    def _owned(self, sid, *, inspect_closing=False, allow_account_recheck=False):
        if self.controller is None:
            self._gate_log(sid, "controller_none")
            return None
        if self.host._host_lock_failed:
            self._gate_log(sid, "host_lock_failed")
            return None
        if (not inspect_closing and (sid in self._released_sessions
                                     or self._disposed or self.host._disposed)):
            self._gate_log(sid, "released_or_disposed")
            return None
        try:
            if self.host._host_lock.isLocked() is not True:
                self._gate_log(sid, "lock_not_held")
                return None
            record, browser = self.host.registry.get(sid), self.host.browsers.get(sid)
            # 2026-11-20 小红书：客服工作台运行在外部 Electron 客户端里
            # （walle.xiaohongshu.com/cstools），没有 QtWebEngine page/browser，
            # 不能走下面的 page/profile 校验链，改用 CDP 端点作为 owned 锚点。
            if type(record) is dict and record.get("platform") == "xiaohongshu":
                self._gate_log(sid, "xhs_enter browsers_has=%s" % (sid in self.host.browsers))
                _started_at = time.time()
                owned = self._owned_xhs(sid, record)
                # 键里带结果：否则 owned/none 共用节流键会互相掩盖（曾导致误判）。
                self._gate_log(sid, "xhs_result_%s took=%.2fs" % (
                    "none" if owned is None else "owned", time.time() - _started_at))
                if owned is None:
                    # 兜底：CDP 端口扫描/身份读取存在瞬时失败（客户端忙、调试端口
                    # 短暂不可达）。此时若已有通过核验的 owned 缓存，就直接复用，
                    # 否则 _same() 恒 False -> current_scope 恒失败 -> _capable=False
                    # -> inspect 永不就绪（实测表现为 same=False 且 diff 为空）。
                    cached = self._xhs_owned.get(sid)
                    if cached is not None:
                        owned = cached
                if owned is None:
                    # 诊断：托管通道 owned 为空时逐项落因（5s 节流），
                    # 否则 _tick_drift 的 diff 为空（owned is None 无字段可比），
                    # 无法区分「被 release」/「身份未读到」/「CDP 不可达」。
                    try:
                        now = time.time()
                        if now - getattr(self, "_xhs_none_ts", 0) >= 5.0:
                            self._xhs_none_ts = now
                            from utils.logger_loguru import get_logger
                            get_logger(__name__).warning(
                                "[store_source] xhs_owned_none sid={} released={} "
                                "verified={} shop={!r} user={!r} browser={}",
                                sid[:12], sid in self._released_sessions,
                                record.get("identity_verified"),
                                record.get("shop_id"), record.get("user_id"),
                                type(self.host.browsers.get(sid)).__name__)
                    except Exception:
                        pass
                return owned
            account_state = self.host.account_states.get(sid)
            valid_account_state = account_state == "verified" or (
                inspect_closing and allow_account_recheck and account_state == "unverified")
            if (type(record) is not dict or record.get("session_id") != sid
                    or record.get("platform") not in self._platforms
                    or record.get("identity_verified") is not True
                    or not all(_identifier(record.get(k)) for k in ("shop_id", "user_id"))
                    or browser is None or browser._disposed or browser.current_route_kind != "chat_url"
                    or type(browser.session) is not dict or browser.session.get("session_id") != sid
                    or browser.session.get("platform") != record.get("platform")
                    or self.host.page_states.get(sid, (None,))[0] != "ready"
                    or not valid_account_state):
                # 2026-11-18 微信小店预检卡点：第一道 owned 校验失败时逐项
                # 落日志（时间节流），区分 platform/identity/browser/session/
                # 页面态/账号态。
                if type(record) is dict and record.get("platform") == "weixin_store":
                    now = time.time()
                    if now - getattr(self, "_owned_log_ts1", 0) >= 3.0:
                        self._owned_log_ts1 = now
                        from utils.logger_loguru import get_logger
                        try:
                            get_logger(__name__).warning(
                                "[store_source] _owned1 sid={} rec={} sess_mismatch={} platform_in={} "
                                "idver={} ids_ok={} browser={} disposed={} route={} "
                                "bsess={} bsess_sid={} bsess_plat={} pagestate={} acct={}",
                                sid[:12], type(record) is dict,
                                (type(record) is dict and record.get("session_id") == sid),
                                (type(record) is dict and record.get("platform") in self._platforms),
                                (type(record) is dict and record.get("identity_verified") is True),
                                (type(record) is dict and all(_identifier(record.get(k)) for k in ("shop_id", "user_id"))),
                                browser is not None,
                                (browser is not None and getattr(browser, "_disposed", False)),
                                (getattr(browser, "current_route_kind", None) if browser is not None else None),
                                (type(browser.session) is dict if browser is not None else False),
                                (browser.session.get("session_id") if browser is not None and type(browser.session) is dict else None),
                                (browser.session.get("platform") if browser is not None and type(browser.session) is dict else None),
                                self.host.page_states.get(sid, (None,))[0],
                                self.host.account_states.get(sid))
                        except Exception:
                            pass
                # 这里曾是另一条静默 None：record/身份/页面态校验失败且平台不是
                # weixin_store 时不打日志。托管平台一旦落到这条分支，就会表现为
                # owned 忽有为 None（cached 仍在，但本次返回空）。
                self._gate_log(sid, "embedded_path rec=%s plat=%s idver=%s browser=%s acct=%s page=%s route=%s sess=%s ids=%s" % (
                    type(record).__name__,
                    record.get("platform") if type(record) is dict else None,
                    record.get("identity_verified") if type(record) is dict else None,
                    browser is not None,
                    self.host.account_states.get(sid),
                    self.host.page_states.get(sid, (None,))[0],
                    getattr(browser, "current_route_kind", None) if browser is not None else None,
                    (type(browser.session) is dict) if browser is not None else False,
                    (type(record) is dict and all(_identifier(record.get(k)) for k in ("shop_id", "user_id")))))
                return None
            page, profile = browser.view.page(), browser.profile
            url = browser.view.url().toString()
            epoch = self.host._identity_epochs.get(sid, 0)
            check = OwnedIngressScope(platform=record["platform"], session_id=sid, shop_id=record["shop_id"], operator_id=record["user_id"],
                page_url=url, document_epoch="preflight", connection_epoch="local-listener",
                session_exists=True, identity_verified=True, owned_page=True)
            scope_reason = _scope_reason(check)
            try:
                storage = profile.persistentStoragePath() if (profile is not None and profile.persistentStoragePath()) else None
                saved_storage = record.get("profile_dir")
                profile_path = Path(storage).resolve() if storage else None
                # Resolve freshly on every operation. Identical text denotes
                # that very same path, so reuse this operation's resolution;
                # aliases still take both original physical-path checks.
                record_path = (profile_path if type(storage) is str and storage == saved_storage
                               else Path(saved_storage).resolve() if saved_storage else None)
                profile_matches = (profile_path is not None and record_path is not None and profile_path == record_path)
            except Exception:
                profile_path = record_path = None
                profile_matches = False
            if (scope_reason or page is None or profile is None or page.profile() is not profile
                    or type(epoch) is not int or epoch < 0 or not profile.persistentStoragePath()
                    or not profile_matches):
                # 2026-11-18 微信小店预检卡点观测：scope 路由白名单已扩展，
                # 仍失败时把每个校验子项落日志（节流：仅 weixin_store）。
                if record.get("platform") == "weixin_store" and time.time() - getattr(self, "_owned_log_ts", 0) >= 3.0:
                    self._owned_log_ts = time.time()
                    from utils.logger_loguru import get_logger
                    try:
                        get_logger(__name__).warning(
                            "[store_source] _owned sid={} scope_reason={} page={} profile={} "
                            "page_profile_match={} epoch={} profile_path={} record_path={} match={}",
                            sid[:12], scope_reason, page is not None, profile is not None,
                            (page is not None and profile is not None and page.profile() is profile),
                            epoch, str(profile_path), str(record_path), profile_matches)
                    except Exception:
                        pass
                return None
            return browser, page, profile, epoch, record["shop_id"], record["user_id"], url, record["platform"]
        except Exception as error:
            # 兜底异常曾是 owned=None 的静默来源（diff 为空、无任何守卫日志），
            # 这里必须留痕，否则只能靠猜。
            self._gate_log(sid, "exception:%s:%s" % (type(error).__name__, str(error)[:60]))
            return None

    def _owned_xhs(self, sid, record):
        """小红书 CDP 托管通道的 owned 视图（不依赖 QtWebEngine page）。

        返回的元组保持与 embedded 路径相同的下标语义：
          [0] browser stub（``view.loadStarted`` 为 None，_new_context 会跳过信号连接）
          [1] CDP 端点（identity 锚点；_request 的小红书分支不使用它）
          [2] profile（None —— 托管通道没有 Qt profile）
          [3] identity epoch  [4] shop_id  [5] user_id  [6] url  [7] platform

        身份要求：record 的 shop_id/user_id 必须有效；缺失时用 CDP 现场读取的
        店铺名兜底并回填 registry，避免小红书会话因为「添加店铺时没填 ID」而
        永远无法进入 ACTIVE。
        """
        try:
            if type(record) is not dict or record.get("platform") != "xiaohongshu":
                return None
            from core.reception_xiaohongshu_cdp import (EvaCdpClient, EvaEndpoint,
                                                        discover_port)
            # 优先复用 fleet.prepare 已注入 host.browsers[sid] 的端点端口：
            # 每 tick 重新 discover_port() 会重复扫描（较慢且可能在客户端忙时
            # 短暂失败），导致 owned 抖动成 None -> SCOPE_CHANGED 循环。
            hint = self.host.browsers.get(sid)
            port = getattr(hint, "port", None)
            if not isinstance(port, int):
                port = discover_port()
            if not isinstance(port, int):
                # 客户端没开调试端口：如实不 owned（fleet 会报未就绪，不会假 ACTIVE）
                return None
            shop_id = record.get("shop_id")
            user_id = record.get("user_id")
            if not _identifier(shop_id) or not _identifier(user_id):
                shop_id, user_id = self._xhs_resolve_identity(port, record)
                if not _identifier(shop_id) or not _identifier(user_id):
                    return None
            # 把 CDP 现场核验到的身份**持久化**：fleet._identity() 只认会话记录里
            # 的 identity_verified/shop_id/user_id，仅改内存副本会永远卡在
            # IDENTITY_UNVERIFIED（preflight 反复执行、phase 停在 PREPARING）。
            if record.get("identity_verified") is not True:
                try:
                    self.host.registry.bind_verified_identity(sid, {
                        "success": True, "platform": "xiaohongshu",
                        "shop_id": shop_id, "user_id": user_id})
                except Exception:
                    # 绑定被拒（例如换店导致 shop_id 不一致）时如实不 owned，
                    # 让 fleet 报未就绪，绝不伪装成已登录。
                    return None
            # 注意：**不要**把 host._identity_epochs 纳入缓存键。那是 QtWebEngine
            # 页面重载语义的计数器，托管通道没有页面重载，但其他代码路径仍会
            # bump 它；一旦把它纳入键，owned[3] 每次变化 -> _same() 恒 False ->
            # _retire(SCOPE_CHANGED) 无限循环（实测每 15s 一轮 preflight）。
            # 托管通道的身份稳定性由 (shop_id, user_id, port) 三元组决定。
            cached = self._xhs_owned.get(sid)
            if (cached is not None
                    and cached[4] == shop_id and cached[5] == user_id
                    and cached[1].port == port):
                return cached
            from types import SimpleNamespace
            browser_stub = SimpleNamespace(
                view=SimpleNamespace(loadStarted=None),
                _disposed=False,
                current_route_kind="chat_url",
                session=record,
            )
            endpoint = EvaEndpoint(port=port)
            url = "https://walle.xiaohongshu.com/cstools/seller/dashboard"
            # owned[3] 的 epoch 固定为 0：托管通道没有 QtWebEngine 页面重载，
            # 用 0 保证 _same() 的元组比较稳定（见上方缓存键注释）。
            owned = (browser_stub, endpoint, None, 0, shop_id, user_id, url,
                     "xiaohongshu")
            self._xhs_owned[sid] = owned
            return owned
        except Exception as error:
            self._gate_log(sid, "xhs_exception:%s:%s" % (type(error).__name__, str(error)[:60]))
            return None

    @staticmethod
    def _xhs_resolve_identity(port, record):
        """用 CDP 现场读取店铺名作为 shop_id（并回填 registry 的会话记录）。"""
        try:
            from core.reception_xiaohongshu_cdp import EvaCdpClient
            with EvaCdpClient(port) as client:
                snap = client.snapshot()
            title = str(snap.get("title") or "")
            shop_name = title.split("-")[0].strip() or "xiaohongshu"
            # 会话记录补写：后续 _owned 走缓存分支，不再反复读页面
            try:
                record["shop_id"] = record.get("shop_id") or shop_name
                record["user_id"] = record.get("user_id") or ("xhs:" + shop_name)
                record["identity_verified"] = True
            except Exception:
                pass
            return shop_name, "xhs:" + shop_name
        except Exception:
            return record.get("shop_id"), record.get("user_id")

    @staticmethod
    def _same(a, b):
        return (a is not None and b is not None and all(a[i] is b[i] for i in (0, 1, 2)) and a[3:] == b[3:])

    def _xhs_scope_matches(self, sid, owned):
        """托管通道（CDP）的 scope 一致性判定。

        内嵌页用 owned 的**对象身份**判定页面是否被替换过；CDP 托管通道没有
        Qt 页面，也就没有“页面被替换”的概念，因此改判「注册身份不变 + 端点
        端口不变」。这样避免依赖 owned 元组的对象身份（实测该身份比较会
        偶发失败，导致 current_scope 恒失败、_capable 恒 False）。
        """
        if owned is None or len(owned) < 8 or owned[7] != "xiaohongshu":
            self._gate_log(sid, "xhs_scope_skip none=%s" % (owned is None))
            return False
        try:
            record = self.host.registry.get(sid)
            if type(record) is not dict or record.get("identity_verified") is not True:
                self._gate_log(sid, "xhs_scope_idver rec=%s" % type(record).__name__)
                return False
            if record.get("shop_id") != owned[4] or record.get("user_id") != owned[5]:
                self._gate_log(sid, "xhs_scope_mismatch rec=%r/%r owned=%r/%r" % (
                    record.get("shop_id"), record.get("user_id"), owned[4], owned[5]))
                return False
            hint = self.host.browsers.get(sid)
            port = getattr(hint, "port", None)
            if not (isinstance(port, int) and port == getattr(owned[1], "port", None)):
                self._gate_log(sid, "xhs_scope_port hint=%r owned=%r" % (
                    port, getattr(owned[1], "port", None)))
                return False
            return True
        except Exception as error:
            self._gate_log(sid, "xhs_scope_exc %s" % type(error).__name__)
            return False

    def _spa_scope_matches(self, a, b):
        """SPA 平台（快手/视频号）scope 一致性：忽略 page_url（owned[6]）。

        快语/微信小店是 SPA，打开/切换会话只改 URL（history 路由），不换文档。
        但 `_same` 把 owned[6]（当前 URL）也纳入值比较，于是每次切会话都判成
        scope 漂移 -> current_scope 失败 -> 源 retire -> 永久 SCOPE_CHANGED
        （实测快手一打开买家会话即触发，启动时入口重定向也命中）。这里对 SPA
        平台改判：浏览器/页面/profile 对象身份（检测真正的页面替换）+ 身份字段
        （epoch/shop/user）+ 平台一致，URL 忽略。
        """
        if a is None or b is None or len(a) < 8 or len(b) < 8:
            return False
        if a[7] not in ("kuaishou", "weixin_store") or b[7] != a[7]:
            return False
        return (all(a[i] is b[i] for i in (0, 1, 2))
                and a[3:6] == b[3:6])

    def _scope_same(self, sid, a, b):
        """scope 身份比较：内嵌页走 `is`，托管通道走「注册身份 + 端点端口」。

        注意用 `or` 而非 `and`：CDP 通道的 owned 可能一侧构造失败（None），
        此时只要另一侧仍与当前注册身份/端点一致，就还是同一会话。
        """
        if self._same(a, b):
            return True
        if self._spa_scope_matches(a, b):
            return True
        return self._xhs_scope_matches(sid, a) or self._xhs_scope_matches(sid, b)

    def _scope(self, sid, ctx):
        epoch = self.controller._epochs.get(sid, 0)
        if type(epoch) is not int or epoch < 0 or not _identifier(ctx.renderer_epoch):
            raise ValueError("native_source_epoch_unverified")
        return OwnedIngressScope(platform=ctx.owned[7], session_id=sid, shop_id=ctx.owned[4], operator_id=ctx.owned[5],
            document_epoch=str(epoch) + ":" + ctx.renderer_epoch,
            connection_epoch="native-listener-" + ctx.owner_token, page_url=ctx.owned[6],
            session_exists=True, identity_verified=True, owned_page=True)

    def current_scope(self, sid):
        self._assert_ui()
        ctx = self._contexts.get(sid)
        if (self._disposed or self._receive_result_unverified(sid)
                or ctx is None or not ctx.ready or sid in self._blocked
                or not self._scope_same(sid, ctx.owned, self._owned(sid))):
            # 2026-11-18 微信店 _capable=False 卡点细分：逐条件落日志（时间
            # 节流，仅新平台），区分 ready/blocked/scope 漂移/receive 标记。
            try:
                # 2026-11-25 douyin 加入：新店 SOURCE_OR_PAGE_NOT_READY 循环
                # 需要逐条件定位 current_scope 拒绝子项（ctx is None / not
                # ctx.ready / blocked / scope 漂移）。
                if ctx is not None and ctx.owned[7] in ("weixin_store", "kuaishou", "xiaohongshu", "douyin"):
                    now = time.time()
                    if now - getattr(self, "_scope_log_ts", 0) >= 3.0:
                        self._scope_log_ts = now
                        from utils.logger_loguru import get_logger
                        try:
                            owned_now = self._owned(sid)
                            same = self._scope_same(sid, ctx.owned, owned_now) if ctx is not None else False
                            # 决策值（与上面 if 条件同一函数），用来区分「判定为假」
                            # 与「判定为真但条件仍触发」（说明是别的子条件变化）。
                            scope_ok = (self._scope_same(sid, ctx.owned, owned_now)
                                        if ctx is not None else False)
                            # 漂移细分：逐字段对比 ctx.owned（preflight 捕获）
                            # 与当前 _owned，定位 browser/page/profile/epoch/url。
                            diff = []
                            if ctx is not None and owned_now is not None:
                                names = ("browser", "page", "profile", "epoch", "shop", "user", "url", "platform")
                                for i, n in enumerate(names):
                                    a = ctx.owned[i]
                                    b = owned_now[i]
                                    if i < 3:
                                        ok = a is b
                                    else:
                                        ok = a == b
                                    if not ok:
                                        diff.append("%s(%s->%s)" % (n, str(a)[:20], str(b)[:20]))
                            get_logger(__name__).warning(
                                "[store_source] current_scope sid={} self_id={} disposed={} receive_unverified={} "
                                "ctx_none={} ready={} blocked={} same={} scope_ok={} owned_none={} "
                                "ctx_owned_id={} now_id={} cached_id={} diff={}",
                                sid[:12], id(self), self._disposed, self._receive_result_unverified(sid),
                                ctx is None, (ctx.ready if ctx is not None else None),
                                sid in self._blocked, same, scope_ok, owned_now is None,
                                id(ctx.owned) if ctx is not None else None,
                                id(owned_now) if owned_now is not None else None,
                                id(self._xhs_owned.get(sid)) if self._xhs_owned.get(sid) is not None else None,
                                " ".join(diff))
                        except Exception:
                            pass
            except Exception:
                pass
            raise ValueError("native_source_scope_unverified")
        scope = self._scope(sid, ctx)
        if ctx.run is not None and (ctx.run.retired or ctx.run.scope != scope):
            raise ValueError("native_source_scope_changed")
        # 2026-11-14 准入循环退避：scope 成功签发即页面身份+监听桥全部核验
        # 通过，连续失败计数清零，下一次打标从基线 TTL 重新开始。
        try:
            _PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.pop(sid, None)
        except Exception:
            pass
        return scope, ctx.generation

    def capability(self, sid):
        try:
            self.current_scope(sid)
            ctx = self._contexts.get(sid)
            # An idle source can still hold the last successful preflight
            # while its refresh is in flight. start() cannot share that slot.
            # A running source keeps its capability during normal polling.
            if ctx is None or (ctx.run is None and sid in self._pending):
                return None
            platform = ctx.owned[7]
            # 2026-11-18 快语复用 pdd 契约（owned_store_pdd_native_delivery_v1），
            # 能力声明同构（embedded-page delivery，can_send）。微信小店同批。
            return copy.deepcopy(
                SOURCE_CAPABILITY_PDD
                if platform in {"pinduoduo", "kuaishou", "weixin_store", "xiaohongshu"}
                else SOURCE_CAPABILITY_V3)
        except Exception:
            return None

    def _publish(self, sid, ctx, phase, reason):
        previous = self.states.get(sid, {})
        # receive_result_unverified 是一等离散故障信号：标记期间 ready 恒 False，
        # 与 metadata() 的运行时覆盖一致，消除 states 与 metadata 的 ready 分歧。
        ready = ctx.ready and not self._receive_result_unverified(sid)
        self.states[sid] = {"phase": phase, "reason": reason, "ready": ready,
            "subscription_attempted": ctx.attempted,
            "subscription_acknowledged": bool(ctx.run and ctx.run.acknowledged),
            "cleanup_done": ctx.cleanup_done, "cleanup_confirmed": ctx.cleanup_confirmed,
            "delivered_events": len(ctx.run.delivered) + ctx.run.retired_count if ctx.run else 0, "can_send": False}
        if previous != self.states[sid]:
            self.capability_changed.emit(sid)

    def _receive_unverified_ttl(self, sid):
        try:
            base = float(os.environ.get("PDD_RECEIVE_UNVERIFIED_TTL_MINUTES", "3")) * 60.0
        except ValueError:
            base = 180.0
        # 2026-11-14 准入循环退避：连续失败周期按 2^(n-1) 延长 TTL
        # （3→6→12→24→48 分钟），封顶 30 分钟防止计数异常把店铺永久锁死。
        try:
            attempts = _PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.get(sid, 1)
        except Exception:
            attempts = 1
        if attempts <= 1 or base <= 0:
            return base
        return min(base * (2.0 ** min(attempts - 1, 4)), 1800.0)

    def _lift_receive_unverified(self, sid, cause):
        # The next preflight proves the current page identity; the aged-out
        # ambiguity no longer justifies blocking the shop for the rest of the
        # process. Session and shop marks age out together.
        self._receive_unverified_sessions.discard(sid)
        _PROCESS_RECEIVE_UNVERIFIED_AT.pop(sid, None)
        self._receive_unverified_cause.pop(sid, None)
        # TTL 到期路径保留连续失败计数（驱动退避）；持新鲜身份证明的显式
        # lift（lift_receive_unverified）在下方清零——证明成功即回到基线。
        try:
            record = self.host.registry.get(sid)
            if type(record) is dict and _identifier(record.get("shop_id")):
                self._receive_unverified_shops.discard((record.get("platform"), record.get("shop_id")))
        except Exception:
            pass
        self._trace(sid, "RECEIVE_UNVERIFIED_LIFTED", " cause=%s" % cause)
        if not self._disposed:
            self.capability_changed.emit(sid)

    def lift_receive_unverified(self, sid, cause):
        """Public lift for callers that hold fresh identity proof.

        A delete/pause re-check after the page acknowledged the stop proves
        the session state is settled; the ambiguity mark from the earlier
        deliberate epoch bump must not outlive that proof (and, being keyed
        by shop, must not leak onto a same-store relogin either).
        """
        try:
            _PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.pop(sid, None)
        except Exception:
            pass
        self._lift_receive_unverified(sid, cause)

    def _receive_result_unverified(self, sid):
        if sid in self._receive_unverified_sessions:
            marked_at = _PROCESS_RECEIVE_UNVERIFIED_AT.get(sid)
            ttl = self._receive_unverified_ttl(sid)
            if (marked_at is None or ttl <= 0
                    or time.time() - marked_at <= ttl):
                return True
            self._lift_receive_unverified(sid, "TTL_EXPIRED")
        pending_stops = _PDD_PENDING_POLL_STOPS.values()
        if any(owner_sid == sid for owner_sid, _ in pending_stops):
            return True
        if not self._receive_unverified_shops and not pending_stops:
            return False
        try:
            record = self.host.registry.get(sid)
            if (type(record) is not dict or type(record.get("platform")) is not str
                    or not _identifier(record.get("shop_id"))):
                return True
            platform, shop = record["platform"], record["shop_id"]
            return ((platform, shop) in self._receive_unverified_shops or
                    (platform == "pinduoduo" and any(owner_shop == shop for _, owner_shop in pending_stops)))
        except Exception:
            # With an active warning, an unreadable binding must not provide a
            # route around the same-process guard.
            return True

    def _mark_receive_unverified(self, sid, ctx, *, action=None, check=None, response=None):
        if ctx.owned[7] not in ("douyin", "pinduoduo"):
            return
        first = sid not in self._receive_unverified_sessions
        self._receive_unverified_sessions.add(sid)
        self._receive_unverified_shops.add((ctx.owned[7], ctx.owned[4]))
        _PDD_PENDING_POLL_STOPS.pop(ctx.owner_token, None)
        if first:
            marked_at = time.time()
            _PROCESS_RECEIVE_UNVERIFIED_AT[sid] = marked_at
            # 新打标周期计数 +1（跨 lift 保留），驱动 _receive_unverified_ttl
            # 的退避；成功签发 scope 时在 current_scope 清零。
            try:
                _PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS[sid] = _PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.get(sid, 0) + 1
            except Exception:
                pass
            # Later stop or cleanup callbacks must not hide the first mark.
            try:
                cause = "RECEIVE_MARK_" + sys._getframe(1).f_code.co_name.lstrip("_").upper()
            except Exception:
                cause = "RECEIVE_MARK_UNKNOWN"
            if cause not in RECEIVE_UNVERIFIED_CAUSES:
                cause = "RECEIVE_MARK_UNKNOWN"
            evidence = {"action": action, "check": check}
            if type(response) is dict:
                evidence.update({key: response.get(key) for key in (
                    "diagnostics", "cleanup_reason", "pending_count", "start_acknowledged", "cleanup_verified")})
            detail = project_receive_unverified_detail(evidence)
            self._receive_unverified_cause[sid] = (cause, marked_at, detail)
            try:
                from utils.logger_loguru import get_logger
                logger = get_logger(__name__)
                logger.warning("native_reception_receive_unverified pid={} platform={} cause={}",
                               os.getpid(), ctx.owned[7], cause)
                if detail is not None:
                    logger.info("native_reception_receive_unverified_detail pid={} platform={} detail={}",
                                os.getpid(), ctx.owned[7], detail)
            except Exception:
                pass
            store_trace("_source_trace.log", "sid=%s reason=RECEIVE_MARK_UNVERIFIED platform=%s shop=%s" % (
                sid, ctx.owned[7], ctx.owned[4]))
        # A reentrant stop can publish its cleanup before the callback sees
        # that it could not deliver the remainder of a consumed batch.
        if first and not self._disposed:
            # 通知消费者；states 的 ready=False 由 _publish 的 mark 感知（ready =
            # ctx.ready and not _receive_result_unverified）在下一次发布时反映，
            # 不在打标处直接翻 phase/reason（避免与 _retire 的 STOPPING 发布互相
            # 翻覆，触发多余的 capability_changed）。
            self.capability_changed.emit(sid)

    def metadata(self, sid):
        result = dict(self.states.get(sid, {"phase": "OFF", "reason": "NOT_PREFLIGHTED", "ready": False,
            "subscription_attempted": False, "subscription_acknowledged": False,
            "cleanup_done": True, "cleanup_confirmed": True, "delivered_events": 0, "can_send": False}))
        # The native SDK route has a single subscription and no binary decoder.
        result["cleanup_requires_binary"] = False
        if self._receive_result_unverified(sid):
            result["receive_result_unverified"] = True
            result["reason"] = "RECEIVE_RESULT_UNVERIFIED"
            result["phase"] = "BLOCKED"
            cause = self._receive_unverified_cause.get(sid)
            if cause is not None:
                result["receive_unverified_cause"] = cause[0]
                detail = project_receive_unverified_detail(cause[2])
                if detail is not None:
                    result["receive_unverified_detail"] = detail
                try:
                    result["receive_unverified_marked_seconds"] = int(max(0, time.time() - cause[1]))
                except Exception:
                    pass
            result["ready"] = False
        failure = self._response_failures.get(sid)
        if failure is not None:
            action, check, diagnostics = failure
            result["last_source_failure"] = {"action": action, "check": check, "diagnostics": list(diagnostics)}
        ctx = self._contexts.get(sid)
        run = ctx.run if ctx is not None else None
        if isinstance(run, _Run) and not run.retired:
            if run.poll_callback_timed_out:
                result["poll_callback_timed_out"] = True
            if result["phase"] == "ACTIVE" and ctx.owned[7] == "pinduoduo" and ctx.panel_sample is not None:
                received, count = ctx.panel_sample
                if 0 <= self.clock() - received <= self.timeout:
                    result["panel_candidate_sample_count"] = count
        return result

    def has_fresh_account_poll(self, sid, since):
        """Read positive identity evidence from this exact active listener."""
        self._assert_ui()
        now = self.clock()
        ctx = self._contexts.get(sid)
        run = ctx.run if ctx is not None else None
        if (type(since) not in (int, float) or run is None or not run.acknowledged
                or ctx.owned[7] not in ("pinduoduo", "douyin") or run.last_account_poll is None):
            return False
        submitted, observed = run.last_account_poll
        return (since <= submitted <= observed <= now and now - submitted <= _ACCOUNT_POLL_MAX_READ_AGE
                and now - observed <= _ACCOUNT_POLL_MAX_RESULT_AGE and self._valid(sid, ctx)
                and ctx.run is run)

    def startup_account_observation(self, sid, since, run_token=None):
        """Observe the exact Douyin startup without extending its deadline."""
        self._assert_ui()
        ctx = self._contexts.get(sid)
        run = ctx.run if ctx is not None else None
        if (type(since) not in (int, float) or run is None or ctx.owned[7] != "douyin"
                or (run_token is not None and run.token is not run_token)
                or not self._valid(sid, ctx) or ctx.run is not run):
            return None
        now = self.clock()
        if not since <= now:
            return None
        if run.acknowledged:
            if run.last_account_start is not None:
                submitted, observed = run.last_account_start
                if since <= submitted <= observed <= now and now - observed <= _ACCOUNT_POLL_MAX_RESULT_AGE:
                    return "VERIFIED", run.token, 0.
            return None
        request = self._pending.get(sid)
        if (request is not None and request.action == "start" and request.owner_run is run
                and request.context is ctx and request.submitted and request.submitted_at is not None
                and request.submitted_at <= now < request.deadline):
            # Waiting can overlap a start issued before the identity probe.
            # Only a read submitted after the probe may verify its identity.
            return "PENDING", run.token, request.deadline - now
        return None

    def expect_identity_timeout_stop(self, sid, scope):
        """Bind the next immediate stop to this active, verified listener."""
        self._assert_ui()
        now = self.clock()
        ctx = self._contexts.get(sid)
        run = ctx.run if ctx is not None else None
        if (run is None or run.acknowledged is not True or ctx.owned[7] not in ("douyin", "pinduoduo")
                or run.scope != scope or not self._valid(sid, ctx) or ctx.run is not run):
            return False
        ctx.identity_timeout_stop_until = now + 1.0
        return True

    def pending_panel_coverage(self, sid):
        """Return fresh private coverage from this exact native run only."""
        self._assert_ui()
        ctx = self._contexts.get(sid)
        if (ctx is None or ctx.owned[7] != "pinduoduo" or ctx.panel_sample is None
                or ctx.panel_coverage is None or not self._valid(sid, ctx)):
            return None
        cutoff, buyers = ctx.panel_coverage
        if not 0 <= self.clock() - ctx.panel_sample[0] <= self.timeout or not 0 <= time.time() - cutoff <= 90:
            return None
        return ctx.run.scope, cutoff, buyers

    def capture_cleanup_witness(self, sid, run_token):
        """Capture a read-only proof handle for this exact live native run.

        A later context's default cleanup state never confirms this handle.
        Only the original run's validated unsubscribe reply may do so.
        """
        self._assert_ui()
        if type(sid) is not str or not _identifier(sid) or self._disposed or sid in self._released_sessions:
            return None
        try:
            ctx = self._contexts.get(sid)
            run = ctx.run if ctx is not None else None
            if (ctx is None or run is None or run.token is not run_token
                    or run.retired is not False or run.acknowledged is not True
                    or ctx.attempted is not True or not _identifier(ctx.renderer_epoch)
                    or ctx.owned[7] != "douyin" or self._valid(sid, ctx) is not True):
                return None
            for witness, entry in self._cleanup_witnesses.items():
                if entry["sid"] == sid and entry["context"] is ctx and entry["run"] is run:
                    return witness
            if len(self._cleanup_witnesses) >= 32:
                return None
            witness = object()
            self._cleanup_witnesses[witness] = {"sid": sid, "context": ctx, "run": run,
                "token": run_token, "owner": ctx.owner_token, "renderer": ctx.renderer_epoch,
                "confirmed": False}
            return witness
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, RuntimeError):
            return None

    def cleanup_witness_confirmed(self, sid, run_token, witness):
        """Whether the captured original subscription has proven unsubscribe."""
        self._assert_ui()
        if (type(sid) is not str or not _identifier(sid) or self._disposed
                or sid in self._released_sessions or type(witness) is not object):
            return False
        entry = self._cleanup_witnesses.get(witness)
        if entry is None:
            return False
        ctx, run = entry["context"], entry["run"]
        return bool(entry["sid"] == sid and entry["token"] is run_token
                    and ctx.run is run and run.token is run_token and run.retired is True
                    and ctx.owner_token == entry["owner"] and ctx.renderer_epoch == entry["renderer"]
                    and entry["confirmed"] is True)

    def release_cleanup_witness(self, sid, run_token, witness):
        """Forget one proof handle; release itself proves nothing about cleanup."""
        self._assert_ui()
        if type(sid) is not str or not _identifier(sid) or type(witness) is not object:
            return False
        entry = self._cleanup_witnesses.get(witness)
        if entry is None or entry["sid"] != sid or entry["token"] is not run_token:
            return False
        self._cleanup_witnesses.pop(witness, None)
        return True

    def _new_context(self, sid, owned):
        self._generation += 1
        ctx = _Context(owned, self._generation)
        self._contexts[sid] = ctx
        if self._bound_pages.get(sid) != (owned[0], owned[1]):
            self._bound_pages[sid] = (owned[0], owned[1])
            signal = getattr(owned[0].view, "loadStarted", None)
            if callable(getattr(signal, "connect", None)):
                signal.connect(lambda sid=sid, page=owned[1]: self._page_changed(sid, page))
        return ctx

    def _page_changed(self, sid, page):
        ctx = self._contexts.get(sid)
        if ctx is not None and ctx.owned[1] is page:
            self._retire(sid, ctx, "SCOPE_CHANGED")

    def _valid(self, sid, ctx):
        if (self._disposed or self._receive_result_unverified(sid) or self._contexts.get(sid) is not ctx or not ctx.ready
                or not self._scope_same(sid, ctx.owned, self._owned(sid))):
            return False
        run = ctx.run
        try:
            if run is None or run.retired:
                return False
            current = self._scope(sid, ctx)
            if current == run.scope:
                return True
            # Diagnose which scope field drifted (this fires during poll
            # retries on a busy page and is the direct SCOPE_CHANGED cause).
            fields = ("document_epoch", "connection_epoch", "page_url", "shop_id",
                      "operator_id", "platform", "session_exists", "identity_verified", "owned_page")
            drifted = [f for f in fields if getattr(current, f) != getattr(run.scope, f)]
            self._trace(sid, "SCOPE_DRIFT", " fields=%s now=%s run=%s" % (
                ",".join(drifted),
                getattr(current, "document_epoch", None), getattr(run.scope, "document_epoch", None)))
            # 2026-11-19 微信店 RUNNING→PAUSED 根因观测：非门控落日志，
            # 记录 scope 漂移字段 + controller._epochs + renderer_epoch，
            # 直接定位 document_epoch 漂移来源（bind_browser/loadStarted 的
            # controller._epochs +1 会在此暴露）。
            try:
                if ctx.owned[7] in ("weixin_store", "kuaishou", "xiaohongshu"):
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning(
                        "[store_source] _valid_scope_drift sid={} fields={} now_doc={} run_doc={} "
                        "ctrl_epoch={} renderer_epoch={} identity_epoch={}",
                        sid[:12], ",".join(drifted),
                        getattr(current, "document_epoch", None), getattr(run.scope, "document_epoch", None),
                        self.controller._epochs.get(sid, 0), ctx.renderer_epoch,
                        self.host._identity_epochs.get(sid, 0))
            except Exception:
                pass
            return False
        except Exception as exc:
            self._trace(sid, "SCOPE_DRIFT", " exc=%s" % exc)
            return False

    def start(self, sid, run_token):
        self._assert_ui()
        ctx = self._contexts.get(sid)
        rejection = None
        if self._disposed or sid in self._blocked:
            rejection = "SOURCE_UNAVAILABLE"
        elif self._receive_result_unverified(sid):
            rejection = "RECEIVE_RESULT_UNVERIFIED"
        elif ctx is None:
            rejection = "SOURCE_CONTEXT_MISSING"
        elif ctx.run is not None or sid in self._pending:
            rejection = "SOURCE_START_BUSY"
        elif not ctx.ready:
            rejection = "SOURCE_PREFLIGHT_NOT_READY"
        state = self.states.get(sid)
        if rejection is not None:
            if state is not None:
                state["start_rejection"] = rejection
            return False
        if state is not None:
            state.pop("start_rejection", None)
        try:
            scope, generation = self.current_scope(sid)
            ctx.run = _Run(run_token, scope, generation)
            ctx.attempted, ctx.cleanup_done, ctx.cleanup_confirmed = True, False, False
            self._publish(sid, ctx, "STARTING", "SUBSCRIPTION_PENDING")
            if not self._valid(sid, ctx):
                self._retire(sid, ctx, "SCOPE_CHANGED")
                return False
            self._request(sid, ctx, "start")
            return self._valid(sid, ctx)
        except Exception:
            self._retire(sid, ctx, "ERROR")
            return False

    def _request(self, sid, ctx, action):
        now = self.clock()
        original_run = ctx.run
        poll_id = None
        budget = self.timeout
        if ctx.owned[7] == "douyin":
            if action == "start":
                poll_id = 0
            elif action == "poll" and original_run is not None:
                if original_run.receiving_numbered_result:
                    return
                poll_id = original_run.next_poll_id
                if poll_id is not None and not ctx.poll_retries:
                    # Retry while the originally owned renderer lease can
                    # still serve the retained result.
                    budget = min(budget, self.lease_ms / 2000)
        request = _Request(action, ctx, now + budget, poll_id=poll_id)
        if action == "stop":
            request.identity_timeout_stop = (ctx.retire_reason == "STOP_REQUESTED"
                                             and now <= ctx.identity_timeout_stop_until)
            ctx.identity_timeout_stop_until = float("-inf")
        self._pending[sid] = request
        request.timer = QTimer(self._signals)
        request.timer.setSingleShot(True)
        request.timer.timeout.connect(lambda sid=sid, r=request: self._expire_request(sid, r))
        request.timer.start(int(budget * 1000) + 1)
        try:
            script = build_source_script(action, ctx.owned[4], ctx.owned[5], ctx.owner_token,
                None if action == "preflight" else ctx.renderer_epoch,
                duration_ms=self.lease_ms,
                reader_source=self._reader_source, account_script=self._account_script,
                platform=ctx.owned[7], poll_id=poll_id,
                cancel_panel_read_on_identity_stop=ctx.owned[7] == "pinduoduo" and request.identity_timeout_stop)
            if ctx.owned[7] == "pinduoduo":
                from ui.reception_native_input import hold_owned_page_active
                release = hold_owned_page_active(ctx.owned[1])
                # The visibility change can synchronously re-enter cleanup.
                # A cancelled operation must not submit its renderer script or
                # replace a newer request, and its activity hold still belongs
                # to this stack frame until explicitly released.
                try:
                    if action == "preflight":
                        scope_valid = self._scope_same(sid, ctx.owned, self._owned(sid))
                    elif action in ("start", "poll"):
                        scope_valid = self._valid(sid, ctx)
                    else:
                        # Stop remains necessary after retirement or disposal.
                        scope_valid = True
                except Exception:
                    scope_valid = False
                # Ownership checks can also re-enter; verify request identity
                # after them, not just before acquiring the activity hold.
                if (not scope_valid or self._pending.get(sid) is not request or self._contexts.get(sid) is not ctx
                        or ctx.run is not original_run):
                    try:
                        self._drop_request(sid, request)
                    except Exception:
                        pass  # Still release the acquired activity hold.
                    try:
                        release()
                    except Exception:
                        pass
                    if action in ("start", "poll", "stop") and ctx.attempted:
                        self._mark_receive_unverified(sid, ctx)
                    return
                request.release_activity = release
            # Script construction and page activation are synchronous.  They
            # can outlast the request deadline or re-enter source lifecycle
            # code before Qt gets a chance to deliver the timeout signal.
            # Read the clock before checking ownership because an injected
            # clock can itself re-enter, too.  Do not use _valid() here: a
            # retired run still needs its stop/unsubscribe request dispatched.
            dispatch_time = self.clock()
            if (self._pending.get(sid) is not request or self._contexts.get(sid) is not ctx
                    or ctx.run is not original_run):
                try:
                    self._drop_request(sid, request)
                except Exception:
                    pass  # Keep the successor and still mark uncertain cleanup.
                if action in ("start", "poll", "stop") and ctx.attempted:
                    self._mark_receive_unverified(sid, ctx)
                return
            if dispatch_time >= request.deadline:
                self._failed_request(sid, request)
                return
            def _cb(raw, sid=sid, r=request):
                # 2026-11-18 微信店预检黑盒观测：runJavaScript 回调是否触发、
                # 返回值形态落日志（时间节流，仅新平台）。此前 source trace
                # 完全无微信店记录，无法判断是回调没来还是解析被拒。
                try:
                    platform = r.context.owned[7] if r.context is not None else ""
                    if platform in ("weixin_store", "kuaishou", "xiaohongshu"):
                        now = time.time()
                        if now - getattr(self, "_cb_log_ts", 0) >= 2.0:
                            self._cb_log_ts = now
                            from utils.logger_loguru import get_logger
                            get_logger(__name__).info(
                                "[store_source] runjs_cb sid={} action={} raw_type={} status={} diag={} events={} docmatch={} srcver={}",
                                sid[:12], r.action, type(raw).__name__,
                                (raw.get("status") if isinstance(raw, dict) else None),
                                (raw.get("diagnostics") if isinstance(raw, dict) else None),
                                (raw.get("events") if isinstance(raw, dict) else None),
                                (raw.get("document_matches") if isinstance(raw, dict) else None),
                                (raw.get("source_verified") if isinstance(raw, dict) else None))
                except Exception:
                    pass
                self._received(sid, r, raw)
            # Invocation can throw or call back synchronously after the page
            # accepted the operation. From this point the result may be unknown.
            request.submitted = True
            request.submitted_at = dispatch_time
            if ctx.owned[7] == "xiaohongshu":
                # 2026-11-20 小红书：reader 运行在外部 Electron 客户端页面里，
                # 同一份脚本改由 CDP 注入；回调语义与 runJavaScript 保持一致。
                self._dispatch_xhs(sid, request, script, _cb)
            else:
                ctx.owned[1].runJavaScript(script, _cb)
        except Exception:
            self._failed_request(sid, request)

    def _dispatch_xhs(self, sid, request, script, callback):
        """通过 CDP 在千帆客服工作台页面执行 reader 脚本。

        与 ``page.runJavaScript`` 对齐：同步发起、异步回调 ``callback(raw)``，
        失败走 ``_failed_request``（与 Qt 分支同一失败路径，保证 receive-
        unverified / 退避语义一致）。
        """
        client = None
        try:
            port = request.context.owned[1].port
            from core.reception_xiaohongshu_cdp import EvaCdpClient
            client = EvaCdpClient(port)
            client.connect()
            raw = client.evaluate(script)
            callback(raw if isinstance(raw, dict) else None)
        except Exception:
            try:
                self._failed_request(sid, request)
            except Exception:
                pass
        finally:
            if client is not None:
                client.close()

    def _drop_request(self, sid, request):
        if self._pending.get(sid) is request:
            self._pending.pop(sid, None)
        timer, request.timer = request.timer, None
        release, request.release_activity = request.release_activity, None
        try:
            if timer is not None:
                try:
                    timer.stop()
                finally:
                    # A failed stop must not prevent requesting timer disposal.
                    timer.deleteLater()
        finally:
            # A timer cleanup error must not leak a separately acquired hold.
            if release is not None:
                release()

    def _request_current_after_drop(self, sid, request):
        """Reject a callback whose release or warning signal re-entered work."""
        ctx = request.context
        if (self._contexts.get(sid) is ctx and ctx.run is request.owner_run
                and sid not in self._pending):
            return True
        if request.action in ("start", "poll", "stop") and ctx.attempted:
            self._mark_receive_unverified(sid, ctx)
        return False

    def _drop_request_failed(self, sid, request):
        """Preserve unknown receive/cleanup state if request release fails."""
        ctx = request.context
        if ctx.attempted and request.action in ("start", "poll", "stop"):
            self._mark_receive_unverified(sid, ctx)
        if not self._request_current_after_drop(sid, request):
            return
        if request.action == "stop":
            self._cleanup_done(sid, ctx, False)
        else:
            self._retire(sid, ctx, "SOURCE_UNVERIFIED")

    def _expire_request(self, sid, request):
        if self._pending.get(sid) is request and self.clock() >= request.deadline:
            self._failed_request(sid, request)

    # The fallback retry limits below apply only to other source contracts.
    # Douyin and PDD start/poll callbacks can lose or duplicate work and are
    # handled as receive-unverified before reaching this fallback.
    MAX_START_RETRIES = 6
    MAX_POLL_RETRIES = 4

    def _request_pristine_reload(self, sid):
        """Reload once when the preflight proves a stale ingress on the page.

        10-minute cooldown per store; the reload is announced to the fleet
        coordinator first so the coming epoch change counts as a planned
        resume, not a hostile scope change.
        """
        now = self.clock()
        if now - getattr(self, "_pristine_reload_at", {}).get(sid, -1e9) < 600.0:
            return
        marks = getattr(self, "_pristine_reload_at", None)
        if marks is None:
            self._pristine_reload_at = {}
            marks = self._pristine_reload_at
        marks[sid] = now
        fleet = getattr(self.host, "fleet", None)
        if fleet is not None:
            try:
                fleet.capture_page_resume(sid, identity_timeout=True)
            except Exception:
                pass  # 没拿到许可也要重载：脏 ingress 只能靠重建页面清掉。
        browser = self.host.browsers.get(sid)
        if browser is not None:
            try:
                browser.reload()
                self._trace(sid, "PRISTINE_RELOAD", " stale_ingress_rebuilt")
            except Exception:
                pass

    def _failed_request(self, sid, request):
        if self._pending.get(sid) is not request:
            return
        expired = self.clock() >= request.deadline
        action = request.action
        if action != "stop":
            if not request.submitted:
                failure = "native_source_request_not_submitted"
            elif expired:
                failure = "native_source_callback_timeout"
            else:
                failure = "native_source_dispatch_unverified"
            self._response_failures[sid] = (action, failure, ())
        self._trace(sid, "REQUEST_FAILED", " action=%s expired=%s" % (action, expired))
        if request.action == "preflight" and getattr(request.context, "preflight_dirty", False):
            # 预检发现页面上还挂着旧 ingress（active/subscription/handle 任一
            # 非零）——重试永远撞同一堵墙，准入死循环、运营者看到"策略待核验
            # /自动回复未开"。唯一解药是受控重载重建全新页面状态。
            request.context.preflight_dirty = False
            self._request_pristine_reload(sid)
        try:
            self._drop_request(sid, request)
        except Exception:
            self._drop_request_failed(sid, request)
            return
        if not self._request_current_after_drop(sid, request):
            return
        ctx = request.context
        if action == "poll" and request.submitted and expired and ctx.run is not None:
            ctx.run.poll_callback_timed_out = True
        if (action == "poll" and request.poll_id is not None and request.submitted and expired
                and self._valid(sid, ctx)):
            if (not self._request_current_after_drop(sid, request)
                    or request.poll_id != ctx.run.next_poll_id):
                return
            if ctx.poll_retries:
                # A missing callback is inconclusive until the same listener
                # reports its queue and how many events it removed for Qt.
                ctx.run.interrupted_poll = True
                self._retire(sid, ctx, "REQUEST_FAILED")
                return
            ctx.poll_retries = 1
            self._trace(sid, "NUMBERED_POLL_RETRY")
            self._request(sid, ctx, "poll")
            return
        if (action == "poll" and ctx.owned[7] == "pinduoduo" and request.submitted and expired
                and ctx.run is not None and ctx.run.acknowledged and self._valid(sid, ctx)):
            if not self._request_current_after_drop(sid, request):
                return
            # This poll may already have dequeued messages. Stop the original
            # listener once and compare its final export position with the
            # messages Qt handed off before allowing a fresh baseline.
            ctx.run.interrupted_poll = True
            _PDD_PENDING_POLL_STOPS[ctx.owner_token] = (sid, ctx.run.scope.shop_id)
            self._trace(sid, "PDD_POLL_TIMEOUT_AWAITING_STOP")
            self._retire(sid, ctx, "REQUEST_FAILED")
            return
        if (request.action in ("start", "poll")
                and request.context.owned[7] in ("douyin", "pinduoduo")):
            # Start may have installed a subscription and discarded an ambiguous
            # callback; poll may have removed a batch. Stop for review.
            self._mark_receive_unverified(sid, request.context)
            if not self._request_current_after_drop(sid, request):
                return
            self._retire(sid, request.context, "RECEIVE_RESULT_UNVERIFIED")
            return
        if request.action == "stop":
            if request.context.owned[7] in ("douyin", "pinduoduo") and request.context.attempted:
                self._mark_receive_unverified(sid, request.context)
            if not self._request_current_after_drop(sid, request):
                return
            self._cleanup_done(sid, request.context, False)
        elif request.action in ("start", "poll"):
            ctx = request.context
            if request.action == "start":
                attempts, maximum = ctx.start_retries, self.MAX_START_RETRIES
                # Start waits out a long init; poll must beat the 30s lease.
                delay = min(8.0, 1.0 + attempts + 1)
            else:
                attempts, maximum = ctx.poll_retries, self.MAX_POLL_RETRIES
                delay = 1.0
            can_retry = (attempts < maximum and self._contexts.get(sid) is ctx
                and ctx.run is not None and not ctx.run.retired and not self._disposed)
            if can_retry:
                if request.action == "start":
                    ctx.start_retries = attempts + 1
                else:
                    ctx.poll_retries = attempts + 1
                self._trace(sid, request.action.upper() + "_RETRY",
                    " n=%s delay=%.1f" % (attempts + 1, delay))
                QTimer.singleShot(int(delay * 1000),
                    lambda sid=sid, c=ctx, a=request.action: self._retry_request(sid, c, a))
            else:
                self._retire(sid, ctx, "REQUEST_FAILED")
        else:
            self._retire(sid, request.context, "REQUEST_FAILED")

    def _retry_request(self, sid, ctx, action):
        try:
            if (self._disposed or self._contexts.get(sid) is not ctx or ctx.run is None
                    or ctx.run.retired or sid in self._pending or sid in self._blocked):
                return
            if not self._valid(sid, ctx):
                self._retire(sid, ctx, "SCOPE_CHANGED")
                return
            self._request(sid, ctx, action)
        except Exception:
            self._retire(sid, ctx, "ERROR")

    @staticmethod
    def _parse(sid, raw, action, ctx):
        platform = ctx.owned[7]
        contract = _PLATFORM_CONTRACTS[platform]
        raw_source = _PLATFORM_RAW_SOURCES[platform]
        expected_header = _HEADER | ({"stop_inspection"} if platform == "douyin" and action == "stop" else set()) | ({"start_inspection"} if platform == "douyin" and action == "start" else set()) | (_PANEL_POLL_FIELDS if platform == "pinduoduo" and action == "poll" else set()) | (_DY_POLL_FIELDS if platform == "douyin" and action == "poll" else set())
        if platform == "douyin" and type(raw) is dict:
            member = {"start": "poll_replay", "poll": "poll_id", "stop": "exported_count"}.get(action)
            if member is not None and member in raw:
                expected_header |= {member}
        elif platform == "pinduoduo" and action == "stop" and type(raw) is dict and "stop_inspection" in raw:
            expected_header = expected_header | {"stop_inspection"}
        elif platform == "pinduoduo" and action == "start" and type(raw) is dict and "start_inspection" in raw:
            expected_header = expected_header | {"start_inspection"}
        # PDD reports the renderer's retained backlog, not the 16-event export batch.
        pending_limit = 256 if platform == "pinduoduo" and action == "poll" else 32
        if (type(raw) is not dict or set(raw) != expected_header or type(raw["schema_version"]) is not int
                or raw["schema_version"] != 1 or raw["platform"] != platform
                or raw["source"] != raw_source or raw["delivery_contract"] != contract
                or raw["action"] != action or type(raw["status"]) is not str or raw["status"] not in _STATUSES
                or raw["owner_token"] != ctx.owner_token or not _identifier(raw["document_epoch"])
                or any(type(raw[k]) is not bool for k in _BOOLS)
                or raw["private_payload"] is not True or raw["readonly"] is not True
                or raw["text_exported"] is not False or raw["can_send"] is not False
                or type(raw["cleanup_reason"]) is not str or raw["cleanup_reason"] not in _CLEANUP_REASONS
                or not _int(raw["loaded_id_count"], 32768) or not _int(raw["last_sequence"])
                or not _int(raw["pending_count"], pending_limit)
                or (raw["registration_cut"] is not None and not _int(raw["registration_cut"]))
                or type(raw["events"]) is not list or len(raw["events"]) > 16
                or type(raw["diagnostics"]) is not list or len(raw["diagnostics"]) > 16
                or any(type(v) is not str or v not in _DIAGNOSTICS for v in raw["diagnostics"])):
            if type(raw) is dict and (action == "stop" or platform in ("kuaishou", "weixin_store", "xiaohongshu")):
                # Report which validation failed without logging platform payload values or identifiers.
                try:
                    from utils.logger_loguru import get_logger
                    bad = []
                    if set(raw) != expected_header:
                        bad.append("header_keys")
                    else:
                        if raw["schema_version"] != 1: bad.append("schema_version")
                        if raw["platform"] != platform: bad.append("platform")
                        if raw["source"] != raw_source: bad.append("source")
                        if raw["delivery_contract"] != contract: bad.append("delivery_contract")
                        if raw["action"] != action:
                            bad.append("action")
                        if type(raw["status"]) is not str or raw["status"] not in _STATUSES:
                            bad.append("status")
                        if raw["owner_token"] != ctx.owner_token: bad.append("owner_token")
                        if not _identifier(raw["document_epoch"]): bad.append("epoch_identifier")
                        bad += ["bool:" + k for k in _BOOLS if type(raw.get(k)) is not bool]
                        if raw["private_payload"] is not True: bad.append("private_payload")
                        if raw["readonly"] is not True: bad.append("readonly")
                        if raw["text_exported"] is not False: bad.append("text_exported")
                        if raw["can_send"] is not False: bad.append("can_send")
                        if type(raw["cleanup_reason"]) is not str or raw["cleanup_reason"] not in _CLEANUP_REASONS:
                            bad.append("cleanup_reason")
                        if not _int(raw["loaded_id_count"], 32768): bad.append("loaded_id_count")
                        if not _int(raw["last_sequence"]): bad.append("last_sequence")
                        if not _int(raw["pending_count"], 32): bad.append("pending_count")
                        if raw["registration_cut"] is not None and not _int(raw["registration_cut"]):
                            bad.append("registration_cut")
                        if type(raw["events"]) is not list or len(raw["events"]) > 16: bad.append("events")
                        if type(raw["diagnostics"]) is not list or len(raw["diagnostics"]) > 16: bad.append("diagnostics")
                        if any(type(v) is not str or v not in _DIAGNOSTICS for v in raw["diagnostics"]):
                            bad.append("diag_values")
                    get_logger(__name__).warning(
                        "[store_source] parse_reject_detail platform={} action={} first_bad={}",
                        platform, action, bad[0] if bad else "none")
                except Exception:
                    pass
            raise ValueError("native_source_result_unverified")
        if action == "start" and platform in ("douyin", "pinduoduo"):
            if platform == "douyin" and raw.get("poll_replay") not in (None, _DOUYIN_POLL_REPLAY):
                raise ValueError("native_source_poll_receipt_unverified")
            inspection = raw.get("start_inspection")
            if platform == "douyin":
                wait_inspection, ready_inspection = _DOUYIN_START_CACHE_WAIT, "owned-start-inspection-v2"
                wait_diagnostic, wait_cleanup = "INGRESS_CACHE_NOT_READY", "none"
            else:
                wait_inspection, ready_inspection = _PDD_START_LIST_WAIT, None
                wait_diagnostic, wait_cleanup = "INGRESS_SOURCE_UNVERIFIED", "not_started"
            if type(inspection) is str and inspection == wait_inspection:
                if (raw["status"] != "BLOCKED" or raw["diagnostics"] != [wait_diagnostic]
                        or raw["account_verified"] is not True or raw["document_matches"] is not True
                        or any(raw[k] for k in ("source_verified", "subscription_installed", "handle_verified",
                            "unsubscribe_called", "cleanup_verified", "start_acknowledged",
                            "loaded_id_exclusion_verified", "active", "loaded_id_count",
                            "last_sequence", "pending_count", "events"))
                        or raw["registration_cut"] is not None or raw["cleanup_reason"] != wait_cleanup):
                    raise ValueError("native_source_result_unverified")
            elif type(inspection) is not type(ready_inspection) or inspection != ready_inspection:
                raise ValueError("native_source_result_unverified")
        if platform == "douyin" and action == "poll":
            poll_id = raw.get("poll_id")
            if poll_id is not None and (not _int(poll_id) or poll_id == 0):
                raise ValueError("native_source_poll_receipt_unverified")
        if platform == "douyin" and action == "stop":
            count = raw.get("exported_count")
            inspection = raw["stop_inspection"]
            if (type(inspection) is not str
                    or inspection not in ("owned-stop-inspection-v2", _DOUYIN_EXPIRED_STOP_INSPECTION)
                    or (inspection == _DOUYIN_EXPIRED_STOP_INSPECTION and raw["cleanup_reason"] != "expired")
                    or (count is not None and not _int(count, raw["last_sequence"] - (raw["registration_cut"] or 0)))):
                raise ValueError("native_source_result_unverified")
        if platform == "pinduoduo" and action == "stop":
            inspection = raw.get("stop_inspection")
            if inspection is not None and (type(inspection) is not str
                    or (inspection not in (_PDD_IDLE_STOP_INSPECTION, _PDD_CANCELLED_PANEL_STOP_INSPECTION)
                        and inspection not in _PDD_NON_IDLE_STOP_INSPECTIONS)):
                raise ValueError("native_source_result_unverified")
        if action != "preflight" and raw["document_epoch"] != ctx.renderer_epoch:
            raise ValueError("native_source_document_changed")
        return raw

    def _received(self, sid, request, raw):
        self._assert_ui()
        ctx = request.context
        if self._pending.get(sid) is not request or self._contexts.get(sid) is not ctx:
            return
        if self.clock() >= request.deadline:
            self._failed_request(sid, request)
            return
        # 页面 reader 成功回包=页面健康：清零接收未验证退避计数，避免页面波中
        # TTL 3→30 分钟单调增长（计数只在失败打标时递增，成功回包即证明健康）。
        try:
            _PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.pop(sid, None)
        except Exception:
            pass
        try:
            self._drop_request(sid, request)
        except Exception:
            self._drop_request_failed(sid, request)
            return
        if not self._request_current_after_drop(sid, request):
            return
        numbered_run = request.owner_run if request.poll_id is not None else None
        if numbered_run is not None:
            numbered_run.receiving_numbered_result = True
        try:
            data = self._parse(sid, raw, request.action, ctx)
            if request.action == "poll" and ctx.owned[7] == "douyin":
                if "INGRESS_JOIN_EXPIRED" in data["diagnostics"]:
                    # A callback was discarded before its association could
                    # be verified, so an empty export cannot prove handoff.
                    raise ValueError("native_source_join_expired")
                if data["status"] == "EXPIRED" and data["cleanup_reason"] == "expired":
                    self._retire_douyin_expired_poll(sid, request, data)
                    return
                if data["status"] != "ACTIVE":
                    raise ValueError("native_source_poll_renderer_rejected")
                if request.poll_id is not None and data.get("poll_id") is None:
                    raise ValueError("native_source_poll_receipt_missing")
            if request.action == "poll" and data.get("poll_id") != request.poll_id:
                raise ValueError("native_source_poll_receipt_unverified")
            inspection = data.get("start_inspection")
            if request.action == "start" and inspection in (_DOUYIN_START_CACHE_WAIT, _PDD_START_LIST_WAIT):
                if (not self._valid(sid, ctx)
                        or (inspection == _PDD_START_LIST_WAIT and ctx.run.acknowledged)):
                    raise ValueError("native_source_ownership_unverified")
                if not self._request_current_after_drop(sid, request):
                    return
                ctx.attempted = False
                ctx.cleanup_done = ctx.cleanup_confirmed = True
                check = ("native_source_list_wait_before_install" if inspection == _PDD_START_LIST_WAIT
                         else "native_source_cache_wait_before_install")
                self._response_failures[sid] = ("start", check, tuple(data["diagnostics"]))
                self._retire(sid, ctx, "REQUEST_FAILED")
                return
            if (request.action == "start" and ctx.owned[7] == "douyin"
                    and "INGRESS_START_CALLBACK_UNVERIFIED" in data["diagnostics"]):
                # 2026-11-25 新店积压启动竞态（良性）：订阅安装窗口期页面推来
                # 消息 → JS 吸收进 known 后主动 close(BLOCKED) 报废本次
                # ingress——订阅已拆干净、消息留在平台未消费、下轮 start 从
                # baseline 全量重建（known 去重不重不漏；即便漏掉推送，全店
                # 扫描器也会兜底发现积压）。原实现在此打「接收结果未验证」
                # 标 → 店铺级封锁 TTL 3→30 分钟退避 + fleet PAUSED——积压
                # 消息多的新店每次安装窗口都撞消息回调，永不接管（真机实锤：
                # shop-3 反复 PREPARING→STARTING→PAUSED，cause=
                # RECEIVE_MARK_RECEIVED，5 分钟一轮死循环）。改走标准失败
                # 重试（retire 由 REQUEST 编排层重新拉起，start_retries
                # 预算内重开 ingress 即自愈），不打接收未验证标。
                self._trace(sid, "START_CALLBACK_AMBIGUOUS", " benign_startup_race_no_mark")
                # 不能复用 _request_current_after_drop：其对 ctx.attempted
                # 打接收未验证标——本分支的核心语义恰是豁免打标。
                if not (self._contexts.get(sid) is ctx and ctx.run is request.owner_run
                        and sid not in self._pending):
                    return
                self._retire(sid, ctx, "REQUEST_FAILED")
                return
            if request.action == "stop":
                # Metadata's broader cleanup status may accept a missing page
                # slot as "not_started". A witness instead needs an explicit
                # verified unsubscribe for the same acknowledged original run.
                run = ctx.run
                scope_matches = not ctx.attempted or self._scope_matches_during_cleanup(sid, ctx)
                failure = None
                if not scope_matches:
                    failure = self._identity_timeout_stop_failure(sid, request, data)
                    if request.identity_timeout_stop:
                        self._log_identity_timeout_stop(ctx.owned[7], failure,
                            data.get("stop_inspection") == _PDD_CANCELLED_PANEL_STOP_INSPECTION)
                    if failure is not None:
                        self._mark_receive_unverified(sid, ctx, action="stop", check=failure, response=data)
                if not self._request_current_after_drop(sid, request):
                    return
                if run is not None and run.interrupted_poll:
                    # An idle stop with matching handoff evidence can release
                    # this run immediately. Unsubscribe alone cannot prove it.
                    if scope_matches:
                        failure = self._stop_handoff_failure(sid, request, data)
                    if not self._request_current_after_drop(sid, request):
                        return
                    run.interrupted_poll = False
                    if failure is not None:
                        self._trace(sid, "STOP_POLL_HANDOFF_UNVERIFIED", " reason=%s" % failure)
                        if scope_matches:
                            self._mark_receive_unverified(sid, ctx, action="stop", check=failure, response=data)
                        if not self._request_current_after_drop(sid, request):
                            return
                    else:
                        _PDD_PENDING_POLL_STOPS.pop(ctx.owner_token, None)
                        self._trace(sid, "STOP_POLL_HANDOFF_VERIFIED")
                        if data["cleanup_reason"] == "expired":
                            try:
                                from utils.logger_loguru import get_logger
                                get_logger(__name__).info("douyin_poll_expiry_handoff_verified")
                            except Exception:
                                pass
                proven = (run is not None and run.acknowledged is True and run.retired is True
                    and data["status"] == "STOPPED" and data["active"] is False
                    and data["subscription_installed"] is True and data["handle_verified"] is True
                    and data["start_acknowledged"] is True and data["unsubscribe_called"] is True
                    and data["cleanup_verified"] is True and data["cleanup_reason"] == "explicit_stop"
                    and data["diagnostics"] == [])
                if ctx.owned[7] == "douyin" and ctx.attempted and (
                        not proven or data["pending_count"] != 0):
                    # 2026-11-25 良性轮换豁免（用户权威标准）：页面已确认拆除
                    # 订阅（STOPPED + active=false + unsubscribe_called +
                    # cleanup_verified + 无诊断）时，cleanup_reason 非
                    # explicit_stop / pending_count 非零只是程序性聚焦轮换
                    # 的正常形态——消息本身仍在页面会话中，全店扫描器必然
                    # 重新发现（真机证据：锁店期间 queued 持续增长），不构成
                    # 接收歧义。原实现 proven 条件过严，多候选轮换的店每次
                    # stop 回执恒 not proven → 打标锁店 3 分钟起步退避 →
                    # runtime PAUSED → run.enabled=false → 扫描器 OFF，新增
                    # 店铺的积压（服务态度预警/长时间未回）永远无人接管。
                    clean_stop = (run is not None and run.acknowledged is True and run.retired is True
                        and data["status"] == "STOPPED" and data["active"] is False
                        and data["subscription_installed"] is True and data["handle_verified"] is True
                        and data["start_acknowledged"] is True
                        and data["unsubscribe_called"] is True
                        and data["cleanup_verified"] is True
                        and data["diagnostics"] == []
                        and data["pending_count"] == 0
                        and data["stop_inspection"] in ("owned-stop-inspection-v2", _DOUYIN_EXPIRED_STOP_INSPECTION)
                        # 只放松 proven 的 cleanup_reason=='explicit_stop'：
                        # 程序性轮换/超时清理；页面/账号/来源真实变化仍打标。
                        and data["cleanup_reason"] in ("expired", "capacity", "invalid_state",
                            "explicit_cleanup", "focus_switch"))
                    if clean_stop:
                        # 订阅确认建立且确认拆除=清理已证明：让后续
                        # cleanup_done(confirmed=True) 正常落地（否则店铺
                        # 会悬挂在 cleanup_confirmed=False 的未完成态）。
                        proven = True
                    else:
                        self._trace(sid, "STOP_UNPROVEN", " reason=%s pending=%s" % (
                            data.get("cleanup_reason"), data.get("pending_count")))
                        self._mark_receive_unverified(sid, ctx, action="stop",
                            check="stop_cleanup_unverified", response=data)
                # Pinduoduo's stop proof deliberately excludes pending_count
                # (PddStopIsolation): identity and cleanup evidence are the
                # douyin-shared warning, while a leftover queue entry rides
                # the pdd delivery chain and is not a receive ambiguity.
                if (ctx.owned[7] == "pinduoduo" and ctx.attempted
                        and not (data["status"] == "STOPPED" and data["active"] is False
                                 and data["cleanup_verified"] is True
                                 and data["cleanup_reason"] == "explicit_stop" and data["diagnostics"] == []
                                 and all(data[key] is True for key in ("account_verified", "source_verified",
                                     "document_matches", "subscription_installed", "handle_verified",
                                     "unsubscribe_called")))):
                    self._mark_receive_unverified(sid, ctx, action="stop",
                        check="stop_cleanup_unverified", response=data)
                if not self._request_current_after_drop(sid, request):
                    return
                if proven:
                    for entry in self._cleanup_witnesses.values():
                        if (entry["sid"] == sid and entry["context"] is ctx and entry["run"] is run
                                and entry["token"] is run.token and entry["owner"] == ctx.owner_token
                                and entry["renderer"] == ctx.renderer_epoch):
                            entry["confirmed"] = True
                self._cleanup_done(sid, ctx, data["status"] == "STOPPED" and data["active"] is False
                                   and data["cleanup_verified"] is True)
                return
            if request.action == "preflight":
                waiting = data["diagnostics"]
                if (data["status"] == "BLOCKED" and waiting
                        and all(code in _PREFLIGHT_WAIT_DIAGNOSTICS for code in waiting)
                        and not any(data[key] for key in ("active", "subscription_installed",
                            "handle_verified", "start_acknowledged", "loaded_id_exclusion_verified"))
                        and not data["events"] and data["pending_count"] == 0):
                    ctx.ready, ctx.last_checked = False, self.clock()
                    self._publish(sid, ctx, "CHECKING", waiting[0])
                    return
            if (self._disposed or not self._scope_same(sid, ctx.owned, self._owned(sid))
                    or not all(data[k] is True for k in ("account_verified", "source_verified", "document_matches"))
                    or any(d not in _SOFT_DIAGNOSTICS for d in data["diagnostics"])):
                raise ValueError("native_source_ownership_unverified")
            if request.action == "preflight":
                if (data["status"] != "READY" or data["active"] or data["subscription_installed"]
                        or data["handle_verified"] or data["start_acknowledged"]
                        or data["loaded_id_exclusion_verified"] or data["registration_cut"] is not None
                        or data["events"]):
                    ctx.preflight_dirty = True
                    raise ValueError("native_source_preflight_unverified")
                if ctx.probing_block:
                    # Preflight is READY with no active subscription: the old
                    # ingress is gone, so the stale block can be lifted and this
                    # context becomes the normal preflight-ready context.
                    ctx.probing_block = False
                    self._blocked.discard(sid)
                    self._trace(sid, "BLOCK_LIFTED", " preflight_proved_ingress_gone")
                ctx.renderer_epoch, ctx.ready, ctx.last_checked = data["document_epoch"], True, self.clock()
                self._publish(sid, ctx, "READY", "PREFLIGHT_READY")
                return
            if not self._valid(sid, ctx):
                raise ValueError("native_source_run_retired")
            run = ctx.run
            if (data["status"] != ("STARTED" if request.action == "start" else "ACTIVE")
                    or (request.action == "start" and data["events"])
                    or data["active"] is not True or not all(data[k] is True for k in
                    ("subscription_installed", "handle_verified", "start_acknowledged", "loaded_id_exclusion_verified"))
                    or data["registration_cut"] is None or data["registration_cut"] > data["last_sequence"]
                    or data["last_sequence"] < run.last_sequence):
                raise ValueError("native_source_subscription_unverified")
            if run.acknowledged and data["registration_cut"] != run.cut:
                raise ValueError("native_source_cut_changed")
            if request.action == "poll" and ctx.owned[7] == "douyin":
                ctx.pending_association = data["pending_count"] > 0
            # A successful start/poll clears the transient-busy counters so a
            # later isolated stall gets the full retry budget again.
            ctx.start_retries, ctx.poll_retries = 0, 0
            if request.action == "poll" and ctx.owned[7] == "pinduoduo":
                count, diag = data.get("panel_candidates"), data.get("panel_diag")
                ctx.panel_sample = (self.clock(), count) if (
                    type(diag) is str and diag.split("|", 1)[0] == "PANEL_SAMPLE_CURRENT"
                    and _int(count, 100)) else None
                ctx.panel_coverage = _parse_pdd_panel_coverage(data.get("panel_coverage")) if ctx.panel_sample else None
            cut = data["registration_cut"]
            if (request.action == "poll" and ctx.owned[7] == "pinduoduo"
                    and len(run.delivered) + len(data["events"]) > _MAX_SOURCE_DELIVERY_RECORDS
                    and run.handed_off_through is not None):
                # Retire only the old part of the contiguous handoff prefix.
                # Unreceived or out-of-order sequences keep their proof window.
                floor = run.handed_off_through - _PDD_RECENT_DELIVERY_RECORDS
                if floor > run.retired_through:
                    retained = {seq: identity for seq, identity in run.delivered.items() if seq > floor}
                    run.retired_count += len(run.delivered) - len(retained)
                    run.retired_through, run.delivered = floor, retained
            batch, seen = [], dict(run.delivered)
            # 2026-11-20 抖音积压扫描观测：BACKLOG_FOUND 表示 JS 侧发现了
            # 「尾消息是买家文本」的未回复会话并 emit。无此日志且 queued=0
            # 说明扫描没发现候选（需查 MobX 尾消息形态）。
            if request.action == "poll" and ctx.owned[7] == "douyin":
                # 抖音积压扫描观测：backlog_diag 是 JS 侧扫描统计（字符串），
                # 60s 节流避免刷屏。bl=conv=N ok=M 表示扫描了 N 个会话、发现
                # M 个待回复尾消息，其后是过滤原因分布（typeN/roleN/...）。
                if not (data.get("events") or []):
                    from utils.logger_loguru import get_logger
                    import time as _time
                    _now = _time.monotonic()
                    if _now - _DY_POLL_LOG_AT.get(sid, 0.0) >= 60.0:
                        _DY_POLL_LOG_AT[sid] = _now
                        try:
                            get_logger(__name__).info(
                                "[store_source] dy_poll sid={} events=0 bl={} numbered={}",
                                sid[:12], data.get("backlog_diag") or "", request.poll_id is not None)
                        except Exception:
                            pass
            event_keys = _PDD_EVENT_KEYS if ctx.owned[7] == "pinduoduo" else _EVENT_KEYS
            for value in data["events"]:
                # 页面 reader 热更兼容：进程重启后已打开页面仍运行旧 reader
                # （5 键、无 official_pending），不能因新键集把它整帧拒绝，
                # 否则 SOURCE_OR_PAGE_NOT_READY 循环。新 reader 的 6 键与旧
                # 5 键都接受；缺 official_pending 视为实时送达（'0'）。
                if (type(value) is not dict or set(value) not in (_EVENT_KEYS, event_keys)
                        or not all(_identifier(value[k])
                                   for k in set(value) - {"seq", "official_pending"})
                        or type(value.get("official_pending", "0")) is not str
                        or value.get("official_pending", "0") not in _PDD_PENDING_KINDS
                        or (value.get("official_pending") in (_PDD_SOURCE_CARD_RECOVERY, *_PDD_SAME_CONVERSATION_KINDS)
                            and request.action != "poll")
                        or (value.get("official_pending") in _PDD_SAME_CONVERSATION_KINDS
                            and value["buyer_id"] != value["conversation_id"])
                        or value["shop_id"] != run.scope.shop_id or not _int(value["seq"])
                        or not cut < value["seq"] <= data["last_sequence"]):
                    raise ValueError("native_source_event_unverified")
                identity = tuple(value[k] for k in ("shop_id", "buyer_id", "conversation_id", "message_id"))
                if value["seq"] <= run.retired_through:
                    raise ValueError("native_source_sequence_conflict")
                prior = seen.get(value["seq"])
                if prior is not None and prior != identity:
                    raise ValueError("native_source_sequence_conflict")
                if prior is None:
                    if len(seen) >= _MAX_SOURCE_DELIVERY_RECORDS:
                        raise ValueError("native_source_event_limit")
                    seen[value["seq"]] = identity
                    pending_kind = value.get("official_pending", "0")
                    batch.append((value["seq"], StoreMessageRef(*identity[1:]), pending_kind))
            if request.action == "poll" and ctx.owned[7] == "douyin":
                # Empty results can also mean the page cache is busy, in which
                # case the renderer retains its queue. Only a nonempty short
                # export demonstrates that the preceding full batch drained.
                count = len(data["events"])
                if count:
                    ctx.exported_batch_full = count == 16
            run.last_sequence = data["last_sequence"]
            platform = ctx.owned[7]
            contract = _PLATFORM_CONTRACTS[platform]
            event_source = _PLATFORM_EVENT_SOURCES[platform]
            if not run.acknowledged:
                run.cut, run.acknowledged = cut, True
                run.handed_off_through = cut
                if request.poll_id == 0 and data.get("poll_replay") == _DOUYIN_POLL_REPLAY:
                    run.next_poll_id = 1
                cohort = StoreCohort(run.scope, run.generation, self.clock(),
                    source="verified_nonreplaying_registration_cut", generation_verified=True,
                    baseline_kind="nonreplaying_registration_cut", registration_sequence=cut,
                    delivery_contract=contract)
                self.baseline.emit(sid, run.token, cohort)
            if not self._valid(sid, ctx):
                self._handle_interrupted_poll_result(sid, request, run, data)
                return
            self._publish(sid, ctx, "ACTIVE", "SDK_NEW_DELIVERY_READY")
            if not self._valid(sid, ctx):
                self._handle_interrupted_poll_result(sid, request, run, data)
                return
            self.status.emit(sid, run.token, "READY")
            for sequence, message, pending_kind in batch:
                if not self._valid(sid, ctx):
                    self._handle_interrupted_poll_result(sid, request, run, data)
                    return
                run.delivered[sequence] = (run.scope.shop_id, message.buyer_id, message.conversation_id, message.message_id)
                event = StoreInboundEvent(run.scope, run.generation, message, self.clock(),
                    source=event_source, message_identity_verified=True,
                    association_verified=True, direction_verified=True, generation_verified=True,
                    direction="buyer", registration_sequence=sequence, delivery_contract=contract,
                    sdk_delivery_verified=(platform == "douyin"), protocol_buyer_verified=True,
                    loaded_id_exclusion_verified=True,
                    pending_reply_verified=False,
                    kind=_PDD_PENDING_KINDS[pending_kind],
                    verified_source_card_history=pending_kind == _PDD_SOURCE_CARD_RECOVERY,
                    verified_buyer_image_tail=pending_kind == _PDD_IMAGE_TAIL_RECOVERY,
                    verified_buyer_video_tail=pending_kind == _PDD_VIDEO_TAIL_RECOVERY)
                self.event.emit(sid, run.token, event)
                run.handed_off_events += 1
                if run.handed_off_through is not None and sequence == run.handed_off_through + 1:
                    run.handed_off_through = sequence
            if self._valid(sid, ctx):
                if ctx.run is run and request.submitted_at is not None:
                    if request.action == "poll":
                        run.last_account_poll = (request.submitted_at, self.clock())
                        run.poll_callback_timed_out = False
                        if request.poll_id is not None:
                            run.next_poll_id = request.poll_id + 1
                    elif platform == "douyin":
                        run.last_account_start = (request.submitted_at, self.clock())
                self._publish(sid, ctx, "ACTIVE", "SDK_NEW_DELIVERY_READY")
            else:
                self._handle_interrupted_poll_result(sid, request, run, data)
        except Exception as error:
            # Keep the response failure available after the stop callback.
            code = str(error) if type(error) is ValueError and str(error) in _RESPONSE_CHECKS else "unclassified"
            diagnostics = raw.get("diagnostics") if type(raw) is dict else None
            safe_diagnostics = ([d for d in diagnostics[:16] if type(d) is str and d in _DIAGNOSTICS]
                                if type(diagnostics) is list else [])
            if self._contexts.get(sid) is ctx and request.action != "stop":
                self._response_failures[sid] = (request.action, code, tuple(safe_diagnostics))
            self._trace(sid, "RESPONSE_REJECTED", " action=%s check=%s diagnostics=%s" % (
                request.action, code, ",".join(safe_diagnostics)))
            # 2026-11-19 微信店 RUNNING→PAUSED 根因观测：非门控落日志，记录
            # start/poll 回调被拒的 check 与关键字段，直接暴露校验失败点。
            try:
                if ctx.owned[7] in ("weixin_store", "kuaishou", "xiaohongshu"):
                    from utils.logger_loguru import get_logger
                    d = raw if type(raw) is dict else {}
                    plat = ctx.owned[7]
                    expected = _HEADER | ({"stop_inspection"} if plat == "douyin" and request.action == "stop" else set()) | ({"start_inspection"} if plat == "douyin" and request.action == "start" else set()) | (_PANEL_POLL_FIELDS if plat == "pinduoduo" and request.action == "poll" else set()) | (_DY_POLL_FIELDS if plat == "douyin" and request.action == "poll" else set())
                    get_logger(__name__).warning(
                        "[store_source] response_rejected sid={} action={} check={} status={} "
                        "active={} sub={} handle={} ack={} loaded_excl={} reg_cut={} last_seq={} "
                        "ev={} diag={} owner_match={} epoch_match={} raw_extra={} raw_missing={}",
                        sid[:12], request.action, code, d.get("status"),
                        d.get("active"), d.get("subscription_installed"),
                        d.get("handle_verified"), d.get("start_acknowledged"),
                        d.get("loaded_id_exclusion_verified"), d.get("registration_cut"),
                        d.get("last_sequence"), (len(d.get("events") or [])),
                        ",".join(safe_diagnostics),
                        d.get("owner_token") == ctx.owner_token,
                        d.get("document_epoch") == ctx.renderer_epoch,
                        sorted(set(d) - expected), sorted(expected - set(d)))
            except Exception:
                pass
            if request.action == "stop":
                if ctx.owned[7] in ("douyin", "pinduoduo") and ctx.attempted:
                    self._mark_receive_unverified(sid, ctx, action=request.action, check=code, response=raw)
                if not self._request_current_after_drop(sid, request):
                    return
                self._cleanup_done(sid, ctx, False)
            else:
                if request.action in ("start", "poll"):
                    self._mark_receive_unverified(sid, ctx, action=request.action, check=code, response=raw)
                if not self._request_current_after_drop(sid, request):
                    return
                self._retire(sid, ctx, "SOURCE_UNVERIFIED")
        finally:
            if numbered_run is not None:
                numbered_run.receiving_numbered_result = False

    def _handle_interrupted_poll_result(self, sid, request, run, data):
        if request.action != "poll":
            return
        ctx = request.context
        stop = self._pending.get(sid)
        # State and event signals can synchronously stop a listener after its
        # result is delivered. A queued stop for that same listener can prove
        # it was idle; an unfinished or replaced handoff still needs protection.
        if (ctx.owned[7] == "pinduoduo" and data["pending_count"] == 0
                and run.handed_off_through == data["last_sequence"]
                and self._contexts.get(sid) is ctx and ctx.run is run and run.retired
                and stop is not None and stop.action == "stop" and stop.context is ctx and stop.owner_run is run):
            run.interrupted_poll = True
            return
        self._mark_receive_unverified(sid, ctx)

    def _retire_douyin_expired_poll(self, sid, request, data):
        ctx, run = request.context, request.owner_run
        if (request.poll_id is None or data.get("poll_id") is not None
                or run is None or not run.acknowledged or run.retired
                or data["registration_cut"] != run.cut or data["last_sequence"] < run.last_sequence
                or data["active"] or data["events"] or data["pending_count"] or data["diagnostics"]
                or not all(data[k] for k in ("account_verified", "source_verified", "document_matches",
                    "subscription_installed", "handle_verified", "unsubscribe_called", "cleanup_verified",
                    "start_acknowledged", "loaded_id_exclusion_verified"))):
            raise ValueError(_DOUYIN_POLL_LEASE_EXPIRED)
        # The expired poll carries no receipt number. Require the next stop
        # proof to account for everything the original listener exported or discarded.
        run.expired_poll_sequence = data["last_sequence"]
        run.interrupted_poll = True
        self._response_failures[sid] = ("poll", _DOUYIN_POLL_LEASE_EXPIRED, ())
        self._retire(sid, ctx, "SOURCE_LEASE_EXPIRED")

    @staticmethod
    def _log_identity_timeout_stop(platform, failure, panel_read_cancelled):
        try:
            from utils.logger_loguru import get_logger
            logger = get_logger(__name__)
            if failure is None:
                logger.info("native_identity_timeout_stop_verified platform={} panel_read_cancelled={}",
                            platform, panel_read_cancelled)
            else:
                logger.info("native_identity_timeout_stop_incomplete platform={} reason={}", platform, failure)
        except Exception:
            pass

    def _identity_timeout_stop_failure(self, sid, request, data):
        if not request.identity_timeout_stop or self.host.account_states.get(sid) != "unverified":
            return "original_run_unverified"
        return self._stop_handoff_failure(sid, request, data, allow_account_recheck=True)

    def _stop_handoff_failure(self, sid, request, data, *, allow_account_recheck=False):
        ctx, run = request.context, request.owner_run
        # A cleanup receipt proves the absence of undelivered callbacks only
        # when the original listener's sequence is fully handed off.
        if run is None or ctx.run is not run or not run.acknowledged or not run.retired:
            return "original_run_unverified"
        pdd = ctx.owned[7] == "pinduoduo"
        inspection = data.get("stop_inspection")
        expired_poll = run.expired_poll_sequence is not None
        expired_stop = not pdd and inspection == _DOUYIN_EXPIRED_STOP_INSPECTION
        # STOP may be the first observation of expiry. Require a fresh
        # renderer inspection and an acknowledged numbered listener for it.
        expected_cleanup = "expired" if expired_poll or expired_stop else "explicit_stop"
        if (data["status"] != "STOPPED" or data["active"] is not False
                or data["cleanup_reason"] != expected_cleanup or data["diagnostics"] or data["events"]
                or (expected_cleanup == "expired" and (run.next_poll_id is None
                    or (allow_account_recheck and not expired_stop)))
                or not all(data[key] is True for key in ("account_verified", "source_verified", "document_matches",
                                                         "subscription_installed", "handle_verified",
                                                         "unsubscribe_called", "cleanup_verified"))):
            return "unsubscribe_unverified"
        if pdd:
            panel_read_cancelled = (inspection == _PDD_CANCELLED_PANEL_STOP_INSPECTION
                                    and request.identity_timeout_stop is True)
            if inspection != _PDD_IDLE_STOP_INSPECTION and not panel_read_cancelled:
                return _PDD_NON_IDLE_STOP_INSPECTIONS.get(inspection, "renderer_inspection_missing")
        if data["pending_count"] != 0:
            return "renderer_events_pending"
        if data["registration_cut"] != run.cut:
            return "handoff_sequence_unverified"
        if expired_poll and data["last_sequence"] != run.expired_poll_sequence:
            return "handoff_sequence_unverified"
        exported_count = data.get("exported_count") if not pdd else None
        if expected_cleanup == "expired" and exported_count is None:
            return "handoff_export_unverified"
        if exported_count is None:
            if data["last_sequence"] != run.last_sequence or run.last_sequence != run.handed_off_through:
                return "handoff_sequence_unverified"
        elif data["last_sequence"] < run.last_sequence or exported_count != run.handed_off_events:
            return "handoff_export_unverified"
        if not pdd and inspection not in ("owned-stop-inspection-v2", _DOUYIN_EXPIRED_STOP_INSPECTION):
            return "renderer_inspection_missing"
        if not self._scope_matches_during_cleanup(sid, ctx, allow_account_recheck=allow_account_recheck):
            return "scope_changed"
        return None

    def _scope_matches_during_cleanup(self, sid, ctx, *, allow_account_recheck=False):
        # Read the same page, profile, account and epochs during shutdown; the
        # host's disposal/tombstone flags alone do not mean identity changed.
        try:
            owned = self._owned(sid, inspect_closing=True, allow_account_recheck=allow_account_recheck)
            return (self._scope_same(sid, ctx.owned, owned)
                    and ctx.run is not None and self._scope(sid, ctx) == ctx.run.scope)
        except Exception:
            return False

    def _retire(self, sid, ctx, reason):
        try:
            from utils.logger_loguru import get_logger
        except Exception:
            def get_logger(*_a, **_k):
                class _L:
                    def warning(self, *a, **k): pass
                return _L()
        # 2026-11-19 微信店 RUNNING→PAUSED 根因观测：记录每次 retire 的
        # 触发方（调用栈上一帧函数名），直接定位是谁在 RUNNING 后 420ms
        # 把 scope 打停。非门控，仅新平台。
        try:
            if ctx is not None and ctx.owned[7] in ("weixin_store", "kuaishou", "xiaohongshu"):
                import sys as _sys
                caller = ""
                try:
                    fr = _sys._getframe(1)
                    caller = fr.f_code.co_name if fr is not None else "?"
                except Exception:
                    caller = "?"
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[store_source] _retire sid={} reason={} caller={} run_live={}",
                    sid[:12], reason, caller,
                    ctx.run is not None and not ctx.run.retired)
        except Exception:
            pass
        if self._contexts.get(sid) is not ctx:
            return
        if ctx.run is not None and ctx.run.retired and ctx.cleanup_done:
            return
        original_run = ctx.run
        pending = self._pending.get(sid)
        was_live = original_run is not None and not original_run.retired
        if (ctx.owned[7] == "douyin" and ctx.run is not None
                and not ctx.run.retired and (ctx.pending_association or ctx.exported_batch_full
                    or reason == "SCOPE_CHANGED"
                    or not self._scope_matches_during_cleanup(sid, ctx))):
            # Scope drift or renderer work still awaiting delivery leaves the
            # receive result uncertain, even if later unsubscribe succeeds.
            get_logger(__name__).warning("[store_source] mark@guard_douyin sid={} run_ack={} pend_assoc={} batch_full={}",
                sid[:12], getattr(ctx.run, "acknowledged", None), ctx.pending_association, ctx.exported_batch_full)
            self._mark_receive_unverified(sid, ctx)
        if (ctx.owned[7] == "pinduoduo" and ctx.run is not None
                and not ctx.run.retired and (reason == "SCOPE_CHANGED"
                    or not self._scope_matches_during_cleanup(sid, ctx))):
            self._mark_receive_unverified(sid, ctx, action="stop",
                                          check=("scope_changed" if reason == "SCOPE_CHANGED"
                                                 else "cleanup_scope_unverified"))
        # Scope checks and warning signals may synchronously replace the request
        # while leaving the context and run objects in place.
        if (self._contexts.get(sid) is not ctx or ctx.run is not original_run
                or (was_live and original_run.retired) or self._pending.get(sid) is not pending):
            return
        if ctx.run is not None and not ctx.run.retired:
            self._trace(sid, "RUN_RETIRED", " cause=%s" % reason)
        ctx.ready = False
        ctx.retire_reason = reason
        # 原子发布：ctx.ready=False 立即反映到 states（消除「states 仍 ready True 但
        # ctx.ready 已 False」的抖动窗口），后续提前 return 的分支不再留下 stale ready。
        self._publish(sid, ctx, "STOPPING" if ctx.attempted else "UNAVAILABLE", reason)
        if pending is not None and pending.action != "stop":
            if pending.action == "start" and ctx.owned[7] in ("douyin", "pinduoduo"):
                get_logger(__name__).warning("[store_source] mark@pending_inflight sid={} action={}",
                    sid[:12], pending.action)
                self._mark_receive_unverified(sid, ctx)
            elif pending.action == "poll" and pending.submitted and ctx.owned[7] in ("douyin", "pinduoduo"):
                # The renderer can remove events before Qt returns them.
                # Check the same run's stop receipt before labeling the
                # interrupted poll as idle or marking receive uncertainty.
                if original_run is not None and pending.owner_run is original_run:
                    original_run.interrupted_poll = True
                else:
                    self._mark_receive_unverified(sid, ctx)
            try:
                self._drop_request(sid, pending)
            except Exception:
                # A failed release must not be mistaken for a confirmed stop.
                # The next cleanup attempt may retry after the owned page is usable.
                if ctx.attempted and pending.action in ("start", "poll", "stop"):
                    get_logger(__name__).warning("[store_source] mark@attempted_pending sid={} action={}",
                        sid[:12], pending.action)
                    self._mark_receive_unverified(sid, ctx)
                return
            # Releasing the page can synchronously install a new request,
            # replace the run, or finish the same stop. The old stack frame
            # must not overwrite that state or submit another unsubscribe.
            if not self._request_current_after_drop(sid, pending):
                return
            if was_live and original_run.retired:
                return
        run = ctx.run
        if run is not None:
            was_retired, run.retired = run.retired, True
        else:
            was_retired = True
        self._publish(sid, ctx, "STOPPING" if ctx.attempted else "UNAVAILABLE", reason)
        if run is not None and not was_retired:
            self.status.emit(sid, run.token, "STOPPED")
        # Status handlers can synchronously replace or release the context.
        # Do not let this older stack frame submit a request into the newer
        # context's pending slot. An unconfirmed old run stays fail-closed.
        if self._contexts.get(sid) is not ctx or ctx.run is not run:
            if ctx.attempted and (ctx.run is not run or not (ctx.cleanup_done and ctx.cleanup_confirmed)):
                # A run whose start was never acknowledged never held a confirmed
                # subscription, so a scope change cannot have left a consumed
                # batch behind: retiring it is not a receive ambiguity. Marking
                # it stopped the shop for the rest of the process whenever the
                # page settled its identity just after the start was dispatched
                # (Pinduoduo does this within a minute of launch). A start that
                # merely timed out is still marked -- there the page may have
                # subscribed without the callback ever arriving.
                if not (reason == "SCOPE_CHANGED" and run is not None and not run.acknowledged):
                    get_logger(__name__).warning("[store_source] mark@status_handler sid={} reason={} run_ack={} cleanup_done={} confirmed={}",
                        sid[:12], reason, getattr(run, "acknowledged", None), ctx.cleanup_done, ctx.cleanup_confirmed)
                    self._mark_receive_unverified(sid, ctx)
            return
        # STOPPED handlers may synchronously re-enter stop() and complete the
        # same unsubscribe before this outer call resumes. A finished attempt
        # is retried, if needed, by the normal blocked cleanup tick instead of
        # submitting a second stop from this stale stack frame.
        if ctx.attempted and not ctx.stop_dispatched and not ctx.cleanup_done:
            ctx.stop_dispatched = True
            self._request(sid, ctx, "stop")
        elif not ctx.attempted:
            self._contexts.pop(sid, None)

    def stop(self, sid, run_token):
        self._assert_ui()
        ctx = self._contexts.get(sid)
        if ctx is None or ctx.run is None or ctx.run.token is not run_token:
            return False
        self._retire(sid, ctx, "STOP_REQUESTED")
        return True

    def release_session(self, sid):
        """Tombstone one profile and require its actual unsubscribe confirmation.

        The page stays owned while stop is pending or unconfirmed. Late callbacks
        cannot restart this UUID; other shops keep their listeners and timers.
        """
        self._assert_ui()
        if type(sid) is not str or not 0 < len(sid) <= 256:
            return False
        for witness, entry in tuple(self._cleanup_witnesses.items()):
            if entry["sid"] == sid:
                self._cleanup_witnesses.pop(witness, None)
        self._released_sessions.add(sid)
        ctx = self._contexts.get(sid)
        if ctx is not None:
            self._retire(sid, ctx, "SESSION_RELEASED")
            if ctx.attempted and not (ctx.cleanup_done and ctx.cleanup_confirmed):
                return False
        if sid in self._pending:
            return False
        self._contexts.pop(sid, None)
        self._bound_pages.pop(sid, None)
        self._response_failures.pop(sid, None)
        self._blocked.discard(sid)
        self.states[sid] = {"phase": "STOPPED", "reason": "SESSION_RELEASED", "ready": False,
            "subscription_attempted": False, "subscription_acknowledged": False,
            "cleanup_done": True, "cleanup_confirmed": True, "delivered_events": 0, "can_send": False}
        return True

    def _cleanup_done(self, sid, ctx, confirmed):
        if ctx.owner_token in _PDD_PENDING_POLL_STOPS:
            # Cleanup without the original poll's exact handoff is still uncertain.
            self._mark_receive_unverified(sid, ctx)
        ctx.cleanup_done, ctx.cleanup_confirmed = True, confirmed is True
        ctx.cleanup_finished_at = self.clock()
        # An unconfirmed stop leaves the old subscription ambiguous. Re-arming
        # retries the stop once the page is usable again (see tick), so the
        # flag is reset here to allow that re-dispatch.
        ctx.stop_dispatched = False
        if not confirmed:
            self._blocked.add(sid)
        self._publish(sid, ctx, "STOPPED", "CLEANUP_CONFIRMED" if confirmed else "CLEANUP_UNCONFIRMED")
        self.cleanup_finished.emit(sid)

    @staticmethod
    def _trace(sid, reason, detail=""):
        # Diagnostic only; no cookies, tokens or message bodies are written.
        store_trace("_source_trace.log", "sid=%s reason=%s%s" % (sid, reason, detail))

    def tick(self):
        self._assert_ui()
        # Page callbacks may synchronously request another tick while a
        # blocked-context probe is still being dispatched. Defer that nested
        # pass to the next timer tick rather than recursively probing the rest.
        if self._tick_in_progress:
            return
        self._tick_in_progress = True
        try:
            self._tick_once()
        finally:
            self._tick_in_progress = False

    def _tick_once(self):
        for sid, request in tuple(self._pending.items()):
            self._expire_request(sid, request)
        self._tick_diag_count += 1
        # Verbose per-store synchronous diagnostics are opt-in. Normal source
        # status remains available through the existing bounded reporter.
        if self._tick_diag_count % 10 == 0 and os.environ.get("VUTIDE_SOURCE_TICK_TRACE") == "1":
            try:
                from pathlib import Path as _P
                import time as _t
                _p = _P(__file__).resolve().parents[1] / "temp" / "_source_tick_trace.log"
                _ctxs = {k[0:8]: ("ready" if v.ready else "notready",
                                   "run" if v.run is not None else "norun",
                                   "retired" if (v.run is not None and v.run.retired) else "active",
                                   "cdone" if v.cleanup_done else "nocdone",
                                   "cconf" if v.cleanup_confirmed else "nocconf",
                                   v.retire_reason)
                         for k, v in self._contexts.items()}
                # Per-sid owned debug
                _owns = {}
                for sid in list(self.host.browsers)[:16]:
                    reasons = []
                    if sid in self._released_sessions: reasons.append("released")
                    rec = self.host.registry.get(sid)
                    br = self.host.browsers.get(sid)
                    if type(rec) is not dict: reasons.append("no_record")
                    else:
                        if rec.get("session_id") != sid: reasons.append("sid_mismatch")
                        if rec.get("platform") not in self._platforms: reasons.append("platform:"+str(rec.get("platform")))
                        if rec.get("identity_verified") is not True: reasons.append("not_idverified")
                        if not all(_identifier(rec.get(k)) for k in ("shop_id","user_id")): reasons.append("bad_ids")
                    if br is None: reasons.append("no_browser")
                    else:
                        if getattr(br,"_disposed",False): reasons.append("browser_disposed")
                        if br.current_route_kind != "chat_url": reasons.append("route:"+str(br.current_route_kind))
                        if type(br.session) is not dict or br.session.get("session_id")!=sid: reasons.append("sess_mismatch")
                    if self.host.page_states.get(sid,(None,))[0] != "ready": reasons.append("pagestate:"+str(self.host.page_states.get(sid,(None,))[0]))
                    if self.host.account_states.get(sid) != "verified": reasons.append("acct:"+str(self.host.account_states.get(sid)))
                    try:
                        if self.host._host_lock.isLocked() is not True: reasons.append("lock_unlocked")
                    except Exception: reasons.append("lock_err")
                    _owns[sid[0:8]] = reasons
                with _p.open("a", encoding="utf-8") as _fh:
                    _fh.write("%s disposed=%s pfstarted=%s controller=%s blocked=%s pending=%s ctxs=%s\n" % (
                        _t.strftime("%H:%M:%S"), self._disposed, self._preflight_started,
                        self.controller is not None, sorted(k[0:8] for k in self._blocked),
                        sorted(k[0:8] for k in self._pending), _ctxs))
                    _fh.write("   owns=%s\n" % (_owns,))
            except Exception:
                pass
        if self._disposed or not self._preflight_started or self.controller is None:
            return
        ids = list(self.host.browsers)
        for sid, ctx in tuple(self._contexts.items()):
            if sid not in self._blocked or ctx.run is None or not ctx.run.retired or not ctx.cleanup_done:
                continue
            owned = self._owned(sid)
            # A scope/identity change retires the old context wholesale: its
            # subscription belongs to a stale epoch and cannot be confirmed
            # against the current page, so waiting for that confirmation would
            # deadlock the rebuild forever. A scope-changed retirement is
            # unblocked after the cooldown once the page is usable again.
            scope_changed = ctx.retire_reason == "SCOPE_CHANGED"
            if not ctx.cleanup_confirmed and not scope_changed:
                # The old subscription is still ambiguous. Re-dispatch the stop
                # as soon as the page is usable again; a successful confirmation
                # is what makes a later preflight safe against double delivery.
                if not ctx.stop_dispatched and owned is not None and sid not in self._pending:
                    ctx.stop_dispatched = True
                    self._request(sid, ctx, "stop")
                continue
            if owned is not None and self.clock() - ctx.cleanup_finished_at >= 5.0:
                # Page restored and old subscription confirmed gone: lift the
                # terminal blocked state and rebuild a fresh context, so the
                # normal preflight loop re-arms the source without user action.
                self._blocked.discard(sid)
                self._contexts.pop(sid, None)
        # Safety net: a sid left in _blocked after its context was popped can
        # never be re-armed by the preflight loop (it skips blocked sids). The
        # stop callback can be lost to a busy page even though the page-side
        # ingress actually stopped (exportState status=STOPPED). Rebuild a
        # probing context and run preflight; a READY result with no active
        # subscription proves the old ingress is gone, at which point the block
        # is lifted (see _received) and the normal flow starts the store.
        for sid in tuple(self._blocked):
            if sid in self._contexts or sid in self._pending:
                continue
            owned = self._owned(sid)
            if owned is None:
                continue
            ctx = self._new_context(sid, owned)
            ctx.probing_block = True
            self._request(sid, ctx, "preflight")
        for sid, ctx in tuple(self._contexts.items()):
            if ctx.run is not None and ctx.run.retired:
                if ctx.cleanup_done and ctx.cleanup_confirmed:
                    self._contexts.pop(sid, None)
                continue
            owned = self._owned(sid)
            # 2026-11-22 快手切会话即停根因：这里原来用 _same（含 owned[6] URL
            # 值比较），SPA 切会话改 URL 被判 same_owned=False -> retire
            # SCOPE_CHANGED。改用 _scope_same（对 SPA 平台忽略 URL）。
            same_owned = self._scope_same(sid, ctx.owned, owned)
            valid_run = (ctx.run is None) or self._valid(sid, ctx)
            if not same_owned or not valid_run:
                # 2026-11-19 微信店 RUNNING→PAUSED 根因观测：非门控落日志，
                # 区分 owned 漂移 vs run scope 漂移，并逐字段定位漂移源。
                try:
                    if ctx.owned[7] in ("weixin_store", "kuaishou", "xiaohongshu"):
                        from utils.logger_loguru import get_logger
                        diff = []
                        if owned is not None and ctx.owned is not None:
                            names = ("browser", "page", "profile", "epoch", "shop", "user", "url", "platform")
                            for i, n in enumerate(names):
                                a, b = ctx.owned[i], owned[i]
                                ok = (a is b) if i < 3 else (a == b)
                                if not ok:
                                    diff.append("%s(%s->%s)" % (n, str(a)[:18], str(b)[:18]))
                        get_logger(__name__).warning(
                            "[store_source] _tick_drift sid={} same_owned={} valid_run={} run_none={} diff={}",
                            sid[:12], same_owned, valid_run, ctx.run is None, " ".join(diff))
                except Exception:
                    pass
                detail = ""
                if owned is not None and not self._scope_same(sid, ctx.owned, owned):
                    detail = (" old_epoch=%s new_epoch=%s old_url=%s new_url=%s"
                              % (ctx.owned[3], owned[3], ctx.owned[6], owned[6]))
                    try:
                        epochs = {key: value for key, value in dict(self.host._identity_epochs).items()
                                  if type(key) is str and type(value) is int and 0 <= value <= 1024}
                        detail += (" platform=%s shop=%s user=%s browsers=%s epochs=%s"
                                   % (owned[7], owned[4], owned[5],
                                      sorted(k for k in self.host.browsers if type(k) is str), epochs))
                    except Exception:
                        pass
                self._trace(sid, "SCOPE_CHANGED", detail)
                self._retire(sid, ctx, "SCOPE_CHANGED")
        if not ids:
            return
        start = self._cursor % len(ids)
        issued = 0
        # Open pages include inactive shops. Bound the work each pass without
        # permanently excluding a later page from preflight or lease renewal.
        for offset in range(min(16, len(ids))):
            if issued >= 4 or len(self._pending) >= 16:
                break
            index = (start + offset) % len(ids)
            sid = ids[index]
            self._cursor = (index + 1) % len(ids)
            if sid in self._blocked or sid in self._pending:
                # 2026-11-18 微信小店预检卡点：跳过原因落日志（时间节流）。
                if sid == "e146c139db2b4e969175288d2eb33a41":
                    now = time.time()
                    if now - getattr(self, "_pf_log_ts", 0) >= 3.0:
                        self._pf_log_ts = now
                        from utils.logger_loguru import get_logger
                        try:
                            get_logger(__name__).warning(
                                "[store_source] preflight_skip sid={} blocked={} pending={} ctx_exists={}",
                                sid[:12], sid in self._blocked, sid in self._pending,
                                sid in self._contexts)
                        except Exception:
                            pass
                continue
            owned = self._owned(sid)
            if owned is None:
                # 2026-11-18 微信小店预检卡点：_owned None 原因已在 _owned1
                # 日志覆盖，此处仅计数。
                continue
            ctx = self._contexts.get(sid)
            if ctx is None:
                ctx = self._new_context(sid, owned)
            if ctx.run is not None:
                if not ctx.run.retired:
                    self._request(sid, ctx, "poll")
                    issued += 1
            elif self.clock() - ctx.last_checked >= 5:
                self._request(sid, ctx, "preflight")
                issued += 1

    def dispose(self):
        """False only while cleanup is pending; terminal failure is explicit.

        On failure the host may destroy the owned page after cleanup_done=True,
        but cleanup_confirmed remains False and this instance cannot restart it.
        No nested event loop, blocking wait or automatic retry is used here.
        """
        self._assert_ui()
        self._disposed = True
        self._cleanup_witnesses.clear()
        self.timer.stop()
        for sid, ctx in tuple(self._contexts.items()):
            if ctx.run is None or not ctx.run.retired:
                self._retire(sid, ctx, "DISPOSED")
        return all(ctx.cleanup_done for ctx in self._contexts.values())
