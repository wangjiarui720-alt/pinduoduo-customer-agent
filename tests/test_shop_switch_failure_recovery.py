"""Offline regression for shop selection failures and editor ownership."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QApplication, QPlainTextEdit, QPushButton
from PyQt6 import sip
from tests import test_native_reception as fixtures


class ShopSwitchFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.NativeReceptionTests.setUp(self)
        self.aid = self.a["session_id"]
        self.bid = self.b["session_id"]
        self.ui.open_session(self.aid)
        self.ui.source_text.setPlainText("A buyer question")
        self.ui.draft_text.setPlainText("A unsent draft")
        self.a_page = self.ui.pages.currentWidget()

    def tearDown(self):
        fixtures.NativeReceptionTests.tearDown(self)

    def _assert_a_unchanged(self):
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertIs(self.ui.pages.currentWidget(), self.a_page)
        self.assertEqual(self.ui.source_text.toPlainText(), "A buyer question")
        self.assertEqual(self.ui.draft_text.toPlainText(), "A unsent draft")
        self.assertIn("暂无法打开", self.ui.status.text())

    def test_unchanged_list_state_skips_full_rebuild(self):
        # 2026-11-14 切换卡顿/回弹优化：切换会话不改变任何卡片内容——签名
        # 相同时跳过全量 clear+逐卡重建（掉帧与列表瞬间清空再长回的跳动
        # 感是「回弹」的主要来源）；选中项已由 open_session 就位。过滤范
        # 围或店铺状态变化时签名失配，恢复正常重建。
        self.ui.open_session(self.bid)
        first_item = self.ui.shop_list.item(0)
        with patch.object(self.ui, "_park_shop_card_focus") as park:
            self.ui.refresh_sessions()
        park.assert_not_called()
        self.assertIs(self.ui.shop_list.item(0), first_item)
        self.ui.search.blockSignals(True)
        self.ui.search.setText("b")
        self.ui.search.blockSignals(False)
        try:
            with patch.object(self.ui, "_park_shop_card_focus") as park:
                self.ui.refresh_sessions()
            park.assert_called()
        finally:
            self.ui.search.blockSignals(True)
            self.ui.search.setText("")
            self.ui.search.blockSignals(False)
            self.ui.refresh_sessions()

    def test_early_restore_failure_rolls_back_and_retry_preserves_both_drafts(self):
        self.ui.draft_states[self.bid] = {"revision": 0, "source": "B question", "draft": "B draft"}
        with patch.object(self.ui, "_restore_ai_state", side_effect=RuntimeError("injected")):
            self.ui.open_session(self.bid)
        self._assert_a_unchanged()
        self.assertEqual(self.ui.draft_states[self.bid]["draft"], "B draft")
        self.ui.open_session(self.bid)
        self.assertEqual(self.ui.current_session_id, self.bid)
        self.assertIs(self.ui.pages.currentWidget(), self.ui.browsers[self.bid])
        self.assertEqual(self.ui.draft_text.toPlainText(), "B draft")
        self.ui.open_session(self.aid)
        self.assertEqual(self.ui.draft_text.toPlainText(), "A unsent draft")

    def test_late_open_failure_restores_previous_page_and_state(self):
        browser = self.ui.ensure_session_browser(self.bid)
        with patch.object(browser, "open", side_effect=RuntimeError("injected")):
            self.ui.open_session(self.bid)
        self._assert_a_unchanged()
        self.ui.open_session(self.bid)
        self.assertEqual(self.ui.current_session_id, self.bid)
        self.assertIs(self.ui.pages.currentWidget(), browser)

    def test_cache_or_zoom_failure_cannot_leave_wrong_page(self):
        for method in ("_restore_cache_status", "_restore_page_zoom"):
            with self.subTest(method=method):
                original = getattr(self.ui, method)
                calls = []
                def once(*args, **kwargs):
                    calls.append(True)
                    if len(calls) == 1:
                        raise RuntimeError("injected")
                    return original(*args, **kwargs)
                with patch.object(self.ui, method, side_effect=once):
                    self.ui.open_session(self.bid)
                self._assert_a_unchanged()

    def test_failed_click_restores_selection_and_does_not_retry_implicitly(self):
        self.ui.refresh_sessions()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.bid)
        with patch.object(self.ui, "_restore_ai_state", side_effect=RuntimeError("injected")) as restore:
            self.ui._activate_shop_item(item, self.bid)
        self.assertEqual(restore.call_count, 1)
        self._assert_a_unchanged()
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), self.aid)

    def test_unrestorable_page_disables_editing_but_retains_pause_and_retry(self):
        self.ui.fleet_pause_button.setEnabled(True)
        with patch.object(self.ui, "_restore_ai_state", side_effect=RuntimeError("injected")), \
             patch.object(self.ui.pages, "setCurrentWidget", side_effect=RuntimeError("injected")):
            self.ui.open_session(self.bid)
        self.assertTrue(self.ui._shop_switch_faulted)
        self.assertFalse(self.ui.pages.isEnabled())
        self.assertFalse(self.ui.ai_panel.isEnabled())
        self.assertTrue(self.ui.fleet_pause_button.isEnabled())
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertIn("操作已暂停", self.ui.status.text())
        self.ui.open_session(self.aid)
        self.assertFalse(self.ui._shop_switch_faulted)
        self.assertTrue(self.ui.pages.isEnabled())
        self.assertTrue(self.ui.ai_panel.isEnabled())
        self.assertEqual(self.ui.draft_text.toPlainText(), "A unsent draft")

    def test_faulted_retry_never_saves_another_shops_editor_as_old_draft(self):
        self.ui.draft_states[self.bid] = {"revision": 0, "source": "B question", "draft": "B draft"}
        with patch.object(self.ui, "_restore_cache_status", side_effect=RuntimeError("injected")), \
             patch.object(self.ui.pages, "setCurrentWidget", side_effect=RuntimeError("injected")):
            self.ui.open_session(self.bid)
        self.assertTrue(self.ui._shop_switch_faulted)
        self.assertEqual(self.ui.draft_text.toPlainText(), "B draft")
        self.assertEqual(self.ui.draft_states[self.aid]["draft"], "A unsent draft")
        with patch.object(self.ui, "_restore_cache_status", side_effect=RuntimeError("again")):
            self.ui.open_session(self.bid)
        self.assertTrue(self.ui._shop_switch_faulted)
        self.assertIn("操作已暂停", self.ui.status.text())
        self.assertEqual(self.ui.draft_states[self.aid]["draft"], "A unsent draft")
        self.assertEqual(self.ui.draft_states[self.bid]["draft"], "B draft")
        self.ui.open_session(self.aid)
        self.assertFalse(self.ui._shop_switch_faulted)
        self.assertEqual(self.ui.source_text.toPlainText(), "A buyer question")
        self.assertEqual(self.ui.draft_text.toPlainText(), "A unsent draft")

    def test_current_shop_keyboard_activation_can_recover_locked_view(self):
        with patch.object(self.ui, "_restore_ai_state", side_effect=RuntimeError("injected")), \
             patch.object(self.ui.pages, "setCurrentWidget", side_effect=RuntimeError("injected")):
            self.ui.open_session(self.bid)
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.aid)
        routes = []
        self.ui.tool_requested.connect(routes.append)
        self.ui._request_reception_item(item)
        self.assertFalse(self.ui._shop_switch_faulted)
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertIn("reception", routes)

    def test_unknown_status_preserves_previous_store_stop_and_global_pause(self):
        self.ui.fleet_pause_button.setEnabled(True)
        self.ui.auto_reply_button.blockSignals(True)
        self.ui.auto_reply_button.setChecked(True)
        self.ui.auto_reply_button.blockSignals(False)
        self.ui.auto_reply_button.setEnabled(True)
        def failed_restore():
            self.ui.auto_reply_button.blockSignals(True)
            raise RuntimeError("injected")
        with patch.object(self.ui, "_restore_auto_controls", side_effect=failed_restore):
            self.ui.open_session(self.bid)
        self._assert_a_unchanged()
        self.assertTrue(self.ui.auto_reply_button.isChecked())
        self.assertTrue(self.ui.auto_reply_button.isEnabled())
        self.assertFalse(self.ui.auto_reply_button.signalsBlocked())
        self.assertTrue(self.ui.fleet_pause_button.isEnabled())

    def test_empty_session_never_selects_a_group_or_empty_item(self):
        self.ui._restore_failed_shop_selection(None)
        self.assertIsNone(self.ui.shop_list.currentItem())

    def test_failed_switch_preserves_editor_selection_scroll_and_focus(self):
        self.ui.resize(1000, 520)
        self.ui.show()
        self.ui.ai_button.setChecked(True)
        source, draft = self.ui.source_text, self.ui.draft_text
        for editor in (source, draft):
            editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            editor.setPlainText("\n".join(f"{i}:" + "x" * 300 for i in range(120)))
            cursor = editor.textCursor()
            cursor.setPosition(len(editor.toPlainText()) - 40)
            cursor.setPosition(len(editor.toPlainText()) - 10, QTextCursor.MoveMode.KeepAnchor)
            editor.setTextCursor(cursor)
        draft.setFocus()
        self.app.processEvents()
        for editor in (source, draft):
            editor.verticalScrollBar().setValue(editor.verticalScrollBar().maximum())
            editor.horizontalScrollBar().setValue(editor.horizontalScrollBar().maximum())
        self.app.processEvents()
        before = [self.ui._shop_editor_view(editor) for editor in (source, draft)]
        self.assertTrue(draft.hasFocus())
        self.ui.draft_states[self.bid] = {"revision": 0, "source": "B source", "draft": "B draft"}
        with patch.object(self.ui, "_restore_cache_status", side_effect=RuntimeError("injected")):
            self.ui.open_session(self.bid)
        self.app.processEvents()
        after = [self.ui._shop_editor_view(editor) for editor in (source, draft)]
        self.assertEqual(after, before)
        self.assertTrue(draft.hasFocus())
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertIs(self.ui.pages.currentWidget(), self.a_page)

    def test_pilot_stop_failure_restores_selection_without_second_stop(self):
        self.ui.refresh_sessions()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.bid)
        self.ui._pilot_guard_sid = self.aid
        with patch.object(self.ui, "_stop_douyin_pilot", side_effect=RuntimeError("injected")) as stop:
            self.ui._activate_shop_item(item, self.bid)
        stop.assert_called_once_with(self.aid)
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertIs(self.ui.pages.currentWidget(), self.a_page)
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), self.aid)
        self.assertIn("停止状态待核验", self.ui.status.text())

    def test_destroyed_previous_focus_does_not_lock_restored_shop(self):
        focus = QPushButton(self.ui)
        editors = (self.ui._shop_editor_view(self.ui.source_text),
                   self.ui._shop_editor_view(self.ui.draft_text),
                   self.ui.draft_status.text(), self.ui.generate_button.isEnabled(),
                   self.ui.copy_button.isEnabled(), focus)
        stop = (self.ui.auto_reply_button.isChecked(), self.ui.auto_reply_button.isEnabled(),
                self.ui.auto_reply_button.text(), self.ui.auto_reply_button.signalsBlocked())
        sip.delete(focus)
        self.assertTrue(self.ui._rollback_failed_shop_open(self.aid, self.a_page, editors, stop))
        self.assertFalse(getattr(self.ui, "_shop_switch_faulted", False))
        self.assertTrue(self.ui.pages.isEnabled())
        self.assertEqual(self.ui.draft_text.toPlainText(), "A unsent draft")

    def test_deleting_or_locked_target_does_not_leave_wrong_selection(self):
        for cause in ("deleting", "locked"):
            with self.subTest(cause=cause):
                self.ui.refresh_sessions()
                item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                            if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.bid)
                if cause == "deleting":
                    self.ui._deleting_sessions.add(self.bid)
                else:
                    self.ui._host_lock_failed = True
                self.ui._activate_shop_item(item, self.bid)
                self.assertEqual(self.ui.current_session_id, self.aid)
                self.assertIs(self.ui.pages.currentWidget(), self.a_page)
                self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), self.aid)
                self.ui._deleting_sessions.discard(self.bid)
                self.ui._host_lock_failed = False

    def test_faulted_refresh_and_signals_cannot_start_or_change_ai_but_can_stop(self):
        self.ui._shop_switch_faulted = True
        self.ui.fleet = Mock()
        self.ui.fleet_pause_button.setEnabled(True)
        def unsafe_refresh():
            self.ui.auto_reply_button.setEnabled(True)
            self.ui.ai_generation_button.setEnabled(True)
        with patch.object(self.ui, "_restore_auto_controls_for_shop", side_effect=unsafe_refresh):
            self.ui.auto_reply_button.blockSignals(True)
            self.ui.auto_reply_button.setChecked(False)
            self.ui.auto_reply_button.blockSignals(False)
            self.ui._restore_auto_controls()
            self.assertFalse(self.ui.auto_reply_button.isEnabled())
            self.assertFalse(self.ui.ai_generation_button.isEnabled())
            self.ui._auto_reply_toggled(True)
            self.ui._ai_generation_toggled(True)
            self.ui._ai_generation_toggled(False)
            self.ui.fleet.set_enabled.assert_not_called()
            self.ui.fleet.set_ai_enabled.assert_not_called()
            self.assertFalse(self.ui.auto_reply_button.isEnabled())
            self.assertFalse(self.ui.ai_generation_button.isEnabled())
            self.assertTrue(self.ui.fleet_pause_button.isEnabled())
            # A checked, enabled previous-store switch remains a stop control.
            self.ui.auto_reply_button.blockSignals(True)
            self.ui.auto_reply_button.setChecked(True)
            self.ui.auto_reply_button.blockSignals(False)
            self.ui._restore_auto_controls()
            self.assertTrue(self.ui.auto_reply_button.isEnabled())
            self.ui._auto_reply_toggled(False)
            self.ui.fleet.set_enabled.assert_called_once_with(self.aid, False)
        self.ui.fleet = None

    def test_successful_retry_recalculates_controls_after_fault_clears(self):
        self.ui._shop_switch_faulted = True
        self.ui.pages.setEnabled(False)
        self.ui.ai_panel.setEnabled(False)
        seen = []
        def refresh():
            seen.append(self.ui._shop_switch_faulted)
            self.ui.auto_reply_button.blockSignals(True)
            self.ui.auto_reply_button.setChecked(False)
            self.ui.auto_reply_button.blockSignals(False)
            self.ui.auto_reply_button.setEnabled(True)
            self.ui.ai_generation_button.setEnabled(True)
        with patch.object(self.ui, "_restore_auto_controls_for_shop", side_effect=refresh):
            self.ui.open_session(self.aid)
        self.assertFalse(self.ui._shop_switch_faulted)
        self.assertTrue(self.ui.pages.isEnabled())
        self.assertTrue(self.ui.ai_panel.isEnabled())
        self.assertTrue(self.ui.auto_reply_button.isEnabled())
        self.assertTrue(self.ui.ai_generation_button.isEnabled())
        self.assertEqual(seen[-2:], [True, False])

    def test_faulted_pilot_rejects_controlled_start_without_touching_guard(self):
        self.ui._shop_switch_faulted = True
        original_once = self.ui._pilot_once
        token = object()
        self.ui._pilot_guard_token = token
        self.ui._pilot_once = SimpleNamespace(_toggling=True, _toggle_entered=False)
        core = SimpleNamespace(pilot_active=Mock(return_value=False), enable_douyin_pilot=Mock())
        try:
            with patch.object(self.ui, "_pilot_core", return_value=core), \
                 patch.object(self.ui, "_stop_douyin_pilot") as stop, \
                 patch.object(self.ui, "_cancel_pilot_once") as cancel, \
                 patch.object(self.ui, "_release_pilot_guard_if_idle") as release:
                self.ui._toggle_douyin_pilot()
            core.enable_douyin_pilot.assert_not_called()
            stop.assert_not_called()
            cancel.assert_not_called()
            release.assert_not_called()
            self.assertIs(self.ui._pilot_guard_token, token)
        finally:
            self.ui._pilot_once = original_once
            self.ui._pilot_guard_token = None

    def test_faulted_pilot_allows_explicit_stop_without_forcing_guard_release(self):
        self.ui._shop_switch_faulted = True
        token = object()
        self.ui._pilot_guard_token = token
        core = SimpleNamespace(pilot_active=Mock(return_value=True))
        try:
            with patch.object(self.ui, "_pilot_core", return_value=core), \
                 patch.object(self.ui, "_stop_douyin_pilot") as stop, \
                 patch.object(self.ui, "_release_pilot_guard_if_idle") as release:
                self.ui._toggle_douyin_pilot()
            stop.assert_called_once_with(self.aid)
            release.assert_not_called()
            self.assertIs(self.ui._pilot_guard_token, token)
            self.assertIn("核验停止", self.ui.status.text())
        finally:
            self.ui._pilot_guard_token = None

    def test_faulted_pilot_refresh_never_releases_guard_and_keeps_only_stop(self):
        self.ui._shop_switch_faulted = True
        core = SimpleNamespace(pilot_active=Mock(return_value=False),
                               enable_douyin_pilot=Mock(), disable_douyin_pilot=Mock())
        session = dict(self.a, platform="douyin", identity_verified=True, ai_enabled=True)
        old_fleet, old_runtime = self.ui.fleet, self.ui.store_runtime
        self.ui.fleet, self.ui.store_runtime = Mock(), Mock()
        self.ui.account_states[self.aid] = "verified"
        self.ui.page_states[self.aid] = ("ready", "")
        self.ui.browsers[self.aid].current_route_kind = "chat_url"
        try:
            with patch.object(self.ui, "_pilot_core", return_value=core), \
                 patch.object(self.ui.registry, "get", return_value=session), \
                 patch.object(self.ui, "_pilot_receive_unverified", return_value=False), \
                 patch.object(self.ui, "_release_pilot_guard_if_idle") as release:
                self.ui._refresh_pilot_controls()
                self.assertFalse(self.ui.pilot_button.isEnabled())
                core.pilot_active.return_value = True
                self.ui._refresh_pilot_controls()
                self.assertTrue(self.ui.pilot_button.isEnabled())
                release.assert_not_called()
        finally:
            self.ui.fleet, self.ui.store_runtime = old_fleet, old_runtime


if __name__ == "__main__":
    unittest.main()
