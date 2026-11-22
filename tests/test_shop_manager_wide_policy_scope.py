import unittest
from unittest.mock import patch
from PyQt6.QtCore import Qt, QSignalBlocker
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QCheckBox
from tests import test_shop_manager_compact_rows as fixtures
from tests.manager_policy_test_helpers import pump_policy_inputs

class WidePolicyProbe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ShopManagerCompactRowsTests.setUpClass()
        cls.app = fixtures.ShopManagerCompactRowsTests.app

    def setUp(self):
        pump_policy_inputs(self, self.app)
        self.fixture = fixtures.ShopManagerCompactRowsTests(methodName='runTest')
        self.fixture.setUp()
        self.ui, self.registry, self.host = self.fixture.ui, self.fixture.registry, self.fixture.host
        self.a, self.b = self.fixture.a, self.fixture.b
        self.ui.resize(1300, 650)
        self.app.processEvents()
        self.ui.refresh_sessions()
        self.app.processEvents()
        self.assertFalse(self.ui._compact_mode)

    def tearDown(self):
        self.fixture.tearDown()

    def row(self, sid):
        return self.fixture.row(sid)

    def switch(self, sid, col=3):
        return self.ui.table.cellWidget(self.row(sid), col).findChild(QCheckBox)

    def test_normal_mouse_and_programmatic_click_target_original_shop(self):
        switch = self.switch(self.a['session_id'])
        QTest.mouseClick(switch, Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_called_once_with(self.a['session_id'], True)

    def test_normal_ai_click_targets_original_shop(self):
        # 新会话默认 AI 开（2026-11-10 起），先显式置关再点击，验证目标店铺正确。
        self.registry.set_reply_policy(self.a['session_id'], ai_enabled=False)
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.app.processEvents()
        switch = self.switch(self.a['session_id'], 5)
        switch.click()
        self.host.fleet.set_ai_enabled.assert_called_once_with(self.a['session_id'], True)

    def test_space_keyboard_targets_original_shop(self):
        switch = self.switch(self.a['session_id'])
        switch.setFocus()
        self.app.processEvents()
        QTest.keyClick(switch, Qt.Key.Key_Space)
        self.host.fleet.set_enabled.assert_called_once_with(self.a['session_id'], True)

    def test_wide_press_then_rebind_must_not_change_policy(self):
        sid = self.a['session_id']; switch = self.switch(sid)
        original = self.registry.get
        rebound = dict(original(sid), shop_id='different-shop', user_id='different-user')
        QTest.mousePress(switch, Qt.MouseButton.LeftButton)
        with patch.object(self.registry, 'get', side_effect=lambda candidate: rebound if candidate == sid else original(candidate)):
            QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()
        self.assertFalse(switch.isChecked())

    def test_key_press_then_rebind_does_not_change_policy(self):
        sid = self.a['session_id']; switch = self.switch(sid); switch.setFocus()
        original = self.registry.get
        rebound = dict(original(sid), shop_id='different-shop')
        QTest.keyPress(switch, Qt.Key.Key_Space)
        with patch.object(self.registry, 'get', side_effect=lambda candidate: rebound if candidate == sid else original(candidate)):
            QTest.keyRelease(switch, Qt.Key.Key_Space)
        self.host.fleet.set_enabled.assert_not_called()

    def test_selection_round_trip_rejects_old_press(self):
        sid = self.a['session_id']; switch = self.switch(sid)
        self.ui.table.selectRow(self.row(sid))
        QTest.mousePress(switch, Qt.MouseButton.LeftButton)
        self.ui.table.selectRow(self.row(self.b['session_id']))
        self.ui.table.selectRow(self.row(sid))
        QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()

    def test_reentrant_registry_selection_change_during_press_is_rejected(self):
        sid = self.a['session_id']; switch = self.switch(sid)
        original = self.registry.get
        switched = False
        def get(candidate):
            nonlocal switched
            if candidate == sid and not switched:
                switched = True
                self.ui.table.selectRow(self.row(self.b['session_id']))
            return original(candidate)
        with patch.object(self.registry, 'get', side_effect=get):
            QTest.mouseClick(switch, Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()

    def test_stale_fleet_or_identity_epoch_does_not_dispatch(self):
        sid=self.a['session_id']; switch=self.switch(sid)
        self.host._identity_epochs = {sid: 0}
        # Existing row was built before this fake epoch source existed: rebuild.
        self.ui._row_snapshot = None; self.ui.refresh_sessions(); switch=self.switch(sid)
        QTest.mousePress(switch, Qt.MouseButton.LeftButton)
        self.host._identity_epochs[sid] = 1
        QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()

    def test_focus_loss_between_key_events_rejects(self):
        switch=self.switch(self.a['session_id']); switch.setFocus()
        QTest.keyPress(switch, Qt.Key.Key_Space)
        self.ui.search_edit.setFocus(); self.app.processEvents()
        QTest.keyRelease(switch, Qt.Key.Key_Space)
        self.host.fleet.set_enabled.assert_not_called()

    def test_refresh_epoch_while_pressed_rejects_then_fresh_click_works(self):
        sid=self.a['session_id']; switch=self.switch(sid)
        QTest.mousePress(switch, Qt.MouseButton.LeftButton)
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()
        fresh=self.switch(sid); fresh.click()
        self.host.fleet.set_enabled.assert_called_once_with(sid, True)

    def test_raw_toggle_does_not_dispatch(self):
        switch=self.switch(self.a['session_id'])
        switch.setChecked(True)
        self.host.fleet.set_enabled.assert_not_called()
        self.assertFalse(switch.isChecked())

    def test_ai_off_survives_synchronous_non_identity_refresh(self):
        sid = self.a['session_id']
        self.registry.set_reply_policy(sid, ai_enabled=True)
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        switch = self.switch(sid, 5)
        self.assertTrue(switch.isChecked())
        self.host.fleet.pause.side_effect = lambda _ids: self.ui.refresh_sessions()
        switch.click()
        self.host.fleet.pause.assert_called_once_with([sid])
        self.host.fleet.set_ai_enabled.assert_called_once_with(sid, False)

    def test_ai_off_rebind_during_pause_never_sets_new_binding(self):
        sid = self.a['session_id']
        self.registry.set_reply_policy(sid, ai_enabled=True)
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        switch = self.switch(sid, 5)
        original = self.registry.get
        rebound = dict(original(sid), shop_id='other-shop', user_id='other-user')
        def pause(_ids):
            self.registry.get = lambda candidate: rebound if candidate == sid else original(candidate)
        self.host.fleet.pause.side_effect = pause
        try:
            switch.click()
            self.host.fleet.set_ai_enabled.assert_not_called()
            self.assertIn('待核验', self.ui.status_label.text())
        finally:
            self.registry.get = original

    def test_reentrant_click_during_initial_binding_read_is_ignored(self):
        sid = self.a['session_id']; switch = self.switch(sid)
        original = self.registry.get
        entered = False
        def get(candidate):
            nonlocal entered
            if candidate == sid and not entered:
                entered = True
                switch.click()
            return original(candidate)
        with patch.object(self.registry, 'get', side_effect=get):
            switch.click()
        self.host.fleet.set_enabled.assert_called_once_with(sid, True)

    def test_reentrant_click_during_ai_pause_is_ignored(self):
        sid = self.a['session_id']
        self.registry.set_reply_policy(sid, ai_enabled=True)
        self.ui._row_snapshot = None; self.ui.refresh_sessions()
        switch = self.switch(sid, 5)
        self.host.fleet.pause.side_effect = lambda _ids: switch.click()
        switch.click()
        self.host.fleet.pause.assert_called_once_with([sid])
        self.host.fleet.set_ai_enabled.assert_called_once_with(sid, False)

    def test_reentrant_direct_toggle_during_commit_does_not_send_twice(self):
        sid = self.a['session_id']; switch = self.switch(sid)
        self.host.fleet.set_enabled.side_effect = lambda _sid, _value: switch.setChecked(False)
        switch.click()
        self.host.fleet.set_enabled.assert_called_once_with(sid, True)

    def test_other_selected_shop_remains_selected_and_target_is_clicked_row(self):
        a, b = self.a['session_id'], self.b['session_id']
        self.host.current_session_id = b
        self.ui.table.selectRow(self.row(b))
        self.switch(a).click()
        self.host.fleet.set_enabled.assert_called_once_with(a, True)
        self.assertEqual(self.ui._selected_sid(), b)
        self.assertEqual(self.host.current_session_id, b)

    def test_selection_change_in_setter_does_not_redirect_or_undo_new_selection(self):
        a, b = self.a['session_id'], self.b['session_id']
        self.ui.table.selectRow(self.row(a))
        self.host.fleet.set_enabled.side_effect = lambda _sid, _value: self.ui.table.selectRow(self.row(b))
        self.switch(a).click()
        self.host.fleet.set_enabled.assert_called_once_with(a, True)
        self.assertEqual(self.ui._selected_sid(), b)

    def test_checked_state_change_while_pressed_rejects_old_action(self):
        a = self.a['session_id']; switch = self.switch(a)
        QTest.mousePress(switch, Qt.MouseButton.LeftButton)
        with QSignalBlocker(switch):
            switch.setChecked(True)
        QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()
        self.assertTrue(switch.isChecked())

    def test_uncertain_result_survives_retry_selection_and_refresh(self):
        a, b = self.a['session_id'], self.b['session_id']
        self.host.fleet.set_enabled.side_effect = RuntimeError('unknown outcome')
        self.switch(a).click()
        warning = self.ui.policy_uncertain_label.text()
        self.assertIn(a, warning)
        self.assertIn('结果未确认', warning)
        self.assertFalse(self.ui.policy_uncertain_scroll.isHidden())
        self.ui.table.selectRow(self.row(b)); self.ui.refresh_sessions()
        self.host.fleet.set_enabled.side_effect = None
        self.switch(a).click(); self.ui.refresh_sessions()
        self.assertEqual(self.ui.policy_uncertain_label.text(), warning)

    def test_uncertain_original_binding_is_not_attributed_to_rebound_account(self):
        a = self.a['session_id']
        self.host.fleet.set_enabled.side_effect = RuntimeError('unknown')
        self.switch(a).click()
        self.registry.rename(a, '新绑定店')
        self.registry.bind_verified_identity(a, {'success': True, 'platform': 'pinduoduo',
                                                   'shop_id': 'new-shop', 'user_id': 'new-user'})
        self.ui.refresh_sessions()
        self.switch(a).click()
        entries = self.ui._policy_uncertain_notices
        self.assertEqual(len(entries), 2)
        self.assertNotEqual(entries[0]['binding'], entries[1]['binding'])
        self.assertEqual(entries[0]['name'], '同名店铺')
        self.assertEqual(entries[1]['name'], '新绑定店')
        self.assertIn(a, self.ui.policy_uncertain_label.text())

    def test_uncertain_same_name_and_repeated_results_remain_distinct(self):
        a, b = self.a['session_id'], self.b['session_id']
        self.host.fleet.set_enabled.side_effect = RuntimeError('unknown')
        self.switch(a).click(); self.switch(a).click(); self.switch(b).click()
        entries = self.ui._policy_uncertain_notices
        self.assertEqual(len(entries), 2)
        self.assertEqual(next(entry['count'] for entry in entries if entry['sid'] == a), 2)
        warning = self.ui.policy_uncertain_label.text()
        self.assertIn(a, warning); self.assertIn(b, warning); self.assertIn('2 次', warning)

    def test_uncertain_scroll_keeps_controls_usable(self):
        for index in range(10):
            self.ui._record_policy_uncertain('a' * 31 + str(index), ('binding', index), '同名店', '结果待核验')
        self.ui.resize(700, 500); self.app.processEvents()
        self.assertTrue(self.ui.policy_uncertain_scroll.isVisible())
        self.assertGreater(self.ui.policy_uncertain_scroll.verticalScrollBar().maximum(), 0)
        self.assertGreater(self.ui.table.height(), 0)
        self.assertGreater(self.ui.add_button.height(), 0)

    def test_setter_returns_after_new_selection_records_original_unknown(self):
        a, b = self.a['session_id'], self.b['session_id']
        self.ui.table.selectRow(self.row(a))
        self.host.fleet.set_enabled.side_effect = lambda _sid, _value: self.ui.table.selectRow(self.row(b))
        self.switch(a).click()
        self.assertEqual(self.ui._selected_sid(), b)
        self.assertIn(a, self.ui.policy_uncertain_label.text())
        self.assertIn('结果待核验', self.ui.policy_uncertain_label.text())

    def test_uncertain_long_name_literal_and_filter_preserve_all_records(self):
        name = '<b>' + '同名店' * 80 + '</b> &amp;'
        ids = ('a' * 32, 'b' * 32)
        for sid in ids:
            self.ui._record_policy_uncertain(sid, ('binding', sid), name, '结果待核验')
        self.ui.search_edit.setText('不存在的店'); self.ui.refresh_sessions()
        self.assertFalse(self.ui.policy_uncertain_scroll.isHidden())
        self.assertEqual(len(self.ui._policy_uncertain_notices), 2)
        full = self.ui.policy_uncertain_label.accessibleName()
        self.assertIn(name, full)
        for sid in ids:
            self.assertIn(sid, full)
        document = QTextDocument()
        document.setHtml(self.ui.policy_uncertain_label.toolTip())
        self.assertEqual(document.toPlainText(), full)


