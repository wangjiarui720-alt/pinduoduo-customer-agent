"""Offline monitor-only regression. No Qt, profile, model, send or real permit."""
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import run_reception_auto_reply_test as qa

def host_for(sid, *, protocol="native_sdk_v1", retired=True, sending=False):
    controller = SimpleNamespace(qa_send_protocol=protocol, _qa_runtime_retired=retired,
        _qa_runtime_started=True, qa_pin_phase="retired" if retired else "locked", qa_pin_reject_code=None,
        is_enabled=lambda _: False, set_enabled=Mock(), _sends={sid: {}} if sending else {},
        core=SimpleNamespace(_states={}, status_for=Mock(return_value="SENT_UNVERIFIED")))
    return SimpleNamespace(auto_controller=controller, page_states={sid: ("ready", "")}, browsers={},
                           _restore_auto_controls=Mock()), controller


class RetiredTerminalTests(unittest.TestCase):
    def test_only_sdk_retired_before_attempt_is_terminal_and_does_not_consume_available_permit(self):
        for protocol, retired, expected in (("native_sdk_v1", True, "stopped"),
                                             ("native_sdk_v1", False, "waiting"),
                                             ("two_phase_react", True, "waiting")):
            with self.subTest(protocol=protocol, retired=retired), tempfile.TemporaryDirectory() as folder:
                engine = qa.OneShotEngine("synthetic-session", "Synthetic candidate",
                    permit_id="87654321876543218765432187654321", permit_dir=folder)
                host, controller = host_for(engine.session_id, protocol=protocol, retired=retired)
                monitor = qa.OneShotAcceptance(host, engine, Path(folder) / "result.json", output=io.StringIO())
                monitor.poll()
                self.assertEqual(monitor.result["state"], expected)
                self.assertEqual(monitor.done, expected == "stopped")
                self.assertEqual(monitor.result["permit_state"], "available")
                self.assertFalse(engine.attempted)
                self.assertFalse(engine.permit_path.exists())
                self.assertEqual(monitor.result["attempts"], 0)
                self.assertFalse(monitor.result["send_submitted_or_unknown"])
                controller.core.status_for.assert_not_called()
                if expected == "stopped":
                    self.assertEqual(monitor.result["reason"], "test_context_retired_before_attempt")
                    controller.set_enabled.assert_called_once_with(engine.session_id, False)
                    monitor.poll()
                    controller.set_enabled.assert_called_once()
                else:
                    controller.set_enabled.assert_not_called()

    def test_attempted_submitted_retired_keeps_confirmation_then_original_sent_or_unknown_path(self):
        for final_status in ("SENT", "SENT_UNVERIFIED"):
            with self.subTest(final_status=final_status), tempfile.TemporaryDirectory() as folder:
                engine = SimpleNamespace(session_id="synthetic-session", attempted=True, snapshot=object(),
                    permit_state="consumed", candidate_unchanged=True, jev_available=True, may_auto_send=True)
                host, controller = host_for(engine.session_id, sending=True)
                monitor = qa.OneShotAcceptance(host, engine, Path(folder) / "result.json", output=io.StringIO())
                monitor.poll()
                self.assertFalse(monitor.done)
                self.assertEqual(monitor.result["state"], "running")
                self.assertEqual(monitor.result["reason"], "awaiting_platform_confirmation")
                self.assertTrue(monitor.result["send_submitted_or_unknown"])
                controller.set_enabled.assert_not_called()
                controller.core.status_for.return_value = final_status
                controller._sends.clear()
                monitor.poll()
                self.assertTrue(monitor.done)
                self.assertEqual(monitor.result["state"], "passed" if final_status == "SENT" else "unverified")
                self.assertEqual(monitor.result["platform_message_confirmed"], final_status == "SENT")
                self.assertTrue(monitor.result["send_submitted_or_unknown"])
                self.assertNotEqual(monitor.result["reason"], "test_context_retired_before_attempt")


if __name__ == "__main__":
    unittest.main()
