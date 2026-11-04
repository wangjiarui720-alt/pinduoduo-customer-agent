"""Cross-shop and conflicting-identity guards for sync responses."""
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import database.inbox_service as inbox
from database.inbox_service import MessageInboxService
from database.models import MessageInbox
from core.message_reconciliation import MessageReconciliationWorker
from Channel.pinduoduo.utils.API.message_sync import parse_sync_response


def message(shop=None, mid='m', buyer='b'):
    row = {'msg_id':mid, 'buyer_id':buyer, 'content':'x'}
    if shop is not None:
        row['shop_id'] = shop
    return {'message':row}


class PddSyncScopeIntegrityTests(unittest.TestCase):
    def test_foreign_ancestor_nested_or_mixed_scope_is_unknown(self):
        cases = [
            {'result':{'messages':[message('foreign')]}},
            {'result':{'shop_id':'foreign','messages':[message()]}},
            {'result':{'messages':[{'shop_id':'local','message':{'shop_id':'foreign','msg_id':'m','buyer_id':'b','content':'x'}}]}},
            {'result':{'messages':[{'shop_id':'foreign','message':{'shop_id':'local','msg_id':'m','buyer_id':'b','content':'x'}}]}},
            {'result':{'messages':[{'shop_id':'foreign', **message()}]}},
            {'result':{'messages':[message('local'),message('foreign')]}},
            {'result':{'messages':[message('foreign'),message('local')]}},
            {'result':{'messages':[message(0)]}},
            {'result':{'messages':[message(True)]}},
            {'result':{'messages':[message([])]}},
            {'result':{'shop_id':'foreign','messages':[]}},
        ]
        for value in cases:
            with self.subTest(value=value):
                result=parse_sync_response(value,'local')
                self.assertEqual(result['state'],'UNKNOWN')
                self.assertIsNone(result['items'])

    def test_same_message_different_buyers_is_not_hidden_by_deduplication(self):
        for buyers in (('a','b'),('b','a')):
            result=parse_sync_response({'result':{'messages':[message('local',buyer=b) for b in buyers]}},'local')
            self.assertEqual((result['state'],result['reason']),('UNKNOWN','SYNC_MESSAGE_ID_CONFLICT'))

    def test_default_scope_and_unrelated_product_shop_remain_compatible(self):
        data={'result':{'messages':[{'message':{'msg_id':'m','buyer_id':'b','content':{'product':{'shop_id':'other'}}}}],
                        'related_shop':{'shop_id':'other'}}}
        result=parse_sync_response(data,'local')
        self.assertEqual(result['state'],'YES')
        self.assertEqual(result['items'][0]['shop_id'],'local')
        self.assertEqual(parse_sync_response({'result':{'messages':[]}},'local')['state'],'NO')

    def test_unverified_target_and_positive_numeric_target(self):
        for target in ('', ' ', ' x', 'x ', 'a\n', '0', 0, -1, True, None, 1.5, [], 'unknown'):
            with self.subTest(target=target):
                result=parse_sync_response({'result':{'messages':[message()]}},target)
                self.assertEqual(result['state'],'UNKNOWN')
                self.assertIsNone(result['items'])
        for target in (42, '42'):
            self.assertEqual(parse_sync_response({'result':{'messages':[message(42)]}},target)['state'],'YES')
        for target in ('a b','-2'):
            self.assertEqual(parse_sync_response({'result':{'messages':[message(target)]}},target)['state'],'YES')

    def test_platform_error_keeps_priority(self):
        self.assertEqual(parse_sync_response({'error_code':43001,'shop_id':'other'},'')['state'],'FAILED')

    def test_explicit_unsuccessful_response_never_claims_messages_or_empty(self):
        for payload in (
            {'success': False, 'result': {'messages': [message('local')]}},
            {'success': False, 'result': {'messages': []}},
            {'success': False},
        ):
            with self.subTest(payload=payload):
                result = parse_sync_response(payload, 'local')
                self.assertEqual((result['state'], result['reason']), ('FAILED', 'RESPONSE_SUCCESS_FALSE'))
                self.assertIsNone(result['items'])
                self.assertIsNone(result['count'])

    def test_explicit_error_code_keeps_its_reason_when_success_is_false(self):
        result = parse_sync_response({'success': False, 'error_code': 43001}, 'local')
        self.assertEqual((result['state'], result['reason']), ('FAILED', 'ERROR_43001'))

    def test_nonzero_error_alias_is_not_hidden_by_a_zero_alias(self):
        for envelope in (
            {'error_code': '0', 'errorCode': 43001, 'result': {'messages': []}},
            {'result': {'error_code': '0', 'errorCode': 43001, 'messages': [message('local')]}},
        ):
            with self.subTest(envelope=envelope):
                result = parse_sync_response(envelope, 'local')
                self.assertEqual((result['state'], result['reason']), ('FAILED', 'ERROR_43001'))
                self.assertIsNone(result['items'])
                self.assertIsNone(result['count'])

    def test_error_alias_does_not_enter_reconciliation_inbox(self):
        payload = parse_sync_response(
            {'result': {'error_code': '0', 'errorCode': 43001,
                        'messages': [message('local')]}}, 'local')
        worker = MessageReconciliationWorker(source=SimpleNamespace(sync_messages=lambda _: payload))
        with patch('core.message_ingress.persist_message_event') as persist:
            result = worker.reconcile_sync_shop({'shop_id': 'local'})
        self.assertEqual((result.platform_state, result.failed, result.recovered), ('FAILED', 1, 0))
        persist.assert_not_called()

    def test_failed_response_does_not_enter_reconciliation_inbox(self):
        payload = parse_sync_response(
            {'success': False, 'result': {'messages': [message('local')]}}, 'local')
        worker = MessageReconciliationWorker(source=SimpleNamespace(sync_messages=lambda _: payload))
        with patch('core.message_ingress.persist_message_event') as persist:
            result = worker.reconcile_sync_shop({'shop_id': 'local'})
        self.assertEqual((result.platform_state, result.failed, result.recovered), ('FAILED', 1, 0))
        persist.assert_not_called()

    def test_conflicting_empty_and_nonempty_markers_remain_unknown(self):
        values = [
            {'result':{'messages':[], 'items':[{}]}},
            {'messages':[], 'result':{'count':1}},
            {'count':0, 'result':{'total':1}},
            {'count':0, 'result':{'messages':[{}]}},
        ]
        for value in values:
            with self.subTest(value=value):
                result = parse_sync_response(value, 'local')
                self.assertEqual(result['state'], 'UNKNOWN')
                self.assertIsNone(result['items'])

    def test_invalid_markers_do_not_become_empty(self):
        for key, value in [('messages',None), ('items','bad'), ('count',False),
                           ('total',-1), ('count',0.1), ('count','bad'), ('total',{})]:
            with self.subTest(key=key, value=value):
                result = parse_sync_response({'result':{'messages':[], key:value}}, 'local')
                self.assertEqual(result['state'], 'UNKNOWN')
                self.assertIsNone(result['items'])

    def test_consistent_empty_markers_and_positive_count(self):
        for value in ({'result':{'messages':[]}}, {'result':{'count':0}},
                      {'result':{'count':'0','total':0,'messages':[]}},
                      {'messages':[],'result':{'items':[]}}):
            with self.subTest(value=value):
                self.assertEqual(parse_sync_response(value,'local')['state'], 'NO')
        positive = parse_sync_response({'result':{'count':2}}, 'local')
        self.assertEqual((positive['state'], positive['count']), ('UNKNOWN', 2))
        self.assertEqual(parse_sync_response({'success':True},'local')['state'], 'UNKNOWN')

    def test_foreign_batch_not_written_and_next_batch_recovers(self):
        mixed={'result':{'messages':[message('foreign','foreign-m'),message('local','local-m')]}}
        valid={'result':{'messages':[message('local','later-m')]}}
        with tempfile.TemporaryDirectory() as directory:
            engine=create_engine('sqlite:///'+str(Path(directory)/'fixture.db'))
            MessageInbox.__table__.create(engine)
            Session=sessionmaker(bind=engine,expire_on_commit=False)
            @contextmanager
            def scope():
                session=Session()
                try:
                    yield session
                    session.commit()
                except BaseException:
                    session.rollback()
                    raise
                finally:
                    session.close()
            try:
                with patch.object(inbox,'db_manager',SimpleNamespace(session_scope=scope)), \
                        patch('core.message_ingress.message_inbox_service',MessageInboxService()):
                    results=[]
                    for raw in (mixed,valid):
                        payload=parse_sync_response(raw,'local')
                        worker=MessageReconciliationWorker(source=SimpleNamespace(sync_messages=lambda _, p=payload:p))
                        results.append(worker.reconcile_sync_shop({'shop_id':'local'}))
                with Session() as session:
                    rows=[(row.shop_id,row.platform_message_id) for row in session.query(MessageInbox).all()]
                self.assertEqual((results[0].platform_state,results[0].recovered),('UNKNOWN',0))
                self.assertEqual((results[1].platform_state,results[1].recovered),('YES',1))
                self.assertEqual(rows,[('local','later-m')])
            finally:
                engine.dispose()


if __name__=='__main__':
    unittest.main()
