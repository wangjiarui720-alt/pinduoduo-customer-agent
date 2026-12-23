# -*- coding: utf-8 -*-
"""店铺绑定策略对话框（OneDesk 1:1 ShopReplyStrategyDialogWindow）。

原程序结构（views__dialogs__shopreplystrategydialogwindow.baml.json，
420×520 无边框圆角窗）：
- 标题「自动回复策略」+ 副标题
- 区块一「普通策略 · 勾选绑定」（空态「暂无可选普通策略」），行 =
  CheckBox(IsSelected) + DisplayName
- 区块二「店铺 / 商品策略 · 已关联」+ 说明（无需勾选，修改请前往
  「回复策略」），行只读 = Name / ScopeDescription / StatusText
  （空态「暂无适用于本店的店铺 / 商品策略」）
- 底部提示「策略已关联不代表已生效：需开启店铺「自动回复」，启用
  策略，并满足商品、关键词等匹配条件。」
- 取消 / 确定

本项目数据模型映射：普通策略 = 无 shop_id 且无 goods_ids 的规则；
勾选保存 = 复制该规则为店铺绑定行（shop_id=本店，enabled 沿用默认
停用）。本店同内容规则显示为只读，同名冲突需在回复策略列表核对。
店铺 / 商品策略仅列出当前店铺和平台适用的规则。
"""
import uuid
from collections import Counter
from copy import deepcopy
from html import escape

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QSizePolicy, QStyle, QStyleOptionButton,
                             QVBoxLayout, QWidget)
from core.embedded_sessions import PLATFORMS
from ui.theme import TOKENS


DIALOG_TITLE = "自动回复策略"
ORDINARY_HEADER = "普通策略 · 勾选绑定"
ORDINARY_EMPTY = "暂无可选普通策略"
BOUND_HEADER = "店铺 / 商品策略 · 已关联"
BOUND_NOTE = ("这里只显示本店规则和适用于本店的通用商品规则。"
              "修改范围、启停或删除请前往「回复策略」。")
BOUND_EMPTY = "暂无适用于本店的店铺 / 商品策略"
FOOTER_NOTE = ("策略已关联不代表已生效：需开启店铺「自动回复」，启用策略，"
               "并满足商品、关键词等匹配条件。")
BIND_SAVED_NOTE = "已为 %d 条普通策略创建店铺绑定（默认停用，可在列表启用）。"


def split_ordinary_and_bound(rules, shop_id, platform):
    """List copyable rules and scoped rules applicable to this shop."""
    shop_id = str(shop_id or "")
    platform = str(platform or "")
    ordinary, bound = [], []
    for rule in rules or []:
        rule_shop = str(rule.get("shop_id") or "")
        if (str(rule.get("platform") or "all") not in {"all", platform}
                or (rule_shop and rule_shop != shop_id)):
            continue
        if rule_shop or rule.get("goods_ids"):
            bound.append(rule)
        else:
            ordinary.append(rule)
    return ordinary, bound


def _matches_shop_copy(source, candidates):
    """Check current content while allowing independent activation and scope."""
    if len(candidates) != 1:
        return False
    saved = candidates[0]
    return dict(source, id=saved["id"], shop_id=saved["shop_id"],
                platform=saved["platform"], enabled=saved["enabled"]) == saved


class _StrategyBindingCheckBox(QCheckBox):
    def __init__(self, label):
        super().__init__(label.replace("&", "&&"))
        self._full_label = label
        self.setAccessibleName(label)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_label()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, "_full_label"):
            self._fit_label()

    def _fit_label(self):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        text_rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, option, self)
        label = self.fontMetrics().elidedText(
            self._full_label, Qt.TextElideMode.ElideMiddle, text_rect.width())
        paint_text = label.replace("&", "&&")
        if self.text() != paint_text:
            self.setText(paint_text)


class ShopReplyStrategyDialog(QDialog):
    """店铺绑定策略对话框（原程序 420×520 结构 1:1）。"""

    def __init__(self, store, session, parent=None, *, scope_is_current=None):
        super().__init__(parent)
        self.setObjectName("shopStrategyBindingDialog")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            QDialog#shopStrategyBindingDialog {{
                background-color: {TOKENS.mist};
                color: {TOKENS.text};
            }}
            QWidget#strategyBindingChoices, QWidget#strategyBindingDetails {{
                background-color: {TOKENS.panel};
            }}
            QDialog#shopStrategyBindingDialog QCheckBox:disabled {{
                color: {TOKENS.muted};
            }}
        """)
        self.setWindowTitle(DIALOG_TITLE)
        self.setModal(True)
        self.resize(420, 520)
        self._store = store
        self._session = dict(session or {})
        shop_name = str(self._session.get("display_name") or "所选店铺")
        self._shop_id = str(self._session.get("shop_id") or "")
        self._platform = str(self._session.get("platform") or "")
        self._checkboxes = []          # (rule, QCheckBox)
        self._scope_is_current = scope_is_current
        self._initial_read_complete = False
        self._saving = False
        self._pending_binding = None
        self.created = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel(DIALOG_TITLE)
        title.setStyleSheet("font-size:16px;font-weight:600;color:#142235;border:none;")
        layout.addWidget(title)
        subtitle = QLabel()
        subtitle.setObjectName("strategyBindingDestination")
        subtitle.setTextFormat(Qt.TextFormat.PlainText)
        platform_name = PLATFORMS.get(self._platform, {}).get("name", self._platform or "未知平台")
        visible_id = f"店铺 ID {self._shop_id or '未提供'}"
        if len(self._shop_id) > 8:
            visible_id = f"店铺 ID 末 {self._shop_id[-8:]}"
        subtitle.setText(f"{platform_name} · {shop_name} · {visible_id}")
        destination = f"{platform_name} · {shop_name} · 店铺 ID {self._shop_id or '未提供'}"
        subtitle.setAccessibleDescription(destination)
        subtitle.setToolTip(f"<qt>{escape(destination)}</qt>")
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("font-size:12px;color:#66758A;border:none;")
        layout.addWidget(subtitle)

        # 区块一：普通策略 · 勾选绑定
        ordinary_header = QLabel(ORDINARY_HEADER)
        ordinary_header.setStyleSheet("font-size:13px;font-weight:600;color:#142235;border:none;")
        layout.addWidget(ordinary_header)
        ordinary_scroll = QScrollArea()
        ordinary_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        ordinary_scroll.setWidgetResizable(True)
        ordinary_host = QWidget()
        ordinary_host.setObjectName("strategyBindingChoices")
        ordinary_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._ordinary_layout = QVBoxLayout(ordinary_host)
        self._ordinary_layout.setContentsMargins(10, 8, 10, 8)
        self._ordinary_layout.setSpacing(4)
        self._ordinary_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        ordinary_scroll.setWidget(ordinary_host)
        layout.addWidget(ordinary_scroll, 3)
        self._ordinary_empty = QLabel(ORDINARY_EMPTY)
        self._ordinary_empty.setStyleSheet("font-size:12px;color:#9AA5B1;border:none;")

        # 区块二：店铺 / 商品策略 · 已关联（只读）
        bound_header = QLabel(BOUND_HEADER)
        bound_header.setStyleSheet("font-size:13px;font-weight:600;color:#142235;border:none;")
        layout.addWidget(bound_header)
        bound_note = QLabel(BOUND_NOTE)
        bound_note.setWordWrap(True)
        bound_note.setStyleSheet("font-size:12px;color:#66758A;border:none;")
        layout.addWidget(bound_note)
        bound_scroll = QScrollArea()
        bound_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        bound_scroll.setWidgetResizable(True)
        bound_host = QWidget()
        bound_host.setObjectName("strategyBindingDetails")
        bound_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._bound_layout = QVBoxLayout(bound_host)
        self._bound_layout.setContentsMargins(10, 8, 10, 8)
        self._bound_layout.setSpacing(4)
        self._bound_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        bound_scroll.setWidget(bound_host)
        layout.addWidget(bound_scroll, 3)
        self._bound_empty = QLabel(BOUND_EMPTY)
        self._bound_empty.setStyleSheet("font-size:12px;color:#9AA5B1;border:none;")

        footer = QLabel(FOOTER_NOTE)
        footer.setWordWrap(True)
        footer.setStyleSheet("font-size:12px;color:#B87916;border:none;")
        layout.addWidget(footer)

        self._save_status = QLabel()
        self._save_status.setTextFormat(Qt.TextFormat.PlainText)
        self._save_status.setWordWrap(True)
        self._save_status.setStyleSheet(f"color:{TOKENS.danger};")
        self._save_status.hide()
        layout.addWidget(self._save_status)
        buttons = QHBoxLayout()
        self._retry_button = QPushButton("重新读取")
        self._retry_button.setAccessibleName("重新读取本店可用策略")
        self._retry_button.setFixedHeight(36)
        self._retry_button.clicked.connect(self._retry_initial_read)
        self._retry_button.hide()
        buttons.addWidget(self._retry_button)
        buttons.addStretch(1)
        cancel_button = QPushButton("取消")
        cancel_button.setFixedHeight(36)
        cancel_button.clicked.connect(self.reject)
        ok_button = QPushButton("确定")
        ok_button.setFixedHeight(36)
        self._confirm_button = ok_button
        ok_button.setDefault(True)
        ok_button.clicked.connect(self._on_confirm)
        buttons.addWidget(cancel_button)
        buttons.addWidget(ok_button)
        layout.addLayout(buttons)

        self._fill_lists()

    # ---- data ------------------------------------------------------------

    def _load_rules(self):
        try:
            rules = list(self._store.list_rules())
        except Exception:
            return None
        return rules if all(isinstance(rule, dict) for rule in rules) else None

    def _show_save_status(self, message):
        self._save_status.setText(message)
        self._save_status.show()

    @property
    def binding_notice(self):
        return self._save_status.text()

    def _shop_wide_bindings(self, rules):
        by_name = {}
        for rule in rules:
            if (rule.get("shop_id") == self._shop_id and rule.get("platform") == self._platform
                    and not rule.get("goods_ids")):
                by_name.setdefault(rule["name"], []).append(rule)
        return by_name

    def _fill_lists(self):
        rules = self._load_rules()
        if rules is None:
            self._show_save_status("策略读取失败，请重新读取本店可用策略。")
            self._confirm_button.setEnabled(False)
            self._retry_button.show()
            return
        self._initial_read_complete = True
        self._retry_button.hide()
        self._save_status.clear()
        self._save_status.hide()
        self._confirm_button.setEnabled(True)
        ordinary, bound = split_ordinary_and_bound(rules, self._shop_id, self._platform)
        bindings = self._shop_wide_bindings(rules)
        if ordinary:
            name_counts = Counter(str(rule.get("name") or "未命名策略") for rule in ordinary)
            for rule in ordinary:
                name = str(rule.get("name") or "未命名策略")
                if name_counts[name] > 1:
                    platform = str(rule.get("platform") or "all")
                    identifier = str(rule.get("id") or "")
                    label = f"{name} · {platform} · {identifier[-8:]}"
                    preview = str(rule.get("reply") or "")[:160]
                    tooltip = f"{escape(name)}<br/>策略 ID：{escape(identifier)}<br/>{escape(preview)}"
                else:
                    label = name
                    tooltip = escape(name)
                same_name = bindings.get(name, ())
                matched = name_counts[name] == 1 and _matches_shop_copy(rule, same_name)
                if same_name:
                    if matched:
                        label += "（本店已有）"
                        tooltip += "<br/>本店已有同内容规则，可在「回复策略」中管理。"
                    else:
                        label += "（同名待核对）"
                        tooltip += "<br/>本店已有同名规则，请在「回复策略」中核对。"
                row = _StrategyBindingCheckBox(label)
                row.setToolTip(f"<qt>{tooltip}</qt>")
                row.setEnabled(not same_name)
                row.setChecked(matched)
                self._checkboxes.append((rule, row))
                self._ordinary_layout.addWidget(row)
        else:
            self._ordinary_layout.addWidget(self._ordinary_empty)
        if bound:
            for rule in bound:
                scope = "本店" if rule.get("shop_id") else "通用"
                goods = rule.get("goods_ids")
                goods_scope = "不限定商品"
                if goods:
                    goods_scope = f"指定 {len(goods)} 项商品" if isinstance(goods, (list, tuple)) else "指定商品"
                enabled = "已启用" if rule.get("enabled") is True else "未启用"
                row = QLabel()
                row.setTextFormat(Qt.TextFormat.PlainText)
                row.setText(f"{rule.get('name') or '未命名策略'} · {scope} · {goods_scope}（{enabled}）")
                row.setWordWrap(True)
                row.setStyleSheet("font-size:12px;color:#142235;border:none;")
                self._bound_layout.addWidget(row)
        else:
            self._bound_layout.addWidget(self._bound_empty)

    def _retry_initial_read(self):
        if self._initial_read_complete:
            return
        if not self._current_shop_scope():
            self._show_save_status("店铺身份已变化或无法核验，请重新选择该店铺。")
            return
        self._fill_lists()

    def _current_shop_scope(self):
        try:
            return self._scope_is_current is None or self._scope_is_current() is True
        except Exception:
            return False

    @staticmethod
    def _source_still_current(rules, rule):
        rule_id = rule.get("id")
        return bool(rule_id) and [row for row in rules if row.get("id") == rule_id] == [rule]

    def _verify_pending_binding(self, rules):
        pending = self._pending_binding
        if pending is None:
            return True
        if rules is not None:
            matches = [row for row in rules if row.get("id") == pending["id"]]
            if matches == [pending]:
                self.created += 1
                self._pending_binding = None
                return True
            if not matches:
                self._pending_binding = None
                return True
        self._show_save_status(
            f"已核验 {self.created} 条。「{pending['name']}」的保存结果待核验。"
            "后续条目已暂停，重试将先核对这条绑定。")
        return False

    def _on_confirm(self):
        if self._saving or not self._initial_read_complete:
            return
        self._saving = True
        try:
            self._save_selected_bindings()
        finally:
            self._saving = False

    def _save_selected_bindings(self):
        """Create disabled copies and verify each persisted rule by its new ID."""
        rules = self._load_rules()
        if not self._verify_pending_binding(rules):
            return
        if rules is None:
            self._show_save_status("无法重新读取策略，当前选择已保留，请重试。")
            return
        selected = [
            rule for rule, checkbox in self._checkboxes
            if checkbox.isEnabled() and checkbox.isChecked() and rule.get("name")
        ]
        if len({str(rule["name"]) for rule in selected}) != len(selected):
            self._show_save_status("选中了同名策略，请核对并只保留其中一条后再保存。")
            return
        if any(not self._source_still_current(rules, rule) for rule in selected):
            self._show_save_status("所选源策略已变化，请重新打开并核对后再保存。")
            return
        bindings = self._shop_wide_bindings(rules)
        for rule in selected:
            name = rule["name"]
            if name in bindings and not _matches_shop_copy(rule, bindings[name]):
                self._show_save_status(f"本店新增或修改了同名规则「{name}」。选择已保留，请重新打开并核对。")
                return
        matched_existing = False
        for rule in selected:
            name = str(rule["name"])
            if not self._current_shop_scope():
                self._show_save_status(f"已核验 {self.created} 条。店铺身份已变化或无法核验，后续绑定已暂停。")
                return
            if not self._source_still_current(rules, rule):
                self._show_save_status(f"已核验 {self.created} 条。「{name}」的源策略已变化，请重新打开并核对。")
                return
            same_name = bindings.get(name, ())
            if same_name:
                if not _matches_shop_copy(rule, same_name):
                    self._show_save_status(f"已核验 {self.created} 条。本店同名规则「{name}」已变化，请重新核对。")
                    return
                matched_existing = True
                continue
            payload = dict(rule, id=uuid.uuid4().hex, shop_id=self._shop_id, enabled=False,
                           platform=self._platform or rule.get("platform") or "all")
            self._pending_binding = deepcopy(payload)
            confirmed_before = self.created
            try:
                self._store.save_rule(payload)
            except Exception:
                # The result can be lost after writing. The fresh record is the proof.
                pass
            rules = self._load_rules()
            if not self._verify_pending_binding(rules):
                return
            if self.created == confirmed_before:
                self._show_save_status(
                    f"已核验 {self.created} 条。未查到「{name}」的新绑定，当前选择已保留。")
                return
            bindings = self._shop_wide_bindings(rules)
        if not self._current_shop_scope():
            self._show_save_status(f"已核验原店铺的 {self.created} 条绑定。店铺身份已变化，请重新选择。")
            return
        if matched_existing:
            self._save_status.setText(f"已核验 {self.created} 条新绑定，并核对了本店已有的同内容规则。")
        else:
            self._save_status.clear()
            self._save_status.hide()
        self.accept()
