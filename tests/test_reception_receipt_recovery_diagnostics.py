"""Recovery telemetry uses only fixed local codes and temporary data."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests import test_reception_receipt_recovery as fixture_module
from tests import test_native_auto_reply as native_fixture
from ui.reception_auto_reply import NativeAutoReplyController
from ui.reception_status_reporter import _receipt_recovery_state, reception_health_snapshot
from tests import test_reception_status_reporter as reporter_fixture


class ReceiptRecoveryDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_module.ReceiptRecoveryTests.setUpClass()

    def setUp(self):
        self.fixture = fixture_module.ReceiptRecoveryTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.recovery = self.fixture.recovery

    def test_diagnostic_read_does_not_query_store_or_page(self):
        self.recovery.store.list_unresolved = Mock(side_effect=AssertionError("not a read"))
        state = self.recovery.diagnostic_snapshot()
        self.assertEqual(state["state"], "NOT_SCANNED")
        self.assertIsNone(state["last_scan_batch_count"])
        self.recovery.store.list_unresolved.assert_not_called()
        self.assertEqual(self.fixture.page.scripts, [])

    def test_no_matching_account_and_account_page_not_ready_are_distinguished(self):
        self.fixture.controller.host.registry.list_sessions = lambda: []
        self.recovery.tick()
        self.assertEqual(self.recovery.diagnostic_snapshot()["state"], "NO_MATCHING_ACCOUNT")
        self.fixture.controller.host.registry.list_sessions = lambda: [self.fixture.session]
        self.fixture.controller.host.page_states[self.fixture.sid] = ("loading", "PRIVATE-ERROR")
        self.recovery.tick()
        state = self.recovery.diagnostic_snapshot()
        self.assertEqual(state["state"], "MATCHED_ACCOUNT_NOT_READY")
        self.assertEqual(state["last_scan_batch_count"], 1)
        self.assertNotIn("PRIVATE", json.dumps(state))
        self.assertEqual(self.fixture.page.scripts, [])

    def test_ambiguous_account_and_active_send_do_not_start_a_read(self):
        other = dict(self.fixture.session, session_id="other")
        host = self.fixture.controller.host
        host.registry = SimpleNamespace(get=lambda sid: self.fixture.session if sid == self.fixture.sid else other,
            list_sessions=lambda: [self.fixture.session, other])
        host.browsers["other"] = SimpleNamespace(page=fixture_module.Page())
        host.account_states["other"] = "verified"
        host.page_states["other"] = ("ready", "")
        self.recovery.tick()
        self.assertEqual(self.recovery.diagnostic_snapshot()["state"], "AMBIGUOUS_ACCOUNT_BINDING")
        self.fixture.controller._sends[self.fixture.sid] = object()
        self.fixture.controller._sends["other"] = object()
        self.recovery.tick()
        self.assertEqual(self.recovery.diagnostic_snapshot()["state"], "SOME_SEND_IN_PROGRESS")
        self.assertEqual(self.fixture.page.scripts, [])

    def test_failed_store_read_is_visible_without_leaking_exception(self):
        self.recovery.store.list_unresolved = Mock(side_effect=RuntimeError("PRIVATE-DATABASE-PATH"))
        self.recovery.tick()
        state = self.recovery.diagnostic_snapshot()
        self.assertEqual(state["state"], "STORE_OR_SESSION_UNAVAILABLE")
        self.assertIsNone(state["last_scan_batch_count"])
        self.assertNotIn("PRIVATE", json.dumps(state))

    def test_health_snapshot_uses_local_recovery_state_without_extra_reads(self):
        self.fixture.controller.host.registry.list_sessions = lambda: []
        self.recovery.tick()
        report = reporter_fixture.ReceptionStatusReporterTests()
        report.setUp()
        report.host.auto_controller = SimpleNamespace(_receipt_recovery_init="CREATED",
            _receipt_recovery=self.recovery)
        self.recovery.store.list_unresolved = Mock(side_effect=AssertionError("unexpected extra read"))
        result = reception_health_snapshot(report.host)
        self.recovery.store.list_unresolved.assert_not_called()
        self.assertEqual(result["pdd_receipt_recovery"]["state"], "NO_MATCHING_ACCOUNT")
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_read_progress_pending_confirmation_and_last_scan(self):
        self.recovery.tick()
        self.assertEqual(self.recovery.diagnostic_snapshot()["state"], "CHECKING_ACCOUNT")
        self.fixture.page.respond(self.fixture.identity())
        self.assertEqual(self.recovery.diagnostic_snapshot()["state"], "CHECKING_HISTORY")
        ticket = self.recovery._work["ticket"]
        pending = self.fixture.db.envelope(ticket, self.fixture.record.context)
        pending.update(status="PENDING", raw=None)
        self.fixture.page.respond(pending)
        self.assertEqual(self.recovery.diagnostic_snapshot()["state"], "WAITING_PLATFORM")
        self.recovery.tick()
        self.fixture.finish_history(ticket)
        state = self.recovery.diagnostic_snapshot()
        self.assertEqual((state["state"], state["last_result"]), ("CONFIRMED", "CONFIRMED"))
        self.recovery.tick()
        self.assertEqual(self.recovery.diagnostic_snapshot()["state"], "NO_UNRESOLVED")
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_result"], "CONFIRMED")

    def test_browser_rejection_preserves_unresolved_receipt_and_reports_fixed_code(self):
        self.recovery.tick()
        self.fixture.page.respond(self.fixture.identity())
        self.fixture.page.respond({"status": "REJECTED", "reason": "RECEIPT_HISTORY_TIMEOUT"})
        state = self.recovery.diagnostic_snapshot()
        self.assertEqual((state["last_result"], state["last_reason"]), ("UNVERIFIED", "RECEIPT_HISTORY_TIMEOUT"))
        self.assertEqual(len(self.recovery.store.list_unresolved()), 1)

    def test_completed_read_reports_evidence_gap_without_exporting_response(self):
        ticket = self.fixture.begin_history()
        context = self.fixture.record.context
        sent, source = self.fixture.db.rows(context)
        sent["content"] = "PRIVATE-OUTBOUND"
        self.fixture.page.respond(self.fixture.db.envelope(ticket, context, [sent, source]))
        self.fixture.page.respond(self.fixture.identity())
        controller = SimpleNamespace(_receipt_recovery_init="CREATED", _receipt_recovery=self.recovery)
        result = _receipt_recovery_state(controller)
        self.assertEqual((result["last_result"], result["last_reason"], result["last_detail"]),
                         ("UNVERIFIED", "RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS", "OUTBOUND_DIFFERENT_SHOP_TEXT"))
        self.assertEqual(result["last_stage"], "final_identity")
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(self.fixture.db.status(context), "SENT_UNVERIFIED")
        self.assertEqual(self.fixture.results, [])

    def test_buyer_isolation_requires_a_delivery_only_block_and_idle_controller(self):
        host = self.recovery.host
        sid = host.registry.list_sessions()[0]["session_id"]
        host.fleet = SimpleNamespace(store_metadata=Mock(return_value={"phase": "BLOCKED",
            "reason": "STORE_DELIVERY_UNVERIFIED"}), _explicit_pause=set())
        stopped = dict(enabled=False, pending=False, in_flight=False, unverified_dispatch=False)
        self.recovery.controller.shutdown_state = Mock(return_value=stopped)
        self.assertTrue(self.recovery._can_isolate_idle_store(sid))
        for flag in stopped:
            with self.subTest(flag=flag):
                stopped[flag] = True
                self.assertFalse(self.recovery._can_isolate_idle_store(sid))
                stopped[flag] = False
        host.fleet._explicit_pause.add(sid)
        self.assertFalse(self.recovery._can_isolate_idle_store(sid))
        host.fleet._explicit_pause.clear()
        host.fleet.store_metadata.return_value["reason"] = "STOP_UNVERIFIED"
        self.assertFalse(self.recovery._can_isolate_idle_store(sid))

    def test_reporter_never_exports_arbitrary_diagnostic_values(self):
        raw = {"state": "PRIVATE-TOKEN", "last_result": "PRIVATE-MESSAGE", "timer_active": True,
            "disposed": False, "last_scan_batch_count": True, "customer": "PRIVATE-CUSTOMER"}
        controller = SimpleNamespace(_receipt_recovery_init="CREATED",
            _receipt_recovery=SimpleNamespace(diagnostic_snapshot=Mock(return_value=raw)))
        result = _receipt_recovery_state(controller)
        self.assertEqual((result["state"], result["last_result"]), ("UNREPORTED", "UNREPORTED"))
        self.assertNotIn("last_scan_batch_count", result)
        self.assertNotIn("PRIVATE", json.dumps(result))
        for init in ("NOT_REQUIRED", "INIT_FAILED"):
            controller._receipt_recovery_init = init
            self.assertEqual(_receipt_recovery_state(controller), {"initialization": init})
        controller._receipt_recovery_init = "CREATED"
        controller._receipt_recovery.diagnostic_snapshot.side_effect = RuntimeError("PRIVATE")
        self.assertEqual(_receipt_recovery_state(controller), {"initialization": "STATUS_UNAVAILABLE"})

    def test_real_controller_reports_initialization_failure_without_exception_contents(self):
        native_fixture.NativeAutoReplyTests.setUpClass()
        fixture = native_fixture.NativeAutoReplyTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        with patch("ui.reception_receipt_recovery.PddReceiptRecovery", side_effect=RuntimeError("PRIVATE-TOKEN")):
            controller = NativeAutoReplyController(fixture.host, core=fixture.core,
                transport=fixture.transport, receipt_store=object(), autostart=False)
        self.addCleanup(controller.dispose)
        self.assertEqual(_receipt_recovery_state(controller), {"initialization": "INIT_FAILED"})

