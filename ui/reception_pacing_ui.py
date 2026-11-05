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
from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QComboBox,
                             QSpinBox, QPlainTextEdit, QScrollArea, QWidget, QLayout, QPushButton, QLabel, QSizePolicy)
from qfluentwidgets import (SubtitleLabel, CaptionLabel, CheckBox, PrimaryPushButton,
                            InfoBar, InfoBarPosition)

from core.auto_reply_policy import AutoReplyPolicyError, load_handoff_policy, save_handoff_policy
from core.reception_reply_timing import (DEFAULT_TIMING, MAX_DELAY_SECONDS, MAX_FALLBACK_CHARS,
                                         MAX_HUMAN_WAIT_SECONDS, MAX_TIMEOUT_SECONDS,
                                         MIN_HUMAN_WAIT_SECONDS, MIN_TIMEOUT_SECONDS,
                                         ReceptionReplyTimingStore, ReceptionReplyTimingError)


class WrappedCheckBox(CheckBox):
    """Keep the native checkbox and its full wording visible on narrow pages."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self._full_text = text
        self.setText(text)
        self.setAccessibleName(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._wrap_text(event.size().width())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, '_full_text'):
            self._wrap_text(self.width())

    def _wrap_text(self, width):
        if not hasattr(self, '_full_text'):
            return
        available = max(1, width - 30)
        lines, line = [], ''
        for char in self._full_text:
            if line and self.fontMetrics().horizontalAdvance(line + char) > available:
                if char in '，。、；：！？）》】」' and len(line) > 1:
                    lines.append(line[:-1])
                    line = line[-1] + char
                    continue
                lines.append(line)
                line = ''
            line += char
        lines.append(line)
        wrapped = '\n'.join(lines)
        if super().text() != wrapped:
            self.setText(wrapped)
            self.updateGeometry()


class ReceptionPacingUI(QFrame):
    def __init__(self, parent=None, *, config_store=None, timing_store=None, shop_lister=None):
        super().__init__(parent)
        self.config_store = config_store
        self.store = timing_store if timing_store is not None else ReceptionReplyTimingStore()
        self.shop_lister = shop_lister
        self._handoff_load_failed = False
        self._handoff_conflict = False
        self._handoff_baseline = None
        self._handoff_epoch = 0
        self._timing_load_failed = False
        self._timing_conflict = False
        self._loaded_scope = None
        self._timing_drafts = {}
        self._timing_baselines = {}
        self._timing_editor_baselines = {}
        self._timing_load_epoch = 0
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
        self.enabled_check = WrappedCheckBox("启用节奏控制（人工优先等待 + 拟人延时）")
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
        self.followup_delay = QSpinBox()
        self.followup_delay.setMaximumWidth(160)
        self.followup_delay.setRange(0, MAX_DELAY_SECONDS)
        self.followup_delay.setSuffix(" 秒")
        delays = QWidget()
        self._delays_layout = QGridLayout(delays)
        self._delays_layout.setContentsMargins(0, 0, 0, 0)
        self._delays_layout.setHorizontalSpacing(12)
        self._delays_layout.setVerticalSpacing(12)
        self._first_delay_label = QLabel("首问延时")
        self._first_delay_label.setBuddy(self.first_delay)
        self._followup_delay_label = QLabel("追问延时")
        self._followup_delay_label.setBuddy(self.followup_delay)
        self._delays_wide = None
        self._arrange_delays()
        form.addRow(delays)
        self.fallback_check = WrappedCheckBox("未答超时后发送兜底回复（每条消息最多一次）")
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
        footer = QGridLayout()
        self._footer_layout = footer
        self._footer_wide = None
        footer.setContentsMargins(24, 8, 24, 12)
        footer.setHorizontalSpacing(6)
        footer.setVerticalSpacing(8)
        footer.setColumnStretch(0, 1)
        self.reload_button = QPushButton("重读（放弃修改）")
        self.reload_button.setToolTip("重新读取配置会丢弃本页未保存的修改")
        self.reload_button.clicked.connect(self._discard_and_reload)
        self.save_button = PrimaryPushButton("保存设置")
        self.save_button.setMinimumSize(120, 40)
        self.reload_button.setMinimumHeight(40)
        self.save_button.clicked.connect(self.save)
        self._arrange_footer()
        outer.addLayout(footer)
        self.shop_combo.currentIndexChanged.connect(self._shop_changed)
        root.addStretch(1)
        self._load_shops()
        self.load_settings()

    def _arrange_delays(self):
        if not hasattr(self, '_delays_layout'):
            return
        wide = self.width() >= 700
        if wide == self._delays_wide:
            return
        self._delays_wide = wide
        grid = self._delays_layout
        for widget in (self._first_delay_label, self.first_delay,
                       self._followup_delay_label, self.followup_delay):
            grid.removeWidget(widget)
        grid.addWidget(self._first_delay_label, 0, 0)
        grid.addWidget(self.first_delay, 0, 1)
        grid.addWidget(self._followup_delay_label, 0 if wide else 1, 2 if wide else 0)
        grid.addWidget(self.followup_delay, 0 if wide else 1, 3 if wide else 1)
        grid.setColumnStretch(4, 1)

    def _arrange_footer(self):
        if not hasattr(self, '_footer_layout') or not hasattr(self, 'save_button'):
            return
        wide = self.width() >= 600
        if wide == self._footer_wide:
            return
        self._footer_wide = wide
        footer = self._footer_layout
        for widget in (self.status, self.reload_button, self.save_button):
            footer.removeWidget(widget)
        footer.addWidget(self.status, 0, 0, 1, 1 if wide else 3)
        footer.addWidget(self.reload_button, 0 if wide else 1, 1)
        footer.addWidget(self.save_button, 0 if wide else 1, 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_delays()
        self._arrange_footer()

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
        self._capture_timing_draft()
        self.shop_combo.setToolTip(self.shop_combo.currentText())
        self.load_timing()

    # ---- loading ---------------------------------------------------------
    def load_settings(self):
        self.load_handoff()
        self.load_timing()

    def _discard_and_reload(self):
        self._capture_timing_draft()
        if not self.load_handoff():
            self.status.setText("高风险设置读取失败，草稿仍保留；请检查后重新读取。")
            return
        self.load_timing(discard=True)

    def _timing_values(self):
        return {
            "enabled": self.enabled_check.isChecked(),
            "human_wait_seconds": self.human_wait.value(),
            "first_reply_delay_seconds": self.first_delay.value(),
            "followup_reply_delay_seconds": self.followup_delay.value(),
            "timeout_fallback_enabled": self.fallback_check.isChecked(),
            "timeout_fallback_seconds": self.fallback_seconds.value(),
            "fallback_text": self.fallback_text.toPlainText(),
        }

    def _capture_timing_draft(self):
        scope = self._loaded_scope
        if scope is None:
            return
        values = self._timing_values()
        if values != self._timing_editor_baselines.get(scope):
            self._timing_drafts[scope] = values
        else:
            self._timing_drafts.pop(scope, None)

    def load_handoff(self):
        self._handoff_epoch += 1
        epoch = self._handoff_epoch
        try:
            policy = load_handoff_policy(config_store=self.config_store)
        except AutoReplyPolicyError as exc:
            if epoch != self._handoff_epoch:
                return False
            self._handoff_load_failed = True
            if self._handoff_baseline is None:
                self.risk_check.setChecked(True)
            self.risk_check.setEnabled(False)
            self.status.setText(str(exc))
            self._update_save_availability()
            return False
        if epoch != self._handoff_epoch:
            return False
        self._handoff_load_failed = False
        self._handoff_conflict = False
        self._handoff_baseline = dict(policy, risk_words=list(policy['risk_words']))
        self.risk_check.setEnabled(True)
        self.risk_check.setChecked(policy["risk_handoff"] is True)
        self.risk_words.setPlainText("\n".join(policy["risk_words"]))
        self._update_save_availability()
        return True

    def load_timing(self, discard=False):
        shop = self._current_shop()
        if not discard and shop == self._loaded_scope:
            self._capture_timing_draft()
        self._timing_load_epoch += 1
        epoch = self._timing_load_epoch
        values = dict(DEFAULT_TIMING)
        load_failed = False
        if shop is not None:
            try:
                values = self.store.get(shop[0], shop[1])
            except ReceptionReplyTimingError:
                values = dict(DEFAULT_TIMING)
                load_failed = True
        if self._timing_load_epoch != epoch or self._current_shop() != shop:
            return False
        self._timing_load_failed = load_failed
        self._timing_conflict = False
        if shop is not None and not self._timing_load_failed:
            if discard:
                self._timing_drafts.pop(shop, None)
                self._timing_baselines.pop(shop, None)
                self._timing_editor_baselines.pop(shop, None)
            draft = self._timing_drafts.get(shop)
            if draft is not None:
                self._timing_conflict = (self._timing_baselines.get(shop) != values)
                values = draft
            else:
                self._timing_baselines[shop] = dict(values)
        elif shop is not None and shop in self._timing_drafts:
            values = self._timing_drafts[shop]
        self.enabled_check.setChecked(values["enabled"] is True)
        self.human_wait.setValue(int(values["human_wait_seconds"]))
        self.first_delay.setValue(int(values["first_reply_delay_seconds"]))
        self.followup_delay.setValue(int(values["followup_reply_delay_seconds"]))
        self.fallback_check.setChecked(values["timeout_fallback_enabled"] is True)
        self.fallback_seconds.setValue(int(values["timeout_fallback_seconds"]))
        self.fallback_text.setPlainText(values["fallback_text"])
        self._loaded_scope = shop
        if shop is not None and shop not in self._timing_drafts:
            self._timing_editor_baselines[shop] = self._timing_values()
        if self._timing_load_failed:
            self.status.setText("店铺节奏设置读取失败，暂不能保存；请检查后重新读取。")
        elif self._timing_conflict:
            self.status.setText("店铺节奏设置已在外部变化；草稿仍保留，请先复制草稿，再重读放弃修改。")
        elif self._handoff_load_failed:
            self.status.setText("高风险设置读取失败，暂不能保存；请检查后重新读取。")
        elif self._handoff_conflict:
            self.status.setText("高风险设置已在外部变化；草稿仍保留，请先复制草稿，再重读放弃修改。")
        elif shop is None:
            self.status.setText("未选择已核验店铺；节奏设置需要先选择店铺。")
        else:
            self.status.clear()
        self._update_save_availability()
        return not self._timing_load_failed

    def _update_save_availability(self):
        failed = (self._handoff_load_failed or self._handoff_conflict
                  or self._timing_load_failed or self._timing_conflict)
        self.save_button.setEnabled(not failed)
        self.reload_button.setVisible(failed)

    # ---- saving ----------------------------------------------------------
    def save(self):
        if self._handoff_load_failed or self._handoff_conflict or self._timing_load_failed or self._timing_conflict:
            self.status.setText("配置读取失败或已发生变化，暂不能保存；请核对草稿后重新读取。")
            return False
        shop = self._current_shop()
        origin_label = self.shop_combo.currentText()
        epoch = self._timing_load_epoch
        handoff_epoch = self._handoff_epoch
        payload = self._timing_values()
        risk_enabled = self.risk_check.isChecked()
        risk_words_raw = self.risk_words.toPlainText()
        if shop is not None:
            self._capture_timing_draft()
            try:
                latest = self.store.get(shop[0], shop[1])
            except ReceptionReplyTimingError:
                if self._current_shop() != shop or self._timing_load_epoch != epoch:
                    return False
                self._timing_load_failed = True
                self.status.setText("店铺节奏设置读取失败，草稿已保留；请检查后重新读取。")
                self._update_save_availability()
                return False
            if self._current_shop() != shop or self._timing_load_epoch != epoch:
                self.status.setText("店铺已变化，草稿已保留；请确认店铺后重试。")
                return False
            if latest != self._timing_baselines.get(shop):
                self._timing_conflict = True
                self.status.setText("店铺节奏设置已在外部变化；草稿仍保留，请先复制草稿，再重读放弃修改。")
                self._update_save_availability()
                return False
        try:
            latest_handoff = load_handoff_policy(config_store=self.config_store)
        except AutoReplyPolicyError:
            if self._handoff_epoch != handoff_epoch:
                return False
            self._handoff_load_failed = True
            self.status.setText("高风险设置读取失败，草稿已保留；请检查后重新读取。")
            self._update_save_availability()
            return False
        if (self._handoff_epoch != handoff_epoch or self._current_shop() != shop
                or self._timing_load_epoch != epoch):
            return False
        if latest_handoff != self._handoff_baseline:
            self._handoff_conflict = True
            self.status.setText("高风险设置已在外部变化；草稿仍保留，请先复制草稿，再重读放弃修改。")
            self._update_save_availability()
            return False
        if risk_enabled != self.risk_check.isChecked() or risk_words_raw != self.risk_words.toPlainText():
            self.status.setText("高风险草稿已变化，请核对后重新保存。")
            return False
        try:
            saved_handoff = save_handoff_policy(risk_handoff=risk_enabled,
                                risk_words=[line.strip() for line in
                                            risk_words_raw.splitlines() if line.strip()],
                                config_store=self.config_store)
        except AutoReplyPolicyError as exc:
            self.status.setText(str(exc))
            InfoBar.error("保存失败", "高风险识别设置未确认写入，请检查后重试。",
                          position=InfoBarPosition.TOP, parent=self)
            return False
        if self._handoff_epoch == handoff_epoch:
            if isinstance(saved_handoff, dict):
                self._handoff_baseline = dict(saved_handoff, risk_words=list(saved_handoff['risk_words']))
            else:
                words = list(dict.fromkeys(line.strip() for line in risk_words_raw.splitlines() if line.strip()))
                self._handoff_baseline = dict(self._handoff_baseline, risk_handoff=risk_enabled, risk_words=words)
        else:
            self.status.setText("高风险设置已提交；读取状态已变化，请重新核对；店铺节奏未改动。")
            return False
        if risk_enabled != self.risk_check.isChecked() or risk_words_raw != self.risk_words.toPlainText():
            self.status.setText("高风险设置已保存提交时的内容；新修改尚未保存，店铺节奏未改动。")
            return False
        if self._current_shop() != shop or self._timing_load_epoch != epoch:
            self.status.setText("高风险识别设置已保存；店铺已变化，节奏设置未改动。")
            return False
        if shop is None:
            self.status.setText("高风险识别设置已保存；未选择店铺，节奏设置未改动。")
            InfoBar.warning("部分保存", "高风险识别设置已保存；请先在上方选择店铺再保存节奏设置。",
                            position=InfoBarPosition.TOP, parent=self)
            return False
        try:
            saved_values = self.store.save(shop[0], shop[1], payload)
        except ReceptionReplyTimingError as exc:
            self.status.setText(f"高风险识别设置已保存；店铺 «{origin_label}» 节奏设置未确认：{exc}")
            InfoBar.error("保存失败", "回复节奏未确认写入，请检查后重试。",
                          position=InfoBarPosition.TOP, parent=self)
            return False
        current_is_origin = self._current_shop() == shop and self._loaded_scope == shop
        current_values = self._timing_values() if current_is_origin else None
        if current_is_origin and current_values != payload:
            self._timing_drafts[shop] = current_values
        elif self._timing_drafts.get(shop) == payload:
            self._timing_drafts.pop(shop, None)
        self._timing_baselines[shop] = dict(saved_values) if isinstance(saved_values, dict) else dict(payload)
        self._timing_editor_baselines[shop] = dict(payload)
        if not current_is_origin:
            self.status.setText(f"店铺 «{origin_label}» 的节奏设置已保存；当前店铺未改动。")
        elif current_values != payload:
            self.status.setText(f"店铺 «{origin_label}» 已保存提交时的内容；当前新修改尚未保存。")
        else:
            self.status.setText("已保存；不会自动启用任何店铺，其他发送条件仍须通过。")
        InfoBar.success("已保存", f"高风险识别与店铺 «{origin_label}» 的回复节奏已写入配置。",
                        position=InfoBarPosition.TOP, parent=self)
        return True
