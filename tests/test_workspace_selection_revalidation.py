"""Current workspace remains usable after a sidebar-only selection."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import QPoint, QSignalBlocker, Qt
from PyQt6.QtTest import QTest
from tests import test_reception_workspace_heading as heading_fixture


class WorkspaceSelectionRevalidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        heading_fixture.ReceptionWorkspaceHeadingTests.setUpClass()
        cls.app = heading_fixture.ReceptionWorkspaceHeadingTests.app

    def setUp(self):
        self.fx = heading_fixture.ReceptionWorkspaceHeadingTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.ui = self.fx.ui
        self.ui._refresh_timer.stop()
        self.ui.draft_text.setPlainText('保留未发送草稿')

    def item(self, value):
        for row in range(self.ui.shop_list.count()):
            item = self.ui.shop_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == value:
                return item
        self.fail(f'missing test item {value}')

    def test_group_none_and_same_shop_keep_current_zoom_usable(self):
        ui = self.ui
        sid = self.fx.fx.a['session_id']
        page = ui.browsers[sid]
        for item in (self.item('group:douyin'), None, self.item(sid)):
            ui.shop_list.setCurrentItem(item)
            self.app.processEvents()
            self.assertIs(ui.pages.currentWidget(), page)
            self.assertTrue(ui.page_zoom.isEnabled())
            self.assertIn('测试店铺A', ui.workspace_title.accessibleName())
        with patch.object(page, 'set_page_zoom', wraps=page.set_page_zoom) as zoom:
            QTest.keyClick(ui.page_zoom, Qt.Key.Key_Down)
            zoom.assert_called_once()
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')

    def test_old_popup_is_not_authorized_by_group_selection(self):
        ui = self.ui
        page = ui.pages.currentWidget()
        ui.page_zoom.showPopup()
        old_scope = ui.page_zoom.interaction_scope
        ui.shop_list.setCurrentItem(self.item('group:douyin'))
        self.assertNotEqual(old_scope, ui._workspace_zoom_scope())
        with patch.object(page, 'set_page_zoom', wraps=page.set_page_zoom) as zoom:
            ui.page_zoom.setCurrentIndex(ui.page_zoom.findData(0.9))
            zoom.assert_not_called()
        self.assertEqual(ui.page_zoom.currentData(), None)
        ui.page_zoom.hidePopup()

    def test_rebound_or_unreadable_binding_is_not_reauthorized(self):
        ui = self.ui
        sid = self.fx.fx.a['session_id']
        record = ui.registry.get(sid)
        with patch.object(ui.registry, 'get', return_value=dict(record, user_id='different')):
            ui.shop_list.setCurrentItem(self.item('group:douyin'))
            self.assertFalse(ui.page_zoom.isEnabled())
            self.assertIn('待核验', ui.workspace_title.accessibleName())
        # A later selection cannot revive the now-invalid old context.
        ui.shop_list.setCurrentItem(None)
        self.assertFalse(ui.page_zoom.isEnabled())

    def test_page_roundtrip_during_registry_lookup_does_not_reauthorize(self):
        ui = self.ui
        sid = self.fx.fx.a['session_id']
        page = ui.browsers[sid]
        original_get = ui.registry.get
        fired = False
        def reentrant(value):
            nonlocal fired
            if not fired:
                fired = True
                ui.pages.setCurrentWidget(ui.empty)
                ui.pages.setCurrentWidget(page)
            return original_get(value)
        with patch.object(ui.registry, 'get', side_effect=reentrant):
            ui.shop_list.setCurrentItem(self.item('group:douyin'))
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertFalse(ui.page_zoom.isEnabled())
        self.assertIn('待核验', ui.workspace_title.accessibleName())
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')

    def test_page_lookup_reentrant_selection_does_not_recurse_or_keep_stale_scope(self):
        ui = self.ui
        page = ui.pages.currentWidget()
        item_a = self.item(self.fx.fx.a['session_id'])
        item_b = self.item(self.fx.fx.b['session_id'])
        group = self.item('group:douyin')
        def reenter():
            ui.shop_list.setCurrentItem(item_b)
            ui.shop_list.setCurrentItem(item_a)
            return page
        with patch.object(ui, 'open_session'), patch.object(ui.pages, 'currentWidget', side_effect=reenter):
            ui.shop_list.setCurrentItem(group)
        self.assertIsNone(ui._workspace_context)
        self.assertFalse(ui.page_zoom.isEnabled())
        self.assertIn('待核验', ui.workspace_title.accessibleName())
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')

    def test_identity_epoch_change_during_lookup_downgrades_old_heading(self):
        ui = self.ui
        sid = self.fx.fx.a['session_id']
        original_get = ui.registry.get
        fired = False
        def reentrant(value):
            nonlocal fired
            if not fired:
                fired = True
                ui._identity_epochs[sid] = ui._identity_epochs.get(sid, 0) + 1
            return original_get(value)
        with patch.object(ui.registry, 'get', side_effect=reentrant):
            ui.shop_list.setCurrentItem(self.item('group:douyin'))
        self.assertIsNone(ui._workspace_context)
        self.assertFalse(ui.page_zoom.isEnabled())
        self.assertIn('待核验', ui.workspace_title.accessibleName())

    def test_shop_roundtrip_during_lookup_does_not_overwrite_new_context(self):
        ui = self.ui
        sid = self.fx.fx.a['session_id']
        other = self.fx.fx.b['session_id']
        original_get = ui.registry.get
        fired = False
        def reentrant(value):
            nonlocal fired
            if not fired:
                fired = True
                ui.open_session(other)
                ui.open_session(sid)
            return original_get(value)
        with patch.object(ui.registry, 'get', side_effect=reentrant):
            ui.shop_list.setCurrentItem(self.item('group:douyin'))
        self.assertEqual(ui.current_session_id, sid)
        self.assertIs(ui.pages.currentWidget(), ui.browsers[sid])
        self.assertTrue(ui.page_zoom.isEnabled())
        self.assertIn('测试店铺A', ui.workspace_title.accessibleName())
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')

    def test_group_selection_does_not_reauthorize_old_card_menu(self):
        ui = self.ui
        sid = self.fx.fx.a['session_id']
        item = self.item(sid)
        card = ui.shop_list.itemWidget(item)
        ui._show_shop_card_menu(sid, item, card, QPoint(10, 10))
        menu = ui._shop_card_menu
        self.assertIsNotNone(menu)
        action = next(a for a in menu.actions() if a.objectName() == 'shopCardMenu_shop_strategy')
        routes = []
        ui.tool_requested.connect(routes.append)
        ui.shop_list.setCurrentItem(self.item('group:douyin'))
        action.trigger()
        self.assertEqual(routes, [])

    def test_group_selection_during_reception_press_rejects_old_press(self):
        ui = self.ui
        button = ui.auto_reply_button
        button.setEnabled(True)
        with QSignalBlocker(button):
            button.setChecked(False)
        fleet = SimpleNamespace(set_enabled=Mock())
        with patch.object(ui, 'fleet', fleet), patch.object(ui, '_restore_auto_controls'), \
             patch.object(ui, '_cancel_pilot_once'):
            QTest.mousePress(button, Qt.MouseButton.LeftButton)
            ui.shop_list.setCurrentItem(self.item('group:douyin'))
            QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        fleet.set_enabled.assert_not_called()
        self.assertFalse(button.isChecked())

    def test_list_read_failure_can_recover_unchanged_page_without_old_status(self):
        ui = self.ui
        sid = self.fx.fx.a['session_id']
        page = ui.pages.currentWidget()
        with patch.object(ui.auto_controller, 'set_enabled') as enabled:
            ui._set_shop_list_read_failed(True)
            ui._set_shop_list_read_failed(True)
            ui._set_shop_list_read_failed(False)
            enabled.assert_not_called()
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.current_session_id, sid)
        self.assertTrue(ui.page_zoom.isEnabled())
        self.assertIn('待核验', ui.reception_status_detail.text())
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')

    def test_list_recovery_does_not_restore_rebound_or_changed_page(self):
        ui = self.ui
        sid = self.fx.fx.a['session_id']
        record = ui.registry.get(sid)
        ui._set_shop_list_read_failed(True)
        with patch.object(ui.registry, 'get', return_value=dict(record, user_id='different')):
            ui._set_shop_list_read_failed(False)
        self.assertFalse(ui.page_zoom.isEnabled())
        self.assertIn('待核验', ui.workspace_title.accessibleName())
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')

    def test_list_failure_page_roundtrip_cannot_revive_old_context(self):
        ui = self.ui
        page = ui.pages.currentWidget()
        ui._set_shop_list_read_failed(True)
        ui.pages.setCurrentWidget(ui.empty)
        ui.pages.setCurrentWidget(page)
        ui._set_shop_list_read_failed(False)
        self.assertIsNone(ui._workspace_context)
        self.assertFalse(ui.page_zoom.isEnabled())
        self.assertIn('待核验', ui.workspace_title.accessibleName())

    def test_list_failure_shop_switch_preserves_new_context(self):
        ui = self.ui
        other = self.fx.fx.b['session_id']
        ui._set_shop_list_read_failed(True)
        with patch.object(ui, 'refresh_sessions'):
            ui.open_session(other)
        new_context = ui._workspace_context
        ui._set_shop_list_read_failed(False)
        self.assertEqual(ui.current_session_id, other)
        self.assertIs(ui._workspace_context, new_context)
        self.assertIs(ui.pages.currentWidget(), ui.browsers[other])

    def test_real_list_refresh_failure_and_recovery_keeps_zoom(self):
        ui = self.ui
        page = ui.pages.currentWidget()
        with patch.object(ui.registry, 'list_sessions', side_effect=OSError('synthetic failure')):
            ui.refresh_sessions()
        self.assertFalse(ui.shop_list.isEnabled())
        self.assertFalse(ui.page_zoom.isEnabled())
        ui.refresh_sessions()
        self.assertTrue(ui.shop_list.isEnabled())
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertTrue(ui.page_zoom.isEnabled())
        self.assertIn('待核验', ui.reception_status_detail.text())

    def test_selection_during_list_failure_cannot_restore_old_context(self):
        ui = self.ui
        group = self.item('group:douyin')
        ui._set_shop_list_read_failed(True)
        ui.shop_list.setCurrentItem(group)
        ui._set_shop_list_read_failed(False)
        self.assertIsNone(ui._workspace_context)
        self.assertFalse(ui.page_zoom.isEnabled())


if __name__ == '__main__':
    unittest.main()
