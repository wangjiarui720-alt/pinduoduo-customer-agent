import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.embedded_sessions import EmbeddedSessionRegistry
from scripts.run_native_reception import (SessionReuseVerifier, StatusReporter, build_parser, choose_session,
                                          configure_environment, main, safe_snapshot, verification_result_path)


class NativeReceptionLauncherTests(unittest.TestCase):
    def test_cli_accepts_only_supported_platform_and_diagnostics_switch(self):
        args = build_parser().parse_args(["--platform", "douyin", "--diagnostics"])
        self.assertEqual(args.platform, "douyin")
        self.assertTrue(args.diagnostics)
        self.assertIsNone(build_parser().parse_args([]).platform)
        self.assertTrue(build_parser().parse_args(["--verify-session-reuse"]).verify_session_reuse)
        self.assertEqual(build_parser().parse_args(["--session-id", "12345678-1234-4234-8234-123456789abc"]).session_id,
                         "12345678123442348234123456789abc")
        args = build_parser().parse_args(["--verify-session-reuse", "--verify-secondary-platform", "pinduoduo"])
        self.assertEqual(args.verify_secondary_platform, "pinduoduo")

    def test_secondary_platform_requires_verification_before_any_ui_start(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            main(["--verify-secondary-platform", "pinduoduo"])
        self.assertEqual(raised.exception.code, 2)

    def test_cross_platform_result_does_not_overwrite_same_platform_evidence(self):
        self.assertEqual(verification_result_path("douyin", "pinduoduo").name, "live-cross-platform-reuse.json")
        self.assertEqual(verification_result_path("pinduoduo").name, "live-session-reuse.json")
        self.assertEqual(verification_result_path("pinduoduo", "pinduoduo").name, "live-session-reuse.json")

    def test_windows_chromium_flags_keep_existing_options_and_disable_gpu(self):
        environ = {"QTWEBENGINE_CHROMIUM_FLAGS": "--some-existing-option", "QT_LOGGING_RULES": "existing=false"}
        configure_environment(environ, windows=True)
        configure_environment(environ, windows=True)
        self.assertEqual(environ["QTWEBENGINE_CHROMIUM_FLAGS"].count("--disable-gpu"), 1)
        self.assertIn("--some-existing-option", environ["QTWEBENGINE_CHROMIUM_FLAGS"])
        self.assertIn("js=false", environ["QT_LOGGING_RULES"])
        self.assertNotIn("remote-debugging", environ["QTWEBENGINE_CHROMIUM_FLAGS"])
        self.assertNotIn("--no-sandbox", environ["QTWEBENGINE_CHROMIUM_FLAGS"])

    def test_selection_reuses_requested_platform_or_creates_one(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = EmbeddedSessionRegistry(Path(folder) / "sessions.json")
            default = choose_session(registry)
            self.assertEqual(default["platform"], "pinduoduo")
            self.assertEqual(choose_session(registry)["session_id"], default["session_id"])
            douyin = choose_session(registry, "douyin")
            self.assertEqual(douyin["platform"], "douyin")
            self.assertEqual(choose_session(registry, "douyin")["session_id"], douyin["session_id"])
            self.assertEqual(len(registry.list_sessions()), 2)

    def test_exact_session_selection_ignores_recency_and_never_creates_on_missing_or_mismatch(self):
        registry = Mock()
        session = {"session_id": "a" * 32, "platform": "pinduoduo"}
        registry.get.return_value = session
        self.assertIs(choose_session(registry, "pinduoduo", session_id="a" * 32), session)
        registry.list_sessions.assert_not_called()
        with self.assertRaises(ValueError):
            choose_session(registry, "douyin", session_id="a" * 32)
        registry.get.return_value = None
        with self.assertRaises(ValueError):
            choose_session(registry, "pinduoduo", session_id="b" * 32)
        registry.create.assert_not_called()

    @staticmethod
    def fake_ui():
        session = {"platform": "pinduoduo", "entry_url": "https://mms.pinduoduo.com/chat-merchant/index.html",
                   "login_url": "https://mms.pinduoduo.com/login/", "shop_id": "private-shop-id",
                   "display_name": "private-shop-name"}
        browser = SimpleNamespace(session=session, view=SimpleNamespace(url=lambda: SimpleNamespace(
            toString=lambda: "https://mms.pinduoduo.com/chat-merchant/index.html?token=secret#private")))
        return SimpleNamespace(current_session_id="private-session-id", browsers={"private-session-id": browser},
                               page_states={"private-session-id": ("ready", "private-customer-message")})

    def test_diagnostics_do_not_leak_url_identity_title_or_customer_text(self):
        ui = self.fake_ui()
        snapshot = safe_snapshot(ui)
        self.assertEqual(snapshot["route"], "chat_url")
        self.assertEqual(snapshot["authentication"], "unverified")
        self.assertEqual(snapshot["chat_ready"], "unverified")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "status.json"
            output = io.StringIO()
            reporter = StatusReporter(ui, path, output)
            reporter.poll()
            reporter.poll()
            self.assertEqual(len(output.getvalue().splitlines()), 1)
            text = path.read_text(encoding="utf-8") + output.getvalue()
            for value in ("private", "secret", "https://", "token", "customer-message"):
                self.assertNotIn(value, text)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["route"], "chat_url")
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_deleted_browser_and_unknown_load_state_do_not_expose_raw_values(self):
        ui = self.fake_ui()
        ui.browsers[ui.current_session_id].view.url = Mock(side_effect=RuntimeError("private-url"))
        ui.page_states[ui.current_session_id] = ("private-load-state", "private-customer")
        result = safe_snapshot(ui)
        self.assertEqual(result["page_state"], "unknown")
        self.assertEqual(result["route"], "other")

    def test_diagnostics_write_failure_is_sanitized(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "status.json"
            reporter = StatusReporter(self.fake_ui(), path, output)
            with patch("scripts.run_native_reception.os.replace", side_effect=OSError("private-token")):
                reporter.poll()
            self.assertIn("diagnostics_unavailable", output.getvalue())
            self.assertNotIn("private-token", output.getvalue())
            self.assertEqual(list(path.parent.glob("*.tmp")), [])


class NativeReceptionHostLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(["native-reception-lock-test"])

    def test_default_hosts_share_lock_and_release_only_after_disposal(self):
        from ui.native_reception import NativeReceptionUI
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sessions.json"
            registry = EmbeddedSessionRegistry(path)
            session = registry.create("pinduoduo")
            catalog = Mock()
            catalog.load.return_value = {}
            with patch("ui.native_reception.EMBEDDED_SESSION_PATH", path), \
                 patch("ui.native_reception.EmbeddedSessionRegistry", return_value=registry), \
                 patch("ui.native_reception.PlatformCatalog", return_value=catalog):
                first = NativeReceptionUI(import_legacy=False)
                blocked_factory = Mock()
                second = NativeReceptionUI(browser_factory=blocked_factory, import_legacy=False)
                try:
                    self.assertFalse(first._host_lock_failed)
                    self.assertTrue(second._host_lock_failed)
                    status_path = path.with_name("reception_fleet_status.json")
                    self.assertEqual(first.status_reporter.path, status_path)
                    self.assertIsNone(second.status_reporter)
                    self.assertEqual(json.loads(status_path.read_text("utf-8"))["host_state"], "running")
                    second.open_session(session["session_id"])
                    blocked_factory.assert_not_called()
                    self.assertIn("另一个窗口", second.status.text())
                    first.dispose()
                    third = NativeReceptionUI(import_legacy=False)
                    try:
                        self.assertFalse(third._host_lock_failed)
                        self.assertEqual(third.status_reporter.path, status_path)
                    finally:
                        third.close()
                        third.deleteLater()
                    self.assertEqual(json.loads(status_path.read_text("utf-8"))["host_state"], "stopped")
                finally:
                    first.close()
                    second.close()
                    first.deleteLater()
                    second.deleteLater()
                    self.app.processEvents()


class SessionReuseVerifierTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "result.json"
        self.now = 0.0
        self.calls = []
        self.outputs = io.StringIO()

        class Signal:
            def __init__(self):
                self.slots = []

            def connect(self, slot):
                self.slots.append(slot)

            def emit(self):
                for slot in self.slots:
                    slot()

        def browser(label, url):
            page = object()
            return SimpleNamespace(
                session={"platform": "pinduoduo", "entry_url": "https://mms.pinduoduo.com/chat-merchant/index.html",
                         "login_url": "https://mms.pinduoduo.com/login/", "display_name": "private-shop-name"},
                view=SimpleNamespace(page=lambda: page, url=lambda: SimpleNamespace(toString=lambda: url), loadStarted=Signal()),
                profile=SimpleNamespace(persistentStoragePath=lambda: str(Path(self.folder.name) / label)))

        self.a = browser("a", "https://mms.pinduoduo.com/chat-merchant/index.html?token=secret")
        self.b = browser("b", "https://mms.pinduoduo.com/login/?token=secret")
        self.registry = Mock()
        self.registry.list_sessions.return_value = [{"session_id": "a"}, {"session_id": "b"}]
        self.ui = SimpleNamespace(current_session_id="a", browsers={"a": self.a},
            page_states={"a": ("ready", "private-customer-message")}, registry=self.registry,
            pages=SimpleNamespace(currentChanged=Signal()))

        def open_session(session_id):
            self.calls.append(session_id)
            self.ui.current_session_id = session_id
            if session_id == "b":
                self.ui.browsers["b"] = self.b
                self.ui.page_states.setdefault("b", ("loading", "private-customer-message"))
            self.ui.pages.currentChanged.emit()

        self.ui.open_session = open_session
        self.verifier = SessionReuseVerifier(self.ui, "a", self.path, clock=lambda: self.now, output=self.outputs)

    def switch_to_secondary(self):
        self.verifier.poll()
        self.now = 1.99
        self.verifier.poll()
        self.assertEqual(self.calls, [])
        self.now = 2.01
        self.verifier.poll()
        self.assertEqual(self.calls, ["b"])

    def test_ready_chat_switches_existing_secondary_and_returns_same_objects(self):
        self.switch_to_secondary()
        self.ui.page_states["b"] = ("ready", "private-customer-message")
        self.verifier.poll()
        result = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.calls, ["b", "a"])
        self.assertEqual(result["status"], "passed")
        self.assertTrue(all(result["checks"].values()))
        self.assertEqual(result["secondary_route"], "login")
        self.assertEqual(result["authentication"], "unverified")
        self.registry.create.assert_not_called()
        for private in ("private", "token", "secret", "https://"):
            self.assertNotIn(private, self.path.read_text(encoding="utf-8") + self.outputs.getvalue())

    def test_login_page_waits_boundedly_and_never_navigates_or_authenticates(self):
        self.a.view.url = lambda: SimpleNamespace(toString=lambda: "https://mms.pinduoduo.com/login/")
        self.verifier.poll()
        self.now = 89
        self.verifier.poll()
        self.assertFalse(self.verifier.done)
        self.now = 90
        self.verifier.poll()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.verifier.result["status"], "skipped")
        self.assertEqual(self.verifier.result["reason"], "primary_chat_route_not_ready_within_limit")

    def test_no_existing_secondary_is_explicit_skip_and_does_not_create(self):
        self.registry.list_sessions.return_value = [{"session_id": "a"}]
        self.verifier.poll()
        self.now = 2.1
        self.verifier.poll()
        self.assertEqual(self.verifier.result["reason"], "no_existing_same_platform_secondary_session")
        self.assertEqual(self.calls, [])
        self.registry.create.assert_not_called()

    def test_secondary_timeout_restores_primary_and_records_failure(self):
        self.switch_to_secondary()
        self.now += 10
        self.verifier.poll()
        self.assertEqual(self.calls, ["b", "a"])
        self.assertEqual(self.verifier.result["status"], "failed")
        self.assertEqual(self.verifier.result["secondary_load"], "timeout")
        self.assertTrue(self.verifier.result["checks"]["returned_to_primary"])

    def test_secondary_load_error_never_passes(self):
        self.switch_to_secondary()
        self.ui.page_states["b"] = ("error", "private-error")
        self.verifier.poll()
        self.assertEqual(self.verifier.result["status"], "failed")
        self.assertEqual(self.verifier.result["secondary_load"], "error")
        self.assertEqual(self.ui.current_session_id, "a")

    def test_secondary_ready_after_deadline_cannot_override_timeout(self):
        self.switch_to_secondary()
        self.now += 11
        self.ui.page_states["b"] = ("ready", "")
        self.verifier.poll()
        self.assertEqual(self.verifier.result["status"], "failed")
        self.assertEqual(self.verifier.result["secondary_load"], "timeout")
        self.assertEqual(self.ui.current_session_id, "a")

    def test_user_switch_away_and_back_between_polls_invalidates_check(self):
        self.switch_to_secondary()
        self.ui.open_session("a")
        self.ui.open_session("b")
        self.ui.page_states["b"] = ("ready", "")
        self.verifier.poll()
        self.assertEqual(self.verifier.result["status"], "skipped")
        self.assertEqual(self.verifier.result["reason"], "operator_selection_changed")
        self.assertEqual(self.ui.current_session_id, "a")

    def test_secondary_open_failure_never_passes(self):
        self.switch_to_secondary()
        del self.ui.browsers["b"]
        self.verifier.poll()
        self.assertEqual(self.verifier.result["status"], "failed")
        self.assertEqual(self.verifier.result["secondary_load"], "not_opened")
        self.assertEqual(self.ui.current_session_id, "a")

    def test_primary_reload_is_failure_even_when_url_and_objects_unchanged(self):
        self.switch_to_secondary()
        self.a.view.loadStarted.emit()
        self.ui.page_states["b"] = ("ready", "")
        self.verifier.poll()
        self.assertEqual(self.verifier.result["status"], "failed")
        self.assertFalse(self.verifier.result["checks"]["primary_no_reload"])
        self.assertEqual(self.ui.current_session_id, "a")

    def test_switch_exception_restores_primary_and_emits_only_safe_reason(self):
        def fail_secondary(session_id):
            self.calls.append(session_id)
            self.ui.current_session_id = session_id
            if session_id == "b":
                raise RuntimeError("private-token-secret")

        self.ui.open_session = fail_secondary
        self.verifier.poll()
        self.now = 2.1
        self.verifier.poll()
        self.assertEqual(self.calls, ["b", "a"])
        self.assertEqual(self.verifier.result["status"], "failed")
        self.assertNotIn("private-token", self.outputs.getvalue())

    def test_cancel_restores_primary_without_exiting_application(self):
        self.switch_to_secondary()
        self.verifier.cancel()
        self.assertEqual(self.calls, ["b", "a"])
        self.assertEqual(self.verifier.result["reason"], "verification_interrupted")
        self.assertEqual(self.ui.current_session_id, "a")

    def test_verification_selection_never_creates_new_primary_session(self):
        self.registry.list_sessions.return_value = []
        self.assertIsNone(choose_session(self.registry, "douyin", create_if_missing=False))
        self.registry.create.assert_not_called()

    def use_douyin_primary_and_pdd_secondary(self):
        self.a.session.update(platform="douyin", entry_url="https://im.jinritemai.com/pc_seller_v2/main/workspace",
                              login_url="https://fxg.jinritemai.com/login/common")
        self.a.view.url = lambda: SimpleNamespace(toString=lambda: "https://im.jinritemai.com/pc_seller_v2/main/workspace?token=secret")
        self.registry.list_sessions.return_value = [{"session_id": "b", "platform": "pinduoduo"}]
        self.verifier = SessionReuseVerifier(self.ui, "a", self.path, secondary_platform="pinduoduo",
                                           clock=lambda: self.now, output=self.outputs)

    def test_cross_platform_selects_only_existing_requested_platform_and_restores_douyin(self):
        self.use_douyin_primary_and_pdd_secondary()
        self.switch_to_secondary()
        self.registry.list_sessions.assert_called_with(platform="pinduoduo")
        self.ui.page_states["b"] = ("ready", "private-message")
        self.verifier.poll()
        result = self.verifier.result
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["primary_platform"], "douyin")
        self.assertEqual(result["secondary_platform"], "pinduoduo")
        self.assertTrue(result["cross_platform"])
        self.assertTrue(all(result["checks"].values()))
        self.assertEqual(self.calls, ["b", "a"])
        self.registry.create.assert_not_called()
        for private in ("private", "token", "secret", "https://"):
            self.assertNotIn(private, self.path.read_text(encoding="utf-8") + self.outputs.getvalue())

    def test_absent_requested_platform_skips_without_creating_a_shop(self):
        self.use_douyin_primary_and_pdd_secondary()
        self.registry.list_sessions.return_value = []
        self.verifier.poll()
        self.now = 2.1
        self.verifier.poll()
        self.assertEqual(self.verifier.result["status"], "skipped")
        self.assertEqual(self.verifier.result["reason"], "no_existing_requested_platform_secondary_session")
        self.assertEqual(self.calls, [])
        self.registry.create.assert_not_called()

    def test_wrong_secondary_platform_never_passes(self):
        self.use_douyin_primary_and_pdd_secondary()
        self.switch_to_secondary()
        self.b.session["platform"] = "douyin"
        self.ui.page_states["b"] = ("ready", "")
        self.verifier.poll()
        self.assertEqual(self.verifier.result["status"], "failed")
        self.assertFalse(self.verifier.result["checks"]["secondary_platform_matches"])
        self.assertEqual(self.ui.current_session_id, "a")


if __name__ == "__main__":
    unittest.main()
