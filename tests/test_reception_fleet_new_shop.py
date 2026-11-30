"""New verified shops reuse ordinary admission; no browser, socket or send."""
import os
import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import patch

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

    def test_adding_a_shop_without_all_store_mode_does_not_start_it(self):
        c = self.fixture(launch=False)
        c.start(("old",))
        self.add_shop(c)
        c.identity_probe_verified("new")
        self.assertNotIn("new", c._targets)
        self.assertNotIn("new", c.adapter.prepares)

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
