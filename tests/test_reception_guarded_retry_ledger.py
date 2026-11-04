"""Temporary SQLite tests: no production DB, platform, or retry authorization."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from dataclasses import replace
from unittest.mock import AsyncMock
import sqlite3
import tempfile
import unittest

from core.reception_auto_reply import _Ledger, ReceptionAutoReply, ReceptionSnapshot, _message_key


class GuardedRetryLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'ledger.sqlite3'
        self.ledger = _Ledger(self.path)
        self.key = 'a' * 64
        self.operator = 'b' * 64

    def install_table(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('''CREATE TABLE douyin_single_retry_v1 (
                message_key TEXT PRIMARY KEY, operator_digest TEXT NOT NULL, state TEXT NOT NULL)''')

    def set_rows(self, status, state):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR REPLACE INTO reception_messages VALUES (?,?,?)', (self.key, status, 10.0))
            db.execute('INSERT OR REPLACE INTO douyin_single_retry_v1 VALUES (?,?,?)',
                       (self.key, self.operator, state))

    def read(self):
        with closing(sqlite3.connect(self.path)) as db:
            return (db.execute('SELECT status FROM reception_messages WHERE message_key=?', (self.key,)).fetchone(),
                    db.execute('SELECT state FROM douyin_single_retry_v1 WHERE message_key=?', (self.key,)).fetchone())

    def test_default_does_not_create_retry_table_and_old_claim_semantics_remain(self):
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='douyin_single_retry_v1'").fetchone())
        self.assertTrue(self.ledger.claim(self.key, 'BASELINE'))
        self.assertTrue(self.ledger.claim_pending(self.key))
        self.assertFalse(self.ledger.claim_pending(self.key))
        self.assertFalse(self.ledger._consume_single_retry(self.key, self.operator))

    def test_existing_consumed_or_available_marker_blocks_all_legacy_reclaim_paths(self):
        self.install_table()
        for marker in ('AVAILABLE', 'CONSUMED', 'EXHAUSTED', 'corrupt'):
            for status in ('BASELINE', 'DRAFT_REVIEW', 'PREPARED', 'ERROR', 'SKIPPED', 'CANCELLED'):
                with self.subTest(marker=marker, status=status):
                    self.set_rows(status, marker)
                    self.assertFalse(self.ledger.claim_pending(self.key))
                    self.assertFalse(self.ledger.reclaim_generation(self.key))
                    self.assertFalse(self.ledger.reclaim_cancelled_target(self.key))
                    self.ledger.update(self.key, 'GENERATING')
                    self.assertEqual(self.read(), ((status,), (marker,)))

    def test_crash_recovery_cannot_reclaim_consumed_retry(self):
        self.install_table()
        for status in ('GENERATING', 'PREPARED'):
            with self.subTest(status=status):
                self.set_rows(status, 'CONSUMED')
                reopened = _Ledger(self.path)
                reopened.recover_in_flight()
                self.assertEqual(self.read(), (('DRAFT_REVIEW',), ('CONSUMED',)))
                self.assertFalse(reopened.claim_pending(self.key))
                self.assertFalse(reopened.reclaim_generation(self.key))

    def test_consume_is_atomic_once_across_connections_and_operator_bound(self):
        self.install_table()
        self.set_rows('CANCELLED', 'AVAILABLE')
        self.assertFalse(self.ledger._consume_single_retry(self.key, 'c' * 64))
        with ThreadPoolExecutor(max_workers=12) as executor:
            results = list(executor.map(lambda _: _Ledger(self.path)._consume_single_retry(self.key, self.operator), range(12)))
        self.assertEqual(results.count(True), 1)
        self.assertEqual(self.read(), (('GENERATING',), ('CONSUMED',)))
        self.assertFalse(self.ledger._consume_single_retry(self.key, self.operator))

    def test_consume_failure_rolls_back_both_writes(self):
        self.install_table()
        self.set_rows('CANCELLED', 'AVAILABLE')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_consume BEFORE UPDATE ON douyin_single_retry_v1 BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger._consume_single_retry(self.key, self.operator)
        self.assertEqual(self.read(), (('CANCELLED',), ('AVAILABLE',)))

    def test_atomic_legacy_reclaim_does_not_overwrite_a_later_unknown_send(self):
        self.assertTrue(self.ledger.claim(self.key, 'ERROR'))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET status='SENT_UNVERIFIED' WHERE message_key=?", (self.key,))
        self.assertFalse(self.ledger.reclaim_generation(self.key))
        self.assertEqual(self.ledger.status(self.key), 'SENT_UNVERIFIED')

    def test_malformed_guard_table_fails_closed(self):
        self.assertTrue(self.ledger.claim(self.key, 'DRAFT_REVIEW'))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE douyin_single_retry_v1 (wrong_column TEXT)')
        with self.assertRaises(sqlite3.OperationalError):
            self.ledger.claim_pending(self.key)
        self.assertEqual(self.ledger.status(self.key), 'DRAFT_REVIEW')

    def test_core_pending_and_regular_paths_cannot_bypass_consumed_marker_after_restart(self):
        self.install_table()
        snap = ReceptionSnapshot(platform='douyin', session_id='session-a', shop_id='shop-a',
            operator_id='operator-a', customer_uid='buyer-a', conversation_id='conversation-a',
            message_id='message-a', source_text='synthetic', page_epoch='1:document', observed_at=100.,
            identity_verified=True, direction='incoming', is_latest=True, is_unreplied=True,
            page_ready=True, observation_complete=True, route_mode='target', target_proof=True,
            baseline_message_ids=('message-a',))
        key = _message_key(snap)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO reception_messages VALUES (?,?,?)', (key, 'PREPARED', 10.))
            db.execute('INSERT INTO douyin_single_retry_v1 VALUES (?,?,?)', (key, self.operator, 'CONSUMED'))
        engine = AsyncMock()
        for pending in (True, False):
            core = ReceptionAutoReply(ledger_path=self.path, reply_engine=engine, clock=lambda: 100.)
            core.set_enabled(snap.session_id, True)
            self.assertIsNone(core.observe(snap))  # install target baseline
            self.assertIsNone(core.observe(replace(snap, pending_reply_authorized=pending)))
            self.assertEqual(core.status_for(snap), 'DRAFT_REVIEW')
        engine.assert_not_called()


if __name__ == '__main__':
    unittest.main()
