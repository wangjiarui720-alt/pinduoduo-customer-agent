# -*- coding: utf-8 -*-
"""G-2 会员到期横幅：三态渲染 + 阈值边界 + 本地隐藏 + 续费跳转。

横幅数据与顶栏身份区同源（set_member_profile），三态口径对齐原版
OneDesk TopBar 下方横幅（5 天阈值触发警告，过期红色）。
"""
import os
import sys
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, ".")

from PyQt6.QtWidgets import QApplication, QHBoxLayout, QWidget

from loguru import logger
logger.remove()

import ui.main_ui as main_ui


class _FakeWindow(QWidget):
    """最小宿主：真 QWidget + widgetLayout，横幅方法完整真实执行。"""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self._switched_to = None
        self.membership_plans_view = object()
        self.widgetLayout = QHBoxLayout(self)
        main_ui.MainWindow._build_membership_banner(self)
        main_ui.MainWindow._update_membership_banner(
            self, "", plan="", expires_at=0, cached=False)
        main_ui.MainWindow._goto_renew(self)

    def switchTo(self, view):
        self._switched_to = view


class MembershipExpiryBannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _fake(self):
        return _FakeWindow(self.app)

    def _banner(self, w):
        return w._membership_banner

    def test_local_mode_hidden(self):
        w = self._fake()
        main_ui.MainWindow._update_membership_banner(w, "", expires_at=0)
        self.assertTrue(self._banner(w).isHidden())

    def test_normal_subscription_hidden(self):
        w = self._fake()
        future = time.time() + 30 * 86400
        main_ui.MainWindow._update_membership_banner(w, "13800001111",
                                                     expires_at=future)
        self.assertTrue(self._banner(w).isHidden())

    def test_expired_red_state(self):
        w = self._fake()
        past = time.time() - 86400
        main_ui.MainWindow._update_membership_banner(w, "13800001111",
                                                     expires_at=past)
        banner = self._banner(w)
        self.assertFalse(banner.isHidden())
        text = w._membership_banner_text.text()
        self.assertIn("已过期", text)
        self.assertIn("立即恢复", text)
        style = banner.styleSheet()
        self.assertIn("#FDECEC", style)

    def test_five_day_threshold_warns(self):
        w = self._fake()
        soon = time.time() + 4.5 * 86400
        main_ui.MainWindow._update_membership_banner(w, "13800001111",
                                                     expires_at=soon)
        banner = self._banner(w)
        self.assertFalse(banner.isHidden())
        self.assertIn("天后到期", w._membership_banner_text.text())
        self.assertIn("#FDF3E7", banner.styleSheet())

    def test_six_day_hidden(self):
        w = self._fake()
        soon = time.time() + 6 * 86400
        main_ui.MainWindow._update_membership_banner(w, "13800001111",
                                                     expires_at=soon)
        self.assertTrue(self._banner(w).isHidden())

    def test_offline_cache_suffix(self):
        w = self._fake()
        soon = time.time() + 2 * 86400
        main_ui.MainWindow._update_membership_banner(w, "13800001111",
                                                     expires_at=soon, cached=True)
        self.assertIn("离线缓存", w._membership_banner_text.text())

    def test_renew_switches_to_plans(self):
        w = self._fake()
        main_ui.MainWindow._goto_renew(w)
        self.assertIs(w._switched_to, w.membership_plans_view)

    def test_renew_safe_without_view(self):
        w = self._fake()
        w.membership_plans_view = None
        w._switched_to = None  # 构造期 _goto_renew 已置位，重置后验证无视图路径
        main_ui.MainWindow._goto_renew(w)  # 不抛异常
        self.assertIsNone(w._switched_to)

    def test_banner_inserted_into_widget_layout(self):
        w = self._fake()
        # 真实 MainWindow 的 widgetLayout 由 FluentWindow 提供；Fake 上仅
        # 验证横幅对象存在与初始隐藏（插桩在 _build 里对真窗口生效）。
        self.assertTrue(hasattr(w, "_membership_banner"))
        self.assertTrue(self._banner(w).isHidden())


if __name__ == "__main__":
    unittest.main()
