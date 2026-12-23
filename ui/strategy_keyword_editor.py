"""Edit literal keyword entries and line-based strategy drafts in one field."""

import re
from html import escape

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget,
                             QListWidgetItem, QPlainTextEdit, QPushButton, QSizePolicy,
                             QVBoxLayout, QWidget)


_MAX_TERMS = 100
_MAX_TERM_LENGTH = 200


def split_strategy_terms(text):
    return [part.strip() for part in re.split(r"[\r\n,，]+", text) if part.strip()]


class _KeywordEntry(QLineEdit):
    term_requested = pyqtSignal()

    def __init__(self):
        super().__init__()
        self._composing = False
        self.returnPressed.connect(self._request_term)

    def _request_term(self):
        if not self._composing:
            self.term_requested.emit()

    def inputMethodEvent(self, event):
        self._composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._composing = False

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_Space and event.modifiers() == Qt.KeyboardModifier.NoModifier
                and not self._composing and self.text().strip()):
            self.term_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class StrategyKeywordEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._prefer_lines = False
        self._regex = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        actions = QHBoxLayout()
        self.count_label = QLabel()
        self.count_label.setAccessibleName("触发关键词条数")
        actions.addWidget(self.count_label)
        actions.addStretch(1)
        self.remove_button = QPushButton("移除词条")
        self.remove_button.clicked.connect(self._remove_selected)
        actions.addWidget(self.remove_button)
        self.mode_button = QPushButton("逐行编辑")
        self.mode_button.clicked.connect(self._toggle_mode)
        actions.addWidget(self.mode_button)
        root.addLayout(actions)

        self._entry_page = QWidget()
        self._entry_page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        entry_layout = QVBoxLayout(self._entry_page)
        entry_layout.setContentsMargins(0, 0, 0, 0)
        entry_layout.setSpacing(4)
        self.terms_list = QListWidget()
        self.terms_list.setObjectName("strategyKeywordTerms")
        self.terms_list.setAccessibleName("已添加的触发关键词")
        self.terms_list.setFlow(QListView.Flow.LeftToRight)
        self.terms_list.setWrapping(True)
        self.terms_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.terms_list.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.terms_list.setFixedHeight(58)
        self.terms_list.setStyleSheet("""
            QListWidget#strategyKeywordTerms { background: #F3F7FC; padding: 2px; }
            QListWidget#strategyKeywordTerms::item { border-radius: 6px; padding: 3px 8px; margin: 2px; }
            QListWidget#strategyKeywordTerms::item:!selected { background: #E4EDF8; color: #142235; }
            QListWidget#strategyKeywordTerms::item:selected { background: #4265F5; color: white; }
        """)
        self.terms_list.itemSelectionChanged.connect(self._sync_remove)
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.terms_list)
        shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        shortcut.activated.connect(self._remove_selected)
        entry_layout.addWidget(self.terms_list)

        quick_row = QHBoxLayout()
        self.entry_edit = _KeywordEntry()
        self.entry_edit.setAccessibleName("录入一个触发关键词")
        self.entry_edit.setPlaceholderText("空格或回车添加")
        self.entry_edit.setToolTip("词条需要保留空格时，可粘贴完整短语或使用逐行编辑。")
        self.entry_edit.term_requested.connect(self._append_pending)
        self.entry_edit.textChanged.connect(self._sync_count)
        quick_row.addWidget(self.entry_edit, 1)
        add_button = QPushButton("添加")
        add_button.clicked.connect(self._append_pending)
        quick_row.addWidget(add_button)
        entry_layout.addLayout(quick_row)
        root.addWidget(self._entry_page)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setAccessibleName("逐行编辑触发关键词")
        self.text_edit.setPlaceholderText("每行一个关键词")
        self.text_edit.setMaximumHeight(84)
        self.text_edit.textChanged.connect(self._refresh_terms)
        self.text_edit.hide()
        root.addWidget(self.text_edit)
        self._refresh_terms()

    def toPlainText(self):
        saved = self.text_edit.toPlainText()
        pending = self.entry_edit.text()
        if pending.strip():
            return f"{saved}\n{pending}" if saved else pending
        return saved

    def setPlainText(self, text):
        with QSignalBlocker(self.entry_edit), QSignalBlocker(self.text_edit):
            self.entry_edit.clear()
            self.text_edit.setPlainText(text)
        self._refresh_terms()

    def set_match_mode(self, mode):
        self._regex = mode == "regex"
        self._sync_mode()

    def _toggle_mode(self):
        self._prefer_lines = not self._prefer_lines
        self._sync_mode()

    def _sync_mode(self):
        lines = self._regex or self._prefer_lines
        if lines:
            self._append_pending()
        self.text_edit.setVisible(lines)
        self._entry_page.setVisible(not lines)
        self.mode_button.setText("词条编辑" if lines else "逐行编辑")
        self.mode_button.setVisible(not self._regex)
        self.remove_button.setVisible(not lines)
        self._refresh_terms()

    def _append_pending(self):
        if self.entry_edit.text().strip():
            self.setPlainText(self.toPlainText())

    def _remove_selected(self):
        selected = self.terms_list.selectedItems()
        if self._entry_page.isHidden() or len(selected) != 1:
            return
        terms = split_strategy_terms(self.text_edit.toPlainText())
        terms.pop(self.terms_list.row(selected[0]))
        self.text_edit.setPlainText("\n".join(terms))

    def _sync_remove(self):
        self.remove_button.setEnabled(bool(self.terms_list.selectedItems()))

    def _refresh_terms(self):
        if not self._entry_page.isHidden():
            with QSignalBlocker(self.terms_list):
                self.terms_list.clear()
                for term in split_strategy_terms(self.text_edit.toPlainText())[:_MAX_TERMS]:
                    item = QListWidgetItem(term)
                    item.setToolTip(f"<qt>{escape(term)}</qt>")
                    self.terms_list.addItem(item)
            self._sync_remove()
        self._sync_count()

    def _sync_count(self):
        terms = split_strategy_terms(self.toPlainText())
        hint = "含输入框中的词条。每个词条最多 200 字。"
        too_many = len(terms) > _MAX_TERMS
        too_long = any(len(term) > _MAX_TERM_LENGTH for term in terms)
        if too_many:
            hint = "词条数量已超出上限，可在逐行编辑中核对全部内容。"
        elif too_long:
            hint = "有词条超过 200 字，请缩短后保存。"
        self.count_label.setText(f"{len(terms)}/{_MAX_TERMS}")
        style = "color: #A8322C;" if too_many or too_long else ""
        if self.count_label.styleSheet() != style:
            self.count_label.setStyleSheet(style)
        self.count_label.setToolTip(hint)
