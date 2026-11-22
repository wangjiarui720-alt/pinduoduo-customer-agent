"""Shop-card login actions stay bound to the explicitly selected shop."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class ShopCardLoginTests(unittest.TestCase):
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
        self.browser = self.ui.browsers[self.a["session_id"]]
        self.browser.login = Mock()
        self.original_fleet = self.ui.fleet
        self.original_login = self.ui.shop_login
        self.app.processEvents()

    def tearDown(self):
        if self.ui._shop_card_menu is not None:
            self.ui._shop_card_menu.close()
        self.ui.fleet = self.original_fleet
        self.ui.shop_login = self.original_login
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
        return next(a for a in self.ui._shop_card_menu.actions() if a.objectName() == "shopCardMenu_login")

    def test_current_shop_uses_existing_login_path_once(self):
        sid = self.a["session_id"]
        self.ui.fleet = SimpleNamespace(pause=Mock(), metadata=lambda: {}, store_metadata=lambda _: {})
        self.ui.shop_login = SimpleNamespace(authorize=Mock(return_value=True))
        self.ui._set_auto_enabled = Mock()
        action = self.action(sid)
        self.assertTrue(action.isEnabled())
        self.assertIn("暂停本店接待", action.toolTip())
        action.trigger()
        action.trigger()
        self.ui.fleet.pause.assert_called_once_with([sid])
        self.ui.shop_login.authorize.assert_called_once_with(sid)
        self.browser.login.assert_called_once_with()
        self.assertIn("已请求", self.ui.status.text())
        self.assertEqual(self.ui.source_text.toPlainText(), "原店问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "原店草稿")

    def test_noncurrent_shop_disabled(self):
        action = self.action(self.b["session_id"])
        self.assertFalse(action.isEnabled())
        with patch.object(self.ui, "_navigate_platform") as navigate:
            action.trigger()
        navigate.assert_not_called()
        self.browser.login.assert_not_called()

    def test_login_does_not_depend_on_reload_method(self):
        self.browser.reload = None
        action = self.action(self.a["session_id"])
        self.assertTrue(action.isEnabled())
        with patch.object(self.ui, "_navigate_platform", return_value="REQUESTED") as navigate:
            action.trigger()
        self.assertEqual(navigate.call_args.args, ("login",))
        self.assertTrue(callable(navigate.call_args.kwargs["context_guard"]))

    def test_changed_identity_page_or_filter_does_not_start_login(self):
        sid = self.a["session_id"]
        for change in ("identity", "page", "filter"):
            with self.subTest(change=change):
                action = self.action(sid)
                old_page = self.ui.pages.currentWidget()
                other = QWidget()
                if change == "identity":
                    self.ui._identity_epochs[sid] = self.ui._identity_epochs.get(sid, 0) + 1
                elif change == "page":
                    self.ui.pages.addWidget(other)
                    self.ui.pages.setCurrentWidget(other)
                else:
                    self.ui.search.setText("没有此店的搜索结果")
                with patch.object(self.ui, "_navigate_platform") as navigate:
                    action.trigger()
                navigate.assert_not_called()
                if change == "identity":
                    item, card = self.card(sid)
                    self.ui._show_shop_card_menu(sid, item, card, QPoint(10, 10))
                    self.assertIsNone(self.ui._shop_card_menu)
                    self.assertTrue(self.ui._shop_menu_notice.isVisible())
                    navigate.assert_not_called()
                    retry_fleet = SimpleNamespace(pause=Mock(), start=Mock(), metadata=lambda: {},
                                                  store_metadata=lambda _sid: {})
                    with patch.object(self.ui, "_navigate_platform") as retry_navigate, \
                         patch.object(self.ui, "_set_auto_enabled") as retry_auto, \
                         patch.object(self.ui, "shop_login") as retry_login, \
                         patch.object(self.ui, "fleet", retry_fleet):
                        self.ui._shop_menu_notice_retry.click()
                    retry_navigate.assert_not_called()
                    retry_auto.assert_not_called()
                    retry_login.authorize.assert_not_called()
                    retry_fleet.pause.assert_not_called()
                    retry_fleet.start.assert_not_called()
                    self.browser.login.assert_not_called()
                    self.assertIn('已请求刷新', self.ui._shop_menu_notice_label.text())
                    navigate.assert_not_called()
                    self.assertEqual(self.ui.current_session_id, sid)
                self.ui.search.clear()
                self.ui.pages.setCurrentWidget(old_page)
                other.deleteLater()
                self.app.processEvents()

    def test_pause_switch_does_not_navigate_another_shop(self):
        sid = self.a["session_id"]
        def pause_and_switch(_ids):
            b, _ = self.card(self.b["session_id"])
            with patch.object(self.ui, "open_session"):
                self.ui.shop_list.setCurrentItem(b)
            self.ui.current_session_id = self.b["session_id"]
        self.ui.fleet = SimpleNamespace(pause=Mock(side_effect=pause_and_switch),
                                        metadata=lambda: {}, store_metadata=lambda _: {})
        self.ui._set_auto_enabled = Mock()
        action = self.action(sid)
        action.trigger()
        self.ui.fleet.pause.assert_called_once_with([sid])
        self.browser.login.assert_not_called()
        self.ui._set_auto_enabled.assert_not_called()
        self.assertIn("原店", self.ui.status.text())
        self.assertIn("可能已暂停", self.ui.status.text())

    def test_pdd_unverified_authorization_remains_a_request(self):
        sid = self.a["session_id"]
        self.ui.fleet = SimpleNamespace(pause=Mock(), metadata=lambda: {}, store_metadata=lambda _: {})
        self.ui.shop_login = SimpleNamespace(authorize=Mock(return_value=False))
        self.ui._set_auto_enabled = Mock()
        action = self.action(sid)
        action.trigger()
        self.browser.login.assert_called_once_with()
        self.assertIn("已请求打开平台登录页", self.ui.status.text())
        self.assertIn("核验准备未完成", self.ui.status.text())
        self.assertNotIn("登录成功", self.ui.status.text())

    def test_authorization_switch_does_not_open_a_page_for_other_shop(self):
        sid = self.a["session_id"]
        def authorize_and_switch(_sid):
            b, _ = self.card(self.b["session_id"])
            with patch.object(self.ui, "open_session"):
                self.ui.shop_list.setCurrentItem(b)
            self.ui.current_session_id = self.b["session_id"]
            return True
        self.ui.fleet = SimpleNamespace(pause=Mock(), metadata=lambda: {}, store_metadata=lambda _: {})
        self.ui.shop_login = SimpleNamespace(authorize=Mock(side_effect=authorize_and_switch))
        self.ui._set_auto_enabled = Mock()
        action = self.action(sid)
        action.trigger()
        self.ui.fleet.pause.assert_called_once_with([sid])
        self.ui.shop_login.authorize.assert_called_once_with(sid)
        self.browser.login.assert_not_called()
        self.assertIn("原店", self.ui.status.text())


if __name__ == "__main__":
    unittest.main()
