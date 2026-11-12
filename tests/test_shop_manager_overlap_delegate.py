# -*- coding: utf-8 -*-
"""店铺管理表格：选中行 cellWidget 列不再透出底层 item 文本（防文字重叠）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QImage  # noqa: E402
from PyQt6.QtWidgets import (QApplication, QLabel, QTableWidget,  # noqa: E402
                             QTableWidgetItem, QVBoxLayout, QWidget)

from ui.reception_shop_manager import _WidgetCellDelegate  # noqa: E402


def _count_red(image):
    n = 0
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            if c.red() > 180 and c.green() < 80 and c.blue() < 80:
                n += 1
    return n


def _render(use_delegate):
    table = QTableWidget(2, 4)
    table.resize(600, 180)
    for col in range(4):
        table.setColumnWidth(col, 120)
    table.verticalHeader().setDefaultSectionSize(72)
    for row in range(2):
        for col in range(4):
            item = QTableWidgetItem(f"数据R{row}C{col}")
            item.setForeground(QColor("#FF0000"))  # 本应被隐藏的底层文本
            table.setItem(row, col, item)
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            label = QLabel(f"控件R{row}C{col}")
            label.setStyleSheet("color:#000000;")
            lay.addWidget(label)
            table.setCellWidget(row, col, box)
    if use_delegate:
        table.setItemDelegate(_WidgetCellDelegate(table, table))
    table.selectRow(0)
    table.show()
    QApplication.processEvents()
    image = QImage(table.size(), QImage.Format.Format_ARGB32)
    image.fill(QColor("#FFFFFF"))
    table.render(image)
    table.deleteLater()
    return _count_red(image)


class OverlapDelegateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_selected_row_cellwidget_columns_do_not_paint_item_text(self):
        # 不装 delegate 时，cellWidget 下的 item 文本会被选中态重绘（透出）。
        leaked = _render(False)
        self.assertGreater(leaked, 0, "对照组应存在 item 文本透出，才能验证修复")
        # 装 delegate 后，cellWidget 列不再绘制底层 item 文本。
        hidden = _render(True)
        self.assertEqual(hidden, 0, "cellWidget 列仍透出 item 文本（文字重叠未修复）")

    def test_delegate_paint_clears_widget_cell_text(self):
        # 直接验证 delegate 的 paint 对 cellWidget 列清空文本（不再走 super().paint
        # 重新 initStyleOption 覆盖掉清空结果）。
        from PyQt6.QtGui import QPixmap
        from PyQt6.QtGui import QPainter
        from PyQt6.QtWidgets import QStyleOptionViewItem

        table = QTableWidget(1, 2)
        item = QTableWidgetItem("底层文本")
        table.setItem(0, 0, item)
        box = QWidget()
        layout = QVBoxLayout(box)
        label = QLabel("控件")
        layout.addWidget(label)
        table.setCellWidget(0, 0, box)
        table.selectRow(0)
        table.show()
        QApplication.processEvents()
        delegate = _WidgetCellDelegate(table, table)

        # 渲染前 item 文本存在；渲染后（走 delegate）不应残留红色 item 文本。
        image = QImage(table.size(), QImage.Format.Format_ARGB32)
        image.fill(QColor("#FFFFFF"))
        painter = QPainter(image)
        opt = QStyleOptionViewItem()
        delegate.initStyleOption(opt, table.model().index(0, 0))
        opt.rect = table.visualRect(table.model().index(0, 0))
        delegate.paint(painter, opt, table.model().index(0, 0))
        painter.end()
        self.assertEqual(_count_red(image), 0)


if __name__ == "__main__":
    unittest.main()
