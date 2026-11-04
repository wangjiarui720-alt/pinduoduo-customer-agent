import unittest
from tests import test_reception_store_source as fixtures

class StopReentrySync(unittest.TestCase):
 @classmethod
 def setUpClass(cls): fixtures.OwnedNativeStoreSourceTests.setUpClass()
 def setUp(self):
  self.f=fixtures.OwnedNativeStoreSourceTests('test_stop_drops_late_poll_and_reentrant_stop_does_not_erase_cleanup_request')
  self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
 def instant_stop(self, fail_first=False):
  f=self.f;original=f.page.runJavaScript; count=[0]
  def invoke(script,callback):
   original(script,callback);call=f.page.calls[-1]
   if call[0]=='stop':
    count[0]+=1;raw=f.result(call)
    if fail_first and count[0]==1:raw.update(status='ERROR',cleanup_verified=False)
    callback(raw)
  f.page.runJavaScript=invoke
  return count
 def test_reentrant_success_submits_once(self):
  f=self.f;f.start();count=self.instant_stop()
  f.source.status.connect(lambda sid,token,kind:f.source.stop(sid,token) if kind=='STOPPED' else None)
  self.assertTrue(f.source.stop(f.sid,f.token));self.assertEqual(count[0],1)
  self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
  self.assertNotIn('receive_result_unverified',f.source.metadata(f.sid))
 def test_reentrant_failure_waits_for_tick_to_retry(self):
  f=self.f;f.start();count=self.instant_stop(fail_first=True)
  f.source.status.connect(lambda sid,token,kind:f.source.stop(sid,token) if kind=='STOPPED' else None)
  self.assertTrue(f.source.stop(f.sid,f.token));self.assertEqual(count[0],1)
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  self.assertFalse(f.source.metadata(f.sid)['cleanup_confirmed'])
  f.source.tick();self.assertEqual(count[0],2)
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
 def test_release_in_status_callback_does_not_send_twice(self):
  f=self.f;f.start();count=self.instant_stop();released=[]
  f.source.status.connect(lambda sid,token,kind: released.append(f.source.release_session(sid)) if kind=='STOPPED' else None)
  self.assertTrue(f.source.stop(f.sid,f.token));self.assertEqual(count[0],1)
  self.assertEqual(released,[True]);self.assertNotIn(f.sid,f.source._contexts)

 def test_reentrant_exception_waits_for_tick_to_retry(self):
  f=self.f;f.start();original=f.page.runJavaScript;count=[0]
  def invoke(script,callback):
   original(script,callback);call=f.page.calls[-1]
   if call[0]=='stop':
    count[0]+=1
    if count[0]==1: raise RuntimeError('synthetic renderer failure')
    callback(f.result(call))
  f.page.runJavaScript=invoke
  f.source.status.connect(lambda sid,token,kind:f.source.stop(sid,token) if kind=='STOPPED' else None)
  self.assertTrue(f.source.stop(f.sid,f.token));self.assertEqual(count[0],1)
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  self.assertFalse(f.source.metadata(f.sid)['cleanup_confirmed'])
  f.source.tick();self.assertEqual(count[0],2)
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
 def test_late_first_stop_callback_cannot_replace_new_request(self):
  f=self.f;f.start()
  f.source.status.connect(lambda sid,token,kind:f.source.stop(sid,token) if kind=='STOPPED' else None)
  self.assertTrue(f.source.stop(f.sid,f.token))
  old=next(c for c in reversed(f.page.calls) if c[0]=='stop')
  f.now+=f.source.timeout+1;f.source.tick()
  new=next(c for c in reversed(f.page.calls) if c[0]=='stop')
  self.assertIsNot(old,new)
  pending=f.source._pending[f.sid]
  old[2](f.result(old));self.assertIs(f.source._pending[f.sid],pending)
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  self.assertFalse(f.source.metadata(f.sid)['cleanup_confirmed'])
  new[2](f.result(new));self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
 def test_replaced_context_during_status_does_not_submit_old_stop(self):
  f=self.f;f.start(); old=f.source._contexts[f.sid]; sent=[]
  def replace(sid,token,kind):
   if kind=='STOPPED':
    f.source._contexts[sid]=type(old)(old.owned,old.generation+1)
    sent.append(f.source._contexts[sid])
  f.source.status.connect(replace)
  try:
   self.assertTrue(f.source.stop(f.sid,f.token))
   self.assertEqual(sum(c[0]=='stop' for c in f.page.calls),0)
   self.assertIs(f.source._contexts[f.sid],sent[0])
   self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
   self.assertFalse(old.cleanup_confirmed)
  finally:
   f.source.status.disconnect(replace);f.source._contexts[f.sid]=old
 def test_replaced_run_during_status_does_not_submit_old_stop(self):
  from dataclasses import replace as replace_run
  f=self.f;f.start();ctx=f.source._contexts[f.sid];oldrun=ctx.run
  def replace(sid,token,kind):
   if kind=='STOPPED':ctx.run=replace_run(oldrun,token=object(),retired=False)
  f.source.status.connect(replace)
  try:
   self.assertTrue(f.source.stop(f.sid,f.token))
   self.assertEqual(sum(c[0]=='stop' for c in f.page.calls),0)
   self.assertIsNot(ctx.run,oldrun)
   self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  finally:
   f.source.status.disconnect(replace);ctx.run=oldrun
 def test_replaced_run_cannot_reuse_context_cleanup_flags(self):
  from dataclasses import replace as replace_run
  f=self.f;f.start();ctx=f.source._contexts[f.sid];oldrun=ctx.run
  def replace(sid,token,kind):
   if kind=='STOPPED':
    ctx.run=replace_run(oldrun,token=object(),retired=False)
    ctx.cleanup_done=ctx.cleanup_confirmed=True
  f.source.status.connect(replace)
  try:
   self.assertTrue(f.source.stop(f.sid,f.token))
   self.assertEqual(sum(c[0]=='stop' for c in f.page.calls),0)
   self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  finally:
   f.source.status.disconnect(replace);ctx.run=oldrun;ctx.cleanup_done=ctx.cleanup_confirmed=False

class PddStopReentrySync(unittest.TestCase):
 @classmethod
 def setUpClass(cls): fixtures.OwnedNativeStorePinduoduoSourceTests.setUpClass()
 def setUp(self):
  self.f=fixtures.OwnedNativeStorePinduoduoSourceTests('test_preflight_is_readonly_and_exposes_pdd_capability')
  self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
 def test_synchronous_reentrant_stop_is_submitted_once(self):
  f=self.f;f.source.start_preflight();f.source.tick();f.respond('preflight')
  f.controller._epochs[f.sid]=1;self.assertTrue(f.source.start(f.sid,f.token));f.respond('start')
  original=f.page.runJavaScript;count=[]
  def invoke(script,callback):
   original(script,callback);call=f.page.calls[-1]
   if call[0]=='stop':count.append(call);callback(f.result(call))
  f.page.runJavaScript=invoke
  f.source.status.connect(lambda sid,token,kind:f.source.stop(sid,token) if kind=='STOPPED' else None)
  self.assertTrue(f.source.stop(f.sid,f.token));self.assertEqual(len(count),1)
  self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
  self.assertNotIn('receive_result_unverified',f.source.metadata(f.sid))
