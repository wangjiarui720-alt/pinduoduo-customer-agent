"""Actual Qt entry controls and the original SQLite product schema."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPlainTextEdit
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.reception_reply_engine import _read_local_knowledge
from database.knowledge_service import KnowledgeService
from database.models import Base, Channel, ProductKnowledge, Shop
from database.product_sync_tasks import ProductSyncTaskStore
from ui.Knowledge_ui import KnowledgeUI, ProductActionIconButton
from ui.product_knowledge_entry import ProductEntry, ProductEntryDialog, ProductEntryError, record_product_entries


class ProductKnowledgeEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        engine = create_engine('sqlite:///' + (self.folder / 'knowledge.sqlite3').as_posix())
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.service = KnowledgeService.__new__(KnowledgeService)
        self.service.session_factory = sessionmaker(bind=engine)
        self.service.vector_retriever = None
        with self.service.get_session() as session:
            session.add_all([Channel(id=1, channel_name='douyin'), Channel(id=2, channel_name='pinduoduo')])
            session.add_all([Shop(id=11, channel_id=1, shop_id='same-official-id', shop_name='示例店'),
                             Shop(id=22, channel_id=2, shop_id='same-official-id', shop_name='示例店')])
            session.commit()
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'):
            self.view = KnowledgeUI()
        self.view._show_message = Mock()
        self.view.resize(1024, 720)
        self.view.show()
        self.select(11)

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    def select(self, shop_id):
        picker = self.view.shop_combo
        picker.setCurrentIndex(next(i for i in range(picker.count()) if picker.itemData(i) == shop_id))
        self.app.processEvents()
        self.assertEqual(self.view.current_shop_id, shop_id)

    def product(self, shop_id, goods_id):
        return self.service.get_product_by_goods_id(shop_id, goods_id)

    def test_task_drawer_keeps_filtered_shop_identity_when_lookup_fails(self):
        store = ProductSyncTaskStore(path=self.folder / 'tasks.json')
        task_id = store.create_task(shop_db_id=11)['task_id']
        original_tasks = (self.folder / 'tasks.json').read_bytes()
        with patch('ui.sync_task_drawer.ProductSyncTaskStore', return_value=store):
            self.view.task_progress_btn.click()
        drawer = self.view._task_drawer
        self.addCleanup(drawer.close)
        drawer._platform_filter.setCurrentIndex(drawer._platform_filter.findData('douyin'))
        drawer.table.selectRow(0)
        self.select(22)

        with patch.object(self.service, 'get_session', side_effect=OSError('fixture read failure')):
            drawer._refresh_button.click()
        selected = drawer.table.selectionModel().selectedRows(0)
        self.assertEqual([item.data(Qt.ItemDataRole.UserRole) for item in selected], [task_id])
        self.assertIn('暂显示上次名称和平台', drawer._summary_label.text())

        def inspect(dialog):
            notes = [label.text() for label in dialog.findChildren(QLabel)]
            self.assertTrue(any('暂显示上次名称和平台' in text for text in notes))
            details = dialog.findChild(QPlainTextEdit).toPlainText()
            self.assertIn(f'任务编号：{task_id}', details)
            self.assertIn('知识库店铺编号：11', details)
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, 'exec', inspect):
            drawer._task_details_button.click()

        drawer._refresh_button.click()
        self.assertNotIn('暂显示上次名称和平台', drawer._summary_label.text())
        selected = drawer.table.selectionModel().selectedRows(0)
        self.assertEqual([item.data(Qt.ItemDataRole.UserRole) for item in selected], [task_id])
        self.assertEqual((self.folder / 'tasks.json').read_bytes(), original_tasks)

    def test_narrow_entry_wraps_destination_and_keeps_mode_specific_save(self):
        save = Mock()
        dialog = ProductEntryDialog("抖音飞鸽 · " + "示例服饰店" * 15 + " · 官方店铺 1234567890123456789", save)
        self.addCleanup(dialog.close)
        dialog.resize(320, 480)
        dialog.show()
        self.app.processEvents()
        destination = dialog.findChild(QLabel, "product-entry-destination")
        self.assertEqual(dialog.width(), 320)
        self.assertGreater(destination.height(), destination.fontMetrics().lineSpacing())
        self.assertEqual(dialog.save_button.text(), "保存商品")
        dialog.tabs.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(dialog.width(), 320)
        self.assertEqual(dialog.save_button.text(), "导入商品")
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertEqual(dialog.preview.horizontalScrollBar().maximum(), 0)
        self.assertGreater(dialog.preview.horizontalHeader().sectionSize(2), 0)
        identifier = '7823123445012345678'
        csv_file = self.folder / 'narrow-preview.csv'
        csv_file.write_text(f'商品 ID,商品名称\n{identifier},棉麻衬衫\n', encoding='utf-8-sig')
        with patch('ui.product_knowledge_entry.QFileDialog.getOpenFileName', return_value=(str(csv_file), '')):
            dialog._choose_file()
        self.app.processEvents()
        self.assertEqual(dialog.preview.item(0, 0).text(), identifier)
        self.assertEqual(dialog.width(), 320)
        self.assertGreaterEqual(dialog.preview.columnWidth(0), dialog.preview.sizeHintForColumn(0))
        self.assertLessEqual(dialog.preview.columnWidth(0), dialog.preview.viewport().width())
        save.assert_not_called()

    def test_entry_cannot_close_during_save_and_recovers_after_error(self):
        def write(entries):
            self.assertEqual(entries, [ProductEntry(101, "商品一", "")])
            self.assertFalse(dialog.cancel_button.isEnabled())
            self.assertFalse(dialog.tabs.isEnabled())
            dialog.reject()
            self.assertFalse(dialog.close())
            self.assertTrue(dialog.isVisible())
            raise ProductEntryError("店铺或页面已变化")

        dialog = ProductEntryDialog("抖音 · 示例店", write)
        self.addCleanup(dialog.close)
        dialog.goods_id.setText("101")
        dialog.goods_name.setText("商品一")
        dialog.show()
        dialog.save_button.click()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.cancel_button.isEnabled())
        self.assertTrue(dialog.tabs.isEnabled())
        self.assertEqual(dialog.goods_name.text(), "商品一")
        self.assertIn("店铺或页面已变化", dialog.notice.text())

    def test_manual_entry_reaches_native_knowledge_with_exact_platform_and_long_id(self):
        goods_id = 7823123445012345678
        self.service.add_or_update_product(22, goods_id, '拼多多同编号', extracted_content='该款为羊绒材质。')
        facts = ('【面料】这件衬衫使用砂洗棉麻混纺面料。表面经过砂洗处理，布面柔软，触感自然。'
                 '这款商品标签注明棉含量六成、亚麻含量四成，面料会保留天然纤维的纹理。')

        def enter(dialog):
            self.assertIn('抖音飞鸽', dialog.findChild(type(dialog.notice), 'product-entry-destination').text())
            dialog.goods_id.setText(str(goods_id))
            dialog.goods_name.setText('砂洗棉麻衬衫')
            dialog.knowledge.setPlainText(facts)
            dialog.save_button.click()
            return dialog.result()

        with patch.object(ProductEntryDialog, 'exec', enter):
            self.view.product_entry_btn.click()
        row = self.product(11, goods_id)
        self.assertIsNotNone(row)
        self.assertEqual(row.learn_status, 'pending')
        self.assertEqual(row.extracted_content, facts)
        self.assertEqual(self.product(22, goods_id).goods_name, '拼多多同编号')
        table = self.view.product_table
        self.assertEqual(table.item(0, 0).text(), str(goods_id))
        self.assertIn('已录入 1 件', self.view._show_message.call_args.args[1])
        online = next(button for button in table.cellWidget(0, 5).findChildren(ProductActionIconButton)
                      if button.text() == '学习')
        self.assertFalse(online.isEnabled())
        with patch('ui.Knowledge_ui.LearnWorker') as worker:
            self.view._product_page_action('learn', 11, goods_id, row.id, self.view._thumbnail_generation)
            worker.assert_not_called()

        def retrieve(platform, product_id):
            return _read_local_knowledge(platform, 'same-official-id', str(product_id), '面料是什么？',
                                         session_factory=self.service.session_factory)

        self.assertIn('砂洗棉麻混纺面料', retrieve('douyin', goods_id))
        self.assertNotIn('砂洗棉麻混纺面料', retrieve('douyin', goods_id + 1))
        self.assertNotIn('砂洗棉麻混纺面料', retrieve('pinduoduo', goods_id))

    def test_csv_previews_preserves_ids_and_skips_existing_products(self):
        self.service.add_or_update_product(11, 100, '已有商品', extracted_content='原有商品知识')
        file = self.folder / 'products.csv'
        new_id = 7823123445012345678
        file.write_text(f'商品 ID,商品名称,商品知识\n100,同号资料,新内容\n{new_id},测试商品,"面料说明\n护理说明"\n',
                        encoding='gb18030')
        invalid = self.folder / 'invalid.csv'
        invalid.write_text('goods_id,goods_name\n7.823E+18,商品\n', encoding='utf-8-sig')

        def enter(dialog):
            dialog.tabs.setCurrentIndex(1)
            with patch('ui.product_knowledge_entry.QFileDialog.getOpenFileName',
                       side_effect=[(str(file), ''), (str(invalid), ''), (str(file), '')]):
                dialog._choose_file()
                self.assertEqual(dialog.preview.rowCount(), 2)
                self.assertEqual(dialog.preview.item(1, 0).text(), str(new_id))
                self.assertIn(str(new_id), dialog.preview.item(1, 0).toolTip())
                self.assertEqual(dialog.save_button.text(), '导入 2 件商品')
                self.assertTrue(dialog.save_button.isEnabled())
                dialog._choose_file()
                self.assertFalse(dialog.save_button.isEnabled())
                dialog.save_button.click()
                self.assertEqual(dialog.preview.rowCount(), 0)
                self.assertIsNone(dialog.saved_counts)
                self.assertIsNone(self.product(11, new_id))
                dialog._choose_file()
            dialog.save_button.click()
            self.assertEqual(dialog.saved_counts, (1, 1))
            return dialog.result()

        with patch.object(ProductEntryDialog, 'exec', enter):
            self.view.product_entry_btn.click()
        self.assertEqual(self.product(11, 100).extracted_content, '原有商品知识')
        self.assertEqual(self.product(11, new_id).extracted_content, '面料说明\n护理说明')
        self.assertEqual(self.view.product_table.rowCount(), 2)

    def test_switching_shop_during_entry_keeps_input_and_writes_neither_shop(self):
        def switched(dialog):
            self.select(22)
            dialog.goods_id.setText('101')
            dialog.goods_name.setText('原店未保存商品')
            dialog.knowledge.setPlainText('待保存资料')
            dialog.save_button.click()
            self.assertIn('店铺或页面已变化', dialog.notice.text())
            self.assertEqual(dialog.goods_name.text(), '原店未保存商品')
            self.assertEqual(dialog.knowledge.toPlainText(), '待保存资料')
            self.assertIsNone(dialog.saved_counts)
            return QDialog.DialogCode.Rejected

        with patch.object(ProductEntryDialog, 'exec', switched):
            self.view.product_entry_btn.click()
        self.assertIsNone(self.product(11, 101))
        self.assertIsNone(self.product(22, 101))

    def test_duplicate_shop_and_changed_scope_fail_without_partial_writes(self):
        entries = [ProductEntry(100, '商品一', ''), ProductEntry(101, '商品二', '')]
        checks = iter((True, True, False))
        with self.assertRaises(ProductEntryError):
            record_product_entries(self.service, 11, (1, 'same-official-id'), 'douyin', entries,
                                   current=lambda: next(checks))
        with self.service.get_session() as session:
            self.assertEqual(session.query(ProductKnowledge).count(), 0)
            session.add(Shop(channel_id=1, shop_id='same-official-id', shop_name='重复店铺资料'))
            session.commit()
        with self.assertRaises(ProductEntryError):
            record_product_entries(self.service, 11, (1, 'same-official-id'), 'douyin', entries,
                                   current=lambda: True)
        self.assertEqual(self.service.count_products_by_shop(11), 0)
