"""Real local reply-rule editing for verified native-reception shops."""
import copy
import json
import os
import shutil
import tempfile
import threading
import uuid
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import Qt, QEvent, QSize, QSignalBlocker, pyqtSignal
from PyQt6.QtGui import QFont, QFontMetrics
from PyQt6.QtWidgets import (QApplication, QFrame, QWidget, QBoxLayout, QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout, QLabel,
    QLineEdit, QPlainTextEdit, QCheckBox, QComboBox, QSpinBox, QPushButton, QListWidget,
    QListWidgetItem, QSplitter, QScrollArea, QMessageBox, QFileDialog, QToolButton, QStackedWidget, QDialog, QSizePolicy)
from qfluentwidgets import SubtitleLabel

from core.reception_reply_strategies import (
    EXCHANGE_FORMAT, ReceptionReplyStrategyError, ReceptionReplyStrategyStore,
    _read_exchange, official_id_present, parse_tabular_rules, read_tabular_rows,
    validate_rule, write_template_xlsx,
)
from ui.reception_strategy_excel_export import export_strategy_workbook
from ui.reception_strategy_overview import ReceptionStrategyOverview
from ui.strategy_keyword_editor import StrategyKeywordEditor, split_strategy_terms


_PLATFORM_NAMES = {"all": "全部平台", "pinduoduo": "拼多多", "douyin": "抖音"}
_MATCH_MODE_NAMES = {"contains": "包含", "whole": "整句", "regex": "正则"}
_TURN_SCOPE_NAMES = {"any": "不限轮次", "first": "仅买家首问", "followup": "仅追问（需已看到前一条买家消息）"}
_JSON_EXPORT_FILTER = "JSON 备份 (*.json)"
_EXCEL_EXPORT_FILTER = "Excel 策略清单 (*.xlsx)"
_EXPORT_UNVERIFIED = "导出结果未确认，目标文件可能已写入或替换；请先检查所选文件，避免直接重试。"


class _StrategyToolsScroll(QScrollArea):
    """Prefer enough width for the actions without limiting window shrinking."""

    def _preferred_height(self):
        # 高度跟随内容 hint 并永久预留水平滚动条（~17px）：布局先于滚动
        # 条出现计算 hint，若按"当前是否有溢出"动态判断，大字体（32px，
        # 按钮 hint 43 > QSS min-height 30）会先得到 50、随后滚动条把
        # viewport 压到 33 裁掉文字。正常字体内容 hint 30，50 预算不变。
        content = self.widget()
        height = content.sizeHint().height() if content is not None else 36
        return max(50, height + self.horizontalScrollBar().sizeHint().height() + 2)

    def sizeHint(self):
        content = self.widget()
        width = content.minimumSizeHint().width() if content is not None else 450
        return QSize(max(450, width), self._preferred_height())

    def minimumSizeHint(self):
        # 空间紧张时工具栏布局按 minimum 压缩本滚动区——压缩下限同样
        # 必须保住按钮文字高度，否则大字体按钮被裁成不可读。
        return QSize(0, self._preferred_height())


class ReceptionStrategyEditorUI(QFrame):
    rules_changed = pyqtSignal()
    catalog_return_requested = pyqtSignal()
    _excel_export_finished = pyqtSignal(object, object, str)

    def __init__(self, native_host, parent=None, store=None):
        super().__init__(parent)
        self.setObjectName("接待回复规则")
        self.native_host = native_host
        self.store = store if store is not None else ReceptionReplyStrategyStore()
        self._rules = []
        self._current_id = None
        self._drafts = {}
        self._new_product_origin = None
        self._orphaned_drafts = set()
        self._base_forms = {}
        self._editor_loaded = False
        self._editor_epoch = 0
        self._mutation_in_flight = False
        self._excel_export_active = False
        self._excel_export_finished.connect(self._show_excel_export_result, Qt.ConnectionType.QueuedConnection)
        self._template_write_uncertain = False
        self._read_error = False
        self._verified_scopes = set()
        self._list_shop_scope = None
        self.setStyleSheet("""
            QFrame#接待回复规则 { background:#FFFFFF; color:#142235; }
            QWidget#rule-editor-body { background:#FFFFFF; border-radius: 8px; }
            QWidget#strategy-toolbar { background:#F3F7FC; border-radius: 8px; }
            QLineEdit, QPlainTextEdit, QComboBox, QSpinBox { background:#FFFFFF; color:#142235; border:1px solid #D7E3F0; border-radius: 8px; padding:6px; }
            QListWidget { background:#FFFFFF; border:1px solid #D7E3F0; border-radius: 8px; outline:none; }
            QListWidget::item { padding:12px 10px; border-bottom:1px solid #D7E3F0; }
            QListWidget::item:selected { background:#E8F1FB; color:#4265F5; }
            QPushButton { background:#FFFFFF; color:#142235; border:1px solid #D7E3F0; border-radius:8px; min-height:30px; padding:0 12px; }
            QPushButton:hover { background:#E8F1FB; border-color:#D7E3F0; }
            QPushButton:disabled { color:#9AA5B1; background:#F3F7FC; }
            QPushButton#new-reception-rule { background:#0757F8; color:white; border:1px solid #0757F8; }
            QPushButton#new-reception-rule:hover { background:#3D5BD6; border-color:#3D5BD6; }
            QPushButton#new-reception-rule:focus { border:2px solid #3D5BD6; }
            QPushButton#new-reception-rule:disabled { background:#E6EAF0; border:1px solid #D7E3F0; color:#66758A; }
            QPushButton#save-reception-rule { background:#4265F5; color:white; border-color:#4265F5; }
            QPushButton#save-reception-rule:hover { background:#3D5BD6; }
            QPushButton#save-reception-rule:disabled { background:#E6EAF0; border-color:#D7E3F0; color:#9AA5B1; }
            QLabel#rule-status { color:#66758A; }
        """)
        root = QVBoxLayout(self)
        font = QFont(self.font())
        font.setPixelSize(14)
        self.setFont(font)
        from ui.reception_visual import apply_reception_palette
        apply_reception_palette(self)
        # The reference strategy workspace is white; keep the shared palette
        # for controls while overriding only this page after it is applied.
        self.setStyleSheet(self.styleSheet() + '\nQFrame#接待回复规则 { background:#FFFFFF; }')
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(8)
        heading = QHBoxLayout()
        self.page_title = SubtitleLabel("接待回复规则")
        heading.addWidget(self.page_title)
        heading.addStretch(1)
        self.catalog_return_button = QPushButton("返回跨店总览")
        self.catalog_return_button.clicked.connect(self.catalog_return_requested)
        self.catalog_return_button.hide()
        heading.addWidget(self.catalog_return_button)
        root.addLayout(heading)
        summary_row = QHBoxLayout()
        self.summary = QLabel("新规则默认停用。保存策略变更后，请核对受影响店铺的接待状态。")
        self.summary.setWordWrap(True)
        summary_row.addWidget(self.summary, 1)
        self.details_button = QToolButton()
        self.details_button.setText("规则与导入说明")
        self.details_button.setToolTip(self.summary.text())
        self.details_button.setCheckable(True)
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_button.setArrowType(Qt.ArrowType.RightArrow)
        summary_row.addWidget(self.details_button)
        root.addLayout(summary_row)
        self.details = QLabel(
            "按客户本次消息匹配规则。新规则默认关闭；参考回复由 DeepSeek 生成，JVE 提供建议，不作为发送评分门禁；"
            "直接回复仍需通过其他发送条件。保存规则变更可能暂停受影响店铺的自动接待。"
            "未保存草稿按规则保留，退出软件前请保存。\n\n"
            "导出包含全部已保存策略。Excel 清单可核对启用状态、关键词和商品范围。"
            "JSON 备份不含启用状态，最多 64 MB，可重新导入为停用规则。规则正文也会导出，请勿填写凭据。")
        self.details.setWordWrap(True)
        self.details_scroll = QScrollArea()
        self.details_scroll.setObjectName('strategy-instructions-scroll')
        self.details_scroll.setAccessibleName('规则与导入说明')
        self.details_scroll.setAccessibleDescription('可滚动查看完整说明')
        self.details_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.details_scroll.setWidgetResizable(True)
        self.details_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.details_scroll.setFixedHeight(72)
        self.details_scroll.setWidget(self.details)
        self.details_scroll.verticalScrollBar().setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.details_scroll.verticalScrollBar().setAccessibleName('滚动规则与导入说明')
        self.details_scroll.hide()
        root.addWidget(self.details_scroll)
        self.details_button.toggled.connect(self.details_scroll.setVisible)
        self.details_button.toggled.connect(lambda opened: self.details_button.setArrowType(
            Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索策略名称、关键词或回复内容")
        self.search.setAccessibleName("搜索策略名称、关键词或回复内容")
        search_group = QWidget()
        search_layout = QHBoxLayout(search_group)
        search_layout.setContentsMargins(0, 0, 0, 0)
        search_layout.setSpacing(8)
        # OneDesk 1:1（replystrategycontrol BAML 证据）：筛选标签「策略名称」；
        # 占位符保留本项目更宽的搜索范围（名称/关键词/回复内容）。
        self.search_label = QLabel("策略名称")
        self.search_label.setBuddy(self.search)
        search_layout.addWidget(self.search_label)
        search_layout.addWidget(self.search, 1)
        self.toolbar = QWidget()
        self.toolbar.setObjectName('strategy-toolbar')
        self.toolbar_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, self.toolbar)
        self.toolbar_layout.setContentsMargins(10, 8, 10, 8)
        self.toolbar_layout.setSpacing(8)
        self.toolbar_layout.addWidget(search_group, 1)
        tools_widget = QWidget()
        tools_widget.setObjectName("strategy-tools-content")
        tools = self._tools_layout = QGridLayout(tools_widget)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(8)
        self.new_button = QPushButton("新增策略")  # OneDesk 1:1（AddStrategyCommand）
        self.new_button.setObjectName("new-reception-rule")
        self.import_button = QPushButton("导入")
        self.import_button.setToolTip("导入 JSON 规则或商家表格模板（.csv/.xlsx）。提交前可核对启用数量和作用范围。")
        self.import_button.setAccessibleDescription(self.import_button.toolTip())
        self.export_button = QPushButton("导出")
        self.export_button.setToolTip("导出全部已保存策略。JSON 用于备份及导入，Excel 用于查看启用状态、规则与范围。")
        self.export_button.setAccessibleDescription(self.export_button.toolTip())
        self.template_button = QPushButton("JSON 模板")
        self.template_button.setAccessibleName("下载 JSON 示例模板")
        self.template_button.setToolTip("新建本软件的 JSON 示例模板，不覆盖已有文件；导入后规则默认停用，重复导入请使用新的规则 ID。")
        self.template_button.setAccessibleDescription(self.template_button.toolTip())
        self.excel_template_button = QPushButton("Excel 模板")
        self.excel_template_button.setAccessibleName("下载 Excel 导入模板")
        self.excel_template_button.setToolTip("下载商家批量导入用的 Excel 模板（含填写说明页），不覆盖已有文件。")
        self.excel_template_button.setAccessibleDescription(self.excel_template_button.toolTip())
        self.refresh_button = QPushButton("刷新")
        self.orphan_drafts_button = QPushButton("查看已移除规则草稿")
        self.orphan_drafts_button.setToolTip("仅查看和复制本页面内存中的草稿，不会写入规则库。")
        self.orphan_drafts_button.clicked.connect(self._show_orphaned_drafts)
        self.orphan_drafts_button.hide()
        self._tool_buttons = (self.new_button, self.excel_template_button, self.import_button,
                              self.export_button, self.template_button, self.refresh_button)
        self._tools_columns = None
        self._arrange_tools(6)
        self.tools_scroll = _StrategyToolsScroll()
        self.tools_scroll.setObjectName('strategy-tools-scroll')
        self.tools_scroll.viewport().setObjectName('strategy-tools-viewport')
        self.tools_scroll.setStyleSheet('''
            QScrollArea#strategy-tools-scroll, QWidget#strategy-tools-viewport,
            QWidget#strategy-tools-content {background:#F3F7FC;border:0;}
        ''')
        self.tools_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.tools_scroll.setWidgetResizable(True)
        self.tools_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.tools_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 高度下限由 _StrategyToolsScroll.minimumSizeHint 动态给出（≥50，
        # 大字体随内容 hint 增长）——显式 setMinimumHeight 会覆盖它。


        self.tools_scroll.setWidget(tools_widget)
        for button in (self.new_button, self.template_button, self.excel_template_button,
                       self.import_button, self.export_button, self.refresh_button,
                       self.orphan_drafts_button):
            button.installEventFilter(self)
        self.toolbar_layout.addWidget(self.tools_scroll)
        root.addWidget(self.toolbar)
        self.template_warning = QLabel("模板写入结果待核验，所选文件可能不完整；请先检查文件。当前页面暂不重复写入。")
        self.template_warning.setWordWrap(True)
        self.template_warning.setStyleSheet("color:#B87916;")
        self.template_warning.hide()
        root.addWidget(self.template_warning)
        self.rule_filter_bar = QWidget()
        context = QHBoxLayout(self.rule_filter_bar)
        context.setContentsMargins(0, 0, 0, 0)
        self.shop_filter_note = QLabel("规则列表：全部店铺")
        self.shop_filter_note.setWordWrap(True)
        context.addWidget(self.shop_filter_note, 1)
        self.local_shop_id_edit = QLineEdit()
        self.local_shop_id_edit.setPlaceholderText("本地店铺 ID")
        self.local_shop_id_edit.setAccessibleName("按本地店铺ID定位规则")
        self.local_shop_id_edit.setMaxLength(19)
        self.local_shop_id_edit.setMaximumWidth(140)
        self.locate_shop_button = QPushButton("定位店铺")
        self.locate_shop_button.clicked.connect(self.locate_local_shop)
        self.local_shop_id_edit.returnPressed.connect(self.locate_local_shop)
        context.addWidget(self.local_shop_id_edit)
        context.addWidget(self.locate_shop_button)
        self.clear_shop_filter_button = QPushButton("查看全部店铺规则")
        self.clear_shop_filter_button.clicked.connect(self.clear_shop_filter)
        self.clear_shop_filter_button.hide()
        context.addWidget(self.clear_shop_filter_button)
        root.addWidget(self.rule_filter_bar)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.rule_splitter = splitter
        self.rule_list = QListWidget()
        self.rule_list.setMinimumWidth(220)
        splitter.addWidget(self.rule_list)
        self.editor_scroll = QScrollArea()
        self.editor_scroll.setWidgetResizable(True)
        self.editor_scroll.setFrameShape(QFrame.Shape.NoFrame)
        editor = QWidget()
        editor.setObjectName("rule-editor-body")
        form_root = QVBoxLayout(editor)
        form_root.setContentsMargins(20, 4, 4, 4)
        form = QFormLayout()
        form.setVerticalSpacing(12)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(80)
        self.name_edit.setAccessibleName("策略名称")
        self.name_count = QLabel("0/80")
        self.name_count.setAccessibleName("策略名称字数")
        self.name_count.setToolTip("当前规则服务支持最多 80 字。")
        self.name_edit.textChanged.connect(
            lambda text: self.name_count.setText(f"{len(text.encode('utf-16-le', 'surrogatepass')) // 2}/80"))
        name_row = QWidget()
        name_layout = QHBoxLayout(name_row)
        name_layout.setContentsMargins(0, 0, 0, 0)
        name_layout.setSpacing(6)
        name_layout.addWidget(self.name_edit, 1)
        name_layout.addWidget(self.name_count)
        form.addRow("策略名称", name_row)
        self.enabled_check = QCheckBox("启用此规则（仅保存后生效）")
        form.addRow("启用状态", self.enabled_check)
        self.scope_combo = QComboBox()
        self.scope_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scope_combo.setMinimumContentsLength(12)
        form.addRow("当前已选店铺", self.scope_combo)
        self.platform_combo = QComboBox()
        for key, name in _PLATFORM_NAMES.items():
            self.platform_combo.addItem(name, key)
        form.addRow("平台范围", self.platform_combo)
        self.scope_note = QLabel("全局规则适用于所选平台的所有已核验店铺；不会启用任何店铺的自动回复。")
        self.scope_note.setWordWrap(True)
        form.addRow("", self.scope_note)
        self.match_combo = QComboBox()
        for key, name in _MATCH_MODE_NAMES.items():
            self.match_combo.addItem(name, key)
        form.addRow("关键词匹配方式", self.match_combo)
        self.match_note = QLabel("包含：消息里出现即命中。整句：整句话与关键词相同才命中。"
                                 "正则：按正则表达式匹配，写法错误时该规则不会命中。")
        self.match_note.setWordWrap(True)
        form.addRow("", self.match_note)
        self.turn_combo = QComboBox()
        for key, name in _TURN_SCOPE_NAMES.items():
            self.turn_combo.addItem(name, key)
        form.addRow("生效轮次", self.turn_combo)
        self.keyword_input = StrategyKeywordEditor()
        self.keywords_edit = self.keyword_input.text_edit
        self.match_combo.currentIndexChanged.connect(
            lambda _: self.keyword_input.set_match_mode(self.match_combo.currentData()))
        form.addRow("匹配关键词", self.keyword_input)
        self.excluded_edit = QPlainTextEdit()
        self.excluded_edit.setPlaceholderText("每行一个；任一出现即排除")
        self.excluded_edit.setMaximumHeight(72)
        form.addRow("排除关键词", self.excluded_edit)
        self.goods_edit = QPlainTextEdit()
        self.goods_edit.setPlaceholderText("可选，官方商品 ID 每行一个；当前消息无已核验商品 ID 时不匹配")
        self.goods_edit.setMaximumHeight(72)
        goods_panel = QWidget()
        goods_layout = QVBoxLayout(goods_panel)
        goods_layout.setContentsMargins(0, 0, 0, 0)
        goods_layout.setSpacing(4)
        self.goods_picker_button = QPushButton('选择本店商品')
        self.goods_picker_button.setToolTip('从已核验店铺的知识库选择商品；只更新规则草稿。')
        self.goods_picker_button.clicked.connect(self._choose_products)
        goods_layout.addWidget(self.goods_edit)
        goods_layout.addWidget(self.goods_picker_button, 0, Qt.AlignmentFlag.AlignLeft)
        form.addRow("关联商品", goods_panel)
        self.priority_spin = QSpinBox()
        self.priority_spin.setRange(-1_000_000, 1_000_000)
        form.addRow("优先级（数值高优先）", self.priority_spin)
        self.direct_check = QCheckBox("直接采用规则回复；关闭时作为 AI 参考内容")
        form.addRow("回复方式", self.direct_check)
        self.handoff_check = QCheckBox("规则命中时请求转人工")
        form.addRow("转人工", self.handoff_check)
        self.handoff_note = QLabel("与高风险信号同时命中的处理仍待核查，不能保证阻止自动发送；此设置不会执行平台转接。")
        self.handoff_note.setWordWrap(True)
        form.addRow("", self.handoff_note)
        self.reply_edit = QPlainTextEdit()
        self.reply_edit.setPlaceholderText("填写实际回复或 AI 参考内容，最多 2000 字")
        self.reply_edit.setMinimumHeight(130)
        form.addRow("回复内容 *", self.reply_edit)
        form_root.addLayout(form)
        actions = QHBoxLayout()
        self.save_button = QPushButton("保存规则")
        self.save_button.setObjectName("save-reception-rule")
        self.toggle_button = QPushButton("启用已存规则")
        self.delete_button = QPushButton("删除规则")
        actions.addWidget(self.toggle_button)
        actions.addStretch()
        actions.addWidget(self.delete_button)
        form_root.addLayout(actions)
        form_root.addStretch()
        self.editor_scroll.setWidget(editor)
        splitter.addWidget(self.editor_scroll)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        self.content_stack = QStackedWidget()
        # The table and editor already provide their own scrollbars. Let this
        # region shrink in short embedded windows so the status stays visible.
        self.content_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.content_stack.setMinimumHeight(0)
        self.overview = ReceptionStrategyOverview()
        self.overview.edit_requested.connect(self._overview_edit)
        self.overview.toggle_requested.connect(self._overview_toggle)
        self.overview.delete_requested.connect(self._overview_delete)
        self.content_stack.addWidget(self.overview)
        editor_page = QWidget()
        editor_layout = QVBoxLayout(editor_page)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        self.back_to_overview = QPushButton('返回策略列表')
        self.back_to_overview.clicked.connect(self._show_overview)
        editor_toolbar = QHBoxLayout()
        editor_toolbar.addWidget(self.back_to_overview)
        editor_toolbar.addStretch()
        editor_toolbar.addWidget(self.save_button)
        editor_layout.addLayout(editor_toolbar)
        editor_layout.addWidget(splitter, 1)
        self.content_stack.addWidget(editor_page)
        self.content_stack.currentChanged.connect(self._update_editor_layout)
        root.addWidget(self.content_stack, 1)
        self.status = QLabel("")
        self.status.setObjectName("rule-status")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.search.textChanged.connect(self._filter_rules)
        self.rule_list.currentItemChanged.connect(self._load_selected)
        self.new_button.clicked.connect(self._new_rule_from_overview)
        self.refresh_button.clicked.connect(self.refresh_rules)
        self.import_button.clicked.connect(self.import_rules)
        self.export_button.clicked.connect(self.export_rules)
        self.template_button.clicked.connect(self.download_template)
        self.excel_template_button.clicked.connect(self.download_excel_template)
        self.save_button.clicked.connect(self.save_rule)
        self.toggle_button.clicked.connect(self.toggle_rule)
        self.delete_button.clicked.connect(self.delete_rule)
        self.scope_combo.currentIndexChanged.connect(self._scope_changed)
        self.refresh_rules()

    def _show_overview(self):
        self._stash_draft()
        if self._drafts:
            self.status.setText(f"当前有 {len(self._drafts)} 项未保存草稿；列表显示已保存规则。")
        self.content_stack.setCurrentWidget(self.overview)

    def _new_rule_from_overview(self):
        self.new_rule()
        self.content_stack.setCurrentIndex(1)

    def _select_overview_rule(self, rule_id):
        for index in range(self.rule_list.count()):
            item = self.rule_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == rule_id:
                self.rule_list.setCurrentItem(item)
                if self._current_id != rule_id:
                    self._load_selected(item)
                return self._current_id == rule_id
        return False

    def _overview_edit(self, rule_id):
        if self._select_overview_rule(rule_id):
            self.content_stack.setCurrentIndex(1)

    def _overview_toggle(self, rule_id):
        if not self._select_overview_rule(rule_id) or not self.toggle_rule():
            self._filter_rules()

    def _overview_delete(self, rule_id):
        if self._select_overview_rule(rule_id):
            self.delete_rule()

    def set_product_return(self, label=""):
        if label:
            self.catalog_return_button.setText(label)
        self.catalog_return_button.setVisible(bool(label))
        self._update_editor_layout()

    def _update_editor_layout(self):
        narrow = self.width() < 700
        short_editor = self.height() < 500 or (narrow and self.height() < 560)
        compact_product_editor = (narrow and self.height() < 660
                                  and self.content_stack.currentWidget() is not self.overview
                                  and not self.catalog_return_button.isHidden())
        if compact_product_editor:
            focus = QApplication.focusWidget()
            panels = (self.toolbar, self.rule_filter_bar, self.rule_list)
            if focus is not None and any(panel is focus or panel.isAncestorOf(focus) for panel in panels):
                target = self.save_button if self.save_button.isEnabled() else self.back_to_overview
                target.setFocus(Qt.FocusReason.OtherFocusReason)
        self.toolbar.setVisible(not compact_product_editor)
        self.rule_filter_bar.setVisible(not compact_product_editor)
        self.rule_list.setVisible(not (short_editor or compact_product_editor))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'page_title') and hasattr(self, 'summary'):
            compact_height = self.height() < 500
            self.page_title.setVisible(not compact_height)
            self.summary.setVisible(not compact_height)
        if hasattr(self, 'content_stack'):
            self._update_editor_layout()
        if hasattr(self, 'details_scroll'):
            details_height = 48 if self.height() < 500 else 72
            if self.details_scroll.height() != details_height:
                self.details_scroll.setFixedHeight(details_height)
        if hasattr(self, 'toolbar_layout'):
            direction = (QBoxLayout.Direction.TopToBottom if self.width() < 700
                         else QBoxLayout.Direction.LeftToRight)
            if self.toolbar_layout.direction() != direction:
                self.toolbar_layout.setDirection(direction)
                # 方向切换只失效内层布局，root QVBoxLayout 的 QWidgetItem
                # hint 缓存仍持旧方向值（LeftToRight 是 max(hints)，比
                # TopToBottom 的 sum 小）——toolbar 被压矮后内层 QBox 在
                # 空间不足时可以违反子项的 minimumSizeHint（显式 minimum
                # 才不可违反），把 tools_scroll 压到 21px 裁掉按钮。
                self.toolbar.updateGeometry()
            if hasattr(self, 'tools_scroll'):
                margins = self.layout().contentsMargins()
                toolbar_margins = self.toolbar_layout.contentsMargins()
                width = self.width() - margins.left() - margins.right() - toolbar_margins.left() - toolbar_margins.right()
                buttons = (*self._tool_buttons, self.orphan_drafts_button)
                visible_buttons = [button for button in buttons if not button.isHidden()]
                required = sum(button.sizeHint().width() for button in visible_buttons)
                required += self._tools_layout.horizontalSpacing() * (len(visible_buttons) - 1)
                can_wrap = self.width() < 700 and self.height() >= 500
                self._arrange_tools(3 if can_wrap and width < required else 6)
                # 字体变化（FontChange 只发给显式 setFont 的链路，content
                # 的字体变化不会重置 scroll 的 QWidgetItem hint 缓存）——
                # 大字体下布局仍按旧高度给滚动区，按钮文字被裁。resize 时
                # 刷新动态下限并强制失效让 hint 重新计算。
                self.tools_scroll.setMinimumHeight(
                    max(50, self.tools_scroll._preferred_height()))
                self.tools_scroll.updateGeometry()
                self.toolbar_layout.invalidate()
        if not hasattr(self, 'rule_splitter'):
            return
        compact = self.width() < 700
        desired = Qt.Orientation.Vertical if compact else Qt.Orientation.Horizontal
        if self.rule_splitter.orientation() != desired:
            self.rule_splitter.setOrientation(desired)
            if compact:
                self.rule_splitter.setSizes([100, 300])
            else:
                self.rule_splitter.setSizes([220, 660])

    def _arrange_tools(self, columns):
        if self._tools_columns == columns:
            return
        self._tools_columns = columns
        layout = self._tools_layout
        for button in (*self._tool_buttons, self.orphan_drafts_button):
            layout.removeWidget(button)
        for index, button in enumerate(self._tool_buttons):
            layout.addWidget(button, index // columns, index % columns, alignment=Qt.AlignmentFlag.AlignLeft)
        if columns == 3:
            layout.addWidget(self.orphan_drafts_button, 2, 0, 1, 3, Qt.AlignmentFlag.AlignLeft)
        else:
            layout.addWidget(self.orphan_drafts_button, 0, 6)
        layout.setColumnStretch(3, int(columns == 3))
        layout.setColumnStretch(7, int(columns == 6))

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.FocusIn and hasattr(self, 'tools_scroll')
                and watched in (self.new_button, self.template_button, self.excel_template_button,
                                self.import_button, self.export_button, self.refresh_button, self.orphan_drafts_button)):
            self.tools_scroll.ensureWidgetVisible(watched, 4, 0)
        return super().eventFilter(watched, event)

    def _reload_scopes(self, sessions):
        self.scope_combo.blockSignals(True)
        self.scope_combo.clear()
        self.scope_combo.addItem("全局（所选平台的所有已核验店铺）", None)
        self._verified_scopes = set()
        for session in sessions:
            platform, shop = session.get("platform"), session.get("shop_id")
            if (session.get("identity_verified") is not True or platform not in {"pinduoduo", "douyin"}
                    or not official_id_present(shop) or (platform, shop) in self._verified_scopes):
                continue
            self._verified_scopes.add((platform, shop))
            self.scope_combo.addItem(f"{_PLATFORM_NAMES[platform]} · {session.get('display_name') or '已核验店铺'} · {shop}", (platform, shop))
        self.scope_combo.blockSignals(False)

    def refresh_rules(self, checked=False, *, select_id=None, _expected_scope=None,
                      _write_context="规则已导入"):
        self._stash_draft()
        manual_scope = self._editor_scope() if _expected_scope is None else None

        def manual_refresh_superseded():
            if sip.isdeleted(self):
                return True
            if manual_scope is not None and self._editor_scope() != manual_scope:
                self._require_refresh_after_write("刷新期间编辑内容或选择已变化。")
                return True
            return False

        try:
            rules = self.store.list_rules()
        except ReceptionReplyStrategyError as exc:
            if manual_refresh_superseded():
                return False
            if _expected_scope is not None and not self._editor_scope_is_current(_expected_scope):
                self._require_refresh_after_write(_write_context + "；列表读取失败且编辑内容或选择已变化。")
                return False
            self._read_error = True
            self._rules = []
            self.rule_list.clear()
            self.overview.set_rules([])
            self.overview.empty.setText('策略读取失败，请修复文件后点击刷新。')
            for button in (self.new_button, self.save_button, self.toggle_button, self.delete_button,
                           self.import_button, self.export_button, self.template_button, self.excel_template_button,
                           self.locate_shop_button, self.goods_picker_button):
                button.setEnabled(False)
            self.local_shop_id_edit.setEnabled(False)
            self.goods_picker_button.setToolTip('策略读取失败，请刷新后重试。')
            self.status.setText(str(exc) + "；未自动覆盖，可修复文件后点击刷新。")
            return False
        except Exception:
            if manual_refresh_superseded():
                return False
            if _expected_scope is None:
                raise
            self._require_refresh_after_write(_write_context + "，但列表重新读取失败。")
            return False
        if manual_refresh_superseded():
            return False
        if _expected_scope is not None and not self._editor_scope_is_current(_expected_scope):
            # A synchronous list_rules callback can change the selected rule or
            # edit its form. Do not replace that newer UI with the old refresh.
            self._require_refresh_after_write(_write_context + "；读取列表期间编辑内容或选择已变化。")
            return False
        if select_id and sum(rule.get("id") == select_id for rule in rules) != 1:
            # Do not replace the current form with an unrelated row when the
            # selected ID cannot be uniquely reconciled after a write/read.
            self._require_refresh_after_write("所选目标规则未能唯一核验，请勿重复操作。")
            return False
        try:
            sessions = list(self.native_host.registry.list_sessions())
        except (AttributeError, ValueError, OSError):
            sessions = []
        except Exception:
            if manual_refresh_superseded():
                return False
            if _expected_scope is None:
                raise
            self._require_refresh_after_write(_write_context + "，但店铺范围读取失败。")
            return False
        if manual_refresh_superseded():
            return False
        if _expected_scope is not None and not self._editor_scope_is_current(_expected_scope):
            self._require_refresh_after_write(_write_context + "；读取店铺范围期间编辑内容或选择已变化。")
            return False
        self._read_error = False
        self._rules = sorted(rules, key=lambda rule: (-rule["priority"], rule["id"]))
        present = {rule["id"] for rule in self._rules}
        self._orphaned_drafts = {rule_id for rule_id in self._drafts
                                 if rule_id is not None and rule_id not in present}
        self.orphan_drafts_button.setVisible(bool(self._orphaned_drafts))
        # The preceding stash captured the intact form. Rebuilding scope choices
        # must not later replace that draft with the combo's temporary default.
        self._editor_loaded = False
        self._reload_scopes(sessions)
        self.new_button.setEnabled(True)
        self.save_button.setEnabled(True)
        self.import_button.setEnabled(True)
        self.export_button.setEnabled(not self._excel_export_active)
        self.template_button.setEnabled(not self._template_write_uncertain)
        self.excel_template_button.setEnabled(not self._read_error and not self._template_write_uncertain)
        self.locate_shop_button.setEnabled(True)
        self.local_shop_id_edit.setEnabled(True)
        target_id = select_id or self._current_id
        self._filter_rules()
        if select_id:
            for index in range(self.rule_list.count()):
                if self.rule_list.item(index).data(Qt.ItemDataRole.UserRole) == select_id:
                    self.rule_list.setCurrentRow(index)
                    break
        current_item = self.rule_list.currentItem()
        hidden_target = (target_id
                         and (current_item is None or current_item.data(Qt.ItemDataRole.UserRole) != target_id)
                         and sum(rule["id"] == target_id for rule in self._rules) == 1)
        if hidden_target:
            # Refresh the bound editor even when its rule is outside the filter.
            blocked = self.rule_list.blockSignals(True)
            try:
                self.rule_list.setCurrentRow(-1)
                self.rule_list.clearSelection()
            finally:
                self.rule_list.blockSignals(blocked)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, target_id)
            self._load_selected(item)
        elif current_item is None:
            self.new_rule()
        else:
            self._load_selected(current_item)
        self.status.setText((f"已读取 {len(self._rules)} 条本地策略。" if self._rules else "尚无策略。点击新增策略，填写后保存；新策略默认关闭。")
                            + ("当前未保存草稿仍保留，尚未生效。" if self._current_id in self._drafts else "")
                            + self._hidden_selected_rule_notice(target_id))
        return True

    def _hidden_selected_rule_notice(self, rule_id):
        if (not rule_id or self._current_id != rule_id or self.rule_list.currentItem() is not None
                or sum(rule["id"] == rule_id for rule in self._rules) != 1):
            return ""
        return "该规则被当前筛选隐藏，编辑区仍为该规则；调整筛选后可在列表查看。"

    def import_rules(self, checked=False, *, path=None):
        """Confirm a file selected in the UI or import an explicit path directly."""
        if sip.isdeleted(self) or self._read_error or self._mutation_in_flight:
            return False
        self._mutation_in_flight = True
        try:
            return self._import_rules(path=path)
        finally:
            self._mutation_in_flight = False

    def _import_rules(self, *, path=None):
        self._stash_draft()
        submitted = self._editor_scope()
        selected_in_dialog = path is None
        if selected_in_dialog:
            try:
                path, _ = QFileDialog.getOpenFileName(
                    self, "导入接待回复规则", "",
                    "回复规则或表格模板 (*.json *.csv *.xlsx);;JSON 规则 (*.json);;表格模板 (*.csv *.xlsx)")
            except RuntimeError:
                if not sip.isdeleted(self):
                    self.status.setText("无法打开导入文件选择，请重试。")
                return False
        if sip.isdeleted(self) or not path:
            return False
        suffix = Path(path).suffix.casefold()
        if suffix not in (".json", ".csv", ".xlsx", ".xlsm"):
            self.status.setText("仅支持 .json 规则文件或 .csv/.xlsx 表格模板，整批未导入。")
            return False
        tabular = suffix in (".csv", ".xlsx", ".xlsm")
        if not self._editor_scope_is_current(submitted):
            self._stash_draft()
            self.status.setText("选择导入文件期间编辑内容或选择已变化，未导入；草稿仍保留。")
            return False
        if selected_in_dialog:
            return self._review_selected_import(Path(path), tabular, submitted)
        return self._commit_import(path, tabular, submitted)

    def _review_selected_import(self, source, tabular, submitted):
        with ExitStack() as resources:
            try:
                folder = resources.enter_context(tempfile.TemporaryDirectory(
                    prefix="vutide-strategy-import-", ignore_cleanup_errors=True))
                snapshot = Path(folder) / ("rules" + source.suffix.casefold())
                # The confirmed import uses the same bytes that the preview validated.
                shutil.copyfile(source, snapshot)
                rules = (parse_tabular_rules(read_tabular_rows(snapshot)) if tabular
                         else _read_exchange(snapshot))
            except ReceptionReplyStrategyError as exc:
                self.status.setText(str(exc))
                return False
            except Exception:
                self.status.setText("无法读取导入文件，请核对内容和文件权限。")
                return False
            if sip.isdeleted(self):
                return False
            if not self._editor_scope_is_current(submitted):
                self._stash_draft()
                self.status.setText("读取文件期间编辑内容或选择已变化，请重新选择导入文件。")
                return False
            enabled = sum(rule["enabled"] for rule in rules)
            enabled_note = (f"按表格启用 {enabled} 条，停用 {len(rules) - enabled} 条。"
                            if tabular else f"JSON 备份中的 {len(rules)} 条策略将全部停用。")
            by_platform = Counter(rule["platform"] for rule in rules)
            labels = {"all": "跨平台", "douyin": "抖音", "pinduoduo": "拼多多"}
            scope = " · ".join(f"{label} {by_platform[platform]} 条"
                               for platform, label in labels.items() if by_platform[platform])
            bound = sum(bool(rule["shop_id"]) for rule in rules)
            dialog = QMessageBox(self)
            dialog.setIcon(QMessageBox.Icon.Question)
            dialog.setWindowTitle("确认导入回复策略")
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            filename = QFontMetrics(dialog.font()).elidedText(source.name, Qt.TextElideMode.ElideMiddle, 240)
            dialog.setText(f"{filename}\n追加 {len(rules)} 条回复策略")
            dialog.setToolTip(source.name)
            dialog.setAccessibleDescription(f"所选文件 {source.name}")
            dialog.setInformativeText(
                f"{enabled_note}\n{scope}\n其中 {bound} 条指定店铺。\n"
                "导入后接待可能暂停，请核对店铺状态。")
            confirm, cancel = QMessageBox.StandardButton.Ok, QMessageBox.StandardButton.Cancel
            dialog.setStandardButtons(confirm | cancel)
            dialog.button(confirm).setText("确认导入")
            dialog.button(cancel).setText("取消")
            dialog.setDefaultButton(cancel)
            dialog.setEscapeButton(cancel)
            try:
                result = dialog.exec()
            except RuntimeError:
                if not sip.isdeleted(self):
                    self.status.setText("无法完成导入确认，请重新发起导入。")
                return False
            finally:
                if not sip.isdeleted(dialog):
                    dialog.deleteLater()
            if sip.isdeleted(self):
                return False
            if result != confirm:
                self.status.setText("已取消导入。")
                return False
            if not self._editor_scope_is_current(submitted):
                self._stash_draft()
                self.status.setText("确认期间编辑内容或选择已变化，请重新发起导入。")
                return False
            return self._commit_import(snapshot, tabular, submitted)

    def _commit_import(self, path, tabular, submitted):
        try:
            imported = (self.store.import_tabular(path) if tabular
                        else self.store.import_rules(path))
        except ReceptionReplyStrategyError as exc:
            if "未确认" in str(exc):
                self._require_refresh_after_write("导入结果未确认，请勿重复导入；接待状态请另行核对。", notification_unissued=True)
            else:
                self.status.setText("导入失败：" + str(exc))
            return False
        except Exception:
            self._require_refresh_after_write("导入结果未确认，请勿重复导入；接待状态请另行核对。", notification_unissued=True)
            return False
        # The established notification requests a pause; it is not evidence
        # that the reception process has actually stopped.
        self.rules_changed.emit()
        if not self._editor_scope_is_current(submitted):
            self._require_refresh_after_write("规则已导入；操作或通知期间编辑内容或选择已变化，接待状态请另行核对。")
            return True
        before_clear = self._editor_scope()
        self.search.clear()
        refresh_scope = self._editor_scope()
        # Clearing a nonempty search causes one local filter rebuild. Any
        # additional epoch or form change means another callback intervened.
        if (refresh_scope[0] != before_clear[0] + int(bool(before_clear[4]))
                or refresh_scope[1:4] != before_clear[1:4]
                or refresh_scope[4] != '' or refresh_scope[5] != before_clear[5]):
            self._require_refresh_after_write("规则已导入；清除筛选期间编辑内容或选择已变化。")
            return True
        if not self.refresh_rules(select_id=imported[0]["id"], _expected_scope=refresh_scope):
            if self.status.text().startswith("所选目标规则未能唯一核验"):
                self.status.setText("规则已导入；" + self.status.text())
                return False
            if self.status.text().startswith(("规则已导入；读取列表期间", "规则已导入；列表读取失败且",
                                              "规则已导入，但列表重新读取失败。", "规则已导入；读取店铺范围期间",
                                              "规则已导入，但店铺范围读取失败。")):
                return False
            self.status.setText("规则已导入，但列表重新读取失败；请修复后刷新核对。" + self.status.text())
            return False
        if tabular:
            self.status.setText(f"已导入 {len(imported)} 条规则，启用状态按表格内容；同名规则未覆盖。更新规则可能暂停接待，请逐店核对接待状态。" + self._hidden_selected_rule_notice(imported[0]["id"]))
        else:
            self.status.setText(f"已导入 {len(imported)} 条规则，全部停用；原规则未覆盖。更新规则可能暂停接待，请逐店核对接待状态后按需启用。" + self._hidden_selected_rule_notice(imported[0]["id"]))
        return True

    def export_rules(self, checked=False, *, path=None):
        if sip.isdeleted(self) or self._read_error or self._mutation_in_flight:
            return False
        # Hold the existing mutation lock before opening the modal chooser:
        # nested Qt events must not start another export or rule mutation.
        self._mutation_in_flight = True
        try:
            submitted = self._editor_scope()
            chosen_format = ""
            if path is None:
                try:
                    path, chosen_format = QFileDialog.getSaveFileName(
                        self, "导出全部已保存策略", "接待回复规则",
                        f"{_JSON_EXPORT_FILTER};;{_EXCEL_EXPORT_FILTER}")
                except Exception:
                    if not sip.isdeleted(self):
                        self.status.setText("无法打开导出文件选择，请重试。")
                    return False
            if sip.isdeleted(self) or not path:
                return False
            if not self._editor_scope_is_current(submitted):
                self._stash_draft()
                self.status.setText("选择文件期间规则列表或编辑内容已变化，未导出；草稿仍保留。")
                return False
            try:
                target = Path(path)
                suffix = target.suffix.lower()
                if chosen_format:
                    expected_suffix = ".xlsx" if chosen_format == _EXCEL_EXPORT_FILTER else ".json"
                    if not suffix:
                        target = target.with_suffix(expected_suffix)
                        suffix = expected_suffix
                        if target.is_file():
                            answer = QMessageBox.question(
                                self, "替换导出文件", f"“{target.name}”已存在。是否替换？",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No)
                            if sip.isdeleted(self) or answer != QMessageBox.StandardButton.Yes:
                                return False
                            if not self._editor_scope_is_current(submitted):
                                self._stash_draft()
                                self.status.setText("确认替换期间规则列表或编辑内容已变化，未导出。")
                                return False
                    elif suffix != expected_suffix:
                        raise ReceptionReplyStrategyError(f"请选择与所选格式一致的 {expected_suffix} 文件名。")
                if suffix == ".xlsx":
                    return self._start_excel_export(target, submitted)
                count = self.store.export_rules(target)
            except ReceptionReplyStrategyError as exc:
                if not sip.isdeleted(self):
                    self.status.setText(_EXPORT_UNVERIFIED if "未确认" in str(exc) else "导出失败：" + str(exc))
                return False
            except Exception:
                if not sip.isdeleted(self):
                    self.status.setText(_EXPORT_UNVERIFIED)
                return False
            if sip.isdeleted(self):
                return True
            if not self._editor_scope_is_current(submitted):
                self._stash_draft()
                self.status.setText(f"已导出 {count} 条已保存规则；导出期间列表或编辑内容已变化，请核对所选文件，当前草稿仍保留。")
                return True
            self.status.setText(f"已导出 {count} 条已保存规则及范围。重新导入时规则默认停用。")
            return True
        finally:
            if not self._excel_export_active:
                self._mutation_in_flight = False

    def _start_excel_export(self, target, submitted):
        self._excel_export_active = True
        self.export_button.setEnabled(False)
        self.status.setText("正在生成 Excel 策略清单…")
        try:
            threading.Thread(target=self._export_excel_in_background, args=(self.store, target, submitted),
                             name="reply-strategy-excel-export", daemon=True).start()
        except RuntimeError:
            self._show_excel_export_result(submitted, None, "无法启动 Excel 导出，请重试。")
            return False
        return True

    def _export_excel_in_background(self, store, target, submitted):
        count, error = None, ""
        try:
            count = export_strategy_workbook(store, target)
        except ReceptionReplyStrategyError as exc:
            error = _EXPORT_UNVERIFIED if "未确认" in str(exc) else "导出失败：" + str(exc)
        except Exception:
            error = _EXPORT_UNVERIFIED
        try:
            self._excel_export_finished.emit(submitted, count, error)
        except RuntimeError:
            # The operator can close the page while the file is being written.
            pass

    def _show_excel_export_result(self, submitted, count, error):
        self._excel_export_active = False
        self._mutation_in_flight = False
        self.export_button.setEnabled(not self._read_error)
        if error:
            self.status.setText(error)
            return
        if not self._editor_scope_is_current(submitted):
            self._stash_draft()
        self.status.setText(f"Excel 清单已导出 {count} 条已保存策略。重新导入请使用 JSON 备份。")

    def download_template(self, checked=False, *, path=None):
        """Write a valid local exchange example without modifying any rule."""
        if (sip.isdeleted(self) or self._read_error or self._mutation_in_flight
                or self._template_write_uncertain):
            return False
        self._mutation_in_flight = True
        try:
            submitted = self._editor_scope()
            if path is None:
                try:
                    path, _ = QFileDialog.getSaveFileName(
                        self, "下载回复规则 JSON 模板", "回复规则模板.json", "回复规则 JSON (*.json)",
                        options=QFileDialog.Option.DontConfirmOverwrite)
                except Exception:
                    if not sip.isdeleted(self):
                        self.status.setText("无法打开模板文件选择，请重试。")
                    return False
            if sip.isdeleted(self) or not path:
                return False
            if not self._editor_scope_is_current(submitted):
                self._stash_draft()
                self.status.setText("选择模板文件期间编辑内容或选择已变化，未写入；草稿仍保留。")
                return False
            # The live store must never be a template destination, including
            # symlink or hard-link aliases. Unknown path identity fails closed.
            try:
                target = Path(path)
                rule_path = Path(self.store.path)
                same = target.resolve() == rule_path.resolve()
                if not same and target.exists() and rule_path.exists():
                    same = target.samefile(rule_path)
                if same or target.is_dir():
                    if not sip.isdeleted(self):
                        self.status.setText("模板不能覆盖本地规则库或写入文件夹，请另选 JSON 文件。")
                    return False
            except (OSError, RuntimeError, TypeError, ValueError, AttributeError):
                if not sip.isdeleted(self):
                    self.status.setText("无法核对模板目标与本地规则库，请另选文件后重试。")
                return False
            if sip.isdeleted(self):
                return False
            try:
                rule = validate_rule({
                    "id": uuid.uuid4().hex, "name": "示例规则（导入后请修改）",
                    "enabled": False, "platform": "all", "shop_id": "",
                    "keywords": ["示例咨询"], "excluded_keywords": [], "priority": 0,
                    "reply": "请填写符合店铺实际情况的回复内容。", "direct_reply": False,
                    "goods_ids": [], "match_mode": "contains", "turn_scope": "any", "handoff": False,
                }, stored=True)
            except Exception:
                if not sip.isdeleted(self):
                    self.status.setText("模板生成失败，未写入文件；请检查后重试。")
                return False
            if sip.isdeleted(self):
                return False
            rule.pop("enabled")  # exchange format deliberately omits activation
            payload = {"format": EXCHANGE_FORMAT, "schema_version": 1, "rules": [rule]}
            created = False
            try:
                # Exclusive creation prevents replacing any existing file,
                # including one created after the path checks above.
                with target.open("x", encoding="utf-8") as handle:
                    created = True
                    json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
                    handle.flush()
                    os.fsync(handle.fileno())
            except FileExistsError:
                if not created:
                    if not sip.isdeleted(self):
                        self.status.setText("模板目标文件已存在，未覆盖；请选择新的文件名。")
                    return False
                self._template_write_uncertain = True
                if not sip.isdeleted(self):
                    self.template_button.setEnabled(False)
                    self.excel_template_button.setEnabled(False)
                    self.template_warning.show()
                    self.status.setText("模板写入结果待核验，目标文件可能已创建或不完整；请先检查所选文件，当前页面不再重复写入。")
                return False
            except Exception:
                self._template_write_uncertain = True
                if not sip.isdeleted(self):
                    self.template_button.setEnabled(False)
                    self.excel_template_button.setEnabled(False)
                    self.template_warning.show()
                    self.status.setText("模板写入结果待核验，目标文件可能已创建或不完整；请先检查所选文件，当前页面不再重复写入。")
                return False
            if sip.isdeleted(self):
                return True
            if not self._editor_scope_is_current(submitted):
                self._stash_draft()
                self.status.setText("模板已生成；生成期间编辑内容或选择已变化，当前草稿仍保留。")
                return True
            self.status.setText("JSON 模板已生成；导入后默认停用，请先修改示例。重复导入请重新下载模板或更换规则 ID。")
            return True
        finally:
            self._mutation_in_flight = False

    def download_excel_template(self, checked=False, *, path=None):
        """Write the merchant CSV/XLSX template; core owns its content."""
        if (sip.isdeleted(self) or self._read_error or self._mutation_in_flight
                or self._template_write_uncertain):
            return False
        self._mutation_in_flight = True
        try:
            submitted = self._editor_scope()
            if path is None:
                try:
                    path, _ = QFileDialog.getSaveFileName(
                        self, "下载回复策略 Excel 模板", "回复策略导入模板.xlsx", "Excel 模板 (*.xlsx)",
                        options=QFileDialog.Option.DontConfirmOverwrite)
                except Exception:
                    if not sip.isdeleted(self):
                        self.status.setText("无法打开模板文件选择，请重试。")
                    return False
            if sip.isdeleted(self) or not path:
                return False
            try:
                target = Path(path)
                if target.resolve() == Path(self.store.path).resolve() or target.is_dir():
                    if not sip.isdeleted(self):
                        self.status.setText("模板不能覆盖本地规则库或写入文件夹，请另选文件。")
                    return False
            except (OSError, RuntimeError, TypeError, ValueError, AttributeError):
                if not sip.isdeleted(self):
                    self.status.setText("无法核对模板目标，请另选文件后重试。")
                return False
            if sip.isdeleted(self):
                return False
            try:
                write_template_xlsx(target)
            except ReceptionReplyStrategyError as exc:
                if "待核验" in str(exc):
                    self._template_write_uncertain = True
                    if not sip.isdeleted(self):
                        self.excel_template_button.setEnabled(False)
                        self.template_button.setEnabled(False)
                        self.template_warning.show()
                        self.status.setText("Excel 模板写入结果待核验，目标文件可能已创建但不完整；请先检查所选文件，当前页面不再重复写入。")
                elif not sip.isdeleted(self):
                    self.status.setText("Excel 模板生成失败：" + str(exc))
                return False
            except Exception:
                self._template_write_uncertain = True
                if not sip.isdeleted(self):
                    self.excel_template_button.setEnabled(False)
                    self.template_button.setEnabled(False)
                    self.template_warning.show()
                    self.status.setText("Excel 模板写入结果待核验，目标文件可能已创建但不完整；请先检查所选文件，当前页面不再重复写入。")
                return False
            if sip.isdeleted(self):
                return True
            if not self._editor_scope_is_current(submitted):
                self._stash_draft()
                self.status.setText("Excel 模板已生成；生成期间编辑内容或选择已变化，当前草稿仍保留。")
                return True
            self.status.setText("Excel 模板已生成；填写后通过「导入」选择该文件即可批量创建策略，示例行默认停用。")
            return True
        finally:
            self._mutation_in_flight = False

    def open_shop_binding_dialog(self, sid):
        """Show shop bindings before returning to the shop's rule list."""
        created = 0
        notice = ""
        editor_scope = self._editor_scope()
        scope_is_current = None
        store = self.store
        session = self._resolve_strategy_session(sid)
        if (session is not None and session.get("identity_verified") is True
                and session.get("platform") in {"douyin", "pinduoduo"}
                and official_id_present(session.get("shop_id"))):
            identity_fields = ("session_id", "platform", "shop_id", "user_id", "identity_verified",
                               "created_at", "verified_at", "browser_engine", "profile_dir", "cache_dir",
                               "legacy_account")
            identity = copy.deepcopy(tuple(session.get(field) for field in identity_fields))

            def scope_is_current():
                current = self._resolve_strategy_session(sid)
                return (self.store is store and current is not None
                        and tuple(current.get(field) for field in identity_fields) == identity)
            try:
                from ui.shop_strategy_binding import (BIND_SAVED_NOTE,
                                                      ShopReplyStrategyDialog)
                dialog = ShopReplyStrategyDialog(store, session, self, scope_is_current=scope_is_current)
                dialog.exec()
                created = dialog.created
                notice = dialog.binding_notice
            except Exception:
                notice = "绑定窗口未完成，请刷新列表核对本店策略。"
        if sip.isdeleted(self) or self._editor_scope() != editor_scope:
            return
        if scope_is_current is not None and not scope_is_current():
            self.show_shop_rules("")
            saved_note = f"已为原店铺核验 {created} 条绑定。" if created else ""
            self.status.setText(saved_note + "店铺身份已变化，请重新选择后查看绑定。")
            return
        self.show_shop_rules(sid)
        if created or notice:
            saved_note = BIND_SAVED_NOTE % created if created else ""
            try:
                refreshed = self.refresh_rules()
            except Exception:
                self._require_refresh_after_write("绑定结果的列表读取失败。")
                refreshed = False
            if refreshed:
                self.status.setText(notice or saved_note)
            elif saved_note:
                self.status.setText(saved_note + self.status.text())

    def _resolve_strategy_session(self, sid):
        if not sid:
            return None
        try:
            sessions = self.native_host.registry.list_sessions()
            matches = [session for session in sessions if session.get("session_id") == sid]
        except (AttributeError, TypeError, ValueError, OSError):
            return None
        return matches[0] if len(matches) == 1 else None

    def show_shop_rules(self, sid, *, expected_session=None, expected_scope=None, expected_local_id=None,
                        request_current=None):
        """Read-only list context. Never rewrite the scope of an open draft."""
        if request_current is not None and not request_current():
            return False
        session = self._resolve_strategy_session(sid)
        if sip.isdeleted(self) or (request_current is not None and not request_current()):
            return False
        valid = (session is not None and session.get("identity_verified") is True
                 and session.get("platform") in {"douyin", "pinduoduo"}
                 and official_id_present(session.get("shop_id")))
        if expected_session is not None:
            fields = ("session_id", "platform", "shop_id", "user_id", "identity_verified", "created_at", "verified_at", "browser_engine", "profile_dir", "cache_dir", "legacy_account")
            if (not self._editor_scope_is_current(expected_scope)
                    or self.local_shop_id_edit.text().strip() != expected_local_id
                    or not valid or any(session.get(key) != expected_session.get(key) for key in fields)):
                return False
        self._list_shop_scope = (session["platform"], session["shop_id"]) if valid else False
        self.shop_filter_note.setText(
            f"规则列表：{session.get('display_name') or '所选店铺'}（含平台通用规则）。编辑区原草稿保留，保存前请核对店铺范围。"
            if valid else "所选店铺尚未核验或已移除，暂不能确定适用规则。编辑区原草稿保留。")
        self.clear_shop_filter_button.show()
        self.search.clear()
        if sip.isdeleted(self) or (request_current is not None and not request_current()):
            return False
        if expected_session is not None:
            after_clear = (expected_scope[0] + int(bool(expected_scope[4])), expected_scope[1],
                           expected_scope[2], (session["platform"], session["shop_id"]), "", expected_scope[5])
            if (not self._editor_scope_is_current(after_clear)
                    or self.local_shop_id_edit.text().strip() != expected_local_id):
                return False
        self._filter_rules()
        if expected_session is not None:
            after_filter = (after_clear[0] + 1, *after_clear[1:])
            if (not self._editor_scope_is_current(after_filter)
                    or self.local_shop_id_edit.text().strip() != expected_local_id):
                return False
        return valid

    def locate_local_shop(self, *_):
        if self._read_error:
            return False
        before = self._editor_scope()
        local_id = self.local_shop_id_edit.text().strip()
        try:
            from core.reception_shop_directory import ReceptionShopDirectory
            session = copy.deepcopy(ReceptionShopDirectory(self.native_host.registry).resolve(local_id, require_verified=True))
        except (ValueError, OSError, AttributeError) as exc:
            if (self._editor_scope_is_current(before)
                    and self.local_shop_id_edit.text().strip() == local_id):
                self.status.setText(str(exc) if isinstance(exc, ValueError) else "本地店铺编号不可用，请先打开店铺管理。")
            return False
        except Exception:
            if (self._editor_scope_is_current(before)
                    and self.local_shop_id_edit.text().strip() == local_id):
                self.status.setText("本地编号文件读取失败，请保留原文件并检查。")
            return False
        if (not self._editor_scope_is_current(before)
                or self.local_shop_id_edit.text().strip() != local_id):
            return False
        if not self.show_shop_rules(session["session_id"], expected_session=session,
                                    expected_scope=before, expected_local_id=local_id):
            if (self._editor_scope_is_current(before)
                    and self.local_shop_id_edit.text().strip() == local_id):
                self.status.setText("店铺状态已变化或未核验，未定位；请重新核对。")
            return False
        self.status.setText("已按本地编号定位规则列表。编辑区原草稿和规则范围未改动，未启用自动回复。")
        return True

    def clear_shop_filter(self, *_):
        self._list_shop_scope = None
        self.shop_filter_note.setText("规则列表：全部店铺")
        self.clear_shop_filter_button.hide()
        self._filter_rules()

    def _filter_rules(self):
        self._editor_epoch += 1
        if self._read_error:
            self.overview.set_rules([])
            self.overview.empty.setText('策略读取失败，请修复文件后点击刷新。')
            return
        selected = self._current_id
        query = self.search.text().strip().casefold()
        self.rule_list.blockSignals(True)
        self.rule_list.clear()
        visible_rules = []
        for rule in self._rules:
            if self._list_shop_scope is False:
                continue
            if self._list_shop_scope is not None:
                platform, shop = self._list_shop_scope
                if rule["platform"] not in {"all", platform} or (rule["shop_id"] and rule["shop_id"] != shop):
                    continue
            if query and query not in " ".join([rule["name"], rule["reply"], *rule["keywords"]]).casefold():
                continue
            visible_rules.append(rule)
            scope = _PLATFORM_NAMES[rule["platform"]] + (" · 指定店铺" if rule["shop_id"] else " · 全部店铺")
            mode = "直接回复" if rule["direct_reply"] else "AI参考"
            if rule.get("handoff") is True:
                mode += " · 命中转人工"
            if rule.get("match_mode", "contains") != "contains" or rule.get("turn_scope", "any") != "any":
                mode += f" · {_MATCH_MODE_NAMES.get(rule.get('match_mode', 'contains'), '包含')}" \
                        f"/{_TURN_SCOPE_NAMES.get(rule.get('turn_scope', 'any'), '不限轮次')}"
            item = QListWidgetItem(f"{rule['name']}\n{'已启用' if rule['enabled'] else '已停用'} · {scope}\n优先级 {rule['priority']} · {mode}")
            item.setData(Qt.ItemDataRole.UserRole, rule["id"])
            self.rule_list.addItem(item)
            if rule["id"] == selected:
                self.rule_list.setCurrentItem(item)
        self.rule_list.blockSignals(False)
        self.overview.set_rules(visible_rules)

    def _form(self):
        return {"name": self.name_edit.text(), "enabled": self.enabled_check.isChecked(),
                "scope": self.scope_combo.currentData(), "platform": self.platform_combo.currentData(),
                "keywords": self.keyword_input.toPlainText(), "excluded_keywords": self.excluded_edit.toPlainText(),
                "goods_ids": self.goods_edit.toPlainText(), "priority": self.priority_spin.value(),
                "direct_reply": self.direct_check.isChecked(), "reply": self.reply_edit.toPlainText(),
                "match_mode": self.match_combo.currentData(), "turn_scope": self.turn_combo.currentData(),
                "handoff": self.handoff_check.isChecked()}

    @staticmethod
    def _rule_form(rule=None):
        rule = rule or {"name": "", "enabled": False, "platform": "all", "shop_id": "", "keywords": [],
                        "excluded_keywords": [], "goods_ids": [], "priority": 0, "direct_reply": False,
                        "reply": "", "match_mode": "contains", "turn_scope": "any", "handoff": False}
        return {"name": rule["name"], "enabled": rule["enabled"],
                "scope": (rule["platform"], rule["shop_id"]) if rule["shop_id"] else None,
                "platform": rule["platform"], "keywords": "\n".join(rule["keywords"]),
                "excluded_keywords": "\n".join(rule["excluded_keywords"]), "goods_ids": "\n".join(rule["goods_ids"]),
                "priority": rule["priority"], "direct_reply": rule["direct_reply"], "reply": rule["reply"],
                "match_mode": rule.get("match_mode", "contains"),
                "turn_scope": rule.get("turn_scope", "any"),
                "handoff": rule.get("handoff") is True}

    def _stash_draft(self):
        if not self._editor_loaded:
            return
        form = self._form()
        if form == self._base_forms.get(self._current_id):
            self._drafts.pop(self._current_id, None)
            if self._current_id is None:
                self._new_product_origin = None
        else:
            self._drafts[self._current_id] = form

    def _show_form(self, form):
        self.name_edit.setText(form["name"])
        self.enabled_check.setChecked(form["enabled"])
        self.direct_check.setChecked(form["direct_reply"])
        self.handoff_check.setChecked(form.get("handoff") is True)
        self.match_combo.setCurrentIndex(self.match_combo.findData(form.get("match_mode", "contains")))
        self.turn_combo.setCurrentIndex(self.turn_combo.findData(form.get("turn_scope", "any")))
        scope = form["scope"]
        # Python-object QVariant data is compared by contents explicitly.
        index = next((i for i in range(self.scope_combo.count()) if self.scope_combo.itemData(i) == scope), -1)
        if index < 0:
            self.scope_combo.addItem(f"已存店铺（当前未核验） · {scope[1]}", scope)
            index = self.scope_combo.count() - 1
        self.scope_combo.setCurrentIndex(index)
        self.platform_combo.setCurrentIndex(self.platform_combo.findData(form["platform"]))
        for field, key in ((self.keyword_input, "keywords"), (self.excluded_edit, "excluded_keywords"), (self.goods_edit, "goods_ids")):
            field.setPlainText(form[key])
        self.reply_edit.setPlainText(form["reply"])
        self.priority_spin.setValue(form["priority"])
        self._scope_changed()
        self._editor_loaded = True

    def new_rule(self, checked=False):
        self._editor_epoch += 1
        self._stash_draft()
        self.rule_list.blockSignals(True)
        self.rule_list.setCurrentRow(-1)
        self.rule_list.clearSelection()
        self.rule_list.blockSignals(False)
        self._current_id = None
        self._base_forms[None] = self._rule_form()
        self._show_form(self._drafts.get(None, self._base_forms[None]))
        self.toggle_button.setEnabled(False)
        self.delete_button.setEnabled(False)
        self._scope_changed()
        if not self._read_error:
            self.status.setText("已恢复未保存的新规则草稿，请保存后生效。" if None in self._drafts
                                else "正在新增策略；默认停用，保存后才会写入本地。")

    def _selected_rule(self):
        return next((rule for rule in self._rules if rule["id"] == self._current_id), None)

    def _load_selected(self, item, previous=None):
        self._editor_epoch += 1
        self._stash_draft()
        if item is None:
            return
        self._current_id = item.data(Qt.ItemDataRole.UserRole)
        rule = self._selected_rule()
        if rule is None:
            return
        self._base_forms[self._current_id] = self._rule_form(rule)
        self._show_form(self._drafts.get(self._current_id, self._base_forms[self._current_id]))
        self.toggle_button.setText("停用已存规则" if rule["enabled"] else "启用已存规则")
        self.toggle_button.setEnabled(True)
        self.delete_button.setEnabled(True)
        self.status.setText("已恢复本规则未保存草稿，尚未更新实际匹配内容。" if self._current_id in self._drafts
                            else "已读取本规则的已保存内容。")

    def _scope_changed(self):
        # Record transitions as well as the final value: an open picker must
        # not apply a stale selection after the operator switches away and back.
        self._editor_epoch += 1
        scope = self.scope_combo.currentData()
        shop_label = self.scope_combo.currentText()
        self.scope_combo.setToolTip(shop_label)
        self.scope_combo.setAccessibleDescription(shop_label)
        self.platform_combo.setEnabled(scope is None)
        self.goods_picker_button.setEnabled(not self._read_error and scope in self._verified_scopes)
        self.goods_picker_button.setToolTip(
            '策略读取失败，请刷新后重试。' if self._read_error else
            '请先选择已核验的单个店铺。' if scope not in self._verified_scopes else
            '从已核验店铺的知识库选择商品；只更新规则草稿。')
        if scope is not None:
            self.platform_combo.setCurrentIndex(self.platform_combo.findData(scope[0]))
        self.scope_note.setText("全局规则适用于所选平台的所有已核验店铺；不会启用任何店铺的自动回复。" if scope is None
                               else "仅匹配此平台的精确官方店铺 ID；备注名和旧账号不会用于店铺关联。")

    @staticmethod
    def _split_terms(field):
        return split_strategy_terms(field.toPlainText())

    def _product_picker_source(self, scope):
        """Resolve an exact verified platform/shop to one knowledge-store ID."""
        from core.di_container import container
        from core.reception_reply_engine import list_shared_knowledge_sources
        from database.knowledge_service import KnowledgeService
        if not isinstance(scope, tuple) or len(scope) != 2 or scope[0] not in ('douyin', 'pinduoduo'):
            raise ValueError('请先选择已核验的单个店铺')
        sessions = self.native_host.registry.list_sessions()
        if not any(isinstance(row, dict) and row.get('identity_verified') is True
                   and (row.get('platform'), row.get('shop_id')) == scope for row in sessions):
            raise ValueError('店铺身份未核验或已变化')
        sources = list_shared_knowledge_sources()
        matches = [row for row in sources if isinstance(row, dict)
                   and (row.get('platform'), row.get('shop_id')) == scope]
        if len(matches) != 1 or type(matches[0].get('internal_id')) is not int or matches[0]['internal_id'] <= 0:
            raise ValueError('店铺知识库映射无法唯一确认')
        internal_id = matches[0]['internal_id']
        products = container.get(KnowledgeService).list_products_by_shop(internal_id)
        rows, seen = [], set()
        for product in products:
            raw = getattr(product, 'goods_id', None)
            identifier = str(raw).strip() if raw is not None else ''
            if not official_id_present(identifier) or identifier in seen:
                continue
            seen.add(identifier)
            rows.append((identifier, str(getattr(product, 'goods_name', '') or '未命名商品')))
        return internal_id, rows

    def prepare_product_rule(self, scope, internal_id, goods_id, *, request_current=None, verify_product=None):
        """Prepare an unsaved single-product rule after verifying its owner.

        A verified request for the same product can reopen its existing
        draft. Other requests leave the draft in place.
        """
        def request_is_current():
            return request_current is None or request_current() is True

        if self._read_error or self._mutation_in_flight or not self._editor_loaded or not request_is_current():
            return False
        self._stash_draft()
        original = self._editor_scope()
        identifier = str(goods_id).strip() if goods_id is not None else ''
        draft = self._drafts.get(None)
        origin = self._new_product_origin
        resume = bool(draft and origin and origin[:2] == (scope, identifier)
                      and draft['scope'] == scope
                      and identifier in split_strategy_terms(draft['goods_ids'])
                      and verify_product is not None)
        if draft and not resume:
            self.status.setText('已有未保存的新策略草稿，请先处理；原草稿未改动。')
            return False
        if (scope not in self._verified_scopes or type(internal_id) is not int
                or internal_id <= 0 or not official_id_present(identifier)):
            self.status.setText('店铺或商品身份无法确认，请刷新后重试。')
            return False
        try:
            source_id, products = self._product_picker_source(scope)
            verified_id, verified_products = self._product_picker_source(scope)
        except Exception:
            self.status.setText('店铺或商品身份无法确认，请刷新后重试。')
            return False
        if (not self._editor_scope_is_current(original) or not request_is_current() or source_id != internal_id
                or verified_id != source_id
                or sum(1 for product_id, _ in products if product_id == identifier) != 1
                or [(pid, name) for pid, name in products if pid == identifier]
                != [(pid, name) for pid, name in verified_products if pid == identifier]):
            self.status.setText('店铺、商品或编辑内容已变化，原草稿未改动。')
            return False
        if resume:
            try:
                verified = verify_product() is True
            except Exception:
                verified = False
            if (not verified or not self._editor_scope_is_current(original) or not request_is_current()):
                self.status.setText('当前商品无法核验，原策略草稿已保留。')
                return False
            self.new_rule()
            if (not request_is_current() or self._current_id is not None or self._form() != draft):
                return False
            self._new_product_origin = (scope, identifier, verify_product)
            self.content_stack.setCurrentIndex(1)
            self.status.setText('已核验商品并恢复策略草稿，保存后生效。')
            return True
        self.new_rule()
        if (self._read_error or not request_is_current() or self._current_id is not None
                or self._form() != self._base_forms.get(None)):
            self.status.setText('编辑内容已变化，未应用商品范围。')
            return False
        index = next((i for i in range(self.scope_combo.count())
                      if self.scope_combo.itemData(i) == scope), -1)
        if index < 0:
            self.status.setText('店铺身份已变化，请重新选择。')
            return False
        self.scope_combo.setCurrentIndex(index)
        if (self._read_error or not request_is_current() or self._current_id is not None
                or self.scope_combo.currentData() != scope
                or self.goods_edit.toPlainText() or self.name_edit.text()):
            self.status.setText('编辑内容已变化，未应用商品范围。')
            return False
        self.goods_edit.setPlainText(identifier)
        if (self._read_error or not request_is_current() or self._current_id is not None
                or self.scope_combo.currentData() != scope
                or self.goods_edit.toPlainText() != identifier or self.name_edit.text()):
            if (self._current_id is None and self.scope_combo.currentData() != scope
                    and self.goods_edit.toPlainText() == identifier):
                blocker = QSignalBlocker(self.goods_edit)
                self.goods_edit.clear()
                del blocker
            self._stash_draft()
            self.status.setText('编辑内容已变化，草稿已保留，请重新核对。')
            return False
        self._new_product_origin = (scope, identifier, verify_product) if verify_product else None
        self.content_stack.setCurrentIndex(1)
        self.status.setText('已填写店铺和商品范围；策略尚未保存或启用。')
        return True

    def _choose_products(self):
        from ui.strategy_product_picker import StrategyProductPicker
        if self._read_error or self._mutation_in_flight or not self._editor_loaded:
            return
        scope = self.scope_combo.currentData()
        original = self._editor_scope()
        selected = list(dict.fromkeys(self._split_terms(self.goods_edit)))
        try:
            source_id, products = self._product_picker_source(scope)
        except Exception as exc:
            self.status.setText(str(exc) if isinstance(exc, ValueError) else '商品读取失败，请核对店铺后重试。')
            return
        if not self._editor_scope_is_current(original):
            self.status.setText('规则或店铺范围已变化，请重新选择商品。')
            return
        dialog = StrategyProductPicker(products, selected, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dialog.selected_ids()
        manual_ids = dialog.manual_added_ids()
        try:
            latest_id, latest_products = self._product_picker_source(scope)
        except Exception:
            self.status.setText('店铺或商品无法再次核验，原草稿已保留。')
            return
        displayed_products = dict(products)
        current_products = dict(latest_products)
        if (not self._editor_scope_is_current(original) or latest_id != source_id
                or any(not official_id_present(identifier) for identifier in chosen if identifier in manual_ids)
                or any(current_products.get(identifier) != displayed_products.get(identifier)
                       or (identifier not in current_products and identifier not in selected
                           and identifier not in manual_ids)
                       for identifier in chosen)):
            self.status.setText('规则、店铺或商品已变化，原草稿已保留。')
            return
        self.goods_edit.setPlainText('\n'.join(chosen))
        unmatched = set(chosen) - current_products.keys()
        notice = '商品范围已更新到草稿，保存规则后生效。'
        if unmatched:
            notice += f'{len(unmatched)} 项未在本店知识库找到，请保存前核对。'
        if unmatched.intersection(manual_ids):
            notice += '手动 ID 未核验商品归属。'
        self.status.setText(notice)

    def _editor_scope(self):
        return (self._editor_epoch, self._current_id, self._editor_loaded,
                copy.deepcopy(self._list_shop_scope), self.search.text(), self._form())

    def _editor_scope_is_current(self, scope):
        return not self._read_error and self._editor_scope() == scope

    def _require_refresh_after_write(self, message, *, notification_unissued=False):
        # A synchronous service/signal callback can select another rule and
        # edit it. Capture that form before invalidating the stale rule list;
        # refreshing is explicit so we never replace the new editor content.
        self._stash_draft()
        self._read_error = True
        for button in (self.new_button, self.save_button, self.toggle_button, self.delete_button,
                       self.import_button, self.export_button, self.template_button, self.excel_template_button,
                       self.locate_shop_button, self.goods_picker_button):
            button.setEnabled(False)
        self.local_shop_id_edit.setEnabled(False)
        self.goods_picker_button.setToolTip('策略读取失败，请刷新后重试。')
        notice = ("规则可能已变更，本次未发出变更通知；请逐店核对接待状态。"
                  if notification_unissued else "规则变更可能暂停接待，请逐店核对接待状态。")
        self.status.setText(message + " 当前编辑内容及草稿已保留，请刷新规则后核对；" + notice)

    def _show_orphaned_drafts(self):
        """Allow recovery of local drafts whose saved rules no longer exist."""
        snapshots = [{"原规则ID": rule_id, "未保存字段": copy.deepcopy(self._drafts[rule_id])}
                     for rule_id in sorted(self._orphaned_drafts) if rule_id in self._drafts]
        if not snapshots:
            self.orphan_drafts_button.hide()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("已移除规则的未保存草稿")
        dialog.resize(650, 450)
        layout = QVBoxLayout(dialog)
        notice = QLabel("以下草稿仅保存在当前页面内存。请复制需要的内容后新建规则；关闭页面或退出软件会丢失。")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        preview = QPlainTextEdit()
        preview.setReadOnly(True)
        preview.setPlainText(json.dumps(snapshots, ensure_ascii=False, indent=2))
        layout.addWidget(preview)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()
        dialog.deleteLater()

    def save_rule(self, checked=False):
        if self._mutation_in_flight:
            self.status.setText("上一项规则操作仍在处理，请稍后核对。")
            return False
        self._mutation_in_flight = True
        try:
            return self._save_rule(checked)
        finally:
            self._mutation_in_flight = False

    def _save_rule(self, checked=False):
        if self._read_error:
            return False
        self._stash_draft()
        submitted = self._editor_scope()
        submitted_id = self._current_id
        submitted_form = copy.deepcopy(submitted[-1])
        scope = self.scope_combo.currentData()
        if scope is not None and scope not in self._verified_scopes and self.enabled_check.isChecked():
            self.status.setText("该店铺当前没有已核验身份，不能启用；请回接待页核验后刷新，或先停用保存。")
            return False
        rule = {
            "name": self.name_edit.text(), "enabled": self.enabled_check.isChecked(),
            "platform": scope[0] if scope else self.platform_combo.currentData(),
            "shop_id": scope[1] if scope else "", "keywords": self._split_terms(self.keyword_input),
            "excluded_keywords": self._split_terms(self.excluded_edit), "goods_ids": self._split_terms(self.goods_edit),
            "priority": self.priority_spin.value(), "reply": self.reply_edit.toPlainText(),
            "direct_reply": self.direct_check.isChecked(),
            "match_mode": self.match_combo.currentData(), "turn_scope": self.turn_combo.currentData(),
            "handoff": self.handoff_check.isChecked(),
        }
        if self._current_id:
            rule["id"] = self._current_id
        elif self._new_product_origin is not None:
            origin_scope, origin_goods, verify_product = self._new_product_origin
            if scope == origin_scope and origin_goods in rule["goods_ids"]:
                try:
                    valid = verify_product()
                except Exception:
                    valid = False
                if not self._editor_scope_is_current(submitted):
                    self.status.setText("核验期间编辑内容已变化，请重新核对后保存。")
                    return False
                if not valid:
                    self.status.setText("原商品记录已变化或无法核验，草稿已保留。请从最新商品记录重新选择。")
                    return False
        try:
            saved = self.store.save_rule(rule)
        except ReceptionReplyStrategyError as exc:
            if "未确认" in str(exc):
                self._require_refresh_after_write("保存结果未确认，请勿重复提交。", notification_unissued=True)
            else:
                self.status.setText("保存失败：" + str(exc))
            return False
        except Exception:
            self._require_refresh_after_write("保存结果未确认，请勿重复提交。", notification_unissued=True)
            return False
        if not self._editor_scope_is_current(submitted):
            self._stash_draft()
            if (self._current_id != submitted_id and self._drafts.get(submitted_id) == submitted_form):
                self._drafts.pop(submitted_id, None)
            self.rules_changed.emit()
            self._require_refresh_after_write("原规则已写入；操作期间编辑内容或选择已变化。")
            return True
        self._drafts.pop(submitted_id, None)
        if submitted_id is None:
            self._new_product_origin = None
        self._current_id = saved["id"]
        # Keep the submitted raw form as baseline during notifications so a
        # callback editing this very same rule is captured as a new draft.
        self._base_forms[saved["id"]] = copy.deepcopy(submitted_form)
        self._editor_loaded = True
        # Establish the submitted form as the new baseline before a signal
        # can synchronously select or edit another rule.
        post_submit = self._editor_scope()
        self.rules_changed.emit()
        if not self._editor_scope_is_current(post_submit):
            self._require_refresh_after_write("原规则已写入；通知期间编辑内容或选择已变化。")
            return True
        if not self.refresh_rules(select_id=saved["id"], _expected_scope=post_submit,
                                  _write_context="规则已写入"):
            if self.status.text().startswith(("规则已写入；读取列表期间", "规则已写入；列表读取失败且",
                                              "规则已写入，但列表重新读取失败。", "规则已写入；读取店铺范围期间",
                                              "规则已写入，但店铺范围读取失败。")):
                return False
            if self.status.text().startswith("所选目标规则未能唯一核验"):
                self.status.setText("规则已写入；" + self.status.text())
                return False
            self.status.setText("规则已写入，但列表重新读取失败；请修复后刷新核对。" + self.status.text())
            return False
        self.status.setText("规则已写入本地。" + ("已启用匹配。" if saved["enabled"] else "当前停用，不参与匹配。")
                            + "更新规则可能暂停接待，请逐店核对接待状态。"
                            + self._hidden_selected_rule_notice(saved["id"]))
        return True

    def toggle_rule(self, checked=False):
        if self._mutation_in_flight:
            self.status.setText("上一项规则操作仍在处理，请稍后核对。")
            return False
        self._mutation_in_flight = True
        try:
            return self._toggle_rule(checked)
        finally:
            self._mutation_in_flight = False

    def _toggle_rule(self, checked=False):
        rule = self._selected_rule()
        if not rule or self._read_error:
            return False
        self._stash_draft()
        submitted = self._editor_scope()
        scope = (rule["platform"], rule["shop_id"])
        if not rule["enabled"] and rule["shop_id"] and scope not in self._verified_scopes:
            self.status.setText("指定店铺当前未核验，不能启用；请回接待页核验后刷新。")
            return False
        try:
            saved = self.store.set_enabled(rule["id"], not rule["enabled"])
        except ReceptionReplyStrategyError as exc:
            if "未确认" in str(exc):
                self._require_refresh_after_write("启停结果未确认，请勿重复提交。", notification_unissued=True)
            else:
                self.status.setText("启停失败：" + str(exc))
            return False
        except Exception:
            self._require_refresh_after_write("启停结果未确认，请勿重复提交。", notification_unissued=True)
            return False
        if not self._editor_scope_is_current(submitted):
            self._stash_draft()
            if saved["id"] in self._drafts and self._current_id != saved["id"]:
                self._drafts[saved["id"]]["enabled"] = saved["enabled"]
            self._base_forms[saved["id"]] = self._rule_form(saved)
            self.rules_changed.emit()
            self._require_refresh_after_write("原规则启停状态已写入；操作期间编辑内容或选择已变化。")
            return True
        if saved["id"] in self._drafts:
            self._drafts[saved["id"]]["enabled"] = saved["enabled"]
        self._base_forms[saved["id"]] = self._rule_form(saved)
        self.enabled_check.setChecked(saved["enabled"])
        post_submit = self._editor_scope()
        self.rules_changed.emit()
        if not self._editor_scope_is_current(post_submit):
            self._require_refresh_after_write("原规则启停状态已写入；通知期间编辑内容或选择已变化。")
            return True
        if not self.refresh_rules(select_id=saved["id"], _expected_scope=post_submit,
                                  _write_context="规则启停状态已写入"):
            if self.status.text().startswith(("规则启停状态已写入；读取列表期间", "规则启停状态已写入；列表读取失败且",
                                              "规则启停状态已写入，但列表重新读取失败。", "规则启停状态已写入；读取店铺范围期间",
                                              "规则启停状态已写入，但店铺范围读取失败。")):
                return False
            if self.status.text().startswith("所选目标规则未能唯一核验"):
                self.status.setText("规则启停状态已写入；" + self.status.text())
                return False
            self.status.setText("规则启停状态已写入，但列表重新读取失败；请修复后刷新核对。" + self.status.text())
            return False
        self.status.setText(("已启用规则。" if saved["enabled"] else "已停用规则。")
                            + "更新规则可能暂停接待，请逐店核对接待状态。"
                            + ("其他未保存编辑仍保留，尚未生效。" if saved["id"] in self._drafts else "")
                            + self._hidden_selected_rule_notice(saved["id"]))
        return True

    def delete_rule(self, checked=False):
        if self._mutation_in_flight:
            self.status.setText("上一项规则操作仍在处理，请稍后核对。")
            return False
        self._mutation_in_flight = True
        try:
            return self._delete_rule(checked)
        finally:
            self._mutation_in_flight = False

    def _delete_rule(self, checked=False):
        rule = self._selected_rule()
        if not rule or self._read_error:
            return False
        if sum(1 for item in self._rules if item.get("id") == rule.get("id")) != 1:
            self.status.setText("规则标识重复，无法确定删除目标；请刷新后核对。")
            return False
        self._stash_draft()
        target = copy.deepcopy(rule)
        submitted = self._editor_scope()
        answer = QMessageBox.question(self, "删除回复规则", f"确定删除规则“{target['name']}”？此操作仅删除本地规则，同时放弃该规则的未保存草稿。",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return False
        if not self._editor_scope_is_current(submitted):
            self._stash_draft()
            self.status.setText("规则或编辑内容已变化，未删除；当前草稿仍保留。")
            return False
        try:
            current = [item for item in self.store.list_rules() if item.get("id") == target["id"]]
        except Exception:
            self.status.setText("无法重新核对规则，未删除；当前草稿仍保留。")
            return False
        if not self._editor_scope_is_current(submitted) or len(current) != 1 or current[0] != target:
            self._stash_draft()
            self.status.setText("规则或编辑内容已变化，未删除；请刷新核对，当前草稿仍保留。")
            return False
        try:
            self.store.delete_rule(target["id"])
        except ReceptionReplyStrategyError as exc:
            if "未确认" in str(exc):
                self._require_refresh_after_write("删除结果未确认，请勿重复提交。", notification_unissued=True)
            else:
                self.status.setText("删除失败：" + str(exc))
            return False
        except Exception:
            self._require_refresh_after_write("删除结果未确认，请勿重复提交。", notification_unissued=True)
            return False
        if not self._editor_scope_is_current(submitted):
            self._stash_draft()
            if (self._current_id != target["id"]
                    and self._drafts.get(target["id"]) == submitted[-1]):
                self._drafts.pop(target["id"], None)
            self.rules_changed.emit()
            self._require_refresh_after_write("原规则已删除；操作期间编辑内容或选择已变化。")
            return True
        self.rules_changed.emit()
        if not self._editor_scope_is_current(submitted):
            self._require_refresh_after_write("原规则已删除；通知期间编辑内容或选择已变化。")
            return True
        self._drafts.pop(target["id"], None)
        self._base_forms.pop(target["id"], None)
        self._editor_loaded = False
        self._current_id = None
        if not self.refresh_rules():
            self.status.setText("规则已删除，但列表重新读取失败；请修复后刷新核对。" + self.status.text())
            return False
        self.status.setText("规则及本条未保存草稿已删除；其他规则草稿仍保留。更新规则可能暂停接待，请逐店核对接待状态。")
        return True
