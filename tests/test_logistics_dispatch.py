"""物流工单 P2/P3：群匹配、话术渲染、派单信息、时效统计。"""
import json
import tempfile
import unittest
from pathlib import Path

from core.logistics_dispatch import (DEFAULT_TEMPLATES, load_groups, load_templates,
                                      match_group, prepare_dispatch, render_message)
from core.logistics_tickets import LogisticsTicketStore

GROUPS = [
    {"name": "中通售后群", "platform": "wechat", "search_keyword": "中通售后群",
     "match_express": ["中通", "ZTO"], "match_prefix": ["7", "75"]},
    {"name": "圆通发货群", "platform": "qq", "search_keyword": "圆通发货群",
     "match_express": ["圆通", "YTO"], "match_prefix": ["YT"]},
]


class GroupMatchTests(unittest.TestCase):
    def test_express_company_match_has_priority(self):
        group = match_group(GROUPS, express_company="中通快递", tracking_no="YT123")
        self.assertEqual(group["name"], "中通售后群")

    def test_tracking_prefix_fallback(self):
        group = match_group(GROUPS, tracking_no="751234567890")
        self.assertEqual(group["name"], "中通售后群")
        self.assertEqual(match_group(GROUPS, tracking_no="YT9988")["name"], "圆通发货群")

    def test_no_match_returns_none(self):
        self.assertIsNone(match_group(GROUPS, express_company="顺丰", tracking_no="SF123"))
        self.assertIsNone(match_group([], express_company="中通"))

    def test_load_groups_missing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(load_groups(Path(folder) / "nope.json"), [])

    def test_load_groups_corrupt_file_returns_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "groups.json"
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(load_groups(path), [])


class TemplateTests(unittest.TestCase):
    def test_default_templates_render_with_placeholder(self):
        message = render_message("intercept", {"tracking_no": ""})
        self.assertIn("【待补充】", message)
        self.assertNotIn("{tracking_no}", message)

    def test_render_fills_slots(self):
        message = render_message("change_address", {"tracking_no": "YT123",
                                                     "new_address": "广州市天河区"})
        self.assertIn("YT123", message)
        self.assertIn("广州市天河区", message)

    def test_unknown_type_returns_none(self):
        self.assertIsNone(render_message("refund", {}))

    def test_user_template_overrides_default(self):
        templates = dict(DEFAULT_TEMPLATES)
        templates["intercept"] = "拦截:{tracking_no}"
        self.assertEqual(render_message("intercept", {"tracking_no": "75"}, templates=templates),
                         "拦截:75")

    def test_load_templates_missing_file_returns_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(load_templates(Path(folder) / "nope.json"), DEFAULT_TEMPLATES)

    def test_load_templates_skips_note_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.json"
            path.write_text(json.dumps({"intercept": "自定义", "_note": "说明"}),
                            encoding="utf-8")
            templates = load_templates(path)
            self.assertEqual(templates["intercept"], "自定义")
            self.assertNotIn("_note", templates)


class DispatchAndStatsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = LogisticsTicketStore(Path(self.folder.name) / "t.sqlite3")

    def test_set_logistics_info_and_assign_group(self):
        ticket = self.store.create_ticket(platform="pinduoduo", shop_id="s1",
                                          ticket_type="intercept", order_id="o1",
                                          reason_text="买家申请拦截")
        self.store.set_logistics_info(ticket["id"], express_company="中通快递",
                                      tracking_no="751234567890")
        self.store.assign_group(ticket["id"], "wechat:中通售后群")
        row = self.store.get_ticket(ticket["id"])
        self.assertEqual(row["express_company"], "中通快递")
        self.assertEqual(row["target_group"], "wechat:中通售后群")
        # 旧库迁移后仍可读
        self.assertEqual(row["payload"], "")

    def test_prepare_dispatch_without_groups_still_renders_message(self):
        with tempfile.TemporaryDirectory() as folder:
            empty_groups = load_groups(Path(folder) / "nope.json")
        ticket = {"ticket_type": "urge_dispatch", "tracking_no": "75123", "reason_text": ""}
        plan = prepare_dispatch(ticket, groups=empty_groups)
        self.assertIsNone(plan["group"])
        self.assertEqual(plan["matched_by"], "none")
        self.assertIn("【催派】", plan["message"])

    def test_stats_counts_and_aging(self):
        ticket = self.store.create_ticket(platform="pinduoduo", shop_id="s1",
                                          ticket_type="intercept", order_id="o1", now=1000.0)
        self.store.update_status(ticket["id"], "submitted", now=4600.0)
        self.store.create_ticket(platform="pinduoduo", shop_id="s1",
                                 ticket_type="urge_dispatch", order_id="o2", now=5000.0)
        report = self.store.stats(now=10000.0)
        self.assertEqual(report["by_type"], {"intercept": 1, "urge_dispatch": 1})
        self.assertEqual(report["pending_count"], 1)
        self.assertAlmostEqual(report["pending_oldest_hours"], (10000 - 5000) / 3600, places=2)
        self.assertAlmostEqual(report["avg_hours_to_submitted"], (4600 - 1000) / 3600, places=2)

    def test_stats_empty_store(self):
        report = self.store.stats(now=1000.0)
        self.assertEqual(report["total"], 0)
        self.assertIsNone(report["avg_hours_to_submitted"])


if __name__ == "__main__":
    unittest.main()
