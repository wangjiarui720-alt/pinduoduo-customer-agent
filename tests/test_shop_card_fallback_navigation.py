"""One-shot store fallback navigation; all stores and services are fake."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QApplication, QStackedWidget, QWidget
from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_reply_timing import DEFAULT_TIMING
from tests.test_native_reception import FakeBrowser
from ui.main_ui import MainWindow
from ui.native_reception import NativeReceptionUI
from ui.reception_pacing_ui import ReceptionPacingUI


class Window(QWidget):
    open_tool = MainWindow.open_tool
    _open_shop_fallback_request = MainWindow._open_shop_fallback_request

    def __init__(self, host, pacing):
        super().__init__()
        self.native_reception_view = host
        self.reception_pacing_view = pacing
        self._navigation_sequence = 0
        self.stackedWidget = QStackedWidget(self)
        self.stackedWidget.addWidget(host)
        self.stackedWidget.addWidget(pacing)
        self.other = QWidget()
        self.stackedWidget.addWidget(self.other)
        host.tool_requested.connect(self.open_tool)

    def switchTo(self, view):
        self._navigation_sequence += 1
        self.stackedWidget.setCurrentWidget(view)


class ShopFallbackNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.temp.name) / 'sessions.json')
        self.a = self.registry.create('douyin', '同名店')
        self.b = self.registry.create('douyin', '同名店')
        for shop, official, user in ((self.a, 'official-a', 'user-a'), (self.b, 'official-b', 'user-b')):
            self.registry.bind_verified_identity(shop['session_id'], {
                'success': True, 'platform': 'douyin', 'shop_id': official, 'user_id': user})
        self.host = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                      import_legacy=False, enable_auto_reply=False,
                                      enable_identity_probe=False, enable_cache_observer=False)
        self.store = Mock()
        self.store.get.side_effect = lambda *_: dict(DEFAULT_TIMING)
        self.load_patch = patch('ui.reception_pacing_ui.load_handoff_policy',
                                return_value={'risk_handoff': True, 'risk_words': []})
        self.load_patch.start()
        self.addCleanup(self.load_patch.stop)
        self.save_patch = patch('ui.reception_pacing_ui.save_handoff_policy')
        self.global_save = self.save_patch.start()
        self.addCleanup(self.save_patch.stop)
        self.pacing = ReceptionPacingUI(timing_store=self.store, shop_lister=lambda: [], reception_host=self.host)
        self.window = Window(self.host, self.pacing)
        self.window.resize(1100, 700)
        self.window.show()
        self.host.open_session(self.a['session_id'])
        self.app.processEvents()
        self.host.source_text.setPlainText('原问题')
        self.host.draft_text.setPlainText('原回复草稿')
        index_a = next(i for i in range(self.pacing.shop_combo.count())
                       if self.pacing.shop_combo.itemData(i) == ('douyin', 'official-a'))
        self.pacing.shop_combo.setCurrentIndex(index_a)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-a'))
        self.pacing.fallback_text.setPlainText('原店节奏草稿')
        self.registry_bytes = self.registry.path.read_bytes()

    def tearDown(self):
        if self.host._shop_card_menu is not None:
            self.host._shop_card_menu.close()
        self.host.dispose()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def menu(self, sid):
        for row in range(self.host.shop_list.count()):
            item = self.host.shop_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == sid:
                self.host._show_shop_card_menu(sid, item, self.host.shop_list.itemWidget(item), QPoint(10, 10))
                return self.host._shop_card_menu
        self.fail('目标店铺未显示')

    @staticmethod
    def trigger(menu):
        action = next(a for a in menu.actions() if a.objectName() == 'shopCardMenu_shop_fallback')
        action.trigger()

    def unchanged(self):
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()
        self.assertEqual(self.registry.path.read_bytes(), self.registry_bytes)
        self.assertEqual(self.host.current_session_id, self.a['session_id'])
        self.assertEqual(self.host.source_text.toPlainText(), '原问题')
        self.assertEqual(self.host.draft_text.toPlainText(), '原回复草稿')

    def test_fallback_badge_requires_verified_shop_and_explicit_global_setting(self):
        with patch("core.reception_settings._default_config") as config, patch(
            "core.shop_fallback_config.fallback_mode", return_value=None
        ) as fallback_mode:
            NativeReceptionUI._shop_fallback_mode(None, {"shop_id": "fixture-shop"})
            fallback_mode.assert_not_called()
            config.get.return_value = {"enabled": "false", "content": "fixed text"}
            NativeReceptionUI._shop_fallback_mode(
                None, {"shop_id": "fixture-shop", "identity_verified": True}
            )
            self.assertEqual(fallback_mode.call_args.args[1:], ("fixture-shop", False))
            config.get.return_value = {"enabled": True, "content": " "}
            session = {"shop_id": "fixture-shop", "identity_verified": True}
            self.assertEqual(NativeReceptionUI._shop_fallback_mode(None, session), "missing")
            self.assertEqual(fallback_mode.call_args.args[1:], ("fixture-shop", False))
            fallback_mode.return_value = "shop"
            self.assertEqual(NativeReceptionUI._shop_fallback_mode(None, session), "shop")

    def test_other_same_name_shop_opens_exact_scope_without_saving(self):
        self.trigger(self.menu(self.b['session_id']))
        self.assertIs(self.window.stackedWidget.currentWidget(), self.pacing)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-b'))
        self.assertIn('店铺 ID：official-b', self.pacing.shop_combo.accessibleDescription())
        self.assertNotIn('official-a', self.pacing.shop_combo.accessibleDescription())
        self.assertEqual(self.pacing._timing_drafts[('douyin', 'official-a')]['fallback_text'], '原店节奏草稿')
        self.assertIsNone(getattr(self.host, '_pending_shop_fallback_request', None))
        self.assertIsNone(getattr(self.pacing, '_shop_route_token', None))
        self.unchanged()

    def test_pinduoduo_target_uses_its_platform_and_official_id(self):
        target = self.registry.create('pinduoduo', '同名店')
        self.registry.bind_verified_identity(target['session_id'], {
            'success': True, 'platform': 'pinduoduo', 'shop_id': 'official-p', 'user_id': 'user-p'})
        self.registry_bytes = self.registry.path.read_bytes()
        self.host.refresh_sessions()
        self.trigger(self.menu(target['session_id']))
        self.assertIs(self.window.stackedWidget.currentWidget(), self.pacing)
        self.assertEqual(self.pacing._current_shop(), ('pinduoduo', 'official-p'))
        self.assertIn('店铺 ID：official-p', self.pacing.shop_combo.accessibleDescription())
        self.assertEqual(self.pacing._timing_drafts[('douyin', 'official-a')]['fallback_text'], '原店节奏草稿')
        self.unchanged()

    def test_binding_changed_after_menu_open_cannot_navigate(self):
        menu = self.menu(self.b['session_id'])
        original = self.registry.get
        def changed(sid):
            row = original(sid)
            return dict(row, user_id='different') if sid == self.b['session_id'] else row
        with patch.object(self.registry, 'get', side_effect=changed):
            self.trigger(menu)
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-a'))
        self.unchanged()

    def test_removed_target_cannot_fall_back_to_other_shop(self):
        menu = self.menu(self.b['session_id'])
        original = self.registry.get
        with patch.object(self.registry, 'get', side_effect=lambda sid: None if sid == self.b['session_id'] else original(sid)):
            self.trigger(menu)
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-a'))
        self.unchanged()

    def test_missing_source_after_menu_open_reports_failure_without_fallback(self):
        menu = self.menu(self.b['session_id'])
        original = self.registry.list_sessions
        def without_target(*args, **kwargs):
            return [row for row in original(*args, **kwargs) if row['session_id'] != self.b['session_id']]
        with patch.object(self.registry, 'list_sessions', side_effect=without_target):
            self.trigger(menu)
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-a'))
        self.assertIn('未打开', self.host.status.text())
        self.unchanged()

    def test_store_switch_roundtrip_retires_old_menu(self):
        menu = self.menu(self.b['session_id'])
        self.host.open_session(self.b['session_id'])
        self.host.open_session(self.a['session_id'])
        self.trigger(menu)
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-a'))
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()

    def test_store_identity_changes_during_page_switch_locks_original_scope(self):
        menu = self.menu(self.b['session_id'])
        switch = self.window.switchTo
        def change_epoch(view):
            self.host._identity_epochs[self.b['session_id']] = self.host._identity_epochs.get(self.b['session_id'], 0) + 1
            switch(view)
        with patch.object(self.window, 'switchTo', side_effect=change_epoch):
            self.trigger(menu)
        self.assertIs(self.window.stackedWidget.currentWidget(), self.pacing)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-b'))
        self.assertFalse(self.pacing.save_button.isEnabled())
        self.assertIn('未确认', self.pacing.shop_source_status.text())
        self.unchanged()

    def test_return_to_reception_and_retry_rechecks_binding_before_unlock(self):
        menu = self.menu(self.b['session_id'])
        switch = self.window.switchTo
        def change_epoch(view):
            self.host._identity_epochs[self.b['session_id']] = self.host._identity_epochs.get(self.b['session_id'], 0) + 1
            switch(view)
        with patch.object(self.window, 'switchTo', side_effect=change_epoch):
            self.trigger(menu)
        self.assertFalse(self.pacing.save_button.isEnabled())
        self.window.switchTo(self.host)
        # The displayed card predates the new identity epoch. No old menu is
        # usable until the operator explicitly refreshes and retries.
        self.assertIsNone(self.menu(self.b['session_id']))
        self.assertTrue(self.host._shop_menu_notice.isVisible())
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assertEqual(self.host.current_session_id, self.a['session_id'])
        self.host._shop_menu_notice_retry.click()
        self.assertIn('已请求刷新', self.host._shop_menu_notice_label.text())
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.trigger(self.menu(self.b['session_id']))
        self.assertIs(self.window.stackedWidget.currentWidget(), self.pacing)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-b'))
        self.assertTrue(self.pacing.save_button.isEnabled())
        self.unchanged()

    def test_reentrant_navigation_to_other_page_is_not_overridden(self):
        menu = self.menu(self.b['session_id'])
        def read(_platform, shop):
            if shop == 'official-b':
                self.window.switchTo(self.window.other)
            return dict(DEFAULT_TIMING)
        self.store.get.side_effect = read
        self.trigger(menu)
        self.assertIs(self.window.stackedWidget.currentWidget(), self.window.other)
        self.assertFalse(self.pacing.save_button.isEnabled())
        self.unchanged()

    def test_signal_without_card_request_never_selects_default_shop(self):
        self.host.tool_requested.emit('shop_fallback')
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-a'))
        self.unchanged()

    def test_reentrant_save_during_switch_is_blocked(self):
        menu = self.menu(self.b['session_id'])
        original = self.window.switchTo
        saved = []
        def attempt_save(view):
            saved.append(self.pacing.save())
            original(view)
        with patch.object(self.window, 'switchTo', side_effect=attempt_save):
            self.trigger(menu)
        self.assertEqual(saved, [False])
        self.assertEqual(self.pacing._current_shop(), ('douyin', 'official-b'))
        self.unchanged()
