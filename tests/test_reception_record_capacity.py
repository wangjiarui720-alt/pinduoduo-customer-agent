import os
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from tests import test_reception_capacity_diagnostics as fixture
from core.reception_store_dispatch import StoreCohort, StoreDispatchScheduler, StorePendingCandidate
from ui.reception_store_runtime import SOURCE_CAPABILITY_V3
from ui.reception_status_reporter import _fixed_state
from ui.native_reception import NativeReceptionUI

class CapacityTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.DiagnosticTests.setUpClass()

    def setUp(self):
        self.case = fixture.DiagnosticTests('test_scheduler_limit_surfaces_without_releasing_shop')
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def running(self, cap=2):
        f=self.case.f
        f.scheduler=StoreDispatchScheduler(clock=lambda: f.fixture.now,max_records=cap)
        f.runtime.scheduler=f.scheduler
        fleet=self.case.fleet(f.sid)
        self.assertEqual(fleet.enable([f.sid])['stores'][f.sid]['phase'],'RUNNING')
        self.assertEqual(len(f.scheduler._records),2)
        return f,fleet

    def test_full_flow_capacity_is_visible_without_any_auto_resume(self):
        f,fleet=self.running()
        token=f.source.started[-1][1]
        f.source.emit_event(f.sid,token,name='fresh-record')
        meta=f.runtime.metadata(f.sid)
        self.assertEqual((meta['enabled'],meta['reason']),(False,'RECORD_LIMIT'))
        self.assertEqual((meta['dispatch_diagnostics']['record_count'],meta['dispatch_diagnostics']['record_capacity']), (2,2))
        self.assertEqual(meta['dispatch_diagnostics']['record_scope'],'scheduler')
        state=fleet.reconcile()['stores'][f.sid]
        self.assertEqual((state['enabled'],state['requested'],state['reason']),(False,False,'RECORD_LIMIT'))
        self.assertIn('容量不足',NativeReceptionUI._fleet_store_text(state))
        report=_fixed_state(meta)
        self.assertEqual(report['dispatch_diagnostics']['record_scope'],'scheduler')
        self.assertEqual(report['dispatch_diagnostics']['record_count'],2)
        self.assertEqual(report['dispatch_diagnostics']['record_capacity'],2)
        self.assertNotIn('fresh-record',str(report))

    def test_baseline_larger_than_capacity_reports_limit_atomically(self):
        f=self.case.f
        f.scheduler=StoreDispatchScheduler(clock=lambda: f.fixture.now,max_records=2)
        f.runtime.scheduler=f.scheduler
        other=replace(f.scope,shop_id='synthetic-other-shop')
        self.assertEqual(f.scheduler.arm(other,1).status,'BASELINE_PENDING')
        cohort=StoreCohort(other,1,f.fixture.now,(f.case.ref('synthetic-other'),),
            source='verified_store_cohort',complete=True,message_identity_verified=True,
            association_verified=True,generation_verified=True)
        self.assertEqual(f.scheduler.install_baseline(cohort).status,'READY')
        fleet=self.case.fleet(f.sid)
        state=fleet.enable([f.sid])['stores'][f.sid]
        self.assertFalse(state['enabled'])
        self.assertFalse(state['requested'])
        self.assertEqual(state['reason'],'RECORD_LIMIT')
        self.assertIn('容量不足',NativeReceptionUI._fleet_store_text(state))
        diag=f.runtime.metadata(f.sid)['dispatch_diagnostics']
        self.assertEqual((diag['record_count'],diag['record_capacity']),(1,2))
        self.assertEqual(diag['record_scope'],'scheduler')

    def test_pending_admission_preserves_capacity_reason(self):
        f=self.case.f
        f.scheduler=StoreDispatchScheduler(clock=lambda: f.fixture.now,max_records=1)
        f.runtime.scheduler=f.scheduler
        f.source.capabilities=dict(SOURCE_CAPABILITY_V3)
        f.source.on_start=lambda sid,token: None
        f.runtime.enable(f.sid,True)
        token=f.source.started[-1][1]
        f.emit_sdk_cut(f.sid,token)
        f.emit_sdk_event(f.sid,token,name='synthetic-realtime')
        scope,generation,run_token,_=f.runtime.pending_context(f.sid)
        pending=StorePendingCandidate(scope,generation,f.case.ref('synthetic-pending','B'),f.fixture.now,
            account_verified=True,message_identity_verified=True,association_verified=True,
            direction_verified=True,generation_verified=True,latest_incoming_verified=True,
            pending_reply_verified=True,observation_complete=True)
        result=f.runtime.submit_pending(f.sid,run_token,pending)
        self.assertEqual((result.status,result.reason),('PAUSED','RECORD_LIMIT'))
        state=f.runtime.metadata(f.sid)
        self.assertFalse(state['enabled'])
        self.assertEqual(state['reason'],'RECORD_LIMIT')

    def test_record_limit_survives_source_cleanup_not_ready(self):
        f,fleet=self.running()
        adapter=fleet.adapters['douyin']
        original=adapter.inspect
        def inspect(sid):
            view=original(sid)
            if not f.runtime.metadata(sid)['enabled']:
                view.update(ready=False,can_send=False)
            return view
        adapter.inspect=inspect
        f.source.emit_event(f.sid,f.source.started[-1][1],name='fresh-record')
        state=fleet.reconcile()['stores'][f.sid]
        self.assertEqual(state['reason'],'RECORD_LIMIT')
        self.assertFalse(state['enabled'])

    def test_unknown_send_has_priority_over_full_capacity(self):
        f,fleet=self.running()
        adapter=fleet.adapters['douyin']
        original=adapter.metadata
        def metadata(sid):
            return {**original(sid), 'unverified_dispatch':True, 'dispatch_pending':False}
        f.source.emit_event(f.sid,f.source.started[-1][1],name='fresh-record')
        adapter.metadata=metadata
        state=fleet.reconcile()['stores'][f.sid]
        self.assertEqual(state['reason'],'DELIVERY_UNVERIFIED')
        self.assertEqual(state['phase'],'STOP_UNVERIFIED')
        self.assertIn('待核验',NativeReceptionUI._fleet_store_text(state))

    def test_reporter_omits_invalid_capacity_and_private_fields(self):
        for count,capacity in ((True,2),(-1,2),(3,2),(1,False),(1,65537)):
            with self.subTest(count=count,capacity=capacity):
                value={'dispatch_diagnostics':{'transitions':[], 'record_scope':'scheduler',
                    'record_count':count,'record_capacity':capacity,'private':'PRIVATE'}}
                out=_fixed_state(value)['dispatch_diagnostics']
                self.assertNotIn('record_count',out)
                self.assertNotIn('record_capacity',out)
                self.assertNotIn('PRIVATE',str(out))


class ReceiveWarningPriorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import test_reception_receive_status_ui as ui_fixture
        ui_fixture.Integration.setUpClass()

    def test_receive_unknown_preserves_capacity_cause_in_real_ui(self):
        from tests import test_reception_receive_status_ui as ui_fixture
        case=ui_fixture.Integration('test_signal_refreshes_current_card_and_real_table_with_other_shop_unchanged')
        case.setUp()
        self.addCleanup(case.tearDown)
        case.rows[case.sid].update(phase='PAUSED',reason='RECORD_LIMIT',enabled=False,requested=False)
        case.source.rows[case.sid]=True
        case.emit_and_wait(case.sid)
        text=case.ui.auto_status_label.text()
        self.assertIn('接收结果待核验',text)
        self.assertIn('容量不足',text)
        row=case.row_text(case.sid)
        self.assertIn('接收结果待核验',row)
        self.assertIn('容量不足',row)
        case.assert_preserved()


if __name__=='__main__': unittest.main(verbosity=2)
