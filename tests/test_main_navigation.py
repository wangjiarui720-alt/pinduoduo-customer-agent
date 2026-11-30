"""Offline shell regression: real Fluent navigation, inert business views."""
import gc
import os
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import (
    pyqtSignal, QRect, QElapsedTimer, QCoreApplication, QEvent, QTimer,
)
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QStackedWidget, QWidget
from PyQt6.QtTest import QTest
from qfluentwidgets import NavigationTreeWidget

from ui.main_ui import MainWindow, VutideTitleBar
from ui.theme import APP_QSS


class _View(QFrame):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent)
        self.setObjectName(type(self).__name__)
        self.options = kwargs

    def _sync_is_busy(self):
        return False


class _Manual(_View):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.setObjectName("ManualPage")
        self.back_btn = QPushButton("返回聊天", self)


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
        self.registry = types.SimpleNamespace(list_sessions=lambda: [])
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


class _StrategyEditor(_View):
    rules_changed = pyqtSignal()

    def __init__(self, reception, parent=None):
        super().__init__(parent)
        self.reception = reception
        self.show_shop_rules = Mock()


class _ShopSettings(_View):
    changed = pyqtSignal(str, str)

    def __init__(self, reception, parent=None):
        super().__init__(parent)
        self.reception = reception
        self.select_current_shop = Mock()


_FAKES = {
    "ui.auto_reply_ui": ("AutoReplyUI", _Monitor),
    "ui.keyword_ui": ("KeywordManagerWidget", None),
    "ui.user_ui": ("UserManagerWidget", None),
    "ui.log_ui": ("LogUI", None),
    "ui.setting_ui": ("SettingUI", None),
    "ui.Knowledge_ui": ("KnowledgeUI", None),
    "ui.chat_learning_ui": ("ChatLearningUI", None),
    "ui.customer_workspace": ("CustomerWorkspaceUI", None),
    "ui.learning_workspace": ("LearningWorkspaceUI", None),
    "ui.native_reception": ("NativeReceptionUI", _Reception),
    "ui.reception_shop_manager": ("ReceptionShopManagerUI", _ShopManager),
    "ui.reception_strategy_editor": ("ReceptionStrategyEditorUI", _StrategyEditor),
    "ui.reception_shop_settings": ("ReceptionShopSettingsUI", _ShopSettings),
    "ui.reception_pacing_ui": ("ReceptionPacingUI", None),
    "ui.review_recovery_ui": ("ReviewRecoveryUI", None),
    "ui.compensation_policy_ui": ("CompensationPolicyUI", None),
    "ui.auto_reply_policy_ui": ("AutoReplyPolicyUI", None),
    # OneDesk 轻页（算力消耗明细/邀请有奖/联系我们）在壳测试中同样 stub，
    # 避免 PowerUsageView 构造时真实 quota_client 初始化（凭据/线程）。
    "ui.onedesk_light_pages": ("PowerUsageView,InviteRewardView,ContactUsView", None),
    # 使用说明书（helpcentercontrol 1:1）在壳测试同样 stub，避免真模块
    # 初始化 qfluentwidgets 触发原生崩溃；main_ui 用 getattr 防御 back_btn。
    "ui.manual_page": ("ManualPage", _Manual),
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
        # Prevent the delayed production imports; lazy_load_views is invoked
        # explicitly below while every business module is replaced by a frame.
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
        # No real manager or service is imported even during window disposal.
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
        # 再 show() 新窗口会让 Qt fail-fast 崩溃（0xC0000409）。保留引用让
        # Qt 在解释器退出时统一回收即可，用例内存开销可忽略。
        type(self).retained_windows.append(self.window)
        self.window = None
        gc.collect()

    def test_native_default_and_supported_business_pages_remain_reachable(self):
        window = self.window
        self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
        self.assertIs(window.reception_pacing_view.options['reception_host'], window.native_reception_view)
        self.assertIs(window.monitor_view.options["automatic_restore"], False)
        self.assertIs(window.native_reception_view.options["enable_cache_observer"], True)
        self.assertIs(window.native_reception_view.options["import_legacy"], False)
        self.assertTrue(window.monitor_view.isHidden())
        self.assertIsNone(getattr(window, "user_manager_view", None))
        self.assertIsNotNone(window.reception_shop_manager_view)
        for attr in ("reception_dashboard_view", "reception_shop_manager_view",
                     "reply_quality_view", "reception_strategy_editor_view",
                     "knowledge_view", "settingInterface"):
            page = getattr(window, attr)
            window.navigationInterface.widget(page.objectName()).click()
            self.assertIs(window.stackedWidget.currentWidget(), page)
        # OneDesk 对齐（2026-11-12）后从一级菜单收编的页面：经"更多功能"
        # 菜单路由保持可达（switchTo 回调仍在 more_actions 里）。
        # （reception_shop_settings_view/AI配置 2026-11-13 按原程序菜单
        # 升为一级第 1 项，改为断言它在导航面板。）
        self.assertIn(window.reception_shop_settings_view.objectName(),
                      window.navigationInterface.panel.items)
        for attr in ("auto_reply_policy_view", "chat_learning_view"):
            page = getattr(window, attr)
            self.assertNotIn(page.objectName(), window.navigationInterface.panel.items)
            entry = window.titleBar.more_actions.get(page.objectName())
            self.assertIsNotNone(entry, page.objectName() + " 必须保留菜单路由")
            window.switchTo(page)
            self.assertIs(window.stackedWidget.currentWidget(), page)

    def test_dashboard_and_reception_open_pending_reviews(self):
        window = self.window
        workspace = window.learning_workspace_view
        workspace.open_pending_reviews = Mock()
        window.switchTo(window.reception_dashboard_view)
        window.reception_dashboard_view.review_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), workspace)
        workspace.open_pending_reviews.assert_called_once_with()
        workspace.open_pending_reviews.reset_mock()
        reception = window.native_reception_view
        window.switchTo(reception)
        reception.tool_requested.emit("pending_reviews")
        self.assertIs(window.stackedWidget.currentWidget(), workspace)
        workspace.open_pending_reviews.assert_called_once_with()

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

    def test_help_return_buttons_preserve_open_setup_and_return_to_chat(self):
        reception = self.window.native_reception_view
        reception.pages = QStackedWidget(reception)
        chat, wizard = QWidget(), QWidget()
        reception.pages.addWidget(chat)
        reception.pages.addWidget(wizard)
        state = {"dialog": wizard}
        reception._embedded_shop_setup = state
        reception.current_session_id = "fake-shop"
        reception._defer_embedded_shop_setup = Mock(
            side_effect=lambda _state: reception.pages.setCurrentWidget(chat))
        pairs = (
            (self.window.manual_view, self.window.manual_view.back_btn.click),
            (self.window.reception_help_view, self.window.reception_help_view.back_button.click),
            (self.window.reception_dashboard_view, self.window.reception_dashboard_view.enter_reception.emit),
        )
        for page, return_to_chat in pairs:
            with self.subTest(page=page.objectName(), open_wizard=True):
                reception.pages.setCurrentWidget(wizard)
                self.window.switchTo(page)
                return_to_chat()
                self.assertIs(self.window.stackedWidget.currentWidget(), reception)
                self.assertIs(reception.pages.currentWidget(), chat)
                self.assertIs(reception._embedded_shop_setup, state)
        self.assertEqual(reception._defer_embedded_shop_setup.call_count, len(pairs))
        reception._embedded_shop_setup = None
        for page, return_to_chat in pairs:
            with self.subTest(page=page.objectName(), open_wizard=False):
                reception.pages.setCurrentWidget(chat)
                self.window.switchTo(page)
                return_to_chat()
                self.assertIs(self.window.stackedWidget.currentWidget(), reception)
                self.assertIs(reception.pages.currentWidget(), chat)
        self.assertEqual(reception._defer_embedded_shop_setup.call_count, len(pairs))

    def test_reply_pacing_tooltip_describes_review_not_platform_transfer(self):
        window = self.window
        pacing = window.reception_pacing_view
        # OneDesk 对齐后回复节奏收进"更多功能"：菜单路由保持可达，
        # 菜单文案仍不得出现"转人工"。
        entry = window.titleBar.more_actions.get(pacing.objectName())
        self.assertIsNotNone(entry)
        self.assertNotIn("转人工", entry.text())
        window.switchTo(pacing)
        self.assertIs(window.stackedWidget.currentWidget(), pacing)
        self.store_factory.assert_not_called()

    def test_legacy_entries_hidden_but_internal_workspace_remains_registered(self):
        window = self.window
        # OneDesk 对齐（2026-11-12）：reply_quality_view 升入一级菜单
        # "回复质检"；用户移除的旧版入口保持隐藏，但内部页面仍注册可达。
        for name in ("customer_workspace_view",
                     "compensation_policy_view", "keyword_manager_view", "review_recovery_view"):
            page = getattr(window, name)
            self.assertNotIn(page.objectName(), window.navigationInterface.panel.items)
            self.assertNotIn(page.objectName(), window.titleBar.more_actions)
            self.assertGreaterEqual(window.stackedWidget.indexOf(page), 0)
        self.assertIn(window.reply_quality_view.objectName(),
                      window.navigationInterface.panel.items)
        window.switchTo(window.customer_workspace_view)
        self.assertIs(window.stackedWidget.currentWidget(), window.customer_workspace_view)
        window.switchTo(window.review_recovery_view)
        self.assertIs(window.stackedWidget.currentWidget(), window.review_recovery_view)
        window.switchTo(window.native_reception_view)
        self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)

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
            # 同 tearDown：不销毁顶层窗口，避免 Qt 后续 show() 时 fail-fast。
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

    def test_header_shortcuts_and_native_tool_requests_use_actual_pages(self):
        window = self.window
        targets = {"settings": window.settingInterface, "ai_management": window.reception_shop_manager_view,
                   "help": window.manual_view}
        for key, page in targets.items():
            button = window.titleBar.shortcut_buttons[key]
            self.assertTrue(button.isEnabled())
            button.click()
            self.assertIs(window.stackedWidget.currentWidget(), page)
        with patch.object(window, "showQRCode") as contact:
            window.titleBar.shortcut_buttons["contact"].click()
            contact.assert_called_once_with()
        for key, page in {**targets, "strategy": window.reception_strategy_editor_view,
                          "scope": window.auto_reply_policy_view}.items():
            window.native_reception_view.tool_requested.emit(key)
            self.assertIs(window.stackedWidget.currentWidget(), page)
        window.native_reception_view.strategy_session_id = "selected-store"
        window.native_reception_view.tool_requested.emit("shop_strategy")
        self.assertIs(window.stackedWidget.currentWidget(), window.reception_strategy_editor_view)
        window.reception_strategy_editor_view.show_shop_rules.assert_called_once_with("selected-store")
        before = window.stackedWidget.currentWidget()
        window.native_reception_view.tool_requested.emit("review")
        self.assertEqual(window.monitor_view.review_calls, 1)
        self.assertIs(window.stackedWidget.currentWidget(), before)
        self.assertFalse(window.open_tool("unrecognized"))
        self.assertIs(window.stackedWidget.currentWidget(), before)
        self.assertFalse(window.open_tool("shops"))
        self.assertIs(window.stackedWidget.currentWidget(), before)
        window.reception_strategy_editor_view.rules_changed.emit()
        window.native_reception_view.pause_native_auto.assert_called_once_with()
        window.reception_shop_settings_view.changed.emit("douyin", "official-shop-a")
        window.native_reception_view.pause_native_scope.assert_called_once_with("douyin", "official-shop-a")

    def test_jve_settings_route_keeps_pressed_shop_during_navigation(self):
        window = self.window
        reception = window.native_reception_view
        view = window.reception_shop_settings_view
        view.status_label = QLabel(view)
        reception.current_session_id = 'shop-A'
        reception._capture_shop_action_scope = Mock(return_value=('shop-A',))
        reception._shop_action_scope_current = lambda scope: reception.current_session_id == scope[0]
        window.open_tool('ai_settings')
        self.assertEqual(view.select_current_shop.call_args.args, ('shop-A',))
        self.assertTrue(view.select_current_shop.call_args.kwargs['scope_guard']())
        view.select_current_shop.reset_mock()
        original = window.switchTo
        def switch_then_change(page):
            original(page)
            reception.current_session_id = 'shop-B'
        with patch.object(window, 'switchTo', side_effect=switch_then_change):
            window.open_tool('ai_settings')
        view.select_current_shop.assert_not_called()
        self.assertIn('店铺已变化', view.status_label.text())
        reception.current_session_id = 'shop-A'
        reception._capture_shop_action_scope.return_value = None
        self.assertFalse(window.open_tool('ai_settings'))
        self.assertIn('待核验', reception.status.text())

    def test_jve_settings_rechecks_shop_after_selection_and_respects_new_route(self):
        window = self.window
        reception = window.native_reception_view
        view = window.reception_shop_settings_view
        view.status_label = QLabel(view)
        reception.current_session_id = 'shop-A'
        reception._capture_shop_action_scope = Mock(return_value=('shop-A',))
        reception._shop_action_scope_current = lambda scope: reception.current_session_id == scope[0]

        def change_shop_during_selection(_sid, **_kwargs):
            reception.current_session_id = 'shop-B'
        view.select_current_shop.side_effect = change_shop_during_selection
        window.open_tool('ai_settings')
        self.assertEqual(view.select_current_shop.call_args.args, ('shop-A',))
        self.assertIn('店铺已变化', view.status_label.text())

        reception.current_session_id = 'shop-A'
        view.status_label.setText('保持原提示')
        def navigate_during_selection(_sid, **_kwargs):
            reception.current_session_id = 'shop-B'
            window.open_tool('help')
        view.select_current_shop.side_effect = navigate_during_selection
        window.open_tool('ai_settings')
        self.assertIs(window.stackedWidget.currentWidget(), window.manual_view)
        self.assertEqual(view.status_label.text(), '保持原提示')

    def test_store_manager_card_intent_is_one_shot_and_general_routes_follow_current(self):
        window = self.window
        reception = window.native_reception_view
        manager = window.reception_shop_manager_view
        reception.current_session_id = "same-name-B"
        reception.management_session_id = "same-name-A"
        manager.select_current_shop.reset_mock()

        reception.tool_requested.emit("shop_manager")
        manager.select_current_shop.assert_called_once_with("same-name-A")
        self.assertEqual(reception.management_session_id, "")

        manager.select_current_shop.reset_mock()
        window.open_tool("ai_management")
        manager.select_current_shop.assert_called_once_with("same-name-B")

        # The left navigation and title-bar menu call switchTo directly.
        manager.select_current_shop.reset_mock()
        window.switchTo(manager)
        manager.select_current_shop.assert_called_once_with("same-name-B")
        reception.current_session_id = ""
        manager.select_current_shop.reset_mock()
        window.switchTo(manager)
        manager.select_current_shop.assert_called_once_with("")

    def test_manager_intent_is_consumed_on_failure_and_is_reentry_safe(self):
        window = self.window
        reception = window.native_reception_view
        manager = window.reception_shop_manager_view
        reception.current_session_id = "shop-B"
        reception.management_session_id = "shop-A"
        with patch.object(window, "switchTo", side_effect=RuntimeError("injected")):
            with self.assertRaises(RuntimeError):
                window.open_tool("shop_manager")
        self.assertEqual(reception.management_session_id, "")
        self.assertIsNone(window._shop_manager_navigation_target)

        reception.management_session_id = "shop-A"
        window.reception_shop_manager_view = None
        self.assertFalse(window.open_tool("shop_manager"))
        self.assertEqual(reception.management_session_id, "")
        window.reception_shop_manager_view = manager

        reception.management_session_id = "shop-A"
        calls = []
        def nested(sid):
            calls.append(sid)
            if len(calls) == 1:
                window.open_tool("ai_management")
        manager.select_current_shop.side_effect = nested
        window.open_tool("shop_manager")
        self.assertEqual(calls, ["shop-A", "shop-B"])
        self.assertEqual(reception.management_session_id, "")
        self.assertIsNone(window._shop_manager_navigation_target)

    def test_newer_cross_page_navigation_is_not_overwritten_by_manager_selection(self):
        window = self.window
        reception = window.native_reception_view
        manager = window.reception_shop_manager_view
        reception.current_session_id = "shop-B"
        reception.management_session_id = "shop-A"
        calls = []
        def navigate_during_selection(sid):
            calls.append(sid)
            window.open_tool("help")
        manager.select_current_shop.side_effect = navigate_during_selection
        window.open_tool("shop_manager")
        self.assertEqual(calls, ["shop-A"])
        self.assertIs(window.stackedWidget.currentWidget(), window.manual_view)
        self.assertEqual(reception.management_session_id, "")
        self.assertIsNone(window._shop_manager_navigation_target)

    def test_header_section_tracks_routes_without_triggering_business_actions(self):
        window = self.window
        for page, key in ((window.knowledge_view, "ai_management"),
                          (window.reception_shop_manager_view, "ai_management"),
                          (window.settingInterface, "settings"),
                          (window.manual_view, "help"),
                          (window.native_reception_view, None)):
            window.switchTo(page)
            self.app.processEvents()
            active = [name for name, button in window.titleBar.shortcut_buttons.items()
                      if button.property("shellActive")]
            self.assertEqual(active, [] if key is None else [key])
        window.native_reception_view.pause_native_auto.assert_not_called()
        window.native_reception_view.pause_native_scope.assert_not_called()

    def test_compact_labels_fit_and_header_does_not_cover_content(self):
        window = self.window
        window.switchTo(window.knowledge_view)
        self.app.processEvents()
        self.assertEqual(window.titleBar.height(), 75)
        self.assertEqual(window.titleBar.geometry().x(), 0)
        self.assertEqual(window.titleBar.width(), window.width())
        # 2026-11-17 左侧「更多功能」导航栏移除：内容从 75px 标题栏之下
        # 开始且不被侧栏占用，功能入口在顶栏快捷按钮与更多菜单。
        self.assertFalse(window.navigationInterface.isVisible())
        self.assertGreaterEqual(window.stackedWidget.y(), 75)
        self.assertFalse(hasattr(window, "_sidebar_background"))
        self.assertFalse(hasattr(window, "_workbench_background"))
        self.assertIn(APP_QSS, window.styleSheet())
        for item in window.navigationInterface.panel.findChildren(NavigationTreeWidget):
            leaf = item.itemWidget
            self.assertLessEqual(QFontMetrics(leaf.font()).horizontalAdvance(leaf.text()), leaf.width() - 44 - 13,
                                 leaf.text())
            icon = leaf.icon().pixmap(16, 16).toImage()
            self.assertTrue(any(icon.pixelColor(x, y).alpha() > 180 and icon.pixelColor(x, y).red() < 180
                                for x in range(icon.width()) for y in range(icon.height())), leaf.text())

    def test_reception_hides_rail_and_recovers_real_layout_width_at_both_sizes(self):
        window = self.window
        reception = window.native_reception_view
        for width in (1280, 1484):
            with self.subTest(width=width):
                window.resize(width, 800)
                window.switchTo(window.knowledge_view)
                self.app.processEvents()
                # 2026-11-17 侧栏移除：所有页面内容区从 x=0 起全宽展开，
                # 接待页与其他页共享同一内容区宽度。
                self.assertTrue(window.navigationInterface.isHidden())
                self.assertLessEqual(window.stackedWidget.x(), 0)
                management_width = window.stackedWidget.width()
                window.switchTo(reception)
                self.app.processEvents()
                self.assertTrue(window.navigationInterface.isHidden())
                self.assertEqual(window.stackedWidget.x(), 0)
                self.assertEqual(window.stackedWidget.width(), management_width)
                self.assertEqual(window.titleBar.height(), 75)
                self.assertIs(window.native_reception_view, reception)
        reception.pause_native_auto.assert_not_called()
        reception.dispose.assert_not_called()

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

    def test_more_menu_excludes_obsolete_login_and_shop_pages(self):
        window = self.window
        pages = [getattr(window, name) for name in (
            "reception_shop_settings_view",
            "reception_dashboard_view", "reception_shop_manager_view", "reply_quality_view",
            "auto_reply_policy_view", "reception_strategy_editor_view", "reception_pacing_view",
            "knowledge_view", "chat_learning_view",
            "learning_workspace_view", "manual_view", "settingInterface",
            "membership_plans_view", "membership_orders_view")]
        actions = window.titleBar.more_actions
        # OneDesk 对齐：一级菜单与收编页、轻项
        # （算力消耗明细/邀请有奖）都进入路由清单；轻项为 onClick 项。
        self.assertEqual(set(actions), {page.objectName() for page in pages}
                         | {"contact_qr", "contact_us", "quota_detail", "invite_reward",
                            "chat"})
        self.assertNotIn(window.monitor_view.objectName(), actions)
        self.assertNotIn("旧版账号", [action.text() for action in actions.values()])
        self.assertIn("店铺管理", [action.text() for action in actions.values()])
        # 2026-11-25「更多功能」按钮移除：折叠路由注册保留（编程可达），
        # 但入口按钮不再显示。
        self.assertTrue(window.titleBar.more_button.isHidden())
        ai_management_pages = {window.reception_shop_settings_view,
                               window.reception_shop_manager_view,
                               window.auto_reply_policy_view,
                               window.reception_strategy_editor_view,
                               window.reception_pacing_view}
        for page in pages:
            actions[page.objectName()].trigger()
            self.app.processEvents()
            self.assertIs(window.stackedWidget.currentWidget(), page)
            # 2026-11-17 侧栏按页面区分：AI 配置系页面保持「AI配置」侧栏，
            # 其余页面（说明书/轻页面等）隐藏，入口走顶栏快捷与更多菜单。
            self.assertEqual(window.navigationInterface.isHidden(),
                             page not in ai_management_pages, page.objectName())
        # 客户接待页从"数据概览"仪表盘的"进入客户接待"入口进入，导航栏隐藏。
        window.reception_dashboard_view.enter_reception.emit()
        self.app.processEvents()
        self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
        self.assertTrue(window.navigationInterface.isHidden())

    def test_contact_menu_preserves_current_page_and_anchors_to_visible_header(self):
        window = self.window
        with patch("ui.main_ui.TeachingTip.create") as create:
            window.titleBar.more_actions["contact_qr"].trigger()
        self.assertIs(create.call_args.kwargs["target"], window.titleBar)
        self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
        window.switchTo(window.knowledge_view)
        with patch("ui.main_ui.TeachingTip.create") as create:
            window.titleBar.more_actions["contact_qr"].trigger()
        # 侧栏移除后二维码提示始终锚定标题栏。
        self.assertIs(create.call_args.kwargs["target"], window.titleBar)

    def test_delayed_startup_does_not_replace_selected_configuration_page(self):
        window = self.window
        window.switchTo(window.knowledge_view)
        window._show_initial_reception()
        QTest.qWait(600)
        self.assertIs(window.stackedWidget.currentWidget(), window.knowledge_view)
        # 2026-11-17 侧栏移除：配置页同样不再显示左侧导航。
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


if __name__ == "__main__":
    unittest.main()
