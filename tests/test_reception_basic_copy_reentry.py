"""Protect unsaved target drafts during reentrant basic configuration copy."""
import unittest
from unittest.mock import patch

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
