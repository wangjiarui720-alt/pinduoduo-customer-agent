import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QApplication, QLabel, QStackedWidget, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_shop_settings import ReceptionShopSettingsStore
from core.reception_service_profile import DEFAULT_PROFILE
from tests.test_native_reception import FakeBrowser
from tests.test_reception_shop_settings import settings
from ui.main_ui import MainWindow
from ui.native_reception import NativeReceptionUI
from ui.reception_shop_copy import ReceptionShopCopyDialog
from ui.reception_shop_settings import ReceptionShopSettingsUI
from ui.reception_shop_setup import ReceptionShopSetupDialog


class _Window(QWidget):
    open_tool = MainWindow.open_tool
    _open_shop_setup_request = MainWindow._open_shop_setup_request

    def __init__(self, reception, settings):
        super().__init__()
        self.native_reception_view = reception
        self.reception_shop_settings_view = settings
        self.stackedWidget = QStackedWidget(self)
        self.stackedWidget.addWidget(reception)
        self.stackedWidget.addWidget(settings)
        self._navigation_sequence = 0
        reception.tool_requested.connect(self.open_tool)

    def switchTo(self, view):
        self._navigation_sequence += 1
        self.stackedWidget.setCurrentWidget(view)


class ShopCardSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("douyin", "同名店")
        self.b = self.registry.create("pinduoduo", "同名店")
        for session, shop in ((self.a, "shop-A"), (self.b, "shop-B")):
            self.registry.bind_verified_identity(session["session_id"], {
                "success": True, "platform": session["platform"],
                "shop_id": shop, "user_id": "operator"})
        self.host = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                      import_legacy=False, enable_identity_probe=False,
                                      enable_cache_observer=False)
        self.store = ReceptionShopSettingsStore(Path(self.folder.name) / "settings.json")
        self.view = ReceptionShopSettingsUI(self.host, store=self.store,
                                            knowledge_source_loader=lambda: [])
        self.window = _Window(self.host, self.view)
        self.window.resize(1200, 760)
        self.window.show()
        self.host.open_session(self.a["session_id"])
        self.host.source_text.setPlainText("原店问题")
        self.host.draft_text.setPlainText("原店回复草稿")
        self.assertTrue(self.view.select_current_shop(self.a["session_id"]))
        self.view.instructions_edit.setPlainText("A 店未保存配置")
        self.app.processEvents()
        self.before = self.registry.path.read_bytes()

    def tearDown(self):
        menu = self.host._shop_card_menu
        if menu is not None:
            menu.close()
        self.host.dispose()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def menu(self, sid):
        for row in range(self.host.shop_list.count()):
            item = self.host.shop_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == sid:
                self.host._show_shop_card_menu(sid, item, self.host.shop_list.itemWidget(item), QPoint(10, 10))
                return self.host._shop_card_menu
        self.fail("目标店铺未显示")

    def test_setup_badge_tracks_selected_platform_without_saving(self):
        for session in (self.a, self.b):
            self.assertTrue(self.view.select_current_shop(session['session_id']))
            wizard = self.view.build_setup_wizard()
            try:
                badge = wizard.findChild(QLabel, 'setup-platform-badge')
                self.assertIsNotNone(badge)
                self.assertEqual(badge.text(), self.registry.get(session['session_id'])['platform_name'])
            finally:
                wizard.close()
        self.assertFalse(self.store.path.exists())
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    @staticmethod
    def trigger(menu):
        next(action for action in menu.actions() if action.objectName() == "shopCardMenu_shop_setup").trigger()

    def assert_untouched(self):
        self.assertFalse(self.store.path.exists())
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.assertEqual(self.host.current_session_id, self.a["session_id"])
        self.assertEqual(self.host.source_text.toPlainText(), "原店问题")
        self.assertEqual(self.host.draft_text.toPlainText(), "原店回复草稿")

    def test_other_shop_opens_existing_wizard_and_cancel_preserves_drafts(self):
        menu = self.menu(self.b["session_id"])
        page = self.host.pages.currentWidget()
        with patch.object(ReceptionShopSetupDialog, "exec", autospec=True) as execute:
            self.trigger(menu)
            self.trigger(menu)
        execute.assert_not_called()
        state = self.host._embedded_shop_setup
        self.assertIsInstance(state, dict)
        self.assertEqual(state["sid"], self.b["session_id"])
        dialog = state["dialog"]
        self.assertIs(self.host.pages.currentWidget(), dialog)
        self.assertEqual(self.view._selected_scope, ("pinduoduo", "shop-B"))
        self.assertEqual(self.view._drafts[("douyin", "shop-A")]["instructions"], "A 店未保存配置")
        self.assertIsNone(getattr(self.host, "_pending_shop_setup_request", None))
        dialog.reject()
        self.app.processEvents()
        self.assertIs(self.host.pages.currentWidget(), page)
        self.assertIs(self.host._embedded_shop_setup["dialog"], dialog)
        self.assertTrue(self.host._discard_embedded_shop_setup(force=True))
        self.assert_untouched()

    def test_original_settings_button_still_opens_wizard(self):
        with patch.object(ReceptionShopSetupDialog, "exec", autospec=True, return_value=0) as execute:
            self.view.setup_button.click()
        execute.assert_called_once()
        self.assert_untouched()

    def test_unverified_or_changed_binding_never_opens(self):
        menu = self.menu(self.b["session_id"])
        original = self.registry.get
        def changed(sid):
            value = original(sid)
            return {**value, "user_id": "other-operator"} if sid == self.b["session_id"] else value
        with patch.object(self.registry, "get", side_effect=changed), \
                patch.object(ReceptionShopSetupDialog, "exec", autospec=True) as execute:
            self.trigger(menu)
        execute.assert_not_called()
        self.assertIsNone(getattr(self.host, "_embedded_shop_setup", None))
        self.assert_untouched()

    def test_unverified_shop_setup_explains_failure_without_switching_or_writing(self):
        unverified = self.registry.create("douyin", "未核验店铺")
        self.before = self.registry.path.read_bytes()
        self.host.refresh_sessions()
        self.app.processEvents()
        self.host.status.setText("原接待状态")
        self.trigger(self.menu(unverified["session_id"]))
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assertIsNone(getattr(self.host, "_embedded_shop_setup", None))
        self.assertIn("基础设置未打开", self.host.status.text())
        self.assertIn("核验", self.host.status.text())
        self.assert_untouched()

    def test_rejected_setup_never_overwrites_status_after_scope_changes(self):
        unverified = self.registry.create("douyin", "未核验店铺")
        self.before = self.registry.path.read_bytes()
        binding = self.host._shop_card_binding(self.registry.get(unverified["session_id"]))
        self.host.status.setText("较新的接待状态")

        def navigate_during_guard():
            self.window._navigation_sequence += 1
            return True

        for guard in (lambda: False, navigate_during_guard):
            with self.subTest(guard=guard):
                self.assertFalse(self.window._open_shop_setup_request(
                    self.host, (unverified["session_id"], binding, guard, lambda: True)))
                self.assertEqual(self.host.status.text(), "较新的接待状态")
                self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assert_untouched()

    def test_stale_setup_request_does_not_overwrite_newer_settings_page_status(self):
        binding = self.host._shop_card_binding(self.registry.get(self.b["session_id"]))
        self.window.switchTo(self.view)
        self.view.status_label.setText("新页面的状态")
        self.assertFalse(self.window._open_shop_setup_request(
            self.host, (self.b["session_id"], binding, lambda: False, lambda: True)))
        self.assertEqual(self.view.status_label.text(), "新页面的状态")
        self.assert_untouched()

    def test_account_replacement_during_wizard_cannot_save_or_copy(self):
        menu = self.menu(self.b["session_id"])
        results = []
        def run(dialog):
            try:
                self.registry.remove(self.b["session_id"])
                other = self.registry.create("pinduoduo", "同名店")
                self.registry.bind_verified_identity(other["session_id"], {
                    "success": True, "platform": "pinduoduo", "shop_id": "shop-B", "user_id": "new-operator"})
                results.append(dialog.save_callback(dialog.profile, dialog.initial_style))
                results.append(dialog.copy_callback())
                self.before = self.registry.path.read_bytes()
            except Exception as exc:
                results.append(f"{type(exc).__name__}: {exc}")
            return 0
        self.trigger(menu)
        dialog = self.host._embedded_shop_setup["dialog"]
        run(dialog)
        self.host._discard_embedded_shop_setup(force=True)
        self.app.processEvents()
        self.assertEqual(results, [False, False], self.view.status_label.text())
        self.assert_untouched()

    def test_programmatic_shop_round_trip_during_wizard_cannot_save_or_copy(self):
        menu = self.menu(self.b["session_id"])
        results = []
        self.trigger(menu)
        dialog = self.host._embedded_shop_setup["dialog"]
        def run():
            self.host.open_session(self.b["session_id"])
            self.host.open_session(self.a["session_id"])
            # open_session legitimately updates temporary last-opened metadata.
            self.before = self.registry.path.read_bytes()
            results.append(dialog.save_callback(dialog.profile, dialog.initial_style))
            results.append(dialog.copy_callback())
            return 0
        run()
        self.host._discard_embedded_shop_setup(force=True)
        self.app.processEvents()
        self.assertEqual(results, [False, False], self.view.status_label.text())
        self.assert_untouched()

    def test_account_replacement_during_save_read_cannot_write(self):
        menu = self.menu(self.b["session_id"])
        results = []
        def run(dialog):
            original_get = self.store.get
            def replace(*scope):
                value = original_get(*scope)
                self.registry.remove(self.b["session_id"])
                other = self.registry.create("pinduoduo", "同名店")
                self.registry.bind_verified_identity(other["session_id"], {
                    "success": True, "platform": "pinduoduo", "shop_id": "shop-B", "user_id": "new-operator"})
                return value
            with patch.object(self.store, "get", side_effect=replace):
                results.append(dialog.save_callback(dialog.profile, dialog.initial_style))
            self.before = self.registry.path.read_bytes()
            return 0
        self.trigger(menu)
        dialog = self.host._embedded_shop_setup["dialog"]
        run(dialog)
        self.host._discard_embedded_shop_setup(force=True)
        self.app.processEvents()
        self.assertEqual(results, [False], self.view.status_label.text())
        self.assert_untouched()

    def _exercise_copy_dialog_scope_loss(self, interrupt):
        other_target = self.registry.create("douyin", "目标店")
        self.registry.bind_verified_identity(other_target["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "shop-C", "user_id": "operator-C"})
        self.host.refresh_sessions()
        self.store.save("pinduoduo", "shop-B", settings(service_profile=DEFAULT_PROFILE))
        self.assertTrue(self.view.select_current_shop(self.b["session_id"]))
        self.before = self.registry.path.read_bytes()
        before_store = self.store.path.read_bytes()
        menu = self.menu(self.b["session_id"])
        copy_dialog, results = [], []
        original_copy = self.view.build_basic_copy_dialog
        def build_copy(**kwargs):
            dialog = original_copy(**kwargs)
            copy_dialog.append(dialog)
            return dialog
        def run_copy():
            if interrupt == "account":
                self.registry.remove(self.b["session_id"])
                other = self.registry.create("pinduoduo", "同名店")
                self.registry.bind_verified_identity(other["session_id"], {
                    "success": True, "platform": "pinduoduo", "shop_id": "shop-B", "user_id": "new-operator"})
            else:
                self.host.open_session(self.b["session_id"])
                self.host.open_session(self.a["session_id"])
            results.append(copy_dialog[0].copy_callback([("douyin", "shop-C")]))
            return 0
        self.trigger(menu)
        dialog = self.host._embedded_shop_setup["dialog"]
        with patch.object(self.view, "build_basic_copy_dialog", side_effect=build_copy), \
                patch.object(ReceptionShopCopyDialog, "exec", side_effect=run_copy):
            dialog.copy_callback()
        self.host._discard_embedded_shop_setup(force=True)
        self.app.processEvents()
        self.assertEqual(results, [False], self.view.status_label.text())
        self.assertEqual(self.store.path.read_bytes(), before_store)
        self.assertEqual(self.host.current_session_id, self.a["session_id"])
        self.assertEqual(self.host.draft_text.toPlainText(), "原店回复草稿")

    def test_account_replacement_while_copy_dialog_open_cannot_copy(self):
        self._exercise_copy_dialog_scope_loss("account")

    def test_programmatic_round_trip_while_copy_dialog_open_cannot_copy(self):
        self._exercise_copy_dialog_scope_loss("round_trip")

    def test_selection_failure_or_wrong_scope_never_opens(self):
        menu = self.menu(self.b["session_id"])
        with patch.object(self.view, "select_current_shop", return_value=True), \
                patch.object(ReceptionShopSetupDialog, "exec", autospec=True) as execute:
            self.trigger(menu)
        execute.assert_not_called()
        self.assertIsNone(getattr(self.host, "_embedded_shop_setup", None))
        self.assertEqual(self.view._selected_scope, ("douyin", "shop-A"))
        self.assert_untouched()

    def test_filter_change_during_selection_cancels_old_request(self):
        menu = self.menu(self.b["session_id"])
        original = self.view.select_current_shop
        def change(sid):
            result = original(sid)
            self.host.search.setText("没有此店")
            return result
        with patch.object(self.view, "select_current_shop", side_effect=change), \
                patch.object(ReceptionShopSetupDialog, "exec", autospec=True) as execute:
            self.trigger(menu)
        execute.assert_not_called()
        self.assertIsNone(getattr(self.host, "_embedded_shop_setup", None))
        self.assert_untouched()

    def test_nested_navigation_during_selection_does_not_open(self):
        menu = self.menu(self.b["session_id"])
        original = self.view.select_current_shop
        def change(sid):
            result = original(sid)
            self.window.switchTo(self.host)
            return result
        with patch.object(self.view, "select_current_shop", side_effect=change), \
                patch.object(ReceptionShopSetupDialog, "exec", autospec=True) as execute:
            self.trigger(menu)
        execute.assert_not_called()
        self.assertIsNone(getattr(self.host, "_embedded_shop_setup", None))
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assert_untouched()


if __name__ == "__main__":
    unittest.main()
