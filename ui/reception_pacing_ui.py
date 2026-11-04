"""Reply pacing and high-risk handoff preferences for native reception.

Two independent groups live here:

* high-risk handoff (global): adversarial or unrecoverable buyer messages are
  held as drafts instead of being answered automatically. No platform transfer
  is performed, so no reply may claim the buyer was transferred.
* pacing (per verified shop): how long an automatic reply waits, and the shop's
  own sentence for a message that stayed unanswered past its timeout.

Both are fail-closed. A group that cannot be read keeps its conservative
behaviour and tells the operator instead of silently switching protection off.
"""
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QFormLayout, QComboBox, QSpinBox, QPlainTextEdit
from qfluentwidgets import (SubtitleLabel, CaptionLabel, CheckBox, PrimaryPushButton,
                            InfoBar, InfoBarPosition)

from core.auto_reply_policy import AutoReplyPolicyError, load_handoff_policy, save_handoff_policy
from core.reception_reply_timing import (DEFAULT_TIMING, MAX_DELAY_SECONDS, MAX_FALLBACK_CHARS,
                                         MAX_HUMAN_WAIT_SECONDS, MAX_TIMEOUT_SECONDS,
                                         MIN_HUMAN_WAIT_SECONDS, MIN_TIMEOUT_SECONDS,
                                         ReceptionReplyTimingStore)


class ReceptionPacingUI(QFrame):
    def __init__(self, parent=None, *, config_store=None, timing_store=None, shop_lister=None):
        super().__init__(parent)
        self.config_store = config_store
        self.store = timing_store if timing_store is not None else ReceptionReplyTimingStore()
        self.shop_lister = shop_lister
        self.setObjectName("回复节奏")
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 26, 32, 26)
        root.setSpacing(14)

        root.addWidget(SubtitleLabel("高风险转人工"))
        root.addWidget(CaptionLabel("命中后不自动发送，只保留草稿待人工处理；不会执行任何平台转接，"
                                    "回复中也不会声称已转人工。"))
        risk_form = QFormLayout()
        self.risk_check = CheckBox("高风险消息转人工（投诉、举报、假货、维权、起诉等）")
        self.risk_check.setChecked(True)
        risk_form.addRow("高风险", self.risk_check)
        self.risk_words = QPlainTextEdit()
        self.risk_words.setPlaceholderText("可选，每行一个追加风险词；普通退款、退货不在默认词表内")
        self.risk_words.setMaximumHeight(84)
        risk_form.addRow("追加风险词", self.risk_words)
        root.addLayout(risk_form)

        root.addWidget(SubtitleLabel("回复节奏"))
        root.addWidget(CaptionLabel("按已核验店铺配置。默认关闭，关闭时保持当前的即时回复行为。"))
        form = QFormLayout()
        self.shop_combo = QComboBox()
        form.addRow("店铺", self.shop_combo)
        self.enabled_check = CheckBox("启用节奏控制（人工优先等待 + 拟人延时）")
        form.addRow("节奏控制", self.enabled_check)
        self.human_wait = QSpinBox()
        self.human_wait.setRange(MIN_HUMAN_WAIT_SECONDS, MAX_HUMAN_WAIT_SECONDS)
        self.human_wait.setSuffix(" 秒")
        form.addRow("人工优先等待", self.human_wait)
        self.first_delay = QSpinBox()
        self.first_delay.setRange(0, MAX_DELAY_SECONDS)
        self.first_delay.setSuffix(" 秒")
        form.addRow("首问延时", self.first_delay)
        self.followup_delay = QSpinBox()
        self.followup_delay.setRange(0, MAX_DELAY_SECONDS)
        self.followup_delay.setSuffix(" 秒")
        form.addRow("追问延时", self.followup_delay)
        self.fallback_check = CheckBox("未答超时后发送兜底回复（每条消息最多一次）")
        form.addRow("超时兜底", self.fallback_check)
        self.fallback_seconds = QSpinBox()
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
        root.addWidget(self.status)
        self.save_button = PrimaryPushButton("保存设置")
        self.save_button.clicked.connect(self.save)
        root.addWidget(self.save_button)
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
        self.shop_combo.blockSignals(False)

    def _current_shop(self):
        data = self.shop_combo.currentData()
        return data if isinstance(data, tuple) and len(data) == 2 else None

    def _shop_changed(self):
        self.load_timing()

    # ---- loading ---------------------------------------------------------
    def load_settings(self):
        self.load_handoff()
        self.load_timing()

    def load_handoff(self):
        try:
            policy = load_handoff_policy(config_store=self.config_store)
        except AutoReplyPolicyError as exc:
            self.risk_check.setChecked(True)
            self.risk_check.setEnabled(False)
            self.status.setText(str(exc))
            return False
        self.risk_check.setChecked(policy["risk_handoff"] is True)
        self.risk_words.setPlainText("\n".join(policy["risk_words"]))
        return True

    def load_timing(self):
        shop = self._current_shop()
        values = dict(DEFAULT_TIMING)
        if shop is not None:
            try:
                values = self.store.get(shop[0], shop[1])
            except ReceptionReplyTimingError:
                values = dict(DEFAULT_TIMING)
        self.enabled_check.setChecked(values["enabled"] is True)
        self.human_wait.setValue(int(values["human_wait_seconds"]))
        self.first_delay.setValue(int(values["first_reply_delay_seconds"]))
        self.followup_delay.setValue(int(values["followup_reply_delay_seconds"]))
        self.fallback_check.setChecked(values["timeout_fallback_enabled"] is True)
        self.fallback_seconds.setValue(int(values["timeout_fallback_seconds"]))
        self.fallback_text.setPlainText(values["fallback_text"])
        if shop is None:
            self.status.setText("未选择已核验店铺；节奏设置需要先选择店铺。")
        return True

    # ---- saving ----------------------------------------------------------
    def save(self):
        try:
            save_handoff_policy(risk_handoff=self.risk_check.isChecked(),
                                risk_words=[line.strip() for line in
                                            self.risk_words.toPlainText().splitlines() if line.strip()],
                                config_store=self.config_store)
        except AutoReplyPolicyError as exc:
            self.status.setText(str(exc))
            InfoBar.error("保存失败", "高风险转人工设置未确认写入，请检查后重试。",
                          position=InfoBarPosition.TOP, parent=self)
            return False
        shop = self._current_shop()
        if shop is None:
            self.status.setText("高风险转人工已保存；未选择店铺，节奏设置未改动。")
            InfoBar.warning("部分保存", "高风险转人工已保存；请先在上方选择店铺再保存节奏设置。",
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
        InfoBar.success("已保存", "高风险转人工与回复节奏已写入配置。",
                        position=InfoBarPosition.TOP, parent=self)
        return True
