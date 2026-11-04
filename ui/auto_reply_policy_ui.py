from PyQt6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QFormLayout, QScrollArea, QWidget
from qfluentwidgets import SubtitleLabel, CaptionLabel, CheckBox, PrimaryPushButton, InfoBar, InfoBarPosition
from core.auto_reply_policy import AutoReplyPolicyError, load_auto_reply_policy, save_auto_reply_policy


class AutoReplyPolicyUI(QFrame):
    def __init__(self, parent=None, *, config_store=None):
        super().__init__(parent)
        self.config_store = config_store
        self.setObjectName("自动回复策略")
        self.setStyleSheet("""
            QFrame#自动回复策略, QWidget#policy-content { background: #FFFFFF; color: #172D4D; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.settings_scroll = QScrollArea(self)
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("policy-content")
        self.settings_scroll.setWidget(content)
        outer.addWidget(self.settings_scroll, 1)
        root=QVBoxLayout(content); root.setContentsMargins(28,24,28,20); root.setSpacing(14)
        root.addWidget(SubtitleLabel("自动回复策略"))
        intro = CaptionLabel("全局自动回复范围；仅限制自动发送，不会自动启用任何店铺。")
        intro.setWordWrap(True)
        root.addWidget(intro)
        form=QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setVerticalSpacing(12)
        self.logistics=CheckBox("普通物流咨询"); self.logistics.setChecked(True); form.addRow("低风险白名单", self.logistics)
        self.presale=CheckBox("普通售前咨询"); self.presale.setChecked(True); form.addRow("", self.presale)
        self.goods=CheckBox("颜色、尺码、库存、材质"); self.goods.setChecked(True); form.addRow("", self.goods)
        # Kept for compatibility with callers; this was never a saved setting.
        self.high=CheckBox(self); self.high.setChecked(True); self.high.setEnabled(False); self.high.hide()
        self.risk_note = CaptionLabel("原生接待的风险消息符合发送条件时可能先回复，再尝试生成待复核记录；与转人工规则同时命中的处理仍待核查。")
        self.risk_note.setWordWrap(True)
        form.addRow("高风险提示", self.risk_note)
        root.addLayout(form)
        root.addStretch(1)
        self.status = CaptionLabel("")
        self.status.setWordWrap(True)
        footer = QVBoxLayout()
        footer.setContentsMargins(28, 8, 28, 12)
        footer.setSpacing(6)
        footer.addWidget(self.status)
        self.save_button=PrimaryPushButton("保存策略"); self.save_button.clicked.connect(self.save)
        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(self.save_button)
        footer.addLayout(actions)
        outer.addLayout(footer)
        self.load_policy()

    def load_policy(self):
        try:
            policy = load_auto_reply_policy(config_store=self.config_store)
        except AutoReplyPolicyError:
            for checkbox in (self.logistics, self.presale, self.goods):
                checkbox.setChecked(False)
            self.save_button.setEnabled(False)
            self.status.setText("自动回复范围配置读取失败，自动发送已阻断；请修复配置后重新打开此页。")
            return False
        for key in ("logistics", "presale", "goods"):
            getattr(self, key).setChecked(policy[key])
        self.save_button.setEnabled(True)
        self.status.setText("已读取全局范围；JVE 仅提供建议，关闭的分类不会自动发送。" if policy["configured"]
                            else "尚未保存全局范围；JVE 仅提供建议，保存后关闭的分类将禁止自动发送。")
        return True

    def save(self):
        try:
            save_auto_reply_policy(logistics=self.logistics.isChecked(), presale=self.presale.isChecked(),
                                   goods=self.goods.isChecked(), config_store=self.config_store)
        except AutoReplyPolicyError:
            self.status.setText("保存失败，未确认全局自动回复范围已更新；请检查配置后重试。")
            InfoBar.error("保存失败", "自动回复范围未确认写入配置，请检查后重试。", position=InfoBarPosition.TOP, parent=self)
            return False
        self.status.setText("全局范围已保存；不会自动启用任何店铺，其他发送条件仍须通过。")
        InfoBar.success("已保存", "全局自动回复范围已写入配置，店铺启用状态保持不变。", position=InfoBarPosition.TOP, parent=self)
        return True
