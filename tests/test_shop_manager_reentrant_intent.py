"""Isolated regression for manager actions superseded during reentrant calls."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import test_shop_manager_login_scope as fixtures
from PyQt6.QtCore import Qt


class ShopManagerReentrantIntentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ShopManagerLoginScopeTests.setUpClass()
        cls.app = fixtures.ShopManagerLoginScopeTests.app

    def setUp(self):
        fixtures.ShopManagerLoginScopeTests.setUp(self)
        self.assertTrue(self.ui.select_current_shop(self.a))

    def tearDown(self):
        fixtures.ShopManagerLoginScopeTests.tearDown(self)

    def switch(self, roundtrip=False):
        self.ui.select_current_shop(self.b)
        if roundtrip:
            self.ui.select_current_shop(self.a)

    def assert_superseded(self):
        self.assertFalse(self.activated)
        self.assertIn("原店", self.ui.status_label.text())
        self.assertIn("可能", self.ui.status_label.text())
        self.assertIn("无法确认已撤回", self.ui.status_label.text())

    def test_selection_during_open_stops_before_pause_or_login(self):
        original = self.host.open_session
        self.host.open_session = Mock(side_effect=lambda sid: (original(sid), self.switch()))
        self.ui.login_selected()
        self.assertEqual(self.ui._selected_sid(), self.b)
        self.assertEqual(self.events, [])
        self.assert_superseded()

    def test_click_selection_roundtrip_during_open_retires_first_action(self):
        original = self.host.open_session

        def open_and_select(sid):
            original(sid)
            rows = {self.ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole): i
                    for i in range(self.ui.table.rowCount())}
            self.ui.table.selectRow(rows[self.b])
            self.ui.table.selectRow(rows[self.a])

        self.host.open_session = Mock(side_effect=open_and_select)
        self.ui.login_selected()
        self.assertEqual(self.ui._selected_sid(), self.a)
        self.assertEqual(self.events, [])
        self.assert_superseded()

    def test_reentrant_pause_does_not_continue_policy_or_login(self):
        def pause(ids):
            self.events.append(("pause", tuple(ids)))
            self.switch(roundtrip=True)
        self.host.fleet.pause.side_effect = pause
        self.ui.login_selected()
        self.assertEqual(self.events, [("pause", (self.a,))])
        self.assert_superseded()
        self.host.pause_native_auto = Mock()
        self.assertTrue(self.ui.pause_all_button.isEnabled())
        self.ui._pause_all()
        self.host.pause_native_auto.assert_called_once()

    def test_reentrant_disable_does_not_update_policy_or_login(self):
        def disable(sid, value):
            self.events.append(("enabled", sid, value))
            self.switch()
        self.host._set_auto_enabled.side_effect = disable
        self.ui.login_selected()
        self.assertEqual(self.events, [("pause", (self.a,)), ("enabled", self.a, False)])
        self.assert_superseded()

    def test_reentrant_policy_does_not_authorize_or_login(self):
        def policy(sid, **kwargs):
            self.events.append(("policy", sid, kwargs["auto_reply_enabled"]))
            self.switch(roundtrip=True)
        self.registry.set_reply_policy.side_effect = policy
        self.ui.login_selected()
        self.assertEqual(self.events, [("pause", (self.a,)), ("enabled", self.a, False),
                                       ("policy", self.a, False)])
        self.assert_superseded()

    def test_reentrant_authorize_does_not_navigate(self):
        def authorize(sid):
            self.events.append(("authorize", sid))
            self.switch()
            return True
        self.host.shop_login.authorize.side_effect = authorize
        self.ui.login_selected()
        self.assertEqual([entry[0] for entry in self.events], ["pause", "enabled", "policy", "authorize"])
        self.assert_superseded()

    def test_selection_change_inside_login_warns_request_may_have_happened(self):
        def login():
            self.events.append(("login", self.a))
            self.switch(roundtrip=True)
        self.host.browsers[self.a].login.side_effect = login
        self.ui.login_selected()
        self.assertEqual([entry[0] for entry in self.events], ["pause", "enabled", "policy", "authorize", "login"])
        self.host.browsers[self.a].login.assert_called_once()
        self.assert_superseded()

    def test_selection_change_inside_failed_login_still_warns_unknown(self):
        def login():
            self.events.append(("login", self.a))
            self.switch()
            raise RuntimeError("simulated after invocation")
        self.host.browsers[self.a].login.side_effect = login
        self.ui.login_selected()
        self.host.browsers[self.a].login.assert_called_once()
        self.assert_superseded()

    def test_guard_exception_prevents_all_native_side_effects(self):
        def invalid_guard():
            raise RuntimeError("simulated guard failure")
        result = self.host._navigate_platform("login", context_guard=invalid_guard)
        self.assertEqual(result, "NOT_REQUESTED")
        self.assertEqual(self.events, [])

    def test_registry_lookup_roundtrip_after_pause_retires_action(self):
        armed = {"value": False}
        original_get = self.registry.get

        def pause(ids):
            self.events.append(("pause", tuple(ids)))
            armed["value"] = True

        def get(sid):
            record = original_get(sid)
            if armed["value"]:
                armed["value"] = False
                self.switch(roundtrip=True)
            return record

        self.host.fleet.pause.side_effect = pause
        with patch.object(self.registry, "get", side_effect=get):
            self.ui.login_selected()
        self.assertEqual(self.events, [("pause", (self.a,))])
        self.assert_superseded()

    def test_selected_sid_lookup_roundtrip_after_pause_retires_action(self):
        armed = {"value": False}
        original_selected = self.ui._selected_sid

        def pause(ids):
            self.events.append(("pause", tuple(ids)))
            armed["value"] = True

        def selected():
            if armed["value"]:
                armed["value"] = False
                self.switch(roundtrip=True)
            return original_selected()

        self.host.fleet.pause.side_effect = pause
        with patch.object(self.ui, "_selected_sid", side_effect=selected):
            self.ui.login_selected()
        self.assertEqual(self.events, [("pause", (self.a,))])
        self.assert_superseded()

    def test_initial_registry_failure_after_selection_change_does_not_pollute_status(self):
        original_get = self.registry.get
        triggered = {"value": False}

        def get(sid):
            if sid == self.a and not triggered["value"]:
                triggered["value"] = True
                self.switch()
                return None
            return original_get(sid)

        self.host.status.reset_mock()
        with patch.object(self.registry, "get", side_effect=get):
            result = self.host._navigate_platform("login", context_guard=lambda: self.ui._selected_sid() == self.a)
        self.assertEqual(result, "NOT_REQUESTED")
        self.assertEqual(self.events, [])
        self.host.status.setText.assert_not_called()

    def test_superseded_notice_is_global_and_survives_refresh(self):
        original = self.host.open_session
        self.host.open_session = Mock(side_effect=lambda sid: (original(sid), self.switch()))
        self.ui.login_selected()
        self.assertIsNone(self.ui._login_navigation_notice)
        self.ui.refresh_sessions()
        self.assertIn("上一项操作的目标已变化", self.ui.status_label.text())
        self.assertIn("原店", self.ui.status_label.text())

    def test_open_without_login_also_respects_new_selection(self):
        original = self.host.open_session
        self.host.open_session = Mock(side_effect=lambda sid: (original(sid), self.switch()))
        self.ui.open_selected()
        self.assertEqual(self.ui._selected_sid(), self.b)
        self.assertEqual(self.events, [])
        self.assert_superseded()


if __name__ == "__main__":
    unittest.main()
