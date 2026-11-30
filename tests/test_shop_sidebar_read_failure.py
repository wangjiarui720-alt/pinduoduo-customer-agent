import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI
from tests import test_native_reception as native_tests


class ShopSidebarReadFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.sessions = [self.registry.create("pinduoduo", f"假店 {index}") for index in range(8)]
        self.sid = self.sessions[0]["session_id"]
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=native_tests.FakeBrowser,
                                    import_legacy=False, enable_auto_reply=False,
                                    enable_identity_probe=False, enable_cache_observer=False)
        self.ui.open_session(self.sid)
        self.ui.source_text.setPlainText("问题草稿")
        self.ui.draft_text.setPlainText("回复草稿")
        self.ui.resize(1050, 460)
        self.ui.show()
        self.app.processEvents()
        self.ui._refresh_timer.stop()
        self.start = Mock()
        self.pause = Mock()
        self.meta = Mock(return_value={"phase": "OFF", "reason": "NOT_ENABLED", "enabled": False, "ready": False})
        self.ui.fleet = SimpleNamespace(store_metadata=self.meta, start=self.start, pause=self.pause)
        self.flags = patch.object(self.ui, "_session_flags", return_value={
            "all": True, "verified": False, "pending": True, "duty": False,
            "observing": False, "login_required": False})
        self.flags.start()
        self.ui.refresh_sessions()
        self.app.processEvents()
        self.before = self.registry.path.read_bytes()

    def tearDown(self):
        self.flags.stop()
        self.ui.fleet = None
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def assert_preserved(self, page):
        self.assertEqual(self.ui.current_session_id, self.sid)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.source_text.toPlainText(), "问题草稿")
        self.assertEqual(self.ui.draft_text.toPlainText(), "回复草稿")
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.start.assert_not_called()
        self.pause.assert_not_called()

    def test_failure_after_partial_rebuild_is_visible_and_retry_restores(self):
        page = self.ui.pages.currentWidget()
        pause_control_state = (self.ui.fleet_pause_button.isHidden(), self.ui.fleet_pause_button.isEnabled())
        bar = self.ui.shop_list.verticalScrollBar()
        bar.setValue(bar.maximum())
        old_scroll = bar.value()
        self.assertGreater(old_scroll, 0)
        complete_count = self.ui.shop_list.count()
        calls = 0

        from ui.native_reception import _ShopCard
        def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("synthetic read failure")
            return _ShopCard(*args, **kwargs)

        # Fleet state is now snapshotted before clearing rows. Inject an actual
        # mid-build failure to retain the partial-row recovery assertion.
        self.ui._shop_list_signature = None
        with patch('ui.native_reception._ShopCard', side_effect=fail_second):
            self.ui.refresh_sessions()
        self.app.processEvents()
        self.assertLess(self.ui.shop_list.count(), complete_count)
        self.assertTrue(self.ui.shop_list_error.isVisible())
        self.assertIn("可能不完整", self.ui.shop_list_error_label.text())
        self.assertFalse(self.ui.shop_list.isEnabled())
        self.assertEqual((self.ui.fleet_pause_button.isHidden(), self.ui.fleet_pause_button.isEnabled()),
                         pause_control_state)
        self.assert_preserved(page)

        self.meta.side_effect = None
        QTest.mouseClick(self.ui.shop_list_error_retry, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.ui.shop_list_error.isVisible())
        self.assertTrue(self.ui.shop_list.isEnabled())
        self.assertEqual(self.ui.shop_list.count(), complete_count)
        self.assertEqual(self.ui.shop_list.verticalScrollBar().value(), old_scroll)
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), self.sid)
        self.assert_preserved(page)

    def test_read_failure_before_rebuild_keeps_page_and_can_recover(self):
        page = self.ui.pages.currentWidget()
        old_count = self.ui.shop_list.count()
        with patch.object(self.registry, "list_sessions", side_effect=OSError("synthetic")):
            self.ui.refresh_sessions()
        self.app.processEvents()
        self.assertEqual(self.ui.shop_list.count(), old_count)
        self.assertTrue(self.ui.shop_list_error.isVisible())
        self.assertFalse(self.ui.shop_list.isEnabled())
        self.assert_preserved(page)
        self.ui.shop_list_error_retry.click()
        self.app.processEvents()
        self.assertFalse(self.ui.shop_list_error.isVisible())
        self.assertTrue(self.ui.shop_list.isEnabled())
        self.assert_preserved(page)

    def test_fleet_snapshot_failure_keeps_old_rows_inert_and_retry_restores(self):
        page = self.ui.pages.currentWidget()
        before_count = self.ui.shop_list.count()
        item = self.ui.shop_list.currentItem()
        self.assertIsNotNone(item)
        card = self.ui.shop_list.itemWidget(item)
        self.ui._show_shop_card_menu(self.sid, item, card, self.ui.mapToGlobal(QPoint(40, 40)))
        menu = self.ui._shop_card_menu
        self.assertIsNotNone(menu)
        action = menu.findChild(type(menu.actions()[0]), "shopCardMenu_shop_manager")
        self.assertIsNotNone(action)
        routes = []
        self.ui.tool_requested.connect(routes.append)
        calls = 0
        def fail_second(_sid):
            nonlocal calls
            calls += 1
            if calls >= 2:
                raise RuntimeError("synthetic fleet read failure")
            return {"phase": "OFF", "reason": "NOT_ENABLED", "enabled": False, "ready": False}
        self.meta.side_effect = fail_second
        self.ui.refresh_sessions()
        self.app.processEvents()
        self.assertEqual(self.ui.shop_list.count(), before_count)
        self.assertTrue(self.ui.shop_list_error.isVisible())
        self.assertIn("可能不完整", self.ui.shop_list_error_label.text())
        self.assertFalse(self.ui.shop_list.isEnabled())
        self.assertFalse(menu.isVisible())
        with patch.object(self.ui, "open_session") as open_page:
            self.ui._activate_shop_item(item, self.sid)
            QTest.mouseClick(card, Qt.MouseButton.LeftButton)
            card.manage_requested.emit()
            action.trigger()
        open_page.assert_not_called()
        self.assertEqual(routes, [])
        self.assert_preserved(page)
        self.meta.side_effect = None
        self.ui.shop_list_error_retry.click()
        self.app.processEvents()
        self.assertFalse(self.ui.shop_list_error.isVisible())
        self.assertTrue(self.ui.shop_list.isEnabled())
        self.assertEqual(self.ui.shop_list.count(), before_count)
        self.assert_preserved(page)

    def test_collapsed_sidebar_announces_failure_without_changing_page(self):
        page = self.ui.pages.currentWidget()
        self.ui.shops_button.click()
        self.app.processEvents()
        with patch.object(self.registry, "list_sessions", side_effect=OSError("synthetic")):
            self.ui.refresh_sessions()
        self.assertTrue(self.ui.shops_restore_button.isVisible())
        self.assertIn("读取失败", self.ui.shops_restore_button.accessibleName())
        self.assertIn("读取失败", self.ui.shops_restore_button.toolTip())
        self.assert_preserved(page)
        self.ui.shops_restore_button.click()
        self.app.processEvents()
        self.assertTrue(self.ui.shop_list_error.isVisible())
        self.assertFalse(self.ui.shop_list.isEnabled())

    def test_partial_rows_and_previously_open_menu_cannot_act(self):
        page = self.ui.pages.currentWidget()
        item = self.ui.shop_list.currentItem()
        self.assertIsNotNone(item)
        card = self.ui.shop_list.itemWidget(item)
        self.ui._show_shop_card_menu(self.sid, item, card, self.ui.mapToGlobal(QPoint(40, 40)))
        menu = self.ui._shop_card_menu
        self.assertIsNotNone(menu)
        action = menu.findChild(type(menu.actions()[0]), "shopCardMenu_shop_manager")
        self.assertIsNotNone(action)
        routes = []
        self.ui.tool_requested.connect(routes.append)
        calls = 0

        def fail_second(_sid):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("synthetic read failure")
            return {"phase": "OFF", "reason": "NOT_ENABLED", "enabled": False, "ready": False}

        self.meta.side_effect = fail_second
        self.ui.refresh_sessions()
        self.app.processEvents()
        self.assertFalse(menu.isVisible())
        self.assertFalse(self.ui.shop_list.isEnabled())
        with patch.object(self.ui, "open_session") as open_page:
            for row in range(self.ui.shop_list.count()):
                current = self.ui.shop_list.item(row)
                widget = self.ui.shop_list.itemWidget(current)
                if widget is not None:
                    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
                    # A delayed signal can arrive even if Qt has disabled the
                    # parent list; it must not route to the partial row.
                    if hasattr(widget, "manage_requested"):
                        widget.manage_requested.emit()
            action.trigger()
        open_page.assert_not_called()
        self.assertEqual(routes, [])
        self.assert_preserved(page)

    def test_flag_metadata_failure_is_not_hidden_by_later_success(self):
        page = self.ui.pages.currentWidget()
        self.flags.stop()
        calls = 0

        def fail_once(_sid):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("synthetic transient flag read failure")
            return {"phase": "OFF", "reason": "NOT_ENABLED", "enabled": False, "ready": False}

        try:
            self.meta.side_effect = fail_once
            self.ui.refresh_sessions()
            self.app.processEvents()
            self.assertTrue(self.ui.shop_list_error.isVisible())
            self.assertFalse(self.ui.shop_list.isEnabled())
            self.assert_preserved(page)
            self.meta.side_effect = None
            self.ui.shop_list_error_retry.click()
            self.app.processEvents()
            self.assertFalse(self.ui.shop_list_error.isVisible())
            self.assertTrue(self.ui.shop_list.isEnabled())
            self.assert_preserved(page)
        finally:
            self.flags.start()

    def test_legacy_backend_proof_failure_is_visible_and_retry_recovers(self):
        page = self.ui.pages.currentWidget()
        legacy = {"channel_name": "pinduoduo", "shop_id": "fake-shop", "user_id": "fake-user"}
        target = self.registry.create("pinduoduo", "假后端店", legacy_account=legacy)
        self.before = self.registry.path.read_bytes()
        self.flags.stop()
        failed = False

        def binding(sid):
            nonlocal failed
            if sid != target["session_id"]:
                return None
            if not failed:
                failed = True
                raise OSError("synthetic backend proof failure")
            return {"session_id": sid, "platform": "pinduoduo", "shop_id": "fake-shop",
                    "user_id": "fake-user", "identity_verified": True}

        self.ui.fleet.pdd = SimpleNamespace(backend_session_binding=binding)
        try:
            self.ui.refresh_sessions()
            self.app.processEvents()
            self.assertTrue(failed)
            self.assertTrue(self.ui.shop_list_error.isVisible())
            self.assertFalse(self.ui.shop_list.isEnabled())
            self.assert_preserved(page)
            self.ui.shop_list_error_retry.click()
            self.app.processEvents()
            self.assertFalse(self.ui.shop_list_error.isVisible())
            self.assertTrue(self.ui.shop_list.isEnabled())
            self.assert_preserved(page)
        finally:
            self.flags.start()

    def test_verified_browser_ignores_backend_proof_failure_and_stop_stays_usable(self):
        legacy = {"channel_name": "pinduoduo", "shop_id": "fake-shop", "user_id": "fake-user"}
        target = self.registry.create("pinduoduo", "假已核验店", legacy_account=legacy)
        sid = target["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "pinduoduo",
                                                    "shop_id": "fake-shop", "user_id": "fake-user"})
        self.ui.open_session(sid)
        self.sid = sid
        browser = self.ui.browsers[sid]
        browser.current_route_kind = "chat_url"
        self.ui.account_states[sid] = "verified"
        self.ui.page_states[sid] = ("ready", "synthetic")
        self.ui.source_text.setPlainText("问题草稿")
        self.ui.draft_text.setPlainText("回复草稿")
        self.before = self.registry.path.read_bytes()
        page = self.ui.pages.currentWidget()
        self.flags.stop()
        self.ui.fleet.pdd = SimpleNamespace(backend_session_binding=Mock(side_effect=OSError("synthetic")))
        try:
            self.ui.refresh_sessions()
            self.app.processEvents()
            self.assertFalse(self.ui.shop_list_error.isVisible())
            self.assertTrue(self.ui.shop_list.isEnabled())
            flags = self.ui._session_flags(self.registry.get(sid))
            self.assertTrue(flags["verified"])
            self.assertFalse(flags["_status_read_failed"])
            self.assert_preserved(page)

            # Even with a later list read failure, a pre-existing stop action
            # stays enabled and dispatches exactly once to the fake fleet.
            self.ui.fleet_pause_button.setEnabled(True)
            with patch.object(self.registry, "list_sessions", side_effect=OSError("synthetic")):
                self.ui.refresh_sessions()
            self.assertTrue(self.ui.fleet_pause_button.isEnabled())
            old_controller = self.ui.auto_controller
            self.ui.auto_controller = None
            try:
                self.ui.fleet_pause_button.click()
            finally:
                self.ui.auto_controller = old_controller
            self.pause.assert_called_once_with(persist=True)
            self.pause.reset_mock()
            self.assert_preserved(page)
        finally:
            self.flags.start()


if __name__ == "__main__":
    unittest.main()
