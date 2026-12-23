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
from collections import Counter
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit, urlunsplit
from weakref import ref

from qfluentwidgets import (CaptionLabel, CardWidget, CheckBox, FlowLayout, LineEdit,
                            PrimaryPushButton, PushButton, RadioButton,
                            StrongBodyLabel, SwitchButton)
from PyQt6.QtCore import QEvent, QLocale, QSignalBlocker, QTextBoundaryFinder, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QPainter
from PyQt6.QtWidgets import (QBoxLayout, QButtonGroup, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLayout,
                             QLabel, QMessageBox, QSizePolicy, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from core.quota_client import quota_client

_ROOT = Path(__file__).resolve().parents[1]
_FLEET_SNAPSHOT_MAX_AGE = 20
_SITE_PROBE_TIMEOUT_SECONDS = 5.0


def _read_fleet_snapshot():
    """Return the stores, timestamp and receipt check from a fresh local report."""
    try:
        with open(_ROOT / "runtime" / "reception_fleet_status.json",
                  encoding="utf-8") as handle:
            data = json.load(handle)
        updated = datetime.fromisoformat(data["updated_at_utc"])
        age = (datetime.now(timezone.utc) - updated).total_seconds()
        stores = data.get("stores")
        if (data.get("host_state") == "running" and 0 <= age <= _FLEET_SNAPSHOT_MAX_AGE
                and isinstance(stores, list)):
            return stores, updated, data.get("pdd_receipt_recovery")
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _fleet_store_states():
    snapshot = _read_fleet_snapshot()
    return snapshot[0] if snapshot is not None else None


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


class _SoundPreviewFeedback(CaptionLabel):
    _scope = "试听只播放样例提示音，当前提醒设置需保存后生效。"

    def __init__(self, button):
        super().__init__()
        self._button = button
        self.setWordWrap(True)
        self.reset()
        button.clicked.connect(self.preview)

    def reset(self):
        self.clear()
        self.hide()
        self._describe(self._scope)

    def _describe(self, description):
        self._button.setToolTip(description)
        self._button.setAccessibleDescription(description)

    def preview(self):
        try:
            from core.reception_notifier import play_preview_sound
            played = play_preview_sound() is True
        except (ImportError, OSError, RuntimeError):
            played = False
        self.setText("已请求系统播放提示音。" if played else "无法播放提示音，请检查系统声音设置。")
        self.setStyleSheet("color:#66758A;" if played else "color:#A24E18;")
        self._describe(self._scope + self.text())
        self.show()


class CrossShopNoticeCard(CardWidget):
    """Edit the sound and mute preferences consumed by reception notifications."""

    save_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._registry = None
        self._saved_mutes = []
        self._saved_mute_ids = set()
        self._verified_mute_ids = None
        self._mute_edits = {}
        self._store_rows = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        sound_row = FlowLayout(needAni=False)
        sound_row.setContentsMargins(0, 0, 0, 0)
        sound_row.setHorizontalSpacing(12)
        sound_row.setVerticalSpacing(8)
        sound_controls = QWidget()
        switch_row = QHBoxLayout(sound_controls)
        switch_row.setContentsMargins(0, 0, 0, 0)
        switch_row.addWidget(StrongBodyLabel("新消息提示音"))
        self.sound_switch = _compact_ai_switch("开启新消息提示音")
        switch_row.addWidget(self.sound_switch)
        sound_row.addWidget(sound_controls)
        self.preview_btn = PushButton("试听")
        self.preview_btn.setAccessibleName("试听新消息提示音")
        # FlowLayout aligns items to the top of a line. Give the switch group
        # the same minimum height so its label and switch center on the button.
        sound_controls.setMinimumHeight(self.preview_btn.sizeHint().height())
        self._preview_error = _SoundPreviewFeedback(self.preview_btn)
        sound_row.addWidget(self.preview_btn)
        layout.addLayout(sound_row)
        layout.addWidget(self._preview_error)

        self._notice_effect = CaptionLabel()
        self._notice_effect.setStyleSheet("color:#66758A;")
        self._notice_effect.setWordWrap(True)
        layout.addWidget(self._notice_effect)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        frequencies = FlowLayout(needAni=False)
        frequencies.setContentsMargins(0, 0, 0, 0)
        frequencies.setHorizontalSpacing(18)
        frequencies.setVerticalSpacing(8)
        self.radio_realtime = RadioButton("实时提醒")
        self.radio_30min = RadioButton("30分钟一次")
        self.radio_off = RadioButton("不提醒")
        for i, radio in enumerate((self.radio_realtime, self.radio_30min, self.radio_off)):
            self._group.addButton(radio, i)
            frequencies.addWidget(radio)
        layout.addLayout(frequencies)
        self.radio_30min.setChecked(True)
        self._group.buttonToggled.connect(self._update_notice_effect)
        self.sound_switch.checkedChanged.connect(self._update_notice_effect)
        self._update_notice_effect()

        stores_header = QHBoxLayout()
        self._stores_heading = StrongBodyLabel("店铺静音")
        self._stores_heading.hide()
        stores_header.addWidget(self._stores_heading)
        stores_header.addStretch(1)
        self._refresh_btn = PushButton("刷新店铺")
        self._refresh_btn.clicked.connect(self.refresh)
        self._refresh_btn.hide()
        stores_header.addWidget(self._refresh_btn)
        layout.addLayout(stores_header)

        self._store_box = QVBoxLayout()
        self._store_box.setSpacing(6)
        layout.addLayout(self._store_box)
        self._shared_id_note = CaptionLabel("平台店铺 ID 相同的店铺共用静音设置。")
        self._shared_id_note.setWordWrap(True)
        self._shared_id_note.setStyleSheet("color:#66758A;")
        self._shared_id_note.hide()
        layout.addWidget(self._shared_id_note)
        self.empty_label = CaptionLabel("暂无已登录的店铺")
        self.empty_label.setWordWrap(True)
        self.empty_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.empty_label.setStyleSheet("color:#66758A; padding:8px 0;")
        layout.addWidget(self.empty_label)

        self.mute_draft_status = CaptionLabel()
        self.mute_draft_status.setTextFormat(Qt.TextFormat.PlainText)
        self.mute_draft_status.setWordWrap(True)
        self.mute_draft_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.mute_draft_status.hide()
        layout.addWidget(self.mute_draft_status)

        self.saved_status = CaptionLabel("已保存的消息提醒待核验。")
        self.saved_status.setWordWrap(True)
        layout.addWidget(self.saved_status)
        self.save_btn = PrimaryPushButton("保存消息提醒")
        self.save_btn.setToolTip("仅保存提示音、提醒频率和店铺静音设置。")
        self.save_btn.setAccessibleDescription(self.save_btn.toolTip())
        self.save_btn.clicked.connect(self.save_requested.emit)
        layout.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.save_feedback = CaptionLabel("")
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)
        self.sound_switch.checkedChanged.connect(lambda: self.set_save_feedback(""))
        self._group.buttonToggled.connect(lambda: self.set_save_feedback(""))
        self.refresh()

    def _update_notice_effect(self):
        if not self.sound_switch.isChecked():
            effect = "新消息提示音关闭。"
        elif self.radio_off.isChecked():
            effect = "选择「不提醒」时，新消息不会响铃。"
        elif self.radio_realtime.isChecked():
            effect = "抖音和拼多多未静音的店铺会实时响铃。"
        else:
            effect = "抖音和拼多多未静音的店铺每 30 分钟最多响铃一次。"
        self._notice_effect.setText(f"当前选择（保存后生效）\n{effect}")

    def bind_registry(self, registry):
        self._registry = registry
        self._stores_heading.setVisible(registry is not None)
        self._refresh_btn.setVisible(registry is not None)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        if self._registry is None:
            self._show_store_rows({})
            names = _store_names()
            if names is None:
                status = "店铺状态暂不可核验"
            elif names:
                status = "已读取接待快照，暂时无法加载静音设置。店铺接入就绪后可管理静音。"
            else:
                status = "暂无店铺记录"
            self.empty_label.setText(status)
            self.empty_label.show()
            return

        stores = {}
        platforms = {"douyin": "抖音", "pinduoduo": "拼多多"}
        empty = "暂无已核验的抖音或拼多多店铺"
        try:
            sessions = self._registry.list_sessions()
        except (OSError, RuntimeError, ValueError):
            sessions = ()
            empty = "暂时无法读取店铺，请刷新后重试。"
        for session in sessions:
            platform = platforms.get(session["platform"])
            shop_id = session["shop_id"]
            if platform and shop_id and session["identity_verified"]:
                label = f"{session['display_name']} · {platform}"
                stores.setdefault(shop_id, set()).add(label)
        self._show_store_rows(stores)
        self.empty_label.setText(empty)
        self.empty_label.setVisible(not stores)

    def _show_store_rows(self, stores):
        for shop_id in self._store_rows.keys() - stores.keys():
            row, _, _ = self._store_rows.pop(shop_id)
            self._store_box.removeWidget(row)
            row.hide()
            row.deleteLater()
        for shop_id, names in stores.items():
            if shop_id not in self._store_rows:
                row = QWidget()
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(0, 4, 0, 4)
                label = CaptionLabel()
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                row_layout.addWidget(label, 1)
                mute = CheckBox("静音")
                mute.toggled.connect(lambda checked, sid=shop_id, control=mute:
                                     self._set_store_mute(sid, control, checked))
                row_layout.addWidget(mute, 0, Qt.AlignmentFlag.AlignVCenter)
                self._store_box.addWidget(row)
                self._store_rows[shop_id] = row, label, mute
            _, label, mute = self._store_rows[shop_id]
            names = sorted(names)
            description = "\n".join((*names, f"店铺 ID {shop_id}"))
            label.setText(description)
            tooltip = escape(description).replace("\n", "<br>")
            label.setToolTip(f"<qt>{tooltip}</qt>")
            mute.setAccessibleName(f"静音 {'、'.join(names)}，店铺 ID {shop_id}")
            with QSignalBlocker(mute):
                mute.setChecked(self._mute_edits.get(shop_id, shop_id in self._saved_mute_ids))
        self._shared_id_note.setVisible(any(len(names) > 1 for names in stores.values()))
        self._update_mute_draft_status()

    def _set_store_mute(self, shop_id, control, muted):
        current = self._store_rows.get(shop_id)
        if current is None or current[2] is not control:
            return
        if muted == (shop_id in self._saved_mute_ids):
            self._mute_edits.pop(shop_id, None)
        else:
            self._mute_edits[shop_id] = muted
        self.set_save_feedback("")
        self._update_mute_draft_status()

    def _update_mute_draft_status(self):
        desired = {str(shop_id) for shop_id in self.getConfig()["notifications"]["muted_shops"]}
        verified = self._verified_mute_ids
        changed = set(self._mute_edits) if verified is None else desired ^ verified
        message = ""
        if changed:
            hidden = len(changed - self._store_rows.keys())
            if verified is None:
                message = f"保留了 {len(changed)} 个店铺 ID 的静音选择，保存状态待核验。"
                if hidden:
                    message += f"其中 {hidden} 个不在当前店铺列表。"
            else:
                message = f"待保存 {len(changed)} 个店铺 ID 的静音调整。"
                if hidden:
                    message += f"其中 {hidden} 个不在当前店铺列表，仍会随消息提醒保存。"
        details = "\n".join(
            f"店铺 ID {shop_id} · {'设为静音' if shop_id in desired else '取消静音'}"
            for shop_id in sorted(changed)
        )
        self.mute_draft_status.setText(message)
        self.mute_draft_status.setAccessibleDescription(details)
        tooltip = escape(details).replace("\n", "<br>")
        self.mute_draft_status.setToolTip(f"<qt>{tooltip}</qt>" if details else "")
        self.mute_draft_status.setVisible(bool(message))

    def set_saved_status(self, saved_config):
        notifications = saved_config.get("notifications") if isinstance(saved_config, dict) else None
        mutes = notifications.get("muted_shops") if isinstance(notifications, dict) else None
        if (isinstance(saved_config, dict)
                and (notifications is None or isinstance(notifications, dict))
                and (mutes is None or isinstance(mutes, list))):
            self._verified_mute_ids = {str(shop_id) for shop_id in mutes or ()}
        else:
            self._verified_mute_ids = None
        self._update_mute_draft_status()
        if not isinstance(saved_config, dict):
            self.saved_status.setText("已保存的消息提醒待核验。")
            return
        notice = saved_config.get("cross_shop_notice")
        if ((notifications is not None and not isinstance(notifications, dict))
                or (notice is not None and not isinstance(notice, dict))):
            self.saved_status.setText("已保存的消息提醒待核验。")
            return
        sound = (notifications or {}).get("sound_enabled")
        mode = (notice or {}).get("mode")
        if mode is None:
            mode = "30min"
        labels = {"realtime": "实时提醒", "off": "不提醒", "30min": "每店 30 分钟一次"}
        if ((sound is not None and type(sound) is not bool)
                or (mutes is not None and not isinstance(mutes, list))
                or not isinstance(mode, str)):
            self.saved_status.setText("已保存的消息提醒待核验。")
            return
        if mode not in labels:
            effect = "运行时按每店 30 分钟一次提醒。" if sound is True else "提示音当前关闭。"
            self.saved_status.setText(f"已保存的提醒频率待核验。{effect}")
            return
        if sound is None:
            self.saved_status.setText("新消息提示音默认关闭。要启用，请打开提示音、选择提醒频率并保存。")
            return
        if not sound:
            self.saved_status.setText("已保存：提示音开关关闭。")
        elif mode == "off":
            self.saved_status.setText("已保存：提示音开关开启，提醒频率为「不提醒」。")
        else:
            self.saved_status.setText(f"消息提示音已保存为{labels[mode]}。")

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))
        self.save_btn.setAccessibleDescription(self.save_btn.toolTip() + text)

    def getConfig(self):
        mode = ("realtime" if self.radio_realtime.isChecked()
                else "off" if self.radio_off.isChecked() else "30min")
        muted = [value for value in self._saved_mutes if self._mute_edits.get(str(value), True)]
        muted.extend(shop_id for shop_id, edited in self._mute_edits.items() if edited)
        return {
            "cross_shop_notice": {"mode": mode},
            "notifications": {"sound_enabled": self.sound_switch.isChecked(), "muted_shops": muted},
        }

    def setConfig(self, data):
        notice = data.get("cross_shop_notice")
        mode = notice.get("mode") if isinstance(notice, dict) else None
        selected = {"realtime": self.radio_realtime, "off": self.radio_off}
        (selected.get(mode, self.radio_30min) if isinstance(mode, str) else self.radio_30min).setChecked(True)
        self._preview_error.reset()
        notifications = data.get("notifications")
        notifications = notifications if isinstance(notifications, dict) else {}
        self.sound_switch.setChecked(notifications.get("sound_enabled") is True)
        mutes = notifications.get("muted_shops")
        self._saved_mutes = list(mutes) if isinstance(mutes, list) else []
        self._saved_mute_ids = {str(value) for value in self._saved_mutes}
        self._mute_edits.clear()
        for shop_id, (_, _, mute) in self._store_rows.items():
            with QSignalBlocker(mute):
                mute.setChecked(shop_id in self._saved_mute_ids)
        self._update_mute_draft_status()


def _diagnostic_origin(address: object) -> str | None:
    """Use the site root so path credentials and URL parameters stay local."""
    if not isinstance(address, str):
        return None
    try:
        site = urlsplit(address)
        port = site.port
        if (site.scheme not in ("http", "https") or not site.hostname or site.username is not None
                or port == 0 or any(char.isspace() for char in site.netloc)):
            return None
    except ValueError:
        return None
    authority = f"[{site.hostname}]" if ":" in site.hostname else site.hostname
    if port is not None and (site.scheme, port) not in (("http", 80), ("https", 443)):
        authority = f"{authority}:{port}"
    return urlunsplit((site.scheme, authority, "/", "", ""))


async def _probe_diagnostic_sites(origins: list[str]) -> dict[str, str]:
    import asyncio
    import httpx

    async with httpx.AsyncClient(timeout=_SITE_PROBE_TIMEOUT_SECONDS, follow_redirects=False) as client:
        async def probe(origin):
            started = monotonic()
            try:
                request = client.build_request("GET", origin)
                request.headers.pop("cookie", None)
                response = await asyncio.wait_for(client.send(request, stream=True),
                                                  timeout=_SITE_PROBE_TIMEOUT_SECONDS)
                try:
                    elapsed = round((monotonic() - started) * 1000)
                    return f"已响应（HTTP {response.status_code} · {elapsed} ms）"
                finally:
                    await response.aclose()
            except (httpx.TimeoutException, TimeoutError):
                return "请求超时"
            except httpx.InvalidURL:
                return "站点地址无效"
            except httpx.RequestError:
                return "无法连接"

        return dict(zip(origins, await asyncio.gather(*(probe(origin) for origin in origins))))


_DIAGNOSTIC_PAGE_LABELS = {
    "ready": "页面已加载",
    "loading": "页面加载中",
    "error": "页面加载失败",
    "not_opened": "页面未打开",
}
_DIAGNOSTIC_RECEPTION_LABELS = {
    "LISTENING": "监听中",
    "RECONNECTING": "正在重连",
    "AWAITING_LOGIN": "等待平台登录",
    "INITIALIZING": "正在核对账号和消息源",
    "PAUSED": "已暂停接待",
    "OFF": "未开启接待",
    "FAILED": "接待异常",
    "BLOCKED": "接待受阻",
    "UNAVAILABLE": "接待状态待核验",
}
_DIAGNOSTIC_REVIEW_REASONS = {
    "RECEIVE_RESULT_UNVERIFIED": "接收结果待核验",
    "STORE_DELIVERY_UNVERIFIED": "发送结果待核验",
    "DELIVERY_UNVERIFIED": "发送结果待核验",
    "ACCOUNT_MISMATCH": "扫码账号与店铺不匹配",
    "PAGE_LOAD_FAILED": "平台页面加载失败",
    "STARTUP_WAIT_RETRY": "接待启动超时，接待尚未恢复，请核对接待页",
    "RECOVERY_BINDING_CHANGED": "恢复接待前需重新核验当前店铺页面",
    "RECOVERY_BACKEND_STOPPED": "接待服务已停止，需重新核验后接入",
    "RECOVERY_CLEANUP_UNCONFIRMED": "旧接收连接清理待核验",
    "RECOVERY_CAUSE_REJECTED": "自动重连条件未通过核验，请检查店铺接待页",
    "SOURCE_OR_PAGE_NOT_READY": "接待页面或消息源未就绪",
    "SCOPE_OR_CONTROLLER_CHANGED": "店铺会话或接待连接已变化，需重新核验",
}
_DIAGNOSTIC_SOURCE_REASONS = {
    "SCOPE_CHANGED": "消息源对应的店铺会话已变化",
    "CLEANUP_UNCONFIRMED": "旧接收连接清理待核验",
    "DECODER_CLEANUP_UNCONFIRMED": "消息解码连接清理待核验",
    "RECEIVE_RESULT_UNVERIFIED": "接收结果待核验",
}


class _DiagnosticLabel(CaptionLabel):
    def setText(self, text):
        # QLabel's height-for-width can include the previous minimum height.
        self.setMinimumHeight(0)
        super().setText(text)
        self._update_wrapped_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.setMinimumHeight(0)
            self._update_wrapped_height()

    def _update_wrapped_height(self):
        height = max(0, self.heightForWidth(self.width())) if self.text() and self.width() else 0
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)


class NetworkDiagnosticsCard(CardWidget):
    """Check configured site responses and show the separate reception snapshot."""

    _worker_result = pyqtSignal(str)
    _result_ready = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._registry = None
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        self._probe_btn = PrimaryPushButton("开始检测")
        self._probe_btn.clicked.connect(self.refresh)
        layout.addWidget(self._probe_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self._probe_started_at = None
        self._result_label = _DiagnosticLabel("点击「开始检测」查看接待站点、模型地址和服务端响应。")
        self._result_label.setStyleSheet("color:#66758A;")
        self._result_label.setTextFormat(Qt.TextFormat.PlainText)
        self._result_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._result_label.setWordWrap(True)
        self._result_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._result_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        layout.addWidget(self._result_label)
        model_scope = CaptionLabel("站点检测读取已配置地址的站点根路径响应。模型权限、计费和生成结果可通过本页的已保存模型测试核对。")
        model_scope.setWordWrap(True)
        model_scope.setMinimumWidth(0)
        model_scope.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(model_scope)

        layout.addWidget(StrongBodyLabel("本机接待状态"))
        actions = FlowLayout(needAni=False)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setHorizontalSpacing(8)
        actions.setVerticalSpacing(8)
        self.reception_status_button = PushButton("刷新接待状态", self)
        self.reception_status_button.setToolTip("读取最近一次本机接待快照。")
        self.reception_status_button.setAccessibleDescription(self.reception_status_button.toolTip())
        self.reception_status_button.clicked.connect(self.refresh_reception_status)
        actions.addWidget(self.reception_status_button)
        self.shop_attention_button = PushButton("查看待核对店铺", self)
        self.shop_attention_button.setToolTip("在店铺管理查看实时待核对列表。下方统计来自最近一次本机快照。")
        self.shop_attention_button.hide()
        actions.addWidget(self.shop_attention_button)
        self.login_attention_button = PushButton("查看待登录店铺", self)
        self.login_attention_button.hide()
        actions.addWidget(self.login_attention_button)
        self.receipt_ledger_button = PushButton("查看拼多多待核验回执", self)
        self.receipt_ledger_button.setToolTip("打开拼多多待核验回执列表，以便核对平台是否确认发送。")
        self.receipt_ledger_button.setAccessibleDescription(self.receipt_ledger_button.toolTip())
        self.receipt_ledger_button.hide()
        actions.addWidget(self.receipt_ledger_button)
        self.douyin_receipt_ledger_button = PushButton("查看抖音待核验回执", self)
        self.douyin_receipt_ledger_button.setToolTip("打开抖音待核验回执列表，以便核对平台是否确认发送。")
        self.douyin_receipt_ledger_button.setAccessibleDescription(self.douyin_receipt_ledger_button.toolTip())
        self.douyin_receipt_ledger_button.hide()
        actions.addWidget(self.douyin_receipt_ledger_button)
        self.human_followups_button = PushButton("查看人工跟进", self)
        self.human_followups_button.hide()
        actions.addWidget(self.human_followups_button)
        layout.addLayout(actions)
        self.shop_attention_feedback = CaptionLabel()
        self.shop_attention_feedback.setWordWrap(True)
        self.shop_attention_feedback.setStyleSheet("color:#A45A00;")
        self.shop_attention_feedback.hide()
        layout.addWidget(self.shop_attention_feedback)
        self._reception_status_label = _DiagnosticLabel("正在读取本机接待状态。")
        self._reception_status_label.setStyleSheet("color:#66758A;")
        self._reception_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self._reception_status_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._reception_status_label.setWordWrap(True)
        self._reception_status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._reception_status_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        layout.addWidget(self._reception_status_label)
        layout.addStretch(1)

        self._reception_status_timer = QTimer(self)
        self._reception_status_timer.setInterval(5000)
        self._reception_status_timer.timeout.connect(self.refresh_reception_status)
        self._worker_result.connect(self._apply_results, Qt.ConnectionType.QueuedConnection)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_reception_status()
        self._reception_status_timer.start()

    def hideEvent(self, event):
        self._reception_status_timer.stop()
        super().hideEvent(event)

    def bind_registry(self, registry):
        self._registry = registry

    def bind_shop_attention(self, open_shop_attention):
        self.shop_attention_button.clicked.connect(open_shop_attention)
        self.shop_attention_button.show()

    def bind_login_attention(self, open_login_attention):
        self.login_attention_button.clicked.connect(open_login_attention)
        self.login_attention_button.show()

    def bind_receipt_ledger(self, open_receipt_ledger):
        self.receipt_ledger_button.clicked.connect(open_receipt_ledger)
        self.receipt_ledger_button.show()

    def bind_douyin_receipt_ledger(self, open_receipt_ledger):
        self.douyin_receipt_ledger_button.clicked.connect(open_receipt_ledger)
        self.douyin_receipt_ledger_button.show()

    def bind_human_followups(self, open_human_followups):
        self.human_followups_button.clicked.connect(open_human_followups)
        self.human_followups_button.show()

    def refresh(self):
        if not self._probe_btn.isEnabled():
            return
        self.refresh_reception_status()
        self._probe_btn.setEnabled(False)
        self._probe_started_at = datetime.now().astimezone()
        self._result_label.setText("正在检测接待站点和服务响应…")
        try:
            threading.Thread(target=self._run_detection, args=(self._registry,),
                             name="network-diagnostics", daemon=True).start()
        except RuntimeError:
            self._apply_results("无法启动检测，请稍后重试。")

    def _run_detection(self, registry):
        try:
            result = self._read_results(registry)
        except Exception:
            result = "站点或服务检测未完成，请稍后重试。"
        try:
            self._worker_result.emit(result)
        except RuntimeError:
            # The window may have closed before the background check finished.
            pass

    @staticmethod
    def _site_results(registry):
        targets = []
        lines = ["站点 HTTP 响应（按配置地址检查）"]
        if registry is not None:
            try:
                platforms = registry.platforms()
                platform_keys = dict.fromkeys(session["platform"] for session in registry.list_sessions())
                for key in platform_keys:
                    platform = platforms.get(key, {})
                    targets.append((platform.get("name") or key, _diagnostic_origin(platform.get("entry_url"))))
            except (AttributeError, OSError, RuntimeError, ValueError, KeyError, TypeError):
                lines.append("接待站点：平台列表读取失败")
            else:
                if not platform_keys:
                    lines.append("接待站点：暂无已添加店铺")
        else:
            lines.append("接待站点：平台列表暂不可用")
        try:
            from config import get_config
            base = get_config("llm.api_base", "")
        except Exception:
            lines.append("模型站点：无法读取已保存的地址")
        else:
            if base:
                targets.append(("模型站点", _diagnostic_origin(base)))
            else:
                lines.append("模型站点：尚未保存地址")

        try:
            from config import get_config
            fallback_enabled = get_config("llm.fallback.enabled", False) is True
            fallback_base = get_config("llm.fallback.api_base", "") if fallback_enabled else ""
        except Exception:
            lines.append("兜底模型站点：无法读取已保存的设置")
        else:
            if fallback_enabled and fallback_base:
                targets.append(("兜底模型站点", _diagnostic_origin(fallback_base)))
            elif fallback_enabled:
                lines.append("兜底模型站点：未保存自定义地址，可使用下方测试生成验证。")

        origins = list(dict.fromkeys(origin for _, origin in targets if origin is not None))
        responses = {}
        if origins:
            try:
                import asyncio
                responses = asyncio.run(_probe_diagnostic_sites(origins))
            except Exception:
                pass
        for name, origin in targets:
            result = "没有可检测的站点地址" if origin is None else responses.get(origin, "检测未完成")
            lines.append(f"{name} · {result}")
        return lines

    @staticmethod
    def _read_results(registry=None):
        lines = NetworkDiagnosticsCard._site_results(registry)
        lines.append("")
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
        lines.append(f"JEV 决策建议 · {detail}")
        lines.append("JEV 用于提供建议。自动回复以生成结果和实际发送条件为准。")
        return "\n".join(lines)

    def refresh_reception_status(self):
        try:
            snapshot = _read_fleet_snapshot()
        except (OSError, RuntimeError, ValueError, TypeError):
            snapshot = None
        if snapshot is None:
            text = f"接待状态待核对。未读到最近 {_FLEET_SNAPSHOT_MAX_AGE} 秒内可用的本机快照。"
        else:
            stores, updated, pdd_recovery = snapshot
            sampled = updated.astimezone().strftime("%m-%d %H:%M:%S")
            listeners = [store for store in stores if self._is_verified_listener(store)]
            listening = len(listeners)
            summary = f"快照时间 {sampled} · 已核验监听 {listening}/{len(stores)} 家"
            platform_labels = (("douyin", "抖音飞鸽"), ("pinduoduo", "拼多多"))
            platform_counts = []
            for platform, name in platform_labels:
                rows = [store for store in stores if isinstance(store, dict) and store.get("platform") == platform]
                if rows:
                    verified = sum(self._is_verified_listener(store) for store in rows)
                    platform_counts.append(f"{name} {verified}/{len(rows)} 家")
            headings = [summary]
            if platform_counts:
                headings.append(" · ".join(platform_counts))
            callback_counts = []
            for store in listeners:
                runtime = store.get("runtime")
                count = runtime.get("realtime_buyer_callback_count") if isinstance(runtime, dict) else None
                count = count if type(count) is int and 0 <= count <= 100000000 else None
                callback_counts.append((store.get("platform"), count))
            known_counts = [count for _, count in callback_counts if count is not None]
            unknown_count = listening - len(known_counts)
            if unknown_count:
                headings.append(f"{unknown_count} 家已核验监听店铺暂无实时买家回调计数。")
            elif listening and not any(known_counts):
                headings.append("当前已核验监听的店铺，本轮尚无实时买家回调。")
            if unknown_count or any(known_counts):
                for platform, name in platform_labels:
                    counts = [count for source, count in callback_counts if source == platform]
                    if counts and all(count == 0 for count in counts):
                        headings.append(f"{name} · {len(counts)} 家已核验监听店铺，本轮尚无实时买家回调。")
            states = [store.get("reception_state") for store in stores if isinstance(store, dict)]
            saved_on_inactive = sum(
                isinstance(store, dict) and store.get("reception_state") == "OFF"
                and store.get("auto_preference") is True
                for store in stores
            )
            progress = []
            for label, group in (
                ("准备中", ("INITIALIZING",)),
                ("重连中", ("RECONNECTING",)),
                ("等待登录", ("AWAITING_LOGIN",)),
                ("已暂停", ("PAUSED",)),
                ("接待受阻", ("FAILED", "BLOCKED")),
                ("未开启接待", ("OFF",)),
            ):
                count = sum(state in group for state in states)
                if group == ("OFF",):
                    count -= saved_on_inactive
                if count:
                    progress.append(f"{label} {count} 家")
            if saved_on_inactive:
                progress.append(f"已保存接待开启偏好，尚未运行 {saved_on_inactive} 家")
            if progress:
                headings.append(" · ".join(progress))
            in_flight_rows = [store for store in stores if isinstance(store, dict)
                              and isinstance(store.get("runtime"), dict)
                              and store["runtime"].get("in_flight") is True]
            in_flight = sum(self._is_verified_listener(store) for store in in_flight_rows)
            if in_flight:
                headings.append(f"有在途接待任务 {in_flight} 家")
            unverified_in_flight = len(in_flight_rows) - in_flight
            if unverified_in_flight:
                headings.append(f"有在途记录，当前状态待核对 {unverified_in_flight} 家")
            manual_counts = [self._needs_human_count(store) for store in stores]
            if any(manual_counts):
                affected = sum(count > 0 for count in manual_counts)
                headings.append(f"{affected} 家店铺共有 {sum(manual_counts)} 项回复任务需人工核对")
            if isinstance(pdd_recovery, dict):
                receipt_state = pdd_recovery.get("state")
                receipt_label = {
                    "CHECKING_ACCOUNT": "正在核对回执对应的账号",
                    "CHECKING_HISTORY": "正在回查平台会话历史",
                    "WAITING_PLATFORM": "等待平台返回回执核对结果",
                    "SOME_RETRY_DELAY": "回执待核验，等待下次回查",
                    "READ_UNVERIFIED": "历史回查尚未确认送达",
                }.get(receipt_state if isinstance(receipt_state, str) else "")
                if receipt_label:
                    last_reason = pdd_recovery.get("last_reason")
                    if pdd_recovery.get("last_result") == "UNVERIFIED" and isinstance(last_reason, str):
                        detail = {
                            "RECEIPT_HISTORY_TIMEOUT": "读取历史超时",
                            "RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED": "回查会话上下文变化或过期",
                            "RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS": "历史中未找到可唯一确认的出站记录",
                            "RECEIPT_OUTBOUND_ORDER_UNVERIFIED": "无法核对出站消息在会话中的顺序",
                        }.get(last_reason)
                        if detail:
                            receipt_label += f" · 上次回查{detail}"
                    headings.append(f"拼多多历史回执 · {receipt_label}")
            headings.append("监听统计来自上述时间点的快照。待回复覆盖和回复送达需另行核验。")
            text = "\n".join((*headings, *self._describe_reception_stores(stores)))
        label = self._reception_status_label
        if text == label.text():
            return
        selected = label.selectedText()
        offset = label.selectionStart()
        label.setText(text)
        # Recalculate the card's minimum size before callers scroll to the
        # refreshed status, including when the action buttons wrap onto a new row.
        self.layout().invalidate()
        self.layout().activate()
        if selected:
            label.setSelection(0, 0)
            # QLabel offsets count UTF-16 code units, including surrogate pairs.
            new_text = text.encode("utf-16-le")
            selected_text = selected.encode("utf-16-le")
            width = len(selected_text)
            index = offset * 2
            if new_text[index:index + width] != selected_text:
                index = new_text.find(selected_text)
                if index < 0 or index % 2 or new_text.find(selected_text, index + 2) >= 0:
                    return
            label.setSelection(index // 2, width // 2)

    @staticmethod
    def _is_verified_listener(store):
        return (isinstance(store, dict) and store.get("reception_state") == "LISTENING"
                and store.get("renderer_suspended") is not True
                and store.get("route") != "login"
                and store.get("live_browser_identity") == "verified"
                and isinstance(store.get("source"), dict) and store["source"].get("ready") is True)

    @staticmethod
    def _needs_human_count(store):
        obligations = store.get("obligations") if isinstance(store, dict) else None
        count = obligations.get("needs_human") if isinstance(obligations, dict) else None
        return count if type(count) is int and count > 0 else 0

    @staticmethod
    def _describe_reception_stores(stores):
        lines = []
        incomplete = False
        valid_count = 0
        for store in stores:
            if not isinstance(store, dict):
                incomplete = True
                continue
            alias, platform, page, state = (
                value if isinstance(value, str) and value.strip() else "待核验"
                for value in (store.get("alias"), store.get("platform"), store.get("page_state"),
                              store.get("reception_state"))
            )
            fleet = store.get("fleet")
            runtime = store.get("runtime")
            source = store.get("source")
            page_label = _DIAGNOSTIC_PAGE_LABELS.get(page)
            state_label = _DIAGNOSTIC_RECEPTION_LABELS.get(state)
            verified_listener = NetworkDiagnosticsCard._is_verified_listener(store)
            if state == "LISTENING" and not verified_listener:
                state_label = "监听待核验"
                identity = store.get("live_browser_identity")
                if identity == "unverified":
                    state_label += " · 当前账号待核验"
                elif identity == "mismatch":
                    state_label += " · 当前账号与店铺绑定不一致"
                if (identity not in ("unverified", "mismatch", "verified") or not isinstance(source, dict)
                        or type(source.get("ready")) is not bool):
                    incomplete = True
            if ("待核验" in (alias, platform) or page_label is None or state_label is None
                    or not isinstance(fleet, dict)):
                incomplete = True
            platform_label = {"douyin": "抖音飞鸽", "pinduoduo": "拼多多", "other": "其他平台"}.get(
                platform, "平台待核验")
            if page == "ready" and store.get("route") == "login":
                page_label = "平台登录页"
            if store.get("renderer_suspended") is True:
                page_label = "页面已挂起"
            if state == "INITIALIZING" and page == "ready" and store.get("route") != "login":
                identity = store.get("live_browser_identity")
                if identity == "mismatch":
                    state_label = "当前账号与店铺绑定不一致 · 请核对登录账号"
                elif identity == "unverified":
                    state_label = "当前账号尚未核验"
                elif identity == "verified":
                    state_label = ("本店账号已核验 · 正在建立消息监听基线" if isinstance(fleet, dict)
                                   and fleet.get("reason") == "BACKEND_BASELINE_PENDING"
                                   else "本店账号已核验 · 等待消息源就绪")
            if ((verified_listener or state == "INITIALIZING") and isinstance(fleet, dict)
                    and fleet.get("reason") == "BACKEND_DELIVERY_PENDING"):
                state_label = f"{state_label} · 出站任务处理中"
            elif (verified_listener and isinstance(runtime, dict)
                  and runtime.get("in_flight") is True):
                progress_label = ("接待任务已交接，处理中" if runtime.get("reason") == "EXISTING_CONTROLLER_OWNS_REPLY"
                                  else "接待任务处理中")
                state_label = f"{state_label} · {progress_label}"
            elif (verified_listener and isinstance(runtime, dict)
                  and runtime.get("reason") == "OBLIGATION_AWAITING_CONFIRMATION"):
                state_label = f"{state_label} · 已有发送待确认，暂不重复发送"
            elif (platform == "pinduoduo" and verified_listener and isinstance(runtime, dict)
                  and runtime.get("reason") == "PDD_SILENT_RECOMMENDATION_NEEDS_HUMAN"):
                state_label = f"{state_label} · 平台面板候选待人工核对"
            elif (verified_listener and isinstance(runtime, dict)
                  and runtime.get("reason") == "EVENT_NOT_ADMITTED"):
                state_label = f"{state_label} · 最近一条进线未进入自动回复队列"
            callbacks = runtime.get("realtime_buyer_callback_count") if isinstance(runtime, dict) else None
            if verified_listener and type(callbacks) is int and 0 <= callbacks <= 100000000:
                state_label = f"{state_label} · 本轮收到 {callbacks} 次买家实时回调"
            pending = runtime.get("pending_replies") if isinstance(runtime, dict) else None
            if verified_listener and isinstance(pending, dict):
                count = pending.get("candidate_count")
                coverage = pending.get("coverage")
                coverage_label = {
                    "LOADED_CACHE": "已加载会话",
                    "PANEL_FIRST_PAGE": "待回复面板首页",
                    "PARTIAL_SAMPLE": "部分扫描",
                }.get(coverage) if isinstance(coverage, str) else None
                if (coverage == "PARTIAL_SAMPLE" and pending.get("phase") == "SOURCE_MANAGED"
                        and type(count) is int and count == 0):
                    state_label = f"{state_label} · 消息源仅抽查部分会话"
                elif coverage_label and type(count) is int and 0 <= count <= 1000000000:
                    if count > 0:
                        state_label = f"{state_label} · {coverage_label}发现 {count} 条待回复候选"
                    elif pending.get("phase") == "READY":
                        state_label = f"{state_label} · {coverage_label}待回复候选 0 条"
            if state in ("FAILED", "BLOCKED", "OFF", "PAUSED") and isinstance(fleet, dict):
                reason = fleet.get("reason")
                reason_label = _DIAGNOSTIC_REVIEW_REASONS.get(reason if isinstance(reason, str) else "")
                if not reason_label and state == "PAUSED" and isinstance(runtime, dict):
                    if runtime.get("phase") == "PAUSED" and runtime.get("reason") == "SCOPE_OR_CONTROLLER_CHANGED":
                        reason_label = _DIAGNOSTIC_REVIEW_REASONS["SCOPE_OR_CONTROLLER_CHANGED"]
                state_label = reason_label or state_label
                if (fleet.get("phase") in ("OFF", "PAUSED", "BLOCKED")
                        and fleet.get("recovery_phase") == "BLOCKED"):
                    recovery_reason = fleet.get("recovery_reason")
                    recovery_label = _DIAGNOSTIC_REVIEW_REASONS.get(
                        recovery_reason if isinstance(recovery_reason, str) else "")
                    if recovery_reason == "STARTUP_WAIT_RETRY" and page == "ready" and store.get("route") == "chat_url":
                        identity = store.get("live_browser_identity")
                        if identity == "unverified":
                            recovery_label = "接待启动超时，当前账号尚未核验"
                        elif identity == "mismatch":
                            recovery_label = "接待启动超时，当前账号与店铺绑定不一致，请核对登录账号"
                        else:
                            recovery_label = "接待启动超时，页面已就绪，请在店铺管理核对接待状态"
                    if recovery_label and reason_label and recovery_label != reason_label:
                        state_label = f"{reason_label} · {recovery_label}"
                    else:
                        state_label = recovery_label or reason_label or "接待受阻"
                if (state == "PAUSED" or fleet.get("phase") == "PAUSED") and state_label != "已暂停接待":
                    state_label = f"{state_label} · 已暂停接待"
                elif (state == "OFF" and store.get("auto_preference") is True
                      and fleet.get("recovery_phase") != "BLOCKED"):
                    state_label = f"{state_label} · 已保存开启偏好"
            if state == "RECONNECTING" and isinstance(fleet, dict):
                recovery_phase = fleet.get("recovery_phase")
                if recovery_phase == "RETRY_WAIT":
                    retry_delay = fleet.get("retry_in_seconds")
                    if type(retry_delay) is int and 0 < retry_delay <= 30:
                        state_label = f"{state_label} · 快照时距下次重试约 {retry_delay} 秒"
                    else:
                        state_label = f"{state_label} · 等待自动重试"
                elif recovery_phase == "WAIT_CLEANUP":
                    state_label = f"{state_label} · 等待原连接退出"
                elif recovery_phase == "WAIT_PROOF":
                    state_label = f"{state_label} · 正在重新核对店铺登录与消息源"
            if not verified_listener and state in ("LISTENING", "INITIALIZING", "RECONNECTING", "FAILED",
                                                   "BLOCKED", "PAUSED"):
                if isinstance(source, dict) and source.get("ready") is False:
                    reason = source.get("reason")
                    source_label = _DIAGNOSTIC_SOURCE_REASONS.get(reason) if isinstance(reason, str) else None
                    if source_label and source_label not in (state_label or ""):
                        state_label = f"{state_label} · {source_label}"
                    if reason == "RECEIVE_RESULT_UNVERIFIED" and source.get("cleanup_confirmed") is True:
                        state_label = f"{state_label} · 旧接收连接清理已确认"
                    detail = source.get("receive_unverified_detail")
                    if (reason == "RECEIVE_RESULT_UNVERIFIED" and isinstance(detail, dict)
                            and detail.get("action") == "stop"
                            and detail.get("check") == "cleanup_scope_unverified"):
                        state_label = f"{state_label} · 首次停止旧连接时未能核对原接待范围"
                    if (source.get("phase") == "BLOCKED" and source.get("cleanup_confirmed") is False
                            and "旧接收连接清理待核验" not in (state_label or "")):
                        stop_unverified = (isinstance(detail, dict) and detail.get("action") == "stop"
                                           and detail.get("check") in ("native_source_result_unverified",
                                                                       "stop_cleanup_unverified",
                                                                       "original_run_unverified"))
                        cleanup_label = ("旧接收连接停止回执待核验" if stop_unverified
                                         else "旧接收连接清理待核验")
                        state_label = f"{state_label} · {cleanup_label}"
                    failure = source.get("last_source_failure")
                    if isinstance(failure, dict) and failure.get("check") == "native_source_callback_timeout":
                        action = failure.get("action")
                        step = {"preflight": "预检", "start": "启动", "poll": "轮询", "stop": "停止"}.get(
                            action if isinstance(action, str) else "")
                        if step is not None:
                            state_label = f"{state_label} · 最近一次消息源{step}回调超时"
                    elif (isinstance(failure, dict) and failure.get("action") == "poll"
                          and failure.get("check") == "native_source_poll_renderer_rejected"):
                        diagnostics = failure.get("diagnostics")
                        note = ("轮询时当前页面的消息监听尚未启动"
                                if isinstance(diagnostics, list) and "INGRESS_NOT_STARTED" in diagnostics
                                else "最近一次消息源轮询被页面拒绝")
                        state_label = f"{state_label} · {note}"
            outcome = store.get("last_outcome")
            last_result = {
                "CANCELLED": "最近一次处理已取消",
                "DRAFT_REVIEW": "最近一次回复候选需人工核对",
                "ERROR": "最近一次接待处理异常，请核对会话",
                "NOT_SENT": "最近一次回复未发送",
                "SENT_UNVERIFIED": "最近一次回复待平台确认",
            }.get(outcome if isinstance(outcome, str) else "", "")
            line = (f"{alias}（{platform_label}） · {page_label or '页面状态待核验'}"
                    f" · {state_label or '接待状态待核验'}")
            if last_result:
                line += f" · {last_result}"
            decision = store.get("decision")
            if isinstance(decision, dict) and decision.get("jve_mode") == "advisory":
                verdict = decision.get("last_candidate_verdict")
                available = verdict.get("available") if isinstance(verdict, dict) else None
                if available is True:
                    line += " · 最近缓存候选的 JEV 建议已取得"
                elif available is False:
                    line += " · 最近缓存候选的 JEV 建议不可用"
            needs_human = NetworkDiagnosticsCard._needs_human_count(store)
            if needs_human:
                line += f" · {needs_human} 项回复任务需人工核对"
            lines.append(line)
            valid_count += 1
        if not stores:
            lines.append("快照内暂无店铺")
        elif not valid_count:
            lines.append("暂无可用店铺状态快照")
        if incomplete:
            lines.append("部分店铺状态快照无法完整读取")
        return lines

    def _apply_results(self, text):
        if self._probe_started_at is not None:
            started = self._probe_started_at.strftime("%Y-%m-%d %H:%M:%S")
            text = f"检测发起时间  {started}（本机时间）\n\n{text}"
            self._probe_started_at = None
        self._result_label.setText(text)
        self._probe_btn.setEnabled(True)
        self._result_ready.emit(text)


class CacheManageCard(CardWidget):
    """Inspect and request cache maintenance for individual shop browsers."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._maintenance = None
        self._selection_after_read_error = set()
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
        dir_label.setBuddy(self._dir_value)
        self._dir_value.setAccessibleName("运行数据目录")
        self._dir_value.setText(str(_ROOT / "runtime"))
        self._dir_value.setCursorPosition(0)
        self._dir_value.setToolTip(self._dir_value.text())
        self._dir_value.setReadOnly(True)
        self._dir_value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        dir_controls_layout.addWidget(self._dir_value, 1)
        self._open_directory_btn = PushButton("打开目录")
        self._open_directory_btn.clicked.connect(self._open_data_directory)
        dir_controls_layout.addWidget(self._open_directory_btn)
        dir_row.addWidget(dir_label)
        dir_row.addWidget(dir_controls, 1)
        layout.addLayout(dir_row)

        self._db_label = CaptionLabel("数据库缓存：—")
        self._account_label = CaptionLabel("账号缓存：—")
        for label in (self._db_label, self._account_label):
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setStyleSheet("color:#66758A;")
            layout.addWidget(label)
        self._db_label.setToolTip("统计当前配置的知识库 SQLite 文件及其事务文件的逻辑大小。")
        self._account_label.setToolTip("统计已登记内置浏览器店铺的资料目录及其中的常规文件。")

        usage_header = QHBoxLayout()
        self._store_heading = CaptionLabel("店铺记录")
        usage_header.addWidget(self._store_heading)
        self._usage_summary = CaptionLabel()
        self._usage_summary.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._usage_summary.setWordWrap(True)
        self._usage_summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._usage_summary.setStyleSheet("color:#66758A;")
        self._usage_summary.hide()
        usage_header.addWidget(self._usage_summary, 1)
        layout.addLayout(usage_header)
        self._hint = CaptionLabel("暂未提供按店铺的缓存统计与清理")
        self._hint.setWordWrap(True)
        self._hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._hint.setStyleSheet("color:#66758A;")
        layout.addWidget(self._hint)
        self._store_checks = {}
        self._store_box = QVBoxLayout()
        self._store_box.setSpacing(4)
        layout.addLayout(self._store_box)
        self.empty_label = CaptionLabel("暂无店铺记录")
        self.empty_label.setWordWrap(True)
        self.empty_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.empty_label.setStyleSheet("color:#66758A;")
        layout.addWidget(self.empty_label)

        self._actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._actions.addStretch(1)
        self._refresh_btn = PushButton("刷新状态和用量")
        self._refresh_btn.setToolTip("重新读取店铺清理状态和缓存用量。")
        self._refresh_btn.clicked.connect(self._refresh_with_usage)
        self._refresh_btn.hide()
        self._actions.addWidget(self._refresh_btn)
        self._clear_btn = PushButton("清理已选缓存")
        self._clear_btn.clicked.connect(self._on_clear)
        self._actions.addWidget(self._clear_btn)
        self._summary = CaptionLabel()
        self._summary.setWordWrap(True)
        self._summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._summary.setStyleSheet("color:#66758A;")
        self._summary.hide()
        layout.addWidget(self._summary)
        layout.addLayout(self._actions)
        self.refresh()

    def bind_maintenance(self, maintenance):
        if self._maintenance is maintenance:
            return
        if self._maintenance is not None:
            self._maintenance.changed.disconnect(self.refresh)
        self._maintenance = maintenance
        self._selection_after_read_error.clear()
        bound = maintenance is not None
        self._refresh_btn.setVisible(bound)
        self._store_heading.setText("店铺网页缓存" if bound else "店铺记录")
        self._hint.setText("清理网页缓存时保留登录资料。已打开的店铺会在浏览器下次启动前处理。" if bound
                           else "暂未提供按店铺的缓存统计与清理")
        self._summary.hide()
        if bound:
            maintenance.changed.connect(self.refresh)
        if bound and self.isVisible():
            self._refresh_with_usage()
        else:
            self.refresh()
        self._fit_actions(self.width())

    def showEvent(self, event):
        super().showEvent(event)
        if self._maintenance is not None:
            self._refresh_with_usage()

    def _refresh_with_usage(self):
        if self._maintenance is not None:
            self._maintenance.refresh_usage()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_dir_row"):
            direction = (QBoxLayout.Direction.TopToBottom if event.size().width() < 280
                         else QBoxLayout.Direction.LeftToRight)
            if self._dir_row.direction() != direction:
                self._dir_row.setDirection(direction)
        if hasattr(self, "_store_checks"):
            self._update_store_labels(event.size().width())
        if hasattr(self, "_actions"):
            self._fit_actions(event.size().width())

    def _fit_actions(self, width):
        metrics = self._clear_btn.fontMetrics()
        captions = (self._clear_button_text(0), self._clear_button_text(len(self._store_checks)))
        caption_width = max(metrics.horizontalAdvance(text) for text in captions)
        clear_width = (self._clear_btn.sizeHint().width() + caption_width
                       - metrics.horizontalAdvance(self._clear_btn.text()))
        button_width = clear_width + self._refresh_btn.sizeHint().width()
        stack = self._maintenance is not None and width < button_width + 48
        direction = QBoxLayout.Direction.TopToBottom if stack else QBoxLayout.Direction.LeftToRight
        if self._actions.direction() != direction:
            self._actions.setDirection(direction)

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
            metrics = check.fontMetrics()
            text = self._wrap_store_label(name, metrics, maximum)
            if check.text() != text:
                check.setText(text)
            height = max(check.sizeHint().height(), metrics.lineSpacing() * (text.count("\n") + 1) + 4)
            if check.minimumHeight() != height:
                check.setMinimumHeight(height)

    def refresh(self):
        maintenance = self._maintenance
        selected = set(self._selected_targets()) if maintenance is not None else set()
        rows = []
        eligible = []
        storage_targets = None
        empty_text = "暂无店铺记录"
        if maintenance is None:
            names = _store_names()
            if names is None:
                empty_text = "店铺状态暂不可核验"
            rows = [(name, name, False) for name in names or ()]
        else:
            try:
                targets = maintenance.targets()
            except (OSError, RuntimeError, ValueError):
                self._selection_after_read_error.update(selected)
                empty_text = "暂时无法读取店铺缓存状态，请点击「刷新状态和用量」重试。"
            else:
                selected.update(self._selection_after_read_error)
                self._selection_after_read_error.clear()
                storage_targets = eligible
                locale = QLocale()
                shop_labels = Counter((target["name"], target["platform"]) for target in targets)
                for target in targets:
                    status = target["status"]
                    if target["enabled"]:
                        eligible.append(target)
                        size = target["usage_bytes"]
                        if size is not None:
                            usage = locale.formattedDataSize(size, 1)
                        elif target["usage_pending"]:
                            usage = "统计中"
                        elif target["usage_unavailable"]:
                            usage = "无法统计"
                        else:
                            usage = "用量待刷新"
                        status = f"{status} · {usage}"
                    label = (target["name"], target["platform"])
                    name = " · ".join(label)
                    if shop_labels[label] > 1:
                        name += f" · 本机编号 {str(target['id'])[-8:]}"
                    name += f"\n{status}"
                    rows.append(((target["id"], target["binding"]), name, target["enabled"]))
        previous_order = tuple(self._store_checks)
        retained = {key: self._store_checks[key] for key, _, _ in rows
                    if maintenance is not None and key in self._store_checks}
        retained_widgets = set(retained.values())
        focus_fallback = self._refresh_btn if maintenance is not None else self._open_directory_btn
        for position in reversed(range(self._store_box.count())):
            widget = self._store_box.itemAt(position).widget()
            if widget in retained_widgets:
                continue
            self._store_box.takeAt(position)
            if widget is not None:
                if widget.hasFocus():
                    focus_fallback.setFocus(Qt.FocusReason.OtherFocusReason)
                widget.hide()
                widget.deleteLater()
        self._store_checks.clear()
        self.empty_label.setText(empty_text)
        self.empty_label.setVisible(not rows)
        for position, (key, name, enabled) in enumerate(rows):
            check = retained.get(key)
            if check is None:
                check = CheckBox()
                check.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                check.installEventFilter(self)
                if maintenance is not None:
                    check.toggled.connect(self._update_clear_action)
                self._store_box.insertWidget(position, check)
            elif self._store_box.indexOf(check) != position:
                self._store_box.removeWidget(check)
                self._store_box.insertWidget(position, check)
            self._store_checks[key] = check
            check.setProperty("fullStoreName", name)
            check.setAccessibleName(name)
            if not enabled and check.hasFocus():
                focus_fallback.setFocus(Qt.FocusReason.OtherFocusReason)
            check.setEnabled(enabled)
            if maintenance is None:
                check.setToolTip(name)
            else:
                tooltip = escape(name).replace("\n", "<br>")
                check.setToolTip(f"<qt>{tooltip}</qt>")
                with QSignalBlocker(check):
                    check.setChecked(enabled and key in selected)
        self._update_store_labels(self.width())
        if maintenance is not None and previous_order != tuple(self._store_checks):
            tab_order = (self._open_directory_btn, *self._store_checks.values(), self._refresh_btn, self._clear_btn)
            for current, following in zip(tab_order, tab_order[1:]):
                QWidget.setTabOrder(current, following)
        self._show_usage_summary(eligible)
        if maintenance is None:
            self._update_sizes()
        else:
            self._show_storage_usage(storage_targets)
        self._update_clear_action()

    def _show_usage_summary(self, targets):
        self._usage_summary.setVisible(bool(targets))
        if targets:
            self._usage_summary.setText(self._describe_sizes(targets, "usage_bytes", "usage_unavailable"))

    @staticmethod
    def _describe_sizes(targets, size_field, unavailable_field):
        if any(target["usage_pending"] for target in targets):
            return "统计中…"
        measured = [target[size_field] for target in targets if target[size_field] is not None]
        if measured:
            amount = QLocale().formattedDataSize(sum(measured), 1)
            if len(measured) == len(targets):
                return f"合计 {amount}"
            return f"已统计 {len(measured)}/{len(targets)} 家 · {amount}"
        if any(target[unavailable_field] for target in targets):
            return "无法统计"
        return "用量待刷新"

    def _show_storage_usage(self, targets):
        database, pending = self._maintenance.database_usage()
        if pending:
            database_text = "统计中…"
        elif database is None:
            database_text = "无法统计"
        else:
            database_text = QLocale().formattedDataSize(database, 1)
        self._db_label.setText(f"本机知识库数据库：{database_text}")
        if targets is None:
            storage_text = "店铺资料无法核对"
        elif not targets:
            storage_text = "暂无可统计的店铺"
        else:
            storage_text = self._describe_sizes(targets, "storage_bytes", "storage_unavailable")
        self._account_label.setText(f"店铺浏览器资料：{storage_text}")

    def _selected_targets(self):
        return tuple(key for key, check in self._store_checks.items()
                     if check.isChecked() and check.isEnabled())

    @staticmethod
    def _clear_button_text(count):
        return f"清理缓存（{count} 家）" if count else "清理已选缓存"

    def _update_clear_action(self):
        count = len(self._selected_targets()) if self._maintenance is not None else 0
        self._clear_btn.setText(self._clear_button_text(count))
        self._clear_btn.setEnabled(count > 0)
        self._fit_actions(self.width())

    def _update_sizes(self):
        # 运行数据目录包含多类文件，不能据总大小推断各类缓存用量。
        self._db_label.setText("数据库缓存：暂无法统计")
        self._account_label.setText("账号缓存：暂无法统计")

    def _open_data_directory(self):
        directory = _ROOT / "runtime"
        if directory.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
            return
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.warning("无法打开运行数据目录", "请检查目录是否存在及当前账号是否有访问权限。",
                        orient=Qt.Orientation.Horizontal, isClosable=True,
                        position=InfoBarPosition.TOP, duration=3000, parent=self)

    def _on_clear(self):
        maintenance = self._maintenance
        if maintenance is not None:
            selected = self._selected_targets()
            if not selected:
                return
            names = [
                escape(" ".join(self._store_checks[key].accessibleName().rsplit("\n", 1)[0].split()))
                for key in selected
            ]
            listed = "<br>".join(names[:5])
            if len(names) > 5:
                listed += f"<br>另有 {len(names) - 5} 家已选店铺"
            result = QMessageBox.question(
                self, "清理店铺网页缓存",
                f"<p>清理已选 {len(selected)} 家店铺的网页缓存？</p>"
                f"<p>{listed}</p><p>登录资料会保留。已打开的店铺会在浏览器下次启动前处理。</p>",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if result != QMessageBox.StandardButton.Ok or self._maintenance is not maintenance:
                return
            if set(self._selected_targets()) != set(selected):
                self._summary.setText("确认期间所选店铺已变化，请核对后重新提交。")
                self._summary.show()
                return
            try:
                accepted, rejected = maintenance.request(selected)
            except (OSError, RuntimeError, ValueError):
                self._summary.setText("清理请求未能保存，请刷新后重试。")
            else:
                if rejected and not accepted:
                    self._summary.setText(f"未登记清理。{rejected} 家店铺的身份或目录无法核对，请刷新后重选。")
                elif rejected:
                    self._summary.setText(f"已登记 {accepted} 家的清理请求，处理结果见店铺状态。另有 {rejected} 家的身份或目录无法核对，请刷新后重选。")
                else:
                    self._summary.setText(f"已登记 {accepted} 家的清理请求，处理结果见店铺状态。")
            self._summary.show()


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

    def __init__(self, row):
        super().__init__()
        self._row = row

    def sizeHint(self):
        hint = super().sizeHint()
        parent = self.parentWidget()
        if parent is not None and parent.layout() is not None:
            margins = parent.layout().contentsMargins()
            available = max(0, parent.width() - margins.left() - margins.right())
            siblings = [self._row.itemAt(index) for index in range(self._row.count())]
            reserved = sum(item.sizeHint().width() + self._row.horizontalSpacing()
                           for item in siblings if item.widget() is not self)
            # FlowLayout compares against QRect.right(), an inclusive edge.
            inline_width = available - reserved - 1
            hint.setWidth(min(190, inline_width if inline_width >= 144 else available))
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
        self.marker_edit = _ResponsiveMarkerInput(row)
        self.marker_edit.setPlaceholderText("支持 1–16 个字符。")
        self.marker_edit.setMaxLength(16)
        self.marker_edit.setMinimumWidth(0)
        self.marker_edit.setAccessibleName("自动回复标识内容")
        row.addWidget(self.marker_edit)
        self.save_btn = PushButton("保存标识")
        self.save_btn.setAccessibleName("保存自动回复标识")
        self.save_btn.setToolTip("仅保存自动回复标识。\n底部「保存全部设置」会保存各分区中的设置。")
        self.save_btn.clicked.connect(self.save_requested.emit)
        row.addWidget(self.save_btn)
        layout.addLayout(row)
        note = CaptionLabel("启用后，自动回复草稿会加上所填前缀，最多 16 个字符。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.saved_status = CaptionLabel("已保存标识待核验。")
        self.saved_status.setTextFormat(Qt.TextFormat.PlainText)
        self.saved_status.setWordWrap(True)
        layout.addWidget(self.saved_status)
        self.save_feedback = CaptionLabel("")
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)
        self.marker_edit.textChanged.connect(self._clear_save_feedback)
        self.enable_switch.checkedChanged.connect(self._clear_save_feedback)

    def _clear_save_feedback(self):
        self.set_save_feedback("")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "marker_edit") and event.oldSize().width() != event.size().width():
            self.marker_edit.updateGeometry()
            self.layout().invalidate()
            self.updateGeometry()

    def draft_values(self):
        return {
            "enabled": self.enable_switch.isChecked(),
            "text": self.marker_edit.text(),
        }

    def getConfig(self):
        values = self.draft_values()
        values["text"] = values["text"].strip()
        return {"auto_reply_marker": values}

    def set_saved_status(self, saved_config):
        try:
            from core.reception_settings import auto_reply_marker
            settings = auto_reply_marker(saved_config) if isinstance(saved_config, dict) else None
        except (ImportError, TypeError, ValueError):
            settings = None
        if settings is None:
            text = "已保存标识待核验。"
        elif not settings["enabled"]:
            text = "已保存设置为关闭。"
        elif not settings["text"]:
            text = "标识已启用。填写并保存前缀后可用。"
        else:
            text = f"已保存前缀　{settings['text']}"
        self.saved_status.setText(text)

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))

    def setConfig(self, data):
        marker = data.get("auto_reply_marker")
        marker = marker if isinstance(marker, dict) else {}
        raw_text = marker.get("text")
        self.enable_switch.setChecked(marker.get("enabled") is True)
        self.marker_edit.setText(raw_text if isinstance(raw_text, str) else "")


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
        note = CaptionLabel("拼多多和抖音未启用单店回复节奏时使用本设置。延时范围为 0–5 秒。")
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
        self.delay_feedback = CaptionLabel("")
        self.delay_feedback.setWordWrap(True)
        self.delay_feedback.hide()
        layout.addWidget(self.delay_feedback)
        self.normal_edit.textChanged.connect(self._update_delay_feedback)
        self.first_edit.textChanged.connect(self._update_delay_feedback)

    @staticmethod
    def _delay_value(edit, default):
        try:
            return max(0, min(5, int(float(edit.text()))))
        except (TypeError, ValueError, OverflowError):
            return default

    def _update_delay_feedback(self):
        hints = []
        for edit, default in ((self.normal_edit, 3), (self.first_edit, 2)):
            value = str(self._delay_value(edit, default))
            hint = f"{edit.accessibleName()}保存后使用 {value} 秒。" if edit.text().strip() != value else ""
            edit.setAccessibleDescription(hint)
            if hint:
                hints.append(hint)
        self.delay_feedback.setText("".join(hints))
        self.delay_feedback.setVisible(bool(hints))

    def getConfig(self):
        return {"reply_time": {
            "normal": self._delay_value(self.normal_edit, 3),
            "first": self._delay_value(self.first_edit, 2),
        }}

    def setConfig(self, data):
        values = data.get("reply_time")
        values = values if isinstance(values, dict) else {}
        for field, edit, default in (("normal", self.normal_edit, 3), ("first", self.first_edit, 2)):
            value = values.get(field)
            edit.setText(str(value if type(value) is int and 0 <= value <= 5 else default))


class HumanCoopCard(_SettingsSectionCard):
    """人机协作（AI设置分区）。人工优先等待 10-120 秒。"""

    save_requested = pyqtSignal()
    shop_pacing_requested = pyqtSignal()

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
            "拼多多和抖音未启用单店回复节奏时，开启本项会增加人工优先等待时间。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.shop_pacing_button = PushButton("打开单店回复节奏")
        self.shop_pacing_button.setToolTip("打开「AI配置 → 回复节奏」。")
        self.shop_pacing_button.setAccessibleDescription(self.shop_pacing_button.toolTip())
        self.shop_pacing_button.clicked.connect(self.shop_pacing_requested.emit)
        layout.addWidget(self.shop_pacing_button, 0, Qt.AlignmentFlag.AlignLeft)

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
        seconds = QWidget(self)
        seconds_layout = QHBoxLayout(seconds)
        seconds_layout.setContentsMargins(0, 0, 0, 0)
        seconds_layout.setSpacing(8)
        seconds_layout.addWidget(self.wait_edit)
        seconds_layout.addWidget(CaptionLabel("秒"))
        row.addWidget(seconds)
        row.addWidget(CaptionLabel("（10–120）"))
        layout.addLayout(row)

        self.wait_feedback = CaptionLabel("")
        self.wait_feedback.setWordWrap(True)
        self.wait_feedback.hide()
        layout.addWidget(self.wait_feedback)
        self.wait_edit.textChanged.connect(self._update_wait_feedback)

        self.saved_status = CaptionLabel("已保存的全局回复节奏待核验。")
        self.saved_status.setWordWrap(True)
        layout.addWidget(self.saved_status)
        self.draft_status = CaptionLabel("")
        self.draft_status.setWordWrap(True)
        self.draft_status.hide()
        layout.addWidget(self.draft_status)
        self.save_btn = PrimaryPushButton("保存全局回复节奏")
        self.save_btn.setToolTip("保存回复时间和人机协作的设置。")
        self.save_btn.clicked.connect(self.save_requested.emit)
        layout.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.save_feedback = CaptionLabel("")
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)

    @staticmethod
    def _pacing_summary(config):
        if isinstance(config, dict):
            try:
                from core.reception_settings import global_earliest_send_at
                first = global_earliest_send_at(0, is_first=True, config_store=config)
                followup = global_earliest_send_at(0, is_first=False, config_store=config)
                return f"首问至少等待 {first} 秒，追问至少等待 {followup} 秒。"
            except (ImportError, ValueError, TypeError, KeyError):
                pass
        return ""

    def set_saved_status(self, saved_config):
        summary = self._pacing_summary(saved_config)
        self.saved_status.setText(f"按已保存的全局节奏，{summary}" if summary else "已保存的全局回复节奏待核验。")
        self._update_draft_visibility()

    def set_draft_status(self, config):
        summary = self._pacing_summary(config)
        text = f"按当前输入保存后，{summary}" if summary else ""
        self.draft_status.setText(text)
        self._update_draft_visibility()

    def _update_draft_visibility(self):
        text = self.draft_status.text()
        saved = self.saved_status.text().replace("按已保存的全局节奏，", "按当前输入保存后，", 1)
        self.draft_status.setVisible(bool(text) and text != saved)

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))

    def _wait_seconds(self):
        try:
            return max(10, min(120, int(float(self.wait_edit.text()))))
        except (TypeError, ValueError, OverflowError):
            return 30

    def _update_wait_feedback(self):
        seconds = str(self._wait_seconds())
        text = (f"人工优先等待将保存为 {seconds} 秒。"
                if self.wait_edit.text().strip() != seconds else "")
        self.wait_feedback.setText(text)
        self.wait_feedback.setVisible(bool(text))
        self.wait_edit.setAccessibleDescription(text)

    def getConfig(self):
        return {"human_coop": {"enabled": self.enable_switch.isChecked(),
                               "wait": self._wait_seconds()}}

    def setConfig(self, data):
        values = data.get("human_coop")
        values = values if isinstance(values, dict) else {}
        wait = values.get("wait")
        self.enable_switch.setChecked(values.get("enabled") is not False)
        self.wait_edit.setText(str(wait if type(wait) is int and 10 <= wait <= 120 else 30))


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

    save_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = StrongBodyLabel("关键词转人工")
        title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
        layout.addWidget(title)
        note = CaptionLabel(
            "买家文字命中关键词后进入人工复核。单店追加风险词见「AI配置 → 回复节奏」。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        row = FlowLayout(needAni=False)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(8)
        row.setVerticalSpacing(8)
        self.add_preset = PushButton("添加「发货慢」")
        self.add_preset.setToolTip("把「发货慢」加入关键词草稿。保存转人工关键词后生效。")
        self.add_preset.setAccessibleDescription(self.add_preset.toolTip())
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
        self.keyword_input_feedback = CaptionLabel("")
        self.keyword_input_feedback.setWordWrap(True)
        self.keyword_input_feedback.hide()
        layout.addWidget(self.keyword_input_feedback)
        self.saved_status = CaptionLabel("已保存的转人工关键词待核验。")
        self.saved_status.setWordWrap(True)
        layout.addWidget(self.saved_status)
        self.draft_limit_note = CaptionLabel("")
        self.draft_limit_note.setWordWrap(True)
        self.draft_limit_note.hide()
        layout.addWidget(self.draft_limit_note)
        self.save_btn = PushButton("保存转人工关键词")
        self.save_btn.clicked.connect(self.save_requested.emit)
        layout.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.save_feedback = CaptionLabel("")
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)
        # When there are no chips the add action follows the preset actions.
        QWidget.setTabOrder(self.clear_btn, self.add_key)
        QWidget.setTabOrder(self.add_key, self.add_edit)
        QWidget.setTabOrder(self.add_edit, self.save_btn)
        self._keywords = []
        self._keyword_rows = {}

    def set_saved_status(self, saved_config):
        text = "已保存的转人工关键词待核验。"
        if isinstance(saved_config, dict):
            section = saved_config.get("keyword_handoff", {})
            if isinstance(section, dict) and isinstance(words := section.get("keywords", []), list):
                try:
                    from core.reception_settings import keyword_handoff
                    active_count = len(keyword_handoff(config_store=saved_config))
                except ImportError:
                    pass
                else:
                    if len(words) > active_count:
                        text = f"已保存 {len(words)} 个关键词，接待按顺序使用前 {active_count} 个。"
                    elif active_count:
                        text = f"已保存 {active_count} 个转人工关键词。"
                    else:
                        text = "当前未配置全局转人工关键词。"
        self.saved_status.setText(text)

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))

    def _keyword_draft_changed(self, _text):
        self._keyword_draft_revision += 1
        self.keyword_input_feedback.hide()
        self.add_edit.setAccessibleDescription("")

    def _update_keyword_limit_note(self):
        total = len(self._keywords)
        try:
            from core.reception_settings import keyword_handoff
            active = len(keyword_handoff(config_store=self.getConfig()))
        except ImportError:
            active = total
        text = f"当前列表有 {total} 个关键词。保存后，接待按顺序使用前 {active} 个。" if total > active else ""
        self.draft_limit_note.setText(text)
        self.draft_limit_note.setVisible(bool(text))

    def _add_keyword(self, word, *, clear_input=True, update_note=True):
        word = (word or "").strip()
        if not word:
            return
        if word in self._keywords:
            if clear_input:
                self.add_edit.clear()
                text = "该关键词已在列表中。"
                self.keyword_input_feedback.setText(text)
                self.keyword_input_feedback.show()
                self.add_edit.setAccessibleDescription(text)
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
        if update_note:
            self._update_keyword_limit_note()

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
        self._update_keyword_limit_note()

    @staticmethod
    def _dispose_keyword_row(chip):
        chip.setEnabled(False)
        chip.hide()
        chip.deleteLater()

    def _clear(self):
        self._keywords.clear()
        self._keyword_rows.clear()
        self.keyword_input_feedback.hide()
        self.add_edit.setAccessibleDescription("")
        self.draft_limit_note.clear()
        self.draft_limit_note.hide()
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
            self._add_keyword(word, clear_input=False, update_note=False)
        self._update_keyword_limit_note()


class HandoffNotifyCard(_SettingsSectionCard):
    """转人工弹窗提示 / 语音提示 / 订单备注（AI设置分区）。"""

    save_requested = pyqtSignal()
    note_save_requested = pyqtSignal()
    remark_requested = pyqtSignal()
    followups_requested = pyqtSignal()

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
        self.try_btn.setAccessibleName("试听人工复核提示音")
        self._preview_error = _SoundPreviewFeedback(self.try_btn)
        row.addWidget(self.try_btn)
        voice_controls = QWidget()
        voice_controls.setMinimumHeight(self.try_btn.sizeHint().height())
        voice_row = QHBoxLayout(voice_controls)
        voice_row.setContentsMargins(0, 0, 0, 0)
        voice_row.setSpacing(8)
        self.voice_switch = _compact_ai_switch("人工复核提示音")
        voice_row.addWidget(self.voice_switch)
        voice_row.addWidget(CaptionLabel("复核提示音"))
        row.addWidget(voice_controls)
        layout.addLayout(row)

        example = CaptionLabel(
            "试听会播放与人工复核提醒相同的提示音。")
        example.setStyleSheet("color:#9AA5B1;")
        example.setWordWrap(True)
        layout.addWidget(example)
        layout.addWidget(self._preview_error)
        note = CaptionLabel(
            "开启后，拼多多和抖音有新的人工复核待办（兜底复核）时播放提示音。")
        note.setStyleSheet("color:#66758A;")
        note.setWordWrap(True)
        layout.addWidget(note)

        self.saved_status = CaptionLabel("已保存的复核提示音待核验。")
        self.saved_status.setWordWrap(True)
        layout.addWidget(self.saved_status)
        self.voice_draft_status = CaptionLabel("")
        self.voice_draft_status.setWordWrap(True)
        self.voice_draft_status.hide()
        layout.addWidget(self.voice_draft_status)
        voice_actions = FlowLayout(needAni=False)
        voice_actions.setContentsMargins(0, 0, 0, 0)
        voice_actions.setHorizontalSpacing(8)
        voice_actions.setVerticalSpacing(8)
        self.save_btn = PushButton("保存复核提示音")
        self.save_btn.setToolTip("仅保存人工复核提示音设置。")
        self.save_btn.setAccessibleDescription(self.save_btn.toolTip())
        self.save_btn.clicked.connect(self.save_requested.emit)
        voice_actions.addWidget(self.save_btn)
        self.open_followups_btn = PushButton("查看待人工跟进")
        self.open_followups_btn.clicked.connect(self.followups_requested.emit)
        voice_actions.addWidget(self.open_followups_btn)
        layout.addLayout(voice_actions)
        self.save_feedback = CaptionLabel("")
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)
        self.followups_navigation_feedback = CaptionLabel()
        self.followups_navigation_feedback.setWordWrap(True)
        self.followups_navigation_feedback.setStyleSheet("color:#A45A00;")
        self.followups_navigation_feedback.hide()
        layout.addWidget(self.followups_navigation_feedback)

        layout.addWidget(StrongBodyLabel("订单备注"))
        controls_row = QHBoxLayout()
        controls_row.setContentsMargins(0, 0, 0, 0)
        controls_row.setSpacing(6)
        self.note_switch = _compact_ai_switch("自动生成订单备注建议")
        controls_row.addWidget(self.note_switch)
        controls_row.addWidget(CaptionLabel("自动生成建议"))
        controls_row.addStretch(1)
        layout.addLayout(controls_row)
        note2 = CaptionLabel("在备注建议页编辑对话或订单状态后生成草稿。由客服核对后填写平台订单备注。")
        note2.setObjectName("orderRemarkExplanation")
        note2.setStyleSheet("color:#66758A;")
        note2.setWordWrap(True)
        layout.addWidget(note2)

        self.note_saved_status = CaptionLabel("已保存的备注设置待核验。")
        self.note_saved_status.setWordWrap(True)
        layout.addWidget(self.note_saved_status)
        self.note_draft_status = CaptionLabel("")
        self.note_draft_status.setWordWrap(True)
        self.note_draft_status.hide()
        layout.addWidget(self.note_draft_status)
        note_actions = FlowLayout(needAni=False)
        note_actions.setContentsMargins(0, 0, 0, 0)
        note_actions.setHorizontalSpacing(8)
        note_actions.setVerticalSpacing(8)
        self.note_save_btn = PushButton("保存备注设置")
        self.note_save_btn.setToolTip("仅保存自动生成订单备注建议的设置。")
        self.note_save_btn.setAccessibleDescription(self.note_save_btn.toolTip())
        self.note_save_btn.clicked.connect(self.note_save_requested.emit)
        note_actions.addWidget(self.note_save_btn)
        self.open_remark_btn = PushButton("打开备注建议")
        self.open_remark_btn.clicked.connect(self.remark_requested.emit)
        note_actions.addWidget(self.open_remark_btn)
        layout.addLayout(note_actions)
        self.note_feedback = CaptionLabel("")
        self.note_feedback.setWordWrap(True)
        self.note_feedback.hide()
        layout.addWidget(self.note_feedback)
        self.remark_navigation_feedback = CaptionLabel()
        self.remark_navigation_feedback.hide()
        self.remark_navigation_feedback.setWordWrap(True)
        self.remark_navigation_feedback.setStyleSheet("color:#A45A00;")
        layout.addWidget(self.remark_navigation_feedback)
        self._saved_notify_values = None
        self.voice_switch.checkedChanged.connect(self._update_notify_drafts)
        self.note_switch.checkedChanged.connect(self._update_notify_drafts)
        self.voice_switch.checkedChanged.connect(lambda: self.set_save_feedback(""))
        self.note_switch.checkedChanged.connect(lambda: self.set_note_feedback(""))

    def _update_notify_drafts(self):
        for key, switch, label, name in (
            ("voice_enabled", self.voice_switch, self.voice_draft_status, "复核提示音"),
            ("order_note_enabled", self.note_switch, self.note_draft_status, "自动生成备注建议"),
        ):
            checked = switch.isChecked()
            saved = self._saved_notify_values.get(key) if self._saved_notify_values is not None else None
            changed = saved is not None and checked != saved
            text = f"{name}将保存为{'开启' if checked else '关闭'}。" if changed else ""
            label.setText(text)
            label.setVisible(changed)
            switch.indicator.setAccessibleDescription(text)

    def set_saved_status(self, saved_config):
        settings = saved_config.get('handoff_notify') if isinstance(saved_config, dict) else None
        readable = isinstance(saved_config, dict) and (settings is None or isinstance(settings, dict))
        values = settings if isinstance(settings, dict) else {}
        voice = values.get('voice_enabled')
        note = values.get('order_note_enabled')
        voice_known = readable and (voice is None or type(voice) is bool)
        note_known = readable and (note is None or type(note) is bool)
        if not voice_known:
            text = '已保存的复核提示音待核验。'
        elif voice is None:
            text = '复核提示音默认关闭。'
        else:
            text = f"复核提示音已保存为{'开启' if voice else '关闭'}。"
        if not note_known:
            note_text = '已保存的备注设置待核验。'
        else:
            note_text = '自动生成备注建议已开启。' if note else '备注建议采用手动生成。'
        self.saved_status.setText(text)
        self.note_saved_status.setText(note_text)
        self._saved_notify_values = {'voice_enabled': voice is True if voice_known else None,
                                     'order_note_enabled': note is True if note_known else None}
        self._update_notify_drafts()

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))
        self.save_btn.setAccessibleDescription(self.save_btn.toolTip() + text)

    def set_note_feedback(self, text):
        self.note_feedback.setText(text)
        self.note_feedback.setVisible(bool(text))
        self.note_save_btn.setAccessibleDescription(self.note_save_btn.toolTip() + text)

    def getConfig(self):
        return {"handoff_notify": {
            "voice_enabled": self.voice_switch.isChecked(),
            "order_note_enabled": self.note_switch.isChecked(),
        }}

    def setConfig(self, data):
        self._preview_error.reset()
        values = data.get("handoff_notify")
        values = values if isinstance(values, dict) else {}
        self.voice_switch.setChecked(values.get("voice_enabled") is True)
        self.note_switch.setChecked(values.get("order_note_enabled") is True)


class GlobalFallbackCard(_SettingsSectionCard):
    """全局超时固定回复及兼容配置。"""

    save_requested = pyqtSignal()
    _CONTENT_LIMIT = 500  # 与接待发送前的固定文案截取长度一致。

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
        enable_title = align_row_label(StrongBodyLabel("启用全局兜底"), 22)
        enable_title.setWordWrap(True)
        enable_title.setMinimumWidth(0)
        enable_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        enable_text.addWidget(enable_title)
        scope = CaptionLabel(
            "拼多多和抖音店铺缺少单店超时话术时，按全局等待时长和固定话术处理。")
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
        self.saved_status = CaptionLabel("已保存的全局兜底状态待核验。")
        self.saved_status.setWordWrap(True)
        layout.addWidget(self.saved_status)
        compatibility_note = CaptionLabel(
            "当前接待读取开关、等待时长和固定文案。时段和 AI 选项用于兼容已有配置，"
            "暂未接入接待运行。")
        compatibility_note.setStyleSheet("color:#66758A;")
        compatibility_note.setWordWrap(True)

        period = CaptionLabel("兜底时段偏好（仅保存）")
        period.setStyleSheet("color:#66758A;")
        row = FlowLayout(needAni=False)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(12)
        row.setVerticalSpacing(8)

        def add_time_field(title, initial):
            field = QWidget(self)
            pair = QHBoxLayout(field)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(12)
            pair.addWidget(align_row_label(CaptionLabel(title), 33))
            edit = LineEdit()
            edit.setText(initial)
            edit.setFixedWidth(110)
            edit.setAccessibleName("全局兜底时段" + title)
            edit.setToolTip("兼容已有配置。当前接待流程不按此时段触发。")
            edit.setAccessibleDescription(edit.toolTip())
            pair.addWidget(edit)
            row.addWidget(field)
            return edit

        self.start_edit = add_time_field("起始", "00:00:00")
        self.end_edit = add_time_field("结束", "23:59:59")

        layout.addWidget(CaptionLabel("兜底回复时间"))
        row2 = FlowLayout(needAni=False)
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setHorizontalSpacing(12)
        row2.setVerticalSpacing(8)
        row2.addWidget(align_row_label(CaptionLabel("未答等待"), 33))
        self.delay_edit = LineEdit()
        self.delay_edit.setText("30")
        self.delay_edit.setFixedWidth(70)
        self.delay_edit.setAccessibleName("未答等待秒数")
        self.delay_edit.setToolTip("范围 5 至 86400 秒")
        row2.addWidget(self.delay_edit)
        row2.addWidget(align_row_label(CaptionLabel("秒"), 33))
        layout.addLayout(row2)
        self.delay_hint = CaptionLabel("")
        self.delay_hint.setWordWrap(True)
        self.delay_hint.hide()
        layout.addWidget(self.delay_hint)
        self.delay_edit.textChanged.connect(self._update_delay_hint)

        ai_row = QHBoxLayout()
        ai_row.setContentsMargins(0, 0, 0, 0)
        ai_row.setSpacing(12)
        ai_row.addWidget(align_row_label(CaptionLabel("AI 兜底偏好（仅保存）"), 22))
        ai_row.addStretch(1)
        self.ai_switch = _compact_ai_switch("AI 兜底偏好（仅保存）")
        self.ai_switch.indicator.setToolTip("兼容已有配置。当前全局兜底使用固定文案。")
        self.ai_switch.indicator.setAccessibleDescription(self.ai_switch.indicator.toolTip())
        ai_row.addWidget(self.ai_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(CaptionLabel("固定回复内容"))
        from PyQt6.QtWidgets import QTextEdit
        self.content_edit = QTextEdit()
        self.content_edit.setAcceptRichText(False)
        self.content_edit.setTabChangesFocus(True)
        self.content_edit.setAccessibleName("固定兜底回复内容")
        self.content_edit.setPlaceholderText("请输入固定兜底回复内容")
        self.content_edit.setFixedHeight(120)
        layout.addWidget(self.content_edit)
        self.content_count = CaptionLabel("")
        self.content_count.setWordWrap(True)
        layout.addWidget(self.content_count)
        self.content_edit.textChanged.connect(self._update_content_count)
        self.enable_switch.checkedChanged.connect(self._update_content_count)
        self._update_content_count()

        self.save_button = PrimaryPushButton("保存全局兜底")
        self.save_button.setToolTip("仅保存全局兜底设置。")
        self.save_button.setAccessibleDescription(self.save_button.toolTip())
        self.save_button.clicked.connect(self.save_requested)
        layout.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignLeft)
        tab_order = (self.enable_switch.indicator, self.delay_edit, self.content_edit,
                     self.save_button, self.start_edit, self.end_edit, self.ai_switch.indicator)
        for first, second in zip(tab_order, tab_order[1:]):
            QWidget.setTabOrder(first, second)
        self.save_feedback = CaptionLabel("")
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)

        layout.addWidget(compatibility_note)
        layout.addWidget(period)
        layout.addLayout(row)
        layout.addLayout(ai_row)
        for edit in (self.start_edit, self.end_edit, self.delay_edit, self.content_edit):
            edit.textChanged.connect(self._clear_save_feedback)
        for switch in (self.enable_switch, self.ai_switch):
            switch.checkedChanged.connect(self._clear_save_feedback)

    def _clear_save_feedback(self):
        self.set_save_feedback("")

    def _update_content_count(self):
        length = len(self.content_edit.toPlainText().strip())
        text = f"{length} / {self._CONTENT_LIMIT} 字符"
        if not length and self.enable_switch.isChecked():
            text += "。填写并保存固定回复后可用。"
        elif length > self._CONTENT_LIMIT:
            text += f"。候选回复使用前 {self._CONTENT_LIMIT} 个字符。"
        self.content_count.setText(text)
        self.content_edit.setAccessibleDescription(text)

    @staticmethod
    def _delay_seconds(value):
        try:
            return max(5, min(86400, int(float(value))))
        except (TypeError, ValueError, OverflowError):
            return 30

    def _update_delay_hint(self, text):
        seconds = str(self._delay_seconds(text))
        self.delay_hint.setText(f"本次输入保存后使用 {seconds} 秒。")
        self.delay_hint.setVisible(text.strip() != seconds)

    def set_saved_status(self, saved_config):
        try:
            from core.reception_settings import global_fallback
            settings = global_fallback(saved_config) if isinstance(saved_config, dict) else None
        except (ImportError, TypeError, ValueError):
            settings = None
        if settings is None:
            text = "已保存的全局兜底状态待核验。"
        elif not settings["enabled"]:
            text = "已保存设置为关闭。"
        elif not settings["content"]:
            text = "已保存开关为开启。填写并保存固定回复后可用。"
        else:
            text = f"已保存固定回复。未答等待 {settings['delay']} 秒。"
            if len(settings["content"]) > self._CONTENT_LIMIT:
                text += f"现有文案只采用前 {self._CONTENT_LIMIT} 个字符。"
        self.saved_status.setText(text)

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))
        self.save_button.setAccessibleDescription(self.save_button.toolTip() + text)

    def draft_values(self):
        return {
            "enabled": self.enable_switch.isChecked(),
            "start": self.start_edit.text(),
            "end": self.end_edit.text(),
            "delay": self.delay_edit.text(),
            "ai_fallback": self.ai_switch.isChecked(),
            "content": self.content_edit.toPlainText(),
        }

    def getConfig(self):
        values = self.draft_values()
        values.update(start=values["start"].strip(), end=values["end"].strip(),
                      delay=self._delay_seconds(values["delay"]))
        return {"global_fallback": values}

    def setConfig(self, data):
        values = data.get("global_fallback")
        values = values if isinstance(values, dict) else {}
        start, end = values.get("start"), values.get("end")
        delay, content = values.get("delay"), values.get("content")
        self.enable_switch.setChecked(values.get("enabled") is True)
        self.start_edit.setText(start if isinstance(start, str) else "00:00:00")
        self.end_edit.setText(end if isinstance(end, str) else "23:59:59")
        self.delay_edit.setText(str(delay if type(delay) is int and 5 <= delay <= 86400 else 30))
        self.ai_switch.setChecked(values.get("ai_fallback") is not False)
        self.content_edit.setPlainText(content if isinstance(content, str) else "")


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
    """Browse and filter the current membership account's orders."""

    pay_requested = pyqtSignal(str)
    _orders_loaded = pyqtSignal(object, object)
    _account_changed = pyqtSignal()

    _COLUMNS = ("订单号", "类型", "内容", "金额", "支付方式", "状态", "创建时间", "操作")
    _STATUS = {"pending": "未支付", "paid": "已支付", "cancelled": "已取消", "refunded": "已退款"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._orders = None
        self._account = None
        self._loading = False
        self._observed_client = None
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
        self._table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(38)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self._table)
        self._order_note = CaptionLabel("")
        self._order_note.setWordWrap(True)
        layout.addWidget(self._order_note)
        self._filter.currentIndexChanged.connect(self._render_orders)
        self._orders_loaded.connect(self._apply_orders)
        self._account_changed.connect(self._refresh_for_account_change, Qt.ConnectionType.QueuedConnection)

    @staticmethod
    def _active_account(client):
        return client.phone() if client is not None and client.logged_in() else None

    def showEvent(self, event):
        super().showEvent(event)
        if self._orders is None or self._account != self._active_account(quota_client()):
            self.refresh()

    def _follow_account(self, client):
        if client is None or client is self._observed_client:
            return
        card_ref = ref(self)

        def changed(_snapshot):
            card = card_ref()
            if card is not None:
                card._account_changed.emit()

        client.add_listener(changed)
        self._observed_client = client

    def _refresh_for_account_change(self):
        if self._account != self._active_account(quota_client()):
            self._orders = None
            self._render_orders()
            if self.isVisible():
                self.refresh()

    def refresh(self):
        if self._loading:
            return
        client = quota_client()
        self._follow_account(client)
        account = self._active_account(client)
        self._account, self._orders = account, None
        self._loading = bool(account)
        self._refresh_btn.setEnabled(not self._loading)
        self._render_orders()
        if not self._loading:
            return
        try:
            threading.Thread(target=self._fetch_orders, args=(client, account),
                             name="settings-orders", daemon=True).start()
        except RuntimeError:
            self._apply_orders(account, None)

    def _fetch_orders(self, client, account):
        try:
            orders = client.orders() if account == self._active_account(client) else None
        except Exception:
            orders = None
        try:
            self._orders_loaded.emit(account, orders)
        except RuntimeError:
            # The window may have been closed before the HTTP request returned.
            pass

    def _apply_orders(self, account, orders):
        self._loading = False
        self._refresh_btn.setEnabled(True)
        if account != self._active_account(quota_client()):
            self.refresh()
            return
        self._orders = [row for row in orders if isinstance(row, dict)] if isinstance(orders, list) else None
        self._render_orders()

    def _render_orders(self):
        from ui.membership_orders import _fmt_time

        account = self._active_account(quota_client())
        available = self._orders if self._account == account else None
        status_filter = self._filter.currentText()
        rows = []
        for order in available or []:
            raw_status = str(order.get("status") or "").strip().lower()
            status = self._STATUS.get(raw_status, raw_status or "状态未知")
            if status_filter == "全部订单" or status == status_filter:
                rows.append((order, status))

        self._table.setRowCount(0)
        self._table.setRowCount(len(rows))
        for r, (order, status) in enumerate(rows):
            order_id = str(order.get("id") or "")
            values = (
                order.get("order_no") or order_id or "—",
                order.get("kind", order.get("type", "—")),
                order.get("content", order.get("item", "—")),
                order.get("amount", order.get("price", "—")),
                order.get("pay_method") or ("微信" if order.get("code_url") else "—"),
                status,
                _fmt_time(order.get("created_at")),
            )
            for c, value in enumerate(values):
                self._table.setItem(r, c, QTableWidgetItem(str(value)))
            if status == "未支付" and order_id.isascii() and order_id.isdecimal() and len(order_id) <= 19:
                action = PushButton("查看支付码")
                action.setAccessibleName(f"查看订单 {values[0]} 的支付码")
                action.clicked.connect(lambda _checked=False, key=order_id: self._request_payment(key))
                self._table.setCellWidget(r, 7, action)

        if not account:
            note = "请先登录会员账号。"
        elif self._loading:
            note = "正在读取订单…"
        elif available is None:
            note = "暂时无法读取订单，请刷新重试。"
        elif not available:
            note = "暂无订单。"
        elif not rows:
            note = "没有符合当前筛选条件的订单。"
        else:
            note = f"显示 {len(rows)} 条订单"
        self._order_note.setText(note)

    def _request_payment(self, order_id):
        if self._account and self._account == self._active_account(quota_client()):
            self.pay_requested.emit(order_id)
        else:
            self.refresh()
