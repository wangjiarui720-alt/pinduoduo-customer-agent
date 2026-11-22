# -*- coding: utf-8 -*-
"""内容导入页（三模块精简版 · 模块二）。

从 0 到 1 只需要一步：把聊天记录导出文件或任意问答文本导入，系统自动
提取问答对、过质量门禁后入库。入库内容就是 AI 回复时检索注入的案例库，
导入完成即可被 AI 直接调用，无需再手工整理。

原「AI产品学习」多页签（商品知识同步/场景知识/策略绑定）已随模块精简
删除；页面只保留与本模块强相关的两件事：
1. 导入：选择文件 → 预览提取结果 → 写入知识库；
2. 管理：查看/停用/删除当前店铺已入库的案例。
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QHBoxLayout,
                             QHeaderView, QLabel, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)
from qfluentwidgets import (CaptionLabel, ComboBox, InfoBar, InfoBarPosition,
                            PrimaryPushButton, PushButton, StrongBodyLabel)
from sqlalchemy import select

from core.content_import import import_file
from database.knowledge_service import KnowledgeService
from database.models import Shop
from utils.logger_loguru import get_logger

_FILE_FILTER = "文本或表格 (*.txt *.csv *.tsv *.log *.md);;所有文件 (*.*)"


class KnowledgeUI(QFrame):
    """内容导入与案例管理（原知识库页的精简形态）。"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setObjectName("内容导入")
        self.logger = get_logger("ContentImportUI")
        self.knowledge_service = KnowledgeService()
        self._pending_path: str | None = None
        self._shops: list = []
        self._shop_load_error = False
        self.setup_ui()
        self.load_shops()

    # ---------- 布局 ----------
    def setup_ui(self):
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(12)

        title = StrongBodyLabel("内容导入")
        main.addWidget(title)
        desc = CaptionLabel(
            "导入聊天记录导出文件或问答文本，自动提取问答对并按学习口径入库；"
            "入库的案例会被 AI 直接检索用于回复。")
        desc.setWordWrap(True)
        main.addWidget(desc)

        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("店铺:"))
        self.shop_combo = ComboBox()
        self.shop_combo.setMinimumWidth(220)
        self.shop_combo.currentIndexChanged.connect(self.on_shop_changed)
        toolbar.addWidget(self.shop_combo)
        self.pick_btn = PushButton("选择文件")
        self.pick_btn.clicked.connect(self.choose_file)
        toolbar.addWidget(self.pick_btn)
        self.import_btn = PrimaryPushButton("写入知识库")
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(self.do_import)
        toolbar.addWidget(self.import_btn)
        self.refresh_btn = PushButton("刷新案例")
        self.refresh_btn.clicked.connect(self.load_cases)
        toolbar.addWidget(self.refresh_btn)
        toolbar.addStretch()
        main.addLayout(toolbar)

        self.status = CaptionLabel("")
        self.status.setWordWrap(True)
        main.addWidget(self.status)

        self.preview_table = QTableWidget(0, 2)
        self.preview_table.setHorizontalHeaderLabels(["提取的问句", "对应回答"])
        self.preview_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.preview_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.preview_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.preview_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        main.addWidget(self.preview_table, 2)

        case_bar = QHBoxLayout()
        case_bar.addWidget(QLabel("已入库案例:"))
        self.toggle_btn = PushButton("启用/停用")
        self.toggle_btn.clicked.connect(self.toggle_selected_case)
        case_bar.addWidget(self.toggle_btn)
        self.delete_btn = PushButton("删除")
        self.delete_btn.clicked.connect(self.delete_selected_case)
        case_bar.addWidget(self.delete_btn)
        case_bar.addStretch()
        self.case_count = CaptionLabel("")
        case_bar.addWidget(self.case_count)
        main.addLayout(case_bar)

        self.case_table = QTableWidget(0, 3)
        self.case_table.setHorizontalHeaderLabels(["标题", "内容", "状态"])
        self.case_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.case_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.case_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.case_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.case_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.case_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        main.addWidget(self.case_table, 3)

    # ---------- 店铺 ----------
    def load_shops(self) -> bool:
        try:
            with self.knowledge_service.get_session() as session:
                shops = list(session.scalars(select(Shop).order_by(Shop.id)))
            self._shops = shops
            blocked = self.shop_combo.blockSignals(True)
            try:
                self.shop_combo.clear()
                for shop in shops:
                    label = f"{shop.shop_name or shop.shop_id}"
                    self.shop_combo.addItem(label, userData=shop.id)
            finally:
                self.shop_combo.blockSignals(blocked)
            self._shop_load_error = False
            self.shop_combo.setEnabled(bool(shops))
            self.pick_btn.setEnabled(bool(shops))
            self.refresh_btn.setEnabled(bool(shops))
            if not shops:
                self.status.setText("暂无店铺，请先在「店铺管理」添加并登录店铺。")
                self.case_table.setRowCount(0)
            else:
                self.shop_combo.setCurrentIndex(0)
                self.load_cases()
            return True
        except Exception as exc:
            self._shop_load_error = True
            self.logger.error(f"读取店铺失败: {exc}")
            self.shop_combo.setEnabled(False)
            self.pick_btn.setEnabled(False)
            self.refresh_btn.setEnabled(False)
            self.status.setText("店铺列表读取失败，请检查数据库后重试。")
            return False

    def current_shop_db_id(self) -> int | None:
        value = self.shop_combo.currentData()
        return int(value) if value is not None else None

    def on_shop_changed(self):
        self._pending_path = None
        self.preview_table.setRowCount(0)
        self.import_btn.setEnabled(False)
        self.status.clear()
        self.load_cases()

    # ---------- 导入 ----------
    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择聊天记录或问答文件", "", _FILE_FILTER)
        if not path:
            return
        self._pending_path = path
        try:
            from core.content_import import _parse_file  # 预览与导入共用同一解析
            parsed = _parse_file(path)
        except Exception as exc:
            self.logger.error(f"解析文件失败: {exc}")
            InfoBar.error(title="解析失败", content=str(exc), parent=self,
                          position=InfoBarPosition.TOP, duration=4000)
            return
        self.preview_table.setRowCount(0)
        for pair in parsed.pairs[:200]:
            row = self.preview_table.rowCount()
            self.preview_table.insertRow(row)
            self.preview_table.setItem(row, 0, QTableWidgetItem(pair["title"]))
            content = str(pair["content"]).replace("\n", " ")
            self.preview_table.setItem(row, 1, QTableWidgetItem(content[:200]))
        self.import_btn.setEnabled(bool(parsed.pairs))
        rejected = sum(parsed.rejected.values())
        self.status.setText(
            f"{Path(path).name}：提取 {len(parsed.pairs)} 组问答"
            + (f"，质量拦截 {rejected} 条" if rejected else "")
            + (f"（预览前 200 组）" if len(parsed.pairs) > 200 else "")
            + "。确认无误后点「写入知识库」。")

    def do_import(self):
        shop_id = self.current_shop_db_id()
        if shop_id is None or not self._pending_path:
            return
        self.import_btn.setEnabled(False)
        try:
            report = import_file(self._pending_path, shop_id, self.knowledge_service)
        except Exception as exc:
            self.import_btn.setEnabled(True)
            self.logger.error(f"导入失败: {exc}")
            InfoBar.error(title="导入失败", content=str(exc), parent=self,
                          position=InfoBarPosition.TOP, duration=5000)
            return
        self.status.setText(report.summary())
        self.logger.info(f"内容导入完成: {report.summary()}")
        InfoBar.success(title="导入完成", content=report.summary(), parent=self,
                        position=InfoBarPosition.TOP, duration=4000)
        self._pending_path = None
        self.load_cases()

    # ---------- 案例管理 ----------
    def load_cases(self):
        shop_id = self.current_shop_db_id()
        self.case_table.setRowCount(0)
        if shop_id is None or self._shop_load_error:
            self.case_count.setText("")
            return
        try:
            cases = self.knowledge_service.list_customer_service_with_disabled(shop_id)
        except Exception as exc:
            self.logger.error(f"读取案例失败: {exc}")
            self.case_count.setText("案例读取失败")
            return
        for case in cases[:500]:
            row = self.case_table.rowCount()
            self.case_table.insertRow(row)
            title_item = QTableWidgetItem(case.title or "")
            title_item.setData(Qt.ItemDataRole.UserRole, case.id)
            self.case_table.setItem(row, 0, title_item)
            content = str(case.content or "").replace("\n", " ")
            self.case_table.setItem(row, 1, QTableWidgetItem(content[:200]))
            self.case_table.setItem(row, 2, QTableWidgetItem("启用" if case.enabled else "已停用"))
        enabled = sum(1 for c in cases if c.enabled)
        self.case_count.setText(f"共 {len(cases)} 条（启用 {enabled}）")

    def _selected_case_id(self) -> int | None:
        row = self.case_table.currentRow()
        if row < 0:
            return None
        item = self.case_table.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def toggle_selected_case(self):
        case_id = self._selected_case_id()
        if case_id is None:
            return
        try:
            case = self.knowledge_service.get_customer_service_by_id(case_id)
            if case is None:
                return
            self.knowledge_service.update_customer_service(case_id, enabled=not case.enabled)
        except Exception as exc:
            self.logger.error(f"切换案例状态失败: {exc}")
            return
        self.load_cases()

    def delete_selected_case(self):
        case_id = self._selected_case_id()
        if case_id is None:
            return
        try:
            self.knowledge_service.delete_customer_service(case_id)
        except Exception as exc:
            self.logger.error(f"删除案例失败: {exc}")
            return
        self.load_cases()

    # ---------- 关闭保护接口 ----------
    def _sync_is_busy(self) -> bool:
        # 导入为同步短任务（单文件上限 10MB/2000 对），无后台线程可关。
        return False

    def showEvent(self, event):
        super().showEvent(event)
        if self._shop_load_error:
            self.load_shops()
