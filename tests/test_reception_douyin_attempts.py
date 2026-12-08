import json
import sqlite3
import tempfile
import time
import unittest
from dataclasses import replace
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QObject

from core.reception_auto_reply import (AutoReplyJob, ReceptionAutoReply, ReceptionSnapshot, SendReservation,
                                       _Ledger, _message_key, _store_key)
from core.reception_douyin_attempts import DouyinAttemptStore
from tests.test_reception_douyin_sdk_send import PROFILE, signoff_snapshot, synthetic_snapshot


class DouyinAttemptStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'ledger.sqlite3'
        self.ledger = _Ledger(self.path)
        self.raw = synthetic_snapshot()
        i, m = self.raw['identity'], self.raw['latest_inbound']
        self.snapshot = ReceptionSnapshot(platform='douyin', session_id='session-fixture', shop_id=i['shop_id'],
            operator_id=i['operator_id'], customer_uid=i['customer_id'], conversation_id=i['conversation_id'],
            message_id=m['message_id'], source_text=m['text'], page_epoch='1:synthetic-document-1', observed_at=100.,
            identity_verified=True, direction='incoming', is_latest=True, is_unreplied=True,
            page_ready=True, observation_complete=True)
        key = _message_key(self.snapshot)
        self.reservation = SendReservation('reservation-fixture', AutoReplyJob('job-fixture', self.snapshot,
            100., 1, key), 'private reply', 100., 110.)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO reception_messages VALUES (?,?,?)', (key, 'SENT_UNVERIFIED', 100.))
        self.store = DouyinAttemptStore(self.path, clock=lambda: 100.)

    def test_capture_is_idempotent_and_does_not_persist_message_content(self):
        self.store.capture(self.reservation, self.raw)
        self.store.capture(self.reservation, self.raw)
        with closing(sqlite3.connect(self.path)) as db, db:
            rows = db.execute('SELECT context_json FROM douyin_attempt_evidence_v1').fetchall()
            status = db.execute('SELECT status FROM reception_messages').fetchone()[0]
        self.assertEqual(len(rows), 1)
        self.assertNotIn('private reply', rows[0][0])
        self.assertNotIn('Synthetic buyer question', rows[0][0])
        self.assertEqual(json.loads(rows[0][0])['source_message_id'], self.snapshot.message_id)
        self.assertEqual(status, 'SENT_UNVERIFIED')

    def test_changed_identity_candidate_or_ledger_is_rejected(self):
        self.store.capture(self.reservation, self.raw)
        with self.assertRaises(ValueError):
            self.store.capture(replace(self.reservation, candidate_text='different'), self.raw)
        raw = json.loads(json.dumps(self.raw))
        raw['identity']['shop_id'] = 'other-shop'
        with self.assertRaises(ValueError):
            self.store.capture(self.reservation, raw)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET status='SENT'")
        with self.assertRaises(ValueError):
            self.store.capture(self.reservation, self.raw)

    def test_no_existing_ledger_no_schema_is_created(self):
        missing = Path(self.temp.name) / 'missing.sqlite3'
        with self.assertRaises(ValueError):
            DouyinAttemptStore(missing)
        self.assertFalse(missing.exists())

    def test_document_and_inbound_identity_must_match_original_attempt(self):
        changed = replace(self.snapshot, page_epoch='1:another-document')
        bad_job = replace(self.reservation.job, snapshot=changed)
        with self.assertRaises(ValueError):
            self.store.capture(replace(self.reservation, job=bad_job), self.raw)
        changed = replace(self.snapshot, message_id='other-message')
        bad_job = replace(self.reservation.job, snapshot=changed)
        with self.assertRaises(ValueError):
            self.store.capture(replace(self.reservation, job=bad_job), self.raw)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM douyin_attempt_evidence_v1').fetchone()[0], 0)

    def test_restart_preserves_context_and_cannot_authorize_a_new_reservation(self):
        self.store.capture(self.reservation, self.raw)
        reopened = DouyinAttemptStore(self.path, clock=lambda: 200.)
        reopened.capture(self.reservation, self.raw)
        with self.assertRaisesRegex(ValueError, 'conflict'):
            reopened.capture(replace(self.reservation, reservation_id='another-reservation'), self.raw)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM douyin_attempt_evidence_v1').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT status FROM reception_messages').fetchone()[0], 'SENT_UNVERIFIED')

    def test_only_proven_unsent_attempt_can_be_followed_by_new_reservation(self):
        self.store.capture(self.reservation, self.raw)
        with self.assertRaises(ValueError):
            self.store.mark_not_sent(self.reservation)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET status='CANCELLED'")
            db.execute("INSERT INTO reception_unsent_origin_v1 VALUES (?, 'CANCELLED', 'OWNED_NOT_SENT')",
                       (self.reservation.job.message_key,))
        self.store.mark_not_sent(self.reservation)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET status='SENT_UNVERIFIED'")
        other = replace(self.reservation, reservation_id='another-reservation')
        self.store.capture(other, self.raw)
        with closing(sqlite3.connect(self.path)) as db:
            states = db.execute('SELECT state FROM douyin_attempt_evidence_v1 ORDER BY rowid').fetchall()
        self.assertEqual(states, [('NOT_SENT',), ('RESERVED',)])

    def test_restart_lists_only_unresolved_without_exposing_context_in_repr(self):
        self.store.capture(self.reservation, self.raw)
        reopened = DouyinAttemptStore(self.path, clock=lambda: 200.)
        records = reopened.list_unresolved(shop_id=self.snapshot.shop_id)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].reservation_id, self.reservation.reservation_id)
        self.assertNotIn(self.snapshot.customer_uid, repr(records[0]))
        self.assertEqual(reopened.list_unresolved(shop_id='another-shop'), ())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET status='SENT'")
        self.assertEqual(reopened.list_unresolved(), ())

    def test_owned_cancellation_keeps_receipt_and_no_send_proof_in_one_transaction(self):
        reservation = self.reservation
        key, owner = reservation.job.message_key, reservation.job.job_id
        shop = self.snapshot.shop_id
        self.store.capture(reservation, self.raw)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE reception_messages SET updated_at=? WHERE message_key=?', (time.time(), key))
            db.execute('INSERT INTO reception_message_owners_v1 VALUES (?,?)', (key, owner))
            db.execute('INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)',
                       (_store_key('douyin', shop), key, owner, reservation.reservation_id))
            db.execute("""CREATE TRIGGER refuse_negative_receipt BEFORE UPDATE OF state
                ON douyin_attempt_evidence_v1 WHEN NEW.state='NOT_SENT'
                BEGIN SELECT RAISE(ABORT, 'receipt write failed'); END""")
        args = (key, owner, reservation.reservation_id, 'douyin', shop, 'CANCELLED')
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.complete_owned_store(*args)
        self.assertEqual(self.ledger.status(key), 'SENT_UNVERIFIED')
        self.assertTrue(self.ledger.store_guarded('douyin', shop))
        self.assertIsNone(self.ledger.unsent_origin(key))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DROP TRIGGER refuse_negative_receipt')
            db.execute("""CREATE TRIGGER ignore_negative_receipt BEFORE UPDATE OF state
                ON douyin_attempt_evidence_v1 WHEN NEW.state='NOT_SENT'
                BEGIN SELECT RAISE(IGNORE); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.complete_owned_store(*args)
        self.assertEqual(self.ledger.status(key), 'SENT_UNVERIFIED')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DROP TRIGGER ignore_negative_receipt')
        self.assertTrue(self.ledger.complete_owned_store(*args))
        self.assertEqual(self.ledger.unsent_origin(key), 'CANCELLED:OWNED_NOT_SENT')
        self.assertFalse(self.ledger.store_guarded('douyin', shop))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT state FROM douyin_attempt_evidence_v1').fetchone(), ('NOT_SENT',))
        # Restart before a separate UI callback can acknowledge cancellation.
        self.assertTrue(self.ledger.verified_not_sent_douyin_source(
            shop, self.snapshot.operator_id, self.snapshot.conversation_id, self.snapshot.message_id))
        self.store.mark_not_sent(reservation)

    def test_aged_uncertain_attempt_cannot_be_retired_as_verified_not_sent(self):
        self.store.capture(self.reservation, self.raw)
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        with self.assertRaises(ValueError):
            self.store.mark_not_sent(self.reservation)
        self.assertEqual(len(self.store.list_unresolved()), 1)
        self.assertEqual(self.ledger.obligation_dispatch_evidence(self.reservation.job.message_key), 'unsettled')
        self.assertEqual(self.ledger.dispatch_evidence(
            self.reservation.job.message_key, include_unsettled=True), 'unsettled')

    def test_no_send_callback_cannot_discard_a_bound_sdk_outbound(self):
        reservation = self.reservation
        key, owner = reservation.job.message_key, reservation.job.job_id
        nonce, shop = '1' * 32, self.snapshot.shop_id
        self.store.capture(reservation, self.raw, dispatch_nonce=nonce)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO reception_message_owners_v1 VALUES (?,?)', (key, owner))
            db.execute('INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)',
                       (_store_key('douyin', shop), key, owner, reservation.reservation_id))
        self.assertTrue(self.store.remember_sdk_receipt(reservation, dispatch_nonce=nonce,
            document_epoch=self.raw['baseline']['document_epoch'], outgoing_id='official-send-one'))
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.complete_owned_store(key, owner, reservation.reservation_id, 'douyin', shop, 'CANCELLED')
        self.assertEqual(self.ledger.status(key), 'SENT_UNVERIFIED')
        self.assertIsNone(self.ledger.unsent_origin(key))
        self.assertEqual(self.store.list_unresolved()[0].sdk_outgoing_message_id, 'official-send-one')

    def test_owned_confirmation_keeps_evidence_and_send_state_in_one_transaction(self):
        from ui.reception_auto_reply import NativeAutoReplyController

        reservation = self.reservation
        key, owner = reservation.job.message_key, reservation.job.job_id
        shop = self.snapshot.shop_id
        store_key = _store_key('douyin', shop)
        self.store.capture(reservation, self.raw)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE reception_messages SET updated_at=? WHERE message_key=?', (time.time(), key))
            db.execute('INSERT INTO reception_message_owners_v1 VALUES (?,?)', (key, owner))
            db.execute('INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)',
                       (store_key, key, owner, reservation.reservation_id))
            db.execute("""CREATE TRIGGER reject_douyin_confirmation
                BEFORE UPDATE OF outgoing_message_id ON douyin_attempt_evidence_v1
                BEGIN SELECT RAISE(ABORT, 'broken evidence write'); END""")
        flow = ReceptionAutoReply(ledger_path=self.path, reply_engine=Mock())

        args = (key, owner, reservation.reservation_id, 'douyin', shop, 'SENT')
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.complete_owned_store(*args, douyin_outgoing_id='new-official-outgoing')
        self.assertEqual(self.ledger.status(key), 'SENT_UNVERIFIED')
        self.assertTrue(self.ledger.store_guarded('douyin', shop))
        self.assertEqual(len(self.store.list_unresolved()), 1)

        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DROP TRIGGER reject_douyin_confirmation')
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.complete_owned_store(*args, douyin_outgoing_id=self.snapshot.message_id)
        self.assertEqual(self.ledger.status(key), 'SENT_UNVERIFIED')
        sid = self.snapshot.session_id
        flow._reservations[reservation.reservation_id] = reservation
        controller = SimpleNamespace(core=flow, _sends={sid: {"reservation": reservation,
            "douyin_attempt_captured": True, "committed": True}}, _receipt_recovery=None,
            _douyin_attempt_store=self.store, _douyin_recovery_permits={}, _unverified_dispatches={}, _status=Mock())
        with patch('core.quota_client.quota_client') as quota:
            NativeAutoReplyController._finish_send(controller, sid, 'SENT', 'new-official-outgoing')
        quota.return_value.report_usage.assert_called_once_with(key, 1)
        self.assertEqual(controller._status.call_args.args[:2], (sid, 'SENT'))
        self.assertEqual(self.ledger.status(key), 'SENT')
        self.assertFalse(self.ledger.store_guarded('douyin', shop))
        self.assertEqual(self.store.list_unresolved(), ())
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT state,outgoing_message_id FROM douyin_attempt_evidence_v1')
                             .fetchone(), ('SENT', 'new-official-outgoing'))

    def test_official_pending_anchor_can_capture_with_existing_welcome(self):
        raw = signoff_snapshot()
        with self.assertRaisesRegex(ValueError, 'context_unverified'):
            no_proof = replace(self.snapshot, is_unreplied=False)
            self.store.capture(replace(self.reservation, job=replace(self.reservation.job, snapshot=no_proof)), raw)
        proof = replace(no_proof, target_proof=True, pending_reply_authorized=True)
        verified = replace(self.reservation, job=replace(self.reservation.job, snapshot=proof))
        self.store.capture(verified, raw)
        attempt = self.store.list_unresolved()[0]
        self.assertTrue(attempt.context['official_pending'])

        from core.reception_douyin_answer_proof import assess_answer_presence
        frame, identity = self.answer_frame()
        welcome = dict(frame['messages'][-1], message_id='server-fixture-robot', text='existing welcome')
        frame['messages'].insert(1, welcome)
        ids = [row['message_id'] for row in frame['messages']]
        frame['baseline'].update(message_ids=ids, model_message_ids=ids, model_count=len(ids))
        self.assertEqual(assess_answer_presence(attempt, frame, identity, identity,
                                                reader_verified=True)['status'], 'ANSWER_PRESENT')

        welcome['message_id'] = 'welcome-after-attempt'
        ids = [row['message_id'] for row in frame['messages']]
        frame['baseline'].update(message_ids=ids, model_message_ids=ids)
        self.assertEqual(assess_answer_presence(attempt, frame, identity, identity,
                                                reader_verified=True)['status'], 'UNVERIFIED')

    def test_answer_resolves_exact_guard_without_claiming_delivery_by_us(self):
        reservation = self.reservation
        key, owner = reservation.job.message_key, reservation.job.job_id
        store_key = _store_key('douyin', self.snapshot.shop_id)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO reception_message_owners_v1 VALUES (?,?)', (key, owner))
            db.execute('INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)',
                       (store_key, key, owner, reservation.reservation_id))
        self.store.capture(reservation, self.raw)
        reopened = DouyinAttemptStore(self.path, clock=lambda: 200.)
        attempt = reopened.list_unresolved()[0]
        raw, identity = self.answer_frame()
        self.assertIsNone(reopened.resolve_answer(attempt, raw, identity, dict(identity, verified=False),
                                                  reader_verified=True))
        self.assertEqual(self.ledger.status(key), 'SENT_UNVERIFIED')
        result = reopened.resolve_answer(attempt, raw, identity, dict(identity), reader_verified=True)
        self.assertEqual(result['status'], 'ANSWER_PRESENT')
        self.assertEqual(self.ledger.dispatch_evidence(key), 'answer_present')
        self.assertFalse(self.ledger.store_guarded('douyin', self.snapshot.shop_id))
        self.assertEqual(reopened.list_unresolved(), ())
        self.assertIsNone(reopened.resolve_answer(attempt, raw, identity, identity, reader_verified=True))

    def test_late_history_records_authorship_only_for_exact_original_sdk_receipt(self):
        nonce = "a" * 32
        for case in ("exact", "other_nonce", "other_document", "different_outbound", "no_original_source"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as root:
                path = Path(root) / "ledger.sqlite3"
                ledger = _Ledger(path)
                key, owner = self.reservation.job.message_key, self.reservation.job.job_id
                shop = _store_key("douyin", self.snapshot.shop_id)
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("INSERT INTO reception_messages VALUES (?,?,?)", (key, "SENT_UNVERIFIED", 100.))
                    db.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)", (key, owner))
                    db.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)",
                               (shop, key, owner, self.reservation.reservation_id))
                store = DouyinAttemptStore(path)
                store.capture(self.reservation, self.raw, dispatch_nonce=nonce)
                attempt = DouyinAttemptStore(path).list_unresolved()[0]
                raw, identity = self.answer_frame()
                receipt = {"dispatch_nonce": nonce, "outgoing_message_id": "official-outbound"}
                if case == "other_nonce":
                    receipt["dispatch_nonce"] = "b" * 32
                elif case == "other_document":
                    identity["document_epoch"] = raw["baseline"]["document_epoch"] = "another-document"
                elif case == "different_outbound":
                    receipt["outgoing_message_id"] = "different-official-id"
                elif case == "no_original_source":
                    raw["messages"][0]["direction"] = "system"
                accepted = store.resolve_answer(attempt, raw, identity, identity, reader_verified=True, sdk_receipt=receipt)
                if case == "no_original_source":
                    self.assertIsNone(accepted)
                    self.assertEqual(ledger.status(key), "SENT_UNVERIFIED")
                    continue
                self.assertEqual(accepted["status"], "ANSWER_PRESENT")
                self.assertEqual(accepted.get("sdk_attribution_verified", False), case == "exact")
                self.assertEqual(ledger.dispatch_evidence(key), "answer_present")
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(db.execute("SELECT sdk_outgoing_message_id FROM douyin_attempt_evidence_v1")
                                     .fetchone()[0], "official-outbound" if case == "exact" else None)

    def test_late_answer_after_ttl_preserves_new_buyer_guard(self):
        self.store.capture(self.reservation, self.raw)
        key = self.reservation.job.message_key
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        shop_key = _store_key('douyin', self.snapshot.shop_id)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)',
                       (shop_key, 'other-buyer-key', 'other-job', 'other-reservation'))
        fresh_store = DouyinAttemptStore(self.path)
        attempt = fresh_store.list_unresolved()[0]
        raw, identity = self.answer_frame()
        self.assertIsNotNone(fresh_store.resolve_answer(attempt, raw, identity, identity, reader_verified=True))
        self.assertEqual(self.ledger.status(key), 'ANSWER_PRESENT')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT message_key FROM reception_store_unverified_v1').fetchone(),
                             ('other-buyer-key',))

    def test_exact_sdk_outgoing_can_settle_after_the_original_leaves_the_verified_tail(self):
        source_id, outgoing_id = "100", "200"
        nonce = "a" * 32
        expected = synthetic_snapshot()
        expected["messages"][0]["message_id"] = source_id
        expected["baseline"].update(message_ids=[source_id], model_message_ids=[source_id],
            latest_inbound_id=source_id, latest_message_id=source_id, tail_server_id=source_id)
        source = replace(self.snapshot, message_id=source_id)
        key = _message_key(source)
        reservation = replace(self.reservation,
            job=replace(self.reservation.job, snapshot=source, message_key=key))
        guard = _store_key("douyin", source.shop_id)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET message_key=? WHERE message_key=?",
                       (key, self.reservation.job.message_key))
            db.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)", (key, reservation.job.job_id))
            db.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)",
                       (guard, key, reservation.job.job_id, reservation.reservation_id))
        self.store.capture(reservation, expected, dispatch_nonce=nonce)
        attempt, = self.store.list_unresolved()
        raw, identity = self.answer_frame()
        receipt = {"dispatch_nonce": nonce, "outgoing_message_id": outgoing_id}
        inbound, outgoing = raw["messages"]
        inbound["message_id"] = "180"
        outgoing["message_id"] = outgoing_id
        ids = [inbound["message_id"], outgoing_id]
        raw["baseline"].update(message_ids=list(ids), model_message_ids=list(ids),
            latest_inbound_id=ids[0], latest_message_id=ids[-1], tail_server_id=ids[-1])
        raw.update(observation_source="native_sdk_target", read_only=True, send_enabled=False,
                   position_proof={"kind": "native_ordered_conversation_tail"})

        def resolve(frame=raw, metadata=receipt, account=identity):
            return self.store.resolve_answer(attempt, frame, account, dict(account),
                                             reader_verified=True, sdk_receipt=metadata)

        self.assertIsNone(resolve(metadata=None))
        self.assertIsNone(resolve(metadata=dict(receipt, dispatch_nonce="b" * 32)))
        self.assertIsNone(resolve(metadata=dict(receipt, outgoing_message_id=inbound["message_id"])))
        self.assertIsNone(resolve(frame=dict(raw, observation_source="other")))
        self.assertIsNone(resolve(frame=dict(raw, read_only=False)))
        other_document = dict(identity, document_epoch="new-document")
        self.assertIsNone(resolve(frame=dict(raw, baseline=dict(raw["baseline"], document_epoch="new-document")),
                                  account=other_document))
        outgoing["text"] = "same official ID with different text"
        self.assertIsNone(resolve())
        outgoing["text"] = self.reservation.candidate_text
        self.assertEqual(self.ledger.status(key), "SENT_UNVERIFIED")
        self.assertTrue(self.ledger.store_guarded("douyin", source.shop_id))
        from core.reception_douyin_answer_proof import assess_answer_presence
        same_document = assess_answer_presence(attempt, raw, identity, identity,
                                               reader_verified=True, sdk_receipt=receipt)
        self.assertIs(same_document["sdk_attribution_verified"], True)
        hint = dict(dispatch_nonce=nonce, document_epoch=identity["document_epoch"], outgoing_id=outgoing_id)
        other_owner = replace(reservation, job=replace(reservation.job, job_id="other-job"))
        self.assertFalse(self.store.remember_sdk_receipt(other_owner, **hint))
        self.assertFalse(self.store.remember_sdk_receipt(reservation, **dict(hint, dispatch_nonce="b" * 32)))
        self.assertFalse(self.store.remember_sdk_receipt(reservation, **dict(hint, document_epoch="other-document")))
        self.assertFalse(self.store.remember_sdk_receipt(reservation, **dict(hint, outgoing_id=source_id)))
        self.assertTrue(self.store.remember_sdk_receipt(reservation, **hint))
        self.assertTrue(self.store.remember_sdk_receipt(reservation, **hint))
        self.assertFalse(self.store.remember_sdk_receipt(reservation, **dict(hint, outgoing_id="201")))
        self.assertEqual(self.ledger.status(key), "SENT_UNVERIFIED")
        self.assertTrue(self.ledger.store_guarded("douyin", source.shop_id))

        reopened = DouyinAttemptStore(self.path)
        attempt, = reopened.list_unresolved()
        raw["baseline"]["document_epoch"] = other_document["document_epoch"]
        outgoing["text"] = "edited reply after restart"
        self.assertIsNone(reopened.resolve_answer(attempt, raw, other_document, other_document,
                                                  reader_verified=True))
        self.assertTrue(self.ledger.store_guarded("douyin", source.shop_id))
        outgoing["text"] = self.reservation.candidate_text
        result = reopened.resolve_answer(attempt, raw, other_document, other_document, reader_verified=True)
        self.assertEqual(result["status"], "ANSWER_PRESENT")
        self.assertIs(result["sdk_attribution_verified"], True)
        self.assertFalse(self.ledger.store_guarded("douyin", source.shop_id))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT outgoing_message_id,sdk_outgoing_message_id "
                                        "FROM douyin_attempt_evidence_v1").fetchone(), (outgoing_id, outgoing_id))

    def test_aged_attempt_blocks_only_its_buyer_across_restart_and_reservation(self):
        source = self.snapshot
        self.store.capture(self.reservation, self.raw)
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        ledger = _Ledger(self.path)
        fresh_store = DouyinAttemptStore(self.path)
        attempt = fresh_store.list_unresolved()[0]
        self.assertTrue(fresh_store.is_buyer_isolated(attempt))
        self.assertFalse(ledger.store_guarded("douyin", source.shop_id))
        self.assertEqual(ledger.dispatch_evidence(attempt.message_key), "verified_not_sent")
        # Live reconciliation also checks the outstanding native receipt.
        self.assertEqual(ledger.obligation_dispatch_evidence(attempt.message_key), "unsettled")
        self.assertTrue(ledger.buyer_delivery_held("douyin", source.shop_id, source.customer_uid, "other-thread"))
        self.assertFalse(ledger.buyer_delivery_held("douyin", "another-shop", source.customer_uid, "other-thread"))

        cases = ((source.customer_uid, "a"*32, "BUYER_BLOCKED"), ("other-buyer", "b"*32, "RESERVED"))
        for buyer, owner, expected in cases:
            with self.subTest(buyer=buyer):
                key = _message_key(replace(source, customer_uid=buyer, message_id="next-message"))
                self.assertTrue(ledger.claim_owned(key, owner))
                self.assertTrue(ledger.transition_owned(key, owner, "PREPARED", expected=("GENERATING",)))
                self.assertEqual(ledger.reserve_owned_store(key, owner, "reservation-"+buyer, "douyin",
                    source.shop_id, buyer_id=buyer, conversation_id=source.conversation_id), expected)
        raw, identity = self.answer_frame()
        self.assertIsNotNone(fresh_store.resolve_answer(attempt, raw, identity, identity, reader_verified=True))
        self.assertFalse(ledger.buyer_delivery_held("douyin", source.shop_id, source.customer_uid, "other-thread"))
        self.assertTrue(ledger.store_guarded("douyin", source.shop_id))  # Other buyer's guard remains.

    def test_official_pending_resumes_after_the_old_buyer_receipt_is_proven(self):
        from core.reception_ingress import OwnedIngressScope
        from core.reception_reply_obligation import ReplyObligationLedger
        from core.reception_store_dispatch import StoreCohort, StoreDispatchScheduler, StoreMessageRef, StorePendingCandidate

        source = self.snapshot
        self.store.capture(self.reservation, self.raw)
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        attempt = self.store.list_unresolved()[0]
        scope = OwnedIngressScope(session_id="00000000-0000-0000-0000-000000000001", shop_id=source.shop_id,
            operator_id=source.operator_id, document_epoch=source.page_epoch, connection_epoch="connection-1",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace", session_exists=True,
            identity_verified=True, owned_page=True)
        pending = ReplyObligationLedger(Path(self.temp.name) / "pending.sqlite3")
        dispatch = StoreDispatchScheduler(clock=lambda: 100., obligation_ledger=pending)
        dispatch.bind_buyer_delivery_hold_lookup(self.ledger.buyer_delivery_held)
        self.assertEqual(dispatch.arm(scope, 1).status, "BASELINE_PENDING")
        old = StoreMessageRef(source.customer_uid, source.conversation_id, source.message_id)
        self.assertEqual(dispatch.install_baseline(StoreCohort(scope, 1, 100., (old,),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True)).status, "READY")
        new = replace(old, message_id="later-buyer-message")
        candidate = StorePendingCandidate(scope, 1, new, 100., source="verified_official_pending_snapshot",
            account_verified=True, message_identity_verified=True, association_verified=True, direction_verified=True,
            generation_verified=True, latest_incoming_verified=True, pending_reply_verified=True, observation_complete=True)
        self.assertEqual(dispatch.observe_pending(candidate).reason, "OBLIGATION_AWAITING_BUYER_RECEIPT")
        self.assertIsNone(dispatch.next_target(scope, 1))
        self.assertEqual(pending.by_status("open")[0].attempts, 0)
        self.assertEqual(self.ledger.status(attempt.message_key), "CANCELLED")

        raw, identity = self.answer_frame()
        self.assertIsNotNone(self.store.resolve_answer(attempt, raw, identity, identity, reader_verified=True))
        self.assertEqual(dispatch.observe_pending(candidate).status, "QUEUED")
        self.assertEqual(dispatch.next_target(scope, 1).event.message, new)
        self.assertEqual(pending.by_status("open")[0].attempts, 0)

    def test_card_signoff_retains_its_separate_key_and_real_source_anchor(self):
        snapshot = replace(self.snapshot, target_proof=True, kind="card", is_unreplied=False)
        key = _message_key(snapshot, message_id="__card_tail__")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE reception_messages SET message_key=?", (key,))
        reservation = replace(self.reservation,
                              job=replace(self.reservation.job, snapshot=snapshot, message_key=key))
        raw = signoff_snapshot()
        raw.pop("pending_reply_signoff")
        raw["card_reply"] = True
        self.store.capture(reservation, raw)
        attempt = self.store.list_unresolved()[0]
        self.assertEqual(attempt.message_key, key)
        self.assertTrue(attempt.context["card_tail"])
        self.assertEqual(attempt.context["source_message_id"], snapshot.message_id)

    def recovery_fixture(self):
        from ui.reception_douyin_recovery import DouyinAnswerRecovery

        sid = self.snapshot.session_id
        controller = QObject()
        session = {"session_id": sid, "platform": "douyin", "identity_verified": True,
                   "shop_id": self.snapshot.shop_id, "user_id": self.snapshot.operator_id}
        profile = object()
        page = SimpleNamespace(profile=lambda: profile, runJavaScript=Mock())
        browser = SimpleNamespace(_disposed=False, current_route_kind="chat_url", profile=profile,
            view=SimpleNamespace(url=lambda: SimpleNamespace(
                toString=lambda: "https://im.jinritemai.com/pc_seller_v2/main/workspace")))
        controller.host = SimpleNamespace(_disposed=False, _host_lock_failed=False,
            _host_lock=SimpleNamespace(isLocked=lambda: True), registry=SimpleNamespace(get=lambda _sid: session),
            browsers={sid: browser}, page_states={sid: ("ready", "")},
            account_states={sid: "verified"}, _identity_epochs={sid: 1})
        controller._disposed = False
        controller._sends = {}
        controller._epochs = {sid: 1}
        controller._douyin_recovery_permits = {}
        controller._page = lambda owned: page if owned is browser else None
        controller._profile = lambda _session: PROFILE
        controller._receipt_recovered = Mock()
        now = [500.0]
        controller.clock = lambda: now[0]
        recovery = DouyinAnswerRecovery(controller, DouyinAttemptStore(self.path), autostart=False)
        self.addCleanup(recovery.dispose)
        return controller, page, recovery, now

    def test_recovery_reads_owned_page_and_rejects_a_changed_epoch(self):
        self.store.capture(self.reservation, self.raw)
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        sid = self.snapshot.session_id
        controller, page, recovery, now = self.recovery_fixture()
        raw, identity = self.answer_frame()
        raw["observation_source"] = "native_sdk_target"
        envelope = {"account": raw, "document_epoch": identity["document_epoch"]}
        frame = {"before": envelope, "snapshot": raw, "after": dict(envelope)}

        recovery.tick()
        script, callback = page.runJavaScript.call_args.args
        self.assertIn("readonly_douyin_attempt", script)
        controller._epochs[sid] += 1
        callback(frame)
        controller._receipt_recovered.assert_not_called()
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "CANCELLED")

        missing = json.loads(json.dumps(frame))
        observed = missing["snapshot"]
        observed["messages"][0]["message_id"] = "another-source"
        observed["latest_inbound"]["message_id"] = "another-source"
        observed["baseline"]["latest_inbound_id"] = "another-source"
        for field in ("message_ids", "model_message_ids"):
            observed["baseline"][field][0] = "another-source"
        missing["after"] = missing["before"]
        recovery.tick()
        page.runJavaScript.call_args.args[1](missing)
        controller._receipt_recovered.assert_not_called()
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "CANCELLED")
        self.assertTrue(self.ledger.buyer_delivery_held("douyin", self.snapshot.shop_id,
                                                       self.snapshot.customer_uid, self.snapshot.conversation_id))
        self.assertEqual(recovery.deferred_history_count(), 1)
        now[0] += 3.0
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 2)

        now[0] += 27.0
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 3)
        self.assertEqual(recovery.deferred_history_count(), 0)
        page.runJavaScript.call_args.args[1](frame)
        controller._receipt_recovered.assert_called_once()
        receipt = controller._receipt_recovered.call_args.args[1]
        self.assertEqual(receipt["outgoing_message_id"], "official-outbound")
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "ANSWER_PRESENT")

    def test_recovery_refreshes_once_per_binding_and_requires_a_separate_answer_read(self):
        self.store.capture(self.reservation, self.raw)
        controller, page, recovery, _now = self.recovery_fixture()
        raw, identity = self.answer_frame()
        raw["observation_source"] = "native_sdk_target"
        envelope = {"account": raw, "document_epoch": identity["document_epoch"]}
        requested = {**raw, "receipt_history_requested": True, "read_only": True,
                     "diagnostics": ["SDK_TARGET_RECEIPT_HISTORY_REQUESTED"], "render_pending": True}
        frame = {"before": envelope, "after": envelope}
        flag_on = '"refresh_missing_history": true'

        recovery.tick()
        script, callback = page.runJavaScript.call_args.args
        self.assertNotIn(flag_on, script)
        callback(None)

        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        recovery.tick()
        script, callback = page.runJavaScript.call_args.args
        self.assertIn(flag_on, script)
        callback({**frame, "snapshot": requested})
        self.assertEqual(recovery.requested_history_count(), 1)
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "CANCELLED")
        controller._receipt_recovered.assert_not_called()

        recovery.tick()
        script, callback = page.runJavaScript.call_args.args
        self.assertNotIn(flag_on, script)
        callback(None)

        controller._epochs[self.snapshot.session_id] += 1
        recovery.tick()
        script, callback = page.runJavaScript.call_args.args
        self.assertIn(flag_on, script)
        callback({**frame, "snapshot": raw})
        controller._receipt_recovered.assert_called_once()
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "ANSWER_PRESENT")

    def test_destroyed_page_does_not_skip_another_owned_receipt_page(self):
        self.store.capture(self.reservation, self.raw)
        controller, page, recovery, _now = self.recovery_fixture()
        sid = self.snapshot.session_id
        host = controller.host
        stale_sid = "stale-session"
        browser = host.browsers[sid]
        stale_browser = SimpleNamespace(**vars(browser))
        stale_page = SimpleNamespace(profile=Mock(side_effect=RuntimeError("deleted page wrapper")),
                                     runJavaScript=Mock())
        lookup_page = controller._page
        controller._page = lambda owned: stale_page if owned is stale_browser else lookup_page(owned)
        session = host.registry.get(sid)
        host.registry.get = {sid: session, stale_sid: {**session, "session_id": stale_sid}}.get
        host.browsers = {stale_sid: stale_browser, sid: browser}
        host.account_states[stale_sid] = "verified"
        host.page_states[stale_sid] = ("ready", "")

        recovery.tick()
        stale_page.runJavaScript.assert_not_called()
        page.runJavaScript.assert_called_once()
        self.assertTrue(self.ledger.store_guarded("douyin", self.snapshot.shop_id))
        controller._receipt_recovered.assert_not_called()

    def test_guarded_read_with_replaced_epoch_retries_without_waiting_for_old_callback(self):
        self.store.capture(self.reservation, self.raw)
        key, owner = self.reservation.job.message_key, self.reservation.job.job_id
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)", (key, owner))
            db.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)",
                       (_store_key("douyin", self.snapshot.shop_id), key, owner, self.reservation.reservation_id))
        controller, page, recovery, now = self.recovery_fixture()
        self.assertTrue(recovery.store.list_unresolved()[0].holds_store_guard)
        sid = self.snapshot.session_id
        recovery.tick()
        old_callback = page.runJavaScript.call_args.args[1]
        controller._epochs[sid] += 1
        now[0] += 3.0
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 2)
        current_callback = page.runJavaScript.call_args.args[1]

        raw, identity = self.answer_frame()
        raw["observation_source"] = "native_sdk_target"
        envelope = {"account": raw, "document_epoch": identity["document_epoch"]}
        frame = {"before": envelope, "snapshot": raw, "after": envelope}
        old_callback(frame)
        controller._receipt_recovered.assert_not_called()
        self.assertTrue(self.ledger.store_guarded("douyin", self.snapshot.shop_id))
        current_callback(frame)
        controller._receipt_recovered.assert_called_once()
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "ANSWER_PRESENT")

    def test_recovery_defers_only_verified_cache_absence_for_an_isolated_buyer(self):
        self.store.capture(self.reservation, self.raw)
        controller, page, recovery, now = self.recovery_fixture()
        raw, identity = self.answer_frame()
        envelope = {"account": raw, "document_epoch": identity["document_epoch"]}
        snapshot = {"adapter_verified": True, "read_only": True, "account_identity_verified": True,
                    "observation_source": "native_sdk_target", "render_pending": True,
                    "identity": raw["identity"], "diagnostics": ["SDK_TARGET_CONVERSATION_NOT_CACHED"]}
        frame = {"before": envelope, "snapshot": snapshot, "after": envelope}

        recovery.tick()
        page.runJavaScript.call_args.args[1](frame)
        self.assertEqual(recovery.deferred_history_count(conversation_missing=True), 0)
        self.assertTrue(self.ledger.store_guarded("douyin", self.snapshot.shop_id))
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        recovery.tick()
        other_document = {**envelope, "document_epoch": "other-page"}
        page.runJavaScript.call_args.args[1]({**frame, "after": other_document})
        self.assertEqual(recovery.deferred_history_count(conversation_missing=True), 0)

        recovery.tick()
        page.runJavaScript.call_args.args[1](frame)
        self.assertEqual(recovery.deferred_history_count(), 0)
        self.assertEqual(recovery.deferred_history_count(conversation_missing=True), 1)
        self.assertTrue(self.ledger.buyer_delivery_held("douyin", self.snapshot.shop_id,
                                                       self.snapshot.customer_uid, self.snapshot.conversation_id))
        now[0] += 3
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 3)
        now[0] += 27
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 4)
        controller._receipt_recovered.assert_not_called()

    def test_isolated_missing_outbound_retries_after_bounded_delay(self):
        self.store.capture(self.reservation, self.raw)
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        controller, page, recovery, now = self.recovery_fixture()
        raw, identity = self.answer_frame()
        raw["observation_source"] = "native_sdk_target"
        raw["messages"][-1]["text"] = "different official reply"
        envelope = {"account": raw, "document_epoch": identity["document_epoch"]}

        recovery.tick()
        page.runJavaScript.call_args.args[1]({"before": envelope, "snapshot": raw, "after": envelope})
        for _ in range(9):
            now[0] += 3
            recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 1)
        self.assertTrue(self.ledger.buyer_delivery_held("douyin", self.snapshot.shop_id,
                                                       self.snapshot.customer_uid, self.snapshot.conversation_id))
        controller._receipt_recovered.assert_not_called()

        now[0] += 3
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 2)
        answer, identity = self.answer_frame()
        answer["observation_source"] = "native_sdk_target"
        envelope = {"account": answer, "document_epoch": identity["document_epoch"]}
        page.runJavaScript.call_args.args[1]({"before": envelope, "snapshot": answer, "after": envelope})
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "ANSWER_PRESENT")
        controller._receipt_recovered.assert_called_once()

    def test_guarded_missing_outbound_keeps_prompt_rechecks(self):
        self.store.capture(self.reservation, self.raw)
        controller, page, recovery, now = self.recovery_fixture()
        raw, identity = self.answer_frame()
        raw["observation_source"] = "native_sdk_target"
        raw["messages"][-1]["text"] = "different official reply"
        envelope = {"account": raw, "document_epoch": identity["document_epoch"]}
        for _ in range(3):
            recovery.tick()
            page.runJavaScript.call_args.args[1]({"before": envelope, "snapshot": raw, "after": envelope})
            now[0] += 3
        self.assertEqual(page.runJavaScript.call_count, 3)
        self.assertTrue(self.ledger.store_guarded("douyin", self.snapshot.shop_id))
        controller._receipt_recovered.assert_not_called()

    def test_new_store_guard_preempts_an_old_pending_history_read(self):
        self.store.capture(self.reservation, self.raw)
        self.assertEqual(self.ledger.settle_stale_unverified(1), 1)
        controller, page, recovery, now = self.recovery_fixture()
        recovery.tick()
        old_callback = page.runJavaScript.call_args.args[1]

        source = replace(self.snapshot, customer_uid="new-buyer", conversation_id="new-conversation")
        key = _message_key(source)
        reservation = replace(self.reservation, reservation_id="new-reservation",
                              job=replace(self.reservation.job, job_id="b" * 32, snapshot=source, message_key=key))
        self.assertTrue(self.ledger.claim_owned(key, reservation.job.job_id))
        self.assertTrue(self.ledger.transition_owned(key, reservation.job.job_id, "PREPARED",
                                                      expected=("GENERATING",)))
        self.assertEqual(self.ledger.reserve_owned_store(key, reservation.job.job_id, reservation.reservation_id,
                                                        "douyin", source.shop_id, buyer_id=source.customer_uid,
                                                        conversation_id=source.conversation_id), "RESERVED")
        raw = synthetic_snapshot()
        raw["identity"].update(customer_id=source.customer_uid, conversation_id=source.conversation_id)
        raw["messages"][0]["conversation_id"] = source.conversation_id
        self.store.capture(reservation, raw)

        sid = self.snapshot.session_id
        controller._sends[sid] = object()
        now[0] += 3
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 1)
        del controller._sends[sid]

        now[0] += 3
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 2)
        script, current_callback = page.runJavaScript.call_args.args
        self.assertIn('"conversation_id": "new-conversation"', script)
        now[0] += 3
        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 2)

        old_answer, identity = self.answer_frame()
        old_answer["observation_source"] = "native_sdk_target"
        old_envelope = {"account": old_answer, "document_epoch": identity["document_epoch"]}
        old_callback({"before": old_envelope, "snapshot": old_answer, "after": old_envelope})
        controller._receipt_recovered.assert_not_called()
        self.assertTrue(self.ledger.store_guarded("douyin", source.shop_id))
        self.assertTrue(self.ledger.buyer_delivery_held("douyin", source.shop_id,
                                                       self.snapshot.customer_uid, self.snapshot.conversation_id))

        current_answer = json.loads(json.dumps(old_answer))
        current_answer["identity"].update(customer_id=source.customer_uid, conversation_id=source.conversation_id)
        for message in (*current_answer["messages"], current_answer["latest_message"],
                        current_answer["latest_inbound"]):
            message["conversation_id"] = source.conversation_id
            if message["direction"] == "outbound":
                message["message_id"] = "new-official-outbound"
        current_answer["baseline"].update(tail_server_id="new-official-outbound",
                                          latest_message_id="new-official-outbound")
        for field in ("message_ids", "model_message_ids"):
            current_answer["baseline"][field][-1] = "new-official-outbound"
        envelope = {"account": current_answer, "document_epoch": identity["document_epoch"]}
        current_callback({"before": envelope, "snapshot": current_answer, "after": envelope})
        controller._receipt_recovered.assert_called_once()
        self.assertEqual(self.ledger.status(key), "ANSWER_PRESENT")
        self.assertFalse(self.ledger.store_guarded("douyin", source.shop_id))
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "CANCELLED")

        recovery.tick()
        self.assertEqual(page.runJavaScript.call_count, 3)
        resumed_callback = page.runJavaScript.call_args.args[1]
        resumed_callback({"before": old_envelope, "snapshot": old_answer, "after": old_envelope})
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "ANSWER_PRESENT")

    def test_corrupted_stored_context_is_not_returned_as_receipt_evidence(self):
        self.store.capture(self.reservation, self.raw)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE douyin_attempt_evidence_v1 SET context_json='{}'")
        with self.assertRaises(ValueError):
            self.store.list_unresolved()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT status FROM reception_messages').fetchone()[0], 'SENT_UNVERIFIED')

    def test_answer_proof_only_reports_presence_and_never_changes_ledger(self):
        from core.reception_douyin_answer_proof import assess_answer_presence
        self.store.capture(self.reservation, self.raw)
        attempt = self.store.list_unresolved()[0]
        raw, before = self.answer_frame()
        result = assess_answer_presence(attempt, raw, before, dict(before), reader_verified=True)
        self.assertEqual(result, {'status': 'ANSWER_PRESENT', 'reason': 'MATCHING_OFFICIAL_OUTBOUND',
                                  'outgoing_message_id': 'official-outbound'})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT status FROM reception_messages').fetchone()[0], 'SENT_UNVERIFIED')

    def answer_frame(self):
        raw = json.loads(json.dumps(self.raw))
        original = raw['messages'][0]
        outgoing = {'message_id': 'official-outbound', 'id_kind': 'platform', 'direction': 'outbound',
                    'kind': 'text', 'text': self.reservation.candidate_text,
                    'conversation_id': self.snapshot.conversation_id}
        raw['messages'] = [original, outgoing]
        raw['latest_message'] = outgoing
        raw['latest_inbound'] = original
        raw['replyable'] = False
        raw['diagnostics'] = ['READ_ONLY_NATIVE_ADAPTER']
        raw['baseline'].update(message_ids=[original['message_id'], outgoing['message_id']],
            model_message_ids=[original['message_id'], outgoing['message_id']], model_count=2,
            tail_server_id=outgoing['message_id'], latest_message_id=outgoing['message_id'])
        identity = {'shop_id': self.snapshot.shop_id, 'operator_id': self.snapshot.operator_id,
                    'document_epoch': raw['baseline']['document_epoch'], 'verified': True}
        return raw, identity

    def test_answer_proof_fails_closed_on_identity_reader_or_baseline_ambiguity(self):
        from core.reception_douyin_answer_proof import assess_answer_presence
        self.store.capture(self.reservation, self.raw)
        attempt = self.store.list_unresolved()[0]
        raw, before = self.answer_frame()
        variants = []
        variants.append((raw, before, dict(before), False))
        variants.append((raw, before, dict(before, operator_id='other'), True))
        changed = json.loads(json.dumps(raw)); changed['messages'][1]['text'] = 'different'
        variants.append((changed, before, dict(before), True))
        changed = json.loads(json.dumps(raw)); changed['messages'][1]['message_id'] = self.snapshot.message_id
        variants.append((changed, before, dict(before), True))
        changed = json.loads(json.dumps(raw)); changed['baseline']['model_message_ids'].insert(0, 'unrendered')
        changed['baseline']['model_count'] = 3
        variants.append((changed, before, dict(before), True))
        for frame, first, last, verified in variants:
            with self.subTest(verified=verified, frame=frame['baseline']):
                result = assess_answer_presence(attempt, frame, first, last, reader_verified=verified)
                self.assertEqual(result['status'], 'UNVERIFIED')

    def test_answer_proof_distinguishes_missing_outbound_from_multiple_matches(self):
        from core.reception_douyin_answer_proof import assess_answer_presence
        self.store.capture(self.reservation, self.raw)
        attempt = self.store.list_unresolved()[0]
        raw, identity = self.answer_frame()
        raw["messages"][-1]["text"] = "different official reply"
        result = assess_answer_presence(attempt, raw, identity, identity, reader_verified=True)
        self.assertEqual(result, {"status": "UNVERIFIED", "reason": "OUTBOUND_MISSING"})
        self.assertEqual(self.ledger.status(self.reservation.job.message_key), "SENT_UNVERIFIED")

    def test_answer_proof_rejects_multiple_matches_and_intervening_buyer(self):
        from core.reception_douyin_answer_proof import assess_answer_presence
        self.store.capture(self.reservation, self.raw)
        attempt = self.store.list_unresolved()[0]
        raw, identity = self.answer_frame()
        repeated = json.loads(json.dumps(raw))
        second = dict(repeated['messages'][1], message_id='other-outbound')
        repeated['messages'].append(second); repeated['latest_message'] = second
        ids = [m['message_id'] for m in repeated['messages']]
        repeated['baseline'].update(message_ids=ids, model_message_ids=ids, model_count=len(ids),
                                   tail_server_id=ids[-1], latest_message_id=ids[-1])
        self.assertEqual(assess_answer_presence(attempt, repeated, identity, dict(identity),
            reader_verified=True)['reason'], 'OUTBOUND_AMBIGUOUS')
        changed = json.loads(json.dumps(raw))
        buyer = dict(changed['messages'][0], message_id='other-inbound', text='later buyer message')
        changed['messages'].insert(1, buyer); changed['latest_inbound'] = buyer
        ids = [m['message_id'] for m in changed['messages']]
        changed['baseline'].update(message_ids=ids, model_message_ids=ids, model_count=len(ids),
            tail_server_id=ids[-1], latest_message_id=ids[-1], latest_inbound_id=buyer['message_id'],
            latest_inbound_text=buyer['text'])
        self.assertEqual(assess_answer_presence(attempt, changed, identity, dict(identity),
            reader_verified=True)['reason'], 'INTERVENING_CONVERSATION')

    def test_duplicate_text_history_uses_only_the_bound_sdk_outbound(self):
        reservation = self.reservation
        key, owner = reservation.job.message_key, reservation.job.job_id
        shop = self.snapshot.shop_id
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO reception_message_owners_v1 VALUES (?,?)', (key, owner))
            db.execute('INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)',
                       (_store_key('douyin', shop), key, owner, reservation.reservation_id))
        nonce = 'a' * 32
        self.store.capture(reservation, self.raw, dispatch_nonce=nonce)
        attempt, = self.store.list_unresolved()
        raw, identity = self.answer_frame()
        first = raw['messages'][-1]
        second = dict(first, message_id='later-identical-reply')
        raw['messages'].append(second)
        raw['latest_message'] = second
        ids = [message['message_id'] for message in raw['messages']]
        raw['baseline'].update(message_ids=ids, model_message_ids=ids, model_count=len(ids),
                               tail_server_id=ids[-1], latest_message_id=ids[-1])

        def resolve(receipt):
            return self.store.resolve_answer(attempt, raw, identity, identity,
                reader_verified=True, report_unverified=True, sdk_receipt=receipt)

        self.assertEqual(resolve(None)['reason'], 'OUTBOUND_AMBIGUOUS')
        self.assertEqual(resolve({'dispatch_nonce': 'b' * 32, 'outgoing_message_id': ids[1]})
                         ['reason'], 'OUTBOUND_AMBIGUOUS')
        self.assertEqual(resolve({'dispatch_nonce': nonce, 'outgoing_message_id': ids[-1]})
                         ['reason'], 'INTERVENING_CONVERSATION')
        self.assertTrue(self.ledger.store_guarded('douyin', shop))
        self.assertTrue(self.store.remember_sdk_receipt(reservation, dispatch_nonce=nonce,
            document_epoch=identity['document_epoch'], outgoing_id=ids[1]))

        reopened = DouyinAttemptStore(self.path)
        saved, = reopened.list_unresolved()
        rebound = dict(identity, document_epoch='new-document')
        raw['baseline']['document_epoch'] = 'new-document'
        proof = reopened.resolve_answer(saved, raw, rebound, rebound,
                                        reader_verified=True, report_unverified=True)
        self.assertEqual(proof['status'], 'ANSWER_PRESENT')
        self.assertEqual(proof['outgoing_message_id'], ids[1])
        self.assertIs(proof['sdk_attribution_verified'], True)
        self.assertFalse(self.ledger.store_guarded('douyin', shop))
        self.assertEqual(self.ledger.dispatch_evidence(key), 'answer_present')
        self.assertEqual(reopened.list_unresolved(), ())

    def test_answer_proof_accepts_only_verified_target_notification_suffix(self):
        from core.reception_douyin_answer_proof import assess_answer_presence
        self.store.capture(self.reservation, self.raw)
        attempt = self.store.list_unresolved()[0]
        raw, identity = self.answer_frame()
        raw['observation_source'] = 'native_sdk_target'
        raw['position_proof'] = {'kind': 'native_ordered_conversation_tail'}
        baseline = raw['baseline']
        baseline['ignored_notification_tail_ids'] = ['official-system-notice']
        baseline['model_message_ids'] = baseline['message_ids'] + baseline['ignored_notification_tail_ids']
        baseline['model_count'] = len(baseline['model_message_ids'])
        baseline['tail_server_id'] = baseline['model_message_ids'][-1]
        baseline['business_tail_server_id'] = baseline['message_ids'][-1]
        result = assess_answer_presence(attempt, raw, identity, dict(identity), reader_verified=True)
        self.assertEqual(result['status'], 'ANSWER_PRESENT')
        opaque = dict(raw['messages'][0], message_id='older-sender-unverified', direction='system',
                      kind='unverified', text='')
        raw['messages'].insert(0, opaque)
        baseline['message_ids'].insert(0, opaque['message_id'])
        baseline['model_message_ids'].insert(0, opaque['message_id'])
        baseline['model_count'] += 1
        raw['position_proof']['verified_sender_history'] = True
        result = assess_answer_presence(attempt, raw, identity, dict(identity), reader_verified=True)
        self.assertEqual(result['status'], 'ANSWER_PRESENT')
        for mutation in ('untrusted_source', 'wrong_suffix', 'duplicate_notice', 'wrong_business_tail'):
            frame = json.loads(json.dumps(raw))
            b = frame['baseline']
            if mutation == 'untrusted_source': frame['observation_source'] = 'other'
            elif mutation == 'wrong_suffix': b['ignored_notification_tail_ids'] = ['other-notice']
            elif mutation == 'duplicate_notice': b['ignored_notification_tail_ids'] = [b['message_ids'][0]]
            else: b['business_tail_server_id'] = b['message_ids'][0]
            with self.subTest(mutation=mutation):
                self.assertEqual(assess_answer_presence(attempt, frame, identity, dict(identity),
                                                       reader_verified=True)['status'], 'UNVERIFIED')
        for bad_marker in (False, 1, "true"):
            with self.subTest(marker=bad_marker):
                raw['position_proof']['verified_sender_history'] = bad_marker
                self.assertEqual(assess_answer_presence(attempt, raw, identity, dict(identity),
                                                       reader_verified=True)['reason'], 'HISTORY_INCOMPLETE')


if __name__ == '__main__':
    unittest.main()
