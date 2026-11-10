"""Bounded pilot reservation checks with temporary ledgers and synthetic accounts."""
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from core.reception_auto_reply import SendAdapterResult, SendReservation, _store_key
from tests import test_reception_douyin_pilot_core as fixtures
from tests import test_reception_production as production_fixtures
from ui.reception_auto_reply import OwnedPageTransport


class BoundedReservationTests(fixtures.DouyinPilotCoreTests):
    def setUp(self):
        env = patch.dict('os.environ', {'VUTIDE_DOUYIN_PILOT_ONLY': '1'})
        env.start()
        self.addCleanup(env.stop)
        super().setUp()

    async def reserve(self):
        self.add_legacy()
        self.flow.enable_bounded_douyin_pilot(self.scope.session_id, self.scope.shop_id,
            self.scope.operator_id, self.authority, frozenset({'a' * 64}))
        self.flow.set_enabled(self.scope.session_id, True)
        job = self.observe()
        prepared = await self.flow.prepare(job)
        result = self.flow.reserve_send(prepared, self.snapshot)
        self.assertIsInstance(result, SendReservation)
        return result

    async def test_own_guard_is_allowed_and_new_orphan_is_refused(self):
        reservation = await self.reserve()
        self.assertEqual(self.flow.validate_reservation(reservation, self.snapshot), (True, 'ready'))
        self.assertTrue(self.flow.bounded_pilot_reservation_guard(reservation))
        self.add_legacy('b' * 64)
        self.assertEqual(self.flow.validate_reservation(reservation, self.snapshot),
                         (False, 'pilot_send_guard_unverified'))
        self.assertFalse(self.flow.bounded_pilot_reservation_guard(reservation))
        self.assertEqual(self.flow._ledger.status(reservation.job.message_key), 'SENT_UNVERIFIED')

    async def test_proven_not_sent_settles_without_touching_new_orphan(self):
        reservation = await self.reserve()
        self.add_legacy('b' * 64)
        self.assertFalse(self.flow.validate_reservation(reservation, self.snapshot)[0])
        outcome = self.flow.complete_send(reservation, SendAdapterResult(status='NOT_SENT',
            reservation_id=reservation.reservation_id, side_effect_started=False))
        self.assertEqual(outcome.status, 'CANCELLED')
        self.assertEqual(self.flow._ledger.status('b' * 64), 'SENT_UNVERIFIED')

    async def test_ambiguous_or_started_send_keeps_unknown(self):
        reservation = await self.reserve()
        self.add_legacy('b' * 64)
        self.assertFalse(self.flow.validate_reservation(reservation, self.snapshot)[0])
        outcome = self.flow.complete_send(reservation, SendAdapterResult(status='NOT_SENT',
            reservation_id=reservation.reservation_id, side_effect_started=True))
        self.assertEqual(outcome.status, 'SENT_UNVERIFIED')
        self.assertEqual(self.flow._ledger.status(reservation.job.message_key), 'SENT_UNVERIFIED')

    async def test_missing_or_wrong_guard_and_db_error_fail_closed(self):
        reservation = await self.reserve()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE reception_store_unverified_v1 SET reservation_id=? WHERE message_key=?',
                       ('f' * 32, reservation.job.message_key))
        self.assertFalse(self.flow.bounded_pilot_reservation_guard(reservation))
        with patch.object(self.flow._ledger, '_connect', side_effect=sqlite3.OperationalError('synthetic')):
            self.assertFalse(self.flow.bounded_pilot_reservation_guard(reservation))
        with patch.object(self.flow._ledger, '_connect', side_effect=RuntimeError('synthetic')):
            self.assertFalse(self.flow.bounded_pilot_reservation_guard(reservation))
        self.assertEqual(self.flow._ledger.status(reservation.job.message_key), 'SENT_UNVERIFIED')

    async def test_other_store_guard_does_not_block_and_same_store_remains_unique(self):
        reservation = await self.reserve()
        other_key, other_owner, other_reservation = 'c' * 64, 'd' * 32, 'e' * 32
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', 1)", (other_key,))
            db.execute('INSERT INTO reception_message_owners_v1 VALUES (?, ?)', (other_key, other_owner))
            db.execute('INSERT INTO reception_store_unverified_v1 VALUES (?, ?, ?, ?)',
                       (_store_key('douyin', 'different-shop'), other_key, other_owner, other_reservation))
        self.assertTrue(self.flow.bounded_pilot_reservation_guard(reservation))
        with closing(sqlite3.connect(self.path)) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('UPDATE reception_store_unverified_v1 SET store_key=? WHERE message_key=?',
                           (_store_key('douyin', self.scope.shop_id), other_key))
        self.assertTrue(self.flow.bounded_pilot_reservation_guard(reservation))

    async def test_revoked_bounded_permit_cannot_fall_back_to_unbounded(self):
        reservation = await self.reserve()
        self.flow.disable_douyin_pilot(self.scope.session_id)
        self.assertFalse(self.flow.bounded_pilot_reservation_guard(reservation))
        self.assertEqual(self.flow._ledger.status(reservation.job.message_key), 'SENT_UNVERIFIED')

    async def test_bounded_reservation_missing_marker_fails_closed(self):
        reservation = await self.reserve()
        self.flow._bounded_pilot_reservations.remove(reservation.reservation_id)
        self.assertFalse(self.flow.bounded_pilot_reservation_guard(reservation))
        self.assertEqual(self.flow._ledger.status(reservation.job.message_key), 'SENT_UNVERIFIED')


class FinalBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        production_fixtures.ReceptionProductionTests.setUpClass()

    def setUp(self):
        self.case = production_fixtures.ReceptionProductionTests(
            'test_sdk_last_authorization_rejects_revoked_flag_even_when_official_ids_unchanged')
        self.case.setUp()
        self.addCleanup(self.case.tearDown)

    def test_transport_rechecks_guard_after_reservation_before_renderer(self):
        case, checked = self.case, []
        fresh = case.prepare()
        fake = case.transport

        class BoundaryTransport(OwnedPageTransport):
            def send(self, page, session, profile, expected, text, callback, *, authorized=None, dispatch_nonce=None):
                allowed = authorized()
                checked.append(allowed)
                if allowed:
                    fake.send(page, session, profile, expected, text, callback)
                else:
                    callback({'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
                              'side_effect_started': False, 'verified_not_sent': True,
                              'diagnostics': ['authorization_revoked']})

        case.controller.transport = BoundaryTransport()
        with patch.object(case.core, 'bounded_pilot_reservation_guard', side_effect=[True, False]) as guard:
            fake.respond(case.sid, fresh)
        self.assertEqual(checked, [False])
        self.assertEqual(guard.call_count, 2)
        self.assertFalse(fake.sends)
        self.assertEqual(case.core.last_outcomes[case.sid].status, 'CANCELLED')


if __name__ == '__main__':
    unittest.main()
