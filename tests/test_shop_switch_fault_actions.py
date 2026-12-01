"""Locked shop context must not drive actions for a different visible page."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QApplication
from tests import test_shop_switch_failure_recovery as fixtures


class FaultedShopActionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.ShopSwitchFailureTests.setUp(self)
        self.ui.resize(1100, 650)
        self.ui.show()
        self.app.processEvents()
        self.browser_a = self.ui.browsers[self.aid]
        self.browser_b = self.ui.ensure_session_browser(self.bid)
        original = self.ui.pages.setCurrentWidget

        def cannot_restore(page):
            if page is self.a_page:
                raise RuntimeError("simulated rollback failure")
            return original(page)

        with patch.object(self.browser_b, "open", side_effect=RuntimeError("simulated open failure")), \
             patch.object(self.ui.pages, "setCurrentWidget", side_effect=cannot_restore):
            self.ui.open_session(self.bid)
        self.assertTrue(self.ui._shop_switch_faulted)
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertIs(self.ui.pages.currentWidget(), self.browser_b)
        self.assertFalse(self.ui.pages.isEnabled())

    def tearDown(self):
        fixtures.ShopSwitchFailureTests.tearDown(self)

    @staticmethod
    def tooltip_text(widget):
        document = QTextDocument()
        document.setHtml(widget.toolTip())
        return document.toPlainText()

    def test_current_shop_actions_are_disabled_and_direct_calls_are_inert(self):
        for name in ("refresh_button", "login_button", "logout_button", "workbench_button",
                     "delete_shop_button", "rename_shop_button", "page_zoom", "page_probe_button",
                     "remember_page_button", "auto_review_button"):
            with self.subTest(name=name):
                self.assertFalse(getattr(self.ui, name).isEnabled())
        self.assertTrue(self.ui.fleet_pause_button.isEnabled())
        self.browser_a.login = Mock()
        self.browser_a.open_workbench = Mock()
        self.browser_a.set_page_zoom = Mock()
        auth = Mock()
        source = self.ui.source_text.toPlainText()
        draft = self.ui.draft_text.toPlainText()
        with patch.object(self.ui, "shop_login", SimpleNamespace(authorize=auth)), \
             patch.object(self.ui, "_set_auto_enabled") as set_auto, \
             patch.object(self.ui.registry, "set_reply_policy") as policy, \
             patch.object(self.ui.registry, "rename") as rename, \
             patch.object(self.ui.registry, "set_custom_chat_url") as remember, \
             patch.object(self.ui, "delete_session") as delete, \
             patch.object(self.browser_a, "reload") as reload_page, \
             patch.object(self.browser_a, "selected_text") as selected, \
             patch("ui.native_reception.ReceptionDraftWorker") as worker, \
             patch("ui.native_reception.QApplication.clipboard") as clipboard, \
             patch("ui.native_reception.QInputDialog.getText") as input_dialog, \
             patch.object(self.ui, "_build_auto_candidate_dialog") as candidate:
            self.ui.reload_page()
            self.ui._navigate_platform("login")
            self.ui._navigate_platform("open_workbench")
            self.ui._logout_current()
            self.ui.remember_reception_page()
            self.ui.probe_page_structure()
            self.ui._page_probe_done("douyin", {})
            self.ui._page_zoom_selected(0)
            self.ui.delete_shop()
            self.ui.rename_shop()
            self.ui.read_selected_text()
            self.ui.generate_draft()
            self.ui.copy_draft()
            self.ui._show_auto_candidate()
            for call in (auth, set_auto, policy, rename, remember, delete, reload_page,
                         selected, worker, clipboard, input_dialog, candidate,
                         self.browser_a.login, self.browser_a.open_workbench, self.browser_a.set_page_zoom):
                call.assert_not_called()
        self.assertEqual(self.ui.source_text.toPlainText(), source)
        self.assertEqual(self.ui.draft_text.toPlainText(), draft)
        self.assertIn("仍可停止接待", self.ui.status.text())

    def test_async_updates_do_not_hide_warning_or_reenable_actions(self):
        banner = self.ui.shop_context_warning
        self.app.processEvents()
        self.assertTrue(banner.isVisible())
        self.assertIn("重新选择店铺", banner.text())
        self.assertIn("测试店铺A", banner.text())
        self.assertNotIn("测试店铺B", banner.text())
        self.assertIn("单店停止作用于", banner.text())
        scope_notice = "全部暂停会向当前接待目标和已打开页面请求暂停，请逐店核验状态。"
        self.assertIn(scope_notice, banner.text())
        self.assertIn(scope_notice, banner.accessibleName())
        self.assertIn(scope_notice, self.tooltip_text(banner))
        self.assertIn("测试店铺A", self.ui.auto_reply_button.toolTip())
        self.assertIn("测试店铺A", self.ui.pilot_button.toolTip())
        for clause in ("当前多店接待", "已打开页面", "不受当前筛选限制", "停止结果请逐店核验"):
            self.assertIn(clause, self.ui.fleet_pause_button.toolTip())
        self.assertEqual(self.tooltip_text(banner), banner.text())
        self.assertEqual(banner.accessibleName(), banner.text())
        self.ui._page_state_changed(self.aid, "ready", "模拟后台页面就绪")
        self.ui._auto_draft_ready(self.aid, "买家问题", "待核对草稿", "建议")
        self.ui._restore_auto_controls()
        self.ui._restore_page_zoom()
        self.assertTrue(banner.isVisible())
        self.assertFalse(self.ui.auto_review_button.isEnabled())
        self.assertFalse(self.ui.page_zoom.isEnabled())
        self.assertIn(self.aid, self.ui.auto_candidates)

    def test_unknown_or_long_target_name_is_safe_and_does_not_hide_warning(self):
        banner = self.ui.shop_context_warning
        with patch.object(self.ui.registry, "get", return_value=None):
            self.ui._update_shop_context_warning()
        self.assertIn("上一家店（名称待核验）", banner.text())
        self.assertIn("名称待核验", self.ui.auto_reply_button.toolTip())
        long_name = "<b>模拟店</b><img src='fake'>" + "长" * 70
        with patch.object(self.ui.registry, "get", return_value={"display_name": long_name}):
            self.ui._update_shop_context_warning()
        self.assertEqual(banner.textFormat(), Qt.TextFormat.PlainText)
        self.assertLess(len(banner.text()), 110)
        self.assertIn("…", banner.text())
        self.assertIn(long_name, self.tooltip_text(banner))
        self.assertIn(long_name, banner.accessibleName())
        self.assertIn(long_name, self.tooltip_text(self.ui.auto_reply_button))
        self.assertIn(long_name, self.tooltip_text(self.ui.pilot_button))
        self.assertIn("&lt;b&gt;", banner.toolTip())
        self.assertNotIn("<b>模拟店</b>", banner.toolTip())
        self.assertIn("&lt;img", banner.toolTip())
        self.assertNotIn("<img", banner.toolTip())
        self.assertTrue(banner.isVisible())

    def test_programmatic_editor_signals_do_not_overwrite_old_shop_draft(self):
        original = dict(self.ui.draft_states[self.aid])
        with patch.object(self.ui, "_pause_for_manual_edit") as pause:
            self.ui.source_text.setPlainText("身份未确认的页面内容")
            self.ui.draft_text.setPlainText("身份未确认的草稿")
            self.ui._source_changed()
            self.ui._draft_edited()
            pause.assert_not_called()
        self.assertEqual(self.ui.draft_states[self.aid], original)

    def test_reselection_recovers_controls_and_still_allows_explicit_stop(self):
        fleet = SimpleNamespace(pause=Mock(), set_enabled=Mock(),
                                store_metadata=Mock(return_value={"phase": "OFF", "enabled": False, "ready": False}))
        with patch.object(self.ui, "fleet", fleet), patch.object(self.ui, "_set_auto_enabled"):
            self.ui.pause_native_auto()
            fleet.pause.assert_called_once_with(explicit=False)
        self.browser_a.login = Mock()
        self.browser_a.open_workbench = Mock()
        self.browser_a.run_page_script = Mock()
        self.browser_a.view = SimpleNamespace(url=Mock())
        self.browser_a.adopt_chat_url = Mock()
        self.ui.open_session(self.aid)
        self.assertFalse(self.ui._shop_switch_faulted)
        self.assertTrue(self.ui.shop_context_warning.isHidden())
        for name in ("refresh_button", "login_button", "logout_button", "workbench_button",
                     "delete_shop_button", "rename_shop_button", "page_probe_button", "remember_page_button"):
            with self.subTest(name=name):
                self.assertTrue(getattr(self.ui, name).isEnabled())
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertEqual(self.ui.draft_text.toPlainText(), "A unsent draft")

    def test_recovery_uses_actual_browser_capabilities(self):
        self.ui.open_session(self.aid)
        self.assertFalse(self.ui._shop_switch_faulted)
        self.assertTrue(self.ui.refresh_button.isEnabled())
        self.assertTrue(self.ui.rename_shop_button.isEnabled())
        self.assertTrue(self.ui.delete_shop_button.isEnabled())
        for name in ("login_button", "logout_button", "workbench_button",
                     "page_probe_button", "remember_page_button"):
            with self.subTest(name=name):
                self.assertFalse(getattr(self.ui, name).isEnabled())

    def test_deleting_target_cannot_unlock_or_open_during_recovery(self):
        self.ui._deleting_sessions.add(self.bid)
        with patch.object(self.browser_b, "open") as opened:
            self.ui.open_session(self.bid)
            opened.assert_not_called()
        self.assertTrue(self.ui._shop_switch_faulted)
        self.assertFalse(self.ui.pages.isEnabled())
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertFalse(self.ui.shop_context_warning.isHidden())
        self.assertTrue(self.ui.fleet_pause_button.isEnabled())
        self.ui.open_session(self.aid)
        self.assertFalse(self.ui._shop_switch_faulted)
        self.assertEqual(self.ui.current_session_id, self.aid)

    def test_target_deleted_during_open_cannot_unlock_faulted_view(self):
        original = self.browser_b.open
        def delete_during_open():
            original()
            self.ui._deleting_sessions.add(self.bid)
        with patch.object(self.browser_b, "open", side_effect=delete_during_open):
            self.ui.open_session(self.bid)
        self.assertTrue(self.ui._shop_switch_faulted)
        self.assertFalse(self.ui.pages.isEnabled())
        self.assertFalse(self.ui.login_button.isEnabled())
        self.assertFalse(self.ui.shop_context_warning.isHidden())
        self.ui.open_session(self.aid)
        self.assertFalse(self.ui._shop_switch_faulted)
        self.assertEqual(self.ui.current_session_id, self.aid)


if __name__ == "__main__":
    unittest.main()
