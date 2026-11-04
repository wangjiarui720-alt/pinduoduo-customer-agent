"""Receive-status diagnostics over real runtime/coordinator and synthetic sources."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import test_reception_store_runtime as fixtures
from tests.test_reception_fleet_reconnect import Harness


class SourceMetadataStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def runtime_fixture(self):
        case = fixtures.ReceptionStoreRuntimeTests(
            "test_recheck_records_fixed_failure_without_exception_payload")
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.assertTrue(case.runtime.enable(case.sid, True)["ready"])
        return case, case.runtime._runs[case.sid]

    def test_unreadable_metadata_pauses_without_claiming_known_receive_loss(self):
        for kind in ("absent", "exception", "none", "list", "flag_none", "flag_integer"):
            with self.subTest(kind=kind):
                case, run = self.runtime_fixture()
                if kind == "exception":
                    case.source.metadata = Mock(side_effect=RuntimeError("private"))
                elif kind != "absent":
                    value = {"none": None, "list": [], "flag_none": {"receive_result_unverified": None},
                             "flag_integer": {"receive_result_unverified": 1}}[kind]
                    case.source.metadata = Mock(return_value=value)
                case.source.status.emit(case.sid, run.token, "PAUSED")
                state = case.runtime.metadata(case.sid)
                self.assertEqual((state["enabled"], state["phase"], state["reason"]),
                                 (False, "PAUSED", "SOURCE_STATUS_UNVERIFIED"))
                self.assertFalse(case.controller.is_enabled(case.sid))
                self.assertEqual(case.source.stopped, [(case.sid, run.token)])

    def test_native_omitted_false_and_true_receive_warning_contract(self):
        for metadata, reason in (({}, "SOURCE_NOT_READY"),
                                 ({"receive_result_unverified": False}, "SOURCE_NOT_READY"),
                                 ({"receive_result_unverified": True}, "RECEIVE_RESULT_UNVERIFIED")):
            with self.subTest(metadata=metadata):
                case, run = self.runtime_fixture()
                case.source.metadata = Mock(return_value=metadata)
                case.source.status.emit(case.sid, run.token, "PAUSED")
                self.assertEqual(case.runtime.metadata(case.sid)["reason"], reason)

    def test_metadata_read_reentering_manual_pause_does_not_override_it(self):
        case, run = self.runtime_fixture()
        def pause_then_return(_sid):
            case.runtime.enable(case.sid, False)
            return {}
        case.source.metadata = Mock(side_effect=pause_then_return)
        case.source.status.emit(case.sid, run.token, "PAUSED")
        self.assertEqual(case.runtime.metadata(case.sid)["reason"], "EXPLICIT_PAUSE")
        self.assertFalse(case.controller.is_enabled(case.sid))

    def test_stale_status_does_not_read_metadata_or_pause_current_run(self):
        case, _ = self.runtime_fixture()
        case.source.metadata = Mock(side_effect=RuntimeError("must not be read"))
        case.source.status.emit(case.sid, object(), "PAUSED")
        self.assertTrue(case.runtime.metadata(case.sid)["enabled"])
        case.source.metadata.assert_not_called()

    def test_unverified_status_is_not_accepted_as_transient_recovery_cause(self):
        h = Harness()
        h.start()
        h.retire(reason="ACCOUNT_CHECK_TIMEOUT")
        h.adapter.states["a"]["reason"] = "SOURCE_STATUS_UNVERIFIED"
        # A paused production runtime retains its reason when disable is
        # repeated; the generic fake normally replaces it with EXPLICIT_PAUSE.
        original_set_enabled = h.adapter.set_enabled
        def set_enabled(sid, enabled):
            preserve = not enabled and h.adapter.states[sid].get("reason") == "SOURCE_STATUS_UNVERIFIED"
            result = original_set_enabled(sid, enabled)
            if preserve:
                h.adapter.states[sid]["reason"] = "SOURCE_STATUS_UNVERIFIED"
            return result
        h.adapter.set_enabled = set_enabled
        h.c.tick()
        self.assertEqual(h.adapter.runs["a"], 1)
        self.assertFalse(h.c.store_metadata("a")["enabled"])
        self.assertEqual(h.c.store_metadata("a")["recovery_reason"], "RECOVERY_BACKEND_STOPPED")


if __name__ == "__main__":
    unittest.main()
