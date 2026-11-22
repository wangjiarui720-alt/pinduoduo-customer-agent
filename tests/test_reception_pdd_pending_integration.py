"""Pure worker wiring contracts, synthetic SQLite; no Qt/network/business DB."""
import ast
import asyncio
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import replace
import inspect
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
import weakref

from sqlalchemy import create_engine, select, insert
from sqlalchemy.orm import sessionmaker
from bridge.context import Context, ContextType, ChannelType
from core.customer_query import extract_customer_question, extract_goods_id, has_goods_context, is_card_only_context
from core.message_source import WebSocketSource
from core.reception_pdd_pending import PddPendingReference
from core.reception_pdd_pending_tail import FreshPddPendingProof, PddPendingTailObservation
from core.reception_pdd_claim import QUEUED, BASELINE, GENERATING, DRAFT, CANCELLED, RESERVED
from database.models import MessageInbox

ROOT = Path(__file__).resolve().parents[1]
STATE = NS(CONNECTED='connected', ERROR='error', DISCONNECTED='disconnected', RECONNECTING='reconnecting')
SCOPE = dict(asyncio=asyncio, threading=threading, weakref=weakref, ContextVar=ContextVar,
    Mapping=Mapping, inspect=inspect, SimpleNamespace=NS, time=time, json=json, os=os, math=math,
    PDDChatMessage=object, is_card_only_context=is_card_only_context,
    extract_customer_question=extract_customer_question, extract_goods_id=extract_goods_id,
    has_goods_context=has_goods_context,
    Context=Context, ContextType=ContextType, ChannelType=ChannelType, ConnectionState=STATE,
    MODE='pdd_native_strict_v1', ReceptionReplyEngine=lambda: object(),
    _state_writer=lambda *a, **k: 0, _sender_factory=Mock(), _review_writer=Mock(),
    _policy=lambda *a: True, _paused=lambda *a: False,
    _parse_send_ack=Mock(), _confirm_delivery=Mock(), _conversation_from_inbox=Mock())
source = (ROOT / 'Channel/pinduoduo/core/pdd_message_handler.py').read_text('utf-8')
node = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == 'MessageHandlerMixin')
exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), '<pure-message-mixin>', 'exec'), SCOPE)
Mixin = SCOPE['MessageHandlerMixin']

class Base(Mixin):
    def __init__(self, *, status_manager, **_):
        self.status_manager, self.ws, self.titan_ws = status_manager, None, None
        self.logger = Mock()
        self._pdd_reply_buffers = {}
    def _is_ws_closed(self, socket): return socket.closed
    def _build_queue_name(self, shop, user): return 'owned-account-queue'
    def request_stop(self): return True

SCOPE['PDDChannel'] = Base
nodes = [n for n in ast.parse((ROOT / 'core/reception_pdd_engine.py').read_text('utf-8')).body
    if isinstance(n, ast.FunctionDef) and n.name in {'_identifier','_official_message_ids','_record_writer'}
    or isinstance(n, ast.ClassDef) and n.name in {'StrictPddReplyHandler','StrictPddReceptionChannel'}]
exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), '<pure-pdd-engine>', 'exec'), SCOPE)
Channel, Handler = SCOPE['StrictPddReceptionChannel'], SCOPE['StrictPddReplyHandler']

class Runtime:
    def __init__(self, **callbacks):
        self.callbacks, self.arms, self.stops = callbacks, [], []
        self.result, self.io, self.reads = None, False, []
    def metadata(self): return {'busy': self.io, 'in_flight': self.io, 'armed': bool(self.arms)}
    def arm(self, run): self.arms.append(run); return True
    def stop(self, run): self.stops.append(run); return True
    def dispose(self): return True
    async def reverify(self, ref, run):
        self.reads.append((ref,run)); return self.result

class PendingWiringTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = create_engine('sqlite:///' + (Path(self.tmp.name)/'synthetic.sqlite').as_posix(),
            connect_args={'check_same_thread':False})
        MessageInbox.__table__.create(self.db)
        self.sessions = sessionmaker(bind=self.db)
        self.status = NS(state=STATE.CONNECTED,titan_state='AUTH_OK',last_error='')
        self.active = True
        self.record, self.worker = object(), object()
        self.ch = Channel('shop','operator',session_id='session', claim_session_factory=self.sessions,
            status_manager=NS(get_status=lambda *_: self.status), reply_policy=lambda *_: self.active,
            pending_owner=lambda ch: (self.record,self.worker,ch,ch._strict_owner,ch._strict_handler,ch._strict_handler.engine))
        self.ch.ws = NS(closed=False); self.ch._strict_ack=True
        self.ch._strict_mws_socket,self.ch._strict_mws_epoch=self.ch.ws,1
        self.ch._strict_receipt_enforced=True
        self.ch.titan_ws=NS(closed=False)
        self.ch._reception_titan_authenticated(self.ch.titan_ws)
        self.jobs,self.reviews,self.events=[],[],[]
        self.result=dict(text='synthetic reply',jev_available=True,may_auto_send=True,reason='ready')
        async def engine(job): self.jobs.append(job); return self.result
        self.sender=NS(send_text_ticket=Mock(return_value={'raw':{'success':True,'result':{
            'response':'send_message','result':'ok','request_id':1,'msg_id':'900'}},'request_id':1,
            'shop_id':'shop','user_id':'operator','buyer_id':'buyer','operator_name':'login'}))
        self.handler=Handler('shop','operator',scope=self.ch.reception_metadata,engine=engine,
            state_writer=self.ch._claim_write,sender_factory=lambda *_:self.sender,
            review_writer=lambda **kw:self.reviews.append(kw),policy=lambda *_:self.active,paused=lambda *_:False,
            event=lambda **kw:(self.events.append(kw),self.ch._record_strict_event(**kw)),
            conversation_loader=lambda *_:'shop:buyer',receipt_guard=self.ch._source_admitted,
            pending_context=self.ch._is_pending_context,pending_reverify=self.ch._reverify_pending,
            context_done=self.ch._context_done,claim_backed=True,confirmed_delivery=True,
            candidate_latest=self.ch._candidate_latest,binding_guard=self.ch._binding_admitted,
            seller_guard=self.ch._seller_allows,
            ack_parser=lambda *_args,**_kw:dict(state='ACK',server_message_id='900'),
            confirmer=lambda *_args,**_kw:dict(state='CONFIRMED',server_message_id='900'))
        self.handler._after_delivered=Mock()
        self.ch._strict_handler=self.handler
        self.ch._pending_operator='login';self.ch._pending_queue='owned-account-queue'
        self.runtime=Runtime();self.ch._pending_runtime=self.runtime
        self.ch.set_reply_enabled(True)
        self.run=self.new_run()
        self.queued=[]
        async def enqueue(queue,context): self.queued.append(context);return 'accepted'
        self.message=NS(put_message=enqueue)
    def tearDown(self):
        self.ch._stop_pending_run()
        if self.ch._claim_gate: self.ch._claim_gate.dispose()
        for buf in self.ch._pdd_reply_buffers.values():
            task=buf.get('task')
            if task: task.cancel()
        self.db.dispose();self.tmp.cleanup()
    def new_run(self):
        ch=self.ch
        run=dict(owner=ch._owner_scope(),handler=self.handler,engine=self.handler.engine,
            generation=ch._strict_generation,mws=ch.ws,titan=ch.titan_ws,
            mws_epoch=ch._strict_mws_epoch,titan_epoch=ch._strict_titan_epoch)
        ch._pending_run=run
        return run
    def context(self,mid='100',type=ContextType.TEXT):
        return Context.create_pinduoduo_context(content='synthetic question',msg_id=mid,from_user='user',
            from_uid='buyer',to_user='mall_cs',to_uid='shop',shop_id='shop',user_id='operator',
            user_msg_type=type,channel_type=ChannelType.PINDUODUO)
    def event(self,context):
        return WebSocketSource().to_event(shop_id='shop',buyer_id='buyer',message_id=context.kwargs.msg_id,
            content=context.content,sender='buyer',timestamp=None)
    def proof(self,mid='100',buyer='buyer'):
        now=time.monotonic()
        ref=PddPendingReference('shop','operator','login',buyer,mid,'synthetic question',100,
            self.ch._strict_generation,now)
        return ref,FreshPddPendingProof(ref,now-.1,now,self.ch._strict_receipt_serial,1,now+10)
    def row(self,mid='100'):
        with self.sessions() as s:
            row=s.execute(select(MessageInbox.__table__).where(MessageInbox.platform_message_id==mid)).mappings().one_or_none()
            return dict(row) if row else None
    async def admit(self,ref,proof):
        with patch.dict(sys.modules,{'Message':self.message}):
            return await self.ch._admit_pending(ref,proof,self.run)
    async def insert(self,context,live=False):
        stamp=self.ch._reception_capture_frame('titan',self.ch.titan_ws) if live else None
        async def do(): return self.ch._reception_insert_event(self.event(context),context)
        return await self.ch._reception_bind_receipt(do(),stamp)
    async def test_upstream_hook_is_at_original_persistence_point_and_legacy_fallback_stays(self):
        fn=next(n for n in ast.walk(ast.parse(source)) if isinstance(n,ast.AsyncFunctionDef) and n.name=='_process_websocket_message')
        code=ast.unparse(fn)
        self.assertIn("getattr(self, '_reception_insert_event', None)",code)
        self.assertIn('admission = ingress(event, context)',code)
        self.assertIn('admission is NotImplemented',code)
        self.assertIn('created = admission is True',code)
        self.assertIn('_, created = persist_message_event(event)',code)
        self.assertLess(code.index('admission = ingress'),code.index('ChatRecordService().add_record'))
    async def test_live_insert_winner_queues_but_duplicate_is_never_upserted(self):
        item=self.context();self.assertTrue(await self.insert(item,live=True))
        self.assertEqual(self.row()['reply_status'],QUEUED)
        before=self.row();self.assertFalse(await self.insert(self.context(),live=True));self.assertEqual(before,self.row())
        self.assertTrue(self.ch._source_admitted(item,('100',)))
    async def test_unarmed_text_is_new_baseline_and_cannot_later_become_live(self):
        item=self.context();self.assertTrue(await self.insert(item))
        self.assertEqual(self.row()['reply_status'],BASELINE)
        stamp=self.ch._reception_capture_frame('titan',self.ch.titan_ws)
        await self.ch._reception_bind_receipt(self.ch._queue_message_with_debounce('owned-account-queue',item),stamp)
        self.assertEqual(self.ch._pdd_reply_buffers,{})
        self.assertFalse(self.ch._source_admitted(item,('100',)))
        self.assertFalse(await self.insert(self.context(),live=True))
    async def test_new_pending_claim_does_not_mint_physical_receipt_or_latest(self):
        ref,proof=self.proof();watermark=self.ch._strict_receipt_serial
        self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        self.assertEqual(self.row()['reply_status'],GENERATING)
        self.assertEqual(self.row()['conversation_id'],'shop:buyer')
        self.assertIsNone(self.row()['message_timestamp']);self.assertIsNone(ctx.kwargs.timestamp)
        self.assertEqual(self.ch._strict_receipt_serial,watermark)
        self.assertEqual(self.ch._held_receipts(ctx),());self.assertEqual(self.ch._strict_latest,{})
        self.assertTrue(self.ch._source_admitted(ctx,('100',)))
    async def test_current_fresh_proof_can_promote_only_new_version_baseline(self):
        self.assertTrue(await self.insert(self.context()))
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof))
        self.assertEqual(self.row()['reply_status'],GENERATING)
    async def test_old_received_draft_unknown_sent_and_queued_are_all_ineligible(self):
        for i,reply in enumerate((None,DRAFT,RESERVED,'SENT_UNVERIFIED',QUEUED)):
            mid=str(100+i)
            with self.db.begin() as c:
                c.execute(insert(MessageInbox).values(channel='pinduoduo',shop_id='shop',buyer_id='buyer',
                    conversation_id='shop:buyer',platform_message_id=mid,message_content='synthetic question',
                    source='websocket',status='RECEIVED',reply_status=reply,last_error='old ordinary',retry_count=0))
            ref,proof=self.proof(mid)
            before=self.row(mid);self.assertFalse(await self.admit(ref,proof));self.assertEqual(before,self.row(mid))
        self.assertEqual(self.queued,[])
    async def test_live_claim_wins_race_against_pending_same_official_id(self):
        self.assertTrue(await self.insert(self.context(),live=True))
        ref,proof=self.proof();self.assertFalse(await self.admit(ref,proof));self.assertEqual(self.queued,[])
    async def test_watermark_advance_before_admit_and_during_owner_callback_blocks(self):
        ref,proof=self.proof();self.ch._reception_capture_frame('titan',self.ch.titan_ws)
        self.assertFalse(await self.admit(ref,proof));self.assertIsNone(self.row())
        ref,proof=self.proof()
        original=self.ch._pending_owner
        def changed(ch):
            ch._strict_receipt_serial+=1
            return original(ch)
        self.ch._pending_owner=changed
        self.assertFalse(await self.admit(ref,proof));self.assertIsNone(self.row())
    async def test_pending_runs_original_engine_jve_unique_sender_with_presend_reproof(self):
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        _,fresh=self.proof();fresh=replace(fresh,reference=ref)
        self.runtime.result=PddPendingTailObservation('VERIFIED','PDD_PENDING_TAIL_VERIFIED',fresh)
        await self.handler.handle(ctx,{})
        self.assertEqual(len(self.jobs),1);self.sender.send_text_ticket.assert_called_once()
        self.assertEqual(self.row()['reply_status'],'VERIFIED')
        self.assertEqual(self.handler._latest_local,{})
        self.assertEqual(self.ch._pending_contexts,{})
    async def test_presend_unknown_does_not_send_and_retains_manual_draft(self):
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        self.runtime.result=PddPendingTailObservation('UNKNOWN','PDD_PENDING_TAIL_UNVERIFIED')
        await self.handler.handle(ctx,{})
        self.sender.send_text_ticket.assert_not_called();self.assertEqual(self.row()['reply_status'],DRAFT)
        self.assertEqual(self.events[-1]['reason'],'PENDING_FRESH_PROOF_UNVERIFIED')
    async def test_jve_hold_is_terminal_and_never_requeued_by_pending(self):
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        self.result=dict(self.result,may_auto_send=False,reason='jev_rejected')
        await self.handler.handle(ctx,{})
        self.sender.send_text_ticket.assert_not_called();self.assertEqual(self.row()['reply_status'],DRAFT)
        self.assertFalse(await self.admit(ref,proof));self.assertEqual(len(self.jobs),1)
    async def check_post_ai_revocation(self, change):
        async def engine(_job):
            self.jobs.append(_job)
            if change=='pause': self.ch.set_reply_enabled(False)
            elif change=='ai': self.active=False
            else: self.worker=object()
            return self.result
        self.handler.engine=engine
        self.run=self.new_run()
        ref,proof=self.proof()
        self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        await self.handler.handle(ctx,{})
        self.assertEqual(len(self.jobs),1)
        self.sender.send_text_ticket.assert_not_called()
    async def test_pause_after_ai_revokes_before_reproof_or_submission(self):
        await self.check_post_ai_revocation('pause')
    async def test_ai_off_after_ai_revokes_before_reproof_or_submission(self):
        await self.check_post_ai_revocation('ai')
    async def test_original_worker_replacement_after_ai_revokes_before_submission(self):
        await self.check_post_ai_revocation('owner')
    async def test_expired_initial_tail_is_refreshed_after_slow_ai_before_unique_send(self):
        async def engine(job):
            self.jobs.append(job)
            record=self.ch._pending_record(self.queued[0])
            # Represent an LLM outliving the original 12-second proof lease;
            # no real sleep or weakened clock/production deadline is needed.
            record['proof']=replace(record['proof'],expires_at=time.monotonic()-.01)
            self.assertFalse(self.ch._pending_proof_current(record))
            self.assertTrue(self.ch._pending_current(record['run']))
            return self.result
        self.handler.engine=engine;self.run=self.new_run()
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof))
        _,fresh=self.proof();fresh=replace(fresh,reference=ref)
        self.runtime.result=PddPendingTailObservation('VERIFIED','PDD_PENDING_TAIL_VERIFIED',fresh)
        await self.handler.handle(self.queued[0],{})
        self.sender.send_text_ticket.assert_called_once()
        self.assertEqual(self.row()['reply_status'],'VERIFIED')
    async def check_last_sender_guard(self, mode):
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        _,fresh=self.proof();fresh=replace(fresh,reference=ref)
        self.runtime.result=PddPendingTailObservation('VERIFIED','PDD_PENDING_TAIL_VERIFIED',fresh)
        original=self.handler.sender_factory
        def factory(*args):
            record=self.ch._pending_record(ctx)
            if mode=='watermark': self.ch._strict_receipt_serial+=1
            else: record['proof']=replace(record['proof'],expires_at=time.monotonic()-.01)
            return original(*args)
        self.handler.sender_factory=factory
        await self.handler.handle(ctx,{})
        self.sender.send_text_ticket.assert_not_called()
        self.assertEqual(self.row()['reply_status'],RESERVED)
        self.assertTrue(self.ch.reception_metadata()['unverified_dispatch'])
    async def test_last_sender_guard_blocks_new_physical_frame_after_reproof(self):
        await self.check_last_sender_guard('watermark')
    async def test_last_sender_guard_blocks_expired_refreshed_proof(self):
        await self.check_last_sender_guard('expired')
    async def test_original_worker_setup_starts_periodic_runtime_without_new_frame(self):
        self.ch._pending_run=None
        self.ch._pending_runtime=None
        self.ch._pending_runtime_factory=Runtime
        self.ch._strict_engine_factory=lambda:self.handler.engine
        self.ch._pending_discovery=NS(read_once=Mock(side_effect=AssertionError('no IO')))
        self.ch._pending_tail=NS(read_once=Mock(side_effect=AssertionError('no IO')))
        consumer=NS(add_handler=Mock())
        async def start(_queue): return None
        msg=NS(queue_manager=NS(recreate_queue=Mock()),message_consumer_manager=NS(
            get_consumer=lambda _:None,create_consumer=lambda *_args,**_kw:consumer,start_consumer=start))
        with patch.dict(sys.modules,{'Message':msg}):
            await self.ch._setup_message_consumer('owned-account-queue')
        self.ch._pending_run=None
        await asyncio.sleep(0)
        self.assertIsNotNone(self.ch._pending_monitor_task)
        self.assertEqual(len(self.ch._pending_runtime.arms),1)
        callbacks=self.ch._pending_runtime.callbacks
        self.assertTrue(callbacks['is_current'](self.ch._pending_run))
        self.assertEqual(self.ch._strict_receipt_serial,0)
        self.ch._pending_monitor_task.cancel()
        await asyncio.gather(self.ch._pending_monitor_task,return_exceptions=True)
    async def test_new_generation_old_context_cannot_be_whitened(self):
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        self.ch.set_reply_enabled(False);self.ch.set_reply_enabled(True);self.run=self.new_run()
        self.assertFalse(self.ch._source_admitted(ctx,('100',)))
        await self.handler.handle(ctx,{})
        self.assertEqual(self.jobs,[]);self.sender.send_text_ticket.assert_not_called()
    async def test_actual_pending_io_busy_prevents_same_worker_recovery_idle(self):
        self.runtime.io=True
        self.assertFalse(self.ch.recovery_snapshot()['idle'])
        self.assertFalse(self.ch.reception_metadata()['in_flight'])
        self.runtime.io=False;self.assertTrue(self.ch.recovery_snapshot()['idle'])
    async def test_mixed_card_and_text_keep_context_but_only_text_claims_generate(self):
        card=self.context('99',ContextType.GOODS_CARD);card.content='{"goods_id":"synthetic"}'
        text=self.context('100')
        for item in (card,text): self.assertTrue(await self.insert(item,live=True))
        merged=self.ch._merge_contexts_for_queue(('q','shop','operator','buyer'),[card,text])
        self.assertIn('synthetic',merged.content)
        self.assertEqual(merged.kwargs.inbox_message_ids,['100'])
        self.assertEqual(self.row('99')['reply_status'],CANCELLED)
        self.assertTrue(self.ch._source_admitted(merged,('100',)))
        self.assertEqual(self.ch._claim_write(merged,'shop','PROCESSING'),1)
        self.assertEqual(self.row()['reply_status'],GENERATING)
    async def live_buffer(self, context):
        stamp=self.ch._reception_capture_frame('titan',self.ch.titan_ws)
        async def receive():
            self.assertTrue(self.ch._reception_insert_event(self.event(context),context))
            await self.ch._queue_message_with_debounce('owned-account-queue',context)
        await self.ch._reception_bind_receipt(receive(),stamp)
    async def text_then_card(self):
        text=self.context('100');card=self.context('101',ContextType.GOODS_CARD)
        card.content='{"goods_id":"synthetic-new"}'
        await self.live_buffer(text);await self.live_buffer(card)
        key=self.ch._conversation_key('owned-account-queue',text)
        buf=self.ch._pdd_reply_buffers.pop(key)
        buf['task'].cancel()
        self.assertEqual(buf['contexts'],[text,card])
        return self.ch._merge_contexts_for_queue(key,buf['contexts'])
    async def test_text_then_new_card_uses_original_cohort_recency_with_text_only_claim(self):
        merged=await self.text_then_card()
        self.assertEqual(self.ch._latest_received('buyer'),'101')
        self.assertEqual(merged.kwargs.inbox_message_ids,['100'])
        self.assertTrue(self.ch._candidate_latest(merged,'buyer','100'))
        await self.handler.handle(merged,{})
        self.assertEqual(len(self.jobs),1)
        self.sender.send_text_ticket.assert_called_once()
        self.assertEqual(self.row()['reply_status'],'VERIFIED')
        self.assertEqual(self.row('101')['reply_status'],CANCELLED)
    async def test_new_card_outside_original_cohort_invalidates_prior_candidate(self):
        merged=await self.text_then_card()
        newer=self.context('102',ContextType.GOODS_CARD);newer.content='{"goods_id":"synthetic-next"}'
        await self.live_buffer(newer)
        self.assertFalse(self.ch._candidate_latest(merged,'buyer','100'))
        await self.handler.handle(merged,{})
        self.assertEqual(self.jobs,[]);self.sender.send_text_ticket.assert_not_called()
        self.assertEqual(self.row()['reply_status'],DRAFT)
    async def test_old_direct_strict_constructor_explicitly_selects_legacy_ingress_fallback(self):
        self.ch._claim_sessions=None
        self.assertIs(self.ch._reception_insert_event(self.event(self.context()),self.context()),NotImplemented)
    async def test_queued_pending_watermark_change_is_refreshed_before_ai_and_again_before_send(self):
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        self.ch._strict_receipt_serial+=1
        _,fresh=self.proof();fresh=replace(fresh,reference=ref)
        self.runtime.result=PddPendingTailObservation('VERIFIED','PDD_PENDING_TAIL_VERIFIED',fresh)
        await self.handler.handle(ctx,{})
        self.assertEqual(len(self.runtime.reads),2)
        self.assertEqual(len(self.jobs),1);self.sender.send_text_ticket.assert_called_once()
    async def test_concurrent_same_context_cannot_remove_first_refresh_or_generate_twice(self):
        ref,proof=self.proof();self.assertTrue(await self.admit(ref,proof));ctx=self.queued[0]
        self.ch._strict_receipt_serial+=1
        _,fresh=self.proof();fresh=replace(fresh,reference=ref)
        entered,release=asyncio.Event(),asyncio.Event()
        async def verify(_ref,_run):
            self.runtime.reads.append((_ref,_run));entered.set();await release.wait()
            return PddPendingTailObservation('VERIFIED','PDD_PENDING_TAIL_VERIFIED',fresh)
        self.runtime.reverify=verify
        first=asyncio.create_task(self.handler.handle(ctx,{}))
        await asyncio.wait_for(entered.wait(),1)
        await self.handler.handle(ctx,{})
        self.assertIsNotNone(self.ch._pending_record(ctx))
        release.set();await first
        self.assertEqual(len(self.jobs),1);self.sender.send_text_ticket.assert_called_once()
    async def test_queue_failure_cancels_only_new_claim_and_does_not_leave_generation_owned(self):
        async def failed(*_args): raise RuntimeError('synthetic queue unavailable')
        self.message.put_message=failed
        ref,proof=self.proof()
        with self.assertRaises(RuntimeError): await self.admit(ref,proof)
        self.assertEqual(self.row()['reply_status'],CANCELLED)
        self.assertEqual(self.ch._pending_contexts,{})
        self.sender.send_text_ticket.assert_not_called()
    async def test_invalid_fresh_proof_schema_cannot_claim_even_a_new_message(self):
        ref,proof=self.proof()
        for broken in (replace(proof,expires_at=proof.started_at+1000),
                       replace(proof,receipt_watermark=True),replace(proof,history_message_count=True),
                       replace(proof,observed_at=float('nan'))):
            self.assertFalse(await self.admit(ref,broken))
        self.assertIsNone(self.row());self.assertEqual(self.queued,[])
    async def test_adapter_six_owner_callback_rechecks_reentrant_registry_replacement_without_qt(self):
        from core.reception_pdd_legacy import PddLegacyReceptionAdapter
        binding=('pinduoduo','shop','operator')
        session=dict(platform='pinduoduo',legacy_account=dict(channel_name='pinduoduo',shop_id='shop',user_id='operator'))
        thread=NS(channel=self.ch,isRunning=Mock(side_effect=AssertionError('Qt forbidden')))
        account=dict(channel_name='pinduoduo',shop_id='shop',user_id='operator',username='login')
        manager=NS(get_thread=lambda _:thread)
        registry=NS(get=lambda _:session)
        adapter=PddLegacyReceptionAdapter(registry,manager=manager,account_loader=lambda:[],account_flags_writer=Mock())
        record=dict(account=account,thread=thread,generation=7)
        adapter._records['session']=record
        self.assertIs(adapter._worker_owner('session',binding,7,self.ch)[0],record)
        reads=0
        def replace_record(_sid):
            nonlocal reads
            reads+=1
            if reads==2: adapter._records['session']=dict(record)
            return session
        registry.get=replace_record
        self.assertIsNone(adapter._worker_owner('session',binding,7,self.ch))
        thread.isRunning.assert_not_called()
    async def test_default_factory_injects_original_session_and_pure_six_owner_guard(self):
        code=(ROOT/'core/reception_pdd_legacy.py').read_text('utf-8')
        tree=ast.parse(code)
        fn=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='factory')
        built=next(n for n in ast.walk(fn) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='StrictPddReceptionChannel')
        self.assertEqual({k.arg for k in built.keywords}, {'session_id','reply_policy','claim_session_factory','pending_owner','confirmed_delivery'})
        guard=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='_worker_owner')
        self.assertNotIn('isRunning',ast.unparse(guard));self.assertNotIn('recovery_snapshot',ast.unparse(guard))

if __name__=='__main__': unittest.main()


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
