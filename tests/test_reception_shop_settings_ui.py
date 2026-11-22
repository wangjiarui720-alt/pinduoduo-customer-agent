import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_shop_settings import ReceptionShopSettingsError, ReceptionShopSettingsStore
from tests.test_reception_shop_settings import settings
from ui.reception_shop_settings import ReceptionShopSettingsUI


class ReceptionShopSettingsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["shop-ai-settings-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("douyin", "shop A")
        self.b = self.registry.create("pinduoduo", "shop B")
        self.unverified = self.registry.create("douyin", "unverified", legacy_account={"shop_id": "legacy-shop"})
        for session in (self.a, self.b):
            self.registry.bind_verified_identity(session["session_id"], {"success": True, "platform": session["platform"],
                "shop_id": "same-official-id", "user_id": "official-operator"})
        self.host = SimpleNamespace(registry=self.registry, current_session_id="", open_session=Mock(),
                                    auto_controller=Mock(), _disposed=False)
        self.path = Path(self.folder.name) / "reception_shop_settings.json"
        self.store = ReceptionShopSettingsStore(self.path)
        self.ui = ReceptionShopSettingsUI(self.host, store=self.store)
        self.changed = []
        self.ui.changed.connect(lambda *args: self.changed.append(args))
        self.registry_before = self.registry.path.read_bytes()

    def tearDown(self):
        self.ui.deleteLater()
        self.app.processEvents()

    def select(self, session):
        index = next((i for i in range(self.ui.shop_combo.count())
                      if self.ui.shop_combo.itemData(i) == (session["platform"], "same-official-id")), -1)
        self.assertGreater(index, 0)
        self.ui.shop_combo.setCurrentIndex(index)

    def target(self, session):
        index = next((i for i in range(self.ui.target_combo.count())
                      if self.ui.target_combo.itemData(i) == (session["platform"], "same-official-id")), -1)
        self.assertGreater(index, 0)
        self.ui.target_combo.setCurrentIndex(index)

    def test_only_verified_shops_are_selectable_and_no_selection_does_not_write_or_arm(self):
        self.assertEqual(self.ui.shop_combo.count(), 3)
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assertFalse(self.ui.save_settings())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])
        self.host.open_session.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)

    def test_refresh_preserves_existing_copy_target_and_draft(self):
        self.select(self.a)
        self.target(self.b)
        self.ui.instructions_edit.setPlainText('尚未保存的指令')
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.shop_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertEqual(self.ui.target_combo.currentData(), ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '尚未保存的指令')
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_refresh_clears_copy_target_that_is_no_longer_verified(self):
        self.select(self.a)
        self.target(self.b)
        self.registry.remove(self.b['session_id'])
        self.ui.refresh_sessions()
        self.assertIsNone(self.ui.target_combo.currentData())
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.assertFalse(self.path.exists())

    def test_refresh_keeps_target_changed_while_verified_list_is_read(self):
        self.select(self.a)
        self.target(self.b)
        original = self.ui._verified_sessions
        changed = []
        def read():
            if not changed:
                changed.append(True)
                self.target(self.a)
            return original()
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.ui.refresh_sessions()
        self.assertTrue(changed)
        self.assertEqual(self.ui.target_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.assertFalse(self.path.exists())

    def test_refresh_keeps_shop_changed_during_list_read_and_both_drafts(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        original = self.ui._verified_sessions
        changed = []
        def read():
            if not changed:
                changed.append(True)
                self.select(self.b)
                self.ui.instructions_edit.setPlainText('店 B 草稿')
            return original()
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.ui.refresh_sessions()
        self.assertEqual(self.ui.shop_combo.currentData(), ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 B 草稿')
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertFalse(self.path.exists())

    def test_newer_refresh_is_not_overwritten_by_older_list_result(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        original = self.ui._verified_sessions
        entered = []
        def read():
            snapshot = original()
            if not entered:
                entered.append(True)
                third = self.registry.create('douyin', 'shop C')
                self.registry.bind_verified_identity(third['session_id'], {
                    'success': True, 'platform': 'douyin', 'shop_id': 'third-shop', 'user_id': 'operator'})
                self.ui.refresh_sessions()
            return snapshot
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.ui.refresh_sessions()
        scopes = [self.ui.shop_combo.itemData(i) for i in range(self.ui.shop_combo.count())]
        self.assertIn(('douyin', 'third-shop'), scopes)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertFalse(self.path.exists())

    def test_old_refresh_error_does_not_override_newer_success(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        original = self.ui._verified_sessions
        entered = []
        def read():
            if not entered:
                entered.append(True)
                self.ui.refresh_sessions()
                raise RuntimeError('old read failed')
            return original()
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.ui.refresh_sessions()
        self.assertFalse(self.ui._load_failed)
        self.assertNotIn('列表读取失败', self.ui.status_label.text())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertFalse(self.path.exists())

    def test_locate_current_shop_does_not_switch_after_list_read_failure(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        self.host.current_session_id = self.b['session_id']
        original = self.ui._verified_sessions
        calls = []
        def read():
            calls.append(True)
            if len(calls) == 1:
                raise RuntimeError('list unavailable')
            return original()
        with patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.assertFalse(self.ui.select_current_shop())
        self.assertEqual(self.ui.shop_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertTrue(self.ui._load_failed)
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assertFalse(self.path.exists())

    def test_locate_current_shop_distinguishes_second_read_error_from_unverified(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        self.host.current_session_id = self.b['session_id']
        with patch.object(self.ui, 'refresh_sessions', return_value=True), \
             patch.object(self.ui, '_verified_sessions', side_effect=RuntimeError('read error')):
            self.assertFalse(self.ui.select_current_shop())
        self.assertEqual(self.ui.shop_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertIn('读取失败', self.ui.status_label.text())
        self.assertFalse(self.ui.save_button.isEnabled())

    def test_locate_does_not_override_new_selection_during_identity_read(self):
        self.select(self.a)
        original = self.ui._verified_sessions
        entered = []
        def read():
            if not entered:
                entered.append(True)
                self.select(self.b)
                self.ui.instructions_edit.setPlainText('店 B 草稿')
            return original()
        with patch.object(self.ui, 'refresh_sessions', return_value=True), \
             patch.object(self.ui, '_verified_sessions', side_effect=read):
            self.assertFalse(self.ui.select_current_shop(self.a['session_id']))
        self.assertEqual(self.ui.shop_combo.currentData(), ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 B 草稿')
        self.assertFalse(self.path.exists())

    def test_explicit_shop_guard_prevents_old_selection_after_refresh(self):
        self.select(self.b)
        self.ui.instructions_edit.setPlainText('店 B 草稿')
        self.host.current_session_id = self.a['session_id']
        def refresh_and_switch():
            self.host.current_session_id = self.b['session_id']
            return True
        with patch.object(self.ui, 'refresh_sessions', side_effect=refresh_and_switch):
            self.assertFalse(self.ui.select_current_shop(
                self.a['session_id'], scope_guard=lambda: self.host.current_session_id == self.a['session_id']))
        self.assertEqual(self.ui.shop_combo.currentData(), ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 B 草稿')
        self.assertFalse(self.path.exists())

    def test_locate_requires_current_identity_to_exist_in_displayed_list(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        self.host.current_session_id = 'new-session'
        session = {'session_id': 'new-session', 'platform': 'douyin', 'shop_id': 'new-shop'}
        with patch.object(self.ui, 'refresh_sessions', return_value=True), \
             patch.object(self.ui, '_verified_sessions', return_value=[session]):
            self.assertFalse(self.ui.select_current_shop())
        self.assertEqual(self.ui.shop_combo.currentData(), ('douyin', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')
        self.assertIn('刷新', self.ui.status_label.text())
        self.assertFalse(self.path.exists())

    def test_locate_does_not_report_success_if_target_settings_fail_to_load(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText('店 A 草稿')
        self.host.current_session_id = self.b['session_id']
        with patch.object(self.ui, 'refresh_sessions', return_value=True), \
             patch.object(self.store, 'get', side_effect=RuntimeError('read error')):
            self.assertFalse(self.ui.select_current_shop())
        self.assertTrue(self.ui._load_failed)
        self.assertFalse(self.ui.save_button.isEnabled())
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), '店 A 草稿')

    def test_compact_form_can_scroll_without_saving_or_losing_draft(self):
        self.select(self.a)
        self.ui.resize(480, 525)
        self.ui.show()
        self.ui.instructions_edit.setPlainText("尚未保存的店铺指令")
        self.app.processEvents()
        scroll = self.ui.settings_scroll
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        scroll.ensureWidgetVisible(self.ui.copy_button)
        self.app.processEvents()
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "尚未保存的店铺指令")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])
        self.host.auto_controller.set_enabled.assert_not_called()
        self.ui.hide()

    def test_basic_copy_preserves_other_shop_data_and_emits_only_target_scope(self):
        from core.reception_service_profile import DEFAULT_PROFILE
        self.select(self.a)
        self.ui._service_profile = {**DEFAULT_PROFILE, "origins": ["广东仓"]}
        self.assertTrue(self.ui.save_settings())
        self.changed.clear()
        self.store.save("pinduoduo", "same-official-id", settings(knowledge_context="目标商品事实"))
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        self.assertTrue(dialog.copy())
        target = self.store.get("pinduoduo", "same-official-id")
        self.assertEqual(target["knowledge_context"], "目标商品事实")
        self.assertEqual(target["service_profile"]["origins"], ["广东仓"])
        self.assertEqual(self.changed, [("pinduoduo", "same-official-id")])
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.open_session.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_basic_copy_rechecks_removed_target_and_unsaved_source(self):
        from core.reception_service_profile import DEFAULT_PROFILE
        self.select(self.a)
        self.ui._service_profile = {**DEFAULT_PROFILE}
        self.ui.save_settings()
        self.changed.clear()
        self.ui.instructions_edit.setPlainText("未保存指令")
        with self.assertRaises(ReceptionShopSettingsError):
            self.ui.build_basic_copy_dialog()
        self.ui.save_settings()
        self.changed.clear()
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        before = self.path.read_bytes()
        self.registry.remove(self.b["session_id"])
        self.assertFalse(dialog.copy())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.changed, [])

    def test_basic_copy_rechecks_new_target_draft_before_writing(self):
        from core.reception_service_profile import DEFAULT_PROFILE
        self.select(self.a)
        self.ui._service_profile = {**DEFAULT_PROFILE}
        self.ui.save_settings()
        self.changed.clear()
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        before = self.path.read_bytes()
        self.ui._drafts[("pinduoduo", "same-official-id")] = settings(instructions="目标新草稿")
        self.assertFalse(dialog.copy())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.changed, [])

    def test_wizard_copy_requires_saving_edited_fields_first(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.copy_callback = Mock(return_value=True)
        dialog.controls["origins"].setPlainText("新增仓库")
        self.assertFalse(dialog.copy_settings())
        dialog.copy_callback.assert_not_called()
        self.assertIn("先保存", dialog.status.text())
        self.assertFalse(self.path.exists())

    def test_six_step_cancel_and_save_preserve_drafts_and_target_scope(self):
        self.select(self.a)
        self.ui.knowledge_edit.setPlainText("原知识草稿")
        dialog = self.ui.build_setup_wizard()
        dialog.controls["origins"].setPlainText("广东仓")
        dialog.reject()
        dialog.deleteLater()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.ui.knowledge_edit.toPlainText(), "原知识草稿")
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.pages.count(), 6)
        dialog.controls["origins"].setPlainText("浙江仓")
        dialog.controls["couriers"].setPlainText("中通\n顺丰")
        dialog.controls["shipping_time"].setCurrentText("48小时内")
        dialog.controls["insurance"].setCurrentIndex(2)
        dialog.set_step(5)
        self.assertIn("48小时内", dialog.summary.toPlainText())
        self.assertTrue(dialog.save())
        saved = self.store.get("douyin", "same-official-id")
        self.assertEqual(saved["service_profile"]["origins"], ["浙江仓"])
        self.assertFalse(saved["service_profile"]["insurance"])
        self.assertEqual(saved["knowledge_context"], "原知识草稿")
        self.assertEqual(self.changed, [("douyin", "same-official-id")])
        self.assertEqual(self.store.get("pinduoduo", "same-official-id"), {})
        self.select(self.b)
        self.select(self.a)
        self.assertTrue(self.ui.save_settings())
        self.assertEqual(self.store.get("douyin", "same-official-id")["service_profile"], saved["service_profile"])
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_setup_does_not_save_to_changed_scope_and_failure_keeps_form(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.controls["origins"].setPlainText("广东仓")
        dialog.set_step(5)
        self.select(self.b)
        self.assertFalse(dialog.save())
        self.assertFalse(self.path.exists())
        self.assertEqual(dialog.controls["origins"].toPlainText(), "广东仓")
        self.select(self.a)
        with patch.object(self.store, "save", side_effect=ReceptionShopSettingsError("disk")):
            self.assertFalse(dialog.save())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_setup_conditional_fields_and_compact_navigation_remain_available(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.controls["allowed_couriers"].isEnabled())
        dialog.controls["custom_courier"].setCurrentIndex(1)
        self.assertTrue(dialog.controls["allowed_couriers"].isEnabled())
        dialog.set_step(2)
        dialog.set_step(5)
        self.assertEqual(dialog.pages.currentIndex(), 2)
        self.assertIn("快递", dialog.status.text())
        dialog.controls["allowed_couriers"].setPlainText("顺丰")
        dialog.set_step(5)
        self.assertEqual(dialog.pages.currentIndex(), 5)
        self.assertIn("顺丰", dialog.summary.toPlainText())
        dialog.resize(720, 480)
        dialog.set_step(4)
        dialog.show()
        self.app.processEvents()
        self.assertGreater(dialog.pages.currentWidget().verticalScrollBar().maximum(), 0)
        self.assertLessEqual(dialog.next_button.geometry().bottom(), dialog.height())
        self.assertTrue(dialog.next_button.isVisible())
        dialog.reject()
        self.assertFalse(self.path.exists())

    def test_wizard_top_steps_fit_and_preserve_draft_on_navigation_and_cancel(self):
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        callback = Mock(return_value=True)
        dialog.save_callback = callback
        dialog.resize(720, 480)
        dialog.show()
        self.app.processEvents()
        dialog.controls['origins'].setPlainText('演示仓库')
        positions = [button.mapTo(dialog, QPoint()) for button in dialog.step_buttons]
        self.assertEqual(len({point.y() for point in positions}), 1)
        for i, (button, point) in enumerate(zip(dialog.step_buttons, positions)):
            self.assertGreaterEqual(point.x(), 0)
            self.assertLessEqual(point.x() + button.width(), dialog.width())
            self.assertTrue(button.isVisible())
            self.assertIn(str(i + 1), button.accessibleName())
            button.click()
            self.assertEqual(dialog.pages.currentIndex(), i)
            self.assertTrue(button.isChecked())
            self.assertEqual(dialog.controls['origins'].toPlainText(), '演示仓库')
        self.assertTrue(dialog.save_button.isVisible())
        self.assertLessEqual(dialog.save_button.mapTo(dialog, QPoint()).y() + dialog.save_button.height(), dialog.height())
        self.assertGreaterEqual(dialog.summary_card.width(), 350)
        self.assertTrue(dialog.summary.isReadOnly())
        self.assertIn('演示仓库', dialog.summary.toPlainText())
        dialog.step_buttons[1].setFocus()
        QTest.keyClick(dialog.step_buttons[1], Qt.Key.Key_Space)
        self.assertEqual(dialog.pages.currentIndex(), 1)
        dialog.reject()
        callback.assert_not_called()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_finish_summary_card_displays_long_draft_without_saving(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.resize(720, 480)
        dialog.show()
        dialog.controls['origins'].setPlainText('\n'.join(
            f'演示仓库{i:02}' + '路' * 70 for i in range(20)))
        dialog.set_step(5)
        self.app.processEvents()
        self.assertEqual(dialog.pages.currentIndex(), 5)
        self.assertTrue(dialog.summary.isReadOnly())
        self.assertIn('演示仓库19', dialog.summary.toPlainText())
        self.assertGreater(dialog.summary.verticalScrollBar().maximum(), 0)
        self.assertTrue(dialog.save_button.isVisible())
        dialog.reject()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_finish_background_is_decorative_and_missing_asset_falls_back(self):
        self.select(self.a)
        save = Mock(return_value=True)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.save_callback = save
        dialog.controls['origins'].setPlainText('演示仓库')
        dialog.set_step(5)
        page = dialog.pages.widget(5).widget()
        self.assertFalse(page._background.isNull())
        for width, height in ((720, 480), (1100, 780)):
            dialog.resize(width, height)
            dialog.show()
            self.app.processEvents()
            pixel = page.grab().toImage().pixelColor(5, page.height() - 5)
            self.assertLess(pixel.red(), 255)
            self.assertGreaterEqual(pixel.blue(), pixel.red())
            self.assertIn('演示仓库', dialog.summary.toPlainText())
            self.assertTrue(dialog.save_button.isVisible())
        dialog.reject()
        save.assert_not_called()
        self.assertFalse(self.path.exists())
        with patch('ui.reception_shop_setup.get_resource_path', return_value=self.path / 'missing.png'):
            fallback = self.ui.build_setup_wizard()
            self.addCleanup(fallback.deleteLater)
            fallback_save = Mock(return_value=True)
            fallback.save_callback = fallback_save
            fallback.controls['origins'].setPlainText('回退背景演示仓库')
            fallback.set_step(5)
            for width, height in ((720, 480), (1100, 780)):
                fallback.resize(width, height)
                fallback.show()
                self.app.processEvents()
                page = fallback.pages.widget(5).widget()
                self.assertTrue(page._background.isNull())
                pixel = page.grab().toImage().pixelColor(5, page.height() - 5)
                self.assertLess(pixel.red(), 255)
                self.assertGreater(pixel.blue(), pixel.red())
                self.assertIn('回退背景演示仓库', fallback.summary.toPlainText())
                self.assertTrue(fallback.save_button.isVisible())
            fallback.reject()
            fallback_save.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_style_cards_preview_locally_and_cancel_preserves_parent_draft(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("未保存的商家草稿")
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.set_step(1)
        replies = set()
        for style, button in dialog.style_buttons.items():
            button.click()
            self.assertEqual(dialog.style_combo.currentText(), style)
            self.assertEqual([name for name, item in dialog.style_buttons.items() if item.isChecked()], [style])
            replies.add(dialog.style_preview_reply.text())
            self.assertIn(style, dialog.style_preview_reply.accessibleName())
        self.assertEqual(len(replies), 13)
        self.assertEqual(dialog.style_preview_question.text(), "这个有货吗？")
        self.assertIn("不会发送", dialog.style_preview_note.text())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])
        dialog.reject()
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "未保存的商家草稿")
        self.assertEqual(self.ui.style_combo.currentText(), "简短自然")
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.open_session.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_style_preview_preserves_length_and_saves_existing_fields_only(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        length = dialog.controls["reply_length"]
        self.assertEqual([length.itemData(i) for i in range(length.count())], ["", "精简", "适中", "自由"])
        for index in range(length.count()):
            length.setCurrentIndex(index)
            dialog.style_buttons["温柔型"].click()
            preview = dialog.style_preview_reply.text()
            dialog.set_step(2)
            dialog.set_step(1)
            self.assertEqual(length.currentIndex(), index)
            self.assertEqual(dialog.style_preview_reply.text(), preview)
        dialog.set_step(5)
        self.assertTrue(dialog.save())
        saved = self.store.get("douyin", "same-official-id")
        self.assertEqual(saved["reply_style"], "温柔型")
        self.assertEqual(saved["service_profile"]["reply_length"], "自由")
        self.assertNotIn("preview", saved)
        self.assertEqual(self.changed, [("douyin", "same-official-id")])
        self.assertEqual(self.store.get("pinduoduo", "same-official-id"), {})

    def test_style_preview_reflows_without_horizontal_scroll_or_saving(self):
        from PyQt6.QtWidgets import QBoxLayout
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.set_step(1)
        dialog.show()
        for width, height, direction in (
                (960, 680, QBoxLayout.Direction.LeftToRight),
                (720, 480, QBoxLayout.Direction.TopToBottom)):
            dialog.resize(width, height)
            self.app.processEvents()
            scroll = dialog.pages.currentWidget()
            self.assertEqual(dialog.style_step.columns.direction(), direction)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            scroll.ensureWidgetVisible(dialog.style_preview_reply)
            self.app.processEvents()
            self.assertTrue(dialog.style_preview_reply.isVisible())
            self.assertTrue(dialog.next_button.isVisible())
            self.assertLessEqual(dialog.next_button.geometry().bottom(), dialog.height())
        dialog.reject()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_length_slider_has_verified_three_stops_without_converting_unknown(self):
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.length_unconfigured.isChecked())
        self.assertFalse(dialog.length_slider.isEnabled())
        self.assertEqual(dialog.values()["reply_length"], "")
        self.assertEqual((dialog.length_slider.minimum(), dialog.length_slider.maximum()), (0, 2))
        dialog.length_unconfigured.setChecked(False)
        for index, expected in enumerate(("精简", "适中", "自由")):
            dialog.length_slider.setValue(index)
            self.assertEqual(dialog.values()["reply_length"], expected)
            self.assertEqual(dialog.length_value.text(), expected)
        dialog.length_unconfigured.setChecked(True)
        self.assertEqual(dialog.values()["reply_length"], "")
        self.assertFalse(dialog.length_slider.isEnabled())
        dialog.set_step(5)
        self.assertTrue(dialog.save())
        saved = self.store.get("douyin", "same-official-id")
        self.assertEqual(saved["service_profile"]["reply_length"], "")
        self.assertEqual(saved["reply_style"], "简短自然")

    def test_legacy_style_is_compatible_only_when_current_and_not_rewritten(self):
        from core.reception_shop_settings import LEGACY_REPLY_STYLES, REPLY_STYLES
        for style in LEGACY_REPLY_STYLES:
            with self.subTest(style=style):
                self.select(self.b)
                self.store.save("douyin", "same-official-id", settings(reply_style=style))
                self.ui._drafts.pop(("douyin", "same-official-id"), None)
                self.select(self.a)
                before = self.path.read_bytes()
                offered = [self.ui.style_combo.itemText(i) for i in range(self.ui.style_combo.count())]
                self.assertEqual(offered, [*REPLY_STYLES, style])
                dialog = self.ui.build_setup_wizard()
                self.addCleanup(dialog.deleteLater)
                self.assertEqual(tuple(dialog.style_buttons), REPLY_STYLES)
                self.assertEqual(dialog.style_combo.currentText(), style)
                self.assertTrue(dialog.legacy_style_button.isChecked())
                self.assertFalse(any(button.isChecked() for button in dialog.style_buttons.values()))
                dialog.style_buttons["专业型"].click()
                dialog.legacy_style_button.click()
                self.assertEqual(dialog.style_combo.currentText(), style)
                dialog.reject()
                self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.changed, [])

    def test_original_style_has_no_legacy_choice_and_preview_is_not_saved(self):
        from core.reception_shop_settings import REPLY_STYLES
        self.store.save("douyin", "same-official-id", settings(reply_style="专业型"))
        self.select(self.a)
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        self.assertIsNone(dialog.legacy_style_button)
        self.assertEqual(dialog.style_combo.count(), 13)
        self.assertEqual(tuple(self.ui.style_combo.itemText(i) for i in range(self.ui.style_combo.count())), REPLY_STYLES)
        dialog.style_buttons["热情型"].click()
        self.assertIn("现货充足", dialog.style_preview_reply.text())
        dialog.set_step(5)
        self.assertNotIn("现货充足", dialog.summary.toPlainText())
        self.assertTrue(dialog.save())
        self.assertNotIn("现货充足", self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.store.get("douyin", "same-official-id")["reply_style"], "热情型")

    def test_save_restores_exact_scope_values_and_emits_official_scope_without_changing_registry(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("A instructions")
        self.ui.knowledge_edit.setPlainText("A verified fact")
        self.ui.style_combo.setCurrentText("温柔型")
        self.ui.prefix_edit.setText("您好，")
        self.assertTrue(self.ui.save_settings())
        self.assertEqual(self.changed, [("douyin", "same-official-id")])
        self.assertEqual(self.store.get("douyin", "same-official-id")["knowledge_context"], "A verified fact")
        self.assertEqual(self.store.get("douyin", "same-official-id")["reply_style"], "温柔型")
        self.assertEqual(self.store.get("pinduoduo", "same-official-id"), {})
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.open_session.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_switching_and_native_current_scope_restore_unsaved_drafts_without_opening_a_page(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("A unsaved draft")
        self.select(self.b)
        self.ui.instructions_edit.setPlainText("B unsaved draft")
        self.host.current_session_id = self.a["session_id"]
        self.assertTrue(self.ui.select_current_shop())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "A unsaved draft")
        self.assertIn("未保存", self.ui.status_label.text())
        self.select(self.b)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "B unsaved draft")
        self.assertFalse(self.path.exists())
        self.host.open_session.assert_not_called()

    def test_copy_requires_explicit_verified_target_and_keeps_its_facts(self):
        self.store.save("douyin", "same-official-id", settings(instructions="source instruction", knowledge_context="source fact",
                                                             reply_prefix="您好，", reply_style="专业简洁"))
        self.store.save("pinduoduo", "same-official-id", settings(knowledge_context="target fact"))
        self.select(self.a)
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.assertFalse(self.ui.copy_preferences())
        self.target(self.b)
        self.assertTrue(self.ui.copy_preferences())
        target = self.store.get("pinduoduo", "same-official-id")
        self.assertEqual(target["knowledge_context"], "target fact")
        self.assertEqual(target["instructions"], "source instruction")
        self.assertEqual(target["reply_prefix"], "您好，")
        self.assertEqual(self.changed, [("pinduoduo", "same-official-id")])
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)

    def test_copy_refuses_unsaved_source_or_target_instead_of_silently_overwriting_drafts(self):
        self.store.save("pinduoduo", "same-official-id", settings(instructions="B saved"))
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("A unsaved")
        self.target(self.b)
        self.assertFalse(self.ui.copy_preferences())
        self.select(self.b)
        self.target(self.a)
        before = self.path.read_bytes()
        self.assertFalse(self.ui.copy_preferences())
        self.assertIn("目标店铺有未保存草稿", self.ui.status_label.text())
        self.assertEqual(self.path.read_bytes(), before)
        self.select(self.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "A unsaved")
        self.assertEqual(self.changed, [])

    def test_registry_identity_revocation_rejects_save_and_current_unverified_does_not_fallback(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("unsaved")
        self.host.current_session_id = self.unverified["session_id"]
        self.assertFalse(self.ui.select_current_shop())
        self.assertFalse(self.ui.save_button.isEnabled())
        self.select(self.a)
        with patch.object(self.registry, "list_sessions", return_value=[]):
            self.assertFalse(self.ui.save_settings())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.changed, [])

    def test_store_failure_preserves_current_draft_and_never_emits_changed(self):
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("keep draft")
        with patch.object(self.store, "save", side_effect=ReceptionShopSettingsError("synthetic")):
            self.assertFalse(self.ui.save_settings())
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "keep draft")
        self.assertEqual(self.changed, [])
        self.assertFalse(self.path.exists())

    def test_failed_other_shop_load_does_not_cache_prior_shops_fields_as_its_draft(self):
        self.store.save("pinduoduo", "same-official-id", settings(instructions="B saved", knowledge_context="B fact"))
        self.select(self.a)
        self.ui.instructions_edit.setPlainText("A private draft")
        original_get = self.store.get

        def failed(platform, shop):
            if platform == "pinduoduo":
                raise ReceptionShopSettingsError("synthetic")
            return original_get(platform, shop)

        with patch.object(self.store, "get", side_effect=failed):
            self.select(self.b)
            self.assertFalse(self.ui.save_button.isEnabled())
            self.assertEqual(self.ui.instructions_edit.toPlainText(), "")
            self.select(self.a)
            self.assertEqual(self.ui.instructions_edit.toPlainText(), "A private draft")
        self.select(self.b)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "B saved")
        self.assertEqual(self.ui.knowledge_edit.toPlainText(), "B fact")
        self.assertEqual(self.changed, [])
