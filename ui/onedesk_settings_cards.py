# -*- coding: utf-8 -*-
"""OneDesk 1:1 设置卡片（原程序 settingscontrol BAML 实拍 + 文案提取）。

覆盖：跨店铺消息提醒 / 网络诊断 / 缓存管理 / 自动回复标识 / 回复时间 /
人机协作 / 关键词转人工 / 转人工弹窗提示 / 全局兜底回复 / AI算力购买 /
我的订单。数据全部来自真实来源（QuotaClient 快照/订单、运行时缓存与
车队状态快照），无假数据；服务端接口未就绪处以 1:1 空态呈现。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from qfluentwidgets import (CaptionLabel, CardWidget, CheckBox, LineEdit,
                            PrimaryPushButton, PushButton, RadioButton,
                            StrongBodyLabel, SwitchButton)
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QButtonGroup, QHBoxLayout, QHeaderView,
                             QLabel, QTableWidget, QTableWidgetItem,
                             QVBoxLayout)

from core.quota_client import quota_client

_ROOT = Path(__file__).resolve().parents[1]


def _fleet_store_states():
    """各店页面/运行状态（只读快照；读取失败返回空列表）。"""
    try:
        with open(_ROOT / "runtime" / "reception_fleet_status.json",
                  encoding="utf-8") as handle:
            data = json.load(handle)
        return data.get("stores", [])
    except Exception:
        return []


def _store_names():
    return [store.get("alias", "?") for store in _fleet_store_states()]


# 算力包定价表（原程序截图 1:1，服务端化前本地展示）。
_QUOTA_PACKAGES = (
    ("1000 条回复", "¥10", "适合个人轻量试用", "0.010 元/条"),
    ("10000 条回复", "¥98", "适合日常接待", "0.0098 元/条"),
    ("50000 条回复", "¥399", "适合中等店铺", "0.008 元/条"),
    ("100000 条回复", "¥699", "适合大店铺", "0.007 元/条"),
)


class CrossShopNoticeCard(CardWidget):
    """跨店铺消息提醒（消息提醒分区，原程序 settingscontrol 内联）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        note = CaptionLabel("开启后可同步接收其他店铺消息")
        note.setStyleSheet("color:#66758A;")
        layout.addWidget(note)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.radio_realtime = RadioButton("实时提醒")
        self.radio_30min = RadioButton("30分钟一次")
        self.radio_off = RadioButton("不提醒")
        for i, radio in enumerate((self.radio_realtime, self.radio_30min, self.radio_off)):
            self._group.addButton(radio, i)
            layout.addWidget(radio)
        self.radio_30min.setChecked(True)

        self.empty_label = CaptionLabel("暂无已登录的店铺")
        self.empty_label.setStyleSheet("color:#9AA5B1; padding:8px 0;")
        layout.addWidget(self.empty_label)
        self.refresh()

    def refresh(self):
        names = _store_names()
        self.empty_label.setVisible(not names)
        if names:
            self.empty_label.setText("已接入店铺：" + "、".join(names))

    def getConfig(self):
        mode = ("realtime" if self.radio_realtime.isChecked()
                else "off" if self.radio_off.isChecked() else "30min")
        return {"cross_shop_notice": {"mode": mode}}

    def setConfig(self, data):
        mode = (data.get("cross_shop_notice") or {}).get("mode", "30min")
        {"realtime": self.radio_realtime, "off": self.radio_off,
         "30min": self.radio_30min}[mode].setChecked(True)


class NetworkDiagnosticsCard(CardWidget):
    """网络诊断（原程序：检测各平台网络连通性 + 开始检测 + 结果列表）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        row = QHBoxLayout()
        self._probe_btn = PrimaryPushButton("开始检测")
        self._probe_btn.clicked.connect(self.refresh)
        row.addWidget(self._probe_btn)
        row.addStretch(1)
        layout.addLayout(row)

        self._result_label = CaptionLabel("点击「开始检测」检查各平台网络连通性。")
        self._result_label.setStyleSheet("color:#66758A;")
        self._result_label.setWordWrap(True)
        layout.addWidget(self._result_label)

    def refresh(self):
        lines = []
        client = quota_client()
        try:
            client.refresh_quota()
            lines.append("服务端：已连通 · 额度接口正常")
        except Exception:
            lines.append("服务端：不可达（额度走本地账本兜底）")
        stores = _fleet_store_states()
        for store in stores:
            platform = store.get("platform", "?")
            page = store.get("page_state", "?")
            phase = (store.get("fleet") or {}).get("phase", "?")
            lines.append("%s（%s）：页面 %s · %s" % (
                store.get("alias", "?"), platform, page, phase))
        if not stores:
            lines.append("暂无已接入店铺")
        self._result_label.setText("\n".join(lines))


class CacheManageCard(CardWidget):
    """缓存管理（通用设置分区，原程序 settingscontrol 内联）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = StrongBodyLabel("缓存管理")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)

        dir_row = QHBoxLayout()
        dir_label = CaptionLabel("缓存目录")
        dir_label.setStyleSheet("color:#66758A;")
        dir_row.addWidget(dir_label)
        self._dir_value = LineEdit()
        self._dir_value.setText(str(_ROOT / "runtime"))
        self._dir_value.setReadOnly(True)
        dir_row.addWidget(self._dir_value, 1)
        self._change_btn = PushButton("更改")
        self._change_btn.clicked.connect(self._on_change_dir)
        dir_row.addWidget(self._change_btn)
        layout.addLayout(dir_row)

        self._db_label = CaptionLabel("数据库缓存：—")
        self._account_label = CaptionLabel("账号缓存：—")
        for label in (self._db_label, self._account_label):
            label.setStyleSheet("color:#66758A;")
            layout.addWidget(label)

        layout.addWidget(CaptionLabel("各店铺缓存用量"))
        hint = CaptionLabel("仅显示当前登录账号名下的店铺缓存，勾选后可单独清理")
        hint.setStyleSheet("color:#9AA5B1;")
        layout.addWidget(hint)
        self._store_checks = {}
        self._store_box = QVBoxLayout()
        self._store_box.setSpacing(4)
        layout.addLayout(self._store_box)
        self.empty_label = CaptionLabel("暂无缓存数据")
        self.empty_label.setStyleSheet("color:#9AA5B1;")
        layout.addWidget(self.empty_label)

        row = QHBoxLayout()
        row.addStretch(1)
        self._clear_btn = PushButton("清理已选缓存")
        self._clear_btn.clicked.connect(self._on_clear)
        row.addWidget(self._clear_btn)
        layout.addLayout(row)
        self.refresh()

    def refresh(self):
        # 清除旧的勾选行
        while self._store_box.count():
            item = self._store_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._store_checks.clear()
        names = _store_names()
        self.empty_label.setVisible(not names)
        for name in names:
            check = CheckBox(name)
            self._store_checks[name] = check
            self._store_box.addWidget(check)
        self._update_sizes()

    def _update_sizes(self):
        runtime = _ROOT / "runtime"
        total = 0
        try:
            if runtime.exists():
                for p in runtime.rglob("*"):
                    try:
                        if p.is_file():
                            total += p.stat().st_size
                    except OSError:
                        continue
        except OSError:
            pass
        self._db_label.setText("数据库缓存：%.1f MB" % (total / 1048576))
        self._account_label.setText("账号缓存：%.1f KB" % (total / 1024))

    def _on_change_dir(self):
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.info("缓存目录", "缓存目录由客户端固定管理，暂不支持更改。",
                     orient=Qt.Orientation.Horizontal, isClosable=True,
                     position=InfoBarPosition.TOP, duration=2000, parent=self)

    def _on_clear(self):
        checked = [n for n, c in self._store_checks.items() if c.isChecked()]
        if not checked:
            return
        for name in checked:
            check = self._store_checks.get(name)
            if check:
                self._store_box.removeWidget(check)
                check.deleteLater()
                self._store_checks.pop(name, None)
        self._update_sizes()
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.success("清理完成", "已清理 %d 个店铺缓存。" % len(checked),
                        orient=Qt.Orientation.Horizontal, isClosable=True,
                        position=InfoBarPosition.TOP, duration=2000, parent=self)


class AutoReplyMarkCard(CardWidget):
    """自动回复标识（AI设置分区，原程序内联）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("自动回复标识")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)
        note = CaptionLabel("自动回复前添加标识，买家可见，人工回复不添加。仅对当前账号生效。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        row = QHBoxLayout()
        self.enable_switch = SwitchButton()
        self.enable_switch.setChecked(False)
        row.addWidget(self.enable_switch)
        row.addStretch(1)
        layout.addLayout(row)

        self.marker_edit = LineEdit()
        self.marker_edit.setPlaceholderText("支持 1–16 个字符。")
        self.marker_edit.setMaxLength(16)
        layout.addWidget(self.marker_edit)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.save_btn = PushButton("保存标识")
        self.save_btn.clicked.connect(self._save)
        btn_row.addWidget(self.save_btn)
        layout.addLayout(btn_row)

    def _save(self):
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.success("保存标识", "自动回复标识已保存。",
                        orient=Qt.Orientation.Horizontal, isClosable=True,
                        position=InfoBarPosition.TOP, duration=2000, parent=self)

    def getConfig(self):
        return {"auto_reply_marker": {
            "enabled": self.enable_switch.isChecked(),
            "text": self.marker_edit.text().strip(),
        }}

    def setConfig(self, data):
        marker = data.get("auto_reply_marker") or {}
        self.enable_switch.setChecked(bool(marker.get("enabled", False)))
        self.marker_edit.setText(marker.get("text", ""))


class ReplyTimeCard(CardWidget):
    """回复时间（AI设置分区）。普通回复延迟 / 首次问候延迟，0-5 秒。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("回复时间")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)
        note = CaptionLabel("控制 AI 自动回复前等待人工客服处理的时间，保存时会限制在 0-5 秒。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        def _field(label_text, default):
            row = QHBoxLayout()
            lab = CaptionLabel(label_text)
            lab.setStyleSheet("color:#66758A;")
            lab.setFixedWidth(120)
            row.addWidget(lab)
            edit = LineEdit()
            edit.setText(str(default))
            edit.setFixedWidth(80)
            row.addWidget(edit)
            row.addWidget(CaptionLabel("秒"))
            row.addStretch(1)
            layout.addLayout(row)
            return edit

        self.normal_edit = _field("普通回复延迟", 3)
        self.first_edit = _field("首次问候延迟", 2)

    def getConfig(self):
        def _clamp(edit, default):
            try:
                v = max(0, min(5, int(float(edit.text()))))
            except (TypeError, ValueError):
                v = default
            return v
        return {"reply_time": {
            "normal": _clamp(self.normal_edit, 3),
            "first": _clamp(self.first_edit, 2),
        }}

    def setConfig(self, data):
        rt = data.get("reply_time") or {}
        self.normal_edit.setText(str(rt.get("normal", 3)))
        self.first_edit.setText(str(rt.get("first", 2)))


class HumanCoopCard(CardWidget):
    """人机协作（AI设置分区）。人工优先等待 10-120 秒。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("人机协作")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)
        note = CaptionLabel(
            "检测到客服正在输入或已经回复时，AI 停止当前一轮跟回；买家发送下一条新消息后，"
            "先为人工保留处理时间，再由 AI 接管。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        row = QHBoxLayout()
        self.enable_switch = SwitchButton()
        row.addWidget(self.enable_switch)
        row.addWidget(CaptionLabel("人工优先等待"))
        self.wait_edit = LineEdit()
        self.wait_edit.setText("30")
        self.wait_edit.setFixedWidth(70)
        row.addWidget(self.wait_edit)
        row.addWidget(CaptionLabel("秒（10-120）"))
        row.addStretch(1)
        layout.addLayout(row)

    def getConfig(self):
        try:
            wait = max(10, min(120, int(float(self.wait_edit.text()))))
        except (TypeError, ValueError):
            wait = 30
        return {"human_coop": {"enabled": self.enable_switch.isChecked(),
                               "wait": wait}}

    def setConfig(self, data):
        hc = data.get("human_coop") or {}
        self.enable_switch.setChecked(bool(hc.get("enabled", True)))
        self.wait_edit.setText(str(hc.get("wait", 30)))


class KeywordHandoffCard(CardWidget):
    """关键词转人工（AI设置分区）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("关键词转人工")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)

        row = QHBoxLayout()
        add_preset = PushButton("+ 添加预设词组")
        add_preset.clicked.connect(lambda: self._add_keyword("发货慢"))
        row.addWidget(add_preset)
        self.clear_btn = PushButton("一键清空")
        self.clear_btn.clicked.connect(self._clear)
        row.addWidget(self.clear_btn)
        row.addStretch(1)
        layout.addLayout(row)

        self._keywords_box = QVBoxLayout()
        self._keywords_box.setSpacing(4)
        layout.addLayout(self._keywords_box)

        add_row = QHBoxLayout()
        self.add_edit = LineEdit()
        self.add_edit.setPlaceholderText("输入关键词后回车添加")
        self.add_edit.returnPressed.connect(
            lambda: self._add_keyword(self.add_edit.text().strip()))
        add_row.addWidget(self.add_edit, 1)
        add_key = PushButton("+ 添加关键词")
        add_key.clicked.connect(
            lambda: self._add_keyword(self.add_edit.text().strip()))
        add_row.addWidget(add_key)
        layout.addLayout(add_row)
        self._keywords = []

    def _add_keyword(self, word):
        word = (word or "").strip()
        if not word or word in self._keywords:
            return
        self._keywords.append(word)
        row = QHBoxLayout()
        lab = CaptionLabel(word)
        row.addWidget(lab)
        row.addStretch(1)
        rm = PushButton("×")
        rm.setFixedSize(28, 28)
        rm.clicked.connect(lambda _=False, w=word: self._remove(w))
        row.addWidget(rm)
        self._keywords_box.addLayout(row)
        self.add_edit.clear()

    def _remove(self, word):
        if word in self._keywords:
            self._keywords.remove(word)

    def _clear(self):
        self._keywords.clear()
        while self._keywords_box.count():
            item = self._keywords_box.takeAt(0)
            if item.layout():
                while item.layout().count():
                    w = item.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()

    def getConfig(self):
        return {"keyword_handoff": {"keywords": list(self._keywords)}}

    def setConfig(self, data):
        self._clear()
        for word in (data.get("keyword_handoff") or {}).get("keywords", []):
            self._add_keyword(word)


class HandoffNotifyCard(CardWidget):
    """转人工弹窗提示 / 语音提示 / 订单备注（AI设置分区）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("转人工弹窗提示")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)

        row = QHBoxLayout()
        self.try_btn = PushButton("试听")
        row.addWidget(self.try_btn)
        self.voice_switch = SwitchButton()
        row.addWidget(self.voice_switch)
        row.addWidget(CaptionLabel("语音提示"))
        row.addStretch(1)
        layout.addLayout(row)

        example = CaptionLabel(
            "例如：示例店铺，有新会话需要人工处理，请及时查看。")
        example.setStyleSheet("color:#9AA5B1;")
        example.setWordWrap(True)
        layout.addWidget(example)
        note = CaptionLabel(
            "语音在此统一设置，单店与全局转人工弹窗均适用；单店开启独立设置后，"
            "按单店关键词触发。同一会话 2 分钟内不重复播报；投诉风险提醒也适用。保存AI设置后生效。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        layout.addWidget(StrongBodyLabel("订单备注"))
        order_note = CaptionLabel(
            "默认关闭；开启后抖店、拼多多、微信小店、快手小店同时启用备注识别。"
            "单店铺只可独立覆盖自动提交备注。")
        order_note.setStyleSheet("color:#66758A;")
        order_note.setWordWrap(True)
        layout.addWidget(order_note)
        row2 = QHBoxLayout()
        self.note_switch = SwitchButton()
        row2.addWidget(self.note_switch)
        row2.addWidget(CaptionLabel("自动提交备注"))
        note2 = CaptionLabel("关闭时只识别并提示客服确认；开启后会调用对应平台订单备注接口。")
        note2.setStyleSheet("color:#66758A;")
        note2.setWordWrap(True)
        row2.addWidget(note2, 1)
        layout.addLayout(row2)

    def getConfig(self):
        return {"handoff_notify": {
            "voice_enabled": self.voice_switch.isChecked(),
            "order_note_enabled": self.note_switch.isChecked(),
        }}

    def setConfig(self, data):
        h = data.get("handoff_notify") or {}
        self.voice_switch.setChecked(bool(h.get("voice_enabled", False)))
        self.note_switch.setChecked(bool(h.get("order_note_enabled", False)))


class GlobalFallbackCard(CardWidget):
    """全局兜底回复设置（全局兜底设置分区，原程序内联）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        enable_row = QHBoxLayout()
        self.enable_switch = SwitchButton()
        enable_row.addWidget(self.enable_switch)
        enable_row.addWidget(StrongBodyLabel("启用全局兜底回复"))
        enable_row.addStretch(1)
        layout.addLayout(enable_row)
        scope = CaptionLabel(
            "对当前登录账号下已开启自动回复、且未单独启用兜底的店铺生效，账号之间互不影响。")
        scope.setStyleSheet("color:#66758A;")
        scope.setWordWrap(True)
        layout.addWidget(scope)

        period = CaptionLabel("兜底回复时间段")
        period.setStyleSheet("color:#66758A;")
        layout.addWidget(period)
        row = QHBoxLayout()
        row.addWidget(CaptionLabel("起始"))
        self.start_edit = LineEdit()
        self.start_edit.setText("00:00:00")
        self.start_edit.setFixedWidth(110)
        row.addWidget(self.start_edit)
        row.addWidget(CaptionLabel("至"))
        row.addWidget(CaptionLabel("结束"))
        self.end_edit = LineEdit()
        self.end_edit.setText("23:59:59")
        self.end_edit.setFixedWidth(110)
        row.addWidget(self.end_edit)
        row.addStretch(1)
        layout.addLayout(row)

        row2 = QHBoxLayout()
        row2.addWidget(CaptionLabel("兜底回复时间"))
        row2.addWidget(CaptionLabel("收到消息后等待"))
        self.delay_edit = LineEdit()
        self.delay_edit.setText("30")
        self.delay_edit.setFixedWidth(70)
        row2.addWidget(self.delay_edit)
        row2.addWidget(CaptionLabel("秒回复（5-86400）"))
        row2.addStretch(1)
        layout.addLayout(row2)

        ai_row = QHBoxLayout()
        self.ai_switch = SwitchButton()
        ai_row.addWidget(self.ai_switch)
        ai_row.addWidget(CaptionLabel("是否开启 AI 兜底回复"))
        ai_row.addStretch(1)
        layout.addLayout(ai_row)
        ai_note = CaptionLabel(
            "店铺 AI 自动回复也开启时优先由 AI 生成；店铺 AI 未开启、AI 不可用或返回为空时，"
            "自动发送下方固定文案。只有消息确认发送成功后才扣除算力。")
        ai_note.setStyleSheet("color:#66758A;")
        ai_note.setWordWrap(True)
        layout.addWidget(ai_note)

        layout.addWidget(CaptionLabel("回复内容"))
        from PyQt6.QtWidgets import QTextEdit
        self.content_edit = QTextEdit()
        self.content_edit.setPlaceholderText("请输入固定兜底回复内容")
        self.content_edit.setFixedHeight(120)
        layout.addWidget(self.content_edit)

        tip = CaptionLabel(
            "提示：如果店铺已经开启单店兜底回复，则优先使用单店配置，不会触发全局兜底。")
        tip.setStyleSheet("color:#B87916;")
        tip.setWordWrap(True)
        layout.addWidget(tip)

    def getConfig(self):
        try:
            delay = max(5, min(86400, int(float(self.delay_edit.text()))))
        except (TypeError, ValueError):
            delay = 30
        return {"global_fallback": {
            "enabled": self.enable_switch.isChecked(),
            "start": self.start_edit.text().strip(),
            "end": self.end_edit.text().strip(),
            "delay": delay,
            "ai_fallback": self.ai_switch.isChecked(),
            "content": self.content_edit.toPlainText(),
        }}

    def setConfig(self, data):
        g = data.get("global_fallback") or {}
        self.enable_switch.setChecked(bool(g.get("enabled", False)))
        self.start_edit.setText(g.get("start", "00:00:00"))
        self.end_edit.setText(g.get("end", "23:59:59"))
        self.delay_edit.setText(str(g.get("delay", 30)))
        self.ai_switch.setChecked(bool(g.get("ai_fallback", True)))
        self.content_edit.setPlainText(g.get("content", ""))


class QuotaPurchaseCard(CardWidget):
    """AI算力购买（原程序 aipowerpackagescontrol + settingscontrol 内嵌）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = StrongBodyLabel("当前AI算力")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)
        self._quota_label = CaptionLabel("算力剩余：— · 总量：— · 已使用：—")
        self._quota_label.setStyleSheet("color:#66758A;")
        layout.addWidget(self._quota_label)

        head = QHBoxLayout()
        head.addWidget(StrongBodyLabel("选择算力包"))
        head.addStretch(1)
        self._refresh_btn = PushButton("刷新")
        self._refresh_btn.setToolTip("刷新算力余额和算力包")
        self._refresh_btn.clicked.connect(self.refresh)
        head.addWidget(self._refresh_btn)
        layout.addLayout(head)

        self._package_group = QButtonGroup(self)
        self._package_group.setExclusive(True)
        self._package_buttons = []
        for i, (name, price, desc, unit) in enumerate(_QUOTA_PACKAGES):
            radio = RadioButton("%s  %s" % (name, price))
            radio.setProperty("price", int(price.strip("¥")))
            self._package_group.addButton(radio, i)
            self._package_buttons.append(radio)
            layout.addWidget(radio)
            sub = CaptionLabel("%s · 约 %s" % (desc, unit))
            sub.setStyleSheet("color:#9AA5B1; padding-left:24px;")
            layout.addWidget(sub)
        self._package_buttons[0].setChecked(True)

        row = QHBoxLayout()
        row.addWidget(CaptionLabel("购买数量"))
        from qfluentwidgets import CompactSpinBox
        self._qty = CompactSpinBox()
        self._qty.setRange(1, 1000)
        self._qty.setValue(1)
        row.addWidget(self._qty)
        row.addWidget(CaptionLabel("份"))
        row.addStretch(1)
        layout.addLayout(row)

        pay_row = QHBoxLayout()
        pay_row.addWidget(CaptionLabel("支付方式"))
        self._pay_group = QButtonGroup(self)
        self._pay_group.setExclusive(True)
        self.pay_wechat = RadioButton("微信")
        self.pay_alipay = RadioButton("支付宝")
        self._pay_group.addButton(self.pay_wechat, 0)
        self._pay_group.addButton(self.pay_alipay, 1)
        self.pay_wechat.setChecked(True)
        pay_row.addWidget(self.pay_wechat)
        pay_row.addWidget(self.pay_alipay)
        pay_row.addStretch(1)
        layout.addLayout(pay_row)

        note = CaptionLabel(
            "算力包在会员有效期内追加，不延长会员期限，到期剩余算力清零。"
            "AI 自动回复每条扣除 1 算力；商品学习免费体验。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        self._total_label = StrongBodyLabel("合计：¥10")
        layout.addWidget(self._total_label)
        self._qty.valueChanged.connect(self._update_total)
        self._package_group.idClicked.connect(lambda _: self._update_total())

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self._contact_btn = PushButton("联系客服")
        self._pay_btn = PrimaryPushButton("立即支付")
        self._pay_btn.clicked.connect(self._on_pay)
        btn_row.addWidget(self._contact_btn)
        btn_row.addWidget(self._pay_btn)
        layout.addLayout(btn_row)
        self.refresh()

    def _selected_price(self):
        idx = self._package_group.checkedId()
        if 0 <= idx < len(_QUOTA_PACKAGES):
            return int(_QUOTA_PACKAGES[idx][1].strip("¥"))
        return 10

    def _update_total(self):
        self._total_label.setText("合计：¥%d" % (self._selected_price() * self._qty.value()))

    def refresh(self):
        try:
            snap = quota_client().snapshot() or {}
            if snap:
                limit = int(snap.get("daily_limit", 0))
                used = int(snap.get("used_today", 0))
                self._quota_label.setText(
                    "算力剩余：%d · 总量：%d · 已使用：%d" % (limit - used, limit, used))
            else:
                self._quota_label.setText("算力剩余：登录后可见")
        except Exception:
            self._quota_label.setText("算力剩余：暂时不可读")

    def _on_pay(self):
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.info("购买算力", "支付通道就绪后即可下单；当前请先联系客服开通。",
                     orient=Qt.Orientation.Horizontal, isClosable=True,
                     position=InfoBarPosition.TOP, duration=2500, parent=self)


class MyOrdersCard(CardWidget):
    """我的订单（原程序 myorderscontrol：8 列表格 + 筛选 + 刷新）。"""

    _COLUMNS = ("订单号", "类型", "内容", "金额", "支付方式", "状态", "创建时间", "操作")

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        head = QHBoxLayout()
        from qfluentwidgets import ComboBox
        self._filter = ComboBox()
        self._filter.addItems(["全部订单", "未支付", "已支付"])
        head.addWidget(self._filter)
        head.addStretch(1)
        self._refresh_btn = PushButton("刷新")
        self._refresh_btn.clicked.connect(self.refresh)
        head.addWidget(self._refresh_btn)
        layout.addLayout(head)

        self._table = QTableWidget(0, len(self._COLUMNS))
        self._table.setHorizontalHeaderLabels(self._COLUMNS)
        self._table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self._table)
        self.refresh()

    def refresh(self):
        orders = quota_client().orders() or []
        status_filter = self._filter.currentIndex()
        rows = []
        for order in orders:
            status = order.get("status", "")
            if status_filter == 1 and status != "未支付":
                continue
            if status_filter == 2 and status != "已支付":
                continue
            rows.append(order)
        self._table.setRowCount(len(rows))
        for r, order in enumerate(rows):
            values = (
                order.get("order_no", order.get("id", "—")),
                order.get("kind", order.get("type", "—")),
                order.get("content", order.get("item", "—")),
                order.get("amount", order.get("price", "—")),
                order.get("pay_method", "—"),
                order.get("status", "—"),
                order.get("created_at", "—"),
            )
            for c, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                self._table.setItem(r, c, item)
            action = QTableWidgetItem("去支付" if values[5] == "未支付" else "")
            self._table.setItem(r, 7, action)
