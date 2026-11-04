"""Normal-login transport over existing fake owned pages; no WebEngine/IO."""
import ast
import copy
import inspect
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QUrl

from core.embedded_sessions import PLATFORMS
from core.reception_ingress import _scope_reason
from scripts import run_reception_readonly_diagnostics as framework
from tests.test_reception_cdp_controller import SID, WORKSPACE, FakeConfig, FakeFactory, FakeHost, FakePage, wire
from ui import reception_cdp_bootstrap as bootstrap
from ui import reception_cdp_ingress as parent
from ui.platform_browser import initial_reception_url


LOGIN = PLATFORMS["douyin"]["login_url"]
MERCHANT = "https://fxg.jinritemai.com/ffa/mshop/homepage/index"
OK = {"account_identity_verified": True, "binding_matches": True, "document_ready": True}


class NormalLoginTransportTests(unittest.TestCase):
    def setUp(self):
        self.fixtures, self.scheduled = [], []
        for p in (patch.object(parent, "account_check_script", return_value="SYNTHETIC_ACCOUNT_ONLY"),
                  patch.object(bootstrap.QTimer, "singleShot", side_effect=lambda _, cb: self.scheduled.append(cb))):
            p.start()
            self.addCleanup(p.stop)

    def fixture(self, *, enabled=True, verified=True):
        host, factory = FakeHost(), FakeFactory()
        host.page.address = "about:blank"
        host.page_states[SID] = ("loading", "")
        host.browser.current_route_kind = "other"
        host.registry.session.update(PLATFORMS["douyin"])
        if not verified:
            host.registry.session.update(identity_verified=False, shop_id="", user_id="")
        f = SimpleNamespace(host=host, factory=factory, now=100.0, navigate=Mock(), events=[], parsed=[])
        f.observer = bootstrap.PreloadedOwnedPageCdpObserver(host, SID, FakeConfig(), start_navigation=f.navigate,
            socket_factory=factory, clock=lambda: f.now, normal_login_transport=enabled)
        f.observer.observation.connect(f.events.append)
        f.observer.parsed_frame.connect(lambda *args: f.parsed.append(args))
        self.fixtures.append(f)
        return f

    def tearDown(self):
        for f in self.fixtures:
            f.observer.dispose()
            f.host.sender.assert_not_called()
            f.host.engine.assert_not_called()
            f.host.auto_controller.assert_not_called()
            self.assertNotIn("PRIVATE", json.dumps(f.observer.metadata()))
            self.assertTrue(all(x["method"] == "Network.enable" for sock in f.factory.sockets for x in sock.sent))

    def ack(self, sock):
        sock.textMessageReceived.emit(json.dumps({"id": sock.sent[-1]["id"], "result": {}}))

    def opened(self, f):
        f.observer.tick()
        sock = f.factory.sockets[-1]
        sock.connected.emit()
        self.ack(sock)
        self.scheduled.pop()()
        f.navigate.assert_called_once()
        return sock

    def move(self, f, url, *, signal=True, ready=False):
        f.host.page.address = url
        f.host.page_states[SID] = ("ready" if ready else "loading", "")
        f.host.browser.current_route_kind = "chat_url" if url == WORKSPACE else "login" if url == LOGIN else "merchant"
        if signal:
            f.host.browser.view.loadStarted.emit()

    def bound(self, f):
        sock = self.opened(f)
        self.move(f, WORKSPACE, ready=True)
        self.ack(sock)
        f.observer.tick()
        f.host.page.requests[-1][1](OK)
        self.assertTrue(f.observer._account_bound)
        return sock

    def test_opt_in_preserves_exact_socket_across_login_merchant_and_workspace(self):
        f = self.fixture()
        sock = self.opened(f)
        context = f.observer._context
        first = context["lease"]
        for url in (LOGIN, MERCHANT):
            self.move(f, url)
            self.ack(sock)
            f.observer.tick()
            sock.textMessageReceived.emit(wire())
            self.assertIs(f.observer._context, context)
            self.assertEqual(sock.closed, 0)
            self.assertEqual(f.host.page.requests, [])
            self.assertFalse(f.observer._business_ready())
            self.assertEqual(f.events + f.parsed, [])
            self.assertEqual(context["core"].metadata()["queued_frames"], 0)
            with self.assertRaisesRegex(ValueError, "owned_cdp_scope_owner_record_unverified"):
                f.observer.current_transport_scope()
        self.move(f, WORKSPACE, ready=True)
        self.ack(sock)
        f.observer.tick()
        f.host.page.requests[-1][1](OK)
        scope, lease, watermark = f.observer.current_transport_scope()
        self.assertFalse(_scope_reason(scope))
        self.assertIs(lease, context["lease"])
        self.assertNotEqual(first.document_epoch, lease.document_epoch)
        self.assertEqual((scope.document_epoch, scope.connection_epoch), (lease.document_epoch, lease.connection_epoch))
        self.assertEqual(watermark, context["core"].delivery_watermark[1])
        sock.textMessageReceived.emit(wire())
        f.host.page.requests[-1][1](OK)
        self.assertEqual((len(f.events), len(f.parsed)), (1, 1))
        self.assertEqual(len(f.factory.sockets), 1)
        f.navigate.assert_called_once()

    def test_legacy_mode_still_rejects_login_and_unverified_session(self):
        f = self.fixture(enabled=False)
        sock = self.opened(f)
        self.move(f, LOGIN)
        self.assertIsNone(f.observer._context)
        self.assertGreater(sock.closed, 0)
        unverified = self.fixture(enabled=False, verified=False)
        unverified.observer.tick()
        self.assertEqual(unverified.factory.sockets, [])

    def test_new_unverified_shop_gets_only_login_transport_then_binding_retires_it(self):
        f = self.fixture(verified=False)
        sock = self.opened(f)
        self.move(f, LOGIN)
        self.ack(sock)
        self.move(f, WORKSPACE, ready=True)
        self.ack(sock)
        f.observer.tick()
        sock.textMessageReceived.emit(wire())
        self.assertEqual(f.host.page.requests, [])
        with self.assertRaises(ValueError):
            f.observer.current_transport_scope()
        f.host.registry.session.update(identity_verified=True, shop_id="PRIVATE_SHOP", user_id="PRIVATE_OPERATOR")
        f.host._identity_epochs[SID] += 1
        f.observer.tick()
        self.assertIsNone(f.observer._context)
        self.assertGreater(sock.closed, 0)
        f.now += 4
        f.observer.tick()
        replacement = f.factory.sockets[-1]
        replacement.connected.emit()
        self.ack(replacement)
        self.assertEqual(f.navigate.call_count, 1)  # New binding never repeats initial navigation.
        f.observer.tick()
        f.host.page.requests[-1][1](OK)
        self.assertTrue(f.observer.current_transport_scope()[0].identity_verified)
        self.assertEqual(f.events + f.parsed, [])

    def test_true_forged_account_callback_on_login_cannot_prove_business(self):
        f = self.fixture()
        sock = self.opened(f)
        self.move(f, LOGIN, ready=True)
        self.ack(sock)
        context = f.observer._context
        token = object()
        f.observer._pending = (token, f.observer._owned(), f.now, context, ())
        f.observer._account_received(token, OK)
        self.assertIsNone(f.observer._pending)
        self.assertFalse(f.observer._account_bound)
        self.assertIsNone(f.observer._renderer_stamp)
        self.assertFalse(f.observer._business_ready())
        self.assertEqual(sock.closed, 0)
        self.assertEqual(f.events + f.parsed, [])

    def test_url_change_without_load_started_revokes_old_callback_before_login_frame(self):
        f = self.fixture()
        sock = self.bound(f)
        sock.textMessageReceived.emit(wire())
        callback = f.host.page.requests[-1][1]
        before = f.observer._context["lease"]
        self.move(f, LOGIN, signal=False, ready=True)
        callback(OK)
        self.assertIsNone(f.observer._pending)
        self.assertFalse(f.observer._account_bound)
        self.assertNotEqual(f.observer._context["lease"], before)
        self.ack(sock)
        count = len(f.host.page.requests)
        sock.textMessageReceived.emit(wire())
        f.observer.tick()
        self.assertEqual(len(f.host.page.requests), count)
        self.assertEqual(sock.closed, 0)
        self.assertEqual(f.events + f.parsed, [])

    def test_unknown_routes_profiles_and_host_epochs_retire_the_old_scope(self):
        for mode in ("unknown", "http", "userinfo", "port", "profile", "epoch", "session"):
            with self.subTest(mode=mode):
                f = self.fixture()
                sock = self.bound(f)
                if mode == "unknown":
                    f.host.page.address = "https://fxg.jinritemai.com/unverified/path"
                elif mode == "http":
                    f.host.page.address = LOGIN.replace("https:", "http:")
                elif mode == "userinfo":
                    f.host.page.address = LOGIN.replace("https://", "https://user:pass@")
                elif mode == "port":
                    f.host.page.address = LOGIN.replace(".com/", ".com:8443/")
                elif mode == "profile":
                    f.host.browser.profile = object()
                elif mode == "epoch":
                    f.host._identity_epochs[SID] += 1
                else:
                    f.host.registry.session["session_id"] = "different"
                f.observer.tick()
                self.assertIsNone(f.observer._context)
                self.assertGreater(sock.closed, 0)
                self.assertEqual(f.events + f.parsed, [])

    def test_popup_promotion_retires_original_page_and_old_socket_cannot_mutate_successor(self):
        f = self.fixture()
        sock = self.bound(f)
        old = f.observer._context
        replacement = FakePage(f.host.browser.profile)
        replacement.target_id = "PRIVATE_NEW_PAGE"
        f.host.browser.view.current_page = replacement
        f.observer.tick()
        self.assertIsNone(f.observer._context)
        f.now += 4
        f.observer.tick()
        new_context = f.observer._context
        new_socket = f.factory.sockets[-1]
        new_socket.connected.emit()
        self.ack(new_socket)
        self.assertIsNot(new_context, old)
        new_lease = new_context["lease"]
        sock.textMessageReceived.emit(wire())
        self.assertIs(f.observer._context, new_context)
        self.assertIs(new_context["lease"], new_lease)
        self.assertEqual(f.events + f.parsed, [])

    def test_reentrant_load_cannot_emit_old_parsed_frame_or_remaining_batch(self):
        f = self.fixture()
        sock = self.bound(f)
        f.observer.tick()
        prior = f.host.page.requests[-1][1]
        sock.textMessageReceived.emit(wire("PRIVATE_FIRST"))
        sock.textMessageReceived.emit(wire("PRIVATE_SECOND"))
        prior(OK)
        f.observer.observation.connect(lambda _: self.move(f, LOGIN))
        f.host.page.requests[-1][1](OK)
        self.assertEqual(len(f.events), 1)
        self.assertEqual(f.parsed, [])
        self.assertFalse(f.observer._account_bound)
        with self.assertRaises(ValueError):
            f.observer.current_transport_scope()

    def test_scope_requires_ack_and_canonical_account_and_strict_boolean_option(self):
        for flag in (1, "true", None):
            with self.assertRaisesRegex(ValueError, "normal_login_transport_must_be_bool"):
                self.fixture(enabled=flag)
        f = self.fixture()
        sock = self.opened(f)
        with self.assertRaises(ValueError):
            f.observer.current_transport_scope()
        self.move(f, WORKSPACE, ready=True)
        self.ack(sock)
        f.observer.tick()
        f.host.page.requests[-1][1](OK)
        self.assertTrue(f.observer.current_transport_scope()[0].identity_verified)
        f.observer._context["core"].disable_network()
        with self.assertRaises(ValueError):
            f.observer.current_transport_scope()

    def test_host_ready_cannot_substitute_for_strict_renderer_document_proof(self):
        for value in (False, None, 1, "true"):
            with self.subTest(document_ready=value):
                f = self.fixture()
                sock = self.opened(f)
                self.move(f, WORKSPACE, ready=True)
                self.ack(sock)
                f.observer.tick()
                raw = dict(OK)
                if value is None:
                    raw.pop("document_ready")
                else:
                    raw["document_ready"] = value
                f.host.page.requests[-1][1](raw)
                self.assertFalse(f.observer._account_bound)
                self.assertFalse(f.observer._business_ready())
                with self.assertRaises(ValueError):
                    f.observer.current_transport_scope()
                sock.textMessageReceived.emit(wire())
                self.assertEqual(f.events + f.parsed, [])
                f.observer.tick()
                f.host.page.requests[-1][1](OK)
                self.assertTrue(f.observer.current_transport_scope()[0].identity_verified)

    def test_initial_slow_account_wait_retries_on_one_socket_then_binds_at_45_without_initial_frames(self):
        f = self.fixture()
        sock = self.opened(f)
        self.move(f, WORKSPACE, ready=True)
        self.ack(sock)
        f.observer.tick()
        first = f.host.page.requests[-1][1]
        lease = f.observer._context["lease"]
        f.now = 106
        f.observer.tick()
        self.assertIsNotNone(f.observer._pending)
        self.assertEqual(sock.closed, 0)
        sock.textMessageReceived.emit(wire("PRIVATE_INITIAL_WAIT"))
        self.assertEqual(f.events + f.parsed, [])
        self.assertEqual(f.observer._context["core"].metadata()["queued_frames"], 0)
        f.now = 131
        f.observer.tick()
        self.assertIsNone(f.observer._pending)
        self.assertIs(f.observer._context["lease"], lease)
        self.assertEqual(sock.closed, 0)
        f.now = 132
        f.observer.tick()
        second = f.host.page.requests[-1][1]
        first(OK)
        self.assertFalse(f.observer._account_bound)
        f.now = 145
        second(OK)
        self.assertTrue(f.observer._account_bound)
        self.assertEqual(f.observer.timeout, 5)
        self.assertEqual(len(f.factory.sockets), 1)
        self.assertEqual(f.events + f.parsed, [])
        self.assertGreater(f.observer.current_transport_scope()[2], 0)  # HWM includes discarded initial frames.
        f.now = 146
        f.observer.tick()
        f.now = 151
        f.observer.tick()
        self.assertIsNone(f.observer._context)
        self.assertGreater(sock.closed, 0)
        self.assertEqual(f.observer.metadata()["reason"], "ACCOUNT_CHECK_TIMEOUT")

    def test_initial_wait_cannot_extend_old_document_host_epoch_or_network_command(self):
        for mode in ("document", "host_epoch", "command", "mismatch"):
            with self.subTest(mode=mode):
                f = self.fixture()
                sock = self.opened(f)
                self.move(f, WORKSPACE, ready=True)
                if mode != "command":
                    self.ack(sock)
                f.observer.tick()
                callback = f.host.page.requests[-1][1] if mode != "command" else None
                if mode == "command":
                    self.assertEqual(f.host.page.requests, [])
                f.now = 112
                if mode == "document":
                    f.host.browser.view.loadStarted.emit()
                    callback(OK)
                    self.assertFalse(f.observer._account_bound)
                    self.assertIsNone(f.observer._renderer_stamp)
                elif mode == "host_epoch":
                    f.host._identity_epochs[SID] += 1
                    callback(OK)
                    self.assertIsNone(f.observer._context)
                elif mode == "command":
                    f.observer.tick()
                    self.assertIsNone(f.observer._context)
                    self.assertEqual(f.observer.metadata()["reason"], "COMMAND_TIMEOUT")
                else:
                    callback({**OK, "binding_matches": False})
                    self.assertIsNone(f.observer._context)
                    self.assertEqual(f.observer.metadata()["reason"], "ACCOUNT_UNVERIFIED")
                self.assertEqual(f.events + f.parsed, [])

    def test_host_ready_still_requires_document_true_on_every_post_bound_batch(self):
        f = self.fixture()
        sock = self.bound(f)
        sock.textMessageReceived.emit(wire())
        f.host.page.requests[-1][1]({**OK, "document_ready": False})
        self.assertFalse(f.observer._account_bound)
        self.assertIsNone(f.observer._context)
        self.assertEqual(f.events + f.parsed, [])


class NormalInitialRouteTests(unittest.TestCase):
    @staticmethod
    def browser_class(normal, deferred):
        tree = ast.parse(Path(framework.__file__).read_text("utf-8"))
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        cls = next(n for n in main.body if isinstance(n, ast.ClassDef) and n.name == "ReadOnlyBrowser")

        class Base:
            def __init__(self, session, parent=None):
                self._initial_url = initial_reception_url(session)
                self.loaded = []
                self.view = SimpleNamespace(url=lambda: QUrl(self.loaded[-1]) if self.loaded else QUrl(),
                    load=lambda url: self.loaded.append(url.toString()))
            def open(self):
                if self.view.url().isEmpty():
                    self.view.load(QUrl(self._initial_url))

        env = {"PlatformBrowser": Base, "normal_initial_login": normal, "defer_initial_load": deferred,
               "diagnostics": SimpleNamespace(bind_renderer=Mock()), "QUrl": QUrl}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[copy.deepcopy(cls)], type_ignores=[])), "<actual-browser-init>", "exec"), env)
        return env["ReadOnlyBrowser"]

    def test_actual_browser_class_preserves_normal_login_only_by_explicit_option(self):
        session = {"platform": "douyin", **PLATFORMS["douyin"]}
        for normal in (False, True):
            for deferred in (False, True):
                with self.subTest(normal=normal, deferred=deferred):
                    b = self.browser_class(normal, deferred)(session)
                    target = session["login_url"] if normal else session["entry_url"]
                    b.open()
                    if deferred:
                        self.assertEqual(b.loaded, ["about:blank"])
                        b.release_initial_open()
                        b.release_initial_open()
                        self.assertEqual(b.loaded, ["about:blank", target])
                    else:
                        self.assertEqual(b.loaded, [target])

    def test_default_and_invalid_normal_option_are_checked_before_qt_profile_use(self):
        self.assertIs(inspect.signature(framework.main).parameters["normal_initial_login"].default, False)
        for value in (1, None, "true"):
            with self.assertRaisesRegex(ValueError, "normal_initial_login_must_be_bool"):
                framework.main([], normal_initial_login=value)


if __name__ == "__main__":
    unittest.main()
