# -*- coding: utf-8 -*-
"""积压快照周期采集器测试。"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core import comfort_metrics


class PeriodicCollectorTests(unittest.TestCase):
    def setUp(self):
        comfort_metrics.stop_periodic_collector()
        self.addCleanup(comfort_metrics.stop_periodic_collector)

    def test_start_and_idempotent(self):
        started = comfort_metrics.start_periodic_collector(interval_minutes=30,
                                                           first_delay_seconds=0.05)
        self.assertIsNotNone(started)
        self.assertTrue(started.is_alive())
        # 重复启动被拒：返回 None，不产生第二个线程。
        again = comfort_metrics.start_periodic_collector(interval_minutes=30,
                                                         first_delay_seconds=0.05)
        self.assertIsNone(again)

    def test_loop_invokes_collect(self):
        """采集循环按间隔调用 collect_pending_snapshot。"""
        calls = []
        with mock.patch.object(comfort_metrics, "collect_pending_snapshot",
                               side_effect=lambda: calls.append(1)):
            comfort_metrics.start_periodic_collector(
                interval_minutes=0, first_delay_seconds=0.05)
            import time
            deadline = time.time() + 5
            while len(calls) < 2 and time.time() < deadline:
                time.sleep(0.05)
        self.assertGreaterEqual(len(calls), 2)

    def test_collect_error_does_not_kill_loop(self):
        """单次采集异常不能终止循环。"""
        state = {"n": 0}

        def flaky():
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("boom")

        with mock.patch.object(comfort_metrics, "collect_pending_snapshot",
                               side_effect=flaky):
            comfort_metrics.start_periodic_collector(
                interval_minutes=0, first_delay_seconds=0.05)
            import time
            deadline = time.time() + 5
            while state["n"] < 2 and time.time() < deadline:
                time.sleep(0.05)
        self.assertGreaterEqual(state["n"], 2)


if __name__ == "__main__":
    unittest.main()
