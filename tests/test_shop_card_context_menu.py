import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class ShopCardContextMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("pinduoduo", "同名测试店")
        self.b = self.registry.create("douyin", "同名测试店")
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser, import_legacy=False,
                                    enable_identity_probe=False, enable_cache_observer=False)
        self.ui.resize(1200, 760)
        self.ui.show()
        self.ui.open_session(self.a["session_id"])
        self.ui.source_text.setPlainText("原店问题")
        self.ui.draft_text.setPlainText("原店草稿")
        self.app.processEvents()
        self.routes = []
        self.ui.tool_requested.connect(self.routes.append)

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

    def menu(self, sid):
        item, card = self.card(sid)
        pos = QPoint(20, 20)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, card.mapToGlobal(pos))
        QApplication.sendEvent(card, event)
        self.app.processEvents()
        menu = self.ui._shop_card_menu
        self.assertIsNotNone(menu)
        return menu

    @staticmethod
    def trigger(menu, key):
        next(a for a in menu.actions() if a.objectName() == "shopCardMenu_" + key).trigger()

    def test_reference_glyphs_keep_action_order_and_noncurrent_guards(self):
        menu = self.menu(self.b["session_id"])
        actions = menu.actions()
        self.assertEqual([a.objectName() for a in actions if not a.isSeparator()], [
            "shopCardMenu_shop_manager", "shopCardMenu_shop_setup",
            "shopCardMenu_shop_settings", "shopCardMenu_shop_strategy",
            "shopCardMenu_shop_fallback",
            "shopCardMenu_reload", "shopCardMenu_login",
        ])
        self.assertEqual([i for i, a in enumerate(actions) if a.isSeparator()], [5, 7])
        self.assertTrue(all(not a.icon().isNull() for a in actions if not a.isSeparator()))
        self.assertFalse(next(a for a in actions if a.objectName() == "shopCardMenu_reload").isEnabled())
        self.assertFalse(next(a for a in actions if a.objectName() == "shopCardMenu_login").isEnabled())
        self.trigger(menu, "shop_manager")
        self.assertEqual(self.routes, ["shop_manager"])
        self.assertEqual(self.ui.management_session_id, self.b["session_id"])

    def test_missing_glyphs_leave_menu_actions_usable(self):
        for missing in (False, True):
            with self.subTest(missing_file=missing):
                self.routes.clear()
                resource = (patch("utils.runtime_path.get_resource_path", return_value=Path(self.folder.name) / "missing.png")
                            if missing else patch("utils.runtime_path.get_resource_path", side_effect=OSError("synthetic")))
                with resource:
                    menu = self.menu(self.b["session_id"])
                actions = [a for a in menu.actions() if not a.isSeparator()]
                self.assertTrue(all(a.icon().isNull() for a in actions))
                self.trigger(menu, "shop_settings")
                self.assertEqual(self.routes, ["shop_settings"])
                self.assertEqual(self.ui.settings_session_id, self.b["session_id"])

    def test_right_click_b_routes_explicit_shop_without_changing_a_or_draft(self):
        for route, attr in (("shop_manager", "management_session_id"),
                            ("shop_settings", "settings_session_id"),
                            ("shop_strategy", "strategy_session_id")):
            menu = self.menu(self.b["session_id"])
            with patch.object(self.ui, "open_session") as opening:
                self.trigger(menu, route)
            opening.assert_not_called()
            self.assertEqual(self.routes[-1], route)
            self.assertEqual(getattr(self.ui, attr), self.b["session_id"])
            self.assertEqual(self.ui.current_session_id, self.a["session_id"])
            self.assertEqual(self.ui.source_text.toPlainText(), "原店问题")
            self.assertEqual(self.ui.draft_text.toPlainText(), "原店草稿")

    def test_stale_binding_and_removed_shop_do_not_route(self):
        menu = self.menu(self.b["session_id"])
        self.registry.bind_verified_identity(self.b["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "test-shop", "user_id": "test-user"})
        self.trigger(menu, "shop_settings")
        self.assertEqual(self.routes, [])
        menu = self.menu(self.b["session_id"])
        with patch.object(self.registry, "get", return_value=None):
            self.trigger(menu, "shop_manager")
        self.assertEqual(self.routes, [])

    def test_selection_round_trip_invalidates_old_menu_and_no_duplicate_trigger(self):
        menu = self.menu(self.b["session_id"])
        a_item, _ = self.card(self.a["session_id"])
        b_item, _ = self.card(self.b["session_id"])
        with patch.object(self.ui, "open_session"):
            self.ui.shop_list.setCurrentItem(b_item)
            self.ui.shop_list.setCurrentItem(a_item)
        self.trigger(menu, "shop_strategy")
        self.assertEqual(self.routes, [])
        menu = self.menu(self.b["session_id"])
        self.trigger(menu, "shop_manager")
        self.trigger(menu, "shop_manager")
        self.assertEqual(self.routes, ["shop_manager"])

    def test_context_event_on_card_child_opens_same_shop_menu(self):
        _, card = self.card(self.b["session_id"])
        child = card.findChild(QLabel, "shop-card-avatar")
        pos = QPoint(10, 10)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, child.mapToGlobal(pos))
        QApplication.sendEvent(child, event)
        self.app.processEvents()
        self.assertIsNotNone(self.ui._shop_card_menu)
        self.trigger(self.ui._shop_card_menu, "shop_manager")
        self.assertEqual(self.ui.management_session_id, self.b["session_id"])

    def test_registry_read_reentrant_selection_invalidates_menu(self):
        menu = self.menu(self.b["session_id"])
        b_item, _ = self.card(self.b["session_id"])
        original_get = self.registry.get
        def reenter(sid):
            result = original_get(sid)
            with patch.object(self.ui, "open_session"):
                self.ui.shop_list.setCurrentItem(b_item)
            return result
        with patch.object(self.registry, "get", side_effect=reenter):
            self.trigger(menu, "shop_strategy")
        self.assertEqual(self.routes, [])

    def test_normal_list_rebuild_preserves_bound_menu_but_filter_removal_rejects(self):
        sid = self.b["session_id"]
        menu = self.menu(sid)
        self.ui.refresh_sessions()
        self.trigger(menu, "shop_manager")
        self.assertEqual(self.routes, ["shop_manager"])
        self.routes.clear()
        menu = self.menu(sid)
        self.ui.search.setText("没有此店的搜索结果")
        self.trigger(menu, "shop_settings")
        self.assertEqual(self.routes, [])

    def test_list_keyboard_context_uses_current_card(self):
        item, _ = self.card(self.a["session_id"])
        self.ui.shop_list.setCurrentItem(item)
        # A coalesced status refresh rebuilds the list and deletes its Qt item
        # objects. Exercise that real timer, then resolve the rows by SID from
        # the current list instead of holding an obsolete C++ item wrapper.
        fired = []
        self.ui._refresh_timer.timeout.connect(lambda: fired.append(True))
        self.ui._schedule_refresh()
        self.ui._refresh_timer.start(1)
        for _ in range(60):
            if fired:
                break
            QTest.qWait(50)
        self.assertTrue(fired, "coalesced list refresh must actually run")
        current = self.ui.shop_list.currentItem()
        self.assertIsNotNone(current)
        self.assertEqual(current.data(Qt.ItemDataRole.UserRole), self.a["session_id"])
        other, _ = self.card(self.b["session_id"])
        # Keyboard events can carry a pointer position over another row.
        rect = self.ui.shop_list.visualItemRect(other)
        self.assertFalse(rect.isEmpty())
        pos = rect.center()
        global_pos = self.ui.shop_list.viewport().mapToGlobal(pos)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, pos, global_pos)
        QApplication.sendEvent(self.ui.shop_list.viewport(), event)
        self.app.processEvents()
        self.assertIsNotNone(self.ui._shop_card_menu)
        self.trigger(self.ui._shop_card_menu, "shop_manager")
        self.assertEqual(self.ui.management_session_id, self.a["session_id"])

    def test_list_mouse_context_uses_row_under_pointer(self):
        item, _ = self.card(self.a["session_id"])
        other, _ = self.card(self.b["session_id"])
        self.ui.shop_list.setCurrentItem(item)
        pos = self.ui.shop_list.visualItemRect(other).center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos,
                                  self.ui.shop_list.viewport().mapToGlobal(pos))
        QApplication.sendEvent(self.ui.shop_list.viewport(), event)
        self.app.processEvents()
        self.assertIsNotNone(self.ui._shop_card_menu)
        self.trigger(self.ui._shop_card_menu, "shop_manager")
        self.assertEqual(self.ui.management_session_id, self.b["session_id"])


if __name__ == "__main__":
    unittest.main()
