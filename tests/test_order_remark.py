# -*- coding: utf-8 -*-
"""B-24 订单备注建议器：只读建议+人工提交，无任何写副作用。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.order_remark import (RemarkSuggestion, build_remark_context,
                               suggest_order_remarks)

UNSHIPPED = {"business_status": "待发货", "shipping_status": "未发货"}
SHIPPED = {"business_status": "已发货", "shipping_status": "运输中"}


class OrderRemarkTests(unittest.TestCase):
    def test_address_change_suggestion_with_evidence(self):
        tips = suggest_order_remarks(
            messages=[("customer", "地址填错了，能帮我改地址吗？麻烦了"),
                      ("assistant", "亲，可以的，稍等核对")],
            order=UNSHIPPED, order_id="241108-1")
        self.assertEqual(len(tips), 1)
        tip = tips[0]
        self.assertEqual(tip.scene, "address_change")
        self.assertEqual(tip.order_id, "241108-1")
        self.assertTrue(tip.evidence)
        self.assertTrue(all("地址" in e for e in tip.evidence))
        self.assertIn("人工核实", tip.suggested_text)

    def test_requires_unshipped_scenes_dropped_when_shipped(self):
        tips = suggest_order_remarks(
            messages=[("customer", "催一下发货啊"), ("customer", "地址错了要改")],
            order=SHIPPED)
        self.assertEqual(tips, [])

    def test_shipped_order_still_flags_aftersale_and_complaint(self):
        tips = suggest_order_remarks(
            messages=[("customer", "这质量太差了，我要退款投诉")],
            order=SHIPPED)
        scenes = {t.scene for t in tips}
        self.assertEqual(scenes, {"aftersale", "complaint"})

    def test_no_order_context_gates_unshipped_scenes(self):
        tips = suggest_order_remarks(messages=[("customer", "什么时候发货")])
        self.assertEqual(tips, [])

    def test_non_buyer_rows_ignored(self):
        self.assertEqual(suggest_order_remarks(
            messages=[("assistant", "请说要退款吗"), ("human", "买家说差评")]), [])
        self.assertEqual(suggest_order_remarks(messages=[]), [])

    def test_evidence_capped_and_deduped(self):
        text = "催发货 " * 40
        tips = suggest_order_remarks(messages=[("customer", text)], order=UNSHIPPED)
        self.assertEqual(len(tips), 1)
        self.assertLessEqual(len(tips[0].evidence), 2)
        self.assertTrue(all(len(e) <= 60 for e in tips[0].evidence))

    def test_remark_line_and_context_summary(self):
        tips = suggest_order_remarks(
            messages=[("customer", "你再不处理我就315投诉")], order=SHIPPED)
        self.assertEqual(len(tips), 1)
        self.assertEqual(tips[0].remark_line(), "[投诉倾向] 买家有投诉/差评倾向，请人工跟进安抚")
        summary = build_remark_context(tips)
        self.assertIn("[投诉倾向]", summary)
        self.assertIn("依据：", summary)
        self.assertEqual(build_remark_context([]), "")

    def test_suggestion_is_pure_data(self):
        tip = RemarkSuggestion(scene="s", label="l", suggested_text="t")
        self.assertEqual(tip.remark_line(), "[l] t")


if __name__ == "__main__":
    unittest.main()
