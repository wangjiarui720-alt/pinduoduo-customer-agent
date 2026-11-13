"""OneDesk 1:1（DataOverview）回复发送统计单元测试。"""
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.reception_dashboard_stats import (  # noqa: E402
    confirm_rate, reply_send_stats, stats_summary_line,
)


class DashboardStatsTests(unittest.TestCase):
    def _make_db(self, rows):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "runtime"), exist_ok=True)
        path = os.path.join(root, "runtime", "reception_auto_reply.sqlite3")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE reception_messages (message_key TEXT, status TEXT, updated_at REAL)")
        now = time.time()
        for status, age in rows:
            conn.execute("INSERT INTO reception_messages VALUES (?, ?, ?)",
                         (f"k-{status}-{age}", status, now - age))
        conn.commit()
        conn.close()
        return root

    def test_counts_by_status_window(self):
        rows = [("SENT", 100), ("SENT", 200), ("PENDING", 300), ("FAILED", 400),
                ("SENT", 25 * 3600)]  # 窗口外，不计入
        stats = reply_send_stats(self._make_db(rows))
        self.assertEqual(stats["sent"], 2)
        self.assertEqual(stats["pending"], 1)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(stats["total"], 4)

    def test_missing_db_returns_zeros(self):
        stats = reply_send_stats(os.path.join(tempfile.mkdtemp(), "nope"))
        self.assertEqual(stats, {"sent": 0, "pending": 0, "failed": 0, "total": 0})

    def test_broken_db_returns_zeros(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "runtime"), exist_ok=True)
        path = os.path.join(root, "runtime", "reception_auto_reply.sqlite3")
        open(path, "w", encoding="utf-8").write("not a database")
        self.assertEqual(reply_send_stats(root)["total"], 0)

    def test_confirm_rate(self):
        self.assertEqual(confirm_rate({"sent": 8, "failed": 2}), 80)
        self.assertEqual(confirm_rate({"sent": 0, "failed": 0}), 100)
        self.assertEqual(confirm_rate({"sent": 1, "failed": 0}), 100)

    def test_summary_line(self):
        line = stats_summary_line(self._make_db([("SENT", 100)]))
        self.assertIn("近24h已发送 1", line)
        self.assertIn("确认率 100%", line)


if __name__ == "__main__":
    unittest.main()
