"""Temporary-SQLite tests for cross-restart store-level send guards."""
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from core.reception_auto_reply import _Ledger


class StoreUnverifiedGuardTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'ledger.sqlite'
        self.ledger = _Ledger(self.path)

    def prepare(self, key, owner):
        self.assertTrue(self.ledger.claim_owned(key, owner))
        self.assertTrue(self.ledger.transition_owned(key, owner, 'PREPARED', expected=('GENERATING',)))

    def test_persisted_guard_survives_reopen_and_identity_rebinding(self):
        key, owner = 'a' * 64, 'b' * 32
        self.prepare(key, owner)
        self.assertEqual(self.ledger.reserve_owned_store(key, owner, 'c' * 32, 'douyin', 'shop-private'), 'RESERVED')
        reopened = _Ledger(self.path)
        reopened.recover_in_flight()
        self.assertTrue(reopened.store_guarded('douyin', 'shop-private'))
        self.assertFalse(reopened.store_guarded('pinduoduo', 'shop-private'))
        self.assertFalse(reopened.store_guarded('douyin', 'other-shop'))
        self.assertEqual(reopened.status(key), 'SENT_UNVERIFIED')
        self.assertNotIn(b'shop-private', self.path.read_bytes())

    def test_only_one_simultaneous_reservation_per_store(self):
        keys = ('a' * 64, 'b' * 64)
        owners = ('a' * 32, 'b' * 32)
        for key, owner in zip(keys, owners):
            self.prepare(key, owner)
        def reserve(index):
            return _Ledger(self.path).reserve_owned_store(keys[index], owners[index], str(index) * 32, 'douyin', 'same-shop')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, (0, 1)))
        self.assertEqual(sorted(results), ['RESERVED', 'STORE_BLOCKED'])
        self.assertEqual(sorted(self.ledger.status(key) for key in keys), ['PREPARED', 'SENT_UNVERIFIED'])

    def test_insert_failure_rolls_back_message_transition(self):
        key, owner = 'a' * 64, 'b' * 32
        self.prepare(key, owner)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER reject_store_guard BEFORE INSERT ON reception_store_unverified_v1 BEGIN SELECT RAISE(ABORT,'failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.reserve_owned_store(key, owner, 'c' * 32, 'douyin', 'shop')
        self.assertEqual(self.ledger.status(key), 'PREPARED')
        self.assertFalse(self.ledger.store_guarded('douyin', 'shop'))

    def test_only_exact_terminal_reservation_releases_guard(self):
        key, owner, token = 'a' * 64, 'b' * 32, 'c' * 32
        self.prepare(key, owner)
        self.assertEqual(self.ledger.reserve_owned_store(key, owner, token, 'douyin', 'shop'), 'RESERVED')
        for wrong in (('z' * 64, owner, token, 'douyin', 'shop'), (key, 'z' * 32, token, 'douyin', 'shop'),
                      (key, owner, 'z' * 32, 'douyin', 'shop'), (key, owner, token, 'douyin', 'wrong')):
            self.assertFalse(self.ledger.complete_owned_store(*wrong, 'SENT'))
        self.assertTrue(self.ledger.complete_owned_store(key, owner, token, 'douyin', 'shop', 'SENT_UNVERIFIED'))
        self.assertTrue(self.ledger.store_guarded('douyin', 'shop'))
        self.assertTrue(self.ledger.complete_owned_store(key, owner, token, 'douyin', 'shop', 'SENT'))
        self.assertFalse(self.ledger.store_guarded('douyin', 'shop'))
        self.assertEqual(self.ledger.status(key), 'SENT')

    def test_expired_unknown_is_not_proof_of_no_send_or_retry(self):
        key, owner, nonce = "a" * 64, "b" * 32, "c" * 32
        self.prepare(key, owner)
        self.assertEqual(self.ledger.reserve_owned_store(key, owner, nonce, "douyin", "shop"), "RESERVED")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET updated_at=1 WHERE message_key=?", (key,))
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        fresh = _Ledger(self.path)
        # 2026-11-26（661ca34）：TTL 结算（status_before=SENT_UNVERIFIED）的
        # CANCELLED 属于「发送后从未确认」，dispatch_evidence 返回
        # verified_not_sent 让义务重开重试；include_unsettled 仍返回 unsettled。
        self.assertEqual(fresh.dispatch_evidence(key), "verified_not_sent")
        self.assertEqual(fresh.dispatch_evidence(key, include_unsettled=True), "unsettled")
        self.assertFalse(fresh.claim_owned(key, "d" * 32, pending=True, cancelled_target=True))
        self.assertTrue(fresh.claim_owned("e" * 64, "f" * 32))

    def test_guard_delete_failure_rolls_back_terminal_message_state(self):
        key, owner, token = 'a' * 64, 'b' * 32, 'c' * 32
        self.prepare(key, owner)
        self.assertEqual(self.ledger.reserve_owned_store(key, owner, token, 'douyin', 'shop'), 'RESERVED')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER reject_guard_delete BEFORE DELETE ON reception_store_unverified_v1 BEGIN SELECT RAISE(ABORT,'failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.complete_owned_store(key, owner, token, 'douyin', 'shop', 'SENT')
        self.assertEqual(self.ledger.status(key), 'SENT_UNVERIFIED')
        self.assertTrue(self.ledger.store_guarded('douyin', 'shop'))

    def test_guard_read_fails_closed_on_invalid_identity_or_damaged_table(self):
        for platform, shop in (('unknown', 'shop'), ('douyin', ''), ('douyin', None)):
            with self.assertRaises((ValueError, TypeError)):
                self.ledger.store_guarded(platform, shop)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DROP TABLE reception_store_unverified_v1')
        with self.assertRaises(sqlite3.OperationalError):
            self.ledger.store_guarded('douyin', 'shop')

    def test_unmapped_legacy_unknown_blocks_all_stores_and_atomic_reservation(self):
        # Reproduce upgrading the original three-column ledger, not a new guard.
        legacy = Path(self.folder.name) / 'legacy.sqlite'
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute('CREATE TABLE reception_messages (message_key TEXT PRIMARY KEY, status TEXT NOT NULL, updated_at REAL NOT NULL)')
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', 1)", ('d' * 64,))
        upgraded = _Ledger(legacy)
        self.assertTrue(upgraded.legacy_unverified_present())
        self.assertTrue(upgraded.store_guarded('douyin', 'any'))
        self.assertTrue(upgraded.store_guarded('pinduoduo', 'other'))
        self.assertTrue(upgraded.claim_owned('a' * 64, 'b' * 32))
        self.assertTrue(upgraded.transition_owned('a' * 64, 'b' * 32, 'PREPARED', expected=('GENERATING',)))
        self.assertEqual(upgraded.reserve_owned_store('a' * 64, 'b' * 32, 'c' * 32, 'douyin', 'any'), 'LEGACY_UNVERIFIED')
        self.assertEqual(upgraded.status('a' * 64), 'PREPARED')
        self.assertEqual(upgraded.status('d' * 64), 'SENT_UNVERIFIED')
        for status in ('CANCELLED', 'PREPARED', 'GENERATING', 'SENT', 'ANSWER_PRESENT'):
            upgraded.update('d' * 64, status)
            self.assertEqual(upgraded.status('d' * 64), 'SENT_UNVERIFIED')
            self.assertTrue(upgraded.legacy_unverified_present())
        self.assertTrue(_Ledger(legacy).legacy_unverified_present())

    def test_unverified_guard_must_match_live_owner(self):
        key, owner = 'a' * 64, 'b' * 32
        self.prepare(key, owner)
        self.assertEqual(self.ledger.reserve_owned_store(key, owner, 'c' * 32, 'douyin', 'shop'), 'RESERVED')
        self.assertFalse(self.ledger.legacy_unverified_present())
        self.assertFalse(self.ledger.store_guarded('pinduoduo', 'unrelated'))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_message_owners_v1 SET owner=? WHERE message_key=?", ('d' * 32, key))
        self.assertTrue(self.ledger.legacy_unverified_present())
        self.assertTrue(self.ledger.store_guarded('pinduoduo', 'unrelated'))

    def test_orphan_guard_blocks_all_stores(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)', ('a' * 64, 'b' * 64, 'c' * 32, 'd' * 32))
        self.assertTrue(self.ledger.legacy_unverified_present())
        self.assertTrue(self.ledger.store_guarded('douyin', 'unrelated'))


class PddGuardReceiptIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_reception_receipt_native_integration import ReceiptNativeIntegrationTests
        ReceiptNativeIntegrationTests.setUpClass()

    def setUp(self):
        from tests.test_reception_receipt_native_integration import ReceiptNativeIntegrationTests
        self.fixture = ReceiptNativeIntegrationTests('test_late_history_settles_original_without_replay_or_automatic_arm')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_official_history_atomically_releases_guard_and_preserves_answer_present(self):
        f = self.fixture
        f.submit_then_timeout()
        context = f.record.context
        self.assertTrue(f.fixture.core.store_guarded('pinduoduo', context.shop_id))
        f.recover()
        self.assertFalse(f.fixture.core.store_guarded('pinduoduo', context.shop_id))
        self.assertEqual(f.fixture.core.status_for(f.source), 'ANSWER_PRESENT')

    def test_mismatched_reservation_cannot_release_guard_or_confirm_receipt(self):
        from tests.test_reception_receipts import ReceiptStoreTests
        f = self.fixture
        f.submit_then_timeout()
        context = f.record.context
        with closing(sqlite3.connect(f.fixture.core._ledger.path)) as db, db:
            db.execute("UPDATE reception_store_unverified_v1 SET reservation_id='different' WHERE message_key=?", (context.message_key,))
        identity = {'shop_id': context.shop_id, 'operator_id': context.operator_id, 'document_epoch': '1234567.5'}
        ticket = f.store.begin_history_read(f.record.receipt_id, live_identity=identity)
        result = f.store.confirm_history(ticket, ReceiptStoreTests().envelope(ticket, context), live_identity=identity)
        self.assertEqual(result.status, 'REJECTED')
        self.assertEqual(result.reason, 'RECEIPT_GUARD_MISMATCH')
        self.assertEqual(f.fixture.core.status_for(f.source), 'SENT_UNVERIFIED')
        self.assertTrue(f.fixture.core.store_guarded('pinduoduo', context.shop_id))

    def test_history_and_guard_release_roll_back_together(self):
        from tests.test_reception_receipts import ReceiptStoreTests
        f = self.fixture
        f.submit_then_timeout()
        context = f.record.context
        with closing(sqlite3.connect(f.fixture.core._ledger.path)) as db, db:
            db.execute("CREATE TRIGGER reject_guard_delete BEFORE DELETE ON reception_store_unverified_v1 BEGIN SELECT RAISE(ABORT,'failure'); END")
        identity = {'shop_id': context.shop_id, 'operator_id': context.operator_id, 'document_epoch': '1234567.5'}
        ticket = f.store.begin_history_read(f.record.receipt_id, live_identity=identity)
        with self.assertRaises(sqlite3.IntegrityError):
            f.store.confirm_history(ticket, ReceiptStoreTests().envelope(ticket, context), live_identity=identity)
        self.assertEqual(f.fixture.core.status_for(f.source), 'SENT_UNVERIFIED')
        self.assertTrue(f.fixture.core.store_guarded('pinduoduo', context.shop_id))
        self.assertEqual(f.store.get(f.record.receipt_id).state, 'SUBMITTED')

    def test_legacy_unknown_gate_releases_only_after_official_reconciliation(self):
        f = self.fixture
        f.submit_then_timeout()
        with closing(sqlite3.connect(f.fixture.core._ledger.path)) as db, db:
            db.execute('DELETE FROM reception_store_unverified_v1')
        self.assertTrue(f.fixture.core.legacy_unverified_present())
        self.assertTrue(f.fixture.core.store_guarded('douyin', 'unrelated'))
        f.recover()
        self.assertEqual(f.fixture.core.status_for(f.source), 'ANSWER_PRESENT')
        self.assertFalse(f.fixture.core.legacy_unverified_present())


if __name__ == '__main__':
    unittest.main()
