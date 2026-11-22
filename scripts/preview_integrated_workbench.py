"""Render the actual integrated Qt shell with isolated synthetic page fixtures.

No database, browser profile, model or platform is connected. The center fixture
only explains where the unchanged native platform reception page is hosted.

三模块精简版：预览脚本只承载精简后的导航（接待/店铺管理/基础配置/
内容导入/自主学习/设置/会员页），策略编辑器等已下线页面不再出现。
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

from PyQt6.QtCore import Qt, pyqtSignal, QCoreApplication, QEvent
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                             QPlainTextEdit, QVBoxLayout, QWidget)
from core.embedded_sessions import EmbeddedSessionRegistry
from ui.main_ui import MainWindow
from ui.native_reception import NativeReceptionUI, _ShopCard
from ui.reception_shop_manager import ReceptionShopManagerUI
from ui.reception_shop_settings import ReceptionShopSettingsUI


class FixturePage(QFrame):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(name + " · 仅用于导航布局预览"))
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
            QLabel#fixture-banner { background:#FFF3DF; color:#9D651A; padding:12px; }
            QLabel#fixture-heading { color:#263A57; font-weight:600; padding:10px; }
            QLabel#fixture-inbound { background:white; color:#243A53; border-radius:8px; padding:14px; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        banner = QLabel("原生平台接待区域示意 · 全部为演示内容 · 未连接任何账号")
        banner.setObjectName("fixture-banner")
        banner.setWordWrap(True)
        outer.addWidget(banner)
        chat = QWidget()
        chat_layout = QVBoxLayout(chat)
        header = QLabel("示例买家  ·  平台原生会话")
        header.setObjectName("fixture-heading")
        chat_layout.addWidget(header)
        inbound = QLabel("这款商品有现货吗？")
        inbound.setObjectName("fixture-inbound")
        inbound.setWordWrap(True)
        chat_layout.addWidget(inbound, 0, Qt.AlignmentFlag.AlignLeft)
        note = QLabel("正式运行时，此区域由已登录的平台页面直接提供。")
        chat_layout.addWidget(note)
        chat_layout.addStretch()
        editor = QPlainTextEdit()
        editor.setReadOnly(True)
        editor.setPlaceholderText("平台原生回复输入区（本预览不可发送）")
        editor.setMaximumHeight(115)
        chat_layout.addWidget(editor)
        outer.addWidget(chat, 1)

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
            ("monitor_view", "自动回复"), ("knowledge_view", "内容导入"),
            ("chat_learning_view", "自主学习"), ("settingInterface", "设置"),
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
        native = window.native_reception_view
        native.open_session(first["session_id"])
        native.pages.setCurrentWidget(native.browsers[first["session_id"]])
        native.empty.hide()
        window.resize(1480, 768)
        window.show()
        app.processEvents()
        window.grab().save(str(output / "integrated-workbench-preview.png"))
        (output / "integrated-preview.json").write_text(json.dumps(
            {"scope": "actual_qt_shell_and_native_host_with_synthetic_platform_fixture",
             "connected_accounts": 0, "platform_actions": 0, "model_calls": 0,
             "sizes": [[1480, 768], [960, 600]], "preview_only": True}, indent=2),
            encoding="utf-8")
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
    print(json.dumps({"preview": "rendered", "platform_actions": 0}), flush=True)


if __name__ == "__main__":
    main()
