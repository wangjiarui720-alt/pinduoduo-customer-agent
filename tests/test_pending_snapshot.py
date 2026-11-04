# -*- coding: utf-8 -*-
"""平台侧待回复积压快照解析测试。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.comfort_metrics import parse_pending_panel


PAGE_A = """今日接待
待办任务 · 0
待回复
**
[纠纷预警，请立即跟进]
昨天
转移会话
加载更多会话
3分钟人工回复率
"""

PAGE_B = """今日接待
待回复
已被自动回复 4个对话待复核
3分钟人工回复率
"""

PAGE_C = """今日接待
待回复
[售后提醒]
14:32
消费者催促您
10:05
3分钟人工回复率
"""


class ParsePendingPanelTests(unittest.TestCase):
    def test_review_count(self):
        review, items = parse_pending_panel(PAGE_B)
        self.assertEqual(review, 4)
        self.assertEqual(items, [])

    def test_no_review_marker(self):
        review, _ = parse_pending_panel(PAGE_A)
        self.assertIsNone(review)

    def test_placeholder_and_counter_excluded(self):
        """待回复计数占位符（**）与纯数字行不算待回复项。"""
        _, items = parse_pending_panel(PAGE_A)
        self.assertEqual(items, ["[纠纷预警，请立即跟进]"])

    def test_titles_and_times(self):
        _, items = parse_pending_panel(PAGE_C)
        self.assertEqual(items, ["[售后提醒]", "消费者催促您"])

    def test_empty_text(self):
        review, items = parse_pending_panel("")
        self.assertIsNone(review)
        self.assertEqual(items, [])


if __name__ == "__main__":
    unittest.main()
