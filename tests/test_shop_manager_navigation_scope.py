"""Store-management navigation must not target a previous or missing shop."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopManagerNavigationScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("pinduoduo", "同名店铺")["session_id"]
        self.b = self.registry.create("douyin", "同名店铺")["session_id"]
        self.host = FakeNativeHost(self.registry)
        self.host.current_session_id = self.b
        self.host.management_session_id = self.a
        self.ui = ReceptionShopManagerUI(self.host)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def test_default_follows_current_not_old_card_and_explicit_id_is_exact(self):
        self.assertTrue(self.ui.select_current_shop())
        self.assertEqual(self.ui._selected_sid(), self.b)
        self.assertTrue(self.ui.select_current_shop(self.a))
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.assertEqual(self.host.current_session_id, self.b)
        self.assertEqual(self.host.open_calls, [])

    def test_missing_explicit_target_clears_previous_row_and_cannot_target_it(self):
        self.assertTrue(self.ui.select_current_shop(self.b))
        self.assertFalse(self.ui.select_current_shop("removed-session"))
        self.assertFalse(self.ui._selected_sid())
        self.assertIn("目标店铺", self.ui.status_label.text())
        self.assertIn("重新选择", self.ui.status_label.text())
        self.assertIsNone(self.ui._target())
        self.assertEqual(self.host.open_calls, [])

    def test_no_current_shop_clears_old_selection(self):
        self.assertTrue(self.ui.select_current_shop(self.a))
        self.host.current_session_id = ""
        self.assertFalse(self.ui.select_current_shop())
        self.assertFalse(self.ui._selected_sid())
        self.assertIn("尚未选择", self.ui.status_label.text())
        self.assertIsNone(self.ui._target())

    def test_read_failure_does_not_preserve_an_actionable_old_row(self):
        self.assertTrue(self.ui.select_current_shop(self.a))
        with patch.object(self.registry, "list_sessions", side_effect=OSError("offline")):
            self.assertFalse(self.ui.select_current_shop(self.b))
            self.assertTrue(self.ui._read_failed)
            self.assertFalse(self.ui._selected_sid())
            self.assertIsNone(self.ui._target())
            self.assertIn("读取失败", self.ui.status_label.text())
        self.assertTrue(self.ui.select_current_shop(self.b))
        self.assertEqual(self.ui._selected_sid(), self.b)

    def test_explicit_target_resets_filters_without_stealing_focus(self):
        self.ui.show()
        self.ui.search_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self.ui.search_edit.setText("不存在")
        self.app.processEvents()
        self.assertTrue(self.ui.search_edit.hasFocus())
        self.assertTrue(self.ui.select_current_shop(self.a))
        self.app.processEvents()
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.assertEqual(self.ui.search_edit.text(), "")
        self.assertTrue(self.ui.search_edit.hasFocus())
        self.assertEqual(self.host.open_calls, [])

    def test_nested_different_target_wins_using_real_manager(self):
        original = self.ui._row
        entered = []
        def nested(session):
            if not entered:
                entered.append(True)
                self.assertFalse(self.ui.select_current_shop(self.b))
            return original(session)
        with patch.object(self.ui, "_row", side_effect=nested):
            self.assertTrue(self.ui.select_current_shop(self.a))
        self.assertEqual(self.ui._selected_sid(), self.b)
        self.assertEqual(self.host.open_calls, [])

    def test_repeated_same_target_is_coalesced(self):
        original = self.ui._row
        calls = []
        def nested(session):
            calls.append(session["session_id"])
            self.ui.select_current_shop(self.a)
            return original(session)
        with patch.object(self.ui, "_row", side_effect=nested):
            self.assertTrue(self.ui.select_current_shop(self.a))
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.assertLessEqual(len(calls), 2)

    def test_continuously_changing_targets_are_bounded_and_clear_selection(self):
        original = self.ui._row
        calls = []
        def nested(session):
            calls.append(session["session_id"])
            active = self.ui._active_shop_navigation_target
            self.ui.select_current_shop(self.b if active == self.a else self.a)
            return original(session)
        with patch.object(self.ui, "_row", side_effect=nested):
            self.assertFalse(self.ui.select_current_shop(self.a))
        self.assertLessEqual(len(calls), 8)
        self.assertFalse(self.ui._selected_sid())
        self.assertIn("变化过快", self.ui.status_label.text())
        self.assertIsNone(self.ui._target())

    def test_nested_target_read_failure_clears_selection(self):
        sessions = self.registry.list_sessions()
        original = self.ui._row
        entered = []
        def nested(session):
            if not entered:
                entered.append(True)
                self.ui.select_current_shop(self.b)
            return original(session)
        with patch.object(self.registry, "list_sessions", side_effect=[sessions, OSError("offline")]), \
             patch.object(self.ui, "_row", side_effect=nested):
            self.assertFalse(self.ui.select_current_shop(self.a))
        self.assertTrue(self.ui._read_failed)
        self.assertFalse(self.ui._selected_sid())
        self.assertIn("读取失败", self.ui.status_label.text())
        self.assertIsNone(self.ui._target())

    def test_nested_navigation_disables_actions_but_keeps_pause(self):
        fleet = SimpleNamespace(metadata=lambda: {"ready": 0, "preparing": 0, "total": 2},
                                store_metadata=lambda _sid: {"desired": False},
                                set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.host.fleet = fleet
        self.host._fleet_store_text = lambda _state: "未运行"
        self.host.delete_session = Mock()
        self.ui._row_snapshot = None
        original = self.ui._row
        checked = []
        def nested(session):
            if not checked:
                checked.append(True)
                self.assertFalse(self.ui.start_all_button.isEnabled())
                self.assertTrue(self.ui.pause_all_button.isEnabled())
                self.assertIsNone(self.ui._target())
                self.ui._change_policy(self.a, "ai", False)
                self.ui._delete_sessions([self.a])
                self.ui.select_current_shop(self.b)
            return original(session)
        # Make the initial enabled state reflect the fake fleet as well.
        self.ui._update_controls()
        with patch.object(self.ui, "_row", side_effect=nested):
            self.assertTrue(self.ui.select_current_shop(self.a))
        self.assertEqual(self.ui._selected_sid(), self.b)
        fleet.pause.assert_not_called()
        fleet.set_ai_enabled.assert_not_called()
        self.host.delete_session.assert_not_called()


if __name__ == "__main__":
    unittest.main()
