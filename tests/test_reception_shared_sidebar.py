"""Real shell/store widgets with isolated accounts and inert platform pages."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from PyQt6.QtCore import QCoreApplication, QEvent, Qt, QPoint
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
from PyQt6.QtTest import QTest
from core.embedded_sessions import EmbeddedSessionRegistry
from scripts.preview_integrated_workbench import PreviewWindow
from ui.native_reception import _ShopCard


class SharedShopSidebarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("douyin", "演示服装店")
        self.b = self.registry.create("pinduoduo", "演示家居店")
        knowledge = Mock()
        knowledge.get_all_shops.return_value = []
        knowledge.get_all_tags.return_value = []
        with patch("ui.Knowledge_ui.container.get", return_value=knowledge), \
                patch("ui.chat_learning_ui.ChatLearningUI._load_auto_pref", return_value=False):
            self.window = PreviewWindow(self.registry)
        self.native = self.window.native_reception_view
        self.native.open_session(self.a["session_id"])
        self.window.resize(1480, 768)
        self.window.show()
        QTest.qWait(600)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.folder.cleanup()

    def test_configuration_reuses_store_list_page_and_unsent_draft(self):
        native = self.native
        native.draft_text.setPlainText("保留的草稿")
        browser = native.pages.currentWidget()
        shop_list = native.shop_list
        stored = self.registry.path.read_bytes()
        for target in (self.window.reception_shop_manager_view, self.window.reception_strategy_editor_view,
                       self.window.reception_shop_settings_view, self.window.knowledge_view):
            self.window.switchTo(target)
            QTest.qWait(600)
            self.assertTrue(shop_list.isVisible())
            self.assertTrue(self.window.titleBar.shortcut_buttons["chat"].isHidden())
            return_button = self.window.return_to_chat_button
            self.assertTrue(return_button.isVisible())
            self.assertIs(native.shop_list, shop_list)
            self.assertEqual(native.current_session_id, self.a["session_id"])
            return_button.click()
            QTest.qWait(600)
            self.assertIs(self.window.stackedWidget.currentWidget(), native)
            self.assertIs(native.pages.currentWidget(), browser)
            self.assertEqual(browser.loads, 1)
            self.assertEqual(native.draft_text.toPlainText(), "保留的草稿")
        self.assertEqual(self.registry.path.read_bytes(), stored)
        self.assertEqual(native._splitter.indexOf(native.shops_panel), -1)

    def test_shared_sidebar_width_recovers_after_repeated_window_resizes(self):
        browser = self.native.pages.currentWidget()
        self.native.draft_text.setPlainText("保留草稿")
        sidebar = self.window._shared_shop_sidebar
        for width, expected in ((1280, 280), (1024, 236), (960, 220),
                                (1024, 236), (1280, 280)):
            with self.subTest(width=width):
                self.window.resize(width, 660)
                QTest.qWait(60)
                self.assertEqual(sidebar.width(), expected)
                self.assertIs(self.native.pages.currentWidget(), browser)
                self.assertEqual(self.native.draft_text.toPlainText(), "保留草稿")
        self.assertEqual(browser.loads, 1)

    def test_small_window_more_menu_returns_to_existing_chat_and_draft(self):
        window, native = self.window, self.native
        window.resize(960, 600)
        native.draft_text.setPlainText("窄窗口未发送草稿")
        browser = native.pages.currentWidget()
        window.switchTo(window.knowledge_view)
        QTest.qWait(600)
        self.assertTrue(window.titleBar.more_button.isHidden())
        action = window.titleBar.more_actions["chat"]
        self.assertTrue(action.isEnabled())
        action.trigger()
        QTest.qWait(600)
        self.assertIs(window.stackedWidget.currentWidget(), native)
        self.assertIs(native.pages.currentWidget(), browser)
        self.assertEqual(native.draft_text.toPlainText(), "窄窗口未发送草稿")

    def test_jve_settings_route_targets_current_store_in_shared_shell(self):
        native = self.native
        native.draft_text.setPlainText('未发送草稿')
        native.ai_button.setChecked(True)
        button = native.findChild(QPushButton, 'jveShopSettings')
        target = self.window.reception_shop_settings_view
        with patch.object(target, 'select_current_shop', return_value=True) as select:
            button.click()
            self.app.processEvents()
        self.assertIs(self.window.stackedWidget.currentWidget(), target)
        self.assertEqual(select.call_args.args, (self.a['session_id'],))
        self.assertTrue(select.call_args.kwargs['scope_guard']())
        self.assertEqual(native.current_session_id, self.a['session_id'])
        self.assertEqual(native.draft_text.toPlainText(), '未发送草稿')

    def test_collapse_and_restore_work_from_configuration_and_chat(self):
        self.window.switchTo(self.window.reception_shop_manager_view)
        QTest.qWait(600)
        self.native.shops_button.setChecked(False)
        QTest.qWait(30)
        self.assertEqual(self.window._shared_shop_sidebar.width(), 32)
        self.assertTrue(self.native.shops_restore_button.isVisible())
        self.assertFalse(self.native.shop_list.isVisible())
        self.native.shops_restore_button.click()
        QTest.qWait(30)
        self.assertEqual(self.window._shared_shop_sidebar.width(), 280)
        self.assertTrue(self.native.shop_list.isVisible())
        self.window.return_to_chat_button.click()
        QTest.qWait(600)
        self.native.ai_button.setChecked(True)
        QTest.qWait(30)
        self.assertTrue(self.native.ai_panel.isVisible())
        self.native.shops_button.setChecked(False)
        self.native.shops_restore_button.click()
        self.assertTrue(self.native.ai_panel.isVisible())
        self.assertEqual(self.native.current_session_id, self.a["session_id"])

    def test_explicit_store_click_returns_to_chat_but_refresh_does_not(self):
        manager = self.window.reception_shop_manager_view
        self.window.switchTo(manager)
        QTest.qWait(600)
        self.native.refresh_sessions()
        self.app.processEvents()
        self.assertIs(self.window.stackedWidget.currentWidget(), manager)
        current = self.native.shop_list.currentItem()
        self.assertIsNotNone(current)
        QTest.mouseClick(self.native.shop_list.viewport(), Qt.MouseButton.LeftButton,
                        pos=self.native.shop_list.visualItemRect(current).center())
        QTest.qWait(600)
        self.assertIs(self.window.stackedWidget.currentWidget(), self.native)
        self.assertEqual(self.native.browsers[self.a["session_id"]].loads, 1)

    def test_card_text_and_controls_do_not_overlap_under_shell_styles(self):
        self.registry.rename(self.a['session_id'], '很长的店铺名称用于验证省略后不会盖住右侧状态按钮')
        self.native.refresh_sessions()
        self.app.processEvents()
        checked_shop_cards = 0
        for index in range(self.native.shop_list.count()):
            card = self.native.shop_list.itemWidget(self.native.shop_list.item(index))
            if card is None:
                continue
            rectangles = []
            for child in card.findChildren(QLabel) + card.findChildren(QPushButton):
                rect = child.rect()
                rect.moveTopLeft(child.mapTo(card, QPoint()))
                self.assertTrue(card.rect().contains(rect), (child.text(), rect, card.rect()))
                for previous in rectangles:
                    self.assertFalse(rect.intersects(previous), (rect, previous))
                rectangles.append(rect)
            if isinstance(card, _ShopCard):
                checked_shop_cards += 1
                self.assertEqual(card.toggle.height(), 20)
        self.assertGreater(checked_shop_cards, 0)


if __name__ == "__main__":
    unittest.main()
