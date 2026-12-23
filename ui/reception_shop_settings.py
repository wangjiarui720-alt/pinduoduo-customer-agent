"""AI preferences for verified shops owned by the existing reception host."""
from __future__ import annotations

import copy
from html import escape

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6 import sip
from PyQt6.QtWidgets import (QBoxLayout, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                            QPlainTextEdit, QPushButton, QVBoxLayout, QScrollArea, QWidget,
                            QLayout)

from core.reception_shop_settings import (DEFAULT_SETTINGS, REPLY_STYLES, LEGACY_REPLY_STYLES,
    ReceptionShopSettingsError, ReceptionShopSettingsStore, _scope)
from ui.shop_knowledge_binding import KNOWLEDGE_SHOP_PLATFORMS, ensure_shop_knowledge


_RECEPTION_BINDING_FIELDS = ("session_id", "platform", "shop_id", "user_id", "identity_verified",
                             "verified_at", "created_at", "browser_engine", "profile_dir", "cache_dir",
                             "legacy_account")


def _context_allowed(guard):
    if guard is None:
        return True
    try:
        return callable(guard) and guard() is True
    except Exception:
        return False


class ReceptionShopSettingsUI(QFrame):
    changed = pyqtSignal(str, str)  # platform, official shop ID (never session UUID)
    knowledge_source_requested = pyqtSignal(object)
    shop_products_requested = pyqtSignal(object)
    shop_reception_requested = pyqtSignal(str, object)
    shop_candidates_requested = pyqtSignal(object, object)

    def __init__(self, native_host, parent=None, store=None, knowledge_source_loader=None):
        super().__init__(parent)
        if native_host is None:
            raise ValueError("native_host_required")
        self.native_host = native_host
        self.store = store if store is not None else ReceptionShopSettingsStore(
            native_host.registry.path.parent / "reception_shop_settings.json")
        self._selected_scope = None
        self._drafts, self._saved = {}, {}
        self._conflicts = set()
        self._unverified_writes = set()
        self._selection_epoch = 0
        self._sessions_refresh_revision = 0
        self._knowledge_sources_revision = 0
        # Ordinary modal wizards retain their widgets, including invalid or
        # unfinished input, until saved or explicitly discarded. Embedded
        # wizards have their own lifetime and are intentionally separate.
        self._modal_wizard_drafts = {}
        self._modal_wizard_active = None
        self._settings_write_in_flight = False
        self._loading = False
        self._load_failed = False
        self._service_profile = None
        if knowledge_source_loader is None:
            from core.reception_reply_engine import list_shared_knowledge_sources
            knowledge_source_loader = list_shared_knowledge_sources
        self._knowledge_source_loader = knowledge_source_loader
        self._knowledge_sources, self._knowledge_sources_failed = [], False
        self._creating_shop_knowledge = False
        self.setObjectName("店铺AI配置")
        self.setStyleSheet("""
            QFrame#店铺AI配置 { background:#F3F7FC; color:#142235; }
            QFrame#shop-settings-footer { background:#FFFFFF; border-top:1px solid #DCE4EF; }
            QPlainTextEdit,QLineEdit,QComboBox { background:white; border:1px solid #DCE4EF; border-radius:5px; padding:7px; }
            QPushButton { padding:7px 14px; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.settings_scroll = QScrollArea(self)
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("shop-settings-content")
        content.setStyleSheet("QWidget#shop-settings-content { background:#F3F7FC; }")
        self.settings_scroll.setWidget(content)
        outer.addWidget(self.settings_scroll)
        root = QVBoxLayout(content)
        root.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        from ui.reception_visual import apply_reception_palette
        apply_reception_palette(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        title = QLabel("店铺 AI 配置")
        title.setStyleSheet("font-size:16px;font-weight:600;color:#142235")
        root.addWidget(title)
        note = QLabel("仅编辑已核验官方店铺的本地配置；保存不会启用自动回复。未保存草稿按店铺暂存在此页，关闭本页或退出软件前请保存或复制。")
        note.setWordWrap(True)
        root.addWidget(note)
        row = self._shop_toolbar = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        shop_actions = self._shop_actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.shop_combo = QComboBox()
        self.shop_combo.setAccessibleName("要编辑配置的店铺")
        self.shop_combo.setMinimumContentsLength(12)
        self.shop_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.shop_combo.currentIndexChanged.connect(self._selection_changed)
        row.addWidget(self.shop_combo, 1)
        self.current_button = QPushButton("定位当前接待店铺")
        self.current_button.clicked.connect(self.select_current_shop)
        shop_actions.addWidget(self.current_button)
        self.refresh_button = QPushButton("刷新已核验店铺")
        self.refresh_button.clicked.connect(self.refresh_sessions)
        shop_actions.addWidget(self.refresh_button)
        shop_actions.addStretch(1)
        row.addLayout(shop_actions)
        root.addLayout(row)
        self.scope_label = QLabel("尚未选择已核验官方店铺")
        self.scope_label.setTextFormat(Qt.TextFormat.PlainText)
        self.scope_label.setWordWrap(True)
        self._scope_actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._scope_actions.addWidget(self.scope_label, 1)
        self.open_reception_button = QPushButton("打开本店接待")
        self.open_reception_button.setToolTip("打开所选店铺的接待页面。若本店绑定了多个客服账号，请先选择账号。")
        self.open_reception_button.clicked.connect(self.request_shop_reception)
        self._scope_actions.addWidget(self.open_reception_button, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.open_candidates_button = QPushButton("本店学习候选")
        self.open_candidates_button.setToolTip("按平台和店铺编号查看本店聊天记录中的学习候选。")
        self.open_candidates_button.clicked.connect(self.request_shop_candidates)
        self._scope_actions.addWidget(self.open_candidates_button, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(self._scope_actions)
        self.setup_button = QPushButton("店铺信息助手 · 六步设置")
        self.setup_button.clicked.connect(self.open_setup_wizard)
        root.addWidget(self.setup_button)
        self.discard_setup_button = QPushButton("放弃本店六步设置草稿")
        self.discard_setup_button.clicked.connect(self._discard_modal_wizard_draft)
        self.discard_setup_button.hide()
        root.addWidget(self.discard_setup_button)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.knowledge_source_combo = QComboBox()
        self.knowledge_source_combo.setAccessibleName("共享知识来源")
        self.knowledge_source_combo.setMinimumContentsLength(12)
        self.knowledge_source_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.knowledge_source_combo.addItem("使用本店知识（原数据库）", None)
        self.knowledge_source_combo.currentIndexChanged.connect(self._edited)
        form.addRow("共享知识来源", self.knowledge_source_combo)
        self.knowledge_source_note = QLabel("直接读取多多智能客服原数据库；选择来源后复用通用客服知识，商品专属内容仍须匹配当前商品。")
        self.knowledge_source_note.setWordWrap(True)
        form.addRow("", self.knowledge_source_note)
        self.saved_source_label = QLabel()
        self.saved_source_label.setTextFormat(Qt.TextFormat.PlainText)
        self.saved_source_label.setWordWrap(True)
        form.addRow("", self.saved_source_label)
        self.open_source_button = QPushButton("打开来源案例库")
        self.open_source_button.clicked.connect(self.open_saved_knowledge_source)
        self.open_products_button = QPushButton("打开本店产品知识")
        self.open_products_button.setToolTip("按已核验店铺编号打开本店的产品知识库。")
        self.open_products_button.setAccessibleDescription(self.open_products_button.toolTip())
        self.open_products_button.clicked.connect(self.open_shop_products)
        self.create_knowledge_button = QPushButton("创建本店知识库")
        self.create_knowledge_button.clicked.connect(self.create_shop_knowledge)
        self.create_knowledge_button.hide()
        source_actions = self._source_actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        source_actions.addWidget(self.open_source_button)
        source_actions.addWidget(self.open_products_button)
        source_actions.addWidget(self.create_knowledge_button)
        source_actions.addStretch(1)
        form.addRow("", source_actions)
        self.product_knowledge_status = QLabel()
        self.product_knowledge_status.setTextFormat(Qt.TextFormat.PlainText)
        self.product_knowledge_status.setWordWrap(True)
        self.product_knowledge_status.hide()
        form.addRow("", self.product_knowledge_status)
        self.knowledge_source_combo.currentIndexChanged.connect(self._update_source_note)
        self.instructions_edit = QPlainTextEdit()
        self.instructions_edit.setMinimumHeight(96)
        self.instructions_edit.setPlaceholderText("商家对回复方式的要求；最多6000字。不要填写凭据。")
        form.addRow("商家指令", self.instructions_edit)
        self.knowledge_edit = QPlainTextEdit()
        self.knowledge_edit.setMinimumHeight(96)
        self.knowledge_edit.setPlaceholderText("只填写本店已核实的商品、发货或售后事实；未知请留空，最多6000字。")
        form.addRow("已核实店铺事实", self.knowledge_edit)
        self.style_combo = QComboBox()
        self.style_combo.addItems(REPLY_STYLES)
        form.addRow("回复风格", self.style_combo)
        self.prefix_edit = QLineEdit()
        self.prefix_edit.setMaxLength(80)
        self.prefix_edit.setPlaceholderText("填在回复开头，可留空，最多 80 字")
        self.prefix_edit.setAccessibleName("回复前缀")
        self.prefix_edit.setAccessibleDescription(self.prefix_edit.placeholderText())
        form.addRow("回复前缀", self.prefix_edit)
        root.addLayout(form, 1)
        actions = QVBoxLayout()
        self.save_button = QPushButton("保存本店配置")
        self.save_button.setMinimumHeight(32)
        self.save_button.clicked.connect(self.save_settings)
        self.copy_basic_button = QPushButton("复制基础配置到其他店铺")
        self.copy_basic_button.clicked.connect(self.open_basic_copy_dialog)
        actions.addWidget(self.copy_basic_button)
        self.restore_reply_defaults_button = QPushButton("填入默认回复配置")
        self.restore_reply_defaults_button.setToolTip("预览默认指令、知识补充、回复风格和前缀。点击保存后生效。")
        self.restore_reply_defaults_button.clicked.connect(self._stage_reply_defaults)
        actions.addWidget(self.restore_reply_defaults_button)
        self.discard_button = QPushButton("放弃本店草稿并重读")
        self.discard_button.clicked.connect(self._confirm_discard_current_draft)
        self.discard_button.setVisible(False)
        actions.addWidget(self.discard_button)
        root.addLayout(actions)
        copy_note = QLabel("下方“复制偏好”仅复制已保存的商家指令、风格和前缀，保留目标店铺的知识及物流售后政策。上方“复制基础配置”用于覆盖六步设置。")
        copy_note.setWordWrap(True)
        root.addWidget(copy_note)
        copies = QVBoxLayout()
        self.target_combo = QComboBox()
        self.target_combo.setAccessibleName("复制偏好的目标店铺")
        self.target_combo.setMinimumContentsLength(12)
        self.target_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.target_combo.currentIndexChanged.connect(self._update_enabled)
        for combo in (self.shop_combo, self.knowledge_source_combo, self.target_combo):
            combo.currentTextChanged.connect(
                lambda label, field=combo: field.setToolTip(f"<qt>{escape(label)}</qt>" if label else "")
            )
        copies.addWidget(self.target_combo, 1)
        self.copy_button = QPushButton("复制偏好到所选店铺")
        self.copy_button.clicked.connect(self.copy_preferences)
        copies.addWidget(self.copy_button)
        root.addLayout(copies)
        self.status_label = QLabel("")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName("本店配置操作状态")
        footer_bar = QFrame(self)
        footer_bar.setObjectName("shop-settings-footer")
        footer = self._footer_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, footer_bar)
        footer.setContentsMargins(24, 6, 24, 12)
        footer.addWidget(self.status_label)
        footer.setStretch(0, 1)
        footer.addWidget(self.save_button, alignment=Qt.AlignmentFlag.AlignRight)
        outer.addWidget(footer_bar)
        for editor in (self.instructions_edit, self.knowledge_edit):
            editor.textChanged.connect(self._edited)
        self.style_combo.currentIndexChanged.connect(self._edited)
        self.prefix_edit.textChanged.connect(self._edited)
        self.refresh_sessions()
        if getattr(native_host, "current_session_id", ""):
            self.select_current_shop()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        for name, breakpoint in (("_shop_toolbar", 600), ("_shop_actions", 400), ("_scope_actions", 600),
                                 ("_source_actions", 440), ("_footer_layout", 520)):
            layout = getattr(self, name, None)
            direction = (QBoxLayout.Direction.TopToBottom if width < breakpoint
                         else QBoxLayout.Direction.LeftToRight)
            if layout is not None and layout.direction() != direction:
                layout.setDirection(direction)
                if name == "_footer_layout":
                    # In a vertical footer Qt can compress the wrapping label
                    # below one line when it occupies the stretch slot.
                    stacked = direction == QBoxLayout.Direction.TopToBottom
                    layout.setStretch(0, 0 if stacked else 1)
                    self.status_label.setMinimumHeight(
                        self.status_label.fontMetrics().lineSpacing() if stacked else 0
                    )
                    layout.parentWidget().setMinimumHeight(layout.minimumSize().height() if stacked else 0)

    @property
    def registry(self):
        return self.native_host.registry

    def _verified_sessions(self):
        if getattr(self.native_host, "_disposed", False) or getattr(self.native_host, "_host_lock_failed", False):
            return []
        sessions = []
        for session in self.registry.list_sessions():
            if session.get("identity_verified") is not True:
                continue
            try:
                _scope(session.get("platform"), session.get("shop_id"))
                if not isinstance(session.get("user_id"), str) or not session["user_id"]:
                    continue
            except ReceptionShopSettingsError:
                continue
            sessions.append(session)
        return sessions

    def _verified_scopes(self):
        return {(session["platform"], session["shop_id"]) for session in self._verified_sessions()}

    def _shop_selection_guard(self, scope):
        epoch, revision = self._selection_epoch, self._sessions_refresh_revision
        host, registry = self.native_host, self.registry

        def selection_is_current():
            return (not sip.isdeleted(self) and self._selection_epoch == epoch
                    and self._sessions_refresh_revision == revision and self.native_host is host
                    and self.registry is registry and self._selected_scope == scope
                    and self.shop_combo.currentData() == scope and not self._loading
                    and not self._settings_write_in_flight and not getattr(host, "_disposed", False)
                    and not getattr(host, "_host_lock_failed", False))

        return selection_is_current

    def prepare_reference_return(self, scope):
        if scope is None or not _context_allowed(self._shop_selection_guard(scope)):
            return None
        return scope, self.settings_scroll.verticalScrollBar().value(), self.shop_combo.currentText()

    def restore_reference_return(self, location, *, request_current):
        scope, scroll_value, _ = location
        if (not _context_allowed(request_current) or sip.isdeleted(self)
                or not _context_allowed(self._shop_selection_guard(scope))):
            return False

        epoch = self._selection_epoch
        if (self.refresh_sessions(scope_guard=request_current) is not True or not _context_allowed(request_current)
                or sip.isdeleted(self) or self._selection_epoch != epoch + 1):
            return False
        if self._selected_scope is None:
            self.status_label.setText("原配置店铺的身份待核对，已保留原店铺草稿。")
            return False
        if self._load_failed or not _context_allowed(self._shop_selection_guard(scope)):
            return False
        self.settings_scroll.verticalScrollBar().setValue(scroll_value)
        return True

    def reveal_knowledge_setup(self):
        if self._selected_scope is None:
            target = self.shop_combo
        elif self.create_knowledge_button.isVisible() and self.create_knowledge_button.isEnabled():
            target = self.create_knowledge_button
        elif self.open_products_button.isVisible() and self.open_products_button.isEnabled():
            target = self.open_products_button
        else:
            target = self.saved_source_label
        self.settings_scroll.ensureWidgetVisible(target, 0, 12)

    def request_shop_candidates(self):
        scope = self._selected_scope
        if scope is None or self._loading or self._settings_write_in_flight:
            return
        selection_is_current = self._shop_selection_guard(scope)

        def target_is_current():
            return selection_is_current() and scope in self._verified_scopes() and selection_is_current()

        if _context_allowed(target_is_current):
            self.shop_candidates_requested.emit(scope, target_is_current)
        elif _context_allowed(selection_is_current):
            self.status_label.setText("本店身份待核验，请刷新店铺后再查看学习候选。")

    def request_shop_reception(self):
        scope = self._selected_scope
        if scope is None or self._loading or self._settings_write_in_flight:
            return
        host, registry = self.native_host, self.registry
        selection_is_current = self._shop_selection_guard(scope)
        try:
            sessions = [copy.deepcopy(session) for session in self._verified_sessions()
                        if (session["platform"], session["shop_id"]) == scope
                        and isinstance(session.get("session_id"), str) and session["session_id"]]
        except Exception:
            sessions = []
        if not _context_allowed(selection_is_current):
            return
        if not sessions:
            self.status_label.setText("未读到本店已核验的接待账号，请刷新店铺后重试。")
            return
        selected = sessions[0] if len(sessions) == 1 else self._choose_reception_account(sessions)
        if selected is None:
            return
        sid = selected["session_id"]
        binding = tuple(selected.get(key) for key in _RECEPTION_BINDING_FIELDS)

        def target_is_current():
            if not selection_is_current() or sid in getattr(host, "_deleting_sessions", ()):
                return False
            fresh = registry.get(sid)
            return (isinstance(fresh, dict) and tuple(fresh.get(key) for key in _RECEPTION_BINDING_FIELDS) == binding
                    and selection_is_current())

        if _context_allowed(target_is_current):
            self.shop_reception_requested.emit(sid, target_is_current)
        elif _context_allowed(selection_is_current):
            self.status_label.setText("本店接待账号已变化，请刷新店铺后再打开。")

    def _choose_reception_account(self, sessions):
        menu = QMenu(self)
        actions = {}
        for session in sessions:
            name = str(session.get("display_name") or "").replace("&", "&&").strip()
            operator = session["user_id"].replace("&", "&&")
            label = f"{name} · 客服 {operator}" if name else f"客服 {operator}"
            actions[menu.addAction(label)] = session
        try:
            anchor = self.open_reception_button.mapToGlobal(self.open_reception_button.rect().bottomLeft())
            return actions.get(menu.exec(anchor))
        finally:
            if not sip.isdeleted(menu):
                menu.deleteLater()

    @staticmethod
    def _scope_index(combo, scope):
        # QVariant stores tuples as Python objects: findData may compare their
        # identity rather than their contents across newly loaded registry rows.
        return next((index for index in range(combo.count())
                     if combo.itemData(index) == scope), -1)

    def _fields(self):
        result = {"instructions": self.instructions_edit.toPlainText(), "knowledge_context": self.knowledge_edit.toPlainText(),
                "reply_style": self.style_combo.currentText(), "reply_prefix": self.prefix_edit.text()}
        source = self.knowledge_source_combo.currentData()
        if source is not None or "knowledge_source" in self._saved.get(self._selected_scope, {}):
            result["knowledge_source"] = copy.deepcopy(source)
        if self._service_profile is not None:
            result["service_profile"] = copy.deepcopy(self._service_profile)
        return result

    def _select_knowledge_source(self, source):
        combo = self.knowledge_source_combo
        index = next((i for i in range(combo.count()) if combo.itemData(i) == source), -1)
        if index < 0:
            combo.addItem("已保存的知识来源暂不可用，请刷新或重新选择", copy.deepcopy(source))
            index = combo.count() - 1
        combo.setCurrentIndex(index)
        self._update_source_note()

    def _update_source_note(self, *_):
        source_label = self.knowledge_source_combo.currentText()
        self.knowledge_source_combo.setToolTip(f"<qt>{escape(source_label)}</qt>" if source_label else "")
        self._update_saved_source()
        if self._knowledge_sources_failed:
            self.knowledge_source_note.setText("原数据库知识来源暂未读到；已保存的选择和草稿保留。请刷新后选择，或改为使用本店知识。")
            return
        source = self.knowledge_source_combo.currentData()
        if source is not None:
            self.knowledge_source_note.setText("直接引用原数据库所选店铺的通用客服知识，不复制数据；商品专属知识仍须匹配当前商品。"
                if source in self._knowledge_sources else "已保存的知识来源暂未找到，请刷新或重新选择；不会自动改用其他店铺。")
        else:
            scope = self._selected_scope
            matches = self._own_knowledge_sources(scope)
            if scope is None:
                note = "请先选择已核验的店铺，再查看对应的知识来源。"
            elif not matches:
                note = "也可从上方选择已收录店铺，引用其通用客服知识。"
            elif len(matches) > 1:
                note = "原数据库有多条本店记录，需核对店铺归属后才能使用本店知识。"
            else:
                note = "直接读取多多智能客服原数据库中的本店知识。"
            self.knowledge_source_note.setText(note)

    def _saved_knowledge_reference(self):
        scope = self._selected_scope
        if (scope not in self._saved or self._load_failed or scope in self._conflicts
                or self._knowledge_sources_failed):
            return None
        requested = self._saved[scope].get("knowledge_source")
        if requested is not None:
            return requested if requested in self._knowledge_sources else None
        matches = self._own_knowledge_sources(scope)
        return matches[0] if len(matches) == 1 else None

    def _own_knowledge_sources(self, scope):
        return [reference for reference in self._knowledge_sources
                if (reference["channel_name"], reference["official_shop_id"]) == scope]

    def _shop_products_reference(self):
        scope = self._selected_scope
        if scope is None or self._knowledge_sources_failed:
            return None
        matches = self._own_knowledge_sources(scope)
        return matches[0] if len(matches) == 1 else None

    def _shop_knowledge_missing(self, scope):
        return (scope in self._saved and not self._load_failed and scope not in self._conflicts
                and not self._knowledge_sources_failed and scope[0] in KNOWLEDGE_SHOP_PLATFORMS
                and not self._own_knowledge_sources(scope))

    def _set_product_knowledge_status(self, text):
        self.product_knowledge_status.setText(text)
        self.product_knowledge_status.setVisible(bool(text))

    def _update_saved_source(self):
        scope = self._selected_scope
        reference = self._saved_knowledge_reference()
        saved_source = self._saved.get(scope, {}).get("knowledge_source")
        can_create = self._shop_knowledge_missing(scope)
        own_sources = self._own_knowledge_sources(scope)
        if not scope:
            text = "选择已核验店铺后查看知识来源。"
        elif reference is not None:
            index = self._scope_index(self.knowledge_source_combo, reference)
            label = "本店知识来源" if saved_source is None else "已保存共享来源"
            text = f"{label} · {self.knowledge_source_combo.itemText(index)}"
        elif (self._knowledge_sources_failed or self._load_failed or scope in self._conflicts
              or saved_source is not None):
            text = "已保存知识来源待核验，请刷新店铺和来源。"
        elif can_create:
            text = "本店尚无知识库。点击「创建本店知识库」会建立空库，随后可录入本店的商品和客服知识。"
        elif len(own_sources) > 1:
            text = "原数据库有多条本店记录，请先核对店铺归属。"
        else:
            text = "本店知识待关联，请核对原库店铺。"
        if scope in self._saved and self.knowledge_source_combo.currentData() != saved_source:
            text += "（当前选择待保存）"
        self.saved_source_label.setText(text)
        product_status = ""
        if saved_source is not None:
            if self._knowledge_sources_failed:
                product_status = "本店产品知识库待核验，请刷新店铺和来源。"
            elif len(own_sources) > 1:
                product_status = "原库有多条本店记录，请核对后打开产品知识库。"
            elif can_create:
                product_status = "本店产品知识库尚未建立。点击「创建本店知识库」后，可录入本店商品知识。案例继续使用已保存的共享来源。"
            elif len(own_sources) == 1:
                product_status = "本店产品知识库已关联。商品录入保存到当前店铺，案例仍使用已保存的共享来源。"
        self._set_product_knowledge_status(product_status)
        self.open_source_button.setVisible(saved_source is not None or not can_create)
        can_open_source = reference is not None and not self._loading
        self.open_source_button.setEnabled(can_open_source)
        source_hint = "打开已核验的案例知识来源。" if can_open_source else text
        self.open_source_button.setToolTip(source_hint)
        self.open_source_button.setAccessibleDescription(source_hint)
        self.open_products_button.setVisible(not can_create)
        can_open_products = self._shop_products_reference() is not None and not self._loading
        self.open_products_button.setEnabled(can_open_products)
        if can_open_products:
            products_hint = "按已核验店铺编号打开本店的产品知识库。"
        elif self._loading:
            products_hint = "正在读取店铺和知识来源，请稍候。"
        else:
            products_hint = product_status or text
        self.open_products_button.setToolTip(products_hint)
        self.open_products_button.setAccessibleDescription(products_hint)
        self.create_knowledge_button.setVisible(can_create)
        self.create_knowledge_button.setEnabled(can_create and not self._loading and not self._creating_shop_knowledge)
        if self._creating_shop_knowledge:
            create_hint = "正在创建本店知识库并核对店铺归属，请稍候。"
        elif self._loading:
            create_hint = "正在读取店铺和知识来源，请稍候。"
        else:
            create_hint = "按当前已核验的官方店铺编号建立空知识库，随后可录入本店商品知识。"
        self.create_knowledge_button.setToolTip(create_hint)
        self.create_knowledge_button.setAccessibleDescription(create_hint)

    def _saved_knowledge_route(self, *, product=False):
        reference = self._shop_products_reference() if product else self._saved_knowledge_reference()
        if reference is None or self._loading:
            return None
        target = (reference["internal_shop_id"], reference["channel_name"], reference["official_shop_id"])
        return self._selection_epoch, self._knowledge_sources_revision, self._selected_scope, target

    def knowledge_source_route_is_current(self, request, *, product=False):
        return (request is not None and not sip.isdeleted(self)
                and request == self._saved_knowledge_route(product=product))

    def verify_saved_knowledge_route(self, request, *, product=False):
        """Recheck the verified store and the saved sharing preference for cases."""
        if not self.knowledge_source_route_is_current(request, product=product):
            return False
        scope = request[2]
        try:
            if product:
                confirmed = scope in self._verified_scopes()
            else:
                persisted = self.store.get(*scope) or DEFAULT_SETTINGS
                confirmed = (scope in self._verified_scopes()
                             and persisted.get("knowledge_source") == self._saved.get(scope, {}).get("knowledge_source"))
        except Exception:
            confirmed = False
        if not self.knowledge_source_route_is_current(request, product=product):
            return False
        if not confirmed:
            if product:
                notice = "当前店铺身份待核验，请刷新店铺后重试。"
                self.status_label.setText(notice)
                button = self.open_products_button
            else:
                notice = "已保存知识来源待核验，请刷新店铺和来源。"
                self.saved_source_label.setText(notice)
                button = self.open_source_button
            button.setEnabled(False)
            button.setToolTip(notice)
            button.setAccessibleDescription(notice)
        return confirmed

    def open_saved_knowledge_source(self):
        request = self._saved_knowledge_route()
        if self.verify_saved_knowledge_route(request):
            self.knowledge_source_requested.emit(request)

    def open_shop_products(self):
        request = self._saved_knowledge_route(product=True)
        if self.verify_saved_knowledge_route(request, product=True):
            self.shop_products_requested.emit(request)

    def create_shop_knowledge(self):
        scope = self._selected_scope
        if self._creating_shop_knowledge or self._loading or not self._shop_knowledge_missing(scope):
            return False
        epoch, revision = self._selection_epoch, self._sessions_refresh_revision
        registry, host = self.registry, self.native_host
        store = self.store
        saved_source = copy.deepcopy(self._saved[scope].get("knowledge_source"))
        source_revision = self._knowledge_sources_revision
        message = None

        def selected():
            return (not sip.isdeleted(self) and self._selection_epoch == epoch
                    and self._sessions_refresh_revision == revision and self.native_host is host and self.registry is registry
                    and self.store is store
                    and self.shop_combo.currentData() == scope and self._selected_scope == scope
                    and not self._load_failed and scope not in self._conflicts
                    and not getattr(host, "_disposed", False) and not getattr(host, "_host_lock_failed", False))

        def verified(record):
            return (record.get("identity_verified") is True
                    and (record.get("platform"), record.get("shop_id")) == scope
                    and record.get("session_id") not in getattr(host, "_deleting_sessions", ())
                    and getattr(host, "account_states", {}).get(record.get("session_id")) == "verified")

        move_focus = self.create_knowledge_button.hasFocus()
        self._creating_shop_knowledge = True
        self._update_saved_source()
        try:
            record = next((item for item in self._verified_sessions() if verified(item)), None)
            if record is None or not selected():
                message = "请先在接待页核验本店登录，再建立知识库。"
                return False
            sid = record["session_id"]
            fields = ("user_id", "verified_at", "display_name")
            binding = tuple(record.get(key) for key in fields)

            def live_binding():
                if not selected():
                    return False
                current = registry.get(sid) or {}
                return (current.get("session_id") == sid and verified(current)
                        and tuple(current.get(key) for key in fields) == binding and selected())

            def may_write():
                return (self._knowledge_sources_revision == source_revision and live_binding()
                        and self._knowledge_sources_revision == source_revision)

            persisted = store.get(*scope) or DEFAULT_SETTINGS
            if not selected():
                return False
            if persisted.get("knowledge_source") != saved_source:
                message = "已保存的知识来源已变化，请刷新后核对。"
                return False
            shop_id, created = ensure_shop_knowledge(*scope, record["display_name"], scope_current=may_write)
            if not live_binding():
                return False
            refreshed = self.refresh_knowledge_sources()
            if not selected():
                return False
            matches = self._own_knowledge_sources(scope)
            if (not refreshed or self._knowledge_sources_revision != source_revision + 1
                    or len(matches) != 1 or matches[0]["internal_shop_id"] != shop_id):
                message = "本店知识库暂未通过原库回读，请刷新后核对。"
                return False
            if not live_binding():
                return False
            message = ("已建立本店知识库，可打开本店产品知识。" if created
                       else "已找到本店原有知识库，可打开本店产品知识。")
            if move_focus and self.open_products_button.isVisible() and self.open_products_button.isEnabled():
                self.open_products_button.setFocus()
            return True
        except Exception:
            message = "本店知识库未能核验，请刷新已核验店铺后再试。"
            return False
        finally:
            self._creating_shop_knowledge = False
            if not sip.isdeleted(self):
                self._update_saved_source()
                if message and selected():
                    self._set_product_knowledge_status(message)

    def refresh_knowledge_sources(self):
        self._knowledge_sources_revision += 1
        revision = self._knowledge_sources_revision
        combo = self.knowledge_source_combo
        references, labels = [], []
        failed = False
        try:
            records = self._knowledge_source_loader()
            if type(records) is not list:
                raise ValueError("invalid_knowledge_sources")
            seen = set()
            for row in records:
                if (type(row) is not dict or type(row.get("internal_id")) is not int or row["internal_id"] <= 0
                        or not all(type(row.get(k)) is str and row[k].strip() for k in ("platform", "shop_id", "display_name"))):
                    raise ValueError("invalid_knowledge_source")
                reference = {"internal_shop_id": row["internal_id"], "channel_name": row["platform"],
                             "official_shop_id": row["shop_id"]}
                key = (row["internal_id"], row["platform"], row["shop_id"])
                if key in seen:
                    continue
                seen.add(key)
                references.append(reference)
                labels.append(f"{row['platform']} · {row['display_name']} · {row['shop_id']}")
        except Exception:
            failed = True
        if (sip.isdeleted(self) or sip.isdeleted(combo)
                or revision != self._knowledge_sources_revision):
            return False
        # A loader may re-enter the UI. Preserve the most recent choice, not
        # the one present when the read started.
        previous = combo.currentData()
        self._knowledge_sources_failed = failed
        self._knowledge_sources = references
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem("使用本店知识（原数据库）", None)
            for label, reference in zip(labels, references):
                combo.addItem(label, reference)
            self._select_knowledge_source(previous)
        finally:
            combo.blockSignals(False)
        return not self._knowledge_sources_failed

    def _stash(self):
        if self._selected_scope is not None and not self._loading and not self._load_failed:
            self._drafts[self._selected_scope] = self._fields()

    def _dirty(self, scope):
        return scope in self._drafts and self._drafts[scope] != self._saved.get(scope, DEFAULT_SETTINGS)

    def _edited(self):
        if self._loading or self._selected_scope is None:
            return
        self._stash()
        self.discard_button.setVisible(self._dirty(self._selected_scope)
                                       or self._selected_scope in self._conflicts or self._load_failed)
        if self._selected_scope in self._conflicts:
            self.status_label.setText(self._conflict_message(self._selected_scope))
            return
        self.status_label.setText("本店有未保存草稿；切换店铺会保留，尚未更新实际回复配置。" if self._dirty(self._selected_scope)
                                  else "本店内容与已读取配置一致。")

    def _update_enabled(self, *, scopes=None):
        if sip.isdeleted(self):
            return
        if scopes is None:
            try:
                scopes = self._verified_scopes()
            except Exception:
                scopes = set()
        if sip.isdeleted(self):
            return
        valid = not self._load_failed and self._selected_scope in scopes
        self.open_reception_button.setEnabled(self._selected_scope in scopes)
        self.open_candidates_button.setEnabled(self._selected_scope in scopes)
        for widget in (self.knowledge_source_combo, self.instructions_edit, self.knowledge_edit, self.style_combo, self.prefix_edit, self.save_button, self.setup_button, self.copy_basic_button):
            if sip.isdeleted(self):
                return
            widget.setEnabled(valid)
        conflicted = self._selected_scope in self._conflicts
        for widget in (self.save_button, self.setup_button, self.copy_basic_button, self.restore_reply_defaults_button):
            if sip.isdeleted(self):
                return
            widget.setEnabled(valid and not conflicted)
        if sip.isdeleted(self):
            return
        # A conflicting wizard may still be opened for reviewing/copying the
        # original draft; its existing save guard refuses the stale write.
        has_wizard_draft = self._selected_scope in self._modal_wizard_drafts
        self.setup_button.setText("继续店铺六步设置" if has_wizard_draft else "店铺信息助手 · 六步设置")
        if not valid or conflicted:
            setup_hint = "店铺配置需要核对。"
        elif has_wizard_draft:
            setup_hint = "本店有未保存的六步设置草稿。"
        elif self._saved.get(self._selected_scope, {}).get("service_profile") is not None:
            setup_hint = "本店已有保存的基础配置，打开后可查看或修改。"
        else:
            setup_hint = "打开向导，填写本店客服风格、物流和售后政策。"
        self.setup_button.setToolTip(setup_hint)
        self.setup_button.setEnabled(valid and (not conflicted or has_wizard_draft)
                                     and self._modal_wizard_active is None)
        self.discard_setup_button.setVisible(has_wizard_draft)
        self.discard_setup_button.setEnabled(has_wizard_draft and self._modal_wizard_active is None)
        self.discard_button.setVisible(conflicted or self._load_failed or self._dirty(self._selected_scope))
        self.discard_button.setEnabled(self._selected_scope in scopes)
        self.copy_button.setEnabled(valid and not conflicted and self.target_combo.currentData() not in self._conflicts
                                    and self.target_combo.currentData() in scopes
                                    and self.target_combo.currentData() != self._selected_scope)
        self._update_saved_source()
        if not valid:
            self.open_source_button.setEnabled(False)
            self.create_knowledge_button.setEnabled(False)

    def _conflict_message(self, scope):
        if scope in self._unverified_writes:
            return "本店上次配置操作结果未确认；草稿保留，请先核对配置和接待状态，再选择放弃草稿并重读。"
        return "本店配置已在外部变化，草稿保留；请复制所需内容后选择放弃并重读。"

    def refresh_sessions(self, *, scope_guard=None):
        if not _context_allowed(scope_guard) or sip.isdeleted(self):
            return False
        self._sessions_refresh_revision += 1
        revision = self._sessions_refresh_revision
        registry = self.registry
        def current():
            return (_context_allowed(scope_guard) and not sip.isdeleted(self)
                    and self._sessions_refresh_revision == revision and self.registry is registry)
        self._stash()
        if not current():
            return False
        self.refresh_knowledge_sources()
        if not current():
            return False
        try:
            sessions = self._verified_sessions()
        except Exception:
            if not current():
                return False
            self._load_failed = True
            self.refresh_button.setText("刷新已核验店铺")
            self.shop_combo.setAccessibleDescription("已核验店铺数量暂不可用")
            self._update_enabled()
            self.status_label.setText("已核验店铺列表读取失败，当前草稿保留，不能保存或复制。")
            return False
        if not current():
            return False
        # Read after the service call: it may re-enter the UI and the user
        # could have changed either selection while the list was loading.
        previous = self._selected_scope
        previous_target = self.target_combo.currentData()
        self.shop_combo.blockSignals(True)
        self.target_combo.blockSignals(True)
        self.shop_combo.clear()
        self.target_combo.clear()
        self.shop_combo.addItem("请选择已核验官方店铺", None)
        self.target_combo.addItem("明确选择另一家复制目标店铺", None)
        seen = set()
        for session in sessions:
            scope = session["platform"], session["shop_id"]
            if scope in seen:
                continue
            seen.add(scope)
            label = f"{session.get('platform_name', session['platform'])} · {session.get('display_name', '')} · {session['shop_id']}"
            self.shop_combo.addItem(label, scope)
            self.shop_combo.setItemData(self.shop_combo.count() - 1,
                                        session.get('platform_name') or session['platform'],
                                        Qt.ItemDataRole.UserRole + 1)
            self.target_combo.addItem(label, scope)
        self.shop_combo.setItemText(0, f"请选择已核验官方店铺（{len(seen)} 家）")
        index = self._scope_index(self.shop_combo, previous) if previous is not None else 0
        self.shop_combo.setCurrentIndex(max(0, index))
        target_index = self._scope_index(self.target_combo, previous_target) if previous_target is not None else 0
        self.target_combo.setCurrentIndex(max(0, target_index))
        self.shop_combo.blockSignals(False)
        self.target_combo.blockSignals(False)
        self.shop_combo.setAccessibleDescription(f"可配置的已核验店铺：{len(seen)} 家")
        self.refresh_button.setText(f"刷新已核验店铺（{len(seen)} 家）")
        for combo in (self.shop_combo, self.target_combo):
            combo.setToolTip(f"<qt>{escape(combo.currentText())}</qt>")
        self._selection_changed()
        return current()

    def select_current_shop(self, session_id=None, scope_guard=None):
        refresh_options = {"scope_guard": scope_guard} if scope_guard is not None else {}
        if self.refresh_sessions(**refresh_options) is not True:
            return False
        sid = session_id if isinstance(session_id, str) else getattr(self.native_host, "current_session_id", "")
        epoch, revision, registry = self._selection_epoch, self._sessions_refresh_revision, self.registry
        def current():
            try:
                return ((scope_guard is None or scope_guard() is True)
                        and not sip.isdeleted(self) and self._selection_epoch == epoch
                        and self._sessions_refresh_revision == revision and self.registry is registry
                        and (isinstance(session_id, str) or getattr(self.native_host, "current_session_id", "") == sid))
            except Exception:
                return False
        if not current():
            return False
        try:
            session = next((item for item in self._verified_sessions() if item["session_id"] == sid), None)
        except Exception:
            if current():
                self._load_failed = True
                self._update_enabled()
                self.status_label.setText("已核验店铺列表读取失败，当前草稿保留，不能定位或保存。")
            return False
        if not current():
            return False
        if session is None:
            self.shop_combo.setCurrentIndex(0)
            self.status_label.setText("当前接待店铺尚未核验官方身份，请先在原生接待完成核验；原草稿仍保留。")
            return False
        scope = (session["platform"], session["shop_id"])
        index = self._scope_index(self.shop_combo, scope)
        if not current():
            return False
        if index < 1:
            self.status_label.setText("店铺列表已变化，请刷新后重新定位；当前草稿保留。")
            return False
        self.shop_combo.setCurrentIndex(index)
        return (self.shop_combo.currentData() == scope and self._selected_scope == scope
                and not self._load_failed)

    def _stage_reply_defaults(self):
        scope, epoch = self._selected_scope, self._selection_epoch
        if scope is None or self._settings_write_in_flight or not self.restore_reply_defaults_button.isEnabled():
            return
        before = self._fields()
        answer = QMessageBox.question(
            self, "填入默认回复配置",
            f"<p>{escape(self.shop_combo.currentText())}</p>"
            "<p>将商家指令、知识补充、回复风格和前缀填为默认值？请查看草稿后再保存。</p>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if (answer != QMessageBox.StandardButton.Yes or sip.isdeleted(self)
                or self._selected_scope != scope or self._selection_epoch != epoch
                or self._settings_write_in_flight or not self.restore_reply_defaults_button.isEnabled()
                or self._fields() != before):
            return
        with (QSignalBlocker(self.instructions_edit), QSignalBlocker(self.knowledge_edit),
              QSignalBlocker(self.prefix_edit)):
            self.instructions_edit.setPlainText(DEFAULT_SETTINGS["instructions"])
            self.knowledge_edit.setPlainText(DEFAULT_SETTINGS["knowledge_context"])
            self._select_style(DEFAULT_SETTINGS["reply_style"])
            self.prefix_edit.setText(DEFAULT_SETTINGS["reply_prefix"])
        self._edited()

    def _confirm_discard_current_draft(self):
        scope, epoch = self._selected_scope, self._selection_epoch
        if scope is None or self._settings_write_in_flight:
            return
        draft = self._fields()
        shop_label = escape(self.shop_combo.currentText())
        answer = QMessageBox.question(
            self, "放弃店铺草稿",
            f"<p>{shop_label}</p><p>放弃此店未保存的修改并重新读取已保存配置？</p>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if (answer == QMessageBox.StandardButton.Yes and not sip.isdeleted(self)
                and self._selected_scope == scope and self._selection_epoch == epoch
                and not self._settings_write_in_flight and self._fields() == draft):
            self._discard_current_draft()

    def _discard_current_draft(self):
        self._selection_changed(discard=True)

    def _selection_changed(self, _index=None, discard=False):
        self._stash()
        scope = self.shop_combo.currentData()
        self._selected_scope = scope if isinstance(scope, tuple) and len(scope) == 2 else None
        scope = self._selected_scope
        self._selection_epoch += 1
        epoch = self._selection_epoch
        self._loading = True
        try:
            self._load_failed = False
            if self._selected_scope is None:
                settings = DEFAULT_SETTINGS
                self.scope_label.setText("尚未选择已核验官方店铺")
                self.status_label.setText("选择已核验店铺后才能保存；未选择时不会写配置。")
            else:
                persisted = self.store.get(*scope) or dict(DEFAULT_SETTINGS)
                if epoch != self._selection_epoch or scope != self._selected_scope:
                    return
                dirty = self._dirty(scope)
                if discard:
                    self._drafts.pop(scope, None)
                    self._conflicts.discard(scope)
                    self._unverified_writes.discard(scope)
                    dirty = False
                if (dirty and persisted != self._saved.get(scope, DEFAULT_SETTINGS)) or (scope in self._conflicts and not discard):
                    self._conflicts.add(scope)
                elif not dirty:
                    self._conflicts.discard(scope)
                    self._drafts.pop(scope, None)
                    self._saved[scope] = copy.deepcopy(persisted)
                settings = self._drafts.get(scope, persisted)
                platform_label = self.shop_combo.currentData(Qt.ItemDataRole.UserRole + 1) or scope[0]
                self.scope_label.setText(f"当前配置范围：{platform_label} / 官方店铺 {scope[1]}")
                self.status_label.setText(self._conflict_message(scope) if scope in self._conflicts else
                                          "已恢复本店未保存草稿，请保存后生效。" if self._dirty(self._selected_scope)
                                          else "已读取本店配置；空事实不会自动填入示例。")
            self.instructions_edit.setPlainText(settings["instructions"])
            if epoch != self._selection_epoch:
                return
            self.knowledge_edit.setPlainText(settings["knowledge_context"])
            if epoch != self._selection_epoch:
                return
            self._select_style(settings["reply_style"])
            if epoch != self._selection_epoch:
                return
            self.prefix_edit.setText(settings["reply_prefix"])
            if epoch != self._selection_epoch:
                return
            self._service_profile = copy.deepcopy(settings.get("service_profile"))
            self._select_knowledge_source(settings.get("knowledge_source"))
        except Exception:
            if epoch != self._selection_epoch or scope != self._selected_scope:
                return
            self._load_failed = True
            self._service_profile = None
            self.instructions_edit.setPlainText("")
            self.knowledge_edit.setPlainText("")
            self.prefix_edit.setText("")
            self._select_style(DEFAULT_SETTINGS["reply_style"])
            self._select_knowledge_source(None)
            self.scope_label.setText("本店配置尚未载入；已有店铺草稿仍保留")
            self.status_label.setText("本店配置读取失败，原文件和已有草稿保留，不能保存或复制。")
        finally:
            if epoch == self._selection_epoch:
                self._loading = False
                self._update_enabled()

    def _select_style(self, style):
        """Show the current legacy value, never offer unrelated legacy styles."""
        previous = self.style_combo.blockSignals(True)
        try:
            self.style_combo.clear()
            self.style_combo.addItems(REPLY_STYLES)
            if style in LEGACY_REPLY_STYLES:
                self.style_combo.addItem(style)
            self.style_combo.setCurrentText(style)
        finally:
            self.style_combo.blockSignals(previous)

    def save_settings(self):
        self._stash()
        return self._save_values(self._fields())

    def _save_values(self, values, *, context_guard=None):
        if self._settings_write_in_flight:
            self.status_label.setText("上一项配置操作仍在处理，请先核对结果。")
            return False
        self._settings_write_in_flight = True
        try:
            return self._save_values_once(values, context_guard=context_guard)
        finally:
            self._settings_write_in_flight = False

    def _mark_settings_write_unverified(self, scope, operation):
        self._mark_settings_writes_unverified([scope] if scope is not None else [], operation)

    def _mark_settings_writes_unverified(self, scopes, operation):
        # The service may have changed the file before reporting failure.
        # Preserve the pre-operation baseline and draft until the user reads
        # and explicitly resolves the affected shop's conflict.
        self._conflicts.update(scopes)
        self._unverified_writes.update(scopes)
        if not sip.isdeleted(self):
            try:
                self._stash()
                affected = (f"（{scopes[0][0]} / 官方店铺 {scopes[0][1]}）" if len(scopes) == 1
                            else f"（{len(scopes)} 家目标店）" if scopes else "")
                self.status_label.setText(f"{operation}结果未确认{affected}；草稿仍保留，请核对配置和接待状态，避免重复操作。")
                self._update_enabled()
            except Exception:
                # Scope locks are already recorded even if the view was
                # destroyed or failed while updating the explanatory text.
                pass

    def _save_values_once(self, values, *, context_guard=None):
        scope = self._selected_scope
        epoch = self._selection_epoch
        initial_fields = self._fields()
        write_started = False
        try:
            registry = self.registry
            if (self._load_failed or scope in self._conflicts or scope not in self._verified_scopes()
                    or not _context_allowed(context_guard)):
                raise ReceptionShopSettingsError("未选择已核验官方店铺")
            source = self.knowledge_source_combo.currentData()
            if source is not None and (self._knowledge_sources_failed or source not in self._knowledge_sources):
                raise ReceptionShopSettingsError("共享知识来源不可用，请刷新后重新选择")
            current = self.store.get(*scope) or dict(DEFAULT_SETTINGS)
            if sip.isdeleted(self) or epoch != self._selection_epoch or scope != self._selected_scope:
                return False
            if current != self._saved.get(scope, DEFAULT_SETTINGS):
                self._conflicts.add(scope)
                self.status_label.setText("本店配置已在外部变化，草稿保留；请复制所需内容后选择放弃并重读。")
                self._update_enabled()
                return False
            try:
                latest_scopes = self._verified_scopes()
            except Exception:
                latest_scopes = set()
            context_current = _context_allowed(context_guard)
            if sip.isdeleted(self) or epoch != self._selection_epoch or scope != self._selected_scope:
                return False
            registry_current = self.registry is registry
            identity_current = registry_current and scope in latest_scopes
            if not identity_current:
                self.refresh_button.setText("刷新已核验店铺")
                self.shop_combo.setAccessibleDescription("已核验店铺列表待刷新")
            if not context_current or not identity_current or self._load_failed or scope in self._conflicts:
                reason = "店铺身份待核验" if not identity_current else "本店配置状态已变化"
                self.status_label.setText(f"{reason}。草稿仍保留，请刷新已核验店铺。")
                self._update_enabled(scopes=latest_scopes if registry_current else set())
                return False
            write_started = True
            saved = self.store.save(*scope, values)
        except ReceptionShopSettingsError as exc:
            if write_started and "未确认" in str(exc):
                self._mark_settings_write_unverified(scope, "保存")
                return False
            if not sip.isdeleted(self):
                self.status_label.setText("保存失败；请核对店铺身份、字段长度和配置文件，当前草稿仍保留。")
            return False
        except Exception:
            if write_started:
                self._mark_settings_write_unverified(scope, "保存")
            elif not sip.isdeleted(self):
                self.status_label.setText("保存失败；请核对店铺身份、字段长度和配置文件，当前草稿仍保留。")
            return False
        if sip.isdeleted(self):
            return True
        try:
            return self._finish_save_values(scope, epoch, initial_fields, values, saved)
        except Exception:
            self._mark_settings_write_unverified(scope, "保存后处理")
            return False

    def _finish_save_values(self, scope, epoch, initial_fields, values, saved):
        self._saved[scope] = copy.deepcopy(saved)
        self._update_saved_source()
        if self._drafts.get(scope) == values:
            self._drafts[scope] = copy.deepcopy(saved)
        if epoch != self._selection_epoch or scope != self._selected_scope:
            self.status_label.setText("原店配置已保存；当前店铺未改动，请核对原店草稿。")
            self.changed.emit(*scope)
            return True
        current_values = self._fields()
        if current_values != initial_fields:
            self._drafts[scope] = copy.deepcopy(current_values)
            self.status_label.setText("本店提交时的配置已保存；之后的新修改仍未保存。")
            self.changed.emit(*scope)
            return True
        self._drafts[scope] = copy.deepcopy(saved)
        self._loading = True
        try:
            self.instructions_edit.setPlainText(saved["instructions"])
            self.knowledge_edit.setPlainText(saved["knowledge_context"])
            self.prefix_edit.setText(saved["reply_prefix"])
            self._select_style(saved["reply_style"])
            self._service_profile = copy.deepcopy(saved.get("service_profile"))
        finally:
            self._loading = False
        self.status_label.setText("本店配置已保存。请到店铺管理核对自动接待状态。")
        self.discard_button.setVisible(self._dirty(scope) or scope in self._conflicts or self._load_failed)
        self.changed.emit(*scope)
        return True

    def build_setup_wizard(self, *, context_guard=None):
        from ui.reception_shop_setup import ReceptionShopSetupDialog
        if (self._load_failed or self._selected_scope in self._conflicts
                or self._selected_scope not in self._verified_scopes() or not _context_allowed(context_guard)):
            raise ReceptionShopSettingsError("请先选择已核验店铺")
        scope = self._selected_scope
        original_saved = copy.deepcopy(self._saved.get(scope))
        original_fields = copy.deepcopy(self._fields())
        conflict_detail = "本店配置已在外部变化；当前填写内容仍保留，请先复制所需内容，关闭向导后选择“放弃本店草稿并重读”再重新打开。"

        def wizard_is_current():
            if (not _context_allowed(context_guard) or self._load_failed or self._selected_scope != scope or scope in self._conflicts
                    or self._saved.get(scope) != original_saved or self._fields() != original_fields):
                message = ((self._conflict_message(scope) if scope in self._unverified_writes else conflict_detail)
                           if scope in self._conflicts else
                           "店铺配置或选择已变化，请保留当前填写内容并核对后再处理。")
                self.status_label.setText(message)
                dialog.failure_detail = message
                return False
            return True

        def save(profile, style):
            if not wizard_is_current():
                return False
            values = self._fields()
            values.update(service_profile=profile, reply_style=style)
            saved = (self._save_values(values) if context_guard is None
                     else self._save_values(values, context_guard=context_guard))
            if not saved and scope in self._conflicts:
                dialog.failure_detail = (self._conflict_message(scope) if scope in self._unverified_writes
                                         else conflict_detail)
            return saved

        def copy_basic():
            if not wizard_is_current():
                return False
            if context_guard is None:
                return self.open_basic_copy_dialog()
            return self.open_basic_copy_dialog(context_guard=context_guard)

        dialog = ReceptionShopSetupDialog(self.shop_combo.currentText(), original_fields, save, self,
                                           copy_callback=copy_basic,
                                           platform_label=self.shop_combo.currentData(Qt.ItemDataRole.UserRole + 1))
        return dialog

    def open_setup_wizard(self, *, context_guard=None):
        if context_guard is None:
            return self._open_retained_modal_wizard()
        if self._modal_wizard_active is not None or self._selected_scope in self._modal_wizard_drafts:
            self.status_label.setText("本店已有六步设置草稿，请先处理原草稿。")
            return False
        try:
            dialog = (self.build_setup_wizard() if context_guard is None
                      else self.build_setup_wizard(context_guard=context_guard))
        except Exception:
            self.status_label.setText("店铺信息助手暂不可用，请核对当前店铺身份与配置。")
            return False
        if not _context_allowed(context_guard):
            dialog.deleteLater()
            self.status_label.setText("店铺状态已变化，基础设置未打开；请重新选择店铺。")
            return False
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        return True

    def _modal_wizard_binding(self, scope):
        """Snapshot verified accounts for this official shop without rebinding."""
        epoch = self._selection_epoch
        if sip.isdeleted(self) or self._selected_scope != scope or self._load_failed:
            return None
        try:
            sessions = self._verified_sessions()
            bindings = []
            for session in sessions:
                if (session.get('platform'), session.get('shop_id')) != scope:
                    continue
                sid, user_id = session.get('session_id'), session.get('user_id')
                if not isinstance(sid, str) or not sid or not isinstance(user_id, str) or not user_id:
                    return None
                bindings.append((sid, user_id))
            if not bindings:
                return None
            snapshot = tuple(sorted(bindings))
        except Exception:
            return None
        if sip.isdeleted(self) or epoch != self._selection_epoch or self._selected_scope != scope or self._load_failed:
            return None
        return snapshot

    def _modal_wizard_current(self, scope, entry):
        epoch = self._selection_epoch
        if sip.isdeleted(self) or self._selected_scope != scope or scope in self._conflicts:
            return False
        try:
            if not entry['guard']():
                return False
            persisted = self.store.get(*scope) or dict(DEFAULT_SETTINGS)
            return (not sip.isdeleted(self) and epoch == self._selection_epoch and self._selected_scope == scope
                    and persisted == entry['saved'] and self._saved.get(scope, DEFAULT_SETTINGS) == entry['saved']
                    and self._fields() == entry['fields'] and entry['guard']()
                    and not sip.isdeleted(self) and epoch == self._selection_epoch and self._selected_scope == scope)
        except Exception:
            return False

    def _open_retained_modal_wizard(self):
        if self._modal_wizard_active is not None:
            self.status_label.setText("店铺信息助手正在打开；当前填写内容仍保留。")
            return False
        scope = self._selected_scope
        epoch = self._selection_epoch
        entry = self._modal_wizard_drafts.get(scope)
        if entry is not None and sip.isdeleted(entry['dialog']):
            self._modal_wizard_drafts.pop(scope, None)
            self.status_label.setText("六步设置草稿窗口已关闭，未保存内容无法恢复；请重新填写。")
            self._update_enabled()
            return False
        if entry is None:
            binding = self._modal_wizard_binding(scope)
            if sip.isdeleted(self):
                return False
            if binding is None or scope in self._conflicts:
                self.status_label.setText("店铺信息助手暂不可用，请核对当前店铺身份与配置。")
                return False
            def guard():
                return self._modal_wizard_binding(scope) == binding
            try:
                dialog = self.build_setup_wizard(context_guard=guard)
            except Exception:
                if not sip.isdeleted(self):
                    self.status_label.setText("店铺信息助手暂不可用，请核对当前店铺身份与配置。")
                return False
            if sip.isdeleted(self):
                if not sip.isdeleted(dialog):
                    dialog.deleteLater()
                return False
            if (epoch != self._selection_epoch or scope != self._selected_scope or not guard()):
                if not sip.isdeleted(dialog):
                    dialog.deleteLater()
                if not sip.isdeleted(self):
                    self.status_label.setText("店铺状态已变化，基础设置未打开；请重新选择店铺。")
                return False
            entry = {'dialog': dialog, 'binding': binding, 'guard': guard,
                     'saved': copy.deepcopy(self._saved.get(scope, DEFAULT_SETTINGS)),
                     'fields': copy.deepcopy(self._fields())}
            self._modal_wizard_drafts[scope] = entry
        dialog = entry['dialog']
        # Reading accounts may reenter selection; never display the old
        # shop's draft in a newly selected shop's context.
        self._modal_wizard_active = entry
        result = None
        try:
            self._update_enabled()
            if epoch != self._selection_epoch or scope != self._selected_scope:
                self.status_label.setText("店铺状态已变化，原店六步草稿仍保留。")
                return False
            valid = self._modal_wizard_current(scope, entry)
            if sip.isdeleted(self) or sip.isdeleted(dialog):
                return False
            if epoch != self._selection_epoch or scope != self._selected_scope:
                self.status_label.setText("店铺状态已变化，原店六步草稿仍保留。")
                return False
            note = ("六步草稿仅保留在当前页面；关闭本页或退出软件前请保存或复制。" if valid else
                    "店铺身份或配置已变化；草稿仅供核对和复制，保存前请先处理冲突。")
            dialog.set_draft_guard_note(note)
            dialog.status.setText(note)
            dialog.save_button.setEnabled(valid)
            dialog._restore_draft_focus_on_show()
            result = dialog.exec()
        except Exception:
            if not sip.isdeleted(self):
                self.status_label.setText("店铺信息助手暂时无法显示；本店草稿仍保留。")
        finally:
            self._modal_wizard_active = None
            if not sip.isdeleted(self):
                if (not sip.isdeleted(dialog) and result == QDialog.DialogCode.Accepted
                        and getattr(dialog, '_save_succeeded', False)
                        and self._modal_wizard_drafts.get(scope) is entry):
                    self._modal_wizard_drafts.pop(scope, None)
                    dialog.deleteLater()
                elif not sip.isdeleted(dialog) and self._modal_wizard_drafts.get(scope) is entry:
                    self.status_label.setText("本店六步设置草稿已保留在当前页面；关闭本页或退出软件前请保存或复制。")
                self._update_enabled()
        return result is not None

    def _discard_modal_wizard_draft(self):
        scope, epoch = self._selected_scope, self._selection_epoch
        entry = self._modal_wizard_drafts.get(scope)
        if entry is None or self._modal_wizard_active is not None:
            return
        binding = self._modal_wizard_binding(scope)
        if sip.isdeleted(self):
            return
        if (self._selected_scope != scope or self._selection_epoch != epoch
                or self._modal_wizard_active is not None or self._modal_wizard_drafts.get(scope) is not entry):
            return
        if binding is None:
            self.status_label.setText("店铺身份无法确认，六步草稿仍保留；请先核对原店账号。")
            return
        platform_label = self.shop_combo.currentData(Qt.ItemDataRole.UserRole + 1) or scope[0]
        warning = ("\n当前账号与草稿来源不同；此操作只放弃该原店本地草稿，不保存到当前账号。"
                   if binding != entry['binding'] else "")
        answer = QMessageBox.question(self, "放弃六步设置草稿",
                                      f"确定放弃 {platform_label} / 官方店铺 {scope[1]} 的未保存六步设置草稿？此操作不会修改已保存配置。{warning}",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if sip.isdeleted(self):
            return
        current_binding = self._modal_wizard_binding(scope)
        if sip.isdeleted(self):
            return
        if (answer != QMessageBox.StandardButton.Yes or self._selected_scope != scope
                or self._selection_epoch != epoch or self._modal_wizard_active is not None
                or self._modal_wizard_drafts.get(scope) is not entry
                or current_binding != binding
                or self._selected_scope != scope or self._selection_epoch != epoch
                or self._modal_wizard_drafts.get(scope) is not entry):
            self.status_label.setText("店铺状态已变化或未确认放弃，六步草稿仍保留。")
            return
        self._modal_wizard_drafts.pop(scope, None)
        if not sip.isdeleted(entry['dialog']):
            entry['dialog'].deleteLater()
        self.status_label.setText("本店六步设置草稿已放弃；已保存配置未修改。")
        self._update_enabled()

    def build_basic_copy_dialog(self, *, context_guard=None):
        from ui.reception_shop_copy import ReceptionShopCopyDialog, describe_basic_copy
        self._stash()
        source = self._selected_scope
        epoch = self._selection_epoch

        def require_current_page():
            if sip.isdeleted(self) or self._selected_scope != source or self._selection_epoch != epoch:
                raise ReceptionShopSettingsError("店铺页面已关闭或选择已变化，请重新打开配置复制")

        sessions = self._verified_sessions()
        require_current_page()
        scopes = {(s["platform"], s["shop_id"]) for s in sessions}
        allowed = _context_allowed(context_guard)
        require_current_page()
        if (self._load_failed or source in self._conflicts or source not in scopes or self._dirty(source)
                or not allowed):
            raise ReceptionShopSettingsError("请先保存源店铺配置并核对官方身份")
        saved_source = self.store.get(*source)
        require_current_page()
        if saved_source != self._saved.get(source, {}):
            raise ReceptionShopSettingsError("源配置已变化，请刷新本店配置后重新复制")
        if "service_profile" not in saved_source:
            raise ReceptionShopSettingsError("请先完成并保存本店的六步基础配置")
        targets, expected, selectable = [], {}, set()
        for session in sessions:
            target = session["platform"], session["shop_id"]
            if target == source or target in expected:
                continue
            expected[target] = self.store.get(*target)
            require_current_page()
            blocked_reason = ("上次操作结果未确认，请先核对" if target in self._unverified_writes else
                              "配置有冲突，请先核对" if target in self._conflicts else
                              "有未保存草稿，请先处理" if self._dirty(target) else "")
            differences = describe_basic_copy(saved_source, expected[target])
            unchanged = (not blocked_reason
                         and expected[target].get("reply_style") == saved_source["reply_style"]
                         and expected[target].get("service_profile") == saved_source["service_profile"])
            if unchanged:
                blocked_reason = "基础配置一致"
            if not blocked_reason:
                selectable.add(target)
            targets.append({"scope": target, "blocked": bool(blocked_reason),
                            "blocked_reason": blocked_reason, "unchanged": unchanged,
                            "differences": differences,
                            "label": f"{session.get('platform_name', session['platform'])} · {session['display_name']}\n官方店铺 ID：{session['shop_id']}"})

        def commit(selected):
            if self._settings_write_in_flight or sip.isdeleted(self):
                return False
            self._settings_write_in_flight = True
            try:
                return commit_once(selected)
            finally:
                self._settings_write_in_flight = False

        def commit_once(selected):
            if self._selection_epoch != epoch:
                return False
            try:
                self._stash()
                current_scopes = self._verified_scopes()
            except Exception:
                return False
            if (sip.isdeleted(self) or not _context_allowed(context_guard) or sip.isdeleted(self)
                    or self._load_failed or self._selected_scope != source or source not in current_scopes
                    or source in self._conflicts or self._dirty(source) or not selected
                    or any(target not in selectable or target not in current_scopes
                           or target in self._conflicts or self._dirty(target) for target in selected)):
                return False
            # The target checks above may synchronously reenter navigation or
            # identity handling. Recheck the original context immediately
            # before the existing service operation.
            try:
                latest_scopes = self._verified_scopes()
            except Exception:
                return False
            if (sip.isdeleted(self) or not _context_allowed(context_guard) or sip.isdeleted(self) or self._load_failed
                    or self._selected_scope != source or self._selection_epoch != epoch
                    or source not in latest_scopes or source in self._conflicts or self._dirty(source)
                    or any(target not in latest_scopes or target in self._conflicts or self._dirty(target)
                           for target in selected)):
                return False
            try:
                result = self.store.copy_basic_configuration(*source, selected, expected_source=saved_source,
                    expected_targets={target: expected[target] for target in selected})
            except ReceptionShopSettingsError as exc:
                if "未确认" not in str(exc):
                    return False
                self._mark_settings_writes_unverified(selected, "基础配置复制")
                raise
            except Exception:
                self._mark_settings_writes_unverified(selected, "基础配置复制")
                raise
            try:
                expected_result = {
                    target: {
                        **(expected[target] or DEFAULT_SETTINGS),
                        "reply_style": saved_source["reply_style"],
                        "service_profile": saved_source["service_profile"],
                    }
                    for target in selected
                }
                if not isinstance(result, dict) or result != expected_result:
                    raise ReceptionShopSettingsError("基础配置复制回执未确认")
                if sip.isdeleted(self):
                    return True
                retained_drafts = 0
                for target, settings in result.items():
                    # Keep new target drafts based on their original baseline.
                    if self._dirty(target):
                        self._conflicts.add(target)
                        retained_drafts += 1
                    else:
                        self._saved[target] = copy.deepcopy(settings)
                        self._drafts[target] = copy.deepcopy(settings)
                    self.changed.emit(*target)
                    if sip.isdeleted(self):
                        return True
                self._update_enabled()
                if sip.isdeleted(self):
                    return True
                self.status_label.setText(f"基础配置已复制到 {len(result)} 家店铺；请核对政策并重新启用受影响店铺的接待。"
                                          + (f"其中 {retained_drafts} 家店铺的新草稿仍保留，请先核对并复制草稿，再重读配置。" if retained_drafts else ""))
            except Exception:
                self._mark_settings_writes_unverified(selected, "基础配置复制后处理")
                raise
            return True

        require_current_page()
        return ReceptionShopCopyDialog(self.shop_combo.currentText(), targets, commit, self)

    def open_basic_copy_dialog(self, *, context_guard=None):
        try:
            dialog = (self.build_basic_copy_dialog() if context_guard is None
                      else self.build_basic_copy_dialog(context_guard=context_guard))
        except ReceptionShopSettingsError as exc:
            if not sip.isdeleted(self):
                self.status_label.setText(str(exc))
            return False
        except Exception:
            if not sip.isdeleted(self):
                self.status_label.setText("基础配置暂无法读取，请保留原配置并检查后重试。")
            return False
        if sip.isdeleted(self) or sip.isdeleted(dialog):
            return False
        try:
            dialog.exec()
        finally:
            # A synchronous callback may destroy the parent and its dialog.
            if not sip.isdeleted(dialog):
                dialog.deleteLater()
        return True

    def copy_preferences(self):
        if self._settings_write_in_flight:
            self.status_label.setText("上一项配置操作仍在处理，请先核对结果。")
            return False
        self._settings_write_in_flight = True
        try:
            return self._copy_preferences_once()
        finally:
            self._settings_write_in_flight = False

    def _copy_preferences_once(self):
        self._stash()
        source, target = self._selected_scope, self.target_combo.currentData()
        epoch = self._selection_epoch
        write_started = False
        try:
            scopes = self._verified_scopes()
            if (self._load_failed or source in self._conflicts or target in self._conflicts
                    or source not in scopes or target not in scopes or source == target):
                raise ReceptionShopSettingsError("复制范围无效")
            if self._dirty(source):
                self.status_label.setText("请先保存源店铺配置，再复制已保存偏好；当前草稿保留。")
                return False
            if self._dirty(target):
                self.status_label.setText("目标店铺有未保存草稿，请先切到目标店铺处理；本次未覆盖。")
                return False
            saved_source = self.store.get(*source)
            if (self._selection_epoch != epoch or self._selected_scope != source
                    or self.target_combo.currentData() != target):
                self.status_label.setText("店铺选择已变化，本次未复制；请重新核对。")
                return False
            if not saved_source:
                self.status_label.setText("请先保存源店铺配置，再复制偏好。")
                return False
            if saved_source != self._saved.get(source):
                self._conflicts.add(source)
                self.status_label.setText("源店铺配置已在外部变化；请核对后选择放弃并重读，尚未复制。")
                self._update_enabled()
                return False
            scopes = self._verified_scopes()
            if (self._selection_epoch != epoch or self._selected_scope != source
                    or self.target_combo.currentData() != target or source not in scopes
                    or target not in scopes or source in self._conflicts or target in self._conflicts
                    or self._dirty(source) or self._dirty(target)):
                self.status_label.setText("店铺选择或草稿已变化，本次未复制；请重新核对。")
                return False
            write_started = True
            saved = self.store.copy_preferences(*source, *target)
        except ReceptionShopSettingsError as exc:
            if write_started and "未确认" in str(exc):
                self._mark_settings_write_unverified(target, "复制")
                return False
            if not sip.isdeleted(self):
                self.status_label.setText("复制失败；请先保存源配置并明确选择另一家已核验店铺，原文件和草稿保留。")
            return False
        except Exception:
            if write_started:
                self._mark_settings_write_unverified(target, "复制")
            elif not sip.isdeleted(self):
                self.status_label.setText("复制失败；请先保存源配置并明确选择另一家已核验店铺，原文件和草稿保留。")
            return False
        if sip.isdeleted(self):
            return True
        try:
            return self._finish_copy_preferences(target, saved)
        except Exception:
            self._mark_settings_write_unverified(target, "偏好复制后处理")
            return False

    def _finish_copy_preferences(self, target, saved):
        target_has_new_draft = self._dirty(target)
        if target_has_new_draft:
            # The draft was based on the pre-copy preferences. Keep its old
            # baseline so saving it cannot silently undo the copied values.
            self._conflicts.add(target)
        else:
            self._saved[target] = copy.deepcopy(saved)
            self._drafts[target] = copy.deepcopy(saved)
        self._update_enabled()
        if sip.isdeleted(self):
            return True
        self.status_label.setText(f"偏好已复制至 {target[0]} / {target[1]}；目标店铺事实、身份和登录资料保留；"
                                  "将按配置更新流程请求暂停目标店接待，请核对各店接待状态。"
                                  + ("目标店铺的新草稿已保留，请核对并复制草稿后重读配置。" if target_has_new_draft else ""))
        self.changed.emit(*target)
        return True
