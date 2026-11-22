"""Read-only strategy overview with actions delegated to the existing editor."""
from collections import Counter
from html import escape
from weakref import ref
from PyQt6 import sip
from PyQt6.QtCore import Qt, QEvent, QTimer, QItemSelectionModel, QSignalBlocker, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QHBoxLayout,
                             QHeaderView, QLabel, QPushButton, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget, QSizePolicy,
                             QStyledItemDelegate, QStyle, QStyleOptionViewItem)
from qfluentwidgets import CheckBox

_PREVIEW_CHAR_LIMIT = 512


def _literal_tooltip(value):
    """Preserve rule text when Qt interprets a tooltip as rich text."""
    return '<qt>' + escape(str(value), quote=True).replace('\n', '<br>') + '</qt>'


class _StrategyNameDelegate(QStyledItemDelegate):
    """Keep item data and selection while the compact cell paints its summary."""

    def paint(self, painter, option, index):
        if not self.parent().compact:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)


class _StrategySummaryLabel(QLabel):
    """Elide the display, retaining the full content for accessibility."""

    def __init__(self, value, tooltip, parent=None):
        super().__init__(parent)
        self._value = str(value)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setToolTip(tooltip)
        self.setAccessibleName(self._value)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._fit()

    def _fit(self):
        preview = self._value if len(self._value) <= _PREVIEW_CHAR_LIMIT else self._value[:_PREVIEW_CHAR_LIMIT] + '…'
        self.setText(self.fontMetrics().elidedText(preview, Qt.TextElideMode.ElideRight, max(0, self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit()


class _StrategyCheckBox(CheckBox):
    """Keep the existing Fluent interaction while lightening the idle outline."""
    def _borderColor(self):
        if self.isEnabled() and not self.isChecked() and not self.isHover and not self.isPressed:
            return QColor('#D7E3F0')
        return super()._borderColor()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.hasFocus() or getattr(self, '_table_current_focus', False):
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor('#3D5BD6'), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 3, 3)

    def set_table_current_focus(self, active):
        self._table_current_focus = active
        self.update()


class _StrategyTable(QTableWidget):
    """Keep table navigation and expose the current enabled cell to Space."""

    def __init__(self):
        super().__init__(0, 5)
        self.compact = False
        self._arranging = False
        self._generation = 0
        self._click_scope = None
        self._metrics_updating = False
        self.setAccessibleDescription('使用方向键或 Tab 移动到启用列，按空格切换当前策略。')
        self.currentCellChanged.connect(self._current_cell_changed)

    def _row_focus_controls(self):
        controls = []
        for row in range(self.rowCount()):
            item = self.item(row, 0)
            if item is None:
                continue
            rid = item.data(Qt.ItemDataRole.UserRole)
            enabled_cell, actions_cell = self.cellWidget(row, 1), self.cellWidget(row, 4)
            checkbox = enabled_cell.findChild(_StrategyCheckBox) if enabled_cell else None
            buttons = actions_cell.findChildren(QPushButton) if actions_cell else []
            for control in ([checkbox] if checkbox else []) + buttons:
                if (control.isEnabled() and control.isVisible()
                        and getattr(control, '_strategy_focus_scope', None) == (row, rid, self._generation)):
                    controls.append(control)
        return controls

    def _focus_external(self, forward):
        current = self
        while True:
            current = current.nextInFocusChain() if forward else current.previousInFocusChain()
            if current is self:
                return False
            if (not self.isAncestorOf(current) and current.isVisible() and current.isEnabled()
                    and current.focusPolicy() & Qt.FocusPolicy.TabFocus):
                current.setFocus(Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason)
                return True

    def focusNextPrevChild(self, forward):
        focused = QApplication.focusWidget()
        controls = self._row_focus_controls()
        if focused in controls:
            index = controls.index(focused) + (1 if forward else -1)
            if 0 <= index < len(controls):
                target = controls[index]
                target.setFocus(Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason)
                return True
            if forward:
                return self._focus_external(True)
            self._focus_within_table = True
            try:
                self.setFocus(Qt.FocusReason.BacktabFocusReason)
            finally:
                self._focus_within_table = False
            if self.rowCount():
                self.setCurrentCell(0, 1)
            return True
        if focused is self and forward and self.currentColumn() == 1:
            row = self.currentRow()
            for control in controls:
                scope = getattr(control, '_strategy_focus_scope', None)
                if isinstance(control, QPushButton) and scope and scope[0] == row:
                    control.setFocus(Qt.FocusReason.TabFocusReason)
                    return True
        if focused is self and self.rowCount():
            if self.currentRow() == self.rowCount() - 1 and self.currentColumn() == 4 and forward:
                return self._focus_external(True)
            if self.currentRow() == 0 and self.currentColumn() == 0 and not forward:
                return self._focus_external(False)
        return super().focusNextPrevChild(forward)

    def update_font_metrics(self):
        """Keep the compact three-line summary and row actions legible."""
        if self._metrics_updating or self.horizontalHeaderItem(0) is None:
            return
        self._metrics_updating = True
        scroll = self.verticalScrollBar()
        anchor = self.rowAt(0)
        offset = -self.rowViewportPosition(anchor) if anchor >= 0 else 0
        generation, selected = self._generation, self.currentIndex()
        selected_row = selected.row() if selected.isValid() else -1
        selected_item = self.item(selected_row, 0) if selected_row >= 0 else None
        selected_id = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        moved = []
        def note_scroll(_value):
            moved.append(True)
        scroll.valueChanged.connect(note_scroll)
        try:
            metrics = self.fontMetrics()
            self.verticalHeader().setDefaultSectionSize(max(76, 3 * metrics.lineSpacing() + 6))
            self.setColumnWidth(4, max(132, 2 * metrics.horizontalAdvance('编辑') + 44))
            self.arrange_columns()
            self.doItemsLayout()
        finally:
            try:
                scroll.valueChanged.disconnect(note_scroll)
            except (RuntimeError, TypeError):
                pass
            self._metrics_updating = False
        current = self.currentIndex()
        current_item = self.item(current.row(), 0) if current.isValid() else None
        current_id = current_item.data(Qt.ItemDataRole.UserRole) if current_item else None
        if (not moved and generation == self._generation and current_id == selected_id
                and 0 <= anchor < self.rowCount()):
            offset = min(offset, max(0, self.rowHeight(anchor) - 1))
            scroll.setValue(scroll.value() + self.rowViewportPosition(anchor) + offset)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, '_metrics_updating'):
            self.update_font_metrics()

    def eventFilter(self, watched, event):
        scope = getattr(watched, '_strategy_focus_scope', None)
        if (scope is not None and isinstance(watched, QPushButton)
                and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            event.accept()
            row, rule_id, generation = scope
            item = self.item(row, 0)
            cell = self.cellWidget(row, 4)
            if (event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)
                    and not event.isAutoRepeat() and watched.hasFocus() and watched.isEnabled()
                    and generation == self._generation and item is not None
                    and item.data(Qt.ItemDataRole.UserRole) == rule_id
                    and cell is not None and cell.isAncestorOf(watched)):
                watched.click()
            return True
        if event.type() == QEvent.Type.FocusIn and scope is not None:
            table_ref, button_ref = ref(self), ref(watched)
            position = (self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            def reveal():
                table, button = table_ref(), button_ref()
                if table is None or button is None or sip.isdeleted(table) or sip.isdeleted(button):
                    return
                row, rule_id, generation = scope
                item = table.item(row, 0)
                column = 1 if isinstance(button, _StrategyCheckBox) else 4
                cell = table.cellWidget(row, column)
                if (table._generation == generation and button.hasFocus() and item is not None
                        and item.data(Qt.ItemDataRole.UserRole) == rule_id
                        and position == (table.horizontalScrollBar().value(), table.verticalScrollBar().value())
                        and cell is not None and cell.isAncestorOf(button)):
                    table.scrollTo(table.model().index(row, column), QAbstractItemView.ScrollHint.EnsureVisible)
            QTimer.singleShot(0, reveal)
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange_columns()

    def arrange_columns(self):
        if self._arranging:
            return
        self._arranging = True
        scroll = None
        note_scroll = None
        try:
            compact = self.viewport().width() < 860
            changing = compact != self.compact
            scroll = self.verticalScrollBar()
            scroll_value = scroll.value() if changing else None
            generation = self._generation
            item = self.item(self.currentRow(), 0) if self.currentRow() >= 0 else None
            selected_id = item.data(Qt.ItemDataRole.UserRole) if item else None
            moved = []
            if changing:
                def note_scroll(_value):
                    moved.append(True)
                scroll.valueChanged.connect(note_scroll)
            self.compact = compact
            current = self.currentIndex()
            if compact and current.isValid() and current.column() in (2, 3):
                self.selectionModel().setCurrentIndex(self.model().index(current.row(), 0),
                                                      QItemSelectionModel.SelectionFlag.NoUpdate)
            self.setColumnHidden(2, compact)
            self.setColumnHidden(3, compact)
            # The bundled OneDesk guide shows the first header as 策略名称.
            self.horizontalHeaderItem(0).setText('策略名称')
            if compact:
                self.setColumnWidth(0, max(66, self.viewport().width() - self.columnWidth(1) - self.columnWidth(4)))
            else:
                extra = max(0, self.viewport().width() - 860)
                name_extra, condition_extra = extra // 10, extra // 10
                self.setColumnWidth(0, 160 + name_extra)
                self.setColumnWidth(2, 200 + condition_extra)
                self.setColumnWidth(3, 300 + extra - name_extra - condition_extra)
            if changing:
                for row in range(self.rowCount()):
                    cell = self.cellWidget(row, 0)
                    if cell is not None:
                        cell._compact_content.setVisible(compact)
                        cell.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not compact)
                self.doItemsLayout()
                item = self.item(self.currentRow(), 0) if self.currentRow() >= 0 else None
                current_id = item.data(Qt.ItemDataRole.UserRole) if item else None
                if not moved and self._generation == generation and current_id == selected_id:
                    scroll.setValue(scroll_value)
                self.viewport().update()
        finally:
            if scroll is not None and note_scroll is not None:
                try:
                    scroll.valueChanged.disconnect(note_scroll)
                except (RuntimeError, TypeError):
                    pass
            self._arranging = False

    def _mark_enabled_cell(self, row, active):
        cell = self.cellWidget(row, 1) if row >= 0 else None
        checkbox = cell.findChild(_StrategyCheckBox) if cell else None
        if checkbox is not None:
            checkbox.set_table_current_focus(active)
        return checkbox

    def _current_cell_changed(self, row, column, old_row, old_column):
        if old_column == 1:
            self._mark_enabled_cell(old_row, False)
        if column == 1:
            self._mark_enabled_cell(row, self.hasFocus())

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if (event.reason() == Qt.FocusReason.BacktabFocusReason
                and not getattr(self, '_focus_within_table', False)):
            controls = self._row_focus_controls()
            if controls:
                controls[-1].setFocus(Qt.FocusReason.BacktabFocusReason)
                return
        if self.currentColumn() == 1:
            self._mark_enabled_cell(self.currentRow(), True)

    def focusOutEvent(self, event):
        if self.currentColumn() == 1:
            self._mark_enabled_cell(self.currentRow(), False)
        super().focusOutEvent(event)

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_Space and event.modifiers() == Qt.KeyboardModifier.NoModifier
                and self.currentColumn() == 1):
            event.accept()
            if not event.isAutoRepeat():
                checkbox = self._mark_enabled_cell(self.currentRow(), self.hasFocus())
                if checkbox is not None and checkbox.isEnabled():
                    checkbox.click()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            index = self.indexAt(event.position().toPoint())
            item = self.item(index.row(), 0) if index.isValid() else None
            self._click_scope = (self._generation, item.data(Qt.ItemDataRole.UserRole)) if item else None
        else:
            self._click_scope = None
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            index = self.indexAt(event.position().toPoint())
            item = self.item(index.row(), 0) if index.isValid() else None
            scope = (self._generation, item.data(Qt.ItemDataRole.UserRole)) if item else None
            if scope is None or scope != self._click_scope:
                self._click_scope = None
                event.accept()
                return
            self._click_scope = None
        super().mouseDoubleClickEvent(event)


class ReceptionStrategyOverview(QWidget):
    edit_requested = pyqtSignal(str)
    toggle_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._generation = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = _StrategyTable()
        self.table.setHorizontalHeaderLabels(['策略名称', '启用', '匹配条件', '回复内容', '操作'])
        self.table.setItemDelegateForColumn(0, _StrategyNameDelegate(self.table))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.verticalHeader().hide()
        # Keep rendering bounded for large imports; full text remains in the
        # tooltip and user data, while two-line replies fit comfortably.
        self.table.verticalHeader().setDefaultSectionSize(76)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(66)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 68)
        self.table.update_font_metrics()
        self.table.setStyleSheet('''
            QTableWidget {background:#FFFFFF; color:#142235; border:0;
                selection-background-color:#D6E7F8; selection-color:#142235;}
            QTableWidget::item {border-bottom:1px solid #E8EDF3;}
            QHeaderView::section {background:#ECF4FF; color:#142235; border:0; padding:8px;}
            QWidget#strategy-enabled-cell, QWidget#strategy-actions-cell {
                border-bottom:1px solid #E8EDF3; background:transparent;
            }
        ''')
        self.table.cellDoubleClicked.connect(self._edit_row)
        layout.addWidget(self.table, 1)
        self.empty = QLabel('暂无可显示的策略，可调整筛选条件或新增策略。')
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setStyleSheet('color:#66758A;')
        layout.addWidget(self.empty)

    def _edit_row(self, row, _column):
        item = self.table.item(row, 0)
        if item is not None and self._unique_current_id(item.data(Qt.ItemDataRole.UserRole)):
            self.edit_requested.emit(item.data(Qt.ItemDataRole.UserRole))

    def _unique_current_id(self, rule_id):
        if not isinstance(rule_id, str) or not rule_id:
            return False
        return sum(1 for row in range(self.table.rowCount())
                   if self.table.item(row, 0) is not None
                   and self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == rule_id) == 1

    def _emit_current(self, signal, row, rule_id, generation):
        if generation != self._generation:
            return
        item = self.table.item(row, 0)
        if (item is not None and item.data(Qt.ItemDataRole.UserRole) == rule_id
                and self._unique_current_id(rule_id)):
            signal.emit(rule_id)

    def set_rules(self, rules):
        table = self.table
        # A refresh or filter can reorder rows while the editor has focus.
        # Preserve selection only where the UUID identifies one row on both
        # sides; never retain an index that now belongs to another rule.
        previous_ids = [table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                        for row in range(table.rowCount()) if table.item(row, 0) is not None]
        current = table.currentIndex()
        current_item = table.item(current.row(), 0) if current.isValid() else None
        current_id = current_item.data(Qt.ItemDataRole.UserRole) if current_item else None
        selected = table.selectionModel().selectedRows(0)
        selected_item = table.item(selected[0].row(), 0) if len(selected) == 1 else None
        selected_id = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        original_column = current.column() if current.isValid() else 0
        old_vscroll, old_hscroll = table.verticalScrollBar().value(), table.horizontalScrollBar().value()
        new_ids = [rule['id'] for rule in rules]
        new_id_counts = Counter(rid for rid in new_ids if isinstance(rid, str) and rid)
        def unique(rule_id):
            return (isinstance(rule_id, str) and bool(rule_id)
                    and previous_ids.count(rule_id) == 1 and new_ids.count(rule_id) == 1)
        self._generation += 1
        generation = self._generation
        table._generation = generation
        blocker = QSignalBlocker(table)
        self.table.setRowCount(len(rules))
        self.empty.setText('暂无可显示的策略，可调整筛选条件或新增策略。')
        self.empty.setVisible(not rules)
        for row, rule in enumerate(rules):
            rule_id = rule['id']
            # Rule names are not unique; describe the visible position to
            # assistive technology without exposing internal identifiers.
            spoken_identity = f"{rule['name']}（当前列表第 {row + 1} 条）"
            name = QTableWidgetItem(rule['name'])
            name.setData(Qt.ItemDataRole.UserRole, rule_id)
            scope = rule.get('shop_id') or '全部店铺'
            name.setToolTip(_literal_tooltip(f"{rule['name']}\n平台：{rule['platform']}；店铺：{scope}\n优先级：{rule['priority']}"))
            self.table.setItem(row, 0, name)
            enabled = _StrategyCheckBox()
            enabled.setFixedSize(22, 22)
            enabled._strategy_focus_scope = (row, rule_id, generation)
            enabled.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            enabled.installEventFilter(self.table)
            enabled.setAccessibleName(f"{'停用' if rule['enabled'] else '启用'}策略 {spoken_identity}")
            enabled.setChecked(rule['enabled'])
            actionable = isinstance(rule_id, str) and bool(rule_id) and new_id_counts[rule_id] == 1
            enabled.setEnabled(actionable)
            if not actionable:
                enabled.setToolTip('规则标识缺失或重复，请刷新后核对。')
            enabled.clicked.connect(lambda _checked=False, rid=rule_id, r=row, gen=generation:
                                    self._emit_current(self.toggle_requested, r, rid, gen))
            cell = QWidget()
            cell.setObjectName('strategy-enabled-cell')
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.addWidget(enabled, 0, Qt.AlignmentFlag.AlignCenter)
            self.table.setCellWidget(row, 1, cell)
            modes = {'contains': '包含', 'whole': '整句', 'regex': '正则'}
            mode = modes.get(rule.get('match_mode', 'contains'), '包含')
            condition = '、'.join(rule['keywords'])
            if mode != '包含':
                condition = f'[{mode}] ' + condition
            reply = ('[转人工] ' if rule.get('handoff') else '') + rule['reply']
            condition_tip = _literal_tooltip(f"匹配方式：{mode}；轮次：{rule.get('turn_scope', 'any')}\n"
                             f"关键词：{'、'.join(rule['keywords'])}\n"
                             f"排除词：{'、'.join(rule.get('excluded_keywords', [])) or '无'}\n"
                             f"商品限制：{'、'.join(rule.get('goods_ids', [])) or '无'}")
            reply_tip = _literal_tooltip(('直接回复' if rule['direct_reply'] else 'AI 参考') + '\n' + reply)
            for column, value, tooltip in ((2, condition, condition_tip), (3, reply, reply_tip)):
                preview = value if len(value) <= _PREVIEW_CHAR_LIMIT else value[:_PREVIEW_CHAR_LIMIT] + '…'
                item = QTableWidgetItem(preview)
                item.setData(Qt.ItemDataRole.UserRole, value)
                item.setToolTip(tooltip)
                self.table.setItem(row, column, item)
            compact_cell = QWidget()
            wrapper = QHBoxLayout(compact_cell)
            wrapper.setContentsMargins(0, 0, 0, 0)
            compact_content = QWidget()
            compact_cell._compact_content = compact_content
            wrapper.addWidget(compact_content)
            summary = QVBoxLayout(compact_content)
            summary.setContentsMargins(8, 3, 4, 3)
            summary.setSpacing(0)
            for object_name, value, tip in (
                    ('strategy-compact-name', rule['name'], name.toolTip()),
                    ('strategy-compact-condition', '条件：' + condition, condition_tip),
                    ('strategy-compact-reply', '回复：' + reply, reply_tip)):
                label = _StrategySummaryLabel(value, tip)
                label.setObjectName(object_name)
                label.setStyleSheet('background:transparent;')
                summary.addWidget(label)
            compact_content.setVisible(self.table.compact)
            compact_cell.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not self.table.compact)
            self.table.setCellWidget(row, 0, compact_cell)
            actions = QWidget()
            actions.setObjectName('strategy-actions-cell')
            action_layout = QHBoxLayout(actions)
            action_layout.setContentsMargins(4, 4, 4, 4)
            action_layout.setSpacing(8)
            edit = QPushButton('编辑')
            edit.setEnabled(actionable)
            edit.setAccessibleName('编辑策略 ' + spoken_identity)
            edit.setMinimumHeight(32)
            edit._strategy_focus_scope = (row, rule_id, generation)
            edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            edit.installEventFilter(self.table)
            edit.setStyleSheet('''QPushButton {color:#142235;background:#EAF3FF;
                                               border:1px solid transparent;border-radius:4px;padding:0 6px;}
                                   QPushButton:hover {background:#E8F1FB;}
                                   QPushButton:focus {border:1px solid #3D5BD6;}
                                   QPushButton:disabled {color:#9AA6B4;background:#F3F7FC;border-color:transparent;}''')
            edit.clicked.connect(lambda _checked=False, rid=rule_id, r=row, gen=generation:
                                 self._emit_current(self.edit_requested, r, rid, gen))
            delete = QPushButton('删除')
            delete.setEnabled(actionable)
            delete.setAccessibleName('删除策略 ' + spoken_identity)
            delete.setMinimumHeight(32)
            delete._strategy_focus_scope = (row, rule_id, generation)
            delete.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            delete.installEventFilter(self.table)
            delete.setStyleSheet('''QPushButton {color:#D93025;background:#FFF2F2;
                                                 border:1px solid transparent;border-radius:4px;padding:0 6px;}
                                     QPushButton:hover {background:#FFE7E7;}
                                     QPushButton:focus {border:1px solid #B42318;}
                                     QPushButton:disabled {color:#9AA6B4;background:#F3F7FC;border-color:transparent;}''')
            delete.clicked.connect(lambda _checked=False, rid=rule_id, r=row, gen=generation:
                                   self._emit_current(self.delete_requested, r, rid, gen))
            action_layout.addWidget(edit)
            action_layout.addWidget(delete)
            self.table.setCellWidget(row, 4, actions)
        self.table.arrange_columns()
        table.clearSelection()
        if unique(current_id):
            row = new_ids.index(current_id)
            if table.isColumnHidden(original_column):
                original_column = 0
            table.selectionModel().setCurrentIndex(table.model().index(row, original_column),
                                                   QItemSelectionModel.SelectionFlag.NoUpdate)
        else:
            table.setCurrentCell(-1, -1)
        if unique(selected_id):
            row = new_ids.index(selected_id)
            table.selectionModel().select(table.model().index(row, 0),
                                          QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        table.verticalScrollBar().setValue(old_vscroll)
        table.horizontalScrollBar().setValue(old_hscroll)
        del blocker
        if self.table.currentColumn() == 1:
            self.table._mark_enabled_cell(self.table.currentRow(), self.table.hasFocus())
