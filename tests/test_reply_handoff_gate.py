"""High-risk handoff and rule handoff inside the native reply engine.

Neither path performs a platform transfer: they only stop the automatic send
and keep the candidate as a draft for a human. A reply that claims an
unperformed action must still be blocked.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from core.reception_reply_engine import ReceptionReplyEngine


class _Verdict:
    def __init__(self, available=True, summary="jve advice"):
        self.available = available
        self.summary = summary


class HandoffGateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = SimpleNamespace(
            initialize=AsyncMock(),
            chat=AsyncMock(return_value=SimpleNamespace(content="已收到，我帮您核实后回复。")),
            _client=SimpleNamespace(close=AsyncMock()), _fallback_client=None)
        self.gate = Mock()
        self.gate.evaluate = AsyncMock(return_value=_Verdict())
        self.engine = ReceptionReplyEngine(
            client_factory=Mock(return_value=self.client),
            config_loader=Mock(return_value=SimpleNamespace(validate=Mock(return_value=True))),
            gate_factory=Mock(return_value=self.gate),
            knowledge_loader=Mock(return_value="本店商品事实：短袖。"),
            instruction_loader=lambda: "答复自然简短。",
            strategy_resolver=lambda job: None,
            scope_checker=lambda source: SimpleNamespace(allowed=True),
            shop_settings_loader=lambda platform, shop_id: {})
        self.kwargs = dict(source_text="这款是长袖还是短袖？", platform="pinduoduo",
                           platform_label="拼多多", shop_id="90001", customer_uid="buyer-1",
                           identity_verified=True, shop_name="店", goods_id="80001")

    def _risk(self, allowed):
        return Mock(return_value=SimpleNamespace(allowed=allowed, reason="test"))

    async def test_high_risk_holds_the_candidate_without_sending(self):
        engine = ReceptionReplyEngine(**{**self._inject(), "risk_checker": self._risk(False)})
        result = await engine.prepare(**self.kwargs)
        self.assertFalse(result["may_auto_send"])
        self.assertEqual(result["reason"], "risk_handoff")
        self.assertIs(result["handoff"], True)
        self.assertTrue(result["text"].strip())

    async def test_handoff_wins_over_the_action_claim_check_and_still_never_sends(self):
        engine = ReceptionReplyEngine(**{**self._inject(), "risk_checker": self._risk(True)})
        result = await engine.prepare(**self.kwargs, strategy_handoff=True,
                                      direct_reply="已为您转人工，请稍等。")
        self.assertFalse(result["may_auto_send"])
        self.assertIn(result["reason"], {"human_handoff", "unverified_action_claim"})

    async def test_unperformed_action_claim_is_blocked_even_without_handoff(self):
        engine = ReceptionReplyEngine(**{**self._inject(), "risk_checker": self._risk(True)})
        result = await engine.prepare(**self.kwargs, direct_reply="已为您转人工，请稍等。")
        self.assertFalse(result["may_auto_send"])
        self.assertEqual(result["reason"], "unverified_action_claim")

    async def test_rule_handoff_keeps_a_draft_and_records_the_rule(self):
        engine = ReceptionReplyEngine(**{**self._inject(), "risk_checker": self._risk(True)})
        result = await engine.prepare(**self.kwargs, strategy_handoff=True, matched_rule="rule-1:投诉处理",
                                      direct_reply="您的问题我已记录，会尽快为您处理。")
        self.assertFalse(result["may_auto_send"])
        self.assertEqual(result["reason"], "human_handoff")
        self.assertIs(result["handoff"], True)
        self.assertEqual(result["matched_rule"], "rule-1:投诉处理")
        self.assertIn("rule=rule-1:投诉处理", result["verdict_summary"])

    async def test_no_risk_and_no_rule_still_sends(self):
        engine = ReceptionReplyEngine(**{**self._inject(), "risk_checker": self._risk(True)})
        result = await engine.prepare(**self.kwargs)
        self.assertTrue(result["may_auto_send"])
        self.assertEqual(result["reason"], "ready")
        self.assertIs(result["handoff"], False)

    async def test_unreadable_risk_configuration_falls_back_to_holding(self):
        def broken(_):
            raise RuntimeError("config unavailable")
        engine = ReceptionReplyEngine(**{**self._inject(), "risk_checker": broken})
        result = await engine.prepare(**self.kwargs)
        self.assertFalse(result["may_auto_send"])
        self.assertEqual(result["reason"], "risk_handoff")

    def _inject(self):
        return dict(client_factory=Mock(return_value=self.client),
                    config_loader=Mock(return_value=SimpleNamespace(validate=Mock(return_value=True))),
                    gate_factory=Mock(return_value=self.gate),
                    knowledge_loader=Mock(return_value="本店商品事实：短袖。"),
                    instruction_loader=lambda: "答复自然简短。",
                    strategy_resolver=lambda job: None,
                    scope_checker=lambda source: SimpleNamespace(allowed=True),
                    shop_settings_loader=lambda platform, shop_id: {})


if __name__ == "__main__":
    unittest.main()
