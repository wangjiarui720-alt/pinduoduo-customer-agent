"""Later official messages remain independent of an isolated old send."""
import asyncio
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
import unittest
from unittest.mock import AsyncMock

from core.reception_auto_reply import ReceptionAutoReply, _message_key
from core.reception_ingress import OwnedIngressScope
from core.reception_reply_obligation import ReplyObligationLedger
from core.reception_store_dispatch import StoreCohort, StoreDispatchScheduler, StoreMessageRef, StorePendingCandidate
from tests import test_reception_douyin_attempts as attempts_fixture
from tests.test_reception_douyin_sdk_send import signoff_snapshot


class DouyinLaterSourceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = attempts_fixture.DouyinAttemptStoreTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        source = replace(self.fixture.snapshot, message_id="100", target_proof=True, pending_reply_authorized=True)
        self.raw = json.loads(json.dumps(signoff_snapshot()).replace("server-fixture-robot", "120")
                              .replace("server-fixture-1", "100"))
        self.old_key = _message_key(source)
        self.reservation = replace(self.fixture.reservation,
            job=replace(self.fixture.reservation.job, snapshot=source, message_key=self.old_key))
        with closing(sqlite3.connect(self.fixture.path)) as db, db:
            db.execute("UPDATE reception_messages SET message_key=?", (self.old_key,))
        self.fixture.store.capture(self.reservation, self.raw)
        self.assertEqual(self.fixture.ledger.settle_stale_unverified(1), 1)
        self.source = source

    def held(self, message_id, *, conversation=None):
        return self.fixture.ledger.buyer_delivery_held("douyin", self.source.shop_id, self.source.customer_uid,
            self.source.conversation_id if conversation is None else conversation, source_message_id=message_id)

    def test_only_a_source_after_the_entire_old_baseline_is_independent(self):
        for message in (None, "99", "100", "110", "120", "0121", "1e3", "later", "9" * 33):
            with self.subTest(message=message):
                self.assertTrue(self.held(message))
        self.assertFalse(self.held("121"))
        self.assertTrue(self.held("121", conversation="another-thread"))
        self.assertTrue(self.fixture.ledger.buyer_delivery_held("douyin", self.source.shop_id, "",
            self.source.conversation_id, source_message_id="121"))
        self.assertEqual(self.fixture.store.list_unresolved()[0].message_key, self.old_key)
        self.assertEqual(self.fixture.ledger.dispatch_evidence(self.old_key), "verified_not_sent")

    def reserve(self, source_id, *, bound_id=None):
        key = _message_key(replace(self.source, message_id=source_id))
        ledger = self.fixture.ledger
        owner = "a" * 32
        self.assertTrue(ledger.claim_owned(key, owner))
        self.assertTrue(ledger.transition_owned(key, owner, "PREPARED", expected=("GENERATING",)))
        return ledger.reserve_owned_store(key, owner, "reservation-" + source_id, "douyin", self.source.shop_id,
            buyer_id=self.source.customer_uid, conversation_id=self.source.conversation_id,
            source_message_id=source_id if bound_id is None else bound_id)

    def test_reservation_binds_the_later_source_to_its_exact_message_key(self):
        self.assertEqual(self.reserve("110", bound_id="121"), "BUYER_BLOCKED")
        self.assertEqual(self.reserve("121"), "RESERVED")
        self.assertEqual(self.fixture.ledger.status(self.old_key), "CANCELLED")
        self.assertEqual(self.fixture.ledger.dispatch_evidence(self.old_key), "verified_not_sent")
        self.assertEqual(len(self.fixture.store.list_unresolved()), 1)

    def test_unverified_source_values_cannot_authorize_a_reservation(self):
        self.assertEqual(self.reserve("110", bound_id=object()), "BUYER_BLOCKED")

    def test_a_current_store_guard_still_blocks_a_later_source(self):
        self.assertEqual(self.reserve("121"), "RESERVED")
        self.assertIn(self.reserve("122"), {"STORE_BLOCKED", "LEGACY_UNVERIFIED"})

    def test_every_old_attempt_must_precede_the_new_source(self):
        source = replace(self.source, message_id="140")
        key = _message_key(source)
        reservation = replace(self.reservation, reservation_id="other-old-reservation",
            job=replace(self.reservation.job, snapshot=source, message_key=key))
        raw = json.loads(json.dumps(self.raw).replace('"100"', '"140"').replace('"120"', '"200"'))
        with closing(sqlite3.connect(self.fixture.path)) as db, db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', 100.)", (key,))
        self.fixture.store.capture(reservation, raw)
        self.assertEqual(self.fixture.ledger.settle_stale_unverified(1), 1)
        self.assertTrue(self.held("150"))
        self.assertFalse(self.held("201"))
        self.assertEqual(len(self.fixture.store.list_unresolved()), 2)

    def test_observe_prepare_and_reserve_accept_the_independent_source(self):
        engine = AsyncMock(return_value={"text": "Synthetic answer", "jev_available": True,
                                       "may_auto_send": True, "reason": "ready"})
        flow = ReceptionAutoReply(ledger_path=self.fixture.path, reply_engine=engine, clock=lambda: 100.)
        flow.set_enabled(self.source.session_id, True)
        flow.observe(replace(self.source, message_id="119", target_proof=False, pending_reply_authorized=False))
        current = replace(self.source, message_id="121", source_text="A new independent question",
                          target_proof=False, pending_reply_authorized=False)
        job = flow.observe(current)
        self.assertIsNotNone(job)
        prepared = asyncio.run(flow.prepare(job))
        reservation = flow.reserve_send(prepared, current)
        self.assertEqual(reservation.job.message_key, _message_key(current))
        self.assertEqual(self.fixture.ledger.status(self.old_key), "CANCELLED")
        engine.assert_awaited_once()

    def test_official_pending_is_queued_without_clearing_old_receipt(self):
        scope = OwnedIngressScope(session_id="00000000-0000-0000-0000-000000000001", shop_id=self.source.shop_id,
            operator_id=self.source.operator_id, document_epoch=self.source.page_epoch, connection_epoch="connection-1",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace", session_exists=True,
            identity_verified=True, owned_page=True)
        ledger = ReplyObligationLedger(self.fixture.path.parent / "obligations.sqlite3")
        dispatch = StoreDispatchScheduler(clock=lambda: 100., obligation_ledger=ledger)
        dispatch.bind_buyer_delivery_hold_lookup(self.fixture.ledger.buyer_delivery_held)
        self.assertEqual(dispatch.arm(scope, 1).status, "BASELINE_PENDING")
        original = StoreMessageRef(self.source.customer_uid, self.source.conversation_id, "100")
        self.assertEqual(dispatch.install_baseline(StoreCohort(scope, 1, 100., (original,),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True)).status, "READY")
        candidate = StorePendingCandidate(scope, 1, replace(original, message_id="121"), 100.,
            source="verified_official_pending_snapshot", account_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True,
            latest_incoming_verified=True, pending_reply_verified=True, observation_complete=True)
        self.assertEqual(dispatch.observe_pending(candidate).status, "QUEUED")
        self.assertEqual(dispatch.next_target(scope, 1).event.message.message_id, "121")
        self.assertTrue(self.held("100"))
        self.assertEqual(self.fixture.ledger.dispatch_evidence(self.old_key), "verified_not_sent")


if __name__ == "__main__":
    unittest.main()
