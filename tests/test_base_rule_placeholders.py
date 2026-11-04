# -*- coding: utf-8 -*-
"""基础规则占位符渲染测试（商用冷启动：店铺事实与知识模板分离）。"""
import os
import sys
PROJECT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT)

import unittest

from core.reception_service_profile import render_base_rule_answer

T12 = "我们从{发货地}发货，{发货时效}，默认{默认快递}；具体以订单页物流信息为准。"
T3 = "普通订单{发货时效}；预售按商品页标注时间发；未核实前不承诺具体单号和日期。"
FULL = {"origins": ["广州"], "couriers": ["申通"], "shipping_time": "48小时内发货"}


class BaseRulePlaceholderTest(unittest.TestCase):
    def test_full_profile_matches_legacy_wording(self):
        """配置齐全时渲染结果与原写死答案口径一致（现网行为零变化）。"""
        self.assertEqual(
            render_base_rule_answer(T12, FULL),
            "我们从广州发货，48小时内发货，默认申通；具体以订单页物流信息为准。")
        self.assertEqual(
            render_base_rule_answer(T3, FULL),
            "普通订单48小时内发货；预售按商品页标注时间发；未核实前不承诺具体单号和日期。")

    def test_multiple_origins_joined(self):
        got = render_base_rule_answer(T12, {**FULL, "origins": ["广州", "潮州"]})
        self.assertIn("我们从广州、潮州发货", got)

    def test_missing_fact_fails_closed(self):
        """任一被引用的店铺事实缺失 -> 跳过整条（不输出未核实的承诺）。"""
        self.assertIsNone(render_base_rule_answer(T12, {**FULL, "origins": []}))
        self.assertIsNone(render_base_rule_answer(T12, {**FULL, "couriers": []}))
        self.assertIsNone(render_base_rule_answer(T3, {**FULL, "shipping_time": ""}))
        self.assertIsNone(render_base_rule_answer(T12, None))
        # 与占位符无关的事实缺失不影响不含该占位符的规则
        self.assertEqual(
            render_base_rule_answer("差评威胁转人工处理", {**FULL, "origins": []}),
            "差评威胁转人工处理")

    def test_unknown_placeholder_rejected(self):
        """模板写错的占位符不能原样发给模型。"""
        self.assertIsNone(render_base_rule_answer("补偿{上限}元", FULL))

    def test_rules_without_placeholders_untouched(self):
        self.assertEqual(render_base_rule_answer("先安抚情绪再引导售后", FULL),
                         "先安抚情绪再引导售后")
        self.assertIsNone(render_base_rule_answer("   ", FULL))


if __name__ == "__main__":
    unittest.main()





