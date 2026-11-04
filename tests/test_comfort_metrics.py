# -*- coding: utf-8 -*-
"""人工介入率日报统计测试。"""
import json
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core import comfort_metrics
from core.platform_event_comfort import comfort_if_platform_event


class ComfortMetricsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self._events_path = root / "runtime" / "platform_event_log.jsonl"
        self._events_path.parent.mkdir(parents=True, exist_ok=True)
        self._p_root = mock.patch.object(comfort_metrics, "PROJECT_ROOT", root)
        self._p_root.start()
        self.addCleanup(self._p_root.stop)

    def _write_events(self, rows):
        with self._events_path.open("a", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    def test_daily_stats_counts_actions(self):
        today = date.today().isoformat()
        self._write_events([
            {"date": today, "shop_id": "1", "buyer_uid": "2",
             "category": "refund_done", "action": "sent"},
            {"date": today, "shop_id": "1", "buyer_uid": "3",
             "category": "refund_done", "action": "deduped"},
            {"date": today, "shop_id": "1", "buyer_uid": "4",
             "category": "never_comfort", "action": "never"},
            {"date": today, "shop_id": "1", "buyer_uid": "5",
             "category": "refund_done", "action": "invalid_uid"},
        ])
        stats = comfort_metrics.daily_stats(3)
        today_row = [r for r in stats if r["date"] == today][0]
        self.assertEqual(today_row["comfort_hits"], 1)
        self.assertEqual(today_row["platform_events"], 4)
        self.assertEqual(today_row["never"], 1)
        self.assertEqual(today_row["deduped"], 1)
        self.assertEqual(today_row["coverage"], 0.5)
        self.assertEqual(today_row["events_by_category"]["refund_done"], 3)
        self.assertEqual(today_row["events_by_category"]["never_comfort"], 1)

    def test_empty_window(self):
        stats = comfort_metrics.daily_stats(3)
        self.assertEqual(len(stats), 3)
        self.assertIsNone(stats[-1]["coverage"])

    def test_report_script_runs(self):
        import subprocess
        script = Path(__file__).resolve().parents[1] / "scripts" / "comfort_report.py"
        result = subprocess.run(
            [sys.executable, "-X", "utf8", str(script), "--days", "3"],
            capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("人工介入率日报", result.stdout)

    def test_observation_written_by_comfort_entry(self):
        """组合入口必须写观察账本（sent / deduped / never / invalid）。"""
        log = Path(self._tmp.name) / "runtime" / "platform_event_log.jsonl"
        with mock.patch("core.platform_event_comfort.OBSERVE_LOG", log), \
             mock.patch("core.platform_event_comfort.LOG_PATH",
                        Path(self._tmp.name) / "runtime" / "platform_comfort_log.jsonl"):
            self.assertTrue(comfort_if_platform_event("退款成功通知", "555", "666"))
            self.assertIsNone(comfort_if_platform_event("退款成功通知", "555", "666"))
            self.assertIsNone(comfort_if_platform_event("[平台主动介入]", "555", "666"))
            self.assertIsNone(comfort_if_platform_event("退款成功通知", "555", "555"))
        rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if x.strip()]
        actions = [r["action"] for r in rows]
        self.assertEqual(actions.count("sent"), 1)
        self.assertEqual(actions.count("deduped"), 1)
        self.assertEqual(actions.count("never"), 1)
        self.assertEqual(actions.count("invalid_uid"), 1)


if __name__ == "__main__":
    unittest.main()
