"""Synthetic receipt association; no platform or account access."""
import copy
import unittest

from core import reception_receipts as receipts
from tests import test_reception_receipts as fixtures


class StrictReceiptAssociationTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReceiptStoreTests('test_context_key_matches_original_durable_ledger_identity')
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.c = self.f.context()

    def proof(self, rows):
        raw = {'success': True, 'result': {'response': 'list', 'result': 'ok',
               'request_id': 123, 'messages': rows}}
        return receipts._history_proof(self.c, raw, 123)

    def new_inbound(self):
        return {'msg_id': 'later-question', 'type': 0, 'content': 'other question', 'ts': 2000,
                'from': {'role': 'user', 'uid': self.c.customer_id},
                'to': {'role': 'mall_cs', 'mall_id': self.c.shop_id}}

    def test_direct_adjacent_reference_still_confirms_answer_present(self):
        result = self.proof(self.f.rows(self.c))
        self.assertEqual((result.status, result.reason), ('CONFIRMED', 'RECEIPT_OFFICIAL_ANSWER_PRESENT'))

    def test_other_buyer_message_and_its_answer_do_not_confirm_old_source(self):
        sent, source = self.f.rows(self.c)
        sent['pre_msg_id'], sent['ts'] = 'later-question', 2001
        self.assertEqual(self.proof([sent, self.new_inbound(), source]).reason,
                         'RECEIPT_OUTBOUND_ORDER_UNVERIFIED')

    def test_conflicting_or_missing_reference_is_not_rescued_by_timestamps(self):
        for value in ('unrelated-message', None, ''):
            with self.subTest(reference=value):
                sent, source = self.f.rows(self.c)
                if value is None:
                    sent.pop('pre_msg_id')
                else:
                    sent['pre_msg_id'] = value
                sent['ts'] = 2001
                self.assertEqual(self.proof([sent, source]).status, 'REJECTED')

    def test_any_intervening_row_blocks_even_if_reference_matches(self):
        sent, source = self.f.rows(self.c)
        for between in (self.new_inbound(), {'msg_id': 'unknown', 'from': None},
                        {'msg_id': 'unknown-role', 'from': {'role': 'unknown'}},
                        {'msg_id': 'staff', 'from': {'role': 'mall_cs'}},
                        {'msg_id': 'system', 'from': {'role': 'system'}}):
            with self.subTest(between=between['msg_id']):
                self.assertEqual(self.proof([sent, between, source]).status, 'REJECTED')

    def test_direct_reference_with_reversed_or_malformed_time_blocks(self):
        for mode in ('reverse', 'sent-malformed', 'source-malformed'):
            with self.subTest(mode=mode):
                sent, source = self.f.rows(self.c)
                if mode == 'reverse':
                    sent['ts'] = 999
                elif mode == 'sent-malformed':
                    sent['ts'] = True
                else:
                    source['ts'] = 'not-a-timestamp'
                self.assertEqual(self.proof([sent, source]).status, 'REJECTED')

    def test_direct_adjacent_reference_with_equal_or_absent_times_is_allowed(self):
        for mode in ('equal', 'absent'):
            with self.subTest(mode=mode):
                sent, source = self.f.rows(self.c)
                if mode == 'equal':
                    sent['ts'] = source['ts']
                else:
                    sent.pop('ts')
                    source.pop('ts')
                self.assertEqual(self.proof([sent, source]).status, 'CONFIRMED')

    def test_duplicate_and_ambiguous_candidates_still_fail(self):
        sent, source = self.f.rows(self.c)
        for rows in ([sent, source, copy.deepcopy(source)],
                     [sent, copy.deepcopy(sent), source],
                     [sent, {**sent, 'msg_id': 'different-outbound'}, source]):
            self.assertEqual(self.proof(rows).status, 'REJECTED')

    def test_identity_content_and_order_remain_enforced(self):
        for mode in ('wrong-user', 'wrong-shop', 'wrong-text', 'reverse'):
            with self.subTest(mode=mode):
                sent, source = self.f.rows(self.c)
                if mode == 'wrong-user':
                    source['from']['uid'] = 'other'
                if mode == 'wrong-shop':
                    sent['from']['mall_id'] = 'other'
                if mode == 'wrong-text':
                    sent['content'] = 'other answer'
                rows = [source, sent] if mode == 'reverse' else [sent, source]
                self.assertEqual(self.proof(rows).status, 'REJECTED')

    def test_rejected_interleaving_preserves_unknown_in_sqlite(self):
        record = self.f.save()
        ticket = self.f.store.begin_history_read(record.receipt_id, live_identity=self.f.live)
        sent, source = self.f.rows(record.context)
        sent['pre_msg_id'], sent['ts'] = 'later-question', 2001
        envelope = self.f.envelope(ticket, record.context, [sent, self.new_inbound(), source])
        result = self.f.store.confirm_history(ticket, envelope, live_identity=self.f.live)
        self.assertEqual(result.status, 'REJECTED')
        self.assertEqual(self.f.status(record.context), 'SENT_UNVERIFIED')
        self.assertEqual(self.f.store.get(record.receipt_id).state, 'RESERVED')


if __name__ == '__main__':
    unittest.main()
