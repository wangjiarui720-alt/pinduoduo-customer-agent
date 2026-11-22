"""Render the actual integrated Qt shell with isolated synthetic page fixtures.

No database, browser profile, model or platform is connected. The center fixture
only explains where the unchanged native platform reception page is hosted.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QCoreApplication, QEvent
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                            QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)
from core.embedded_sessions import EmbeddedSessionRegistry
from ui.main_ui import MainWindow
from ui.native_reception import NativeReceptionUI, _ShopCard
from ui.reception_shop_manager import ReceptionShopManagerUI
from ui.reception_strategy_editor import ReceptionStrategyEditorUI
from core.reception_reply_strategies import ReceptionReplyStrategyStore
from ui.reception_shop_settings import ReceptionShopSettingsUI


class FixturePage(QFrame):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(name + " · 仅用于导航布局预览"))
        # Navigation may intentionally omit a legacy page. Do not expose its
        # uninstalled placeholder at the parent window's default (0, 0).
        self.hide()

    def _open_manual_review_dialog(self):
        pass


class PlatformFixture(QWidget):
    page_state = pyqtSignal(str, str)
    page_title = pyqtSignal(str)
    avatar_ready = pyqtSignal(str, str)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.current_route_kind = "chat_url"
        self.loads = 0
        self.setStyleSheet("""
            PlatformFixture { background:#F6F7FC; }
            QLabel { color:#465269; background:transparent; }
            QFrame#fixture-queue, QFrame#fixture-order { background:white; border:1px solid #E8ECF3; }
            QLabel#fixture-banner { background:#FFF3DF; color:#9D651A; padding:12px; }
            QLabel#fixture-heading { color:#263A57; font-weight:600; padding:10px; }
            QLabel#fixture-inbound { background:white; color:#243A53; border-radius:8px; padding:14px; }
            QLabel#fixture-outbound { background:#E0EEFF; color:#243A53; border-radius:8px; padding:14px; }
            QLabel#fixture-customer { background:#F0F5FF; color:#315EF4; border-radius:5px; padding:12px; }
            QPlainTextEdit { background:white; border:1px solid #E0E6F0; border-radius:4px; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        banner = QLabel("原生平台接待区域示意 · 全部为演示内容 · 未连接任何账号")
        banner.setObjectName("fixture-banner")
        banner.setWordWrap(True)
        outer.addWidget(banner)
        body = QHBoxLayout()
        body.setSpacing(1)
        queue = QFrame()
        queue.setObjectName("fixture-queue")
        queue.setFixedWidth(165)
        queue_layout = QVBoxLayout(queue)
        heading = QLabel("当前会话  /  最近联系")
        heading.setWordWrap(True)
        heading.setObjectName("fixture-heading")
        queue_layout.addWidget(heading)
        customer = QLabel("示例买家\n\n这款商品有现货吗？")
        customer.setObjectName("fixture-customer")
        customer.setWordWrap(True)
        queue_layout.addWidget(customer)
        queue_layout.addStretch()
        body.addWidget(queue)
        chat = QWidget()
        chat_layout = QVBoxLayout(chat)
        header = QLabel("示例买家  ·  平台原生会话")
        header.setObjectName("fixture-heading")
        chat_layout.addWidget(header)
        inbound = QLabel("这款商品有现货吗？")
        inbound.setObjectName("fixture-inbound")
        inbound.setWordWrap(True)
        chat_layout.addWidget(inbound, 0, Qt.AlignmentFlag.AlignLeft)
        note = QLabel("正式运行时，此区域由已登录的平台页面直接提供。\n会话、历史消息、商品卡片和订单操作沿用原页面。")
        note.setWordWrap(True)
        chat_layout.addStretch()
        chat_layout.addWidget(note)
        chat_layout.addStretch()
        editor = QPlainTextEdit()
        editor.setReadOnly(True)
        editor.setPlaceholderText("平台原生回复输入区（本预览不可发送）")
        editor.setMaximumHeight(115)
        chat_layout.addWidget(editor)
        body.addWidget(chat, 1)
        order = QFrame()
        order.setObjectName("fixture-order")
        order.setFixedWidth(165)
        order_layout = QVBoxLayout(order)
        order_layout.addWidget(QLabel("订单   商品   快捷短语"))
        order_layout.addSpacing(16)
        copy = QLabel("平台提供原始上下文\n\n商品卡片\n历史订单\n售后工单\n物流与会话搜索")
        copy.setWordWrap(True)
        order_layout.addWidget(copy)
        order_layout.addStretch()
        body.addWidget(order)
        outer.addLayout(body, 1)

    def open(self):
        self.loads += 1
        self.page_state.emit("ready", "布局预览 · 未连接平台")

    def reload(self):
        self.open()

    def selected_text(self):
        return "这款商品有现货吗？"

    def dispose(self):
        pass


class PreviewWindow(MainWindow):
    def __init__(self, registry):
        self.preview_registry = registry
        self.preview_initialized = False
        super().__init__()
        self.lazy_load_views()

    def lazy_load_views(self):
        if self.preview_initialized:
            return
        self.preview_initialized = True
        for attribute, name in (
            ("monitor_view", "自动回复"), ("customer_workspace_view", "AI辅助记录"),
            ("auto_reply_policy_view", "自动回复策略"), ("review_recovery_view", "评价恢复任务"),
            ("reply_quality_view", "回复质检"),
            ("compensation_policy_view", "补偿策略"), ("keyword_manager_view", "关键词管理"),
            ("user_manager_view", "账号管理"), ("knowledge_view", "KnowledgeUI"),
            ("chat_learning_view", "聊天学习"), ("settingInterface", "设置"),
            ("membership_plans_view", "套餐购买"), ("membership_orders_view", "我的订单"),
            ("power_usage_view", "算力消耗明细"), ("invite_reward_view", "邀请有奖"),
            ("contact_us_view", "联系我们"),
        ):
            setattr(self, attribute, FixturePage(name, self))
        self.native_reception_view = NativeReceptionUI(
            self, registry=self.preview_registry, browser_factory=PlatformFixture,
            import_legacy=False, enable_auto_reply=False, enable_identity_probe=False,
        )
        self.native_reception_view._restored = True
        self.reception_shop_manager_view = ReceptionShopManagerUI(self.native_reception_view, self)
        self.reception_shop_manager_view.activate_reception.connect(lambda: self.switchTo(self.native_reception_view))
        from ui.reception_dashboard import ReceptionDashboard
        self.reception_dashboard_view = ReceptionDashboard(self.native_reception_view, self)
        self.reception_dashboard_view.enter_reception.connect(lambda: self.switchTo(self.native_reception_view))
        from ui.reception_help import ReceptionHelpUI
        self.reception_help_view = ReceptionHelpUI(self)
        self.reception_help_view.return_requested.connect(lambda: self.switchTo(self.native_reception_view))
        rule_store = ReceptionReplyStrategyStore(self.preview_registry.path.parent / "rules.json")
        rule_store.save_rule({"name": "库存咨询（演示，未启用）", "platform": "douyin", "keywords": ["现货", "有货"],
                             "excluded_keywords": ["退款"], "priority": 10,
                             "reply": "根据当前商品的已核实库存答复；未知时请先核实。"})
        self.reception_strategy_editor_view = ReceptionStrategyEditorUI(self.native_reception_view, self, store=rule_store)
        self.reception_strategy_editor_view.rules_changed.connect(self.native_reception_view.pause_native_auto)
        self.reception_shop_settings_view = ReceptionShopSettingsUI(
            self.native_reception_view, self, knowledge_source_loader=lambda: [
                {"internal_id": 1, "platform": "pinduoduo", "shop_id": "demo-source-shop",
                 "display_name": "原库知识来源（演示）"}])
        self.reception_shop_settings_view.changed.connect(self.native_reception_view.pause_native_scope)
        self.initNavigation()
        self.native_reception_view.tool_requested.connect(self.open_tool)
        self.titleBar.set_tools_ready()
        self.switchTo(self.native_reception_view)

    def closeEvent(self, event):
        self.native_reception_view.dispose()
        self.reception_shop_manager_view.dispose()
        event.accept()  # Never imports/stops the real background manager.


def main():
    import traceback
    def report_error(kind, value, trace):
        traceback.print_exception(kind, value, trace, file=sys.__stderr__)
        with (ROOT / "temp" / "onedesk-rea" / "preview-exceptions.log").open("a", encoding="utf-8") as log:
            traceback.print_exception(kind, value, trace, file=log)
    sys.excepthook = report_error
    def stage(name):
        print(json.dumps({"preview_stage": name}), flush=True)
    app = QApplication.instance() or QApplication([])
    for filename in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
        QFontDatabase.addApplicationFont(filename)
    app.setFont(QFont("Microsoft YaHei", 9))
    output = ROOT / "temp" / "onedesk-rea"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="integrated-qt-preview-") as folder:
        registry = EmbeddedSessionRegistry(Path(folder) / "sessions.json")
        first = registry.create("douyin", "示例服饰店（演示）")
        registry.bind_verified_identity(first["session_id"], {"success": True, "platform": "douyin",
            "shop_id": "demo-official-shop", "user_id": "demo-operator"})
        second = registry.create("pinduoduo", "示例家居店（演示）")
        registry.bind_verified_identity(second["session_id"], {"success": True, "platform": "pinduoduo",
            "shop_id": "demo-target-shop", "user_id": "demo-target-operator"})
        window = PreviewWindow(registry)
        from core.reception_shop_settings import DEFAULT_SETTINGS
        from core.reception_service_profile import DEFAULT_PROFILE
        window.reception_shop_settings_view.store.save("douyin", "demo-official-shop",
            {**DEFAULT_SETTINGS, "service_profile": DEFAULT_PROFILE})
        native = window.native_reception_view
        native.open_session(first["session_id"])
        # The synthetic page has no real identity probe. Explicitly select it
        # for layout capture; never present the login empty-state over it.
        native.pages.setCurrentWidget(native.browsers[first["session_id"]])
        native.empty.hide()
        native.ai_button.setChecked(True)
        native.source_text.setPlainText("这款商品有现货吗？")
        native.draft_status.setText("演示模式 · 未调用模型 · 未发送消息")
        native.status.setText("布局预览 · 平台区域为合成示意 · 未连接任何账号")
        window.resize(1480, 768)
        window.show()

        def finish_capture():
            stage("capture_ai_settings")
            window.grab().save(str(output / "integrated-shop-ai-preview.png"))
            wizard = window.reception_shop_settings_view.build_setup_wizard()
            wizard.show()
            for page in range(6):
                wizard.set_step(page)
                app.processEvents()
                wizard.grab().save(str(output / f"integrated-shop-setup-{page + 1}.png"))
            wizard.resize(720, 480)
            for page in (2, 4, 5):
                wizard.set_step(page)
                app.processEvents()
                wizard.grab().save(str(output / f"integrated-shop-setup-{page + 1}-compact.png"))
            wizard.set_step(2)
            courier_select = wizard.controls["couriers"]
            courier_select.set_values(["顺丰", "演示自定义物流"])
            courier_select.open_popup()
            app.processEvents()
            courier_select.popup.grab().save(str(output / "integrated-logistics-select-preview.png"))
            courier_select.search.setText("顺丰")
            app.processEvents()
            courier_select.popup.grab().save(str(output / "integrated-logistics-search-preview.png"))
            courier_select.popup.hide()
            wizard.reject()
            wizard.deleteLater()
            copy_dialog = window.reception_shop_settings_view.build_basic_copy_dialog()
            copy_dialog.show()
            copy_dialog._select_all(True)
            app.processEvents()
            copy_dialog.grab().save(str(output / "integrated-shop-copy-preview.png"))
            copy_dialog.resize(500, 420)
            app.processEvents()
            copy_dialog.grab().save(str(output / "integrated-shop-copy-preview-compact.png"))
            copy_dialog.reject()  # Preview never commits a copy or starts reception.
            copy_dialog.deleteLater()
            manifest = {"scope": "actual_qt_shell_and_native_host_with_synthetic_platform_fixture",
                        "connected_accounts": 0, "platform_actions": 0, "model_calls": 0,
                        "sizes": [[1480, 768], [960, 600]], "preview_only": True}
            (output / "integrated-preview.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            window.close()
            stage("window_closed")
            app.quit()

        def capture_rules_editor_bottom():
            stage("capture_rules_editor_bottom")
            window.grab().save(str(output / "integrated-rules-preview-bottom.png"))
            window.open_tool("ai_settings")
            QTimer.singleShot(900, finish_capture)

        def capture_rules_editor():
            stage("capture_rules_editor")
            strategy = window.reception_strategy_editor_view
            if strategy.content_stack.currentIndex() != 1 or not strategy.editor_scroll.isVisible():
                raise RuntimeError("strategy_editor_not_visible")
            window.grab().save(str(output / "integrated-rules-editor-preview.png"))
            scroll = strategy.editor_scroll.verticalScrollBar()
            scroll.setValue(scroll.maximum())
            QTimer.singleShot(80, capture_rules_editor_bottom)

        def capture_rules():
            stage("capture_rules")
            # Keep the established overview filename for existing consumers.
            window.grab().save(str(output / "integrated-rules-preview.png"))
            strategy = window.reception_strategy_editor_view
            item = strategy.rule_list.item(0)
            if item is None:
                raise RuntimeError("strategy_fixture_rule_missing")
            strategy._overview_edit(item.data(Qt.ItemDataRole.UserRole))
            QTimer.singleShot(80, capture_rules_editor)

        def capture_shops():
            stage("capture_shops")
            window.grab().save(str(output / "integrated-shop-manager-preview.png"))
            window.resize(960, 600)
            QTimer.singleShot(120, capture_compact_shops)

        def capture_compact_shops():
            table = window.reception_shop_manager_view.table
            scroll = table.verticalScrollBar()
            scroll.setValue(scroll.minimum())
            window.grab().save(str(output / "integrated-shop-manager-preview-compact.png"))
            table.scrollToBottom()
            app.processEvents()
            window.grab().save(str(output / "integrated-shop-manager-preview-compact-actions.png"))
            scroll.setValue(scroll.minimum())
            window.resize(1480, 768)
            window.switchTo(window.reception_strategy_editor_view)
            window.reception_strategy_editor_view.rule_list.setCurrentRow(0)
            QTimer.singleShot(900, capture_rules)

        def capture_compact():
            stage("capture_compact")
            window.grab().save(str(output / "integrated-workbench-preview-compact.png"))
            if "--shell-only" in sys.argv:
                dialog, _, _ = native._build_add_shop_dialog("douyin")
                dialog.show()
                app.processEvents()
                dialog.grab().save(str(output / "integrated-add-shop-preview.png"))
                dialog.reject()
                dialog.deleteLater()
                state_preview = QFrame()
                state_preview.setWindowTitle("店铺状态预览（演示）")
                state_preview.setStyleSheet("QFrame { background:white; }")
                state_layout = QVBoxLayout(state_preview)
                for state in ("值班中", "等待平台回执", "结果待核验", "重连中", "只读观察中"):
                    card = _ShopCard(native._shop_icon("douyin"), "演示店铺 · " + state,
                                     True, state, True, ai_enabled=True, reception_state=state)
                    card.setFixedSize(264, 92)
                    state_layout.addWidget(card)
                state_preview.show()
                app.processEvents()
                state_preview.grab().save(str(output / "integrated-shop-states-preview.png"))
                state_preview.close()
                state_preview.deleteLater()
                (output / "integrated-shell-preview.json").write_text(json.dumps({
                    "scope": "actual_qt_shell_synthetic_platform", "preview_only": True,
                    "connected_accounts": 0, "platform_actions": 0, "model_calls": 0,
                    "sizes": [[1480, 768], [960, 600]],
                }, indent=2), encoding="utf-8")
                window.close()
                app.quit()
                return
            window.switchTo(window.reception_shop_manager_view)
            window.resize(1480, 768)
            QTimer.singleShot(900, capture_shops)

        def capture():
            stage("capture_reception")
            window.grab().save(str(output / "integrated-workbench-preview.png"))
            native.ai_button.setChecked(False)
            window.resize(960, 600)
            QTimer.singleShot(100, capture_compact)

        QTimer.singleShot(400, capture)
        app.exec()
        stage("event_loop_finished")
        # Explicitly release the QWidget tree while QApplication still exists.
        # Callback closures retain `window`/`native` after main returns; relying
        # on Python finalization can destroy QApplication before those widgets.
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        stage("widgets_released")
    print(json.dumps({"preview": "rendered", "platform_actions": 0}), flush=True)


if __name__ == "__main__":
    main()
