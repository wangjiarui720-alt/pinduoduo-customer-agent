"""Production controllers and core with isolated Qt, fake transport and temporary SQLite.

No account, customer data, model service, platform request or live send is used.
"""
import sqlite3
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from core.reception_auto_reply import ReplyOutcome
from tests import test_reception_store_production as store_fixtures

class HoldFailureTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): store_fixtures.ReceptionStoreProductionTests.setUpClass()
 def setUp(self):
  self.f=store_fixtures.ReceptionStoreProductionTests('test_two_customers_use_same_real_core_jve_and_transport_serially')
  self.f.setUp();self.addCleanup(self.f.doCleanups)
 def exercise(self,kind):
  f=self.f; sid=f.fixture.sid; statuses=[]
  f.controller.status_changed.connect(lambda s,k,t: statuses.append((s,k,t)))
  f.fixture.engine.return_value={'text':'synthetic review','reason':'policy_rejected','may_auto_send':False,'jev_available':False}
  ticket=f.focus_and_submit('new-a','A'); f.wait_prepared()
  def fault(prepared, **kwargs):
   if kind=='raise': raise RuntimeError('synthetic ledger failure')
   if kind=='wrong_job': return ReplyOutcome('DRAFT_REVIEW','synthetic','wrong-job')
   return ReplyOutcome(kind,'synthetic',prepared.job.job_id)
  with patch.object(f.controller.core,'hold_prepared',side_effect=fault): f.fixture.transport.respond(sid,f.raw('new-a','A'))
  self.assertFalse(any(k=='DRAFT_REVIEW' for _,k,_ in statuses), statuses)
  self.assertTrue(any(k=='ERROR' for _,k,_ in statuses), statuses)
  self.assertFalse(f.controller.is_enabled(sid))
  self.assertEqual(f.fixture.transport.sends,[])
  self.assertNotIn((f.scope.platform, f.scope.shop_id),f.controller.core._active_shops)
  self.assertNotIn(sid,f.controller._store_tickets)
  self.assertEqual(f.scheduler._records[(f.scope.platform,f.scope.shop_id,'new-a')][1],'NOT_SENT')
 def test_hold_raises(self): self.exercise('raise')
 def test_exception_allows_later_fresh_job_after_explicit_resume(self):
  self.exercise('raise')
  f=self.f;sid=f.fixture.sid
  f.cut_ready();f.submit_cut('new-b','B',12);f.fixture.transport.respond(sid,f.cut_raw('new-b','B'));f.wait_prepared()
  self.assertEqual(f.fixture.engine.await_count,2)
  self.assertEqual(f.fixture.transport.sends,[])
 def test_reentrant_new_pending_is_not_overwritten_or_paused(self):
  f=self.f;sid=f.fixture.sid;statuses=[]
  f.controller.status_changed.connect(lambda s,k,t: statuses.append((s,k,t)))
  f.fixture.engine.return_value={'text':'synthetic review','reason':'policy_rejected','may_auto_send':False,'jev_available':False}
  ticket=f.focus_and_submit('new-a','A');f.wait_prepared()
  replacement={'token':'new-operation'}
  def fault(prepared, **kwargs):
   f.controller._pending[sid]=replacement
   raise RuntimeError('synthetic synchronous reentry')
  with patch.object(f.controller.core,'hold_prepared',side_effect=fault): f.fixture.transport.respond(sid,f.raw('new-a','A'))
  self.assertIs(f.controller._pending.get(sid),replacement)
  self.assertIs(f.controller._store_tickets.get(sid),ticket)
  self.assertTrue(f.controller.is_enabled(sid))
  self.assertFalse(any(k in {'DRAFT_REVIEW','ERROR'} for _,k,_ in statuses))
  f.controller._pending.pop(sid,None)
  self.assertEqual(f.fixture.transport.sends,[])
 def test_hold_cancelled(self): self.exercise('CANCELLED')
 def test_hold_skipped(self): self.exercise('SKIPPED')
 def test_hold_wrong_job(self): self.exercise('wrong_job')
 def test_cleanup_failure_is_reported_without_claiming_old_job_cleared(self):
  f=self.f;sid=f.fixture.sid;statuses=[]
  f.controller.status_changed.connect(lambda s,k,t: statuses.append((s,k,t)))
  f.fixture.engine.return_value={'text':'synthetic review','reason':'policy_rejected','may_auto_send':False,'jev_available':False}
  f.focus_and_submit('new-a','A');f.wait_prepared();prepared=f.controller._prepared[sid]
  with patch.object(f.controller.core,'hold_prepared',side_effect=RuntimeError('synthetic')), patch.object(f.controller.core,'cancel_old_prepared_only',return_value=False):
   f.fixture.transport.respond(sid,f.raw('new-a','A'))
  self.assertTrue(any(k=='ERROR' and '清理状态未核验' in text for _,k,text in statuses),statuses)
  self.assertIs(f.controller.core._jobs[prepared.job.job_id],prepared.job)
  self.assertFalse(f.controller.is_enabled(sid));self.assertEqual(f.fixture.transport.sends,[])
 def test_actual_hold_success(self):
  f=self.f;sid=f.fixture.sid; statuses=[]
  f.controller.status_changed.connect(lambda s,k,t: statuses.append((s,k,t)))
  f.fixture.engine.return_value={'text':'synthetic review','reason':'policy_rejected','may_auto_send':False,'jev_available':False}
  f.focus_and_submit('new-a','A'); f.wait_prepared(); f.fixture.transport.respond(sid,f.raw('new-a','A'))
  self.assertTrue(any(k=='DRAFT_REVIEW' for _,k,_ in statuses), statuses)
  self.assertFalse(any(k=='ERROR' for _,k,_ in statuses), statuses)
  self.assertTrue(f.controller.is_enabled(sid));self.assertEqual(f.fixture.transport.sends,[])

from core.reception_auto_reply import ReplyOutcome
from tests import test_reception_production as production_fixtures
class ReentryCleanup(unittest.TestCase):
 @classmethod
 def setUpClass(cls):production_fixtures.ReceptionProductionTests.setUpClass()
 def setUp(self):
  self.f=production_fixtures.ReceptionProductionTests('test_verified_douyin_profile_is_independent_copy_without_mutating_readonly_default');self.f.setUp();self.addCleanup(self.f.tearDown)
 def prepare(self):
  f=self.f;f.engine.return_value={'text':'synthetic review','reason':'policy_rejected','may_auto_send':False,'jev_available':False}
  raw=f.prepare();return raw,f.controller._prepared[f.sid]
 def test_error_reentry_does_not_pin_old_job_or_override_new_outcome(self):
  f=self.f;sid=f.sid;raw,prepared=self.prepare();issued=[];sentinel=ReplyOutcome('GENERATING','synthetic-successor','new-job')
  def on_status(s,k,t):
   if k=='ERROR':
    issued.append(f.controller._request(sid,'observe'));f.core.last_outcomes[sid]=sentinel
  f.controller.status_changed.connect(on_status)
  with patch.object(f.core,'hold_prepared',side_effect=RuntimeError('synthetic')):f.transport.respond(sid,raw)
  self.assertEqual(issued,[True]);self.assertIn(sid,f.controller._pending);self.assertTrue(f.controller.is_enabled(sid))
  self.assertIs(f.core.last_outcomes[sid],sentinel)
  self.assertNotIn(prepared.job.job_id,f.core._jobs)
  self.assertNotIn((prepared.job.snapshot.platform,prepared.job.snapshot.shop_id),f.core._active_shops)
  self.assertEqual(f.transport.sends,[])
 def test_cleanup_unknown_guard_preserves_job_and_last_outcome(self):
  f=self.f;raw,prepared=self.prepare();sid=f.sid
  sentinel=ReplyOutcome('SENT_UNVERIFIED','synthetic','new-job');f.core.last_outcomes[sid]=sentinel
  with f.core._ledger._connect() as db:
   db.execute("INSERT INTO reception_store_unverified_v1 (message_key, store_key, owner, reservation_id) VALUES (?, ?, ?, ?)",(prepared.job.message_key,'a'*64,prepared.job.job_id,'b'*32))
  self.assertFalse(f.core.cancel_old_prepared_only(prepared))
  self.assertIs(f.core.last_outcomes[sid],sentinel)
  self.assertIs(f.core._jobs[prepared.job.job_id],prepared.job)
  self.assertEqual(f.transport.sends,[])
 def test_prepared_owned_only_cleanup_preserves_other_outcome(self):
  f=self.f;raw=f.prepare();prepared=f.controller._prepared[f.sid]
  self.assertEqual(prepared.status,'PREPARED')
  sentinel=ReplyOutcome('GENERATING','synthetic-successor','new-job');f.core.last_outcomes[f.sid]=sentinel
  self.assertTrue(f.core.cancel_old_prepared_only(prepared))
  self.assertEqual(f.core.status_for(prepared.job.snapshot),'CANCELLED')
  self.assertIs(f.core.last_outcomes[f.sid],sentinel)
  self.assertNotIn(prepared.job.job_id,f.core._jobs);self.assertEqual(f.transport.sends,[])
 def test_unowned_prepared_cannot_change_ledger_or_job(self):
  f=self.f;raw=f.prepare();prepared=f.controller._prepared[f.sid]
  with f.core._ledger._connect() as db:
   db.execute('UPDATE reception_message_owners_v1 SET owner=? WHERE message_key=?',('f'*32,prepared.job.message_key))
  sentinel=ReplyOutcome('GENERATING','synthetic-successor','new-job');f.core.last_outcomes[f.sid]=sentinel
  self.assertFalse(f.core.cancel_old_prepared_only(prepared))
  self.assertEqual(f.core.status_for(prepared.job.snapshot),'PREPARED')
  self.assertIs(f.core._jobs[prepared.job.job_id],prepared.job);self.assertIs(f.core.last_outcomes[f.sid],sentinel)
 def test_reservation_cannot_be_cancelled_as_prepared(self):
  f=self.f;raw,prepared=self.prepare();f.core._reservations['synthetic']=SimpleNamespace(job=prepared.job)
  self.assertFalse(f.core.cancel_old_prepared_only(prepared));self.assertIs(f.core._jobs[prepared.job.job_id],prepared.job)
  f.core._reservations['synthetic']=SimpleNamespace(job=replace(prepared.job))
  self.assertFalse(f.core.cancel_old_prepared_only(prepared));self.assertIs(f.core._jobs[prepared.job.job_id],prepared.job)
  f.core._reservations.pop('synthetic');self.assertEqual(f.transport.sends,[])
 def test_database_error_does_not_release_draft_job(self):
  f=self.f;raw,prepared=self.prepare();sentinel=ReplyOutcome('GENERATING','synthetic-successor','new-job');f.core.last_outcomes[f.sid]=sentinel
  with patch.object(f.core._ledger,'_connect',side_effect=sqlite3.OperationalError('synthetic')):
   self.assertFalse(f.core.cancel_old_prepared_only(prepared))
  self.assertIs(f.core._jobs[prepared.job.job_id],prepared.job);self.assertIs(f.core.last_outcomes[f.sid],sentinel)
  self.assertEqual(f.transport.sends,[])
 def test_replaced_old_job_does_not_touch_new_owner(self):
  f=self.f;raw,prepared=self.prepare();new=SimpleNamespace(job_id='new-job');shop=(prepared.job.snapshot.platform,prepared.job.snapshot.shop_id)
  f.core._jobs[prepared.job.job_id]=new;f.core._active_shops[shop]=new.job_id
  sentinel=ReplyOutcome('GENERATING','synthetic-successor','new-job');f.core.last_outcomes[f.sid]=sentinel
  self.assertFalse(f.core.cancel_old_prepared_only(prepared));self.assertEqual(f.core._active_shops[shop],new.job_id)
  self.assertIs(f.core.last_outcomes[f.sid],sentinel);self.assertEqual(f.transport.sends,[])
  f.core._jobs[prepared.job.job_id]=prepared.job;f.core._active_shops[shop]=prepared.job.job_id

 def test_draft_exit_error_does_not_release_old_job(self):
     f = self.f
     _, prepared = self.prepare()
     core = f.core
     connect = core._ledger._connect
     class ExitFailure:
         def __init__(self):
             self.connection = connect()
         def __enter__(self):
             return self.connection.__enter__()
         def __exit__(self, *args):
             self.connection.__exit__(*args)
             raise sqlite3.OperationalError("synthetic transaction exit error")
     with patch.object(core._ledger, "_connect", side_effect=ExitFailure):
         self.assertFalse(core.cancel_old_prepared_only(prepared))
     self.assertIs(core._jobs[prepared.job.job_id], prepared.job)
     self.assertEqual(core.status_for(prepared.job.snapshot), "DRAFT_REVIEW")
     self.assertEqual(f.transport.sends, [])

 def test_draft_with_another_owner_is_not_released(self):
     f = self.f
     _, prepared = self.prepare()
     core = f.core
     with core._ledger._connect() as db:
         db.execute("INSERT INTO reception_message_owners_v1 VALUES (?, ?)",
                    (prepared.job.message_key, "b" * 32))
     self.assertFalse(core.cancel_old_prepared_only(prepared))
     self.assertIs(core._jobs[prepared.job.job_id], prepared.job)
     self.assertEqual(core.status_for(prepared.job.snapshot), "DRAFT_REVIEW")
     self.assertEqual(f.transport.sends, [])

 def test_draft_with_sent_unverified_status_is_not_released(self):
     f = self.f
     _, prepared = self.prepare()
     core = f.core
     with core._ledger._connect() as db:
         db.execute("UPDATE reception_messages SET status='SENT_UNVERIFIED' WHERE message_key=?",
                    (prepared.job.message_key,))
     self.assertFalse(core.cancel_old_prepared_only(prepared))
     self.assertIs(core._jobs[prepared.job.job_id], prepared.job)
     self.assertEqual(core.status_for(prepared.job.snapshot), "SENT_UNVERIFIED")
     self.assertEqual(f.transport.sends, [])
