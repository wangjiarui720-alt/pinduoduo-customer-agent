"""Select existing product identifiers for a strategy draft, without writes."""
from html import escape
import re
from PyQt6.QtCore import Qt, QSize, QSignalBlocker
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                             QCheckBox, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QVBoxLayout)
from core.reception_reply_strategies import official_id_present


class _ProductSearch(QLineEdit):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)


class _OptionalNotice(QLabel):
    """Do not reserve vertical space when there is no message to show."""
    def __init__(self):
        super().__init__()
        self.hide()

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))

    def clear(self):
        self.setText('')


class StrategyProductPicker(QDialog):
    PAGE_SIZE = 50
    MAX_SELECTED = 100

    def __init__(self, products, selected, parent=None):
        super().__init__(parent)
        self.setWindowTitle('选择商品')
        self.resize(600, 500)
        self.setStyleSheet('QDialog {background:#FFFFFF;color:#142235;} '
                           'QLineEdit, QPlainTextEdit, QListWidget {background:#FFFFFF;border:1px solid #D7E3F0;'
                           'border-radius:6px;padding:6px;} '
                           'QListWidget::item {border-bottom:1px solid #F0F3F8;} '
                           'QPushButton {background:#FFFFFF;color:#34465F;border:1px solid #D7E3F0;'
                           'border-radius:4px;padding:5px 12px;} '
                           'QPushButton:hover {border-color:#4265F5;color:#4265F5;} '
                           'QPushButton:disabled {color:#AAB5C5;border-color:#E7EDF4;} '
                           'QPushButton#productPickerConfirm {background:#4265F5;color:#FFFFFF;border-color:#4265F5;} '
                           'QPushButton#productPickerConfirm:disabled {background:#E7EDF4;color:#AAB5C5;border-color:#E7EDF4;}')
        self._selected = set(selected)
        self._manual_ids = set()
        self._products = list(products)
        known = {item[0] for item in self._products}
        self._known_ids = known
        self._products.extend((item, '原规则中的商品（当前列表未找到）')
                              for item in selected if item not in known)
        self._page = 0
        layout = QVBoxLayout(self)
        note = QLabel('选择本店知识库中的商品；确认后只更新当前规则草稿，保存规则后才生效。')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.search = _ProductSearch()
        self.search.setPlaceholderText('搜索商品名称或商品 ID')
        self.search.textChanged.connect(self._search_changed)
        layout.addWidget(self.search)
        self.all_products = QCheckBox('不限定商品（含未关联商品的咨询）')
        self.all_products.setToolTip('勾选后清除当前指定商品；取消勾选后需重新选择商品。')
        self.all_products.setChecked(not self._selected)
        self.all_products.toggled.connect(self._all_products_changed)
        layout.addWidget(self.all_products)
        manual_row = QHBoxLayout()
        self.manual_input = QPlainTextEdit()
        self.manual_input.setPlaceholderText('输入商品 ID，空格、逗号或换行分隔')
        self.manual_input.setMaximumHeight(56)
        self.manual_add = QPushButton('添加 ID')
        self.manual_add.clicked.connect(self._add_manual_ids)
        manual_row.addWidget(self.manual_input, 1)
        manual_row.addWidget(self.manual_add)
        layout.addLayout(manual_row)
        self.manual_hint = _OptionalNotice()
        self.manual_hint.setWordWrap(True)
        self.manual_hint.setStyleSheet('color:#A45A00;')
        layout.addWidget(self.manual_hint)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.select_all = QPushButton('全选当前知识库商品')
        self.select_all.setToolTip('选择本店知识库当前所有分页的商品；后续新增商品不会自动加入。')
        self.select_all.clicked.connect(self._select_all_products)
        actions.addWidget(self.select_all)
        self.clear_selection = QPushButton('清空本店选择')
        self.clear_selection.setToolTip('清空当前店铺所有商品选择，包括不在知识库中的原有 ID。')
        self.clear_selection.clicked.connect(self._clear_products)
        actions.addWidget(self.clear_selection)
        layout.addLayout(actions)
        self.only_unmatched = QCheckBox('仅看未匹配商品')
        self.only_unmatched.setToolTip('显示未在本店知识库找到的原规则商品或手动输入 ID。')
        self.only_unmatched.toggled.connect(self._search_changed)
        layout.addWidget(self.only_unmatched)
        self.items = QListWidget()
        self.items.itemChanged.connect(self._item_changed)
        layout.addWidget(self.items, 1)
        self.empty_hint = QLabel()
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setStyleSheet('color:#66758A;')
        layout.addWidget(self.empty_hint)
        pager = QHBoxLayout()
        self.previous = QPushButton('上一页')
        self.next = QPushButton('下一页')
        self.counter = QLabel()
        self.counter.setWordWrap(True)
        self.previous.clicked.connect(lambda: self._turn(-1))
        self.next.clicked.connect(lambda: self._turn(1))
        pager.addWidget(self.previous)
        pager.addWidget(self.counter, 1)
        pager.addWidget(self.next)
        layout.addLayout(pager)
        self.selection_notice = _OptionalNotice()
        self.selection_notice.setWordWrap(True)
        self.selection_notice.setStyleSheet('color:#A45A00;')
        layout.addWidget(self.selection_notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm_button.setObjectName('productPickerConfirm')
        self.confirm_button.setText('确认')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.manual_input.textChanged.connect(self._manual_text_changed)
        self._render()

    def accept(self):
        if self.confirm_button.isEnabled():
            super().accept()

    def selected_ids(self):
        return [item[0] for item in self._products if item[0] in self._selected]

    def manual_added_ids(self):
        return set(self._manual_ids)

    def _manual_text_changed(self):
        self.manual_hint.setText('请先点击“添加 ID”，或清空输入内容。' if self.manual_input.toPlainText().strip() else '')
        self._update_counter()

    def _add_manual_ids(self):
        raw = self.manual_input.toPlainText().strip()
        values = list(dict.fromkeys(value for value in re.split(r'[\s,，]+', raw) if value))
        if not values or any(not official_id_present(value) for value in values):
            self.manual_hint.setText('请输入有效的官方商品 ID；本次未添加。')
            return
        chosen = self._selected | set(values)
        if len(chosen) > self.MAX_SELECTED:
            self.manual_hint.setText('商品范围最多 100 项；本次未添加。')
            return
        existing = {row[0] for row in self._products}
        self._products.extend((value, '手动输入商品（未在知识库找到）') for value in values if value not in existing)
        self._manual_ids.update(values)
        self._selected = chosen
        with QSignalBlocker(self.all_products):
            self.all_products.setChecked(False)
        self.manual_input.clear()
        self.selection_notice.setText('手动输入的 ID 未核验商品归属，请保存前自行核对。')
        self._render()

    def _search_changed(self, _text):
        self._page = 0
        self._render()

    def _turn(self, delta):
        self._page += delta
        self._render()

    def _select_all_products(self):
        if not self._known_ids:
            self.selection_notice.setText('本店知识库当前没有可选择的商品。')
            return
        selected = self._selected | self._known_ids
        if len(selected) > self.MAX_SELECTED:
            self.selection_notice.setText('当前选择与本店商品合计超过 100 项，请分批手动选择。')
            return
        self._selected = selected
        with QSignalBlocker(self.all_products):
            self.all_products.setChecked(False)
        self.selection_notice.setText('已选择本店知识库当前商品；后续新增商品不会自动加入。')
        self._render()

    def _clear_products(self):
        self._selected.clear()
        with QSignalBlocker(self.all_products):
            self.all_products.setChecked(False)
        self._render()

    def _all_products_changed(self, checked):
        if checked:
            self._selected.clear()
            self.selection_notice.clear()
        self._render()

    def _item_changed(self, item):
        identifier = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            if identifier not in self._selected and len(self._selected) >= self.MAX_SELECTED:
                with QSignalBlocker(self.items):
                    item.setCheckState(Qt.CheckState.Unchecked)
                self.selection_notice.setText('规则最多选择 100 个商品，请先取消其他选择。')
                return
            with QSignalBlocker(self.all_products):
                self.all_products.setChecked(False)
            self._selected.add(identifier)
        else:
            self._selected.discard(identifier)
        self.selection_notice.clear()
        self._update_counter()

    def _update_counter(self):
        missing_count = len(self._selected - self._known_ids)
        count_text = f'第 {self._page + 1} / {self._pages} 页 · 已选 {len(self._selected)} 项'
        if missing_count:
            count_text += f' · {missing_count} 项未在本店知识库找到'
        self.counter.setText(count_text)
        self.confirm_button.setEnabled(len(self._selected) <= self.MAX_SELECTED
                                       and (bool(self._selected) or self.all_products.isChecked())
                                       and not self.manual_input.toPlainText().strip())
        if len(self._selected) > self.MAX_SELECTED:
            self.selection_notice.setText('规则最多选择 100 个商品，请先取消多余选择。')
        elif not self._selected and not self.all_products.isChecked():
            self.selection_notice.setText('未选择商品；如需匹配本店全部商品及未关联商品的咨询，请勾选“不限定商品”。')
        elif (self._selected & self._manual_ids) - self._known_ids:
            self.selection_notice.setText('手动输入的 ID 未核验商品归属，请保存前自行核对。')
        elif self.selection_notice.text() == '手动输入的 ID 未核验商品归属，请保存前自行核对。':
            self.selection_notice.clear()

    def _render(self):
        query = self.search.text().strip().casefold()
        unmatched_only = self.only_unmatched.isChecked()
        filtered = [row for row in self._products
                    if (not unmatched_only or row[0] not in self._known_ids)
                    and query in (row[0] + ' ' + row[1]).casefold()]
        self._pages = max(1, (len(filtered) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self._page = max(0, min(self._page, self._pages - 1))
        if not filtered:
            self.empty_hint.setText('没有匹配的商品；已选商品仍然保留。' if query or unmatched_only else
                                    '本店知识库暂无可选择商品；请先同步商品或手动填写商品 ID。')
            self.empty_hint.show()
        else:
            self.empty_hint.hide()
        with QSignalBlocker(self.items):
            self.items.clear()
            for identifier, name in filtered[self._page * self.PAGE_SIZE:(self._page + 1) * self.PAGE_SIZE]:
                display_name = ' '.join(name.split()) or '未命名商品'
                item = QListWidgetItem(f'{display_name}\n商品 ID：{identifier}')
                item.setSizeHint(QSize(0, 56))
                full_name = '<br/>'.join(escape(line) for line in name.splitlines())
                item.setToolTip(f'<qt>{full_name}<br/>商品 ID：{escape(identifier)}</qt>')
                item.setData(Qt.ItemDataRole.UserRole, identifier)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if identifier in self._selected else Qt.CheckState.Unchecked)
                self.items.addItem(item)
        self.previous.setEnabled(self._page > 0)
        self.next.setEnabled(self._page + 1 < self._pages)
        self._update_counter()
