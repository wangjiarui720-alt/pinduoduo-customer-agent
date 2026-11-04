"""Synthetic temporary SQLite only. No actual app DB, Qt app or network."""
from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock

from sqlalchemy import create_engine, event as sql_event, insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from core.message_source import MessageEvent, WebSocketSource
from core.reception_pdd_claim import (PddInboxClaimGate, PddInboxPermit, canonical_pdd_event,
    QUEUED, BASELINE, GENERATING, DRAFT, CANCELLED, RESERVED)
from core.reception_pdd_pending import PddPendingReference
from core.reception_pdd_pending_tail import FreshPddPendingProof
from database.models import MessageInbox


def message(message_id="100", **changes):
    return replace(MessageEvent("websocket", "shop", "buyer", "", message_id,
                                "synthetic private content", None, "buyer"), **changes)


class ClaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "synthetic.sqlite"
        self.engine = create_engine("sqlite:///" + self.path.as_posix(),
            connect_args={"check_same_thread": False, "timeout": 5})
        # Fixture schema only; the production gate has no create/migrate code.
        MessageInbox.__table__.create(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.owner, self.context, self.current, self.now = object(), object(), True, 5.
        self.allowed_proof = None
        self.gate = self.make_gate()
    def make_gate(self, **changes):
        fields = dict(owner=self.owner, generation=7, is_current=lambda: self.current,
                      fresh_proof_check=lambda proof: proof is self.allowed_proof, clock=lambda: self.now)
        fields.update(changes)
        return PddInboxClaimGate(self.sessions, **fields)
    def tearDown(self):
        self.gate.dispose()
        self.engine.dispose()
        self.tmp.cleanup()
    def scope(self, **changes):
        fields = dict(context=self.context, owner=self.owner, generation=7)
        fields.update(changes)
        return fields
    def claim(self, item=None, **changes):
        fields = dict(text_verified=True, **self.scope())
        fields.update(changes)
        return self.gate.insert_first(item or message(), **fields)
    def row(self, message_id="100"):
        with self.sessions() as session:
            row = session.execute(select(MessageInbox.__table__).where(
                MessageInbox.platform_message_id == message_id)).mappings().one_or_none()
            return dict(row) if row is not None else None
    def proof(self, item=None):
        item = item or message()
        reference = PddPendingReference(item.shop_id, "operator", "login", item.buyer_id,
            item.message_id, item.content, 123, 7, 3.)
        self.allowed_proof = FreshPddPendingProof(reference, 2., 4., 9, 2, 14.)
        return self.allowed_proof
    def test_constructor_is_inert_and_original_canonical_route_definition_is_reused(self):
        sessions = Mock(side_effect=AssertionError("must not open"))
        gate = PddInboxClaimGate(sessions, owner=object(), generation=1, is_current=lambda: True)
        sessions.assert_not_called()
        gate.dispose()
        canonical = canonical_pdd_event(message())
        self.assertEqual(canonical.conversation_id, WebSocketSource().to_event(shop_id="shop", buyer_id="buyer").conversation_id)
        self.assertEqual(canonical_pdd_event(message(conversation_id="explicit-server-route")).conversation_id, "explicit-server-route")
        self.assertIsNone(canonical_pdd_event({"message_id": "100"}))
    def test_new_insert_winner_has_private_permit_without_fake_reply_id(self):
        permit = self.claim()
        self.assertIsNotNone(permit)
        self.assertEqual(self.gate.stage(permit), QUEUED)
        self.assertEqual(self.row()["conversation_id"], "shop:buyer")
        self.assertIsNone(self.row()["reply_message_id"])
        self.assertNotIn("synthetic private", repr(permit))
        self.assertIsNone(self.claim())
    def test_two_independent_connections_race_on_same_id_only_one_wins(self):
        barrier = threading.Barrier(2)
        gates = [self.make_gate(), self.make_gate()]
        def run(gate):
            barrier.wait(timeout=3)
            return gate.insert_first(message(), text_verified=True, **self.scope())
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run, gate) for gate in gates]
            permits = [future.result(timeout=8) for future in futures]
        self.assertEqual(sum(permit is not None for permit in permits), 1)
        with self.sessions() as session:
            self.assertEqual(len(session.execute(select(MessageInbox.id)).all()), 1)
        for gate in gates: gate.dispose()
    def test_all_existing_ordinary_draft_unknown_and_sent_rows_are_unchanged(self):
        for index, (status, reply) in enumerate((('RECEIVED', None), ('RECEIVED', DRAFT),
                ('FAILED', RESERVED), ('REPLIED', 'VERIFIED'), ('RECEIVED', 'NOT_SENT'))):
            item = message(str(index + 1))
            with self.engine.begin() as connection:
                connection.execute(insert(MessageInbox).values(channel="pinduoduo", shop_id="shop", buyer_id="buyer",
                    conversation_id="shop:buyer", platform_message_id=item.message_id,
                    message_content=item.content, source="websocket", status=status, reply_status=reply,
                    last_error="old held marker", retry_count=0))
            before = self.row(item.message_id)
            self.assertIsNone(self.claim(item, baseline=True))
            self.assertEqual(self.row(item.message_id), before)
            self.assertIsNone(self.gate.promote_baseline(item, self.proof(item), **self.scope()))
            self.assertEqual(self.row(item.message_id), before)
    def test_baseline_only_new_trusted_text_and_never_a_queued_or_generated_downgrade(self):
        self.assertIsNone(self.claim(text_verified=False, baseline=True))
        self.assertIsNone(self.claim(text_verified="true", baseline=True))
        self.assertIsNone(self.row())
        baseline = self.claim(baseline=True)
        self.assertEqual(self.gate.stage(baseline), BASELINE)
        self.assertFalse(self.gate.begin_generating([baseline], **self.scope()))
        self.assertIsNone(self.claim(baseline=True))
        queued = self.claim(message("101"))
        self.assertIsNone(self.claim(message("101"), baseline=True))
        self.assertTrue(self.gate.begin_generating([queued], **self.scope()))
        self.assertIsNone(self.claim(message("101"), baseline=True))
        self.assertEqual(self.row("101")["reply_status"], GENERATING)
    def test_fresh_proof_promotes_only_explicit_new_baseline_and_invalidates_old_permit(self):
        old = self.claim(baseline=True)
        self.assertIsNone(self.gate.promote_baseline(message(), {"tail_verified": True}, **self.scope()))
        proof = self.proof()
        new = self.gate.promote_baseline(message(source="official_pending"), proof, **self.scope())
        self.assertIsNotNone(new)
        self.assertEqual(self.gate.stage(new), GENERATING)
        self.assertIsNone(self.gate.stage(old))
        self.assertIsNone(self.gate.promote_baseline(message(), proof, **self.scope()))
        self.assertTrue(self.gate.reserve_send([new], **self.scope()))
    def test_expired_or_foreign_target_proof_leaves_baseline_untouched(self):
        self.claim(baseline=True)
        before = self.row()
        proof = self.proof()
        self.now = 14.
        self.assertIsNone(self.gate.promote_baseline(message(), proof, **self.scope()))
        self.assertEqual(self.row(), before)
        self.now = 5.
        wrong = self.proof(message("101"))
        self.assertIsNone(self.gate.promote_baseline(message(), wrong, **self.scope()))
        self.assertEqual(self.row(), before)
    def test_fresh_validator_revocation_before_commit_rolls_back_baseline(self):
        self.claim(baseline=True)
        before, proof = self.row(), self.proof()
        calls = []
        def validator(candidate):
            calls.append(1)
            if len(calls) == 2:
                self.current = False
            return candidate is proof
        gate = self.make_gate(fresh_proof_check=validator)
        self.assertIsNone(gate.promote_baseline(message(), proof, **self.scope()))
        self.assertEqual(self.row(), before)
        gate.dispose()
    def test_typed_proof_numeric_booleans_cannot_claim_baseline(self):
        self.claim(baseline=True)
        before, proof = self.row(), self.proof()
        for changes in ({"started_at": True}, {"receipt_watermark": True}, {"history_message_count": True}):
            self.allowed_proof = replace(proof, **changes)
            self.assertIsNone(self.gate.promote_baseline(message(), self.allowed_proof, **self.scope()))
            self.assertEqual(self.row(), before)
    def test_fresh_validator_postcommit_revocation_returns_no_reusable_permission(self):
        self.claim(baseline=True)
        proof = self.proof()
        calls = []
        def validator(candidate):
            calls.append(1)
            if len(calls) == 3:
                self.current = False
            return candidate is proof
        gate = self.make_gate(fresh_proof_check=validator)
        self.assertIsNone(gate.promote_baseline(message(), proof, **self.scope()))
        self.assertEqual(self.row()["reply_status"], GENERATING)
        self.current = True
        self.assertIsNone(self.claim())
        self.assertIsNone(gate.promote_baseline(message(), proof, **self.scope()))
        gate.dispose()
    def test_foreign_gate_forged_copied_context_owner_generation_or_pause_rejected(self):
        permit = self.claim()
        other = self.make_gate()
        self.assertFalse(other.begin_generating([permit], **self.scope()))
        for foreign in (copy.copy(permit), PddInboxPermit(self.gate._identity, object())):
            self.assertFalse(self.gate.begin_generating([foreign], **self.scope()))
        for changes in ({"owner": object()}, {"generation": 8}, {"generation": True}, {"context": object()}):
            self.assertFalse(self.gate.begin_generating([permit], **self.scope(**changes)))
        self.current = False
        self.assertFalse(self.gate.begin_generating([permit], **self.scope()))
        self.assertEqual(self.row()["reply_status"], QUEUED)
        other.dispose()
    def test_database_row_change_rejects_stale_permit(self):
        permit = self.claim()
        with self.engine.begin() as connection:
            connection.execute(update(MessageInbox).values(message_content="manual changed"))
        self.assertFalse(self.gate.begin_generating([permit], **self.scope()))
        self.assertEqual(self.row()["message_content"], "manual changed")
        self.assertEqual(self.row()["reply_status"], QUEUED)
    def test_second_cohort_failure_rolls_back_first_update(self):
        permits = [self.claim(message(str(i))) for i in (100, 101)]
        with self.engine.begin() as connection:
            connection.execute(update(MessageInbox).where(MessageInbox.platform_message_id == "101").values(status="REPLIED"))
        self.assertFalse(self.gate.begin_generating(permits, **self.scope()))
        self.assertEqual(self.row("100")["reply_status"], QUEUED)
        self.assertEqual(self.row("100")["status"], "RECEIVED")
        self.assertEqual(self.row("101")["status"], "REPLIED")
    def test_source_revoked_after_sql_before_commit_rolls_back_whole_batch(self):
        permits = [self.claim(message(str(i))) for i in (100, 101)]
        def pause(_conn, _cursor, statement, _params, _context, _many):
            if statement.lstrip().upper().startswith("UPDATE"):
                self.current = False
        sql_event.listen(self.engine, "after_cursor_execute", pause)
        try:
            self.assertFalse(self.gate.begin_generating(permits, **self.scope()))
        finally:
            sql_event.remove(self.engine, "after_cursor_execute", pause)
        for key in ("100", "101"):
            self.assertEqual(self.row(key)["reply_status"], QUEUED)
    def test_commit_then_revocation_returns_no_permit_and_does_not_reopen_row(self):
        outer = self
        class PauseAfterCommit(Session):
            def commit(self):
                super().commit()
                outer.current = False
        factory = sessionmaker(bind=self.engine, class_=PauseAfterCommit)
        gate = PddInboxClaimGate(factory, owner=self.owner, generation=7, is_current=lambda: self.current)
        self.assertIsNone(gate.insert_first(message(), text_verified=True, **self.scope()))
        self.assertEqual(self.row()["reply_status"], QUEUED)
        self.current = True
        self.assertIsNone(self.claim())
        gate.dispose()
    def test_original_debounce_cohort_handoff_preserves_single_context_ownership(self):
        contexts = [object(), object()]
        permits = [self.claim(message(str(i + 100)), context=ctx) for i, ctx in enumerate(contexts)]
        merged = object()
        self.assertTrue(self.gate.rebind_cohort(permits, contexts=contexts, **self.scope(context=merged)))
        self.assertFalse(self.gate.begin_generating(permits, **self.scope(context=contexts[0])))
        self.assertTrue(self.gate.begin_generating(permits, **self.scope(context=merged)))
        self.assertFalse(self.gate.rebind_cohort(permits, contexts=[merged, merged], **self.scope()))
    def test_reentrant_handoff_cannot_overwrite_an_already_successful_inner_context(self):
        permit = self.claim()
        inner, outer, calls, nested = object(), object(), [], []
        def current():
            calls.append(1)
            if len(calls) == 2:
                nested.append(self.gate.rebind_cohort([permit], contexts=[self.context], **self.scope(context=inner)))
            return True
        self.gate._current = current
        self.assertFalse(self.gate.rebind_cohort([permit], contexts=[self.context], **self.scope(context=outer)))
        self.assertEqual(nested, [True])
        self.assertEqual(len(calls), 4)
        self.assertTrue(self.gate.begin_generating([permit], **self.scope(context=inner)))
        self.assertFalse(self.gate.reserve_send([permit], **self.scope(context=outer)))
    def test_single_direction_hold_cancel_and_send_reservation_never_reopen(self):
        held = self.claim(message("100"))
        self.assertTrue(self.gate.begin_generating([held], **self.scope()))
        self.assertTrue(self.gate.hold([held], **self.scope()))
        self.assertFalse(self.gate.begin_generating([held], **self.scope()))
        self.assertFalse(self.gate.reserve_send([held], **self.scope()))
        cancelled = self.claim(message("101"))
        self.assertTrue(self.gate.cancel([cancelled], **self.scope()))
        self.assertFalse(self.gate.begin_generating([cancelled], **self.scope()))
        sent = self.claim(message("102"))
        self.assertFalse(self.gate.reserve_send([sent], **self.scope()))
        self.assertTrue(self.gate.begin_generating([sent], **self.scope()))
        self.assertTrue(self.gate.reserve_send([sent], **self.scope()))
        self.assertEqual(self.row("102")["reply_status"], RESERVED)
        self.assertIsNone(self.row("102")["reply_message_id"])
        self.assertFalse(self.gate.reserve_send([sent], **self.scope()))
        self.assertTrue(self.gate.finish_send([sent], outcome="VERIFIED", reply_message_id="official-outbound", **self.scope()))
        self.assertEqual(self.row("102")["reply_message_id"], "official-outbound")
        self.assertFalse(self.gate.begin_generating([sent], **self.scope()))
    def test_terminal_unknown_cannot_later_claim_sent_or_retry(self):
        permit = self.claim()
        self.assertTrue(self.gate.begin_generating([permit], **self.scope()))
        self.assertTrue(self.gate.reserve_send([permit], **self.scope()))
        self.assertTrue(self.gate.finish_send([permit], outcome=RESERVED, **self.scope()))
        self.assertEqual(self.row()["status"], "FAILED")
        self.assertFalse(self.gate.finish_send([permit], outcome="SENT", reply_message_id="late-outbound", **self.scope()))
        self.assertIsNone(self.claim())
    def test_nontext_foreign_routes_and_duplicate_cohort_cannot_generate(self):
        nontext = self.claim(text_verified=False)
        self.assertFalse(self.gate.begin_generating([nontext], **self.scope()))
        a = self.claim(message("101"))
        b = self.claim(message("102", buyer_id="other"))
        self.assertFalse(self.gate.begin_generating([a, b], **self.scope()))
        self.assertFalse(self.gate.begin_generating([a, a], **self.scope()))
        self.assertEqual(self.row("101")["reply_status"], QUEUED)


if __name__ == "__main__":
    unittest.main()
