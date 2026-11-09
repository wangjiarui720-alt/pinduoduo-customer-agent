"""Submission vs receipt scopes, original worker fixtures and temp SQLite only."""
import ast
import asyncio
from dataclasses import replace
import json
import sys
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from tests import test_reception_pdd_pending_integration as fx
from core.reception_pdd_claim import DRAFT, RESERVED
from core.reception_pdd_confirmation import parse_send_ack, confirm_pdd_delivery
from sqlalchemy import insert, select
from bridge.context import ContextType

class SendPhaseTests(unittest.IsolatedAsyncioTestCase):
    for _name in ('setUp','tearDown','new_run','context','event','proof','row','admit','insert','live_buffer','text_then_card'):
        locals()[_name]=getattr(fx.PendingWiringTests,_name)

    def seller(self, mid='200', buyer='buyer', **changes):
        message=dict(type=0,msg_id=mid,content='synthetic seller reply',
            **{'from':{'role':'mall_cs','uid':'shop','mall_id':'shop','csid':'other-cs'},
               'to':{'role':'user','uid':buyer}})
        message.update(changes)
        return {'response':'push','message':message}
    def observe(self, payload, *, source='m_ws', socket=None, preloaded=False):
        socket=socket or (self.ch.ws if source=='m_ws' else self.ch.titan_ws)
        stamp=self.ch._reception_capture_frame(source,socket,preloaded=preloaded)
        token=self.ch._strict_receipt_context.set(stamp)
        try:return self.ch._reception_observe_seller(payload,'shop','operator')
        finally:self.ch._strict_receipt_context.reset(token)
    def ticket(self):
        return dict(raw={'success':True,'result':{'response':'send_message','result':'ok',
            'request_id':1,'msg_id':'900'}},request_id=1,shop_id='shop',user_id='operator',buyer_id='buyer',operator_name='login')
    def fresh(self, ref):
        now=time.monotonic()
        return fx.FreshPddPendingProof(ref,now-.01,now,self.ch._strict_receipt_serial,1,now+10)
    async def pending(self):
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof))
        ctx=self.queued[-1]
        async def verify(_ref,_run):
            return fx.PddPendingTailObservation('VERIFIED','PDD_PENDING_TAIL_VERIFIED',self.fresh(ref))
        self.runtime.reverify=verify
        return ref,ctx
    def confirmed(self):
        return dict(state='CONFIRMED',server_message_id='900')

    async def test_production_factory_and_worker_handler_require_confirmation_old_constructor_stays_default(self):
        self.assertFalse(self.ch._strict_confirmed_delivery)
        tree=ast.parse((fx.ROOT/'core/reception_pdd_legacy.py').read_text('utf-8'))
        factory=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='factory')
        call=next(n for n in ast.walk(factory) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='StrictPddReceptionChannel')
        flag=next(k.value for k in call.keywords if k.arg=='confirmed_delivery')
        self.assertIsInstance(flag,ast.Constant);self.assertIs(flag.value,True)
        self.ch._strict_confirmed_delivery=True
        self.ch._pending_runtime_factory=fx.Runtime
        self.ch._strict_engine_factory=lambda:object()
        consumer=NS(add_handler=Mock())
        async def start(_queue):return None
        fake=NS(queue_manager=NS(recreate_queue=Mock()),message_consumer_manager=NS(
            get_consumer=lambda _:None,create_consumer=lambda *a,**k:consumer,start_consumer=start))
        with patch.dict(sys.modules,{'Message':fake}):await self.ch._setup_message_consumer('owned-account-queue')
        self.assertTrue(self.ch._strict_handler.confirmed_delivery)
        self.ch._pending_monitor_task.cancel()
        await asyncio.gather(self.ch._pending_monitor_task,return_exceptions=True)
        standalone=fx.Handler('shop','operator',scope=lambda:{},engine=object())
        self.assertFalse(standalone.confirmed_delivery)

    async def test_real_production_factory_two_pending_replies_confirm_and_preserve_old_terminal_rows(self):
        from core.reception_pdd_legacy import PddLegacyReceptionAdapter
        account=dict(channel_name='pinduoduo',shop_id='shop',user_id='operator',username='login')
        session=dict(platform='pinduoduo',legacy_account=dict(account),auto_reply_enabled=True,ai_enabled=True)
        threads={}
        class Manager:
            def get_thread(_self,_account):return threads.get('owned')
            def start_auto_reply(_self,_account,*,channel_factory,mode):
                threads['owned']=NS(channel=channel_factory(),reception_mode=mode,isRunning=lambda:True)
                return True
        adapter=PddLegacyReceptionAdapter(NS(get=lambda _:session),manager=Manager(),
            account_loader=lambda:[account],account_flags_writer=Mock(return_value=True))
        adapter._policy=lambda *_:self.active
        flags=[]
        def constructor(*args,**kwargs):
            flags.append(kwargs['confirmed_delivery'])
            return fx.Channel(*args,status_manager=NS(get_status=lambda *_:self.status),**kwargs)
        with patch.dict(sys.modules,{'core.reception_pdd_engine':NS(StrictPddReceptionChannel=constructor),
                'database.db_manager':NS(db_manager=NS(Session=self.sessions))}):
            self.assertTrue(adapter.prepare('session')['started'])
        self.assertEqual(flags,[True])
        self.ch=threads['owned'].channel
        self.ch.ws=NS(closed=False);self.ch._strict_ack=True
        self.ch._strict_mws_socket,self.ch._strict_mws_epoch=self.ch.ws,1
        self.ch._strict_receipt_enforced=True
        self.ch.titan_ws=NS(closed=False);self.ch._reception_titan_authenticated(self.ch.titan_ws)
        self.ch._pending_operator='login';self.ch._pending_runtime_factory=fx.Runtime
        async def engine(job):self.jobs.append(job);return self.result
        self.ch._strict_engine_factory=lambda:engine
        consumer=NS(add_handler=Mock())
        async def start(_queue):return None
        fake=NS(queue_manager=NS(recreate_queue=Mock()),message_consumer_manager=NS(
            get_consumer=lambda _:None,create_consumer=lambda *a,**k:consumer,start_consumer=start))
        with patch.dict(sys.modules,{'Message':fake}):await self.ch._setup_message_consumer('owned-account-queue')
        self.ch._pending_monitor_task.cancel()
        await asyncio.gather(self.ch._pending_monitor_task,return_exceptions=True)
        self.handler=self.ch._strict_handler;self.runtime=self.ch._pending_runtime
        self.assertTrue(self.handler.confirmed_delivery)
        self.handler.conversation_loader=lambda *_:'shop:buyer'
        self.handler.review_writer=lambda **kw:self.reviews.append(kw)
        self.handler._after_delivered=Mock()
        self.handler.event=lambda **kw:(self.events.append(kw),self.ch._record_strict_event(**kw))
        self.handler.sender_factory=lambda *_:self.sender
        self.handler.ack_parser=parse_send_ack
        self.ch.set_reply_enabled(True)  # Explicit offline stand-in for Fleet's approved enable.
        self.run=self.new_run()
        with self.db.begin() as connection:
            for mid,status in (('50',DRAFT),('51',RESERVED)):
                connection.execute(insert(fx.MessageInbox).values(channel='pinduoduo',shop_id='shop',buyer_id='buyer',
                    conversation_id='shop:buyer',platform_message_id=mid,message_content='old synthetic data',
                    source='websocket',status='RECEIVED',reply_status=status,last_error='old untouched',retry_count=0))
        before=[self.row(mid) for mid in ('50','51')]
        expected=['900','902'];sent=[]
        def send(_buyer,_text,*,is_current):
            self.assertTrue(is_current())
            server=expected[len(sent)];sent.append(server)
            self.assertTrue(self.observe(self.seller(server)))
            request_id=len(sent)
            return dict(self.ticket(),request_id=request_id,raw={'success':True,'result':{
                'response':'send_message','result':'ok','request_id':request_id,'msg_id':server}})
        self.sender.send_text_ticket.side_effect=send
        def read(_url,*,json_data,timeout):
            server=sent[-1]
            self.observe(self.seller(server))  # A real own echo may arrive during this read.
            message=self.seller(server)['message']
            message.update(content=self.result['text'],is_aut=0,manual_reply=1)
            return {'success':True,'result':{'response':'list','result':'ok',
                'request_id':json_data['data']['request_id'],'messages':[message]}}
        self.handler.confirmer=lambda *args,**kw:confirm_pdd_delivery(*args,**kw,requester=read)
        for inbound,server in zip(('100','901'),expected):
            ref,proof=self.proof(inbound)
            self.assertTrue(await self.admit(ref,proof))
            async def verify(_ref,_run):
                return fx.PddPendingTailObservation('VERIFIED','PDD_PENDING_TAIL_VERIFIED',self.fresh(_ref))
            self.runtime.reverify=verify
            await self.handler.handle(self.queued[-1],{})
            self.assertEqual(self.row(inbound)['reply_status'],'VERIFIED')
            self.assertEqual(self.row(inbound)['reply_message_id'],server)
            self.assertIsNone(self.handler._reserved_message)
            self.assertFalse(self.ch.reception_metadata()['unverified_dispatch'])
        self.assertEqual(sent,expected);self.assertEqual(len(self.jobs),2)
        self.assertEqual(self.sender.send_text_ticket.call_count,2)
        self.assertEqual([self.row(mid) for mid in ('50','51')],before)

    async def test_pending_own_outbox_before_http_return_does_not_revoke_submitted_ticket(self):
        _,ctx=await self.pending()
        def send(_buyer,_text,*,is_current):
            self.assertTrue(is_current())  # Original last pre-HTTP callback.
            self.assertTrue(self.observe(self.seller('900')))
            self.assertFalse(self.ch._source_admitted(ctx,('100',)))
            self.assertTrue(self.ch._binding_admitted(ctx,('100',)))
            return self.ticket()
        self.sender.send_text_ticket.side_effect=send
        self.handler.confirmer=lambda *a,**k:(self.assertTrue(k['is_current']()) or self.confirmed())
        await self.handler.handle(ctx,{})
        self.sender.send_text_ticket.assert_called_once()
        self.assertEqual(self.row()['reply_status'],'VERIFIED')
        self.assertFalse(self.ch.reception_metadata()['unverified_dispatch'])

    async def test_own_outbox_during_independent_history_read_still_confirms_exact_ticket(self):
        _,ctx=await self.pending()
        def confirm(*_args,**kwargs):
            self.assertTrue(kwargs['is_current']())
            self.observe(self.seller('900'))
            self.assertTrue(kwargs['is_current']())
            return self.confirmed()
        self.handler.confirmer=confirm
        await self.handler.handle(ctx,{})
        self.assertEqual(self.row()['reply_status'],'VERIFIED')
        self.sender.send_text_ticket.assert_called_once()

    async def test_new_buyer_receipt_and_latest_after_submission_do_not_undo_accurate_ticket(self):
        _,ctx=await self.pending()
        def send(*_args,**kwargs):
            self.assertTrue(kwargs['is_current']())
            self.ch._reception_capture_frame('m_ws',self.ch.ws)
            self.ch._strict_latest['buyer']='901'
            return self.ticket()
        self.sender.send_text_ticket.side_effect=send
        self.handler.confirmer=lambda *a,**k:(self.assertTrue(k['is_current']()) or self.confirmed())
        await self.handler.handle(ctx,{})
        self.assertEqual(self.row()['reply_status'],'VERIFIED')
        self.sender.send_text_ticket.assert_called_once()

    async def test_live_reply_own_echo_and_new_buyer_after_submit_do_not_break_confirmation(self):
        ctx=self.context('100');await self.live_buffer(ctx)
        buf=self.ch._pdd_reply_buffers.pop(self.ch._conversation_key('owned-account-queue',ctx));buf['task'].cancel()
        def send(*_args,**kwargs):
            self.assertTrue(kwargs['is_current']())
            self.observe(self.seller('900'))
            self.ch._strict_latest['buyer']='901'
            return self.ticket()
        self.sender.send_text_ticket.side_effect=send
        self.handler.confirmer=lambda *a,**k:(self.assertTrue(k['is_current']()) or self.confirmed())
        await self.handler.handle(ctx,{})
        self.assertEqual(self.row()['reply_status'],'VERIFIED')
        self.sender.send_text_ticket.assert_called_once()

    async def external_seller_during_ai(self, *, pending, robot):
        async def engine(job):
            self.jobs.append(job)
            flags={'is_aut':1,'manual_reply':0} if robot else {'is_aut':0,'manual_reply':1}
            self.assertTrue(self.observe(self.seller('200',**flags)))
            return self.result
        self.handler.engine=engine;self.run=self.new_run()
        if pending: _,ctx=await self.pending()
        else:
            ctx=self.context('100');await self.live_buffer(ctx)
            buf=self.ch._pdd_reply_buffers.pop(self.ch._conversation_key('owned-account-queue',ctx));buf['task'].cancel()
        await self.handler.handle(ctx,{})
        self.assertEqual(len(self.jobs),1);self.sender.send_text_ticket.assert_not_called()
        self.assertEqual(self.row()['reply_status'],DRAFT)
        self.assertEqual(self.events[-1]['reason'],'SELLER_OUTBOUND_NEWER')
    async def test_live_other_cs_newer_official_reply_during_ai_blocks_submission(self):
        await self.external_seller_during_ai(pending=False,robot=False)
    async def test_pending_robot_newer_official_reply_during_ai_blocks_submission(self):
        await self.external_seller_during_ai(pending=True,robot=True)

    async def test_seller_seen_before_live_generation_has_explicit_seller_hold_reason(self):
        ctx=self.context('100');await self.live_buffer(ctx)
        buf=self.ch._pdd_reply_buffers.pop(self.ch._conversation_key('owned-account-queue',ctx));buf['task'].cancel()
        self.assertTrue(self.observe(self.seller('200')))
        await self.handler.handle(ctx,{})
        self.assertEqual(self.jobs,[]);self.sender.send_text_ticket.assert_not_called()
        self.assertEqual(self.row()['reply_status'],DRAFT)
        self.assertEqual(self.events[-1]['reason'],'SELLER_OUTBOUND_NEWER')
    async def test_seller_seen_before_pending_generation_is_not_mislabeled_as_new_buyer(self):
        _,ctx=await self.pending()
        self.assertTrue(self.observe(self.seller('200')))
        await self.handler.handle(ctx,{})
        self.assertEqual(self.jobs,[]);self.sender.send_text_ticket.assert_not_called()
        self.assertEqual(self.row()['reply_status'],DRAFT)
        self.assertEqual(self.events[-1]['reason'],'SELLER_OUTBOUND_NEWER')
    async def test_old_and_duplicate_seller_ids_do_not_cancel_newer_candidate(self):
        async def engine(job):
            self.jobs.append(job)
            self.assertTrue(self.observe(self.seller('50')))
            self.assertFalse(self.observe(self.seller('50')))
            self.assertFalse(self.observe(self.seller('49')))
            return self.result
        self.handler.engine=engine;self.run=self.new_run()
        _,ctx=await self.pending()
        await self.handler.handle(ctx,{})
        self.assertEqual(self.ch._strict_seller_ids['buyer'],'50')
        self.assertEqual(self.row()['reply_status'],'VERIFIED')
        self.sender.send_text_ticket.assert_called_once()

    async def test_seller_compare_uses_entire_original_cohort_including_new_card(self):
        merged=await self.text_then_card()
        self.assertTrue(self.observe(self.seller('101')))
        self.assertTrue(self.ch._seller_allows(merged))
        self.assertTrue(self.ch._source_admitted(merged,('100',)))
        self.assertTrue(self.ch._candidate_latest(merged,'buyer','100'))
        self.assertTrue(self.observe(self.seller('102')))
        self.assertFalse(self.ch._seller_allows(merged))
        self.assertFalse(self.ch._candidate_latest(merged,'buyer','100'))

    async def test_pause_after_http_prevents_independent_confirmation_and_never_retries(self):
        _,ctx=await self.pending()
        def send(*_args,**kwargs):
            self.assertTrue(kwargs['is_current']())
            self.ch.set_reply_enabled(False)
            return self.ticket()
        self.sender.send_text_ticket.side_effect=send
        self.handler.confirmer=Mock(return_value=self.confirmed())
        await self.handler.handle(ctx,{})
        self.sender.send_text_ticket.assert_called_once();self.handler.confirmer.assert_not_called()
        self.assertTrue(self.ch.reception_metadata()['unverified_dispatch'])
        self.assertEqual(self.row()['reply_status'],RESERVED)

    async def test_unknown_or_mismatched_ticket_never_gets_confirmed_or_resent(self):
        _,ctx=await self.pending()
        self.sender.send_text_ticket.return_value=dict(self.ticket(),buyer_id='wrong-buyer')
        self.handler.confirmer=Mock(return_value=self.confirmed())
        await self.handler.handle(ctx,{})
        await self.handler.handle(ctx,{})
        self.sender.send_text_ticket.assert_called_once();self.handler.confirmer.assert_not_called()
        self.assertTrue(self.ch.reception_metadata()['unverified_dispatch'])
        self.assertEqual(self.row()['reply_status'],RESERVED)

    async def test_seller_observer_accepts_verified_titan_before_buyer_normalization_only(self):
        payload=dict(push_type=2,target_id='operator',push_data=dict(data=[{'message':self.seller('200')['message']}]))
        self.assertTrue(self.observe(payload,source='titan'))
        self.assertEqual(self.ch._strict_seller_ids,{'buyer':'200'})
        self.assertFalse(self.observe(dict(payload,target_id='other'),source='titan'))
        self.assertFalse(self.observe(self.seller('300'),source='titan'))
        tree=ast.parse(fx.source)
        fn=next(n for n in ast.walk(tree) if isinstance(n,ast.AsyncFunctionDef) and n.name=='_process_websocket_message')
        code=ast.unparse(fn)
        self.assertLess(code.index('observe_seller(decoded'),code.index('normalize_push(decoded'))

    async def test_unknown_history_preloaded_wrong_shop_and_nondecimal_seller_are_ignored(self):
        cases=[dict(self.seller('200'),response='list'),dict(self.seller('200'),is_history=True),
            self.seller('200',is_history=True),self.seller('02'),self.seller('id-alias'),
            self.seller('200',type=20),self.seller('200',no_unreply_hint=1),
            self.seller('200',**{'from':{'role':'user','uid':'shop'}}),
            self.seller('200',**{'from':{'role':'mall_cs','uid':'wrong','mall_id':'shop'}}),
            self.seller('200',**{'to':{'role':'mall_cs','uid':'buyer'}}),
            self.seller('200',sub_type=0)]
        for payload in cases:self.assertFalse(self.observe(payload))
        self.assertFalse(self.observe(self.seller('200'),preloaded=True))
        old=self.ch.ws;self.ch._strict_mws_socket=NS(closed=False)
        self.assertFalse(self.observe(self.seller('200'),socket=old))
        self.assertEqual(self.ch._strict_seller_ids,{})

    async def test_other_buyer_seller_does_not_cancel_this_customer(self):
        _,ctx=await self.pending()
        self.assertTrue(self.observe(self.seller('999',buyer='another')))
        self.assertTrue(self.ch._seller_allows(ctx))
        self.assertNotIn('buyer',self.ch._strict_seller_ids)

if __name__=='__main__':unittest.main()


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
