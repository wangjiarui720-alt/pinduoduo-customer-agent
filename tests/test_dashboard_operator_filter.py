import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton

from ui.reception_dashboard import ReceptionDashboard, _day_stats


PDD_ALICE = ("pinduoduo", "store-7", "staff-alice")
PDD_BOB = ("pinduoduo", "store-7", "staff-bob")
DY_ALICE = ("douyin", "store-7", "staff-alice")
DY_BOB = ("douyin", "store-7", "staff-bob")


def _session(sid, key, *, verified=True):
    platform, shop_id, operator = key
    return dict(session_id=sid, platform=platform, shop_id=shop_id, user_id=operator,
                display_name="示例店铺", identity_verified=verified)


class DashboardOperatorFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.start = datetime(2026, 11, 18).timestamp()
        self.end = datetime(2026, 11, 19).timestamp()
        self.path = self.root / "runtime" / "reception_auto_reply.sqlite3"

    def _make_ledger(self):
        self.path.parent.mkdir()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE reception_messages (message_key TEXT PRIMARY KEY, status TEXT);
                CREATE TABLE reception_receipts_v1 (message_key TEXT UNIQUE, platform TEXT,
                    shop_id TEXT, context_json TEXT, state TEXT, created_at REAL, submitted_at REAL);
                CREATE TABLE reception_reply_wall_timing_v1 (message_key TEXT UNIQUE, first_seen_at REAL);
                CREATE TABLE douyin_attempt_evidence_v1 (message_key TEXT, context_json TEXT,
                    created_at REAL, state TEXT, outgoing_message_id TEXT);
            """)
            for key, owner, state, context_shop in (
                ("pdd-confirmed", PDD_ALICE[2], "SETTLED_SENT", "store-7"),
                ("pdd-pending", PDD_BOB[2], "SUBMITTED", "store-7"),
                ("pdd-unknown", None, "CONFIRMED", "store-7"),
                ("pdd-other-shop", PDD_ALICE[2], "CONFIRMED", "store-8"),
            ):
                db.execute("INSERT INTO reception_receipts_v1 VALUES (?,?,?,?,?,?,?)",
                           (key, "pinduoduo", "store-7", json.dumps(dict(platform="pinduoduo",
                            shop_id=context_shop, operator_id=owner)), state, self.start, self.start + 8))
            db.execute("INSERT INTO reception_reply_wall_timing_v1 VALUES (?,?)",
                       ("pdd-confirmed", self.start + 3))

            def attempt(key, source, owner, created, *, state="SENT", status="SENT", outgoing="out-1"):
                context = dict(platform="douyin", shop_id="store-7", conversation_id="chat-1",
                               source_message_id=source, operator_id=owner)
                db.execute("INSERT INTO douyin_attempt_evidence_v1 VALUES (?,?,?,?,?)",
                           (key, json.dumps(context), created, state, outgoing))
                db.execute("INSERT INTO reception_messages VALUES (?,?)", (key, status))

            attempt("dy-a", "source-a", DY_ALICE[2], self.start)
            attempt("dy-a-retry", "source-a", DY_ALICE[2], self.start + 1)
            attempt("dy-b", "source-b", DY_BOB[2], self.start + 2, status="SENT_UNVERIFIED")
            attempt("dy-mixed-a", "source-mixed", DY_ALICE[2], self.start + 3)
            attempt("dy-mixed-b", "source-mixed", DY_BOB[2], self.start + 4)
            attempt("dy-early", "source-early", DY_ALICE[2], self.start - 1)
            attempt("dy-early-retry", "source-early", DY_ALICE[2], self.start + 5)
            attempt("dy-late", "source-late", DY_ALICE[2], self.end)
            attempt("dy-unknown", "source-unknown", None, self.start + 6)

    def _stats(self, operator):
        from ui.reception_dashboard_operator_stats import operator_overview_stats
        return operator_overview_stats(str(self.root), self.start, self.end, operator=operator)

    def _dashboard(self, sessions):
        registry = Mock()
        registry.list_sessions.return_value = sessions
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("isolated")):
            page = ReceptionDashboard(SimpleNamespace(registry=registry))
            page.resize(356, 600)
            page.show()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page._refresh_timer.stop()
        for name in ("_refresh_shops", "_refresh_learned_products", "_refresh_power", "_refresh_reply_stats"):
            self.enterContext(patch.object(page, name))
        self.enterContext(patch("ui.reception_dashboard._day_range", return_value=(self.start, self.end)))
        self.enterContext(patch("ui.reception_dashboard._day_stats",
                                side_effect=lambda _root, *args, **kwargs: _day_stats(str(self.root), *args, **kwargs)))
        page.refresh()
        return page, registry

    def test_quota_unavailable_clears_values_and_distinguishes_local_mode(self):
        page, _ = self._dashboard([])
        page._quota = Mock()
        page._quota.logged_in.return_value = True
        page._quota.snapshot.return_value = {"daily_limit": 10, "used_today": 4, "plan": "示例"}
        ReceptionDashboard._refresh_power(page)
        self.assertEqual(page.power_remaining.value_label.text(), "6")
        self.assertFalse(page.power_remaining.isHidden())
        self.assertTrue(page.power_status.isHidden())

        page._quota.logged_in.return_value = False
        ReceptionDashboard._refresh_power(page)
        for card in (page.power_remaining, page.power_used, page.power_plan):
            self.assertTrue(card.isHidden())
            self.assertEqual(card.value_label.text(), "—")
            self.assertEqual(card.sub_label.text(), "本地模式")

        page._quota = None
        ReceptionDashboard._refresh_power(page)
        self.assertEqual(page.power_status.text(), "算力暂不可读")
        self.assertFalse(page.power_status.isHidden())

    def test_scope_keeps_platform_store_and_operator_separate(self):
        self._make_ledger()
        for scope, answered, unattributed in ((PDD_ALICE, 1, 2), (PDD_BOB, 0, 2),
                                             (DY_ALICE, 1, 2), (DY_BOB, 0, 2)):
            with self.subTest(scope=scope):
                stat = self._stats(scope)
                self.assertEqual(stat["source"], "ready")
                self.assertEqual((stat["received"], stat["replied"]), (1, answered))
                self.assertEqual(stat["by_shop"], [(scope[:2], 1, answered)])
                self.assertEqual(stat["by_day"], {"2026-11-18": 1})
                self.assertEqual(sum(stat["by_hour"]), 1)
                self.assertEqual(stat["unattributed"], unattributed)
        self.assertEqual(self._stats(PDD_ALICE)["ai_avg_seconds"], 5.0)
        self.assertIsNone(self._stats(DY_ALICE)["ai_avg_seconds"])

    def test_missing_error_and_verified_empty_are_distinct(self):
        self.assertEqual(self._stats(DY_ALICE)["source"], "missing")
        self._make_ledger()
        no_messages = self._stats(("douyin", "store-7", "other-valid-staff"))
        self.assertEqual((no_messages["source"], no_messages["received"]), ("ready", 0))
        self.path.write_bytes(b"This is not a SQLite database")
        self.assertEqual(self._stats(DY_ALICE)["source"], "error")

    def test_selecting_staff_updates_trend_and_rank_without_resetting_date(self):
        self._make_ledger()
        sessions = [_session("pdd-bob", PDD_BOB), _session("dy-alice", DY_ALICE),
                    _session("pdd-alice", PDD_ALICE), _session("unverified", DY_BOB, verified=False)]
        page, registry = self._dashboard(sessions)
        staff = page.phase_filter
        scroll = page.dashboard_scroll
        scroll.ensureWidgetVisible(staff, 0, 8)
        self.app.processEvents()
        viewport = scroll.viewport()
        bounds = staff.rect().translated(staff.mapTo(viewport, staff.rect().topLeft()))
        self.assertTrue(viewport.rect().contains(bounds))
        self.assertTrue(staff.isEnabled())
        self.assertEqual({staff.itemData(i) for i in range(staff.count())},
                         {None, PDD_ALICE, PDD_BOB, DY_ALICE})
        page.history_date_picker.setDate(page.history_date_picker.minimumDate().addDays(32))
        selected_date = page.history_date_picker.date()
        page.shop_filter.setCurrentIndex(page.shop_filter.findData("pdd-alice"))
        self.assertEqual({staff.itemData(i) for i in range(staff.count())}, {None, PDD_ALICE, PDD_BOB})
        notes = (page.trend_scope_note, page.rank_scope_note)
        for note in notes:
            self.assertIn(f"统计范围 {page.shop_filter.currentText()}", note.text())
        staff.setFocus()
        QTest.keyClick(staff, Qt.Key.Key_Down)
        self.assertEqual(staff.currentData(), PDD_ALICE)
        self.assertEqual([label.text() for label in page.rank_rows.itemAt(0).widget()._count_labels],
                         ["收 1", "回 1"])
        self.assertIn("买家消息 1 条 · 已确认有答复 1 条", page.trend_note.text())
        self.assertIn("2 条", page.trend_note.text())
        alice_scope = f"统计范围 {staff.currentText()}"
        for note in notes:
            self.assertIn(alice_scope, note.text())
        registry.list_sessions.return_value = list(reversed(sessions))
        page.refresh()
        self.assertEqual(staff.currentData(), PDD_ALICE)
        self.assertEqual(page.history_date_picker.date(), selected_date)
        QTest.keyClick(staff, Qt.Key.Key_Down)
        self.assertEqual(staff.currentData(), PDD_BOB)
        for note in notes:
            self.assertIn(f"统计范围 {staff.currentText()}", note.text())
            self.assertNotIn(alice_scope, note.text())
        self.assertEqual([label.text() for label in page.rank_rows.itemAt(0).widget()._count_labels],
                         ["收 1", "回 0"])
        self.assertIn("买家消息 1 条 · 已确认有答复 0 条", page.trend_note.text())
        date_button = page.findChild(QPushButton, "dashboardApplyHistoryDate")
        date_button.click()
        self.assertIn(selected_date.toString("yyyy-MM-dd"), page.trend_note.text())
        self.assertIn("买家消息 0 条 · 已确认有答复 0 条", page.trend_note.text())
        self.assertIn("暂无", page.rank_rows.itemAt(0).widget().text())
        page.shop_filter.setCurrentIndex(page.shop_filter.findData("dy-alice"))
        self.assertIsNone(staff.currentData())
        self.assertEqual({staff.itemData(i) for i in range(staff.count())}, {None, DY_ALICE})
        for note in notes:
            self.assertIn(f"统计范围 {page.shop_filter.currentText()}", note.text())

    def test_lost_binding_does_not_widen_scope_and_enter_checks_fresh_registry(self):
        self._make_ledger()
        alice = _session("pdd-alice", PDD_ALICE)
        bob = _session("pdd-bob", PDD_BOB)
        page, registry = self._dashboard([alice, bob])
        staff = page.phase_filter
        staff.setCurrentIndex(next(i for i in range(staff.count()) if staff.itemData(i) == PDD_BOB))
        opened = Mock()
        page.open_shop.connect(opened)
        page.enter_button.click()
        opened.assert_called_once_with("pdd-bob")
        registry.list_sessions.return_value = [alice, dict(bob, identity_verified=False)]
        page.enter_button.click()
        opened.assert_called_once()
        self.assertIn("客服", page.reception_note.text())
        page.refresh()
        self.assertEqual(staff.currentData(), PDD_BOB)
        self.assertIn("待核验", page.rank_rows.itemAt(0).widget().text())
        self.assertNotIn("已确认有答复", page.trend_note.text())
        self.assertTrue(page.rank_scope_note.isHidden())
        self.assertTrue(page.trend_scope_note.isHidden())
        page.reset_history_scope_button.click()
        self.assertIsNone(staff.currentData())
        self.assertIn("收 4", [page.rank_rows.itemAt(i).widget()._count_labels[0].text()
                             for i in range(page.rank_rows.count())])


if __name__ == "__main__":
    unittest.main()
