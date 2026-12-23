"""Two owned targets through the real engine/gate with synthetic providers.

No production knowledge database, real API, WebEngine profile or platform is
accessed. The actual store controller, core, engine and JevGate remain in use.
"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from Agent.CustomerAgent.custom.jev_gate import JevGate
from core.reception_reply_engine import ReceptionReplyEngine
from core.reception_store_dispatch import StoreFocusProof
from ui.reception_production import ProductionNativeAutoReplyController
from tests import test_reception_store_production as fixtures
from tests import test_reception_continuous_reply as providers


class ReceptionStoreEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionStoreProductionTests.setUpClass()

    def test_two_customers_generate_then_pass_real_gate_and_confirm_without_qa_permit(self):
        flow = fixtures.ReceptionStoreProductionTests("test_default_off_no_selected_pump_and_forged_ticket_never_admitted")
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        stages, requests, verdicts, closed = [], [], [], []
        config = SimpleNamespace(model_name="deepseek-chat", validate=Mock(return_value=True))
        client = Mock(side_effect=lambda cfg: providers.FakeDeepSeekClient(cfg, stages, requests, closed))
        gate_client = providers.FakeJevDecisionClient(stages, verdicts)
        engine = ReceptionReplyEngine(client_factory=client, config_loader=lambda: config,
            gate_factory=lambda: JevGate(client=gate_client),
            knowledge_loader=lambda *_: providers.KNOWLEDGE,
            instruction_loader=lambda: "只使用已核实的合成商品事实。",
            strategy_resolver=lambda _: None, scope_checker=lambda _: SimpleNamespace(allowed=True),
            shop_settings_loader=lambda *_: {})
        flow.fixture.core.reply_engine = engine
        sid = flow.fixture.sid

        def frame(name, target, index, outgoing=None):
            raw = flow.raw(name, target, outgoing=outgoing)
            for message in raw["messages"]:
                if message["message_id"] == name:
                    message["text"] = providers.QUESTIONS[index]
            raw["latest_inbound"]["text"] = providers.QUESTIONS[index]
            raw["baseline"]["latest_inbound_text"] = providers.QUESTIONS[index]
            return raw

        for index, target in enumerate(("A", "B")):
            name = "synthetic-official-inbound-" + target
            flow.enqueue(name, target)
            request = flow.scheduler.next_target(flow.scope, 1)
            ticket = flow.scheduler.focus_complete(request, StoreFocusProof(flow.scope, 1,
                request.event.message, flow.fixture.now, account_verified=True, association_verified=True,
                page_ready=True, observation_complete=True, composer_empty=True, attachments_present=False,
                at_latest=True, is_unreplied=True, manual=False))
            self.assertEqual(flow.scheduler.handoff(ticket, flow.controller).status, "DELEGATED")
            data, _ = ProductionNativeAutoReplyController._snapshot(flow.controller, sid, frame(name, target, index))
            self.assertEqual(data["diagnostics"], [])
            flow.fixture.transport.respond(sid, frame(name, target, index))
            try:
                flow.wait_prepared()
            except AssertionError:
                outcome = flow.fixture.core.last_outcomes.get(sid)
                self.fail(str({"status": getattr(outcome, "status", None),
                    "reason": getattr(outcome, "reason", None), "model_calls": client.call_count,
                    "model_requests": len(requests), "gate_calls": len(verdicts),
                    "scheduler": flow.scheduler.metadata(flow.scope)}))
            self.assertEqual(len(verdicts), index + 1)
            self.assertEqual(len(flow.fixture.transport.sends), index)
            self.assertEqual(verdicts[-1].splitlines()[1], f"候选回复：{providers.CANDIDATES[index]}")
            self.assertNotIn("synthetic_private_reasoning", verdicts[-1])
            flow.fixture.transport.respond(sid, frame(name, target, index))
            self.assertEqual(len(flow.fixture.transport.sends), index + 1)
            flow.fixture.transport.respond(sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
            self.assertTrue(flow.scheduler.metadata(flow.scope)["in_flight"])
            flow.controller.tick()
            flow.fixture.transport.respond(sid, frame(name, target, index, providers.CANDIDATES[index]))
            flow.wait_idle()
            self.assertFalse(flow.scheduler.metadata(flow.scope)["in_flight"])
            self.assertTrue(flow.controller.is_enabled(sid))
        self.assertEqual(client.call_count, 2)
        self.assertEqual(len(closed), 2)
        for request in verdicts:
            _, marker, policy = request.partition("\n策略：")
            self.assertTrue(marker)
            self.assertIn(providers.KNOWLEDGE, policy)
        self.assertFalse(any(path.suffix == ".used" or "permit" in path.name.casefold()
                             for path in flow.fixture.folder.rglob("*")))


if __name__ == "__main__":
    unittest.main()
