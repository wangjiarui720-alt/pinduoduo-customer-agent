# -*- coding: utf-8 -*-
"""学习与对账工作台（B-32 / B-37 / B-24 core 能力的 UI 消费层）。

三段能力全部来自已验证的 core 只读模块：
- 学习候选（B-32）：harvest_pairs 收割 + mark_learned 人工确认标记；
- 待对账（B-37）：pending_send_reviews 未确认发送/守卫清单 +
  record_timeline 按源 ID 展开时间线；
- 备注建议（B-24）：suggest_order_remarks 确定性场景建议，人工复制提交。

边界：除"标记已学习"外全部只读；"标记已学习"走显式确认对话框，
绝不静默写库；不接任何平台动作。
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import partial
from html import escape

from datetime import datetime
import re
from sqlite3 import Error as SQLiteError
import threading
import weakref

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPoint, Qt, QSignalBlocker, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QMessageBox,
                             QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSplitter,
                             QTabWidget, QVBoxLayout, QWidget)
from qfluentwidgets import (BodyLabel, CaptionLabel, FlowLayout, LineEdit, PrimaryPushButton,
                            PushButton, SubtitleLabel)

from core.aftersale_actions import (AddressTicketStore, decide_refund)
from core.aftersale_executor import RefundExecutor
from core.chat_learning import harvest_pairs, mark_learned
from core.order_remark import build_remark_context, suggest_order_remarks
from core.reception_record_lookup import pending_send_reviews, record_timeline
from core.reception_settings import handoff_notify
from ui.reply_quality_history import (RECONCILIATION_HISTORY_LABELS, ConfirmedReplyScope, ReconciliationConversation,
                                      ReconciliationHistoryEntry, ReconciliationTarget, read_cancelled_history,
                                      read_reconciliation_history, read_reconciliation_message)

_ROLE_ALIASES = {
    "customer": "customer", "买家": "customer", "买": "customer", "c": "customer",
    "assistant": "assistant", "客服": "assistant", "客": "assistant", "a": "assistant",
    "human": "human", "人工": "human",
}

_SETTLE_TTL_SECONDS = 6 * 3600.0
_RECONCILIATION_HISTORY_PAGE_SIZE = 20


def _refund_amount_cents(text):
    """Convert an explicitly entered amount to exact cents without rounding."""
    value = str(text or '').strip()
    match = re.fullmatch(r'([+-]?)(?:(\d{1,12})(?:\.(\d{0,2}))?|\.(\d{1,2}))', value)
    if match is None:
        raise ValueError('金额格式无效')
    sign, whole, fractional, only_fraction = match.groups()
    fraction = (fractional or '') if whole is not None else (only_fraction or '')
    cents = int(whole or '0') * 100 + int(fraction.ljust(2, '0') or '0')
    return -cents if sign == '-' else cents


def parse_conversation(text: str):
    """解析粘贴的对话：每行 "角色: 内容"；角色支持中英文别名。"""
    rows = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        normalized = line.replace("：", ":", 1)
        head, sep, content = normalized.partition(":")
        role = _ROLE_ALIASES.get(head.strip().lower())
        if sep and role and content.strip():
            rows.append((role, content.strip()))
    return rows


def parse_order_line(text: str):
    """解析可选订单状态行："business_status=待发货; shipping_status=未发货"。"""
    order = {}
    for part in str(text or "").replace("；", ";").split(";"):
        if "=" not in part:
            continue
        key, _, value = part.strip().partition("=")
        key = key.strip()
        if key and value.strip():
            order[key] = value.strip()
    return order


class LearningWorkspaceUI(QFrame):
    """独立页：学习候选 / 待对账 / 备注建议。"""

    _reconciliation_ready = pyqtSignal(int, object, str)
    _review_history_ready = pyqtSignal(int, object, str)
    reconciliation_conversation_requested = pyqtSignal(object)
    return_to_shop_manager_requested = pyqtSignal()

    def __init__(self, parent=None, *, session_factory=None, ledger_path=None,
                 settle_ttl_seconds=_SETTLE_TTL_SECONDS, ticket_store=None,
                 refund_executor=None):
        super().__init__(parent)
        self.setObjectName("学习与对账工作台")
        self.setStyleSheet("""
        QFrame#学习与对账工作台 { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,
            stop:0 #F3F8FF, stop:0.6 #F8FAFF, stop:1 #F1F4FF); }
        QTabWidget::pane { border:1px solid #D7E3F0; border-radius:10px;
            background:rgba(255,255,255,0.94); }
        QPlainTextEdit, QListWidget { border:1px solid #D7E3F0; border-radius:9px;
            padding:6px; background:rgba(255,255,255,0.96); }
        """)
        self._session_factory = session_factory    # None → db_manager 默认库
        self._ledger_path = ledger_path            # None → 默认账本
        self._settle_ttl_seconds = settle_ttl_seconds
        self._candidates = []
        self._candidate_query_scope = None
        self._candidate_generation = 0
        self._candidate_read_valid = False
        self._candidate_mark_busy = False
        self._remark_pull_generation = 0
        self._remark_input_generation = 0
        self._remark_ready = None
        self._remark_preview_timer = QTimer(self)
        self._remark_preview_timer.setSingleShot(True)
        self._remark_preview_timer.setInterval(300)
        self._remark_preview_timer.timeout.connect(self._generate_remark_preview)
        self._review_reception_host = None
        self._review_current_shop_binding = None
        self._review_history_scope = None
        self._review_history_manual_state = None
        self._reconciliation_target = None
        self._reconciliation_generation = 0
        self._ticket_store = ticket_store if ticket_store is not None \
            else AddressTicketStore()
        self._refund_executor = refund_executor if refund_executor is not None \
            else RefundExecutor()

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(SubtitleLabel("学习与对账工作台"))
        workspace_hint = CaptionLabel("查看发送记录，核对学习候选、订单备注和售后事项。")
        workspace_hint.setWordWrap(True)
        root.addWidget(workspace_hint)

        self.tabs = QTabWidget()
        self.tabs.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        root.addWidget(self.tabs, 1)
        for title, page in (("学习候选", self._build_learning_tab()),
                            ("待对账", self._build_reviews_tab()),
                            ("备注建议", self._build_remark_tab()),
                            ("售后动作", self._build_aftersale_tab()),
                            ("运行日志", self._build_log_tab())):
            scroll = QScrollArea()
            scroll.setObjectName("learningWorkspaceTabScroll")
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.viewport().setObjectName("learningWorkspaceViewport")
            scroll.viewport().setStyleSheet("QWidget#learningWorkspaceViewport { background:#FFFFFF; }")
            palette = page.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor('#FFFFFF'))
            page.setPalette(palette)
            page.setAutoFillBackground(True)
            scroll.setWidget(page)
            self.tabs.addTab(scroll, title)
            if title == "学习候选":
                self._candidate_tab = scroll
            elif title == "待对账":
                self._review_tab = scroll
            if title == "备注建议":
                self._remark_tab = scroll
            self._install_workspace_focus_filters(page)
        # B-39：LogUI 首次切到本页才构建（自带 loguru sink，避免多实例重复注册）。
        self._log_built = False
        self.tabs.currentChanged.connect(self._ensure_log_tab)
        self.tabs.currentChanged.connect(self._reconciliation_tab_changed)
        self.tabs.currentChanged.connect(self._refresh_remark_mode)
        self._reconciliation_ready.connect(self._show_reconciliation, Qt.ConnectionType.QueuedConnection)
        self._review_history_ready.connect(self._apply_review_history, Qt.ConnectionType.QueuedConnection)

    # ---------- 学习候选（B-32） ----------

    def _build_learning_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        bar = QHBoxLayout()
        self.learn_refresh_btn = PushButton("刷新候选")
        self.learn_refresh_btn.clicked.connect(self.refresh_candidates)
        self.learn_mark_btn = PrimaryPushButton("标记选中记录")
        self.learn_mark_btn.setToolTip("仅标记记录并从未学习候选中移除，不会导入知识库或训练模型。")
        self.learn_mark_btn.setEnabled(False)
        self.learn_mark_btn.clicked.connect(self.mark_selected_learned)
        self.learn_count_label = BodyLabel("等待刷新候选")
        self.learn_count_label.setToolTip("显示本次读取的候选数量。列表来自有限范围的聊天记录。")
        self.learn_count_label.setAccessibleDescription(self.learn_count_label.toolTip())
        bar.addWidget(self.learn_refresh_btn)
        bar.addWidget(self.learn_mark_btn)
        bar.addStretch(1)
        bar.addWidget(self.learn_count_label)
        layout.addLayout(bar)
        self.candidate_shop_filter = QComboBox()
        self.candidate_shop_filter.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.candidate_shop_filter.setMinimumContentsLength(8)
        self.candidate_shop_filter.setAccessibleName("筛选候选店铺")
        self.candidate_shop_filter.addItem("全部店铺", None)
        self.candidate_shop_filter.currentIndexChanged.connect(self._on_candidate_shop_changed)
        layout.addWidget(self.candidate_shop_filter)
        split = QSplitter(Qt.Orientation.Vertical)
        self.candidate_list = QListWidget()
        self.candidate_list.itemSelectionChanged.connect(self._sync_candidate_selection)
        self.candidate_detail = QPlainTextEdit()
        self.candidate_detail.setReadOnly(True)
        self.candidate_detail.setPlaceholderText("选中候选查看问题/答案与记录 ID")
        split.addWidget(self.candidate_list)
        split.addWidget(self.candidate_detail)
        split.setSizes([280, 160])
        layout.addWidget(split, 1)
        return page

    @contextmanager
    def _shop_candidate_session(self, scope, *, errors=None, candidate=None):
        from sqlalchemy import event, select
        from sqlalchemy.orm import with_loader_criteria
        from core.di_container import container
        from database.db_manager import DatabaseManager
        from database.models import ChatRecord

        platform, shop_id = scope
        criteria = (ChatRecord.platform == platform) & (ChatRecord.shop_key == shop_id)

        def apply_scope(state):
            if state.is_select or state.is_update:
                state.statement = state.statement.options(with_loader_criteria(ChatRecord, criteria))

        try:
            factory = self._session_factory or container.get(DatabaseManager).get_session
            with factory() as session:
                event.listen(session, "do_orm_execute", apply_scope)
                try:
                    if candidate is not None:
                        record = session.scalar(select(ChatRecord).where(
                            ChatRecord.id == candidate["assistant_record_id"], ChatRecord.role == "assistant"))
                        if (record is None or record.is_learned
                                or (record.customer_uid or "") != (candidate.get("customer_uid") or "")
                                or (record.content or "").strip() != candidate["answer"]):
                            raise ValueError("Learning candidate has changed")
                        criteria &= (ChatRecord.id == record.id) & (ChatRecord.customer_uid == record.customer_uid)
                        criteria &= (ChatRecord.content == record.content) & ChatRecord.is_learned.is_(False)
                    yield session
                finally:
                    event.remove(session, "do_orm_execute", apply_scope)
        except Exception as exc:
            if errors is not None:
                errors.append(exc)
            raise

    def show_shop_candidates(self, scope, *, request_current):
        if (not isinstance(scope, tuple) or len(scope) != 2
                or not all(isinstance(value, str) and value.strip() and value == value.strip() for value in scope)
                or not request_current()):
            return False
        if not self.refresh_candidates(shop_scope=scope, request_current=request_current) or not request_current():
            return False
        self.tabs.setCurrentWidget(self._candidate_tab)
        return (request_current() and self.tabs.currentWidget() is self._candidate_tab
                and self.candidate_shop_filter.currentData() == scope and self._candidate_query_scope == scope)

    def refresh_candidates(self, *, shop_scope=None, request_current=None):
        self._candidate_generation += 1
        generation = self._candidate_generation
        previous_read_valid = self._candidate_read_valid
        self._candidate_read_valid = False
        self.learn_mark_btn.setEnabled(False)
        selected = self._selected_candidate_key()
        scope = self.candidate_shop_filter.currentData() if shop_scope is None else shop_scope
        query_scope = scope if ((shop_scope is not None or self._candidate_query_scope is not None)
                                and scope and all(scope)) else None
        try:
            if query_scope is None:
                candidates = harvest_pairs(self._session_factory)
            else:
                errors = []
                candidates = harvest_pairs(partial(self._shop_candidate_session, query_scope, errors=errors))
                if errors:
                    raise errors[0]
            if not isinstance(candidates, list) or any(
                not isinstance(item, dict)
                or any(not isinstance(item.get(field), str) for field in ("question", "answer"))
                or any(type(item.get(field)) is not int or item[field] <= 0
                       for field in ("customer_record_id", "assistant_record_id"))
                or (query_scope is not None and (item.get("platform"), item.get("shop_key")) != query_scope)
                for item in candidates
            ):
                raise ValueError("Invalid learning candidate data")
            reply_ids = {item["assistant_record_id"] for item in candidates}
            if len(reply_ids) != len(candidates):
                raise ValueError("Duplicate learning candidate reply ID")
        except Exception:
            if not sip.isdeleted(self) and generation == self._candidate_generation:
                self.learn_count_label.setText("候选读取失败，当前列表待核验")
                self.learn_mark_btn.setEnabled(False)
            return False
        if sip.isdeleted(self) or generation != self._candidate_generation:
            return False
        if request_current is not None and not request_current():
            if not sip.isdeleted(self) and generation == self._candidate_generation:
                self._candidate_read_valid = previous_read_valid
                self._sync_candidate_mark_button()
            return False
        if sip.isdeleted(self) or generation != self._candidate_generation:
            return False
        current_key = self._selected_candidate_key()
        if current_key != selected:
            self.learn_count_label.setText("选择在刷新期间发生变化，请重新刷新后标记")
            return False
        scrollbar = self.candidate_list.verticalScrollBar()
        scroll_position = scrollbar.value()
        self._candidates = candidates
        with QSignalBlocker(self.candidate_list):
            self.candidate_list.clear()
            selected_row = -1
            for index, item in enumerate(self._candidates):
                platform, shop = self._candidate_scope(item)
                shop_name = str(item.get("shop_name") or "").strip()
                label = (f"[{platform or '旧数据'}/{shop_name or shop or '未记录店铺'}] "
                         f"{(item.get('question') or '')[:24]} → {(item.get('answer') or '')[:24]}")
                QListWidgetItem(label, self.candidate_list).setData(Qt.ItemDataRole.UserRole, index)
                if selected is not None and self._candidate_key(item) == selected:
                    selected_row = index
            self.candidate_list.setCurrentRow(selected_row)
            self.candidate_list.doItemsLayout()
            scrollbar.setValue(scroll_position)
        saved_labels = {}
        if query_scope is not None:
            combo = self.candidate_shop_filter
            saved_labels = {combo.itemData(i): combo.itemText(i) for i in range(1, combo.count())}
        names_by_scope = {key: set() for key in saved_labels}
        for item in candidates:
            names = names_by_scope.setdefault(self._candidate_scope(item), set())
            name = str(item.get("shop_name") or "").strip()
            if name:
                names.add(name)
        if scope is not None:
            names_by_scope.setdefault(scope, set())
        scopes = sorted(names_by_scope)
        with QSignalBlocker(self.candidate_shop_filter):
            self.candidate_shop_filter.clear()
            self.candidate_shop_filter.addItem("全部店铺", None)
            for platform, shop in scopes:
                names = names_by_scope[(platform, shop)]
                name = next(iter(names)) if len(names) == 1 else ""
                if not shop:
                    label = f"{platform or '旧数据'} / 未记录店铺"
                elif name and name != shop:
                    label = f"{platform or '旧数据'} / {name}（{shop}）"
                elif not names and (platform, shop) in saved_labels:
                    label = saved_labels[(platform, shop)]
                else:
                    label = f"{platform or '旧数据'} / {shop}"
                self.candidate_shop_filter.addItem(label, (platform, shop))
            self.candidate_shop_filter.setCurrentIndex(scopes.index(scope) + 1 if scope is not None else 0)
        self._candidate_query_scope = query_scope
        self._candidate_read_valid = True
        self._filter_candidate_rows()
        return True

    @staticmethod
    def _candidate_scope(item):
        return str(item.get("platform") or "").strip(), str(item.get("shop_key") or "").strip()

    def _on_candidate_shop_changed(self):
        self._candidate_generation += 1
        reload_scope = self._candidate_query_scope is not None and self.candidate_shop_filter.currentData() != self._candidate_query_scope
        if reload_scope:
            self._candidate_read_valid = False
        self._filter_candidate_rows()
        if reload_scope:
            self.refresh_candidates()

    def _filter_candidate_rows(self):
        scope = self.candidate_shop_filter.currentData()
        with QSignalBlocker(self.candidate_list):
            for row, item in enumerate(self._candidates):
                widget_item = self.candidate_list.item(row)
                hidden = scope is not None and self._candidate_scope(item) != scope
                if hidden and widget_item.isSelected():
                    self.candidate_list.clearSelection()
                widget_item.setHidden(hidden)
        self._sync_candidate_selection()
        if self._candidate_read_valid:
            total = len(self._candidates)
            if scope is not None and self._candidate_query_scope == scope:
                message = f"本店读取到 {total} 条候选" if total else "本店在本次读取范围内暂无候选"
            elif not total:
                message = "未读取到候选，可能为空或读取异常。"
            elif scope is None:
                message = f"本次读取到 {total} 条候选"
            else:
                shown = sum(self._candidate_scope(item) == scope for item in self._candidates)
                message = f"当前店铺显示 {shown} 条候选（本次读取 {total} 条）"
            self.learn_count_label.setText(message)

    def _selected_candidate_key(self):
        row = self.candidate_list.currentRow()
        if 0 <= row < len(self._candidates) and self.candidate_list.item(row).isSelected():
            return self._candidate_key(self._candidates[row])
        return None

    def _sync_candidate_selection(self):
        self._sync_candidate_mark_button()
        if self._selected_candidate_key() is None:
            self.candidate_detail.clear()
        else:
            self._show_candidate(self.candidate_list.currentRow())

    def _sync_candidate_mark_button(self):
        self.learn_mark_btn.setEnabled(
            self._candidate_read_valid and not self._candidate_mark_busy
            and self._selected_candidate_key() is not None
        )

    @staticmethod
    def _candidate_key(item):
        if not isinstance(item, dict):
            return None
        return tuple(item.get(key) for key in ('platform', 'shop_key', 'customer_record_id', 'assistant_record_id', 'question', 'answer'))

    def _show_candidate(self, row: int):
        if not 0 <= row < len(self._candidates):
            return
        item = self._candidates[row]
        self.candidate_detail.setPlainText(
            f"问题：{item.get('question')}\n答案：{item.get('answer')}\n"
            f"平台/店铺：{item.get('platform')} / {item.get('shop_key')}\n"
            f"记录中的店名：{item.get('shop_name') or '未记录'}\n"
            f"买家记录 ID：{item.get('customer_record_id')}\n"
            f"回复记录 ID：{item.get('assistant_record_id')}")

    def mark_selected_learned(self):
        if self._candidate_mark_busy:
            return
        if not self._candidate_read_valid or not self.learn_mark_btn.isEnabled():
            self.learn_count_label.setText("候选状态待核验，请刷新后再标记")
            return
        row = self.candidate_list.currentRow()
        if not 0 <= row < len(self._candidates):
            self.candidate_detail.setPlainText("请先选中一条候选。")
            return
        item = self._candidates[row]
        expected = (self._candidate_generation, row, self._candidate_key(item))
        self._candidate_mark_busy = True
        self.learn_mark_btn.setEnabled(False)
        try:
            marked = self._mark_learned_confirmed(int(item.get("assistant_record_id") or 0), expected=expected)
            if marked is None or sip.isdeleted(self):
                return
            if (expected[0] != self._candidate_generation or row != self.candidate_list.currentRow()
                    or not 0 <= row < len(self._candidates) or expected[2] != self._candidate_key(self._candidates[row])):
                self.learn_count_label.setText("原候选标记已返回；当前选择已变化，请重新核对记录")
                return
            if marked > 0:
                self.refresh_candidates()
                if sip.isdeleted(self):
                    return
                if not self._candidate_read_valid or self._candidate_generation != expected[0] + 1:
                    self.learn_count_label.setText("原候选标记已返回；刷新状态待核验")
                    return
                self.candidate_detail.setPlainText(
                    f"已标记回复记录 {item.get('assistant_record_id')}；未导入知识库，也未训练模型。")
            else:
                self.candidate_detail.setPlainText("未确认标记成功；请核对该记录的状态。")
        finally:
            if not sip.isdeleted(self):
                self._candidate_mark_busy = False
                self._sync_candidate_mark_button()

    def _mark_learned_confirmed(self, record_id: int, *, expected=None):
        """显式确认后才写库；取消返回 None。"""
        box = QMessageBox(self)
        box.setWindowTitle("标记记录")
        box.setText(f"确认标记回复记录 {record_id}？\n"
                    "此操作只修改记录标记，之后该记录不再列入未学习候选；"
                    "不会导入知识库，也不会训练模型。")
        box.setStandardButtons(QMessageBox.StandardButton.Yes
                               | QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return None
        if sip.isdeleted(self):
            return None
        if expected is not None:
            generation, row, key = expected
            if (not self._candidate_read_valid or generation != self._candidate_generation or row != self.candidate_list.currentRow()
                    or not 0 <= row < len(self._candidates) or not self.candidate_list.item(row).isSelected()
                    or key != self._candidate_key(self._candidates[row])):
                self.learn_count_label.setText("候选或选择已变化，请重新核对")
                return None
        try:
            factory = self._session_factory
            if self._candidate_query_scope is not None and expected is not None:
                scope = self._candidate_query_scope
                candidate = self._candidates[expected[1]]
                factory = partial(self._shop_candidate_session, scope, candidate=candidate)
            return mark_learned(factory, record_ids=[record_id])
        except Exception as exc:
            self.candidate_detail.setPlainText(f"标记失败：{exc}")
            return 0

    # ---------- 待对账（B-37） ----------

    def _build_reviews_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        actions = QWidget(page)
        bar = QHBoxLayout(actions)
        bar.setContentsMargins(0, 0, 0, 0)
        self.review_refresh_btn = PushButton("刷新待对账")
        self.review_refresh_btn.clicked.connect(self.refresh_reviews)
        bar.addWidget(self.review_refresh_btn)
        self.review_clear_selection_btn = PushButton("清除选择")
        self.review_clear_selection_btn.setAccessibleName("清除所选待对账记录")
        self.review_clear_selection_btn.clicked.connect(self._clear_review_selection)
        self.review_clear_selection_btn.hide()
        bar.addWidget(self.review_clear_selection_btn)
        bar.addStretch(1)
        layout.addWidget(actions)
        self.review_count_label = BodyLabel("待对账尚未读取")
        self.review_count_label.setWordWrap(True)
        layout.addWidget(self.review_count_label)
        self.reconciliation_panel = QWidget(page)
        reconciliation_layout = QVBoxLayout(self.reconciliation_panel)
        reconciliation_layout.setContentsMargins(0, 0, 0, 0)
        reconciliation_bar = QHBoxLayout()
        reconciliation_bar.addWidget(BodyLabel("原消息发送账本"), 1)
        self.reconciliation_refresh = PushButton("重新核对")
        self.reconciliation_refresh.clicked.connect(self._refresh_reconciliation)
        reconciliation_bar.addWidget(self.reconciliation_refresh)
        close_reconciliation = PushButton("收起")
        close_reconciliation.clicked.connect(self._close_reconciliation)
        reconciliation_bar.addWidget(close_reconciliation)
        reconciliation_layout.addLayout(reconciliation_bar)
        self.reconciliation_detail = QPlainTextEdit()
        self.reconciliation_detail.setObjectName("linkedReconciliationDetail")
        self.reconciliation_detail.setAccessibleName("原消息发送账本")
        self.reconciliation_detail.setReadOnly(True)
        self.reconciliation_detail.setFixedHeight(144)
        reconciliation_layout.addWidget(self.reconciliation_detail)
        self.reconciliation_panel.hide()
        layout.addWidget(self.reconciliation_panel)
        review_scope = BodyLabel(
            "列表显示待核验发送和店铺守卫。可按店铺查询历史取消和超时结算等记录，送达以平台回执为准。"
        )
        review_scope.setObjectName("reviewScopeNotice")
        review_scope.setWordWrap(True)
        layout.addWidget(review_scope)
        self.review_history_toggle = PushButton("按店铺查询发送账本")
        self.review_history_toggle.setCheckable(True)
        layout.addWidget(self.review_history_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.review_history_panel = QWidget()
        history_layout = QVBoxLayout(self.review_history_panel)
        history_layout.setContentsMargins(0, 0, 0, 0)
        self.review_history_scope_label = BodyLabel("")
        self.review_history_scope_label.setTextFormat(Qt.TextFormat.PlainText)
        self.review_history_scope_label.setWordWrap(True)
        self.review_history_scope_label.hide()
        history_layout.addWidget(self.review_history_scope_label)
        scope_actions = FlowLayout(needAni=False)
        scope_actions.setContentsMargins(0, 0, 0, 0)
        scope_actions.setHorizontalSpacing(8)
        scope_actions.setVerticalSpacing(6)
        self.review_history_clear_scope = PushButton("清除概览筛选")
        self.review_history_clear_scope.clicked.connect(lambda: self.open_pending_reviews())
        self.review_history_clear_scope.hide()
        scope_actions.addWidget(self.review_history_clear_scope)
        self.review_history_return_manager = PushButton("返回店铺管理")
        self.review_history_return_manager.clicked.connect(lambda: self.return_to_shop_manager_requested.emit())
        self.review_history_return_manager.hide()
        scope_actions.addWidget(self.review_history_return_manager)
        history_layout.addLayout(scope_actions)
        history_bar = QHBoxLayout()
        self.review_history_platform = QComboBox()
        self.review_history_platform.setAccessibleName("对账查询的平台")
        self.review_history_platform.addItem("抖音", "douyin")
        self.review_history_platform.addItem("拼多多", "pinduoduo")
        self.review_history_shop = LineEdit()
        self.review_history_shop.setMinimumWidth(0)
        self.review_history_shop.setPlaceholderText("平台店铺 ID")
        self.review_history_shop.setAccessibleName("对账查询的平台店铺 ID")
        self.review_history_search = PushButton("查询")
        self.review_history_search.clicked.connect(self._search_review_history)
        self.review_history_shop.returnPressed.connect(self._search_review_history)
        self.review_history_current = PushButton("使用当前店铺")
        self.review_history_current.setToolTip("填入当前已核验的店铺，确认后可查询。")
        self.review_history_current.setEnabled(False)
        self.review_history_current.clicked.connect(self._use_current_review_shop)
        history_bar.addWidget(self.review_history_platform)
        history_bar.addWidget(self.review_history_shop, 1)
        history_layout.addLayout(history_bar)
        kind_row = QHBoxLayout()
        kind_label = BodyLabel("账本状态")
        self.review_history_kind = QComboBox()
        self.review_history_kind.setAccessibleName("对账查询的账本状态")
        kind_label.setBuddy(self.review_history_kind)
        for key, label in RECONCILIATION_HISTORY_LABELS.items():
            self.review_history_kind.addItem(label, key)
        kind_row.addWidget(kind_label)
        kind_row.addWidget(self.review_history_kind, 1)
        history_layout.addLayout(kind_row)
        history_actions = QHBoxLayout()
        history_actions.addWidget(self.review_history_current)
        history_actions.addWidget(self.review_history_search)
        history_actions.addStretch()
        history_layout.addLayout(history_actions)
        self.review_history_status = BodyLabel("按平台和店铺查询有归属证据的账本记录。")
        self.review_history_status.setWordWrap(True)
        history_layout.addWidget(self.review_history_status)
        self.review_history_list = QListWidget()
        self.review_history_list.setMaximumHeight(140)
        self.review_history_list.setSpacing(1)
        self.review_history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.review_history_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._review_history_selection_epoch = 0
        self.review_history_list.itemSelectionChanged.connect(self._review_history_selection_changed)
        history_layout.addWidget(self.review_history_list)
        history_pager = QHBoxLayout()
        self.review_history_previous = PushButton("上一页")
        self.review_history_next = PushButton("下一页")
        self.review_history_page_label = BodyLabel("")
        for button in (self.review_history_previous, self.review_history_next):
            button.setEnabled(False)
        self.review_history_previous.clicked.connect(lambda: self._move_review_history_page(-1))
        self.review_history_next.clicked.connect(lambda: self._move_review_history_page(1))
        history_pager.addWidget(self.review_history_previous)
        history_pager.addWidget(self.review_history_page_label, 1, Qt.AlignmentFlag.AlignCenter)
        history_pager.addWidget(self.review_history_next)
        history_layout.addLayout(history_pager)
        self.review_history_detail = QPlainTextEdit()
        self.review_history_detail.setReadOnly(True)
        self.review_history_detail.setPlaceholderText("选择一条记录核对详情")
        self.review_history_detail.setMaximumHeight(160)
        history_layout.addWidget(self.review_history_detail)
        self.review_history_open = PushButton("打开平台原会话")
        self.review_history_open.clicked.connect(self._open_history_conversation)
        history_layout.addWidget(self.review_history_open, 0, Qt.AlignmentFlag.AlignLeft)
        self._set_history_conversation(None)
        self._review_history_generation = 0
        self._review_history_rows = ()
        self._review_history_page = 0
        self.review_history_shop.textChanged.connect(self._invalidate_review_history)
        self.review_history_platform.currentIndexChanged.connect(self._invalidate_review_history)
        self.review_history_kind.currentIndexChanged.connect(
            lambda _index: self._invalidate_review_history(detach_shop=False))
        self.review_history_panel.hide()
        self.review_history_toggle.toggled.connect(self.review_history_panel.setVisible)
        layout.addWidget(self.review_history_panel)
        split = QSplitter(Qt.Orientation.Vertical)
        self.review_list = QListWidget()
        self.review_list.setWordWrap(True)
        self.review_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._review_selection_epoch = 0
        self.review_list.itemSelectionChanged.connect(self._review_selection_changed)
        self.review_list.itemActivated.connect(self._open_guard_message)
        self.review_detail = QPlainTextEdit()
        self.review_detail.setReadOnly(True)
        self.review_detail.setPlaceholderText(
            "刷新待对账后，可选中记录查看事件时间线。")
        split.addWidget(self.review_list)
        split.addWidget(self.review_detail)
        split.setSizes([240, 200])
        self.review_list.hide()
        layout.addWidget(split, 1)
        self._general_review_widgets = (
            actions, self.review_count_label, review_scope, self.review_history_toggle, split,
        )
        self._review_keys = []
        self._review_generation = 0
        self._review_read_valid = False
        return page

    def _install_workspace_focus_filters(self, page):
        for control in (page, *page.findChildren(QWidget)):
            if control.focusPolicy() != Qt.FocusPolicy.NoFocus:
                control.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.FocusIn:
            try:
                scroll = self.tabs.currentWidget()
                page = scroll.widget() if isinstance(scroll, QScrollArea) else None
                if page is not None and (watched is page or page.isAncestorOf(watched)):
                    initial = scroll.verticalScrollBar().value()
                    owner, target = weakref.ref(self), weakref.ref(watched)
                    def reveal_focused():
                        view, widget = owner(), target()
                        if (view is None or widget is None or sip.isdeleted(view) or sip.isdeleted(widget)
                                or sip.isdeleted(scroll) or view.tabs.currentWidget() is not scroll
                                or not widget.hasFocus() or scroll.verticalScrollBar().value() != initial):
                            return
                        pos = widget.mapTo(scroll.widget(), QPoint(0, 0))
                        scroll.ensureVisible(pos.x() + min(20, widget.width() // 2),
                                             pos.y() + min(20, widget.height() // 2), 8, 8)
                    QTimer.singleShot(0, reveal_focused)
            except (AttributeError, RuntimeError, TypeError):
                pass
        return super().eventFilter(watched, event)

    def set_reception_host(self, host):
        """Use the existing reception host; do not create a second registry."""
        binding = self._review_current_shop_binding
        if binding is not None:
            self._reject_changed_review_shop(binding)
        old = self._review_reception_host() if self._review_reception_host is not None else None
        old_signal = getattr(getattr(old, 'shop_list', None), 'currentItemChanged', None)
        if old_signal is not None:
            try:
                old_signal.disconnect(self._on_review_shop_selection_changed)
            except (AttributeError, TypeError, RuntimeError):
                pass
        old_page_signal = getattr(getattr(old, 'pages', None), 'currentChanged', None)
        if old_page_signal is not None:
            try:
                old_page_signal.disconnect(self._on_review_page_changed)
            except (AttributeError, TypeError, RuntimeError):
                pass
        try:
            self._review_reception_host = weakref.ref(host) if host is not None else None
        except TypeError:
            self._review_reception_host = None
        self._review_current_shop_binding = None
        signal = getattr(getattr(host, 'shop_list', None), 'currentItemChanged', None)
        if self._review_reception_host is not None and signal is not None:
            try:
                signal.connect(self._on_review_shop_selection_changed)
            except (AttributeError, RuntimeError, TypeError):
                pass
        page_signal = getattr(getattr(host, 'pages', None), 'currentChanged', None)
        if self._review_reception_host is not None and page_signal is not None:
            try:
                page_signal.connect(self._on_review_page_changed)
            except (AttributeError, RuntimeError, TypeError):
                pass
        self.review_history_current.setEnabled(self._review_reception_host is not None)

    def _on_review_shop_selection_changed(self, current=None, *_args):
        binding = self._review_current_shop_binding
        if binding is None:
            return
        try:
            sid = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
            if isinstance(sid, str) and sid and sid != binding[1]:
                self._reject_changed_review_shop(binding)
                return
            self._schedule_review_scope_check(binding)
        except (AttributeError, RuntimeError, TypeError):
            self._reject_changed_review_shop(binding)

    def _on_review_page_changed(self, *_args):
        binding = self._review_current_shop_binding
        if binding is not None:
            self._schedule_review_scope_check(binding)

    def _schedule_review_scope_check(self, binding):
        owner = weakref.ref(self)
        def verify_after_change():
            view = owner()
            if (view is not None and not sip.isdeleted(view)
                    and view._review_current_shop_binding is binding
                    and not view._review_bound_shop_current(binding)):
                view._reject_changed_review_shop(binding)
        QTimer.singleShot(0, verify_after_change)

    @staticmethod
    def _review_sidebar_agrees(host, sid):
        """Reject a visible different selection while the host is switching."""
        try:
            shop_list = getattr(host, 'shop_list', None)
            if shop_list is None:
                return True
            item = shop_list.currentItem()
            selected = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            return selected is None or selected == sid
        except (AttributeError, RuntimeError, TypeError):
            return False

    def _use_current_review_shop(self):
        if self._review_history_scope is not None:
            return
        host_ref = self._review_reception_host
        host = host_ref() if host_ref is not None else None
        generation = self._review_history_generation
        try:
            sid = getattr(host, 'current_session_id', None)
            if not isinstance(sid, str) or not sid or getattr(host, '_disposed', True):
                raise ValueError('no_current_store')
            epochs = host._identity_epochs
            epoch = epochs.get(sid, 0)
            record = host.registry.get(sid)
            fields = ('session_id', 'platform', 'shop_id', 'user_id', 'identity_verified')
            if (type(record) is not dict or record.get('session_id') != sid
                    or record.get('identity_verified') is not True
                    or not all(isinstance(record.get(k), str) and record[k].strip() for k in ('shop_id', 'user_id'))
                    or host.account_states.get(sid) != 'verified'
                    or not self._review_sidebar_agrees(host, sid)):
                raise ValueError('identity_unverified')
            snapshot = tuple(record.get(k) for k in fields)
            current = host.registry.get(sid)
            if (sip.isdeleted(self) or generation != self._review_history_generation
                    or self._review_reception_host is None
                    or self._review_reception_host() is not host
                    or getattr(host, '_disposed', True) or host.current_session_id != sid
                    or host._identity_epochs is not epochs or epochs.get(sid, 0) != epoch
                    or host.account_states.get(sid) != 'verified' or not self._review_sidebar_agrees(host, sid)
                    or type(current) is not dict
                    or tuple(current.get(k) for k in fields) != snapshot):
                raise ValueError('identity_changed')
            index = self.review_history_platform.findData(record['platform'])
            if index < 0:
                raise ValueError('unsupported_platform')
            with QSignalBlocker(self.review_history_platform), QSignalBlocker(self.review_history_shop):
                self.review_history_platform.setCurrentIndex(index)
                self.review_history_shop.setText(record['shop_id'])
            self._invalidate_review_history()
            self._review_current_shop_binding = (self._review_reception_host, sid, epoch, snapshot)
            self.review_history_status.setText("已填写当前已核验店铺，请确认后查询。")
        except Exception:
            if (sip.isdeleted(self) or generation != self._review_history_generation
                    or self._review_reception_host is not host_ref):
                return
            with QSignalBlocker(self.review_history_shop):
                self.review_history_shop.clear()
            self._invalidate_review_history()
            self.review_history_status.setText("当前店铺身份未核验或已变化，请手动核对店铺 ID。")

    def _invalidate_review_history(self, *_args, detach_shop=True):
        self._review_history_generation += 1
        if detach_shop:
            self._review_current_shop_binding = None
        self._review_history_rows = ()
        self.review_history_search.setEnabled(True)
        self.review_history_list.setEnabled(False)
        self._render_review_history_page(0)
        self.review_history_status.setText("查询条件已更改，请重新查询。")

    def _review_bound_shop_current(self, binding):
        if binding is None:
            return True  # A manually entered shop ID is an explicit scope.
        try:
            host_ref, sid, epoch, snapshot = binding
            host = host_ref()
            fields = ('session_id', 'platform', 'shop_id', 'user_id', 'identity_verified')
            if (self._review_current_shop_binding is not binding
                    or host is None or self._review_reception_host is not host_ref
                    or getattr(host, '_disposed', True) or host.current_session_id != sid
                    or host._identity_epochs.get(sid, 0) != epoch
                    or host.account_states.get(sid) != 'verified' or not self._review_sidebar_agrees(host, sid)):
                return False
            record = host.registry.get(sid)
            return (type(record) is dict and tuple(record.get(k) for k in fields) == snapshot
                    and self._review_current_shop_binding is binding
                    and self._review_reception_host is host_ref and host_ref() is host
                    and not getattr(host, '_disposed', True) and host.current_session_id == sid
                    and host._identity_epochs.get(sid, 0) == epoch and host.account_states.get(sid) == 'verified'
                    and self._review_sidebar_agrees(host, sid))
        except Exception:
            return False

    def _reject_changed_review_shop(self, binding):
        if sip.isdeleted(self) or self._review_current_shop_binding is not binding:
            return
        with QSignalBlocker(self.review_history_shop):
            self.review_history_shop.clear()
        if self._review_history_scope is not None:
            self._review_current_shop_binding = None
            return
        self._invalidate_review_history()
        self.review_history_status.setText("当前店铺身份已变化，请重新选择店铺后查询。")

    def _set_dashboard_review_scope(self, scope, *, kind="unverified", title="概览筛选"):
        self.review_history_return_manager.hide()
        prior = self._review_history_scope
        if prior is None and scope is None:
            return
        if scope is not None and prior is None:
            self._review_history_manual_state = (
                self.review_history_kind.currentData(), self.review_history_toggle.isChecked(),
            )
        self._review_history_scope = scope
        if scope is None:
            kind, expanded = self._review_history_manual_state
            self._review_history_manual_state = None
            text = ""
        else:
            expanded = True
            time_basis = "日期按本地账本更新时间。" if scope.start is not None else "按本地账本更新时间排列。"
            text = f"{scope.description(title)}\n{time_basis}"
            if scope.operator_id is not None:
                text += " 按所选客服查询时，仅纳入归属已核验的记录。"
            self.review_history_clear_scope.setText(f"清除{title}")
        with QSignalBlocker(self.review_history_kind):
            index = self.review_history_kind.findData(kind)
            if index >= 0:
                self.review_history_kind.setCurrentIndex(index)
        with QSignalBlocker(self.review_history_toggle):
            self.review_history_toggle.setChecked(expanded)
        self.review_history_panel.setVisible(expanded)
        self.review_history_scope_label.setText(text)
        self.review_history_scope_label.setVisible(scope is not None)
        self.review_history_clear_scope.setVisible(scope is not None)
        for widget in (*self._general_review_widgets, self.review_history_platform,
                       self.review_history_shop, self.review_history_current):
            widget.setVisible(scope is None)
        self._invalidate_review_history(detach_shop=False)
        if scope is None and not self._review_bound_shop_current(self._review_current_shop_binding):
            self._reject_changed_review_shop(self._review_current_shop_binding)

    def show_dashboard_reconciliation(self, scope):
        return self.show_reconciliation_history(scope, kind="unverified", title="概览筛选")

    def show_reconciliation_history(self, scope, *, kind, title, from_shop_manager=False):
        if not isinstance(scope, ConfirmedReplyScope) or kind not in RECONCILIATION_HISTORY_LABELS:
            return False
        generation = self._review_history_generation
        self.tabs.setCurrentWidget(self._review_tab)
        if (sip.isdeleted(self) or self.tabs.currentWidget() is not self._review_tab
                or self._review_history_generation != generation):
            return False
        self._close_reconciliation()
        self._set_dashboard_review_scope(scope, kind=kind, title=title)
        self.review_history_return_manager.setVisible(from_shop_manager)
        self._review_tab.ensureWidgetVisible(self.review_history_scope_label)
        self._search_review_history()
        return True

    def _review_history_shop_filter(self):
        scope = self._review_history_scope
        if scope is not None:
            return scope.shop or (None, None)
        return self.review_history_platform.currentData(), self.review_history_shop.text().strip()

    def _search_review_history(self):
        if not self.review_history_search.isEnabled():
            return
        scope = self._review_history_scope
        platform, shop = self._review_history_shop_filter()
        kind = self.review_history_kind.currentData()
        if scope is None and not shop:
            self.review_history_status.setText("请填写平台店铺 ID。")
            return
        if kind not in RECONCILIATION_HISTORY_LABELS:
            self.review_history_status.setText("请选择要查询的账本状态。")
            return
        binding = self._review_current_shop_binding if scope is None else None
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
            return
        self._review_history_generation += 1
        generation = self._review_history_generation
        self.review_history_search.setEnabled(False)
        self.review_history_list.setEnabled(False)
        self.review_history_previous.setEnabled(False)
        self.review_history_next.setEnabled(False)
        self.review_history_detail.clear()
        self._set_history_conversation(None)
        status = "正在读取当前筛选的账本…" if scope is not None else "正在读取本店账本…"
        if self._review_history_rows:
            status += " 下方暂为上次结果。"
        self.review_history_status.setText(status)
        try:
            args = (generation, platform, shop, kind)
            if scope is not None:
                args += (scope,)
            threading.Thread(target=self._read_review_history, args=args,
                             name="reconciliation-history", daemon=True).start()
        except RuntimeError:
            self._apply_review_history(generation, [], "账本读取失败，请重新查询。")

    def _query_review_history(self, platform, shop, kind, *, message_key=None, scope=None):
        target = {"message_key": message_key} if message_key is not None else {}
        if scope is not None:
            return read_reconciliation_history(self._session_factory, self._ledger_path, platform, shop,
                                               kind=kind, scope=scope, **target)
        if kind == "cancelled":
            return read_cancelled_history(self._session_factory, self._ledger_path, platform, shop, **target)
        return read_reconciliation_history(self._session_factory, self._ledger_path, platform, shop,
                                           kind=kind, **target)

    def _read_review_history(self, generation, platform, shop, kind, scope=None):
        try:
            options = {"scope": scope} if scope is not None else {}
            records = self._query_review_history(platform, shop, kind, **options)
            error = ""
        except Exception:
            records, error = [], "账本读取失败，请重新查询。"
        try:
            self._review_history_ready.emit(generation, records, error)
        except RuntimeError:
            pass  # The workbench may have closed during the read.

    def _apply_review_history(self, generation, records, error):
        if generation != self._review_history_generation:
            return
        self.review_history_search.setEnabled(True)
        scope = self._review_history_scope
        binding = self._review_current_shop_binding if scope is None else None
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
            return
        stale_note = " 下方为上次结果，请重新查询后再核对。" if self._review_history_rows else ""
        if error:
            self.review_history_status.setText(error + stale_note)
            return
        platform, shop = self._review_history_shop_filter()
        kind = self.review_history_kind.currentData()
        if not isinstance(records, list) or any(
                not isinstance(row, ReconciliationHistoryEntry) or row.kind != kind
                or (not scope.includes_reconciliation(row) if scope is not None
                    else (row.target.platform, row.target.shop_id) != (platform, shop))
                for row in records) or len({row.target.message_key for row in records}) != len(records):
            self.review_history_status.setText("记录归属待核验，请重新查询。" + stale_note)
            return
        selected_key = self._selected_history_key()
        previous_page = self._review_history_page
        scroll_bar = self.review_history_list.verticalScrollBar()
        previous_scroll = scroll_bar.value()
        self._review_history_rows = tuple(records)
        selected_index = next((index for index, row in enumerate(records)
                               if row.target.message_key == selected_key), None)
        page = (self._review_history_page if selected_index is None
                else selected_index // _RECONCILIATION_HISTORY_PAGE_SIZE)
        self.review_history_list.setEnabled(True)
        self._render_review_history_page(page, selected_key)
        if selected_index is None and self._review_history_page == previous_page:
            scroll_bar.setValue(previous_scroll)
        label = "取消或超时结算" if kind == "cancelled" else RECONCILIATION_HISTORY_LABELS[kind]
        if scope is not None:
            status = f"当前筛选有 {len(records)} 条{label}记录。" if records else f"当前筛选暂无可核对的{label}记录。"
        else:
            status = f"本店账本共 {len(records)} 条{label}记录。" if records else f"未找到可核对到本店的{label}记录。"
        self.review_history_status.setText(status)
        if self._selected_history_key() is not None:
            self._review_history_selection_changed()

    def _move_review_history_page(self, direction):
        binding = self._review_current_shop_binding if self._review_history_scope is None else None
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
        elif self.review_history_list.isEnabled():
            self._render_review_history_page(self._review_history_page + direction)

    def _render_review_history_page(self, page, selected_key=None):
        records = self._review_history_rows
        size = _RECONCILIATION_HISTORY_PAGE_SIZE
        last_page = max(0, (len(records) - 1) // size)
        page = min(max(page, 0), last_page)
        self._review_history_page = page
        self._set_history_conversation(None)
        with QSignalBlocker(self.review_history_list):
            self.review_history_list.clear()
            self.review_history_detail.clear()
            for record in records[page * size:(page + 1) * size]:
                status = self._review_history_label(record)
                preview = " ".join(record.source_text.split())[:56] or "暂无关联买家原文"
                timestamp = self._review_history_time(record.updated_at)
                scope = self._review_history_scope
                if scope is not None and scope.shop is None:
                    platform_name = "抖音" if record.target.platform == "douyin" else "拼多多"
                    preview = f"{platform_name} {record.target.shop_id} · {preview}"
                item = QListWidgetItem(f"{timestamp}  {status}  {preview}", self.review_history_list)
                item.setData(Qt.ItemDataRole.UserRole, record.target)
                if record.target.message_key == selected_key:
                    self.review_history_list.setCurrentItem(item)
        self.review_history_page_label.setText(f"{page + 1} / {last_page + 1}" if records else "")
        self.review_history_previous.setEnabled(page > 0)
        self.review_history_next.setEnabled(page < last_page)

    @staticmethod
    def _review_history_label(record):
        if record.kind == "cancelled":
            return "超时结算" if record.ttl_settled else "账本取消"
        return RECONCILIATION_HISTORY_LABELS[record.kind]

    @staticmethod
    def _review_history_time(timestamp):
        try:
            return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OverflowError, OSError):
            return "时间待核验"

    def _review_history_selection_changed(self):
        self._review_history_selection_epoch += 1
        self._show_history_timeline()

    def _selected_history_target(self):
        selected = self.review_history_list.selectedItems()
        return selected[0].data(Qt.ItemDataRole.UserRole) if len(selected) == 1 else None

    def _selected_history_key(self):
        target = self._selected_history_target()
        return target.message_key if isinstance(target, ReconciliationTarget) else None

    def _set_history_conversation(self, link):
        self._review_history_conversation = link
        self.review_history_open.setEnabled(link is not None)
        self.review_history_open.setToolTip(
            "在对应店铺的接待页核对原会话。" if link is not None else "这条记录暂无可核验的原会话定位。")

    def _open_history_conversation(self):
        previous = self._review_history_conversation
        if (previous is None or self.tabs.currentWidget() is not self._review_tab
                or self.review_history_panel.isHidden()):
            return
        generation = self._review_history_generation
        selection_epoch = self._review_history_selection_epoch
        self._show_history_timeline()
        if (sip.isdeleted(self) or generation != self._review_history_generation
                or selection_epoch != self._review_history_selection_epoch
                or self.tabs.currentWidget() is not self._review_tab or self.review_history_panel.isHidden()):
            return
        if self._review_history_conversation == previous:
            self.reconciliation_conversation_requested.emit(previous)
        elif self._review_history_conversation is not None:
            self._set_history_conversation(None)
            self.review_history_status.setText("原会话归属已变化，请重新选择记录。")

    def prepare_ledger_return(self):
        generation = self._review_history_generation
        selection_epoch = self._review_history_selection_epoch
        from_manager = self.review_history_return_manager.isVisible()

        def resume():
            if (sip.isdeleted(self) or not self.isVisible()
                    or self.tabs.currentWidget() is not self._review_tab
                    or self.review_history_panel.isHidden() or self._review_history_generation != generation):
                return
            self.review_history_return_manager.setVisible(from_manager)
            if (self._review_history_selection_epoch == selection_epoch
                    and self._selected_history_key() is not None):
                self._show_history_timeline()

        return resume

    def _show_history_timeline(self):
        self._set_history_conversation(None)
        if not self.review_history_list.isEnabled():
            return
        target = self._selected_history_target()
        if not isinstance(target, ReconciliationTarget):
            self.review_history_detail.clear()
            return
        generation = self._review_history_generation
        selection_epoch = self._review_history_selection_epoch
        scope = self._review_history_scope
        binding = self._review_current_shop_binding if scope is None else None
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
            return
        platform, shop = self._review_history_shop_filter()
        if shop is not None and (target.platform, target.shop_id) != (platform, shop):
            self.review_history_detail.clear()
            return
        error = ""
        kind = self.review_history_kind.currentData()
        try:
            options = {"scope": scope} if scope is not None else {}
            records = self._query_review_history(platform, shop, kind, message_key=target.message_key, **options)
        except Exception:
            records, error = [], "详情读取失败，请重新查询。"
        if (sip.isdeleted(self) or generation != self._review_history_generation
                or selection_epoch != self._review_history_selection_epoch):
            return
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
            return
        if self._selected_history_target() != target:
            return
        if error:
            self.review_history_detail.setPlainText(error)
            return
        if (not isinstance(records, list) or len(records) != 1
                or not isinstance(records[0], ReconciliationHistoryEntry)
                or records[0].target != target or records[0].kind != kind
                or (scope is not None and not scope.includes_reconciliation(records[0]))):
            self.review_history_detail.setPlainText("记录的账本状态或归属已变化，请重新查询。")
            return
        record = records[0]
        status = self._review_history_label(record)
        if record.ttl_settled:
            status = "超时自动结算"
        evidence_note = "答复来源待核验" if kind == "answer_present" else "平台送达待核验"
        lines = [f"{status} · {evidence_note}",
                 f"本地更新时间 {self._review_history_time(record.updated_at)}",
                 f"买家标识 {target.customer_uid}"]
        if not record.source_text.strip():
            lines.extend(("", "暂无关联买家原文。"))
        for label, content in (("买家原文", record.source_text), ("本地客服记录", record.reply_text)):
            if not content.strip():
                continue
            if len(content) > 4000:
                content = content[:4000] + '…（内容过长，显示前 4000 字）'
            lines.extend(("", label, content))
        lines.extend(("", f"消息标识 {target.message_key}"))
        self.review_history_detail.setPlainText("\n".join(lines))
        if (not sip.isdeleted(self) and generation == self._review_history_generation
                and selection_epoch == self._review_history_selection_epoch
                and self._selected_history_target() == target and self._review_bound_shop_current(binding)
                and isinstance(record.conversation, ReconciliationConversation) and record.conversation.target == target):
            self._set_history_conversation(record.conversation)

    def _review_selection_key(self):
        selected = self.review_list.selectedItems()
        return selected[0].data(Qt.ItemDataRole.UserRole) if len(selected) == 1 else None

    def _review_selection_changed(self):
        self._review_selection_epoch += 1
        selected = self.review_list.selectedItems()
        row = self.review_list.row(selected[0]) if len(selected) == 1 else -1
        self.review_clear_selection_btn.setVisible(row >= 0)
        self._show_review_timeline(row)

    def _clear_review_selection(self):
        self.review_list.clearSelection()
        if not self._review_read_valid:
            self.review_count_label.setText("已清除选择。刷新后可核对当前待对账记录。")
        self.review_refresh_btn.setFocus(Qt.FocusReason.OtherFocusReason)

    def open_pending_reviews(self, target=None):
        if target is not None and not isinstance(target, ReconciliationTarget):
            return
        self.tabs.setCurrentWidget(self._review_tab)
        if sip.isdeleted(self) or self.tabs.currentWidget() is not self._review_tab:
            return
        self._set_dashboard_review_scope(None)
        if target is None:
            self._close_reconciliation()
            self.refresh_reviews()
            return
        self._reconciliation_target = target
        self.reconciliation_panel.show()
        self._review_tab.ensureWidgetVisible(self.reconciliation_panel)
        self._refresh_reconciliation()

    def _reconciliation_tab_changed(self, _index):
        if self.tabs.currentWidget() is not self._review_tab:
            self._close_reconciliation()

    def _close_reconciliation(self):
        self._reconciliation_generation += 1
        self._reconciliation_target = None
        self.reconciliation_panel.hide()
        self.reconciliation_detail.clear()

    def _refresh_reconciliation(self):
        target = self._reconciliation_target
        if target is None or self.tabs.currentWidget() is not self._review_tab:
            return
        self._reconciliation_generation += 1
        generation = self._reconciliation_generation
        self.reconciliation_refresh.setEnabled(False)
        self.reconciliation_detail.setPlainText("正在核对原消息账本…")
        try:
            threading.Thread(target=self._read_reconciliation, args=(generation, target),
                             name="reply-reconciliation", daemon=True).start()
        except RuntimeError:
            self._show_reconciliation(generation, None, "发送账本读取失败，请重新核对。")

    def _read_reconciliation(self, generation, target):
        try:
            from core.reception_auto_reply import DEFAULT_LEDGER_PATH

            ledger = self._ledger_path if self._ledger_path is not None else DEFAULT_LEDGER_PATH
            record = read_reconciliation_message(self._session_factory, ledger, target)
            error = ""
        except Exception:
            record, error = None, "发送账本读取失败，请重新核对。"
        try:
            self._reconciliation_ready.emit(generation, record, error)
        except RuntimeError:
            pass  # The owning workbench may have closed during the read.

    def _show_reconciliation(self, generation, record, error):
        target = self._reconciliation_target
        if (generation != self._reconciliation_generation or target is None
                or self.tabs.currentWidget() is not self._review_tab):
            return
        self.reconciliation_refresh.setEnabled(True)
        platform_label = {"pinduoduo": "拼多多", "douyin": "抖音飞鸽"}.get(target.platform, target.platform)
        lines = [f"核对范围 · {platform_label} · 店铺 ID {target.shop_id} · 买家 ID {target.customer_uid}"]
        if error:
            lines.append(error)
        elif record is None:
            lines.append("当前账本未找到这条消息，请回到质检记录核对。")
        elif record["chat_state"] == "conflict":
            lines.append("关联聊天与当前复核的店铺或买家不一致，请重新核对。")
        else:
            status_text = {
                "SENT_UNVERIFIED": "发送结果待核验。请先核对原店铺、原买家会话的出站记录，再决定是否补发。",
                "SENT": "本机账本已记录发送，送达请核对平台回执。",
                "ANSWER_PRESENT": "平台已有答复，答复来源待核验。",
                "CANCELLED": "本机账本已取消，平台送达仍待核验。",
            }
            if record["ttl_settled"]:
                lines.append("有超时结算记录，平台送达仍待核验。")
            elif record["status"] == "SENT_UNVERIFIED" and record.get("submitted") is True:
                lines.append("本机已记录提交，尚无平台确认。请先核对原店铺、原买家会话的出站记录，再决定是否补发。")
            else:
                lines.append(status_text.get(record["status"], "账本发送状态待核验。"))
            try:
                moment = datetime.fromtimestamp(record["updated_at"])
            except (ValueError, TypeError, OverflowError, OSError):
                pass
            else:
                lines.append(f"本地更新时间 {moment:%Y-%m-%d %H:%M:%S}")
            question = record["source_text"]
            if question:
                lines.extend(("已关联买家原文", question[:4000]))
            else:
                lines.append("暂无可核对的买家原文。")
        lines.append(f"消息标识 {target.message_key}")
        self.reconciliation_detail.setPlainText("\n".join(lines))

    def refresh_reviews(self):
        self._review_read_valid = False
        self._review_generation += 1
        generation = self._review_generation
        selected = self._review_selection_key()
        selection_epoch = self._review_selection_epoch
        try:
            view = pending_send_reviews(self._ledger_path,
                                        settle_ttl_seconds=self._settle_ttl_seconds)
        except Exception:
            if (not sip.isdeleted(self) and generation == self._review_generation
                    and selection_epoch == self._review_selection_epoch):
                self.review_count_label.setText("待对账读取失败，当前内容待核验")
            return
        if sip.isdeleted(self) or generation != self._review_generation:
            return
        if self._review_selection_epoch != selection_epoch or self._review_selection_key() != selected:
            self.review_count_label.setText("选择在刷新期间发生变化，请重新刷新")
            return
        unverified = view.get("unverified") if isinstance(view, dict) else None
        guards = view.get("store_guards") if isinstance(view, dict) else None
        if (not isinstance(unverified, list) or not isinstance(guards, list)
                or any(not isinstance(entry, dict) or not isinstance(entry.get("message_key"), str)
                       or not entry["message_key"] for entry in unverified)
                or any(not isinstance(guard, dict) or any(
                    not isinstance(guard.get(field), str) or not guard[field]
                    for field in ("store_key", "message_key")
                ) for guard in guards)):
            self.review_count_label.setText("待对账返回格式异常，当前内容待核验")
            return
        message_keys = [entry["message_key"] for entry in unverified]
        if (len(set(message_keys)) != len(message_keys)
                or any(len({guard[field] for guard in guards}) != len(guards)
                       for field in ("store_key", "message_key"))):
            self.review_count_label.setText("待对账记录标识重复，当前内容待核验")
            return
        if not unverified and not guards and selected is not None:
            self.review_count_label.setText(
                "未读取到待对账记录，可能为空或读取异常。已保留当前详情，可清除选择后刷新。")
            return
        self._review_keys = message_keys
        with QSignalBlocker(self.review_list):
            self.review_list.clear()
            selected_row = -1
            for entry in unverified:
                updated = entry.get("updated_at")
                when = "更新时间待核验"
                full_when = None
                if type(updated) in (int, float) and updated > 0:
                    try:
                        moment = datetime.fromtimestamp(updated)
                        when = moment.strftime("%m-%d %H:%M")
                        full_when = moment.strftime("本地更新时间 %Y-%m-%d %H:%M:%S")
                    except (ValueError, OverflowError, OSError):
                        pass
                stale = "发送结果与等待时长待核验"
                if full_when is not None and type(entry.get("stale")) is bool:
                    stale = "超过等待时长，结果仍待核验" if entry["stale"] else "等待中，结果待核验"
                item = QListWidgetItem(f"{stale}\n{when} · {entry['message_key'][:12]}…", self.review_list)
                detail = f"{entry['message_key']}\n{full_when or when}\n{stale}"
                item.setToolTip(f"<pre>{escape(detail)}</pre>")
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, detail)
                key = ("message", entry["message_key"])
                item.setData(Qt.ItemDataRole.UserRole, key)
                if key == selected:
                    selected_row = self.review_list.count() - 1
            for guard in guards:
                item = QListWidgetItem(f"店铺守卫\n店 {str(guard['store_key'])[:10]}… · "
                                       f"消息 {str(guard['message_key'])[:12]}…", self.review_list)
                identifiers = f"店铺守卫标识：{guard['store_key']}\n关联消息标识：{guard['message_key']}"
                item.setToolTip(f"<pre>{escape(identifiers)}</pre>")
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, identifiers)
                key = ("guard", guard['store_key'], guard['message_key'], guard.get('owner'))
                item.setData(Qt.ItemDataRole.UserRole, key)
                if key == selected:
                    selected_row = self.review_list.count() - 1
            self.review_list.setCurrentRow(selected_row)
        self.review_list.setVisible(bool(unverified or guards))
        self.review_clear_selection_btn.setVisible(selected_row >= 0)
        self._review_read_valid = True
        self._show_review_timeline(selected_row)
        if sip.isdeleted(self) or generation != self._review_generation:
            return
        self.review_detail.setPlaceholderText(
            "选中一条查看事件时间线（买家消息 / 回复 / 发送终态）" if unverified or guards else
            "本次未读取到待对账记录。可刷新或按店铺查询发送账本。")
        self.review_count_label.setText(
            f"不确定发送 {len(unverified)} 条 / 守卫 {len(guards)} 条（读取完整性待核验）")

    def _open_guard_message(self, item):
        key = item.data(Qt.ItemDataRole.UserRole)
        if key != self._review_selection_key() or not key or key[0] != "guard":
            return
        if not self._review_read_valid:
            self.review_count_label.setText("请先刷新待对账列表，再打开关联消息。")
            return
        message_key = key[2]
        if self._review_keys.count(message_key) == 1:
            self.review_list.setCurrentRow(self._review_keys.index(message_key))

    def _show_review_timeline(self, row: int):
        if not self._review_read_valid:
            self.review_detail.clear()
            if row >= 0:
                self.review_detail.setPlainText("待对账列表需要刷新后才能查看所选记录。")
            return
        if not 0 <= row < len(self._review_keys):
            if 0 <= row < self.review_list.count():
                _, store_key, message_key, _owner = self.review_list.item(row).data(Qt.ItemDataRole.UserRole)
                self.review_detail.setPlainText(
                    "这是店铺守卫记录，不代表发送成功或失败；请核对关联记录及平台状态。\n"
                    f"店铺守卫标识：{store_key}\n关联消息标识：{message_key}"
                    + ("\n双击守卫记录或按 Enter 查看关联消息。"
                       if self._review_keys.count(message_key) == 1
                       else "\n当前列表没有可唯一定位的关联待核验消息。")
                )
            else:
                self.review_detail.clear()
            return
        key = self._review_keys[row]
        generation = self._review_generation
        selection_epoch = self._review_selection_epoch
        try:
            timeline = record_timeline(self._session_factory,
                                       ledger_path=self._ledger_path,
                                       message_key=key)
        except Exception as exc:
            if (not sip.isdeleted(self) and generation == self._review_generation
                    and selection_epoch == self._review_selection_epoch
                    and self._review_selection_key() == ("message", key)):
                self.review_detail.setPlainText("时间线读取失败，请重新核验。")
            return
        if (sip.isdeleted(self) or generation != self._review_generation
                or selection_epoch != self._review_selection_epoch
                or self._review_selection_key() != ("message", key)):
            return
        if not isinstance(timeline, dict):
            self.review_detail.setPlainText(f"{key[:12]}…：消息记录未找到或暂不可读取；请核对数据来源与平台。")
            return
        if timeline.get("message_key", key) != key:
            self.review_detail.setPlainText("时间线与选中消息不一致，请刷新待对账列表。")
            return
        status = timeline.get('send_status')
        lines = [f"账本发送状态：{status}；请结合平台核对" if status else "发送状态不可读取，请核对平台"]
        if status == "SENT_UNVERIFIED":
            lines.append("发送结果待核验。账本可能在实际发送前写入此状态，请先在平台聊天记录中确认，再决定是否补发。")
        elif status == "SENT":
            lines.append("账本已记录发送。请以对应平台消息回执或买家收件核对送达。")
        updated_at = timeline.get("send_status_at")
        if type(updated_at) in (int, float) and updated_at > 0:
            try:
                updated = datetime.fromtimestamp(updated_at).strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, OverflowError, OSError):
                pass
            else:
                lines.append(f"账本状态更新时间（本地）：{updated}")
        lines.append(f"消息标识：{key}")
        settlement = timeline.get("settlement")
        if isinstance(settlement, dict) and settlement:
            lines.append(f"账本结算记录：{settlement.get('kind')} "
                         f"(TTL {settlement.get('ttl_seconds')}s)；不代表平台送达")
        events = timeline.get("events")
        if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
            lines.append("聊天记录详情暂不可核验。")
            events = []
        if events and any(not event.get("platform") or not event.get("shop_key") for event in events):
            lines.append("部分聊天记录缺少平台或店铺标识，请在平台核对归属。")
        for event in events:
            role = {"customer": "买家", "assistant": "客服回复记录"}.get(
                event.get("role"), event.get("role"))
            content = str(event.get("content") or "")
            if len(content) > 4000:
                content = content[:4000] + "…（内容过长，显示前 4000 字）"
            scope = " / ".join(str(event[field]) for field in ("platform", "shop_key") if event.get(field))
            label = f"{role} · {scope}" if scope else role
            source_info = [
                f"{title}：{event[field]}"
                for field, title in (("shop_name", "记录中的店名"), ("customer_uid", "买家标识"),
                                     ("chat_record_id", "聊天记录 ID"))
                if event.get(field)
            ]
            if source_info:
                lines.append(" · ".join(source_info))
            lines.append(f"{event.get('recorded_at')} [{label}] "
                         f"{content}")
        detail = "\n".join(lines)
        if self.review_detail.toPlainText() != detail:
            self.review_detail.setPlainText(detail)

    # ---------- 备注建议（B-24） ----------

    def _build_remark_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        conversation_hint = BodyLabel("粘贴同一客户的对话，每行使用「买家: 内容」或「客服: 内容」。")
        conversation_hint.setWordWrap(True)
        layout.addWidget(conversation_hint)
        self.remark_mode_status = CaptionLabel("")
        self.remark_mode_status.setWordWrap(True)
        layout.addWidget(self.remark_mode_status)
        pull_bar = FlowLayout(needAni=False)
        pull_bar.setContentsMargins(0, 0, 0, 0)
        pull_bar.setHorizontalSpacing(8)
        pull_bar.setVerticalSpacing(8)
        self.remark_platform_input = LineEdit()
        self.remark_platform_input.setFixedWidth(112)
        self.remark_platform_input.setPlaceholderText("抖音 / 拼多多")
        self.remark_platform_input.setToolTip("输入抖音、拼多多，或 douyin、pinduoduo。")
        self.remark_platform_input.setAccessibleName("查询平台")
        self.remark_platform_input.setAccessibleDescription(self.remark_platform_input.toolTip())
        self.remark_shop_input = LineEdit()
        self.remark_shop_input.setFixedWidth(132)
        self.remark_shop_input.setPlaceholderText("平台店铺 ID")
        self.remark_shop_input.setAccessibleName("查询平台店铺 ID")
        self.remark_pull_btn = PushButton("拉取最近对话")
        self.remark_pull_btn.clicked.connect(self.pull_recent_conversation)
        pull_bar.addWidget(self.remark_platform_input)
        pull_bar.addWidget(self.remark_shop_input)
        pull_bar.addWidget(self.remark_pull_btn)
        layout.addLayout(pull_bar)
        self.remark_shop_context = CaptionLabel("")
        self.remark_shop_context.setWordWrap(True)
        self.remark_shop_context.hide()
        layout.addWidget(self.remark_shop_context)
        self.remark_input = QPlainTextEdit()
        self.remark_input.setAccessibleName("生成订单备注的对话")
        self.remark_input.setPlaceholderText(
            "买家: 地址填错了，帮我改一下\n客服: 好的亲，稍等核对")
        layout.addWidget(self.remark_input, 2)
        order_hint = BodyLabel("订单状态（可选）")
        layout.addWidget(order_hint)
        self.remark_order_input = QPlainTextEdit()
        self.remark_order_input.setPlaceholderText("business_status=待发货")
        self.remark_order_input.setAccessibleName(order_hint.text())
        self.remark_order_input.setMaximumHeight(52)
        layout.addWidget(self.remark_order_input)
        bar = QHBoxLayout()
        self.remark_generate_btn = PushButton("生成建议")
        self.remark_generate_btn.clicked.connect(self.generate_remark_suggestions)
        self.remark_copy_btn = PushButton("复制建议")
        self.remark_copy_btn.setEnabled(False)
        self.remark_copy_btn.clicked.connect(self.copy_remark_suggestions)
        bar.addWidget(self.remark_generate_btn)
        bar.addWidget(self.remark_copy_btn)
        bar.addStretch(1)
        layout.addLayout(bar)
        self.remark_output = QPlainTextEdit()
        self.remark_output.setReadOnly(True)
        self.remark_output.setAccessibleName("订单备注建议")
        self.remark_output.setPlaceholderText(
            "建议在此生成；复制后到平台订单页人工提交（本页绝不自动写平台）")
        layout.addWidget(self.remark_output, 2)
        self.remark_status = CaptionLabel("建议仅供人工核对，未提交平台。")
        self.remark_status.setWordWrap(True)
        self._set_remark_status(self.remark_status.text())
        layout.addWidget(self.remark_status)
        for widget in (self.remark_platform_input, self.remark_shop_input,
                       self.remark_input, self.remark_order_input):
            widget.textChanged.connect(self._invalidate_remark_suggestion)
        self.remark_input.textChanged.connect(self._schedule_remark_preview)
        self.remark_order_input.textChanged.connect(self._schedule_remark_preview)
        self.remark_output.textChanged.connect(self._invalidate_remark_output)
        self._remark_entry_shop = None
        self.remark_platform_input.textChanged.connect(self._update_remark_shop_context)
        self.remark_shop_input.textChanged.connect(self._update_remark_shop_context)
        self._update_remark_shop_context()
        return page

    def _update_remark_shop_context(self):
        platform, shop_id, *_ = self._remark_scope()
        scope = self._remark_platform_code(platform), shop_id.strip()
        differs = self._remark_entry_shop is not None and scope != self._remark_entry_shop
        self.remark_shop_context.setText(
            '已保留原查询和草稿。拉取对话前，请核对填写的店铺与打开备注建议时的接待店铺。' if differs else '')
        self.remark_shop_context.setVisible(differs)
        self._update_remark_pull_action()

    def prefill_remark_shop(self, platform, shop_id):
        if platform not in ('douyin', 'pinduoduo') or not isinstance(shop_id, str) or not shop_id.strip():
            return
        self._remark_entry_shop = platform, shop_id.strip()
        if any(value.strip() for value in self._remark_scope()):
            self._update_remark_shop_context()
            return
        with QSignalBlocker(self.remark_platform_input), QSignalBlocker(self.remark_shop_input):
            self.remark_platform_input.setText(platform)
            self.remark_shop_input.setText(shop_id)
        self._invalidate_remark_suggestion()
        self._update_remark_shop_context()

    def _remark_pull_problem(self):
        if not self.remark_shop_input.text().strip():
            return "请先填写平台店铺ID。"
        if self._remark_platform_code(self.remark_platform_input.text()) not in ("douyin", "pinduoduo"):
            return "请输入抖音或拼多多。"
        return ""

    @staticmethod
    def _remark_platform_code(text):
        value = text.strip().casefold()
        return {"抖音": "douyin", "拼多多": "pinduoduo"}.get(value, value)

    def _update_remark_pull_action(self):
        problem = self._remark_pull_problem()
        self.remark_pull_btn.setEnabled(not problem)
        description = problem or "读取所填店铺在本机已记录的对话。"
        if not problem and self.remark_shop_context.text():
            description += self.remark_shop_context.text()
        self.remark_pull_btn.setToolTip(description)
        self.remark_pull_btn.setAccessibleDescription(description)

    def open_remark_suggestions(self):
        if self.tabs.currentWidget() is self._remark_tab:
            self._refresh_remark_mode()
        else:
            self.tabs.setCurrentWidget(self._remark_tab)

    @staticmethod
    def _remark_auto_enabled():
        try:
            return handoff_notify().get("order_note_enabled") is True
        except Exception:
            return False

    def _refresh_remark_mode(self, *_):
        self._remark_preview_timer.stop()
        if self.tabs.currentWidget() is self._remark_tab:
            automatic = self._remark_auto_enabled()
            self.remark_mode_status.setText("已启用自动生成。编辑本页对话或订单状态后更新建议。" if automatic
                                           else "当前为手动生成。点击「生成建议」更新草稿。")

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_remark_mode()

    def hideEvent(self, event):
        self._remark_preview_timer.stop()
        self.review_history_return_manager.hide()
        super().hideEvent(event)

    def _schedule_remark_preview(self):
        if (self.isVisible() and self.tabs.currentWidget() is self._remark_tab
                and self.remark_input.toPlainText().strip() and self._remark_auto_enabled()):
            self._remark_preview_timer.start()

    def _generate_remark_preview(self):
        if self.isVisible() and self.tabs.currentWidget() is self._remark_tab and self._remark_auto_enabled():
            self.generate_remark_suggestions()

    def _remark_scope(self):
        return (self.remark_platform_input.text(), self.remark_shop_input.text(),
                self.remark_input.toPlainText(), self.remark_order_input.toPlainText())

    def _invalidate_remark_suggestion(self, *_):
        self._remark_preview_timer.stop()
        self._remark_input_generation += 1
        if self._remark_ready is not None:
            self._set_remark_status("输入已变化，旧建议不可复制；请重新生成并核对。")
        self._remark_ready = None
        self.remark_copy_btn.setEnabled(False)

    def _invalidate_remark_output(self):
        self._remark_ready = None
        self.remark_copy_btn.setEnabled(False)
        self._set_remark_status("暂无可复制的备注建议。")

    def _read_remark_shop_messages(self, platform, shop_id):
        from sqlalchemy import select

        from core.di_container import container
        from database.db_manager import DatabaseManager
        from database.models import ChatRecord

        query = (select(ChatRecord.platform, ChatRecord.shop_key, ChatRecord.customer_uid,
                        ChatRecord.role, ChatRecord.content)
                 .where(ChatRecord.platform == platform, ChatRecord.shop_key == shop_id,
                        ChatRecord.role.in_(("customer", "assistant")))
                 .order_by(ChatRecord.created_at.desc(), ChatRecord.id.desc())
                 .limit(30))
        factory = self._session_factory or container.get(DatabaseManager).get_session
        with factory() as session:
            return [dict(row) for row in session.execute(query).mappings()]

    def pull_recent_conversation(self):
        """从接待库拉取该店最近收发，填进对话框（只读，旧→新排序）。"""
        self._remark_preview_timer.stop()
        self._remark_input_generation += 1
        self._remark_pull_generation += 1
        generation = self._remark_pull_generation
        platform_text = self.remark_platform_input.text().strip()
        platform = self._remark_platform_code(platform_text)
        shop_id = self.remark_shop_input.text().strip()
        draft = self.remark_input.toPlainText()

        def report(message):
            if self._remark_ready == (self._remark_scope(), self.remark_output.toPlainText()):
                self._set_remark_status(message)
            else:
                self.remark_output.setPlainText(message)

        problem = self._remark_pull_problem()
        if problem:
            report(problem)
            return
        try:
            events = self._read_remark_shop_messages(platform, shop_id)
        except Exception:
            if not sip.isdeleted(self) and generation == self._remark_pull_generation:
                report("对话读取失败；原有输入已保留。")
            return
        if sip.isdeleted(self) or generation != self._remark_pull_generation:
            return
        if (platform_text != self.remark_platform_input.text().strip()
                or shop_id != self.remark_shop_input.text().strip()
                or draft != self.remark_input.toPlainText()):
            report("读取期间平台、店铺或输入已变化；原有输入已保留，请重新核对。")
            return
        if not events:
            report(
                "未找到对话或数据暂不可读取；请在平台核对后手工粘贴同一客户的消息。")
            return
        if (type(events) is not list or any(type(event) is not dict for event in events)):
            report("对话数据格式待核验；请手工粘贴同一客户的消息。")
            return
        relevant = [event for event in events if event.get("role") in ("customer", "assistant")]
        if not relevant:
            report("没有可核验的对话；请手工粘贴同一客户的消息。")
            return
        if any(event.get("platform") != platform or event.get("shop_key") != shop_id
               or type(event.get("customer_uid")) is not str or not event["customer_uid"].strip()
               for event in relevant):
            report("平台、店铺或客户身份无法确认；未填充对话，请在平台核对后手工粘贴。")
            return
        if len({event["customer_uid"].strip() for event in relevant}) != 1:
            report("近期消息涉及多名客户；未拼接对话，请手工粘贴同一客户的消息。")
            return
        if any(not isinstance(event.get("content"), str) or not event["content"].strip()
               for event in relevant):
            report("对话包含无法读取的消息正文；原有输入已保留。")
            return
        # Keep imported message boundaries when generating the editable, line-based transcript.
        rows = [(event["role"], " ".join(line.strip() for line in event["content"].splitlines() if line.strip()))
                for event in relevant]
        label = {"customer": "买家", "assistant": "客服"}
        text = "\n".join(f"{label.get(role, role)}: {content}"
                         for role, content in reversed(rows))
        if draft.strip() and draft != text:
            report("已有对话输入未覆盖；请先复制备份或清空输入，再重新拉取。")
            return
        if draft == text:
            report("本地对话与当前输入一致，已保留当前内容。")
            return
        with QSignalBlocker(self.remark_input):
            self.remark_input.setPlainText(text)
        self._invalidate_remark_suggestion()
        self.remark_output.setPlainText(f"已拉取 {len(rows)} 条同一客户的最近消息；仍需人工核对具体会话及订单。")

    def generate_remark_suggestions(self):
        self._remark_preview_timer.stop()
        self._remark_pull_generation += 1
        self._remark_ready = None
        self.remark_copy_btn.setEnabled(False)
        self._set_remark_status("")
        self._remark_input_generation += 1
        generation = self._remark_input_generation
        scope = self._remark_scope()
        rows = parse_conversation(scope[2])
        if not rows:
            self.remark_output.setPlainText(
                "未解析到对话：请按 \"买家: 内容\" 每行一条填写。")
            return
        order = parse_order_line(scope[3])
        try:
            tips = suggest_order_remarks(messages=rows, order=order or None)
            if sip.isdeleted(self) or generation != self._remark_input_generation or scope != self._remark_scope():
                return
            text = build_remark_context(tips) if tips else ''
        except Exception:
            if not sip.isdeleted(self) and generation == self._remark_input_generation and scope == self._remark_scope():
                self.remark_output.clear()
                if not sip.isdeleted(self) and generation == self._remark_input_generation and scope == self._remark_scope():
                    self._set_remark_status("建议生成失败，当前输入已保留。请重试。")
            return
        if sip.isdeleted(self) or generation != self._remark_input_generation or scope != self._remark_scope():
            return
        if not tips:
            self.remark_output.setPlainText("当前对话未命中任何备注场景。")
            return
        self.remark_output.setPlainText(text)
        if (sip.isdeleted(self) or generation != self._remark_input_generation or scope != self._remark_scope()
                or self.remark_output.toPlainText() != text):
            return
        self._remark_ready = (scope, text)
        self.remark_copy_btn.setEnabled(bool(text.strip()))
        self._set_remark_status("建议仅供人工核对，未提交平台。")

    def _set_remark_status(self, text):
        self.remark_status.setText(text)
        self.remark_copy_btn.setAccessibleDescription("仅复制当前建议。"+text)

    def copy_remark_suggestions(self):
        output = self.remark_output.toPlainText()
        text = output.strip()
        ready = self._remark_ready
        if (not text or not self.remark_copy_btn.isEnabled()
                or ready != (self._remark_scope(), output)):
            return
        copied = False
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)
                copied = clipboard.text() == text
        except RuntimeError:
            pass
        if not sip.isdeleted(self) and self._remark_ready is ready:
            self._set_remark_status("建议已复制，可在平台订单页核对后人工提交。"
                                       if copied else "未确认已复制，请重试或手动选中建议复制。")

    # ---------- 售后动作（B-36：退款决策 + 改地址工单） ----------

    def _build_aftersale_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        refund_help = BodyLabel("① 退款建议（按配置金额阈值生成，异常转人工；建议未提交平台）")
        refund_help.setWordWrap(True)
        layout.addWidget(refund_help)
        refund_bar = FlowLayout(needAni=False)
        refund_bar.setContentsMargins(0, 0, 0, 0)
        refund_bar.setHorizontalSpacing(8)
        refund_bar.setVerticalSpacing(8)
        self.refund_amount_input = LineEdit()
        self.refund_amount_input.setFixedWidth(155)
        self.refund_amount_input.setPlaceholderText("退款金额（元），如 3.5")
        self.refund_amount_input.setAccessibleName("退款金额（元）")
        self.refund_decide_btn = PushButton("生成退款建议")
        self.refund_decide_btn.setToolTip("根据金额生成建议和话术草稿，供人工核实。")
        self.refund_decide_btn.setAccessibleDescription(self.refund_decide_btn.toolTip())
        self.refund_decide_btn.clicked.connect(self.decide_refund_action)
        refund_bar.addWidget(self.refund_amount_input)
        refund_bar.addWidget(self.refund_decide_btn)
        layout.addLayout(refund_bar)
        self.refund_amount_hint = CaptionLabel("")
        self.refund_amount_hint.setWordWrap(True)
        self.refund_amount_hint.hide()
        layout.addWidget(self.refund_amount_hint)
        self._refund_preview_amount = None
        self.refund_amount_input.textChanged.connect(self._update_refund_amount_hint)
        self.refund_output = QPlainTextEdit()
        self.refund_output.setReadOnly(True)
        self.refund_output.setAccessibleName("退款建议与执行结果")
        self.refund_output.setMaximumHeight(96)
        self.refund_output.setPlaceholderText(
            "处置决定与买家话术草稿；草稿只说\"办理中\"，无执行证明不承诺已完成")
        layout.addWidget(self.refund_output)
        refund_bar2 = FlowLayout(needAni=False)
        refund_bar2.setContentsMargins(0, 0, 0, 0)
        refund_bar2.setHorizontalSpacing(8)
        refund_bar2.setVerticalSpacing(8)
        self.refund_order_input = LineEdit()
        self.refund_order_input.setFixedWidth(185)
        self.refund_order_input.setPlaceholderText("订单号（执行平台动作必填）")
        self.refund_order_input.setAccessibleName("退款订单号")
        self.refund_execute_btn = PushButton("执行退款决定")
        self.refund_execute_btn.setToolTip("人工核实订单号和金额后操作。平台确认结果显示在下方。")
        self.refund_execute_btn.setAccessibleDescription(self.refund_execute_btn.toolTip())
        self.refund_execute_btn.clicked.connect(self.execute_refund_action)
        self.refund_records_btn = PushButton("刷新动作记录")
        self.refund_records_btn.clicked.connect(self.refresh_refund_actions)
        refund_bar2.addWidget(self.refund_order_input)
        refund_bar2.addWidget(self.refund_execute_btn)
        refund_bar2.addWidget(self.refund_records_btn)
        layout.addLayout(refund_bar2)
        self.refund_records = QListWidget()
        self.refund_records.setMaximumHeight(120)
        layout.addWidget(self.refund_records)

        ticket_help = BodyLabel("② 改地址工单（复制给快递处理，处理完点「已处理」）")
        ticket_help.setWordWrap(True)
        layout.addWidget(ticket_help)
        form = FlowLayout(needAni=False)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(8)
        self.ticket_tracking_input = LineEdit()
        self.ticket_tracking_input.setPlaceholderText("快递单号")
        self.ticket_tracking_input.setAccessibleName("快递单号")
        self.ticket_old_input = LineEdit()
        self.ticket_old_input.setPlaceholderText("原地址")
        self.ticket_old_input.setAccessibleName("原地址")
        self.ticket_new_input = LineEdit()
        self.ticket_new_input.setPlaceholderText("新地址")
        self.ticket_new_input.setAccessibleName("新地址")
        self.ticket_add_btn = PrimaryPushButton("添加工单")
        self.ticket_add_btn.clicked.connect(self.add_address_ticket)
        for widget in (self.ticket_tracking_input, self.ticket_old_input,
                       self.ticket_new_input):
            widget.setFixedWidth(180)
            form.addWidget(widget)
        form.addWidget(self.ticket_add_btn)
        layout.addLayout(form)
        self.ticket_status = CaptionLabel("")
        self.ticket_status.setWordWrap(True)
        self.ticket_status.hide()
        layout.addWidget(self.ticket_status)

        ticket_bar = FlowLayout(needAni=False)
        ticket_bar.setContentsMargins(0, 0, 0, 0)
        ticket_bar.setHorizontalSpacing(8)
        ticket_bar.setVerticalSpacing(8)
        self.ticket_copy_btn = PushButton("复制待处理（单号-原地址-新地址）")
        self.ticket_copy_btn.clicked.connect(self.copy_pending_tickets)
        self.ticket_done_btn = PushButton("标记选中为已处理")
        self.ticket_done_btn.clicked.connect(self.mark_ticket_processed)
        self.ticket_count_label = BodyLabel("待处理 0 单")
        ticket_bar.addWidget(self.ticket_copy_btn)
        ticket_bar.addWidget(self.ticket_done_btn)
        ticket_bar.addWidget(self.ticket_count_label)
        layout.addLayout(ticket_bar)

        self.ticket_list = QListWidget()
        self.ticket_list.currentRowChanged.connect(self._show_ticket_note)
        self.ticket_note = QPlainTextEdit()
        self.ticket_note.setReadOnly(True)
        self.ticket_note.setPlaceholderText("选中工单查看备注；复制后发给快递，处理完点\"已处理\"")
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.ticket_list)
        split.addWidget(self.ticket_note)
        split.setSizes([320, 160])
        layout.addWidget(split, 1)
        return page

    def _update_refund_amount_hint(self, text):
        hint = ""
        cents = None
        if text.strip():
            try:
                cents = _refund_amount_cents(text)
            except ValueError:
                hint = "请输入数字金额，最多 12 位整数、2 位小数，单位为元。"
        self.refund_amount_hint.setText(hint)
        self.refund_amount_hint.setVisible(bool(hint))
        self.refund_amount_input.setAccessibleDescription(hint)
        if self._refund_preview_amount is not None and cents != self._refund_preview_amount:
            self._refund_preview_amount = None
            self.refund_output.setPlainText("退款金额已变更，请重新生成建议。")

    def decide_refund_action(self):
        raw = self.refund_amount_input.text().strip()
        try:
            cents = _refund_amount_cents(raw)
        except ValueError:
            self.refund_output.setPlainText("请输入有限的数字金额（最多12位整数、2位小数，单位元）。")
            return
        result = decide_refund(cents)
        label = {"auto_approve": "建议同意", "auto_reject": "建议驳回",
                 "human": "转人工"}.get(result["decision"], result["decision"])
        text = f"建议：{label}（{result['reason']}）；尚未执行平台动作，售后事实及话术需人工核实"
        if result["draft"]:
            text += f"\n买家话术草稿：{result['draft']}"
        self._refund_preview_amount = cents
        self.refund_output.setPlainText(text)

    def execute_refund_action(self):
        self._refund_preview_amount = None
        raw = self.refund_amount_input.text().strip()
        order_id = self.refund_order_input.text().strip()
        if not order_id:
            self.refund_output.setPlainText("执行平台动作需要订单号。")
            return
        try:
            cents = _refund_amount_cents(raw)
        except ValueError:
            self.refund_output.setPlainText("请输入有限的数字金额（最多12位整数、2位小数，单位元）。")
            return
        decision = decide_refund(cents)["decision"]
        if decision == "human":
            self.refund_output.setPlainText(
                "金额缺失/非法 → 转人工，未执行任何平台动作。")
            return
        try:
            result = self._refund_executor.execute(decision=decision,
                                                   order_id=order_id)
        except ValueError as exc:
            self.refund_output.setPlainText(f"未执行：{exc}")
            return
        status_label = {
            "confirmed": "已确认（有官方回执）",
            "submitted_unverified": "已提交待核实（不承诺已完成）",
            "failed": "失败",
        }.get(result["status"], result["status"])
        text = f"执行结果：{status_label}"
        if result.get("error"):
            text += f"\n原因：{result['error']}"
        self.refund_output.setPlainText(text)
        self.refresh_refund_actions()

    def refresh_refund_actions(self):
        self.refund_records.clear()
        try:
            records = self._refund_executor.list_actions()
        except Exception as exc:
            self.refund_records.addItem(f"记录读取失败：{exc}")
            return
        for record in records[:100]:
            action = {"approve": "同意", "reject": "驳回"}.get(
                record.get("decision"), record.get("decision"))
            self.refund_records.addItem(
                f"#{record['id']} [{action}] 订单 {record.get('order_id') or '—'} "
                f"{record.get('status')}"
                + (f"（{record.get('error')[:40]}）" if record.get("error") else ""))

    def refresh_tickets(self):
        self._ticket_rows = self._ticket_store.list_tickets()
        self.ticket_list.clear()
        pending = [row for row in self._ticket_rows
                   if row.get("status") == "pending"]
        for row in self._ticket_rows:
            status = "待处理" if row.get("status") == "pending" else "已处理"
            QListWidgetItem(
                f"#{row['id']} {row.get('tracking_no')} "
                f"{row.get('old_address')}→{row.get('new_address')} [{status}]",
                self.ticket_list)
        self.ticket_count_label.setText(f"待处理 {len(pending)} 单")

    def add_address_ticket(self):
        tracking = self.ticket_tracking_input.text()
        old_address = self.ticket_old_input.text()
        new_address = self.ticket_new_input.text()
        for field, value in ((self.ticket_tracking_input, tracking), (self.ticket_new_input, new_address)):
            if not value.strip():
                self.ticket_note.setPlainText(f"请先填写{field.accessibleName()}。")
                tab = self.tabs.currentWidget()
                if isinstance(tab, QScrollArea) and field.isVisible():
                    tab.ensureWidgetVisible(field, 0, 8)
                    field.setFocus()
                return
        try:
            ticket_id = self._ticket_store.create_ticket(
                tracking_no=tracking, old_address=old_address, new_address=new_address)
        except (OSError, SQLiteError):
            self.ticket_status.setText("工单保存结果待核对，输入已保留。请重试或检查本机工单。")
            self.ticket_status.show()
            return
        if ticket_id is None:
            self.ticket_status.setText("未取得工单编号，输入已保留。")
            self.ticket_status.show()
            return
        for field, value in ((self.ticket_tracking_input, tracking), (self.ticket_old_input, old_address),
                             (self.ticket_new_input, new_address)):
            if field.text() == value:
                field.clear()
        try:
            self.refresh_tickets()
        except (OSError, SQLiteError):
            self.ticket_status.setText(f"已保存本机工单 #{ticket_id}，列表暂未刷新。")
        else:
            self.ticket_status.setText(f"已保存本机工单 #{ticket_id}，待交给快递处理。")
        self.ticket_status.show()

    def copy_pending_tickets(self):
        text = self._ticket_store.format_for_express(self._ticket_rows or [])
        if not text:
            self.ticket_status.setText("当前没有待处理工单可复制。")
            self.ticket_status.show()
            return
        copied = False
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)
                copied = clipboard.text() == text
        except RuntimeError:
            pass
        self.ticket_status.setText("待处理工单已复制，请核对后转交快递。"
                                   if copied else "未确认工单已复制，请重试。")
        self.ticket_status.show()

    def mark_ticket_processed(self):
        row = self.ticket_list.currentRow()
        if not 0 <= row < len(self._ticket_rows or []):
            self.ticket_note.setPlainText("请先在列表中选中要标记的工单。")
            return
        ticket = self._ticket_rows[row]
        if ticket.get("status") != "pending":
            self.ticket_note.setPlainText("该工单已是已处理状态。")
            return
        ticket_id = int(ticket["id"])
        try:
            changed = self._ticket_store.mark_processed([ticket_id])
        except (OSError, SQLiteError):
            self.ticket_status.setText(f"工单 #{ticket_id} 的本机处理状态待核对。")
            self.ticket_status.show()
            return
        message = (f"工单 #{ticket_id} 已在本机标记为已处理。"
                   if changed else f"工单 #{ticket_id} 的状态已变化，请核对本机记录。")
        try:
            self.refresh_tickets()
        except (OSError, SQLiteError):
            message += "列表暂未刷新。"
        self.ticket_status.setText(message)
        self.ticket_status.show()

    def _show_ticket_note(self, row: int):
        if not 0 <= row < len(self._ticket_rows or []):
            return
        ticket = self._ticket_rows[row]
        created = ticket.get("created_at")
        when = datetime.fromtimestamp(created).strftime("%m-%d %H:%M") \
            if isinstance(created, (int, float)) else "?"
        self.ticket_note.setPlainText(
            f"工单 #{ticket['id']}（{when} 建单）\n快递单号：{ticket.get('tracking_no')}\n"
            f"原地址：{ticket.get('old_address')}\n新地址：{ticket.get('new_address')}\n"
            f"备注：{ticket.get('note') or '无'}")

    # ---------- 运行日志（B-39：主界面可达） ----------

    def _build_log_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        self._log_host = layout
        return page

    def _ensure_log_tab(self, index: int):
        if self._log_built or self.tabs.tabText(index) != "运行日志":
            return
        from ui.log_ui import LogUI
        self._log_built = True
        log_view = LogUI()
        self._log_host.addWidget(log_view)
        self._install_workspace_focus_filters(log_view)
