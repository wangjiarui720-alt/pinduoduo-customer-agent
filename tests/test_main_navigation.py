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
    pyqtSignal, Qt, QRect, QElapsedTimer, QCoreApplication, QEvent, QTimer,
)
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QStackedWidget, QTableWidgetItem, QWidget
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
    navigate_requested = pyqtSignal(str, str)

    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.setObjectName("ManualPage")
        self.back_btn = QPushButton("返回聊天", self)


class _LearningWorkspace(_View):
    reconciliation_conversation_requested = pyqtSignal(object)
    return_to_shop_manager_requested = pyqtSignal()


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
    store_reconciliation_requested = pyqtSignal(object, object)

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
    knowledge_source_requested = pyqtSignal(object)
    shop_products_requested = pyqtSignal(object)
    shop_reception_requested = pyqtSignal(str, object)
    shop_candidates_requested = pyqtSignal(object, object)

    def __init__(self, reception, parent=None):
        super().__init__(parent)
        self.reception = reception
        self.select_current_shop = Mock()
        self.knowledge_source_route_is_current = Mock(return_value=True)
        self.verify_saved_knowledge_route = Mock(return_value=True)
        self.prepare_reference_return = Mock(side_effect=lambda scope: (scope, 48, "原店草稿所属店铺"))
        self.restore_reference_return = Mock(return_value=True)
        self.shop_combo = types.SimpleNamespace(currentData=lambda: ("douyin", "official-shop"))
        self.open_reception_button = QPushButton("打开本店接待", self)
        self.status_label = QLabel(self)


class _Knowledge(_View):
    shop_ai_settings_requested = pyqtSignal()


_FAKES = {
    "ui.auto_reply_ui": ("AutoReplyUI", _Monitor),
    "ui.keyword_ui": ("KeywordManagerWidget", None),
    "ui.user_ui": ("UserManagerWidget", None),
    "ui.log_ui": ("LogUI", None),
    "ui.setting_ui": ("SettingUI", None),
    "ui.Knowledge_ui": ("KnowledgeUI", _Knowledge),
    "ui.chat_learning_ui": ("ChatLearningUI", None),
    "ui.customer_workspace": ("CustomerWorkspaceUI", None),
    "ui.learning_workspace": ("LearningWorkspaceUI", _LearningWorkspace),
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
    def test_ready_banner_describes_the_admitted_reception_scope(self):
        titlebar = Mock()
        titlebar.width.return_value = 1480
        VutideTitleBar._refresh_banner(titlebar, 3, 3)
        titlebar._status_banner.setText.assert_called_once_with("  3 家值班中  ")
        titlebar._status_banner.setToolTip.assert_called_once_with("已纳入接待的 3 家店铺均在值班。")
        self.assertFalse(titlebar._banner_needs_attention)

    def test_titlebar_hides_stale_duty_banner_on_invalid_counts(self):
        titlebar = Mock()
        now = datetime.now(timezone.utc)
        status = {"host_state": "running", "updated_at_utc": now.isoformat()}
        with patch("builtins.open"), patch("ui.main_ui.json.load") as load:
            for ready, total in ((2, 1), (True, 2), ("1", 2), (None, 2)):
                with self.subTest(ready=ready, total=total):
                    load.return_value = {**status, "fleet": {"ready": ready, "total": total}}
                    VutideTitleBar._refresh_health(titlebar)
                    titlebar._refresh_banner.assert_called_with(0, 0)
            good = {**status, "fleet": {"ready": 1, "total": 2, "phase": "RUNNING"}}
            for invalid in ({"host_state": "closing"},
                            {"updated_at_utc": (now - timedelta(minutes=1)).isoformat()}):
                load.return_value = {**good, **invalid}
                VutideTitleBar._refresh_health(titlebar)
                titlebar._refresh_banner.assert_called_with(0, 0)
            load.return_value = good
            VutideTitleBar._refresh_health(titlebar)
            titlebar._refresh_banner.assert_called_with(1, 2, waiting_login=0, preparing=0, receive_unverified=0)
            waiting = {"reception_state": "AWAITING_LOGIN"}
            load.return_value = {**good, "stores": [{"reception_state": "LISTENING"}, waiting]}
            VutideTitleBar._refresh_health(titlebar)
            titlebar._refresh_banner.assert_called_with(1, 2, waiting_login=1, preparing=0, receive_unverified=0)
            preparing = {"reception_state": "INITIALIZING"}
            load.return_value = {**good, "stores": [{"reception_state": "LISTENING"}, preparing]}
            VutideTitleBar._refresh_health(titlebar)
            titlebar._refresh_banner.assert_called_with(1, 2, waiting_login=0, preparing=1, receive_unverified=0)
            receive_unverified = {"reception_state": "FAILED", "fleet": {"reason": "RECEIVE_RESULT_UNVERIFIED"}}
            load.return_value = {**good, "stores": [{"reception_state": "LISTENING"}, receive_unverified]}
            VutideTitleBar._refresh_health(titlebar)
            titlebar._refresh_banner.assert_called_with(1, 2, waiting_login=0, preparing=0, receive_unverified=1)
            load.return_value = {**good, "stores": [waiting, receive_unverified]}
            VutideTitleBar._refresh_health(titlebar)
            titlebar._refresh_banner.assert_called_with(1, 2, waiting_login=0, preparing=0, receive_unverified=0)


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
        quota.refresh_quota.return_value = {}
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
        for attr in ("reception_shop_settings_view", "auto_reply_policy_view", "reception_pacing_view",
                     "chat_learning_view", "learning_workspace_view"):
            page = getattr(window, attr)
            window.navigationInterface.widget(page.objectName()).click()
            self.assertIs(window.stackedWidget.currentWidget(), page)
            self.assertTrue(window.navigationInterface.widget(page.objectName()).isSelected)
            self.assertIn(page.objectName(), window.titleBar.more_actions)

    def test_knowledge_empty_shortcut_opens_shop_ai_settings(self):
        window = self.window
        window.switchTo(window.knowledge_view)
        with patch.object(window, "open_tool", return_value=False), patch("ui.main_ui.InfoBar.warning") as notice:
            window.knowledge_view.shop_ai_settings_requested.emit()
            self.assertIs(window.stackedWidget.currentWidget(), window.knowledge_view)
            notice.assert_called_once()
            self.assertIs(notice.call_args.kwargs["parent"], window.knowledge_view)
        window.knowledge_view.shop_ai_settings_requested.emit()
        self.assertIs(window.stackedWidget.currentWidget(), window.reception_shop_settings_view)
        self.assertEqual(window._page_return_button.text(), "返回知识库")
        window._page_return_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), window.knowledge_view)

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

    def test_reply_quality_routes_exact_reconciliation_target(self):
        from ui.reply_quality_history import ReconciliationTarget

        window = self.window
        workspace = window.learning_workspace_view
        target = ReconciliationTarget("a" * 64, "pinduoduo", "shop", "buyer")
        with patch.object(workspace, "open_pending_reviews", create=True) as open_review:
            window.switchTo(window.reply_quality_view)
            window.reply_quality_view.reconciliation_requested.emit(target)
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            open_review.assert_called_once_with(target)

    def test_order_remark_shortcut_reaches_registered_learning_workspace(self):
        window = self.window
        workspace = window.learning_workspace_view
        with patch.object(workspace, "open_remark_suggestions", create=True) as open_remark:
            window.switchTo(window.settingInterface)
            window._open_remark_suggestions()
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            open_remark.assert_called_once_with()
            self.assertEqual(window._page_return_button.text(), "返回通用设置")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), window.settingInterface)

    def test_order_remark_shortcut_keeps_settings_if_workspace_is_unavailable(self):
        window = self.window
        window.switchTo(window.settingInterface)
        with patch.object(window, "learning_workspace_view", None):
            window._open_remark_suggestions()
        self.assertIs(window.stackedWidget.currentWidget(), window.settingInterface)
        self.assertFalse(window._page_return_bar.isVisible())

    def test_remark_prefill_rechecks_verified_shop_after_navigation(self):
        window = self.window
        reception = window.native_reception_view
        workspace = window.learning_workspace_view
        reception.current_session_id = "selected"
        reception.account_states = {"selected": "verified"}
        record = dict(session_id="selected", platform="douyin", shop_id="901",
                      user_id="operator", identity_verified=True)
        for next_record in (record, dict(record, user_id="different")):
            with self.subTest(next_record=next_record):
                window.switchTo(window.settingInterface)
                with (patch.object(reception.registry, "get", create=True, side_effect=[record, next_record]),
                      patch.object(workspace, "prefill_remark_shop", create=True) as prefill,
                      patch.object(workspace, "open_remark_suggestions", create=True) as open_remark):
                    window._open_remark_suggestions()
                open_remark.assert_called_once_with()
                if next_record is record:
                    prefill.assert_called_once_with("douyin", "901")
                else:
                    prefill.assert_not_called()

    def test_manual_links_open_registered_pages_and_ignore_a_hidden_manual(self):
        window = self.window
        manual = window.manual_view
        requested = manual.navigate_requested
        workspace = window.learning_workspace_view
        with patch.object(workspace, "open_pending_reviews", create=True) as open_reviews:
            window.switchTo(manual)
            manual.back_btn.setFocus()
            self.app.processEvents()
            self.assertTrue(manual.back_btn.hasFocus())
            requested.emit("pending_reviews", "")
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            open_reviews.assert_called_once_with()
            self.assertEqual(window._page_return_button.text(), "返回使用说明书")
            QTest.keyClick(window._page_return_button, Qt.Key.Key_Space)
            self.assertIs(window.stackedWidget.currentWidget(), manual)
            self.assertTrue(manual.back_btn.hasFocus())
        for route, view in (('shop_manager', window.reception_shop_manager_view),
                            ('strategy', window.reception_strategy_editor_view),
                            ('dashboard', window.reception_dashboard_view),
                            ('reply_quality', window.reply_quality_view)):
            with self.subTest(route=route):
                window.switchTo(manual)
                requested.emit(route, '')
                self.assertIs(window.stackedWidget.currentWidget(), view)
                requested.emit('shop_manager', '')
                self.assertIs(window.stackedWidget.currentWidget(), view)

        knowledge = window.knowledge_view
        with (patch.object(knowledge, 'pivot', create=True) as pivot,
              patch.object(knowledge, '_switch_to_product_tab', create=True) as show_products):
            window.switchTo(manual)
            requested.emit('product_knowledge', '')
            self.assertIs(window.stackedWidget.currentWidget(), knowledge)
            pivot.setCurrentItem.assert_called_once_with('product')
            show_products.assert_called_once_with()

        with patch.object(knowledge, '_switch_to_content_import_tab', create=True) as show_import:
            window.switchTo(manual)
            requested.emit('content_import', '')
            self.assertIs(window.stackedWidget.currentWidget(), knowledge)
            requested.emit('content_import', '')
            show_import.assert_called_once_with()
            self.assertTrue(window._return_to_origin())
            self.assertIs(window.stackedWidget.currentWidget(), manual)

        window.switchTo(manual)
        with patch.object(window.settingInterface, "has_settings_section", return_value=False, create=True) as available:
            self.assertFalse(window._open_manual_link("settings", "已移除的设置分区"))
            available.assert_called_once_with("已移除的设置分区")
            self.assertIs(window.stackedWidget.currentWidget(), manual)

        with patch.object(window.settingInterface, 'open_settings_section', create=True) as select:
            window.switchTo(manual)
            requested.emit('settings', '网络诊断')
            self.assertIs(window.stackedWidget.currentWidget(), window.settingInterface)
            select.assert_called_once_with('网络诊断')
            select.reset_mock()
            window.switchTo(manual)
            switch = window.switchTo

            def supersede(target):
                switch(target)
                if target is window.settingInterface:
                    switch(window.reception_dashboard_view)

            with patch.object(window, 'switchTo', side_effect=supersede):
                self.assertFalse(window._open_manual_link('settings', '网络诊断'))
            self.assertIs(window.stackedWidget.currentWidget(), window.reception_dashboard_view)
            select.assert_not_called()

        for route, attr in (('dashboard', 'reception_dashboard_view'), ('reply_quality', 'reply_quality_view')):
            view = getattr(window, attr)
            delattr(window, attr)
            try:
                self.assertFalse(window.open_tool(route))
            finally:
                setattr(window, attr, view)

    def test_saved_knowledge_source_opens_the_case_page_from_shop_settings(self):
        window = self.window
        settings = window.reception_shop_settings_view
        knowledge = window.knowledge_view
        knowledge._shop_view_epoch = 1
        target = (11, "pinduoduo", "official-shop")
        scope = ("douyin", "official-shop")
        request = (2, 1, scope, target)
        with patch.object(knowledge, "show_source_cases", create=True, return_value=True) as select:
            window.switchTo(settings)
            settings.knowledge_source_requested.emit(request)
            self.assertIs(window.stackedWidget.currentWidget(), knowledge)
            self.assertEqual(select.call_args.args, (target,))
            settings.verify_saved_knowledge_route.assert_called_once_with(request)
            self.assertFalse(select.call_args.kwargs["request_current"]())
            settings.knowledge_source_requested.emit(request)
            self.assertEqual(select.call_count, 1)
            self.assertTrue(window._page_return_bar.isVisible())
            self.assertEqual(window._page_return_button.text(), "返回店铺 AI 配置")
            self.assertIn("原店草稿所属店铺", window._page_return_status.text())
            window._page_return_button.setFocus()
            QTest.keyClick(window._page_return_button, Qt.Key.Key_Space)
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            self.assertTrue(window._page_return_bar.isHidden())
            settings.prepare_reference_return.assert_called_once_with(scope)
            visit = settings.restore_reference_return.call_args
            self.assertEqual(visit.args, ((scope, 48, "原店草稿所属店铺"),))
            self.assertTrue(visit.kwargs["request_current"]())
            settings.select_current_shop.assert_not_called()

    def test_shop_products_shortcut_opens_the_exact_shop_product_tab(self):
        window = self.window
        settings = window.reception_shop_settings_view
        knowledge = window.knowledge_view
        knowledge._shop_view_epoch = 1
        target = (11, "douyin", "official-shop")
        request = (2, 1, ("douyin", "official-shop"), target)
        settings.open_products_button = QPushButton("打开本店产品知识", settings)
        settings.open_products_button.show()
        settings.restore_reference_return.return_value = True
        with patch.object(knowledge, "show_shop_products", create=True, return_value=True) as select:
            window.switchTo(settings)
            settings.shop_products_requested.emit(request)
            self.assertIs(window.stackedWidget.currentWidget(), knowledge)
            self.assertEqual(select.call_args.args, (target,))
            settings.verify_saved_knowledge_route.assert_called_once_with(request, product=True)
            settings.shop_products_requested.emit(request)
            self.assertEqual(select.call_count, 1)
            self.assertTrue(window._page_return_bar.isVisible())
            window._page_return_button.setFocus(Qt.FocusReason.TabFocusReason)
            QTest.keyClick(window._page_return_button, Qt.Key.Key_Space)
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            settings.restore_reference_return.assert_called_once()
            restored = settings.restore_reference_return.call_args
            self.assertEqual(restored.args[0], (request[2], 48, "原店草稿所属店铺"))
            self.assertTrue(restored.kwargs["request_current"]())
            self.assertTrue(settings.open_products_button.hasFocus())

    def test_shop_reference_return_is_dismissed_by_newer_navigation(self):
        window = self.window
        settings = window.reception_shop_settings_view
        knowledge = window.knowledge_view
        knowledge._shop_view_epoch = 1
        request = (2, 1, ("douyin", "official-shop"), (11, "douyin", "official-shop"))
        with patch.object(knowledge, "show_source_cases", create=True, return_value=True):
            window.switchTo(settings)
            settings.knowledge_source_requested.emit(request)
            self.assertTrue(window._page_return_bar.isVisible())
            window.stackedWidget.setCurrentWidget(window.reception_dashboard_view, popOut=False)
            self.assertTrue(window._page_return_bar.isHidden())
            window.switchTo(knowledge)
            self.assertFalse(window._return_to_origin())
            self.assertIs(window.stackedWidget.currentWidget(), knowledge)
            settings.restore_reference_return.assert_not_called()

    def test_source_navigation_does_not_override_a_newer_page(self):
        window = self.window
        settings = window.reception_shop_settings_view
        target = (11, "douyin", "official-shop")
        request = (2, 1, ("douyin", "official-shop"), target)

        def read_source(_target, *, request_current):
            self.assertTrue(request_current())
            window.switchTo(window.settingInterface)
            self.assertFalse(request_current())
            return True

        window.switchTo(settings)
        with patch.object(window.knowledge_view, "show_source_cases", create=True, side_effect=read_source):
            settings.knowledge_source_requested.emit(request)
        self.assertIs(window.stackedWidget.currentWidget(), window.settingInterface)
        settings.verify_saved_knowledge_route.assert_not_called()

    def test_source_navigation_returns_to_settings_if_target_changes_on_show(self):
        window = self.window
        settings = window.reception_shop_settings_view
        knowledge = window.knowledge_view
        knowledge._shop_view_epoch = 1
        request = (2, 1, ("douyin", "official-shop"), (11, "douyin", "official-shop"))
        window.switchTo(settings)
        switch_to = window.switchTo

        def show(target):
            switch_to(target)
            if target is knowledge:
                knowledge._shop_view_epoch += 1

        with (
            patch.object(window, "switchTo", side_effect=show),
            patch.object(knowledge, "show_source_cases", create=True, return_value=True),
        ):
            self.assertFalse(window._open_shop_knowledge_source(request))
        self.assertIs(window.stackedWidget.currentWidget(), settings)
        self.assertIn("店铺身份已更新", settings.status_label.text())
        self.assertTrue(window._page_return_bar.isHidden())

    def test_reply_quality_followup_routes_to_the_native_reception(self):
        from ui.reply_quality_history import ConfirmedFollowup

        window = self.window
        window.resize(880, 600)
        reception = window.native_reception_view
        link = ConfirmedFollowup(
            "a" * 64, "douyin", "shop", "operator", "buyer", "conversation", "source",
            "outgoing", "b" * 64, "generation_unavailable", False,
        )
        with patch.object(reception, "open_confirmed_followup", create=True) as open_followup:
            window.switchTo(window.reply_quality_view)
            self.app.processEvents()
            self.assertEqual(window.width(), 880)
            quality = window.reply_quality_view
            dashboard = window.reception_dashboard_view
            quality.search_edit.setText('original query')
            window._show_page_return(dashboard, quality, window._navigation_sequence,
                                     '返回数据概览', '', None)
            window.reply_quality_view.followup_requested.emit(link)
            self.assertIs(window.stackedWidget.currentWidget(), reception)
            open_followup.assert_called_once_with(link)
            self.assertEqual(window._page_return_button.text(), '返回质检')
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), window.reply_quality_view)
            self.assertEqual(quality.search_edit.text(), 'original query')
            self.assertEqual(window._page_return_button.text(), '返回数据概览')
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), dashboard)
        reception.pause_native_auto.assert_not_called()
        reception.pause_native_scope.assert_not_called()

    def test_partial_duty_banner_opens_shop_attention_filter(self):
        window = self.window
        manager = window.reception_shop_manager_view
        window.switchTo(window.native_reception_view)
        window.titleBar._refresh_banner(3, 10, waiting_login=4, preparing=2, receive_unverified=1)
        banner = window.titleBar._status_banner
        self.assertIn("4 家等待平台登录核验", banner.toolTip())
        self.assertIn("2 家正在准备接待", banner.toolTip())
        self.assertIn("1 家接收结果待核验", banner.toolTip())
        self.assertIn("需要核对或正在重连", banner.toolTip())
        self.assertEqual(banner.accessibleDescription(), banner.toolTip())
        with patch.object(manager, "show_reception_attention", create=True) as show_attention:
            banner.click()
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            show_attention.assert_called_once_with()
        self.assertEqual(window._page_return_button.text(), '返回客户接待')
        window._page_return_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
        window.native_reception_view.pause_native_auto.assert_not_called()

    def test_dashboard_reception_attention_opens_the_shop_manager_with_the_status_filter(self):
        window = self.window
        dashboard = window.reception_dashboard_view
        manager = window.reception_shop_manager_view
        with patch.object(manager, "show_reception_attention", create=True) as select_attention:
            window.switchTo(dashboard)
            dict(dashboard.trend_range_buttons)["week"].click()
            self.assertEqual(dashboard.trend_range, "week")
            dashboard.shop_attention_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            select_attention.assert_called_once_with()
            dashboard.shop_attention_button.click()
            select_attention.assert_called_once_with()
            self.assertEqual(window._page_return_button.text(), "返回数据概览")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), dashboard)
            self.assertEqual(dashboard.trend_range, "week")

    def test_reception_attention_cancelled_by_newer_navigation(self):
        window = self.window
        dashboard = window.reception_dashboard_view
        manager = window.reception_shop_manager_view
        window.switchTo(dashboard)
        with patch.object(manager, "show_reception_attention", create=True,
                          side_effect=lambda: window.switchTo(window.settingInterface)):
            self.assertFalse(window._open_reception_attention(dashboard))
        self.assertIs(window.stackedWidget.currentWidget(), window.settingInterface)
        self.assertIsNone(window._page_return)

    def test_settings_reception_attention_opens_the_same_shop_filter(self):
        window = self.window
        manager = window.reception_shop_manager_view
        with (patch.object(manager, "show_reception_attention", create=True) as select_attention,
              patch.object(window.settingInterface, "show_reception_diagnostics", create=True) as resume_diagnostics):
            window.switchTo(window.settingInterface)
            window._open_settings_reception_attention()
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            select_attention.assert_called_once_with()
            window._open_settings_reception_attention()
            select_attention.assert_called_once_with()
            self.assertEqual(window._page_return_button.text(), "返回网络诊断")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), window.settingInterface)
            resume_diagnostics.assert_called_once_with()

    def test_network_diagnostics_followups_return_to_origin(self):
        window = self.window
        settings = window.settingInterface
        reception = window.native_reception_view
        with (patch.object(reception, "show_human_followups", create=True, return_value=True) as show_queue,
              patch.object(reception, "dismiss_settings_human_followups", create=True) as dismiss_queue,
              patch.object(settings, "show_reception_diagnostics", create=True) as resume_diagnostics):
            window.switchTo(settings)
            self.assertTrue(window._open_settings_human_followups(from_diagnostics=True))
            self.assertIs(window.stackedWidget.currentWidget(), reception)
            show_queue.assert_called_once_with()
            self.assertEqual(window._page_return_button.text(), "返回网络诊断")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            dismiss_queue.assert_called_once_with()
            resume_diagnostics.assert_called_once_with(focus_followups=True)

    def test_shop_strategy_returns_to_manager_without_reselecting_shop(self):
        window = self.window
        manager = window.reception_shop_manager_view
        editor = window.reception_strategy_editor_view
        window.switchTo(manager)
        window.native_reception_view.strategy_session_id = "strategy-shop"
        with patch.object(manager, "select_current_shop") as select:
            self.assertTrue(window.open_tool("shop_strategy"))
            self.assertIs(window.stackedWidget.currentWidget(), editor)
            editor.show_shop_rules.assert_called_once()
            self.assertEqual(editor.show_shop_rules.call_args.args, ("strategy-shop",))
            self.assertTrue(editor.show_shop_rules.call_args.kwargs["request_current"]())
            self.assertEqual(window._page_return_button.text(), "返回店铺管理")
            with patch.object(editor, "_mutation_in_flight", True, create=True):
                window._page_return_button.click()
                self.assertIs(window.stackedWidget.currentWidget(), editor)
                self.assertIn("正在处理", window._page_return_status.text())
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            select.assert_not_called()
            self.assertFalse(window.open_tool("shop_strategy"))
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            editor.show_shop_rules.assert_called_once()

    def test_shop_settings_return_keeps_the_manager_selection(self):
        window = self.window
        manager = window.reception_shop_manager_view
        settings = window.reception_shop_settings_view
        window.switchTo(manager)
        window.native_reception_view.settings_session_id = "configured-shop"
        with patch.object(manager, "select_current_shop") as select:
            self.assertTrue(window.open_tool("shop_settings"))
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            settings.select_current_shop.assert_called_once()
            self.assertEqual(settings.select_current_shop.call_args.args, ("configured-shop",))
            scope_guard = settings.select_current_shop.call_args.kwargs["scope_guard"]
            self.assertTrue(scope_guard())
            self.assertEqual(window._page_return_button.text(), "返回店铺管理")
            with patch.object(settings, "_settings_write_in_flight", True, create=True):
                window._page_return_button.click()
                self.assertIs(window.stackedWidget.currentWidget(), settings)
                self.assertIn("正在提交", window._page_return_status.text())
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            self.assertFalse(scope_guard())
            select.assert_not_called()
            self.assertFalse(window.open_tool("shop_settings"))
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            settings.select_current_shop.assert_called_once()

    def test_shop_tools_use_the_initiating_target_even_when_activation_updates_selection(self):
        window = self.window
        reception = window.native_reception_view
        original_switch = window.switchTo
        routes = (
            ("shop_settings", "settings_session_id", window.reception_shop_settings_view.select_current_shop),
            ("shop_strategy", "strategy_session_id", window.reception_strategy_editor_view.show_shop_rules),
        )
        for route, field, select in routes:
            with self.subTest(route=route):
                window.switchTo(window.reception_shop_manager_view)
                setattr(reception, field, "original-shop")

                def activate(view):
                    original_switch(view)
                    setattr(reception, field, "other-shop")

                with patch.object(window, "switchTo", side_effect=activate):
                    self.assertTrue(window.open_tool(route))
                select.assert_called_once()
                self.assertEqual(select.call_args.args, ("original-shop",))

    def test_shop_config_opens_the_verified_target_page_from_the_current_source(self):
        window = self.window
        view = window.reception_shop_settings_view
        reception = window.native_reception_view
        target, previous = object(), object()
        reception.browsers = {"target": target, "previous": previous}
        reception.current_session_id = "previous"
        reception.pages = types.SimpleNamespace(currentWidget=lambda: reception.browsers[reception.current_session_id])

        def open_session(sid, guard):
            self.assertTrue(guard())
            reception.current_session_id = sid
            return True

        reception.open_session = Mock(side_effect=open_session)
        window.switchTo(view)
        view.shop_reception_requested.emit("target", lambda: True)
        self.assertIs(window.stackedWidget.currentWidget(), reception)
        self.assertEqual(reception.current_session_id, "target")
        self.assertEqual(reception.open_session.call_count, 1)
        reception.pause_native_scope.assert_not_called()
        view.shop_reception_requested.emit("previous", lambda: True)
        self.assertEqual(reception.open_session.call_count, 1)
        scope = ("douyin", "official-shop")
        view.prepare_reference_return.assert_called_once_with(scope)
        self.assertFalse(window._page_return_bar.isHidden())
        self.assertEqual(window._page_return_button.text(), "返回店铺 AI 配置")
        self.assertIn("原店草稿所属店铺", window._page_return_status.text())
        reception.current_session_id = "previous"
        with patch.object(view.open_reception_button, "setFocus") as restore_focus:
            window._page_return_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), view)
        self.assertTrue(window._page_return_bar.isHidden())
        self.assertEqual(view.restore_reference_return.call_args.args[0][:2], (scope, 48))
        self.assertTrue(view.restore_reference_return.call_args.kwargs["request_current"]())
        restore_focus.assert_called_once_with(Qt.FocusReason.OtherFocusReason)
        self.assertEqual(reception.current_session_id, "previous")
        self.assertEqual(reception.open_session.call_count, 1)
        reception.pause_native_scope.assert_not_called()

    def test_shop_config_open_does_not_override_new_navigation_or_an_unmatched_page(self):
        window = self.window
        view = window.reception_shop_settings_view
        reception = window.native_reception_view
        reception.current_session_id = "target"
        reception.browsers = {"target": object()}
        reception.pages = types.SimpleNamespace(currentWidget=lambda: object())
        reception.open_session = Mock(return_value=True)
        window.switchTo(view)
        view.shop_reception_requested.emit("target", lambda: True)
        self.assertIs(window.stackedWidget.currentWidget(), view)
        self.assertIn("未能确认打开本店接待", view.status_label.text())
        self.assertTrue(window._page_return_bar.isHidden())

        def open_while_leaving(_sid, guard):
            self.assertTrue(guard())
            window.switchTo(window.reception_dashboard_view)
            self.assertFalse(guard())
            return True

        reception.open_session.side_effect = open_while_leaving
        view.shop_reception_requested.emit("target", lambda: True)
        self.assertIs(window.stackedWidget.currentWidget(), window.reception_dashboard_view)
        self.assertTrue(window._page_return_bar.isHidden())

    def test_shop_manager_return_survives_shop_settings_followups(self):
        window = self.window
        manager = window.reception_shop_manager_view
        settings = window.reception_shop_settings_view
        reception = window.native_reception_view
        sid = "configured-shop"
        page = object()
        reception.browsers = {sid: page}
        reception.current_session_id = sid
        reception.pages = types.SimpleNamespace(currentWidget=lambda: page)
        reception.open_session = Mock(return_value=True)
        reception.settings_session_id = sid
        window.switchTo(manager)

        with patch.object(manager, "select_current_shop") as reselect:
            self.assertTrue(window.open_tool("shop_settings"))
            self.assertEqual(window._page_return_button.text(), "返回店铺管理")
            parent_status = window._page_return_status.text()
            settings.shop_reception_requested.emit(sid, lambda: True)
            self.assertIs(window.stackedWidget.currentWidget(), reception)
            self.assertEqual(window._page_return_button.text(), "返回店铺 AI 配置")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            self.assertFalse(window._page_return_bar.isHidden())
            self.assertEqual(window._page_return_button.text(), "返回店铺管理")
            self.assertEqual(window._page_return_status.text(), parent_status)

            scope = settings.shop_combo.currentData()
            workspace = window.learning_workspace_view
            with patch.object(workspace, "show_shop_candidates", create=True, return_value=True):
                settings.shop_candidates_requested.emit(scope, lambda: True)
                self.assertIs(window.stackedWidget.currentWidget(), workspace)
                window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            self.assertEqual(window._page_return_button.text(), "返回店铺管理")

            knowledge = window.knowledge_view
            knowledge._shop_view_epoch = 1
            request = (2, 1, scope, (11, *scope))
            with patch.object(knowledge, "show_shop_products", create=True, return_value=True):
                settings.shop_products_requested.emit(request)
                self.assertIs(window.stackedWidget.currentWidget(), knowledge)
                window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            self.assertEqual(window._page_return_button.text(), "返回店铺管理")
            self.assertTrue(window._return_to_origin())
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            reselect.assert_not_called()
        reception.open_session.assert_called_once()
        reception.pause_native_scope.assert_not_called()

    def test_shop_learning_candidates_open_only_from_the_verified_source(self):
        window = self.window
        view = window.reception_shop_settings_view
        workspace = window.learning_workspace_view
        target = ("douyin", "official-shop")
        workspace.show_shop_candidates = Mock(return_value=True)
        window.switchTo(view)
        view.shop_candidates_requested.emit(target, lambda: False)
        workspace.show_shop_candidates.assert_not_called()
        view.shop_candidates_requested.emit(target, lambda: True)
        self.assertIs(window.stackedWidget.currentWidget(), workspace)
        self.assertEqual(workspace.show_shop_candidates.call_args.args, (target,))
        view.shop_candidates_requested.emit(target, lambda: True)
        self.assertEqual(workspace.show_shop_candidates.call_count, 1)
        self.assertTrue(window._page_return_bar.isVisible())
        window._page_return_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), view)
        self.assertEqual(view.restore_reference_return.call_args.args[0][0], target)
        self.assertTrue(view.restore_reference_return.call_args.kwargs["request_current"]())

        def switch_while_reading(_scope, *, request_current):
            self.assertTrue(request_current())
            window.switchTo(window.reception_dashboard_view)
            self.assertFalse(request_current())
            return True

        workspace.show_shop_candidates.side_effect = switch_while_reading
        view.shop_candidates_requested.emit(target, lambda: True)
        self.assertIs(window.stackedWidget.currentWidget(), window.reception_dashboard_view)
        self.assertTrue(window._page_return_bar.isHidden())

    def test_dashboard_confirmed_replies_open_given_scope_only_from_dashboard(self):
        from ui.reply_quality_history import ConfirmedReplyScope

        window = self.window
        dashboard = window.reception_dashboard_view
        quality = window.reply_quality_view
        scope = ConfirmedReplyScope(100, 200, ("douyin", "official-shop"), "support-agent")
        window.switchTo(dashboard)
        with (patch.object(quality, "show_dashboard_history", return_value=True) as open_history,
              patch.object(dashboard, "focus_history_shortcut") as restore_focus):
            dashboard.open_confirmed_replies.emit(scope)
            self.assertIs(window.stackedWidget.currentWidget(), quality)
            open_history.assert_called_once_with(scope)
            dashboard.open_confirmed_replies.emit(scope)
            open_history.assert_called_once_with(scope)
            self.assertEqual(window._page_return_button.text(), "返回数据概览")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), dashboard)
            open_history.assert_called_once_with(scope)
            restore_focus.assert_called_once_with()

    def test_dashboard_scoped_review_opens_workbench_with_the_selected_scope(self):
        from ui.reply_quality_history import ConfirmedReplyScope

        window = self.window
        dashboard = window.reception_dashboard_view
        workspace = window.learning_workspace_view
        scope = ConfirmedReplyScope(100, 200, ("pinduoduo", "official-shop"), "support-agent")
        window.switchTo(dashboard)
        with (patch.object(workspace, "show_dashboard_reconciliation", create=True, return_value=True) as open_review,
              patch.object(dashboard, "focus_history_shortcut") as restore_focus):
            dashboard.open_scoped_reconciliation.emit(scope)
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            open_review.assert_called_once_with(scope)
            dashboard.open_scoped_reconciliation.emit(scope)
            open_review.assert_called_once_with(scope)
            self.assertEqual(window._page_return_button.text(), "返回数据概览")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), dashboard)
            restore_focus.assert_called_once_with(reconciliation=True)

    def test_dashboard_pending_review_returns_to_its_shortcut(self):
        window = self.window
        dashboard = window.reception_dashboard_view
        workspace = window.learning_workspace_view
        window.switchTo(dashboard)
        with (patch.object(workspace, "open_pending_reviews", create=True) as open_review,
              patch.object(dashboard, "focus_pending_review_shortcut") as restore_focus):
            dashboard.open_pending_reviews.emit()
            open_review.assert_called_once_with()
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            self.assertEqual(window._page_return_button.text(), "返回数据概览")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), dashboard)
            restore_focus.assert_called_once_with()

    def test_rejected_dashboard_history_keeps_return_control_and_reports_failure(self):
        from ui.reply_quality_history import ConfirmedReplyScope

        window = self.window
        dashboard = window.reception_dashboard_view
        window.switchTo(dashboard)
        scope = ConfirmedReplyScope(100, 200)
        with patch.object(window.reply_quality_view, "show_dashboard_history", return_value=False):
            self.assertFalse(window._open_dashboard_confirmed_replies(scope))
        self.assertEqual(window._page_return_button.text(), "返回数据概览")
        self.assertIn("暂未打开所选范围的回执", window._page_return_status.text())
        window._page_return_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), dashboard)

    def test_quality_platform_answers_opens_the_exact_history_scope_from_quality(self):
        from ui.reply_quality_history import ConfirmedReplyScope

        window = self.window
        quality = window.reply_quality_view
        workspace = window.learning_workspace_view
        scope = ConfirmedReplyScope(None, None, platform="pinduoduo")
        with (patch.object(workspace, "show_reconciliation_history", create=True, return_value=True) as open_history,
              patch.object(quality, "show_dashboard_history", return_value=True)):
            window.switchTo(window.reception_dashboard_view)
            quality.platform_answers_requested.emit(scope)
            open_history.assert_not_called()
            self.assertTrue(window._open_dashboard_confirmed_replies(scope))
            quality.platform_answers_requested.emit(scope)
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            open_history.assert_called_once_with(scope, kind="answer_present", title="质检筛选")
            self.assertEqual(window._page_return_button.text(), "返回回复质检")
            self.assertTrue(window._return_to_origin())
            self.assertIs(window.stackedWidget.currentWidget(), quality)
            self.assertEqual(window._page_return_button.text(), "返回数据概览")
            self.assertTrue(window._return_to_origin())
            self.assertIs(window.stackedWidget.currentWidget(), window.reception_dashboard_view)

    def test_shop_reconciliation_returns_without_resetting_the_manager_filters(self):
        from ui.reply_quality_history import ConfirmedReplyScope

        window = self.window
        manager = window.reception_shop_manager_view
        workspace = window.learning_workspace_view
        scope = ConfirmedReplyScope(None, None, ("pinduoduo", "official-shop"))
        return_button = Mock()
        return_button.isVisible.return_value = True
        with patch.object(workspace, "show_reconciliation_history", create=True) as show, \
             patch.object(workspace, "review_history_return_manager", return_button, create=True):
            window.switchTo(manager)
            manager.reconciliation_button = QPushButton("本店对账", manager)
            manager.reconciliation_button.show()
            manager.search_edit = QPushButton("搜索店铺", manager)
            manager.search_edit.show()
            manager.select_current_shop.reset_mock()
            manager.store_reconciliation_requested.emit(scope, lambda: True)
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            show.assert_called_once_with(scope, kind="unverified", title="店铺筛选", from_shop_manager=True)
            workspace.return_to_shop_manager_requested.emit()
            self.assertTrue(manager.reconciliation_button.hasFocus())
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            manager.select_current_shop.assert_not_called()
            manager.store_reconciliation_requested.emit(scope, lambda: True)
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            manager.reconciliation_button.setEnabled(False)
            workspace.return_to_shop_manager_requested.emit()
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            self.assertTrue(manager.search_edit.hasFocus())
            manager.select_current_shop.assert_not_called()
            show.reset_mock()
            manager.store_reconciliation_requested.emit(scope, Mock(side_effect=[True, False]))
            show.assert_not_called()
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            manager.select_current_shop.assert_not_called()

    def test_quality_model_diagnostics_returns_to_the_same_quality_view(self):
        window = self.window
        quality = window.reply_quality_view
        settings = window.settingInterface
        button = Mock()
        button.isVisible.return_value = True
        card = types.SimpleNamespace(return_to_quality_button=button)
        with patch.object(settings, "show_reply_generation_diagnostics", create=True) as show, \
             patch.object(settings, "saved_model_diagnostics_card", card, create=True):
            window.switchTo(window.reception_dashboard_view)
            quality.model_diagnostics_requested.emit()
            show.assert_not_called()
            window.switchTo(quality)
            dashboard = window.reception_dashboard_view
            window._show_page_return(dashboard, quality, window._navigation_sequence, '返回数据概览', '', None)
            quality.search_edit.setText("待查关键词")
            quality.model_diagnostics_requested.emit()
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            show.assert_called_once_with()
            with patch.object(quality.search_edit, "isVisible", return_value=True), \
                 patch.object(quality.search_edit, "setFocus") as restore_focus:
                self.assertEqual(window._page_return_button.text(), '返回回复质检')
                window._page_return_button.click()
                restore_focus.assert_called_once_with(Qt.FocusReason.OtherFocusReason)
            self.assertIs(window.stackedWidget.currentWidget(), quality)
            self.assertEqual(quality.search_edit.text(), "待查关键词")
            quality.table.setRowCount(1)
            self.assertEqual(window._page_return_button.text(), '返回数据概览')
            selected = QTableWidgetItem("需继续核对的回复")
            quality.table.setItem(0, 4, selected)
            quality.table.setCurrentItem(selected)
            quality.model_diagnostics_requested.emit()
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            with patch.object(quality.table, "isVisible", return_value=True), \
                 patch.object(quality.table, "setFocus") as restore_focus, \
                 patch.object(quality.table, "scrollToItem") as reveal_row:
                self.assertTrue(window._return_from_model_diagnostics())
                restore_focus.assert_called_once_with(Qt.FocusReason.OtherFocusReason)
                reveal_row.assert_called_once_with(selected)
            self.assertIs(quality.table.currentItem(), selected)

    def test_ledger_conversation_stays_bound_to_the_workspace_navigation(self):
        from ui.reply_quality_history import ReconciliationConversation, ReconciliationTarget

        window = self.window
        workspace = window.learning_workspace_view
        reception = window.native_reception_view
        link = ReconciliationConversation(ReconciliationTarget("1" * 64, "douyin", "shop", "buyer"),
                                          "agent", "conversation", "source")
        resume = Mock()
        window.switchTo(workspace)
        self.assertTrue(window._page_return_bar.isHidden())
        with patch("ui.reception_ledger_navigation.open_ledger_conversation") as open_original, \
             patch.object(workspace, "prepare_ledger_return", return_value=resume, create=True):
            workspace.reconciliation_conversation_requested.emit(link)
            self.assertIs(window.stackedWidget.currentWidget(), reception)
            self.assertEqual(open_original.call_args.args[:2], (reception, link))
            current = open_original.call_args.args[2]
            report = open_original.call_args.kwargs["report"]
            self.assertTrue(current())
            self.assertTrue(window._page_return_bar.isVisible())
            self.assertEqual(window._page_return_button.text(), "返回账本")
            report("当前平台输入框有草稿或附件，请处理后再打开原会话。")
            self.assertIn("草稿", window._page_return_status.text())
            window._page_return_button.setFocus()
            QTest.keyClick(window._page_return_button, Qt.Key.Key_Space)
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            self.assertTrue(window._page_return_bar.isHidden())
            resume.assert_called_once_with()
            self.assertFalse(current())
            window.switchTo(window.reception_dashboard_view)
            report("过时的会话定位结果")
            self.assertNotIn("过时", window._page_return_status.text())
            workspace.reconciliation_conversation_requested.emit(link)
            open_original.assert_called_once()

    def test_confirmed_reply_conversation_stays_bound_to_quality_navigation(self):
        from ui.reply_quality_history import ReconciliationConversation, ReconciliationTarget

        window = self.window
        quality = window.reply_quality_view
        reception = window.native_reception_view
        link = ReconciliationConversation(ReconciliationTarget("2" * 64, "pinduoduo", "shop", "buyer"),
                                          "agent", "conversation", "source")
        window.switchTo(window.learning_workspace_view)
        with patch("ui.reception_ledger_navigation.open_ledger_conversation") as open_original:
            quality.confirmed_conversation_requested.emit(link)
            open_original.assert_not_called()
            window.switchTo(quality)
            quality.confirmed_conversation_requested.emit(link)
            self.assertIs(window.stackedWidget.currentWidget(), reception)
            self.assertEqual(open_original.call_args.args[:2], (reception, link))
            current = open_original.call_args.args[2]
            self.assertTrue(current())
            self.assertEqual(window._page_return_button.text(), "返回质检")
            self.assertTrue(window._page_return_button.isVisible())
            quality.search_edit.setText("原查询")
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), quality)
            self.assertEqual(quality.search_edit.text(), "原查询")
            self.assertFalse(current())
            self.assertTrue(window._page_return_bar.isHidden())
            quality.confirmed_conversation_requested.emit(link)
            later_current = open_original.call_args.args[2]
            self.assertTrue(later_current())
            window.switchTo(window.reception_dashboard_view)
            self.assertFalse(later_current())
            self.assertTrue(window._page_return_bar.isHidden())
            self.assertFalse(window._return_to_origin())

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
        window.switchTo(window.native_reception_view)
        for route in ("AI记录", "评价恢复", "补偿策略", "关键词", "旧版账号",
                      "customer_workspace", "review_recovery", "compensation_policy", "keyword_manager"):
            with self.subTest(route=route):
                self.assertFalse(window.open_tool(route))
                self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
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
            self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.StrongFocus)
            QTest.keyClick(button, Qt.Key.Key_Space)
            self.assertIs(window.stackedWidget.currentWidget(), page)
        with patch.object(window, "showQRCode") as contact:
            window.titleBar.shortcut_buttons["contact"].click()
            contact.assert_called_once_with(target=window.titleBar)
        for key, page in {**targets, "strategy": window.reception_strategy_editor_view,
                          "scope": window.auto_reply_policy_view}.items():
            window.native_reception_view.tool_requested.emit(key)
            self.assertIs(window.stackedWidget.currentWidget(), page)
        window.native_reception_view.strategy_session_id = "selected-store"
        window.native_reception_view.tool_requested.emit("shop_strategy")
        self.assertIs(window.stackedWidget.currentWidget(), window.reception_strategy_editor_view)
        show_rules = window.reception_strategy_editor_view.show_shop_rules
        show_rules.assert_called_once()
        self.assertEqual(show_rules.call_args.args, ("selected-store",))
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

    def test_global_fallback_shortcut_opens_section_only_from_reception(self):
        window = self.window
        reception = window.native_reception_view
        settings = window.settingInterface
        with patch.object(settings, "open_settings_section", create=True) as select:
            window.switchTo(window.manual_view)
            reception.tool_requested.emit("global_fallback_settings")
            self.assertIs(window.stackedWidget.currentWidget(), window.manual_view)
            select.assert_not_called()

            window.switchTo(reception)
            reception.tool_requested.emit("global_fallback_settings")
            self.assertIs(window.stackedWidget.currentWidget(), settings)
            select.assert_called_once_with("全局兜底设置")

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

    def test_narrow_ai_return_restores_reception_without_pausing_it(self):
        window = self.window
        window.setMinimumWidth(760)
        window.resize(780, 600)
        window.switchTo(window.knowledge_view)
        self.app.processEvents()
        selector = window._compact_ai_selector
        back = window.findChild(QPushButton, "compact-ai-return-chat")
        self.assertTrue(selector.isVisible())
        self.assertEqual(selector.currentData(), window.knowledge_view.objectName())
        self.assertTrue(back.isVisible())
        self.assertFalse(selector.geometry().intersects(back.geometry()))
        shop_route = window._ai_workspace_routes[window.reception_shop_manager_view]
        shop_index = selector.findData(shop_route)
        self.assertGreaterEqual(shop_index, 0)
        with patch.object(window, "switchTo", return_value=False):
            selector.setCurrentIndex(shop_index)
            selector.activated.emit(shop_index)
        self.assertIs(window.stackedWidget.currentWidget(), window.knowledge_view)
        self.assertEqual(selector.currentData(), window.knowledge_view.objectName())
        selector.setCurrentIndex(shop_index)
        selector.activated.emit(shop_index)
        self.assertIs(window.stackedWidget.currentWidget(), window.reception_shop_manager_view)
        self.assertEqual(selector.currentData(), shop_route)
        window.switchTo(window.knowledge_view)
        window.resize(960, 600)
        self.app.processEvents()
        self.assertIs(window.stackedWidget.currentWidget(), window.knowledge_view)
        self.assertTrue(window.navigationInterface.isVisible())
        self.assertFalse(back.isVisible())
        window.switchTo(window.reception_shop_manager_view)
        self.assertEqual(selector.currentData(), shop_route)
        window.switchTo(window.knowledge_view)
        self.assertEqual(selector.currentData(), window.knowledge_view.objectName())
        window.resize(780, 600)
        self.app.processEvents()
        self.assertTrue(back.isVisible())
        self.assertEqual(selector.currentData(), window.knowledge_view.objectName())
        selector.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(selector, Qt.Key.Key_Home)
        first_route = selector.itemData(0)
        first_page = next(page for page, route in window._ai_workspace_routes.items() if route == first_route)
        self.assertIs(window.stackedWidget.currentWidget(), first_page)
        self.assertEqual(selector.currentData(), first_route)
        QTest.keyClick(selector, Qt.Key.Key_End)
        last_route = selector.itemData(selector.count() - 1)
        last_page = next(page for page, route in window._ai_workspace_routes.items() if route == last_route)
        self.assertIs(window.stackedWidget.currentWidget(), last_page)
        self.assertEqual(selector.currentData(), last_route)
        self.assertIn("End", selector.accessibleDescription())
        QTest.keyClick(back, Qt.Key.Key_Space)
        self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
        self.assertFalse(back.isVisible())
        self.assertEqual(selector.currentIndex(), -1)
        self.assertEqual(window.stackedWidget.accessibleDescription(), "")
        window.native_reception_view.pause_native_auto.assert_not_called()
        window.native_reception_view.pause_native_scope.assert_not_called()

    def test_ai_rail_opens_core_pages_at_minimum_window_size(self):
        window = self.window
        window.resize(1480, 768)
        window.switchTo(window.settingInterface)
        self.app.setActiveWindow(window)
        self.app.processEvents()
        header_return = window.titleBar.shortcut_buttons["chat"]
        header_return.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(header_return.hasFocus())
        window.switchTo(window.reception_pacing_view)
        self.app.processEvents()
        self.assertTrue(window.return_to_chat_button.hasFocus())
        window.resize(880, 600)
        window.switchTo(window.knowledge_view)
        self.app.processEvents()
        self.assertEqual(window.width(), 880)
        self.assertTrue(window.navigationInterface.isVisible())
        for page, route in window._ai_workspace_routes.items():
            with self.subTest(page=page.objectName()):
                item = window.navigationInterface.widget(route)
                window.navigationInterface.panel.scrollArea.ensureWidgetVisible(item.itemWidget)
                self.app.processEvents()
                self.assertTrue(item.itemWidget.isVisible())
                QTest.mouseClick(item.itemWidget, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertIs(window.stackedWidget.currentWidget(), page)
                self.assertTrue(item.isSelected)
                self.assertEqual(window._compact_ai_selector.currentData(), route)
                stack = window.stackedWidget
                self.assertGreaterEqual(stack.y(), window.titleBar.height())
                self.assertLessEqual(stack.x() + stack.width(), window.width())
        scroll = window.navigationInterface.panel.scrollArea
        scroll.verticalScrollBar().setValue(0)
        window.switchTo(window.reception_pacing_view)
        self.app.processEvents()
        route = window._ai_workspace_routes[window.reception_pacing_view]
        self.assertTrue(window.return_to_chat_button.isVisible())
        self.assertTrue(window.titleBar.shortcut_buttons["chat"].isHidden())
        item = window.navigationInterface.widget(route)
        self.assertEqual(item.itemWidget.accessibleName(), "回复节奏")
        self.assertEqual(item.itemWidget.accessibleDescription(), "高风险复核、等待延时与未答超时兜底")
        self.assertEqual(window.stackedWidget.accessibleDescription(), "AI 配置，当前页面：回复节奏")
        viewport = scroll.viewport()
        visible_rect = item.rect().translated(item.mapTo(viewport, item.rect().topLeft()))
        self.assertTrue(viewport.rect().contains(visible_rect))
        content = scroll.widget()
        bar = scroll.verticalScrollBar()
        selected_top = item.mapTo(content, item.rect().topLeft()).y()
        layout = window.navigationInterface.panel.scrollLayout
        rows = (layout.itemAt(index).widget() for index in range(layout.count()))
        for row in rows:
            if row is None or row.isHidden() or row is item:
                continue
            top = row.mapTo(content, row.rect().topLeft()).y()
            if (top < selected_top and top + 1 <= bar.maximum() and row.height() > 1
                    and selected_top + item.height() <= top + viewport.height()):
                bar.setValue(top + 1)
                window._sync_shell_navigation()
                self.assertEqual(bar.value(), top)
                break
        else:
            self.fail("No partially visible rail row could be staged")
        from ui.reception_status_reporter import _reply_pacing_navigation
        host = types.SimpleNamespace(window=lambda: window)
        self.assertEqual(_reply_pacing_navigation(host),
                         {"mode": "rail", "selected": True, "entry_visible": True})
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Space):
            window.switchTo(window.knowledge_view)
            scroll.ensureWidgetVisible(item.itemWidget)
            item.itemWidget.setFocus(Qt.FocusReason.TabFocusReason)
            self.app.processEvents()
            self.assertTrue(item.itemWidget.hasFocus())
            QTest.keyClick(item.itemWidget, key)
            self.app.processEvents()
            self.assertIs(window.stackedWidget.currentWidget(), window.reception_pacing_view)
        window.setMinimumWidth(760)
        window.resize(780, 600)
        self.app.processEvents()
        self.assertEqual(_reply_pacing_navigation(host),
                         {"mode": "compact", "selected": True, "entry_visible": True})
        self.assertTrue(window._compact_ai_navigation.findChild(QPushButton, "compact-ai-return-chat").isVisible())
        self.assertTrue(window.titleBar.shortcut_buttons["chat"].isHidden())
        self.assertEqual(window.stackedWidget.accessibleDescription(), "AI 配置，当前页面：回复节奏")
        window.switchTo(window.knowledge_view)
        self.assertEqual(window.stackedWidget.accessibleDescription(), "AI 配置，当前页面：AI产品学习")
        self.assertEqual(_reply_pacing_navigation(host), {"mode": "inactive"})
        self.assertEqual(_reply_pacing_navigation(types.SimpleNamespace()), {"mode": "unavailable"})
        window.switchTo(window.settingInterface)
        self.assertEqual(window.stackedWidget.accessibleDescription(), "")
        window.switchTo(window.reception_pacing_view)
        self.assertEqual(window.stackedWidget.accessibleDescription(), "AI 配置，当前页面：回复节奏")
        window.native_reception_view.pause_native_auto.assert_not_called()
        window.native_reception_view.pause_native_scope.assert_not_called()

    def test_compact_labels_fit_and_header_does_not_cover_content(self):
        window = self.window
        window.switchTo(window.knowledge_view)
        self.app.processEvents()
        self.assertEqual(window.titleBar.height(), 75)
        self.assertEqual(window.titleBar.geometry().x(), 0)
        self.assertEqual(window.titleBar.width(), window.width())
        self.assertTrue(window.navigationInterface.isVisible())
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
                self.assertFalse(window.navigationInterface.isHidden())
                self.assertGreater(window.stackedWidget.x(), 0)
                management_width = window.stackedWidget.width()
                window.switchTo(reception)
                self.app.processEvents()
                self.assertTrue(window.navigationInterface.isHidden())
                self.assertEqual(window.stackedWidget.x(), 0)
                self.assertGreater(window.stackedWidget.width(), management_width)
                self.assertEqual(window.titleBar.height(), 75)
                self.assertIs(window.native_reception_view, reception)
        reception.pause_native_auto.assert_not_called()
        reception.dispose.assert_not_called()

    def test_reference_window_size_is_normal_centered_and_fits_available_screen(self):
        window = self.window
        for area in (QRect(0, 0, 1920, 1040), QRect(0, 0, 1280, 680), QRect(-1920, 0, 1920, 1040),
                     QRect(0, 0, 840, 560)):
            with self.subTest(area=area):
                screen = Mock()
                screen.availableGeometry.return_value = area
                with patch.object(window, "screen", return_value=screen):
                    MainWindow.initWindow(window)
                self.app.processEvents()
                self.assertFalse(window.isMaximized())
                self.assertEqual(window.width(), min(1480, area.width()))
                self.assertEqual(window.height(), min(768, area.height()))
                self.assertEqual(window.minimumWidth(), min(880, area.width()))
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
        for page in pages:
            actions[page.objectName()].trigger()
            self.app.processEvents()
            self.assertIs(window.stackedWidget.currentWidget(), page)
            has_ai_rail = page not in (window.manual_view, window.settingInterface)
            self.assertEqual(window.navigationInterface.isHidden(), not has_ai_rail, page.objectName())
            if has_ai_rail:
                self.assertTrue(window.navigationInterface.widget(page.objectName()).isSelected)
        for attr, route in (("power_usage_view", "quota_detail"), ("invite_reward_view", "invite_reward"),
                            ("contact_us_view", "contact_us")):
            page = getattr(window, attr)
            window.switchTo(page)
            self.app.processEvents()
            self.assertTrue(window.navigationInterface.isVisible())
            self.assertTrue(window.navigationInterface.widget(route).isSelected)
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
        self.assertTrue(window.navigationInterface.isVisible())
        self.assertIs(create.call_args.kwargs["target"], window.titleBar)
        self.assertIs(window.stackedWidget.currentWidget(), window.knowledge_view)

    def test_delayed_startup_does_not_replace_selected_configuration_page(self):
        window = self.window
        window.switchTo(window.knowledge_view)
        window._show_initial_reception()
        QTest.qWait(600)
        self.assertIs(window.stackedWidget.currentWidget(), window.knowledge_view)
        self.assertFalse(window.navigationInterface.isHidden())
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
