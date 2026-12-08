# -*- coding: utf-8 -*-
"""强制回复闭环：dispatch 终止分支 ↔ 义务账本集成测试（纯核心，无 Qt）。"""

import sqlite3
import tempfile
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.reception_auto_reply import _Ledger, _message_key
from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import (StoreCohort, StoreDispatchScheduler,
    StoreFocusAnswer, StoreFocusFailure, StoreFocusProof, StoreInboundEvent, StoreMessageRef, StorePendingCandidate,
    PDD_NATIVE_DELIVERY_CONTRACT, PDD_NATIVE_EVENT_SOURCE,
    PDD_CONSULTATION_REVIEW_KIND, PDD_CONSULTATION_REVIEW_REASON,
    PDD_ORDER_CONFIRMATION_REVIEW_KIND, PDD_ORDER_CONFIRMATION_REVIEW_REASON,
    PDD_SILENT_RECOMMENDATION_REVIEW_KIND, PDD_SILENT_RECOMMENDATION_REVIEW_REASON, WAITING_BUYER_RECEIPT)
from core.reception_reply_obligation import (
    OBLIGATION_STATUS_COMPLETED, OBLIGATION_STATUS_IN_FLIGHT,
    OBLIGATION_STATUS_NEEDS_HUMAN, OBLIGATION_STATUS_OPEN, OBLIGATION_STATUS_RETIRED,
    OfficialPendingSignal, ReplyObligationLedger, obligation_store_key)


class FakeAdapter:
    def __init__(self):
        self.received, self.cancelled = [], []
        self.production_controller = Mock()

    def submit_target(self, ticket):
        self.received.append(ticket)
        self.production_controller.accept_verified_target(ticket)
        return True

    def cancel_scope(self, scope):
        self.cancelled.append(scope)
        self.production_controller.set_enabled(scope.session_id, False)


class DispatchObligationTests(unittest.TestCase):
    """官方待回复事件在任何未完成分支都必须在持久账本留痕（REPLAN 权威）。"""

    def setUp(self):
        self.now = 1000.0
        self._tmp = tempfile.TemporaryDirectory()
        self.ledger = ReplyObligationLedger(Path(self._tmp.name) / "obligations.sqlite3")
        self.scope = OwnedIngressScope(session_id=str(uuid.uuid4()), shop_id="official-shop",
            operator_id="official-operator", document_epoch="document-a", connection_epoch="connection-a",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace", session_exists=True,
            identity_verified=True, owned_page=True)
        self.flow = StoreDispatchScheduler(clock=lambda: self.now, obligation_ledger=self.ledger)
        self.adapter = FakeAdapter()
        self.ready()

    def tearDown(self):
        self._tmp.cleanup()

    def ready(self, flow=None):
        flow = flow or self.flow
        self.assertEqual(flow.arm(self.scope, 1).status, "BASELINE_PENDING")
        cohort = StoreCohort(self.scope, 1, self.now,
            (StoreMessageRef("buyer-A", "conversation-A", "old-a"),), source="verified_store_cohort",
            complete=True, message_identity_verified=True, association_verified=True,
            generation_verified=True)
        self.assertEqual(flow.install_baseline(cohort).status, "READY")

    def official(self, name="new-a", **changes):
        event = StoreInboundEvent(self.scope, 1, StoreMessageRef("buyer-A", "conversation-A", name),
            self.now, source="verified_realtime_event", realtime_verified=True,
            message_identity_verified=True, association_verified=True, direction_verified=True,
            generation_verified=True, direction="buyer", history=False,
            automated_source=False, suppressed=False)
        return replace(event, kind="official_unreply_panel", **changes)

    def pending_card(self, name="new-a", kind="reply"):
        return StorePendingCandidate(self.scope, 1, StoreMessageRef("buyer-A", "conversation-A", name),
            self.now, source="verified_official_pending_snapshot", account_verified=True,
            message_identity_verified=True, association_verified=True, direction_verified=True,
            generation_verified=True, latest_incoming_verified=True, pending_reply_verified=True,
            observation_complete=True, kind=kind)

    def proof(self, request, **changes):
        proof = StoreFocusProof(request.event.scope, request.event.generation,
            request.event.message, self.now, account_verified=True, association_verified=True,
            page_ready=True, observation_complete=True, composer_empty=True,
            attachments_present=False, at_latest=True, is_unreplied=True, manual=False)
        return replace(proof, **changes)

    def obligations(self):
        return {row.conversation_key: row
                for row in self.ledger.by_status(OBLIGATION_STATUS_OPEN, limit=16)}

    # ------------------------------------------------------------------

    def test_exact_sender_history_recovery_still_requires_both_durable_checks(self):
        candidate = self.pending_card(kind="")
        initial = OfficialPendingSignal("douyin", self.scope.shop_id,
            candidate.message.conversation_id, "session_unread", time.time() - 400, candidate.message.message_id)
        key = self.ledger.upsert_signal(initial)
        for offset in range(6):
            self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                detail="target_buyer_unverified", now=initial.observed_at + offset, message_key=initial.message_key)
        self.assertEqual(self.flow.sender_history_review_anchors(self.scope, 1),
                         ((candidate.message.conversation_id, candidate.message.message_id),))
        positive = replace(candidate, verified_sender_history=True)
        self.assertEqual(self.flow.observe_pending(positive).reason, "OBLIGATION_NEEDS_HUMAN")
        self.flow.bind_dispatch_status_lookup(lambda key: "SENT_UNVERIFIED")
        self.flow.bind_buyer_delivery_hold_lookup(lambda *scope: False)
        self.assertEqual(self.flow.observe_pending(positive).reason, "OBLIGATION_NEEDS_HUMAN")
        self.flow.bind_dispatch_status_lookup(lambda key: None)
        self.flow.bind_buyer_delivery_hold_lookup(lambda *scope: True)
        self.assertEqual(self.flow.observe_pending(positive).reason, "OBLIGATION_NEEDS_HUMAN")
        self.flow.bind_buyer_delivery_hold_lookup(lambda *scope: False)
        self.assertEqual(self.flow.observe_pending(candidate).reason, "OBLIGATION_NEEDS_HUMAN")
        self.assertEqual(self.flow.observe_pending(positive).status, "QUEUED")
        self.assertEqual(self.flow.observe_pending(positive).status, "DUPLICATE")
        request = self.flow.next_target(self.scope, 1)
        self.assertEqual(request.event.message, candidate.message)
        self.assertEqual(self.adapter.received, [])

    def test_skipped_official_pending_leaves_open_obligation(self):
        self.assertEqual(self.flow.observe_pending(self.pending_card()).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "SKIPPED")
        rows = self.obligations()
        self.assertIn("conversation-A", rows)
        row = rows["conversation-A"]
        self.assertEqual(row.signal_type, "session_unread")
        self.assertEqual(row.status, OBLIGATION_STATUS_OPEN)

    def test_skipped_terminal_records_skipped_not_failed(self):
        """SKIPPED 是环境性跳过：账本记 skipped，不计入「连续 failed 转人工」。"""
        self.assertEqual(self.flow.observe_pending(self.pending_card()).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "SKIPPED")
        row = self.obligations()["conversation-A"]
        self.assertEqual(row.status, OBLIGATION_STATUS_OPEN)
        attempts = self.ledger.recent_attempts(row.obligation_key, limit=4)
        self.assertEqual(attempts[0]["result"], "skipped")
        self.assertEqual(attempts[0]["detail"], "SKIPPED")

    def test_stale_needs_human_auto_reopens_after_cooldown(self):
        """连续 failed 转 needs_human 后，冷却期到点自动重开，不再永久积压。"""
        now = time.time()
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, "conv-stale",
            "session_unread", now - 4000, "msg-stale")
        key = self.ledger.upsert_signal(signal)
        for offset in range(6):
            self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                detail="focus_deadline_failed", now=now - 2000 + offset, message_key=signal.message_key))
        self.assertEqual(self.ledger.get(key).status, "needs_human")
        self.assertEqual(self.ledger.get(key).last_result, "failed")
        # 无证据对账（无 dispatch_key），仅靠冷却期自动恢复
        self.flow.reconcile_obligations(lambda key: None)
        self.assertEqual(self.ledger.get(key).status, "open")
        self.assertIsNone(self.ledger.get(key).retry_after)

    def test_manual_review_needs_human_is_not_auto_reopened(self):
        """人工复核(reason 非 failed)的 needs_human 不自动重开，保留人工裁决。"""
        now = time.time()
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, "conv-manual",
            "session_unread", now - 4000, "msg-manual")
        key = self.ledger.upsert_signal(signal)
        self.assertTrue(self.ledger.needs_human(key, reason="manual_review", now=now,
            message_key=signal.message_key))
        self.flow.reconcile_obligations(lambda key: None)
        self.assertEqual(self.ledger.get(key).status, "needs_human")

    def test_verified_not_sent_needs_human_is_auto_reopened(self):
        """核实未发送(verified_not_sent)但预算耗尽的 needs_human 也自动重开。"""
        now = time.time()
        signal = OfficialPendingSignal("pinduoduo", self.scope.shop_id, "conv-vns",
            "official_unreply_panel", now - 4000, "msg-vns")
        key = self.ledger.upsert_signal(signal)
        # 直接构造「核实未发送 + 预算耗尽」的 needs_human（无在途发送 dispatch_key=''）
        with self.ledger._connect() as conn:
            conn.execute("UPDATE reply_obligations_v1 SET status='needs_human',"
                " last_result='verified_not_sent', attempts=6, last_attempt_at=?, dispatch_key=''"
                " WHERE obligation_key=?", (now - 4000, key))
        self.assertEqual(self.ledger.get(key).status, "needs_human")
        self.assertEqual(self.ledger.get(key).last_result, "verified_not_sent")
        self.flow.reconcile_obligations(lambda key: None)
        self.assertEqual(self.ledger.get(key).status, "open")

    def test_stale_session_unread_without_platform_proof_remains_open(self):
        """Age alone does not establish closure or successful reply."""
        now = time.time()
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, "conv-gone",
            "session_unread", now - self.flow.session_unread_retire_ttl - 3600, "msg-gone")
        key = self.ledger.upsert_signal(signal)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_OPEN)
        self.flow.reconcile_obligations(lambda key: None)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_OPEN)
        self.assertEqual(self.ledger.get(key).last_result, "")

    def test_age_only_retire_reason_is_rejected(self):
        now = time.time()
        key = self.ledger.upsert_signal(OfficialPendingSignal("douyin", self.scope.shop_id,
            "old-still-pending", "session_unread", now - 90000, "buyer-source"))
        with self.assertRaisesRegex(ValueError, "requires_platform_evidence"):
            self.ledger.retire(key, reason="stale_session_unread", now=now)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_OPEN)

    def test_legacy_age_retirement_is_restored_as_review_once_without_send_permission(self):
        now = time.time()
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, "old-review",
            "session_unread", now - 90000, "original-source")
        key = self.ledger.upsert_signal(signal)
        self.ledger.mark_attempt(key, channel="store_dispatch", result="failed",
            detail="focus_deadline_failed", now=now - 88000, message_key=signal.message_key)
        with self.ledger._connect() as connection:
            connection.execute("UPDATE reply_obligations_v1 SET status='retired',"
                " last_result='stale_session_unread' WHERE obligation_key=?", (key,))
        before = self.ledger.get(key)
        original_attempts = self.ledger.recent_attempts(key)
        self.flow.reconcile_obligations(lambda key: None)
        restored = self.ledger.get(key)
        self.assertEqual((restored.status, restored.last_result),
            (OBLIGATION_STATUS_NEEDS_HUMAN, "age_retirement_unverified"))
        for field in ("message_key", "attempts", "last_attempt_at", "last_signal_at", "dispatch_key"):
            self.assertEqual(getattr(restored, field), getattr(before, field))
        attempts = self.ledger.recent_attempts(key)
        self.assertEqual(attempts[1:], original_attempts)
        self.assertEqual(attempts[0]["channel"], "ledger_recovery")
        self.assertEqual(attempts[0]["result"], "review_required")
        self.flow.reconcile_obligations(lambda key: None)
        self.assertEqual(self.ledger.recent_attempts(key), attempts)
        self.assertEqual(self.ledger.due(now=now, open_only=True), [])
        self.adapter.production_controller.accept_verified_target.assert_not_called()

    def test_age_recovery_leaves_other_evidence_platforms_and_unknown_sends_untouched(self):
        now = time.time()
        for index, variant in enumerate(("closed", "other_platform", "dispatch", "fresh_future")):
            with self.subTest(variant=variant):
                platform = "pinduoduo" if variant == "other_platform" else "douyin"
                signal_type = "official_unreply_panel" if platform == "pinduoduo" else "session_unread"
                at = now + 60 if variant == "fresh_future" else now - 90000
                key = self.ledger.upsert_signal(OfficialPendingSignal(platform, self.scope.shop_id,
                    "exclude-" + str(index), signal_type, at, "source-" + str(index)))
                reason = "platform_conversation_closed" if variant == "closed" else "stale_session_unread"
                dispatch = "d" * 64 if variant == "dispatch" else ""
                with self.ledger._connect() as connection:
                    connection.execute("UPDATE reply_obligations_v1 SET status='retired',"
                        " last_result=?,dispatch_key=? WHERE obligation_key=?", (reason, dispatch, key))
                before = self.ledger.get(key)
                self.assertEqual(self.ledger.recover_age_retirements(now=now), 0)
                self.assertEqual(self.ledger.get(key), before)
                self.assertEqual(self.ledger.recent_attempts(key), [])

    def test_aged_manual_review_does_not_disappear(self):
        now = time.time()
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, "aged-manual",
            "session_unread", now - 90000, "source-manual")
        key = self.ledger.upsert_signal(signal)
        self.ledger.needs_human(key, reason="manual_review", now=now)
        self.flow.reconcile_obligations(lambda key: None)
        row = self.ledger.get(key)
        self.assertEqual((row.status, row.last_result), (OBLIGATION_STATUS_NEEDS_HUMAN, "manual_review"))

    def test_fresh_session_unread_obligation_is_not_retired(self):
        """刚收到信号的 session_unread 不退役（仍在平台待回复窗口内）。"""
        now = time.time()
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, "conv-fresh",
            "session_unread", now - 10, "msg-fresh")
        key = self.ledger.upsert_signal(signal)
        self.flow.reconcile_obligations(lambda key: None)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_OPEN)

    def test_inflight_session_unread_is_not_retired(self):
        """带 dispatch_key 的待确认发送不退役（防误杀在途发送）。"""
        now = time.time()
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, "conv-inflight",
            "session_unread", now - self.flow.session_unread_retire_ttl - 3600, "msg-inflight")
        key = self.ledger.upsert_signal(signal)
        dispatch_key = "d" * 64
        self.assertTrue(self.ledger.mark_attempt(key, result="sent_unverified",
            channel="store_dispatch", now=signal.observed_at + 10,
            message_key=signal.message_key, dispatch_key=dispatch_key))
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_IN_FLIGHT)
        self.flow.reconcile_obligations(lambda key: None)
        # 停滞 in_flight 会被升级为 needs_human（delivery_unverified），但绝不退役：
        # dispatch_key 仍在，待确认发送受保护，stale_session_unread 跳过它。
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_NEEDS_HUMAN)
        self.assertEqual(self.ledger.get(key).dispatch_key, dispatch_key)

    def test_douyin_waits_for_prior_buyer_receipt_before_focus_and_then_requeues(self):
        held = Mock(return_value=True)
        self.flow.bind_buyer_delivery_hold_lookup(held)
        pending = self.pending_card()
        outcome = self.flow.observe_pending(pending)
        self.assertEqual((outcome.status, outcome.reason), ("SKIPPED", "OBLIGATION_AWAITING_BUYER_RECEIPT"))
        held.assert_called_once_with("douyin", self.scope.shop_id, "buyer-A", "conversation-A")
        self.assertIsNone(self.flow.next_target(self.scope, 1))
        row = self.obligations()["conversation-A"]
        self.assertEqual((row.message_key, row.attempts), (pending.message.message_id, 0))

        self.now += 1
        held.return_value = False
        outcome = self.flow.observe_pending(self.pending_card())
        self.assertEqual(outcome.status, "QUEUED")
        self.assertEqual(self.flow.next_target(self.scope, 1).event.message, pending.message)

    def test_late_buyer_hold_releases_the_shop_and_keeps_the_exact_obligation_open(self):
        held = Mock(return_value=False)
        self.flow.bind_buyer_delivery_hold_lookup(held)
        self.assertEqual(self.flow.observe_pending(self.pending_card(kind="")).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        held.return_value = True
        self.now += 10
        result = self.flow.complete(ticket, WAITING_BUYER_RECEIPT)
        self.assertEqual(result.status, "READY")
        self.assertFalse(result.in_flight)
        [row] = self.ledger.by_status("open", limit=8)
        self.assertEqual((row.attempts, row.dispatch_key), (0, ""))
        candidate = self.pending_card(kind="")
        self.assertEqual(self.flow.observe_pending(candidate).reason, "OBLIGATION_AWAITING_BUYER_RECEIPT")
        held.return_value = False
        self.assertEqual(self.flow.observe_pending(candidate).reason, "PENDING_PROOF_EXPIRED")
        self.now += 1
        self.assertEqual(self.flow.observe(replace(self.official(), kind="reply")).status, "DUPLICATE")
        candidate = self.pending_card(kind="")
        self.assertEqual(self.flow.observe_pending(candidate).status, "QUEUED")
        self.assertEqual(self.flow.observe_pending(candidate).status, "DUPLICATE")

    def test_unavailable_buyer_receipt_lookup_leaves_official_obligation_open(self):
        self.flow.bind_buyer_delivery_hold_lookup(Mock(side_effect=OSError("unreadable")))
        outcome = self.flow.observe_pending(self.pending_card())
        self.assertEqual((outcome.status, outcome.reason), ("SKIPPED", "OBLIGATION_LEDGER_UNAVAILABLE"))
        self.assertEqual(self.obligations()["conversation-A"].attempts, 0)
        self.assertIsNone(self.flow.next_target(self.scope, 1))

    def pdd_panel(self, *, shop="shop-pdd", buyer="buyer-a"):
        scope = replace(self.scope, platform="pinduoduo", shop_id=shop,
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.assertEqual(self.flow.arm(scope, 1).status, "BASELINE_PENDING")
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
                         generation_verified=True, baseline_kind="nonreplaying_registration_cut",
                         registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        return StoreInboundEvent(scope, 1, StoreMessageRef(buyer, buyer, "new-source"), self.now,
            source=PDD_NATIVE_EVENT_SOURCE, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, direction="buyer", registration_sequence=1,
            delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT, protocol_buyer_verified=True,
            loaded_id_exclusion_verified=True, kind="official_unreply_panel")

    def test_pdd_backlog_capacity_preserves_live_slot_and_retries_official_signal(self):
        self.flow = StoreDispatchScheduler(clock=lambda: self.now, max_queue=2, obligation_ledger=self.ledger)
        first = self.pdd_panel()
        backlog = replace(first, message=StoreMessageRef("buyer-b", "buyer-b", "backlog"),
                          registration_sequence=2)
        live = replace(first, message=StoreMessageRef("buyer-c", "buyer-c", "live"),
                       registration_sequence=3, kind="")
        self.assertEqual(self.flow.observe(first).status, "QUEUED")
        outcome = self.flow.observe(backlog)
        self.assertEqual((outcome.status, outcome.reason, outcome.queued), ("SKIPPED", "PENDING_QUEUE_BUSY", 1))
        self.assertEqual(self.flow.observe(live).status, "QUEUED")
        self.assertEqual(self.flow.metadata(first.scope)["status"], "READY")

        waiting = self.obligations()["buyer-b"]
        self.assertEqual((waiting.message_key, waiting.attempts, waiting.dispatch_key), ("backlog", 0, ""))
        for event in (first, live):
            request = self.flow.next_target(first.scope, 1)
            self.assertEqual(request.event, event)
            ticket = self.flow.focus_complete(request, self.proof(request))
            self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
            self.flow.complete(ticket, "ANSWER_PRESENT")
        self.now += 120.0
        refreshed = replace(backlog, registration_sequence=4, observed_at=self.now)
        self.assertEqual(self.flow.observe(refreshed).status, "QUEUED")
        self.assertEqual(self.flow.observe(refreshed).status, "DUPLICATE")
        self.assertEqual(self.flow.next_target(first.scope, 1).event, refreshed)

    def test_pdd_panel_answer_settles_only_an_unclaimed_exact_source(self):
        for claimed in (False, True):
            with self.subTest(claimed=claimed):
                event = self.pdd_panel(shop=f"pdd-answer-{claimed}", buyer="217")
                event = replace(event, message=StoreMessageRef("217", "217", "420"))
                self.flow.bind_dispatch_status_lookup(lambda key: None)
                self.flow.bind_buyer_delivery_hold_lookup(lambda *args, **kwargs: False)
                self.assertEqual(self.flow.observe(event).status, "QUEUED")
                request = self.flow.next_target(event.scope, 1)
                row = self.obligations()["217"]
                if claimed:
                    self.flow.bind_dispatch_status_lookup(lambda key: "SENT_UNVERIFIED")
                self.assertIsNone(self.flow.focus_complete(request, StoreFocusAnswer(request, "421", self.now)))
                final = self.ledger.get(row.obligation_key)
                self.assertEqual(final.status, "open" if claimed else "completed")
                self.assertEqual(final.last_result, "" if claimed else "answer_present")
                self.assertEqual(final.attempts, 0)
                self.assertEqual(self.adapter.received, [])
                self.assertFalse(self.flow.metadata(event.scope)["in_flight"])

    def test_pdd_old_receipt_holds_only_its_buyer_and_resumes_after_platform_proof(self):
        from tests.test_reception_receipts import ReceiptStoreTests
        fixture = ReceiptStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        deliveries, receipt = fixture.submitted_with_guard()
        context = receipt.context
        fixture.now += 181
        isolation = fixture.reconcile_idle(receipt, fixture.rows(context)[1:])
        self.assertEqual(isolation.status, "ISOLATED")
        self.assertFalse(deliveries.store_guarded("pinduoduo", context.shop_id))
        self.flow.bind_buyer_delivery_hold_lookup(deliveries.buyer_delivery_held)
        panel = self.pdd_panel(shop=context.shop_id, buyer=context.customer_id)

        self.assertEqual(self.flow.observe(panel).reason, "OBLIGATION_AWAITING_BUYER_RECEIPT")
        row = self.obligations()[context.customer_id]
        self.assertEqual((row.message_key, row.attempts, row.dispatch_key), ("new-source", 0, ""))
        other = replace(panel, message=StoreMessageRef("other-buyer", "other-buyer", "other-source"),
                        registration_sequence=2)
        self.assertEqual(self.flow.observe(other).status, "QUEUED")
        request = self.flow.next_target(panel.scope, 1)
        self.assertEqual(request.event.message, other.message)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "ANSWER_PRESENT")

        self.assertEqual(fixture.status(context), "SENT_UNVERIFIED")
        self.assertEqual(fixture.confirm(receipt).status, "CONFIRMED")
        self.now += 1
        fresh = replace(panel, observed_at=self.now, registration_sequence=3)
        self.assertEqual(self.flow.observe(fresh).status, "QUEUED")
        self.assertEqual(self.flow.observe(fresh).status, "DUPLICATE")
        self.assertEqual(self.flow.next_target(panel.scope, 1).event.message, panel.message)

    def test_pdd_late_buyer_hold_retries_only_a_strictly_new_official_panel_read(self):
        panel = self.pdd_panel()
        live = replace(panel, kind="")
        held = Mock(return_value=False)
        self.flow.bind_buyer_delivery_hold_lookup(held)
        self.assertEqual(self.flow.observe(live).status, "QUEUED")
        request = self.flow.next_target(panel.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.now += 3
        held.return_value = True
        result = self.flow.complete(ticket, WAITING_BUYER_RECEIPT)
        self.assertEqual((result.status, result.in_flight), ("READY", False))
        old_panel = replace(panel, observed_at=self.now, registration_sequence=2)
        self.assertEqual(self.flow.observe(old_panel).reason, "OBLIGATION_AWAITING_BUYER_RECEIPT")
        self.assertEqual(self.obligations()[panel.message.buyer_id].attempts, 0)
        held.return_value = False
        self.assertEqual(self.flow.observe(old_panel).reason, "PENDING_PROOF_EXPIRED")
        self.now += 1
        replay = replace(old_panel, kind="", observed_at=self.now, registration_sequence=3)
        self.assertEqual(self.flow.observe(replay).status, "DUPLICATE")
        fresh = replace(panel, observed_at=self.now, registration_sequence=4)
        self.assertEqual(self.flow.observe(fresh).status, "QUEUED")
        self.assertEqual(self.flow.observe(fresh).status, "DUPLICATE")
        self.assertEqual(self.flow.next_target(panel.scope, 1).event.message, panel.message)

    def test_pdd_later_exchange_boundary_applies_to_official_pending_source(self):
        from tests.test_reception_receipts import ReceiptStoreTests
        fixture = ReceiptStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with patch.object(fixture, "context", return_value=fixture.context(source="900")):
            deliveries, receipt = fixture.submitted_with_guard()
        context = receipt.context
        answer, source = fixture.rows(context, "902")
        start = int(receipt.submitted_at)
        source["ts"] = start - 1
        later = {**source, "msg_id": "901", "content": "later question", "ts": start + 10, "is_aut": 0}
        answer.update(content="later merchant answer", ts=start + 11, pre_msg_id="901")
        fixture.now += 181
        self.assertEqual(fixture.reconcile_idle(receipt, [source]).status, "ISOLATED")
        self.assertEqual(fixture.reconcile_idle(receipt, [answer, later, source]).status, "BOUNDED")
        self.flow.bind_buyer_delivery_hold_lookup(deliveries.buyer_delivery_held)
        panel = self.pdd_panel(shop=context.shop_id, buyer=context.customer_id)
        older = replace(panel, message=replace(panel.message, message_id="901"))
        self.assertEqual(self.flow.observe(older).reason, "OBLIGATION_AWAITING_BUYER_RECEIPT")

        self.now += 1
        fresh = replace(panel, message=replace(panel.message, message_id="903"),
                        observed_at=self.now, registration_sequence=2)
        self.assertEqual(self.flow.observe(fresh).status, "QUEUED")
        self.assertEqual(self.flow.next_target(panel.scope, 1).event.message, fresh.message)
        self.assertEqual(fixture.status(context), "SENT_UNVERIFIED")

    def test_separate_pdd_pending_after_a_proved_exchange_keeps_the_old_dispatch(self):
        from tests.test_reception_receipts import ReceiptStoreTests
        fixture = ReceiptStoreTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with patch.object(fixture, "context", return_value=fixture.context(source="900")):
            deliveries, receipt = fixture.submitted_with_guard()
        ctx = receipt.context
        self.scope = replace(self.scope, operator_id=ctx.operator_id)
        panel = self.pdd_panel(shop=ctx.shop_id, buyer=ctx.customer_id)
        old = OfficialPendingSignal("pinduoduo", ctx.shop_id, ctx.conversation_id, "official_unreply_panel",
                                    time.time() - 2000, ctx.source_message_id)
        old_key = self.ledger.upsert_signal(old)
        self.ledger.mark_attempt(old_key, result="sent_unverified", dispatch_key=ctx.message_key,
                                 message_key=ctx.source_message_id, now=old.observed_at)
        self.flow.bind_buyer_delivery_hold_lookup(deliveries.buyer_delivery_held)
        self.flow.bind_dispatch_status_lookup(deliveries.status)
        self.flow.bind_later_source_lookup(deliveries.verified_later_buyer_source)
        fresh = replace(panel, message=replace(panel.message, message_id="903"))
        self.assertEqual(self.flow.observe(fresh).reason, "OBLIGATION_AWAITING_CONFIRMATION")
        answer, source = fixture.rows(ctx, "902")
        start = int(receipt.submitted_at)
        source["ts"] = start - 1
        later = {**source, "msg_id": "901", "content": "later question", "ts": start + 10, "is_aut": 0}
        answer.update(content="later merchant answer", ts=start + 11, pre_msg_id="901")
        fixture.now += 181
        self.assertEqual(fixture.reconcile_idle(receipt, [source]).status, "ISOLATED")
        self.assertEqual(fixture.reconcile_idle(receipt, [answer, later, source]).status, "BOUNDED")
        self.now += 1
        fresh = replace(fresh, observed_at=self.now, registration_sequence=2)
        self.assertEqual(self.flow.observe(fresh).status, "QUEUED")
        request = self.flow.next_target(panel.scope, 1)
        self.assertEqual(request.event.message.message_id, "903")
        self.assertEqual(self.ledger.get(old_key).dispatch_key, ctx.message_key)
        self.assertEqual(self.ledger.get(old_key).attempts, 1)
        new_key = self.flow._obligation_target(request.event)[1]
        self.assertNotEqual(new_key, old_key)
        self.assertEqual(self.ledger.get(new_key).message_key, "903")
        reopened = ReplyObligationLedger(self.ledger.path)
        self.assertEqual(reopened.upsert_signal(old), old_key)
        self.assertEqual(reopened.upsert_signal(replace(old, message_key="903", observed_at=time.time())), new_key)
        self.assertEqual(reopened.get(old_key).status, "in_flight")
        self.flow.reconcile_obligations(lambda key: "answer_present" if key == ctx.message_key else None)
        self.assertEqual(reopened.get(old_key).status, "completed")
        self.assertEqual(reopened.get(new_key).status, "open")
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.assertTrue(self.flow.reserve_obligation(ticket, self.flow._dispatch_key(ticket)))
        self.assertFalse(self.flow.reserve_obligation(ticket, self.flow._dispatch_key(ticket)))
        self.assertEqual(reopened.get(new_key).attempts, 1)
        self.assertEqual(self.flow.complete(ticket, "COMPLETED").status, "READY")
        self.assertEqual(reopened.get(new_key).status, "completed")
        settled = reopened.get(old_key)
        self.assertEqual((settled.status, settled.message_key, settled.attempts), ("completed", "900", 1))
        self.assertEqual(fixture.status(ctx), "SENT_UNVERIFIED")

    def test_douyin_later_source_requires_same_identity_and_a_strictly_later_server_id(self):
        from contextlib import closing
        from tests.test_reception_douyin_attempts import DouyinAttemptStoreTests

        fx = DouyinAttemptStoreTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        source = replace(fx.snapshot, message_id="100")
        old_key = _message_key(source)
        raw = fx.raw
        raw["messages"][0]["message_id"] = "100"
        raw["baseline"].update(message_ids=["100"], model_message_ids=["100"], latest_inbound_id="100",
                               latest_message_id="100", tail_server_id="100")
        reservation = replace(fx.reservation, job=replace(fx.reservation.job, snapshot=source, message_key=old_key))
        with closing(sqlite3.connect(fx.path)) as db, db:
            db.execute("UPDATE reception_messages SET message_key=? WHERE message_key=?",
                       (old_key, fx.reservation.job.message_key))
        fx.store.capture(reservation, raw)
        self.scope = replace(self.scope, shop_id=source.shop_id, operator_id=source.operator_id)
        self.ready(self.flow)
        signal = OfficialPendingSignal("douyin", source.shop_id, source.conversation_id, "session_unread",
                                       time.time()-2000, source.message_id)
        key = self.ledger.upsert_signal(signal)
        self.ledger.mark_attempt(key, result="sent_unverified", dispatch_key=old_key,
                                 message_key="100", now=signal.observed_at)
        self.flow.bind_buyer_delivery_hold_lookup(fx.ledger.buyer_delivery_held)
        self.flow.bind_later_source_lookup(fx.ledger.verified_later_buyer_source)
        fresh = replace(self.pending_card(kind=""), message=StoreMessageRef(source.customer_uid, source.conversation_id, "103"))
        self.assertEqual(self.flow.observe_pending(fresh).reason, "OBLIGATION_AWAITING_CONFIRMATION")
        self.assertEqual(fx.ledger.settle_stale_unverified(1), 1)
        self.flow.reconcile_obligations(fx.ledger.obligation_dispatch_evidence)
        original = self.ledger.get(key)
        self.assertEqual(original.status, "needs_human")
        new_dispatch = _message_key(replace(source, message_id="103"))
        proof = fx.ledger.verified_later_buyer_source
        self.assertFalse(proof(replace(self.scope, operator_id="wrong"), fresh.message, original, new_dispatch))
        self.assertFalse(proof(self.scope, replace(fresh.message, buyer_id="wrong"), original, new_dispatch))
        self.assertFalse(proof(self.scope, replace(fresh.message, conversation_id="wrong"), original, new_dispatch))
        for value in ("99", "100", "not-a-server-id"):
            self.assertFalse(proof(self.scope, replace(fresh.message, message_id=value), original, new_dispatch))
        self.now += 1
        with closing(sqlite3.connect(fx.path)) as db, db:
            db.execute("INSERT INTO reception_messages VALUES (?,?,?)", (new_dispatch, "BASELINE", 1000.))
        self.assertEqual(self.flow.observe_pending(replace(fresh, observed_at=self.now)).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        self.assertEqual(request.event.message.message_id, "103")
        self.assertEqual(self.ledger.get(key), original)
        self.assertEqual(fx.ledger.status(old_key), "CANCELLED")
        with closing(sqlite3.connect(fx.path)) as db, db:
            db.execute("UPDATE reception_messages SET status='SENT' WHERE message_key=?", (new_dispatch,))
        self.assertFalse(proof(self.scope, fresh.message, original, new_dispatch))

    def test_unsettled_receipt_becomes_reviewable_and_late_evidence_still_completes_it(self):
        now = time.time()
        sig = OfficialPendingSignal("douyin", self.scope.shop_id, "conv-aged", "session_unread",
                                    now - 2000, "100")
        key = self.ledger.upsert_signal(sig)
        original = "a" * 64
        self.ledger.mark_attempt(key, result="sent_unverified", dispatch_key=original,
                                 message_key=sig.message_key, now=now-899)
        self.flow.reconcile_obligations(lambda key: "unsettled")
        self.assertEqual(self.ledger.get(key).status, "in_flight")
        with patch("core.reception_store_dispatch.time.time", return_value=now+1):
            self.flow.reconcile_obligations(lambda key: "unsettled")
        row = self.ledger.get(key)
        self.assertEqual((row.status, row.dispatch_key, row.attempts), ("needs_human", original, 1))
        self.flow.reconcile_obligations(lambda key: "platform_confirmed" if key == original else None)
        self.assertEqual(self.ledger.get(key).status, "completed")

    def test_closed_douyin_evidence_only_retires_older_open_exact_store_obligations(self):
        def put(shop, conversation, at):
            return self.ledger.upsert_signal(OfficialPendingSignal("douyin", shop, conversation,
                "session_unread", at, "source-message", "official_pending"))

        closed = put(self.scope.shop_id, "conversation-closed", 10.0)
        missing = put(self.scope.shop_id, "conversation-absent", 10.0)
        foreign = put("another-shop", "conversation-closed", 10.0)
        newer = put(self.scope.shop_id, "conversation-newer", 25.0)
        review = put(self.scope.shop_id, "conversation-review", 10.0)
        self.ledger.needs_human(review, reason="manual_review", now=12.0)
        cases = ["conversation-closed", "conversation-review", "conversation-newer"]
        self.assertEqual(self.flow.reconcile_closed_douyin(self.scope, 2, cases, observed_before=20.0), 0)
        self.assertEqual(self.flow.reconcile_closed_douyin(self.scope, 1, cases, observed_before=20.0), 1)
        self.assertEqual(self.ledger.get(closed).status, "retired")
        self.assertEqual(self.ledger.get(closed).last_result, "platform_conversation_closed")
        for key in (missing, newer, foreign):
            self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_OPEN)
        self.assertEqual(self.ledger.get(review).status, "needs_human")

        put(self.scope.shop_id, "conversation-closed", 15.0)
        self.assertEqual(self.ledger.get(closed).status, "retired")
        put(self.scope.shop_id, "conversation-closed", 30.0)
        self.assertEqual(self.ledger.get(closed).status, OBLIGATION_STATUS_OPEN)

    def test_closed_douyin_evidence_does_not_retire_a_queued_conversation(self):
        self.assertEqual(self.flow.observe_pending(self.pending_card()).status, "QUEUED")
        self.assertEqual(self.flow.reconcile_closed_douyin(
            self.scope, 1, ["conversation-A"], observed_before=time.time() + 1.0), 0)
        self.assertIn("conversation-A", self.obligations())

    def test_closed_douyin_retires_failed_current_round_but_preserves_unknown_sends(self):
        def review(conversation, *, with_current_send=False):
            def signal(at, source):
                return self.ledger.upsert_signal(OfficialPendingSignal("douyin", self.scope.shop_id,
                    conversation, "session_unread", at, source, "official_pending"))

            key = signal(10.0, "old-source")
            self.assertTrue(self.ledger.mark_attempt(key, result="sent_unverified",
                channel="store_dispatch", now=11.0, message_key="old-source", dispatch_key="a"*64))
            row = self.ledger.get(key)
            self.assertTrue(self.ledger.resolve_confirmation(row, evidence="verified_not_sent", now=12.0))
            source = "old-source" if with_current_send else "new-source"
            if source != "old-source":
                signal(13.0, source)
            for offset in range(6):
                self.assertTrue(self.ledger.mark_attempt(key, result="failed", detail="focus_deadline_failed",
                    channel="store_dispatch", now=15.0+offset, message_key=source))
            self.assertEqual(self.ledger.get(key).status, "needs_human")
            return key

        closed = review("failed-review")
        earlier_send = review("send-reviewed", with_current_send=True)
        newer = review("newer-review")
        self.assertTrue(self.ledger.upsert_signal(OfficialPendingSignal("douyin", self.scope.shop_id,
            "newer-review", "session_unread", 31.0, "new-source", "official_pending")))
        in_flight = self.ledger.upsert_signal(OfficialPendingSignal("douyin", self.scope.shop_id,
            "in-flight", "session_unread", 11.0, "waiting-source", "official_pending"))
        self.assertTrue(self.ledger.mark_attempt(in_flight, result="sent_unverified",
            channel="store_dispatch", now=12.0, message_key="waiting-source", dispatch_key="b"*64))
        cases = ["failed-review", "send-reviewed", "newer-review", "in-flight"]
        attempt_log = self.ledger.recent_attempts(closed)

        self.assertEqual(self.flow.reconcile_closed_douyin(self.scope, 1, cases, observed_before=30.0), 1)
        self.assertEqual(self.ledger.get(closed).status, "retired")
        self.assertEqual(self.ledger.get(closed).last_result, "platform_conversation_closed")
        self.assertEqual(self.ledger.recent_attempts(closed), attempt_log)
        self.assertEqual(self.ledger.get(earlier_send).status, "needs_human")
        self.assertEqual(self.ledger.get(newer).status, "needs_human")
        self.assertEqual(self.ledger.get(in_flight).status, "in_flight")

    def test_completed_settles_obligation_with_platform_evidence(self):
        self.assertEqual(self.flow.observe_pending(self.pending_card()).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "COMPLETED")
        completed = self.ledger.by_status(OBLIGATION_STATUS_COMPLETED, limit=8)
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0].last_result, "platform_confirmed")
        self.assertEqual(self.ledger.counts(), {"completed": 1})

    def test_official_unread_arriving_after_realtime_send_reuses_exact_platform_receipt(self):
        live = replace(self.official(), kind="reply")
        self.assertEqual(self.flow.observe(live).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "COMPLETED")
        self.assertEqual(self.ledger.counts(), {})

        deliveries = _Ledger(Path(self._tmp.name) / "deliveries.sqlite3")
        receipt = _message_key(SimpleNamespace(platform="douyin", shop_id=self.scope.shop_id,
            customer_uid=live.message.buyer_id, conversation_id=live.message.conversation_id,
            message_id=live.message.message_id))
        self.assertTrue(deliveries.claim(receipt, "SENT"))
        self.flow.bind_dispatch_evidence_lookup(deliveries.dispatch_evidence)

        outcome = self.flow.observe_pending(self.pending_card())
        self.assertEqual((outcome.status, outcome.reason), ("SKIPPED", "OBLIGATION_CLOSED"))
        [completed] = self.ledger.by_status("completed")
        self.assertEqual((completed.evidence, completed.attempts), ("platform_confirmed", 0))
        self.assertIsNone(self.flow.next_target(self.scope, 1))
        self.assertEqual(len(self.adapter.received), 1)

    def test_new_scheduler_checks_exact_source_message_and_does_not_accept_uncertain_delivery(self):
        deliveries = _Ledger(Path(self._tmp.name) / "reopened-deliveries.sqlite3")
        ident = SimpleNamespace(platform="douyin", shop_id=self.scope.shop_id,
            customer_uid="buyer-A", conversation_id="conversation-A", message_id="confirmed")
        self.assertTrue(deliveries.claim(_message_key(ident), "ANSWER_PRESENT"))
        ident.message_id = "uncertain"
        self.assertTrue(deliveries.claim(_message_key(ident), "SENT_UNVERIFIED"))
        ident.shop_id = "another-shop"
        ident.message_id = "foreign"
        self.assertTrue(deliveries.claim(_message_key(ident), "SENT"))

        fresh = StoreDispatchScheduler(clock=lambda: self.now, obligation_ledger=self.ledger)
        self.ready(fresh)
        fresh.bind_dispatch_evidence_lookup(deliveries.dispatch_evidence)
        self.assertEqual(fresh.observe_pending(self.pending_card("confirmed")).reason, "OBLIGATION_CLOSED")
        [completed] = self.ledger.by_status("completed")
        self.assertEqual(completed.evidence, "answer_present")
        self.assertIsNone(fresh.next_target(self.scope, 1))

        for candidate_name in ("uncertain", "foreign"):
            with self.subTest(candidate=candidate_name):
                self.now += 1
                isolated = StoreDispatchScheduler(clock=lambda: self.now, obligation_ledger=self.ledger)
                self.ready(isolated)
                isolated.bind_dispatch_evidence_lookup(deliveries.dispatch_evidence)
                self.assertEqual(isolated.observe_pending(self.pending_card(candidate_name)).status, "QUEUED")
                self.assertEqual(self.obligations()["conversation-A"].message_key, candidate_name)

    def test_douyin_review_settles_when_durable_receipt_arrives_after_review(self):
        candidate = self.pending_card(kind="")
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, candidate.message.conversation_id,
            "session_unread", time.time() - 400, candidate.message.message_id)
        key = self.ledger.upsert_signal(signal)
        for offset in range(6):
            self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                detail="target_buyer_unverified", now=signal.observed_at + offset,
                message_key=signal.message_key))

        deliveries = _Ledger(Path(self._tmp.name) / "late-review-receipt.sqlite3")
        foreign = SimpleNamespace(platform="douyin", shop_id="other-shop",
            customer_uid=candidate.message.buyer_id, conversation_id=candidate.message.conversation_id,
            message_id=candidate.message.message_id)
        self.assertTrue(deliveries.claim(_message_key(foreign), "SENT"))
        identity = SimpleNamespace(**{**vars(foreign), "shop_id": self.scope.shop_id})
        receipt_key = _message_key(identity)
        self.assertTrue(deliveries.claim(receipt_key, "SENT_UNVERIFIED"))
        self.flow.bind_dispatch_evidence_lookup(deliveries.dispatch_evidence)

        self.assertEqual(self.flow.observe_pending(candidate).reason, "OBLIGATION_NEEDS_HUMAN")
        self.assertEqual(self.ledger.get(key).status, "needs_human")
        # Model the state an independent official-history reconciliation commits.
        with deliveries._connect() as connection:
            connection.execute("UPDATE reception_messages SET status='ANSWER_PRESENT' WHERE message_key=?",
                               (receipt_key,))

        self.assertEqual(self.flow.observe_pending(candidate).reason, "OBLIGATION_CLOSED")
        row = self.ledger.get(key)
        self.assertEqual((row.status, row.evidence, row.attempts), ("completed", "answer_present", 6))
        self.assertEqual(len(self.ledger.recent_attempts(key)), 6)
        self.assertIsNone(self.flow.next_target(self.scope, 1))
        self.assertEqual(self.adapter.received, [])

    def test_douyin_review_with_dispatch_key_still_uses_confirmation_path(self):
        candidate = self.pending_card(kind="")
        signal = OfficialPendingSignal("douyin", self.scope.shop_id, candidate.message.conversation_id,
            "session_unread", time.time() - 400, candidate.message.message_id)
        key = self.ledger.upsert_signal(signal)
        dispatch = "1" * 64
        self.assertTrue(self.ledger.mark_attempt(key, result="sent_unverified", channel="store_dispatch",
            now=time.time() - 390, message_key=signal.message_key, dispatch_key=dispatch))
        self.assertTrue(self.ledger.needs_human(key, reason="delivery_unverified", now=time.time(),
            message_key=signal.message_key, dispatch_key=dispatch))

        evidence = Mock(return_value="answer_present")
        self.flow.bind_dispatch_evidence_lookup(evidence)
        self.assertEqual(self.flow.observe_pending(candidate).reason, "OBLIGATION_AWAITING_CONFIRMATION")
        self.assertEqual(self.ledger.get(key).dispatch_key, dispatch)
        evidence.assert_not_called()
        self.flow.reconcile_obligations(evidence)
        evidence.assert_called_once_with(dispatch)
        self.assertEqual(self.ledger.get(key).status, "completed")

    def test_not_sent_records_backoff_attempt_then_replan_is_due(self):
        self.assertEqual(self.flow.observe_pending(self.pending_card()).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "NOT_SENT")
        row = self.obligations()["conversation-A"]
        self.assertEqual(row.attempts, 1)
        self.assertEqual(row.last_result, "failed")
        self.assertIsNotNone(row.retry_after)
        self.assertEqual(self.ledger.due(now=row.retry_after - 1), [])
        self.assertEqual([r.obligation_key for r in self.ledger.due(now=row.retry_after + 1)],
                         [row.obligation_key])

    def test_unknown_send_survives_restart_and_requires_matching_evidence(self):
        self.assertEqual(self.flow.observe_pending(self.pending_card()).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        dispatch_key = self.flow._dispatch_key(ticket)
        self.assertFalse(self.flow.reserve_obligation(ticket, "f" * 64))
        self.assertTrue(self.flow.reserve_obligation(ticket, dispatch_key))
        self.assertFalse(self.flow.reserve_obligation(ticket, dispatch_key))
        self.flow.complete(ticket, "UNVERIFIED")
        self.now += 30
        fresh = StoreDispatchScheduler(clock=lambda: self.now,
            obligation_ledger=ReplyObligationLedger(self.ledger.path))
        self.ready(fresh)
        self.assertFalse(fresh.recovery_due(self.scope))
        self.assertEqual(fresh.observe_pending(self.pending_card("newer-a")).reason,
                         "OBLIGATION_AWAITING_CONFIRMATION")
        fresh.reconcile_obligations(lambda key: "answer_present" if key != dispatch_key else None)
        self.assertEqual(self.ledger.counts(), {"in_flight": 1})
        fresh.reconcile_obligations(lambda key: "answer_present" if key == dispatch_key else None)
        self.assertEqual(self.ledger.counts(), {"completed": 1})
        self.assertEqual(fresh.observe_pending(self.pending_card()).reason, "OBLIGATION_CLOSED")
        self.assertEqual(fresh.observe_pending(self.pending_card("newer-a")).status, "QUEUED")

    def test_confirmation_lookup_failure_does_not_block_other_buyers(self):
        now = time.time()
        deliveries = _Ledger(Path(self._tmp.name) / "sends.sqlite3")
        for status in ("in_flight", "needs_human"):
            with self.subTest(status=status):
                for index in range(2):
                    signal = OfficialPendingSignal("douyin", f"store-{index}", f"{status}-{index}",
                                                   "session_unread", now, "source")
                    key = self.ledger.upsert_signal(signal)
                    dispatch_key = _message_key(SimpleNamespace(platform="douyin", shop_id=signal.shop_id,
                        customer_uid=f"buyer-{index}", conversation_id=signal.conversation_key,
                        message_id=signal.message_key))
                    self.assertTrue(self.ledger.mark_attempt(key, result="sent_unverified", now=now,
                        message_key=signal.message_key, dispatch_key=dispatch_key))
                    if status == "needs_human":
                        self.assertTrue(self.ledger.needs_human(key, reason="delivery_unverified", now=now,
                            message_key=signal.message_key, dispatch_key=dispatch_key))
                unreadable, confirmed = self.ledger.pending_confirmations(status)
                with deliveries._connect() as conn:
                    conn.executemany("INSERT INTO reception_messages VALUES (?, ?, ?)",
                        [(unreadable.dispatch_key, "ANSWER_PRESENT", now), (confirmed.dispatch_key, "SENT", now)])

                def evidence_for(dispatch_key):
                    if dispatch_key == unreadable.dispatch_key:
                        raise sqlite3.OperationalError("temporary read failure")
                    return deliveries.dispatch_evidence(dispatch_key)

                self.flow.reconcile_obligations(evidence_for)
                self.assertEqual(self.ledger.get(unreadable.obligation_key), unreadable)
                completed = self.ledger.get(confirmed.obligation_key)
                self.assertEqual((completed.status, completed.evidence), ("completed", "platform_confirmed"))
                self.flow.reconcile_obligations(deliveries.dispatch_evidence)
                self.assertEqual(self.ledger.get(unreadable.obligation_key).evidence, "answer_present")
        self.assertEqual(self.adapter.received, [])

    def test_legacy_panel_reconciles_only_same_store_and_exact_message(self):
        from core.reception_receipts import receipt_message_key
        from core.reception_store_dispatch import PDD_NATIVE_DELIVERY_CONTRACT

        scope = replace(self.scope, platform="pinduoduo", shop_id="shop-pdd",
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.assertEqual(self.flow.arm(scope, 1).status, "BASELINE_PENDING")
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
            generation_verified=True, baseline_kind="nonreplaying_registration_cut",
            registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        base = OfficialPendingSignal("pinduoduo", scope.shop_id, "buyer-A", "official_unreply_panel",
                                     time.time(), "message-A")
        confirmed = self.ledger.upsert_signal(base)
        other_shop = self.ledger.upsert_signal(replace(base, shop_id="other-shop"))
        no_send = self.ledger.upsert_signal(replace(base, conversation_key="buyer-B"))
        target = receipt_message_key(platform="pinduoduo", shop_id=scope.shop_id,
            customer_id="buyer-A", conversation_id="buyer-A", source_message_id="message-A")
        self.flow.reconcile_legacy_panel(lambda key: "answer_present" if key == target else "verified_not_sent")
        self.assertEqual(self.ledger.get(confirmed).status, OBLIGATION_STATUS_COMPLETED)
        self.assertEqual(self.ledger.get(other_shop).status, OBLIGATION_STATUS_OPEN)
        self.assertEqual(self.ledger.get(no_send).status, OBLIGATION_STATUS_OPEN)
        self.assertIsNone(self.flow.next_target(scope, 1))
        self.assertEqual(self.adapter.received, [])

    def test_legacy_panel_lookup_failure_does_not_block_other_conversations(self):
        from core.reception_receipts import receipt_message_key

        scope = self.pdd_panel(shop="pdd-legacy").scope
        signal = OfficialPendingSignal("pinduoduo", scope.shop_id, "buyer-A", "official_unreply_panel",
                                       time.time(), "source")
        self.ledger.upsert_signal(signal)
        self.ledger.upsert_signal(replace(signal, conversation_key="buyer-B"))
        unreadable, answered = self.ledger.legacy_panel_obligations(
            obligation_store_key(scope.platform, scope.shop_id))

        def dispatch_key(record):
            return receipt_message_key(platform=scope.platform, shop_id=scope.shop_id,
                customer_id=record.conversation_key, conversation_id=record.conversation_key,
                source_message_id=record.message_key)

        def evidence_for(key):
            if key == dispatch_key(unreadable):
                raise sqlite3.OperationalError("temporary read failure")
            return "answer_present" if key == dispatch_key(answered) else None

        self.flow.reconcile_legacy_panel(evidence_for,
            coverage_for=lambda _sid: (scope, signal.observed_at + 1.0, ()))
        self.assertEqual(self.ledger.get(unreadable.obligation_key), unreadable)
        self.assertEqual(self.ledger.get(answered.obligation_key).status, "completed")
        self.flow.reconcile_legacy_panel(lambda key: "answer_present" if key == dispatch_key(unreadable) else None)
        self.assertEqual(self.ledger.get(unreadable.obligation_key).evidence, "answer_present")
        self.assertEqual(self.adapter.received, [])

    def test_legacy_pdd_false_unsent_rejoins_the_exact_held_submission(self):
        from tests.test_reception_receipts import ReceiptStoreTests

        receipts = ReceiptStoreTests()
        receipts.setUp()
        self.addCleanup(receipts.doCleanups)
        sends, submission = receipts.submitted_with_guard()
        context = submission.context
        scope = replace(self.scope, platform="pinduoduo", shop_id=context.shop_id,
            operator_id=context.operator_id, page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.assertEqual(self.flow.arm(scope, 1).status, "BASELINE_PENDING")
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
            generation_verified=True, baseline_kind="nonreplaying_registration_cut",
            registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        signal = OfficialPendingSignal("pinduoduo", scope.shop_id, context.customer_id,
            "official_unreply_panel", context.created_at - 5, context.source_message_id)
        key = self.ledger.upsert_signal(signal)
        self.assertTrue(self.ledger.mark_attempt(key, result="sent_unverified", channel="store_dispatch",
            now=context.created_at - 1, message_key=context.source_message_id, dispatch_key=context.message_key))
        self.assertTrue(self.ledger.resolve_confirmation(self.ledger.get(key), evidence="verified_not_sent",
                                                        now=context.created_at + 1))
        original = self.ledger.get(key)

        def reconcile(lookup):
            self.flow.reconcile_legacy_panel(lambda dispatch: sends.dispatch_evidence(dispatch, include_unsettled=True),
                                           isolated_submission_for=lookup)

        reconcile(receipts.store.isolated_submission)
        self.assertEqual(self.ledger.get(key), original)
        receipts.now += 181
        self.assertEqual(receipts.reconcile_idle(submission, receipts.rows(context)[1:]).status, "ISOLATED")
        reconcile(lambda _: replace(submission, context=replace(context, operator_id="other-operator")))
        self.assertEqual(self.ledger.get(key), original)
        self.assertFalse(self.ledger.restore_pdd_unverified_dispatch(
            original, dispatch_key=context.message_key, receipt_created_at=context.created_at - 2))
        reconcile(receipts.store.isolated_submission)
        restored = self.ledger.get(key)
        self.assertEqual((restored.status, restored.last_result, restored.dispatch_key),
                         ("in_flight", "sent_unverified", context.message_key))
        self.assertEqual(restored.attempts, original.attempts)
        self.assertEqual(restored.last_attempt_at, original.last_attempt_at)
        self.assertIsNone(restored.retry_after)
        self.assertEqual(sends.status(context.message_key), "SENT_UNVERIFIED")
        self.assertIsNone(self.flow.next_target(scope, 1))
        self.assertEqual(self.adapter.received, [])

        self.assertEqual(receipts.confirm(submission).status, "CONFIRMED")
        self.flow.reconcile_obligations(sends.dispatch_evidence)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_COMPLETED)

    def test_pdd_panel_keeps_its_place_when_realtime_can_pass_during_focus_backoff(self):
        scope = replace(self.scope, platform="pinduoduo", shop_id="shop-pdd",
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.assertEqual(self.flow.arm(scope, 1).status, "BASELINE_PENDING")
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
                         generation_verified=True, baseline_kind="nonreplaying_registration_cut",
                         registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        panel = StoreInboundEvent(scope, 1, StoreMessageRef("buyer-A", "buyer-A", "panel-a"),
            self.now, source=PDD_NATIVE_EVENT_SOURCE, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True, direction="buyer",
            registration_sequence=1, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True, kind="official_unreply_panel")
        realtime = replace(panel, message=StoreMessageRef("buyer-B", "buyer-B", "live-b"),
                           kind="", registration_sequence=2)
        self.assertFalse(panel.pending_reply_verified)
        self.assertEqual(self.flow.observe(panel).status, "QUEUED")
        self.assertEqual(self.flow.observe(realtime).status, "QUEUED")
        request = self.flow.next_target(scope, 1, realtime_excluding={("buyer-C", "buyer-C")})
        self.assertIs(request.event, realtime)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "COMPLETED")
        self.assertIsNone(self.flow.next_target(scope, 1, realtime_excluding=set()))
        self.assertIs(self.flow.next_target(scope, 1).event, panel)

    def test_late_pdd_panel_closes_only_the_exact_verified_answer_before_focus(self):
        from core.reception_receipts import receipt_message_key

        scope = replace(self.scope, platform="pinduoduo", shop_id="shop-pdd",
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.assertEqual(self.flow.arm(scope, 1).status, "BASELINE_PENDING")
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
                         generation_verified=True, baseline_kind="nonreplaying_registration_cut",
                         registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        event = StoreInboundEvent(scope, 1, StoreMessageRef("buyer-A", "buyer-A", "verified"),
            self.now, source=PDD_NATIVE_EVENT_SOURCE, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True, direction="buyer",
            registration_sequence=1, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True, kind="official_unreply_panel")
        deliveries = _Ledger(Path(self._tmp.name) / "pdd-history.sqlite3")
        for shop, buyer, message_id, status in (
                (scope.shop_id, "buyer-A", "verified", "ANSWER_PRESENT"),
                (scope.shop_id, "buyer-B", "uncertain", "SENT_UNVERIFIED"),
                ("another-shop", "buyer-C", "another-shop-proof", "ANSWER_PRESENT"),
                (scope.shop_id, "buyer-D", "notice", "ANSWER_PRESENT")):
            key = receipt_message_key(platform="pinduoduo", shop_id=shop, customer_id=buyer,
                                      conversation_id=buyer, source_message_id=message_id)
            self.assertTrue(deliveries.claim(key, status))
        self.flow.bind_dispatch_evidence_lookup(deliveries.dispatch_evidence)

        outcome = self.flow.observe(event)
        self.assertEqual((outcome.status, outcome.reason), ("SKIPPED", "OBLIGATION_CLOSED"))
        [row] = self.ledger.by_status(OBLIGATION_STATUS_COMPLETED)
        self.assertEqual((row.message_key, row.evidence, row.attempts), ("verified", "answer_present", 0))
        self.assertIsNone(self.flow.next_target(scope, 1))

        for seq, buyer, message_id in ((2, "buyer-A", "another-source"), (3, "buyer-B", "uncertain"),
                                       (4, "buyer-C", "another-shop-proof")):
            pending = replace(event, message=StoreMessageRef(buyer, buyer, message_id), registration_sequence=seq)
            self.assertEqual(self.flow.observe(pending).status, "QUEUED")
            self.assertEqual(self.obligations()[buyer].message_key, message_id)

        notice = replace(event, message=StoreMessageRef("buyer-D", "buyer-D", "notice"),
                         registration_sequence=5, kind=PDD_CONSULTATION_REVIEW_KIND)
        # 售后咨询卡走正常链（先安抚发送），不再 observe 时直接转 needs_human。
        outcome = self.flow.observe(notice)
        self.assertEqual((outcome.status, outcome.reason), ("QUEUED", "VERIFIED_REALTIME_INBOUND"))

    def test_consultation_review_disables_only_the_warning_and_new_text_can_enter(self):
        scope = replace(self.scope, platform="pinduoduo", shop_id="test-pdd",
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.assertEqual(self.flow.arm(scope, 1).status, "BASELINE_PENDING")
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
                         generation_verified=True, baseline_kind="nonreplaying_registration_cut",
                         registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        review = StoreInboundEvent(scope, 1, StoreMessageRef("buyer-A", "buyer-A", "warning-a"),
            self.now, source=PDD_NATIVE_EVENT_SOURCE, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True, direction="buyer",
            registration_sequence=1, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True, kind=PDD_CONSULTATION_REVIEW_KIND)
        self.assertEqual(self.flow.observe(replace(review, scope=self.scope)).status, "REJECTED")
        result = self.flow.observe(review)
        # 售后咨询卡走正常链（先安抚发送），不再 observe 时直接转 needs_human。
        self.assertEqual((result.status, result.reason, result.queued),
                         ("QUEUED", "VERIFIED_REALTIME_INBOUND", 1))
        self.assertEqual(self.flow.next_target(scope, 1).event.message.message_id, "warning-a")
        self.assertEqual(self.ledger.by_status("needs_human"), [])
        shop_key = obligation_store_key(scope.platform, scope.shop_id)
        other_key = obligation_store_key(scope.platform, "other-shop")
        self.assertEqual(self.flow.pending_review_counts((shop_key, other_key)), {shop_key: 0, other_key: 0})
        # 新买家文本可以进入并 supersede 咨询卡。
        answerable = replace(review, kind="official_unreply_panel", registration_sequence=3,
                             message=StoreMessageRef("buyer-A", "buyer-A", "new-buyer-question"))
        self.assertEqual(self.flow.observe(answerable).status, "QUEUED")
        self.assertEqual(self.flow.pending_review_counts((shop_key,)), {shop_key: 0})
        self.assertEqual(self.flow.next_target(scope, 1).event.message.message_id, "new-buyer-question")

    def test_order_confirmation_reclassifies_existing_focus_failure_without_sending(self):
        scope = replace(self.scope, platform="pinduoduo", shop_id="shop-pdd",
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.flow.arm(scope, 1)
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
                         generation_verified=True, baseline_kind="nonreplaying_registration_cut",
                         registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        at = time.time() - 2
        signal = OfficialPendingSignal("pinduoduo", scope.shop_id, "123", "official_unreply_panel", at, "456")
        key = self.ledger.upsert_signal(signal)
        self.ledger.mark_attempt(key, result="failed", channel="store_dispatch", detail="focus_deadline_failed",
                                 now=at, message_key=signal.message_key)
        review = StoreInboundEvent(scope, 1, StoreMessageRef("123", "123", "456"), self.now,
            source=PDD_NATIVE_EVENT_SOURCE, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, direction="buyer", registration_sequence=1,
            delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT, protocol_buyer_verified=True,
            loaded_id_exclusion_verified=True, kind=PDD_ORDER_CONFIRMATION_REVIEW_KIND)
        foreign = replace(review, message=StoreMessageRef("123", "124", "456"))
        self.assertEqual(self.flow.observe(foreign).status, "REJECTED")
        outcome = self.flow.observe(review)
        self.assertEqual((outcome.status, outcome.reason, outcome.queued),
                         ("SKIPPED", PDD_ORDER_CONFIRMATION_REVIEW_REASON, 0))
        row = self.ledger.get(key)
        self.assertEqual((row.status, row.message_key, row.attempts, row.dispatch_key),
                         ("needs_human", "456", 1, ""))
        self.assertEqual(self.ledger.review_reason_counts((signal.store_key,)),
                         {signal.store_key: {"order_confirmation_review": 1}})
        self.assertIsNone(self.flow.next_target(scope, 1))
        self.assertEqual(self.adapter.received, [])

    def test_silent_recommendation_names_exhausted_review_without_resubmission(self):
        scope = replace(self.scope, platform="pinduoduo", shop_id="shop-pdd",
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.flow.arm(scope, 1)
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
                         generation_verified=True, baseline_kind="nonreplaying_registration_cut",
                         registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        at = time.time() - 30
        signal = OfficialPendingSignal("pinduoduo", scope.shop_id, "123", "official_unreply_panel", at, "456")
        key = self.ledger.upsert_signal(signal)
        for index in range(6):
            self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                detail="focus_deadline_failed", now=at + index, message_key=signal.message_key))
        self.assertEqual(self.ledger.get(key).status, "needs_human")
        event = StoreInboundEvent(scope, 1, StoreMessageRef("123", "123", "456"), self.now,
            source=PDD_NATIVE_EVENT_SOURCE, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, direction="buyer", registration_sequence=1,
            delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT, protocol_buyer_verified=True,
            loaded_id_exclusion_verified=True, kind=PDD_SILENT_RECOMMENDATION_REVIEW_KIND)
        foreign = replace(event, message=StoreMessageRef("123", "124", "456"))
        self.assertEqual(self.flow.observe(foreign).status, "REJECTED")
        result = self.flow.observe(event)
        self.assertEqual((result.status, result.reason, result.queued),
                         ("SKIPPED", PDD_SILENT_RECOMMENDATION_REVIEW_REASON, 0))
        row = self.ledger.get(key)
        self.assertEqual((row.last_result, row.attempts, row.dispatch_key),
                         (PDD_SILENT_RECOMMENDATION_REVIEW_REASON, 6, ""))
        self.assertEqual(self.ledger.review_reason_counts((signal.store_key,)),
                         {signal.store_key: {"silent_recommendation_review": 1}})
        self.assertIsNone(self.flow.next_target(scope, 1))
        self.assertEqual(self.flow.observe(replace(event, registration_sequence=2)).reason, "OBLIGATION_NEEDS_HUMAN")
        self.assertEqual(self.adapter.received, [])
        newer = replace(event, message=StoreMessageRef("123", "123", "457"),
                        registration_sequence=3, kind="official_unreply_panel")
        self.assertEqual(self.flow.observe(newer).status, "QUEUED")
        self.assertEqual(self.flow.next_target(scope, 1).event.message.message_id, "457")

    def test_complete_panel_coverage_retires_old_absent_signals_with_audited_failures(self):
        from core.reception_receipts import receipt_message_key
        from core.reception_store_dispatch import PDD_NATIVE_DELIVERY_CONTRACT

        scope = replace(self.scope, platform="pinduoduo", shop_id="shop-pdd",
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.flow.arm(scope, 1)
        cohort = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
            generation_verified=True, baseline_kind="nonreplaying_registration_cut",
            registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cohort).status, "READY")
        base = OfficialPendingSignal("pinduoduo", scope.shop_id, "123", "official_unreply_panel", 600, "456")
        old_absent = self.ledger.upsert_signal(base)
        old_present = self.ledger.upsert_signal(replace(base, conversation_key="124"))
        recent = self.ledger.upsert_signal(replace(base, conversation_key="125", observed_at=960))
        manual = self.ledger.upsert_signal(replace(base, conversation_key="126"))
        self.assertTrue(self.ledger.needs_human(manual, reason="manual_review", now=610))
        consultation = self.ledger.upsert_signal(replace(base, conversation_key="129"))
        self.assertTrue(self.ledger.needs_human(consultation, reason=PDD_CONSULTATION_REVIEW_REASON, now=610))
        order = self.ledger.upsert_signal(replace(base, conversation_key="130"))
        self.assertTrue(self.ledger.needs_human(order, reason=PDD_ORDER_CONFIRMATION_REVIEW_REASON, now=610))
        newer = replace(base, conversation_key="127", observed_at=1050, message_key="999")
        before_race = self.ledger.upsert_signal(replace(base, conversation_key="127"))
        unknown = self.ledger.upsert_signal(replace(base, conversation_key="128"))
        unknown_key = receipt_message_key(platform="pinduoduo", shop_id=scope.shop_id,
            customer_id="128", conversation_id="128", source_message_id=base.message_key)
        failed = self.ledger.upsert_signal(replace(base, conversation_key="131"))
        waiting_buyers = self.ledger.upsert_signal(replace(base, conversation_key="132"))
        late_failure = self.ledger.upsert_signal(replace(base, conversation_key="133"))
        for offset in range(6):
            for key, at in ((failed, 610+offset), (waiting_buyers, 610+offset), (late_failure, 1010+offset)):
                self.assertTrue(self.ledger.mark_attempt(key, result="failed", detail="focus_deadline_failed",
                    channel="store_dispatch", now=at, message_key=base.message_key))
        saved_attempts = self.ledger.recent_attempts(failed)

        def local_evidence(key):
            self.ledger.upsert_signal(newer)
            return "unsettled" if key == unknown_key else None
        for _ in range(2):
            self.flow.reconcile_legacy_panel(local_evidence, coverage_for=lambda _: (scope, 1000, ("124", "132")))
        self.assertEqual(self.ledger.get(old_absent).status, "retired")
        self.assertEqual(self.ledger.get(old_absent).last_result, "official_signal_cleared")
        self.assertEqual(self.ledger.get(old_present).status, "open")
        self.assertEqual(self.ledger.get(recent).status, "open")
        self.assertEqual(self.ledger.get(before_race).message_key, "999")
        self.assertEqual(self.ledger.get(before_race).status, "open")
        self.assertEqual(self.ledger.get(manual).status, "needs_human")
        self.assertEqual(self.ledger.get(consultation).status, "retired")
        self.assertEqual(self.ledger.get(order).status, "retired")
        self.assertEqual(self.ledger.get(unknown).status, "open")
        self.assertEqual(self.ledger.get(failed).last_result, "official_signal_cleared")
        self.assertEqual(self.ledger.get(failed).status, "retired")
        self.assertEqual(self.ledger.recent_attempts(failed), saved_attempts)
        self.assertEqual(self.ledger.get(waiting_buyers).status, "needs_human")
        self.assertEqual(self.ledger.get(late_failure).status, "needs_human")
        self.ledger.upsert_signal(replace(base, conversation_key="131", observed_at=990))
        self.assertEqual(self.ledger.get(failed).status, "retired")
        self.ledger.upsert_signal(replace(base, observed_at=1100))
        self.assertEqual(self.ledger.get(old_absent).status, "open")
        self.assertEqual(self.adapter.received, [])

    def test_cancelled_on_pause_keeps_obligation_open(self):
        self.assertEqual(self.flow.observe(self.official()).status, "QUEUED")
        # 显式触发暂停（页面身份失效语义）：队列排空 CANCELLED，义务保持 open
        state = self.flow._shops[(self.scope.platform, self.scope.shop_id)]
        self.flow._pause(state, "ACCOUNT_UNVERIFIED")
        rows = self.obligations()
        self.assertIn("conversation-A", rows)
        self.assertEqual(rows["conversation-A"].attempts, 0)

    def test_focus_deadline_failure_keeps_obligation_open(self):
        self.assertEqual(self.flow.observe(self.official()).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        self.assertIsNotNone(request)
        # 聚焦 deadline 失败：PENDING_PROOF_EXPIRED + 义务持久留痕（REPLAN）
        self.now = request.expires_at + 1.0
        self.assertIsNone(self.flow.focus_complete(request, StoreFocusFailure(request, "DEADLINE_EXPIRED")))
        rows = self.obligations()
        self.assertIn("conversation-A", rows)
        self.assertEqual(rows["conversation-A"].signal_type, "official_unreply_panel")

    def test_fresh_pdd_panel_reenters_focus_once_after_only_focus_failures(self):
        scope = replace(self.scope, platform="pinduoduo", shop_id="test-pdd",
                        page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.assertEqual(self.flow.arm(scope, 1).status, "BASELINE_PENDING")
        cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
                          generation_verified=True, baseline_kind="nonreplaying_registration_cut",
                          registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(self.flow.install_baseline(cut).status, "READY")
        seen = time.time() - 400.0
        signal = OfficialPendingSignal("pinduoduo", scope.shop_id, "buyer-A",
                                       "official_unreply_panel", seen, "buyer-text")
        key = self.ledger.upsert_signal(signal)
        for offset in range(6):
            self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                detail="focus_deadline_failed", now=seen + offset, message_key=signal.message_key)
        self.assertEqual(self.ledger.get(key).status, "needs_human")
        event = StoreInboundEvent(scope, 1, StoreMessageRef("buyer-A", "buyer-A", signal.message_key),
            self.now, source=PDD_NATIVE_EVENT_SOURCE, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True, direction="buyer",
            registration_sequence=1, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True, kind="official_unreply_panel")
        self.assertEqual(self.flow.observe(event).status, "QUEUED")
        request = self.flow.next_target(scope, 1)
        self.now = request.expires_at + 1.0
        self.assertIsNone(self.flow.focus_complete(request, StoreFocusFailure(request, "DEADLINE_EXPIRED")))
        self.assertEqual((self.ledger.get(key).status, self.ledger.get(key).attempts), ("needs_human", 7))
        self.assertEqual(self.flow.observe(replace(event, observed_at=self.now, registration_sequence=2)).reason,
                         "OBLIGATION_NEEDS_HUMAN")
        self.assertEqual(self.adapter.received, [])

    def test_pdd_tail_recovery_requires_new_proof_and_rechecks_ownership_before_handoff(self):
        cases = ((proof, variant) for proof in ("verified_source_card_history", "verified_buyer_image_tail")
                 for variant in ("send_reservation", "new_owner", "changed_source", "other_history"))
        for proof, variant in cases:
            with self.subTest(proof=proof, variant=variant):
                scope = replace(self.scope, platform="pinduoduo", shop_id=f"test-pdd-{proof}-{variant}",
                                page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
                self.assertEqual(self.flow.arm(scope, 1).status, "BASELINE_PENDING")
                cut = StoreCohort(scope, 1, self.now, source="verified_nonreplaying_registration_cut",
                    generation_verified=True, baseline_kind="nonreplaying_registration_cut",
                    registration_sequence=0, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)
                self.assertEqual(self.flow.install_baseline(cut).status, "READY")
                started = time.time() - 1000
                signal = OfficialPendingSignal("pinduoduo", scope.shop_id, "buyer-a",
                    "official_unreply_panel", started, "source-a")
                key = self.ledger.upsert_signal(signal)
                for i in range(6):
                    detail = "focus_retry_exhausted" if variant == "other_history" and i == 0 else "focus_deadline_failed"
                    self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                        detail=detail, now=started+i, message_key=signal.message_key))
                fresh = replace(signal, observed_at=started+400)
                self.ledger.upsert_signal(fresh)
                self.assertTrue(self.ledger.reopen_focus_failure(fresh))
                self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                    detail="focus_deadline_retry_exhausted", now=started+401, message_key=signal.message_key))
                self.assertEqual(self.ledger.get(key).attempts, 7)
                event = StoreInboundEvent(scope, 1, StoreMessageRef("buyer-a", "buyer-a", signal.message_key),
                    self.now, source=PDD_NATIVE_EVENT_SOURCE, message_identity_verified=True, association_verified=True,
                    direction_verified=True, generation_verified=True, direction="buyer", registration_sequence=1,
                    delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT, protocol_buyer_verified=True,
                    loaded_id_exclusion_verified=True, kind="official_unreply_panel")
                status, held = Mock(return_value=None), Mock(return_value=True)
                self.flow.bind_dispatch_status_lookup(status)
                self.flow.bind_buyer_delivery_hold_lookup(held)
                self.assertEqual(self.flow.observe(event).reason, "OBLIGATION_NEEDS_HUMAN")
                proven = replace(event, registration_sequence=2, **{proof: True})
                self.assertEqual(self.flow.observe(proven).reason, "OBLIGATION_NEEDS_HUMAN")
                held.return_value = False
                status.return_value = "SENT_UNVERIFIED"
                self.assertEqual(self.flow.observe(proven).reason, "OBLIGATION_NEEDS_HUMAN")
                status.return_value = None
                admitted = self.flow.observe(proven)
                if variant == "other_history":
                    self.assertEqual(admitted.reason, "OBLIGATION_NEEDS_HUMAN")
                    continue
                self.assertEqual(admitted.status, "QUEUED")
                self.assertEqual(self.flow._obligation_gate(event), "OBLIGATION_NEEDS_HUMAN")
                request = self.flow.next_target(scope, 1)
                if variant == "changed_source":
                    new_source = replace(request.event.message, message_id="source-b")
                    self.assertIsNone(self.flow.focus_complete(request, self.proof(request, message=new_source)))
                else:
                    ticket = self.flow.focus_complete(request, self.proof(request))
                    self.assertIsNotNone(ticket)
                    adapter = FakeAdapter()
                    if variant == "new_owner":
                        status.return_value = "GENERATING"
                        self.assertEqual(self.flow.handoff(ticket, adapter).reason,
                                         "OBLIGATION_RECOVERY_OWNERSHIP_UNVERIFIED")
                        self.assertEqual(adapter.received, [])
                    else:
                        self.assertEqual(self.flow.handoff(ticket, adapter).status, "DELEGATED")
                        status.return_value = "PREPARED"
                        self.assertTrue(self.flow.reserve_obligation(ticket, self.flow._dispatch_key(ticket)))
                        self.assertEqual(self.ledger.get(key).status, "in_flight")
                        continue
                self.assertEqual((self.ledger.get(key).status, self.ledger.get(key).attempts), ("needs_human", 8))
                self.assertEqual(self.flow.observe(replace(proven, registration_sequence=3)).reason,
                                 "OBLIGATION_NEEDS_HUMAN")

    def test_plain_buyer_message_never_touches_ledger(self):
        event = replace(self.official(), kind="reply")
        self.assertEqual(self.flow.observe(event).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "COMPLETED")
        self.assertEqual(self.ledger.counts(), {})

    def test_scheduler_without_ledger_unchanged(self):
        plain = StoreDispatchScheduler(clock=lambda: self.now)
        self.assertEqual(plain.arm(self.scope, 1).status, "BASELINE_PENDING")
        cohort = StoreCohort(self.scope, 1, self.now,
            (StoreMessageRef("buyer-A", "conversation-A", "old-a"),), source="verified_store_cohort",
            complete=True, message_identity_verified=True, association_verified=True,
            generation_verified=True)
        self.assertEqual(plain.install_baseline(cohort).status, "READY")
        self.assertEqual(plain.observe(self.official()).status, "QUEUED")
        request = plain.next_target(self.scope, 1)
        ticket = plain.focus_complete(request, self.proof(request))
        self.assertEqual(plain.handoff(ticket, self.adapter).status, "DELEGATED")
        plain.complete(ticket, "COMPLETED")
        # 无账本注入：零异常、零副作用

    def test_obligation_survives_scheduler_recreation(self):
        """账本是持久的：调度器实例换代（页面重载/重启语义）不丢义务。"""
        self.assertEqual(self.flow.observe(self.official()).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.proof(request))
        self.assertEqual(self.flow.handoff(ticket, self.adapter).status, "DELEGATED")
        self.flow.complete(ticket, "SKIPPED")
        fresh = StoreDispatchScheduler(clock=lambda: self.now + 60, obligation_ledger=self.ledger)
        rows = {row.conversation_key: row for row in fresh._obligation_ledger.due(now=time.time() + 3600)}
        self.assertIn("conversation-A", rows)


class LedgerSignalRoundTripTests(unittest.TestCase):
    """dispatch 侧信号构造 ↔ 账本校验的契约对齐。"""

    def test_dispatch_signal_shape_is_accepted(self):
        signal = OfficialPendingSignal(
            platform="pinduoduo", shop_id="348438542", conversation_key="conv-1",
            signal_type="official_unreply_panel", observed_at=time.time(),
            message_key="123456", evidence="dispatch")
        ledger = ReplyObligationLedger(Path(tempfile.mkdtemp()) / "ob.sqlite3")
        key = ledger.upsert_signal(signal)
        record = ledger.get(key)
        self.assertEqual(record.platform, "pinduoduo")
        self.assertEqual(record.signal_type, "official_unreply_panel")
        self.assertEqual(record.status, OBLIGATION_STATUS_OPEN)

    def test_card_review_updates_failed_reason_but_preserves_pending_delivery(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as folder:
            ledger = ReplyObligationLedger(Path(folder) / "ob.sqlite3")
            signal = OfficialPendingSignal("pinduoduo", "shop-a", "123", "official_unreply_panel",
                                           now, "456")
            aged = ledger.upsert_signal(signal)
            for offset in range(6):
                self.assertTrue(ledger.mark_attempt(aged, result="failed", now=now + offset,
                                                     message_key=signal.message_key))
            self.assertEqual((ledger.get(aged).status, ledger.get(aged).last_result), ("needs_human", "failed"))
            self.assertFalse(ledger.needs_human(aged, reason=PDD_CONSULTATION_REVIEW_REASON, now=now + 7,
                                                message_key="newer", dispatch_key=""))
            self.assertTrue(ledger.needs_human(aged, reason=PDD_CONSULTATION_REVIEW_REASON, now=now + 7,
                                               message_key=signal.message_key, dispatch_key=""))
            self.assertEqual(ledger.get(aged).attempts, 6)
            self.assertEqual(ledger.get(aged).last_result, PDD_CONSULTATION_REVIEW_REASON)

            guarded = ledger.upsert_signal(replace(signal, conversation_key="124"))
            self.assertTrue(ledger.mark_attempt(guarded, result="sent_unverified", now=now,
                                                 message_key=signal.message_key, dispatch_key="a" * 64))
            self.assertFalse(ledger.needs_human(guarded, reason=PDD_CONSULTATION_REVIEW_REASON, now=now + 7,
                                                message_key=signal.message_key, dispatch_key=""))
            self.assertEqual((ledger.get(guarded).status, ledger.get(guarded).dispatch_key),
                             ("in_flight", "a" * 64))

    def test_stale_in_flight_is_reclaimed_as_due(self):
        """SENT_UNVERIFIED TTL 场景：in_flight 停滞超时后必须重新可规划。"""
        now = time.time()
        ledger = ReplyObligationLedger(Path(tempfile.mkdtemp()) / "ob.sqlite3")
        key = ledger.upsert_signal(OfficialPendingSignal(
            platform="douyin", shop_id="158880699", conversation_key="conv-stale",
            signal_type="session_unread", observed_at=now))
        self.assertTrue(ledger.mark_attempt(key, result="sent", now=now))
        self.assertEqual(ledger.due(now=now + 60), [])
        due = ledger.due(now=now + 901, in_flight_ttl=900.0)
        self.assertEqual([row.obligation_key for row in due], [key])


if __name__ == "__main__":
    unittest.main()
