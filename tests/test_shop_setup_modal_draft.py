"""Ordinary shop setup drafts remain scoped to their verified shop."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog, QMessageBox

from tests import test_reception_shop_settings_ui as settings_fixture
from tests.test_reception_shop_settings import settings


class ModalSetupDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        settings_fixture.ReceptionShopSettingsUiTests.setUpClass()
        cls.app = settings_fixture.ReceptionShopSettingsUiTests.app

    def setUp(self):
        self.fixture = settings_fixture.ReceptionShopSettingsUiTests('runTest')
        self.fixture.setUp()
        self.ui = self.fixture.ui
        self.fixture.select(self.fixture.a)
        self.ui.show()
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()
        self.fixture.doCleanups()
        self.app.processEvents()

    def open_with(self, action):
        def invoke():
            entry = self.ui._modal_wizard_drafts[self.ui._selected_scope]
            try:
                action(entry['dialog'])
            except BaseException as exc:
                self.error = exc
                entry['dialog'].reject()
        self.error = None
        QTimer.singleShot(20, invoke)
        self.assertTrue(self.ui.open_setup_wizard())
        if self.error is not None:
            raise self.error

    def test_later_reopens_raw_unvalidated_value_step_and_selection(self):
        def write_and_defer(dialog):
            dialog.set_step(4)
            dialog.controls['compensation'].setCurrentIndex(1)
            editor = dialog.controls['compensation_limit']
            editor.setText(' 12.. ')
            editor.setFocus()
            self.app.processEvents()
            editor.setSelection(1, 3)
            dialog.cancel_button.setFocus()
            self.app.processEvents()
            dialog.cancel_button.click()
        self.open_with(write_and_defer)
        self.assertFalse(self.fixture.path.exists())
        first = self.ui._modal_wizard_drafts[self.ui._selected_scope]['dialog']

        def inspect(dialog):
            self.assertIs(dialog, first)
            self.assertEqual(dialog.pages.currentIndex(), 4)
            editor = dialog.controls['compensation_limit']
            self.assertEqual(editor.text(), ' 12.. ')
            self.assertEqual(editor.selectedText(), '12.')
            dialog.reject()
        self.open_with(inspect)
        self.assertFalse(self.fixture.path.exists())
        self.fixture.host.auto_controller.set_enabled.assert_not_called()

    def test_escape_and_close_preserve_and_separate_shops(self):
        self.open_with(lambda d: (d.controls['origins'].setPlainText('原店仓库'),
                                  QTest.keyClick(d, Qt.Key.Key_Escape)))
        self.fixture.select(self.fixture.b)
        def other(dialog):
            self.assertEqual(dialog.controls['origins'].toPlainText(), '')
            dialog.controls['origins'].setPlainText('另一店仓库')
            dialog.close()
        self.open_with(other)
        self.fixture.select(self.fixture.a)
        self.open_with(lambda d: (self.assertEqual(d.controls['origins'].toPlainText(), '原店仓库'), d.reject()))
        self.fixture.select(self.fixture.b)
        self.open_with(lambda d: (self.assertEqual(d.controls['origins'].toPlainText(), '另一店仓库'), d.reject()))
        self.assertFalse(self.fixture.path.exists())

    def test_external_change_is_not_overwritten_and_draft_is_recoverable(self):
        self.open_with(lambda d: (d.controls['origins'].setPlainText('未保存仓库'), d.reject()))
        self.fixture.store.save('douyin', 'same-official-id', settings(instructions='外部修改'))
        before = self.fixture.path.read_bytes()
        def inspect(dialog):
            self.assertEqual(dialog.controls['origins'].toPlainText(), '未保存仓库')
            dialog.set_step(5)
            self.assertFalse(dialog.save())
            self.assertIn('外部变化', dialog.status.text())
            dialog.reject()
        self.open_with(inspect)
        self.assertEqual(self.fixture.path.read_bytes(), before)
        self.assertIn(self.ui._selected_scope, self.ui._modal_wizard_drafts)

    def test_account_change_blocks_save_and_requires_explicit_discard(self):
        self.open_with(lambda d: (d.controls['origins'].setPlainText('旧账号草稿'), d.reject()))
        original = self.ui._verified_sessions
        def changed():
            return [{**s, 'user_id': 'replacement'} if s['session_id'] == self.fixture.a['session_id'] else s
                    for s in original()]
        with patch.object(self.ui, '_verified_sessions', side_effect=changed):
            def inspect(dialog):
                self.assertIn('身份或配置已变化', dialog.status.text())
                self.assertEqual(dialog.controls['origins'].toPlainText(), '旧账号草稿')
                dialog.set_step(5)
                self.assertIn('身份或配置已变化', dialog.draft_guard_note.text())
                self.assertFalse(dialog.save_button.isEnabled())
                self.assertFalse(dialog.save())
                dialog.reject()
            self.open_with(inspect)
            with patch('ui.reception_shop_settings.QMessageBox.question',
                       return_value=QMessageBox.StandardButton.Cancel) as question:
                self.ui._discard_modal_wizard_draft()
                self.assertIn('当前账号与草稿来源不同', question.call_args.args[2])
        self.assertIn(self.ui._selected_scope, self.ui._modal_wizard_drafts)
        self.assertFalse(self.fixture.path.exists())
        with patch.object(self.ui, '_verified_sessions', side_effect=changed), \
             patch('ui.reception_shop_settings.QMessageBox.question',
                   return_value=QMessageBox.StandardButton.Yes) as question:
            self.ui._discard_modal_wizard_draft()
            self.assertIn('当前账号与草稿来源不同', question.call_args.args[2])
        self.assertNotIn(self.ui._selected_scope, self.ui._modal_wizard_drafts)
        self.assertFalse(self.fixture.path.exists())

    def test_account_change_during_reopen_update_disables_save(self):
        self.open_with(lambda d: (d.controls['origins'].setPlainText('原账号草稿'), d.reject()))
        original_sessions = self.ui._verified_sessions
        original_update = self.ui._update_enabled
        changed = False
        def sessions():
            return [{**s, 'user_id': 'new-account'} if changed and s['session_id'] == self.fixture.a['session_id'] else s
                    for s in original_sessions()]
        def update():
            nonlocal changed
            original_update()
            changed = True
        def inspect(dialog):
            dialog.set_step(5)
            self.assertFalse(dialog.save_button.isEnabled())
            self.assertIn('身份或配置已变化', dialog.draft_guard_note.text())
            self.assertFalse(dialog.save())
            dialog.reject()
        with patch.object(self.ui, '_verified_sessions', side_effect=sessions), \
             patch.object(self.ui, '_update_enabled', side_effect=update):
            self.open_with(inspect)
        self.assertFalse(self.fixture.path.exists())

    def test_discard_requires_confirmation_and_rechecks_scope(self):
        self.open_with(lambda d: (d.controls['origins'].setPlainText('待保留'), d.reject()))
        with patch('ui.reception_shop_settings.QMessageBox.question', return_value=QMessageBox.StandardButton.Cancel):
            self.ui._discard_modal_wizard_draft()
        self.assertIn(self.ui._selected_scope, self.ui._modal_wizard_drafts)
        with patch('ui.reception_shop_settings.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.ui._discard_modal_wizard_draft()
        self.assertNotIn(self.ui._selected_scope, self.ui._modal_wizard_drafts)
        self.assertFalse(self.fixture.path.exists())

    def test_account_rebind_during_discard_confirmation_preserves_draft(self):
        self.open_with(lambda d: (d.controls['origins'].setPlainText('仍需保留'), d.reject()))
        scope = self.ui._selected_scope
        original = self.ui._verified_sessions
        changed = False
        def sessions():
            return [{**s, 'user_id': 'new-account'} if changed and s['session_id'] == self.fixture.a['session_id'] else s
                    for s in original()]
        def confirm(*_args):
            nonlocal changed
            changed = True
            return QMessageBox.StandardButton.Yes
        with patch.object(self.ui, '_verified_sessions', side_effect=sessions), \
             patch('ui.reception_shop_settings.QMessageBox.question', side_effect=confirm):
            self.ui._discard_modal_wizard_draft()
        self.assertIn(scope, self.ui._modal_wizard_drafts)
        self.assertIn('草稿仍保留', self.ui.status_label.text())
        self.assertFalse(self.fixture.path.exists())

    def test_successful_save_removes_only_saved_draft(self):
        def save(dialog):
            dialog.controls['origins'].setPlainText('深圳仓')
            dialog.set_step(5)
            self.assertTrue(dialog.save())
        self.open_with(save)
        self.assertNotIn(self.ui._selected_scope, self.ui._modal_wizard_drafts)
        self.assertEqual(self.fixture.store.get('douyin', 'same-official-id')['service_profile']['origins'], ['深圳仓'])

    def test_edits_during_save_are_not_discarded(self):
        def save_and_edit(dialog):
            dialog.controls['origins'].setPlainText('提交的仓库')
            dialog.set_step(5)
            original = dialog.save_callback
            def reentrant(profile, style):
                result = original(profile, style)
                dialog.controls['shipping_time'].setCurrentText('后来尚未保存的时间')
                return result
            dialog.save_callback = reentrant
            self.assertFalse(dialog.save())
            self.assertIn('之后的新修改仍未保存', dialog.status.text())
            dialog.reject()
        self.open_with(save_and_edit)
        saved = self.fixture.store.get('douyin', 'same-official-id')
        self.assertEqual(saved['service_profile']['origins'], ['提交的仓库'])
        self.assertNotEqual(saved['service_profile']['shipping_time'], '后来尚未保存的时间')
        self.open_with(lambda d: (self.assertEqual(d.controls['shipping_time'].currentText(), '后来尚未保存的时间'),
                                  d.reject()))

    def test_nested_open_is_refused_and_exec_exception_retains_draft(self):
        def nested(dialog):
            dialog.controls['origins'].setPlainText('保留草稿')
            self.assertFalse(self.ui.open_setup_wizard())
            dialog.reject()
        self.open_with(nested)
        entry = self.ui._modal_wizard_drafts[self.ui._selected_scope]
        with patch.object(entry['dialog'], 'exec', side_effect=RuntimeError('test')):
            self.assertFalse(self.ui.open_setup_wizard())
        self.assertIs(self.ui._modal_wizard_drafts[self.ui._selected_scope], entry)
        self.assertIsNone(self.ui._modal_wizard_active)


if __name__ == '__main__':
    unittest.main()
