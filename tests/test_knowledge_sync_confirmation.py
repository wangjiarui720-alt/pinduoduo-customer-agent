"""Isolated confirmation identity tests; never starts a platform worker."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
import subprocess
import sys
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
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
        self.page._shop_name_platform_map = Mock(return_value={1: ('测试店', 'pinduoduo')})
        self.original = Row(id=1, channel_id=1, shop_id='shop-a', shop_name='测试店',
                            accounts=[Row(id=12, user_id='account-a')])
        self.state = {'shop': self.original}

    def tearDown(self):
        self.fixture.tearDown()

    def _run_choice(self, mode, action=None, *, worker_action=None, twice=False):
        worker = Mock()
        worker.isFinished.return_value = True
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

    def test_worker_start_error_releases_sync_controls(self):
        worker = Mock()
        worker.start.side_effect = RuntimeError
        worker.isRunning.return_value = False
        with patch.object(self.page, "_get_shop_by_id", return_value=self.original), \
             patch("ui.Knowledge_ui.SyncWorker", return_value=worker), \
             patch.object(self.page, "_show_message") as message:
            self.page._start_sync(self.original, False, choice_guard=lambda: True)
        self.assertTrue(self.page.sync_btn.isEnabled())
        self.assertTrue(self.page.progress_bar.isHidden())
        worker.deleteLater.assert_called_once()
        message.assert_called_once_with("warning", "同步线程未启动，请重试。")

    def test_enter_in_sync_dialog_selects_incremental_mode(self):
        original_exec = QDialog.exec

        def press_enter(dialog):
            QTimer.singleShot(0, lambda: QTest.keyClick(dialog, Qt.Key.Key_Return))
            timeout = QTimer(dialog)
            timeout.setSingleShot(True)
            timeout.timeout.connect(dialog.reject)
            timeout.start(800)
            try:
                return original_exec(dialog)
            finally:
                timeout.stop()

        with patch.object(self.page, "_get_shop_by_id", return_value=self.original), \
             patch.object(self.page, "_start_sync") as start, \
             patch.object(QDialog, "exec", new=press_enter):
            self.page._on_sync_clicked()
        start.assert_called_once()
        self.assertEqual(start.call_args.args, (self.original, False))

    def test_second_account_added_during_confirmation_blocks_sync(self):
        def add_account():
            self.state['shop'] = Row(id=1, channel_id=1, shop_id='shop-a', accounts=[
                self.original.accounts[0], Row(id=13, user_id='account-b')])

        worker, create, message = self._run_choice('增量同步', add_account)
        create.assert_not_called()
        worker.start.assert_not_called()
        self.assertIn('未启动同步', message.call_args.args[1])

    def test_known_douyin_store_never_opens_pinduoduo_sync_dialog(self):
        with patch.object(self.page, '_get_shop_by_id', return_value=self.original), \
                patch.object(self.page, '_shop_name_platform_map', return_value={1: ('测试店', 'douyin')}), \
                patch.object(QDialog, 'exec') as dialog, patch.object(self.page, '_show_message') as message:
            self.page._on_sync_clicked()
        dialog.assert_not_called()
        self.assertIn('仅支持拼多多', message.call_args.args[1])

    def test_unknown_platform_never_opens_sync_dialog(self):
        with patch.object(self.page, '_get_shop_by_id', return_value=self.original), \
                patch.object(self.page, '_shop_name_platform_map', return_value={}), \
                patch.object(QDialog, 'exec') as dialog, patch.object(self.page, '_show_message') as message:
            self.page._on_sync_clicked()
        dialog.assert_not_called()
        self.assertIn('无法核对店铺平台', message.call_args.args[1])

    def test_platform_mapping_lost_during_confirmation_blocks_sync(self):
        def lose_mapping():
            self.page._shop_name_platform_map.return_value = {}

        worker, create, message = self._run_choice('增量同步', lose_mapping)
        create.assert_not_called()
        worker.start.assert_not_called()
        self.assertIn('未启动同步', message.call_args.args[1])
        self.assertIn('平台', message.call_args.args[1])

    def test_missing_account_points_to_shop_management_before_confirmation(self):
        self.original.accounts = []
        with patch.object(self.page, '_get_shop_by_id', return_value=self.original), \
                patch.object(QDialog, 'exec') as dialog, patch.object(self.page, '_show_message') as message:
            self.page._on_sync_clicked()
        dialog.assert_not_called()
        self.assertIn('店铺管理', message.call_args.args[1])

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

    def test_old_worker_signals_do_not_change_new_worker_controls_or_results(self):
        worker, _, _ = self._run_choice('增量同步')
        progress = worker.progress_updated.connect.call_args.args[0]
        finished = worker.sync_finished.connect.call_args.args[0]
        new_worker = Mock()
        self.page._sync_worker = new_worker
        self.page.progress_bar.setMaximum(100)
        self.page.progress_bar.setValue(7)
        self.page.progress_bar.setVisible(True)
        self.page.sync_btn.setEnabled(False)
        with patch.object(self.page, '_show_message') as message, \
                patch.object(self.page, '_refresh_product_table') as refresh:
            progress(1, 10, 1, 'old', 'saving_basic')
            finished(1, 0, False)
        self.assertEqual(self.page.progress_bar.value(), 7)
        self.assertFalse(self.page.progress_bar.isHidden())
        self.assertFalse(self.page.sync_btn.isEnabled())
        self.assertIs(self.page._sync_worker, new_worker)
        message.assert_not_called()
        refresh.assert_not_called()

    def test_rebound_account_finishes_without_attributing_result(self):
        worker, _, _ = self._run_choice('增量同步')
        progress = worker.progress_updated.connect.call_args.args[0]
        finished = worker.sync_finished.connect.call_args.args[0]
        self.state['shop'] = Row(id=1, channel_id=1, shop_id='shop-a',
                                 accounts=[Row(id=13, user_id='account-b')])
        with patch.object(self.page, '_get_shop_by_id', side_effect=lambda _: self.state['shop']), \
                patch.object(self.page, '_show_message') as message, \
                patch.object(self.page, '_refresh_product_table') as refresh:
            progress(1, 10, 1, 'old', 'saving_basic')
            finished(1, 0, False)
            finished(1, 0, False)
        self.assertTrue(self.page.sync_btn.isEnabled())
        self.assertTrue(self.page.progress_bar.isHidden())
        refresh.assert_not_called()
        message.assert_called_once()
        self.assertIn('店铺或账号已变化', message.call_args.args[1])
        self.assertNotIn('成功 1', message.call_args.args[1])

    def test_guarded_sync_reports_original_result_after_switch_if_binding_matches(self):
        worker, _, _ = self._run_choice('增量同步')
        finish = worker.sync_finished.connect.call_args.args[0]
        self.page.shop_combo.setCurrentIndex(1)
        with patch.object(self.page, '_get_shop_by_id', return_value=self.original), \
                patch.object(self.page, '_show_message') as message, \
                patch.object(self.page, '_refresh_product_table') as refresh:
            finish(2, 1, False)
        refresh.assert_not_called()
        self.assertIn('测试店', message.call_args.args[1])
        self.assertIn('报告成功 2', message.call_args.args[1])
        self.assertIn('店铺或账号已变化', message.call_args.args[1])

    def test_non_boolean_finished_state_does_not_report_completion(self):
        worker, _, _ = self._run_choice('增量同步')
        worker.isFinished.return_value = None
        finish = worker.sync_finished.connect.call_args.args[0]
        with patch.object(self.page, '_show_message') as message, \
                patch.object(self.page, '_refresh_product_table') as refresh:
            finish(1, 0, False)
        message.assert_not_called()
        refresh.assert_not_called()
        self.assertFalse(self.page.sync_btn.isEnabled())
        worker.isFinished.return_value = True

    def test_current_worker_finished_and_cancelled_report_once(self):
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                worker, _, _ = self._run_choice('增量同步')
                finish = worker.sync_finished.connect.call_args.args[0]
                progress = worker.progress_updated.connect.call_args.args[0]
                with patch.object(self.page, '_get_shop_by_id', return_value=self.original), \
                        patch.object(self.page, '_show_message') as message, \
                        patch.object(self.page, '_refresh_product_table') as refresh:
                    finish(1, 0, cancelled)
                    finish(1, 0, cancelled)
                    progress(1, 10, 1, 'late', 'saving_basic')
                message.assert_called_once()
                refresh.assert_called_once()
                self.assertIn('已取消' if cancelled else '成功 1', message.call_args.args[1])
                if cancelled:
                    self.assertIn('报告成功 1、失败 0', message.call_args.args[1])
                self.assertTrue(self.page.sync_btn.isEnabled())

    def test_worker_replaced_during_scope_read_does_not_change_new_state(self):
        worker, _, _ = self._run_choice('增量同步')
        finish = worker.sync_finished.connect.call_args.args[0]
        replacement = Mock()
        self.page.sync_btn.setEnabled(False)
        def read(_):
            self.page._sync_worker = replacement
            return self.original
        with patch.object(self.page, '_get_shop_by_id', side_effect=read), \
                patch.object(self.page, '_show_message') as message, \
                patch.object(self.page, '_refresh_product_table') as refresh:
            finish(1, 0, False)
        self.assertFalse(self.page.sync_btn.isEnabled())
        self.assertIs(self.page._sync_worker, replacement)
        message.assert_not_called()
        refresh.assert_not_called()

    def test_worker_replaced_during_progress_widget_update_does_not_refresh(self):
        worker, _, _ = self._run_choice('增量同步')
        progress = worker.progress_updated.connect.call_args.args[0]
        replacement = Mock()
        def replace(_value):
            self.page._sync_worker = replacement
        with patch.object(self.page, '_get_shop_by_id', return_value=self.original), \
                patch.object(self.page.progress_bar, 'setMaximum', side_effect=replace), \
                patch.object(self.page, '_refresh_product_table') as refresh:
            progress(1, 10, 1, 'old', 'saving_basic')
        self.assertIs(self.page._sync_worker, replacement)
        refresh.assert_not_called()

    def test_finish_reenters_progress_during_scope_read_or_widget_update(self):
        for where in ('scope', 'value'):
            with self.subTest(where=where):
                worker, _, _ = self._run_choice('增量同步')
                progress = worker.progress_updated.connect.call_args.args[0]
                finish = worker.sync_finished.connect.call_args.args[0]
                self.page.progress_bar.setValue(0)
                triggered = [False]
                def read(_):
                    if where == 'scope' and not triggered[0]:
                        triggered[0] = True
                        finish(1, 0, False)
                    return self.original
                def value(_):
                    triggered[0] = True
                    finish(1, 0, False)
                value_patch = patch.object(self.page.progress_bar, 'setValue', side_effect=value) if where == 'value' else patch.object(self.page.progress_bar, 'setValue', wraps=self.page.progress_bar.setValue)
                with patch.object(self.page, '_get_shop_by_id', side_effect=read), \
                        value_patch as set_value, \
                        patch.object(self.page, '_show_message') as message, \
                        patch.object(self.page, '_refresh_product_table') as refresh:
                    progress(1, 10, 1, 'old', 'saving_basic')
                self.assertTrue(triggered[0])
                if where == 'scope':
                    set_value.assert_not_called()
                message.assert_called_once()
                refresh.assert_called_once()
                self.assertTrue(self.page.sync_btn.isEnabled())
                self.assertTrue(self.page.progress_bar.isHidden())

    def test_callbacks_after_page_destroyed_in_subprocess(self):
        code = r'''
from unittest.mock import patch
from PyQt6 import sip
from tests.test_knowledge_sync_confirmation import SyncConfirmationTests
SyncConfirmationTests.setUpClass()
case = SyncConfirmationTests(methodName='runTest')
case.setUp()
worker, _, _ = case._run_choice('增量同步')
progress = worker.progress_updated.connect.call_args.args[0]
finish = worker.sync_finished.connect.call_args.args[0]
sip.delete(case.page)
progress(1, 10, 1, 'old', 'saving_basic')
finish(1, 0, False)
'''
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code],
                                capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr[-2500:])

    def test_start_reentry_is_rejected_during_worker_construction(self):
        def nested():
            self.page._start_sync(self.original, False, choice_guard=lambda: True)
        worker, create, message = self._run_choice('增量同步', worker_action=nested)
        create.assert_called_once()
        worker.start.assert_called_once()
        self.assertIn('仍在运行', message.call_args.args[1])

    def test_unknown_worker_state_blocks_close_and_start(self):
        worker = Mock()
        worker.isFinished.side_effect = ValueError('unknown')
        self.page._sync_workers.add(worker)
        with patch.object(self.page, '_show_message') as message, \
                patch('ui.Knowledge_ui.SyncWorker') as create:
            self.assertFalse(self.page.close())
            self.page._start_sync(self.original, False, choice_guard=lambda: True)
        self.assertFalse(self.page._thumbnail_closed)
        self.assertEqual(message.call_count, 2)
        create.assert_not_called()
        self.page._sync_workers.remove(worker)

    def test_real_slow_fake_thread_blocks_page_and_main_close_until_finished(self):
        # The subprocess contains a potential native Qt lifetime failure. All
        # services and reception objects are synthetic; no platform is loaded.
        code = r'''
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch
from PyQt6 import sip
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtTest import QTest
from tests import test_knowledge_product_filter as fixture
from ui.main_ui import MainWindow
class Slow(QThread):
    progress_updated = pyqtSignal(int, int, int, str, str)
    sync_finished = pyqtSignal(int, int, bool)
    def __init__(self, **kwargs): super().__init__(kwargs['parent'])
    def run(self):
        self.sync_finished.emit(1, 0, False)
        self.msleep(4000)
fixture.KnowledgeProductFilterTests.setUpClass()
case = fixture.KnowledgeProductFilterTests(methodName='runTest')
case.setUp()
page = case.page
shop = Row(id=1, channel_id=1, shop_id='shop-a', shop_name='test', accounts=[Row(id=12,user_id='a')])
with patch('ui.main_ui.QTimer.singleShot'), patch.object(MainWindow, 'initWindow', lambda w: w.resize(800, 600)):
    window = MainWindow()
page.setParent(window)
window.knowledge_view = page
reception = Row(workers=[], pause_native_auto=Mock(), dispose=Mock(return_value=True),
                _confirm_embedded_setup_close=Mock(return_value=True))
window.native_reception_view = reception
window.show()
with patch('ui.Knowledge_ui.SyncWorker', Slow), \
     patch.object(page, '_verified_shop_identity', return_value=(1,'shop-a')), \
     patch.object(page, '_refresh_product_table'), \
     patch.object(page, '_show_message') as page_message, \
     patch('ui.main_ui.InfoBar.warning') as notice, \
     patch('ui.auto_reply.manager.auto_reply_manager') as manager:
    notice.return_value.isVisible.return_value = True
    page._start_sync(shop, False, choice_guard=lambda: True)
    worker = page._sync_worker
    QTest.qWait(100)
    assert worker.isRunning() and not page.sync_btn.isEnabled()
    assert not window.close()
    assert not window._closing
    reception.pause_native_auto.assert_not_called()
    assert not page.close()
    assert not page._thumbnail_closed
    page._on_cancel_sync()
    assert page.cancel_sync_btn.text() == "正在停止…"
    page._on_cancel_sync()
    page.product_sync.cancel.assert_called_once()
    assert not window.close()
    notice.assert_called_once()
    assert worker.wait(10000)
    QTest.qWait(100)
    assert worker.isFinished() and page.sync_btn.isEnabled()
    assert window.close()
    reception.pause_native_auto.assert_called_once()
    manager.stop_all.assert_called_once()
    sip.delete(window)
'''
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code],
                                capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr[-2500:])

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
     patch.object(page, '_shop_name_platform_map', return_value={1: ('test', 'pinduoduo')}), \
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
