"""Shop drafts must not overwrite independently updated settings."""
import unittest
from unittest.mock import patch

from core.reception_shop_settings import ReceptionShopSettingsError
from tests.test_reception_shop_settings import settings
from tests import test_reception_shop_settings_ui as fixtures


class ShopSettingsConflictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionShopSettingsUiTests.setUpClass()

    def setUp(self):
        self.f = fixtures.ReceptionShopSettingsUiTests('test_compact_form_can_scroll_without_saving_or_losing_draft')
        self.f.setUp()

    def tearDown(self):
        self.f.tearDown()
        self.f.doCleanups()

    def test_old_draft_conflict_requires_explicit_discard(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('旧草稿')
        f.select(f.b)
        f.store.save('douyin', 'same-official-id', settings(instructions='外部更新'))
        f.select(f.a)
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '旧草稿')
        self.assertFalse(f.ui.save_settings())
        self.assertFalse(f.ui.save_button.isEnabled())
        self.assertEqual(f.store.get('douyin', 'same-official-id')['instructions'], '外部更新')
        f.ui._discard_current_draft()
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '外部更新')
        self.assertTrue(f.ui.save_button.isEnabled())

    def test_external_change_after_edit_blocks_save(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('本地草稿')
        f.store.save('douyin', 'same-official-id', settings(instructions='外部更新'))
        self.assertFalse(f.ui.save_settings())
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '本地草稿')
        self.assertEqual(f.store.get('douyin', 'same-official-id')['instructions'], '外部更新')
        self.assertFalse(f.changed)

    def test_discard_failed_read_keeps_draft_and_disables_save(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('草稿')
        with patch.object(f.store, 'get', side_effect=ReceptionShopSettingsError('read')):
            f.ui._discard_current_draft()
        self.assertEqual(f.ui._drafts[('douyin', 'same-official-id')]['instructions'], '草稿')
        self.assertFalse(f.ui.save_button.isEnabled())

    def test_read_reentry_does_not_paint_old_shop(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('A草稿')
        original = f.store.get
        invoked = False
        def get(platform, shop):
            nonlocal invoked
            if platform == 'pinduoduo' and not invoked:
                invoked = True
                f.select(f.a)
            return original(platform, shop)
        with patch.object(f.store, 'get', side_effect=get):
            f.select(f.b)
        self.assertEqual(f.ui._selected_scope, ('douyin', 'same-official-id'))
        self.assertEqual(f.ui.instructions_edit.toPlainText(), 'A草稿')

    def test_save_reentry_does_not_overwrite_new_shop_ui(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('A已提交')
        original = f.store.save
        def save(*args):
            f.select(f.b)
            f.ui.instructions_edit.setPlainText('B草稿')
            return original(*args)
        with patch.object(f.store, 'save', side_effect=save):
            self.assertTrue(f.ui.save_settings())
        self.assertEqual(f.ui.instructions_edit.toPlainText(), 'B草稿')
        self.assertEqual(f.store.get('douyin', 'same-official-id')['instructions'], 'A已提交')
        self.assertEqual(f.changed, [('douyin', 'same-official-id')])

    def test_save_reentry_same_shop_keeps_new_edits(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('提交内容')
        original = f.store.save
        def save(*args):
            f.ui.instructions_edit.setPlainText('保存期间新编辑')
            return original(*args)
        with patch.object(f.store, 'save', side_effect=save):
            self.assertTrue(f.ui.save_settings())
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '保存期间新编辑')
        self.assertEqual(f.store.get('douyin', 'same-official-id')['instructions'], '提交内容')
        self.assertTrue(f.ui._dirty(('douyin', 'same-official-id')))

    def test_platforms_with_same_shop_id_retain_distinct_drafts(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('抖音草稿')
        f.select(f.b)
        f.ui.instructions_edit.setPlainText('拼多多草稿')
        f.select(f.a)
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '抖音草稿')
        f.select(f.b)
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '拼多多草稿')

    def test_conflict_blocks_wizard_and_copy(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('草稿')
        f.store.save('douyin', 'same-official-id', settings(instructions='外部'))
        self.assertFalse(f.ui.save_settings())
        with self.assertRaises(ReceptionShopSettingsError):
            f.ui.build_setup_wizard()
        with self.assertRaises(ReceptionShopSettingsError):
            f.ui.build_basic_copy_dialog()
        self.assertFalse(f.ui.copy_preferences())

    def test_copy_preferences_blocks_external_source_change(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('原已保存内容')
        self.assertTrue(f.ui.save_settings())
        f.changed.clear()
        f.target(f.b)
        f.store.save('douyin', 'same-official-id', settings(instructions='外部新内容'))
        self.assertFalse(f.ui.copy_preferences())
        self.assertEqual(f.store.get('pinduoduo', 'same-official-id'), {})
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '原已保存内容')
        self.assertIn('外部变化', f.ui.status_label.text())
        self.assertFalse(f.changed)

    def test_copy_preferences_aborts_if_target_changes_during_read(self):
        f = self.f
        f.select(f.a)
        self.assertTrue(f.ui.save_settings())
        f.changed.clear()
        f.target(f.b)
        original = f.store.get
        def get(platform, shop):
            f.ui.target_combo.setCurrentIndex(0)
            return original(platform, shop)
        with patch.object(f.store, 'get', side_effect=get), patch.object(f.store, 'copy_preferences') as copy:
            self.assertFalse(f.ui.copy_preferences())
            copy.assert_not_called()
        self.assertFalse(f.changed)

    def test_copy_preferences_aborts_if_source_changes_during_read(self):
        f = self.f
        f.select(f.a)
        self.assertTrue(f.ui.save_settings())
        f.changed.clear()
        f.target(f.b)
        original = f.store.get
        invoked = False
        def get(platform, shop):
            nonlocal invoked
            if not invoked:
                invoked = True
                f.select(f.b)
            return original(platform, shop)
        with patch.object(f.store, 'get', side_effect=get), patch.object(f.store, 'copy_preferences') as copy:
            self.assertFalse(f.ui.copy_preferences())
            copy.assert_not_called()
        self.assertFalse(f.changed)

    def test_copy_in_flight_preserves_new_target_draft(self):
        f = self.f
        f.select(f.a)
        f.ui.instructions_edit.setPlainText('源配置')
        self.assertTrue(f.ui.save_settings())
        f.changed.clear()
        f.target(f.b)
        original = f.store.copy_preferences
        def copy(*args):
            f.select(f.b)
            f.ui.instructions_edit.setPlainText('目标新草稿')
            return original(*args)
        with patch.object(f.store, 'copy_preferences', side_effect=copy):
            self.assertTrue(f.ui.copy_preferences())
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '目标新草稿')
        self.assertTrue(f.ui._dirty(('pinduoduo', 'same-official-id')))
        self.assertEqual(f.store.get('pinduoduo', 'same-official-id')['instructions'], '源配置')
        self.assertEqual(f.changed, [('pinduoduo', 'same-official-id')])


if __name__ == '__main__':
    unittest.main()
