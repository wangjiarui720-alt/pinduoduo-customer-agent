"""Transport diagnostics must not leak platform/customer supplied values."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from ui.reception_auto_reply import _safe_send_diagnostic


class SendDiagnosticTests(unittest.TestCase):
    def test_known_result_distinguishes_sdk_check_from_send(self):
        for code in ('SDK_CHECK_UNVERIFIED', 'SDK_SEND_DISPATCHED', 'SDK_SEND_UNCERTAIN'):
            with self.subTest(code=code):
                self.assertEqual(_safe_send_diagnostic({'status': 'SENT_UNVERIFIED', 'diagnostics': [code]}),
                                 ('SENT_UNVERIFIED', code))

    def test_unknown_and_malformed_data_are_never_echoed(self):
        for value in (None, 'private customer', {'status': 'private', 'diagnostics': ['private']},
                      {'status': 'BLOCKED', 'diagnostics': ['SDK_SEND_DISPATCHED', 'private']}):
            with self.subTest(value=value):
                self.assertNotIn('private', repr(_safe_send_diagnostic(value)))


if __name__ == '__main__':
    unittest.main()
