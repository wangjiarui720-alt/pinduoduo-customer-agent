"""Pure store-routing contracts. No Qt, database, model, JVE or sender."""
from dataclasses import FrozenInstanceError, replace
import unittest
from unittest.mock import Mock
import uuid

from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import (StoreCohort, StoreDispatchScheduler,
    StoreDispatchTicket, StoreFocusFailure, StoreFocusProof, StoreInboundEvent, StoreMessageRef,
    StorePendingCandidate, SDK_DELIVERY_CONTRACT, PENDING_REPLY_BASELINE_KIND,
    event_delivery_contract)


class FakeExistingControllerAdapter:
    """A synthetic adapter admission, never an alternate send API."""
    def __init__(self):
        self.received, self.cancelled = [], []
        self.production_controller = Mock()

    def submit_target(self, ticket):
        self.received.append(ticket)
        # A real adapter seeds/checks the existing target core and supplies its
        # fresh page snapshot. It does not generate or send in this scheduler.
        self.production_controller.accept_verified_target(ticket)
        return True

    def cancel_scope(self, scope):
        self.cancelled.append(scope)
        self.production_controller.set_enabled(scope.session_id, False)


class ReceptionStoreDispatchTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.scope = OwnedIngressScope(session_id=str(uuid.uuid4()), shop_id="official-shop",
            operator_id="official-operator", document_epoch="document-a", connection_epoch="connection-a",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace", session_exists=True,
            identity_verified=True, owned_page=True)
        self.flow = self.make_flow()
        self.adapter = FakeExistingControllerAdapter()

    def make_flow(self, **limits):
        return StoreDispatchScheduler(clock=lambda: self.now, **limits)

    def message(self, name, target="A"):
        return StoreMessageRef("buyer-" + target, "conversation-" + target, name)

    def event(self, name="new-a", target="A", *, scope=None, generation=1, **changes):
        event = StoreInboundEvent(scope or self.scope, generation, self.message(name, target), self.now,
            source="verified_realtime_event", realtime_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True, direction="buyer",
            history=False, automated_source=False, suppressed=False)
        return replace(event, **changes)

    def cohort(self, *, scope=None, generation=1, messages=None, **changes):
        cohort = StoreCohort(scope or self.scope, generation, self.now,
            messages if messages is not None else (self.message("old-a"), self.message("old-b", "B")),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True)
        return replace(cohort, **changes)

    def ready(self, flow=None, *, scope=None, generation=1, messages=None):
        flow, scope = flow or self.flow, scope or self.scope
        self.assertEqual(flow.arm(scope, generation).status, "BASELINE_PENDING")
        self.assertEqual(flow.install_baseline(self.cohort(scope=scope, generation=generation,
                                                        messages=messages)).status, "READY")

    def cut(self, **changes):
        return replace(StoreCohort(self.scope, 1, self.now,
            source="verified_nonreplaying_registration_cut", generation_verified=True,
            baseline_kind="nonreplaying_registration_cut", registration_sequence=10), **changes)

    def sdk_event(self, name="new-sdk", target="A", **changes):
        event = replace(self.event(name, target), source="verified_sdk_new_delivery",
            delivery_contract=SDK_DELIVERY_CONTRACT, sdk_delivery_verified=True,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True,
            realtime_verified=False, history=None, automated_source=None, suppressed=None,
            registration_sequence=11)
        return replace(event, **changes)

    def test_v3_sdk_delivery_is_separate_from_legacy_realtime_history_and_nonbot_claims(self):
        self.flow.arm(self.scope, 1)
        self.flow.install_baseline(self.cut(delivery_contract=SDK_DELIVERY_CONTRACT))
        event = self.sdk_event()
        self.assertEqual(event_delivery_contract(event), SDK_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.observe(event).status, "QUEUED")
        self.assertIs(event.realtime_verified, False)
        self.assertEqual((event.history, event.automated_source, event.suppressed), (None, None, None))
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(ticket.baseline_kind, "nonreplaying_registration_cut")
        self.assertEqual(ticket.baseline_message_ids, ())
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")

    def test_v3_missing_mixed_or_truthy_proofs_never_advance_queue_or_watermark(self):
        self.flow.arm(self.scope, 1)
        self.flow.install_baseline(self.cut(delivery_contract=SDK_DELIVERY_CONTRACT))
        for changes in ({"sdk_delivery_verified": 1}, {"protocol_buyer_verified": False},
                        {"loaded_id_exclusion_verified": None}, {"message_identity_verified": False},
                        {"association_verified": False}, {"direction_verified": False},
                        {"generation_verified": False}, {"direction": "unknown"},
                        {"realtime_verified": True}, {"history": False}, {"automated_source": False},
                        {"suppressed": False}, {"delivery_contract": ""}, {"registration_sequence": None},
                        {"source": "verified_realtime_event"}):
            with self.subTest(changes=changes):
                event = replace(self.sdk_event(), **changes)
                self.assertIsNone(event_delivery_contract(event))
                self.assertEqual(self.flow.observe(event).status, "REJECTED")
        state = self.flow._shops[(self.scope.platform, self.scope.shop_id)]
        self.assertEqual(state.target_sequences, {})
        self.assertEqual(self.flow._records, {})
        self.assertEqual(self.flow.metadata(self.scope)["queued"], 0)

    def test_v1_v2_and_v3_cannot_exchange_event_or_cohort_delivery_contracts(self):
        for kind in ("v1", "v2", "v3"):
            with self.subTest(kind=kind):
                flow = self.make_flow(); flow.arm(self.scope, 1)
                cohort = self.cohort() if kind == "v1" else self.cut(
                    delivery_contract=SDK_DELIVERY_CONTRACT if kind == "v3" else "")
                self.assertEqual(flow.install_baseline(cohort).status, "READY")
                wrong = self.event(registration_sequence=11) if kind == "v3" else self.sdk_event()
                self.assertEqual(flow.observe(wrong).reason, "DELIVERY_CONTRACT_MISMATCH")
                self.assertEqual(flow.metadata(self.scope)["queued"], 0)
        flow = self.make_flow(); flow.arm(self.scope, 1)
        self.assertEqual(flow.install_baseline(replace(self.cohort(),
            delivery_contract=SDK_DELIVERY_CONTRACT)).status, "BASELINE_PENDING")
        self.assertEqual(flow.install_baseline(self.cut(delivery_contract="unverified-contract")).status,
                         "BASELINE_PENDING")

    def test_v3_preserves_postcut_sequence_and_per_target_older_delivery_suppression(self):
        self.flow.arm(self.scope, 1)
        self.flow.install_baseline(self.cut(delivery_contract=SDK_DELIVERY_CONTRACT))
        self.assertEqual(self.flow.observe(replace(self.sdk_event(), registration_sequence=10)).reason,
                         "REGISTRATION_SEQUENCE_UNVERIFIED")
        self.assertEqual(self.flow.observe(replace(self.sdk_event("a2"), registration_sequence=12)).status, "QUEUED")
        self.assertEqual(self.flow.observe(self.sdk_event("a1")).status, "SUPERSEDED")
        self.assertEqual(self.flow.observe(self.sdk_event("b1", "B")).status, "QUEUED")
        self.assertEqual(self.flow.next_target(self.scope, 1).event.message.message_id, "a2")

    def test_explicit_registration_cut_is_not_a_complete_or_message_identity_cohort(self):
        self.flow.arm(self.scope, 1)
        for changes in ({"complete": True}, {"messages": (self.message("old"),)},
                        {"message_identity_verified": True}, {"association_verified": True},
                        {"generation_verified": False}, {"registration_sequence": True},
                        {"registration_sequence": -1}, {"registration_sequence": 2147483648},
                        {"source": "loaded_cache_current_model"}):
            with self.subTest(changes=changes):
                outcome=self.flow.install_baseline(self.cut(**changes))
                self.assertEqual(outcome.status,"BASELINE_PENDING")
                self.assertEqual(self.flow._records,{})
        self.assertEqual(self.flow.install_baseline(self.cut()).reason,"REGISTRATION_CUT_INSTALLED")
        self.assertEqual(self.flow._records,{})
        self.assertEqual(self.flow.metadata(self.scope)["queued"],0)

    def test_cut_requires_strict_post_registration_sequence_without_upgrading_unknown_source(self):
        self.flow.arm(self.scope,1);self.flow.install_baseline(self.cut())
        self.assertEqual(self.flow.install_baseline(self.cut(registration_sequence=100)).reason,
                         "BASELINE_ALREADY_INSTALLED")
        for sequence in (None,False,0,9,10,2147483648):
            self.assertEqual(self.flow.observe(self.event(registration_sequence=sequence)).reason,
                             "REGISTRATION_SEQUENCE_UNVERIFIED")
        for changes in ({"history":None},{"automated_source":None},{"suppressed":None},
                        {"source":"loaded_cache_current_model"},{"association_verified":False}):
            self.assertEqual(self.flow.observe(self.event(registration_sequence=11,**changes)).reason,
                             "REALTIME_INBOUND_UNVERIFIED")
        self.assertEqual(self.flow.metadata(self.scope)["queued"],0)
        self.assertEqual(self.flow.observe(self.event("later-B","B",registration_sequence=12)).status,"QUEUED")
        # Exact cache joins can complete out of order; both are truly post-cut.
        self.assertEqual(self.flow.observe(self.event("earlier-A",registration_sequence=11)).status,"QUEUED")
        self.assertEqual(self.flow.observe(self.event("earlier-A",registration_sequence=11)).status,"DUPLICATE")
        request=self.flow.next_target(self.scope,1)
        ticket=self.flow.focus_complete(request,self.proof(request))
        self.assertEqual(ticket.baseline_kind,"nonreplaying_registration_cut")
        self.assertEqual(ticket.baseline_message_ids,())

    def test_cut_generation_scope_and_expiry_cannot_reuse_registration_boundary(self):
        self.flow.arm(self.scope,1);self.flow.install_baseline(self.cut())
        self.assertEqual(self.flow.observe(self.event(registration_sequence=11,generation=2)).status,"PAUSED")
        flow=self.make_flow();flow.arm(self.scope,1)
        self.assertEqual(flow.install_baseline(self.cut(observed_at=self.now-1)).status,"PAUSED")
        self.assertIsNone(flow.next_target(self.scope,1))

    def test_cut_late_older_same_buyer_join_cannot_retire_newer_queue_or_active_work(self):
        for phase in ("QUEUED", "FOCUS", "FOCUSED", "HANDOFF"):
            for age in (0, 99):
                with self.subTest(phase=phase, older_event_age=age):
                    flow = self.make_flow()
                    flow.arm(self.scope, 1)
                    flow.install_baseline(self.cut())
                    flow.observe(self.event("a2", registration_sequence=12))
                    flow.observe(self.event("b1", "B", registration_sequence=13))
                    request = ticket = None
                    if phase != "QUEUED":
                        request = flow.next_target(self.scope, 1)
                    if phase in {"FOCUSED", "HANDOFF"}:
                        ticket = flow.focus_complete(request, self.proof(request))
                    if phase == "HANDOFF":
                        self.assertEqual(flow.handoff(ticket, self.adapter).status, "DELEGATED")
                    before = flow.metadata(self.scope)
                    older = self.event("a1", registration_sequence=11, observed_at=self.now - age)
                    self.assertEqual(flow.observe(older).status, "SUPERSEDED")
                    self.assertEqual(flow._records[(self.scope.platform, self.scope.shop_id, "a1")][1],
                                     "SUPERSEDED")
                    self.assertEqual(flow.metadata(self.scope), before)
                    self.assertEqual(flow.observe(older).status, "DUPLICATE")
                    if phase == "QUEUED":
                        request = flow.next_target(self.scope, 1)
                    self.assertEqual(request.event.message.message_id, "a2")
                    if ticket is None:
                        ticket = flow.focus_complete(request, self.proof(request))
                    if phase != "HANDOFF":
                        self.assertEqual(flow.handoff(ticket, self.adapter).status, "DELEGATED")
                    flow.complete(ticket, "COMPLETED")
                    self.assertEqual(flow.next_target(self.scope, 1).event.message.message_id, "b1")

    def test_cut_equal_callback_sequence_with_different_id_is_rejected_without_replacing_ticket(self):
        self.flow.arm(self.scope, 1)
        self.flow.install_baseline(self.cut())
        self.flow.observe(self.event("a2", registration_sequence=12))
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        result = self.flow.observe(self.event("conflicting-id", registration_sequence=12))
        self.assertEqual((result.status, result.reason), ("REJECTED", "REGISTRATION_SEQUENCE_CONFLICT"))
        self.assertNotIn((self.scope.platform, self.scope.shop_id, "conflicting-id"), self.flow._records)
        self.assertEqual(self.flow.observe(self.event("a1", registration_sequence=11)).status, "SUPERSEDED")
        self.assertEqual(self.flow.observe(self.event("a1", registration_sequence=12)).reason,
                         "REGISTRATION_SEQUENCE_CONFLICT")
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.assertTrue(self.flow.owns_ticket(ticket))
        self.assertEqual(self.adapter.received, [ticket])

    def test_cut_older_join_at_record_limit_remains_suppressed_without_retiring_newer_work(self):
        for phase in ("QUEUED", "FOCUSED"):
            with self.subTest(phase=phase):
                flow = self.make_flow(max_records=1)
                flow.arm(self.scope, 1)
                flow.install_baseline(self.cut())
                flow.observe(self.event("a2", registration_sequence=12))
                ticket = None
                if phase == "FOCUSED":
                    request = flow.next_target(self.scope, 1)
                    ticket = flow.focus_complete(request, self.proof(request))
                before = flow.metadata(self.scope)
                for _ in range(2):
                    self.assertEqual(flow.observe(self.event("a1", registration_sequence=11,
                                                            observed_at=self.now - 99)).status, "SUPERSEDED")
                    self.assertEqual(flow.metadata(self.scope), before)
                    self.assertEqual(len(flow._records), 1)
                if ticket is None:
                    request = flow.next_target(self.scope, 1)
                    self.assertEqual(request.event.message.message_id, "a2")
                    ticket = flow.focus_complete(request, self.proof(request))
                self.assertEqual(flow.handoff(ticket, self.adapter).status, "DELEGATED")

    def test_cut_watermark_is_per_buyer_and_unverified_event_cannot_raise_it(self):
        self.flow.arm(self.scope, 1)
        self.flow.install_baseline(self.cut())
        self.assertEqual(self.flow.observe(self.event("b2", "B", registration_sequence=12)).status, "QUEUED")
        for changes in ({"history": None}, {"automated_source": None}, {"suppressed": None},
                        {"realtime_verified": False}, {"association_verified": False}):
            self.assertEqual(self.flow.observe(self.event("unknown-a", registration_sequence=99,
                                                        **changes)).reason, "REALTIME_INBOUND_UNVERIFIED")
        self.assertEqual(self.flow.observe(self.event("a1", registration_sequence=11)).status, "QUEUED")
        # A legitimate newer callback still replaces A1, preserving its turn.
        self.assertEqual(self.flow.observe(self.event("a2", registration_sequence=13)).status, "QUEUED")
        self.assertEqual(self.flow._records[(self.scope.platform, self.scope.shop_id, "a1")][1], "SUPERSEDED")
        self.assertNotIn((self.scope.platform, self.scope.shop_id, "unknown-a"), self.flow._records)
        order = []
        for _ in range(2):
            request = self.flow.next_target(self.scope, 1)
            order.append(request.event.message.message_id)
            ticket = self.flow.focus_complete(request, self.proof(request))
            self.flow.handoff(ticket, self.adapter)
            self.flow.complete(ticket, "COMPLETED")
        self.assertEqual(order, ["b2", "a2"])

    def test_complete_cohort_keeps_original_join_order_without_callback_watermarks(self):
        self.ready()
        self.flow.observe(self.event("a2", registration_sequence=12))
        self.flow.observe(self.event("a1", registration_sequence=11))
        self.assertEqual(self.flow.next_target(self.scope, 1).event.message.message_id, "a1")

    def proof(self, request, **changes):
        proof = StoreFocusProof(request.event.scope, request.event.generation, request.event.message, self.now,
            account_verified=True, association_verified=True, page_ready=True, observation_complete=True,
            composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=True, manual=False)
        return replace(proof, **changes)

    def test_stale_handoff_turn_is_retired_on_rearm_instead_of_freezing_the_shop(self):
        """2026-11-11 实测：EXPLICIT_PAUSE 保留 HANDOFF 回合（已提交 IPC 无法
        撤回），arm() 从此永远 PAUSED/HANDOFF_PENDING——整店锁死、开关禁用、
        积压无法回复，只能重启。事件证据老化（三道闸防重发）后必须允许
        退役重武装。"""
        self.ready()
        ticket = self.ticket()
        request = ticket.request
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.pause(self.scope, "EXPLICIT_PAUSE")
        self.assertEqual(self.flow.arm(self.scope, 2).reason, "HANDOFF_PENDING")
        # 事件新鲜期过后：退役陈旧回合，重新武装成功。
        self.now = request.event.observed_at + 301.0
        self.assertEqual(self.flow.arm(self.scope, 2).status, "BASELINE_PENDING")
        state = self.flow._shops[(self.scope.platform, self.scope.shop_id)]
        self.assertIsNone(state.active)

    def ticket(self, flow=None, *, name="new-a", target="A", scope=None, generation=1):
        flow, scope = flow or self.flow, scope or self.scope
        self.assertEqual(flow.observe(self.event(name, target, scope=scope, generation=generation)).status, "QUEUED")
        request = flow.next_target(scope, generation)
        self.assertIsNotNone(request)
        ticket = flow.focus_complete(request, self.proof(request))
        self.assertIsNotNone(ticket)
        return ticket

    def test_card_kind_uses_session_level_key(self):
        message = self.message("new-a")
        self.assertEqual(StoreDispatchScheduler._key(self.scope, message),
                         ("douyin", "official-shop", "new-a"))
        self.assertEqual(StoreDispatchScheduler._key(self.scope, message, "card"),
                         ("douyin", "official-shop", "__card_tail__", "conversation-A"))

    def test_skipped_unsent_official_pending_is_re_admitted_not_duplicate(self):
        """官方预警收尾（2026-11-26 真机铁证）：候选在 HANDOFF 后被控制器以
        complete("SKIPPED") 结算（「本轮未取得此消息的处理权，未发起发送」）
        ——消息从未发送。平台预警仍在（未读/倒计时）时扫描器每轮重提交同
        一锚点，必须重新准入而非被 MESSAGE_ALREADY_OBSERVED 永久拦截，否则
        预警会话卡死到平台主动关闭（用户权威标准：会话级信号出现必须拉起
        理解并回复）。与 CANCELLED/NOT_SENT 重接纳同类。"""
        self.ready()
        card = StorePendingCandidate(self.scope, 1, self.message("new-a"), self.now,
            source="verified_official_pending_snapshot", account_verified=True,
            message_identity_verified=True, association_verified=True, direction_verified=True,
            generation_verified=True, latest_incoming_verified=True, pending_reply_verified=True,
            observation_complete=True, kind="reply")
        self.assertEqual(self.flow.observe_pending(card).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        self.assertIsNotNone(request)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertIsNotNone(ticket)
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "SKIPPED")
        key = self.flow._key(self.scope, self.message("new-a"))
        self.assertEqual(self.flow._records[key][1], "SKIPPED")
        # 更新的官方读取重提交同一锚点：重新准入。
        self.assertEqual(self.flow.observe_pending(card).status, "QUEUED")
        # 重新入队后的同 tick 重放仍去重（防重复发送契约保留）。
        self.assertEqual(self.flow.observe_pending(card).status, "DUPLICATE")

    def test_card_candidate_not_duplicated_by_processed_buyer_message(self):
        """系统卡收尾候选复用「最后买家消息」作聚焦锚点，但去重键必须独立：
        买家消息已被普通回复处理（COMPLETED）后，同 message_id 的收尾候选
        仍要能准入，否则收尾语会被 MESSAGE_ALREADY_OBSERVED 永久拦截。"""
        self.ready()
        ticket = self.ticket()
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "COMPLETED")
        # 普通回复 key 已 COMPLETED，普通重复观察仍 DUPLICATE。
        self.assertEqual(self.flow.observe(self.event("new-a")).status, "DUPLICATE")
        # kind='card' 收尾候选（同一 message_id）用会话级 key，不被拦截。
        card = StorePendingCandidate(self.scope, 1, self.message("new-a"), self.now,
            source="verified_official_pending_snapshot", account_verified=True,
            message_identity_verified=True, association_verified=True, direction_verified=True,
            generation_verified=True, latest_incoming_verified=True, pending_reply_verified=True,
            observation_complete=True, kind="card")
        self.assertEqual(self.flow.observe_pending(card).status, "QUEUED")

    def test_card_focus_accepts_system_tail_proof_but_plain_reply_still_rejects(self):
        """收尾候选聚焦的系统卡尾快照 at_latest/is_unreplied 天然为 False，聚焦
        必须接受；普通候选仍要求 at_latest/is_unreplied 为 True（不放宽）。"""
        self.ready()
        card = StorePendingCandidate(self.scope, 1, self.message("new-a"), self.now,
            source="verified_official_pending_snapshot", account_verified=True,
            message_identity_verified=True, association_verified=True, direction_verified=True,
            generation_verified=True, latest_incoming_verified=True, pending_reply_verified=True,
            observation_complete=True, kind="card")
        self.assertEqual(self.flow.observe_pending(card).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        self.assertIsNotNone(request)
        ticket = self.flow.focus_complete(request, self.proof(request, at_latest=False, is_unreplied=False))
        self.assertIsNotNone(ticket)

    def test_pdd_official_panel_candidate_focus_accepts_platform_tail(self):
        """2026-11-26 全平台统一（真机：小麻麻服饰店「已等待31分钟」）：
        PDD 官方 unreply 面板候选（kind=official_unreply_panel，普通事件
        pending_reply_verified=False）此前在 FOCUS 阶段因 proof.is_unreplied
        =False（平台系统卡/商家自动回复尾）被判 FOCUS_SUPERSEDED →
        CANCELLED→QUEUED 无限循环，永不发送。现与抖音 pending 快照享受
        同样的官方提示权威豁免：平台提示出现必须拉起并回复。普通候选无
        官方背书仍拒绝（见下一条测试）。"""
        self.ready()
        official = replace(self.event("new-a"), kind="official_unreply_panel")
        self.assertEqual(self.flow.observe(official).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        self.assertIsNotNone(request)
        ticket = self.flow.focus_complete(
            request, self.proof(request, at_latest=False, is_unreplied=False))
        self.assertIsNotNone(ticket)
        self.assertEqual(ticket.baseline_kind, PENDING_REPLY_BASELINE_KIND)

    def test_pdd_official_panel_deadline_failure_is_readmitted_not_duplicate(self):
        """2026-11-26 用户权威标准（监测层与抖音对齐）：官方待回复提示为
        标准，有就必须回复。PDD 官方面板候选聚焦 READ deadline 失败后
        （真机 3926389128「请尽快解决售后问题」：12:53 QUEUED→deadline，
        reader 按 PANEL_REEMIT_MS 重投 seq=2..5 全部 MESSAGE_ALREADY_
        OBSERVED，回复永不发出——11:06 的 4705316197 案例被面板行消失掩
        盖），失败态记录（PENDING_PROOF_EXPIRED，genuinely unanswered）
        必须重新准入而非永久 DUPLICATE；3 次判死后进入 5 分钟退避，退避
        期内重投拒绝、到期放行；QUEUED/UNVERIFIED/COMPLETED 仍去重（防
        重复发送）。"""
        self.ready()
        official = replace(self.event("new-a"), kind="official_unreply_panel")
        key = self.flow._key(self.scope, self.message("new-a"))
        seq = [0]
        def deadline_round():
            seq[0] += 1
            event = replace(official, registration_sequence=10 + seq[0],
                            observed_at=self.now)
            self.assertEqual(self.flow.observe(event).status, "QUEUED")
            request = self.flow.next_target(self.scope, 1)
            self.assertIsNotNone(request)
            self.now = request.expires_at + 1.0
            self.assertIsNone(self.flow.focus_complete(
                request, StoreFocusFailure(request, "DEADLINE_EXPIRED")))
        # 第 1、2 次失败：PENDING_PROOF_EXPIRED，重投重新准入。
        deadline_round()
        self.assertEqual(self.flow._records[key][1], "PENDING_PROOF_EXPIRED")
        deadline_round()
        self.assertEqual(self.flow._records[key][1], "PENDING_PROOF_EXPIRED")
        # 第 3 次失败：判死 + 5 分钟退避。
        deadline_round()
        self.assertEqual(self.flow._records[key][1], "PENDING_FOCUS_RETRY_EXHAUSTED")
        # 退避期内重投拒绝（时间闸；observed_at 保持在新鲜期与退避窗口内）。
        stale = replace(official, registration_sequence=10 + seq[0] + 1,
                        observed_at=self.now)
        self.assertEqual(self.flow.observe(stale).reason, "PENDING_PROOF_EXPIRED")
        # 退避到期后重新准入；同 tick 重放仍去重。
        self.now += 301.0
        fresh = replace(official, registration_sequence=10 + seq[0] + 2,
                        observed_at=self.now)
        self.assertEqual(self.flow.observe(fresh).status, "QUEUED")
        self.assertEqual(self.flow.observe(replace(fresh, registration_sequence=10 + seq[0] + 3,
                                                   observed_at=self.now)).status, "DUPLICATE")

    def test_plain_reply_focus_still_rejects_system_tail_proof(self):
        """普通候选的聚焦 proof 若 at_latest/is_unreplied 为 False（系统卡尾特征），
        仍必须被拒绝，避免把系统卡尾误当普通回复聚焦。"""
        self.ready()
        self.assertEqual(self.flow.observe(self.event("new-a")).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        self.assertIsNotNone(request)
        self.assertIsNone(self.flow.focus_complete(request, self.proof(request, at_latest=False, is_unreplied=False)))

    def test_default_off_and_complete_cohort_required_cache_sweep_is_not_baseline(self):
        self.assertEqual(self.flow.observe(self.event()).status, "OFF")
        self.assertEqual(self.flow.arm(self.scope, 1).status, "BASELINE_PENDING")
        for changes in ({"complete": False}, {"source": "loaded_cache_current_model"},
                        {"association_verified": False}, {"generation_verified": False}):
            self.assertEqual(self.flow.install_baseline(self.cohort(**changes)).status, "BASELINE_PENDING")
        self.assertEqual(self.flow.observe(self.event()).status, "BASELINE_PENDING")
        self.assertIsNone(self.flow.next_target(self.scope, 1))
        self.assertEqual(self.flow.install_baseline(self.cohort()).status, "READY")
        self.assertEqual(self.flow.observe(self.event("old-a")).status, "DUPLICATE")
        self.assertEqual(self.flow.observe(self.event()).status, "QUEUED")

    def test_every_realtime_direction_history_automation_association_proof_is_strict(self):
        self.ready()
        variants = [{"source": "loaded_cache_current_model"}, {"realtime_verified": False},
            {"message_identity_verified": 1}, {"association_verified": False}, {"direction_verified": False},
            {"generation_verified": False}, {"direction": "unknown"}, {"direction": "seller"},
            {"history": None}, {"history": 0}, {"history": True}, {"automated_source": None},
            {"automated_source": 0}, {"automated_source": True}, {"suppressed": None}, {"suppressed": True}]
        for changes in variants:
            with self.subTest(changes=list(changes)):
                self.assertEqual(self.flow.observe(self.event(**changes)).reason, "REALTIME_INBOUND_UNVERIFIED")
                self.assertEqual(self.flow.metadata(self.scope)["status"], "READY")
                self.assertEqual(self.flow.metadata(self.scope)["queued"], 0)

    def test_scope_account_document_connection_and_generation_cannot_cross(self):
        for changes in ({"identity_verified": False}, {"operator_id": "other-operator"},
                        {"session_id": str(uuid.uuid4())}, {"document_epoch": "document-b"},
                        {"connection_epoch": "connection-b"}, {"page_url": "https://evil.invalid/workspace"}):
            with self.subTest(changes=list(changes)):
                flow = self.make_flow()
                self.ready(flow)
                self.assertEqual(flow.observe(self.event(scope=replace(self.scope, **changes))).status, "PAUSED")
                self.assertIsNone(flow.next_target(self.scope, 1))
        newer = self.make_flow()
        self.ready(newer, generation=2)
        self.assertEqual(newer.observe(self.event(generation=1)).reason, "STALE_GENERATION")
        self.assertEqual(newer.metadata(self.scope)["status"], "READY")
        self.assertEqual(newer.observe(self.event(generation=3)).status, "PAUSED")

    def test_new_assembly_for_same_shop_retires_old_slot_and_arms_new_baseline(self):
        # A pinduoduo page reload / second owned browser yields a new session_id
        # and connection_epoch for the SAME official shop. The newer assembly must
        # retire the old armed slot and get its own BASELINE_PENDING state, so its
        # cohort can install; the old sid's events are then stale.
        old = self.scope
        new = replace(old, session_id=str(uuid.uuid4()), connection_epoch="connection-new",
                      document_epoch="document-new")
        self.ready()  # old scope READY (v1 complete cohort)
        self.flow.observe(self.event("fresh-old-a"))
        self.assertEqual(self.flow.metadata(old)["queued"], 1)
        # New assembly arms for the same shop while old is READY. The old slot is
        # retired and the live slot becomes the new scope's BASELINE_PENDING state.
        armed = self.flow.arm(new, 1)
        self.assertEqual(armed.status, "BASELINE_PENDING")
        self.assertEqual(self.flow.metadata(new)["status"], "BASELINE_PENDING")
        self.assertEqual(self.flow.metadata(new)["queued"], 0)  # old queue cancelled
        # New complete cohort installs -> READY; a new event queues; an old event
        # targeting the retired scope is rejected as a scope/cross mismatch.
        self.assertEqual(self.flow.install_baseline(self.cohort(scope=new)).status, "READY")
        self.assertEqual(self.flow.observe(self.event(scope=new, name="new-a")).status, "QUEUED")
        self.assertEqual(self.flow.observe(self.event(scope=old, name="old-a-again")).status, "PAUSED")

    def test_new_assembly_arms_even_when_old_cut_never_installed(self):
        # Regression: old sid stuck in BASELINE_PENDING (cut never installed) must
        # not block the newer replacement assembly from arming and installing.
        old = self.scope
        new = replace(old, session_id=str(uuid.uuid4()), connection_epoch="connection-new")
        self.assertEqual(self.flow.arm(old, 1).status, "BASELINE_PENDING")
        armed = self.flow.arm(new, 1)
        self.assertEqual(armed.status, "BASELINE_PENDING")
        self.assertEqual(self.flow.install_baseline(self.cohort(scope=new)).status, "READY")
        self.assertEqual(self.flow.observe(self.event(scope=new)).status, "QUEUED")

    def test_cancelled_queued_message_re_arms_after_scope_retirement(self):
        # Field scenario (pinduoduo): a buyer message is QUEUED under gen=1, then
        # the page's loading jitter bumps the epoch and the old slot is retired
        # (SCOPE_CHANGED) before focus ran. _pause marks the queued event
        # CANCELLED. The reader re-emits the SAME message with the new scope; it
        # must be re-admitted (re-queued) instead of being a permanent DUPLICATE,
        # otherwise the unanswered message is silently lost.
        old = self.scope
        new = replace(old, session_id=str(uuid.uuid4()), connection_epoch="connection-new",
                      document_epoch="document-new")
        self.ready()  # old scope READY
        self.assertEqual(self.flow.observe(self.event("buyer-hello")).status, "QUEUED")
        key = self.flow._key(self.scope, self.message("buyer-hello"))
        self.assertEqual(self.flow._records[key][1], "QUEUED")
        # Retirement: a newer assembly arms the same shop while old is READY.
        self.assertEqual(self.flow.arm(new, 1).status, "BASELINE_PENDING")
        self.assertEqual(self.flow._records[key][1], "CANCELLED")
        self.assertEqual(self.flow.metadata(new)["queued"], 0)
        # Rebuild completes; reader re-emits the same message under the rebuilt
        # scope (new session/epochs) -> must be re-admitted, not DUPLICATE.
        self.assertEqual(self.flow.install_baseline(self.cohort(scope=new)).status, "READY")
        outcome = self.flow.observe(self.event("buyer-hello", scope=new))
        self.assertEqual(outcome.status, "QUEUED")
        self.assertEqual(self.flow._records[key][1], "QUEUED")
        self.assertEqual(self.flow.metadata(new)["queued"], 1)
        # But a same rebuilt-assembly replay of the same id stays deduped.
        self.assertEqual(self.flow.observe(self.event("buyer-hello", scope=new)).status, "DUPLICATE")
        self.ready()
        for name, target in (("a1", "A"), ("b1", "B")):
            self.flow.observe(self.event(name, target))
        order = []
        for _ in range(4):
            request = self.flow.next_target(self.scope, 1)
            order.append(request.event.message.message_id)
            self.assertIsNone(self.flow.next_target(self.scope, 1))
            ticket = self.flow.focus_complete(request, self.proof(request))
            self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
            self.assertIsNone(self.flow.next_target(self.scope, 1))
            if order == ["a1"]:
                self.flow.observe(self.event("a2", "A"))
                self.flow.observe(self.event("a3", "A"))
            elif order == ["a1", "b1"]:
                self.flow.observe(self.event("b2", "B"))
            self.flow.complete(ticket, "COMPLETED")
        self.assertEqual(order, ["a1", "b1", "a3", "b2"])

    def test_cancelled_on_same_assembly_gen_bump_is_re_admitted_not_duplicate(self):
        # Field scenario (pinduoduo): loading jitter bumps generation WITHOUT a
        # page reload (same session_id/document_epoch/connection_epoch). The
        # QUEUED event is marked CANCELLED by the pause, then the reader re-emits
        # the same message on the same assembly. It must be re-admitted (it was
        # never sent), not permanently deduped as a same-assembly duplicate.
        self.ready()
        self.assertEqual(self.flow.observe(self.event("buyer-hello")).status, "QUEUED")
        key = self.flow._key(self.scope, self.message("buyer-hello"))
        self.assertEqual(self.flow._records[key][1], "QUEUED")
        # Generation bump on the SAME scope (loading jitter, no page reload).
        self.assertEqual(self.flow.arm(self.scope, 2).status, "BASELINE_PENDING")
        self.assertEqual(self.flow._records[key][1], "CANCELLED")
        self.assertEqual(self.flow.install_baseline(self.cohort(generation=2)).status, "READY")
        # Re-emit on the same assembly (same session/epochs) must re-admit.
        outcome = self.flow.observe(self.event("buyer-hello", generation=2))
        self.assertEqual(outcome.status, "QUEUED")
        self.assertEqual(self.flow._records[key][1], "QUEUED")
        # A second same-tick replay while still queued stays deduped.
        self.assertEqual(self.flow.observe(self.event("buyer-hello", generation=2)).status, "DUPLICATE")

    def test_queue_and_record_saturation_pause_without_silent_drop_or_eviction(self):
        limited = self.make_flow(max_queue=2)
        self.ready(limited)
        limited.observe(self.event("a1"))
        limited.observe(self.event("b1", "B"))
        result = limited.observe(self.event("overflow", "C"))
        self.assertEqual((result.status, result.reason, result.queued), ("PAUSED", "QUEUE_OVERFLOW", 0))
        self.assertIsNone(limited.next_target(self.scope, 1))
        # A new explicit arm requires another complete baseline. Cancelled IDs
        # remain in the record table (never evicted), but a cancelled (unsent)
        # event must be re-admissible when the reader re-emits it, not a permanent
        # DUPLICATE -- otherwise queue overflow silently drops buyer messages.
        self.ready(limited)
        self.assertEqual(limited.observe(self.event("a1")).status, "QUEUED")
        self.assertIn(self.flow._key(self.scope, self.message("a1")), limited._records)
        records = self.make_flow(max_records=2)
        self.ready(records)
        self.assertEqual(records.observe(self.event()).reason, "RECORD_LIMIT")
        self.assertEqual(records.metadata(self.scope)["status"], "PAUSED")

    def test_pending_queue_backpressure_preserves_existing_targets_and_a_live_slot(self):
        flow = self.make_flow(max_queue=3)
        self.ready(flow)
        self.assertEqual(flow.observe(self.event("live-first")).status, "QUEUED")
        pending = StorePendingCandidate(self.scope, 1, self.message("pending-b", "B"), self.now,
            source="verified_official_pending_snapshot", account_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True,
            latest_incoming_verified=True, pending_reply_verified=True, observation_complete=True)
        more = replace(pending, message=self.message("pending-c", "C"))
        self.assertEqual(flow.observe_pending(pending).status, "QUEUED")
        self.assertEqual(flow.observe_pending(pending).status, "DUPLICATE")
        result = flow.observe_pending(more)
        self.assertEqual((result.status, result.reason, result.queued), ("SKIPPED", "PENDING_QUEUE_BUSY", 2))
        self.assertEqual(flow.metadata(self.scope)["status"], "READY")
        self.assertEqual(flow.observe(self.event("new-live", "D")).status, "QUEUED")
        first = flow.next_target(self.scope, 1)
        self.assertEqual(first.event.message.message_id, "live-first")

    def test_official_message_id_dedupe_conflicts_and_cohort_commit_are_atomic(self):
        self.ready()
        self.assertEqual(self.flow.observe(self.event()).status, "QUEUED")
        self.assertEqual(self.flow.observe(self.event()).status, "DUPLICATE")
        self.assertEqual(self.flow.observe(self.event(target="B")).reason, "MESSAGE_ID_CONFLICT")
        broken = self.make_flow()
        broken.arm(self.scope, 1)
        cohort = self.cohort(messages=(self.message("same-id"), self.message("same-id", "B")))
        self.assertEqual(broken.install_baseline(cohort).reason, "MESSAGE_ID_CONFLICT")
        self.assertEqual(len(broken._records), 0)

    def test_focus_must_recheck_exact_account_customer_source_empty_input_and_latest(self):
        invalid = [{"account_verified": False}, {"association_verified": False}, {"page_ready": False},
            {"observation_complete": False}, {"composer_empty": False}, {"composer_empty": None},
            {"attachments_present": True}, {"manual": True}, {"manual": None},
            {"at_latest": False},
            {"message": self.message("new-a", "B")}, {"generation": True},
            {"scope": replace(self.scope, operator_id="other")}, {"observed_at": self.now - 30}]
        for changes in invalid:
            with self.subTest(changes=list(changes)):
                flow = self.make_flow()
                self.ready(flow)
                flow.observe(self.event())
                request = flow.next_target(self.scope, 1)
                self.assertIsNone(flow.focus_complete(request, self.proof(request, **changes)))
                self.assertEqual(flow.metadata(self.scope)["status"], "PAUSED")
        self.assertEqual(self.adapter.received, [])

    def test_focus_sees_newer_same_buyer_message_before_event_without_pausing_other_buyer(self):
        self.ready()
        self.flow.observe(self.event("a1"))
        self.flow.observe(self.event("b1", "B"))
        request = self.flow.next_target(self.scope, 1)
        self.assertIsNone(self.flow.focus_complete(request, self.proof(request, message=self.message("a2"))))
        self.assertEqual(self.flow.metadata(self.scope)["status"], "READY")
        self.assertEqual(self.flow.metadata(self.scope)["queued"], 1)
        self.assertNotIn((self.scope.platform, self.scope.shop_id, "a2"), self.flow._records)
        self.assertEqual(self.flow.observe(self.event("a1")).status, "DUPLICATE")
        self.assertEqual(self.flow.next_target(self.scope, 1).event.message.message_id, "b1")
        self.assertEqual(self.adapter.received, [])

    def test_only_adapter_handoff_runs_and_target_baseline_cohort_is_forwarded(self):
        self.ready()
        ticket = self.ticket()
        self.assertEqual(ticket.baseline_message_ids, ("old-a",))
        self.assertFalse(ticket.can_send)
        result = self.flow.handoff(ticket, self.adapter)
        self.assertEqual((result.status, result.reason), ("DELEGATED", "EXISTING_CONTROLLER_OWNS_REPLY"))
        self.adapter.production_controller.accept_verified_target.assert_called_once_with(ticket)
        self.adapter.production_controller.send.assert_not_called()
        self.assertEqual(self.flow.handoff(ticket, self.adapter).reason, "STALE_TICKET")
        self.flow.complete(ticket, "NOT_SENT")
        self.assertEqual(self.flow.observe(self.event()).status, "DUPLICATE")
        self.assertFalse(self.flow.metadata(self.scope)["in_flight"])

    def test_pause_after_handoff_is_unknown_blocks_rearm_and_never_retries(self):
        self.ready()
        ticket = self.ticket()
        self.flow.handoff(ticket, self.adapter)
        # Simulate the production controller's synchronous PAUSED signal.
        old_cancel = self.adapter.cancel_scope
        def reentrant_cancel(scope):
            old_cancel(scope)
            self.flow.pause(scope)
        self.adapter.cancel_scope = reentrant_cancel
        self.assertEqual(self.flow.pause(self.scope).status, "PAUSED")
        self.assertEqual(len(self.adapter.cancelled), 1)
        self.assertTrue(self.flow.metadata(self.scope)["in_flight"])
        self.assertEqual(self.flow.arm(self.scope, 1).reason, "HANDOFF_PENDING")
        self.assertEqual(self.flow.handoff(ticket, self.adapter).reason, "STALE_TICKET")
        self.flow.complete(ticket, "UNVERIFIED")
        self.assertTrue(self.flow.metadata(self.scope)["in_flight"])
        self.assertEqual(self.flow.metadata(self.scope)["status"], "PAUSED")
        self.assertEqual(self.flow.arm(self.scope, 1).reason, "HANDOFF_PENDING")
        self.flow.complete(ticket, "CANCELLED")
        self.assertTrue(self.flow.metadata(self.scope)["in_flight"])
        self.flow.complete(ticket, "NOT_SENT")
        self.ready()
        self.assertEqual(self.flow.observe(self.event()).status, "DUPLICATE")
        self.assertEqual(len(self.adapter.received), 1)

    def test_adapter_throw_after_admission_and_sync_completion_do_not_duplicate_work(self):
        self.ready()
        ticket = self.ticket()
        old_submit = self.adapter.submit_target
        def throws_after_accept(item):
            old_submit(item)
            raise RuntimeError("PRIVATE_CALLBACK_BODY")
        self.adapter.submit_target = throws_after_accept
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "PAUSED")
        self.assertEqual(len(self.adapter.received), 1)
        self.assertEqual(self.flow.handoff(ticket, self.adapter).reason, "STALE_TICKET")
        self.flow.complete(ticket, "UNVERIFIED")
        self.assertTrue(self.flow.metadata(self.scope)["in_flight"])
        self.flow.complete(ticket, "NOT_SENT")
        self.ready()
        next_ticket = self.ticket(name="next-b", target="B")
        def completes_synchronously(item):
            self.flow.complete(item, "COMPLETED")
            return True
        self.adapter.submit_target = completes_synchronously
        self.assertEqual(self.flow.handoff(next_ticket, self.adapter).reason, "CONTROLLER_COMPLETED_SYNCHRONOUSLY")
        self.assertFalse(self.flow.metadata(self.scope)["in_flight"])

    def test_buyer_bursts_replace_queued_and_unhanded_focus_without_pausing_other_targets(self):
        self.ready()
        self.flow.observe(self.event("a1"))
        self.flow.observe(self.event("a2"))
        self.flow.observe(self.event("b1", "B"))
        first = self.flow.next_target(self.scope, 1)
        self.assertEqual(first.event.message.message_id, "a2")
        focused = self.flow.focus_complete(first, self.proof(first))
        self.flow.observe(self.event("a3"))
        self.assertEqual(self.flow.handoff(focused, self.adapter).reason, "STALE_TICKET")
        self.assertEqual(self.flow.metadata(self.scope)["status"], "READY")
        second = self.flow.next_target(self.scope, 1)
        self.assertEqual(second.event.message.message_id, "b1")
        self.flow.focus_complete(second, self.proof(second))
        for name in ("a1", "a2"):
            self.assertEqual(self.flow.observe(self.event(name)).status, "DUPLICATE")

    def test_pause_stale_callbacks_expiry_and_context_revocation_cancel_pending_targets(self):
        self.ready()
        self.flow.observe(self.event())
        request = self.flow.next_target(self.scope, 1)
        self.flow.pause(self.scope, "MANUAL_INTERVENTION")
        self.ready()
        self.assertIsNone(self.flow.focus_complete(request, self.proof(request)))
        self.flow.pause(self.scope)
        newer_scope = replace(self.scope, document_epoch="new-document", connection_epoch="new-connection")
        self.ready(scope=newer_scope, generation=2)
        self.assertEqual(self.flow.pause(self.scope).reason, "STALE_SCOPE")
        self.assertEqual(self.flow.metadata(newer_scope)["status"], "READY")
        for changes, reason in (({"account_verified": False}, "ACCOUNT_UNVERIFIED"),
                ({"composer_empty": False}, "MANUAL_INTERVENTION"), ({"manual": True}, "MANUAL_INTERVENTION"),
                ({"policy_enabled": False}, "POLICY_DISABLED")):
            flow = self.make_flow()
            self.ready(flow)
            values = dict(account_verified=True, composer_empty=True, manual=False, policy_enabled=True)
            values.update(changes)
            self.assertEqual(flow.validate_context(self.scope, 1, **values).reason, reason)
        expiring = self.make_flow()
        self.ready(expiring)
        expiring.observe(self.event())
        self.now += 16
        expiring.expire()
        self.assertEqual(expiring.metadata(self.scope)["reason"], "QUEUED_CANDIDATE_EXPIRED")
        self.assertEqual(expiring.metadata(self.scope)["status"], "READY")
        self.assertIsNone(expiring.next_target(self.scope, 1))

    def test_private_immutable_objects_and_fixed_metadata_never_export_identifiers(self):
        self.ready()
        event = self.event()
        ticket = self.ticket()
        for value in (self.message("PRIVATE_MESSAGE"), event, self.cohort(), ticket, ticket.request, ticket.proof):
            rendered = repr(value)
            for private in (self.scope.session_id, self.scope.shop_id, self.scope.operator_id,
                            "buyer-A", "conversation-A", "PRIVATE_MESSAGE", "https://"):
                self.assertNotIn(private, rendered)
        with self.assertRaises(FrozenInstanceError):
            event.history = True
        metadata = self.flow.metadata(self.scope)
        self.assertEqual(set(metadata), {"status", "reason", "queued", "in_flight", "can_send"})
        self.assertFalse(metadata["can_send"])
        self.assertNotIn("official", str(metadata))


if __name__ == "__main__":
    unittest.main()
