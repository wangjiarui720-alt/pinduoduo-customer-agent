"""Strategy column layout against the reference, using fake rule data only."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QApplication, QPushButton, QLabel
from PyQt6.QtGui import QTextDocument
from ui.reception_strategy_overview import ReceptionStrategyOverview


def fake_rule(rid, reply):
    return {'id': rid, 'name': '同名', 'platform': 'douyin', 'shop_id': '', 'priority': 0,
            'enabled': False, 'keywords': ['物流', '发货'], 'reply': reply, 'direct_reply': True}


class StrategyReferenceColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ReceptionStrategyOverview()
        self.view.set_rules([fake_rule('first', '尺码参考。\n请告知您的身高体重。'),
                             fake_rule('second', '请咨询实物参数。')])
        self.view.show()
        self.addCleanup(self.view.close)
        self.app.processEvents()

    def test_reference_name_header_survives_compact_layout_and_retains_scope(self):
        rows = [fake_rule('first', '第一条回复'), fake_rule('second', '第二条回复')]
        rows[1]['shop_id'] = 'synthetic-shop'
        self.view.set_rules(rows)
        table = self.view.table
        for width in (1100, 500, 1100):
            self.view.resize(width, 320)
            self.app.processEvents()
            self.assertEqual(table.horizontalHeaderItem(0).text(), '策略名称')
            self.assertEqual([table.horizontalHeaderItem(i).text() for i in range(1, 5)],
                             ['启用', '匹配条件', '回复内容', '操作'])
            self.assertEqual(table.item(1, 0).data(Qt.ItemDataRole.UserRole), 'second')
            document = QTextDocument()
            document.setHtml(table.item(1, 0).toolTip())
            self.assertIn('synthetic-shop', document.toPlainText())
            self.assertIn('douyin', document.toPlainText())
            self.assertEqual(table.item(1, 3).data(Qt.ItemDataRole.UserRole), '第二条回复')
            if width == 500:
                self.assertTrue(table.compact)
                self.assertTrue(table.isColumnHidden(2))
                self.assertTrue(table.isColumnHidden(3))
                cell = table.cellWidget(1, 0)
                self.assertIsNotNone(cell.findChild(QLabel, 'strategy-compact-condition'))
                self.assertIsNotNone(cell.findChild(QLabel, 'strategy-compact-reply'))

    def test_wide_layout_prioritizes_reply_without_changing_rule_identity(self):
        self.view.resize(1100, 320)
        self.app.processEvents()
        table = self.view.table
        widths = [table.columnWidth(i) for i in range(5)]
        self.assertEqual(widths[1], 68)
        self.assertEqual(widths[4], 132)
        self.assertGreater(widths[3], widths[0])
        self.assertGreater(widths[3], widths[2])
        self.assertLess(widths[0], 220)
        self.assertGreater(widths[3], 400)
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        self.assertEqual(table.item(1, 0).data(Qt.ItemDataRole.UserRole), 'second')
        self.assertEqual(table.item(0, 3).data(Qt.ItemDataRole.UserRole), '尺码参考。\n请告知您的身高体重。')
        document = QTextDocument()
        document.setHtml(table.item(0, 3).toolTip())
        self.assertIn('尺码参考。\n请告知您的身高体重。', document.toPlainText())

    def test_narrow_combines_identity_and_actions_and_preserves_selection_on_resize(self):
        table = self.view.table
        self.view.resize(500, 320)
        self.app.processEvents()
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        self.assertTrue(table.isColumnHidden(2))
        self.assertTrue(table.isColumnHidden(3))
        table.setCurrentCell(1, 0)
        table.selectRow(1)
        selected_id = table.item(table.currentRow(), 0).data(Qt.ItemDataRole.UserRole)
        table.horizontalScrollBar().setValue(table.horizontalScrollBar().maximum())
        self.app.processEvents()
        action_cell = table.cellWidget(1, 4)
        buttons = action_cell.findChildren(QPushButton)
        for button in buttons:
            top_left = button.mapTo(table.viewport(), QPoint(0, 0))
            self.assertTrue(table.viewport().rect().contains(top_left))
            self.assertTrue(table.viewport().rect().contains(top_left + QPoint(button.width() - 1, button.height() - 1)))
        emitted = Mock()
        self.view.edit_requested.connect(emitted)
        next(button for button in buttons if button.text() == '编辑').click()
        emitted.assert_called_once_with('second')
        self.view.resize(1100, 320)
        self.app.processEvents()
        self.assertEqual(table.item(table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), selected_id)
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)

    def test_vertical_scroll_and_resize_keep_operations_reachable(self):
        table = self.view.table
        self.view.set_rules([fake_rule(str(i), '回复内容') for i in range(40)])
        for width in (860, 500, 1100, 860):
            self.view.resize(width, 250)
            self.app.processEvents()
            self.assertGreater(table.verticalScrollBar().maximum(), 0)
            if table.compact:
                self.assertTrue(table.isColumnHidden(3))
                self.assertEqual(table.horizontalScrollBar().maximum(), 0)
            else:
                self.assertGreaterEqual(table.columnWidth(3), 300)
            bar = table.horizontalScrollBar()
            bar.setValue(bar.maximum())
            self.app.processEvents()
            self.assertLessEqual(table.columnViewportPosition(4) + table.columnWidth(4), table.viewport().width())
            self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), '0')


if __name__ == '__main__':
    unittest.main()
