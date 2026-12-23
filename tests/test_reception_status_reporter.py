import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QRegion

from ui.reception_status_reporter import reception_health_snapshot, ReceptionStatusReporter


class ReceptionStatusReporterTests(unittest.TestCase):
    def test_compact_reply_pacing_reports_clipped_and_minimized_separately_from_selection(self):
        from ui.reception_status_reporter import _reply_pacing_navigation

        page = object()
        bounds = QRect(0, 0, 180, 32)
        selector = NS(isVisible=lambda: True, currentData=lambda: "pacing", rect=lambda: bounds,
                      visibleRegion=lambda: QRegion(bounds))
        window = NS(reception_pacing_view=page, stackedWidget=NS(currentWidget=lambda: page),
                    _ai_workspace_routes={page: "pacing"}, _compact_ai_selector=selector,
                    isMinimized=lambda: False)
        host = NS(window=lambda: window)
        self.assertTrue(_reply_pacing_navigation(host)["entry_visible"])
        selector.visibleRegion = lambda: QRegion(QRect(0, 0, 90, 32))
        self.assertEqual(_reply_pacing_navigation(host),
                         {"mode": "compact", "selected": True, "entry_visible": False})
        selector.visibleRegion = lambda: QRegion(bounds).subtracted(QRegion(QRect(80, 0, 20, 32)))
        self.assertEqual(_reply_pacing_navigation(host),
                         {"mode": "compact", "selected": True, "entry_visible": False})
        selector.visibleRegion = lambda: QRegion(bounds)
        window.isMinimized = lambda: True
        self.assertEqual(_reply_pacing_navigation(host),
                         {"mode": "minimized", "page_active": True, "entry_visible": False})
        window.stackedWidget.currentWidget = lambda: object()
        self.assertEqual(_reply_pacing_navigation(host),
                         {"mode": "minimized", "page_active": False, "entry_visible": False})

    def test_sidebar_observation_preserves_badge_and_accessibility_mismatch(self):
        names = ("值班中 0", "已登录 10", "PRIVATE-TAB-LABEL")
        self.host.session_filter = NS(
            count=lambda: 3,
            tabData=("duty", "verified", "pending").__getitem__,
            accessibleTabName=names.__getitem__,
            _counts={0: 10, 1: 10, 2: 0},
        )
        snapshot = reception_health_snapshot(self.host)
        self.assertEqual(snapshot["sidebar"], {
            "duty": {"badge": 10, "accessible": 0},
            "verified": {"badge": 10, "accessible": 10},
            "pending": {"badge": 0, "accessible": None},
        })
        self.assertNotIn("PRIVATE-TAB-LABEL", json.dumps(snapshot))

    def test_sidebar_avatar_observation_only_reports_aggregate_states(self):
        rows = self.host.registry.list_sessions()
        sid = rows[0]["session_id"]
        platform = rows[0]["platform"]
        items = [
            NS(data={Qt.ItemDataRole.UserRole: sid,
                     Qt.ItemDataRole.AccessibleTextRole: "PRIVATE-SHOP · 头像占位"}.get),
            NS(data={Qt.ItemDataRole.UserRole: "group:header",
                     Qt.ItemDataRole.AccessibleTextRole: "头像图片已载入"}.get),
        ]
        self.host.shop_list = NS(count=lambda: len(items), item=items.__getitem__)
        self.host.session_filter = NS(currentIndex=lambda: 1, tabData=lambda index: "verified")
        snapshot = reception_health_snapshot(self.host)
        self.assertEqual(snapshot["sidebar_avatars"], {
            platform: {"loaded": 0, "placeholder": 1, "unknown": 0},
        })
        self.assertNotIn("PRIVATE-SHOP", json.dumps(snapshot))
        self.assertEqual(snapshot["sidebar_selected_filter"], "verified")
        self.host.session_filter.tabData = lambda index: "PRIVATE-FILTER"
        self.assertNotIn("sidebar_selected_filter", reception_health_snapshot(self.host))

    def test_runtime_recheck_reason_is_fixed_vocabulary_only(self):
        from ui.reception_status_reporter import _fixed_state
        self.assertEqual(_fixed_state({'last_recheck_failure': 'STORE_RUNTIME_SOURCE_UNVERIFIED'})[
            'last_recheck_failure'], 'STORE_RUNTIME_SOURCE_UNVERIFIED')
        self.assertNotIn('PRIVATE_TOKEN', str(_fixed_state({'last_recheck_failure': 'PRIVATE_TOKEN'})))

    def test_store_guard_reasons_and_answer_present_are_reported_without_private_data(self):
        for reason in ("STORE_DELIVERY_UNVERIFIED", "STORE_GUARD_UNAVAILABLE", "STORE_GUARD_IDENTITY_UNVERIFIED"):
            with self.subTest(reason=reason):
                self.fleet.store_metadata.return_value = {
                    "phase": "BLOCKED", "reason": reason, "preflight_reason": reason,
                    "last_reply_phase": "ANSWER_PRESENT", "customer": "PRIVATE-CUSTOMER"}
                self.host.auto_outcomes["private-session-one"] = ("ANSWER_PRESENT", "PRIVATE-TEXT")
                data = reception_health_snapshot(self.host)
                fleet = data["stores"][0]["fleet"]
                self.assertEqual(fleet["reason"], reason)
                self.assertEqual(fleet["preflight_reason"], reason)
                self.assertEqual(fleet["last_reply_phase"], "ANSWER_PRESENT")
                self.assertEqual(data["stores"][0]["last_outcome"], "ANSWER_PRESENT")
                self.assertNotIn("PRIVATE", json.dumps(data))

        self.fleet.store_metadata.return_value = {
            "phase": "BLOCKED", "reason": "STORE_GUARD_PRIVATE_CUSTOMER",
            "last_reply_phase": "ANSWER_PRESENT_PRIVATE_CUSTOMER"}
        self.host.auto_outcomes["private-session-one"] = ("ANSWER_PRESENT_PRIVATE_CUSTOMER", "PRIVATE-TEXT")
        data = reception_health_snapshot(self.host)
        self.assertEqual(data["stores"][0]["fleet"]["reason"], "UNREPORTED")
        self.assertEqual(data["stores"][0]["fleet"]["last_reply_phase"], "UNREPORTED")
        self.assertEqual(data["stores"][0]["last_outcome"], "UNREPORTED")
        self.assertNotIn("PRIVATE", json.dumps(data))

    def test_receipt_last_reason_is_filtered_again_at_reporting_boundary(self):
        from ui.reception_receipt_recovery import RECEIPT_DIAGNOSTIC_REASONS
        from ui.reception_status_reporter import _receipt_recovery_state
        raw = {"state": "READ_UNVERIFIED", "last_result": "UNVERIFIED", "timer_active": True}
        recovery = NS(diagnostic_snapshot=Mock(return_value=raw))
        controller = NS(_receipt_recovery_init="CREATED", _receipt_recovery=recovery)
        for reason in RECEIPT_DIAGNOSTIC_REASONS | {"NONE", "UNREPORTED"}:
            with self.subTest(reason=reason):
                raw["last_reason"] = reason
                self.assertEqual(_receipt_recovery_state(controller)["last_reason"], reason)
        for reason in ("PRIVATE-CUSTOMER", "RECEIPT_PRIVATE_TOKEN", 1, None):
            with self.subTest(reason=reason):
                raw["last_reason"] = reason
                result = _receipt_recovery_state(controller)
                self.assertEqual(result["last_reason"], "UNREPORTED")
                self.assertNotIn("PRIVATE", json.dumps(result))

    def test_dispatch_history_is_bounded_and_contains_only_fixed_statuses(self):
        from ui.reception_status_reporter import _fixed_state
        raw={"dispatch_diagnostics":{"transitions":[{"status":"QUEUED","previous":None,"text":"PRIVATE"}]*20+
            [{"status":"WAITING_BUYER_RECEIPT","previous":"HANDOFF","buyer_id":"PRIVATE"},
             {"status":"PRIVATE","previous":"QUEUED"},{"status":"FOCUS","previous":{"private":"value"}}]}}
        result=_fixed_state(raw)["dispatch_diagnostics"]
        self.assertEqual(len(result["transitions"]),10)
        self.assertEqual(result["transitions"][-1], {"status":"WAITING_BUYER_RECEIPT","previous":"HANDOFF"})
        self.assertNotIn("PRIVATE",json.dumps(result))

    def test_dispatch_report_keeps_panel_answer_separate_from_send_completion(self):
        from ui.reception_status_reporter import _fixed_state
        diagnostics = {"transitions": [
            {"status": "ANSWER_PRESENT", "previous": "FOCUS", "outgoing_id": "PRIVATE"},
            {"status": "COMPLETED", "previous": "HANDOFF"},
        ]}
        result = _fixed_state({"dispatch_diagnostics": diagnostics})["dispatch_diagnostics"]
        self.assertEqual(result["transitions"], [
            {"status": "ANSWER_PRESENT", "previous": "FOCUS"},
            {"status": "COMPLETED", "previous": "HANDOFF"},
        ])

    def setUp(self):
        self.rows = [dict(session_id="private-session-one", created_at=1.0, platform="douyin",
            display_name="PRIVATE-SHOP-NAME", shop_id="PRIVATE-SHOP-ID", user_id="PRIVATE-USER-ID",
            profile_dir="PRIVATE-PROFILE", identity_verified=True, auto_reply_enabled=True, ai_enabled=True),
            dict(session_id="private-session-two", created_at=2.0, platform="pinduoduo",
            display_name="PRIVATE-SECOND-NAME", identity_verified=True, auto_reply_enabled=False, ai_enabled=False)]
        state = dict(phase="RUNNING", reason="BASELINE_READY", enabled=True, ready=True,
            queued=0, unverified_dispatch=False, text="PRIVATE-CUSTOMER-TEXT", cookies="PRIVATE-COOKIE",
            shop_id="PRIVATE-SHOP-ID", diagnostics={"token": "PRIVATE-TOKEN"})
        self.fleet = NS(store_metadata=Mock(return_value=state), metadata=Mock(return_value={
            "phase": "PARTIAL", "total": 2, "ready": 1, "checking": 0, "checked": 1,
            "stores": {"private-session-one": state}}), pdd=NS(metadata=Mock(return_value={
                "phase": "STOPPED", "reason": "PDD_OBSERVER_NOT_PREPARED", "enabled": False})))
        self.host = NS(registry=NS(list_sessions=Mock(return_value=self.rows)), _disposed=False,
            current_session_id="private-session-one", browsers={"private-session-one":NS(current_route_kind="chat_url")},
            page_states={"private-session-one":("ready", "PRIVATE-TEXT")},
            account_states={"private-session-one":"unverified"}, fleet=self.fleet,
            store_runtime=NS(metadata=Mock(return_value=state)),
            store_source=NS(config=NS(port=45555), metadata=Mock(return_value=state)),
            auto_outcomes={}, _deleting_sessions=set())

    def test_snapshot_never_exports_customer_account_profile_or_raw_error(self):
        encoded = json.dumps(reception_health_snapshot(self.host))
        self.assertNotIn("PRIVATE-", encoded)
        self.assertNotIn("private-session", encoded)
        self.assertNotIn("cookies", encoded)
        self.assertNotIn("diagnostics", encoded)
        data = json.loads(encoded)
        self.assertEqual(data["selected_shop"], "shop-1")
        self.assertEqual(data["stores"][1]["alias"], "shop-2")

    def test_snapshot_distinguishes_suspended_renderer_from_loading_metadata(self):
        sid = self.host.current_session_id
        self.host.page_states[sid] = ("loading", "PRIVATE-TEXT")
        self.host.browsers[sid]._suspended = True
        row = reception_health_snapshot(self.host)["stores"][0]
        self.assertTrue(row["renderer_suspended"])
        self.assertEqual(row["page_state"], "loading")

    def test_workspace_observation_distinguishes_current_page_and_last_rendered_heading(self):
        host = self.host
        sid = host.current_session_id
        active = host.browsers[sid]
        active.title = Mock(return_value="PRIVATE-PAGE-TITLE")
        host.pages = NS(currentWidget=Mock(return_value=active))
        host.isVisible = Mock(return_value=True)
        host._embedded_page_epoch = 3
        host._workspace_heading_state = (sid, 3, "unverified", "merchant")
        self.assertEqual(reception_health_snapshot(host)["workspace"], {
            "widget_visible": True, "shows_selected_browser": True, "page_route": "chat_url",
            "heading_state": "unverified", "heading_route": "merchant",
        })
        # A view change invalidates the old label as evidence for the new page.
        host.pages.currentWidget.return_value = NS(current_route_kind="PRIVATE-URL")
        host._embedded_page_epoch += 1
        host.isVisible.return_value = False
        snapshot = reception_health_snapshot(host)
        self.assertEqual(snapshot["workspace"], {
            "widget_visible": False, "shows_selected_browser": False, "page_route": None,
            "heading_state": "unobserved", "heading_route": None,
        })
        active.title.assert_not_called()
        self.assertNotIn("PRIVATE-", json.dumps(snapshot))

    def test_reception_state_is_normalized_single_discrete_state(self):
        from ui.reception_status_reporter import _reception_state
        self.assertEqual(_reception_state({"phase": "RUNNING", "reason": "BACKEND_READY"}), "LISTENING")
        self.assertEqual(_reception_state({"phase": "BLOCKED", "reason": "LOGIN_REQUIRED"}), "AWAITING_LOGIN")
        self.assertEqual(_reception_state({"phase": "PAUSED", "reason": "PAGE_LOAD_FAILED"}), "FAILED")
        self.assertEqual(_reception_state({"phase": "PAUSED", "reason": "RECEIVE_RESULT_UNVERIFIED"}), "FAILED")
        self.assertEqual(_reception_state({"phase": "BLOCKED", "reason": "INITIALIZING"}), "INITIALIZING")
        self.assertEqual(_reception_state({"phase": "PREPARING", "reason": "LOGIN_AND_SOURCE_CHECK"}), "INITIALIZING")
        starting = {"phase": "STARTING", "reason": "EXPLICIT_START"}
        blocked_source = {"phase": "BLOCKED", "reason": "RECEIVE_RESULT_UNVERIFIED"}
        self.assertEqual(_reception_state(starting, blocked_source), "FAILED")
        running = {"phase": "RUNNING", "reason": "BACKEND_READY"}
        self.assertEqual(_reception_state(running, blocked_source), "FAILED")
        self.assertEqual(_reception_state(running, dict(blocked_source, phase="READY")), "LISTENING")
        self.assertEqual(_reception_state(starting, dict(blocked_source, phase="READY")), "INITIALIZING")
        self.assertEqual(_reception_state({"phase": "PAUSED", "reason": "EXPLICIT_PAUSE"}), "PAUSED")
        self.assertEqual(_reception_state({"phase": "OFF", "reason": "NOT_ENABLED"}), "OFF")
        self.assertEqual(_reception_state(None), "UNAVAILABLE")

    def test_snapshot_exports_normalized_reception_state(self):
        self.fleet.store_metadata.return_value = {"phase": "RUNNING", "reason": "BACKEND_READY",
            "enabled": True, "ready": True}
        store = reception_health_snapshot(self.host)["stores"][0]
        self.assertEqual(store["reception_state"], "LISTENING")

    def test_failed_startup_and_reconnect_are_visible_in_the_snapshot(self):
        self.fleet.store_metadata.return_value = {
            "phase": "OFF", "reason": "NOT_ENABLED", "enabled": False, "ready": False,
            "recovery_phase": "BLOCKED", "recovery_reason": "STARTUP_WAIT_RETRY",
        }
        store = reception_health_snapshot(self.host)["stores"][0]
        self.assertEqual(store["reception_state"], "BLOCKED")
        self.assertEqual(store["fleet"]["reason"], "NOT_ENABLED")
        self.assertEqual(store["fleet"]["recovery_reason"], "STARTUP_WAIT_RETRY")
        self.fleet.store_metadata.return_value = {
            "phase": "RECONNECTING", "reason": "LOGIN_AND_SOURCE_CHECK",
            "enabled": False, "ready": False, "reconnecting": True, "recovery_phase": "PREPARING",
        }
        store = reception_health_snapshot(self.host)["stores"][0]
        self.assertEqual(store["reception_state"], "RECONNECTING")

    def test_overview_category_distinguishes_requests_recovery_and_current_readiness(self):
        from ui.reception_status_reporter import reception_status_category

        session = {"platform": "pinduoduo", "auto_reply_enabled": False, "identity_verified": True}
        ready = {"phase": "RUNNING", "reason": "BACKEND_READY", "enabled": True, "ready": True}
        stopped = {"phase": "OFF", "reason": "NOT_ENABLED", "enabled": False, "ready": False}
        cases = (
            (ready, "ready"),
            (dict(ready, dispatch_pending=True, unverified_dispatch=True), "ready"),
            (dict(ready, stop_unverified=True), "attention"),
            (dict(ready, last_reply_phase="SENT_UNVERIFIED"), "attention"),
            (dict(ready, enabled=False), "attention"),
            (dict(ready, ready=1), "attention"),
            (dict(ready, platform="douyin"), "attention"),
            (dict(ready, reason="RECEIVE_RESULT_UNVERIFIED"), "attention"),
            (dict(stopped, preflight_phase="CHECKING"), "preparing"),
            (dict(stopped, phase="PREPARING", reason="LOGIN_AND_SOURCE_CHECK"), "preparing"),
            (dict(stopped, phase="RECONNECTING", reconnecting=True), "reconnecting"),
            (dict(stopped, phase="BLOCKED", reason="LOGIN_REQUIRED"), "attention"),
            (dict(stopped, recovery_phase="BLOCKED"), "attention"),
            (dict(stopped, phase="PAUSED", reason="EXPLICIT_PAUSE"), "off"),
            (dict(stopped, phase="BLOCKED", reason="PILOT_OTHER_STORE_DISABLED"), "off"),
            (dict(stopped, phase="BLOCKED", reason="SHOP_ALREADY_ACTIVE"), "off"),
            (dict(stopped, desired=True), "attention"),
            (stopped, "off"),
        )
        for state, expected in cases:
            with self.subTest(state=state):
                self.assertEqual(reception_status_category(state, session), expected)
        self.assertEqual(reception_status_category(stopped, dict(session, auto_reply_enabled=True)), "attention")
        self.assertEqual(reception_status_category(ready, dict(session, identity_verified=False)), "attention")
        self.assertEqual(reception_status_category(dict(ready, platform="douyin"),
                         dict(session, platform="douyin"), account_state="unverified"), "attention")
        self.assertEqual(reception_status_category(None, session), "attention")

    def test_cached_decision_has_fixed_reason_scores_without_source_or_identifiers(self):
        from core.reception_auto_reply import ReplyOutcome
        self.host.auto_controller = NS(core=NS(last_outcomes={"private-session-one":
            ReplyOutcome("DRAFT_REVIEW", "knowledge_unavailable", "PRIVATE-JOB", "PRIVATE-REPLY")}))
        self.host.auto_candidates = {"private-session-one": ("PRIVATE-QUESTION", "PRIVATE-REPLY",
            "intent=other(0.95) auto=0.90 anger=0.00 refund_risk=0.01; gate=ok")}
        data = reception_health_snapshot(self.host)
        decision = data["stores"][0]["decision"]
        self.assertEqual(decision["last_reason"], "knowledge_unavailable")
        self.assertEqual(decision["last_candidate_verdict"]["auto"], 0.9)
        self.assertFalse(decision["can_send"])
        self.assertNotIn("PRIVATE-", json.dumps(data))
        self.assertNotIn("private-session", json.dumps(data))

    def test_listener_readiness_and_unverified_reply_are_reported_independently(self):
        from core.reception_auto_reply import ReplyOutcome
        sid = "private-session-one"
        self.host.auto_outcomes[sid] = ("ARMED", "PRIVATE-TEXT")
        self.host.auto_controller = NS(core=NS(last_outcomes={
            sid: ReplyOutcome("SENT_UNVERIFIED", "delivery_unverified_no_retry"),
        }))
        store = reception_health_snapshot(self.host)["stores"][0]
        self.assertEqual(store["last_outcome"], "ARMED")
        self.assertEqual(store["decision"]["last_status"], "SENT_UNVERIFIED")
        self.assertEqual(store["decision"]["last_reason"], "delivery_unverified_no_retry")
        self.assertNotIn("PRIVATE", json.dumps(store))

    def test_private_or_unavailable_decision_summary_never_enters_health(self):
        from core.reception_auto_reply import ReplyOutcome
        self.host.auto_controller = NS(core=NS(last_outcomes={"private-session-one":
            ReplyOutcome("DRAFT_REVIEW", "jev_unavailable")}))
        self.host.auto_candidates = {"private-session-one": ("PRIVATE-QUESTION", "PRIVATE-REPLY",
            "jev_unavailable(PRIVATE-URL-OR-TOKEN)")}
        data = reception_health_snapshot(self.host)
        self.assertEqual(data["stores"][0]["decision"]["last_candidate_verdict"], {"available": False})
        self.assertNotIn("PRIVATE-", json.dumps(data))

    def test_source_first_failure_projects_fixed_codes_without_becoming_permission(self):
        value = {"schema_version": 1, "scope": "source_run", "diagnostic_only": True, "values_redacted": True,
            "run_sequence": 2, "current_run": False, "retire_count": 1, "first_retire": None,
            "first_failure": {"stage": "SOURCE_RETIRE", "reason": "SOURCE_UNVERIFIED", "request_action": "poll",
                "response_observed": True, "response_action": "poll", "response_status": "EXPIRED",
                "first_diagnostic": "NONE", "run_present": True, "run_active": True, "run_acknowledged": True,
                "context_ready": True, "context_stopping": False, "request_pending": True, "run_sequence": 2,
                "queue_count": 0, "binary_pending_count": 0, "PRIVATE_EXTRA": "PRIVATE-TOKEN"},
            "private_scope": {"customer": "PRIVATE-CUSTOMER"}}
        self.host.store_source.metadata.return_value = {"source_run_retirement": value}
        result = reception_health_snapshot(self.host)["stores"][0]["source"]["source_run_retirement"]
        self.assertTrue(result["diagnostic_only"])
        self.assertEqual(result["first_failure"]["response_status"], "EXPIRED")
        self.assertEqual(result["first_failure"]["request_action"], "poll")
        self.assertNotIn("PRIVATE", json.dumps(result))
        result["first_failure"]["reason"] = "changed-copy"
        self.assertEqual(value["first_failure"]["reason"], "SOURCE_UNVERIFIED")

    def test_source_failure_unknown_strings_truthy_flags_and_bad_counts_are_sanitized(self):
        self.host.store_source.metadata.return_value = {"source_run_retirement": {
            "schema_version": 1, "scope": "source_run", "diagnostic_only": True, "values_redacted": True,
            "run_sequence": True, "current_run": 1, "retire_count": -1,
            "first_failure": {"reason": "PRIVATE_ACCOUNT", "stage": "PRIVATE_STAGE", "response_status": "PRIVATE_BODY",
                "queue_count": True, "run_present": 1}}}
        result = reception_health_snapshot(self.host)["stores"][0]["source"]["source_run_retirement"]
        self.assertEqual(result["first_failure"]["reason"], "UNREPORTED")
        self.assertNotIn("run_sequence", result)
        self.assertNotIn("current_run", result)
        self.assertNotIn("queue_count", result["first_failure"])
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_source_diagnostics_never_compare_unknown_scope_or_stage_objects(self):
        from ui.reception_status_reporter import _fixed_source_retirement

        class Hostile:
            def __eq__(self, other):
                raise AssertionError("must not compare unknown objects")

            __ne__ = __eq__

        class HostileString(str):
            __eq__ = Hostile.__eq__
            __ne__ = Hostile.__eq__

        for value in (Hostile(), HostileString("source_run")):
            raw = {"schema_version": 1, "scope": value, "diagnostic_only": True, "values_redacted": True}
            self.assertIsNone(_fixed_source_retirement(raw))
            raw["scope"] = "source_run"
            raw["first_failure"] = {"stage": value}
            self.assertEqual(_fixed_source_retirement(raw)["first_failure"]["stage"], "UNREPORTED")

    def test_saved_identity_and_preferences_do_not_report_live_readiness(self):
        row = reception_health_snapshot(self.host)["stores"][0]
        self.assertTrue(row["saved_identity_verified"])
        self.assertEqual(row["live_browser_identity"], "unverified")
        self.assertTrue(row["auto_preference"])
        self.assertEqual(reception_health_snapshot(self.host)["stores"][1]["page_state"], "not_opened")

    def test_exception_and_untrusted_reason_are_sanitized(self):
        self.host.store_source.metadata.side_effect = RuntimeError("PRIVATE-ERROR-TOKEN")
        self.fleet.pdd.metadata.return_value = {"phase":"PRIVATE-NAME", "reason":"User name 123",
            "ready":"true", "queued": True}
        data = reception_health_snapshot(self.host)
        self.assertEqual(data["stores"][0]["source"]["reason"], "STATUS_UNAVAILABLE")
        self.assertEqual(data["stores"][1]["backend"], {"phase":"UNREPORTED", "reason":"UNREPORTED"})
        self.assertNotIn("PRIVATE-ERROR", json.dumps(data))

    def test_uppercase_private_values_are_not_fixed_status_codes(self):
        self.fleet.pdd.metadata.return_value = {"phase":"PRIVATE_CUSTOMER_123", "reason":"PRIVATE_SHOP_456"}
        data = reception_health_snapshot(self.host)
        self.assertEqual(data["stores"][1]["backend"], {"phase":"UNREPORTED", "reason":"UNREPORTED"})
        self.assertNotIn("PRIVATE_", json.dumps(data))

    def test_recovery_codebooks_match_coordinator_contract(self):
        from ui.reception_fleet import RECOVERY_PHASES, RECOVERY_REASONS
        from ui.reception_status_reporter import _RECOVERY_PHASES, _RECOVERY_REASONS

        self.assertEqual(_RECOVERY_PHASES, RECOVERY_PHASES)
        self.assertEqual(_RECOVERY_REASONS, RECOVERY_REASONS)

    def test_known_recovery_metadata_preserves_only_fixed_public_values(self):
        from ui.reception_fleet import RECOVERY_PHASES, RECOVERY_REASONS

        for phase in RECOVERY_PHASES:
            with self.subTest(phase=phase):
                self.fleet.store_metadata.return_value = {"phase": "RECONNECTING", "desired": True,
                    "reconnecting": True, "recovery_phase": phase, "recovery_reason": "SOCKET_TIMEOUT",
                    "retry_count": 3, "retry_in_seconds": 2.5, "error": "PRIVATE-ERROR",
                    "binding": {"shop_id": "PRIVATE-SHOP"}, "retry_payload": "PRIVATE-TEXT"}
                row = reception_health_snapshot(self.host)["stores"][0]["fleet"]
                self.assertEqual(row, {"phase": "RECONNECTING", "desired": True, "reconnecting": True,
                    "recovery_phase": phase, "recovery_reason": "SOCKET_TIMEOUT",
                    "retry_count": 3, "retry_in_seconds": 2.5})
                self.assertNotIn("PRIVATE", json.dumps(row))
        for reason in RECOVERY_REASONS:
            with self.subTest(reason=reason):
                self.fleet.store_metadata.return_value = {"phase": "RECONNECTING", "reason": reason,
                    "recovery_reason": reason}
                self.assertEqual(reception_health_snapshot(self.host)["stores"][0]["fleet"],
                    {"phase": "RECONNECTING", "reason": reason, "recovery_reason": reason})

    def test_recovery_codes_reject_private_malformed_and_unrelated_public_values(self):
        class PublicString(str):
            pass

        for phase, reason in (("PRIVATE-CUSTOMER", "PRIVATE-ERROR-TOKEN"),
                ("RECONNECTING", "SENT_UNVERIFIED"), ("WAIT_CLEANUP", "jev_rejected"),
                (None, None), (True, 1), (["OFF"], {"reason": "OFF"}),
                (PublicString("OFF"), PublicString("SOCKET_ERROR"))):
            with self.subTest(phase_type=type(phase).__name__, reason_type=type(reason).__name__):
                self.fleet.store_metadata.return_value = {"recovery_phase": phase, "recovery_reason": reason}
                value = reception_health_snapshot(self.host)["stores"][0]["fleet"]
                expected_phase = "WAIT_CLEANUP" if type(phase) is str and phase == "WAIT_CLEANUP" else "UNREPORTED"
                self.assertEqual(value, {"recovery_phase": expected_phase, "recovery_reason": "UNREPORTED"})
                self.assertNotIn("PRIVATE", json.dumps(value))

    def test_recovery_intent_flags_require_exact_booleans(self):
        for value in (False, True):
            with self.subTest(valid=value):
                self.fleet.store_metadata.return_value = {"desired": value, "reconnecting": value}
                self.assertEqual(reception_health_snapshot(self.host)["stores"][0]["fleet"],
                    {"desired": value, "reconnecting": value})
        for value in (None, 0, 1, 1.0, "true", [], {}):
            with self.subTest(invalid_type=type(value).__name__):
                self.fleet.store_metadata.return_value = {"desired": value, "reconnecting": value}
                self.assertEqual(reception_health_snapshot(self.host)["stores"][0]["fleet"], {})

    def test_aggregate_reconnecting_accepts_only_bounded_integer_counts(self):
        for count in (0, 1, 100000000):
            with self.subTest(valid=count):
                self.fleet.metadata.return_value = {"phase": "RECONNECTING", "reconnecting": count}
                self.assertEqual(reception_health_snapshot(self.host)["fleet"],
                    {"phase": "RECONNECTING", "reconnecting": count})
        for value in (None, False, True, -1, 100000001, 1.0, float("nan"), float("inf"), "1", [], {}):
            with self.subTest(invalid_type=type(value).__name__):
                self.fleet.metadata.return_value = {"reconnecting": value}
                self.assertEqual(reception_health_snapshot(self.host)["fleet"], {})

    def test_backend_delivery_pending_exports_fixed_reason_and_exact_boolean_flag(self):
        for pending in (False, True):
            with self.subTest(valid=pending):
                self.fleet.store_metadata.return_value = {"phase": "RECONNECTING",
                    "reason": "BACKEND_DELIVERY_PENDING", "dispatch_pending": pending,
                    "dispatch_ticket": "PRIVATE-TICKET", "deadline": "PRIVATE-DEADLINE"}
                value = reception_health_snapshot(self.host)["stores"][0]["fleet"]
                self.assertEqual(value, {"phase": "RECONNECTING", "reason": "BACKEND_DELIVERY_PENDING",
                    "dispatch_pending": pending})
                self.assertNotIn("PRIVATE", json.dumps(value))
        for pending in (None, 0, 1, 1.0, "true", [], {}):
            with self.subTest(invalid_type=type(pending).__name__):
                self.fleet.store_metadata.return_value = {"dispatch_pending": pending}
                self.assertEqual(reception_health_snapshot(self.host)["stores"][0]["fleet"], {})
        self.fleet.store_metadata.return_value = {"phase": "STOP_UNVERIFIED", "reason": "UNKNOWN_SEND_RESULT",
            "unverified_dispatch": True, "dispatch_pending": False}
        self.assertEqual(reception_health_snapshot(self.host)["stores"][0]["fleet"],
            {"phase": "STOP_UNVERIFIED", "reason": "UNKNOWN_SEND_RESULT",
             "unverified_dispatch": True, "dispatch_pending": False})

    def test_recovery_retry_counts_reject_booleans_coercion_and_out_of_bounds(self):
        class RetryInt(int):
            pass

        for count in (0, 1, 100000000):
            with self.subTest(valid=count):
                self.fleet.store_metadata.return_value = {"retry_count": count}
                self.assertEqual(reception_health_snapshot(self.host)["stores"][0]["fleet"], {"retry_count": count})
        for value in (None, False, True, -1, 100000001, 1.0, "1", RetryInt(1)):
            with self.subTest(invalid_type=type(value).__name__):
                self.fleet.store_metadata.return_value = {"retry_count": value}
                self.assertEqual(reception_health_snapshot(self.host)["stores"][0]["fleet"], {})

    def test_recovery_retry_delay_accepts_only_finite_bounded_real_numbers(self):
        class RetryFloat(float):
            pass

        for delay in (0, 0.0, 0.25, 30, 30.0):
            with self.subTest(valid=delay):
                self.fleet.store_metadata.return_value = {"retry_in_seconds": delay}
                self.assertEqual(reception_health_snapshot(self.host)["stores"][0]["fleet"],
                    {"retry_in_seconds": delay})
        for value in (None, False, True, -0.01, 30.01, float("nan"), float("inf"), -float("inf"),
                "1", [], {}, 10 ** 400, RetryFloat(1.0)):
            with self.subTest(invalid_type=type(value).__name__):
                self.fleet.store_metadata.return_value = {"retry_in_seconds": value}
                result = reception_health_snapshot(self.host)
                self.assertEqual(result["stores"][0]["fleet"], {})
                json.dumps(result, allow_nan=False)

    def test_absent_recovery_metadata_does_not_invent_desired_or_reconnecting_state(self):
        data = reception_health_snapshot(self.host)
        for key in ("desired", "reconnecting", "recovery_phase", "recovery_reason", "retry_count", "retry_in_seconds"):
            with self.subTest(key=key):
                self.assertNotIn(key, data["stores"][0]["fleet"])
                self.assertNotIn(key, data["fleet"])

    def test_tuple_outcome_only_exports_known_kind_and_discards_detail(self):
        self.host.auto_outcomes["private-session-one"] = ("SENT", "PRIVATE_CUSTOMER_123")
        data = reception_health_snapshot(self.host)
        self.assertEqual(data["stores"][0]["last_outcome"], "SENT")
        self.assertNotIn("PRIVATE_CUSTOMER_123", json.dumps(data))
        self.host.auto_outcomes["private-session-one"] = ("PRIVATE_CUSTOMER_123", "PRIVATE_TEXT")
        data = reception_health_snapshot(self.host)
        self.assertEqual(data["stores"][0]["last_outcome"], "UNREPORTED")

    def test_fixed_engine_rejection_is_visible_without_arbitrary_lowercase(self):
        self.fleet.pdd.metadata.return_value = {"phase":"RUNNING", "last_reply_phase":"HELD",
            "last_reply_reason":"jev_rejected", "draft_available":True}
        value = reception_health_snapshot(self.host)["stores"][1]["backend"]
        self.assertEqual(value["last_reply_reason"], "jev_rejected")
        self.fleet.pdd.metadata.return_value["last_reply_reason"] = "private_customer_123"
        self.assertEqual(reception_health_snapshot(self.host)["stores"][1]["backend"]["last_reply_reason"], "UNREPORTED")

    def test_dual_source_contract_and_format_are_explicit_fixed_codes(self):
        self.host.store_source.metadata.return_value = {"phase": "ACTIVE", "reason": "CDP_DUAL_DELIVERY_READY",
            "contract": "owned_store_cdp_dual_delivery_v6", "content": "PRIVATE-TEXT"}
        self.host.store_runtime.metadata.return_value = {"delivery_contract": "owned_store_cdp_dual_delivery_v6",
            "delivery_origin": "owned_cdp_websocket_text_or_binary"}
        row = reception_health_snapshot(self.host)["stores"][0]
        self.assertEqual(row["source"]["reason"], "CDP_DUAL_DELIVERY_READY")
        self.assertEqual(row["source"]["contract"], "owned_store_cdp_dual_delivery_v6")
        self.assertEqual(row["runtime"]["delivery_origin"], "owned_cdp_websocket_text_or_binary")
        self.host.store_source.metadata.return_value["contract"] = "private_customer_id"
        self.host.store_runtime.metadata.return_value["delivery_origin"] = "PRIVATE-ORIGIN"
        data = reception_health_snapshot(self.host)
        self.assertEqual(data["stores"][0]["source"]["contract"], "UNREPORTED")
        self.assertEqual(data["stores"][0]["runtime"]["delivery_origin"], "UNREPORTED")
        self.assertNotIn("PRIVATE", json.dumps(data))

    def test_binary_counters_are_bounded_and_explicitly_source_wide(self):
        self.host.store_source.metadata.return_value = {"phase":"ACTIVE", "last_frame_sequence":12,
            "joined_events":1, "diagnostics":{"scope":"source_instance", "counts":{
                "receipt":7, "joined":1, "decode_callbacks":True, "decode_unknown":-1,
                "private_customer_123":99}, "customer":"PRIVATE-TEXT"}}
        value = reception_health_snapshot(self.host)["stores"][0]["source"]
        self.assertEqual(value["last_frame_sequence"], 12)
        self.assertEqual(value["joined_events"], 1)
        self.assertEqual(value["binary_diagnostics"], {"scope":"source_instance", "counts":{"receipt":7,"joined":1}})
        self.assertNotIn("PRIVATE", json.dumps(value))
        self.assertNotIn("private_customer", json.dumps(value))

    def test_decoder_rejection_codebooks_are_visible_only_as_source_instance_counts(self):
        from ui.reception_binary_decoder import _CANDIDATE_CODES, _LAYOUT_CODES

        candidate = {key: 2 for key in _CANDIDATE_CODES | {"OTHER"}}
        layout = {key: 3 for key in _LAYOUT_CODES | {"OTHER"}}
        decoder = {"worker_ready": True, "closed": False, "pending": 1, "capacity": 4,
            "counts": {"accepted": 9, "decoded": 8, "candidates": 1, "unknown": 7,
                "stale": 0, "rejected": 0, "failures": 0},
            "diagnostics": {"candidate_diagnostics": candidate, "layout_diagnostics": layout}}
        self.host.store_source.metadata.return_value = {"phase": "ACTIVE", "binary_decoder": decoder}
        value = reception_health_snapshot(self.host)["stores"][0]["source"]["binary_decoder"]
        self.assertEqual(value, {"scope": "source_instance", "worker_ready": True, "closed": False,
            "pending": 1, "capacity": 4, "counts": decoder["counts"],
            "diagnostics": {"candidate_diagnostics": candidate, "layout_diagnostics": layout}})
        self.assertEqual(value["counts"]["unknown"], 7)
        self.assertEqual(value["diagnostics"]["candidate_diagnostics"]["REQUIRED_METADATA_MISSING"], 2)

    def test_decoder_projection_rejects_private_keys_bad_types_and_unbounded_counts(self):
        self.host.store_source.metadata.return_value = {"binary_decoder": {
            "scope": "PRIVATE-SESSION", "worker_ready": 1, "closed": "false", "pending": True, "capacity": 5,
            "reason": "PRIVATE-RAW-ERROR", "message_id": "PRIVATE-ID", "content": "PRIVATE-BODY",
            "counts": {"accepted": True, "decoded": -1, "candidates": 1000000001, "unknown": 0,
                "stale": 1.5, "rejected": "2", "failures": 1000000000, "PRIVATE-ID": 3},
            "diagnostics": {
                "candidate_diagnostics": {"READ_FAILED": True, "PROTOBUF_INVALID": -1,
                    "CONTENT_UNVERIFIED": 1000000001, "REQUIRED_METADATA_MISSING": 4,
                    "PRIVATE-CUSTOMER-ID": 1, "METADATA_UNVERIFIED": "PRIVATE-TEXT"},
                "layout_diagnostics": {"READ_FAILED": 1.0, "SCHEMA_PATH_NOT_FOUND": 3, "PRIVATE-ID": 9},
                "required_metadata_samples": [{"shop_id": "PRIVATE-SHOP", "content": "PRIVATE-TEXT"}],
                "close_snapshot": {"token": "PRIVATE-TOKEN"}, "PRIVATE-ID": 99}}}
        data = reception_health_snapshot(self.host)
        value = data["stores"][0]["source"]["binary_decoder"]
        self.assertEqual(value, {"scope": "source_instance", "counts": {"unknown": 0, "failures": 1000000000},
            "diagnostics": {"candidate_diagnostics": {"REQUIRED_METADATA_MISSING": 4},
                "layout_diagnostics": {"SCHEMA_PATH_NOT_FOUND": 3}}})
        encoded = json.dumps(data)
        self.assertNotIn("PRIVATE", encoded)
        self.assertNotIn("required_metadata_samples", encoded)
        self.assertNotIn("close_snapshot", encoded)

    def test_decoder_instance_counts_are_detached_not_summed_or_attributed_to_each_shop(self):
        self.rows.append(dict(session_id="private-session-three", created_at=3.0, platform="douyin"))
        decoder = {"worker_ready": False, "closed": True, "pending": 0, "capacity": 4,
            "counts": {"unknown": 6}, "diagnostics": {"candidate_diagnostics": {"READ_FAILED": 2},
                "layout_diagnostics": {"PROTOBUF_INVALID": 4}}}
        self.host.store_source.metadata.return_value = {"binary_decoder": decoder}
        data = reception_health_snapshot(self.host)
        first, third = (data["stores"][index]["source"]["binary_decoder"] for index in (0, 2))
        self.assertEqual(first, third)
        self.assertEqual(first["scope"], "source_instance")
        self.assertEqual(first["counts"]["unknown"], 6)
        self.host.store_source.metadata.assert_has_calls([
            unittest.mock.call("private-session-one"), unittest.mock.call("private-session-two"),
            unittest.mock.call("private-session-three")])
        # The source/runtime/focus blocks now also run for the pinduoduo row.
        self.assertEqual(self.host.store_source.metadata.call_count, 3)
        first["counts"]["unknown"] = 99
        first["diagnostics"]["candidate_diagnostics"]["READ_FAILED"] = 99
        self.assertEqual(third["counts"]["unknown"], 6)
        self.assertEqual(decoder["counts"]["unknown"], 6)
        self.assertEqual(decoder["diagnostics"]["candidate_diagnostics"]["READ_FAILED"], 2)

    def test_source_failure_projects_only_known_codes(self):
        self.host.store_source.metadata.return_value = {"last_source_failure": {
            "action": "poll", "check": "native_source_event_unverified",
            "diagnostics": ["INGRESS_SOURCE_CHANGED", "PRIVATE-DIAGNOSTIC", {}],
            "account": "PRIVATE-ACCOUNT"}}
        state = reception_health_snapshot(self.host)["stores"][0]["source"]
        self.assertEqual(state["last_source_failure"], {"action": "poll",
            "check": "native_source_event_unverified", "diagnostics": ["INGRESS_SOURCE_CHANGED"]})
        self.assertNotIn("PRIVATE", json.dumps(state))

    def test_source_status_distinguishes_poll_expiry_during_cleanup(self):
        self.host.store_source.metadata.return_value = {
            "phase": "STOPPING", "reason": "SOURCE_LEASE_EXPIRED",
            "last_source_failure": {"action": "poll", "check": "native_source_poll_lease_expired",
                                    "diagnostics": []},
        }
        state = reception_health_snapshot(self.host)["stores"][0]["source"]
        self.assertEqual((state["phase"], state["reason"]), ("STOPPING", "SOURCE_LEASE_EXPIRED"))
        self.assertEqual(state["last_source_failure"]["check"], "native_source_poll_lease_expired")

    def test_receive_unverified_cause_is_preserved_without_exposing_arbitrary_codes(self):
        source = self.host.store_source.metadata
        for cause, expected in (
            ("RECEIVE_MARK_FAILED_REQUEST", "RECEIVE_MARK_FAILED_REQUEST"),
            ("RECEIVE_MARK_RETIRE", "RECEIVE_MARK_RETIRE"),
            ("RECEIVE_MARK_PRIVATE_CUSTOMER", "UNREPORTED"),
        ):
            with self.subTest(cause=cause):
                source.return_value = {"phase": "BLOCKED", "receive_result_unverified": True,
                    "receive_unverified_cause": cause, "receive_unverified_marked_seconds": 17}
                state = reception_health_snapshot(self.host)["stores"][0]["source"]
                self.assertEqual(state["receive_unverified_cause"], expected)
                self.assertEqual(state["receive_unverified_marked_seconds"], 17)
                self.assertNotIn("PRIVATE", json.dumps(state))

    def test_receive_unverified_detail_only_reports_bounded_evidence_while_blocked(self):
        source = self.host.store_source.metadata
        source.return_value = {"phase": "BLOCKED", "receive_result_unverified": True,
            "receive_unverified_cause": "RECEIVE_MARK_RECEIVED", "receive_unverified_detail": {
                "action": "stop", "check": "handoff_sequence_unverified", "cleanup_reason": "expired",
                "pending_count": 2, "cleanup_verified": True, "start_acknowledged": False,
                "diagnostics": ["INGRESS_JOIN_EXPIRED", "PRIVATE-DIAGNOSTIC"], "shop_id": "PRIVATE-SHOP",
            }}
        state = reception_health_snapshot(self.host)["stores"][0]["source"]
        self.assertEqual(state["receive_unverified_detail"], {
            "action": "stop", "check": "handoff_sequence_unverified", "cleanup_reason": "expired",
            "pending_count": 2, "cleanup_verified": True, "start_acknowledged": False,
            "diagnostics": ["INGRESS_JOIN_EXPIRED"],
        })
        self.assertNotIn("PRIVATE", json.dumps(state))
        source.return_value["receive_result_unverified"] = False
        self.assertNotIn("receive_unverified_detail", reception_health_snapshot(self.host)["stores"][0]["source"])

    def test_receive_retire_reports_safe_scope_classification(self):
        for check in ("scope_changed", "cleanup_scope_unverified", "shop-private-value"):
            with self.subTest(check=check):
                self.host.store_source.metadata.return_value = {
                    "phase": "BLOCKED",
                    "receive_result_unverified": True,
                    "receive_unverified_cause": "RECEIVE_MARK_RETIRE",
                    "receive_unverified_detail": {"action": "stop", "check": check},
                }
                state = reception_health_snapshot(self.host)["stores"][0]["source"]
                if check == "shop-private-value":
                    self.assertNotIn("receive_unverified_detail", state)
                else:
                    self.assertEqual(state["receive_unverified_detail"], {"action": "stop", "check": check})

    def test_missing_or_malformed_decoder_metadata_does_not_invent_readiness(self):
        for malformed in (None, [], "PRIVATE-TEXT", True):
            with self.subTest(value_type=type(malformed).__name__):
                self.host.store_source.metadata.return_value = {"binary_decoder": malformed}
                self.assertNotIn("binary_decoder", reception_health_snapshot(self.host)["stores"][0]["source"])
        self.host.store_source.metadata.return_value = {"binary_decoder": {
            "worker_ready": False, "closed": False, "pending": -1, "capacity": True,
            "counts": [], "diagnostics": {"candidate_diagnostics": [], "layout_diagnostics": "PRIVATE-TEXT"}}}
        value = reception_health_snapshot(self.host)["stores"][0]["source"]["binary_decoder"]
        self.assertEqual(value, {"scope": "source_instance", "worker_ready": False, "closed": False})

    def test_focus_checks_and_first_rejection_export_no_message_or_account_values(self):
        self.host.store_runtime.metadata.return_value = {"phase":"PAUSED", "last_focus_rejection":"FOCUS_CHANGED"}
        self.host.store_focus = NS(metadata=Mock(return_value={"phase":"IDLE", "fresh_capture_checks":4,
            "last_read_result":"NORMALIZED", "last_read_checks":{"at_latest":False,"is_unreplied":True,
                "customer_matches":True,"shop_id":"PRIVATE-SHOP","untrusted_flag":True},
            "last_read_diagnostics":["COMPOSER_UNAVAILABLE", "MANUAL_INPUT_PRESENT",
                                     "CONVERSATION_NATIVE_HISTORY_EMPTY", "SDK_TARGET_MESSAGE_SCOPE_CHANGED", "PRIVATE-CONTENT", {}],
            "last_action_result":{"status":"FOCUS_INVOKED","invoked":True,"reason":"FOCUS_SNAPSHOT_REQUIRED",
                "message_id":"PRIVATE-MESSAGE","text":"PRIVATE-TEXT"},
            "last_failure":{"reason":"LOCAL_REVOKED","phase":"READ","capture_reason":None,
                "cookie":"PRIVATE-COOKIE"}}))
        row = reception_health_snapshot(self.host)["stores"][0]
        self.assertEqual(row["runtime"]["last_focus_rejection"], "FOCUS_CHANGED")
        self.assertEqual(row["focus"]["last_read_checks"], {"at_latest":False,"is_unreplied":True,"customer_matches":True})
        self.assertEqual(row["focus"]["last_action_result"]["status"], "FOCUS_INVOKED")
        self.assertIsNone(row["focus"]["last_failure"]["capture_reason"])
        self.assertEqual(row["focus"]["last_read_diagnostics"], [
            "COMPOSER_UNAVAILABLE", "MANUAL_INPUT_PRESENT", "CONVERSATION_NATIVE_HISTORY_EMPTY",
            "SDK_TARGET_MESSAGE_SCOPE_CHANGED"])
        self.assertNotIn("PRIVATE", json.dumps(row))
        self.assertNotIn("untrusted_flag", json.dumps(row))

    def test_focus_capture_reason_whitelist_preserves_codes_and_redacts_unknown(self):
        for reason in ('focus_ownership_unverified', 'focus_scope_unverified',
                       'focus_binding_unverified', 'focus_held_page_unverified',
                       'focus_profile_unverified', 'focus_scope_changed', 'OTHER'):
            with self.subTest(reason=reason):
                self.host.store_focus = NS(metadata=Mock(return_value={'last_failure': {
                    'reason':'CAPTURE_FAILED', 'phase':'IDLE', 'capture_reason':reason,
                    'customer':'PRIVATE-CUSTOMER'}}))
                row = reception_health_snapshot(self.host)['stores'][0]['focus']
                self.assertEqual(row['last_failure']['capture_reason'], reason)
                self.assertNotIn('PRIVATE', json.dumps(row))
        self.host.store_focus = NS(metadata=Mock(return_value={'last_failure': {
            'reason':'CAPTURE_FAILED', 'phase':'IDLE', 'capture_reason':'PRIVATE-ACCOUNT'}}))
        row = reception_health_snapshot(self.host)['stores'][0]['focus']
        self.assertEqual(row['last_failure']['capture_reason'], 'UNREPORTED')
        self.assertNotIn('PRIVATE', json.dumps(row))

    def test_pending_runtime_codebook_covers_both_platform_readers(self):
        from core.reception_pdd_pending_runtime import PDD_PENDING_RUNTIME_PHASES
        from ui.reception_status_reporter import _PENDING_REPLY_PHASES

        self.assertEqual(_PENDING_REPLY_PHASES, PDD_PENDING_RUNTIME_PHASES |
                         {"READ_TIMEOUT", "SOURCE_MANAGED", "PARTIAL", "UNSUPPORTED"})

    def test_page_managed_pending_does_not_invent_empty_backlog_counts(self):
        self.host.store_source.metadata.return_value = {"pending_replies": {
            "phase": "SOURCE_MANAGED", "can_send": False}}
        result = reception_health_snapshot(self.host)["stores"][0]["source"]["pending_replies"]
        self.assertEqual(result, {"phase": "SOURCE_MANAGED", "can_send": False})

    def test_douyin_partial_scan_counts_and_fixed_reasons_survive_redaction(self):
        self.host.store_source.metadata.return_value = {"pending_replies": {
            "phase": "PARTIAL", "candidate_count": 0, "scanned_count": 32, "total_count": 300,
            "skipped": {"latest_unverified": 12, "inactive": 20, "message_unverified": True,
                "history_limit": -1, "PRIVATE_CUSTOMER": 1},
            "diagnostics": ["PENDING_LATEST_UNVERIFIED", "PRIVATE_TEXT"], "can_send": True}}
        result = reception_health_snapshot(self.host)["stores"][0]["source"]["pending_replies"]
        self.assertEqual(result["phase"], "PARTIAL")
        self.assertEqual((result["scanned_count"], result["total_count"]), (32, 300))
        self.assertEqual(result["skipped"], {"latest_unverified": 12, "inactive": 20})
        self.assertEqual(result["diagnostics"], ["PENDING_LATEST_UNVERIFIED"])

    def test_pending_samples_export_counts_without_identifiers_or_text(self):
        identity = {"conversation_id": "private-conversation", "buyer_id": "private-buyer",
                    "message_id": "private-message"}
        self.host.store_source.metadata.return_value = {"pending_replies": {
            "diagnostics": [],
            "card_replies": [identity, {}],
            "agent_tails": [identity],
            "watchdog": [{"c": "private-prefix", "r": "user", "t": "text", "h": "private-preview"}],
            "stuck": [{"c": "private-prefix", "s": "closed"}, {"c": "invalid", "s": []}],
        }}
        result = reception_health_snapshot(self.host)["stores"][0]["source"]["pending_replies"]
        for key in ("card_replies", "agent_tails", "watchdog", "stuck"):
            self.assertEqual(result[f"{key}_sample_count"], 1)
            self.assertNotIn(key, result)
        self.assertNotIn("private-", repr(result))
        with tempfile.TemporaryDirectory() as folder:
            reporter, _ = self.make_reporter(folder)
            written = reporter.path.read_bytes()
            persisted = json.loads(written)["stores"][0]["source"]["pending_replies"]
            self.assertEqual(persisted, result)
            for value in (*identity.values(), "private-prefix", "private-preview"):
                self.assertNotIn(value.encode(), written)
        self.assertFalse(result["can_send"])
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_pending_submission_blockers_are_bounded_and_redacted(self):
        from ui.reception_status_reporter import _fixed_state

        pending = {"phase": "PARTIAL", "candidate_count": 1, "last_submission_count": 2,
                   "last_blocked_count": 2, "last_blocked_reasons": {
                       "OBLIGATION_AWAITING_BUYER_RECEIPT": 1, "OBLIGATION_AWAITING_CONFIRMATION": 1}}
        result = _fixed_state({"pending_replies": pending})["pending_replies"]
        self.assertEqual(result["last_submission_count"], 2)
        self.assertEqual(result["last_blocked_reasons"], pending["last_blocked_reasons"])
        pending["last_blocked_reasons"] = {"PRIVATE-CONTEXT": 2}
        result = _fixed_state({"pending_replies": pending})["pending_replies"]
        self.assertNotIn("last_blocked_count", result)
        self.assertNotIn("PRIVATE-CONTEXT", str(result))

    def test_pending_io_and_candidates_never_grant_send_or_export_private_refs(self):
        self.host.store_source.metadata.return_value = {"pending_replies": {
            "phase": "VERIFYING", "reason": "PDD_PENDING_RUNTIME_VERIFYING_TAIL",
            "last_failure": "PDD_PENDING_RUNTIME_OFF", "candidate_count": 3, "queued_total": 1,
            "read_count": 5, "blocked_count": 2, "page": 2, "io_busy": True, "armed": True,
            "running": True, "disposed": False, "can_send": True, "in_flight": True,
            "reference": "PRIVATE-BUYER", "run_token": "PRIVATE-TOKEN"}}
        result = reception_health_snapshot(self.host)["stores"][0]["source"]["pending_replies"]
        self.assertEqual(result["phase"], "VERIFYING")
        self.assertEqual(result["page"], 2)
        self.assertTrue(result["io_busy"])
        self.assertFalse(result["can_send"])
        self.assertNotIn("in_flight", result)
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_pending_runtime_unknown_values_are_not_evaluated_or_coerced(self):
        class Hostile:
            def __hash__(self):
                raise AssertionError("unknown values must not be hashed")

            def __eq__(self, other):
                raise AssertionError("unknown values must not be compared")

        self.host.store_source.metadata.return_value = {"pending_replies": {
            "phase": Hostile(), "reason": Hostile(), "last_failure": "PRIVATE-ERROR",
            "candidate_count": True, "queued_total": "1", "read_count": -1, "page": True,
            "io_busy": 1, "armed": "true", "running": True}}
        result = reception_health_snapshot(self.host)["stores"][0]["source"]["pending_replies"]
        self.assertEqual(result, {"phase": "UNREPORTED", "can_send": False, "running": True,
                                  "reason": "UNREPORTED", "last_failure": "UNREPORTED"})

    def test_read_only_snapshot_never_calls_enable_or_page_probe(self):
        self.fleet.store_metadata.return_value = {"phase": "RECONNECTING", "desired": True,
            "reconnecting": True, "recovery_phase": "RETRY_WAIT", "recovery_reason": "SOCKET_ERROR",
            "retry_count": 2, "retry_in_seconds": 5}
        self.host.store_source.start = Mock(side_effect=AssertionError("must not start"))
        self.host.store_source.tick = Mock(side_effect=AssertionError("must not tick"))
        self.host._probe_open_accounts = Mock(side_effect=AssertionError("must not probe"))
        self.fleet.start = Mock(side_effect=AssertionError("must not enable"))
        reception_health_snapshot(self.host)
        self.fleet.start.assert_not_called()
        self.host.store_source.start.assert_not_called()
        self.host.store_source.tick.assert_not_called()
        self.host._probe_open_accounts.assert_not_called()

    def make_reporter(self, folder):
        self.now = 100.0
        with patch("ui.reception_status_reporter.QTimer") as timer:
            reporter = ReceptionStatusReporter(self.host, Path(folder)/"status.json", clock=lambda:self.now)
        return reporter, timer.return_value

    def test_atomic_file_and_bounded_heartbeat(self):
        with tempfile.TemporaryDirectory() as folder:
            reporter, _ = self.make_reporter(folder)
            before = reporter.path.read_bytes()
            with patch("ui.reception_status_reporter.os.replace") as replace:
                self.assertTrue(reporter.poll())
                replace.assert_not_called()
            self.now += 6
            self.assertTrue(reporter.poll())
            self.assertEqual(json.loads(reporter.path.read_text())["host_state"], "running")
            self.assertEqual(list(Path(folder).glob("*.tmp")), [])
            self.assertNotIn(b"PRIVATE-", before)

    def test_failed_replace_preserves_previous_report_and_removes_temporary(self):
        with tempfile.TemporaryDirectory() as folder:
            reporter, _ = self.make_reporter(folder)
            before = reporter.path.read_bytes()
            self.host.account_states["private-session-one"] = "verified"
            with patch("ui.reception_status_reporter.os.replace", side_effect=OSError("PRIVATE-PATH")):
                self.assertFalse(reporter.poll())
            self.assertEqual(reporter.path.read_bytes(), before)
            self.assertEqual(list(Path(folder).glob("*.tmp")), [])

    def test_stop_records_stopped_without_changing_store_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            reporter, timer = self.make_reporter(folder)
            self.assertTrue(reporter.stop())
            timer.stop.assert_called_once()
            self.assertEqual(json.loads(reporter.path.read_text())["host_state"], "stopped")
            self.assertTrue(self.rows[0]["auto_reply_enabled"])

    def test_missing_fleet_does_not_imply_source_or_backend_ready(self):
        self.host.fleet = None
        self.host.store_source = None
        self.host.store_runtime = None
        data = reception_health_snapshot(self.host)
        self.assertNotIn("fleet", data)
        self.assertNotIn("source", data["stores"][0])
        self.assertNotIn("backend", data["stores"][1])


if __name__ == "__main__":
    unittest.main()
