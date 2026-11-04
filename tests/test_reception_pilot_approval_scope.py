import importlib.util, os, sqlite3, sys, unittest
from contextlib import closing
from pathlib import Path
from types import MethodType, SimpleNamespace
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests import test_pilot_qt_cdp_integration as fixtures
from ui.reception_pilot_once import OneShotPilot, PilotLaunchIntent, binding_digest
import ui.native_reception as module

class PilotUiApprovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixtures.PilotQtCdpIntegrationTests.setUpClass()
    def setUp(self):
        self.case=fixtures.PilotQtCdpIntegrationTests('test_pilot_card_reports_real_running_and_stopped_state_without_writing_preference')
        self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.ui,self.sid,self.core=self.case.ui,self.case.sid,self.case.fixture.core
        self.approved='a'*64;self.new='b'*64
        self.ui.pilot_button.clicked.disconnect()
        self.ui.pilot_button.clicked.connect(MethodType(module.NativeReceptionUI._toggle_douyin_pilot,self.ui))
    def add_new(self):
        with closing(sqlite3.connect(self.core._ledger.path)) as db, db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', 1)",(self.new,))
    def click(self):
        self.ui._refresh_pilot_controls();self.assertTrue(self.ui.pilot_button.isEnabled())
        self.ui.pilot_button.click()
    def controlled(self, approved, *, binding=None):
        record=self.case.fixture.registry.get(self.sid)
        intent=PilotLaunchIntent(record['display_name'],binding or binding_digest(record),frozenset(approved))
        once=OneShotPilot(self.ui,intent,SimpleNamespace(_pilot_only=True),clock=lambda:10)
        once.state='WAIT_READY';once.sid=self.sid;once._toggling=True
        once._first_chat_url=self.case.fixture.browser.view.url().toString()
        self.ui._pilot_once=once
        self.click()
        once._toggling=False
        return once
    def test_plain_button_cannot_waive_new_orphan(self):
        self.add_new();self.click()
        self.assertFalse(self.core.pilot_active(self.sid))
        self.assertNotIn(self.sid,self.core._douyin_pilots)
        self.assertEqual(self.case.fixture.transport.sends,[])
    def test_exact_plain_button_acceptance_diagnostic(self):
        self.add_new();self.click()
        self.assertFalse(self.core.pilot_active(self.sid))
        self.assertNotIn(self.sid, self.core._douyin_pilots)
        self.assertEqual(self.case.fixture.transport.sends,[])
    def test_controlled_original_set_starts_and_can_stop(self):
        self.controlled({self.approved})
        self.assertTrue(self.core.pilot_active(self.sid),self.ui.status.text())
        self.assertFalse(self.core.pilot_guarded(self.sid,'douyin',self.case.fixture.session['shop_id'],self.case.fixture.session['user_id']))
        self.click();self.assertFalse(self.core.pilot_active(self.sid))
        self.assertEqual(self.case.fixture.transport.sends,[])
    def test_controlled_new_orphan_rejected(self):
        self.add_new();self.controlled({self.approved})
        self.assertFalse(self.core.pilot_active(self.sid))
        self.assertEqual(self.case.fixture.transport.sends,[])
    def test_controlled_wrong_binding_rejected(self):
        self.controlled({self.approved},binding='f'*64)
        self.assertFalse(self.core.pilot_active(self.sid))
        self.assertEqual(self.case.fixture.transport.sends,[])
    def test_cancelled_intent_cannot_start(self):
        record=self.case.fixture.registry.get(self.sid)
        intent=PilotLaunchIntent(record['display_name'],binding_digest(record),frozenset({self.approved}))
        once=OneShotPilot(self.ui,intent,SimpleNamespace(_pilot_only=True),clock=lambda:10)
        once.sid=self.sid;once.state='WAIT_READY';once.cancel();once._toggling=True
        once._first_chat_url=self.case.fixture.browser.view.url().toString()
        self.ui._pilot_once=once;self.click()
        self.assertFalse(self.core.pilot_active(self.sid))
        self.assertEqual(self.case.fixture.transport.sends,[])
if __name__=='__main__': unittest.main(verbosity=2)
