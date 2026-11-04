import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from ui.auto_reply.manager import AutoReplyManager
from ui.native_reception import NativeReceptionUI
from ui.reception_auto_reply import effective_session, store_enable_guard_reason
from ui.reception_fleet import DouyinFleetAdapter


class _Signal:
    def connect(self, callback):
        pass


class _LegacyThread:
    def __init__(self, account):
        self.connection_success = _Signal()
        self.connection_failed = _Signal()
        self.finished = _Signal()
    def start(self):
        pass


class PilotUiTests(unittest.TestCase):
    def test_effective_session_is_volatile_and_invalid_binding_revokes_overlay(self):
        record = {"session_id": "s", "platform": "douyin", "shop_id": "shop", "user_id": "op",
                  "auto_reply_enabled": False}
        host = SimpleNamespace(registry=SimpleNamespace(get=lambda sid: record))
        core = SimpleNamespace(pilot_active=lambda sid: True, pilot_binding_valid=lambda *args: True)
        result = effective_session(host, core, "s")
        self.assertTrue(result["auto_reply_enabled"])
        self.assertFalse(record["auto_reply_enabled"])
        self.assertIsNot(result, record)
        core.pilot_binding_valid = lambda *args: False
        record["auto_reply_enabled"] = True
        self.assertFalse(effective_session(host, core, "s")["auto_reply_enabled"])
        self.assertTrue(record["auto_reply_enabled"])

    def test_guard_only_uses_pilot_guard_for_selected_douyin(self):
        record = {"session_id": "s", "platform": "douyin", "shop_id": "shop", "user_id": "op",
                  "identity_verified": True}
        host = SimpleNamespace(registry=SimpleNamespace(get=lambda sid: record))
        core = SimpleNamespace(pilot_active=lambda sid: True, pilot_guarded=lambda *args: False,
                               store_guarded=lambda *args: True)
        self.assertEqual(store_enable_guard_reason(host, core, "s"), "")
        record["platform"] = "pinduoduo"
        self.assertEqual(store_enable_guard_reason(host, core, "s"), "STORE_GUARD_UNAVAILABLE")
        record["platform"] = "douyin"
        core.pilot_guarded = lambda *args: (_ for _ in ()).throw(RuntimeError("db"))
        self.assertEqual(store_enable_guard_reason(host, core, "s"), "STORE_GUARD_UNAVAILABLE")
        core.pilot_active = lambda sid: "not-a-bool"
        self.assertEqual(store_enable_guard_reason(host, core, "s"), "STORE_GUARD_UNAVAILABLE")

    def test_legacy_sender_guard_is_atomic_and_token_bound(self):
        manager = AutoReplyManager()
        token, other = object(), object()
        account = {"channel_name": "pinduoduo", "shop_id": "shop", "user_id": "op", "username": "test"}
        self.assertTrue(manager.acquire_reception_pilot_guard(token))
        self.assertFalse(manager.start_auto_reply(account))
        self.assertFalse(manager.release_reception_pilot_guard(other))
        self.assertTrue(manager.release_reception_pilot_guard(token))
        with patch("ui.auto_reply.manager.AutoReplyThread", _LegacyThread):
            self.assertTrue(manager.start_auto_reply(account))
        self.assertFalse(manager.acquire_reception_pilot_guard(object()))

    def test_pilot_adapter_never_persists_auto_reply_preference(self):
        record = {"session_id": "s", "platform": "douyin", "shop_id": "shop", "user_id": "op",
                  "identity_verified": True, "auto_reply_enabled": False}
        registry = SimpleNamespace(get=lambda sid: record, set_reply_policy=Mock())
        core = SimpleNamespace(pilot_active=lambda sid: True, pilot_guarded=lambda *args: False)
        host = SimpleNamespace(registry=registry, auto_controller=SimpleNamespace(core=core), _set_auto_enabled=Mock())
        adapter = DouyinFleetAdapter(host)
        adapter.set_enabled("s", True)
        adapter.set_enabled("s", False)
        registry.set_reply_policy.assert_not_called()
        self.assertEqual(host._set_auto_enabled.call_count, 2)

    def test_revoked_pilot_keeps_preferences_and_other_stores_blocked(self):
        record = {"session_id": "s", "platform": "douyin", "shop_id": "shop", "user_id": "op",
                  "identity_verified": True, "auto_reply_enabled": True}
        registry = SimpleNamespace(get=lambda sid: dict(record, session_id=sid), set_reply_policy=Mock())
        core = SimpleNamespace(pilot_active=lambda sid: False, store_guarded=lambda *args: False)
        host = SimpleNamespace(registry=registry, auto_controller=SimpleNamespace(core=core),
            _pilot_guard_token=object(), _pilot_guard_sid="s", _set_auto_enabled=Mock())
        adapter = DouyinFleetAdapter(host)
        with self.assertRaises(RuntimeError):
            adapter.set_enabled("s", True)
        adapter.set_enabled("s", False)
        registry.set_reply_policy.assert_not_called()
        self.assertEqual(store_enable_guard_reason(host, core, "another"), "PILOT_OTHER_STORE_DISABLED")

    def test_legacy_start_and_pilot_guard_cannot_cross(self):
        manager = AutoReplyManager()
        entered, release = threading.Event(), threading.Event()
        account = {"channel_name": "pinduoduo", "shop_id": "shop", "user_id": "op", "username": "test"}
        class SlowThread(_LegacyThread):
            def start(self):
                entered.set()
                release.wait(3)
        with patch("ui.auto_reply.manager.AutoReplyThread", SlowThread), ThreadPoolExecutor(max_workers=2) as pool:
            start = pool.submit(manager.start_auto_reply, account)
            self.assertTrue(entered.wait(2))
            guard = pool.submit(manager.acquire_reception_pilot_guard, object())
            release.set()
            self.assertTrue(start.result(timeout=3))
            self.assertFalse(guard.result(timeout=3))

    def test_pilot_only_manager_blocks_legacy_before_and_after_guard(self):
        account = {"channel_name": "pinduoduo", "shop_id": "shop", "user_id": "op", "username": "test"}
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}):
            manager = AutoReplyManager()
        # Restrictions are captured per instance, not removed by later env edits.
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '0'}), \
                patch('ui.auto_reply.manager.AutoReplyThread', _LegacyThread):
            self.assertFalse(manager.start_auto_reply(account))
            token = object()
            self.assertTrue(manager.acquire_reception_pilot_guard(token))
            self.assertFalse(manager.start_auto_reply(account))
            self.assertTrue(manager.release_reception_pilot_guard(token))
            self.assertFalse(manager.start_auto_reply(account))
            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertFalse(any(pool.map(lambda _: manager.start_auto_reply(account), range(20))))
            class Existing:
                stopped = False
                def stop(self): self.stopped = True
                def isRunning(self): return not self.stopped
                def isFinished(self): return self.stopped
            existing = Existing()
            manager.running_accounts['existing'] = existing
            manager.stop_all()
            self.assertTrue(existing.stopped)
            self.assertFalse(manager.running_accounts)
            ordinary = AutoReplyManager()
            self.assertTrue(ordinary.start_auto_reply(account))

    def test_pilot_only_manager_environment_read_error_fails_closed(self):
        class BrokenEnv(dict):
            def get(self, key, default=None):
                if key == 'VUTIDE_DOUYIN_PILOT_ONLY':
                    raise OSError('unavailable')
                return super().get(key, default)
        with patch('ui.auto_reply.manager.os.environ', BrokenEnv(os.environ)):
            manager = AutoReplyManager()
        self.assertFalse(manager.start_auto_reply({"channel_name": "pinduoduo", "shop_id": "shop",
            "user_id": "op", "username": "test"}))

    def test_stopping_legacy_threads_preserves_uncertain_entries_until_confirmed(self):
        manager = AutoReplyManager()
        class Worker:
            def __init__(self):
                self.running = True
                self.fail = False
            def stop(self):
                if self.fail:
                    raise RuntimeError('stop failed')
            def wait(self, ms):
                return False
            def isRunning(self):
                return self.running
            def isFinished(self):
                return not self.running
        worker = Worker()
        manager.running_accounts['legacy'] = worker
        manager.stop_all()
        self.assertFalse(manager.acquire_reception_pilot_guard(object()))
        worker.fail = True
        manager.stop_all()
        self.assertFalse(manager.acquire_reception_pilot_guard(object()))
        worker.running = False
        token = object()
        self.assertTrue(manager.acquire_reception_pilot_guard(token))
        self.assertTrue(manager.release_reception_pilot_guard(token))
        manager.running_accounts['unknown'] = object()
        manager.stop_all()
        self.assertFalse(manager.acquire_reception_pilot_guard(object()))

    def test_thread_scheduled_but_not_started_is_not_mistaken_for_finished(self):
        manager = AutoReplyManager()
        pending = SimpleNamespace(isRunning=lambda: False, isFinished=lambda: False)
        manager.running_accounts['pending'] = pending
        self.assertFalse(manager.acquire_reception_pilot_guard(object()))
        self.assertIs(manager.running_accounts['pending'], pending)

    def test_trial_click_is_selected_douyin_only_and_releases_on_stop(self):
        from ui.reception_pilot_once import OneShotPilot, PilotLaunchIntent, binding_digest
        record = {"session_id": "s", "platform": "douyin", "shop_id": "shop", "user_id": "op",
                  "display_name": "Synthetic", "identity_verified": True, "ai_enabled": True, "auto_reply_enabled": False}
        registry = SimpleNamespace(get=lambda sid: record, list_sessions=lambda: [record])
        core = SimpleNamespace(active=False, _douyin_pilot_only=True)
        core.pilot_active = lambda sid: core.active
        def enable(*args):
            core.active = True
            return object()
        def disable(sid):
            core.active = False
            return True
        core.enable_douyin_pilot, core.enable_bounded_douyin_pilot, core.disable_douyin_pilot = enable, enable, disable
        controller = SimpleNamespace(core=core, prepare_douyin_pilot_authority=lambda sid: object(),
            shutdown_state=lambda sid: {"enabled": False, "pending": False, "in_flight": False, "unverified_dispatch": False})
        fleet = SimpleNamespace(start=Mock(), pause=Mock(), store_metadata=lambda sid: {"phase": "PREPARING", "requested": True})
        host = SimpleNamespace(current_session_id="s", _disposed=False, fleet=fleet, store_runtime=object(),
            auto_controller=controller, registry=registry, browsers={"s": SimpleNamespace(current_route_kind="chat_url")},
            account_states={"s": "verified"}, page_states={"s": ("ready",)}, _deleting_sessions=set(),
            _pilot_guard_token=None, _pilot_guard_sid="", status=SimpleNamespace(setText=Mock()))
        host._pilot_core = lambda: core
        host._refresh_pilot_controls = lambda: None
        host._release_pilot_guard_if_idle = MethodType(NativeReceptionUI._release_pilot_guard_if_idle, host)
        host._stop_douyin_pilot = MethodType(NativeReceptionUI._stop_douyin_pilot, host)
        host._cancel_pilot_once = MethodType(NativeReceptionUI._cancel_pilot_once, host)
        host._pilot_receive_unverified = lambda sid: False
        host._host_lock_failed = False
        host._host_lock = SimpleNamespace(isLocked=lambda: True)
        host.browsers['s']._disposed = False
        host.browsers['s'].view = SimpleNamespace(url=lambda: SimpleNamespace(toString=lambda: 'https://synthetic/chat'))
        manager = AutoReplyManager()
        manager._pilot_only = True
        intent = PilotLaunchIntent('Synthetic', binding_digest(record), frozenset({'a' * 64}))
        once = OneShotPilot(host, intent, manager, clock=lambda:10)
        once.sid, once.state, once._toggling, once._first_chat_url = 's', 'WAIT_READY', True, 'https://synthetic/chat'
        host._pilot_once = once
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}), patch("ui.auto_reply.manager.auto_reply_manager", manager):
            NativeReceptionUI._toggle_douyin_pilot(host)
            fleet.start.assert_called_once_with(["s"])
            self.assertTrue(core.active)
            self.assertFalse(record["auto_reply_enabled"])
            self.assertIsNotNone(manager._pilot_guard)
            NativeReceptionUI._toggle_douyin_pilot(host)
            self.assertFalse(core.active)
            self.assertIsNone(manager._pilot_guard)
            record["platform"] = "pinduoduo"
            fleet.start.reset_mock()
            once = OneShotPilot(host, intent, manager, clock=lambda:10)
            once.sid, once.state, once._toggling, once._first_chat_url = 's', 'WAIT_READY', True, 'https://synthetic/chat'
            host._pilot_once = once
            NativeReceptionUI._toggle_douyin_pilot(host)
            fleet.start.assert_not_called()

    def test_manager_guard_stays_held_if_a_send_is_unverified(self):
        manager = AutoReplyManager()
        token = object()
        self.assertTrue(manager.acquire_reception_pilot_guard(token))
        core = SimpleNamespace(pilot_active=lambda sid: False)
        controller = SimpleNamespace(shutdown_state=lambda sid: {"enabled": False, "pending": False,
            "in_flight": False, "unverified_dispatch": True})
        host = SimpleNamespace(_pilot_guard_token=token, _pilot_guard_sid="s", auto_controller=controller,
                               _pilot_core=lambda: core)
        with patch("ui.auto_reply.manager.auto_reply_manager", manager):
            self.assertFalse(NativeReceptionUI._release_pilot_guard_if_idle(host))
            self.assertIs(manager._pilot_guard, token)

    def test_stop_with_unverified_send_shows_pending_not_stopped(self):
        manager = AutoReplyManager()
        token = object()
        self.assertTrue(manager.acquire_reception_pilot_guard(token))
        core = SimpleNamespace(active=True)
        core.pilot_active = lambda sid: core.active
        core.disable_douyin_pilot = lambda sid: setattr(core, 'active', False)
        controller = SimpleNamespace(core=core, shutdown_state=lambda sid: {"enabled": False,
            "pending": False, "in_flight": False, "unverified_dispatch": True})
        host = SimpleNamespace(current_session_id='s', _disposed=False, fleet=SimpleNamespace(pause=Mock()),
            store_runtime=object(), auto_controller=controller, _pilot_guard_sid='s', _pilot_guard_token=token,
            status=SimpleNamespace(setText=Mock()), _pilot_core=lambda: core, _refresh_pilot_controls=lambda: None)
        host._release_pilot_guard_if_idle = MethodType(NativeReceptionUI._release_pilot_guard_if_idle, host)
        host._stop_douyin_pilot = MethodType(NativeReceptionUI._stop_douyin_pilot, host)
        host._cancel_pilot_once = MethodType(NativeReceptionUI._cancel_pilot_once, host)
        with patch('ui.auto_reply.manager.auto_reply_manager', manager):
            NativeReceptionUI._toggle_douyin_pilot(host)
            self.assertFalse(core.active)
            self.assertIs(manager._pilot_guard, token)
            self.assertIn('待核验', host.status.setText.call_args.args[0])

    def test_real_coordinator_failed_probe_revokes_only_when_idle(self):
        from tests.test_reception_fleet_ui import PureCoordinatorHarness, coordinator_record
        record = coordinator_record('s')
        record['ai_enabled'] = True
        coordinator = PureCoordinatorHarness({'s': record})
        core = SimpleNamespace(active=True)
        core.pilot_active = lambda sid: core.active
        core.pilot_guarded = lambda *args: False
        core.disable_douyin_pilot = lambda sid: setattr(core, 'active', False)
        coordinator.host.auto_controller.core = core
        manager = AutoReplyManager()
        token = object()
        self.assertTrue(manager.acquire_reception_pilot_guard(token))
        coordinator.host._pilot_guard_token = token
        coordinator.host._pilot_guard_sid = 's'
        shutdown = {"enabled": False, "pending": False, "in_flight": False, "unverified_dispatch": False}
        host = SimpleNamespace(_pilot_guard_sid='s', _pilot_guard_token=token, fleet=coordinator,
            auto_controller=SimpleNamespace(shutdown_state=lambda sid: dict(shutdown)),
            status=SimpleNamespace(setText=Mock()), _pilot_core=lambda: core)
        host._release_pilot_guard_if_idle = MethodType(NativeReceptionUI._release_pilot_guard_if_idle, host)
        with patch('ui.auto_reply.manager.auto_reply_manager', manager):
            coordinator.adapter.ready = False
            coordinator.start(['s'])
            NativeReceptionUI._stop_failed_pilot(host, coordinator.metadata())
            self.assertTrue(core.active)  # PREPARING is not failure.
            coordinator.adapter.inspect_errors['s'] = 'probe failed'
            coordinator.tick()
            self.assertEqual(coordinator.store_metadata('s')['phase'], 'BLOCKED')
            shutdown['in_flight'] = True
            NativeReceptionUI._stop_failed_pilot(host, coordinator.metadata())
            self.assertTrue(core.active)
            shutdown['in_flight'] = False
            NativeReceptionUI._stop_failed_pilot(host, coordinator.metadata())
            self.assertFalse(core.active)
            self.assertIsNone(manager._pilot_guard)
            self.assertIn('未启动', host._pilot_failure)
            self.assertFalse(record['auto_reply_enabled'])

    def test_pilot_only_blocks_launch_bulk_and_normal_switch_in_real_coordinator(self):
        from tests.test_reception_fleet_ui import PureCoordinatorHarness, coordinator_record
        a, b = coordinator_record('a'), coordinator_record('b')
        a['ai_enabled'] = True
        b['platform'] = 'pinduoduo'
        c = PureCoordinatorHarness({'a': a, 'b': b})
        core = SimpleNamespace(pilot_active=lambda sid: sid == 'a', pilot_guarded=lambda *args: False)
        c.host.auto_controller.core = core
        c.host._pilot_guard_sid, c.host._pilot_guard_token = 'a', object()
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}):
            c.start_on_launch()
            c.start()
            c.start(['a', 'b'])
            c.start(['b'])
            c.set_enabled('a', True)
            self.assertEqual(c.adapter.prepares, [])
            c.start(['a'])
            self.assertEqual(c.adapter.prepares, ['a'])
            self.assertEqual(c.adapter.enables, [('a', True)])
            self.assertFalse(a['auto_reply_enabled'])
            self.assertFalse(b['auto_reply_enabled'])

    def test_pilot_only_skips_ui_startup_timer_and_blocks_normal_start(self):
        from PyQt6.QtWidgets import QApplication
        from core.embedded_sessions import EmbeddedSessionRegistry
        from tests.test_native_reception import FakeBrowser
        from pathlib import Path
        import tempfile
        app = QApplication.instance() or QApplication(['pilot-ui-test'])
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}):
            registry = EmbeddedSessionRegistry(Path(root) / 'sessions.json')
            fleet = Mock()
            fleet.dispose.return_value = True
            bundle = SimpleNamespace(controller=Mock(), runtime=Mock(), source=Mock(),
                focus=Mock(), fleet_factory=lambda host: fleet)
            bundle.source.dispose.return_value = bundle.controller.dispose.return_value = True
            host = NativeReceptionUI(registry=registry, browser_factory=FakeBrowser,
                enable_identity_probe=False, store_runtime_factory=lambda _: bundle)
            try:
                self.assertFalse(host._fleet_start_timer.isActive())
                host.start_native_auto()
                fleet.start.assert_not_called()
                self.assertIn('仅允许', host.status.text())
            finally:
                host.dispose()
                host.deleteLater()
                app.processEvents()

    def test_deleting_preparing_pilot_revokes_via_actual_runtime_and_controller(self):
        from tests.test_reception_pilot_ingress import PilotIngressTests
        from ui.reception_shop_actions import NativeShopActions
        PilotIngressTests.setUpClass()
        case = PilotIngressTests('test_process_local_overlay_and_pending_are_both_bounded')
        case.setUp()
        try:
            case._enable_pilot()
            self.assertTrue(case.core.pilot_active(case.sid))
            self.assertFalse(case.runtime.metadata(case.sid)['enabled'])
            host = case.fixture.host
            host.auto_controller = case.controller
            host.store_runtime = case.runtime
            host.fleet = host.shop_login = host.store_source = host.cache_observer = None
            host._deleting_sessions = set()
            host._identity_pending = {}
            host._set_auto_enabled = MethodType(NativeReceptionUI._set_auto_enabled, host)
            actions = NativeShopActions.__new__(NativeShopActions)
            actions.host, actions._held, actions._ready = host, {}, {}
            actions._pause(case.sid)
            self.assertFalse(case.core.pilot_active(case.sid))
            self.assertTrue(actions._ready[case.sid]['controller'])
            self.assertIn(case.sid, host._deleting_sessions)
        finally:
            case.doCleanups()


if __name__ == "__main__":
    unittest.main()
