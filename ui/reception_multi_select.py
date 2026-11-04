"""Searchable multi-select for merchant-owned lists; changes stay in memory."""
import re

from PyQt6.QtCore import Qt, QEvent, QSignalBlocker, pyqtSignal, QRect
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import (QWidget, QFrame, QVBoxLayout, QHBoxLayout, QPushButton,
                            QLineEdit, QListWidget, QListWidgetItem, QLabel, QSizePolicy, QStyle, QStyleOption)


COMMON_COURIERS = ("顺丰", "中通", "申通", "圆通", "韵达", "极兔", "邮政EMS", "京东物流", "德邦")


class _SelectButton(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOption()
        option.initFrom(self)
        option.rect = QRect(self.width() - 23, self.height() // 2 - 4, 10, 8)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorArrowDown, option, painter, self)
        painter.end()


class ReceptionMultiSelect(QWidget):
    selection_changed = pyqtSignal(list)

    def __init__(self, values=(), *, options=(), label="项目", split_commas=False, parent=None):
        super().__init__(parent)
        self.label = label
        self.split_commas = split_commas
        self._options = list(dict.fromkeys(options))
        self._selected = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.button = _SelectButton()
        self.button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.button.setAccessibleName(f"搜索、多选或添加{label}")
        self.button.setStyleSheet("QPushButton {text-align:left;padding:7px 28px 7px 10px;min-height:26px;}")
        self.button.clicked.connect(self.open_popup)
        layout.addWidget(self.button)
        self.popup = QFrame(self, Qt.WindowType.Popup)
        self.popup.setObjectName("receptionMultiSelectPopup")
        self.popup.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.popup.setStyleSheet("""
            QFrame#receptionMultiSelectPopup {background:#FFFFFF;border:1px solid #E4E7ED;border-radius:4px;}
            QLabel {background:transparent;color:#2C3E50;font-size:13px;}
            QLineEdit {background:white;color:#2C3E50;padding:6px;border:1px solid #E4E7ED;}
            QListWidget {background:white;color:#2C3E50;border:0;}
            QListWidget::item {padding:7px 4px;}
            QListWidget::item:selected {background:#D6E4FF;color:#3A54CC;}
            QPushButton {background:white;color:#3A54CC;border:1px solid #E4E7ED;padding:6px 10px;}
        """)
        panel = QVBoxLayout(self.popup)
        panel.setContentsMargins(10, 10, 10, 10)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(f"搜索或输入自定义{label}")
        self.search.setAccessibleName(f"搜索{label}")
        self.search.setMaxLength(2400)
        self.add_button = QPushButton("添加并选中")
        self.add_button.setAutoDefault(False)
        self.add_button.clicked.connect(self.add_search)
        self.search.returnPressed.connect(self.add_search)
        top.addWidget(self.search, 1)
        top.addWidget(self.add_button)
        panel.addLayout(top)
        hint = QLabel("候选项不会自动采用，请勾选实际使用的项目。")
        hint.setWordWrap(True)
        panel.addWidget(hint)
        self.options_list = QListWidget()
        self.options_list.setAccessibleName(f"{label}候选项")
        panel.addWidget(self.options_list, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        panel.addWidget(self.status)
        bottom = QHBoxLayout()
        clear = QPushButton("清空选择")
        clear.clicked.connect(lambda: self.set_values([]))
        done = QPushButton("完成选择")
        done.clicked.connect(self.popup.hide)
        bottom.addWidget(clear)
        bottom.addStretch(1)
        bottom.addWidget(done)
        panel.addLayout(bottom)
        self.search.textChanged.connect(self._filter)
        self.options_list.itemChanged.connect(self._item_changed)
        self.set_values(list(values))

    @staticmethod
    def _validated(values):
        result = []
        for value in values:
            if not isinstance(value, str) or not value.strip() or len(value) > 120 or any(ord(c) < 32 or ord(c) == 127 for c in value):
                raise ValueError("每项须为1至120字，不包含控制字符")
            if value.strip() not in result:
                result.append(value.strip())
        if len(result) > 20:
            raise ValueError("最多选择20项")
        return result

    def selected_values(self):
        return list(self._selected)

    def set_values(self, values):
        selected = self._validated(values)
        changed = selected != self._selected
        self._selected = selected
        self._options = list(dict.fromkeys([*self._options, *selected]))
        with QSignalBlocker(self.options_list):
            self.options_list.clear()
            for option in self._options:
                item = QListWidgetItem(option)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if option in selected else Qt.CheckState.Unchecked)
                item.setToolTip(option)
                self.options_list.addItem(item)
        self._update_summary()
        self._filter()
        if changed:
            self.selection_changed.emit(self.selected_values())

    def _update_summary(self):
        full = "、".join(self._selected)
        text = (f"已选 {len(self._selected)} 项 · " + full) if full else f"选择或添加{self.label}"
        self.button.setText(self.button.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(40, self.width() - 42)))
        self.button.setAccessibleDescription(text)
        self.button.setToolTip("\n".join(self._selected) if full else "尚未选择，不会默认采用候选项")

    def _filter(self, *_):
        query = self.search.text().strip().casefold()
        visible = 0
        for index in range(self.options_list.count()):
            item = self.options_list.item(index)
            hidden = bool(query and query not in item.text().casefold())
            item.setHidden(hidden)
            visible += not hidden
        self.status.setText(f"已选 {len(self._selected)} 项 · 找到 {visible} 项" if visible else
                            "没有匹配项；输入名称后点“添加并选中”。")

    def _item_changed(self, item):
        values = self.selected_values()
        if item.checkState() == Qt.CheckState.Checked:
            values.append(item.text())
        else:
            values = [value for value in values if value != item.text()]
        try:
            selected = self._validated(values)
        except ValueError as exc:
            with QSignalBlocker(self.options_list):
                item.setCheckState(Qt.CheckState.Checked if item.text() in self._selected else Qt.CheckState.Unchecked)
            self.status.setText(str(exc))
            return
        self._selected = selected
        self._update_summary()
        self._filter()
        self.selection_changed.emit(self.selected_values())

    def _parse(self, text):
        # A warehouse address may contain commas; do not split it into locations.
        return [value.strip() for value in re.split(r"[\n,，、]+" if self.split_commas else r"\n+", text) if value.strip()]

    def add_search(self):
        values = self._parse(self.search.text())
        if not values:
            return False
        try:
            self.set_values([*self._selected, *values])
        except ValueError as exc:
            self.status.setText(str(exc))
            return False
        self.search.clear()
        return True

    def setPlainText(self, text):
        """Accept previous newline-form drafts without changing their format."""
        self.set_values(self._parse(text))

    def toPlainText(self):
        return "\n".join(self._selected)

    def open_popup(self):
        if not self.isEnabled() or not self.isVisible():
            return
        available = self.screen().availableGeometry()
        width = min(max(360, self.width()), available.width())
        height = min(310, available.height())
        self.popup.resize(width, height)
        point = self.button.mapToGlobal(self.button.rect().bottomLeft())
        x = max(available.left(), min(point.x(), available.right() - width + 1))
        y = point.y() if point.y() + height <= available.bottom() + 1 else point.y() - self.button.height() - height
        self.popup.move(x, max(available.top(), y))
        self.popup.show()
        self.search.setFocus()

    def hideEvent(self, event):
        self.popup.hide()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_summary()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled() and hasattr(self, "popup"):
            self.popup.hide()
        super().changeEvent(event)
