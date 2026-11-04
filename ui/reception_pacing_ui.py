"""Reply pacing and high-risk handoff preferences for native reception.

Two independent groups live here:

* high-risk signals (global): native reception can send an eligible reply and
  then attempt to record it for review. Interactions with other rules require
  verification; this setting does not perform a platform transfer.
* pacing (per verified shop): how long an automatic reply waits, and the shop's
  own sentence for a message that stayed unanswered past its timeout.

Both are fail-closed. A group that cannot be read keeps its conservative
behaviour and tells the operator instead of silently switching protection off.
"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QFormLayout, QComboBox,
                             QSpinBox, QPlainTextEdit, QScrollArea, QWidget, QLayout, QPushButton)
from qfluentwidgets import (SubtitleLabel, CaptionLabel, CheckBox, PrimaryPushButton,
                            InfoBar, InfoBarPosition)

from core.auto_reply_policy import AutoReplyPolicyError, load_handoff_policy, save_handoff_policy
from core.reception_reply_timing import (DEFAULT_TIMING, MAX_DELAY_SECONDS, MAX_FALLBACK_CHARS,
                                         MAX_HUMAN_WAIT_SECONDS, MAX_TIMEOUT_SECONDS,
                                         MIN_HUMAN_WAIT_SECONDS, MIN_TIMEOUT_SECONDS,
                                         ReceptionReplyTimingStore, ReceptionReplyTimingError)


class ReceptionPacingUI(QFrame):
    def __init__(self, parent=None, *, config_store=None, timing_store=None, shop_lister=None):
        super().__init__(parent)
        self.config_store = config_store
        self.store = timing_store if timing_store is not None else ReceptionReplyTimingStore()
        self.shop_lister = shop_lister
        self._handoff_load_failed = False
        self._timing_load_failed = False
        self.setObjectName("回复节奏")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.settings_scroll = QScrollArea(self)
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("pacing-content")
        self.settings_scroll.setWidget(content)
        outer.addWidget(self.settings_scroll, 1)
        root = QVBoxLayout(content)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.setStyleSheet("""
            QFrame#回复节奏, QWidget#pacing-content { background:#FFFFFF; color:#19365B; }
            QFrame#pacing-separator { background:#E6ECF4; border:0; }
            QLabel#pacing-section-title { color:#172D4D; }
            QComboBox, QSpinBox, QPlainTextEdit { background:#FFFFFF; color:#2C3E50;
                border:1px solid #E4E7ED; border-radius:4px; padding:6px; }
        """)

        risk_title = SubtitleLabel("高风险复核")
        risk_title.setObjectName("pacing-section-title")
        root.addWidget(risk_title)
        self.risk_note = CaptionLabel("原生接待中，命中风险信号且符合发送条件时，可能先自动回复，"
                                      "再尝试生成待复核记录。与转人工规则同时命中的处理仍待核查；"
                                      "此设置不会执行平台转接。")
        self.risk_note.setWordWrap(True)
        root.addWidget(self.risk_note)
        risk_form = QFormLayout()
        risk_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.risk_check = CheckBox("启用高风险信号识别")
        self.risk_check.setAccessibleName("启用高风险信号识别（投诉、举报、假货、维权、起诉等）")
        self.risk_check.setToolTip("投诉、举报、假货、维权、起诉等")
        self.risk_check.setChecked(True)
        risk_form.addRow("高风险", self.risk_check)
        risk_examples = CaptionLabel("例如：投诉、举报、假货、维权、起诉等")
        risk_examples.setWordWrap(True)
        risk_form.addRow("", risk_examples)
        self.risk_words = QPlainTextEdit()
        self.risk_words.setPlaceholderText("可选，每行一个追加风险词；普通退款、退货不在默认词表内")
        self.risk_words.setMaximumHeight(84)
        risk_form.addRow("追加风险词", self.risk_words)
        root.addLayout(risk_form)

        separator = QFrame()
        separator.setObjectName("pacing-separator")
        separator.setFixedHeight(1)
        root.addWidget(separator)
        pacing_title = SubtitleLabel("回复节奏")
        pacing_title.setObjectName("pacing-section-title")
        root.addWidget(pacing_title)
        pacing_note = CaptionLabel("按已核验店铺配置。默认关闭，关闭时保持当前的即时回复行为。")
        pacing_note.setWordWrap(True)
        root.addWidget(pacing_note)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.shop_combo = QComboBox()
        self.shop_combo.setMaximumWidth(340)
        form.addRow("店铺", self.shop_combo)
        self.enabled_check = CheckBox("启用节奏控制（人工优先等待 + 拟人延时）")
        form.addRow("节奏控制", self.enabled_check)
        self.human_wait = QSpinBox()
        self.human_wait.setMaximumWidth(160)
        self.human_wait.setRange(MIN_HUMAN_WAIT_SECONDS, MAX_HUMAN_WAIT_SECONDS)
        self.human_wait.setSuffix(" 秒")
        form.addRow("人工优先等待", self.human_wait)
        self.first_delay = QSpinBox()
        self.first_delay.setMaximumWidth(160)
        self.first_delay.setRange(0, MAX_DELAY_SECONDS)
        self.first_delay.setSuffix(" 秒")
        form.addRow("首问延时", self.first_delay)
        self.followup_delay = QSpinBox()
        self.followup_delay.setMaximumWidth(160)
        self.followup_delay.setRange(0, MAX_DELAY_SECONDS)
        self.followup_delay.setSuffix(" 秒")
        form.addRow("追问延时", self.followup_delay)
        self.fallback_check = CheckBox("未答超时后发送兜底回复（每条消息最多一次）")
        form.addRow("超时兜底", self.fallback_check)
        self.fallback_seconds = QSpinBox()
        self.fallback_seconds.setMaximumWidth(160)
        self.fallback_seconds.setRange(MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS)
        self.fallback_seconds.setSuffix(" 秒")
        form.addRow("未答超时", self.fallback_seconds)
        self.fallback_text = QPlainTextEdit()
        self.fallback_text.setPlaceholderText(f"例如：抱歉让您久等，我帮您核实后马上回复（最多{MAX_FALLBACK_CHARS}字）")
        self.fallback_text.setMaximumHeight(80)
        form.addRow("兜底回复", self.fallback_text)
        root.addLayout(form)

        self.status = CaptionLabel("")
        self.status.setWordWrap(True)
        footer = QHBoxLayout()
        footer.setContentsMargins(24, 8, 24, 12)
        footer.addWidget(self.status, 1)
        self.reload_button = QPushButton("重读（放弃修改）")
        self.reload_button.setToolTip("重新读取配置会丢弃本页未保存的修改")
        self.reload_button.clicked.connect(self.load_settings)
        footer.addWidget(self.reload_button)
        self.save_button = PrimaryPushButton("保存设置")
        self.save_button.clicked.connect(self.save)
        footer.addWidget(self.save_button)
        outer.addLayout(footer)
        self.shop_combo.currentIndexChanged.connect(self._shop_changed)
        root.addStretch(1)
        self._load_shops()
        self.load_settings()

    # ---- shops -----------------------------------------------------------
    def _load_shops(self):
        lister = self.shop_lister
        if lister is None:
            from core.reception_reply_engine import list_shared_knowledge_sources
            lister = list_shared_knowledge_sources
        self.shop_combo.blockSignals(True)
        self.shop_combo.clear()
        try:
            shops = list(lister())
        except Exception:
            shops = []
        for shop in shops:
            platform = str(shop.get("platform") or "")
            shop_id = str(shop.get("shop_id") or "")
            if platform not in {"pinduoduo", "douyin"} or not shop_id:
                continue
            name = str(shop.get("display_name") or shop_id)
            self.shop_combo.addItem(f"{name}（{platform}）", (platform, shop_id))
            self.shop_combo.setItemData(self.shop_combo.count() - 1, f"{name}（{platform}）", Qt.ItemDataRole.ToolTipRole)
        self.shop_combo.blockSignals(False)
        self.shop_combo.setToolTip(self.shop_combo.currentText())

    def _current_shop(self):
        data = self.shop_combo.currentData()
        return data if isinstance(data, tuple) and len(data) == 2 else None

    def _shop_changed(self):
        self.shop_combo.setToolTip(self.shop_combo.currentText())
        self.load_timing()

    # ---- loading ---------------------------------------------------------
    def load_settings(self):
        self.load_handoff()
        self.load_timing()

    def load_handoff(self):
        try:
            policy = load_handoff_policy(config_store=self.config_store)
        except AutoReplyPolicyError as exc:
            self._handoff_load_failed = True
            self.risk_check.setChecked(True)
            self.risk_check.setEnabled(False)
            self.status.setText(str(exc))
            self._update_save_availability()
            return False
        self._handoff_load_failed = False
        self.risk_check.setEnabled(True)
        self.risk_check.setChecked(policy["risk_handoff"] is True)
        self.risk_words.setPlainText("\n".join(policy["risk_words"]))
        self._update_save_availability()
        return True

    def load_timing(self):
        shop = self._current_shop()
        values = dict(DEFAULT_TIMING)
        self._timing_load_failed = False
        if shop is not None:
            try:
                values = self.store.get(shop[0], shop[1])
            except ReceptionReplyTimingError:
                values = dict(DEFAULT_TIMING)
                self._timing_load_failed = True
        self.enabled_check.setChecked(values["enabled"] is True)
        self.human_wait.setValue(int(values["human_wait_seconds"]))
        self.first_delay.setValue(int(values["first_reply_delay_seconds"]))
        self.followup_delay.setValue(int(values["followup_reply_delay_seconds"]))
        self.fallback_check.setChecked(values["timeout_fallback_enabled"] is True)
        self.fallback_seconds.setValue(int(values["timeout_fallback_seconds"]))
        self.fallback_text.setPlainText(values["fallback_text"])
        if self._timing_load_failed:
            self.status.setText("店铺节奏设置读取失败，暂不能保存；请检查后重新读取。")
        elif self._handoff_load_failed:
            self.status.setText("高风险设置读取失败，暂不能保存；请检查后重新读取。")
        elif shop is None:
            self.status.setText("未选择已核验店铺；节奏设置需要先选择店铺。")
        else:
            self.status.clear()
        self._update_save_availability()
        return not self._timing_load_failed

    def _update_save_availability(self):
        failed = self._handoff_load_failed or self._timing_load_failed
        self.save_button.setEnabled(not failed)
        self.reload_button.setVisible(failed)

    # ---- saving ----------------------------------------------------------
    def save(self):
        if self._handoff_load_failed or self._timing_load_failed:
            self.status.setText("配置读取失败，暂不能保存；请检查后重新读取。")
            return False
        try:
            save_handoff_policy(risk_handoff=self.risk_check.isChecked(),
                                risk_words=[line.strip() for line in
                                            self.risk_words.toPlainText().splitlines() if line.strip()],
                                config_store=self.config_store)
        except AutoReplyPolicyError as exc:
            self.status.setText(str(exc))
            InfoBar.error("保存失败", "高风险识别设置未确认写入，请检查后重试。",
                          position=InfoBarPosition.TOP, parent=self)
            return False
        shop = self._current_shop()
        if shop is None:
            self.status.setText("高风险识别设置已保存；未选择店铺，节奏设置未改动。")
            InfoBar.warning("部分保存", "高风险识别设置已保存；请先在上方选择店铺再保存节奏设置。",
                            position=InfoBarPosition.TOP, parent=self)
            return False
        try:
            self.store.save(shop[0], shop[1], {
                "enabled": self.enabled_check.isChecked(),
                "human_wait_seconds": self.human_wait.value(),
                "first_reply_delay_seconds": self.first_delay.value(),
                "followup_reply_delay_seconds": self.followup_delay.value(),
                "timeout_fallback_enabled": self.fallback_check.isChecked(),
                "timeout_fallback_seconds": self.fallback_seconds.value(),
                "fallback_text": self.fallback_text.toPlainText(),
            })
        except ReceptionReplyTimingError as exc:
            self.status.setText(str(exc))
            InfoBar.error("保存失败", "回复节奏未确认写入，请检查后重试。",
                          position=InfoBarPosition.TOP, parent=self)
            return False
        self.status.setText("已保存；不会自动启用任何店铺，其他发送条件仍须通过。")
        InfoBar.success("已保存", "高风险识别与回复节奏已写入配置。",
                        position=InfoBarPosition.TOP, parent=self)
        return True
