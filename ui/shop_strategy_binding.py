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

    def __init__(self, store, session, parent=None):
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
        self._bound_by_ordinary = {}   # name -> 绑定行存在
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
        bound_note.setStyleSheet("font-size:11px;color:#66758A;border:none;")
        layout.addWidget(bound_note)
        bound_scroll = QScrollArea()
        bound_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        bound_scroll.setWidgetResizable(True)
        bound_host = QWidget()
        self._bound_layout = QVBoxLayout(bound_host)
        self._bound_layout.setContentsMargins(0, 0, 0, 0)
        self._bound_layout.setSpacing(4)
        bound_scroll.setWidget(bound_host)
        layout.addWidget(bound_scroll, 3)
        self._bound_empty = QLabel(BOUND_EMPTY)
        self._bound_empty.setStyleSheet("font-size:12px;color:#9AA5B1;border:none;")

        footer = QLabel(FOOTER_NOTE)
        footer.setWordWrap(True)
        footer.setStyleSheet("font-size:11px;color:#B25E02;border:none;")
        layout.addWidget(footer)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_button = QPushButton("取消")
        cancel_button.setFixedHeight(36)
        cancel_button.clicked.connect(self.reject)
        ok_button = QPushButton("确定")
        ok_button.setFixedHeight(36)
        ok_button.setDefault(True)
        ok_button.clicked.connect(self._on_confirm)
        buttons.addWidget(cancel_button)
        buttons.addWidget(ok_button)
        layout.addLayout(buttons)

        self._fill_lists()

    # ---- data ------------------------------------------------------------

    def _load_rules(self):
        try:
            return list(self._store.list_rules())
        except Exception:
            return []

    def _fill_lists(self):
        rules = self._load_rules()
        ordinary, bound = split_ordinary_and_bound(rules, self._shop_id, self._platform)
        bound_shop_names = {str(r.get("name")) for r in rules
                            if str(r.get("shop_id") or "") == self._shop_id}
        if ordinary:
            for rule in ordinary:
                row = QCheckBox(str(rule.get("name") or "未命名策略"))
                checked = str(rule.get("name")) in bound_shop_names
                row.setChecked(checked)
                self._checkboxes.append((rule, row))
                self._ordinary_layout.addWidget(row)
        else:
            self._ordinary_layout.addWidget(self._ordinary_empty)
        if bound:
            for rule in bound:
                row = QLabel("%s · %s%s" % (
                    rule.get("name") or "未命名策略",
                    "本店" if str(rule.get("shop_id") or "") == self._shop_id else
                    ("通用" if not rule.get("shop_id") else "其他店铺"),
                    "（已启用）" if rule.get("enabled") is True else "（未启用）"))
                row.setWordWrap(True)
                row.setStyleSheet("font-size:12px;color:#142235;border:none;")
                self._bound_layout.addWidget(row)
        else:
            self._bound_layout.addWidget(self._bound_empty)

    def _on_confirm(self):
        """保存：新勾选的普通策略创建店铺绑定行（enabled 沿用原规则，
        与导入语义一致默认停用——绑定不等于生效）。"""
        rules = self._load_rules()
        existing = {(str(r.get("name")), str(r.get("shop_id") or "")) for r in rules}
        created = 0
        for rule, checkbox in self._checkboxes:
            name = str(rule.get("name") or "")
            if not checkbox.isChecked() or not name:
                continue
            if (name, self._shop_id) in existing:
                continue
            payload = {key: value for key, value in rule.items()
                       if key not in ("id",)}
            # 复制行必须生成新 id（同 id 会被 save_rule 判为替换原规则）
            payload["id"] = uuid.uuid4().hex
            payload["shop_id"] = self._shop_id
            payload["platform"] = self._platform or payload.get("platform") or "all"
            try:
                if self._store.save_rule(payload):
                    created += 1
            except Exception:
                continue
        self.created = created
        self.accept()
