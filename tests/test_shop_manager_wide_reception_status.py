"""Wide rows show only bound, consistently read reception status."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication, QCheckBox, QLabel

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class WideReceptionStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / 'sessions.json')
        self.a = self.registry.create('douyin', '店 A')
        self.b = self.registry.create('pinduoduo', '店 B')
        for item, platform, shop in ((self.a, 'douyin', 'a'), (self.b, 'pinduoduo', 'b')):
            self.registry.bind_verified_identity(item['session_id'],
                {'success': True, 'platform': platform, 'shop_id': shop, 'user_id': 'operator'})
        self.states = {
            self.a['session_id']: {'phase': 'RUNNING', 'enabled': True, 'ready': True, 'reason': ''},
            self.b['session_id']: {'phase': 'BLOCKED', 'enabled': False, 'ready': False, 'reason': 'BLOCKED'},
        }
        self.warnings = {}
        self.host = FakeNativeHost(self.registry)
        self.host._session_flags = lambda session: {'verified': True}
        self.host._fleet_store_text = lambda state: ('运行中' if state.get('phase') == 'RUNNING' else '接待受阻')
        self.host._preserve_delivery_status = lambda state: False
        self.host._receive_display_text = lambda sid, base, preserve=False: self.warnings.get(sid, '') or base
        self.host.fleet = SimpleNamespace(store_metadata=lambda sid: dict(self.states[sid]),
            metadata=lambda: {'ready': 1, 'preparing': 0, 'source_ready': 1, 'total': 2},
            set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.ui = ReceptionShopManagerUI(self.host)
        self.ui.refresh_timer.stop()
        self.ui.resize(1100, 700)
        self.ui.show()
        self.app.processEvents()
        self.ui.refresh_sessions()
        self.app.processEvents()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def row(self, sid):
        return next(i for i in range(self.ui.table.rowCount())
                    if self.ui.table.item(i, 0).data(256) == sid)

    def label(self, sid):
        return self.ui.table.cellWidget(self.row(sid), 1).findChild(QLabel, 'wide-shop-reception-status')

    def test_each_shop_status_is_visible_with_complete_tooltip(self):
        self.assertTrue(self.label(self.a['session_id']).isVisible())
        self.assertIn('运行中', self.label(self.a['session_id']).toolTip())
        self.assertIn('接待受阻', self.label(self.b['session_id']).toolTip())
        self.assertIn('最近一次读取', self.label(self.b['session_id']).toolTip())
        self.assertNotIn('已送达', self.label(self.a['session_id']).toolTip())

    def test_receive_warning_keeps_reconnecting_state_visible(self):
        sid = self.a["session_id"]
        self.states[sid].update(phase="RECONNECTING", reconnecting=True, ready=False)
        self.host._fleet_store_text = lambda state: (
            "正在重连" if state.get("reconnecting") else "接待受阻"
        )
        self.host._receive_display_text = lambda target, base, preserve=False: (
            "收消息异常" + (f"；{base}" if preserve else "") if target == sid else base
        )
        self.ui.refresh_sessions()
        self.assertIn("收消息异常；正在重连", self.label(sid).toolTip())
        self.assertIn("接待受阻", self.label(self.b["session_id"]).toolTip())
        self.ui.table.selectRow(self.row(sid))
        self.ui.resize(480, 650)
        self.app.processEvents()
        compact = self.ui.table.cellWidget(self.row(sid), 1).findChild(QLabel, "compact-shop-status")
        self.assertTrue(compact.isVisible())
        self.assertIn("收消息异常；正在重连", compact.toolTip())
        self.assertEqual(self.ui._selected_sid(), sid)
        self.ui.resize(1100, 700)
        self.app.processEvents()
        self.assertTrue(self.label(sid).isVisible())
        self.assertIn("收消息异常；正在重连", self.label(sid).toolTip())

    def test_long_status_keeps_full_accessible_text(self):
        sid = self.a['session_id']
        long_text = '本轮回复等待平台回执，尚未确认送达，请勿重复发送'
        self.host._fleet_store_text = lambda state: long_text
        self.ui.refresh_sessions()
        label = self.label(sid)
        self.assertIn(long_text, label.toolTip())
        self.assertIn(long_text, label.accessibleName())
        self.assertLess(label.fontMetrics().horizontalAdvance(label.text()), label.width() + 1)

    def test_failed_read_hides_old_status_and_recovers(self):
        sid = self.a['session_id']
        with patch.object(self.registry, 'list_sessions', side_effect=RuntimeError('unavailable')):
            self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(sid).toolTip())
        self.assertNotIn('运行中', self.label(sid).toolTip())
        self.ui.refresh_sessions()
        self.assertIn('运行中', self.label(sid).toolTip())

    def test_compact_refresh_error_retires_visible_status_until_read_recovers(self):
        sid = self.a['session_id']
        self.ui.table.selectRow(self.row(sid))
        self.ui.resize(480, 650)
        self.app.processEvents()

        def status_label():
            return self.ui.table.cellWidget(self.row(sid), 1).findChild(QLabel, 'compact-shop-status')

        self.assertTrue(status_label().isVisible())
        self.assertIn('运行中', status_label().toolTip())
        with patch.object(self.registry, 'list_sessions', side_effect=OSError('unavailable')):
            self.ui.refresh_sessions()
        self.assertIn('状态待核验', status_label().text())
        self.assertNotIn('运行中', status_label().toolTip())
        self.assertNotIn('运行中', status_label().accessibleDescription())

        self.ui.refresh_sessions()
        self.assertIn('运行中', status_label().toolTip())
        self.assertEqual(self.ui._selected_sid(), sid)
        self.host.fleet.set_enabled.assert_not_called()

    def test_no_fleet_or_invalid_fields_do_not_become_reception_status(self):
        self.host.fleet = None
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(self.a['session_id']).toolTip())
        self.host.fleet = SimpleNamespace(store_metadata=lambda sid: {'desired': True},
            metadata=lambda: {'ready': 0, 'preparing': 0, 'source_ready': 0, 'total': 2},
            set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(self.a['session_id']).toolTip())

    def test_changed_fleet_state_during_refresh_is_unknown(self):
        sid = self.a['session_id']
        old = dict(self.states[sid])
        changed = {'phase': 'BLOCKED', 'enabled': False, 'ready': False, 'reason': 'BLOCKED'}
        calls = {'n': 0}
        def get_state(target):
            if target == sid:
                calls['n'] += 1
                return dict(old if calls['n'] == 1 else changed)
            return dict(self.states[target])
        self.host.fleet.store_metadata = get_state
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(sid).toolTip())
        self.assertNotIn('运行中', self.label(sid).toolTip())

    def test_changed_source_warning_during_refresh_is_unknown(self):
        sid = self.a['session_id']
        calls = {'n': 0}
        def display(target, base, preserve=False):
            if target == sid:
                calls['n'] += 1
                return base if calls['n'] == 1 else '消息接收结果待核验'
            return base
        self.host._receive_display_text = display
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(sid).toolTip())
        self.assertNotIn('运行中', self.label(sid).toolTip())

    def test_rebinding_during_metadata_read_is_unknown(self):
        sid = self.a['session_id']
        fired = {'value': False}
        def get_state(target):
            if target == sid and not fired['value']:
                fired['value'] = True
                self.registry.bind_verified_identity(sid,
                    {'success': True, 'platform': 'douyin', 'shop_id': 'new-a', 'user_id': 'operator'})
            return dict(self.states[target])
        self.host.fleet.store_metadata = get_state
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(sid).toolTip())
        self.assertNotIn('运行中', self.label(sid).toolTip())

    def test_identity_mismatch_and_login_page_hide_old_running_state(self):
        sid = self.a['session_id']
        self.host.account_states[sid] = 'mismatch'
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(sid).toolTip())
        self.host.account_states[sid] = 'verified'
        self.host.page_states[sid] = ('ready', '')
        self.host.browsers[sid] = SimpleNamespace(current_route_kind='login')
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(sid).toolTip())

    def test_compact_and_switch_details_reject_running_status_after_account_mismatch(self):
        sid = self.a['session_id']
        self.ui.table.selectRow(self.row(sid))
        self.ui.resize(480, 650)
        self.app.processEvents()
        self.host.account_states[sid] = 'mismatch'
        self.ui.refresh_sessions()

        row = self.row(sid)
        compact = self.ui.table.cellWidget(row, 1).findChild(QLabel, 'compact-shop-status')
        self.assertIn('状态待核验', compact.toolTip())
        self.assertNotIn('运行中', compact.accessibleDescription())
        self.assertNotIn('运行中', self.ui.table.item(row, 3).toolTip())
        switch = self.ui.table.cellWidget(row, 3).findChild(QCheckBox)
        self.assertNotIn('运行中', switch.toolTip())
        self.assertEqual(self.ui._selected_sid(), sid)
        self.host.fleet.set_enabled.assert_not_called()

    def test_saved_startup_login_and_manual_pause_have_distinct_status(self):
        from ui.native_reception import NativeReceptionUI

        sid = self.a['session_id']
        self.registry.set_reply_policy(sid, auto_reply_enabled=True)
        self.host._fleet_store_text = NativeReceptionUI._fleet_store_text
        self.host._preserve_delivery_status = NativeReceptionUI._preserve_delivery_status
        self.host._session_flags = lambda session: {'verified': False}
        self.ui.table.selectRow(self.row(sid))

        cases = (
            ('OFF', 'NOT_ENABLED', 'not_opened', '已保存开启偏好'),
            ('PREPARING', 'LOGIN_AND_SOURCE_CHECK', 'chat_url', '正在核对账号'),
            ('BLOCKED', 'LOGIN_REQUIRED', 'login', '等待平台登录核验'),
            ('PAUSED', 'EXPLICIT_PAUSE', 'login', '本店接待已暂停'),
        )
        for phase, reason, route, expected in cases:
            with self.subTest(phase=phase):
                self.states[sid] = {'phase': phase, 'reason': reason, 'enabled': False, 'ready': False}
                self.host.browsers[sid] = SimpleNamespace(current_route_kind=route)
                self.host.page_states[sid] = ('not_opened' if route == 'not_opened' else 'ready', '')
                self.ui.refresh_sessions()
                compact = self.ui.table.cellWidget(self.row(sid), 1).findChild(QLabel, 'compact-shop-status')
                for label in (self.label(sid), compact):
                    self.assertIn(expected, label.toolTip())
                    self.assertNotIn('运行中', label.accessibleName())
                self.assertEqual(self.ui._selected_sid(), sid)
        self.host.fleet.set_enabled.assert_not_called()
        self.host.fleet.pause.assert_not_called()

    def test_unverified_account_hides_running_state(self):
        sid = self.a['session_id']
        self.host._session_flags = lambda session: {'verified': None}
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(sid).toolTip())
        self.assertNotIn('运行中', self.label(sid).toolTip())

    def test_account_changes_during_source_read_hide_running_state(self):
        sid = self.a['session_id']
        calls = {'n': 0}
        def display(target, base, preserve=False):
            if target == sid:
                calls['n'] += 1
                if calls['n'] == 2:
                    self.host.account_states[sid] = 'mismatch'
            return base
        self.host._receive_display_text = display
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.assertIn('状态待核验', self.label(sid).toolTip())
        self.assertNotIn('运行中', self.label(sid).toolTip())

    def test_persistent_inconsistent_source_keeps_widgets_and_recovers(self):
        sid = self.a['session_id']
        calls = {'n': 0}
        def display(target, base, preserve=False):
            if target == sid:
                calls['n'] += 1
                return base if calls['n'] % 2 else '消息接收结果待核验'
            return base
        self.host._receive_display_text = display
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        box = self.ui.table.cellWidget(self.row(sid), 1)
        switch_box = self.ui.table.cellWidget(self.row(sid), 3)
        self.ui.table.selectRow(self.row(sid))
        for _ in range(3):
            self.ui.refresh_sessions()
            self.assertIs(box, self.ui.table.cellWidget(self.row(sid), 1))
            self.assertIs(switch_box, self.ui.table.cellWidget(self.row(sid), 3))
            self.assertEqual(self.ui._selected_sid(), sid)
            self.assertIn('状态待核验', self.label(sid).toolTip())
        self.host._receive_display_text = lambda target, base, preserve=False: base
        self.ui.refresh_sessions()
        self.assertIn('运行中', self.label(sid).toolTip())
        self.assertIs(box, self.ui.table.cellWidget(self.row(sid), 1))

    def test_transient_missing_registry_row_recovers_without_snapshot_change(self):
        sid = self.a['session_id']
        original_get = self.registry.get
        missed = {'value': False}
        def get(target):
            if target == sid and not missed['value']:
                missed['value'] = True
                return None
            return original_get(target)
        self.ui._row_snapshot = None
        with patch.object(self.registry, 'get', side_effect=get):
            self.ui.refresh_sessions()
        self.assertIsNone(self.ui.table.cellWidget(self.row(sid), 1))
        self.ui.refresh_sessions()
        self.assertIsNotNone(self.ui.table.cellWidget(self.row(sid), 1))
        self.assertIn('运行中', self.label(sid).toolTip())

    def test_missing_row_recovery_does_not_cross_bind_after_nested_filter(self):
        sid = self.a['session_id']
        self.ui.table.removeCellWidget(self.row(sid), 1)
        original_get = self.registry.get
        fired = {'value': False}
        def get(target):
            if target == sid and not fired['value']:
                fired['value'] = True
                self.ui.search_edit.setText('店 B')
                self.ui.refresh_sessions()
            return original_get(target)
        with patch.object(self.registry, 'get', side_effect=get):
            self.ui.refresh_sessions()
        self.assertTrue(fired['value'])
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(256), self.b['session_id'])
        self.assertIn('接待受阻', self.label(self.b['session_id']).toolTip())
        self.assertNotIn('运行中', self.label(self.b['session_id']).toolTip())

    def test_nested_filter_while_replacing_widget_does_not_cross_bind(self):
        sid = self.a['session_id']
        original_set = self.ui.table.setCellWidget
        fired = {'value': False}
        def set_widget(row, column, widget):
            original_set(row, column, widget)
            item = self.ui.table.item(row, 0)
            if (not fired['value'] and column == 1 and item is not None
                    and item.data(256) == sid):
                fired['value'] = True
                self.ui.search_edit.setText('店 B')
                self.ui.refresh_sessions()
        self.ui._row_snapshot = None
        with patch.object(self.ui.table, 'setCellWidget', side_effect=set_widget):
            self.ui.refresh_sessions()
        self.assertTrue(fired['value'])
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(256), self.b['session_id'])
        self.assertIn('接待受阻', self.label(self.b['session_id']).toolTip())
        self.assertNotIn('运行中', self.label(self.b['session_id']).toolTip())

    def test_nested_refresh_does_not_restore_old_running_status(self):
        sid = self.a['session_id']
        fired = {'value': False}
        def get_state(target):
            if target == sid and not fired['value']:
                fired['value'] = True
                old = dict(self.states[sid])
                self.states[sid] = {'phase': 'BLOCKED', 'enabled': False, 'ready': False, 'reason': 'BLOCKED'}
                self.ui.refresh_sessions()
                return old
            return dict(self.states[target])
        self.host.fleet.store_metadata = get_state
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.assertIn('接待受阻', self.label(sid).toolTip())
        self.assertNotIn('运行中', self.label(sid).toolTip())

    def test_compact_layout_retains_original_status_and_selection(self):
        sid = self.b['session_id']
        self.ui.table.selectRow(self.row(sid))
        self.ui.resize(480, 650)
        self.app.processEvents()
        self.assertFalse(self.label(sid).isVisible())
        compact = self.ui.table.cellWidget(self.row(sid), 1).findChild(QLabel, 'compact-shop-status')
        self.assertTrue(compact.isVisible())
        self.assertIn('接待受阻', compact.toolTip())
        self.assertEqual(self.ui._selected_sid(), sid)
        self.ui.resize(1100, 700)
        self.app.processEvents()
        self.assertTrue(self.label(sid).isVisible())
        self.assertEqual(self.ui._selected_sid(), sid)


if __name__ == '__main__':
    unittest.main()
