import json
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from Decision.models import AgentActionLog, CustomerIdentity, CustomerProfile, CustomerState, CustomerStatusHistory, DecisionEvent, DecisionInputObservation
from Decision.service import DecisionService, classify
from Decision.analysis import connect_read_only, load_recent, summarize


class DecisionShadowTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.service = DecisionService(engine)

    def test_exact_identity_is_scoped_by_shop_and_idempotent(self):
        first = self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="b1",
                                     text="这件有货吗", message_id="m1")
        self.assertEqual(first, self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="b1",
                                                      text="这件有货吗", message_id="m1"))
        self.service.observe(channel="pinduoduo", shop_id="s2", buyer_id="b1",
                             text="这件有货吗", message_id="m1")
        with self.service.sessions() as session:
            self.assertEqual(len(session.scalars(select(CustomerIdentity)).all()), 2)
            self.assertEqual(len(session.scalars(select(CustomerProfile)).all()), 2)
            self.assertEqual(len(session.scalars(select(DecisionEvent)).all()), 2)

    def test_missing_identity_does_not_create_profile(self):
        self.assertIsNone(self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="", text="退款"))
        with self.service.sessions() as session:
            self.assertEqual(len(session.scalars(select(CustomerProfile)).all()), 0)

    def test_no_order_is_inferred_and_risk_does_not_auto_resolve(self):
        self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="b1",
                             text="这单我要给差评", message_id="m1")
        self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="b1",
                             text="在吗", message_id="m2")
        with self.service.sessions() as session:
            events = session.scalars(select(DecisionEvent).order_by(DecisionEvent.id)).all()
            self.assertEqual([e.category for e in events], ["review_risk", "normal_inquiry"])
            self.assertEqual(session.scalar(select(CustomerState)).status, "review_risk")
            self.assertIsNone(session.scalar(select(CustomerState)).active_order_id)
            self.assertEqual(len(session.scalars(select(CustomerStatusHistory)).all()), 1)
            self.assertIsNone(json.loads(session.scalar(select(AgentActionLog)).input_snapshot_json)["order_id"])

    def test_result_records_real_send_and_fallback(self):
        event = self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="b1",
                                     text="退货", message_id="m1")
        self.service.record_result(event, sent=False)
        self.service.record_result(event, sent=True, fallback=True, fallback_reason="primary_send_failed")
        with self.service.sessions() as session:
            log = session.scalar(select(AgentActionLog))
            self.assertEqual(log.execution_status, "executed")
            self.assertEqual(log.result_code, "fallback_sent")
            self.assertEqual(log.cost_amount_cents, None)
            observation = session.get(DecisionInputObservation, event)
            self.assertEqual(observation.message_text, "退货")
            self.assertEqual(observation.fallback_reason, "primary_send_failed")

    def test_classification_keeps_risk_tag_with_primary_intent(self):
        result = classify("衣服坏了，我要投诉并给差评")
        self.assertEqual(result.category, "review_risk")
        self.assertEqual(set(result.risk_tags), {"review_risk", "complaint_risk"})
        self.assertGreater(result.confidence, 0)

    def test_jev_local_shadow_is_logged_without_execution(self):
        event = self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="b1",
                                     text="我要投诉", message_id="m1")
        with self.service.sessions() as session:
            logs = session.scalars(select(AgentActionLog).where(AgentActionLog.source_event_id == event)).all()
            shadow = next(log for log in logs if log.agent_name == "jev_local_shadow")
            decision = json.loads(shadow.decision_json)
            self.assertEqual(decision["provider"], "local_rules")
            self.assertEqual(decision["execution_mode"], "shadow")
            self.assertEqual(shadow.requested_action, "transfer_after_sales_human")
            self.assertEqual(shadow.execution_status, "suggested")
            self.assertIsNone(shadow.executed_action)
        self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="b1",
                             text="我要投诉", message_id="m1")
        with self.service.sessions() as session:
            self.assertEqual(len(session.scalars(select(AgentActionLog).where(
                AgentActionLog.action_id == event + ":jev_shadow")).all()), 1)

    def test_recent_analysis_requires_human_labels_for_accuracy(self):
        event = self.service.observe(channel="pinduoduo", shop_id="s1", buyer_id="b1",
                                     text="我要投诉", message_id="m1")
        with self.service.sessions() as session:
            # analysis uses read-only sqlite3 against files; this synthetic test checks
            # the same row shape and statistics without exporting customer content.
            decision = session.scalar(select(DecisionEvent))
            action = session.scalar(select(AgentActionLog))
            observation = session.scalar(select(DecisionInputObservation))
            rows = [{
                "event_id": event, "category": decision.category,
                "fallback_reason": observation.fallback_reason,
                "result_code": action.result_code,
                "execution_status": action.execution_status,
                "message_text": observation.message_text,
            }]
        self.assertIsNone(summarize(rows)["sample_accuracy"])
        self.assertEqual(summarize(rows, {event: "complaint"})["sample_accuracy"], 1.0)

if __name__ == "__main__":
    unittest.main()
