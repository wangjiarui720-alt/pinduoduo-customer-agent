"""Capacity diagnostics only; synthetic accounts, real runtime and scheduler."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from dataclasses import replace
from unittest.mock import patch
from tests import test_reception_store_runtime as fixtures
from tests.test_reception_fleet import Registry, record
from tests.test_reception_native_status_contract import _status_text
from core.reception_fleet import ReceptionFleet

class RuntimeAdapter:
    def __init__(self,r,records):self.r,self.records=r,records
    def inspect(self,sid):return {**self.records[sid], 'ready':True,'can_send':True}
    def set_enabled(self,sid,enabled):
        result=self.r.enable(sid,enabled)
        return result
    def metadata(self,sid):return self.r.metadata(sid)

class DiagnosticTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): fixtures.ReceptionStoreRuntimeTests.setUpClass()
 def setUp(self):
  self.f=fixtures.ReceptionStoreRuntimeTests('test_recheck_records_fixed_failure_without_exception_payload');self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.stack=__import__('contextlib').ExitStack();self.addCleanup(self.stack.close)
  self.stack.enter_context(patch('ui.reception_store_runtime.store_enable_guard_reason',return_value=None))
 def fleet(self,sid):
  records={sid:record(sid,shop='synthetic-shop',operator='synthetic-operator')}
  return ReceptionFleet(Registry(records),{'douyin':RuntimeAdapter(self.f.runtime,records)})
 def assert_diagnostic(self,state,code):
  self.assertEqual(state['reason'],code)
  self.assertFalse(state['enabled']);self.assertFalse(state['requested']);self.assertTrue(state['cleanup_ok'])
  text=_status_text({**state,'preflight_phase':'CHECKED','preflight_ready':True})
  self.assertIn('容量已满',text);self.assertIn('未启动',text);self.assertNotIn('可开启',text)
 def test_deleted_session_limit_surfaces(self):
  f=self.f;f.runtime.max_sessions=1
  self.assertTrue(f.runtime.enable(f.sid,True)['ready']);f.runtime.enable(f.sid,False)
  f.fixture.registry.remove(f.sid)
  new=f.fixture.registry.create('douyin','synthetic-relogin')['session_id']
  fleet=self.fleet(new);state=fleet.enable([new])['stores'][new]
  self.assert_diagnostic(state,'SESSION_LIMIT');self.assertIn(f.sid,f.runtime._runs)
 def test_scheduler_limit_surfaces_without_releasing_shop(self):
  f=self.f
  from core.reception_store_dispatch import StoreDispatchScheduler
  f.scheduler=StoreDispatchScheduler(clock=lambda:f.fixture.now,max_shops=1)
  f.runtime.scheduler=f.scheduler
  scope=replace(f.scope,shop_id='other-synthetic-shop')
  self.assertEqual(f.scheduler.arm(scope,1).status,'BASELINE_PENDING');f.scheduler.pause(scope)
  state=self.fleet(f.sid).enable([f.sid])['stores'][f.sid]
  self.assert_diagnostic(state,'SHOP_LIMIT');self.assertIn((scope.platform,scope.shop_id),f.scheduler._shops)
 def test_reentrant_manual_stop_and_enable_preserves_stop(self):
  from tests.test_reception_fleet import Adapter
  sid='synthetic-sid';records={sid:record(sid)};adapter=Adapter(records)
  fleet=ReceptionFleet(Registry(records),{'douyin':adapter})
  def start_with_reentry(session_id,enabled):
   if enabled:
    adapter.states[sid]={'enabled':False,'ready':False,'phase':'OFF','reason':'SESSION_LIMIT'}
    fleet.disable([sid]);fleet.enable([sid])
    return {'enabled':False,'reason':'SESSION_LIMIT'}
   adapter.states[sid]={'enabled':False,'ready':False,'phase':'PAUSED','reason':'EXPLICIT_PAUSE'}
   return adapter.states[sid]
  adapter.set_enabled=start_with_reentry
  state=fleet.enable([sid])['stores'][sid]
  self.assertFalse(state['requested']);self.assertFalse(state['enabled']);self.assertNotEqual(state['reason'],'SESSION_LIMIT')
  self.assertFalse(adapter.states[sid]['enabled'])
 def test_stop_failure_is_never_reported_as_capacity(self):
  from tests.test_reception_fleet import Adapter
  sid='synthetic-sid';records={sid:record(sid)};adapter=Adapter(records)
  def fail_stop(session_id,enabled):
   if enabled:return {'enabled':False,'reason':'SESSION_LIMIT'}
   raise RuntimeError('synthetic')
  adapter.set_enabled=fail_stop
  state=ReceptionFleet(Registry(records),{'douyin':adapter}).enable([sid])['stores'][sid]
  self.assertEqual(state['phase'],'STOP_UNVERIFIED');self.assertTrue(state['stop_unverified'])
  self.assertIn('待核验',_status_text({**state,'preflight_ready':True}))
 def test_identity_change_takes_priority_over_capacity_return(self):
  from tests.test_reception_fleet import Adapter
  sid='synthetic-sid';records={sid:record(sid)};adapter=Adapter(records)
  def start(session_id,enabled):
   if enabled:
    records[sid]['shop_id']='another-shop'
    adapter.views[sid]['shop_id']='another-shop'
    return {'enabled':False,'reason':'SESSION_LIMIT'}
   adapter.states[sid]={'enabled':False,'ready':False,'phase':'PAUSED','reason':'EXPLICIT_PAUSE'}
  adapter.set_enabled=start
  state=ReceptionFleet(Registry(records),{'douyin':adapter}).enable([sid])['stores'][sid]
  self.assertEqual(state['reason'],'BINDING_CHANGED')
  self.assertFalse(state['enabled'])
 def test_pending_delivery_takes_priority_over_capacity_return(self):
  from tests.test_reception_fleet import Adapter
  sid='synthetic-sid';records={sid:record(sid)};adapter=Adapter(records)
  def start(session_id,enabled):
   adapter.states[sid]={'enabled':False,'ready':False,'phase':'PAUSED','reason':'NOT_ENABLED',
                        'unverified_dispatch':True,'dispatch_pending':False}
   if enabled:return {'enabled':False,'reason':'SHOP_LIMIT'}
  adapter.set_enabled=start
  state=ReceptionFleet(Registry(records),{'douyin':adapter}).enable([sid])['stores'][sid]
  self.assertEqual(state['reason'],'DELIVERY_UNVERIFIED')
  self.assertEqual(state['phase'],'STOP_UNVERIFIED')
 def test_malformed_reason_uses_original_backend_check(self):
  from tests.test_reception_fleet import Adapter
  for malformed in ([], {}, None, 5):
   with self.subTest(reason=malformed):
    sid='synthetic-sid';records={sid:record(sid)};adapter=Adapter(records)
    original=adapter.set_enabled
    def start(session_id,enabled):
     original(session_id,enabled)
     if enabled:return {'enabled':False,'reason':malformed}
    adapter.set_enabled=start
    state=ReceptionFleet(Registry(records),{'douyin':adapter}).enable([sid])['stores'][sid]
    self.assertEqual((state['phase'],state['reason']),('RUNNING','BACKEND_READY'))
 def test_failed_preflight_capacity_is_not_reported_as_available(self):
  text=_status_text({'phase':'OFF','reason':'NOT_ENABLED','enabled':False,'preflight_phase':'FAILED','preflight_reason':'SESSION_LIMIT'})
  self.assertIn('容量已满',text);self.assertIn('未启动',text)
 def test_unverified_stop_takes_priority(self):
  text=_status_text({'reason':'SESSION_LIMIT','phase':'STOP_UNVERIFIED','enabled':False,'stop_unverified':True,'preflight_ready':True})
  self.assertIn('待核验',text);self.assertNotIn('容量已满',text)
 def test_unverified_delivery_takes_priority(self):
  text=_status_text({'reason':'SHOP_LIMIT','phase':'PAUSED','enabled':False,'unverified_dispatch':True,'preflight_ready':True})
  self.assertIn('待核验',text);self.assertNotIn('容量已满',text)






class CapacityShopManagerDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_reception_shop_manager import ReceptionShopManagerTests
        ReceptionShopManagerTests.setUpClass()

    def test_capacity_failure_reaches_actual_shop_manager_cell(self):
        from types import SimpleNamespace
        from tests.test_reception_shop_manager import ReceptionShopManagerTests
        fixture = ReceptionShopManagerTests('test_compact_table_keeps_name_number_and_copy_usable_without_changing_shop')
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.host.fleet = SimpleNamespace(
            store_metadata=lambda sid: {'phase': 'PAUSED', 'reason': 'SESSION_LIMIT',
                'enabled': False, 'preflight_phase': 'CHECKED', 'preflight_ready': True},
            pdd=SimpleNamespace(backend_session_binding=lambda sid: {}))
        fixture.host._fleet_store_text = _status_text
        fixture.ui._row_snapshot = None
        fixture.ui.refresh_sessions()
        index = fixture.row(fixture.b['session_id'])
        text = fixture.ui.table.item(index, 3).text()
        self.assertIn('容量已满', text)
        self.assertIn('未启动', text)
        self.assertNotIn('可开启', text)
        fixture.assert_read_only()


class CapacityCoordinatorPriorityTests(unittest.TestCase):
    def make_coordinator(self):
        from tests.test_reception_fleet_ui import PureCoordinatorHarness, coordinator_record
        records = {'dy': coordinator_record('dy')}
        return PureCoordinatorHarness(records), records

    def test_new_identity_blocker_wins_over_stale_capacity(self):
        coordinator, records = self.make_coordinator()
        coordinator._occupied_sessions = lambda: {'other-' + str(i) for i in range(16)}
        coordinator.preflight(['dy'])
        self.assertEqual(coordinator.store_metadata('dy')['preflight_reason'], 'SESSION_LIMIT')
        records['dy']['shop_id'] = ''
        coordinator.start(['dy'])
        state = coordinator.store_metadata('dy')
        self.assertEqual(state['reason'], 'STORE_GUARD_IDENTITY_UNVERIFIED')
        text = _status_text(state)
        self.assertIn('身份尚未核验', text)
        self.assertNotIn('容量已满', text)
        self.assertEqual(coordinator.adapter.enables, [])

    def test_standalone_failed_capacity_preflight_is_still_visible(self):
        coordinator, _ = self.make_coordinator()
        coordinator._occupied_sessions = lambda: {'other-' + str(i) for i in range(16)}
        coordinator.preflight(['dy'])
        state = coordinator.store_metadata('dy')
        self.assertEqual((state['phase'], state['reason']), ('OFF', 'NOT_ENABLED'))
        self.assertIn('容量已满', _status_text(state))

    def test_failed_preflight_after_explicit_pause_is_still_visible(self):
        coordinator, _ = self.make_coordinator()
        coordinator.start(['dy'])
        self.assertTrue(coordinator.store_metadata('dy')['enabled'])
        coordinator.pause(['dy'])
        state = coordinator.store_metadata('dy')
        self.assertEqual((state['phase'], state['reason']), ('PAUSED', 'EXPLICIT_PAUSE'))
        coordinator._occupied_sessions = lambda: {'other-' + str(i) for i in range(16)}
        coordinator.preflight(['dy'])
        state = coordinator.store_metadata('dy')
        self.assertEqual(state['preflight_reason'], 'SESSION_LIMIT')
        self.assertIn('容量已满', _status_text(state))

    def test_checked_preflight_does_not_hide_new_identity_block(self):
        coordinator, records = self.make_coordinator()
        coordinator.preflight(['dy'])
        coordinator.tick()
        state = coordinator.store_metadata('dy')
        self.assertTrue(state['preflight_ready'])
        records['dy']['shop_id'] = ''
        coordinator.start(['dy'])
        state = coordinator.store_metadata('dy')
        self.assertEqual(state['reason'], 'STORE_GUARD_IDENTITY_UNVERIFIED')
        text = _status_text(state)
        self.assertIn('身份尚未核验', text)
        self.assertNotIn('可开启', text)
