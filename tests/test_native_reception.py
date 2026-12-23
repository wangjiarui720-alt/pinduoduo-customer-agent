import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import asyncio
import threading
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt, QPoint, pyqtSignal, QCoreApplication, QEvent, QElapsedTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget, QLabel, QPlainTextEdit, QPushButton
from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI, ReceptionDraftWorker, _PENDING_DETAIL_SKIP_KEYS


class FakeBrowser(QWidget):
    page_state = pyqtSignal(str, str)
    page_title = pyqtSignal(str)
    avatar_ready = pyqtSignal(str, str)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.loads = 0
        self.opens = 0
        self.disposed = False
        self.selected = "客户选中的问题"

    def open(self):
        self.opens += 1
        if not self.loads:
            self.loads += 1
            self.page_state.emit("ready", "页面已就绪")

    def reload(self):
        self.loads += 1

    def selected_text(self):
        return self.selected

    def dispose(self):
        self.disposed = True


class ZoomBrowser(FakeBrowser):
    page_zoom_changed = pyqtSignal(float)

    def __init__(self, session, parent=None):
        super().__init__(session, parent)
        self.zoom_mode = None
        self.zoom_factor = 0.82

    def set_page_zoom(self, mode):
        self.zoom_mode = mode
        self.zoom_factor = 0.82 if mode is None else mode
        self.page_zoom_changed.emit(self.zoom_factor)

    def page_zoom_mode(self):
        return self.zoom_mode

    def page_zoom_factor(self):
        return self.zoom_factor


class NativeReceptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("pinduoduo", "测试店铺A")
        self.b = self.registry.create("douyin", "测试店铺B")
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser, import_legacy=False)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        # _navigate_platform 失败分支可能弹出 _HumanInterventionPopup 等
        # 独立顶层弹窗（如 shop_login=None 时）；不关闭会以活动 popup 身份
        # 挡住后续用例的 QMenu.show()（Qt 单活动 popup 规则），造成顺序
        # 耦合失败（login_navigation_truth 的 tools 菜单 4F）。
        for widget in self.app.topLevelWidgets():
            if widget.isVisible() and widget.isWindow() and widget is not self.ui:
                widget.close()
        self.app.processEvents()
        self.folder.cleanup()

    def test_risk_review_tooltip_does_not_claim_delivery_or_available_actions(self):
        tooltip = self.ui.risk_review_button.toolTip()
        self.assertIn("发送状态", tooltip)
        self.assertIn("未确认", tooltip)
        self.assertIn("核对平台", tooltip)
        self.assertIn("操作暂不可用", tooltip)
        self.assertNotIn("回复已先发出", tooltip)

    def test_page_probe_initial_tooltip_states_verification_limit(self):
        tooltip = self.ui.page_probe_button.toolTip()
        for word in ("只读", "不证明", "实时消息接收", "发送", "送达", "实际验收"):
            self.assertIn(word, tooltip)

    def test_add_shop_cancel_keeps_registry_and_active_page(self):
        from PyQt6.QtWidgets import QDialog
        self.ui.open_session(self.a["session_id"])
        page = self.ui.pages.currentWidget()
        before = self.registry.list_sessions()
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected), \
                patch.object(self.ui, "create_shop") as create:
            self.ui.open_add_shop(platform="douyin")
        create.assert_not_called()
        self.assertEqual(self.registry.list_sessions(), before)
        self.assertIs(self.ui.pages.currentWidget(), page)

    def test_add_shop_reveals_new_store_without_losing_previous_draft(self):
        self.ui.open_session(self.a["session_id"])
        self.ui.draft_text.setPlainText("原店未发送草稿")
        self.ui.search.setText("不匹配新店的旧搜索")
        self.ui.session_filter.setCurrentIndex(0)
        created = self.ui.create_shop("douyin", "新增测试店")
        self.assertEqual(self.ui.current_session_id, created["session_id"])
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), created["session_id"])
        self.assertEqual(self.ui.session_filter.tabData(self.ui.session_filter.currentIndex()), "pending")
        self.assertEqual(self.ui.search.text(), "")
        self.ui.open_session(self.a["session_id"])
        self.assertEqual(self.ui.draft_text.toPlainText(), "原店未发送草稿")

    def test_pending_label_describes_verification_without_changing_filter(self):
        self.ui.open_session(self.a['session_id'])
        self.ui.draft_text.setPlainText('当前店草稿')
        page = self.ui.pages.currentWidget()
        pending_index = next(i for i in range(self.ui.session_filter.count())
                             if self.ui.session_filter.tabData(i) == 'pending')
        with patch.object(self.ui, '_session_flags', side_effect=lambda session: {
                'all': True, 'duty': False,
                'verified': session['session_id'] == self.a['session_id'],
                'pending': session['session_id'] != self.a['session_id'],
                'observing': False, 'login_required': False, '_status_read_failed': False}):
            self.ui.session_filter.setCurrentIndex(pending_index)
            self.ui.refresh_sessions()
            self.assertEqual(self.ui.session_filter.tabText(pending_index), '未通过核验 1')
            self.assertIn('未登录、待核验和账号不匹配', self.ui.session_filter.tabToolTip(pending_index))
            self.assertIn('不代表已退出平台', self.ui.session_filter.tabToolTip(pending_index))
            ids = [self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole)
                   for i in range(self.ui.shop_list.count())]
            self.assertIn(self.b['session_id'], ids)
            self.assertNotIn(self.a['session_id'], ids)
            self.assertEqual(self.ui.current_session_id, self.a['session_id'])
            self.assertIs(self.ui.pages.currentWidget(), page)
            self.assertEqual(self.ui.draft_text.toPlainText(), '当前店草稿')

    def test_pending_flag_includes_unverified_and_mismatch_across_platforms(self):
        for session in (self.a, self.b):
            sid, platform = session['session_id'], session['platform']
            self.registry.bind_verified_identity(sid, {'success': True, 'platform': platform,
                'shop_id': 'shop-' + platform, 'user_id': 'operator-' + platform})
            self.ui.open_session(sid)
            self.ui.browsers[sid].current_route_kind = 'chat_url'
            current = self.registry.get(sid)
            for state, expected in (('mismatch', True), ('unverified', True), ('verified', False)):
                self.ui.account_states[sid] = state
                flags = self.ui._session_flags(current)
                self.assertEqual(flags['pending'], expected, (platform, state))
                self.assertEqual(flags['verified'], not expected, (platform, state))

    def test_pdd_reconnect_excludes_duty_without_losing_verified_identity(self):
        sid = self.a["session_id"]
        self.registry.bind_verified_identity(sid, {
            "success": True, "platform": "pinduoduo",
            "shop_id": "synthetic-shop", "user_id": "synthetic-operator",
        })
        self.ui.open_session(sid)
        self.ui.browsers[sid].current_route_kind = "chat_url"
        self.ui.account_states[sid] = "verified"
        session = self.registry.get(sid)
        status = {"enabled": True, "ready": True}
        fleet = SimpleNamespace(
            store_metadata=lambda _: status,
            pdd=SimpleNamespace(backend_session_binding=lambda _: None),
        )
        with patch.object(self.ui, "fleet", fleet):
            for phase, reconnecting, on_duty in (
                ("RUNNING", False, True),
                ("RECONNECTING", False, False),
                ("RUNNING", True, False),
                ("RUNNING", False, True),
            ):
                with self.subTest(phase=phase, reconnecting=reconnecting):
                    status.update(phase=phase, reconnecting=reconnecting)
                    flags = self.ui._session_flags(session)
                    self.assertTrue(flags["verified"])
                    self.assertFalse(flags["pending"])
                    self.assertIs(flags["duty"], on_duty)

    def test_failed_status_refresh_does_not_turn_unknown_into_empty_pending(self):
        self.ui.open_session(self.a['session_id'])
        self.ui.draft_text.setPlainText('当前店草稿')
        page = self.ui.pages.currentWidget()
        pending_index = next(i for i in range(self.ui.session_filter.count())
                             if self.ui.session_filter.tabData(i) == 'pending')
        self.ui.session_filter.setCurrentIndex(pending_index)
        with patch.object(self.ui, '_session_flags', return_value={
                'all': True, 'duty': False, 'verified': False, 'pending': True,
                'observing': False, 'login_required': False, '_status_read_failed': True}):
            self.ui.refresh_sessions()
        self.assertTrue(self.ui._shop_list_read_failed)
        self.assertEqual(self.ui.current_session_id, self.a['session_id'])
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), '当前店草稿')

    def test_platform_heading_cannot_open_a_null_shop(self):
        heading = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                       if str(self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) or "").startswith("group:"))
        platform = str(heading.data(Qt.ItemDataRole.UserRole)).split(":", 1)[1]
        before = self.ui.shop_list.count()
        with patch.object(self.ui, "open_session") as open_page:
            self.ui._selection_changed(heading, None)
            self.ui._request_reception_item(heading)
        open_page.assert_not_called()
        # 分组标题只折叠/展开本平台店铺，不切换当前店铺。
        self.assertIn(platform, self.ui._collapsed_platforms)
        self.assertLessEqual(self.ui.shop_list.count(), before)
        # 列表重建后旧项已被删除：展开要用新列表里的标题项。
        heading = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                       if str(self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) or "") == f"group:{platform}")
        self.ui._request_reception_item(heading)
        self.assertNotIn(platform, self.ui._collapsed_platforms)
        self.assertEqual(self.ui.shop_list.count(), before)

    def test_card_management_entry_does_not_open_or_arm_another_shop(self):
        self.ui.open_session(self.a["session_id"])
        self.ui.draft_text.setPlainText("保留草稿")
        routes = []
        self.ui.tool_requested.connect(routes.append)
        with patch.object(self.ui, "open_session") as open_page, \
                patch.object(self.ui.auto_controller, "set_enabled") as enable:
            self.ui._open_shop_management(self.b["session_id"])
        self.assertEqual(routes, ["shop_manager"])
        self.assertEqual(self.ui.management_session_id, self.b["session_id"])
        self.assertEqual(self.ui.current_session_id, self.a["session_id"])
        self.assertEqual(self.ui.draft_text.toPlainText(), "保留草稿")
        open_page.assert_not_called()
        enable.assert_not_called()

    def test_add_shop_accept_uses_selected_platform_and_trimmed_note(self):
        from PyQt6.QtWidgets import QDialog
        dialog, platform, name = self.ui._build_add_shop_dialog("pinduoduo")
        name.setText("  新店备注  ")
        with patch.object(self.ui, "_build_add_shop_dialog", return_value=(dialog, platform, name)), \
                patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
                patch.object(self.ui, "create_shop") as create:
            self.ui.open_add_shop()
        create.assert_called_once_with("pinduoduo", "新店备注")
        dialog.deleteLater()

    def test_collapsing_shops_reclaims_width_without_changing_page_or_drafts(self):
        self.ui.resize(1320, 780)
        self.ui.show()
        self.ui.open_session(self.a["session_id"])
        self.ui.source_text.setPlainText("未发送的人工问题")
        self.ui.draft_text.setPlainText("未发送的草稿")
        self.app.processEvents()
        browser = self.ui.pages.currentWidget()
        sizes = self.ui._splitter.sizes()
        with patch.object(self.ui.auto_controller, "set_enabled") as enable:
            self.ui.shops_button.click()
            self.app.processEvents()
            self.assertTrue(self.ui.shops_panel.isHidden())
            self.assertGreater(self.ui._splitter.sizes()[1], sizes[1] + 200)
            self.assertEqual(self.ui.shops_button.accessibleName(), "展开店铺")
            self.assertTrue(self.ui.shops_restore_button.isVisible())
            self.ui.shops_restore_button.click()
            self.app.processEvents()
            self.assertFalse(self.ui.shops_panel.isHidden())
            self.assertAlmostEqual(self.ui._splitter.sizes()[0], sizes[0], delta=4)
            self.assertIs(self.ui.pages.currentWidget(), browser)
            self.assertEqual(browser.loads, 1)
            self.assertEqual(self.ui.current_session_id, self.a["session_id"])
            self.assertEqual(self.ui.source_text.toPlainText(), "未发送的人工问题")
            self.assertEqual(self.ui.draft_text.toPlainText(), "未发送的草稿")
            enable.assert_not_called()

    def test_background_shop_creation_preserves_current_customer_and_draft(self):
        self.ui.open_session(self.a["session_id"])
        current = self.ui.pages.currentWidget()
        self.ui.source_text.setPlainText("当前客户的问题")
        self.ui.draft_text.setPlainText("当前人工草稿")
        with patch.object(self.registry, "touch") as touch:
            background = self.ui.ensure_session_browser(self.b["session_id"])
            background.open()
            self.assertIs(self.ui.ensure_session_browser(self.b["session_id"]), background)
            touch.assert_not_called()
        self.assertEqual(background.loads, 1)
        self.assertEqual(self.ui.current_session_id, self.a["session_id"])
        self.assertIs(self.ui.pages.currentWidget(), current)
        self.assertEqual(self.ui.source_text.toPlainText(), "当前客户的问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "当前人工草稿")

    def test_background_pages_keep_real_layout_without_covering_current_shop(self):
        self.ui.resize(1320, 780)
        self.ui.show()
        self.ui.open_session(self.a["session_id"])
        self.app.processEvents()
        current = self.ui.pages.currentWidget()
        self.ui.source_text.setPlainText("当前问题保留")
        self.ui.draft_text.setPlainText("未发送草稿保留")
        background = self.ui.ensure_session_browser(self.b["session_id"])
        background.open()
        self.app.processEvents()
        self.assertTrue(current.isVisible())
        self.assertTrue(background.isVisible())
        self.assertEqual(background.geometry(), current.geometry())
        self.assertGreater(background.height(), 500)
        self.assertIs(self.ui.pages.currentWidget(), current)
        self.assertIs(self.ui.pages.childAt(self.ui.pages.rect().center()), current)
        self.assertEqual(self.ui.current_session_id, self.a["session_id"])
        self.assertEqual(self.ui.source_text.toPlainText(), "当前问题保留")
        self.assertEqual(self.ui.draft_text.toPlainText(), "未发送草稿保留")
        self.assertEqual(current.loads, 1)

    def test_page_selection_still_raises_one_shop_and_empty_page_is_opaque(self):
        self.ui.resize(1320, 780)
        self.ui.show()
        self.ui.open_session(self.a["session_id"])
        self.ui.ensure_session_browser(self.b["session_id"])
        self.app.processEvents()
        self.ui.open_session(self.b["session_id"])
        self.app.processEvents()
        target = self.ui.browsers[self.b["session_id"]]
        self.assertIs(self.ui.pages.currentWidget(), target)
        self.assertIs(self.ui.pages.childAt(self.ui.pages.rect().center()), target)
        self.ui.pages.setCurrentWidget(self.ui.empty)
        self.app.processEvents()
        self.assertTrue(self.ui.empty.autoFillBackground())
        self.assertTrue(self.ui.empty.isVisible())

    def test_compact_sidebar_leaves_platform_full_height_and_preserves_tools(self):
        self.ui.resize(1458, 605)
        self.ui.open_session(self.a["session_id"])
        self.ui.show()
        self.app.processEvents()
        browser = self.ui.pages.currentWidget()
        self.assertEqual(self.ui.pages.y(), self.ui.workspace_header.height())
        self.assertEqual(self.ui.pages.height() + self.ui.workspace_header.height(),
                         self.ui.workspace_panel.height())
        self.assertEqual(self.ui.workspace_panel.height(), self.ui.height())
        self.assertLessEqual(self.ui.workspace_header.height(), 50)
        self.assertAlmostEqual(self.ui.shops_panel.width(), 280, delta=2)
        self.assertGreater(self.ui.shop_list.height(), 150)
        self.assertTrue(self.ui.reception_status_summary.isAncestorOf(self.ui.auto_reply_button))
        # 面板已整体隐藏，本店自动接待按钮不再可见（开关已并入店铺卡片）
        self.assertFalse(self.ui.auto_reply_button.isVisible())
        for control in (self.ui.ai_generation_button,
                        self.ui.ai_button, self.ui.auto_review_button,
                        self.ui.auto_status_label,
                        self.ui.login_button, self.ui.workbench_button,
                        self.ui.refresh_button,
                        self.ui.status, self.ui.reply_flow_label):
            self.assertTrue(self.ui._shop_tools_action.defaultWidget().isAncestorOf(control))
        self.assertTrue(self.ui.workspace_header.isAncestorOf(self.ui.page_zoom))
        self.assertTrue(self.ui.page_zoom.isVisible())
        # 面板已整体隐藏，不再参与侧栏纵向布局
        self.assertFalse(self.ui.reception_status_summary.isVisible())
        self.ui.auto_status_label.setText("完整的接待状态，用于核对当前处理结果。" * 10)
        self.app.processEvents()
        self.assertEqual(self.ui.auto_status_label.toolTip(), self.ui.auto_status_label.text())
        self.assertLessEqual(self.ui.auto_status_label.height(),
                             self.ui.auto_status_label.fontMetrics().lineSpacing() * 3 + 4)
        self.assertIs(self.ui.pages.currentWidget(), browser)
        self.assertEqual(browser.loads, 1)

    def test_fleet_startup_keeps_controls_in_tools_menu_not_desktop_windows(self):
        fleet = Mock()
        fleet.dispose.return_value = True
        bundle = SimpleNamespace(controller=Mock(), runtime=Mock(), source=Mock(),
                                 focus=Mock(), fleet_factory=lambda host: fleet)
        bundle.runtime.metadata.return_value = {'enabled': False, 'ready': False, 'phase': 'OFF'}
        bundle.source.dispose.return_value = True
        bundle.controller.dispose.return_value = True
        # This case checks placement of fleet controls. Alert presentation has
        # separate tests and can legitimately surface unavailable fixture data.
        pause_alert_refresh = patch.object(NativeReceptionUI, '_refresh_human_intervention')
        pause_alert_refresh.start()
        self.addCleanup(pause_alert_refresh.stop)
        before = set(self.app.topLevelWidgets())
        host = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
            import_legacy=False, enable_identity_probe=False, enable_cache_observer=False,
            store_runtime_factory=lambda _: bundle)
        try:
            host.resize(1480, 693)
            host.show()
            self.app.processEvents()
            self.assertIs(host.fleet, fleet)
            self.assertEqual(host.all_shops_start_button.text(), "全部店铺接待")
            self.assertTrue(host.shops_panel.isAncestorOf(host.all_shops_start_button))
            self.assertFalse(host.all_shops_start_button.isWindow())
            # 侧栏底部只留列表与留白：全部接待入口收进店铺工具菜单后不再单独显示。
            self.assertFalse(host.all_shops_start_button.isVisible())
            host.all_shops_start_button.click()
            fleet.start.assert_called_once_with()
            fleet.start.reset_mock()
            tools = host._shop_tools_action.defaultWidget()
            controls = (host.fleet_check_button, host.fleet_start_button, host.fleet_pause_button)
            start_help, pause_help = host.fleet_start_button.toolTip(), host.fleet_pause_button.toolTip()
            for help_text in (start_help, pause_help):
                self.assertIn("不受当前筛选限制", help_text)
                self.assertIn("逐店核验", help_text)
            self.assertIn("所有已添加的本地店铺", start_help)
            self.assertIn("JVE 仅提供建议", start_help)
            self.assertIn("已打开页面的接待控制器", pause_help)
            host.open_session(self.a["session_id"])
            page = host.pages.currentWidget()
            host.search.setText("筛选到不同店铺")
            self.assertEqual(host.current_session_id, self.a["session_id"])
            self.assertIs(host.pages.currentWidget(), page)
            host._update_shop_context_warning()
            self.assertEqual(host.fleet_pause_button.toolTip(), pause_help)
            for control in controls:
                self.assertTrue(tools.isAncestorOf(control))
                self.assertFalse(control.isWindow())
                self.assertFalse(control.isHidden())
                self.assertFalse(control.isVisible())  # menu remains closed
            self.assertEqual([w for w in self.app.topLevelWidgets()
                              if w not in before and w.isVisible()], [host])
            self.assertIs(host.platform_filter.parentWidget(), host.shop_sidebar_list)
            self.assertTrue(host.shops_panel.isAncestorOf(host.platform_filter))
            self.assertIs(host.shop_sidebar_stack.currentWidget(), host.shop_sidebar_list)
            # The fixture has two shop platforms, despite a larger catalog.
            self.assertTrue(host.platform_filter.isHidden())
            # Open the real menu without invoking its blocking exec loop.
            host.shop_tools_menu.popup(host.shop_tools_button.mapToGlobal(QPoint(0, 0)))
            self.app.processEvents()
            for control in controls:
                self.assertTrue(control.isVisible())
                self.assertTrue(tools.rect().contains(control.geometry()))
            host.fleet_check_button.click()
            host.fleet_start_button.click()
            host.fleet_pause_button.click()
            fleet.preflight.assert_called_once_with()
            fleet.start.assert_called_once_with()
            fleet.pause.assert_called_once_with(persist=True)
            self.assertEqual(host.current_session_id, self.a["session_id"])
            self.assertIs(host.pages.currentWidget(), page)
            with patch.dict(os.environ, {"VUTIDE_DOUYIN_PILOT_ONLY": "1"}):
                host._refresh_pilot_controls()
                self.assertFalse(host.fleet_start_button.isEnabled())
                self.assertIn("全部接待不可用", host.fleet_start_button.toolTip())
                self.assertIn("拼多多未开放", host.fleet_start_button.toolTip())
                self.assertEqual(host.fleet_pause_button.toolTip(), pause_help)
            host.shop_tools_menu.hide()
            host.hide()
            self.app.processEvents()
            self.assertFalse(any(w.isVisible() for w in self.app.topLevelWidgets()
                                 if w not in before))
        finally:
            host.dispose()
            host.close()
            host.deleteLater()
            self.app.processEvents()

    def test_smallest_window_keeps_sidebar_jve_and_tools_reachable(self):
        self.ui.resize(960, 525)
        self.ui.open_session(self.a["session_id"])
        self.ui.show()
        self.app.processEvents()
        browser = self.ui.pages.currentWidget()
        self.ui.source_text.setPlainText("保留本轮客户问题")
        self.ui.draft_text.setPlainText("保留尚未发送的草稿")
        self.ui.auto_status_label.setText("已提交的操作结果待核验，可能仍会完成，无法保证撤回；不重发。后续接待等待核验。")
        self.ui.ai_button.click()
        self.app.processEvents()
        self.assertEqual((self.ui.width(), self.ui.height()), (960, 525))
        scope_note = self.ui.findChild(QLabel, 'jveConversationScopeNote')
        self.assertIn('切换买家', scope_note.text())
        self.assertIn('不会自动关联会话', scope_note.text())
        self.assertIn('不会自动识别当前买家', scope_note.toolTip())
        self.assertTrue(scope_note.isVisible())
        self.assertGreaterEqual(scope_note.height(), scope_note.heightForWidth(scope_note.width()))
        # 店铺工具入口已从搜索行移除，改由「+」右键打开，这里校验「+」仍可点。
        for control in (self.ui.add_shop_button,
                        self.ui.generate_button, self.ui.copy_button):
            with self.subTest(control=control.objectName() or type(control).__name__):
                visible_rect = control.rect()
                visible_rect.moveTopLeft(control.mapTo(self.ui, QPoint()))
                self.assertTrue(control.isVisible())
                self.assertTrue(self.ui.rect().contains(visible_rect))
        self.ui.shop_tools_menu.popup(self.ui.add_shop_button.mapToGlobal(QPoint()))
        self.app.processEvents()
        try:
            tools = self.ui._shop_tools_action.defaultWidget()
            for control in (self.ui.ai_generation_button,
                            self.ui.ai_button, self.ui.auto_status_label, self.ui.auto_review_button,
                            self.ui.delete_shop_button, self.ui.login_button, self.ui.workbench_button,
                            self.ui.refresh_button,
                            self.ui.status, self.ui.reply_flow_label):
                tools.ensureWidgetVisible(control, 0, 4)
                self.app.processEvents()
                visible_rect = control.rect()
                visible_rect.moveTopLeft(control.mapTo(tools.viewport(), QPoint()))
                self.assertTrue(control.isVisible())
                self.assertTrue(tools.viewport().rect().contains(visible_rect))
            self.assertTrue(self.ui.page_zoom.isVisible())
            zoom_rect = self.ui.page_zoom.rect()
            zoom_rect.moveTopLeft(self.ui.page_zoom.mapTo(self.ui, QPoint()))
            self.assertTrue(self.ui.rect().contains(zoom_rect))
            self.assertIs(self.ui.pages.currentWidget(), browser)
            self.assertEqual(browser.loads, 1)
            self.assertEqual(self.ui.source_text.toPlainText(), "保留本轮客户问题")
            self.assertEqual(self.ui.draft_text.toPlainText(), "保留尚未发送的草稿")
        finally:
            self.ui.shop_tools_menu.hide()

    def test_long_jve_status_keeps_editors_and_copy_reachable(self):
        self.ui.resize(960, 525)
        self.ui.open_session(self.a['session_id'])
        self.ui.show()
        self.ui.ai_button.click()
        self.ui.draft_status.setText('长判断内容需要人工核对。' * 80)
        self.app.processEvents()
        self.assertEqual(self.ui.height(), 525)
        self.assertGreaterEqual(self.ui.draft_status.height(),
                                self.ui.draft_status.heightForWidth(self.ui.draft_status.width()))
        self.assertGreater(self.ui.draft_status_scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(self.ui.draft_status.toolTip(), self.ui.draft_status.text())
        QTest.keyClick(self.ui.draft_status_scroll, Qt.Key.Key_End)
        self.assertEqual(self.ui.draft_status_scroll.verticalScrollBar().value(),
                         self.ui.draft_status_scroll.verticalScrollBar().maximum())
        QTest.keyClick(self.ui.draft_status_scroll, Qt.Key.Key_Home)
        self.assertEqual(self.ui.draft_status_scroll.verticalScrollBar().value(), 0)
        for control in (self.ui.source_text, self.ui.generate_button, self.ui.draft_text, self.ui.copy_button,
                        self.ui.draft_status_scroll):
            rect = control.rect()
            rect.moveTopLeft(control.mapTo(self.ui, QPoint()))
            self.assertTrue(control.isVisible())
            self.assertTrue(self.ui.rect().contains(rect), (control.objectName(), rect, self.ui.rect()))
        self.ui.draft_status.setText('a' * 1000)
        self.app.processEvents()
        area = self.ui.draft_status_scroll
        self.assertTrue(area.horizontalScrollBar().maximum() > 0 or area.verticalScrollBar().maximum() > 0)
        self.assertEqual(self.ui.draft_status.toolTip(), 'a' * 1000)

    def test_jve_status_refits_when_font_changes_without_resize(self):
        from PyQt6.QtGui import QFont
        self.ui.resize(1100, 650)
        self.ui.open_session(self.a['session_id'])
        self.ui.show()
        self.ui.ai_button.click()
        self.ui.draft_status.setText('判断内容请核对。' * 25)
        self.app.processEvents()
        label = self.ui.draft_status
        for size in (9, 18, 24, 9):
            label.setFont(QFont('Microsoft YaHei', size))
            self.app.processEvents()
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), size)
            self.assertEqual(label.toolTip(), label.text())

    def test_manual_fleet_actions_and_disposal_cancel_pending_startup(self):
        for action in ("automatic", "tools_pause", "temporary_pause", "dispose"):
            with self.subTest(action=action):
                fleet = Mock()
                fleet.dispose.return_value = True
                bundle = SimpleNamespace(controller=Mock(), runtime=Mock(), source=Mock(),
                    focus=Mock(), fleet_factory=lambda _: fleet)
                bundle.source.dispose.return_value = True
                host = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                    import_legacy=False, enable_identity_probe=False, enable_cache_observer=False,
                    store_runtime_factory=lambda _: bundle)
                try:
                    self.assertTrue(host._fleet_start_timer.isActive())
                    self.assertIs(host._fleet_start_timer.parent(), host)
                    host._fleet_start_timer.start(40)
                    if action == "tools_pause":
                        host.fleet_pause_button.click()
                    elif action == "temporary_pause":
                        host.pause_native_auto()
                    elif action == "dispose":
                        host._schedule_refresh()
                        host.dispose()
                        self.assertFalse(host._refresh_timer.isActive())
                        self.assertFalse(host._refresh_pending)
                    if action != "automatic":
                        self.assertFalse(host._fleet_start_timer.isActive())
                    QTest.qWait(100)
                    if action == "automatic":
                        elapsed = QElapsedTimer()
                        elapsed.start()
                        while not fleet.start_on_launch.called and elapsed.elapsed() < 3000:
                            QTest.qWait(20)
                    self.assertEqual(fleet.start_on_launch.call_count, 1 if action == "automatic" else 0)
                    self.assertEqual(fleet.start.call_count, 0)
                    if action != "automatic":
                        if action == "dispose":
                            fleet.pause.assert_called_once_with(explicit=False)
                        elif action == "tools_pause":
                            fleet.pause.assert_called_once_with(persist=True)
                        else:
                            fleet.pause.assert_called_once_with(explicit=False)
                finally:
                    host.dispose()
                    host.close()
                    host.deleteLater()
                    QCoreApplication.sendPostedEvents(host, QEvent.Type.DeferredDelete)

    def test_ai_toggle_keeps_user_shop_width_and_does_not_reopen_hidden_shops(self):
        self.ui.resize(1450, 820)
        self.ui.show()
        self.app.processEvents()
        self.ui._splitter.setSizes([272, 1160, 0])
        original = self.ui._splitter.sizes()[0]
        self.ui.ai_button.click()
        self.app.processEvents()
        self.assertAlmostEqual(self.ui._splitter.sizes()[0], original, delta=4)
        self.ui.ai_button.click()
        self.app.processEvents()
        self.assertAlmostEqual(self.ui._splitter.sizes()[0], original, delta=4)
        self.ui.shops_button.click()
        self.ui.ai_button.click()
        self.app.processEvents()
        self.assertTrue(self.ui.shops_panel.isHidden())
        self.assertEqual(self.ui._splitter.sizes()[0], 0)
        self.assertFalse(self.ui.shops_button.isChecked())

    def test_workspace_jve_shortcut_tracks_existing_control_and_preserves_drafts(self):
        self.ui.resize(960, 525)
        self.ui.open_session(self.a['session_id'])
        self.ui.show()
        self.app.processEvents()
        current = self.ui.pages.currentWidget()
        self.ui.source_text.setPlainText('买家问题草稿')
        self.ui.draft_text.setPlainText('回复草稿')
        self.assertTrue(self.ui.jve_shortcut.isVisible())
        self.ui.jve_shortcut.click()
        self.app.processEvents()
        self.assertTrue(self.ui.ai_button.isChecked())
        self.assertTrue(self.ui.ai_panel.isVisible())
        for control in (self.ui.page_zoom, self.ui.jve_shortcut):
            rect = control.rect().translated(control.mapTo(self.ui.workspace_header, QPoint()))
            self.assertTrue(self.ui.workspace_header.rect().contains(rect))
        width_before = self.ui.workspace_panel.width()
        self.ui.jve_collapse_shops_button.click()
        self.app.processEvents()
        self.assertFalse(self.ui.shops_button.isChecked())
        self.assertGreater(self.ui.workspace_panel.width(), width_before)
        self.assertFalse(self.ui.jve_collapse_shops_button.isVisible())
        self.ui.shops_restore_button.click()
        self.app.processEvents()
        self.assertTrue(self.ui.shops_button.isChecked())
        self.assertTrue(self.ui.jve_collapse_shops_button.isVisible())
        self.ui.ai_button.click()
        self.app.processEvents()
        self.assertFalse(self.ui.jve_shortcut.isChecked())
        self.assertFalse(self.ui.ai_panel.isVisible())
        self.assertIs(self.ui.pages.currentWidget(), current)
        self.assertEqual(self.ui.source_text.toPlainText(), '买家问题草稿')
        self.assertEqual(self.ui.draft_text.toPlainText(), '回复草稿')

    def test_zoom_controls_restore_per_shop_choice_without_reloading_or_dispatching(self):
        self.ui.browser_factory = ZoomBrowser
        self.ui.open_session(self.a["session_id"])
        a = self.ui.browsers[self.a["session_id"]]
        self.assertTrue(self.ui.page_zoom.isEnabled())
        self.assertIn("82%", self.ui.page_zoom.itemText(0))
        self.assertIn("自动适应最低为 50%", self.ui.page_zoom.toolTip())
        self.assertIn("收起店铺栏", self.ui.page_zoom.accessibleDescription())
        with patch.object(self.ui.auto_controller, "set_enabled") as enable:
            for factor in (0.5, 0.6, 0.7):
                index = self.ui.page_zoom.findData(factor)
                self.assertGreater(index, 0)
                self.ui.page_zoom.setCurrentIndex(index)
                self.assertEqual(a.page_zoom_mode(), factor)
            self.ui.page_zoom.setCurrentIndex(self.ui.page_zoom.findData(0.9))
            self.assertEqual(a.page_zoom_mode(), 0.9)
            self.ui.page_zoom.setCurrentIndex(-1)
            self.assertEqual(a.page_zoom_mode(), 0.9)
            self.ui._restore_page_zoom()
            self.assertEqual(self.ui.page_zoom.currentData(), 0.9)
            enable.assert_not_called()
        self.ui.open_session(self.b["session_id"])
        self.assertEqual(self.ui.page_zoom.currentIndex(), 0)
        b = self.ui.browsers[self.b["session_id"]]
        self.ui.page_zoom.setCurrentIndex(self.ui.page_zoom.findData(0.7))
        self.assertEqual(b.page_zoom_mode(), 0.7)
        a.page_zoom_changed.emit(0.9)
        self.assertEqual(self.ui.page_zoom.currentData(), 0.7)
        self.assertEqual(a.page_zoom_mode(), 0.9)
        self.ui.open_session(self.a["session_id"])
        self.assertEqual(self.ui.page_zoom.currentData(), 0.9)
        self.ui.page_zoom.setCurrentIndex(0)
        self.assertIsNone(a.page_zoom_mode())
        self.assertEqual(a.loads, 1)
        self.ui.open_session(self.b["session_id"])
        self.assertEqual(self.ui.page_zoom.currentData(), 0.7)
        self.assertEqual(b.loads, 1)

    def test_legacy_browser_keeps_zoom_disabled_and_sidebar_control_available(self):
        self.ui.open_session(self.a["session_id"])
        self.assertFalse(self.ui.page_zoom.isEnabled())
        self.assertTrue(self.ui.shops_button.isEnabled())

    def test_auto_candidate_review_keeps_plain_read_only_text_and_scrollable_summary(self):
        source = "<b>客户原文</b>\n第二行保持原样"
        reply = "<i>草稿原文</i>\n请先核对"
        summary = "<b>JVE 原始判断</b>\n" + "需要人工核对事实与回复内容。\n" * 35
        dialog = self.ui._build_auto_candidate_dialog(source, reply, summary)
        try:
            dialog.resize(440, 480)
            dialog.show()
            self.app.processEvents()
            self.assertIn("最近留存草稿", dialog.windowTitle())
            labels = [label.text() for label in dialog.findChildren(QLabel)]
            self.assertIn("客户问题（可能不是当前买家）", labels)
            self.assertIn("回复草稿（不代表已发送或送达）", labels)
            self.assertIn("草稿说明与 JVE 建议", labels)
            for label in dialog.findChildren(QLabel):
                if label.isVisible():
                    required = label.heightForWidth(label.width()) if label.wordWrap() else label.sizeHint().height()
                    self.assertGreaterEqual(label.height(), required,
                                            (label.objectName(), label.text()))
            for name, original in (("autoCandidateSource", source),
                                   ("autoCandidateReply", reply),
                                   ("autoCandidateSummary", summary)):
                view = dialog.findChild(QPlainTextEdit, name)
                self.assertEqual(view.toPlainText(), original)
                self.assertTrue(view.isReadOnly())
                self.assertEqual(view.lineWrapMode(), QPlainTextEdit.LineWrapMode.WidgetWidth)
            verdict = dialog.findChild(QPlainTextEdit, "autoCandidateSummary")
            self.assertGreater(verdict.verticalScrollBar().maximum(), 0)
            self.assertGreaterEqual(verdict.height(), verdict.minimumHeight())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_followup_aborts_when_window_activation_changes_shop(self):
        sid = self.a["session_id"]
        self.ui.open_session(sid)
        window = Mock()
        window.isMinimized.return_value = False
        window.activateWindow.side_effect = lambda: self.ui.open_session(self.b["session_id"])
        with patch.object(self.ui, "window", return_value=window), \
                patch.object(self.ui, "_fallback_followups") as followups:
            self.ui._jump_to_pending_conversation(sid, case_key="original-case")
        followups.assert_not_called()
        self.assertEqual(self.ui.current_session_id, self.b["session_id"])

    def test_auto_candidate_button_review_uses_selected_shop_and_explains_scope(self):
        aid, bid = self.a["session_id"], self.b["session_id"]
        self.ui.open_session(aid)
        self.ui._auto_draft_ready(aid, "买家 A 问题", "A 的草稿", "A 的建议")
        long_reply = "B" * 11996 + "草稿末尾"
        self.ui._auto_draft_ready(bid, "买家 B 问题", long_reply, "B 的建议")
        self.assertEqual(self.ui.auto_review_button.text(), "查看本店最近草稿")
        self.assertIn("不一定属于当前买家", self.ui.auto_review_button.toolTip())
        self.assertIn("不代表已发送或送达", self.ui.auto_review_button.toolTip())
        fake_dialog = Mock()
        with patch.object(self.ui, "_build_auto_candidate_dialog", return_value=fake_dialog) as build, \
                patch.object(self.ui.auto_controller.transport, "send") as send:
            self.ui._show_auto_candidate()
            build.assert_called_once_with("买家 A 问题", "A 的草稿", "A 的建议")
            fake_dialog.exec.assert_called_once()
            fake_dialog.deleteLater.assert_called_once()
            build.reset_mock()
            self.ui.open_session(bid)
            self.ui._show_auto_candidate()
            build.assert_called_once_with("买家 B 问题", long_reply, "B 的建议")
            fake_dialog.exec.assert_called_once()
            fake_dialog.deleteLater.assert_called_once()
            send.assert_not_called()

    def test_auto_candidate_cannot_open_after_same_session_is_rebound(self):
        sid = self.a["session_id"]
        self.ui.open_session(sid)
        self.ui._auto_draft_ready(sid, "旧账号问题", "旧账号草稿", "旧账号建议")
        self.registry.bind_verified_identity(sid, {
            "success": True, "platform": self.a["platform"],
            "shop_id": "new-shop", "user_id": "new-operator",
        })
        self.ui._sync_auto_review_button(sid)
        self.assertFalse(self.ui.auto_review_button.isEnabled())
        with patch.object(self.ui, "_build_auto_candidate_dialog") as build:
            self.ui._show_auto_candidate()
            build.assert_not_called()
        self.assertFalse(self.ui.auto_review_button.isEnabled())
        self.assertNotIn(sid, self.ui.auto_candidates)
        self.assertIn("店铺绑定", self.ui.status.text())

    def test_auto_candidate_dialog_is_discarded_if_shop_changes_during_build(self):
        sid = self.a["session_id"]
        self.ui.open_session(sid)
        self.ui._auto_draft_ready(sid, "原店问题", "原店草稿", "原店建议")
        dialog = Mock()

        def switch_during_build(*_args):
            self.ui.open_session(self.b["session_id"])
            return dialog

        with patch.object(self.ui, "_build_auto_candidate_dialog", side_effect=switch_during_build):
            self.ui._show_auto_candidate()
        dialog.exec.assert_not_called()
        dialog.deleteLater.assert_called_once()

    def test_auto_candidate_copy_buttons_keep_draft_and_jve_contents_separate_without_dispatch(self):
        reply_end = "\n<b>保持纯文本</b>"
        reply = "回" * (12000 - len(reply_end)) + reply_end
        summary = "未答超时兜底候选，发送结果以平台回执为准。\nJVE 建议：请核对事实"
        sid = self.a["session_id"]
        self.ui.open_session(sid)
        self.ui._auto_draft_ready(sid, "客户原文", reply, summary)
        clipboard = self.app.clipboard()
        previous = clipboard.text()
        dialog = self.ui._build_auto_candidate_dialog(*self.ui.auto_candidates[sid])
        try:
            dialog.resize(dialog.minimumSize())
            dialog.show()
            self.app.processEvents()
            with patch.object(self.ui.auto_controller.transport, "send") as send, \
                    patch.object(self.ui.auto_controller, "_start_worker") as worker, \
                    patch.object(self.ui.auto_controller, "set_enabled") as enable:
                self.assertTrue(any(label.text().startswith("回复草稿 · 未答超时兜底候选")
                                    for label in dialog.findChildren(QLabel)))
                self.assertEqual(dialog.findChild(QPlainTextEdit, "autoCandidateReply").accessibleName(),
                                 "回复草稿 · 未答超时兜底候选")
                dialog.findChild(QPushButton, "autoCandidateCopyReply").click()
                self.assertEqual(clipboard.text(), reply)
                feedback = dialog.findChild(QLabel, "autoCandidateScopeWarning")
                self.assertIn("回复草稿已复制", feedback.text())
                self.assertTrue(feedback.isVisible())
                copy_summary = dialog.findChild(QPushButton, "autoCandidateCopySummary")
                self.assertEqual(copy_summary.text(), "复制草稿说明")
                copy_summary.click()
                self.assertEqual(clipboard.text(), summary)
                self.assertEqual(feedback.text(), "草稿说明已复制。")
                self.app.processEvents()
                reply_button = dialog.findChild(QPushButton, "autoCandidateCopyReply")
                for control in (reply_button, copy_summary, feedback):
                    bounds = control.rect().translated(control.mapTo(dialog, QPoint()))
                    self.assertTrue(dialog.rect().contains(bounds), control.objectName())
                self.assertFalse(reply_button.geometry().intersects(copy_summary.geometry()))
                send.assert_not_called()
                worker.assert_not_called()
                enable.assert_not_called()
        finally:
            clipboard.setText(previous)
            dialog.close()
            dialog.deleteLater()

    def test_auto_candidate_copy_is_invalid_after_scope_changes(self):
        aid, bid = self.a["session_id"], self.b["session_id"]
        clipboard = self.app.clipboard()
        previous = clipboard.text()
        try:
            for mutation in ("switch", "return", "deleting", "disposed", "binding", "dialog_closed"):
                with self.subTest(mutation=mutation):
                    self.ui.open_session(aid)
                    dialog = self.ui._build_auto_candidate_dialog("A 问题", "A 草稿", "A 建议")
                    try:
                        dialog.show()
                        self.app.processEvents()
                        clipboard.setText("sentinel")
                        if mutation in ("switch", "return"):
                            self.ui.open_session(bid)
                            if mutation == "return":
                                self.ui.open_session(aid)
                        elif mutation == "deleting":
                            self.ui._deleting_sessions.add(aid)
                        elif mutation == "disposed":
                            self.ui._disposed = True
                        elif mutation == "binding":
                            current = self.ui._reception_status_binding(aid)
                            replacement = (current[0], "other-platform") + current[2:]
                            binding_patch = patch.object(self.ui, "_reception_status_binding", return_value=replacement)
                            binding_patch.start()
                        else:
                            dialog.close()
                        dialog.findChild(QPushButton, "autoCandidateCopyReply").click()
                        self.assertEqual(clipboard.text(), "sentinel")
                        self.assertFalse(dialog.findChild(QPushButton, "autoCandidateCopyReply").isEnabled())
                        self.assertFalse(dialog.findChild(QPushButton, "autoCandidateCopySummary").isEnabled())
                        warning = dialog.findChild(QLabel, "autoCandidateScopeWarning")
                        self.assertFalse(warning.isHidden())
                        self.assertIn("店铺选择或绑定状态已变化", warning.text())
                    finally:
                        if mutation == "binding":
                            binding_patch.stop()
                        self.ui._deleting_sessions.discard(aid)
                        self.ui._disposed = False
                        dialog.close()
                        dialog.deleteLater()
        finally:
            clipboard.setText(previous)

    def test_pdd_without_adapter_disables_auto_but_preserves_manual_jve(self):
        self.ui.auto_controller.profile_provider = lambda session: {}
        self.ui.open_session(self.a["session_id"])
        self.assertEqual(self.ui.auto_controller.capability(self.a["session_id"])["mode"], "unavailable")
        self.assertFalse(self.ui.auto_reply_button.isEnabled())
        self.assertFalse(self.ui.ai_generation_button.isEnabled())
        self.assertIn("拼多多原生自动回复尚未接入", self.ui.auto_status_label.text())
        self.assertTrue(self.ui.ai_button.isEnabled())
        self.ui.auto_reply_button.setChecked(True)
        # Pdd 原生自动回复未接入：启用尝试失败，运行时保持关闭；偏好本身不再被
        # 故障路径改写（create() 现默认 True，这里保持 True 即为未被改写）。
        self.assertFalse(self.ui.auto_controller.is_enabled(self.a["session_id"]))
        self.assertTrue(self.registry.get(self.a["session_id"])["auto_reply_enabled"])
        # Older injected controllers do not crash the capability presentation.
        controller = self.ui.auto_controller
        try:
            self.ui.auto_controller = SimpleNamespace(is_enabled=lambda sid: False)
            self.ui._restore_auto_controls()
            self.assertIn("尚未接入", self.ui.auto_status_label.text())
        finally:
            self.ui.auto_controller = controller

    def test_default_douyin_is_explicitly_read_only_and_provider_errors_fail_closed(self):
        self.ui.open_session(self.b["session_id"])
        self.assertEqual(self.ui.auto_controller.capability(self.b["session_id"])["mode"], "read_only")
        self.assertEqual(self.ui.auto_reply_button.text(), "观察当前会话")
        self.assertTrue(self.ui.auto_reply_button.isEnabled())
        self.assertFalse(self.ui.ai_generation_button.isEnabled())
        self.assertIn("不自动发送", self.ui.auto_status_label.text())
        self.ui.auto_controller._status(self.b["session_id"], "ARMED", "仅观察当前会话")
        self.assertIn("不自动发送", self.ui.auto_status_label.text())
        with patch.object(self.ui.auto_controller, "_profile", side_effect=RuntimeError("private provider detail")):
            self.ui._restore_auto_controls()
            self.assertFalse(self.ui.auto_reply_button.isEnabled())
            self.assertNotIn("private provider detail", self.ui.auto_status_label.text())

    def test_target_send_profile_keeps_auto_controls_without_arming_or_global_mutation(self):
        import copy
        from core.reception_dom import DEFAULT_PROFILES
        self.ui.open_session(self.b["session_id"])
        approved = copy.deepcopy(DEFAULT_PROFILES["douyin"])
        approved.update(read_only=False, allow_send=True, send_protocol="two_phase_react")
        self.ui.auto_controller.profile_provider = lambda session: approved if session["session_id"] == self.b["session_id"] else None
        self.ui._restore_auto_controls()
        self.assertEqual(self.ui.auto_reply_button.text(), "本店自动回复")
        self.assertTrue(self.ui.auto_reply_button.isEnabled())
        self.assertTrue(self.ui.ai_generation_button.isEnabled())
        self.assertFalse(self.ui.auto_controller.is_enabled(self.b["session_id"]))
        self.assertTrue(DEFAULT_PROFILES["douyin"]["read_only"])

    def test_fleet_pause_overrides_stale_ready_runtime_and_previous_success(self):
        self.ui.open_session(self.b["session_id"])
        sid = self.b["session_id"]
        self.ui.source_text.setPlainText("当前客户问题")
        self.ui.draft_text.setPlainText("未发送草稿")
        page = self.ui.pages.currentWidget()
        self.ui.auto_outcomes[sid] = ("SENT", "旧回复已送达")
        state = {"enabled": False, "ready": False, "desired": False,
                 "phase": "PAUSED", "reason": "SOURCE_OR_PAGE_NOT_READY",
                 "recovery_phase": "BLOCKED", "recovery_reason": "RECOVERY_CLEANUP_UNCONFIRMED"}
        runtime = {"enabled": True, "ready": True, "phase": "RUNNING",
                   "pending_replies": {"candidate_count": 0}, "queued": 0}
        with patch.object(self.ui, "fleet", SimpleNamespace(store_metadata=lambda _: state)), \
                patch.object(self.ui, "store_runtime", SimpleNamespace(metadata=lambda _: runtime)), \
                patch.object(self.ui, "store_source", SimpleNamespace(metadata=lambda _: {"receive_result_unverified": False})), \
                patch.object(self.ui, "_auto_capability", return_value={"mode": "send", "can_observe": True, "can_send": True}):
            self.ui._restore_auto_controls()
            self.assertIn("本店未运行", self.ui.auto_status_label.text())
            self.assertIn("原连接退出未确认", self.ui.auto_status_label.text())
            self.assertNotIn("运行中", self.ui.auto_status_label.text())
            self.assertFalse(self.ui.auto_reply_button.isChecked())
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.source_text.toPlainText(), "当前客户问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "未发送草稿")

    def test_human_intervention_popup_rows_jump_and_auto_hide(self):
        # 2026-11-14 人工介入弹窗：多会话清晰区分（店铺来源+提示内容+等待
        # 时长），点击整行直达对应店铺接待页，全部处理完毕自动隐藏。
        from ui.native_reception import _HumanInterventionPopup
        jumps = []
        popup = _HumanInterventionPopup(None, on_jump=lambda sid, *, conversation_id, message_id:
                                        jumps.append((sid, conversation_id, message_id)))
        popup.set_rows([
            {"sid": "s1", "shop": "馨之蔓穿搭店", "headline": "【卡片消息】", "wait": 720,
             "conversation_id": "AQ1", "message_id": "anchor-1"},
            {"sid": "s2", "shop": "姿兰服饰女装店", "headline": "[平台主动介入]", "wait": 30,
             "conversation_id": "AQ2"},
        ])
        self.assertEqual(popup._badge.text(), "待核验线索 2")
        self.assertEqual(len(popup._rows), 2)
        row0 = popup._scroll.item(0)
        self.assertIn("馨之蔓穿搭店", row0.data())
        self.assertIn("12 分钟前发现", row0.data())
        # 真实 QMouseEvent 触发点击（mousePressEvent 里会 super() 转发，
        # 传 None 会访问违例）。
        from PyQt6.QtCore import QEvent, QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        from PyQt6.QtTest import QTest
        QApplication.processEvents()
        QTest.mouseClick(popup._scroll.viewport(), Qt.MouseButton.LeftButton,
                         pos=popup._scroll.visualItemRect(row0).center())
        self.assertEqual(jumps, [("s1", "AQ1", "anchor-1")])
        self.assertEqual(popup._count_badge.text(), "1")
        self.assertEqual(popup._badge.text(), "待核验线索 1")
        self.assertEqual(popup._badge.accessibleName(), popup._badge.text())
        self.assertEqual(popup._count_badge.accessibleName(), "待人工跟进 0 · 待核验线索 1")
        self.assertEqual(popup._count_badge.toolTip(), popup._count_badge.accessibleName())
        self.assertEqual(popup._scroll.accessibleName(), "当前提醒列表")
        popup._scroll.setCurrentIndex(popup._model.index(0, 0))
        QTest.keyClick(popup._scroll, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(jumps), 1)
        QTest.keyClick(popup._scroll, Qt.Key.Key_Return)
        self.assertEqual(jumps[-1], ("s2", "AQ2", None))
        self.assertEqual(len(jumps), 2)
        popup.set_rows([])
        self.assertFalse(popup.isVisible())

    def test_human_intervention_refresh_keeps_visible_case_in_large_queue(self):
        from PyQt6.QtCore import QPoint
        from PyQt6.QtWidgets import QListView
        from ui.native_reception import _HumanInterventionPopup

        popup = _HumanInterventionPopup(None)
        self.addCleanup(popup.close)
        rows = [
            {"sid": "fixture", "shop": "测试店", "headline": "需要人工跟进",
             "conversation_id": f"conversation-{index}", "message_id": f"message-{index}",
             "_case_key": f"case-{index}", "_binding": ("fixture", "douyin"),
             "_identity_epoch": 1, "wait": 60}
            for index in range(268)
        ]
        popup.set_rows(rows)
        popup.show_queue()
        QApplication.processEvents()
        view = popup._scroll
        view.scrollTo(popup._model.index(130, 0), QListView.ScrollHint.PositionAtTop)
        top = view.indexAt(QPoint(4, 4))
        self.assertTrue(top.isValid())
        case = popup._model.rows[top.row()]["_case_key"]
        self.assertNotEqual(case, rows[0]["_case_key"])

        popup.set_rows(rows[10:])
        QApplication.processEvents()
        top = view.indexAt(QPoint(4, 4))
        self.assertTrue(top.isValid())
        self.assertEqual(popup._model.rows[top.row()]["_case_key"], case)

    def test_human_intervention_popup_header_drag_repositions_and_persists(self):
        # 2026-11-18 用户需求：提醒状态条标题行支持鼠标长按拖拽移动；拖拽
        # 后的相对摆放（相对父窗口锚点）在 reposition（父窗口移动/刷新）时
        # 保持，不回弹到默认角。
        from PyQt6.QtGui import QMouseEvent
        from PyQt6.QtCore import QPointF
        from ui.native_reception import _HumanInterventionPopup
        popup = _HumanInterventionPopup(self.ui, on_jump=lambda sid: None)
        popup.set_rows([
            {"sid": "s1", "shop": "馨之蔓穿搭店", "headline": "【卡片消息】", "wait": 60,
             "conversation_id": "AQ1"},
        ])
        popup.show()
        self.app.processEvents()
        popup.reposition()
        base = popup.frameGeometry().topLeft()
        # 模拟标题行按下 + 移动 + 松开（QMouseEvent 携带全局坐标）。窗口
        # 左上角跟随到 全局光标 - 抓取偏移(20,10)：即 base+(-140,70)。
        press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(20, 10),
                            QPointF(base.x() + 20, base.y() + 10),
                            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
        self.assertTrue(popup.eventFilter(popup._drag_header, press))
        moved = base + QPoint(-140, 70)
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(20, 10),
                           QPointF(moved.x() + 20, moved.y() + 10),
                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        self.assertTrue(popup.eventFilter(popup._drag_header, move))
        self.assertEqual(popup.frameGeometry().topLeft(), moved)
        release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(20, 10),
                              QPointF(moved.x() + 20, moved.y() + 10),
                              Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                              Qt.KeyboardModifier.NoModifier)
        self.assertTrue(popup.eventFilter(popup._drag_header, release))
        self.assertIsNone(popup._drag_offset)
        # 再跑一次 reposition：位置保持用户摆放（偏移持久化），不回弹。
        popup.reposition()
        self.app.processEvents()
        self.assertEqual(popup.frameGeometry().topLeft(), moved)
        popup.set_rows([])
        self.assertFalse(popup.isVisible())

    def test_douyin_flags_expose_backlog_and_card_renders_pending_tag(self):
        # The card shows the sum as scan clues, not a count of confirmed
        # human work; an unverified shop must not show this count.
        from ui.native_reception import _ShopCard
        sid = self.b["session_id"]
        runtime = {"enabled": True, "ready": True, "phase": "RUNNING",
                   "pending_replies": {"phase": "READY", "candidate_count": 1,
                                       "watchdog": [{"c": "AQDYGU4orvHu", "h": "【卡片消息】", "r": "4", "t": "1000"}]}}
        session = {"session_id": sid, "platform": "douyin", "identity_verified": True}
        self.ui.page_states[sid] = ("ready", "")
        self.ui.account_states[sid] = "verified"
        with patch.object(self.ui, "browsers", {sid: SimpleNamespace(current_route_kind="chat_url")}), \
                patch.object(self.ui, "store_runtime", SimpleNamespace(metadata=lambda _: runtime)):
            flags = self.ui._session_flags(session)
        self.assertEqual(flags["backlog"], 2)
        flags_off = self.ui._session_flags({"session_id": sid, "platform": "douyin",
                                            "identity_verified": False})
        self.assertEqual(flags_off["backlog"], 0)
        card = _ShopCard(self.ui._shop_icon("douyin"), "店", True, "", False, backlog=2)
        self.assertEqual(len([l for l in card.findChildren(QLabel) if l.text() == "线索 2"]), 1)
        clue = card.findChild(QLabel, "receptionCardScanClues")
        self.assertEqual(clue.accessibleName(), "最近扫描线索 2 条")
        self.assertIn("可能重复", clue.toolTip())
        self.assertIn("平台通知", clue.accessibleDescription())
        self.assertIn("需要人工回复", clue.toolTip())
        self.assertIn("不等于未回复客户数量", clue.toolTip())
        card0 = _ShopCard(self.ui._shop_icon("douyin"), "店", True, "", False, backlog=0)
        self.assertEqual([l for l in card0.findChildren(QLabel) if "线索" in l.text()], [])

    def test_authenticated_source_failure_keeps_retry_but_unknown_send_does_not(self):
        sid = self.b["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "douyin",
            "shop_id": "test-shop", "user_id": "test-operator"})
        self.ui.open_session(sid)
        self.ui.account_states[sid] = "verified"
        state = dict(enabled=False, ready=False, desired=False, phase="PAUSED",
                     reason="SOURCE_OR_PAGE_NOT_READY")
        runtime = dict(enabled=False, ready=False, phase="PAUSED")
        fleet = SimpleNamespace(store_metadata=lambda _: state, set_enabled=Mock())
        with patch.object(self.ui, "fleet", fleet), \
                patch.object(self.ui, "_store_factory_requested", True), \
                patch.object(self.ui, "store_runtime", SimpleNamespace(metadata=lambda _: runtime)), \
                patch.object(self.ui.auto_controller, "has_unverified_dispatch", return_value=False), \
                patch.object(self.ui, "_auto_capability", return_value={"mode": "unavailable", "can_observe": False, "can_send": False}):
            self.ui._restore_auto_controls()
            self.assertTrue(self.ui.auto_reply_button.isEnabled())
            self.assertEqual(self.ui.auto_reply_button.text(), "重试本店接待")
            tip = self.ui.auto_reply_button.toolTip()
            self.assertIn("发送结果尚未确认时", tip)
            self.assertIn("核对平台后再操作", tip)
            self.assertNotIn("不会重发结果待核验的消息", tip)
            self.ui.auto_reply_button.click()
            fleet.set_enabled.assert_called_once_with(sid, True)
            # Clicking only requests the original coordinator. It cannot
            # fabricate ready state or grant send permission.
            self.assertFalse(state['ready'])
            runtime['reason'] = 'CONTROLLER_PAUSED'
            with patch.object(self.ui, '_auto_capability', return_value={
                    'mode': 'send', 'can_observe': True, 'can_send': True}):
                self.ui._restore_auto_controls()
                self.assertEqual(self.ui.auto_reply_button.text(), '重试本店接待')
            state.update(phase="STOP_UNVERIFIED", stop_unverified=True)
            self.ui._restore_auto_controls()
            self.assertFalse(self.ui.auto_reply_button.isEnabled())

    def test_receive_display_warning_names_only_known_retire_details(self):
        source = Mock()
        with patch.object(self.ui, 'store_source', source), patch.object(self.ui, 'store_runtime', Mock()):
            for check, expected in (
                ('scope_changed', '接待范围变更'),
                ('cleanup_scope_unverified', '停止旧连接时无法核对原接待范围'),
                ('raw-private-value', '消息接收结果待核验'),
            ):
                source.metadata.return_value = {
                    'receive_result_unverified': True,
                    'receive_unverified_cause': 'RECEIVE_MARK_RETIRE',
                    'receive_unverified_detail': {'action': 'stop', 'check': check},
                }
                warning = self.ui._receive_display_warning(self.b['session_id'])
                self.assertIn(expected, warning)
                self.assertNotIn('raw-private-value', warning)

    def test_ready_source_without_enabled_reception_is_not_displayed_as_running(self):
        self.ui.open_session(self.b["session_id"])
        runtime = {"enabled": False, "ready": True, "phase": "OFF"}
        with patch.object(self.ui, "store_runtime", SimpleNamespace(metadata=lambda _: runtime)), \
                patch.object(self.ui, "store_source", SimpleNamespace(metadata=lambda _: {"receive_result_unverified": False})), \
                patch.object(self.ui, "_auto_capability", return_value={"mode": "send", "can_observe": True, "can_send": True}):
            self.ui._restore_auto_controls()
            self.assertIn("未开启", self.ui.auto_status_label.text())
            self.assertNotIn("运行中", self.ui.auto_status_label.text())

    def test_embedded_pdd_controls_use_live_runtime_without_legacy_account(self):
        sid = self.a["session_id"]
        self.ui.open_session(sid)
        self.assertFalse(self.registry.get(sid).get("legacy_account"))
        page = self.ui.pages.currentWidget()
        self.ui.source_text.setPlainText("本店当前问题")
        self.ui.draft_text.setPlainText("尚未发送草稿")
        runtime = {"enabled": True, "ready": True, "phase": "RUNNING", "queued": 2,
                   "pending_replies": {"candidate_count": 3, "phase": "READY", "scanned_count": 3,
                                       "total_count": 3, "read_count": 1, "last_blocked_count": 0,
                                       "skipped": dict.fromkeys(_PENDING_DETAIL_SKIP_KEYS, 0), "diagnostics": []}}
        state = {"enabled": True, "ready": True, "desired": True, "phase": "RUNNING"}
        legacy = Mock(side_effect=AssertionError("legacy metadata must not be read"))
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        with patch.object(self.ui, "_store_factory_requested", True), \
                patch.object(self.ui, "fleet", SimpleNamespace(store_metadata=lambda _: state,
                    pdd=SimpleNamespace(metadata=legacy))), \
                patch.object(self.ui, "store_runtime", SimpleNamespace(metadata=lambda _: runtime)), \
                patch.object(self.ui, "store_source", SimpleNamespace(metadata=lambda _: {"receive_result_unverified": False})), \
                patch.object(self.ui, "auto_controller", controller), \
                patch.object(self.ui, "_auto_capability", return_value={"mode": "send", "can_observe": True, "can_send": True}):
            self.ui._restore_auto_controls()
            self.assertTrue(self.ui.auto_reply_button.isEnabled())
            self.assertTrue(self.ui.ai_generation_button.isEnabled())
            self.assertIn("待回复候选 3 · 当前队列 2", self.ui.auto_status_label.text())
            runtime["pending_replies"]["phase"] = "SOURCE_MANAGED"
            self.ui._restore_auto_controls()
            self.assertIn("平台页面待回复由消息源逐条核验", self.ui.auto_status_label.text())
            self.assertNotIn("待回复候选", self.ui.auto_status_label.text())
            runtime["pending_replies"]["phase"] = "READ_TIMEOUT"
            self.ui._restore_auto_controls()
            self.assertIn("待回复状态暂未核实", self.ui.auto_status_label.text())
            self.assertNotIn("待回复候选 3", self.ui.auto_status_label.text())
            self.ui.auto_outcomes[sid] = ("SENT", "较早的回复已确认")
            controller.has_unverified_dispatch.return_value = True
            self.ui._restore_auto_controls()
            self.assertIn("结果待核验", self.ui.auto_status_label.text())
            self.assertNotIn("已获平台确认", self.ui.auto_status_label.text())
            controller.has_unverified_dispatch.return_value = False
            state.update(enabled=False, ready=False, desired=False, phase="PAUSED")
            self.ui._restore_auto_controls()
            self.assertFalse(self.ui.auto_reply_button.isChecked())
            self.assertNotIn("运行中", self.ui.auto_status_label.text())
            legacy.assert_not_called()
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.source_text.toPlainText(), "本店当前问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送草稿")

    def test_switch_reuses_browser_and_retains_shop_owned_drafts(self):
        self.ui.open_session(self.a["session_id"])
        browser_a = self.ui.browsers[self.a["session_id"]]
        self.ui.source_text.setPlainText("A店的问题")
        self.ui.draft_text.setPlainText("A店的草稿")
        self.ui.open_session(self.b["session_id"])
        self.assertEqual(self.ui.source_text.toPlainText(), "")
        self.ui.source_text.setPlainText("B店的问题")
        self.ui.open_session(self.a["session_id"])
        self.assertIs(self.ui.pages.currentWidget(), browser_a)
        self.assertEqual(browser_a.loads, 1)
        self.assertEqual(self.ui.source_text.toPlainText(), "A店的问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "A店的草稿")
        self.assertNotEqual(browser_a.session["profile_dir"], self.ui.browsers[self.b["session_id"]].session["profile_dir"])

    def test_status_filter_requires_current_account_proof_not_saved_binding(self):
        sid = self.a["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "official-a", "user_id": "operator-a"})
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.session_filter.tabText(1), "已登录 0")
        self.ui.open_session(sid)
        self.ui.browsers[sid].current_route_kind = "chat_url"
        self.ui.account_states[sid] = "verified"
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.session_filter.tabText(1), "已登录 1")
        self.ui._page_state_changed(sid, "loading", "正在加载")
        self.ui._flush_scheduled_refresh()
        self.assertEqual(self.ui.session_filter.tabText(1), "已登录 0")

    def test_page_resume_intent_captured_before_identity_invalidation(self):
        sid = self.b["session_id"]
        self.ui.open_session(sid)
        self.ui.account_states[sid] = "verified"
        epoch = self.ui._identity_epochs.get(sid, 0)
        seen = []
        def capture(current):
            seen.append((current, self.ui.account_states.get(current),
                         self.ui._identity_epochs.get(current, 0)))
            return True
        with patch.object(self.ui, "fleet", SimpleNamespace(capture_page_resume=capture)):
            self.ui._page_state_changed(sid, "loading", "正在加载")
        self.assertEqual(seen, [(sid, "verified", epoch)])
        self.assertNotIn(sid, self.ui.account_states)
        self.assertEqual(self.ui._identity_epochs[sid], epoch + 1)

    def test_filter_does_not_switch_page_or_erase_hidden_store_draft(self):
        sid = self.a["session_id"]
        self.ui.open_session(sid)
        browser = self.ui.browsers[sid]
        self.ui.source_text.setPlainText("正在接待的问题")
        self.ui.draft_text.setPlainText("未发送草稿")
        self.ui.session_filter.setCurrentIndex(1)
        self.assertEqual(self.ui.shop_list.count(), 0)
        self.assertEqual(self.ui.current_session_id, sid)
        self.assertIs(self.ui.pages.currentWidget(), browser)
        self.assertEqual(self.ui.draft_text.toPlainText(), "未发送草稿")
        self.ui.session_filter.setCurrentIndex(2)
        self.assertEqual(browser.loads, 1)
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), sid)

    def test_shop_search_keeps_startup_status_tab_when_matches_have_other_status(self):
        verified_id = self.b["session_id"]
        self.registry.bind_verified_identity(verified_id, {
            "success": True, "platform": "douyin", "shop_id": "synthetic-shop", "user_id": "synthetic-user",
        })
        self.ui.open_session(verified_id)
        self.ui.browsers[verified_id].current_route_kind = "chat_url"
        self.ui.account_states[verified_id] = "verified"
        self.ui.open_session(self.a["session_id"])
        self.ui.draft_text.setPlainText("未发送草稿")
        page = self.ui.pages.currentWidget()
        tabs = self.ui.session_filter
        self.assertEqual(tabs.tabText(1), "已登录 1")
        self.assertEqual(tabs.tabData(tabs.currentIndex()), "pending")

        QTest.keyClicks(self.ui.search, "B")
        self.assertEqual(self.ui.search.text(), "B")
        self.assertEqual(tabs.tabData(tabs.currentIndex()), "pending")
        self.assertEqual(self.ui.shop_list.count(), 0)
        QTest.keyClick(self.ui.search, Qt.Key.Key_Backspace)
        self.assertEqual(self.ui.search.text(), "")
        self.assertEqual(tabs.tabData(tabs.currentIndex()), "pending")
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), "未发送草稿")

    def test_verified_read_only_observer_is_not_counted_as_automatic_duty(self):
        sid = self.b["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "douyin",
            "shop_id": "synthetic-shop", "user_id": "synthetic-operator"})
        self.ui.open_session(sid)
        self.ui.browsers[sid].current_route_kind = "chat_url"
        self.ui.account_states[sid] = "verified"
        self.registry.set_reply_policy(sid, ai_enabled=True, auto_reply_enabled=True)
        with patch.object(self.ui.auto_controller, "capability", return_value={
                "mode": "read_only", "can_observe": True, "can_send": False}):
            self.ui.auto_controller.set_enabled(sid, True)
            self.ui.session_filter.setCurrentIndex(1)
            self.ui.refresh_sessions()
            self.assertEqual(self.ui.session_filter.tabText(1), "已登录 1")
            self.assertEqual(self.ui.session_filter.tabText(0), "值班中 0")
            self.assertIn("只读观察中", self.ui.shop_list.currentItem().data(Qt.ItemDataRole.AccessibleTextRole))

    def test_armed_fixed_rule_engine_is_duty_even_with_ai_generation_off(self):
        import copy
        from core.reception_dom import DEFAULT_PROFILES
        sid = self.b["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "douyin",
            "shop_id": "synthetic-shop", "user_id": "synthetic-operator"})
        self.ui.open_session(sid)
        self.ui.browsers[sid].current_route_kind = "chat_url"
        self.ui.account_states[sid] = "verified"
        self.registry.set_reply_policy(sid, ai_enabled=False, auto_reply_enabled=True)
        approved = copy.deepcopy(DEFAULT_PROFILES["douyin"])
        approved.update(read_only=False, allow_send=True, send_protocol="native_sdk_v1")
        self.ui.auto_controller.profile_provider = lambda session: approved
        self.ui.auto_controller.set_enabled(sid, True)
        self.ui.session_filter.setCurrentIndex(1)
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.session_filter.tabText(0), "值班中 1")
        self.assertIn("AI 生成偏好关 · 值班中", self.ui.shop_list.currentItem().data(Qt.ItemDataRole.AccessibleTextRole))
        self.ui.session_filter.setCurrentIndex(0)
        self.ui.draft_text.setPlainText("重连前未发送的草稿")
        current_page = self.ui.pages.currentWidget()
        runtime_status = {"enabled": True, "ready": True}
        with patch.object(self.ui, "store_runtime", SimpleNamespace(metadata=lambda _: runtime_status)):
            for phase, reconnecting, expected in (
                ("RUNNING", False, 1),
                ("RECONNECTING", False, 0),
                ("RUNNING", True, 0),
                ("RUNNING", False, 1),
            ):
                with self.subTest(phase=phase, reconnecting=reconnecting):
                    runtime_status.update(phase=phase, reconnecting=reconnecting)
                    self.ui.refresh_sessions()
                    self.assertEqual(self.ui.session_filter.tabText(0), f"值班中 {expected}")
                    self.assertEqual(self.ui.session_filter.tabText(1), "已登录 1")
                    visible_ids = {
                        self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole)
                        for i in range(self.ui.shop_list.count())
                    }
                    self.assertEqual(sid in visible_ids, bool(expected))
                    self.assertEqual(self.ui.current_session_id, sid)
                    self.assertIs(self.ui.pages.currentWidget(), current_page)
                    self.assertEqual(self.ui.draft_text.toPlainText(), "重连前未发送的草稿")
        self.ui.auto_controller.set_enabled(sid, False)
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.session_filter.tabText(0), "值班中 0")

    def test_shop_ai_setting_change_pauses_only_exact_platform_and_official_shop(self):
        for session in (self.a, self.b):
            self.registry.bind_verified_identity(session["session_id"], {"success": True,
                "platform": session["platform"], "shop_id": "shared-raw-id", "user_id": "operator-a"})
            self.ui.open_session(session["session_id"])
        selected = self.ui.pages.currentWidget()
        with patch.object(self.ui.auto_controller, "set_enabled") as pause:
            self.ui.pause_native_scope("douyin", "shared-raw-id")
        pause.assert_called_once_with(self.b["session_id"], False)
        self.assertIs(self.ui.pages.currentWidget(), selected)
        self.assertEqual(len(self.ui.browsers), 2)

    def test_hidden_page_status_cannot_replace_active_shop_status(self):
        self.ui.open_session(self.a["session_id"])
        self.ui.open_session(self.b["session_id"])
        self.ui._page_state_changed(self.b["session_id"], "ready", "B页面")
        self.ui._page_state_changed(self.a["session_id"], "error", "A失败")
        self.assertEqual(self.ui.status.text(), "B页面")

    def test_late_draft_is_cached_for_own_shop_without_crossing_active_shop(self):
        aid = self.a["session_id"]
        self.ui.open_session(aid)
        self.ui.source_text.setPlainText("A的问题")
        revision = self.ui.draft_states[aid]["revision"]
        self.ui.open_session(self.b["session_id"])
        self.ui.source_text.setPlainText("B的问题")
        self.ui._draft_ready(aid, revision, {"text": "A的结果", "jev_summary": "A判断"})
        self.assertEqual(self.ui.draft_text.toPlainText(), "")
        self.ui.open_session(aid)
        self.assertEqual(self.ui.draft_text.toPlainText(), "A的结果")

    def test_edited_draft_is_not_replaced_by_old_result(self):
        aid = self.a["session_id"]
        self.ui.open_session(aid)
        self.ui.source_text.setPlainText("问题")
        old_revision = self.ui.draft_states[aid]["revision"]
        self.ui.draft_text.setPlainText("人工修改")
        self.ui._draft_ready(aid, old_revision, {"text": "迟到结果"})
        self.assertEqual(self.ui.draft_text.toPlainText(), "人工修改")

    def test_draft_result_preserves_existing_editor_signal_block(self):
        sid = self.a['session_id']
        self.ui.open_session(sid)
        self.ui.source_text.setPlainText('问题')
        revision = self.ui.draft_states[sid]['revision']
        self.ui.draft_text.blockSignals(True)
        try:
            self.ui._draft_ready(sid, revision, {'text': '草稿'})
            self.assertTrue(self.ui.draft_text.signalsBlocked())
            self.assertEqual(self.ui.draft_text.toPlainText(), '草稿')
            self.assertEqual(self.ui.draft_states[sid]['revision'], revision)
        finally:
            self.ui.draft_text.blockSignals(False)

    def test_worker_result_rejects_rebound_shop_and_preserves_edited_draft(self):
        class FakeDraftWorker(QWidget):
            ready = pyqtSignal(str, int, object)
            failed = pyqtSignal(str, int, str)
            finished = pyqtSignal()
            def __init__(self, session, revision, source, parent):
                super().__init__(parent)
                self.session, self.revision = session, revision
            def start(self):
                pass

        sid = self.a['session_id']
        self.ui.open_session(sid)
        self.ui.source_text.setPlainText('问题')
        self.ui.draft_text.setPlainText('保留人工草稿')
        with patch('ui.native_reception.ReceptionDraftWorker', FakeDraftWorker):
            self.ui.generate_draft()
        worker = self.ui.workers[-1]
        original_get = self.registry.get
        rebound = dict(original_get(sid), shop_id='other-shop', identity_verified=True)
        with patch.object(self.registry, 'get', side_effect=lambda key: rebound if key == sid else original_get(key)):
            worker.ready.emit(sid, worker.revision, {'text': '旧账号生成的草稿'})
        self.assertEqual(self.ui.draft_text.toPlainText(), '保留人工草稿')
        self.assertTrue(self.ui.draft_states[sid]['draft_stale'])
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.assertIn('店铺身份', self.ui.draft_status.text())
        worker.finished.emit()

    def test_bound_worker_result_applies_and_reentrant_edit_wins(self):
        sid = self.a['session_id']
        self.ui.open_session(sid)
        self.ui.source_text.setPlainText('问题')
        session = self.registry.get(sid)
        binding = (self.ui._shop_card_binding(session), session.get('platform_name'), session.get('display_name'))
        revision = self.ui.draft_states[sid]['revision']
        self.ui._draft_result_for_binding(sid, revision, binding, result={'text': '有效草稿'})
        self.assertEqual(self.ui.draft_text.toPlainText(), '有效草稿')
        original_get = self.registry.get
        def edit_during_read(key):
            self.ui.draft_text.setPlainText('新的人工修改')
            return original_get(key)
        with patch.object(self.registry, 'get', side_effect=edit_during_read), \
             patch.object(self.ui, '_pause_for_manual_edit'):
            self.ui._draft_result_for_binding(sid, revision, binding, result={'text': '过期结果'})
        self.assertEqual(self.ui.draft_text.toPlainText(), '新的人工修改')

    def test_draft_generation_rejects_wrong_record_or_reentrant_edit(self):
        sid = self.a['session_id']
        self.ui.open_session(sid)
        self.ui.source_text.setPlainText('原问题')
        original_get = self.registry.get
        with patch('ui.native_reception.ReceptionDraftWorker') as worker, \
             patch.object(self.registry, 'get', return_value=original_get(self.b['session_id'])):
            self.ui.generate_draft()
            worker.assert_not_called()
            self.assertIn('无法核验', self.ui.draft_status.text())
        def edit_during_read(key):
            self.ui.source_text.setPlainText('新的问题')
            return original_get(key)
        with patch('ui.native_reception.ReceptionDraftWorker') as worker, \
             patch.object(self.registry, 'get', side_effect=edit_during_read), \
             patch.object(self.ui, '_pause_for_manual_edit'):
            self.ui.generate_draft()
            worker.assert_not_called()
        self.assertEqual(self.ui.source_text.toPlainText(), '新的问题')

    def test_draft_buttons_follow_current_store_and_latest_running_revision(self):
        class FakeDraftWorker(QWidget):
            ready = pyqtSignal(str, int, object)
            failed = pyqtSignal(str, int, str)
            finished = pyqtSignal()
            def __init__(self, session, revision, source, parent):
                super().__init__(parent)
                self.session, self.revision = session, revision
            def start(self):
                pass

        self.ui.open_session(self.a['session_id'])
        self.ui.source_text.setPlainText('店 A 的问题')
        with patch('ui.native_reception.ReceptionDraftWorker', FakeDraftWorker):
            self.ui.generate_draft()
            first = self.ui.workers[-1]
            self.assertFalse(self.ui.generate_button.isEnabled())
            self.ui.open_session(self.b['session_id'])
            self.ui.source_text.setPlainText('店 B 的问题')
            self.ui.generate_draft()
            second = self.ui.workers[-1]
            first.finished.emit()
            self.assertFalse(self.ui.generate_button.isEnabled())
            self.ui.source_text.setPlainText('店 B 的新问题')
            self.assertTrue(self.ui.generate_button.isEnabled())
            self.ui.generate_draft()
            newest = self.ui.workers[-1]
            second.finished.emit()
            self.assertFalse(self.ui.generate_button.isEnabled())
            newest.finished.emit()
            self.assertTrue(self.ui.generate_button.isEnabled())

    def test_draft_worker_start_failure_restores_retry_button(self):
        class FailedDraftWorker(QWidget):
            ready = pyqtSignal(str, int, object)
            failed = pyqtSignal(str, int, str)
            finished = pyqtSignal()
            def __init__(self, session, revision, source, parent):
                super().__init__(parent)
                self.session, self.revision = session, revision
            def start(self):
                raise RuntimeError('simulated start failure')

        self.ui.open_session(self.a['session_id'])
        self.ui.source_text.setPlainText('问题')
        with patch('ui.native_reception.ReceptionDraftWorker', FailedDraftWorker):
            self.ui.generate_draft()
        self.assertEqual(self.ui.workers, [])
        self.assertTrue(self.ui.generate_button.isEnabled())
        self.assertIn('未能启动', self.ui.draft_status.text())

    def test_selected_text_capture_does_not_send_or_read_other_shop(self):
        self.ui.open_session(self.a["session_id"])
        self.ui.read_selected_text()
        self.assertEqual(self.ui.source_text.toPlainText(), "客户选中的问题")
        self.assertEqual(len(self.ui.browsers), 1)
        self.assertEqual(self.registry.get(self.a["session_id"])["shop_id"], "")

    def test_selected_text_is_discarded_when_store_changes_during_read(self):
        aid, bid = self.a['session_id'], self.b['session_id']
        self.ui.open_session(bid)
        self.ui.source_text.setPlainText('店 B 原问题')
        self.ui.open_session(aid)
        self.ui.source_text.setPlainText('店 A 原问题')
        browser = self.ui.browsers[aid]
        def read_then_switch():
            self.ui.open_session(bid)
            return '店 A 页面选中文字'
        with patch.object(browser, 'selected_text', side_effect=read_then_switch):
            self.ui.read_selected_text()
        self.assertEqual(self.ui.current_session_id, bid)
        self.assertEqual(self.ui.source_text.toPlainText(), '店 B 原问题')
        self.ui.open_session(aid)
        self.assertEqual(self.ui.source_text.toPlainText(), '店 A 原问题')

    def test_selected_text_failure_preserves_existing_source(self):
        self.ui.open_session(self.a['session_id'])
        self.ui.source_text.setPlainText('保留的问题')
        browser = self.ui.browsers[self.a['session_id']]
        with patch.object(browser, 'selected_text', side_effect=RuntimeError('page gone')):
            self.ui.read_selected_text()
        self.assertEqual(self.ui.source_text.toPlainText(), '保留的问题')
        self.assertIn('无法读取', self.ui.draft_status.text())

    def test_copy_draft_checks_store_scope_and_keeps_new_store_draft(self):
        aid, bid = self.a['session_id'], self.b['session_id']
        self.ui.open_session(bid)
        self.ui.draft_text.setPlainText('店 B 草稿')
        self.ui.open_session(aid)
        self.ui.draft_text.setPlainText('店 A 草稿')
        clipboard = Mock()
        with patch.object(QApplication, 'clipboard', return_value=clipboard):
            self.ui.copy_draft()
        clipboard.setText.assert_called_once_with('店 A 草稿')
        clipboard.reset_mock()
        def switch_before_copy():
            self.ui.open_session(bid)
            return clipboard
        with patch.object(QApplication, 'clipboard', side_effect=switch_before_copy):
            self.ui.copy_draft()
        clipboard.setText.assert_not_called()
        self.assertEqual(self.ui.draft_text.toPlainText(), '店 B 草稿')
        self.ui.open_session(aid)
        self.assertEqual(self.ui.draft_text.toPlainText(), '店 A 草稿')
        self.assertTrue(self.ui.copy_button.isEnabled())

    def test_copy_scope_failure_explains_without_overwriting_new_store(self):
        aid, bid = self.a['session_id'], self.b['session_id']
        self.ui.open_session(aid)
        self.ui.draft_text.setPlainText('A 草稿')
        with patch.object(self.ui, '_capture_shop_action_scope', return_value=None):
            self.ui.copy_draft()
        self.assertIn('待核验', self.ui.draft_status.text())
        self.ui.open_session(bid)
        self.ui.draft_status.setText('B 的提示')
        self.ui.open_session(aid)
        def change_store():
            self.ui.open_session(bid)
            return None
        with patch.object(self.ui, '_capture_shop_action_scope', side_effect=change_store):
            self.ui.copy_draft()
        self.assertEqual(self.ui.draft_status.text(), 'B 的提示')

    def test_copy_rejects_old_binding_and_keeps_text_for_review(self):
        sid = self.a['session_id']
        self.ui.open_session(sid)
        self.ui.draft_text.setPlainText('旧账号草稿')
        state = self.ui.draft_states[sid]
        self.assertIsNotNone(state.get('draft_binding'))
        state['draft_binding'] = ('different account',)
        clipboard = Mock()
        with patch.object(QApplication, 'clipboard', return_value=clipboard):
            self.ui.copy_draft()
        clipboard.setText.assert_not_called()
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.assertIn('身份已变化', self.ui.draft_status.text())
        self.assertEqual(self.ui.draft_text.toPlainText(), '旧账号草稿')
        self.ui.draft_text.setPlainText('核对后的新草稿')
        with patch.object(QApplication, 'clipboard', return_value=clipboard):
            self.ui.copy_draft()
        clipboard.setText.assert_called_once_with('核对后的新草稿')

    def test_generation_rejects_old_source_binding_until_edited(self):
        sid = self.a['session_id']
        self.ui.open_session(sid)
        self.ui.source_text.setPlainText('旧账号的问题')
        state = self.ui.draft_states[sid]
        self.assertIsNotNone(state.get('source_binding'))
        state['source_binding'] = ('different account',)
        self.ui._sync_draft_generate_button()
        self.assertFalse(self.ui.generate_button.isEnabled())
        self.assertIn('身份已变化', self.ui.draft_status.text())
        with patch('ui.native_reception.ReceptionDraftWorker') as worker:
            self.ui.generate_draft()
            worker.assert_not_called()
        self.assertEqual(self.ui.source_text.toPlainText(), '旧账号的问题')
        self.ui.source_text.setPlainText('核对后的新问题')
        self.assertTrue(self.ui.generate_button.isEnabled())

    def test_draft_buttons_follow_workspace_verification_recovery(self):
        sid = self.a['session_id']
        self.ui.open_session(sid)
        self.ui.source_text.setPlainText('本店问题')
        self.ui.draft_text.setPlainText('本店草稿')
        self.assertTrue(self.ui.generate_button.isEnabled())
        self.assertTrue(self.ui.copy_button.isEnabled())
        context = self.ui._workspace_context
        self.assertIsNotNone(context)
        self.ui._workspace_context = None
        self.ui._sync_workspace_title()
        self.assertFalse(self.ui.generate_button.isEnabled())
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.ui._workspace_context = context
        self.ui._sync_workspace_title()
        self.assertTrue(self.ui.generate_button.isEnabled())
        self.assertTrue(self.ui.copy_button.isEnabled())
        self.assertEqual(self.ui.source_text.toPlainText(), '本店问题')
        self.assertEqual(self.ui.draft_text.toPlainText(), '本店草稿')

    def test_jve_shop_settings_click_is_bound_to_pressed_shop(self):
        sid = self.a['session_id']
        self.ui.open_session(sid)
        button = self.ui.findChild(QPushButton, 'jveShopSettings')
        routes = []
        self.ui.tool_requested.connect(routes.append)
        button.click()
        self.assertEqual(routes, ['ai_settings'])
        routes.clear()
        button._capture()
        self.ui.open_session(self.b['session_id'])
        button._dispatch()
        self.assertEqual(routes, [])

    def test_selection_capture_failure_does_not_overwrite_new_store_status(self):
        aid, bid = self.a['session_id'], self.b['session_id']
        self.ui.open_session(bid)
        self.ui.draft_status.setText('B 的提示')
        self.ui.open_session(aid)
        def switch_while_capturing():
            self.ui.open_session(bid)
            return None
        with patch.object(self.ui, '_capture_shop_action_scope', side_effect=switch_while_capturing):
            self.ui.read_selected_text()
        self.assertEqual(self.ui.current_session_id, bid)
        self.assertEqual(self.ui.draft_status.text(), 'B 的提示')

    def test_manual_edit_pause_switch_keeps_changes_scoped_to_original_shop(self):
        aid, bid = self.a['session_id'], self.b['session_id']
        for editor_name in ('source_text', 'draft_text'):
            with self.subTest(editor=editor_name):
                self.ui.open_session(bid)
                self.ui.source_text.setPlainText('B 问题')
                self.ui.draft_text.setPlainText('B 草稿')
                self.ui.open_session(aid)
                revision = self.ui.draft_states[aid]['revision']
                with patch.object(self.ui, '_pause_for_manual_edit', side_effect=lambda: self.ui.open_session(bid)):
                    getattr(self.ui, editor_name).setPlainText('A 的新内容 ' + editor_name)
                self.assertEqual(self.ui.current_session_id, bid)
                self.assertEqual(self.ui.source_text.toPlainText(), 'B 问题')
                self.assertEqual(self.ui.draft_text.toPlainText(), 'B 草稿')
                self.assertGreater(self.ui.draft_states[aid]['revision'], revision)
                self.ui.open_session(aid)
                self.assertEqual(getattr(self.ui, editor_name).toPlainText(), 'A 的新内容 ' + editor_name)

    def test_filters_do_not_unload_active_platform_page(self):
        self.ui.open_session(self.a["session_id"])
        browser = self.ui.pages.currentWidget()
        self.ui.search.setText("没有匹配的店铺")
        self.assertEqual(self.ui.shop_list.count(), 0)
        self.assertIs(self.ui.pages.currentWidget(), browser)
        self.assertFalse(browser.disposed)

    def test_refresh_only_refreshes_explicit_active_page(self):
        self.ui.open_session(self.a["session_id"])
        self.ui.open_session(self.b["session_id"])
        self.ui.reload_page()
        self.assertEqual(self.ui.browsers[self.a["session_id"]].loads, 1)
        self.assertEqual(self.ui.browsers[self.b["session_id"]].loads, 2)

    def test_shop_list_distinguishes_login_from_chat_and_errors(self):
        self.ui.open_session(self.a["session_id"])
        browser = self.ui.browsers[self.a["session_id"]]
        browser.current_route_kind = "login"
        self.ui._page_state_changed(self.a["session_id"], "ready", "登录页")
        self.ui._flush_scheduled_refresh()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.a["session_id"])
        self.assertIn("待扫码登录", item.data(Qt.ItemDataRole.AccessibleTextRole))
        browser.current_route_kind = "chat_url"
        self.ui._page_state_changed(self.a["session_id"], "ready", "聊天地址")
        self.ui._flush_scheduled_refresh()
        item = self.ui.shop_list.currentItem()
        self.assertIn("聊天页面 · 待核验", item.data(Qt.ItemDataRole.AccessibleTextRole))
        self.assertNotIn("已登录", item.data(Qt.ItemDataRole.AccessibleTextRole))
        self.ui._page_state_changed(self.a["session_id"], "error", "进程退出")
        self.ui._flush_scheduled_refresh()
        self.assertIn("页面异常", self.ui.shop_list.currentItem().data(Qt.ItemDataRole.AccessibleTextRole))

    def test_background_page_event_retains_shop_scroll_and_draft(self):
        for number in range(18):
            self.registry.create("pinduoduo", f"列表测试{number:02d}")
        self.ui.resize(1200, 520)
        self.ui.show()
        self.ui.open_session(self.a["session_id"])
        self.ui.source_text.setPlainText("当前未发送问题")
        self.app.processEvents()
        bar = self.ui.shop_list.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())
        position = bar.value()
        browser = self.ui.pages.currentWidget()
        self.ui._page_state_changed(self.b["session_id"], "loading", "后台加载")
        self.assertEqual(bar.value(), position)
        self.assertEqual(self.ui.current_session_id, self.a["session_id"])
        self.assertIs(self.ui.pages.currentWidget(), browser)
        self.assertEqual(self.ui.source_text.toPlainText(), "当前未发送问题")

    def test_invalid_rename_keeps_shop_page_and_draft(self):
        self.ui.open_session(self.a["session_id"])
        browser = self.ui.pages.currentWidget()
        self.ui.source_text.setPlainText("未发送的问题")
        with patch("ui.native_reception.QInputDialog.getText", return_value=("名" * 81, True)):
            self.ui.rename_shop()
        self.assertEqual(self.registry.get(self.a["session_id"])["display_name"], "测试店铺A")
        self.assertIs(self.ui.pages.currentWidget(), browser)
        self.assertEqual(self.ui.source_text.toPlainText(), "未发送的问题")
        self.assertIn("备注未保存", self.ui.status.text())

    def test_mru_write_failure_cannot_show_previous_shops_draft(self):
        self.ui.open_session(self.a["session_id"])
        self.ui.source_text.setPlainText("A客户问题")
        self.ui.draft_text.setPlainText("A未发送草稿")
        with patch.object(self.registry, "touch", side_effect=OSError("test write failure")):
            self.ui.open_session(self.b["session_id"])
        self.assertEqual(self.ui.current_session_id, self.b["session_id"])
        self.assertEqual(self.ui.source_text.toPlainText(), "")
        self.assertEqual(self.ui.draft_text.toPlainText(), "")
        self.assertEqual(self.ui.browsers[self.b["session_id"]].loads, 1)
        self.ui.open_session(self.a["session_id"])
        self.assertEqual(self.ui.draft_text.toPlainText(), "A未发送草稿")

    def test_changed_question_keeps_draft_but_blocks_stale_copy(self):
        self.ui.open_session(self.a["session_id"])
        self.ui.source_text.setPlainText("第一位客户问题")
        self.ui.draft_text.setPlainText("上一客户的未发送草稿")
        self.assertTrue(self.ui.copy_button.isEnabled())
        self.ui.source_text.setPlainText("下一位客户问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "上一客户的未发送草稿")
        self.assertFalse(self.ui.copy_button.isEnabled())
        with patch("ui.native_reception.QApplication.clipboard") as clipboard:
            self.ui.copy_draft()
            clipboard.assert_not_called()
        self.ui.open_session(self.b["session_id"])
        self.ui.open_session(self.a["session_id"])
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.ui.draft_text.setPlainText("人工核对后的新回复")
        self.assertTrue(self.ui.copy_button.isEnabled())

    def test_disposed_host_cannot_open_any_browser_after_unlock(self):
        self.ui.open_session(self.a["session_id"])
        browser = self.ui.browsers[self.a["session_id"]]
        self.ui.dispose()
        self.ui.open_session(self.b["session_id"])
        self.assertTrue(browser.disposed)
        self.assertEqual(self.ui.browsers, {})
        self.assertEqual(self.ui.current_session_id, self.a["session_id"])

    def test_dispose_cancels_manual_async_draft_before_releasing_browser(self):
        self.ui.open_session(self.a["session_id"])
        browser = self.ui.browsers[self.a["session_id"]]
        entered, cleaned = threading.Event(), threading.Event()

        async def generation(*_args):
            entered.set()
            try:
                await asyncio.sleep(3600)
            finally:
                await asyncio.sleep(0)
                cleaned.set()

        candidates = []
        worker = ReceptionDraftWorker(self.a, 1, "合成问题", self.ui)
        worker.ready.connect(lambda *_args: candidates.append(True))
        self.ui.workers.append(worker)
        with patch("core.reception_drafts.generate_reception_draft", generation):
            worker.start()
            self.assertTrue(entered.wait(3))
            self.assertTrue(self.ui.dispose())
        self.app.processEvents()
        self.assertTrue(cleaned.is_set())
        self.assertFalse(worker.isRunning())
        self.assertEqual(candidates, [])
        self.assertTrue(browser.disposed)

    def test_shutdown_timeout_keeps_page_and_can_complete_after_worker_stops(self):
        self.ui.open_session(self.a["session_id"])
        browser = self.ui.browsers[self.a["session_id"]]
        from unittest.mock import Mock
        worker = Mock()
        worker.isRunning.return_value = True
        worker.wait.return_value = False
        self.ui.workers.append(worker)
        self.assertFalse(self.ui.dispose())
        self.assertFalse(browser.disposed)
        self.assertIn(self.a["session_id"], self.ui.browsers)
        self.ui.open_session(self.b["session_id"])
        self.assertNotIn(self.b["session_id"], self.ui.browsers)
        worker.request_stop.assert_called_once()
        worker.isRunning.return_value = False
        self.assertTrue(self.ui.dispose())
        self.assertTrue(browser.disposed)

    def _account_probe_fixture(self):
        self.ui.open_session(self.b["session_id"])
        browser = self.ui.browsers[self.b["session_id"]]
        callbacks = []
        page = SimpleNamespace(runJavaScript=lambda _script, callback: callbacks.append(callback))
        browser.view = SimpleNamespace(page=lambda: page)
        browser.current_route_kind = "chat_url"
        return browser, callbacks

    def test_account_probe_binds_real_identity_without_arming_auto(self):
        browser, callbacks = self._account_probe_fixture()
        with patch("core.reception_dom.build_account_identity_script", return_value="account-only-read", create=True), \
             patch("core.reception_dom.normalize_account_identity", create=True,
                   return_value={"verified": True, "shop_id": "official-shop-123", "user_id": "operator-456"}):
            self.ui._probe_account_identity(self.b["session_id"], browser)
            self.assertEqual(len(callbacks), 1)
            callbacks[0]({})
        stored = self.registry.get(self.b["session_id"])
        self.assertEqual((stored["shop_id"], stored["user_id"]), ("official-shop-123", "operator-456"))
        self.assertTrue(stored["identity_verified"])
        self.assertFalse(self.ui.auto_controller.is_enabled(self.b["session_id"]))
        self.assertEqual(self.ui.account_states[self.b["session_id"]], "verified")

    def test_account_probe_discards_old_document_callback(self):
        browser, callbacks = self._account_probe_fixture()
        with patch("core.reception_dom.build_account_identity_script", return_value="account-only-read", create=True), \
             patch("core.reception_dom.normalize_account_identity", create=True,
                   return_value={"verified": True, "shop_id": "official-shop-123", "user_id": "operator-456"}) as normalized:
            self.ui._probe_account_identity(self.b["session_id"], browser)
            self.ui._page_state_changed(self.b["session_id"], "loading", "正在加载")
            callbacks[0]({})
            normalized.assert_not_called()
        self.assertFalse(self.registry.get(self.b["session_id"])["identity_verified"])

    def test_account_mismatch_rebinds_to_scanned_identity(self):
        browser, callbacks = self._account_probe_fixture()
        sid = self.b["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "douyin",
            "shop_id": "official-shop-123", "user_id": "operator-456"})
        self.ui._auto_reply_toggled(True)
        with patch("core.reception_dom.build_account_identity_script", return_value="account-only-read", create=True), \
             patch("core.reception_dom.normalize_account_identity", create=True,
                   return_value={"verified": True, "shop_id": "another-shop-789", "user_id": "another-operator-111"}):
            self.ui._probe_account_identity(sid, browser)
            callbacks[0]({})
        stored = self.registry.get(sid)
        # 以扫码为准（WebView2 迁移重登）：换号重登直接重绑 shop_id/user_id，
        # 而不是判 mismatch 卡死；保留「想自动回复」偏好。
        self.assertEqual(stored["shop_id"], "another-shop-789")
        self.assertEqual(stored["user_id"], "another-operator-111")
        self.assertTrue(stored["identity_verified"])
        self.assertTrue(stored["auto_reply_enabled"])
        self.assertEqual(self.ui.account_states[sid], "verified")
        self.assertNotIn(sid, getattr(self.ui.fleet, "_explicit_pause", set()))


if __name__ == "__main__":
    unittest.main()
