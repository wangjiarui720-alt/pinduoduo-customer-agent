"""Bounded synthetic tests: no browser, platform account, or network."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ui.reception_auto_reply import OwnedPageTransport, _sdk_local_rejection
from core.reception_dom import DEFAULT_PROFILES, _sdk_script

NONCE = '0123456789abcdef0123456789abcdef'


class Page:
    def __init__(self): self.calls = []
    def runJavaScript(self, script, callback): self.calls.append((script, callback))


class DouyinPreSendProofTests(unittest.TestCase):
    def send(self, *, authorized=lambda: True):
        page, results = Page(), []
        with patch('ui.reception_auto_reply.reception_dom.send_protocol', return_value='native_sdk_v1'), \
             patch('ui.reception_auto_reply.uuid.uuid4', return_value=SimpleNamespace(hex=NONCE)), \
             patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-script') as builder:
            OwnedPageTransport().send(page, {'session_id': 'synthetic', 'platform': 'douyin'}, {}, {},
                                      'candidate', results.append, authorized=authorized)
            if page.calls:
                self.assertEqual(builder.call_args.kwargs['dispatch_nonce'], NONCE)
        return page, results

    @staticmethod
    def blocked(**overrides):
        return {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
                'diagnostics': ['SDK_SEND_CONTEXT_CHANGED'], 'dispatch_nonce': NONCE,
                'side_effect_started': False, **overrides}

    def test_renderer_preservice_block_never_proves_not_sent(self):
        page, results = self.send()
        page.calls[0][1](self.blocked())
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
                page.calls[0][1](raw)
                self.assertNotIn('verified_not_sent', results[0])

    def test_late_duplicate_cannot_replace_unknown_result(self):
        page, results = self.send()
        callback = page.calls[0][1]
        callback({'status': 'SENT_UNVERIFIED', 'submitted': True, 'confirmed': False,
                  'diagnostics': ['SDK_SEND_UNCERTAIN'], 'verified_not_sent': True})
        callback(self.blocked())
        self.assertEqual(len(results), 1)
        self.assertNotIn('verified_not_sent', results[0])
        self.assertEqual(results[0]['status'], 'SENT_UNVERIFIED')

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
