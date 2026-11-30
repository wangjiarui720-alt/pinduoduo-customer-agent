"""Closed native conversations plus durable unsent evidence, synthetic SQLite only."""
import copy
from contextlib import closing
import hashlib
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock

from core.reception_auto_reply import _Ledger
from core.reception_douyin_attempts import DouyinAttemptStore
from core.reception_reply_obligation import OfficialPendingSignal
from tests import test_reception_dispatch_obligation as fixtures


class ClosedUnsentReviewTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.DispatchObligationTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.scope = self.f.scope
        self.path = Path(self.f._tmp.name) / "native.sqlite3"
        self.native = _Ledger(self.path)
        DouyinAttemptStore(self.path)
        self.conversation = "closed-conversation"
        self.source = "old-source"
        self.context = dict(platform="douyin", shop_id=self.scope.shop_id,
                            operator_id=self.scope.operator_id, customer_id="buyer-original",
                            conversation_id=self.conversation, source_message_id=self.source,
                            document_epoch="1700000000000", baseline_message_ids=[self.source],
                            candidate_sha256="a"*64, official_pending=True)
        identity = ("douyin", self.scope.shop_id, "buyer-original", self.conversation, self.source)
        self.dispatch = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        self.encoded = json.dumps(self.context, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_messages VALUES(?,?,?)", (self.dispatch, "CANCELLED", 12.0))
            db.execute("INSERT INTO reception_unsent_origin_v1 VALUES(?,?,?)", (self.dispatch, "CANCELLED", "OWNED_NOT_SENT"))
            db.execute("INSERT INTO douyin_attempt_evidence_v1(message_key,reservation_id,context_json,created_at,state)"
                       " VALUES(?,?,?,?,?)", (self.dispatch, "original-reservation", self.encoded, 11.0, "NOT_SENT"))

    def failed_review(self):
        key = self.f.ledger.upsert_signal(OfficialPendingSignal(
            "douyin", self.scope.shop_id, self.conversation, "session_unread", 10.0, self.source, "official_pending"))
        self.assertTrue(self.f.ledger.mark_attempt(key, result="sent_unverified", channel="store_dispatch",
                                                 now=11.0, message_key=self.source, dispatch_key=self.dispatch))
        record = self.f.ledger.get(key)
        self.assertTrue(self.f.ledger.resolve_confirmation(record, evidence="verified_not_sent", now=12.0))
        for offset in range(6):
            self.assertTrue(self.f.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                             detail="SKIPPED", now=15.0+offset, message_key=self.source))
        self.assertEqual(self.f.ledger.get(key).status, "needs_human")
        return key

    def bind(self, lookup):
        binder = getattr(self.f.flow, "bind_verified_unsent_source_lookup", None)
        if callable(binder):
            binder(lookup)
        else:
            self.f.flow._verified_unsent_source_lookup = lookup

    def test_closed_legacy_review_uses_native_proof_and_keeps_attempt_history(self):
        key = self.failed_review()
        self.bind(lambda *args: self.native.verified_not_sent_douyin_source(*args))
        before = self.f.ledger.recent_attempts(key)
        self.assertEqual(self.f.flow.reconcile_closed_douyin(
            self.scope, 1, [self.conversation], observed_before=30.0), 1)
        record = self.f.ledger.get(key)
        self.assertEqual((record.status, record.last_result), ("retired", "platform_conversation_closed"))
        self.assertEqual(self.f.ledger.recent_attempts(key), before)
        self.assertEqual(self.native.status(self.dispatch), "CANCELLED")

    def test_native_proof_requires_exact_scope_and_terminal_unsent_origin(self):
        lookup = self.native.verified_not_sent_douyin_source
        args = (self.scope.shop_id, self.scope.operator_id, self.conversation, self.source)
        self.assertTrue(lookup(*args))
        for index in range(4):
            changed = list(args)
            changed[index] = "another-binding"
            self.assertFalse(lookup(*changed))
        for variant in ("reserved", "sent", "missing_origin", "aged_unknown", "corrupt_context", "card_tail"):
            with self.subTest(variant=variant):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("UPDATE douyin_attempt_evidence_v1 SET state='NOT_SENT',context_json=?", (self.encoded,))
                    db.execute("UPDATE reception_unsent_origin_v1 SET origin='OWNED_NOT_SENT'")
                    db.execute("DELETE FROM reception_settlement_audit_v1")
                    if variant in ("reserved", "sent"):
                        db.execute("UPDATE douyin_attempt_evidence_v1 SET state=?", (variant.upper(),))
                    elif variant == "missing_origin":
                        db.execute("UPDATE reception_unsent_origin_v1 SET origin='UNVERIFIED'")
                    elif variant == "aged_unknown":
                        db.execute("INSERT INTO reception_settlement_audit_v1 VALUES(?,?,?,?)",
                                   (self.dispatch, 22.0, 180.0, "SENT_UNVERIFIED"))
                    elif variant == "corrupt_context":
                        db.execute("UPDATE douyin_attempt_evidence_v1 SET context_json=?", (json.dumps(self.context),))
                    elif variant == "card_tail":
                        changed = copy.deepcopy(self.context)
                        changed["card_tail"] = True
                        db.execute("UPDATE douyin_attempt_evidence_v1 SET context_json=?",
                                   (json.dumps(changed, sort_keys=True, ensure_ascii=False, separators=(",", ":")),))
                self.assertFalse(lookup(*args))

    def test_new_signal_during_unsent_lookup_preserves_the_new_source(self):
        key = self.failed_review()

        def changed(*_):
            self.f.ledger.upsert_signal(OfficialPendingSignal("douyin", self.scope.shop_id,
                self.conversation, "session_unread", 40.0, "new-source", "official_pending"))
            return True

        self.bind(changed)
        self.assertEqual(self.f.flow.reconcile_closed_douyin(
            self.scope, 1, [self.conversation], observed_before=30.0), 0)
        self.assertEqual(self.f.ledger.get(key).message_key, "new-source")
        self.assertEqual(self.f.ledger.get(key).status, "open")

    def test_reentrant_pause_during_unsent_lookup_preserves_review(self):
        key = self.failed_review()

        def pause(*_):
            self.f.flow.pause(self.scope, "EXPLICIT_PAUSE")
            return True

        self.bind(pause)
        self.assertEqual(self.f.flow.reconcile_closed_douyin(
            self.scope, 1, [self.conversation], observed_before=30.0), 0)
        self.assertEqual(self.f.ledger.get(key).status, "needs_human")

    def test_unknown_evidence_and_stale_generation_preserve_review(self):
        key = self.failed_review()
        for answer in (False, None, "verified_not_sent"):
            lookup = Mock(return_value=answer)
            self.bind(lookup)
            self.assertEqual(self.f.flow.reconcile_closed_douyin(
                self.scope, 2, [self.conversation], observed_before=30.0), 0)
            lookup.assert_not_called()
            self.assertEqual(self.f.flow.reconcile_closed_douyin(
                self.scope, 1, [self.conversation], observed_before=30.0), 0)
            self.assertEqual(self.f.ledger.get(key).status, "needs_human")


if __name__ == "__main__":
    unittest.main()
