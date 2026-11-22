"""OneDesk 1:1（E03 商品学习）单元测试：学习结果格式化与状态校验。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.learning_service import (  # noqa: E402
    LEARN_STATUS_FAILED, LEARN_STATUS_LEARNED, LEARN_STATUS_LEARNING,
    LEARN_STATUS_PENDING, format_learning_markdown, is_valid_learn_status,
)


class LearningFormatTests(unittest.TestCase):
    def test_format_learning_markdown_sections(self):
        data = {
            "brand": "葵花", "origin": "中国黑龙江", "ingredients": "草本成分",
            "spec_quantity": "1盒8贴", "suitable_age": "儿童成人通用",
            "shelf_life": "24个月", "description": "温经止痛",
            "key_points": ["一撕一贴", "草本温灸"], "usage": "外用，清洁皮肤后贴敷",
            "faq": [{"question": "孕妇能用吗", "answer": "不建议"}],
        }
        text = format_learning_markdown("葵花牌麝香壮骨膏", data)
        self.assertIn("# 葵花牌麝香壮骨膏", text)
        self.assertIn("## 产品规格", text)
        self.assertIn("- **品牌**: 葵花", text)
        self.assertIn("## 产品描述", text)
        self.assertIn("## 产品卖点", text)
        self.assertIn("1. 一撕一贴", text)
        self.assertIn("## 使用说明", text)
        self.assertIn("## 常见问题", text)
        self.assertIn("**Q:** 孕妇能用吗", text)
        self.assertIn("**A:** 不建议", text)

    def test_format_omits_empty_sections(self):
        text = format_learning_markdown("测试商品", {"description": "", "key_points": [], "faq": []})
        self.assertIn("# 测试商品", text)
        self.assertNotIn("## 产品卖点", text)
        self.assertNotIn("## 常见问题", text)
        self.assertNotIn("## 产品规格", text)

    def test_format_normalizes_scalar_garbage(self):
        text = format_learning_markdown("测试", {"key_points": "not-a-list", "faq": None})
        self.assertNotIn("## 产品卖点", text)
        self.assertNotIn("## 常见问题", text)

    def test_learn_status_constants_and_validator(self):
        self.assertEqual(
            {LEARN_STATUS_PENDING, LEARN_STATUS_LEARNING,
             LEARN_STATUS_LEARNED, LEARN_STATUS_FAILED},
            {"pending", "learning", "learned", "failed"})
        self.assertTrue(is_valid_learn_status("learned"))
        self.assertFalse(is_valid_learn_status("done"))
        self.assertFalse(is_valid_learn_status(None))
        self.assertFalse(is_valid_learn_status(1))


if __name__ == "__main__":
    unittest.main()
