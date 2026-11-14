import hashlib
import os

from PyQt6.QtCore import Qt, QEvent, QSize, QTime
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

from config import config, config_base
from utils.logger_loguru import get_logger
from utils.runtime_path import get_resource_path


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
    def _parse_timeout(value: str, default: int = 20) -> int:
        try:
            seconds = int(float(str(value or "").strip()))
        except Exception:
            return default
        return max(5, min(seconds, 120))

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

        title_label = StrongBodyLabel("场景Prompt配置")
        title_label.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title_label)

        self.presale_edit = self._create_prompt_editor("售前场景Prompt")
        self.insale_edit = self._create_prompt_editor("售中场景Prompt")
        self.aftersale_edit = self._create_prompt_editor("售后场景Prompt")

        layout.addWidget(QLabel("售前场景Prompt"))
        layout.addWidget(self.presale_edit)
        layout.addWidget(QLabel("售中场景Prompt"))
        layout.addWidget(self.insale_edit)
        layout.addWidget(QLabel("售后场景Prompt"))
        layout.addWidget(self.aftersale_edit)

        description_label = CaptionLabel(
            "保存后写入场景 Prompt 文件，供旧版客服链路使用；当前原生全店接待不读取这些文件。"
        )
        description_label.setWordWrap(True)
        description_label.setStyleSheet("color: #66758A; padding: 8px 0;")
        layout.addWidget(description_label)

        self.read_warning = CaptionLabel()
        self.read_warning.setWordWrap(True)
        self.read_warning.setStyleSheet("color: #b45309; padding: 4px 0;")
        layout.addWidget(self.read_warning)
        self.retry_read_btn = PushButton("重试读取失败的场景")
        self.retry_read_btn.clicked.connect(self.retryFailedPrompts)
        layout.addWidget(self.retry_read_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        self._refresh_read_warning()

    @staticmethod
    def _create_prompt_editor(placeholder: str) -> QTextEdit:
        editor = QTextEdit()
        editor.setPlaceholderText(placeholder)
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


class BusinessHoursCard(CardWidget):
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
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        self.start_time_picker = TimePicker()
        self.start_time_picker.setTime(QTime(8, 0))
        form_layout.addRow("开始时间:", self.start_time_picker)

        self.end_time_picker = TimePicker()
        self.end_time_picker.setTime(QTime(23, 0))
        form_layout.addRow("结束时间:", self.end_time_picker)

        layout.addLayout(form_layout)

        self.enforce_switch = CheckBox("非营业时间暂停自动回复")
        self.enforce_switch.setChecked(False)
        layout.addWidget(self.enforce_switch)

        self.scope_note = CaptionLabel(
            "开启后，营业时间外新买家消息不自动生成与发送，保留给人工接待；关闭时不限制时间。"
        )
        self.scope_note.setObjectName("business-hours-scope-note")
        self.scope_note.setWordWrap(True)
        self.scope_note.setToolTip(self.scope_note.text())
        self.scope_note.setAccessibleName(self.scope_note.text())
        self.scope_note.setStyleSheet("color: #66758A; padding: 8px 0;")
        layout.addWidget(self.scope_note)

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
        start_time = QTime.fromString(business_hours.get("start", "08:00"), "HH:mm")
        if start_time.isValid():
            self.start_time_picker.setTime(start_time)
        end_time = QTime.fromString(business_hours.get("end", "23:00"), "HH:mm")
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

        form_layout = QFormLayout()
        form_layout.setSpacing(12)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_layout.setFormAlignment(Qt.AlignmentFlag.AlignLeft)

        self.start_time_picker = TimePicker()
        self.start_time_picker.setTime(QTime(23, 0))
        form_layout.addRow("开始时间:", self.start_time_picker)

        self.end_time_picker = TimePicker()
        self.end_time_picker.setTime(QTime(8, 0))
        form_layout.addRow("结束时间:", self.end_time_picker)

        layout.addLayout(form_layout)

        description_label = CaptionLabel(
            "此时间供旧版客服链路使用；当前原生全店接待不读取此设置，不能据此确认是否回复或转人工。"
        )
        description_label.setWordWrap(True)
        description_label.setStyleSheet("color: #66758A; padding: 8px 0;")
        layout.addWidget(description_label)

    def getConfig(self) -> dict:
        return {
            "night_mode": {
                "start": self.start_time_picker.getTime().toString("HH:mm"),
                "end": self.end_time_picker.getTime().toString("HH:mm"),
            }
        }

    def setConfig(self, config_data: dict):
        night_mode = config_data.get("night_mode", {})
        start_time = QTime.fromString(night_mode.get("start", "23:00"), "HH:mm")
        if start_time.isValid():
            self.start_time_picker.setTime(start_time)
        end_time = QTime.fromString(night_mode.get("end", "08:00"), "HH:mm")
        if end_time.isValid():
            self.end_time_picker.setTime(end_time)


class ShippingPolicyCard(CardWidget):
    """所有店铺共用的基础发货事实，保存后注入客服提示词。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        title = StrongBodyLabel("基础发货规则（所有店铺共用）")
        title.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        layout.addWidget(title)
        form = QFormLayout()
        form.setSpacing(10)
        self.origin_edit = LineEdit(); form.addRow("默认发货地:", self.origin_edit)
        self.dispatch_hours_edit = LineEdit(); form.addRow("现货发出时限（小时）:", self.dispatch_hours_edit)
        self.presale_rule_edit = LineEdit(); form.addRow("预售发货规则:", self.presale_rule_edit)
        self.carrier_edit = LineEdit(); form.addRow("默认快递:", self.carrier_edit)
        layout.addLayout(form)
        description_label = CaptionLabel(
            "发货或物流相关咨询时，这里作为默认参考；商品页专门标注和实际订单物流优先。"
        )
        description_label.setWordWrap(True)
        layout.addWidget(description_label)

    def getConfig(self) -> dict:
        try:
            hours = int(self.dispatch_hours_edit.text().strip())
        except ValueError:
            hours = 0
        return {"shipping_policy": {
            "origin": self.origin_edit.text().strip(),
            "dispatch_hours": hours,
            "presale_rule": self.presale_rule_edit.text().strip(),
            "carrier": self.carrier_edit.text().strip(),
        }}

    def setConfig(self, data: dict):
        policy = data.get("shipping_policy", {}) if isinstance(data, dict) else {}
        self.origin_edit.setText(str(policy.get("origin", "广州")))
        self.dispatch_hours_edit.setText(str(policy.get("dispatch_hours", 48)))
        self.presale_rule_edit.setText(str(policy.get("presale_rule", "按商品页面标注的预售时间发货")))
        self.carrier_edit.setText(str(policy.get("carrier", "申通快递")))

    def isComplete(self) -> bool:
        value = self.getConfig()["shipping_policy"]
        return bool(value["origin"] and value["presale_rule"] and value["carrier"] and 1 <= value["dispatch_hours"] <= 720)


class SettingUI(QFrame):
    # OneDesk 菜单图标名（settingscontrol BAML MenuIcon_*，按分区顺序），
    # 类属性：createContentWidget（页头）早于 _create_section_navigation 使用。
    _SETTINGS_MENU_ICONS = (
        "user", "bell", "network", "settings", "ai",
        "fallback", "power", "order")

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
        self.scene_prompt_config_card = ScenePromptConfigCard()
        self.business_hours_card = BusinessHoursCard()
        self.night_mode_card = NightModeCard()
        self.shipping_policy_card = ShippingPolicyCard()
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
        self.network_diagnostics_card = NetworkDiagnosticsCard()
        self.cache_manage_card = CacheManageCard()
        self.auto_reply_mark_card = AutoReplyMarkCard()
        self.reply_time_card = ReplyTimeCard()
        self.human_coop_card = HumanCoopCard()
        self.keyword_handoff_card = KeywordHandoffCard()
        self.handoff_notify_card = HandoffNotifyCard()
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
            ("消息提醒", "跨店铺消息提醒", "开启后可同步接收其他店铺消息",
             (self.cross_shop_notice_card, self.night_mode_card)),
            ("网络诊断", "网络诊断", "检测各平台网络连通性",
             (self.network_diagnostics_card,)),
            ("通用设置", None, "",
             (self.cache_manage_card, self.business_hours_card,
              self.shipping_policy_card)),
            ("AI设置", "AI设置", "设置回复时间、人机协作、自动回复标识和关键词转人工。",
             (self.auto_reply_mark_card, self.reply_time_card,
              self.human_coop_card, self.keyword_handoff_card,
              self.handoff_notify_card, self.llm_config_card,
              self.prompt_config_card, self.scene_prompt_config_card)),
            ("全局兜底设置", "全局兜底回复设置",
             "配置全局自动兜底回复，当客服未及时回复时自动响应客户消息",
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
            layout.setSpacing(20)
            layout.setContentsMargins(20, 20, 20, 20)
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)

            # OneDesk 1:1：分区页头 = 标题(16px/600) + 描述(12px)，无图标；
            # header_title 为 None 的分区（用户信息设置/通用设置/AI算力购买）
            # 不渲染页头，内容卡片直接顶格。
            if header_title:
                heading = StrongBodyLabel(header_title)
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
            container.setStyleSheet(
                "QWidget#settingsPageContainer { background-color: transparent; border: none; }")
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
            ("消息提醒", self.cross_shop_notice_card),
            ("网络诊断", self.network_diagnostics_card),
            ("通用设置", self.cache_manage_card),
            ("AI设置", self.auto_reply_mark_card),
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
        self._settings_section_panel = panel
        return panel

    def set_shell_integrated_navigation(self, integrated):
        """Use the host's section rail while keeping standalone navigation."""
        self._settings_navigation_integrated = bool(integrated)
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
        if focused in self._settings_nav_buttons:
            self._settings_navigation.ensureWidgetVisible(focused, 4, 4)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.FocusIn and hasattr(self, "_settings_nav_buttons")
                and watched in self._settings_nav_buttons):
            self._settings_navigation.ensureWidgetVisible(watched, 4, 4)
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_section_navigation()

    def loadConfig(self):
        try:
            loaded_config = {
                "llm": {
                    "api_base": config.get("llm.api_base", "https://ark.cn-beijing.volces.com/api/v3"),
                    "api_key": config.get("llm.api_key", ""),
                    "model_name": config.get("llm.model_name", ""),
                    "request_timeout_seconds": config.get("llm.request_timeout_seconds", 20),
                    "fallback": {
                        "enabled": config.get("llm.fallback.enabled", False),
                        "api_base": config.get("llm.fallback.api_base", ""),
                        "api_key": config.get("llm.fallback.api_key", ""),
                        "model_name": config.get("llm.fallback.model_name", ""),
                        "timeout_seconds": config.get("llm.fallback.timeout_seconds", 20),
                    },
                },
                "prompt": {
                    "instructions": config.get("prompt.instructions", []),
                },
                "business_hours": {
                    "start": config.get("business_hours.start", "08:00"),
                    "end": config.get("business_hours.end", "23:00"),
                },
                "night_mode": {
                    "start": config.get("night_mode.start", "23:00"),
                    "end": config.get("night_mode.end", "08:00"),
                },
                "shipping_policy": config.get("shipping_policy", {
                    "origin": "广州", "dispatch_hours": 48,
                    "presale_rule": "按商品页面标注的预售时间发货", "carrier": "申通快递",
                }),
            }
            self._validateAndSetConfig(loaded_config)
            self.logger.info("配置加载成功")
        except Exception as e:
            self.logger.error(f"加载配置失败: {e}")
            QMessageBox.warning(self, "加载失败", f"加载配置失败：{str(e)}")
            self._loadDefaultConfig()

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

    def onSaveConfig(self):
        try:
            scene_card = self.scene_prompt_config_card
            if not scene_card.validatePrompts():
                QMessageBox.warning(self, "场景 Prompt 需要处理",
                                    "为避免覆盖原文件，请检查读取失败或文件变更提示后再保存。")
                self._focus_settings_field(4, scene_card.retry_read_btn)
                return
            llm_config = self.llm_config_card.getConfig()
            llm_config.update(self.llm_fallback_config_card.getConfig())
            prompt_config = self.prompt_config_card.getConfig()
            business_config = self.business_hours_card.getConfig()
            night_mode_config = self.night_mode_card.getConfig()
            shipping_config = self.shipping_policy_card.getConfig()

            if not llm_config.get("api_key"):
                QMessageBox.warning(self, "配置错误", "请输入LLM API Key")
                self._focus_settings_field(4, self.llm_config_card.api_key_edit)
                return
            if not llm_config.get("model_name"):
                QMessageBox.warning(self, "配置错误", "请输入LLM模型名称")
                self._focus_settings_field(4, self.llm_config_card.model_name_edit)
                return
            fallback_card = self.llm_fallback_config_card
            missing_fallback = fallback_card.missing_fallback_fields()
            if missing_fallback and fallback_card.fallback_changed():
                field = (fallback_card.fallback_api_key_edit if "API Key" in missing_fallback
                         else fallback_card.fallback_model_name_edit)
                # 多页面结构：切到「全局兜底设置」独立页再定位字段。
                self._focus_settings_field(5, field)
                QMessageBox.warning(self, "兜底模型配置未完成",
                                    "请补全兜底 " + "、".join(missing_fallback) + "，或关闭兜底后保存。")
                return
            if not self.shipping_policy_card.isComplete():
                QMessageBox.warning(self, "发货规则未完成", "请完整填写发货地、现货发出时限、预售规则和默认快递。")
                policy = shipping_config["shipping_policy"]
                field = (self.shipping_policy_card.origin_edit if not policy["origin"] else
                         self.shipping_policy_card.dispatch_hours_edit if not 1 <= policy["dispatch_hours"] <= 720 else
                         self.shipping_policy_card.presale_rule_edit if not policy["presale_rule"] else
                         self.shipping_policy_card.carrier_edit)
                self._focus_settings_field(3, field)
                return

            start_time = self.business_hours_card.start_time_picker.getTime()
            end_time = self.business_hours_card.end_time_picker.getTime()
            if start_time >= end_time:
                QMessageBox.warning(self, "时间设置错误", "开始时间必须早于结束时间！")
                self._focus_settings_field(3, self.business_hours_card.start_time_picker)
                return

            night_start_time = self.night_mode_card.start_time_picker.getTime()
            night_end_time = self.night_mode_card.end_time_picker.getTime()
            if night_start_time == night_end_time:
                QMessageBox.warning(self, "夜间模式时间错误", "夜间模式开始时间和结束时间不能相同！")
                self._focus_settings_field(1, self.night_mode_card.start_time_picker)
                return

            new_config = {
                "llm": llm_config,
                "prompt": prompt_config,
                "business_hours": business_config.get("businessHours", {"start": "08:00", "end": "23:00"}),
                "night_mode": night_mode_config.get("night_mode", {"start": "23:00", "end": "08:00"}),
                "shipping_policy": shipping_config["shipping_policy"],
                "db_path": config.get("db_path", ""),
            }
            for card in (self.cross_shop_notice_card, self.auto_reply_mark_card,
                         self.reply_time_card, self.human_coop_card,
                         self.keyword_handoff_card, self.handoff_notify_card,
                         self.global_fallback_card):
                new_config.update(card.getConfig())
            config.update(new_config, save=True)
            try:
                scene_card.savePrompts()
            except ScenePromptSaveError as exc:
                QMessageBox.critical(
                    self, "场景 Prompt 保存未完成",
                    "配置保存请求已执行；" + str(exc),
                )
                return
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
            self.logger.error(f"保存配置失败: {e}")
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
                config.reload()
                self.loadConfig()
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
                self.logger.error(f"重置配置失败: {e}")
                QMessageBox.critical(self, "重置失败", f"重置配置失败：{str(e)}")
