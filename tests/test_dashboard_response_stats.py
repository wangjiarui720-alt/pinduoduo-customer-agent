"""Exercise the overview's response-time metric with isolated ledger evidence."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ui.reception_dashboard import ReceptionDashboard


class DashboardResponseStatsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db_path = self.root / "runtime" / "reception_auto_reply.sqlite3"
        self.db_path.parent.mkdir()

    def _make_ledger(self):
        conn = sqlite3.connect(self.db_path)
        self.addCleanup(conn.close)
        conn.executescript("""
            CREATE TABLE reception_messages (message_key TEXT PRIMARY KEY, status TEXT, updated_at REAL);
            CREATE TABLE reception_reply_wall_timing_v1 (message_key TEXT PRIMARY KEY, first_seen_at REAL);
            CREATE TABLE reception_receipts_v1 (message_key TEXT UNIQUE, platform TEXT, shop_id TEXT,
                state TEXT, created_at REAL, submitted_at REAL);
            CREATE TABLE douyin_attempt_evidence_v1 (message_key TEXT, reservation_id TEXT PRIMARY KEY,
                context_json TEXT, state TEXT, created_at REAL, outgoing_message_id TEXT);
        """)
        return conn

    def _pdd(self, conn, key, *, seen=100, reserved=101, submitted=103, confirmed=110,
             state="SETTLED_SENT", status="SENT"):
        conn.execute("INSERT INTO reception_messages VALUES (?,?,?)", (key, status, confirmed))
        if seen is not None:
            conn.execute("INSERT INTO reception_reply_wall_timing_v1 VALUES (?,?)", (key, seen))
        conn.execute("INSERT INTO reception_receipts_v1 VALUES (?,'pinduoduo','shop',?,?,?)",
                     (key, state, reserved, submitted))

    def _dy_attempt(self, conn, key, *, reserved, source=None, state="SENT", outbound="out",
                    reservation=None, card_tail=False):
        context = dict(platform="douyin", shop_id="shop", conversation_id="chat",
                       source_message_id=source or key, card_tail=card_tail)
        conn.execute("INSERT INTO douyin_attempt_evidence_v1 VALUES (?,?,?,?,?,?)",
                     (key, reservation or key, json.dumps(context), state, reserved, outbound))

    def _dy(self, conn, key, *, seen=100, confirmed=130, status="SENT", reserved=105, **kwargs):
        conn.execute("INSERT INTO reception_messages VALUES (?,?,?)", (key, status, confirmed))
        if seen is not None:
            conn.execute("INSERT INTO reception_reply_wall_timing_v1 VALUES (?,?)", (key, seen))
        self._dy_attempt(conn, key, reserved=reserved, **kwargs)

    def _stats(self, before=200):
        from ui.reception_dashboard_response_stats import confirmation_response_stats
        return confirmation_response_stats(str(self.root), before)

    def test_average_is_weighted_by_confirmed_replies(self):
        with self._make_ledger() as conn:
            self._pdd(conn, "pdd")
            self._dy(conn, "dy1")
            self._dy(conn, "dy2", confirmed=160)
        stats = self._stats()
        self.assertEqual(stats["source"], "ready")
        self.assertEqual(stats["samples_by_platform"], {"pinduoduo": 1, "douyin": 2})
        self.assertEqual(stats["average_seconds"], 33.3)

    def test_unverified_existing_and_card_tail_replies_do_not_enter_average(self):
        with self._make_ledger() as conn:
            self._pdd(conn, "ready")
            self._pdd(conn, "existing", state="CONFIRMED", status="ANSWER_PRESENT")
            self._pdd(conn, "pending", state="SUBMITTED", status="SENT_UNVERIFIED")
            self._pdd(conn, "resubmitted", state="SUBMITTED")
            self._dy(conn, "unknown", status="SENT_UNVERIFIED")
            self._dy(conn, "answer-present", state="ANSWER_PRESENT", status="ANSWER_PRESENT")
            self._dy(conn, "card-tail", card_tail=True)
            self._dy(conn, "invalid-outbound", outbound="undefined")
            self._dy(conn, "without-outbound", outbound=None)
        stats = self._stats()
        self.assertEqual(stats["samples_by_platform"], {"pinduoduo": 1, "douyin": 0})
        self.assertEqual(stats["average_seconds"], 10.0)

    def test_douyin_uses_latest_attempt_and_counts_a_buyer_source_once(self):
        with self._make_ledger() as conn:
            self._dy(conn, "later-confirmation", confirmed=170, reserved=120, source="same")
            self._dy(conn, "earlier-confirmation", confirmed=130, source="same")
            self._dy_attempt(conn, "earlier-confirmation", reserved=102, state="NOT_SENT",
                             reservation="before-success", source="same", outbound=None)
            self._dy(conn, "superseded")
            self._dy_attempt(conn, "superseded", reserved=120, state="RESERVED",
                             reservation="after-old-send", outbound=None)
            self._dy(conn, "ambiguous")
            self._dy_attempt(conn, "ambiguous", reserved=105, state="NOT_SENT",
                             reservation="same-instant", outbound=None)
        stats = self._stats()
        self.assertEqual(stats["samples_by_platform"], {"pinduoduo": 0, "douyin": 1})
        self.assertEqual(stats["average_seconds"], 30.0)

    def test_incomplete_reversed_and_future_timestamps_are_ineligible(self):
        with self._make_ledger() as conn:
            self._pdd(conn, "seen-missing", seen=None)
            self._pdd(conn, "attempt-before-seen", reserved=90)
            self._pdd(conn, "confirmed-before-submit", submitted=120)
            self._pdd(conn, "confirmed-at-exclusive-boundary", confirmed=200)
            self._dy(conn, "after-window", confirmed=201)
            self._dy(conn, "first-seen-invalid", seen=-1)
            self._dy(conn, "confirmed-before-attempt", reserved=131)
        stats = self._stats()
        self.assertEqual(stats["samples_by_platform"], {"pinduoduo": 0, "douyin": 0})
        self.assertIsNone(stats["average_seconds"])

    def test_missing_empty_and_unreadable_ledger_are_distinct(self):
        self.assertEqual(self._stats()["source"], "missing")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("CREATE TABLE reception_messages (message_key TEXT PRIMARY KEY, status TEXT)")
        self.assertEqual(self._stats()["source"], "missing")

        self.db_path.unlink()
        with self._make_ledger() as conn:
            conn.execute("DROP TABLE reception_receipts_v1")
        ready = self._stats()
        self.assertEqual((ready["source"], ready["samples_by_platform"]), ("ready", {"douyin": 0}))

        conn.close()
        self.db_path.write_text("damaged ledger", encoding="utf-8")
        self.assertEqual(self._stats()["source"], "error")

    def test_timing_failure_on_one_platform_keeps_other_verified_samples(self):
        with self._make_ledger() as conn:
            self._dy(conn, "usable")
            conn.execute("ALTER TABLE reception_receipts_v1 DROP COLUMN submitted_at")
        stats = self._stats()
        self.assertEqual(stats["samples_by_platform"], {"douyin": 1})
        self.assertEqual(stats["unreadable_platforms"], ("pinduoduo",))
        self.assertEqual(stats["average_seconds"], 30.0)

    def test_overview_card_separates_confirmation_timing_from_message_totals(self):
        page = SimpleNamespace(total_replied=Mock(), total_received=Mock(), ai_avg_latency=Mock())
        totals = dict(received=10, replied=8, ai_avg_seconds=None, source="ready")
        with patch("core.reception_dashboard_stats.overview_message_stats", return_value=totals), \
             patch("ui.reception_dashboard.confirmation_response_stats", create=True, return_value={
                 "source": "ready", "samples_by_platform": {"pinduoduo": 0, "douyin": 3},
                 "average_seconds": 43.0,
             }):
            ReceptionDashboard._refresh_totals(page)
        page.total_replied.set_value.assert_called_once_with(8)
        page.ai_avg_latency.set_value.assert_called_once_with("43.0秒")
        self.assertIn("累计确认样本", page.ai_avg_latency.set_subtitle.call_args.args[0])
        self.assertIn("飞鸽 3 条", page.ai_avg_latency.set_subtitle.call_args.args[0])
        self.assertIn("拼多多暂无样本", page.ai_avg_latency.set_subtitle.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
