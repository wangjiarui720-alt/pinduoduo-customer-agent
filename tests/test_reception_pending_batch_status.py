import importlib.util
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import sys
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests import test_reception_pending as fixture
from tests import test_native_reception as native_fixture
from core.reception_store_dispatch import StoreDispatchOutcome


import ui.reception_pending as scanner_module
import ui.native_reception as native
import ui.reception_status_reporter as reporter
class BatchStateRegression(unittest.TestCase):
 @classmethod
 def setUpClass(cls): native_fixture.NativeReceptionTests.setUpClass()

 def test_reporter_keeps_bounded_system_card_descriptors_only(self):
  raw={"pending_replies":{"phase":"PARTIAL","candidate_count":1,"scanned_count":4,"total_count":4,
    "skipped":{"system_tail_unverified":1},"diagnostics":["PENDING_SYSTEM_TAIL_UNVERIFIED"],
    "system_cards":[{"t":"card","scene":"product_browse_other","tpl":"pigeon_browse_card"},
                    {"t":"evil","head":"private customer text"}]}}
  pending=reporter._fixed_state(raw)["pending_replies"]
  self.assertEqual(pending["system_cards"],
   [{"t":"card","scene":"product_browse_other","tpl":"pigeon_browse_card"}])

 def setUp(self):
  self.r=fixture.FakeRuntime();self.s=scanner_module.PendingReplyScanner(self.r,clock=lambda:self.r.now)
  p=patch.object(scanner_module,'build_pending_script',return_value='READ_ONLY_SCRIPT');p.start();self.addCleanup(p.stop)
  self.ui_case=native_fixture.NativeReceptionTests('runTest');self.ui_case.setUp();self.addCleanup(self.ui_case.tearDown)
 def scan(self,raw):
  self.s.tick();self.r.callbacks[-1](raw);return self.s.metadata(fixture.scope().session_id)
 def render(self,state):
  ui=self.ui_case.ui;sid=self.ui_case.b['session_id'];ui.current_session_id=sid
  runtime={'enabled':True,'ready':True,'phase':'RUNNING','queued':0,'pending_replies':state}
  fleet={'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'}
  controller=SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
  with patch.object(ui,'_store_factory_requested',True),patch.object(ui,'fleet',SimpleNamespace(store_metadata=lambda _:fleet)),patch.object(ui,'store_runtime',SimpleNamespace(metadata=lambda _:runtime)),patch.object(ui,'store_source',SimpleNamespace(metadata=lambda _:{})),patch.object(ui,'auto_controller',controller),patch.object(ui,'_auto_capability',return_value={'mode':'send','can_observe':True,'can_send':True}),patch.object(ui,'_restore_auto_controls',MethodType(native.NativeReceptionUI._restore_auto_controls,ui)):
   ui._restore_auto_controls();return ui.auto_status_label.text()
 def block(self):
  self.r.submit_pending=lambda *_:StoreDispatchOutcome('SKIPPED','SYNTHETIC_HELD')
  state=self.scan(fixture.result('first'))
  self.assertEqual(state['blocked_count'],1)
  self.assertEqual(state['last_blocked_count'],1)
  self.assertIn('上次扫描 1 条候选提交受阻（不含去重）',self.render(state))
  return state
 def advance(self): self.r.now+=15
 def test_clean_next_batch_does_not_report_old_count(self):
  self.block();self.advance()
  self.r.submit_pending=lambda *_:StoreDispatchOutcome('QUEUED','VERIFIED_PENDING_REPLY')
  state=self.scan(fixture.result('second'));self.assertEqual(state['blocked_count'],1)
  self.assertEqual(state['last_blocked_count'],0);self.assertNotIn('候选提交受阻',self.render(state))
  self.assertNotIn('已获平台确认',self.render(state))
 def test_duplicate_not_classed_as_new_blocked(self):
  self.r.submit_pending=lambda *_:StoreDispatchOutcome('DUPLICATE','SYNTHETIC')
  state=self.scan(fixture.result('first'));self.assertEqual(state['last_blocked_count'],0)
  self.assertEqual(state['blocked_count'],0);self.assertNotIn('候选提交受阻',self.render(state))
 def test_partial_retains_both_evidence_and_unqueued_warning(self):
  self.r.submit_pending=lambda *_:StoreDispatchOutcome('REJECTED','SYNTHETIC')
  raw=fixture.result('first');raw['scanned_count']=raw['total_count']=2
  raw['diagnostics']=['PENDING_LATEST_UNVERIFIED'];raw['skipped']['latest_unverified']=1
  state=self.scan(raw);self.assertEqual(state['phase'],'PARTIAL')
  text=self.render(state);self.assertIn('部分待回复状态未核实',text);self.assertIn('上次扫描 1 条候选提交受阻（不含去重）',text)

 def test_history_loading_is_visible_without_creating_a_reply_candidate(self):
  raw=fixture.result();raw['scanned_count']=raw['total_count']=1
  raw['diagnostics']=['PENDING_HISTORY_REQUESTED','PENDING_HISTORY_LOADING']
  raw['skipped']['history_unverified']=1
  state=self.scan(raw)
  self.assertEqual((state['phase'],state['candidate_count'],state['last_submission_count']),('PARTIAL',0,0))
  pending=reporter._fixed_state({'pending_replies':state})['pending_replies']
  self.assertEqual(pending['diagnostics'],raw['diagnostics'])
  detail=native._pending_scan_detail({'enabled':True,'ready':True,'pending_replies':pending})
  self.assertIn('已请求平台补读',detail)
  self.assertIn('正在加载会话历史',detail)
 def test_nonfinal_state_clears_last_count(self):
  self.block()
  for phase in ('READ_TIMEOUT','OFF','WAIT','READING','UNVERIFIED'):
   with self.subTest(phase=phase):
    self.s._state(fixture.scope().session_id,phase)
    state=self.s.metadata(fixture.scope().session_id);self.assertIsNone(state['last_blocked_count'])
    self.assertNotIn('候选提交受阻',self.render(state))
 def test_actual_timeout_clears_count_and_late_callback_cannot_revive(self):
  self.block();self.advance();self.s.tick();callback=self.r.callbacks[-1]
  self.assertIsNone(self.s.metadata(fixture.scope().session_id)['last_blocked_count'])
  # The read budget is 20s (probes measured 1.8-5.7s, so a 5s budget used to
  # expire ordinary reads); expire by passing it. Hold the next scan back too:
  # the 15s interval is now due before the read can ever expire.
  self.r.now+=21;self.s._next[fixture.scope().session_id]=self.r.now+60;self.s.tick();callback(fixture.result('stale'))
  state=self.s.metadata(fixture.scope().session_id);self.assertEqual(state['phase'],'READ_TIMEOUT')
  self.assertIsNone(state['last_blocked_count']);self.assertNotIn('候选提交受阻',self.render(state))
 def test_context_change_off_and_invalid_source_clear_count(self):
  self.block();self.r.context=(self.r.context[0],2,object(),self.r.page);self.advance();self.s.tick()
  state=self.s.metadata(fixture.scope().session_id);self.assertEqual(state['phase'],'READING');self.assertIsNone(state['last_blocked_count'])
  self.r.callbacks[-1]({'invalid':True});state=self.s.metadata(fixture.scope().session_id)
  self.assertEqual(state['phase'],'UNVERIFIED');self.assertIsNone(state['last_blocked_count'])
  self.r.run.enabled=False;self.r.now+=1;self.s.tick();self.assertEqual(self.s.metadata(fixture.scope().session_id)['phase'],'OFF')
  self.assertIsNone(self.s.metadata(fixture.scope().session_id)['last_blocked_count'])
 def test_context_change_before_next_tick_marks_last_snapshot_as_stale_possible(self):
  self.block(); self.r.context=(self.r.context[0],2,object(),self.r.page)
  state=self.s.metadata(fixture.scope().session_id); text=self.render(state)
  self.assertIn('上次扫描 1 条候选提交受阻（不含去重）',text)
  self.assertIn('状态可能已变化',text)
  self.assertNotIn('本轮 1 条',text)
 def test_reporter_copies_only_valid_current_batch_integer(self):
  report=lambda x:reporter._fixed_state({'pending_replies':{'phase':'READY','candidate_count':3,
                                                           'last_blocked_count':x}})['pending_replies']
  self.assertEqual(report(1)['last_blocked_count'],1)
  for value in (None,True,-1,'1',4,33):
   with self.subTest(value=value): self.assertNotIn('last_blocked_count',report(value))
  missing_candidates=reporter._fixed_state({'pending_replies':{'phase':'READY',
                                      'last_blocked_count':1}})['pending_replies']
  self.assertNotIn('last_blocked_count',missing_candidates)
  for phase in ('OFF','WAIT','READING','READ_TIMEOUT','UNVERIFIED','SOURCE_MANAGED',None,[],{}):
   with self.subTest(phase=phase):
    item=reporter._fixed_state({'pending_replies':{'phase':phase,'candidate_count':3,
                                                 'last_blocked_count':1}})['pending_replies']
    self.assertNotIn('last_blocked_count',item)

if __name__=='__main__':unittest.main(verbosity=2)
