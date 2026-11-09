"""Isolated SQLite transaction tests; never run a page or production adapter."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from contextlib import closing
from unittest.mock import Mock
import sqlite3
import hashlib
import math
import time
import tempfile
import unittest

from core.reception_auto_reply import (_Ledger, _message_key, _target_id, ReceptionSnapshot)


@dataclass(frozen=True)
class _SyntheticLocalRetryProof:
    """Synthetic-only input; never a production authorization or platform proof."""
    message_key: str = field(repr=False)
    reservation_id: str = field(repr=False)
    operator_id: str = field(repr=False)
    reason: str = "SYNTHETIC_TEST_ONLY"
    local_builder: bool = True
    javascript_queued: bool = False
    side_effect_started: bool = False


class _ExperimentalSingleRetryLedger:
    """Disconnected transaction prototype, forbidden as production authorization.

    It accepts only a synthetic test reason and injected fake verifiers. It is
    not constructed or called by ReceptionAutoReply or the UI. In particular,
    existing _Ledger.claim_pending/recover_in_flight do not consult this table:
    the prototype alone cannot enforce a one-retry policy in the real app.
    """
    def __init__(self, ledger, *, proof_verifier=None, pending_verifier=None,
                 clock=time.time, observation_clock=time.monotonic, enabled=False):
        if type(ledger) is not _Ledger or enabled is not True:
            raise ValueError("experimental_retry_disabled")
        if (not callable(proof_verifier) or not callable(pending_verifier) or not callable(clock)
                or not callable(observation_clock)):
            raise ValueError("experimental_retry_test_verifiers_required")
        self.ledger, self.proof_verifier = ledger, proof_verifier
        self.pending_verifier, self.clock = pending_verifier, clock
        self.observation_clock = observation_clock
        with self.ledger.lock, self.ledger._connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS douyin_retry_experimental_v1 (
                message_key TEXT PRIMARY KEY, reservation_digest TEXT NOT NULL, operator_digest TEXT NOT NULL,
                reason TEXT NOT NULL, state TEXT NOT NULL, created_at REAL NOT NULL)''')

    def _now(self):
        value = self.clock()
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError("experimental_retry_clock_invalid")
        return float(value)

    def record_fixture_not_sent(self, proof):
        """Atomic fixture-only ledger cancellation plus AVAILABLE marker."""
        if (type(proof) is not _SyntheticLocalRetryProof or proof.reason != "SYNTHETIC_TEST_ONLY"
                or proof.local_builder is not True or proof.javascript_queued is not False
                or proof.side_effect_started is not False
                or type(proof.message_key) is not str or len(proof.message_key) != 64
                or any(c not in "0123456789abcdef" for c in proof.message_key)
                or not _target_id(proof.reservation_id) or not _target_id(proof.operator_id)
                or self.proof_verifier(proof) is not True):
            return False
        at = self._now()
        digest = hashlib.sha256(proof.reservation_id.encode("utf-8")).hexdigest()
        operator_digest = hashlib.sha256(proof.operator_id.encode("utf-8")).hexdigest()
        with self.ledger.lock, self.ledger._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.proof_verifier(proof) is not True:
                return False
            if db.execute("SELECT 1 FROM douyin_retry_experimental_v1 WHERE message_key=?", (proof.message_key,)).fetchone():
                return False
            changed = db.execute("UPDATE reception_messages SET status='CANCELLED',updated_at=? "
                "WHERE message_key=? AND status='SENT_UNVERIFIED'", (at, proof.message_key))
            if changed.rowcount != 1:
                return False
            db.execute("INSERT INTO douyin_retry_experimental_v1 VALUES (?,?,?,?,?,?)",
                       (proof.message_key, digest, operator_digest, proof.reason, "AVAILABLE", at))
            return True

    def claim_fixture_pending(self, snapshot):
        """Atomic test-only CANCELLED→GENERATING and AVAILABLE→CONSUMED."""
        if (type(snapshot) is not ReceptionSnapshot or snapshot.platform != "douyin"
                or snapshot.route_mode != "target" or snapshot.target_proof is not True
                or snapshot.pending_reply_authorized is not True or snapshot.identity_verified is not True
                or snapshot.direction != "incoming" or snapshot.is_latest is not True or snapshot.is_unreplied is not True
                or snapshot.page_ready is not True or snapshot.observation_complete is not True or snapshot.baseline_complete is not True
                or snapshot.manual is not False or snapshot.draft_text != ""
                or snapshot.auto_reply_enabled is not True or snapshot.ai_enabled is not True
                or snapshot.sender_is_automated is not False or snapshot.suppress_auto_reply is not False
                or type(snapshot.source_text) is not str or not snapshot.source_text.strip()
                or isinstance(snapshot.page_epoch, bool) or not isinstance(snapshot.page_epoch, (str, int))
                or isinstance(snapshot.page_epoch, str) and not snapshot.page_epoch.strip()
                or isinstance(snapshot.page_epoch, int) and snapshot.page_epoch < 0
                or any(not _target_id(value) for value in (snapshot.session_id, snapshot.shop_id,
                    snapshot.operator_id, snapshot.customer_uid, snapshot.conversation_id, snapshot.message_id))
                or self.pending_verifier(snapshot) is not True):
            return False
        observed_now = self.observation_clock()
        if (type(observed_now) not in (int, float) or not math.isfinite(observed_now)
                or type(snapshot.observed_at) not in (int, float) or not math.isfinite(snapshot.observed_at)
                or not -1 <= observed_now - snapshot.observed_at <= 15):
            return False
        key, at = _message_key(snapshot), self._now()
        with self.ledger.lock, self.ledger._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute('''SELECT r.state,m.status,r.operator_digest FROM douyin_retry_experimental_v1 r
                JOIN reception_messages m ON m.message_key=r.message_key WHERE r.message_key=?''', (key,)).fetchone()
            operator_digest = hashlib.sha256(snapshot.operator_id.encode("utf-8")).hexdigest()
            if row != ("AVAILABLE", "CANCELLED", operator_digest):
                return False
            observed_now = self.observation_clock()
            if (type(observed_now) not in (int, float) or not math.isfinite(observed_now)
                    or not -1 <= observed_now - snapshot.observed_at <= 15
                    or self.pending_verifier(snapshot) is not True):
                return False
            changed = db.execute("UPDATE reception_messages SET status='GENERATING',updated_at=? "
                "WHERE message_key=? AND status='CANCELLED'", (at, key))
            consumed = db.execute("UPDATE douyin_retry_experimental_v1 SET state='CONSUMED' "
                "WHERE message_key=? AND state='AVAILABLE'", (key,))
            if changed.rowcount != 1 or consumed.rowcount != 1:
                raise RuntimeError("experimental_retry_atomicity_failed")
            return True




class ExperimentalRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'synthetic.sqlite3'
        self.ledger = _Ledger(self.path)
        self.snapshot = ReceptionSnapshot(platform='douyin', session_id='test-session', shop_id='test-shop',
            operator_id='test-operator', customer_uid='test-buyer', conversation_id='test-conversation',
            message_id='test-message', source_text='private test source', page_epoch='1:test-document',
            observed_at=100., identity_verified=True, direction='incoming', is_latest=True, is_unreplied=True,
            page_ready=True, observation_complete=True, manual=False, draft_text='', route_mode='target',
            target_proof=True, pending_reply_authorized=True)
        self.key = _message_key(self.snapshot)
        self.proof = _SyntheticLocalRetryProof(self.key, 'test-reservation', 'test-operator')

    def enabled(self, ledger=None, *, proof=None, pending=None):
        return _ExperimentalSingleRetryLedger(ledger or self.ledger, enabled=True,
            proof_verifier=proof or (lambda p: p == self.proof),
            pending_verifier=pending or (lambda s: s == self.snapshot),
            clock=lambda: 100., observation_clock=lambda: 100.)

    def status(self):
        with closing(sqlite3.connect(self.path)) as db:
            return (db.execute('SELECT status FROM reception_messages WHERE message_key=?', (self.key,)).fetchone(),
                    db.execute('SELECT state FROM douyin_retry_experimental_v1 WHERE message_key=?', (self.key,)).fetchone())

    def test_default_off_creates_no_retry_table(self):
        with self.assertRaisesRegex(ValueError, 'disabled'):
            _ExperimentalSingleRetryLedger(self.ledger)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='douyin_retry_experimental_v1'").fetchone())

    def test_grant_requires_synthetic_local_unqueued_proof_and_unknown_ledger(self):
        experiment = self.enabled()
        self.ledger.claim(self.key, 'SENT_UNVERIFIED')
        for proof in (replace(self.proof, reason='authorization_revoked'),
                      replace(self.proof, javascript_queued=True), replace(self.proof, local_builder=False),
                      replace(self.proof, side_effect_started=True), replace(self.proof, reservation_id='foreign')):
            with self.subTest(proof=proof):
                self.assertFalse(experiment.record_fixture_not_sent(proof))
                self.assertEqual(self.status(), (('SENT_UNVERIFIED',), None))
        self.assertTrue(experiment.record_fixture_not_sent(self.proof))
        self.assertEqual(self.status(), (('CANCELLED',), ('AVAILABLE',)))
        self.assertFalse(experiment.record_fixture_not_sent(self.proof))
        with closing(sqlite3.connect(self.path)) as db:
            record = db.execute('SELECT * FROM douyin_retry_experimental_v1').fetchone()
        self.assertNotIn('test-reservation', str(record))
        self.assertNotIn('private test source', str(record))

    def test_transaction_rolls_back_if_proof_insert_fails(self):
        experiment = self.enabled()
        self.ledger.claim(self.key, 'SENT_UNVERIFIED')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_retry BEFORE INSERT ON douyin_retry_experimental_v1 BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            experiment.record_fixture_not_sent(self.proof)
        self.assertEqual(self.status(), (('SENT_UNVERIFIED',), None))

    def test_proof_expiring_before_commit_cannot_cancel_ledger(self):
        verifier = Mock(side_effect=[True, False])
        experiment = self.enabled(proof=verifier)
        self.ledger.claim(self.key, 'SENT_UNVERIFIED')
        self.assertFalse(experiment.record_fixture_not_sent(self.proof))
        self.assertEqual(self.status(), (('SENT_UNVERIFIED',), None))

    def test_fresh_proof_claim_is_atomic_and_once_across_connections(self):
        experiment = self.enabled()
        self.ledger.claim(self.key, 'SENT_UNVERIFIED')
        self.assertTrue(experiment.record_fixture_not_sent(self.proof))
        def claim(_):
            return self.enabled(_Ledger(self.path)).claim_fixture_pending(self.snapshot)
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(claim, range(12))), 1)
        self.assertEqual(self.status(), (('GENERATING',), ('CONSUMED',)))
        self.assertFalse(experiment.claim_fixture_pending(self.snapshot))

    def test_unknown_legacy_and_invalid_targets_never_claim(self):
        experiment = self.enabled()
        for state in ('SENT_UNVERIFIED', 'CANCELLED'):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('INSERT OR REPLACE INTO reception_messages VALUES (?,?,?)', (self.key, state, 100.))
            self.assertFalse(experiment.claim_fixture_pending(self.snapshot))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET status='SENT_UNVERIFIED'")
        self.assertTrue(experiment.record_fixture_not_sent(self.proof))
        for changes in ({'manual': True}, {'draft_text': 'manual'}, {'identity_verified': False},
                        {'target_proof': False}, {'pending_reply_authorized': False},
                        {'observed_at': 1.}, {'shop_id': 'other-shop'}, {'operator_id': 'other-operator'},
                        {'baseline_complete': False}, {'sender_is_automated': True}, {'suppress_auto_reply': True}):
            with self.subTest(changes=changes):
                self.assertFalse(experiment.claim_fixture_pending(replace(self.snapshot, **changes)))
                self.assertEqual(self.status(), (('CANCELLED',), ('AVAILABLE',)))

    def test_operator_binding_and_late_revocation_do_not_consume_permit(self):
        experiment = self.enabled(pending=lambda _: True)
        self.ledger.claim(self.key, 'SENT_UNVERIFIED')
        self.assertTrue(experiment.record_fixture_not_sent(self.proof))
        self.assertFalse(experiment.claim_fixture_pending(replace(self.snapshot, operator_id='other-operator')))
        expiring = self.enabled(pending=Mock(side_effect=[True, False]))
        self.assertFalse(expiring.claim_fixture_pending(self.snapshot))
        self.assertEqual(self.status(), (('CANCELLED',), ('AVAILABLE',)))

    def test_claim_transaction_rolls_back_when_consumption_fails(self):
        experiment = self.enabled()
        self.ledger.claim(self.key, 'SENT_UNVERIFIED')
        self.assertTrue(experiment.record_fixture_not_sent(self.proof))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_consume BEFORE UPDATE ON douyin_retry_experimental_v1 BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            experiment.claim_fixture_pending(self.snapshot)
        self.assertEqual(self.status(), (('CANCELLED',), ('AVAILABLE',)))

    def test_consumed_permit_never_reclaimed_by_prototype_after_crash_recovery(self):
        experiment = self.enabled()
        self.ledger.claim(self.key, 'SENT_UNVERIFIED')
        self.assertTrue(experiment.record_fixture_not_sent(self.proof))
        self.assertTrue(experiment.claim_fixture_pending(self.snapshot))
        for crash_state in ('GENERATING', 'PREPARED'):
            with self.subTest(crash_state=crash_state):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute('UPDATE reception_messages SET status=? WHERE message_key=?', (crash_state, self.key))
                _Ledger(self.path).recover_in_flight()
                restored = self.enabled(_Ledger(self.path))
                self.assertFalse(restored.claim_fixture_pending(self.snapshot))
                self.assertEqual(self.status(), (('DRAFT_REVIEW',), ('CONSUMED',)))

    def test_current_production_entry_can_still_bypass_prototype_after_crash(self):
        # Demonstrates why this isolated class MUST NOT be wired into the app:
        # existing claim_pending does not inspect its CONSUMED marker.
        experiment = self.enabled()
        self.ledger.claim(self.key, 'SENT_UNVERIFIED')
        self.assertTrue(experiment.record_fixture_not_sent(self.proof))
        self.assertTrue(experiment.claim_fixture_pending(self.snapshot))
        restored = _Ledger(self.path)
        restored.recover_in_flight()
        self.assertTrue(restored.claim_pending(self.key))
        self.assertEqual(self.status(), (('GENERATING',), ('CONSUMED',)))


if __name__ == '__main__': unittest.main()


def setUpModule():
    # 合成状态机套件与真实凭据/网络/真实 config 解耦：会员配额与营业时间门禁
    # 一律放行（先例：test_native_auto_reply 2026-11-09，网络故障下 fail-closed
    # 门禁把 prepare 全部 CANCELLED 成 quota_exhausted，与被测行为无关）。
    from unittest.mock import patch
    from core.reception_auto_reply import ReceptionAutoReply

    def _allow(*_args, **_kwargs):
        return None

    for _gate in ("_quota_block_reason", "_business_hours_block_reason"):
        _p = patch.object(ReceptionAutoReply, _gate, staticmethod(_allow))
        _p.start()
        unittest.addModuleCleanup(_p.stop)
