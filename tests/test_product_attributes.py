"""商品属性（尺码数值/材质工艺/配件服务）事实注入：模块单测 + 原生链路集成。"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from Agent.CustomerAgent.custom.jev_gate import JevVerdict
from core.product_attributes import (
    DEFAULT_PRODUCT_ATTRIBUTES,
    get_product_attributes,
    product_attribute_facts,
)
from core.reception_reply_engine import ReceptionReplyEngine


class ProductAttributesModuleTests(unittest.TestCase):
    def test_missing_or_non_dict_config_returns_empty_defaults(self):
        self.assertEqual(get_product_attributes(None), DEFAULT_PRODUCT_ATTRIBUTES)
        self.assertEqual(get_product_attributes("nope"), DEFAULT_PRODUCT_ATTRIBUTES)

    def test_size_keyword_injects_size_note_only(self):
        attrs = {"size_note": "S码衣长65cm胸围92cm", "material_note": "不易起球", "accessory_note": "配别针"}
        facts = product_attribute_facts("S码衣长是多少", attrs)
        self.assertIn("尺码数值", facts)
        self.assertIn("S码衣长65cm", facts)
        self.assertNotIn("材质工艺", facts)
        self.assertNotIn("配件服务", facts)

    def test_material_keyword_injects_material_note(self):
        attrs = {"size_note": "", "material_note": "不易起球，微弹", "accessory_note": ""}
        facts = product_attribute_facts("这个会起球吗", attrs)
        self.assertIn("材质工艺", facts)
        self.assertIn("不易起球", facts)

    def test_accessory_keyword_injects_accessory_note(self):
        attrs = {"size_note": "", "material_note": "", "accessory_note": "送备用扣和别针"}
        facts = product_attribute_facts("有配别针吗", attrs)
        self.assertIn("配件服务", facts)
        self.assertIn("别针", facts)

    def test_multiple_keywords_inject_multiple_fields(self):
        attrs = {"size_note": "M码胸围96cm", "material_note": "不加绒", "accessory_note": ""}
        facts = product_attribute_facts("M码胸围多少，加绒吗", attrs)
        self.assertIn("尺码数值", facts)
        self.assertIn("材质工艺", facts)
        self.assertNotIn("配件服务", facts)

    def test_empty_field_not_injected_even_when_keyword_matches(self):
        attrs = {"size_note": "", "material_note": "", "accessory_note": ""}
        self.assertEqual(product_attribute_facts("衣长多少", attrs), "")

    def test_unrelated_question_returns_empty(self):
        attrs = {"size_note": "S码衣长65cm", "material_note": "微弹", "accessory_note": "别针"}
        self.assertEqual(product_attribute_facts("什么时候发货", attrs), "")

    def test_fabric_and_shipping_not_triggered(self):
        # 面料（涤纶兜底）与发货（shipping_policy）不在本模块职责内，不触发。
        attrs = {"size_note": "S码衣长65cm", "material_note": "微弹", "accessory_note": "别针"}
        self.assertEqual(product_attribute_facts("什么面料", attrs), "")
        self.assertEqual(product_attribute_facts("包邮吗", attrs), "")

    def test_whitespace_only_value_stripped_to_empty(self):
        self.assertEqual(get_product_attributes({"size_note": "   ", "material_note": "微弹"})["size_note"], "")


class ReceptionProductFactsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = SimpleNamespace(
            initialize=AsyncMock(),
            chat=AsyncMock(return_value=SimpleNamespace(content="S码衣长约65cm，胸围约92cm。")),
            _client=SimpleNamespace(close=AsyncMock()), _fallback_client=None,
        )
        self.config = SimpleNamespace(validate=Mock(return_value=True))
        self.gate = Mock()
        self.gate.evaluate = AsyncMock(return_value=JevVerdict(
            available=True, intent="product", intent_conf=.9,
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
        self.shipping = {"origin": "广州", "dispatch_hours": 48,
                         "presale_rule": "按商品页面标注的预售时间发货", "carrier": "申通快递"}
        self.product = {"size_note": "S码衣长65cm胸围92cm", "material_note": "不易起球", "accessory_note": ""}
        self.config_side_effect = Mock(side_effect=lambda key, default=None: {
            "shipping_policy": self.shipping, "product_attributes": self.product,
        }.get(key, default))

    def _kwargs(self, text):
        return dict(source_text=text, platform="pinduoduo", platform_label="拼多多",
                    shop_id="90001", customer_uid="buyer-1", identity_verified=True,
                    shop_name="店", goods_id="80001")

    async def _prompt_for(self, text):
        with patch("config.get_config", self.config_side_effect):
            result = await self.engine.prepare(**self._kwargs(text))
        self.assertEqual(result["reason"], "ready")
        return self.client.chat.await_args.args[0][0]["content"]

    async def test_size_question_gets_product_attribute_facts(self):
        prompt = await self._prompt_for("S码衣长是多少")
        self.assertIn("本店商品属性", prompt)
        self.assertIn("S码衣长65cm", prompt)

    async def test_material_question_gets_product_attribute_facts(self):
        prompt = await self._prompt_for("这个会起球吗")
        self.assertIn("不易起球", prompt)

    async def test_shipping_question_does_not_get_product_attribute_facts(self):
        prompt = await self._prompt_for("发什么快递")
        self.assertNotIn("本店商品属性", prompt)

    async def test_empty_product_config_injects_nothing(self):
        with patch("config.get_config", Mock(side_effect=lambda key, default=None: {
                "shipping_policy": self.shipping, "product_attributes": {},
        }.get(key, default))):
            result = await self.engine.prepare(**self._kwargs("衣长多少"))
        self.assertEqual(result["reason"], "ready")
        self.assertNotIn("本店商品属性", self.client.chat.await_args.args[0][0]["content"])


if __name__ == "__main__":
    unittest.main()
