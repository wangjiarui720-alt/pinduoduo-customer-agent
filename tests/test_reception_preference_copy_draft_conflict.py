"""Preference copying must not silently rebase an in-flight target draft."""
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QMessageBox

from tests.test_reception_shop_settings import settings
from tests import test_reception_shop_settings_ui as fixture


class PreferenceCopyDraftConflictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopSettingsUiTests.setUpClass()

    def setUp(self):
        self.f = fixture.ReceptionShopSettingsUiTests('test_basic_copy_preserves_other_shop_data_and_emits_only_target_scope')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)
        self.target_scope = ('pinduoduo', 'same-official-id')
        self.f.store.save('douyin', 'same-official-id', settings(instructions='源偏好'))
        self.f.store.save(*self.target_scope, settings(instructions='目标旧偏好'))
        self.f.select(self.f.a)
        self.f.target(self.f.b)

    def test_inflight_draft_after_switch_requires_review_before_save(self):
        f = self.f
        original = f.store.copy_preferences
        def copy(*args):
            f.select(f.b)
            f.ui.knowledge_edit.setPlainText('新店铺事实草稿')
            f.select(f.a)
            return original(*args)
        with patch.object(f.store, 'copy_preferences', side_effect=copy):
            self.assertTrue(f.ui.copy_preferences())
        self.assertEqual(f.store.get(*self.target_scope)['instructions'], '源偏好')
        self.assertIn(self.target_scope, f.ui._conflicts)
        f.select(f.b)
        self.assertEqual(f.ui.knowledge_edit.toPlainText(), '新店铺事实草稿')
        self.assertFalse(f.ui.save_button.isEnabled())
        self.assertFalse(f.ui.save_settings())
        self.assertEqual(f.store.get(*self.target_scope)['instructions'], '源偏好')
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes) as confirm:
            f.ui.discard_button.click()
        confirm.assert_called_once()
        self.assertTrue(f.ui.save_button.isEnabled())
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '源偏好')
        self.assertNotIn(self.target_scope, f.ui._conflicts)

    def test_current_target_is_disabled_and_draft_preserved(self):
        f = self.f
        original = f.store.copy_preferences
        def copy(*args):
            f.select(f.b)
            f.ui.knowledge_edit.setPlainText('正在编辑')
            return original(*args)
        with patch.object(f.store, 'copy_preferences', side_effect=copy):
            self.assertTrue(f.ui.copy_preferences())
        self.assertEqual(f.ui.knowledge_edit.toPlainText(), '正在编辑')
        self.assertFalse(f.ui.save_button.isEnabled())
        self.assertIn('新草稿已保留', f.ui.status_label.text())

    def test_clean_target_receives_copy(self):
        f = self.f
        notifications = []
        f.ui.changed.connect(lambda platform, shop_id: notifications.append(
            (platform, shop_id, f.ui.status_label.text())))
        self.assertTrue(f.ui.copy_preferences())
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0][:2], self.target_scope)
        self.assertIn('请求暂停目标店接待', notifications[0][2])
        self.assertIn('核对各店接待状态', notifications[0][2])
        self.assertNotIn('开关保持不变', notifications[0][2])
        self.assertEqual(f.ui._saved[self.target_scope], f.store.get(*self.target_scope))
        self.assertNotIn(self.target_scope, f.ui._conflicts)
        f.select(f.b)
        self.assertTrue(f.ui.save_button.isEnabled())
        self.assertEqual(f.ui.instructions_edit.toPlainText(), '源偏好')

    def test_failed_copy_does_not_remove_target_draft(self):
        f = self.f
        def fail(*args):
            f.select(f.b)
            f.ui.knowledge_edit.setPlainText('复制失败时的草稿')
            f.select(f.a)
            raise RuntimeError('synthetic')
        with patch.object(f.store, 'copy_preferences', side_effect=fail):
            self.assertFalse(f.ui.copy_preferences())
        self.assertEqual(f.ui._drafts[self.target_scope]['knowledge_context'], '复制失败时的草稿')
        self.assertEqual(f.store.get(*self.target_scope)['instructions'], '目标旧偏好')


if __name__ == '__main__':
    unittest.main()
