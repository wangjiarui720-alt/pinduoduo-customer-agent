"""超时未回复巡查：fleet 快照→落盘行 与 watchdog 行校验。"""
import json
import sys
import unittest
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.reception_watchdog import sweep_once
from ui.reception_pending import _watchdog_ok


def fleet_json(stores, updated_at=1794400000.0):
    return json.dumps({"host_state": "running", "stores": stores,
                       "updated_at_utc": datetime.fromtimestamp(updated_at, timezone.utc).isoformat()},
                      ensure_ascii=False)


def douyin_store(alias, pending):
    return {"alias": alias, "platform": "douyin",
            "runtime": {"phase": "RUNNING", "pending_replies": pending}}


class WatchdogSweepTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.fleet = Path(self._tmp.name) / "fleet.json"
        self.out = Path(self._tmp.name) / "watchdog.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def test_writes_cross_platform_counts_without_private_data(self):
        self.fleet.write_text(fleet_json([
            douyin_store("shop-1", {"phase": "PARTIAL", "candidate_count": 1,
                "watchdog_sample_count": 1, "watchdog": [{"c": "private-id", "h": "private-text"}]}),
            douyin_store("shop-6", {"phase": "READY", "candidate_count": 0, "queued_total": 600}),
            {"alias": "shop-2", "platform": "pinduoduo", "obligations": {"open": 0,
                "in_flight": 0, "needs_human": 1}, "runtime": {"queued": 2,
                "pending_replies": {"phase": "SOURCE_MANAGED", "coverage": "PANEL_FIRST_PAGE", "candidate_count": 5}}},
            {"alias": "shop-3", "platform": "kuaishou", "runtime": {"pending_replies": {"phase": "UNSUPPORTED"}}},
        ]), encoding="utf-8")
        self.assertEqual(sweep_once(self.fleet, self.out, now=1794400000.0), 3)
        text = self.out.read_text(encoding="utf-8")
        rows = [json.loads(line) for line in text.splitlines()]
        self.assertEqual([row["alias"] for row in rows], ["shop-1", "shop-2", "shop-3"])
        self.assertEqual(rows[0]["watchdog_sample_count"], 1)
        self.assertEqual((rows[1]["queued"], rows[1]["candidates"], rows[1]["obligations"]["needs_human"]), (2, 5, 1))
        self.assertIsNone(rows[2]["candidates"])
        self.assertNotIn("private-", text)

    def test_silent_when_nothing_pending(self):
        self.fleet.write_text(fleet_json([
            douyin_store("shop-1", {"phase": "READY", "candidate_count": 0, "queued_total": 0,
                "system_tail_unverified": 0, "watchdog": []}),
        ]), encoding="utf-8")
        self.assertEqual(sweep_once(self.fleet, self.out, now=1794400000.0), 0)
        self.assertFalse(self.out.exists())

    def test_missing_fleet_file_is_quiet(self):
        self.assertEqual(sweep_once(Path(self._tmp.name) / "nope.json", self.out), 0)

    def test_appends_across_sweeps(self):
        stores = [
            douyin_store("shop-3", {"phase": "PARTIAL", "candidate_count": 2, "queued_total": 1,
                "system_tail_unverified": 2, "watchdog": []})]
        self.fleet.write_text(fleet_json(stores, updated_at=1.0), encoding="utf-8")
        sweep_once(self.fleet, self.out, now=1.0)
        self.fleet.write_text(fleet_json(stores, updated_at=181.0), encoding="utf-8")
        sweep_once(self.fleet, self.out, now=181.0)
        self.assertEqual(len(self.out.read_text(encoding="utf-8").splitlines()), 2)

    def test_frozen_snapshot_is_not_reported_as_current_work(self):
        store = douyin_store("shop-1", {"phase": "READY", "candidate_count": 1,
                                      "coverage": "LOADED_CACHE"})
        store["runtime"].update(queued=2, in_flight=True)
        store["obligations"] = {"open": 1, "in_flight": 1, "needs_human": 0}
        original = fleet_json([store], updated_at=1000)
        self.fleet.write_text(original, encoding="utf-8")
        self.assertEqual(sweep_once(self.fleet, self.out, now=1001), 1)
        self.assertEqual(sweep_once(self.fleet, self.out, now=1180), 1)
        fresh, stale = map(json.loads, self.out.read_text(encoding="utf-8").splitlines())
        self.assertEqual((fresh["snapshot_state"], fresh["candidates"]), ("fresh", 1))
        self.assertEqual((stale["snapshot_state"], stale["phase"]), ("stale", "UNVERIFIED"))
        self.assertEqual(stale["snapshot_age_seconds"], 180)
        for key in ("candidates", "queued", "dispatch_active", "obligations",
                    "watchdog_sample_count", "stuck_sample_count", "coverage"):
            self.assertIsNone(stale[key], key)
        self.assertEqual(self.fleet.read_text(encoding="utf-8"), original)

    def test_stale_zero_snapshot_still_reports_unknown(self):
        self.fleet.write_text(fleet_json([
            douyin_store("shop-1", {"phase": "READY", "candidate_count": 0})], updated_at=1000),
            encoding="utf-8")
        self.assertEqual(sweep_once(self.fleet, self.out, now=1001), 0)
        self.assertEqual(sweep_once(self.fleet, self.out, now=1180), 1)
        row = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(row["snapshot_state"], "stale")
        self.assertIsNone(row["candidates"])

    def test_snapshot_timestamp_must_be_verified_and_not_from_future(self):
        for stamp in (None, "not-a-date", "1970-01-01T00:16:40", 1000, True,
                      "1970-01-01T00:16:46+00:00"):
            with self.subTest(stamp=stamp):
                raw = json.loads(fleet_json([
                    douyin_store("shop-1", {"phase": "READY", "candidate_count": 3})]))
                raw["updated_at_utc"] = stamp
                self.fleet.write_text(json.dumps(raw), encoding="utf-8")
                self.assertEqual(sweep_once(self.fleet, self.out, now=1000), 1)
                row = json.loads(self.out.read_text(encoding="utf-8").splitlines()[-1])
                self.assertIn(row["snapshot_state"], {"unverified", "clock_unverified"})
                self.assertIsNone(row["candidates"])
                self.assertEqual(row["phase"], "UNVERIFIED")

    def test_timestamp_age_boundary_and_small_clock_skew(self):
        for stamp, state in ((910, "fresh"), (909.999, "stale"), (1005, "fresh")):
            with self.subTest(stamp=stamp):
                self.fleet.write_text(fleet_json([
                    douyin_store("shop-1", {"phase": "READY", "candidate_count": 1})], updated_at=stamp),
                    encoding="utf-8")
                sweep_once(self.fleet, self.out, now=1000)
                row = json.loads(self.out.read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual(row["snapshot_state"], state)
                self.assertGreaterEqual(row["snapshot_age_seconds"], 0)


class WatchdogRowValidationTests(unittest.TestCase):
    def test_accepts_bounded_shape_rows(self):
        self.assertTrue(_watchdog_ok([{"c": "conv12345678901", "r": "1", "t": "1000", "h": "什么时候发货"}]))
        self.assertTrue(_watchdog_ok([]))

    def test_stuck_rows_are_bounded_flags_only(self):
        from ui.reception_pending import _stuck_ok
        self.assertTrue(_stuck_ok([{"c": "conv12345678901", "s": "closed"}, {"c": "conv2", "s": "chatting"}]))
        self.assertTrue(_stuck_ok([]))
        self.assertFalse(_stuck_ok([{"c": "conv", "s": "closed", "h": "x"}]))  # 多键
        self.assertFalse(_stuck_ok([{"c": "conv", "s": "evil"}]))  # 非法标记
        self.assertFalse(_stuck_ok([{"c": "", "s": "closed"}]))  # 空前缀
        self.assertFalse(_stuck_ok([{"c": "c" * 17, "s": "closed"}]))  # 超长
        self.assertFalse(_stuck_ok([{"c": "conv", "s": "closed"}] * 17))  # 超上限

    def test_rejects_oversized_or_foreign_shapes(self):
        self.assertFalse(_watchdog_ok([{"c": "c" * 17, "r": "1", "t": "1000", "h": "h"}]))  # 会话前缀过长
        self.assertFalse(_watchdog_ok([{"c": "c", "r": "1", "t": "1000", "h": "字" * 25}]))  # 内容头过长
        self.assertFalse(_watchdog_ok([{"c": "c", "r": "1", "t": "1000"}]))  # 缺键
        self.assertFalse(_watchdog_ok([{"c": "c", "r": "1", "t": "1000", "h": "h", "x": 1}]))  # 多键
        self.assertFalse(_watchdog_ok([{"c": 1, "r": "1", "t": "1000", "h": "h"}]))  # 非字符串
        self.assertFalse(_watchdog_ok([{"c": "c", "r": "1", "t": "1000", "h": "h"}] * 9))  # 超上限


if __name__ == "__main__":
    unittest.main()
