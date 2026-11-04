import copy
from dataclasses import replace
import unittest
from unittest.mock import patch

from core.reception_pdd_confirmation import (
    bind_submitted_text, parse_history_confirmation, confirm_pdd_delivery,
)
from tests import test_reception_pdd_confirmation as fixtures
from tests import test_reception_pdd_engine as engine_fixtures


def ticket():
    return {'shop_id':fixtures.SHOP,'user_id':fixtures.USER,'buyer_id':fixtures.BUYER,
            'operator_name':fixtures.NAME,'request_id':101,'raw':fixtures.send_ack()}


def bound(raw=None, **changes):
    args=dict(shop_id=fixtures.SHOP,user_id=fixtures.USER,buyer_id=fixtures.BUYER,
              text=fixtures.message()['content'])
    args.update(changes)
    return bind_submitted_text(ticket() if raw is None else raw,**args)


def parse(raw, submission):
    return parse_history_confirmation(raw, request_id=201, shop_id=fixtures.SHOP,
        user_id=fixtures.USER,buyer_id=fixtures.BUYER,server_message_id=fixtures.SERVER,
        operator_name=fixtures.NAME,submission=submission)


class SubmissionIdentityTests(unittest.TestCase):
    def test_exact_ack_and_body_confirm_chat_namespace_without_guessing_login_alias(self):
        raw=fixtures.history(); raw['result']['messages'][0]['from']['csid']='opaque-chat-identity'
        self.assertEqual(parse(raw,None)['state'],'UNKNOWN')
        self.assertEqual(parse(raw,bound())['state'],'CONFIRMED')

    def test_ticket_scope_must_match_the_original_sender(self):
        for key in ('shop_id','user_id','buyer_id'):
            with self.subTest(key=key):
                raw=ticket(); raw[key]='other'
                self.assertIsNone(bound(raw))
        for key in ('operator_name','raw','request_id'):
            raw=ticket(); raw.pop(key)
            self.assertIsNone(bound(raw))

    def test_ack_request_and_id_are_not_reconstructed_from_history(self):
        for key,value in [('request_id',102),('response','list'),('result','error'),('msg_id',None)]:
            raw=ticket();raw['raw']['result'][key]=value
            self.assertIsNone(bound(raw))
        raw=ticket();raw['raw']['result']['error_code']=43001
        self.assertIsNone(bound(raw))

    def test_missing_or_nontext_submission_has_no_confirmation_authority(self):
        for value in (None,False,{},'', '   ', 'x'*50001):
            self.assertIsNone(bound(text=value))
        for value in ({},True,object()):
            self.assertEqual(parse(fixtures.history(),value)['reason'],'PDD_CONFIRM_SUBMISSION_MISMATCH')

    def test_bound_account_buyer_server_and_login_fields_must_all_match(self):
        for field in ('shop_id','user_id','buyer_id','server_message_id','operator_name'):
            with self.subTest(field=field):
                self.assertEqual(parse(fixtures.history(),replace(bound(),**{field:'other'}))['state'],'UNKNOWN')

    def test_matching_text_alone_cannot_replace_unique_official_id(self):
        raw=fixtures.history();raw['result']['messages'][0]['msg_id']='other-id'
        self.assertEqual(parse(raw,bound())['reason'],'PDD_CONFIRM_NOT_FOUND')
        raw=fixtures.history();raw['result']['messages'].append(copy.deepcopy(raw['result']['messages'][0]))
        self.assertEqual(parse(raw,bound())['reason'],'PDD_CONFIRM_AMBIGUOUS')

    def test_other_shop_buyer_or_direction_remains_rejected(self):
        for side,key,value in [('from','mall_id','other'),('from','uid','other'),
                               ('to','uid','other'),('from','role','user'),('to','role','mall_cs')]:
            raw=fixtures.history();raw['result']['messages'][0][side][key]=value
            self.assertEqual(parse(raw,bound())['state'],'UNKNOWN')

    def test_exact_body_and_ordinary_text_flags_are_required(self):
        for key,value in [('content','Different text'),('type',1),('is_aut',1),('manual_reply',0)]:
            raw=fixtures.history();raw['result']['messages'][0][key]=value
            self.assertEqual(parse(raw,bound())['state'],'UNKNOWN')
        raw=fixtures.history();raw['result']['messages'][0]['from'].pop('csid')
        self.assertEqual(parse(raw,bound())['state'],'UNKNOWN')

    def test_reader_rejects_foreign_submission_before_network(self):
        def forbidden(*args,**kwargs): self.fail('network should not run')
        result=confirm_pdd_delivery(fixtures.SHOP,fixtures.USER,fixtures.BUYER,fixtures.SERVER,
            operator_name=fixtures.NAME,is_current=lambda:True,requester=forbidden,
            submission=replace(bound(),buyer_id='other'))
        self.assertEqual(result['reason'],'PDD_CONFIRM_SUBMISSION_MISMATCH')

    def test_reader_cancellation_still_wins_after_matching_history(self):
        active=[True]
        def request(url,*,json_data,timeout):
            active[0]=False
            return fixtures.history(json_data['data']['request_id'])
        result=confirm_pdd_delivery(fixtures.SHOP,fixtures.USER,fixtures.BUYER,fixtures.SERVER,
            operator_name=fixtures.NAME,is_current=lambda:active[0],requester=request,submission=bound())
        self.assertEqual(result['reason'],'PDD_CONFIRM_CONTEXT_CHANGED')


class HandlerSubmissionIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_original_handler_sends_confirm_and_release_with_chat_namespace(self):
        fixture=engine_fixtures.StrictTicketHandlerTests()
        fixture.setUp()
        from core.reception_pdd_engine import _confirm_delivery
        fixture.handler.confirmer=_confirm_delivery
        sent=[]
        def submit(buyer,text,**kwargs):
            self.assertTrue(kwargs['is_current']())
            raw=fixture._ticket(buyer,text)
            raw['raw']['result']['msg_id']='out-'+str(len(sent)+1)
            sent.append((buyer,text,raw['raw']['result']['msg_id']))
            return raw
        fixture.sender.send_text_ticket.side_effect=submit
        def history_read(shop,user,operator,*,payload,timeout):
            buyer,text,server=sent[-1]
            return {'success':True,'result':{'response':'list','result':'ok',
                'request_id':payload['data']['request_id'],'messages':[{'msg_id':server,
                    'from':{'role':'mall_cs','mall_id':shop,'uid':shop,'csid':'opaque-chat-identity'},
                    'to':{'role':'user','uid':buyer},'type':0,'content':text,'is_aut':0,'manual_reply':1}]}}
        with patch('core.reception_pdd_confirmation._default_post',side_effect=history_read):
            for index in (1,2):
                await fixture.handler.handle(engine_fixtures.context(msg_id='incoming-'+str(index)),{})
                self.assertEqual(fixture.writes[-1][1]['reply_status'],'VERIFIED')
                self.assertIsNone(fixture.handler._reserved_message)
                self.assertFalse(fixture.scope['unverified_dispatch'])
        self.assertEqual(len(sent),2)
        fixture.sender.send_text.assert_not_called()


if __name__=='__main__':
    unittest.main()
