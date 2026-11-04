"""Account readiness gates reply generation; no real page, credentials or sends."""
import copy
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.reception_dom import build_send_script, build_snapshot_script, normalize_account_identity, validate_profile
from core.reception_profiles import production_profile
from tests.test_native_auto_reply import FakeBrowser
from tests import test_reception_dom as dom_fixtures
from tests import test_reception_pinduoduo_send_closure as pdd_fixtures
from tests import test_reception_production as production_fixtures
from ui.reception_auto_reply import NativeAutoReplyController


class AccountReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        production_fixtures.ReceptionProductionTests.setUpClass()
        harness = pdd_fixtures.PddReaderHarnessTests("test_loaded_native_ids_are_scoped_and_trigger_remains_last")
        script = build_snapshot_script("pinduoduo")
        cls.frames = {}
        for mid in ("101", "102"):
            row = {"msg_id": mid, "type": 0, "from": {"uid": "conv"}, "content": "synthetic inquiry"}
            result = harness.run_harness(script, [], row)
            assert result["clicks"] == 0
            cls.frames[mid] = result["result"]

    def setUp(self):
        self.f = production_fixtures.ReceptionProductionTests("test_verified_douyin_profile_is_independent_copy_without_mutating_readonly_default")
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.f.controller.dispose()
        session = self.f.registry.create("pinduoduo", "synthetic store")
        self.sid = session["session_id"]
        self.f.registry.bind_verified_identity(self.sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "shop-actual-1", "user_id": "operator-actual-1"})
        self.f.registry.set_reply_policy(self.sid, auto_reply_enabled=True, ai_enabled=True)
        self.f.host.browsers[self.sid] = FakeBrowser(self.f.registry.get(self.sid))
        self.f.host.page_states[self.sid] = ("ready", "")
        self.profile = None  # Explicitly select the current default PDD native reader.
        self.controller = NativeAutoReplyController(self.f.host, core=self.f.core, transport=self.f.transport,
            profile_provider=lambda _session: self.profile, clock=lambda: self.f.now, autostart=False)
        self.f.controller = self.controller
        self.controller._scope_permits = Mock(return_value=True)
        self.core, self.engine = self.f.core, self.f.engine

    def frame(self, mid="102"):
        return copy.deepcopy(self.frames[mid])

    def arm(self, sid=None):
        sid = sid or self.sid
        self.controller.set_enabled(sid, True)
        self.assertTrue(self.controller.is_enabled(sid))

    def observe(self, raw, sid=None):
        sid = sid or self.sid
        self.controller.tick()
        self.f.transport.respond(sid, raw)

    def assert_account_rejected(self, raw):
        _, snapshot = self.controller._snapshot(self.sid, raw)
        self.observe(raw)
        self.assertEqual(self.core.last_outcomes[self.sid].reason, "identity_unverified")
        self.assertIsNone(self.core.status_for(snapshot))
        self.assertIn("EXPECTED_SNAPSHOT_OR_TEXT_INVALID", build_send_script("pinduoduo", raw, "synthetic reply"))
        self.engine.assert_not_awaited()
        self.assertFalse(self.f.transport.sends)

    def test_account_failure_does_not_claim_new_message_or_generate(self):
        self.arm()
        _, initial = self.controller._snapshot(self.sid, self.frame("101"))
        self.observe(self.frame("101"))
        self.assertEqual(self.core.status_for(initial), "BASELINE")
        variants = []
        for field in ("login_expired", "network_error"):
            frame = self.frame(); frame["account_state"][field] = True; variants.append((field, frame))
        frame = self.frame(); frame["account_identity_verified"] = False; variants.append(("account", frame))
        frame = self.frame(); frame["account_diagnostics"] = ["SYNTHETIC_ACCOUNT_FAILURE"]; variants.append(("diagnostic", frame))
        frame = self.frame(); frame["account_state"].pop("login_expired"); variants.append(("missing_state", frame))
        for name, frame in variants:
            with self.subTest(reason=name):
                self.assert_account_rejected(frame)

    def test_unverified_first_frame_does_not_install_baseline(self):
        self.arm()
        raw = self.frame("101"); raw["account_state"]["login_expired"] = True
        self.assert_account_rejected(raw)
        _, verified = self.controller._snapshot(self.sid, self.frame("101"))
        self.observe(self.frame("101"))
        self.assertEqual(self.core.status_for(verified), "BASELINE")

    def test_verified_account_still_permits_valid_new_job(self):
        self.arm()
        data, initial = self.controller._snapshot(self.sid, self.frame("101"))
        self.assertTrue(data["account_identity_verified"] and data["replyable"] and initial.identity_verified)
        self.observe(self.frame("101"))
        data, new = self.controller._snapshot(self.sid, self.frame("102"))
        self.assertTrue(data["replyable"])
        self.observe(self.frame("102"))
        self.f.spin(lambda: self.sid in self.controller._prepared)
        self.assertEqual(self.core.status_for(new), "PREPARED")
        self.assertNotIn("EXPECTED_SNAPSHOT_OR_TEXT_INVALID", build_send_script("pinduoduo", self.frame(), "synthetic reply"))
        self.assertFalse(self.f.transport.sends)

    def test_douyin_verified_and_unverified_account_use_same_gate(self):
        sid = self.f.sid
        self.profile = production_profile(self.f.session)
        self.arm(sid)
        raw = self.f.raw("synthetic-douyin-baseline")
        data, snapshot = self.controller._snapshot(sid, raw)
        self.assertTrue(data["replyable"] and data["account_identity_verified"] and snapshot.identity_verified)
        self.observe(raw, sid)
        raw = self.f.raw("synthetic-douyin-new")
        raw["account_state"]["network_error"] = True
        data, snapshot = self.controller._snapshot(sid, raw)
        self.assertFalse(data["account_identity_verified"])
        self.observe(raw, sid)
        self.assertEqual(self.core.last_outcomes[sid].reason, "identity_unverified")
        self.assertIsNone(self.core.status_for(snapshot))
        self.engine.assert_not_awaited()
        self.assertFalse(self.f.transport.sends)

    def test_profile_capability_is_not_an_account_or_page_check(self):
        capability = self.controller.capability(self.sid)
        self.assertEqual(capability["mode"], "send")
        self.assertTrue(capability["can_send"])
        # This is the static profile only; a later failed account frame is
        # separately rejected without changing what that profile advertises.
        self.arm()
        raw = self.frame(); raw["account_identity_verified"] = False
        self.assert_account_rejected(raw)
        self.assertEqual(self.controller.capability(self.sid), capability)

    def test_account_only_identity_validation_retains_its_contract(self):
        valid = self.frame()
        account = normalize_account_identity(valid, "pinduoduo")
        self.assertTrue(account["verified"])
        invalid = copy.deepcopy(valid)
        invalid["account_state"]["network_error"] = True
        self.assertFalse(normalize_account_identity(invalid, "pinduoduo")["verified"])

    def test_validated_generic_profile_does_not_require_native_account_fields(self):
        self.profile = copy.deepcopy(dom_fixtures.PROFILE)
        harness = dom_fixtures.ReceptionDomTests("test_default_platforms_never_claim_unverified_send_capability")
        raw = harness.run_script(build_snapshot_script("pinduoduo", dom_fixtures.PROFILE))["result"]
        self.assertNotIn("account_state", raw)
        self.arm()
        self.observe(raw)
        self.assertEqual(self.core.last_outcomes[self.sid].status, "BASELINE")
        self.assertNotIn("EXPECTED_SNAPSHOT_OR_TEXT_INVALID", build_send_script("pinduoduo", raw, "synthetic reply", dom_fixtures.PROFILE))
        self.assertFalse(self.f.transport.sends)

    def test_native_request_keeps_account_requirement_if_profile_switches_before_callback(self):
        self.arm()
        self.controller.tick()
        self.profile = copy.deepcopy(dom_fixtures.PROFILE)
        raw = self.frame("101"); raw["account_state"]["network_error"] = True
        self.f.transport.respond(self.sid, raw)
        self.assertEqual(self.core.last_outcomes[self.sid].reason, "identity_unverified")
        self.assertTrue(self.core._states[self.sid].baseline_needed)
        self.assertFalse(self.f.transport.sends)

    def test_unknown_reader_on_valid_generic_profile_keeps_generic_contract(self):
        self.profile = copy.deepcopy(dom_fixtures.PROFILE)
        self.profile["reader"] = "synthetic_generic_contract"
        self.assertIsNotNone(validate_profile(self.profile)[0])
        harness = dom_fixtures.ReceptionDomTests("test_default_platforms_never_claim_unverified_send_capability")
        raw = harness.run_script(build_snapshot_script("pinduoduo", self.profile))["result"]
        self.assertNotIn("account_state", raw)
        self.arm()
        self.observe(raw)
        self.assertEqual(self.core.last_outcomes[self.sid].status, "BASELINE")
        self.assertFalse(self.f.transport.sends)

    def test_douyin_sdk_target_override_requires_native_account(self):
        sid = self.f.sid
        self.profile = copy.deepcopy(dom_fixtures.PROFILE)
        self.profile["reader"] = "synthetic_generic_contract"
        self.profile["sdk_target"] = {}
        self.arm(sid)
        self.controller.tick()
        self.assertTrue(self.controller._pending[sid]["native_account_required"])
        raw = self.f.raw("synthetic-old")
        raw["account_state"]["network_error"] = True
        self.f.transport.respond(sid, raw)
        self.assertEqual(self.core.last_outcomes[sid].reason, "identity_unverified")
        self.assertFalse(self.f.transport.sends)

    def test_invalid_account_after_prepared_cancels_without_send(self):
        self.arm()
        self.observe(self.frame("101"))
        self.observe(self.frame("102"))
        self.f.spin(lambda: self.sid in self.controller._prepared)
        raw = self.frame("102")
        raw["account_state"]["network_error"] = True
        self.controller.tick()
        self.f.transport.respond(self.sid, raw)
        self.assertFalse(self.f.transport.sends)
        self.assertNotIn(self.sid, self.controller._sends)
        self.assertNotIn(self.sid, self.controller._prepared)
        self.assertEqual(self.core.last_outcomes[self.sid].status, "CANCELLED")


if __name__ == "__main__": unittest.main()
