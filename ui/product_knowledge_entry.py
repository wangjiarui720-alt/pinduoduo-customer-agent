"""Local product entry and CSV preview for the selected knowledge library."""

import csv
import re
from dataclasses import dataclass
from html import escape
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                             QHeaderView, QLabel, QLineEdit, QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem,
                             QTabWidget, QTextEdit, QVBoxLayout, QWidget)
from sqlalchemy import select, text

from database.models import Channel, ProductKnowledge, Shop
from ui.knowledge_visual import apply_knowledge_dialog


class ProductEntryError(ValueError):
    """An entry or its destination could not be validated."""


@dataclass(frozen=True)
class ProductEntry:
    goods_id: int
    goods_name: str
    knowledge: str

    @classmethod
    def from_text(cls, identifier, name, knowledge):
        identifier, name, knowledge = (value.strip() for value in (identifier, name, knowledge))
        if not re.fullmatch(r"[0-9]{1,19}", identifier) or not 0 < int(identifier) <= 2**63 - 1:
            raise ProductEntryError("请输入完整的数字商品 ID。")
        if not name or len(name) > 255 or "\x00" in name or "\x00" in knowledge:
            raise ProductEntryError("请输入有效的商品名称和资料，商品名称最多 255 字。")
        return cls(int(identifier), name, knowledge.replace("\r\n", "\n").replace("\r", "\n"))


def read_product_csv(path):
    """Read identifiers as strings to preserve full platform numbers."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as handle:
            return _read_rows(handle)
    except UnicodeDecodeError:
        with open(path, encoding="gb18030", newline="") as handle:
            return _read_rows(handle)


def _read_rows(handle):
    reader = csv.reader(handle, strict=True)
    header = [name.strip().casefold() for name in next(reader, ())]
    aliases = (("商品id", "商品 id", "商品编号", "goods_id"), ("商品名称", "商品名", "goods_name"),
               ("商品知识", "商品资料", "extracted_content"))
    positions = []
    for options in aliases:
        matches = [index for index, name in enumerate(header) if name in options]
        if len(matches) > 1:
            raise ProductEntryError("CSV 表头有重复的商品字段。")
        positions.append(matches[0] if matches else None)
    if any(index is None for index in positions[:2]):
        raise ProductEntryError("CSV 需要包含商品ID和商品名称两列。")

    entries, seen = [], set()
    for row in reader:
        if not any(value.strip() for value in row):
            continue
        if len(row) != len(header):
            raise ProductEntryError(f"CSV 第 {reader.line_num} 行的列数与表头不一致。")
        try:
            entry = ProductEntry.from_text(*(row[index] if index is not None else "" for index in positions))
        except ProductEntryError as error:
            raise ProductEntryError(f"第 {reader.line_num} 行。{error}") from error
        if entry.goods_id in seen:
            raise ProductEntryError(f"CSV 第 {reader.line_num} 行的商品 ID 在文件中重复。")
        seen.add(entry.goods_id)
        entries.append(entry)
    if not entries:
        raise ProductEntryError("CSV 中没有可录入的商品。")
    return entries


def record_product_entries(knowledge, shop_id, identity, platform, entries, *, current):
    """Append records to the exact shop, skipping any existing official product ID."""
    changed = "店铺或页面已变化，请重新打开录入窗口。"
    if not current():
        raise ProductEntryError(changed)
    with knowledge.get_session() as session:
        # Recheck the persisted scope and existing products under the same writer lock.
        session.execute(text("BEGIN IMMEDIATE"))
        destinations = session.execute(select(Shop.id, Shop.channel_id).join(Channel).where(
            Channel.channel_name == platform, Shop.shop_id == identity[1]).limit(2)).all()
        if destinations != [(shop_id, identity[0])] or not current():
            raise ProductEntryError(changed)
        existing = set(session.scalars(select(ProductKnowledge.goods_id).where(ProductKnowledge.shop_id == shop_id)))
        added = []
        for entry in entries:
            if entry.goods_id in existing:
                continue
            added.append(ProductKnowledge(shop_id=shop_id, goods_id=entry.goods_id, goods_name=entry.goods_name,
                                          extracted_content=entry.knowledge or None, learn_status="pending"))
            existing.add(entry.goods_id)
        session.add_all(added)
        session.flush()
        if not current():
            raise ProductEntryError(changed)
        session.commit()
    return len(added), len(entries) - len(added)


class ProductEntryDialog(QDialog):
    def __init__(self, shop_label, save_entries, parent=None):
        super().__init__(parent)
        self.setWindowTitle("录入商品知识")
        self._save_entries = save_entries
        self._csv_entries = []
        self._saving = False
        self.saved_counts = None

        layout = QVBoxLayout(self)
        shop = QLabel(shop_label)
        shop.setObjectName("product-entry-destination")
        shop.setTextFormat(Qt.TextFormat.PlainText)
        shop.setMinimumWidth(0)
        shop.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(shop)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.tabs.addTab(self._manual_page(), "单件录入")
        self.tabs.addTab(self._file_page(), "CSV 导入")
        self.notice = QLabel()
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setStyleSheet("color:#A13B30")
        self.notice.hide()
        layout.addWidget(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(buttons)
        self.tabs.currentChanged.connect(self._tab_changed)
        apply_knowledge_dialog(self)
        self.tabs.setStyleSheet("""
            QTabWidget::pane { background:#FFFFFF; border:1px solid #D7E3F0; border-radius:5px; }
            QTabBar::tab { color:#52657B; background:#F3F7FC; padding:7px 14px;
                margin-right:4px; border:1px solid #D7E3F0;
                border-top-left-radius:5px; border-top-right-radius:5px; }
            QTabBar::tab:selected { color:#294BDA; background:#FFFFFF; border-top:2px solid #4265F5; }
            QTabBar::tab:focus { border-color:#4265F5; }
            QTableWidget { background:#FFFFFF; color:#142235; border:1px solid #D7E3F0;
                gridline-color:#E3EBF5; selection-background-color:#E8F1FB; selection-color:#142235;
                font-size:12px; }
            QHeaderView::section { background:#F3F7FC; color:#142235;
                border:0; border-bottom:1px solid #D7E3F0; padding:4px; font-size:12px; }
        """)
        self._tab_changed(self.tabs.currentIndex())
        self.setMinimumSize(320, 400)
        self.resize(560, 510)

    def _manual_page(self):
        page = QWidget()
        form = QFormLayout(page)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.goods_id = QLineEdit()
        self.goods_id.setAccessibleName("商品 ID")
        self.goods_id.setPlaceholderText("填写平台上的完整商品 ID")
        self.goods_name = QLineEdit()
        self.goods_name.setAccessibleName("商品名称")
        self.knowledge = QTextEdit()
        self.knowledge.setAccessibleName("商品知识")
        self.knowledge.setPlaceholderText("填写已核实的规格、材质或客服问答，可稍后补充")
        form.addRow("商品 ID", self.goods_id)
        form.addRow("商品名称", self.goods_name)
        form.addRow("商品知识", self.knowledge)
        return page

    def _file_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        instructions = QLabel("CSV 表头包含「商品ID」和「商品名称」，可附「商品知识」。已入库的商品会跳过。")
        layout.addWidget(instructions)
        choose = QPushButton("选择 CSV 文件")
        choose.clicked.connect(self._choose_file)
        layout.addWidget(choose, 0, Qt.AlignmentFlag.AlignLeft)
        self.preview_label = QLabel("请选择要导入的文件")
        self.preview_label.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_label.setMinimumWidth(0)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.preview_label)
        self.preview = QTableWidget(0, 3)
        self.preview.setHorizontalHeaderLabels(["商品 ID", "名称", "知识"])
        self.preview.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.preview.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.preview.verticalHeader().hide()
        layout.addWidget(self.preview, 1)
        return page

    def _tab_changed(self, index):
        self.notice.hide()
        self._update_save_button()

    def _update_save_button(self):
        manual = self.tabs.currentIndex() == 0
        count = len(self._csv_entries)
        label = f"导入 {count} 件商品" if count else "导入商品"
        self.save_button.setText("保存商品" if manual else label)
        self.save_button.setEnabled(not self._saving and self.saved_counts is None and (manual or count > 0))

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择商品 CSV", "", "CSV 文件 (*.csv)")
        if not path:
            return
        self.notice.hide()
        self._csv_entries = []
        self._update_save_button()
        self.preview.setRowCount(0)
        self.preview_label.setText("请选择要导入的文件")
        try:
            self._csv_entries = read_product_csv(path)
        except ProductEntryError as error:
            self._show_error(str(error))
            return
        except (OSError, UnicodeError, csv.Error):
            self._show_error("CSV 无法读取，请核对文件编码和表格格式。")
            return
        sample = self._csv_entries[:30]
        self.preview.setRowCount(len(sample))
        for row, entry in enumerate(sample):
            for column, value in enumerate((str(entry.goods_id), entry.goods_name, entry.knowledge)):
                item = QTableWidgetItem(value)
                item.setToolTip('<qt>' + escape(value).replace('\n', '<br>') + '</qt>')
                self.preview.setItem(row, column, item)
        count = len(self._csv_entries)
        suffix = f"，预览前 {len(sample)} 件" if len(sample) < count else ""
        self.preview_label.setText(f"{Path(path).name} · {count} 件商品{suffix}")
        self._update_save_button()

    def _show_error(self, message):
        self.notice.setText(message)
        self.notice.show()

    def reject(self):
        if not self._saving:
            super().reject()

    def closeEvent(self, event):
        if self._saving:
            event.ignore()
        else:
            super().closeEvent(event)

    def _save(self):
        if self._saving or self.saved_counts is not None:
            return
        self._saving = True
        self.save_button.setEnabled(False)
        self.save_button.setText("正在保存…")
        self.cancel_button.setEnabled(False)
        self.tabs.setEnabled(False)
        self.notice.hide()
        try:
            if self.tabs.currentIndex() == 0:
                entries = [ProductEntry.from_text(self.goods_id.text(), self.goods_name.text(),
                                                  self.knowledge.toPlainText())]
            else:
                entries = self._csv_entries
                if not entries:
                    raise ProductEntryError("请先选择并核对 CSV 文件。")
            self.saved_counts = self._save_entries(entries)
        except ProductEntryError as error:
            self._show_error(str(error))
        except Exception:
            self._show_error("保存结果待核对，请先刷新商品列表再操作。")
        finally:
            self._saving = False
            self.cancel_button.setEnabled(True)
            self.tabs.setEnabled(True)
            self._update_save_button()
        if self.saved_counts is not None:
            self.accept()
