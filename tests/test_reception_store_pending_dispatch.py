"""Explicit official-pending admission shares the existing shop queue."""
from dataclasses import replace
import unittest
from tests import test_reception_store_dispatch as fixtures
from core.reception_store_dispatch import (StorePendingCandidate, PENDING_REPLY_CONTRACT,
    PENDING_REPLY_BASELINE_KIND, CDP_DUAL_DELIVERY_CONTRACT, StoreFocusProof, StoreFocusFailure, event_delivery_contract)


class PendingDispatchTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.ReceptionStoreDispatchTests()
        self.fx.setUp()
        self.flow = self.fx.flow
    def candidate(self, name="pending-a", target="A", **changes):
        return replace(StorePendingCandidate(self.fx.scope, 1, self.fx.message(name, target), self.fx.now,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True), **changes)
    def ready(self):
        self.flow.arm(self.fx.scope, 1)
        self.flow.install_baseline(self.fx.cut(delivery_contract=CDP_DUAL_DELIVERY_CONTRACT))
    def proof(self, request, **changes):
        return replace(StoreFocusProof(self.fx.scope, 1, request.event.message, self.fx.now,
            account_verified=True, association_verified=True, page_ready=True, observation_complete=True,
            composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=True, manual=False), **changes)

    def test_pending_uses_separate_contract_and_same_owned_ticket_without_wire_claims(self):
        self.ready()
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
        request = self.flow.next_target(self.fx.scope, 1)
        event = request.event
        self.assertEqual(event_delivery_contract(event), PENDING_REPLY_CONTRACT)
        self.assertIsNone(event.registration_sequence)
        self.assertIsNone(event.history)
        for name in ("realtime_verified", "sdk_delivery_verified", "cdp_delivery_verified",
                     "cdp_binary_delivery_verified", "protocol_buyer_verified", "loaded_id_exclusion_verified"):
            self.assertIs(getattr(event, name), False)
        self.assertEqual(self.flow.observe(event).reason, "PENDING_REPLY_SEPARATE_ADMISSION_REQUIRED")
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(ticket.baseline_kind, PENDING_REPLY_BASELINE_KIND)
        self.flow.handoff(ticket, self.fx.adapter)
        self.assertTrue(self.flow.owns_ticket(ticket))

    def test_native_pending_read_uses_the_remaining_age_of_the_original_signal(self):
        self.flow = self.fx.make_flow(max_event_age=24.0)
        self.flow.douyin_pending_reader_enabled = lambda scope, generation: (scope, generation) == (self.fx.scope, 1)
        self.ready()
        candidate = self.candidate()
        self.assertEqual(self.flow.observe_pending(candidate).status, "QUEUED")
        self.fx.now += 3.0
        request = self.flow.next_target(self.fx.scope, 1)
        self.assertEqual(request.expires_at, candidate.observed_at + 24.0)
        self.fx.now += 16.047
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertIsNotNone(ticket)
        self.assertEqual(self.flow.handoff(ticket, self.fx.adapter).status, "DELEGATED")

    def test_slow_pending_read_still_requires_a_fresh_focus_proof(self):
        self.flow = self.fx.make_flow(max_event_age=120.0)
        self.flow.douyin_pending_reader_enabled = lambda scope, generation: (scope, generation) == (self.fx.scope, 1)
        self.ready()
        self.flow.observe_pending(self.candidate())
        request = self.flow.next_target(self.fx.scope, 1)
        proof = self.proof(request)
        self.fx.now += 16.047
        self.assertIsNone(self.flow.focus_complete(request, proof))
        self.assertFalse(self.flow.owns_focus_request(request))

    def test_all_candidate_proofs_require_exact_true(self):
        for field in ("account_verified", "message_identity_verified", "association_verified", "direction_verified",
                      "generation_verified", "latest_incoming_verified", "pending_reply_verified", "observation_complete"):
            for value in (False, 1, "true", None):
                with self.subTest(field=field, value=value):
                    self.ready()
                    self.assertEqual(self.flow.observe_pending(self.candidate(**{field: value})).reason,
                                     "PENDING_REPLY_UNVERIFIED")

    def test_mixed_wire_and_pending_contracts_are_rejected(self):
        self.ready()
        self.flow.observe_pending(self.candidate())
        event = self.flow.next_target(self.fx.scope, 1).event
        for changes in ({"cdp_delivery_verified": True}, {"sdk_delivery_verified": True},
                        {"registration_sequence": 11}, {"history": False}, {"realtime_verified": True},
                        {"source": "verified_cdp_dual_text_delivery"}):
            self.assertIsNone(event_delivery_contract(replace(event, **changes)))
        self.assertIsNone(event_delivery_contract(replace(self.fx.event(), pending_reply_verified=True)))

    def test_scope_generation_and_read_expiry_never_promote_old_candidate(self):
        for changes in ({"generation": 2}, {"scope": replace(self.fx.scope, shop_id="different")},
                        {"observed_at": self.fx.now - 100}, {"observed_at": self.fx.now + 1}):
            self.fx.setUp(); self.flow = self.fx.flow
            self.ready()
            result = self.flow.observe_pending(self.candidate(**changes))
            self.assertNotEqual(result.status, "QUEUED")
            if "observed_at" in changes:
                self.assertEqual(self.flow.metadata(self.fx.scope)["status"], "READY")

    def test_pending_never_replaces_a_new_live_target_already_queued(self):
        self.fx.ready()
        self.flow.observe(self.fx.event("live-new"))
        self.assertEqual(self.flow.observe_pending(self.candidate()).reason, "PENDING_TARGET_BUSY")
        request = self.flow.next_target(self.fx.scope, 1)
        self.assertEqual(request.event.message.message_id, "live-new")

    def test_new_official_scan_can_reclaim_realtime_source_after_same_anchor_focus_rejection(self):
        from core.reception_store_dispatch import SDK_DELIVERY_CONTRACT

        self.flow.arm(self.fx.scope, 1)
        self.flow.install_baseline(self.fx.cut(delivery_contract=SDK_DELIVERY_CONTRACT))
        event = self.fx.sdk_event("follow-up")
        self.assertEqual(self.flow.observe(event).status, "QUEUED")
        stale_scan = self.candidate("follow-up")
        request = self.flow.next_target(self.fx.scope, 1)
        self.fx.now += 1
        self.assertIsNone(self.flow.focus_complete(request, self.proof(request, is_unreplied=False)))
        self.assertEqual(self.fx.adapter.received, [])

        for scan in (stale_scan, self.candidate("follow-up")):
            self.assertNotEqual(self.flow.observe_pending(scan).status, "QUEUED")
        self.fx.now += 1
        self.assertEqual(self.flow.observe(replace(event, observed_at=self.fx.now,
            registration_sequence=12)).status, "DUPLICATE")
        current_scan = self.candidate("follow-up")
        self.assertEqual(self.flow.observe_pending(current_scan).status, "QUEUED")
        self.assertEqual(self.flow.observe_pending(current_scan).status, "DUPLICATE")

        request = self.flow.next_target(self.fx.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(ticket.anchor_message, current_scan.message)
        self.assertEqual(self.flow.handoff(ticket, self.fx.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "COMPLETED")
        self.fx.now += 1
        self.assertEqual(self.flow.observe_pending(self.candidate("follow-up")).status, "DUPLICATE")
        self.assertEqual(len(self.fx.adapter.received), 1)

    def test_realtime_focus_drift_does_not_revive_displaced_source(self):
        self.fx.ready()
        self.assertEqual(self.flow.observe(self.fx.event("earlier")).status, "QUEUED")
        request = self.flow.next_target(self.fx.scope, 1)
        self.assertIsNone(self.flow.focus_complete(request,
            self.proof(request, message=self.fx.message("newer"), is_unreplied=False)))
        self.fx.now += 1
        self.assertEqual(self.flow.observe_pending(self.candidate("earlier")).status, "DUPLICATE")
        self.assertEqual(self.flow.observe_pending(self.candidate("newer")).status, "QUEUED")
        self.assertEqual(self.fx.adapter.received, [])

    def test_same_message_live_and_pending_are_deduplicated(self):
        self.fx.ready()
        event = self.fx.event("same-id")
        self.flow.observe(event)
        self.assertEqual(self.flow.observe_pending(self.candidate("same-id")).status, "DUPLICATE")
        self.assertEqual(self.flow.metadata(self.fx.scope)["queued"], 1)

    def test_only_in_memory_baseline_may_be_promoted_to_pending(self):
        self.fx.ready(messages=(self.fx.message("pending-a"),))
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "DUPLICATE")

    def test_changed_pending_target_skips_only_candidate_and_keeps_next_buyer(self):
        """2026-11-25 权威语义分流（官方待回复快照候选）：is_unreplied=False
        （平台自动回复在尾部，不构成人工回复）→ official_override 放行；
        at_latest=False（滚动拉取失败/页面异常）仍拒绝；message_drift 放行
        （以实时快照为准，锚点刷新）。"""
        for changes, expect_ticket, expect_anchor in (
                ({"at_latest": False}, False, None),
                ({"is_unreplied": False}, True, "pending-a"),
                ({"message": self.fx.message("newer-a")}, True, "newer-a"),
                # 2026-11-26 真机实锤（服务态度预警 2/3 小时不消失）：漂移+
                # 商家尾（B≠A 且 is_unreplied=False，平台自动回复）→ 官方
                # 预警权威，放行发送并刷新锚点为 B（与 official_override 同
                # 语义）；at_latest=False 页面异常才退役。
                ({"message": self.fx.message("newer-a"), "is_unreplied": False}, True, "newer-a"),
                ({"message": self.fx.message("newer-a"), "at_latest": False}, False, None)):
            with self.subTest(changes=changes, expect_ticket=expect_ticket):
                self.fx.setUp(); self.flow = self.fx.flow
                self.ready()
                self.flow.observe_pending(self.candidate())
                self.flow.observe_pending(self.candidate("pending-b", "B"))
                request = self.flow.next_target(self.fx.scope, 1)
                ticket = self.flow.focus_complete(request, self.proof(request, **changes))
                self.assertEqual(self.flow.metadata(self.fx.scope)["status"], "READY")
                if expect_ticket:
                    # 放行：锚点保持候选（official_override）或刷新为实时
                    # 快照（anchor_refresh）；active 被 ticket 占用（handoff
                    # 消费），B 在 A 完成前不被选中。
                    self.assertIsNotNone(ticket)
                    self.assertEqual(ticket.anchor_message.message_id, expect_anchor)
                    self.assertIsNone(self.flow.next_target(self.fx.scope, 1))
                else:
                    self.assertIsNone(ticket)
                    # 拒绝后下一买家不受影响（既有契约保持）。
                    self.assertEqual(self.flow.next_target(self.fx.scope, 1).event.message.message_id,
                                     "pending-b")

    def test_focus_candidate_anchor_refresh_uses_live_snapshot(self):
        """2026-11-25 授权语义回归（真机铁证修复的两轮演进）：
        第一轮——聚焦失败撤回曾记 SUPERSEDED（白名单外），扫描器重新提交
        永远 MESSAGE_ALREADY_OBSERVED（积压候选在聚焦退避与 15s 过期窗口
        的夹击下永久卡死）。
        第二轮（用户授权）——「点开会话后拉到的实时聊天记录才是回复依据」：
        message_drift 且页面确认未回复+最新时直接放行，ticket 锚点刷新为
        实时快照消息（发送/生成层以 anchor_message 校验），不再走撤回-
        重新准入循环。"""
        self.ready()
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
        request = self.flow.next_target(self.fx.scope, 1)
        # 锚点漂移：页面最后买家消息与扫描候选不一致（真机 message_drift）。
        ticket = self.flow.focus_complete(request, self.proof(request, message=self.fx.message("newer-a")))
        self.assertIsNotNone(ticket)
        self.assertEqual(ticket.anchor_message.message_id, "newer-a")
        self.assertEqual(self.flow.metadata(self.fx.scope)["status"], "READY")
        # 下一买家入队不受影响（A 的 ticket 占用 active，B 排队等待）。
        self.assertEqual(self.flow.observe_pending(self.candidate("pending-b", "B")).status, "QUEUED")
        self.assertIsNone(self.flow.next_target(self.fx.scope, 1))

    def test_identity_and_manual_failures_still_stop_pending_shop(self):
        for changes in ({"account_verified": False}, {"composer_empty": False}, {"manual": True},
                        {"scope": replace(self.fx.scope, shop_id="different")}):
            self.fx.setUp(); self.flow = self.fx.flow
            self.ready(); self.flow.observe_pending(self.candidate())
            request = self.flow.next_target(self.fx.scope, 1)
            self.assertIsNone(self.flow.focus_complete(request, self.proof(request, **changes)))
            self.assertEqual(self.flow.metadata(self.fx.scope)["status"], "PAUSED")

    def test_expired_queued_pending_proof_drops_without_stopping_other_store_work(self):
        for path in ("next", "expire"):
            self.fx.setUp(); self.flow = self.fx.flow
            self.ready(); self.flow.observe_pending(self.candidate())
            self.fx.now += 16
            if path == "next":
                self.assertIsNone(self.flow.next_target(self.fx.scope, 1))
            else:
                self.flow.expire()
            self.assertEqual(self.flow.metadata(self.fx.scope)["status"], "READY")
            self.assertEqual(self.flow.metadata(self.fx.scope)["queued"], 0)
    def test_baseline_promotion_reuses_its_record_slot_at_capacity(self):
        self.flow = self.fx.make_flow(max_records=1)
        self.fx.ready(flow=self.flow, messages=(self.fx.message("pending-a"),))
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")

    def test_fresh_official_read_may_replace_an_expired_unhanded_pending_proof(self):
        self.ready()
        old = self.candidate()
        self.flow.observe_pending(old)
        self.fx.now += 16
        self.flow.expire()
        self.assertNotEqual(self.flow.observe_pending(old).status, "QUEUED")
        self.fx.now += 0.001  # A new read must begin strictly after expiry.
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "DUPLICATE")

    def test_focus_timeout_requires_new_pending_read_and_never_revives_old_request(self):
        for path in ("callback", "expire"):
            with self.subTest(path=path):
                self.fx.setUp(); self.flow = self.fx.flow
                self.ready()
                old = self.candidate()
                self.flow.observe_pending(old)
                first = self.flow.next_target(self.fx.scope, 1)
                self.fx.now = first.expires_at
                if path == "callback":
                    self.flow.focus_complete(first, StoreFocusFailure(first, "DEADLINE_EXPIRED"))
                else:
                    self.flow.expire()
                self.assertEqual(self.flow.metadata(self.fx.scope)["status"], "READY")
                self.assertEqual(self.flow.metadata(self.fx.scope)["queued"], 0)
                # Old evidence cannot revive the expired attempt, even when it
                # is still younger than the general event-age limit.
                self.assertNotEqual(self.flow.observe_pending(old).status, "QUEUED")
                self.fx.now += 0.001  # Equal timestamps do not prove ordering.
                self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
                second = self.flow.next_target(self.fx.scope, 1)
                self.assertIsNone(self.flow.focus_complete(first, self.proof(first)))
                self.assertTrue(self.flow.owns_focus_request(second))
                self.assertIsNotNone(self.flow.focus_complete(second, self.proof(second)))
                self.assertEqual(self.fx.adapter.received, [])

    def test_realtime_timeout_cannot_be_reclassified_as_pending_retry(self):
        self.fx.ready()
        self.flow.observe(self.fx.event("pending-a"))
        request = self.flow.next_target(self.fx.scope, 1)
        self.fx.now = request.expires_at
        self.flow.expire()
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "DUPLICATE")
        self.assertEqual(self.fx.adapter.received, [])

    def test_unrenderable_pending_message_has_bounded_focus_attempts_and_keeps_new_work(self):
        self.ready()
        for _ in range(3):
            self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
            request = self.flow.next_target(self.fx.scope, 1)
            self.fx.now = request.expires_at
            self.flow.expire()
            self.fx.now += 0.001
        blocked = self.flow.observe_pending(self.candidate())
        self.assertEqual((blocked.status, blocked.reason), ("SKIPPED", "PENDING_FOCUS_RETRY_EXHAUSTED"))
        self.assertEqual(self.flow.metadata(self.fx.scope)["status"], "READY")
        self.assertEqual(self.flow.observe_pending(self.candidate("new-message")).status, "QUEUED")
        self.assertEqual(self.flow.observe_pending(self.candidate("other-buyer", "B")).status, "QUEUED")
        self.assertEqual(self.fx.adapter.received, [])

    def test_focus_exhaustion_is_a_long_backoff_not_a_permanent_death(self):
        """2026-11-11 实测：买家在输入框留有人工草稿时聚焦连续失败，3 次判死
        把消息永久封在调度器外数小时（扫描器一直看到未回但永远 DUPLICATE）。
        判死必须退化为 5 分钟长退避：期内 SKIPPED，到期后更新的官方读取
        重新准入并开新一轮有界预算。"""
        self.ready()
        for _ in range(3):
            self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
            request = self.flow.next_target(self.fx.scope, 1)
            self.fx.now = request.expires_at
            self.flow.expire()
            self.fx.now += 0.001
        # 退避期内维持 SKIPPED。
        blocked = self.flow.observe_pending(self.candidate())
        self.assertEqual((blocked.status, blocked.reason), ("SKIPPED", "PENDING_FOCUS_RETRY_EXHAUSTED"))
        # 长退避（300s）到期后重新准入，预算重置：下一次失败回到
        # PENDING_PROOF_EXPIRED 而非立刻再判死。
        self.fx.now += 300.0
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
        request = self.flow.next_target(self.fx.scope, 1)
        self.fx.now = request.expires_at
        self.flow.expire()
        self.fx.now += 0.001
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")
        request = self.flow.next_target(self.fx.scope, 1)
        self.fx.now = request.expires_at
        self.flow.expire()
        self.fx.now += 0.001
        self.assertEqual(self.flow.observe_pending(self.candidate()).status, "QUEUED")


if __name__ == "__main__":
    unittest.main()
