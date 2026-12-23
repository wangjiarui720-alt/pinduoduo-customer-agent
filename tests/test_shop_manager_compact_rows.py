"""Compact shop rows retain identity and do not misrepresent reception state."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QCheckBox

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopManagerCompactRowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / 'sessions.json')
        self.a = self.registry.create('pinduoduo', '同名店铺')
        self.b = self.registry.create('douyin', '同名店铺')
        self.host = FakeNativeHost(self.registry)
        self.host.tool_requested = SimpleNamespace(emit=Mock())
        self.host.delete_session = Mock()
        self.host._fleet_store_text = lambda status: '接收结果待核验'
        self.host.fleet = SimpleNamespace(
            store_metadata=lambda _sid: {'desired': False},
            metadata=lambda: {'ready': 0, 'preparing': 0, 'source_ready': 0, 'total': 2},
            set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.ui = ReceptionShopManagerUI(self.host)
        self.ui.refresh_timer.stop()
        self.ui.resize(480, 650)
        self.ui.show()
        self.app.processEvents()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def row(self, sid):
        return next(i for i in range(self.ui.table.rowCount())
                    if self.ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == sid)

    def panel(self, sid):
        return self.ui.table.cellWidget(self.row(sid), 1)._compact_panel

    def test_visible_identity_status_and_actions(self):
        table = self.ui.table
        table.horizontalScrollBar().setValue(0)
        self.app.processEvents()
        panel = self.panel(self.b['session_id'])
        for obj in [panel.findChild(QLabel, 'compact-shop-status'),
                    *(panel.findChild(QCheckBox, f'compact-shop-{key}') for key in ('auto', 'ai')),
                    *(panel.findChild(QPushButton, f'compact-shop-{key}') for key in ('strategy', 'settings', 'delete'))]:
            self.assertTrue(obj.isVisible())
            rectangle = obj.rect().translated(obj.mapTo(table.viewport(), QPoint()))
            self.assertTrue(table.viewport().rect().contains(rectangle), obj.objectName())
        status = panel.findChild(QLabel, 'compact-shop-status')
        self.assertIn('接收结果待核验', status.toolTip())
        self.assertIn('账号：待核验', status.toolTip())
        self.assertIn('偏好', panel.findChild(QCheckBox, 'compact-shop-ai').toolTip())
        panel.findChild(QPushButton, 'compact-shop-strategy').click()
        self.assertEqual(self.host.strategy_session_id, self.b['session_id'])
        self.host.tool_requested.emit.assert_called_once_with('shop_strategy')
        self.assertEqual(self.host.open_calls, [])

    def test_compact_action_labels_have_separation_and_remain_reachable(self):
        panel = self.panel(self.b['session_id'])
        buttons = [panel.findChild(QPushButton, f'compact-shop-{key}')
                   for key in ('strategy', 'settings', 'delete')]
        for first, second in zip(buttons, buttons[1:]):
            first_right = first.mapTo(panel, QPoint(first.width(), 0)).x()
            second_left = second.mapTo(panel, QPoint()).x()
            self.assertGreaterEqual(second_left - first_right, 6)
        viewport = self.ui.table.viewport()
        for button in buttons:
            rect = button.rect().translated(button.mapTo(viewport, QPoint()))
            self.assertTrue(viewport.rect().contains(rect), button.objectName())

    def test_long_reception_status_and_account_are_distinct(self):
        self.host._fleet_store_text = lambda _status: '发送结果未确认，请先核对后重试' * 3
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        QTest.qWait(100)
        panel = self.panel(self.b['session_id'])
        status = panel.findChild(QLabel, 'compact-shop-status')
        account = panel.findChild(QLabel, 'compact-shop-account')
        self.assertTrue(status.text().startswith('接待：发送结果未确认'))
        self.assertTrue(status.text().endswith('…'))
        self.assertEqual(account.text(), '账号：待核验')
        self.assertIn('发送结果未确认', status.toolTip())
        self.assertEqual(self.ui.table.horizontalScrollBar().maximum(), 0)
        self.assertIn("每个店铺行内", self.ui.table.accessibleDescription())

    def test_same_name_switch_targets_its_own_session(self):
        panel = self.panel(self.b['session_id'])
        panel.findChild(QCheckBox, 'compact-shop-auto').click()
        self.app.processEvents()
        self.host.fleet.set_enabled.assert_called_once_with(self.b['session_id'], True)
        self.assertEqual(self.host.open_calls, [])

    def test_local_id_search_keeps_same_name_store_action_bound(self):
        sid = self.b['session_id']
        local_id = self.ui._local_ids[sid]
        self.ui.search_edit.setText(str(local_id))
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.row(sid), 0)
        self.panel(sid).findChild(QPushButton, 'compact-shop-strategy').click()
        self.assertEqual(self.host.strategy_session_id, sid)
        self.host.tool_requested.emit.assert_called_once_with('shop_strategy')
        self.host.fleet.set_enabled.assert_not_called()

    def test_empty_filter_is_distinct_from_empty_store_list(self):
        self.ui.search_edit.setText('no matching session')
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertIn('没有符合当前筛选条件', self.ui.status_label.text())
        with patch.object(self.registry, 'list_sessions', return_value=[]):
            self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertIn('暂无店铺', self.ui.status_label.text())

    def test_read_error_disables_compact_controls(self):
        panel = self.panel(self.b['session_id'])
        with patch.object(self.registry, 'list_sessions', side_effect=RuntimeError('read failed')):
            self.ui.refresh_sessions()
        self.assertFalse(panel.isEnabled())
        panel.findChild(QPushButton, 'compact-shop-settings').click()
        self.host.tool_requested.emit.assert_not_called()

    def test_toolbars_fully_visible_after_layout_settles(self):
        for height in (525, 700):
            self.ui.resize(480, height)
            QTest.qWait(100)
            for scroll, control in ((self.ui.actions_scroll, self.ui.add_button),
                                    (self.ui.actions_scroll, self.ui.open_button)):
                r = control.rect().translated(control.mapTo(scroll.viewport(), QPoint()))
                self.assertGreaterEqual(r.top(), 0)
                self.assertLess(r.bottom(), scroll.viewport().height())

    def test_old_widget_and_rebound_store_do_not_apply(self):
        sid = self.a['session_id']
        panel = self.panel(sid)
        switch = panel.findChild(QCheckBox, 'compact-shop-auto')
        strategy = panel.findChild(QPushButton, 'compact-shop-strategy')
        self.ui.search_edit.setText('不存在')
        switch.click()
        strategy.click()
        self.host.fleet.set_enabled.assert_not_called()
        self.host.tool_requested.emit.assert_not_called()
        self.ui.search_edit.clear()
        panel = self.panel(sid)
        switch = panel.findChild(QCheckBox, 'compact-shop-auto')
        self.registry.bind_verified_identity(sid, {'success': True, 'platform': 'pinduoduo',
                                                   'shop_id': 'new-shop', 'user_id': 'new-user'})
        switch.click()
        self.host.fleet.set_enabled.assert_not_called()

    def test_rebind_during_delete_confirmation_cancels_delete(self):
        sid = self.a['session_id']
        panel = self.panel(sid)
        button = panel.findChild(QPushButton, 'compact-shop-delete')
        def confirm(*_args):
            self.registry.bind_verified_identity(sid, {'success': True, 'platform': 'pinduoduo',
                                                       'shop_id': 'new-shop', 'user_id': 'new-user'})
            return QMessageBox.StandardButton.Yes
        with patch('ui.reception_shop_manager._confirm_delete', side_effect=confirm):
            button.click()
        self.host.delete_session.assert_not_called()

    def test_rebind_during_policy_lookup_never_starts_other_store(self):
        sid = self.a['session_id']
        switch = self.panel(sid).findChild(QCheckBox, 'compact-shop-auto')
        original = self.registry.get
        count = 0
        def lookup(value):
            nonlocal count
            count += 1
            if count == 2:
                self.registry.bind_verified_identity(sid, {'success': True, 'platform': 'pinduoduo',
                                                           'shop_id': 'new-shop', 'user_id': 'new-user'})
            return original(value)
        with patch.object(self.registry, 'get', side_effect=lookup):
            switch.click()
            self.app.processEvents()
        self.host.fleet.set_enabled.assert_not_called()

    def test_ai_pause_rebind_does_not_modify_new_binding(self):
        sid = self.a['session_id']
        self.registry.set_reply_policy(sid, ai_enabled=True)
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        switch = self.panel(sid).findChild(QCheckBox, 'compact-shop-ai')
        def pause(_ids):
            self.registry.bind_verified_identity(sid, {'success': True, 'platform': 'pinduoduo',
                                                       'shop_id': 'new-shop', 'user_id': 'new-user'})
        self.host.fleet.pause.side_effect = pause
        switch.click()
        self.app.processEvents()
        self.host.fleet.pause.assert_called_once_with([sid])
        self.host.fleet.set_ai_enabled.assert_not_called()
        self.assertIn('待核验', self.ui.status_label.text())

    def test_resize_preserves_selection_checks_and_current_status(self):
        sid = self.a['session_id']
        row = self.row(sid)
        self.ui.table.selectRow(row)
        self.ui.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
        for width in (1100, 480):
            self.ui.resize(width, 650)
            self.app.processEvents()
            self.assertEqual(self.ui._selected_sid(), sid)
            self.assertEqual(self.ui.table.item(self.row(sid), 0).checkState(), Qt.CheckState.Checked)
        self.assertEqual(self.host.open_calls, [])
        self.host.fleet.set_enabled.assert_not_called()


if __name__ == '__main__':
    unittest.main()
