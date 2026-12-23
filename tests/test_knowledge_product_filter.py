"""Offline product-list filtering and shop identity; no platform operations."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget, QVBoxLayout
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtTest import QSignalSpy
from qfluentwidgets import PushButton
from ui.Knowledge_ui import KnowledgeUI


def product(goods_id, name, content, shop_id=1):
    return Row(id=goods_id, shop_id=shop_id, goods_id=goods_id, goods_name=name, extracted_content=content,
               learn_status='learned' if content.strip() else 'pending',
               price='¥29', price_min=None, price_max=None, sold_quantity=None, thumb_url=None,
               specifications=None, created_at=None, updated_at=None, last_extracted_at=None)


class KnowledgeProductFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='店铺 A', channel_id=1, shop_id='shop-a'), Row(id=2, shop_name='店铺 B', channel_id=1, shop_id='shop-b')]
        self.service.list_base_rules.return_value = []
        self.products = {1: [product(101, '棉衣 Alpha', '商品知识'), product(102, '棉衣 Beta', '   ')],
                         2: [product(102, '另一家店 Beta', '本店商品知识', shop_id=2)]}
        self.service.list_products_by_shop.side_effect = lambda shop: list(self.products[shop])
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._shop_name_platform_map = Mock(return_value={1: ('店铺 A', 'pinduoduo'), 2: ('店铺 B', 'pinduoduo')})
        self.page._refresh_product_table()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_filters_are_debounced_and_only_read_existing_page_data(self):
        self.assertEqual(self.page.product_table.rowCount(), 2)
        self.assertEqual(self.page.product_table.item(0, 4).text(), '已学习')
        self.assertEqual(self.page.product_table.item(1, 4).text(), '未学习')
        before = self.service.list_products_by_shop.call_count
        self.assertEqual(self.page._product_search_timer.interval(), 300)
        self.assertTrue(self.page._product_search_timer.isSingleShot())
        timeout = QSignalSpy(self.page._product_search_timer.timeout)
        self.page.product_name_search.setText('bEtA')
        self.assertTrue(self.page._product_search_timer.isActive())
        self.assertTrue(timeout.wait(1500), '商品搜索防抖定时器未触发')
        self.assertEqual(self.page.product_table.rowCount(), 1)
        self.assertEqual(self.page.product_table.item(0, 0).text(), '102')
        self.assertEqual(self.page.product_hint_label.text(), '显示 1 / 2 条')
        self.page.product_content_filter.setCurrentIndex(1)
        self.assertEqual(self.page.product_table.rowCount(), 0)
        self.page.product_content_filter.setCurrentIndex(2)
        self.assertEqual(self.page.product_table.rowCount(), 1)
        self.assertEqual(self.service.list_products_by_shop.call_count, before)

    def test_content_indicators_keep_identity_and_correct_status_across_shop_and_filter(self):
        from PyQt6.QtCore import Qt
        table = self.page.product_table
        self.assertEqual(table.item(0, 4).foreground().color().name(), '#13835a')

    def test_same_name_products_keep_individual_identity_with_content_indicators(self):
        from PyQt6.QtCore import Qt
        self.products[1] = [product(101, '同名商品', '有内容'), product(102, '同名商品', '')]
        self.page._refresh_product_table()
        self.page.product_name_search.setText('同名')
        self.page._product_search_timer.stop()
        self.page._render_product_table()
        table = self.page.product_table
        self.assertEqual([table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(2)], [101, 102])
        self.assertEqual([table.item(i, 4).text() for i in range(2)], ['已学习', '未学习'])
        self.assertEqual(table.item(0, 4).background().color().name(), '#e7f7ef')
        self.assertEqual(table.item(1, 4).foreground().color().name(), '#66758a')
        self.assertEqual(table.item(1, 4).background().color().name(), '#f2f4f7')
        self.assertIn('学习状态', table.item(0, 4).toolTip())
        self.page.product_content_filter.setCurrentIndex(2)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 102)
        self.assertEqual(table.item(0, 4).text(), '未学习')
        self.page.product_content_filter.setCurrentIndex(0)
        self.page.product_name_search.clear()
        self.page._product_search_timer.stop()
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 102)
        self.assertEqual(table.item(0, 4).text(), '已学习')
        self.assertEqual(table.item(0, 4).foreground().color().name(), '#13835a')

    def test_filtered_detail_uses_correct_id_and_current_shop(self):
        self.page.product_id_search.setText('102')
        self.page._product_search_timer.stop()
        self.page._render_product_table()
        target = self.products[1][1]
        self.service.get_product_by_goods_id.return_value = target
        with patch('ui.Knowledge_ui.ProductDetailDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
            buttons = self.page.product_table.cellWidget(0, 5).findChildren(PushButton)
            next(button for button in buttons if button.text() == '查看学习信息').click()
        self.service.get_product_by_goods_id.assert_called_once_with(1, 102)
        dialog.assert_called_once_with(target, self.page)
        self.service.delete_product.assert_not_called()

    def test_task_drawer_keeps_learning_bound_to_the_original_shop(self):
        from pathlib import Path
        from PyQt6.QtWidgets import QPlainTextEdit, QPushButton
        from database.product_sync_tasks import ProductSyncTaskStore

        self.service.get_product_by_goods_id.return_value = self.products[1][1]
        with TemporaryDirectory() as folder:
            store = ProductSyncTaskStore(Path(folder) / "tasks.json")
            store.create_task(shop_db_id=2)
            with patch.object(self.page, '_shop_name_platform_map', return_value={
                1: ("店铺 A", "pinduoduo"), 2: ("店铺 B", "douyin"),
            }), patch('ui.Knowledge_ui.LearnWorker') as worker_type, \
                 patch('ui.sync_task_drawer.ProductSyncTaskStore', return_value=store):
                self.page._refresh_product_table()
                worker = worker_type.return_value
                worker.isRunning.return_value = False
                buttons = self.page.product_table.cellWidget(1, 5).findChildren(PushButton)
                next(button for button in buttons if button.text() == '学习').click()
                worker.start.assert_called_once()
                self.page.task_progress_btn.click()
                drawer = self.page._task_drawer
                self.addCleanup(drawer.close)
                drawer.load_tasks()
                self.assertEqual(drawer.table.rowCount(), 2)
                self.assertEqual(drawer.table.item(0, 3).text(), '商品学习')
                expected_shop = '拼多多 · 店铺 A' if drawer.table.isColumnHidden(1) else '店铺 A'
                self.assertEqual(drawer.table.item(0, 0).text(), expected_shop)
                self.assertEqual(drawer.table.item(0, 1).text(), '拼多多')
                drawer.table.selectRow(0)
                task_id = drawer.table.item(0, 0).data(Qt.ItemDataRole.UserRole)

                self.page.shop_combo.setCurrentIndex(1)
                report = worker.learn_finished.connect.call_args.args[0]
                release = worker.finished.connect.call_args_list[0].args[0]
                report(102, True, 'synthetic outcome')
                drawer.load_tasks()
                self.assertEqual(drawer.table.item(0, 4).text(), '进行中')
                release()
                drawer.load_tasks()
                self.assertEqual(self.page.current_shop_id, 2)
                self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), task_id)
                self.assertEqual(drawer.table.item(0, 0).text(), expected_shop)
                self.assertEqual(drawer.table.item(0, 1).text(), '拼多多')
                self.assertEqual(drawer.table.item(0, 4).text(), '待核验')
                self.assertIn('棉衣 Beta', drawer.table.item(0, 2).toolTip())
                self.assertEqual(len(store.list_tasks()), 1)

                self.products[1][1].extracted_content = '本店更新后的面料资料'

                def inspect(dialog):
                    details = dialog.findChild(QPlainTextEdit)
                    self.assertTrue(details.isReadOnly())
                    self.assertIn(task_id, details.toPlainText())
                    view_product = next(button for button in dialog.findChildren(QPushButton)
                                        if button.text() == '查看商品知识')
                    self.service.get_product_by_goods_id.reset_mock()
                    view_product.click()
                    self.service.get_product_by_goods_id.assert_called_once_with(1, 102)
                    self.assertIn('店铺  店铺 A', details.toPlainText())
                    self.assertIn('本店更新后的面料资料', details.toPlainText())
                    self.assertEqual(self.page.current_shop_id, 2)
                    view_product.click()
                    self.assertIn('状态：待核验', details.toPlainText())
                    self.service.get_product_by_goods_id.return_value = self.products[2][0]
                    view_product.click()
                    self.assertIn('无法读取或核对任务原商品', details.toPlainText())
                    self.assertNotIn('另一家店', details.toPlainText())
                    return QDialog.DialogCode.Rejected

                with patch.object(QDialog, 'exec', inspect):
                    drawer.table.itemActivated.emit(drawer.table.item(0, 0))
                self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), task_id)
                drawer.close()

    def test_product_id_requires_complete_identifier(self):
        self.page.product_id_search.setText('10')
        self.page._product_search_timer.stop()
        self.page._render_product_table()
        self.assertEqual(self.page.product_table.rowCount(), 0)
        self.page.product_id_search.setText(' 102 ')
        self.page._product_search_timer.stop()
        self.page._render_product_table()
        self.assertEqual(self.page.product_table.rowCount(), 1)
        self.assertEqual(self.page.product_table.item(0, 0).text(), '102')

    def test_product_row_carries_db_identity_and_rejects_replaced_record(self):
        from PyQt6.QtCore import Qt
        self.assertEqual(self.page.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 101)
        self.service.get_product_by_goods_id.return_value = product(999, '已替换', '内容')
        with patch('ui.Knowledge_ui.QMessageBox.warning') as warning, \
             patch('ui.Knowledge_ui.ProductDetailDialog') as dialog:
            self.page._view_product_identity(1, 101, 101)
        warning.assert_called_once()
        dialog.assert_not_called()

    def test_delete_confirmation_distinguishes_same_named_products_by_id(self):
        target = self.products[1][1]
        target.goods_name = '<b>同名商品</b>'
        self.service.get_product_by_goods_id.return_value = target
        with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.No) as confirm:
            self.page._delete_product_identity(1, 102, 102)
        self.assertIn('&lt;b&gt;同名商品&lt;/b&gt;', confirm.call_args.args[2])
        self.assertIn('商品 ID：102', confirm.call_args.args[2])
        self.assertEqual(confirm.call_args.args[4], QMessageBox.StandardButton.No)
        self.service.delete_product.assert_not_called()

    def test_delete_confirmation_rechecks_shop_before_deleting(self):
        self.service.get_product_by_goods_id.return_value = self.products[1][1]
        def switch_shop(*_args):
            self.page.current_shop_id = 2
            return QMessageBox.StandardButton.Yes
        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=switch_shop), \
             patch.object(self.page, '_show_message') as message:
            self.page._delete_product_identity(1, 102, 102)
        self.service.delete_product.assert_not_called()
        message.assert_called_once()
        self.assertIn('已变化', message.call_args.args[1])

    def test_switch_shop_invalidates_old_cache_and_pending_search(self):
        self.page.product_name_search.setText('Beta')
        self.assertTrue(self.page._product_search_timer.isActive())
        self.page._switch_to_base_rules_tab()
        self.page.shop_combo.setCurrentIndex(1)
        self.assertFalse(self.page._product_search_timer.isActive())
        self.assertEqual(self.page.product_table.rowCount(), 0)
        self.assertEqual(self.page._product_cache, [])
        self.page._switch_to_product_tab()
        self.assertEqual(self.page.current_shop_id, 2)
        self.assertEqual(self.page.product_table.rowCount(), 1)
        self.assertEqual(self.page.product_table.item(0, 1).text(), '另一家店 Beta')
        self.service.list_products_by_shop.assert_called_with(2)

    def test_no_shop_stops_queued_filter_and_cannot_restore_old_products(self):
        self.page.product_name_search.setText('棉衣')
        self.assertTrue(self.page._product_search_timer.isActive())
        self.service.get_all_shops.return_value = []
        self.page._load_shops()
        self.assertIsNone(self.page.current_shop_id)
        self.assertFalse(self.page._product_search_timer.isActive())
        self.page._render_product_table()
        self.assertEqual(self.page.product_table.rowCount(), 0)
        self.assertEqual(self.page._product_cache, [])

    def test_compact_columns_keep_actions_visible_and_restore_on_wide_view(self):
        self.page.resize(480, 650)
        self.page.show()
        self.app.processEvents()
        table = self.page.product_table
        self.assertTrue(table.isColumnHidden(2))
        self.assertTrue(table.isColumnHidden(3))
        self.assertLessEqual(table.columnViewportPosition(5) + table.columnWidth(5), table.viewport().width())
        self.assertIn('价格：¥29', table.item(0, 1).toolTip())
        self.page.resize(1100, 650)
        self.app.processEvents()
        self.assertFalse(table.isColumnHidden(2))
        self.assertFalse(table.isColumnHidden(3))
        self.assertEqual(table.rowCount(), 2)

    def test_clear_confirmation_explains_it_applies_to_whole_shop(self):
        self.page.product_name_search.setText('Beta')
        self.page._product_search_timer.stop()
        self.page._render_product_table()
        with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.No) as confirm:
            self.page._on_clear_clicked()
        self.assertIn('不受当前筛选限制', confirm.call_args.args[2])
        self.assertIn('「店铺 A」', confirm.call_args.args[2])
        self.assertIn('店铺 ID：shop-a', confirm.call_args.args[2])
        self.assertEqual(confirm.call_args.args[4], QMessageBox.StandardButton.No)
        self.service.clear_products_by_shop.assert_not_called()

    def test_product_toolbar_wraps_retry_and_draft_without_losing_controls(self):
        self.page.product_name_search.setText('Alpha')
        self.page._product_search_timer.stop()
        self.page._save_product_scene_draft(1, (1, 'shop-a'), 101, 101, '商品编辑',
                                            {'goods_name': 'demo', 'extracted_content': 'draft'}, '未提交')
        self.page._product_scene_read_error('product')
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.page)
        controls = (self.page.product_entry_btn, self.page.clear_btn,
                    self.page.product_retry_btn, self.page.product_drafts_btn)
        try:
            for width in (1100, 320, 480, 800, 320, 1100):
                with self.subTest(width=width):
                    host.setFixedSize(width, 650)
                    host.show()
                    self.page.show()
                    self.app.processEvents()
                    self.assertEqual(self.page.width(), width)
                    self.assertEqual(self.page._product_toolbar.indexOf(self.page.batch_learn_btn), -1)
                    self.assertFalse(self.page.batch_learn_btn.isVisibleTo(host))
                    self.assertTrue(self.page.sync_btn.isHidden())
                    self.assertFalse(self.page.clear_btn.isEnabled())
                    bounds = []
                    for control in controls:
                        self.assertTrue(control.isVisible())
                        rect = QRect(control.mapTo(host, control.rect().topLeft()), control.size())
                        self.assertTrue(host.rect().contains(rect))
                        self.assertGreaterEqual(control.width(), control.sizeHint().width())
                        self.assertGreater(control.receivers(control.clicked), 0)
                        bounds.append(rect)
                    for index, rect in enumerate(bounds):
                        self.assertTrue(all(not rect.intersects(other) for other in bounds[index + 1:]))
                    self.assertEqual(self.page.product_name_search.text(), 'Alpha')
                    self.assertEqual(self.page._product_search_timer.interval(), 300)
            with patch.object(self.page, '_create_cs_drafts_dialog') as create:
                self.page.product_drafts_btn.click()
                create.assert_called_once_with(1)
                create.return_value.exec.assert_called_once()
            self.service.list_products_by_shop.reset_mock()
            self.page.product_retry_btn.click()
            self.service.list_products_by_shop.assert_called()
            self.assertTrue(self.page.product_retry_btn.isHidden())
            self.assertEqual(self.page.product_name_search.text(), 'Alpha')
        finally:
            host.hide()
            self.page.setParent(None)
            host.deleteLater()

    def test_clear_aborts_if_shop_changes_during_confirmation(self):
        def switch_shop(*_args):
            self.page.current_shop_id = 2
            return QMessageBox.StandardButton.Yes
        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=switch_shop), \
             patch.object(self.page, '_show_message') as message:
            self.page._on_clear_clicked()
        self.service.clear_products_by_shop.assert_not_called()
        self.assertIn('店铺已切换', message.call_args.args[1])

    def test_clear_aborts_after_switching_away_and_back_to_original_shop(self):
        page = self.page

        def switch_shop(*_args):
            page.shop_combo.setCurrentIndex(page.shop_combo.findData(2))
            page.shop_combo.setCurrentIndex(page.shop_combo.findData(1))
            self.assertEqual(page.current_shop_id, 1)
            return QMessageBox.StandardButton.Yes

        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=switch_shop), \
             patch.object(page, '_show_message') as message:
            page._on_clear_clicked()
        self.service.clear_products_by_shop.assert_not_called()
        self.assertIn('店铺已切换', message.call_args.args[1])

    def test_cancel_button_is_enabled_for_a_later_sync(self):
        worker = Mock()
        worker.isRunning.return_value = True
        worker.isFinished.return_value = False
        shop = Row(id=1, channel_id=1, shop_id='shop-a', accounts=[Row(user_id='demo-user')])
        with patch('ui.Knowledge_ui.SyncWorker', return_value=worker), patch.object(self.page, '_show_message'):
            self.page._start_sync(shop, False)
            self.page._on_cancel_sync()
            self.assertFalse(self.page.cancel_sync_btn.isEnabled())
            self.page.product_sync.cancel.assert_called_once()
            finish = worker.sync_finished.connect.call_args.args[0]
            finish(0, 0, True)
            worker.isRunning.return_value = False
            worker.isFinished.return_value = True
            worker.finished.connect.call_args.args[0]()
            self.page._start_sync(shop, False)
            self.assertTrue(self.page.cancel_sync_btn.isEnabled())
        self.assertEqual(worker.start.call_count, 2)

    def test_sync_callbacks_do_not_refresh_another_shop_and_report_origin(self):
        worker = Mock()
        worker.isFinished.return_value = True
        shop = Row(id=1, channel_id=1, shop_id='shop-a', shop_name='店铺 A',
                   accounts=[Row(user_id='demo-user')])
        with patch('ui.Knowledge_ui.SyncWorker', return_value=worker), \
             patch.object(self.page, '_show_message') as message, \
             patch.object(self.page, '_get_shop_by_id', return_value=shop), \
             patch.object(self.page, '_refresh_product_table') as refresh:
            self.page._start_sync(shop, False)
            progress = worker.progress_updated.connect.call_args.args[0]
            finish = worker.sync_finished.connect.call_args.args[0]
            progress(1, 10, 0, '模拟商品', 'saving_basic')
            refresh.assert_called_once()
            self.page.shop_combo.setCurrentIndex(1)
            refresh.reset_mock()
            progress(10, 10, 4, '原店商品', 'saving_basic')
            refresh.assert_not_called()
            self.assertEqual(self.page.progress_label.text(), '原店同步进行中，当前页面不刷新')
            finish(0, 0, False)
            refresh.assert_not_called()
            self.assertIn('店铺 A', message.call_args.args[1])
            self.assertIn('待核对', message.call_args.args[1])
            self.page.shop_combo.setCurrentIndex(0)
            worker = Mock()
            worker.isFinished.return_value = True
            with patch('ui.Knowledge_ui.SyncWorker', return_value=worker):
                self.page._start_sync(shop, False)
            finish = worker.sync_finished.connect.call_args.args[0]
            self.page.shop_combo.setCurrentIndex(1)
            refresh.reset_mock()
            finish(3, 0, True)
            self.assertIn('店铺 A', message.call_args.args[1])
            self.assertIn('可能保留', message.call_args.args[1])
            self.page.shop_combo.setCurrentIndex(0)
            worker = Mock()
            worker.isFinished.return_value = True
            with patch('ui.Knowledge_ui.SyncWorker', return_value=worker):
                self.page._start_sync(shop, False)
            finish = worker.sync_finished.connect.call_args.args[0]
            refresh.reset_mock()
            finish(2, 1, False)
            refresh.assert_called_once()
            self.assertEqual(message.call_args.args[0], 'warning')
            self.assertIn('店铺 A', message.call_args.args[1])
            self.assertIn('报告成功 2', message.call_args.args[1])

    def test_sync_callbacks_do_not_refresh_replacement_with_same_database_id(self):
        worker = Mock()
        worker.isFinished.return_value = True
        shop = Row(id=1, channel_id=1, shop_id='shop-a', shop_name='店铺 A',
                   accounts=[Row(user_id='demo-user')])
        with patch('ui.Knowledge_ui.SyncWorker', return_value=worker), \
             patch.object(self.page, '_show_message') as message, \
             patch.object(self.page, '_get_shop_by_id', return_value=Row(id=1, channel_id=1, shop_id='new-shop', accounts=[Row(user_id='other')])), \
             patch.object(self.page, '_refresh_product_table') as refresh:
            self.page._start_sync(shop, False)
            progress = worker.progress_updated.connect.call_args.args[0]
            finish = worker.sync_finished.connect.call_args.args[0]
            self.service.get_all_shops.return_value = [Row(id=1, shop_name='新店', channel_id=1, shop_id='new-shop')]
            progress(1, 1, 1, '原店商品', 'saving_basic')
            finish(1, 0, False)
            refresh.assert_not_called()
            self.assertIn('店铺 A', message.call_args.args[1])
            self.assertIn('待核对', message.call_args.args[1])
            self.assertNotIn('成功 1', message.call_args.args[1])

    def test_sync_does_not_start_for_replaced_same_id_shop(self):
        shop = Row(id=1, channel_id=1, shop_id='shop-a', accounts=[Row(user_id='demo-user')])
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='新店', channel_id=1, shop_id='new-shop')]
        with patch('ui.Knowledge_ui.SyncWorker') as worker, patch.object(self.page, '_show_message') as message:
            self.page._start_sync(shop, False)
        worker.assert_not_called()
        self.assertIn('未启动同步', message.call_args.args[1])
