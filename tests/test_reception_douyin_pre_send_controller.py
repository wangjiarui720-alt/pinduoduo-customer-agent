"""Exercise the actual Qt controller across the owned transport callback."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ui.reception_auto_reply import OwnedPageTransport
from tests.test_native_auto_reply import QueuedCommitPage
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
             patch('ui.reception_auto_reply.build_send_script', return_value='synthetic-sdk'):
            f.transport.respond(f.sid, raw)
        self.assertEqual(self.page.calls, ['synthetic-sdk'])
        if replace_page:
            f.host.browsers[f.sid].view.owned_page = object()
        self.page.respond('synthetic-sdk', result or {'status': 'BLOCKED', 'submitted': False, 'confirmed': False,
            'dispatch_nonce': nonce, 'side_effect_started': False, 'diagnostics': ['SDK_SEND_CONTEXT_CHANGED']})
        return f.core.status_for(f.core._latest[f.sid])

    def test_renderer_preservice_result_stays_unknown_even_with_matching_nonce(self):
        self.assertEqual(self.dispatch(NONCE), 'SENT_UNVERIFIED')
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    def test_foreign_nonce_remains_unknown(self):
        self.assertEqual(self.dispatch('f' * 32), 'SENT_UNVERIFIED')
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    def test_same_nonce_from_replaced_page_cannot_clear_unknown(self):
        self.assertEqual(self.dispatch(NONCE, replace_page=True), 'SENT_UNVERIFIED')
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))

    def test_real_synthetic_js_block_remains_unknown_in_owned_qt_controller(self):
        javascript = sdk_contract.DouyinSdkSendTests().run_sender('wrongRoute')['first']
        self.assertEqual(self.dispatch(NONCE, result=javascript), 'SENT_UNVERIFIED')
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
             patch('ui.reception_auto_reply.build_send_script', return_value=script):
            f.transport.respond(f.sid, raw)
        self.assertEqual(self.page.calls, [script])
        self.page.respond(script, result)
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'SENT_UNVERIFIED')
        self.assertTrue(f.controller.has_unverified_dispatch(f.sid))


if __name__ == '__main__': unittest.main()
