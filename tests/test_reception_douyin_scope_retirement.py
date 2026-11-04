"""Synthetic scope-retirement tests; no real account or database."""
import unittest
from types import SimpleNamespace
from ui.reception_shop_actions import NativeShopActions
from unittest.mock import patch
from tests import test_reception_store_source as qtf
from ui import reception_store_source as candidate

class StaleStopCandidate(unittest.TestCase):
 @classmethod
 def setUpClass(cls):qtf.OwnedNativeStoreSourceTests.setUpClass()
 def setUp(self):
  for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS','_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
   p=patch.object(candidate,name,set());p.start();self.addCleanup(p.stop)
  p=patch.object(qtf,'OwnedNativeStoreSource',candidate.OwnedNativeStoreSource);p.start();self.addCleanup(p.stop)
  self.f=qtf.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
  self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown);self.f.start()
 def test_host_account_change_is_unverified_even_if_stop_response_stale(self):
  self.f.host.account_states[self.f.sid]='unverified';self.f.source.tick();self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_host_identity_epoch_change_is_unverified(self):
  self.f.host._identity_epochs[self.f.sid]+=1;self.f.source.tick();self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_host_route_change_is_unverified(self):
  self.f.browser.current_route_kind='other';self.f.source.tick();self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_host_document_load_unverified(self):
  self.f.view.loadStarted.emit();self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_normal_stop_is_not_marked(self):
  self.assertTrue(self.f.source.stop(self.f.sid,self.f.token));self.f.respond('stop')
  self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified',False))
 def test_release_clean_and_relogin_same_store_stays_clear(self):
  self.assertFalse(self.f.source.release_session(self.f.sid)); self.f.respond('stop')
  self.assertTrue(self.f.source.release_session(self.f.sid))
  row=self.f.registry.create('douyin','same-store-relogin')
  sid=row['session_id']
  self.f.registry.bind_verified_identity(sid,{'success':True,'platform':'douyin',
   'shop_id':self.f.record['shop_id'],'user_id':'new-synthetic-operator'})
  self.assertFalse(self.f.source.metadata(sid).get('receive_result_unverified',False))
  record=self.f.registry.get(sid)
  profile=SimpleNamespace(persistentStoragePath=lambda:record['profile_dir'])
  page=qtf.Page(profile);view=qtf.View(page)
  self.f.host.browsers[sid]=SimpleNamespace(profile=profile,view=view,session=record,
   current_route_kind='chat_url',_disposed=False)
  self.f.host.page_states[sid]=('ready','');self.f.host.account_states[sid]='verified'
  self.f.host._identity_epochs[sid]=1;self.f.controller._epochs[sid]=1
  self.f.source.tick();self.assertEqual(page.calls[-1][0],'preflight')
  page.calls[-1][2](self.f.result(page.calls[-1]))
  token=object();self.assertTrue(self.f.source.start(sid,token))
  self.assertEqual(page.calls[-1][0],'start');page.calls[-1][2](self.f.result(page.calls[-1]))
  self.assertTrue(self.f.source.stop(sid,token));page.calls[-1][2](self.f.result(page.calls[-1]))
  self.assertFalse(self.f.source.metadata(sid).get('receive_result_unverified',False))
 def test_release_with_observed_pending_keeps_warning_for_same_store(self):
  self.f.source.tick();self.f.respond('poll',pending_count=1)
  self.assertFalse(self.f.source.release_session(self.f.sid));self.f.respond('stop',pending_count=1)
  row=self.f.registry.create('douyin','same-store-relogin')
  sid=row['session_id']
  self.f.registry.bind_verified_identity(sid,{'success':True,'platform':'douyin',
   'shop_id':self.f.record['shop_id'],'user_id':'new-synthetic-operator'})
  self.assertTrue(self.f.source.metadata(sid)['receive_result_unverified'])
 def test_dispose_clean_does_not_mark_same_store(self):
  self.assertFalse(self.f.source.dispose());self.f.respond('stop')
  self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified',False))
 def test_dispose_with_observed_pending_keeps_warning(self):
  self.f.source.tick();self.f.respond('poll',pending_count=1)
  self.assertFalse(self.f.source.dispose());self.f.respond('stop',pending_count=1)
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_host_disposed_clean_stop_does_not_mark(self):
  self.f.host._disposed=True
  self.assertTrue(self.f.source.stop(self.f.sid,self.f.token));self.f.respond('stop')
  self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified',False))
 def test_host_disposed_pending_stop_marks_unknown(self):
  self.f.source.tick();self.f.respond('poll',pending_count=1)
  self.f.host._disposed=True
  self.assertTrue(self.f.source.stop(self.f.sid,self.f.token));self.f.respond('stop',pending_count=1)
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_detected_scope_change_before_host_disposal_is_sticky(self):
  self.f.host._identity_epochs[self.f.sid]+=1;self.f.source.tick()
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
  self.f.host._disposed=True;self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_scope_changed_before_host_disposal_without_tick_marks_unknown(self):
  self.f.host._identity_epochs[self.f.sid]+=1;self.f.host._disposed=True
  self.assertTrue(self.f.source.stop(self.f.sid,self.f.token));self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_scope_changed_before_source_dispose_without_tick_marks_unknown(self):
  self.f.host._identity_epochs[self.f.sid]+=1
  self.assertFalse(self.f.source.dispose());self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_scope_changed_before_release_without_tick_marks_unknown(self):
  self.f.host._identity_epochs[self.f.sid]+=1
  self.assertFalse(self.f.source.release_session(self.f.sid));self.f.respond('stop')
  row=self.f.registry.create('douyin','same-store-relogin');sid=row['session_id']
  self.f.registry.bind_verified_identity(sid,{'success':True,'platform':'douyin',
   'shop_id':self.f.record['shop_id'],'user_id':'new-synthetic-operator'})
  self.assertTrue(self.f.source.metadata(sid)['receive_result_unverified'])
 def test_registry_read_reentrant_completed_stop_does_not_dispatch_twice(self):
  get=self.f.registry.get; triggered=[False]
  def nested(sid):
   if not triggered[0]:
    triggered[0]=True
    self.assertTrue(self.f.source.stop(self.f.sid,self.f.token))
    self.f.respond('stop')
   return get(sid)
  with patch.object(self.f.registry,'get',side_effect=nested):
   self.assertTrue(self.f.source.stop(self.f.sid,self.f.token))
  self.assertEqual(sum(call[0]=='stop' for call in self.f.page.calls),1)
  state=self.f.source.metadata(self.f.sid)
  self.assertTrue(state['cleanup_confirmed']);self.assertTrue(state['cleanup_done'])
  self.assertFalse(state.get('receive_result_unverified',False))
 def make_real_shop_actions(self):
  host=self.f.host;host._deleting_sessions=set();host._identity_pending={}
  host._label_authorizations={};host.workers=[];host.shop_login=None
  host.cache_observer=None;host.shop_labels=None;host.store_runtime=None
  host.store_source=self.f.source;host._set_auto_enabled=lambda sid,enabled:None
  host.fleet=SimpleNamespace(pause=lambda ids:self.f.source.stop(ids[0],self.f.token))
  def release_controller(sid):
   self.f.controller._epochs[sid]=self.f.controller._epochs.get(sid,0)+1
   return True
  host.auto_controller=SimpleNamespace(release_session=release_controller)
  return NativeShopActions(host,workspace_root=self.f.folder.name,forget_login=lambda _:True)
 def test_real_delete_pause_with_deliberate_epoch_changes_stays_clear(self):
  actions=self.make_real_shop_actions();actions._pause(self.f.sid)
  self.assertEqual(sum(c[0]=='stop' for c in self.f.page.calls),1)
  self.assertEqual(self.f.host._identity_epochs[self.f.sid],2)
  self.assertEqual(self.f.controller._epochs[self.f.sid],2)
  self.f.respond('stop');actions._pause(self.f.sid)
  self.assertTrue(actions._ready[self.f.sid]['source'])
  self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified',False))
  row=self.f.registry.create('douyin','same-store-relogin');sid=row['session_id']
  self.f.registry.bind_verified_identity(sid,{'success':True,'platform':'douyin',
   'shop_id':self.f.record['shop_id'],'user_id':'new-synthetic-operator'})
  self.assertFalse(self.f.source.metadata(sid).get('receive_result_unverified',False))
 def test_real_delete_pause_after_preexisting_scope_drift_marks_unknown(self):
  self.f.host._identity_epochs[self.f.sid]+=1
  actions=self.make_real_shop_actions();actions._pause(self.f.sid);self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_real_delete_pause_with_pending_marks_unknown(self):
  self.f.source.tick();self.f.respond('poll',pending_count=1)
  actions=self.make_real_shop_actions();actions._pause(self.f.sid);self.f.respond('stop',pending_count=1)
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_scope_failure_warning_reentrant_stop_idempotent(self):
  self.f.source.capability_changed.connect(lambda sid:self.f.source.stop(sid,self.f.token))
  self.f.host.account_states[self.f.sid]='unverified';self.f.source.tick()
  self.assertEqual(sum(c[0]=='stop' for c in self.f.page.calls),1);self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

class PddIsolation(unittest.TestCase):
 @classmethod
 def setUpClass(cls):qtf.OwnedNativeStorePinduoduoSourceTests.setUpClass()
 def setUp(self):
  for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS','_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
   p=patch.object(candidate,name,set());p.start();self.addCleanup(p.stop)
  p=patch.object(qtf,'OwnedNativeStoreSource',candidate.OwnedNativeStoreSource);p.start();self.addCleanup(p.stop)
  self.f=qtf.OwnedNativeStorePinduoduoSourceTests('test_pdd_release_requires_stop_ack_and_never_restarts')
  self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
  self.f.source.start_preflight();self.f.source.tick();self.f.respond('preflight');self.f.controller._epochs[self.f.sid]=1
  self.assertTrue(self.f.source.start(self.f.sid,self.f.token));self.f.respond('start')
 def test_pdd_scope_change_keeps_its_own_receive_warning(self):
  self.f.host.account_states[self.f.sid]='unverified';self.f.source.tick();self.f.respond('stop')
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
  self.assertIn(('pinduoduo', self.f.record['shop_id']), self.f.source._receive_unverified_shops)
  self.assertNotIn(('douyin', self.f.record['shop_id']), self.f.source._receive_unverified_shops)
if __name__=='__main__':unittest.main()
