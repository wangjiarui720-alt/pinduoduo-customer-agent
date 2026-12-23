"""Protect unsaved target drafts during reentrant basic configuration copy."""
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt

from core.reception_service_profile import DEFAULT_PROFILE
from tests.test_reception_shop_settings_ui import ReceptionShopSettingsUiTests


class BasicCopyReentryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ReceptionShopSettingsUiTests.setUpClass()

    def setUp(self):
        self.f = ReceptionShopSettingsUiTests('test_basic_copy_preserves_other_shop_data_and_emits_only_target_scope')
        self.f.setUp()
        self.f.select(self.f.a)
        self.f.ui._service_profile = {**DEFAULT_PROFILE, 'origins': ['来源仓']}
        self.assertTrue(self.f.ui.save_settings())
        self.f.changed.clear()

    def tearDown(self):
        self.f.tearDown()
        self.f.doCleanups()

    def test_copy_skips_identical_target_without_a_configuration_change_signal(self):
        f = self.f
        source = ("douyin", "same-official-id")
        identical = ("pinduoduo", "same-official-id")
        preserved = {**f.store.get(*source), "instructions": "目标店自己的指令"}
        f.store.save(*identical, preserved)
        extra = f.registry.create("douyin", "另一个目标店")
        changed = ("douyin", "different-official-id")
        f.registry.bind_verified_identity(extra["session_id"], {
            "success": True, "platform": changed[0], "shop_id": changed[1], "user_id": "operator"})
        f.ui.refresh_sessions()
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        item = next(dialog.targets.item(i) for i in range(dialog.targets.count())
                    if dialog.targets.item(i).data(Qt.ItemDataRole.UserRole) == identical)
        self.assertIn("基础配置一致", item.text())
        self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEnabled)
        dialog._select_all(True)
        self.assertEqual(dialog.selected_scopes(), [changed])
        with patch.object(f.store, "copy_basic_configuration", wraps=f.store.copy_basic_configuration) as copy:
            self.assertFalse(dialog.copy_callback([identical, changed]))
            copy.assert_not_called()
            self.assertTrue(dialog.copy())
            self.assertEqual(copy.call_args.args[2], [changed])
        self.assertEqual(f.store.get(*identical), preserved)
        self.assertEqual(f.changed, [changed])

    def test_copy_preview_shows_only_changed_fields_and_does_not_check_a_shop(self):
        f = self.f
        f.ui._service_profile = {**DEFAULT_PROFILE, "origins": ["来源仓"], "insurance": False}
        self.assertTrue(f.ui.save_settings())
        f.changed.clear()
        target = ("pinduoduo", "same-official-id")
        saved_target = {**f.store.get("douyin", "same-official-id"), "instructions": "目标知识说明",
                        "service_profile": {**DEFAULT_PROFILE, "origins": ["目标仓"],
                                            "shipping_time": "72 小时内", "insurance": True}}
        f.store.save(*target, saved_target)
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog.targets.setCurrentRow(0)
        dialog.show_changes.setChecked(True)
        preview = dialog.change_details.toPlainText()
        self.assertIn("发货地\n复制前 目标仓\n将复制为 来源仓", preview)
        self.assertIn("发货时效\n复制前 72 小时内\n将复制为 未配置", preview)
        self.assertIn("提供运费险\n复制前 是\n将复制为 否", preview)
        self.assertNotIn("目标知识说明", preview)
        self.assertNotIn("合作快递", preview)
        self.assertEqual(dialog.selected_scopes(), [])
        self.assertEqual(f.changed, [])
        self.assertEqual(f.store.get(*target), saved_target)

    def test_new_target_draft_survives_copy_and_switch(self):
        f = self.f
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        original = f.store.copy_basic_configuration
        def copy(*args, **kwargs):
            result = original(*args, **kwargs)
            f.select(f.b)
            f.ui.instructions_edit.setPlainText('复制期间的新草稿')
            f.select(f.a)
            return result
        with patch.object(f.store, 'copy_basic_configuration', side_effect=copy):
            self.assertTrue(dialog.copy())
        scope = ('pinduoduo', 'same-official-id')
        self.assertEqual(f.ui._drafts[scope]['instructions'], '复制期间的新草稿')
        self.assertIn(scope, f.ui._conflicts)
        self.assertIn('新草稿仍保留', f.ui.status_label.text())
        f.select(f.b)
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '复制期间的新草稿')
        self.assertFalse(f.ui.save_button.isEnabled())
        self.assertEqual(f.store.get(*scope)['service_profile']['origins'], ['来源仓'])

    def test_current_target_draft_is_not_replaced(self):
        f = self.f
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        original = f.store.copy_basic_configuration
        def copy(*args, **kwargs):
            result = original(*args, **kwargs)
            f.select(f.b)
            f.ui.instructions_edit.setPlainText('当前目标新草稿')
            return result
        with patch.object(f.store, 'copy_basic_configuration', side_effect=copy):
            self.assertTrue(dialog.copy())
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '当前目标新草稿')
        self.assertFalse(f.ui.save_button.isEnabled())
        self.assertFalse(f.ui.save_settings())

    def test_old_copy_dialog_cannot_submit_after_switching_away_and_back(self):
        f = self.f
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        f.select(f.b)
        f.select(f.a)
        with patch.object(f.store, 'copy_basic_configuration', wraps=f.store.copy_basic_configuration) as copy:
            self.assertFalse(dialog.copy())
            copy.assert_not_called()
        self.assertEqual(f.changed, [])

    def test_partial_copy_receipt_keeps_all_targets_pending_verification(self):
        f = self.f
        other = f.registry.create('douyin', 'shop C')
        f.registry.bind_verified_identity(other['session_id'], {
            'success': True, 'platform': 'douyin', 'shop_id': 'other-id', 'user_id': 'operator'})
        f.ui.refresh_sessions()
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        scope = ('pinduoduo', 'same-official-id')
        selected = [scope, ('douyin', 'other-id')]
        self.assertCountEqual(dialog.selected_scopes(), selected)
        saved_before = dict(f.ui._saved)
        receipt = {scope: f.store.get(*scope)}
        with patch.object(f.store, 'copy_basic_configuration', return_value=receipt) as copy:
            self.assertFalse(dialog.copy())
            self.assertFalse(dialog.copy())
            copy.assert_called_once()
        self.assertCountEqual(f.ui._unverified_writes, selected)
        self.assertEqual(f.ui._saved, saved_before)
        self.assertEqual(f.changed, [])
        self.assertIn("结果未确认", dialog.status.text())
        self.assertFalse(dialog.confirm.isEnabled())

    def test_receipt_with_correct_target_but_missing_configuration_is_unverified(self):
        f = self.f
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        scope = ('pinduoduo', 'same-official-id')
        with patch.object(f.store, 'copy_basic_configuration', return_value={scope: {}}):
            self.assertFalse(dialog.copy())
        self.assertIn(scope, f.ui._unverified_writes)
        self.assertEqual(f.changed, [])
        self.assertIn("结果未确认", dialog.status.text())

    def test_receipt_that_changes_target_instructions_is_unverified(self):
        f = self.f
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        scope = ('pinduoduo', 'same-official-id')
        source = f.store.get('douyin', 'same-official-id')
        receipt = {scope: {**f.store.get(*scope), "instructions": "被错误覆盖",
                           "reply_style": source["reply_style"], "service_profile": source["service_profile"]}}
        with patch.object(f.store, 'copy_basic_configuration', return_value=receipt):
            self.assertFalse(dialog.copy())
        self.assertIn(scope, f.ui._unverified_writes)
        self.assertEqual(f.changed, [])
        self.assertIn("结果未确认", dialog.status.text())

    def test_clean_target_keeps_existing_copy_behavior(self):
        f = self.f
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        self.assertTrue(dialog.copy())
        scope = ('pinduoduo', 'same-official-id')
        self.assertNotIn(scope, f.ui._conflicts)
        self.assertEqual(f.ui._saved[scope], f.store.get(*scope))
        self.assertFalse(f.ui._dirty(scope))

    def test_multiple_targets_keep_only_changed_target_as_conflict(self):
        f = self.f
        other = f.registry.create('douyin', 'shop C')
        f.registry.bind_verified_identity(other['session_id'], {
            'success': True, 'platform': 'douyin', 'shop_id': 'other-id', 'user_id': 'operator'})
        f.ui.refresh_sessions()
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        original = f.store.copy_basic_configuration
        def copy(*args, **kwargs):
            result = original(*args, **kwargs)
            f.select(f.b)
            f.ui.instructions_edit.setPlainText('B 的新草稿')
            f.select(f.a)
            return result
        with patch.object(f.store, 'copy_basic_configuration', side_effect=copy):
            self.assertTrue(dialog.copy())
        dirty_scope = ('pinduoduo', 'same-official-id')
        clean_scope = ('douyin', 'other-id')
        self.assertIn(dirty_scope, f.ui._conflicts)
        self.assertEqual(f.ui._drafts[dirty_scope]['instructions'], 'B 的新草稿')
        self.assertNotIn(clean_scope, f.ui._conflicts)
        self.assertEqual(f.ui._saved[clean_scope], f.store.get(*clean_scope))
        self.assertCountEqual(f.changed, [dirty_scope, clean_scope])

    def test_failed_copy_preserves_existing_draft(self):
        f = self.f
        dialog = f.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        dialog._select_all(True)
        def fail(*args, **kwargs):
            f.select(f.b)
            f.ui.instructions_edit.setPlainText('失败期间的草稿')
            f.select(f.a)
            raise RuntimeError('synthetic failure')
        with patch.object(f.store, 'copy_basic_configuration', side_effect=fail):
            self.assertFalse(dialog.copy())
        self.assertEqual(f.ui._drafts[('pinduoduo', 'same-official-id')]['instructions'], '失败期间的草稿')


if __name__ == '__main__':
    unittest.main()
