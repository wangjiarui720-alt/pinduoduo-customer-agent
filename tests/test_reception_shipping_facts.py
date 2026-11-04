"""原生接待链路：公共发货规则只在对的发货问题时进入提示词。"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from Agent.CustomerAgent.custom.jev_gate import JevVerdict
from core.reception_reply_engine import ReceptionReplyEngine


class ReceptionShippingFactsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = SimpleNamespace(
            initialize=AsyncMock(),
            chat=AsyncMock(return_value=SimpleNamespace(content="现货付款后48小时内发出，默认申通快递。")),
            _client=SimpleNamespace(close=AsyncMock()), _fallback_client=None,
        )
        self.config = SimpleNamespace(validate=Mock(return_value=True))
        self.gate = Mock()
        self.gate.evaluate = AsyncMock(return_value=JevVerdict(
            available=True, intent="logistics", intent_conf=.9,
            can_auto_reply=.9, anger=0., refund_risk=0.))
        self.gate.may_auto_send.return_value = (True, "ok")
        self.engine = ReceptionReplyEngine(
            client_factory=Mock(return_value=self.client),
            config_loader=Mock(return_value=self.config),
            gate_factory=Mock(return_value=self.gate),
            knowledge_loader=Mock(return_value=""),
            instruction_loader=lambda: "简短作答。",
            strategy_resolver=lambda job: None,
            scope_checker=lambda source: SimpleNamespace(allowed=True),
            shop_settings_loader=lambda platform, shop_id: {},
        )
        self.policy = {"origin": "广州", "dispatch_hours": 48,
                       "presale_rule": "按商品页面标注的预售时间发货", "carrier": "申通快递"}

    def _kwargs(self, text):
        return dict(source_text=text, platform="pinduoduo", platform_label="拼多多",
                    shop_id="90001", customer_uid="buyer-1", identity_verified=True,
                    shop_name="店", goods_id="80001")

    async def _prompt_for(self, text):
        with patch("config.get_config", return_value=self.policy):
            result = await self.engine.prepare(**self._kwargs(text))
        self.assertEqual(result["reason"], "ready")
        return self.client.chat.await_args.args[0][0]["content"]

    async def test_shipping_question_gets_public_policy_facts(self):
        prompt = await self._prompt_for("发什么快递，多久能到")
        self.assertIn("公共发货规则", prompt)
        self.assertIn("申通快递", prompt)
        self.assertIn("48小时", prompt)

    async def test_attribute_question_does_not_get_shipping_facts(self):
        prompt = await self._prompt_for("这款什么面料的")
        self.assertNotIn("公共发货规则", prompt)

    async def test_facts_are_marked_as_defaults(self):
        prompt = await self._prompt_for("包邮吗")
        self.assertIn("本店默认值", prompt)


if __name__ == "__main__":
    unittest.main()
