"""Default-off target admission into the existing production reply pipeline.

MainWindow installs this controller through the explicit store factory in
ui.reception_store_factory; construction never restores or arms replies.
StoreReceptionRuntime accepts separate V1 through V6 source contracts. The
production V3 SDK-delivery source is ui.reception_store_source with
core/reception_douyin_native_ingress.js; it may include offline deliveries and
does not certify message creation time or a human buyer. A complete store
cohort or explicit nonreplaying registration cut is required; cache first-seen
cannot enable it. Cut targets baseline only the old official IDs in their
original current reader frame, excluding the admitted event ID.
V6 preserves each text/binary event's mutually exclusive source proof under a
single owned stream registration cut. The scheduler's owned immutable ticket
admits either format into this same reader/generation/JVE/send/receipt pipeline;
it introduces no alternate sender or relaxed source/snapshot guard here.
The injected scope_provider(sid) returns the current independently owned
(OwnedIngressScope, observer_generation). This class never infers those proofs.
Its document_epoch must equal the parent's complete snapshot.page_epoch
(controller epoch prefix + renderer document epoch), not a URL or cache ID.
All page reads, generation/JEV, reservations, SDK transport and confirmation
remain in ProductionNativeAutoReplyController and ReceptionAutoReply.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from core.reception_douyin_attempts import DouyinUnresolvedAttempt
from core.reception_ingress import _identifier, _scope_reason
from core.reception_dom import sdk_target_profile
from core.reception_receipts import ReceiptRecord
from core.reception_store_dispatch import (StoreDispatchTicket, PENDING_REPLY_CONTRACT,
    PENDING_REPLY_BASELINE_KIND, event_delivery_contract, SDK_DELIVERY_CONTRACT,
    CDP_DELIVERY_CONTRACT, CDP_BINARY_DELIVERY_CONTRACT, CDP_DUAL_DELIVERY_CONTRACT,
    SKIPPED_DUPLICATE, WAITING_BUYER_RECEIPT, _can_wait_for_buyer_receipt, _pdd_official_panel,
    PDD_CONSULTATION_REVIEW_KIND)
from ui.reception_auto_reply import OwnedPageTransport, effective_session
from ui.reception_production import ProductionNativeAutoReplyController


_PILOT_DELIVERY_CONTRACTS = frozenset({SDK_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT,
                                      CDP_BINARY_DELIVERY_CONTRACT, CDP_DUAL_DELIVERY_CONTRACT})


def _obligation_evidence_reader(ledger):
    reader = getattr(ledger, "obligation_dispatch_evidence", None)
    return reader if callable(reader) else getattr(ledger, "dispatch_evidence", None)


class _DouyinPilotAuthority:
    """Ephemeral binding to one owned page, run and scheduler ticket.

    A registered authority never proves a message by itself: capture and every
    later validation recheck the actual scheduler-owned ticket and runtime.
    """

    def __init__(self, controller, sid, record):
        self.controller, self.sid = controller, sid
        self.shop_id, self.operator_id = record["shop_id"], record["user_id"]
        self.stamp = controller._owned_stamp(sid)
        self.page_url = self.stamp[0].view.url().toString()
        self.revoked = False

    def binding_valid(self, sid, shop_id, operator_id):
        c = self.controller
        try:
            if (sid, shop_id, operator_id) != (self.sid, self.shop_id, self.operator_id):
                return False
            record = c.host.registry.get(sid)
            browser = c.host.browsers.get(sid)
            lock = getattr(c.host, "_host_lock", None)
            return (not self.revoked and c._pilot_authorities.get(sid) is self
                    and not c._disposed and not c.host._disposed and not c.host._host_lock_failed
                    and lock is not None and lock.isLocked() is True
                    and type(record) is dict and record.get("identity_verified") is True
                    and (record.get("session_id"), record.get("platform"), record.get("shop_id"), record.get("user_id"))
                        == (sid, "douyin", shop_id, operator_id)
                    and record.get("ai_enabled") is True
                    and c.host.account_states.get(sid) == "verified"
                    and c.host.page_states.get(sid, (None,))[0] == "ready"
                    and browser is self.stamp[0] and browser.current_route_kind == "chat_url"
                    and browser.view.url().toString() == self.page_url
                    and c._bindings.get(sid) is browser and c._owned_stamp(sid) == self.stamp)
        except Exception:
            return False

    def capture(self, snapshot):
        ticket = self.controller._store_tickets.get(self.sid)
        return ticket if self.validate(snapshot, ticket) else None

    def validate(self, snapshot, ticket):
        c = self.controller
        try:
            if type(ticket) is not StoreDispatchTicket or c._store_tickets.get(self.sid) is not ticket:
                return False
            event, message = ticket.request.event, ticket.request.event.message
            scope = event.scope
            if (not self.binding_valid(self.sid, self.shop_id, self.operator_id)
                    or scope.platform != "douyin" or scope.session_id != self.sid
                    or ticket.baseline_kind != "nonreplaying_registration_cut"
                    or event.pending_reply_verified is not False
                    or event_delivery_contract(event) not in _PILOT_DELIVERY_CONTRACTS
                    or c.scheduler.owns_ticket(ticket) is not True
                    or not c._ticket_context(self.sid, ticket)):
                return False
            runtime = getattr(c.host, "store_runtime", None)
            run = runtime._runs.get(self.sid) if runtime is not None else None
            if (runtime is None or runtime.controller is not c or run is None
                    or not runtime._current(run, run.token)
                    or (run.scope, run.generation) != (scope, event.generation)
                    or run.held[-2] != event_delivery_contract(event)
                    or run.held[0] is not self.stamp[0] or run.held[1] is not self.stamp[1]):
                return False
            return ((snapshot.platform, snapshot.session_id, snapshot.shop_id, snapshot.operator_id,
                     snapshot.customer_uid, snapshot.conversation_id, snapshot.message_id, snapshot.page_epoch)
                    == ("douyin", self.sid, self.shop_id, self.operator_id, message.buyer_id,
                        message.conversation_id, message.message_id, scope.document_epoch)
                    and snapshot.route_mode == "target" and snapshot.target_proof is True
                    and snapshot.pending_reply_authorized is False)
        except Exception:
            return False


class StoreProductionNativeAutoReplyController(ProductionNativeAutoReplyController):
    def __init__(self, host, *, scheduler, scope_provider, sdk_target_mode=True, **options):
        if (not callable(getattr(scheduler, "owns_ticket", None))
                or not callable(getattr(scheduler, "complete", None))
                or not callable(getattr(scheduler, "pause", None)) or not callable(scope_provider)):
            raise ValueError("owned_store_scheduler_and_scope_provider_required")
        self.scheduler, self.scope_provider = scheduler, scope_provider
        self._store_sdk_target_mode = sdk_target_mode is True
        self._pilot_authorities = {}
        self._store_tickets, self._store_owned, self._store_documents = {}, {}, {}
        self._store_baselines, self._store_retiring, self._store_draining = set(), set(), set()
        self._store_worker_tickets, self._store_followups = {}, {}
        self._obligation_recheck_at = 0.0
        # 2026-11-26 官方预警收尾：聚焦读取（StoreFocus 控制器 _read_done）
        # 验证帧的尾消息 id，按 sid 覆盖记录。followup 检测用它区分「聚焦前
        # 已存在的平台自动回复尾（欢迎语/机器人代答，registration-cut/pending
        # 店铺的调度器基线为空，真机 baseline_len=0 铁证）」与「聚焦后新出现
        # 的商家消息」。
        self._store_focus_tails = {}
        owns_transport = options.get("transport") is None
        super().__init__(host, **options)
        if owns_transport and isinstance(self.transport, OwnedPageTransport):
            # Loaded merchant pages have taken 7-12s to answer a read-only
            # probe. Keep this production SDK preflight bounded independently
            # of native input, actual dispatch leases and receipt deadlines.
            self.transport._sdk_preflight_read_timeout = 30.0
        ledger = getattr(self.core, "_ledger", None)
        bind_evidence = getattr(scheduler, "bind_dispatch_evidence_lookup", None)
        evidence_for = _obligation_evidence_reader(ledger)
        if callable(bind_evidence) and callable(evidence_for):
            bind_evidence(evidence_for)
        bind_status = getattr(scheduler, "bind_dispatch_status_lookup", None)
        status_for = getattr(ledger, "status", None)
        if callable(bind_status) and callable(status_for):
            bind_status(status_for)
        bind_unsent = getattr(scheduler, "bind_verified_unsent_source_lookup", None)
        unsent_for = getattr(ledger, "verified_not_sent_douyin_source", None)
        if callable(bind_unsent) and callable(unsent_for):
            bind_unsent(unsent_for)
        bind_later = getattr(scheduler, "bind_later_source_lookup", None)
        later_source = getattr(ledger, "verified_later_buyer_source", None)
        if callable(bind_later) and callable(later_source):
            bind_later(later_source)
        bind_hold = getattr(scheduler, "bind_buyer_delivery_hold_lookup", None)
        hold_for = getattr(ledger, "buyer_delivery_held", None)
        if callable(bind_hold) and callable(hold_for):
            bind_hold(hold_for)
        self.status_changed.connect(self._store_status)
        # Connected during construction, before the host's fleet resume slot.
        self.receipt_confirmed.connect(self._store_receipt_confirmed)

    def prepare_douyin_pilot_authority(self, sid):
        """Prepare an in-memory owned-page binding, without arming reception."""
        self._assert_ui()
        try:
            record, browser = self.host.registry.get(sid), self.host.browsers.get(sid)
            if (self._disposed or self.is_enabled(sid) or type(record) is not dict
                    or record.get("platform") != "douyin" or browser is None):
                return None
            self.bind_browser(sid, browser)
            authority = _DouyinPilotAuthority(self, sid, record)
            self._pilot_authorities[sid] = authority
            if not authority.binding_valid(sid, record.get("shop_id"), record.get("user_id")):
                self._pilot_authorities.pop(sid, None)
                authority.revoked = True
                return None
            return authority
        except Exception:
            return None

    def _pilot_active(self, sid):
        query = getattr(self.core, "pilot_active", None)
        if not callable(query):
            return False  # Legacy injected test cores have no pilot facility.
        try:
            return query(sid) is not False
        except Exception:
            return True  # An uncertain pilot status must not permit bypasses.

    def _revoke_pilot(self, sid):
        authority = self._pilot_authorities.pop(sid, None)
        if authority is not None:
            authority.revoked = True
        revoke = getattr(self.core, "disable_douyin_pilot", None)
        if callable(revoke):
            try:
                revoke(sid)
            except Exception:
                pass

    def _profile(self, session):
        profile = super()._profile(session)
        if (not self._store_sdk_target_mode or session.get("platform") != "douyin" or not isinstance(profile, dict)
                or profile.get("send_protocol") != "native_sdk_v1"):
            return profile
        profile = dict(profile, store_sdk_target_mode=True)
        sid = session["session_id"]
        ticket = self._store_tickets.get(sid)
        if ticket is not None:
            event = ticket.request.event
            profile = sdk_target_profile(profile, event.scope, event.message, self._epochs.get(sid))
        return profile

    def _owned_stamp(self, sid):
        browser = self.host.browsers.get(sid)
        if browser is None or getattr(browser, "_disposed", False):
            raise ValueError("store_page_unavailable")
        page, profile = self._page(browser), getattr(browser, "profile", None)
        if page is None or profile is None or page.profile() is not profile:
            raise ValueError("store_page_unowned")
        record = self.host.registry.get(sid)
        if (type(record) is not dict or record.get("session_id") != sid
                or type(getattr(browser, "session", None)) is not dict
                or browser.session.get("session_id") != sid
                or browser.session.get("platform") != record.get("platform")
                or type(record.get("profile_dir")) is not str or not record["profile_dir"]
                or type(profile.persistentStoragePath()) is not str or not profile.persistentStoragePath()
                or Path(profile.persistentStoragePath()).resolve() != Path(record["profile_dir"]).resolve()):
            raise ValueError("store_saved_profile_mismatch")
        return (browser, page, profile, self._epochs.get(sid), self.host._identity_epochs.get(sid, 0))

    def _context_rejected(self, reason):
        self._trace("store_ticket_context_rejected", reason=reason)
        return False

    def _ticket_context(self, sid, ticket):
        stage = "ticket"
        try:
            event = ticket.request.event
            if (self._disposed or not self.is_enabled(sid) or event.scope.session_id != sid
                    or self.scheduler.owns_ticket(ticket) is not True):
                return self._context_rejected("ticket_inactive")
            stage = "source"
            current = self.scope_provider(sid)
            if (type(current) is not tuple or len(current) != 2 or _scope_reason(current[0])
                    or type(current[1]) is not int or current != (event.scope, event.generation)):
                return self._context_rejected("source_changed")
            stage = "account"
            session = effective_session(self.host, self.core, sid)
            browser = self.host.browsers.get(sid)
            if (type(session) is not dict or session.get("identity_verified") is not True
                    or (session.get("session_id"), session.get("platform"), session.get("shop_id"), session.get("user_id"))
                    != (sid, event.scope.platform, event.scope.shop_id, event.scope.operator_id)):
                return self._context_rejected("account_binding")
            if (session.get("auto_reply_enabled") is not True
                    or self.host.account_states.get(sid) != "verified"
                    or self.host.page_states.get(sid, (None,))[0] != "ready"):
                return self._context_rejected("reception_not_ready")
            stage = "route"
            # Kuaishou changes the fragment when a different chat is focused.
            if ((browser.view.url().toString() or "").split("#")[0]
                    != (event.scope.page_url or "").split("#")[0]):
                return self._context_rejected("route_changed")
            stage = "page"
            held = self._store_owned.get(sid)
            if held is not None and self._owned_stamp(sid) != held:
                return self._context_rejected("owned_page_changed")
            stage = "profile"
            if not self._scope_valid(sid):
                return self._context_rejected("profile_changed")
            return True
        except Exception:
            return self._context_rejected(stage + "_unavailable")

    def can_accept_target(self, sid):
        """Backpressure query for the owner before obtaining a focus lease."""
        return (not self._disposed and self.is_enabled(sid) and sid not in self._store_tickets
                and sid not in self._pending and sid not in self._workers and sid not in self._prepared
                and sid not in self._sends and not self.has_unverified_dispatch(sid))

    def _clear_store_baselines(self, sid):
        self._store_baselines = {key for key in self._store_baselines if key[1].session_id != sid}

    def _pause_idle_scope(self, sid):
        try:
            scope, _ = self.scope_provider(sid)
            self.scheduler.pause(scope, "EXPLICIT_PAUSE")
        except Exception:
            pass

    def submit_target(self, ticket):
        self._assert_ui()
        if type(ticket) is not StoreDispatchTicket or self.scheduler.owns_ticket(ticket) is not True:
            # 2026-11-26 官方预警收尾诊断：此处静默 False 曾让候选以
            # CONTROLLER_REJECTED 结束且无任何日志（真机 SKIPPED 无证据）。
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[store_production] submit_target_stale is_ticket={} owns={}",
                    type(ticket) is StoreDispatchTicket,
                    self.scheduler.owns_ticket(ticket)
                    if type(ticket) is StoreDispatchTicket else "-")
            except Exception:
                pass
            return False
        sid = ticket.request.event.scope.session_id
        if self._pilot_active(sid):
            event = ticket.request.event
            if (event.scope.platform != "douyin" or event.pending_reply_verified is not False
                    or ticket.baseline_kind != "nonreplaying_registration_cut"
                    or event_delivery_contract(event) not in _PILOT_DELIVERY_CONTRACTS
                    or not callable(getattr(self.core, "pilot_binding_valid", None))
                    or self.core.pilot_binding_valid(sid, event.scope.platform, event.scope.shop_id,
                                                     event.scope.operator_id) is not True):
                try:
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning(
                        "[store_production] submit_target_pilot_rejected sid={} verified={} kind={} contract={}",
                        sid[:12], event.pending_reply_verified, ticket.baseline_kind,
                        event_delivery_contract(event))
                except Exception:
                    pass
                return False
        can_accept = self.can_accept_target(sid)
        context_valid = self._ticket_context(sid, ticket) if can_accept else None
        if not can_accept or not context_valid:
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[store_production] submit_target_rejected sid={} can_accept={} ctx={} "
                    "enabled={} has_ticket={} page_state={} route_kind={} account_state={}",
                    sid[:12], can_accept, context_valid,
                    self.is_enabled(sid), sid in self._store_tickets,
                    self.host.page_states.get(sid, (None,))[0],
                    getattr(self.host.browsers.get(sid), "current_route_kind", "?"),
                    self.host.account_states.get(sid))
            except Exception:
                pass
            # No page request/work has started: this rejection can explicitly
            # settle NOT_SENT, while retaining the store's paused state.
            self.scheduler.pause(ticket.request.event.scope, "ACCOUNT_UNVERIFIED")
            self.scheduler.complete(ticket, "NOT_SENT")
            return False
        self._store_tickets[sid] = ticket
        try:
            self._store_owned[sid] = self._owned_stamp(sid)
            self._store_documents.pop(sid, None)
            return self._request(sid, "observe")
        except Exception:
            self._retire_store(sid, "CANCELLED", pause=True)
            return False

    def cancel_scope(self, scope):
        self._assert_ui()
        sid = scope.session_id
        if sid in self._store_retiring:
            return super().set_enabled(sid, False)
        if sid in self._store_tickets:
            self._trace("store_target_stopped", reason="scope_revoked", generating=sid in self._workers)
            self._retire_store(sid, "CANCELLED", pause=True)
        elif self.is_enabled(sid):
            super().set_enabled(sid, False)

    def _target_snapshot(self, sid, raw):
        data, snapshot = super()._snapshot(sid, raw)
        ticket = self._store_tickets.get(sid)
        if ticket is None or not self._ticket_context(sid, ticket):
            raise ValueError("store_target_context_changed")
        event = ticket.request.event
        message, scope = event.message, event.scope
        same_account = ((snapshot.platform, snapshot.session_id, snapshot.shop_id, snapshot.operator_id)
                        == (scope.platform, scope.session_id, scope.shop_id, scope.operator_id))
        same_buyer = (snapshot.customer_uid, snapshot.conversation_id) == (message.buyer_id, message.conversation_id)
        identity_ok = snapshot.identity_verified is True and data.get("account_identity_verified") is True
        frame_ok = (snapshot.page_ready is True and snapshot.observation_complete is True
                    and snapshot.baseline_complete is True)
        document_ok = snapshot.page_epoch == scope.document_epoch
        composer_ok = (data.get("composer_empty") is True and data.get("attachments_present") is False
                       and snapshot.manual is False and not snapshot.draft_text)
        kind_ok = not event.verified_media_kind or snapshot.source_kind == event.verified_media_kind
        if not (same_account and same_buyer and identity_ok and frame_ok and document_ok and composer_ok and kind_ok):
            self._trace("store_target_snapshot_rejected", same_account=same_account, same_buyer=same_buyer,
                        identity_ok=identity_ok, frame_ok=frame_ok, document_ok=document_ok,
                        composer_ok=composer_ok, kind_ok=kind_ok)
            raise ValueError("store_target_snapshot_unverified")
        previous = self._store_documents.get(sid)
        if previous is not None and snapshot.page_epoch != previous:
            raise ValueError("store_target_document_changed")
        self._store_documents[sid] = snapshot.page_epoch
        panel = _pdd_official_panel(event)
        pending = event_delivery_contract(event) == PENDING_REPLY_CONTRACT
        if (ticket.baseline_kind == PENDING_REPLY_BASELINE_KIND) != (pending or panel):
            raise ValueError("store_pending_ticket_unverified")
        kind = (PDD_CONSULTATION_REVIEW_KIND if event.kind == PDD_CONSULTATION_REVIEW_KIND
                else "" if panel else event.kind)
        if kind not in {"", "card", PDD_CONSULTATION_REVIEW_KIND}:
            raise ValueError("store_target_kind_unverified")
        if kind == "card" or pending:
            # 注入收尾标记：normalize_snapshot 检测到 card_reply 才对系统卡尾放行
            # （replyable 单独重算）；pending_reply_signoff 则是官方预警权威收尾
            # 的授权（尾可为商家/平台侧消息、买家消息可为 unverified 形态）。
            # data 会随发送链路再次 normalize，标记透传。
            data = dict(data)
            if kind == "card":
                data["card_reply"] = True
            if pending:
                data["pending_reply_signoff"] = True
        return data, replace(snapshot, route_mode="target", target_proof=True,
                             baseline_message_ids=ticket.baseline_message_ids,
                             pending_reply_authorized=pending, kind=kind)

    def _snapshot(self, sid, raw):
        data, snapshot = self._target_snapshot(sid, raw)
        ticket = self._store_tickets[sid]
        card = ticket.request.event.kind == "card"
        # 2026-11-25 积压回补授权语义：校验锚点用 anchor_message（聚焦放行
        # 锚点漂移后的实时快照消息），无漂移时等于候选锚点。
        anchor = ticket.anchor_message if ticket.anchor_message is not None else ticket.request.event.message
        # 系统卡收尾候选：message_id 指向最后买家消息，snapshot.direction 仍是
        # incoming；is_latest/is_unreplied 因「尾部是系统卡」天然为 False，故对
        # card 候选不再要求，改为要求尾部确为系统卡（买家若又发新消息则拒绝，
        # 回到普通回复路径）。
        # 2026-11-25 权威判定标准（用户最终确认）：发送校验不再要求「买家
        # 消息在会话尾部」（snapshot.is_latest/is_unreplied）——商家的平台
        # 自动回复（欢迎语/自动应答）在买家消息之后时，平台仍提示红点/超时
        # 并要求人工回复，该消息不构成人工回复。改要求「视口在最新位置
        # （data.at_latest——JS 层纯滚动/渲染判定，不含尾部成分）+ 最后
        # 买家消息仍是锚点（买家没有再发新的——没有 followup）」。
        if (snapshot.message_id != anchor.message_id
                or snapshot.direction != "incoming"
                or (card and (data.get("latest_message") or {}).get("direction") != "system")
                or (not card and (data.get("at_latest") is not True
                                  or (data.get("latest_inbound") or {}).get("message_id")
                                  != anchor.message_id))):
            raise ValueError("store_target_source_changed")
        if ticket.baseline_kind in {"nonreplaying_registration_cut", PENDING_REPLY_BASELINE_KIND}:
            # The cut covers only callbacks after registration, not any history
            # enumeration. Establish this target's old IDs from this original,
            # complete current reader frame, excluding exactly the admitted ID.
            ids = snapshot.baseline_message_ids or data.get("baseline", {}).get("model_message_ids")
            if (type(ids) not in (tuple, list) or not 1 <= len(ids) <= 1000
                    or not all(_identifier(value) for value in ids) or len(set(ids)) != len(ids)
                    or snapshot.message_id not in ids
                    # 系统卡收尾候选（card）的聚焦锚点是「最后买家消息」，而页面
                    # 最新消息（latest_message）是尾部系统卡，两者天然不相等。
                    # 2026-11-25 权威语义：普通候选同样放宽 latest_message 相等
                    # 约束——尾部商家消息可能是平台自动回复（不构成人工回复），
                    # 以 latest_inbound 一致（下一行）为准。
                    or (data.get("latest_inbound") or {}).get("message_id") != snapshot.message_id):
                # 2026-11-19 微信店 baseline 校验失败观测：记录触发消息 id 与
                # baseline/latest 的差异，定位是「触发消息不在 baseline」还是
                # 「latest 已前进到更新的消息」。
                try:
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning(
                        "[store_production] cut_baseline_unverified sid={} kind={} msg_id={} "
                        "ids_len={} msg_in_ids={} latest_msg={} latest_inbound={} card={}",
                        sid[:12], ticket.baseline_kind, snapshot.message_id,
                        len(ids) if isinstance(ids, (tuple, list)) else -1,
                        (snapshot.message_id in ids if isinstance(ids, (tuple, list)) else False),
                        (data.get("latest_message") or {}).get("message_id"),
                        (data.get("latest_inbound") or {}).get("message_id"), card)
                except Exception:
                    pass
                raise ValueError("store_target_cut_baseline_unverified")
            snapshot = replace(snapshot, baseline_message_ids=tuple(value for value in ids if value != snapshot.message_id))
        elif ticket.baseline_kind != "complete_store_cohort":
            raise ValueError("store_target_baseline_kind_unverified")
        key = (ticket.request.scheduler_epoch, ticket.request.event.scope,
               ticket.request.event.generation, snapshot.customer_uid, snapshot.conversation_id)
        if key not in self._store_baselines:
            if len(self._store_baselines) >= 256 or len(snapshot.baseline_message_ids) > 1000:
                raise ValueError("store_target_baseline_limit")
            self.core.observe(replace(snapshot, message_id="", source_text=""), allow_new_job=False)
            outcome = self.core.last_outcomes.get(sid)
            if outcome is None or outcome.status != "BASELINE":
                raise ValueError("store_target_baseline_unverified")
            self._store_baselines.add(key)
        return data, snapshot

    def note_focus_tail(self, sid, tail_message_id):
        """记录聚焦读取验证帧的尾消息 id（由 StoreFocus 控制器在 _read_done
        归一化成功后调用）。官方预警收尾的 followup 检测以此区分「聚焦前已
        存在的平台自动回复尾」与「聚焦后新出现的商家消息」；无效输入忽略。"""
        if (type(sid) is str and sid and type(tail_message_id) is str
                and tail_message_id and _identifier(tail_message_id)):
            self._store_focus_tails[sid] = tail_message_id

    def _receive(self, sid, token, raw):
        pending = self._pending.get(sid)
        if not pending or pending.get("token") != token:
            return
        if pending["kind"] in {"observe", "before_send"} and sid not in self._store_tickets:
            # This ticket is already unsent/settled. Do not let a late read
            # enter the parent's dynamic target snapshot and become ERROR.
            self._pending.pop(sid, None)
            return
        return super()._receive(sid, token, raw)

    def _consume_read_followup(self, sid, pending, raw):
        # The parent has verified the token, page owner and read deadline.
        ticket = self._store_tickets.get(sid)
        if ticket is None:
            return True
        card = ticket.request.event.kind == "card"
        # 2026-11-25 积压回补授权语义：followup 检测基准同样用锚点
        # （聚焦放行漂移后的实时消息）——锚点即「聚焦时页面最后买家
        # 消息」，买家再发新消息时 fresh != anchor 才是真实的 followup。
        old = ticket.anchor_message or ticket.request.event.message
        try:
            data, fresh = self._target_snapshot(sid, raw)
            if self._store_tickets.get(sid) is not ticket or sid in self._pending:
                return True
            # Same-customer follow-ups cancel the old core generation but
            # never admit the replacement here. Its separately verified
            # event must get its own scheduler ticket and real fresh read.
            # 系统卡收尾候选（kind='card'）的 is_latest/is_unreplied 天然为
            # False（尾部是系统卡，不是买家新消息），不能当作 followup 信号；
            # 只按聚焦锚点 message 是否变化判定，尾部是否仍为系统卡由
            # _snapshot 的 card 校验兜底。
            # 2026-11-25 权威语义：followup 只认「新的买家消息」——页面
            # 最新消息是商家侧（平台自动回复在锚点之后，direction=
            # outbound）不算会话前进；is_unreplied/is_latest 判定会被
            # 平台自动回复干扰（is_latest 混入「买家消息是尾部」成分，
            # 自动回复场景恒 False——真机 ...21804 循环根因），视口判定
            # 用 data.at_latest（JS 层纯滚动/渲染判定）；买家是否又发了
            # 新消息由 latest_inbound 是否仍为锚点判定。
            followup_new_inbound = (fresh.message_id != old.message_id
                                    and fresh.direction == "incoming")
            # 生成期间新出现的商家侧消息（人工回复→drain 防重复发送，既有
            # 契约保持）：区分「聚焦前已存在的平台自动回复」（在聚焦时固化
            # 的 baseline_message_ids 中，不触发）与「生成期间新出现的」
            # （不在集合中，触发）。
            _tk2 = self._store_tickets.get(sid)
            _baseline_ids = set(getattr(_tk2, "baseline_message_ids", ()) or ())
            # 2026-11-26 官方预警收尾：cut/pending 店铺的 ticket 基线为空
            # （调度器 state.baseline={}），followup 检测若只读 ticket
            # 基线，会把聚焦前已存在的平台自动回复尾（欢迎语/机器人代答）
            # 误判为「生成期新出现的商家消息」并取消轮次（真机铁证）。
            # 并入聚焦读取时验证帧记录的尾 id（note_focus_tail）——聚焦前
            # 已存在的尾不构成 followup；聚焦后新出现的商家消息不在其中，
            # 仍触发（drain 契约保留）。complete_store_cohort 店铺 ticket
            # 基线本就完整，行为不变。
            if _tk2 is not None and _tk2.baseline_kind in {
                    "nonreplaying_registration_cut", PENDING_REPLY_BASELINE_KIND}:
                _focus_tail = self._store_focus_tails.get(sid)
                if _focus_tail:
                    _baseline_ids.add(_focus_tail)
            _latest_out = data.get("latest_message") or {}
            followup_outbound_new = (not card and _latest_out.get("direction") == "outbound"
                                     and _latest_out.get("message_id")
                                     and _latest_out.get("message_id") not in _baseline_ids)
            followup_stale_view = (not card and (data.get("at_latest") is not True
                                                 or (data.get("latest_inbound") or {}).get("message_id")
                                                 != old.message_id))
            if followup_new_inbound or followup_outbound_new or followup_stale_view:
                # 2026-11-26 官方预警收尾诊断：记录具体触发分支与消息 id，
                # 区分「既有平台自动回复被误判为生成期新消息」（ticket 基线
                # 不含尾部商家消息）与真实 followup。
                try:
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning(
                        "[store_production] followup_detected sid={} kind={} new_inbound={} out_new={} "
                        "stale_view={} anchor={} fresh_id={} tail={} tail_dir={} baseline_len={} tail_in_baseline={} "
                        "tk_kind={} focus_tail={}",
                        sid[:12], pending["kind"], followup_new_inbound, followup_outbound_new,
                        followup_stale_view, old.message_id, fresh.message_id,
                        _latest_out.get("message_id"), _latest_out.get("direction"),
                        len(_baseline_ids), _latest_out.get("message_id") in _baseline_ids,
                        getattr(_tk2, "baseline_kind", None),
                        (self._store_focus_tails.get(sid) or "")[:16])
                except Exception:
                    pass
                self.core.observe(fresh, allow_new_job=False)
                self._discard_prepared(sid)
                self._store_followups[sid] = (data.get("latest_message") or {}).get("direction") == "outbound"
                if sid in self._workers:
                    self._store_draining.add(sid)
                else:
                    self._complete_followup(sid)
                return True
        except Exception as exc:
            reason = exc.args[0] if type(exc) is ValueError and len(exc.args) == 1 else None
            if type(reason) is not str or reason not in {
                "store_target_context_changed", "store_target_snapshot_unverified",
                "store_target_document_changed", "store_pending_ticket_unverified",
                "store_target_kind_unverified",
            }:
                reason = "target_read_failed"
            self._trace("store_target_read_rejected", kind=pending["kind"], reason=reason)
            if self._store_tickets.get(sid) is ticket and sid not in self._pending:
                self._retire_store(sid, "CANCELLED", pause=True)
            return True
        return False

    def _start_worker(self, sid, job):
        ticket = self._store_tickets.get(sid)
        if ticket is None or sid in self._workers:
            return
        self._store_worker_tickets[sid] = (ticket, job)
        return super()._start_worker(sid, job)

    def _worker_ready(self, prepared):
        sid = prepared.job.snapshot.session_id
        held = self._store_worker_tickets.get(sid)
        try:
            from utils.logger_loguru import get_logger
            get_logger(__name__).warning(
                "[store_production] worker_ready sid={} status={} may_auto_send={} "
                "text={} held_none={} ticket_match={} job_match={}",
                sid[:12], getattr(prepared, "status", "?"), getattr(prepared, "may_auto_send", "?"),
                str(getattr(prepared, "candidate_text", ""))[:20], held is None,
                held is not None and held[0] is self._store_tickets.get(sid),
                held is not None and held[1] is prepared.job)
        except Exception:
            pass
        if (held is None or held[0] is not self._store_tickets.get(sid)
                or held[1] is not prepared.job):
            self._cancel_unsent_prepared(prepared)
            return  # A retired worker cannot install work for a newer ticket.
        if sid in self._store_draining:
            self._cancel_unsent_prepared(prepared)
            self._complete_followup(sid)
            return
        return super()._worker_ready(prepared)

    def _worker_finished(self, sid, worker):
        # ready may already have been delivered when a follow-up arrives, but
        # the queued finished signal can still be outstanding. In that order
        # there will be no second ready signal to drain the original ticket.
        held = self._store_worker_tickets.get(sid)
        owns_draining_ticket = (self._workers.get(sid) is worker
                                and sid in self._store_draining
                                and held is not None
                                and held[0] is self._store_tickets.get(sid))
        super()._worker_finished(sid, worker)
        if (owns_draining_ticket and not self._disposed
                and self._store_worker_tickets.get(sid) is held
                and self._store_tickets.get(sid) is held[0]
                and sid in self._store_draining
                and sid not in self._sends
                and not self.has_unverified_dispatch(sid)):
            self._complete_followup(sid)

    def _pump(self, sid):
        if sid in self._store_draining or sid in self._store_retiring:
            return
        ticket = self._store_tickets.get(sid)
        if ticket is None:
            return
        if not self._ticket_context(sid, ticket):
            self._retire_store(sid, "CANCELLED", pause=True)
            return
        return super()._pump(sid)

    def tick(self):
        self.scheduler.expire()
        now = self.clock()
        if now >= self._obligation_recheck_at:
            self._obligation_recheck_at = now + 10.0
            evidence_for = _obligation_evidence_reader(getattr(self.core, "_ledger", None))
            reconcile = getattr(self.scheduler, "reconcile_obligations", None)
            if callable(reconcile) and callable(evidence_for):
                reconcile(evidence_for)
                reconcile_legacy = getattr(self.scheduler, "reconcile_legacy_panel", None)
                if callable(reconcile_legacy):
                    source = getattr(self.host, "store_source", None)
                    receipts = getattr(self._receipt_recovery, "store", None)
                    reconcile_legacy(lambda key: evidence_for(key, include_unsettled=True),
                                     coverage_for=getattr(source, "pending_panel_coverage", None),
                                     isolated_submission_for=getattr(receipts, "isolated_submission", None))
        return super().tick()

    def _retry_expired_read(self, sid, pending):
        """Re-read an owned target once before any send has been created."""
        kind, payload = pending["kind"], pending["payload"]
        ticket = self._store_tickets.get(sid)
        platform = ticket.request.event.scope.platform if ticket is not None else None
        douyin_read = (platform == "douyin" and kind == "before_send"
                       and type(self.transport) is OwnedPageTransport
                       and self.transport._sdk_preflight_read_budget() == 30.0)
        if (kind not in {"observe", "before_send"}
                or pending.get("native_account_required") is not True or ticket is None
                or (platform != "pinduoduo" and not douyin_read)
                or sid in self._store_draining or sid in self._store_retiring
                or sid in self._sends or self.has_unverified_dispatch(sid)
                or (kind == "before_send" and self._prepared.get(sid) is not payload)):
            return False
        if not self._context_valid(sid, pending) or not self._ticket_context(sid, ticket):
            return self._store_tickets.get(sid) is not ticket
        if pending.get("read_retried") is True:
            # No reservation or send script exists. Retire this candidate
            # before ERROR synchronously pauses the store. Only the current
            # owned pending job may get the ledger's single fresh-recheck
            # permit; old cancellations and unknown sends are untouched.
            defer = getattr(self.core, "defer_prepared_read_timeout", None)
            if (douyin_read and ticket.request.event.pending_reply_verified is True
                    and callable(defer) and defer(payload)):
                self._prepared.pop(sid, None)
                self._trace("dy_unsent_read_deferred", sid=sid[:8])
            return False
        self._trace("dy_pre_dispatch_read_retry" if douyin_read else "pdd_pre_dispatch_read_retry",
                    sid=sid[:8], kind=kind)
        requested = self._request(sid, kind, payload, read_retried=True)
        return requested or self._store_tickets.get(sid) is not ticket

    def _request(self, sid, kind, payload=None, *, read_retried=False):
        ticket = self._store_tickets.get(sid)
        if ticket is None or not self._ticket_context(sid, ticket):
            if ticket is not None:
                self._retire_store(sid, "CANCELLED", pause=True)
            return False
        if kind == "send":
            reserve = getattr(self.scheduler, "reserve_obligation", None)
            if callable(reserve) and not reserve(ticket, payload["reservation"].job.message_key):
                return False
        return super()._request(sid, kind, payload, read_retried=read_retried)

    def _send_authorized(self, sid, pending, initial_session, token):
        ticket = self._store_tickets.get(sid)
        if ticket is None or not self._ticket_context(sid, ticket):
            if ticket is not None:
                self._retire_store(sid, "CANCELLED", pause=True)
            return False
        return super()._send_authorized(sid, pending, initial_session, token)

    def _complete_followup(self, sid):
        outbound = self._store_followups.get(sid) is True
        self._retire_store(sid, "CANCELLED", pause=False)
        # Emit only after the old ticket/pending have been retired. The status
        # slot must never settle a new ticket through synchronous reentry.
        if sid not in self._store_tickets and self.is_enabled(sid) and not self.has_unverified_dispatch(sid):
            self._status(sid, "CANCELLED", "已检测到店铺侧后续回复，本轮未发送；继续等待新消息"
                         if outbound else "当前会话已有后续消息，本轮未发送；继续等待新消息")

    def _cancel_unsent_prepared(self, prepared):
        if prepared.status in {"PREPARED", "DRAFT_REVIEW"}:
            # reserve_send first checks exact prepared/job ownership. An
            # explicitly ineligible snapshot can only cancel that old job,
            # never reserve a send or release a newer ticket's worker.
            self.core.reserve_send(prepared, replace(prepared.job.snapshot,
                is_latest=False, is_unreplied=False))

    def _pdd_handoff_delivery_unverified(self, ticket):
        if ticket.request.event.scope.platform != "pinduoduo":
            return False
        try:
            key = self.scheduler._dispatch_key(ticket)
            return self.core._ledger.status(key) == "SENT_UNVERIFIED"
        except Exception:
            return True  # A missing read cannot prove the handoff was unsent.

    def _retire_store(self, sid, outcome, *, pause):
        ticket = self._store_tickets.get(sid)
        if ticket is None or sid in self._store_retiring:
            return
        self._store_retiring.add(sid)
        try:
            if pause:
                self._revoke_pilot(sid)
            pending = self._pending.get(sid)
            if (not self.has_unverified_dispatch(sid) and pending is not None
                    and pending["kind"] in {"observe", "before_send"}):
                self._pending.pop(sid, None)  # Revoke before callbacks/signals.
            if pause:
                self.scheduler.pause(ticket.request.event.scope, "EXPLICIT_PAUSE")
                super().set_enabled(sid, False)
                worker = self._workers.get(sid)
                if worker is not None:
                    worker.request_stop()
            if (self.has_unverified_dispatch(sid)
                    or outcome in {"CANCELLED", "SKIPPED", SKIPPED_DUPLICATE, "NOT_SENT"}
                    and self._pdd_handoff_delivery_unverified(ticket)):
                outcome, pause = "UNVERIFIED", True
                self._revoke_pilot(sid)
                self.scheduler.pause(ticket.request.event.scope, "DELIVERY_UNVERIFIED")
                super().set_enabled(sid, False)
            elif pause and outcome in {"CANCELLED", "SKIPPED", SKIPPED_DUPLICATE}:
                # The existing controller has just cancelled all uncommitted
                # work. This is explicit NOT_SENT, not an unknown recall claim.
                outcome = "NOT_SENT"
            self.scheduler.complete(ticket, outcome)
            if outcome != "UNVERIFIED":
                self._forget_store_ticket(sid)
            self._store_draining.discard(sid)
        finally:
            self._store_retiring.discard(sid)

    def _forget_store_ticket(self, sid):
        prepared = self._prepared.pop(sid, None)
        if prepared is not None:
            self._cancel_unsent_prepared(prepared)
        ticket = self._store_tickets.pop(sid, None)
        page_epoch = self._store_documents.pop(sid, None)
        if ticket is not None and page_epoch is not None:
            event = ticket.request.event
            anchor = ticket.anchor_message or event.message
            scope = event.scope
            if self.core.release_idle_target(platform=scope.platform, session_id=sid, shop_id=scope.shop_id,
                                             operator_id=scope.operator_id, page_epoch=page_epoch,
                                             customer_uid=anchor.buyer_id, conversation_id=anchor.conversation_id):
                self._store_baselines.discard((ticket.request.scheduler_epoch, scope, event.generation,
                                               anchor.buyer_id, anchor.conversation_id))
        self._store_owned.pop(sid, None)
        self._store_worker_tickets.pop(sid, None)
        self._store_followups.pop(sid, None)

    def isolate_aged_douyin_attempt(self, sid, attempt):
        """Free a paused store's old ticket once its exact buyer is durably held."""
        self._assert_ui()
        ticket = self._store_tickets.get(sid)
        if (type(attempt) is not DouyinUnresolvedAttempt or self._disposed or ticket is None
                or sid in self._store_retiring or self.is_enabled(sid)
                or sid in self._pending or sid in self._sends or sid in self._prepared or sid in self._workers
                or self._douyin_attempt_store is None):
            return False
        event, context = ticket.request.event, attempt.context
        anchor = ticket.anchor_message or event.message
        if ((event.scope.platform, event.scope.session_id, event.scope.shop_id, event.scope.operator_id,
             anchor.buyer_id, anchor.conversation_id, anchor.message_id)
                != ("douyin", sid, context["shop_id"], context["operator_id"],
                    context["customer_id"], context["conversation_id"], context["source_message_id"])
                or self.scheduler._dispatch_key(ticket) != attempt.message_key):
            return False
        markers = self._unverified_dispatches.get(sid, {})
        if (set(markers) - {attempt.reservation_id} or not self._douyin_attempt_store.is_buyer_isolated(attempt)
                or not self.scheduler.release_isolated_handoff(ticket)):
            return False
        self._unverified_dispatches.pop(sid, None)
        self._forget_store_ticket(sid)
        self._store_draining.discard(sid)
        return True

    def pdd_stopped_receipt_ticket(self, sid, record):
        """Match an idle PDD controller to the exact handoff still awaiting proof."""
        self._assert_ui()
        ticket = self._store_tickets.get(sid)
        if (type(record) is not ReceiptRecord or record.state != "SUBMITTED" or self._disposed
                or ticket is None or sid in self._store_retiring or self.is_enabled(sid)
                or sid in self._pending or sid in self._sends or sid in self._prepared or sid in self._workers
                or not self.scheduler.can_release_isolated_handoff(ticket)):
            return None
        event, context = ticket.request.event, record.context
        anchor = ticket.anchor_message or event.message
        if ((event.scope.platform, event.scope.session_id, event.scope.shop_id, event.scope.operator_id,
             anchor.buyer_id, anchor.conversation_id, anchor.message_id)
                != ("pinduoduo", sid, context.shop_id, context.operator_id,
                    context.customer_id, context.conversation_id, context.source_message_id)
                or not context.reservation_id or self.scheduler._dispatch_key(ticket) != context.message_key
                or set(self._unverified_dispatches.get(sid, {})) - {context.reservation_id}):
            return None
        return ticket

    def release_pdd_isolated_handoff(self, sid, record, ticket):
        """Retire only the old scheduler ticket, retaining the buyer's delivery hold."""
        if (self._receipt_recovery is None or ticket is None
                or self.pdd_stopped_receipt_ticket(sid, record) is not ticket
                or not self._receipt_recovery.store.is_buyer_isolated(record)
                or not self.scheduler.release_isolated_handoff(ticket)):
            return False
        self._unverified_dispatches.pop(sid, None)
        self._forget_store_ticket(sid)
        self._store_draining.discard(sid)
        return True

    def _store_receipt_confirmed(self, sid, receipt):
        """Release only the original ticket proven by this late receipt."""
        self._assert_ui()
        ticket = self._store_tickets.get(sid)
        if (self._disposed or ticket is None or type(receipt) is not dict
                or receipt.get("status") != "CONFIRMED" or receipt.get("platform") not in {"pinduoduo", "douyin"}
                or not receipt.get("receipt_id") or not receipt.get("outgoing_message_id")):
            return
        event = ticket.request.event
        anchor = ticket.anchor_message or event.message
        if ((event.scope.platform, event.scope.session_id, event.scope.shop_id, event.scope.operator_id,
                anchor.buyer_id, anchor.conversation_id, anchor.message_id)
                != (receipt["platform"], sid, receipt.get("shop_id"), receipt.get("operator_id"),
                    receipt.get("customer_id"), receipt.get("conversation_id"), receipt.get("source_message_id"))):
            return
        # The recovery controller has already removed only this reservation's
        # unknown marker. Other unknown/in-flight work must continue to block.
        self._retire_store(sid, "ANSWER_PRESENT", pause=False)
        if not self._disposed and sid not in self._store_tickets and not self.has_unverified_dispatch(sid):
            # A generic late receipt might belong to another buyer. Publish this
            # display update only after this exact ticket has left the scheduler.
            self._status(sid, "STORE_RECEIPT_CONFIRMED", "平台历史已确认原问题已有答复")

    def _store_status(self, sid, kind, _text):
        # 2026-11-19 微信店 CONTROLLER_PAUSED 根因观测：记录 core 引擎转发
        # 到 store controller 的每个 status（含文本），定位是生成/发送/门禁
        # 哪一步触发了 retire(pause=True)。
        try:
            from utils.logger_loguru import get_logger
            get_logger(__name__).warning(
                "[store_production] _store_status sid={} kind={} text={} has_ticket={} retiring={}",
                sid[:12], kind, str(_text)[:80],
                sid in self._store_tickets, sid in self._store_retiring)
        except Exception:
            pass
        if sid not in self._store_tickets or sid in self._store_retiring:
            return
        if kind == "SENT_UNVERIFIED":
            if sid not in self._sends:
                self._retire_store(sid, "UNVERIFIED", pause=True)
        elif kind == "SENT":
            self._retire_store(sid, "COMPLETED", pause=False)
        elif kind == "ANSWER_PRESENT":
            # Only retire the ticket that owned this exact completed job. The
            # durable receipt proves an answer exists, not who sent it.
            ticket, held = self._store_tickets.get(sid), self._store_worker_tickets.get(sid)
            outcome = self.core.last_outcomes.get(sid)
            if held is None or held[0] is not ticket or outcome is None or outcome.job_id != held[1].job_id:
                return
            event, snapshot = ticket.request.event, held[1].snapshot
            anchor = ticket.anchor_message or event.message
            if ((event.scope.platform, event.scope.session_id, event.scope.shop_id, event.scope.operator_id,
                 anchor.buyer_id, anchor.conversation_id, anchor.message_id)
                    != (snapshot.platform, snapshot.session_id, snapshot.shop_id, snapshot.operator_id,
                        snapshot.customer_uid, snapshot.conversation_id, snapshot.message_id)):
                return
            self._retire_store(sid, "ANSWER_PRESENT", pause=False)
        elif kind in {"DRAFT_REVIEW", "SKIPPED", "CANCELLED", "NOT_SENT"}:
            outcome = self.core.last_outcomes.get(sid)
            reason = getattr(outcome, "reason", None)
            if kind == "SKIPPED" and reason == "shop_worker_busy":
                return
            ticket = self._store_tickets[sid]
            mapped = "NEEDS_HUMAN" if kind == "DRAFT_REVIEW" else kind
            event = ticket.request.event
            if (kind == "DRAFT_REVIEW" and reason == "buyer_delivery_held"
                    and getattr(outcome, "status", None) == "DRAFT_REVIEW"
                    and _can_wait_for_buyer_receipt(event)
                    and sid not in self._sends):
                # Waiting for another message's receipt has not attempted
                # this source. A fresh official read can retry it later.
                mapped = WAITING_BUYER_RECEIPT
            if mapped == "CANCELLED" or mapped == "SKIPPED" and reason == "duplicate_message":
                from core.reception_store_dispatch import _official_pending_event
                if _official_pending_event(event):
                    try:
                        dispatch_key = self.scheduler._dispatch_key(ticket)
                        evidence = _obligation_evidence_reader(self.core._ledger)(dispatch_key)
                        duplicate_unresolved = (evidence is None and kind == "SKIPPED"
                            and getattr(outcome, "status", None) == "SKIPPED"
                            and self.core._ledger.status(dispatch_key) == "CANCELLED")
                    except Exception:
                        evidence, duplicate_unresolved = None, False
                    if evidence == "platform_confirmed":
                        mapped = "COMPLETED"
                    elif evidence == "answer_present":
                        mapped = "ANSWER_PRESENT"
                    elif evidence == "verified_not_sent" and kind == "CANCELLED":
                        mapped = "NOT_SENT"
                    elif duplicate_unresolved:
                        mapped = SKIPPED_DUPLICATE
            self._retire_store(sid, mapped, pause=False)
        elif kind in {"PAUSED", "ERROR", "UNAVAILABLE", "DIAGNOSTIC"}:
            self._retire_store(sid, "CANCELLED", pause=True)

    def set_enabled(self, sid, enabled):
        if enabled is False:
            self._revoke_pilot(sid)
            self._clear_store_baselines(sid)
            if sid not in self._store_tickets:
                self._pause_idle_scope(sid)
        elif enabled is True and not self.is_enabled(sid):
            self._clear_store_baselines(sid)
        if enabled is False and sid in self._store_tickets and sid not in self._store_retiring:
            self._trace("store_target_stopped", reason="controller_disabled", generating=sid in self._workers)
            self._retire_store(sid, "CANCELLED", pause=True)
            return
        return super().set_enabled(sid, enabled)

    def set_ai_enabled(self, sid, enabled):
        self._revoke_pilot(sid)
        self._clear_store_baselines(sid)
        if sid in self._store_tickets:
            self._retire_store(sid, "CANCELLED", pause=True)
        else:
            self._pause_idle_scope(sid)
            super().set_enabled(sid, False)
        return super().set_ai_enabled(sid, enabled)

    def manual_intervention(self, sid):
        self._revoke_pilot(sid)
        self._clear_store_baselines(sid)
        return super().manual_intervention(sid)

    def bind_browser(self, sid, browser):
        if self._bindings.get(sid) is not browser:
            self._revoke_pilot(sid)
            self._clear_store_baselines(sid)
            if sid in self._store_tickets:
                self._retire_store(sid, "CANCELLED", pause=True)
            elif self.is_enabled(sid):
                self._pause_idle_scope(sid)
        result = super().bind_browser(sid, browser)
        from ui.reception_sdk_http_budget import install
        install(self, sid, browser)
        return result

    def _page_changed(self, sid, browser):
        if self._bindings.get(sid) is browser:
            self._revoke_pilot(sid)
            self._clear_store_baselines(sid)
            if sid in self._store_tickets:
                self._retire_store(sid, "CANCELLED", pause=True)
            else:
                self._pause_idle_scope(sid)
                super().set_enabled(sid, False)
        return super()._page_changed(sid, browser)

    def dispose(self):
        for sid in set(self._bindings) | set(self._pilot_authorities):
            self._revoke_pilot(sid)
        for sid in tuple(self._store_tickets):
            self._retire_store(sid, "CANCELLED", pause=True)
        self._store_baselines.clear()
        return super().dispose()
