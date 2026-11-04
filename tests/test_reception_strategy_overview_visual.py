"""Read-only overview formatting and rule identity in isolation."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QPushButton
from ui.reception_strategy_overview import ReceptionStrategyOverview


def rule(rule_id, reply):
    return {'id': rule_id, 'name': '同名', 'platform': 'douyin', 'shop_id': '', 'priority': 0,
            'enabled': False, 'keywords': ['物流', '发货'], 'reply': reply, 'direct_reply': True}


class StrategyOverviewVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ReceptionStrategyOverview()
        self.view.resize(500, 300)
        self.view.show()
        self.addCleanup(self.view.close)

    def test_multiline_is_preserved_and_actions_use_rule_id(self):
        first = '你好，欢迎咨询。\n请告诉我商品尺码。'
        self.view.set_rules([rule('first', first), rule('second', '第二条')])
        self.app.processEvents()
        item = self.view.table.item(0, 3)
        self.assertEqual(item.text(), first)
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), first)
        self.assertIn(first, item.toolTip())
        self.assertTrue(self.view.table.wordWrap())
        self.assertLessEqual(self.view.table.rowHeight(0), 80)
        edit = Mock()
        self.view.edit_requested.connect(edit)
        actions = self.view.table.cellWidget(1, 4)
        next(button for button in actions.findChildren(QPushButton) if button.text() == '编辑').click()
        edit.assert_called_once_with('second')

    def test_extremely_long_reply_has_bounded_preview_and_full_source(self):
        value = ('很长的回复内容\n' * 5000)
        self.view.set_rules([rule('long', value)])
        item = self.view.table.item(0, 3)
        self.assertLessEqual(len(item.text()), 513)
        self.assertTrue(item.text().endswith('…'))
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), value)
        self.assertTrue(item.toolTip().endswith(value))
        self.assertEqual(self.view.table.rowHeight(0), 76)


if __name__ == '__main__':
    unittest.main()
