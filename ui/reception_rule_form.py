"""人工复核沉淀为回复规则。

复核队列（含糊/无法直接回答）和风险复核（已发出的高风险回复）都缺一条
"把人工确认过的答案变成规则"的路：人工填了一百遍同样的回复，下一轮买家问
同样的问题，系统还是调一次 LLM 现场重编——慢、贵、每次措辞还不一样。

这张表单把人工答案直接写进 ReceptionReplyStrategyStore，并允许选择
"命中后直接发送"，让确定性的问题从此不再经过模型。
"""
from __future__ import annotations

import re
import time
import uuid

from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel,
                             QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)

from core.reception_reply_strategies import (ReceptionReplyStrategyError,
                                             ReceptionReplyStrategyStore)
from ui.theme import TOKENS

# 规则平台只支持这三类；淘宝/天猫的聊天页还接不进来，规则落 all 也不合适，
# 所以遇到不支持的平台一律降级成 all，交给人自己再改。
SUPPORTED = ("pinduoduo", "douyin")


def suggest_keywords(text):
    """从买家原话切出候选关键词，交给人改，不替人决定。"""
    segments = [s for s in re.split(r"[\s，。！？,.!?；;：:、]+", str(text or ""))
                if 2 <= len(s) <= 8]
    return segments[:5] or [str(text or "")[:8]]


def _safe_platform(platform):
    return platform if platform in SUPPORTED else "all"


def _safe_shop_id(shop_id, platform):
    """official_id_present 不接受 shop_ 前缀的本地 ID，这里提前挡掉。"""
    text = str(shop_id or "").strip()
    if not text or platform == "all" or text.startswith("shop_"):
        return ""
    return text[:256]


def build_rule(*, question, reply, platform="", shop_id="", direct_reply=True,
               keywords=None, scope="platform"):
    """组装一条待保存的规则；keywords 为空时用买家原话的候选词。"""
    plat = _safe_platform(platform)
    terms = [str(word).strip() for word in (keywords or []) if str(word).strip()]
    if not terms:
        terms = suggest_keywords(question)
    return {
        "id": uuid.uuid4().hex,
        "name": f"复核沉淀 {time.strftime('%m%d %H:%M')}",
        "enabled": True,
        "platform": plat,
        "shop_id": _safe_shop_id(shop_id, plat) if scope == "shop" else "",
        "keywords": terms,
        "excluded_keywords": [],
        "priority": 0,
        "reply": str(reply or "").strip(),
        "direct_reply": bool(direct_reply),
        "goods_ids": [],
        "match_mode": "contains",
        "turn_scope": "any",
        "handoff": False,
    }


def save_reviewed_reply(parent=None, *, question="", reply="", platform="",
                        shop_id="", store=None):
    """弹出表单让人确认关键词与发送方式；保存成功返回 True。"""
    form = QDialog(parent)
    form.setObjectName("reviewRuleForm")
    form.setWindowTitle("存为回复规则")
    form.resize(600, 470)
    form.setStyleSheet(f"""
        QDialog#reviewRuleForm {{ background: {TOKENS.panel}; color: {TOKENS.text}; }}
        QDialog#reviewRuleForm QLabel {{ background: transparent; color: {TOKENS.deep_sea_2};
            font-size: 13px; font-weight: 600; }}
        QDialog#reviewRuleForm QLabel#reviewRuleHint {{ color: {TOKENS.muted}; font-weight: 400;
            font-size: 12px; }}
        QDialog#reviewRuleForm QLineEdit, QDialog#reviewRuleForm QPlainTextEdit,
        QDialog#reviewRuleForm QComboBox {{ background: {TOKENS.mist}; color: {TOKENS.text};
            border: 1px solid {TOKENS.border}; border-radius: 8px; padding: 8px; font-size: 14px; }}
        QDialog#reviewRuleForm QPushButton {{ background: {TOKENS.mist_blue};
            color: {TOKENS.deep_sea_2}; border: 1px solid {TOKENS.border};
            border-radius: 8px; padding: 8px 12px; font-size: 13px; }}
        QDialog#reviewRuleForm QPushButton#reviewRuleSave {{ background: {TOKENS.blue};
            color: {TOKENS.panel}; border-color: {TOKENS.blue}; }}
    """)
    layout = QVBoxLayout(form)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(8)

    layout.addWidget(QLabel("买家原话"))
    question_label = QLabel(str(question or "（无）")[:200])
    question_label.setObjectName("reviewRuleHint")
    question_label.setWordWrap(True)
    layout.addWidget(question_label)

    layout.addWidget(QLabel("触发关键词（逗号分隔，越多越准）"))
    keywords_edit = QLineEdit("，".join(suggest_keywords(question)))
    layout.addWidget(keywords_edit)

    layout.addWidget(QLabel("命中后回复的内容"))
    reply_edit = QPlainTextEdit(str(reply or ""))
    layout.addWidget(reply_edit, 2)

    layout.addWidget(QLabel("作用范围"))
    scope_box = QComboBox()
    can_limit_shop = bool(_safe_shop_id(shop_id, _safe_platform(platform)))
    scope_box.addItem("本店", "shop")
    scope_box.addItem("本平台所有店铺", "platform")
    if not can_limit_shop:
        # 本地 ID 不合规时只能平台级，避免存出一条永远匹配不上的规则
        scope_box.setCurrentIndex(1)
        scope_box.model().item(0).setEnabled(False)
    layout.addWidget(scope_box)

    direct = QCheckBox("命中后直接发送（不再交给 AI 改写）")
    direct.setChecked(True)
    layout.addWidget(direct)

    hint = QLabel("勾选直接发送后，买家消息只要包含这些关键词就原样发出这条回复。"
                  "关键词建议带上品类和意图（如“腰头 松紧”），只写“这个”“多少钱”容易误命中。")
    hint.setObjectName("reviewRuleHint")
    hint.setWordWrap(True)
    layout.addWidget(hint)

    status_label = QLabel("")
    status_label.setObjectName("reviewRuleHint")
    status_label.setWordWrap(True)
    layout.addWidget(status_label)

    result = {"saved": False}

    def save():
        keywords = [word for word in re.split(r"[,，\s]+", keywords_edit.text()) if word]
        text = reply_edit.toPlainText().strip()
        if not keywords:
            status_label.setText("至少填一个关键词。")
            return
        if not text:
            status_label.setText("回复内容不能为空。")
            return
        rule = build_rule(question=question, reply=text, platform=platform,
                          shop_id=shop_id, direct_reply=direct.isChecked(),
                          keywords=keywords, scope=scope_box.currentData())
        try:
            (store or ReceptionReplyStrategyStore()).save_rule(rule)
        except ReceptionReplyStrategyError as exc:
            status_label.setText(f"保存失败：{exc}")
            return
        except OSError as exc:
            status_label.setText(f"写入规则文件失败：{exc}")
            return
        result["saved"] = True
        form.accept()

    buttons = QHBoxLayout()
    save_button = QPushButton("保存规则")
    save_button.setObjectName("reviewRuleSave")
    save_button.clicked.connect(save)
    buttons.addWidget(save_button, 1)
    cancel_button = QPushButton("取消")
    cancel_button.clicked.connect(form.reject)
    buttons.addWidget(cancel_button)
    layout.addLayout(buttons)

    form.exec()
    return result["saved"]
