"""Host-only isolated fixture; select temporary candidate by environment."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from tests import test_reception_store_source as base
from ui import reception_store_source as production

module = production

class Probe(base.OwnedNativeStorePinduoduoSourceTests):
    def setUp(self):
        for item in (patch.object(base, 'OwnedNativeStoreSource', module.OwnedNativeStoreSource),
                     patch.object(module, '_PROCESS_RECEIVE_UNVERIFIED_SESSIONS', set()),
                     patch.object(module, '_PROCESS_RECEIVE_UNVERIFIED_SHOPS', set())):
            item.start()
            self.addCleanup(item.stop)
        super().setUp()

    def start_pending(self):
        self.source.start_preflight(); self.source.tick(); self.respond('preflight')
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        return self.source._pending[self.sid]

    def test_timed_out_start_marks_unverified_instead_of_retrying(self):
        request = self.start_pending()
        call = next(c for c in reversed(self.page.calls) if c[0] == 'start')
        self.now = request.deadline + 1
        self.source._expire_request(self.sid, request)
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified', False))
        self.assertEqual(self.source._pending[self.sid].action, 'stop')
        self.assertEqual(request.context.start_retries, 0)
        self.respond('stop')
        call[2](self.result(call))
        self.assertEqual(self.baselines, [])
        self.assertEqual(self.events, [])
        self.assertFalse(self.source.start(self.sid, object()))

    def test_stop_during_start_marks_unverified(self):
        self.start_pending()
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified', False))
        self.respond('stop')
        self.assertIsNone(self.source.capability(self.sid))

    def test_identity_change_during_start_is_not_retried(self):
        self.start_pending()
        self.host._identity_epochs[self.sid] += 1
        self.source._retire(self.sid, self.source._contexts[self.sid], 'SCOPE_CHANGED')
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified', False))
        self.respond('stop')
        self.assertIsNone(self.source.capability(self.sid))

    def test_start_timeout_retry_behavior(self):
        request = self.start_pending()
        self.now = request.deadline + 1
        self.source._expire_request(self.sid, request)
        self.assertEqual(request.context.start_retries, 0)
        self.assertEqual(self.source._pending[self.sid].action, 'stop')
        self.source._retry_request(self.sid, request.context, 'start')
        self.assertEqual(sum(c[0] == 'start' for c in self.page.calls), 1)
        self.respond('stop')
        self.assertTrue(self.source.metadata(self.sid)['receive_result_unverified'])


if __name__ == '__main__':
    suite = unittest.TestSuite(Probe(name) for name in (
        'test_timed_out_start_marks_unverified_instead_of_retrying',
        'test_stop_during_start_marks_unverified',
        'test_identity_change_during_start_is_not_retried',
        'test_start_timeout_retry_behavior'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
