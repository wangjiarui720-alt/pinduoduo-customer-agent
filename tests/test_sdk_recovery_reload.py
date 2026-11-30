"""An SDK receipt wait preserves the original dispatch and its total deadline."""

import unittest
from unittest.mock import Mock
from types import SimpleNamespace

from ui.reception_auto_reply import NativeAutoReplyController


def make_controller(browser=None):
    controller = NativeAutoReplyController.__new__(NativeAutoReplyController)
    controller._disposed = False
    controller._armed = {"s1"}
    controller._sends = {"s1": {"dispatch_nonce": "a" * 32}}
    controller.confirmation_timeout = 12.0
    controller.pdd_confirmation_timeout = 45.0
    controller.host = SimpleNamespace(browsers={"s1": browser})
    controller.clock = lambda: 1000.0
    controller._trace = Mock()
    controller._context_valid = Mock(return_value=True)
    return controller


def outcome_probe(controller, outcome, *, consumed=True):
    page = Mock()
    result = {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False,
              "diagnostics": ["SDK_SEND_NONCE_ALREADY_CONSUMED" if consumed else "SDK_SEND_OUTCOME_NOT_FOUND"],
              "sdk_outcome": outcome}
    page.runJavaScript.side_effect = lambda _script, callback: callback(result)
    controller._sdk_send_outcome_probe("s1", controller._sends["s1"], {"page": page})
    page.runJavaScript.assert_called_once()


class SdkRecoveryReloadTests(unittest.TestCase):
    def test_two_pending_probes_never_reload_the_live_nonce(self):
        browser = Mock()
        controller = make_controller(browser)
        outcome_probe(controller, "pending")
        outcome_probe(controller, "pending")
        browser.reload.assert_not_called()
        self.assertEqual(controller._sends["s1"], {"dispatch_nonce": "a" * 32})
        self.assertEqual([c.kwargs["outcome"] for c in controller._trace.call_args_list], ["pending", "pending"])

    def test_settled_or_unavailable_outcomes_are_diagnostic_only(self):
        for outcome, consumed in (("fulfilled", True), ("rejected", True), ("pending", False)):
            with self.subTest(outcome=outcome, consumed=consumed):
                browser = Mock()
                controller = make_controller(browser)
                outcome_probe(controller, outcome, consumed=consumed)
                browser.reload.assert_not_called()
                self.assertEqual(controller._trace.call_args.kwargs["outcome"], outcome if consumed else "unavailable")

    def test_old_probe_cannot_count_against_the_next_dispatch(self):
        browser = Mock()
        controller = make_controller(browser)
        outcome_probe(controller, "pending")
        previous = controller._sends["s1"]
        page = Mock()
        controller._sdk_send_outcome_probe("s1", previous, {"page": page})
        callback = page.runJavaScript.call_args.args[1]
        controller._sends["s1"] = {"dispatch_nonce": "b" * 32}
        callback({"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False,
                  "diagnostics": ["SDK_SEND_NONCE_ALREADY_CONSUMED"], "sdk_outcome": "pending"})
        self.assertEqual(controller._trace.call_count, 1)
        outcome_probe(controller, "pending")
        browser.reload.assert_not_called()
        self.assertEqual(controller._trace.call_count, 2)

    def test_validated_sdk_outcome_preserves_only_the_live_reservation_hint(self):
        controller = make_controller()
        controller._douyin_attempt_store = Mock()
        state = controller._sends["s1"]
        reservation = object()
        state.update(reservation=reservation, douyin_attempt_captured=True,
                     expected={"baseline": {"document_epoch": "1650000000000"}})
        page = Mock()
        controller._sdk_send_outcome_probe("s1", state, {"page": page})
        callback = page.runJavaScript.call_args.args[1]
        self.assertIn('1650000000000', page.runJavaScript.call_args.args[0])
        result = {"status": "SENT_UNVERIFIED", "submitted": True, "confirmed": False,
                  "diagnostics": ["SDK_SEND_NONCE_ALREADY_CONSUMED"], "sdk_outcome": "fulfilled",
                  "sdk_receipt_id": "1234"}
        callback(dict(result, sdk_outcome="pending"))
        controller._douyin_attempt_store.remember_sdk_receipt.assert_not_called()
        callback(result)
        controller._douyin_attempt_store.remember_sdk_receipt.assert_called_once_with(
            reservation, dispatch_nonce="a"*32, document_epoch="1650000000000", outgoing_id="1234")
        controller._sends["s1"] = {"dispatch_nonce": "b"*32}
        callback(result)
        self.assertEqual(controller._douyin_attempt_store.remember_sdk_receipt.call_count, 1)

    def test_only_known_sdk_submission_uses_the_longer_window(self):
        controller = make_controller()
        source = SimpleNamespace(platform="douyin")
        state = {"reservation": SimpleNamespace(job=SimpleNamespace(snapshot=source))}
        self.assertEqual(controller._confirmation_limit(state), 12.0)
        state["sdk_confirmation"] = True
        self.assertEqual(controller._confirmation_limit(state), 30.0)
        source.platform = "pinduoduo"
        self.assertEqual(controller._confirmation_limit(state), 45.0)

    def test_missing_read_retries_only_within_its_current_sdk_reservation(self):
        controller = make_controller()
        source = SimpleNamespace(platform="douyin")
        state = {"reservation": SimpleNamespace(job=SimpleNamespace(snapshot=source)),
                 "sdk_confirmation": True, "confirmation_started": 1000.0}
        read = {"kind": "confirm", "payload": state}
        self.assertTrue(controller._can_retry_sdk_confirmation(read, state, 1029.0))
        for different, when in ((None, 1001.0), (dict(state), 1001.0), (state, 1030.0), (state, 999.0)):
            self.assertFalse(controller._can_retry_sdk_confirmation(read, different, when))

    def test_sdk_probe_does_not_read_a_stale_page(self):
        controller = make_controller()
        controller._context_valid.return_value = False
        page = Mock()
        controller._sdk_send_outcome_probe("s1", controller._sends["s1"], {"page": page})
        page.runJavaScript.assert_not_called()


if __name__ == "__main__":
    unittest.main()
