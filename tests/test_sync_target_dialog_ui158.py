"""Offscreen sync-choice geometry and target identity with fake shop data."""
import unittest
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import patch
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument, QFont, QFontDatabase, QFontMetrics
from PyQt6.QtWidgets import QDialog, QLabel, QApplication
from qfluentwidgets import PushButton
from tests import test_knowledge_product_filter as fixture

class SyncTargetDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.KnowledgeProductFilterTests.setUpClass()

    def setUp(self):
        app = QApplication.instance()
        self.old_font = app.font()
        font_path = Path(r'C:\Windows\Fonts\msyh.ttc')
        font_id = QFontDatabase.addApplicationFont(str(font_path)) if font_path.is_file() else -1
        self.font_id = font_id
        if font_id >= 0:
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                app.setFont(QFont(families[0], 10))
                self.assertTrue(QFontMetrics(app.font()).inFontUcs4(ord('店')))
        self.fixture=fixture.KnowledgeProductFilterTests(methodName='runTest')
        self.fixture.setUp()
        self.page=self.fixture.page

    def tearDown(self):
        self.fixture.tearDown()
        QApplication.instance().setFont(self.old_font)
        if self.font_id >= 0:
            QFontDatabase.removeApplicationFont(self.font_id)

    def inspect_target(self, name, local_id=1, shop_id_override=None):
        shop_id = shop_id_override or ('shop-a' if local_id == 1 else 'shop-b')
        if shop_id_override is not None:
            self.fixture.service.get_all_shops.return_value[local_id - 1].shop_id = shop_id
            self.page._load_shops()
        if local_id == 2:
            self.page.shop_combo.setCurrentIndex(1)
        shop=Row(id=local_id,channel_id=1,shop_id=shop_id,shop_name=name,
                 accounts=[Row(id=12,user_id='account-a')])
        captured={}
        def inspect(dialog):
            dialog.show()
            dialog.resize(280, 180)
            QApplication.processEvents()
            n=dialog.findChild(QLabel,'sync-target-shop-name')
            i=dialog.findChild(QLabel,'sync-target-shop-id')
            self.assertIsNotNone(n)
            self.assertIsNotNone(i)
            tooltip=QTextDocument();tooltip.setHtml(n.toolTip())
            id_tooltip=QTextDocument();id_tooltip.setHtml(i.toolTip())
            buttons=dialog.findChildren(PushButton)
            captured.update(width=dialog.width(), name=n.accessibleName(), tooltip=tooltip.toPlainText(),
                            text_format=n.textFormat(), identity=i.accessibleName(), id_tooltip=id_tooltip.toPlainText(),
                            buttons=[(b.text(),b.isVisible(),b.width(),b.sizeHint().width()) for b in buttons])
            dialog.hide()
            return QDialog.DialogCode.Rejected
        with patch.object(self.page,'_get_shop_by_id',return_value=shop), \
             patch('ui.Knowledge_ui.QDialog.exec',new=inspect), \
             patch.object(self.page, '_shop_name_platform_map', return_value={local_id: (name, 'pinduoduo')}), \
             patch.object(self.page,'_start_sync') as start, \
             patch.object(self.page,'_show_message'):
            self.page._on_sync_clicked()
        start.assert_not_called()
        self.assertLessEqual(captured['width'],640)
        self.assertEqual(captured['name'],'店铺：'+name)
        self.assertEqual(captured['tooltip'],'店铺：'+name)
        self.assertEqual(captured['text_format'],Qt.TextFormat.PlainText)
        self.assertEqual(captured['identity'],f'店铺标识：{shop_id} · 本地记录：{local_id}')
        self.assertEqual(captured['id_tooltip'],captured['identity'])
        self.assertEqual(len(captured['buttons']),2)
        self.assertTrue(all(visible and width>=hint for _,visible,width,hint in captured['buttons']))
        self.assertTrue(any('覆盖已提取知识' in text for text,_,_,_ in captured['buttons']))

    def test_long_name_does_not_expand_dialog(self):
        self.inspect_target('超长测试店铺'*70)

    def test_html_like_name_remains_literal(self):
        self.inspect_target('<b>同名店</b> &amp; [A]')

    def test_same_name_distinct_id_remains_identifiable(self):
        for shop in self.fixture.service.get_all_shops.return_value:
            shop.shop_name = '同名店'
        self.page._load_shops()
        self.inspect_target('同名店', local_id=1)
        self.inspect_target('同名店', local_id=2)

    def test_long_store_id_is_accessible_without_expanding_dialog(self):
        self.inspect_target('同名店', shop_id_override='official-'+'1'*180)
