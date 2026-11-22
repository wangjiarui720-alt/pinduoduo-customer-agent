"""Render the real Qt workspace with explicitly synthetic, private-data-free fixtures."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication, QListWidgetItem
from ui.customer_workspace import CustomerWorkspaceUI

app = QApplication.instance() or QApplication([])
QFontDatabase.addApplicationFont(r"C:\Windows\Fonts\msyh.ttc")
QFontDatabase.addApplicationFont(r"C:\Windows\Fonts\msyhbd.ttc")
app.setFont(QFont("Microsoft YaHei", 9))
accounts = [dict(channel_name="pinduoduo", shop_id="demo-a", shop_name="示例服饰店（演示）",
                 user_id="demo-operator", username="示例客服", auto_reply_enabled=False, ai_enabled=False,
                 password="", cookies=None, status=None)]
with patch("database.db_manager.db_manager.get_all_accounts_with_details", return_value=accounts), \
     patch("Channel.pinduoduo.core.pdd_utils.get_pdd_connection_status", return_value=[]), \
     patch.object(CustomerWorkspaceUI, "_load_recent_records", return_value=None):
    workspace = CustomerWorkspaceUI()
    workspace.setStyleSheet(workspace.styleSheet() + "QFrame#客户工作台 {background:#F4F7FC;}")
    workspace.resize(1440, 860)
    workspace._refresh_timer.stop()
    workspace.shop_sidebar.timer.stop()
    workspace.shop_sidebar.list.setCurrentRow(1)
    key = ("demo-a", "示例客户", "demo-conversation")
    records = [SimpleNamespace(id=1, role="customer", content="这件衣服是什么面料？", created_at=datetime.now(),
                    shop_key="demo-a", shop_name="示例服饰店（演示）", customer_uid="示例客户",
                    conversation_id="demo-conversation", source="inbox_pending", inbox_status="RECEIVED", reply_status="")]
    workspace.records_by_customer = {key: records}
    workspace._shop_names = {"demo-a": "示例服饰店（演示）"}
    row = QListWidgetItem("示例客户\n示例服饰店 · 待回复 1 条\n这件衣服是什么面料？")
    row.setData(Qt.ItemDataRole.UserRole, key)
    workspace.conversations_list.clear()
    workspace.conversations_list.addItem(row)
    workspace.conversations_list.setCurrentRow(0)
    workspace.summary_label.setText("界面预览 · 全部为演示数据 · 未连接平台")
    workspace.show()
    app.processEvents()
    workspace.grab().save(str(Path(__file__).resolve().parents[1] / "temp" / "onedesk-rea" / "workspace-preview.png"))
    workspace.resize(1100, 720)
    app.processEvents()
    workspace.grab().save(str(Path(__file__).resolve().parents[1] / "temp" / "onedesk-rea" / "workspace-preview-compact.png"))
    workspace.close()
