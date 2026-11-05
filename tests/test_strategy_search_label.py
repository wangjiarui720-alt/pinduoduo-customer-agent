"""Visible search context and existing filtering with isolated rule data."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.reception_reply_strategies import ReceptionReplyStrategyStore
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class StrategySearchLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ReceptionReplyStrategyStore(Path(self.tmp.name) / 'rules.json')
        self.rule = self.store.save_rule({'name': '规则示例', 'keywords': ['咨询'], 'reply': '答复'})
        host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: []))
        self.ui = ReceptionStrategyEditorUI(host, store=self.store)
        self.ui.show()
        self.app.processEvents()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_visible_label_buddy_and_responsive_layout_preserve_draft(self):
        self.ui._overview_edit(self.rule['id'])
        self.ui.reply_edit.setPlainText('未保存的答复')
        self.ui.search.setFocus()
        QTest.keyClicks(self.ui.search, 'abc')
        self.assertEqual(self.ui.search.text(), 'abc')
        self.assertIs(self.ui.search_label.buddy(), self.ui.search)
        self.assertEqual(self.ui.search.accessibleName(), '搜索规则名称、关键词或回复内容')
        for width in (500, 1100, 500):
            self.ui.resize(width, 700)
            QTest.qWait(30)
            label = self.ui.search_label
            pos = label.mapTo(self.ui.toolbar, label.rect().topLeft())
            self.assertTrue(label.isVisible())
            self.assertTrue(self.ui.toolbar.rect().contains(pos))
            self.assertTrue(self.ui.toolbar.rect().contains(pos + label.rect().bottomRight()))
            self.assertEqual(self.ui.search.text(), 'abc')
            self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存的答复')
        self.assertEqual(self.store.list_rules()[0]['reply'], '答复')


if __name__ == '__main__':
    unittest.main()
