"""Temporary SQLite and genuine controller/authority; no platform calls."""
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.reception_auto_reply import ReceptionAutoReply
import tests.test_pilot_qt_cdp_integration as pilot_fixtures


class BoundedPilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pilot_fixtures.PilotQtCdpIntegrationTests.setUpClass()

    def setUp(self):
        self.case = pilot_fixtures.PilotQtCdpIntegrationTests('test_pilot_card_reports_real_running_and_stopped_state_without_writing_preference')
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'isolated.sqlite3'
        self.core = ReceptionAutoReply(ledger_path=self.path, clock=lambda: self.case.fixture.now,
            reply_engine=AsyncMock(return_value={'text': 'synthetic', 'may_auto_send': True}))
        self.case.controller.core = self.core
        self.sid = self.case.sid
        record = self.case.fixture.registry.get(self.sid)
        self.shop, self.operator = record['shop_id'], record['user_id']
        self.authority = self.case.controller.prepare_douyin_pilot_authority(self.sid)
        self.assertIsNotNone(self.authority)

    def add_orphan(self, key):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', 1)", (key,))

    def enable(self, approved):
        return self.core.enable_bounded_douyin_pilot(self.sid, self.shop, self.operator, self.authority, approved)

    def test_approved_orphan_passes(self):
        self.add_orphan('a' * 64)
        self.assertIsNotNone(self.enable(frozenset({'a' * 64})))
        self.assertTrue(self.core.pilot_active(self.sid))
        self.assertFalse(self.core.pilot_guarded(self.sid, 'douyin', self.shop, self.operator))

    def test_new_orphan_never_enters_approved_permit(self):
        self.add_orphan('a' * 64)
        self.add_orphan('b' * 64)
        with self.assertRaises(ValueError):
            self.enable(frozenset({'a' * 64}))
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_post_enable_new_orphan_blocks(self):
        self.add_orphan('a' * 64)
        self.enable(frozenset({'a' * 64}))
        self.add_orphan('b' * 64)
        self.assertTrue(self.core.pilot_guarded(self.sid, 'douyin', self.shop, self.operator))

    def test_invalid_cap_and_wrong_scope_are_rejected(self):
        for value in (None, set(), ['a' * 64], frozenset({'bad'}), frozenset({'A' * 64})):
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError)):
                self.enable(value)
        with self.assertRaises(ValueError):
            self.core.enable_bounded_douyin_pilot(self.sid, 'wrong-store', self.operator,
                self.authority, frozenset())
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_oversize_cap_and_corrupt_owned_unknown_are_rejected(self):
        large = frozenset(f'{n:064x}' for n in range(4097))
        with self.assertRaises(ValueError):
            self.enable(large)
        self.add_orphan('a' * 64)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO reception_message_owners_v1 VALUES (?, ?)', ('a' * 64, 'b' * 32))
        with self.assertRaises(sqlite3.IntegrityError):
            self.enable(frozenset({'a' * 64}))
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_lost_verified_identity_rejected(self):
        self.case.ui.account_states[self.sid] = 'unverified'
        with self.assertRaises(ValueError):
            self.enable(frozenset())
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_snapshot_never_adds_removed_approved_key_back(self):
        self.add_orphan('a' * 64)
        self.enable(frozenset({'a' * 64, 'b' * 64}))
        self.add_orphan('b' * 64)
        self.assertTrue(self.core.pilot_guarded(self.sid, 'douyin', self.shop, self.operator))

    def test_database_writer_cannot_race_snapshot_and_new_record_after_snapshot_blocks(self):
        self.add_orphan('a' * 64)
        original = self.core._ledger._legacy_unverified_present
        locked = []
        def probe(db, *args, **kwargs):
            with closing(sqlite3.connect(self.path, timeout=0.01)) as other:
                with self.assertRaises(sqlite3.OperationalError):
                    other.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', 1)", ('b' * 64,))
                locked.append(True)
            return original(db, *args, **kwargs)
        with patch.object(self.core._ledger, '_legacy_unverified_present', side_effect=probe):
            self.enable(frozenset({'a' * 64}))
        self.assertEqual(locked, [True])
        self.add_orphan('b' * 64)
        self.assertTrue(self.core.pilot_guarded(self.sid, 'douyin', self.shop, self.operator))

    def test_new_orphan_between_snapshot_and_permit_is_not_waived(self):
        self.add_orphan('a' * 64)
        original = self.authority.binding_valid
        calls = []
        def changed(*args):
            calls.append(True)
            if len(calls) == 2:
                self.add_orphan('b' * 64)
            return original(*args)
        with patch.object(self.authority, 'binding_valid', side_effect=changed):
            self.enable(frozenset({'a' * 64}))
        self.assertEqual(len(calls), 2)
        self.assertTrue(self.core.pilot_guarded(self.sid, 'douyin', self.shop, self.operator))

    def test_binding_changes_between_snapshot_and_permit_rejected(self):
        original = self.authority.binding_valid
        calls = []
        def changed(*args):
            calls.append(True)
            if len(calls) == 2:
                self.case.ui.account_states[self.sid] = 'unverified'
            return original(*args)
        with patch.object(self.authority, 'binding_valid', side_effect=changed):
            with self.assertRaises(ValueError):
                self.enable(frozenset())
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_reentrant_stop_invalidates_pending_permit(self):
        original = self.authority.binding_valid
        def stop(*args):
            self.core.disable_douyin_pilot(self.sid)
            return original(*args)
        with patch.object(self.authority, 'binding_valid', side_effect=stop):
            with self.assertRaises(ValueError):
                self.enable(frozenset())
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_reentrant_start_is_refused_until_cap_is_checked(self):
        original = self.authority.binding_valid
        attempts = []
        def start(*args):
            with self.assertRaises(ValueError):
                self.core.set_enabled(self.sid, True)
            attempts.append(True)
            return original(*args)
        with patch.object(self.authority, 'binding_valid', side_effect=start):
            self.enable(frozenset())
        self.assertTrue(attempts)
        self.assertFalse(self.core._state(self.sid).enabled)

    def test_database_commit_failure_never_creates_permit(self):
        original_connect = self.core._ledger._connect
        class BrokenCommit:
            def __init__(self, manager): self.manager = manager
            def __enter__(self): return self.manager.__enter__()
            def __exit__(self, kind, error, tb):
                failure = sqlite3.OperationalError('synthetic commit failure')
                self.manager.__exit__(sqlite3.OperationalError, failure, None)
                raise failure
        with patch.object(self.core._ledger, '_connect', side_effect=lambda: BrokenCommit(original_connect())):
            with self.assertRaises(sqlite3.OperationalError):
                self.enable(frozenset())
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_forged_authority_rejected(self):
        fake = type('Fake', (), {'binding_valid': lambda *args: True})()
        with self.assertRaises(ValueError):
            self.core.enable_bounded_douyin_pilot(self.sid, self.shop, self.operator, fake, frozenset())
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_other_thread_cannot_cancel_issuance_marker(self):
        original = self.authority.binding_valid
        observed = []
        def attempt(*args):
            def worker():
                try: self.core.disable_douyin_pilot(self.sid)
                except RuntimeError: observed.append('rejected')
            thread = threading.Thread(target=worker)
            thread.start(); thread.join(2)
            return original(*args)
        with patch.object(self.authority, 'binding_valid', side_effect=attempt):
            self.enable(frozenset())
        self.assertEqual(observed, ['rejected', 'rejected'])
        self.assertTrue(self.core.pilot_active(self.sid))

    def test_unbounded_manual_path_refuses_nonempty_orphan_set(self):
        self.add_orphan('a' * 64)
        with self.assertRaisesRegex(ValueError, 'pilot_approved_snapshot_required'):
            self.core.enable_douyin_pilot(self.sid, self.shop, self.operator, self.authority)
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_bounded_entry_requires_pilot_only_process(self):
        self.core._douyin_pilot_only = False
        with self.assertRaisesRegex(ValueError, 'pilot_only_mode_required'):
            self.enable(frozenset())
        self.assertFalse(self.core.pilot_active(self.sid))


if __name__ == '__main__':
    unittest.main()

