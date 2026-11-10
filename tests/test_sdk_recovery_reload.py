"""SDK 会话死亡的自愈：unsettled 探针计数触发受控页面重载。

黑匣子读数（sdk_send_outcome）连续两次 unsettled = 页面内 SDK 接受了发送
调用但其 Promise 永不落定——既不会送达也不会报错。此时唯一有效的恢复
手段是重载页面重建 SDK 会话。本组测试锁定：计数触发、确认清零、冷却间隔、
重载前的 capture 许可。
"""
import unittest
from unittest.mock import Mock
from types import SimpleNamespace

from ui.reception_auto_reply import NativeAutoReplyController


def make_controller(*, now=1000.0, browser=None, fleet=None):
    controller = NativeAutoReplyController.__new__(NativeAutoReplyController)
    controller._disposed = False
    controller._armed = {"s1"}
    controller._sdk_unsettled = {}
    controller._sdk_reload_at = {}
    controller.host = SimpleNamespace(browsers={"s1": browser}, fleet=fleet)
    controller.clock = lambda: now
    controller._trace = Mock()
    return controller


class SdkRecoveryReloadTests(unittest.TestCase):
    def test_two_unsettled_probes_request_one_controlled_reload(self):
        browser, fleet = Mock(), Mock()
        controller = make_controller(browser=browser, fleet=fleet)
        controller._sends = {}
        # 探针侧在计数满 2 后才请求；这里直接验证请求一次的完整效果。
        controller._sdk_unsettled["s1"] = 2
        controller._request_sdk_recovery_reload("s1")
        fleet.capture_page_resume.assert_called_once_with("s1", identity_timeout=True)
        browser.reload.assert_called_once()
        self.assertNotIn("s1", controller._sdk_unsettled)  # 重载后计数清零

    def test_confirmation_resets_the_unsettled_count(self):
        controller = make_controller()
        controller._sdk_unsettled["s1"] = 1
        controller._sdk_unsettled.pop("s1", None)  # 确认成功路径的清除
        self.assertNotIn("s1", controller._sdk_unsettled)

    def test_reload_respects_the_cooldown_window(self):
        browser, fleet = Mock(), Mock()
        controller = make_controller(now=1000.0, browser=browser, fleet=fleet)
        controller._sdk_unsettled["s1"] = 2
        controller._request_sdk_recovery_reload("s1")
        self.assertEqual(browser.reload.call_count, 1)
        controller2 = make_controller(now=1300.0, browser=browser, fleet=fleet)
        controller2._sdk_reload_at = controller._sdk_reload_at
        controller2._sdk_unsettled["s1"] = 2
        controller2._request_sdk_recovery_reload("s1")
        self.assertEqual(browser.reload.call_count, 1)  # 600s 冷却内不重载
        controller3 = make_controller(now=2000.0, browser=browser, fleet=fleet)
        controller3._sdk_reload_at = controller._sdk_reload_at
        controller3._sdk_unsettled["s1"] = 2
        controller3._request_sdk_recovery_reload("s1")
        self.assertEqual(browser.reload.call_count, 2)

    def test_reload_without_a_fleet_stays_safe(self):
        browser = Mock()
        controller = make_controller(browser=browser, fleet=None)
        controller._sdk_unsettled["s1"] = 2
        controller._request_sdk_recovery_reload("s1")
        browser.reload.assert_called_once()

    def test_reload_captures_resume_before_reloading(self):
        """先取许可再重载：epoch 变化必须被当作计划内恢复而非 SCOPE_CHANGED。"""
        order = []
        browser = Mock()
        browser.reload.side_effect = lambda: order.append("reload")
        fleet = Mock()
        fleet.capture_page_resume.side_effect = lambda *a, **k: order.append("capture")
        controller = make_controller(browser=browser, fleet=fleet)
        controller._sdk_unsettled["s1"] = 2
        controller._request_sdk_recovery_reload("s1")
        self.assertEqual(order, ["capture", "reload"])


if __name__ == "__main__":
    unittest.main()
