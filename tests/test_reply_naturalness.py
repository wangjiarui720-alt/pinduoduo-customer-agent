import unittest

from Agent.CustomerAgent.custom.message_builder import MessageBuilder
from Agent.CustomerAgent.custom.reply_style import build_reply_style_guidance
from core.after_sales_agent import assess_after_sales, build_safe_reply
from Agent.CustomerAgent.custom.customer_agent import CustomerAgent


class ReplyNaturalnessTests(unittest.TestCase):
    def test_style_guidance_uses_turn_context_without_exposing_internal_terms(self):
        guidance = build_reply_style_guidance(
            "怎么还没发货，我等着用",
            [
                {"role": "user", "content": "前面问过发货时间了"},
                {"role": "assistant", "content": "现货48小时内发出。"},
            ],
        )
        self.assertIn("不满或售后情绪", guidance)
        self.assertIn("最近已发出的客服话术", guidance)
        self.assertNotIn("JSON", guidance.split("最近已发出的", 1)[-1])

    def test_style_guidance_reads_intent_first_and_shows_a_register_example(self):
        guidance = build_reply_style_guidance("怎么还没发货，我等着用")
        self.assertIn("真正要什么", guidance)
        self.assertIn("示例只示范语气和句式", guidance)
        self.assertIn("生硬", guidance)
        self.assertIn("简洁", guidance)
        # Brevity wins over embellishment: the block must not invite padding.
        self.assertIn("一到两句就收住", guidance)
        self.assertIn("以商家要求为准", guidance)
        self.assertNotIn("再补充一个有用信息", guidance)

    def test_style_guidance_does_not_treat_which_as_greeting(self):
        guidance = build_reply_style_guidance("which颜色有货")
        self.assertNotIn("本轮是问候或试探", guidance)

    def test_inventory_phrase_does_not_treat_zai_bu_zai_as_greeting(self):
        guidance = build_reply_style_guidance("黑色在不在货")
        self.assertNotIn("本轮是问候或试探", guidance)
        self.assertNotIn("想了解商品、发货还是售后", CustomerAgent._fallback_reply({"query": "黑色在不在货"}))

    def test_builder_places_natural_style_after_legacy_config(self):
        builder = MessageBuilder()
        messages = builder.build_messages(
            "你好",
            [{"role": "assistant", "content": "亲，有问题可以咨询。"}],
            {"shop_id": "shop-1", "user_id": "u-1", "recipient_uid": "b-1"},
        )
        system = messages[0]["content"]
        self.assertIn("【回复表达基线】", system)
        self.assertIn("【真人化回复规范】", system)
        self.assertIn("最近已发出的客服话术", system)

    def test_after_sales_reply_asks_for_actionable_detail(self):
        result = assess_after_sales("衣服有瑕疵")
        self.assertIn("拍张照", result.reply_draft)
        self.assertIn("换货或补发", result.reply_draft)
        self.assertNotIn("赔偿", result.reply_draft)

    def test_safe_reply_does_not_approve_unchecked_refund_or_claim_a_record(self):
        refund = build_safe_reply("我要退款")
        complaint = build_safe_reply("投诉你们")
        self.assertNotIn("可以的", refund)
        self.assertNotIn("问题我已记下", complaint)

    def test_safe_reply_covers_common_presale_intents(self):
        self.assertIn("库存", build_safe_reply("能拍下吗"))
        self.assertIn("售价", build_safe_reply("多少钱"))
        self.assertIn("实拍", build_safe_reply("能发张实拍图吗"))

    def test_order_tracking_queries_get_actionable_reply(self):
        """查订单/物流进度 → 给出核实路径，不再落到“您想了解哪方面”兜底。"""
        order_reply = build_safe_reply("请帮我查一下订单")
        self.assertIn("订单号", order_reply)
        self.assertIn("物流", order_reply)
        self.assertNotIn("想了解", order_reply)
        tracking_reply = build_safe_reply("我的快递到哪了")
        self.assertNotIn("想了解", tracking_reply)
        self.assertTrue("物流" in tracking_reply or "订单号" in tracking_reply)

    def test_final_fallback_offers_natural_options(self):
        """无法识别意图时给出自然、可行动的选项，而非机械枚举话术。"""
        reply = build_safe_reply("嗯嗯好的")
        self.assertIn("①", reply)
        self.assertNotIn("我按您问的答复您", reply)

    def test_english_greeting_matching_is_not_substring_based(self):
        self.assertNotIn("想了解商品、发货还是售后", build_safe_reply("which颜色有货"))
        self.assertNotIn("请问想了解哪方面", CustomerAgent._fallback_reply({"query": "which颜色有货"}))

    def test_blocked_reply_keeps_context_and_avoids_empty_delay(self):
        self.assertIn("物流", build_safe_reply("快递怎么还没到"))
        self.assertIn("售后", build_safe_reply("我要退款"))
        self.assertNotIn("稍等片刻", build_safe_reply("能发张实拍图吗"))

    def test_shipping_facts_survive_safe_fallback_and_refund_takes_priority(self):
        self.assertIn("广州", build_safe_reply("哪里发货"))
        self.assertIn("48小时", build_safe_reply("多久发货"))
        self.assertIn("申通", build_safe_reply("发什么快递"))
        refund_reply = build_safe_reply("快递没到，我要退款")
        self.assertIn("申请售后", refund_reply)
        self.assertNotIn("选质量问题", refund_reply)

    def test_goods_card_turn_does_not_ask_for_the_same_link_again(self):
        merged = (
            "上一条客户问题：什么材质\n"
            "商品卡片：商品：【配腰带】法式衬衫，商品ID：932751476312，价格：21.9"
        )
        reply = build_safe_reply(merged)
        self.assertIn("涤纶（聚酯纤维）", reply)
        self.assertIn("详情页", reply)
        self.assertNotIn("发下商品链接", reply)

    def test_goods_card_price_is_used_when_available(self):
        reply = build_safe_reply("商品卡片：商品：T恤，商品ID：123，价格：19.9\n客户消息：多少钱")
        self.assertIn("19.9", reply)
        self.assertNotIn("发我商品链接", reply)

    def test_recent_card_does_not_override_a_later_thanks(self):
        reply = CustomerAgent._fallback_reply(
            {
                "query": "谢谢",
                "_recent_card_context": ["商品卡片：商品：T恤，商品ID：123，价格：19.9"],
            }
        )
        self.assertIn("不客气", reply)
        self.assertNotIn("面料成分", reply)

    def test_followup_material_uses_recent_card_context(self):
        reply = build_safe_reply(
            "这是什么材质",
            recent_context=[
                "商品卡片：商品：【配腰带】法式气质衬衫，商品ID：932751476312，价格：21.9"
            ],
        )
        self.assertIn("配腰带", reply)
        self.assertIn("涤纶（聚酯纤维）", reply)
        self.assertNotIn("发下商品链接", reply)

    def test_customer_fallback_keeps_recent_card_context(self):
        reply = CustomerAgent._fallback_reply(
            {
                "query": "这是什么材质",
                "_recent_card_context": [
                    "商品卡片：商品：法式衬衫，商品ID：932751476312"
                ],
            }
        )
        self.assertIn("法式衬衫", reply)
        self.assertNotIn("商品链接", reply)

    def test_fallback_reply_adapts_to_query(self):
        self.assertEqual(
            CustomerAgent._fallback_reply({"query": "你好"}),
            "你好，请问想了解哪方面呢？",
        )
        self.assertIn("售后", CustomerAgent._fallback_reply({"query": "我要退款"}))
        self.assertNotIn("稍等片刻", CustomerAgent._fallback_reply({"query": "我想问一下"}))

    def test_connectivity_probe_gets_explicit_ack(self):
        self.assertEqual(
            CustomerAgent._fallback_reply({"query": "测试同步123"}),
            "收到啦，测试消息已进来。",
        )


if __name__ == "__main__":
    unittest.main()
