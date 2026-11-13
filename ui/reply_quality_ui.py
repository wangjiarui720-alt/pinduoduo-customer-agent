"""回复质检：质检 AI 回复质量（买家问题 → AI 回复），对齐 OneDesk ReplyQualityControl。

OneDesk views__controls__replyqualitycontrol.baml.json 结构：
- 筛选行（Border CornerRadius=8 Padding=16）：平台下拉 PlatformOptions/SelectedPlatform、
  店铺下拉 ShopOptions/SelectedShop、买家名 BuyerName、会话文本 ConversationText、
  搜索 SearchCommand、重置 ResetCommand
- 列表（Border CornerRadius=8）：表头 6 列 + Records（每行 Grid Height=72 + 行间分隔线）
  Record.Platform / Record.ShopName / Record.BuyerName / Record.BuyerQuestion / Record.AiReply /
  DataContext.EditCommand（编辑复核）
- 分页：PageInfo + 上一页/下一页（PreviousPageCommand/NextPageCommand）

本地数据源：RiskReviewStore（先回复再复核的高风险回复队列），字段
source_text(买家消息)/reply_text(AI回复)/platform/shop_id/customer_uid/sent_at/
send_status/status(pending|done)/note。
"""
from __future__ import annotations

import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
                             QWidget, QSizePolicy, QMessageBox)
from qfluentwidgets import SubtitleLabel, CaptionLabel, BodyLabel, ComboBox, LineEdit, PushButton, PrimaryPushButton

_PAGE_SIZE = 20
_COLUMNS = ("平台", "店铺", "买家昵称", "买家对话", "AI 回复", "操作")


class ReplyQualityUI(QFrame):
    """回复质检列表页：筛选 + 六列表格 + 分页 + 标记已处理。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("回复质检")
        self._store = None
        self._registry = None
        self._records: list[dict] = []
        self._filtered: list[dict] = []
        self._page = 0
        self._shop_names: dict[str, str] = {}
        self._try_bind_store()
        self._try_bind_registry()
        self.setStyleSheet("""
            QFrame#回复质检 { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,
                stop:0 #F3F7FC,stop:0.55 #FDFEFF,stop:1 #E8F1FB); }
            QFrame#qualityFilterBar { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }
            QTableWidget { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:8px; }
            QTableWidget::item { border-bottom:1px solid #F0F3F8; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(SubtitleLabel("回复质检"))
        root.addWidget(CaptionLabel("人工复核 AI 回复质量：核对买家问题与已发送回复，确认无误或修正沉淀规则"))

        # 筛选行（OneDesk：平台 / 店铺 / 买家 / 会话文本 / 搜索 / 重置）
        filter_bar = QFrame()
        filter_bar.setObjectName("qualityFilterBar")
        fl = QHBoxLayout(filter_bar)
        fl.setContentsMargins(16, 10, 16, 10)
        fl.setSpacing(8)
        fl.addWidget(CaptionLabel("平台"))
        self.platform_filter = ComboBox()
        self.platform_filter.setMinimumWidth(120)
        self.platform_filter.currentTextChanged.connect(self._on_filter_changed)
        fl.addWidget(self.platform_filter)
        fl.addWidget(CaptionLabel("状态"))
        self.status_filter = ComboBox()
        self.status_filter.addItems(["待复核", "已处理", "全部"])
        self.status_filter.setMinimumWidth(100)
        self.status_filter.currentTextChanged.connect(self._on_filter_changed)
        fl.addWidget(self.status_filter)
        fl.addWidget(CaptionLabel("搜索"))
        self.search_edit = LineEdit()
        self.search_edit.setPlaceholderText("买家 / 客户消息 / AI 回复关键词")
        self.search_edit.setMinimumWidth(220)
        fl.addWidget(self.search_edit, 1)
        self.search_button = PrimaryPushButton("搜索")
        self.search_button.clicked.connect(self._apply_filters)
        fl.addWidget(self.search_button)
        self.reset_button = PushButton("重置")
        self.reset_button.clicked.connect(self._reset_filters)
        fl.addWidget(self.reset_button)
        root.addWidget(filter_bar)

        # 列表（六列）
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(72)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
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
        root.addWidget(self.status_note)

        self._timer = QTimer(self)
        self._timer.setInterval(15000)
        self._timer.timeout.connect(self.reload)
        self._timer.start()
        self.reload()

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
        """shop_id -> 真实店名（一次性缓存，缺失时回退 shop_id）。"""
        self._shop_names = {}
        if self._registry is None:
            return
        try:
            for session in self._registry.list_sessions():
                shop_id = session.get("shop_id")
                if shop_id and shop_id not in self._shop_names:
                    self._shop_names[str(shop_id)] = session.get("display_name") or str(shop_id)
        except Exception:  # noqa: BLE001
            self._shop_names = {}

    def _shop_name(self, shop_id):
        return self._shop_names.get(str(shop_id), shop_id or "—")

    # ---- refresh / filter / paginate ------------------------------------

    def reload(self):
        """重读风险复核队列并套用当前筛选。"""
        if self._store is None:
            self._records = []
            self.status_note.setText("回复质检数据源不可用，稍后自动重试。")
        else:
            try:
                self._records = sorted(self._store.list_items(),
                                       key=lambda item: item.get("sent_at") or 0, reverse=True)
                self.status_note.setText("")
            except Exception:  # noqa: BLE001
                self._records = []
                self.status_note.setText("回复质检记录读取失败，稍后自动重试。")
        self._refresh_shop_names()
        self._sync_platform_options()
        self._apply_filters()

    def _sync_platform_options(self):
        current = self.platform_filter.currentText()
        self.platform_filter.blockSignals(True)
        try:
            self.platform_filter.clear()
            self.platform_filter.addItem("全部平台")
            seen = set()
            for item in self._records:
                platform = str(item.get("platform") or "other")
                if platform and platform not in seen:
                    seen.add(platform)
                    self.platform_filter.addItem(platform)
            idx = self.platform_filter.findText(current)
            self.platform_filter.setCurrentIndex(idx if idx >= 0 else 0)
        finally:
            self.platform_filter.blockSignals(False)

    def _on_filter_changed(self, *_args):
        self._apply_filters()

    def _reset_filters(self):
        self.platform_filter.blockSignals(True)
        self.status_filter.blockSignals(True)
        self.search_edit.setText("")
        self.platform_filter.setCurrentIndex(0)
        self.status_filter.setCurrentIndex(0)
        self.platform_filter.blockSignals(False)
        self.status_filter.blockSignals(False)
        self._apply_filters()

    def _apply_filters(self):
        platform = self.platform_filter.currentText()
        status = self.status_filter.currentText()
        keyword = self.search_edit.text().strip().casefold()
        result = []
        for item in self._records:
            if platform not in ("", "全部平台") and item.get("platform") != platform:
                continue
            if status == "待复核" and item.get("status") == "done":
                continue
            if status == "已处理" and item.get("status") != "done":
                continue
            if keyword:
                haystack = " ".join(str(item.get(field) or "") for field in
                                    ("customer_uid", "source_text", "reply_text", "shop_id")).casefold()
                if keyword not in haystack:
                    continue
            result.append(item)
        self._filtered = result
        self._page = 0
        self._render_page()

    def _turn_page(self, delta):
        total_pages = max(1, (len(self._filtered) + _PAGE_SIZE - 1) // _PAGE_SIZE)
        new_page = max(0, min(total_pages - 1, self._page + delta))
        if new_page != self._page:
            self._page = new_page
            self._render_page()

    def _render_page(self):
        total = len(self._filtered)
        total_pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
        self._page = min(self._page, total_pages - 1)
        start = self._page * _PAGE_SIZE
        chunk = self._filtered[start:start + _PAGE_SIZE]
        self.page_label.setText("第 %d / %d 页 · 共 %d 条" % (self._page + 1, total_pages, total))
        self.prev_button.setEnabled(self._page > 0)
        self.next_button.setEnabled(self._page < total_pages - 1)

        self.table.setRowCount(0)
        self.table.setRowCount(len(chunk))
        for row_idx, item in enumerate(chunk):
            platform_item = QTableWidgetItem(str(item.get("platform") or "—"))
            shop_item = QTableWidgetItem(self._shop_name(item.get("shop_id")))
            buyer_item = QTableWidgetItem(str(item.get("customer_uid") or "—"))
            source_item = QTableWidgetItem(str(item.get("source_text") or ""))
            source_item.setToolTip(str(item.get("source_text") or ""))
            reply_text = str(item.get("reply_text") or "")
            reply_item = QTableWidgetItem(reply_text)
            reply_item.setToolTip(reply_text)
            # OneDesk 1:1（E10）：内容自动质检标注（广告法/承诺/夸大/长度）
            try:
                from core.reply_quality_check import check_reply, dedupe_terms
                issues = dedupe_terms(check_reply(reply_text))
            except Exception:
                issues = []
            if issues:
                summary = "；".join(f"{i['kind_label']}「{i['term']}」" for i in issues)
                reply_item.setText(f"⚠ {reply_text}")
                reply_item.setToolTip(f"质检问题：{summary}\n\n{reply_text}")
                reply_item.setForeground(QColor("#B42318"))
            self.table.setItem(row_idx, 0, platform_item)
            self.table.setItem(row_idx, 1, shop_item)
            self.table.setItem(row_idx, 2, buyer_item)
            self.table.setItem(row_idx, 3, source_item)
            self.table.setItem(row_idx, 4, reply_item)
            key = item.get("key")
            if item.get("status") == "done":
                done_label = QLabel("已修正" if item.get("edited_reply") else "已处理")
                done_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                done_label.setStyleSheet("color:#197A67;font-size:12px;border:none;")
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
                edit_button.clicked.connect(lambda _checked, k=key, it=item: self._edit_reply(k, it))
                done_button = QPushButton("标记已处理")
                done_button.setStyleSheet(
                    "QPushButton { background:#DCEBFF; color:#4265F5; border:1px solid #C8DDF4;"
                    " border-radius:6px; padding:4px 10px; font-size:12px; }"
                    "QPushButton:hover { background:#DCEBFF; }"
                )
                done_button.clicked.connect(lambda _checked, k=key: self._mark_done(k))
                cell_layout.addWidget(edit_button)
                cell_layout.addWidget(done_button)
                self.table.setCellWidget(row_idx, 5, cell)

    def _edit_reply(self, key, item):
        """修改回复内容弹窗（OneDesk 1:1 ReplyQualityEditDialogWindow）。

        原程序结构：买家问题（只读）→ 当前回复（只读）→ 修改后的回复
        （可编辑）→「添加到策略知识库，下次遇到类似问题使用此回复」复选框
        → 取消/保存。保存即结案转存（原程序 Save 等价于本项目的
        update_reply(mark_done=True)）。自动质检摘要为本项目增强，置于
        修改栏上方。
        """
        from PyQt6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout,
                                     QPlainTextEdit, QPushButton, QTextEdit,
                                     QVBoxLayout)
        from core.reply_quality_check import check_reply, dedupe_terms

        dialog = QDialog(self)
        dialog.setWindowTitle("修改回复内容")
        dialog.resize(560, 520)
        layout = QVBoxLayout(dialog)

        question_label = QLabel("买家问题")
        question_label.setStyleSheet("font-size:13px;")
        layout.addWidget(question_label)
        source_view = QTextEdit(str(item.get("source_text") or ""))
        source_view.setReadOnly(True)
        source_view.setPlaceholderText("QuestionBox")
        source_view.setMaximumHeight(82)
        layout.addWidget(source_view)

        reply_text = str(item.get("reply_text") or "")
        current_label = QLabel("当前回复")
        current_label.setStyleSheet("font-size:13px;")
        layout.addWidget(current_label)
        current_view = QTextEdit(reply_text)
        current_view.setReadOnly(True)
        current_view.setPlaceholderText("CurrentReplyBox")
        current_view.setMaximumHeight(96)
        layout.addWidget(current_view)

        issues = dedupe_terms(check_reply(reply_text))
        if issues:
            summary = "；".join(
                f"{i['kind_label']}「{i['term']}」——{i['advice']}" for i in issues)
            issues_label = QLabel(f"⚠ 自动质检：{summary}")
            issues_label.setWordWrap(True)
            issues_label.setStyleSheet("color:#B42318;font-size:12px;")
            layout.addWidget(issues_label)

        modified_label = QLabel("修改后的回复")
        modified_label.setStyleSheet("font-size:13px;")
        layout.addWidget(modified_label)
        reply_edit = QPlainTextEdit(reply_text)
        reply_edit.setPlaceholderText("请输入修改后的回复内容")
        layout.addWidget(reply_edit, 1)

        add_to_strategy = QCheckBox(
            "添加到策略知识库，下次遇到类似问题使用此回复")
        layout.addWidget(add_to_strategy)

        buttons_row = QHBoxLayout()
        buttons_row.addStretch(1)
        cancel_button = QPushButton("取消")
        cancel_button.setFixedHeight(36)
        cancel_button.clicked.connect(dialog.reject)
        save_button = QPushButton("保存")
        save_button.setFixedHeight(36)
        save_button.setDefault(True)
        save_button.clicked.connect(dialog.accept)
        buttons_row.addWidget(cancel_button)
        buttons_row.addWidget(save_button)
        layout.addLayout(buttons_row)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_text = reply_edit.toPlainText().strip()
        if not new_text:
            self.status_note.setText("回复不能为空，未保存。")
            return
        if self._store is None:
            self.status_note.setText("数据源不可用，未保存。")
            return
        strategy_note = ""
        if add_to_strategy.isChecked():
            strategy_note = self._add_reply_to_strategy(item, new_text)
        try:
            if self._store.update_reply(key, new_text, mark_done=True):
                saved_note = "修正已保存，记录已结案。"
                if strategy_note:
                    saved_note = strategy_note + "，" + saved_note
                self.status_note.setText(saved_note)
                self.reload()
            else:
                self.status_note.setText("保存未生效，请核对记录后重试。")
        except Exception:  # noqa: BLE001
            self.status_note.setText("保存失败，请稍后重试。")

    def _add_reply_to_strategy(self, item, reply_text):
        """原程序 AddToStrategyBox：人工修正的回复存入策略知识库。

        下次遇到类似问题由回复引擎检索复用（知识文本与客服知识同表）。
        失败不阻断保存主流程，返回结果提示（空串表示失败）。
        """
        shop_id = item.get("shop_id")
        question = str(item.get("source_text") or "").strip()
        title = (question[:40] + "…") if len(question) > 40 else (question or "质检修正回复")
        try:
            from database.knowledge_service import KnowledgeService
            KnowledgeService().add_customer_service(
                shop_id=int(shop_id) if shop_id is not None else None,
                title=title, content=reply_text)
            return "已加入策略知识库"
        except Exception:  # noqa: BLE001
            return ""

    def _mark_done(self, key):
        if self._store is None or not key:
            return
        try:
            if self._store.mark_done(key):
                self.status_note.setText("已标记为已处理。")
                self.reload()
            else:
                self.status_note.setText("标记未生效，请核对记录后重试。")
        except Exception:  # noqa: BLE001
            self.status_note.setText("标记处理失败，请稍后重试。")
