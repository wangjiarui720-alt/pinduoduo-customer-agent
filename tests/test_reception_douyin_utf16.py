"""Douyin's SDK message length uses UTF-16 code units, as JavaScript does."""
import unittest
from unittest.mock import patch

from core.reception_dom import build_sdk_send_script
from ui.reception_auto_reply import _sdk_local_rejection
from tests.test_reception_douyin_sdk_send import PROFILE, synthetic_snapshot
from tests import test_reception_douyin_sdk_send as sdk_contract
from tests.test_reception_douyin_pre_send_controller import DelegatingTransport
from tests.test_native_auto_reply import QueuedCommitPage
from tests import test_reception_continuous_reply as continuous


class DouyinUtf16BuilderTests(unittest.TestCase):
    def test_accepted_candidates_fit_800_javascript_code_units(self):
        for candidate in ('a' * 800, '中' * 800, '😀' * 400, 'e\u0301' * 400):
            with self.subTest(utf16_units=len(candidate.encode('utf-16-le')) // 2):
                script = build_sdk_send_script('douyin', synthetic_snapshot(), candidate, PROFILE)
                self.assertIsNone(_sdk_local_rejection(script))
                self.assertIn('__jveNativeSdkSendV1', script)

    def test_over_limit_or_unpaired_surrogate_never_reaches_renderer(self):
        for candidate in ('a' * 801, '😀' * 400 + 'x', '😀' * 401,
                          'e\u0301' * 401, 'bad\ud800text', 'bad\udc00text'):
            with self.subTest(candidate=ascii(candidate[:4]), length=len(candidate)):
                script = build_sdk_send_script('douyin', synthetic_snapshot(), candidate, PROFILE)
                result = _sdk_local_rejection(script)
                self.assertIsNotNone(result)
                self.assertEqual(result['diagnostics'], ['EXPECTED_SNAPSHOT_OR_TEXT_INVALID'])
                self.assertIs(result['verified_not_sent'], True)

    def test_javascript_sdk_accepts_exact_utf16_boundary(self):
        result = sdk_contract.DouyinSdkSendTests().run_sender(text='😀' * 400)
        self.assertEqual(result['sends'], 1)
        self.assertEqual(result['first']['status'], 'SENT_UNVERIFIED')


class DouyinUtf16ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        continuous.ReceptionContinuousReplyTests.setUpClass()

    def setUp(self):
        self.fx = continuous.ReceptionContinuousReplyTests('test_transport_diagnostic_is_logged_without_customer_content')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.page = QueuedCommitPage()
        self.fx.host.browsers[self.fx.sid].view.owned_page = self.page
        self.fx.controller.transport = DelegatingTransport(self.fx.transport)

    def test_emoji_overflow_is_local_not_unknown_transport(self):
        f = self.fx
        f.arm_baseline()
        with patch.object(continuous, 'CANDIDATES', ('😀' * 401, *continuous.CANDIDATES[1:])):
            raw = f.generate(0)
            ids = raw['baseline']['message_ids']
            raw['baseline'].update(model_message_ids=ids, model_count=len(ids), tail_server_id=ids[-1])
            f.transport.respond(f.sid, raw)
        self.assertEqual(self.page.calls, [])
        self.assertEqual(f.core.status_for(f.core._latest[f.sid]), 'CANCELLED')
        self.assertFalse(f.controller.has_unverified_dispatch(f.sid))


if __name__ == '__main__':
    unittest.main()
