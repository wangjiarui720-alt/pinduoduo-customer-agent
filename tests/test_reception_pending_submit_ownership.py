"""Read-only scanner ownership checks; no platform or external service is used."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests.test_reception_pending import FakeRuntime, result, scope
from ui.reception_pending import PendingReplyScanner


class SubmitDiagnosticOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.runtime = FakeRuntime()
        self.scanner = PendingReplyScanner(self.runtime, clock=lambda: self.runtime.now)
        self.builder = patch("ui.reception_pending.build_pending_script", return_value="READ_ONLY_SCRIPT")
        self.builder.start()
        self.addCleanup(self.builder.stop)

    def test_pending_replaced_during_submit_log_is_not_dispatched_or_removed(self):
        sid = scope().session_id
        newer = {"sentinel": "newer request"}

        def log(event, *_):
            if event == "submit":
                self.scanner._pending[sid] = newer
                self.scanner._state(sid, "READING", candidate_count=0)

        self.scanner._diag_log = log
        self.scanner.tick()
        self.assertIs(self.scanner._pending[sid], newer)
        self.assertEqual(self.scanner.metadata(sid)["phase"], "READING")
        self.assertEqual(self.runtime.scripts, [])
        self.assertEqual(self.runtime.accepted, [])

    def test_invalidated_run_during_submit_log_does_not_dispatch(self):
        for action in ("pause", "replace", "dispose"):
            with self.subTest(action=action):
                runtime = FakeRuntime()
                scanner = PendingReplyScanner(runtime, clock=lambda: runtime.now)
                sid = scope().session_id

                def log(event, *_):
                    if event == "submit":
                        if action == "pause":
                            runtime.run.enabled = False
                        elif action == "replace":
                            runtime._runs[sid] = SimpleNamespace(enabled=True)
                        else:
                            scanner.dispose()

                scanner._diag_log = log
                scanner.tick()
                self.assertNotIn(sid, scanner._pending)
                self.assertEqual(runtime.scripts, [])
                self.assertEqual(runtime.accepted, [])

    def test_unchanged_read_still_dispatches_and_queues(self):
        self.scanner.tick()
        self.assertEqual(len(self.runtime.scripts), 1)
        self.runtime.callbacks[0](result("fresh"))
        self.assertEqual(len(self.runtime.accepted), 1)

    def test_removed_run_does_not_leave_reading_status(self):
        sid = scope().session_id

        def log(event, *_):
            if event == "submit":
                self.runtime._runs.pop(sid)

        self.scanner._diag_log = log
        self.scanner.tick()
        self.assertNotIn(sid, self.scanner._pending)
        self.assertEqual(self.runtime.scripts, [])
        self.assertEqual(self.scanner.metadata(sid)["phase"], "OFF")
        self.runtime.now += 100
        self.scanner.tick()
        self.assertEqual(self.scanner.metadata(sid)["phase"], "OFF")

    def test_pause_then_resume_recovers_on_normal_tick(self):
        sid = scope().session_id

        def log(event, *_):
            if event == "submit":
                self.runtime.run.enabled = False

        self.scanner._diag_log = log
        self.scanner.tick()
        self.runtime.now += 1
        self.scanner.tick()
        self.assertEqual(self.scanner.metadata(sid)["phase"], "OFF")
        self.runtime.run.enabled = True
        self.scanner._diag_log = lambda *_: None
        self.runtime.now += 1
        self.scanner.tick()
        self.assertEqual(len(self.runtime.callbacks), 1)
        self.runtime.callbacks[0](result("recovered"))
        self.assertEqual(len(self.runtime.accepted), 1)


if __name__ == "__main__":
    unittest.main()
