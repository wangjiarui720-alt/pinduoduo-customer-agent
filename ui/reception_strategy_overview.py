"""Read-only strategy overview with actions delegated to the existing editor."""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (QAbstractItemView, QHBoxLayout,
                             QHeaderView, QLabel, QPushButton, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)
from qfluentwidgets import CheckBox

_PREVIEW_CHAR_LIMIT = 512


class _StrategyCheckBox(CheckBox):
    """Keep the existing Fluent interaction while lightening the idle outline."""
    def _borderColor(self):
        if self.isEnabled() and not self.isChecked() and not self.isHover and not self.isPressed:
            return QColor('#CBD8E9')
        return super()._borderColor()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.hasFocus() or getattr(self, '_table_current_focus', False):
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor('#315FCE'), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 3, 3)

    def set_table_current_focus(self, active):
        self._table_current_focus = active
        self.update()


class _StrategyTable(QTableWidget):
    """Keep table navigation and expose the current enabled cell to Space."""

    def __init__(self):
        super().__init__(0, 5)
        self.setAccessibleDescription('使用方向键或 Tab 移动到启用列，按空格切换当前策略。')
        self.currentCellChanged.connect(self._current_cell_changed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Keep short labels compact and devote the remaining space to replies,
        # matching the reference layout. Narrow views scroll horizontally
        # instead of compressing the message and operation columns.
        extra = max(0, self.viewport().width() - 860)
        name_extra = extra // 10
        condition_extra = extra // 10
        self.setColumnWidth(0, 160 + name_extra)
        self.setColumnWidth(2, 200 + condition_extra)
        self.setColumnWidth(3, 300 + extra - name_extra - condition_extra)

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


class ReceptionStrategyOverview(QWidget):
    edit_requested = pyqtSignal(str)
    toggle_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = _StrategyTable()
        self.table.setHorizontalHeaderLabels(['策略名称', '启用', '匹配条件', '回复内容', '操作'])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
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
        self.table.setColumnWidth(4, 132)
        self.table.setStyleSheet('''
            QTableWidget {background:#FFFFFF; color:#2C3E50; border:0;
                selection-background-color:#D6E4FF; selection-color:#2C3E50;}
            QTableWidget::item {border-bottom:1px solid #E8EDF3;}
            QHeaderView::section {background:#ECF4FF; color:#2C3E50; border:0; padding:8px;}
            QWidget#strategy-enabled-cell, QWidget#strategy-actions-cell {
                border-bottom:1px solid #E8EDF3; background:transparent;
            }
        ''')
        self.table.cellDoubleClicked.connect(self._edit_row)
        layout.addWidget(self.table, 1)
        self.empty = QLabel('暂无可显示的策略，可调整筛选条件或新增规则。')
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setStyleSheet('color:#7F8C8D;')
        layout.addWidget(self.empty)

    def _edit_row(self, row, _column):
        item = self.table.item(row, 0)
        if item is not None:
            self.edit_requested.emit(item.data(Qt.ItemDataRole.UserRole))

    def set_rules(self, rules):
        self.table.setRowCount(len(rules))
        self.empty.setText('暂无可显示的策略，可调整筛选条件或新增规则。')
        self.empty.setVisible(not rules)
        for row, rule in enumerate(rules):
            rule_id = rule['id']
            # Rule names are not unique; describe the visible position to
            # assistive technology without exposing internal identifiers.
            spoken_identity = f"{rule['name']}（当前列表第 {row + 1} 条）"
            name = QTableWidgetItem(rule['name'])
            name.setData(Qt.ItemDataRole.UserRole, rule_id)
            scope = rule.get('shop_id') or '全部店铺'
            name.setToolTip(f"{rule['name']}\n平台：{rule['platform']}；店铺：{scope}\n优先级：{rule['priority']}")
            self.table.setItem(row, 0, name)
            enabled = _StrategyCheckBox()
            enabled.setFixedSize(22, 22)
            enabled.setAccessibleName(f"{'停用' if rule['enabled'] else '启用'}策略 {spoken_identity}")
            enabled.setChecked(rule['enabled'])
            enabled.clicked.connect(lambda _checked=False, rid=rule_id: self.toggle_requested.emit(rid))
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
            condition_tip = (f"匹配方式：{mode}；轮次：{rule.get('turn_scope', 'any')}\n"
                             f"关键词：{'、'.join(rule['keywords'])}\n"
                             f"排除词：{'、'.join(rule.get('excluded_keywords', [])) or '无'}\n"
                             f"商品限制：{'、'.join(rule.get('goods_ids', [])) or '无'}")
            reply_tip = ('直接回复' if rule['direct_reply'] else 'AI 参考') + '\n' + reply
            for column, value, tooltip in ((2, condition, condition_tip), (3, reply, reply_tip)):
                preview = value if len(value) <= _PREVIEW_CHAR_LIMIT else value[:_PREVIEW_CHAR_LIMIT] + '…'
                item = QTableWidgetItem(preview)
                item.setData(Qt.ItemDataRole.UserRole, value)
                item.setToolTip(tooltip)
                self.table.setItem(row, column, item)
            actions = QWidget()
            actions.setObjectName('strategy-actions-cell')
            action_layout = QHBoxLayout(actions)
            action_layout.setContentsMargins(4, 4, 4, 4)
            action_layout.setSpacing(8)
            edit = QPushButton('编辑')
            edit.setAccessibleName('编辑策略 ' + spoken_identity)
            edit.setFixedHeight(32)
            edit.setStyleSheet('''QPushButton {color:#27466B;background:#EAF3FF;
                                               border:1px solid transparent;border-radius:4px;padding:0 6px;}
                                   QPushButton:hover {background:#DFEBFA;}
                                   QPushButton:focus {border:1px solid #315FCE;}
                                   QPushButton:disabled {color:#9AA6B4;background:#F3F5F8;border-color:transparent;}''')
            edit.clicked.connect(lambda _checked=False, rid=rule_id: self.edit_requested.emit(rid))
            delete = QPushButton('删除')
            delete.setAccessibleName('删除策略 ' + spoken_identity)
            delete.setFixedHeight(32)
            delete.setStyleSheet('''QPushButton {color:#D93025;background:#FFF2F2;
                                                 border:1px solid transparent;border-radius:4px;padding:0 6px;}
                                     QPushButton:hover {background:#FFE7E7;}
                                     QPushButton:focus {border:1px solid #B42318;}
                                     QPushButton:disabled {color:#9AA6B4;background:#F3F5F8;border-color:transparent;}''')
            delete.clicked.connect(lambda _checked=False, rid=rule_id: self.delete_requested.emit(rid))
            action_layout.addWidget(edit)
            action_layout.addWidget(delete)
            self.table.setCellWidget(row, 4, actions)
        if self.table.currentColumn() == 1:
            self.table._mark_enabled_cell(self.table.currentRow(), self.table.hasFocus())
