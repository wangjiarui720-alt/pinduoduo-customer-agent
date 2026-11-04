# -*- coding: utf-8 -*-
"""商用交付资产完整性测试。"""
import json
import os
import sys
PROJECT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT)

import unittest


class CommercialDeliveryAssetTest(unittest.TestCase):
    def test_base_rules_seed_complete(self):
        """种子 JSON 12 条，必填字段齐全，答案允许占位符。"""
        path = os.path.join(PROJECT, "database", "seeds", "base_rules.json")
        with open(path, encoding="utf-8") as f:
            seed = json.load(f)
        self.assertEqual(len(seed), 12)
        for item in seed:
            for field in ("scenario", "section_title", "aliases", "answer", "enabled"):
                self.assertIn(field, item, f"缺少字段 {field}")
            self.assertTrue(item["aliases"], "别名为空")
            self.assertTrue(item["answer"], "答案为空")

    def test_seed_answers_use_placeholders_not_facts(self):
        """发货/时效类规则必须是模板，不得硬编码店群事实。"""
        path = os.path.join(PROJECT, "database", "seeds", "base_rules.json")
        with open(path, encoding="utf-8") as f:
            seed = json.load(f)
        by_title = {item["section_title"]: item["answer"] for item in seed}
        self.assertIn("{发货地}", by_title["售前-发货地"])
        self.assertIn("{发货时效}", by_title["售前-发货时间"])
        self.assertNotIn("广州", json.dumps(seed, ensure_ascii=False))
        self.assertNotIn("申通", json.dumps(seed, ensure_ascii=False))

    def test_import_template_exists(self):
        path = os.path.join(PROJECT, "docs", "templates", "案例导入模板.xlsx")
        self.assertTrue(os.path.isfile(path), "导入模板缺失")

    def test_init_script_exists(self):
        path = os.path.join(PROJECT, "scripts", "init_fresh_database.py")
        self.assertTrue(os.path.isfile(path), "初始化脚本缺失")


if __name__ == "__main__":
    unittest.main()





