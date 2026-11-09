"""UI status must not turn old events or generic in-flight work into model claims."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication
import tests.test_reception_store_wiring as wiring
from ui.native_reception import NativeReceptionUI


class ReceptionInflightStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.case = wiring.ReceptionStoreWiringTests(
            methodName='test_unknown_or_unverified_receive_state_stays_visible')
        self.case.app = self.app
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.ui = self.case.ui
        self.sid = self.case.sid
        self.controller = self.case.bundle.controller
        self.runtime = self.case.bundle.runtime
        self.source = self.case.bundle.source
        self.state = {'enabled': True, 'ready': True, 'phase': 'RUNNING',
                      'focus_pending': False, 'in_flight': False}
        self.runtime.states[self.sid] = self.state
        self.case.ready()

    def label(self):
        return self.ui.auto_status_label.text()

    def test_focus_and_generic_inflight_are_distinct(self):
        self.state.update(focus_pending=True, in_flight=True)
        self.runtime.status_changed.emit(self.sid, self.state)
        self.assertIn('正在核对客户会话', self.label())
        self.assertNotIn('正在生成', self.label())
        self.assertNotIn('正在发送', self.label())
        self.state['focus_pending'] = False
        self.runtime.status_changed.emit(self.sid, self.state)
        self.assertIn('消息处理中', self.label())
        self.assertNotIn('正在生成', self.label())
        self.assertNotIn('正在发送', self.label())

    def test_generating_event_is_not_freshness_proof(self):
        self.state['in_flight'] = True
        self.controller.status_changed.emit(self.sid, 'GENERATING', 'synthetic')
        self.assertIn('消息处理中', self.label())
        self.state['in_flight'] = False
        self.runtime.status_changed.emit(self.sid, self.state)
        self.assertNotIn('消息处理中', self.label())
        self.assertNotIn('正在生成', self.label())
        self.assertNotIn('已获平台确认', self.label())

    def test_other_store_event_does_not_overwrite_current_state(self):
        self.runtime.status_changed.emit(self.sid, self.state)
        before = self.label()
        self.controller.status_changed.emit('other-store', 'GENERATING', 'synthetic')
        self.assertEqual(self.ui.current_session_id, self.sid)
        self.assertEqual(self.label(), before)

    def test_receive_warning_and_unknown_send_remain_visible(self):
        self.state['in_flight'] = True
        self.controller.uncertain = True
        with patch.object(self.source, 'metadata', return_value={'receive_result_unverified': True}):
            self.controller.status_changed.emit(self.sid, 'SENT_UNVERIFIED', 'synthetic')
            self.assertIn('接收结果待核验', self.label())
            self.assertIn('操作结果待核验', self.label())
            self.assertIn('核对平台，避免重复发送', self.label())
            self.assertNotIn('已获平台确认', self.label())

    def test_receipt_pending_outranks_generic_inflight(self):
        fleet = SimpleNamespace(store_metadata=lambda _sid: {
            'phase': 'RUNNING', 'enabled': True, 'ready': True, 'dispatch_pending': True})
        self.state['in_flight'] = True
        with patch.object(self.ui, 'fleet', fleet), \
             patch.object(self.ui, '_refresh_pilot_controls'), \
             patch.object(self.source, 'metadata', return_value={'receive_result_unverified': True}):
            self.controller.status_changed.emit(self.sid, 'GENERATING', 'synthetic')
            self.assertIn('接收结果待核验', self.label())
            self.assertIn('等待平台回执', self.label())
            self.assertIn('尚未确认送达', self.label())
            self.assertNotIn('已获平台确认', self.label())

    def test_read_only_hides_only_matching_old_generating_text(self):
        capability = {'mode': 'read_only', 'can_send': False, 'can_observe': True}
        with patch.object(self.ui, '_auto_capability', return_value=capability):
            self.controller.status_changed.emit(self.sid, 'GENERATING', '过期的生成提示')
            self.assertNotIn('过期的生成提示', self.label())
            self.controller.status_changed.emit(self.sid, 'DIAGNOSTIC', '后续人工告警')
            self.assertIn('后续人工告警', self.label())

    def test_no_store_runtime_keeps_newer_different_warning(self):
        capability = {'mode': 'send', 'can_send': True, 'can_observe': True}
        with patch.object(self.ui, 'store_runtime', None), \
             patch.object(self.ui, '_auto_capability', return_value=capability):
            self.controller.status_changed.emit(self.sid, 'GENERATING', '过期的生成提示')
            self.assertNotIn('过期的生成提示', self.label())
            self.controller.status_changed.emit(self.sid, 'DIAGNOSTIC', '后续人工告警')
            self.assertIn('后续人工告警', self.label())

    def test_generic_fleet_inflight_is_neutral_and_receipts_keep_priority(self):
        running = {'enabled': True, 'in_flight': True}
        paused = {'enabled': False, 'in_flight': True}
        for state in (running, paused):
            text = NativeReceptionUI._fleet_store_text(state)
            self.assertIn('消息处理', text)
            self.assertIn('核对平台，避免重复发送', text)
            self.assertNotIn('正在发送', text)
            self.assertNotIn('已获平台确认', text)
        pending = NativeReceptionUI._fleet_store_text(dict(running, dispatch_pending=True))
        self.assertIn('等待平台回执', pending)
        self.assertIn('尚未确认送达', pending)
        unknown = NativeReceptionUI._fleet_store_text(dict(running, phase='SEND_UNVERIFIED',
                                                            dispatch_pending=True))
        self.assertIn('待核验', unknown)
        self.assertIn('核对平台，避免重复发送', unknown)
        self.assertNotIn('已获平台确认', unknown)


if __name__ == '__main__':
    unittest.main()
