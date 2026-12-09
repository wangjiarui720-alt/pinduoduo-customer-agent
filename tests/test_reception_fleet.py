"""Pure coordinator regressions; no Qt, credentials, real provider or sender."""
import copy
import threading
import unittest

from core.reception_fleet import FLEET_PHASES, FLEET_REASONS, ReceptionFleet


class Registry:
    def __init__(self, records):
        self.records = records

    def get(self, sid):
        return copy.deepcopy(self.records.get(sid))


def record(sid, platform="douyin", shop="shop-a", operator="operator-a"):
    return {"session_id": sid, "platform": platform, "shop_id": shop, "user_id": operator,
            "identity_verified": True, "auto_reply_enabled": True, "ai_enabled": True}


class Adapter:
    def __init__(self, records):
        self.records = records
        self.calls = []
        self.views = {sid: {**copy.deepcopy(item), "ready": True, "can_send": True}
                      for sid, item in records.items()}
        self.states = {sid: {"enabled": False, "ready": False, "phase": "OFF", "reason": "NOT_ENABLED"}
                       for sid in records}
        self.start_ready = True
        self.callback = None
        self.start_errors, self.stop_errors = set(), set()

    def inspect(self, sid):
        return copy.deepcopy(self.views.get(sid))

    def set_enabled(self, sid, enabled):
        self.calls.append((sid, enabled))
        if sid in (self.start_errors if enabled else self.stop_errors):
            raise RuntimeError("synthetic adapter failure")
        self.states[sid] = {"enabled": enabled, "ready": enabled and self.start_ready,
            "phase": ("RUNNING" if self.start_ready else "STARTING") if enabled else "PAUSED",
            "reason": "EXPLICIT_ENABLE" if enabled else "EXPLICIT_PAUSE"}
        if self.callback:
            self.callback(sid, enabled)

    def metadata(self, sid):
        return copy.deepcopy(self.states.get(sid))


class ReceptionFleetTests(unittest.TestCase):
    def setUp(self):
        self.records = {
            "douyin-a": record("douyin-a"),
            "douyin-b": record("douyin-b", shop="shop-b", operator="operator-b"),
            "pdd-a": record("pdd-a", platform="pinduoduo"),
        }
        self.registry = Registry(self.records)
        self.douyin, self.pdd = Adapter(self.records), Adapter(self.records)
        self.now = 0.0
        self.fleet = ReceptionFleet(self.registry, {"douyin": self.douyin, "pinduoduo": self.pdd},
                                    clock=lambda: self.now)

    def test_default_off_even_when_all_saved_reply_preferences_are_on(self):
        state = self.fleet.metadata()
        self.assertEqual(state["phase"], "OFF")
        self.assertFalse(state["all_ready"])
        self.assertEqual(state["total"], 0)
        self.assertEqual(self.douyin.calls + self.pdd.calls, [])
        self.fleet.reconcile()
        self.assertEqual(self.douyin.calls + self.pdd.calls, [])

    def test_delivery_stop_is_not_masked_by_its_source_cleanup(self):
        self.fleet.enable(['pdd-a'])
        self.pdd.views['pdd-a']['ready'] = False
        self.pdd.states['pdd-a'].update(enabled=False, ready=False, phase='PAUSED',
            reason='CONTROLLER_PAUSED', unverified_dispatch=True, dispatch_pending=False)
        state = self.fleet.reconcile()['stores']['pdd-a']
        self.assertEqual(state['reason'], 'DELIVERY_UNVERIFIED')
        self.assertFalse(state['requested'])

    def test_changed_live_identity_still_wins_over_unknown_delivery(self):
        self.fleet.enable(['pdd-a'])
        self.pdd.views['pdd-a'].update(ready=False, user_id='different-operator')
        self.pdd.states['pdd-a'].update(unverified_dispatch=True, dispatch_pending=False)
        state = self.fleet.reconcile()['stores']['pdd-a']
        self.assertEqual(state['reason'], 'LIVE_IDENTITY_UNVERIFIED')
        self.assertFalse(state['requested'])

    def test_stop_unverified_entry_stays_locked_while_backend_reports_unclean_stop(self):
        # 一次停不干净的停用把 entry 封在 STOP_UNVERIFIED；后端仍报告
        # stop_unverified 时重新准入必须被拒（防双会话重复回复）。
        self.fleet.enable(['douyin-a'])
        self.fleet.disable(['douyin-a'])
        self.fleet._entries['douyin-a'].phase = 'STOP_UNVERIFIED'
        self.douyin.states['douyin-a'].update(enabled=False, stop_unverified=True)
        before = list(self.douyin.calls)
        self.fleet.enable(['douyin-a'])
        self.assertEqual(self.douyin.calls, before)
        self.assertFalse(self.fleet.metadata(['douyin-a'])['stores']['douyin-a']['enabled'])

    def test_two_accounts_and_two_platforms_are_explicitly_enabled_independently(self):
        state = self.fleet.enable(self.records)
        self.assertTrue(state["all_ready"])
        self.assertEqual((state["phase"], state["ready"]), ("RUNNING", 3))
        self.assertEqual(self.douyin.calls, [("douyin-a", True), ("douyin-b", True)])
        self.assertEqual(self.pdd.calls, [("pdd-a", True)])
        self.assertFalse(state["can_send"])
        self.assertTrue(all(not store["can_send"] for store in state["stores"].values()))

    def test_one_ready_account_does_not_report_entire_fleet_as_ready(self):
        self.pdd.views["pdd-a"]["ready"] = False
        state = self.fleet.enable(["douyin-a", "pdd-a"])
        self.assertEqual((state["phase"], state["ready"], state["total"]), ("PARTIAL", 1, 2))
        self.assertFalse(state["all_ready"])
        self.assertEqual(state["stores"]["pdd-a"]["reason"], "SOURCE_OR_PAGE_NOT_READY")
        self.assertEqual(self.pdd.calls, [])

    def test_starting_is_distinct_from_active_source_baseline_ready(self):
        self.douyin.start_ready = False
        state = self.fleet.enable(["douyin-a"])
        self.assertEqual((state["phase"], state["requested"], state["ready"]), ("STARTING", 1, 0))
        self.douyin.states["douyin-a"]["ready"] = True
        self.assertTrue(self.fleet.reconcile()["all_ready"])
        self.assertEqual(self.douyin.calls, [("douyin-a", True)])

    def test_cached_identity_or_source_claim_never_replaces_live_identity(self):
        for key, value in (("identity_verified", False), ("user_id", "other-operator"),
                           ("shop_id", "other-shop"), ("session_id", "other-session"),
                           ("platform", "pinduoduo"), ("can_send", 1), ("ready", 1)):
            with self.subTest(key=key):
                adapter = Adapter(self.records)
                adapter.views["douyin-a"][key] = value
                fleet = ReceptionFleet(self.registry, {"douyin": adapter})
                self.assertFalse(fleet.enable(["douyin-a"])["all_ready"])
                self.assertEqual(adapter.calls, [])

    def test_unverified_registry_and_unknown_platform_never_call_enable(self):
        self.records["pdd-a"]["identity_verified"] = False
        self.records["new"] = record("new", "unsupported")
        state = self.fleet.enable(["pdd-a", "new", "missing"])
        self.assertEqual([state["stores"][sid]["reason"] for sid in ("pdd-a", "new", "missing")],
                         ["IDENTITY_UNVERIFIED", "PLATFORM_UNSUPPORTED", "SESSION_UNVERIFIED"])
        self.assertEqual(self.douyin.calls + self.pdd.calls, [])

    def test_duplicate_platform_shop_operator_admits_one_but_same_ids_cross_platform_are_valid(self):
        self.records["duplicate"] = record("duplicate")
        self.douyin.views["duplicate"] = {**self.records["duplicate"], "ready": True, "can_send": True}
        self.douyin.states["duplicate"] = {"enabled": False, "ready": False}
        state = self.fleet.enable(["douyin-a", "duplicate", "pdd-a"])
        self.assertEqual(state["ready"], 2)
        self.assertEqual(state["stores"]["duplicate"]["reason"], "DUPLICATE_ACCOUNT")
        self.assertNotIn(("duplicate", True), self.douyin.calls)

    def test_existing_active_account_wins_over_new_duplicate_regardless_of_batch_order(self):
        self.fleet.enable(["douyin-a"])
        self.records["duplicate"] = record("duplicate")
        self.douyin.views["duplicate"] = {**self.records["duplicate"], "ready": True, "can_send": True}
        state = self.fleet.enable(["duplicate", "douyin-a"])
        self.assertEqual(state["stores"]["duplicate"]["reason"], "DUPLICATE_ACCOUNT")
        self.assertEqual(self.douyin.calls, [("douyin-a", True)])

    def test_same_shop_second_operator_is_standby_without_pausing_active_owner(self):
        self.records["standby"] = record("standby", operator="different-operator")
        self.douyin.views["standby"] = {**self.records["standby"], "ready": True, "can_send": True}
        state = self.fleet.enable(["douyin-a", "standby", "douyin-b", "pdd-a"])
        self.assertEqual(state["ready"], 3)
        self.assertEqual(state["stores"]["standby"]["reason"], "SHOP_ALREADY_ACTIVE")
        self.assertNotIn(("standby", True), self.douyin.calls)
        self.assertNotIn(("douyin-a", False), self.douyin.calls)

    def test_standby_requires_explicit_enable_after_original_owner_stops(self):
        self.records["standby"] = record("standby", operator="different-operator")
        self.douyin.views["standby"] = {**self.records["standby"], "ready": True, "can_send": True}
        self.fleet.enable(["douyin-a", "standby"])
        self.fleet.disable(["douyin-a"])
        self.fleet.reconcile()
        self.assertNotIn(("standby", True), self.douyin.calls)
        self.assertTrue(self.fleet.enable(["standby"])["all_ready"])

    def test_stop_one_account_keeps_other_account_and_platform_running(self):
        self.fleet.enable(self.records)
        self.fleet.disable(["douyin-a"])
        state = self.fleet.reconcile()
        self.assertEqual(state["ready"], 2)
        self.assertTrue(state["stores"]["douyin-b"]["ready"])
        self.assertTrue(state["stores"]["pdd-a"]["ready"])
        self.assertNotIn(("douyin-b", False), self.douyin.calls)
        self.assertNotIn(("pdd-a", False), self.pdd.calls)

    def test_page_disconnect_pauses_only_affected_account_and_does_not_auto_resume(self):
        self.fleet.enable(self.records)
        self.douyin.views["douyin-a"]["ready"] = False
        state = self.fleet.reconcile()
        # 防抖：瞬时未就绪不立即暂停，仍保持 RUNNING。
        self.assertEqual(state["stores"]["douyin-a"]["phase"], "RUNNING")
        # 持续超过 120s 宽限才暂停（真故障）。
        self.now = 121.0
        state = self.fleet.reconcile()
        self.assertEqual(state["ready"], 2)
        self.assertEqual(state["stores"]["douyin-a"]["phase"], "PAUSED")
        self.douyin.views["douyin-a"]["ready"] = True
        self.fleet.reconcile()
        self.assertEqual(self.douyin.calls.count(("douyin-a", True)), 1)
        self.assertEqual(self.douyin.calls.count(("douyin-a", False)), 1)

    def test_login_page_and_page_error_pause_immediately_without_debounce(self):
        # 离散监控状态（对齐 OneDesk）：登录页→LOGIN_REQUIRED、页面崩溃→PAGE_LOAD_FAILED
        # 都是真实状态变化，不经过 120s 防抖，立即暂停。
        self.fleet.enable(self.records)
        self.douyin.views["douyin-a"].update(ready=False, route="login")
        state = self.fleet.reconcile()
        self.assertEqual((state["stores"]["douyin-a"]["phase"],
                          state["stores"]["douyin-a"]["reason"]), ("PAUSED", "LOGIN_REQUIRED"))
        self.pdd.views["pdd-a"].update(ready=False, page_state="error")
        state = self.fleet.reconcile()
        self.assertEqual((state["stores"]["pdd-a"]["phase"],
                          state["stores"]["pdd-a"]["reason"]), ("PAUSED", "PAGE_LOAD_FAILED"))

    def test_receive_result_unverified_pauses_immediately_without_debounce(self):
        # 接收结果待核验是源侧真实故障（立即停），不经过 120s 防抖。
        self.fleet.enable(self.records)
        self.pdd.views["pdd-a"].update(ready=False, receive_result_unverified=True)
        state = self.fleet.reconcile()
        self.assertEqual((state["stores"]["pdd-a"]["phase"],
                          state["stores"]["pdd-a"]["reason"]), ("PAUSED", "RECEIVE_RESULT_UNVERIFIED"))

    def test_browser_not_ready_is_initializing_and_not_immediate_stop(self):
        # 浏览器/运行时尚未建立是 Initializing：不立即停（不同于 LOGIN_REQUIRED），
        # 也不落 120s 防抖（不同于 SOURCE_OR_PAGE_NOT_READY），保持当前相位等待。
        self.fleet.enable(self.records)
        self.douyin.views["douyin-a"].update(ready=False, browser_ready=False)
        state = self.fleet.reconcile()
        self.assertEqual(state["stores"]["douyin-a"]["phase"], "RUNNING")
        self.assertEqual(state["stores"]["douyin-a"]["reason"], "BACKEND_READY")
        # 超 120s 也不暂停（Initializing 不落防抖）。
        self.now = 200.0
        state = self.fleet.reconcile()
        self.assertEqual(state["stores"]["douyin-a"]["phase"], "RUNNING")

    def test_registry_identity_rebind_pauses_old_runtime_before_new_identity_can_start(self):
        self.fleet.enable(["douyin-a", "pdd-a"])
        self.records["douyin-a"]["user_id"] = "new-operator"
        self.douyin.views["douyin-a"]["user_id"] = "new-operator"
        state = self.fleet.reconcile()
        self.assertEqual(state["stores"]["douyin-a"]["reason"], "BINDING_CHANGED")
        self.assertEqual(state["ready"], 1)
        self.assertEqual(self.douyin.calls[-1], ("douyin-a", False))

    def test_backend_failure_isolated_and_unknown_dispatch_is_not_retried(self):
        self.douyin.start_errors.add("douyin-a")
        state = self.fleet.enable(self.records)
        self.assertEqual(state["ready"], 2)
        self.assertEqual(state["stores"]["douyin-a"]["reason"], "BACKEND_ENABLE_FAILED")
        self.pdd.states["pdd-a"]["unverified_dispatch"] = True
        self.pdd.stop_errors.add("pdd-a")
        state = self.fleet.reconcile()
        self.assertEqual(state["stores"]["pdd-a"]["phase"], "STOP_UNVERIFIED")
        count = len(self.pdd.calls)
        self.fleet.enable(["pdd-a"])
        self.assertEqual(len(self.pdd.calls), count)

    def test_backend_error_cannot_be_misreported_as_starting_due_to_stale_enabled_flag(self):
        self.fleet.enable(["douyin-a", "pdd-a"])
        self.douyin.states["douyin-a"]["phase"] = "ERROR"
        state = self.fleet.reconcile()
        self.assertEqual(state["ready"], 1)
        self.assertEqual(state["stores"]["douyin-a"]["reason"], "BACKEND_STATE_UNVERIFIED")

    def test_explicit_stop_can_resolve_a_prior_stop_failure_then_reenable(self):
        self.fleet.enable(["douyin-a"])
        self.douyin.stop_errors.add("douyin-a")
        self.assertEqual(self.fleet.disable()["stores"]["douyin-a"]["phase"], "STOP_UNVERIFIED")
        self.douyin.stop_errors.clear()
        state = self.fleet.disable()
        self.assertTrue(state["stores"]["douyin-a"]["cleanup_ok"])
        self.assertTrue(self.fleet.enable(["douyin-a"])["all_ready"])

    def test_failed_stop_keeps_shop_reserved_against_another_operator(self):
        self.records["standby"] = record("standby", operator="different-operator")
        self.douyin.views["standby"] = {**self.records["standby"], "ready": True, "can_send": True}
        self.fleet.enable(["douyin-a"])
        self.douyin.stop_errors.add("douyin-a")
        self.fleet.disable(["douyin-a"])
        state = self.fleet.enable(["standby", "douyin-b"])
        self.assertEqual(state["stores"]["standby"]["reason"], "SHOP_ALREADY_ACTIVE")
        self.assertTrue(state["stores"]["douyin-b"]["ready"])
        self.assertNotIn(("standby", True), self.douyin.calls)

    def test_reentrant_stop_during_enable_cannot_resurrect_permission(self):
        self.douyin.callback = lambda sid, enabled: self.fleet.disable([sid]) if enabled else None
        state = self.fleet.enable(["douyin-a"])
        self.assertFalse(state["all_ready"])
        self.assertFalse(state["stores"]["douyin-a"]["requested"])
        self.assertFalse(self.douyin.states["douyin-a"]["enabled"])

    def test_reentrant_repeat_enable_is_not_a_second_subscription(self):
        self.douyin.callback = lambda sid, enabled: self.fleet.enable([sid]) if enabled else None
        self.assertTrue(self.fleet.enable(["douyin-a"])["all_ready"])
        self.assertEqual(self.douyin.calls, [("douyin-a", True)])

    def test_session_limit_is_active_limit_and_does_not_evict_running_store(self):
        fleet = ReceptionFleet(self.registry, self.fleet.adapters, max_sessions=1)
        state = fleet.enable(["douyin-a", "pdd-a"])
        self.assertEqual(state["ready"], 1)
        self.assertEqual(state["stores"]["pdd-a"]["reason"], "SESSION_LIMIT")
        fleet.disable(["douyin-a"])
        self.assertTrue(fleet.enable(["pdd-a"])["all_ready"])

    def test_metadata_does_not_touch_accounts_and_never_leaks_raw_identity_or_failure(self):
        self.fleet.enable(["douyin-a"])
        self.douyin.inspect = lambda sid: (_ for _ in ()).throw(RuntimeError("synthetic secret"))
        state = self.fleet.metadata()
        self.assertTrue(state["all_ready"])
        self.assertNotIn("shop-a", str(state))
        self.assertNotIn("operator-a", str(state))
        state = self.fleet.reconcile()
        self.assertEqual(state["stores"]["douyin-a"]["reason"], "INSPECTION_FAILED")
        self.assertNotIn("synthetic secret", str(state))

    def test_dispose_pauses_every_backend_and_never_restores_afterwards(self):
        self.fleet.enable(self.records)
        self.fleet.dispose()
        state = self.fleet.enable(self.records)
        self.assertEqual(state["phase"], "DISPOSED")
        self.assertEqual(state["ready"], 0)
        self.assertEqual(self.douyin.calls.count(("douyin-a", True)), 1)
        self.assertEqual(self.pdd.calls.count(("pdd-a", True)), 1)

    def test_foreign_thread_and_unbounded_or_scalar_ids_are_rejected(self):
        errors = []
        def foreign():
            try:
                self.fleet.enable(["douyin-a"])
            except Exception as exc:
                errors.append(str(exc))
        thread = threading.Thread(target=foreign)
        thread.start()
        thread.join()
        self.assertEqual(errors, ["fleet_owner_thread_required"])
        for bad in ("douyin-a", [""], [True], [" id"], list(str(i) for i in range(257))):
            with self.assertRaises(ValueError):
                self.fleet.enable(bad)
        self.assertEqual(self.douyin.calls + self.pdd.calls, [])

    def test_public_status_codes_and_disable_shape_are_importable_and_bounded(self):
        self.fleet.enable(self.records)
        self.fleet.disable(["douyin-a"])
        state = self.fleet.metadata()
        self.assertIn(state["phase"], FLEET_PHASES)
        for item in state["stores"].values():
            self.assertIn(item["phase"], FLEET_PHASES)
            self.assertIn(item["reason"], FLEET_REASONS)
        self.assertEqual(set(self.fleet.disable(["pdd-a"])),
                         {"phase", "total", "requested", "ready", "all_ready", "stores", "can_send"})


if __name__ == "__main__":
    unittest.main()
