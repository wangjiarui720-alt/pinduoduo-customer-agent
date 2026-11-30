"""Owned read timeout recovery, using temporary ledgers and synthetic pages only."""
from contextlib import closing
from dataclasses import replace
import sqlite3
import unittest

from core.reception_auto_reply import SendReservation
from tests import test_reception_owner_fence as fences
from tests import test_reception_store_production as stores
from ui.reception_auto_reply import OwnedPageTransport


class UnsentReadRecoveryCoreTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fx = fences.OwnerFenceTests()
        self.fx.setUp()
        self.addCleanup(self.fx.tmp.cleanup)

    async def prepared(self):
        flow = self.fx.flow()
        flow.observe(replace(self.fx.snapshot, message_id='history', baseline_message_ids=('history',),
                             pending_reply_authorized=False))
        job = flow.observe(self.fx.snapshot)
        self.assertIsNotNone(job)
        return flow, await flow.prepare(job)

    def retry_state(self):
        with closing(sqlite3.connect(self.fx.path)) as db:
            rows = db.execute('SELECT state FROM reception_local_unsent_retry_v1').fetchall()
        return rows

    async def test_timeout_releases_exact_unsent_owner_for_one_fresh_pending_generation(self):
        flow, prepared = await self.prepared()
        self.assertTrue(flow.defer_prepared_read_timeout(prepared))
        self.assertEqual(flow.status_for(self.fx.snapshot), 'DRAFT_REVIEW')
        self.assertEqual(self.retry_state(), [('AVAILABLE',)])
        self.assertFalse(flow._jobs)
        self.assertFalse(flow._reservations)
        for changes in ({'identity_verified': False}, {'pending_reply_authorized': False},
                        {'target_proof': False}, {'manual': True}, {'ai_enabled': False},
                        {'auto_reply_enabled': False}, {'is_latest': False}):
            self.assertIsNone(flow.observe(replace(self.fx.snapshot, **changes)))
        job = flow.observe(self.fx.snapshot)
        self.assertIsNotNone(job)
        self.assertNotEqual(job.job_id, prepared.job.job_id)
        self.assertEqual(self.retry_state(), [('CONSUMED',)])
        fresh = await flow.prepare(job)
        self.assertTrue(flow.defer_prepared_read_timeout(fresh))
        self.assertEqual(flow.status_for(self.fx.snapshot), 'CANCELLED')
        self.assertIsNone(flow.observe(self.fx.snapshot))

    async def test_pause_manual_page_and_policy_invalidation_do_not_create_retry(self):
        for mutation in ('pause', 'manual', 'page', 'prepared_policy'):
            with self.subTest(mutation=mutation):
                flow, prepared = await self.prepared()
                if mutation == 'pause':
                    flow.pause('s')
                elif mutation == 'manual':
                    flow.set_manual('s', True)
                elif mutation == 'page':
                    flow.invalidate_page('s')
                else:
                    prepared = replace(prepared, may_auto_send=False)
                self.assertFalse(flow.defer_prepared_read_timeout(prepared))
                self.assertEqual(self.retry_state(), [])
                flow.cancel_old_prepared_only(flow._prepared[next(iter(flow._prepared))])
                # A separate message keeps subcases independent in one ledger.
                self.fx.snapshot = replace(self.fx.snapshot, message_id=mutation)

    async def test_reserved_and_foreign_owner_cannot_be_deferred(self):
        flow, prepared = await self.prepared()
        reservation = flow.reserve_send(prepared, self.fx.snapshot)
        self.assertIsInstance(reservation, SendReservation)
        self.assertFalse(flow.defer_prepared_read_timeout(prepared))
        self.assertEqual(flow.status_for(self.fx.snapshot), 'SENT_UNVERIFIED')
        self.assertEqual(self.retry_state(), [])

    async def test_foreign_generation_cannot_be_released(self):
        old, prepared = await self.prepared()
        new = self.fx.flow()
        self.assertIsNotNone(self.fx.claim(new))
        self.assertFalse(old.defer_prepared_read_timeout(prepared))
        self.assertEqual(new.status_for(self.fx.snapshot), 'GENERATING')
        self.assertEqual(self.retry_state(), [])

    async def test_nonpending_and_non_douyin_do_not_create_retry(self):
        for change in ({'pending_reply_authorized': False}, {'platform': 'pinduoduo',
                        'route_mode': 'selected', 'target_proof': False, 'pending_reply_authorized': False}):
            with self.subTest(change=change):
                self.fx.snapshot = replace(self.fx.snapshot, **change)
                flow, prepared = await self.prepared()
                self.assertFalse(flow.defer_prepared_read_timeout(prepared))
                self.assertEqual(self.retry_state(), [])
                flow.cancel_old_prepared_only(prepared)
                self.fx.snapshot = replace(self.fx.snapshot, message_id='another', pending_reply_authorized=True)

    async def test_cancelled_job_is_not_revived_by_a_stale_timeout(self):
        flow, prepared = await self.prepared()
        flow.cancel_old_prepared_only(prepared)
        self.assertFalse(flow.defer_prepared_read_timeout(prepared))
        self.assertEqual(flow.status_for(self.fx.snapshot), 'CANCELLED')
        self.assertEqual(self.retry_state(), [])

    async def test_cleanup_failure_cannot_release_owner_or_grant_retry(self):
        flow, prepared = await self.prepared()
        with closing(sqlite3.connect(self.fx.path)) as db, db:
            db.execute("CREATE TRIGGER fail_defer BEFORE UPDATE ON reception_messages "
                       "WHEN NEW.status='DRAFT_REVIEW' BEGIN SELECT RAISE(ABORT,'test'); END")
        self.assertFalse(flow.defer_prepared_read_timeout(prepared))
        self.assertEqual(flow.status_for(self.fx.snapshot), 'PREPARED')
        self.assertIn(prepared.job.job_id, flow._jobs)
        self.assertEqual(self.retry_state(), [])

    async def test_pilot_mode_cannot_acquire_pending_recovery_permission(self):
        flow, prepared = await self.prepared()
        flow._douyin_pilot_only = True
        self.assertFalse(flow.defer_prepared_read_timeout(prepared))
        self.assertEqual(self.retry_state(), [])


class UnsentReadRecoveryControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stores.ReceptionStoreProductionTests.setUpClass()

    def setUp(self):
        self.fx = stores.ReceptionStoreProductionTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.f, self.controller = self.fx.fixture, self.fx.controller
        self.sid = self.f.sid
        transport = OwnedPageTransport(clock=lambda: self.f.now)
        transport._sdk_preflight_read_timeout = 30.0
        transport.snapshot = self.f.transport.snapshot
        def send(page, session, profile, expected, text, callback, **options):
            if options.get('authorized', lambda: True)():
                self.f.transport.send(page, session, profile, expected, text, callback)
        transport.send = send
        transport.confirm = lambda page, session, profile, expected, text, callback: (
            self.f.transport.snapshot(page, session, profile, callback))
        self.controller.transport = transport

    def before_send(self):
        self.fx.pending_ready()
        ticket = self.fx.pending_ticket()
        self.f.transport.respond(self.sid, self.fx.cut_raw())
        self.fx.wait_prepared()
        return ticket

    def expire(self):
        self.f.now += 30.1
        self.controller.tick()

    def test_first_timeout_rechecks_same_ticket_and_late_callback_cannot_send(self):
        ticket = self.before_send()
        original = self.controller._pending[self.sid]
        _, _, late = self.f.transport.pending.pop()
        self.expire()
        retry = self.controller._pending[self.sid]
        self.assertTrue(retry['read_retried'])
        self.assertIs(self.controller._store_tickets[self.sid], ticket)
        self.assertNotEqual(original['token'], retry['token'])
        late(self.fx.cut_raw())
        self.assertIs(self.controller._pending[self.sid], retry)
        self.assertEqual(self.f.transport.sends, [])
        self.f.transport.respond(self.sid, self.fx.cut_raw())
        self.assertEqual(len(self.f.transport.sends), 1)
        self.assertEqual(self.f.engine.await_count, 1)

    def test_second_timeout_preserves_one_fresh_pending_retry_without_sending(self):
        self.before_send()
        prepared = self.controller._prepared[self.sid]
        self.expire()
        self.expire()
        self.assertEqual(self.f.core.status_for(prepared.job.snapshot), 'DRAFT_REVIEW')
        self.assertNotIn(self.sid, self.controller._prepared)
        self.assertEqual(self.f.transport.sends, [])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.f.transport.respond(self.sid, self.fx.cut_raw())
        self.assertEqual(self.f.transport.sends, [])

    def test_late_callback_before_tick_uses_same_bounded_read_recovery(self):
        self.before_send()
        self.f.now += 30.1
        self.f.transport.respond(self.sid, self.fx.cut_raw())
        self.assertTrue(self.controller._pending[self.sid]['read_retried'])
        self.assertEqual(self.f.transport.sends, [])

    def test_recovered_pending_runs_new_generation_and_closes_with_one_confirmed_send(self):
        self.before_send()
        old = self.controller._prepared[self.sid]
        self.expire()
        self.expire()
        stale, self.f.transport.pending = self.f.transport.pending, []
        for _, _, callback in stale:
            callback(self.fx.cut_raw())
        self.assertEqual(self.f.transport.sends, [])
        self.before_send()
        fresh = self.controller._prepared[self.sid]
        self.assertNotEqual(fresh.job.job_id, old.job.job_id)
        self.f.transport.respond(self.sid, self.fx.cut_raw())
        self.f.transport.respond(self.sid, {'status': 'SENT_UNVERIFIED', 'submitted': True}, 'send')
        self.controller.tick()
        self.f.transport.respond(self.sid, self.fx.cut_raw(outgoing='synthetic safe candidate'))
        self.assertEqual(len(self.f.transport.sends), 1)
        self.assertEqual(self.f.engine.await_count, 2)
        self.assertEqual(self.f.core.status_for(fresh.job.snapshot), 'SENT')

    def test_explicit_pause_revokes_the_pending_read_without_granting_retry(self):
        self.before_send()
        prepared = self.controller._prepared[self.sid]
        self.controller.set_enabled(self.sid, False)
        self.expire()
        self.assertEqual(self.f.core.status_for(prepared.job.snapshot), 'CANCELLED')
        with closing(sqlite3.connect(self.f.core._ledger.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM reception_local_unsent_retry_v1').fetchone()[0], 0)
        self.assertEqual(self.f.transport.sends, [])

    def test_changed_identity_or_explicit_pause_cannot_recheck_or_create_permit(self):
        self.before_send()
        prepared = self.controller._prepared[self.sid]
        self.f.host._identity_epochs[self.sid] += 1
        self.expire()
        self.assertEqual(self.f.transport.sends, [])
        self.assertNotEqual(self.f.core.status_for(prepared.job.snapshot), 'DRAFT_REVIEW')

    def test_injected_transport_keeps_original_timeout_behavior(self):
        self.controller.transport = self.f.transport
        self.before_send()
        self.f.now += self.controller.js_timeout + 0.1
        self.controller.tick()
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(self.f.transport.sends, [])

