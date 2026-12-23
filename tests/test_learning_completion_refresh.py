"""Learning reports refresh only the still-current product view."""
import unittest
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6 import sip
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from tests import test_knowledge_product_compact as fixture_module
from ui.Knowledge_ui import LearnWorker


class LearningCompletionRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_module.ProductCompactTests.setUpClass()
        cls.app = QApplication.instance()

    def setUp(self):
        self.fixture = fixture_module.ProductCompactTests(methodName='runTest')
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def start_fake_learning(self):
        page = self.fixture.page
        product = self.fixture.products[1][0]
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()),
                                 start=Mock(), deleteLater=Mock())
        with patch('database.learning_service.ProductLearningService'), \
             patch('ui.Knowledge_ui.LearnWorker', return_value=worker):
            page._product_page_action('learn', page.current_shop_id, product.goods_id,
                                      product.id, page._thumbnail_generation)
        self.assertTrue(worker.start.called)
        return product, worker.learn_finished.connect.call_args.args[0]

    def test_completion_reads_latest_status_for_same_shop(self):
        page = self.fixture.page
        product, finish = self.start_fake_learning()
        product.learn_status = 'failed'
        finish(product.goods_id, True, 'synthetic')
        page._learn_worker.finished.connect.call_args_list[0].args[0]()
        self.assertEqual(page.product_table.item(0, 4).text(), '学习失败')
        level, notice = page._show_message.call_args.args
        self.assertEqual(level, 'warning')
        self.assertIn('学习任务报告完成', notice)
        self.assertIn('知识库当前记录：学习失败', notice)

    def test_completion_does_not_refresh_a_different_shop(self):
        page = self.fixture.page
        product, finish = self.start_fake_learning()
        page.shop_combo.setCurrentIndex(1)
        with patch.object(page, '_refresh_product_table') as refresh:
            finish(product.goods_id, True, 'synthetic')
        refresh.assert_not_called()
        self.assertIn('知识库店铺记录 ID 1', page._show_message.call_args.args[1])

    def test_failure_report_keeps_original_shop_after_switch(self):
        page = self.fixture.page
        product, finish = self.start_fake_learning()
        page.shop_combo.setCurrentIndex(1)
        finish(product.goods_id, False, 'synthetic')
        level, message = page._show_message.call_args.args
        self.assertEqual(level, 'warning')
        self.assertIn('知识库店铺记录 ID 1', message)
        self.assertIn('学习失败', message)

    def test_large_product_id_uses_original_worker_scope_on_qt_signal(self):
        page = self.fixture.page
        product, finish = self.start_fake_learning()
        truncated = ((product.goods_id + 2**31) % 2**32) - 2**31
        self.assertNotEqual(truncated, product.goods_id)
        finish(truncated, True, 'synthetic')
        self.assertIn((product.shop_id, product.goods_id), page._learning_product_keys)
        self.assertIn(str(product.goods_id), page._show_message.call_args.args[1])
        self.assertNotIn(str(truncated), page._show_message.call_args.args[1])

    def test_real_qt_signal_retains_original_id_in_ui(self):
        page = self.fixture.page
        product = self.fixture.products[1][0]
        with patch('database.learning_service.ProductLearningService'), \
             patch('ui.Knowledge_ui.LearnWorker.start'):
            page._product_page_action('learn', page.current_shop_id, product.goods_id,
                                      product.id, page._thumbnail_generation)
            worker = page._learn_worker
            worker.learn_finished.emit(product.goods_id, True, 'synthetic')
            worker.finished.emit()
            self.app.processEvents()
        self.assertNotIn((product.shop_id, product.goods_id), page._learning_product_keys)
        self.assertIn(str(product.goods_id), page._show_message.call_args.args[1])

    def test_real_thread_is_not_destroyed_when_report_precedes_exit(self):
        page = self.fixture.page
        product = self.fixture.products[1][0]
        report_ready = threading.Event()
        release = threading.Event()
        class SlowReportWorker(LearnWorker):
            def run(self):
                report_ready.wait()
                self.learn_finished.emit(self.goods_id, True, 'synthetic')
                # Keep the thread alive until the test has checked the report.
                # A fixed sleep deadline can elapse while the GUI is busy.
                release.wait()
        with patch('database.learning_service.ProductLearningService'), \
             patch('ui.Knowledge_ui.LearnWorker', SlowReportWorker):
            page._product_page_action('learn', page.current_shop_id, product.goods_id,
                                      product.id, page._thumbnail_generation)
            worker = page._learn_worker
            try:
                report_ready.set()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if any('报告完成' in str(call.args[1]) for call in page._show_message.call_args_list):
                        break
                    QTest.qWait(20)
                self.assertFalse(sip.isdeleted(worker))
                self.assertTrue(worker.isRunning())
                self.assertIn('报告完成', page._show_message.call_args.args[1])
                self.assertTrue(page._learning_is_busy())
                self.assertIn((product.shop_id, product.goods_id), page._learning_product_keys)
            finally:
                report_ready.set()
                release.set()
                worker.wait(2000)
                self.app.processEvents()
            self.assertNotIn((product.shop_id, product.goods_id), page._learning_product_keys)

    def test_return_to_original_shop_clears_busy_badge_on_thread_exit(self):
        page = self.fixture.page
        product, report = self.start_fake_learning()
        worker = page._learn_worker
        self.fixture.page.shop_combo.setCurrentIndex(1)
        self.fixture.page.shop_combo.setCurrentIndex(0)
        with patch.object(page, "_refresh_product_table") as refresh, \
             patch.object(page, "_render_product_table") as render:
            report(product.goods_id, True, "synthetic")
            worker.finished.connect.call_args_list[0].args[0]()
        refresh.assert_called_once_with()
        render.assert_called_once_with()
        self.assertNotIn((product.shop_id, product.goods_id), page._learning_product_keys)

    def test_filtered_result_removal_does_not_select_another_product(self):
        page = self.fixture.page
        product = self.fixture.products[1][0]
        product.learn_status = 'pending'
        page._refresh_product_table()
        page.product_content_filter.setCurrentIndex(page.product_content_filter.findData('unlearned'))
        page.product_table.selectRow(0)
        product, finish = self.start_fake_learning()
        product.learn_status = 'learned'
        finish(product.goods_id, True, 'synthetic')
        self.assertFalse(page.product_table.selectionModel().selectedRows())

    def test_completion_on_another_tab_waits_until_product_view_returns(self):
        page = self.fixture.page
        product, finish = self.start_fake_learning()
        page.stacked_widget.setCurrentWidget(page.cs_tab)
        product.learn_status = 'failed'
        with patch.object(page, '_refresh_product_table', wraps=page._refresh_product_table) as refresh:
            finish(product.goods_id, False, 'synthetic')
            page._learn_worker.finished.connect.call_args_list[0].args[0]()
            refresh.assert_not_called()
            self.assertTrue(page._product_read_dirty)
            page._switch_to_product_tab()
            refresh.assert_called_once_with()
        self.assertEqual(page.product_table.item(0, 4).text(), '学习失败')

    def test_search_in_progress_is_not_cancelled_by_completion(self):
        page = self.fixture.page
        product, finish = self.start_fake_learning()
        page.product_name_search.setText('非常长')
        self.assertTrue(page._product_search_timer.isActive())
        product.learn_status = 'failed'
        finish(product.goods_id, True, 'synthetic')
        page._learn_worker.finished.connect.call_args_list[0].args[0]()
        self.assertTrue(page._product_search_timer.isActive())
        self.assertTrue(page._product_read_dirty)
        page._finish_product_search()
        self.assertEqual(page.product_table.item(0, 4).text(), '学习失败')
        self.assertEqual(page.product_name_search.text(), '非常长')

