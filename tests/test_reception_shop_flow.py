"""Actual Native login/delete hooks over fake Qt profiles and temporary state.

No WebEngine, requests, original account DB or platform message sender is used.
"""
import copy
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6 import sip
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_login import CHAT, LOGIN, FakeCookie, verified_result
from ui.native_reception import NativeReceptionUI
from ui.reception_shop_actions import NativeShopActions
from ui.reception_shop_login import PddNativeLoginController


class ProfileCookies(QObject):
    cookieAdded = pyqtSignal(object)
    cookieRemoved = pyqtSignal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.cookies = []
        self.loads = 0

    def loadAllCookies(self):
        self.loads += 1
        for cookie in self.cookies:
            self.cookieAdded.emit(cookie)


class FlowProfile(QObject):
    def __init__(self, record):
        super().__init__()
        self.path = record["profile_dir"]
        self.store = ProfileCookies(self)
        if record.get("identity_verified"):
            self.store.cookies = [FakeCookie()]

    def persistentStoragePath(self): return self.path
    def cookieStore(self): return self.store


class FlowBrowser(QWidget):
    page_state = pyqtSignal(str, str)
    page_title = pyqtSignal(str)
    avatar_ready = pyqtSignal(str, str)

    def __init__(self, record, parent=None):
        super().__init__(parent)
        self.session = dict(record)
        self._disposed = self.disposed = False
        self.current_route_kind = "other"
        self.profile = FlowProfile(record)
        self.location = "about:blank"
        self.page = SimpleNamespace(profile=lambda: self.profile,
            url=lambda: SimpleNamespace(toString=lambda: self.location))
        self.view = SimpleNamespace(page=lambda: self.page,
            url=lambda: SimpleNamespace(toString=lambda: self.location))
        self.opens = self.loads = self.logins = 0
        for key in ("profile_dir", "cache_dir"):
            Path(record[key]).mkdir(parents=True, exist_ok=True)
        (Path(record["profile_dir"]) / "fake-profile.txt").write_text("synthetic", encoding="utf-8")

    def open(self):
        self.opens += 1
        if self.loads:
            return
        self.loads += 1
        if self.session["platform"] == "pinduoduo":
            self.navigate(CHAT if self.session.get("identity_verified") else LOGIN)
        else:
            self.navigate(self.session["entry_url"])

    def navigate(self, url):
        self.location = url
        self.current_route_kind = ("login" if url == LOGIN else "chat_url")
        self.page_state.emit("loading", "synthetic loading")
        self.page_state.emit("ready", "synthetic ready")

    def login(self):
        self.logins += 1
        self.navigate(LOGIN)

    def dispose(self):
        self._disposed = self.disposed = True
        if not sip.isdeleted(self.profile):
            sip.delete(self.profile)

    def selected_text(self): return ""


class NativeShopFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["native-shop-flow-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.registry = EmbeddedSessionRegistry(self.root / "runtime" / "sessions.json")
        self.calls, self.release, self.results = [], [], []
        self.create_ui()

    def create_ui(self):
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FlowBrowser,
            enable_auto_reply=False, enable_identity_probe=False)

        def complete(records, **kwargs):
            self.calls.append((copy.deepcopy(records), dict(kwargs)))
            sid = kwargs["session_id"]
            return verified_result(sid, shop=kwargs["expected_shop_id"] or "official-" + sid,
                user=kwargs["expected_user_id"] or "operator-" + sid)

        self.login = PddNativeLoginController(self.ui, complete_login=complete, debounce_ms=0)
        self.ui.shop_login = self.login
        self.login.completed.connect(self.ui._shop_login_completed)
        self.login.failed.connect(self.ui._shop_login_failed)
        self.login.completed.connect(lambda sid, result: self.results.append((sid, result)))
        self.forget = Mock(return_value=True)
        self.actions = NativeShopActions(self.ui, workspace_root=self.root, forget_login=self.forget)
        self.ui._shop_actions = self.actions

    def close_ui(self):
        self.ui.dispose()
        self.spin(lambda: not self.ui.workers)
        self.assertTrue(self.ui.dispose())
        self.ui.deleteLater()
        self.app.processEvents()

    def tearDown(self):
        for event in self.release:
            event.set()
        self.close_ui()
        self.folder.cleanup()

    def spin(self, predicate, seconds=3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Synthetic native shop flow did not settle")

    def finish_scan(self, sid):
        browser = self.ui.browsers[sid]
        browser.navigate(CHAT)
        browser.profile.store.cookieAdded.emit(FakeCookie())
        self.spin(lambda: self.registry.get(sid)["identity_verified"] and not self.ui.workers)

    def test_create_authorizes_before_browser_bind_and_waits_for_actual_scan(self):
        events = []
        original_authorize, original_bind = self.login.authorize, self.login.bind_browser
        with patch.object(self.login, "authorize", side_effect=lambda sid:
                (events.append(("authorize", sid, sid in self.ui.browsers)), original_authorize(sid))[1]), \
             patch.object(self.login, "bind_browser", side_effect=lambda sid, browser:
                (events.append(("bind", sid, self.ui.browsers.get(sid) is browser)), original_bind(sid, browser))[1]):
            created = self.ui.create_shop("pinduoduo", "手填备注")
        sid = created["session_id"]
        self.assertEqual(events, [("authorize", sid, False), ("bind", sid, True)])
        self.app.processEvents()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.registry.get(sid)["identity_verified"])
        self.assertEqual(self.ui.browsers[sid].location, LOGIN)
        self.finish_scan(sid)
        saved = self.registry.get(sid)
        self.assertEqual(saved["display_name"], "手填备注")
        self.assertEqual(saved["legacy_account"]["shop_id"], saved["shop_id"])
        self.assertEqual(self.ui.browsers[sid].session["legacy_account"], saved["legacy_account"])
        self.assertEqual(self.ui.account_states[sid], "verified")
        # 新建/绑定不改写回复偏好（create() 现默认在线）。
        self.assertTrue(saved["auto_reply_enabled"])
        self.assertTrue(saved["ai_enabled"])

    def test_default_name_uses_official_name_and_switching_reuses_same_page_without_request(self):
        a = self.ui.create_shop("pinduoduo")
        self.finish_scan(a["session_id"])
        browser = self.ui.browsers[a["session_id"]]
        self.assertEqual(self.registry.get(a["session_id"])["display_name"], "官方店铺A")
        b = self.ui.create_shop("douyin", "另一店")
        count = len(self.calls)
        self.ui.open_session(a["session_id"])
        self.app.processEvents()
        self.assertIs(self.ui.browsers[a["session_id"]], browser)
        self.assertEqual(browser.loads, 1)
        self.assertEqual(len(self.calls), count)
        self.assertIn(b["session_id"], self.ui.browsers)

    def test_fresh_client_reopens_saved_profile_with_exact_expected_identity_and_off(self):
        a = self.ui.create_shop("pinduoduo", "保留备注")
        sid = a["session_id"]
        self.finish_scan(sid)
        original = self.registry.get(sid)
        self.close_ui()
        self.calls.clear()
        self.create_ui()
        self.ui.open_session(sid)
        self.spin(lambda: bool(self.calls) and not self.ui.workers)
        request = self.calls[0][1]
        self.assertEqual((request["expected_shop_id"], request["expected_user_id"]),
            (original["shop_id"], original["user_id"]))
        saved = self.registry.get(sid)
        self.assertEqual(saved["display_name"], "保留备注")
        self.assertEqual(saved["legacy_account"], original["legacy_account"])
        self.assertEqual(saved["profile_dir"], original["profile_dir"])
        # 复用同一档案不改写回复偏好（create() 现默认在线）。
        self.assertTrue(saved["auto_reply_enabled"])

    def test_pdd_dom_probe_failure_preserves_binding_but_requires_reverification(self):
        a = self.ui.create_shop("pinduoduo")
        sid = a["session_id"]
        self.finish_scan(sid)
        original = self.registry.get(sid)
        self.ui._identity_probe_enabled = True
        with patch("core.reception_dom.build_account_identity_script", side_effect=RuntimeError("synthetic build failure")) as build, \
             patch("ui.reception_native_input.run_owned_page_script") as dispatch:
            self.ui._probe_account_identity(sid, self.ui.browsers[sid])
        build.assert_called_once_with("pinduoduo")
        dispatch.assert_not_called()
        self.assertNotIn(sid, self.ui._identity_pending)
        current = self.registry.get(sid)
        self.assertEqual((current["shop_id"], current["user_id"], current["legacy_account"]),
                         (original["shop_id"], original["user_id"], original["legacy_account"]))
        self.assertEqual(self.ui.account_states[sid], "unverified")

    def test_pdd_dispatch_error_preserves_recent_verification_until_repeated(self):
        sid = self.ui.create_shop("pinduoduo")["session_id"]
        self.finish_scan(sid)
        original = self.registry.get(sid)
        self.ui._identity_probe_enabled = True
        with patch("ui.reception_native_input.run_owned_page_script",
                   side_effect=RuntimeError("synthetic renderer busy")) as dispatch:
            self.ui._probe_account_identity(sid, self.ui.browsers[sid])
            self.assertEqual(self.ui.account_states[sid], "verified")
            self.ui._probe_account_identity(sid, self.ui.browsers[sid])
        self.assertEqual(dispatch.call_count, 2)
        self.assertEqual(self.ui.account_states[sid], "unverified")
        self.assertEqual(self.registry.get(sid), original)

    def test_pdd_verified_dom_identity_preserves_matching_official_binding(self):
        a = self.ui.create_shop("pinduoduo")
        sid = a["session_id"]
        self.finish_scan(sid)
        before = self.registry.get(sid)
        self.ui._identity_probe_enabled = True
        identity = {"verified": True, "shop_id": before["shop_id"], "user_id": before["user_id"]}
        with patch("core.reception_dom.build_account_identity_script", return_value="synthetic-read") as build, \
             patch("core.reception_dom.normalize_account_identity", return_value=identity) as normalize, \
             patch("ui.reception_native_input.run_owned_page_script", side_effect=lambda page, script, callback, **kw: callback({})):
            self.ui._probe_account_identity(sid, self.ui.browsers[sid])
        build.assert_called_once_with("pinduoduo")
        normalize.assert_called_once()
        self.assertEqual(self.ui.account_states[sid], "verified")
        after = self.registry.get(sid)
        self.assertEqual((after["shop_id"], after["user_id"], after["legacy_account"]),
                         (before["shop_id"], before["user_id"], before["legacy_account"]))
        # 身份探测不改写回复偏好（create() 现默认在线）。
        self.assertTrue(after["auto_reply_enabled"])

    def test_pdd_mismatched_dom_identity_rebinds_to_scanned_account(self):
        a = self.ui.create_shop("pinduoduo")
        sid = a["session_id"]
        self.finish_scan(sid)
        before = self.registry.get(sid)
        self.ui._identity_probe_enabled = True
        identity = {"verified": True, "shop_id": "synthetic-other-shop", "user_id": "synthetic-other-user"}
        with patch("core.reception_dom.build_account_identity_script", return_value="synthetic-read"), \
             patch("core.reception_dom.normalize_account_identity", return_value=identity), \
             patch("ui.reception_native_input.run_owned_page_script", side_effect=lambda page, script, callback, **kw: callback({})):
            self.ui._probe_account_identity(sid, self.ui.browsers[sid])
        after = self.registry.get(sid)
        # 以扫码为准（32575fc）：换号重登直接重绑 shop_id/user_id，不判 mismatch。
        self.assertEqual((after["shop_id"], after["user_id"]),
                         (identity["shop_id"], identity["user_id"]))
        self.assertEqual(self.ui.account_states[sid], "verified")
        self.assertEqual(after["auto_reply_enabled"], before["auto_reply_enabled"])
        flags = self.ui._session_flags(after)
        self.assertTrue(flags["verified"])
        self.assertFalse(flags["duty"])

    def test_pdd_identity_mismatch_requests_runtime_stop_without_changing_saved_preference(self):
        shop = self.ui.create_shop("pinduoduo")
        sid = shop["session_id"]
        self.finish_scan(sid)
        before = self.registry.get(sid)
        self.ui._identity_probe_enabled = True
        identity = {"verified": True, "shop_id": "synthetic-other-shop", "user_id": "synthetic-other-user"}
        fleet = SimpleNamespace(pause=Mock())
        with patch("core.reception_dom.build_account_identity_script", return_value="synthetic-read"), \
             patch("core.reception_dom.normalize_account_identity", return_value=identity), \
             patch.object(self.registry, "rebind_identity", side_effect=ValueError("rebind failed")), \
             patch("ui.reception_native_input.run_owned_page_script", side_effect=lambda page, script, callback, **kw: callback({})), \
             patch.object(self.ui, 'fleet', fleet), patch.object(self.ui, 'auto_controller', object()), \
             patch.object(self.ui, '_set_auto_enabled') as stop, \
             patch.object(self.ui, '_restore_auto_controls'):
            self.ui._probe_account_identity(sid, self.ui.browsers[sid])
        fleet.pause.assert_called_once_with([sid], explicit=False)
        stop.assert_called_once_with(sid, False)
        after = self.registry.get(sid)
        self.assertEqual(self.ui.account_states[sid], 'mismatch')
        self.assertEqual(after['auto_reply_enabled'], before['auto_reply_enabled'])
        self.assertEqual((after['shop_id'], after['user_id']), (before['shop_id'], before['user_id']))

    def test_pdd_stale_dom_callback_after_identity_epoch_does_not_change_binding(self):
        a = self.ui.create_shop("pinduoduo")
        sid = a["session_id"]
        self.finish_scan(sid)
        before = self.registry.get(sid)
        callbacks = []
        self.ui._identity_probe_enabled = True
        with patch("core.reception_dom.build_account_identity_script", return_value="synthetic-read"), \
             patch("core.reception_dom.normalize_account_identity") as normalize, \
             patch("ui.reception_native_input.run_owned_page_script", side_effect=lambda page, script, callback, **kw: callbacks.append(callback)):
            self.ui._probe_account_identity(sid, self.ui.browsers[sid])
            self.assertEqual(len(callbacks), 1)
            self.ui._identity_epochs[sid] += 1
            callbacks[0]({})
        normalize.assert_not_called()
        after = self.registry.get(sid)
        self.assertEqual((after["shop_id"], after["user_id"], after["legacy_account"]),
                         (before["shop_id"], before["user_id"], before["legacy_account"]))
        self.assertEqual(self.ui.account_states[sid], "verified")

    def test_relogin_revokes_this_shop_before_new_authorization_and_keeps_other_preferences(self):
        a = self.ui.create_shop("pinduoduo")
        sid = a["session_id"]
        self.finish_scan(sid)
        b = self.ui.create_shop("douyin", "另一店")
        self.registry.set_reply_policy(sid, auto_reply_enabled=True)
        self.registry.set_reply_policy(b["session_id"], auto_reply_enabled=True)
        self.ui.open_session(sid)
        events = []
        self.ui.fleet = SimpleNamespace(pause=lambda ids: events.append(("pause", ids)))
        authorize = self.login.authorize

        def authorized(target):
            self.assertFalse(self.registry.get(target)["auto_reply_enabled"])
            self.assertNotIn(target, self.ui.account_states)
            events.append(("authorize", target))
            return authorize(target)

        try:
            with patch.object(self.login, "authorize", side_effect=authorized), \
                 patch.object(self.ui, "_set_auto_enabled", side_effect=lambda target, enabled:
                              events.append(("disable", target, enabled))), \
                 patch.object(self.ui, "refresh_sessions"), patch.object(self.ui, "_restore_auto_controls"):
                self.ui._navigate_platform("login")
        finally:
            self.ui.fleet = None
        self.assertEqual(events, [("pause", [sid]), ("disable", sid, False), ("authorize", sid)])
        self.assertEqual(self.ui.browsers[sid].logins, 1)
        self.assertTrue(self.registry.get(b["session_id"])["auto_reply_enabled"])

    def test_delete_background_shop_preserves_selected_other_shop_and_draft(self):
        a = self.ui.create_shop("pinduoduo", "删除店")
        sid = a["session_id"]
        self.finish_scan(sid)
        old = self.registry.get(sid)
        b = self.ui.create_shop("douyin", "保留店")
        selected = self.ui.pages.currentWidget()
        self.ui.source_text.setPlainText("保留店当前问题")
        self.ui.draft_text.setPlainText("保留店人工草稿")
        result = self.actions.delete(sid)
        self.assertEqual(result["status"], "DELETED")
        self.assertIsNone(self.registry.get(sid))
        self.assertEqual(self.ui.current_session_id, b["session_id"])
        self.assertIs(self.ui.pages.currentWidget(), selected)
        self.assertEqual(self.ui.source_text.toPlainText(), "保留店当前问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "保留店人工草稿")
        self.forget.assert_called_once_with(old["legacy_account"])
        self.assertIsNotNone(self.registry.get(b["session_id"]))
        self.assertTrue(self.login.dispose())  # Cookie store was destroyed with deleted profile.

    def test_delete_selected_shop_goes_to_empty_without_auto_selecting_another_shop(self):
        a = self.ui.create_shop("douyin", "A")
        b = self.ui.create_shop("pinduoduo", "B")
        result = self.actions.delete(b["session_id"])
        self.assertEqual(result["status"], "DELETED")
        self.assertEqual(self.ui.current_session_id, "")
        self.assertIs(self.ui.pages.currentWidget(), self.ui.empty)
        self.assertIsNotNone(self.registry.get(a["session_id"]))
        self.assertIn(a["session_id"], self.ui.browsers)
        self.assertEqual(self.ui.source_text.toPlainText(), "")
        self.assertEqual(self.ui.draft_text.toPlainText(), "")

    def test_delete_through_composite_then_add_uses_fresh_profile(self):
        from ui.reception_store_composite_source import CompositeStoreReceptionSource
        from tests.test_reception_store_composite_source import _FakeSource
        a = self.ui.create_shop("douyin", "删除店")
        sid = a["session_id"]
        b = self.ui.create_shop("pinduoduo", "保留店")
        dual, native = _FakeSource("dual"), _FakeSource("native")
        dual.release_session = Mock(return_value=True)
        native.release_session = Mock(return_value=False)
        source = CompositeStoreReceptionSource(self.ui, dual=dual, native=native)
        self.ui.store_source = source
        try:
            self.assertEqual(self.actions.delete(sid)["reason"], "SOURCE_CLEANUP_PENDING")
            self.assertIn(sid, self.ui.browsers)
            native.release_session.return_value = True
            self.spin(lambda: self.registry.get(sid) is None)
            self.assertNotIn(sid, self.ui._deleting_sessions)
            self.assertEqual(self.ui.current_session_id, b["session_id"])
            native.release_session.assert_called()
            dual.release_session.assert_not_called()
            new = self.ui.create_shop("douyin", "重新添加")
            self.assertNotEqual(new["session_id"], sid)
            self.assertNotEqual(new["profile_dir"], a["profile_dir"])
            self.assertFalse(new["identity_verified"])
            self.assertIsNotNone(self.registry.get(b["session_id"]))
        finally:
            self.ui.store_source = None

    def test_deleted_account_can_login_again_without_inheriting_old_session_state(self):
        requests = []

        def same_account(records, **kwargs):
            requests.append(dict(kwargs))
            return verified_result(kwargs["session_id"], shop="same-official-shop",
                                   user="same-official-operator")

        self.login._complete_login = same_account
        old = self.ui.create_shop("pinduoduo", "原店")
        sid = old["session_id"]
        self.finish_scan(sid)
        self.registry.set_reply_policy(sid, auto_reply_enabled=True, ai_enabled=True)
        self.ui.draft_states[sid] = {"text": "old draft"}
        self.assertEqual(self.actions.delete(sid)["status"], "DELETED")
        self.assertNotIn(sid, self.ui.draft_states)

        new = self.ui.create_shop("pinduoduo", "重新登录")
        fresh = new["session_id"]
        self.assertNotEqual(fresh, sid)
        self.assertNotEqual(new["profile_dir"], old["profile_dir"])
        self.assertFalse(new["identity_verified"])
        self.finish_scan(fresh)
        saved = self.registry.get(fresh)
        self.assertEqual(saved["shop_id"], "same-official-shop")
        self.assertEqual(saved["user_id"], "same-official-operator")
        self.assertEqual(self.ui.account_states[fresh], "verified")
        # 新建/绑定不改写回复偏好（create() 现默认在线）。
        self.assertTrue(saved["auto_reply_enabled"])
        self.assertTrue(saved["ai_enabled"])
        self.assertEqual(requests[-1]["expected_shop_id"], "")
        self.assertEqual(requests[-1]["expected_user_id"], "")
        self.assertIsNone(self.registry.get(sid))
        self.assertNotIn(sid, self.ui.browsers)
        self.assertNotIn(sid, self.ui._deleting_sessions)
        self.forget.assert_called_once()

    def test_delete_waits_for_inflight_login_then_drops_old_success_without_restoring_shop(self):
        entered, release = threading.Event(), threading.Event()
        self.release.append(release)
        synced = []

        def delayed(records, **kwargs):
            synced.append({"channel_name": "pinduoduo", "shop_id": "official-shop-A",
                "user_id": "official-user-A"})  # Simulated original-DB commit.
            entered.set()
            release.wait(2)
            return verified_result(kwargs["session_id"])

        self.login._complete_login = delayed
        a = self.ui.create_shop("pinduoduo")
        sid = a["session_id"]
        browser = self.ui.browsers[sid]
        browser.navigate(CHAT)
        browser.profile.store.cookieAdded.emit(FakeCookie())
        self.spin(entered.is_set)
        self.assertEqual(len(synced), 1)

        def forget_after_finished(reference):
            self.assertEqual(self.login._workers, set())
            self.assertEqual(reference, synced[0])
            return True

        self.forget.side_effect = forget_after_finished
        result = self.actions.delete(sid)
        self.assertFalse(result["deleted"])
        self.assertTrue(result["retryable"])
        self.assertIsNotNone(self.registry.get(sid))
        self.assertFalse(sip.isdeleted(browser.profile))
        release.set()
        self.spin(lambda: self.registry.get(sid) is None and not self.ui.workers)
        self.assertEqual(self.results, [])
        self.assertNotIn(sid, self.ui.browsers)
        self.forget.assert_called_once_with(synced[0])
