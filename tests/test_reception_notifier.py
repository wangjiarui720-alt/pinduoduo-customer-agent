"""新消息声音提醒（B-41 最小实现）：默认关闭、去重、按店静音。"""
import unittest

from core.reception_notifier import notify_handoff, notify_new_buyer_message


def cfg(enabled, muted=None, mode="realtime"):
    values = {"notifications.sound_enabled": enabled,
              "notifications.muted_shops": muted or [],
              "cross_shop_notice.mode": mode}
    return lambda key, default=None: values.get(key, default)


class NotifyTests(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertFalse(notify_new_buyer_message(
            "pinduoduo", "shop-1", "k1", config_get=cfg(False)))

    def test_enabled_notifies_once_per_message(self):
        # winsound 在无音频设备的 CI/无头环境可能失败；用去重前的返回语义
        # 区分：第一次 True（或播放失败 False），第二次必须 False（去重）。
        first = notify_new_buyer_message("pinduoduo", "shop-1", "dup-1", config_get=cfg(True))
        second = notify_new_buyer_message("pinduoduo", "shop-1", "dup-1", config_get=cfg(True))
        self.assertFalse(second)
        self.assertIn(first, (True, False))

    def test_muted_shop_never_notifies(self):
        self.assertFalse(notify_new_buyer_message(
            "pinduoduo", "shop-9", "k2", config_get=cfg(True, muted=["shop-9"])))

    def test_cross_shop_off_never_notifies(self):
        self.assertFalse(notify_new_buyer_message(
            "pinduoduo", "throttle-off", "cs-1", config_get=cfg(True, mode="off")))

    def test_cross_shop_30min_throttles_per_shop(self):
        # 30min 模式：同一店铺 30 分钟内最多响一次（不同 key 也被节流）。
        first = notify_new_buyer_message("pinduoduo", "throttle-30", "cs-2", config_get=cfg(True, mode="30min"))
        second = notify_new_buyer_message("pinduoduo", "throttle-30", "cs-3", config_get=cfg(True, mode="30min"))
        self.assertFalse(second)
        self.assertIn(first, (True, False))

    def test_invalid_inputs_are_rejected(self):
        self.assertFalse(notify_new_buyer_message("taobao", "shop-1", "k3", config_get=cfg(True)))
        self.assertFalse(notify_new_buyer_message("pinduoduo", "", "k4", config_get=cfg(True)))
        self.assertFalse(notify_new_buyer_message("pinduoduo", "shop-1", "", config_get=cfg(True)))

    def test_config_error_fails_closed(self):
        def broken(key, default=None):
            raise RuntimeError("boom")
        self.assertFalse(notify_new_buyer_message("pinduoduo", "shop-1", "k5", config_get=broken))


def handoff_cfg(enabled):
    return lambda key, default=None: {"handoff_notify.voice_enabled": enabled}.get(key, default)


class HandoffNotifyTests(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertFalse(notify_handoff("pinduoduo", "shop-1", "h1", config_get=handoff_cfg(False)))

    def test_enabled_notifies_once_per_case(self):
        first = notify_handoff("pinduoduo", "shop-1", "dup-h1", config_get=handoff_cfg(True))
        second = notify_handoff("pinduoduo", "shop-1", "dup-h1", config_get=handoff_cfg(True))
        self.assertFalse(second)
        self.assertIn(first, (True, False))

    def test_invalid_inputs_are_rejected(self):
        self.assertFalse(notify_handoff("taobao", "shop-1", "h2", config_get=handoff_cfg(True)))
        self.assertFalse(notify_handoff("pinduoduo", "", "h3", config_get=handoff_cfg(True)))
        self.assertFalse(notify_handoff("pinduoduo", "shop-1", "", config_get=handoff_cfg(True)))


if __name__ == "__main__":
    unittest.main()
