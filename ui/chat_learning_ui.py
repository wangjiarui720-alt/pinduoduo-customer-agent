# -*- coding: utf-8 -*-
"""聊天记录自动收集与学习页面。"""
import json
from collections import Counter
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

from PyQt6.QtCore import Qt, QSignalBlocker, QTimer
from PyQt6.QtWidgets import QFrame, QLayout, QVBoxLayout, QHBoxLayout, QWidget, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox, QLabel
from PyQt6.QtGui import QFont
from qfluentwidgets import SubtitleLabel, CaptionLabel, PrimaryPushButton, PushButton, ComboBox, InfoBar, InfoBarPosition, SwitchButton
from utils.logger_loguru import get_logger
from database.chat_record_service import ChatRecordService
from core.di_container import container
from database.knowledge_service import KnowledgeService
from database.db_manager import db_manager
from database.models import Shop
from sqlalchemy import select
from ui.theme import TOKENS

# 首次使用默认开启。已有文件中的开关必须能明确读出。
_AUTO_PREF_PATH = Path(__file__).resolve().parents[1] / "runtime" / "chat_learning_prefs.json"


def _read_saved_auto_pref() -> bool:
    data = json.loads(_AUTO_PREF_PATH.read_text(encoding="utf-8"))
    value = data.get("auto_enabled") if isinstance(data, dict) else None
    if not isinstance(value, bool):
        raise ValueError("Invalid automatic learning preference")
    return value


def _mark_records(service, record_ids):
    ids = list(dict.fromkeys(record_ids))
    if not ids:
        return True
    count = service.mark_learned(ids)
    return type(count) is int and count == len(ids)

class ChatLearningUI(QFrame):
    """聊天学习页面。"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setObjectName("聊天学习")
        self.logger = get_logger("ChatLearningUI")
        self.service = ChatRecordService()
        self.knowledge_service = (container.get(KnowledgeService)
                                  if container.is_registered(KnowledgeService) else KnowledgeService())
        self.current_shop_key = None
        self._displayed_shop_key = None
        self._shop_load_error = False
        self._shop_scope_before_error = (False, None)
        saved_preference = self._load_auto_pref()
        self._auto_learn_enabled = saved_preference is True
        self._pending_auto_pref: bool | None = None
        self.setup_ui()
        self.load_shops()

        # 自动学习定时器（每 5 分钟自动学习所有店铺）
        self.auto_learn_timer = QTimer(self)
        self.auto_learn_timer.setInterval(5 * 60 * 1000)  # 5 分钟
        self.auto_learn_timer.timeout.connect(self.auto_learn_all_shops)
        self._set_auto_learning_running(self._auto_learn_enabled)
        if self._auto_learn_enabled:
            # 首轮延迟 20s 触发（等数据库与界面就绪），之后按 5 分钟周期。
            QTimer.singleShot(20 * 1000, self._first_auto_learn)
            self.logger.info("自动学习已加载（每 5 分钟执行一次）")
        elif saved_preference is None:
            self._pending_auto_pref = False
            self._show_auto_pref_feedback("读取自动学习设置失败。本次启动已暂停自动学习。", "保存关闭")

    def _load_auto_pref(self) -> bool | None:
        try:
            return _read_saved_auto_pref()
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            return None

    def _save_auto_pref(self, enabled: bool) -> bool:
        temporary = None
        try:
            _AUTO_PREF_PATH.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=_AUTO_PREF_PATH.parent,
                                    prefix=f".{_AUTO_PREF_PATH.name}.", suffix=".tmp", delete=False) as staged:
                temporary = Path(staged.name)
                json.dump({"auto_enabled": enabled}, staged)
            temporary.replace(_AUTO_PREF_PATH)
            return _read_saved_auto_pref() is enabled
        except (OSError, ValueError) as exc:
            self.logger.warning(f"自动学习设置待核验（{type(exc).__name__}）")
            return False
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def setup_ui(self):
        main = QVBoxLayout(self)
        main.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        main.setContentsMargins(20, 16, 20, 16)
        main.setSpacing(9)

        title = SubtitleLabel("聊天学习")
        title.setFont(QFont("Microsoft YaHei UI", 18, QFont.Weight.Bold))
        main.addWidget(title)

        desc = CaptionLabel("查看聊天记录，将可学习的问答纳入知识库。")
        desc.setWordWrap(True)
        main.addWidget(desc)
        self.load_status = CaptionLabel("")
        self.load_status.setWordWrap(True)
        self.load_status.hide()
        main.addWidget(self.load_status)

        self.toolbar = QHBoxLayout()
        self.toolbar.addWidget(QLabel("店铺"))
        self.shop_combo = ComboBox()
        self.shop_combo.setAccessibleName("当前聊天学习店铺")
        self.shop_combo.setMinimumWidth(220)
        self.shop_combo.currentIndexChanged.connect(self.on_shop_changed)
        self.toolbar.addWidget(self.shop_combo)

        self.refresh_btn = PushButton("刷新")
        self.learn_btn = PrimaryPushButton("从记录学习")
        self.learn_btn.setToolTip("从当前店铺查找连续问答，并将符合条件的问答写入本店知识库。")
        self.learn_btn.setAccessibleDescription(self.learn_btn.toolTip())
        self.clear_btn = PushButton("清空当前店铺记录")
        self.clear_btn.setToolTip("确认店铺名称和编号后，删除本软件保存的该店聊天记录。")
        self.clear_btn.setAccessibleDescription(self.clear_btn.toolTip())
        self.toolbar.addWidget(self.refresh_btn)
        self.toolbar.addStretch()
        main.addLayout(self.toolbar)

        self.actions = QHBoxLayout()
        self.actions.setSpacing(3)
        self.actions.addWidget(self.learn_btn)
        self.actions.addWidget(QLabel("自动学习"))
        self.auto_learn_switch = SwitchButton()
        self.auto_learn_switch.setAccessibleName("自动学习")
        self.auto_learn_switch.setOnText("开启")
        self.auto_learn_switch.setOffText("关闭")
        self.auto_learn_switch.setToolTip("开启后每 5 分钟处理所有店铺的可学习记录。")
        self.auto_learn_switch.setAccessibleDescription(self.auto_learn_switch.toolTip())
        self.auto_learn_switch.setChecked(False)
        self.auto_learn_switch.checkedChanged.connect(self.on_auto_learn_toggled)
        self.actions.addWidget(self.auto_learn_switch)
        self.actions.addStretch()

        self.actions.addWidget(self.clear_btn)
        main.addLayout(self.actions)
        self.clear_overflow = QWidget()
        self.clear_overflow_layout = QHBoxLayout(self.clear_overflow)
        self.clear_overflow_layout.setContentsMargins(0, 0, 0, 0)
        self.clear_overflow_layout.addStretch()
        main.addWidget(self.clear_overflow)
        self._compact_toolbar = None
        self._reflow_toolbar()

        self.auto_pref_feedback = QFrame(self)
        self.auto_pref_feedback.setObjectName("autoLearningFeedback")
        self.auto_pref_feedback.setStyleSheet(
            f"QFrame#autoLearningFeedback {{ background: {TOKENS.mist}; border-radius: 8px; }}")
        feedback_layout = QHBoxLayout(self.auto_pref_feedback)
        feedback_layout.setContentsMargins(10, 6, 10, 6)
        self.auto_pref_status = CaptionLabel("")
        self.auto_pref_status.setWordWrap(True)
        feedback_layout.addWidget(self.auto_pref_status, 1)
        self.auto_pref_retry_btn = PushButton("重试保存")
        self.auto_pref_retry_btn.clicked.connect(self._retry_auto_pref)
        feedback_layout.addWidget(self.auto_pref_retry_btn)
        self.auto_pref_feedback.hide()
        main.addWidget(self.auto_pref_feedback)

        self.table = QTableWidget(0, 6)
        self.table.setAccessibleName("聊天学习记录")
        self.table.setHorizontalHeaderLabels(["时间", "店铺", "买家ID", "角色", "内容", "处理标记"])
        self.table.horizontalHeaderItem(5).setToolTip("标记表示这条记录已处理。是否入库请在案例库中核对。")
        self.table.verticalHeader().hide()
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStyleSheet(
            f"QHeaderView::section {{ background: {TOKENS.mist}; color: {TOKENS.text};"
            f" border: none; border-bottom: 1px solid {TOKENS.border}; padding: 6px; }}")
        self._compact_records = None
        main.addWidget(self.table, 1)
        self._reflow_record_columns()

        self.refresh_btn.clicked.connect(self._refresh_records_or_shops)
        self.learn_btn.clicked.connect(self.learn_from_records)
        self.clear_btn.clicked.connect(self.clear_records)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_compact_toolbar"):
            self._reflow_toolbar()
        if hasattr(self, "_compact_records"):
            self._reflow_record_columns()

    def _reflow_toolbar(self):
        compact = self.width() < 400
        if compact == self._compact_toolbar:
            return
        self._compact_toolbar = compact
        self.shop_combo.setMinimumWidth(120 if compact else 220)
        if compact:
            self.toolbar.removeWidget(self.refresh_btn)
            self.clear_overflow_layout.insertWidget(0, self.refresh_btn)
            self.actions.removeWidget(self.clear_btn)
            self.clear_overflow_layout.addWidget(self.clear_btn)
        else:
            self.clear_overflow_layout.removeWidget(self.refresh_btn)
            self.toolbar.insertWidget(2, self.refresh_btn)
            self.clear_overflow_layout.removeWidget(self.clear_btn)
            self.actions.addWidget(self.clear_btn)
        self.clear_overflow.setVisible(compact)

    def _reflow_record_columns(self):
        compact = self.width() < 600
        header = self.table.horizontalHeader()
        cross_shop = compact and self.current_shop_key is None
        layout_key = (compact, cross_shop)
        if layout_key != self._compact_records:
            self._compact_records = layout_key
            description = ""
            if compact:
                description = ("横向滚动可查看处理标记、时间和买家 ID。" if cross_shop
                               else "横向滚动可查看时间、店铺和买家 ID。")
            self.table.setAccessibleDescription(description)
            if cross_shop:
                order = (1, 4, 3, 5, 0, 2)
            else:
                order = (3, 4, 5, 0, 1, 2) if compact else range(header.count())
            for visual_index, logical_index in enumerate(order):
                header.moveSection(header.visualIndex(logical_index), visual_index)
            header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed if compact else QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed if compact
                                        else QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed if cross_shop
                                        else QHeaderView.ResizeMode.ResizeToContents)
            self.table.horizontalScrollBar().setValue(0)
        if cross_shop:
            header.resizeSection(1, 108)
            margins = self.layout().contentsMargins()
            header.resizeSection(4, max(120, self.width() - margins.left() - margins.right() - 126))
        elif compact:
            margins = self.layout().contentsMargins()
            context_width = header.sectionSize(3) + header.sectionSize(5)
            available = self.width() - margins.left() - margins.right() - context_width
            time_width = self.table.fontMetrics().horizontalAdvance("0000-00-00 00:00:00") + 16
            header.resizeSection(0, time_width)
            if available >= time_width + 138:
                available -= time_width
            header.resizeSection(4, max(120, available - 18))

    def _set_auto_learning_running(self, enabled):
        self._auto_learn_enabled = enabled
        with QSignalBlocker(self.auto_learn_switch):
            self.auto_learn_switch.setChecked(enabled)
        if enabled:
            if not self.auto_learn_timer.isActive():
                self.auto_learn_timer.start()
        else:
            self.auto_learn_timer.stop()

    def _show_auto_pref_feedback(self, status, action="重试保存"):
        self.auto_pref_status.setText(status)
        self.auto_pref_retry_btn.setText(action)
        self.auto_pref_feedback.show()

    def on_auto_learn_toggled(self, checked):
        enabled = checked is True
        if not enabled:
            self._set_auto_learning_running(False)
        saved = self._save_auto_pref(enabled) is True
        if enabled:
            self._set_auto_learning_running(saved)
        if saved:
            self._pending_auto_pref = None
            self.auto_pref_feedback.hide()
            self.logger.info("自动学习已开启（每 5 分钟执行一次）" if enabled else "自动学习已关闭")
        else:
            self._pending_auto_pref = enabled
            status = ("自动学习保持暂停。开启设置待核验。" if enabled else
                      "本次自动学习已暂停。关闭设置待核验。")
            self._show_auto_pref_feedback(status)

    def _retry_auto_pref(self):
        if self._pending_auto_pref is not None:
            self.on_auto_learn_toggled(self._pending_auto_pref)

    def _first_auto_learn(self):
        """启动后的首轮学习：仅在开关仍开启时执行，避免定时器空转。"""
        if self._auto_learn_enabled:
            self.auto_learn_all_shops()

    def auto_learn_all_shops(self):
        """自动学习所有店铺的问答对（后台静默执行）。"""
        if not self._auto_learn_enabled:
            return
        try:
            shops = self.service.get_shop_keys()
            if not shops:
                return

            total_learned = 0
            for shop_key, shop_name in shops:
                if shop_key == "shop":
                    continue
                pairs, processed = self.service.consume_learnable_pairs(shop_key, limit=200)
                if not pairs and not processed:
                    continue

                shop = self._find_shop_by_platform_id(shop_key)
                if not shop:
                    continue

                rows = []
                for pair in pairs:
                    rows.append({
                        "title": pair["question"][:120],
                        "content": pair["answer"],
                        "tags": "自动学习",
                    })
                    if len(rows) >= 50:
                        break

                success, skipped = self.knowledge_service.batch_import_customer_service(shop.id, rows)
                self._mark_fully_imported_pairs(pairs, len(rows), success, skipped)
                # 已确认不成对的记录（回执/卡片/表情等）必须标记，否则扫描
                # 窗口永远停在最老的坏记录上，后面的问答永远学不到。
                if processed:
                    self.service.mark_learned(processed)
                total_learned += success

            if total_learned > 0:
                self.logger.info(f"自动学习完成，共学习 {total_learned} 条")
                self.load_records()
        except Exception as e:
            self.logger.error(f"自动学习失败: {e}")

    def load_shops(self):
        selection = (self._shop_scope_before_error if self._shop_load_error else
                     (self.shop_combo.currentIndex() >= 0, self.shop_combo.currentData()))
        had_selection, preferred_key = selection
        try:
            shops = list(self.service.get_shop_keys())
            previous_blocked = self.shop_combo.blockSignals(True)
            try:
                self.shop_combo.clear()
                self.shop_combo.addItem("全部店铺", None)
                label_counts = Counter(name or key for key, name in shops)
                for key, name in shops:
                    label = name or key
                    if label_counts[label] > 1:
                        label = f"{label} · {key}"
                    self.shop_combo.addItem(label, userData=key)
                if not had_selection and shops:
                    preferred_key = shops[0][0]
                index = (self.shop_combo.findData(preferred_key)
                         if preferred_key and self._has_unique_shop_key(preferred_key) else 0)
                self.shop_combo.setCurrentIndex(max(0, index))
                self.current_shop_key = self.shop_combo.currentData()
            finally:
                self.shop_combo.blockSignals(previous_blocked)
            self._shop_load_error = False
            self.shop_combo.setEnabled(True)
            self.shop_combo.setToolTip(self.shop_combo.currentText())
            self.load_records()
            return True
        except Exception as e:
            self.logger.error(f"加载店铺失败: {e}")
            self._shop_load_error = True
            self._shop_scope_before_error = selection
            self.current_shop_key = None
            previous_blocked = self.shop_combo.blockSignals(True)
            try:
                self.shop_combo.clear()
            finally:
                self.shop_combo.blockSignals(previous_blocked)
            self.shop_combo.setEnabled(False)
            self._set_record_actions("店铺列表读取失败，请点击刷新重试。")
            self.table.setRowCount(0)
            self.load_status.setText("店铺列表读取失败，已停止单店操作；请点击刷新重试。")
            self.load_status.show()
            return False

    def _refresh_records_or_shops(self):
        self.load_shops()

    def on_shop_changed(self):
        if self._shop_load_error:
            return
        self.current_shop_key = self.shop_combo.currentData()
        self.shop_combo.setToolTip(self.shop_combo.currentText())
        self.load_records()

    def _set_record_actions(self, unavailable_reason=""):
        actions = (
            (self.learn_btn, "从当前店铺查找连续问答，并将符合条件的问答写入本店知识库。"),
            (self.clear_btn, "确认店铺名称和编号后，删除本软件保存的该店聊天记录。"),
        )
        for button, description in actions:
            button.setEnabled(not unavailable_reason)
            description = unavailable_reason or description
            button.setToolTip(description)
            button.setAccessibleDescription(description)

    def load_records(self):
        if self._shop_load_error:
            return
        try:
            same_scope = self._displayed_shop_key == self.current_shop_key
            previous_row = self.table.currentRow()
            selected_item = self.table.item(previous_row, 0) if same_scope and previous_row >= 0 else None
            selected_id = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item is not None else None
            scrollbar = self.table.verticalScrollBar()
            scroll_value = scrollbar.value() if same_scope else 0
            restored_row = None
            records = self.service.list_records(limit=1000, shop_key=self.current_shop_key, strict=True)
            self.table.setRowCount(0)
            can_modify = bool(self.current_shop_key and self._has_unique_shop_key(self.current_shop_key))
            notices = []
            if not records:
                notices.append("当前范围暂无聊天记录。")
            unavailable_reason = ""
            if not self.current_shop_key:
                unavailable_reason = "请选择一家有唯一标识的店铺，再从记录学习或清空该店记录。"
            elif not can_modify:
                unavailable_reason = "当前店铺编号重复。请刷新列表，选择具有唯一标识的店铺后重试。"
            if unavailable_reason:
                notices.append(unavailable_reason)
            self.load_status.setText(" ".join(notices))
            self.load_status.setVisible(bool(notices))
            self._set_record_actions(unavailable_reason)
            for record in records:
                row = self.table.rowCount()
                self.table.insertRow(row)
                timestamp = QTableWidgetItem(record.created_at.strftime("%Y-%m-%d %H:%M:%S"))
                timestamp.setData(Qt.ItemDataRole.UserRole, record.id)
                self.table.setItem(row, 0, timestamp)
                if selected_id is not None and record.id == selected_id:
                    restored_row = row
                self.table.setItem(row, 1, QTableWidgetItem(record.shop_name or record.shop_key))
                self.table.setItem(row, 2, QTableWidgetItem(record.customer_uid or ""))
                role_text = {"customer": "买家", "assistant": "客服", "human": "人工"}.get(
                    record.role, "待核验")
                self.table.setItem(row, 3, QTableWidgetItem(role_text))
                content = QTableWidgetItem(record.content)
                tooltip = escape(content.text()).replace("\n", "<br>")
                content.setToolTip(f"<qt>{tooltip}</qt>")
                self.table.setItem(row, 4, content)
                if record.is_learned is True:
                    mark = "已标记"
                elif record.is_learned is False:
                    mark = "未标记"
                else:
                    mark = "待核验"
                self.table.setItem(row, 5, QTableWidgetItem(mark))
            if restored_row is not None:
                self.table.setCurrentCell(restored_row, 0)
            self._reflow_record_columns()
            scrollbar.setValue(scroll_value)
            self._displayed_shop_key = self.current_shop_key
        except Exception as e:
            self.logger.error(f"加载聊天记录失败: {e}")
            self.table.setRowCount(0)
            self.load_status.setText("聊天记录读取失败，请点击刷新重试。")
            self.load_status.show()
            self._set_record_actions("聊天记录读取失败，请点击刷新重试。")

    def learn_from_records(self):
        target_key = self.current_shop_key
        if not target_key:
            InfoBar.warning(title="提示", content="请先选择店铺", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, parent=self)
            return
        try:
            shop = self._find_shop_by_platform_id(target_key)
            if not shop:
                QMessageBox.warning(self, "提示", "无法确认聊天记录对应的唯一店铺，暂未写入知识库。请核对店铺信息；问题持续请联系客服。")
                return
            pairs, processed = self.service.consume_learnable_pairs(target_key)
            current_shop = self._find_shop_by_platform_id(target_key)
            if self.current_shop_key != target_key or current_shop is None or current_shop.id != shop.id:
                QMessageBox.warning(self, '店铺已变化', '本次未写入知识库或标记聊天记录，请核对店铺后重试。')
                return
            if not pairs:
                if not _mark_records(self.service, processed):
                    QMessageBox.warning(self, '处理结果待核验', '没有可导入问答，聊天记录标记未能全部确认。')
                    self.load_records()
                    return
                InfoBar.info(title="提示", content="当前没有可学习的连续问答", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, parent=self)
                return
            rows = []
            for pair in pairs:
                question = pair["question"]
                if len(question) > 120:
                    question = question[:120]
                rows.append({
                    "title": question,
                    "content": pair["answer"],
                    "tags": "聊天学习",
                })
                if len(rows) >= 50:
                    break
            success, skipped = self.knowledge_service.batch_import_customer_service(shop.id, rows)
            marked = self._mark_fully_imported_pairs(pairs, len(rows), success, skipped)
            processed_marked = _mark_records(self.service, processed)
            message = f'已写入 {success} 条，跳过 {skipped} 条。'
            if marked is None:
                message += '本批导入未全部成功，相关原聊天记录保留为未学习，请核对后处理。'
            elif marked is False:
                message += '案例导入已确认，相关聊天记录标记未能全部确认，请刷新核对。'
            if not processed_marked:
                message += '未成对记录的标记也未能全部确认。'
            if marked is True and processed_marked:
                QMessageBox.information(self, '完成', message)
            else:
                QMessageBox.warning(self, '处理结果待核验', message)
            self.load_records()
        except Exception as e:
            self.logger.error(f"聊天学习失败: {e}")
            QMessageBox.critical(self, "错误", f"聊天学习失败：{e}")

    def _find_shop_by_platform_id(self, platform_shop_id):
        key = str(platform_shop_id or "").strip()
        if not key or key == "shop":
            return None
        try:
            with self.knowledge_service.get_session() as session:
                matches = list(session.scalars(select(Shop).where(Shop.shop_id == key)))
            # ChatRecord has no platform dimension. Equal IDs in two channels
            # cannot safely choose either shop, even if their local IDs differ.
            return matches[0] if len(matches) == 1 else None
        except Exception as e:
            self.logger.error(f"查找店铺失败: {e}")
            return None

    def _mark_fully_imported_pairs(self, pairs, row_count, success, skipped):
        """标记已进入案例库（新写入或已存在）的问答对记录。

        batch_import 的 skipped 只有一种含义：同店铺下标题+内容完全相同、
        案例已经存在——该问答对已经学到，不需要再次导入，记录同样应该
        标记。此前要求 success==row_count 才标记，导致批内只要有一行重复，
        整批记录永远不标记，下一轮重复扫同一批、重复行永远跳过，窗口永不
        前进（真实事故：两个店铺 2400 条记录原地打转一小时、零新增）。
        只有当行数与结果对不上（计数异常/未确认落库）时才保留未学习。
        """
        if (row_count <= 0 or type(success) is not int or type(skipped) is not int
                or success < 0 or skipped < 0 or success + skipped != row_count):
            return None
        record_ids = [record_id for pair in pairs[:row_count] for record_id in pair["record_ids"]]
        return _mark_records(self.service, record_ids)

    def clear_records(self):
        target_shop_key = self.current_shop_key
        if not target_shop_key or self.shop_combo.currentData() != target_shop_key:
            return
        if not self._has_unique_shop_key(target_shop_key):
            QMessageBox.warning(self, "店铺标识重复", "该店铺标识对应多个列表项，无法安全确认清空范围。")
            return
        target_label = self.shop_combo.currentText()
        prompt = f"确定清空店铺“{target_label}”（店铺 ID：{target_shop_key}）的聊天记录吗？"
        reply = QMessageBox.question(
            self, "确认清空", f"<qt>{escape(prompt)}</qt>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        if (self.current_shop_key != target_shop_key or self.shop_combo.currentData() != target_shop_key
                or self.shop_combo.currentText() != target_label
                or not self._has_unique_shop_key(target_shop_key)):
            QMessageBox.warning(self, "店铺已变化", "店铺选择已变化，本次没有清空记录；请重新核对后操作。")
            return
        count = self.service.clear_records(target_shop_key)
        if type(count) is int and count > 0:
            QMessageBox.information(self, "完成", f"已清空 {count} 条聊天记录。")
        else:
            QMessageBox.warning(self, "结果待核实", "未确认清除任何记录：可能没有匹配记录，也可能清空失败；请刷新核对。")
        self.load_records()

    def _has_unique_shop_key(self, key):
        return sum(self.shop_combo.itemData(i) == key for i in range(self.shop_combo.count())) == 1
