# -*- coding: utf-8 -*-
"""Offline shell regression: real Fluent navigation, inert business views.

2026-11-22 三模块精简后导航契约：一级菜单仅
基础配置 / 数据概览 / 店铺管理 / 内容导入 / 自主学习 / 套餐购买 / 我的订单
+ 设置（底部）+ 轻项（算力消耗明细/邀请有奖/联系我们）+ 更多菜单兜底。
"""
import gc
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import (pyqtSignal, QRect, QElapsedTimer, QCoreApplication,
                          QEvent, QTimer)
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QStackedWidget, QWidget
from PyQt6.QtTest import QTest

from ui.main_ui import MainWindow, VutideTitleBar
from ui.theme import APP_QSS


class _View(QFrame):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent)
        self.setObjectName(type(self).__name__)
        self.options = kwargs

    def _sync_is_busy(self):
        return False


class _Monitor(_View):
    def set_log_panel(self, panel):
        self.log_panel = panel

    def _open_manual_review_dialog(self):
        self.review_calls = getattr(self, "review_calls", 0) + 1


class _Reception(_View):
    tool_requested = pyqtSignal(str)

    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.workers = []
        self.status = QLabel(self)
        self.pause_native_auto = Mock()
        self.pause_native_scope = Mock()
        self.dispose = Mock(return_value=True)


class _ShopManager(_View):
    activate_reception = pyqtSignal()

    def __init__(self, reception, parent=None):
        super().__init__(parent)
        self.reception = reception
        self.dispose = Mock()
        self.select_current_shop = Mock()


class _ShopSettings(_View):
    changed = pyqtSignal(str, str)

    def __init__(self, reception, parent=None):
        super().__init__(parent)
        self.reception = reception
        self.select_current_shop = Mock()


class _Dashboard(_View):
    enter_reception = pyqtSignal()
    open_shop = pyqtSignal(str)
    open_pending_reviews = pyqtSignal()

    def __init__(self, reception=None, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.reception = reception


class _Help(_View):
    return_requested = pyqtSignal()


_FAKES = {
    "ui.auto_reply_ui": ("AutoReplyUI", _Monitor),
    "ui.log_ui": ("LogUI", None),
    "ui.setting_ui": ("SettingUI", None),
    "ui.Knowledge_ui": ("KnowledgeUI", None),
    "ui.chat_learning_ui": ("ChatLearningUI", None),
    "ui.native_reception": ("NativeReceptionUI", _Reception),
    "ui.reception_shop_manager": ("ReceptionShopManagerUI", _ShopManager),
    "ui.reception_shop_settings": ("ReceptionShopSettingsUI", _ShopSettings),
    "ui.reception_dashboard": ("ReceptionDashboard", _Dashboard),
    "ui.reception_help": ("ReceptionHelpUI", _Help),
    # 会员页与 OneDesk 轻页在壳测试中 stub，避免真实 quota_client 初始化。
    "ui.membership_plans": ("MembershipPlansView", None),
    "ui.membership_orders": ("MembershipOrdersView", None),
    "ui.onedesk_light_pages": ("PowerUsageView,InviteRewardView,ContactUsView", None),
}


class DutyBannerTests(unittest.TestCase):
    def test_titlebar_hides_stale_duty_banner_on_invalid_counts(self):
        titlebar = Mock()
        now = datetime.now(timezone.utc)
        status = {"host_state": "running", "updated_at_utc": now.isoformat()}
        with patch("builtins.open"), patch("ui.main_ui.json.load") as load:
            for ready, total in ((2, 1), (True, 2), ("1", 2), (None, 2)):
                with self.subTest(ready=ready, total=total):
                    load.return_value = {**status, "fleet": {"ready": ready, "total": total}}
                    VutideTitleBar._refresh_health(titlebar)
                    titlebar._refresh_banner.assert_called_with(0, 0, "")
            good = {**status, "fleet": {"ready": 1, "total": 2, "phase": "RUNNING"}}
            for invalid in ({"host_state": "closing"},
                            {"updated_at_utc": (now - timedelta(minutes=1)).isoformat()}):
                load.return_value = {**good, **invalid}
                VutideTitleBar._refresh_health(titlebar)
                titlebar._refresh_banner.assert_called_with(0, 0, "")
            load.return_value = good
            VutideTitleBar._refresh_health(titlebar)
            titlebar._refresh_banner.assert_called_with(1, 2, "RUNNING")


class MainNavigationTests(unittest.TestCase):
    retained_windows = []  # 见 tearDown：窗口不做 deleteLater，由进程退出统一回收

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_until(self, predicate):
        elapsed = QElapsedTimer()
        elapsed.start()
        while not predicate() and elapsed.elapsed() < 3000:
            QTest.qWait(20)
        self.assertTrue(predicate(), "Qt startup did not finish within 3 seconds")

    def setUp(self):
        quota = Mock()
        quota.snapshot.return_value = {}
        quota.logged_in.return_value = False
        quota.orders.return_value = []
        quota_patch = patch("core.quota_client.quota_client", return_value=quota)
        quota_patch.start()
        self.addCleanup(quota_patch.stop)
        modules = {}
        for module_name, (class_name, cls) in _FAKES.items():
            module = types.ModuleType(module_name)
            for name in class_name.split(","):
                setattr(module, name, cls or type(name, (_View,), {}))
            modules[module_name] = module
        # Keep this shell test independent of live store/config initialization.
        factory_module = types.ModuleType("ui.reception_store_factory")
        self.store_factory = Mock(side_effect=AssertionError("unexpected store runtime creation"))
        factory_module.create_store_reception_bundle = self.store_factory
        modules["ui.reception_store_factory"] = factory_module
        self.module_patch = patch.dict(sys.modules, modules)
        self.module_patch.start()
        with patch("ui.main_ui.QTimer.singleShot"), patch.object(MainWindow, "initWindow", lambda target: target.resize(1280, 800)):
            self.window = MainWindow()
        self.assertTrue(all(not button.isEnabled() for button in self.window.titleBar.shortcut_buttons.values()))
        self.assertFalse(self.window.titleBar.more_button.isEnabled())
        self.window.lazy_load_views()
        self.assertIs(self.window.native_reception_view.options["store_runtime_factory"], self.store_factory)
        self.store_factory.assert_not_called()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        # 先停掉窗口内的所有定时器：残留的 singleShot 会在下一个用例的
        # processEvents 里回调已销毁对象，导致 Qt 直接 fail-fast 崩溃。
        for timer in self.window.findChildren(QTimer):
            timer.stop()
        module = types.ModuleType("ui.auto_reply.manager")
        module.auto_reply_manager = Mock()
        with patch.dict(sys.modules, {"ui.auto_reply.manager": module}):
            self.window.native_reception_view.workers = []
            self.window.native_reception_view.dispose.return_value = True
            self.window.close()
        self.window.hide()
        self.app.processEvents()
        self.module_patch.stop()
        # 刻意不 deleteLater：销毁带主题/毛玻璃效果的顶层窗口后，同一进程里
        # 再 show() 新窗口会让 Qt fail-fast 崩溃（0xC0000409）。
        type(self).retained_windows.append(self.window)
        self.window = None
        gc.collect()

    # ---------- 三模块导航契约 ----------
    def test_three_core_modules_and_operational_pages_are_reachable(self):
        window = self.window
        self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
        self.assertIs(window.monitor_view.options["automatic_restore"], False)
        self.assertIs(window.native_reception_view.options["enable_cache_observer"], True)
        self.assertIs(window.native_reception_view.options["import_legacy"], False)
        self.assertTrue(window.monitor_view.isHidden())
        self.assertIsNone(getattr(window, "user_manager_view", None))
        self.assertIsNotNone(window.reception_shop_manager_view)
        # 三个核心模块入口 + 运营页全部在一级导航面板里。
        for attr in ("reception_shop_settings_view", "reception_dashboard_view",
                     "reception_shop_manager_view", "knowledge_view",
                     "chat_learning_view", "membership_plans_view",
                     "membership_orders_view", "settingInterface"):
            page = getattr(window, attr)
            self.assertIn(page.objectName(), window.navigationInterface.panel.items,
                          page.objectName())
            window.navigationInterface.widget(page.objectName()).click()
            self.assertIs(window.stackedWidget.currentWidget(), page)

    def test_removed_module_pages_no_longer_exist(self):
        window = self.window
        for name in ("reply_quality_view", "reception_strategy_editor_view",
                     "reception_pacing_view", "auto_reply_policy_view",
                     "learning_workspace_view", "customer_workspace_view",
                     "keyword_manager_view", "review_recovery_view",
                     "compensation_policy_view", "manual_view"):
            self.assertFalse(hasattr(window, name), name)
            self.assertNotIn(name, window.titleBar.more_actions)

    def test_removed_modules_import_cleanly_absent(self):
        window = self.window
        for attr in ("reception_pacing_view", "reply_quality_view",
                     "learning_workspace_view", "auto_reply_policy_view"):
            self.assertIsNone(getattr(window, attr, None))
        self.store_factory.assert_not_called()

    # ---------- 路由工具 ----------
    def test_open_tool_routes_to_core_pages(self):
        window = self.window
        targets = {"settings": window.settingInterface,
                   "shop_settings": window.reception_shop_settings_view,
                   "knowledge": window.knowledge_view,
                   "learning": window.chat_learning_view,
                   "ai_management": window.reception_shop_manager_view}
        for key, page in targets.items():
            self.assertTrue(window.open_tool(key))
            self.assertIs(window.stackedWidget.currentWidget(), page)
        with patch.object(window, "showQRCode") as qr:
            self.assertTrue(window.open_tool("contact"))
            qr.assert_called_once_with()
        self.assertFalse(window.open_tool("unrecognized"))
        self.assertFalse(window.open_tool("strategy_editor"))

    def test_pending_reviews_uses_manual_review_dialog(self):
        window = self.window
        before = window.stackedWidget.currentWidget()
        self.assertTrue(window.open_tool("pending_reviews"))
        self.assertEqual(window.monitor_view.review_calls, 1)
        self.assertIs(window.stackedWidget.currentWidget(), before)

    def test_reception_tool_requests_follow_new_routes(self):
        window = self.window
        for key, page in {"ai_settings": window.reception_shop_settings_view,
                          "ai_management": window.reception_shop_manager_view,
                          "knowledge": window.knowledge_view,
                          "settings": window.settingInterface}.items():
            window.native_reception_view.tool_requested.emit(key)
            self.assertIs(window.stackedWidget.currentWidget(), page)
        window.native_reception_view.pause_native_auto.assert_not_called()
        window.native_reception_view.pause_native_scope.assert_not_called()
        window.reception_shop_settings_view.changed.emit("douyin", "official-shop-a")
        window.native_reception_view.pause_native_scope.assert_called_once_with("douyin", "official-shop-a")

    def test_header_section_tracks_routes_without_triggering_business_actions(self):
        window = self.window
        for page, key in ((window.knowledge_view, "ai_management"),
                          (window.reception_shop_manager_view, "ai_management"),
                          (window.settingInterface, "settings"),
                          (window.native_reception_view, None)):
            window.switchTo(page)
            self.app.processEvents()
            active = [name for name, button in window.titleBar.shortcut_buttons.items()
                      if button.property("shellActive")]
            self.assertEqual(active, [] if key is None else [key])
        window.native_reception_view.pause_native_auto.assert_not_called()
        window.native_reception_view.pause_native_scope.assert_not_called()

    def test_more_menu_only_lists_registered_pages(self):
        window = self.window
        actions = window.titleBar.more_actions
        self.assertNotIn(window.monitor_view.objectName(), actions)
        self.assertIn("店铺管理", [action.text() for action in actions.values()])
        self.assertTrue(window.titleBar.more_button.isVisibleTo(window.titleBar))

    # ---------- 仪表盘与接待联动 ----------
    def test_dashboard_shop_opens_only_after_current_navigation_reaches_reception(self):
        window = QWidget()
        self.addCleanup(window.deleteLater)
        window.stackedWidget = QStackedWidget(window)
        dashboard = QFrame()
        reception = QFrame()
        reception.open_session = Mock()
        window.native_reception_view = reception
        window._return_to_reception_chat = types.MethodType(MainWindow._return_to_reception_chat, window)
        reception.pages = QStackedWidget(reception)
        chat, wizard = QWidget(), QWidget()
        reception.pages.addWidget(chat)
        reception.pages.addWidget(wizard)
        reception.pages.setCurrentWidget(wizard)
        reception._embedded_shop_setup = {"dialog": wizard}
        reception._defer_embedded_shop_setup = Mock(
            side_effect=lambda _state: reception.pages.setCurrentWidget(chat))
        window.stackedWidget.addWidget(dashboard)
        window.stackedWidget.addWidget(reception)
        window._navigation_sequence = 0

        def switch_to(target):
            window._navigation_sequence += 1
            window.stackedWidget.setCurrentWidget(target)

        window.switchTo = switch_to
        MainWindow._open_dashboard_shop(window, "shop-1")
        reception._defer_embedded_shop_setup.assert_called_once_with(reception._embedded_shop_setup)
        self.assertIs(reception.pages.currentWidget(), chat)
        reception.open_session.assert_called_once_with("shop-1")

        def interrupted_switch(target):
            switch_to(target)
            switch_to(dashboard)
            switch_to(reception)

        window.switchTo = interrupted_switch
        MainWindow._open_dashboard_shop(window, "shop-2")
        reception.open_session.assert_called_once_with("shop-1")

    # ---------- 布局与启动 ----------
    def test_compact_labels_fit_and_header_does_not_cover_content(self):
        window = self.window
        window.switchTo(window.knowledge_view)
        self.app.processEvents()
        self.assertEqual(window.titleBar.height(), 75)
        self.assertEqual(window.titleBar.geometry().x(), 0)
        self.assertEqual(window.titleBar.width(), window.width())
        self.assertFalse(window.navigationInterface.isVisible())
        self.assertGreaterEqual(window.stackedWidget.y(), 75)
        self.assertFalse(hasattr(window, "_sidebar_background"))
        self.assertFalse(hasattr(window, "_workbench_background"))
        self.assertIn(APP_QSS, window.styleSheet())

    def test_reference_window_size_is_normal_centered_and_fits_available_screen(self):
        window = self.window
        for area in (QRect(0, 0, 1920, 1040), QRect(0, 0, 1280, 680), QRect(-1920, 0, 1920, 1040)):
            with self.subTest(area=area):
                screen = Mock()
                screen.availableGeometry.return_value = area
                with patch.object(window, "screen", return_value=screen):
                    MainWindow.initWindow(window)
                self.app.processEvents()
                self.assertFalse(window.isMaximized())
                self.assertEqual(window.width(), min(1480, area.width()))
                self.assertEqual(window.height(), min(768, area.height()))
                self.assertEqual(window.minimumWidth(), min(960, area.width()))
                self.assertEqual(window.minimumHeight(), min(600, area.height()))
                self.assertEqual(window.x(), area.x() + (area.width() - window.width()) // 2)
                self.assertEqual(window.y(), area.y() + (area.height() - window.height()) // 2)

    def test_delayed_startup_does_not_replace_selected_configuration_page(self):
        window = self.window
        window.switchTo(window.knowledge_view)
        window._show_initial_reception()
        QTest.qWait(600)
        self.assertIs(window.stackedWidget.currentWidget(), window.knowledge_view)
        self.assertTrue(window.navigationInterface.isHidden())
        window.native_reception_view.pause_native_auto.assert_not_called()

    def test_close_waits_for_draft_before_pausing_and_defers_disposal(self):
        reception = self.window.native_reception_view
        event = Mock()
        reception.workers = [Mock(isRunning=Mock(return_value=True))]
        self.window.closeEvent(event)
        reception.pause_native_auto.assert_not_called()
        reception.dispose.assert_not_called()
        event.ignore.assert_called_once_with()
        event.accept.assert_not_called()
        reception.workers = []
        reception.dispose.return_value = False
        event = Mock()
        self.window.closeEvent(event)
        reception.pause_native_auto.assert_called_once_with()
        event.ignore.assert_called_once_with()
        event.accept.assert_not_called()

    def test_real_constructor_sizes_window_and_loads_pages_without_manual_call(self):
        startup = MainWindow()
        try:
            available = startup.screen().availableGeometry()
            self.assertEqual(startup.width(), min(1480, available.width()))
            self.assertEqual(startup.height(), min(768, available.height()))
            self.assertIsNone(startup.native_reception_view)
            self.assertIn("正在加载", startup._startup_status.text())
            self.assertTrue(startup._startup_timer.isActive())
            self.wait_until(lambda: startup._views_loaded or startup._views_failed)
            self.assertTrue(startup._views_loaded)
            self.assertFalse(startup._views_failed)
            native = startup.native_reception_view
            self.assertIs(startup.stackedWidget.currentWidget(), native)
            self.assertTrue(native.isVisible())
            self.assertGreater(native.width(), 0)
            self.assertGreater(native.height(), 0)
            count = startup.stackedWidget.count()
            startup.lazy_load_views()
            self.assertIs(startup.native_reception_view, native)
            self.assertEqual(startup.stackedWidget.count(), count)
        finally:
            module = types.ModuleType("ui.auto_reply.manager")
            module.auto_reply_manager = Mock()
            with patch.dict(sys.modules, {"ui.auto_reply.manager": module}):
                startup.close()
            startup.hide()
            self.app.processEvents()
            type(self).retained_windows.append(startup)
            startup = None
            gc.collect()

    def test_page_load_failure_displays_error_and_does_not_repeat_partial_startup(self):
        with patch.object(MainWindow, "_load_views", side_effect=RuntimeError("synthetic startup failure")) as load:
            startup = MainWindow()
            try:
                self.wait_until(lambda: startup._views_loaded or startup._views_failed)
                self.assertTrue(startup._views_failed)
                self.assertIn("页面加载未完成", startup._startup_status.text())
                self.assertIs(startup.stackedWidget.currentWidget(), startup._startup_page)
                startup.lazy_load_views()
                load.assert_called_once_with()
            finally:
                module = types.ModuleType("ui.auto_reply.manager")
                module.auto_reply_manager = Mock()
                with patch.dict(sys.modules, {"ui.auto_reply.manager": module}):
                    startup.close()
                startup.deleteLater()
                QCoreApplication.sendPostedEvents(startup, QEvent.Type.DeferredDelete)
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
