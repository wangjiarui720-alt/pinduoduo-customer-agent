"""Show persistent product sync tasks and learning tasks from the current session."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from html import escape
from typing import Callable, Dict, Optional

from PyQt6 import sip
from PyQt6.QtCore import Qt, QTimer, QRect, QSize, QSignalBlocker
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QGridLayout, QHeaderView, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QPushButton,
)
from qfluentwidgets import FluentIcon, Theme

from core.embedded_sessions import PLATFORMS
from database.product_sync_tasks import ACTIVE_STATUSES, ProductSyncTaskStore
from ui.theme import TOKENS

# 状态文案 -> 文本色（统一走 theme TOKENS）
STATUS_TEXT = {
    "queued": "排队中",
    "running": "进行中",
    "succeeded": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "interrupted": "已中断",
    "unverified": "待核验",
}
STATUS_COLOR = {
    "queued": TOKENS.blue,
    "running": TOKENS.blue,
    "succeeded": TOKENS.success,
    "failed": TOKENS.danger,
    "cancelled": TOKENS.muted,
    "interrupted": TOKENS.pending,
    "unverified": TOKENS.pending,
}

_COLUMNS = ("店铺名称", "平台", "进度", "类型", "状态", "创建时间")
_COMPACT_WIDTH = 540
_PRODUCT_SCOPE_ROLE = Qt.ItemDataRole.UserRole + 1
_TASK_KIND_ROLE = Qt.ItemDataRole.UserRole + 2
_SHOP_NAME_ROLE = Qt.ItemDataRole.UserRole + 3
_KNOWLEDGE_SHOP_ID_ROLE = Qt.ItemDataRole.UserRole + 4
_SHOP_DISPLAY_ROLE = Qt.ItemDataRole.UserRole + 5
_TASK_SHOP_NOTICE_ROLE = Qt.ItemDataRole.UserRole + 6
_PLATFORM_NAMES = {key: spec["name"] for key, spec in PLATFORMS.items()}
_PLATFORM_KEYS = {name.casefold(): key for key, label in _PLATFORM_NAMES.items() for name in (key, label)}
_PLATFORM_KEYS["抖音飞鸽"] = "douyin"


def _task_status_filter(status):
    if status in ACTIVE_STATUSES:
        return "active"
    return status if status in STATUS_TEXT else "unverified"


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
    """Read the sync log and the learning status supplied by the knowledge page."""

    def __init__(self, parent: Optional[QWidget] = None,
                 shop_lookup: Optional[Callable[[], Dict[int, tuple]]] = None,
                 store: Optional[ProductSyncTaskStore] = None,
                 learning_tasks: Optional[Callable[[], list[dict]]] = None,
                 product_knowledge: Optional[Callable[[tuple], Optional[str]]] = None):
        super().__init__(parent)
        self.setWindowTitle("任务进度")
        self.setObjectName("syncTaskDrawer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(f"QDialog#syncTaskDrawer {{ background-color: {TOKENS.panel}; }}")
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.resize(640, 460)
        self._shop_lookup = shop_lookup
        self._store = store or ProductSyncTaskStore()
        self._learning_tasks = learning_tasks
        self._product_knowledge = product_knowledge
        self._sync_records = []
        self._learning_records = []
        self._task_shops = {}
        self._task_shop_notices = {}
        self._sync_shop_summary = ""
        self._task_read_notices = {}
        self._active_count = 0
        self._last_snapshot = None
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
        self._summary_label.hide()
        self._refresh_button = QPushButton('刷新')
        self._refresh_button.setToolTip('刷新商品同步和学习进度')
        self._refresh_button.setAccessibleDescription(self._refresh_button.toolTip())
        self._refresh_button.clicked.connect(lambda: self.load_tasks())
        header.addWidget(self._refresh_button)
        self._more_button = QPushButton("加载更多")
        self._more_button.setToolTip("加载更早的本机商品同步记录。")
        self._more_button.setAccessibleDescription(self._more_button.toolTip())
        self._more_button.clicked.connect(self._load_more)
        self._more_button.hide()
        header.addWidget(self._more_button)
        layout.addLayout(header)
        self._learning_scope = None
        if self._learning_tasks is not None:
            scope = self._learning_scope = QLabel('商品学习仅显示本次运行的任务。')
            scope.setWordWrap(True)
            scope.setStyleSheet(f"font-size:12px;color:{TOKENS.muted};border:none;")
            layout.addWidget(scope)
        self._filter_grid = QGridLayout()
        self._filter_grid.setSpacing(8)
        self._platform_filter = QComboBox()
        self._platform_filter.setAccessibleName("任务平台")
        self._platform_filter.addItem("全部平台")
        for key, label in _PLATFORM_NAMES.items():
            self._platform_filter.addItem(label, key)
        self._platform_filter.addItem("平台待核验", "")
        self._shop_filter = QLineEdit()
        self._shop_filter.setAccessibleName("店铺名或知识库店铺编号")
        self._shop_filter.setPlaceholderText("店铺名或知识库店铺编号")
        self._shop_filter.setToolTip("编号可在任务详情中查看。")
        self._shop_filter.setAccessibleDescription(self._shop_filter.toolTip())
        self._shop_filter.setClearButtonEnabled(True)
        self._status_filter = QComboBox()
        self._status_filter.setAccessibleName("任务状态")
        self._status_filter.addItem("全部状态")
        self._status_filter.addItem("排队或进行中", "active")
        for key in ("succeeded", "failed", "cancelled", "interrupted", "unverified"):
            self._status_filter.addItem(STATUS_TEXT[key], key)
        self._status_filter.setToolTip("已完成包含已回读核对的学习任务。失败包含部分失败。")
        self._status_filter.setAccessibleDescription(self._status_filter.toolTip())
        self._kind_filter = QComboBox()
        self._kind_filter.setAccessibleName("任务类型")
        self._kind_filter.addItem("全部任务")
        self._kind_filter.addItem("商品同步", "sync")
        self._kind_filter.addItem("商品学习", "learning")
        self._kind_filter.setVisible(self._learning_tasks is not None)
        for combo in (self._platform_filter, self._status_filter, self._kind_filter):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(7)
            combo.setMinimumWidth(110)
            combo.setMinimumHeight(30)
        self._shop_filter.setMinimumHeight(30)
        filter_style = (
            f"QComboBox, QLineEdit {{ background:{TOKENS.panel}; color:{TOKENS.text};"
            f" border:1px solid {TOKENS.border}; border-radius:6px; padding:2px 8px; }}"
            f"QComboBox:focus, QLineEdit:focus {{ border-color:{TOKENS.blue}; }}"
            "QComboBox::drop-down { border:0; width:20px; }"
            f"QComboBox::down-arrow {{ image:url({FluentIcon.ARROW_DOWN.path(Theme.LIGHT)});"
            " width:12px; height:12px; }"
        )
        for control in (self._platform_filter, self._shop_filter, self._status_filter, self._kind_filter):
            control.setStyleSheet(filter_style)
        self._platform_filter.currentIndexChanged.connect(self._apply_filters)
        self._shop_filter.textChanged.connect(self._apply_filters)
        self._status_filter.currentIndexChanged.connect(self._apply_filters)
        self._kind_filter.currentIndexChanged.connect(self._apply_filters)
        layout.addLayout(self._filter_grid)
        layout.addWidget(self._summary_label)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemActivated.connect(self._show_task_details)
        self.table.setAccessibleDescription('商品知识任务。选中任务后按回车查看详情。')
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header_view.setStretchLastSection(False)
        header_view.setHighlightSections(False)
        self.table.setColumnWidth(0, 170)
        self.table.setColumnWidth(1, 80)
        self.table.setColumnWidth(2, 64)
        self.table.setColumnWidth(3, 74)
        self.table.setColumnWidth(4, 74)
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
        self._task_details_button = QPushButton("查看任务详情", self)
        self._update_task_details_button()
        self._task_details_button.hide()
        self._task_details_button.clicked.connect(self._show_selected_task_details)
        self.table.itemSelectionChanged.connect(self._update_task_details_button)
        layout.addWidget(self._task_details_button, 0, Qt.AlignmentFlag.AlignLeft)

        self._empty_label = QLabel("暂无可显示的任务记录；如刚开始同步，请稍后核对")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setStyleSheet(
            f"font-size:13px;color:{TOKENS.subtle};border:none;")
        self._empty_label.setWordWrap(True)
        layout.addWidget(self._empty_label, 1)
        self._reset_filters_button = QPushButton("清除筛选", self)
        self._reset_filters_button.clicked.connect(self._reset_filters)
        self._reset_filters_button.hide()
        layout.addWidget(self._reset_filters_button, 0, Qt.AlignmentFlag.AlignHCenter)
        self._compact_filters = None
        self._arrange_filters(self.width() < _COMPACT_WIDTH)

    def _arrange_filters(self, compact):
        if self._compact_filters == compact:
            return
        self._compact_filters = compact
        platform, shop, status, kind = self._platform_filter, self._shop_filter, self._status_filter, self._kind_filter
        grid = self._filter_grid
        for widget in (platform, shop, status, kind):
            grid.removeWidget(widget)
        grid.addWidget(platform, 0, 0)
        if compact:
            grid.addWidget(status, 0, 1)
            if self._learning_tasks is None:
                grid.addWidget(shop, 1, 0, 1, 2)
            else:
                grid.addWidget(shop, 1, 0)
                grid.addWidget(kind, 1, 1)
            second, third = status, shop
        else:
            grid.addWidget(shop, 0, 1)
            grid.addWidget(status, 0, 2)
            if self._learning_tasks is not None:
                grid.addWidget(kind, 0, 3)
            second, third = shop, status
        grid.setColumnStretch(0, int(compact))
        grid.setColumnStretch(1, 1)
        self.setTabOrder(self._more_button, platform)
        self.setTabOrder(platform, second)
        self.setTabOrder(second, third)
        if self._learning_tasks is not None:
            self.setTabOrder(third, kind)
        self.setTabOrder(kind if self._learning_tasks is not None else third, self.table)

    # ---------- 数据 ----------

    def _read_sync_records(self, limit):
        try:
            records = []
            for record in self._store.list_tasks(limit):
                # Validate the snapshot before replacing any visible rows.
                if not isinstance(record.get("task_id"), str) or not record["task_id"].strip():
                    raise ValueError("Missing sync task ID")
                records.append(dict(record,
                    kind="sync",
                    status=str(record.get("status") or ""),
                    shop_db_id=int(record.get("shop_db_id") or 0),
                    current=int(record.get("current") or 0),
                    total=int(record.get("total") or 0)))
        except Exception:
            return ("同步任务读取失败，保留上次结果" if self._sync_records else
                    "同步任务读取失败，请稍后重试")
        if not records and self._sync_records:
            # An empty response can also mean that the store is unreadable.
            return "未读到同步任务，保留上次结果，请刷新核对"
        self._sync_records = records
        self._task_limit = limit
        return ""

    def load_tasks(self, limit: Optional[int] = None):
        """Refresh visible tasks while preserving the selected task and scroll."""
        limit = self._task_limit if limit is None else max(1, int(limit))
        sync_notice = self._read_sync_records(limit)
        learning_notice = ""
        if self._learning_tasks is not None:
            try:
                records = [dict(record, kind="learning") for record in self._learning_tasks()]
                for record in records:
                    current, total = record.get("current"), record.get("total")
                    if (type(current) is not int or type(total) is not int or not 0 <= current <= total
                            or not isinstance(record.get("status"), str)
                            or not isinstance(record.get("task_id"), str)):
                        raise ValueError("Invalid learning task")
                    if record.get("batch") is True:
                        if any(type(record.get(field)) is not int for field in ("success", "failed")):
                            raise ValueError("Invalid batch counts")
                    elif "goods_id" not in record:
                        raise ValueError("Missing product ID")
                self._learning_records = records
            except Exception:
                learning_notice = ("商品学习记录读取失败，保留上次结果" if self._learning_records
                                   else "商品学习记录读取失败")
        self._sync_shop_summary = self._refresh_sync_shop_metadata()
        self._task_read_notices = {"sync": sync_notice, "learning": learning_notice}
        self._apply_filters()

    @staticmethod
    def _sync_shop_key(record):
        return record["task_id"], record["shop_db_id"]

    def _refresh_sync_shop_metadata(self):
        directory = {}
        read_failed = False
        if self._shop_lookup is not None and self._sync_records:
            try:
                directory = dict(self._shop_lookup())
            except Exception:
                read_failed = True
        shops = {}
        notices = {}
        for record in self._sync_records if self._shop_lookup is not None else ():
            key = self._sync_shop_key(record)
            previous = self._task_shops.get(key)
            current = directory.get(key[1])
            if (isinstance(current, (tuple, list)) and len(current) in (2, 3)
                    and (len(current) == 2 or current[2] is not None)):
                current = (current[0], current[1], current[2] if len(current) == 3 else None)
                if previous is not None:
                    old_binding, binding = previous[2], current[2]
                    old_platform = _PLATFORM_KEYS.get(str(previous[1]).casefold())
                    platform = _PLATFORM_KEYS.get(str(current[1]).casefold())
                    if ((old_binding is not None and binding is not None and old_binding != binding)
                            or (old_platform and platform and old_platform != platform)):
                        shops[key] = previous
                        notices[key] = "当前店铺绑定已变化，暂显示上次名称和平台。"
                        continue
                    if old_binding is not None and binding is None:
                        current = None
            else:
                current = None
            if current is not None:
                shops[key] = current
            elif previous is not None:
                shops[key] = previous
                notices[key] = "当前店铺资料待核验，暂显示上次名称和平台。"
            else:
                notices[key] = "当前目录未能核对该任务的店铺资料。"
        self._task_shops = shops
        self._task_shop_notices = notices
        if read_failed:
            return "同步任务的店铺信息读取失败，暂显示上次名称和平台" if shops else "同步任务的店铺信息读取失败"
        if notices:
            return f"{len(notices)} 条同步任务的店铺资料待核验。" + (
                "暂显示上次名称和平台。" if shops.keys() & notices.keys() else "")
        return ""

    def _reset_filters(self):
        with (QSignalBlocker(self._platform_filter), QSignalBlocker(self._shop_filter),
              QSignalBlocker(self._status_filter), QSignalBlocker(self._kind_filter)):
            self._platform_filter.setCurrentIndex(0)
            self._status_filter.setCurrentIndex(0)
            self._kind_filter.setCurrentIndex(0)
            self._shop_filter.clear()
        self._apply_filters()
        self._shop_filter.setFocus(Qt.FocusReason.OtherFocusReason)

    def _apply_filters(self, *_args):
        """Filter the loaded snapshots without re-reading tasks while typing."""
        records = sorted(self._learning_records + self._sync_records,
                         key=lambda record: str(record.get("created_at") or ""), reverse=True)
        loaded_count = len(records)
        self._active_count = sum(record.get("status") in ("queued", "running") for record in records)
        wanted_platform = self._platform_filter.currentData()
        wanted_shop = self._shop_filter.text().strip().casefold()
        wanted_status = self._status_filter.currentData()
        wanted_kind = self._kind_filter.currentData()
        if self._learning_scope is not None:
            self._learning_scope.setVisible(wanted_kind != "sync")
        filtered = any(value is not None for value in (wanted_platform, wanted_status, wanted_kind)) or bool(wanted_shop)
        rows = []
        for record in records:
            if wanted_kind is not None and record["kind"] != wanted_kind:
                continue
            status = str(record.get("status") or "")
            if wanted_status is not None and _task_status_filter(status) != wanted_status:
                continue
            shop_id = record.get("shop_db_id", "?")
            if record["kind"] == "learning":
                name, platform = record.get("shop_name"), record.get("platform")
            else:
                name, platform = self._task_shops.get(self._sync_shop_key(record), ("", "", None))[:2]
            name = str(name or f"店铺 {shop_id}")
            if wanted_shop and wanted_shop not in name.casefold() and wanted_shop != str(shop_id):
                continue
            platform = str(platform or "").strip()
            platform_key = _PLATFORM_KEYS.get(platform.casefold(), "")
            if wanted_platform is not None and platform_key != wanted_platform:
                continue
            rows.append((record, name, _PLATFORM_NAMES.get(platform_key, platform or "—")))

        has_records = bool(rows)
        queued_count = sum(record.get("status") == "queued" for record, _, _ in rows)
        running_count = sum(record.get("status") == "running" for record, _, _ in rows)
        activity = (f"，排队中 {queued_count}" if queued_count else "")
        if running_count:
            activity += f"，进行中 {running_count}"
        matching_kind_count = (
            len(self._learning_records) if wanted_kind == "learning"
            else len(self._sync_records) if wanted_kind == "sync"
            else loaded_count
        )
        if wanted_status == "failed" and matching_kind_count:
            summary = f"失败 {len(rows)} / 已加载 {matching_kind_count} 条{activity}"
        elif filtered and matching_kind_count:
            summary = f"显示 {len(rows)} / 已加载 {matching_kind_count} 条{activity}"
        else:
            summary = f"显示 {len(rows)} 条{activity}" if has_records else ""
        notice = (self._task_read_notices.get(wanted_kind, "") if wanted_kind is not None
                  else "\n".join(filter(None, self._task_read_notices.values())))
        if wanted_kind != "learning" and self._sync_shop_summary:
            notice = "\n".join(filter(None, (notice, self._sync_shop_summary)))
        summary_text = "\n".join(filter(None, (notice, summary))) if has_records else summary
        self._summary_label.setText(summary_text)
        self._summary_label.setVisible(bool(summary_text))
        filtered_kind_has_records = filtered and matching_kind_count > 0
        if filtered_kind_has_records:
            empty_text = "已加载的记录中没有符合筛选条件的任务"
        elif wanted_kind == "learning":
            empty_text = "本次运行暂无商品学习任务。"
        elif wanted_kind == "sync":
            empty_text = "未读到商品同步任务。若已启动同步，请点击「刷新」核对。"
        else:
            empty_text = "未读到任务记录。若已启动同步或学习，请点击「刷新」核对。"
        self._empty_label.setText("\n".join((notice, empty_text)) if notice and filtered_kind_has_records else notice or empty_text)
        self._empty_label.setVisible(not has_records)
        self._reset_filters_button.setVisible(filtered and loaded_count > 0 and not has_records)
        self.table.setVisible(has_records)
        self._task_details_button.setVisible(has_records)
        self._more_button.setVisible(wanted_kind != "learning" and len(self._sync_records) >= self._task_limit)
        snapshot = deepcopy((rows, self._task_shop_notices))
        if snapshot == self._last_snapshot:
            return
        self._last_snapshot = snapshot
        selected = None
        selected_rows = self.table.selectionModel().selectedRows(0)
        if selected_rows:
            item = selected_rows[0]
            selected = item.data(_TASK_KIND_ROLE), item.data(Qt.ItemDataRole.UserRole)
        vertical_scroll = self.table.verticalScrollBar().value()
        horizontal_scroll = self.table.horizontalScrollBar().value()

        shop_ids_by_label = defaultdict(set)
        for record, shop_name, platform in rows:
            shop_id = record.get("shop_db_id")
            if type(shop_id) is int and shop_id > 0:
                shop_ids_by_label[(platform, shop_name)].add(shop_id)

        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for row, (record, shop_name, platform) in enumerate(rows):
            status = str(record.get("status", ""))
            is_learning = record["kind"] == "learning"
            is_batch = is_learning and record.get('batch') is True
            if is_learning:
                task_type = "批量学习" if is_batch else "商品学习"
            else:
                task_type = "全量同步" if record.get("include_existing") else "增量同步"
            shop_item = self._set_cell(row, 0, shop_name)
            shop_item.setData(Qt.ItemDataRole.UserRole, record.get("task_id"))
            shop_item.setData(_TASK_KIND_ROLE, record["kind"])
            shop_item.setData(_SHOP_NAME_ROLE, shop_name)
            shop_id = record.get("shop_db_id")
            shop_item.setData(_KNOWLEDGE_SHOP_ID_ROLE, shop_id)
            display_name = shop_name
            details = f"{shop_name} · {platform}"
            if type(shop_id) is int and shop_id > 0:
                details += f" · 知识库店铺编号 {shop_id}"
                if len(shop_ids_by_label[(platform, shop_name)]) > 1:
                    display_name = f"{shop_name}（{shop_id}）"
            shop_notice = self._task_shop_notices.get(self._sync_shop_key(record)) if not is_learning else None
            if shop_notice:
                details += f" · {shop_notice}"
                shop_item.setData(_TASK_SHOP_NOTICE_ROLE, shop_notice)
            shop_item.setData(_SHOP_DISPLAY_ROLE, display_name)
            shop_item.setToolTip("<qt>" + escape(details) + "</qt>")
            shop_item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, details)
            if is_learning and not is_batch:
                shop_item.setData(_PRODUCT_SCOPE_ROLE, record.get("product_scope"))
            self._set_cell(row, 1, platform)
            self._update_shop_cell(row, self.table.isColumnHidden(1))
            current, total = record["current"], record["total"]
            if total > 0:
                progress_text = f"{current}/{total}"
            elif status == "queued":
                progress_text = "未开始"
            elif status == "running":
                progress_text = "准备中"
            else:
                progress_text = "—"
            item = self._set_cell(row, 2, progress_text)
            if item is not None:
                details = self._progress_details(record, is_learning)
                for field, caption in (("started_at", "开始时间"), ("finished_at", "结束记录时间")):
                    if record.get(field):
                        details += f"\n{caption}：{record[field]}"
                item.setToolTip('<qt><span style="white-space:pre-wrap">'
                                + escape(details) + '</span></qt>')
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, details)
            self._set_cell(row, 3, task_type)
            status_text = STATUS_TEXT.get(status, "待核验")
            if is_learning and status == "succeeded":
                status_text = "已核对"
            elif is_batch and status == "failed" and record.get("success"):
                status_text = "部分失败"
            status_item = self._set_cell(row, 4, status_text)
            if status_item is not None and status in STATUS_COLOR:
                status_item.setForeground(Qt.GlobalColor.transparent)
                status_item.setData(Qt.ItemDataRole.ForegroundRole, STATUS_COLOR[status])
            self._set_cell(row, 5, str(record.get("created_at", "") or "—"))

        if selected is not None:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if (item.data(_TASK_KIND_ROLE), item.data(Qt.ItemDataRole.UserRole)) == selected:
                    self.table.selectRow(row)
                    break
        self.table.verticalScrollBar().setValue(vertical_scroll)
        self.table.horizontalScrollBar().setValue(horizontal_scroll)

    @staticmethod
    def _progress_details(record, is_learning):
        name = record.get("current_goods_name")
        if record.get("status") == "queued" and not record.get("started_at"):
            return "任务已排队，尚未开始处理。"
        if is_learning:
            running = record.get("status") in ACTIVE_STATUSES
            fallback = "正在提取商品知识。" if running else "未记录进一步的学习结果说明。"
            if record.get('batch'):
                if running:
                    if record.get("goods_id"):
                        fallback = "正在学习当前商品。"
                    elif record["current"] >= record["total"]:
                        fallback = "商品处理结束，等待批次结果。"
                    elif record["current"] == 0:
                        fallback = "正在准备，等待首件商品开始。"
                    else:
                        fallback = "等待下一件商品开始。"
                details = [f"已处理 {record['current']}/{record['total']} 件",
                           f"报告成功 {record['success']} 件，失败 {record['failed']} 件"]
                if "verified" in record and "unverified" in record:
                    details.append(f"本地已核对 {record['verified']} 件，待核验 {record['unverified']} 件")
                if record.get('goods_id'):
                    details.append(f"{name + ' · ' if name else ''}商品 ID {record['goods_id']}")
                details.extend((record.get('detail') or fallback, '本次运行记录'))
                return '\n'.join(details)
            subject = f"{name} · 商品 ID {record['goods_id']}" if name else f"商品 ID {record['goods_id']}"
            return f"{subject}\n{record.get('detail') or fallback}\n本次运行记录"
        details = f"成功 {record.get('success', 0)} · 失败 {record.get('failed', 0)}"
        if name:
            details += f"\n当前商品：{name}"
        if record.get("last_error"):
            details += f"\n{record['last_error']}"
        return details

    def _auto_refresh(self):
        if self.isVisible():
            self.load_tasks()

    def _update_task_details_button(self):
        selected = bool(self.table.selectedItems())
        self._task_details_button.setEnabled(selected)
        description = ("查看当前任务的来源、进度和结果。" if selected
                       else "请先选中一条任务，再查看任务详情。")
        self._task_details_button.setToolTip(description)
        self._task_details_button.setAccessibleDescription(description)

    def _show_selected_task_details(self):
        selection = self.table.selectedItems()
        if selection:
            self._show_task_details(selection[0])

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
        knowledge_shop_id = shop.data(_KNOWLEDGE_SHOP_ID_ROLE)
        if type(knowledge_shop_id) is int and knowledge_shop_id > 0:
            context.append(f"知识库店铺编号：{knowledge_shop_id}")
        for column, label in ((0, '店铺'), (1, '平台'), (3, '类型'), (4, '状态'), (5, '创建时间')):
            cell = self.table.item(row, column)
            if cell is not None:
                value = cell.data(_SHOP_NAME_ROLE) if column == 0 else cell.text()
                context.append(f'{label}：{value}')
        dialog = QDialog(self)
        dialog.setWindowTitle('任务详情')
        dialog.setObjectName('syncTaskDetails')
        dialog.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        dialog.setStyleSheet(f'QDialog#syncTaskDetails {{ background-color: {TOKENS.panel}; }}')
        available = dialog.screen().availableGeometry()
        dialog.resize(min(440, max(1, available.width() - 24)),
                      min(260, max(1, available.height() - 48)))
        layout = QVBoxLayout(dialog)
        content = QPlainTextEdit(dialog)
        content.setAccessibleName('任务详情')
        task_text = '\n'.join(context) + '\n\n' + details
        content.setPlainText(task_text)
        content.setReadOnly(True)
        read_notice = self._task_read_notices.get(shop.data(_TASK_KIND_ROLE))
        snapshot_note = QLabel('\n'.join(filter(None, (
            read_notice, shop.data(_TASK_SHOP_NOTICE_ROLE), '任务详情以打开时的记录为准。',
        ))), dialog)
        snapshot_note.setWordWrap(True)
        layout.addWidget(snapshot_note)
        layout.addWidget(content)
        footer = QHBoxLayout()
        footer.addStretch()
        product_scope = shop.data(_PRODUCT_SCOPE_ROLE)
        if product_scope is not None and self._product_knowledge is not None:
            view_product = QPushButton('查看商品知识', dialog)
            viewing_product = False

            def switch_details():
                nonlocal viewing_product
                viewing_product = not viewing_product
                if viewing_product:
                    view_product.setEnabled(False)
                    try:
                        snapshot = self._product_knowledge(product_scope)
                    except Exception:
                        snapshot = None
                    if sip.isdeleted(dialog) or sip.isdeleted(content) or sip.isdeleted(view_product):
                        return
                    view_product.setEnabled(True)
                    if not isinstance(snapshot, str) or not snapshot.strip():
                        snapshot = '无法读取或核对任务原商品。请在商品知识列表确认记录。'
                    content.setPlainText(snapshot)
                    content.setAccessibleName('当前商品知识')
                else:
                    content.setPlainText(task_text)
                    content.setAccessibleName('任务详情')
                view_product.setText('返回任务详情' if viewing_product else '查看商品知识')

            view_product.clicked.connect(switch_details)
            footer.addWidget(view_product)
        close = QPushButton('关闭', dialog)
        close.clicked.connect(dialog.accept)
        footer.addWidget(close)
        layout.addLayout(footer)
        dialog.exec()
        dialog.deleteLater()

    def _load_more(self):
        self.load_tasks(self._task_limit + 50)

    def _set_cell(self, row: int, column: int, text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.table.setItem(row, column, item)
        return item

    def _update_shop_cell(self, row, compact):
        shop = self.table.item(row, 0)
        platform = self.table.item(row, 1)
        if shop is None or platform is None:
            return
        name = shop.data(_SHOP_DISPLAY_ROLE)
        if compact and platform.text() != "—":
            shop.setText(f"{platform.text()} · {name}")
        else:
            shop.setText(name)

    # ---------- 位置 ----------

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "table"):
            compact = event.size().width() < _COMPACT_WIDTH
            self._arrange_filters(compact)
            if self.table.isColumnHidden(1) == compact:
                return
            self.table.setColumnHidden(1, compact)
            self.table.setColumnHidden(5, compact)
            for row in range(self.table.rowCount()):
                self._update_shop_cell(row, compact)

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
                width = max(1, bounds.width() - frame_width)
                # Update the layout minimum before Qt applies the screen width.
                self._arrange_filters(width < _COMPACT_WIDTH)
                self.layout().activate()
                self.resize(width, max(1, bounds.height() - frame_height))
                self.move(bounds.topLeft())

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)
