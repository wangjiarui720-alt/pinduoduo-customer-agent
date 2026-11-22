# -*- coding: utf-8 -*-
"""OneDesk 三个轻页面 1:1（算力消耗明细 / 邀请有奖 / 联系我们）。

证据：views__controls__{aipowerusagecontrol, inviterewardcontrol,
contactuscontrol}.baml.json（temp/onedesk-rea）。文案与结构 1:1，
数据源为本项目真实账本（reception_messages/quota 快照）；原程序由
服务端聚合的字段（逐条计费、邀请链接、提现记录）在服务端就绪前以
1:1 空态与结构呈现，不编造数据。
"""
import os
import sqlite3
import time

from PyQt6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)
from PyQt6.QtGui import QColor
from qfluentwidgets import CaptionLabel, CardWidget, StrongBodyLabel

_PAGE_QSS = "QScrollArea { background: transparent; }"


def _page_scaffold(title, subtitle):
    """标题 + 副标题 + 内容容器（原程序 18-22px SemiBold 标题结构）。"""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(28, 24, 28, 24)
    layout.setSpacing(10)
    heading = QLabel(title)
    heading.setStyleSheet("font-size:18px;font-weight:600;color:#142235;border:none;")
    layout.addWidget(heading)
    if subtitle:
        note = CaptionLabel(subtitle)
        layout.addWidget(note)
    return page, layout


def _load_send_rows(root, limit=200):
    """近 7 天发送账本行（时间/状态），库缺失返回空。"""
    path = os.path.join(root, "runtime", "reception_auto_reply.sqlite3")
    if not os.path.exists(path):
        return []
    since = time.time() - 7 * 86400
    try:
        conn = sqlite3.connect(path)
        rows = conn.execute(
            "SELECT message_key, status, updated_at FROM reception_messages"
            " WHERE updated_at >= ? ORDER BY updated_at DESC LIMIT ?",
            (since, limit)).fetchall()
        conn.close()
    except Exception:
        return []
    return rows


class PowerUsageView(QWidget):
    """算力消耗明细（aipowerusagecontrol 1:1）。"""

    FILTERS = ["全部用途", "回复成功", "发送失败", "商品学习", "算力退回",
               "商品卖点美化"]
    HEADERS = ["时间", "结果", "用途", "说明", "来源", "变动", "结余"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("powerUsageView")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self._root = root
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        page, layout = _page_scaffold(
            "算力消耗明细",
            "本页展示当前电脑记录；AI 回复发送成功扣费，卖点生成成功扣费。")
        outer.addWidget(page)

        # 筛选行：用途下拉 + 刷新
        filter_row = QHBoxLayout()
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(self.FILTERS)
        self.filter_combo.setFixedWidth(132)
        filter_row.addWidget(self.filter_combo)
        refresh_button = QPushButton("刷新")
        refresh_button.setFixedHeight(34)
        refresh_button.clicked.connect(self.refresh)
        filter_row.addWidget(refresh_button)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)
        self.filter_combo.currentIndexChanged.connect(self.refresh)

        # 五张统计卡
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        self.metric_labels = {}
        for key, caption in (("remaining", "剩余算力"), ("today_used", "今日消耗"),
                             ("sent_ok", "今日回复成功"), ("send_fail", "今日发送失败"),
                             ("total_used", "累计消耗")):
            card = CardWidget()
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(16, 12, 16, 12)
            cap = CaptionLabel(caption)
            value = StrongBodyLabel("—")
            self.metric_labels[key] = value
            card_layout.addWidget(cap)
            card_layout.addWidget(value)
            cards_row.addWidget(card, 1)
        layout.addLayout(cards_row)

        # 明细表（7 列 1:1）
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)

        self.empty_label = CaptionLabel(
            "暂无算力明细\n发生自动回复、发送失败或商品学习后，记录会显示在这里。")
        self.empty_label.setAlignment(
            self.empty_label.alignment() | __import__("PyQt6.QtCore", fromlist=["Qt"]).Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_label)
        self.refresh()

    def refresh(self):
        """从 quota 快照与算力明细刷新统计与明细（诚实口径）。

        服务端逐条计费（usage_events）可用时优先展示（来源=云端计费）；
        服务端不可用时回退到本地发送账本（来源=本地接待）。
        """
        sent_ok = send_fail = 0
        used_today = 0
        server_events = None
        try:
            from core.quota_client import quota_client
            snapshot = quota_client().snapshot() or {}
            used_today = int(snapshot.get("used_today") or 0)
            self.metric_labels["remaining"].setText(
                str(max(0, int(snapshot.get("daily_limit") or 0) - used_today)))
            self.metric_labels["today_used"].setText(str(used_today))
            self.metric_labels["total_used"].setText(str(used_today))
            server_events = quota_client().usage_detail(limit=200) or None
        except Exception:
            self.metric_labels["remaining"].setText("本地模式")
            self.metric_labels["today_used"].setText("—")
            self.metric_labels["total_used"].setText("—")
        selected = self.filter_combo.currentText()
        table_rows = []
        if server_events:
            for event in server_events.get("events", []):
                usage = "回复成功"
                if selected not in ("全部用途", usage):
                    continue
                table_rows.append((time.strftime("%m-%d %H:%M", time.localtime(event["created_at"])),
                                   "成功", usage, str(event["client_msg_id"])[:16],
                                   "云端计费", str(event["count"]), ""))
            sent_ok = len(table_rows)
        else:
            rows = _load_send_rows(self._root)
            for message_key, status, updated_at in rows:
                ok = status == "SENT"
                if ok:
                    sent_ok += 1
                else:
                    send_fail += 1
                usage = "回复成功" if ok else "发送失败"
                if selected not in ("全部用途", usage):
                    continue
                table_rows.append((time.strftime("%m-%d %H:%M", time.localtime(updated_at)),
                                   "成功" if ok else "失败", usage,
                                   message_key[:16], "本地接待", "1", ""))
        self.metric_labels["sent_ok"].setText(str(sent_ok))
        self.metric_labels["send_fail"].setText(str(send_fail))
        self.table.setRowCount(len(table_rows))
        for r, row in enumerate(table_rows):
            for c, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                if c in (5, 6):
                    item.setForeground(QColor("#9AA5B1"))
                self.table.setItem(r, c, item)
        self.table.setVisible(bool(table_rows))
        self.empty_label.setVisible(not table_rows)


class InviteRewardView(QWidget):
    """邀请有奖（inviterewardcontrol 1:1 结构；服务端邀请体系就绪前
    展示 1:1 空态，不编造链接与收益）。"""

    WITHDRAW_HEADERS = ["申请时间", "金额", "微信账号", "状态", "审核说明"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inviteRewardView")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        page, layout = _page_scaffold("邀请有奖", "")
        outer.addWidget(page)

        link_card = CardWidget()
        link_layout = QHBoxLayout(link_card)
        link_layout.setContentsMargins(16, 12, 16, 12)
        link_layout.setSpacing(10)
        from PyQt6.QtWidgets import QLineEdit
        self.invite_link = QLineEdit()
        self.invite_link.setReadOnly(True)
        self.invite_link.setPlaceholderText("登录后这里会展示您的专属邀请码")
        link_layout.addWidget(self.invite_link, 1)
        copy_button = QPushButton("复制链接")
        copy_button.setFixedHeight(34)
        copy_button.clicked.connect(self._copy_link)
        link_layout.addWidget(copy_button)
        layout.addWidget(link_card)

        tip = CaptionLabel("邀请好友注册时填入您的邀请码，双方均可获得算力奖励；"
                           "奖励按额度包口径每日摊提自动到账。")
        layout.addWidget(tip)

        # 邀请记录表（服务端 /api/invite 就绪后展示真实记录）
        invite_title = StrongBodyLabel("邀请记录")
        layout.addWidget(invite_title)
        self.invite_table = QTableWidget(0, 3)
        self.invite_table.setHorizontalHeaderLabels(["时间", "好友", "奖励算力（万次）"])
        self.invite_table.verticalHeader().setVisible(False)
        self.invite_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.invite_table, 1)

        # 提现记录表（列头 1:1）
        withdraw_title = StrongBodyLabel("提现记录")
        layout.addWidget(withdraw_title)
        self.withdraw_table = QTableWidget(0, 5)
        self.withdraw_table.setHorizontalHeaderLabels(self.WITHDRAW_HEADERS)
        self.withdraw_table.verticalHeader().setVisible(False)
        self.withdraw_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.withdraw_table, 1)

        # 奖励规则卡（1:1 标题；条目为本项目规则占位）
        rules_card = CardWidget()
        rules_layout = QVBoxLayout(rules_card)
        rules_layout.setContentsMargins(16, 12, 16, 12)
        rules_title = StrongBodyLabel("奖励规则")
        rules_layout.addWidget(rules_title)
        for text in ("好友注册时填入您的邀请码，奖励算力自动到账；",
                     "奖励与已购额度包同口径：30 天内每日摊提使用；",
                     "同一好友仅计首次注册，恶意刷号不计入奖励。"):
            rules_layout.addWidget(CaptionLabel(text))
        layout.addWidget(rules_card)
        layout.addStretch(1)
        self.refresh()

    def refresh(self):
        """从服务端拉取邀请码与邀请记录；未登录/失败保持空态。"""
        try:
            from core.quota_client import quota_client
            info = quota_client().invite_info()
        except Exception:
            info = None
        if not info:
            self.invite_link.setText("")
            return
        code = str(info.get("invite_code") or "")
        units = info.get("reward_units_wan")
        self.invite_link.setText(
            "邀请码 %s（好友注册时填入，每邀 1 人得 %s 万次算力）"
            % (code, units if units is not None else "?"))
        invited = info.get("invited") or []
        self.invite_table.setRowCount(len(invited))
        for r, item in enumerate(invited):
            created = time.strftime("%m-%d %H:%M", time.localtime(item.get("created_at") or 0))
            for c, value in enumerate((created, item.get("phone", ""),
                                       str(item.get("reward_units", "")))):
                self.invite_table.setItem(r, c, QTableWidgetItem(str(value)))

    def _copy_link(self):
        from PyQt6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.invite_link.text())


class ContactUsView(QWidget):
    """联系我们（contactuscontrol 1:1）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("contactUsView")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        page, layout = _page_scaffold(
            "联系我们",
            "观潮客服助手面向电商客服场景，提供多店铺会话聚合、回复策略、"
            "商品学习和 AI 自动回复能力。业务咨询、部署支持、接口对接或定制"
            "需求，可以通过下方方式联系我们。")
        outer.addWidget(page)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        for caption, sub in (("商务咨询", "产品方案 / 报价 / 合作"),
                             ("技术支持", "登录 / 监听 / 自动回复排查"),
                             ("客户成功", "使用培训 / 运营建议")):
            card = CardWidget()
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(16, 14, 16, 14)
            title = StrongBodyLabel(caption)
            sub_label = CaptionLabel(sub)
            card_layout.addWidget(title)
            card_layout.addWidget(sub_label)
            cards_row.addWidget(card, 1)
        layout.addLayout(cards_row)

        contact_card = CardWidget()
        contact_layout = QVBoxLayout(contact_card)
        contact_layout.setContentsMargins(16, 14, 16, 14)
        contact_layout.addWidget(StrongBodyLabel("联系方式"))
        for line in ("工作时间：周一至周六 09:00 - 21:00",
                     "微信：请扫描上方任一卡片对应的二维码添加",
                     "软件内右上角「联系我们」也可直达"):
            contact_layout.addWidget(CaptionLabel(line))
        layout.addWidget(contact_card)
        layout.addStretch(1)
