"""Settings UI must not treat an unknown write outcome as a known failure."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt
from core.reception_shop_settings import ReceptionShopSettingsError
from core.reception_service_profile import DEFAULT_PROFILE
from tests import test_reception_shop_settings_ui as settings_fixture


class ShopSettingsUncertainWriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settings_fixture.ReceptionShopSettingsUiTests.setUpClass()

    def setUp(self):
        self.fx = settings_fixture.ReceptionShopSettingsUiTests('test_store_failure_preserves_current_draft_and_never_emits_changed')
        self.fx.setUp()
        self.ui = self.fx.ui
        self.fx.select(self.fx.a)

    def tearDown(self):
        self.fx.tearDown()
        self.fx.doCleanups()

    def test_save_after_write_uncertain_keeps_draft_and_prevents_repeat(self):
        self.ui.instructions_edit.setPlainText('unsaved merchant instruction')
        original = self.fx.store.save

        def write_then_error(*args):
            original(*args)
            raise ReceptionShopSettingsError('店铺 AI 配置保存失败，未确认已写入')

        with patch.object(self.fx.store, 'save', side_effect=write_then_error) as save:
            self.assertFalse(self.ui.save_settings())
            self.assertEqual(self.fx.store.get('douyin', 'same-official-id')['instructions'],
                             'unsaved merchant instruction')
            self.assertIn('结果未确认', self.ui.status_label.text())
            self.assertFalse(self.ui.save_button.isEnabled())
            self.assertFalse(self.ui.save_settings())
            self.assertEqual(save.call_count, 1)
        self.assertEqual(self.fx.changed, [])
        self.fx.select(self.fx.b)
        self.fx.select(self.fx.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), 'unsaved merchant instruction')
        self.assertIn('未确认', self.ui.status_label.text())
        self.assertFalse(self.ui.save_button.isEnabled())

    def test_unknown_save_exception_is_unverified_but_known_validation_is_not(self):
        self.ui.instructions_edit.setPlainText('draft')
        with patch.object(self.fx.store, 'save', side_effect=ReceptionShopSettingsError('invalid field')):
            self.assertFalse(self.ui.save_settings())
        self.assertNotIn(('douyin', 'same-official-id'), self.ui._unverified_writes)
        self.assertTrue(self.ui.save_button.isEnabled())
        original = self.fx.store.save
        def write_then_error(*args):
            original(*args)
            raise OSError('unknown outcome')
        with patch.object(self.fx.store, 'save', side_effect=write_then_error):
            self.assertFalse(self.ui.save_settings())
        self.assertIn(('douyin', 'same-official-id'), self.ui._unverified_writes)
        self.assertIn('未确认', self.ui.status_label.text())
        self.assertEqual(self.fx.changed, [])

    def test_uncertain_copy_locks_target_and_keeps_source_scope(self):
        self.ui.instructions_edit.setPlainText('source instruction')
        self.assertTrue(self.ui.save_settings())
        self.fx.changed.clear()
        self.fx.target(self.fx.b)
        original = self.fx.store.copy_preferences
        def write_then_error(*args):
            original(*args)
            raise ReceptionShopSettingsError('店铺 AI 配置保存失败，未确认已写入')
        with patch.object(self.fx.store, 'copy_preferences', side_effect=write_then_error) as copy:
            self.assertFalse(self.ui.copy_preferences())
            self.assertEqual(self.fx.store.get('pinduoduo', 'same-official-id')['instructions'], 'source instruction')
            self.assertFalse(self.ui.copy_button.isEnabled())
            self.assertFalse(self.ui.copy_preferences())
            self.assertEqual(copy.call_count, 1)
        self.assertEqual(self.fx.changed, [])
        self.assertEqual(self.ui._selected_scope, ('douyin', 'same-official-id'))
        self.fx.select(self.fx.b)
        self.assertIn('未确认', self.ui.status_label.text())
        self.assertFalse(self.ui.save_button.isEnabled())
        self.ui._discard_current_draft()
        self.assertNotIn(('pinduoduo', 'same-official-id'), self.ui._unverified_writes)
        self.assertTrue(self.ui.save_button.isEnabled())

    def test_synchronous_nested_writes_are_not_started(self):
        self.ui.instructions_edit.setPlainText('draft')
        self.fx.target(self.fx.b)
        original = self.fx.store.save
        nested = []
        def reenter(*args):
            nested.append(self.ui.save_settings())
            nested.append(self.ui.copy_preferences())
            return original(*args)
        with patch.object(self.fx.store, 'save', side_effect=reenter) as save, \
             patch.object(self.fx.store, 'copy_preferences') as copy:
            self.assertTrue(self.ui.save_settings())
            self.assertEqual(save.call_count, 1)
            copy.assert_not_called()
        self.assertEqual(nested, [False, False])
        self.assertEqual(self.fx.changed, [('douyin', 'same-official-id')])

    def test_save_post_write_failure_locks_scope_against_repeat(self):
        self.ui.instructions_edit.setPlainText('draft after save')
        original = self.fx.store.save
        with patch.object(self.fx.store, 'save', wraps=original) as save, \
             patch.object(self.ui, '_finish_save_values', side_effect=RuntimeError('view update failed')):
            self.assertFalse(self.ui.save_settings())
            self.assertIn(('douyin', 'same-official-id'), self.ui._unverified_writes)
            self.assertFalse(self.ui.save_settings())
            self.assertEqual(save.call_count, 1)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), 'draft after save')

    def test_copy_post_write_failure_locks_target_against_repeat(self):
        self.ui.instructions_edit.setPlainText('source instruction')
        self.assertTrue(self.ui.save_settings())
        self.fx.target(self.fx.b)
        target = ('pinduoduo', 'same-official-id')
        original = self.fx.store.copy_preferences
        with patch.object(self.fx.store, 'copy_preferences', wraps=original) as copy, \
             patch.object(self.ui, '_finish_copy_preferences', side_effect=RuntimeError('view update failed')):
            self.assertFalse(self.ui.copy_preferences())
            self.assertIn(target, self.ui._unverified_writes)
            self.assertFalse(self.ui.copy_preferences())
            self.assertEqual(copy.call_count, 1)

    def test_setup_wizard_reports_uncertain_save_and_keeps_fields(self):
        dialog = self.ui.build_setup_wizard()
        self.addCleanup(dialog.deleteLater)
        dialog.controls['origins'].setPlainText('draft warehouse')
        dialog.set_step(5)
        original = self.fx.store.save
        def write_then_error(*args):
            original(*args)
            raise ReceptionShopSettingsError('店铺 AI 配置保存失败，未确认已写入')
        with patch.object(self.fx.store, 'save', side_effect=write_then_error) as save:
            self.assertFalse(dialog.save())
            self.assertFalse(dialog.save())
            self.assertEqual(save.call_count, 1)
        self.assertIn('未确认', dialog.status.text())
        self.assertEqual(dialog.controls['origins'].toPlainText(), 'draft warehouse')
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assertEqual(self.fx.changed, [])

    def test_uncertain_write_during_shop_switch_keeps_both_drafts(self):
        self.ui.instructions_edit.setPlainText('A draft')
        original = self.fx.store.save
        def switch_then_error(*args):
            original(*args)
            self.fx.select(self.fx.b)
            self.ui.instructions_edit.setPlainText('B draft')
            raise ReceptionShopSettingsError('店铺 AI 配置保存失败，未确认已写入')
        with patch.object(self.fx.store, 'save', side_effect=switch_then_error):
            self.assertFalse(self.ui.save_settings())
        self.assertEqual(self.ui._selected_scope, ('pinduoduo', 'same-official-id'))
        self.assertEqual(self.ui.instructions_edit.toPlainText(), 'B draft')
        self.assertTrue(self.ui.save_button.isEnabled())
        self.fx.select(self.fx.a)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), 'A draft')
        self.assertIn('未确认', self.ui.status_label.text())
        self.assertFalse(self.ui.save_button.isEnabled())
        self.fx.select(self.fx.b)
        self.assertEqual(self.ui.instructions_edit.toPlainText(), 'B draft')
        self.assertEqual(self.fx.changed, [])

    def test_uncertain_basic_copy_locks_target_across_new_dialogs(self):
        self.ui._service_profile = {**DEFAULT_PROFILE, 'origins': ['sample warehouse']}
        self.assertTrue(self.ui.save_settings())
        self.fx.changed.clear()
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        target = ('pinduoduo', 'same-official-id')
        original = self.fx.store.copy_basic_configuration
        def write_then_error(*args, **kwargs):
            original(*args, **kwargs)
            raise ReceptionShopSettingsError('店铺 AI 配置保存失败，未确认已写入')
        with patch.object(self.fx.store, 'copy_basic_configuration', side_effect=write_then_error) as copy:
            with self.assertRaises(ReceptionShopSettingsError):
                dialog.copy_callback([target])
            self.assertTrue(self.fx.store.get(*target).get('service_profile'))
            self.assertIn(target, self.ui._unverified_writes)
            self.assertFalse(dialog.copy_callback([target]))
            self.assertEqual(copy.call_count, 1)
        self.assertEqual(self.fx.changed, [])
        reopened = self.ui.build_basic_copy_dialog()
        self.addCleanup(reopened.deleteLater)
        item = next(reopened.targets.item(i) for i in range(reopened.targets.count())
                    if reopened.targets.item(i).data(Qt.ItemDataRole.UserRole) == target)
        self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEnabled)
        self.fx.select(self.fx.b)
        self.assertIn('未确认', self.ui.status_label.text())
        self.assertFalse(self.ui.save_button.isEnabled())

    def test_basic_copy_blocks_reentrant_save(self):
        self.ui._service_profile = {**DEFAULT_PROFILE, 'origins': ['sample warehouse']}
        self.assertTrue(self.ui.save_settings())
        self.fx.changed.clear()
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        target = ('pinduoduo', 'same-official-id')
        original = self.fx.store.copy_basic_configuration
        nested = []
        def reenter(*args, **kwargs):
            nested.append(self.ui.save_settings())
            return original(*args, **kwargs)
        with patch.object(self.fx.store, 'copy_basic_configuration', side_effect=reenter) as copy, \
             patch.object(self.fx.store, 'save') as save:
            self.assertTrue(dialog.copy_callback([target]))
            self.assertEqual(copy.call_count, 1)
            save.assert_not_called()
        self.assertEqual(nested, [False])
        self.assertEqual(self.fx.changed, [target])

    def test_basic_copy_preflight_read_failure_is_known_no_write(self):
        self.ui._service_profile = {**DEFAULT_PROFILE, 'origins': ['sample warehouse']}
        self.assertTrue(self.ui.save_settings())
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        target = ('pinduoduo', 'same-official-id')
        with patch.object(self.fx.registry, 'list_sessions', side_effect=RuntimeError('offline')), \
             patch.object(self.fx.store, 'copy_basic_configuration') as copy:
            self.assertFalse(dialog.copy_callback([target]))
            copy.assert_not_called()
        self.assertNotIn(target, self.ui._unverified_writes)

    def test_uncertain_basic_copy_locks_every_selected_target(self):
        third = self.fx.registry.create('douyin', 'shop C')
        self.fx.registry.bind_verified_identity(third['session_id'], {'success': True, 'platform': 'douyin',
            'shop_id': 'third-official-id', 'user_id': 'third-operator'})
        self.ui.refresh_sessions()
        self.fx.select(self.fx.a)
        self.ui._service_profile = {**DEFAULT_PROFILE, 'origins': ['sample warehouse']}
        self.assertTrue(self.ui.save_settings())
        self.fx.changed.clear()
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        targets = [('pinduoduo', 'same-official-id'), ('douyin', 'third-official-id')]
        original = self.fx.store.copy_basic_configuration
        def write_then_error(*args, **kwargs):
            original(*args, **kwargs)
            raise ReceptionShopSettingsError('店铺 AI 配置保存失败，未确认已写入')
        with patch.object(self.fx.store, 'copy_basic_configuration', side_effect=write_then_error) as copy:
            with self.assertRaises(ReceptionShopSettingsError):
                dialog.copy_callback(targets)
            self.assertTrue(set(targets).issubset(self.ui._unverified_writes))
            self.assertFalse(dialog.copy_callback(targets))
            self.assertEqual(copy.call_count, 1)
        self.assertEqual(self.fx.changed, [])

    def test_basic_copy_post_write_failure_locks_all_targets_and_cannot_repeat(self):
        third = self.fx.registry.create('douyin', 'shop C')
        self.fx.registry.bind_verified_identity(third['session_id'], {'success': True, 'platform': 'douyin',
            'shop_id': 'third-official-id', 'user_id': 'third-operator'})
        self.ui.refresh_sessions()
        self.fx.select(self.fx.a)
        self.ui._service_profile = {**DEFAULT_PROFILE, 'origins': ['sample warehouse']}
        self.assertTrue(self.ui.save_settings())
        self.fx.changed.clear()
        dialog = self.ui.build_basic_copy_dialog()
        self.addCleanup(dialog.deleteLater)
        targets = [('pinduoduo', 'same-official-id'), ('douyin', 'third-official-id')]
        original = self.fx.store.copy_basic_configuration
        with patch.object(self.fx.store, 'copy_basic_configuration', wraps=original) as copy, \
             patch.object(self.ui, '_update_enabled', side_effect=RuntimeError('view update failed')):
            with self.assertRaisesRegex(RuntimeError, 'view update failed'):
                dialog.copy_callback(targets)
            self.assertEqual(copy.call_count, 1)
            self.assertTrue(set(targets).issubset(self.ui._unverified_writes))
        reopened = self.ui.build_basic_copy_dialog()
        self.addCleanup(reopened.deleteLater)
        for target in targets:
            item = next(reopened.targets.item(i) for i in range(reopened.targets.count())
                        if reopened.targets.item(i).data(Qt.ItemDataRole.UserRole) == target)
            self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEnabled)
        with patch.object(self.fx.store, 'copy_basic_configuration') as copy:
            self.assertFalse(reopened.copy_callback(targets))
            copy.assert_not_called()


if __name__ == '__main__':
    unittest.main()
