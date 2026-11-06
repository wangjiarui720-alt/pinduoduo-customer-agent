import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QMessageBox

from tests import test_reception_shop_manager as fixtures


class ShopManagerRowIntentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionShopManagerTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.ReceptionShopManagerTests(methodName="runTest")
        self.fixture.setUp()
        self.ui = self.fixture.ui
        self.host = self.fixture.host
        self.a = self.fixture.a["session_id"]
        self.b = self.fixture.b["session_id"]
        self.host.tool_requested = SimpleNamespace(emit=Mock())
        self.host.delete_session = Mock()

    def tearDown(self):
        self.fixture.tearDown()

    def _select(self, sid):
        self.fixture.choose(sid)

    def _redirect_on_a(self, return_to_a=False):
        active = False

        def redirect():
            nonlocal active
            if not active and self.ui._selected_sid() == self.a:
                active = True
                self._select(self.b)
                if return_to_a:
                    self._select(self.a)
        self.ui.table.itemSelectionChanged.connect(redirect)
        return redirect

    def test_normal_row_actions_use_clicked_store_even_with_same_names(self):
        self.fixture.registry.rename(self.a, "Same name")
        self.fixture.registry.rename(self.b, "Same name")
        self.ui.refresh_sessions()
        self._select(self.b)
        self.ui._select_and_act(self.a, "settings")
        self.assertEqual(self.host.settings_session_id, self.a)
        self.host.tool_requested.emit.assert_called_once_with("shop_settings")
        self._select(self.b)
        self.ui._select_and_act(self.a, "strategy")
        self.assertEqual(self.host.strategy_session_id, self.a)
        self._select(self.b)
        self.ui._select_and_act(self.a, "open")
        self.assertEqual(self.host.open_calls, [self.a])

    def test_already_selected_row_remains_actionable(self):
        self._select(self.a)
        self.ui._select_and_act(self.a, "settings")
        self.assertEqual(self.host.settings_session_id, self.a)

    def test_deleted_or_empty_row_does_not_dispatch(self):
        row = self.fixture.row(self.a)
        self.ui.table.takeItem(row, 0)
        self.ui._select_and_act(self.a, "settings")
        self.host.tool_requested.emit.assert_not_called()

    def test_multiple_same_target_selection_notifications_are_allowed(self):
        self._select(self.b)
        emitted = False
        def repeat_notification():
            nonlocal emitted
            if not emitted and self.ui._selected_sid() == self.a:
                emitted = True
                self.ui.table.itemSelectionChanged.emit()
        self.ui.table.itemSelectionChanged.connect(repeat_notification)
        self.ui._select_and_act(self.a, "settings")
        self.assertTrue(emitted)
        self.assertEqual(self.host.settings_session_id, self.a)

    def test_initial_empty_intermediate_is_allowed(self):
        self._select(self.b)
        original = self.ui.table.selectRow
        def select_with_empty_intermediate(row):
            self.ui.table.setCurrentCell(-1, -1)
            self.ui.table.clearSelection()
            original(row)
        with patch.object(self.ui.table, "selectRow", side_effect=select_with_empty_intermediate):
            self.ui._select_and_act(self.a, "settings")
        self.assertEqual(self.host.settings_session_id, self.a)

    def test_row_rebuild_for_same_target_remains_actionable(self):
        self._select(self.b)
        rebuilt = False
        def rebuild():
            nonlocal rebuilt
            if not rebuilt and self.ui._selected_sid() == self.a:
                rebuilt = True
                self.ui._row_snapshot = None
                self.ui.refresh_sessions()
        self.ui.table.itemSelectionChanged.connect(rebuild)
        self.ui._select_and_act(self.a, "settings")
        self.assertTrue(rebuilt)
        self.assertEqual(self.host.settings_session_id, self.a)

    def test_target_removed_during_selection_does_not_dispatch(self):
        self._select(self.b)
        removed = False
        def remove_target():
            nonlocal removed
            if not removed and self.ui._selected_sid() == self.a:
                removed = True
                self.fixture.registry.remove(self.a)
                self.ui._row_snapshot = None
                self.ui.refresh_sessions()
        self.ui.table.itemSelectionChanged.connect(remove_target)
        self.ui._select_and_act(self.a, "settings")
        self.assertTrue(removed)
        self.host.tool_requested.emit.assert_not_called()

    def test_reentrant_a_to_b_does_not_route_settings_strategy_or_open_to_b(self):
        for action in ("settings", "strategy", "open"):
            with self.subTest(action=action):
                self._select(self.b)
                redirect = self._redirect_on_a()
                self.ui._select_and_act(self.a, action)
                self.ui.table.itemSelectionChanged.disconnect(redirect)
                self.assertEqual(self.ui._selected_sid(), self.b)
                self.assertFalse(hasattr(self.host, "settings_session_id"))
                self.assertFalse(hasattr(self.host, "strategy_session_id"))
                self.assertEqual(self.host.open_calls, [])
                self.host.tool_requested.emit.assert_not_called()

    def test_reentrant_a_to_b_to_a_does_not_reuse_old_intent(self):
        self._select(self.b)
        self._redirect_on_a(return_to_a=True)
        self.ui._select_and_act(self.a, "settings")
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.assertFalse(hasattr(self.host, "settings_session_id"))
        self.host.tool_requested.emit.assert_not_called()

    def test_nested_selection_handlers_returning_to_a_do_not_hide_b(self):
        self._select(self.b)
        started = False
        returned = False
        def redirect_first():
            nonlocal started
            if not started and self.ui._selected_sid() == self.a:
                started = True
                self._select(self.b)
        def redirect_nested():
            nonlocal returned
            if started and not returned and self.ui._selected_sid() == self.b:
                returned = True
                self._select(self.a)
        self.ui.table.itemSelectionChanged.connect(redirect_first)
        self.ui.table.itemSelectionChanged.connect(redirect_nested)
        self.ui._select_and_act(self.a, "settings")
        self.assertTrue(started and returned)
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.host.tool_requested.emit.assert_not_called()

    def test_target_then_no_selection_then_target_invalidates_action(self):
        self._select(self.b)
        changed = False
        def clear_and_reselect():
            nonlocal changed
            if not changed and self.ui._selected_sid() == self.a:
                changed = True
                self.ui.table.setCurrentCell(-1, -1)
                self.ui.table.clearSelection()
                self._select(self.a)
        self.ui.table.itemSelectionChanged.connect(clear_and_reselect)
        self.ui._select_and_act(self.a, "settings")
        self.assertTrue(changed)
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.host.tool_requested.emit.assert_not_called()

    def test_already_selected_target_cleared_and_reselected_invalidates_action(self):
        self._select(self.a)
        original = self.ui.table.selectRow
        def interrupted_select(row):
            self.ui.table.setCurrentCell(-1, -1)
            self.ui.table.clearSelection()
            original(row)
        with patch.object(self.ui.table, "selectRow", side_effect=interrupted_select):
            self.ui._select_and_act(self.a, "settings")
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.host.tool_requested.emit.assert_not_called()

    def test_clear_selection_with_current_row_retained_invalidates_action(self):
        self._select(self.b)
        cleared = False
        def clear_only():
            nonlocal cleared
            if not cleared and self.ui._selected_sid() == self.a:
                cleared = True
                self.ui.table.clearSelection()
        self.ui.table.itemSelectionChanged.connect(clear_only)
        self.ui._select_and_act(self.a, "settings")
        self.assertTrue(cleared)
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.assertEqual(self.ui.table.selectionModel().selectedRows(), [])
        self.host.tool_requested.emit.assert_not_called()

    def test_current_row_without_selection_can_be_selected_and_used(self):
        self._select(self.a)
        self.ui.table.clearSelection()
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.assertEqual(self.ui.table.selectionModel().selectedRows(), [])
        self.ui._select_and_act(self.a, "settings")
        self.assertEqual(self.host.settings_session_id, self.a)

    def test_nested_row_action_does_not_dispatch_twice(self):
        self._select(self.b)
        entered = False
        def nested():
            nonlocal entered
            if not entered and self.ui._selected_sid() == self.a:
                entered = True
                self.ui._select_and_act(self.a, "strategy")
                self.ui._select_and_act(self.b, "strategy")
        self.ui.table.itemSelectionChanged.connect(nested)
        self.ui._select_and_act(self.a, "strategy")
        self.assertTrue(entered)
        self.assertEqual(self.host.strategy_session_id, self.a)
        self.host.tool_requested.emit.assert_called_once_with("shop_strategy")

    def test_synchronous_navigation_callback_cannot_reenter_row_action(self):
        def reenter(_name):
            self.ui._select_and_act(self.a, "strategy")
        self.host.tool_requested.emit.side_effect = reenter
        self.ui._select_and_act(self.a, "strategy")
        self.host.tool_requested.emit.assert_called_once_with("shop_strategy")

    def test_independent_later_row_actions_are_not_blocked(self):
        self.ui._select_and_act(self.a, "strategy")
        self.ui._select_and_act(self.a, "strategy")
        self.assertEqual(self.host.tool_requested.emit.call_count, 2)

    def test_delete_keeps_clicked_target_and_confirmation(self):
        self._select(self.b)
        with patch("ui.reception_shop_manager.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            self.ui._select_and_act(self.a, "delete")
        self.host.delete_session.assert_called_once_with(self.a)

    def test_reentrant_delete_does_not_submit_request(self):
        self._select(self.b)
        self._redirect_on_a()
        with patch("ui.reception_shop_manager.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes) as question:
            self.ui._select_and_act(self.a, "delete")
        question.assert_not_called()
        self.host.delete_session.assert_not_called()


if __name__ == "__main__":
    unittest.main()
