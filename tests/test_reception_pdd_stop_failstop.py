import importlib.util, os, sys, unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests import test_reception_store_source as base
from ui import reception_store_source as production
module=production
class StopFailure(base.OwnedNativeStorePinduoduoSourceTests):
    def setUp(self):
        for p in (patch.object(base,'OwnedNativeStoreSource',module.OwnedNativeStoreSource),patch.object(module,'_PROCESS_RECEIVE_UNVERIFIED_SESSIONS',set()),patch.object(module,'_PROCESS_RECEIVE_UNVERIFIED_SHOPS',set())):
            p.start(); self.addCleanup(p.stop)
        super().setUp()
    def arm_stop(self):
        self.source.start_preflight(); self.source.tick(); self.respond('preflight')
        self.controller._epochs[self.sid]=1
        self.assertTrue(self.source.start(self.sid,self.token)); self.respond('start')
        self.assertTrue(self.source.stop(self.sid,self.token))
        return self.source._pending[self.sid]
    def test_stop_timeout(self):
        request=self.arm_stop(); self.now=request.deadline+1
        self.source._expire_request(self.sid,request)
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified',False))
        self.assertFalse(self.source.start(self.sid,object()))
    def test_stop_invalid_response(self):
        request=self.arm_stop(); call=next(c for c in reversed(self.page.calls) if c[0]=='stop')
        call[2]({'invalid':True})
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified',False))
        self.assertFalse(self.source.start(self.sid,object()))
    def test_stop_not_confirmed_keeps_receive_unknown(self):
        self.arm_stop(); self.respond('stop',status='ERROR',cleanup_verified=False)
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified',False))
        self.assertFalse(self.source.start(self.sid,object()))
    def test_preflight_without_subscription_does_not_set_unknown_on_scope_change(self):
        self.source.start_preflight(); self.source.tick(); self.respond('preflight')
        ctx=self.source._contexts[self.sid]
        self.assertFalse(ctx.attempted)
        self.host._identity_epochs[self.sid] += 1
        self.source._retire(self.sid,ctx,'SCOPE_CHANGED')
        self.assertFalse(self.source.metadata(self.sid).get('receive_result_unverified',False))
    def test_clean_manual_stop_without_scope_drift_does_not_newly_mark_unknown(self):
        self.arm_stop(); self.respond('stop')
        # PDD's zero count is not proof of complete receipt; this test checks
        # only that the *scope-change* patch does not alter the manual path.
        self.assertFalse(self.source.metadata(self.sid).get('receive_result_unverified',False))
    def test_manual_stop_with_identity_drift_marks_unknown(self):
        self.source.start_preflight(); self.source.tick(); self.respond('preflight')
        self.controller._epochs[self.sid]=1
        self.assertTrue(self.source.start(self.sid,self.token)); self.respond('start')
        self.host._identity_epochs[self.sid] += 1
        self.assertTrue(self.source.stop(self.sid,self.token)); self.respond('stop')
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified',False))
    def test_scope_changes_without_poll_in_flight(self):
        self.source.start_preflight(); self.source.tick(); self.respond('preflight')
        self.controller._epochs[self.sid]=1
        self.assertTrue(self.source.start(self.sid,self.token)); self.respond('start')
        self.host._identity_epochs[self.sid] += 1
        self.source.tick()
        self.assertEqual(self.source._pending[self.sid].action, 'stop')
        self.respond('stop')
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified',False))
        self.assertFalse(self.source.start(self.sid,object()))
    def test_stop_reports_pending_work(self):
        self.arm_stop(); self.respond('stop',pending_count=1)
        # 585078b shipped two opposite expectations for this exact scenario:
        # PddStopIsolation (no mark) vs this test (mark). The restart-
        # exclusion semantics win -- pinduoduo restarts exclude history by
        # themselves, so a leftover queue entry is not a receive ambiguity
        # and must not raise the douyin warning (see PddStopIsolation).
        self.assertFalse(self.source.metadata(self.sid).get('receive_result_unverified',False))
    def test_stop_reported_active(self):
        self.arm_stop(); self.respond('stop',active=True)
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified',False))
    def test_stop_timeout_then_late_callback_keeps_receive_unknown(self):
        request=self.arm_stop(); call=next(c for c in reversed(self.page.calls) if c[0]=='stop')
        self.now=request.deadline+1; self.source._expire_request(self.sid,request)
        call[2](self.result(call))
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified',False))
        self.assertFalse(self.source.start(self.sid,object()))
    def test_capability_signal_reentrant_stop_marks_once(self):
        request=self.arm_stop(); observed=[]
        def on_changed(sid):
            if self.source.metadata(sid).get('receive_result_unverified') and not observed:
                observed.append(self.source.stop(sid,self.token))
        self.source.capability_changed.connect(on_changed)
        self.now=request.deadline+1; self.source._expire_request(self.sid,request)
        self.assertEqual(len(observed),1)
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified',False))
        self.assertEqual(sum(c[0]=='stop' for c in self.page.calls),1)
    def test_same_shop_is_still_blocked_across_new_source_instance(self):
        request=self.arm_stop(); self.now=request.deadline+1
        self.source._expire_request(self.sid,request)
        other=module.OwnedNativeStoreSource(self.host,platforms=('pinduoduo',),reader_source='function(){return null;}',account_script='({})')
        self.addCleanup(other.dispose)
        self.assertTrue(other.metadata(self.sid).get('receive_result_unverified',False))
if __name__=='__main__':
    names=['test_stop_timeout','test_stop_invalid_response','test_same_shop_is_still_blocked_across_new_source_instance','test_stop_not_confirmed_keeps_receive_unknown','test_stop_timeout_then_late_callback_keeps_receive_unknown','test_capability_signal_reentrant_stop_marks_once','test_stop_reports_pending_work','test_stop_reported_active','test_scope_changes_without_poll_in_flight','test_preflight_without_subscription_does_not_set_unknown_on_scope_change','test_clean_manual_stop_without_scope_drift_does_not_newly_mark_unknown','test_manual_stop_with_identity_drift_marks_unknown']
    suite=unittest.TestSuite(StopFailure(name) for name in names)
    result=unittest.TextTestRunner(verbosity=2).run(suite);sys.exit(not result.wasSuccessful())
