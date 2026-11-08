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

from datetime import datetime

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QMessageBox,
                             QPlainTextEdit, QPushButton, QSplitter,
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
        root.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_learning_tab(), "学习候选")
        self.tabs.addTab(self._build_reviews_tab(), "待对账")
        self.tabs.addTab(self._build_remark_tab(), "备注建议")
        self.tabs.addTab(self._build_aftersale_tab(), "售后动作")
        self.tabs.addTab(self._build_log_tab(), "运行日志")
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
        self.learn_mark_btn = PrimaryPushButton("标记选中为已学习")
        self.learn_mark_btn.clicked.connect(self.mark_selected_learned)
        self.learn_count_label = BodyLabel("候选 0 条")
        bar.addWidget(self.learn_refresh_btn)
        bar.addWidget(self.learn_mark_btn)
        bar.addStretch(1)
        bar.addWidget(self.learn_count_label)
        layout.addLayout(bar)
        split = QSplitter(Qt.Orientation.Vertical)
        self.candidate_list = QListWidget()
        self.candidate_list.currentRowChanged.connect(self._show_candidate)
        self.candidate_detail = QPlainTextEdit()
        self.candidate_detail.setReadOnly(True)
        self.candidate_detail.setPlaceholderText("选中候选查看问题/答案与记录 ID")
        split.addWidget(self.candidate_list)
        split.addWidget(self.candidate_detail)
        split.setSizes([280, 160])
        layout.addWidget(split, 1)
        return page

    def refresh_candidates(self):
        self.candidate_list.clear()
        self.candidate_detail.clear()
        self._candidates = []
        try:
            self._candidates = harvest_pairs(self._session_factory) or []
        except Exception as exc:
            self.candidate_detail.setPlainText(f"收割失败：{exc}")
            self._candidates = []
        for index, item in enumerate(self._candidates):
            label = (f"[{item.get('platform') or '旧数据'}/{item.get('shop_key')}] "
                     f"{(item.get('question') or '')[:24]} → {(item.get('answer') or '')[:24]}")
            QListWidgetItem(label, self.candidate_list).setData(
                Qt.ItemDataRole.UserRole, index)
        self.learn_count_label.setText(f"候选 {len(self._candidates)} 条")

    def _show_candidate(self, row: int):
        if not 0 <= row < len(self._candidates):
            return
        item = self._candidates[row]
        self.candidate_detail.setPlainText(
            f"问题：{item.get('question')}\n答案：{item.get('answer')}\n"
            f"平台/店铺：{item.get('platform')} / {item.get('shop_key')}\n"
            f"买家记录 ID：{item.get('customer_record_id')}\n"
            f"回复记录 ID：{item.get('assistant_record_id')}")

    def mark_selected_learned(self):
        row = self.candidate_list.currentRow()
        if not 0 <= row < len(self._candidates):
            self.candidate_detail.setPlainText("请先选中一条候选。")
            return
        item = self._candidates[row]
        marked = self._mark_learned_confirmed(int(item.get("assistant_record_id") or 0))
        if marked is None:
            return
        if marked > 0:
            self.candidate_detail.setPlainText(
                f"已标记回复记录 {item.get('assistant_record_id')} 为已学习。")
        else:
            self.candidate_detail.setPlainText("标记失败或该记录已被标记。")
        self.refresh_candidates()

    def _mark_learned_confirmed(self, record_id: int):
        """显式确认后才写库；取消返回 None。"""
        box = QMessageBox(self)
        box.setWindowTitle("标记已学习")
        box.setText(f"确认把回复记录 {record_id} 标记为已学习？\n"
                    "（人工确认后才进入学习导入，绝不自动写知识库）")
        box.setStandardButtons(QMessageBox.StandardButton.Yes
                               | QMessageBox.StandardButton.Cancel)
        if box.exec() != QMessageBox.StandardButton.Yes:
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
        self.review_count_label = BodyLabel("不确定发送 0 条 / 守卫 0 条")
        bar.addWidget(self.review_refresh_btn)
        bar.addStretch(1)
        bar.addWidget(self.review_count_label)
        layout.addLayout(bar)
        split = QSplitter(Qt.Orientation.Vertical)
        self.review_list = QListWidget()
        self.review_list.currentRowChanged.connect(self._show_review_timeline)
        self.review_detail = QPlainTextEdit()
        self.review_detail.setReadOnly(True)
        self.review_detail.setPlaceholderText(
            "选中一条查看事件时间线（买家消息 / 回复 / 发送终态）")
        split.addWidget(self.review_list)
        split.addWidget(self.review_detail)
        split.setSizes([240, 200])
        layout.addWidget(split, 1)
        self._review_keys = []
        return page

    def refresh_reviews(self):
        self.review_list.clear()
        self.review_detail.clear()
        self._review_keys = []
        view = {"unverified": [], "store_guards": []}
        try:
            view = pending_send_reviews(self._ledger_path,
                                        settle_ttl_seconds=self._settle_ttl_seconds)
        except Exception as exc:
            self.review_detail.setPlainText(f"待对账读取失败：{exc}")
        self._review_keys = [entry["message_key"] for entry in view["unverified"]]
        for entry in view["unverified"]:
            updated = entry.get("updated_at")
            when = datetime.fromtimestamp(updated).strftime("%m-%d %H:%M") \
                if isinstance(updated, (int, float)) else "?"
            stale = "已满龄可自动结算" if entry.get("stale") else "未满龄"
            QListWidgetItem(f"{entry['message_key'][:12]}… {when} {stale}",
                            self.review_list)
        for guard in view["store_guards"]:
            QListWidgetItem(f"[守卫] 店 {str(guard['store_key'])[:10]}… "
                            f"消息 {str(guard['message_key'])[:12]}…",
                            self.review_list)
        self.review_count_label.setText(
            f"不确定发送 {len(view['unverified'])} 条 / 守卫 {len(view['store_guards'])} 条")

    def _show_review_timeline(self, row: int):
        if not 0 <= row < len(self._review_keys):
            return
        key = self._review_keys[row]
        try:
            timeline = record_timeline(self._session_factory,
                                       ledger_path=self._ledger_path,
                                       message_key=key)
        except Exception as exc:
            self.review_detail.setPlainText(f"时间线读取失败：{exc}")
            return
        if timeline is None:
            self.review_detail.setPlainText(f"{key[:12]}…：无入库记录"
                                            "（可能早于 P-003 桥启用）")
            return
        lines = [f"发送状态：{timeline.get('send_status')}"]
        settlement = timeline.get("settlement")
        if settlement:
            lines.append(f"结算方式：{settlement.get('kind')} "
                         f"(TTL {settlement.get('ttl_seconds')}s)")
        for event in timeline.get("events", []):
            role = {"customer": "买家", "assistant": "AI回复"}.get(
                event.get("role"), event.get("role"))
            lines.append(f"{event.get('recorded_at')} [{role}] "
                         f"{str(event.get('content') or '')[:80]}")
        self.review_detail.setPlainText("\n".join(lines))

    # ---------- 备注建议（B-24） ----------

    def _build_remark_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        layout.addWidget(BodyLabel("粘贴对话（每行 \"买家: 内容\" / \"客服: 内容\"），或从接待库拉取："))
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
        return page

    def pull_recent_conversation(self):
        """从接待库拉取该店最近收发，填进对话框（只读，旧→新排序）。"""
        platform = self.remark_platform_input.text().strip()
        shop_id = self.remark_shop_input.text().strip()
        if not shop_id:
            self.remark_output.setPlainText("请先填店铺ID。")
            return
        try:
            events = shop_events(self._session_factory,
                                 ledger_path=self._ledger_path,
                                 platform=platform, shop_id=shop_id, limit=30)
        except Exception as exc:
            self.remark_output.setPlainText(f"拉取失败：{exc}")
            return
        rows = [(event.get("role"), event.get("content"))
                for event in events
                if event.get("role") in ("customer", "assistant")]
        if not rows:
            self.remark_output.setPlainText(
                f"店铺 {shop_id} 暂无入库对话（P-003 桥启用后才有）。")
            return
        label = {"customer": "买家", "assistant": "客服"}
        text = "\n".join(f"{label.get(role, role)}: {content}"
                         for role, content in reversed(rows))
        self.remark_input.setPlainText(text)
        self.remark_output.setPlainText(f"已拉取 {len(rows)} 条最近消息，可生成建议。")

    def generate_remark_suggestions(self):
        rows = parse_conversation(self.remark_input.toPlainText())
        if not rows:
            self.remark_output.setPlainText(
                "未解析到对话：请按 \"买家: 内容\" 每行一条填写。")
            return
        order = parse_order_line(self.remark_order_input.toPlainText())
        try:
            tips = suggest_order_remarks(messages=rows, order=order or None)
        except Exception as exc:
            self.remark_output.setPlainText(f"建议生成失败：{exc}")
            return
        if not tips:
            self.remark_output.setPlainText("当前对话未命中任何备注场景。")
            return
        self.remark_output.setPlainText(build_remark_context(tips))

    def copy_remark_suggestions(self):
        text = self.remark_output.toPlainText().strip()
        if not text:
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

        layout.addWidget(BodyLabel("① 退款处置（≤4元自动同意，超过自动驳回草稿，异常转人工）："))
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
            yuan = float(raw)
        except ValueError:
            self.refund_output.setPlainText("请输入数字金额（元）。")
            return
        result = decide_refund(int(round(yuan * 100)))
        label = {"auto_approve": "自动同意", "auto_reject": "自动驳回",
                 "human": "转人工"}.get(result["decision"], result["decision"])
        text = f"决定：{label}（{result['reason']}）"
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
            yuan = float(raw)
        except ValueError:
            self.refund_output.setPlainText("请输入数字金额（元）。")
            return
        decision = decide_refund(int(round(yuan * 100)))["decision"]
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
        self._log_host.addWidget(LogUI())
