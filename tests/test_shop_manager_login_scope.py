"""Store-management relogin must use the owned shop's existing UI path."""
import os
import tempfile
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QItemSelectionModel, Qt
from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeBrowser, FakeNativeHost
from ui.native_reception import NativeReceptionUI
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopManagerLoginScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("pinduoduo", "模拟店 A")["session_id"]
        self.b = self.registry.create("douyin", "模拟店 B")["session_id"]
        self.host = FakeNativeHost(self.registry)
        self.host.browsers[self.a] = FakeBrowser(self.registry.get(self.a))
        self.host.browsers[self.b] = FakeBrowser(self.registry.get(self.b))
        self.host.open_session(self.a)
        self.host.open_calls.clear()
        self.host.status = Mock()
        self.host._disposed = False
        self.host._shop_context_blocked = lambda: False
        self.events = []
        self.host.fleet = SimpleNamespace(
            pause=Mock(side_effect=lambda ids: self.events.append(("pause", tuple(ids)))),
            metadata=lambda: {"ready": 0, "preparing": 0, "total": 2},
            store_metadata=lambda _sid: {"desired": False})
        self.host._fleet_store_text = lambda _state: "未运行"
        self.host._set_auto_enabled = Mock(side_effect=lambda sid, value: self.events.append(("enabled", sid, value)))
        self.host.shop_login = SimpleNamespace(authorize=Mock(
            side_effect=lambda sid: self.events.append(("authorize", sid)) or True))
        self.policy = patch.object(self.registry, "set_reply_policy", side_effect=lambda sid, **kw:
                                   self.events.append(("policy", sid, kw["auto_reply_enabled"])))
        self.policy.start()
        self.host._navigate_platform = MethodType(NativeReceptionUI._navigate_platform, self.host)
        for sid in (self.a, self.b):
            self.host.browsers[sid].login = Mock(side_effect=lambda sid=sid: self.events.append(("login", sid)))
        self.ui = ReceptionShopManagerUI(self.host)
        self.activated = []
        self.ui.activate_reception.connect(lambda: self.activated.append(True))

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.policy.stop()
        self.folder.cleanup()

    def test_manual_reception_remains_reachable_when_automatic_reception_is_unsupported(self):
        self.host.fleet.store_metadata = lambda _: {
            "phase": "BLOCKED", "reason": "PLATFORM_UNSUPPORTED",
            "desired": False, "enabled": False, "ready": False,
        }
        self.ui.refresh_sessions()
        self.assertTrue(self.ui.select_current_shop(self.b))
        self.ui.open_selected()
        self.assertEqual(self.host.open_calls, [self.b])
        self.assertEqual(self.activated, [True])
        self.assertEqual(self.events, [])

    def test_selection_without_current_cell_change_enables_only_the_selected_shop(self):
        self.assertTrue(self.ui.select_current_shop(self.a))
        table = self.ui.table
        row = next(row for row in range(table.rowCount())
                   if table.item(row, 0).data(Qt.ItemDataRole.UserRole) == self.b)
        flags = QItemSelectionModel.SelectionFlag
        table.selectionModel().select(table.model().index(row, 0), flags.ClearAndSelect | flags.Rows)
        self.assertEqual(self.ui._row_action_selected_sid(), self.b)
        self.assertTrue(self.ui.login_button.isEnabled())
        table.clearSelection()
        self.assertFalse(self.ui.login_button.isEnabled())
        self.assertIn("先选择", self.ui.login_button.accessibleDescription())
        self.assertIn("先选择", self.ui.open_button.accessibleDescription())
        self.assertEqual(self.events, [])

    def test_relogin_delegates_owned_shop_pause_authorize_and_navigation_in_order(self):
        self.assertTrue(self.ui.select_current_shop(self.b))
        self.ui.login_selected()
        self.assertEqual(self.events, [("pause", (self.b,)), ("enabled", self.b, False),
                                       ("policy", self.b, False), ("authorize", self.b),
                                       ("login", self.b)])
        self.assertEqual(self.activated, [True])
        self.assertEqual(self.host.current_session_id, self.b)
        self.host.browsers[self.a].login.assert_not_called()

    def test_pdd_unverified_authorization_requests_login_but_stays_with_clear_warning(self):
        self.host.shop_login.authorize.return_value = False
        self.host.shop_login.authorize.side_effect = lambda sid: self.events.append(("authorize", sid)) or False
        self.assertTrue(self.ui.select_current_shop(self.a))
        self.ui.login_selected()
        self.host.browsers[self.a].login.assert_called_once()
        self.assertEqual(self.activated, [])
        self.assertIn("已请求打开登录页", self.ui.status_label.text())
        self.assertIn("核验准备未完成", self.ui.status_label.text())
        self.assertIn("进入接待", self.ui.status_label.text())

    def test_open_failure_or_wrong_visible_page_never_requests_login(self):
        self.assertTrue(self.ui.select_current_shop(self.b))
        self.host.fail_open = True
        self.ui.login_selected()
        self.assertEqual(self.events, [])
        self.assertEqual(self.activated, [])
        self.host.fail_open = False
        self.host.pages.currentWidget = lambda: self.host.browsers[self.a]
        self.ui.login_selected()
        self.assertEqual(self.events, [])
        self.assertEqual(self.activated, [])
        self.assertIn("未能确认打开", self.ui.status_label.text())

    def test_deleted_or_faulted_target_does_not_navigate(self):
        self.assertTrue(self.ui.select_current_shop(self.b))
        for attribute in ("deleting", "faulted"):
            with self.subTest(attribute=attribute):
                self.host._deleting_sessions = {self.b} if attribute == "deleting" else set()
                self.host._shop_switch_faulted = attribute == "faulted"
                self.ui.login_selected()
                self.assertEqual(self.events, [])
                self.assertEqual(self.activated, [])

    def test_login_request_followed_by_store_or_browser_change_cannot_activate_wrong_page(self):
        for change in ("store", "browser"):
            with self.subTest(change=change):
                self.host.current_session_id = self.a
                self.host.browsers[self.b] = FakeBrowser(self.registry.get(self.b))
                def navigate_then_change():
                    self.events.append(("login", self.b))
                    if change == "store":
                        self.host.current_session_id = self.a
                    else:
                        self.host.browsers[self.b] = FakeBrowser(self.registry.get(self.b))
                self.host.browsers[self.b].login = Mock(side_effect=navigate_then_change)
                self.assertTrue(self.ui.select_current_shop(self.b))
                self.ui.login_selected()
                self.assertEqual(self.activated, [])
                self.assertIn("已请求登录", self.ui.status_label.text())
                self.assertIn("无法确认", self.ui.status_label.text())

    def test_failed_or_missing_navigation_does_not_claim_no_side_effect(self):
        self.assertTrue(self.ui.select_current_shop(self.b))
        def failed_after_attempt():
            self.events.append(("attempt", self.b))
            raise RuntimeError("fake failure after possible side effect")
        self.host.browsers[self.b].login = Mock(side_effect=failed_after_attempt)
        self.ui.login_selected()
        self.assertIn(("attempt", self.b), self.events)
        self.assertEqual(self.activated, [])
        self.assertIn("未能确认完成", self.ui.status_label.text())
        self.events.clear()
        self.host._navigate_platform = None
        self.ui.login_selected()
        self.assertEqual(self.events, [])
        self.assertEqual(self.activated, [])
        self.assertIn("未能确认完成", self.ui.status_label.text())

    def test_rebound_same_session_after_login_does_not_activate_new_binding(self):
        self.assertTrue(self.ui.select_current_shop(self.b))
        original_get = self.registry.get
        record = original_get(self.b)
        record["legacy_account"] = {"account": "old"}
        def get(sid):
            return record if sid == self.b else original_get(sid)
        def login_then_rebind():
            self.events.append(("login", self.b))
            record["legacy_account"]["account"] = "new"
        self.host.browsers[self.b].login = Mock(side_effect=login_then_rebind)
        with patch.object(self.registry, "get", side_effect=get):
            self.ui.login_selected()
        self.assertIn(("login", self.b), self.events)
        self.assertEqual(self.activated, [])
        self.assertIn("上次已请求登录", self.ui.status_label.text())
        self.assertIn("无法确认", self.ui.status_label.text())

    def test_last_unverified_notice_survives_timer_but_clears_on_other_shop(self):
        self.host.shop_login.authorize.side_effect = lambda sid: False
        self.assertTrue(self.ui.select_current_shop(self.a))
        self.ui.login_selected()
        for _ in range(2):
            self.ui.refresh_timer.timeout.emit()
            self.assertIn("上次已请求打开登录页", self.ui.status_label.text())
            self.assertIn("当时平台账号核验准备未完成", self.ui.status_label.text())
        self.assertTrue(self.ui.select_current_shop(self.b))
        self.assertNotIn("上次已请求打开登录页", self.ui.status_label.text())
        self.assertIsNone(self.ui._login_navigation_notice)

    def test_read_or_directory_error_has_priority_over_previous_notice(self):
        self.host.shop_login.authorize.side_effect = lambda sid: False
        self.assertTrue(self.ui.select_current_shop(self.a))
        self.ui.login_selected()
        with patch.object(self.registry, "list_sessions", side_effect=OSError("fake read")):
            self.ui.refresh_sessions()
            self.assertIn("读取失败", self.ui.status_label.text())
            self.assertNotIn("上次已请求", self.ui.status_label.text())
        self.ui.refresh_sessions()
        self.assertIn("上次已请求", self.ui.status_label.text())
        with patch("core.reception_shop_directory.ReceptionShopDirectory.synchronize",
                   side_effect=OSError("fake directory")):
            self.ui.refresh_sessions()
            self.assertIn("本地编号暂不可用", self.ui.status_label.text())
            self.assertNotIn("上次已请求", self.ui.status_label.text())
        self.ui.refresh_sessions()
        self.assertIn("上次已请求", self.ui.status_label.text())

    def test_retry_clears_notice_when_request_is_accepted(self):
        self.host.shop_login.authorize.side_effect = lambda sid: False
        self.assertTrue(self.ui.select_current_shop(self.a))
        self.ui.login_selected()
        self.assertIn("上次已请求", self.ui.status_label.text())
        self.host.shop_login.authorize.side_effect = lambda sid: True
        self.ui.login_selected()
        self.assertEqual(self.activated, [True])
        self.assertIsNone(self.ui._login_navigation_notice)
        self.assertNotIn("上次已请求", self.ui.status_label.text())

    def test_result_from_old_selection_does_not_add_notice_to_new_selection(self):
        self.assertTrue(self.ui.select_current_shop(self.a))
        def switch_selection(_action, context_guard=None):
            self.ui.select_current_shop(self.b)
            return "NOT_REQUESTED"
        self.host._navigate_platform = switch_selection
        self.ui.login_selected()
        self.assertEqual(self.ui._selected_sid(), self.b)
        self.assertIsNone(self.ui._login_navigation_notice)
        self.assertIn("原店", self.ui.status_label.text())
        self.assertIn("无法确认已撤回", self.ui.status_label.text())
        self.assertNotIn("上次已请求打开登录页", self.ui.status_label.text())


if __name__ == "__main__":
    unittest.main()
