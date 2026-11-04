"""Bounded, anonymous diagnostics do not change the pending admission rules."""
import unittest
from unittest.mock import patch

from tests.test_reception_pending import FakeRuntime, result
from ui.reception_pending import PendingReplyScanner


class PendingDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.runtime = FakeRuntime()
        self.scanner = PendingReplyScanner(self.runtime, clock=lambda: self.runtime.now)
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
