"""Send-first risk review: high-risk replies still send, then queue for review.

The engine keeps its safety contract (risk_handoff => may_auto_send False). The
native core deliberately overrides only that one reason: the candidate already
passed identity, knowledge and action-claim gates, so silence hurts the buyer
more than the reply. Rule-configured handoff (human_handoff) still holds.
"""
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot, SendAdapterResult
from core.reception_risk_review import RiskReviewStore
from core.reception_reply_strategies import (ReceptionReplyStrategyResolver,
                                             ReceptionReplyStrategyStore)


class RiskReviewStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "reviews.json"
        self.store = RiskReviewStore(self.path)

    def test_append_list_and_mark_done(self):
        self.assertEqual(self.store.pending_count(), 0)
        self.assertTrue(self.store.append({"key": "k1", "platform": "douyin", "shop_id": "90001",
                                           "session_id": "s", "customer_uid": "c",
                                           "source_text": "我要投诉你们", "reply_text": "回复",
                                           "send_status": "SENT"}))
        self.assertEqual(self.store.pending_count(), 1)
        item = self.store.list_items("pending")[0]
        self.assertEqual((item["key"], item["status"], item["send_status"]), ("k1", "pending", "SENT"))
        self.assertGreater(item["sent_at"], 0)
        self.assertTrue(self.store.mark_done("k1"))
        self.assertEqual(self.store.pending_count(), 0)
        self.assertEqual(len(self.store.list_items()), 1)
        self.assertFalse(self.store.mark_done("k1"))  # already done

    def test_duplicate_key_replaces_and_invalid_records_are_rejected(self):
        self.store.append({"key": "k1", "source_text": "第一次", "reply_text": "r1"})
        self.store.append({"key": "k1", "source_text": "第二次", "reply_text": "r2"})
        items = self.store.list_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_text"], "第二次")
        self.assertFalse(self.store.append({"key": "  "}))
        self.assertFalse(self.store.append("not-a-mapping"))
        self.assertEqual(len(self.store.list_items()), 1)


class SendFirstRiskReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "ledger.db"
        self.review_path = Path(self.folder.name) / "reviews.json"
        self.engine = self._engine({"text": "先回复再复核", "jev_available": True,
                                    "may_auto_send": True, "reason": "ready"})
        self.flow = ReceptionAutoReply(ledger_path=self.path, reply_engine=self.engine,
                                       clock=lambda: 1000.0, risk_review_path=self.review_path)
        self.reviews = RiskReviewStore(self.review_path)

    @staticmethod
    def _engine(result):
        async def engine(job):
            return result
        return engine

    def snapshot(self, **changes):
        base = ReceptionSnapshot(platform="douyin", session_id="session-risk", shop_id="90001",
            operator_id="operator-1", customer_uid="customer-1", conversation_id="conversation-1",
            message_id="baseline-risk", source_text="baseline", page_epoch=1, observed_at=1000.0,
            identity_verified=True, direction="incoming", is_latest=True, is_unreplied=True,
            page_ready=True, observation_complete=True)
        return replace(base, **changes)

    async def prepared(self, **changes):
        self.flow.set_enabled("session-risk", True)
        self.assertIsNone(self.flow.observe(self.snapshot()))
        current = self.snapshot(**{"message_id": "new-risk-message",
                                   "source_text": "我要投诉你们", **changes})
        job = self.flow.observe(current)
        self.assertIsNotNone(job)
        return await self.flow.prepare(job), current

    async def test_risk_handoff_still_sends_and_flags_review(self):
        self.engine = self._engine({"text": "您先别急，说下订单号我马上核实。",
                                    "jev_available": True, "may_auto_send": False,
                                    "reason": "risk_handoff"})
        self.flow.reply_engine = self.engine
        prepared, _ = await self.prepared()
        self.assertEqual(prepared.status, "PREPARED")
        self.assertTrue(prepared.may_auto_send)
        self.assertEqual(prepared.reason, "risk_handoff")
        self.assertTrue(prepared.risk_review)

    async def test_rule_configured_handoff_and_other_reasons_still_hold(self):
        for reason in ("human_handoff", "policy_rejected", "unverified_action_claim"):
            with self.subTest(reason=reason):
                ledger = self.path.with_name(f"ledger-{reason}.db")
                self.flow = ReceptionAutoReply(ledger_path=ledger,
                                               reply_engine=self._engine({"text": "候选文案",
                                                                          "jev_available": True,
                                                                          "may_auto_send": False,
                                                                          "reason": reason}),
                                               clock=lambda: 1000.0,
                                               risk_review_path=self.review_path)
                prepared, _ = await self.prepared()
                self.assertEqual(prepared.status, "DRAFT_REVIEW")
                self.assertFalse(prepared.may_auto_send)
                self.assertFalse(prepared.risk_review)
                self.assertEqual(prepared.reason, reason)

    async def test_confirmed_send_queues_review_and_cancelled_send_does_not(self):
        async def confirm_flow(message_id):
            prepared, current = await self.prepared(message_id=message_id)
            reservation = self.flow.reserve_send(prepared, current)
            self.assertTrue(reservation.risk_review)
            return self.flow.complete_send(reservation, SendAdapterResult(
                status="SENT", reservation_id=reservation.reservation_id,
                platform_confirmed=True, outgoing_message_id="mid-1", side_effect_started=True))

        self.engine = self._engine({"text": "您先别急，说下订单号我马上核实。",
                                    "jev_available": True, "may_auto_send": False,
                                    "reason": "risk_handoff"})
        self.flow.reply_engine = self.engine
        outcome = await confirm_flow("msg-confirmed")
        self.assertEqual(outcome.status, "SENT")
        items = self.reviews.list_items("pending")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_text"], "我要投诉你们")
        self.assertEqual(items[0]["reply_text"], "您先别急，说下订单号我马上核实。")
        self.assertEqual(items[0]["send_status"], "SENT")

        prepared, current = await self.prepared(message_id="msg-cancelled")
        reservation = self.flow.reserve_send(prepared, current)
        outcome = self.flow.complete_send(reservation, SendAdapterResult(
            status="NOT_SENT", reservation_id=reservation.reservation_id, side_effect_started=False))
        self.assertEqual(outcome.status, "CANCELLED")
        self.assertEqual(self.reviews.pending_count(), 1)  # nothing new queued


class ReviewRuleLearningTests(unittest.TestCase):
    def test_saved_rule_hits_similar_buyer_message(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = ReceptionReplyStrategyStore(Path(folder.name) / "rules.json")
        # Exactly what the review dialog saves from a reviewed high-risk reply.
        store.save_rule({"id": uuid.uuid4().hex, "name": "复核沉淀 1102", "enabled": True,
                         "platform": "douyin", "shop_id": "", "keywords": ["投诉", "退款"],
                         "excluded_keywords": [], "priority": 0,
                         "reply": "您先别急，说下订单号我马上核实。",
                         "direct_reply": False, "goods_ids": [], "match_mode": "contains",
                         "turn_scope": "any", "handoff": False})
        resolver = ReceptionReplyStrategyResolver(store)
        snapshot = SimpleNamespace(identity_verified=True, platform="douyin", shop_id="90001",
                                   source_text="再不处理我就投诉了，必须给我退款", history=())
        matched = resolver(SimpleNamespace(snapshot=snapshot))
        self.assertIsNotNone(matched)
        self.assertEqual(matched["reference_reply"], "您先别急，说下订单号我马上核实。")
        self.assertFalse(matched["handoff"])


if __name__ == "__main__":
    unittest.main()
