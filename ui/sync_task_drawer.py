"""商品知识同步任务进度抽屉（OneDesk productlearncontrol TaskDrawer 对齐）。

OneDesk 文案：任务进度 / 任务进度列表 / 进度 / 类型 / 状态 / 加载中；
列：店铺名称 / 平台 / 进度 / 类型 / 状态 / 创建时间。
数据源：ProductSyncTaskStore（B-31 持久化任务流水，重启可追踪）。

进度/类型映射：
- 类型：include_existing=True → 全量同步，否则 增量同步；
- 状态：queued/running→进行中，succeeded→已完成，failed→失败，
  cancelled→已取消，interrupted→已中断（与应用重启恢复语义一致）。
"""
from __future__ import annotations

from typing import Callable, Dict, Optional, Tuple

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView, QDialog, QHeaderView, QHBoxLayout, QLabel,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from database.product_sync_tasks import ACTIVE_STATUSES, ProductSyncTaskStore
from ui.theme import TOKENS

# 状态文案 -> 文本色（统一走 theme TOKENS）
STATUS_TEXT = {
    "queued": "进行中",
    "running": "进行中",
    "succeeded": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "interrupted": "已中断",
}
STATUS_COLOR = {
    "queued": TOKENS.blue,
    "running": TOKENS.blue,
    "succeeded": TOKENS.success,
    "failed": TOKENS.danger,
    "cancelled": TOKENS.muted,
    "interrupted": TOKENS.pending,
}

_COLUMNS = ("店铺名称", "平台", "进度", "类型", "状态", "创建时间")


class SyncTaskDrawer(QDialog):
    """右侧任务进度抽屉：展示商品知识同步任务流水，运行中自动刷新。"""

    def __init__(self, parent: Optional[QWidget] = None,
                 shop_lookup: Optional[Callable[[], Dict[int, Tuple[str, str]]]] = None,
                 store: Optional[ProductSyncTaskStore] = None):
        super().__init__(parent)
        self.setWindowTitle("任务进度")
        self.setObjectName("syncTaskDrawer")
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.resize(640, 460)
        self._shop_lookup = shop_lookup
        self._store = store or ProductSyncTaskStore()
        self._active_count = 0
        self._build_ui()

        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._auto_refresh)

    # ---------- UI ----------

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        self._title = QLabel("任务进度列表")
        self._title.setStyleSheet(
            f"font-size:14px;font-weight:600;color:{TOKENS.text};border:none;")
        header.addWidget(self._title)
        header.addStretch(1)
        self._summary_label = QLabel("")
        self._summary_label.setStyleSheet(
            f"font-size:12px;color:{TOKENS.muted};border:none;")
        header.addWidget(self._summary_label)
        layout.addLayout(header)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header_view.setStretchLastSection(False)
        header_view.setHighlightSections(False)
        self.table.setColumnWidth(0, 170)
        self.table.setColumnWidth(1, 80)
        self.table.setColumnWidth(2, 100)
        self.table.setColumnWidth(3, 90)
        self.table.setColumnWidth(4, 80)
        self.table.setColumnWidth(5, 150)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setStyleSheet(
            f"QTableWidget {{ background:{TOKENS.panel}; border:1px solid {TOKENS.border};"
            f" border-radius:8px; gridline-color:transparent; font-size:13px; color:{TOKENS.text}; }}"
            f" QTableWidget::item {{ padding:0 8px; border-bottom:1px solid {TOKENS.mist}; }}"
            f" QTableWidget::item:selected {{ background:{TOKENS.mist_blue}; color:{TOKENS.text}; }}"
            f" QHeaderView::section {{ background:{TOKENS.mist}; color:{TOKENS.muted};"
            f" border:none; border-bottom:1px solid {TOKENS.border}; height:36px;"
            f" font-size:12px; font-weight:600; padding:0 8px; }}")
        layout.addWidget(self.table, 1)

        self._empty_label = QLabel("暂无任务记录，获取商品后此处展示同步进度")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setStyleSheet(
            f"font-size:13px;color:{TOKENS.subtle};border:none;")
        layout.addWidget(self._empty_label)

    # ---------- 数据 ----------

    def load_tasks(self, limit: int = 50):
        """加载任务流水并填充表格（新任务在前）。"""
        try:
            records = self._store.list_tasks(limit)
        except Exception:
            records = []
        shops = {}
        if self._shop_lookup is not None:
            try:
                shops = dict(self._shop_lookup()) or {}
            except Exception:
                shops = {}

        self.table.setRowCount(0)
        self.table.setRowCount(len(records))
        self._active_count = 0
        for row, record in enumerate(records):
            status = str(record.get("status", ""))
            if status in ACTIVE_STATUSES:
                self._active_count += 1
            shop_name, platform = shops.get(
                int(record.get("shop_db_id", 0) or 0), ("", ""))
            self._set_cell(row, 0, shop_name or f"店铺 {record.get('shop_db_id', '?')}")
            self._set_cell(row, 1, platform or "—")
            current, total = int(record.get("current", 0) or 0), int(record.get("total", 0) or 0)
            if total > 0:
                progress_text = f"{current}/{total}"
            elif status in ACTIVE_STATUSES:
                progress_text = "准备中"
            else:
                progress_text = "—"
            item = self._set_cell(row, 2, progress_text)
            if item is not None:
                item.setToolTip(
                    f"成功 {record.get('success', 0)} · 失败 {record.get('failed', 0)}"
                    + (f"\n当前商品：{record.get('current_goods_name')}"
                       if record.get("current_goods_name") else "")
                    + (f"\n{record.get('last_error')}" if record.get("last_error") else ""))
            self._set_cell(row, 3, "全量同步" if record.get("include_existing") else "增量同步")
            status_item = self._set_cell(row, 4, STATUS_TEXT.get(status, status or "—"))
            if status_item is not None and status in STATUS_COLOR:
                status_item.setForeground(Qt.GlobalColor.transparent)
                status_item.setData(Qt.ItemDataRole.ForegroundRole, STATUS_COLOR[status])
            self._set_cell(row, 5, str(record.get("created_at", "") or "—"))

        has_records = bool(records)
        self.table.setVisible(has_records)
        self._empty_label.setVisible(not has_records)
        running = f"，进行中 {self._active_count}" if self._active_count else ""
        self._summary_label.setText(f"共 {len(records)} 条{running}" if has_records else "")
        if self._active_count and not self._timer.isActive():
            self._timer.start()
        elif not self._active_count and self._timer.isActive():
            self._timer.stop()

    def _auto_refresh(self):
        if self.isVisible():
            self.load_tasks()

    def _set_cell(self, row: int, column: int, text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.table.setItem(row, column, item)
        return item

    # ---------- 位置 ----------

    def showEvent(self, event):
        super().showEvent(event)
        # 贴主窗口右缘，模拟 OneDesk 的右侧任务抽屉。
        parent_widget = self.parentWidget()
        window = parent_widget.window() if parent_widget else None
        if window is not None:
            geo = window.geometry()
            x = geo.x() + geo.width() - self.width() - 24
            y = geo.y() + 120
            self.move(max(0, x), max(0, y))
