import hashlib
import json
import math
import os
from datetime import datetime

from PyQt6.QtCore import Qt, QEvent, QPoint, QSize, QTime, QTimer
from PyQt6.QtGui import QFont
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
from ui.theme import preferred_font
from qfluentwidgets import (
    CardWidget,
    CaptionLabel,
    CheckBox,
    ComboBox,
    FluentIcon as FIF,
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


# 2026-11-22 三模块精简：设置页仅保留「兜底回复」这一项可写配置
# （模块一）。其余旧配置键（跨店提醒/自动回复标识/回复时长/人机协作/
# 关键词转人工/转人工通知）不再由 UI 维护，磁盘上遗留的旧键由
# Config.update 的深合并原样保留，不做删除，避免破坏旧配置。
_PARITY_SETTINGS_SCHEMA = {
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


def _validate_parity_display(data):
    """Validate using detached cards, leaving the displayed settings untouched."""
    from ui.onedesk_settings_cards import GlobalFallbackCard

    values = _read_parity_settings(data)
    classes = {
        'global_fallback': GlobalFallbackCard,
    }
    for key, original in values.items():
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
            "api_base": config_obj.get("llm.api_base", "https://ark.cn-beijing.volces.com/api/v3"),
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
    # Match _validateAndSetConfig without touching the real controls.
    cards = (
        (LLMConfigCard, config_data["llm"]),
        (LLMFallbackConfigCard, config_data["llm"]),
        (PromptConfigCard, config_data["prompt"]),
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
    def digest(value):
        return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True).encode("utf-8")).digest()
    values = {
        ("llm", "api_base"): card.api_base_edit.text(),
        ("llm", "api_key"): card.api_key_edit.text(),
        ("llm", "model_name"): card.model_name_edit.text(),
        ("llm", "request_timeout_seconds"): fallback.timeout_edit.text(),
        ("fallback", "enabled"): fallback.fallback_enabled_combo.currentIndex(),
        ("fallback", "api_base"): fallback.fallback_api_base_edit.text(),
        ("fallback", "api_key"): fallback.fallback_api_key_edit.text(),
        ("fallback", "model_name"): fallback.fallback_model_name_edit.text(),
        ("fallback", "timeout_seconds"): fallback.fallback_timeout_edit.text(),
    }
    return {key: digest(value) for key, value in values.items()}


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


def _other_widget_fingerprints(prompt):
    def digest(value):
        return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True).encode("utf-8")).digest()
    values = {
        ("prompt", "instructions"): prompt.instructions_edit.toPlainText(),
    }
    return {key: digest(value) for key, value in values.items()}


def _preserve_unchanged_other(values, original, baseline, current):
    for section in ("prompt",):
        source, dest = original.get(section), values.get(section)
        if not isinstance(source, dict) or not isinstance(dest, dict):
            continue
        for key in dest:
            marker = (section, key)
            if key in source and marker in baseline and baseline[marker] == current.get(marker):
                dest[key] = source[key]


def _parity_widget_fingerprints(ui):
    def digest(value):
        return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True).encode("utf-8")).digest()
    values = {
        ("global_fallback", "enabled"): ui.global_fallback_card.enable_switch.isChecked(),
        ("global_fallback", "start"): ui.global_fallback_card.start_edit.text(),
        ("global_fallback", "end"): ui.global_fallback_card.end_edit.text(),
        ("global_fallback", "delay"): ui.global_fallback_card.delay_edit.text(),
        ("global_fallback", "ai_fallback"): ui.global_fallback_card.ai_switch.isChecked(),
        ("global_fallback", "content"): ui.global_fallback_card.content_edit.toPlainText(),
    }
    return {key: digest(value) for key, value in values.items()}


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


class LLMConfigCard(CardWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("LLM模型配置")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        self.api_base_edit = LineEdit()
        self.api_base_edit.setPlaceholderText("https://ark.cn-beijing.volces.com/api/v3")
        form_layout.addRow("API Base URL:", self.api_base_edit)

        self.api_key_edit = PasswordLineEdit()
        self.api_key_edit.setPlaceholderText("输入您的 API Key")
        form_layout.addRow("API Key:", self.api_key_edit)

        self.model_name_edit = LineEdit()
        self.model_name_edit.setPlaceholderText("输入模型名称")
        form_layout.addRow("模型名称:", self.model_name_edit)

        layout.addLayout(form_layout)

        description_label = CaptionLabel(
            "配置LLM模型的连接参数。支持OpenAI兼容的API接口。"
        )
        description_label.setWordWrap(True)
        description_label.setStyleSheet("color: #66758A; padding: 8px 0;")
        layout.addWidget(description_label)

    def getConfig(self) -> dict:
        return {
            "api_base": self.api_base_edit.text().strip(),
            "api_key": self.api_key_edit.text().strip(),
            "model_name": self.model_name_edit.text().strip(),
        }

    def setConfig(self, config_data: dict):
        self.api_base_edit.setText(config_data.get("api_base", ""))
        self.api_key_edit.setText(config_data.get("api_key", ""))
        self.model_name_edit.setText(config_data.get("model_name", ""))


class LLMFallbackConfigCard(CardWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setupUI()

    def setupUI(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)

        title_label = StrongBodyLabel("LLM超时和兜底模型")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        self.timeout_edit = LineEdit()
        self.timeout_edit.setPlaceholderText("20")
        form_layout.addRow("主模型超时(秒):", self.timeout_edit)

        self.fallback_enabled_combo = ComboBox()
        self.fallback_enabled_combo.addItems(["关闭", "开启"])
        form_layout.addRow("启用兜底模型:", self.fallback_enabled_combo)

        self.fallback_api_base_edit = LineEdit()
        self.fallback_api_base_edit.setPlaceholderText("OpenAI兼容接口地址")
        form_layout.addRow("兜底API地址:", self.fallback_api_base_edit)

        self.fallback_api_key_edit = PasswordLineEdit()
        self.fallback_api_key_edit.setPlaceholderText("兜底模型API Key")
        form_layout.addRow("兜底API Key:", self.fallback_api_key_edit)

        self.fallback_model_name_edit = LineEdit()
        self.fallback_model_name_edit.setPlaceholderText("兜底模型名称")
        form_layout.addRow("兜底模型名称:", self.fallback_model_name_edit)

        self.fallback_timeout_edit = LineEdit()
        self.fallback_timeout_edit.setPlaceholderText("20")
        form_layout.addRow("兜底超时(秒):", self.fallback_timeout_edit)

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

    def getConfig(self) -> dict:
        return {
            "request_timeout_seconds": self._parse_timeout(self.timeout_edit.text(), 20),
            "fallback": {
                "enabled": self.fallback_enabled_combo.currentIndex() == 1,
                "api_base": self.fallback_api_base_edit.text().strip(),
                "api_key": self.fallback_api_key_edit.text().strip(),
                "model_name": self.fallback_model_name_edit.text().strip(),
                "timeout_seconds": self._parse_timeout(self.fallback_timeout_edit.text(), 20),
            },
        }

    def setConfig(self, config_data: dict):
        self.timeout_edit.setText(str(config_data.get("request_timeout_seconds", 20)))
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

        title_label = StrongBodyLabel("Prompt配置")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        self.instructions_edit = QTextEdit()
        self.instructions_edit.setPlaceholderText("每行一条提示词规则")
        self.instructions_edit.setMinimumHeight(280)
        self.instructions_edit.setAcceptRichText(False)
        self.instructions_edit.setStyleSheet(
            "QTextEdit { color: #142235; background-color: #ffffff; }"
        )
        layout.addWidget(self.instructions_edit)

        description_label = CaptionLabel(
            "这里填写会追加到系统提示词里的业务规则。每行一条，保存后立即生效。"
        )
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








class SettingUI(QFrame):
    # OneDesk 菜单图标名（settingscontrol BAML MenuIcon_*，按分区顺序），
    # 类属性：createContentWidget（页头）早于 _create_section_navigation 使用。
    _SETTINGS_MENU_ICONS = (
        "user", "network", "ai", "fallback", "power", "order")

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.logger = get_logger("SettingUI")
        self.setupUI()
        self.loadConfig()
        self.setObjectName("设置")

    def setupUI(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        header_widget = self.createHeaderWidget()  # 整页头已移除（空壳）
        footer_bar = self.createFooterBar()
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
        right_column.addWidget(footer_bar)
        content_row.addLayout(right_column, 1)

        self.save_btn.clicked.connect(self.onSaveConfig)
        # 取消 = 放弃未保存修改（直接重读配置文件），无需确认框。
        self.reset_btn.clicked.connect(self.loadConfig)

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
        """右下角固定按钮条（OneDesk 1:1，settingscontrol BAML）：
        「取消」「保存并生效」右对齐，MinHeight 36 / Padding 24,10 /
        14px / 自适应宽 / 无图标。

        取消 = 放弃未保存修改，重新从配置文件加载（直接 loadConfig，
        无确认框——非破坏性操作）；保存并生效 = onSaveConfig（含
        校验聚焦与场景 Prompt 写入）。
        """
        bar = QWidget()
        bar.setObjectName("settingsFooterBar")
        bar.setStyleSheet("QWidget#settingsFooterBar { background:transparent; border:none; }")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addStretch(1)

        font = preferred_font(10)
        font.setPixelSize(14)
        self.reset_btn = PushButton("取消")
        self.reset_btn.setFont(font)
        self.reset_btn.setMinimumHeight(36)
        self.save_btn = PrimaryPushButton("保存并生效")
        self.save_btn.setFont(font)
        self.save_btn.setMinimumHeight(36)
        layout.addWidget(self.reset_btn)
        layout.addWidget(self.save_btn)
        return bar

    def createContentWidget(self):
        """每个分区一个独立页面（QStackedWidget 切换），不再是单滚动页。

        多页面结构（2026-11-14 用户要求）：左侧分区导航从「锚点滚动」
        升级为「整页切换」，每个子分页拥有完整的页头、内容卡片与独立
        滚动区；页面间跳转 = 导航点击 / show_settings_section(index) /
        校验聚焦 (_focus_settings_field) / main_ui open_tool。
        """
        self.llm_config_card = LLMConfigCard()
        self.llm_fallback_config_card = LLMFallbackConfigCard()
        self.prompt_config_card = PromptConfigCard()
        from ui.membership_panel import MembershipAccountCard
        self.membership_card = MembershipAccountCard()

        # 三模块精简后的设置页只保留三类配置：
        # ①模型与人设（模块一基础能力的必需配置）②兜底回复（模块一）
        # ③账号/算力/订单（运营必需）。其余旧配置卡全部删除。
        from ui.onedesk_settings_cards import (
            GlobalFallbackCard, MyOrdersCard, NetworkDiagnosticsCard,
            QuotaPurchaseCard)
        self.network_diagnostics_card = NetworkDiagnosticsCard()
        self.global_fallback_card = GlobalFallbackCard()
        self.quota_purchase_card = QuotaPurchaseCard()
        self.my_orders_card = MyOrdersCard()

        # OneDesk 1:1（用户信息设置页）：用户信息卡 + 设置密码卡；会员
        # 账户卡（本项目会员体系）保留页尾。
        from ui.setting_profile_cards import PasswordChangeCard, UserProfileCard
        self.user_profile_card = UserProfileCard()
        self.password_change_card = PasswordChangeCard()

        # _section_pages = (导航名, 页头标题或None, 页头描述或"", 卡片元组)
        self._section_pages = (
            ("用户信息设置", None, "",
             (self.user_profile_card, self.password_change_card,
              self.membership_card)),
            ("网络诊断", "网络诊断", "查看服务端响应及店铺状态快照",
             (self.network_diagnostics_card,)),
            ("AI设置", "AI设置", "配置大模型与回复人设，AI 据此接管会话。",
             (self.llm_config_card, self.prompt_config_card)),
            ("全局兜底设置", "全局兜底回复设置",
             "保存全局兜底回复配置：超时未答或生成失败时按此内容兜底。",
             (self.global_fallback_card, self.llm_fallback_config_card)),
            ("AI算力购买", None, "",
             (self.quota_purchase_card,)),
            ("我的订单", "我的订单",
             "查看套餐购买和算力购买记录。未支付订单可再次打开支付二维码，支付后请联系客服确认。",
             (self.my_orders_card,)),
        )

        stack = QStackedWidget()
        stack.setObjectName("settingsSectionStack")
        self._page_scrolls = []
        for page_index, (name, header_title, description, cards) in enumerate(self._section_pages):
            is_ai_page = name == "AI设置"
            is_fallback_page = name == "全局兜底设置"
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
            layout.setSpacing(10 if is_ai_page else 20)
            layout.setContentsMargins(20, 20, 20, 20)
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)

            # OneDesk 1:1：分区页头 = 标题(16px/600) + 描述(12px)，无图标；
            # header_title 为 None 的分区（用户信息设置/AI算力购买）不渲染
            # 页头，内容卡片直接顶格。
            if header_title:
                heading = StrongBodyLabel(header_title)
                if is_ai_page:
                    heading.setObjectName("aiSettingsHeading")
                heading.setStyleSheet(
                    "font-size:16px;font-weight:600;color:#142235;border:none;background:transparent;")
                layout.addWidget(heading)
                note = QLabel(description)
                note.setStyleSheet(
                    "font-size:12px;color:#66758A;border:none;background:transparent;")
                note.setWordWrap(True)
                layout.addWidget(note)

            for card in cards:
                layout.addWidget(card)
            layout.addStretch()
            # objectName 限定：QWidget 类型选择器会匹配全部后代（曾把
            # CardWidget 自绘背景透明化），只清容器自身。
            white_page = is_ai_page or is_fallback_page
            container.setStyleSheet(
                "QWidget#settingsPageContainer { background-color: "
                + ("#FFFFFF" if white_page else "transparent") + "; border: none; }")
            if white_page:
                viewport_name = ("aiSettingsViewport" if is_ai_page
                                 else "fallbackSettingsViewport")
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
        nav.setWidgetResizable(True)
        nav.setFrameShape(QFrame.Shape.NoFrame)
        nav.setStyleSheet("QScrollArea#settingsSectionNavigation { background:#FFFFFF; border:0; }")
        content = QWidget(nav)
        content.setStyleSheet("background:transparent;")
        row = QBoxLayout(QBoxLayout.Direction.TopToBottom, content)
        row.setContentsMargins(8, 8, 8, 8)
        row.setSpacing(3)
        self._settings_navigation_row = row
        # 菜单名与顺序 = OneDesk AI 通用设置 1:1（用户要求）；每项锚定
        # 该组第一张卡，同组其余卡在滚动页上紧随其后。
        self._settings_sections = (
            ("用户信息设置", self.user_profile_card),
            ("网络诊断", self.network_diagnostics_card),
            ("AI设置", self.llm_config_card),
            ("全局兜底设置", self.global_fallback_card),
            ("AI算力购买", self.quota_purchase_card),
            ("我的订单", self.my_orders_card),
        )
        # 双源防御：_section_pages（页面）与 _settings_sections（导航）
        # 必须同名同序，失序会切错页/越界。
        assert [name for name, _card in self._settings_sections] == [
            name for name, _ht, _desc, _cards in self._section_pages], \
            "settings section lists out of sync"
        self._settings_nav_group = QButtonGroup(self)
        self._settings_nav_group.setExclusive(True)
        self._settings_nav_buttons = []
        # OneDesk 1:1（settingscontrol BAML）：每分区一项带 MenuIcon 图标
        # （选中态换 -active 变体），图标资源已从原程序复制到 icon/onedesk/。
        self._settings_menu_icons = self._SETTINGS_MENU_ICONS
        for index, (name, card) in enumerate(self._settings_sections):
            button = QPushButton(name, content)
            button.setObjectName("settingsSectionButton")
            button.setAccessibleName("定位到" + name)
            button.setCheckable(True)
            button.setMinimumHeight(40)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            font = preferred_font(10)
            font.setPixelSize(14)
            button.setFont(font)
            button.setIcon(self._menu_icon(self._settings_menu_icons[index]))
            button.setIconSize(QSize(16, 16))
            button.setProperty("menuIcon", self._settings_menu_icons[index])
            button.setStyleSheet("""
                QPushButton#settingsSectionButton { text-align:left; padding:0 14px; color:#66758A;
                    background:transparent; border:1px solid transparent; border-radius:8px; }
                QPushButton#settingsSectionButton:hover { background:#EDF3FF; color:#2864E8; }
                QPushButton#settingsSectionButton:checked { color:#205BFF; background:#E7F0FF; font-weight:600; }
                QPushButton#settingsSectionButton:focus { border:1px solid #205BFF; }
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
        """OneDesk 菜单图标（icon/onedesk/menu_<name>[-active].png）。"""
        from pathlib import Path
        from PyQt6.QtGui import QIcon
        path = (Path(__file__).resolve().parents[1] / "icon" / "onedesk"
                / f"menu_{name}{'-active' if active else ''}.png")
        return QIcon(str(path)) if path.is_file() else QIcon()

    def _refresh_menu_icons(self, current):
        """选中分区换 -active 图标（OneDesk RadioCheckConverter 语义）。"""
        for i, button in enumerate(self._settings_nav_buttons):
            name = button.property("menuIcon")
            if name:
                button.setIcon(self._menu_icon(name, active=(i == current)))

    def _show_settings_section(self, index):
        """切换到分区独立页面（多页面结构：整页切换，非锚点滚动）。"""
        if not 0 <= index < len(self._settings_sections):
            return
        self._settings_stack.setCurrentIndex(index)
        self._settings_nav_buttons[index].setChecked(True)
        self._refresh_menu_icons(index)
        self._settings_navigation.ensureWidgetVisible(self._settings_nav_buttons[index], 4, 4)

    def show_settings_section(self, index):
        """公开跳转入口（main_ui open_tool / 外部工具路由）。"""
        self._show_settings_section(index)

    def focus_orders_section(self):
        """外部入口（AI配置·算力消耗明细）：跳转到"我的订单"页。"""
        names = [name for name, _card in self._settings_sections]
        if "我的订单" in names:
            self._show_settings_section(names.index("我的订单"))

    def _focus_settings_field(self, index, field):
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
        scroll.verticalScrollBar().setValue(
            max(0, field.mapTo(content, field.rect().topLeft()).y() - 20))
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

    def hideEvent(self, event):
        self._cancel_nav_reveal()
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
        try:
            file_digest, _file_data = _read_verified_config_file(config)
            loaded_config = _collect_loaded_config(config)
            _validate_existing_cards(loaded_config)
            self._validateAndSetConfig(loaded_config)
            # Only keys actually present in the source must round-trip exactly.
            # Unknown fields are retained by Config.update's deep merge.
            displayed = dict(self.global_fallback_card.getConfig())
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
                self.prompt_config_card)
            self._settings_parity_fingerprints = _parity_widget_fingerprints(self)
            self._settings_llm_fingerprints = _llm_widget_fingerprints(
                self.llm_config_card, self.llm_fallback_config_card)
            if _read_verified_config_file(config)[0] != file_digest:
                raise ValueError("配置文件在加载期间发生变化，请重新加载")
            self._settings_disk_digest = file_digest
            self._settings_load_ok = True
            self.logger.info("配置加载成功")
        except Exception as e:
            self._settings_load_ok = False
            self.logger.error(f"加载配置失败: {e}")
            QMessageBox.warning(self, "加载失败", f"加载配置失败：{str(e)}")
            # 保留原配置，禁止以未确认的默认值覆盖。

    def _loadDefaultConfig(self):
        default_config = config_base.copy()
        self._validateAndSetConfig(default_config)
        self.logger.info("已加载默认配置")

    def _validateAndSetConfig(self, config_data):
        validated_config = {
            "llm": config_data.get("llm", {}),
            "prompt": config_data.get("prompt", {"instructions": []}),
        }
        self.llm_config_card.setConfig(validated_config["llm"])
        self.llm_fallback_config_card.setConfig(validated_config["llm"])
        self.prompt_config_card.setConfig(validated_config["prompt"])
        # 兜底回复卡（模块一）：enabled/时段/延时/AI 兜底/兜底文案。
        self.global_fallback_card.setConfig(config_data)

    def onSaveConfig(self):
        if not getattr(self, "_settings_load_ok", False):
            QMessageBox.warning(self, "无法保存", "配置未能安全加载，请检查原配置后重新加载。")
            return
        write_requested = False
        try:
            current_digest, original_file_config = _read_verified_config_file(config)
            if current_digest != self._settings_disk_digest:
                self._settings_load_ok = False
                raise ValueError("配置文件已变更，请重新加载")
            llm_config = self.llm_config_card.getConfig()
            llm_config.update(self.llm_fallback_config_card.getConfig())
            prompt_config = self.prompt_config_card.getConfig()

            if not llm_config.get("api_key"):
                QMessageBox.warning(self, "配置错误", "请输入LLM API Key")
                self._focus_settings_field(2, self.llm_config_card.api_key_edit)
                return
            if not llm_config.get("model_name"):
                QMessageBox.warning(self, "配置错误", "请输入LLM模型名称")
                self._focus_settings_field(2, self.llm_config_card.model_name_edit)
                return
            fallback_card = self.llm_fallback_config_card
            missing_fallback = fallback_card.missing_fallback_fields()
            if missing_fallback and fallback_card.fallback_changed():
                field = (fallback_card.fallback_api_key_edit if "API Key" in missing_fallback
                         else fallback_card.fallback_model_name_edit)
                # 多页面结构：切到「全局兜底设置」独立页再定位字段。
                self._focus_settings_field(3, field)
                QMessageBox.warning(self, "兜底模型配置未完成",
                                    "请补全兜底 " + "、".join(missing_fallback) + "，或关闭兜底后保存。")
                return
            current_other_fingerprints = _other_widget_fingerprints(self.prompt_config_card)

            # 未编辑的 UI 字段恢复磁盘原值，避免归一化改写模型配置。
            _preserve_unchanged_llm(llm_config, original_file_config.get("llm"),
                                    self._settings_llm_fingerprints,
                                    _llm_widget_fingerprints(self.llm_config_card, self.llm_fallback_config_card))
            new_config = {
                "llm": llm_config,
                "prompt": prompt_config,
            }
            new_config.update(self.global_fallback_card.getConfig())
            _preserve_unchanged_other(
                new_config, original_file_config, self._settings_other_fingerprints,
                _other_widget_fingerprints(self.prompt_config_card))
            _omit_unchanged_missing(
                new_config, original_file_config, self._settings_llm_fingerprints,
                _llm_widget_fingerprints(self.llm_config_card, self.llm_fallback_config_card))
            _omit_unchanged_missing(
                new_config, original_file_config, self._settings_other_fingerprints,
                _other_widget_fingerprints(self.prompt_config_card))
            _omit_unchanged_missing(
                new_config, original_file_config, self._settings_parity_fingerprints,
                _parity_widget_fingerprints(self))
            # 最终检查与写入共用 Config 的可重入锁，防止本进程并发配置更新。
            with config._lock:
                final_digest, _ = _read_verified_config_file(config)
                if final_digest != self._settings_disk_digest:
                    raise ValueError("配置文件已变更，请重新加载")
                write_requested = True
                config.update(new_config, save=True)
                self._settings_disk_digest, _saved_file_data = _read_verified_config_file(config)
            # 配置文件已写入并核对，刷新本次编辑基线。
            self._settings_parity_fingerprints = _parity_widget_fingerprints(self)
            self._settings_other_fingerprints = _other_widget_fingerprints(
                self.prompt_config_card)
            self._settings_llm_fingerprints = _llm_widget_fingerprints(
                self.llm_config_card, self.llm_fallback_config_card)
            fallback_card.mark_fallback_saved()
            self.logger.info("配置保存成功")

            InfoBar.success(
                title="保存成功",
                content=("配置已保存；兜底模型配置未完成，当前不可用。"
                         if missing_fallback else "配置已保存"),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=2000,
                parent=self,
            )
        except Exception as e:
            self._settings_load_ok = False
            self.logger.error(f"保存配置失败: {e}")
            if write_requested:
                QMessageBox.critical(
                    self, "保存结果未确认",
                    "部分配置可能已写入或已改变运行中的设置。请先保留当前输入，再重新加载并核对配置及接待状态。",
                )
            else:
                QMessageBox.critical(self, "保存失败", f"保存配置时发生错误：{str(e)}")

    def onResetConfig(self):
        reply = QMessageBox.question(
            self,
            "确认重置",
            "确定要重置所有配置吗？\n这将重新加载配置文件中的原始设置。",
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
                self.logger.info("配置重置完成")
                InfoBar.success(
                    title="重置成功",
                    content="配置已重置为配置文件中的设置",
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=2000,
                    parent=self,
                )
            except Exception as e:
                self._settings_load_ok = False
                self.logger.error(f"重置配置失败: {e}")
                QMessageBox.critical(self, "重置失败", f"重置配置失败：{str(e)}")
