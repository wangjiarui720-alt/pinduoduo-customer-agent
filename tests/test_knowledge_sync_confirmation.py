"""Isolated confirmation identity tests; never starts a platform worker."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
import subprocess
import sys
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QDialog
from qfluentwidgets import PushButton

from tests import test_knowledge_product_filter as fixture
from ui.Knowledge_ui import KnowledgeUI


class SyncConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.KnowledgeProductFilterTests.setUpClass()

    def setUp(self):
        self.fixture = fixture.KnowledgeProductFilterTests(methodName='runTest')
        self.fixture.setUp()
        self.page = self.fixture.page
        self.original = Row(id=1, channel_id=1, shop_id='shop-a', shop_name='测试店',
                            accounts=[Row(id=12, user_id='account-a')])
        self.state = {'shop': self.original}

    def tearDown(self):
        self.fixture.tearDown()

    def _run_choice(self, mode, action=None, *, worker_action=None, twice=False):
        worker = Mock()
        def read_shop(_shop_id):
            value = self.state['shop']
            if isinstance(value, Exception):
                raise value
            return value
        def select(dialog):
            if action:
                action()
            button = next(b for b in dialog.findChildren(PushButton) if b.text().startswith(mode))
            button.click()
            if twice:
                button.click()
            return QDialog.DialogCode.Rejected
        def make_worker(**_kwargs):
            if worker_action:
                worker_action()
            return worker
        with patch.object(self.page, '_get_shop_by_id', side_effect=read_shop), \
                patch('ui.Knowledge_ui.QDialog.exec', new=select), \
                patch('ui.Knowledge_ui.SyncWorker', side_effect=make_worker) as create, \
                patch.object(self.page, '_show_message') as message:
            self.page._on_sync_clicked()
        return worker, create, message

    def test_unchanged_incremental_and_full_start_once(self):
        for mode in ('增量同步', '全量同步'):
            with self.subTest(mode=mode):
                worker, create, message = self._run_choice(mode)
                worker.start.assert_called_once()
                self.assertEqual(create.call_args.kwargs['is_full_sync'], mode == '全量同步')
                message.assert_not_called()

    def test_shop_away_and_back_rejects_old_confirmation_for_both_modes(self):
        def switch_back():
            self.page.shop_combo.setCurrentIndex(1)
            self.page.shop_combo.setCurrentIndex(0)
        for mode in ('增量同步', '全量同步'):
            with self.subTest(mode=mode):
                worker, create, message = self._run_choice(mode, switch_back)
                create.assert_not_called()
                worker.start.assert_not_called()
                self.assertIn('未启动同步', message.call_args.args[1])

    def test_account_replaced_or_removed_and_read_error_do_not_start(self):
        replacements = [
            Row(id=1, channel_id=1, shop_id='shop-a', accounts=[Row(id=13, user_id='account-b')]),
            Row(id=1, channel_id=1, shop_id='shop-a', accounts=[]),
            RuntimeError('unavailable'),
        ]
        for replacement in replacements:
            with self.subTest(kind=type(replacement).__name__):
                self.state['shop'] = self.original
                worker, create, message = self._run_choice('全量同步', lambda: self.state.update(shop=replacement))
                create.assert_not_called()
                worker.start.assert_not_called()
                self.assertIn('未启动同步', message.call_args.args[1])

    def test_duplicate_click_starts_at_most_once(self):
        worker, _create, _message = self._run_choice('增量同步', twice=True)
        worker.start.assert_called_once()

    def test_initial_shop_read_failure_reports_without_opening_or_starting(self):
        with patch.object(self.page, '_get_shop_by_id', side_effect=RuntimeError('unavailable')), \
                patch('ui.Knowledge_ui.QDialog.exec') as dialog, \
                patch('ui.Knowledge_ui.SyncWorker') as create, \
                patch.object(self.page, '_show_message') as message:
            self.page._on_sync_clicked()
        dialog.assert_not_called()
        create.assert_not_called()
        self.assertIn('未启动同步', message.call_args.args[1])

    def test_switch_during_binding_capture_does_not_open_old_dialog(self):
        def read_binding(_shop):
            self.page.shop_combo.setCurrentIndex(1)
            self.page.shop_combo.setCurrentIndex(0)
            return (12, 'account-a')
        with patch.object(self.page, '_get_shop_by_id', return_value=self.original), \
                patch.object(self.page, '_sync_account_binding', side_effect=read_binding), \
                patch('ui.Knowledge_ui.QDialog.exec') as dialog, \
                patch('ui.Knowledge_ui.SyncWorker') as create, \
                patch.object(self.page, '_show_message') as message:
            self.page._on_sync_clicked()
        dialog.assert_not_called()
        create.assert_not_called()
        self.assertIn('未启动同步', message.call_args.args[1])

    def test_original_account_object_mutated_during_confirmation_does_not_start(self):
        current = Row(id=1, channel_id=1, shop_id='shop-a', accounts=[Row(id=12, user_id='account-a')])
        def mutate():
            self.state['shop'] = current
            self.original.accounts[0].user_id = 'account-b'
        worker, create, message = self._run_choice('增量同步', mutate)
        create.assert_not_called()
        worker.start.assert_not_called()
        self.assertIn('未启动同步', message.call_args.args[1])

    def test_reentrant_account_change_during_worker_construction_never_starts(self):
        replacement = Row(id=1, channel_id=1, shop_id='shop-a', accounts=[Row(id=13, user_id='account-b')])
        worker, create, message = self._run_choice('全量同步', worker_action=lambda: self.state.update(shop=replacement))
        create.assert_called_once()
        worker.start.assert_not_called()
        worker.deleteLater.assert_called_once()
        self.assertFalse(hasattr(self.page, '_sync_worker'))
        self.assertTrue(self.page.sync_btn.isEnabled())
        self.assertIn('未启动同步', message.call_args.args[1])

    def test_nested_new_worker_is_not_replaced_or_stopped(self):
        old_worker, new_worker = Mock(), Mock()
        def read(_shop_id):
            if getattr(self.page, '_sync_worker', None) is old_worker:
                self.page._sync_worker = new_worker
            return self.original
        def select(dialog):
            next(b for b in dialog.findChildren(PushButton) if b.text().startswith('增量同步')).click()
            return QDialog.DialogCode.Rejected
        with patch.object(self.page, '_get_shop_by_id', side_effect=read), \
                patch('ui.Knowledge_ui.QDialog.exec', new=select), \
                patch('ui.Knowledge_ui.SyncWorker', return_value=old_worker), \
                patch.object(self.page, '_show_message'):
            self.page._on_sync_clicked()
        old_worker.start.assert_not_called()
        old_worker.deleteLater.assert_called_once()
        new_worker.deleteLater.assert_not_called()
        new_worker.start.assert_not_called()
        self.assertIs(self.page._sync_worker, new_worker)

    def test_worker_constructor_cannot_replace_nested_worker(self):
        new_worker = Mock()
        old_worker, create, _message = self._run_choice(
            '全量同步', worker_action=lambda: setattr(self.page, '_sync_worker', new_worker))
        create.assert_called_once()
        old_worker.start.assert_not_called()
        old_worker.deleteLater.assert_called_once()
        new_worker.deleteLater.assert_not_called()
        self.assertIs(self.page._sync_worker, new_worker)

    def test_destroyed_page_during_initial_reads_does_not_open_dialog_or_worker(self):
        # A separate process contains any native Qt lifetime failure; only mock
        # services and synthetic rows are used, never a platform session.
        code = r'''
import sys
from types import SimpleNamespace as Row
from unittest.mock import patch
from PyQt6 import sip
from tests import test_knowledge_product_filter as fixture
fixture.KnowledgeProductFilterTests.setUpClass()
case = fixture.KnowledgeProductFilterTests(methodName='runTest')
case.setUp()
page = case.page
row = Row(id=1, channel_id=1, shop_id='shop-a', shop_name='test', accounts=[Row(id=1, user_id='a')])
kind = sys.argv[1]
identity = page._verified_shop_identity
calls = [0]
def verify(shop_id):
    calls[0] += 1
    if kind.startswith('verify') and calls[0] == (1 if kind.startswith('verify1') else 2):
        sip.delete(page)
        if kind.endswith('raise'):
            raise RuntimeError('synthetic')
        return (1, 'shop-a')
    return identity(shop_id)
def read(_):
    if kind.startswith('read'):
        sip.delete(page)
        if kind.endswith('raise'):
            raise RuntimeError('synthetic')
    return row
with patch.object(page, '_verified_shop_identity', side_effect=verify), \
     patch.object(page, '_get_shop_by_id', side_effect=read), \
     patch.object(page, '_show_message') as message, \
     patch('ui.Knowledge_ui.QDialog') as dialog, \
     patch('ui.Knowledge_ui.SyncWorker') as worker:
    page._on_sync_clicked()
    assert sip.isdeleted(page)
    message.assert_not_called()
    dialog.assert_not_called()
    worker.assert_not_called()
'''
        for kind in ('read-return', 'read-raise', 'verify1-return', 'verify1-raise',
                     'verify2-return', 'verify2-raise'):
            with self.subTest(kind=kind):
                result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code, kind],
                                        capture_output=True, text=True, encoding='utf-8',
                                        errors='replace', timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr[-2500:])

    def test_no_account_keeps_existing_error_and_does_not_start(self):
        self.original.accounts = []
        worker, create, message = self._run_choice('增量同步')
        create.assert_not_called()
        worker.start.assert_not_called()
        self.assertIn('没有账号信息', message.call_args.args[1])

    def test_page_destroyed_during_worker_construction_in_subprocess(self):
        code = r'''
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch
from PyQt6 import sip
from PyQt6.QtWidgets import QDialog
from qfluentwidgets import PushButton
from tests import test_knowledge_product_filter as fixture
fixture.KnowledgeProductFilterTests.setUpClass()
case = fixture.KnowledgeProductFilterTests(methodName='runTest')
case.setUp()
page = case.page
row = Row(id=1, channel_id=1, shop_id='shop-a', shop_name='test', accounts=[Row(id=1, user_id='a')])
worker = Mock()
def make_worker(**kwargs):
    sip.delete(page)
    return worker
def select(dialog):
    next(b for b in dialog.findChildren(PushButton) if b.text().startswith('增量同步')).click()
    return QDialog.DialogCode.Rejected
with patch.object(page, '_get_shop_by_id', return_value=row), \
     patch.object(page, '_show_message') as message, \
     patch('ui.Knowledge_ui.QDialog.exec', new=select), \
     patch('ui.Knowledge_ui.SyncWorker', side_effect=make_worker):
    page._on_sync_clicked()
    assert sip.isdeleted(page)
    worker.start.assert_not_called()
    worker.deleteLater.assert_called_once()
    message.assert_not_called()
'''
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code],
                                capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr[-2500:])


if __name__ == '__main__':
    unittest.main()
