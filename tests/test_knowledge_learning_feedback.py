"""A worker report is not proof that product knowledge was saved."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QMessageBox
from ui.Knowledge_ui import BatchLearnWorker, KnowledgeUI, LearnWorker, _extract_reported_success


class LearningFeedbackTests(unittest.TestCase):
    def test_extraction_success_requires_exact_product_on_stdout(self):
        process = SimpleNamespace(returncode=0, stdout="  1345 OK other", stderr="345 OK")
        self.assertFalse(_extract_reported_success(process, 345))
        process.stdout = "log announces 345 OK"
        self.assertFalse(_extract_reported_success(process, 345))
        process.stdout = "  345 OK synthetic"
        self.assertTrue(_extract_reported_success(process, 345))
        process.returncode = 1
        self.assertFalse(_extract_reported_success(process, 345))

    def test_single_worker_reports_only_the_requested_product(self):
        worker = LearnWorker(12, 345)
        emitted = Mock()
        worker.learn_finished.connect(emitted)
        process = SimpleNamespace(returncode=0, stdout="  1345 OK other", stderr="")
        with patch("database.learning_service.ProductLearningService") as service, \
             patch("ui.Knowledge_ui.build_extract_command", return_value=["extract"]), \
             patch("ui.Knowledge_ui.subprocess.run", return_value=process) as run:
            worker.run()
            self.assertEqual(emitted.call_args.args[:2], (345, False))
            self.assertEqual(run.call_args.args[0], ["extract", "--goods-id", "345"])
            service.return_value.set_learn_status.assert_called_once_with(12, 345, "learning")
            process.stdout = "  345 OK synthetic"
            worker.run()
            self.assertEqual(emitted.call_args.args[:2], (345, True))

    def test_batch_worker_continues_after_unconfirmed_product(self):
        worker = BatchLearnWorker(12, [{"goods_id": 345}, {"goods_id": 678}])
        item_report, batch_report = Mock(), Mock()
        worker.item_finished.connect(item_report)
        worker.batch_finished.connect(batch_report)
        results = [
            SimpleNamespace(returncode=0, stdout="1345 OK other", stderr=""),
            SimpleNamespace(returncode=0, stdout="  678 OK product", stderr=""),
        ]
        with patch("database.learning_service.ProductLearningService") as service, \
             patch("ui.Knowledge_ui.build_extract_command", return_value=["extract"]), \
             patch("ui.Knowledge_ui.subprocess.run", side_effect=results) as run:
            worker.run()
        self.assertEqual([c.args for c in item_report.call_args_list], [(345, False), (678, True)])
        self.assertEqual([c.args[0][-1] for c in run.call_args_list], ["345", "678"])
        self.assertEqual([c.args for c in service.return_value.set_learn_status.call_args_list],
                         [(12, 345, "learning"), (12, 345, "failed"), (12, 678, "learning")])
        batch_report.assert_called_once_with(2, 2, 1, 1, False)

    def test_batch_cancel_finishes_active_product_without_starting_next(self):
        worker = BatchLearnWorker(12, [{"goods_id": 345}, {"goods_id": 678}])
        batch_report = Mock()
        worker.batch_finished.connect(batch_report)

        def extract(*args, **kwargs):
            worker.cancel()
            return SimpleNamespace(returncode=0, stdout="345 OK product", stderr="")

        with patch("database.learning_service.ProductLearningService"), \
             patch("ui.Knowledge_ui.build_extract_command", return_value=["extract"]), \
             patch("ui.Knowledge_ui.subprocess.run", side_effect=extract) as run:
            worker.run()
        run.assert_called_once()
        batch_report.assert_called_once_with(2, 1, 1, 0, True)

    def test_worker_cleanup_waits_for_thread_finished(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()),
                                 start=Mock(), deleteLater=Mock())
        page = SimpleNamespace(_learning_product_keys=set(), _thumbnail_generation=1,
                               _render_product_table=Mock(), _show_message=Mock())
        with patch('database.learning_service.ProductLearningService'), \
             patch('ui.Knowledge_ui.LearnWorker', return_value=worker):
            KnowledgeUI._learn_product_identity(page, 12, 345, 67, 1)
            report = worker.learn_finished.connect.call_args.args[0]
            report(345, True, 'synthetic')
        worker.deleteLater.assert_not_called()
        self.assertEqual(worker.finished.connect.call_args_list[-1].args, (worker.deleteLater,))

    def test_failed_worker_start_clears_local_busy_state(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()),
                                 start=Mock(side_effect=RuntimeError), isRunning=Mock(return_value=False),
                                 deleteLater=Mock())
        page = SimpleNamespace(current_shop_id=12, _current_shop_identity=("pdd", "shop"),
                               _learning_product_keys=set(), _render_product_table=Mock(),
                               _show_message=Mock())
        with patch("database.learning_service.ProductLearningService") as service, \
             patch("ui.Knowledge_ui.LearnWorker", return_value=worker):
            KnowledgeUI._learn_product_identity(page, 12, 345, 67, 1)
        service.assert_not_called()
        self.assertFalse(page._learning_product_keys)
        self.assertIsNone(page._learn_worker)
        worker.deleteLater.assert_called_once_with()
        self.assertIn("启动结果待核验", page._show_message.call_args.args[1])

    def test_single_thread_exit_without_report_clears_busy_state_and_warns(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()), start=Mock(), deleteLater=Mock())
        tab = object()
        page = SimpleNamespace(
            _learning_product_keys=set(), _render_product_table=Mock(), _show_message=Mock(),
            current_shop_id=12, _current_shop_identity=("pdd", "shop"), _product_cache_shop_id=12,
            _product_read_failed=False, _knowledge_hidden=False, product_tab=tab,
            stacked_widget=SimpleNamespace(currentWidget=lambda: tab),
            _product_search_dirty=False, _product_search_timer=SimpleNamespace(isActive=lambda: False),
            _refresh_product_table=Mock(),
        )
        with patch("database.learning_service.ProductLearningService"), \
             patch("ui.Knowledge_ui.LearnWorker", return_value=worker):
            KnowledgeUI._learn_product_identity(page, 12, 345, 67, 1)
        self.assertIn((12, 345), page._learning_product_keys)
        worker.finished.connect.call_args_list[0].args[0]()
        self.assertNotIn((12, 345), page._learning_product_keys)
        level, message = page._show_message.call_args.args
        self.assertEqual(level, "warning")
        self.assertIn("未收到任务结果", message)
        page._refresh_product_table.assert_called_once_with()

    def test_successful_worker_report_requests_knowledge_verification(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()),
                                 start=Mock(), deleteLater=Mock())
        page = SimpleNamespace(_learning_product_keys=set(), _thumbnail_generation=1,
                               _render_product_table=Mock(), _show_message=Mock())
        learning_service = Mock()
        with patch('database.learning_service.ProductLearningService', return_value=learning_service), \
                patch('ui.Knowledge_ui.LearnWorker', return_value=worker):
            KnowledgeUI._learn_product_identity(page, 12, 345, 67, 1)
            callback = worker.learn_finished.connect.call_args.args[0]
            callback(345, True, 'synthetic result')
        self.assertEqual(page._show_message.call_args.args[0], 'info')
        self.assertIn('报告完成', page._show_message.call_args.args[1])
        self.assertIn('核对所属店铺和商品知识', page._show_message.call_args.args[1])
        self.assertIn((12, 345), page._learning_product_keys)
        worker.finished.connect.call_args_list[0].args[0]()
        self.assertNotIn((12, 345), page._learning_product_keys)
        worker.deleteLater.assert_not_called()
        self.assertEqual(worker.finished.connect.call_args_list[-1].args, (worker.deleteLater,))

    def test_mismatched_worker_result_is_not_shown_as_completed(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()), start=Mock(), deleteLater=Mock())
        page = SimpleNamespace(_learning_product_keys=set(),
                               _render_product_table=Mock(), _show_message=Mock())
        with patch("database.learning_service.ProductLearningService"), \
             patch("ui.Knowledge_ui.LearnWorker", return_value=worker):
            KnowledgeUI._learn_product_identity(page, 12, 345, 67, 1)
        report = worker.learn_finished.connect.call_args.args[0]
        report(346, True, "synthetic")
        level, message = page._show_message.call_args.args
        self.assertEqual(level, "warning")
        self.assertIn("商品 345", message)
        self.assertIn("与任务商品不一致", message)
        self.assertNotIn("报告完成", message)

    def test_learning_signals_keep_full_product_identifier(self):
        worker = BatchLearnWorker(12, [])
        finished = Mock()
        worker.item_finished.connect(finished)
        identifier = 123456789012345
        worker.item_finished.emit(identifier, True)
        finished.assert_called_once_with(identifier, True)
        worker.deleteLater()
        single = LearnWorker(12, identifier)
        finished.reset_mock()
        single.learn_finished.connect(finished)
        single.learn_finished.emit(identifier, True, "synthetic")
        finished.assert_called_once_with(identifier, True, "synthetic")
        single.deleteLater()

    def test_product_learning_does_not_overlap_batch(self):
        page = SimpleNamespace(current_shop_id=12, _shop_view_epoch=1, _batch_learn_worker=object(),
                               _learning_product_keys=set(), _show_message=Mock())
        with patch("ui.Knowledge_ui.LearnWorker") as worker:
            KnowledgeUI._learn_product_identity(page, 12, "345", 1, 0)
        worker.assert_not_called()
        self.assertIn("批量学习正在进行", page._show_message.call_args.args[1])
        page._batch_learn_worker = None
        page._learning_product_keys.add((12, "345"))
        with patch("ui.Knowledge_ui.BatchLearnWorker") as worker:
            KnowledgeUI._on_batch_learn_clicked(page)
        worker.assert_not_called()
        self.assertIn("商品学习正在进行", page._show_message.call_args.args[1])

    def test_batch_does_not_start_after_shop_roundtrip_during_confirmation(self):
        page = SimpleNamespace(
            current_shop_id=12, _shop_view_epoch=1, _batch_learn_worker=None, _product_read_failed=False,
            _product_cache_shop_id=12, _show_message=Mock(), _learning_product_keys=set(),
            _product_cache=[SimpleNamespace(shop_id=12, goods_id=345, goods_name="示例",
                                            learn_status="pending", extracted_content="")],
        )

        def change_shop(_parent, _title, prompt, _buttons, default):
            self.assertIn("知识库店铺记录 ID：12", prompt)
            self.assertIn("包含当前筛选未显示的商品", prompt)
            self.assertEqual(default, QMessageBox.StandardButton.No)
            page._shop_view_epoch += 2  # The operator returns to the original shop.
            return QMessageBox.StandardButton.Yes

        with patch("ui.Knowledge_ui.QMessageBox.question", side_effect=change_shop), \
             patch("ui.Knowledge_ui.BatchLearnWorker") as worker:
            KnowledgeUI._on_batch_learn_clicked(page)
        worker.assert_not_called()
        self.assertIn("已变化", page._show_message.call_args.args[1])

    def test_batch_start_error_releases_progress_and_worker(self):
        page = SimpleNamespace(
            current_shop_id=12, _shop_view_epoch=1, _batch_learn_worker=None, _product_read_failed=False,
            _product_cache_shop_id=12, _show_message=Mock(), _learning_product_keys=set(),
            _product_cache=[SimpleNamespace(shop_id=12, goods_id=345, goods_name="示例",
                                            learn_status="pending", extracted_content="")],
            _refresh_product_table=Mock(),
        )
        worker = Mock()
        worker.start.side_effect = RuntimeError
        worker.isRunning.return_value = False
        progress = Mock()
        with patch("ui.Knowledge_ui.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
             patch("ui.Knowledge_ui.QProgressDialog", return_value=progress), \
             patch("ui.Knowledge_ui.BatchLearnWorker", return_value=worker):
            KnowledgeUI._on_batch_learn_clicked(page)
        self.assertIsNone(page._batch_learn_worker)
        self.assertIsNone(page._batch_learning_item)
        progress.reset.assert_called_once()
        progress.deleteLater.assert_called_once()
        worker.deleteLater.assert_called_once()
        self.assertIn("未收到任务结果", page._show_message.call_args.args[1])

    def test_batch_reports_completion_failure_and_cancellation_without_claiming_saved(self):
        for done, success, failed, cancelled, severity in (
                (2, 2, 0, False, 'info'), (2, 1, 1, False, 'warning'),
                (1, 1, 0, True, 'info')):
            with self.subTest(done=done, failed=failed, cancelled=cancelled):
                page = SimpleNamespace(current_shop_id=12, _shop_view_epoch=1, _batch_learn_worker=None,
                    _product_read_failed=False, _product_cache_shop_id=12,
                    _product_cache=[SimpleNamespace(shop_id=12, goods_id=345,
                        goods_name='测试商品', learn_status='pending', extracted_content='')],
                    _learning_product_keys=set(), _show_message=Mock(),
                    _render_product_table=Mock(), _refresh_product_table=Mock())
                worker = SimpleNamespace(item_started=SimpleNamespace(connect=Mock()),
                    item_finished=SimpleNamespace(connect=Mock()),
                    batch_finished=SimpleNamespace(connect=Mock()), finished=SimpleNamespace(connect=Mock()),
                    deleteLater=Mock(), start=Mock(), cancel=Mock())
                progress = Mock()
                with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes), \
                        patch('ui.Knowledge_ui.QProgressDialog', return_value=progress), \
                        patch('ui.Knowledge_ui.BatchLearnWorker', return_value=worker):
                    KnowledgeUI._on_batch_learn_clicked(page)
                    worker.item_started.connect.call_args.args[0](345)
                    self.assertEqual(page._batch_learning_item, (12, 345))
                    page.current_shop_id = 13
                    page._render_product_table.reset_mock()
                    worker.item_finished.connect.call_args.args[0](345, True)
                    progress.setValue.assert_called_once_with(1)
                    page._render_product_table.assert_not_called()
                    self.assertIsNone(page._batch_learning_item)
                    page.current_shop_id = 12
                    if cancelled:
                        page._shop_view_epoch += 2
                    callback = worker.batch_finished.connect.call_args.args[0]
                    callback(2, done, success, failed, cancelled)
                    self.assertIs(page._batch_learn_worker, worker)
                    page._show_message.assert_not_called()
                    worker.finished.connect.call_args_list[0].args[0]()
                level, message = page._show_message.call_args.args
                self.assertEqual(level, severity)
                self.assertIn('报告成功', message)
                self.assertIn('请核对商品知识', message)
                self.assertEqual('已取消' in message, cancelled)
                self.assertIsNone(page._batch_learn_worker)
                self.assertEqual(page._refresh_product_table.call_count, 0 if cancelled else 1)

