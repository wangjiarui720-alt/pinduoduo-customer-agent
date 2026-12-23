"""Knowledge tooltips must show user-authored text literally."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QApplication
from ui.Knowledge_ui import KnowledgeUI


def rendered(tooltip):
    document = QTextDocument()
    document.setHtml(tooltip)
    return document.toPlainText()


class KnowledgeLiteralTooltipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='假店', channel_id=1, shop_id='fake-shop')]
        self.service.get_all_tags.return_value = []
        self.service.list_products_by_shop.return_value = []
        self.case = Row(id=91, shop_id=1, title='同名案例', content='<b>原文</b> &amp;\n第二行',
                        tags='', enabled=True, created_at=None, updated_at=None)
        self.rule = Row(id=7, section_title='规则', scenario='场景',
                        aliases='<b>买家问法</b> &amp;|第二种问法',
                        answer='<img src="fake"> &amp;\n处理口径', enabled=True, updated_at=None)
        self.service.list_customer_service_with_disabled.return_value = [self.case]
        self.service.list_base_rules.return_value = [self.rule]
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_case_tooltip_preserves_content_and_row_identity(self):
        self.page._switch_to_cs_tab()
        self.assertEqual(rendered(self.page.cs_table.item(0, 1).toolTip()), self.case.content)
        self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.case.id)
        self.assertEqual(self.page.cs_table.item(0, 3).text(), '启用')
        self.service.update_customer_service.assert_not_called()
        self.service.delete_customer_service.assert_not_called()

    def test_shop_tooltip_displays_markup_in_the_shop_name_as_text(self):
        self.service.get_all_shops.return_value[0].shop_name = "<b>店铺</b> &amp;"
        self.page._load_shops()
        combo = self.page.shop_combo
        self.assertIn("<b>店铺</b> &amp;", combo.currentText())
        self.assertEqual(rendered(combo.toolTip()), combo.currentText())
        self.assertEqual(combo.accessibleDescription(), combo.currentText())
        self.assertEqual(combo.accessibleName(), f"当前知识库店铺：{combo.currentText()}")

    def test_global_rule_tooltips_preserve_aliases_answer_and_identity(self):
        self.page._switch_to_base_rules_tab()
        self.assertEqual(rendered(self.page.base_rules_table.item(0, 1).toolTip()), self.rule.aliases)
        self.assertEqual(rendered(self.page.base_rules_table.item(0, 2).toolTip()), self.rule.answer)
        self.assertEqual(self.page.base_rules_table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.rule.id)
        self.service.update_base_rule.assert_not_called()


if __name__ == '__main__':
    unittest.main()
