"""Pilot status reports remain read-only, typed and privacy preserving."""
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

from ui.reception_status_reporter import reception_health_snapshot


def _host(core):
    rows = [dict(session_id="PRIVATE-SESSION", created_at=1, platform="douyin",
                 shop_id="PRIVATE-SHOP", user_id="PRIVATE-USER", identity_verified=True,
                 auto_reply_enabled=False, ai_enabled=True)]
    return NS(registry=NS(list_sessions=Mock(return_value=rows)),
              current_session_id="PRIVATE-SESSION", browsers={}, page_states={}, account_states={},
              fleet=None, store_runtime=None, store_source=None, auto_outcomes={},
              auto_controller=NS(core=core), _deleting_sessions=set())


class PilotStatusReporterTests(unittest.TestCase):
    def test_one_shot_state_is_fixed_vocabulary_and_never_exposes_private_values(self):
        host = _host(NS())
        self.assertNotIn("pilot_once_state", reception_health_snapshot(host))
        for state in ("NEW", "WAIT_READY", "CANCELLED", "FLEET_UNVERIFIED", "REQUESTED", "ERROR"):
            host._pilot_once = NS(state=state, sid="PRIVATE-ID")
            data = reception_health_snapshot(host)
            self.assertEqual(data["pilot_once_state"], state)
            self.assertNotIn("PRIVATE", json.dumps(data))
        host._pilot_once = NS(state="PRIVATE-ERROR", sid="PRIVATE-ID")
        data = reception_health_snapshot(host)
        self.assertEqual(data["pilot_once_state"], "UNREPORTED")
        self.assertNotIn("PRIVATE", json.dumps(data))

    def test_button_diagnostics_are_boolean_and_do_not_include_private_data(self):
        core = NS(pilot_active=lambda sid: False, enable_douyin_pilot=lambda *a: None,
                  disable_douyin_pilot=lambda *a: None)
        host = _host(core)
        record = host.registry.list_sessions.return_value[0]
        host.registry.get = Mock(return_value=record)
        host._disposed = False
        host.fleet = NS(store_metadata=lambda sid: {})
        host.store_runtime = NS(metadata=lambda sid: {})
        host.account_states[host.current_session_id] = "verified"
        host.page_states[host.current_session_id] = ("ready",)
        host.browsers[host.current_session_id] = NS(current_route_kind="chat_url")
        host.auto_controller.prepare_douyin_pilot_authority = lambda sid: None
        host.pilot_button = NS(isEnabled=lambda: False)
        result = reception_health_snapshot(host)["stores"][0]["pilot_button_readiness"]
        self.assertFalse(result["button_enabled"])
        self.assertTrue(all(value is True for key, value in result.items() if key != "button_enabled"))
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_button_diagnostics_sanitize_exceptions(self):
        host = _host(NS())
        host.registry.get = Mock(side_effect=RuntimeError("PRIVATE-ERROR"))
        result = reception_health_snapshot(host)["stores"][0]["pilot_button_readiness"]
        self.assertIs(result["record_valid"], False)
        self.assertEqual(result["errors"]["record_valid"], "RuntimeError")
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_bootstrap_mode_is_reported_only_as_strict_boolean(self):
        for value in (True, False):
            with self.subTest(value=value):
                data = reception_health_snapshot(_host(NS(_douyin_pilot_only=value)))
                self.assertIs(data["douyin_pilot_only"], value)
                self.assertNotIn("PRIVATE", json.dumps(data))
        for value in ("PRIVATE-TEXT", 1, None):
            with self.subTest(value=value):
                data = reception_health_snapshot(_host(NS(_douyin_pilot_only=value)))
                self.assertNotIn("douyin_pilot_only", data)
                self.assertNotIn("PRIVATE", json.dumps(data))

    def test_only_explicit_boolean_is_reported(self):
        for value in (True, False):
            with self.subTest(value=value):
                core = NS(pilot_active=Mock(return_value=value))
                data = reception_health_snapshot(_host(core))
                self.assertIs(data["stores"][0]["douyin_realtime_pilot"], value)
                self.assertNotIn("runtime", data["stores"][0])
                self.assertNotIn("PRIVATE", json.dumps(data))
                core.pilot_active.assert_called_once_with("PRIVATE-SESSION")

    def test_missing_exception_or_non_boolean_are_not_treated_as_active(self):
        class Hostile:
            def __bool__(self):
                raise AssertionError("must not coerce untrusted state")

        for core in (NS(), NS(pilot_active=Mock(side_effect=RuntimeError("PRIVATE-ERROR"))),
                     NS(pilot_active=Mock(return_value="PRIVATE-TEXT")),
                     NS(pilot_active=Mock(return_value=1)),
                     NS(pilot_active=Mock(return_value=Hostile()))):
            with self.subTest(core=type(core).__name__):
                data = reception_health_snapshot(_host(core))
                self.assertNotIn("douyin_realtime_pilot", data["stores"][0])
                self.assertNotIn("PRIVATE", json.dumps(data))

    def test_actual_core_default_is_off(self):
        import tempfile
        from pathlib import Path
        from core.reception_auto_reply import ReceptionAutoReply

        with tempfile.TemporaryDirectory() as folder:
            core = ReceptionAutoReply(ledger_path=Path(folder) / "test.sqlite", generator=lambda job: "")
            row = reception_health_snapshot(_host(core))["stores"][0]
            self.assertIs(row["douyin_realtime_pilot"], False)
            self.assertNotIn("runtime", row)


class PilotActualAdmissionStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_reception_pilot_ingress import PilotIngressTests
        PilotIngressTests.setUpClass()

    def test_real_permit_reports_selection_without_claiming_runtime_or_pending(self):
        from tests.test_reception_pilot_ingress import PilotIngressTests

        fixture = PilotIngressTests("test_process_local_overlay_and_pending_are_both_bounded")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture._enable_pilot()
        host = _host(fixture.core)
        host.registry = fixture.fixture.registry
        host.current_session_id = fixture.sid
        row = reception_health_snapshot(host)["stores"][0]
        self.assertIs(row["douyin_realtime_pilot"], True)
        # The permit is not proof of an active listener or of pending status.
        self.assertNotIn("runtime", row)
        self.assertNotIn("pilot_pending_policy", row)
        self.assertFalse(fixture.fixture.registry.get(fixture.sid)["auto_reply_enabled"])
        self.assertTrue(fixture.runtime.enable(fixture.sid, True)["ready"])
        self.assertIsNone(fixture.runtime.pending_context(fixture.sid))
        self.assertEqual(fixture.fixture.transport.sends, [])


if __name__ == "__main__":
    unittest.main()
