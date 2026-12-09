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
import threading
from datetime import datetime, timezone
from pathlib import Path

from qfluentwidgets import (CaptionLabel, CardWidget, CheckBox, FlowLayout, LineEdit,
                            PrimaryPushButton, PushButton, RadioButton,
                            StrongBodyLabel, SwitchButton)
from PyQt6.QtCore import QEvent, QTextBoundaryFinder, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (QBoxLayout, QButtonGroup, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
                             QLabel, QSizePolicy, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from core.quota_client import quota_client

_ROOT = Path(__file__).resolve().parents[1]


def _fleet_store_states():
    """各店页面/运行状态（只读快照；过期或读取失败时返回 None）。"""
    try:
        with open(_ROOT / "runtime" / "reception_fleet_status.json",
                  encoding="utf-8") as handle:
            data = json.load(handle)
        updated = datetime.fromisoformat(data["updated_at_utc"])
        age = (datetime.now(timezone.utc) - updated).total_seconds()
        stores = data.get("stores")
        if data.get("host_state") == "running" and 0 <= age <= 20 and isinstance(stores, list):
            return stores
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _store_names():
    stores = _fleet_store_states()
    if stores is None:
        return None
    return [store["alias"] for store in stores
            if isinstance(store, dict) and isinstance(store.get("alias"), str) and store["alias"].strip()]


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
        note = CaptionLabel("可保存提醒偏好。当前全店接待是否读取该提醒设置尚未确认。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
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
        self.empty_label.setWordWrap(True)
        self.empty_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.empty_label.setStyleSheet("color:#9AA5B1; padding:8px 0;")
        layout.addWidget(self.empty_label)
        self.refresh()

    def refresh(self):
        names = _store_names()
        self.empty_label.setVisible(not names)
        if names is None:
            self.empty_label.setText("店铺状态暂不可核验")
        elif not names:
            self.empty_label.setText("暂无店铺记录")

    def getConfig(self):
        mode = ("realtime" if self.radio_realtime.isChecked()
                else "off" if self.radio_off.isChecked() else "30min")
        return {"cross_shop_notice": {"mode": mode}}

    def setConfig(self, data):
        mode = (data.get("cross_shop_notice") or {}).get("mode", "30min")
        {"realtime": self.radio_realtime, "off": self.radio_off,
         "30min": self.radio_30min}[mode].setChecked(True)


class NetworkDiagnosticsCard(CardWidget):
    """手动检测服务响应、JEV 决策和店铺状态快照。"""

    _worker_result = pyqtSignal(str)
    _result_ready = pyqtSignal(str)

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

        self._result_label = CaptionLabel("点击「开始检测」查看服务端响应和店铺状态快照，并用固定样本检测 JEV 决策接口。")
        self._result_label.setStyleSheet("color:#66758A;")
        self._result_label.setTextFormat(Qt.TextFormat.PlainText)
        self._result_label.setWordWrap(True)
        layout.addWidget(self._result_label)
        self._worker_result.connect(self._apply_results, Qt.ConnectionType.QueuedConnection)

    def refresh(self):
        if not self._probe_btn.isEnabled():
            return
        self._probe_btn.setEnabled(False)
        self._result_label.setText("正在检测服务响应与店铺状态…")
        try:
            threading.Thread(target=self._run_detection, name="network-diagnostics", daemon=True).start()
        except RuntimeError:
            self._apply_results("无法启动检测，请稍后重试。")

    def _run_detection(self):
        result = self._read_results()
        try:
            self._worker_result.emit(result)
        except RuntimeError:
            # The window may have closed before the background check finished.
            pass

    @staticmethod
    def _read_results():
        lines = []
        try:
            quota_responded = quota_client().check_quota_response()
        except Exception:
            quota_responded = False
        if quota_responded is True:
            lines.append("服务端额度接口：已返回数据")
        else:
            lines.append("服务端额度接口：未确认（可能未登录或请求失败）")
        try:
            from core.network_diagnostics import check_jev_api
            detail = check_jev_api()["detail"]
        except Exception:
            detail = "检测未完成，请稍后重试。"
        lines.append(f"JEV 决策 · {detail}")
        lines.append("店铺状态快照（不代表平台网络检测结果）：")
        try:
            stores = _fleet_store_states()
        except Exception:
            stores = None
        incomplete = not isinstance(stores, list)
        valid_count = 0
        for store in stores if isinstance(stores, list) else []:
            if not isinstance(store, dict):
                incomplete = True
                continue
            fleet = store.get("fleet")
            if not isinstance(fleet, dict):
                fleet = {}
                incomplete = True
            values = (store.get("alias"), store.get("platform"),
                      store.get("page_state"), fleet.get("phase"))
            if any(not isinstance(value, str) or not value.strip() for value in values):
                incomplete = True
            alias, platform, page, phase = (
                value if isinstance(value, str) and value.strip() else "待核验"
                for value in values
            )
            lines.append("%s（%s）：页面 %s · %s" % (alias, platform, page, phase))
            valid_count += 1
        if not valid_count:
            lines.append("暂无可用店铺状态快照")
        if incomplete:
            lines.append("部分店铺状态快照无法完整读取")
        return "\n".join(lines)

    def _apply_results(self, text):
        self._result_label.setText(text)
        self._probe_btn.setEnabled(True)
        self._result_ready.emit(text)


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

        dir_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        dir_row.setContentsMargins(0, 0, 0, 0)
        self._dir_row = dir_row
        dir_label = CaptionLabel("运行数据目录")
        dir_label.setStyleSheet("color:#66758A;")
        dir_controls = QWidget()
        dir_controls_layout = QHBoxLayout(dir_controls)
        dir_controls_layout.setContentsMargins(0, 0, 0, 0)
        self._dir_value = LineEdit()
        self._dir_value.setText(str(_ROOT / "runtime"))
        self._dir_value.setReadOnly(True)
        self._dir_value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        dir_controls_layout.addWidget(self._dir_value, 1)
        self._change_btn = PushButton("更改")
        self._change_btn.clicked.connect(self._on_change_dir)
        dir_controls_layout.addWidget(self._change_btn)
        dir_row.addWidget(dir_label)
        dir_row.addWidget(dir_controls, 1)
        layout.addLayout(dir_row)

        self._db_label = CaptionLabel("数据库缓存：—")
        self._account_label = CaptionLabel("账号缓存：—")
        for label in (self._db_label, self._account_label):
            label.setStyleSheet("color:#66758A;")
            layout.addWidget(label)

        layout.addWidget(CaptionLabel("店铺记录"))
        hint = CaptionLabel("暂未提供按店铺的缓存统计与清理")
        hint.setWordWrap(True)
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hint.setStyleSheet("color:#9AA5B1;")
        layout.addWidget(hint)
        self._store_checks = {}
        self._store_box = QVBoxLayout()
        self._store_box.setSpacing(4)
        layout.addLayout(self._store_box)
        self.empty_label = CaptionLabel("暂无店铺记录")
        self.empty_label.setStyleSheet("color:#9AA5B1;")
        layout.addWidget(self.empty_label)

        row = QHBoxLayout()
        row.addStretch(1)
        self._clear_btn = PushButton("清理已选缓存")
        self._clear_btn.clicked.connect(self._on_clear)
        row.addWidget(self._clear_btn)
        layout.addLayout(row)
        self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_dir_row"):
            direction = (QBoxLayout.Direction.TopToBottom if event.size().width() < 280
                         else QBoxLayout.Direction.LeftToRight)
            if self._dir_row.direction() != direction:
                self._dir_row.setDirection(direction)
        if hasattr(self, "_store_checks"):
            self._update_store_labels(event.size().width())

    def eventFilter(self, watched, event):
        if (isinstance(watched, CheckBox) and watched.property("fullStoreName") is not None
                and event.type() in (QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange,
                                     QEvent.Type.StyleChange, getattr(QEvent.Type, "DevicePixelRatioChange", None))):
            self._update_store_labels(self.width())
        return super().eventFilter(watched, event)

    @staticmethod
    def _wrap_store_label(name, metrics, maximum):
        lines = []
        for paragraph in name.split("\n"):
            # Qt reports UTF-16 boundaries; slice the encoded representation
            # so emoji sequences and combining marks stay in one grapheme.
            encoded = paragraph.encode("utf-16-le")
            boundaries = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, paragraph)
            start = 0
            line = ""
            while (end := boundaries.toNextBoundary()) >= 0:
                cluster = encoded[start * 2:end * 2].decode("utf-16-le")
                start = end
                if line and metrics.horizontalAdvance(line + cluster) > maximum:
                    lines.append(line)
                    line = cluster
                else:
                    line += cluster
            lines.append(line)
        return "\n".join(lines)

    def _update_store_labels(self, width):
        maximum = max(80, width - 72)
        for index in range(self._store_box.count()):
            check = self._store_box.itemAt(index).widget()
            if not isinstance(check, CheckBox):
                continue
            name = check.property("fullStoreName")
            if not isinstance(name, str):
                continue
            text = self._wrap_store_label(name, check.fontMetrics(), maximum)
            if check.text() != text:
                check.setText(text)

    def refresh(self):
        # 清除旧的勾选行
        while self._store_box.count():
            item = self._store_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._store_checks.clear()
        names = _store_names()
        self.empty_label.setText("店铺状态暂不可核验" if names is None else "暂无店铺记录")
        self.empty_label.setVisible(not names)
        for name in names or []:
            check = CheckBox()
            check.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            check.setProperty("fullStoreName", name)
            check.installEventFilter(self)
            check.setAccessibleName(name)
            check.setToolTip(name)
            # Fit long names before the first layout; resize restores the full
            # single-line label whenever the available space permits it.
            check.setText(self._wrap_store_label(name, check.fontMetrics(), 150))
            self._store_checks[name] = check
            self._store_box.addWidget(check)
        self._update_sizes()

    def _update_sizes(self):
        # 运行数据目录包含多类文件，不能据总大小推断各类缓存用量。
        self._db_label.setText("数据库缓存：暂无法统计")
        self._account_label.setText("账号缓存：暂无法统计")

    def _on_change_dir(self):
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.info("运行数据目录", "运行数据目录由客户端固定管理，暂不支持更改。",
                     orient=Qt.Orientation.Horizontal, isClosable=True,
                     position=InfoBarPosition.TOP, duration=2000, parent=self)

    def _on_clear(self):
        checked = any(
            isinstance(self._store_box.itemAt(i).widget(), CheckBox)
            and self._store_box.itemAt(i).widget().isChecked()
            for i in range(self._store_box.count())
        )
        if not checked:
            return
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.warning("暂无法清理", "当前版本暂未接入缓存清理，已保留所选店铺。",
                        orient=Qt.Orientation.Horizontal, isClosable=True,
                        position=InfoBarPosition.TOP, duration=2000, parent=self)


def _compact_ai_switch(name):
    """Reference-inspired compact switch with an accessible control name."""
    switch = SwitchButton()
    switch.setOnText("")
    switch.setOffText("")
    switch.label.hide()
    switch.setSpacing(0)
    switch.setAccessibleName(name)
    switch.indicator.setAccessibleName(name)
    switch.indicator.setToolTip(name)
    switch.setCheckedIndicatorColor(QColor("#00C961"), QColor("#00C961"))
    return switch


class _ResponsiveMarkerInput(LineEdit):
    """Prefer the reference width while fitting a narrow card's content area."""

    def sizeHint(self):
        hint = super().sizeHint()
        parent = self.parentWidget()
        if parent is not None and parent.layout() is not None:
            margins = parent.layout().contentsMargins()
            available = max(0, parent.width() - margins.left() - margins.right())
            hint.setWidth(min(190, available))
        else:
            hint.setWidth(190)
        return hint


class _SettingsMarkerCard(CardWidget):
    """Pale marker strip matching the reference settings page."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#E8EDF3"))
        painter.setBrush(QColor("#F2F5F9"))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 5, 5)


class AutoReplyMarkCard(_SettingsMarkerCard):
    """自动回复标识（AI设置分区，原程序内联）。"""

    save_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        row = FlowLayout(needAni=False)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(16)
        row.setVerticalSpacing(8)
        title = StrongBodyLabel("自动回复标识")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        row.addWidget(title)
        self.enable_switch = _compact_ai_switch("自动回复标识")
        self.enable_switch.setChecked(False)
        row.addWidget(self.enable_switch)
        self.marker_edit = _ResponsiveMarkerInput()
        self.marker_edit.setPlaceholderText("支持 1–16 个字符。")
        self.marker_edit.setMaxLength(16)
        self.marker_edit.setMinimumWidth(0)
        self.marker_edit.setAccessibleName("自动回复标识内容")
        row.addWidget(self.marker_edit)
        self.save_btn = PushButton("保存标识")
        self.save_btn.setAccessibleName("保存自动回复标识")
        self.save_btn.setToolTip("保存自动回复标识，与页面底部“保存并生效”同一保存流程。")
        self.save_btn.clicked.connect(self.save_requested.emit)
        row.addWidget(self.save_btn)
        layout.addLayout(row)
        note = CaptionLabel("保存后的设置是否被当前全店接待读取和用于标识尚未确认。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "marker_edit"):
            self.marker_edit.updateGeometry()

    def getConfig(self):
        return {"auto_reply_marker": {
            "enabled": self.enable_switch.isChecked(),
            "text": self.marker_edit.text().strip(),
        }}

    def setConfig(self, data):
        marker = data.get("auto_reply_marker") or {}
        self.enable_switch.setChecked(bool(marker.get("enabled", False)))
        self.marker_edit.setText(marker.get("text", ""))


class _SettingsSectionCard(CardWidget):
    """Flat white section with a restrained divider, scoped to AI settings."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#FFFFFF"))
        painter.setPen(QColor("#E8EDF3"))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)


class ReplyTimeCard(_SettingsSectionCard):
    """回复时间（AI设置分区）。普通回复延迟 / 首次问候延迟，0-5 秒。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("回复时间")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)
        note = CaptionLabel("回复时间设置保存后是否被当前全店接待使用尚未确认；保存时数值限制在 0–5 秒。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        fields = FlowLayout(needAni=False)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setHorizontalSpacing(36)
        fields.setVerticalSpacing(8)
        layout.addLayout(fields)

        def _field(label_text, default):
            group = QWidget(self)
            row = QHBoxLayout(group)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            lab = CaptionLabel(label_text)
            lab.setStyleSheet("color:#66758A;")
            row.addWidget(lab)
            edit = LineEdit()
            edit.setText(str(default))
            edit.setFixedWidth(80)
            edit.setAccessibleName(label_text)
            lab.setBuddy(edit)
            row.addWidget(edit)
            row.addWidget(CaptionLabel("秒"))
            fields.addWidget(group)
            return edit

        self.normal_edit = _field("普通回复延迟", 3)
        self.first_edit = _field("首次问候延迟", 2)

    def getConfig(self):
        def _clamp(edit, default):
            try:
                v = max(0, min(5, int(float(edit.text()))))
            except (TypeError, ValueError, OverflowError):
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


class HumanCoopCard(_SettingsSectionCard):
    """人机协作（AI设置分区）。人工优先等待 10-120 秒。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(12)
        title = StrongBodyLabel("人机协作")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        self.enable_switch = _compact_ai_switch("人机协作")
        title_row.addWidget(title, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self.enable_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        layout.addLayout(title_row)
        note = CaptionLabel(
            "当前全店接待是否读取本卡人机协作设置尚未确认；店铺的人工优先等待是独立设置，"
            "可在“更多功能 → 回复节奏”查看。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        row = FlowLayout(needAni=False)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(8)
        row.setVerticalSpacing(8)
        label = CaptionLabel("人工优先等待")
        row.addWidget(label)
        self.wait_edit = LineEdit()
        self.wait_edit.setText("30")
        self.wait_edit.setFixedWidth(70)
        self.wait_edit.setAccessibleName("人工优先等待秒数")
        label.setBuddy(self.wait_edit)
        row.addWidget(self.wait_edit)
        row.addWidget(CaptionLabel("秒（10-120）"))
        layout.addLayout(row)

    def getConfig(self):
        try:
            wait = max(10, min(120, int(float(self.wait_edit.text()))))
        except (TypeError, ValueError, OverflowError):
            wait = 30
        return {"human_coop": {"enabled": self.enable_switch.isChecked(),
                               "wait": wait}}

    def setConfig(self, data):
        hc = data.get("human_coop") or {}
        self.enable_switch.setChecked(bool(hc.get("enabled", True)))
        self.wait_edit.setText(str(hc.get("wait", 30)))


class _KeywordLabel(CaptionLabel):
    """Elide a full keyword again after font or device scale changes."""

    def __init__(self, word):
        self._keyword_ready = False
        self._keyword_full = word
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        font = self.font()
        font.setPixelSize(14)
        self.setFont(font)
        self.setToolTip(word)
        self.setAccessibleName(word)
        self._keyword_ready = True
        self._update_elision()

    def _update_elision(self):
        text = self.fontMetrics().elidedText(
            self._keyword_full, Qt.TextElideMode.ElideRight, 150)
        if self.text() != text:
            self.setText(text)

    def event(self, event):
        result = super().event(event)
        if self._keyword_ready and event.type() in (
                QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange,
                QEvent.Type.StyleChange, getattr(QEvent.Type, 'DevicePixelRatioChange', None)):
            self._update_elision()
        return result


class KeywordHandoffCard(_SettingsSectionCard):
    """关键词转人工（AI设置分区）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("关键词转人工")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)
        note = CaptionLabel(
            "当前全店接待是否读取本卡关键词尚未确认；独立的追加风险词配置可在"
            "“更多功能 → 回复节奏”查看，平台转接需以实际结果为准。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        row = FlowLayout(needAni=False)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(8)
        row.setVerticalSpacing(8)
        self.add_preset = PushButton("+ 添加预设词组")
        add_preset = self.add_preset
        add_preset.clicked.connect(lambda: self._add_keyword("发货慢", clear_input=False))
        row.addWidget(add_preset)
        self.clear_btn = PushButton("一键清空")
        self.clear_btn.clicked.connect(self._clear)
        row.addWidget(self.clear_btn)
        layout.addLayout(row)

        # Flowed chips keep keywords visible without consuming a full row each.
        self._keywords_box = FlowLayout(needAni=False)
        self._keywords_box.setContentsMargins(0, 0, 0, 0)
        self._keywords_box.setHorizontalSpacing(8)
        self._keywords_box.setVerticalSpacing(8)
        self.add_key = PushButton("+ 添加关键词")
        self.add_key.setStyleSheet("QPushButton { color: #1769ff; background: #fff; border: 1px dashed #94b4ff; border-radius: 4px; padding: 4px 12px; font-size: 14px; } QPushButton:hover { background: #eef4ff; }")
        self.add_key.clicked.connect(lambda: self._add_keyword(self.add_edit.text().strip()))
        self._keywords_box.addWidget(self.add_key)
        layout.addLayout(self._keywords_box)

        self.add_edit = LineEdit()
        self.add_edit.setPlaceholderText("输入关键词后回车添加")
        self._keyword_draft_revision = 0
        self.add_edit.textChanged.connect(self._keyword_draft_changed)
        self.add_edit.returnPressed.connect(
            lambda: self._add_keyword(self.add_edit.text().strip()))
        layout.addWidget(self.add_edit)
        # When there are no chips the add action follows the preset actions.
        QWidget.setTabOrder(self.clear_btn, self.add_key)
        QWidget.setTabOrder(self.add_key, self.add_edit)
        self._keywords = []
        self._keyword_rows = {}

    def _keyword_draft_changed(self, _text):
        self._keyword_draft_revision += 1

    def _add_keyword(self, word, *, clear_input=True):
        word = (word or "").strip()
        if not word or word in self._keywords:
            return
        # Chips are appended before the add action: insert one focus link,
        # rather than rebuilding the full focus chain for every keyword.
        previous = (self._keyword_rows[self._keywords[-1]][1].findChild(PushButton)
                    if self._keywords else self.clear_btn)
        self._keywords.append(word)
        chip = QFrame()
        chip.setObjectName("keyword-chip")
        chip.setStyleSheet("QFrame#keyword-chip { border: 1px solid #dce4ef; border-radius: 4px; background: #fff; }")
        row = QHBoxLayout(chip)
        row.setContentsMargins(10, 2, 4, 2)
        row.setSpacing(6)
        lab = _KeywordLabel(word)
        row.addWidget(lab)
        rm = PushButton("×")
        rm.setFixedSize(28, 28)
        rm.setStyleSheet("QPushButton { border: none; padding: 0px; min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; background: transparent; color: #8593aa; font-family: 'Microsoft YaHei UI'; font-size: 17px; } QPushButton:hover, QPushButton:focus { color: #1769ff; background: #eef4ff; border-radius: 3px; }")
        rm.setAccessibleName(f"删除关键词：{word}")
        token = object()
        self._keyword_rows[word] = (token, chip)
        rm.clicked.connect(lambda _=False, w=word, t=token: self._remove(w, t))
        row.addWidget(rm)
        # The add action remains the final item in the flow.
        self._keywords_box.insertWidget(self._keywords_box.count() - 1, chip)
        QWidget.setTabOrder(previous, rm)
        QWidget.setTabOrder(rm, self.add_key)
        if clear_input:
            self.add_edit.clear()

    def _remove(self, word, token=None):
        entry = self._keyword_rows.get(word)
        if entry is None or (token is not None and entry[0] is not token):
            return
        chip = entry[1]
        index = next((i for i in range(self._keywords_box.count())
                      if self._keywords_box.itemAt(i).widget() is chip), -1)
        if index < 0:
            return
        self._keyword_rows.pop(word, None)
        if word in self._keywords:
            self._keywords.remove(word)
        self._keywords_box.takeAt(index)
        self._dispose_keyword_row(chip)

    @staticmethod
    def _dispose_keyword_row(chip):
        chip.setEnabled(False)
        chip.hide()
        chip.deleteLater()

    def _clear(self):
        self._keywords.clear()
        self._keyword_rows.clear()
        # Keep the final add control (and current input draft) intact.
        while self._keywords_box.count() > 1:
            chip = self._keywords_box.takeAt(0)
            if chip:
                self._dispose_keyword_row(chip)

    def getConfig(self):
        return {"keyword_handoff": {"keywords": list(self._keywords)}}

    def setConfig(self, data):
        self._clear()
        for word in (data.get("keyword_handoff") or {}).get("keywords", []):
            self._add_keyword(word, clear_input=False)


class HandoffNotifyCard(_SettingsSectionCard):
    """转人工弹窗提示 / 语音提示 / 订单备注（AI设置分区）。"""

    try_voice_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("转人工弹窗提示")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)

        row = FlowLayout(needAni=False)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(8)
        row.setVerticalSpacing(8)
        self.try_btn = PushButton("试听")
        self.try_btn.clicked.connect(self.try_voice_requested.emit)
        row.addWidget(self.try_btn)
        self.voice_switch = SwitchButton()
        row.addWidget(self.voice_switch)
        row.addWidget(CaptionLabel("语音提示"))
        layout.addLayout(row)

        example = CaptionLabel(
            "例如：示例店铺，有新会话需要人工处理，请及时查看。")
        example.setStyleSheet("color:#9AA5B1;")
        example.setWordWrap(True)
        layout.addWidget(example)
        note = CaptionLabel(
            "保存后的语音提示设置是否被当前全店接待读取和用于播报尚未确认。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        layout.addWidget(StrongBodyLabel("订单备注"))
        order_note = CaptionLabel(
            "保存后的备注设置是否被当前全店接待读取和用于识别尚未确认。")
        order_note.setStyleSheet("color:#66758A;")
        order_note.setWordWrap(True)
        layout.addWidget(order_note)
        row2 = QFormLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setHorizontalSpacing(6)
        row2.setVerticalSpacing(8)
        row2.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        controls = QWidget()
        controls_row = QHBoxLayout(controls)
        controls_row.setContentsMargins(0, 0, 0, 0)
        controls_row.setSpacing(6)
        self.note_switch = SwitchButton()
        controls_row.addWidget(self.note_switch)
        controls_row.addWidget(CaptionLabel("自动提交备注"))
        note2 = CaptionLabel("该开关是否接入平台订单备注提交尚未确认，请以平台实际操作及结果为准。")
        note2.setStyleSheet("color:#66758A;")
        note2.setWordWrap(True)
        note2.setMinimumWidth(100)
        row2.addRow(controls, note2)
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


class GlobalFallbackCard(_SettingsSectionCard):
    """全局兜底回复设置（全局兜底设置分区，原程序内联）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        def align_row_label(label, height):
            label.setMinimumHeight(height)
            return label

        enable_panel = QFrame(self)
        enable_panel.setObjectName("globalFallbackEnablePanel")
        enable_panel.setStyleSheet("QFrame#globalFallbackEnablePanel { background:#F2F5F9; border:1px solid #E8EDF3; border-radius:5px; }")
        enable_row = QHBoxLayout(enable_panel)
        enable_row.setContentsMargins(12, 10, 12, 10)
        enable_row.setSpacing(12)
        enable_text = QVBoxLayout()
        enable_text.setSpacing(4)
        enable_title = align_row_label(StrongBodyLabel("启用全局兜底回复"), 22)
        enable_title.setWordWrap(True)
        enable_title.setMinimumWidth(0)
        enable_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        enable_text.addWidget(enable_title)
        scope = CaptionLabel(
            "保存后的全局兜底设置是否被当前全店接待读取和执行尚未确认。")
        scope.setStyleSheet("color:#66758A;")
        scope.setWordWrap(True)
        scope.setMinimumWidth(0)
        scope.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        enable_text.addWidget(scope)
        enable_row.addLayout(enable_text, 1)
        self.enable_switch = _compact_ai_switch("启用全局兜底回复")
        self.enable_switch.indicator.setAccessibleDescription(scope.text())
        self.enable_switch.indicator.setToolTip(scope.text())
        enable_row.addWidget(self.enable_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(enable_panel)

        period = CaptionLabel("兜底回复时间段")
        period.setStyleSheet("color:#66758A;")
        layout.addWidget(period)
        row = FlowLayout(needAni=False)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(12)
        row.setVerticalSpacing(8)
        row.addWidget(align_row_label(CaptionLabel("起始"), 33))
        self.start_edit = LineEdit()
        self.start_edit.setText("00:00:00")
        self.start_edit.setFixedWidth(110)
        row.addWidget(self.start_edit)
        row.addWidget(align_row_label(CaptionLabel("至"), 33))
        row.addWidget(align_row_label(CaptionLabel("结束"), 33))
        self.end_edit = LineEdit()
        self.end_edit.setText("23:59:59")
        self.end_edit.setFixedWidth(110)
        row.addWidget(self.end_edit)
        layout.addLayout(row)

        layout.addWidget(CaptionLabel("兜底回复时间"))
        row2 = FlowLayout(needAni=False)
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setHorizontalSpacing(12)
        row2.setVerticalSpacing(8)
        row2.addWidget(align_row_label(CaptionLabel("收到消息后等待"), 33))
        self.delay_edit = LineEdit()
        self.delay_edit.setText("30")
        self.delay_edit.setFixedWidth(70)
        row2.addWidget(self.delay_edit)
        row2.addWidget(align_row_label(CaptionLabel("秒回复（5-86400）"), 33))
        layout.addLayout(row2)

        ai_row = QHBoxLayout()
        ai_row.setContentsMargins(0, 0, 0, 0)
        ai_row.setSpacing(12)
        ai_row.addWidget(align_row_label(CaptionLabel("是否开启 AI 兜底回复"), 22))
        ai_row.addStretch(1)
        self.ai_switch = _compact_ai_switch("是否开启 AI 兜底回复")
        ai_row.addWidget(self.ai_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(ai_row)
        ai_note = CaptionLabel(
            "AI 兜底、固定文案发送及扣费的实际效果尚未验证。")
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
            "单店与全局兜底设置的优先关系尚未验证。")
        tip.setStyleSheet("color:#B87916;")
        tip.setWordWrap(True)
        layout.addWidget(tip)

    def getConfig(self):
        try:
            delay = max(5, min(86400, int(float(self.delay_edit.text()))))
        except (TypeError, ValueError, OverflowError):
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

    contact_requested = pyqtSignal()
    pay_requested = pyqtSignal()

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
        self._contact_btn.clicked.connect(self.contact_requested.emit)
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
        self.pay_requested.emit()
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.info("购买算力", "支付通道就绪后即可下单；当前请先联系客服开通。",
                     orient=Qt.Orientation.Horizontal, isClosable=True,
                     position=InfoBarPosition.TOP, duration=2500, parent=self)


class MyOrdersCard(CardWidget):
    """我的订单（原程序 myorderscontrol：8 列表格 + 筛选 + 刷新）。"""

    pay_requested = pyqtSignal(str)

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
        self._table.cellClicked.connect(self._on_cell_clicked)
        layout.addWidget(self._table)
        self.refresh()

    def _on_cell_clicked(self, row, column):
        if column != 7:
            return
        action = self._table.item(row, 7)
        if action is None or action.text() != "去支付":
            return
        order_item = self._table.item(row, 0)
        order_no = order_item.text() if order_item is not None else ""
        self.pay_requested.emit(order_no)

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
