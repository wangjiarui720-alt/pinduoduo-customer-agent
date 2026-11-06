"""Offline checks for the current-store workspace heading and zoom control."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QWidget, QStyle, QStyleOptionComboBox
from tests import test_native_reception as fixture


class ReadyZoomBrowser(fixture.ZoomBrowser):
    def __init__(self, session, parent=None):
        super().__init__(session, parent)
        self.current_route_kind = 'chat_url'


class ReceptionWorkspaceHeadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.NativeReceptionTests.setUpClass()
        cls.app = fixture.NativeReceptionTests.app

    def setUp(self):
        self.fx = fixture.NativeReceptionTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.ui.browser_factory = ReadyZoomBrowser
        for index, shop in enumerate((self.fx.a, self.fx.b), 1):
            self.fx.registry.bind_verified_identity(shop['session_id'], {
                'success': True, 'platform': shop['platform'],
                'shop_id': f'example-shop-{index}', 'user_id': f'example-operator-{index}'})
        self.ui.resize(1100, 650)
        self.ui.show()
        self.ui.open_session(self.fx.a['session_id'])
        self.ui.account_states[self.fx.a['session_id']] = 'verified'
        self.ui.account_states[self.fx.b['session_id']] = 'verified'
        self.ui._sync_workspace_title()
        self.app.processEvents()

    def test_store_selection_collapse_and_zoom_preserve_page_and_draft(self):
        ui = self.ui
        self.assertIn('测试店铺A · 客服工作台', ui.workspace_title.accessibleName())
        self.assertTrue(ui.workspace_header.isAncestorOf(ui.page_zoom))
        page = ui.pages.currentWidget()
        ui.draft_text.setPlainText('保留未发送草稿')
        ui.source_text.setPlainText('保留客户问题')
        ui._toggle_shops(False)
        self.app.processEvents()
        self.assertIn('测试店铺A', ui.workspace_title.accessibleName())
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')
        with patch.object(ui.auto_controller, 'set_enabled') as enable:
            ui.page_zoom.setCurrentIndex(ui.page_zoom.findData(0.9))
        enable.assert_not_called()
        self.assertEqual(page.zoom_mode, 0.9)
        self.assertEqual(page.loads, 1)
        ui.open_session(self.fx.b['session_id'])
        self.assertIn('测试店铺B', ui.workspace_title.accessibleName())
        self.assertIs(ui.pages.currentWidget(), ui.browsers[self.fx.b['session_id']])
        ui.open_session(self.fx.a['session_id'])
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')
        self.assertEqual(ui.source_text.toPlainText(), '保留客户问题')
        self.assertEqual(ui.page_zoom.currentData(), 0.9)

    def test_rebinding_unreadable_and_page_mismatch_do_not_show_old_name_or_zoom(self):
        ui = self.ui
        sid = self.fx.a['session_id']
        page = ui.browsers[sid]
        original = self.fx.registry.get(sid)
        rebound = dict(original, user_id='different-operator')
        with patch.object(ui.registry, 'get', return_value=rebound):
            ui._sync_workspace_title()
            self.assertIn('待核验', ui.workspace_title.accessibleName())
            self.assertFalse(ui.page_zoom.isEnabled())
            with patch.object(page, 'set_page_zoom') as zoom:
                ui._page_zoom_selected(1)
            zoom.assert_not_called()
            # A later status refresh must not adopt the rebound account while
            # this browser still carries the previous verified identity.
            ui._restore_auto_controls()
            self.assertIn('待核验', ui.workspace_title.accessibleName())
            self.assertFalse(ui.page_zoom.isEnabled())
        with patch.object(ui.registry, 'get', side_effect=RuntimeError('unreadable')):
            ui._sync_workspace_title()
            self.assertIn('待核验', ui.workspace_title.accessibleName())
        ui.pages.setCurrentWidget(ui.empty)
        self.assertIn('待核验', ui.workspace_title.accessibleName())
        self.assertFalse(ui.page_zoom.isEnabled())
        ui.pages.setCurrentWidget(page)
        ui._restore_auto_controls()
        self.assertIn('测试店铺A', ui.workspace_title.accessibleName())
        self.assertTrue(ui.page_zoom.isEnabled())

    def test_old_zoom_popup_cannot_adjust_new_shop(self):
        ui = self.ui
        ui.page_zoom.showPopup()
        old_scope = ui.page_zoom.interaction_scope
        self.assertIsNotNone(old_scope)
        ui.open_session(self.fx.b['session_id'])
        page_b = ui.browsers[self.fx.b['session_id']]
        self.assertFalse(ui.page_zoom.view().isVisible())
        with patch.object(page_b, 'set_page_zoom', wraps=page_b.set_page_zoom) as zoom:
            ui.page_zoom.setCurrentIndex(ui.page_zoom.findData(0.9))
            zoom.assert_not_called()
            self.assertEqual(ui.page_zoom.currentIndex(), 0)
            ui.page_zoom.setFocus()
            QTest.keyClick(ui.page_zoom, Qt.Key.Key_Down)
            zoom.assert_called_once()
        self.assertEqual(page_b.zoom_mode, 0.75)

    def test_status_read_failure_does_not_disable_current_browser_zoom(self):
        ui = self.ui
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=RuntimeError('unreadable')):
            with self.assertRaises(RuntimeError):
                ui._restore_auto_controls()
        self.assertIn('测试店铺A', ui.workspace_title.accessibleName())
        self.assertTrue(ui.page_zoom.isEnabled())
        self.assertIn('待核验', ui.reception_status_detail.text())

    def test_initial_login_uses_local_note_until_browser_identity_is_confirmed(self):
        ui = self.ui
        shop = self.fx.registry.create('douyin', '刚添加的店')
        sid = shop['session_id']
        ui.open_session(sid)
        page = ui.browsers[sid]
        self.fx.registry.bind_verified_identity(sid, {'success': True, 'platform': 'douyin',
                                                       'shop_id': 'new-shop', 'user_id': 'new-operator'})
        ui.account_states[sid] = 'verified'
        ui._restore_auto_controls()
        self.assertIn('店铺备注：刚添加的店 · 身份待核验', ui.workspace_title.accessibleName())
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertTrue(ui.page_zoom.isEnabled())

    def test_account_mismatch_and_login_page_are_not_shown_as_verified(self):
        ui = self.ui
        sid = self.fx.a['session_id']
        ui.account_states[sid] = 'mismatch'
        ui.refresh_sessions()
        self.assertIn('身份待核验', ui.workspace_title.accessibleName())
        self.assertIn('店铺备注', ui.workspace_title.accessibleName())
        ui.account_states[sid] = 'verified'
        ui.page_states[sid] = ('login', '请登录')
        ui.refresh_sessions()
        self.assertIn('身份待核验', ui.workspace_title.accessibleName())
        ui.page_states[sid] = ('ready', '页面已就绪')
        ui.browsers[sid].current_route_kind = 'login'
        ui.refresh_sessions()
        self.assertIn('身份待核验', ui.workspace_title.accessibleName())

    def test_embedded_setup_disables_zoom_and_returns_to_same_page_and_draft(self):
        ui = self.ui
        page = ui.pages.currentWidget()
        ui.draft_text.setPlainText('尚未发送的草稿')
        setup = QWidget()
        ui.pages.addWidget(setup)
        ui._embedded_shop_setup = {'dialog': setup, 'guard': lambda: True}
        try:
            ui.pages.setCurrentWidget(setup)
            self.assertEqual(ui.workspace_title.accessibleName(), '店铺基础设置')
            self.assertFalse(ui.page_zoom.isEnabled())
            with patch.object(page, 'set_page_zoom') as zoom:
                ui._page_zoom_selected(1)
                zoom.assert_not_called()
            ui.pages.setCurrentWidget(page)
            self.assertTrue(ui.page_zoom.isEnabled())
            self.assertIn('测试店铺A', ui.workspace_title.accessibleName())
            self.assertEqual(ui.draft_text.toPlainText(), '尚未发送的草稿')
        finally:
            ui._embedded_shop_setup = None
            ui.pages.removeWidget(setup)
            setup.deleteLater()

    def test_long_name_is_elided_and_tooltip_escapes_rich_text(self):
        ui = self.ui
        sid = self.fx.a['session_id']
        record = self.fx.registry.get(sid)
        record['display_name'] = '<b>示例商家</b>' + '名称' * 50
        with patch.object(ui.registry, 'get', return_value=record):
            ui.resize(540, 480)
            ui._sync_workspace_title()
            QTest.qWait(30)
            self.assertIn('<b>示例商家</b>', ui.workspace_title.accessibleName())
            self.assertIn('&lt;b&gt;示例商家&lt;/b&gt;', ui.workspace_title.toolTip())
            self.assertLess(ui.workspace_title.fontMetrics().horizontalAdvance(ui.workspace_title.text()),
                            ui.workspace_title.fontMetrics().horizontalAdvance(ui.workspace_title.accessibleName()))
            self.assertTrue(ui.workspace_header.rect().contains(
                ui.page_zoom.rect().translated(ui.page_zoom.mapTo(ui.workspace_header, QPoint()))))

    def test_zoom_caption_fits_before_dropdown_arrow_at_narrow_width(self):
        ui = self.ui
        for width in (800, 540):
            ui.resize(width, 480)
            QTest.qWait(30)
            for factor in (0.82, 1.00, 1.25):
                ui.browsers[self.fx.a['session_id']].zoom_factor = factor
                ui._restore_page_zoom()
                option = QStyleOptionComboBox()
                ui.page_zoom.initStyleOption(option)
                text_rect = ui.page_zoom.style().subControlRect(
                    QStyle.ComplexControl.CC_ComboBox, option,
                    QStyle.SubControl.SC_ComboBoxEditField, ui.page_zoom)
                self.assertGreaterEqual(text_rect.width(),
                                        ui.page_zoom.fontMetrics().horizontalAdvance(ui.page_zoom.currentText()))
                self.assertTrue(ui.workspace_header.rect().contains(
                    ui.page_zoom.rect().translated(ui.page_zoom.mapTo(ui.workspace_header, QPoint()))))


if __name__ == '__main__':
    unittest.main()
