"""Opt-in idle load reduction with real observer/core and fake pages/sockets."""
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication

from tests.test_reception_cdp_controller import SID, FakeConfig, FakeFactory, FakeHost, wire
from ui import reception_cdp_bootstrap as bootstrap
from ui import reception_cdp_ingress as parent

OK = {"account_identity_verified": True, "binding_matches": True, "document_ready": True}


class IdleAccountPollingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["idle-account-fixtures"])

    def setUp(self):
        self.fixtures, self.scheduled = [], []
        for option in (patch.object(parent, "account_check_script", return_value="SYNTHETIC_ACCOUNT_ONLY"),
                       patch.object(bootstrap.QTimer, "singleShot", side_effect=lambda _, callback: self.scheduled.append(callback))):
            option.start()
            self.addCleanup(option.stop)

    def tearDown(self):
        for f in self.fixtures:
            f.observer.dispose()
            self.assertEqual(f.host.sender.mock_calls + f.host.engine.mock_calls + f.host.auto_controller.mock_calls, [])
            self.assertNotIn("PRIVATE", json.dumps(f.observer.metadata()))

    def fixture(self, interval=5.0):
        f = SimpleNamespace(host=FakeHost(), factory=FakeFactory(), now=100., events=[], navigate=Mock())
        f.observer = bootstrap.PreloadedOwnedPageCdpObserver(f.host, SID, FakeConfig(),
            start_navigation=f.navigate, normal_login_transport=True, idle_account_interval=interval,
            socket_factory=f.factory, clock=lambda: f.now)
        f.observer.parsed_frame.connect(lambda *values: f.events.append(values))
        self.fixtures.append(f)
        f.observer.tick()
        f.socket = f.factory.sockets[-1]
        f.socket.connected.emit()
        self.ack(f)
        f.observer.tick()
        self.respond(f)
        self.assertTrue(f.observer._account_bound)
        return f

    def ack(self, f):
        f.socket.textMessageReceived.emit(json.dumps({"id": f.socket.sent[-1]["id"], "result": {}}))

    def respond(self, f, result=OK):
        f.host.page.requests[-1][1](dict(result))

    def test_idle_interval_counts_from_success_and_default_zero_keeps_prior_polling(self):
        f = self.fixture()
        count = len(f.host.page.requests)
        for now in (100.1, 100.5, 101., 104.999):
            f.now = now
            f.observer.tick()
        self.assertEqual(len(f.host.page.requests), count)
        self.assertEqual(f.observer.metadata()["idle_account_checks_skipped"], 4)
        f.now = 105.
        f.observer.tick()
        self.assertEqual(len(f.host.page.requests), count + 1)
        f.now = 105.5
        self.respond(f)
        f.now = 110.4
        f.observer.tick()
        self.assertEqual(len(f.host.page.requests), count + 1)
        f.now = 110.5
        f.observer.tick()
        self.assertEqual(len(f.host.page.requests), count + 2)
        original = self.fixture(interval=0)
        before = len(original.host.page.requests)
        original.observer.tick()
        self.assertEqual(len(original.host.page.requests), before + 1)
        self.respond(original)
        original.observer.tick()
        self.assertEqual(len(original.host.page.requests), before + 2)

    def test_new_frame_bypasses_idle_interval_and_waits_for_its_own_fresh_proof(self):
        f = self.fixture()
        before = len(f.host.page.requests)
        f.now += .1
        f.socket.textMessageReceived.emit(wire())
        self.assertEqual(len(f.host.page.requests), before + 1)
        self.assertEqual(len(f.observer._pending[4]), 1)
        self.assertEqual(f.events, [])
        self.respond(f)
        self.assertEqual(len(f.events), 1)
        f.now += .1
        f.socket.textMessageReceived.emit(wire("PRIVATE_SERVER_SECOND"))
        self.assertEqual(len(f.host.page.requests), before + 2)
        self.assertEqual(len(f.events), 1)
        self.respond(f)
        self.assertEqual(len(f.events), 2)

    def test_frame_during_empty_idle_request_and_followup_cannot_use_earlier_proof(self):
        f = self.fixture()
        f.now += 5
        f.observer.tick()
        idle = f.observer._pending
        self.assertEqual(idle[4], ())
        f.socket.textMessageReceived.emit(wire("PRIVATE_FIRST"))
        count = len(f.host.page.requests)
        self.assertIs(f.observer._pending, idle)
        self.respond(f)
        first = f.observer._pending
        self.assertIsNot(first, idle)
        self.assertEqual(len(f.host.page.requests), count + 1)
        self.assertEqual(len(first[4]), 1)
        self.assertEqual(f.events, [])
        f.socket.textMessageReceived.emit(wire("PRIVATE_SECOND"))
        first_callback = f.host.page.requests[-1][1]
        first_callback(OK)
        self.assertEqual(len(f.events), 1)
        self.assertEqual(len(f.host.page.requests), count + 2)
        self.assertEqual(len(f.observer._pending[4]), 1)
        self.respond(f)
        self.assertEqual(len(f.events), 2)

    def test_existing_five_second_bound_timeout_and_late_callback_still_retire(self):
        f = self.fixture(interval=15)
        f.socket.textMessageReceived.emit(wire())
        callback = f.host.page.requests[-1][1]
        self.assertEqual(f.observer._account_request_timeout(f.observer._pending), 5.)
        f.now += 5
        f.observer.tick()
        self.assertIsNone(f.observer._context)
        self.assertIsNone(f.observer._idle_account_stamp)
        self.assertGreater(f.socket.closed, 0)
        callback(OK)
        self.assertEqual(f.events, [])
        self.assertFalse(f.observer._account_bound)

    def test_scope_changes_during_idle_window_do_not_wait_for_interval(self):
        changes = [lambda f: f.host._identity_epochs.__setitem__(SID, 1),
                   lambda f: f.host.registry.session.__setitem__("shop_id", "PRIVATE_CHANGED"),
                   lambda f: f.host.registry.session.__setitem__("identity_verified", False),
                   lambda f: setattr(f.host.page, "_profile", object()),
                   lambda f: setattr(f.host.page, "address", "https://unowned.invalid/")]
        for change in changes:
            with self.subTest(change=changes.index(change)):
                f = self.fixture()
                count = len(f.host.page.requests)
                f.now += .1
                change(f)
                f.observer.tick()
                self.assertIsNone(f.observer._context)
                self.assertGreater(f.socket.closed, 0)
                self.assertEqual(len(f.host.page.requests), count)
                self.assertIsNone(f.observer._idle_account_stamp)

    def test_load_rotates_lease_and_old_callback_cannot_renew_idle_stamp(self):
        f = self.fixture()
        f.now += 5
        f.observer.tick()
        callback, lease = f.host.page.requests[-1][1], f.observer._context["lease"]
        f.host.browser.view.loadStarted.emit()
        self.assertIsNone(f.observer._idle_account_stamp)
        self.assertIsNot(f.observer._context["lease"], lease)
        callback(OK)
        self.assertFalse(f.observer._account_bound)
        self.assertIsNone(f.observer._idle_account_stamp)
        count = len(f.host.page.requests)
        self.ack(f)
        f.observer.tick()
        self.assertEqual(len(f.host.page.requests), count + 1)
        self.respond(f)
        self.assertTrue(f.observer._account_bound)

    def test_queued_frame_bypasses_idle_hook_and_command_expiry_is_still_checked(self):
        f = self.fixture(interval=15)
        core, lease = f.observer._context["core"], f.observer._context["lease"]
        core.receive(wire(), generation=lease.generation, connection_epoch=lease.connection_epoch)
        before = len(f.host.page.requests)
        f.observer.tick()
        self.assertEqual(len(f.host.page.requests), before + 1)
        self.respond(f)
        self.assertEqual(len(f.events), 1)
        core.disable_network()
        before = len(f.host.page.requests)
        f.now += 5.1
        f.observer.tick()
        self.assertIsNone(f.observer._context)
        self.assertEqual(len(f.host.page.requests), before)
        self.assertGreater(f.socket.closed, 0)

    def test_interval_validation_and_legacy_bootstrap_default_are_strict(self):
        host = FakeHost()
        for interval in (True, False, "5", None, -1, 15.1, 10**1000, float("inf"), float("nan")):
            with self.subTest(interval=repr(interval)):
                with self.assertRaisesRegex(ValueError, "owned_idle_account_interval_invalid"):
                    bootstrap.PreloadedOwnedPageCdpObserver(host, SID, FakeConfig(), start_navigation=lambda: None,
                        normal_login_transport=True, idle_account_interval=interval)
        with self.assertRaises(ValueError):
            bootstrap.PreloadedOwnedPageCdpObserver(host, SID, FakeConfig(), start_navigation=lambda: None,
                idle_account_interval=5)
        observer = bootstrap.PreloadedOwnedPageCdpObserver(host, SID, FakeConfig(), start_navigation=lambda: None)
        self.assertEqual(observer.metadata()["idle_account_interval_seconds"], 0.)
        observer.dispose()

    def test_manager_uses_five_seconds_only_for_explicit_post_login_mode(self):
        from tests.test_reception_store_cdp_transport import StoreCdpTransportTests
        case = StoreCdpTransportTests("test_network_ack_precedes_original_login_once_and_never_arms")
        case.app = self.app
        case.setUp()
        try:
            case.open()
            self.assertEqual(case.manager._transports[case.sid].observer._idle_account_interval, 0.)
            case.manager.dispose()
            case.host.browsers.clear()
            case.use_post_login_attachment()
            case.open()
            self.assertEqual(case.manager._transports[case.sid].observer._idle_account_interval, 5.)
            self.assertEqual(case.sockets.sockets[-1].closed, 1)  # Only the old preloaded socket existed.
            self.assertIsNone(case.manager.capability(case.sid))
        finally:
            case.tearDown()
