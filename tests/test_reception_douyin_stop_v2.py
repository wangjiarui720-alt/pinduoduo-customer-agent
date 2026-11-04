"""Stop v2 synthetic tests; no live page, customer account, or real DB."""
import ast, importlib.util, json, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from tests import test_reception_douyin_native_ingress as jsf
from tests import test_reception_store_source as qtf
from ui import reception_store_source as candidate
ROOT=Path(__file__).resolve().parents[1]
READER=(ROOT/'core/reception_douyin_native_ingress_v2.js').read_text(encoding='utf8')
OLD=(ROOT/'core/reception_douyin_native_ingress.js').read_text(encoding='utf8')

class StopV2(unittest.TestCase):
 @classmethod
 def setUpClass(cls):qtf.OwnedNativeStoreSourceTests.setUpClass()
 def setUp(self):
  for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS','_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
   p=patch.object(candidate,name,set());p.start();self.addCleanup(p.stop)
  p=patch.object(qtf,'OwnedNativeStoreSource',candidate.OwnedNativeStoreSource);p.start();self.addCleanup(p.stop)
  self.f=qtf.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
  self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown);self.f.start()
 def js(self,steps):
  harness=jsf.HARNESS.replace('const run=eval(p.source),results=[];','let run=eval(p.source),results=[];').replace("if(a.kind==='clock'){","if(a.kind==='reader'){run=eval(a.source);continue;}\n if(a.kind==='clock'){")
  p=subprocess.run([shutil.which('node'),'-e',harness],input=json.dumps({'source':READER,'steps':steps}),capture_output=True,encoding='utf8',timeout=10,check=True)
  out=json.loads(p.stdout);self.assertEqual((out['getters'],out['business']),(0,0));self.assertNotIn('PRIVATE_',p.stdout);return out['results']
 def test_stop_detects_stale_account_route_and_source(self):
  for change,reason in (({'kind':'account','value':False},'account_changed'),({'kind':'route'},'source_changed'),({'kind':'source'},'source_changed')):
   with self.subTest(change=change):
    stop=self.js([{'action':'start'},{'action':'poll'},change,{'action':'stop'}])[-1]
    self.assertEqual(stop['cleanup_reason'],reason);self.assertEqual(stop['pending_count'],0);self.assertEqual(stop['stop_inspection'],'owned-stop-inspection-v2')
    # Isolated Python actor, matching stop metadata but fake store identity.
    candidate._PROCESS_RECEIVE_UNVERIFIED_SESSIONS.clear();candidate._PROCESS_RECEIVE_UNVERIFIED_SHOPS.clear()
    f=qtf.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe');f.setUp();self.addCleanup(f.doCleanups);self.addCleanup(f.tearDown);f.start()
    self.assertTrue(f.source.stop(f.sid,f.token));f.respond('stop',cleanup_reason=reason,diagnostics=stop['diagnostics'])
    self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
 def test_live_source_uses_v2_without_replacing_legacy_reader(self):
  self.assertEqual(candidate._READER_FILES['douyin'].name,'reception_douyin_native_ingress_v2.js')
  self.assertEqual(candidate._READER_FILES['pinduoduo'].name,'reception_pinduoduo_native_ingress.js')
  self.assertEqual(candidate._READER_FILES['douyin'].read_text(encoding='utf8'),READER)
  self.assertTrue((ROOT/'core/reception_douyin_native_ingress.js').is_file())
 def test_v2_clean_stop_and_busy_state(self):
  for steps in ([{'action':'start'},{'action':'stop'}],[{'action':'start'},{'kind':'busy','isInitPulling':True},{'action':'stop'}]):
   start,stop=self.js(steps);self.assertEqual(start['start_inspection'],'owned-start-inspection-v2');self.assertEqual(stop['stop_inspection'],'owned-stop-inspection-v2');self.assertEqual(stop['cleanup_reason'],'explicit_stop');self.assertEqual(stop['pending_count'],0)
 def test_v1_state_with_v2_stop_is_untrusted(self):
  start,stop=self.js([{'kind':'reader','source':OLD},{'action':'start'},{'kind':'reader','source':READER},{'action':'stop'}])
  self.assertEqual(start['start_inspection'],'owned-start-inspection-v1');self.assertIsNone(stop['stop_inspection'])
  self.assertTrue(self.f.source.stop(self.f.sid,self.f.token));self.f.respond('stop',stop_inspection=None)
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_v2_state_with_v1_stop_is_untrusted(self):
  start,stop=self.js([{'action':'start'},{'kind':'reader','source':OLD},{'action':'stop'}])
  self.assertEqual(start['start_inspection'],'owned-start-inspection-v2');self.assertIsNone(stop['stop_inspection'])
  self.assertTrue(self.f.source.stop(self.f.sid,self.f.token));self.f.respond('stop',stop_inspection=stop['stop_inspection'])
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_v1_start_is_not_accepted_as_v2(self):
  start=self.js([{'kind':'reader','source':OLD},{'action':'start'}])[0]
  self.assertEqual(start['start_inspection'],'owned-start-inspection-v1')
  candidate._PROCESS_RECEIVE_UNVERIFIED_SESSIONS.clear();candidate._PROCESS_RECEIVE_UNVERIFIED_SHOPS.clear()
  f=qtf.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe');f.setUp();self.addCleanup(f.doCleanups);self.addCleanup(f.tearDown)
  f.preflight();f.controller._epochs[f.sid]=1;self.assertTrue(f.source.start(f.sid,f.token));f.respond('start',start_inspection=start['start_inspection'])
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
 def test_document_epoch_changed_is_untrusted(self):
  stop=self.js([{'action':'start'},{'kind':'epoch'},{'action':'stop'}])[-1]
  self.assertIsNone(stop['stop_inspection']);self.assertTrue(self.f.source.stop(self.f.sid,self.f.token));self.f.respond('stop',stop_inspection=None)
  self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
 def test_remaining_queued_event_not_lost_during_stale_stop(self):
  stop=self.js([{'action':'start'},{'kind':'callback'},{'kind':'account','value':False},{'action':'stop'}])[-1]
  self.assertEqual(stop['cleanup_reason'],'account_changed');self.assertEqual(stop['pending_count'],1)
 def test_revoke_after_dispose_and_normal_relogin_covered_separately(self):
  # No side effects: contract-specific proof asserted here; Qt lifecycle tests
  # exercise NativeShopActions and re-login in the combined regression.
  self.assertEqual(candidate._READER_FILES['pinduoduo'].name,'reception_pinduoduo_native_ingress.js')

class BundleResource(unittest.TestCase):
 def test_bundle_like_root_loads_separate_v2_and_pdd_files(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d).resolve();(root/'ui').mkdir();(root/'core').mkdir()
   shutil.copy2(ROOT/'core/reception_douyin_native_ingress_v2.js',root/'core/reception_douyin_native_ingress_v2.js')
   shutil.copy2(ROOT/'core/reception_pinduoduo_native_ingress.js',root/'core/reception_pinduoduo_native_ingress.js')
   spec=importlib.util.spec_from_file_location('bundle_simulated_source',ROOT/'ui/reception_store_source.py');m=importlib.util.module_from_spec(spec);m.__file__=str(root/'ui/reception_store_source.py');sys.modules[spec.name]=m;self.addCleanup(sys.modules.pop,spec.name,None);spec.loader.exec_module(m)
   self.assertEqual(m._READER_FILES['douyin'],root/'core/reception_douyin_native_ingress_v2.js')
   self.assertEqual(m._READER_FILES['pinduoduo'],root/'core/reception_pinduoduo_native_ingress.js')
   import core.reception_dom as dom
   # The real default identity expression reads another packaged JS file.
   with patch.object(dom,'_SOURCE',root/'core/reception_dom.js'):
    with self.assertRaises(FileNotFoundError):
     m.build_source_script('preflight','shop','operator','a'*32,platform='douyin')
    shutil.copy2(ROOT/'core/reception_douyin_reader.js',root/'core/reception_douyin_reader.js')
    for platform in ('douyin','pinduoduo'):
     script=m.build_source_script('preflight','shop','operator','a'*32,platform=platform)
     self.assertIn('owned_native_store_source:preflight',script)
if __name__=='__main__':unittest.main()
