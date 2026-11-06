"""Isolated UI checks for uncertain two-stage configuration writes."""
import copy
import subprocess
import sys
from unittest.mock import patch

from PyQt6.QtWidgets import QMessageBox
from core.auto_reply_policy import AutoReplyPolicyError
from core.reception_reply_timing import ReceptionReplyTimingError, DEFAULT_TIMING
from tests.test_reception_pacing_store_drafts import PacingDraftTests


class UncertainWriteTests(PacingDraftTests):
    def test_timing_unknown_blocks_retry_and_is_scoped_per_shop(self):
        def uncertain(platform, shop, payload):
            self.values[(platform, shop)] = copy.deepcopy(payload)
            raise ReceptionReplyTimingError('回复节奏配置保存失败，未确认已写入')
        self.store.save.side_effect = uncertain
        self.assertFalse(self.page.save())
        self.assertIn('高风险设置已保存', self.page.status.text())
        self.assertIn('待核验', self.page.status.text())
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertFalse(self.page.save())
        self.assertEqual(self.global_save.call_count, 1)
        self.assertEqual(self.store.save.call_count, 1)
        self.page.shop_combo.setCurrentIndex(1)
        self.assertTrue(self.page.save_button.isEnabled())
        self.page.shop_combo.setCurrentIndex(0)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 已保存')
        self.assertIn(self.a, self.page._timing_drafts)
        self.assertFalse(self.page.save_button.isEnabled())

    def test_global_unknown_blocks_timing_and_ordinary_reload(self):
        self.page.risk_words.setPlainText('待保留')
        self.global_save.side_effect = AutoReplyPolicyError('高风险设置未确认写入')
        self.assertFalse(self.page.save())
        self.page.load_settings()
        self.assertEqual(self.page.risk_words.toPlainText(), '待保留')
        self.page.shop_combo.setCurrentIndex(1)
        self.assertFalse(self.page.save())
        self.assertEqual(self.global_save.call_count, 1)
        self.store.save.assert_not_called()
        self.assertFalse(self.page.save_button.isEnabled())

    def test_confirmation_cancel_keeps_draft_and_default_read_is_not_confirmation(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.store.save.side_effect = ReceptionReplyTimingError('未确认写入')
        self.assertFalse(self.page.save())
        self.store.get.side_effect = lambda *args: dict(DEFAULT_TIMING)
        self.page.load_timing()
        self.assertIn(self.a, self.page._timing_unverified)
        with patch('ui.reception_pacing_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Cancel) as question:
            self.page._discard_and_reload()
        self.assertIn('不能证明文件可读', question.call_args.args[2])
        self.assertIn(self.a, self.page._timing_unverified)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')

    def test_confirmation_reentry_does_not_release_or_discard_draft(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.store.save.side_effect = ReceptionReplyTimingError('未确认写入')
        self.assertFalse(self.page.save())
        def change_shop(*args):
            self.page.shop_combo.setCurrentIndex(1)
            self.page.shop_combo.setCurrentIndex(0)
            return QMessageBox.StandardButton.Yes
        with patch('ui.reception_pacing_ui.QMessageBox.question', side_effect=change_shop):
            self.page._discard_and_reload()
        self.assertIn(self.a, self.page._timing_unverified)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 草稿')

    def test_explicit_confirmation_clears_only_current_shop_after_reload(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.store.save.side_effect = ReceptionReplyTimingError('未确认写入')
        self.assertFalse(self.page.save())
        self.page._timing_unverified.add(self.b)
        with patch('ui.reception_pacing_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.page._discard_and_reload()
        self.assertNotIn(self.a, self.page._timing_unverified)
        self.assertIn(self.b, self.page._timing_unverified)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'A 已保存')
        self.assertTrue(self.page.save_button.isEnabled())

    def test_reentrant_save_does_not_repeat_writes(self):
        def nested(**kwargs):
            self.assertFalse(self.page.save())
            return {'risk_handoff': True, 'risk_words': []}
        self.global_save.side_effect = nested
        self.assertTrue(self.page.save())
        self.assertEqual(self.global_save.call_count, 1)
        self.assertEqual(self.store.save.call_count, 1)

    def test_unexpected_store_error_is_unknown(self):
        self.store.save.side_effect = RuntimeError('unknown')
        self.assertFalse(self.page.save())
        self.assertFalse(self.page.save())
        self.assertEqual(self.store.save.call_count, 1)
        self.assertIn(self.a, self.page._timing_unverified)

    def test_unrecognized_typed_error_is_unknown(self):
        self.global_save.side_effect = AutoReplyPolicyError('unexpected internal error')
        self.assertFalse(self.page.save())
        self.assertFalse(self.page.save())
        self.assertEqual(self.global_save.call_count, 1)
        self.store.save.assert_not_called()
        self.assertTrue(self.page._handoff_unverified)

    def test_unrecognized_typed_timing_error_is_unknown(self):
        self.store.save.side_effect = ReceptionReplyTimingError('unexpected internal error')
        self.assertFalse(self.page.save())
        self.assertFalse(self.page.save())
        self.assertEqual(self.global_save.call_count, 1)
        self.assertEqual(self.store.save.call_count, 1)
        self.assertIn(self.a, self.page._timing_unverified)

    def test_confirmed_reload_keeps_lock_if_timing_read_changes_editor(self):
        self.page.fallback_text.setPlainText('A 草稿')
        self.store.save.side_effect = ReceptionReplyTimingError('未确认写入')
        self.assertFalse(self.page.save())
        def read(platform, shop):
            self.page.fallback_text.setPlainText('读期间的新草稿')
            return copy.deepcopy(self.values[(platform, shop)])
        self.store.get.side_effect = read
        with patch('ui.reception_pacing_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.page._discard_and_reload()
        self.assertIn(self.a, self.page._timing_unverified)
        self.assertEqual(self.page.fallback_text.toPlainText(), '读期间的新草稿')

    def test_page_destroyed_during_writes_does_not_crash(self):
        script = r'''
import sys
from PyQt6 import sip
from tests.test_reception_pacing_store_drafts import PacingDraftTests
from core.auto_reply_policy import AutoReplyPolicyError
from core.reception_reply_timing import ReceptionReplyTimingError
PacingDraftTests.setUpClass()
for stage in ('global', 'timing'):
    for result in ('success', 'known_error', 'unknown'):
        fx = PacingDraftTests('runTest')
        fx.setUp()
        def callback(*args, **kwargs):
            sip.delete(fx.page)
            if result == 'known_error':
                raise AutoReplyPolicyError('bad data') if stage == 'global' else ReceptionReplyTimingError('bad data')
            if result == 'unknown':
                raise AutoReplyPolicyError('未确认') if stage == 'global' else ReceptionReplyTimingError('未确认')
            return {'risk_handoff': True, 'risk_words': []} if stage == 'global' else {}
        if stage == 'global': fx.global_save.side_effect = callback
        else: fx.store.save.side_effect = callback
        assert fx.page.save() is False
        assert fx.global_save.call_count == 1
        assert fx.store.save.call_count == (0 if stage == 'global' else 1)
        fx.infobar_patch.stop(); fx.global_patch.stop(); fx.load_patch.stop()
'''
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))

    def test_page_destroyed_during_reload_does_not_crash(self):
        script = r'''
from PyQt6 import sip
from PyQt6.QtWidgets import QMessageBox
from unittest.mock import patch
from tests.test_reception_pacing_store_drafts import PacingDraftTests
from core.auto_reply_policy import AutoReplyPolicyError
from core.reception_reply_timing import ReceptionReplyTimingError
PacingDraftTests.setUpClass()
for stage in ('global', 'timing'):
    for result in ('success', 'error'):
        fx = PacingDraftTests('runTest'); fx.setUp()
        fx.page._timing_unverified.add(fx.a)
        def callback(*args, **kwargs):
            sip.delete(fx.page)
            if result == 'error':
                raise AutoReplyPolicyError('read failed') if stage == 'global' else ReceptionReplyTimingError('read failed')
            return {'risk_handoff': True, 'risk_words': []} if stage == 'global' else fx.values[fx.a]
        if stage == 'global':
            fx.load_patch.stop()
            fx.load_patch = patch('ui.reception_pacing_ui.load_handoff_policy', side_effect=callback)
            fx.load_patch.start()
        else: fx.store.get.side_effect = callback
        with patch('ui.reception_pacing_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            fx.page._discard_and_reload()
        fx.infobar_patch.stop(); fx.global_patch.stop(); fx.load_patch.stop()
'''
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
