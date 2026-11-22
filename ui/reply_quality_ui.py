"""回复质检：质检 AI 回复质量（买家问题 → AI 回复），对齐 OneDesk ReplyQualityControl。

OneDesk views__controls__replyqualitycontrol.baml.json 结构：
- 筛选行（Border CornerRadius=8 Padding=16）：平台下拉 PlatformOptions/SelectedPlatform、
  店铺下拉 ShopOptions/SelectedShop、买家名 BuyerName、会话文本 ConversationText、
  搜索 SearchCommand、重置 ResetCommand
- 列表（Border CornerRadius=8）：Records（每行 Grid Height=72 + 行间分隔线）
  Record.Platform / Record.ShopName / Record.BuyerName / Record.BuyerQuestion / Record.AiReply /
  DataContext.EditCommand（编辑复核）
- 分页：PageInfo + 上一页/下一页（PreviousPageCommand/NextPageCommand）

本地数据源：RiskReviewStore（先回复再复核的高风险回复队列），字段
source_text(买家消息)/reply_text(AI回复)/platform/shop_id/customer_uid/sent_at/
send_status/status(pending|done)/note。
"""
from __future__ import annotations

import copy
import math
import time
from html import escape

from collections import Counter

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
                             QWidget, QSizePolicy, QMessageBox)
from qfluentwidgets import SubtitleLabel, CaptionLabel, BodyLabel, ComboBox, LineEdit, PushButton, PrimaryPushButton

_PAGE_SIZE = 20
_MAX_REVIEW_REPLY_CHARS = 4000  # RiskReviewStore.update_reply persists at most 4000 characters.
_RECORD_TIME_HELP = "本地记录时间，缺失时可能由系统补填。平台消息时间须以平台记录为准。"
_COLUMNS = ("平台", "店铺", "买家", "买家对话", "回复内容", "操作", "记录时间")
_PLATFORM_NAMES = {"douyin": "抖音", "pinduoduo": "拼多多"}


def _literal_tooltip(text):
    """Keep customer and reply text literal when Qt renders tooltip markup."""
    return '<qt>' + escape(str(text), quote=True).replace('\n', '<br>') + '</qt>'


def _platform_name(platform):
    return _PLATFORM_NAMES.get(platform, platform or "—")


def _record_time(value):
    """Local record time; it is not necessarily the platform message time."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return "未记录"
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))
    except (OverflowError, OSError, ValueError):
        return "未记录"


def _read_review_records(store):
    records = store.list_items()
    if not isinstance(records, (list, tuple)):
        raise ValueError("invalid review list")
    seen = set()
    for row in records:
        key = row.get("key") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key or key in seen:
            raise ValueError("invalid review record identity")
        seen.add(key)
    return records


def _record_time_sort_key(item):
    """Keep malformed legacy timestamps from hiding the entire review queue."""
    value = item.get("sent_at")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    try:
        return value if value > 0 and math.isfinite(value) else 0
    except (OverflowError, ValueError):
        return 0


def _send_status_text(status):
    names = {"SENT": "记录为已发送", "SENT_UNVERIFIED": "发送结果待核验",
             "ANSWER_PRESENT": "平台已有回复，来源待核验"}
    value = str(status or "")
    return f"{names[value]}（{value}）" if value in names else (f"状态待核验（{value}）" if value else "状态待核验")


class ReplyQualityUI(QFrame):
    """回复质检列表页：筛选、记录时间、分页和人工处理。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("回复质检")
        self._store = None
        self._registry = None
        self._records: list[dict] = []
        self._records_store = None
        self._filtered: list[dict] = []
        self._page = 0
        self._rendered_page_signature = None
        self._rendering_page = False
        self._deferred_render = None
        self._reload_generation = 0
        self._applied_keyword = ""
        self._applied_buyer = ""
        self._pending_shop_reset = False
        self._shop_names: dict[tuple[str, str], str] = {}
        self._shop_names_registry = None
        self._try_bind_registry()
        self.setStyleSheet("""
            QFrame#回复质检 { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,
                stop:0 #F3F7FC,stop:0.55 #FDFEFF,stop:1 #E8F1FB); }
            QFrame#qualityFilterBar { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }
            QTableWidget { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }
            QTableWidget::item { border-bottom:1px solid #F0F3F8; padding:0 4px; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(SubtitleLabel("回复质检"))
        description = CaptionLabel("这里显示进入风险复核的记录。发送结果请查看每条回复的提示。")
        description.setWordWrap(True)
        root.addWidget(description)

        # 筛选行（OneDesk：平台 / 店铺 / 买家 / 会话文本 / 搜索 / 重置）
        filter_bar = QFrame()
        filter_bar.setObjectName("qualityFilterBar")
        # Let the parent shrink first so resizeEvent can switch to two rows.
        filter_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        fl = QGridLayout(filter_bar)
        fl.setContentsMargins(16, 10, 16, 10)
        fl.setSpacing(8)
        self._filter_layout = fl
        self._filter_compact = None
        self._filter_layout_mode = None
        self._platform_label = CaptionLabel("平台")
        self.platform_filter = ComboBox()
        self.platform_filter.setMinimumWidth(120)
        self.platform_filter.currentIndexChanged.connect(self._on_platform_changed)
        self._shop_label = CaptionLabel("店铺")
        self.shop_filter = ComboBox()
        self.shop_filter.setMinimumWidth(120)
        self.shop_filter.currentIndexChanged.connect(self._on_filter_changed)
        self._status_label = CaptionLabel("状态")
        self.status_filter = ComboBox()
        self.status_filter.addItems(["待复核", "已处理", "全部"])
        self.status_filter.setMinimumWidth(100)
        self.status_filter.currentTextChanged.connect(self._on_filter_changed)
        self._buyer_label = CaptionLabel("买家")
        self.buyer_edit = LineEdit()
        self.buyer_edit.setPlaceholderText("昵称或标识")
        self.buyer_edit.setToolTip("按质检记录提供的昵称或买家标识搜索，支持部分匹配。")
        self.buyer_edit.setAccessibleDescription(self.buyer_edit.toolTip())
        self.buyer_edit.setMinimumWidth(120)
        self.buyer_edit.returnPressed.connect(self._search_clicked)
        self._search_label = CaptionLabel("对话内容")
        self.search_edit = LineEdit()
        self.search_edit.setPlaceholderText("买家对话 / 当前回复")
        self.search_edit.setToolTip("匹配买家对话、当前回复（含人工修正）、买家标识或店铺编号。按 Enter 或点击搜索应用。")
        self.search_edit.setAccessibleDescription(self.search_edit.toolTip())
        self.search_edit.setMinimumWidth(220)
        self.search_edit.returnPressed.connect(self._search_clicked)
        for label, field in (
            (self._platform_label, self.platform_filter),
            (self._shop_label, self.shop_filter),
            (self._status_label, self.status_filter),
            (self._buyer_label, self.buyer_edit),
            (self._search_label, self.search_edit),
        ):
            field.setAccessibleName(label.text())
        self.search_button = PrimaryPushButton("搜索")
        self.search_button.clicked.connect(self._search_clicked)
        self.reset_button = PushButton("重置")
        self.reset_button.clicked.connect(self._reset_filters)
        self._arrange_filter_bar(self.width() < 1300, self.width() < 600)
        root.addWidget(filter_bar)

        # 记录时间是本地字段，不冒充参考页的平台消息时间。
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.horizontalHeaderItem(6).setToolTip(_RECORD_TIME_HELP)
        self.table.cellDoubleClicked.connect(self._show_processed_reply)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(72)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().moveSection(6, 3)
        # Store names and unknown platform identifiers can be arbitrarily long.
        # Keep the default columns usable while allowing the operator to resize.
        for column, width in ((0, 92), (1, 150), (2, 150)):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(column, width)
        for col in (3, 4):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.table.setAlternatingRowColors(False)
        root.addWidget(self.table, 1)

        # 分页
        pager = QHBoxLayout()
        pager.addStretch(1)
        self.prev_button = PushButton("上一页")
        self.prev_button.clicked.connect(lambda: self._turn_page(-1))
        pager.addWidget(self.prev_button)
        self.page_label = CaptionLabel("第 1 / 1 页")
        self.page_label.setWordWrap(True)
        self.page_label.setStyleSheet("font-size:12px; color:#66758A;")
        pager.addWidget(self.page_label)
        self.next_button = PushButton("下一页")
        self.next_button.clicked.connect(lambda: self._turn_page(1))
        pager.addWidget(self.next_button)
        pager.addStretch(1)
        root.addLayout(pager)

        self.status_note = CaptionLabel("")
        self.status_note.setWordWrap(True)
        self.status_note.setStyleSheet("color:#66758A;")
        status_row = QHBoxLayout()
        status_row.addWidget(self.status_note, 1)
        self.retry_button = PushButton("重新读取")
        self.retry_button.setAccessibleName("重新读取回复质检记录")
        self.retry_button.clicked.connect(self.reload)
        self.retry_button.hide()
        status_row.addWidget(self.retry_button)
        root.addLayout(status_row)

        self._timer = QTimer(self)
        self._timer.setInterval(15000)
        self._timer.timeout.connect(self.reload)
        self.reload()

    def showEvent(self, event):
        super().showEvent(event)
        self._timer.start()
        self.reload()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def _arrange_filter_bar(self, compact, narrow=False):
        mode = 'narrow' if narrow else 'compact' if compact else 'wide'
        if self._filter_layout_mode == mode:
            return
        self._filter_layout_mode = mode
        self._filter_compact = compact
        self.search_edit.setMinimumWidth(100 if narrow else 220)
        layout = self._filter_layout
        for widget in (self._platform_label, self.platform_filter, self._shop_label, self.shop_filter,
                       self._status_label, self.status_filter, self._buyer_label, self.buyer_edit,
                       self._search_label, self.search_edit, self.search_button, self.reset_button):
            layout.removeWidget(widget)
        for column in range(12):
            layout.setColumnStretch(column, 0)
        if narrow:
            placements = ((self._platform_label, 0, 0), (self.platform_filter, 0, 1),
                          (self._shop_label, 1, 0), (self.shop_filter, 1, 1),
                          (self._status_label, 2, 0), (self.status_filter, 2, 1),
                          (self._buyer_label, 3, 0), (self.buyer_edit, 3, 1),
                          (self._search_label, 4, 0), (self.search_edit, 4, 1),
                          (self.search_button, 5, 0), (self.reset_button, 5, 1))
            layout.setColumnStretch(1, 1)
        elif compact:
            placements = ((self._platform_label, 0, 0), (self.platform_filter, 0, 1),
                          (self._shop_label, 0, 2), (self.shop_filter, 0, 3),
                          (self._status_label, 0, 4), (self.status_filter, 0, 5),
                          (self._buyer_label, 1, 0), (self._search_label, 2, 0),
                          (self.search_button, 2, 4), (self.reset_button, 2, 5))
            layout.setColumnStretch(1, 1)
        else:
            placements = tuple((widget, 0, column) for column, widget in enumerate((
                self._platform_label, self.platform_filter, self._shop_label, self.shop_filter,
                self._status_label, self.status_filter, self._buyer_label, self.buyer_edit,
                self._search_label, self.search_edit,
                self.search_button, self.reset_button)))
            layout.setColumnStretch(9, 1)
        for widget, row, column in placements:
            layout.addWidget(widget, row, column)
        if compact and not narrow:
            layout.addWidget(self.buyer_edit, 1, 1, 1, 5)
            layout.addWidget(self.search_edit, 2, 1, 1, 3)
        layout.invalidate()
        layout.parentWidget().updateGeometry()
        if self.layout() is not None:
            self.layout().invalidate()
            self.layout().activate()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_filter_layout'):
            width = event.size().width()
            self._arrange_filter_bar(width < 1300, width < 600)
        if hasattr(self, 'table'):
            self._arrange_table_columns(event.size().width() < 800)

    def _arrange_table_columns(self, narrow):
        if getattr(self, '_narrow_table', False) == narrow:
            return
        self._narrow_table = narrow
        header = self.table.horizontalHeader()
        order = (3, 4, 5, 2, 0, 1, 6) if narrow else (0, 1, 2, 6, 3, 4, 5)
        for position, column in enumerate(order):
            current = header.visualIndex(column)
            if current != position:
                header.moveSection(current, position)
        for column in (3, 4):
            if narrow:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
                self.table.setColumnWidth(column, 150)
            else:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalScrollBar().setValue(0)

    # ---- data sources ----------------------------------------------------

    def _try_bind_store(self):
        try:
            from core.reception_risk_review import RiskReviewStore
            self._store = RiskReviewStore()
        except Exception:  # noqa: BLE001 - 数据源可选，缺失时显示空态
            self._store = None

    def _try_bind_registry(self):
        try:
            native = getattr(self.parent(), "native_reception_view", None)
            self._registry = getattr(native, "registry", None)
        except Exception:  # noqa: BLE001
            self._registry = None

    def _refresh_shop_names(self):
        """Use platform and official ID together; ambiguous names fall back to ID."""
        if self._registry is None:
            return {}
        try:
            names = {}
            for session in self._registry.list_sessions():
                shop_id = session.get("shop_id")
                platform = session.get("platform")
                name = session.get("display_name")
                if shop_id and platform and name:
                    names.setdefault((str(platform), str(shop_id)), set()).add(str(name))
            return {key: next(iter(values)) for key, values in names.items() if len(values) == 1}
        except Exception:  # noqa: BLE001
            return None

    def _shop_name(self, platform, shop_id):
        return self._shop_names.get((str(platform or ""), str(shop_id or "")), str(shop_id or "—"))

    # ---- refresh / filter / paginate ------------------------------------

    def reload(self):
        """重读风险复核队列并套用当前筛选。"""
        self._reload_generation += 1
        generation = self._reload_generation
        if self._store is None:
            self._try_bind_store()
        store = self._store
        def current():
            return self._reload_generation == generation and self._store is store
        if store is None:
            self._show_source_error("回复质检数据源不可用，稍后自动重试。")
            return
        try:
            records = sorted(_read_review_records(store), key=_record_time_sort_key, reverse=True)
        except Exception:  # noqa: BLE001
            if not current():
                return
            self._show_source_error("回复质检记录读取失败，稍后自动重试。")
            return
        if not current():
            return
        if not records and self._records and self._records_store is store:
            # [] can also mean a read error in RiskReviewStore. The previous
            # rows are stale: retain the operator's context but disallow edits.
            self.table.setEnabled(False)
            self.retry_button.show()
            self.status_note.setText("未读取到质检记录，可能为空或读取异常；保留上次显示，操作已暂停，请核对数据源。")
            return
        same_source = self._records_store is store
        self._records = records
        self._records_store = store
        self.table.setEnabled(True)
        self.retry_button.setVisible(not records)
        # The current store returns [] both for a valid empty queue and for
        # several read/parse failures. Do not present that as confirmed empty.
        self.status_note.setText("" if records else "未读取到质检记录，可能为空或读取异常；请核对数据源。")
        registry = self._registry
        shop_names = self._refresh_shop_names()
        if not current():
            return
        if registry is not self._registry:
            self._shop_names = {}
            self._shop_names_registry = None
        elif shop_names is not None or registry is not self._shop_names_registry:
            self._shop_names = shop_names or {}
            self._shop_names_registry = registry
        self._sync_platform_options()
        if not current():
            return
        self._sync_shop_options()
        if not current():
            return
        if not same_source:
            self._rendered_page_signature = None
            self.table.clearSelection()
            if not current():
                return
        self._apply_filters(preserve_page=same_source)

    def _show_source_error(self, message):
        self.table.setEnabled(False)
        self.retry_button.show()
        if self._records_store is self._store and self._records:
            self.status_note.setText(message + " 保留上次显示，操作已暂停。")
            return
        self.status_note.setText(message)
        self._records_store = None
        self._records = []
        self._shop_names = {}
        self._apply_filters()

    def _sync_platform_options(self):
        current = self.platform_filter.currentData()
        seen = set()
        options = [("全部平台", None)]
        for item in self._records:
            platform = str(item.get("platform") or "other")
            if platform not in seen:
                seen.add(platform)
                options.append((_platform_name(platform), platform))
        if current and current not in seen:
            options.append((_platform_name(current), current))
        if not self._filter_options_can_update(self.platform_filter, options, current):
            return
        previous_platform_filter_signals = self.platform_filter.blockSignals(True)
        try:
            self.platform_filter.clear()
            for label, data in options:
                self.platform_filter.addItem(label, userData=data)
            idx = self.platform_filter.findData(current) if current else 0
            self.platform_filter.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.platform_filter.blockSignals(previous_platform_filter_signals)

    def _on_filter_changed(self, *_args):
        self._apply_filters()

    def _on_platform_changed(self, *_args):
        self._pending_shop_reset = True
        self._sync_shop_options(reset_incompatible=True)
        self._apply_filters()

    @staticmethod
    def _filter_options_can_update(combo, options, target):
        existing = [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]
        if existing == options and combo.currentData() == target:
            combo.setToolTip('')
            return False
        menu = combo.dropMenu
        try:
            if menu is not None and menu.isVisible():
                combo.setToolTip('列表有更新，关闭后将在下次刷新时更新。')
                return False
        except RuntimeError:
            return False
        combo.setToolTip('')
        return True

    def _sync_shop_options(self, *, reset_incompatible=False):
        current = self.shop_filter.currentData()
        platform = self.platform_filter.currentData()
        if (reset_incompatible or self._pending_shop_reset) and current and platform and platform != current[0]:
            current = None
        scopes = {(str(row.get('platform') or ''), str(row.get('shop_id') or ''))
                  for row in self._records if row.get('platform') and row.get('shop_id')
                  and (not platform or platform == row.get('platform'))}
        if current:
            scopes.add(current)
        named_scopes = [
            (f'{self._shop_name(*scope)} · {_platform_name(scope[0])}', scope)
            for scope in sorted(scopes)
        ]
        label_counts = Counter(label for label, _ in named_scopes)
        options = [('全部店铺', None)] + [
            (f'{label} · {scope[1]}' if label_counts[label] > 1 else label, scope)
            for label, scope in named_scopes
        ]
        if not self._filter_options_can_update(self.shop_filter, options, current):
            # When no rebuild is needed, a pending reset is already satisfied.
            if self.shop_filter.currentData() == current:
                self._pending_shop_reset = False
            return
        previous_shop_filter_signals = self.shop_filter.blockSignals(True)
        try:
            self.shop_filter.clear()
            for label, data in options:
                self.shop_filter.addItem(label, userData=data)
            index = self.shop_filter.findData(current) if current else 0
            self.shop_filter.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self.shop_filter.blockSignals(previous_shop_filter_signals)
        self._pending_shop_reset = False

    def _search_clicked(self):
        self._applied_keyword = self.search_edit.text().strip().casefold()
        self._applied_buyer = self.buyer_edit.text().strip().casefold()
        self._apply_filters()

    def _reset_filters(self):
        previous_platform_filter_signals = self.platform_filter.blockSignals(True)
        previous_shop_filter_signals = self.shop_filter.blockSignals(True)
        previous_status_filter_signals = self.status_filter.blockSignals(True)
        self.search_edit.setText("")
        self.buyer_edit.setText("")
        self._applied_keyword = ""
        self._applied_buyer = ""
        self._pending_shop_reset = False
        self.platform_filter.setCurrentIndex(0)
        self.shop_filter.setCurrentIndex(0)
        self.status_filter.setCurrentIndex(0)
        self.platform_filter.blockSignals(previous_platform_filter_signals)
        self.shop_filter.blockSignals(previous_shop_filter_signals)
        self.status_filter.blockSignals(previous_status_filter_signals)
        self._sync_shop_options()
        self._apply_filters()

    def _apply_filters(self, *, preserve_page=False):
        platform = self.platform_filter.currentData()
        status = self.status_filter.currentText()
        shop = self.shop_filter.currentData()
        keyword = self._applied_keyword
        buyer = self._applied_buyer
        result = []
        for item in self._records:
            if platform and item.get("platform") != platform:
                continue
            if shop and (str(item.get('platform') or ''), str(item.get('shop_id') or '')) != shop:
                continue
            if status == "待复核" and item.get("status") == "done":
                continue
            if status == "已处理" and item.get("status") != "done":
                continue
            if buyer and not any(buyer in str(item.get(field) or "").casefold()
                                 for field in ("buyer_nickname", "customer_uid")):
                continue
            if keyword:
                if not any(keyword in str(item.get(field) or "").casefold()
                           for field in ("customer_uid", "source_text", "reply_text", "shop_id")):
                    continue
            result.append(item)
        self._filtered = result
        if not preserve_page:
            self._page = 0
        self._render_page(preserve_scroll=preserve_page)

    def _turn_page(self, delta):
        total_pages = max(1, (len(self._filtered) + _PAGE_SIZE - 1) // _PAGE_SIZE)
        new_page = max(0, min(total_pages - 1, self._page + delta))
        if new_page != self._page:
            self._page = new_page
            self._render_page()

    def _render_page(self, *, preserve_scroll=False):
        # Model signals can synchronously trigger a new filter while rows are
        # being inserted. Finish the current rebuild before rendering the most
        # recent state, otherwise the old loop can overwrite the new rows.
        if self._rendering_page:
            if self._deferred_render is None:
                self._deferred_render = preserve_scroll
            else:
                self._deferred_render = self._deferred_render and preserve_scroll
            return
        self._rendering_page = True
        try:
            self._render_page_now(preserve_scroll=preserve_scroll)
        finally:
            self._rendering_page = False
            if self._deferred_render is not None:
                QTimer.singleShot(0, self._render_deferred_page)

    def _render_deferred_page(self):
        preserve_scroll = self._deferred_render
        self._deferred_render = None
        if preserve_scroll is not None:
            self._render_page(preserve_scroll=preserve_scroll)

    def _render_page_now(self, *, preserve_scroll=False):
        vertical_scrollbar = self.table.verticalScrollBar()
        horizontal_scrollbar = self.table.horizontalScrollBar()
        old_vertical_scroll = vertical_scrollbar.value() if preserve_scroll else 0
        old_horizontal_scroll = horizontal_scrollbar.value()
        selected_row = self.table.currentRow()
        selected_item = self.table.item(selected_row, 0) if selected_row >= 0 else None
        selected_key = (selected_item.data(Qt.ItemDataRole.UserRole)
                        if selected_item is not None and selected_item.isSelected() else None)
        total = len(self._filtered)
        total_pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
        self._page = min(self._page, total_pages - 1)
        if preserve_scroll and selected_key is not None:
            for index, item in enumerate(self._filtered):
                if item.get("key") == selected_key:
                    self._page = index // _PAGE_SIZE
                    break
        start = self._page * _PAGE_SIZE
        chunk = self._filtered[start:start + _PAGE_SIZE]
        if total:
            self.page_label.setText("第 %d / %d 页 · 共 %d 条" % (self._page + 1, total_pages, total))
        else:
            self.page_label.setText("没有符合筛选条件的记录" if self._records else "暂无可显示记录")
        self.prev_button.setEnabled(self._page > 0)
        self.next_button.setEnabled(self._page < total_pages - 1)

        signature = (self._page, [(copy.deepcopy(item), self._shop_name(item.get('platform'), item.get('shop_id')))
                                  for item in chunk])
        if signature == self._rendered_page_signature:
            if not preserve_scroll:
                vertical_scrollbar.setValue(0)
            return
        self._rendered_page_signature = None

        self.table.setRowCount(0)
        self.table.setRowCount(len(chunk))
        displayed_store = self._records_store
        for row_idx, item in enumerate(chunk):
            platform_item = QTableWidgetItem(_platform_name(str(item.get("platform") or "")))
            platform_item.setData(Qt.ItemDataRole.UserRole, item.get("key"))
            platform_item.setToolTip(_literal_tooltip(platform_item.text()))
            shop_item = QTableWidgetItem(self._shop_name(item.get("platform"), item.get("shop_id")))
            shop_item.setToolTip(_literal_tooltip(shop_item.text()))
            buyer_uid = str(item.get("customer_uid") or "").strip()
            buyer_nickname = str(item.get("buyer_nickname") or "").strip()
            buyer_item = QTableWidgetItem(buyer_nickname or buyer_uid or "—")
            buyer_item.setToolTip(_literal_tooltip(
                f"{buyer_nickname}\n买家标识：{buyer_uid}" if buyer_nickname and buyer_uid
                else buyer_item.text()
            ))
            time_item = QTableWidgetItem(_record_time(item.get("sent_at")))
            time_item.setToolTip(_RECORD_TIME_HELP)
            source_item = QTableWidgetItem(str(item.get("source_text") or ""))
            source_item.setToolTip(_literal_tooltip(item.get("source_text") or ""))
            reply_text = str(item.get("reply_text") or "")
            reply_item = QTableWidgetItem(reply_text)
            send_status = _send_status_text(item.get("send_status"))
            reply_context = f"本地发送记录：{send_status}"
            if item.get("edited_reply") is True:
                reply_item.setText(f"人工修正：{reply_text}")
                reply_context += "\n当前显示人工修正文本；上方状态对应原回复记录。"
            reply_item.setToolTip(_literal_tooltip(f"{reply_context}\n\n{reply_text}"))
            # OneDesk 1:1（E10）：内容自动质检标注（广告法/承诺/夸大/长度）
            try:
                from core.reply_quality_check import check_reply, dedupe_terms
                issues = dedupe_terms(check_reply(reply_text))
            except Exception:
                issues = []
            if issues:
                summary = "；".join(f"{i['kind_label']}「{i['term']}」" for i in issues)
                reply_item.setText(f"质检提示：{reply_item.text()}")
                reply_item.setToolTip(_literal_tooltip(f"{reply_context}\n质检问题：{summary}\n\n{reply_text}"))
                reply_item.setForeground(QColor("#B42318"))
            self.table.setItem(row_idx, 0, platform_item)
            self.table.setItem(row_idx, 1, shop_item)
            self.table.setItem(row_idx, 2, buyer_item)
            self.table.setItem(row_idx, 3, source_item)
            self.table.setItem(row_idx, 4, reply_item)
            self.table.setItem(row_idx, 6, time_item)
            if selected_key is not None and item.get("key") == selected_key:
                self.table.selectRow(row_idx)
            key = item.get("key")
            if item.get("status") == "done":
                done_label = QLabel("已修正" if item.get("edited_reply") else "已处理")
                done_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                done_label.setStyleSheet("color:#197A67;font-size:12px;border:none;")
                platform_item.setData(Qt.ItemDataRole.UserRole + 1, copy.deepcopy(item))
                done_label.setToolTip("双击本行的对话或回复可查看全文。")
                self.table.setCellWidget(row_idx, 5, done_label)
            else:
                cell = QFrame()
                cell_layout = QHBoxLayout(cell)
                cell_layout.setContentsMargins(4, 2, 4, 2)
                cell_layout.setSpacing(6)
                edit_button = QPushButton("修改")
                edit_button.setStyleSheet(
                    "QPushButton { background:#EFE9FF; color:#6938EF; border:1px solid #D9CCFF;"
                    " border-radius:6px; padding:4px 10px; font-size:12px; }"
                    "QPushButton:hover { background:#EFE9FF; }"
                )
                displayed_item = copy.deepcopy(item)
                edit_button.clicked.connect(
                    lambda _checked, k=key, it=displayed_item, store=displayed_store:
                    self._dispatch_displayed_action(store, self._edit_reply, k, it))
                done_button = QPushButton("标记已处理")
                done_button.setStyleSheet(
                    "QPushButton { background:#DCEBFF; color:#4265F5; border:1px solid #C8DDF4;"
                    " border-radius:6px; padding:4px 10px; font-size:12px; }"
                    "QPushButton:hover { background:#DCEBFF; }"
                )
                done_button.clicked.connect(
                    lambda _checked, k=key, it=displayed_item, store=displayed_store:
                    self._dispatch_displayed_action(store, self._mark_done, k, it))
                cell_layout.addWidget(edit_button)
                cell_layout.addWidget(done_button)
                self.table.setCellWidget(row_idx, 5, cell)
        vertical_scrollbar.setValue(old_vertical_scroll)
        current = self.table.currentItem()
        if preserve_scroll and current is not None and current.isSelected():
            self.table.scrollToItem(current)
        horizontal_scrollbar.setValue(old_horizontal_scroll)
        self._rendered_page_signature = signature

    def _dispatch_displayed_action(self, store, action, key, item):
        if store is None or store is not self._store or not self.table.isEnabled():
            self.status_note.setText("质检数据源已变化或不可用，请刷新后重新核对。")
            return
        action(key, item)

    def _record_is_current(self, store, key, original_item):
        try:
            if store is None or self._store is not store or not isinstance(key, str) or not key:
                return False
            records = _read_review_records(store)
            matches = [row for row in records if row["key"] == key]
            fields = ('key', 'platform', 'shop_id', 'session_id', 'customer_uid',
                      'source_text', 'reply_text', 'sent_at', 'send_status', 'status', 'note', 'edited_reply')
            return (len(matches) == 1 and self._store is store
                    and all(matches[0].get(field) == original_item.get(field) for field in fields))
        except Exception:
            return False

    def _show_processed_reply(self, row, column):
        if column not in (3, 4):
            return
        record_cell = self.table.item(row, 0)
        if record_cell is None:
            return
        displayed_record = record_cell.data(Qt.ItemDataRole.UserRole + 1)
        if displayed_record is not None:
            self._edit_reply(displayed_record.get("key"), displayed_record, read_only=True)

    def _edit_reply(self, key, item, *, read_only=False):
        """修改回复内容弹窗（OneDesk 1:1 ReplyQualityEditDialogWindow）。

        原程序结构：买家问题（只读）→ 当前回复（只读）→ 修改后的回复
        （可编辑）→「添加到策略知识库，下次遇到类似问题使用此回复」复选框
        → 取消/保存。本项目通过 update_reply(mark_done=True) 写入修正并结案。自动质检摘要为本项目增强，置于
        修改栏上方。
        """
        from PyQt6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QScrollArea,
                                     QPlainTextEdit, QPushButton, QTextEdit,
                                     QVBoxLayout)
        from core.reply_quality_check import check_reply, dedupe_terms

        original_store = self._store
        original_item = copy.deepcopy(item)

        dialog = QDialog(self)
        dialog.setWindowTitle("查看质检记录" if read_only else "修改回复内容")
        dialog.resize(560, 520)
        layout = QVBoxLayout(dialog)

        question_label = QLabel("买家问题")
        question_label.setStyleSheet("font-size:13px;")
        layout.addWidget(question_label)
        source_view = QTextEdit()
        source_view.setObjectName("qualityEditSource")
        source_view.setPlainText(str(item.get("source_text") or ""))
        source_view.setReadOnly(True)
        source_view.setPlaceholderText("暂无买家问题")
        if not read_only:
            source_view.setMaximumHeight(82)
        layout.addWidget(source_view)

        reply_text = str(item.get("reply_text") or "")
        current_label = QLabel("人工修正" if read_only and item.get("edited_reply") is True else "当前回复")
        current_label.setStyleSheet("font-size:13px;")
        layout.addWidget(current_label)
        current_view = QTextEdit()
        current_view.setObjectName("qualityEditCurrentReply")
        current_view.setPlainText(reply_text)
        current_view.setReadOnly(True)
        current_view.setPlaceholderText("暂无回复内容")
        if not read_only:
            current_view.setMaximumHeight(96)
        layout.addWidget(current_view)

        if read_only:
            close_button = QPushButton("关闭")
            close_button.clicked.connect(dialog.reject)
            layout.addWidget(close_button, alignment=Qt.AlignmentFlag.AlignRight)
            dialog.exec()
            return

        issues = dedupe_terms(check_reply(reply_text))
        if issues:
            summary = "；".join(
                f"{i['kind_label']}「{i['term']}」——{i['advice']}" for i in issues)
            issues_label = QLabel(f"质检提示：{summary}")
            issues_label.setObjectName("qualityEditIssues")
            issues_label.setTextFormat(Qt.TextFormat.PlainText)
            issues_label.setWordWrap(True)
            issues_label.setStyleSheet("color:#B42318;font-size:12px;")
            issues_area = QScrollArea()
            issues_area.setObjectName("qualityEditIssuesArea")
            issues_area.setWidgetResizable(True)
            issues_area.setFrameShape(QFrame.Shape.NoFrame)
            issues_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            issues_area.setMaximumHeight(100)
            issues_area.setWidget(issues_label)
            layout.addWidget(issues_area)

        modified_label = QLabel("修改后的回复")
        modified_label.setStyleSheet("font-size:13px;")
        layout.addWidget(modified_label)
        reply_edit = QPlainTextEdit(reply_text)
        reply_edit.setPlaceholderText("请输入修改后的回复内容")
        layout.addWidget(reply_edit, 1)

        add_to_strategy = QCheckBox("添加到本店客服知识库")
        add_to_strategy.setToolTip("后续是否使用取决于店铺知识来源与检索结果。")
        layout.addWidget(add_to_strategy)
        validation_label = QLabel("")
        validation_label.setObjectName("qualityEditValidation")
        validation_label.setWordWrap(True)
        validation_label.setStyleSheet("color:#B42318;font-size:12px;")
        validation_label.hide()
        layout.addWidget(validation_label)

        buttons_row = QHBoxLayout()
        buttons_row.addStretch(1)
        cancel_button = QPushButton("取消")
        cancel_button.setFixedHeight(36)
        cancel_button.clicked.connect(dialog.reject)
        save_button = QPushButton("保存")
        save_button.setFixedHeight(36)
        save_button.setDefault(True)
        def accept_if_current():
            text = reply_edit.toPlainText().strip()
            if not text:
                validation_label.setText("回复不能为空，请修改后保存。")
                validation_label.show()
                return
            if len(text) > _MAX_REVIEW_REPLY_CHARS:
                validation_label.setText("回复不能超过 4000 个字符，请缩短后保存。")
                validation_label.show()
                return
            if not self._record_is_current(original_store, key, original_item):
                validation_label.setText("记录已变化或无法读取，请复制草稿后关闭并重新核对。")
                validation_label.show()
                return
            dialog.accept()
        save_button.clicked.connect(accept_if_current)
        buttons_row.addWidget(cancel_button)
        buttons_row.addWidget(save_button)
        layout.addLayout(buttons_row)

        while True:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            # Events can run as the dialog closes. Keep the draft open if the
            # row or its store changed after the save button's own check.
            if self._record_is_current(original_store, key, original_item):
                break
            validation_label.setText("记录已变化或无法读取，请复制草稿后关闭并重新核对。")
            validation_label.show()
        new_text = reply_edit.toPlainText().strip()
        if not new_text:
            self.status_note.setText("回复不能为空，未保存。")
            return
        if self._store is not original_store:
            self.status_note.setText("数据源不可用，未保存。")
            return
        try:
            saved = original_store.update_reply(key, new_text, mark_done=True)
        except Exception:  # A failure may occur after the write took effect.
            self.status_note.setText("修正保存结果待核验，请先检查记录再操作。")
            return
        if not saved:
            self.status_note.setText("保存未生效，请核对记录后重试。")
            return
        strategy_note = self._add_reply_to_strategy(original_item, new_text) if add_to_strategy.isChecked() else ""
        saved_note = "修正已保存，记录已结案。"
        if strategy_note:
            saved_note = strategy_note + "，" + saved_note
        try:
            self.reload()
        except Exception:  # The write succeeded even if presentation refresh fails.
            self.status_note.setText(saved_note + "列表刷新失败，请重新核对。")
            return
        self.status_note.setText(saved_note + self.status_note.text())

    def _add_reply_to_strategy(self, item, reply_text):
        """原程序 AddToStrategyBox：人工修正的回复存入策略知识库。

        下次遇到类似问题由回复引擎检索复用（知识文本与客服知识同表）。
        失败不阻断保存主流程，返回结果提示（空串表示失败）。
        """
        platform = item.get("platform")
        shop_id = item.get("shop_id")
        question = str(item.get("source_text") or "").strip()
        title = (question[:40] + "…") if len(question) > 40 else (question or "质检修正回复")
        try:
            from core.di_container import container
            from core.reception_reply_engine import list_shared_knowledge_sources
            from database.knowledge_service import KnowledgeService
            if not isinstance(platform, str) or not platform or not isinstance(shop_id, str) or not shop_id:
                return "未加入知识库：店铺身份不完整"
            sources = list_shared_knowledge_sources()
            matches = [source for source in sources if isinstance(source, dict)
                       and source.get('platform') == platform and source.get('shop_id') == shop_id]
            if (len(matches) != 1 or type(matches[0].get('internal_id')) is not int
                    or matches[0]['internal_id'] <= 0):
                return "未加入知识库：店铺映射无法确认"
            service = container.get(KnowledgeService)
            try:
                created = service.add_customer_service(
                    shop_id=matches[0]['internal_id'],
                    title=title, content=reply_text)
            except Exception:  # A failure can occur after a successful commit.
                return "知识库写入结果待核验，请先检查知识库再操作"
            if created is None:
                return "知识库写入结果待核验，请先检查知识库再操作"
            return "已加入策略知识库"
        except Exception:  # noqa: BLE001
            return "未加入知识库：店铺或服务读取失败"

    def _mark_done(self, key, item):
        store = self._store
        if not self._record_is_current(store, key, item):
            self.status_note.setText("记录已变化或无法读取，请刷新后重新核对。")
            return
        try:
            saved = store.mark_done(key)
        except Exception:  # The write may have completed before an error was raised.
            self.status_note.setText("标记结果待核验，请先检查记录再操作。")
            return
        if not saved:
            self.status_note.setText("标记未生效，请核对记录后重试。")
            return
        try:
            self.reload()
        except Exception:
            self.status_note.setText("已标记为已处理；列表刷新失败，请重新核对。")
            return
        note = self.status_note.text()
        self.status_note.setText("已标记为已处理。" + note)
