"""day_message_stats 单测：按稳定店铺标识聚合真实收发数据（P1 指标口径修正）。

数据源 = 回执账本 reception_receipts_v1（runtime/reception_auto_reply.sqlite3）。
"""
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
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
    confirmed_at REAL,
    platform TEXT NOT NULL DEFAULT 'pinduoduo'
);
CREATE TABLE IF NOT EXISTS reception_reply_timing_v1 (
    message_key TEXT PRIMARY KEY,
    first_seen_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reception_reply_wall_timing_v1 (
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
    conn.executemany(
        "INSERT INTO reception_receipts_v1 "
        "(message_key, shop_id, state, created_at, submitted_at, confirmed_at) VALUES(?,?,?,?,?,?)", rows)
    conn.executemany("INSERT INTO reception_reply_wall_timing_v1 VALUES(?,?)", timing)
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

    def test_shop_scope_filters_totals_hours_and_ranking_by_exact_id(self):
        from core.reception_dashboard_stats import shop_day_message_stats

        root = _make_db([
            ("a", "107", "confirmed", self.t0, self.t0 + 1, self.t0 + 2),
            ("b", "1070", "confirmed", self.t1, self.t1 + 1, self.t1 + 2),
            ("c", "107", "confirmed", self.end, self.end + 1, self.end + 2),
        ])
        ledger = Path(root) / "runtime" / "reception_auto_reply.sqlite3"
        with closing(sqlite3.connect(ledger)) as conn, conn:
            conn.execute("INSERT INTO reception_receipts_v1 VALUES(?,?,?,?,?,?,?)",
                         ("d", "107", "confirmed", self.t1, self.t1 + 1, self.t1 + 2, "douyin"))
        stats = shop_day_message_stats(root, self.start, self.end, "107")
        self.assertEqual(stats["source"], "ready")
        self.assertEqual(stats["by_shop"], [("107", 1, 1)])
        self.assertEqual(stats["by_hour"][10:12], [1, 0])
        self.assertEqual((stats["received"], stats["replied"]), (1, 1))
        empty = shop_day_message_stats(root, self.start, self.end, "108")
        self.assertEqual((empty["source"], empty["received"], empty["by_shop"]), ("ready", 0, []))
        with self.assertRaises(ValueError):
            shop_day_message_stats(root, self.start, self.end, "")

    def test_pinduoduo_overview_uses_same_scoped_receipts_for_daily_and_rank_counts(self):
        next_day = self.end
        root = _make_db([
            ("a", "107", "SETTLED_SENT", self.t0, self.t0 + 2, None),
            ("b", "108", "submitted", next_day, next_day + 1, None),
            ("excluded", "107", "confirmed", next_day + 3600, None, next_day + 3602),
        ], timing=[("a", self.t0 - 8), ("foreign", self.t0)])
        ledger = Path(root) / "runtime" / "reception_auto_reply.sqlite3"
        with closing(sqlite3.connect(ledger)) as conn, conn:
            conn.execute("INSERT INTO reception_receipts_v1 VALUES(?,?,?,?,?,?,?)",
                         ("foreign", "107", "confirmed", self.t1, None, self.t1 + 2, "douyin"))

        result = stats_mod.pinduoduo_message_stats(root, self.start, next_day + 3600)
        self.assertEqual(result["source"], "ready")
        self.assertEqual(result["by_shop"], [("107", 1, 1), ("108", 1, 0)])
        self.assertEqual((result["received"], result["replied"]), (2, 1))
        self.assertEqual(result["by_day"], {"2026-01-10": 1, "2026-01-11": 1})
        self.assertEqual(result["ai_avg_seconds"], 10)
        single = stats_mod.pinduoduo_message_stats(root, self.start, next_day + 3600, shop_id="107")
        self.assertEqual(single["by_day"], {"2026-01-10": 1})

    def test_ai_avg_latency_from_first_seen(self):
        rows = [("m1", "店铺A", "SETTLED_SENT", self.t0, self.t0 + 10, None)]
        timing = [("m1", self.t0 + 2)]
        stats = _stats(rows, self.start, self.end, timing)
        self.assertEqual(stats["ai_avg_seconds"], 8.0)
        # 无 timing 样本 → None，不编造
        stats2 = _stats(rows, self.start, self.end)
        self.assertIsNone(stats2["ai_avg_seconds"])

    def test_latency_only_uses_verified_local_sends_once_per_message(self):
        rows = [
            ("local", "107", "SETTLED_SENT", self.t0, self.t0 + 5, None),
            ("local", "107", "SETTLED_SENT", self.t0, self.t0 + 15, None),
            ("another", "107", "SETTLED_SENT", self.t0, self.t0 + 9, None),
            ("recovered", "107", "CONFIRMED", self.t0, self.t0 + 30, self.t0 + 60),
            ("already", "107", "SETTLED_ANSWER_PRESENT", self.t0, self.t0 + 35, None),
            ("pending", "107", "SUBMITTED", self.t0, self.t0 + 40, None),
            ("cancelled", "107", "CANCELLED", self.t0, self.t0 + 45, None),
            ("missing", "107", "SETTLED_SENT", self.t0, None, self.t0 + 50),
        ]
        timing = [(key, self.t0) for key in
                  ("local", "another", "recovered", "already", "pending", "cancelled", "missing")]
        root = _make_db(rows, timing)
        stats = stats_mod.overview_message_stats(root, self.start, self.end)
        self.assertEqual((stats["received"], stats["replied"], stats["ai_avg_seconds"]), (7, 5, 7.0))

    def test_legacy_monotonic_timing_does_not_produce_wall_clock_latency(self):
        root = _make_db([("legacy", "107", "SETTLED_SENT", self.t0, self.t0 + 5, None)])
        ledger = Path(root) / "runtime" / "reception_auto_reply.sqlite3"
        with closing(sqlite3.connect(ledger)) as conn, conn:
            conn.execute("DROP TABLE reception_reply_wall_timing_v1")
            conn.execute("INSERT INTO reception_reply_timing_v1 VALUES (?, ?)", ("legacy", 1000.0))
        stats = stats_mod.overview_message_stats(root, self.start, self.end)
        self.assertEqual((stats["received"], stats["replied"], stats["ai_avg_seconds"]), (1, 1, None))

    def test_overview_counts_both_live_and_reconciled_platform_answers(self):
        root = _make_db([
            ("live", "107", "SETTLED_SENT", self.t0, self.t0 + 1, None),
            ("recovered", "107", "CONFIRMED", self.t0, self.t0 + 1, self.t0 + 3),
            ("already_answered", "108", "SETTLED_ANSWER_PRESENT", self.t0, self.t0 + 1, None),
            ("unknown", "108", "SUBMITTED", self.t0, self.t0 + 1, None),
            ("cancelled", "108", "CANCELLED", self.t0, None, None),
        ])
        stats = stats_mod.pinduoduo_message_stats(root, self.start, self.end)
        self.assertEqual((stats["received"], stats["replied"]), (5, 3))
        self.assertEqual(stats["by_shop"], [("107", 2, 2), ("108", 3, 1)])
        scoped = stats_mod.pinduoduo_message_stats(root, self.start, self.end, shop_id="108")
        self.assertEqual((scoped["received"], scoped["replied"]), (3, 1))

    def test_combined_overview_reconciles_douyin_attempts_and_keeps_platform_scopes(self):
        root = _make_db([("same-source", "107", "SETTLED_SENT", self.t0, self.t0 + 2, None)],
                        timing=[("same-source", self.t0 - 8)])
        ledger = Path(root) / "runtime" / "reception_auto_reply.sqlite3"
        with closing(sqlite3.connect(ledger)) as conn, conn:
            conn.executescript("""
                CREATE TABLE reception_messages (message_key TEXT PRIMARY KEY, status TEXT);
                CREATE TABLE douyin_attempt_evidence_v1 (
                    message_key TEXT, state TEXT, outgoing_message_id TEXT,
                    sdk_outgoing_message_id TEXT, created_at REAL, context_json TEXT
                );
            """)
            events = [
                ("first", "thread-a", "same-source", "NOT_SENT", "NOT_SENT", None, None, self.t0),
                ("retry", "thread-a", "same-source", "SENT", "SENT", "official", None, self.end),
                ("sdk", "thread-a", "sdk-only", "RESERVED", "SENT_UNVERIFIED", None, "sdk-id", self.t1),
                ("other", "thread-b", "same-source", "ANSWER_PRESENT", "ANSWER_PRESENT", "existing", None, self.t1),
                ("mismatch", "thread-c", "unverified", "SENT", "CANCELLED", "orphan", None, self.t1),
            ]
            for key, thread, source, attempt_state, message_state, outgoing, sdk_outgoing, created in events:
                context = json.dumps(dict(platform="douyin", shop_id="107", conversation_id=thread,
                                          source_message_id=source))
                conn.execute("INSERT INTO reception_messages VALUES (?,?)", (key, message_state))
                conn.execute("INSERT INTO douyin_attempt_evidence_v1 VALUES (?,?,?,?,?,?)",
                             (key, attempt_state, outgoing, sdk_outgoing, created, context))

        overview = stats_mod.overview_message_stats
        combined = overview(root, self.start, self.end + 3600)
        self.assertEqual(combined["platforms"], ("pinduoduo", "douyin"))
        self.assertEqual(combined["by_shop"], [(('douyin', '107'), 4, 2), (('pinduoduo', '107'), 1, 1)])
        self.assertEqual((combined["received"], combined["replied"], combined["ai_avg_seconds"]), (5, 3, 10))
        self.assertEqual(combined["by_day"], {"2026-01-10": 5})
        self.assertEqual(combined["by_hour"][10:12], [2, 3])
        douyin = overview(root, self.start, self.end, shop=("douyin", "107"))
        self.assertEqual((douyin["received"], douyin["replied"], douyin["ai_avg_seconds"]), (4, 1, None))
        pinduoduo = overview(root, self.start, self.end, shop=("pinduoduo", "107"))
        self.assertEqual((pinduoduo["received"], pinduoduo["replied"]), (1, 1))
        later = overview(root, self.end, self.end + 3600, shop=("douyin", "107"))
        self.assertEqual((later["received"], later["replied"]), (0, 0))

    def test_combined_overview_reports_an_unavailable_platform_ledger(self):
        with tempfile.TemporaryDirectory() as root:
            ledger = Path(root) / "runtime" / "reception_auto_reply.sqlite3"
            ledger.parent.mkdir()
            with closing(sqlite3.connect(ledger)) as conn:
                conn.executescript(_SCHEMA)
            overview = stats_mod.overview_message_stats
            combined = overview(root, self.start, self.end)
            self.assertEqual((combined["source"], combined["missing_platforms"]), ("ready", ("douyin",)))
            douyin = overview(root, self.start, self.end, shop=("douyin", "107"))
            self.assertEqual((douyin["source"], douyin["missing_platforms"]), ("missing", ("douyin",)))

    def test_ledger_states_distinguish_missing_damage_missing_table_and_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "runtime" / "reception_auto_reply.sqlite3"
            path.parent.mkdir()
            missing = day_message_stats(folder, self.start, self.end)
            self.assertEqual(missing["source"], "missing")
            self.assertFalse(path.exists())

            moved = path.with_suffix(".backup")
            path.write_bytes(b"damaged ledger")
            damaged = day_message_stats(folder, self.start, self.end)
            self.assertEqual(damaged["source"], "error")
            path.rename(moved)

            with closing(sqlite3.connect(path)) as conn:
                conn.executescript("CREATE TABLE unrelated (id INT);")
            absent_table = day_message_stats(folder, self.start, self.end)
            self.assertEqual(absent_table["source"], "error")
            with closing(sqlite3.connect(path)) as conn:
                conn.executescript(_SCHEMA)
            empty = day_message_stats(folder, self.start, self.end)
            self.assertEqual(empty, {"by_shop": [], "by_hour": [0] * 24, "received": 0,
                                     "replied": 0, "ai_avg_seconds": None, "source": "ready"})

    def test_empty_window_and_invalid_rows_ignored(self):
        rows = [("", "店铺A", "confirmed", self.t0, self.t0, self.t0),
                ("m1", None, "confirmed", self.t0, self.t0, self.t0)]
        stats = _stats(rows, self.start, self.end)
        self.assertEqual(stats["received"], 0)
        self.assertEqual(_stats(rows, self.end, self.start)["received"], 0)


if __name__ == "__main__":
    unittest.main()
