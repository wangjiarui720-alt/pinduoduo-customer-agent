# -*- coding: utf-8 -*-
"""Embedded, bounded runtime log panel for the customer-service workbench."""

from __future__ import annotations

import csv
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Lock

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QTableView, QVBoxLayout, QWidget
from qfluentwidgets import ComboBox, LineEdit, PushButton

from utils.logger_loguru import logger


@dataclass(frozen=True)
class RuntimeLog:
    time: str
    level: str
    source: str
    message: str


class RuntimeLogModel(QAbstractTableModel):
    HEADERS = ("时间", "级别", "来源", "消息")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[RuntimeLog] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.items):
            return None
        item = self.items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return (item.time, item.level, item.source, item.message)[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return item.message
        if role == Qt.ItemDataRole.ForegroundRole and index.column() == 1:
            return {
                "WARNING": QColor("#A16A19"),
                "ERROR": QColor("#9A6414"),
                "CRITICAL": QColor("#9A6414"),
                "DEBUG": QColor("#7A8594"),
            }.get(item.level, QColor("#354457"))
        return None

    def replace(self, items: list[RuntimeLog]) -> None:
        self.beginResetModel()
        self.items = items
        self.endResetModel()


class LogUI(QFrame):
    """Single in-app log viewer. Loguru workers append to a bounded queue; Qt drains in batches."""

    MAX_LOGS = 3000
    MAX_VISIBLE = 1000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("log-ui")
        self._pending = deque(maxlen=4000)
        self._pending_lock = Lock()
        self._logs = deque(maxlen=self.MAX_LOGS)
        self._paused = False
        self._dirty = False
        self._sink_id = None
        self._setup_ui()
        self._sink_id = logger.add(self._sink, level="DEBUG", catch=True)
        self.destroyed.connect(lambda: self._detach_sink())
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(250)
        self._flush_timer.timeout.connect(self._flush)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(250)
        self._filter_timer.timeout.connect(self._render)

    def _setup_ui(self):
        self.setFont(QFont("Microsoft YaHei UI", 10))
        self.setStyleSheet("""
            QFrame#log-ui { background: rgba(255,255,255,0.90); border: 1px solid #D8E6F7; border-radius: 14px; }
            QTableView { background: #FFFFFF; alternate-background-color: #F6FAFF;
                         border: 0; color: #243B63; selection-background-color: #E7F1FF;
                         selection-color: #182536; gridline-color: transparent; }
            QHeaderView::section { background: #F1F7FF; color: #60708F; border: 0;
                                   border-bottom: 1px solid #DCE9F8; padding: 7px 10px; }
            QLabel#log-title { color: #102A56; font-size:14px; font-weight: 700; }
            QLabel#log-count { color: #66758A; font-size: 12px; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)
        self._log_root = root
        self._log_tight = False

        heading = QHBoxLayout()
        heading.setSpacing(8)
        title = QLabel("运行日志")
        title.setObjectName("log-title")
        self.count_label = QLabel("等待日志")
        self.count_label.setObjectName("log-count")
        self.level_combo = ComboBox(self)
        self.level_combo.addItems(["全部", "INFO", "WARNING", "ERROR", "DEBUG", "CRITICAL"])
        self.level_combo.setFixedWidth(112)
        self.search_edit = LineEdit(self)
        self.search_edit.setPlaceholderText("搜索日志")
        self.search_edit.setMaximumWidth(230)
        self.pause_btn = PushButton("暂停", self)
        self.clear_btn = PushButton("清空", self)
        self.export_btn = PushButton("导出", self)
        self.export_btn.setToolTip("导出当前列表中的日志记录。")
        for button in (self.pause_btn, self.clear_btn, self.export_btn):
            button.setFixedWidth(64)
        heading.addWidget(title)
        heading.addWidget(self.count_label)
        heading.addStretch(1)
        root.addLayout(heading)

        filter_row = QWidget(self)
        filters = QHBoxLayout(filter_row)
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(8)
        filters.addWidget(self.level_combo)
        filters.addWidget(self.search_edit, 1)
        root.addWidget(filter_row)

        self._log_filters = filters
        self._log_action_row = QWidget(self)
        actions = QHBoxLayout(self._log_action_row)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addWidget(self.pause_btn)
        actions.addWidget(self.clear_btn)
        actions.addWidget(self.export_btn)
        actions.addStretch(1)
        self._log_actions = actions
        self._log_actions_inline = False
        root.addWidget(self._log_action_row)

        self.table = QTableView(self)
        self.model = RuntimeLogModel(self)
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(29)
        # QTableView 的 minimumSizeHint 按字体度量估算约两行高（windows 下
        # ~69px），会把 190px 紧凑面板的表格挤到不足一行。显式下限放行
        # 布局压缩，stretch 因子保证正常高度下仍占满剩余空间。
        self.table.setMinimumHeight(0)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 170)
        self.table.setColumnWidth(1, 86)
        self.table.setColumnWidth(2, 180)
        root.addWidget(self.table, 1)

        self.level_combo.currentTextChanged.connect(self._schedule_render)
        self.search_edit.textChanged.connect(self._schedule_render)
        self.pause_btn.clicked.connect(self._toggle_pause)
        self.clear_btn.clicked.connect(self._clear)
        self.export_btn.clicked.connect(self._export)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "_log_actions_inline"):
            return
        tight = event.size().height() <= 230
        if tight != self._log_tight:
            self._log_tight = tight
            if tight:
                self._log_root.setContentsMargins(12, 6, 12, 6)
                # windows 下 YaHei 度量把表头 QSS section 撑到 ~38px，190px
                # 紧凑预算里表格只剩不足一行；紧凑态锁 24px 表头保证
                # 至少完整一行日志。
                self.table.horizontalHeader().setFixedHeight(24)
            else:
                self._log_root.setContentsMargins(16, 12, 16, 12)
                self.table.horizontalHeader().setMinimumHeight(0)
                self.table.horizontalHeader().setMaximumHeight(16777215)
            self._log_root.setSpacing(6 if tight else 10)
        inline = event.size().width() >= 480
        if inline == self._log_actions_inline:
            return
        self._log_actions_inline = inline
        target = self._log_filters if inline else self._log_actions
        for button in (self.pause_btn, self.clear_btn, self.export_btn):
            if inline:
                target.addWidget(button)
            else:
                target.insertWidget(target.count() - 1, button)
        self._log_action_row.setVisible(not inline)

    def _sink(self, message) -> None:
        record = message.record
        item = RuntimeLog(
            time=record["time"].strftime("%Y-%m-%d %H:%M:%S"),
            level=record["level"].name,
            source=str(record["extra"].get("module") or record["name"]),
            message=str(record["message"]),
        )
        with self._pending_lock:
            self._pending.append(item)

    def _flush(self):
        with self._pending_lock:
            if not self._pending:
                return
            batch = list(self._pending)
            self._pending.clear()
        self._logs.extend(batch)
        self._dirty = True
        if self.isVisible() and not self._paused:
            self._render()

    def _schedule_render(self, *_):
        self._filter_timer.start()

    def _render(self):
        if self._paused or not self._dirty and not self.isVisible():
            return
        level = self.level_combo.currentText()
        search = self.search_edit.text().strip().casefold()
        filtered = [item for item in self._logs
                    if (level == "全部" or item.level == level)
                    and (not search or search in f"{item.source} {item.message}".casefold())]
        visible = filtered[-self.MAX_VISIBLE:]
        scroll = self.table.verticalScrollBar()
        old_position = scroll.value()
        following_tail = old_position >= scroll.maximum() and not search
        selected_rows = self.table.selectionModel().selectedRows()
        selected = (self.model.items[selected_rows[0].row()]
                    if len(selected_rows) == 1 and 0 <= selected_rows[0].row() < len(self.model.items)
                    else None)
        self.model.replace(visible)
        if selected is not None:
            row = next((i for i, item in enumerate(visible) if item is selected), None)
            if row is not None:
                self.table.selectRow(row)
        self.count_label.setText(f"{len(filtered)} 条 · 最多保留 {self.MAX_LOGS} 条")
        self._dirty = False
        if filtered and following_tail:
            self.table.scrollToBottom()
        else:
            scroll.setValue(old_position)

    def _toggle_pause(self):
        self._paused = not self._paused
        self.pause_btn.setText("继续" if self._paused else "暂停")
        if not self._paused:
            self._dirty = True
            self._render()

    def _clear(self):
        with self._pending_lock:
            self._pending.clear()
        self._logs.clear()
        self.model.replace([])
        self.count_label.setText("0 条")
        self._dirty = False

    def _export(self):
        records = tuple(self.model.items)
        path, _ = QFileDialog.getSaveFileName(self, "导出运行日志", "runtime_logs.csv", "CSV 文件 (*.csv)")
        if not path:
            return
        try:
            with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(RuntimeLogModel.HEADERS)
                writer.writerows((item.time, item.level, item.source, item.message) for item in records)
        except (OSError, UnicodeError):
            QMessageBox.warning(self, "导出失败", "无法写入日志文件，请检查路径和权限后重试。")

    def showEvent(self, event):
        super().showEvent(event)
        # closeEvent detaches the sink; reopening this same panel must resume
        # receiving logs rather than showing a permanently stale table.
        if self._sink_id is None:
            self._sink_id = logger.add(self._sink, level="DEBUG", catch=True)
        if not self._flush_timer.isActive():
            self._flush_timer.start()
        self._flush()
        if self._dirty:
            self._render()

    def hideEvent(self, event):
        self._flush_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._flush_timer.stop()
        self._detach_sink()
        super().closeEvent(event)

    def _detach_sink(self):
        if self._sink_id is not None:
            logger.remove(self._sink_id)
            self._sink_id = None
