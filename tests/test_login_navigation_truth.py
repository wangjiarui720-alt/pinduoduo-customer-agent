"""Offline checks: requesting a login page is not proof of logout."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication
from tests import test_native_reception as fixtures


class LoginNavigationTruthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.NativeReceptionTests.setUp(self)
        self.sid = self.a["session_id"]
        self.ui.open_session(self.sid)
        self.page = self.ui.browsers[self.sid]
        self.page.login = Mock()
        self.fleet = SimpleNamespace(pause=Mock())
        self.login = SimpleNamespace(authorize=Mock(return_value=True))

    def tearDown(self):
        fixtures.NativeReceptionTests.tearDown(self)

    def _invoke(self, action=None):
        with patch.object(self.ui, "fleet", self.fleet), \
             patch.object(self.ui, "shop_login", self.login), \
             patch.object(self.ui, "_set_auto_enabled") as disable:
            if action is None:
                self.ui._logout_current()
            else:
                self.ui._navigate_platform(action)
            return disable

    def _navigate_result(self, action="login"):
        with patch.object(self.ui, "fleet", self.fleet), \
             patch.object(self.ui, "shop_login", self.login), \
             patch.object(self.ui, "_set_auto_enabled"):
            return self.ui._navigate_platform(action)

    def test_action_requests_pause_and_login_without_claiming_cookie_removal(self):
        disable = self._invoke()
        self.fleet.pause.assert_called_once_with([self.sid])
        disable.assert_called_once_with(self.sid, False)
        self.login.authorize.assert_called_once_with(self.sid)
        self.page.login.assert_called_once_with()
        text = self.ui.status.text()
        self.assertIn("已请求", text)
        self.assertIn("平台页面为准", text)
        self.assertNotIn("已清除", text)
        self.assertNotIn("已退出", text)
        self.assertIn("不代表已退出", self.ui.logout_button.toolTip())

    def test_relogin_keeps_duty_and_retires_identity_before_stopping_runtime(self):
        self.fleet.keeps_reception_on_login = Mock(return_value=True)
        old_probe = self.ui._identity_pending[self.sid] = object()
        self.ui.account_states[self.sid] = "verified"
        def observe_stop(_ids, *, explicit):
            self.assertFalse(explicit)
            self.assertNotEqual(self.ui.account_states.get(self.sid), "verified")
            self.assertIsNot(self.ui._identity_pending.get(self.sid), old_probe)
        self.fleet.pause.side_effect = observe_stop
        self.assertEqual(self._navigate_result(), "REQUESTED")
        self.assertIs(self.registry.get(self.sid)["auto_reply_enabled"], True)
        self.fleet.pause.assert_called_once_with([self.sid], explicit=False)
        self.login.authorize.assert_called_once_with(self.sid)
        self.page.login.assert_called_once_with()
        self.assertNotIn(self.sid, self.ui._identity_pending)
        self.assertIn("已保留", self.ui.status.text())

    def test_explicit_pause_and_login_still_turns_only_this_shop_off(self):
        self.fleet.keeps_reception_on_login = Mock(return_value=True)
        self._invoke()
        self.assertIs(self.registry.get(self.sid)["auto_reply_enabled"], False)
        self.assertIs(self.registry.get(self.b["session_id"])["auto_reply_enabled"], True)
        self.fleet.pause.assert_called_once_with([self.sid])
        self.page.login.assert_called_once_with()

    def test_manager_relogin_on_duty_shop_preserves_its_saved_preference(self):
        from ui.reception_shop_manager import ReceptionShopManagerUI

        self.fleet.keeps_reception_on_login = Mock(return_value=True)
        self.fleet.metadata = lambda: {"ready": 0, "preparing": 0, "total": 2}
        self.fleet.store_metadata = lambda _sid: {"desired": True}
        with patch.object(self.ui, "fleet", self.fleet), \
             patch.object(self.ui, "shop_login", self.login), \
             patch.object(self.ui, "_set_auto_enabled"):
            manager = ReceptionShopManagerUI(self.ui)
            self.addCleanup(manager.deleteLater)
            self.addCleanup(manager.close)
            activated = Mock()
            manager.activate_reception.connect(activated)
            self.assertTrue(manager.select_current_shop(self.sid))
            manager.login_selected()
            self.page.login.assert_called_once_with()
            activated.assert_called_once_with()
        self.fleet.pause.assert_called_once_with([self.sid], explicit=False)
        self.assertIs(self.registry.get(self.sid)["auto_reply_enabled"], True)

    def test_changed_shop_while_reading_relogin_preference_aborts_before_pause(self):
        def switch(_sid):
            self.ui.current_session_id = self.b["session_id"]
            return True
        self.fleet.keeps_reception_on_login = switch
        self.assertEqual(self._navigate_result(), "NOT_REQUESTED")
        self.fleet.pause.assert_not_called()
        self.login.authorize.assert_not_called()
        self.page.login.assert_not_called()
        self.assertIs(self.registry.get(self.sid)["auto_reply_enabled"], True)

    def test_no_browser_does_not_claim_a_request_or_pause(self):
        with patch.object(self.ui, "browsers", {}):
            self._invoke()
        self.assertIn("未请求", self.ui.status.text())
        self.fleet.pause.assert_not_called()
        self.login.authorize.assert_not_called()
        self.page.login.assert_not_called()

    def test_exception_and_explicit_false_do_not_claim_success(self):
        for result in (RuntimeError("offline test"), False):
            with self.subTest(result=type(result).__name__):
                self.page.login.reset_mock()
                self.page.login.side_effect = result if isinstance(result, Exception) else None
                self.page.login.return_value = None if isinstance(result, Exception) else result
                self._invoke()
                self.assertIn("未完成", self.ui.status.text())
                self.assertNotIn("已清除", self.ui.status.text())

    def test_pause_exception_does_not_request_login(self):
        self.fleet.pause.side_effect = RuntimeError("offline test")
        self._invoke()
        self.page.login.assert_not_called()
        self.login.authorize.assert_not_called()
        self.assertIn("未完成", self.ui.status.text())

    def test_authorizer_exception_does_not_claim_login_was_opened(self):
        self.login.authorize.side_effect = RuntimeError("offline test")
        self._invoke()
        self.fleet.pause.assert_called_once_with([self.sid])
        self.page.login.assert_not_called()
        self.assertIn("未完成", self.ui.status.text())
        self.assertNotIn("已清除", self.ui.status.text())

    def test_pdd_authorize_false_reports_unverified_after_navigation(self):
        self.login.authorize.return_value = False
        self._invoke("login")
        self.page.login.assert_called_once_with()
        self.assertIn("核验准备未完成", self.ui.status.text())
        self.assertNotIn("已清除", self.ui.status.text())

    def test_pdd_only_authorizer_false_does_not_mislabel_douyin(self):
        self.ui.open_session(self.b["session_id"])
        self.ui.browsers[self.b["session_id"]].login = Mock()
        self.login.authorize.return_value = False
        self._invoke("login")
        self.assertIn("已请求", self.ui.status.text())
        self.assertNotIn("拼多多账号核验", self.ui.status.text())

    def test_navigation_result_distinguishes_requested_unverified_and_failure(self):
        self.assertEqual(self._navigate_result(), "REQUESTED")
        self.login.authorize.return_value = False
        self.assertEqual(self._navigate_result(), "AUTHORIZATION_UNVERIFIED")
        self.page.login.return_value = False
        self.assertEqual(self._navigate_result(), "NOT_REQUESTED")
        self.assertIn("未完成", self.ui.status.text())

    def test_missing_pdd_authorizer_does_not_claim_authorization_ready(self):
        with patch.object(self.ui, "fleet", self.fleet), \
             patch.object(self.ui, "shop_login", None), \
             patch.object(self.ui, "_set_auto_enabled"):
            result = self.ui._navigate_platform("login")
        self.page.login.assert_called_once_with()
        self.assertEqual(result, "AUTHORIZATION_UNVERIFIED")
        self.assertIn("核验准备未完成", self.ui.status.text())

    def test_other_navigation_keeps_existing_actions_and_reports_result(self):
        self.page.open_workbench = Mock()
        self.assertEqual(self._navigate_result("open_workbench"), "REQUESTED")
        self.page.open_workbench.assert_called_once_with()
        self.fleet.pause.assert_not_called()
        self.login.authorize.assert_not_called()
        self.page.open_workbench.return_value = False
        self.assertEqual(self._navigate_result("open_workbench"), "NOT_REQUESTED")

    def test_pause_reentry_to_another_shop_never_navigates_old_page(self):
        def change_shop(_ids):
            self.ui.current_session_id = self.b["session_id"]
            self.ui.status.setText("新店状态")
        self.fleet.pause.side_effect = change_shop
        self.assertEqual(self._navigate_result(), "NOT_REQUESTED")
        self.page.login.assert_not_called()
        self.login.authorize.assert_not_called()
        self.assertEqual(self.ui.status.text(), "新店状态")

    def test_wrong_visible_page_never_pauses_or_navigates_selected_shop(self):
        other_page = self.ui.ensure_session_browser(self.b["session_id"])
        self.ui.pages.setCurrentWidget(other_page)
        self.assertEqual(self.ui.current_session_id, self.sid)
        self.assertEqual(self._navigate_result(), "NOT_REQUESTED")
        self.fleet.pause.assert_not_called()
        self.login.authorize.assert_not_called()
        self.page.login.assert_not_called()
        self.assertIn("重新选择店铺", self.ui.status.text())

    def test_page_reentry_during_pause_stops_before_authorization_and_login(self):
        other_page = self.ui.ensure_session_browser(self.b["session_id"])
        self.fleet.pause.side_effect = lambda _ids: self.ui.pages.setCurrentWidget(other_page)
        self.assertEqual(self._navigate_result(), "NOT_REQUESTED")
        self.fleet.pause.assert_called_once_with([self.sid])
        self.login.authorize.assert_not_called()
        self.page.login.assert_not_called()
        self.assertIn("重新选择店铺", self.ui.status.text())

    def test_record_removed_or_binding_changed_during_authorize_cannot_navigate(self):
        get_record = self.registry.get
        changes = (
            ("removed", None),
            ("platform", "douyin"),
            ("shop_id", "synthetic-shop-changed"),
            ("user_id", "synthetic-user-changed"),
            ("profile_dir", "synthetic-profile-changed"),
            ("cache_dir", "synthetic-cache-changed"),
            ("legacy_account", {"channel_name": "pinduoduo", "shop_id": "synthetic-shop"}),
            ("created_at", -1),
        )
        for field, value in changes:
            with self.subTest(field=field):
                state = {"changed": False}
                self.page.login.reset_mock()
                self.login.authorize.reset_mock()

                def read(sid):
                    record = get_record(sid)
                    if sid == self.sid and state["changed"]:
                        if field == "removed":
                            return None
                        record[field] = value
                    return record

                def authorize(_sid):
                    state["changed"] = True
                    return True

                self.login.authorize.side_effect = authorize
                with patch.object(self.registry, "get", side_effect=read):
                    self.assertEqual(self._navigate_result(), "NOT_REQUESTED")
                self.page.login.assert_not_called()
                self.assertIn("重新选择店铺", self.ui.status.text())
                self.assertNotIn("synthetic-", self.ui.status.text())

    def test_unreadable_initial_record_does_not_pause_or_navigate(self):
        with patch.object(self.registry, "get", side_effect=OSError("offline test")):
            self.assertEqual(self._navigate_result(), "NOT_REQUESTED")
        self.fleet.pause.assert_not_called()
        self.login.authorize.assert_not_called()
        self.page.login.assert_not_called()
        self.assertIn("记录不可核对", self.ui.status.text())

    def test_binding_changed_during_login_does_not_overwrite_new_status(self):
        get_record = self.registry.get
        state = {"changed": False}

        def read(sid):
            record = get_record(sid)
            if sid == self.sid and state["changed"]:
                record["user_id"] = "synthetic-changed"
            return record

        def login():
            state["changed"] = True
            self.ui.status.setText("新状态")

        self.page.login.side_effect = login
        with patch.object(self.registry, "get", side_effect=read):
            self.assertEqual(self._navigate_result(), "REQUESTED")
        self.assertEqual(self.ui.status.text(), "新状态")

    def test_unrelated_record_changes_do_not_interrupt_navigation(self):
        get_record = self.registry.get
        state = {"changed": False}

        def read(sid):
            record = get_record(sid)
            if sid == self.sid and state["changed"]:
                record["display_name"] = "重命名后的模拟店"
                record["last_opened_at"] += 1
            return record

        def authorize(_sid):
            state["changed"] = True
            return True

        self.login.authorize.side_effect = authorize
        with patch.object(self.registry, "get", side_effect=read):
            self.assertEqual(self._navigate_result(), "REQUESTED")
        self.page.login.assert_called_once_with()

    def test_login_reentry_does_not_overwrite_new_shop_status(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                self.ui.current_session_id = self.sid
                def change_shop():
                    self.ui.current_session_id = self.b["session_id"]
                    self.ui.status.setText("新店状态")
                    if fail:
                        raise RuntimeError("offline test")
                self.page.login.side_effect = change_shop
                self.assertEqual(self._navigate_result(), "NOT_REQUESTED" if fail else "REQUESTED")
                self.assertEqual(self.ui.status.text(), "新店状态")

    def test_replaced_browser_does_not_receive_old_browser_status(self):
        replacement = Mock()
        def replace_browser():
            self.ui.browsers[self.sid] = replacement
            self.ui.status.setText("新页面状态")
        self.page.login.side_effect = replace_browser
        try:
            self.assertEqual(self._navigate_result(), "REQUESTED")
            self.assertEqual(self.ui.status.text(), "新页面状态")
        finally:
            self.ui.browsers[self.sid] = self.page

    def test_faulted_context_does_not_trigger_login_or_override_warning(self):
        self.ui._shop_switch_faulted = True
        self._invoke()
        self.assertIn("未恢复", self.ui.status.text())
        self.fleet.pause.assert_not_called()
        self.page.login.assert_not_called()

    def test_navigation_labels_fit_the_existing_tools_menu(self):
        self.ui.resize(900, 650)
        self.ui.show()
        self.ui.shop_tools_menu.show()
        self.app.processEvents()
        # 前序用例关闭 _HumanInterventionPopup 后，offscreen 的 popup 状态
        # 复位延迟一拍：首次 show() 可能被吞（isVisible False）。重复 show
        # 与真实用户点击路径等价（菜单总是 popup 链中最后一个）。
        self.ui.shop_tools_menu.show()
        self.app.processEvents()
        for button in (self.ui.login_button, self.ui.logout_button,
                       self.ui.workbench_button, self.ui.refresh_button):
            with self.subTest(text=button.text()):
                self.assertTrue(button.isVisible())
                self.assertGreaterEqual(button.contentsRect().width() - 8,
                                        button.fontMetrics().horizontalAdvance(button.text()))
        self.ui.shop_tools_menu.hide()


if __name__ == "__main__":
    unittest.main()
