"""A store on its own QR page can wait without losing the requested reception."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from tests.test_reception_fleet_ui import PureCoordinatorHarness, coordinator_record


class FleetQrWaitTests(unittest.TestCase):
    def fixture(self, platform="douyin"):
        login, chat = {
            "douyin": ("https://fxg.jinritemai.com/login/common", "https://im.jinritemai.com/pc_seller_v2/main/workspace"),
            "pinduoduo": ("https://mms.pinduoduo.com/login/", "https://mms.pinduoduo.com/chat-merchant/index.html"),
        }[platform]
        record = coordinator_record("qr", "qr-shop", "qr-operator")
        record.update(platform=platform, profile_dir="qr-profile", login_url=login,
                      auto_reply_enabled=True, ai_enabled=True)
        c = PureCoordinatorHarness({"qr": record, "other": coordinator_record("other")})
        page = SimpleNamespace(profile=Mock(), location=login)
        page.url = lambda: SimpleNamespace(toString=lambda: page.location)
        browser = SimpleNamespace(session=dict(record), profile=page.profile(), view=SimpleNamespace(page=lambda: page),
                                  current_route_kind="login", reload=Mock(), _disposed=False)
        c.host.browsers = {"qr": browser}
        c.host.account_states = {"qr": "unverified", "other": "verified"}
        c.host.page_states = {"qr": ("ready", ""), "other": ("ready", "")}
        idle = dict(phase="OFF", ready=False, cleanup_done=True, cleanup_confirmed=True, cleanup_requires_binary=False)
        c.host.store_source = SimpleNamespace(metadata=lambda sid: idle if sid == "qr" else dict(phase="ACTIVE", ready=True))
        c.host.auto_controller.shutdown_state = Mock(return_value={
            "enabled": False, "pending": False, "in_flight": False, "unverified_dispatch": False})
        c.adapter.stop_runtime = lambda sid: c.adapter.set_enabled(sid, False)
        c.adapter.ready_by_sid["qr"] = False
        c.start(("other",))
        return c, record, browser, page, chat

    def test_qr_does_not_expire_reload_or_hold_up_other_shops_and_resumes_once(self):
        for platform in ("douyin", "pinduoduo"):
            with self.subTest(platform=platform):
                c, record, browser, page, chat = self.fixture(platform)
                c.start(("qr",))
                for elapsed in (1, 301, 602, 903, 1204):
                    c.now = elapsed
                    c.tick()
                    waiting = c.store_metadata("qr")
                    self.assertEqual((waiting["phase"], waiting["reason"]), ("BLOCKED", "LOGIN_REQUIRED"))
                    self.assertTrue(waiting["desired"])
                    self.assertFalse(waiting["ready"])
                    self.assertEqual(c.metadata()["preparing"], 0)
                    self.assertTrue(c._launch_can_advance("other"))
                self.assertTrue(record["auto_reply_enabled"])
                browser.reload.assert_not_called()
                self.assertEqual(c.adapter.prepares.count("qr"), 1)
                self.assertNotIn(("qr", True), c.adapter.enables)

                page.location, browser.current_route_kind = chat, "chat_url"
                c.now += 1
                c.tick()
                self.assertEqual(c.store_metadata("qr")["phase"], "PREPARING")
                self.assertFalse(c._launch_can_advance("other"))
                self.assertNotIn(("qr", True), c.adapter.enables)
                c.host.account_states["qr"] = "verified"
                c.identity_probe_verified("qr")
                c.adapter.ready_by_sid["qr"] = True
                c.tick()
                c.tick()
                self.assertTrue(c.store_metadata("qr")["ready"])
                self.assertTrue(c.store_metadata("other")["ready"])
                self.assertEqual(c.adapter.enables.count(("qr", True)), 1)

    def test_background_login_parks_only_after_ready_wait_and_wakes_on_selection(self):
        c, _record, browser, page, chat = self.fixture()
        c._page_pool.config.enabled = False
        c.host.current_session_id = "other"
        c.host.page_states["qr"] = ("loading", "")

        def discard():
            browser._suspended = True
            c.host.page_states["qr"] = ("loading", "")

        browser.suspend = Mock(side_effect=discard)
        browser.resume = Mock(side_effect=lambda: setattr(browser, "_suspended", False))
        c.start(("qr",))
        browser.suspend.assert_not_called()
        c.host.page_states["qr"] = ("error", "")
        c.tick()
        browser.suspend.assert_not_called()

        c.host.page_states["qr"] = ("ready", "")
        browser._popup_pages = {"login-popup": object()}
        c.tick()
        c.tick()
        browser.suspend.assert_not_called()
        browser._popup_pages.clear()
        c.tick()
        browser.suspend.assert_not_called()
        c.now = 59.9
        c.tick()
        browser.suspend.assert_not_called()
        c.now = 60.0
        c.tick()
        browser.suspend.assert_called_once_with()
        self.assertIn("qr", c._parked)
        self.assertEqual(c.store_metadata("qr")["reason"], "LOGIN_REQUIRED")
        c.now = 1500.0
        c.tick()
        self.assertEqual(c.store_metadata("qr")["reason"], "LOGIN_REQUIRED")
        self.assertTrue(c.store_metadata("other")["ready"])

        c.host.current_session_id = "qr"
        c.wake_parked_store("qr")
        browser.resume.assert_called_once_with()
        page.location, browser.current_route_kind = chat, "chat_url"
        c.host.page_states["qr"] = ("ready", "")
        c.host.account_states["qr"] = "verified"
        c.adapter.ready_by_sid["qr"] = True
        c.tick()
        self.assertEqual(c.adapter.enables.count(("qr", True)), 1)
        self.assertTrue(c.store_metadata("other")["ready"])

    def test_saved_background_login_can_redirect_before_parking(self):
        c, _, browser, page, chat = self.fixture()
        c.host.current_session_id = "other"
        browser.suspend = Mock()
        c.start(("qr",))
        c.tick()
        self.assertEqual(c.store_metadata("qr")["reason"], "LOGIN_REQUIRED")
        self.assertTrue(c.store_metadata("other")["ready"])

        c.now = 30.0
        c.tick()
        browser.suspend.assert_not_called()
        page.location, browser.current_route_kind = chat, "chat_url"
        c.tick()
        self.assertNotIn(("qr", True), c.adapter.enables)
        c.host.account_states["qr"] = "verified"
        c.adapter.ready_by_sid["qr"] = True
        c.identity_probe_verified("qr")
        c.tick()
        self.assertTrue(c.store_metadata("qr")["ready"])
        self.assertEqual(c.adapter.enables.count(("qr", True)), 1)
        browser.suspend.assert_not_called()

    def test_new_background_login_can_park_without_waiting_for_session_reuse(self):
        c, record, browser, _, _ = self.fixture()
        record["identity_verified"] = browser.session["identity_verified"] = False
        c.host.current_session_id = "other"
        browser.suspend = Mock(side_effect=lambda: setattr(browser, "_suspended", True))
        c.start(("qr",))
        c.tick()
        browser.suspend.assert_called_once_with()
        self.assertEqual(c.store_metadata("qr")["reason"], "LOGIN_REQUIRED")
        self.assertNotIn(("qr", True), c.adapter.enables)


    def test_expired_feige_chat_waits_for_login_and_resumes_the_same_shop_once(self):
        c, record, browser, page, chat = self.fixture()
        page.location, browser.current_route_kind = chat, "chat_url"
        c.host._identity_epochs = {"qr": 7}
        browser._sidebar_expired_login = (page, 7, record["shop_id"], record["user_id"])
        c.start(("qr",))
        for elapsed in (1, 301, 602):
            c.now = elapsed
            c.tick()
            state = c.store_metadata("qr")
            self.assertEqual((state["phase"], state["reason"]), ("BLOCKED", "LOGIN_REQUIRED"))
            self.assertTrue(state["desired"])
            self.assertTrue(c._launch_can_advance("other"))
            self.assertTrue(c.store_metadata("other")["ready"])
        self.assertEqual(c.adapter.prepares.count("qr"), 1)
        self.assertNotIn(("qr", True), c.adapter.enables)
        browser.reload.assert_not_called()

        browser._sidebar_expired_login = None
        c.now += 1
        c.tick()
        self.assertEqual(c.store_metadata("qr")["phase"], "PREPARING")
        self.assertNotIn(("qr", True), c.adapter.enables)
        c.host.account_states["qr"] = "verified"
        c.adapter.ready_by_sid["qr"] = True
        c.identity_probe_verified("qr")
        c.tick()
        c.tick()
        self.assertTrue(c.store_metadata("qr")["ready"])
        self.assertEqual(c.adapter.enables.count(("qr", True)), 1)

    def test_feige_chat_wait_requires_current_expiry_and_a_clean_idle_source(self):
        for case in ("absent", "epoch", "page", "shop", "operator", "unbound",
                     "wrong_route", "wrong_platform", "in_flight", "uncertain_stop", "clean_stop"):
            with self.subTest(case=case):
                c, record, browser, page, chat = self.fixture(
                    "pinduoduo" if case == "wrong_platform" else "douyin")
                page.location, browser.current_route_kind = chat, "chat_url"
                c.host._identity_epochs = {"qr": 7}
                if case != "absent":
                    browser._sidebar_expired_login = (
                        object() if case == "page" else page, 6 if case == "epoch" else 7,
                        "other-shop" if case == "shop" else record["shop_id"],
                        "other-operator" if case == "operator" else record["user_id"])
                if case == "unbound":
                    record["identity_verified"] = False
                if case == "wrong_route":
                    page.location = "https://example.invalid/chat"
                if case == "in_flight":
                    c.host.auto_controller.shutdown_state.return_value["in_flight"] = True
                if case in ("uncertain_stop", "clean_stop"):
                    c.host.store_source.metadata("qr").update(
                        phase="STOPPED", cleanup_confirmed=case == "clean_stop")
                self.assertEqual(c._idle_login_wait("qr", record, c.adapter, None),
                                 case == "clean_stop")

    def test_pausing_while_waiting_prevents_later_login_from_starting_the_shop(self):
        c, record, browser, page, chat = self.fixture()
        c.start(("qr",))
        self.assertEqual(c.store_metadata("qr")["reason"], "LOGIN_REQUIRED")
        c.pause(("qr",))
        page.location, browser.current_route_kind = chat, "chat_url"
        c.host.account_states["qr"] = "verified"
        c.adapter.ready_by_sid["qr"] = True
        c.identity_probe_verified("qr")
        c.now += 1200
        c.tick()
        self.assertFalse(record["auto_reply_enabled"])
        self.assertNotIn(("qr", True), c.adapter.enables)
        self.assertTrue(c.store_metadata("other")["ready"])

    def test_wait_requires_a_loaded_owned_idle_login_page(self):
        for condition in ("wrong_url", "wrong_profile", "wrong_session", "loading", "in_flight",
                          "receipt", "uncertain_source", "binary_cleanup", "unavailable"):
            with self.subTest(condition=condition):
                c, _, browser, page, _ = self.fixture()
                if condition == "wrong_url":
                    page.location = "https://example.invalid/login/common"
                elif condition == "wrong_profile":
                    page.profile.return_value = object()
                elif condition == "wrong_session":
                    browser.session["session_id"] = "other"
                elif condition == "loading":
                    c.host.page_states["qr"] = ("loading", "")
                elif condition == "in_flight":
                    c.host.auto_controller.shutdown_state.return_value["in_flight"] = True
                elif condition == "receipt":
                    c.adapter.states["qr"] = dict(phase="PAUSED", enabled=False, unverified_dispatch=True)
                elif condition == "uncertain_source":
                    c.host.store_source.metadata("qr")["cleanup_confirmed"] = False
                elif condition == "binary_cleanup":
                    c.host.store_source.metadata("qr")["cleanup_requires_binary"] = True
                else:
                    c.host.auto_controller.shutdown_state.side_effect = OSError("unavailable")
                c.start(("qr",))
                self.assertNotEqual(c.store_metadata("qr")["reason"], "LOGIN_REQUIRED")
                self.assertFalse(c._launch_can_advance("other"))
                self.assertNotIn(("qr", True), c.adapter.enables)

    def test_reentrant_operator_pause_during_wait_check_cancels_original_admission(self):
        c, record, browser, _, _ = self.fixture()
        def stop(sid):
            c.pause((sid,))
            return dict(enabled=False, pending=False, in_flight=False, unverified_dispatch=False)
        c.host.auto_controller.shutdown_state.side_effect = stop
        c.start(("qr",))
        self.assertNotIn("qr", c._pending)
        self.assertFalse(record["auto_reply_enabled"])
        self.assertNotIn(("qr", True), c.adapter.enables)
        browser.reload.assert_not_called()

    def test_login_timeouts_never_count_toward_chat_cache_reload(self):
        c, _, browser, page, chat = self.fixture()
        for _ in range(4):
            c._maybe_reload_stuck_startup("qr")
        browser.reload.assert_not_called()
        page.location, browser.current_route_kind = chat, "chat_url"
        for _ in range(2):
            c._maybe_reload_stuck_startup("qr")
        browser.reload.assert_not_called()
        c._maybe_reload_stuck_startup("qr")
        browser.reload.assert_called_once_with()
