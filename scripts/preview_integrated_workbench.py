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
from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import Qt, QPoint, QTime, QTimer, pyqtSignal, QCoreApplication, QEvent
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPixmap, QTextDocument
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
                            QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)
from core.embedded_sessions import EmbeddedSessionRegistry
from config import Config
from ui.auto_reply_policy_ui import AutoReplyPolicyUI
from ui.main_ui import MainWindow
from ui.chat_learning_ui import ChatLearningUI
from ui.Knowledge_ui import KnowledgeUI
from ui.native_reception import NativeReceptionUI, _ShopCard
from ui.product_knowledge_entry import ProductEntryDialog
from ui.reception_shop_manager import ReceptionShopManagerUI
from ui.reception_strategy_editor import ReceptionStrategyEditorUI
from core.reception_reply_strategies import ReceptionReplyStrategyStore
from ui.reception_shop_settings import ReceptionShopSettingsUI
from ui.reply_quality_ui import ReplyQualityUI
from ui.setting_ui import SettingUI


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
            ("review_recovery_view", "评价恢复任务"),
            ("compensation_policy_view", "补偿策略"), ("keyword_manager_view", "关键词管理"),
            ("user_manager_view", "账号管理"),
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
        self.reception_dashboard_view.open_reception_attention.connect(self._open_dashboard_reception_attention)
        self.reception_dashboard_view.open_confirmed_replies.connect(self._open_dashboard_confirmed_replies)
        self.reception_dashboard_view.open_scoped_reconciliation.connect(self._open_dashboard_reconciliation)
        self.reply_quality_view = ReplyQualityUI(self)
        self.reply_quality_view.platform_answers_requested.connect(self._open_quality_platform_answers)
        self.reply_quality_view._registry = self.preview_registry
        self.reply_quality_view._store = SimpleNamespace(list_items=lambda: [dict(
            key="demo-review", platform="douyin", shop_id="demo-official-shop",
            customer_uid="demo-buyer", source_text="请问这件衣服是什么面料？",
            reply_text="我帮您核对这款商品的面料。", sent_at=0,
            send_status="SENT_UNVERIFIED", status="pending",
        )])
        from ui.reception_help import ReceptionHelpUI
        self.reception_help_view = ReceptionHelpUI(self)
        self.reception_help_view.return_requested.connect(lambda: self.switchTo(self.native_reception_view))
        from ui.manual_page import ManualPage
        self.manual_view = ManualPage(self)
        self.manual_view.navigate_requested.connect(self._open_manual_link)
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
        self.settingInterface = SettingUI(self)
        self.settingInterface.network_diagnostics_card.bind_shop_attention(self._open_settings_reception_attention)
        self.settingInterface.network_diagnostics_card.bind_login_attention(
            lambda: self._open_settings_reception_attention(login_only=True))
        self.settingInterface.network_diagnostics_card.bind_receipt_ledger(self._open_settings_receipt_ledger)
        self.settingInterface.network_diagnostics_card.bind_douyin_receipt_ledger(
            lambda: self._open_settings_receipt_ledger(platform="douyin"))
        self.settingInterface.network_diagnostics_card.bind_human_followups(
            lambda: self._open_settings_human_followups(from_diagnostics=True))
        self.chat_learning_view = ChatLearningUI(self)
        self.knowledge_view = KnowledgeUI(self)
        self.knowledge_view.shop_ai_settings_requested.connect(self._open_knowledge_shop_settings)
        scope_path = self.preview_registry.path.parent / "scope-config.json"
        scope_path.write_text("{}", encoding="utf-8")
        isolated_config = Config(scope_path, auto_create=False)
        self.auto_reply_policy_view = AutoReplyPolicyUI(self, config_store=isolated_config)
        self.auto_reply_policy_view.keyword_settings_button.clicked.connect(self._open_scope_keyword_settings)
        from core.reception_reply_timing import ReceptionReplyTimingStore
        from ui.reception_pacing_ui import ReceptionPacingUI
        self.reception_pacing_view = ReceptionPacingUI(
            self, config_store=isolated_config, shop_lister=list,
            timing_store=ReceptionReplyTimingStore(scope_path.with_name("preview-timing.json")),
            reception_host=self.native_reception_view,
        )
        self.reception_pacing_view.global_settings_requested.connect(self._open_pacing_global_settings)
        self.settingInterface.human_coop_card.shop_pacing_requested.connect(self._open_global_to_shop_pacing)
        from ui.learning_workspace import LearningWorkspaceUI
        self.learning_workspace_view = LearningWorkspaceUI(
            self, ledger_path=scope_path.with_name("preview-ledger.sqlite3"),
            ticket_store=Mock(), refund_executor=Mock(),
        )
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
    output = Path(os.environ.get("VUTIDE_PREVIEW_OUTPUT", ROOT / "temp" / "onedesk-rea"))
    output.mkdir(parents=True, exist_ok=True)
    measured_minimum_sizes = {}
    minimum_resize_retries = []
    pacing_navigation = {}

    def report_error(kind, value, trace):
        traceback.print_exception(kind, value, trace, file=sys.__stderr__)
        with (output / "preview-exceptions.log").open("a", encoding="utf-8") as log:
            traceback.print_exception(kind, value, trace, file=log)
        if QApplication.instance() is not None:
            QApplication.exit(1)
    sys.excepthook = report_error
    def stage(name):
        print(json.dumps({"preview_stage": name}), flush=True)
    app = QApplication.instance() or QApplication([])
    for filename in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
        QFontDatabase.addApplicationFont(filename)
    app.setFont(QFont("Microsoft YaHei", 9))
    offline_quota = Mock()
    offline_quota.logged_in.return_value = False
    offline_quota.refresh_quota.return_value = None
    offline_quota.snapshot.return_value = {}
    chat_records = Mock()
    chat_records.get_shop_keys.return_value = [("demo-shop", "示例服饰店")]
    chat_records.list_records.return_value = [SimpleNamespace(id=1,
        created_at=datetime(2026, 1, 1, 10), shop_name="示例服饰店", shop_key="demo-shop",
        customer_uid="demo-buyer", role="customer", content="这件衣服是什么面料？", is_learned=False,
    )]
    knowledge = Mock()
    knowledge.get_all_shops.return_value = [
        SimpleNamespace(id=1, shop_name="示例服饰店", channel_id=1, shop_id="demo-knowledge-shop",
                        channel=SimpleNamespace(channel_name="pinduoduo")),
        SimpleNamespace(id=2, shop_name="示例家居店", channel_id=1, shop_id="demo-import-shop",
                        channel=SimpleNamespace(channel_name="pinduoduo")),
    ]
    knowledge_session = Mock()
    knowledge_session.execute.return_value.scalars.return_value.all.return_value = knowledge.get_all_shops.return_value
    knowledge.get_session.side_effect = lambda: nullcontext(knowledge_session)
    knowledge.get_all_tags.return_value = []
    demo_case = SimpleNamespace(
        id=10, shop_id=1, title="示例面料咨询", content="可按商品资料核对面料。",
        tags="", enabled=True, created_at=None, updated_at=None,
    )
    knowledge.list_customer_service_with_disabled.side_effect = lambda shop_id: [demo_case] if shop_id == 1 else []
    knowledge.list_products_by_shop.return_value = [SimpleNamespace(
        id=101, shop_id=1, goods_id=101, goods_name="示例针织上衣",
        extracted_content="演示面料信息", learn_status="learned", price="29",
        last_extracted_at=None, thumb_url=None,
    )]
    knowledge.list_base_rules.return_value = []
    with (
        tempfile.TemporaryDirectory(prefix="integrated-qt-preview-") as folder,
        patch("core.embedded_sessions._report_shop_binding"),
        patch("ui.main_ui.VutideTitleBar._refresh_health", lambda bar: bar._refresh_banner(0, 0)),
        patch("ui.main_ui.VutideTitleBar._load_custom_avatar", return_value=None),
        patch("ui.setting_profile_cards.load_custom_avatar", return_value=None),
        patch("ui.setting_profile_cards.load_nickname", return_value=""),
        patch("ui.setting_profile_cards.quota_client", return_value=offline_quota),
        patch("ui.reception_dashboard.ReceptionDashboard.refresh"),
        patch("core.quota_client.quota_client", return_value=offline_quota),
        patch.object(ReplyQualityUI, "_try_bind_registry"),
        patch.object(ReplyQualityUI, "_try_bind_store"),
        patch.object(SettingUI, "loadConfig"),
        patch("ui.setting_ui._read_verified_config_file", return_value=(b"", {})),
        patch("ui.onedesk_settings_cards._read_fleet_snapshot", return_value=None),
        patch("ui.chat_learning_ui.ChatRecordService", return_value=chat_records),
        patch("ui.chat_learning_ui.container", Mock(**{
            "is_registered.return_value": True, "get.return_value": knowledge,
        })),
        patch.object(ChatLearningUI, "_load_auto_pref", return_value=False),
        patch("ui.Knowledge_ui.container.get", return_value=knowledge),
        patch("ui.Knowledge_ui.ProductSyncService"),
    ):
        registry = EmbeddedSessionRegistry(Path(folder) / "sessions.json")
        first = registry.create("douyin", "示例服饰店（演示）")
        registry.bind_verified_identity(first["session_id"], {"success": True, "platform": "douyin",
            "shop_id": "demo-official-shop", "user_id": "demo-operator"})
        second = registry.create("pinduoduo", "示例家居店（演示）")
        registry.bind_verified_identity(second["session_id"], {"success": True, "platform": "pinduoduo",
            "shop_id": "demo-target-shop", "user_id": "demo-target-operator"})
        window = PreviewWindow(registry)

        def resize_preview_window(width, height):
            window.resize(width, height)
            if (width, height) != (880, 600):
                return
            app.processEvents()
            if (window.width(), window.height()) != (width, height):
                minimum_resize_retries.append(window.stackedWidget.currentWidget().objectName())
                window.resize(width, height)
                app.processEvents()
            if (window.width(), window.height()) != (width, height):
                raise RuntimeError(f"Minimum preview size not reached: {window.size()}")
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
            window.resize(960, 600)
            app.processEvents()
            window.grab().save(str(output / "integrated-shop-ai-preview-compact.png"))
            resize_preview_window(880, 600)
            page = window.reception_shop_settings_view
            status = page.status_label
            previous_status = status.text()
            status.setText("保存结果未确认；草稿仍保留，请核对配置和接待状态，避免重复操作。")
            app.processEvents()
            button = page.save_button
            assert window.rect().contains(button.mapTo(window, button.rect().bottomRight())), (
                window.size(), page.geometry(), button.parentWidget().geometry(), button.geometry(),
            )
            assert status.height() >= status.heightForWidth(status.width()), status.geometry()
            measured_minimum_sizes["shop_ai"] = [window.width(), window.height()]
            window.grab().save(str(output / "integrated-shop-ai-preview-minimum.png"))
            status.setText(previous_status)
            window.resize(1480, 768)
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
            stage("capture_dashboard")
            dashboard = window.reception_dashboard_view
            choose_ai_page(dashboard)
            sessions = window.preview_registry.list_sessions()
            blocked_id = second["session_id"]
            blocked = dict(phase="BLOCKED", reason="RECEIVE_RESULT_UNVERIFIED", enabled=False, ready=False)
            processing = dict(phase="RUNNING", reason="BACKEND_DELIVERY_PENDING", enabled=True, ready=True,
                              dispatch_pending=True, in_flight=True)
            store_states = {row["session_id"]: blocked if row["session_id"] == blocked_id else processing
                            for row in sessions}
            report = dict(phase="PARTIAL", total=len(sessions), ready=1, preparing=0, source_ready=0,
                          reconnecting=0, stores=store_states)
            manager = window.reception_shop_manager_view
            manager.search_edit.setText("不应沿用的旧筛选")
            blocked_source = {"receive_result_unverified": True,
                              "receive_unverified_cause": "RECEIVE_MARK_RETIRE",
                              "receive_unverified_detail": {"action": "stop", "check": "cleanup_scope_unverified"}}
            source = SimpleNamespace(metadata=lambda sid: blocked_source if sid == blocked_id else {})
            with (patch.object(native, "fleet", Mock(metadata=Mock(return_value=report),
                                                    store_metadata=store_states.get)),
                  patch.object(native, "store_runtime", Mock(metadata=Mock(return_value={}))),
                  patch.object(native, "store_source", source)):
                dashboard._refresh_shops(sessions)
                subtitle = dashboard.shop_total.sub_label.text()
                if not all(label in subtitle for label in ("接待就绪 1 店", "待核对 1 店", "其中 1 店接收结果待核验", "有接待任务处理中 1 店")):
                    raise RuntimeError("dashboard did not distinguish readiness and active work")
                original_size, original_minimum = window.size(), window.minimumSize()
                scroll = dashboard.dashboard_scroll
                original_scroll = scroll.verticalScrollBar().value()
                window.setMinimumWidth(780)
                window.resize(780, 600)
                app.processEvents()
                scroll.ensureWidgetVisible(dashboard.shop_total, 0, 8)
                app.processEvents()
                subtitle_label = dashboard.shop_total.sub_label
                bounds = subtitle_label.rect().translated(subtitle_label.mapTo(
                    scroll.viewport(), subtitle_label.rect().topLeft()))
                if not scroll.viewport().rect().contains(bounds):
                    raise RuntimeError("dashboard task count was outside the compact viewport")
                window.grab().save(str(output / "integrated-dashboard-active-reception-compact.png"))
                store_states[blocked_id] = dict(blocked, reason="LOGIN_REQUIRED")
                dashboard._refresh_shops(sessions)
                app.processEvents()
                if ("其中 1 店等待平台登录核验" not in subtitle_label.text()
                        or dashboard.shop_attention_button.text() != "核对 1 家店铺"):
                    raise RuntimeError("Dashboard did not distinguish login wait within the existing attention count")
                scroll.ensureWidgetVisible(dashboard.shop_attention_button, 0, 8)
                app.processEvents()
                if not window.grab().save(str(output / "integrated-dashboard-login-wait-compact.png")):
                    raise RuntimeError("Dashboard login wait preview could not be written")
                store_states[blocked_id] = blocked
                dashboard._refresh_shops(sessions)
                window.setMinimumSize(original_minimum)
                window.resize(original_size)
                scroll.verticalScrollBar().setValue(original_scroll)
                app.processEvents()
                attention_button = dashboard.shop_attention_button
                if attention_button.text() != "核对 1 家店铺" or "1 家" not in attention_button.accessibleName():
                    raise RuntimeError("dashboard attention shortcut did not identify its shop count")
                if dashboard.shop_attention_button.isHidden():
                    raise RuntimeError("dashboard did not expose the reception attention shortcut")
                resize_preview_window(880, 600)
                app.processEvents()
                rank = dashboard.rank_panel
                rank_layout = rank.layout()
                if rank.height() > rank_layout.sizeHint().height() + 24:
                    raise RuntimeError("Compact dashboard rankings use more height than their content needs")
                dashboard.dashboard_scroll.ensureWidgetVisible(attention_button, 0, 8)
                app.processEvents()
                viewport = dashboard.dashboard_scroll.viewport()
                bounds = attention_button.rect().translated(attention_button.mapTo(viewport, QPoint()))
                if not viewport.rect().contains(bounds):
                    raise RuntimeError("Dashboard shop attention is clipped at the minimum window")
                window.grab().save(str(output / "integrated-dashboard-attention-preview-minimum.png"))
                with (patch("core.reception_dashboard_stats.reply_send_stats", return_value=dict(
                        source="ready", sent=0, pending=3, failed=0, total=3, unverified=2)),
                      patch.object(dashboard, "_refresh_totals")):
                    dashboard._refresh_reply_stats()
                app.processEvents()
                confirm_card = dashboard.reply_confirm
                scroll.ensureWidgetVisible(confirm_card, 0, 8)
                app.processEvents()
                note = confirm_card.sub_label
                bounds = note.rect().translated(note.mapTo(viewport, QPoint()))
                if (confirm_card.value_label.text() != "—" or "3 条待处理、2 条待核验" not in note.text()
                        or note.height() < note.heightForWidth(note.width())
                        or not viewport.rect().contains(bounds)):
                    raise RuntimeError("Dashboard confirmation coverage note is incorrect or clipped")
                if not window.grab().save(str(output / "integrated-dashboard-confirmation-pending-minimum.png")):
                    raise RuntimeError("Dashboard confirmation preview could not be saved")
                with (patch("core.reception_dashboard_stats.reply_send_stats", return_value=dict(
                        source="ready", sent=3, pending=2, failed=1, total=6, unverified=2)),
                      patch.object(dashboard, "_refresh_totals")):
                    dashboard._refresh_reply_stats()
                app.processEvents()
                scroll.ensureWidgetVisible(confirm_card, 0, 8)
                app.processEvents()
                bounds = note.rect().translated(note.mapTo(viewport, QPoint()))
                if (confirm_card.value_label.text() != "75%"
                        or "3 / 4 条 · 不含待核验、待处理记录" not in note.text()
                        or note.height() < note.heightForWidth(note.width())
                        or not viewport.rect().contains(bounds)):
                    raise RuntimeError("Dashboard confirmation sample is incorrect or clipped")
                if not window.grab().save(str(output / "integrated-dashboard-confirmation-sample-minimum.png")):
                    raise RuntimeError("Dashboard confirmation sample preview could not be saved")
                window.resize(original_size)
                app.processEvents()
                QApplication.setActiveWindow(window)
                dashboard.shop_attention_button.click()
                if (window.stackedWidget.currentWidget() is not manager
                        or manager.status_filter.currentData() != "reception_attention"):
                    raise RuntimeError("dashboard attention shortcut did not open the filtered shop list")
                visible_shop_ids = [manager.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                                    for row in range(manager.table.rowCount())]
                if visible_shop_ids != [blocked_id] or manager.search_edit.text():
                    raise RuntimeError("attention list did not isolate the blocked shop")
                if "显示 1 家待核对店铺" not in manager.status_label.text():
                    raise RuntimeError("attention list did not label its filtered count")
                def assert_visible_shop_rows(expected_ids):
                    table = manager.table
                    actual_ids = {table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                                  for row in range(table.rowCount())}
                    if actual_ids != expected_ids or table.rowCount() != len(expected_ids):
                        raise RuntimeError("shop filter did not restore the expected rows")
                    active_widgets = {table.cellWidget(row, column)
                                      for row in range(table.rowCount())
                                      for column in range(table.columnCount())}
                    stale_widgets = [type(widget).__name__ for widget in table.viewport().findChildren(
                        QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                        if widget.isVisible() and widget not in active_widgets]
                    if stale_widgets:
                        raise RuntimeError(f"previous shop row controls are still visible: {stale_widgets}")

                assert_visible_shop_rows({blocked_id})
                # Exercise successive rebuilds before Qt processes deferred deletion.
                manager.search_edit.setText("no-matching-shop-preview")
                manager.refresh_button.click()
                assert_visible_shop_rows(set())
                manager.reset_button.click()
                assert_visible_shop_rows({session["session_id"] for session in sessions})
                manager.show_reception_attention()
                assert_visible_shop_rows({blocked_id})
                if "停止旧连接时无法核对原接待范围" not in manager.table.item(0, 3).text():
                    raise RuntimeError("attention list did not surface the receive diagnostic")
                app.processEvents()
                window.grab().save(str(output / "integrated-dashboard-reception-attention.png"))
                window._page_return_button.click()
                if window.stackedWidget.currentWidget() is not dashboard:
                    raise RuntimeError("reception attention did not return to the dashboard")
                if not dashboard.shop_attention_button.hasFocus():
                    raise RuntimeError("returning to the dashboard did not restore shortcut focus")
                mismatched_id = first["session_id"]
                preparing = dict(phase="PREPARING", reason="LOGIN_AND_SOURCE_CHECK", enabled=False, ready=False)
                with (patch.dict(store_states, {mismatched_id: preparing}),
                      patch.dict(native.account_states, {mismatched_id: "mismatch"}),
                      patch.dict(native.page_states, {mismatched_id: ("ready", "页面已加载")})):
                    dashboard._refresh_shops(sessions)
                    if dashboard.shop_attention_button.text() != "核对 2 家店铺":
                        raise RuntimeError("dashboard did not count the mismatched shop")
                    dashboard.shop_attention_button.click()
                    assert_visible_shop_rows({blocked_id, mismatched_id})
                    table = manager.table
                    mismatch_row = next(row for row in range(table.rowCount())
                                        if table.item(row, 0).data(Qt.ItemDataRole.UserRole) == mismatched_id)
                    if "当前账号与店铺绑定不一致" not in table.item(mismatch_row, 3).text():
                        raise RuntimeError("shop attention omitted the mismatched login reason")
                    if "接待状态就绪 0 店" not in manager.status_label.text():
                        raise RuntimeError("shop summary retained an invalid ready count")
                    app.processEvents()
                    window.grab().save(str(output / "integrated-shop-account-mismatch-preview.png"))
                    window._page_return_button.click()
                if window.stackedWidget.currentWidget() is not dashboard:
                    raise RuntimeError("account mismatch review did not return to the dashboard")
                minimum = window.minimumSize()
                window.setMinimumWidth(780)
                window.resize(780, 600)
                from ui.reply_quality_history import ConfirmedReplyScope
                scope = ConfirmedReplyScope(100, 200)
                for button, destination, load in (
                        (dashboard.confirmed_history_button, window.reply_quality_view, "show_dashboard_history"),
                        (dashboard.scoped_review_button, window.learning_workspace_view, "show_dashboard_reconciliation")):
                    with (patch.object(dashboard, "_dashboard_reply_scope", return_value=scope),
                          patch.object(destination, load, return_value=True) as read_history):
                        button.click()
                        if window.stackedWidget.currentWidget() is not destination:
                            raise RuntimeError(f"Dashboard shortcut did not open {load}")
                        read_history.assert_called_once_with(scope)
                        scroll = dashboard.dashboard_scroll
                        scroll.verticalScrollBar().setValue(0)
                        window._page_return_button.click()
                        app.processEvents()
                        viewport = scroll.viewport()
                        bounds = button.rect().translated(button.mapTo(viewport, QPoint()))
                        if (window.stackedWidget.currentWidget() is not dashboard or not button.hasFocus()
                                or not viewport.rect().contains(bounds)):
                            raise RuntimeError(f"Dashboard return left {load} clipped or unfocused")
                quality = window.reply_quality_view
                workspace = window.learning_workspace_view
                with (patch.object(dashboard, "_dashboard_reply_scope", return_value=scope),
                      patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=[])):
                    ready = QSignalSpy(quality._history_ready)
                    dashboard.confirmed_history_button.click()
                    if not ready and not ready.wait(5000):
                        raise RuntimeError("Platform answer preview could not load the example history")
                app.processEvents()
                quality.platform_answers_button.click()
                app.processEvents()
                if (window.stackedWidget.currentWidget() is not workspace
                        or window._page_return_button.text() != "返回回复质检"
                        or "质检筛选" not in workspace.review_history_scope_label.text()):
                    raise RuntimeError(f"Platform answer route state: workspace={window.stackedWidget.currentWidget() is workspace}, "
                                       f"return={window._page_return_button.text()!r}, "
                                       f"scope={workspace.review_history_scope_label.text()!r}, "
                                       f"quality status={quality.status_note.text()!r}")
                window.grab().save(str(output / "integrated-quality-platform-answers-return-minimum.png"))
                window._page_return_button.click()
                app.processEvents()
                if (window.stackedWidget.currentWidget() is not quality
                        or not quality.platform_answers_button.hasFocus()
                        or window._page_return_button.text() != "返回数据概览"):
                    raise RuntimeError("Platform answer return did not restore quality and its dashboard origin")
                window._page_return_button.click()
                app.processEvents()
                if window.stackedWidget.currentWidget() is not dashboard:
                    raise RuntimeError("Platform answer return did not restore the dashboard")
                window.titleBar.findChild(QPushButton, "shell-shortcut-settings").click()
                settings = window.settingInterface
                settings.open_settings_section("网络诊断")
                diagnostics = settings.network_diagnostics_card
                snapshot_rows = [
                    {"alias": session["display_name"], "platform": session["platform"],
                     "page_state": "error" if session["session_id"] == blocked_id else "ready",
                     "live_browser_identity": "unverified",
                     "reception_state": "FAILED" if session["session_id"] == blocked_id else "INITIALIZING",
                     "obligations": {"needs_human": 2 if session["session_id"] == blocked_id else 3},
                     "fleet": {"phase": "BLOCKED" if session["session_id"] == blocked_id else "PREPARING"}}
                    for session in sessions
                ]
                blocked_snapshot = next(row for row in snapshot_rows if row["reception_state"] == "FAILED")
                blocked_snapshot["source"] = {
                    "ready": False, "phase": "BLOCKED", "cleanup_confirmed": False,
                    "last_source_failure": {"action": "poll", "check": "native_source_poll_renderer_rejected",
                                            "diagnostics": ["INGRESS_NOT_STARTED"]},
                }
                receipt_recovery = {"state": "READ_UNVERIFIED", "last_result": "UNVERIFIED",
                                    "last_reason": "RECEIPT_OUTBOUND_ORDER_UNVERIFIED"}
                snapshot_rows.extend((
                    dict(alias="示例监听店铺", platform="pinduoduo", page_state="ready", route="chat_url",
                         reception_state="LISTENING", live_browser_identity="verified",
                         source={"ready": True}, fleet={"phase": "RUNNING", "reason": "BACKEND_READY"},
                         runtime={"realtime_buyer_callback_count": 0}),
                    dict(alias="示例待登录店铺", platform="douyin", page_state="ready", route="login",
                         reception_state="AWAITING_LOGIN", live_browser_identity="unverified",
                         fleet={"phase": "OFF", "reason": "LOGIN_REQUIRED"}),
                ))
                with patch("ui.onedesk_settings_cards._read_fleet_snapshot",
                           return_value=(snapshot_rows, datetime.now().astimezone(), receipt_recovery)):
                    diagnostics.refresh_reception_status()
                diagnostic_text = diagnostics._reception_status_label.text()
                if not all(label in diagnostic_text for label in (
                    "准备中 1 家", "接待受阻 1 家", "页面已加载 · 当前账号尚未核验",
                    "等待登录 1 家", "当前已核验监听的店铺，本轮尚无实时买家回调。",
                    "拼多多历史回执 · 历史回查尚未确认送达",
                    "2 家店铺共有 5 项回复任务需人工核对", "2 项回复任务需人工核对", "3 项回复任务需人工核对",
                    "无法核对出站消息在会话中的顺序",
                    "旧接收连接清理待核验", "轮询时当前页面的消息监听尚未启动",
                )):
                    raise RuntimeError("network diagnostics did not distinguish preparation from a blocker")
                status_label = diagnostics._reception_status_label
                QTest.qWait(60)
                settings._settings_scroll.ensureWidgetVisible(status_label, 0, 8)
                QTest.qWait(60)
                status_bounds = status_label.rect().translated(status_label.mapTo(diagnostics, status_label.rect().topLeft()))
                if not diagnostics.rect().contains(status_bounds):
                    window.grab().save(str(output / "integrated-network-status-overflow.png"))
                    raise RuntimeError(
                        f"network reception status overflows the diagnostics card: "
                        f"label={status_bounds.getRect()} card={diagnostics.rect().getRect()} "
                        f"minimum_height={status_label.minimumHeight()} "
                        f"wrapped_height={status_label.heightForWidth(status_label.width())}"
                    )
                window.grab().save(str(output / "integrated-network-receipt-recovery-compact.png"))
                partial_callback_rows = [
                    *snapshot_rows,
                    dict(snapshot_rows[-2], alias="示例计数缺失店铺", runtime={},
                         last_outcome="ERROR"),
                ]
                with patch("ui.onedesk_settings_cards._read_fleet_snapshot",
                           return_value=(partial_callback_rows, datetime.now().astimezone(), receipt_recovery)):
                    diagnostics.refresh_reception_status()
                text = status_label.text()
                if ("1 家已核验监听店铺暂无实时买家回调计数" not in text
                        or "最近一次接待处理异常" not in text
                        or "本轮尚无实时买家回调" in text or "等待登录 1 家" not in text):
                    raise RuntimeError("network diagnostics confused missing callback data with zero callbacks")
                QTest.qWait(60)
                settings._settings_scroll.ensureWidgetVisible(status_label, 0, 8)
                QTest.qWait(60)
                bounds = status_label.rect().translated(status_label.mapTo(diagnostics, QPoint()))
                if not diagnostics.rect().contains(bounds):
                    raise RuntimeError("partial callback coverage overflows the diagnostics card")
                window.grab().save(str(output / "integrated-network-partial-callbacks-compact.png"))
                diagnostics_viewport = settings._settings_scroll.viewport()
                reload_button = diagnostics.reception_status_button
                settings._settings_scroll.ensureWidgetVisible(reload_button, 0, 8)
                app.processEvents()
                if not diagnostics_viewport.rect().contains(
                        reload_button.rect().translated(reload_button.mapTo(diagnostics_viewport, QPoint()))):
                    raise RuntimeError("Reception diagnostic reload action cannot be reached")
                stale_listener = dict(snapshot_rows[0], alias="shop-3", page_state="ready",
                                      reception_state="LISTENING", source={"ready": True},
                                      fleet={"phase": "RUNNING", "reason": "BACKEND_READY"})
                with patch("ui.onedesk_settings_cards._read_fleet_snapshot",
                           return_value=([stale_listener], datetime.now().astimezone(), None)):
                    diagnostics.refresh_reception_status()
                diagnostic_text = status_label.text()
                if ("已核验监听 0/1 家" not in diagnostic_text
                        or "监听待核验 · 当前账号待核验" not in diagnostic_text):
                    raise RuntimeError("network diagnostics counted stale listener identity as verified")
                app.processEvents()
                settings._settings_scroll.ensureWidgetVisible(status_label, 0, 8)
                app.processEvents()
                if not window.grab().save(str(output / "integrated-network-stale-listener-780.png")):
                    raise RuntimeError("could not capture stale listener diagnostics")
                workspace = window.learning_workspace_view
                for platform, receipt_button, capture_name in (
                    ("pinduoduo", diagnostics.receipt_ledger_button,
                     "integrated-network-receipt-ledger-compact.png"),
                    ("douyin", diagnostics.douyin_receipt_ledger_button,
                     "integrated-network-douyin-receipt-ledger-compact.png"),
                ):
                    settings._settings_scroll.ensureWidgetVisible(receipt_button, 0, 8)
                    app.processEvents()
                    loaded_receipts = QSignalSpy(workspace._review_history_ready)
                    with patch("ui.learning_workspace.read_reconciliation_history", return_value=[]) as read_receipts:
                        receipt_button.click()
                        for _ in range(150):
                            if loaded_receipts:
                                break
                            QTest.qWait(20)
                        else:
                            raise RuntimeError(f"{platform} receipt ledger did not load")
                    read_receipts.assert_called_once()
                    scope = read_receipts.call_args.kwargs["scope"]
                    if (window.stackedWidget.currentWidget() is not workspace or scope.platform != platform
                            or scope.shop is not None or read_receipts.call_args.kwargs["kind"] != "unverified"):
                        raise RuntimeError("network receipt ledger used the wrong scope")
                    app.processEvents()
                    if "当前筛选暂无可核对" not in workspace.review_history_status.text():
                        raise RuntimeError("receipt ledger did not render its empty result")
                    window.grab().save(str(output / capture_name))
                    window._page_return_button.click()
                    origin_viewport = settings._settings_scroll.viewport()
                    receipt_bounds = receipt_button.rect().translated(receipt_button.mapTo(origin_viewport, QPoint()))
                    if (window.stackedWidget.currentWidget() is not settings or not receipt_button.hasFocus()
                            or not origin_viewport.rect().contains(receipt_bounds)):
                        raise RuntimeError("returning from receipt ledger did not restore the diagnostics button")
                original_flags = native._session_flags

                def login_filter_flags(session):
                    flags = original_flags(session)
                    needs_login = session["session_id"] == blocked_id
                    return dict(flags, login_required=needs_login, login_expired=needs_login,
                                verified=False if needs_login else flags["verified"])

                login_button = diagnostics.login_attention_button
                settings._settings_scroll.ensureWidgetVisible(login_button, 0, 8)
                app.processEvents()
                with patch.object(native, "_session_flags", side_effect=login_filter_flags):
                    login_button.click()
                    app.processEvents()
                    if (window.stackedWidget.currentWidget() is not manager
                            or manager.status_filter.currentData() != "login_required"):
                        raise RuntimeError("network diagnostics did not open the login-only shop filter")
                    assert_visible_shop_rows({blocked_id})
                    if "扫码登录" not in manager.table.item(0, 6).text():
                        raise RuntimeError("the login-only row lost its scan guidance")
                    window.grab().save(str(output / "integrated-network-login-required-compact.png"))
                    window._page_return_button.click()
                viewport = settings._settings_scroll.viewport()
                bounds = login_button.rect().translated(login_button.mapTo(viewport, QPoint()))
                if (window.stackedWidget.currentWidget() is not settings or not login_button.hasFocus()
                        or not viewport.rect().contains(bounds)):
                    raise RuntimeError("returning from login-only filter did not restore focus")
                if diagnostics.shop_attention_button.isHidden():
                    raise RuntimeError("network diagnostics did not expose the shop attention shortcut")
                QApplication.setActiveWindow(window)
                diagnostics.shop_attention_button.click()
                if (window.stackedWidget.currentWidget() is not manager
                        or manager.status_filter.currentData() != "reception_attention"):
                    raise RuntimeError("network diagnostics did not open shop attention")
                blocked_source.update(
                    receive_unverified_cause="RECEIVE_MARK_RECEIVED",
                    receive_unverified_detail={"action": "stop", "check": "renderer_panel_pending"},
                )
                manager.refresh_sessions()
                assert_visible_shop_rows({blocked_id})
                expected_detail = "停止旧连接时，平台待回复列表仍在读取"
                if expected_detail not in manager.table.item(0, 3).text():
                    raise RuntimeError("compact shop list did not preserve the panel-read diagnostic")
                name_cell = manager.table.cellWidget(0, 1)
                status_labels = name_cell.findChildren(QLabel)
                if not any(expected_detail in label.toolTip() and label.isVisible() for label in status_labels):
                    raise RuntimeError("compact shop list did not expose the full diagnostic")
                window.grab().save(str(output / "integrated-shop-attention-panel-pending-compact.png"))
                blocked_source.clear()
                blocked.update(phase="STOP_UNVERIFIED", reason="DELIVERY_UNVERIFIED", stop_unverified=True)
                manager.refresh_sessions()
                assert_visible_shop_rows({blocked_id})
                detail = "发送结果待核验，停止状态也待核验"
                status = manager.table.cellWidget(0, 1).findChild(QLabel, "compact-shop-status")
                if (status is None or not status.isVisible() or detail not in status.accessibleDescription()
                        or "避免重复发送" not in status.toolTip()):
                    raise RuntimeError("compact shop list did not expose the distinct delivery and stop warnings")
                app.processEvents()
                for toolbar, control in ((manager.filter_scroll, manager.search_edit),
                                         (manager.actions_scroll, manager.add_button)):
                    bounds = control.rect().translated(control.mapTo(toolbar.viewport(), control.rect().topLeft()))
                    if bounds.top() < 0 or bounds.bottom() >= toolbar.viewport().height():
                        raise RuntimeError(f"shop toolbar control is vertically clipped: {control.objectName()} "
                                           f"{bounds} in {toolbar.viewport().rect()}")
                window.grab().save(str(output / "integrated-shop-attention-delivery-compact.png"))
                diagnostic_scrollbar = settings._settings_scroll.verticalScrollBar()
                diagnostic_scrollbar.setValue(diagnostic_scrollbar.maximum())
                window._page_return_button.click()
                if (window.stackedWidget.currentWidget() is not settings
                        or settings._settings_stack.currentIndex() != settings._section_index("网络诊断")):
                    raise RuntimeError("shop attention did not return to network diagnostics")
                app.processEvents()
                if not diagnostics.shop_attention_button.hasFocus():
                    raise RuntimeError("returning to network diagnostics did not restore shortcut focus")
                viewport = settings._settings_scroll.viewport()
                shortcut = diagnostics.shop_attention_button
                shortcut_bounds = shortcut.rect().translated(shortcut.mapTo(viewport, QPoint()))
                if not viewport.rect().contains(shortcut_bounds):
                    raise RuntimeError("network diagnostics return left the focused shortcut clipped")
                for control in (diagnostics._probe_btn, diagnostics.reception_status_button,
                                diagnostics.shop_attention_button):
                    left = control.mapTo(viewport, control.rect().topLeft()).x()
                    if left < 0 or left + control.width() > viewport.width():
                        raise RuntimeError("network diagnostic controls overflowed the compact settings viewport")
                window.grab().save(str(output / "integrated-network-shop-attention-return.png"))
                followups = diagnostics.human_followups_button
                if not followups.isVisible():
                    raise RuntimeError("network diagnostics did not expose the human follow-up shortcut")
                with patch.object(native, "_refresh_human_intervention",
                                  side_effect=lambda: native._update_human_intervention([])):
                    followups.click()
                popup = getattr(native, "_human_popup", None)
                if window.stackedWidget.currentWidget() is not native or popup is None or not popup.isVisible():
                    raise RuntimeError("network diagnostics did not open the human follow-up queue")
                window.activateWindow()
                app.processEvents()
                window._page_return_button.click()
                app.processEvents()
                followup_bounds = followups.rect().translated(followups.mapTo(viewport, QPoint()))
                if popup._expanded:
                    raise RuntimeError("returning from diagnostics left the follow-up queue expanded")
                if (window.stackedWidget.currentWidget() is not settings or not followups.hasFocus()
                        or not viewport.rect().contains(followup_bounds)):
                    raise RuntimeError("human follow-up return did not restore the visible shortcut: "
                                       f"settings={window.stackedWidget.currentWidget() is settings}, "
                                       f"focus={followups.hasFocus()}, bounds={followup_bounds}, "
                                       f"viewport={viewport.rect()}")
                window.grab().save(str(output / "integrated-network-human-followup-return.png"))
                window.setMinimumSize(minimum)
                window.resize(960, 600)
                window.switchTo(dashboard)
            dashboard._refresh_shops(sessions)
            dashboard._refresh_power()
            with patch.object(knowledge, "get_session") as get_session:
                session = get_session.return_value.__enter__.return_value
                session.execute.return_value.one.return_value = (2, 6)
                dashboard._refresh_learned_products()
            for size, suffix in (((1480, 768), ""), ((880, 600), "-minimum"), ((960, 600), "-compact")):
                resize_preview_window(*size)
                app.processEvents()
                scroll = dashboard.dashboard_scroll.verticalScrollBar()
                scroll.setValue(scroll.minimum())
                app.processEvents()
                if suffix == "-minimum":
                    viewport = dashboard.dashboard_scroll.viewport()
                    for control in (dashboard.shop_filter, dashboard.phase_filter):
                        dashboard.dashboard_scroll.ensureWidgetVisible(control, 0, 8)
                        app.processEvents()
                        bounds = control.rect().translated(control.mapTo(viewport, QPoint()))
                        if not (control.isVisible() and viewport.rect().contains(bounds)):
                            raise RuntimeError("Dashboard filter clipped at the minimum window")
                window.grab().save(str(output / f"integrated-dashboard-preview{suffix}.png"))
            learned_card = dashboard.learned_products
            dashboard.dashboard_scroll.ensureWidgetVisible(learned_card, 0, 8)
            app.processEvents()
            viewport = dashboard.dashboard_scroll.viewport()
            subtitle = learned_card.sub_label
            bounds = subtitle.rect().translated(subtitle.mapTo(viewport, subtitle.rect().topLeft()))
            if (not subtitle.isVisible() or subtitle.text() != "全部日期 · 知识库共 6 件"
                    or not viewport.rect().contains(bounds)):
                raise RuntimeError("learned-product count scope is missing or clipped")
            window.grab().save(str(output / "integrated-dashboard-learned-products-compact.png"))
            with (patch.object(offline_quota, "logged_in", return_value=True),
                  patch.object(offline_quota, "snapshot", return_value={
                      "daily_limit": 300, "used_today": 12, "plan": "示例套餐", "shop_limit": 3,
                  })):
                dashboard._refresh_power()
                if dashboard.power_remaining.value_label.text() != "288":
                    raise RuntimeError("dashboard did not apply the quota snapshot")
                app.processEvents()
                window.grab().save(str(output / "integrated-dashboard-quota-preview-compact.png"))
            dashboard._refresh_power()
            if (dashboard.power_remaining.value_label.text() != "—"
                    or dashboard.power_remaining.sub_label.text() != "本地模式"):
                raise RuntimeError("dashboard retained quota after leaving the example account")
            def sample_dashboard_stats(_root, start, _end):
                count = 7 if dashboard.trend_range == "week" else 3
                first = datetime.fromtimestamp(start).date()
                return {"by_day": {first.isoformat(): count},
                        "by_hour": [count] + [0] * 23, "by_shop": [], "received": count}

            ranges = dict(dashboard.trend_range_buttons)
            with patch("ui.reception_dashboard._day_stats", side_effect=sample_dashboard_stats):
                dashboard._refresh_chart_rank()
                if dashboard.trend_chart._points != [("00:00", 3)]:
                    raise RuntimeError("daily dashboard trend did not apply sample data")
                ranges["week"].click()
                values = [value for _, value in dashboard.trend_chart._points]
                if not ranges["week"].isChecked() or len(values) != 7 or sum(values) != 7:
                    raise RuntimeError("dashboard did not switch to seven daily trend points")
                scroll = dashboard.dashboard_scroll.verticalScrollBar()
                previous_scroll = scroll.value()
                dashboard.dashboard_scroll.ensureWidgetVisible(dashboard.trend_chart, 0, 12)
                app.processEvents()
                chart = dashboard.trend_chart
                chart.setFocus(Qt.FocusReason.TabFocusReason)
                QTest.keyClick(chart, Qt.Key.Key_End)
                last_label = chart._points[-1][0]
                if f"{last_label} 买家消息 0 条" not in chart.accessibleDescription():
                    raise RuntimeError("last zero-message day is unavailable by keyboard")
                window.grab().save(str(output / "integrated-dashboard-week-preview-compact.png"))
                QTest.keyClick(chart, Qt.Key.Key_Home)
                if "买家消息 7 条" not in chart.accessibleDescription():
                    raise RuntimeError("first day of the chart is unavailable by keyboard")
                scroll.setValue(previous_scroll)
                ranges["today"].click()
            with patch("ui.reception_dashboard._day_stats", side_effect=OSError("preview ledger unavailable")):
                dashboard._refresh_chart_rank()
                chart = dashboard.trend_chart
                if chart._points or "收发统计读取失败" not in chart.accessibleDescription():
                    raise RuntimeError("dashboard chart presents a read failure as empty data")
                dashboard.dashboard_scroll.ensureWidgetVisible(chart, 0, 12)
                app.processEvents()
                panel = dashboard.trend_panel
                if not panel.contentsRect().contains(chart.geometry()):
                    raise RuntimeError(f"Dashboard trend chart is clipped: {chart.geometry()} in {panel.rect()}")
                window.grab().save(str(output / "integrated-dashboard-history-error-compact.png"))
            with patch("ui.reception_dashboard._day_stats", side_effect=sample_dashboard_stats):
                dashboard._refresh_chart_rank()
                if dashboard.trend_chart._points != [("00:00", 3)]:
                    raise RuntimeError("dashboard chart did not recover after a successful read")
            stage("capture_reply_quality")
            choose_ai_page(window.reply_quality_view)
            quality = window.reply_quality_view
            quality._reset_filters()
            for size, suffix in (((1480, 768), ""), ((960, 600), "-compact"), ((880, 600), "-minimum")):
                resize_preview_window(*size)
                app.processEvents()
                for control in (quality.platform_filter, quality.shop_filter, quality.status_filter,
                                quality.table, quality.prev_button, quality.next_button):
                    if not (control.isVisible() and window.rect().contains(
                            control.mapTo(window, control.rect().bottomRight()))):
                        raise RuntimeError(f"Reply quality control clipped at {size}: {control!r}")
                if suffix == "-minimum":
                    cell = quality.table.cellWidget(0, 5)
                    viewport = quality.table.viewport()
                    for action in cell.findChildren(QPushButton):
                        bounds = action.rect().translated(action.mapTo(viewport, QPoint()))
                        if not viewport.rect().contains(bounds):
                            raise RuntimeError(f"Reply quality action clipped at {size}: {action.text()}, "
                                               f"bounds={bounds}, viewport={viewport.rect()}, cell={cell.geometry()}")
                window.grab().save(str(output / f"integrated-reply-quality-preview{suffix}.png"))
            quality.table.selectRow(0)
            original_item = quality.table.item(0, 0)
            with patch("ui.reply_quality_ui._read_review_records", side_effect=OSError("preview unavailable")):
                quality.reload()
            app.processEvents()
            if (quality.table.isEnabled() or quality.table.item(0, 0) is not original_item
                    or not quality.table.selectedItems() or "上次读取" not in quality.page_label.text()):
                raise RuntimeError("Reply quality retained data was not identified or selection was lost")
            for control in (quality.status_note, quality.retry_button, quality.page_label):
                bounds = control.rect().translated(control.mapTo(window, QPoint()))
                if not control.isVisible() or not window.rect().contains(bounds):
                    raise RuntimeError(f"Reply quality recovery control clipped: {control!r}")
            if not window.grab().save(str(output / "integrated-reply-quality-recovery-minimum.png")):
                raise RuntimeError("Reply quality recovery preview could not be saved")
            quality.retry_button.click()
            app.processEvents()
            if not quality.table.isEnabled() or "上次读取" in quality.page_label.text():
                raise RuntimeError("Reply quality did not clear the stale marker after retry")
            window.resize(960, 600)
            app.processEvents()
            quality_table = window.reply_quality_view.table
            reply_note = QTextDocument()
            reply_note.setHtml(quality_table.item(0, 4).toolTip())
            edit = next(button for button in quality_table.cellWidget(0, 5).findChildren(QPushButton)
                        if button.text() == "修改")
            for identity in ("demo-official-shop", "demo-buyer"):
                if identity not in reply_note.toPlainText() or identity not in edit.accessibleDescription():
                    raise RuntimeError("reply review does not identify the selected shop and buyer")
            action_cell = quality_table.cellWidget(0, 5)
            done = next(button for button in action_cell.findChildren(QPushButton)
                        if button.text() == "标记已处理")
            quality_table.scrollToItem(quality_table.item(0, 4))
            quality_table.horizontalScrollBar().setValue(quality_table.horizontalScrollBar().maximum())
            QApplication.setActiveWindow(window)
            edit.setFocus(Qt.FocusReason.TabFocusReason)
            if not edit.hasFocus():
                raise RuntimeError("Edit action could not receive keyboard focus")
            QTest.keyClick(edit, Qt.Key.Key_Tab)
            if not done.hasFocus():
                raise RuntimeError("Tab did not move from edit to mark as handled")
            app.processEvents()
            window.grab().save(str(output / "integrated-reply-quality-keyboard.png"))
            from hashlib import sha256
            from ui.reply_quality_history import ConfirmedFollowup

            reply = "我帮您核对商品资料。"
            followup = ConfirmedFollowup(
                case_key="a" * 64, platform="douyin", shop_id="demo-official-shop",
                operator_id="demo-operator", buyer_id="demo-buyer", conversation_id="demo-conversation",
                source_id="demo-source", outgoing_id="demo-outbound",
                reply_digest=sha256(reply.encode("utf-8")).hexdigest(), reason="generation_unavailable",
                handled=False,
            )
            receipt_row = dict(key=followup.case_key, platform=followup.platform, shop_id=followup.shop_id,
                               customer_uid=followup.buyer_id, source_text="这款衣服是什么面料？",
                               reply_text=reply, sent_at=120, send_status="SENT", followup=followup)
            with patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=[receipt_row]):
                ready = QSignalSpy(quality._history_ready)
                quality.status_filter.setCurrentText("已确认发送")
                if not ready and not ready.wait(5000):
                    raise RuntimeError("Confirmed reply preview did not finish loading")
                resize_preview_window(880, 600)
                app.processEvents()
                body = quality_table.item(0, 4)
                action = quality_table.cellWidget(0, 5)
                if (body is None or not body.text().startswith("兜底回复：")
                        or action is None or action.text() != "待跟进"):
                    raise RuntimeError("Confirmed fallback reply did not expose its follow-up action")
                viewport = quality_table.viewport()
                if not viewport.rect().contains(action.rect().translated(action.mapTo(viewport, QPoint()))):
                    raise RuntimeError("Confirmed fallback follow-up is clipped at the minimum window")
                if (quality.buyer_edit.geometry().bottom() >= quality.search_edit.geometry().top()
                        or quality.search_edit.geometry().bottom() >= quality.reset_button.geometry().top()):
                    raise RuntimeError("Confirmed reply filter rows overlap at the minimum window")
                if not all(window.rect().contains(control.mapTo(window, control.rect().bottomRight()))
                           for control in (quality.prev_button, quality.page_label, quality.next_button)):
                    raise RuntimeError("Confirmed reply pagination is clipped at the minimum window")
                window.grab().save(str(output / "integrated-reply-quality-fallback-minimum.png"))
            quality.status_filter.setCurrentText("待复核")
            stage("capture_general_settings")
            window.titleBar.findChild(QPushButton, "shell-shortcut-settings").click()
            if window.stackedWidget.currentWidget() is not window.settingInterface:
                raise RuntimeError("general settings shortcut did not open settings")
            for section, filename in (
                ("用户信息设置", "user-profile"), ("通用设置", "general-preferences"),
                ("消息提醒", "general-settings"), ("网络诊断", "network-diagnostics"),
                ("AI设置", "general-ai-settings"), ("全局兜底设置", "global-fallback"),
                ("AI算力购买", "settings-plans"), ("我的订单", "settings-orders"),
                ("更多功能", "settings-more"),
            ):
                compact_controls = ()
                button = next(button for button in window._settings_shell_buttons if button.text() == section)
                button.click()
                settings = window.settingInterface
                page_index = settings._settings_stack.currentIndex()
                if settings._settings_sections[page_index][0] != section or not button.isChecked():
                    raise RuntimeError(f"settings navigation did not activate {section}")
                for size, suffix in (((1480, 768), ""), ((960, 600), "-compact")):
                    resize_preview_window(*size)
                    app.processEvents()
                    window.grab().save(str(output / f"integrated-{filename}-preview{suffix}.png"))
                resize_preview_window(880, 600)
                measured_minimum_sizes[filename] = (window.width(), window.height())
                if section == "网络诊断":
                    card = settings.network_diagnostics_card
                    label = card._reception_status_label
                    footer_gap = card.height() - label.geometry().bottom() - 1
                    if footer_gap > card.layout().contentsMargins().bottom() + 12:
                        raise RuntimeError(f"Reception diagnostics leaves {footer_gap}px below its last status line")
                if not window.grab().save(str(output / f"integrated-{filename}-preview-minimum.png")):
                    raise RuntimeError(f"Could not save the minimum-window preview: {section}")
                resize_preview_window(960, 600)
                if section == "用户信息设置":
                    password = settings.password_change_card
                    profile = settings.user_profile_card
                    if (password.submit_button.isEnabled() or password.new_edit.isEnabled()
                            or password.membership_button.isHidden() or not profile.nickname_edit.isEnabled()):
                        raise RuntimeError("local mode did not distinguish profile editing from account credentials")
                    settings._settings_scroll.ensureWidgetVisible(password.membership_button, 0, 8)
                    app.processEvents()
                    window.grab().save(str(output / "integrated-user-profile-local-password.png"))
                    minimum = window.minimumSize()
                    window.setMinimumWidth(780)
                    window.resize(780, 600)
                    app.processEvents()
                    settings._settings_scroll.ensureWidgetVisible(password.membership_button, 0, 8)
                    app.processEvents()
                    viewport = settings._settings_scroll.viewport()
                    for control in (password.account_edit, password.old_edit, password.new_edit,
                                    password.confirm_edit, password.membership_button):
                        left = control.mapTo(viewport, control.rect().topLeft()).x()
                        if left < 0 or left + control.width() > viewport.width():
                            raise RuntimeError("password control overflowed the compact settings viewport")
                    window.grab().save(str(output / "integrated-user-profile-local-password-780.png"))
                    window.setMinimumSize(minimum)
                    window.resize(960, 600)
                    app.processEvents()
                    offline_quota.logged_in.return_value = True
                    offline_quota.phone.return_value = "示例账号"
                    password.hide()
                    password.show()
                    if (password.account_edit.text() != "示例账号" or not password.new_edit.isEnabled()
                            or not password.membership_button.isHidden()):
                        raise RuntimeError("verified account did not restore the password form")
                    offline_quota.logged_in.return_value = False
                    password.hide()
                    password.show()
                    offline_quota.change_password.assert_not_called()
                if section == "消息提醒":
                    notice = settings.cross_shop_notice_card
                    compact_controls = (notice.sound_switch, notice.preview_btn, notice.save_btn)
                    saved = notice.saved_status.text()
                    prior_sound = notice.sound_switch.isChecked()
                    notice.sound_switch.setChecked(not prior_sound)
                    settings._settings_scroll.ensureWidgetVisible(notice.save_btn, 4, 8)
                    app.processEvents()
                    if notice.saved_status.text() != saved or "保存后生效" not in notice._notice_effect.text():
                        raise RuntimeError("Editing the sound setting changed the saved status")
                    window.grab().save(str(output / "integrated-message-notice-draft-compact.png"))
                    notice.sound_switch.setChecked(prior_sound)
                if section == "通用设置":
                    hours = settings.business_hours_card
                    overnight = {"business_hours": {"start": "22:00", "end": "06:00", "enforce": True}}
                    hours.setConfig(overnight)
                    hours.set_saved_status(overnight)
                    hours.end_time_picker.setTime(QTime(7, 0))
                    if ("次日 06:00" not in hours.saved_summary.text()
                            or hours.getConfig()["business_hours"]["end"] != "07:00"):
                        raise RuntimeError("editing business hours changed the saved overnight range")
                    settings._settings_scroll.ensureWidgetVisible(hours.saved_summary, 0, 8)
                    app.processEvents()
                    window.grab().save(str(output / "integrated-business-hours-overnight-compact.png"))
                    incomplete = {"business_hours": {"start": "22:00", "enforce": True}}
                    hours.setConfig(incomplete)
                    hours.set_saved_status(incomplete, clear_adoption=True)
                    if hours.adopt_missing_times.isHidden() or hours.adopt_missing_times.isChecked():
                        raise RuntimeError("missing business hours did not require explicit adoption")
                    hours.adopt_missing_times.click()
                    if (hours.adopt_times_note.isHidden() or "不限制自动回复" not in hours.saved_status_note.text()
                            or not hours.saved_summary.isHidden()):
                        raise RuntimeError("draft adoption was presented as an applied business-hours limit")
                    settings._settings_scroll.ensureWidgetVisible(hours.adopt_times_note, 0, 8)
                    app.processEvents()
                    window.grab().save(str(output / "integrated-business-hours-missing-compact.png"))
                    shipping = settings.shipping_policy_card
                    compact_controls = (hours.start_time_picker, hours.end_time_picker, hours.save_btn,
                                        shipping.dispatch_hours_edit, shipping.save_btn)
                    saved_shipping = {"shipping_policy": dict(origin="杭州", dispatch_hours=36,
                                                            presale_rule="以商品页标注为准", carrier="示例快递")}
                    shipping.setConfig(saved_shipping)
                    shipping.set_saved_status(saved_shipping)
                    shipping.origin_edit.setText("上海")
                    status = shipping.saved_status.text()
                    if "上海" in status or not all(value in status for value in ("杭州", "36", "商品页", "示例快递")):
                        raise RuntimeError("shipping policy did not preserve the active defaults while editing")
                    settings._settings_scroll.ensureWidgetVisible(shipping.save_btn, 0, 8)
                    app.processEvents()
                    window.grab().save(str(output / "integrated-shipping-policy-draft-compact.png"))
                if section == "AI设置":
                    timing = settings.reply_time_card
                    coop = settings.human_coop_card
                    saved_pacing = {"reply_time": {"normal": 3, "first": 2},
                                    "human_coop": {"enabled": False, "wait": 30}}
                    timing.setConfig(saved_pacing)
                    coop.setConfig(saved_pacing)
                    coop.set_saved_status(saved_pacing)
                    timing.first_edit.setText("4")
                    timing.normal_edit.setText("1")
                    coop.enable_switch.setChecked(True)
                    coop.wait_edit.setText("45")
                    if ("首问至少等待 2 秒，追问至少等待 3 秒" not in coop.saved_status.text()
                            or "首问至少等待 49 秒，追问至少等待 46 秒" not in coop.draft_status.text()
                            or coop.draft_status.isHidden()):
                        raise RuntimeError("Global pacing preview did not distinguish saved delays from the draft")
                    settings._settings_scroll.ensureWidgetVisible(coop.save_btn, 0, 8)
                    app.processEvents()
                    window.grab().save(str(output / "integrated-global-pacing-draft-compact.png"))
                    timing.setConfig(saved_pacing)
                    coop.setConfig(saved_pacing)
                    if not coop.draft_status.isHidden():
                        raise RuntimeError("Global pacing preview remained visible after restoring saved delays")
                    keywords = settings.keyword_handoff_card
                    original_keywords = keywords.getConfig()
                    original_input = keywords.add_edit.text()
                    fixture = [f"示例词 {i}" for i in range(1, 202)]
                    keywords.setConfig({"keyword_handoff": {"keywords": fixture}})
                    keywords.add_edit.setText(fixture[0])
                    QTest.keyClick(keywords.add_edit, Qt.Key.Key_Return)
                    if (keywords.add_edit.text()
                            or "已在列表中" not in keywords.keyword_input_feedback.text()
                            or "前 200 个" not in keywords.draft_limit_note.text()
                            or keywords.getConfig()["keyword_handoff"]["keywords"] != fixture):
                        raise RuntimeError("Keyword feedback did not preserve the ordered draft and explain its limit")
                    app.processEvents()
                    settings._settings_scroll.ensureWidgetVisible(keywords.save_btn, 0, 8)
                    app.processEvents()
                    viewport = settings._settings_scroll.viewport()
                    for control in (keywords.keyword_input_feedback, keywords.draft_limit_note, keywords.save_btn):
                        bounds = control.rect().translated(control.mapTo(viewport, QPoint()))
                        if not control.isVisible() or not viewport.rect().contains(bounds):
                            raise RuntimeError(f"Keyword control clipped: {control.text()}, "
                                               f"bounds={bounds}, viewport={viewport.rect()}")
                    window.grab().save(str(output / "integrated-keyword-draft-limit-compact.png"))
                    keywords.setConfig(original_keywords)
                    keywords.add_edit.setText(original_input)
                    notify = settings.handoff_notify_card
                    original_notify = notify.getConfig()
                    notify.set_saved_status({"handoff_notify": {"voice_enabled": False, "order_note_enabled": False}})
                    notify.voice_switch.setChecked(True)
                    notify.note_switch.setChecked(True)
                    if (notify.voice_draft_status.isHidden() or notify.note_draft_status.isHidden()
                            or "关闭" not in notify.saved_status.text()
                            or "手动生成" not in notify.note_saved_status.text()):
                        raise RuntimeError("Notification drafts obscured the saved settings")
                    notify.set_saved_status({"handoff_notify": {"voice_enabled": True, "order_note_enabled": False}})
                    if notify.voice_draft_status.isVisible() or not notify.note_draft_status.isVisible():
                        raise RuntimeError("Refreshing the saved reminder also cleared the order-note draft")
                    app.processEvents()
                    settings._settings_scroll.ensureWidgetVisible(notify.note_save_btn, 0, 8)
                    app.processEvents()
                    for control in (notify.note_saved_status, notify.note_draft_status, notify.note_save_btn):
                        bounds = control.rect().translated(control.mapTo(viewport, QPoint()))
                        if not control.isVisible() or not viewport.rect().contains(bounds):
                            raise RuntimeError(f"Order-note status or save control clipped: {control.text()}")
                    window.grab().save(str(output / "integrated-handoff-notify-draft-compact.png"))
                    notify.setConfig(original_notify)
                    notify.set_saved_status(original_notify)
                    compact_controls = (settings.auto_reply_mark_card.save_btn,
                                        coop.wait_edit, coop.save_btn,
                                        keywords.add_edit, keywords.save_btn,
                                        notify.save_btn, notify.note_save_btn)
                if section == "全局兜底设置":
                    fallback = settings.global_fallback_card
                    compact_controls = (fallback.delay_edit, fallback.content_edit, fallback.start_edit,
                                        fallback.end_edit, fallback.ai_switch.indicator, fallback.save_button)
                    fallback.set_saved_status({"global_fallback": {"enabled": True, "delay": 45, "content": ""}})
                    if "填写并保存固定回复后可用" not in fallback.saved_status.text():
                        raise RuntimeError("enabled fallback with empty saved text appeared usable")
                    saved_fallback = {"global_fallback": {"enabled": True, "delay": 45, "content": "演示兜底回复"}}
                    fallback.setConfig(saved_fallback)
                    fallback.set_saved_status(saved_fallback)
                    fallback.delay_edit.setText("3")
                    fallback.content_edit.setPlainText("示" * 501)
                    if ("45 秒" not in fallback.saved_status.text() or "5 秒" not in fallback.delay_hint.text()
                            or "前 500 个字符" not in fallback.content_count.text()):
                        raise RuntimeError("fallback draft limits and saved wait were not shown independently")
                    settings._settings_scroll.ensureWidgetVisible(fallback.content_count, 0, 8)
                    # Capture the settled switch, after its checked slide animation.
                    slide = fallback.enable_switch.indicator.slideAni
                    slide.setCurrentTime(slide.duration())
                    app.processEvents()
                    window.grab().save(str(output / "integrated-global-fallback-draft-compact.png"))
                if compact_controls:
                    minimum = window.minimumSize()
                    window.setMinimumWidth(780)
                    window.resize(780, 600)
                    app.processEvents()
                    viewport = settings._settings_scroll.viewport()
                    for control in compact_controls:
                        left = control.mapTo(viewport, control.rect().topLeft()).x()
                        if left < 0 or left + control.width() > viewport.width():
                            raise RuntimeError(f"{section} control overflowed: {control.accessibleName() or type(control).__name__}")
                    if section == "全局兜底设置":
                        for control in (fallback.content_count, fallback.save_button):
                            settings._settings_scroll.ensureWidgetVisible(control, 0, 6)
                            app.processEvents()
                            top = control.mapTo(viewport, control.rect().topLeft()).y()
                            if top < 0 or top + control.height() > viewport.height():
                                raise RuntimeError("Global fallback status or save button cannot be scrolled into view")
                        with patch.object(settings, "_settings_load_ok", False, create=True):
                            fallback.save_button.click()
                        feedback = fallback.save_feedback
                        if "「取消」" not in feedback.text() or fallback.content_edit.toPlainText() != "示" * 501:
                            raise RuntimeError("Global fallback recovery did not preserve or explain the draft")
                        app.processEvents()
                        feedback_bounds = feedback.rect().translated(feedback.mapTo(viewport, feedback.rect().topLeft()))
                        cancel = settings.reset_btn
                        cancel_bounds = cancel.rect().translated(cancel.mapTo(window, cancel.rect().topLeft()))
                        if (not viewport.rect().contains(feedback_bounds) or not cancel.isVisible()
                                or not window.rect().contains(cancel_bounds)):
                            raise RuntimeError(f"Global fallback recovery clipped: feedback={feedback_bounds}, viewport={viewport.rect()}, cancel={cancel_bounds}, visible={cancel.isVisible()}, window={window.rect()}")
                        if not window.grab().save(str(output / "integrated-global-fallback-recovery-compact.png")):
                            raise RuntimeError("Global fallback recovery preview could not be written")
                        fallback.set_save_feedback("")
                        fallback.set_saved_status(saved_fallback)
                    window.setMinimumSize(minimum)
                    window.resize(960, 600)
                    app.processEvents()
            stage("capture_cache_management")
            cache = window.settingInterface.cache_manage_card
            cache_fixture = Mock()
            cache_fixture.database_usage.return_value = (4096, False)
            cache_fixture.targets.return_value = [dict(
                id=index, binding="preview", name=name, platform=platform, status="可清理",
                enabled=True, usage_bytes=4096, storage_bytes=8192, usage_pending=False,
                usage_unavailable=False, storage_unavailable=False,
            ) for index, (name, platform) in enumerate((("示例服饰店", "抖音"), ("示例服饰店", "抖音")), 1)]
            cache.bind_maintenance(cache_fixture)
            window.settingInterface.open_settings_section("网络诊断")
            app.processEvents()
            cache._store_checks[(1, "preview")].setChecked(True)
            window.settingInterface._settings_scroll.ensureWidgetVisible(cache._clear_btn, 4, 8)
            app.processEvents()
            window.grab().save(str(output / "integrated-cache-management-preview-compact.png"))
            cache_fixture.request.assert_not_called()
            resize_preview_window(880, 600)
            app.processEvents()
            window.settingInterface._settings_scroll.ensureWidgetVisible(cache._clear_btn, 4, 8)
            app.processEvents()
            for index in (1, 2):
                check = cache._store_checks[(index, "preview")]
                if f"本机编号 {index}" not in check.text():
                    raise RuntimeError("Same-name cache targets do not show their different local IDs")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as confirm:
                cache._clear_btn.click()
                confirm.assert_called_once()
                prompt = confirm.call_args.args[2]
                if "本机编号 1" not in prompt or "本机编号 2" in prompt:
                    raise RuntimeError("Cache confirmation did not identify only the selected shop")
            cache_fixture.request.assert_not_called()
            if not cache._store_checks[(1, "preview")].isChecked():
                raise RuntimeError("Cancelling cache management lost the selected store")
            window.grab().save(str(output / "integrated-cache-management-preview-minimum.png"))
            cache_fixture.request.return_value = (1, 0)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Ok):
                cache._clear_btn.click()
            cache_fixture.request.assert_called_once_with(((1, "preview"),))
            if "已登记 1 家的清理请求" not in cache._summary.text():
                raise RuntimeError("cache request did not show its registration result")
            app.processEvents()
            viewport = window.settingInterface._settings_scroll.viewport()
            summary_top = cache._summary.mapTo(viewport, cache._summary.rect().topLeft()).y()
            if summary_top < 0 or summary_top + cache._summary.height() > viewport.height():
                raise RuntimeError("cache request result requires scrolling after confirmation")
            window.settingInterface._settings_scroll.ensureWidgetVisible(cache._clear_btn, 4, 8)
            app.processEvents()
            window.grab().save(str(output / "integrated-cache-request-preview-compact.png"))
            stage("capture_model_settings")
            settings = window.settingInterface
            choose_manual_link("接待问题排查", "打开主模型配置")
            more = next(button for button in window._settings_shell_buttons if button.text() == "更多功能")
            if window.stackedWidget.currentWidget() is not settings or not more.isChecked():
                raise RuntimeError("manual link did not open model settings")
            minimum = window.minimumSize()
            window.setMinimumWidth(780)
            window.resize(780, 600)
            app.processEvents()
            model_controls = (settings.llm_config_card.model_name_edit, settings.llm_config_card.save_btn,
                              settings.llm_config_card.saved_test_btn, settings.llm_fallback_config_card.fallback_model_name_edit,
                              settings.llm_fallback_config_card.save_btn, settings.llm_fallback_config_card.saved_test_btn)
            viewport = settings._settings_scroll.viewport()
            for control in model_controls:
                left = control.mapTo(viewport, control.rect().topLeft()).x()
                if left < 0 or left + control.width() > viewport.width():
                    raise RuntimeError("model settings control overflowed the compact settings viewport")
            window.setMinimumSize(minimum)
            window.resize(960, 600)
            app.processEvents()
            # The page enters with a vertical animation. Capture the footer
            # after the page reaches its final position inside the stack.
            for _ in range(50):
                if settings.y() == 0:
                    break
                QTest.qWait(20)
            footer = settings._settings_footer
            footer_bounds = footer.rect().translated(footer.mapTo(window, footer.rect().topLeft()))
            if settings.y() != 0 or not footer.isVisible() or not window.rect().contains(footer_bounds):
                raise RuntimeError("model settings footer is clipped after navigation")
            settings.llm_config_card.setConfig({"model_name": "示例主模型", "api_base": "https://example.invalid/v1"})
            for card, filename in (
                (settings.llm_config_card, "main-model"),
                (settings.llm_fallback_config_card, "fallback-model"),
                (settings.prompt_config_card, "prompt-settings"),
            ):
                scroll = settings._settings_scroll
                scroll.ensureWidgetVisible(card, 0, 4)
                app.processEvents()
                if not card.isVisible() or not scroll.viewport().rect().intersects(
                        card.rect().translated(card.mapTo(scroll.viewport(), card.rect().topLeft()))):
                    raise RuntimeError(f"model settings card is unreachable: {filename}")
                window.grab().save(str(output / f"integrated-{filename}-preview-compact.png"))
                if card in (settings.llm_config_card, settings.llm_fallback_config_card):
                    card.saved_test_btn.click()
                    active_section = settings._settings_sections[settings._settings_stack.currentIndex()][0]
                    if active_section != "网络诊断":
                        raise RuntimeError(f"saved model test is unreachable: {filename}")
                    if card is settings.llm_config_card:
                        from ui.model_diagnostics import _STATUS_MESSAGES
                        probe = settings.saved_model_diagnostics_card.primary_check
                        request = dict(api_base="https://example.invalid/v1", api_key="preview-only",
                                       model_name="demo-primary-model", timeout_seconds=5)
                        with (patch("ui.setting_ui._saved_model_request", return_value=request),
                              patch("ui.model_diagnostics.check_model_generation", side_effect=[
                                  f"HTTP 402 · {_STATUS_MESSAGES[402]}", "已生成样例（8 毫秒）。",
                              ]) as generate):
                            probe.refresh_status()
                            for expected in ("HTTP 402", "已生成样例"):
                                completed = QSignalSpy(probe._session._finished)
                                probe.test_button.click()
                                if not completed and not completed.wait(4000):
                                    raise RuntimeError("saved primary model preview test did not finish")
                                app.processEvents()
                                if expected not in probe.status_label.text() or not probe.test_button.isEnabled():
                                    raise RuntimeError("saved primary model test did not restore its retry action")
                                if expected == "HTTP 402":
                                    diagnostics_scroll = settings._settings_scroll
                                    diagnostics_scroll.ensureWidgetVisible(probe.status_label, 0, 8)
                                    app.processEvents()
                                    viewport = diagnostics_scroll.viewport()
                                    result_rect = probe.status_label.rect().translated(
                                        probe.status_label.mapTo(viewport, probe.status_label.rect().topLeft()))
                                    if not viewport.rect().contains(result_rect):
                                        raise RuntimeError("billing response was outside the visible diagnostics area")
                                    window.grab().save(str(output / "integrated-primary-model-billing-compact.png"))
                            if generate.call_count != 2 or any(call.kwargs != request for call in generate.call_args_list):
                                raise RuntimeError("billing retry did not reuse the saved primary model")
                    more.click()
            scene_prompt = settings.scene_prompt_config_card
            shortcut = scene_prompt.global_prompt_button
            scroll = settings._settings_scroll
            scroll.ensureWidgetVisible(shortcut, 0, 8)
            app.processEvents()
            viewport = scroll.viewport()
            shortcut_bounds = shortcut.rect().translated(shortcut.mapTo(viewport, QPoint()))
            if not shortcut.isVisible() or not viewport.rect().contains(shortcut_bounds):
                raise RuntimeError("global prompt shortcut is clipped")
            window.grab().save(str(output / "integrated-scene-prompt-scope-compact.png"))
            shortcut.click()
            app.processEvents()
            if not settings.prompt_config_card.instructions_edit.hasFocus():
                raise RuntimeError("global prompt shortcut did not focus the editor")
            stage("capture_learning_workspace")
            window.titleBar.findChild(QPushButton, "shell-shortcut-ai_management").click()
            choose_ai_page(window.learning_workspace_view)
            QTimer.singleShot(400, capture_learning_workspace)

        def capture_learning_workspace():
            workspace = window.learning_workspace_view
            with patch("ui.learning_workspace.harvest_pairs", return_value=[]):
                workspace.learn_refresh_btn.click()
            if not workspace._candidate_read_valid or workspace.learn_mark_btn.isEnabled():
                raise RuntimeError("empty learning candidates were not displayed safely")
            window.grab().save(str(output / "integrated-learning-workspace-preview-compact.png"))
            previous_size = window.size()
            resize_preview_window(880, 600)
            with patch("ui.learning_workspace.handoff_notify", return_value={"order_note_enabled": False}):
                workspace.open_remark_suggestions()
                workspace.remark_input.setPlainText("买家: 请问什么时候发货")
                workspace.remark_order_input.setPlainText("business_status=待发货")
                workspace.remark_generate_btn.click()
                suggestion = workspace.remark_output.toPlainText().strip()
                if "催发货" not in suggestion or "手动生成" not in workspace.remark_mode_status.text():
                    raise RuntimeError("Order remarks did not show the manual drafting mode and result")
                clipboard = Mock()
                clipboard.text.return_value = suggestion
                with patch.object(QApplication, "clipboard", return_value=clipboard):
                    workspace.remark_copy_btn.click()
                    clipboard.setText.assert_called_once_with(suggestion)
                app.processEvents()
                if "建议已复制" not in workspace.remark_status.text():
                    raise RuntimeError("Copying the synthetic remark did not confirm the clipboard result")
                tab = workspace._remark_tab
                viewport = tab.viewport()
                for control in (workspace.remark_input, workspace.remark_generate_btn,
                                workspace.remark_copy_btn, workspace.remark_status):
                    tab.ensureWidgetVisible(control, 0, 8)
                    app.processEvents()
                    bounds = control.rect().translated(control.mapTo(viewport, QPoint()))
                    if not viewport.rect().contains(bounds):
                        raise RuntimeError(f"Order remark control cannot be reached by scrolling: {bounds}")
                window.grab().save(str(output / "integrated-order-remark-copy-minimum.png"))
                workspace.remark_input.clear()
                workspace.remark_order_input.clear()
                workspace.remark_output.clear()
            sale_index = next(index for index in range(workspace.tabs.count())
                              if workspace.tabs.tabText(index) == "售后动作")
            workspace.tabs.setCurrentIndex(sale_index)
            workspace.refund_amount_input.setText("3.501")
            app.processEvents()
            sale_tab = workspace.tabs.currentWidget()
            sale_viewport = sale_tab.viewport()
            if sale_tab.horizontalScrollBar().maximum():
                raise RuntimeError("Aftersale controls require horizontal scrolling at minimum size")
            for control in (workspace.refund_amount_hint, workspace.refund_order_input,
                            workspace.refund_decide_btn, workspace.refund_execute_btn, workspace.refund_records_btn):
                sale_tab.ensureWidgetVisible(control, 0, 8)
                app.processEvents()
                bounds = control.rect().translated(control.mapTo(sale_viewport, QPoint()))
                if not control.isVisible() or not sale_viewport.rect().contains(bounds):
                    raise RuntimeError(f"Refund control cannot be reached at minimum size: {bounds}")
            window.grab().save(str(output / "integrated-refund-actions-minimum.png"))
            workspace.refund_amount_input.clear()
            from core.aftersale_actions import AddressTicketStore

            ticket_store = AddressTicketStore(Path(folder) / "preview-address-tickets.sqlite3")
            with patch.object(workspace, "_ticket_store", ticket_store):
                workspace.ticket_tracking_input.setText("DEMO-001")
                workspace.ticket_old_input.setText("示例旧地址")
                workspace.ticket_new_input.setText("示例新地址")
                workspace.ticket_add_btn.click()
                tickets = ticket_store.list_tickets()
                if len(tickets) != 1 or "待交给快递处理" not in workspace.ticket_status.text():
                    raise RuntimeError("Address ticket creation did not confirm the local record")
                clipboard = Mock()
                clipboard.text.return_value = "DEMO-001-示例旧地址-示例新地址"
                with patch.object(QApplication, "clipboard", return_value=clipboard):
                    workspace.ticket_copy_btn.click()
                clipboard.setText.assert_called_once_with(clipboard.text.return_value)
                if "请核对后转交快递" not in workspace.ticket_status.text():
                    raise RuntimeError("Address ticket copy did not explain the handoff")
                workspace.ticket_list.setCurrentRow(0)
                workspace.ticket_done_btn.click()
                if (ticket_store.list_tickets()[0]["status"] != "processed"
                        or "已在本机标记为已处理" not in workspace.ticket_status.text()):
                    raise RuntimeError("Address ticket processing did not confirm the local status")
                app.processEvents()
                sale_tab.ensureWidgetVisible(workspace.ticket_status, 0, 8)
                app.processEvents()
                bounds = workspace.ticket_status.rect().translated(workspace.ticket_status.mapTo(sale_viewport, QPoint()))
                if not sale_viewport.rect().contains(bounds):
                    raise RuntimeError("Address ticket status clipped at minimum size")
                window.grab().save(str(output / "integrated-address-ticket-status-minimum.png"))
            window.resize(previous_size)
            app.processEvents()
            with patch("ui.learning_workspace.pending_send_reviews",
                       return_value={"unverified": [], "store_guards": []}) as read_reviews:
                choose_manual_link("数据概览与质检", "打开待对账")
                read_reviews.assert_called_once()
            if (window.stackedWidget.currentWidget() is not workspace
                    or workspace.tabs.currentWidget() is not workspace._review_tab
                    or not workspace._review_read_valid):
                raise RuntimeError("empty reconciliation records were not displayed")
            QTimer.singleShot(400, finish_reconciliation_capture)

        def finish_reconciliation_capture():
            workspace = window.learning_workspace_view
            window.grab().save(str(output / "integrated-learning-reconciliation-preview-compact.png"))
            previous_size = window.size()
            resize_preview_window(880, 600)
            app.processEvents()
            workspace._review_tab.ensureWidgetVisible(workspace.review_refresh_btn)
            app.processEvents()
            viewport = workspace._review_tab.viewport()
            refresh = workspace.review_refresh_btn
            bounds = refresh.rect().translated(refresh.mapTo(viewport, QPoint()))
            if not viewport.rect().contains(bounds):
                raise RuntimeError("Reconciliation refresh is clipped at the minimum window size")
            window.grab().save(str(output / "integrated-learning-reconciliation-preview-minimum.png"))
            window.resize(previous_size)
            app.processEvents()
            message_key = "preview-unverified-send"
            pending = {"unverified": [{"message_key": message_key, "updated_at": 1767225600, "stale": True}],
                       "store_guards": []}
            timeline = {"message_key": message_key, "send_status": "SENT_UNVERIFIED", "events": []}
            with (patch("ui.learning_workspace.pending_send_reviews", return_value=pending),
                  patch("ui.learning_workspace.record_timeline", return_value=timeline) as read_timeline):
                workspace.review_refresh_btn.click()
                workspace.review_list.setCurrentRow(0)
                if read_timeline.call_args is None or read_timeline.call_args.kwargs["message_key"] != message_key:
                    raise RuntimeError("selected reconciliation row did not open its timeline")
            if "发送结果待核验" not in workspace.review_detail.toPlainText():
                raise RuntimeError("unverified dispatch was not labeled in the reconciliation timeline")
            workspace._review_tab.ensureWidgetVisible(workspace.review_detail)
            app.processEvents()
            window.grab().save(str(output / "integrated-learning-unverified-preview-compact.png"))
            from ui.reply_quality_history import ReconciliationTarget
            target = ReconciliationTarget("a" * 64, "pinduoduo", "demo-target-shop", "demo-buyer")
            result = dict(status="SENT_UNVERIFIED", submitted=True, ttl_settled=False,
                          chat_state="matched", source_text="请问这件什么时候发货？", updated_at=1767225600)
            received = QSignalSpy(workspace._reconciliation_ready)
            with (patch("ui.learning_workspace.pending_send_reviews", return_value=pending),
                  patch("ui.learning_workspace.read_reconciliation_message", return_value=result)):
                workspace.open_pending_reviews(target)
                if not received and not received.wait(4000):
                    raise RuntimeError("linked reconciliation lookup did not finish")
                app.processEvents()
            detail = workspace.reconciliation_detail.toPlainText()
            if not all(text in detail for text in ("demo-target-shop", "demo-buyer", "本机已记录提交，尚无平台确认")):
                raise RuntimeError("linked reconciliation omitted scope or submission evidence")
            workspace._review_tab.ensureWidgetVisible(workspace.reconciliation_detail)
            app.processEvents()
            window.grab().save(str(output / "integrated-learning-submission-detail-compact.png"))
            ledger_edit = workspace.reconciliation_detail
            ledger_edit.setFocus(Qt.FocusReason.TabFocusReason)
            ledger_scroll = ledger_edit.verticalScrollBar()
            QTest.keyClick(ledger_edit, Qt.Key.Key_PageDown)
            if ledger_scroll.value() != ledger_scroll.maximum():
                raise RuntimeError("keyboard navigation did not reach the original message identifier")
            QTest.keyClick(ledger_edit, Qt.Key.Key_PageUp)
            if ledger_scroll.value() != ledger_scroll.minimum():
                raise RuntimeError("keyboard navigation did not return to the receipt scope")
            stage("capture_chat_learning")
            window.switchTo(window.chat_learning_view)
            app.processEvents()
            window.grab().save(str(output / "integrated-chat-learning-preview-compact.png"))
            resize_preview_window(880, 600)
            app.processEvents()
            learning = window.chat_learning_view
            time_end = learning.table.columnViewportPosition(0) + learning.table.columnWidth(0)
            if time_end > learning.table.viewport().width():
                raise RuntimeError("Chat learning timestamp is clipped at the minimum window")
            for control in (learning.refresh_btn, learning.learn_btn, learning.clear_btn):
                bounds = control.rect().translated(control.mapTo(window, QPoint()))
                if not (control.isVisible() and window.rect().contains(bounds)):
                    raise RuntimeError(f"Chat learning action clipped at the minimum window: {control.text()}")
            window.grab().save(str(output / "integrated-chat-learning-preview-minimum.png"))
            previous_shop_index = learning.shop_combo.currentIndex()
            learning.shop_combo.setCurrentIndex(0)
            app.processEvents()
            if learning.learn_btn.isEnabled() or learning.clear_btn.isEnabled():
                raise RuntimeError("Chat learning write actions enabled for all shops")
            if not learning.load_status.isVisible() or "唯一标识" not in learning.load_status.text():
                raise RuntimeError("Chat learning all-shop guidance is missing")
            window.grab().save(str(output / "integrated-chat-learning-all-shops-minimum.png"))
            learning.shop_combo.setCurrentIndex(previous_shop_index)
            window.resize(960, 600)
            app.processEvents()
            stage("capture_reply_scope")
            window.open_tool("scope")
            QTimer.singleShot(400, finish_scope_capture)

        def finish_scope_capture():
            from core.auto_reply_policy import load_auto_reply_policy, save_auto_reply_policy
            scope = window.auto_reply_policy_view
            original = load_auto_reply_policy(config_store=scope.config_store)
            scope.logistics.setChecked(not original["logistics"])
            if load_auto_reply_policy(config_store=scope.config_store) != original or not scope.save_button.isEnabled():
                raise RuntimeError("editing the global reply scope unexpectedly saved the draft")
            scope.save_button.click()
            saved = load_auto_reply_policy(config_store=scope.config_store)
            if (saved["logistics"] == original["logistics"]
                    or any(saved[key] != original[key] for key in ("presale", "goods"))
                    or "已保存并核对" not in scope.status.text()):
                raise RuntimeError("reply scope did not save and read back the global selection")
            app.processEvents()
            window.grab().save(str(output / "integrated-reply-scope-preview-compact.png"))
            previous_size = window.size()
            resize_preview_window(880, 600)
            app.processEvents()
            for control in (scope.save_button, scope.reload_button):
                bounds = control.rect().translated(control.mapTo(window, QPoint()))
                if not (control.isVisible() and window.rect().contains(bounds)):
                    raise RuntimeError(f"Reply scope action clipped at the minimum window size: {control.text()}")
            window.grab().save(str(output / "integrated-reply-scope-preview-minimum.png"))
            window.resize(previous_size)
            app.processEvents()
            window.switchTo(window.chat_learning_view)
            window.open_tool("scope")
            if scope.logistics.isChecked() != saved["logistics"]:
                raise RuntimeError("returning to the global reply scope lost the saved selection")
            scope.goods.setChecked(not saved["goods"])
            save_auto_reply_policy(logistics=saved["logistics"], presale=not saved["presale"],
                                   goods=saved["goods"], config_store=scope.config_store)
            scope.save_button.click()
            if (scope.save_button.isEnabled() or scope.goods.isChecked() == saved["goods"]
                    or "其他操作已更新" not in scope.status.text()):
                raise RuntimeError("reply scope did not retain and block the stale draft")
            app.processEvents()
            controls = (scope.status, scope.reload_button, scope.save_button)
            for _ in range(30):
                if all(control.isVisible() and window.rect().contains(
                        control.rect().translated(control.mapTo(window, QPoint()))) for control in controls):
                    break
                QTest.qWait(20)
            else:
                raise RuntimeError('Reply scope conflict footer did not settle within the window')
            if not scope.saved_difference.isVisible() or '本次读到的配置值' not in scope.saved_difference.text():
                raise RuntimeError('Reply scope conflict did not explain the saved differences')
            window.grab().save(str(output / "integrated-reply-scope-conflict-compact.png"))
            for decision in (QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes):
                with patch.object(QMessageBox, "question", return_value=decision):
                    scope.reload_button.click()
                if scope.goods.isChecked() != (saved["goods"] if decision == QMessageBox.StandardButton.Yes
                                              else not saved["goods"]):
                    raise RuntimeError("reply scope discarded or restored the draft unexpectedly")
            scope.goods.toggle()
            goods_draft = scope.goods.isChecked()
            scope.keyword_settings_button.click()
            app.processEvents()
            if (window.stackedWidget.currentWidget() is not window.settingInterface
                    or not window.settingInterface.keyword_handoff_card.add_edit.hasFocus()):
                raise RuntimeError("reply scope did not focus the keyword setting")
            window._page_return_button.click()
            if (window.stackedWidget.currentWidget() is not scope or scope.goods.isChecked() != goods_draft
                    or not scope.keyword_settings_button.hasFocus()):
                raise RuntimeError("reply scope lost draft or focus after returning from keyword settings")
            choose_ai_page(window.reception_pacing_view)
            QTimer.singleShot(400, finish_pacing_capture)

        def finish_pacing_capture():
            window.grab().save(str(output / "integrated-reply-pacing-preview-compact.png"))
            pacing = window.reception_pacing_view
            resize_preview_window(880, 600)
            app.processEvents()
            window.grab().save(str(output / "integrated-reply-pacing-preview-minimum.png"))
            previous_status = pacing.status.text()
            with patch.object(pacing, "_timing_conflict", True):
                pacing._update_save_availability()
                pacing.status.setText("店铺节奏设置已在外部变化。草稿仍保留，请核对后重读。")
                window.resize(1480, 768)
                app.processEvents()
                resize_preview_window(880, 600)
                app.processEvents()
                capture_pacing_footer(pacing)
            pacing._update_save_availability()
            pacing.status.setText(previous_status)
            verify_pacing_links(pacing)

        def capture_pacing_footer(pacing):
            status = pacing.status
            status_bounds = status.rect().translated(status.mapTo(window, QPoint()))
            for control in (pacing.save_button, pacing.reload_button):
                bounds = control.rect().translated(control.mapTo(window, QPoint()))
                if not (control.isVisible() and window.rect().contains(bounds)
                        and control.height() >= control.fontMetrics().height()):
                    raise RuntimeError(f"Reply pacing footer action clipped at the minimum window: {control.text()}")
                if status_bounds.intersects(bounds):
                    raise RuntimeError(f"Reply pacing status overlaps {control.text()} after resizing")
            measured_minimum_sizes["reply_pacing_conflict"] = [window.width(), window.height()]
            verify_pacing_navigation("rail")
            panel = window.navigationInterface.panel
            scroll = panel.scrollArea
            top = scroll.verticalScrollBar().value()
            for index in range(panel.scrollLayout.count()):
                row = panel.scrollLayout.itemAt(index).widget()
                if row is not None and row.isVisible():
                    row_top = row.mapTo(scroll.widget(), QPoint()).y()
                    if row_top < top < row_top + row.height():
                        selected = window.navigationInterface.widget(window._ai_workspace_routes[pacing])
                        raise RuntimeError(f"AI navigation top row clipped: top={top}, row={row_top}, "
                                           f"row_height={row.height()}, max={scroll.verticalScrollBar().maximum()}, "
                                           f"selected={selected.mapTo(scroll.widget(), QPoint()).y()}, "
                                           f"viewport={scroll.viewport().height()}")
            window.grab().save(str(output / "integrated-reply-pacing-conflict-minimum.png"))

        def verify_pacing_navigation(mode):
            from ui.reception_status_reporter import _reply_pacing_navigation

            state = _reply_pacing_navigation(native)
            if state != {"mode": mode, "selected": True, "entry_visible": True}:
                raise RuntimeError(f"Reply pacing navigation was not selected and visible: {state}")
            pacing_navigation[mode] = state

        def verify_pacing_links(pacing):
            pacing.risk_words.setPlainText("演示风险词")
            shop = pacing.shop_combo.currentData()
            settings = window.settingInterface
            for button, section in ((pacing.global_pacing_button, "AI设置"),
                                    (pacing.global_fallback_button, "全局兜底设置")):
                button.click()
                if (window.stackedWidget.currentWidget() is not settings
                        or settings._settings_stack.currentIndex() != settings._section_index(section)):
                    raise RuntimeError(f"pacing page did not open {section}")
                window._page_return_button.click()
                if (window.stackedWidget.currentWidget() is not pacing
                        or pacing.shop_combo.currentData() != shop
                        or pacing.risk_words.toPlainText() != "演示风险词"):
                    raise RuntimeError("returning to pacing lost the shop selection or unsaved draft")
                if not button.hasFocus():
                    raise RuntimeError("returning to pacing did not restore the link focus")
            pacing.global_pacing_button.click()
            link = settings.human_coop_card.shop_pacing_button
            settings._settings_scroll.ensureWidgetVisible(link, 0, 8)
            app.processEvents()
            if not link.isVisible():
                raise RuntimeError("The link to shop pacing was not visible in global settings")
            settings.reply_time_card.normal_edit.setText("5")
            QTest.keyClick(link, Qt.Key.Key_Space)
            if (window.stackedWidget.currentWidget() is not pacing
                    or pacing.shop_combo.currentData() != shop
                    or pacing.risk_words.toPlainText() != "演示风险词"):
                raise RuntimeError(
                    f"Shop pacing navigation: destination={window.stackedWidget.currentWidget() is pacing}, "
                    f"same_shop={pacing.shop_combo.currentData() == shop}, "
                    f"same_draft={pacing.risk_words.toPlainText() == '演示风险词'}"
                )
            if window._page_return_button.text() != "返回全局回复节奏":
                raise RuntimeError("The return to global pacing action was unavailable")
            window._page_return_button.click()
            if (window.stackedWidget.currentWidget() is not settings or not link.hasFocus()
                    or settings.reply_time_card.normal_edit.text() != "5"):
                raise RuntimeError("Returning to global pacing lost the link focus or draft")
            stage("capture_product_learning")
            minimum = window.minimumSize()
            window.setMinimumWidth(760)
            window.resize(780, 600)
            app.processEvents()
            window.titleBar.findChild(QPushButton, "shell-shortcut-ai_management").click()
            if window.width() >= window._MIN_AI_RAIL_WIDTH or not window._compact_ai_selector.isVisible():
                raise RuntimeError("small-screen AI selector was not displayed")
            for page, route in window._ai_workspace_routes.items():
                choose_ai_page(page)
                app.processEvents()
                if window._compact_ai_selector.currentData() != route:
                    raise RuntimeError(f"Compact AI navigation lost the selected page: {route}")
                if (window.width(), window.height()) != (780, 600):
                    raise RuntimeError(f"Compact AI page resized the window: {route}")
                measured_minimum_sizes[f"ai-compact-route-{route}"] = (window.width(), window.height())
                if page is window.reception_pacing_view:
                    verify_pacing_navigation("compact")
            for page in (window.reception_dashboard_view, window.reply_quality_view,
                         window.reception_strategy_editor_view, window.knowledge_view):
                choose_ai_page(page)
                if window._compact_ai_selector.currentData() != page.objectName():
                    raise RuntimeError(f"small-screen selector did not retain {page.objectName()}")
            QTimer.singleShot(400, lambda: finish_small_ai_selector_capture(minimum))

        def finish_small_ai_selector_capture(minimum):
            window.grab().save(str(output / "integrated-ai-selector-preview-780.png"))
            back = window.findChild(QPushButton, "compact-ai-return-chat")
            if not back.isVisible():
                raise RuntimeError("return to chat is unavailable in narrow AI navigation")
            back.click()
            if (window.stackedWidget.currentWidget() is not window.native_reception_view
                    or window._compact_ai_selector.isVisible()):
                raise RuntimeError("return from narrow AI navigation did not restore reception")

            stage("capture_compact_general_settings")
            settings = window.settingInterface
            draft = settings.reply_time_card.normal_edit.text()
            shop = window.native_reception_view.current_session_id
            window.open_tool("settings")
            selector = window._compact_settings_selector
            if (window.stackedWidget.currentWidget() is not settings or not selector.isVisible()
                    or window._settings_shell_navigation.isVisible()):
                raise RuntimeError("Small-screen general settings selector was not displayed")
            selector.setFocus()
            QTest.keyClick(selector, Qt.Key.Key_Home)
            for index, (name, _card) in enumerate(settings._settings_sections):
                app.processEvents()
                if (selector.currentText() != name or settings._settings_stack.currentIndex() != index
                        or (window.width(), window.height()) != (780, 600)):
                    raise RuntimeError(f"Small-screen general settings lost section or window size: {name}")
                for action in (settings.save_btn, settings.reset_btn):
                    bounds = action.rect().translated(action.mapTo(window, QPoint()))
                    if action.isVisible() and not window.rect().contains(bounds):
                        raise RuntimeError(f"Small-screen settings action clipped in {name}: {action.text()}")
                measured_minimum_sizes[f"settings-compact-section-{index}"] = (window.width(), window.height())
                if name == "AI设置" and not window.grab().save(
                        str(output / "integrated-general-settings-preview-780.png")):
                    raise RuntimeError("Could not save narrow general settings preview")
                if index + 1 < selector.count():
                    QTest.keyClick(selector, Qt.Key.Key_Down)
            window._compact_settings_back.click()
            if (window.stackedWidget.currentWidget() is not window.native_reception_view
                    or window.native_reception_view.current_session_id != shop
                    or settings.reply_time_card.normal_edit.text() != draft):
                raise RuntimeError("Returning from narrow general settings lost the shop or draft")

            window.setMinimumSize(minimum)
            window.resize(960, 600)
            window.titleBar.findChild(QPushButton, "shell-shortcut-ai_management").click()
            choose_ai_page(window.knowledge_view)
            QTimer.singleShot(400, finish_product_learning_capture)

        def finish_product_learning_capture():
            window.grab().save(str(output / "integrated-product-learning-preview-compact.png"))
            resize_preview_window(880, 600)
            app.processEvents()
            knowledge = window.knowledge_view
            for control in (knowledge.product_catalog_btn, knowledge.product_entry_btn,
                            knowledge.product_previous_page_button, knowledge.product_next_page_button):
                bounds = control.rect().translated(control.mapTo(window, QPoint()))
                if control.isVisible() and not window.rect().contains(bounds):
                    raise RuntimeError(f"Product learning action clipped at minimum width: {control.text()}")
            window.grab().save(str(output / "integrated-product-learning-preview-minimum.png"))
            from ui.Knowledge_ui import ProductDetailDialog

            product = knowledge.knowledge_service.list_products_by_shop.return_value[0]
            table = knowledge.product_table
            QApplication.setActiveWindow(window)
            table.selectRow(0)
            table.setFocus()
            app.processEvents()
            detail_capture = []

            def capture_keyboard_detail():
                dialog = QApplication.activeModalWidget()
                if not isinstance(dialog, QDialog) or dialog.parent() is not knowledge:
                    return
                try:
                    if isinstance(dialog, ProductDetailDialog) and dialog.product is product:
                        detail_capture.append(dialog.grab().save(
                            str(output / "integrated-product-keyboard-detail-minimum.png")))
                finally:
                    dialog.reject()

            detail_timer = QTimer(window)
            detail_timer.setSingleShot(True)
            detail_timer.timeout.connect(capture_keyboard_detail)
            with patch.object(knowledge.knowledge_service, "get_product_by_goods_id", return_value=product) as lookup:
                detail_timer.start(250)
                QTest.keyClick(table, Qt.Key.Key_Return)
                detail_timer.stop()
                lookup.assert_called()
            if (detail_capture != [True]
                    or table.selectionModel().selectedRows(0)[0].data(Qt.ItemDataRole.UserRole) != product.id):
                raise RuntimeError("Keyboard product detail did not open and return to its original row")
            fixture_shop = knowledge.current_shop_id
            fixture_products = [
                SimpleNamespace(shop_id=fixture_shop, id=101, goods_id="101", goods_name="示例衬衫",
                                learn_status="pending", extracted_content=""),
                SimpleNamespace(shop_id=fixture_shop, id=102, goods_id="102", goods_name="示例半身裙",
                                learn_status="failed", extracted_content=""),
            ]
            batch_confirmation = []

            def capture_batch_confirmation():
                dialog = QApplication.activeModalWidget()
                if isinstance(dialog, QMessageBox):
                    try:
                        batch_confirmation.append(dialog.text())
                        begin = dialog.button(QMessageBox.StandardButton.Yes)
                        cancel = dialog.button(QMessageBox.StandardButton.No)
                        if begin.text() != "开始学习" or cancel.text() != "取消" or dialog.defaultButton() is not cancel:
                            raise RuntimeError("Batch confirmation must show Chinese buttons and default to cancel")
                        dialog.grab().save(str(output / "integrated-product-batch-confirmation.png"))
                        QTest.keyClick(dialog, Qt.Key.Key_Return)
                        if dialog.clickedButton() is not cancel:
                            raise RuntimeError("Pressing Enter did not select Cancel")
                    finally:
                        if dialog.isVisible():
                            dialog.reject()

            if fixture_shop is None:
                raise RuntimeError("Product learning preview has no selected shop")
            identity = knowledge._current_shop_identity
            with (patch.object(knowledge, "_product_cache", fixture_products),
                  patch.object(knowledge, "_product_cache_shop_id", fixture_shop),
                  patch.object(knowledge, "_product_read_failed", False),
                  patch.object(knowledge, "_product_shop_context",
                               (fixture_shop, identity, ("示例服饰店", "douyin"))),
                  patch("ui.Knowledge_ui.BatchLearnWorker") as batch_worker):
                with patch.object(knowledge, "_product_cache", []):
                    knowledge._render_product_table()
                app.processEvents()
                scope_label = knowledge.product_sync_scope_label
                if not scope_label.isVisible() or "商品操作范围为「示例服饰店」" not in scope_label.text():
                    raise RuntimeError("Product workspace did not show the verified shop scope")
                if scope_label.height() < scope_label.heightForWidth(scope_label.width()):
                    raise RuntimeError("Product workspace clipped the shop scope")
                if not window.grab().save(str(output / "integrated-product-shop-scope.png")):
                    raise RuntimeError("Could not capture product shop scope")
                QTimer.singleShot(0, capture_batch_confirmation)
                knowledge.batch_learn_btn.click()
                batch_worker.assert_not_called()
            if (len(batch_confirmation) != 1 or "示例服饰店" not in batch_confirmation[0]
                    or "未学习 1 件，学习失败待重试 1 件" not in batch_confirmation[0]):
                raise RuntimeError("Product batch confirmation did not show the shop and the two candidate counts")
            task_store = Mock()
            task_store.list_tasks.return_value = [
                dict(task_id="preview-queued", shop_db_id=1, current=0, total=0, status="queued"),
                dict(task_id="preview-running", shop_db_id=2, current=1, total=4, status="running"),
            ]
            with (patch("ui.sync_task_drawer.ProductSyncTaskStore", return_value=task_store),
                  patch.object(knowledge, "_shop_name_platform_map", return_value={
                      1: ("示例服饰店", "抖音"), 2: ("示例服饰店", "拼多多")})):
                knowledge.task_progress_btn.click()
                drawer = knowledge._task_drawer
                app.processEvents()
                if drawer is None or not drawer.isVisible():
                    raise RuntimeError("Product learning did not open its task drawer")
                states = {drawer.table.item(row, 4).text(): drawer.table.item(row, 2).text()
                          for row in range(drawer.table.rowCount())}
                if states != {"排队中": "未开始", "进行中": "1/4"}:
                    raise RuntimeError(f"Task drawer did not distinguish queued and running: {states}")
                drawer.resize(min(drawer.width(), 500), drawer.height())
                app.processEvents()
                shops = {drawer.table.item(row, 0).text() for row in range(drawer.table.rowCount())}
                if not drawer.table.isColumnHidden(1) or shops != {"抖音 · 示例服饰店", "拼多多 · 示例服饰店"}:
                    raise RuntimeError(f"Task drawer at {drawer.width()}px did not show compact platform labels: {shops}")
                if not drawer.grab().save(str(output / "integrated-product-task-progress.png")):
                    raise RuntimeError("Could not capture product task drawer")
                with patch.object(drawer, "_shop_lookup", return_value={
                        1: ("示例服饰店", "抖音"), 2: ("示例服饰店", "抖音"),
                }):
                    drawer.load_tasks()
                    app.processEvents()
                    labels = {drawer.table.item(row, 0).text() for row in range(drawer.table.rowCount())}
                    if labels != {"抖音 · 示例服饰店（1）", "抖音 · 示例服饰店（2）"}:
                        raise RuntimeError("Task drawer did not distinguish same-platform shops with the same name")
                    drawer.grab().save(str(output / "integrated-product-task-shop-identity-compact.png"))
                fixture_learning = Mock(return_value=[dict(
                    task_id="preview-learned", shop_db_id=1, shop_name="示例服饰店",
                    platform="抖音", goods_id="10001", goods_name="示例衬衫",
                    current=1, total=1, status="succeeded",
                )])
                with patch.object(drawer, "_learning_tasks", fixture_learning):
                    # Measure filter changes independently of the periodic refresh.
                    drawer._timer.stop()
                    drawer.load_tasks(limit=2)
                    original_reads = task_store.list_tasks.call_count
                    kind = drawer._kind_filter
                    kind.setCurrentIndex(kind.findData("learning"))
                    app.processEvents()
                    if (drawer.table.rowCount() != 1
                            or drawer.table.item(0, 0).data(Qt.ItemDataRole.UserRole) != "preview-learned"
                            or drawer._more_button.isVisible()):
                        raise RuntimeError("Learning filter showed sync records or sync pagination")
                    if "显示 1 / 已加载 1 条" not in drawer._summary_label.text():
                        raise RuntimeError("Learning task count included sync tasks")
                    bounds = kind.rect().translated(kind.mapTo(drawer, QPoint()))
                    if not kind.isVisible() or not drawer.rect().contains(bounds):
                        raise RuntimeError(f"Task type filter clipped at compact width: {bounds}")
                    drawer.table.selectRow(0)
                    app.processEvents()
                    details_button = drawer._task_details_button
                    details_bounds = details_button.rect().translated(details_button.mapTo(drawer, QPoint()))
                    if (not details_button.isVisible() or not details_button.isEnabled()
                            or not drawer.rect().contains(details_bounds)):
                        raise RuntimeError("Selected task details button is unavailable at compact width")
                    drawer.grab().save(str(output / "integrated-product-task-kind-compact.png"))
                    kind.setCurrentIndex(kind.findData("sync"))
                    if drawer.table.rowCount() != 2 or not drawer._more_button.isVisible():
                        raise RuntimeError("Sync filter did not restore sync records and pagination")
                    if "显示 2 / 已加载 2 条" not in drawer._summary_label.text():
                        raise RuntimeError("Sync task count included learning tasks")
                    fixture_learning.assert_called_once()
                    if task_store.list_tasks.call_count != original_reads:
                        raise RuntimeError("Changing the task type re-read the sync store")
                    fixture_learning.return_value = []
                    with patch.object(task_store, "list_tasks", side_effect=OSError("fixture unavailable")):
                        drawer.load_tasks()
                    if "同步任务读取失败" not in drawer._summary_label.text():
                        raise RuntimeError("Sync filter omitted its read failure")
                    kind.setCurrentIndex(kind.findData("learning"))
                    app.processEvents()
                    if drawer._empty_label.text() != "本次运行暂无商品学习任务。":
                        raise RuntimeError("Learning empty state included unrelated sync diagnostics")
                    if not drawer.grab().save(str(output / "integrated-product-task-learning-empty.png")):
                        raise RuntimeError("Could not capture learning empty state")
                drawer.close()
                window.activateWindow()
            with patch.object(knowledge.knowledge_service, "list_products_by_shop", return_value=[]):
                knowledge._refresh_product_table()
                app.processEvents()
                entry = knowledge.product_entry_btn
                bounds = entry.rect().translated(entry.mapTo(window, QPoint()))
                if (knowledge.product_table.rowCount() != 0 or knowledge.clear_btn.isEnabled()
                        or "录入商品" not in knowledge.product_table.empty_hint.text()
                        or not entry.isVisible() or not entry.isEnabled() or not window.rect().contains(bounds)):
                    raise RuntimeError("Empty product knowledge does not expose its entry action")
                if not window.grab().save(str(output / "integrated-product-learning-empty-minimum.png")):
                    raise RuntimeError("Could not capture empty product knowledge")
                entry_save = Mock(side_effect=AssertionError("Product entry preview must not write"))
                dialog = ProductEntryDialog("抖音飞鸽 · 示例服饰店 · 官方店铺 1234567890123456789",
                                            entry_save, window)
                dialog.resize(320, 480)
                dialog.goods_id.setText("7823123445012345678")
                dialog.goods_name.setText("示例棉麻衬衫")
                dialog.knowledge.setPlainText("面料：棉麻混纺。")
                dialog.show()
                app.processEvents()
                if not dialog.grab().save(str(output / "integrated-product-entry-minimum.png")):
                    raise RuntimeError("Could not capture product entry")
                csv_path = Path(folder) / "商品资料示例.csv"
                csv_path.write_text("商品 ID,商品名称,商品知识\n7823123445012345678,棉麻衬衫,棉麻混纺\n"
                                    "1234,针织开衫,羊毛混纺\n", encoding="utf-8-sig")
                dialog.tabs.setCurrentIndex(1)
                with patch("ui.product_knowledge_entry.QFileDialog.getOpenFileName", return_value=(str(csv_path), "")):
                    dialog._choose_file()
                app.processEvents()
                if (dialog.preview.horizontalScrollBar().maximum() != 0 or dialog.preview.rowCount() != 2
                        or dialog.save_button.text() != "导入 2 件商品"
                        or not dialog.grab().save(str(output / "integrated-product-entry-csv-minimum.png"))):
                    raise RuntimeError("Product import preview does not fit the narrow window")
                entry_save.assert_not_called()
                dialog.close()
                dialog.deleteLater()
            with patch.object(knowledge.knowledge_service, "get_all_shops", return_value=[]):
                knowledge._load_shops()
                app.processEvents()
                hint = knowledge.shop_empty_hint
                bounds = hint.rect().translated(hint.mapTo(window, QPoint()))
                if not hint.isVisible() or not window.rect().contains(bounds):
                    raise RuntimeError("Empty knowledge shop guidance is clipped")
                if (not knowledge.sync_btn.isHidden() or knowledge.product_entry_btn.isEnabled()
                        or knowledge.clear_btn.isEnabled()):
                    raise RuntimeError("Product controls exposed actions without a knowledge shop")
                if not window.grab().save(str(output / "integrated-knowledge-shop-empty-minimum.png")):
                    raise RuntimeError("Could not capture empty knowledge shop guidance")
                hint.linkActivated.emit("shop-ai-settings")
                if window.stackedWidget.currentWidget() is not window.reception_shop_settings_view:
                    raise RuntimeError("Empty knowledge shop shortcut did not open shop AI settings")
                app.processEvents()
                button = window._page_return_button
                bounds = button.rect().translated(button.mapTo(window, QPoint()))
                if button.text() != "返回知识库" or not button.isVisible() or not window.rect().contains(bounds):
                    raise RuntimeError("Knowledge return action is clipped or unavailable")
                shop_settings = window.reception_shop_settings_view
                create_button = shop_settings.create_knowledge_button
                viewport = shop_settings.settings_scroll.viewport()
                create_bounds = create_button.rect().translated(create_button.mapTo(viewport, QPoint()))
                if not create_button.isVisible() or not viewport.rect().contains(create_bounds):
                    raise RuntimeError("Empty knowledge link did not reveal the create button")
                if not window.grab().save(str(output / "integrated-knowledge-shop-settings-return-minimum.png")):
                    raise RuntimeError("Could not capture the knowledge return action")
                QApplication.setActiveWindow(window)
                button.click()
                app.processEvents()
                if (window.stackedWidget.currentWidget() is not knowledge
                        or not hint.isVisible() or knowledge.shop_combo.currentData() is not None):
                    raise RuntimeError("Returning to the empty knowledge page changed its scope")
                if not hint.hasFocus():
                    raise RuntimeError("Returning to the empty knowledge page lost keyboard focus")
            choose_ai_page(knowledge)
            knowledge._load_shops()
            knowledge._refresh_product_table()
            window.resize(960, 600)
            app.processEvents()
            window.knowledge_view.pivot.items["cs_knowledge"].click()
            QTimer.singleShot(400, finish_case_capture)

        def finish_case_capture():
            window.grab().save(str(output / "integrated-knowledge-cases-preview-compact.png"))
            resize_preview_window(880, 600)
            app.processEvents()
            window.grab().save(str(output / "integrated-knowledge-cases-preview-minimum.png"))
            knowledge = window.knowledge_view
            setup_link = knowledge.shop_setup_hint
            selected_shop = knowledge.current_shop_id
            selected_tab = knowledge.stacked_widget.currentWidget()
            bounds = setup_link.rect().translated(setup_link.mapTo(window, QPoint()))
            if (selected_shop is None or not setup_link.isVisible()
                    or not window.rect().contains(bounds) or not knowledge.shop_empty_hint.isHidden()):
                raise RuntimeError("Populated knowledge page did not show the other-shop setup link")
            setup_link.linkActivated.emit("shop-ai-settings")
            app.processEvents()
            button = window._page_return_button
            if (window.stackedWidget.currentWidget() is not window.reception_shop_settings_view
                    or not button.isVisible() or button.text() != "返回知识库"):
                raise RuntimeError("Other-shop setup link did not open settings with a return action")
            QApplication.setActiveWindow(window)
            button.click()
            app.processEvents()
            if (window.stackedWidget.currentWidget() is not knowledge or not setup_link.hasFocus()
                    or knowledge.current_shop_id != selected_shop
                    or knowledge.stacked_widget.currentWidget() is not selected_tab):
                raise RuntimeError("Returning from other-shop setup changed knowledge scope or focus")
            window.resize(960, 600)
            app.processEvents()
            window.knowledge_view.pivot.items["scene_knowledge"].click()
            QTimer.singleShot(400, finish_scene_capture)

        def finish_scene_capture():
            window.grab().save(str(output / "integrated-knowledge-scenes-preview-compact.png"))
            capture_minimum_knowledge_tab("scenes")
            window.knowledge_view.pivot.items["base_rules"].click()
            QTimer.singleShot(400, finish_base_rules_capture)

        def finish_base_rules_capture():
            window.grab().save(str(output / "integrated-knowledge-base-rules-preview-compact.png"))
            capture_minimum_knowledge_tab("base-rules-empty")
            base_rule = SimpleNamespace(id=17, section_title="发货咨询", scenario="物流",
                                        aliases="什么时候发货|今天能发吗",
                                        answer="按本店配置的发货时效答复。", enabled=True)
            with patch.object(knowledge.list_base_rules, "return_value", [base_rule]):
                window.knowledge_view.base_rules_refresh_btn.click()
                capture_minimum_knowledge_tab("base-rules")
                table = window.knowledge_view.base_rules_table
                table.selectRow(0)
                QApplication.setActiveWindow(window)
                table.setFocus(Qt.FocusReason.TabFocusReason)
                opened = []

                def cancel_rule_preview(dialog):
                    if dialog.rule.id != base_rule.id or dialog.answer_edit.toPlainText() != base_rule.answer:
                        raise RuntimeError("Keyboard activation opened the wrong base rule")
                    dialog.show()
                    app.processEvents()
                    if not dialog.grab().save(str(output / "integrated-knowledge-base-rule-editor.png")):
                        raise RuntimeError("Base rule editor screenshot could not be written")
                    opened.append(dialog.rule.id)
                    dialog.reject()
                    return dialog.DialogCode.Rejected

                with patch("ui.Knowledge_ui.BaseRuleEditDialog.exec", new=cancel_rule_preview):
                    QTest.keyClick(table, Qt.Key.Key_Return)
                if opened != [base_rule.id]:
                    raise RuntimeError("Keyboard activation did not open exactly one rule editor")
                knowledge.update_base_rule.assert_not_called()
            choose_manual_link("商品导入与学习", "打开内容导入")
            QTimer.singleShot(400, finish_content_import_capture)

        def capture_minimum_knowledge_tab(tab_name):
            resize_preview_window(880, 600)
            app.processEvents()
            if window.size().width() != 880:
                raise RuntimeError(f"Knowledge tab could not fit the minimum window: {tab_name}")
            if tab_name == "scenes":
                table = window.knowledge_view.scene_product_table
                if table.horizontalScrollBar().maximum():
                    raise RuntimeError("Scene action columns require horizontal scrolling at the minimum window")
            if tab_name == "base-rules":
                table = window.knowledge_view.base_rules_table
                if table.rowCount() != 1 or table.horizontalScrollBar().maximum():
                    raise RuntimeError("The base rule row is missing or clipped at the minimum window")
            if not window.grab().save(str(output / f"integrated-knowledge-{tab_name}-preview-minimum.png")):
                raise RuntimeError(f"Knowledge tab screenshot could not be written: {tab_name}")
            window.resize(960, 600)
            app.processEvents()

        def choose_manual_link(chapter_name, link_name):
            window.titleBar.findChild(QPushButton, "shell-shortcut-help").click()
            manual = window.manual_view
            directory = manual.compact_directory
            chapter = directory.findText(chapter_name, Qt.MatchFlag.MatchContains)
            if chapter < 0 or window.stackedWidget.currentWidget() is not manual:
                raise RuntimeError(f"manual chapter is unavailable: {chapter_name}")
            directory.setCurrentIndex(chapter)
            link = next((button for button in manual.findChildren(QPushButton, "manualBreadcrumbLink")
                         if button.isVisible() and button.text() == link_name), None)
            if link is None:
                raise RuntimeError(f"manual link is unavailable: {link_name}")
            link.click()

        def finish_content_import_capture():
            page = window.knowledge_view
            if (window.stackedWidget.currentWidget() is not page
                    or page.stacked_widget.currentWidget() is not page.content_import_tab
                    or page.content_import_tab.current_shop_db_id() != page.current_shop_id):
                raise RuntimeError("manual link did not open content import with the current knowledge shop")
            tab = page.content_import_tab
            tab.shop_combo.setCurrentIndex(tab.shop_combo.findData(2))
            sample = Path(folder) / "演示问答.txt"
            sample.write_text("买家：什么时候发货\n客服：下单后两天内发出。\n", encoding="utf-8")
            with patch("ui.Knowledge_ui.QFileDialog.getOpenFileName", return_value=(str(sample), "")):
                tab.pick_btn.click()
            if (tab.preview_table.rowCount() != 1 or not tab.import_btn.isEnabled()
                    or sample.name not in tab.status.text() or tab.shop_combo.currentText() not in tab.status.text()):
                raise RuntimeError("content import preview did not identify the file and destination")
            app.processEvents()
            if tab.preview_table.viewport().height() < tab.preview_table.rowHeight(0):
                raise RuntimeError("content import preview row is clipped")
            window.grab().save(str(output / "integrated-content-import-preview-compact.png"))
            resize_preview_window(880, 600)
            app.processEvents()
            if tab.preview_table.accessibleName() != "待导入案例预览":
                raise RuntimeError("Content import preview needs an accessible label")
            for button in (tab.shop_combo, tab.pick_btn, tab.import_btn):
                bounds = button.rect().translated(button.mapTo(window, QPoint()))
                if not (button.isVisible() and window.rect().contains(bounds)):
                    raise RuntimeError(f"Content import action clipped at minimum width: {button.accessibleName() or button.text()}")
            if tab.preview_table.viewport().height() < tab.preview_table.rowHeight(0):
                raise RuntimeError("Content import preview row is clipped at the minimum window size")
            window.grab().save(str(output / "integrated-content-import-preview-minimum.png"))
            window.resize(960, 600)
            app.processEvents()
            manual = window.manual_view
            chapter = manual.compact_directory.currentIndex()
            window._page_return_button.click()
            if (window.stackedWidget.currentWidget() is not manual
                    or manual.compact_directory.currentIndex() != chapter):
                raise RuntimeError("returning from content import did not preserve the manual chapter")
            choose_manual_link("商品导入与学习", "打开内容导入")
            if (page.stacked_widget.currentWidget() is not page.content_import_tab
                    or page.content_import_tab.current_shop_db_id() != 2):
                raise RuntimeError("reopening content import did not preserve the import shop")
            page.content_import_button.click()
            if page.current_shop_id != 1 or page.stacked_widget.currentWidget() is not page.cs_tab:
                raise RuntimeError("preview did not return to the original shop's case library")
            stage("capture_ai_navigation_minimum")
            window.titleBar.findChild(QPushButton, "shell-shortcut-ai_management").click()
            for view, route in window._ai_workspace_routes.items():
                resize_preview_window(960, 600)
                choose_ai_page(view)
                resize_preview_window(880, 600)
                measured_minimum_sizes[f"ai-route-{route}"] = (window.width(), window.height())
                if not window.grab().save(str(output / f"integrated-ai-route-{route}-minimum.png")):
                    raise RuntimeError(f"Could not save the minimum-window AI preview: {route}")
            manifest = {"scope": "actual_qt_shell_and_native_host_with_synthetic_platform_fixture",
                        "connected_accounts": 0, "platform_actions": 0, "model_calls": 0,
                        "sizes": [[1480, 768], [960, 600]], "preview_only": True,
                        "measured_minimum_sizes": measured_minimum_sizes,
                        "reply_pacing_navigation": pacing_navigation,
                        "minimum_resize_retries": minimum_resize_retries}
            (output / "integrated-preview.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            window.close()
            stage("window_closed")
            app.quit()

        def capture_rules_editor_bottom():
            stage("capture_rules_editor_bottom")
            window.grab().save(str(output / "integrated-rules-preview-bottom.png"))
            window.resize(960, 600)
            app.processEvents()
            scroll = window.reception_strategy_editor_view.editor_scroll.verticalScrollBar()
            scroll.setValue(scroll.maximum())
            app.processEvents()
            window.grab().save(str(output / "integrated-rules-preview-bottom-compact.png"))
            resize_preview_window(880, 600)
            app.processEvents()
            strategy = window.reception_strategy_editor_view
            save = strategy.save_button
            bounds = save.rect().translated(save.mapTo(window, QPoint()))
            if not (window.width() == 880 and save.isVisible() and window.rect().contains(bounds)):
                raise RuntimeError(f"Strategy save action clipped at the minimum window size: {bounds}")
            if strategy.editor_scroll.horizontalScrollBar().maximum():
                raise RuntimeError("Strategy editor requires horizontal scrolling at the minimum window size")
            viewport = strategy.tools_scroll.viewport()
            for button in (strategy.new_button, strategy.excel_template_button, strategy.import_button,
                           strategy.export_button, strategy.template_button, strategy.refresh_button):
                bounds = button.rect().translated(button.mapTo(viewport, QPoint()))
                if not viewport.rect().contains(bounds):
                    raise RuntimeError(f"Strategy toolbar action clipped at the minimum width: {button.text()}")
            window.grab().save(str(output / "integrated-rules-preview-bottom-minimum.png"))
            window.resize(1480, 768)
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

        def choose_ai_page(view):
            route = window._ai_workspace_routes[view]
            if window._compact_ai_selector.isVisible():
                selector = window._compact_ai_selector
                index = selector.findData(route)
                if index < 0:
                    raise RuntimeError(f"missing compact AI navigation route: {route}")
                selector.setCurrentIndex(index)
                selector.activated.emit(index)
            else:
                window.navigationInterface.widget(route).click()
            if window.stackedWidget.currentWidget() is not view:
                raise RuntimeError(f"AI navigation did not activate {route}")

        def capture_shops():
            stage("capture_shops")
            window.grab().save(str(output / "integrated-shop-manager-preview.png"))
            manager = window.reception_shop_manager_view
            sample_sid = first["session_id"]
            sample_avatar = QPixmap(56, 56)
            sample_avatar.fill(QColor("#167A68"))
            version = object()
            with (patch.object(native, "_manager_avatar_versions", {sample_sid: version}),
                  patch.object(native, "_manager_avatar_for", side_effect=lambda shop:
                               (sample_avatar, version) if shop["session_id"] == sample_sid else None)):
                manager.refresh_sessions()
                tooltips = [label.toolTip() for label in manager.table.findChildren(QLabel, "managerShopAvatar")]
                if not any("店铺头像" in tip for tip in tooltips) or not any("平台头像" in tip for tip in tooltips):
                    raise RuntimeError("shop manager did not show both avatar sources")
                window.grab().save(str(output / "integrated-shop-avatar-sources-preview.png"))
            manager.refresh_sessions()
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
            resize_preview_window(880, 600)
            app.processEvents()
            table.scrollToBottom()
            app.processEvents()
            last_row = table.rowCount() - 1
            panel = table.cellWidget(last_row, 1)
            viewport = table.viewport()
            for name in ("compact-shop-settings", "compact-shop-strategy", "compact-shop-delete"):
                button = panel.findChild(QPushButton, name)
                if button is None or not button.isVisible():
                    raise RuntimeError(f"Shop manager action is unavailable: {name}")
                bounds = button.rect().translated(button.mapTo(viewport, QPoint()))
                if not viewport.rect().contains(bounds):
                    raise RuntimeError(f"Shop manager action clipped at minimum window: {name}")
            window.grab().save(str(output / "integrated-shop-manager-preview-minimum.png"))
            manager = window.reception_shop_manager_view
            settings = window.reception_shop_settings_view
            strategy = window.reception_strategy_editor_view
            sid = second["session_id"]
            target_row = next(row for row in range(table.rowCount())
                              if table.item(row, 0).data(Qt.ItemDataRole.UserRole) == sid)
            for route, action, page, selected_scope in (
                    ("shop_settings", "compact-shop-settings", settings, lambda: settings.shop_combo.currentData()),
                    ("shop_strategy", "compact-shop-strategy", strategy, lambda: strategy._list_shop_scope)):
                row_panel = table.cellWidget(target_row, 1)
                row_panel.findChild(QPushButton, action).click()
                app.processEvents()
                if (window.stackedWidget.currentWidget() is not page
                        or selected_scope() != ("pinduoduo", "demo-target-shop")):
                    raise RuntimeError(f"Shop row did not open the correct shop: {route}")
                if page is settings:
                    shop_scroll = settings.settings_scroll
                    shop_scroll.verticalScrollBar().setValue(0)
                    app.processEvents()
                    viewport = shop_scroll.viewport()
                    button = settings.setup_button
                    bounds = button.rect().translated(button.mapTo(viewport, QPoint()))
                    if not (button.isEnabled() and viewport.rect().contains(bounds)):
                        raise RuntimeError("Shop setup entry is clipped at the minimum window")
                    window.grab().save(str(output / "integrated-shop-setup-entry-minimum.png"))
                window._page_return_button.click()
                app.processEvents()
                if window.stackedWidget.currentWidget() is not manager or window.open_tool(route):
                    raise RuntimeError(f"Shop row target remained active after returning: {route}")
            strategy.clear_shop_filter()
            scroll.setValue(scroll.minimum())
            window.resize(1480, 768)
            choose_ai_page(window.reception_strategy_editor_view)
            window.reception_strategy_editor_view.rule_list.setCurrentRow(0)
            QTimer.singleShot(900, capture_rules)

        def capture_compact():
            stage("capture_compact")
            window.grab().save(str(output / "integrated-workbench-preview-compact.png"))
            if "--shell-only" in sys.argv:
                sid = first["session_id"]
                browser = native.browsers[sid]
                blocked = {"phase": "BLOCKED", "reason": "LOGIN_REQUIRED", "enabled": False, "ready": False}
                stopped = {"phase": "PAUSED", "reason": "EXPLICIT_PAUSE", "enabled": False, "ready": False}
                fleet = Mock()
                fleet.store_metadata.side_effect = lambda shop: blocked if shop == sid else stopped
                fleet.metadata.return_value = {"total": 2, "ready": 0, "preparing": 0,
                                               "reconnecting": 0, "source_ready": 0}
                with (patch.object(native, "fleet", fleet),
                      patch.object(browser, "current_route_kind", "login"),
                      patch.dict(native.page_states, {sid: ("ready", "")}),
                      patch.dict(native.account_states, {sid: "unverified"})):
                    window.resize(1480, 768)
                    window.titleBar._refresh_banner(0, 2, waiting_login=1)
                    window.titleBar._status_banner.click()
                    manager = window.reception_shop_manager_view
                    app.processEvents()
                    table = manager.table
                    if (window.stackedWidget.currentWidget() is not manager
                            or manager.status_filter.currentData() != "reception_attention"
                            or table.rowCount() != 1 or "读取失败" in manager.status_label.text()
                            or table.item(0, 7).text() != "双击打开平台登录页"):
                        hint = table.item(0, 7).text() if table.rowCount() else ""
                        raise RuntimeError(f"Duty banner verification failed: filter={manager.status_filter.currentData()}, "
                                           f"rows={table.rowCount()}, hint={hint!r}")
                    if not window.grab().save(str(output / "integrated-duty-login-attention.png")):
                        raise RuntimeError("Login attention screenshot could not be written")
                window.switchTo(native)
                resize_preview_window(880, 600)
                app.processEvents()
                shop_search = native.search
                hint = shop_search.placeholderText()
                if (not hint or not shop_search.isVisible()
                        or shop_search.fontMetrics().horizontalAdvance(hint)
                        + shop_search.textMargins().left() + 16 > shop_search.width()):
                    raise RuntimeError(f"Compact shop search hint does not fit: {hint!r}")
                if not window.grab().save(str(output / "integrated-shop-search-minimum.png")):
                    raise RuntimeError("Compact shop search screenshot could not be written")
                shop_search.setText("missing-preview-shop")
                app.processEvents()
                if native.shop_list.count() or not native.shop_search_empty.isVisible():
                    raise RuntimeError("Compact shop search did not show the empty state")
                shop_search.clear()
                app.processEvents()
                if not native.shop_list.count() or native.shop_search_empty.isVisible():
                    raise RuntimeError("Clearing search did not restore the sidebar")
                sessions_before = registry.path.read_bytes()
                native._show_add_shop_sidebar()
                app.processEvents()
                if registry.path.read_bytes() != sessions_before:
                    raise RuntimeError("Opening the shop chooser altered the shop registry")
                if not window.grab().save(str(output / "integrated-add-shop-sidebar-minimum.png")):
                    raise RuntimeError("Shop chooser screenshot could not be written")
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
                    "sizes": [[1480, 768], [960, 600], [880, 600]],
                }, indent=2), encoding="utf-8")
                window.close()
                app.quit()
                return
            window.titleBar.findChild(QPushButton, "shell-shortcut-ai_management").click()
            if window.stackedWidget.currentWidget() is not window.reception_shop_manager_view:
                raise RuntimeError("AI configuration shortcut did not open shop management")
            window.resize(1480, 768)
            QTimer.singleShot(900, capture_shops)

        def capture():
            stage("capture_reception")
            window.grab().save(str(output / "integrated-workbench-preview.png"))
            native.ai_button.setChecked(False)
            window.resize(960, 600)
            QTimer.singleShot(100, capture_compact)

        QTimer.singleShot(400, capture)
        result = app.exec()
        stage("event_loop_finished")
        # Explicitly release the QWidget tree while QApplication still exists.
        # Callback closures retain `window`/`native` after main returns; relying
        # on Python finalization can destroy QApplication before those widgets.
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        stage("widgets_released")
    if result:
        raise SystemExit(result)
    print(json.dumps({"preview": "rendered", "platform_actions": 0}), flush=True)


if __name__ == "__main__":
    main()
