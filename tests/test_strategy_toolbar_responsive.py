"""Responsive toolbar checks with a temporary rules file and mock shop registry."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtWidgets import QApplication, QFileDialog
from PyQt6.QtTest import QTest
from core.reception_reply_strategies import ReceptionReplyStrategyStore
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class StrategyToolbarResponsiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ReceptionReplyStrategyStore(Path(self.temp.name) / 'rules.json')
        self.rule = self.store.save_rule({'name': '演示规则', 'keywords': ['咨询'], 'reply': '演示内容'})
        host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: []))
        self.ui = ReceptionStrategyEditorUI(host, store=self.store)
        self.ui.show()
        self.app.processEvents()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def test_toolbar_reflows_without_losing_search_or_draft(self):
        self.ui._overview_edit(self.rule['id'])
        self.ui.reply_edit.setPlainText('未保存草稿')
        self.ui.search.setText('演示')
        original = self.store.path.read_bytes()
        for width in (500, 1100, 500):
            with self.subTest(width=width):
                self.ui.resize(width, 700)
                QTest.qWait(30)  # allow Qt's posted layout request to settle
                self.assertEqual(self.ui.search.text(), '演示')
                self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存草稿')
                self.assertEqual(self.store.path.read_bytes(), original)
                search = self.ui.search.mapTo(self.ui.toolbar, self.ui.search.rect().topLeft())
                button = self.ui.new_button.mapTo(self.ui.toolbar, self.ui.new_button.rect().topLeft())
                if width < 700:
                    self.assertGreater(button.y(), search.y())
                else:
                    self.assertLessEqual(abs(button.y() - search.y()), 2)
                    self.assertGreater(button.x(), search.x())
                for control in (self.ui.search, self.ui.new_button, self.ui.import_button,
                                self.ui.export_button, self.ui.refresh_button):
                    point = control.mapTo(self.ui.toolbar, control.rect().topLeft())
                    self.assertTrue(self.ui.toolbar.rect().contains(point))
                    self.assertTrue(self.ui.toolbar.rect().contains(point + control.rect().bottomRight()))

    def test_existing_toolbar_buttons_dispatch(self):
        with patch.object(QFileDialog, 'getOpenFileName', return_value=('', '')) as open_file, \
                patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')) as save_file, \
                patch.object(self.store, 'list_rules', wraps=self.store.list_rules) as list_rules:
            self.ui.import_button.click()
            self.ui.export_button.click()
            self.ui.refresh_button.click()
            open_file.assert_called_once()
            save_file.assert_called_once()
            self.assertTrue(list_rules.called)
        self.ui.new_button.click()
        self.assertEqual(self.ui.content_stack.currentIndex(), 1)


if __name__ == '__main__':
    unittest.main()
