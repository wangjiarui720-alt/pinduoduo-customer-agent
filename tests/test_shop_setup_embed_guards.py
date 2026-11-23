import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QMessageBox
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from tests import test_shop_card_setup as fixture
from tests.test_reception_shop_settings import settings
from core.reception_service_profile import DEFAULT_PROFILE
from core.reception_shop_settings import DEFAULT_SETTINGS
from ui.reception_shop_setup import ReceptionShopSetupDialog


class EmbeddedSetupGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = fixture.ShopCardSetupTests.setUp
    tearDown = fixture.ShopCardSetupTests.tearDown
    menu = fixture.ShopCardSetupTests.menu
    trigger = staticmethod(fixture.ShopCardSetupTests.trigger)
    assert_untouched = fixture.ShopCardSetupTests.assert_untouched

    def open_setup(self):
        self.trigger(self.menu(self.b["session_id"]))
        state = self.host._embedded_shop_setup
        self.assertIsNotNone(state)
        return state, state["dialog"]

    def test_half_initialized_page_switch_rolls_back_without_overriding_new_page(self):
        original = self.host.pages.currentWidget()
        def interrupt(_index):
            if isinstance(self.host.pages.currentWidget(), ReceptionShopSetupDialog):
                self.host.pages.setCurrentWidget(original)
        self.host.pages.currentChanged.connect(interrupt)
        try:
            self.trigger(self.menu(self.b["session_id"]))
        finally:
            self.host.pages.currentChanged.disconnect(interrupt)
        self.assertIsNone(self.host._embedded_shop_setup)
        self.assertIs(self.host.pages.currentWidget(), original)
        self.assert_untouched()

    def test_hidden_or_navigated_form_cannot_save_or_copy(self):
        state, dialog = self.open_setup()
        self.window.switchTo(self.view)
        self.assertFalse(dialog.save_callback(dialog.profile, dialog.initial_style))
        self.assertFalse(dialog.copy_callback())
        self.window.switchTo(self.host)
        self.assertFalse(state["guard"]())
        self.assertFalse(self.store.path.exists())
        self.host._discard_embedded_shop_setup(force=True)
        self.assert_untouched()

    def test_explicit_resume_same_shop_keeps_draft_and_allows_revalidation(self):
        state, dialog = self.open_setup()
        dialog.controls["origins"].setPlainText("未保存的仓库")
        self.host.open_session(self.a["session_id"])
        self.assertFalse(state["guard"]())
        self.assertTrue(self.host._resume_embedded_shop_setup())
        self.assertTrue(state["guard"]())
        self.assertEqual(dialog.controls["origins"].toPlainText(), "未保存的仓库")
        self.host._discard_embedded_shop_setup(force=True)
        self.assert_untouched()

    def test_explicit_recheck_after_main_navigation_allows_valid_original_shop(self):
        state, dialog = self.open_setup()
        self.window.switchTo(self.view)
        self.window.switchTo(self.host)
        self.host._notify_embedded_shop_setup_context()
        self.assertFalse(state["guard"]())
        self.assertTrue(self.host.embedded_setup_resume.isVisible())
        self.assertTrue(self.host._resume_embedded_shop_setup())
        self.assertTrue(state["guard"]())
        with patch.object(self.view, "_save_values", return_value=False) as save:
            self.assertFalse(dialog.save_callback(dialog.profile, dialog.initial_style))
            save.assert_called_once()
        self.host._discard_embedded_shop_setup(force=True)
        self.assert_untouched()

    def test_rearm_rejects_reentrant_window_navigation(self):
        state, dialog = self.open_setup()
        self.host.open_session(self.a["session_id"])
        original_get = self.registry.get
        calls = []
        def reenter(sid):
            calls.append(sid)
            if len(calls) == 2:
                self.window.switchTo(self.view)
                self.window.switchTo(self.host)
            return original_get(sid)
        with patch.object(self.registry, "get", side_effect=reenter):
            self.host._resume_embedded_shop_setup()
        self.assertFalse(state["guard"]())
        self.assertFalse(dialog.save_callback(dialog.profile, dialog.initial_style))
        self.assertFalse(self.store.path.exists())
        self.host._discard_embedded_shop_setup(force=True)
        self.assert_untouched()

    def test_dirty_close_requires_confirmation_without_changing_configuration(self):
        _state, dialog = self.open_setup()
        dialog.controls["origins"].setPlainText("尚未保存")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as question:
            self.assertFalse(self.host._confirm_embedded_setup_close())
        question.assert_called_once()
        self.assertFalse(self.store.path.exists())
        self.assertEqual(dialog.controls["origins"].toPlainText(), "尚未保存")
        self.host._discard_embedded_shop_setup(force=True)
        self.assert_untouched()

    def test_copy_rechecks_context_after_target_draft_inspection(self):
        target = self.registry.create("douyin", "目标店")
        self.registry.bind_verified_identity(target["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "shop-C", "user_id": "operator-C"})
        self.host.refresh_sessions()
        self.store.save("pinduoduo", "shop-B", settings(service_profile=DEFAULT_PROFILE))
        self.assertTrue(self.view.select_current_shop(self.b["session_id"]))
        state, _dialog = self.open_setup()
        copy_dialog = self.view.build_basic_copy_dialog(context_guard=state["guard"])
        original_dirty = self.view._dirty
        changed = []
        def reenter(scope):
            if scope == ("douyin", "shop-C") and not changed:
                changed.append(True)
                self.host.open_session(self.b["session_id"])
                self.host.open_session(self.a["session_id"])
            return original_dirty(scope)
        with patch.object(self.view, "_dirty", side_effect=reenter), \
                patch.object(self.store, "copy_basic_configuration") as write:
            self.assertFalse(copy_dialog.copy_callback([("douyin", "shop-C")]))
            write.assert_not_called()
        self.assertTrue(changed)
        copy_dialog.deleteLater()
        self.host._discard_embedded_shop_setup(force=True)

    def test_copy_rechecks_target_identity_after_target_draft_inspection(self):
        target = self.registry.create("douyin", "目标店")
        self.registry.bind_verified_identity(target["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "shop-C", "user_id": "operator-C"})
        self.host.refresh_sessions()
        self.store.save("pinduoduo", "shop-B", settings(service_profile=DEFAULT_PROFILE))
        self.assertTrue(self.view.select_current_shop(self.b["session_id"]))
        state, _dialog = self.open_setup()
        copy_dialog = self.view.build_basic_copy_dialog(context_guard=state["guard"])
        original_dirty = self.view._dirty
        removed = []
        def reenter(scope):
            if scope == ("douyin", "shop-C") and not removed:
                removed.append(True)
                self.registry.remove(target["session_id"])
            return original_dirty(scope)
        with patch.object(self.view, "_dirty", side_effect=reenter), \
                patch.object(self.store, "copy_basic_configuration") as write:
            self.assertFalse(copy_dialog.copy_callback([("douyin", "shop-C")]))
            write.assert_not_called()
        self.assertTrue(removed)
        copy_dialog.deleteLater()
        self.host._discard_embedded_shop_setup(force=True)

    def test_copy_remains_available_for_still_verified_target(self):
        target = self.registry.create("douyin", "目标店")
        self.registry.bind_verified_identity(target["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "shop-C", "user_id": "operator-C"})
        self.host.refresh_sessions()
        self.store.save("pinduoduo", "shop-B", settings(service_profile=DEFAULT_PROFILE))
        self.assertTrue(self.view.select_current_shop(self.b["session_id"]))
        state, _dialog = self.open_setup()
        copy_dialog = self.view.build_basic_copy_dialog(context_guard=state["guard"])
        def fake_copy(platform, shop_id, selected, expected_source=None, expected_targets=None, **kwargs):
            # 回执校验（3a47848 收紧）要求返回复制后各 target 的完整设置：
            # 基线 + 源店 reply_style + 源店 service_profile。
            saved = self.store.get(platform, shop_id)
            return {target: {**DEFAULT_SETTINGS,
                             "reply_style": saved["reply_style"],
                             "service_profile": DEFAULT_PROFILE}
                    for target in selected}
        with patch.object(self.store, "copy_basic_configuration",
                          side_effect=fake_copy) as write:
            self.assertTrue(copy_dialog.copy_callback([("douyin", "shop-C")]))
            write.assert_called_once()
        copy_dialog.deleteLater()
        self.host._discard_embedded_shop_setup(force=True)

    def test_successful_save_closes_setup_and_restores_original_chat(self):
        original = self.host.pages.currentWidget()
        _state, dialog = self.open_setup()
        dialog.controls["origins"].setPlainText("模拟仓库")
        dialog.set_step(5)
        self.assertTrue(dialog.save())
        self.assertIsNone(self.host._embedded_shop_setup)
        self.assertIs(self.host.pages.currentWidget(), original)
        self.assertIn("模拟仓库", self.store.get("pinduoduo", "shop-B")["service_profile"]["origins"])
        self.assertEqual(self.host.current_session_id, self.a["session_id"])
        self.assertEqual(self.host.source_text.toPlainText(), "原店问题")
        self.assertEqual(self.host.draft_text.toPlainText(), "原店回复草稿")

    def test_explicit_shell_return_to_chat_preserves_wizard_and_resume(self):
        from ui.main_ui import MainWindow
        original = self.host.pages.currentWidget()
        state, dialog = self.open_setup()
        dialog.set_step(3)
        insurance = dialog.controls["insurance"]
        insurance.setCurrentIndex(insurance.findData(True))
        editor = dialog.controls["insurance_note"]
        editor.setPlainText("尚未保存的保险说明")
        self.window.activateWindow()
        self.app.processEvents()
        editor.setFocus()
        self.app.processEvents()
        self.assertTrue(editor.hasFocus())
        self.assertIs(dialog._draft_focus, editor)
        cursor = editor.textCursor()
        cursor.setPosition(2)
        cursor.setPosition(6, cursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        self.window.switchTo(self.view)
        switch = self.window.switchTo
        status_before = dialog.status.text()
        def switch_with_notice(view):
            switch(view)
            if view is self.host:
                self.host._notify_embedded_shop_setup_context()
        with patch.object(self.window, "switchTo", side_effect=switch_with_notice):
            MainWindow._return_to_reception_chat(self.window)
        self.assertIs(self.window.stackedWidget.currentWidget(), self.host)
        self.assertIs(self.host.pages.currentWidget(), original)
        self.assertIs(self.host._embedded_shop_setup, state)
        self.assertEqual(editor.toPlainText(), "尚未保存的保险说明")
        self.assertTrue(self.host.embedded_setup_resume.isVisible())
        self.assertFalse(self.store.path.exists())
        self.assertTrue(self.host._resume_embedded_shop_setup())
        self.app.processEvents()
        self.assertIs(self.host.pages.currentWidget(), dialog)
        self.assertEqual(editor.toPlainText(), "尚未保存的保险说明")
        self.assertIs(dialog._draft_focus, editor)
        self.assertTrue(editor.hasFocus())
        cursor = editor.textCursor()
        self.assertEqual((cursor.anchor(), cursor.position()), (2, 6))
        self.host.search.setFocus()
        self.app.processEvents()
        self.assertTrue(self.host.search.hasFocus())
        self.assertTrue(state["guard"]())
        self.assertEqual(dialog.status.text(), status_before)
        self.host._discard_embedded_shop_setup(force=True)
        self.assert_untouched()

    def test_escape_returns_to_chat_and_preserves_embedded_draft(self):
        original = self.host.pages.currentWidget()
        _state, dialog = self.open_setup()
        dialog.controls["origins"].setPlainText("不保存")
        dialog.setFocus()
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertIs(self.host._embedded_shop_setup["dialog"], dialog)
        self.assertIs(self.host.pages.currentWidget(), original)
        self.assertEqual(dialog.controls["origins"].toPlainText(), "不保存")
        self.assertTrue(self.host._resume_embedded_shop_setup())
        self.host._discard_embedded_shop_setup(force=True)
        self.assert_untouched()


if __name__ == "__main__":
    unittest.main()
