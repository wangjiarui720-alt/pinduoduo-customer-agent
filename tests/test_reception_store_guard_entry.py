"""Fail-closed store admission tests with synthetic identities and state."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ui.reception_auto_reply import store_enable_guard_reason
from ui.reception_fleet import DouyinFleetAdapter, PinduoduoFleetAdapter
from tests import test_reception_fleet_ui as fleet_fixtures
from tests import test_reception_production as production_fixtures
from tests import test_reception_store_runtime as runtime_fixtures


class StoreGuardEntryTests(unittest.TestCase):
    def setUp(self):
        self.record = {"session_id": "s", "platform": "douyin", "shop_id": "shop",
                       "identity_verified": True}
        self.host = SimpleNamespace(registry=SimpleNamespace(get=lambda sid: self.record))
        self.core = SimpleNamespace(store_guarded=Mock(return_value=False))

    def test_only_explicit_false_permits_valid_stable_binding(self):
        self.assertEqual(store_enable_guard_reason(self.host, self.core, "s"), "")
        self.core.store_guarded.assert_called_once_with("douyin", "shop")
        for value in (True, None, 0, "false"):
            with self.subTest(value=value):
                self.core.store_guarded.return_value = value
                self.assertNotEqual(store_enable_guard_reason(self.host, self.core, "s"), "")
        self.core.store_guarded.side_effect = RuntimeError("private details")
        self.assertEqual(store_enable_guard_reason(self.host, self.core, "s"), "STORE_GUARD_UNAVAILABLE")

    def test_missing_binding_or_unavailable_core_cannot_enable(self):
        for field, bad in (("session_id", "other"), ("identity_verified", False),
                           ("platform", "unknown"), ("shop_id", "")):
            with self.subTest(field=field):
                original = self.record[field]
                self.record[field] = bad
                self.assertEqual(store_enable_guard_reason(self.host, self.core, "s"), "STORE_GUARD_IDENTITY_UNVERIFIED")
                self.record[field] = original
        self.assertEqual(store_enable_guard_reason(self.host, object(), "s"), "STORE_GUARD_UNAVAILABLE")

    def test_both_embedded_platform_adapters_block_before_policy_or_runtime_enable(self):
        for platform, adapter_type in (("douyin", DouyinFleetAdapter),
                                       ("pinduoduo", PinduoduoFleetAdapter)):
            with self.subTest(platform=platform):
                self.record["platform"] = platform
                self.host.registry.set_reply_policy = Mock()
                self.host._set_auto_enabled = Mock()
                self.host.auto_controller = SimpleNamespace(core=self.core)
                self.core.store_guarded.return_value = True
                with self.assertRaises(RuntimeError):
                    adapter_type(self.host).set_enabled("s", True)
                self.host.registry.set_reply_policy.assert_not_called()
                self.host._set_auto_enabled.assert_not_called()

    def test_fleet_start_blocks_guarded_store_without_preparing_or_switching(self):
        record = fleet_fixtures.coordinator_record("s")
        fleet = fleet_fixtures.PureCoordinatorHarness({"s": record})
        fleet.host.auto_controller = SimpleNamespace(core=SimpleNamespace(store_guarded=lambda *_: True))
        state = fleet.start(["s"])["stores"]["s"]
        self.assertEqual(state["reason"], "STORE_DELIVERY_UNVERIFIED")
        self.assertEqual(fleet.adapter.prepares, [])
        self.assertEqual(fleet.adapter.enables, [])
        fleet.registry.set_reply_policy.assert_not_called()

    def test_preflight_does_not_claim_source_ready_when_delivery_guard_is_set(self):
        fleet = fleet_fixtures.PureCoordinatorHarness({"s": fleet_fixtures.coordinator_record("s")})
        guard = Mock(return_value=True)
        fleet.host.auto_controller = SimpleNamespace(core=SimpleNamespace(store_guarded=guard))
        state = fleet.preflight(["s"])["stores"]["s"]
        self.assertEqual(state["preflight_phase"], "FAILED")
        self.assertEqual(state["preflight_reason"], "STORE_DELIVERY_UNVERIFIED")
        self.assertEqual(fleet.adapter.enables, [])

    def test_preflight_rechecks_guard_after_source_becomes_ready(self):
        fleet = fleet_fixtures.PureCoordinatorHarness({"s": fleet_fixtures.coordinator_record("s")})
        guard = Mock(return_value=False)
        fleet.host.auto_controller = SimpleNamespace(core=SimpleNamespace(store_guarded=guard))
        fleet.adapter.ready = False
        fleet.preflight(["s"])
        fleet.tick()
        self.assertEqual(fleet.store_metadata("s")["preflight_phase"], "CHECKING")
        guard.return_value = True
        fleet.adapter.ready = True
        fleet.tick()
        state = fleet.store_metadata("s")
        self.assertEqual(state["preflight_phase"], "FAILED")
        self.assertEqual(state["preflight_reason"], "STORE_DELIVERY_UNVERIFIED")

    def test_pending_fleet_rechecks_guard_before_policy_write_and_enable(self):
        record = fleet_fixtures.coordinator_record("s")
        fleet = fleet_fixtures.PureCoordinatorHarness({"s": record})
        guard = Mock(return_value=False)
        fleet.host.auto_controller = SimpleNamespace(core=SimpleNamespace(store_guarded=guard))
        fleet.adapter.ready = False
        fleet.start(["s"])
        self.assertIn("s", fleet._pending)
        guard.return_value = True
        fleet.adapter.ready = True
        fleet.tick()
        self.assertNotIn("s", fleet._pending)
        self.assertEqual(fleet._blocked["s"], "STORE_DELIVERY_UNVERIFIED")
        self.assertEqual(fleet.adapter.enables, [])
        fleet.registry.set_reply_policy.assert_not_called()

    def test_fleet_distinguishes_stores_and_can_retry_after_guard_clears(self):
        records = {"s": fleet_fixtures.coordinator_record("s", "one"),
                   "t": fleet_fixtures.coordinator_record("t", "two")}
        fleet = fleet_fixtures.PureCoordinatorHarness(records)
        guard = Mock(side_effect=lambda _platform, shop: shop == "one")
        fleet.host.auto_controller = SimpleNamespace(core=SimpleNamespace(store_guarded=guard))
        fleet.start(["s", "t"])
        self.assertEqual(fleet._blocked["s"], "STORE_DELIVERY_UNVERIFIED")
        self.assertTrue("t" in fleet._pending or fleet.store_metadata("t").get("requested") is True)
        guard.side_effect = lambda *_: False
        fleet.start(["s"])
        self.assertTrue("s" in fleet._pending or fleet.store_metadata("s").get("requested") is True)

    def test_boot_guard_block_recovers_without_restart_once_guard_clears(self):
        """2026-11-11 实测：启动准入被守卫挡下的店从未走过启用路径，
        _ever_enabled 为空——守卫解除后重准入扫描因成员检查永远跳过，
        只能靠重启。守卫解除后 _tick_restore 必须补记并重新准入。"""
        fleet = fleet_fixtures.PureCoordinatorHarness({"s": fleet_fixtures.coordinator_record("s")})
        guard = Mock(return_value=True)
        fleet.host.auto_controller = SimpleNamespace(core=SimpleNamespace(store_guarded=guard))
        fleet.start(["s"])
        self.assertEqual(fleet._blocked["s"], "STORE_DELIVERY_UNVERIFIED")
        self.assertNotIn("s", fleet._ever_enabled)
        # 核心结算了陈旧守卫行：无需重启，自愈扫描应重新准入。
        guard.return_value = False
        fleet._tick_restore()
        self.assertNotIn("s", fleet._blocked)
        self.assertIn("s", fleet._ever_enabled)
        self.assertTrue("s" in fleet._pending or fleet.store_metadata("s").get("requested") is True)


class ControllerGuardEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        production_fixtures.ReceptionProductionTests.setUpClass()

    def setUp(self):
        self.case = production_fixtures.ReceptionProductionTests(
            "test_release_shop_keeps_other_shop_enabled_and_does_not_send")
        self.case.setUp()
        self.addCleanup(self.case.tearDown)

    def test_controller_rejects_new_arm_and_does_not_touch_transport(self):
        controller = self.case.controller
        with patch.object(self.case.core, "store_guarded", return_value=True):
            controller.set_enabled(self.case.sid, True)
            self.assertFalse(controller.is_enabled(self.case.sid))
            self.assertFalse(self.case.transport.sends)

    def test_current_inflight_is_not_stopped_by_its_own_guard(self):
        controller, sid = self.case.controller, self.case.sid
        with patch.object(self.case.core, "store_guarded", return_value=False):
            controller.set_enabled(sid, True)
        self.assertTrue(controller.is_enabled(sid))
        controller._unverified_dispatches[sid] = {"synthetic-reservation"}
        with patch.object(self.case.core, "store_guarded", return_value=True) as guard:
            controller.set_enabled(sid, True)
            guard.assert_not_called()
        self.assertTrue(controller.is_enabled(sid))
        self.assertIn("synthetic-reservation", controller._unverified_dispatches[sid])

    def test_read_only_exception_checks_frozen_profile_not_later_provider(self):
        from core.reception_dom import DEFAULT_PROFILES
        from core.reception_profiles import production_profile
        controller, sid = self.case.controller, self.case.sid
        send_profile = production_profile(self.case.session)
        unbound = {**self.case.session, "identity_verified": False, "shop_id": "", "user_id": ""}
        controller.profile_provider = Mock(side_effect=[send_profile, DEFAULT_PROFILES["douyin"]])
        with patch.object(self.case.registry, "get", return_value=unbound):
            controller.set_enabled(sid, True)
        self.assertFalse(controller.is_enabled(sid))
        self.assertFalse(self.case.transport.sends)


class RuntimeGuardEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def setUp(self):
        self.case = runtime_fixtures.ReceptionStoreRuntimeTests(
            "test_recheck_records_fixed_failure_without_exception_payload")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_runtime_denies_new_arm_before_starting_source(self):
        with patch.object(self.case.controller.core, "store_guarded", return_value=True):
            state = self.case.runtime.enable(self.case.sid, True)
        self.assertEqual(state["reason"], "STORE_DELIVERY_UNVERIFIED")
        self.assertFalse(state["enabled"])
        self.assertEqual(self.case.source.started, [])

    def test_runtime_does_not_recheck_own_active_guard_on_idempotent_enable(self):
        with patch.object(self.case.controller.core, "store_guarded", return_value=False):
            self.assertTrue(self.case.runtime.enable(self.case.sid, True)["enabled"])
        with patch.object(self.case.controller.core, "store_guarded", return_value=True) as guard:
            self.assertTrue(self.case.runtime.enable(self.case.sid, True)["enabled"])
            guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
