"""New verified shops reuse ordinary admission; no browser, socket or send."""
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from tests.test_reception_fleet_ui import PureCoordinatorHarness, coordinator_record
from ui.reception_fleet import ReceptionFleetCoordinator


class NewShopAdmissionTests(unittest.TestCase):
    def fixture(self, *, launch=True):
        c = PureCoordinatorHarness({"old": coordinator_record("old")})
        c.host.account_states = {"old": "verified"}
        c.host.page_states = {"old": ("ready", "")}
        if launch:
            c.start_on_launch()
        return c

    def add_shop(self, c, platform="douyin"):
        row = coordinator_record("new", "new-shop", "new-operator")
        row.update(platform=platform, auto_reply_enabled=True, ai_enabled=True)
        c.registry.records["new"] = row
        c.host.account_states["new"] = "verified"
        c.host.page_states["new"] = ("ready", "")
        return row


    def persistent_fixture(self, rows, path):
        c = PureCoordinatorHarness(rows, path)
        c.host.account_states = {sid: "verified" for sid in rows}
        c.host.page_states = {sid: ("ready", "") for sid in rows}
        return c

    def test_last_store_paused_individually_still_follows_new_verified_shops_after_restart(self):
        for platform in ("douyin", "pinduoduo"):
            for delayed in (False, True):
                with self.subTest(platform=platform, before_launch=delayed), TemporaryDirectory() as base:
                    path = Path(base) / "embedded_sessions.json"
                    rows = {"old": coordinator_record("old")}
                    c = self.persistent_fixture(rows, path)
                    if not delayed:
                        c.start_on_launch()
                    c.set_enabled("old", False)
                    relaunch = self.persistent_fixture(rows, path)
                    relaunch.start_on_launch()
                    self.add_shop(relaunch, platform)
                    relaunch.identity_probe_verified("new")
                    relaunch.identity_probe_verified("new")
                    self.assertEqual(relaunch.adapter.prepares, ["new"])
                    self.assertEqual(relaunch.adapter.enables, [("new", True)])
                    self.assertFalse(rows["old"]["auto_reply_enabled"])

    def test_global_pause_restores_only_individually_enabled_shop_across_restarts(self):
        with TemporaryDirectory() as base:
            path = Path(base) / "embedded_sessions.json"
            rows = {"old": coordinator_record("old")}
            c = self.persistent_fixture(rows, path)
            c.start_on_launch()
            c.pause(persist=True)
            self.add_shop(c, "pinduoduo")
            c.identity_probe_verified("new")
            c.set_enabled("old", True)
            self.assertNotIn("new", c.adapter.prepares)

            relaunch = self.persistent_fixture(rows, path)
            relaunch.start_on_launch()
            self.assertEqual(relaunch.adapter.prepares, ["old"])
            rows["later"] = dict(rows["new"], session_id="later", shop_id="later-shop")
            relaunch.host.account_states["later"] = "verified"
            relaunch.host.page_states["later"] = ("ready", "")
            relaunch.identity_probe_verified("later")
            self.assertEqual(relaunch.adapter.prepares, ["old"])
            relaunch.set_enabled("new", True)
            relaunch.set_enabled("old", False)

            third = self.persistent_fixture(rows, path)
            third.start_on_launch()
            self.assertEqual(third.adapter.prepares, ["new"])
            third.start()
            fourth = self.persistent_fixture(rows, path)
            fourth.start_on_launch()
            self.assertEqual(set(fourth.adapter.prepares), {"old", "new", "later"})

    def test_global_start_and_pause_on_empty_registry_apply_to_first_future_shop(self):
        with TemporaryDirectory() as base:
            path = Path(base) / "embedded_sessions.json"
            rows = {}
            c = self.persistent_fixture(rows, path)
            c.start_on_launch()
            c.pause(persist=True)
            relaunch = self.persistent_fixture(rows, path)
            relaunch.start_on_launch()
            self.add_shop(relaunch)
            relaunch.identity_probe_verified("new")
            self.assertEqual(relaunch.adapter.prepares, [])
            rows.clear()
            relaunch.start()
            third = self.persistent_fixture(rows, path)
            third.start_on_launch()
            self.add_shop(third)
            third.identity_probe_verified("new")
            self.assertEqual(third.adapter.prepares, ["new"])

    def test_legacy_paused_ids_preserve_previous_launch_behavior(self):
        for paused, starts in ((["old", "other"], []), (["old"], ["other", "new"])):
            with self.subTest(paused=paused), TemporaryDirectory() as base:
                path = Path(base) / "embedded_sessions.json"
                (Path(base) / "reception_explicit_pause.json").write_text(
                    json.dumps(paused), encoding="utf-8")
                rows = {"old": coordinator_record("old"), "other": coordinator_record("other", "other-shop")}
                c = self.persistent_fixture(rows, path)
                c.start_on_launch()
                self.add_shop(c)
                c.identity_probe_verified("new")
                self.assertEqual(c.adapter.prepares, starts)

    def test_verified_new_shop_joins_existing_all_store_reception_once(self):
        for platform in ("douyin", "pinduoduo"):
            with self.subTest(platform=platform):
                c = self.fixture()
                self.add_shop(c, platform)
                c.identity_probe_verified("new")
                c.identity_probe_verified("new")
                self.assertIn("new", c._targets)
                self.assertEqual(c.adapter.prepares.count("new"), 1)
                self.assertEqual(c.adapter.enables.count(("new", True)), 1)
                self.assertTrue(c.store_metadata("old")["ready"])
                self.assertTrue(c.store_metadata("new")["ready"])

    def test_checking_new_shop_before_login_does_not_consume_its_automatic_start(self):
        for platform in ("douyin", "pinduoduo"):
            for finish_check in (False, True):
                with self.subTest(platform=platform, finish_check=finish_check):
                    c = self.fixture()
                    row = self.add_shop(c, platform)
                    row["identity_verified"] = False
                    c.host.account_states["new"] = "unknown"
                    c.preflight(["new"])
                    if finish_check:
                        c.tick()
                    self.assertIn("new", c.metadata()["stores"])
                    self.assertNotIn(("new", True), c.adapter.enables)
                    c.identity_probe_verified("new")
                    self.assertNotIn(("new", True), c.adapter.enables)
                    row["identity_verified"] = True
                    c.host.account_states["new"] = "verified"
                    c.identity_probe_verified("new")
                    c.identity_probe_verified("new")
                    self.assertEqual(c.adapter.enables.count(("new", True)), 1)
                    self.assertTrue(c.store_metadata("new")["ready"])

    def test_checking_new_shop_while_all_paused_stays_read_only_after_login(self):
        c = self.fixture()
        c.pause(persist=True)
        self.add_shop(c)
        c.preflight(["new"])
        c.tick()
        c.identity_probe_verified("new")
        self.assertNotIn(("new", True), c.adapter.enables)
        c.set_enabled("new", True)
        self.assertEqual(c.adapter.enables.count(("new", True)), 1)

    def test_adding_a_shop_without_all_store_mode_does_not_start_it(self):
        c = self.fixture(launch=False)
        c.start(("old",))
        self.add_shop(c)
        c.identity_probe_verified("new")
        self.assertNotIn("new", c._targets)
        self.assertNotIn("new", c.adapter.prepares)

    def test_only_ordinary_opted_in_shops_keep_duty_during_relogin(self):
        c = self.fixture()
        row = self.add_shop(c)
        row["identity_verified"] = False  # A first QR login has no earlier proof.
        self.assertTrue(c.keeps_reception_on_login("new"))
        self.assertFalse(c.keeps_reception_on_login("absent"))
        for key in ("auto_reply_enabled", "ai_enabled"):
            with self.subTest(key=key):
                row[key] = False
                self.assertFalse(c.keeps_reception_on_login("new"))
                row[key] = True
        with patch.dict(os.environ, {"VUTIDE_DOUYIN_PILOT_ONLY": "1"}):
            self.assertFalse(c.keeps_reception_on_login("new"))
        c._explicit_pause.add("new")
        self.assertFalse(c.keeps_reception_on_login("new"))

    def test_relogin_resumes_only_after_matching_shop_operator_and_source(self):
        from ui.native_reception import NativeReceptionUI

        for platform in ("douyin", "pinduoduo"):
            with self.subTest(platform=platform):
                c = self.fixture()
                row = self.add_shop(c, platform)
                c.identity_probe_verified("new")
                self.assertTrue(c.store_metadata("new")["ready"])
                page = SimpleNamespace(login=Mock())
                host = c.host
                host.fleet, host.current_session_id, host.browsers = c, "new", {"new": page}
                host.pages = SimpleNamespace(currentWidget=lambda: page)
                host.status, host._identity_pending, host._deleting_sessions = Mock(), {}, set()
                host._shop_context_blocked = lambda: False
                host._set_auto_enabled = c.adapter.set_enabled
                host.shop_login = SimpleNamespace(authorize=lambda _sid: True)
                c.adapter.stop_runtime = lambda sid: c.adapter.set_enabled(sid, False)
                self.assertEqual(NativeReceptionUI._navigate_platform(host, "login"), "REQUESTED")
                page.login.assert_called_once_with()
                self.assertTrue(row["auto_reply_enabled"])
                self.assertNotIn("new", c._explicit_pause)
                self.assertFalse(c.store_metadata("new")["ready"])

                inspect = c.adapter.inspect
                for field in ("shop_id", "user_id"):
                    def wrong_account(sid, field=field):
                        view = inspect(sid)
                        return {**view, field: "wrong"} if sid == "new" else view
                    with patch.object(c.adapter, "inspect", side_effect=wrong_account):
                        c.now += 121
                        c.tick()
                        self.assertFalse(c.store_metadata("new")["ready"])
                c.adapter.ready_by_sid["new"] = False
                c.host.account_states["new"] = "verified"
                c.identity_probe_verified("new")
                c.now += 121
                c.tick()
                self.assertFalse(c.store_metadata("new")["ready"])
                self.assertEqual(c.adapter.enables.count(("new", True)), 1)
                c.adapter.ready_by_sid["new"] = True
                c.tick()
                c.tick()
                self.assertTrue(c.store_metadata("new")["ready"])
                self.assertEqual(c.adapter.enables.count(("new", True)), 2)
                self.assertTrue(c.store_metadata("old")["ready"])

    def test_global_pause_prevents_following_new_shops_until_explicit_all_start(self):
        c = self.fixture()
        c.pause()
        self.add_shop(c)
        c.identity_probe_verified("new")
        self.assertNotIn("new", c._targets)
        c.start()
        later = coordinator_record("later", "later-shop", "later-operator")
        later.update(auto_reply_enabled=True, ai_enabled=True)
        c.registry.records["later"] = later
        c.host.account_states["later"] = "verified"
        c.host.page_states["later"] = ("ready", "")
        c.identity_probe_verified("later")
        self.assertIn("later", c._targets)

    def test_unverified_paused_disabled_or_deleted_new_shop_stays_off(self):
        for condition in ("saved_identity", "live_identity", "page", "ai", "auto", "pause", "delete", "disposed"):
            with self.subTest(condition=condition):
                c = self.fixture()
                row = self.add_shop(c)
                if condition == "saved_identity":
                    row["identity_verified"] = False
                elif condition == "live_identity":
                    c.host.account_states["new"] = "unknown"
                elif condition == "page":
                    c.host.page_states["new"] = ("loading", "")
                elif condition == "ai":
                    row["ai_enabled"] = False
                elif condition == "auto":
                    row["auto_reply_enabled"] = False
                elif condition == "pause":
                    c._explicit_pause.add("new")
                elif condition == "delete":
                    c.host._deleting_sessions = {"new"}
                else:
                    c._disposed = True
                c.identity_probe_verified("new")
                self.assertNotIn("new", c._targets)

    def test_identity_probe_adds_one_job_to_an_existing_admission_queue(self):
        c = self.fixture()
        self.add_shop(c)
        c._launch_timer = object()
        c._launch_waiting = {"existing-wait": None}
        c.identity_probe_verified("new")
        c.identity_probe_verified("new")
        self.assertEqual(list(c._launch_waiting), ["existing-wait", "new"])
        self.assertNotIn("new", c.adapter.prepares)

    def test_pilot_mode_and_saved_global_pause_never_follow_new_shops(self):
        c = self.fixture()
        self.add_shop(c)
        with patch.dict(os.environ, {"VUTIDE_DOUYIN_PILOT_ONLY": "1"}):
            c.identity_probe_verified("new")
        self.assertNotIn("new", c._targets)
        c = self.fixture(launch=False)
        c._explicit_pause.add("old")
        c.start_on_launch()
        self.add_shop(c)
        c.identity_probe_verified("new")
        self.assertNotIn("new", c._targets)

    def test_first_shop_after_empty_startup_uses_ordinary_admission(self):
        c = PureCoordinatorHarness({})
        c.host.account_states, c.host.page_states = {}, {}
        c.start_on_launch()
        self.add_shop(c)
        c.identity_probe_verified("new")
        self.assertIn(("new", True), c.adapter.enables)

    def test_admission_read_failure_does_not_revoke_verified_identity(self):
        c = self.fixture()
        self.add_shop(c)
        with patch.object(c.registry, "get", side_effect=OSError("synthetic")):
            c.identity_probe_verified("new")
        self.assertEqual(c.host.account_states["new"], "verified")
        self.assertNotIn("new", c._targets)
        c.identity_probe_verified("new")
        self.assertIn(("new", True), c.adapter.enables)

    def test_new_shop_still_waits_for_source_and_honours_delivery_guard(self):
        c = self.fixture()
        self.add_shop(c)
        c.adapter.ready = False
        c.identity_probe_verified("new")
        self.assertFalse(c.store_metadata("new")["ready"])
        self.assertNotIn(("new", True), c.adapter.enables)
        c.adapter.ready = True
        c.tick()
        self.assertTrue(c.store_metadata("new")["ready"])
        c = self.fixture()
        self.add_shop(c)
        c.host.auto_controller.core.store_guarded.return_value = True
        c.identity_probe_verified("new")
        self.assertFalse(c.store_metadata("new")["ready"])
        self.assertNotIn(("new", True), c.adapter.enables)

    def test_actual_admission_queue_keeps_order_and_respects_a_later_pause(self):
        class Timer:
            def __init__(self, _parent):
                self.timeout = SimpleNamespace(connect=self.connect)
                self.callback = None
            def connect(self, callback):
                self.callback = callback
            def setInterval(self, _interval):
                pass
            def start(self):
                pass
            def stop(self):
                pass
            def deleteLater(self):
                pass

        for pause_new in (False, True):
            with self.subTest(pause_new=pause_new), patch('ui.reception_fleet.QTimer', Timer):
                c = self.fixture(launch=False)
                c.registry.records['waiting'] = coordinator_record('waiting', 'waiting-shop', 'waiting-user')
                c._admit_sequentially = MethodType(ReceptionFleetCoordinator._admit_sequentially, c)
                c.start_on_launch()
                self.add_shop(c)
                c.identity_probe_verified('new')
                timer = c._launch_timer
                self.assertEqual(list(c._launch_waiting), ['waiting', 'new'])
                if pause_new:
                    c.pause(['new'])
                c.now = 60
                timer.callback()
                c.now = 120
                timer.callback()
                self.assertEqual(c.adapter.prepares, ['old', 'waiting'] + ([] if pause_new else ['new']))
                self.assertEqual(c.adapter.enables.count(('new', True)), 0 if pause_new else 1)


if __name__ == "__main__":
    unittest.main()
