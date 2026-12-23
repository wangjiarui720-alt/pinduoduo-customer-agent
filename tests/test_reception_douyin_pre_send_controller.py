"""Exercise the actual Qt controller across the owned transport callback."""
import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ui.reception_auto_reply import OwnedPageTransport
from tests.test_native_auto_reply import QueuedCommitPage
from tests.test_reception_douyin_pre_send_proof import READY
from tests import test_reception_continuous_reply as continuous
from tests import test_reception_douyin_sdk_send as sdk_contract

NONCE = '0123456789abcdef0123456789abcdef'


class DelegatingTransport(OwnedPageTransport):
    def __init__(self, fake): super().__init__(); self.fake = fake
    def snapshot(self, page, session, profile, callback):
        return self.fake.snapshot(page, session, profile, callback)


class ControllerProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): continuous.ReceptionContinuousReplyTests.setUpClass()

    def setUp(self):
        self.fx = continuous.ReceptionContinuousReplyTests('test_transport_diagnostic_is_logged_without_customer_content')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.page = QueuedCommitPage()
        self.fx.host.browsers[self.fx.sid].view.owned_page = self.page
        self.fx.controller.transport = DelegatingTransport(self.fx.transport)

    def dispatch(self, nonce, *, replace_page=False, result=None):
        f = self.fx
        f.arm_baseline()
        raw = f.generate(0)
        with patch('ui.reception_auto_reply.uuid.uuid4', return_value=SimpleNamespace(hex=NONCE)), \
             patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-sdk'), \
             patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight'):
            f.transport.respond(f.sid, raw)
            self.assertEqual(self.page.calls, ['synthetic-preflight'])
            self.page.respond('synthetic-preflight', dict(READY))
        self.assertEqual(self.page.calls, ['synthetic-preflight', 'synthetic-sdk'])
        if replace_page:
            f.host.browsers[f.sid].view.owned_page = object()
        if callable(result):
            result = result(raw)
        self.page.respond('synthetic-sdk', result or {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
            'dispatch_nonce': nonce, 'side_effect_started': False, 'diagnostics': ['SDK_SEND_CONTEXT_CHANGED']})
        return f.core.status_for(f.core._latest[f.sid])

    def test_renderer_preservice_result_stays_unknown_even_with_matching_nonce(self):
        self.assertEqual(self.dispatch(NONCE), 'SENT_UNVERIFIED')
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    @staticmethod
    def initialization_race(raw):
        return {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
                'diagnostics': ['SDK_INITIALIZATION_PENDING'], 'dispatch_nonce': NONCE,
                'before_sdk_call': {**raw['identity'], 'document_epoch': raw['baseline']['document_epoch'],
                                    'source_message_id': raw['latest_inbound']['message_id']}}

    def test_initialization_race_certifies_only_this_unsent_reservation(self):
        from core.reception_douyin_attempts import DouyinAttemptStore
        f = self.fx
        store = f.controller._douyin_attempt_store = DouyinAttemptStore(f.core._ledger.path)
        self.assertEqual(self.dispatch(NONCE, result=self.initialization_race), 'CANCELLED')
        self.assertFalse(f.controller.has_unverified_dispatch(f.sid))
        self.assertEqual(store.list_unresolved(), ())
        source = f.core._latest[f.sid]
        self.assertTrue(f.core._ledger.verified_not_sent_douyin_source(
            source.shop_id, source.operator_id, source.conversation_id, source.message_id))
        from core.reception_auto_reply import _message_key
        retry_key = _message_key(source)
        self.assertTrue(f.core._ledger.claim_owned(retry_key, '1' * 32, pending=True, retry_verified_not_sent=True))
        self.assertFalse(f.core._ledger.claim_owned(retry_key, '2' * 32, pending=True, retry_verified_not_sent=True))

    def test_initialization_receipt_from_replaced_page_remains_unknown(self):
        self.assertEqual(self.dispatch(NONCE, replace_page=True, result=self.initialization_race), 'SENT_UNVERIFIED')

    def test_foreign_nonce_remains_unknown(self):
        self.assertEqual(self.dispatch('f' * 32), 'SENT_UNVERIFIED')
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    def test_captured_model_change_trace_identifies_the_reservation_and_dispatch_stage(self):
        f = self.fx
        store = f.controller._douyin_attempt_store = Mock()
        rejection = {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
                     'diagnostics': ['SDK_SEND_CONTEXT_CHANGED'],
                     'context_stage': 'BEFORE_DISCOVERY', 'context_detail': 'MODEL_CHANGED'}
        with patch.object(f.controller, '_trace') as trace:
            self.assertEqual(self.dispatch(NONCE, result=rejection), 'SENT_UNVERIFIED')
        reservation = store.capture.call_args.args[0]
        digest = hashlib.sha256(reservation.reservation_id.encode('utf-8')).hexdigest()
        trace.assert_any_call('send_transport_result', sid=f.sid[:8], status='BLOCKED',
            code='SDK_SEND_CONTEXT_CHANGED', context_stage='BEFORE_DISCOVERY', context_detail='MODEL_CHANGED',
            attempt_ref=digest, host_stage='DISPATCH_AUTHORIZED')
        self.assertNotIn(reservation.reservation_id, repr(trace.call_args_list))

    def test_captured_read_only_model_change_records_the_same_binding_without_sending(self):
        f = self.fx
        store = f.controller._douyin_attempt_store = Mock()
        f.arm_baseline()
        raw = f.generate(0)
        with patch.object(f.controller, '_trace') as trace, patch(
                'ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                return_value='synthetic-preflight'):
            f.transport.respond(f.sid, raw)
            self.page.respond('synthetic-preflight', {'status': 'BLOCKED', 'submitted': False,
                'confirmed': False, 'diagnostics': ['SDK_SEND_CONTEXT_CHANGED'],
                'context_stage': 'BEFORE_DISCOVERY', 'context_detail': 'MODEL_CHANGED'})
        self.assertEqual(self.page.calls, ['synthetic-preflight'])
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
        reservation = store.capture.call_args.args[0]
        digest = hashlib.sha256(reservation.reservation_id.encode('utf-8')).hexdigest()
        trace.assert_any_call('send_transport_result', sid=f.sid[:8], status='BLOCKED',
            code='SDK_SEND_CONTEXT_CHANGED', context_stage='BEFORE_DISCOVERY', context_detail='MODEL_CHANGED',
            attempt_ref=digest, host_stage='READ_ONLY')

    def test_same_nonce_from_replaced_page_cannot_clear_unknown(self):
        self.assertEqual(self.dispatch(NONCE, replace_page=True), 'SENT_UNVERIFIED')
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    def test_changed_source_before_dispatch_cancels_without_a_delivery_hold(self):
        f = self.fx
        f.arm_baseline()
        raw = f.generate(0)
        with patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight'), patch('ui.reception_auto_reply.build_send_script') as builder:
            f.transport.respond(f.sid, raw)
            self.page.respond('synthetic-preflight', {'status': 'BLOCKED', 'submitted': False,
                'confirmed': False, 'diagnostics': ['SDK_SEND_CONTEXT_CHANGED'],
                'context_stage': 'BEFORE_DISCOVERY', 'context_detail': 'SOURCE_CHANGED'})
            builder.assert_not_called()
        self.assertEqual(self.page.calls, ['synthetic-preflight'])
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
        self.assertFalse(f.controller.has_unverified_dispatch(f.sid))

    def test_slow_read_only_preflight_keeps_one_send_until_official_echo(self):
        f = self.fx
        transport = f.controller.transport
        transport._sdk_preflight_read_timeout = 30.0
        transport.clock = lambda: f.now
        f.arm_baseline()
        raw = f.generate(0)
        with patch('ui.reception_auto_reply.uuid.uuid4', return_value=SimpleNamespace(hex=NONCE)), \
             patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-sdk') as build, \
             patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight'), \
             patch('ui.reception_auto_reply.QTimer.singleShot'):
            f.transport.respond(f.sid, raw)
            f.now += 9.0  # Real loaded pages can exceed both old 5s/8s windows.
            f.controller.tick()
            self.assertEqual(f.controller._pending[f.sid]['kind'], 'send')
            self.assertTrue(f.controller.dispatch_pending(f.sid))
            build.assert_not_called()
            self.page.respond('synthetic-preflight', dict(READY))
            build.assert_called_once()
            f.now += 3.0
            self.page.respond('synthetic-sdk', {'status': 'SENT_UNVERIFIED',
                'submitted': True, 'confirmed': False, 'diagnostics': ['SDK_SEND_DISPATCHED']})
        self.assertEqual(f.controller._pending[f.sid]['kind'], 'confirm')
        f.messages.append({'message_id': 'official-slow-outbound', 'id_kind': 'platform',
            'direction': 'outbound', 'kind': 'text', 'text': continuous.CANDIDATES[0],
            'conversation_id': 'official-conversation'})
        f.transport.respond(f.sid, f.raw())
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'SENT')
        self.assertEqual(self.page.calls.count('synthetic-sdk'), 1)

    def test_sdk_read_budget_is_bounded_and_does_not_extend_confirmation(self):
        controller = self.fx.controller
        transport = controller.transport
        for value in (float('nan'), float('inf'), True, '30', None):
            transport._sdk_preflight_read_timeout = value
            self.assertEqual(transport._sdk_preflight_read_budget(), 5.0)
        transport._sdk_preflight_read_timeout = 10000
        self.assertEqual(transport._sdk_preflight_read_budget(), 30.0)
        self.assertEqual(controller._request_read_budget({'kind': 'confirm', 'read_budget': 38.0}),
                         controller.js_timeout)
        self.assertEqual(controller._request_read_budget({'kind': 'observe', 'read_budget': 38.0}),
                         controller.js_timeout)

    def test_timeout_before_sdk_is_queued_never_creates_an_unknown_delivery(self):
        f = self.fx
        f.controller.transport._sdk_preflight_read_timeout = 30.0
        f.controller.transport.clock = lambda: f.now
        f.arm_baseline()
        raw = f.generate(0)
        with patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight'), \
             patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-sdk'), \
             patch('ui.reception_auto_reply.QTimer.singleShot'):
            f.transport.respond(f.sid, raw)
            f.now += 38.0
            f.controller.tick()
            self.page.respond('synthetic-preflight', dict(READY))
        self.assertEqual(self.page.calls, ['synthetic-preflight'])
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
        self.assertFalse(f.controller.has_unverified_dispatch(f.sid))

    def test_timeout_after_sdk_is_queued_retains_unknown_delivery_protection(self):
        f = self.fx
        f.controller.transport._sdk_preflight_read_timeout = 30.0
        f.controller.transport.clock = lambda: f.now
        f.arm_baseline()
        raw = f.generate(0)
        with patch('ui.reception_auto_reply.uuid.uuid4', return_value=SimpleNamespace(hex=NONCE)), \
             patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight'), \
             patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-sdk'), \
             patch('ui.reception_auto_reply.QTimer.singleShot'):
            f.transport.respond(f.sid, raw)
            self.page.respond('synthetic-preflight', dict(READY))
        original = f.core._latest[f.sid]
        f.now += 38.0
        f.controller.tick()
        self.page.respond('synthetic-sdk', {'status': 'BLOCKED', 'verified_not_sent': True,
            'submitted': False, 'confirmed': False})
        self.assertEqual(self.page.calls, ['synthetic-preflight', 'synthetic-sdk'])
        self.assertEqual(f.core.status_for(original), 'SENT_UNVERIFIED')
        self.assertTrue(f.controller.has_unverified_dispatch(f.sid))

    def test_injected_legacy_sdk_handler_keeps_committed_delivery_protection(self):
        class CustomSdkTransport(DelegatingTransport):
            def _send_douyin_sdk(self, page, session, profile, expected, text, callback, authorized, dispatch_nonce):
                page.runJavaScript('custom-sdk-send', callback)
        f = self.fx
        f.controller.transport = CustomSdkTransport(f.transport)
        f.arm_baseline()
        raw = f.generate(0)
        f.transport.respond(f.sid, raw)
        original = f.core._latest[f.sid]
        self.assertEqual(self.page.calls, ['custom-sdk-send'])
        f.controller.set_enabled(f.sid, False)
        self.assertEqual(f.core.status_for(original), 'SENT_UNVERIFIED')
        self.assertTrue(f.controller.has_unverified_dispatch(f.sid))

    def test_slow_preflight_rechecks_pause_page_and_deadline_before_any_send(self):
        for change in ('pause', 'page', 'deadline'):
            with self.subTest(change=change):
                # Each case needs its own actual controller and durable ledger.
                case = ControllerProofTests('test_foreign_nonce_remains_unknown')
                case.setUp()
                try:
                    f = case.fx
                    f.controller.transport._sdk_preflight_read_timeout = 30.0
                    f.controller.transport.clock = lambda: f.now
                    f.arm_baseline()
                    raw = f.generate(0)
                    with patch('ui.reception_auto_reply.uuid.uuid4', return_value=SimpleNamespace(hex=NONCE)), \
                         patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-sdk'), \
                         patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                               return_value='synthetic-preflight'), \
                         patch('ui.reception_auto_reply.QTimer.singleShot'):
                        f.transport.respond(f.sid, raw)
                        f.now += 9.0 if change != 'deadline' else 30.0
                        if change == 'pause':
                            f.controller.set_enabled(f.sid, False)
                        elif change == 'page':
                            f.host.browsers[f.sid].view.owned_page = object()
                        case.page.respond('synthetic-preflight', dict(READY))
                    self.assertEqual(case.page.calls, ['synthetic-preflight'])
                    self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
                    self.assertFalse(f.controller.has_unverified_dispatch(f.sid))
                finally:
                    case.doCleanups()

    def test_failed_sdk_initialization_before_dispatch_creates_no_delivery_hold(self):
        f = self.fx
        f.arm_baseline()
        raw = f.generate(0)
        with patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight'), patch('ui.reception_auto_reply.build_send_script') as builder:
            f.transport.respond(f.sid, raw)
            self.page.respond('synthetic-preflight', {'status': 'BLOCKED', 'submitted': False,
                'confirmed': False, 'diagnostics': ['SDK_HISTORY_INITIALIZATION_FAILED']})
            builder.assert_not_called()
        self.assertEqual(self.page.calls, ['synthetic-preflight'])
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
        self.assertFalse(f.controller.has_unverified_dispatch(f.sid))

    def test_initializing_sdk_is_rejected_before_queuing_a_send_script(self):
        f = self.fx
        f.arm_baseline()
        raw = f.generate(0)
        with patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight'), patch('ui.reception_auto_reply.build_send_script') as builder:
            f.transport.respond(f.sid, raw)
            self.page.respond('synthetic-preflight', {'status': 'BLOCKED', 'submitted': False,
                'confirmed': False, 'diagnostics': ['SDK_INITIALIZATION_PENDING']})
            builder.assert_not_called()
        self.assertEqual(self.page.calls, ['synthetic-preflight'])
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
        self.assertFalse(f.controller.has_unverified_dispatch(f.sid))
        self.assertIn('仍在初始化，本轮未发送', f.statuses[-1][2])

    def test_sdk_pending_promise_and_slow_read_keep_the_original_send_until_official_echo(self):
        f = self.fx
        controller = f.controller
        browser = f.host.browsers[f.sid]
        browser.reload = Mock()
        submitted = {'status': 'SENT_UNVERIFIED', 'submitted': True, 'confirmed': False,
                     'diagnostics': ['SDK_SEND_DISPATCHED']}
        pending = {**submitted, 'diagnostics': ['SDK_SEND_NONCE_ALREADY_CONSUMED'],
                   'sdk_outcome': 'pending'}
        with patch('ui.reception_auto_reply.QTimer.singleShot') as calls, \
             patch('ui.reception_auto_reply.build_sdk_send_outcome_script', return_value='read-outcome'):
            self.assertEqual(self.dispatch(NONCE, result=submitted), 'SENT_UNVERIFIED')
            state = controller._sends[f.sid]
            probes = [c.args for c in calls.call_args_list if c.args[0] in (4000, 9000)]
            self.assertEqual([delay for delay, _ in probes], [4000, 9000])
            for delay, callback in probes:
                f.now = state['confirmation_started'] + delay / 1000
                callback()
                self.page.respond('read-outcome', pending)
        browser.reload.assert_not_called()

        # The first receipt poll never reached the host inside its own window.
        # A subsequent fresh poll can return the original answer at 14 seconds.
        original_poll = controller._pending[f.sid]
        f.now = state['confirmation_started'] + 14.0
        controller.tick()
        self.assertIs(controller._sends[f.sid], state)
        self.assertIsNot(controller._pending[f.sid], original_poll)
        f.messages.append({"message_id": "official-outbound-1", "id_kind": "platform",
            "direction": "outbound", "kind": "text", "text": continuous.CANDIDATES[0],
            "conversation_id": "official-conversation"})
        f.transport.respond(f.sid, f.raw())  # Expired callback cannot settle.
        self.assertIs(controller._sends[f.sid], state)
        f.transport.respond(f.sid, f.raw())
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'SENT')
        self.assertEqual(self.page.calls.count('synthetic-sdk'), 1)

    def test_sdk_late_receipt_callback_can_retry_a_read_but_cannot_extend_the_send_deadline(self):
        f = self.fx
        controller = f.controller
        with patch('ui.reception_auto_reply.QTimer.singleShot'):
            self.dispatch(NONCE, result={'status': 'SENT_UNVERIFIED', 'submitted': True,
                                        'diagnostics': ['SDK_SEND_DISPATCHED']})
        state = controller._sends[f.sid]
        f.now = state['confirmation_started'] + controller.js_timeout
        f.transport.respond(f.sid, f.raw())
        self.assertIs(controller._sends[f.sid], state)
        self.assertNotIn(f.sid, controller._pending)
        controller.tick()
        self.assertEqual(controller._pending[f.sid]['kind'], 'confirm')

        f.now = state['confirmation_started'] + 30.0
        controller.tick()
        self.assertNotIn(f.sid, controller._sends)
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'SENT_UNVERIFIED')
        self.assertTrue(controller.has_unverified_dispatch(f.sid))
        f.transport.respond(f.sid, f.raw())
        self.assertEqual(self.page.calls.count('synthetic-sdk'), 1)

    def test_outcome_probe_is_read_only_and_ignores_invalid_or_late_results(self):
        f = self.fx
        f.arm_baseline()
        controller = f.controller
        state = controller._sends[f.sid] = {'dispatch_nonce': NONCE}
        self.addCleanup(controller._sends.clear)
        dispatch_context = {'browser': f.host.browsers[f.sid], 'page': self.page,
                            'epoch': controller._epochs.get(f.sid)}
        pending = {'status': 'SENT_UNVERIFIED', 'submitted': True, 'confirmed': False,
                   'diagnostics': ['SDK_SEND_NONCE_ALREADY_CONSUMED'], 'sdk_outcome': 'pending'}

        browser = f.host.browsers[f.sid]
        browser.reload = Mock()
        with patch('ui.reception_auto_reply.build_send_script') as build_send, \
             patch('ui.reception_auto_reply.build_sdk_send_outcome_script', return_value='read-outcome') as build_read, \
             patch.object(controller, '_trace') as trace:
            controller._sdk_send_outcome_probe(f.sid, state, dispatch_context)
            self.page.respond('read-outcome', {'sdk_outcome': 'pending'})
            self.assertEqual(trace.call_args.kwargs['outcome'], 'unavailable')
            controller._sdk_send_outcome_probe(f.sid, state, dispatch_context)
            self.page.respond('read-outcome', pending)
            self.assertEqual(trace.call_args.kwargs['outcome'], 'pending')
            controller._sdk_send_outcome_probe(f.sid, state, dispatch_context)
            f.host.browsers[f.sid].view.owned_page = object()
            self.page.respond('read-outcome', pending)
            controller._sdk_send_outcome_probe(f.sid, state, dispatch_context)

            self.assertEqual(build_read.call_count, 3)
            self.assertEqual(trace.call_count, 2)
            build_send.assert_not_called()
            f.host.browsers[f.sid].view.owned_page = self.page
            controller._sdk_send_outcome_probe(f.sid, state, dispatch_context)
            self.page.respond('read-outcome', pending)
            self.assertEqual(trace.call_count, 3)
            self.assertEqual(state, {'dispatch_nonce': NONCE})
            browser.reload.assert_not_called()

    def test_real_synthetic_js_block_remains_unknown_in_owned_qt_controller(self):
        javascript = sdk_contract.DouyinSdkSendTests().run_sender('wrongRoute')['first']
        self.assertEqual(self.dispatch(NONCE, result=javascript), 'SENT_UNVERIFIED')
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    def test_real_context_detail_reaches_trace_without_settling_committed_attempt(self):
        result = sdk_contract.DouyinSdkSendTests().run_sender(
            mutations=[None, None, {"path": "baseline.document_epoch", "value": "private-new-document"}]
        )['first']
        with patch.object(self.fx.controller, '_trace') as trace:
            self.assertEqual(self.dispatch(NONCE, result=result), 'SENT_UNVERIFIED')
        trace.assert_any_call(
            'send_transport_result', sid=self.fx.sid[:8], status='BLOCKED', code='SDK_SEND_CONTEXT_CHANGED',
            context_stage='BEFORE_NONCE', context_detail='DOCUMENT_CHANGED',
        )
        self.assertNotIn('private-new-document', repr(trace.call_args_list))
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    def test_sdk_check_has_run_so_false_result_stays_unknown(self):
        javascript = sdk_contract.DouyinSdkSendTests().run_sender(check='false')['first']
        self.assertEqual(self.dispatch(NONCE, result=javascript), 'SENT_UNVERIFIED')
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    def test_local_authorization_rejected_before_javascript_cancels(self):
        f = self.fx
        f.arm_baseline()
        raw = f.generate(0)
        f.controller._send_authorized = lambda *args: False
        f.transport.respond(f.sid, raw)
        self.assertEqual(self.page.calls, [])
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
        self.assertFalse(f.controller.has_unverified_dispatch(f.sid))

    def test_real_builder_long_candidate_blocks_before_service_and_cancels(self):
        f = self.fx
        f.arm_baseline()
        # The engine permits up to 2000 chars, but the platform SDK accepts
        # at most 800. Exercise the real builder's fixed BLOCKED expression.
        with patch.object(continuous, 'CANDIDATES', ('x' * 801, *continuous.CANDIDATES[1:])):
            raw = f.generate(0)
            ids = raw['baseline']['message_ids']
            raw['baseline'].update(model_message_ids=ids, model_count=len(ids), tail_server_id=ids[-1])
            with patch('ui.reception_auto_reply.uuid.uuid4', return_value=SimpleNamespace(hex=NONCE)):
                f.transport.respond(f.sid, raw)
        self.assertEqual(self.page.calls, [])
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
        self.assertFalse(f.controller.has_unverified_dispatch(f.sid))

    def test_unexpected_renderer_block_cannot_use_local_builder_proof(self):
        f = self.fx
        f.arm_baseline()
        raw = f.generate(0)
        result = {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
                  'diagnostics': ['EXPECTED_SNAPSHOT_OR_TEXT_INVALID'],
                  'dispatch_nonce': NONCE, 'side_effect_started': False}
        script = '(' + json.dumps(result) + ')'
        with patch('ui.reception_auto_reply.uuid.uuid4', return_value=SimpleNamespace(hex=NONCE)), \
             patch('ui.reception_auto_reply.build_send_script', return_value=script), \
             patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight'):
            f.transport.respond(f.sid, raw)
            self.page.respond('synthetic-preflight', dict(READY))
        self.assertEqual(self.page.calls, ['synthetic-preflight', script])
        self.page.respond(script, result)
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'SENT_UNVERIFIED')
        self.assertTrue(f.controller.has_unverified_dispatch(f.sid))


if __name__ == '__main__': unittest.main()
