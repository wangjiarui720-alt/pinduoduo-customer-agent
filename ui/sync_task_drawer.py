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

from html import escape
from typing import Callable, Dict, Optional, Tuple

from PyQt6.QtCore import Qt, QTimer, QRect, QSize
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QHeaderView, QHBoxLayout, QLabel,
    QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QPushButton,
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


def _drawer_bounds(window: QRect, available: QRect, requested: QSize) -> QRect:
    """Place the drawer near the owner's right edge, inside its screen."""
    width = min(max(1, requested.width()), max(1, available.width()))
    height = min(max(1, requested.height()), max(1, available.height()))
    x = window.x() + window.width() - width - 24
    y = window.y() + 120
    x = max(available.left(), min(x, available.right() - width + 1))
    y = max(available.top(), min(y, available.bottom() - height + 1))
    return QRect(x, y, width, height)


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
        self._last_snapshot = None
        self._has_loaded_records = False
        self._task_limit = 50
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
        self._summary_label.setWordWrap(True)
        self._summary_label.setStyleSheet(
            f"font-size:12px;color:{TOKENS.muted};border:none;")
        header.addWidget(self._summary_label)
        self._refresh_button = QPushButton('刷新')
        self._refresh_button.setToolTip('重新读取本机商品同步任务记录')
        self._refresh_button.clicked.connect(lambda: self.load_tasks())
        header.addWidget(self._refresh_button)
        self._more_button = QPushButton("加载更多")
        self._more_button.setToolTip("加载更早的本机任务记录；不启动或重试同步。")
        self._more_button.clicked.connect(self._load_more)
        self._more_button.hide()
        header.addWidget(self._more_button)
        layout.addLayout(header)
        self._failed_only = QCheckBox('仅显示失败任务')
        self._failed_only.toggled.connect(lambda: self.load_tasks())
        layout.addWidget(self._failed_only)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemActivated.connect(self._show_task_details)
        self.table.setAccessibleDescription('本机商品同步任务。选中任务后按回车查看详情。')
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

        self._empty_label = QLabel("暂无可显示的任务记录；如刚开始同步，请稍后核对")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setStyleSheet(
            f"font-size:13px;color:{TOKENS.subtle};border:none;")
        layout.addWidget(self._empty_label)

    # ---------- 数据 ----------

    def load_tasks(self, limit: Optional[int] = None):
        """加载任务流水并填充表格（新任务在前）。"""
        limit = self._task_limit if limit is None else max(1, int(limit))
        try:
            records = []
            for record in self._store.list_tasks(limit):
                # Validate the snapshot before replacing any visible rows.
                records.append(dict(record,
                    status=str(record.get("status") or ""),
                    shop_db_id=int(record.get("shop_db_id") or 0),
                    current=int(record.get("current") or 0),
                    total=int(record.get("total") or 0)))
        except Exception:
            self._summary_label.setText("任务读取失败，显示上次结果，请稍后重试")
            if self.table.rowCount() == 0:
                self._empty_label.setText("任务读取失败，请稍后重试")
                self._empty_label.show()
            self._last_snapshot = None
            return
        if not records and self._has_loaded_records:
            # The service may also return [] when its task file cannot be read.
            self._summary_label.setText("未读到任务，保留上次结果，请刷新核对")
            self._last_snapshot = None
            return
        self._has_loaded_records = bool(records)
        self._task_limit = limit
        loaded_count = len(records)
        active_count = sum(record.get('status') in ACTIVE_STATUSES for record in records)
        failed_only = self._failed_only.isChecked()
        if failed_only:
            records = [record for record in records if record.get('status') == 'failed']
        shops = {}
        if self._shop_lookup is not None:
            try:
                shops = dict(self._shop_lookup()) or {}
            except Exception:
                shops = {}

        # Avoid resetting selection and scroll on every timer tick.  The store
        # returns copies, but make our own snapshot in case an injected store
        # later mutates its records in place.
        from copy import deepcopy
        snapshot = (deepcopy(records), deepcopy(shops), limit, loaded_count, active_count, failed_only)
        if snapshot == self._last_snapshot:
            return
        self._last_snapshot = snapshot
        selected_rows = self.table.selectionModel().selectedRows(0)
        selected_id = selected_rows[0].data(Qt.ItemDataRole.UserRole) if selected_rows else None
        vertical_scroll = self.table.verticalScrollBar().value()
        horizontal_scroll = self.table.horizontalScrollBar().value()

        self.table.setRowCount(0)
        self.table.setRowCount(len(records))
        self._active_count = active_count
        for row, record in enumerate(records):
            status = str(record.get("status", ""))
            shop_name, platform = shops.get(
                record["shop_db_id"], ("", ""))
            shop_item = self._set_cell(row, 0, shop_name or f"店铺 {record.get('shop_db_id', '?')}")
            shop_item.setData(Qt.ItemDataRole.UserRole, record.get("task_id"))
            self._set_cell(row, 1, platform or "—")
            current, total = record["current"], record["total"]
            if total > 0:
                progress_text = f"{current}/{total}"
            elif status in ACTIVE_STATUSES:
                progress_text = "准备中"
            else:
                progress_text = "—"
            item = self._set_cell(row, 2, progress_text)
            if item is not None:
                details = (
                    f"成功 {record.get('success', 0)} · 失败 {record.get('failed', 0)}"
                    + (f"\n当前商品：{record.get('current_goods_name')}"
                       if record.get("current_goods_name") else "")
                    + (f"\n{record.get('last_error')}" if record.get("last_error") else ""))
                for field, caption in (("started_at", "开始时间"), ("finished_at", "结束记录时间")):
                    if record.get(field):
                        details += f"\n{caption}：{record[field]}"
                item.setToolTip('<qt><span style="white-space:pre-wrap">'
                                + escape(details) + '</span></qt>')
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, details)
            self._set_cell(row, 3, "全量同步" if record.get("include_existing") else "增量同步")
            status_item = self._set_cell(row, 4, STATUS_TEXT.get(status, "待核验"))
            if status_item is not None and status in STATUS_COLOR:
                status_item.setForeground(Qt.GlobalColor.transparent)
                status_item.setData(Qt.ItemDataRole.ForegroundRole, STATUS_COLOR[status])
            self._set_cell(row, 5, str(record.get("created_at", "") or "—"))

        has_records = bool(records)
        self.table.setVisible(has_records)
        self._empty_label.setText('已加载的记录中没有失败任务' if failed_only else
                                  '暂无可显示的任务记录；如刚开始同步，请稍后核对')
        self._empty_label.setVisible(not has_records)
        running = f"，进行中 {self._active_count}" if self._active_count else ""
        if failed_only and loaded_count:
            self._summary_label.setText(f'失败 {len(records)} / 已加载 {loaded_count} 条{running}')
        else:
            self._summary_label.setText(f"显示 {len(records)} 条{running}" if has_records else "")
        self._more_button.setVisible(loaded_count >= limit)
        if selected_id is not None:
            for row in range(self.table.rowCount()):
                if self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == selected_id:
                    self.table.selectRow(row)
                    break
        self.table.verticalScrollBar().setValue(vertical_scroll)
        self.table.horizontalScrollBar().setValue(horizontal_scroll)

    def _auto_refresh(self):
        if self.isVisible():
            self.load_tasks()

    def _show_task_details(self, item):
        row = item.row()
        progress = self.table.item(row, 2)
        if progress is None:
            return
        details = progress.data(Qt.ItemDataRole.AccessibleDescriptionRole)
        if not details:
            return
        shop = self.table.item(row, 0)
        task_id = shop.data(Qt.ItemDataRole.UserRole)
        context = [f'任务编号：{task_id or "—"}']
        for column, label in ((0, '店铺'), (1, '平台'), (3, '同步模式'), (4, '状态'), (5, '创建时间')):
            cell = self.table.item(row, column)
            if cell is not None:
                context.append(f'{label}：{cell.text()}')
        dialog = QDialog(self)
        dialog.setWindowTitle('同步任务详情')
        dialog.resize(440, 260)
        layout = QVBoxLayout(dialog)
        content = QPlainTextEdit(dialog)
        content.setAccessibleName('同步任务详情')
        content.setPlainText('\n'.join(context) + '\n\n' + details)
        content.setReadOnly(True)
        layout.addWidget(content)
        close = QPushButton('关闭', dialog)
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.exec()
        dialog.deleteLater()

    def _load_more(self):
        self.load_tasks(self._task_limit + 50)

    def _set_cell(self, row: int, column: int, text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.table.setItem(row, column, item)
        return item

    # ---------- 位置 ----------

    def showEvent(self, event):
        super().showEvent(event)
        self._timer.start()
        # 贴主窗口右缘，模拟 OneDesk 的右侧任务抽屉。
        parent_widget = self.parentWidget()
        window = parent_widget.window() if parent_widget else None
        if window is not None:
            screen = window.screen()
            if screen is not None:
                frame = self.frameGeometry()
                frame_width = max(0, frame.width() - self.width())
                frame_height = max(0, frame.height() - self.height())
                bounds = _drawer_bounds(window.geometry(), screen.availableGeometry(), frame.size())
                self.resize(max(1, bounds.width() - frame_width),
                            max(1, bounds.height() - frame_height))
                self.move(bounds.topLeft())

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)
