"""Per-store pacing drafts with mock stores; no real configuration."""
import copy
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication
from core.auto_reply_policy import AutoReplyPolicyError
from core.reception_reply_timing import DEFAULT_TIMING, ReceptionReplyTimingError
from ui.reception_pacing_ui import ReceptionPacingUI


class PacingDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.a = ('douyin', 'same-id')
        self.b = ('pinduoduo', 'same-id')
        self.values = {self.a: dict(DEFAULT_TIMING, fallback_text='A 已保存'),
                       self.b: dict(DEFAULT_TIMING, fallback_text='B 已保存')}
        self.store = Mock()
        self.store.get.side_effect = lambda platform, shop: copy.deepcopy(self.values[(platform, shop)])
        def write(platform, shop, payload):
            saved = copy.deepcopy(payload)
            saved['fallback_text'] = saved['fallback_text'].strip()
            self.values[(platform, shop)] = saved
            return copy.deepcopy(saved)
        self.store.save.side_effect = write
        self.load_patch = patch('ui.reception_pacing_ui.load_handoff_policy',
                                return_value={'risk_handoff': True, 'risk_words': []})
        self.global_patch = patch('ui.reception_pacing_ui.save_handoff_policy')
        self.load_patch.start()
        self.global_save = self.global_patch.start()
        self.page = ReceptionPacingUI(timing_store=self.store, shop_lister=lambda: [
            {'platform': self.a[0], 'shop_id': self.a[1], 'display_name': 'A'},
            {'platform': self.b[0], 'shop_id': self.b[1], 'display_name': 'B'},
        ])

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.global_patch.stop()
        self.load_patch.stop()

    def test_switching_preserves_separate_drafts_and_global_text_without_writes(self):
        self.page.fallback_text.setPlainText('  A 草稿  ')
        self.page.first_delay.setValue(2)
        self.page.risk_words.setPlainText('全局草稿')
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 已保存')
        self.page.fallback_text.setPlainText('  B 草稿  ')
        self.page.first_delay.setValue(4)
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page._current_shop(), self.a)
        self.assertEqual(self.page.fallback_text.toPlainText(), '  A 草稿  ')
        self.assertEqual(self.page.first_delay.value(), 2)
        self.assertEqual(self.page.risk_words.toPlainText(), '全局草稿')
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page._current_shop(), self.b)
        self.assertEqual(self.page.fallback_text.toPlainText(), '  B 草稿  ')
        self.assertEqual(self.page.first_delay.value(), 4)
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_external_change_blocks_overwrite_until_explicit_reload(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.page.shop_combo.setCurrentIndex(1)
        self.page.fallback_text.setPlainText('B 草稿')
        self.values[self.a]['fallback_text'] = '外部新值'
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.assertIn('外部变化', self.page.status.text())
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertIn("重新读取", self.page.save_button.accessibleDescription())
        self.assertFalse(self.page.save())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()
        self.page.reload_button.click()
        self.assertEqual(self.page.fallback_text.toPlainText(), '外部新值')
        self.assertTrue(self.page.save_button.isEnabled())
        self.assertIn("当前店铺的回复节奏", self.page.save_button.accessibleDescription())
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 草稿')

    def test_external_change_before_save_is_detected_without_writes(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.values[self.a]['first_reply_delay_seconds'] = 4
        self.assertFalse(self.page.save())
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.assertFalse(self.page.save_button.isEnabled())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_global_and_shop_save_failures_retain_draft_and_partial_semantics(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.global_save.side_effect = AutoReplyPolicyError('风险词最多200个，每个不超过50字')
        self.assertFalse(self.page.save())
        self.store.save.assert_not_called()
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.global_save.side_effect = None
        self.global_save.reset_mock()
        self.store.save.side_effect = ReceptionReplyTimingError('启用未答超时兜底时必须填写兜底回复')
        self.assertFalse(self.page.save())
        self.global_save.assert_called_once()
        self.store.save.assert_called_once()
        self.assertIn('必须填写兜底回复', self.page.status.text())
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.page.shop_combo.setCurrentIndex(1)
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.assertEqual(self.global_save.call_count, 1)
        self.assertEqual(self.store.save.call_count, 1)

    def test_failed_store_switch_then_return_preserves_other_shop_draft(self):
        self.page.fallback_text.setPlainText('A 草稿')
        def read(platform, shop):
            if (platform, shop) == self.b:
                raise ReceptionReplyTimingError('B unavailable')
            return copy.deepcopy(self.values[(platform, shop)])
        self.store.get.side_effect = read
        self.page.shop_combo.setCurrentIndex(1)
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertIn('读取失败', self.page.status.text())
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.assertTrue(self.page.save_button.isEnabled())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_reverting_draft_to_loaded_baseline_drops_only_that_draft(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.page.shop_combo.setCurrentIndex(1)
        self.page.fallback_text.setPlainText('B 草稿')
        self.page.shop_combo.setCurrentIndex(0)
        self.page.fallback_text.setPlainText('A 已保存')
        self.page.shop_combo.setCurrentIndex(1)
        self.assertNotIn(self.a, self.page._timing_drafts)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 草稿')
        self.values[self.a]['fallback_text'] = '外部新值'
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), '外部新值')
        self.assertTrue(self.page.save_button.isEnabled())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_save_clears_only_saved_scope_and_ignores_normalized_whitespace(self):
        self.page.fallback_text.setPlainText('  A 已保存  ')
        self.page.shop_combo.setCurrentIndex(1)
        self.page.fallback_text.setPlainText('B 草稿')
        self.page.shop_combo.setCurrentIndex(0)
        self.assertTrue(self.page.save())
        self.assertNotIn(self.a, self.page._timing_drafts)
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 草稿')
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 已保存')
        self.assertTrue(self.page.save_button.isEnabled())

    def test_failed_explicit_reload_preserves_draft(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.page.risk_words.setPlainText('全局草稿')
        self.page.risk_check.setChecked(False)
        self.store.get.side_effect = ReceptionReplyTimingError('unavailable')
        self.page._discard_and_reload()
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.assertEqual(self.page.risk_words.toPlainText(), '全局草稿')
        self.assertFalse(self.page.risk_check.isChecked())
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertIn('全局高风险设置和本店草稿已保留', self.page.status.text())
        self.assertEqual(self.page._timing_drafts[self.a]['fallback_text'], 'A 草稿')

    def test_failed_shop_reload_does_not_overwrite_newer_global_draft(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.page.risk_words.setPlainText('旧全局草稿')
        self.page._timing_conflict = True
        self.page._update_save_availability()

        def read(*_):
            self.page.risk_words.setPlainText('读取期间的新全局草稿')
            raise ReceptionReplyTimingError('unavailable')

        self.store.get.side_effect = read
        self.page._discard_and_reload()
        self.assertEqual(self.page.risk_words.toPlainText(), '读取期间的新全局草稿')
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.assertFalse(self.page.save_button.isEnabled())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_global_reload_does_not_discard_draft_after_shop_changes(self):
        self.page.shop_combo.setCurrentIndex(1)
        self.page.fallback_text.setPlainText('B 草稿')
        self.page.shop_combo.setCurrentIndex(0)
        self.page.risk_words.setPlainText('全局草稿')

        def read(**_):
            self.page.shop_combo.setCurrentIndex(1)
            return {'risk_handoff': True, 'risk_words': ['磁盘风险词']}

        with patch('ui.reception_pacing_ui.load_handoff_policy', side_effect=read):
            self.page._discard_and_reload()
        self.assertEqual(self.page._current_shop(), self.b)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 草稿')
        self.assertEqual(self.page.risk_words.toPlainText(), '全局草稿')
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_reentrant_shop_change_discards_stale_read_result(self):
        self.page.fallback_text.setPlainText('A 草稿')
        fired = False
        def read(platform, shop):
            nonlocal fired
            if (platform, shop) == self.b and not fired:
                fired = True
                self.page.shop_combo.setCurrentIndex(0)
            return copy.deepcopy(self.values[(platform, shop)])
        self.store.get.side_effect = read
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page._current_shop(), self.a)
        self.assertEqual(self.page._loaded_scope, self.a)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_reentrant_switch_in_save_preflight_never_writes_new_shop(self):
        self.page.fallback_text.setPlainText('A 草稿')
        fired = False
        def read(platform, shop):
            nonlocal fired
            if (platform, shop) == self.a and not fired:
                fired = True
                self.page.shop_combo.setCurrentIndex(1)
            return copy.deepcopy(self.values[(platform, shop)])
        self.store.get.side_effect = read
        self.assertFalse(self.page.save())
        self.assertEqual(self.page._current_shop(), self.b)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 已保存')
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')

    def test_reentrant_switch_after_global_save_is_reported_as_partial(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.global_save.side_effect = lambda **_: self.page.shop_combo.setCurrentIndex(1)
        self.assertFalse(self.page.save())
        self.global_save.assert_called_once()
        self.store.save.assert_not_called()
        self.assertIn('高风险识别设置已保存', self.page.status.text())
        self.assertIn('节奏设置未改动', self.page.status.text())
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')

    def test_switch_during_successful_shop_save_reports_origin_and_clears_only_saved_draft(self):
        self.page.fallback_text.setPlainText('A 草稿')
        def write(platform, shop, payload):
            self.page.shop_combo.setCurrentIndex(1)
            self.values[(platform, shop)] = copy.deepcopy(payload)
            return copy.deepcopy(payload)
        self.store.save.side_effect = write
        self.assertTrue(self.page.save())
        self.assertEqual(self.page._current_shop(), self.b)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 已保存')
        self.assertIn('A', self.page.status.text())
        self.assertIn('当前店铺未改动', self.page.status.text())
        self.assertEqual(self.values[self.a]['fallback_text'], 'A 草稿')
        self.assertNotIn(self.a, self.page._timing_drafts)
        self.store.save.assert_called_once()
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')
        self.assertTrue(self.page.save_button.isEnabled())

    def test_new_origin_edit_during_shop_save_remains_unsaved(self):
        self.page.fallback_text.setPlainText('A 首次提交')
        def write(platform, shop, payload):
            self.page.shop_combo.setCurrentIndex(1)
            self.page.shop_combo.setCurrentIndex(0)
            self.page.fallback_text.setPlainText('A 新草稿')
            self.values[(platform, shop)] = copy.deepcopy(payload)
            return copy.deepcopy(payload)
        self.store.save.side_effect = write
        self.assertTrue(self.page.save())
        self.assertEqual(self.values[self.a]['fallback_text'], 'A 首次提交')
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 新草稿')
        self.assertEqual(self.page._timing_drafts[self.a]['fallback_text'], 'A 新草稿')
        self.assertIn('新修改尚未保存', self.page.status.text())
        self.page.shop_combo.setCurrentIndex(1)
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 新草稿')
        self.assertTrue(self.page.save_button.isEnabled())

    def test_switch_during_failed_shop_save_reports_partial_for_origin(self):
        self.page.fallback_text.setPlainText('A 草稿')
        def fail(_platform, _shop, _payload):
            self.page.shop_combo.setCurrentIndex(1)
            raise ReceptionReplyTimingError('shop failure')
        self.store.save.side_effect = fail
        self.assertFalse(self.page.save())
        self.assertEqual(self.page._current_shop(), self.b)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 已保存')
        self.assertIn('A', self.page.status.text())
        self.assertIn('未确认', self.page.status.text())
        self.assertEqual(self.page._timing_drafts[self.a]['fallback_text'], 'A 草稿')
        self.global_save.assert_called_once()
        self.store.save.assert_called_once()


if __name__ == '__main__':
    unittest.main()
