"""Bounded, anonymous diagnostics do not change the pending admission rules."""
import os
import unittest
from unittest.mock import patch

from tests.test_reception_pending import FakeRuntime, result, scanner_for_simulated_clock
from ui.reception_pending import PendingReplyScanner


class PendingDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.runtime = FakeRuntime()
        self.scanner = scanner_for_simulated_clock(self.runtime)
        self.builder = patch("ui.reception_pending.build_pending_script", return_value="READ_ONLY_SCRIPT")
        self.builder.start()
        self.addCleanup(self.builder.stop)
        self.logger = patch("ui.reception_pending.logger.info")
        self.log = self.logger.start()
        self.addCleanup(self.logger.stop)

    def test_timeout_and_late_callback_are_anonymous_and_cannot_admit(self):
        self.scanner.tick()
        callback = self.runtime.callbacks[-1]
        self.runtime.now = 31.0
        self.scanner.tick()
        callback(result("sensitive-message"))
        callback(result("sensitive-message"))
        records = [entry.args for entry in self.log.call_args_list]
        self.assertEqual([row[1] for row in records], ["submit", "timeout", "late_callback"])
        self.assertEqual(records[1][-1], 20000)  # scanner timer was due at 11s
        self.assertEqual(self.runtime.accepted, [])
        flattened = repr(records)
        for private in ("shop-one", "operator-one", "sensitive-message", "11111111"):
            self.assertNotIn(private, flattened)

    def test_slow_owned_read_and_timeout_have_the_same_result_in_either_callback_order(self):
        for elapsed, expect_phase in ((21.203, "READY"), (28.219, "READY"), (30.0, "READ_TIMEOUT")):
            for tick_first in (True, False):
                with self.subTest(elapsed=elapsed, tick_first=tick_first):
                    runtime = FakeRuntime()
                    scanner = scanner_for_simulated_clock(runtime, read_timeout=30.0)
                    scanner.tick()
                    sid = runtime.context[0].session_id
                    callback = runtime.callbacks[-1]
                    # Keep the next request separate so its status cannot mask the original.
                    scanner._next[sid] = 90.0
                    runtime.now += elapsed
                    if tick_first:
                        scanner.tick()
                    callback(result("source-one"))
                    self.assertEqual(scanner.metadata(sid)["phase"], expect_phase)
                    self.assertEqual([c.message.message_id for c in runtime.accepted],
                                     ["source-one"] if expect_phase == "READY" else [])
                    self.assertEqual(scanner._cursors[sid], 0)

    def test_production_default_accepts_a_slow_read_but_rejects_a_callback_at_deadline(self):
        for elapsed, phase in ((28.219, "READY"), (40.0, "READ_TIMEOUT")):
            with self.subTest(elapsed=elapsed):
                runtime = FakeRuntime()
                with patch.dict(os.environ, {"VUTIDE_PENDING_SCAN_INTERVAL": ""}):
                    scanner = PendingReplyScanner(runtime, clock=lambda: runtime.now)
                scanner.tick()
                runtime.now += elapsed
                runtime.callbacks[-1](result("source-one"))
                self.assertEqual(scanner.metadata(runtime.context[0].session_id)["phase"], phase)
                self.assertEqual(len(runtime.accepted), int(phase == "READY"))

    def test_callback_crossing_deadline_during_context_check_keeps_the_same_page_for_retry(self):
        scanner, runtime = self.scanner, self.runtime
        scanner.tick()
        sid = runtime.context[0].session_id
        runtime.now = 29.9
        runtime.context_hook = lambda: setattr(runtime, "now", 30.0)
        runtime.callbacks[-1](result("old-source"))
        self.assertEqual(scanner.metadata(sid)["phase"], "READ_TIMEOUT")
        self.assertEqual(runtime.accepted, [])
        runtime.context_hook = None
        runtime.now += 1
        scanner.tick()
        runtime.callbacks[-1](result("fresh-source"))
        self.assertEqual([c.message.message_id for c in runtime.accepted], ["fresh-source"])

    def test_logger_failure_does_not_break_valid_admission(self):
        self.log.side_effect = OSError("diagnostic sink unavailable")
        self.scanner.tick()
        self.runtime.callbacks[-1](result("message-one"))
        self.assertEqual(len(self.runtime.accepted), 1)
        self.assertEqual(self.scanner.metadata("11111111-1111-4111-8111-111111111111")["phase"], "READY")

    def test_log_rate_is_bounded_even_with_delayed_callbacks(self):
        pending = {"diag_serial": 1, "started": 10.0, "diag_tick_late": 0.0}
        for _ in range(30):
            self.scanner._diag_log("late_callback", pending, 20.0)
        self.assertEqual(self.log.call_count, 5)
        self.scanner._diag_log("timeout", pending, 80.0)
        self.assertEqual(self.log.call_count, 6)


if __name__ == "__main__":
    unittest.main()
