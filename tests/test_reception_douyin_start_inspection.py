"""Start cut isolated JS + fake Qt test; no real account/database."""
import json
import shutil
import subprocess
from pathlib import Path
import unittest
from unittest.mock import patch
from tests import test_reception_douyin_native_ingress as jsf
from tests import test_reception_store_source as qtf

from ui import reception_store_source as candidate

class ReaderTests(unittest.TestCase):
 def run_case(self,steps,**options):
  return jsf.DouyinNativeIngressTests('test_install_synchronous_callbacks_and_all_loaded_ids_are_excluded').run_case(steps,**options)
 def test_unknown_callback_pauses_and_unsubscribes(self):
  o=self.run_case([{'action':'start'},{'kind':'model','id':'OFFICIAL_MESSAGE_SYNC'},{'kind':'callback','id':'OFFICIAL_MESSAGE_SYNC'},{'action':'poll'}],installCallback=True)
  s=o['results'][0]; self.assertEqual(s['status'],'BLOCKED'); self.assertIn('INGRESS_START_CALLBACK_UNVERIFIED',s['diagnostics']); self.assertEqual(s['loaded_id_count'],1)
  self.assertTrue(s['unsubscribe_called']);self.assertTrue(s['cleanup_verified']);self.assertFalse(s['start_acknowledged']);self.assertEqual(o['unsubscribeCalls'],1);self.assertEqual(o['results'][1]['events'],[])
 def test_preloaded_exact_history_synchronous_replay_remains_unverified(self):
  o=self.run_case([{'kind':'model','id':'OFFICIAL_MESSAGE_SYNC'},{'action':'start'},{'kind':'callback','id':'OFFICIAL_MESSAGE_SYNC'},{'action':'poll'}],installCallback=True)
  self.assertEqual(o['results'][0]['status'],'BLOCKED');self.assertEqual(o['results'][0]['loaded_id_count'],2);self.assertEqual(o['results'][1]['events'],[]);self.assertEqual(o['unsubscribeCalls'],1)
 def test_known_same_id_conflicting_content_is_unverified(self):
  o=self.run_case([{'kind':'model','id':'OFFICIAL_MESSAGE_SYNC','fields':{'content':'CONFLICT'}},{'action':'start'}],installCallback=True)
  self.assertEqual(o['results'][0]['status'],'BLOCKED');self.assertIn('INGRESS_START_CALLBACK_UNVERIFIED',o['results'][0]['diagnostics'])
 def test_nontext_and_incomplete_callbacks_are_unverified(self):
  old="if(p.installCallback)fn(raw('OFFICIAL_MESSAGE_SYNC'));"
  for raw in ("raw('OFFICIAL_MESSAGE_SYNC',{type:2000})", "raw('OFFICIAL_MESSAGE_SYNC',{ext:{}})"):
   with self.subTest(raw=raw), patch.object(jsf,'HARNESS',jsf.HARNESS.replace(old,'if(p.installCallback)fn('+raw+');')):
    o=self.run_case([{'action':'start'}],installCallback=True)
    self.assertEqual(o['results'][0]['status'],'BLOCKED');self.assertIn('INGRESS_START_CALLBACK_UNVERIFIED',o['results'][0]['diagnostics'])
 def test_normal_new_post_cut_callback_still_delivers(self):
  o=self.run_case([{'action':'start'},{'kind':'callback'},{'kind':'model'},{'action':'poll'}]);self.assertEqual(len(o['results'][-1]['events']),1)
 def test_failed_unsubscribe_is_not_claimed_confirmed(self):
  o=self.run_case([{'action':'start'}],installCallback=True,unsubscribeThrows=True)
  s=o['results'][0];self.assertFalse(s['cleanup_verified']);self.assertIn('INGRESS_START_CALLBACK_UNVERIFIED',s['diagnostics']);self.assertIn('INGRESS_UNSUBSCRIBE_FAILED',s['diagnostics'])
 def test_account_changes_before_synchronous_callback_remains_unknown(self):
  original='if(p.installCallback)fn(raw(\'OFFICIAL_MESSAGE_SYNC\'));'
  substitute='if(p.installCallback){if(p.installAccountChange)accountOk=false;fn(raw(\'OFFICIAL_MESSAGE_SYNC\'));}'
  self.assertEqual(jsf.HARNESS.count(original),1)
  with patch.object(jsf,'HARNESS',jsf.HARNESS.replace(original,substitute)):
   o=self.run_case([{'action':'start'}],installCallback=True,installAccountChange=True)
  s=o['results'][0];self.assertEqual(s['status'],'BLOCKED');self.assertFalse(s['account_verified'])
  self.assertIn('INGRESS_START_CALLBACK_UNVERIFIED',s['diagnostics']);self.assertTrue(s['unsubscribe_called'])
 def test_subscribe_failure_after_callback_keeps_unknown(self):
  for option in ('subscribeThrows','invalidHandle'):
   with self.subTest(option=option):
    o=self.run_case([{'action':'start'}],installCallback=True,**{option:True})
    s=o['results'][0];self.assertFalse(s['active']);self.assertIn('INGRESS_START_CALLBACK_UNVERIFIED',s['diagnostics']);self.assertFalse(s['cleanup_verified'])
 def test_new_reader_rejects_old_owned_state_by_missing_protocol(self):
  harness=jsf.HARNESS.replace('const run=eval(p.source),results=[];', 'let run=eval(p.source);const results=[];')
  harness=harness.replace("if(a.kind==='clock'){", "if(a.kind==='switchReader'){run=eval(p.newSource);continue;}\n if(a.kind==='clock'){")
  inp={'source':(Path(__file__).resolve().parent/'fixtures/reception_douyin_start_v0.js').read_text('utf-8'),
       'newSource':jsf.SOURCE,
       'steps':[{'action':'start'},{'kind':'switchReader'},{'action':'start'}]}
  out=subprocess.run([shutil.which('node'),'-e',harness],input=json.dumps(inp),capture_output=True,text=True,check=True,timeout=10)
  before,after=json.loads(out.stdout)['results']
  self.assertEqual(before['status'],'STARTED');self.assertEqual(after['status'],'ACTIVE');self.assertIsNone(after['start_inspection'])

class QtTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): qtf.OwnedNativeStoreSourceTests.setUpClass()
 def setUp(self):
  for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS','_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
   p=patch.object(candidate,name,set());p.start();self.addCleanup(p.stop)
  p=patch.object(qtf,'OwnedNativeStoreSource',candidate.OwnedNativeStoreSource);p.start();self.addCleanup(p.stop)
  self.f=qtf.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe');self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
  self.f.preflight();self.f.controller._epochs[self.f.sid]=1;self.assertTrue(self.f.source.start(self.f.sid,self.f.token))
 def respond_ambiguous(self):
  self.f.respond('start',status='BLOCKED',active=False,unsubscribe_called=True,cleanup_verified=True,
   start_acknowledged=False,loaded_id_exclusion_verified=False,registration_cut=None,last_sequence=1,
   diagnostics=['INGRESS_START_CALLBACK_UNVERIFIED'],cleanup_reason='invalid_state')
 def test_no_baseline_and_unknown_survives_cleanup(self):
  # 2026-11-25 良性启动竞态：安装窗口撞消息回调不再打「接收结果未验证」
  # 标（原实现店铺级封锁 TTL 退避，积压多的新店永不接管）；retire 由
  # REQUEST 编排层重新拉起，start 可立即重启并正常建基线。
  self.respond_ambiguous();self.assertEqual(self.f.baselines,[]);self.assertEqual(self.f.events,[])
  self.assertFalse(self.f.source._receive_result_unverified(self.f.sid))
  # retire 已发生（fleet 状态机重新拉起，restart 链路由真机验证）。
  self.assertEqual(self.f.source.states.get(self.f.sid,{}).get('reason'),'REQUEST_FAILED')
 def test_warning_reentrant_stop_does_not_arm(self):
  self.f.source.capability_changed.connect(lambda sid:self.f.source.stop(sid,self.f.token))
  self.respond_ambiguous();self.assertFalse(self.f.source._receive_result_unverified(self.f.sid));self.assertEqual(self.f.events,[]);self.assertEqual(self.f.baselines,[])
  # retire 发 capability_changed，重入的 stop 钩子发出一次清理请求。
  self.assertEqual(sum(call[0]=='stop' for call in self.f.page.calls),1)
 def test_first_start_timeout_is_unknown_no_retry_and_late_result_cannot_arm(self):
  self.f.now+=self.f.source.timeout+1;self.f.source.tick()
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
  self.f.respond('start')
  self.assertEqual(len(self.f.baselines),0);self.assertEqual(len(self.f.events),0)
  self.assertEqual(sum(call[0]=='start' for call in self.f.page.calls),1)
 def test_missing_start_protocol_is_unknown(self):
  self.f.respond('start',start_inspection=None)
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
  self.assertEqual(self.f.baselines,[])
 def test_stopping_start_in_flight_is_unknown(self):
  self.assertTrue(self.f.source.stop(self.f.sid,self.f.token))
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

class PddTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): qtf.OwnedNativeStorePinduoduoSourceTests.setUpClass()
 def setUp(self):
  for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS','_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
   p=patch.object(candidate,name,set());p.start();self.addCleanup(p.stop)
  p=patch.object(qtf,'OwnedNativeStoreSource',candidate.OwnedNativeStoreSource);p.start();self.addCleanup(p.stop)
  self.f=qtf.OwnedNativeStorePinduoduoSourceTests('test_pdd_release_requires_stop_ack_and_never_restarts');self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
  self.f.source.start_preflight();self.f.source.tick();self.f.respond('preflight');self.f.controller._epochs[self.f.sid]=1
  self.assertTrue(self.f.source.start(self.f.sid,self.f.token))
 def test_pdd_start_does_not_require_douyin_protocol(self):
  self.f.respond('start');self.assertEqual(len(self.f.baselines),1)
  self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified',False))
 def test_pdd_start_timeout_is_unknown_and_does_not_retry(self):
  # Douyin and PDD start/poll callbacks can lose or duplicate work, so a failed
  # start becomes receive-unverified before it can reach the generic retry
  # fallback (MAX_START_RETRIES applies only to other source contracts): the
  # start may already have installed a subscription whose callback was lost.
  # PDD therefore matches Douyin here rather than keeping the old retry path.
  self.f.now+=self.f.source.timeout+1;self.f.source.tick()
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
  self.assertEqual(self.f.source._contexts[self.f.sid].start_retries,0)
if __name__=='__main__':unittest.main()
