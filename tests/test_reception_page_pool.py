"""Page pool policy: idle parking, obligation wake, probe wake, active cap."""
import unittest
from ui.reception_page_pool import PagePoolConfig, PagePoolPolicy


def _config(**overrides):
    base = dict(enabled=True, max_active=3, park_idle=90.0,
                probe_interval=90.0, probe_window=25.0)
    base.update(overrides)
    return PagePoolConfig(**base)


def _snap(**overrides):
    base = {"loaded": True, "running": True, "busy": False, "obligation_due": False}
    base.update(overrides)
    return base


class PagePoolConfigTests(unittest.TestCase):
    def test_disabled_by_default(self):
        cfg = PagePoolConfig.from_env(env={})
        self.assertFalse(cfg.enabled)

    def test_enabled_variants(self):
        for value in ("1", "on", "true", "yes"):
            self.assertTrue(PagePoolConfig.from_env(env={"VUTIDE_PAGE_POOL": value}).enabled)
        for value in ("0", "off", "false", "no", ""):
            self.assertFalse(PagePoolConfig.from_env(env={"VUTIDE_PAGE_POOL": value}).enabled)

    def test_numeric_knobs_parsed_and_clamped(self):
        cfg = PagePoolConfig.from_env(env={
            "VUTIDE_PAGE_POOL": "1",
            "VUTIDE_PAGE_POOL_MAX_ACTIVE": "2",
            "VUTIDE_PAGE_POOL_PARK_IDLE": "30",
            "VUTIDE_PAGE_POOL_PROBE": "45",
            "VUTIDE_PAGE_POOL_PROBE_WINDOW": "10",
        })
        self.assertEqual((cfg.max_active, cfg.park_idle, cfg.probe_interval, cfg.probe_window),
                         (2, 30.0, 45.0, 10.0))

    def test_invalid_numeric_falls_back(self):
        cfg = PagePoolConfig.from_env(env={
            "VUTIDE_PAGE_POOL": "1",
            "VUTIDE_PAGE_POOL_MAX_ACTIVE": "bogus",
            "VUTIDE_PAGE_POOL_PARK_IDLE": "nan",
        })
        self.assertEqual(cfg.max_active, 3)
        self.assertEqual(cfg.park_idle, 90.0)


class PagePoolPolicyTests(unittest.TestCase):
    def test_disabled_decides_nothing(self):
        policy = PagePoolPolicy(_config(enabled=False))
        stores = {"a": _snap(), "b": _snap()}
        self.assertEqual(policy.decide(100.0, stores), (set(), set()))

    def test_busy_store_never_parked(self):
        policy = PagePoolPolicy(_config(park_idle=10.0))
        stores = {"a": _snap(busy=True)}
        for now in (0.0, 10.0, 200.0):
            to_park, _ = policy.decide(now, stores)
            self.assertNotIn("a", to_park)

    def test_idle_store_parks_after_threshold(self):
        policy = PagePoolPolicy(_config(park_idle=10.0))
        policy.mark_activity("a", 0.0)
        stores = {"a": _snap()}
        self.assertEqual(policy.decide(5.0, stores), (set(), set()))
        self.assertEqual(policy.decide(11.0, stores), ({"a"}, set()))

    def test_not_running_store_not_parked(self):
        policy = PagePoolPolicy(_config(park_idle=1.0))
        stores = {"a": _snap(running=False)}
        self.assertEqual(policy.decide(100.0, stores), (set(), set()))

    def test_unloaded_store_not_parked(self):
        policy = PagePoolPolicy(_config(park_idle=1.0))
        stores = {"a": _snap(loaded=False)}
        self.assertEqual(policy.decide(100.0, stores), (set(), set()))

    def test_obligation_due_wakes_parked_store(self):
        policy = PagePoolPolicy(_config())
        policy.note_parked("a", 0.0)
        stores = {"a": _snap(loaded=False, obligation_due=True)}
        _, to_wake = policy.decide(1.0, stores)
        self.assertIn("a", to_wake)

    def test_probe_interval_wakes_parked_store(self):
        policy = PagePoolPolicy(_config(probe_interval=90.0))
        policy.note_parked("a", 0.0)
        stores = {"a": _snap(loaded=False)}
        self.assertEqual(policy.decide(89.0, stores), (set(), set()))
        _, to_wake = policy.decide(91.0, stores)
        self.assertIn("a", to_wake)

    def test_max_active_cap_parks_longest_idle_first(self):
        policy = PagePoolPolicy(_config(max_active=1, park_idle=1000.0))
        policy.mark_activity("a", 0.0)  # oldest
        policy.mark_activity("b", 50.0)  # newest
        stores = {"a": _snap(), "b": _snap()}
        to_park, _ = policy.decide(60.0, stores)
        # Over the cap of 1: park the longest-idle store.
        self.assertIn("a", to_park)
        self.assertNotIn("b", to_park)

    def test_wake_then_mark_activity_tracks_idle_again(self):
        policy = PagePoolPolicy(_config(park_idle=10.0))
        policy.note_parked("a", 0.0)
        stores = {"a": _snap(loaded=False)}
        _, to_wake = policy.decide(100.0, stores)
        self.assertIn("a", to_wake)
        policy.note_woken("a", 100.0)
        stores = {"a": _snap(loaded=True, busy=False)}
        self.assertEqual(policy.decide(105.0, stores), (set(), set()))
        self.assertEqual(policy.decide(111.0, stores), ({"a"}, set()))

    def test_forget_removes_bookkeeping(self):
        policy = PagePoolPolicy(_config())
        policy.note_parked("a", 0.0)
        policy.forget("a")
        self.assertFalse(policy.parked("a"))
        self.assertEqual(policy.decide(1000.0, {"a": _snap(loaded=False)}), (set(), set()))


if __name__ == "__main__":
    unittest.main()
