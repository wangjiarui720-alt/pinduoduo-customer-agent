# -*- coding: utf-8 -*-
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")
ui_path = root / "ui" / "chat_learning_ui.py"
content = '''# -*- coding: utf-8 -*-
"""聊天记录自动收集与学习页面。"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QWidget, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox, QLabel
from PyQt6.QtGui import QFont
from qfluentwidgets import SubtitleLabel, CaptionLabel, PrimaryPushButton, PushButton, ComboBox, InfoBar, InfoBarPosition
from utils.logger_loguru import get_logger
from database.chat_record_service import ChatRecordService
from database.knowledge_service import KnowledgeService
from database.db_manager import db_manager
from database.models import Shop
from sqlalchemy import select


class ChatLearningUI(QFrame):
    """聊天学习页面。"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.logger = get_logger("ChatLearningUI")
        self.service = ChatRecordService()
        self.knowledge_service = KnowledgeService()
        self.current_shop_key = None
        self.setup_ui()
        self.load_shops()

    def setup_ui(self):
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(14)

        title = SubtitleLabel("聊天学习")
        title.setFont(QFont("Microsoft YaHei", 18, QFont.Weight.Bold))
        main.addWidget(title)

        desc = CaptionLabel("自动收集买家与AI回复，并可将连续问答一键学习到知识库。")
        main.addWidget(desc)

        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("店铺:"))
        self.shop_combo = ComboBox()
        self.shop_combo.setMinimumWidth(220)
        self.shop_combo.currentIndexChanged.connect(self.on_shop_changed)
        toolbar.addWidget(self.shop_combo)

        self.refresh_btn = PushButton("刷新")
        self.learn_btn = PrimaryPushButton("从记录学习")
        self.clear_btn = PushButton("清空当前店铺记录")
        toolbar.addWidget(self.refresh_btn)
        toolbar.addWidget(self.learn_btn)
        toolbar.addStretch()
        toolbar.addWidget(self.clear_btn)
        main.addLayout(toolbar)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["时间", "店铺", "买家ID", "角色", "内容", "已学习"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        main.addWidget(self.table, 1)

        self.refresh_btn.clicked.connect(self.load_records)
        self.learn_btn.clicked.connect(self.learn_from_records)
        self.clear_btn.clicked.connect(self.clear_records)

    def load_shops(self):
        try:
            self.shop_combo.blockSignals(True)
            self.shop_combo.clear()
            shops = self.service.get_shop_keys()
            self.shop_combo.addItem("全部店铺", None)
            for key, name in shops:
                label = name or key
                self.shop_combo.addItem(label, key)
            self.shop_combo.blockSignals(False)
            if shops:
                self.shop_combo.setCurrentIndex(1)
                self.current_shop_key = self.shop_combo.currentData()
            else:
                self.current_shop_key = None
            self.load_records()
        except Exception as e:
            self.logger.error(f"加载店铺失败: {e}")

    def on_shop_changed(self):
        self.current_shop_key = self.shop_combo.currentData()
        self.load_records()

    def load_records(self):
        try:
            records = self.service.list_records(limit=1000, shop_key=self.current_shop_key)
            self.table.setRowCount(0)
            for record in records:
                row = self.table.rowCount()
                self.table.insertRow(row)
                self.table.setItem(row, 0, QTableWidgetItem(record.created_at.strftime("%Y-%m-%d %H:%M:%S")))
                self.table.setItem(row, 1, QTableWidgetItem(record.shop_name or record.shop_key))
                self.table.setItem(row, 2, QTableWidgetItem(record.customer_uid or ""))
                role_text = "买家" if record.role == "customer" else ("AI客服" if record.role == "assistant" else "人工")
                self.table.setItem(row, 3, QTableWidgetItem(role_text))
                self.table.setItem(row, 4, QTableWidgetItem(record.content))
                self.table.setItem(row, 5, QTableWidgetItem("是" if record.is_learned else "否"))
        except Exception as e:
            self.logger.error(f"加载聊天记录失败: {e}")

    def learn_from_records(self):
        if not self.current_shop_key:
            InfoBar.warning(title="提示", content="请先选择店铺", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, parent=self)
            return
        try:
            pairs = self.service.get_learnable_pairs(self.current_shop_key)
            if not pairs:
                InfoBar.info(title="提示", content="当前没有可学习的连续问答", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, parent=self)
                return
            shop = self._find_shop_by_platform_id(self.current_shop_key)
            if not shop:
                QMessageBox.warning(self, "提示", "没有找到对应的店铺，请先在账号管理添加店铺。")
                return
            rows = []
            for pair in pairs:
                question = pair["question"]
                if len(question) > 120:
                    question = question[:120]
                rows.append({
                    "title": question,
                    "content": pair["answer"],
                    "tags": "聊天学习",
                })
                if len(rows) >= 50:
                    break
            success, skipped = self.knowledge_service.batch_import_customer_service(shop.id, rows)
            learned_ids = []
            for pair in pairs[:len(rows)]:
                learned_ids.extend(pair["record_ids"])
            self.service.mark_learned(learned_ids)
            QMessageBox.information(self, "完成", f"已学习 {success} 条，跳过 {skipped} 条。")
            self.load_records()
        except Exception as e:
            self.logger.error(f"聊天学习失败: {e}")
            QMessageBox.critical(self, "错误", f"聊天学习失败：{e}")

    def _find_shop_by_platform_id(self, platform_shop_id):
        try:
            with self.knowledge_service.get_session() as session:
                shops = list(session.scalars(select(Shop).order_by(Shop.id)))
            for shop in shops:
                if str(shop.shop_id) == str(platform_shop_id):
                    return shop
            return shops[0] if shops else None
        except Exception as e:
            self.logger.error(f"查找店铺失败: {e}")
            return None

    def clear_records(self):
        if not self.current_shop_key:
            return
        reply = QMessageBox.question(self, "确认清空", "确定清空当前店铺的聊天记录吗？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        count = self.service.clear_records(self.current_shop_key)
        QMessageBox.information(self, "完成", f"已清空 {count} 条聊天记录。")
        self.load_records()
'''
ui_path.write_text(content, encoding="utf-8")
print("created chat_learning_ui.py")