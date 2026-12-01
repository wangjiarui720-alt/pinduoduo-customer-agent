"""Owned pre-send origins: temporary ledgers, no platform or business data."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

from core.reception_auto_reply import _Ledger, ReceptionAutoReply, ReceptionSnapshot


class UnsentOriginTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "ledger.db"
        self.first = _Ledger(self.path)
        self.key = "a" * 64
        self.owner = "b" * 32

    def old_row(self, status):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM reception_messages")
            db.execute("DELETE FROM reception_unsent_origin_v1")
            db.execute("INSERT INTO reception_messages VALUES (?,?,?)", (self.key, status, 1.0))

    def test_ownerless_legacy_states_are_not_recovered_or_reclaimed(self):
        for status in ("PREPARED", "GENERATING", "DRAFT_REVIEW", "ERROR", "SKIPPED", "CANCELLED", "SENT_UNVERIFIED"):
            with self.subTest(status=status):
                self.old_row(status)
                self.first.recover_in_flight()
                self.assertEqual(self.first.status(self.key), status)
                self.assertFalse(self.first.claim_owned(self.key, self.owner, pending=True, cancelled_target=True))
                self.assertFalse(self.first.claim_pending(self.key))
                self.assertFalse(self.first.reclaim_generation(self.key))
                self.assertFalse(self.first.reclaim_cancelled_target(self.key))
                self.first.update(self.key, "BASELINE")
                self.first.update(self.key, "GENERATING")
                self.assertEqual(self.first.status(self.key), status)

    def test_pre_send_terminal_and_marker_are_atomic(self):
        self.assertTrue(self.first.claim_owned(self.key, self.owner))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail_origin BEFORE INSERT ON reception_unsent_origin_v1 BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.first.transition_owned(self.key, self.owner, "DRAFT_REVIEW", expected=("GENERATING",), release=True)
        self.assertEqual(self.first.status(self.key), "GENERATING")
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("SELECT owner FROM reception_message_owners_v1").fetchone(), (self.owner,))
            self.assertEqual(db.execute("SELECT count(*) FROM reception_unsent_origin_v1").fetchone()[0], 0)
            db.execute("DROP TRIGGER fail_origin")
        self.assertTrue(self.first.transition_owned(self.key, self.owner, "DRAFT_REVIEW", expected=("GENERATING",), release=True))
        self.assertTrue(self.first.claim_pending(self.key))
        self.assertFalse(self.first.claim_pending(self.key))

    def test_owned_recovery_fences_old_worker_and_preserves_legacy_row(self):
        self.assertTrue(self.first.claim_owned(self.key, self.owner))
        other = "c" * 64
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_messages VALUES (?,?,?)", (other, "PREPARED", 1.0))
        self.first.recover_in_flight()
        self.assertEqual(self.first.status(self.key), "DRAFT_REVIEW")
        self.assertEqual(self.first.status(other), "PREPARED")
        self.assertFalse(self.first.transition_owned(self.key, self.owner, "PREPARED", expected=("GENERATING",)))
        second = _Ledger(self.path)
        self.assertTrue(second.claim_owned(self.key, "d" * 32, pending=True))
        self.assertFalse(second.claim_owned(other, "e" * 32, pending=True))

    def test_corrupt_owner_cannot_create_recovery_provenance(self):
        for corrupt in ("", "x" * 32, "A" * 32, "a" * 31):
            with self.subTest(corrupt=corrupt):
                self.old_row("PREPARED")
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("DELETE FROM reception_message_owners_v1")
                    db.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)", (self.key, corrupt))
                self.first.recover_in_flight()
                self.assertEqual(self.first.status(self.key), "PREPARED")
                self.assertFalse(self.first.claim_owned(self.key, self.owner, pending=True))
                with closing(sqlite3.connect(self.path)) as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM reception_unsent_origin_v1 WHERE message_key=?", (self.key,)).fetchone())

    def test_concurrent_claim_consumes_origin_once(self):
        self.assertTrue(self.first.claim_owned(self.key, self.owner))
        self.assertTrue(self.first.transition_owned(self.key, self.owner, "ERROR", expected=("GENERATING",), release=True))
        second = _Ledger(self.path)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda p: p[0].claim_owned(self.key, p[1], pending=True),
                                    ((self.first, "c" * 32), (second, "d" * 32))))
        self.assertEqual(sorted(results), [False, True])

    def test_uncertain_reservation_never_gets_unsent_origin(self):
        self.assertTrue(self.first.claim_owned(self.key, self.owner))
        self.assertTrue(self.first.transition_owned(self.key, self.owner, "PREPARED", expected=("GENERATING",)))
        token = "c" * 32
        self.assertEqual(self.first.reserve_owned_store(self.key, self.owner, token, "douyin", "shop"), "RESERVED")
        self.assertTrue(self.first.complete_owned_store(self.key, self.owner, token, "douyin", "shop", "SENT_UNVERIFIED"))
        self.first.recover_in_flight()
        self.assertFalse(self.first.claim_owned(self.key, "d" * 32, pending=True))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM reception_unsent_origin_v1 WHERE message_key=?", (self.key,)).fetchone())

    def test_only_matching_provenance_is_accepted(self):
        self.old_row("CANCELLED")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_unsent_origin_v1 VALUES (?,?,?)", (self.key, "DRAFT_REVIEW", "OWNED_PRE_SEND"))
        self.assertFalse(self.first.claim_owned(self.key, self.owner, cancelled_target=True))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_unsent_origin_v1 SET status='CANCELLED',origin='UNKNOWN'")
        self.assertFalse(self.first.claim_owned(self.key, self.owner, cancelled_target=True))

    def test_invalid_origin_status_combination_cannot_reclaim(self):
        for status, origin in (("ERROR", "OWNED_NOT_SENT"), ("CANCELLED", "OWNED_RECOVERY"),
                               ("PREPARED", "OWNED_PRE_SEND")):
            with self.subTest(status=status, origin=origin):
                self.old_row(status)
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("INSERT INTO reception_unsent_origin_v1 VALUES (?,?,?)", (self.key, status, origin))
                self.assertFalse(self.first.claim_owned(self.key, self.owner, pending=True, cancelled_target=True))
                self.assertFalse(self.first.claim_pending(self.key))

    def test_owned_pre_send_cancelled_revives_only_when_buyer_still_unreplied(self):
        """OWNED_PRE_SEND（发送前取消、从未发出）在买家仍待回复时可复活重试，
        否则保持关闭防重复打扰。"""
        self.old_row("CANCELLED")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_unsent_origin_v1 VALUES (?,?,?)",
                       (self.key, "CANCELLED", "OWNED_PRE_SEND"))
        self.assertTrue(self.first.claim_owned(self.key, "c" * 32, pending=True,
                                               retry_verified_not_sent=True))
        self.assertEqual(self.first.status(self.key), "GENERATING")
        # 无 retry_verified_not_sent 时不复活
        self.old_row("CANCELLED")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_unsent_origin_v1 VALUES (?,?,?)",
                       (self.key, "CANCELLED", "OWNED_PRE_SEND"))
        self.assertFalse(self.first.claim_owned(self.key, "d" * 32, pending=True))

    def test_consumed_local_budget_blocks_origin_and_generic_updates(self):
        self.assertTrue(self.first.claim_owned(self.key, self.owner))
        self.assertTrue(self.first.cleanup_owned_before_send(self.key, self.owner, expected=("GENERATING",), pending_retry=True))
        self.assertTrue(self.first.claim_owned(self.key, "c" * 32, pending=True))
        self.assertTrue(self.first.transition_owned(self.key, "c" * 32, "ERROR", expected=("GENERATING",), release=True))
        self.first.update(self.key, "BASELINE")
        self.assertEqual(self.first.status(self.key), "ERROR")
        self.assertFalse(self.first.claim_pending(self.key))
        self.assertFalse(self.first.claim_owned(self.key, "d" * 32, pending=True))
        self.assertFalse(self.first.reclaim_generation(self.key))

    def test_generic_updates_cannot_make_old_row_claimable(self):
        for old in ("PREPARED", "DRAFT_REVIEW", "ERROR", "SKIPPED", "CANCELLED"):
            with self.subTest(status=old):
                self.old_row(old)
                for desired in ("BASELINE", "GENERATING"):
                    self.first.update(self.key, desired)
                    self.assertEqual(self.first.status(self.key), old)
                self.assertFalse(self.first.claim_owned(self.key, self.owner, pending=True, cancelled_target=True))

    def test_generic_updates_do_not_reactivate_old_origin(self):
        self.assertTrue(self.first.claim_owned(self.key, self.owner))
        self.assertTrue(self.first.transition_owned(self.key, self.owner, "DRAFT_REVIEW", expected=("GENERATING",), release=True))
        self.first.update(self.key, "ERROR")
        self.first.update(self.key, "DRAFT_REVIEW")
        self.assertFalse(self.first.claim_owned(self.key, "c" * 32, pending=True))
        self.assertFalse(self.first.claim_pending(self.key))


class PddUnsentOriginIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_not_sent_with_missing_or_wrong_reservation_keeps_unknown(self):
        from core.reception_auto_reply import SendAdapterResult
        for status, token in (("NOT_SENT", ""), ("NOT_SENT", "wrong-reservation"),
                              ("CANCELLED", ""), ("CANCELLED", "wrong-reservation")):
            with self.subTest(status=status, token=token), tempfile.TemporaryDirectory() as folder:
                engine = AsyncMock(return_value={"text": "reply", "may_auto_send": True, "reason": "ready"})
                flow = ReceptionAutoReply(ledger_path=Path(folder) / "ledger.db", reply_engine=engine, clock=lambda: 1000.0)
                snapshot = ReceptionSnapshot(platform="pinduoduo", session_id="s", shop_id="shop", operator_id="op",
                    customer_uid="buyer", conversation_id="conv", message_id="msg", source_text="question",
                    page_epoch="page", observed_at=1000.0, identity_verified=True, direction="incoming", is_latest=True,
                    is_unreplied=True, page_ready=True, observation_complete=True, route_mode="target", target_proof=True,
                    baseline_message_ids=())
                flow.set_enabled("s", True)
                self.assertIsNone(flow.observe(replace(snapshot, message_id="", source_text="")))
                prepared = await flow.prepare(flow.observe(snapshot))
                reservation = flow.reserve_send(prepared, snapshot)
                outcome = flow.complete_send(reservation, SendAdapterResult(status=status, reservation_id=token, side_effect_started=False))
                self.assertEqual(outcome.status, "SENT_UNVERIFIED")
                self.assertEqual(flow.status_for(snapshot), "SENT_UNVERIFIED")
                self.assertTrue(flow.store_guarded("pinduoduo", "shop"))
                self.assertIsNone(flow.observe(snapshot))

    async def test_pdd_failed_pre_send_db_write_requires_fresh_reenable_and_proof(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = AsyncMock(return_value={"text": "reply", "may_auto_send": True, "reason": "ready"})
            flow = ReceptionAutoReply(ledger_path=Path(folder) / "ledger.db", reply_engine=engine, clock=lambda: 1000.0)
            snapshot = ReceptionSnapshot(platform="pinduoduo", session_id="s", shop_id="shop", operator_id="op",
                customer_uid="buyer", conversation_id="conv", message_id="msg", source_text="question",
                page_epoch="page", observed_at=1000.0, identity_verified=True, direction="incoming", is_latest=True,
                is_unreplied=True, page_ready=True, observation_complete=True, route_mode="target", target_proof=True,
                baseline_message_ids=())
            flow.set_enabled("s", True)
            self.assertIsNone(flow.observe(replace(snapshot, message_id="", source_text="")))
            job = flow.observe(snapshot)
            prepared = await flow.prepare(job)
            with patch.object(flow._ledger, "reserve_owned_store", side_effect=sqlite3.OperationalError("synthetic")):
                self.assertEqual(flow.reserve_send(prepared, snapshot).status, "CANCELLED")
            self.assertEqual(flow.status_for(snapshot), "CANCELLED")
            flow.pause("s")
            self.assertIsNone(flow.observe(snapshot))
            flow.set_enabled("s", True)
            self.assertIsNone(flow.observe(replace(snapshot, message_id="", source_text="")))
            self.assertIsNone(flow.observe(replace(snapshot, target_proof=False)))
            self.assertIsNone(flow.observe(replace(snapshot, message_id="", source_text="")))
            self.assertIsNotNone(flow.observe(snapshot), str(flow.last_outcomes.get("s")))


if __name__ == "__main__":
    unittest.main()
