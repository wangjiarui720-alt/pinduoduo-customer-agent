import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class ShopCardReloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("pinduoduo", "同名测试店")
        self.b = self.registry.create("douyin", "同名测试店")
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                    import_legacy=False, enable_identity_probe=False,
                                    enable_cache_observer=False)
        self.ui.resize(1200, 760)
        self.ui.show()
        self.ui.open_session(self.a["session_id"])
        self.ui.source_text.setPlainText("原店问题")
        self.ui.draft_text.setPlainText("原店草稿")
        self.app.processEvents()

    def tearDown(self):
        menu = self.ui._shop_card_menu
        if menu is not None:
            menu.close()
        self.ui.dispose()
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def card(self, sid):
        for row in range(self.ui.shop_list.count()):
            item = self.ui.shop_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == sid:
                return item, self.ui.shop_list.itemWidget(item)
        self.fail("shop card not visible")

    def action(self, sid):
        _, card = self.card(sid)
        pos = QPoint(20, 20)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, card.mapToGlobal(pos))
        QApplication.sendEvent(card, event)
        self.app.processEvents()
        return next(a for a in self.ui._shop_card_menu.actions() if a.objectName() == "shopCardMenu_reload")

    def test_current_shop_reload_once_and_preserves_local_drafts(self):
        browser = self.ui.browsers[self.a["session_id"]]
        action = self.action(self.a["session_id"])
        self.assertTrue(action.isEnabled())
        with patch.object(browser, "reload") as reload:
            action.trigger()
            action.trigger()
        reload.assert_called_once_with()
        self.assertIn("已请求重新加载", self.ui.status.text())
        self.assertEqual(self.ui.current_session_id, self.a["session_id"])
        self.assertEqual(self.ui.source_text.toPlainText(), "原店问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "原店草稿")

    def test_noncurrent_shop_disabled_never_reloads_current(self):
        browser = self.ui.browsers[self.a["session_id"]]
        action = self.action(self.b["session_id"])
        self.assertFalse(action.isEnabled())
        self.assertIn("先选店", action.toolTip())
        with patch.object(browser, "reload") as reload:
            action.trigger()
        reload.assert_not_called()

    def test_changed_binding_or_browser_session_blocks_reload(self):
        browser = self.ui.browsers[self.a["session_id"]]
        action = self.action(self.a["session_id"])
        with patch.object(browser, "reload") as reload:
            self.registry.bind_verified_identity(self.a["session_id"], {
                "success": True, "platform": "pinduoduo", "shop_id": "other", "user_id": "operator"})
            action.trigger()
        reload.assert_not_called()

    def test_different_page_or_browser_blocks_reload(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        action = self.action(sid)
        other = QWidget()
        self.ui.pages.addWidget(other)
        self.ui.pages.setCurrentWidget(other)
        with patch.object(browser, "reload") as reload:
            action.trigger()
        reload.assert_not_called()
        self.ui.pages.setCurrentWidget(browser)
        action = self.action(sid)
        replacement = FakeBrowser(self.registry.get(sid))
        self.ui.browsers[sid] = replacement
        try:
            with patch.object(browser, "reload") as reload:
                action.trigger()
            reload.assert_not_called()
        finally:
            self.ui.browsers[sid] = browser
            replacement.deleteLater()

    def test_selection_round_trip_and_reentrant_registry_block_reload(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        action = self.action(sid)
        a, _ = self.card(sid)
        b, _ = self.card(self.b["session_id"])
        original_get = self.registry.get
        def reenter(key):
            result = original_get(key)
            with patch.object(self.ui, "open_session"):
                self.ui.shop_list.setCurrentItem(b)
                self.ui.shop_list.setCurrentItem(a)
            return result
        with patch.object(browser, "reload") as reload, patch.object(self.registry, "get", side_effect=reenter):
            action.trigger()
        reload.assert_not_called()

    def test_page_lookup_reentrant_selection_and_hidden_target_block_reload(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        action = self.action(sid)
        a, _ = self.card(sid)
        b, _ = self.card(self.b["session_id"])
        def reenter():
            with patch.object(self.ui, "open_session"):
                self.ui.shop_list.setCurrentItem(b)
                self.ui.shop_list.setCurrentItem(a)
            return browser
        with patch.object(browser, "reload") as reload, patch.object(self.ui.pages, "currentWidget", side_effect=reenter):
            action.trigger()
        reload.assert_not_called()
        action = self.action(sid)
        self.ui.search.setText("不存在的店铺")
        with patch.object(browser, "reload") as reload:
            action.trigger()
        reload.assert_not_called()

    def test_filter_change_during_reload_binding_lookup_blocks_reload(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        action = self.action(sid)
        original_get = self.registry.get
        calls = 0
        def filter_during_second_read(key):
            nonlocal calls
            calls += 1
            result = original_get(key)
            if calls == 2:
                self.ui.search.setText("没有此店的搜索结果")
            return result
        with patch.object(browser, "reload") as reload, patch.object(
                self.registry, "get", side_effect=filter_during_second_read):
            action.trigger()
        self.assertGreaterEqual(calls, 2)
        reload.assert_not_called()

    def test_filter_change_during_current_page_lookup_blocks_reload(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        action = self.action(sid)
        original_page = self.ui.pages.currentWidget
        calls = 0
        def filter_during_page_read():
            nonlocal calls
            calls += 1
            page = original_page()
            if calls == 1:
                self.ui.search.setText("没有此店的搜索结果")
            return page
        with patch.object(browser, "reload") as reload, patch.object(
                self.ui.pages, "currentWidget", side_effect=filter_during_page_read):
            action.trigger()
        self.assertGreaterEqual(calls, 1)
        reload.assert_not_called()

    def test_visibility_lookup_reentrant_epoch_and_identity_block_reload(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        for mutation in ("selection", "identity"):
            action = self.action(sid)
            original_visible = self.ui._shop_card_is_visible
            calls = 0
            def reenter(key):
                nonlocal calls
                calls += 1
                visible = original_visible(key)
                if calls == 2:
                    if mutation == "selection":
                        a, _ = self.card(sid)
                        b, _ = self.card(self.b["session_id"])
                        with patch.object(self.ui, "open_session"):
                            self.ui.shop_list.setCurrentItem(b)
                            self.ui.shop_list.setCurrentItem(a)
                    else:
                        self.ui._identity_epochs[sid] = self.ui._identity_epochs.get(sid, 0) + 1
                return visible
            with patch.object(browser, "reload") as reload, patch.object(
                    self.ui, "_shop_card_is_visible", side_effect=reenter):
                action.trigger()
            self.assertGreaterEqual(calls, 2)
            reload.assert_not_called()

    def test_deleting_fault_or_browser_identity_change_block_reload(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        for change in ("deleting", "fault", "identity"):
            action = self.action(sid)
            old_session = browser.session
            try:
                if change == "deleting":
                    self.ui._deleting_sessions.add(sid)
                elif change == "fault":
                    self.ui._shop_switch_faulted = True
                else:
                    browser.session = dict(browser.session, user_id="另一个账号")
                with patch.object(browser, "reload") as reload:
                    action.trigger()
                reload.assert_not_called()
            finally:
                self.ui._deleting_sessions.discard(sid)
                self.ui._shop_switch_faulted = False
                browser.session = old_session

    def test_switch_during_reload_does_not_write_result_to_new_shop(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        action = self.action(sid)
        b, _ = self.card(self.b["session_id"])
        def switch():
            with patch.object(self.ui, "open_session"):
                self.ui.shop_list.setCurrentItem(b)
            self.ui.current_session_id = self.b["session_id"]
            self.ui.status.setText("新店状态")
        with patch.object(browser, "reload", side_effect=switch) as reload:
            action.trigger()
        reload.assert_called_once_with()
        self.assertEqual(self.ui.status.text(), "新店状态")

    def test_exception_does_not_claim_success(self):
        sid = self.a["session_id"]
        browser = self.ui.browsers[sid]
        action = self.action(sid)
        with patch.object(browser, "reload", side_effect=RuntimeError("fake")) as reload:
            action.trigger()
            action.trigger()
        reload.assert_called_once_with()
        self.assertIn("结果未确认", self.ui.status.text())
        self.assertNotIn("已请求重新加载", self.ui.status.text())


if __name__ == "__main__":
    unittest.main()
