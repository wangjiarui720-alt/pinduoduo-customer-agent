"""Compact shop policy actions retain their press-time store ownership."""
import unittest
from unittest.mock import patch
from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QCheckBox
from tests import test_shop_manager_compact_rows as fixtures
from tests.manager_policy_test_helpers import pump_policy_inputs

class CompactPolicyScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ShopManagerCompactRowsTests.setUpClass()
        cls.app=fixtures.ShopManagerCompactRowsTests.app
    def setUp(self):
        pump_policy_inputs(self, self.app)
        self.f=fixtures.ShopManagerCompactRowsTests(methodName='runTest')
        self.f.setUp()
        self.ui,self.host,self.registry=self.f.ui,self.f.host,self.f.registry
        self.a,self.b=self.f.a,self.f.b
        self.assertTrue(self.ui._compact_mode)
    def tearDown(self): self.f.tearDown()
    def switch(self,sid,policy='auto'):
        return self.f.panel(sid).findChild(QCheckBox,'compact-shop-'+policy)
    def test_normal_mouse_and_programmatic_click(self):
        sid=self.a['session_id']
        QTest.mouseClick(self.switch(sid),Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_called_once_with(sid,True)
        self.host.fleet.set_enabled.reset_mock()
        self.switch(self.b['session_id']).click()
        self.host.fleet.set_enabled.assert_called_once_with(self.b['session_id'],True)
    def test_space_keyboard_is_supported(self):
        sid=self.a['session_id']; switch=self.switch(sid); switch.setFocus(); self.app.processEvents()
        QTest.keyClick(switch,Qt.Key.Key_Space)
        self.host.fleet.set_enabled.assert_called_once_with(sid,True)
    def test_set_checked_sync_does_not_submit(self):
        switch=self.switch(self.a['session_id']); switch.setChecked(True)
        self.host.fleet.set_enabled.assert_not_called()
        self.assertFalse(switch.isChecked())
    def test_selected_row_roundtrip_invalidates_old_press(self):
        sid=self.a['session_id']; switch=self.switch(sid)
        self.ui.table.selectRow(self.f.row(sid))
        QTest.mousePress(switch,Qt.MouseButton.LeftButton)
        self.ui.table.selectRow(self.f.row(self.b['session_id']))
        self.ui.table.selectRow(self.f.row(sid))
        QTest.mouseRelease(switch,Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()
        self.assertFalse(switch.isChecked())
    def test_non_selected_row_is_actionable_without_switching_selection(self):
        sid=self.a['session_id']; other=self.b['session_id']
        self.ui.table.selectRow(self.f.row(other))
        self.switch(sid).click()
        self.host.fleet.set_enabled.assert_called_once_with(sid,True)
        self.assertEqual(self.ui._selected_sid(),other)
    def test_rebind_during_press_is_rejected(self):
        sid=self.a['session_id']; switch=self.switch(sid); original=self.registry.get
        rebound=dict(original(sid),shop_id='different',user_id='different')
        QTest.mousePress(switch,Qt.MouseButton.LeftButton)
        with patch.object(self.registry,'get',side_effect=lambda candidate: rebound if candidate==sid else original(candidate)):
            QTest.mouseRelease(switch,Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()
    def test_epoch_change_during_press_is_rejected(self):
        sid=self.a['session_id']; self.host._identity_epochs={sid:0}
        self.ui._row_snapshot=None; self.ui.refresh_sessions(); switch=self.switch(sid)
        QTest.mousePress(switch,Qt.MouseButton.LeftButton)
        self.host._identity_epochs[sid]=1
        QTest.mouseRelease(switch,Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()
    def test_focus_loss_rejects_old_keyboard_press(self):
        switch=self.switch(self.a['session_id']); switch.setFocus()
        QTest.keyPress(switch,Qt.Key.Key_Space)
        self.ui.search_edit.setFocus(); self.app.processEvents()
        QTest.keyRelease(switch,Qt.Key.Key_Space)
        self.host.fleet.set_enabled.assert_not_called()
    def test_row_rebuild_invalidates_old_press_then_new_click_works(self):
        sid=self.a['session_id']; switch=self.switch(sid)
        QTest.mousePress(switch,Qt.MouseButton.LeftButton)
        self.ui._row_snapshot=None; self.ui.refresh_sessions()
        QTest.mouseRelease(switch,Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()
        self.switch(sid).click()
        self.host.fleet.set_enabled.assert_called_once_with(sid,True)
    def test_ai_off_survives_normal_pause_rebuild(self):
        sid=self.a['session_id']; self.registry.set_reply_policy(sid,ai_enabled=True)
        self.ui._row_snapshot=None; self.ui.refresh_sessions(); self.app.processEvents()
        switch=self.switch(sid,'ai'); self.assertTrue(switch.isChecked())
        def pause(_sids):
            self.ui._row_snapshot=None; self.ui.refresh_sessions()
        self.host.fleet.pause.side_effect=pause
        switch.click()
        self.host.fleet.pause.assert_called_once_with([sid])
        self.host.fleet.set_ai_enabled.assert_called_once_with(sid,False)
    def test_rebind_during_pause_does_not_change_ai_and_retains_unknown(self):
        sid=self.a['session_id']; self.registry.set_reply_policy(sid,ai_enabled=True)
        self.ui._row_snapshot=None; self.ui.refresh_sessions(); switch=self.switch(sid,'ai')
        original=self.registry.get; rebound=dict(original(sid),shop_id='other',user_id='other')
        def pause(_sids):
            self.registry.get=lambda candidate: rebound if candidate==sid else original(candidate)
        self.host.fleet.pause.side_effect=pause
        try:
            switch.click()
            self.host.fleet.set_ai_enabled.assert_not_called()
            self.assertTrue(any(entry['sid']==sid for entry in self.ui._policy_uncertain_notices))
        finally: self.registry.get=original
    def test_setter_exception_retains_unknown_after_selection_change(self):
        sid=self.a['session_id']; self.host.fleet.set_enabled.side_effect=RuntimeError('unknown')
        self.switch(sid).click()
        self.assertTrue(any(entry['sid']==sid for entry in self.ui._policy_uncertain_notices))
        self.ui.table.selectRow(self.f.row(self.b['session_id']))
        self.assertTrue(any(entry['sid']==sid for entry in self.ui._policy_uncertain_notices))
    def test_setter_reentrant_checked_change_does_not_submit_twice(self):
        sid=self.a['session_id']; switch=self.switch(sid)
        observed=[]
        def setter(_sid,_enabled):
            switch.setChecked(False)
            observed.append(switch.isChecked())
        self.host.fleet.set_enabled.side_effect=setter
        switch.click()
        self.host.fleet.set_enabled.assert_called_once_with(sid,True)
        self.assertEqual(observed,[True])

    def test_resize_to_wide_invalidates_old_press(self):
        sid=self.a['session_id']; switch=self.switch(sid)
        QTest.mousePress(switch,Qt.MouseButton.LeftButton)
        self.ui.resize(1300,650); self.app.processEvents()
        QTest.mouseRelease(switch,Qt.MouseButton.LeftButton)
        self.host.fleet.set_enabled.assert_not_called()
    def test_setter_selection_roundtrip_retains_unknown(self):
        sid=self.a['session_id']; self.ui.table.selectRow(self.f.row(sid))
        def setter(_sid,_enabled):
            self.ui.table.selectRow(self.f.row(self.b['session_id']))
            self.ui.table.selectRow(self.f.row(sid))
        self.host.fleet.set_enabled.side_effect=setter
        self.switch(sid).click()
        self.host.fleet.set_enabled.assert_called_once_with(sid,True)
        self.assertTrue(any(entry['sid']==sid for entry in self.ui._policy_uncertain_notices))
    def test_invalid_inflight_row_action_blocks_policy(self):
        sid=self.a['session_id']; self.ui.table.selectRow(self.f.row(sid))
        self.ui._row_action_scopes=[{'valid':False,'sid':sid}]
        try:
            self.switch(sid).click()
            self.host.fleet.set_enabled.assert_not_called()
        finally: self.ui._row_action_scopes=[]

    def test_synchronous_switch_destruction_does_not_leak_policy_lock(self):
        sid=self.a['session_id']; switch=self.switch(sid)
        self.host.fleet.set_enabled.side_effect=lambda _sid,_enabled:sip.delete(switch)
        switch.click()
        self.host.fleet.set_enabled.assert_called_once_with(sid,True)
        self.assertNotIn(sid,self.ui._wide_policy_active)
        replacement=self.switch(sid)
        self.assertFalse(sip.isdeleted(replacement))
