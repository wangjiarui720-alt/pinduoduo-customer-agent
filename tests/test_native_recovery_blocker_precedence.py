"""Offline regression: a stale preflight cannot conceal a recovery blocker."""
import unittest

from PyQt6.QtCore import Qt
from tests import test_reception_receive_status_ui as fixture
from ui.native_reception import NativeReceptionUI


class RecoveryBlockerPrecedenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.Integration.setUpClass.__func__(cls)

    def setUp(self):
        fixture.Integration.setUp(self)

    def tearDown(self):
        fixture.Integration.tearDown(self)

    row_text = fixture.Integration.row_text
    assert_preserved = fixture.Integration.assert_preserved

    @staticmethod
    def blocked_state(**extra):
        return {"phase": "PAUSED", "reason": "EXPLICIT_PAUSE", "enabled": False,
                "ready": False, "preflight_phase": "CHECKED", "preflight_ready": True,
                "recovery_phase": "BLOCKED", "recovery_reason": "RECOVERY_STOP_UNVERIFIED",
                **extra}

    def test_tool_sidebar_manager_and_receive_warning_retain_blocker(self):
        self.rows[self.sid] = self.blocked_state()
        self.source.rows[self.sid] = True
        self.ui._restore_auto_controls()
        self.ui.refresh_sessions()
        self.table.refresh_sessions()
        tool = self.ui.auto_status_label.text()
        for i in range(self.ui.shop_list.count()):
            item = self.ui.shop_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == self.sid:
                sidebar = item.data(Qt.ItemDataRole.AccessibleTextRole)
                break
        else:
            self.fail("synthetic shop not found")
        manager = self.row_text(self.sid)
        for value in (tool, sidebar, manager):
            with self.subTest(value=value):
                self.assertIn("原接待停止状态待核验", value)
                self.assertNotIn("可开启本店自动回复", value)
        for value in (sidebar, manager):
            self.assertIn("实时消息接收结果待核验", value)
        self.assert_preserved()

    def test_unknown_and_inflight_still_override_recovery_and_stale_preflight(self):
        cases = [({"stop_unverified": True}, "停止状态待核验"),
                 ({"unverified_dispatch": True}, "停止状态待核验"),
                 ({"dispatch_pending": True}, "等待平台回执"),
                 ({"in_flight": True}, "处理状态仍在核对")]
        for phase in ("PAUSED", "OFF"):
            for extra, expected in cases:
                with self.subTest(phase=phase, extra=extra):
                    result = NativeReceptionUI._fleet_store_text(self.blocked_state(phase=phase, **extra))
                    self.assertIn(expected, result)
                    self.assertNotIn("可开启", result)

    def test_recovery_blocked_wins_over_all_old_preflight_states(self):
        for preflight in ("CHECKING", "CHECKED", "FAILED"):
            with self.subTest(preflight=preflight):
                state = self.blocked_state(preflight_phase=preflight,
                                           preflight_reason="SESSION_LIMIT")
                result = NativeReceptionUI._fleet_store_text(state)
                self.assertIn("原接待停止状态待核验", result)
                self.assertNotIn("可开启", result)

    def test_off_recovery_blocker_survives_preflight_and_receive_warning(self):
        for stale, warning in ((True, False), (False, False), (True, True), (False, True)):
            with self.subTest(stale=stale, warning=warning):
                self.rows[self.sid] = self.blocked_state(
                    phase="OFF", reason="NOT_ENABLED", preflight_ready=stale,
                    preflight_phase="CHECKED" if stale else "")
                self.source.rows[self.sid] = warning
                self.ui._restore_auto_controls()
                self.ui.refresh_sessions()
                self.table.refresh_sessions()
                for i in range(self.ui.shop_list.count()):
                    item = self.ui.shop_list.item(i)
                    if item.data(Qt.ItemDataRole.UserRole) == self.sid:
                        sidebar = item.data(Qt.ItemDataRole.AccessibleTextRole)
                        break
                else:
                    self.fail("synthetic shop not found")
                tool, manager = self.ui.auto_status_label.text(), self.row_text(self.sid)
                for value in (tool, sidebar, manager):
                    self.assertIn("原接待停止状态待核验", value)
                    self.assertNotIn("可开启", value)
                if warning:
                    for value in (sidebar, manager):
                        self.assertIn("实时消息接收结果待核验", value)
                self.assert_preserved()


if __name__ == "__main__":
    unittest.main()
