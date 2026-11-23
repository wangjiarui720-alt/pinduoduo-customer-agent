# -*- coding: utf-8 -*-
"""案例池定时巡检：run_pool_check 落盘契约 + 调度幂等/停止。"""
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from core import knowledge_pool_watch as watch


class RunPoolCheckTests(unittest.TestCase):
    def test_writes_payload_with_scanner_injected(self):
        with TemporaryDirectory() as folder:
            out = Path(folder) / "pool.json"
            calls = []

            def fake_scanner():
                calls.append(1)
                return {"total": 3, "breakdown": {"跑题": 1},
                        "bad": [{"id": 9, "shop_id": 1, "title": "x",
                                 "answer": "y", "reason": "跑题"}]}

            payload = watch.run_pool_check(output_path=out, scanner=fake_scanner)
            self.assertEqual(len(calls), 1)
            self.assertEqual(payload["total"], 3)
            self.assertIn("checked_at", payload)
            saved = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(saved["bad"][0]["id"], 9)
            self.assertLessEqual(saved["checked_at"], time.time())

    def test_clean_pool_payload_has_empty_bad(self):
        with TemporaryDirectory() as folder:
            out = Path(folder) / "pool.json"
            payload = watch.run_pool_check(
                output_path=out,
                scanner=lambda: {"total": 10, "breakdown": {}, "bad": []})
            self.assertEqual(payload["bad"], [])


class SchedulerTests(unittest.TestCase):
    @staticmethod
    def _reset_watch():
        # stop_pool_watch 只置位停止标志，不等待退出、不清线程引用；
        # 并行 CPU 竞争下旧线程可能尚未退出，下一个 start 会被幂等
        # 拒绝（is_alive()==True）——等待退出后清引用再进入用例。
        watch.stop_pool_watch()
        deadline = time.time() + 2.0
        while watch._watcher_thread is not None and watch._watcher_thread.is_alive():
            if time.time() > deadline:
                break
            time.sleep(0.01)
        watch._watcher_thread = None

    def setUp(self):
        self._reset_watch()

    def tearDown(self):
        self._reset_watch()

    def test_start_is_idempotent_and_stop_clears(self):
        def slow_scanner():
            time.sleep(0.05)
            return {"total": 0, "breakdown": {}, "bad": []}

        self.assertTrue(watch.start_pool_watch(
            interval_hours=1.0, first_delay_seconds=60.0,
            scanner=slow_scanner))
        # 首扫被 first_delay 挡住，线程存活期间再次启动必须拒绝
        self.assertFalse(watch.start_pool_watch(
            interval_hours=1.0, first_delay_seconds=0.0,
            scanner=slow_scanner))
        watch.stop_pool_watch()
        # 等线程在 stop 点退出后再启动应成功
        deadline = time.time() + 2.0
        while watch._watcher_thread is not None and watch._watcher_thread.is_alive():
            if time.time() > deadline:
                self.fail("watcher thread did not stop in time")
            time.sleep(0.02)
        self.assertTrue(watch.start_pool_watch(
            interval_hours=1.0, first_delay_seconds=60.0,
            scanner=slow_scanner))


if __name__ == "__main__":
    unittest.main()
