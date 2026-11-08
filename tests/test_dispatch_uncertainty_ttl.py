"""抖音掉线修复：发送不确定性有界老化（VUTIDE_DISPATCH_UNVERIFIED_TTL）。

背景：发送未获平台确认时 `_unverified_dispatches` 永不老化，页面重载后
回执永远不来，`_recovery_proof` 永久拒绝自动恢复——店只能人工重开。
本组测试验证：TTL 到期后不确定性解除；未到期仍然阻塞；TTL=0 保持旧行为；
回执恢复仍能按 reservation_id 精确清除。
"""
import os
import unittest
from unittest.mock import patch

from ui.reception_auto_reply import NativeAutoReplyController


def make_controller(entries, *, now=1000.0):
    """绕开 Qt 构造：has_unverified_dispatch/_prune 只触碰这些属性。"""
    controller = NativeAutoReplyController.__new__(NativeAutoReplyController)
    controller._unverified_dispatches = entries
    controller._sends = {}
    controller.clock = lambda: now
    return controller


class DispatchUncertaintyTtlTests(unittest.TestCase):
    def test_fresh_uncertainty_still_blocks(self):
        controller = make_controller({"s1": {"r1": 900.0}}, now=1000.0)
        self.assertTrue(controller.has_unverified_dispatch("s1"))

    def test_aged_uncertainty_clears_and_unblocks(self):
        controller = make_controller({"s1": {"r1": 300.0}}, now=1000.0)
        self.assertFalse(controller.has_unverified_dispatch("s1"))
        self.assertNotIn("s1", controller._unverified_dispatches)

    def test_mixed_entries_keep_fresh_only(self):
        controller = make_controller({"s1": {"old": 0.0, "new": 990.0}}, now=1000.0)
        self.assertTrue(controller.has_unverified_dispatch("s1"))
        self.assertEqual(set(controller._unverified_dispatches["s1"]), {"new"})

    def test_ttl_zero_disables_aging(self):
        with patch.dict(os.environ, {"VUTIDE_DISPATCH_UNVERIFIED_TTL_MINUTES": "0"}):
            controller = make_controller({"s1": {"r1": -100000.0}}, now=1000.0)
            self.assertTrue(controller.has_unverified_dispatch("s1"))
            self.assertIn("r1", controller._unverified_dispatches["s1"])

    def test_ttl_env_override(self):
        with patch.dict(os.environ, {"VUTIDE_DISPATCH_UNVERIFIED_TTL_MINUTES": "1"}):
            controller = make_controller({"s1": {"r1": 920.0}}, now=1000.0)
            # 80 秒 > 60 秒 TTL：解除。
            self.assertFalse(controller.has_unverified_dispatch("s1"))

    def test_invalid_env_falls_back_to_default(self):
        with patch.dict(os.environ, {"VUTIDE_DISPATCH_UNVERIFIED_TTL_MINUTES": "abc"}):
            self.assertEqual(NativeAutoReplyController._dispatch_uncertainty_ttl(), 600.0)
        self.assertEqual(NativeAutoReplyController._dispatch_uncertainty_ttl(), 600.0)

    def test_committed_in_flight_send_still_blocks_immediately(self):
        controller = make_controller({"s1": {}}, now=1000.0)
        controller._sends = {"s1": {"committed": True}}
        self.assertTrue(controller.has_unverified_dispatch("s1"))

    def test_unknown_shop_is_clean(self):
        controller = make_controller({}, now=1000.0)
        self.assertFalse(controller.has_unverified_dispatch("s1"))

    def test_receipt_recovery_discard_compatible(self):
        """回执恢复路径按 reservation_id 精确清除（dict.pop 语义）。"""
        controller = make_controller({"s1": {"r1": 900.0}}, now=1000.0)
        controller._unverified_dispatches.get("s1", {}).pop("r1", None)
        self.assertFalse(controller.has_unverified_dispatch("s1"))
        # 对不存在条目的 pop 不抛错。
        controller._unverified_dispatches.get("s2", {}).pop("r9", None)


if __name__ == "__main__":
    unittest.main()
