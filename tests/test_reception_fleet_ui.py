"""Fleet proof adapters with pure fakes; no QApplication/page/account is opened."""
import copy
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock

from core.reception_fleet import ReceptionFleet
from ui.reception_fleet import (DouyinFleetAdapter, FleetRegistryView,
                                ReceptionFleetCoordinator, _read_explicit_pause, _read_reception_switches)


class FakeRegistry:
    def __init__(self, records):
        self.records = records
        self.set_reply_policy = Mock()

    def get(self, sid):
        # Returning the original deliberately catches accidental mutation.
        return self.records.get(sid)


def pdd_record(verified=False):
    return {"session_id": "pdd-a", "platform": "pinduoduo", "identity_verified": verified,
        "shop_id": "browser-shop" if verified else "", "user_id": "browser-operator" if verified else "",
        "legacy_account": {"channel_name": "pinduoduo", "shop_id": "backend-shop", "user_id": "backend-operator"}}


def backend_binding():
    return {"session_id": "pdd-a", "platform": "pinduoduo", "identity_verified": True,
        "shop_id": "backend-shop", "user_id": "backend-operator"}


class FleetRegistryViewTests(unittest.TestCase):
    def setUp(self):
        self.record = pdd_record()
        self.registry = FakeRegistry({"pdd-a": self.record})
        self.bridge = SimpleNamespace(backend_session_binding=Mock(return_value=backend_binding()))
        self.view = FleetRegistryView(self.registry, self.bridge)

    def test_backend_proof_is_projected_without_mutating_browser_identity(self):
        before = copy.deepcopy(self.record)
        value = self.view.get("pdd-a")
        self.assertTrue(value["identity_verified"])
        self.assertEqual((value["shop_id"], value["user_id"]), ("backend-shop", "backend-operator"))
        self.assertEqual(self.record, before)
        self.assertIsNot(value, self.record)
        self.registry.set_reply_policy.assert_not_called()

    def test_live_backend_proof_must_match_current_reference_exactly(self):
        for key, value in (("shop_id", "other-shop"), ("user_id", "other-operator"),
                           ("platform", "douyin"), ("session_id", "other-session"),
                           ("identity_verified", False)):
            with self.subTest(key=key):
                self.bridge.backend_session_binding.return_value = {**backend_binding(), key: value}
                result = self.view.get("pdd-a")
                self.assertFalse(result["identity_verified"])
                self.assertFalse(self.record["identity_verified"])

    def test_verified_embedded_session_passes_through_without_legacy_backend_proof(self):
        # The embedded session record itself is the identity binding: a verified
        # pinduoduo record is returned untouched and no longer needs the legacy
        # Titan backend to re-project shop_id/user_id.
        self.record.update(pdd_record(verified=True))
        before = copy.deepcopy(self.record)
        self.bridge.backend_session_binding.return_value = None
        value = self.view.get("pdd-a")
        self.assertIs(value, self.record)
        self.assertTrue(value["identity_verified"])
        self.assertEqual((value["shop_id"], value["user_id"]), ("browser-shop", "browser-operator"))
        self.assertEqual(self.record, before)

    def test_verified_embedded_session_ignores_stale_legacy_reference(self):
        # A verified embedded record passes through even when the legacy
        # backend reference changes; the embedded identity is authoritative.
        self.record.update(pdd_record(verified=True))
        self.record["legacy_account"]["shop_id"] = "new-reference-shop"
        value = self.view.get("pdd-a")
        self.assertTrue(value["identity_verified"])
        self.assertEqual(value["shop_id"], "browser-shop")

    def test_non_pdd_record_does_not_request_or_import_pdd_backend_identity(self):
        self.registry.records["douyin-a"] = {"session_id": "douyin-a", "platform": "douyin",
            "identity_verified": True, "shop_id": "douyin-shop", "user_id": "douyin-operator"}
        self.assertEqual(self.view.get("douyin-a"), self.registry.records["douyin-a"])
        self.bridge.backend_session_binding.assert_not_called()

    def test_missing_session_is_not_a_created_or_verified_account(self):
        self.assertIsNone(self.view.get("missing"))
        self.bridge.backend_session_binding.assert_not_called()


class DouyinFleetAdapterTests(unittest.TestCase):
    def test_prepare_navigates_back_to_entry_when_logged_in_off_route(self):
        # 2026-11-14 强制接管：已核验登录但页面漂离接待路由 → 自动导航回
        # 入口页（系统可自愈环节，不等用户手动操作）；未核验或已在接待
        # 路由时不导航。
        self.browser.current_route_kind = "login"
        self.browser.return_to_entry = Mock(return_value=True)
        self.assertTrue(self.adapter.prepare("douyin-a"))
        self.browser.return_to_entry.assert_called_once()
        self.browser.return_to_entry.reset_mock()
        self.host.account_states["douyin-a"] = "unverified"
        self.adapter.prepare("douyin-a")
        self.browser.return_to_entry.assert_not_called()
        self.host.account_states["douyin-a"] = "verified"
        self.browser.current_route_kind = "chat_url"
        self.adapter.prepare("douyin-a")
        self.browser.return_to_entry.assert_not_called()

    def setUp(self):
        self.record = {"session_id": "douyin-a", "platform": "douyin", "identity_verified": True,
            "shop_id": "douyin-shop", "user_id": "douyin-operator"}
        self.registry = FakeRegistry({"douyin-a": self.record})
        self.browser = SimpleNamespace(_disposed=False, current_route_kind="chat_url", open=Mock())
        self.host = SimpleNamespace(registry=self.registry, _disposed=False,
            browsers={"douyin-a": self.browser}, account_states={"douyin-a": "verified"},
            page_states={"douyin-a": ("ready", "verified")},
            store_runtime=SimpleNamespace(_capable=Mock(return_value=True),
                metadata=Mock(return_value={"enabled": False, "ready": False, "phase": "OFF", "reason": "NOT_ENABLED"})),
            auto_controller=SimpleNamespace(capability=Mock(return_value={"mode": "send", "can_observe": True, "can_send": True}),
                has_unverified_dispatch=Mock(return_value=False),
                core=SimpleNamespace(store_guarded=Mock(return_value=False))),
            _set_auto_enabled=Mock(), ensure_session_browser=Mock(return_value=self.browser))
        self.adapter = DouyinFleetAdapter(self.host)

    def test_preflight_capability_is_available_before_explicit_enable(self):
        state = self.adapter.inspect("douyin-a")
        self.assertTrue(state["ready"])
        self.assertTrue(state["can_send"])
        self.assertEqual((state["platform"], state["shop_id"], state["user_id"]),
                         ("douyin", "douyin-shop", "douyin-operator"))
        self.host._set_auto_enabled.assert_not_called()
        self.registry.set_reply_policy.assert_not_called()

    def test_saved_identity_does_not_replace_page_and_source_readiness(self):
        cases = (lambda: self.host.account_states.update({"douyin-a": "unverified"}),
                 lambda: self.host.page_states.update({"douyin-a": ("loading", "loading")}),
                 lambda: setattr(self.browser, "current_route_kind", "merchant"),
                 lambda: setattr(self.host.store_runtime._capable, "return_value", False))
        for mutate in cases:
            with self.subTest(mutate=mutate):
                self.setUp()
                mutate()
                self.assertFalse(self.adapter.inspect("douyin-a")["ready"])
                self.host._set_auto_enabled.assert_not_called()

    def test_read_only_capability_cannot_become_send_support(self):
        self.host.auto_controller.capability.return_value = {"mode": "read_only", "can_observe": True, "can_send": False}
        self.assertFalse(self.adapter.inspect("douyin-a")["can_send"])

    def test_prepare_opens_only_the_requested_owned_browser_and_never_arms_replies(self):
        self.assertTrue(self.adapter.prepare("douyin-a"))
        self.host.ensure_session_browser.assert_called_once_with("douyin-a")
        self.browser.open.assert_called_once_with()
        self.host._set_auto_enabled.assert_not_called()

    def test_enable_and_pause_use_existing_policy_and_runtime_entry(self):
        self.adapter.set_enabled("douyin-a", True)
        self.adapter.set_enabled("douyin-a", False)
        self.assertEqual(self.registry.set_reply_policy.call_count, 2)
        self.registry.set_reply_policy.assert_called_with("douyin-a", auto_reply_enabled=False)
        self.host._set_auto_enabled.assert_called_with("douyin-a", False)

    def test_unverified_delivery_is_reported_separately_from_readiness(self):
        self.host.auto_controller.has_unverified_dispatch.return_value = True
        self.assertTrue(self.adapter.metadata("douyin-a")["unverified_dispatch"])


class _FakeAdapterShell:
    """按平台声明 fleet 能力、其余属性代理到共享 fake adapter（2026-11-18
    P0 泛化配套：fleet 恢复/自愈/pilot 改由 adapter 能力属性驱动）。"""
    def __init__(self, inner):
        self._inner = inner
    def __getattr__(self, name):
        return getattr(self._inner, name)


class _FakeDouyinAdapterShell(_FakeAdapterShell):
    platform = "douyin"
    uses_intent = True
    supports_page_resume = True
    supports_receipt_resume = False
    pilot_enforced = True
    legacy_titan_intents = False


class _FakePddAdapterShell(_FakeAdapterShell):
    platform = "pinduoduo"
    uses_intent = False
    supports_page_resume = False
    supports_receipt_resume = True
    pilot_enforced = False
    legacy_titan_intents = True


class FakeCoordinatorAdapter:
    def __init__(self, registry):
        self.registry = registry
        self.prepares, self.enables = [], []
        self.ready = True
        self.ready_by_sid, self.prepare_results, self.inspect_errors = {}, {}, {}
        self.states = {}
        self.stop_rejected = False
        self.enable_rejected = False
        self.dispose = Mock(return_value=True)

    def prepare(self, sid):
        self.prepares.append(sid)
        return self.prepare_results.get(sid, {"started": True, "reason": "SYNTHETIC_PREPARED"})

    def inspect(self, sid):
        if sid in self.inspect_errors:
            raise RuntimeError(self.inspect_errors[sid])
        ready = self.ready_by_sid.get(sid, self.ready)
        return {**self.registry.get(sid), "ready": ready, "can_send": ready}

    def backend_session_binding(self, sid):
        return self.inspect(sid)

    def set_enabled(self, sid, enabled):
        self.enables.append((sid, enabled))
        if not enabled and self.stop_rejected:
            return False
        if enabled and self.enable_rejected:
            raise RuntimeError("synthetic enable failed")
        self.states[sid] = {"enabled": enabled, "ready": enabled and self.ready,
            "phase": "RUNNING" if enabled else "PAUSED", "reason": "SYNTHETIC_STATE"}
        return True

    def metadata(self, sid):
        return copy.deepcopy(self.states.get(sid, {"enabled": False, "ready": False,
            "phase": "OFF", "reason": "NOT_ENABLED"}))


class PureCoordinatorHarness:
    # Exercise the production methods without creating QObject/QTimer/app.
    start = ReceptionFleetCoordinator.start
    pause = ReceptionFleetCoordinator.pause
    tick = ReceptionFleetCoordinator.tick
    store_metadata = ReceptionFleetCoordinator.store_metadata
    metadata = ReceptionFleetCoordinator.metadata
    _publish = ReceptionFleetCoordinator._publish

    def _admit_sequentially(self, ids):
        # Launch admission runs on a QTimer in production. This harness has no
        # QObject, so admit in the same order the interval would; the tests only
        # need to see which stores the launch admits and which it leaves paused.
        for sid in ids:
            self.start((sid,))

    def __getattr__(self, name):
        method = getattr(ReceptionFleetCoordinator, name, None)
        if isinstance(ReceptionFleetCoordinator.__dict__.get(name), staticmethod):
            return method
        if callable(method):
            return MethodType(method, self)
        raise AttributeError(name)

    def __init__(self, records, registry_path=None):
        self.registry = FakeRegistry(records)
        # Mirrors the production constructor: a stored operator pause must be
        # read back, never silently forgotten by a relaunch.
        self.registry.path = registry_path
        self.registry.list_sessions = lambda: list(records.values())
        def write(sid, **policy):
            self.registry.records[sid].update(policy)
            return self.registry.records[sid]
        self.registry.set_reply_policy.side_effect = write
        self.adapter = FakeCoordinatorAdapter(self.registry)
        self.pdd = self.adapter
        self.host = SimpleNamespace(registry=self.registry, _disposed=False,
            auto_controller=SimpleNamespace(core=SimpleNamespace(store_guarded=Mock(return_value=False))))
        # 2026-11-18 P0 泛化：fleet 按 adapter 能力声明驱动恢复/自愈/pilot
        # （不再按平台字符串）——harness 的单一 fake adapter 需要按平台
        # 声明能力才能复现 douyin（intent 链）/pdd（pending re-probe）的
        # 原始行为分叉。
        self.adapters = {"douyin": _FakeDouyinAdapterShell(self.adapter),
                         "pinduoduo": _FakePddAdapterShell(self.adapter)}
        self.now, self.timeout = 0.0, 10.0
        self.clock = lambda: self.now
        self.fleet = ReceptionFleet(FleetRegistryView(self.registry, self.pdd), self.adapters,
                                    clock=self.clock)
        self._pending, self._targets, self._blocked = {}, set(), {}
        self._launch_waiting = {}
        self._launch_timer = None
        self._preflight_only = set()
        self._restore_at = {}
        self._startup_reloads = {}
        # The harness bypasses QObject construction but runs the real stall
        # recovery tick. Keep the same state container as that constructor.
        self._runtime_stalls = {}
        self._follow_new_sessions = None
        self._explicit_pause, self._saved_follow_new, self._individually_enabled = (
            _read_reception_switches(self.registry))
        # This harness bypasses the QObject constructor; mirror its two
        # receipt lifecycle containers without replacing any production check.
        self._receipt_resume_permits = {}
        self._pending_receipt_resumes = {}
        self._page_resumes = {}
        # 页面池编排状态（mirror 生产构造）。harness 未镜像 host.browsers 等
        # 编排所需属性，这里显式禁用页面池避免意外挂起/唤醒；生产默认开启，
        # 编排行为由独立 harness 覆盖，不在本套件里随生产默认值浮动。
        from ui.reception_page_pool import PagePoolConfig, PagePoolPolicy
        self._page_pool = PagePoolPolicy(PagePoolConfig.from_env(env={"VUTIDE_PAGE_POOL": "0"}))
        self._parked = set()
        self._stopping = {}
        self._page_pool_tick_at = 0.0
        self._ever_enabled = set()
        self._pilot_only = set()
        self._intents, self._pending_tokens, self._intent_generation = {}, {}, 0
        self._pdd_intents = {}
        self._preflights, self._preflight_states, self._preflight_prepared = {}, {}, set()
        self._preflight_checked_at = {}
        self._disposed, self._last = False, None
        self.changed = SimpleNamespace(emit=Mock())
        self.timer = SimpleNamespace(stop=Mock())


def coordinator_record(sid, shop="shop-a", operator="operator-a"):
    return {"session_id": sid, "platform": "douyin", "shop_id": shop, "user_id": operator,
        "identity_verified": True, "auto_reply_enabled": False, "ai_enabled": False}


class EmbeddedPinduoduoAdmissionTests(unittest.TestCase):
    # Embedded-page pinduoduo delivery has no legacy Titan intent: the pending
    # admission must stay probe-driven exactly like douyin. The FakeAdapter has
    # no recovery_snapshot/set_enable_guard, so start() creates no pdd intent.

    def test_pending_pinduoduo_without_intent_waits_then_enables_when_source_ready(self):
        record = coordinator_record("pdd-a", "pdd-shop", "pdd-operator")
        record["platform"] = "pinduoduo"
        c = PureCoordinatorHarness({"pdd-a": record})
        c.adapter.ready = False
        c.start(["pdd-a"])
        # Probe not ready: embedded pinduoduo pending stays (douyin semantics),
        # never stranding through a legacy no-op, never blocking instantly.
        self.assertIn("pdd-a", c._pending)
        self.assertNotIn("pdd-a", c._blocked)
        self.assertEqual(c.adapter.enables, [])
        self.assertEqual(c.store_metadata("pdd-a")["phase"], "PREPARING")
        # Native source becomes ready -> same probe-driven enable path as douyin.
        c.adapter.ready = True
        c.tick()
        self.assertEqual(c.adapter.enables, [("pdd-a", True)])
        self.assertNotIn("pdd-a", c._pending)
        self.assertEqual(c.store_metadata("pdd-a")["phase"], "RUNNING")

    def test_pending_pinduoduo_never_creates_legacy_titan_intent(self):
        record = coordinator_record("pdd-b", "pdd-shop", "pdd-operator")
        record["platform"] = "pinduoduo"
        c = PureCoordinatorHarness({"pdd-b": record})
        c.adapter.ready = False
        c.start(["pdd-b"])
        self.assertEqual(c._pdd_intents, {})
        c.tick()
        self.assertEqual(c._pdd_intents, {})

    def test_pause_marks_explicit_stop_so_self_heal_never_readmits(self):
        record = coordinator_record("pdd-c", "pdd-shop", "pdd-operator")
        record["platform"] = "pinduoduo"
        c = PureCoordinatorHarness({"pdd-c": record})
        c.start(["pdd-c"])
        self.assertIn("pdd-c", c._targets)
        c.pause(["pdd-c"])
        self.assertIn("pdd-c", c._explicit_pause)
        # A read-only metadata() query re-adds the target; the explicit pause
        # mark still keeps the self-heal scan from re-admitting the store.
        c.store_metadata("pdd-c")
        self.assertIn("pdd-c", c._targets)
        c.adapter.ready = True
        c.tick()
        self.assertNotIn("pdd-c", c._pending)
        self.assertFalse(c.store_metadata("pdd-c")["enabled"])
        # Explicit start() clears the mark and admits normally.
        c.start(["pdd-c"])
        self.assertNotIn("pdd-c", c._explicit_pause)
        self.assertEqual(c.store_metadata("pdd-c")["phase"], "RUNNING")

    def test_tick_restore_readmits_faulted_store_once_source_recovers(self):
        record = coordinator_record("pdd-d", "pdd-shop", "pdd-operator")
        record["platform"] = "pinduoduo"
        c = PureCoordinatorHarness({"pdd-d": record})
        c.start(["pdd-d"])
        self.assertEqual(c.store_metadata("pdd-d")["phase"], "RUNNING")
        self.assertNotIn("pdd-d", c._explicit_pause)
        # Transient source fault: the fleet stops the entry without pause().
        c.fleet.disable(["pdd-d"])
        c.adapter.ready = False
        c.tick()
        # 2026-11-21 起 SOURCE_OR_PAGE_NOT_READY 走强制重 attach：自愈扫描
        # 立即重新准入（pending 允许暂存，不再死等 inspect），ready 恢复后
        # 准入自动完成——故障本身既不阻塞也不落 _blocked。
        self.assertNotIn("pdd-d", c._blocked)
        # Source recovers: the self-heal scan re-enters pending admission,
        # which restores the saved reply policy and re-enables the backend.
        c.adapter.ready = True
        c.tick()
        self.assertNotIn("pdd-d", c._pending)
        self.assertEqual(c.store_metadata("pdd-d")["phase"], "RUNNING")
        self.assertTrue(c.registry.get("pdd-d")["auto_reply_enabled"])
        self.assertIn(("pdd-d", True), c.adapter.enables)

    def test_legacy_pdd_intent_is_excluded_from_source_restore_scan(self):
        record = coordinator_record("pdd-e", "pdd-shop", "pdd-operator")
        record["platform"] = "pinduoduo"
        record["legacy_account"] = {"channel_name": "pinduoduo", "shop_id": "pdd-shop", "user_id": "pdd-operator"}
        c = PureCoordinatorHarness({"pdd-e": record})
        c.start(["pdd-e"])
        self.assertIn("pdd-e", c._ever_enabled)
        # A true legacy adapter populates _pdd_intents at start(); the restore
        # scan must never re-admit a store owned by that intent path, even when
        # the source looks healthy again.
        c._pdd_intents["pdd-e"] = {"desired": True, "admitted": False, "recovering": False,
            "binding": {"session_id": "pdd-e"}, "owner": None, "phase": "ACTIVE",
            "reason": "EXPLICIT_START", "attempts": 0, "next_retry": 0.0, "started": 0.0}
        c.fleet.disable(["pdd-e"])
        c.adapter.ready = True
        c.tick()
        self.assertNotIn("pdd-e", c._pending)
        self.assertFalse(c._pending_tokens.get("pdd-e"))


class FleetCoordinatorContractTests(unittest.TestCase):
    def setUp(self):
        self.records = {"a": coordinator_record("a"), "b": coordinator_record("b", "shop-b", "operator-b")}
        self.coordinator = PureCoordinatorHarness(self.records)

    def test_pending_pause_removes_intent_and_source_ready_does_not_restore_it(self):
        self.coordinator.adapter.ready = False
        self.coordinator.start(["a"])
        self.assertIn("a", self.coordinator._pending)
        self.coordinator.pause(["a"])
        self.coordinator.adapter.ready = True
        state = self.coordinator.tick()
        self.assertNotIn("a", self.coordinator._pending)
        self.assertFalse(state["stores"]["a"]["enabled"])
        self.assertNotIn(("a", True), self.coordinator.adapter.enables)

    def test_delayed_launch_preserves_single_store_pause_across_platforms(self):
        for platform in ("douyin", "pinduoduo"):
            with self.subTest(platform=platform):
                records = {"a": {**coordinator_record("a"), "platform": platform},
                           "b": coordinator_record("b", "shop-b", "operator-b")}
                c = PureCoordinatorHarness(records)
                c.pause(["a"])
                c.start_on_launch()
                self.assertIn("a", c._explicit_pause)
                self.assertNotIn("a", c.adapter.prepares)
                self.assertNotIn(("a", True), c.adapter.enables)
                self.assertIn(("b", True), c.adapter.enables)
                self.assertFalse(records["a"]["auto_reply_enabled"])
                c.set_enabled("a", True)
                self.assertNotIn("a", c._explicit_pause)
                self.assertIn(("a", True), c.adapter.enables)

    def test_launch_timer_skips_store_paused_after_first_admission(self):
        from unittest.mock import patch

        c = self.coordinator
        timer = Mock()
        with patch("ui.reception_fleet.QTimer", return_value=timer):
            ReceptionFleetCoordinator._admit_sequentially(c, ["a", "b"])
            self.assertEqual(c.adapter.prepares, ["a"])
            c.pause(["b"])
            step = timer.timeout.connect.call_args.args[0]
            c.now = 25.0
            step()
        self.assertIn("b", c._explicit_pause)
        self.assertEqual(c.adapter.prepares, ["a"])
        self.assertNotIn(("b", True), c.adapter.enables)

    def test_launch_advances_after_predecessor_is_ready_and_idle(self):
        from unittest.mock import patch

        c = self.coordinator
        c.host.store_source = SimpleNamespace(metadata=Mock(return_value={"phase": "ACTIVE", "ready": True}))
        scanner = SimpleNamespace(metadata=Mock(return_value={"phase": "READING"}))
        c.host.store_runtime = SimpleNamespace(pending_scanner=scanner)
        timer = Mock()
        with patch("ui.reception_fleet.QTimer", return_value=timer):
            ReceptionFleetCoordinator._admit_sequentially(c, ["a", "b"])
            step = timer.timeout.connect.call_args.args[0]
            c.now = 10.0
            step()
            self.assertEqual(c.adapter.prepares, ["a"])
            scanner.metadata.return_value = {"phase": "READY"}
            self.assertEqual(c.store_metadata("a")["phase"], "RUNNING")
            c.now = 11.0
            c.fleet._entries["a"].dispatch_pending = True
            step()
            self.assertEqual(c.adapter.prepares, ["a"])
            c.fleet._entries["a"].dispatch_pending = False
            c.now = 12.0
            step()
        self.assertEqual(c.adapter.prepares, ["a", "b"])

    def test_launch_keeps_original_interval_for_unsettled_predecessor(self):
        from unittest.mock import patch

        c = self.coordinator
        c.adapter.ready = False
        c.timeout = 300.0
        timer = Mock()
        with patch("ui.reception_fleet.QTimer", return_value=timer):
            ReceptionFleetCoordinator._admit_sequentially(c, ["a", "b"])
            step = timer.timeout.connect.call_args.args[0]
            for c.now in (10.0, 24.9):
                step()
                self.assertEqual(c.adapter.prepares, ["a"])
            c.now = 25.0
            step()
        self.assertEqual(c.adapter.prepares, ["a", "b"])
        self.assertIn("a", c._pending)

    def test_pause_all_cancels_queued_launch_and_keeps_pause_after_relaunch(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        with TemporaryDirectory() as base:
            path = Path(base) / "embedded_sessions.json"
            self.records["b"]["auto_reply_enabled"] = True
            c = PureCoordinatorHarness(self.records, path)
            timer = Mock()
            with patch("ui.reception_fleet.QTimer", return_value=timer):
                ReceptionFleetCoordinator._admit_sequentially(c, ["a", "b"])
                self.assertEqual(c.adapter.prepares, ["a"])
                step = timer.timeout.connect.call_args.args[0]
                c.pause(persist=True)
                c.now = 26.0
                step()
            self.assertEqual(c.adapter.prepares, ["a"])
            self.assertFalse(self.records["b"]["auto_reply_enabled"])
            timer.stop.assert_called_once()
            relaunch = PureCoordinatorHarness(self.records, path)
            relaunch.start_on_launch()
            self.assertEqual(relaunch.adapter.prepares, [])
            relaunch.start()
            self.assertEqual(relaunch.adapter.prepares, ["a", "b"])
            self.assertEqual(_read_explicit_pause(relaunch.registry), set())

    def test_close_stops_queued_launch_without_saving_an_operator_pause(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        with TemporaryDirectory() as base:
            path = Path(base) / "embedded_sessions.json"
            c = PureCoordinatorHarness(self.records, path)
            with patch("ui.reception_fleet.QTimer", return_value=Mock()):
                ReceptionFleetCoordinator._admit_sequentially(c, ["a", "b"])
                c.pause()
            self.assertEqual(c.adapter.prepares, ["a"])
            self.assertEqual(_read_explicit_pause(c.registry), set())
            relaunch = PureCoordinatorHarness(self.records, path)
            relaunch.start_on_launch()
            self.assertEqual(relaunch.adapter.prepares, ["a", "b"])

    def test_delayed_launch_preserves_ai_setting_pause_and_pending_admission(self):
        c = self.coordinator
        c.adapter.ready = False
        c.start(["b"])
        before = list(c.adapter.prepares)
        c.set_ai_enabled("a", True)
        c.start_on_launch()
        self.assertEqual(c.adapter.prepares, before)
        self.assertIn("b", c._pending)
        self.assertNotIn("a", c._pending)
        self.assertTrue(self.records["a"]["ai_enabled"])
        c.adapter.ready = True
        c.tick()
        self.assertNotIn(("a", True), c.adapter.enables)
        self.assertIn(("b", True), c.adapter.enables)

    def test_delayed_launch_with_all_stores_paused_or_disposed_has_no_admission(self):
        c = self.coordinator
        c.pause(["a", "b"])
        c.start_on_launch()
        self.assertEqual(c.adapter.prepares, [])
        self.assertFalse(any(enabled for _, enabled in c.adapter.enables))
        c._explicit_pause.clear()
        c.host._disposed = True
        c.start_on_launch()
        self.assertEqual(c.adapter.prepares, [])

    def test_relaunch_restores_reception_that_a_safety_pause_had_switched_off(self):
        # pause() writes auto_reply_enabled=False and the store runtime honours
        # that policy, so a relaunch that only re-admitted the store would leave
        # the shop silently off until someone clicked it. Restoring the policy
        # on launch is what makes a restart the remedy for a stuck store.
        records = {"a": coordinator_record("a")}
        c = PureCoordinatorHarness(records)
        self.assertFalse(records["a"]["auto_reply_enabled"])
        c.start_on_launch()
        self.assertTrue(records["a"]["auto_reply_enabled"])
        self.assertIn(("a", True), c.adapter.enables)

    def test_operator_pause_survives_a_relaunch_and_only_an_explicit_start_revokes_it(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "embedded_sessions.json")
            records = {"a": coordinator_record("a")}
            c = PureCoordinatorHarness(records, path)
            c.set_enabled("a", True)
            self.assertIn(("a", True), c.adapter.enables)
            c.set_enabled("a", False)  # The operator stops this shop by hand.
            self.assertIn("a", c._explicit_pause)
            # Relaunch: the pause must still hold, so the launch must skip it.
            relaunch = PureCoordinatorHarness(records, path)
            self.assertIn("a", relaunch._explicit_pause)
            relaunch.start_on_launch()
            self.assertNotIn(("a", True), relaunch.adapter.enables)
            # Starting it again is also an operator choice, so it is remembered.
            relaunch.set_enabled("a", True)
            self.assertIn(("a", True), relaunch.adapter.enables)
            latest = PureCoordinatorHarness(records, path)
            self.assertNotIn("a", latest._explicit_pause)

    def test_rejected_duplicate_admission_does_not_leave_saved_auto_reply_enabled(self):
        self.records["duplicate"] = coordinator_record("duplicate")
        state = self.coordinator.start(["a", "duplicate"])
        self.assertTrue(state["stores"]["a"]["ready"])
        self.assertEqual(state["stores"]["duplicate"]["reason"], "DUPLICATE_ACCOUNT")
        self.assertFalse(self.records["duplicate"]["auto_reply_enabled"])

    def test_failed_backend_enable_rolls_back_saved_auto_reply_preference(self):
        self.coordinator.adapter.enable_rejected = True
        self.coordinator.start(["a"])
        self.assertFalse(self.records["a"]["auto_reply_enabled"])
        self.assertNotIn("a", self.coordinator._pending)

    def test_pending_stop_rejection_is_visible_and_prevents_reprepare(self):
        self.coordinator.adapter.ready = False
        self.coordinator.start(["a"])
        # Simulate an unresolved backend operation outside admission.
        self.coordinator.adapter.states["a"] = {"enabled": True, "ready": False,
            "phase": "STARTING", "reason": "SYNTHETIC_PENDING"}
        self.coordinator.adapter.stop_rejected = True
        state = self.coordinator.pause(["a"])
        self.assertEqual(state["stores"]["a"]["reason"], "STOP_UNVERIFIED")
        before = len(self.coordinator.adapter.prepares)
        self.coordinator.start(["a"])
        self.assertEqual(len(self.coordinator.adapter.prepares), before)

    def test_core_stop_unverified_is_not_prepared_or_reauthorized_again(self):
        self.coordinator.start(["a"])
        self.coordinator.adapter.stop_rejected = True
        self.coordinator.pause(["a"])
        before = len(self.coordinator.adapter.prepares)
        self.coordinator.start(["a"])
        self.assertEqual(len(self.coordinator.adapter.prepares), before)
        self.assertFalse(self.coordinator.store_metadata("a")["requested"])

    def test_oversized_start_batch_never_hides_existing_running_store(self):
        self.coordinator.start(["a"])
        for index in range(16):
            sid = "new-" + str(index)
            self.records[sid] = coordinator_record(sid, "shop-" + sid, "operator-" + sid)
        state = self.coordinator.start(tuple(self.records))
        self.assertTrue(state["stores"]["a"]["enabled"])
        self.assertTrue(state["stores"]["a"]["ready"])

    def test_startup_timeout_reprepares_after_cooldown(self):
        c = self.coordinator
        c.adapter.ready = False
        c.adapter.stop_runtime = lambda sid: c.adapter.set_enabled(sid, False)
        c.start(["a"])
        first_token = c._pending_tokens["a"]
        c.now = 11.0
        c.tick()
        self.assertNotIn("a", c._pending)
        self.assertNotIn("a", c._pending_tokens)
        c.now = 40.0
        c.tick()
        self.assertEqual(c.adapter.prepares, ["a"])
        original = c.adapter.prepare

        def reprepare(sid):
            self.assertIsNot(c._pending_tokens[sid], first_token)
            self.assertNotIn(sid, c._pending)
            c.adapter.ready = True
            return original(sid)

        c.adapter.prepare = reprepare
        c.now = 41.0
        self.assertEqual(c.tick()["stores"]["a"]["phase"], "RUNNING")
        self.assertEqual(c.adapter.prepares, ["a", "a"])
        self.assertNotIn("a", c._pending_tokens)

    def test_repeated_startup_timeouts_reload_the_page_within_bounds(self):
        c = self.coordinator
        c.adapter.ready = False
        c.adapter.stop_runtime = lambda sid: c.adapter.set_enabled(sid, False)
        reloads = []
        c.host.browsers = {"a": SimpleNamespace(reload=lambda: reloads.append("a"))}
        c.start(["a"])
        # 11: first timeout. 42: self-heal re-admits. 53: second timeout.
        # 84: re-admit again. 95: third timeout crosses the threshold and the
        # frozen page is reloaded once so its cache can re-materialize.
        for now in (11.0, 42.0, 53.0, 84.0, 95.0):
            c.now = now
            c.tick()
        self.assertEqual(reloads, ["a"])
        self.assertEqual(c._startup_reloads["a"]["count"], 0)
        self.assertEqual(c._startup_reloads["a"]["at"], 95.0)
        # Repeated timeout cycles cannot reload again inside the cooldown.
        for now in (126.0, 137.0, 168.0, 179.0, 210.0, 221.0):
            c.now = now
            c.tick()
        self.assertEqual(reloads, ["a"])
        self.assertEqual(c._startup_reloads["a"]["count"], 3)
        c.now = 700.0
        c._maybe_reload_stuck_startup("a")
        self.assertEqual(reloads, ["a", "a"])
        self.assertEqual(c._startup_reloads["a"]["count"], 0)

    def test_verified_douyin_cache_stall_reloads_one_page_before_normal_timeout(self):
        for interruption in (None, "page_changed", "cleanup_unverified", "paused", "selected"):
            with self.subTest(interruption=interruption):
                c = PureCoordinatorHarness({"a": {**coordinator_record("a"), "profile_dir": "store-a",
                    "auto_reply_enabled": True}})
                c.timeout = 300.0
                c.adapter.ready = False
                c.adapter.stop_runtime = lambda sid: c.adapter.set_enabled(sid, False)
                page = object()
                reload = Mock()
                c.host.browsers = {"a": SimpleNamespace(profile=object(), view=SimpleNamespace(page=lambda: page),
                    reload=reload)}
                c.host._identity_epochs = {"a": 1}
                c.host.auto_controller._epochs = {"a": 1}
                c.host.account_states = {"a": "verified"}
                c.host.page_states = {"a": ("ready",)}
                source = {"phase": "CHECKING", "reason": "INGRESS_CACHE_NOT_READY",
                          "cleanup_done": True, "cleanup_confirmed": True}
                c.host.store_source = SimpleNamespace(metadata=lambda _sid: source)
                c.start(["a"])
                c.now = 89.0
                c.tick()
                reload.assert_not_called()
                if interruption == "page_changed":
                    c.host._identity_epochs["a"] += 1
                elif interruption == "cleanup_unverified":
                    source["cleanup_confirmed"] = False
                elif interruption == "paused":
                    c.pause(["a"])
                elif interruption == "selected":
                    c.host.current_session_id = "a"
                c.now = 90.0
                c.tick()
                self.assertEqual(reload.call_count, 1 if interruption is None else 0)
                self.assertNotIn(("a", True), c.adapter.enables)

    def test_startup_reload_respects_pause_and_missing_browser(self):
        record = {**coordinator_record("a"), "auto_reply_enabled": True}
        c = PureCoordinatorHarness({"a": record})
        c.adapter.ready = False
        c.adapter.stop_runtime = lambda sid: c.adapter.set_enabled(sid, False)
        reloads = []
        c.host.browsers = {"a": SimpleNamespace(reload=lambda: reloads.append("a"))}
        # An explicit operator pause must never trigger a page reload.
        c.pause(["a"])
        for _ in range(5):
            c._maybe_reload_stuck_startup("a")
        self.assertEqual(reloads, [])
        self.assertNotIn("a", c._startup_reloads)
        # Without a browser there is nothing to reload and no crash either.
        c._explicit_pause.clear()
        c.host.browsers = {}
        for _ in range(5):
            c._maybe_reload_stuck_startup("a")
        self.assertEqual(reloads, [])
        self.assertEqual(c._startup_reloads["a"]["count"], 5)

    def test_transient_block_creates_a_fresh_owned_admission(self):
        for platform in ("douyin", "pinduoduo"):
            with self.subTest(platform=platform):
                record = {**coordinator_record("a"), "platform": platform, "auto_reply_enabled": True}
                c = PureCoordinatorHarness({"a": record})
                c.adapter.ready = False
                c.adapter.stop_runtime = lambda sid: c.adapter.set_enabled(sid, False)
                c.start(["a"])
                old_token = c._pending_tokens["a"]
                old_intent = c._intents.get("a")
                c.adapter.states["a"] = {"phase": "ERROR", "reason": "AUTH_OR_SOURCE_FAILED",
                                         "enabled": False, "ready": False}
                c.tick()
                self.assertEqual(c._blocked["a"], "AUTH_OR_SOURCE_FAILED")
                self.assertNotIn("a", c._pending_tokens)
                c._tick_restore()
                self.assertEqual(c.adapter.prepares, ["a", "a"])
                token = c._pending_tokens["a"]
                self.assertIsNot(token, old_token)
                if platform == "douyin":
                    self.assertIsNot(c._intents["a"], old_intent)
                self.assertTrue(c._pending_current("a", token, c._intents.get("a")))
                c.adapter.ready = True
                self.assertEqual(c.tick()["stores"]["a"]["phase"], "RUNNING")
                self.assertNotIn("a", c._pending)
                self.assertNotIn("a", c._pending_tokens)

    def test_pending_timeout_is_removed_and_cannot_start_on_a_later_ready_tick(self):
        self.coordinator.adapter.ready = False
        self.coordinator.start(["a"])
        self.coordinator.now = 11.0
        self.coordinator.tick()
        self.coordinator.adapter.ready = True
        self.coordinator.tick()
        self.assertNotIn("a", self.coordinator._pending)
        self.assertNotIn(("a", True), self.coordinator.adapter.enables)


class FleetPreflightTests(unittest.TestCase):
    def setUp(self):
        pdd = {**coordinator_record("pdd", "pdd-shop", "pdd-operator"), "platform": "pinduoduo",
            "legacy_account": {"channel_name": "pinduoduo", "shop_id": "pdd-shop", "user_id": "pdd-operator"}}
        self.records = {"douyin": coordinator_record("douyin", "douyin-shop", "douyin-operator"), "pdd": pdd}
        self.coordinator = PureCoordinatorHarness(self.records)
        self.coordinator.host.current_session_id = "selected-customer-store"
        self.coordinator.host.draft_states = {"selected-customer-store": {"draft": "keep draft", "revision": 9}}

    def assert_not_enabled_or_written(self):
        self.assertEqual(self.coordinator.adapter.enables, [])
        self.coordinator.registry.set_reply_policy.assert_not_called()
        self.assertFalse(self.coordinator.metadata()["all_ready"])
        self.assertEqual(self.coordinator.metadata()["ready"], 0)

    def test_preflight_only_enqueues_until_existing_tick_and_never_authorizes_a_sender(self):
        state = self.coordinator.preflight()
        self.assertEqual((state["phase"], state["checking"], state["checked"], state["preflight_count"]),
                         ("CHECKING", 2, 0, 2))
        self.assertEqual(self.coordinator.adapter.prepares, [])
        self.assert_not_enabled_or_written()
        state = self.coordinator.tick()
        self.assertEqual((state["phase"], state["checking"], state["checked"]), ("CHECKED", 0, 2))
        self.assertEqual(self.coordinator.adapter.prepares, ["douyin", "pdd"])
        for item in state["stores"].values():
            self.assertTrue(item["preflight_ready"])
            self.assertFalse(item["ready"])
            self.assertFalse(item["requested"])
        self.assert_not_enabled_or_written()

    def test_checked_preflight_continues_readonly_rechecks_without_duplicate_prepare(self):
        self.coordinator.preflight()
        self.coordinator.tick()
        for _ in range(3):
            self.coordinator.tick()
        self.assertEqual(self.coordinator.adapter.prepares, ["douyin", "pdd"])
        self.assert_not_enabled_or_written()

    def test_mixed_platform_failure_isolated_from_other_source_and_fixed_reason_is_visible(self):
        self.coordinator.adapter.prepare_results["pdd"] = {"started": False, "reason": "PDD_AUTH_EXPIRED"}
        self.coordinator.preflight()
        state = self.coordinator.tick()
        self.assertEqual(state["stores"]["pdd"]["preflight_phase"], "FAILED")
        self.assertEqual(state["stores"]["pdd"]["preflight_reason"], "PDD_AUTH_EXPIRED")
        self.assertEqual(state["stores"]["douyin"]["preflight_phase"], "CHECKED")
        self.assertEqual((state["checking"], state["checked"], state["preflight_count"]), (0, 1, 2))
        self.assert_not_enabled_or_written()

    def test_pdd_saved_switches_remain_off_while_backend_is_readonly_checked(self):
        self.coordinator.preflight(["pdd"])
        self.coordinator.tick()
        self.assertTrue(self.coordinator.store_metadata("pdd")["preflight_ready"])
        self.assertFalse(self.records["pdd"]["auto_reply_enabled"])
        self.assertFalse(self.records["pdd"]["ai_enabled"])
        self.assert_not_enabled_or_written()

    def test_readonly_preflight_never_selects_another_store_or_changes_draft(self):
        before = (self.coordinator.host.current_session_id, copy.deepcopy(self.coordinator.host.draft_states))
        self.coordinator.preflight()
        self.coordinator.tick()
        self.assertEqual((self.coordinator.host.current_session_id, self.coordinator.host.draft_states), before)
        self.assert_not_enabled_or_written()

    def test_existing_running_store_is_kept_running_without_preparing_or_changing_its_switches(self):
        self.coordinator.start(["douyin"])
        writes = self.coordinator.registry.set_reply_policy.call_count
        enables = list(self.coordinator.adapter.enables)
        self.coordinator.preflight()
        state = self.coordinator.tick()
        self.assertTrue(state["stores"]["douyin"]["ready"])
        self.assertNotIn("preflight_phase", state["stores"]["douyin"])
        self.assertEqual(self.coordinator.adapter.prepares.count("douyin"), 1)
        self.assertEqual(self.coordinator.adapter.enables, enables)
        self.assertEqual(self.coordinator.registry.set_reply_policy.call_count, writes)
        self.assertEqual(state["stores"]["pdd"]["preflight_phase"], "CHECKED")

    def test_explicit_start_takes_over_checked_source_and_only_then_writes_preferences(self):
        self.coordinator.preflight(["pdd"])
        self.coordinator.tick()
        self.assert_not_enabled_or_written()
        state = self.coordinator.start(["pdd"])
        self.assertTrue(state["stores"]["pdd"]["requested"])
        self.assertTrue(state["stores"]["pdd"]["ready"])
        self.assertEqual(state["preflight_count"], 0)
        self.assertNotIn("pdd", self.coordinator._preflights)
        self.assertEqual(self.coordinator.adapter.prepares, ["pdd"])
        self.assertEqual(self.coordinator.adapter.enables, [("pdd", True)])
        self.assertTrue(self.records["pdd"]["auto_reply_enabled"])
        self.assertTrue(self.records["pdd"]["ai_enabled"])

    def test_explicit_start_takes_over_checking_source_without_duplicate_prepare(self):
        self.coordinator.adapter.ready_by_sid["douyin"] = False
        self.coordinator.preflight(["douyin"])
        self.coordinator.tick()
        self.assert_not_enabled_or_written()
        self.coordinator.start(["douyin"])
        self.assertIn("douyin", self.coordinator._pending)
        self.assertNotIn("douyin", self.coordinator._preflights)
        self.assertEqual(self.coordinator.adapter.prepares, ["douyin"])
        self.coordinator.adapter.ready_by_sid["douyin"] = True
        self.assertTrue(self.coordinator.tick()["stores"]["douyin"]["ready"])

    def test_preflight_does_not_replace_an_existing_explicit_start_pending(self):
        self.coordinator.adapter.ready_by_sid["douyin"] = False
        self.coordinator.start(["douyin"])
        self.coordinator.preflight(["douyin"])
        self.assertIn("douyin", self.coordinator._pending)
        self.assertNotIn("douyin", self.coordinator._preflights)
        self.assertNotIn("preflight_phase", self.coordinator.store_metadata("douyin"))
        self.assertEqual(self.coordinator.adapter.prepares, ["douyin"])

    def test_unready_preflight_expires_after_300_seconds_without_arming_or_writing(self):
        self.coordinator.adapter.ready = False
        self.coordinator.preflight(["douyin"])
        self.coordinator.tick()
        self.coordinator.now = 300.0
        state = self.coordinator.tick()
        self.assertEqual(state["stores"]["douyin"]["preflight_phase"], "FAILED")
        self.assertEqual(state["stores"]["douyin"]["preflight_reason"], "LOGIN_OR_SOURCE_NOT_READY")
        self.coordinator.adapter.ready = True
        self.coordinator.tick()
        self.assertNotIn("douyin", self.coordinator._preflights)
        self.assert_not_enabled_or_written()

    def test_checked_proof_is_rechecked_on_disconnect_and_eventually_expires(self):
        self.coordinator.preflight(["douyin"])
        self.coordinator.tick()
        self.coordinator.adapter.ready_by_sid["douyin"] = False
        self.assertFalse(self.coordinator.tick()["stores"]["douyin"]["preflight_ready"])
        self.coordinator.adapter.ready_by_sid["douyin"] = True
        self.assertTrue(self.coordinator.tick()["stores"]["douyin"]["preflight_ready"])
        self.coordinator.now = 300.0
        state = self.coordinator.tick()
        self.assertEqual(state["stores"]["douyin"]["preflight_reason"], "PREFLIGHT_EXPIRED")
        self.assert_not_enabled_or_written()

    def test_stale_checked_preflight_cannot_skip_prepare_on_takeover(self):
        # 2026-11-14 P4 新鲜度闸门：CHECKED 预检 300 秒后作废——接管（start）
        # 不得拿着过期 PASS 跳过 adapter.prepare 复核（页面身份可能早已变化）。
        self.coordinator.preflight(["douyin"])
        self.coordinator.tick()
        self.assertEqual(self.coordinator.adapter.prepares, ["douyin"])
        self.coordinator.now = 100.0
        self.coordinator.start(["douyin"])
        self.assertEqual(self.coordinator.adapter.prepares.count("douyin"), 1)
        self.setUp()
        self.coordinator.preflight(["douyin"])
        self.coordinator.tick()
        self.coordinator.now = 400.0
        self.coordinator.start(["douyin"])
        self.assertEqual(self.coordinator.adapter.prepares.count("douyin"), 2)

    def test_checked_age_is_reported_for_observability(self):
        self.coordinator.preflight(["douyin"])
        self.coordinator.tick()
        meta = self.coordinator.store_metadata("douyin")
        self.assertEqual(meta["preflight_checked_seconds"], 0)
        self.coordinator.now = 120.0
        self.assertEqual(self.coordinator.store_metadata("douyin")["preflight_checked_seconds"], 120)

    def test_transient_prepare_failure_retries_before_first_admission(self):
        for first in ({"started": False, "reason": "SOURCE_OR_PAGE_NOT_READY"}, RuntimeError("busy")):
            with self.subTest(first=first):
                c = PureCoordinatorHarness({"a": coordinator_record("a")})
                c.adapter.prepare = Mock(side_effect=[first, True])
                c.start(["a"])
                intent = c._intents["a"]
                self.assertFalse(intent["admitted"])
                self.assertEqual(c.store_metadata("a")["recovery_phase"], "RETRY_WAIT")
                c.now = 1.9
                c.tick()
                c.adapter.prepare.assert_called_once_with("a")
                c.now = 2.0
                c.tick()  # prepare again; only the next fresh probe can admit
                self.assertEqual(c.adapter.prepare.call_count, 2)
                self.assertNotIn(("a", True), c.adapter.enables)
                self.assertEqual(c.tick()["stores"]["a"]["phase"], "RUNNING")
                self.assertTrue(intent["admitted"])
                self.assertNotIn("a", c._pending_tokens)

    def test_initial_prepare_retry_respects_pause_and_unverified_delivery(self):
        for blocked_by in ("pause", "delivery", "backend_delivery"):
            with self.subTest(blocked_by=blocked_by):
                c = PureCoordinatorHarness({"a": coordinator_record("a")})
                c.adapter.prepare = Mock(side_effect=[False, True])
                c.start(["a"])
                if blocked_by == "pause":
                    c.pause(["a"])
                elif blocked_by == "delivery":
                    c.host.auto_controller.core.store_guarded.return_value = True
                else:
                    c.adapter.states["a"] = {"phase": "PAUSED", "enabled": False, "ready": False,
                                             "unverified_dispatch": True}
                c.now = 3.0
                c.tick()
                c.tick()
                c.adapter.prepare.assert_called_once_with("a")
                self.assertNotIn(("a", True), c.adapter.enables)
                self.assertNotIn("a", c._pending_tokens)

    def test_initial_prepare_retry_is_cancelled_by_pause_inside_prepare(self):
        c = PureCoordinatorHarness({"a": coordinator_record("a")})

        def retry(sid):
            c.pause([sid])
            return True

        original = c.adapter.prepare
        c.adapter.prepare = Mock(return_value=False)
        c.start(["a"])
        c.adapter.prepare = retry
        c.now = 2.0
        c.tick()
        c.adapter.prepare = original
        c.now = 60.0
        c.tick()
        self.assertIn("a", c._explicit_pause)
        self.assertNotIn("a", c._pending_tokens)
        self.assertNotIn(("a", True), c.adapter.enables)

    def test_recovery_metadata_exception_backs_off_instead_of_rejecting(self):
        # 2026-11-15 强制接管：恢复 tick 读 adapter metadata 异常属瞬时故障
        # （浏览器重建中/运行时短暂不可用），退避重试而非一次异常即
        # RECOVERY_BACKEND_STOPPED 永久挂起。
        c = self.coordinator
        c.start(["douyin"])
        self.assertEqual(c.store_metadata("douyin")["phase"], "RUNNING")
        c.fleet.disable(["douyin"])
        original = c.adapters["douyin"].metadata
        c.adapters["douyin"].metadata = Mock(side_effect=RuntimeError("rebuilding"))
        c.tick()
        self.assertTrue(c._intents["douyin"].get("desired"))
        self.assertNotEqual(c._intents["douyin"].get("reason"), "RECOVERY_BACKEND_STOPPED")
        c.adapters["douyin"].metadata = original
        c.now += 10.0
        c.tick()
        self.assertNotIn("douyin", c._blocked)

    def test_manual_prepare_rejection_still_waits_for_operator(self):
        # 确实需要用户配合的原因（扫码登录）才取消意图挂起等人工。
        c = self.coordinator
        original = c.adapter.prepare
        c.adapter.prepare = lambda sid: ({"started": False, "reason": "LOGIN_REQUIRED"}
                                         if sid == "douyin" else original(sid))
        c.start(["douyin"])
        self.assertIn("douyin", c._blocked)
        intent = c._intents["douyin"]
        self.assertFalse(intent["desired"])
        self.assertEqual((intent["phase"], intent["reason"]), ("BLOCKED", "LOGIN_REQUIRED"))
        c.adapter.prepare = original
        c.now = 60.0
        c.tick()
        self.assertNotEqual(c.store_metadata("douyin").get("phase"), "RUNNING")


    def test_explicit_start_reprepares_an_expired_or_failed_monitor(self):
        self.coordinator.preflight(["douyin"])
        self.coordinator.tick()
        self.coordinator.now = 300.0
        self.coordinator.tick()
        self.assert_not_enabled_or_written()
        state = self.coordinator.start(["douyin"])
        self.assertEqual(self.coordinator.adapter.prepares, ["douyin", "douyin"])
        self.assertTrue(state["stores"]["douyin"]["ready"])

    def test_explicit_pause_cancels_preflight_and_later_ready_does_not_resurrect_it(self):
        self.coordinator.adapter.ready = False
        self.coordinator.preflight()
        self.coordinator.tick()
        self.coordinator.pause(["douyin"])
        self.coordinator.adapter.ready = True
        self.coordinator.tick()
        self.assertNotIn("douyin", self.coordinator._preflights)
        self.assertNotIn("preflight_phase", self.coordinator.store_metadata("douyin"))
        self.assertNotIn(("douyin", True), self.coordinator.adapter.enables)
        self.assertEqual(self.coordinator.store_metadata("pdd")["preflight_phase"], "CHECKED")

    def test_dispose_stops_timer_cancels_preflights_and_uses_existing_backend_shutdown(self):
        self.coordinator.adapter.ready = False
        self.coordinator.preflight()
        self.coordinator.tick()
        self.assertTrue(self.coordinator.dispose())
        self.assertEqual(self.coordinator._preflights, {})
        self.assertEqual(self.coordinator._preflight_states, {})
        self.coordinator.timer.stop.assert_called_once_with()
        self.coordinator.adapter.dispose.assert_called_once_with()
        prepared = list(self.coordinator.adapter.prepares)
        self.coordinator.preflight()
        self.coordinator.tick()
        self.assertEqual(self.coordinator.adapter.prepares, prepared)
        self.assertFalse(any(enabled for _sid, enabled in self.coordinator.adapter.enables))

    def test_raw_error_body_is_not_exported_and_other_platform_remains_checked(self):
        self.coordinator.adapter.prepare_results["pdd"] = {"started": False, "reason": "secret credential body"}
        self.coordinator.preflight()
        state = self.coordinator.tick()
        self.assertEqual(state["stores"]["pdd"]["preflight_reason"], "PREFLIGHT_REJECTED")
        self.assertNotIn("secret credential body", str(state))
        self.assertTrue(state["stores"]["douyin"]["preflight_ready"])
        self.assert_not_enabled_or_written()

    def test_uppercase_unlisted_error_body_is_not_treated_as_a_fixed_reason(self):
        self.coordinator.adapter.prepare_results["pdd"] = {"started": False, "reason": "PRIVATE_ACCOUNT_123456"}
        self.coordinator.preflight()
        state = self.coordinator.tick()
        self.assertEqual(state["stores"]["pdd"]["preflight_reason"], "PREFLIGHT_REJECTED")
        self.assertNotIn("PRIVATE_ACCOUNT_123456", str(state))
        self.assert_not_enabled_or_written()

    def test_existing_unverified_dispatch_cannot_be_prepared_or_reported_checked(self):
        self.coordinator._blocked["douyin"] = "STOP_UNVERIFIED"
        self.coordinator.preflight(["douyin"])
        self.coordinator.tick()
        self.assertEqual(self.coordinator.store_metadata("douyin")["preflight_reason"], "STOP_UNVERIFIED")
        self.assertEqual(self.coordinator.adapter.prepares, [])
        self.assert_not_enabled_or_written()

    def test_same_shop_two_operators_may_be_checked_but_explicit_start_still_uses_one_ai_owner(self):
        self.records["standby"] = coordinator_record("standby", "douyin-shop", "other-operator")
        self.coordinator.preflight(["douyin", "standby"])
        self.assertEqual(self.coordinator.tick()["checked"], 2)
        self.assert_not_enabled_or_written()
        state = self.coordinator.start(["douyin", "standby"])
        self.assertTrue(state["stores"]["douyin"]["ready"])
        self.assertEqual(state["stores"]["standby"]["reason"], "SHOP_ALREADY_ACTIVE")
        self.assertNotIn(("standby", True), self.coordinator.adapter.enables)

    def test_source_preflight_capacity_is_bounded_without_double_counting_checked_sources(self):
        for index in range(15):
            sid = "extra-" + str(index)
            self.records[sid] = coordinator_record(sid, "shop-" + sid, "operator-" + sid)
        self.coordinator.preflight(["douyin", "pdd"])
        self.coordinator.tick()
        self.coordinator.preflight(tuple(self.records))
        state = self.coordinator.tick()
        self.assertEqual(state["checked"], 16)
        self.assertEqual(state["preflight_count"], 17)
        self.assertEqual(len(self.coordinator.adapter.prepares), 16)
        self.assert_not_enabled_or_written()


class FleetPreflightClassificationTests(unittest.TestCase):
    """2026-11-14 P2 失败分类：LIVE_IDENTITY_UNVERIFIED 细分为
    LOGIN_REQUIRED（需人工扫码）与 ACCOUNT_MISMATCH（串号，零容忍冻结）。"""

    def setUp(self):
        self.records = {"douyin": coordinator_record("douyin", "douyin-shop", "douyin-operator")}
        self.coordinator = PureCoordinatorHarness(self.records)
        self.coordinator.host.account_states = {"douyin": "verified"}
        self.coordinator.host.browsers = {"douyin": SimpleNamespace(current_route_kind="chat_url")}
        original = self.coordinator.adapter.inspect
        self._real_inspect = original
        # 强制 fleet._inspect 走 LIVE_IDENTITY_UNVERIFIED（页面身份与注册行不符）。
        self.coordinator.adapter.inspect = lambda sid: (
            {**original(sid), "shop_id": "someone-else"} if sid == "douyin" else original(sid))

    def assert_not_enabled_or_written(self):
        self.assertEqual(self.coordinator.adapter.enables, [])
        self.coordinator.registry.set_reply_policy.assert_not_called()

    def test_account_mismatch_fails_fast_and_freezes_auto_retry(self):
        self.coordinator.host.account_states["douyin"] = "mismatch"
        self.coordinator.preflight(["douyin"])
        state = self.coordinator.tick()
        self.assertEqual(state["stores"]["douyin"]["preflight_phase"], "FAILED")
        self.assertEqual(state["stores"]["douyin"]["preflight_reason"], "ACCOUNT_MISMATCH")
        self.assert_not_enabled_or_written()

    def test_login_required_for_unverified_account_or_login_route(self):
        for mutate in (lambda: self.coordinator.host.account_states.update({"douyin": "unverified"}),
                       lambda: self.coordinator.host.browsers.update(
                           {"douyin": SimpleNamespace(current_route_kind="login")})):
            with self.subTest(mutate=mutate):
                self.setUp()
                mutate()
                self.coordinator.preflight(["douyin"])
                state = self.coordinator.tick()
                self.assertEqual(state["stores"]["douyin"]["preflight_phase"], "FAILED")
                self.assertEqual(state["stores"]["douyin"]["preflight_reason"], "LOGIN_REQUIRED")
                self.assert_not_enabled_or_written()

    def test_restore_scan_stops_retrying_mismatch_until_operator_starts(self):
        # 串号零容忍：自愈扫描在串号期间降为低频复探，不得 30 秒一轮无限
        # 重试打停；串号解除（账号核对恢复+页面身份恢复）后自愈重新准入。
        c = self.coordinator
        original = self._real_inspect
        # 类 setUp 已装串号桩：先卸桩正常准入，再装桩模拟串号跌落。
        c.adapter.inspect = original
        c.start(["douyin"])
        self.assertEqual(c.store_metadata("douyin")["phase"], "RUNNING")
        c.adapter.inspect = lambda sid: (
            {**original(sid), "shop_id": "someone-else"} if sid == "douyin" else original(sid))
        # 接上串号桩：页面身份与注册行不符 + 账号核对 mismatch。
        c.fleet.disable(["douyin"])
        c.host.account_states["douyin"] = "mismatch"
        c.tick()
        self.assertNotIn("douyin", c._pending)
        self.assertNotIn("douyin", c._pending_tokens)
        # 冻结生效：后续自愈扫描不再自动重试。
        for _ in range(3):
            c.tick()
        self.assertNotIn("douyin", c._pending)
        # 串号解除：账号核对恢复 + 页面身份恢复；冻结期（120 秒）内低频
        # 复探不动作，到期后自愈重新准入（冻结已清）。
        c.host.account_states["douyin"] = "verified"
        c.adapter.inspect = original
        c.tick()
        self.assertNotIn("douyin", c._pending)
        c.now = 130.0
        c.tick()
        self.assertEqual(c.store_metadata("douyin")["phase"], "RUNNING")

class CompositeSourceSummaryTests(unittest.TestCase):
    def test_source_ready_uses_facade_metadata_without_requiring_states_attribute(self):
        rows={"douyin":{"ready":True,"phase":"ACTIVE"},"pdd":{"ready":True,"phase":"READY"},
              "off":{"ready":False,"phase":"STOPPED"},
              "uncertain":{"ready":True,"phase":"ACTIVE","receive_result_unverified":True},
              "malformed":{"ready":True,"phase":"ACTIVE","receive_result_unverified":"false"}}
        source=SimpleNamespace(metadata=lambda sid:rows[sid])
        coordinator=SimpleNamespace(_targets=set(rows),_pending={},_disposed=False,
            host=SimpleNamespace(store_source=source),store_metadata=lambda sid:{
                "enabled":True,"ready":rows[sid]["ready"],"phase":"RUNNING"})
        self.assertEqual(ReceptionFleetCoordinator.metadata(coordinator)["source_ready"],2)


if __name__ == "__main__":
    unittest.main()
