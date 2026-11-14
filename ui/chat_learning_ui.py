# -*- coding: utf-8 -*-
"""聊天记录自动收集与学习页面。"""
import json
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QWidget, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox, QLabel
from PyQt6.QtGui import QFont
from qfluentwidgets import SubtitleLabel, CaptionLabel, PrimaryPushButton, PushButton, ComboBox, InfoBar, InfoBarPosition, SwitchButton
from utils.logger_loguru import get_logger
from database.chat_record_service import ChatRecordService
from database.knowledge_service import KnowledgeService
from database.db_manager import db_manager
from database.models import Shop
from sqlalchemy import select

# 自动学习开关的持久化偏好（缺失时默认开启：学习闭环无需用户手动启动）。
_AUTO_PREF_PATH = Path(__file__).resolve().parents[1] / "runtime" / "chat_learning_prefs.json"


class ChatLearningUI(QFrame):
    """聊天学习页面。"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setObjectName("聊天学习")
        self.logger = get_logger("ChatLearningUI")
        self.service = ChatRecordService()
        self.knowledge_service = KnowledgeService()
        self.current_shop_key = None
        self._shop_load_error = False
        # 默认开启：只有用户显式关闭过（偏好文件 auto_enabled=false）才保持关闭。
        self._auto_learn_enabled = self._load_auto_pref()
        self.setup_ui()
        self.load_shops()

        # 自动学习定时器（每 5 分钟自动学习所有店铺）
        self.auto_learn_timer = QTimer(self)
        self.auto_learn_timer.setInterval(5 * 60 * 1000)  # 5 分钟
        self.auto_learn_timer.timeout.connect(self.auto_learn_all_shops)
        self.auto_learn_switch.setChecked(self._auto_learn_enabled)
        if self._auto_learn_enabled:
            self.auto_learn_timer.start()
            # 首轮延迟 20s 触发（等数据库与界面就绪），之后按 5 分钟周期。
            QTimer.singleShot(20 * 1000, self._first_auto_learn)
            self.logger.info("自动学习默认开启（每 5 分钟执行一次）")

    def _load_auto_pref(self) -> bool:
        try:
            data = json.loads(_AUTO_PREF_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("auto_enabled"), bool):
                return data["auto_enabled"]
        except (OSError, ValueError):
            pass
        return True

    def _save_auto_pref(self, enabled: bool) -> None:
        try:
            _AUTO_PREF_PATH.parent.mkdir(parents=True, exist_ok=True)
            _AUTO_PREF_PATH.write_text(
                json.dumps({"auto_enabled": bool(enabled)}, ensure_ascii=False),
                encoding="utf-8")
        except OSError as exc:
            self.logger.warning(f"保存自动学习偏好失败: {exc}")

    def setup_ui(self):
        main = QVBoxLayout(self)
        main.setContentsMargins(24, 20, 24, 20)
        main.setSpacing(14)

        title = SubtitleLabel("聊天学习")
        title.setFont(QFont("Microsoft YaHei UI", 18, QFont.Weight.Bold))
        main.addWidget(title)

        desc = CaptionLabel("自动收集买家与AI回复，并可将连续问答一键学习到知识库。")
        desc.setWordWrap(True)
        main.addWidget(desc)
        self.load_status = CaptionLabel("")
        self.load_status.setWordWrap(True)
        self.load_status.hide()
        main.addWidget(self.load_status)

        self.toolbar = QHBoxLayout()
        self.toolbar.addWidget(QLabel("店铺:"))
        self.shop_combo = ComboBox()
        self.shop_combo.setMinimumWidth(220)
        self.shop_combo.currentIndexChanged.connect(self.on_shop_changed)
        self.toolbar.addWidget(self.shop_combo)

        self.refresh_btn = PushButton("刷新")
        self.learn_btn = PrimaryPushButton("从记录学习")
        self.clear_btn = PushButton("清空当前店铺记录")
        self.toolbar.addWidget(self.refresh_btn)
        self.toolbar.addStretch()
        main.addLayout(self.toolbar)

        self.actions = QHBoxLayout()
        self.actions.setSpacing(3)
        self.actions.addWidget(self.learn_btn)
        self.actions.addWidget(QLabel("自动学习:"))
        self.auto_learn_switch = SwitchButton()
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

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["时间", "店铺", "买家ID", "角色", "内容", "已学习"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        main.addWidget(self.table, 1)

        self.refresh_btn.clicked.connect(self._refresh_records_or_shops)
        self.learn_btn.clicked.connect(self.learn_from_records)
        self.clear_btn.clicked.connect(self.clear_records)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_compact_toolbar"):
            self._reflow_toolbar()

    def _reflow_toolbar(self):
        compact = self.width() < 400
        if compact == self._compact_toolbar:
            return
        self._compact_toolbar = compact
        self.shop_combo.setMinimumWidth(120 if compact else 220)
        if compact:
            self.actions.removeWidget(self.clear_btn)
            self.clear_overflow_layout.addWidget(self.clear_btn)
        else:
            self.clear_overflow_layout.removeWidget(self.clear_btn)
            self.actions.addWidget(self.clear_btn)
        self.clear_overflow.setVisible(compact)

    def on_auto_learn_toggled(self, checked):
        """自动学习开关切换。"""
        self._auto_learn_enabled = checked is True
        self._save_auto_pref(self._auto_learn_enabled)
        if self._auto_learn_enabled:
            self.auto_learn_timer.start()
            self.logger.info("自动学习已开启（每 5 分钟执行一次）")
        else:
            self.auto_learn_timer.stop()
            self.logger.info("自动学习已关闭")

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
        try:
            shops = list(self.service.get_shop_keys())
            previous_blocked = self.shop_combo.blockSignals(True)
            try:
                self.shop_combo.clear()
                self.shop_combo.addItem("全部店铺", None)
                for key, name in shops:
                    label = name or key
                    self.shop_combo.addItem(label, userData=key)
            finally:
                self.shop_combo.blockSignals(previous_blocked)
            self._shop_load_error = False
            self.shop_combo.setEnabled(True)
            self.learn_btn.setEnabled(True)
            self.clear_btn.setEnabled(True)
            if shops:
                self.shop_combo.setCurrentIndex(1)
                self.current_shop_key = self.shop_combo.currentData()
            else:
                self.current_shop_key = None
            self.shop_combo.setToolTip(self.shop_combo.currentText())
            self.load_records()
            return True
        except Exception as e:
            self.logger.error(f"加载店铺失败: {e}")
            self._shop_load_error = True
            self.current_shop_key = None
            previous_blocked = self.shop_combo.blockSignals(True)
            try:
                self.shop_combo.clear()
            finally:
                self.shop_combo.blockSignals(previous_blocked)
            self.shop_combo.setEnabled(False)
            self.learn_btn.setEnabled(False)
            self.clear_btn.setEnabled(False)
            self.table.setRowCount(0)
            self.load_status.setText("店铺列表读取失败，已停止单店操作；请点击刷新重试。")
            self.load_status.show()
            return False

    def _refresh_records_or_shops(self):
        if self._shop_load_error:
            self.load_shops()
        else:
            self.load_records()

    def on_shop_changed(self):
        if self._shop_load_error:
            return
        self.current_shop_key = self.shop_combo.currentData()
        self.shop_combo.setToolTip(self.shop_combo.currentText())
        self.load_records()

    def load_records(self):
        if self._shop_load_error:
            return
        try:
            records = self.service.list_records(limit=1000, shop_key=self.current_shop_key, strict=True)
            self.table.setRowCount(0)
            self.load_status.clear()
            self.load_status.hide()
            self.learn_btn.setEnabled(True)
            self.clear_btn.setEnabled(True)
            for record in records:
                row = self.table.rowCount()
                self.table.insertRow(row)
                self.table.setItem(row, 0, QTableWidgetItem(record.created_at.strftime("%Y-%m-%d %H:%M:%S")))
                self.table.setItem(row, 1, QTableWidgetItem(record.shop_name or record.shop_key))
                self.table.setItem(row, 2, QTableWidgetItem(record.customer_uid or ""))
                role_text = "买家" if record.role == "customer" else ("AI客服" if record.role == "assistant" else "人工")
                self.table.setItem(row, 3, QTableWidgetItem(role_text))
                self.table.setItem(row, 4, QTableWidgetItem(record.content))
                self.table.setItem(row, 5, QTableWidgetItem("是" if record.is_learned else "否"))
        except Exception as e:
            self.logger.error(f"加载聊天记录失败: {e}")
            self.table.setRowCount(0)
            self.load_status.setText("聊天记录读取失败，请点击刷新重试。")
            self.load_status.show()
            self.learn_btn.setEnabled(False)
            self.clear_btn.setEnabled(False)

    def learn_from_records(self):
        if not self.current_shop_key:
            InfoBar.warning(title="提示", content="请先选择店铺", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, parent=self)
            return
        try:
            pairs, processed = self.service.consume_learnable_pairs(self.current_shop_key)
            if not pairs:
                if processed:
                    # 先把确认不成对的记录清出窗口，避免下次再扫到它们
                    self.service.mark_learned(processed)
                InfoBar.info(title="提示", content="当前没有可学习的连续问答", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, parent=self)
                return
            shop = self._find_shop_by_platform_id(self.current_shop_key)
            if not shop:
                QMessageBox.warning(self, "提示", "无法确认聊天记录对应的唯一店铺，暂未写入知识库。请核对店铺信息；问题持续请联系客服。")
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
            if processed:
                self.service.mark_learned(processed)
            message = f"已写入 {success} 条，跳过 {skipped} 条。"
            if not marked:
                message += "本批导入未全部成功，原聊天记录保留为未学习，请核对后处理。"
            QMessageBox.information(self, "完成", message)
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
            return False
        record_ids = [record_id for pair in pairs[:row_count] for record_id in pair["record_ids"]]
        self.service.mark_learned(record_ids)
        return True

    def clear_records(self):
        target_shop_key = self.current_shop_key
        if not target_shop_key or self.shop_combo.currentData() != target_shop_key:
            return
        if not self._has_unique_shop_key(target_shop_key):
            QMessageBox.warning(self, "店铺标识重复", "该店铺标识对应多个列表项，无法安全确认清空范围。")
            return
        target_label = self.shop_combo.currentText()
        reply = QMessageBox.question(self, "确认清空", f"确定清空店铺“{target_label}”（店铺 ID：{target_shop_key}）的聊天记录吗？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        if (self.current_shop_key != target_shop_key or self.shop_combo.currentData() != target_shop_key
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
