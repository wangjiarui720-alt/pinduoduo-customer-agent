"""Long store names remain literal in the management table tooltip."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QLabel

from tests import test_reception_shop_manager as fixture


class ShopManagerNameTooltipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopManagerTests.setUpClass()
        cls.app = fixture.ReceptionShopManagerTests.app

    def setUp(self):
        self.fx = fixture.ReceptionShopManagerTests("runTest")
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)

    def test_literal_names_follow_rows_after_selection_and_refresh(self):
        prefix = "相同名称" * 12
        names = (prefix + "<b>甲</b>&amp;", prefix + "<img src=x>乙&")
        sessions = [self.fx.registry.create("douyin", name) for name in names]
        before = self.fx.registry.path.read_bytes()
        self.fx.ui.refresh_sessions()
        self.fx.choose(sessions[1]["session_id"])
        self.fx.ui.refresh_sessions()

        for session, expected in zip(sessions, names):
            row = self.fx.row(session["session_id"])
            box = self.fx.ui.table.cellWidget(row, 1)
            # _ElidingLabel：text() 是省略显示（ElideRight），完整字面在
            # accessibleName/tooltip——字面渲染以 tooltip 全文 + 无 HTML
            # 展开断言（PlainText，标签字符原样保留）。
            label = next(label for label in box.findChildren(QLabel)
                         if label.accessibleName() == expected)
            doc = QTextDocument()
            doc.setHtml(label.toolTip())
            self.assertEqual(doc.toPlainText(), expected)
            self.assertTrue(label.text().startswith(expected[:len(expected) // 2]))

        self.assertEqual(self.fx.ui._selected_sid(), sessions[1]["session_id"])
        self.assertEqual(self.fx.host.open_calls, [])
        self.assertEqual(self.fx.registry.path.read_bytes(), before)

    def test_table_item_tooltips_preserve_markup_like_store_and_operator(self):
        name = '<b>同名店</b> &amp;'
        operator = '<b>客服甲</b>&amp;'
        session = self.fx.registry.create('douyin', name)
        self.fx.registry.bind_verified_identity(session['session_id'], {
            'success': True, 'platform': 'douyin',
            'shop_id': 'fake-shop-a', 'user_id': operator,
        })
        before = self.fx.registry.path.read_bytes()
        self.fx.ui.refresh_sessions()
        self.fx.choose(session['session_id'])
        for width in (1000, 480):
            self.fx.ui.resize(width, 525)
            self.app.processEvents()
            row = self.fx.row(session['session_id'])
            for column in (1, 2):
                item = self.fx.ui.table.item(row, column)
                doc = QTextDocument()
                doc.setHtml(item.toolTip())
                self.assertEqual(doc.toPlainText(), item.text())
            self.assertEqual(self.fx.ui._selected_sid(), session['session_id'])
        self.assertEqual(self.fx.host.open_calls, [])
        self.assertEqual(self.fx.registry.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
