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
停用——与「已关联不代表已生效」语义一致）；取消勾选不删除已创建的
绑定行（安全边界：删除请前往回复策略列表，避免误删同名规则）。
店铺 / 商品策略 = 有 shop_id 或 goods_ids 的规则，只读展示。
"""
import uuid
from collections import Counter
from html import escape

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QScrollArea,
                             QVBoxLayout, QWidget)


DIALOG_TITLE = "自动回复策略"
ORDINARY_HEADER = "普通策略 · 勾选绑定"
ORDINARY_EMPTY = "暂无可选普通策略"
BOUND_HEADER = "店铺 / 商品策略 · 已关联"
BOUND_NOTE = ("以下策略已按店铺或通用范围关联，无需勾选。修改商品范围、"
              "启停或解绑，请前往「回复策略」。")
BOUND_EMPTY = "暂无适用于本店的店铺 / 商品策略"
FOOTER_NOTE = ("策略已关联不代表已生效：需开启店铺「自动回复」，启用策略，"
               "并满足商品、关键词等匹配条件。")
BIND_SAVED_NOTE = "已为 %d 条普通策略创建店铺绑定（默认停用，可在列表启用）。"


def split_ordinary_and_bound(rules, shop_id, platform):
    """把规则拆为普通策略与已关联策略（shop_id/platform 匹配判定）。

    普通 = 无 shop_id 且无商品限定；已关联 = 指定本店、指定其他店或
    通用平台范围（原程序语义：店铺 / 商品范围已关联，无需勾选）。
    返回 (ordinary, bound)：每项为 rule dict 原样。
    """
    ordinary, bound = [], []
    for rule in rules or []:
        if rule.get("shop_id") or rule.get("goods_ids"):
            bound.append(rule)
        elif str(rule.get("platform") or "all") == "all" or \
                str(rule.get("platform") or "") == str(platform or ""):
            ordinary.append(rule)
        else:
            bound.append(rule)
    return ordinary, bound


class ShopReplyStrategyDialog(QDialog):
    """店铺绑定策略对话框（原程序 420×520 结构 1:1）。"""

    def __init__(self, store, session, parent=None, *, scope_is_current=None):
        super().__init__(parent)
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
        self.created = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel(DIALOG_TITLE)
        title.setStyleSheet("font-size:16px;font-weight:600;color:#142235;border:none;")
        layout.addWidget(title)
        subtitle = QLabel(shop_name)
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
        self._ordinary_layout = QVBoxLayout(ordinary_host)
        self._ordinary_layout.setContentsMargins(0, 0, 0, 0)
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
        self._bound_layout = QVBoxLayout(bound_host)
        self._bound_layout.setContentsMargins(0, 0, 0, 0)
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
        self._save_status.hide()
        layout.addWidget(self._save_status)
        buttons = QHBoxLayout()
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

    def _bound_names(self, rules):
        return {
            str(rule.get("name") or "") for rule in rules
            if str(rule.get("shop_id") or "") == self._shop_id
            and str(rule.get("platform") or "all") in {"all", self._platform}
            and not rule.get("goods_ids")
        }

    def _fill_lists(self):
        rules = self._load_rules()
        if rules is None:
            self._show_save_status("策略读取失败，请重新打开后再试。")
            self._confirm_button.setEnabled(False)
            return
        ordinary, bound = split_ordinary_and_bound(rules, self._shop_id, self._platform)
        bound_shop_names = self._bound_names(rules)
        if ordinary:
            name_counts = Counter(str(rule.get("name") or "未命名策略") for rule in ordinary)
            for rule in ordinary:
                name = str(rule.get("name") or "未命名策略")
                if name_counts[name] > 1:
                    platform = str(rule.get("platform") or "all")
                    identifier = str(rule.get("id") or "")
                    label = f"{name} · {platform} · {identifier[-8:]}"
                    preview = str(rule.get("reply") or "")[:160]
                    hint = "<br/>本店已有同名绑定，请在回复策略中核对。" if name in bound_shop_names else ""
                    tooltip = f"<qt>{escape(name)}<br/>策略 ID：{escape(identifier)}<br/>{escape(preview)}{hint}</qt>"
                else:
                    label = name
                    tooltip = f"<qt>{escape(name)}</qt>"
                row = QCheckBox(label.replace("&", "&&"))
                row.setAccessibleName(label)
                row.setToolTip(tooltip)
                ambiguous = name_counts[name] > 1 and name in bound_shop_names
                row.setEnabled(not ambiguous)
                row.setChecked(name in bound_shop_names and not ambiguous)
                self._checkboxes.append((rule, row))
                self._ordinary_layout.addWidget(row)
        else:
            self._ordinary_layout.addWidget(self._ordinary_empty)
        if bound:
            for rule in bound:
                platform = str(rule.get("platform") or "all")
                shop = str(rule.get("shop_id") or "")
                if platform not in {"all", self._platform}:
                    scope = f"其他平台（{platform}）"
                elif shop:
                    scope = "本店" if shop == self._shop_id else "其他店铺"
                else:
                    scope = "通用"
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

    def _on_confirm(self):
        """为新勾选的普通策略创建默认停用的店铺绑定。"""
        rules = self._load_rules()
        if rules is None:
            self._show_save_status("无法重新读取策略，当前选择已保留，请重试。")
            return
        existing = self._bound_names(rules)
        selected = [
            rule for rule, checkbox in self._checkboxes
            if checkbox.isEnabled() and checkbox.isChecked() and rule.get("name") and str(rule["name"]) not in existing
        ]
        if len({str(rule["name"]) for rule in selected}) != len(selected):
            self._show_save_status("选中了同名策略，请核对并只保留其中一条后再保存。")
            return
        for rule in selected:
            current = [item for item in rules if item.get("id") == rule.get("id")]
            if not rule.get("id") or len(current) != 1 or current[0] != rule:
                self._show_save_status("所选源策略已变化，请重新打开并核对后再保存。")
                return
        for rule in selected:
            name = str(rule["name"])
            payload = {key: value for key, value in rule.items()
                       if key not in ("id",)}
            # 复制行必须生成新 id（同 id 会被 save_rule 判为替换原规则）
            payload["id"] = uuid.uuid4().hex
            payload["shop_id"] = self._shop_id
            payload["enabled"] = False
            payload["platform"] = self._platform or payload.get("platform") or "all"
            if self._scope_is_current is not None:
                try:
                    current_scope = self._scope_is_current() is True
                except Exception:
                    current_scope = False
                if not current_scope:
                    self._show_save_status("店铺身份已变化或无法核验，尚未处理的策略已暂停保存。")
                    return
            try:
                saved = self._store.save_rule(payload)
            except Exception:
                saved = False
            if not saved:
                self._show_save_status(
                    f"已确认保存 {self.created} 条。「{name}」的保存结果待核验，"
                    "后续条目暂未处理。重试会先重新读取现有绑定。")
                return
            self.created += 1
        self.accept()
