"""PDD native account gate and local pre-dispatch result; synthetic data only."""
import copy
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import reception_dom as dom
from tests import test_reception_dom as generic_fixtures
from tests import test_reception_pinduoduo_send_closure as pdd_fixtures
from tests import test_reception_account_readiness as account_fixtures
import ui.reception_auto_reply as controller


class PddNativeAccountBuilderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        harness = pdd_fixtures.PddReaderHarnessTests("test_loaded_native_ids_are_scoped_and_trigger_remains_last")
        cls.frame = harness.run_harness(dom.build_snapshot_script("pinduoduo"))["result"]

    def test_native_failed_or_missing_account_blocks_locally(self):
        for kind in ("expired", "network", "missing", "unverified"):
            with self.subTest(kind=kind):
                raw = copy.deepcopy(self.frame)
                if kind == "expired":
                    raw["account_state"]["login_expired"] = True
                elif kind == "network":
                    raw["account_state"]["network_error"] = True
                elif kind == "missing":
                    raw.pop("account_state")
                else:
                    raw["account_identity_verified"] = False
                result = controller._sdk_local_rejection(dom.build_send_script("pinduoduo", raw, "synthetic"))
                self.assertEqual(result["status"], "BLOCKED")
                self.assertFalse(result["submitted"])
                self.assertFalse(result["confirmed"])

    def test_valid_native_and_generic_keep_existing_contract(self):
        raw = copy.deepcopy(self.frame)
        raw.pop("account_state")
        raw.pop("account_identity_verified")
        self.assertIsNone(controller._sdk_local_rejection(
            dom.build_send_script("pinduoduo", raw, "synthetic", generic_fixtures.PROFILE)))
        self.assertIsNone(controller._sdk_local_rejection(
            dom.build_send_script("pinduoduo", self.frame, "synthetic")))

    def test_native_local_block_queues_no_page_activity_or_input(self):
        raw = copy.deepcopy(self.frame)
        raw["account_state"]["login_expired"] = True
        operations, results = [], []
        page = SimpleNamespace(runJavaScript=lambda *args: operations.append("page"))
        with patch("ui.reception_native_input.owned_input_target", side_effect=lambda *a: operations.append("target")), \
                patch("ui.reception_native_input.hold_owned_page_active", side_effect=lambda *a: operations.append("hold")), \
                patch("ui.reception_native_input.send_owned_enter", side_effect=lambda *a: operations.append("enter")):
            controller.OwnedPageTransport().send(page, {"platform": "pinduoduo", "session_id": "synthetic"},
                None, raw, "synthetic", results.append, authorized=lambda: True)
        self.assertEqual(operations, [])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "BLOCKED")
        self.assertFalse(results[0]["confirmed"])
        self.assertTrue(results[0]["verified_not_sent"])
        self.assertFalse(results[0]["side_effect_started"])

    def test_local_block_settles_exact_reservation_without_sender_or_unknown(self):
        account_fixtures.AccountReadinessTests.setUpClass()
        fixture = account_fixtures.AccountReadinessTests("test_verified_account_still_permits_valid_new_job")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.arm()
        fixture.observe(fixture.frame("101"))
        fixture.observe(fixture.frame("102"))
        fixture.f.spin(lambda: fixture.sid in fixture.controller._prepared and fixture.sid in fixture.controller._pending)
        self.assertEqual(fixture.controller._pending[fixture.sid]["kind"], "before_send")
        prepared = fixture.controller._prepared[fixture.sid]
        actual = controller.OwnedPageTransport(clock=lambda: fixture.f.now)
        actual.snapshot = fixture.f.transport.snapshot
        fixture.controller.transport = actual
        operations = []
        raw = fixture.frame("102")
        raw["account_state"]["login_expired"] = True
        with patch("ui.reception_native_input.owned_input_target", side_effect=lambda *a: operations.append("target")), \
                patch("ui.reception_native_input.hold_owned_page_active", side_effect=lambda *a: operations.append("hold")), \
                patch("ui.reception_native_input.send_owned_enter", side_effect=lambda *a: operations.append("enter")):
            fixture.f.transport.respond(fixture.sid, raw)
        self.assertEqual(operations, [])
        self.assertNotIn(fixture.sid, fixture.controller._sends)
        self.assertEqual(fixture.core.status_for(prepared.job.snapshot), "CANCELLED")
        self.assertFalse(fixture.controller.has_unverified_dispatch(fixture.sid))

    def test_invalid_observation_is_blocked_before_builder_without_send(self):
        account_fixtures.AccountReadinessTests.setUpClass()
        fixture = account_fixtures.AccountReadinessTests("test_verified_account_still_permits_valid_new_job")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.arm()
        fixture.observe(fixture.frame("101"))
        fixture.observe(fixture.frame("102"))
        fixture.f.spin(lambda: fixture.sid in fixture.controller._prepared and fixture.sid in fixture.controller._pending)
        self.assertEqual(fixture.controller._pending[fixture.sid]["kind"], "before_send")
        prepared = fixture.controller._prepared[fixture.sid]
        actual = controller.OwnedPageTransport(clock=lambda: fixture.f.now)
        actual.snapshot = fixture.f.transport.snapshot
        fixture.controller.transport = actual
        operations = []
        raw = fixture.frame("102")
        raw["account_state"]["login_expired"] = True
        with patch.object(controller, "build_send_script", side_effect=AssertionError("builder must not run")) as builder, \
                patch("ui.reception_native_input.owned_input_target", side_effect=lambda *a: operations.append("target")), \
                patch("ui.reception_native_input.hold_owned_page_active", side_effect=lambda *a: operations.append("hold")), \
                patch("ui.reception_native_input.send_owned_enter", side_effect=lambda *a: operations.append("enter")):
            fixture.f.transport.respond(fixture.sid, raw)
        builder.assert_not_called()
        self.assertEqual(operations, [])
        self.assertNotIn(fixture.sid, fixture.controller._sends)
        self.assertEqual(fixture.core.status_for(prepared.job.snapshot), "CANCELLED")
        self.assertFalse(fixture.controller.has_unverified_dispatch(fixture.sid))

    def test_old_local_rejection_does_not_cancel_successor_pending(self):
        account_fixtures.AccountReadinessTests.setUpClass()
        fixture = account_fixtures.AccountReadinessTests("test_verified_account_still_permits_valid_new_job")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.arm()
        fixture.observe(fixture.frame("101"))
        fixture.observe(fixture.frame("102"))
        fixture.f.spin(lambda: fixture.sid in fixture.controller._prepared and fixture.sid in fixture.controller._pending)
        prepared = fixture.controller._prepared[fixture.sid]
        actual = controller.OwnedPageTransport(clock=lambda: fixture.f.now)
        actual.snapshot = fixture.f.transport.snapshot
        fixture.controller.transport = actual
        operations, successor = [], {}
        raw = fixture.frame("102")
        original_builder = controller.build_send_script

        def replace_owner_during_build(*args, **kwargs):
            # Model account evidence becoming invalid at the builder boundary.
            # The observed frame must remain valid to reach this independent check.
            arguments = list(args)
            arguments[1] = copy.deepcopy(arguments[1])
            arguments[1]["account_state"]["login_expired"] = True
            script = original_builder(*arguments, **kwargs)
            successor.update(fixture.controller._pending[fixture.sid])
            successor["token"] = "synthetic-successor-token"
            fixture.controller._pending[fixture.sid] = successor
            return script

        with patch.object(controller, "build_send_script", side_effect=replace_owner_during_build), \
                patch("ui.reception_native_input.owned_input_target", side_effect=lambda *a: operations.append("target")), \
                patch("ui.reception_native_input.hold_owned_page_active", side_effect=lambda *a: operations.append("hold")), \
                patch("ui.reception_native_input.send_owned_enter", side_effect=lambda *a: operations.append("enter")):
            fixture.f.transport.respond(fixture.sid, raw)
        self.assertEqual(operations, [])
        self.assertIs(fixture.controller._pending.get(fixture.sid), successor)
        # A stale callback cannot settle the original reservation or infer
        # ownership of its successor; retain uncertainty until reconciliation.
        self.assertTrue(fixture.controller.has_unverified_dispatch(fixture.sid))
        self.assertNotEqual(fixture.core.status_for(prepared.job.snapshot), "CANCELLED")


if __name__ == "__main__":
    unittest.main()
