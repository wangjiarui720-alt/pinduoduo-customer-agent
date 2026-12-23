"""回复质检：质检 AI 回复质量（买家问题 → AI 回复），对齐 OneDesk ReplyQualityControl。

OneDesk views__controls__replyqualitycontrol.baml.json 结构：
- 筛选行（Border CornerRadius=8 Padding=16）：平台下拉 PlatformOptions/SelectedPlatform、
  店铺下拉 ShopOptions/SelectedShop、买家名 BuyerName、会话文本 ConversationText、
  搜索 SearchCommand、重置 ResetCommand
- 列表（Border CornerRadius=8）：Records（每行 Grid Height=72 + 行间分隔线）
  Record.Platform / Record.ShopName / Record.BuyerName / Record.BuyerQuestion / Record.AiReply /
  DataContext.EditCommand（编辑复核）
- 分页：PageInfo + 上一页/下一页（PreviousPageCommand/NextPageCommand）

风险复核来自 RiskReviewStore。已确认发送来自平台回执账本及本机聊天记录。
"""
from __future__ import annotations

import copy
import math
import re
import threading
import time
from collections import Counter
from dataclasses import replace
from functools import partial
from html import escape

from PyQt6.QtCore import QItemSelectionModel, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QBoxLayout, QGridLayout, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
                             QWidget, QSizePolicy, QMessageBox, QScrollArea, QTextEdit, QTabWidget)
from qfluentwidgets import (SubtitleLabel, CaptionLabel, BodyLabel, ComboBox, FlowLayout,
                            LineEdit, PushButton, PrimaryPushButton)

from ui.reply_quality_history import ConfirmedFollowup, ConfirmedReplyConversation, ConfirmedReplyScope

_PAGE_SIZE = 20
_MAX_REVIEW_REPLY_CHARS = 4000  # RiskReviewStore.update_reply persists at most 4000 characters.
_RECORD_TIME_HELP = "本地记录时间，缺失时可能由系统补填。平台消息时间须以平台记录为准。"
_COLUMNS = ("平台", "店铺", "买家", "买家对话", "回复内容", "操作", "记录时间")
_PLATFORM_NAMES = {"douyin": "抖音", "pinduoduo": "拼多多"}
_CONFIRMED_FILTER = "已确认发送"
_CONFIRMED_HISTORY = object()
_DISABLED_ROW_ACTION_STYLE = "QPushButton:disabled {background:#F1F4F8; color:#55677E; border-color:#DDE5EE;}"
_REVIEW_IDENTITY_FIELDS = ("key", "platform", "shop_id", "customer_uid")
_REVIEW_FIELDS = (*_REVIEW_IDENTITY_FIELDS, "session_id", "source_text", "reply_text",
                  "sent_at", "send_status", "status", "note", "edited_reply")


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


def _read_original_reply(record):
    """Recover only the original reply tied to this native message's send ledger."""
    key = record.get("key")
    platform, shop, buyer = (record.get(field) for field in ("platform", "shop_id", "customer_uid"))
    if (not isinstance(key, str) or re.fullmatch(r"[0-9a-f]{64}", key) is None
            or not isinstance(platform, str) or platform not in _PLATFORM_NAMES
            or not all(isinstance(value, str) and value.strip() for value in (shop, buyer))):
        return "缺少可核对的原消息标识。", ""

    try:
        from core.di_container import container
        from core.reception_record_lookup import record_timeline
        from database.db_manager import DatabaseManager
        database = container.get(DatabaseManager)
        timeline = record_timeline(database.get_session, message_key=key)
    except Exception:
        return "原发送记录读取失败，请重新打开后再试。", ""

    if not isinstance(timeline, dict):
        review_status = record.get("send_status")
        if review_status in ("SENT_UNVERIFIED", "ANSWER_PRESENT"):
            return f"复核记录 · {_send_status_text(review_status)}", ""
        return "本机暂无可关联的原发送记录。", ""
    if timeline.get("message_key") != key:
        return "原发送记录的消息标识待核验。", ""
    status = timeline.get("send_status")
    if status != "SENT":
        return _send_status_text(status if status in ("SENT_UNVERIFIED", "ANSWER_PRESENT") else None), ""

    events = timeline.get("events")
    if not isinstance(events, list) or any(
            not isinstance(event, dict) or event.get("shop_key") != shop or event.get("customer_uid") != buyer
            or event.get("platform") not in (None, "", platform) for event in events):
        return "原发送记录的店铺或买家归属待核验。", ""
    replies = [event.get("content") for event in events if event.get("role") == "assistant"]
    if len(replies) != 1 or not isinstance(replies[0], str) or not replies[0].strip():
        return "本机暂无唯一可核对的原回复。", ""

    recorded_at = _record_time(timeline.get("send_status_at"))
    return f"本机已发送记录 · {recorded_at}", replies[0]


def _load_confirmed_reply_history():
    from core.di_container import container
    from core.reception_auto_reply import DEFAULT_LEDGER_PATH
    from database.db_manager import DatabaseManager
    from ui.reply_quality_history import read_confirmed_replies

    return read_confirmed_replies(container.get(DatabaseManager).get_session, DEFAULT_LEDGER_PATH)


def _load_current_confirmed_conversation(reference):
    from core.di_container import container
    from core.reception_auto_reply import DEFAULT_LEDGER_PATH
    from database.db_manager import DatabaseManager
    from ui.reply_quality_history import read_current_confirmed_conversation

    return read_current_confirmed_conversation(
        container.get(DatabaseManager).get_session, DEFAULT_LEDGER_PATH, reference,
    )


class _OriginalReplyTab(QWidget):
    """Read a reply on demand and deliver the result only on the Qt thread."""

    _result_ready = pyqtSignal(str, str)

    def __init__(self, record, source_is_current, parent=None):
        super().__init__(parent)
        self._record = record
        self._source_is_current = source_is_current
        self._requested = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        self._status = CaptionLabel("正在读取本机发送记录…")
        self._status.setObjectName("qualityOriginalReplyStatus")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        self._status.setToolTip("时间来自本机发送账本。")
        layout.addWidget(self._status)
        self._reply = QTextEdit()
        self._reply.setObjectName("qualityOriginalReply")
        self._reply.setAccessibleName("已发送的原回复")
        self._reply.setReadOnly(True)
        layout.addWidget(self._reply, 1)
        self._result_ready.connect(self._show_result, Qt.ConnectionType.QueuedConnection)

    def load(self):
        if self._requested:
            return
        self._requested = True
        if not self._source_is_current():
            self._show_result("", "")
            return
        try:
            threading.Thread(target=self._read, name="quality-original-reply", daemon=True).start()
        except RuntimeError:
            self._show_result("原发送记录读取失败，请重新打开后再试。", "")

    def _read(self):
        try:
            self._result_ready.emit(*_read_original_reply(self._record))
        except RuntimeError:
            # The user may close the detail while its local read is running.
            pass

    def _show_result(self, status, text):
        if not self._source_is_current():
            status, text = "质检数据源已变化，请重新打开记录。", ""
        self._status.setText(status)
        self._reply.setPlainText(text)


class ReplyQualityUI(QFrame):
    """回复质检列表页：筛选、记录时间、分页和人工处理。"""

    reconciliation_requested = pyqtSignal(object)
    platform_answers_requested = pyqtSignal(object)
    model_diagnostics_requested = pyqtSignal()
    followup_requested = pyqtSignal(object)
    confirmed_conversation_requested = pyqtSignal(object)
    _history_ready = pyqtSignal(int, object)
    _confirmed_conversation_ready = pyqtSignal(object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("回复质检")
        self._store = None
        self._registry = None
        self._records: list[dict] = []
        self._records_store = None
        self._filtered: list[dict] = []
        self._page = 0
        self._narrow_table = False
        self._rendered_page_signature = None
        self._rendering_page = False
        self._deferred_render = None
        self._reload_generation = 0
        self._history_request = None
        self._conversation_request = None
        self._pending_marks = {}
        self._dashboard_history_scope = None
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
            QTableWidget#qualityTable::item:disabled { color:#52647A; }
            QTableWidget#qualityTable::item:disabled:selected { background:#E9EEF5; color:#34465C; }
            QTableWidget#qualityTable QHeaderView::section {
                background:#F3F7FC; color:#334459; border:0;
                border-bottom:1px solid #D7E3F0; padding:4px 6px;
            }
            QTableWidget#qualityTable QScrollBar:horizontal {
                background:#F3F7FC; height:10px; margin:0;
            }
            QTableWidget#qualityTable QScrollBar::handle:horizontal {
                background:#AEC2DA; border-radius:5px; min-width:28px;
            }
            QTableWidget#qualityTable QScrollBar::handle:horizontal:hover { background:#7896B8; }
            QTableWidget#qualityTable QScrollBar::add-line:horizontal,
            QTableWidget#qualityTable QScrollBar::sub-line:horizontal { width:0; }
            QTableWidget#qualityTable QScrollBar::add-page:horizontal,
            QTableWidget#qualityTable QScrollBar::sub-page:horizontal { background:transparent; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._page_scroll = QScrollArea(self)
        self._page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._page_scroll.setWidgetResizable(True)
        self._page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._page_scroll.setAccessibleName("回复质检页面")
        self._page_scroll.setStyleSheet("QScrollArea { background:transparent; border:0; }")
        content = QWidget()
        content.setObjectName("qualityPageContent")
        content.setStyleSheet("QWidget#qualityPageContent { background:transparent; }")
        self._page_scroll.setWidget(content)
        outer.addWidget(self._page_scroll)
        root = self._page_layout = QVBoxLayout(content)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(SubtitleLabel("回复质检"))
        description = CaptionLabel("复核风险回复，或查看能关联平台回执的本机自动回复。")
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
        self.status_filter.addItems(["待复核", "已处理", "全部", _CONFIRMED_FILTER])
        self.status_filter.setMinimumWidth(100)
        self.status_filter.currentTextChanged.connect(self._on_status_changed)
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
            label.setBuddy(field)
            field.setAccessibleName(label.text())
        self.search_button = PrimaryPushButton("搜索")
        self.search_button.clicked.connect(self._search_clicked)
        self.reset_button = PushButton("重置")
        self.reset_button.clicked.connect(self._reset_filters)
        self._arrange_filter_bar(self.width() < 1300, self.width() < 540)
        root.addWidget(filter_bar)

        self._followup_bar = QWidget()
        self._followup_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        history_actions = FlowLayout(self._followup_bar, needAni=False)
        history_actions.setContentsMargins(0, 0, 0, 0)
        history_actions.setHorizontalSpacing(12)
        history_actions.setVerticalSpacing(8)
        followup_controls = QWidget()
        followup_layout = QHBoxLayout(followup_controls)
        followup_layout.setContentsMargins(0, 0, 0, 0)
        followup_layout.addWidget(CaptionLabel("人工跟进"))
        self.followup_filter = ComboBox()
        self.followup_filter.setAccessibleName("按人工跟进情况筛选已确认回复")
        self.followup_filter.setToolTip("按能与平台回执核对的兜底及人工跟进记录筛选。")
        for label, value in (("全部已确认回复", None), ("已确认兜底", "fallback"), ("待人工跟进", "pending"),
                             ("生成失败待跟进", "generation"), ("跟进已处理", "handled")):
            self.followup_filter.addItem(label, userData=value)
        self.followup_filter.currentIndexChanged.connect(self._on_filter_changed)
        followup_layout.addWidget(self.followup_filter)
        history_actions.addWidget(followup_controls)
        self.platform_answers_button = PushButton("查看平台已有答复")
        self.platform_answers_button.setAccessibleName("在待对账中查看平台已有答复")
        self.platform_answers_button.setToolTip("沿用日期、平台、店铺和客服筛选，按本地账本更新时间核对。")
        self.platform_answers_button.clicked.connect(self._open_platform_answers)
        history_actions.addWidget(self.platform_answers_button)
        self._followup_bar.hide()
        root.addWidget(self._followup_bar)

        self._dashboard_scope_bar = QWidget()
        scope_layout = QHBoxLayout(self._dashboard_scope_bar)
        scope_layout.setContentsMargins(0, 0, 0, 0)
        self.dashboard_scope_label = CaptionLabel("")
        self.dashboard_scope_label.setTextFormat(Qt.TextFormat.PlainText)
        self.dashboard_scope_label.setWordWrap(True)
        self.dashboard_scope_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scope_layout.addWidget(self.dashboard_scope_label, 1)
        self.clear_dashboard_scope_button = PushButton("清除概览筛选")
        self.clear_dashboard_scope_button.clicked.connect(self._clear_dashboard_history)
        scope_layout.addWidget(self.clear_dashboard_scope_button)
        self._dashboard_scope_bar.hide()
        root.addWidget(self._dashboard_scope_bar)

        # 记录时间是本地字段，不冒充参考页的平台消息时间。
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setObjectName("qualityTable")
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.horizontalHeaderItem(6).setToolTip(_RECORD_TIME_HELP)
        self.table.cellDoubleClicked.connect(self._show_reply_details)
        self.table.setAccessibleDescription(
            "选中记录后按 Enter 查看详情。可横向滚动查看其余列。")
        self.table.horizontalScrollBar().setAccessibleName("横向查看质检表格其余列")
        open_details = QShortcut(self.table)
        open_details.setKeys([QKeySequence(Qt.Key.Key_Return), QKeySequence(Qt.Key.Key_Enter)])
        open_details.setContext(Qt.ShortcutContext.WidgetShortcut)
        open_details.setAutoRepeat(False)
        open_details.activated.connect(self._open_selected_reply_details)
        for column in (3, 4):
            self.table.horizontalHeaderItem(column).setToolTip("双击对话或回复可查看详情。")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setTabKeyNavigation(False)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(72)
        self._update_table_minimum_height()
        self.table.horizontalHeader().geometriesChanged.connect(self._update_table_minimum_height)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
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

        # Keep paging reachable while the filters and table scroll together.
        pager = QHBoxLayout()
        pager.setContentsMargins(24, 4, 24, 8)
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
        outer.addLayout(pager)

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
        status_row.setContentsMargins(24, 0, 24, 8)
        outer.addLayout(status_row)

        self._timer = QTimer(self)
        self._timer.setInterval(15000)
        self._timer.timeout.connect(self.reload)
        self._history_ready.connect(self._finish_history_request, Qt.ConnectionType.QueuedConnection)
        self._confirmed_conversation_ready.connect(
            self._finish_confirmed_conversation, Qt.ConnectionType.QueuedConnection,
        )
        self.table.itemSelectionChanged.connect(self._on_record_selection_changed)
        self.reload()

    def showEvent(self, event):
        super().showEvent(event)
        self._timer.start()
        self.reload()

    def hideEvent(self, event):
        self._timer.stop()
        self._cancel_confirmed_conversation()
        super().hideEvent(event)

    def _arrange_filter_bar(self, compact, narrow=False):
        mode = 'narrow' if narrow else 'compact' if compact else 'wide'
        if self._filter_layout_mode == mode:
            return
        self._filter_layout_mode = mode
        self._filter_compact = compact
        self.search_edit.setMinimumWidth(100 if narrow else 180 if compact else 220)
        for field in (self.platform_filter, self.shop_filter):
            field.setMinimumWidth(100 if compact else 120)
        layout = self._filter_layout
        layout.setContentsMargins(16, 6 if narrow else 10, 16, 6 if narrow else 10)
        layout.setVerticalSpacing(4 if narrow else 8)
        root = self._page_layout
        root.setContentsMargins(24, 16 if narrow else 20, 24, 16 if narrow else 20)
        root.setSpacing(10 if narrow else 12)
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
        if narrow:
            for button in (self.search_button, self.reset_button):
                layout.setAlignment(button, Qt.AlignmentFlag.AlignLeft)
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
            self._arrange_filter_bar(width < 1300, width < 540)
        if hasattr(self, 'table'):
            self._arrange_table_columns(event.size().width() < 800)
            stack_actions = event.size().width() < 540
            if getattr(self, '_stack_row_actions', False) != stack_actions:
                self._stack_row_actions = stack_actions
                for row in range(self.table.rowCount()):
                    cell = self.table.cellWidget(row, 5)
                    if isinstance(cell, QFrame) and isinstance(cell.layout(), QBoxLayout):
                        cell.layout().setDirection(self._row_action_direction())
                self._resize_row_action_column()

    def _update_table_minimum_height(self):
        table = self.table
        header = table.horizontalHeader()
        header_height = header.height() if header.isVisible() else header.sizeHint().height()
        minimum = (table.verticalHeader().defaultSectionSize() + header_height
                   + table.horizontalScrollBar().sizeHint().height() + 2 * table.frameWidth())
        if table.minimumHeight() != minimum:
            table.setMinimumHeight(minimum)


    def _row_action_direction(self):
        return (QBoxLayout.Direction.TopToBottom if getattr(self, '_stack_row_actions', False)
                else QBoxLayout.Direction.LeftToRight)

    def _resize_row_action_column(self):
        self.table.resizeColumnToContents(5)
        # The table item style reserves four pixels on each side of cell widgets.
        self.table.setColumnWidth(5, self.table.columnWidth(5) + 8)

    def _arrange_table_columns(self, narrow):
        if self._narrow_table == narrow:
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

    def _showing_confirmed(self):
        return self.status_filter.currentText() == _CONFIRMED_FILTER

    def _active_record_source(self):
        return _CONFIRMED_HISTORY if self._showing_confirmed() else self._store

    def reload(self):
        """重读当前记录来源并套用已提交的筛选。"""
        if self._showing_confirmed():
            self._reload_confirmed()
            return
        self._reload_generation += 1
        generation = self._reload_generation
        if self._store is None:
            self._try_bind_store()
        store = self._store
        def current():
            return self._reload_generation == generation and self._active_record_source() is store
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
        self._apply_loaded_records(store, records, current)

    def _reload_confirmed(self):
        if self._records_store is not _CONFIRMED_HISTORY or not self.table.isEnabled():
            self.table.setEnabled(False)
            self.status_note.setText("正在读取本机回执与聊天记录…")
            self._apply_filters(preserve_page=self._records_store is _CONFIRMED_HISTORY)
        if self._history_request is not None:
            return
        self._reload_generation += 1
        generation = self._history_request = self._reload_generation
        try:
            threading.Thread(target=self._read_history, args=(generation,), daemon=True).start()
        except RuntimeError:
            self._finish_history_request(generation, ("error", []))

    def _read_history(self, generation):
        try:
            records = _load_confirmed_reply_history()
            result = ("ready", records) if records is not None else ("unavailable", [])
        except Exception:
            result = ("error", [])
        try:
            self._history_ready.emit(generation, result)
        except RuntimeError:
            pass  # The workbench can close while its read-only query is running.

    def _finish_history_request(self, generation, result):
        if self._history_request != generation:
            return
        self._history_request = None
        if not self._showing_confirmed():
            return
        if self._reload_generation != generation:
            self.reload()
            return
        status, records = result
        if status != "ready":
            message = ("本机回执来源尚未建立。" if status == "unavailable"
                       else "已确认回复读取失败，请重新读取。")
            self._show_source_error(message)
            return
        self._apply_loaded_records(_CONFIRMED_HISTORY, records, lambda: (
            self._showing_confirmed() and self._reload_generation == generation
        ))

    def _apply_loaded_records(self, store, records, current):
        confirmed = store is _CONFIRMED_HISTORY
        if not confirmed and not records and self._records and self._records_store is store:
            # [] can also mean a read error in RiskReviewStore. The previous
            # rows are stale: retain the operator's context but disallow edits.
            self.table.setEnabled(False)
            self.retry_button.show()
            self.status_note.setText("未读取到质检记录，可能为空或读取异常；保留上次显示，操作已暂停，请核对数据源。")
            self._render_page_now(preserve_scroll=True)
            return
        same_source = self._records_store is store
        checked_marks = False
        if records and not confirmed:
            checked_marks = any(source is store for source in self._pending_marks.values())
            self._pending_marks.clear()
        self._records = records
        self._records_store = store
        self.table.setEnabled(True)
        self.retry_button.setVisible(not records and not confirmed)
        # The current store returns [] both for a valid empty queue and for
        # several read/parse failures. Do not present that as confirmed empty.
        if confirmed:
            self.status_note.setText("" if records else "暂无可关联的已确认自动回复。")
        elif checked_marks:
            self.status_note.setText("已重新读取标记结果，请按列表中的当前状态处理。")
        else:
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
        if self._records_store is self._active_record_source() and self._records:
            self.status_note.setText(message + " 保留上次显示，操作已暂停。")
            self._render_page_now(preserve_scroll=True)
            return
        self.status_note.setText(message)
        self._records_store = None
        self._records = []
        self._shop_names = {}
        self._apply_filters()

    def _sync_platform_options(self):
        current = self.platform_filter.currentData()
        seen = set(_PLATFORM_NAMES) if self._showing_confirmed() else set()
        options = [("全部平台", None)]
        if self._showing_confirmed():
            options.extend((label, platform) for platform, label in _PLATFORM_NAMES.items())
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

    def _on_status_changed(self, *_args):
        self._cancel_confirmed_conversation()
        confirmed = self._showing_confirmed()
        self._followup_bar.setVisible(confirmed)
        if self._narrow_table and confirmed != (self._records_store is _CONFIRMED_HISTORY):
            self.table.horizontalScrollBar().setValue(0)
        if not confirmed:
            self._set_dashboard_history_scope(None)
        if confirmed or self._records_store is _CONFIRMED_HISTORY or self._history_request is not None:
            self.reload()
        else:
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
        if self._showing_confirmed():
            scopes.update(scope for scope in self._shop_names
                          if scope[0] in _PLATFORM_NAMES and (not platform or platform == scope[0]))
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

    def _open_platform_answers(self):
        if not self._showing_confirmed():
            return
        scope = self._dashboard_history_scope or ConfirmedReplyScope(None, None)
        if scope.shop is None:
            platform = self.platform_filter.currentData() or scope.platform
            shop = self.shop_filter.currentData()
            if scope.platform is not None and platform != scope.platform:
                self.status_note.setText("平台筛选超出当前范围，请重新选择。")
                return
            try:
                scope = replace(scope, platform=platform, shop=shop,
                                shop_label=self.shop_filter.currentText() if shop else "")
            except ValueError:
                self.status_note.setText("店铺与平台筛选需要重新核对。")
                return
        self.platform_answers_requested.emit(scope)

    def show_dashboard_history(self, scope):
        """Open scoped automatic-reply receipts, with search available inside the scope."""
        if not isinstance(scope, ConfirmedReplyScope):
            return False
        self._set_dashboard_history_scope(scope)
        self._reset_filters_to(self.status_filter.findText(_CONFIRMED_FILTER))
        return True

    def _set_dashboard_history_scope(self, scope):
        self._dashboard_history_scope = scope
        if scope is not None:
            self.dashboard_scope_label.setText(scope.description())
            self.dashboard_scope_label.setToolTip("按本机回执登记时间筛选，并核对本机自动回复正文。")
        shop_locked = scope is not None and scope.shop is not None
        for control in (self._platform_label, self.platform_filter, self._shop_label, self.shop_filter):
            control.setVisible(not shop_locked)
        self._dashboard_scope_bar.setVisible(scope is not None)

    def _clear_dashboard_history(self):
        self._set_dashboard_history_scope(None)
        self._apply_filters()

    def _reset_filters(self):
        self._set_dashboard_history_scope(None)
        self._reset_filters_to(0)

    def _reset_filters_to(self, status_index):
        was_confirmed = self._showing_confirmed()
        previous_platform_filter_signals = self.platform_filter.blockSignals(True)
        previous_shop_filter_signals = self.shop_filter.blockSignals(True)
        previous_status_filter_signals = self.status_filter.blockSignals(True)
        previous_followup_filter_signals = self.followup_filter.blockSignals(True)
        self.search_edit.setText("")
        self.buyer_edit.setText("")
        self._applied_keyword = ""
        self._applied_buyer = ""
        self._pending_shop_reset = False
        self.platform_filter.setCurrentIndex(0)
        self.shop_filter.setCurrentIndex(0)
        self.status_filter.setCurrentIndex(status_index)
        self.followup_filter.setCurrentIndex(0)
        if self._narrow_table and was_confirmed != self._showing_confirmed():
            self.table.horizontalScrollBar().setValue(0)
        self._followup_bar.setVisible(self._showing_confirmed())
        self.platform_filter.blockSignals(previous_platform_filter_signals)
        self.shop_filter.blockSignals(previous_shop_filter_signals)
        self.status_filter.blockSignals(previous_status_filter_signals)
        self.followup_filter.blockSignals(previous_followup_filter_signals)
        self._sync_shop_options()
        self._apply_filters()
        if was_confirmed or self._showing_confirmed():
            self.reload()

    def _apply_filters(self, *, preserve_page=False):
        platform = self.platform_filter.currentData()
        status = self.status_filter.currentText()
        shop = self.shop_filter.currentData()
        keyword = self._applied_keyword
        buyer = self._applied_buyer
        confirmed = self._showing_confirmed()
        history_scope = self._dashboard_history_scope if confirmed else None
        followup_filter = self.followup_filter.currentData() if confirmed else None
        result = []
        active_records = self._records if confirmed == (self._records_store is _CONFIRMED_HISTORY) else ()
        for item in active_records:
            if history_scope is not None and not history_scope.includes(item):
                continue
            if platform and item.get("platform") != platform:
                continue
            if shop and (str(item.get('platform') or ''), str(item.get('shop_id') or '')) != shop:
                continue
            if status == "待复核" and item.get("status") == "done":
                continue
            if status == "已处理" and item.get("status") != "done":
                continue
            if followup_filter is not None:
                followup = item.get("followup")
                if not isinstance(followup, ConfirmedFollowup):
                    continue
                if followup_filter != "fallback" and followup.handled != (followup_filter == "handled"):
                    continue
                if followup_filter == "generation" and followup.reason != "generation_unavailable":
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
            self._cancel_confirmed_conversation()
            self._page = 0
        self._render_page(preserve_scroll=preserve_page)

    def _turn_page(self, delta):
        total_pages = max(1, (len(self._filtered) + _PAGE_SIZE - 1) // _PAGE_SIZE)
        new_page = max(0, min(total_pages - 1, self._page + delta))
        if new_page != self._page:
            self._cancel_confirmed_conversation()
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
        selected_column = self.table.currentColumn()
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
            prefix = "" if self.table.isEnabled() else "上次读取 · "
            self.page_label.setText(f"{prefix}第 {self._page + 1} / {total_pages} 页 · 共 {total} 条")
        elif not self.table.isEnabled():
            self.page_label.setText("当前记录待核对")
        elif self._showing_confirmed() and self.followup_filter.currentData() and self.table.isEnabled():
            self.page_label.setText("没有符合当前筛选条件的兜底回复"
                                    if self.followup_filter.currentData() == "fallback"
                                    else "没有符合当前筛选条件的跟进记录")
        elif self._dashboard_history_scope is not None and self.table.isEnabled():
            self.page_label.setText("此范围暂无可核对的自动回复")
        else:
            has_active_records = self._showing_confirmed() == (self._records_store is _CONFIRMED_HISTORY) and self._records
            self.page_label.setText("没有符合筛选条件的记录" if has_active_records else "暂无可显示记录")
        self.prev_button.setEnabled(self._page > 0)
        self.next_button.setEnabled(self._page < total_pages - 1)

        displayed_store = self._records_store
        signature = (self._page, [(copy.deepcopy(item), self._shop_name(item.get('platform'), item.get('shop_id')),
                                  self._mark_is_pending(displayed_store, item.get("key")))
                                  for item in chunk])
        if signature == self._rendered_page_signature:
            if not preserve_scroll:
                vertical_scrollbar.setValue(0)
            return
        self._rendered_page_signature = None

        self.table.setRowCount(0)
        self.table.setRowCount(len(chunk))
        confirmed = displayed_store is _CONFIRMED_HISTORY
        for row_idx, item in enumerate(chunk):
            followup = item.get("followup") if confirmed else None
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
            time_item.setToolTip("本机核对并登记平台回执的时间。" if confirmed else _RECORD_TIME_HELP)
            source_item = QTableWidgetItem(str(item.get("source_text") or ""))
            source_item.setToolTip(_literal_tooltip(item.get("source_text") or ""))
            if confirmed and not source_item.text():
                source_item.setText("未记录买家原文")
            reply_text = str(item.get("reply_text") or "")
            reply_item = QTableWidgetItem(reply_text)
            send_status = _send_status_text(item.get("send_status"))
            shop_id = str(item.get("shop_id") or "")
            shop_scope = shop_item.text()
            if shop_id and shop_id != shop_scope:
                shop_scope = f"{shop_scope}（{shop_id}）"
            buyer_scope = buyer_item.text()
            if buyer_nickname and buyer_uid and buyer_uid != buyer_nickname:
                buyer_scope = f"{buyer_scope}（{buyer_uid}）"
            row_scope = f"{platform_item.text()} · {shop_scope} · 买家 {buyer_scope}"
            send_context = "平台已确认这条回复出站。买家收件和阅读状态需另行核对。" if confirmed else f"本地发送记录：{send_status}"
            reply_context = f"{send_context}\n{row_scope}"
            if confirmed and isinstance(followup, ConfirmedFollowup):
                reason = ("AI 未能生成有效答复，已发送兜底话术。"
                          if followup.reason == "generation_unavailable" else "已发送兜底话术。")
                reply_context += f"\n{reason}"
                reply_item.setText(f"兜底回复：{reply_text}")
            if followup is not None:
                reply_context += "\n人工跟进已处理。" if followup.handled else "\n待人工跟进。"
            if item.get("edited_reply") is True:
                reply_item.setText(f"人工修正：{reply_text}")
                reply_context += "\n当前显示人工修正文本；上方状态对应原回复记录。"
            # OneDesk 1:1（E10）：内容自动质检标注（广告法/承诺/夸大/长度）
            try:
                from core.reply_quality_check import check_reply, dedupe_terms
                issues = dedupe_terms(check_reply(reply_text))
            except Exception:
                issues = []
            if issues:
                summary = "；".join(f"{i['kind_label']}「{i['term']}」" for i in issues)
                reply_item.setText(f"质检提示：{reply_item.text()}")
                reply_context += f"\n质检问题：{summary}"
                reply_item.setForeground(QColor("#B42318"))
            reply_item.setToolTip(_literal_tooltip(f"{reply_context}\n\n{reply_text}"))
            reply_item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, reply_context)
            reply_item.setData(Qt.ItemDataRole.AccessibleTextRole, reply_item.text())
            self.table.setItem(row_idx, 0, platform_item)
            self.table.setItem(row_idx, 1, shop_item)
            self.table.setItem(row_idx, 2, buyer_item)
            self.table.setItem(row_idx, 3, source_item)
            self.table.setItem(row_idx, 4, reply_item)
            self.table.setItem(row_idx, 6, time_item)
            if selected_key is not None and item.get("key") == selected_key:
                self.table.selectRow(row_idx)
                if self.table.item(row_idx, selected_column) is not None:
                    self.table.setCurrentCell(row_idx, selected_column, QItemSelectionModel.SelectionFlag.NoUpdate)
            key = item.get("key")
            displayed_item = copy.deepcopy(item)
            platform_item.setData(Qt.ItemDataRole.UserRole + 1, displayed_item)
            if confirmed or item.get("status") == "done":
                details_text = "查看" if confirmed else ("已修正" if item.get("edited_reply") else "已处理")
                needs_followup = followup is not None and not followup.handled
                if needs_followup:
                    details_text = "待跟进"
                details_button = QPushButton(details_text)
                if confirmed:
                    details_button.setMinimumSize(52, 28)
                details_button.setStyleSheet(
                    "QPushButton {color:#197A67; background:transparent; font-size:12px; border:1px solid transparent;}"
                    "QPushButton:hover {background:#E8F6F2;}"
                    "QPushButton:focus {border-color:#197A67;}"
                    + _DISABLED_ROW_ACTION_STYLE
                )
                if confirmed:
                    details_button.setAccessibleName("查看待人工跟进的回复" if needs_followup else "查看已确认回复")
                else:
                    details_button.setAccessibleName(f"查看{details_text}的记录")
                details_button.setAccessibleDescription(row_scope)
                details_hint = "查看买家问题与已确认回复。" if confirmed else "查看质检详情与原发送记录。"
                details_button.setToolTip(_literal_tooltip(f"{details_hint}\n{row_scope}"))
                details_button.clicked.connect(
                    lambda _checked, k=key, it=displayed_item, store=displayed_store:
                    self._dispatch_displayed_action(store, partial(self._edit_reply, read_only=True), k, it))
                self.table.setCellWidget(row_idx, 5, details_button)
            else:
                pending_mark = self._mark_is_pending(displayed_store, key)
                cell = QFrame()
                cell_layout = QBoxLayout(self._row_action_direction(), cell)
                cell_layout.setContentsMargins(4, 2, 4, 2)
                cell_layout.setSpacing(6)
                edit_button = QPushButton("修改")
                edit_button.setAccessibleDescription(row_scope)
                edit_button.setToolTip(_literal_tooltip(row_scope))
                edit_button.setStyleSheet(
                    "QPushButton { background:#EFE9FF; color:#6938EF; border:1px solid #D9CCFF;"
                    " border-radius:6px; padding:4px 10px; font-size:12px; }"
                    "QPushButton:hover { background:#E5DAFF; }"
                    "QPushButton:focus { border-color:#6938EF; }"
                    + _DISABLED_ROW_ACTION_STYLE
                )
                edit_button.clicked.connect(
                    lambda _checked, k=key, it=displayed_item, store=displayed_store:
                    self._dispatch_displayed_action(store, self._edit_reply, k, it))
                done_button = QPushButton("标记待核验" if pending_mark else "标记已处理")
                done_button.setAccessibleDescription(row_scope)
                done_button.setToolTip(_literal_tooltip(row_scope))
                done_button.setStyleSheet(
                    "QPushButton { background:#DCEBFF; color:#4265F5; border:1px solid #C8DDF4;"
                    " border-radius:6px; padding:4px 6px; font-size:12px; }"
                    "QPushButton:hover { background:#C8DFFF; }"
                    "QPushButton:focus { border-color:#4265F5; }"
                    + _DISABLED_ROW_ACTION_STYLE
                )
                done_button.ensurePolished()
                # Include horizontal padding and borders when the action column is stacked.
                done_button.setMinimumWidth(done_button.fontMetrics().horizontalAdvance(done_button.text()) + 14)
                done_button.clicked.connect(
                    lambda _checked, k=key, it=displayed_item, store=displayed_store:
                    self._dispatch_displayed_action(store, self._mark_done, k, it))
                if pending_mark:
                    hint = f"标记结果待核验，请先重新读取。\n{row_scope}"
                    for button in (edit_button, done_button):
                        button.setEnabled(False)
                        button.setAccessibleDescription(hint)
                        button.setToolTip(_literal_tooltip(hint))
                cell_layout.addWidget(edit_button)
                cell_layout.addWidget(done_button)
                self.table.setCellWidget(row_idx, 5, cell)
                QWidget.setTabOrder(edit_button, done_button)
        self._resize_row_action_column()
        vertical_scrollbar.setValue(old_vertical_scroll)
        current = self.table.currentItem()
        if preserve_scroll and current is not None and current.isSelected():
            self.table.scrollToItem(self.table.item(current.row(), 0))
        horizontal_scrollbar.setValue(old_horizontal_scroll)
        self._rendered_page_signature = signature

    def _dispatch_displayed_action(self, store, action, key, item):
        if store is None or store is not self._active_record_source() or not self.table.isEnabled():
            self.status_note.setText("质检数据源已变化或不可用，请刷新后重新核对。")
            return
        if store is _CONFIRMED_HISTORY:
            if self._history_record_is_current(item):
                self._edit_reply(key, item, read_only=True, confirmed=True)
            else:
                self.status_note.setText("回执记录已变化，请重新选择。")
            return
        action(key, item)

    def _history_record_is_current(self, item):
        return (self._showing_confirmed() and self._records_store is _CONFIRMED_HISTORY
                and self.table.isEnabled() and item in self._records and item in self._filtered)

    def _on_record_selection_changed(self):
        if not self._rendering_page:
            self._cancel_confirmed_conversation()

    def _cancel_confirmed_conversation(self):
        if self._conversation_request is not None:
            self._conversation_request = None
            if self.status_note.text() == "正在核对原会话…":
                self.status_note.clear()

    def _open_confirmed_conversation(self, item):
        if not self._history_record_is_current(item):
            self.status_note.setText("回执记录已变化，请刷新后重新核对。")
            return
        request = self._conversation_request = object()
        self.status_note.setText("正在核对原会话…")
        try:
            threading.Thread(target=self._read_confirmed_conversation, args=(request, item), daemon=True).start()
        except RuntimeError:
            self._finish_confirmed_conversation(request, item, None)

    def _read_confirmed_conversation(self, request, item):
        try:
            link = _load_current_confirmed_conversation(item["confirmed_conversation"])
        except Exception:
            link = None
        try:
            self._confirmed_conversation_ready.emit(request, item, link)
        except RuntimeError:
            pass

    def _finish_confirmed_conversation(self, request, item, link):
        if self._conversation_request is not request:
            return
        self._cancel_confirmed_conversation()
        if not self._history_record_is_current(item):
            self.status_note.setText("回执记录已变化，请重新选择。")
        elif link != item["confirmed_conversation"].conversation:
            self.status_note.setText("原会话回执已变化或暂不可用，请重新读取。")
        else:
            self.confirmed_conversation_requested.emit(link)

    def _review_source_is_current(self, store, history_origin=None):
        if store is None or self._store is not store or not self.table.isEnabled():
            return False
        if history_origin is not None:
            return self._history_record_is_current(history_origin)
        return self._active_record_source() is store and self._records_store is store

    def _linked_review(self, store, history_item):
        identity = tuple(history_item.get(field) for field in _REVIEW_IDENTITY_FIELDS)
        if (not all(isinstance(value, str) and value.strip() for value in identity)
                or not self._review_source_is_current(store, history_item)):
            return None
        try:
            for row in _read_review_records(store):
                if (tuple(row.get(field) for field in _REVIEW_IDENTITY_FIELDS) == identity
                        and row.get("status") in ("pending", "done")
                        and self._review_source_is_current(store, history_item)):
                    return copy.deepcopy(row)
        except Exception:
            return None
        return None

    def _record_is_current(self, store, key, original_item, *, history_origin=None):
        try:
            if not isinstance(key, str) or not key or not self._review_source_is_current(store, history_origin):
                return False
            records = _read_review_records(store)
            matches = [row for row in records if row["key"] == key]
            return (len(matches) == 1 and self._review_source_is_current(store, history_origin)
                    and all(matches[0].get(field) == original_item.get(field) for field in _REVIEW_FIELDS))
        except Exception:
            return False

    def _open_selected_reply_details(self):
        current = self.table.currentItem()
        if current is not None and current.isSelected():
            self._show_reply_details(current.row(), 3)

    def _show_reply_details(self, row, column):
        if column not in (3, 4):
            return
        record_cell = self.table.item(row, 0)
        if record_cell is None:
            return
        displayed_record = record_cell.data(Qt.ItemDataRole.UserRole + 1)
        if displayed_record is not None:
            self._dispatch_displayed_action(self._records_store, partial(self._edit_reply, read_only=True),
                                            displayed_record.get("key"), displayed_record)

    def _edit_reply(self, key, item, *, read_only=False, confirmed=False, history_origin=None):
        self._cancel_confirmed_conversation()
        """修改回复内容弹窗（OneDesk 1:1 ReplyQualityEditDialogWindow）。

        原程序结构：买家问题（只读）→ 当前回复（只读）→ 修改后的回复
        （可编辑）→「添加到策略知识库，下次遇到类似问题使用此回复」复选框
        → 取消/保存。本项目通过 update_reply(mark_done=True) 写入修正并结案。自动质检摘要为本项目增强，置于
        修改栏上方。
        """
        from PyQt6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QScrollArea,
                                     QPlainTextEdit, QPushButton,
                                     QVBoxLayout)
        from core.reply_quality_check import check_reply, dedupe_terms
        from ui.theme import TOKENS

        original_store = self._store
        if not read_only and self._mark_is_pending(original_store, key):
            self._show_pending_mark_hint(original_store)
            return
        original_item = copy.deepcopy(item)

        dialog = QDialog(self)
        dialog.setObjectName("qualityReplyDialog")
        dialog.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        dialog.setWindowTitle("查看已确认回复" if confirmed else ("查看质检记录" if read_only else "修改回复内容"))
        dialog.resize(560, 520)
        dialog.setStyleSheet(f"""
            QDialog#qualityReplyDialog {{ background-color:{TOKENS.panel}; color:{TOKENS.text}; }}
            QScrollArea#qualityEditScroll, QWidget#qualityEditContent {{ background-color:{TOKENS.panel}; }}
            QDialog#qualityReplyDialog QLabel {{ color:{TOKENS.text}; }}
            QDialog#qualityReplyDialog QLabel#qualityOriginalReplyStatus {{ color:{TOKENS.muted}; }}
            QTabWidget#qualityReplyTabs::pane {{ border:0; }}
            QTabWidget#qualityReplyTabs QTabBar::tab {{
                background:transparent; color:{TOKENS.muted};
                border:0; border-bottom:2px solid transparent; padding:6px 12px;
            }}
            QTabWidget#qualityReplyTabs QTabBar::tab:selected {{
                color:{TOKENS.text}; border-bottom-color:{TOKENS.blue};
            }}
            QTabWidget#qualityReplyTabs QTabBar::tab:hover,
            QTabWidget#qualityReplyTabs QTabBar::tab:selected:focus {{ background:{TOKENS.mist}; }}
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(8)
        editor_layout = layout
        if not read_only:
            available = dialog.screen().availableGeometry()
            dialog.resize(min(560, max(1, available.width() - 24)),
                          min(520, max(1, available.height() - 48)))
            editor_scroll = QScrollArea(dialog)
            editor_scroll.setObjectName("qualityEditScroll")
            editor_scroll.setAccessibleName("质检回复编辑内容")
            editor_scroll.setWidgetResizable(True)
            editor_scroll.setFrameShape(QFrame.Shape.NoFrame)
            editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            editor = QWidget()
            editor.setObjectName("qualityEditContent")
            editor.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            editor_layout = QVBoxLayout(editor)
            editor_layout.setContentsMargins(0, 0, 0, 0)
            editor_layout.setSpacing(layout.spacing())
            editor_scroll.setWidget(editor)
            layout.addWidget(editor_scroll, 1)

        question_label = QLabel("买家问题")
        question_label.setStyleSheet("font-size:13px;")
        editor_layout.addWidget(question_label)
        source_view = QTextEdit()
        source_view.setObjectName("qualityEditSource")
        source_view.setAccessibleName("买家问题")
        source_view.setPlainText(str(item.get("source_text") or ""))
        source_view.setReadOnly(True)
        source_view.setPlaceholderText("未记录买家原文" if confirmed else "暂无买家问题")
        source_view.setMaximumHeight(120 if read_only else 82)
        editor_layout.addWidget(source_view)

        reply_text = str(item.get("reply_text") or "")
        current_view = QTextEdit()
        current_view.setObjectName("qualityEditCurrentReply")
        current_view.setAccessibleName("已确认回复" if confirmed else "当前质检回复")
        current_view.setPlainText(reply_text)
        current_view.setReadOnly(True)
        current_view.setPlaceholderText("暂无回复内容")

        if read_only:
            selected_review = None
            selected_reconciliation = None
            selected_followup = None
            open_confirmed = False
            open_model_diagnostics = False
            actions = QHBoxLayout()
            actions.addStretch(1)
            if confirmed:
                receipt_time = QLabel(f"平台已确认出站 · {_record_time(item.get('sent_at'))}\n买家收件和阅读状态需另行核对。")
                receipt_time.setWordWrap(True)
                layout.addWidget(receipt_time)
                layout.addWidget(current_view, 1)
                followup = original_item.get("followup")
                if followup is not None:
                    from core.reception_followup import REASON_LABELS

                    state = "跟进已处理" if followup.handled else "待人工跟进"
                    reason = REASON_LABELS.get(followup.reason, "需要人工核实")
                    source = "兜底回复 · " if isinstance(followup, ConfirmedFollowup) else ""
                    followup_status = CaptionLabel(f"{source}{state} · {reason}")
                    followup_status.setObjectName("qualityFollowupStatus")
                    followup_status.setWordWrap(True)
                    layout.addWidget(followup_status)
                    if isinstance(followup, ConfirmedFollowup) and followup.reason == "generation_unavailable":
                        model_button = PushButton("检查模型生成")
                        model_button.setObjectName("qualityModelDiagnostics")
                        model_button.setToolTip("打开网络诊断中的主模型生成测试。")
                        layout.addWidget(model_button, 0, Qt.AlignmentFlag.AlignLeft)

                        def open_model_check():
                            nonlocal open_model_diagnostics
                            open_model_diagnostics = True
                            dialog.accept()

                        model_button.clicked.connect(open_model_check)
                    if not followup.handled:
                        followup_button = QPushButton("打开原会话")
                        followup_button.setObjectName("qualityOpenFollowup")
                        actions.addWidget(followup_button)

                        def open_followup():
                            nonlocal selected_followup
                            selected_followup = followup
                            dialog.accept()

                        followup_button.clicked.connect(open_followup)
                reference = original_item.get("confirmed_conversation")
                if (followup is None or followup.handled) and isinstance(reference, ConfirmedReplyConversation):
                    conversation_button = QPushButton("打开原会话")
                    conversation_button.setObjectName("qualityOpenConfirmedConversation")
                    actions.addWidget(conversation_button)

                    def open_original():
                        nonlocal open_confirmed
                        open_confirmed = True
                        dialog.accept()

                    conversation_button.clicked.connect(open_original)
                linked_review = self._linked_review(original_store, original_item)
                if linked_review is not None:
                    review_button = QPushButton("查看复核" if linked_review["status"] == "done" else "进入复核")
                    review_button.setObjectName("qualityLinkedReview")
                    link_notice = CaptionLabel("")
                    link_notice.setWordWrap(True)
                    link_notice.hide()
                    layout.addWidget(link_notice)
                    actions.addWidget(review_button)

                    def open_linked_review():
                        nonlocal selected_review
                        current_review = self._linked_review(original_store, original_item)
                        if current_review != linked_review:
                            link_notice.setText("复核记录已变化，请重新打开查看。")
                            link_notice.show()
                            review_button.setEnabled(False)
                            return
                        selected_review = current_review
                        dialog.accept()

                    review_button.clicked.connect(open_linked_review)
            else:
                tabs = QTabWidget()
                tabs.setObjectName("qualityReplyTabs")
                tabs.setDocumentMode(True)
                tabs.addTab(current_view, "人工修正" if item.get("edited_reply") is True else "质检回复")
                original_tab = _OriginalReplyTab(original_item, lambda: (
                    self._review_source_is_current(original_store, history_origin)
                ))
                original_index = tabs.addTab(original_tab, "原发送记录")
                tabs.currentChanged.connect(lambda index: original_tab.load() if index == original_index else None)
                layout.addWidget(tabs, 1)
                if original_item.get("send_status") in ("SENT_UNVERIFIED", "ANSWER_PRESENT"):
                    from ui.reply_quality_history import ReconciliationTarget

                    target = ReconciliationTarget.from_review(original_item)
                    if target is not None:
                        reconciliation_button = QPushButton("查看发送对账")
                        reconciliation_button.setObjectName("qualityOpenReconciliation")
                        actions.addWidget(reconciliation_button)
                        reconciliation_notice = CaptionLabel("")
                        reconciliation_notice.setWordWrap(True)
                        reconciliation_notice.hide()
                        layout.addWidget(reconciliation_notice)

                        def open_reconciliation():
                            nonlocal selected_reconciliation
                            if not self._record_is_current(original_store, key, original_item,
                                                           history_origin=history_origin):
                                reconciliation_notice.setText("复核记录已变化，请刷新后再查看。")
                                reconciliation_notice.show()
                                reconciliation_button.setEnabled(False)
                                return
                            selected_reconciliation = target
                            dialog.accept()

                        reconciliation_button.clicked.connect(open_reconciliation)
            close_button = QPushButton("关闭")
            close_button.clicked.connect(dialog.reject)
            actions.addWidget(close_button)
            layout.addLayout(actions)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()
            if open_model_diagnostics:
                if self._history_record_is_current(original_item):
                    self.model_diagnostics_requested.emit()
                else:
                    self.status_note.setText("回执记录已变化，请刷新后重新核对。")
                return
            if open_confirmed:
                self._open_confirmed_conversation(original_item)
                return
            if selected_followup is not None:
                if self._history_record_is_current(original_item):
                    self.followup_requested.emit(selected_followup)
                else:
                    self.status_note.setText("回执记录已变化，请刷新后重新核对。")
                return
            if selected_reconciliation is not None:
                if self._record_is_current(original_store, key, original_item, history_origin=history_origin):
                    self.reconciliation_requested.emit(selected_reconciliation)
                else:
                    self.status_note.setText("复核记录已变化，请刷新后再查看。")
                return
            if selected_review is not None:
                if self._record_is_current(original_store, key, selected_review, history_origin=original_item):
                    self._edit_reply(key, selected_review, read_only=selected_review["status"] == "done",
                                     history_origin=original_item)
                else:
                    self.status_note.setText("复核记录已变化，请重新打开查看。")
            return

        current_label = QLabel("当前回复")
        current_label.setStyleSheet("font-size:13px;")
        editor_layout.addWidget(current_label)
        current_view.setMaximumHeight(96)
        editor_layout.addWidget(current_view)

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
            editor_layout.addWidget(issues_area)

        modified_label = QLabel("修改后的回复")
        modified_label.setStyleSheet("font-size:13px;")
        editor_layout.addWidget(modified_label)
        reply_edit = QPlainTextEdit(reply_text)
        reply_edit.setAccessibleName("修改后的回复")
        reply_edit.setPlaceholderText("请输入修改后的回复内容")
        editor_layout.addWidget(reply_edit, 1)

        add_to_strategy = QCheckBox("添加到本店客服知识库")
        add_to_strategy.setToolTip("后续是否使用取决于店铺知识来源与检索结果。")
        editor_layout.addWidget(add_to_strategy)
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

        def draft_values():
            return reply_edit.toPlainText().strip(), add_to_strategy.isChecked()

        def show_validation_error(error):
            validation_label.setText(error)
            validation_label.show()

        def validate_draft(text):
            if not text:
                error = "回复不能为空，请修改后保存。"
            elif len(text) > _MAX_REVIEW_REPLY_CHARS:
                error = f"回复不能超过 {_MAX_REVIEW_REPLY_CHARS} 个字符，请缩短后保存。"
            elif not self._record_is_current(original_store, key, original_item, history_origin=history_origin):
                error = "记录已变化或无法读取，请复制草稿后关闭并重新核对。"
            else:
                return True
            show_validation_error(error)
            return False

        confirmed_draft = None

        def accept_if_current():
            nonlocal confirmed_draft
            draft = draft_values()
            if validate_draft(draft[0]):
                confirmed_draft = draft
                dialog.accept()

        save_button.clicked.connect(accept_if_current)
        buttons_row.addWidget(cancel_button)
        buttons_row.addWidget(save_button)
        layout.addLayout(buttons_row)

        while True:
            confirmed_draft = None
            if dialog.exec() != QDialog.DialogCode.Accepted:
                dialog.deleteLater()
                return
            if not save_button.isEnabled():
                continue
            submitted = confirmed_draft
            if submitted is None:
                show_validation_error("请确认当前草稿和知识库选择，再点击保存。")
                continue
            new_text, include_knowledge = submitted
            if not validate_draft(new_text):
                continue
            if submitted != draft_values():
                show_validation_error("草稿或知识库选择已变化，请重新确认后保存。")
                continue
            try:
                saved = original_store.update_reply(key, new_text, mark_done=True)
            except Exception:
                saved = None
            expected = dict(original_item, reply_text=new_text, status="done", edited_reply=True)
            if saved is True and self._record_is_current(original_store, key, expected, history_origin=history_origin):
                break
            if saved is False:
                error = "保存未生效，草稿已保留。请核对记录后重试。"
            else:
                error = "修正保存结果待核验。请复制草稿，关闭后重新读取记录。"
                save_button.setEnabled(False)
                cancel_button.setText("关闭")
            show_validation_error(error)
            self.status_note.setText(error)
        strategy_note = self._add_reply_to_strategy(original_item, new_text) if include_knowledge else ""
        dialog.deleteLater()
        saved_note = "修正已保存，记录已结案。"
        if strategy_note:
            saved_note = strategy_note + "，" + saved_note
        if history_origin is not None:
            self.status_note.setText(saved_note)
            return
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
        try:
            from core.customer_query import mask_buyer_identifiers
            from core.di_container import container
            from core.reception_reply_engine import list_shared_knowledge_sources
            from database.knowledge_service import KnowledgeService
            from sqlalchemy import inspect

            if not isinstance(platform, str) or not platform or not isinstance(shop_id, str) or not shop_id:
                return "未加入知识库：店铺身份不完整"
            sources = list_shared_knowledge_sources()
            matches = [source for source in sources if isinstance(source, dict)
                       and source.get('platform') == platform and source.get('shop_id') == shop_id]
            if (len(matches) != 1 or type(matches[0].get('internal_id')) is not int
                    or matches[0]['internal_id'] <= 0):
                return "未加入知识库：店铺映射无法确认"
            internal_id = matches[0]["internal_id"]
            service = container.get(KnowledgeService)
            question = mask_buyer_identifiers(str(item.get("source_text") or "").strip())
            title = (question[:40] + "…") if len(question) > 40 else (question or "质检修正回复")
            content = mask_buyer_identifiers(reply_text)
        except Exception:  # noqa: BLE001
            return "未加入知识库：店铺或服务读取失败"

        unknown = "知识库写入结果待核验，请先检查知识库再操作"
        try:
            created = service.add_customer_service(shop_id=internal_id, title=title, content=content)
            # A committed ORM row can be detached and its attributes expired.
            identity = getattr(inspect(created, raiseerr=False), "identity", None)
            case_id = identity[0] if identity and len(identity) == 1 else getattr(created, "id", None)
            if type(case_id) is not int or case_id <= 0:
                return unknown
            stored = service.get_customer_service_by_id(case_id)
            if (stored is None or stored.id != case_id or stored.shop_id != internal_id
                    or stored.title != title or stored.content != content or stored.enabled is not True):
                return unknown
        except Exception:  # The write may have committed before a read error.
            return unknown
        return "已加入策略知识库"

    def _mark_is_pending(self, store, key):
        return store is not None and isinstance(key, str) and self._pending_marks.get(key) is store

    def _show_pending_mark_hint(self, store):
        if self._active_record_source() is store:
            self.status_note.setText("标记结果待核验。请重新读取质检记录。")
            self.retry_button.show()
        else:
            self.status_note.setText("标记结果待核验。请返回质检记录后重新读取。")

    def _mark_done(self, key, item):
        store = self._store
        if self._mark_is_pending(store, key):
            self._show_pending_mark_hint(store)
            return
        if not self._record_is_current(store, key, item):
            self.status_note.setText("记录已变化或无法读取，请刷新后重新核对。")
            return
        try:
            saved = store.mark_done(key)
        except Exception:  # The write may have completed before an error was raised.
            saved = None
        if saved is False:
            self.status_note.setText("标记未生效，请核对记录后重试。")
            return
        if saved is not True or not self._record_is_current(store, key, dict(item, status="done")):
            self._pending_marks[key] = store
            if self._active_record_source() is store:
                self._show_pending_mark_hint(store)
                self._render_page(preserve_scroll=True)
                self.retry_button.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        try:
            self.reload()
        except Exception:
            self.status_note.setText("已标记为已处理；列表刷新失败，请重新核对。")
            return
        note = self.status_note.text()
        self.status_note.setText("已标记为已处理。" + note)
