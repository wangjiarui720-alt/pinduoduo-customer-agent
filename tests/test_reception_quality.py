"""B-38 质检闭环统计：复核队列时效 + 策略沉淀量。"""
import tempfile
import unittest
from pathlib import Path

from core.reception_quality import (quality_summary, risk_review_stats,
                                     strategy_rule_stats)
from core.reception_risk_review import RiskReviewStore


class FakeStrategyStore:
    def __init__(self, rules):
        self._rules = rules

    def list_rules(self):
        return list(self._rules)


class RiskReviewStatsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = RiskReviewStore(Path(self.folder.name) / "risk.json")

    def add(self, key, sent_at, status="pending", platform="pinduoduo"):
        self.store.append({"key": key, "platform": platform, "shop_id": "s1",
                           "source_text": "q", "reply_text": "r", "sent_at": sent_at})
        if status == "done":
            self.store.mark_done(key)

    def test_counts_and_aging(self):
        self.add("a", 1000.0)
        self.add("b", 4600.0)
        self.add("c", 1000.0, status="done")
        stats = risk_review_stats(self.store, now=10000.0)
        self.assertEqual((stats["total"], stats["pending"], stats["done"]), (3, 2, 1))
        self.assertAlmostEqual(stats["oldest_pending_hours"], (10000 - 1000) / 3600, places=2)
        self.assertAlmostEqual(stats["avg_pending_hours"],
                               ((9000 / 3600) + (5400 / 3600)) / 2, places=2)

    def test_platform_breakdown(self):
        self.add("a", 1000.0, platform="pinduoduo")
        self.add("b", 1000.0, platform="douyin")
        self.add("c", 1000.0, platform="douyin")
        stats = risk_review_stats(self.store, now=2000.0)
        self.assertEqual(stats["by_platform"], {"douyin": 2, "pinduoduo": 1})

    def test_empty_queue(self):
        stats = risk_review_stats(self.store, now=1000.0)
        self.assertEqual((stats["total"], stats["pending"], stats["done"]), (0, 0, 0))
        self.assertEqual(stats["oldest_pending_hours"], 0.0)

    def test_broken_store_returns_none_fields(self):
        class Broken:
            def list_items(self, status=None):
                raise RuntimeError("io")
        stats = risk_review_stats(Broken(), now=1000.0)
        self.assertIsNone(stats["total"])


class StrategyStatsTests(unittest.TestCase):
    def test_counts_enabled(self):
        store = FakeStrategyStore([{"id": "1", "enabled": True},
                                   {"id": "2", "enabled": False},
                                   {"id": "3"}])
        self.assertEqual(strategy_rule_stats(store), {"total": 3, "enabled": 2})

    def test_broken_store(self):
        class Broken:
            def list_rules(self):
                raise RuntimeError("io")
        self.assertEqual(strategy_rule_stats(Broken()), {"total": None, "enabled": None})

    def test_summary_shape(self):
        with tempfile.TemporaryDirectory() as folder:
            store = RiskReviewStore(Path(folder) / "risk.json")
            summary = quality_summary(risk_store=store,
                                      strategy_store=FakeStrategyStore([]))
        self.assertEqual(set(summary), {"risk_reviews", "strategy_rules"})
        self.assertEqual(summary["risk_reviews"]["total"], 0)
        self.assertEqual(summary["strategy_rules"]["total"], 0)


if __name__ == "__main__":
    unittest.main()
