import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from contextlib import closing
from pathlib import Path

from core.reception_auto_reply import AutoReplyJob, ReceptionSnapshot, SendReservation, _message_key
from core.reception_douyin_attempts import DouyinAttemptStore
from tests.test_reception_douyin_sdk_send import synthetic_snapshot


class DouyinAttemptStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'ledger.sqlite3'
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE reception_messages (message_key TEXT PRIMARY KEY,status TEXT,updated_at REAL)')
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


if __name__ == '__main__':
    unittest.main()
