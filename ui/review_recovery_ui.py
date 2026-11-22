# -*- coding: utf-8 -*-
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QSplitter, QTextEdit, QPlainTextEdit, QVBoxLayout, QInputDialog, QScrollArea, QLayout
from qfluentwidgets import BodyLabel, CaptionLabel, ComboBox, LineEdit, PrimaryPushButton, PushButton, SubtitleLabel, SpinBox
from core.review_recovery import list_review_tasks, update_review_task, create_review_task


class _OrderStatusWorker(QThread):
    completed = pyqtSignal(str, object, str)

    def __init__(self, task_id, shop_id, customer_uid, order_id, parent=None):
        super().__init__(parent)
        self.task_id, self.shop_id = task_id, shop_id
        self.customer_uid, self.order_id = customer_uid, order_id

    def run(self):
        try:
            from database.db_manager import db_manager
            from core.order_status_sync import fetch_order_status, resolve_unique_account
            accounts = db_manager.get_accounts_by_shop("pinduoduo", self.shop_id)
            user_id = resolve_unique_account(accounts)
            snapshot = fetch_order_status(
                shop_id=self.shop_id, account_user_id=user_id,
                customer_uid=self.customer_uid, order_id=self.order_id,
            )
            self.completed.emit(self.task_id, snapshot, "")
        except Exception as exc:
            self.completed.emit(self.task_id, None, str(exc))


class ReviewRecoveryUI(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("评价恢复任务")
        self.setStyleSheet("""
        QFrame#评价恢复任务 { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #F3F7FC,stop:0.55 #F3F7FC,stop:1 #EEF2FF); }
        QFrame#task-panel { background:rgba(255,255,255,0.92); border:1px solid #D7E3F0; border-radius:15px; }
        QListWidget { border:0; background:transparent; }
        QListWidget::item { padding:10px; border-radius:8px; }
        QListWidget::item:selected { background:#E8F1FB; color:#174D91; border-left:3px solid #4265F5; }
        QTextEdit,QLineEdit { border:1px solid #D7E3F0; border-radius:9px; padding:8px; background:rgba(255,255,255,0.94); }
        """)
        root = QVBoxLayout(self); root.setContentsMargins(24,20,24,20); root.setSpacing(14)
        root.addWidget(SubtitleLabel("评价恢复任务")); root.addWidget(CaptionLabel("识别风险 · 人工审核 · 记录结果，不自动联系客户"))
        toolbar = QHBoxLayout(); self.filter = ComboBox(); self.filter.addItems(["全部", "待人工审核", "处理中", "已完成", "失败"]); self.filter.currentTextChanged.connect(self.reload)
        toolbar.addWidget(self.filter); toolbar.addStretch(1); create=PrimaryPushButton("人工创建任务"); create.clicked.connect(self.create_manual); toolbar.addWidget(create); refresh=PushButton("刷新任务"); refresh.clicked.connect(self.reload); toolbar.addWidget(refresh); root.addLayout(toolbar)
        self.refresh_notice = CaptionLabel("")
        self.refresh_notice.setWordWrap(True)
        root.addWidget(self.refresh_notice)
        split = QSplitter(Qt.Orientation.Horizontal); left=QFrame(); left.setObjectName("task-panel"); ll=QVBoxLayout(left); ll.addWidget(BodyLabel("任务列表")); self.list=QListWidget(); self.list.currentRowChanged.connect(self.show_detail); ll.addWidget(self.list,1)
        right=QFrame(); right.setObjectName("task-panel"); rl=QVBoxLayout(right); rl.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize); rl.addWidget(BodyLabel("任务详情"))
        controls=QHBoxLayout(); controls.addWidget(CaptionLabel("状态")); self.status_edit=ComboBox(); self.status_edit.addItems(["待人工审核", "处理中", "已完成", "失败"]); controls.addWidget(self.status_edit)
        controls.addWidget(CaptionLabel("客户价值")); self.value_edit=ComboBox(); self.value_edit.addItems(["unknown", "低", "中", "高"]); controls.addWidget(self.value_edit); controls.addStretch(1); rl.addLayout(controls)
        order_row=QHBoxLayout(); order_row.addWidget(CaptionLabel("订单号")); self.order_edit=LineEdit(); self.order_edit.setPlaceholderText("核对后填写，可留空"); order_row.addWidget(self.order_edit,1); rl.addLayout(order_row)
        amount_row=QHBoxLayout(); amount_row.addWidget(CaptionLabel("订单金额")); self.amount_edit=SpinBox(); self.amount_edit.setRange(0,100000000); self.amount_edit.setSuffix(" 分"); amount_row.addWidget(self.amount_edit); self.calc_compensation=PushButton("计算补偿建议"); self.calc_compensation.clicked.connect(self.calculate_compensation); amount_row.addWidget(self.calc_compensation); rl.addLayout(amount_row)
        self.compensation_inputs_note = CaptionLabel(""); self.compensation_inputs_note.setWordWrap(True); rl.addWidget(self.compensation_inputs_note)
        self.compensation_status=CaptionLabel("补偿建议：未计算"); rl.addWidget(self.compensation_status)
        self.order_status=CaptionLabel("订单状态：未同步"); rl.addWidget(self.order_status)
        self.sync_order=PushButton("同步订单状态"); self.sync_order.clicked.connect(self.sync_order_status); self.sync_order.setEnabled(False); rl.addWidget(self.sync_order)
        self.detail=QTextEdit(); self.detail.setReadOnly(True); rl.addWidget(self.detail,1)
        rl.addWidget(CaptionLabel("处理结果备注"))
        self.result_note_edit = QPlainTextEdit()
        self.result_note_edit.setAccessibleName("处理结果备注")
        self.result_note_edit.setPlaceholderText("填写处理结果或人工审核备注")
        self.result_note_edit.setMaximumHeight(90)
        rl.addWidget(self.result_note_edit)
        self.save_scope_note = CaptionLabel("保存状态、客户价值、订单号和处理结果备注；订单金额不会由此按钮保存。")
        self.save_scope_note.setWordWrap(True); rl.addWidget(self.save_scope_note)
        self.save=PrimaryPushButton("保存审核结果"); self.save.clicked.connect(self.save_detail); rl.addWidget(self.save)
        self.detail_scroll = QScrollArea(); self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_scroll.setWidget(right)
        split.addWidget(left); split.addWidget(self.detail_scroll); split.setSizes([360,640]); root.addWidget(split,1); self.tasks=[]; self._order_worker=None; self._order_snapshots={}; self._editor_baseline=None; self._displayed_task_id=None; self._drafts={}; self.reload()
        self.order_edit.textChanged.connect(self._update_order_snapshot_notice)
        self.order_edit.textChanged.connect(self._update_compensation_availability)
        self.value_edit.currentTextChanged.connect(self._update_compensation_availability)
        self._update_compensation_availability()
        self._task_timer = QTimer(self); self._task_timer.setInterval(10000); self._task_timer.timeout.connect(self._reload_if_idle); self._task_timer.start()

    def _reload_if_idle(self):
        state = self._editor_state()
        if self._editor_baseline is not None and any(state[i] != self._editor_baseline[i] for i in (0, 1, 2, 4)):
            self.refresh_notice.setText("有未保存的修改，自动刷新暂缓；切换后可返回当前任务继续编辑。")
            return
        if (self.detail.hasFocus() or self.result_note_edit.hasFocus() or self.amount_edit.hasFocus()
                or (self._order_worker and self._order_worker.isRunning())):
            return
        row = self.list.currentRow()
        selected = self.tasks[row].task_id if 0 <= row < len(self.tasks) else None
        list_scroll = self.list.verticalScrollBar().value()
        detail_scroll = self.detail.verticalScrollBar().value()
        self.reload()
        row = self.list.currentRow()
        if selected is not None and 0 <= row < len(self.tasks) and self.tasks[row].task_id == selected:
            self.list.verticalScrollBar().setValue(list_scroll)
            self.detail.verticalScrollBar().setValue(detail_scroll)

    def _editor_state(self):
        return (self.status_edit.currentText(), self.value_edit.currentText(),
                self.order_edit.text(), self.amount_edit.value(),
                self.result_note_edit.toPlainText(), self.compensation_status.text())

    def _stash_draft(self):
        if self._displayed_task_id is None or self._editor_baseline is None:
            return
        state = self._editor_state()
        if state == self._editor_baseline:
            self._drafts.pop(self._displayed_task_id, None)
        else:
            self._drafts[self._displayed_task_id] = (self._editor_baseline, state, self.result_note_edit.verticalScrollBar().value())

    def _restore_draft(self, task_id):
        draft = self._drafts.get(task_id)
        if draft is None:
            return
        original, state, scroll = draft
        # Restore only fields edited by the user, retaining newer values for
        # untouched fields loaded from the service in show_detail().
        current = self._editor_state()
        status, value, order, amount, text, compensation = tuple(
            edited if edited != before else latest
            for before, edited, latest in zip(original, state, current)
        )
        if (original[1], original[2]) != (current[1], current[2]):
            compensation = "补偿建议：订单或客户价值已变化，请重新计算"
        self.status_edit.setCurrentText(status)
        self.value_edit.setCurrentText(value)
        self.order_edit.setText(order)
        self.amount_edit.setValue(amount)
        self.result_note_edit.setPlainText(text)
        self.compensation_status.setText(compensation)
        self.result_note_edit.verticalScrollBar().setValue(scroll)
        has_edits = any(state[i] != original[i] for i in (0, 1, 2, 4))
        self.refresh_notice.setText("已恢复该任务未保存的修改；保存后才会写入。" if has_edits else "已保留该任务的计算输入和建议。")

    def reload(self):
        self._stash_draft()
        status_map={"全部":"all","待人工审核":"pending_review","处理中":"in_progress","已完成":"completed","失败":"failed"}
        selected=self.tasks[self.list.currentRow()].task_id if hasattr(self,"tasks") and 0<=self.list.currentRow()<len(self.tasks) else None
        self.tasks=list_review_tasks(status_map.get(self.filter.currentText(),"all")); self.list.clear()
        for task in self.tasks:
            order_label = getattr(task, "order_id", "") or "未关联订单"
            self.list.addItem(QListWidgetItem(f"{task.shop_id} · 客户 {task.customer_uid}\n{task.problem_type} / {task.risk_level} / {task.status}\n订单：{order_label}"))
        if self.tasks: self.list.setCurrentRow(next((i for i, task in enumerate(self.tasks) if task.task_id==selected),0))
        else:
            self.list.addItem(QListWidgetItem("当前筛选条件下没有评价恢复任务\n可点击右上角“人工创建任务”开始记录"))
            self.detail.setPlainText("当前筛选条件下没有评价恢复任务。\n\n可点击“人工创建任务”，填写店铺、客户和问题，再审核并记录处理结果。")
            self.result_note_edit.clear()
            self.result_note_edit.setEnabled(False)
            self.order_status.setText("订单状态：未同步")
            self.sync_order.setEnabled(False)
            self._editor_baseline = None
            self._displayed_task_id = None
            self.refresh_notice.setText("有未保存的任务修改；返回对应任务可继续编辑。" if self._drafts else "")
            self._update_compensation_availability()

    def create_manual(self):
        shop, ok = QInputDialog.getText(self, "创建评价恢复任务", "店铺 ID：")
        if not ok or not shop.strip(): return
        customer, ok = QInputDialog.getText(self, "创建评价恢复任务", "客户 ID：")
        if not ok or not customer.strip(): return
        text, ok = QInputDialog.getMultiLineText(self, "创建评价恢复任务", "客户问题：")
        if not ok or not text.strip(): return
        order, ok = QInputDialog.getText(self, "创建评价恢复任务", "订单号（可留空，未确认不要填写）：")
        if not ok: return
        task = create_review_task(shop_id=shop.strip(), customer_uid=customer.strip(), source="manual", text=text.strip(), order_id=order.strip())
        if task:
            self.reload()

    def show_detail(self,row):
        if row<0 or row>=len(self.tasks): return
        task=self.tasks[row]
        if self._displayed_task_id != task.task_id:
            self._stash_draft()
        self._displayed_task_id = task.task_id
        self.result_note_edit.setEnabled(True)
        self.refresh_notice.setText("其他任务有未保存输入或计算结果。" if self._drafts else "")
        self.amount_edit.setValue(0)
        self.compensation_status.setText("补偿建议：未计算")
        self.order_edit.setText(str(getattr(task, "order_id", "") or ""))
        snapshot=self._order_snapshots.get(task.task_id)
        self.order_status.setText(
            f"订单状态：{snapshot.business_status}；售后：{snapshot.aftersale_status or '未提供'}；物流：{snapshot.latest_trace or snapshot.shipping_status or '未提供'}"
            if snapshot else (f"订单状态：{getattr(task, 'order_business_status', '')}；售后：{getattr(task, 'order_aftersale_status', '') or '未提供'}；物流：{getattr(task, 'order_latest_trace', '') or getattr(task, 'order_shipping_status', '') or '未提供'}" if getattr(task, 'order_business_status', '') else "订单状态：未同步（只读查询）")
        )
        self.sync_order.setEnabled(bool(getattr(task,"order_id",None)) and not (self._order_worker and self._order_worker.isRunning()))
        status_map={"pending_review":"待人工审核", "in_progress":"处理中", "completed":"已完成", "failed":"失败"}
        self.status_edit.setCurrentText(status_map.get(task.status, "待人工审核"))
        self.value_edit.setCurrentText(task.customer_value if task.customer_value in {"unknown", "低", "中", "高"} else "unknown")
        self.detail.setPlainText(f"任务ID：{task.task_id}\n店铺：{task.shop_id}\n客户：{task.customer_uid}\n订单号：{getattr(task, 'order_id', '') or '未关联'}\n问题类型：{task.problem_type}\n风险等级：{task.risk_level}\n客户价值：{task.customer_value}\n状态：{task.status}\n\n原始内容：\n{task.source_text}\n\n建议话术：\n{task.suggested_reply}")
        self.result_note_edit.setPlainText(task.result_note or "")
        self._editor_baseline = self._editor_state()
        self._restore_draft(task.task_id)
        self._update_compensation_availability()
        if snapshot:
            self._show_order_snapshot(snapshot)

    def _show_order_snapshot(self, snapshot):
        queried_order = str(snapshot.order_id or "")
        mismatch = "（与当前填写的订单号不同）" if self.order_edit.text().strip() != queried_order else ""
        self.order_status.setText(f"查询订单：{queried_order}{mismatch}；订单状态：{snapshot.business_status}；售后：{snapshot.aftersale_status or '未提供'}；物流：{snapshot.latest_trace or snapshot.shipping_status or '未提供'}")

    def _update_order_snapshot_notice(self):
        snapshot = self._order_snapshots.get(self._displayed_task_id)
        if snapshot:
            self._show_order_snapshot(snapshot)

    def _update_compensation_availability(self):
        row = self.list.currentRow()
        if not 0 <= row < len(self.tasks):
            self.calc_compensation.setEnabled(False)
            self.compensation_inputs_note.clear()
            return False
        task = self.tasks[row]
        saved_value = task.customer_value if task.customer_value in {"unknown", "低", "中", "高"} else "unknown"
        matching = (self.value_edit.currentText() == saved_value and
                    self.order_edit.text().strip() == str(getattr(task, "order_id", "") or "").strip())
        self.calc_compensation.setEnabled(matching)
        self.compensation_inputs_note.setText("订单号或客户价值已修改；请先保存并重新计算，已有建议不适用于当前输入。" if not matching else "")
        return matching

    def calculate_compensation(self):
        if not self._update_compensation_availability(): return
        row=self.list.currentRow()
        if row<0 or row>=len(self.tasks): return
        task=self.tasks[row]
        from core.compensation_policy import calculate_compensation
        from core.merchant_policy import load_compensation_policy
        result=calculate_compensation(order_amount_cents=self.amount_edit.value(), customer_value=task.customer_value, risk_level=task.risk_level, policy=load_compensation_policy(task.shop_id))
        from core.compensation_policy import record_compensation_audit
        record_compensation_audit(shop_id=task.shop_id, order_id=getattr(task, "order_id", ""), customer_value=task.customer_value, risk_level=task.risk_level, order_amount_cents=self.amount_edit.value(), recommendation=result)
        if result.allowed:
            self.compensation_status.setText(f"补偿建议：{result.amount_cents} 分；{('需要人工审批' if result.requires_approval else '无需审批')}。{result.reason}")
        else:
            self.compensation_status.setText(f"补偿建议：禁止；{result.reason}")

    def sync_order_status(self):
        row=self.list.currentRow()
        if row<0 or row>=len(self.tasks) or (self._order_worker and self._order_worker.isRunning()): return
        task=self.tasks[row]
        order_id=str(getattr(task,"order_id","") or "").strip()
        if not order_id:
            self.order_status.setText("订单状态：请先确认并关联订单号")
            return
        self.sync_order.setEnabled(False)
        self.order_status.setText("订单状态：正在只读查询…")
        self._order_worker=_OrderStatusWorker(task.task_id,task.shop_id,task.customer_uid,order_id,self)
        self._order_worker.completed.connect(self._on_order_status)
        self._order_worker.finished.connect(self._order_worker.deleteLater)
        self._order_worker.finished.connect(self._clear_order_worker)
        self._order_worker.start()

    def _clear_order_worker(self):
        self._order_worker=None
        row=self.list.currentRow()
        self.sync_order.setEnabled(0<=row<len(self.tasks) and bool(getattr(self.tasks[row],"order_id",None)))

    def _on_order_status(self,task_id,snapshot,error):
        if snapshot:
            self._order_snapshots[task_id]=snapshot
            from core.review_recovery import update_review_task
            update_review_task(task_id, order_business_status=snapshot.business_status,
                               order_shipping_status=snapshot.shipping_status,
                               order_aftersale_status=snapshot.aftersale_status,
                               order_latest_trace=snapshot.latest_trace)
        row=self.list.currentRow()
        if row<0 or row>=len(self.tasks) or self.tasks[row].task_id!=task_id: return
        if error: self.order_status.setText(f"订单状态：查询失败；{error}")
        elif not snapshot: self.order_status.setText("订单状态：未找到匹配订单，请核对订单号与客户")
        else: self._show_order_snapshot(snapshot)
        self.sync_order.setEnabled(False)

    def save_detail(self):
        row=self.list.currentRow()
        if row<0 or row>=len(self.tasks): return
        task=self.tasks[row]
        state = self._editor_state()
        baseline = self._editor_baseline
        if baseline is None:
            return
        changed = [state[i] != baseline[i] for i in range(len(state))]
        if not any(changed[i] for i in (0, 1, 2, 4)):
            self.refresh_notice.setText("没有可保存的字段修改；订单金额和补偿建议不会由此按钮保存。")
            return
        note=state[4].strip() if changed[4] else None
        status_map={"待人工审核":"pending_review", "处理中":"in_progress", "已完成":"completed", "失败":"failed"}
        if not update_review_task(task.task_id, status=status_map.get(state[0], "in_progress") if changed[0] else None, customer_value=state[1] if changed[1] else None, order_id=state[2] if changed[2] else None, result_note=note):
            self.refresh_notice.setText("保存未成功，修改仍保留在当前页面。")
            return
        self._drafts.pop(task.task_id, None)
        self._editor_baseline = self._editor_state()
        self.reload()
