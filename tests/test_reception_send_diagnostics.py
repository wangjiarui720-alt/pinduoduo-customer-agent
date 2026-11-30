"""Transport diagnostics must not leak platform/customer supplied values."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from ui.reception_auto_reply import (
    _safe_pdd_native_cancel_trace, _safe_pdd_preflight_detail, _safe_sdk_context_trace, _safe_send_diagnostic,
)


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

    def test_pdd_preflight_records_only_a_known_detail_for_the_matching_rejection(self):
        rejection = {"status": "BLOCKED", "diagnostics": ["SEND_PREFLIGHT_CHANGED"],
                     "preflight_detail": "PDD_SEND_TAIL_CHANGED",
                     "before": {"latest_inbound_text": "private customer text"}}
        self.assertEqual(_safe_send_diagnostic(rejection), ("BLOCKED", "SEND_PREFLIGHT_CHANGED"))
        self.assertEqual(_safe_pdd_preflight_detail(rejection), "PDD_SEND_TAIL_CHANGED")
        for detail in ("private conversation ID", ["PDD_SEND_TAIL_CHANGED"], None):
            with self.subTest(detail=detail):
                self.assertEqual(_safe_pdd_preflight_detail(dict(rejection, preflight_detail=detail)), "UNREPORTED")
        self.assertEqual(_safe_pdd_preflight_detail(dict(rejection, status="SENT_UNVERIFIED")), "NONE")

    def test_sdk_context_trace_accepts_only_matching_stage_and_known_enum(self):
        blocked = ("BLOCKED", "SDK_SEND_CONTEXT_CHANGED")
        pending = ("SENT_UNVERIFIED", "SDK_CONTEXT_CHANGED_AFTER_CHECK")
        before = {"context_stage": "BEFORE_NONCE", "context_detail": "SOURCE_CHANGED"}
        after = {"context_stage": "AFTER_PLATFORM_CHECK", "context_detail": "LEASE_EXPIRED"}
        unknown = {"context_stage": "UNREPORTED", "context_detail": "UNREPORTED"}
        self.assertEqual(_safe_sdk_context_trace(before, *blocked), before)
        self.assertEqual(_safe_sdk_context_trace(after, *pending), after)
        self.assertEqual(_safe_sdk_context_trace(after, *blocked), unknown)
        self.assertEqual(_safe_sdk_context_trace(before, *pending), unknown)
        self.assertEqual(_safe_sdk_context_trace({}, *blocked), unknown)
        self.assertEqual(_safe_sdk_context_trace(dict(before, context_detail="private ID"), *blocked), unknown)
        self.assertEqual(_safe_sdk_context_trace(dict(before, context_stage=["BEFORE_NONCE"]), *blocked), unknown)
        self.assertEqual(_safe_sdk_context_trace(before, "BLOCKED", "SEND_PREFLIGHT_CHANGED"), {})

    def test_pdd_native_cancel_detail_reports_only_verified_pre_input_cancellations(self):
        labels = ("BLOCKED", "SEND_NATIVE_CANCELLED")
        event = {"verified_not_sent": True, "cancel_stage": "BEFORE_NATIVE_INPUT",
                 "reason": "SEND_NATIVE_TIMEOUT"}
        self.assertEqual(_safe_pdd_native_cancel_trace(event, *labels),
                         {"cancel_stage": "BEFORE_NATIVE_INPUT", "cancel_reason": "SEND_NATIVE_TIMEOUT"})
        self.assertEqual(_safe_pdd_native_cancel_trace(dict(event, verified_not_sent=False), *labels), {})
        self.assertEqual(_safe_pdd_native_cancel_trace(dict(event, reason="private buyer data",
                                                            cancel_stage=["WAIT_PREPARE"]), *labels),
                         {"cancel_stage": "UNREPORTED", "cancel_reason": "UNREPORTED"})
        self.assertEqual(_safe_pdd_native_cancel_trace(event, "SENT_UNVERIFIED", labels[1]), {})


if __name__ == '__main__':
    unittest.main()
