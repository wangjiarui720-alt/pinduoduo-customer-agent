"""Store-scoped product/scene reads using mock services only."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch
from PyQt6.QtWidgets import QApplication
from ui.Knowledge_ui import KnowledgeUI


def shop(db_id, platform_id):
    return Row(id=db_id, shop_name=f'店{db_id}', channel_id=7, shop_id=platform_id)


def product(shop_id, goods_id, name):
    return Row(id=goods_id, shop_id=shop_id, goods_id=goods_id, goods_name=name, extracted_content='内容',
               price='29', last_extracted_at=None)


class ProductSceneReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [shop(1, 'old'), shop(2, 'other')]
        self.service.list_base_rules.return_value = []
        self.service.get_all_tags.return_value = []
        self.service.list_customer_service_with_disabled.return_value = []
        self.service.list_products_by_shop.side_effect = lambda sid: [product(sid, sid * 10, f'店{sid}商品')]
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._show_message = Mock()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_mixed_shop_data_is_rejected_in_both_product_views(self):
        p = self.page
        self.service.list_products_by_shop.side_effect = lambda sid: [
            product(sid, 10, 'current'), product(sid + 1, 20, 'other'),
        ]
        p._refresh_product_table()
        self.assertTrue(p._product_read_failed)
        self.assertEqual(p.product_table.rowCount(), 0)

        p._switch_to_scene_tab()
        self.assertTrue(p._scene_read_failed)
        self.assertEqual(p.scene_product_table.rowCount(), 0)

    def test_product_read_failure_retains_error_through_filter_then_retry_empty(self):
        p = self.page
        self.service.list_products_by_shop.side_effect = RuntimeError('fixture')
        p._refresh_product_table()
        self.assertEqual(p.product_table.rowCount(), 0)
        self.assertIn('读取失败', p.product_table.empty_hint.text())
        self.assertIn('商品操作待核验', p.product_sync_scope_label.text())
        self.assertFalse(p.product_retry_btn.isHidden())
        p.product_name_search.setText('missing')
        p._product_search_timer.stop()
        p._render_product_table()
        self.assertIn('读取失败', p.product_hint_label.text())
        self.service.list_products_by_shop.side_effect = None
        self.service.list_products_by_shop.return_value = []
        with patch.object(p, '_shop_name_platform_map', return_value={1: ('店1', 'pinduoduo')}):
            p.product_retry_btn.click()
        self.assertEqual(p.product_table.rowCount(), 0)
        self.assertIn('商品操作范围为「店1」', p.product_sync_scope_label.text())
        self.assertIn('可从拼多多商家后台同步', p.product_sync_scope_label.text())
        self.assertFalse(p.sync_btn.isHidden())
        self.assertIn('本店暂无商品记录', p.product_table.empty_hint.text())
        self.assertTrue(p.product_retry_btn.isHidden())

    def test_product_scope_uses_picker_identity_for_duplicate_shop_names(self):
        p = self.page
        p.resize(340, 640)
        p.show()
        first, second = shop(1, 'old'), shop(2, 'other')
        first.shop_name = second.shop_name = '同名店'
        self.service.get_all_shops.return_value = [first, second]
        with patch.object(p, '_shop_name_platform_map', return_value={
                1: ('同名店', 'pinduoduo'), 2: ('同名店', 'pinduoduo')}):
            p._load_shops()
            p._refresh_product_table()
            self.assertIn('同名店（店铺 old｜记录 1）', p.product_sync_scope_label.text())
            p.shop_combo.setCurrentIndex(1)
            self.assertIn('同名店（店铺 other｜记录 2）', p.product_sync_scope_label.text())
            self.assertNotIn('店铺 old', p.product_sync_scope_label.text())
            self.app.processEvents()
            label = p.product_sync_scope_label
            self.assertTrue(label.isVisible())
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))

    def test_scene_failure_retry_recovers_nonempty_and_search(self):
        p = self.page
        p._switch_to_scene_tab()
        self.service.list_products_by_shop.side_effect = RuntimeError('fixture')
        p._refresh_scene_products()
        self.assertEqual(p.scene_product_table.rowCount(), 0)
        self.assertIn('读取失败', p.scene_product_table.empty_hint.text())
        self.assertFalse(p.scene_retry_btn.isHidden())
        self.service.list_products_by_shop.side_effect = lambda sid: [product(sid, 33, '秋衣')]
        p.scene_retry_btn.click()
        self.assertEqual(p.scene_product_table.item(0, 1).text(), '秋衣')
        p.scene_product_search.setText('not found')
        self.assertFalse(p.scene_product_table.isEnabled())
        from PyQt6.QtTest import QTest
        for _ in range(200):
            if not p._scene_search_timer.isActive():
                break
            QTest.qWait(25)
        self.assertFalse(p._scene_search_timer.isActive())
        self.assertEqual(p.scene_product_table.rowCount(), 0)
        self.assertIn('未找到匹配的商品', p.scene_product_table.empty_hint.text())
        self.assertTrue(p.scene_retry_btn.isHidden())

    def test_scene_retry_keeps_search_and_actions_visible_in_narrow_pane(self):
        page = self.page
        page.resize(340, 640)
        page.show()
        page._switch_to_scene_tab()
        self.service.list_products_by_shop.side_effect = RuntimeError('fixture')
        page._refresh_scene_products()
        page.scene_drafts_btn.show()
        self.app.processEvents()
        search = page.scene_product_search
        self.assertGreaterEqual(search.width(), 100)
        for control in (search, page.scene_retry_btn, page.scene_drafts_btn):
            self.assertTrue(control.isVisible())
            point = control.mapTo(page.scene_tab, control.rect().topLeft())
            self.assertTrue(page.scene_tab.rect().contains(control.rect().translated(point)))
        search.setFocus()
        self.assertTrue(search.hasFocus())

    def test_scene_search_can_clear_and_find_products_by_id_or_name(self):
        p = self.page
        self.service.list_products_by_shop.side_effect = lambda sid: [
            product(sid, 3301, '秋衣'), product(sid, 4402, '冬衣'),
        ]
        p._switch_to_scene_tab()
        field = p.scene_product_search
        self.assertTrue(field.isClearButtonEnabled())
        for keyword, expected_ids in (('3301', ['3301']), ('冬衣', ['4402']), ('', ['3301', '4402'])):
            field.setText(keyword)
            field.returnPressed.emit()
            table = p.scene_product_table
            self.assertEqual([table.item(row, 0).text() for row in range(table.rowCount())], expected_ids)

    def test_scene_enter_runs_pending_search_once(self):
        p = self.page
        self.service.list_products_by_shop.side_effect = lambda sid: [product(sid, 33, '秋衣')]
        p._switch_to_scene_tab()
        self.service.list_products_by_shop.reset_mock()
        p.scene_product_search.setText('秋衣')
        self.assertTrue(p._scene_search_timer.isActive())
        p.scene_product_search.returnPressed.emit()
        self.assertFalse(p._scene_search_timer.isActive())
        self.assertEqual(p.scene_product_table.rowCount(), 1)
        p.scene_product_search.returnPressed.emit()
        self.service.list_products_by_shop.assert_called_once()

    def test_same_id_replacement_is_blocked_until_identity_reload(self):
        p = self.page
        self.service.get_all_shops.return_value = [shop(1, 'replacement')]
        self.service.list_products_by_shop.reset_mock()
        p._refresh_product_table()
        self.assertEqual(p.product_table.rowCount(), 0)
        self.assertFalse(p.product_retry_btn.isHidden())
        self.service.list_products_by_shop.assert_not_called()
        p.product_retry_btn.click()
        self.assertEqual(p._current_shop_identity, (7, 'replacement'))
        self.assertEqual(p.product_table.rowCount(), 1)
        self.assertTrue(p.product_retry_btn.isHidden())

    def test_identity_failure_then_retry_recovers(self):
        p = self.page
        self.service.get_all_shops.side_effect = RuntimeError('fixture')
        p._load_shops()
        self.assertIsNone(p._current_shop_identity)
        self.assertIn('店铺身份待核验', p.shop_combo.accessibleDescription())
        self.assertFalse(p.product_retry_btn.isHidden())
        p._switch_to_scene_tab()
        self.assertEqual(p.scene_product_table.rowCount(), 0)
        self.assertFalse(p.scene_retry_btn.isHidden())
        self.service.get_all_shops.side_effect = None
        p.scene_retry_btn.click()
        self.assertEqual(p.shop_combo.accessibleDescription(), p.shop_combo.currentText())
        self.assertEqual(p.scene_product_table.item(0, 1).text(), '店1商品')
        self.assertTrue(p.scene_retry_btn.isHidden())

    def test_store_switch_during_read_never_overwrites_new_store(self):
        p = self.page
        def nested(sid):
            if sid == 1:
                p.shop_combo.setCurrentIndex(1)
                return [product(1, 10, '旧店商品')]
            return [product(2, 20, '新店商品')]
        self.service.list_products_by_shop.side_effect = nested
        with patch.object(p, '_shop_name_platform_map', return_value={
                1: ('旧店', 'pinduoduo'), 2: ('新店', 'douyin')}):
            p._refresh_product_table()
        self.assertEqual(p.current_shop_id, 2)
        self.assertEqual(p.product_table.item(0, 1).text(), '新店商品')
        self.assertIn('商品操作范围为「新店」', p.product_sync_scope_label.text())
        self.assertNotIn('旧店', p.product_sync_scope_label.text())
        self.assertTrue(p.sync_btn.isHidden())
        self.service.list_products_by_shop.side_effect = lambda sid: [product(sid, sid * 10, f'店{sid}商品')]
        p.shop_combo.setCurrentIndex(0)
        self.service.list_products_by_shop.side_effect = nested
        p._switch_to_scene_tab()
        self.assertEqual(p.current_shop_id, 2)
        self.assertEqual(p.scene_product_table.item(0, 1).text(), '新店商品')

    def test_old_read_exception_does_not_erase_new_store(self):
        p = self.page
        def nested(sid):
            if sid == 1:
                p.shop_combo.setCurrentIndex(1)
                raise RuntimeError('old read failed')
            return [product(2, 20, '新店商品')]
        self.service.list_products_by_shop.side_effect = nested
        p._refresh_product_table()
        self.assertEqual(p.current_shop_id, 2)
        self.assertEqual(p.product_table.item(0, 1).text(), '新店商品')
        self.assertTrue(p.product_retry_btn.isHidden())

    def test_switch_away_and_back_discards_outer_read(self):
        p = self.page
        nested_active = False
        def nested(sid):
            nonlocal nested_active
            if sid == 1 and not nested_active:
                nested_active = True
                p.shop_combo.setCurrentIndex(1)
                p.shop_combo.setCurrentIndex(0)
                return [product(1, 10, '过期结果')]
            return [product(sid, sid * 10, '新鲜结果')]
        self.service.list_products_by_shop.side_effect = nested
        p._refresh_product_table()
        self.assertEqual(p.current_shop_id, 1)
        self.assertEqual(p.product_table.item(0, 1).text(), '新鲜结果')

    def test_same_id_replacement_during_read_discards_result(self):
        p = self.page
        def replace(sid):
            self.service.get_all_shops.return_value = [shop(1, 'replacement')]
            return [product(1, 10, '旧店商品')]
        self.service.list_products_by_shop.side_effect = replace
        p._refresh_product_table()
        self.assertEqual(p.product_table.rowCount(), 0)
        self.assertFalse(p.product_retry_btn.isHidden())


if __name__ == '__main__':
    unittest.main()
