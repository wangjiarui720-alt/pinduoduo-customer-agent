"""Bounded synthetic tests: no browser, platform account, or network."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ui.reception_auto_reply import OwnedPageTransport, _sdk_local_rejection
from core.reception_dom import DEFAULT_PROFILES, _sdk_script

NONCE = '0123456789abcdef0123456789abcdef'
READY = {'status': 'READY', 'submitted': False, 'confirmed': False,
         'diagnostics': ['SDK_SEND_PREFLIGHT_READY'], 'dispatch_nonce': NONCE}


class Page:
    def __init__(self): self.calls = []
    def runJavaScript(self, script, callback): self.calls.append((script, callback))


class DouyinPreSendProofTests(unittest.TestCase):
    def test_staged_sdk_cannot_fall_through_to_a_changed_send_protocol(self):
        page, results = Page(), []
        with patch('ui.reception_auto_reply.reception_dom.send_protocol', return_value='single'), \
             patch('ui.reception_auto_reply.build_send_script') as builder:
            OwnedPageTransport().send(page, {'session_id': 'synthetic', 'platform': 'douyin'},
                {}, {}, 'candidate', results.append, authorized=lambda: True, before_dispatch=lambda: True)
        self.assertEqual(page.calls, [])
        builder.assert_not_called()
        self.assertTrue(results[0]['verified_not_sent'])

    def send(self, *, authorized=lambda: True, clock=lambda: 0.0):
        page, results = Page(), []
        with patch('ui.reception_auto_reply.reception_dom.send_protocol', return_value='native_sdk_v1'), \
             patch('ui.reception_auto_reply.uuid.uuid4', return_value=SimpleNamespace(hex=NONCE)), \
             patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   return_value='synthetic-preflight') as builder, patch('ui.reception_auto_reply.QTimer.singleShot'):
            OwnedPageTransport(clock=clock).send(page, {'session_id': 'synthetic', 'platform': 'douyin'}, {}, {},
                                                  'candidate', results.append, authorized=authorized)
            if page.calls:
                self.assertEqual(builder.call_args.kwargs['dispatch_nonce'], NONCE)
        return page, results

    def approve_preflight(self, page):
        with patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-send') as builder:
            page.calls[0][1](dict(READY))
            builder.assert_called_once()
        self.assertEqual([script for script, _ in page.calls], ['synthetic-preflight', 'synthetic-send'])

    @staticmethod
    def blocked(**overrides):
        return {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
                'diagnostics': ['SDK_SEND_CONTEXT_CHANGED'], 'dispatch_nonce': NONCE,
                'side_effect_started': False, **overrides}

    def test_renderer_preservice_block_never_proves_not_sent(self):
        page, results = self.send()
        self.approve_preflight(page)
        page.calls[1][1](self.blocked())
        self.assertNotIn('verified_not_sent', results[0])
        self.assertIs(results[0]['submitted'], False)

    def test_foreign_nonce_forged_metadata_and_postcheck_never_prove_not_sent(self):
        cases = (self.blocked(dispatch_nonce='f'*32, verified_not_sent=True),
                 self.blocked(side_effect_started=True, verified_not_sent=True),
                 self.blocked(diagnostics=['SDK_CONVERSATION_NOT_SENDABLE'], verified_not_sent=True),
                 self.blocked(diagnostics=['SDK_SEND_NONCE_ALREADY_CONSUMED'], verified_not_sent=True),
                 self.blocked(diagnostics=['SDK_SEND_CONTEXT_CHANGED', 'extra'], verified_not_sent=True),
                 self.blocked(confirmed=True, verified_not_sent=True))
        for raw in cases:
            with self.subTest(raw=raw):
                page, results = self.send()
                self.approve_preflight(page)
                page.calls[1][1](raw)
                self.assertNotIn('verified_not_sent', results[0])

    def test_late_duplicate_cannot_replace_unknown_result(self):
        page, results = self.send()
        self.approve_preflight(page)
        callback = page.calls[1][1]
        callback({'status': 'SENT_UNVERIFIED', 'submitted': True, 'confirmed': False,
                  'diagnostics': ['SDK_SEND_UNCERTAIN'], 'verified_not_sent': True})
        callback(self.blocked())
        self.assertEqual(len(results), 1)
        self.assertNotIn('verified_not_sent', results[0])
        self.assertEqual(results[0]['status'], 'SENT_UNVERIFIED')

    def test_stale_source_during_read_only_preflight_never_queues_send(self):
        page, results = self.send()
        page.calls[0][1](self.blocked(context_stage='BEFORE_DISCOVERY', context_detail='SOURCE_CHANGED'))
        page.calls[0][1](dict(READY))
        self.assertEqual(len(page.calls), 1)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['verified_not_sent'])
        self.assertEqual(results[0]['context_detail'], 'SOURCE_CHANGED')

    def test_target_history_refresh_rechecks_with_one_send_reservation(self):
        from unittest.mock import Mock
        page, results, scheduled = Page(), [], []
        allowed, now = [True], [0.0]
        reserve = Mock(return_value=True)
        pending = self.blocked(context_stage='BEFORE_DISCOVERY', context_detail='TARGET_HISTORY_LOADING')
        with patch('ui.reception_auto_reply.QTimer.singleShot', side_effect=lambda ms, cb: scheduled.append(cb)), \
             patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                   side_effect=['probe-one', 'probe-two']), \
             patch('ui.reception_auto_reply.build_send_script', return_value='send'):
            OwnedPageTransport(clock=lambda: now[0])._send_douyin_sdk(page,
                {'session_id': 'synthetic', 'platform': 'douyin'}, {}, {}, 'answer', results.append,
                lambda: allowed[0], NONCE, reserve)
            initial = page.calls[0][1]
            initial(pending)
            self.assertEqual(results, [])
            reserve.assert_not_called()
            scheduled[1]()
            initial(dict(READY))
            self.assertEqual([s for s, _ in page.calls], ['probe-one', 'probe-two'])
            page.calls[1][1](dict(READY))
            page.calls[1][1](dict(READY))
            scheduled[0]()
            self.assertEqual([s for s, _ in page.calls], ['probe-one', 'probe-two', 'send'])
            reserve.assert_called_once_with()
            page.calls[-1][1]({'status': 'SENT_UNVERIFIED'})
            self.assertEqual(results, [{'status': 'SENT_UNVERIFIED'}])

    def test_waiting_on_target_history_obeys_deadline_revocation_and_retry_limit(self):
        for case in ['deadline', 'revocation', 'still_loading', 'source_changed', 'wrong_nonce']:
            with self.subTest(case=case):
                page, results, scheduled = Page(), [], []
                allowed, now = [True], [0.0]
                pending = self.blocked(context_stage='BEFORE_DISCOVERY', context_detail='TARGET_HISTORY_LOADING')
                with patch('ui.reception_auto_reply.QTimer.singleShot', side_effect=lambda ms, cb: scheduled.append(cb)), \
                     patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script', return_value='probe'):
                    OwnedPageTransport(clock=lambda: now[0])._send_douyin_sdk(page,
                        {'session_id': 'synthetic', 'platform': 'douyin'}, {}, {}, 'answer', results.append,
                        lambda: allowed[0], NONCE)
                    if case == 'wrong_nonce':
                        page.calls[0][1](dict(pending, dispatch_nonce='f' * 32))
                    else:
                        page.calls[0][1](pending)
                        self.assertFalse(results)
                        now[0], allowed[0] = (5.0 if case == 'deadline' else 0.1), case != 'revocation'
                        scheduled[1]()
                        if case == 'still_loading':
                            page.calls[-1][1](pending)
                            scheduled[2]()
                            page.calls[-1][1](pending)
                        if case == 'source_changed':
                            page.calls[-1][1](dict(pending, context_detail='SOURCE_CHANGED'))
                    self.assertEqual(len(results), 1)
                    self.assertTrue(results[0]['verified_not_sent'])
                    self.assertTrue(all(script == 'probe' for script, _ in page.calls))
                    self.assertEqual(len(page.calls), {'still_loading': 3, 'source_changed': 2}.get(case, 1))
                    if case == 'deadline':
                        self.assertEqual(results[0]['diagnostics'], ['SDK_SEND_PREFLIGHT_TIMEOUT'])
                    if case == 'revocation':
                        self.assertEqual(results[0]['diagnostics'], ['authorization_revoked'])

    def test_only_bound_initialization_preflight_waits_without_reserving(self):
        from unittest.mock import Mock
        page, results, timers = Page(), [], []
        reserve = Mock(return_value=True)
        pending = {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
                   'dispatch_nonce': NONCE, 'diagnostics': ['SDK_INITIALIZATION_PENDING']}
        with patch('ui.reception_auto_reply.QTimer.singleShot', side_effect=lambda ms, cb: timers.append(cb)), \
             patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script', return_value='probe'), \
             patch('ui.reception_auto_reply.build_send_script', return_value='send'):
            OwnedPageTransport(clock=lambda: 0)._send_douyin_sdk(page, {'platform': 'douyin'},
                {}, {}, 'answer', results.append, lambda: True, NONCE, reserve)
            page.calls[0][1](pending)
            self.assertEqual(results, [])
            reserve.assert_not_called()
            timers[1]()
            page.calls[-1][1](dict(READY))
            self.assertEqual([script for script, _ in page.calls], ['probe', 'probe', 'send'])
            reserve.assert_called_once_with()

    def test_partial_initialization_receipt_never_clears_delivery_protection(self):
        from tests.test_reception_douyin_sdk_send import synthetic_snapshot
        expected = synthetic_snapshot()
        proof = {**expected['identity'], 'document_epoch': expected['baseline']['document_epoch'],
                 'source_message_id': expected['latest_inbound']['message_id']}
        raw = {'status': 'BLOCKED', 'submitted': False, 'confirmed': False, 'dispatch_nonce': NONCE,
               'diagnostics': ['SDK_INITIALIZATION_PENDING'], 'before_sdk_call': proof, 'verified_not_sent': True}
        invalid = [{'dispatch_nonce': 'f' * 32}, {'submitted': True}, {'confirmed': True},
                   {'diagnostics': ['SDK_SEND_UNCERTAIN']}, {'side_effect_started': True},
                   {'sdk_outcome': 'pending'}, {'before_sdk_call': {}},
                   *({'before_sdk_call': {**proof, key: 'other'}} for key in proof)]
        for change in invalid:
            with self.subTest(change=change):
                page, results = Page(), []
                with patch('ui.reception_auto_reply.QTimer.singleShot'), \
                     patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script', return_value='probe'), \
                     patch('ui.reception_auto_reply.build_send_script', return_value='send'):
                    OwnedPageTransport(clock=lambda: 0)._send_douyin_sdk(page, {'platform': 'douyin'},
                        {}, expected, 'answer', results.append, lambda: True, NONCE, lambda: True)
                    page.calls[0][1](dict(READY))
                    page.calls[-1][1](dict(raw, **change))
                self.assertNotIn('verified_not_sent', results[0])

    def test_valid_preflight_never_queues_more_than_once(self):
        page, results = self.send()
        self.approve_preflight(page)
        page.calls[0][1](dict(READY))
        self.assertEqual(len(page.calls), 2)
        self.assertEqual(results, [])

    def test_expired_or_revoked_preflight_never_queues_send(self):
        for expired in (True, False):
            with self.subTest(expired=expired):
                now, permitted = [0.0], [True]
                page, results = self.send(authorized=lambda: permitted[0], clock=lambda: now[0])
                now[0], permitted[0] = (5.0, True) if expired else (0.1, False)
                with patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-send'):
                    page.calls[0][1](dict(READY))
                self.assertEqual(len(page.calls), 1)
                self.assertTrue(results[0]['verified_not_sent'])
                self.assertEqual(results[0]['diagnostics'],
                    ['SDK_SEND_PREFLIGHT_TIMEOUT' if expired else 'authorization_revoked'])

    def test_missing_read_only_callback_expires_without_sending(self):
        with patch('ui.reception_auto_reply.QTimer.singleShot') as timer:
            page, results = Page(), []
            transport = OwnedPageTransport()
            with patch('ui.reception_auto_reply.reception_dom.send_protocol', return_value='native_sdk_v1'), \
                 patch('ui.reception_auto_reply.reception_dom.build_sdk_send_preflight_script',
                       return_value='synthetic-preflight'):
                transport.send(page, {'session_id': 'synthetic', 'platform': 'douyin'}, {}, {},
                               'candidate', results.append, authorized=lambda: True, dispatch_nonce=NONCE)
            timer.call_args.args[-1]()
        page.calls[0][1](dict(READY))
        self.assertEqual(len(page.calls), 1)
        self.assertTrue(results[0]['verified_not_sent'])
        self.assertEqual(results[0]['diagnostics'], ['SDK_SEND_PREFLIGHT_TIMEOUT'])

    def test_local_revoked_authorization_never_queues_javascript(self):
        page, results = self.send(authorized=lambda: False)
        self.assertEqual(page.calls, [])
        self.assertIs(results[0].get('verified_not_sent'), True)

    def test_local_builder_profile_rejections_are_fixed_nonexecuting_expressions(self):
        for profile, reason in (({}, 'SDK_PROFILE_UNVERIFIED'),
                                (DEFAULT_PROFILES['douyin'], 'SDK_SEND_NOT_APPROVED')):
            with self.subTest(reason=reason):
                script = _sdk_script('douyin', 'send', {'nonce': NONCE}, 'candidate', profile)
                raw = json.loads(script[1:-1])
                self.assertEqual(raw['diagnostics'], [reason])
                self.assertIs(_sdk_local_rejection(script)['verified_not_sent'], True)

    def test_local_rejection_parser_rejects_malformed_or_executable_scripts(self):
        base = {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
                'diagnostics': ['EXPECTED_SNAPSHOT_OR_TEXT_INVALID']}
        for body in (dict(base, dispatch_nonce=NONCE), dict(base, submitted=0),
                     dict(base, diagnostics=[{}]), dict(base, diagnostics=['SDK_SEND_NONCE_ALREADY_CONSUMED'])):
            with self.subTest(body=body):
                self.assertIsNone(_sdk_local_rejection('(' + json.dumps(body) + ')'))
        self.assertIsNone(_sdk_local_rejection('(()=>{sendText();return ' + json.dumps(base) + '})()'))


if __name__ == '__main__':
    unittest.main()
