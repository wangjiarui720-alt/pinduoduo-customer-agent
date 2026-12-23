"""Real shell routing with passive fake components; no browser/network/send."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from types import ModuleType

from PyQt6.QtCore import QObject, pyqtSignal

from tests import test_native_reception as fixtures
from ui.native_reception import NativeReceptionUI


class Controller(QObject):
    status_changed = pyqtSignal(str, str, str)
    draft_ready = pyqtSignal(str, str, str, str)

    def __init__(self, host, calls):
        super().__init__(host)
        self.host, self.calls, self.enabled = host, calls, set()
        self.uncertain = False

    def bind_browser(self, *_):
        pass

    def capability(self, sid):
        enabled = self.host.registry.get(sid)["platform"] == "douyin"
        return {"mode": "send" if enabled else "unavailable", "can_send": enabled, "can_observe": enabled}

    def is_enabled(self, sid):
        return sid in self.enabled

    def has_unverified_dispatch(self, _sid):
        return self.uncertain

    def set_enabled(self, sid, value):
        self.calls.append(("direct_controller", sid, value))

    def set_ai_enabled(self, sid, value):
        self.calls.append(("ai", sid, value))

    def manual_intervention(self, sid):
        self.calls.append(("manual", sid))

    def dispose(self):
        self.calls.append(("controller_dispose",))


class Source(QObject):
    capability_changed = pyqtSignal(str)

    def __init__(self, host, calls):
        super().__init__(host)
        self.calls, self.ready, self.cleanup_done = calls, set(), True

    def start_preflight(self):
        self.calls.append(("preflight",))

    def metadata(self, _sid):
        return {"receive_result_unverified": False, "cleanup_done": self.cleanup_done}

    def dispose(self):
        self.calls.append(("source_dispose",))
        return self.cleanup_done


class Runtime(QObject):
    status_changed = pyqtSignal(str, object)

    def __init__(self, host, controller, source, calls):
        super().__init__(host)
        self.controller, self.source, self.calls, self.states = controller, source, calls, {}

    def _capable(self, sid):
        return sid in self.source.ready

    def metadata(self, sid):
        return self.states.get(sid, {"enabled": False, "ready": False, "phase": "OFF"})

    def enable(self, sid, enabled):
        self.calls.append(("runtime", sid, enabled))
        self.states[sid] = {"enabled": enabled, "ready": False,
                            "phase": "RUNNING" if enabled else "PAUSED"}
        if enabled:
            self.controller.enabled.add(sid)
        else:
            self.controller.enabled.discard(sid)
        self.status_changed.emit(sid, self.metadata(sid))
        return self.metadata(sid)

    def dispose(self):
        self.calls.append(("runtime_dispose",))


class ReceptionStoreWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = fixtures.QApplication.instance() or fixtures.QApplication([])

    def setUp(self):
        import tempfile
        from pathlib import Path
        from core.embedded_sessions import EmbeddedSessionRegistry
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.record = self.registry.create("douyin", "SDK 店铺")
        self.sid = self.record["session_id"]
        self.calls = []

        def factory(host):
            controller = Controller(host, self.calls)
            source = Source(host, self.calls)
            runtime = Runtime(host, controller, source, self.calls)
            focus = SimpleNamespace(dispose=lambda: self.calls.append(("focus_dispose",)))
            self.bundle = SimpleNamespace(controller=controller, source=source, runtime=runtime, focus=focus)
            return self.bundle

        self.registry.set_reply_policy(self.sid, auto_reply_enabled=True, ai_enabled=True)
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=fixtures.FakeBrowser,
            import_legacy=False, enable_identity_probe=False, store_runtime_factory=factory)
        self.ui.open_session(self.sid)
        self.ui.browsers[self.sid].current_route_kind = "chat_url"
        self.ui.account_states[self.sid] = "verified"

    def tearDown(self):
        self.bundle.source.cleanup_done = True
        self.ui.dispose()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def ready(self):
        self.bundle.source.ready.add(self.sid)
        self.bundle.source.capability_changed.emit(self.sid)

    def test_unknown_or_unverified_receive_state_stays_visible(self):
        with patch.object(self.bundle.source, 'metadata', return_value={'receive_result_unverified': True}):
            self.assertIn('接收结果待核验', self.ui._receive_display_warning(self.sid))
        with patch.object(self.bundle.source, 'metadata', side_effect=RuntimeError('unavailable')):
            self.assertIn('接收状态暂不可读取', self.ui._receive_display_warning(self.sid))

    def test_saved_true_stays_off_and_unknown_source_disables_whole_store_start(self):
        self.assertEqual(self.calls, [("preflight",)])
        self.assertEqual(self.ui.auto_reply_button.text(), "本店自动接待")
        self.assertFalse(self.ui.auto_reply_button.isEnabled())
        self.assertFalse(self.ui.auto_reply_button.isChecked())
        self.ui._auto_reply_toggled(True)
        self.assertFalse(any(call[0] in {"runtime", "direct_controller"} for call in self.calls))
        self.assertTrue(self.registry.get(self.sid)["auto_reply_enabled"])

    def test_toggle_routes_once_and_duty_waits_for_actual_source_baseline(self):
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "synthetic-shop", "user_id": "synthetic-operator"})
        self.ready()
        self.ui._auto_reply_toggled(True)
        self.assertEqual([c for c in self.calls if c[0] == "runtime"], [("runtime", self.sid, True)])
        self.assertFalse(any(c[0] == "direct_controller" for c in self.calls))
        self.assertFalse(self.ui._session_flags(self.registry.get(self.sid))["duty"])
        self.bundle.runtime.states[self.sid]["ready"] = True
        self.bundle.runtime.status_changed.emit(self.sid, self.bundle.runtime.metadata(self.sid))
        self.assertTrue(self.ui._session_flags(self.registry.get(self.sid))["duty"])
        self.assertIn("本店接待运行中", self.ui.auto_status_label.text())
        self.assertNotIn("全店接待运行中", self.ui.auto_status_label.text())
        self.assertIn("待回复覆盖范围待核验", self.ui.auto_status_label.text())

    def test_ai_change_manual_and_scope_pause_revoke_the_runtime_first(self):
        self.ready()
        self.ui._auto_reply_toggled(True)
        self.calls.clear()
        self.ui._ai_generation_toggled(False)
        self.assertEqual(self.calls[:2], [("runtime", self.sid, False), ("ai", self.sid, False)])
        self.ui._auto_reply_toggled(True)
        self.calls.clear()
        self.ui._pause_for_manual_edit()
        self.assertEqual(self.calls[:2], [("runtime", self.sid, False), ("manual", self.sid)])

    def test_loading_invalidates_identity_and_error_or_pause_uses_runtime(self):
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "synthetic-shop", "user_id": "synthetic-operator"})
        self.ready()
        self.ui._auto_reply_toggled(True)
        self.assertTrue(self.bundle.runtime.metadata(self.sid)["enabled"])
        identity_epoch = self.ui._identity_epochs.get(self.sid, 0)

        self.calls.clear()
        self.ui._page_state_changed(self.sid, "loading", "加载中")
        self.assertNotIn(self.sid, self.ui.account_states)
        self.assertGreater(self.ui._identity_epochs[self.sid], identity_epoch)
        self.assertTrue(self.bundle.runtime.metadata(self.sid)["enabled"])
        self.assertFalse(any(c[0] in {"runtime", "direct_controller"} for c in self.calls))

        self.ui._page_state_changed(self.sid, "error", "页面加载失败")
        self.assertFalse(self.bundle.runtime.metadata(self.sid)["enabled"])
        self.assertEqual([c for c in self.calls if c[0] == "runtime"], [("runtime", self.sid, False)])

        self.calls.clear()
        self.ui.pause_native_auto()
        self.assertIn(("runtime", self.sid, False), self.calls)
        self.assertFalse(any(c[0] == "direct_controller" for c in self.calls))

    def test_disposal_keeps_page_until_source_cleanup_then_disposes_in_order(self):
        browser = self.ui.browsers[self.sid]
        self.bundle.source.cleanup_done = False
        self.calls.clear()
        self.assertFalse(self.ui.dispose())
        self.assertEqual(self.calls[:3], [("runtime_dispose",), ("focus_dispose",), ("source_dispose",)])
        self.assertFalse(browser.disposed)
        self.assertNotIn(("controller_dispose",), self.calls)
        self.bundle.source.cleanup_done = True
        self.assertTrue(self.ui.dispose())
        self.assertTrue(browser.disposed)
        self.assertLess(self.calls.index(("source_dispose",)), self.calls.index(("controller_dispose",)))

    def test_unverified_submission_remains_visible_when_source_is_ready_and_store_paused(self):
        self.ready()
        self.bundle.runtime.states[self.sid] = {"enabled": False, "ready": False, "phase": "PAUSED"}
        self.bundle.controller.uncertain = True
        self.ui._restore_auto_controls()
        self.assertIn("待核验", self.ui.auto_status_label.text())
        self.assertIn("核对平台，避免重复发送", self.ui.auto_status_label.text())
        self.assertNotIn("再开启", self.ui.auto_status_label.text())
        self.assertFalse(self.ui.auto_reply_button.isEnabled())

    def test_controller_pause_signal_explains_current_store_status(self):
        state = {"enabled": False, "ready": False, "phase": "PAUSED", "reason": "CONTROLLER_PAUSED"}
        self.bundle.runtime.states[self.sid] = state
        for signal, expected in (
                ("ERROR", "控制器报告错误"), ("UNAVAILABLE", "控制器暂不可用"),
                ("PAUSED", "控制器已发出暂停信号"), ([], "具体原因待核验")):
            with self.subTest(signal=signal):
                state["controller_pause_signal"] = signal
                self.ui._restore_auto_controls()
                self.assertIn(expected, self.ui.auto_status_label.text())

    def test_focus_timeout_is_explained_even_when_stopped_source_is_unavailable(self):
        self.bundle.runtime.states[self.sid] = {"enabled": False, "ready": False,
            "phase": "PAUSED", "reason": "FOCUS_RECHECK_REJECTED"}
        self.bundle.focus.metadata = lambda _sid: {"last_failure": {
            "reason": "DEADLINE_EXPIRED", "phase": "READ", "capture_reason": None}}
        self.calls.clear()
        self.ui._restore_auto_controls()
        self.assertIn("会话复核超时", self.ui.auto_status_label.text())
        self.assertIn("本轮未生成或发送", self.ui.auto_status_label.text())
        self.assertNotIn("正在核对店铺登录", self.ui.auto_status_label.text())
        self.assertEqual(self.calls, [])

    def test_running_status_distinguishes_focus_generation_jve_review_and_confirmed_send(self):
        self.ready()
        state = {"enabled": True, "ready": True, "phase": "RUNNING", "focus_pending": True}
        self.bundle.runtime.states[self.sid] = state
        self.bundle.runtime.status_changed.emit(self.sid, state)
        self.assertIn("正在核对客户会话", self.ui.auto_status_label.text())
        state["focus_pending"] = False
        state["in_flight"] = True
        self.bundle.controller.status_changed.emit(self.sid, "GENERATING", "合成生成状态")
        self.assertIn("消息处理中", self.ui.auto_status_label.text())
        self.assertNotIn("AI 正在生成", self.ui.auto_status_label.text())
        state["in_flight"] = False
        self.bundle.controller.status_changed.emit(self.sid, "DRAFT_REVIEW", "JVE 门禁未通过，本轮未自动发送")
        self.assertIn("JVE 门禁未通过", self.ui.auto_status_label.text())
        self.assertNotIn("最近一次回复已获平台确认", self.ui.auto_status_label.text())
        self.bundle.controller.status_changed.emit(self.sid, "SENT", "平台已确认")
        self.assertIn("最近一次回复已获平台确认", self.ui.auto_status_label.text())
        self.bundle.controller.uncertain = True
        self.bundle.controller.status_changed.emit(self.sid, "SENT_UNVERIFIED", "等待回执")
        self.assertIn("待核验", self.ui.auto_status_label.text())
        self.assertNotIn("已获平台确认", self.ui.auto_status_label.text())

    def test_rearming_clears_prior_outcome_and_background_status_cannot_claim_active_reply(self):
        self.ready()
        self.bundle.runtime.states[self.sid] = {"enabled": True, "ready": True, "phase": "RUNNING"}
        self.bundle.controller.status_changed.emit(self.sid, "SENT", "已确认")
        self.assertIn("已获平台确认", self.ui.auto_status_label.text())
        self.bundle.controller.status_changed.emit(self.sid, "ARMED", "重新建立基线")
        self.assertNotIn("已获平台确认", self.ui.auto_status_label.text())
        self.bundle.controller.status_changed.emit("synthetic-other-shop", "GENERATING", "后台合成状态")
        self.assertNotIn("AI 正在生成", self.ui.auto_status_label.text())

    def test_focus_changed_is_not_presented_as_timeout_and_uncertain_send_stays_primary(self):
        self.ready()
        self.bundle.runtime.states[self.sid] = {"enabled": False, "ready": False,
            "phase": "PAUSED", "reason": "FOCUS_RECHECK_REJECTED"}
        self.bundle.focus.metadata = lambda _sid: {"last_failure": {"reason": "STAMP_CHANGED"}}
        self.ui._restore_auto_controls()
        self.assertIn("接待页面已变化", self.ui.auto_status_label.text())
        self.assertNotIn("超时", self.ui.auto_status_label.text())
        self.bundle.controller.uncertain = True
        self.ui._restore_auto_controls()
        self.assertIn("核对平台，避免重复发送", self.ui.auto_status_label.text())
        self.assertNotIn("接待页面已变化", self.ui.auto_status_label.text())


class ReceptionStoreFactoryTests(unittest.TestCase):
    def build(self, *, fail_runtime=False):
        import sys
        from ui.reception_store_factory import create_store_reception_bundle
        source, scheduler, controller, focus, runtime = (Mock() for _ in range(5))
        source_module = ModuleType("ui.reception_store_source")
        source_module.OwnedNativeStoreSource = Mock(return_value=source)
        source_module.PRODUCTION_REQUEST_TIMEOUT = 45.0
        source_module.PRODUCTION_INGRESS_LEASE_MS = 120000
        host = object()
        with patch.dict(sys.modules, {"ui.reception_store_source": source_module}), \
                patch("core.reception_store_dispatch.StoreDispatchScheduler", return_value=scheduler), \
                patch("ui.reception_store_production.StoreProductionNativeAutoReplyController", return_value=controller) as controller_type, \
                patch("ui.reception_store_focus.OwnedStoreFocusAdapter", return_value=focus), \
                patch("ui.reception_store_runtime.StoreReceptionRuntime", return_value=runtime,
                      side_effect=ValueError("construction_failed") if fail_runtime else None):
            if fail_runtime:
                with self.assertRaisesRegex(ValueError, "construction_failed"):
                    create_store_reception_bundle(host)
                return source, controller, focus
            bundle = create_store_reception_bundle(host)
            source_module.OwnedNativeStoreSource.assert_called_once_with(host, autostart=False,
                platforms=("douyin", "pinduoduo"), timeout=45.0, lease_ms=120000)
            source.bind_controller.assert_called_once_with(controller)
            controller_type.assert_called_once_with(host, scheduler=scheduler, scope_provider=source.current_scope,
                                                    recover_douyin_attempts=True)
            self.assertIs(bundle.controller, controller)
            self.assertIs(bundle.source, source)
            self.assertIs(bundle.focus, focus)
            self.assertIs(bundle.runtime, runtime)
            return source, controller, runtime

    def test_one_pipeline_is_built_without_arming_or_starting_a_subscription(self):
        source, controller, runtime = self.build()
        source.start.assert_not_called()
        source.start_preflight.assert_not_called()
        controller.set_enabled.assert_not_called()
        runtime.enable.assert_not_called()

    def test_partial_pipeline_failure_disposes_owned_components_without_fallback_sender(self):
        source, controller, focus = self.build(fail_runtime=True)
        for component in (source, controller, focus):
            component.dispose.assert_called_once_with()
        source.start.assert_not_called()
        controller.set_enabled.assert_not_called()


if __name__ == "__main__":
    unittest.main()
