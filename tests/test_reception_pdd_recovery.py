"""Pure production AST/bridge tests; no Qt, platform, database or real sender."""
import ast
import asyncio
from contextvars import ContextVar
import importlib.util
from pathlib import Path
import sys
import threading
from types import SimpleNamespace as NS
import unittest
import weakref

from tests.test_reception_fleet_reconnect import Coordinator, Registry

ROOT = Path(__file__).resolve().parents[1]
MODE = 'pdd_native_strict_v1'
STATE = NS(CONNECTED='connected', ERROR='error', DISCONNECTED='disconnected', RECONNECTING='reconnecting')


class Context:
    def __init__(self, mid='message-A', buyer='buyer-A'):
        self.kwargs = NS(msg_id=mid, inbox_message_ids=None, from_uid=buyer,
            shop_id='shop-A', user_id='operator-A', from_user='user', to_user='mall_cs', to_uid='shop-A')


class Socket:
    closed = False


class Base:
    def __init__(self, *, status_manager, **_):
        self.status_manager = status_manager
        self.ws = self.titan_ws = None
        self._pdd_reply_buffers = {}
    def _is_ws_closed(self, socket):
        return socket.closed
    @staticmethod
    def _conversation_key(queue, context):
        return queue, context.kwargs.from_uid
    async def _queue_message_with_debounce(self, queue, context):
        buf = self._pdd_reply_buffers.setdefault(self._conversation_key(queue, context),
            {'contexts': [], 'task': NS(done=lambda: True)})
        buf['contexts'].append(context)
    def _merge_contexts_for_queue(self, key, contexts):
        result = Context(contexts[-1].kwargs.msg_id)
        result.kwargs.inbox_message_ids = [c.kwargs.msg_id for c in contexts]
        return result


tree = ast.parse((ROOT / 'core/reception_pdd_engine.py').read_text('utf-8'))
parts = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in
         {'_identifier', '_official_message_ids'} or isinstance(n, ast.ClassDef) and n.name == 'StrictPddReceptionChannel']
scope = {'PDDChannel': Base, 'MODE': MODE, 'threading': threading, 'asyncio': asyncio,
    'ContextVar': ContextVar, 'weakref': weakref, 'ConnectionState': STATE,
    'ReceptionReplyEngine': lambda: object()}
exec(compile(ast.fix_missing_locations(ast.Module(body=parts, type_ignores=[])), 'pdd-channel-pure', 'exec'), scope)
Channel = scope['StrictPddReceptionChannel']
spec = importlib.util.spec_from_file_location('_pdd_recovery_bridge', ROOT / 'core/reception_pdd_legacy.py')
bridge = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = bridge
spec.loader.exec_module(bridge)


def channel():
    status = NS(state=STATE.CONNECTED, titan_state='AUTH_OK', last_error='')
    ch = Channel('shop-A', 'operator-A', session_id='a', status_manager=NS(get_status=lambda *_: status))
    ch.ws = Socket()
    ch._strict_ack = True
    ch._strict_mws_socket, ch._strict_mws_epoch = ch.ws, 1
    ch._strict_receipt_enforced = True
    ch._strict_handler = NS(engine=object(), _processing=set(), _in_flight=False,
        _reserved_message=None, _submission_done=NS(is_set=lambda: True))
    ch.titan_ws = Socket()
    ch._reception_titan_authenticated(ch.titan_ws)
    return ch, status


class Manager:
    def __init__(self):
        self.threads, self.starts = {}, 0
    def get_thread(self, account):
        return self.threads.get(tuple(account[k] for k in ('channel_name', 'shop_id', 'user_id')))
    def start_auto_reply(self, account, *, channel_factory, mode):
        self.starts += 1
        self.threads[tuple(account[k] for k in ('channel_name', 'shop_id', 'user_id'))] = NS(
            channel=channel_factory(), reception_mode=mode, isRunning=lambda: True)
        return True


class Harness:
    def __init__(self):
        self.now = 0.0
        self.reference = {'channel_name': 'pinduoduo', 'shop_id': 'shop-A', 'user_id': 'operator-A', 'username': 'Synthetic'}
        self.registry = Registry([{'session_id': 'a', 'platform': 'pinduoduo',
            'legacy_account': dict(self.reference), 'identity_verified': True,
            'shop_id': 'shop-A', 'user_id': 'operator-A', 'auto_reply_enabled': False, 'ai_enabled': False}])
        self.ch, self.status = channel()
        self.manager, self.writes, self.write_hook = Manager(), [], None
        self.adapter = bridge.PddLegacyReceptionAdapter(self.registry, manager=self.manager,
            account_loader=lambda: [self.reference], account_flags_writer=self.flags,
            channel_factory=lambda *_: self.ch)
        self.host = NS(registry=self.registry, _disposed=False, _deleting_sessions=set(),
            browsers={}, account_states={'a': 'unverified'},
            auto_controller=NS(core=NS(store_guarded=lambda *_: False)))
        self.c = Coordinator(self.host, pdd_adapter=self.adapter, clock=lambda: self.now,
            timeout=5.0, autostart=False)
        # The coordinator now builds its own PinduoduoFleetAdapter; inject the
        # shared legacy adapter into both platform slots so these recovery tests
        # keep driving the legacy backend path directly.
        self.c.adapters["douyin"] = self.adapter
        self.c.adapters["pinduoduo"] = self.adapter
        self.c.fleet.adapters["douyin"] = self.adapter
        self.c.fleet.adapters["pinduoduo"] = self.adapter
    def flags(self, *_args, **fields):
        self.writes.append(fields)
        if self.write_hook:
            self.write_hook(fields)
        return True
    def start(self):
        return self.c.start(['a'])['stores']['a']
    def loss(self, reason='stream_ended'):
        old = self.ch.titan_ws
        old.closed = True
        self.ch._reception_titan_retired(old, reason)
        self.ch.titan_ws = None
        return old
    def fresh(self):
        self.ch.titan_ws = Socket()
        self.status.titan_state = 'AUTH_OK'
        self.ch._reception_titan_authenticated(self.ch.titan_ws)
    def state(self):
        return self.c.store_metadata('a')


class PddRecoveryTests(unittest.TestCase):
    def test_saved_preferences_default_off_no_worker(self):
        h = Harness()
        h.registry.records['a'].update(auto_reply_enabled=True, ai_enabled=True)
        h.c.tick()
        self.assertFalse(h.c.desired('a'))
        self.assertEqual(h.manager.starts, 0)

    def test_same_worker_fresh_titan_auth_recovers_without_browser(self):
        h = Harness()
        self.assertEqual(h.start()['phase'], 'RUNNING')
        worker = h.manager.get_thread(h.reference)
        h.loss(); h.c.tick()
        self.assertTrue(h.state()['reconnecting'])
        self.assertFalse(h.state()['enabled'])
        h.fresh(); h.c.tick()
        self.assertEqual(h.state()['phase'], 'RUNNING')
        self.assertIs(worker, h.manager.get_thread(h.reference))
        self.assertEqual(h.manager.starts, 1)
        self.assertEqual(h.host.account_states['a'], 'unverified')

    def test_jve_hold_does_not_pause_or_reopen_candidate(self):
        h = Harness(); h.start()
        h.ch._record_strict_event(phase='HELD', reason='jev_rejected', draft_available=True)
        h.c.tick()
        self.assertEqual(h.state()['phase'], 'RUNNING')
        h.loss(); h.c.tick(); h.fresh(); h.c.tick()
        self.assertEqual(h.state()['phase'], 'RUNNING')
        self.assertEqual(h.adapter.metadata('a')['last_reply_reason'], 'jev_rejected')

    def test_pause_ai_off_delete_or_canonical_change_revoke_intent(self):
        for action in ('pause', 'ai', 'delete', 'canonical'):
            with self.subTest(action=action):
                h = Harness(); h.start(); h.loss(); h.c.tick()
                if action == 'pause': h.c.pause(['a'])
                elif action == 'ai': h.registry.records['a']['ai_enabled'] = False
                elif action == 'delete': h.host._deleting_sessions.add('a')
                else: h.registry.records['a']['legacy_account'] = dict(h.reference, shop_id='other')
                h.fresh(); h.c.tick()
                self.assertFalse(h.c.desired('a'))
                self.assertFalse(h.ch._strict_enabled)

    def test_worker_channel_or_engine_replacement_is_never_adopted(self):
        for action in ('worker', 'channel', 'engine'):
            with self.subTest(action=action):
                h = Harness(); h.start(); h.loss(); h.c.tick()
                worker = h.manager.get_thread(h.reference)
                if action == 'worker': h.manager.threads[tuple(h.reference[k] for k in ('channel_name','shop_id','user_id'))] = NS(channel=h.ch, reception_mode=MODE, isRunning=lambda: True)
                elif action == 'channel': worker.channel = channel()[0]
                else: h.ch._strict_handler.engine = object()
                h.fresh(); h.c.tick()
                self.assertFalse(h.c.desired('a'))
                self.assertEqual(h.manager.starts, 1)

    def test_mws_new_auth_or_new_socket_is_not_titan_recovery(self):
        for action in ('epoch', 'socket', 'ack'):
            with self.subTest(action=action):
                h = Harness(); h.start(); h.loss(); h.c.tick(); h.fresh()
                if action == 'epoch': h.ch._strict_mws_epoch += 1
                elif action == 'socket': h.ch.ws = Socket()
                else: h.ch._strict_ack = False
                h.c.tick()
                self.assertFalse(h.c.desired('a'))
                self.assertFalse(h.ch._strict_enabled)

    def test_auth_or_unknown_retirement_never_recovers(self):
        for reason in ('auth_failed', 'auth_timeout', 'InvalidStatusCode', 'unclassified'):
            with self.subTest(reason=reason):
                h = Harness(); h.start(); h.loss(reason); h.fresh(); h.c.tick()
                self.assertFalse(h.c.desired('a'))
                self.assertFalse(h.ch._strict_enabled)

    def test_unknown_send_or_inflight_during_loss_revokes(self):
        for field in ('unverified_dispatch', 'in_flight'):
            with self.subTest(field=field):
                h = Harness(); h.start(); h.loss(); h.ch._strict_event[field] = True
                h.fresh(); h.c.tick()
                self.assertFalse(h.c.desired('a'))
                self.assertFalse(h.ch._strict_enabled)

    def test_healthy_inflight_is_not_a_source_recovery(self):
        h = Harness(); h.start()
        h.ch._strict_event['in_flight'] = True
        h.c.tick()
        self.assertTrue(h.c.desired('a'))
        self.assertEqual(h.state()['phase'], 'RUNNING')

    def test_idle_and_retired_socket_cleanup_required(self):
        h = Harness(); h.start(); old = h.loss(); h.c.tick(); h.fresh()
        old.closed = False
        h.c.tick(); self.assertFalse(h.ch._strict_enabled)
        old.closed = True; h.ch._strict_handler._processing.add('old-job')
        h.c.tick(); self.assertFalse(h.ch._strict_enabled)
        h.ch._strict_handler._processing.clear(); h.c.tick()
        self.assertEqual(h.state()['phase'], 'RUNNING')

    def test_no_fresh_own_auth_wait_is_bounded(self):
        h = Harness(); h.start(); h.loss(); h.c.tick()
        h.now = 6; h.c.tick()
        self.assertFalse(h.c.desired('a'))
        self.assertFalse(h.ch._strict_enabled)

    def test_late_old_socket_retirement_cannot_stop_replacement(self):
        h = Harness(); h.start(); old = h.loss(); h.c.tick(); h.fresh(); h.c.tick()
        sequence = h.ch._strict_loss_seq
        h.ch._reception_titan_retired(old, 'auth_failed')
        h.c.tick()
        self.assertEqual(h.ch._strict_loss_seq, sequence)
        self.assertEqual(h.state()['phase'], 'RUNNING')

    def test_pause_inside_db_enable_cannot_rearm(self):
        h = Harness(); h.start(); h.loss(); h.c.tick(); h.fresh()
        h.write_hook = lambda fields: h.c.pause(['a']) if fields.get('auto_reply_enabled') is True else None
        h.c.tick()
        self.assertFalse(h.c.desired('a'))
        self.assertFalse(h.ch._strict_enabled)

    def test_old_iteration_cannot_cancel_reentrant_new_intent(self):
        h = Harness(); h.start(); old = h.c._pdd_intents['a']
        new = dict(old, desired=True)
        h.c._pdd_intents['a'] = new
        h.c._reject_pdd('a', 'RECOVERY_CAUSE_REJECTED', old)
        self.assertIs(h.c._pdd_intents['a'], new)
        self.assertTrue(new['desired'])

    def test_snapshot_callback_pause_is_fenced(self):
        h = Harness(); h.start(); h.loss(); h.c.tick(); h.fresh()
        original = h.adapter.recovery_snapshot
        def snapshot(sid):
            h.adapter.recovery_snapshot = original
            h.c.pause([sid])
            return original(sid)
        h.adapter.recovery_snapshot = snapshot
        h.c.tick()
        self.assertFalse(h.c.desired('a'))
        self.assertFalse(h.ch._strict_enabled)

    def test_loss_cause_may_arrive_after_readiness_drop_but_not_be_guessed(self):
        for cause_arrives in (True, False):
            with self.subTest(cause_arrives=cause_arrives):
                h = Harness(); h.start(); old = h.ch.titan_ws; old.closed = True
                h.c.tick()
                self.assertTrue(h.c.desired('a'))
                self.assertEqual(h.state()['recovery_phase'], 'WAIT_PROOF')
                if cause_arrives:
                    h.ch._reception_titan_retired(old, 'stream_ended'); h.ch.titan_ws = None
                    h.fresh(); h.c.tick()
                    self.assertEqual(h.state()['phase'], 'RUNNING')
                else:
                    h.now += h.c.timeout
                    h.c.tick()
                    self.assertFalse(h.c.desired('a'))
                    self.assertEqual(h.state()['recovery_reason'], 'RECOVERY_CAUSE_REJECTED')


if __name__ == '__main__':
    unittest.main()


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
