from PyQt6 import sip
from PyQt6.QtCore import QSignalBlocker, Qt
from PyQt6.QtWidgets import QBoxLayout, QFrame, QVBoxLayout, QHBoxLayout, QScrollArea, QWidget, QMessageBox
from qfluentwidgets import SubtitleLabel, StrongBodyLabel, CaptionLabel, CheckBox, PrimaryPushButton, PushButton
from core.auto_reply_policy import AutoReplyPolicyError, load_auto_reply_policy, save_auto_reply_policy
from ui.reception_visual import PALETTE


class AutoReplyPolicyUI(QFrame):
    def __init__(self, parent=None, *, config_store=None):
        super().__init__(parent)
        self.config_store = config_store
        self._baseline = None
        self._conflict_policy = None
        self._blocked = None
        self._busy = False
        self.setObjectName("自动回复策略")
        self.setStyleSheet(f"""
            QFrame#自动回复策略, QWidget#policy-content {{ background: {PALETTE['BgPrimary']}; }}
            QFrame#policy-categories, QFrame#policy-footer {{ background: {PALETTE['BgSecondary']}; }}
            QFrame#policy-categories {{ border: 1px solid {PALETTE['BorderColor']}; border-radius: 8px; }}
            QFrame#policy-footer {{ border-top: 1px solid {PALETTE['BorderColor']}; }}
            QLabel#policy-risk {{ color: {PALETTE['TextSecondary']}; }}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.settings_scroll = QScrollArea(self)
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setAccessibleName("全局回复范围")
        self.settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("policy-content")
        self.settings_scroll.setWidget(content)
        outer.addWidget(self.settings_scroll, 1)
        root = QVBoxLayout(content)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(14)
        root.addWidget(SubtitleLabel("回复范围"))
        self.scope_note = CaptionLabel(
            "这些开关适用于所有店铺。咨询命中多个分类时，各分类都需开启才能通过范围检查。"
            "未命中这些分类的咨询仍按其他接待规则判断。"
        )
        self.scope_note.setWordWrap(True)
        root.addWidget(self.scope_note)
        categories = QFrame(content)
        categories.setObjectName("policy-categories")
        form = QVBoxLayout(categories)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)
        form.addWidget(StrongBodyLabel("咨询分类"))
        self.logistics = CheckBox("普通物流咨询")
        self.presale = CheckBox("普通售前咨询")
        self.goods = CheckBox("颜色、尺码、库存、材质")
        self._fields = {"logistics": self.logistics, "presale": self.presale, "goods": self.goods}
        for checkbox in self._fields.values():
            form.addWidget(checkbox, 0)
            checkbox.toggled.connect(self._on_edit)
        self.saved_difference = CaptionLabel("")
        self.saved_difference.setWordWrap(True)
        self.saved_difference.hide()
        form.addWidget(self.saved_difference)
        root.addWidget(categories)
        # Kept for compatibility with callers; this was never a saved setting.
        self.high = CheckBox(self)
        self.high.setChecked(True)
        self.high.setEnabled(False)
        self.high.hide()
        self.risk_note = CaptionLabel(
            "命中全局转人工关键词时，不生成自动回复，留给人工处理。"
            "其他风险消息符合发送条件时可能先回复，再尝试生成待复核记录。"
        )
        self.risk_note.setWordWrap(True)
        self.risk_note.setObjectName("policy-risk")
        root.addWidget(StrongBodyLabel("高风险提示"))
        root.addWidget(self.risk_note)
        self.keyword_settings_button = PushButton("打开转人工关键词设置")
        root.addWidget(self.keyword_settings_button, alignment=Qt.AlignmentFlag.AlignLeft)
        root.addStretch(1)
        self.status = CaptionLabel("")
        self.status.setWordWrap(True)
        footer_panel = QFrame(self)
        footer_panel.setObjectName("policy-footer")
        footer = QVBoxLayout(footer_panel)
        footer.setContentsMargins(28, 8, 28, 12)
        footer.setSpacing(6)
        footer.addWidget(self.status)
        self.reload_button = PushButton("重新读取")
        self.reload_button.clicked.connect(self.reload_policy)
        self.save_button = PrimaryPushButton("保存范围")
        self.save_button.clicked.connect(self.save)
        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(self.reload_button)
        actions.addWidget(self.save_button)
        self._footer_actions = actions
        footer.addLayout(actions)
        outer.addWidget(footer_panel)
        self.load_policy()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        horizontal_width = (self.reload_button.sizeHint().width() + self.save_button.sizeHint().width()
                            + self._footer_actions.spacing() + 80)
        direction = (QBoxLayout.Direction.TopToBottom if event.size().width() < horizontal_width
                     else QBoxLayout.Direction.LeftToRight)
        if self._footer_actions.direction() != direction:
            self._footer_actions.setDirection(direction)

    def showEvent(self, event):
        super().showEvent(event)
        self.load_policy()

    def _form_values(self):
        return {name: checkbox.isChecked() for name, checkbox in self._fields.items()}

    def _has_draft(self):
        return self._baseline is not None and any(
            value != self._baseline[key] for key, value in self._form_values().items()
        )

    def _update_actions(self):
        loaded = self._baseline is not None
        differences = []
        for name, checkbox in self._fields.items():
            checkbox.setEnabled(loaded and not self._busy)
            if not loaded:
                checkbox.setAccessibleDescription("尚未读取已保存的范围。")
                continue
            saved = (self._conflict_policy or self._baseline)[name]
            saved_value = "开启" if saved else "关闭"
            if checkbox.isChecked() != saved:
                differences.append(f"{checkbox.text()}：{saved_value}")
                checkbox.setAccessibleDescription(f"当前选择待保存。核对值为{saved_value}。")
            else:
                checkbox.setAccessibleDescription("")
        if self._conflict_policy is not None:
            prefix = '本次读到的配置值'
        elif self._blocked:
            prefix = '上次核对值'
        elif loaded and self._baseline['configured']:
            prefix = '已读取的保存值'
        else:
            prefix = '默认值（尚未保存）'
        self.saved_difference.setText(prefix + ' · ' + '；'.join(differences) if differences else '')
        self.saved_difference.setVisible(bool(differences))
        retry_read = self._blocked == "read_failed"
        self.reload_button.setText("重新核对" if retry_read else "重新读取")
        reload_hint = ("再次核对已保存的全局范围，保留当前草稿。" if retry_read else
                       "读取已保存的全局回复范围。有未保存修改时会先询问。")
        self.reload_button.setToolTip(reload_hint)
        self.reload_button.setAccessibleDescription(reload_hint)
        self.reload_button.setEnabled(not self._busy)
        save_hint = "保存所有店铺共用的回复范围，并重新读取以核对结果。"
        if self._busy:
            save_hint = "正在处理配置，请稍候。"
        elif retry_read:
            save_hint = "请先重新核对已保存的范围，再保存修改。"
        elif self._blocked or not loaded:
            save_hint = "请先重新读取并核对当前保存的范围，再保存修改。"
        elif self._baseline["configured"] and not self._has_draft():
            save_hint = "当前范围与已保存设置一致。修改分类后可保存。"
        self.save_button.setToolTip(save_hint)
        self.save_button.setAccessibleDescription(save_hint)
        self.save_button.setEnabled(loaded and not self._busy and self._blocked is None
                                    and (not self._baseline["configured"] or self._has_draft()))
        footer_panel = self.status.parentWidget()
        footer_panel.updateGeometry()
        self.layout().activate()

    def _on_edit(self, *_):
        if self._busy or self._baseline is None:
            return
        if self._blocked is not None:
            self._update_actions()
            return
        if self._has_draft():
            self.status.setText("当前有未保存修改。接待继续使用已保存的范围。")
        elif self._baseline["configured"]:
            self.status.setText("已读取保存的全局范围。")
        else:
            self.status.setText("尚未保存全局范围。以上分类默认开启。")
        self._update_actions()

    def _read_saved_policy(self):
        try:
            return load_auto_reply_policy(config_store=self.config_store)
        except AutoReplyPolicyError:
            return None

    def _external_change(self, policy):
        self._conflict_policy = dict(policy)
        self._blocked = "changed"
        self.status.setText("其他操作已更新保存的范围。草稿仍保留，请核对后重新读取。")

    def load_policy(self, *, discard_draft=False):
        if self._busy or (self._blocked == "unverified" and not discard_draft):
            return False
        self._busy = True
        try:
            policy = self._read_saved_policy()
            if sip.isdeleted(self):
                return False
            if policy is None:
                self._conflict_policy = None
                if self._blocked == "unverified":
                    self.status.setText("写入结果仍待核验，重新读取失败。请检查配置文件。")
                else:
                    self._blocked = "read_failed"
                    self.status.setText("回复范围读取失败。请检查配置文件后重新核对。")
                return False
            has_draft = self._has_draft()
            if has_draft and not discard_draft and policy != self._baseline:
                self._external_change(policy)
                return False
            if discard_draft or not has_draft:
                for key, checkbox in self._fields.items():
                    with QSignalBlocker(checkbox):
                        checkbox.setChecked(policy[key])
            self._baseline = dict(policy)
            self._conflict_policy = None
            self._blocked = None
        finally:
            self._busy = False
            if not sip.isdeleted(self):
                self._update_actions()
        if sip.isdeleted(self):
            return False
        self._on_edit()
        return True

    def reload_policy(self):
        if self._busy:
            return False
        if self._blocked == "read_failed":
            return self.load_policy()
        if self._has_draft():
            before = (self._baseline, self._form_values(), self._blocked, self._conflict_policy)
            choice = QMessageBox.question(
                self, "重新读取回复范围", "重新读取会用已保存的范围替换当前草稿。继续读取吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            )
            if (choice != QMessageBox.StandardButton.Yes or sip.isdeleted(self)
                    or before != (self._baseline, self._form_values(), self._blocked, self._conflict_policy)):
                return False
        return self.load_policy(discard_draft=True)

    def save(self):
        if self._busy or self._blocked is not None or self._baseline is None:
            return False
        baseline = self._baseline
        draft = self._form_values()
        expected = dict(baseline, configured=True, **draft)
        self._busy = True
        try:
            self._update_actions()
            current = self._read_saved_policy()
            if sip.isdeleted(self):
                return False
            if current is None:
                self._blocked = "read_failed"
                self.status.setText("保存前读取失败。草稿仍保留，请检查配置后重新核对。")
                return False
            if current != baseline:
                self._external_change(current)
                return False
            if draft != self._form_values():
                self.status.setText("草稿在核对期间已变化，请再次保存当前修改。")
                return False
            if expected == baseline:
                return True

            write_failed = False
            try:
                save_auto_reply_policy(**draft, config_store=self.config_store)
            except AutoReplyPolicyError:
                write_failed = True
            if sip.isdeleted(self):
                return False
            saved = self._read_saved_policy()
            if sip.isdeleted(self):
                return False
            if saved == expected:
                self._baseline = dict(saved)
                self.status.setText("本次提交已写入，后续修改待保存。" if self._has_draft()
                                    else "全局回复范围已保存并核对。")
                return True
            if write_failed and saved == baseline:
                message = "保存失败。已读回原范围，草稿可继续编辑并重试。"
            else:
                self._blocked = "unverified"
                message = "保存结果待核验。草稿仍保留，请重新读取当前保存的范围。"
            self.status.setText(message)
            return False
        finally:
            self._busy = False
            if not sip.isdeleted(self):
                self._update_actions()
