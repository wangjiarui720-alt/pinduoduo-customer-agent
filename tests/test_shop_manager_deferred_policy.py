"""Regression for deferred, shop-scoped policy actions."""
import unittest
from unittest.mock import patch

from PyQt6 import sip
from PyQt6.QtWidgets import QCheckBox
from tests import test_shop_manager_compact_rows as fixtures


class DeferredPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ShopManagerCompactRowsTests.setUpClass()
        cls.app = fixtures.ShopManagerCompactRowsTests.app

    def setUp(self):
        self.fixture = fixtures.ShopManagerCompactRowsTests('runTest')
        self.fixture.setUp()
        self.ui, self.host, self.registry = self.fixture.ui, self.fixture.host, self.fixture.registry
        self.sid = self.fixture.a['session_id']

    def tearDown(self):
        self.fixture.tearDown()

    def switch(self, wide):
        self.ui.resize(1300 if wide else 480, 650)
        self.app.processEvents()
        self.ui.refresh_sessions()
        row = self.fixture.row(self.sid)
        if wide:
            return self.ui.table.cellWidget(row, 3).findChild(QCheckBox)
        return self.fixture.panel(self.sid).findChild(QCheckBox, 'compact-shop-auto')

    def test_setter_can_destroy_switch_after_click_returns(self):
        for wide in (False, True):
            with self.subTest(wide=wide):
                switch = self.switch(wide)
                self.host.fleet.set_enabled.reset_mock()
                self.host.fleet.set_enabled.side_effect = lambda *_: sip.delete(switch)
                switch.click()
                self.host.fleet.set_enabled.assert_not_called()
                self.app.processEvents()
                self.host.fleet.set_enabled.assert_called_once_with(self.sid, True)
                self.assertTrue(sip.isdeleted(switch))
                self.assertNotIn(self.sid, self.ui._wide_policy_active)
                self.host.fleet.set_enabled.side_effect = None

    def test_selection_change_before_dispatch_rejects_action(self):
        self.switch(False).click()
        self.ui.table.selectRow(self.fixture.row(self.fixture.b['session_id']))
        self.app.processEvents()
        self.host.fleet.set_enabled.assert_not_called()

    def test_fast_double_click_submits_once(self):
        switch = self.switch(False)
        switch.click()
        switch.click()
        self.app.processEvents()
        self.host.fleet.set_enabled.assert_called_once_with(self.sid, True)

    def test_destroy_during_validation_rejects_without_crashing(self):
        switch = self.switch(False)
        switch.click()
        original = self.registry.get
        def destroy(sid):
            result = original(sid)
            if not sip.isdeleted(switch):
                sip.delete(switch)
            return result
        with patch.object(self.registry, 'get', side_effect=destroy):
            self.app.processEvents()
        self.host.fleet.set_enabled.assert_not_called()

    def test_second_shop_rebuilt_before_dispatch_is_reported(self):
        other = self.fixture.b['session_id']
        def external_rebuild(*_):
            self.ui._row_snapshot = None
            self.ui.refresh_sessions()
        self.host.fleet.set_enabled.side_effect = external_rebuild
        self.switch(False).click()
        self.fixture.panel(other).findChild(QCheckBox, 'compact-shop-auto').click()
        self.app.processEvents()
        self.assertEqual(self.host.fleet.set_enabled.call_count, 1)
        self.assertEqual(self.ui._policy_operation_notice[0], other)

    def test_policy_refresh_allows_two_unchanged_shops(self):
        other = self.fixture.b['session_id']
        first, second = self.switch(False), self.fixture.panel(other).findChild(QCheckBox, 'compact-shop-auto')
        first.click()
        second.click()
        self.app.processEvents()
        self.assertEqual(self.host.fleet.set_enabled.call_count, 2)
        self.host.fleet.set_enabled.assert_any_call(self.sid, True)
        self.host.fleet.set_enabled.assert_any_call(other, True)
        self.app.processEvents()

    def test_wide_policy_refresh_allows_two_unchanged_shops(self):
        other = self.fixture.b['session_id']
        first = self.switch(True)
        second = self.ui.table.cellWidget(self.fixture.row(other), 3).findChild(QCheckBox)
        first.click()
        second.click()
        self.app.processEvents()
        self.assertEqual(self.host.fleet.set_enabled.call_count, 2)
        self.host.fleet.set_enabled.assert_any_call(self.sid, True)
        self.host.fleet.set_enabled.assert_any_call(other, True)

    def test_policy_refresh_rejects_rebound_second_shop(self):
        other = self.fixture.b['session_id']
        first, second = self.switch(False), self.fixture.panel(other).findChild(QCheckBox, 'compact-shop-auto')
        def first_changes_other(sid, _value):
            if sid == self.sid:
                self.registry.bind_verified_identity(other, {'success': True, 'platform': 'douyin',
                    'shop_id': 'other-shop', 'user_id': 'other-operator'})
        self.host.fleet.set_enabled.side_effect = first_changes_other
        first.click()
        second.click()
        self.app.processEvents()
        self.host.fleet.set_enabled.assert_called_once_with(self.sid, True)
        self.app.processEvents()

    def test_first_uncertain_result_is_preserved_when_second_shop_runs(self):
        other = self.fixture.b['session_id']
        first, second = self.switch(False), self.fixture.panel(other).findChild(QCheckBox, 'compact-shop-auto')
        def fail_first(sid, _value):
            if sid == self.sid:
                raise RuntimeError('result unknown')
        self.host.fleet.set_enabled.side_effect = fail_first
        first.click()
        second.click()
        self.app.processEvents()
        self.assertEqual(self.host.fleet.set_enabled.call_count, 2)
        self.host.fleet.set_enabled.assert_any_call(other, True)
        self.assertTrue(any(notice['sid'] == self.sid for notice in self.ui._policy_uncertain_notices))
        self.assertIn(self.sid, self.ui.policy_uncertain_label.accessibleName())
        self.assertTrue(self.ui.policy_uncertain_scroll.isVisible())

    def test_second_shop_changed_state_is_not_overwritten(self):
        other = self.fixture.b['session_id']
        states = {self.sid: False, other: False}
        self.host.fleet.store_metadata = lambda sid: {'desired': states[sid]}
        first, second = self.switch(False), self.fixture.panel(other).findChild(QCheckBox, 'compact-shop-auto')
        self.host.fleet.set_enabled.side_effect = lambda sid, _value: states.update({other: True})
        first.click()
        second.click()
        self.app.processEvents()
        self.host.fleet.set_enabled.assert_called_once_with(self.sid, True)

    def test_disposed_page_does_not_execute_queued_operations(self):
        other = self.fixture.b['session_id']
        first, second = self.switch(False), self.fixture.panel(other).findChild(QCheckBox, 'compact-shop-auto')
        first.click()
        second.click()
        self.ui.dispose()
        self.app.processEvents()
        self.host.fleet.set_enabled.assert_not_called()

    def test_nested_event_loop_does_not_nest_setters(self):
        other = self.fixture.b['session_id']
        first = self.switch(False)
        second = self.fixture.panel(other).findChild(QCheckBox, 'compact-shop-auto')
        self.host.fleet.set_enabled.side_effect = lambda *_: self.app.processEvents()
        first.click()
        second.click()
        self.app.processEvents()
        self.host.fleet.set_enabled.assert_called_once_with(self.sid, True)
        self.assertEqual(self.ui._policy_operation_notice[0], other)
        self.assertEqual(self.ui._policy_queue_pending, 0)

    def test_ai_change_before_dispatch_does_not_write_or_pause(self):
        self.registry.set_reply_policy(self.sid, ai_enabled=True)
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        switch = self.fixture.panel(self.sid).findChild(QCheckBox, 'compact-shop-ai')
        switch.click()
        self.registry.set_reply_policy(self.sid, ai_enabled=False)
        self.app.processEvents()
        self.host.fleet.set_ai_enabled.assert_not_called()
        self.host.fleet.pause.assert_not_called()
        if not sip.isdeleted(switch):
            self.assertFalse(switch.isEnabled())

    def test_reception_change_before_dispatch_does_not_write(self):
        state = {'desired': False}
        self.host.fleet.store_metadata = lambda _sid: dict(state)
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.switch(False).click()
        state['desired'] = True
        self.app.processEvents()
        self.host.fleet.set_enabled.assert_not_called()

    def test_reentrant_state_change_does_not_submit_twice(self):
        switch = self.switch(False)
        self.host.fleet.set_enabled.side_effect = lambda *_: switch.setChecked(False)
        with patch.object(self.ui, 'refresh_sessions'):
            switch.click()
            self.app.processEvents()
            self.app.processEvents()
        self.host.fleet.set_enabled.assert_called_once_with(self.sid, True)
