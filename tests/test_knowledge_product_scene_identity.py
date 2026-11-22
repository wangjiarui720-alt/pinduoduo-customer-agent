"""Mock-only store identity and modal-write checks; no platform or real database."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace as Row
from unittest.mock import MagicMock, Mock, patch
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox
from ui.Knowledge_ui import KnowledgeUI, ProductDetailDialog, SceneKnowledgeEditDialog, SceneKnowledgeListDialog


class ProductSceneIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.old = [Row(id=1, shop_name='old', channel_id=1, shop_id='old-platform')]
        self.new = [Row(id=1, shop_name='new', channel_id=1, shop_id='new-platform')]
        self.service.get_all_shops.return_value = self.old
        self.product = Row(id=7, shop_id=1, goods_id=123, goods_name='name', extracted_content='old',
                           price='', price_min=None, price_max=None, sold_quantity=None, thumb_url=None,
                           specifications=None, created_at=None, updated_at=None, last_extracted_at=None)
        self.service.get_product_by_goods_id.return_value = self.product
        self.service.list_products_by_shop.return_value = [self.product]
        self.service.get_all_tags.return_value = []
        self.service.list_customer_service_with_disabled.return_value = []
        self.session = MagicMock()
        manager = MagicMock()
        manager.__enter__.return_value = self.session
        self.service.get_session.return_value = manager
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._show_message = Mock()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page._cs_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_product_edit_replacement_preserves_raw_draft_without_write(self):
        def accept(dialog):
            dialog.name_edit.setText('  new name  ')
            dialog.content_edit.setPlainText('  new content  ')
            self.service.get_all_shops.return_value = self.new
            return QDialog.DialogCode.Accepted
        with patch.object(ProductDetailDialog, 'exec', accept):
            self.page._view_product_identity(1, 123, 7)
        self.session.commit.assert_not_called()
        draft = self.page._cs_drafts[-1]
        self.assertEqual(draft['shop_identity'], (1, 'old-platform'))
        self.assertEqual(draft['state'], '未提交')
        self.assertEqual(draft['editor_snapshot']['goods_name'], '  new name  ')
        self.assertEqual(draft['editor_snapshot']['extracted_content'], '  new content  ')

    def test_product_edit_normal_writes_once_and_read_failure_keeps_draft(self):
        target = Row(id=7, shop_id=1, goods_id=123, goods_name='name', extracted_content='old')
        self.session.get.return_value = target
        def accept(dialog):
            dialog.name_edit.setText('new')
            return QDialog.DialogCode.Accepted
        with patch.object(ProductDetailDialog, 'exec', accept):
            self.page._view_product_identity(1, 123, 7)
        self.session.commit.assert_called_once()
        self.assertEqual(target.goods_name, 'new')
        self.assertEqual(len(self.page._cs_drafts), 0)
        self.session.commit.reset_mock()
        self.service.get_product_by_goods_id.side_effect = [self.product, RuntimeError('read failure')]
        with patch.object(ProductDetailDialog, 'exec', accept):
            self.page._view_product_identity(1, 123, 7)
        self.session.commit.assert_not_called()
        self.assertEqual(self.page._cs_drafts[-1]['state'], '未提交')

    def test_product_edit_conflicts_and_partial_session_read_preserve_draft(self):
        for outcome in ('changed', 'partial', 'reentry'):
            with self.subTest(outcome=outcome):
                self.product.goods_name = 'name'
                self.product.extracted_content = 'old'
                self.session.commit.reset_mock()
                target = Row(id=7, shop_id=1, goods_id=123, goods_name='name', extracted_content='old')
                self.session.get.return_value = target
                def accept(dialog):
                    dialog.name_edit.setText('  我的名称  ')
                    if outcome == 'changed':
                        self.product.extracted_content = '其他编辑'
                    elif outcome == 'partial':
                        del target.extracted_content
                    else:
                        self.page._shop_view_epoch += 1
                    return QDialog.DialogCode.Accepted
                with patch.object(ProductDetailDialog, 'exec', accept):
                    self.page._view_product_identity(1, 123, 7)
                self.session.commit.assert_not_called()
                self.assertEqual(self.page._cs_drafts[-1]['editor_snapshot']['goods_name'], '  我的名称  ')

    def test_scene_edit_conflicts_partial_read_and_reentrant_switch_preserve_draft(self):
        for outcome in ('disabled', 'changed', 'partial', 'reentry'):
            with self.subTest(outcome=outcome):
                entry = dict(id=33, goods_id=123, section_title='s', sub_intent='i', priority=1, aliases='a', answer='b', enabled=True)
                self.service.list_scene_knowledge_by_goods.return_value = [entry]
                self.service.update_scene_knowledge.reset_mock()
                self.session.get.return_value = Row(id=33, shop_id=1, goods_id=123)
                def edit(dialog):
                    dialog.answer_edit.setPlainText('  我的答案  ')
                    if outcome == 'disabled':
                        entry['enabled'] = False
                    elif outcome == 'changed':
                        entry['answer'] = '其他编辑'
                    elif outcome == 'partial':
                        del entry['enabled']
                    else:
                        self.page._shop_view_epoch += 1
                    return QDialog.DialogCode.Accepted
                with patch.object(SceneKnowledgeListDialog, 'exec', lambda dialog: dialog._edit_entry(0)), \
                     patch.object(SceneKnowledgeEditDialog, 'exec', edit), \
                     patch('ui.Knowledge_ui.QMessageBox.warning'):
                    self.page._open_scene_identity(1, 123, 7, 'presale')
                self.service.update_scene_knowledge.assert_not_called()
                self.assertEqual(self.page._cs_drafts[-1]['editor_snapshot']['answer'], '  我的答案  ')

    def test_clear_and_delete_recheck_identity_after_confirmation(self):
        def confirm(*_):
            self.service.get_all_shops.return_value = self.new
            return QMessageBox.StandardButton.Yes
        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
            self.page._on_clear_clicked()
        self.service.clear_products_by_shop.assert_not_called()
        self.service.get_all_shops.return_value = self.old
        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
            self.page._delete_product_identity(1, 123, 7)
        self.service.delete_product.assert_not_called()

    def test_delete_confirmation_rejects_same_id_product_changes(self):
        original = dict(vars(self.product))
        for field, value in (('goods_name', '更新名称'), ('extracted_content', '更新内容'),
                             ('price', '29'), ('price_min', 1), ('price_max', 2),
                             ('sold_quantity', 3), ('thumb_url', 'new-image'),
                             ('specifications', 'updated specs'), ('created_at', 'replacement'),
                             ('updated_at', 'updated'), ('last_extracted_at', 'extracted')):
            with self.subTest(field=field):
                self.product = Row(**original)
                self.service.get_product_by_goods_id.return_value = self.product
                self.service.delete_product.reset_mock()
                def confirm(*_args, **_kwargs):
                    setattr(self.product, field, value)
                    return QMessageBox.StandardButton.Yes
                with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
                    self.page._delete_product_identity(1, 123, 7)
                self.service.delete_product.assert_not_called()
                self.assertIn('已变化', self.page._show_message.call_args.args[1])

    def test_delete_confirmation_rejects_partial_read_or_shop_epoch_change(self):
        original = dict(vars(self.product))
        for outcome in ('partial', 'shop_epoch'):
            with self.subTest(outcome=outcome):
                self.product = Row(**original)
                self.service.get_product_by_goods_id.return_value = self.product
                self.service.delete_product.reset_mock()
                def confirm(*_args, **_kwargs):
                    if outcome == 'partial':
                        del self.product.specifications
                    else:
                        self.page._shop_view_epoch += 1
                    return QMessageBox.StandardButton.Yes
                with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
                    self.page._delete_product_identity(1, 123, 7)
                self.service.delete_product.assert_not_called()

    def test_delete_rechecks_product_after_final_reentrant_identity_read(self):
        armed = []
        checks = []
        original_identity = self.page._verified_shop_identity
        def identity(shop_id):
            value = original_identity(shop_id)
            if armed:
                checks.append(True)
                if len(checks) == 3:
                    self.product.price = '身份核验期间更新'
            return value
        def confirm(*_args, **_kwargs):
            armed.append(True)
            return QMessageBox.StandardButton.Yes
        with patch.object(self.page, '_verified_shop_identity', side_effect=identity), \
             patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
            self.page._delete_product_identity(1, 123, 7)
        self.assertEqual(len(checks), 3)
        self.service.delete_product.assert_not_called()

    def test_delete_rechecks_shop_epoch_after_snapshot_property_read(self):
        armed = []
        page = self.page
        class ReentrantProduct(Row):
            def __getattribute__(self, name):
                if name == 'price' and armed:
                    armed.clear()
                    page._shop_view_epoch += 1
                return super().__getattribute__(name)
        self.product = ReentrantProduct(**vars(self.product))
        self.service.get_product_by_goods_id.return_value = self.product
        def confirm(*_args, **_kwargs):
            armed.append(True)
            return QMessageBox.StandardButton.Yes
        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
            self.page._delete_product_identity(1, 123, 7)
        self.assertFalse(armed)
        self.service.delete_product.assert_not_called()

    def test_clear_and_delete_write_errors_are_reported_without_retry(self):
        self.service.clear_products_by_shop.side_effect = RuntimeError('uncertain')
        self.service.delete_product.side_effect = RuntimeError('uncertain')
        with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.page._on_clear_clicked()
            self.service.clear_products_by_shop.assert_called_once_with(1)
            self.assertIn('结果未确认', self.page._show_message.call_args.args[1])
            self.page._delete_product_identity(1, 123, 7)
            self.service.delete_product.assert_called_once_with(7)
            self.assertIn('结果未确认', self.page._show_message.call_args.args[1])

    def test_scene_open_blocks_numeric_shop_id_conflict(self):
        self.service.get_all_shops.return_value = self.old + [Row(id=2, shop_name='other', channel_id=2, shop_id='1')]
        self.page._open_scene_identity(1, 123, 7, 'presale')
        self.service.list_scene_knowledge_by_goods.assert_not_called()

    def test_scene_edit_checks_scope_and_retains_draft_on_replacement(self):
        entry = dict(id=33, goods_id=123, section_title='s', sub_intent='i', priority=1, aliases='a', answer='b', enabled=True)
        self.service.list_scene_knowledge_by_goods.return_value = [entry]
        self.session.get.return_value = Row(id=33, shop_id=1, goods_id=123)
        def edit(dialog):
            dialog.answer_edit.setPlainText('  new answer  ')
            self.service.get_all_shops.return_value = self.new
            return QDialog.DialogCode.Accepted
        with patch.object(SceneKnowledgeListDialog, 'exec', lambda dialog: dialog._edit_entry(0)), \
             patch.object(SceneKnowledgeEditDialog, 'exec', edit), \
             patch('ui.Knowledge_ui.QMessageBox.warning'):
            self.page._open_scene_identity(1, 123, 7, 'presale')
        self.service.update_scene_knowledge.assert_not_called()
        draft = self.page._cs_drafts[-1]
        self.assertEqual(draft['shop_identity'], (1, 'old-platform'))
        self.assertEqual(draft['editor_snapshot']['answer'], '  new answer  ')

    def test_scene_edit_normal_writes_once_and_wrong_entry_does_not_write(self):
        entry = dict(id=33, goods_id=123, section_title='s', sub_intent='i', priority=1, aliases='a', answer='b', enabled=True)
        self.service.list_scene_knowledge_by_goods.return_value = [entry]
        self.service.update_scene_knowledge.return_value = True
        self.session.get.return_value = Row(id=33, shop_id=1, goods_id=123)
        with patch.object(SceneKnowledgeListDialog, 'exec', lambda dialog: dialog._edit_entry(0)), \
             patch.object(SceneKnowledgeEditDialog, 'exec', return_value=QDialog.DialogCode.Accepted), \
             patch('ui.Knowledge_ui.QMessageBox.warning'):
            self.page._open_scene_identity(1, 123, 7, 'presale')
            self.service.update_scene_knowledge.assert_called_once()
            self.service.update_scene_knowledge.reset_mock()
            self.session.get.return_value = Row(id=33, shop_id=1, goods_id=456)
            self.page._open_scene_identity(1, 123, 7, 'presale')
            self.service.update_scene_knowledge.assert_not_called()

    def test_scene_success_then_read_failure_clears_stale_content(self):
        entry = dict(id=33, goods_id=123, section_title='s', sub_intent='i', priority=1,
                     aliases='a', answer='old answer', enabled=True)
        self.service.list_scene_knowledge_by_goods.side_effect = [[entry], [entry], RuntimeError('read failed')]
        self.service.update_scene_knowledge.return_value = True
        self.session.get.return_value = Row(id=33, shop_id=1, goods_id=123)
        def run_dialog(dialog):
            dialog._edit_entry(0)
            self.assertEqual(dialog.table.rowCount(), 0)
            self.assertEqual(dialog.entries, [])
            self.assertIn('保存已完成', dialog.detail.toPlainText())
            self.assertIn('读取失败', dialog.detail.toPlainText())
            self.assertNotIn('old answer', dialog.detail.toPlainText())
        with patch.object(SceneKnowledgeListDialog, 'exec', run_dialog), \
             patch.object(SceneKnowledgeEditDialog, 'exec', return_value=QDialog.DialogCode.Accepted):
            self.page._open_scene_identity(1, 123, 7, 'presale')
        self.service.update_scene_knowledge.assert_called_once()


if __name__ == '__main__':
    unittest.main()
