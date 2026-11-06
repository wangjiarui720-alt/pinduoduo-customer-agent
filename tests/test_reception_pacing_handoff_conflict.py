"""Global policy conflicts are checked before either group is written."""
import copy
import unittest
from core.auto_reply_policy import AutoReplyPolicyError
from core.reception_reply_timing import ReceptionReplyTimingError
from tests import test_reception_pacing_store_drafts as fixture
import ui.reception_pacing_ui as pacing


class HandoffConflictTests(fixture.PacingDraftTests):
    def test_shop_only_edit_does_not_overwrite_changed_global_policy(self):
        self.page.first_delay.setValue(3)
        pacing.load_handoff_policy.return_value = {'risk_handoff': False, 'risk_words': ['外部风险']}
        self.assertFalse(self.page.save())
        self.assertEqual(self.page.first_delay.value(), 3)
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_external_global_change_blocks_both_writes_and_keeps_drafts(self):
        self.page.risk_words.setPlainText('本地风险草稿')
        self.page.fallback_text.setPlainText('本地店铺草稿')
        pacing.load_handoff_policy.return_value = {'risk_handoff': False, 'risk_words': ['外部风险']}
        self.assertFalse(self.page.save())
        self.assertEqual(self.page.risk_words.toPlainText(), '本地风险草稿')
        self.assertEqual(self.page.fallback_text.toPlainText(), '本地店铺草稿')
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertIn('外部变化', self.page.status.text())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()
        self.page.shop_combo.setCurrentIndex(1)
        self.assertFalse(self.page.save_button.isEnabled())
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), '本地店铺草稿')
        self.page.reload_button.click()
        self.assertEqual(self.page.risk_words.toPlainText(), '外部风险')
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 已保存')
        self.assertTrue(self.page.save_button.isEnabled())

    def test_read_failure_preserves_global_and_shop_edits(self):
        self.page.risk_check.setChecked(False)
        self.page.risk_words.setPlainText('风险草稿')
        self.page.fallback_text.setPlainText('店铺草稿')
        pacing.load_handoff_policy.side_effect = AutoReplyPolicyError('unavailable')
        self.assertFalse(self.page.save())
        self.assertFalse(self.page.risk_check.isChecked())
        self.assertEqual(self.page.risk_words.toPlainText(), '风险草稿')
        self.assertFalse(self.page.save_button.isEnabled())
        self.page.reload_button.click()
        self.assertFalse(self.page.risk_check.isChecked())
        self.assertEqual(self.page.risk_words.toPlainText(), '风险草稿')
        self.assertEqual(self.page.fallback_text.toPlainText(), '店铺草稿')
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_global_preflight_switch_never_saves_either_group(self):
        self.page.fallback_text.setPlainText('店铺草稿')
        def read(**_):
            self.page.shop_combo.setCurrentIndex(1)
            return {'risk_handoff': True, 'risk_words': []}
        pacing.load_handoff_policy.side_effect = read
        self.assertFalse(self.page.save())
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), '店铺草稿')

    def test_partial_save_updates_baseline_for_retry(self):
        self.page.risk_words.setPlainText('新风险词')
        self.page.fallback_text.setPlainText('店铺草稿')
        def save_policy(**kwargs):
            result = {'risk_handoff': kwargs['risk_handoff'], 'risk_words': kwargs['risk_words']}
            pacing.load_handoff_policy.return_value = copy.deepcopy(result)
            return result
        self.global_save.side_effect = save_policy
        self.store.save.side_effect = ReceptionReplyTimingError('启用未答超时兜底时必须填写兜底回复')
        self.assertFalse(self.page.save())
        self.store.save.side_effect = None
        self.assertTrue(self.page.save())
        self.assertEqual(self.global_save.call_count, 2)
        self.assertEqual(self.store.save.call_count, 2)

    def test_edit_during_global_save_does_not_claim_new_value_saved(self):
        self.page.risk_words.setPlainText('提交值')
        def save_policy(**_):
            self.page.risk_words.setPlainText('提交期间新草稿')
            return {'risk_handoff': True, 'risk_words': ['提交值']}
        self.global_save.side_effect = save_policy
        self.assertFalse(self.page.save())
        self.assertEqual(self.page.risk_words.toPlainText(), '提交期间新草稿')
        self.assertIn('新修改尚未保存', self.page.status.text())
        self.store.save.assert_not_called()


if __name__ == '__main__':
    unittest.main()
