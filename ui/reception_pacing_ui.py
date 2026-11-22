"""Reply pacing and high-risk handoff preferences for native reception.

Two independent groups live here:

* high-risk signals (global): native reception can send an eligible reply and
  then attempt to record it for review. Interactions with other rules require
  verification; this setting does not perform a platform transfer.
* pacing (per shop scope): how long an automatic reply waits, and the shop's
  own sentence for a message that stayed unanswered past its timeout.

Both are fail-closed. A group that cannot be read keeps its conservative
behaviour and tells the operator instead of silently switching protection off.
"""
from html import escape
from PyQt6 import sip
from PyQt6.QtCore import Qt, QEvent, QSignalBlocker
from PyQt6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QComboBox,
                             QSpinBox, QPlainTextEdit, QScrollArea, QWidget, QLayout, QPushButton, QLabel, QSizePolicy, QMessageBox)
from qfluentwidgets import (SubtitleLabel, CaptionLabel, CheckBox, PrimaryPushButton,
                            InfoBar, InfoBarPosition)

from core.auto_reply_policy import AutoReplyPolicyError, load_handoff_policy, save_handoff_policy
from core.reception_reply_timing import (DEFAULT_TIMING, MAX_DELAY_SECONDS, MAX_FALLBACK_CHARS,
                                         MAX_HUMAN_WAIT_SECONDS, MAX_TIMEOUT_SECONDS,
                                         MIN_HUMAN_WAIT_SECONDS, MIN_TIMEOUT_SECONDS,
                                         ReceptionReplyTimingStore, ReceptionReplyTimingError)


def _literal_tooltip(text):
    """Display store names literally, including whitespace and HTML-like text."""
    return '<qt><span style="white-space: pre-wrap">' + escape(str(text), quote=True) + '</span></qt>'


def _known_handoff_before_write(exc):
    # Current service uses one exception type for validation, reading and
    # writing. Only its explicit pre-write messages can prove no write occurred.
    return str(exc) in {
        "高风险转人工开关必须为布尔值",
        "风险词最多200个，每个不超过50字",
        "高风险转人工配置不可读取或格式无效，已按转人工处理",
    }


def _known_timing_before_write(exc):
    message = str(exc)
    return (message in {
        "平台不受支持", "请提供已核验的官方店铺 ID", "回复节奏配置字段无效",
        "回复节奏开关必须是布尔值", "启用未答超时兜底时必须填写兜底回复",
        "回复节奏配置包含重复字段", "回复节奏配置读取失败，请保留原文件后检查",
        "回复节奏配置版本或格式无效", "回复节奏配置范围无效",
        f"兜底回复为空或超过{MAX_FALLBACK_CHARS}字",
    } or message in {
        f"人工优先等待必须是{MIN_HUMAN_WAIT_SECONDS}到{MAX_HUMAN_WAIT_SECONDS}的整数秒",
        f"首问延时必须是0到{MAX_DELAY_SECONDS}的整数秒",
        f"追问延时必须是0到{MAX_DELAY_SECONDS}的整数秒",
        f"未答超时必须是{MIN_TIMEOUT_SECONDS}到{MAX_TIMEOUT_SECONDS}的整数秒",
    })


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
    def __init__(self, parent=None, *, config_store=None, timing_store=None, shop_lister=None,
                 reception_host=None):
        super().__init__(parent)
        self.config_store = config_store
        self.store = timing_store if timing_store is not None else ReceptionReplyTimingStore()
        self.shop_lister = shop_lister
        self.reception_host = reception_host
        self._handoff_load_failed = False
        self._handoff_conflict = False
        self._handoff_baseline = None
        self._handoff_unverified = False
        self._timing_unverified = set()
        self._save_in_flight = False
        self._handoff_epoch = 0
        self._timing_load_failed = False
        self._timing_conflict = False
        self._loaded_scope = None
        self._timing_drafts = {}
        self._timing_baselines = {}
        self._timing_editor_baselines = {}
        self._timing_load_epoch = 0
        self._shop_source_epoch = 0
        self._shop_selection_epoch = 0
        self._shop_sources = set()
        self._shop_source_bindings = {}
        self._timing_binding_baselines = {}
        self._timing_binding_conflicts = set()
        self._shop_source_labels = {}
        self._shop_source_failed = False
        self._shop_refresh_active = False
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
            QComboBox, QSpinBox, QPlainTextEdit { background:#FFFFFF; color:#142235;
                border:1px solid #D7E3F0; border-radius:4px; padding:6px; }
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
        pacing_note = CaptionLabel("店铺来源包括知识库和接待历史绑定；历史绑定不代表当前登录，请在接待页核对。默认关闭，关闭时保持当前的即时回复行为。" if reception_host is not None else
                                   "店铺列表来自知识库，登录状态请在接待页核对。默认关闭，关闭时保持当前的即时回复行为。")
        pacing_note.setWordWrap(True)
        root.addWidget(pacing_note)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.shop_combo = QComboBox()
        self.shop_combo.setMaximumWidth(340)
        shop_controls = QWidget()
        shop_row = QHBoxLayout(shop_controls)
        shop_row.setContentsMargins(0, 0, 0, 0)
        shop_row.addWidget(self.shop_combo, 1)
        self.refresh_shops_button = QPushButton("刷新店铺")
        self.refresh_shops_button.setToolTip("重新读取店铺来源，不保存当前修改。")
        self.refresh_shops_button.clicked.connect(lambda: self._load_shops())
        shop_row.addWidget(self.refresh_shops_button)
        form.addRow("店铺", shop_controls)
        self.shop_source_status = CaptionLabel("")
        self.shop_source_status.setWordWrap(True)
        self.shop_source_status.hide()
        form.addRow("", self.shop_source_status)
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
        self.fallback_scope_note = CaptionLabel(
            "此配置只保存至所选店铺。关闭本项会停止未答超时兜底。"
            "生成失败时，接待仍可能使用默认确认语，请在平台会话中核对实际回复。"
        )
        self.fallback_scope_note.setWordWrap(True)
        form.addRow("", self.fallback_scope_note)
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

        self.timing_read_notice = CaptionLabel(
            "节奏配置读取异常时可能显示默认值，请先核对原配置；保存时会先提交全局高风险设置。")
        self.timing_read_notice.setObjectName("timingReadNotice")
        self.timing_read_notice.setWordWrap(True)
        self.timing_read_notice.setContentsMargins(24, 0, 24, 0)
        outer.addWidget(self.timing_read_notice)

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
        self._load_shops(initial=True)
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

    def showEvent(self, event):
        super().showEvent(event)
        # The main window constructs this page at startup; a shop can be
        # added before the first visit, so every visit needs a fresh read.
        self._load_shops()

    # ---- shops -----------------------------------------------------------
    def _set_shop_source_status(self, message):
        self.shop_source_status.setText(message)
        self.shop_source_status.setVisible(bool(message))

    @staticmethod
    def _valid_shop_id(value):
        return (isinstance(value, str) and 0 < len(value) <= 256 and value == value.strip()
                and value.casefold() not in {'0', '-1', 'unknown', 'none', 'null', 'unverified'}
                and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value))

    def _read_reception_bindings(self):
        """Read historical account bindings; never infer present login state."""
        host = self.reception_host
        if host is None:
            return {}, {}, {}
        if ((isinstance(host, QWidget) and sip.isdeleted(host))
                or getattr(host, '_disposed', False) is True
                or getattr(host, '_host_lock_failed', False) is True):
            raise RuntimeError('reception_host_unavailable')
        registry = getattr(host, 'registry', None)
        epochs = getattr(host, '_identity_epochs', None)
        if epochs is not None and not isinstance(epochs, dict):
            raise RuntimeError('invalid_identity_epochs')
        epochs_before = dict(epochs or {})
        rows = list(registry.list_sessions())
        if ((isinstance(host, QWidget) and sip.isdeleted(host))
                or getattr(host, '_disposed', False) is True
                or getattr(host, '_host_lock_failed', False) is True
                or getattr(host, 'registry', None) is not registry
                or getattr(host, '_identity_epochs', None) is not epochs):
            raise RuntimeError('reception_host_changed')
        bindings, names, generations, seen_sessions = {}, {}, {}, set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('invalid_reception_source')
            if row.get('identity_verified') is not True:
                continue
            platform = row.get('platform')
            if platform not in {'douyin', 'pinduoduo'}:
                continue
            shop_id, sid, user_id = row.get('shop_id'), row.get('session_id'), row.get('user_id')
            if (not self._valid_shop_id(shop_id) or shop_id.startswith('shop_')
                    or not all(isinstance(value, str) and value and value == value.strip()
                               for value in (sid, user_id)) or not self._valid_shop_id(user_id)
                    or user_id.startswith('shop_') or sid in seen_sessions):
                raise ValueError('invalid_reception_binding')
            seen_sessions.add(sid)
            scope = (platform, shop_id)
            identity_epoch = (epochs or {}).get(sid, 0)
            if (type(identity_epoch) is not int or identity_epoch < 0
                    or identity_epoch != epochs_before.get(sid, 0)):
                raise RuntimeError('reception_identity_changed')
            bindings.setdefault(scope, set()).add((sid, user_id))
            generations.setdefault(scope, set()).add((sid, identity_epoch))
            names.setdefault(scope, str(row.get('display_name') or shop_id))
        return ({scope: tuple(sorted(accounts)) for scope, accounts in bindings.items()}, names,
                {scope: tuple(sorted(values)) for scope, values in generations.items()})

    def _source_binding_for_save(self, shop, expected, selection_epoch, source_epoch, expected_epochs=None):
        """Recheck binding and transient identity generations during one save."""
        if self.reception_host is None:
            return ()
        try:
            bindings, _names, generations = self._read_reception_bindings()
        except Exception:
            if not sip.isdeleted(self):
                self._shop_source_failed = True
                self._set_shop_source_status('接待店铺来源读取失败，原列表和草稿仍保留；仅可保存高风险设置，请刷新后核对。')
                self._update_save_availability()
            return None
        if (sip.isdeleted(self) or self._current_shop() != shop
                or self._shop_selection_epoch != selection_epoch or self._shop_source_epoch != source_epoch):
            return None
        if bindings.get(shop, ()) != expected:
            self._timing_binding_conflicts.add(shop)
            self._shop_source_failed = True
            self._set_shop_source_status('店铺账号绑定已变化；草稿仍保留，请先刷新店铺来源并核对。')
            self.status.setText('店铺账号绑定已变化；草稿仍保留，请先刷新店铺来源并核对。')
            self._update_save_availability()
            return None
        current_epochs = generations.get(shop, ())
        if expected_epochs is not None and current_epochs != expected_epochs:
            self._shop_source_failed = True
            self._set_shop_source_status('保存期间店铺身份状态已变化；草稿仍保留，请刷新店铺来源后核对。')
            self._update_save_availability()
            return None
        return current_epochs

    def _load_shops(self, *, initial=False, allow_default=True):
        if self._shop_refresh_active:
            return False
        self._shop_refresh_active = True
        self._shop_source_epoch += 1
        epoch = self._shop_source_epoch
        selected = self._current_shop()
        selection_epoch = self._shop_selection_epoch
        old_label = self.shop_combo.currentText()
        try:
            lister = self.shop_lister
            if lister is None:
                from core.reception_reply_engine import list_shared_knowledge_sources
                lister = list_shared_knowledge_sources
            shops = list(lister())
            reception_bindings, reception_names, _generations = self._read_reception_bindings()
        except Exception:
            if not sip.isdeleted(self) and epoch == self._shop_source_epoch:
                self._shop_source_failed = True
                self._set_shop_source_status("店铺来源读取失败，原列表和草稿仍保留；仅可保存高风险设置，请刷新后核对。")
            self._shop_refresh_active = False
            if not sip.isdeleted(self):
                self._update_save_availability()
            return False
        try:
            if sip.isdeleted(self):
                return False
            # Treat an invalid row as an incomplete read rather than silently
            # presenting the remainder as the complete shop list.
            source_names, seen = {}, set()
            for shop in shops:
                if not isinstance(shop, dict):
                    raise ValueError("invalid_shop_source")
                platform = str(shop.get("platform") or "")
                shop_id = str(shop.get("shop_id") or "")
                if platform not in {"pinduoduo", "douyin"}:
                    continue
                if not self._valid_shop_id(shop_id):
                    raise ValueError("invalid_shop_source")
                scope = (platform, shop_id)
                if scope not in seen:
                    seen.add(scope)
                    source_names[scope] = str(shop.get("display_name") or shop_id)
            knowledge_scopes = set(seen)
            # Legacy knowledge rows may contain local placeholder identifiers.
            # Keep them visible, but when the host is connected do not treat
            # them as official scopes for a new pacing write.
            unverified_legacy = ({scope for scope in knowledge_scopes if scope[1].startswith('shop_')}
                                 if self.reception_host is not None else set())
            seen.update(reception_bindings)
            entries = []
            # Preserve knowledge-source order and append registry-only scopes.
            for scope in list(source_names) + [s for s in reception_bindings if s not in knowledge_scopes]:
                name = source_names.get(scope, reception_names.get(scope, scope[1]))
                if self.reception_host is None:
                    label = f"{name}（{scope[0]}）"
                else:
                    origins = ('知识库旧标识，待核对' if scope in unverified_legacy else
                               '知识库、接待历史绑定' if scope in knowledge_scopes and scope in reception_bindings else
                               '知识库' if scope in knowledge_scopes else '接待历史绑定')
                    label = f"{name}（{scope[0]} · {origins}）"
                entries.append((label, scope))
            if epoch != self._shop_source_epoch or selection_epoch != self._shop_selection_epoch:
                if epoch == self._shop_source_epoch:
                    self._shop_source_failed = True
                    self._set_shop_source_status("读取期间店铺选择已变化，请刷新店铺来源后核对；草稿仍保留。")
                return False
            self._shop_sources = seen - unverified_legacy
            self._shop_source_bindings = reception_bindings
            self._shop_source_failed = False
            for scope, baseline in self._timing_binding_baselines.items():
                if scope in seen and reception_bindings.get(scope, ()) != baseline:
                    self._timing_binding_conflicts.add(scope)
            missing = selected is not None and selected not in seen
            missing_label = self._shop_source_labels.get(selected, old_label)
            self._shop_source_labels.update((scope, label) for label, scope in entries)
            with QSignalBlocker(self.shop_combo):
                self.shop_combo.clear()
                if missing:
                    self.shop_combo.addItem(f"{missing_label}（来源已移除）", selected)
                    item = self.shop_combo.model().item(0)
                    if item is not None:
                        item.setEnabled(False)
                for label, scope in entries:
                    self.shop_combo.addItem(label, scope)
                    self.shop_combo.setItemData(self.shop_combo.count() - 1,
                                                _literal_tooltip(f"{label}\n店铺 ID：{scope[1]}"),
                                                Qt.ItemDataRole.ToolTipRole)
                    if scope in unverified_legacy:
                        item = self.shop_combo.model().item(self.shop_combo.count() - 1)
                        if item is not None:
                            item.setEnabled(False)
                # Qt's QVariant lookup does not reliably compare Python tuple
                # values; use the same explicit scope comparison as the UI.
                index = next((i for i in range(self.shop_combo.count())
                              if self.shop_combo.itemData(i) == selected), -1) if selected is not None else -1
                if index >= 0:
                    self.shop_combo.setCurrentIndex(index)
                elif selected is None and entries and allow_default:
                    self.shop_combo.setCurrentIndex(next((i for i in range(self.shop_combo.count())
                                                         if self.shop_combo.itemData(i) in self._shop_sources), -1))
                else:
                    self.shop_combo.setCurrentIndex(-1)
            self._update_shop_identity_hint()
            if missing:
                self._set_shop_source_status("当前店铺不在可用来源中，草稿仍保留；仅可保存高风险设置。")
            elif selected in unverified_legacy:
                self._set_shop_source_status("当前知识库旧标识尚未核对，草稿仍保留；仅可保存高风险设置。")
            elif not entries:
                self._set_shop_source_status("暂无可用店铺来源；可保存高风险设置。")
            elif selected in self._timing_binding_conflicts:
                self._set_shop_source_status("当前店铺账号绑定已变化；草稿仍保留，请核对后重读。")
            else:
                self._set_shop_source_status("")
            new_scope = self._current_shop()
            if new_scope != selected:
                self._shop_selection_epoch += 1
                self._capture_timing_draft()
                if not initial:
                    self.load_timing()
            return True
        except Exception:
            if not sip.isdeleted(self):
                self._shop_source_failed = True
                self._set_shop_source_status("店铺来源读取失败，原列表和草稿仍保留；仅可保存高风险设置，请刷新后核对。")
            return False
        finally:
            self._shop_refresh_active = False
            if not sip.isdeleted(self):
                self._update_save_availability()

    def _current_shop(self):
        data = self.shop_combo.currentData()
        return data if isinstance(data, tuple) and len(data) == 2 else None

    def begin_shop_navigation(self):
        """Hold saving while a caller verifies and displays a store route."""
        if (getattr(self, '_shop_route_token', None) is not None or self._save_in_flight
                or self._shop_refresh_active or getattr(self, '_shop_navigation_in_progress', False)):
            return None
        token = object()
        self._shop_route_token = token
        self._update_save_availability()
        return token

    def end_shop_navigation(self, token):
        if token is None or getattr(self, '_shop_route_token', None) is not token:
            return False
        self._shop_route_token = None
        if not sip.isdeleted(self):
            self._update_save_availability()
        return True

    def invalidate_shop_navigation(self, scope, selection_epoch):
        """Keep the still-owned selection locked if its route lost validity."""
        if (sip.isdeleted(self) or self._current_shop() != scope
                or self._shop_selection_epoch != selection_epoch):
            return False
        self._shop_source_failed = True
        self._shop_navigation_unresolved = True
        self._set_shop_source_status('目标店铺或页面状态未确认，请返回接待页重新打开本店兜底设置；草稿仍保留。')
        self._update_save_availability()
        return True

    def select_verified_shop(self, sid, binding, identity_epoch, context_guard):
        """Select an explicitly owned shop for navigation, without saving.

        The caller must keep its card/menu/navigation guard valid throughout
        this synchronous request and recheck it after displaying this page.
        A previous draft or unconfirmed write is never discarded here.
        """
        keys = ("session_id", "platform", "browser_engine", "profile_dir", "cache_dir",
                "created_at", "identity_verified", "verified_at", "shop_id", "user_id", "legacy_account")

        def guard_valid():
            try:
                return (not sip.isdeleted(self) and callable(context_guard)
                        and context_guard() is True and not sip.isdeleted(self))
            except Exception:
                return False

        def report(message):
            # A stale caller must not overwrite a newer navigation's status.
            if guard_valid():
                self._set_shop_source_status(message)

        if (getattr(self, '_shop_navigation_in_progress', False)
                or type(sid) is not str or not sid or type(binding) is not tuple or len(binding) != len(keys)
                or binding[0] != sid or binding[1] not in {'douyin', 'pinduoduo'}
                or binding[6] is not True or not self._valid_shop_id(binding[8])
                or binding[8].startswith('shop_') or not self._valid_shop_id(binding[9])
                or binding[9].startswith('shop_') or type(identity_epoch) is not int or identity_epoch < 0
                or not guard_valid()):
            report('目标店铺身份或页面状态不可核验，请重新选择店铺。')
            return False

        scope, user_id = (binding[1], binding[8]), binding[9]
        self._shop_navigation_in_progress = True
        self._update_save_availability()
        selection_epoch = None
        target_selected = False
        try:
            if not self._load_shops(allow_default=False) or not guard_valid():
                report('店铺来源不可核验，请刷新后重新选择；草稿仍保留。')
                return False

            def owned_target():
                try:
                    host = self.reception_host
                    if (host is None or getattr(host, '_disposed', False) is True
                            or getattr(host, '_host_lock_failed', False) is True
                            or sid in getattr(host, '_deleting_sessions', ())):
                        return False
                    epochs = getattr(host, '_identity_epochs', None)
                    registry = getattr(host, 'registry', None)
                    if epochs is not None and not isinstance(epochs, dict):
                        return False
                    before = (epochs or {}).get(sid, 0)
                    record = registry.get(sid)
                    if (type(record) is not dict or tuple(record.get(key) for key in keys) != binding
                            or before != identity_epoch):
                        return False
                    fresh, _names, generations = self._read_reception_bindings()
                    record_after = registry.get(sid)
                    return (fresh.get(scope) == self._shop_source_bindings.get(scope)
                            and (sid, user_id) in fresh.get(scope, ())
                            and (sid, identity_epoch) in generations.get(scope, ())
                            and type(record_after) is dict
                            and tuple(record_after.get(key) for key in keys) == binding
                            and getattr(host, 'registry', None) is registry
                            and getattr(host, '_identity_epochs', None) is epochs
                            and sid not in getattr(host, '_deleting_sessions', ())
                            and (getattr(host, '_identity_epochs', None) or {}).get(sid, 0) == identity_epoch
                            and guard_valid())
                except Exception:
                    return False

            if not owned_target():
                report('目标店铺绑定已变化或无法核验，请刷新后重新选择；草稿仍保留。')
                return False
            matches = [i for i in range(self.shop_combo.count()) if self.shop_combo.itemData(i) == scope]
            if (len(matches) != 1 or scope not in self._shop_sources
                    or not self.shop_combo.model().item(matches[0]).isEnabled() or not guard_valid()):
                report('目标店铺不在可用来源中，请刷新后重新选择；草稿仍保留。')
                return False
            index = matches[0]
            old_index = self.shop_combo.currentIndex()
            selection_epoch = self._shop_selection_epoch + (index != old_index)
            self.shop_combo.setCurrentIndex(index)
            if (index == old_index and self._loaded_scope == scope and self._timing_load_failed
                    and guard_valid()):
                # A previous failed read displayed defaults, not an editable
                # draft. Retry without capturing those defaults as a draft;
                # existing per-shop drafts and unconfirmed writes remain.
                self.load_timing(capture_current=False)
            target_selected = self._current_shop() == scope and self._shop_selection_epoch == selection_epoch
            if (not target_selected or self._loaded_scope != scope or self._timing_load_failed or not owned_target()
                    or self._shop_selection_epoch != selection_epoch or self._current_shop() != scope):
                if (target_selected and self._current_shop() == scope
                        and self._shop_selection_epoch == selection_epoch):
                    # Do not allow this stale selection to save until sources
                    # have been read again; preserve all drafts and warnings.
                    self._shop_source_failed = True
                    self._shop_navigation_unresolved = True
                    self._set_shop_source_status('目标店铺或配置读取未确认，请返回接待页重新打开本店兜底设置；草稿仍保留。')
                    self._update_save_availability()
                return False
            self._shop_navigation_unresolved = False
            return True
        except (RuntimeError, AttributeError, TypeError, ValueError):
            report('目标店铺选择失败，请刷新后重新选择；草稿仍保留。')
            return False
        finally:
            self._shop_navigation_in_progress = False
            if not sip.isdeleted(self):
                self._update_save_availability()

    def _update_shop_identity_hint(self):
        """Expose the exact selected scope without changing the selection."""
        label = self.shop_combo.currentText()
        scope = self._current_shop()
        description = f"{label}\n店铺 ID：{scope[1]}" if scope is not None else (label or "未选择店铺")
        self.shop_combo.setToolTip(_literal_tooltip(description))
        self.shop_combo.setAccessibleDescription(description)

    def _shop_changed(self):
        self._shop_selection_epoch += 1
        if (not getattr(self, '_shop_navigation_in_progress', False)
                and not self._shop_source_failed):
            self._shop_navigation_unresolved = False
        self._capture_timing_draft()
        self._update_shop_identity_hint()
        if not self._shop_source_failed:
            self._set_shop_source_status("")
        self.load_timing()

    # ---- loading ---------------------------------------------------------
    def load_settings(self):
        self.load_handoff()
        self.load_timing()

    def _discard_and_reload(self):
        if self._save_in_flight:
            return
        shop = self._current_shop()
        pending_handoff = self._handoff_unverified
        pending_timing = shop in self._timing_unverified
        if pending_handoff or pending_timing:
            # get() may return defaults on a corrupt timing file: only the
            # operator's explicit external review permits releasing this UI
            # lock, never the returned value alone.
            context = (shop, self._shop_selection_epoch, self._shop_source_epoch,
                       self._handoff_epoch, self._timing_load_epoch,
                       self.risk_check.isChecked(), self.risk_words.toPlainText(), self._timing_values())
            answer = QMessageBox.question(
                self, "核对未确认结果",
                "上次配置写入结果未确认。请先核对对应配置文件及接待状态。"
                "节奏配置读取可能回退默认值，重读本身不能证明文件可读。\n\n"
                "确认已核对，并放弃本页全局设置及当前店铺的草稿后重读？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if sip.isdeleted(self):
                return
            current = (self._current_shop(), self._shop_selection_epoch, self._shop_source_epoch,
                       self._handoff_epoch, self._timing_load_epoch,
                       self.risk_check.isChecked(), self.risk_words.toPlainText(), self._timing_values())
            if (answer != QMessageBox.StandardButton.Yes or current != context
                    or self._handoff_unverified != pending_handoff
                    or (shop in self._timing_unverified) != pending_timing):
                self.status.setText("未完成核对或页面已变化；原有草稿和待核验状态仍保留。")
                return
        self._capture_timing_draft()
        if not self.load_handoff(discard_unverified=pending_handoff or pending_timing):
            if not sip.isdeleted(self):
                self.status.setText("高风险设置读取失败，草稿仍保留；请检查后重新读取。")
            return
        if pending_handoff:
            self._handoff_unverified = False
        loaded = self.load_timing(discard=True)
        if sip.isdeleted(self):
            return
        if loaded and pending_timing and self._current_shop() == shop:
            self._timing_unverified.discard(shop)
        self._update_save_availability()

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
        if scope in self._timing_unverified or values != self._timing_editor_baselines.get(scope):
            self._timing_drafts[scope] = values
        else:
            self._timing_drafts.pop(scope, None)

    def load_handoff(self, *, discard_unverified=False):
        if self._handoff_unverified and not discard_unverified:
            self.status.setText("高风险设置写入结果待核验；草稿仍保留，请先核对配置和接待状态。")
            self._update_save_availability()
            return False
        self._handoff_epoch += 1
        epoch = self._handoff_epoch
        context = (self._current_shop(), self._shop_selection_epoch, self._shop_source_epoch,
                   self._timing_load_epoch, self.risk_check.isChecked(), self.risk_words.toPlainText(),
                   self._timing_values()) if discard_unverified else None
        try:
            policy = load_handoff_policy(config_store=self.config_store)
        except AutoReplyPolicyError as exc:
            if sip.isdeleted(self):
                return False
            if epoch != self._handoff_epoch:
                return False
            self._handoff_load_failed = True
            if self._handoff_baseline is None:
                self.risk_check.setChecked(True)
            self.risk_check.setEnabled(False)
            self.status.setText(str(exc))
            self._update_save_availability()
            return False
        if sip.isdeleted(self) or epoch != self._handoff_epoch:
            return False
        if context is not None and context != (self._current_shop(), self._shop_selection_epoch,
                self._shop_source_epoch, self._timing_load_epoch, self.risk_check.isChecked(),
                self.risk_words.toPlainText(), self._timing_values()):
            return False
        self._handoff_load_failed = False
        self._handoff_conflict = False
        self._handoff_baseline = dict(policy, risk_words=list(policy['risk_words']))
        self.risk_check.setEnabled(True)
        self.risk_check.setChecked(policy["risk_handoff"] is True)
        self.risk_words.setPlainText("\n".join(policy["risk_words"]))
        self._update_save_availability()
        return True

    def load_timing(self, discard=False, *, capture_current=True):
        shop = self._current_shop()
        context = (self._shop_selection_epoch, self._shop_source_epoch, self._loaded_scope,
                   self.risk_check.isChecked(), self.risk_words.toPlainText(), self._timing_values()) if discard else None
        if not discard and shop == self._loaded_scope and capture_current:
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
        if sip.isdeleted(self) or self._timing_load_epoch != epoch or self._current_shop() != shop:
            return False
        if context is not None and context != (self._shop_selection_epoch, self._shop_source_epoch,
                self._loaded_scope, self.risk_check.isChecked(), self.risk_words.toPlainText(),
                self._timing_values()):
            return False
        self._timing_load_failed = load_failed
        self._timing_conflict = False
        if shop is not None and not self._timing_load_failed:
            if discard:
                self._timing_drafts.pop(shop, None)
                self._timing_baselines.pop(shop, None)
                self._timing_editor_baselines.pop(shop, None)
                if not self._shop_source_failed and shop in self._shop_sources:
                    self._timing_binding_baselines[shop] = self._shop_source_bindings.get(shop, ())
                    self._timing_binding_conflicts.discard(shop)
                    if self.shop_source_status.text() == "当前店铺账号绑定已变化；草稿仍保留，请核对后重读。":
                        self._set_shop_source_status("")
            elif shop not in self._timing_binding_baselines and not self._shop_source_failed:
                self._timing_binding_baselines[shop] = self._shop_source_bindings.get(shop, ())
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
        if self._handoff_unverified:
            self.status.setText("高风险设置写入结果待核验；草稿仍保留，请先核对配置和接待状态。")
        elif shop in self._timing_unverified:
            self.status.setText("本店节奏设置写入结果待核验；草稿仍保留，请先核对配置和接待状态。")
        elif self._timing_load_failed:
            self.status.setText("店铺节奏设置读取失败，暂不能保存；请检查后重新读取。")
        elif shop in self._timing_binding_conflicts:
            self.status.setText("店铺账号绑定已变化；草稿仍保留，请核对后重读。")
        elif self._timing_conflict:
            self.status.setText("店铺节奏设置已在外部变化；草稿仍保留，请先复制草稿，再重读放弃修改。")
        elif self._handoff_load_failed:
            self.status.setText("高风险设置读取失败，暂不能保存；请检查后重新读取。")
        elif self._handoff_conflict:
            self.status.setText("高风险设置已在外部变化；草稿仍保留，请先复制草稿，再重读放弃修改。")
        elif shop is None:
            self.status.setText("未选择店铺；节奏设置需要先选择店铺。")
        else:
            self.status.clear()
        self._update_save_availability()
        return not self._timing_load_failed

    def _update_save_availability(self):
        timing_available = (not self._shop_source_failed and self._current_shop() in self._shop_sources)
        failed = (getattr(self, '_shop_navigation_unresolved', False)
                  or self._handoff_load_failed or self._handoff_conflict or self._handoff_unverified
                  or self._current_shop() in self._timing_unverified
                  or (timing_available and (self._timing_load_failed or self._timing_conflict
                                             or self._current_shop() in self._timing_binding_conflicts
                                             or self._current_shop() in self._timing_unverified)))
        self.save_button.setEnabled(not failed and not self._shop_refresh_active and not self._save_in_flight
                                    and not getattr(self, '_shop_navigation_in_progress', False)
                                    and getattr(self, '_shop_route_token', None) is None)
        self.save_button.setText("保存设置" if timing_available else "仅保存高风险设置")
        # With no loaded shop these fields would be unscoped; allowing edits
        # would silently discard them when the first source is selected.
        editing_scope = self._current_shop()
        timing_editable = (editing_scope is not None and editing_scope == self._loaded_scope
                           and not getattr(self, '_shop_navigation_in_progress', False)
                           and getattr(self, '_shop_route_token', None) is None)
        for control in (self.enabled_check, self.human_wait, self.first_delay, self.followup_delay,
                        self.fallback_check, self.fallback_seconds, self.fallback_text):
            control.setEnabled(timing_editable)
        self.reload_button.setVisible(failed)

    # ---- saving ----------------------------------------------------------
    def save(self):
        if (self._save_in_flight or getattr(self, '_shop_navigation_in_progress', False)
                or getattr(self, '_shop_navigation_unresolved', False)
                or getattr(self, '_shop_route_token', None) is not None):
            return False
        self._save_in_flight = True
        try:
            self._update_save_availability()
            return self._save()
        finally:
            self._save_in_flight = False
            if not sip.isdeleted(self):
                self._update_save_availability()

    def _save(self):
        if self._shop_refresh_active:
            self.status.setText("店铺来源正在刷新，请稍后再保存。")
            return False
        timing_available = not self._shop_source_failed and self._current_shop() in self._shop_sources
        if (self._handoff_load_failed or self._handoff_conflict or self._handoff_unverified
                or self._current_shop() in self._timing_unverified
                or (timing_available and (self._timing_load_failed or self._timing_conflict
                                           or self._current_shop() in self._timing_binding_conflicts
                                           or self._current_shop() in self._timing_unverified))):
            self.status.setText("配置读取失败或已发生变化，暂不能保存；请核对草稿后重新读取。")
            return False
        shop = self._current_shop()
        origin_label = self.shop_combo.currentText()
        epoch = self._timing_load_epoch
        source_epoch = self._shop_source_epoch
        selection_epoch = self._shop_selection_epoch
        expected_binding = self._timing_binding_baselines.get(shop, ())
        handoff_epoch = self._handoff_epoch
        payload = self._timing_values()
        risk_enabled = self.risk_check.isChecked()
        risk_words_raw = self.risk_words.toPlainText()
        source_epochs = ()
        if shop is not None and timing_available:
            source_epochs = self._source_binding_for_save(shop, expected_binding, selection_epoch, source_epoch)
            if source_epochs is None:
                return False
            self._capture_timing_draft()
            try:
                latest = self.store.get(shop[0], shop[1])
            except ReceptionReplyTimingError:
                if sip.isdeleted(self) or self._current_shop() != shop or self._timing_load_epoch != epoch:
                    return False
                self._timing_load_failed = True
                self.status.setText("店铺节奏设置读取失败，草稿已保留；请检查后重新读取。")
                self._update_save_availability()
                return False
            if (sip.isdeleted(self) or self._current_shop() != shop or self._shop_selection_epoch != selection_epoch or self._timing_load_epoch != epoch
                    or self._shop_source_epoch != source_epoch):
                if not sip.isdeleted(self):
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
            if sip.isdeleted(self) or self._handoff_epoch != handoff_epoch:
                return False
            self._handoff_load_failed = True
            self.status.setText("高风险设置读取失败，草稿已保留；请检查后重新读取。")
            self._update_save_availability()
            return False
        if (sip.isdeleted(self) or self._handoff_epoch != handoff_epoch or self._current_shop() != shop or self._shop_selection_epoch != selection_epoch
                or self._timing_load_epoch != epoch or self._shop_source_epoch != source_epoch):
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
            if not _known_handoff_before_write(exc):
                self._handoff_unverified = True
                if not sip.isdeleted(self):
                    self.status.setText("高风险设置写入结果待核验；店铺节奏未提交，请核对配置和接待状态，避免重复操作。")
            elif not sip.isdeleted(self):
                self.status.setText(str(exc))
            return False
        except Exception:
            self._handoff_unverified = True
            if not sip.isdeleted(self):
                self.status.setText("高风险设置写入结果待核验；店铺节奏未提交，请核对配置和接待状态，避免重复操作。")
            return False
        if sip.isdeleted(self):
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
        if (self._current_shop() != shop or self._shop_selection_epoch != selection_epoch or self._timing_load_epoch != epoch
                or self._shop_source_epoch != source_epoch):
            self.status.setText("高风险识别设置已保存；店铺已变化，节奏设置未改动。")
            return False
        if shop is None or not timing_available:
            self.status.setText("高风险识别设置已保存；店铺来源不可用或未选择，节奏设置未改动。")
            InfoBar.warning("部分保存", "高风险识别设置已保存；请先核对店铺来源再保存节奏设置。",
                            position=InfoBarPosition.TOP, parent=self)
            return False
        if self._source_binding_for_save(shop, expected_binding, selection_epoch, source_epoch, source_epochs) is None:
            if not sip.isdeleted(self):
                self.status.setText("高风险设置已保存；店铺绑定待核验，节奏设置未改动。")
            return False
        try:
            saved_values = self.store.save(shop[0], shop[1], payload)
        except ReceptionReplyTimingError as exc:
            if not _known_timing_before_write(exc):
                self._timing_unverified.add(shop)
                self._timing_drafts.setdefault(shop, dict(payload))
                if not sip.isdeleted(self):
                    if self._current_shop() == shop and self._loaded_scope == shop:
                        self._capture_timing_draft()
                    self.status.setText(f"高风险设置已保存；店铺 «{origin_label}» 节奏写入结果未确认、待核验，草稿保留。请核对配置和接待状态，避免重复操作。{exc}")
            elif not sip.isdeleted(self):
                self.status.setText(f"高风险识别设置已保存；店铺 «{origin_label}» 节奏设置未保存：{exc}")
            return False
        except Exception:
            self._timing_unverified.add(shop)
            if not sip.isdeleted(self):
                if self._current_shop() == shop and self._loaded_scope == shop:
                    self._capture_timing_draft()
                self._timing_drafts.setdefault(shop, dict(payload))
                self.status.setText(f"高风险设置已保存；店铺 «{origin_label}» 节奏写入结果待核验，草稿保留。请核对配置和接待状态，避免重复操作。")
            return False
        if sip.isdeleted(self):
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
