"""Synthetic cross-controller fencing tests, using only temporary SQLite."""
import asyncio
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot, SendAdapterResult, SendReservation, _Ledger, _message_key


class OwnerFenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'ledger.sqlite'
        self.now = 1000.0
        self.engine = AsyncMock(return_value={'text': 'synthetic', 'may_auto_send': True, 'reason': 'ready'})
        self.snapshot = ReceptionSnapshot(platform='douyin', session_id='s', shop_id='shop', operator_id='op',
            customer_uid='buyer', conversation_id='conv', message_id='msg', source_text='q', page_epoch='1:doc',
            observed_at=self.now, identity_verified=True, direction='incoming', is_latest=True, is_unreplied=True,
            page_ready=True, observation_complete=True, route_mode='target', target_proof=True,
            baseline_message_ids=('history', 'msg'), pending_reply_authorized=True)

    def flow(self, engine=None):
        flow = ReceptionAutoReply(ledger_path=self.path, reply_engine=engine or self.engine, clock=lambda: self.now)
        flow.set_enabled('s', True)
        return flow

    def claim(self, flow):
        flow.observe(replace(self.snapshot, pending_reply_authorized=False))
        return flow.observe(self.snapshot)

    async def test_recovery_fences_old_generation_before_reclaim_and_send(self):
        entered, resume = asyncio.Event(), asyncio.Event()
        async def delayed(_job):
            entered.set()
            await resume.wait()
            return {'text': 'old', 'may_auto_send': True, 'reason': 'ready'}
        old = self.flow(delayed)
        old_job = self.claim(old)
        self.assertIsNotNone(old_job)
        late = asyncio.create_task(old.prepare(old_job))
        await entered.wait()
        new = self.flow()
        new_job = self.claim(new)
        self.assertIsNotNone(new_job)
        prepared = await new.prepare(new_job)
        reservation = new.reserve_send(prepared, self.snapshot)
        self.assertIsInstance(reservation, SendReservation)
        resume.set()
        self.assertEqual((await late).reason, 'ledger_ownership_lost')
        self.assertEqual(new.status_for(self.snapshot), 'SENT_UNVERIFIED')
        confirmed = SendAdapterResult(status='SENT', platform_confirmed=True,
            reservation_id=reservation.reservation_id, outgoing_message_id='out')
        self.assertEqual(new.complete_send(reservation, confirmed).status, 'SENT')
        self.assertEqual(new.status_for(self.snapshot), 'SENT')

    async def test_recovery_fences_already_prepared_job_before_reservation(self):
        old = self.flow()
        old_job = self.claim(old)
        prepared = await old.prepare(old_job)
        new = self.flow()
        new_job = self.claim(new)
        self.assertIsNotNone(new_job)
        self.assertEqual(old.reserve_send(prepared, self.snapshot).reason, 'ledger_ownership_lost')
        self.assertEqual(new.status_for(self.snapshot), 'GENERATING')
        new_prepared = await new.prepare(new_job)
        self.assertIsInstance(new.reserve_send(new_prepared, self.snapshot), SendReservation)

    async def test_late_old_worker_cannot_turn_new_generating_row_into_its_prepared_row(self):
        entered, resume = asyncio.Event(), asyncio.Event()
        async def delayed(_job):
            entered.set()
            await resume.wait()
            return {'text': 'old', 'may_auto_send': True, 'reason': 'ready'}
        old = self.flow(delayed)
        old_job = self.claim(old)
        late = asyncio.create_task(old.prepare(old_job))
        await entered.wait()
        new = self.flow()
        new_job = self.claim(new)
        self.assertIsNotNone(new_job)
        resume.set()
        old_prepared = await late
        self.assertEqual(old_prepared.reason, 'ledger_ownership_lost')
        self.assertEqual(new.status_for(self.snapshot), 'GENERATING')
        self.assertNotIsInstance(old.reserve_send(old_prepared, self.snapshot), SendReservation)
        prepared = await new.prepare(new_job)
        self.assertIsInstance(new.reserve_send(prepared, self.snapshot), SendReservation)

    def test_legacy_entry_points_cannot_touch_owned_active_or_unknown_row(self):
        first, second = _Ledger(self.path), _Ledger(self.path)
        key = _message_key(self.snapshot)
        owner = 'a' * 32
        self.assertTrue(first.claim_owned(key, owner))
        self.assertFalse(second.claim_pending(key))
        self.assertFalse(second.reclaim_generation(key))
        second.update(key, 'CANCELLED')
        self.assertEqual(first.status(key), 'GENERATING')
        self.assertTrue(first.transition_owned(key, owner, 'PREPARED', expected=('GENERATING',)))
        self.assertTrue(first.transition_owned(key, owner, 'SENT_UNVERIFIED', expected=('PREPARED',)))
        second.recover_in_flight()
        second.update(key, 'CANCELLED')
        self.assertEqual(first.status(key), 'SENT_UNVERIFIED')
        self.assertFalse(second.reclaim_cancelled_target(key))

    def test_old_unknown_without_owner_never_becomes_retryable_on_recovery(self):
        ledger = _Ledger(self.path)
        key = _message_key(self.snapshot)
        self.assertTrue(ledger.claim(key, 'SENT_UNVERIFIED'))
        ledger.recover_in_flight()
        self.assertFalse(ledger.claim_owned(key, 'b' * 32, pending=True, cancelled_target=True))
        self.assertEqual(ledger.status(key), 'SENT_UNVERIFIED')

    def test_owner_and_claim_roll_back_together(self):
        ledger = _Ledger(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_owner BEFORE INSERT ON reception_message_owners_v1 BEGIN SELECT RAISE(ABORT,'test'); END")
        key = _message_key(self.snapshot)
        with self.assertRaises(sqlite3.IntegrityError):
            ledger.claim_owned(key, 'c' * 32)
        self.assertIsNone(ledger.status(key))

    def test_concurrent_claims_have_exactly_one_owner(self):
        first, second = _Ledger(self.path), _Ledger(self.path)
        key = _message_key(self.snapshot)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda args: args[0].claim_owned(key, args[1]),
                                    ((first, 'a' * 32), (second, 'b' * 32))))
        self.assertEqual(sorted(results), [False, True])

    async def test_failed_reservation_write_never_creates_reservation(self):
        flow = self.flow()
        job = self.claim(flow)
        prepared = await flow.prepare(job)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_reserve BEFORE UPDATE ON reception_messages "
                       "WHEN NEW.status='SENT_UNVERIFIED' BEGIN SELECT RAISE(ABORT,'test'); END")
        result = flow.reserve_send(prepared, self.snapshot)
        self.assertEqual(result.status, 'CANCELLED')
        self.assertFalse(flow._reservations)
        self.assertEqual(flow.status_for(self.snapshot), 'DRAFT_REVIEW')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reception_message_owners_v1').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT state FROM reception_local_unsent_retry_v1').fetchone()[0], 'AVAILABLE')
        # An ordinary observation cannot consume the permit. A newly verified
        # pending target may claim once, and a second local failure exhausts it.
        self.assertIsNone(flow.observe(replace(self.snapshot, pending_reply_authorized=False)))
        new_job = flow.observe(self.snapshot)
        self.assertIsNotNone(new_job)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT state FROM reception_local_unsent_retry_v1').fetchone()[0], 'CONSUMED')
        new_prepared = await flow.prepare(new_job)
        self.assertEqual(flow.reserve_send(new_prepared, self.snapshot).status, 'CANCELLED')
        self.assertEqual(flow.status_for(self.snapshot), 'CANCELLED')
        self.assertIsNone(flow.observe(self.snapshot))

    async def test_commit_then_report_error_cannot_create_a_retry_permit(self):
        flow = self.flow()
        job = self.claim(flow)
        prepared = await flow.prepare(job)
        original = flow._ledger.reserve_owned_store
        def uncertain_commit(*args, **kwargs):
            result = original(*args, **kwargs)
            if result == 'RESERVED':
                raise sqlite3.OperationalError('simulated error after commit')
            return result
        flow._ledger.reserve_owned_store = uncertain_commit
        self.assertEqual(flow.reserve_send(prepared, self.snapshot).status, 'CANCELLED')
        self.assertFalse(flow._reservations)
        self.assertEqual(flow.status_for(self.snapshot), 'SENT_UNVERIFIED')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reception_local_unsent_retry_v1').fetchone()[0], 0)
        self.assertIsNone(flow.observe(self.snapshot))

    async def test_prepare_write_error_gets_one_fresh_pending_retry(self):
        flow = self.flow()
        job = self.claim(flow)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_prepare BEFORE UPDATE ON reception_messages "
                       "WHEN NEW.status='PREPARED' BEGIN SELECT RAISE(ABORT,'test'); END")
        result = await flow.prepare(job)
        self.assertEqual(result.status, 'CANCELLED')
        self.assertEqual(flow.status_for(self.snapshot), 'DRAFT_REVIEW')
        self.assertIsNone(flow.observe(replace(self.snapshot, pending_reply_authorized=False)))
        self.assertIsNotNone(flow.observe(self.snapshot))

    async def test_unverified_or_paused_observation_cannot_consume_pending_permit(self):
        flow = self.flow()
        job = self.claim(flow)
        prepared = await flow.prepare(job)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_reserve BEFORE UPDATE ON reception_messages "
                       "WHEN NEW.status='SENT_UNVERIFIED' BEGIN SELECT RAISE(ABORT,'test'); END")
        flow.reserve_send(prepared, self.snapshot)
        for changes in ({'identity_verified': False}, {'is_unreplied': False}, {'is_latest': False},
                        {'manual': True}, {'ai_enabled': False}, {'auto_reply_enabled': False},
                        {'target_proof': False}, {'pending_reply_authorized': False}):
            self.assertIsNone(flow.observe(replace(self.snapshot, **changes)))
        flow.set_enabled('s', False)
        self.assertIsNone(flow.observe(self.snapshot))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT state FROM reception_local_unsent_retry_v1').fetchone()[0], 'AVAILABLE')

    def test_cleanup_requires_exact_owner_unsent_status_and_cannot_revive_old_unknown(self):
        ledger = _Ledger(self.path)
        key = _message_key(self.snapshot)
        self.assertTrue(ledger.claim_owned(key, 'a' * 32))
        self.assertFalse(ledger.cleanup_owned_before_send(key, 'b' * 32, expected=('GENERATING',), pending_retry=True))
        self.assertTrue(ledger.transition_owned(key, 'a' * 32, 'PREPARED', expected=('GENERATING',)))
        self.assertTrue(ledger.transition_owned(key, 'a' * 32, 'SENT_UNVERIFIED', expected=('PREPARED',)))
        self.assertFalse(ledger.cleanup_owned_before_send(key, 'a' * 32, expected=('GENERATING', 'PREPARED'), pending_retry=True))
        self.assertEqual(ledger.status(key), 'SENT_UNVERIFIED')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reception_local_unsent_retry_v1').fetchone()[0], 0)

    def test_permit_claim_is_one_atomic_fresh_pending_only(self):
        first, second = _Ledger(self.path), _Ledger(self.path)
        key = _message_key(self.snapshot)
        self.assertTrue(first.claim_owned(key, 'a' * 32))
        self.assertTrue(first.cleanup_owned_before_send(key, 'a' * 32, expected=('GENERATING',), pending_retry=True))
        self.assertFalse(first.claim_owned(key, 'b' * 32, pending=False))
        self.assertFalse(first.claim_pending(key))
        self.assertFalse(first.reclaim_generation(key))
        first.update(key, 'GENERATING')
        self.assertEqual(first.status(key), 'DRAFT_REVIEW')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda args: args[0].claim_owned(key, args[1], pending=True),
                                    ((first, 'b' * 32), (second, 'c' * 32))))
        self.assertEqual(sorted(results), [False, True])
        first.recover_in_flight()
        self.assertFalse(second.claim_owned(key, 'd' * 32, pending=True))
        self.assertEqual(first.status(key), 'DRAFT_REVIEW')

    def test_permit_insert_and_consumption_failures_rollback_whole_transition(self):
        ledger = _Ledger(self.path)
        key = _message_key(self.snapshot)
        self.assertTrue(ledger.claim_owned(key, 'a' * 32))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON reception_local_unsent_retry_v1 BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            ledger.cleanup_owned_before_send(key, 'a' * 32, expected=('GENERATING',), pending_retry=True)
        self.assertEqual(ledger.status(key), 'GENERATING')
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT owner FROM reception_message_owners_v1').fetchone()[0], 'a' * 32)
            db.execute('DROP TRIGGER fail_insert')
        self.assertTrue(ledger.cleanup_owned_before_send(key, 'a' * 32, expected=('GENERATING',), pending_retry=True))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_consume BEFORE UPDATE ON reception_local_unsent_retry_v1 BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            ledger.claim_owned(key, 'b' * 32, pending=True)
        self.assertEqual(ledger.status(key), 'DRAFT_REVIEW')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT state FROM reception_local_unsent_retry_v1').fetchone()[0], 'AVAILABLE')
            self.assertEqual(db.execute('SELECT count(*) FROM reception_message_owners_v1').fetchone()[0], 0)

    def test_user_or_policy_cancellation_does_not_create_permit(self):
        ledger = _Ledger(self.path)
        key = _message_key(self.snapshot)
        self.assertTrue(ledger.claim_owned(key, 'a' * 32))
        self.assertTrue(ledger.cleanup_owned_before_send(key, 'a' * 32, expected=('GENERATING',), pending_retry=False))
        self.assertEqual(ledger.status(key), 'CANCELLED')
        self.assertFalse(ledger.claim_owned(key, 'b' * 32, pending=True))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reception_local_unsent_retry_v1').fetchone()[0], 0)

    def test_available_permit_survives_fresh_process_but_consumption_cannot_repeat(self):
        ledger = _Ledger(self.path)
        key = _message_key(self.snapshot)
        self.assertTrue(ledger.claim_owned(key, 'a' * 32))
        self.assertTrue(ledger.cleanup_owned_before_send(key, 'a' * 32, expected=('GENERATING',), pending_retry=True))
        script = ("import sys; from core.reception_auto_reply import _Ledger; "
                  "d=_Ledger(sys.argv[1]); d.recover_in_flight(); "
                  "sys.exit(0 if d.claim_owned(sys.argv[2], 'b'*32, pending=True) else 1)")
        result = subprocess.run([sys.executable, '-c', script, str(self.path), key], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        reopened = _Ledger(self.path)
        reopened.recover_in_flight()
        self.assertFalse(reopened.claim_owned(key, 'c' * 32, pending=True))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT state FROM reception_local_unsent_retry_v1').fetchone()[0], 'CONSUMED')

    async def test_failed_reservation_and_failed_cleanup_remain_fail_closed(self):
        flow = self.flow()
        job = self.claim(flow)
        prepared = await flow.prepare(job)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_all BEFORE UPDATE ON reception_messages BEGIN SELECT RAISE(ABORT,'test'); END")
        result = flow.reserve_send(prepared, self.snapshot)
        self.assertEqual(result.status, 'CANCELLED')
        self.assertFalse(flow._reservations)
        self.assertEqual(flow.status_for(self.snapshot), 'PREPARED')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reception_message_owners_v1').fetchone()[0], 1)

    async def test_confirmed_local_not_sent_releases_owner_for_pdd_target_retry(self):
        snapshot = replace(self.snapshot, platform='pinduoduo', pending_reply_authorized=False)
        flow = self.flow()
        flow.observe(snapshot)
        current = replace(snapshot, message_id='new', baseline_message_ids=('history', 'new'))
        job = flow.observe(current)
        prepared = await flow.prepare(job)
        reservation = flow.reserve_send(prepared, current)
        self.assertIsInstance(reservation, SendReservation)
        self.assertEqual(flow.complete_send(reservation, SendAdapterResult(status='NOT_SENT', reservation_id=reservation.reservation_id, side_effect_started=False)).status, 'CANCELLED')
        self.assertIsNotNone(flow.observe(current))

    async def test_recovery_after_reservation_retains_owner_and_valid_completion(self):
        old = self.flow()
        job = self.claim(old)
        prepared = await old.prepare(job)
        reservation = old.reserve_send(prepared, self.snapshot)
        self.assertIsInstance(reservation, SendReservation)
        new = self.flow()
        self.assertIsNone(self.claim(new))
        result = SendAdapterResult(status='SENT', platform_confirmed=True,
            reservation_id=reservation.reservation_id, outgoing_message_id='out')
        self.assertEqual(old.complete_send(reservation, result).status, 'SENT')
        self.assertEqual(new.status_for(self.snapshot), 'SENT')


if __name__ == '__main__':
    unittest.main()
