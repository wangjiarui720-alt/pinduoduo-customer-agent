"""Responsive global-rule toolbar with isolated service fixtures."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import Mock, patch
from PyQt6.QtGui import QFontDatabase, QFontMetrics
from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout
from ui.Knowledge_ui import KnowledgeUI


class BaseRuleToolbarLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = []
        self.service.list_base_rules.return_value = []
        self.outer = QWidget()
        layout = QVBoxLayout(self.outer)
        layout.setContentsMargins(0, 0, 0, 0)
        self.draft_hook = patch.object(KnowledgeUI, '_show_base_rule_drafts',
                                       lambda page: setattr(page, '_drafts_opened', True))
        self.draft_hook.start()
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        layout.addWidget(self.page)
        self.page._switch_to_base_rules_tab()

    def tearDown(self):
        self.page.close()
        self.outer.close()
        self.outer.deleteLater()
        self.app.processEvents()
        self.draft_hook.stop()

    def test_fixed_widths_keep_text_and_table_usable(self):
        for width in (320, 480, 800):
            with self.subTest(width=width):
                self.outer.setFixedWidth(width)
                self.outer.resize(width, 600)
                self.outer.show()
                self.app.processEvents()
                self.assertEqual(self.page.width(), width)
                hint = self.page.base_rules_hint
                refresh = self.page.base_rules_refresh_btn
                drafts = self.page.base_rules_drafts_btn
                self.assertGreaterEqual(hint.height(), hint.heightForWidth(hint.width()))
                controls = (hint, refresh, drafts, self.page.base_rules_table)
                for widget in controls:
                    top_left = widget.mapTo(self.outer, widget.rect().topLeft())
                    self.assertGreaterEqual(top_left.x(), 0)
                    self.assertLessEqual(top_left.x() + widget.width(), width)
                for button in (refresh, drafts):
                    self.assertGreaterEqual(button.width(), QFontMetrics(button.font()).horizontalAdvance(button.text()) + 20)
                hint_rect = hint.rect().translated(hint.mapTo(self.outer, hint.rect().topLeft()))
                for button in (refresh, drafts):
                    button_rect = button.rect().translated(button.mapTo(self.outer, button.rect().topLeft()))
                    self.assertFalse(hint_rect.intersects(button_rect))
                self.assertGreater(self.page.base_rules_table.viewport().height(), 80)

    def test_refresh_and_draft_actions_preserve_connections(self):
        self.outer.setFixedWidth(320)
        self.outer.resize(320, 600)
        self.outer.show()
        self.app.processEvents()
        self.service.list_base_rules.reset_mock()
        self.page.base_rules_refresh_btn.click()
        self.service.list_base_rules.assert_called_once_with()
        self.page.base_rules_drafts_btn.click()
        self.assertTrue(self.page._drafts_opened)


if __name__ == '__main__':
    unittest.main()
