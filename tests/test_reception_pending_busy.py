import importlib.util
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests import test_reception_pending as base
import ui.reception_pending as module

class BusyStarvation(unittest.TestCase):
 def setUp(self):
  self.r=base.FakeRuntime();self.s=module.PendingReplyScanner(self.r,clock=lambda:self.r.now)
  p=patch.object(module,'build_pending_script',return_value='READ_ONLY_SCRIPT');p.start();self.addCleanup(p.stop)
 def test_busy_first_second_then_idle_next_tick(self):
  self.r.queue['queued']=1;self.s.tick();self.assertEqual(self.r.scripts,[])
  self.r.now+=1;self.r.queue['queued']=0;self.s.tick();self.assertEqual(len(self.r.scripts),1)
 def test_repeated_busy_checks_once_each_tick_no_network(self):
  checks=[];self.r.scheduler.metadata=lambda _:checks.append(self.r.now) or {'queued':1,'in_flight':False}
  for step in range(10):
   self.r.now=10+step;self.s.tick();self.s.tick()
  self.assertEqual(checks,list(range(10,20)));self.assertEqual(self.r.scripts,[])
 def test_repeated_brief_busy_windows_do_not_starve_pending(self):
  for n in range(10,190):
   self.r.now=n;self.r.queue['queued']=int((n-10)%15==0)
   prior=len(self.r.callbacks);self.s.tick()
   if len(self.r.callbacks)>prior:self.r.callbacks[-1](base.result())
  self.assertGreaterEqual(len(self.r.scripts),10)
  self.assertLessEqual(len(self.r.scripts),12)
 def test_after_real_read_and_error_still_interval_limited(self):
  self.s.tick();self.assertEqual(len(self.r.scripts),1);self.r.callbacks[-1](base.result())
  for n in range(11,25):self.r.now=n;self.s.tick()
  self.assertEqual(len(self.r.scripts),1);self.r.now=25;self.s.tick();self.assertEqual(len(self.r.scripts),2)
 def test_controller_busy_then_available_does_not_waive_checks(self):
  enabled={'value':False};calls=[]
  self.r.controller.can_accept_target=lambda sid:calls.append(sid) or enabled['value']
  self.s.tick();self.assertEqual(len(self.r.scripts),0)
  enabled['value']=True;self.r.now+=1;self.s.tick();self.assertEqual(len(self.r.scripts),1)
  self.assertEqual(len(calls),2)
 def test_two_stores_isolated_and_only_idle_reads(self):
  sid1=base.scope().session_id;sid2='22222222-2222-4222-8222-222222222222'
  scope2=replace(base.scope(),session_id=sid2,shop_id='shop-two')
  page2=SimpleNamespace(runJavaScript=lambda script,callback:(self.r.scripts.append('two:'+script),self.r.callbacks.append(callback)))
  context2=(scope2,1,object(),page2);self.r._runs[sid2]=SimpleNamespace(enabled=True)
  self.r.pending_context=lambda sid:self.r.context if sid==sid1 else context2
  busy={sid1:True,sid2:False};self.r.scheduler.metadata=lambda scope:{'queued':int(busy[scope.session_id]),'in_flight':False}
  self.s.tick();self.assertEqual(len(self.r.scripts),1);self.assertTrue(self.r.scripts[0].startswith('two:'))
  busy[sid1]=False;self.r.now+=1;self.s.tick();self.assertEqual(len(self.r.scripts),2);self.assertEqual(self.r.scripts[1],'READ_ONLY_SCRIPT')
 def test_context_changes_during_busy_check_do_not_send_a_read(self):
  def change(_):
   self.r.context=(self.r.context[0],2,object(),self.r.page);return {'queued':0,'in_flight':False}
  self.r.scheduler.metadata=change;self.s.tick();self.assertEqual(self.r.scripts,[])
 def test_dispose_during_busy_check_does_not_send_a_read(self):
  def dispose(_):self.s.dispose();return {'queued':0,'in_flight':False}
  self.r.scheduler.metadata=dispose;self.s.tick();self.assertEqual(self.r.scripts,[])
 def test_late_callback_after_rebind_is_not_admitted(self):
  self.r.queue['queued']=1;self.s.tick();self.r.queue['queued']=0;self.r.now+=1;self.s.tick()
  callback=self.r.callbacks[-1];self.r.context=(self.r.context[0],2,object(),self.r.page)
  callback(base.result('late'));self.assertEqual(self.r.accepted,[])
 def test_read_failure_remains_rate_limited(self):
  self.r.page.runJavaScript=lambda *_: (_ for _ in ()).throw(RuntimeError('synthetic'))
  self.s.tick();self.assertEqual(self.s.metadata(base.scope().session_id)['phase'],'UNVERIFIED')
  for n in range(11,25):self.r.now=n;self.s.tick()
  self.assertEqual(self.s._diag_serial,1)
  self.r.now=25;self.s.tick();self.assertEqual(self.s._diag_serial,2)

if __name__=='__main__':unittest.main(verbosity=2)
