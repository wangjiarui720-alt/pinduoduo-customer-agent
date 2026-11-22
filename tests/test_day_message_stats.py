"""day_message_stats 单测：按稳定店铺标识聚合真实收发数据（P1 指标口径修正）。

数据源 = 回执账本 reception_receipts_v1（runtime/reception_auto_reply.sqlite3）。
"""
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import reception_dashboard_stats as stats_mod
from core.reception_dashboard_stats import day_message_stats

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reception_receipts_v1 (
    message_key TEXT NOT NULL,
    shop_id TEXT,
    state TEXT NOT NULL,
    created_at REAL NOT NULL,
    submitted_at REAL,
    confirmed_at REAL
);
CREATE TABLE IF NOT EXISTS reception_reply_timing_v1 (
    message_key TEXT PRIMARY KEY,
    first_seen_at REAL NOT NULL
);
"""


def _make_db(rows, timing=()):
    folder = tempfile.mkdtemp()
    runtime = Path(folder) / "runtime"
    runtime.mkdir()
    path = runtime / "reception_auto_reply.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA)
    conn.executemany("INSERT INTO reception_receipts_v1 VALUES(?,?,?,?,?,?)", rows)
    conn.executemany("INSERT INTO reception_reply_timing_v1 VALUES(?,?)", timing)
    conn.commit()
    conn.close()
    return str(Path(folder))


def _stats(rows, start, end, timing=()):
    root = _make_db(rows, timing)
    with patch.object(stats_mod, "_db_path", side_effect=lambda _root: str(Path(root) / "runtime" / "reception_auto_reply.sqlite3")):
        return day_message_stats(root, start, end)


class DayMessageStatsTests(unittest.TestCase):
    def setUp(self):
        # 2026-01-10 00:00 ~ 24:00（本地时区）
        self.start = time.mktime(time.strptime("2026-01-10 00:00:00", "%Y-%m-%d %H:%M:%S"))
        self.end = self.start + 86400
        self.t0 = self.start + 3600 * 10  # 10:00
        self.t1 = self.start + 3600 * 11  # 11:00

    def test_aggregates_per_shop_and_hour(self):
        rows = [
            ("m1", "店铺A", "confirmed", self.t0, self.t0 + 2, self.t0 + 5),
            ("m2", "店铺A", "confirmed", self.t0, self.t1, self.t1 + 3),
            ("m3", "店铺B", "confirmed", self.t1, self.t1 + 1, self.t1 + 2),
            ("m4", "店铺B", "sent", self.t1 + 10, self.t1 + 11, None),
        ]
        stats = _stats(rows, self.start, self.end)
        self.assertEqual(stats["received"], 4)
        self.assertEqual(stats["replied"], 3)
        by_shop = dict((s, (r, p)) for s, r, p in stats["by_shop"])
        self.assertEqual(by_shop["店铺A"], (2, 2))
        self.assertEqual(by_shop["店铺B"], (2, 1))
        # 排行按回复数降序，平局按收数：A 在前
        self.assertEqual(stats["by_shop"][0][0], "店铺A")
        # 小时桶：10 点 2 条、11 点 2 条（同 key 跨行只计首见）
        self.assertEqual(stats["by_hour"][10], 2)
        self.assertEqual(stats["by_hour"][11], 2)

    def test_duplicate_receipt_rows_count_once(self):
        rows = [("m1", "店铺A", "confirmed", self.t0, self.t0, self.t0),
                ("m1", "店铺A", "confirmed", self.t1, self.t1, self.t1)]
        stats = _stats(rows, self.start, self.end)
        self.assertEqual(stats["received"], 1)
        self.assertEqual(stats["replied"], 1)

    def test_ai_avg_latency_from_first_seen(self):
        rows = [("m1", "店铺A", "confirmed", self.t0, self.t0 + 8, self.t0 + 10)]
        timing = [("m1", self.t0 + 2)]
        stats = _stats(rows, self.start, self.end, timing)
        self.assertEqual(stats["ai_avg_seconds"], 8.0)
        # 无 timing 样本 → None，不编造
        stats2 = _stats(rows, self.start, self.end)
        self.assertIsNone(stats2["ai_avg_seconds"])

    def test_missing_db_returns_zero_structure(self):
        empty = day_message_stats(str(Path(tempfile.mkdtemp())), self.start, self.end)
        self.assertEqual(empty, {"by_shop": [], "by_hour": [0] * 24,
                                 "received": 0, "replied": 0,
                                 "ai_avg_seconds": None})

    def test_empty_window_and_invalid_rows_ignored(self):
        rows = [("", "店铺A", "confirmed", self.t0, self.t0, self.t0),
                ("m1", None, "confirmed", self.t0, self.t0, self.t0)]
        stats = _stats(rows, self.start, self.end)
        self.assertEqual(stats["received"], 0)
        self.assertEqual(_stats(rows, self.end, self.start)["received"], 0)


if __name__ == "__main__":
    unittest.main()
