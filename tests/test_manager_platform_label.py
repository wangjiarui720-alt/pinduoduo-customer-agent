"""Store manager platform labels use OneDesk's display names without changing bindings."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from PyQt6.QtCore import Qt
from tests import test_reception_shop_manager as fixture
from ui import reception_shop_manager as manager

class ManagerPlatformLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopManagerTests.setUpClass()
        cls.app = fixture.ReceptionShopManagerTests.app

    def setUp(self):
        self.fx = fixture.ReceptionShopManagerTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.ui.resize(1100, 700)
        self.ui.show()
        self.app.processEvents()

    def item(self, session):
        return self.ui.table.item(self.fx.row(session['session_id']), 0)

    def test_eliding_label_preserves_literal_text_after_update(self):
        from PyQt6.QtGui import QTextDocument
        document = QTextDocument()
        label = manager._ElidingLabel('<b>店铺</b> &amp;')
        document.setHtml(label.toolTip())
        self.assertEqual(document.toPlainText(), '<b>店铺</b> &amp;')
        label.set_full_text('<img src="bad">\n状态')
        document.setHtml(label.toolTip())
        self.assertEqual(document.toPlainText(), '<img src="bad">\n状态')
        self.assertEqual(label.accessibleName(), '<img src="bad">\n状态')
        label.deleteLater()

    def test_builtin_labels_search_and_selection_remain_bound(self):
        fx=self.fx; ui=self.ui
        sid_a=fx.a['session_id']; sid_b=fx.b['session_id']
        fx.host.open_session(sid_a)
        before_calls=list(fx.host.open_calls)
        ui.table.selectRow(fx.row(sid_b)); self.app.processEvents()
        self.assertEqual(self.item(fx.b).text(), '抖音飞鸽')
        self.assertEqual(self.item(fx.a).text(), '拼多多')
        for sess in (fx.a,fx.b):
            item=self.item(sess)
            self.assertEqual(item.data(Qt.ItemDataRole.UserRole),sess['session_id'])
            self.assertFalse(item.icon().isNull())
            self.assertIn(item.text(),item.toolTip())
        self.assertEqual(ui.platform_filter.findData('douyin')>=0,True)
        self.assertEqual(ui.platform_filter.itemText(ui.platform_filter.findData('douyin')), '抖音飞鸽')
        ui.search_edit.setText('抖音飞鸽'); self.app.processEvents()
        self.assertEqual(ui.table.rowCount(),0)
        ui.search_edit.setText(fx.b['display_name']); self.app.processEvents()
        self.assertEqual(ui.table.rowCount(),1)
        self.assertEqual(ui.table.item(0,0).data(Qt.ItemDataRole.UserRole),sid_b)
        self.assertEqual(ui.table.item(0,0).text(),'抖音飞鸽')
        self.assertEqual(ui._selected_sid(),sid_b)
        self.assertEqual(fx.host.current_session_id,sid_a)
        self.assertEqual(fx.host.open_calls,before_calls)
        ui.search_edit.clear();self.app.processEvents()
        ui.platform_filter.setCurrentIndex(ui.platform_filter.findData('douyin'));self.app.processEvents()
        self.assertEqual(ui.table.rowCount(),1)
        self.assertEqual(ui.table.item(0,0).data(Qt.ItemDataRole.UserRole),sid_b)
        self.assertEqual(fx.registry.path.read_bytes(),fx.before)

    def test_custom_and_unknown_names_preserved(self):
        self.assertEqual(manager._manager_platform_name({'platform':'douyin','platform_name':'自定义抖音'}),'自定义抖音')
        self.assertEqual(manager._manager_platform_name({'platform':'other','platform_name':'抖音'}),'抖音')
        self.assertEqual(manager._manager_platform_name({'platform':'unknown','platform_name':'长名称'}),'长名称')
        self.assertEqual(manager._manager_platform_name({'platform':'unknown'}),'unknown')
        self.fx.registry._platforms['douyin']['name']='自定义抖音'
        self.ui.refresh_sessions();self.app.processEvents()
        self.assertEqual(self.item(self.fx.b).text(),'自定义抖音')
        self.assertEqual(self.ui.platform_filter.itemText(self.ui.platform_filter.findData('douyin')),'自定义抖音')
        self.assertEqual(self.item(self.fx.b).data(Qt.ItemDataRole.UserRole),self.fx.b['session_id'])
        self.assertEqual(self.fx.registry.path.read_bytes(),self.fx.before)

if __name__=='__main__': unittest.main()

