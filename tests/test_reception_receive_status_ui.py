import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from ui import native_reception as native
from ui import reception_shop_manager as manager
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget, QPushButton
from core.embedded_sessions import EmbeddedSessionRegistry

class Browser(QWidget):
    page_state = pyqtSignal(str, str)
    page_title = pyqtSignal(str)
    avatar_ready = pyqtSignal(str, str)
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.current_route_kind = 'chat_url'
        self._disposed = False
    def open(self):
        self.page_state.emit('ready', 'ready')
    def dispose(self):
        self._disposed = True

class Source(QObject):
    capability_changed = pyqtSignal(str)
    def __init__(self):
        super().__init__()
        self.rows = {}
        self.fails = set()
    def metadata(self, sid):
        if sid in self.fails:
            raise RuntimeError('synthetic')
        return {'receive_result_unverified': self.rows.get(sid, False)}

class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.reg = EmbeddedSessionRegistry(Path(self.temp.name) / 'sessions.json')
        self.a = self.reg.create('pinduoduo', 'PDD synthetic A')
        self.b = self.reg.create('pinduoduo', 'PDD synthetic B')
        self.sid = self.a['session_id']
        self.other = self.b['session_id']
        self.ui = native.NativeReceptionUI(registry=self.reg, browser_factory=Browser,
            enable_auto_reply=False, enable_identity_probe=False)
        self.ui.open_session(self.sid)
        self.assertEqual(self.ui.current_session_id, self.sid, self.ui.status.text())
        self.ui.source_text.setPlainText('source draft')
        self.ui.draft_text.setPlainText('reply draft')
        self.source = Source()
        self.ui.store_source = self.source
        self.source.capability_changed.connect(self.ui._store_source_changed)
        self.ui.store_runtime = SimpleNamespace(metadata=lambda sid: {
            'enabled': False, 'ready': False, 'phase': 'PAUSED', 'reason': 'SOURCE_OR_PAGE_NOT_READY'})
        self.rows = {sid: {'enabled': False, 'ready': False, 'requested': False,
            'desired': False, 'phase': 'PAUSED', 'reason': 'SOURCE_OR_PAGE_NOT_READY',
            'preflight_ready': True} for sid in (self.sid, self.other)}
        self.enable = Mock()
        self.pause = Mock()
        self.ui.fleet = SimpleNamespace(store_metadata=lambda sid: dict(self.rows[sid]),
            desired=lambda sid: False, set_enabled=self.enable, pause=self.pause,
            pdd=SimpleNamespace(backend_session_binding=lambda sid: None, metadata=lambda sid: {}),
            metadata=lambda: {'ready': 0, 'preparing': 0, 'checking': 0, 'total': 2,
                              'reconnecting': 0, 'stores': dict(self.rows)})
        self.ui.auto_controller = SimpleNamespace(is_enabled=lambda sid: False,
            has_unverified_dispatch=lambda sid: False,
            capability=lambda sid: {'mode': 'unavailable', 'can_observe': False, 'can_send': False})
        self.ui._store_factory_requested = True
        self.ui.refresh_sessions()
        self.table = manager.ReceptionShopManagerUI(self.ui)
        self.table.refresh_timer.stop()
        # Automatic table updates belong to the visible management page.
        # Keep the real signal/timer path under test, with its page displayed.
        self.table.show()
        self.app.processEvents()
        self.ui._restore_auto_controls()

    def tearDown(self):
        self.table.close()
        self.ui.store_source = self.ui.store_runtime = self.ui.fleet = self.ui.auto_controller = None
        self.ui.close()
        self.ui.deleteLater()
        self.table.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def card_text(self, sid):
        for i in range(self.ui.shop_list.count()):
            item = self.ui.shop_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == sid:
                card = self.ui.shop_list.itemWidget(item)
                return card.findChild(QPushButton, 'receptionCardState').text()
        self.fail('store card missing')

    def row_text(self, sid):
        for i in range(self.table.table.rowCount()):
            if self.table.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == sid:
                return self.table.table.item(i, 3).text()
        self.fail('store row missing')

    def emit_and_wait(self, sid):
        self.source.capability_changed.emit(sid)
        # A prior Qt exit event can end one qWait early when suites are
        # combined. Wait for both actual coalesced refresh timers, bounded.
        deadline = time.monotonic() + 5.0
        while (self.ui._refresh_timer.isActive() or self.table.source_refresh_timer.isActive()) and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertFalse(self.ui._refresh_timer.isActive(), 'shop refresh did not complete')
        self.assertFalse(self.table.source_refresh_timer.isActive(), 'table refresh did not complete')

    def assert_preserved(self):
        self.assertEqual(self.ui.current_session_id, self.sid)
        self.assertEqual(self.ui.source_text.toPlainText(), 'source draft')
        self.assertEqual(self.ui.draft_text.toPlainText(), 'reply draft')
        self.enable.assert_not_called()
        self.pause.assert_not_called()

    def test_hidden_manager_reads_receive_warning_when_shown_again(self):
        self.table.hide()
        self.app.processEvents()
        self.source.rows[self.sid] = True
        self.emit_and_wait(self.sid)
        self.assertEqual(self.card_text(self.sid), '接收待核验')
        self.table.show()
        self.app.processEvents()
        self.assertIn('接收结果待核验', self.row_text(self.sid))
        self.assertNotIn('接收结果待核验', self.row_text(self.other))
        self.assert_preserved()

    def test_signal_refreshes_current_card_and_real_table_with_other_shop_unchanged(self):
        self.source.rows[self.sid] = True
        self.emit_and_wait(self.sid)
        self.assertIn('接收结果待核验', self.ui.auto_status_label.text())
        self.assertEqual(self.card_text(self.sid), '接收待核验')
        self.assertIn('接收结果待核验', self.row_text(self.sid))
        self.assertIn('提示消失不代表消息完整', self.row_text(self.sid))
        self.assertNotIn('仅保留至本次软件关闭', self.row_text(self.sid))
        self.assertNotIn('接收结果待核验', self.row_text(self.other))
        self.assertNotEqual(self.card_text(self.other), '接收待核验')
        self.assert_preserved()

    def test_read_failure_and_send_unknown_remain_separate(self):
        self.source.fails.add(self.sid)
        self.rows[self.sid].update(phase='STOP_UNVERIFIED', stop_unverified=True, reason='DELIVERY_UNVERIFIED')
        self.emit_and_wait(self.sid)
        self.assertIn('接收状态暂不可读取', self.ui.auto_status_label.text())
        self.assertIn('发送结果待核验，停止状态也待核验', self.ui.auto_status_label.text())
        self.assertIn('接收状态暂不可读取', self.row_text(self.sid))
        self.assertIn('发送结果待核验，停止状态也待核验', self.row_text(self.sid))
        self.assert_preserved()

    def test_no_runtime_no_invented_warning(self):
        self.source.rows[self.sid] = True
        self.ui.store_runtime = None
        self.emit_and_wait(self.sid)
        self.assertNotIn('接收结果待核验', self.row_text(self.sid))
        self.assertNotEqual(self.card_text(self.sid), '接收待核验')
        self.assert_preserved()

    def test_receive_warning_explains_known_poll_failure(self):
        for check, detail in (
            ('native_source_callback_timeout', '轮询回调超时'),
            ('native_source_poll_renderer_rejected', '轮询被平台页面拒绝'),
        ):
            with self.subTest(check=check):
                self.source.metadata = lambda sid: {
                    'receive_result_unverified': sid == self.sid,
                    'last_source_failure': {'action': 'poll', 'check': check},
                }
                warning = self.ui._receive_display_warning(self.sid)
                self.assertIn(detail, warning)
                self.assertIn('接收结果待核验', warning)

    def test_receive_warning_distinguishes_a_listener_that_did_not_start(self):
        self.source.metadata = lambda sid: {
            "receive_result_unverified": sid == self.sid,
            "phase": "BLOCKED", "cleanup_confirmed": False,
            "last_source_failure": {"action": "poll", "check": "native_source_poll_renderer_rejected",
                                    "diagnostics": ["INGRESS_NOT_STARTED"]},
        }
        warning = self.ui._receive_display_warning(self.sid)
        self.assertIn("当前页面的消息监听尚未启动", warning)
        self.assertIn("原接收连接清理尚未确认", warning)
        self.assertIn("请检查平台待回复", warning)

    def test_receive_warning_explains_unverified_stop_result(self):
        self.source.metadata = lambda sid: {
            "receive_result_unverified": sid == self.sid,
            "receive_unverified_cause": "RECEIVE_MARK_RECEIVED",
            "receive_unverified_detail": {"action": "stop", "check": "native_source_result_unverified"},
        }
        warning = self.ui._receive_display_warning(self.sid)
        self.assertIn("停止接收时返回的消息源状态无法核对", warning)
        self.assertIn("请检查平台待回复", warning)

    def test_confirmed_cleanup_does_not_clear_receive_warning(self):
        self.source.metadata = lambda sid: {
            'receive_result_unverified': sid == self.sid,
            'phase': 'BLOCKED', 'cleanup_confirmed': True,
            'receive_unverified_cause': 'RECEIVE_MARK_RETIRE',
            'receive_unverified_detail': {'action': 'stop', 'check': 'cleanup_scope_unverified'},
        }
        warning = self.ui._receive_display_warning(self.sid)
        self.assertIn('停止旧连接时无法核对原接待范围', warning)
        self.assertIn('原接收连接已清理，新接收仍待核验', warning)
        self.assertIn('请检查平台待回复', warning)

    def test_unconfirmed_cleanup_is_visible_while_reception_prepares(self):
        from ui.reception_status_reporter import reception_status_category

        self.source.metadata = lambda sid: {
            "ready": False, "reason": "CLEANUP_UNCONFIRMED",
        }
        warning = self.ui._receive_display_warning(self.sid)
        self.assertIn("旧接收连接清理待核验", warning)
        self.assertEqual(
            reception_status_category(
                {"phase": "PREPARING", "reason": "LOGIN_AND_SOURCE_CHECK", "enabled": False, "ready": False},
                {"session_id": self.sid},
                receive_warning=self.ui._receive_display_warning,
            ),
            "attention",
        )

    def test_invalid_receive_flag_is_not_treated_as_ready(self):
        self.source.rows[self.sid] = 'invalid'
        self.emit_and_wait(self.sid)
        self.assertIn('接收状态暂不可读取', self.ui.auto_status_label.text())
        self.assertIn('接收状态暂不可读取', self.row_text(self.sid))
        self.assertEqual(self.card_text(self.sid), '接收状态未知')
        self.assert_preserved()

    def test_previous_unreadable_receive_status_remains_visible_after_source_recovers(self):
        self.ui.store_runtime.metadata = lambda sid: {
            'enabled': False, 'ready': False, 'phase': 'PAUSED',
            'reason': 'SOURCE_STATUS_UNVERIFIED' if sid == self.sid else 'NOT_ENABLED'}
        self.emit_and_wait(self.sid)
        for value in (self.ui.auto_status_label.text(), self.row_text(self.sid)):
            self.assertIn('接收状态读取失败', value)
            self.assertIn('已暂停', value)
        self.assertNotIn('接收状态读取失败', self.row_text(self.other))
        self.assert_preserved()

    def test_start_rejection_is_visible_only_for_current_failed_start(self):
        state = {"enabled": False, "ready": False, "phase": "PAUSED", "reason": "SOURCE_START_REJECTED"}
        self.ui.store_runtime.metadata = lambda sid: state if sid == self.sid else {}
        read_source = self.source.metadata
        self.source.metadata = lambda sid: (
            {"ready": True, "phase": "READY", "start_rejection": "SOURCE_START_BUSY"}
            if sid == self.sid else read_source(sid))
        self.emit_and_wait(self.sid)
        for text in (self.ui.auto_status_label.text(), self.row_text(self.sid)):
            self.assertIn("消息源已有运行或待完成的请求", text)
        self.assertNotIn("待完成的请求", self.row_text(self.other))

        state.update(enabled=True, ready=True, phase="RUNNING", reason="BASELINE_READY")
        self.emit_and_wait(self.sid)
        for text in (self.ui.auto_status_label.text(), self.row_text(self.sid)):
            self.assertNotIn("待完成的请求", text)
        self.assert_preserved()

    def test_previous_unreadable_status_preserves_send_unknown(self):
        self.ui.store_runtime.metadata = lambda sid: {
            'enabled': False, 'ready': False, 'phase': 'PAUSED', 'reason': 'SOURCE_STATUS_UNVERIFIED'}
        self.rows[self.sid].update(phase='STOP_UNVERIFIED', stop_unverified=True, reason='DELIVERY_UNVERIFIED')
        self.emit_and_wait(self.sid)
        for value in (self.ui.auto_status_label.text(), self.row_text(self.sid)):
            self.assertIn('接收状态读取失败', value)
            self.assertIn('发送结果待核验，停止状态也待核验', value)
        self.assert_preserved()

    def test_old_reason_is_not_shown_as_paused_when_run_is_enabled(self):
        self.ui.store_runtime.metadata = lambda sid: {
            'enabled': True, 'ready': True, 'phase': 'RUNNING', 'reason': 'SOURCE_STATUS_UNVERIFIED'}
        self.assertNotIn('接收状态读取失败', self.ui._receive_display_warning(self.sid))
        self.assert_preserved()

    def test_receive_unknown_and_send_unknown_are_both_visible(self):
        self.source.rows[self.sid] = True
        self.rows[self.sid].update(phase='STOP_UNVERIFIED', stop_unverified=True, reason='DELIVERY_UNVERIFIED')
        self.emit_and_wait(self.sid)
        for value in (self.ui.auto_status_label.text(), self.row_text(self.sid)):
            self.assertIn('接收结果待核验', value)
            self.assertIn('发送结果待核验，停止状态也待核验', value)
        self.assertEqual(self.card_text(self.sid), '结果待核验')
        self.assert_preserved()

    def test_receive_unknown_does_not_hide_current_shop_reconnect(self):
        self.source.rows[self.sid] = True
        self.rows[self.sid].update(phase="RECONNECTING", ready=False)
        self.emit_and_wait(self.sid)
        for value in (self.ui.auto_status_label.text(), self.row_text(self.sid)):
            self.assertIn("接收结果待核验", value)
            self.assertIn("正在重连", value)
        self.assertEqual(self.card_text(self.sid), "重连中")
        self.assert_preserved()

    def test_receive_unknown_does_not_hide_pending_receipt(self):
        self.source.rows[self.sid] = True
        self.rows[self.sid].update(dispatch_pending=True)
        self.emit_and_wait(self.sid)
        for value in (self.ui.auto_status_label.text(), self.row_text(self.sid)):
            self.assertIn('接收结果待核验', value)
            self.assertIn('等待平台回执', value)
        self.assertEqual(self.card_text(self.sid), '等待平台回执')
        self.assert_preserved()

    def test_preparing_sidebar_distinguishes_page_error_and_source_setup(self):
        self.rows[self.sid].update(phase="PREPARING", reason="LOGIN_AND_SOURCE_CHECK", enabled=False, ready=False)
        for state, expected in (("loading", "接待页加载中"), ("error", "接待页加载失败"),
                                ("ready", "正在核对账号、建立本店消息监听")):
            with self.subTest(state=state):
                self.ui.page_states[self.sid] = (state, "")
                self.emit_and_wait(self.sid)
                self.assertEqual(self.card_text(self.sid), "接待准备中")
                self.assertIn(expected, self.row_text(self.sid))
        self.assert_preserved()

    def test_backend_task_badge_shows_processing_before_a_receipt_is_known(self):
        self.rows[self.sid].update(dispatch_pending=True, reason="BACKEND_DELIVERY_PENDING")
        self.emit_and_wait(self.sid)
        self.assertEqual(self.card_text(self.sid), "处理中")
        self.assertIn("本轮接待任务处理中", self.row_text(self.sid))
        self.assertNotIn("等待平台回执", self.row_text(self.sid))
        self.assert_preserved()

    def test_receive_unknown_does_not_hide_store_delivery_guard(self):
        self.source.rows[self.sid] = True
        self.rows[self.sid].update(phase='BLOCKED', reason='STORE_DELIVERY_UNVERIFIED')
        self.emit_and_wait(self.sid)
        for value in (self.ui.auto_status_label.text(), self.row_text(self.sid)):
            self.assertIn('接收结果待核验', value)
            self.assertIn('发送结果待核验', value)
        for i in range(self.ui.shop_list.count()):
            item = self.ui.shop_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == self.sid:
                self.assertIn('接收结果待核验', item.data(Qt.ItemDataRole.AccessibleTextRole))
                self.assertIn('发送结果待核验', item.data(Qt.ItemDataRole.AccessibleTextRole))
                break
        else:
            self.fail('store card missing')
        self.assert_preserved()

if __name__ == '__main__':
    unittest.main(verbosity=2)
