"""Fake cookie store + real QThread/temporary registry; no HTTP or real DB."""
import copy
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.reception_shop_login import PddNativeLoginController


CHAT = "https://mms.pinduoduo.com/chat-merchant/index.html"
LOGIN = "https://mms.pinduoduo.com/login/"


class FakeCookie:
    def __init__(self, name="PASS_ID", value="PRIVATE_COOKIE_A", domain=".pinduoduo.com", path="/"):
        self._name, self._value, self._domain, self._path = name, value, domain, path

    def name(self): return self._name.encode("ascii")
    def value(self): return self._value.encode("latin-1")
    def domain(self): return self._domain
    def path(self): return self._path
    def isSessionCookie(self): return True


class FakeCookieStore(QObject):
    cookieAdded = pyqtSignal(object)
    cookieRemoved = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.loads, self.cookies = 0, []

    def loadAllCookies(self):
        self.loads += 1
        for cookie in self.cookies:
            self.cookieAdded.emit(cookie)


class OwnedBrowser:
    """Any worker-thread read of this fake Qt surface is a test failure."""
    def __init__(self, record):
        owner = threading.get_ident()
        self.session = dict(record)
        self._disposed = False
        self.current_route_kind = "chat_url"
        self.store = FakeCookieStore()
        self.location = CHAT

        def on_ui(value):
            if threading.get_ident() != owner:
                raise AssertionError("Worker read a Qt page/profile")
            return value()

        self.profile = SimpleNamespace(
            persistentStoragePath=lambda: on_ui(lambda: record["profile_dir"]),
            cookieStore=lambda: on_ui(lambda: self.store))
        self.page = SimpleNamespace(profile=lambda: on_ui(lambda: self.profile),
            url=lambda: on_ui(lambda: SimpleNamespace(toString=lambda: self.location)))
        self.view = SimpleNamespace(page=lambda: on_ui(lambda: self.page),
            url=lambda: on_ui(lambda: SimpleNamespace(toString=lambda: self.location)))


def verified_result(sid, *, shop="official-shop-A", user="official-user-A"):
    return {"success": True, "identity_verified": True, "platform": "pinduoduo",
        "session_id": sid, "shop_id": shop, "user_id": user, "username": "客服A",
        "shop_name": "官方店铺A", "shop_logo": "",
        "reason": "PDD_SCAN_IDENTITY_VERIFIED", "identity_source": "pdd_official_dual_api_v1",
        "legacy_account": {"channel_name": "pinduoduo", "shop_id": shop,
            "user_id": user, "username": "客服A"}}


class PddNativeLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["pdd-native-login-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        record = self.registry.create("pinduoduo")
        self.sid = record["session_id"]
        self.host = QWidget()
        self.host.registry = self.registry
        self.host._disposed = self.host._host_lock_failed = False
        self.host._identity_epochs = {self.sid: 1}
        self.host.account_states = {self.sid: "unverified"}
        self.host.page_states = {self.sid: ("ready", "")}
        self.host.workers = []
        self.host.auto_controller = Mock()
        self.browser = OwnedBrowser(record)
        self.host.browsers = {self.sid: self.browser}
        self.calls, self.completions, self.failures, self.release = [], [], [], []
        self.owner_thread = threading.get_ident()

        def complete(records, **kwargs):
            self.assertNotEqual(threading.get_ident(), self.owner_thread)
            self.assertTrue(kwargs["is_current"]())
            self.calls.append((copy.deepcopy(records), dict(kwargs)))
            return verified_result(kwargs["session_id"])

        self.controller = PddNativeLoginController(self.host, complete_login=complete, debounce_ms=0)
        self.controller.completed.connect(lambda sid, value: self.completions.append((sid, value)))
        self.controller.failed.connect(lambda sid, reason: self.failures.append((sid, reason)))

    def tearDown(self):
        for event in self.release:
            event.set()
        self.controller.dispose()
        for worker in tuple(self.host.workers):
            worker.request_stop()
            self.assertTrue(worker.wait(2500))
        self.app.processEvents()
        self.assertTrue(self.controller.dispose())
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def spin(self, predicate, seconds=3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Synthetic login worker did not settle")

    def start(self):
        self.assertTrue(self.controller.bind_browser(self.sid, self.browser))
        self.assertTrue(self.controller.authorize(self.sid))
        self.browser.store.cookieAdded.emit(FakeCookie())
        self.controller.page_state_changed(self.sid, "ready")

    def blocking_core(self):
        entered, release = threading.Event(), threading.Event()
        self.release.append(release)

        def complete(records, **kwargs):
            self.assertNotEqual(threading.get_ident(), self.owner_thread)
            self.calls.append((copy.deepcopy(records), dict(kwargs)))
            entered.set()
            release.wait(2.0)
            # Deliberately return success after cancellation: the UI must still
            # refuse it, without trusting an injected core to enforce the ticket.
            return verified_result(kwargs["session_id"])

        self.controller._complete_login = complete
        return entered, release

    def test_account_cleanup_retains_while_another_login_worker_exists(self):
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        reference = {"channel_name": "pinduoduo", "shop_id": "other", "user_id": "other"}
        self.assertTrue(self.controller.account_cleanup_must_retain("deleted-sid", reference))
        release.set()
        self.spin(lambda: not self.host.workers)

    def test_account_cleanup_retains_cancelled_unbound_success_reference(self):
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        self.assertFalse(self.controller.cancel(self.sid))
        release.set()
        self.spin(lambda: not self.host.workers)
        reference = self.controller.synced_reference(self.sid)
        self.assertIsNotNone(reference)
        self.assertFalse(self.registry.get(self.sid)["identity_verified"])
        self.assertTrue(self.controller.account_cleanup_must_retain("deleted-sid", reference))
        different = {"channel_name": "pinduoduo", "shop_id": "different", "user_id": "different"}
        self.assertFalse(self.controller.account_cleanup_must_retain("deleted-sid", different))

    def test_account_cleanup_uncertain_reference_is_retained(self):
        reference = {"channel_name": "pinduoduo", "shop_id": "shop", "user_id": "user"}
        self.assertTrue(self.controller.account_cleanup_must_retain("deleted-sid", {}))
        self.controller._synced_references["other-sid"] = {}
        self.assertTrue(self.controller.account_cleanup_must_retain("deleted-sid", reference))

    def test_old_shop_cleanup_keeps_cancelled_login_reference(self):
        from ui.reception_shop_actions import NativeShopActions
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        self.controller.cancel(self.sid)
        release.set()
        self.spin(lambda: not self.host.workers)
        reference = self.controller.synced_reference(self.sid)
        old = self.registry.create("pinduoduo", "old", legacy_account=reference)
        old_sid = old["session_id"]
        self.registry.remove(old_sid)
        host = SimpleNamespace(registry=self.registry, shop_login=self.controller,
            fleet=SimpleNamespace(forget_session=Mock(return_value=True)),
            page_states={}, draft_states={}, auto_states={}, auto_outcomes={}, auto_candidates={},
            account_states={}, _identity_pending={}, _deleting_sessions={old_sid}, refresh_sessions=Mock())
        actions = NativeShopActions.__new__(NativeShopActions)
        actions.host = host
        actions._held, actions._ready, actions._forget_states = {old_sid: old}, {}, {}
        actions._forget_login = Mock(return_value=True)
        self.assertTrue(actions._clear(old_sid))
        actions._forget_login.assert_not_called()
        self.assertEqual(self.controller.synced_reference(self.sid), reference)

    def test_bind_and_cookie_notifications_without_authorization_never_request(self):
        self.assertTrue(self.controller.bind_browser(self.sid, self.browser))
        self.browser.store.cookieAdded.emit(FakeCookie())
        self.controller.page_state_changed(self.sid, "ready")
        self.app.processEvents()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.browser.store.loads, 0)
        self.assertEqual(self.controller._contexts[self.sid].cookies, {})
        self.assertFalse(self.registry.get(self.sid)["identity_verified"])

    def test_authorized_ready_scan_binds_original_registry_and_never_enables_sender(self):
        self.start()
        self.spin(lambda: bool(self.completions) and not self.host.workers)
        record = self.registry.get(self.sid)
        self.assertTrue(record["identity_verified"])
        self.assertEqual((record["shop_id"], record["user_id"]), ("official-shop-A", "official-user-A"))
        self.assertEqual(record["legacy_account"]["shop_id"], record["shop_id"])
        self.assertEqual(record["display_name"], "官方店铺A")
        # 登录扫描只绑定身份、不改写偏好（create() 现默认在线，断言即“未被
        # 改写”）；“从不启用发送端”的契约由下面 auto_controller 调用断言把守。
        self.assertTrue(record["auto_reply_enabled"])
        self.assertTrue(record["ai_enabled"])
        self.assertEqual(self.host.account_states[self.sid], "verified")
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.calls), 1)
        self.host.auto_controller.assert_not_called()
        self.host.auto_controller.set_enabled.assert_not_called()
        self.assertNotIn("PRIVATE_COOKIE", str(self.completions))
        self.assertEqual(self.controller._contexts[self.sid].cookies, {})

    def test_default_500ms_debounce_and_official_ready_route_are_required(self):
        self.controller._debounce_ms = 500
        self.browser.location = LOGIN
        self.start()
        self.app.processEvents()
        self.assertEqual(self.calls, [])
        self.browser.location = CHAT
        self.controller.page_state_changed(self.sid, "ready")
        timer = self.controller._contexts[self.sid].timer
        self.assertEqual(timer.interval(), 500)
        self.app.processEvents()
        self.assertEqual(self.calls, [])
        self.spin(lambda: bool(self.completions))

    def test_cookie_domain_path_scope_is_detached_and_foreign_values_never_leave_ui(self):
        self.assertTrue(self.controller.bind_browser(self.sid, self.browser))
        self.assertTrue(self.controller.authorize(self.sid))
        for cookie in (FakeCookie(domain="pinduoduo.com.evil"), FakeCookie(domain="evilpinduoduo.com"),
                       FakeCookie(domain="foo.pinduoduo.com"), FakeCookie(path="/login")):
            self.browser.store.cookieAdded.emit(cookie)
        self.app.processEvents()
        self.assertEqual(self.calls, [])
        self.browser.store.cookieAdded.emit(FakeCookie())
        self.spin(lambda: bool(self.completions))
        self.assertEqual(self.calls[0][0], [{"name": "PASS_ID", "value": "PRIVATE_COOKIE_A",
            "domain": "pinduoduo.com", "path": "/"}])
        self.assertTrue(self.calls[0][1]["scan_authorized"])

    def test_navigation_epoch_cancels_worker_without_binding_or_automatic_sender(self):
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        self.host._identity_epochs[self.sid] += 1
        self.host.page_states[self.sid] = ("loading", "")
        self.controller.page_state_changed(self.sid, "loading")
        self.assertFalse(self.calls[0][1]["is_current"]())
        release.set()
        self.spin(lambda: not self.host.workers)
        self.assertEqual(self.completions, [])
        self.assertFalse(self.registry.get(self.sid)["identity_verified"])
        self.assertEqual(self.host.account_states[self.sid], "unverified")

    def test_replaced_page_revokes_old_authorization_and_late_success(self):
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        self.browser.page = SimpleNamespace(profile=lambda: self.browser.profile,
            url=lambda: SimpleNamespace(toString=lambda: CHAT))
        self.assertTrue(self.controller.bind_browser(self.sid, self.browser))
        release.set()
        self.spin(lambda: not self.host.workers)
        self.assertEqual(self.completions, [])
        self.assertFalse(self.registry.get(self.sid)["identity_verified"])
        self.assertNotIn(self.sid, self.controller._authorizations)

    def test_removed_session_cannot_be_recreated_by_late_core_result(self):
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        self.registry.remove(self.sid)
        release.set()
        self.spin(lambda: not self.host.workers)
        self.assertIsNone(self.registry.get(self.sid))
        self.assertEqual(self.completions, [])

    def test_cancel_and_dispose_wait_for_worker_before_releasing_profile_lifetime(self):
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        self.assertFalse(self.controller.cancel(self.sid))
        self.assertFalse(self.controller.dispose())
        self.assertTrue(self.calls[0][1]["is_current"]() is False)
        self.assertIs(self.browser.page.profile(), self.browser.profile)
        release.set()
        self.spin(lambda: not self.host.workers)
        self.assertTrue(self.controller.dispose())
        self.assertEqual(self.completions, [])

    def test_cookie_removal_revokes_inflight_result_and_new_cookie_can_verify_fresh(self):
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        self.browser.store.cookieRemoved.emit(FakeCookie())
        release.set()
        self.spin(lambda: not self.host.workers)
        self.assertEqual(self.completions, [])
        self.controller._complete_login = lambda records, **kwargs: verified_result(kwargs["session_id"])
        self.browser.store.cookieAdded.emit(FakeCookie(value="PRIVATE_COOKIE_B"))
        self.spin(lambda: bool(self.completions))
        self.assertTrue(self.registry.get(self.sid)["identity_verified"])

    def test_cancel_after_core_commit_preserves_only_reference_without_binding_old_result(self):
        entered, release = self.blocking_core()
        self.start()
        self.spin(entered.is_set)
        worker = next(iter(self.controller._workers))
        release.set()
        # Block only the test thread, intentionally withholding its Qt event
        # queue after the fake DB commit. result_ready/finished are pending.
        self.assertTrue(worker.wait(2000))
        self.assertFalse(worker.isRunning())
        self.assertFalse(self.controller.cancel(self.sid))
        self.assertIsNone(self.controller.synced_reference(self.sid))
        self.assertFalse(self.controller.dispose())
        self.spin(lambda: not self.controller._workers)
        expected = {"channel_name": "pinduoduo", "shop_id": "official-shop-A",
            "user_id": "official-user-A"}
        self.assertEqual(self.controller.synced_reference(self.sid), expected)
        reference = self.controller.synced_reference(self.sid)
        reference["shop_id"] = "tampered"
        self.assertEqual(self.controller.synced_reference(self.sid), expected)
        self.assertNotIn("PRIVATE_COOKIE", str(self.controller.synced_reference(self.sid)))
        self.assertFalse(self.registry.get(self.sid)["identity_verified"])
        self.assertIsNone(self.registry.get(self.sid)["legacy_account"])
        self.assertEqual(self.completions, [])
        self.assertTrue(self.controller.cancel(self.sid))

    def test_cancelled_core_success_with_wrong_source_cannot_supply_cleanup_reference(self):
        entered, release = self.blocking_core()
        original = self.controller._complete_login

        def invalid(records, **kwargs):
            result = original(records, **kwargs)
            result["identity_source"] = "unverified-source"
            return result

        self.controller._complete_login = invalid
        self.start()
        self.spin(entered.is_set)
        self.controller.cancel(self.sid)
        release.set()
        self.spin(lambda: not self.controller._workers)
        self.assertIsNone(self.controller.synced_reference(self.sid))
        self.assertFalse(self.registry.get(self.sid)["identity_verified"])
        self.assertEqual(self.completions, [])

    def test_existing_binding_is_reverified_and_custom_remark_is_preserved(self):
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "official-shop-A", "user_id": "official-user-A"})
        self.registry.rename(self.sid, "我的备注")
        self.start()
        self.spin(lambda: bool(self.completions))
        request = self.calls[0][1]
        self.assertEqual((request["expected_shop_id"], request["expected_user_id"]),
            ("official-shop-A", "official-user-A"))
        self.assertEqual(self.registry.get(self.sid)["display_name"], "我的备注")

    def test_unknown_failure_and_success_extras_never_export_private_data(self):
        self.controller._complete_login = lambda records, **kwargs: {
            "success": False, "reason": "PRIVATE_COOKIE_A", "cookies": records}
        self.start()
        self.spin(lambda: bool(self.failures))
        self.assertEqual(self.failures, [(self.sid, "PDD_LOGIN_VERIFICATION_FAILED")])
        self.assertNotIn("PRIVATE_COOKIE", str(self.failures))
        self.assertFalse(self.registry.get(self.sid)["identity_verified"])

    def test_verified_result_for_wrong_expected_account_cannot_rebind(self):
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "original-shop", "user_id": "original-user"})
        self.start()
        self.spin(lambda: bool(self.failures))
        self.assertEqual(self.failures, [(self.sid, "PDD_LOGIN_BINDING_FAILED")])
        self.assertEqual(self.registry.get(self.sid)["shop_id"], "original-shop")
        self.assertEqual(self.completions, [])
