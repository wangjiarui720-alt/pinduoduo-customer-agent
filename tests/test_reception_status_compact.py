"""Status header layout must preserve the existing reception controls."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication
from tests import test_native_reception as fixture


class ReceptionStatusCompactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.NativeReceptionTests.setUpClass()
        cls.app = fixture.NativeReceptionTests.app

    def setUp(self):
        self.fx = fixture.NativeReceptionTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.ui.resize(1100, 700)
        self.ui.show()
        self.ui.open_session(self.fx.b['session_id'])
        self.app.processEvents()
        # 面板在运行时已整体隐藏；此处显式显示以便测试其内部布局/滚动逻辑
        self.ui.reception_status_summary.show()

    def _settle(self):
        QTest.qWait(40)
        self.app.processEvents()

    def test_default_width_shows_status_controls_without_overlap_or_action(self):
        ui = self.ui
        toggle, button = ui.reception_status_toggle, ui.auto_reply_button
        spy = QSignalSpy(button.toggled)
        self._settle()
        self.assertEqual(toggle.text(), '接待状态 · 待回复')
        self.assertEqual(ui.reception_pending_notice.text(), '待回复情况以平台页面为准')
        self.assertTrue(ui.reception_pending_notice.isVisible())
        self.assertIn('本店接待状态', toggle.accessibleName())
        self.assertGreaterEqual(toggle.width(), toggle.sizeHint().width())
        self.assertGreaterEqual(button.width(), button.sizeHint().width())
        self.assertLess(toggle.geometry().bottom(), button.geometry().top())
        self.assertLess(button.geometry().bottom(), ui.reception_pending_notice.geometry().top())
        self.assertLess(ui.reception_pending_notice.geometry().bottom(), ui.reception_status_scroll.geometry().top())
        self.assertEqual(len(spy), 0)

    def test_narrow_width_and_long_button_restore_two_rows(self):
        ui = self.ui
        toggle, button = ui.reception_status_toggle, ui.auto_reply_button
        selected = ui.current_session_id
        ui.draft_text.setPlainText('尚未发送的草稿')
        spy = QSignalSpy(button.toggled)
        ui.shops_panel.setFixedWidth(200)
        self._settle()
        self.assertLess(toggle.geometry().bottom(), button.geometry().top())
        self.assertLess(button.geometry().bottom(), ui.reception_pending_notice.geometry().top())
        self.assertLess(ui.reception_pending_notice.geometry().bottom(), ui.reception_status_scroll.geometry().top())
        with patch.object(ui, '_restore_auto_controls_for_shop'):
            button.setText('拼多多全店接待')
            self._settle()
            self.assertEqual(button.text(), '拼多多全店接待')
            self.assertGreaterEqual(toggle.width(), toggle.sizeHint().width())
            self.assertGreaterEqual(button.width(), button.sizeHint().width())
            ui.shops_panel.setFixedWidth(280)
            button.setText('这是需要换行显示的很长的测试按钮文字')
            self._settle()
            self.assertEqual(button.text(), '这是需要换行显示的很长的测试按钮文字')
            self.assertLess(toggle.geometry().bottom(), button.geometry().top())
            button.setText('重试本店接待')
            self._settle()
            self.assertEqual(button.text(), '重试本店接待')
            self.assertLess(toggle.geometry().bottom(), button.geometry().top())
        self.assertEqual(ui.current_session_id, selected)
        self.assertEqual(ui.draft_text.toPlainText(), '尚未发送的草稿')
        self.assertEqual(len(spy), 0)

    def test_all_real_button_labels_fit_at_default_and_narrow_width(self):
        ui = self.ui
        toggle, button = ui.reception_status_toggle, ui.auto_reply_button
        with patch.object(ui, '_restore_auto_controls_for_shop'):
            for width in (280, 200):
                ui.shops_panel.setFixedWidth(width)
                for label in ('本店自动回复', '本店自动接待', '重试本店接待',
                              '本店待核验', '观察当前会话', '拼多多全店接待'):
                    with self.subTest(width=width, label=label):
                        button.setText(label)
                        self._settle()
                        self.assertEqual(button.text(), label)
                        self.assertGreaterEqual(toggle.width(), toggle.sizeHint().width())
                        self.assertGreaterEqual(button.width(), button.sizeHint().width())
                        self.assertLess(toggle.geometry().bottom(), button.geometry().top())

    def test_status_controls_preserve_tab_and_button_click(self):
        ui = self.ui
        toggle = ui.reception_status_toggle
        button = ui.auto_reply_button
        button.setEnabled(True)
        spy = QSignalSpy(button.toggled)
        toggle.setFocus(Qt.FocusReason.TabFocusReason)
        self._settle()
        QTest.keyClick(toggle, Qt.Key.Key_Tab)
        self.assertIs(QApplication.focusWidget(), button)
        ui.shops_panel.setFixedWidth(200)
        self._settle()
        self.assertIs(QApplication.focusWidget(), button)
        self.assertEqual(len(spy), 0)
        with patch.object(ui, 'fleet', SimpleNamespace(set_enabled=Mock())), \
             patch.object(ui, '_restore_auto_controls'), patch.object(ui, '_cancel_pilot_once'):
            QTest.keyClick(button, Qt.Key.Key_Space)
        self.assertEqual(len(spy), 1)

    def test_reflow_preserves_focused_control_pressed_state_and_list_scroll(self):
        ui = self.ui
        for index in range(18):
            self.fx.registry.create('douyin', f'模拟店铺 {index}')
        ui.resize(1100, 520)
        ui.refresh_sessions()
        self._settle()
        bar = ui.shop_list.verticalScrollBar()
        self.assertGreater(bar.maximum(), 1)
        bar.setValue(bar.maximum() // 2)
        position = bar.value()
        selected = ui.current_session_id
        ui.draft_text.setPlainText('未发送草稿')
        button, toggle = ui.auto_reply_button, ui.reception_status_toggle
        button.setEnabled(True)
        button.setFocus(Qt.FocusReason.TabFocusReason)
        self._settle()
        self.assertIs(QApplication.focusWidget(), button)
        spy = QSignalSpy(button.toggled)
        button.setDown(True)
        ui.shops_panel.setFixedWidth(200)
        self._settle()
        self.assertIs(QApplication.focusWidget(), button)
        self.assertTrue(button.isDown())
        self.assertEqual(len(spy), 0)
        button.setDown(False)
        toggle.setFocus(Qt.FocusReason.TabFocusReason)
        self._settle()
        self.assertIs(QApplication.focusWidget(), toggle)
        ui.shops_panel.setFixedWidth(280)
        self._settle()
        self.assertIs(QApplication.focusWidget(), toggle)
        self.assertEqual(bar.value(), position)
        self.assertEqual(ui.current_session_id, selected)
        self.assertEqual(ui.draft_text.toPlainText(), '未发送草稿')
        self.assertEqual(len(spy), 0)

    def test_both_unverified_warnings_and_scan_fold_remain_available(self):
        ui = self.ui
        text = '接收结果待核验。' * 12 + '发送结果待核验。'
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText(text)):
            ui._restore_auto_controls()
            self._settle()
            self.assertTrue(ui.reception_status_toggle.isChecked())
            self.assertEqual(ui.reception_status_detail.text(), text)
            self.assertTrue(ui.reception_status_scroll.isVisible())
            bar = ui.reception_status_scroll.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            self.assertEqual(bar.value(), bar.maximum())
            ui.reception_status_toggle.click()
            self._settle()
            self.assertTrue(ui.reception_status_scroll.isVisible())
            self.assertTrue(ui.reception_status_overflow.isVisible())
            self.assertFalse(ui.reception_pending_toggle.isVisible())
            self.assertEqual(ui.reception_status_detail.text(), text)
            self.assertEqual(bar.value(), bar.maximum())
            self.assertTrue(ui.auto_reply_button.isVisible())
            self.assertTrue(ui.reception_status_toggle.isVisible())
            self.assertEqual(ui.reception_status_toggle.text(), '接待状态 · 待回复')
            self.assertEqual(ui.reception_pending_notice.text(), '待回复情况以平台页面为准')
            self.assertTrue(ui.reception_pending_notice.isVisible())
            ui.reception_status_toggle.click()
            self._settle()
            self.assertEqual(ui.reception_status_detail.text(), text)
            self.assertTrue(ui.reception_status_scroll.isVisible())

    def test_folding_does_not_query_store_and_full_status_is_keyboard_scrollable(self):
        ui = self.ui
        text = '接收结果待核验。' * 12 + '发送结果待核验。'
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText(text)):
            ui._restore_auto_controls()
            self._settle()
            bar = ui.reception_status_scroll.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            selected = ui.current_session_id
            ui.draft_text.setPlainText('未发送草稿')
            with patch.object(ui.registry, 'get', side_effect=AssertionError('fold must not read registry')), \
                 patch.object(ui, '_sync_reception_status_summary', side_effect=AssertionError('fold must not refresh')):
                ui._toggle_reception_status_summary(False)
            self.assertEqual(ui.reception_status_detail.text(), text)
            self.assertTrue(ui.reception_status_scroll.isVisible())
            self.assertTrue(ui.reception_status_overflow.isVisible())
            self.assertIn('待回复扫描详情', ui.reception_status_toggle.accessibleName())
            self.assertIn('接待状态始终显示', ui.reception_status_toggle.accessibleDescription())
            self.assertIn('长文本可滚动', ui.reception_status_scroll.accessibleName())
            bar.setValue(0)
            ui.reception_status_scroll.setFocus(Qt.FocusReason.TabFocusReason)
            self.app.processEvents()
            self.assertIs(QApplication.focusWidget(), ui.reception_status_scroll)
            QTest.keyClick(ui.reception_status_scroll, Qt.Key.Key_End)
            self.assertEqual(bar.value(), bar.maximum())
            QTest.keyClick(ui.reception_status_scroll, Qt.Key.Key_Home)
            self.assertEqual(bar.value(), bar.minimum())
            self.assertEqual(ui.current_session_id, selected)
            self.assertEqual(ui.draft_text.toPlainText(), '未发送草稿')

    def test_keyboard_scroll_with_short_status_does_not_change_store(self):
        ui = self.ui
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText('待核验')):
            ui._restore_auto_controls()
            self._settle()
            ui.reception_status_toggle.setChecked(False)
            bar = ui.reception_status_scroll.verticalScrollBar()
            self.assertEqual(bar.maximum(), 0)
            self.assertFalse(ui.reception_status_overflow.isVisible())
            selected = ui.current_session_id
            ui.reception_status_scroll.setFocus(Qt.FocusReason.TabFocusReason)
            QTest.keyClick(ui.reception_status_scroll, Qt.Key.Key_End)
            QTest.keyClick(ui.reception_status_scroll, Qt.Key.Key_Home)
            self.assertEqual(bar.value(), 0)
            self.assertEqual(ui.current_session_id, selected)

    def test_actual_scroll_range_controls_notice_while_folded(self):
        ui = self.ui
        text = '接收结果待核验。发送结果待核验。'
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText(text)):
            ui._restore_auto_controls()
            self._settle()
            bar = ui.reception_status_scroll.verticalScrollBar()
            ui.reception_status_scroll.setFixedHeight(12)
            self._settle()
            self.assertGreater(bar.maximum(), bar.minimum())
            self.assertTrue(ui.reception_status_overflow.isVisible())
            self.assertTrue(ui.reception_status_scroll.isVisible())
            self.assertTrue(ui.reception_pending_toggle.isVisible())
            self.assertLess(ui.reception_status_overflow.geometry().bottom(), ui.reception_status_scroll.geometry().top())
            self.assertLess(ui.reception_status_scroll.geometry().bottom(), ui.reception_pending_toggle.geometry().top())
            ui.reception_status_toggle.setChecked(False)
            self.assertFalse(ui.reception_pending_toggle.isVisible())
            self.assertTrue(ui.reception_status_overflow.isVisible())
            ui.reception_status_scroll.setFixedHeight(200)
            self._settle()
            self.assertEqual(bar.maximum(), bar.minimum())
            self.assertFalse(ui.reception_status_overflow.isVisible())
            for _ in range(3):
                self.app.processEvents()
                self.assertFalse(ui.reception_status_overflow.isVisible())
            self.assertEqual(ui.reception_status_detail.text(), text)

    def test_scroll_notice_callback_does_not_read_shop_state(self):
        ui = self.ui
        with patch.object(ui.registry, 'get', side_effect=AssertionError('range must not read registry')), \
             patch.object(ui, '_sync_reception_status_summary', side_effect=AssertionError('range must not refresh')):
            bar = ui.reception_status_scroll.verticalScrollBar()
            bar.setRange(0, 4)
            ui._apply_status_scroll_range()
            self.assertTrue(ui.reception_status_overflow.isVisible())
            bar.setRange(0, 0)
            ui._apply_status_scroll_range()
            self.assertFalse(ui.reception_status_overflow.isVisible())

    def test_overflow_timer_drains_after_width_and_text_changes(self):
        ui = self.ui
        text = ['状态待核验']
        timer = ui._reception_overflow_timer
        calls = QSignalSpy(timer.timeout)
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText(text[0])):
            for width, value in ((280, '状态待核验'), (200, '接收结果待核验。' * 20),
                                 (280, '状态待核验'), (200, '状态待核验')):
                ui.shops_panel.setFixedWidth(width)
                text[0] = value
                ui._restore_auto_controls()
                # Isolate overflow/layout events from the separate, existing
                # coalesced shop-refresh timer; other tests exercise that timer.
                ui._refresh_timer.stop()
                QTest.qWait(250)
                self.assertFalse(timer.isActive())
                count = len(calls)
                QTest.qWait(150)
                self.assertFalse(timer.isActive())
                self.assertEqual(len(calls), count)
                bar = ui.reception_status_scroll.verticalScrollBar()
                self.assertEqual(ui.reception_status_overflow.isVisible(), bar.maximum() > bar.minimum())

    def test_range_callback_then_normal_close_and_deferred_destroy(self):
        root = Path(__file__).resolve().parents[1]
        code = r'''
from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent
from tests import test_native_reception as fixture
fixture.NativeReceptionTests.setUpClass()
app=fixture.NativeReceptionTests.app
case=fixture.NativeReceptionTests('runTest')
case.setUp()
ui=case.ui
ui.resize(1100,700)
ui.show()
ui.open_session(case.b['session_id'])
app.processEvents()
bar=ui.reception_status_scroll.verticalScrollBar()
closed=[]
def close_after_range(*_):
    if not closed:
        closed.append(True)
        ui.close()
        ui.deleteLater()
bar.rangeChanged.connect(close_after_range)
bar.setRange(0, 3)
assert closed
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
assert sip.isdeleted(ui)
case.folder.cleanup()
'''
        allowed = ('SYSTEMROOT', 'WINDIR', 'PATH', 'TEMP', 'TMP', 'USERPROFILE', 'QT_QPA_PLATFORM', 'QT_SCALE_FACTOR')
        env = {key: os.environ[key] for key in allowed if key in os.environ}
        env.update({'QT_QPA_PLATFORM': 'offscreen', 'PDD_SENT_UNVERIFIED_TTL_HOURS': '0',
                    'PDD_RECEIVE_UNVERIFIED_TTL_MINUTES': '0'})
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], cwd=str(root),
                                env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()
