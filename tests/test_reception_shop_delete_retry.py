import heapq, importlib.util, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_shop_lifecycle import ReceptionShopLifecycle
from ui import reception_shop_actions as mod

class Clock:
 def __init__(self):self.now=0.;self.heap=[];self.serial=0
 def schedule(self,ms,cb):self.serial+=1;heapq.heappush(self.heap,(self.now+ms/1000,self.serial,cb))
 def until(self,t):
  while self.heap and self.heap[0][0]<=t:self.now,_,cb=heapq.heappop(self.heap);cb()
  self.now=t

def result(status='BLOCKED',retryable=True,deleted=False):
 return dict(status=status,reason='SYNTHETIC',deleted=deleted,retryable=retryable,profile_archived=False,archive_path=None,can_send=False)

class RetryTests(unittest.TestCase):
 def action(self, scenario, cls=None):
  clock=Clock();a=(cls or mod.NativeShopActions).__new__(cls or mod.NativeShopActions)
  a.host=SimpleNamespace(_disposed=False,status=SimpleNamespace(setText=Mock()))
  a.clock=lambda:clock.now;a._deadlines={};a._delete_tokens={};a.lifecycle=SimpleNamespace(delete=Mock(side_effect=scenario))
  p=patch.object(mod.QTimer,'singleShot',side_effect=clock.schedule);p.start();self.addCleanup(p.stop)
  return a,clock
 def test_one_chain_and_deadline_not_extended(self):
  a,t=self.action(lambda sid:result());a.delete('one');a.delete('one')
  self.assertEqual(len(t.heap),1);self.assertEqual(a.lifecycle.delete.call_count,1);t.until(10.2)
  self.assertNotIn('one',a._deadlines);self.assertNotIn('one',a._delete_tokens);self.assertFalse(t.heap)
  self.assertIn('尚未完成',a.host.status.setText.call_args.args[0])
  self.assertIn('请先核对平台状态',a.host.status.setText.call_args.args[0])
 def test_retried_delete_exception_marks_unknown_and_stops(self):
  a,clock=self.action([result(), RuntimeError('synthetic callback failure')])
  a.delete('one')
  clock.until(0.2)
  self.assertEqual(a.lifecycle.delete.call_count, 2)
  self.assertNotIn('one', a._delete_tokens)
  self.assertFalse(clock.heap)
  self.assertIn('删除结果待核验', a.host.status.setText.call_args.args[0])
 def test_retried_delete_invalid_result_marks_unknown_and_stops(self):
  a,clock=self.action([result(), {'status': 'DELETED'}])
  a.delete('one')
  clock.until(0.2)
  self.assertEqual(a.lifecycle.delete.call_count, 2)
  self.assertNotIn('one', a._delete_tokens)
  self.assertFalse(clock.heap)
  self.assertIn('删除结果待核验', a.host.status.setText.call_args.args[0])
 def test_old_timer_cannot_affect_new_attempt_or_success(self):
  a,t=self.action(lambda sid:result());a.delete('one');old=t.heap[0][2];t.until(10.2)
  a.lifecycle.delete.side_effect=lambda sid:result('DELETED',False,True)
  self.assertEqual(a.delete('one')['status'],'DELETED');count=a.lifecycle.delete.call_count
  old();self.assertEqual(a.lifecycle.delete.call_count,count)
  self.assertIn('已删除',a.host.status.setText.call_args.args[0])
 def test_old_timer_cannot_cancel_a_new_still_running_attempt(self):
  a,t=self.action(lambda sid:result());a.delete('one');old=t.heap[0][2];t.until(10.2)
  a.delete('one');new_token=a._delete_tokens['one'];deadline=a._deadlines['one'];calls=a.lifecycle.delete.call_count
  old();self.assertIs(a._delete_tokens['one'],new_token);self.assertEqual(a._deadlines['one'],deadline);self.assertEqual(a.lifecycle.delete.call_count,calls)
 def test_duplicate_does_not_overwrite_success_or_refresh(self):
  count={'n':0,'clears':0}
  def lifecycle(sid):
   count['n']+=1
   if count['n']>=2:count['clears']+=1;return result('DELETED',False,True)
   return result()
  a,t=self.action(lifecycle);a.delete('one');a.delete('one');self.assertEqual(count['n'],1);t.until(.15)
  self.assertEqual(count,{'n':2,'clears':1});self.assertIn('已删除',a.host.status.setText.call_args.args[0]);t.until(1);self.assertEqual(count['clears'],1)
 def test_only_confirmed_deletion_clears_target_shop_reply_cache(self):
  responses = iter((result(), result("DELETED", False, True)))
  action, clock = self.action(lambda sid: next(responses))
  action.host.auto_outcomes = {"one": ("SENT_UNVERIFIED", "pending"), "other": ("SENT", "confirmed")}
  action.host.auto_states = {"one": "pending", "other": "confirmed"}
  action.delete("one")
  self.assertIn("one", action.host.auto_outcomes)
  self.assertIn("one", action.host.auto_states)
  clock.until(0.15)
  self.assertEqual(action.host.auto_outcomes, {"other": ("SENT", "confirmed")})
  self.assertEqual(action.host.auto_states, {"other": "confirmed"})

 def test_dispose_stops_pending_callback(self):
  a,t=self.action(lambda sid:result());a.delete('one');a.host._disposed=True;t.until(.2)
  self.assertEqual(a.lifecycle.delete.call_count,1);self.assertFalse(a._delete_tokens);self.assertFalse(a._deadlines)
 def test_two_shops_remain_independent(self):
  a,t=self.action(lambda sid:result('DELETED',False,True) if sid=='other' else result());a.delete('one');a.delete('other')
  self.assertIn('one',a._delete_tokens);self.assertNotIn('other',a._delete_tokens);self.assertEqual(len(t.heap),1);t.until(10.2);self.assertFalse(a._delete_tokens)
 def test_unconfirmed_dispatch_preserves_real_temp_registry_profile(self):
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory).resolve();registry=EmbeddedSessionRegistry(root/'runtime'/'embedded_sessions.json')
   row=registry.create('douyin','synthetic');sid=row['session_id'];profile=Path(row['profile_dir']);profile.mkdir(parents=True);(profile/'marker').write_text('synthetic')
   close,clear=Mock(return_value=True),Mock(return_value=True)
   state={'enabled':False,'pending':False,'in_flight':False,'unverified_dispatch':True,'stop_unverified':False,'source_stopped':True}
   lifecycle=ReceptionShopLifecycle(registry,pause_shop=lambda _:None,shutdown_state=lambda _:state,close_browser=close,clear_local_state=clear,workspace_root=root,archive_root=root/'runtime'/'shop_archive')
   a,t=self.action(lambda sid:lifecycle.delete(sid));a.delete(sid);t.until(10.2)
   self.assertIsNotNone(registry.get(sid));self.assertTrue((profile/'marker').exists());close.assert_not_called();clear.assert_not_called();self.assertFalse(a._deadlines)
 def test_reentrant_duplicate_is_not_a_second_lifecycle_call(self):
  holder={}
  def on_delete(sid):holder['nested']=holder['a'].delete(sid);return result('DELETED',False,True)
  a,t=self.action(on_delete);holder['a']=a;a.delete('one')
  self.assertEqual(holder['nested']['reason'],'DELETE_IN_PROGRESS');self.assertEqual(a.lifecycle.delete.call_count,1);self.assertIn('已删除',a.host.status.setText.call_args.args[0])
 def test_timer_scheduling_failure_allows_manual_retry(self):
  a,t=self.action(lambda sid:result())
  with patch.object(mod.QTimer,'singleShot',side_effect=RuntimeError('synthetic')):a.delete('one')
  self.assertFalse(a._delete_tokens);self.assertFalse(a._deadlines);self.assertIn('无法安排重试',a.host.status.setText.call_args.args[0])
  self.assertEqual(a.delete('one')['status'],'BLOCKED');self.assertEqual(a.lifecycle.delete.call_count,2)

if __name__ == '__main__':
 unittest.main(verbosity=2)
