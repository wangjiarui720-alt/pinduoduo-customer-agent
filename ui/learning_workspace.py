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

from html import escape

from datetime import datetime
import re
import weakref

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPoint, Qt, QSignalBlocker, QTimer
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QMessageBox,
                             QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSplitter,
                             QTabWidget, QVBoxLayout, QWidget)
from qfluentwidgets import (BodyLabel, CaptionLabel, LineEdit, PrimaryPushButton,
                            PushButton, SubtitleLabel)

from core.aftersale_actions import (AddressTicketStore, decide_refund)
from core.aftersale_executor import RefundExecutor
from core.chat_learning import harvest_pairs, mark_learned
from core.order_remark import build_remark_context, suggest_order_remarks
from core.reception_record_lookup import (pending_send_reviews,
                                          record_timeline, shop_events)

_ROLE_ALIASES = {
    "customer": "customer", "买家": "customer", "买": "customer", "c": "customer",
    "assistant": "assistant", "客服": "assistant", "客": "assistant", "a": "assistant",
    "human": "human", "人工": "human",
}

_SETTLE_TTL_SECONDS = 6 * 3600.0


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
        self._candidate_generation = 0
        self._candidate_read_valid = False
        self._candidate_mark_busy = False
        self._remark_pull_generation = 0
        self._remark_input_generation = 0
        self._remark_ready = None
        self._review_reception_host = None
        self._review_current_shop_binding = None
        self._ticket_store = ticket_store if ticket_store is not None \
            else AddressTicketStore()
        self._refund_executor = refund_executor if refund_executor is not None \
            else RefundExecutor()

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(SubtitleLabel("学习与对账工作台"))
        root.addWidget(CaptionLabel(
            "收割候选人工确认 · 未确认发送对账 · 备注建议人工提交 · 售后动作按边界执行"))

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
            if title == "待对账":
                self._review_tab = scroll
            self._install_workspace_focus_filters(page)
        # B-39：LogUI 首次切到本页才构建（自带 loguru sink，避免多实例重复注册）。
        self._log_built = False
        self.tabs.currentChanged.connect(self._ensure_log_tab)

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

    def refresh_candidates(self):
        self._candidate_generation += 1
        generation = self._candidate_generation
        self._candidate_read_valid = False
        self.learn_mark_btn.setEnabled(False)
        selected = self._selected_candidate_key()
        try:
            candidates = harvest_pairs(self._session_factory)
            if not isinstance(candidates, list) or any(
                not isinstance(item, dict)
                or any(not isinstance(item.get(field), str) for field in ("question", "answer"))
                or any(type(item.get(field)) is not int or item[field] <= 0
                       for field in ("customer_record_id", "assistant_record_id"))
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
            return
        if sip.isdeleted(self) or generation != self._candidate_generation:
            return
        current_key = self._selected_candidate_key()
        if current_key != selected:
            self.learn_count_label.setText("选择在刷新期间发生变化，请重新刷新后标记")
            return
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
        scope = self.candidate_shop_filter.currentData()
        names_by_scope = {}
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
                else:
                    label = f"{platform or '旧数据'} / {shop}"
                self.candidate_shop_filter.addItem(label, (platform, shop))
            self.candidate_shop_filter.setCurrentIndex(scopes.index(scope) + 1 if scope is not None else 0)
        self._candidate_read_valid = True
        self._filter_candidate_rows()

    @staticmethod
    def _candidate_scope(item):
        return str(item.get("platform") or "").strip(), str(item.get("shop_key") or "").strip()

    def _on_candidate_shop_changed(self):
        self._candidate_generation += 1
        self._filter_candidate_rows()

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
            if not total:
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
            return mark_learned(self._session_factory, record_ids=[record_id])
        except Exception as exc:
            self.candidate_detail.setPlainText(f"标记失败：{exc}")
            return 0

    # ---------- 待对账（B-37） ----------

    def _build_reviews_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        bar = QHBoxLayout()
        self.review_refresh_btn = PushButton("刷新待对账")
        self.review_refresh_btn.clicked.connect(self.refresh_reviews)
        self.review_count_label = BodyLabel("待对账尚未读取")
        bar.addWidget(self.review_refresh_btn)
        self.review_count_label.setWordWrap(True)
        bar.addWidget(self.review_count_label, 1)
        layout.addLayout(bar)
        # This view only lists currently unverified records and active guards.
        # A timeout-settled item is not included, even when delivery is unknown.
        review_scope = BodyLabel(
            "当前列表不包含已超时结算的记录。下方入口可查询本店最近 50 条聊天记录中的账本取消与超时结算，"
            "缺少聊天关联的记录可能查不到。账本结算不代表平台送达。"
        )
        review_scope.setObjectName("reviewScopeNotice")
        review_scope.setWordWrap(True)
        layout.addWidget(review_scope)
        self.review_history_toggle = PushButton("查询本店近期取消与超时结算")
        self.review_history_toggle.setCheckable(True)
        layout.addWidget(self.review_history_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.review_history_panel = QWidget()
        history_layout = QVBoxLayout(self.review_history_panel)
        history_layout.setContentsMargins(0, 0, 0, 0)
        history_bar = QHBoxLayout()
        self.review_history_platform = QComboBox()
        self.review_history_platform.setAccessibleName("对账查询的平台")
        self.review_history_platform.addItem("抖音", "douyin")
        self.review_history_platform.addItem("拼多多", "pinduoduo")
        self.review_history_shop = LineEdit()
        self.review_history_shop.setPlaceholderText("平台店铺 ID（在商家后台查看）")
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
        history_bar.addWidget(self.review_history_current)
        history_bar.addWidget(self.review_history_search)
        history_layout.addLayout(history_bar)
        self.review_history_status = BodyLabel("仅查本店最近 50 条聊天记录中的已关联记录；结果可能不完整。")
        self.review_history_status.setWordWrap(True)
        history_layout.addWidget(self.review_history_status)
        self.review_history_list = QListWidget()
        self.review_history_list.setMaximumHeight(140)
        self._review_history_selection_epoch = 0
        self.review_history_list.itemSelectionChanged.connect(self._review_history_selection_changed)
        history_layout.addWidget(self.review_history_list)
        self.review_history_detail = QPlainTextEdit()
        self.review_history_detail.setReadOnly(True)
        self.review_history_detail.setMaximumHeight(160)
        history_layout.addWidget(self.review_history_detail)
        self._review_history_generation = 0
        self.review_history_shop.textChanged.connect(self._invalidate_review_history)
        self.review_history_platform.currentIndexChanged.connect(self._invalidate_review_history)
        self.review_history_panel.hide()
        self.review_history_toggle.toggled.connect(self.review_history_panel.setVisible)
        layout.addWidget(self.review_history_panel)
        split = QSplitter(Qt.Orientation.Vertical)
        self.review_list = QListWidget()
        self._review_selection_epoch = 0
        self.review_list.itemSelectionChanged.connect(self._review_selection_changed)
        self.review_list.itemActivated.connect(self._open_guard_message)
        self.review_detail = QPlainTextEdit()
        self.review_detail.setReadOnly(True)
        self.review_detail.setPlaceholderText(
            "选中一条查看事件时间线（买家消息 / 回复 / 发送终态）")
        split.addWidget(self.review_list)
        split.addWidget(self.review_detail)
        split.setSizes([240, 200])
        layout.addWidget(split, 1)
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

    def _invalidate_review_history(self, *_args):
        self._review_history_generation += 1
        self._review_current_shop_binding = None
        with QSignalBlocker(self.review_history_list):
            self.review_history_list.clear()
        self.review_history_detail.clear()
        self.review_history_status.setText("查询条件已更改，请重新查询；结果仅覆盖近期聊天记录。")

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
        self._invalidate_review_history()
        self.review_history_status.setText("当前店铺身份已变化，请重新选择店铺后查询。")

    def _search_review_history(self):
        shop = self.review_history_shop.text().strip()
        platform = self.review_history_platform.currentData()
        if not shop:
            self.review_history_status.setText("请填写平台店铺 ID；不会修改平台或账本。")
            return
        binding = self._review_current_shop_binding
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
            return
        self._review_history_generation += 1
        generation = self._review_history_generation
        try:
            events = shop_events(self._session_factory, ledger_path=self._ledger_path,
                                 platform=platform, shop_id=shop, limit=50)
        except Exception:
            if (not sip.isdeleted(self) and generation == self._review_history_generation
                    and self.review_history_shop.text().strip() == shop
                    and self.review_history_platform.currentData() == platform):
                if not self._review_bound_shop_current(binding):
                    self._reject_changed_review_shop(binding)
                elif not sip.isdeleted(self):
                    self.review_history_list.setEnabled(False)
                    self.review_history_status.setText("记录读取失败，请重新核验。")
            return
        if (sip.isdeleted(self) or generation != self._review_history_generation
                or self.review_history_shop.text().strip() != shop
                or self.review_history_platform.currentData() != platform):
            return
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
            return
        if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
            self.review_history_list.setEnabled(False)
            self.review_history_status.setText("记录返回格式异常，请重新核验。")
            return
        previews = {}
        for event in events:
            if (event.get('send_status') != 'CANCELLED'
                    or str(event.get('shop_key') or '') != shop
                    or event.get('platform') not in ('', None, platform)):
                continue
            key = event.get('message_key')
            if not isinstance(key, str) or not key:
                continue
            priority = (event.get('platform') == platform, event.get('role') == 'customer')
            if key not in previews or priority > previews[key][0]:
                previews[key] = (priority, event)

        selected_key = self._selected_history_key()
        self.review_history_list.setEnabled(True)
        unverified_platform_count = 0
        with QSignalBlocker(self.review_history_list):
            self.review_history_list.clear()
            self.review_history_detail.clear()
            for key, (_, event) in previews.items():
                text = str(event.get('content') or '').replace('\n', ' ')[:40]
                platform_note = '' if event.get('platform') == platform else '[平台待核验] '
                if platform_note:
                    unverified_platform_count += 1
                item = QListWidgetItem(f"{platform_note}{event.get('recorded_at') or '时间待核验'}  {text}", self.review_history_list)
                item.setData(Qt.ItemDataRole.UserRole, key)
                if key == selected_key:
                    self.review_history_list.setCurrentItem(item)
        platform_note = f"（其中 {unverified_platform_count} 条平台待核验）" if unverified_platform_count else ""
        if not previews:
            self.review_history_status.setText(
                "最近 50 条聊天记录中未找到可关联的取消或超时结算。更早或缺少聊天关联的记录需另行核对。")
        else:
            self.review_history_status.setText(
                f"最近 50 条聊天记录中找到 {len(previews)} 条账本取消状态{platform_note}。"
                "取消原因和送达情况须逐条核验，结果可能不完整。")
        if self._selected_history_key() is not None:
            self._review_history_selection_changed()

    def _review_history_selection_changed(self):
        self._review_history_selection_epoch += 1
        self._show_history_timeline()

    def _selected_history_key(self):
        selected = self.review_history_list.selectedItems()
        return selected[0].data(Qt.ItemDataRole.UserRole) if len(selected) == 1 else None

    def _show_history_timeline(self):
        if not self.review_history_list.isEnabled():
            return
        key = self._selected_history_key()
        if not isinstance(key, str) or not key:
            self.review_history_detail.clear()
            return
        generation = self._review_history_generation
        selection_epoch = self._review_history_selection_epoch
        binding = self._review_current_shop_binding
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
            return
        try:
            timeline = record_timeline(self._session_factory, ledger_path=self._ledger_path, message_key=key)
        except Exception:
            timeline = None
        if (sip.isdeleted(self) or generation != self._review_history_generation
                or selection_epoch != self._review_history_selection_epoch):
            return
        if not self._review_bound_shop_current(binding):
            self._reject_changed_review_shop(binding)
            return
        if self._selected_history_key() != key:
            return
        if not isinstance(timeline, dict):
            self.review_history_detail.setPlainText("记录不可读取，请核对平台；不能据此判断是否送达。")
            return
        if timeline.get("message_key", key) != key:
            self.review_history_detail.setPlainText("时间线与选中消息不一致，请重新查询。")
            return
        events = timeline.get('events')
        platform = self.review_history_platform.currentData()
        shop = self.review_history_shop.text().strip()
        if (isinstance(events, list) and any(
                not isinstance(event, dict) or str(event.get('shop_key') or '') != shop
                or (event.get('platform') and event.get('platform') != platform)
                for event in events)):
            self.review_history_detail.setPlainText("记录店铺归属待核验，请到平台核对。")
            return
        status = timeline.get('send_status')
        if status != "CANCELLED":
            self.review_history_detail.setPlainText(
                f"账本状态：{status or '待核验'}。请重新查询后核对平台记录。")
            return
        settlement = timeline.get('settlement')
        detail = f"账本状态：{status}\n消息标识：{key}"
        if not isinstance(events, list) or not events:
            detail += "\n缺少聊天来源记录，无法核对平台与店铺归属。"
        elif any(not event.get('platform') for event in events):
            detail += "\n部分聊天记录缺少平台标识，归属请结合平台核对。"
        if isinstance(settlement, dict) and settlement.get('kind') == 'ttl_auto':
            detail += "\n存在超时自动结算记录；不代表平台送达。"
        else:
            detail += "\n取消原因待核验，不能据此判断平台送达。"
        for event in events if isinstance(events, list) else ():
            if not isinstance(event, dict):
                continue
            role = {'customer': '买家', 'assistant': '客服回复'}.get(event.get('role'), '记录')
            content = str(event.get('content') or '')
            if len(content) > 4000:
                content = content[:4000] + '…（内容过长，显示前 4000 字）'
            detail += f"\n{event.get('recorded_at') or ''} [{role}] {content}"
        self.review_history_detail.setPlainText(detail)

    def _review_selection_key(self):
        selected = self.review_list.selectedItems()
        return selected[0].data(Qt.ItemDataRole.UserRole) if len(selected) == 1 else None

    def _review_selection_changed(self):
        self._review_selection_epoch += 1
        selected = self.review_list.selectedItems()
        row = self.review_list.row(selected[0]) if len(selected) == 1 else -1
        self._show_review_timeline(row)

    def open_pending_reviews(self):
        self.tabs.setCurrentWidget(self._review_tab)
        if not sip.isdeleted(self) and self.tabs.currentWidget() is self._review_tab:
            self.refresh_reviews()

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
                "未读取到待对账记录，可能为空或读取异常。已保留当前详情，可取消选择后刷新。")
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
                item = QListWidgetItem(f"{entry['message_key'][:12]}… {when} {stale}", self.review_list)
                detail = f"{entry['message_key']}\n{full_when or when}\n{stale}"
                item.setToolTip(f"<pre>{escape(detail)}</pre>")
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, detail)
                key = ("message", entry["message_key"])
                item.setData(Qt.ItemDataRole.UserRole, key)
                if key == selected:
                    selected_row = self.review_list.count() - 1
            for guard in guards:
                item = QListWidgetItem(f"[守卫] 店 {str(guard['store_key'])[:10]}… "
                                       f"消息 {str(guard['message_key'])[:12]}…", self.review_list)
                identifiers = f"店铺守卫标识：{guard['store_key']}\n关联消息标识：{guard['message_key']}"
                item.setToolTip(f"<pre>{escape(identifiers)}</pre>")
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, identifiers)
                key = ("guard", guard['store_key'], guard['message_key'], guard.get('owner'))
                item.setData(Qt.ItemDataRole.UserRole, key)
                if key == selected:
                    selected_row = self.review_list.count() - 1
            self.review_list.setCurrentRow(selected_row)
        self._review_read_valid = True
        self._show_review_timeline(selected_row)
        if sip.isdeleted(self) or generation != self._review_generation:
            return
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
        layout.addWidget(BodyLabel("粘贴同一客户的对话（每行 \"买家: 内容\" / \"客服: 内容\"），或从接待库核对后拉取："))
        pull_bar = QHBoxLayout()
        self.remark_platform_input = LineEdit()
        self.remark_platform_input.setPlaceholderText("平台，如 pinduoduo")
        self.remark_shop_input = LineEdit()
        self.remark_shop_input.setPlaceholderText("店铺ID，如 854014318")
        self.remark_pull_btn = PushButton("拉取最近对话")
        self.remark_pull_btn.clicked.connect(self.pull_recent_conversation)
        pull_bar.addWidget(self.remark_platform_input, 1)
        pull_bar.addWidget(self.remark_shop_input, 1)
        pull_bar.addWidget(self.remark_pull_btn)
        layout.addLayout(pull_bar)
        self.remark_input = QPlainTextEdit()
        self.remark_input.setPlaceholderText(
            "买家: 地址填错了，帮我改一下\n客服: 好的亲，稍等核对")
        layout.addWidget(self.remark_input, 2)
        layout.addWidget(BodyLabel(
            "订单状态（可选，如：business_status=待发货; shipping_status=未发货）："))
        self.remark_order_input = QPlainTextEdit()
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
        self.remark_output.setPlaceholderText(
            "建议在此生成；复制后到平台订单页人工提交（本页绝不自动写平台）")
        layout.addWidget(self.remark_output, 2)
        self.remark_status = CaptionLabel("建议仅供人工核对，未提交平台。")
        layout.addWidget(self.remark_status)
        for widget in (self.remark_platform_input, self.remark_shop_input,
                       self.remark_input, self.remark_order_input):
            widget.textChanged.connect(self._invalidate_remark_suggestion)
        self.remark_output.textChanged.connect(self._invalidate_remark_output)
        return page

    def _remark_scope(self):
        return (self.remark_platform_input.text(), self.remark_shop_input.text(),
                self.remark_input.toPlainText(), self.remark_order_input.toPlainText())

    def _invalidate_remark_suggestion(self, *_):
        self._remark_input_generation += 1
        if self._remark_ready is not None:
            self.remark_status.setText("输入已变化，旧建议不可复制；请重新生成并核对。")
        self._remark_ready = None
        self.remark_copy_btn.setEnabled(False)

    def _invalidate_remark_output(self):
        self._remark_ready = None
        self.remark_copy_btn.setEnabled(False)

    def pull_recent_conversation(self):
        """从接待库拉取该店最近收发，填进对话框（只读，旧→新排序）。"""
        self._remark_pull_generation += 1
        generation = self._remark_pull_generation
        platform = self.remark_platform_input.text().strip()
        shop_id = self.remark_shop_input.text().strip()
        draft = self.remark_input.toPlainText()
        if not platform or not shop_id:
            self.remark_output.setPlainText("请先填写平台和店铺ID。")
            return
        try:
            events = shop_events(self._session_factory,
                                 ledger_path=self._ledger_path,
                                 platform=platform, shop_id=shop_id, limit=30)
        except Exception as exc:
            if not sip.isdeleted(self) and generation == self._remark_pull_generation:
                self.remark_output.setPlainText("对话读取失败；原有输入已保留。")
            return
        if sip.isdeleted(self) or generation != self._remark_pull_generation:
            return
        if (platform != self.remark_platform_input.text().strip()
                or shop_id != self.remark_shop_input.text().strip()
                or draft != self.remark_input.toPlainText()):
            self.remark_output.setPlainText("读取期间平台、店铺或输入已变化；原有输入已保留，请重新核对。")
            return
        if not events:
            self.remark_output.setPlainText(
                "未找到对话或数据暂不可读取；请在平台核对后手工粘贴同一客户的消息。")
            return
        if (type(events) is not list or any(type(event) is not dict for event in events)):
            self.remark_output.setPlainText("对话数据格式待核验；请手工粘贴同一客户的消息。")
            return
        relevant = [event for event in events if event.get("role") in ("customer", "assistant")]
        if not relevant:
            self.remark_output.setPlainText("没有可核验的对话；请手工粘贴同一客户的消息。")
            return
        if any(event.get("platform") != platform or event.get("shop_key") != shop_id
               or type(event.get("customer_uid")) is not str or not event["customer_uid"].strip()
               for event in relevant):
            self.remark_output.setPlainText("平台、店铺或客户身份无法确认；未填充对话，请在平台核对后手工粘贴。")
            return
        if len({event["customer_uid"].strip() for event in relevant}) != 1:
            self.remark_output.setPlainText("近期消息涉及多名客户；未拼接对话，请手工粘贴同一客户的消息。")
            return
        rows = [(event.get("role"), event.get("content")) for event in relevant]
        label = {"customer": "买家", "assistant": "客服"}
        text = "\n".join(f"{label.get(role, role)}: {content}"
                         for role, content in reversed(rows))
        if draft.strip() and draft != text:
            self.remark_output.setPlainText("已有对话输入未覆盖；请先保存或清空，再重新拉取。")
            return
        self.remark_input.setPlainText(text)
        self.remark_output.setPlainText(f"已拉取 {len(rows)} 条同一客户的最近消息；仍需人工核对具体会话及订单。")

    def generate_remark_suggestions(self):
        self._remark_ready = None
        self.remark_copy_btn.setEnabled(False)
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
        except Exception as exc:
            if not sip.isdeleted(self) and generation == self._remark_input_generation and scope == self._remark_scope():
                self.remark_output.setPlainText("建议生成失败，请检查后重试。")
            return
        if sip.isdeleted(self) or generation != self._remark_input_generation or scope != self._remark_scope():
            return
        if not tips:
            self.remark_output.setPlainText("当前对话未命中任何备注场景。")
            return
        text = build_remark_context(tips)
        if sip.isdeleted(self) or generation != self._remark_input_generation or scope != self._remark_scope():
            return
        self.remark_output.setPlainText(text)
        if (sip.isdeleted(self) or generation != self._remark_input_generation or scope != self._remark_scope()
                or self.remark_output.toPlainText() != text):
            return
        self._remark_ready = (scope, text)
        self.remark_copy_btn.setEnabled(bool(text.strip()))
        self.remark_status.setText("建议仅供人工核对，未提交平台。")

    def copy_remark_suggestions(self):
        text = self.remark_output.toPlainText().strip()
        if (not text or not self.remark_copy_btn.isEnabled() or self._remark_ready is None
                or self._remark_ready != (self._remark_scope(), self.remark_output.toPlainText())):
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)

    # ---------- 售后动作（B-36：退款决策 + 改地址工单） ----------

    def _build_aftersale_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        layout.addWidget(BodyLabel("① 退款建议（按配置金额阈值生成建议，异常转人工；不代表平台已处理）："))
        refund_bar = QHBoxLayout()
        self.refund_amount_input = LineEdit()
        self.refund_amount_input.setPlaceholderText("退款金额（元），如 3.5")
        self.refund_decide_btn = PushButton("生成处置")
        self.refund_decide_btn.clicked.connect(self.decide_refund_action)
        refund_bar.addWidget(self.refund_amount_input, 1)
        refund_bar.addWidget(self.refund_decide_btn)
        layout.addLayout(refund_bar)
        self.refund_output = QPlainTextEdit()
        self.refund_output.setReadOnly(True)
        self.refund_output.setMaximumHeight(96)
        self.refund_output.setPlaceholderText(
            "处置决定与买家话术草稿；草稿只说\"办理中\"，无执行证明不承诺已完成")
        layout.addWidget(self.refund_output)
        refund_bar2 = QHBoxLayout()
        self.refund_order_input = LineEdit()
        self.refund_order_input.setPlaceholderText("订单号（执行平台动作必填）")
        self.refund_execute_btn = PushButton("执行决定")
        self.refund_execute_btn.clicked.connect(self.execute_refund_action)
        self.refund_records_btn = PushButton("刷新动作记录")
        self.refund_records_btn.clicked.connect(self.refresh_refund_actions)
        refund_bar2.addWidget(self.refund_order_input, 1)
        refund_bar2.addWidget(self.refund_execute_btn)
        refund_bar2.addWidget(self.refund_records_btn)
        layout.addLayout(refund_bar2)
        self.refund_records = QListWidget()
        self.refund_records.setMaximumHeight(120)
        layout.addWidget(self.refund_records)

        layout.addWidget(BodyLabel(
            "② 改地址工单（复制给快递处理，处理完点\"已处理\"）："))
        form = QHBoxLayout()
        self.ticket_tracking_input = LineEdit()
        self.ticket_tracking_input.setPlaceholderText("快递单号")
        self.ticket_old_input = LineEdit()
        self.ticket_old_input.setPlaceholderText("原地址")
        self.ticket_new_input = LineEdit()
        self.ticket_new_input.setPlaceholderText("新地址")
        self.ticket_add_btn = PrimaryPushButton("添加工单")
        self.ticket_add_btn.clicked.connect(self.add_address_ticket)
        for widget in (self.ticket_tracking_input, self.ticket_old_input,
                       self.ticket_new_input):
            form.addWidget(widget, 1)
        form.addWidget(self.ticket_add_btn)
        layout.addLayout(form)

        ticket_bar = QHBoxLayout()
        self.ticket_copy_btn = PushButton("复制待处理（单号-原地址-新地址）")
        self.ticket_copy_btn.clicked.connect(self.copy_pending_tickets)
        self.ticket_done_btn = PushButton("标记选中为已处理")
        self.ticket_done_btn.clicked.connect(self.mark_ticket_processed)
        self.ticket_count_label = BodyLabel("待处理 0 单")
        ticket_bar.addWidget(self.ticket_copy_btn)
        ticket_bar.addWidget(self.ticket_done_btn)
        ticket_bar.addStretch(1)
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
        self.refund_output.setPlainText(text)

    def execute_refund_action(self):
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
        self.ticket_list.clear()
        self._ticket_rows = self._ticket_store.list_tickets()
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
        ticket_id = self._ticket_store.create_ticket(
            tracking_no=self.ticket_tracking_input.text(),
            old_address=self.ticket_old_input.text(),
            new_address=self.ticket_new_input.text())
        if ticket_id is None:
            self.ticket_note.setPlainText("需要至少填写快递单号与新地址。")
            return
        self.ticket_tracking_input.clear()
        self.ticket_old_input.clear()
        self.ticket_new_input.clear()
        self.refresh_tickets()

    def copy_pending_tickets(self):
        text = self._ticket_store.format_for_express(self._ticket_rows or [])
        if not text:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)

    def mark_ticket_processed(self):
        row = self.ticket_list.currentRow()
        if not 0 <= row < len(self._ticket_rows or []):
            self.ticket_note.setPlainText("请先在列表中选中要标记的工单。")
            return
        ticket = self._ticket_rows[row]
        if ticket.get("status") != "pending":
            self.ticket_note.setPlainText("该工单已是已处理状态。")
            return
        self._ticket_store.mark_processed([int(ticket["id"])])
        self.refresh_tickets()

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
