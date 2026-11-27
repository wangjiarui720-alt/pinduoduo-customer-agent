# -*- coding: utf-8 -*-
"""强制回复闭环：dispatch 终止分支 ↔ 义务账本集成测试（纯核心，无 Qt）。"""

import tempfile
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import (StoreCohort, StoreDispatchScheduler,
    StoreFocusProof, StoreInboundEvent, StoreMessageRef, StorePendingCandidate)
from core.reception_reply_obligation import (
    OBLIGATION_STATUS_COMPLETED, OBLIGATION_STATUS_OPEN,
    OfficialPendingSignal, ReplyObligationLedger)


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

    def test_cancelled_on_pause_keeps_obligation_open(self):
        self.assertEqual(self.flow.observe(self.official()).status, "QUEUED")
        # 显式触发暂停（页面身份失效语义）：队列排空 CANCELLED，义务保持 open
        state = self.flow._shops[(self.scope.platform, self.scope.shop_id)]
        self.flow._pause(state, "ACCOUNT_UNVERIFIED")
        rows = self.obligations()
        self.assertIn("conversation-A", rows)
        self.assertEqual(rows["conversation-A"].attempts, 0)

    def test_focus_deadline_failure_keeps_obligation_open(self):
        from core.reception_store_dispatch import StoreFocusFailure
        self.assertEqual(self.flow.observe(self.official()).status, "QUEUED")
        request = self.flow.next_target(self.scope, 1)
        self.assertIsNotNone(request)
        # 聚焦 deadline 失败：PENDING_PROOF_EXPIRED + 义务持久留痕（REPLAN）
        self.now = request.expires_at + 1.0
        self.assertIsNone(self.flow.focus_complete(request, StoreFocusFailure(request, "DEADLINE_EXPIRED")))
        rows = self.obligations()
        self.assertIn("conversation-A", rows)
        self.assertEqual(rows["conversation-A"].signal_type, "official_unreply_panel")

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
