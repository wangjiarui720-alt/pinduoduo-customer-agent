import hashlib
import json
import math
import os
import threading
from datetime import datetime
from urllib.parse import urlsplit

from PyQt6.QtCore import QObject, Qt, QEvent, QPoint, QSize, QTime, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QFrame,
    QBoxLayout,
    QButtonGroup,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from ui.theme import TOKENS, preferred_font
from qfluentwidgets import (
    CardWidget,
    CaptionLabel,
    CheckBox,
    ComboBox,
    FluentIcon as FIF,
    FlowLayout,
    InfoBar,
    InfoBarPosition,
    PasswordLineEdit,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    StrongBodyLabel,
    TimePicker,
    LineEdit,
)

from config import config, config_base, ConfigModel
from utils.logger_loguru import get_logger
from utils.runtime_path import get_resource_path


_PARITY_SETTINGS_SCHEMA = {
    "cross_shop_notice": {"mode": str},
    "notifications": {"sound_enabled": bool, "muted_shops": list},
    "auto_reply_marker": {"enabled": bool, "text": str},
    "reply_time": {"normal": int, "first": int},
    "human_coop": {"enabled": bool, "wait": int},
    "keyword_handoff": {"keywords": list},
    "handoff_notify": {"voice_enabled": bool, "order_note_enabled": bool},
    "global_fallback": {"enabled": bool, "start": str, "end": str,
                        "delay": int, "ai_fallback": bool, "content": str},
}

def _read_parity_settings(config_obj):
    missing = object()
    result = {}
    for key, fields in _PARITY_SETTINGS_SCHEMA.items():
        value = config_obj.get(key, missing)
        if value is missing:
            continue
        if not isinstance(value, dict):
            raise ValueError("设置数据格式错误：" + key)
        for field, typ in fields.items():
            if field in value and type(value[field]) is not typ:
                raise ValueError("设置数据格式错误：" + key + "." + field)
        if key == "cross_shop_notice" and value.get("mode", "30min") not in ("realtime", "off", "30min"):
            raise ValueError("设置数据格式错误：cross_shop_notice.mode")
        if key == "keyword_handoff" and any(not isinstance(w, str) for w in value.get("keywords", [])):
            raise ValueError("设置数据格式错误：keyword_handoff.keywords")
        result[key] = value.copy()
    return result


def _read_verified_config_file(config_obj):
    """在配置锁内核对完整原始根对象，错误信息不暴露配置内容。"""
    try:
        # Config 暂无公开的完整原始数据快照接口，缺少内部快照/锁时禁止保存。
        with config_obj._lock:
            with open(config_obj.config_path, "rb") as stream:
                raw = stream.read()
            data = json.loads(raw.decode("utf-8-sig"))
            actual = config_obj._config
            if not isinstance(data, dict) or not data or not isinstance(actual, dict):
                raise ValueError()
            if json.dumps(actual, sort_keys=True, ensure_ascii=True) != json.dumps(data, sort_keys=True, ensure_ascii=True):
                raise ValueError()
            return hashlib.sha256(raw).digest(), data
    except Exception:
        raise ValueError("配置文件缺失、无法读取、内容异常或与内存不一致") from None


def _reload_unchanged_config(config_obj, expected_digest):
    """After a failed write, restore runtime values only from the original file."""
    try:
        if hashlib.sha256(config_obj.config_path.read_bytes()).digest() == expected_digest:
            config_obj.reload()
            digest, restored = _read_verified_config_file(config_obj)
            if digest == expected_digest:
                return restored
    except Exception:
        pass
    return None


def _validate_parity_display(data):
    """Validate using detached cards, leaving the displayed settings untouched."""
    from ui.onedesk_settings_cards import (
        AutoReplyMarkCard, CrossShopNoticeCard, GlobalFallbackCard,
        HandoffNotifyCard, HumanCoopCard, KeywordHandoffCard, ReplyTimeCard,
    )

    # Cross-shop refresh reads runtime state; it is unnecessary for validation.
    class _NoRefreshCrossShopNoticeCard(CrossShopNoticeCard):
        def refresh(self):
            pass

    values = _read_parity_settings(data)
    classes = {
        'cross_shop_notice': _NoRefreshCrossShopNoticeCard,
        'notifications': _NoRefreshCrossShopNoticeCard,
        'auto_reply_marker': AutoReplyMarkCard,
        'reply_time': ReplyTimeCard,
        'human_coop': HumanCoopCard,
        'keyword_handoff': KeywordHandoffCard,
        'handoff_notify': HandoffNotifyCard,
        'global_fallback': GlobalFallbackCard,
    }
    for key, original in values.items():
        if key == "keyword_handoff":
            # KeywordHandoffCard._add_keyword strips and discards blank or
            # duplicate values; verify that round-trip directly without
            # constructing a QLabel and button for every entry.
            seen = set()
            for word in original.get("keywords", []):
                if not word or word.strip() != word or word in seen:
                    raise ValueError("设置不能无损显示：keyword_handoff.keywords")
                seen.add(word)
            continue
        card = classes[key]()
        try:
            card.setConfig(data)
            displayed = card.getConfig().get(key, {})
            for field in _PARITY_SETTINGS_SCHEMA[key]:
                if field in original and (field not in displayed
                        or type(displayed[field]) is not type(original[field])
                        or displayed[field] != original[field]):
                    raise ValueError('设置不能无损显示：' + key + '.' + field)
        finally:
            card.deleteLater()

def _collect_loaded_config(config_obj):
    loaded_config = {
        "llm": {
            "api_base": config_obj.get("llm.api_base", ""),
            "api_key": config_obj.get("llm.api_key", ""),
            "model_name": config_obj.get("llm.model_name", ""),
            "request_timeout_seconds": config_obj.get("llm.request_timeout_seconds", 20),
            "fallback": {
                "enabled": config_obj.get("llm.fallback.enabled", False),
                "api_base": config_obj.get("llm.fallback.api_base", ""),
                "api_key": config_obj.get("llm.fallback.api_key", ""),
                "model_name": config_obj.get("llm.fallback.model_name", ""),
                "timeout_seconds": config_obj.get("llm.fallback.timeout_seconds", 20),
            },
        },
        "prompt": {
            "instructions": config_obj.get("prompt.instructions", []),
        },
        "business_hours": {
            "start": config_obj.get("business_hours.start", "08:00"),
            "end": config_obj.get("business_hours.end", "23:00"),
            "enforce": config_obj.get("business_hours.enforce", False),
        },
        "night_mode": {
            "start": config_obj.get("night_mode.start", "23:00"),
            "end": config_obj.get("night_mode.end", "08:00"),
        },
        "shipping_policy": config_obj.get("shipping_policy", {
            "origin": "广州", "dispatch_hours": 48,
            "presale_rule": "按商品页面标注的预售时间发货", "carrier": "申通快递",
        }),
    }
    loaded_config.update(_read_parity_settings(config_obj))
    return loaded_config


class _SnapshotConfig:
    def __init__(self, data):
        self._data = data

    def get(self, key, default=None):
        value = self._data
        for part in key.split('.'):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value


def _validate_existing_cards(config_data):
    # Match _validateAndSetConfig without touching the real controls or scene files.
    cards = (
        (LLMConfigCard, config_data["llm"]),
        (LLMFallbackConfigCard, config_data["llm"]),
        (PromptConfigCard, config_data["prompt"]),
        (BusinessHoursCard, {"business_hours": config_data["business_hours"]}),
        (NightModeCard, {"night_mode": config_data["night_mode"]}),
        (ShippingPolicyCard, {"shipping_policy": config_data["shipping_policy"]}),
    )
    for cls, values in cards:
        card = cls()
        try:
            card.setConfig(values)
        finally:
            card.deleteLater()


def _check_reset_file(config_obj):
    # reload 会为缺失文件自动建立默认值；先只读检查，避免意外写入。
    try:
        with open(config_obj.config_path, "rb") as stream:
            data = json.loads(stream.read().decode("utf-8"))
        if not isinstance(data, dict) or not data:
            raise ValueError()
        ConfigModel.model_validate(data)
        _validate_parity_display(data)
        _validate_existing_cards(_collect_loaded_config(_SnapshotConfig(data)))
    except Exception:
        raise ValueError("配置文件缺失、无法读取或内容异常") from None


def _llm_widget_fingerprints(card, fallback):
    return _config_field_fingerprints({"llm": card.draft_values(), "fallback": fallback.draft_values()})


def _preserve_unchanged_llm(values, original, baseline, current):
    if not isinstance(original, dict):
        return
    for section, source, dest in (("llm", original, values),
                                  ("fallback", original.get("fallback"), values.get("fallback"))):
        if not isinstance(source, dict) or not isinstance(dest, dict):
            continue
        for key in dest:
            marker = (section, key)
            if key in source and marker in baseline and baseline[marker] == current.get(marker):
                dest[key] = source[key]


def _other_widget_fingerprints(prompt, shipping, business, night):
    return _config_field_fingerprints({
        "prompt": {"instructions": prompt.instructions_edit.toPlainText()},
        "shipping_policy": shipping.draft_values(),
        "business_hours": business.getConfig()["business_hours"],
        "night_mode": night.getConfig()["night_mode"],
    })


def _preserve_unchanged_other(values, original, baseline, current):
    for section in ("prompt", "shipping_policy", "business_hours", "night_mode"):
        source, dest = original.get(section), values.get(section)
        if not isinstance(source, dict) or not isinstance(dest, dict):
            continue
        for key in dest:
            marker = (section, key)
            if key in source and marker in baseline and baseline[marker] == current.get(marker):
                dest[key] = source[key]


def _settings_value_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True).encode("utf-8")).digest()


def _merged_settings_snapshot(original, patch):
    merged = original.copy()
    for key, value in patch.items():
        existing = original.get(key)
        merged[key] = (_merged_settings_snapshot(existing, value)
                       if isinstance(existing, dict) and isinstance(value, dict) else value)
    return merged


def _write_verified_settings(config_obj, original, patch):
    """Write a Settings UI update and verify its entire result under the caller's lock."""
    expected = _merged_settings_snapshot(original, patch)
    config_obj.update(patch, save=True)
    digest, saved = _read_verified_config_file(config_obj)
    if _settings_value_digest(saved) != _settings_value_digest(expected):
        raise ValueError("设置写入结果不一致")
    return digest, saved


def _config_field_fingerprints(data):
    return {(section, field): _settings_value_digest(value)
            for section, fields in data.items() for field, value in fields.items()}


def _global_pacing_draft(ui):
    return {
        "reply_time": {
            "normal": ui.reply_time_card.normal_edit.text(),
            "first": ui.reply_time_card.first_edit.text(),
        },
        "human_coop": {
            "enabled": ui.human_coop_card.enable_switch.isChecked(),
            "wait": ui.human_coop_card.wait_edit.text(),
        },
    }


def _parity_widget_fingerprints(ui):
    result = _config_field_fingerprints(_global_pacing_draft(ui))
    result.update(_config_field_fingerprints(ui.keyword_handoff_card.getConfig()))
    result.update(_config_field_fingerprints(ui.cross_shop_notice_card.getConfig()))
    result.update(_config_field_fingerprints(ui.handoff_notify_card.getConfig()))
    result.update(_config_field_fingerprints({"auto_reply_marker": ui.auto_reply_mark_card.draft_values()}))
    result.update(_config_field_fingerprints({"global_fallback": ui.global_fallback_card.draft_values()}))
    return result


def _omit_unchanged_missing(values, original, baseline, current, forced_markers=()):
    """Keep a missing field missing unless it was changed or explicitly adopted."""
    forced_markers = frozenset(forced_markers)
    for marker, previous in baseline.items():
        if marker in forced_markers or previous != current.get(marker):
            continue
        section, field = marker
        path = ("llm", "fallback") if section == "fallback" else (section,)
        target, source = values, original
        for part in path:
            target = target.get(part) if isinstance(target, dict) else None
            source = source.get(part) if isinstance(source, dict) else None
        if isinstance(target, dict) and (not isinstance(source, dict) or field not in source):
            target.pop(field, None)
    # Do not create empty sections which were not present on disk.
    for section, subkey in (("llm", "fallback"),):
        target, source = values.get(section), original.get(section)
        if isinstance(target, dict) and target.get(subkey) == {} and (
                not isinstance(source, dict) or subkey not in source):
            target.pop(subkey, None)
    for section in list(values):
        if values[section] == {} and section not in original:
            values.pop(section)


def _legacy_section_unchanged(section, fields, original, baseline, current):
    if not isinstance(original.get(section), dict):
        return False
    return all((section, field) in baseline
               and baseline[(section, field)] == current.get((section, field))
               for field in fields)


class _SavedModelUnavailable(ValueError):
    """A user-facing reason for skipping a saved model probe."""


def _saved_model_request(fallback):
    try:
        _, data = _read_verified_config_file(config)
        primary = data.get("llm", {})
        selected = primary.get("fallback", {}) if fallback else primary
        enabled = selected.get("enabled", False) if fallback else True
        if type(enabled) is not bool:
            raise ValueError()
        values = {field: selected.get(field, "") for field in ("api_base", "api_key", "model_name")}
        if not all(isinstance(value, str) for value in values.values()):
            raise ValueError()
    except (AttributeError, ValueError):
        raise _SavedModelUnavailable("已保存的模型参数待核验，请重新加载配置。") from None
    if not enabled:
        raise _SavedModelUnavailable("已保存设置中，兜底模型已关闭。")
    if not values["api_key"].strip() or not values["model_name"].strip():
        raise _SavedModelUnavailable("请先保存 API Key 和模型名称。")
    try:
        primary_raw = primary.get("request_timeout_seconds", 20.0)
        fallback_raw = selected.get("timeout_seconds", 20.0) if fallback else None
        if isinstance(primary_raw, bool) or isinstance(fallback_raw, bool):
            raise ValueError()
        primary_timeout = float(primary_raw or 20.0)
        timeout = float(fallback_raw or primary_timeout) if fallback else primary_timeout
        if not math.isfinite(primary_timeout) or not math.isfinite(timeout):
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        raise _SavedModelUnavailable("已保存的请求超时设置无效。") from None
    return dict(values, timeout_seconds=max(1.0, timeout))


def _generation_request_key(request):
    values = dict(request, timeout_seconds=float(request["timeout_seconds"]))
    if not values["api_base"]:
        values["sdk_base_url"] = os.environ.get("OPENAI_BASE_URL", "")
    return _settings_value_digest(values)


class _ModelGenerationSession(QObject):
    """Share manual probes for one model role across the settings pages."""

    changed = pyqtSignal(object)
    _finished = pyqtSignal(object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = set()
        self._results = {}
        self._finished.connect(self._record_result, Qt.ConnectionType.QueuedConnection)

    def is_running(self, key):
        return key in self._running

    @property
    def has_activity(self):
        return bool(self._running or self._results)

    def result(self, key):
        entry = self._results.get(key)
        if entry is None:
            return None
        recorded, text = entry
        recorded_format = "%H:%M:%S" if recorded.date() == datetime.now().date() else "%Y-%m-%d %H:%M:%S"
        return f"{recorded:{recorded_format}} · {text}"

    def start(self, key, request):
        if self.is_running(key):
            return
        self._running.add(key)
        try:
            threading.Thread(target=self._run, args=(key, request), daemon=True).start()
        except RuntimeError:
            self._running.remove(key)
            raise
        self.changed.emit(key)

    def _run(self, key, request):
        try:
            from ui.model_diagnostics import check_model_generation
            result = check_model_generation(**request)
        except Exception:
            result = "样例测试未完成。请核对接口配置后重试。"
        try:
            self._finished.emit(key, result)
        except RuntimeError:
            # The settings window may have closed while the request was running.
            pass

    def _record_result(self, key, result):
        self._running.discard(key)
        self._results.pop(key, None)
        self._results[key] = (datetime.now(), result)
        if len(self._results) > 8:
            self._results.pop(next(iter(self._results)))
        self.changed.emit(key)


class _ModelGenerationCheck(QWidget):
    test_status_changed = pyqtSignal(str)
    _hint = "使用当前填写的参数发送样例，可能计入模型用量。"

    def __init__(self, read_draft, accessible_name, parent=None, *, session=None, saved=False,
                 button_text="测试生成"):
        super().__init__(parent)
        self._read_draft = read_draft
        self._session = session if session is not None else _ModelGenerationSession(self)
        self._revision = 0
        self._saved = saved
        self._requested = None
        self._shown_key = None
        self._last_result_key = None
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(12)
        self.test_button = PushButton(button_text, self)
        self.test_button.setAccessibleName(accessible_name)
        self._test_scope = ("使用已保存的参数发送固定样例，可能计入模型用量。"
                            if saved else self._hint)
        self.test_button.clicked.connect(self._start_test)
        self._layout.addWidget(self.test_button, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.status_label = CaptionLabel("待测试。" if saved else self._hint, self)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(f"color: {TOKENS.muted};")
        self._layout.addWidget(self.status_label, 1)
        self._session.changed.connect(self._test_changed)
        self._update_button_description(self.status_label.text())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = (QBoxLayout.Direction.TopToBottom if event.size().width() < 260
                     else QBoxLayout.Direction.LeftToRight)
        if self._layout.direction() != direction:
            self._layout.setDirection(direction)

    def invalidate(self, *_):
        self._revision += 1
        if self._requested is not None:
            self._set_status("参数已修改。当前测试结束后可重新测试。")
        elif self._session.has_activity:
            self.refresh_status()

    @property
    def has_test_activity(self):
        return self._session.has_activity

    def _set_status(self, text, *, sample_status=False):
        if self.status_label.text() != text:
            self.status_label.setText(text)
        self._update_button_description(text)
        if self._saved:
            self.test_status_changed.emit(text if sample_status else "")

    def _update_button_description(self, status):
        description = self._test_scope if status == self._test_scope else f"{self._test_scope}{status}"
        self.test_button.setToolTip(description)
        self.test_button.setAccessibleDescription(description)

    def _show_unavailable(self, reason):
        self._shown_key = None
        self.test_button.setEnabled(False)
        self._set_status(str(reason))

    def _current_key(self):
        try:
            return _generation_request_key(self._read_draft())
        except _SavedModelUnavailable as reason:
            self._show_unavailable(reason)
            return None

    def refresh_status(self):
        if self._requested is not None:
            if self._saved:
                current = self._current_key()
                if current == self._requested[0]:
                    self._display_status(current)
                elif current is not None:
                    self._set_status("已保存参数已变化，当前测试结束后可重新测试。")
            return
        current = self._current_key()
        if current is not None:
            self._display_status(current)

    def _display_status(self, key):
        self._shown_key = key
        if self._session.is_running(key):
            self.test_button.setEnabled(False)
            self._set_status("正在生成样例…", sample_status=True)
            return
        self.test_button.setEnabled(True)
        result = self._session.result(key)
        if result is not None:
            self._last_result_key = key
            self._set_status(result, sample_status=True)
        elif self._saved:
            changed = self._last_result_key is not None and self._last_result_key != key
            self._set_status("已保存参数已变化，请重新测试。" if changed else "待测试。")
        else:
            self._set_status(self._hint)

    def _start_test(self):
        if self._requested is not None:
            return
        try:
            request = self._read_draft()
            key = _generation_request_key(request)
            self._shown_key = key
            self._requested = (key, self._revision)
            self._session.start(key, request)
            self._display_status(key)
        except _SavedModelUnavailable as reason:
            self._show_unavailable(reason)
        except RuntimeError:
            self._requested = None
            self.test_button.setEnabled(True)
            self._set_status("无法启动模型测试，请重试。")

    def _test_changed(self, key):
        pending = self._requested
        if pending is not None:
            requested, revision = pending
            if key != requested or self._session.is_running(key):
                return
            self._requested = None
            if self._saved and self._session.result(requested) is not None:
                self._last_result_key = requested
            if revision != self._revision:
                self.test_button.setEnabled(True)
                self._set_status("参数已修改，请重新测试。")
                return
        current = self._current_key()
        if current is not None and (pending is not None or key in (current, self._shown_key)):
            self._display_status(current)


class _SavedModelDiagnosticsCard(CardWidget):
    settings_requested = pyqtSignal(bool)

    def __init__(self, parent=None, *, primary_session=None, fallback_session=None):
        super().__init__(parent)
        self.setObjectName("savedModelDiagnostics")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(StrongBodyLabel("已保存模型生成测试", self))
        description = CaptionLabel(
            "点击测试后，使用已保存的参数向模型服务发送固定样例，可能计入模型用量。"
            "测试仅验证模型生成，买家会话不参与。", self)
        description.setWordWrap(True)
        layout.addWidget(description)

        self.primary_check = _ModelGenerationCheck(
            lambda: _saved_model_request(False), "测试已保存主模型生成", self,
            session=primary_session, saved=True, button_text="测试主模型")
        self.fallback_check = _ModelGenerationCheck(
            lambda: _saved_model_request(True), "测试已保存兜底模型生成", self,
            session=fallback_session, saved=True, button_text="测试兜底模型")
        checks = (self.primary_check, self.fallback_check)
        button_width = max(check.test_button.sizeHint().width() for check in checks)
        for check in checks:
            check.test_button.setMinimumWidth(button_width)
            layout.addWidget(check)

        routes = FlowLayout(needAni=False)
        routes.setContentsMargins(0, 0, 0, 0)
        routes.setHorizontalSpacing(8)
        routes.setVerticalSpacing(8)
        self.primary_settings = PushButton("主模型设置", self)
        self.fallback_settings = PushButton("兜底模型设置", self)
        self.primary_settings.clicked.connect(lambda: self.settings_requested.emit(False))
        self.fallback_settings.clicked.connect(lambda: self.settings_requested.emit(True))
        routes.addWidget(self.primary_settings)
        routes.addWidget(self.fallback_settings)
        layout.addLayout(routes)
        self.return_to_quality_button = PushButton("返回回复质检", self)
        self.return_to_quality_button.hide()
        layout.addWidget(self.return_to_quality_button, 0, Qt.AlignmentFlag.AlignLeft)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_checks()

    def refresh_checks(self):
        for check in (self.primary_check, self.fallback_check):
            if self.isVisible() or check.has_test_activity:
                check.refresh_status()


class _ModelSettingsCard(CardWidget):
    save_requested = pyqtSignal()

    def _create_model_form(self):
        self._model_form = QFormLayout()
        self._model_form.setSpacing(12)
        self._model_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self._model_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._model_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._model_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft)
        return self._model_form

    def resizeEvent(self, event):
        super().resizeEvent(event)
        policy = (QFormLayout.RowWrapPolicy.WrapAllRows if event.size().width() < 380
                  else QFormLayout.RowWrapPolicy.WrapLongRows)
        if self._model_form.rowWrapPolicy() != policy:
            self._model_form.setRowWrapPolicy(policy)

    def _add_save_controls(self, layout, title):
        self._saved_parameter_status = ""
        self._saved_generation_feedback = ""
        self.saved_status = CaptionLabel("", self)
        self.saved_status.setTextFormat(Qt.TextFormat.PlainText)
        self.saved_status.setWordWrap(True)
        self.saved_status.setStyleSheet(f"color: {TOKENS.muted};")
        layout.addWidget(self.saved_status)

        self.save_btn = PushButton(title, self)
        self.save_btn.clicked.connect(self.save_requested.emit)
        actions = FlowLayout(needAni=False)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setHorizontalSpacing(8)
        actions.setVerticalSpacing(8)
        actions.addWidget(self.save_btn)
        self.saved_test_btn = PushButton("查看已保存模型测试", self)
        self.saved_test_btn.setAccessibleName(f"查看已保存{title.removeprefix('保存')}测试")
        self.saved_test_btn.setToolTip("打开网络诊断。只有点击对应的测试按钮才会发起请求，表单草稿会保留。")
        actions.addWidget(self.saved_test_btn)
        layout.addLayout(actions)

        self.save_feedback = CaptionLabel("", self)
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))

    def set_saved_generation_feedback(self, text):
        self._saved_generation_feedback = f"已保存参数测试 · {text}" if text else ""
        self._render_saved_status()

    def _set_saved_parameter_status(self, text):
        self._saved_parameter_status = text
        self._render_saved_status()

    def _render_saved_status(self):
        text = "\n".join(filter(None, (self._saved_parameter_status, self._saved_generation_feedback)))
        if self.saved_status.text() != text:
            self.saved_status.setText(text)

    def _clear_save_feedback(self, *_):
        self.set_save_feedback("")

    @staticmethod
    def _parse_timeout(value: str, default: int = 20) -> int | float:
        try:
            seconds = float(str(value or "").strip())
            if not math.isfinite(seconds):
                return default
        except Exception:
            return default
        seconds = max(5.0, min(seconds, 120.0))
        return int(seconds) if seconds.is_integer() else seconds


class LLMConfigCard(_ModelSettingsCard):
    def __init__(self, parent=None, *, generation_session=None):
        super().__init__(parent)
        self.setupUI(generation_session)

    def setupUI(self, generation_session):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("主模型")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = self._create_model_form()

        self.api_base_edit = LineEdit()
        self.api_base_edit.setPlaceholderText("留空使用 SDK 默认地址")
        self.api_base_edit.setToolTip("支持 OpenAI 兼容接口。留空时使用 SDK 默认地址。")
        form_layout.addRow("API 地址", self.api_base_edit)

        self.api_key_edit = PasswordLineEdit()
        self.api_key_edit.setPlaceholderText("输入您的 API Key")
        self.api_key_edit.setAccessibleName("主模型 API Key")
        self.api_key_edit.viewButton.setAccessibleName("查看主模型密钥")
        form_layout.addRow("API Key", self.api_key_edit)

        self.model_name_edit = LineEdit()
        self.model_name_edit.setPlaceholderText("输入模型名称")
        form_layout.addRow("模型名称", self.model_name_edit)

        self.timeout_edit = LineEdit()
        self.timeout_edit.setPlaceholderText("20")
        form_layout.addRow("请求超时（秒）", self.timeout_edit)

        layout.addLayout(form_layout)

        def read_generation_draft():
            values = self.getConfig()
            values["timeout_seconds"] = values.pop("request_timeout_seconds")
            return values

        self.generation_check = _ModelGenerationCheck(
            read_generation_draft, "测试主模型生成", self, session=generation_session)
        layout.addWidget(self.generation_check)
        self._add_save_controls(layout, "保存主模型")
        for field in (self.api_base_edit, self.api_key_edit, self.model_name_edit, self.timeout_edit):
            field.textChanged.connect(self.generation_check.invalidate)
            field.textChanged.connect(self._clear_save_feedback)

    def draft_values(self):
        return {
            "api_base": self.api_base_edit.text(),
            "api_key": self.api_key_edit.text(),
            "model_name": self.model_name_edit.text(),
            "request_timeout_seconds": self.timeout_edit.text(),
        }

    def getConfig(self) -> dict:
        values = {field: value.strip() for field, value in self.draft_values().items()}
        values["request_timeout_seconds"] = self._parse_timeout(values["request_timeout_seconds"])
        return values

    def set_saved_status(self, saved_config):
        text = "主模型配置待核验。"
        if saved_config is not None:
            values = saved_config.get("llm", {})
            model_name = str(values.get("model_name") or "").strip()
            text = (f"已保存主模型 · {model_name}" if model_name and str(values.get("api_key") or "").strip()
                    else "主模型缺少已保存的 API Key 或模型名称。")
        self._set_saved_parameter_status(text)

    def setConfig(self, config_data: dict):
        self.api_base_edit.setText(config_data.get("api_base", ""))
        self.api_key_edit.setText(config_data.get("api_key", ""))
        self.model_name_edit.setText(config_data.get("model_name", ""))
        self.timeout_edit.setText(str(config_data.get("request_timeout_seconds", 20)))


class LLMFallbackConfigCard(_ModelSettingsCard):
    def __init__(self, parent=None, *, generation_session=None):
        super().__init__(parent)
        self.setupUI(generation_session)

    def setupUI(self, generation_session):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("兜底模型")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = self._create_model_form()

        self.fallback_enabled_combo = ComboBox()
        self.fallback_enabled_combo.addItems(["关闭", "开启"])
        form_layout.addRow("启用兜底模型", self.fallback_enabled_combo)

        self.fallback_api_base_edit = LineEdit()
        self.fallback_api_base_edit.setPlaceholderText("OpenAI兼容接口地址")
        self.fallback_api_base_edit.setToolTip("留空时使用 SDK 默认地址。")
        form_layout.addRow("API 地址", self.fallback_api_base_edit)

        self.fallback_api_key_edit = PasswordLineEdit()
        self.fallback_api_key_edit.setPlaceholderText("兜底模型API Key")
        self.fallback_api_key_edit.setAccessibleName("兜底模型 API Key")
        self.fallback_api_key_edit.viewButton.setAccessibleName("查看兜底模型密钥")
        form_layout.addRow("API Key", self.fallback_api_key_edit)

        self.fallback_model_name_edit = LineEdit()
        self.fallback_model_name_edit.setPlaceholderText("兜底模型名称")
        form_layout.addRow("模型名称", self.fallback_model_name_edit)

        self.fallback_timeout_edit = LineEdit()
        self.fallback_timeout_edit.setPlaceholderText("20")
        form_layout.addRow("请求超时（秒）", self.fallback_timeout_edit)

        layout.addLayout(form_layout)

        description_label = CaptionLabel(
            "兜底配置完整并成功初始化后，主模型超时、报错或返回空内容时可尝试使用兜底模型。"
        )
        description_label.setWordWrap(True)
        description_label.setStyleSheet("color: #66758A; padding: 8px 0;")
        layout.addWidget(description_label)

        self.fallback_warning = CaptionLabel(
            "兜底配置未完成，当前不可用：请补全兜底 API Key 和模型名称，或关闭兜底。"
        )
        self.fallback_warning.setWordWrap(True)
        self.fallback_warning.setStyleSheet("color: #b45309; padding: 4px 0;")
        layout.addWidget(self.fallback_warning)
        self.fallback_enabled_combo.currentIndexChanged.connect(self._refresh_fallback_warning)
        self.fallback_api_key_edit.textChanged.connect(self._refresh_fallback_warning)
        self.fallback_model_name_edit.textChanged.connect(self._refresh_fallback_warning)
        self._fallback_baseline = None
        self._refresh_fallback_warning()

        def read_fallback_draft():
            draft = self.getConfig()["fallback"]
            draft.pop("enabled")  # Test the form even before fallback is enabled.
            return draft

        self.generation_check = _ModelGenerationCheck(
            read_fallback_draft, "测试兜底模型生成", self, session=generation_session)
        layout.addWidget(self.generation_check)
        self._add_save_controls(layout, "保存兜底模型")
        self.fallback_enabled_combo.currentIndexChanged.connect(self._clear_save_feedback)
        for field in (self.fallback_api_base_edit, self.fallback_api_key_edit,
                      self.fallback_model_name_edit, self.fallback_timeout_edit):
            field.textChanged.connect(self.generation_check.invalidate)
            field.textChanged.connect(self._clear_save_feedback)

    def _refresh_fallback_warning(self, *_):
        self.fallback_warning.setVisible(bool(self.missing_fallback_fields()))

    def missing_fallback_fields(self):
        fallback = self.getConfig()["fallback"]
        if not fallback["enabled"]:
            return ()
        return tuple(name for name, value in (("API Key", fallback["api_key"]),
                                               ("模型名称", fallback["model_name"])) if not value)

    def _fallback_fingerprint(self):
        # Keep change detection independent of the masked field's presentation;
        # do not retain or expose a second copy of the configured secret.
        fallback = self.getConfig()["fallback"]
        key_digest = hashlib.sha256(fallback["api_key"].encode("utf-8")).digest()
        return (fallback["enabled"], fallback["api_base"], key_digest,
                fallback["model_name"], fallback["timeout_seconds"])

    def fallback_changed(self):
        return self._fallback_baseline != self._fallback_fingerprint()

    def mark_fallback_saved(self):
        self._fallback_baseline = self._fallback_fingerprint()

    def draft_values(self):
        return {
            "enabled": self.fallback_enabled_combo.currentIndex() == 1,
            "api_base": self.fallback_api_base_edit.text(),
            "api_key": self.fallback_api_key_edit.text(),
            "model_name": self.fallback_model_name_edit.text(),
            "timeout_seconds": self.fallback_timeout_edit.text(),
        }

    def getConfig(self) -> dict:
        values = {field: value.strip() if isinstance(value, str) else value
                  for field, value in self.draft_values().items()}
        values["timeout_seconds"] = self._parse_timeout(values["timeout_seconds"])
        return {"fallback": values}

    def set_saved_status(self, saved_config):
        text = "兜底模型配置待核验。"
        if saved_config is not None:
            values = saved_config.get("llm", {}).get("fallback", {})
            if isinstance(values, dict):
                model_name = str(values.get("model_name") or "").strip()
                if not values.get("enabled"):
                    text = "已保存设置 · 兜底模型关闭"
                elif model_name and str(values.get("api_key") or "").strip():
                    text = f"已保存兜底模型 · {model_name}"
                else:
                    text = "已开启兜底模型，缺少已保存的 API Key 或模型名称。"
        self._set_saved_parameter_status(text)

    def setConfig(self, config_data: dict):
        fallback_config = config_data.get("fallback", {})
        if not isinstance(fallback_config, dict):
            fallback_config = {}
        self.fallback_enabled_combo.setCurrentIndex(1 if fallback_config.get("enabled", False) else 0)
        self.fallback_api_base_edit.setText(fallback_config.get("api_base", ""))
        self.fallback_api_key_edit.setText(fallback_config.get("api_key", ""))
        self.fallback_model_name_edit.setText(fallback_config.get("model_name", ""))
        self.fallback_timeout_edit.setText(str(fallback_config.get("timeout_seconds", 20)))
        self.mark_fallback_saved()
        self._refresh_fallback_warning()


class PromptConfigCard(CardWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("全局业务提示词")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        self.instructions_edit = QTextEdit()
        self.instructions_edit.setPlaceholderText("每行一条提示词规则")
        self.instructions_edit.setAccessibleName("全局业务提示词")
        self.instructions_edit.setTabChangesFocus(True)
        self.instructions_edit.setMinimumHeight(280)
        self.instructions_edit.setAcceptRichText(False)
        self.instructions_edit.setStyleSheet(
            "QTextEdit { color: #142235; background-color: #ffffff; }"
        )
        layout.addWidget(self.instructions_edit)

        description_label = CaptionLabel(
            "每行填写一条业务规则。点击「保存全部设置」后，规则将用于后续 AI 回复生成。"
        )
        self.instructions_edit.setAccessibleDescription(description_label.text())
        description_label.setWordWrap(True)
        description_label.setStyleSheet("color: #66758A; padding: 8px 0;")
        layout.addWidget(description_label)

    def getConfig(self) -> dict:
        lines = [
            line.strip()
            for line in self.instructions_edit.toPlainText().splitlines()
            if line.strip()
        ]
        return {"instructions": lines}

    def setConfig(self, config_data: dict):
        instructions = config_data.get("instructions", [])
        if not isinstance(instructions, list):
            instructions = []
        self.instructions_edit.setPlainText("\n".join(str(item).strip() for item in instructions if str(item).strip()))


class ScenePromptSaveError(Exception):
    """A scene prompt write failed after zero or more earlier writes."""


class ScenePromptConfigCard(CardWidget):
    global_prompt_requested = pyqtSignal()

    PROMPT_FILES = {
        "presale": "runtime/scene_prompts_review/presale_prompt.txt",
        "insale": "runtime/scene_prompts_review/insale_prompt.txt",
        "aftersale": "runtime/scene_prompts_review/aftersale_prompt.txt",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._failed_scenes = set()
        self._conflict_scenes = set()
        # Disk baselines include None for a missing file, distinct from an
        # existing empty file. Editor baselines reflect Qt's text normalization.
        self._prompt_baselines = {}
        self._editor_baselines = {key: "" for key in self.PROMPT_FILES}
        self.setupUI()

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("场景提示词")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        self.presale_edit = self._create_prompt_editor("售前场景提示词")
        self.insale_edit = self._create_prompt_editor("售中场景提示词")
        self.aftersale_edit = self._create_prompt_editor("售后场景提示词")

        description_label = CaptionLabel(
            "保存后写入旧版客服的场景提示词文件。当前原生全店接待不读取这些文件，"
            "请使用全局业务提示词或店铺 AI 配置。"
        )
        description_label.setWordWrap(True)
        description_label.setStyleSheet("color: #66758A; padding: 8px 0;")
        layout.addWidget(description_label)
        self.global_prompt_button = PushButton("定位到全局业务提示词")
        self.global_prompt_button.clicked.connect(self.global_prompt_requested.emit)
        layout.addWidget(self.global_prompt_button, alignment=Qt.AlignmentFlag.AlignLeft)
        for editor in (self.presale_edit, self.insale_edit, self.aftersale_edit):
            label = QLabel(editor.accessibleName())
            label.setBuddy(editor)
            layout.addWidget(label)
            layout.addWidget(editor)
            editor.setAccessibleDescription(description_label.text())

        self.read_warning = CaptionLabel()
        self.read_warning.setWordWrap(True)
        self.read_warning.setStyleSheet("color: #b45309; padding: 4px 0;")
        layout.addWidget(self.read_warning)
        self.retry_read_btn = PushButton("重试读取失败的场景")
        self.retry_read_btn.clicked.connect(self.retryFailedPrompts)
        layout.addWidget(self.retry_read_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        self._refresh_read_warning()

    @staticmethod
    def _create_prompt_editor(name: str) -> QTextEdit:
        editor = QTextEdit()
        editor.setAccessibleName(name)
        editor.setTabChangesFocus(True)
        editor.setMinimumHeight(220)
        editor.setAcceptRichText(False)
        editor.setStyleSheet("QTextEdit { color: #142235; background-color: #ffffff; }")
        return editor

    @staticmethod
    def _read_prompt(relative_path: str) -> str | None:
        try:
            path = get_resource_path(relative_path)
            return path.read_bytes().decode("utf-8")
        except FileNotFoundError:
            return None

    @staticmethod
    def _write_prompt(relative_path: str, content: str) -> None:
        from pathlib import Path
        import tempfile

        path = get_resource_path(relative_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Avoid truncating the existing prompt when a write is interrupted.
        # Do not replace a symlink itself, which would change its meaning.
        if path.is_symlink():
            raise OSError("场景 Prompt 路径是符号链接，不能安全替换")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", suffix=".tmp", delete=False,
            ) as output:
                temporary = Path(output.name)
                output.write(str(content or "").strip() + "\n")
            temporary.replace(path)
            temporary = None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def _scene_editors(self):
        return {"presale": ("售前", self.presale_edit),
                "insale": ("售中", self.insale_edit),
                "aftersale": ("售后", self.aftersale_edit)}

    @staticmethod
    def _written_prompt_text(content):
        # Match TextIOWrapper's default platform newline conversion without
        # rereading and accidentally accepting a concurrent external update.
        return (str(content or "").strip() + "\n").replace("\n", os.linesep)

    def _refresh_read_warning(self):
        names = [name for key, (name, _) in self._scene_editors().items()
                 if key in self._failed_scenes]
        conflicts = [name for key, (name, _) in self._scene_editors().items()
                     if key in self._conflict_scenes]
        messages = []
        if names:
            messages.append("场景 Prompt 读取失败：" + "、".join(names) +
                            "。已保留当前输入；请检查文件权限或编码后重试。")
        if conflicts:
            messages.append("场景 Prompt 文件已被其他程序修改：" + "、".join(conflicts) +
                            "。已保留草稿，请处理后再保存。")
        self.read_warning.setText("\n".join(messages))
        self.read_warning.setVisible(bool(messages))
        self.retry_read_btn.setVisible(bool(messages))
        self.retry_read_btn.setText("处理读取失败或文件变更" if conflicts else "重试读取失败的场景")

    @staticmethod
    def _editor_text(content):
        from PyQt6.QtGui import QTextDocument
        document = QTextDocument()
        document.setPlainText(content or "")
        return document.toPlainText()

    def loadPrompts(self):
        """Load each scene independently; an unreadable file is not an empty file."""
        for key, (_, editor) in self._scene_editors().items():
            try:
                content = self._read_prompt(self.PROMPT_FILES[key])
            except Exception:
                self._failed_scenes.add(key)
                continue
            editor.setPlainText(content or "")
            self._prompt_baselines[key] = content
            self._editor_baselines[key] = editor.toPlainText()
            self._failed_scenes.discard(key)
            self._conflict_scenes.discard(key)
        self._refresh_read_warning()

    def retryFailedPrompts(self):
        """Retry only failed scenes; never silently replace a user's draft."""
        for key, (name, editor) in self._scene_editors().items():
            if key not in self._failed_scenes and key not in self._conflict_scenes:
                continue
            try:
                content = self._read_prompt(self.PROMPT_FILES[key])
            except Exception:
                continue
            if editor.document().isModified() or editor.toPlainText():
                choice = self._choose_failed_scene_resolution(name)
                if choice == "later":
                    continue
                if choice == "disk":
                    editor.setPlainText(content or "")
            else:
                editor.setPlainText(content or "")
            self._prompt_baselines[key] = content
            self._editor_baselines[key] = self._editor_text(content)
            self._failed_scenes.discard(key)
            self._conflict_scenes.discard(key)
        self._refresh_read_warning()

    def _choose_failed_scene_resolution(self, name):
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle("处理未保存的场景输入")
        dialog.setText(
            f"{name}场景已有未保存输入。保留草稿后，下次保存将覆盖文件；"
            "载入原文件会放弃该场景草稿；暂不处理将继续暂停保存。"
            "其他场景的输入不会改变。"
        )
        keep = dialog.addButton("保留草稿", QMessageBox.ButtonRole.AcceptRole)
        load = dialog.addButton("载入原文件", QMessageBox.ButtonRole.DestructiveRole)
        later = dialog.addButton("暂不处理", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(later)
        dialog.exec()
        if dialog.clickedButton() is keep:
            return "draft"
        if dialog.clickedButton() is load:
            return "disk"
        return "later"

    def hasReadErrors(self):
        return bool(self._failed_scenes)

    def validatePrompts(self):
        """Check edited scenes against their last explicitly accepted disk state."""
        for key, (_, editor) in self._scene_editors().items():
            if editor.toPlainText() == self._editor_baselines[key]:
                self._conflict_scenes.discard(key)
                continue
            if key in self._failed_scenes:
                continue
            if key not in self._prompt_baselines:
                self._failed_scenes.add(key)
                continue
            try:
                current = self._read_prompt(self.PROMPT_FILES[key])
            except Exception:
                self._failed_scenes.add(key)
                continue
            if current != self._prompt_baselines[key]:
                self._conflict_scenes.add(key)
            else:
                self._conflict_scenes.discard(key)
        self._refresh_read_warning()
        return not self._failed_scenes and not self._conflict_scenes

    def savePrompts(self):
        if not self.validatePrompts():
            raise ScenePromptSaveError("场景 Prompt 读取失败或文件已更改，未写入文件。")
        for key, (name, editor) in self._scene_editors().items():
            content = editor.toPlainText()
            if content == self._editor_baselines[key]:
                continue
            try:
                # Recheck immediately before each replacement. This detects
                # intervening changes but is not an interprocess atomic CAS.
                current = self._read_prompt(self.PROMPT_FILES[key])
                if current != self._prompt_baselines[key]:
                    self._conflict_scenes.add(key)
                    self._refresh_read_warning()
                    raise ScenePromptSaveError(f"{name}场景文件已更改，之前的场景可能已保存；请处理后重试。")
                self._write_prompt(self.PROMPT_FILES[key], content)
                self._prompt_baselines[key] = self._written_prompt_text(content)
                self._editor_baselines[key] = content
            except ScenePromptSaveError:
                raise
            except Exception as exc:
                raise ScenePromptSaveError(
                    f"{name}场景写入失败，之前的场景可能已保存；请检查后重试。"
                ) from exc


def _parse_picker_time(value):
    if not isinstance(value, str):
        return QTime()
    result = QTime.fromString(value, "HH:mm")
    if result.isValid():
        return result
    try:
        parsed = datetime.strptime(value, "%H:%M")
        return QTime(parsed.hour, parsed.minute)
    except ValueError:
        return QTime()

def _fit_time_card(card, width):
    # TimePicker defaults to two fixed 120px columns. Keep that geometry on
    # wide cards, but let both editable columns fit on a narrow card.
    compact = width < 360
    if getattr(card, "_time_card_compact", None) == compact:
        return
    card._time_card_compact = compact
    for picker in (card.start_time_picker, card.end_time_picker):
        for index in (0, 1):
            picker.setColumnWidth(index, 80 if compact else 120)
        picker.updateGeometry()
    adopt = getattr(card, "adopt_missing_times", None)
    if adopt is not None:
        adopt.setText("保存当前显示时间以\n补全缺失项" if compact else "保存当前显示时间以补全缺失项")
    card.updateGeometry()


class BusinessHoursCard(CardWidget):
    save_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("营业时间设置")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        self.start_time_picker = TimePicker()
        self.start_time_picker.setTime(QTime(8, 0))
        self.start_time_picker.setAccessibleName("营业开始时间")
        form_layout.addRow("开始时间:", self.start_time_picker)

        self.end_time_picker = TimePicker()
        self.end_time_picker.setTime(QTime(23, 0))
        self.end_time_picker.setAccessibleName("营业结束时间")
        form_layout.addRow("结束时间:", self.end_time_picker)
        for picker in (self.start_time_picker, self.end_time_picker):
            for column, unit in zip(picker.columns, ("小时", "分钟")):
                description = f"{picker.accessibleName()} · {unit}"
                column.setAccessibleDescription(description)
                column.setToolTip(description)

        layout.addLayout(form_layout)

        self.enforce_switch = CheckBox("非营业时间暂停自动回复")
        self.enforce_switch.setChecked(False)
        layout.addWidget(self.enforce_switch)

        self.scope_note = CaptionLabel(
            "已保存且时间完整时，开启后营业时间外新买家消息不自动生成与发送；控件更改保存后生效。"
        )
        self.scope_note.setObjectName("business-hours-scope-note")
        self.scope_note.setWordWrap(True)
        self.scope_note.setToolTip(self.scope_note.text())
        self.scope_note.setAccessibleName(self.scope_note.text())
        self.scope_note.setStyleSheet("color: #66758A; padding: 8px 0;")
        layout.addWidget(self.scope_note)
        self.saved_summary = CaptionLabel("")
        self.saved_summary.setWordWrap(True)
        layout.addWidget(self.saved_summary)
        self.saved_status_note = CaptionLabel()
        self.saved_status_note.setObjectName("business-hours-saved-status")
        self.saved_status_note.setWordWrap(True)
        self.saved_status_note.setStyleSheet("color: #B87916; padding: 4px 0;")
        layout.addWidget(self.saved_status_note)
        self.adopt_missing_times = CheckBox("保存当前显示时间以补全缺失项")
        adopt_tip = ("勾选后，保存营业时间会将当前显示值写入缺失的起止时间。"
                     "若已开启非营业时间暂停自动回复，保存后可能启用时间限制。")
        self.adopt_missing_times.setToolTip(adopt_tip)
        self.adopt_missing_times.setAccessibleDescription(adopt_tip)
        layout.addWidget(self.adopt_missing_times)
        self.adopt_times_note = CaptionLabel(
            "点击「保存营业时间」后补全缺失时间。已开启暂停自动回复时，保存后会按该时段限制。")
        self.adopt_times_note.setWordWrap(True)
        self.adopt_times_note.setStyleSheet("color: #B87916; padding: 4px 0;")
        layout.addWidget(self.adopt_times_note)
        self.adopt_missing_times.toggled.connect(self._refresh_adopt_times_note)
        self.save_btn = PushButton("保存营业时间")
        self.save_btn.clicked.connect(self.save_requested.emit)
        layout.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.save_feedback = CaptionLabel("")
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)
        self.set_saved_status(None)
        for picker in (self.start_time_picker, self.end_time_picker):
            picker.timeChanged.connect(self._clear_save_feedback)
        for checkbox in (self.enforce_switch, self.adopt_missing_times):
            checkbox.toggled.connect(self._clear_save_feedback)

    def _clear_save_feedback(self):
        self.set_save_feedback("")

    def _refresh_adopt_times_note(self, *_):
        visible = not self.adopt_missing_times.isHidden() and self.adopt_missing_times.isChecked()
        self.adopt_times_note.setVisible(visible)

    def set_saved_status(self, saved_config, clear_adoption=False):
        """Describe the last verified saved snapshot, not unsaved controls."""
        unknown = "已保存的营业时间状态暂无法核验；控件更改保存后生效。"
        summary = ""
        known = False
        if not isinstance(saved_config, dict):
            text = unknown
        else:
            try:
                snapshot = _SnapshotConfig(saved_config)
                enforce = bool(snapshot.get("business_hours.enforce", False))
                from core.reception_business_hours import business_hours_window
                _start, _end, effective = business_hours_window(snapshot.get)
                known = True
                if enforce and not effective:
                    if _start is None or _end is None:
                        text = ("上次核验的已保存营业时间缺失或无效，该配置不限制自动回复；"
                                "如需启用，请修改缺失的时间后保存，或勾选下方采用当前显示时间后保存。")
                    elif _start == _end:
                        text = ("上次核验的已保存营业时间起止相同，该配置不限制自动回复；"
                                "如需启用，请调整起止时间并保存。")
                    else:
                        text = "上次核验的已保存营业时间配置不限制自动回复，请检查配置。"
                else:
                    text = ""
                    if effective:
                        end_day = "次日 " if _start > _end else ""
                        summary = f"已保存的营业时间为 {_start:%H:%M} 至 {end_day}{_end:%H:%M}。"
                    else:
                        summary = "当前未启用营业时间限制。"
            except Exception:
                text = unknown
        if clear_adoption:
            self.adopt_missing_times.setChecked(False)
        section = saved_config.get("business_hours") if isinstance(saved_config, dict) else None
        missing = known and isinstance(saved_config, dict) and (
            not isinstance(section, dict) or "start" not in section or "end" not in section)
        self.adopt_missing_times.setVisible(missing)
        self.adopt_missing_times.setEnabled(missing)
        self._refresh_adopt_times_note()
        self.saved_summary.setText(summary)
        self.saved_summary.setVisible(bool(summary))
        self.saved_status_note.setText(text)
        self.saved_status_note.setToolTip(text)
        self.saved_status_note.setAccessibleName(text)
        self.saved_status_note.setVisible(bool(text))

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "start_time_picker") and hasattr(self, "end_time_picker"):
            _fit_time_card(self, event.size().width())

    def getConfig(self) -> dict:
        enforce = self.enforce_switch.isChecked()
        return {
            "businessHours": {
                "start": self.start_time_picker.getTime().toString("HH:mm"),
                "end": self.end_time_picker.getTime().toString("HH:mm"),
                "enforce": enforce,
            },
            "business_hours": {
                "start": self.start_time_picker.getTime().toString("HH:mm"),
                "end": self.end_time_picker.getTime().toString("HH:mm"),
                "enforce": enforce,
            },
        }

    def setConfig(self, config_data: dict):
        business_hours = config_data.get("businessHours", config_data.get("business_hours", {}))
        self.enforce_switch.setChecked(bool(business_hours.get("enforce", False)))
        start_time = _parse_picker_time(business_hours.get("start", "08:00"))
        if start_time.isValid():
            self.start_time_picker.setTime(start_time)
        end_time = _parse_picker_time(business_hours.get("end", "23:00"))
        if end_time.isValid():
            self.end_time_picker.setTime(end_time)


class NightModeCard(CardWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("夜间不转人工设置")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        self.scope_note = CaptionLabel(
            "此时间供旧版客服链路使用。当前原生全店接待不读取此设置。"
        )
        self.scope_note.setWordWrap(True)
        self.scope_note.setStyleSheet(f"color:{TOKENS.muted};")
        layout.addWidget(self.scope_note)

        self.human_coop_button = PushButton("查看当前接待的人机协作", self)
        self.human_coop_button.setToolTip("打开通用设置的 AI 设置分区并定位到人机协作。")
        layout.addWidget(self.human_coop_button, 0, Qt.AlignmentFlag.AlignLeft)

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        self.start_time_picker = TimePicker()
        self.start_time_picker.setTime(QTime(23, 0))
        form_layout.addRow("开始时间:", self.start_time_picker)

        self.end_time_picker = TimePicker()
        self.end_time_picker.setTime(QTime(8, 0))
        form_layout.addRow("结束时间:", self.end_time_picker)

        layout.addLayout(form_layout)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "start_time_picker") and hasattr(self, "end_time_picker"):
            _fit_time_card(self, event.size().width())

    def getConfig(self) -> dict:
        return {
            "night_mode": {
                "start": self.start_time_picker.getTime().toString("HH:mm"),
                "end": self.end_time_picker.getTime().toString("HH:mm"),
            }
        }

    def setConfig(self, config_data: dict):
        night_mode = config_data.get("night_mode", {})
        start_time = _parse_picker_time(night_mode.get("start", "23:00"))
        if start_time.isValid():
            self.start_time_picker.setTime(start_time)
        end_time = _parse_picker_time(night_mode.get("end", "08:00"))
        if end_time.isValid():
            self.end_time_picker.setTime(end_time)


class ShippingPolicyCard(CardWidget):
    """所有店铺共用的基础发货事实，保存后注入客服提示词。"""

    save_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        title = StrongBodyLabel("基础发货规则（所有店铺共用）")
        title.setWordWrap(True)
        title.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title)
        form = QFormLayout()
        form.setSpacing(10)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.origin_edit = LineEdit()
        self.dispatch_hours_edit = LineEdit()
        self.presale_rule_edit = LineEdit()
        self.carrier_edit = LineEdit()
        for label, field in (
            ("默认发货地", self.origin_edit),
            ("现货发出时限（小时）", self.dispatch_hours_edit),
            ("预售发货规则", self.presale_rule_edit),
            ("默认快递", self.carrier_edit),
        ):
            field.setAccessibleName(label)
            form.addRow(f"{label}:", field)
        self._shipping_form = form
        layout.addLayout(form)
        description_label = CaptionLabel(
            "发货或物流相关咨询时，这里作为默认参考；商品页专门标注和实际订单物流优先。"
        )
        description_label.setWordWrap(True)
        layout.addWidget(description_label)
        self.saved_status = CaptionLabel("已保存的发货规则待核验。")
        self.saved_status.setTextFormat(Qt.TextFormat.PlainText)
        self.saved_status.setWordWrap(True)
        layout.addWidget(self.saved_status)
        self.save_btn = PushButton("保存发货规则")
        self.save_btn.clicked.connect(self.save_requested.emit)
        layout.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.save_feedback = CaptionLabel("")
        self.save_feedback.setWordWrap(True)
        self.save_feedback.hide()
        layout.addWidget(self.save_feedback)

        for field in (self.origin_edit, self.dispatch_hours_edit, self.presale_rule_edit, self.carrier_edit):
            field.textChanged.connect(self._clear_save_feedback)

    def _clear_save_feedback(self):
        self.set_save_feedback("")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        form = getattr(self, "_shipping_form", None)
        if form is None:
            return
        margins = self.layout().contentsMargins()
        available = event.size().width() - margins.left() - margins.right()
        label_width = max(form.itemAt(row, QFormLayout.ItemRole.LabelRole).sizeHint().width()
                          for row in range(form.rowCount()))
        inline_width = label_width + form.horizontalSpacing() + 140
        policy = (QFormLayout.RowWrapPolicy.WrapAllRows if available < inline_width
                  else QFormLayout.RowWrapPolicy.WrapLongRows)
        if form.rowWrapPolicy() != policy:
            form.setRowWrapPolicy(policy)

    def set_saved_status(self, saved_config):
        text = "已保存的发货规则待核验。"
        if isinstance(saved_config, dict):
            try:
                from core.shipping_policy import get_shipping_policy
                policy = get_shipping_policy(saved_config.get("shipping_policy"))
                text = (f"当前接待参考 · {policy['origin']}发货 · 现货 {policy['dispatch_hours']} 小时内发出"
                        f"\n默认快递 {policy['carrier']} · 预售 {policy['presale_rule']}")
            except (ImportError, OverflowError):
                pass
        self.saved_status.setText(text)

    def set_save_feedback(self, text):
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(bool(text))

    def draft_values(self):
        return {
            "origin": self.origin_edit.text(),
            "dispatch_hours": self.dispatch_hours_edit.text(),
            "presale_rule": self.presale_rule_edit.text(),
            "carrier": self.carrier_edit.text(),
        }

    def getConfig(self) -> dict:
        policy = {key: value.strip() for key, value in self.draft_values().items()}
        try:
            policy["dispatch_hours"] = int(policy["dispatch_hours"])
        except ValueError:
            policy["dispatch_hours"] = 0
        return {"shipping_policy": policy}

    def setConfig(self, data: dict):
        policy = data.get("shipping_policy", {}) if isinstance(data, dict) else {}
        self.origin_edit.setText(str(policy.get("origin", "广州")))
        self.dispatch_hours_edit.setText(str(policy.get("dispatch_hours", 48)))
        self.presale_rule_edit.setText(str(policy.get("presale_rule", "按商品页面标注的预售时间发货")))
        self.carrier_edit.setText(str(policy.get("carrier", "申通快递")))

    def isComplete(self) -> bool:
        return self.first_incomplete_field(self.getConfig()["shipping_policy"]) is None

    def first_incomplete_field(self, policy):
        if not policy["origin"]:
            return self.origin_edit
        if not 1 <= policy["dispatch_hours"] <= 720:
            return self.dispatch_hours_edit
        if not policy["presale_rule"]:
            return self.presale_rule_edit
        return self.carrier_edit if not policy["carrier"] else None


class SettingUI(QFrame):
    # OneDesk 菜单图标名（settingscontrol BAML MenuIcon_*，按分区顺序），
    # 类属性：createContentWidget（页头）早于 _create_section_navigation 使用。
    _order_payment_loaded = pyqtSignal(str, str, object)
    remark_workspace_requested = pyqtSignal()
    human_followups_requested = pyqtSignal()
    return_to_reply_quality_requested = pyqtSignal()
    _SETTINGS_MENU_ICONS = (
        "user", "bell", "network", "settings", "ai",
        "fallback", "power", "order", "settings")

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.logger = get_logger("SettingUI")
        self._order_payment_pending = False
        self._order_payment_loaded.connect(self._show_order_payment)
        self._saved_model_refresh_timer = QTimer(self)
        self._saved_model_refresh_timer.setInterval(5000)
        self._saved_model_refresh_timer.timeout.connect(self._refresh_saved_model_views)
        self.setupUI()
        self.loadConfig()
        self.setObjectName("设置")

    def _return_to_shell_sections(self):
        """转发壳导航「返回设置分区」：按钮宿主在本页，动作归壳。"""
        window = self.window()
        show = getattr(window, "_show_settings_shell_navigation", None)
        if show is not None:
            show(True)

    def _contact_support(self):
        """联系客服：复用主窗口的二维码 TeachingTip；无主窗口时降级为提示。"""
        window = self.window()
        show = getattr(window, "showQRCode", None)
        if callable(show):
            show()
            return
        from qfluentwidgets import InfoBar, InfoBarPosition
        InfoBar.info("联系客服", "请联系客服开通。", orient=Qt.Orientation.Horizontal,
                     isClosable=True, position=InfoBarPosition.TOP, duration=2500, parent=self)

    def _reopen_order_payment(self, order_id):
        """Read an existing order before displaying its payment code."""
        from core.quota_client import quota_client

        if (self._order_payment_pending or not self.my_orders_card.isVisible()
                or not order_id.isascii() or not order_id.isdecimal() or len(order_id) > 19):
            return
        client = quota_client()
        account = client.phone() if client is not None and client.logged_in() else None
        if not account:
            self.my_orders_card.refresh()
            return
        self._order_payment_pending = True

        def read_order():
            try:
                order = client.order_status(order_id)
            except Exception:
                order = None
            try:
                self._order_payment_loaded.emit(account, order_id, order)
            except RuntimeError:
                pass  # The settings window has closed.

        try:
            threading.Thread(target=read_order, name="settings-order-payment", daemon=True).start()
        except RuntimeError:
            self._show_order_payment(account, order_id, None)

    def _show_order_payment(self, account, order_id, order):
        from core.quota_client import quota_client

        self._order_payment_pending = False
        client = quota_client()
        if (not self.my_orders_card.isVisible() or getattr(self.window(), "_closing", False)
                or client is None or not client.logged_in() or client.phone() != account):
            return
        if not isinstance(order, dict) or str(order.get("id")) != order_id:
            message = "暂时无法核对该订单，请刷新后重试。"
        elif order.get("status") != "pending":
            self.my_orders_card.refresh()
            message = "订单状态已更新，请查看订单列表。"
        else:
            code = order.get("code_url")
            try:
                link = urlsplit(code) if isinstance(code, str) else None
                amount = float(str(order.get("price", "")).strip().removeprefix("¥"))
            except (TypeError, ValueError):
                link, amount = None, 0
            if (link is not None and len(code) <= 1024 and link.scheme == "weixin" and link.netloc == "wxpay"
                    and link.path == "/bizpayurl" and link.query.startswith("pr=")
                    and len(link.query) > 3 and math.isfinite(amount) and amount > 0):
                from ui.membership_plans import _WechatPayDialog
                _WechatPayDialog(self.window(), order_id, order.get("item") or "订单", amount, code).exec()
                self.my_orders_card.refresh()
                return
            message = "这笔订单暂未收到可用的微信支付码，请联系支持。"
        InfoBar.warning("我的订单", message, orient=Qt.Orientation.Horizontal, isClosable=True,
                        position=InfoBarPosition.TOP, duration=3500, parent=self)

    def setupUI(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # 「返回设置分区」宿主必须是设置页自身：2026-11-17 侧栏按页面区分
        # 后 navigationInterface 仅在 AI 配置系页面可见——此前挂在
        # navigationInterface.panel 里的返回按钮在 settings 页（override 态）
        # 永远不可见（父链隐藏），override 语义失去唯一表达入口。
        return_button = QPushButton("返回设置分区", self)
        return_button.setObjectName("settings-sections-return")
        return_button.setToolTip("返回当前设置页面的分区导航，保留未保存的输入")
        return_button.clicked.connect(self._return_to_shell_sections)
        return_button.hide()
        main_layout.insertWidget(0, return_button)
        self.settings_sections_return = return_button

        header_widget = self.createHeaderWidget()  # 整页头已移除（空壳）
        self._settings_footer = self.createFooterBar()
        self._settings_footer.hide()
        content_widget = self.createContentWidget()
        content_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        content_row.setContentsMargins(0, 0, 0, 0)
        content_row.setSpacing(12)
        self._settings_content_row = content_row
        # _create_section_navigation 返回带固定标题的面板；滚动区本体
        # 存在 self._settings_navigation（ensureWidgetVisible 等仍指向它）。
        settings_nav_panel = self._create_section_navigation()
        self._settings_navigation_narrow = None
        self._settings_navigation_integrated = False
        content_row.addWidget(settings_nav_panel)
        # OneDesk 1:1：底部按钮条只在内容区（右列）下方右对齐，不横跨
        # 左导航；整页头空壳不再加入布局（消除顶部多余空隙）。
        right_column = QVBoxLayout()
        right_column.setContentsMargins(0, 0, 0, 0)
        right_column.setSpacing(8)
        right_column.addWidget(content_widget, 1)
        right_column.addWidget(self._settings_footer)
        content_row.addLayout(right_column, 1)

        self.save_btn.clicked.connect(self.onSaveConfig)
        self.reset_btn.clicked.connect(self._cancel_settings_edits)

        main_layout.addLayout(content_row, 1)
        self._arrange_section_navigation()

    def createHeaderWidget(self):
        """整页头（系统设置标题 + 重置/保存行）已按用户要求移除。

        保存功能下移为右下角固定按钮条（OneDesk 原程序 1:1：底部
        「取消」「保存并生效」），见 createFooterBar。方法保留空实现
        以防外部残留引用。
        """
        return QWidget()

    def createFooterBar(self):
        """Right-aligned settings actions and persistent configuration feedback."""
        bar = QWidget()
        bar.setObjectName("settingsFooterBar")
        bar.setStyleSheet("QWidget#settingsFooterBar { background:transparent; border:none; }")
        footer_layout = QVBoxLayout(bar)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(6)
        self._config_read_notice = QWidget(bar)
        notice_layout = QHBoxLayout(self._config_read_notice)
        notice_layout.setContentsMargins(0, 0, 0, 0)
        self._config_read_text = QLabel()
        self._config_read_text.setTextFormat(Qt.TextFormat.PlainText)
        self._config_read_text.setWordWrap(True)
        self._config_read_text.setStyleSheet(f"color:{TOKENS.danger};")
        notice_layout.addWidget(self._config_read_text, 1)
        self._config_read_retry = PushButton("重新核验")
        self._config_read_retry.setAccessibleName("重新核验已保存的通用设置")
        self._config_read_retry.setToolTip("核对当前已保存版本，保留尚未提交的输入。")
        self._config_read_retry.clicked.connect(self._retry_config_read)
        notice_layout.addWidget(self._config_read_retry)
        self._config_read_notice.hide()
        footer_layout.addWidget(self._config_read_notice)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addStretch(1)

        font = preferred_font(10)
        font.setPixelSize(14)
        self.reset_btn = PushButton("取消")
        self.reset_btn.setToolTip("放弃通用设置各分区的未保存修改，并重新读取配置。")
        self.reset_btn.setAccessibleDescription(self.reset_btn.toolTip())
        self.reset_btn.setFont(font)
        self.reset_btn.setMinimumHeight(36)
        self.save_btn = PrimaryPushButton("保存全部设置")
        self.save_btn.setToolTip("校验并保存通用设置各分区的修改。只保存当前卡片时，请使用卡片内的保存按钮。")
        self.save_btn.setAccessibleDescription(self.save_btn.toolTip())
        self.save_btn.setFont(font)
        self.save_btn.setMinimumHeight(36)
        layout.addWidget(self.reset_btn)
        layout.addWidget(self.save_btn)
        footer_layout.addLayout(layout)
        return bar

    def createContentWidget(self):
        """每个分区一个独立页面（QStackedWidget 切换），不再是单滚动页。

        多页面结构（2026-11-14 用户要求）：左侧分区导航从「锚点滚动」
        升级为「整页切换」，每个子分页拥有完整的页头、内容卡片与独立
        滚动区；页面间跳转 = 导航点击 / show_settings_section(index) /
        校验聚焦 (_focus_settings_field) / main_ui open_tool。
        """
        primary_generation = _ModelGenerationSession(self)
        fallback_generation = _ModelGenerationSession(self)
        self.llm_config_card = LLMConfigCard(generation_session=primary_generation)
        self.llm_config_card.save_requested.connect(self._save_main_model)
        self.llm_fallback_config_card = LLMFallbackConfigCard(generation_session=fallback_generation)
        self.llm_fallback_config_card.save_requested.connect(self._save_fallback_model)
        self.prompt_config_card = PromptConfigCard()
        self.scene_prompt_config_card = ScenePromptConfigCard()
        self.scene_prompt_config_card.global_prompt_requested.connect(
            lambda: self._focus_settings_field(self._section_index("更多功能"),
                                               self.prompt_config_card.instructions_edit))
        self.business_hours_card = BusinessHoursCard()
        self.business_hours_card.save_requested.connect(self._save_business_hours)
        self.night_mode_card = NightModeCard()
        self.shipping_policy_card = ShippingPolicyCard()
        self.shipping_policy_card.save_requested.connect(self._save_shipping_policy)
        from ui.membership_panel import MembershipAccountCard
        self.membership_card = MembershipAccountCard()

        # OneDesk 1:1（settingscontrol BAML 实拍 + 文案提取）：分区顺序 =
        # 原程序通用设置菜单；每页 = 可选分区页头 + 原程序卡片 + 自有功能
        # 卡（追加页尾，核心能力不丢）。
        from ui.onedesk_settings_cards import (
            AutoReplyMarkCard, CacheManageCard, CrossShopNoticeCard,
            GlobalFallbackCard, HandoffNotifyCard, HumanCoopCard,
            KeywordHandoffCard, MyOrdersCard, NetworkDiagnosticsCard,
            QuotaPurchaseCard, ReplyTimeCard)
        self.cross_shop_notice_card = CrossShopNoticeCard()
        self.cross_shop_notice_card.save_requested.connect(self._save_message_notice)
        self.network_diagnostics_card = NetworkDiagnosticsCard()
        self.saved_model_diagnostics_card = _SavedModelDiagnosticsCard(
            primary_session=primary_generation, fallback_session=fallback_generation)
        self.saved_model_diagnostics_card.settings_requested.connect(self._open_saved_model_settings)
        self.llm_config_card.saved_test_btn.clicked.connect(lambda: self._open_saved_model_test(False))
        self.llm_fallback_config_card.saved_test_btn.clicked.connect(lambda: self._open_saved_model_test(True))
        self.saved_model_diagnostics_card.return_to_quality_button.clicked.connect(
            lambda: self.return_to_reply_quality_requested.emit())
        self.saved_model_diagnostics_card.primary_check.test_status_changed.connect(
            self.llm_config_card.set_saved_generation_feedback)
        self.saved_model_diagnostics_card.fallback_check.test_status_changed.connect(
            self.llm_fallback_config_card.set_saved_generation_feedback)
        self.cache_manage_card = CacheManageCard()
        self.auto_reply_mark_card = AutoReplyMarkCard()
        self.reply_time_card = ReplyTimeCard()
        self.human_coop_card = HumanCoopCard()
        self.night_mode_card.human_coop_button.clicked.connect(
            lambda: self._focus_settings_field(self._section_index("AI设置"),
                                               self.human_coop_card.shop_pacing_button,
                                               reveal_from=self.human_coop_card))
        self.reply_time_card.normal_edit.textChanged.connect(self._update_global_pacing_draft)
        self.reply_time_card.first_edit.textChanged.connect(self._update_global_pacing_draft)
        self.human_coop_card.wait_edit.textChanged.connect(self._update_global_pacing_draft)
        self.human_coop_card.enable_switch.checkedChanged.connect(self._update_global_pacing_draft)
        self.human_coop_card.save_requested.connect(self._save_global_pacing)
        self.keyword_handoff_card = KeywordHandoffCard()
        self.keyword_handoff_card.save_requested.connect(self._save_keyword_handoff)
        self.handoff_notify_card = HandoffNotifyCard()
        self.global_fallback_card = GlobalFallbackCard()
        self.global_fallback_card.save_requested.connect(self._save_global_fallback)
        self.global_fallback_card.save_button.installEventFilter(self)
        self.quota_purchase_card = QuotaPurchaseCard()
        self.my_orders_card = MyOrdersCard()
        # 卡片动作使用当前设置页的配置与订单服务。
        self.quota_purchase_card.contact_requested.connect(self._contact_support)
        self.handoff_notify_card.save_requested.connect(self._save_handoff_voice)
        self.handoff_notify_card.note_save_requested.connect(self._save_order_remark)
        self.handoff_notify_card.remark_requested.connect(self.remark_workspace_requested)
        self.handoff_notify_card.followups_requested.connect(self.human_followups_requested)
        self.my_orders_card.pay_requested.connect(self._reopen_order_payment)
        self.auto_reply_mark_card.save_requested.connect(self._save_auto_reply_marker)

        # OneDesk 1:1（用户信息设置页）：用户信息卡 + 设置密码卡；会员
        # 账户卡（本项目会员体系）保留页尾。
        from ui.setting_profile_cards import PasswordChangeCard, UserProfileCard
        self.user_profile_card = UserProfileCard()
        self.password_change_card = PasswordChangeCard()
        membership_button = getattr(self.password_change_card, "membership_button", None)
        if membership_button is not None:
            self.password_change_card.membership_requested.connect(self._open_membership_from_password)
            membership_button.installEventFilter(self)

        # _section_pages = (导航名, 页头标题或None, 页头描述或"", 卡片元组)
        # 前 8 个分区沿用参考工作台的导航分类，「更多功能」承载 Vutide 自有卡片。
        self._section_pages = (
            ("用户信息设置", None, "",
             (self.user_profile_card, self.password_change_card)),
            ("消息提醒", "跨店铺消息提醒", "设置新消息提示音的频率和店铺静音。",
             (self.cross_shop_notice_card,)),
            ("网络诊断", "网络诊断", "检查接待站点与模型地址的 HTTP 响应、已保存模型的生成和店铺状态。",
             (self.network_diagnostics_card, self.saved_model_diagnostics_card, self.cache_manage_card)),
            ("通用设置", None, "",
             (self.business_hours_card, self.shipping_policy_card)),
            ("AI设置", "AI设置", "设置回复时间、人机协作、自动回复标识和关键词转人工。",
             (self.auto_reply_mark_card, self.reply_time_card,
              self.human_coop_card, self.keyword_handoff_card,
              self.handoff_notify_card)),
            ("全局兜底设置", "全局兜底回复设置",
             "配置未答超时的全局固定回复。单店超时话术优先，生成失败时的兜底单独处理。",
             (self.global_fallback_card,)),
            ("AI算力购买", None, "",
             (self.quota_purchase_card,)),
            ("我的订单", "我的订单",
             "查看购买记录。未支付订单可重新查看支付码。",
             (self.my_orders_card,)),
            ("更多功能", None, "",
             (self.membership_card, self.night_mode_card, self.llm_config_card,
              self.llm_fallback_config_card, self.prompt_config_card, self.scene_prompt_config_card)),
        )

        stack = QStackedWidget()
        stack.setObjectName("settingsSectionStack")
        self._page_scrolls = []
        for page_index, (name, header_title, description, cards) in enumerate(self._section_pages):
            scroll_area = ScrollArea()
            scroll_area.setWidgetResizable(True)
            # Some settings cards have wide form labels; keep every field
            # reachable when the available width is narrower than their size.
            scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll_area.setStyleSheet("""
                ScrollArea {
                    border: none;
                    background-color: transparent;
                }
            """)
            container = QWidget()
            container.setObjectName("settingsPageContainer")
            layout = QVBoxLayout(container)
            layout.setSpacing(10 if page_index == 4 else 20)
            layout.setContentsMargins(20, 20, 20, 20)
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)

            # OneDesk 1:1：分区页头 = 标题(16px/600) + 描述(12px)，无图标；
            # header_title 为 None 的分区（用户信息设置/通用设置/AI算力购买）
            # 不渲染页头，内容卡片直接顶格。
            if page_index == 4:
                # Reference: the marker strip precedes the AI settings heading.
                layout.addWidget(cards[0])
            if header_title:
                heading = StrongBodyLabel(header_title)
                if page_index == 4:
                    heading.setObjectName("aiSettingsHeading")
                heading.setStyleSheet(
                    "font-size:16px;font-weight:600;color:#142235;border:none;background:transparent;")
                layout.addWidget(heading)
                note = QLabel(description)
                note.setStyleSheet(
                    "font-size:12px;color:#66758A;border:none;background:transparent;")
                note.setWordWrap(True)
                layout.addWidget(note)

            for card in (cards[1:] if page_index == 4 else cards):
                layout.addWidget(card)
            layout.addStretch()
            # objectName 限定：QWidget 类型选择器会匹配全部后代（曾把
            # CardWidget 自绘背景透明化），只清容器自身。
            container.setStyleSheet(
                "QWidget#settingsPageContainer { background-color: "
                + ("#FFFFFF" if page_index in (4, 5) else "transparent") + "; border: none; }")
            if page_index in (4, 5):
                viewport_name = "aiSettingsViewport" if page_index == 4 else "fallbackSettingsViewport"
                scroll_area.viewport().setObjectName(viewport_name)
                scroll_area.viewport().setStyleSheet(
                    f"QWidget#{viewport_name} {{ background-color:#FFFFFF; border:none; }}")
            scroll_area.setWidget(container)
            stack.addWidget(scroll_area)
            self._page_scrolls.append(scroll_area)

        self._settings_stack = stack
        return stack

    @property
    def _settings_scroll(self):
        """兼容属性：指向当前分区页的滚动区（main_ui 与测试契约）。"""
        return self._page_scrolls[self._settings_stack.currentIndex()]

    def _create_section_navigation(self):
        """Navigate the existing editors without rebuilding or saving them."""
        nav = QScrollArea(self)
        nav.setObjectName("settingsSectionNavigation")
        nav.setAccessibleName("通用设置分区导航")
        nav.horizontalScrollBar().setAccessibleName("横向查看其他设置分区")
        nav.setWidgetResizable(True)
        nav.setFrameShape(QFrame.Shape.NoFrame)
        nav.setStyleSheet("QScrollArea#settingsSectionNavigation { background:#FFFFFF; border:0; }")
        content = QWidget(nav)
        content.setStyleSheet("background:transparent;")
        row = QBoxLayout(QBoxLayout.Direction.TopToBottom, content)
        row.setContentsMargins(8, 8, 8, 8)
        row.setSpacing(3)
        self._settings_navigation_row = row
        # The first card anchors the section. Build navigation from the same
        # declarations as the stacked pages so a renamed or moved page stays in sync.
        self._settings_sections = tuple((name, cards[0]) for name, _, _, cards in self._section_pages)
        self._settings_nav_group = QButtonGroup(self)
        self._settings_nav_group.setExclusive(True)
        self._settings_nav_buttons = []
        self._settings_menu_icons = self._SETTINGS_MENU_ICONS
        for index, (name, card) in enumerate(self._settings_sections):
            button = QPushButton(name, content)
            button.setObjectName("settingsSectionButton")
            button.setAccessibleName(name)
            button.setCheckable(True)
            button.setMinimumHeight(40)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            font = preferred_font(10)
            font.setPixelSize(14)
            button.setFont(font)
            button.setIcon(self._menu_icon(self._settings_menu_icons[index]))
            button.setIconSize(QSize(16, 16))
            button.setProperty("menuIcon", self._settings_menu_icons[index])
            button.setStyleSheet(f"""
                QPushButton#settingsSectionButton {{ text-align:left; padding:0 14px; color:{TOKENS.muted};
                    background:transparent; border:1px solid transparent; border-radius:8px; }}
                QPushButton#settingsSectionButton:hover {{ background:{TOKENS.mist}; color:{TOKENS.deep_sea}; }}
                QPushButton#settingsSectionButton:checked {{ color:{TOKENS.online}; background:{TOKENS.mist_blue}; font-weight:600; }}
                QPushButton#settingsSectionButton:focus {{ border:1px solid {TOKENS.online}; }}
            """)
            self._settings_nav_group.addButton(button, index)
            self._settings_nav_buttons.append(button)
            button.installEventFilter(self)
            row.addWidget(button)
            button.clicked.connect(lambda _checked=False, i=index: self._show_settings_section(i))
        row.addStretch(1)
        nav.setWidget(content)
        self._settings_nav_buttons[0].setChecked(True)
        # 多页面结构：分区 = 独立页面，不再有滚动位置同步（每页自带滚动区）。
        # 标题固定在菜单滚动区上方（OneDesk 同款格局），不随菜单滚动。
        panel = QWidget(self)
        # OneDesk 1:1：左栏白底 + 右侧浅分隔线（非蓝灰底）。
        panel.setStyleSheet("background:#FFFFFF; border:0; border-right:1px solid #EDF0F4;")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)
        # OneDesk 1:1（settingscontrol L683-715）：18px SemiBold，
        # Margin 20,0,0,20。
        panel_title = StrongBodyLabel("通用设置")
        panel_title.setFont(QFont("Microsoft YaHei UI", 18, QFont.Weight.DemiBold))
        panel_title.setStyleSheet("color:#142235; padding:14px 16px 10px 20px; background:transparent;")
        panel_title.setObjectName("settingsPanelTitle")
        self._settings_section_panel_title = panel_title
        panel_layout.addWidget(panel_title)
        panel_layout.addWidget(nav, 1)
        self._settings_navigation = nav
        self._settings_nav_reveal_target = None
        self._settings_nav_reveal_value = 0
        self._settings_nav_scroll_revision = 0
        self._settings_nav_reveal_revision = 0
        nav.horizontalScrollBar().valueChanged.connect(self._settings_nav_scroll_changed)
        self._settings_nav_reveal_timer = QTimer(self)
        self._settings_nav_reveal_timer.setSingleShot(True)
        self._settings_nav_reveal_timer.timeout.connect(self._reveal_nav_after_resize)
        nav.installEventFilter(self)
        nav.viewport().installEventFilter(self)
        nav.widget().installEventFilter(self)
        nav.horizontalScrollBar().installEventFilter(self)
        self._settings_section_panel = panel
        return panel

    def set_shell_integrated_navigation(self, integrated):
        """Use the host's section rail while keeping standalone navigation."""
        self._settings_navigation_integrated = bool(integrated)
        if integrated:
            self._cancel_nav_reveal()
        panel = getattr(self, "_settings_section_panel", None)
        (panel if panel is not None else self._settings_navigation).setVisible(
            not self._settings_navigation_integrated)
        self._settings_content_row.invalidate()
        self._settings_content_row.activate()

    def _menu_icon(self, name, active=False):
        icon = {
            "user": FIF.PEOPLE, "bell": FIF.RINGER, "network": FIF.WIFI,
            "settings": FIF.SETTING, "ai": FIF.ROBOT, "fallback": FIF.CHAT,
            "power": FIF.SPEED_HIGH, "order": FIF.DOCUMENT,
        }.get(name, FIF.SETTING)
        return icon.icon(color=QColor(TOKENS.online if active else TOKENS.deep_sea))

    def _refresh_menu_icons(self, current):
        """Keep the selected section recognizable by its icon and label."""
        for i, button in enumerate(self._settings_nav_buttons):
            name = button.property("menuIcon")
            if name:
                button.setIcon(self._menu_icon(name, active=(i == current)))

    def _show_settings_section(self, index):
        """切换到分区独立页面（多页面结构：整页切换，非锚点滚动）。"""
        if not 0 <= index < len(self._settings_sections):
            return
        self._settings_stack.setCurrentIndex(index)
        section = self._settings_sections[index][0]
        self._settings_stack.setAccessibleName(f"通用设置，当前分区：{section}")
        self._settings_footer.setVisible(section not in ("用户信息设置", "网络诊断", "AI算力购买", "我的订单"))
        self._settings_nav_buttons[index].setChecked(True)
        self._refresh_menu_icons(index)
        self._settings_navigation.ensureWidgetVisible(self._settings_nav_buttons[index], 4, 4)
        self._sync_saved_model_refresh()

    def show_settings_section(self, index):
        """公开跳转入口（main_ui open_tool / 外部工具路由）。"""
        self._show_settings_section(index)

    def has_settings_section(self, name):
        return any(section_name == name for section_name, _ in self._settings_sections)

    def open_settings_section(self, name):
        """按分区名跳转（使用说明书面包屑「通用设置 → X」用）。"""
        for index, (section_name, _) in enumerate(self._settings_sections):
            if section_name == name:
                self._show_settings_section(index)
                return True
        return False

    def _open_membership_from_password(self):
        self._focus_settings_field(self._section_index("更多功能"),
                                   self.membership_card._action_button)

    def show_reception_diagnostics(self, *, focus_receipts=False, focus_followups=False,
                                   receipt_platform=None, focus_login=False):
        """Restore the diagnostics section while retaining its scroll position."""
        index = self._section_index("网络诊断")
        if self._settings_stack.currentIndex() != index:
            self._show_settings_section(index)
        card = self.network_diagnostics_card
        if focus_followups:
            button = card.human_followups_button
        elif focus_login:
            button = card.login_attention_button
        elif receipt_platform == "douyin":
            button = card.douyin_receipt_ledger_button
        elif focus_receipts or receipt_platform == "pinduoduo":
            button = card.receipt_ledger_button
        else:
            button = card.shop_attention_button
        if not button.isVisible() or not button.isEnabled():
            button = card.reception_status_button
        if button.isVisible() and button.isEnabled():
            self._settings_scroll.ensureWidgetVisible(button, 0, 0)
            button.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_reply_generation_diagnostics(self):
        """Reveal the saved primary-model test after opening it from reply quality."""
        self.saved_model_diagnostics_card.return_to_quality_button.show()
        self._open_saved_model_test(False)

    def _open_saved_model_test(self, fallback):
        card = self.saved_model_diagnostics_card
        check = card.fallback_check if fallback else card.primary_check
        check.refresh_status()
        button = check.test_button
        self._focus_settings_field(self._section_index("网络诊断"),
                                   button if button.isEnabled() else
                                   (card.fallback_settings if fallback else card.primary_settings))

    def _open_saved_model_settings(self, fallback):
        card = self.llm_fallback_config_card if fallback else self.llm_config_card
        field = card.fallback_model_name_edit if fallback else card.model_name_edit
        index = next(i for i, (_, _, _, cards) in enumerate(self._section_pages) if card in cards)
        self._focus_settings_field(index, field)

    def focus_orders_section(self):
        """外部入口（AI配置·算力消耗明细）：跳转到"我的订单"页。"""
        self._show_settings_section(self._section_index("我的订单"))

    def _section_index(self, name):
        """按分区名查索引（避免 onSaveConfig 里硬编码 stack index 错页）。"""
        names = [section_name for section_name, _card in self._settings_sections]
        return names.index(name) if name in names else 0

    def _focus_settings_field(self, index, field, *, reveal_from=None):
        """Reveal a field after the existing validation message is dismissed."""
        # 先切到该分区独立页面，再在页内滚动定位字段。
        self._show_settings_section(index)
        # Validation may reveal an error or retry button immediately before
        # this call. Resolve its layout before calculating scroll geometry.
        scroll = self._settings_scroll
        current = field.parentWidget()
        while current is not None:
            if current.layout() is not None:
                current.layout().activate()
            if current is scroll.widget():
                break
            current = current.parentWidget()
        content = scroll.widget()
        anchor = field if reveal_from is None else reveal_from
        scroll.verticalScrollBar().setValue(
            max(0, anchor.mapTo(content, anchor.rect().topLeft()).y() - 20))
        scroll.ensureWidgetVisible(field, 0, 0)
        self._settings_navigation.ensureWidgetVisible(self._settings_nav_buttons[index], 4, 4)
        field.setFocus(Qt.FocusReason.OtherFocusReason)

    def _arrange_section_navigation(self):
        if not hasattr(self, "_settings_navigation"):
            return
        narrow = self.width() < 700
        if narrow == self._settings_navigation_narrow:
            return
        self._settings_navigation_narrow = narrow
        self._settings_content_row.setDirection(QBoxLayout.Direction.TopToBottom if narrow
                                                else QBoxLayout.Direction.LeftToRight)
        self._settings_navigation_row.setDirection(QBoxLayout.Direction.LeftToRight if narrow
                                                   else QBoxLayout.Direction.TopToBottom)
        self._settings_navigation.setMinimumSize(0, 0)
        self._settings_navigation.setMaximumSize(16777215, 16777215)
        if narrow:
            self._settings_navigation.setFixedHeight(58)
            self._settings_navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self._settings_navigation.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._settings_section_panel_title.setVisible(False)
        else:
            self._settings_navigation.setFixedWidth(164)
            self._settings_navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._settings_navigation.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self._settings_section_panel_title.setVisible(True)
        # If a navigation button already owns focus, no new FocusIn event is
        # generated when the layout changes direction. Activate the layout and
        # expose that same button synchronously, without a delayed scroll.
        self._settings_navigation_row.activate()
        focused = self.focusWidget()
        target = focused if focused in self._settings_nav_buttons else None
        if target is None and narrow:
            target = next((button for button in self._settings_nav_buttons if button.isChecked()), None)
        if target is not None:
            self._settings_navigation.ensureWidgetVisible(target, 4, 4)

    def _settings_nav_scroll_changed(self, _value):
        # Any intervening scroll invalidates a queued reveal, even if the user
        # scrolls away and then returns to the same value before the callback.
        self._settings_nav_scroll_revision += 1

    def _cancel_nav_reveal(self):
        timer = getattr(self, "_settings_nav_reveal_timer", None)
        if timer is not None:
            timer.stop()
        self._settings_nav_reveal_target = None

    def _sync_saved_model_refresh(self):
        section = self._settings_sections[self._settings_stack.currentIndex()][0]
        if self.isVisible() and section in ("网络诊断", "更多功能"):
            self._refresh_saved_model_views()
            self._saved_model_refresh_timer.start()
        else:
            self._saved_model_refresh_timer.stop()

    def _refresh_saved_model_views(self):
        self.saved_model_diagnostics_card.refresh_checks()
        if self.llm_config_card.isVisible():
            try:
                _, saved = _read_verified_config_file(config)
            except ValueError:
                saved = None
            if saved is not None and not isinstance(saved.get("llm", {}), dict):
                saved = None
            self.llm_config_card.set_saved_status(saved)
            self.llm_fallback_config_card.set_saved_status(saved)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_saved_model_refresh()

    def hideEvent(self, event):
        self._saved_model_refresh_timer.stop()
        self._cancel_nav_reveal()
        if hasattr(self, "saved_model_diagnostics_card"):
            self.saved_model_diagnostics_card.return_to_quality_button.hide()
        super().hideEvent(event)

    def _reveal_nav_after_resize(self):
        target = self._settings_nav_reveal_target
        self._settings_nav_reveal_target = None
        if (target is None or not self._settings_navigation_narrow
                or not self._settings_navigation.isVisible()):
            return
        if (self._settings_nav_scroll_revision != self._settings_nav_reveal_revision
                or self._settings_navigation.horizontalScrollBar().value() != self._settings_nav_reveal_value):
            return
        focused = self.focusWidget()
        current = focused if focused in self._settings_nav_buttons else next(
            (button for button in self._settings_nav_buttons if button.isChecked()), None)
        if current is target:
            self._settings_navigation.ensureWidgetVisible(target, 4, 4)

    def eventFilter(self, watched, event):
        password_card = getattr(self, "password_change_card", None)
        fallback_card = getattr(self, "global_fallback_card", None)
        if (event.type() == QEvent.Type.FocusIn
                and watched in (getattr(password_card, "membership_button", None),
                                getattr(fallback_card, "save_button", None))):
            self._settings_scroll.ensureWidgetVisible(watched, 0, 8)
        nav = getattr(self, "_settings_navigation", None)
        timer = getattr(self, "_settings_nav_reveal_timer", None)
        if nav is not None and timer is not None and timer.isActive():
            # A wheel/drag/key at the boundary may not change the value, but
            # it is still an explicit user interaction and wins over a reveal.
            scroll_surface = watched in (nav, nav.viewport(), nav.widget(), nav.horizontalScrollBar())
            nav_button = watched in getattr(self, "_settings_nav_buttons", ())
            if ((scroll_surface and event.type() in (QEvent.Type.Wheel, QEvent.Type.MouseButtonPress,
                                                       QEvent.Type.KeyPress, QEvent.Type.TouchBegin))
                    or (nav_button and event.type() in (QEvent.Type.Wheel, QEvent.Type.MouseButtonPress,
                                                          QEvent.Type.KeyPress, QEvent.Type.TouchBegin))):
                self._cancel_nav_reveal()
        buttons = getattr(self, "_settings_nav_buttons", ())
        if (event.type() == QEvent.Type.KeyPress and watched in buttons
                and event.modifiers() == Qt.KeyboardModifier.NoModifier
                and event.key() in (Qt.Key.Key_Home, Qt.Key.Key_End)):
            target = buttons[0] if event.key() == Qt.Key.Key_Home else buttons[-1]
            target.setFocus(Qt.FocusReason.ShortcutFocusReason)
            target.click()
            return True
        if (hasattr(self, "_settings_navigation")
                and watched is self._settings_navigation.viewport()
                and event.type() == QEvent.Type.Hide):
            self._cancel_nav_reveal()
        if (hasattr(self, "_settings_navigation")
                and watched is self._settings_navigation.viewport()
                and event.type() == QEvent.Type.Resize
                and self._settings_navigation.isVisible()
                and getattr(self, "_settings_navigation_narrow", False)
                and event.oldSize().width() > event.size().width() > 0
                and hasattr(self, "_settings_nav_buttons")):
            focused = self.focusWidget()
            target = focused if focused in self._settings_nav_buttons else next(
                (button for button in self._settings_nav_buttons if button.isChecked()), None)
            if target is not None:
                left = target.mapTo(watched, QPoint()).x()
                right = left + target.width()
                if left >= 0 and right <= event.oldSize().width() and right > event.size().width():
                    # Scrollbar bounds update after the viewport resize event.
                    # Do not override a subsequent manual scroll or focus change.
                    self._settings_nav_reveal_target = target
                    self._settings_nav_reveal_value = self._settings_navigation.horizontalScrollBar().value()
                    self._settings_nav_reveal_revision = self._settings_nav_scroll_revision
                    self._settings_nav_reveal_timer.start(0)
        if (event.type() == QEvent.Type.FocusIn and hasattr(self, "_settings_nav_buttons")
                and watched in self._settings_nav_buttons):
            self._settings_navigation.ensureWidgetVisible(watched, 4, 4)
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_section_navigation()

    def loadConfig(self):
        self._settings_load_ok = False
        keyword_draft_revision = self.keyword_handoff_card._keyword_draft_revision
        try:
            file_digest, file_data = _read_verified_config_file(config)
            loaded_config = _collect_loaded_config(_SnapshotConfig(file_data))
            _validate_existing_cards(loaded_config)
            if _read_verified_config_file(config)[0] != file_digest:
                raise ValueError("配置文件在加载期间发生变化，请重新加载")
            self._validateAndSetConfig(loaded_config)
            # Only keys actually present in the source must round-trip exactly.
            # Unknown fields are retained by Config.update's deep merge.
            cards = (self.cross_shop_notice_card, self.auto_reply_mark_card,
                     self.reply_time_card, self.human_coop_card,
                     self.keyword_handoff_card, self.handoff_notify_card,
                     self.global_fallback_card)
            displayed = {}
            for card in cards:
                displayed.update(card.getConfig())
            for key, fields in _PARITY_SETTINGS_SCHEMA.items():
                original = loaded_config.get(key)
                if original is None:
                    continue
                result = displayed.get(key, {})
                for field in fields:
                    if field in original and (field not in result
                            or type(result[field]) is not type(original[field])
                            or result[field] != original[field]):
                        raise ValueError("设置不能无损显示：" + key + "." + field)
            self._settings_other_fingerprints = _other_widget_fingerprints(
                self.prompt_config_card, self.shipping_policy_card,
                self.business_hours_card, self.night_mode_card)
            self._settings_parity_fingerprints = _parity_widget_fingerprints(self)
            self._settings_llm_fingerprints = _llm_widget_fingerprints(
                self.llm_config_card, self.llm_fallback_config_card)
            self._settings_disk_digest = file_digest
            self._show_saved_settings(file_data)
            self._mark_saved_config_verified()
            # Cancel is committed only after the whole configuration was
            # verified; a new edit during loading must not be discarded.
            if self.keyword_handoff_card._keyword_draft_revision == keyword_draft_revision:
                self.keyword_handoff_card.add_edit.clear()
            self.logger.info("配置加载成功")
        except Exception as e:
            self._mark_saved_config_unverified()
            self.logger.error(f"加载配置失败: {e}")
            # 保留原配置，禁止以未确认的默认值覆盖。

    def _loadDefaultConfig(self):
        default_config = config_base.copy()
        self._validateAndSetConfig(default_config)
        self.logger.info("已加载默认配置")

    def _validateAndSetConfig(self, config_data):
        validated_config = {
            "llm": config_data.get("llm", {}),
            "prompt": config_data.get("prompt", {"instructions": []}),
            "business_hours": config_data.get("business_hours", {"start": "08:00", "end": "23:00"}),
            "night_mode": config_data.get("night_mode", {"start": "23:00", "end": "08:00"}),
            "shipping_policy": config_data.get("shipping_policy", {
                "origin": "广州", "dispatch_hours": 48,
                "presale_rule": "按商品页面标注的预售时间发货", "carrier": "申通快递",
            }),
        }

        business_hours = validated_config["business_hours"]
        if not isinstance(business_hours, dict):
            business_hours = {"start": "08:00", "end": "23:00"}
            validated_config["business_hours"] = business_hours

        night_mode = validated_config["night_mode"]
        if not isinstance(night_mode, dict):
            night_mode = {"start": "23:00", "end": "08:00"}
            validated_config["night_mode"] = night_mode

        self.llm_config_card.setConfig(validated_config["llm"])
        self.llm_fallback_config_card.setConfig(validated_config["llm"])
        self.prompt_config_card.setConfig(validated_config["prompt"])
        self.scene_prompt_config_card.loadPrompts()
        self.business_hours_card.setConfig({"business_hours": business_hours})
        self.night_mode_card.setConfig({"night_mode": night_mode})
        self.shipping_policy_card.setConfig({"shipping_policy": validated_config["shipping_policy"]})
        # OneDesk 1:1 新卡（配置键见各卡 getConfig/setConfig）。
        for card in (self.cross_shop_notice_card, self.auto_reply_mark_card,
                     self.reply_time_card, self.human_coop_card,
                     self.keyword_handoff_card, self.handoff_notify_card,
                     self.global_fallback_card):
            card.setConfig(config_data)

    def _show_saved_settings(self, data, *, clear_adoption=True):
        self.business_hours_card.set_saved_status(data, clear_adoption=clear_adoption and data is not None)
        self.business_hours_card.set_save_feedback("")
        for card in (self.shipping_policy_card, self.auto_reply_mark_card, self.global_fallback_card,
                     self.cross_shop_notice_card, self.handoff_notify_card,
                     self.human_coop_card, self.keyword_handoff_card,
                     self.llm_config_card, self.llm_fallback_config_card):
            card.set_saved_status(data)
            card.set_save_feedback("")
        self.handoff_notify_card.set_note_feedback("")
        if data is not None:
            self.saved_model_diagnostics_card.refresh_checks()
        else:
            self.llm_config_card.set_saved_generation_feedback("")
            self.llm_fallback_config_card.set_saved_generation_feedback("")

    def _mark_saved_config_unverified(self):
        self._settings_load_ok = False
        self._show_saved_settings(None)
        self.save_btn.setEnabled(False)
        can_retry = getattr(self, "_settings_disk_digest", None) is not None
        self._config_read_text.setText(
            "配置待核验，当前输入已保留。" if can_retry else "配置读取失败。点击「取消」可重新读取。")
        self._config_read_retry.setVisible(can_retry)
        self._config_read_notice.show()

    def _mark_saved_config_verified(self):
        self._settings_load_ok = True
        self._config_read_notice.hide()
        self.save_btn.setEnabled(True)

    def _retry_config_read(self):
        baseline = getattr(self, "_settings_disk_digest", None)
        if self._settings_load_ok or baseline is None:
            return
        try:
            digest, data = _read_verified_config_file(config)
        except ValueError:
            self._config_read_text.setText("配置仍无法核验，当前输入已保留。")
            return
        if digest != baseline:
            self._config_read_text.setText("配置已有更新。请先记录当前输入，再点「取消」读取新设置。")
            return
        self._show_saved_settings(data, clear_adoption=False)
        self._mark_saved_config_verified()

    def _save_business_hours(self):
        card = self.business_hours_card
        hours = card.getConfig()["business_hours"]
        values = {"business_hours": hours}
        baseline = getattr(self, "_settings_other_fingerprints", {})
        fingerprints = _config_field_fingerprints(values)
        edited = any(value != baseline.get(key) for key, value in fingerprints.items())
        adopt = card.adopt_missing_times.isEnabled() and card.adopt_missing_times.isChecked()
        if self._settings_load_ok and hours["start"] == hours["end"] and (edited or adopt):
            card.set_save_feedback("开始时间和结束时间不能相同。")
            self._focus_settings_field(self._section_index("通用设置"), card.start_time_picker)
            return
        adopt_missing = (("business_hours", "start"), ("business_hours", "end")) if adopt else ()
        if self._save_setting_card("营业时间", card, values, values=values,
                                   baseline=baseline, adopt_missing=adopt_missing):
            card.adopt_missing_times.setChecked(False)

    def _save_shipping_policy(self):
        card = self.shipping_policy_card
        values = card.getConfig()
        field = card.first_incomplete_field(values["shipping_policy"])
        if self._settings_load_ok and field is not None:
            card.set_save_feedback("请完整填写基础发货规则，现货发出时限为 1–720 小时。")
            self._focus_settings_field(self._section_index("通用设置"), field)
            return
        self._save_setting_card("发货规则", card, {"shipping_policy": card.draft_values()},
                                values=values, baseline=getattr(self, "_settings_other_fingerprints", {}))

    def _save_message_notice(self):
        card = self.cross_shop_notice_card
        self._save_setting_card("消息提醒", card, card.getConfig())

    def _save_handoff_voice(self):
        card = self.handoff_notify_card
        self._save_setting_card("复核提示音", card, {
            "handoff_notify": {"voice_enabled": card.voice_switch.isChecked()},
        })

    def _save_order_remark(self):
        card = self.handoff_notify_card
        self._save_setting_card("备注设置", card, {
            "handoff_notify": {"order_note_enabled": card.note_switch.isChecked()},
        }, set_feedback=card.set_note_feedback, feedback_widget=card.note_feedback)

    def _update_global_pacing_draft(self):
        card = self.human_coop_card
        card.set_draft_status({**self.reply_time_card.getConfig(), **card.getConfig()})

    def _save_global_pacing(self):
        card = self.human_coop_card
        values = {**self.reply_time_card.getConfig(), **card.getConfig()}
        self._save_setting_card("全局回复节奏", card, _global_pacing_draft(self), values=values)

    def _save_keyword_handoff(self):
        card = self.keyword_handoff_card
        if card.add_edit.text().strip():
            card.set_save_feedback("请先添加输入框中的关键词，或清空输入框后再保存。")
            self._focus_settings_field(self._section_index("AI设置"), card.add_edit)
            return
        values = card.getConfig()
        self._save_setting_card("转人工关键词", card, values, values=values)

    def _save_auto_reply_marker(self):
        card = self.auto_reply_mark_card
        self._save_setting_card("自动回复标识", card, {"auto_reply_marker": card.draft_values()})

    def _save_global_fallback(self):
        card = self.global_fallback_card
        self._save_setting_card("全局兜底", card, {"global_fallback": card.draft_values()})

    def _save_main_model(self):
        card = self.llm_config_card
        values = card.getConfig()
        for key, label, field in (("api_key", "主模型 API Key", card.api_key_edit),
                                  ("model_name", "主模型名称", card.model_name_edit)):
            if not values[key]:
                card.set_save_feedback(f"请填写{label}后保存。")
                self._focus_settings_field(self._section_index("更多功能"), field)
                return
        self._save_setting_card("主模型", card, {"llm": card.draft_values()},
                                values={"llm": values}, baseline=getattr(self, "_settings_llm_fingerprints", None))
        self.saved_model_diagnostics_card.refresh_checks()

    def _save_fallback_model(self):
        card = self.llm_fallback_config_card
        missing = card.missing_fallback_fields()
        if missing and card.fallback_changed():
            field = card.fallback_api_key_edit if "API Key" in missing else card.fallback_model_name_edit
            card.set_save_feedback("请补全兜底模型的 " + "、".join(missing) + "，或关闭兜底后保存。")
            self._focus_settings_field(self._section_index("更多功能"), field)
            return
        if self._save_setting_card("兜底模型", card, {"fallback": card.draft_values()},
                                   values=card.getConfig(), baseline=getattr(self, "_settings_llm_fingerprints", None)):
            card.mark_fallback_saved()
        self.saved_model_diagnostics_card.refresh_checks()

    def _save_setting_card(self, title, card, draft, *, values=None, baseline=None, adopt_missing=(),
                           set_feedback=None, feedback_widget=None):
        if set_feedback is None:
            set_feedback = card.set_save_feedback
            feedback_widget = card.save_feedback

        def show_failure(text):
            set_feedback(text)
            if feedback_widget is None or not feedback_widget.isVisible():
                return False
            timer = QTimer(feedback_widget)
            timer.setSingleShot(True)

            def reveal_feedback():
                if feedback_widget.isVisible():
                    self._settings_scroll.ensureWidgetVisible(feedback_widget, 0, 8)
                timer.deleteLater()

            timer.timeout.connect(reveal_feedback)
            timer.start(0)
            return False
        if not getattr(self, "_settings_load_ok", False):
            card.set_saved_status(None)
            return show_failure(f"请先另行记录当前输入，再点底部「取消」放弃未保存的修改并重读配置，然后保存{title}。")
        write_requested = False
        try:
            fingerprints = _config_field_fingerprints(draft)
            if baseline is None:
                baseline = self._settings_parity_fingerprints
            changed = {key: value for key, value in fingerprints.items()
                       if value != baseline.get(key)}
            with config._lock:
                original_digest, original = _read_verified_config_file(config)
                if original_digest != self._settings_disk_digest:
                    raise ValueError("配置文件已变更")
                for section, field in adopt_missing:
                    existing = original.get(section)
                    if not isinstance(existing, dict) or field not in existing:
                        changed[(section, field)] = fingerprints[(section, field)]
                if not changed:
                    card.set_saved_status(original)
                    set_feedback(f"{title}与已保存设置一致。")
                    return True
                if values is None:
                    values = card.getConfig()
                patch = {}
                for section, field in changed:
                    if section == "fallback":
                        destination = patch.setdefault("llm", {}).setdefault("fallback", {})
                    else:
                        destination = patch.setdefault(section, {})
                    destination[field] = values[section][field]
                write_requested = True
                try:
                    digest, saved = _write_verified_settings(config, original, patch)
                except Exception:
                    restored = _reload_unchanged_config(config, original_digest)
                    if restored is not None:
                        card.set_saved_status(restored)
                        return show_failure("写入失败，已读回原设置。可重试保存。")
                    raise
            self._settings_disk_digest = digest
            baseline.update(changed)
            card.set_saved_status(saved)
            set_feedback(f"{title}已保存并核对。")
            return True
        except Exception:
            self._mark_saved_config_unverified()
            return show_failure(
                "写入结果待核验。请先另行记录当前输入，再点底部「取消」放弃未保存的修改并重读配置，随后核对接待状态。" if write_requested else
                "配置读取失败或已在别处更新。请先另行记录当前输入，再点底部「取消」放弃未保存的修改并重读配置。")

    def onSaveConfig(self):
        if not getattr(self, "_settings_load_ok", False):
            self._mark_saved_config_unverified()
            QMessageBox.warning(self, "无法保存", "请检查原配置并另行记录当前输入，再点底部「取消」放弃未保存的修改并重读配置。")
            return
        keyword_draft = self.keyword_handoff_card.add_edit
        if keyword_draft.text().strip():
            self._focus_settings_field(self._section_index("AI设置"), keyword_draft)
            QMessageBox.warning(self, "关键词尚未添加", "请先添加输入框中的关键词，或清空输入框后再保存。")
            return
        write_requested = False
        try:
            current_digest, original_file_config = _read_verified_config_file(config)
            if current_digest != self._settings_disk_digest:
                self._settings_load_ok = False
                raise ValueError("配置文件已变更，请重新加载")
            scene_card = self.scene_prompt_config_card
            if not scene_card.validatePrompts():
                QMessageBox.warning(self, "场景 Prompt 需要处理",
                                    "为避免覆盖原文件，请检查读取失败或文件变更提示后再保存。")
                self._focus_settings_field(self._section_index("更多功能"), scene_card.retry_read_btn)
                return
            llm_config = self.llm_config_card.getConfig()
            llm_config.update(self.llm_fallback_config_card.getConfig())
            current_llm_fingerprints = _llm_widget_fingerprints(self.llm_config_card, self.llm_fallback_config_card)
            main_model_changed = any(
                marker[0] == "llm" and value != self._settings_llm_fingerprints.get(marker)
                for marker, value in current_llm_fingerprints.items()
            )
            missing_main_key = not llm_config.get("api_key")
            missing_main_model = not llm_config.get("model_name")
            prompt_config = self.prompt_config_card.getConfig()
            business_config = self.business_hours_card.getConfig()
            night_mode_config = self.night_mode_card.getConfig()
            shipping_config = self.shipping_policy_card.getConfig()

            if main_model_changed and missing_main_key:
                QMessageBox.warning(self, "配置错误", "请输入LLM API Key")
                self._focus_settings_field(self._section_index("更多功能"), self.llm_config_card.api_key_edit)
                return
            if main_model_changed and missing_main_model:
                QMessageBox.warning(self, "配置错误", "请输入LLM模型名称")
                self._focus_settings_field(self._section_index("更多功能"), self.llm_config_card.model_name_edit)
                return
            fallback_card = self.llm_fallback_config_card
            missing_fallback = fallback_card.missing_fallback_fields()
            if missing_fallback and fallback_card.fallback_changed():
                field = (fallback_card.fallback_api_key_edit if "API Key" in missing_fallback
                         else fallback_card.fallback_model_name_edit)
                # 多页面结构：切到「更多功能」独立页再定位字段。
                self._focus_settings_field(self._section_index("更多功能"), field)
                QMessageBox.warning(self, "兜底模型配置未完成",
                                    "请补全兜底 " + "、".join(missing_fallback) + "，或关闭兜底后保存。")
                return
            current_other_fingerprints = _other_widget_fingerprints(
                self.prompt_config_card, self.shipping_policy_card,
                self.business_hours_card, self.night_mode_card)
            shipping_legacy_unchanged = _legacy_section_unchanged(
                "shipping_policy", ("origin", "dispatch_hours", "presale_rule", "carrier"),
                original_file_config, self._settings_other_fingerprints, current_other_fingerprints)
            if not self.shipping_policy_card.isComplete() and not shipping_legacy_unchanged:
                QMessageBox.warning(self, "发货规则未完成", "请完整填写发货地、现货发出时限、预售规则和默认快递。")
                field = self.shipping_policy_card.first_incomplete_field(shipping_config["shipping_policy"])
                self._focus_settings_field(self._section_index("通用设置"), field)
                return

            start_time = self.business_hours_card.start_time_picker.getTime()
            end_time = self.business_hours_card.end_time_picker.getTime()
            adopt_times_requested = (self.business_hours_card.adopt_missing_times.isEnabled()
                                     and self.business_hours_card.adopt_missing_times.isChecked())
            business_legacy_unchanged = _legacy_section_unchanged(
                "business_hours", ("start", "end", "enforce"), original_file_config,
                self._settings_other_fingerprints, current_other_fingerprints)
            if start_time == end_time and (not business_legacy_unchanged or adopt_times_requested):
                QMessageBox.warning(self, "时间设置错误", "开始时间和结束时间不能相同！")
                self._focus_settings_field(self._section_index("通用设置"), self.business_hours_card.start_time_picker)
                return

            night_start_time = self.night_mode_card.start_time_picker.getTime()
            night_end_time = self.night_mode_card.end_time_picker.getTime()
            night_legacy_unchanged = _legacy_section_unchanged(
                "night_mode", ("start", "end"), original_file_config,
                self._settings_other_fingerprints, current_other_fingerprints)
            if night_start_time == night_end_time and not night_legacy_unchanged:
                QMessageBox.warning(self, "夜间模式时间错误", "夜间模式开始时间和结束时间不能相同！")
                self._focus_settings_field(self._section_index("更多功能"), self.night_mode_card.start_time_picker)
                return

            # 未编辑的 UI 字段恢复磁盘原值，避免归一化改写模型配置。
            _preserve_unchanged_llm(llm_config, original_file_config.get("llm"),
                                    self._settings_llm_fingerprints, current_llm_fingerprints)
            new_config = {
                "llm": llm_config,
                "prompt": prompt_config,
                "business_hours": business_config.get("businessHours", {"start": "08:00", "end": "23:00"}),
                "night_mode": night_mode_config.get("night_mode", {"start": "23:00", "end": "08:00"}),
                "shipping_policy": shipping_config["shipping_policy"],
            }
            for card in (self.cross_shop_notice_card, self.auto_reply_mark_card,
                         self.reply_time_card, self.human_coop_card,
                         self.keyword_handoff_card, self.handoff_notify_card,
                         self.global_fallback_card):
                new_config.update(card.getConfig())
            _preserve_unchanged_other(
                new_config, original_file_config, self._settings_other_fingerprints,
                _other_widget_fingerprints(self.prompt_config_card, self.shipping_policy_card,
                                           self.business_hours_card, self.night_mode_card))
            _omit_unchanged_missing(
                new_config, original_file_config, self._settings_llm_fingerprints, current_llm_fingerprints)
            adopted_times = ({("business_hours", "start"), ("business_hours", "end")}
                             if adopt_times_requested else ())
            _omit_unchanged_missing(
                new_config, original_file_config, self._settings_other_fingerprints,
                _other_widget_fingerprints(self.prompt_config_card, self.shipping_policy_card,
                                           self.business_hours_card, self.night_mode_card),
                forced_markers=adopted_times)
            _omit_unchanged_missing(
                new_config, original_file_config, self._settings_parity_fingerprints,
                _parity_widget_fingerprints(self))
            restored = None
            # 最终检查与写入共用 Config 的可重入锁，防止本进程并发配置更新。
            with config._lock:
                final_digest, original = _read_verified_config_file(config)
                if final_digest != self._settings_disk_digest:
                    raise ValueError("配置文件已变更，请重新加载")
                write_requested = True
                try:
                    self._settings_disk_digest, saved_file_data = _write_verified_settings(
                        config, original, new_config)
                except Exception:
                    restored = _reload_unchanged_config(config, final_digest)
                    if restored is None:
                        raise
            if restored is not None:
                self._show_saved_settings(restored, clear_adoption=False)
                QMessageBox.critical(
                    self, "配置未保存", "已恢复上次核验的设置，当前输入已保留。可以重试保存。")
                return
            self._show_saved_settings(saved_file_data)
            # 配置文件已写入并核对；场景保存另有失败路径，先刷新本次基线。
            self._settings_parity_fingerprints = _parity_widget_fingerprints(self)
            self._settings_other_fingerprints = _other_widget_fingerprints(
                self.prompt_config_card, self.shipping_policy_card,
                self.business_hours_card, self.night_mode_card)
            self._settings_llm_fingerprints = _llm_widget_fingerprints(
                self.llm_config_card, self.llm_fallback_config_card)
            fallback_card.mark_fallback_saved()
            try:
                scene_card.savePrompts()
            except ScenePromptSaveError as exc:
                QMessageBox.critical(
                    self, "场景 Prompt 保存未完成",
                    "设置已保存并核对。" + str(exc),
                )
                return
            self.logger.info("配置保存成功")

            saved_notice = "配置已保存"
            if missing_main_key or missing_main_model:
                saved_notice += "。主模型配置未完成"
            if missing_fallback:
                saved_notice += "。兜底模型配置未完成，当前不可用"
            InfoBar.success(
                title="保存成功",
                content=saved_notice,
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=2000,
                parent=self,
            )
        except Exception as e:
            self._mark_saved_config_unverified()
            self.logger.error(f"保存配置失败: {e}")
            if write_requested:
                QMessageBox.critical(
                    self, "保存结果未确认",
                    "部分配置可能已写入或已改变运行中的设置。请先另行记录当前输入，再点底部「取消」放弃未保存的修改并重读配置，随后核对接待状态。",
                )
            else:
                QMessageBox.critical(self, "保存失败", f"保存配置时发生错误：{str(e)}")

    def _cancel_settings_edits(self):
        try:
            _read_verified_config_file(config)
        except ValueError:
            self.onResetConfig()
            return
        self.loadConfig()

    def onResetConfig(self):
        reply = QMessageBox.question(
            self,
            "重新读取设置",
            "重新读取磁盘中的设置？当前未保存的修改将丢弃。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            try:
                _check_reset_file(config)
                config.reload()
                self.loadConfig()
                if not self._settings_load_ok:
                    return
                scene_failed = self.scene_prompt_config_card.hasReadErrors()
                self.logger.info("配置重置完成，场景读取失败: {}", scene_failed)

                notice = InfoBar.warning if scene_failed else InfoBar.success
                notice(
                    title="部分场景未重置" if scene_failed else "重置成功",
                    content=("部分场景读取失败，已保留当前输入；请检查后重试。"
                             if scene_failed else "配置已重置为配置文件中的设置"),
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=2000,
                    parent=self,
                )
            except Exception as e:
                self._mark_saved_config_unverified()
                self.logger.error(f"重置配置失败: {e}")
                QMessageBox.critical(self, "重置失败", f"重置配置失败：{str(e)}")
