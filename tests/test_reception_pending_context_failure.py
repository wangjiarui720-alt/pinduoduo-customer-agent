"""Per-store pending scan failures must not starve other stores."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_reception_pending import FakeRuntime, scope, result
from ui.reception_pending import PendingReplyScanner


class PendingContextFailureTests(unittest.TestCase):
    def setUp(self):
        self.runtime = FakeRuntime()
        self.sid = scope().session_id
        self.bad = 'bad-store'
        self.runtime._runs = {self.bad: SimpleNamespace(enabled=True), self.sid: self.runtime.run}
        self.scanner = PendingReplyScanner(self.runtime, clock=lambda: self.runtime.now)
        self.builder = patch('ui.reception_pending.build_pending_script', return_value='READ_ONLY_SCRIPT')
        self.builder.start()
        self.addCleanup(self.builder.stop)

    def test_unreadable_store_does_not_block_other_store(self):
        def pending_context(sid):
            if sid == self.bad:
                raise RuntimeError('synthetic account lookup failure')
            return self.runtime.context
        self.runtime.pending_context = pending_context
        self.scanner.tick()
        self.assertEqual(self.scanner.metadata(self.bad)['phase'], 'UNVERIFIED')
        self.assertEqual(len(self.runtime.callbacks), 1)
        self.runtime.callbacks[0](result('valid-message'))
        self.assertEqual(len(self.runtime.accepted), 1)

    def test_error_does_not_clear_successor_installed_during_lookup(self):
        successor = {'synthetic': 'later request'}
        def pending_context(sid):
            if sid == self.bad:
                self.scanner._pending[sid] = successor
                raise RuntimeError('synthetic reentry')
            return self.runtime.context
        self.runtime.pending_context = pending_context
        self.scanner.tick()
        self.assertIs(self.scanner._pending[self.bad], successor)
        self.assertEqual(len(self.runtime.callbacks), 1)

    def test_failed_lookup_invalidates_old_callback(self):
        self.runtime._runs = {self.sid: self.runtime.run}
        self.scanner.tick()
        old_callback = self.runtime.callbacks[0]
        self.runtime.now += 1.0
        def failed_context(_sid):
            raise RuntimeError('synthetic account lookup failure')
        self.runtime.pending_context = failed_context
        self.scanner.tick()
        old_callback(result('stale-message'))
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(self.sid)['phase'], 'UNVERIFIED')

    def test_context_failure_during_callback_is_unverified(self):
        self.runtime._runs = {self.sid: self.runtime.run}
        self.scanner.tick()
        callback = self.runtime.callbacks[0]
        def failed_context(_sid):
            raise RuntimeError('synthetic account lookup failure')
        self.runtime.pending_context = failed_context
        callback(result('stale-message'))
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(self.sid)['phase'], 'UNVERIFIED')

    def test_callback_lookup_error_preserves_reentrant_successor(self):
        self.runtime._runs = {self.sid: self.runtime.run}
        self.scanner.tick()
        callback = self.runtime.callbacks[0]
        successor = {'synthetic': 'later request'}
        def failed_context(_sid):
            self.scanner._pending[self.sid] = successor
            self.scanner._state(self.sid, 'READING', candidate_count=7)
            raise RuntimeError('synthetic reentry')
        self.runtime.pending_context = failed_context
        callback(result('stale-message'))
        self.assertIs(self.scanner._pending[self.sid], successor)
        self.assertEqual(self.scanner.metadata(self.sid)['candidate_count'], 7)
        self.assertEqual(self.runtime.accepted, [])

    def check_admission_lookup_failure(self, failure_point):
        calls = []
        def metadata(_scope):
            calls.append('metadata')
            if failure_point == 'metadata' and calls.count('metadata') == 1:
                raise RuntimeError('synthetic scheduler read error')
            return {'queued': 0, 'in_flight': False}
        def accept(_sid):
            calls.append('accept')
            if failure_point == 'accept' and calls.count('accept') == 1:
                raise RuntimeError('synthetic controller read error')
            return True
        self.runtime.scheduler.metadata = metadata
        self.runtime.controller.can_accept_target = accept
        self.scanner.tick()
        self.assertEqual(self.scanner.metadata(self.bad)['phase'], 'UNVERIFIED')
        self.assertEqual(len(self.runtime.callbacks), 1)

    def test_scheduler_lookup_failure_does_not_starve_other_store(self):
        self.check_admission_lookup_failure('metadata')

    def test_controller_lookup_failure_does_not_starve_other_store(self):
        self.check_admission_lookup_failure('accept')

    def test_admission_failure_preserves_successor(self):
        successor = {'synthetic': 'new request'}
        def metadata(_scope):
            self.scanner._pending[self.bad] = successor
            raise RuntimeError('synthetic reentry')
        self.runtime.scheduler.metadata = metadata
        self.scanner.tick()
        self.assertIs(self.scanner._pending.get(self.bad), successor)

    def test_admission_success_after_reentry_preserves_successor(self):
        successor = {'synthetic': 'new request'}
        checks = []
        def metadata(_scope):
            checks.append(None)
            if len(checks) == 1:
                self.scanner._pending[self.bad] = successor
            return {'queued': 0, 'in_flight': False}
        self.runtime.scheduler.metadata = metadata
        self.scanner.tick()
        self.assertIs(self.scanner._pending.get(self.bad), successor)
        self.assertEqual(len(self.runtime.callbacks), 1)

if __name__ == '__main__':
    unittest.main()
