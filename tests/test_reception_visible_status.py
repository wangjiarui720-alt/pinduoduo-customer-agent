"""Visible status mirrors existing shop-scoped state without platform actions."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, QRect, QSignalBlocker, Qt
from PyQt6.QtTest import QTest
from tests import test_native_reception as fixture
from ui.native_reception import _PENDING_DETAIL_SKIP_KEYS


class VisibleReceptionStatusTests(unittest.TestCase):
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
        self.ui.reception_status_summary.show()

    def _runtime(self, pending):
        ui = self.ui
        store = {'enabled': True, 'ready': True, 'phase': 'RUNNING', 'queued': 0,
                 'pending_replies': pending}
        fleet = {'enabled': True, 'ready': True, 'desired': True, 'phase': 'RUNNING'}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', SimpleNamespace(store_metadata=lambda _: fleet)), \
             patch.object(ui, 'store_runtime', SimpleNamespace(metadata=lambda _: store)), \
             patch.object(ui, 'store_source', SimpleNamespace(metadata=lambda _: {})), \
             patch.object(ui, 'auto_controller', controller), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            ui._restore_auto_controls()
        return ui.reception_status_detail.text()

    def test_pending_scope_mirrors_existing_final_text_and_never_claims_total(self):
        ui = self.ui
        for pending, expected in [({'phase':'PARTIAL','candidate_count':0}, '部分待回复状态未核实'),
                                  ({'phase':'UNVERIFIED','candidate_count':0}, '待回复状态暂未核实'),
                                  ({'phase':'SOURCE_MANAGED','candidate_count':0}, '仅已加载部分'),
                                  ({'phase':'READY','candidate_count':0,'scanned_count':0,'total_count':0,'read_count':1,'last_blocked_count':0,'skipped':dict.fromkeys(_PENDING_DETAIL_SKIP_KEYS,0),'diagnostics':[]}, '已加载会话待回复候选 0')]:
            with self.subTest(phase=pending['phase']):
                text = self._runtime(pending)
                self.assertEqual(text, ui.auto_status_label.text())
                self.assertIn(expected, text)
                self.assertNotIn('全店无待回复', text)
                self.assertIn('待回复以平台页面为准', ui.reception_status_toggle.toolTip())

    def test_unconfirmed_and_failure_never_show_old_success(self):
        ui = self.ui
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText('发送结果待核验')):
            ui._restore_auto_controls()
        self.assertIn('待核验', ui.reception_status_detail.text())
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=RuntimeError('unreadable')):
            with self.assertRaises(RuntimeError):
                ui._restore_auto_controls()
        self.assertIn('待核验', ui.reception_status_detail.text())
        self.assertNotIn('已获平台确认', ui.reception_status_detail.text())

    def test_selection_change_during_status_read_does_not_publish_old_status(self):
        ui = self.ui
        with patch.object(ui, '_restore_auto_controls_for_shop',
                          side_effect=lambda: ui.auto_status_label.setText('原店运行中')):
            ui._restore_auto_controls()
        other = next(ui.shop_list.item(i) for i in range(ui.shop_list.count())
                     if ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.fx.a['session_id'])
        original = ui._reception_status_binding
        def read(sid):
            binding = original(sid)
            with QSignalBlocker(ui.shop_list):
                ui.shop_list.setCurrentItem(other)
            return binding
        with patch.object(ui, '_reception_status_binding', side_effect=read):
            ui._sync_reception_status_summary()
        self.assertNotIn('原店运行中', ui.reception_status_detail.text())
        self.assertIn('核对', ui.reception_status_detail.text())

    def test_run_warning_remains_visible_when_detail_is_long_or_collapsed(self):
        ui = self.ui
        with patch.object(ui, '_restore_auto_controls_for_shop',
                          side_effect=lambda: ui.auto_status_label.setText('状态待核验。' * 30)):
            ui._auto_status_changed(ui.current_session_id, 'SENT_UNVERIFIED', 'synthetic unknown')
            QTest.qWait(50)
            warning = ui.reception_run_send_warning
            self.assertTrue(warning.isVisible())
            rect = QRect(warning.mapTo(ui.reception_status_summary, QPoint()), warning.size())
            self.assertTrue(ui.reception_status_summary.rect().contains(rect))
            ui.reception_status_toggle.setChecked(False)
            self.assertTrue(warning.isVisible())
            self.assertIn('不限定当前店铺', warning.accessibleName())
            button = ui.reception_review_button
            self.assertTrue(button.isVisible())
            rect = QRect(button.mapTo(ui.reception_status_summary, QPoint()), button.size())
            self.assertTrue(ui.reception_status_summary.rect().contains(rect))
            routes = []
            ui.tool_requested.connect(routes.append)
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.assertEqual(routes, ["pending_reviews"])

    def test_receive_and_delivery_warnings_remain_available_in_scrollable_panel(self):
        ui = self.ui
        store = {'enabled': False, 'ready': False, 'phase': 'PAUSED'}
        fleet = {'enabled': False, 'ready': False, 'phase': 'BLOCKED',
                 'reason': 'STORE_DELIVERY_UNVERIFIED'}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', SimpleNamespace(store_metadata=lambda _: fleet)), \
             patch.object(ui, 'store_runtime', SimpleNamespace(metadata=lambda _: store)), \
             patch.object(ui, 'store_source', SimpleNamespace(metadata=lambda _: {'receive_result_unverified': True})), \
             patch.object(ui, 'auto_controller', controller), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            ui._restore_auto_controls()
            # The coalesced refresh must observe the same fake sources as the
            # first update, rather than reverting to fixture defaults mid-test.
            fired = []
            ui._refresh_timer.timeout.connect(lambda: fired.append(True))
            ui._schedule_refresh()
            ui._refresh_timer.start(1)
            for _ in range(60):
                if fired:
                    break
                QTest.qWait(50)
            self.assertTrue(fired, 'coalesced refresh must run while fake sources are active')
            text = ui.reception_status_detail.text()
            self.assertIn('接收结果待核验', text)
            self.assertIn('发送结果待核验', text)
            self.assertTrue(ui.reception_review_button.isVisible())
            self.assertTrue(ui.reception_run_send_warning.isHidden())
            self.assertNotIn('已获平台确认', text)
            bar = ui.reception_status_scroll.verticalScrollBar()
            if bar.maximum():
                self.assertTrue(ui.reception_status_overflow.isVisible())
                bar.setValue(bar.maximum())
                self.assertEqual(bar.value(), bar.maximum())
            else:
                self.assertLessEqual(ui.reception_status_detail.height(), ui.reception_status_scroll.viewport().height())
            self.assertGreater(ui.shop_list.viewport().height(), 100)

    def test_long_status_exposes_scroll_and_keeps_user_position_until_changed(self):
        ui = self.ui
        first = '接收结果待核验。' * 24 + '发送结果待核验。'
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText(first)):
            ui._restore_auto_controls()
            QTest.qWait(50)
            bar = ui.reception_status_scroll.verticalScrollBar()
            self.assertTrue(ui.reception_status_overflow.isVisible())
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            ui.reception_status_toggle.setChecked(False)
            ui._restore_auto_controls()
            self.assertEqual(bar.value(), bar.maximum())
            self.assertTrue(ui.reception_status_scroll.isVisible())
            self.assertTrue(ui.reception_status_overflow.isVisible())
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText('店铺状态待核验。' * 30)):
            ui._restore_auto_controls()
        self.assertEqual(ui.reception_status_scroll.verticalScrollBar().value(), 0)
        self.assertTrue(ui.reception_status_overflow.isVisible())

    def test_folded_status_replacing_long_text_clears_old_overflow(self):
        ui = self.ui
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText('接收结果待核验。' * 25)):
            ui._restore_auto_controls()
            QTest.qWait(50)
            ui.reception_status_toggle.setChecked(False)
            self.assertTrue(ui.reception_status_overflow.isVisible())
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText('状态待核验')):
            ui._restore_auto_controls()
            QTest.qWait(50)
            self.assertEqual(ui.reception_status_detail.text(), '状态待核验')
            self.assertTrue(ui.reception_status_scroll.isVisible())
            self.assertEqual(ui.reception_status_scroll.verticalScrollBar().maximum(), 0)
            self.assertFalse(ui.reception_status_overflow.isVisible())

    def test_legacy_pdd_branch_mirrors_status(self):
        ui = self.ui
        ui.open_session(self.fx.a['session_id'])
        fleet = SimpleNamespace(store_metadata=lambda _: {'phase':'BLOCKED', 'enabled':False,
                                                         'ready':False, 'reason':'STORE_DELIVERY_UNVERIFIED'},
                                pdd=SimpleNamespace(metadata=lambda _: {}))
        with patch.object(ui, 'fleet', fleet), patch.object(ui, 'store_runtime', None):
            ui._restore_auto_controls()
            self.assertFalse(ui.reception_review_button.isHidden())
            self.assertTrue(ui.reception_run_send_warning.isHidden())
            ui._auto_status_changed(ui.current_session_id, 'SENT_UNVERIFIED', 'synthetic unknown')
            self.assertFalse(ui.reception_run_send_warning.isHidden())
            self.assertIn('不限定当前店铺', ui.reception_run_send_warning.toolTip())
        self.assertEqual(ui.reception_status_detail.text(), ui.auto_status_label.text())
        self.assertIn('发送结果待核验', ui.reception_status_detail.text())

    def test_pdd_stop_unverified_can_open_review_without_send_event(self):
        ui = self.ui
        ui.open_session(self.fx.a["session_id"])
        state = {"phase": "STOP_UNVERIFIED", "reason": "STOP_UNVERIFIED",
                 "enabled": False, "ready": False}
        fleet = SimpleNamespace(
            store_metadata=lambda _: state,
            pdd=SimpleNamespace(metadata=lambda _: {}),
        )
        routes = []
        ui.tool_requested.connect(routes.append)
        with patch.object(ui, "fleet", fleet), patch.object(ui, "store_runtime", None):
            ui._restore_auto_controls()
            self.assertFalse(ui.reception_review_button.isHidden())
            self.assertTrue(ui.reception_run_send_warning.isHidden())
            ui.reception_review_button.click()
            state.update(phase="OFF", reason="NOT_ENABLED")
            ui._restore_auto_controls()
            self.assertTrue(ui.reception_review_button.isHidden())
        self.assertEqual(routes, ["pending_reviews"])

    def test_page_mismatch_switch_failure_and_old_epoch_fail_closed(self):
        ui = self.ui
        sid = self.fx.b['session_id']
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText('B 状态')):
            ui._restore_auto_controls()
        self.assertEqual(ui.reception_status_detail.text(), 'B 状态')
        ui.pages.setCurrentWidget(ui.empty)
        self.assertIn('页面未确认', ui.reception_status_detail.text())
        ui.pages.setCurrentWidget(ui.browsers[sid])
        self.assertEqual(ui.reception_status_detail.text(), 'B 状态')
        ui._shop_card_menu_epoch += 1
        ui._sync_reception_status_summary()
        self.assertIn('待核验', ui.reception_status_detail.text())
        ui._shop_switch_faulted = True
        ui._sync_reception_status_summary()
        self.assertIn('页面状态待核验', ui.reception_status_detail.text())
        ui._shop_switch_faulted = False

    def test_reentrant_switch_does_not_publish_prior_shop_text(self):
        ui = self.ui
        ui.open_session(self.fx.a['session_id'])
        ui.open_session(self.fx.b['session_id'])
        ui.reception_status_toggle.setChecked(False)
        a, b = self.fx.a['session_id'], self.fx.b['session_id']
        def reenter():
            ui.current_session_id = a
            ui._shop_card_menu_epoch += 1
            # Model a completed nested navigation: the highlighted row must
            # agree with the new page before its status can be displayed.
            with QSignalBlocker(ui.shop_list):
                for row in range(ui.shop_list.count()):
                    item = ui.shop_list.item(row)
                    if item.data(Qt.ItemDataRole.UserRole) == a:
                        ui.shop_list.setCurrentItem(item)
                        break
            ui._visible_auto_status_context = (a, ui._shop_card_menu_epoch, ui._reception_status_binding(a), 'A 已暂停')
            ui.pages.setCurrentWidget(ui.browsers[a])
            ui._sync_reception_status_summary()
            ui.auto_status_label.setText('B 旧状态')
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=reenter):
            ui._restore_auto_controls()
        self.assertEqual(ui.current_session_id, a)
        self.assertEqual(ui.reception_status_detail.text(), 'A 已暂停')
        self.assertNotEqual(ui.reception_status_detail.text(), 'B 旧状态')
        self.assertTrue(ui.reception_status_scroll.isVisible())

    def test_same_session_rebound_or_failed_binding_is_not_old_running_state(self):
        ui = self.ui
        sid = self.fx.b['session_id']
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=lambda: ui.auto_status_label.setText('原账号运行中')):
            ui._restore_auto_controls()
        self.assertEqual(ui.reception_status_detail.text(), '原账号运行中')
        original = ui.registry.get(sid)
        rebound = dict(original, user_id='different-account')
        with patch.object(ui.registry, 'get', return_value=rebound):
            ui.reception_status_toggle.setChecked(False)
            ui._sync_reception_status_summary()
        self.assertIn('待核验', ui.reception_status_detail.text())
        self.assertNotIn('运行中', ui.reception_status_detail.text())
        self.assertTrue(ui.reception_status_scroll.isVisible())
        with patch.object(ui.registry, 'get', side_effect=RuntimeError('unreadable')):
            ui._sync_reception_status_summary()
        self.assertIn('待核验', ui.reception_status_detail.text())

    def test_same_shop_nested_refresh_cannot_overwrite_newer_status(self):
        ui = self.ui
        calls = []
        def refresh():
            calls.append(1)
            if len(calls) == 1:
                ui._restore_auto_controls()
                ui.auto_status_label.setText('旧状态')
            else:
                ui.auto_status_label.setText('较新状态待核验')
        with patch.object(ui, '_restore_auto_controls_for_shop', side_effect=refresh):
            ui._restore_auto_controls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(ui.reception_status_detail.text(), '较新状态待核验')

    def test_collapse_keeps_page_draft_and_does_not_toggle_reception(self):
        ui = self.ui
        page = ui.pages.currentWidget()
        ui.source_text.setPlainText('问题草稿')
        ui.draft_text.setPlainText('回复草稿')
        with patch.object(ui.auto_controller, 'set_enabled') as enable:
            self.assertTrue(ui.reception_status_detail.isVisible())
            ui.reception_status_toggle.click()
            self.assertTrue(ui.reception_status_detail.isVisible())
            self.assertFalse(ui.reception_pending_toggle.isVisible())
            ui.reception_status_toggle.click()
            self.assertTrue(ui.reception_status_detail.isVisible())
            self.assertTrue(ui.reception_pending_toggle.isVisible())
            enable.assert_not_called()
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.source_text.toPlainText(), '问题草稿')
        self.assertEqual(ui.draft_text.toPlainText(), '回复草稿')
        self.assertGreater(ui.shop_list.viewport().height(), 100)


if __name__ == '__main__':
    unittest.main()
