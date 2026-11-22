"""The shop-card delete entry uses the existing scoped confirmation."""
import unittest
from unittest.mock import patch
from PyQt6.QtCore import Qt, QSignalBlocker
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QMessageBox
from tests import test_shop_card_context_menu as fixture


class ShopCardDeleteMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ShopCardContextMenuTests.setUpClass()

    def setUp(self):
        self.fx = fixture.ShopCardContextMenuTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)

    def test_selected_shop_requires_confirmation_and_targets_same_id(self):
        fx = self.fx
        sid = fx.a['session_id']
        item, _ = fx.card(sid)
        fx.ui.shop_list.setCurrentItem(item)
        menu = fx.menu(sid)
        action = next(a for a in menu.actions() if a.objectName() == 'shopCardMenu_delete')
        self.assertTrue(action.isEnabled())
        with patch('ui.native_reception._confirm_shop_delete', return_value=QMessageBox.StandardButton.Yes) as confirm, \
             patch.object(fx.ui, 'delete_session') as delete:
            action.trigger()
        confirm.assert_called_once()
        delete.assert_called_once_with(sid)
        self.assertEqual(fx.ui.draft_text.toPlainText(), '原店草稿')

    def test_cancel_does_not_delete(self):
        fx = self.fx
        sid = fx.a['session_id']
        item, _ = fx.card(sid)
        fx.ui.shop_list.setCurrentItem(item)
        action = next(a for a in fx.menu(sid).actions() if a.objectName() == 'shopCardMenu_delete')
        with patch('ui.native_reception._confirm_shop_delete', return_value=QMessageBox.StandardButton.Cancel), \
             patch.object(fx.ui, 'delete_session') as delete:
            action.trigger()
        delete.assert_not_called()

    def test_delete_submit_exception_reports_unknown_and_keeps_draft(self):
        fx = self.fx
        sid = fx.a['session_id']
        item, _ = fx.card(sid)
        fx.ui.shop_list.setCurrentItem(item)
        with patch('ui.native_reception._confirm_shop_delete', return_value=QMessageBox.StandardButton.Yes), \
             patch.object(fx.ui, 'delete_session', side_effect=RuntimeError('synthetic')) as delete:
            fx.ui.delete_shop()
        delete.assert_called_once_with(sid)
        self.assertIn('结果待核验', fx.ui.status.text())
        self.assertIn('检查', fx.ui.status.text())
        self.assertNotIn('已删除', fx.ui.status.text())
        self.assertEqual(fx.ui.draft_text.toPlainText(), '原店草稿')
        self.assertFalse(fx.ui._delete_confirmation_in_progress)

    def test_mouse_click_routes_through_confirmation(self):
        fx = self.fx
        sid = fx.a['session_id']
        item, _ = fx.card(sid)
        fx.ui.shop_list.setCurrentItem(item)
        menu = fx.menu(sid)
        action = next(a for a in menu.actions() if a.objectName() == 'shopCardMenu_delete')
        with patch('ui.native_reception._confirm_shop_delete', return_value=QMessageBox.StandardButton.Yes) as confirm, \
             patch.object(fx.ui, 'delete_session') as delete:
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        confirm.assert_called_once()
        delete.assert_called_once_with(sid)

    def test_selection_changes_during_confirmation_do_not_delete(self):
        fx = self.fx
        sid = fx.a['session_id']
        item, _ = fx.card(sid)
        fx.ui.shop_list.setCurrentItem(item)
        action = next(a for a in fx.menu(sid).actions() if a.objectName() == 'shopCardMenu_delete')
        def change_selection(*_):
            other, _ = fx.card(fx.b['session_id'])
            fx.ui.shop_list.setCurrentItem(other)
            return QMessageBox.StandardButton.Yes
        with patch('ui.native_reception._confirm_shop_delete', side_effect=change_selection), \
             patch.object(fx.ui, 'delete_session') as delete:
            action.trigger()
        delete.assert_not_called()

    def test_silent_selection_roundtrip_during_confirmation_does_not_delete(self):
        fx = self.fx
        first, _ = fx.card(fx.a['session_id'])
        other, _ = fx.card(fx.b['session_id'])
        fx.ui.shop_list.setCurrentItem(first)
        def change_selection(*_):
            with QSignalBlocker(fx.ui.shop_list):
                fx.ui.shop_list.setCurrentItem(other)
                fx.ui.shop_list.setCurrentItem(first)
            return QMessageBox.StandardButton.Yes
        with patch('ui.native_reception._confirm_shop_delete', side_effect=change_selection), \
             patch.object(fx.ui, 'delete_session') as delete:
            fx.ui.delete_shop()
        delete.assert_not_called()

    def test_cleared_selection_during_confirmation_does_not_delete(self):
        fx = self.fx
        first, _ = fx.card(fx.a['session_id'])
        fx.ui.shop_list.setCurrentItem(first)
        def clear_selection(*_):
            fx.ui.shop_list.clearSelection()
            return QMessageBox.StandardButton.Yes
        with patch('ui.native_reception._confirm_shop_delete', side_effect=clear_selection), \
             patch.object(fx.ui, 'delete_session') as delete:
            fx.ui.delete_shop()
        delete.assert_not_called()

    def test_clear_and_restore_selection_during_confirmation_does_not_delete(self):
        fx = self.fx
        first, _ = fx.card(fx.a['session_id'])
        fx.ui.shop_list.setCurrentItem(first)
        def change_selection(*_):
            with QSignalBlocker(fx.ui.shop_list):
                fx.ui.shop_list.clearSelection()
                first.setSelected(True)
            return QMessageBox.StandardButton.Yes
        with patch('ui.native_reception._confirm_shop_delete', side_effect=change_selection), \
             patch.object(fx.ui, 'delete_session') as delete:
            fx.ui.delete_shop()
        delete.assert_not_called()

    def test_identity_change_during_confirmation_does_not_delete(self):
        fx = self.fx
        sid = fx.a['session_id']
        item, _ = fx.card(sid)
        fx.ui.shop_list.setCurrentItem(item)
        action = next(a for a in fx.menu(sid).actions() if a.objectName() == 'shopCardMenu_delete')
        def change_identity(*_):
            fx.registry.bind_verified_identity(sid, {
                'success': True, 'platform': 'pinduoduo',
                'shop_id': 'synthetic-changed-shop', 'user_id': 'synthetic-user'})
            return QMessageBox.StandardButton.Yes
        with patch('ui.native_reception._confirm_shop_delete', side_effect=change_identity), \
             patch.object(fx.ui, 'delete_session') as delete:
            action.trigger()
        delete.assert_not_called()
