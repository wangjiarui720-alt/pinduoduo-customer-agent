import importlib.util, os, sqlite3, sys, unittest
from contextlib import closing
from pathlib import Path
from types import MethodType
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests import test_reception_bounded_pilot as bounded_fixtures
import core.reception_auto_reply as module

class CoreApprovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): bounded_fixtures.BoundedPilotTests.setUpClass()
    def setUp(self):
        self.case=bounded_fixtures.BoundedPilotTests('test_approved_orphan_passes');self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.core=self.case.core;self.sid=self.case.sid
        self.normal=MethodType(module.ReceptionAutoReply.enable_douyin_pilot,self.core)
    def normal_enable(self):
        return self.normal(self.sid,self.case.shop,self.case.operator,self.case.authority)
    def test_empty_orphan_set_can_start_and_later_new_orphan_blocks(self):
        self.assertIsNotNone(self.normal_enable());self.assertTrue(self.core.pilot_active(self.sid))
        self.assertFalse(self.core.pilot_guarded(self.sid,'douyin',self.case.shop,self.case.operator))
        self.case.add_orphan('b'*64)
        self.assertTrue(self.core.pilot_guarded(self.sid,'douyin',self.case.shop,self.case.operator))
        self.core.disable_douyin_pilot(self.sid);self.assertFalse(self.core.pilot_active(self.sid))
    def test_nonempty_orphans_cannot_be_waived_by_plain_core_call(self):
        self.case.add_orphan('a'*64);self.case.add_orphan('b'*64)
        with self.assertRaisesRegex(ValueError,'pilot_approved_snapshot_required'):
            self.normal_enable()
        self.assertFalse(self.core.pilot_active(self.sid))
    def test_bound_existing_approved_set_still_starts(self):
        self.case.add_orphan('a'*64)
        self.assertIsNotNone(self.core.enable_bounded_douyin_pilot(self.sid,self.case.shop,self.case.operator,self.case.authority,frozenset({'a'*64})))
        self.assertTrue(self.core.pilot_active(self.sid))
        self.case.add_orphan('b'*64)
        self.assertTrue(self.core.pilot_guarded(self.sid,'douyin',self.case.shop,self.case.operator))
    def test_bounded_rejects_added_orphan(self):
        self.case.add_orphan('a'*64);self.case.add_orphan('b'*64)
        with self.assertRaisesRegex(ValueError,'approved_pilot_scope_unverified'):
            self.core.enable_bounded_douyin_pilot(self.sid,self.case.shop,self.case.operator,self.case.authority,frozenset({'a'*64}))
        self.assertFalse(self.core.pilot_active(self.sid))
    def test_wrong_account_never_receives_pilot(self):
        with self.assertRaises(ValueError):
            self.normal(self.sid,'wrong-shop',self.case.operator,self.case.authority)
        self.assertFalse(self.core.pilot_active(self.sid))
    def test_new_orphan_between_empty_snapshot_and_permit_blocks(self):
        original=self.core._ledger.pilot_legacy_snapshot
        def race():
            out=original();self.case.add_orphan('b'*64);return out
        from unittest.mock import patch
        with patch.object(self.core._ledger,'pilot_legacy_snapshot',side_effect=race): self.normal_enable()
        self.assertTrue(self.core.pilot_active(self.sid))
        self.assertTrue(self.core.pilot_guarded(self.sid,'douyin',self.case.shop,self.case.operator))
    def test_cannot_clear_new_orphan_by_stop_and_restart(self):
        self.normal_enable();self.case.add_orphan('b'*64);self.core.disable_douyin_pilot(self.sid)
        with self.assertRaisesRegex(ValueError,'pilot_approved_snapshot_required'): self.normal_enable()
        self.assertFalse(self.core.pilot_active(self.sid))
if __name__=='__main__':unittest.main(verbosity=2)
