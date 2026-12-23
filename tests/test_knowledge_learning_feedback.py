"""A worker report is not proof that product knowledge was saved."""
import unittest
from collections import deque
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.knowledge_service import KnowledgeService
from database.learning_service import ProductLearningService
from database.models import Base, Channel, ProductKnowledge, Shop
from ui.Knowledge_ui import BatchLearnWorker, KnowledgeUI, LearnWorker, _extract_reported_success


def _learning_page(**attributes):
    return SimpleNamespace(_active_learning_tasks={}, _recent_learning_tasks=deque(maxlen=50), **attributes)


class LearningFeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep the application alive for following modules in the same Qt test process.
        cls.app = QApplication.instance() or QApplication([])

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
            process.stdout = "  345 OK synthetic 知识6字"
            worker.run()
            self.assertEqual(emitted.call_args.args[:2], (345, True))
            self.assertEqual(worker.reported_knowledge_size, 6)
            process.stdout += "\n  345 OK another 知识6字"
            worker.run()
            self.assertIsNone(worker.reported_knowledge_size)

    def test_batch_worker_continues_after_unconfirmed_product(self):
        worker = BatchLearnWorker(12, [{"goods_id": 345}, {"goods_id": 678}])
        item_report, batch_report = Mock(), Mock()
        worker.item_finished.connect(item_report)
        worker.batch_finished.connect(batch_report)
        results = [
            SimpleNamespace(returncode=0, stdout="1345 OK other", stderr=""),
            SimpleNamespace(returncode=0, stdout="  678 OK product 知识10字", stderr=""),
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
        self.assertEqual(worker.reported_knowledge_sizes, {678: 10})

    def test_batch_cancel_finishes_active_product_without_starting_next(self):
        worker = BatchLearnWorker(12, [{"goods_id": 345}, {"goods_id": 678}])
        events = []
        direct = Qt.ConnectionType.DirectConnection
        worker.item_started.connect(lambda goods_id: events.append(('started', goods_id)), direct)
        worker.item_finished.connect(lambda goods_id, ok: events.append(('finished', goods_id, ok)), direct)
        batch_report = Mock()
        worker.batch_finished.connect(batch_report, direct)

        def extract(*args, **kwargs):
            worker.cancel()
            return SimpleNamespace(returncode=0, stdout="345 OK product", stderr="")

        with patch("database.learning_service.ProductLearningService"), \
             patch("ui.Knowledge_ui.build_extract_command", return_value=["extract"]), \
             patch("ui.Knowledge_ui.subprocess.run", side_effect=extract) as run:
            worker.start()
            self.assertTrue(worker.wait(5000))
        self.app.processEvents()
        self.assertEqual(events, [('started', 345), ('finished', 345, True)])
        run.assert_called_once()
        batch_report.assert_called_once_with(2, 1, 1, 0, True)

    def test_worker_cleanup_waits_for_thread_finished(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()),
                                 start=Mock(), deleteLater=Mock())
        page = _learning_page(_learning_product_keys=set(), _thumbnail_generation=1,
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
        page = _learning_page(current_shop_id=12, _current_shop_identity=("pdd", "shop"),
                               _learning_product_keys=set(), _render_product_table=Mock(),
                               _show_message=Mock())
        with patch("database.learning_service.ProductLearningService") as service, \
             patch("ui.Knowledge_ui.LearnWorker", return_value=worker):
            KnowledgeUI._learn_product_identity(page, 12, 345, 67, 1)
        service.assert_not_called()
        self.assertFalse(page._learning_product_keys)
        self.assertIsNone(page._learn_worker)
        self.assertFalse(page._active_learning_tasks)
        self.assertEqual(page._recent_learning_tasks[0]["status"], "unverified")
        worker.deleteLater.assert_called_once_with()
        self.assertIn("启动结果待核验", page._show_message.call_args.args[1])

    def test_single_thread_exit_without_report_clears_busy_state_and_warns(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()), start=Mock(), deleteLater=Mock())
        tab = object()
        page = _learning_page(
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
        self.assertEqual(page._recent_learning_tasks[0]["status"], "unverified")
        self.assertEqual(page._recent_learning_tasks[0]["current"], 0)
        page._refresh_product_table.assert_called_once_with()

    def test_successful_worker_report_requests_knowledge_verification(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()),
                                 start=Mock(), deleteLater=Mock())
        page = _learning_page(_learning_product_keys=set(), _thumbnail_generation=1,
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
        self.assertEqual(next(iter(page._active_learning_tasks.values()))["status"], "running")
        worker.finished.connect.call_args_list[0].args[0]()
        self.assertNotIn((12, 345), page._learning_product_keys)
        self.assertEqual(page._recent_learning_tasks[0]["status"], "unverified")
        self.assertEqual(page._recent_learning_tasks[0]["current"], 1)
        worker.deleteLater.assert_not_called()
        self.assertEqual(worker.finished.connect.call_args_list[-1].args, (worker.deleteLater,))

    def test_mismatched_worker_result_is_not_shown_as_completed(self):
        worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                                 finished=SimpleNamespace(connect=Mock()), start=Mock(), deleteLater=Mock())
        page = _learning_page(_learning_product_keys=set(),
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
        worker.finished.connect.call_args_list[0].args[0]()
        self.assertEqual(page._recent_learning_tasks[0]["status"], "unverified")
        self.assertEqual(page._recent_learning_tasks[0]["current"], 0)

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

    def test_learning_receipt_checks_current_write_in_original_shop(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        service = object.__new__(KnowledgeService)
        service.session_factory = sessionmaker(bind=engine)
        learning = object.__new__(ProductLearningService)
        learning.knowledge_service = service
        started_at = datetime.now() - timedelta(minutes=1)
        with service.get_session() as db:
            db.add(Channel(id=1, channel_name="pinduoduo"))
            db.add_all([Shop(id=shop_id, channel_id=1, shop_id=f"official-{shop_id}", shop_name=str(shop_id))
                        for shop_id in (12, 13)])
            db.commit()

        for goods_id, destination, content, mark_learned, expected in (
                (345, 12, "本次知识", True, "succeeded"),
                (346, 13, "本次知识", True, "unverified"),
                (347, 12, "字数不同的结果", True, "unverified"),
                (348, 12, "本次知识", False, "unverified")):
            with self.subTest(goods_id=goods_id):
                service.add_or_update_product(12, goods_id, "商品", extracted_content="旧的知识")
                with service.get_session() as db:
                    previous = db.query(ProductKnowledge).filter_by(shop_id=12, goods_id=goods_id).one()
                    previous.last_extracted_at = started_at - timedelta(minutes=1)
                    previous.learn_status = "learned" if mark_learned else "learning"
                    db.commit()
                product = next(p for p in service.list_products_by_shop(12) if p.goods_id == goods_id)
                page = _learning_page(
                    current_shop_id=12, _current_shop_identity=(1, "official-12"),
                    _learning_product_keys=set(), _render_product_table=Mock(), _show_message=Mock(),
                    _product_cache=[product], knowledge_service=service,
                )
                worker = SimpleNamespace(learn_finished=SimpleNamespace(connect=Mock()),
                    finished=SimpleNamespace(connect=Mock()), start=Mock(), deleteLater=Mock(),
                    reported_knowledge_size=4)
                with patch("ui.Knowledge_ui.LearnWorker", return_value=worker), \
                     patch("ui.Knowledge_ui.datetime", SimpleNamespace(now=lambda: started_at)):
                    KnowledgeUI._learn_product_identity(page, 12, goods_id, product.id, 1)
                page.current_shop_id = 13
                page._current_shop_identity = (1, "official-13")
                service.add_or_update_product(destination, goods_id, "商品", extracted_content=content)
                if mark_learned:
                    self.assertTrue(learning.set_learn_status(destination, goods_id, "learned"))
                worker.learn_finished.connect.call_args.args[0](goods_id, True, "fixture")
                worker.finished.connect.call_args_list[0].args[0]()
                task = page._recent_learning_tasks[0]
                self.assertEqual(task["status"], expected)
                self.assertEqual(page.current_shop_id, 13)
                self.assertEqual(task["shop_db_id"], 12)

    def test_batch_counts_only_verified_database_writes(self):
        shop_id, identity = 12, (1, "official-a")
        initial = datetime.now() - timedelta(hours=1)
        started_at = initial + timedelta(minutes=5)
        products = [SimpleNamespace(id=index, shop_id=shop_id, goods_id=goods_id, goods_name="商品",
                                    learn_status="pending", extracted_content="", last_extracted_at=initial)
                    for index, goods_id in enumerate((345, 678), 1)]
        service = Mock()
        service.get_all_shops.return_value = [SimpleNamespace(id=shop_id, channel_id=1, shop_id="official-a")]
        page = _learning_page(
            current_shop_id=shop_id, _current_shop_identity=identity, _shop_view_epoch=1,
            _batch_learn_worker=None, _product_read_failed=False, _product_cache_shop_id=shop_id,
            _product_cache=products, _learning_product_keys=set(), _show_message=Mock(),
            _render_product_table=Mock(), _refresh_product_table=Mock(), knowledge_service=service,
        )
        worker = Mock()
        worker.reported_knowledge_sizes = {345: 4, 678: 4}
        with patch("ui.Knowledge_ui._confirm_batch_product_learning", return_value=True), \
             patch("ui.Knowledge_ui.QProgressDialog"), \
             patch("ui.Knowledge_ui.datetime", SimpleNamespace(now=lambda: started_at)), \
             patch("ui.Knowledge_ui.BatchLearnWorker", return_value=worker):
            KnowledgeUI._on_batch_learn_clicked(page)
        service.list_products_by_shop.return_value = [
            SimpleNamespace(**dict(vars(product), learn_status="learned", extracted_content="商品知识",
                                   last_extracted_at=datetime.now() if product.goods_id == 345 else initial))
            for product in products
        ]
        for product in products:
            worker.item_started.connect.call_args.args[0](product.goods_id)
            worker.item_finished.connect.call_args.args[0](product.goods_id, True)
        self.assertEqual(page._refresh_product_table.call_count, len(products))
        worker.batch_finished.connect.call_args.args[0](2, 2, 2, 0, False)
        worker.finished.connect.call_args_list[0].args[0]()
        task = page._recent_learning_tasks[0]
        self.assertEqual((task["status"], task["success"], task["verified"], task["unverified"]),
                         ("unverified", 2, 1, 1))
        service.list_products_by_shop.assert_called_once_with(shop_id)

    def test_batch_does_not_start_after_shop_roundtrip_during_confirmation(self):
        page = SimpleNamespace(
            current_shop_id=12, _shop_view_epoch=1, _batch_learn_worker=None, _product_read_failed=False,
            _current_shop_identity=(1, 'official-a'),
            _product_shop_context=(12, (1, 'official-a'), ('示例<店铺>', 'pinduoduo')),
            _product_cache_shop_id=12, _show_message=Mock(), _learning_product_keys=set(),
            _product_cache=[SimpleNamespace(shop_id=12, goods_id=345, goods_name="示例",
                                            learn_status="pending", extracted_content=""),
                            SimpleNamespace(shop_id=12, goods_id=346, goods_name="复试",
                                            learn_status="failed", extracted_content=""),
                            SimpleNamespace(shop_id=12, goods_id=347, goods_name="旧数据",
                                            learn_status=None, extracted_content=""),
                            SimpleNamespace(shop_id=12, goods_id=348, goods_name="未知状态",
                                            learn_status="other", extracted_content="")],
        )

        def change_shop(_parent, prompt):
            self.assertIn("知识库店铺记录 ID：12", prompt)
            self.assertIn("符合条件的 2 件商品", prompt)
            self.assertIn("未学习 1 件，学习失败待重试 1 件", prompt)
            self.assertIn("示例&lt;店铺&gt;", prompt)
            self.assertIn("包含当前筛选未显示的商品", prompt)
            page._shop_view_epoch += 2  # The operator returns to the original shop.
            return True

        with patch("ui.Knowledge_ui._confirm_batch_product_learning", side_effect=change_shop), \
             patch("ui.Knowledge_ui.BatchLearnWorker") as worker:
            KnowledgeUI._on_batch_learn_clicked(page)
        worker.assert_not_called()
        self.assertIn("已变化", page._show_message.call_args.args[1])

    def test_batch_does_not_start_if_progress_window_changes_shop_identity(self):
        page = _learning_page(
            current_shop_id=12, _shop_view_epoch=1, _batch_learn_worker=None, _product_read_failed=False,
            _current_shop_identity=(1, "official-a"), _product_cache_shop_id=12,
            _show_message=Mock(), _learning_product_keys=set(),
            _product_cache=[SimpleNamespace(shop_id=12, goods_id=345, goods_name="示例",
                                            learn_status="pending", extracted_content="")],
        )
        progress = Mock()
        progress.show.side_effect = lambda: setattr(page, "_current_shop_identity", (1, "official-b"))
        worker = Mock()
        with patch("ui.Knowledge_ui._confirm_batch_product_learning", return_value=True), \
             patch("ui.Knowledge_ui.QProgressDialog", return_value=progress), \
             patch("ui.Knowledge_ui.BatchLearnWorker", return_value=worker):
            KnowledgeUI._on_batch_learn_clicked(page)
        worker.start.assert_not_called()
        worker.deleteLater.assert_called_once()
        progress.deleteLater.assert_called_once()
        self.assertFalse(page._active_learning_tasks)
        self.assertIsNone(page._batch_learn_worker)
        self.assertIn("已变化", page._show_message.call_args.args[1])

    def test_batch_start_error_releases_progress_and_worker(self):
        page = _learning_page(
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
        with patch("ui.Knowledge_ui._confirm_batch_product_learning", return_value=True), \
             patch("ui.Knowledge_ui.QProgressDialog", return_value=progress), \
             patch("ui.Knowledge_ui.BatchLearnWorker", return_value=worker):
            KnowledgeUI._on_batch_learn_clicked(page)
        self.assertIsNone(page._batch_learn_worker)
        self.assertIsNone(page._batch_learning_item)
        progress.reset.assert_called_once()
        progress.deleteLater.assert_called_once()
        worker.deleteLater.assert_called_once()
        self.assertIn("未收到任务结果", page._show_message.call_args.args[1])
        self.assertFalse(page._active_learning_tasks)
        self.assertEqual(page._recent_learning_tasks[0]['status'], 'unverified')
        self.assertEqual(page._recent_learning_tasks[0]['current'], 0)

    def test_batch_reports_completion_failure_and_cancellation_without_claiming_saved(self):
        for outcomes, cancelled, reported_success, state, severity in (
                ((True, True), False, 2, 'unverified', 'info'),
                ((True, False), False, 1, 'failed', 'warning'),
                ((True,), True, 1, 'cancelled', 'info'),
                ((True, False), False, 2, 'unverified', 'warning')):
            with self.subTest(outcomes=outcomes, cancelled=cancelled, reported_success=reported_success):
                page = _learning_page(current_shop_id=12, _shop_view_epoch=1, _batch_learn_worker=None,
                    _current_shop_identity=(1, 'official-a'),
                    _product_shop_context=(12, (1, 'official-a'), ('原店铺', 'pinduoduo')),
                    _product_read_failed=False, _product_cache_shop_id=12,
                    _product_cache=[SimpleNamespace(shop_id=12, goods_id=goods_id,
                        goods_name='测试商品', learn_status='pending', extracted_content='')
                        for goods_id in (345, 678)],
                    _learning_product_keys=set(), _show_message=Mock(),
                    _render_product_table=Mock(), _refresh_product_table=Mock())
                worker = SimpleNamespace(item_started=SimpleNamespace(connect=Mock()),
                    item_finished=SimpleNamespace(connect=Mock()),
                    batch_finished=SimpleNamespace(connect=Mock()), finished=SimpleNamespace(connect=Mock()),
                    deleteLater=Mock(), start=Mock(), cancel=Mock())
                progress = Mock()
                with patch('ui.Knowledge_ui._confirm_batch_product_learning', return_value=True), \
                        patch('ui.Knowledge_ui.QProgressDialog', return_value=progress), \
                        patch('ui.Knowledge_ui.BatchLearnWorker', return_value=worker):
                    KnowledgeUI._on_batch_learn_clicked(page)
                    task = next(iter(page._active_learning_tasks.values()))
                    self.assertEqual((task['shop_name'], task['total'], task['status']), ('原店铺', 2, 'running'))
                    worker.item_started.connect.call_args.args[0](345)
                    self.assertEqual(page._batch_learning_item, (12, 345))
                    self.assertEqual(task['goods_id'], '345')
                    self.assertEqual(task['current_goods_name'], '测试商品')
                    page.current_shop_id = 13
                    page._product_shop_context = (13, (1, 'official-b'), ('另一家店', 'pinduoduo'))
                    page._render_product_table.reset_mock()
                    worker.item_finished.connect.call_args.args[0](345, True)
                    progress.setValue.assert_called_once_with(1)
                    self.assertIn('等待下一件商品', progress.setLabelText.call_args.args[0])
                    page._render_product_table.assert_not_called()
                    self.assertIsNone(page._batch_learning_item)
                    if cancelled:
                        progress.canceled.connect.call_args.args[0]()
                        progress.canceled.connect.call_args.args[0]()
                        worker.cancel.assert_called_once_with()
                        self.assertIn('等待批次结果', task['detail'])
                    else:
                        worker.item_started.connect.call_args.args[0](678)
                        if reported_success > sum(outcomes):
                            worker.item_finished.connect.call_args.args[0](345, True)
                            self.assertEqual(task['current'], 1)
                            self.assertEqual(page._batch_learning_item, (12, 678))
                        worker.item_finished.connect.call_args.args[0](678, outcomes[1])
                    page.current_shop_id = 12
                    if cancelled:
                        page._shop_view_epoch += 2
                    callback = worker.batch_finished.connect.call_args.args[0]
                    callback(2, len(outcomes), reported_success, outcomes.count(False), cancelled)
                    self.assertIs(page._batch_learn_worker, worker)
                    page._show_message.assert_not_called()
                    worker.finished.connect.call_args_list[0].args[0]()
                level, message = page._show_message.call_args.args
                self.assertEqual(level, severity)
                self.assertIn('报告成功', message)
                self.assertIn('请核对商品知识', message)
                self.assertEqual('已取消' in message, cancelled)
                self.assertIn('原店铺', message)
                self.assertIsNone(page._batch_learn_worker)
                self.assertFalse(page._active_learning_tasks)
                self.assertEqual(len(page._recent_learning_tasks), 1)
                self.assertEqual(page._recent_learning_tasks[0]['task_id'], task['task_id'])
                self.assertEqual((task['status'], task['current'], task['failed']),
                                 (state, len(outcomes), outcomes.count(False)))
                self.assertEqual(page._refresh_product_table.call_count, 0 if cancelled else 1)

