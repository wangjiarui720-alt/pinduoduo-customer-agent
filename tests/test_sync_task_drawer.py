# -*- coding: utf-8 -*-
"""任务进度抽屉（OneDesk productlearncontrol TaskDrawer 对齐）行为测试。"""
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QRect, QSize, QPoint  # noqa: E402
from PyQt6.QtTest import QSignalSpy, QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from database.product_sync_tasks import ProductSyncTaskStore  # noqa: E402
from ui.sync_task_drawer import STATUS_COLOR, STATUS_TEXT, SyncTaskDrawer, _drawer_bounds  # noqa: E402
from ui.theme import TOKENS  # noqa: E402


class SyncTaskDrawerTest(unittest.TestCase):
    def test_activate_task_opens_read_only_plain_text_details(self):
        from PyQt6.QtWidgets import QDialog, QPlainTextEdit, QLabel

        failed = self.store.create_task(shop_db_id=1)
        self.store.update_task(failed['task_id'], status='failed', last_error='<b>读取失败</b>')
        drawer = self._drawer()
        drawer.load_tasks()
        drawer._shop_filter.setText('1')
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertIn('知识库店铺编号', drawer._shop_filter.placeholderText())

        def inspect(dialog):
            available = dialog.screen().availableGeometry()
            self.assertLessEqual(dialog.width(), available.width())
            self.assertLessEqual(dialog.height(), available.height())
            self.assertIn('任务详情以打开时的记录为准。', [label.text() for label in dialog.findChildren(QLabel)])
            details = dialog.findChild(QPlainTextEdit)
            self.assertTrue(details.isReadOnly())
            self.assertIn('<b>读取失败</b>', details.toPlainText())
            self.assertIn(f"任务编号：{failed['task_id']}", details.toPlainText())
            self.assertIn('知识库店铺编号：1', details.toPlainText())
            self.assertIn('状态：失败', details.toPlainText())
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, 'exec', inspect):
            drawer.table.itemActivated.emit(drawer.table.item(0, 0))
            self.assertFalse(drawer._task_details_button.isEnabled())
            self.assertIn("请先选中", drawer._task_details_button.accessibleDescription())
            drawer.table.selectRow(0)
            self.assertTrue(drawer._task_details_button.isEnabled())
            self.assertIn("来源、进度和结果", drawer._task_details_button.accessibleDescription())
            drawer._task_details_button.click()
            drawer._shop_filter.setText('无匹配店铺')
            self.assertTrue(drawer._task_details_button.isHidden())
            self.assertIn("请先选中", drawer._task_details_button.accessibleDescription())

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.store = ProductSyncTaskStore(
            path=os.path.join(self._tmpdir.name, "tasks.json"))

    def _drawer(self, shop_lookup=None, learning_tasks=None):
        drawer = SyncTaskDrawer(shop_lookup=shop_lookup, store=self.store,
                                learning_tasks=learning_tasks)
        self.addCleanup(drawer.deleteLater)
        return drawer

    def test_product_details_keep_task_scope_and_recover_after_read_failure(self):
        from PyQt6.QtWidgets import QDialog, QPlainTextEdit, QPushButton

        scope = (12, (1, "official"), "goods-901", 42)
        record = dict(task_id="original-task", shop_db_id=12, goods_id="goods-901",
                      current=1, total=1, status="succeeded", product_scope=scope)
        read = Mock(side_effect=[OSError("fixture"), "当前库内商品知识"])
        drawer = SyncTaskDrawer(store=self.store, learning_tasks=lambda: [record], product_knowledge=read)
        self.addCleanup(drawer.deleteLater)
        drawer.load_tasks()

        def inspect(dialog):
            content = dialog.findChild(QPlainTextEdit)
            button = next(button for button in dialog.findChildren(QPushButton)
                          if button.text() == "查看商品知识")
            button.click()
            self.assertIn("无法读取或核对任务原商品", content.toPlainText())
            button.click()
            self.assertIn("original-task", content.toPlainText())
            button.click()
            self.assertEqual(content.toPlainText(), "当前库内商品知识")
            self.assertTrue(content.isReadOnly())
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", inspect):
            drawer.table.itemActivated.emit(drawer.table.item(0, 0))
        self.assertEqual([call.args for call in read.call_args_list], [(scope,), (scope,)])

    def test_interrupted_task_reports_record_times_and_reason(self):
        task = self.store.create_task(shop_db_id=1)
        self.store.update_task(task["task_id"], status="running", started_at="2026-11-18 09:00:00")
        self.assertEqual(self.store.recover_on_boot(), 1)
        record = self.store.list_tasks()[0]
        drawer = self._drawer()
        drawer.load_tasks()

        self.assertEqual(drawer.table.item(0, 4).text(), "已中断")
        details = drawer.table.item(0, 2).data(Qt.ItemDataRole.AccessibleDescriptionRole)
        self.assertIn("开始时间：2026-11-18 09:00:00", details)
        self.assertIn(f"结束记录时间：{record['finished_at']}", details)
        self.assertIn("应用重启，任务中断", details)

    def test_unrecognized_task_state_is_pending_verification(self):
        task = self.store.create_task(shop_db_id=1)
        drawer = self._drawer()
        with patch.object(self.store, "list_tasks", return_value=[dict(task, status="new_state")]):
            drawer.load_tasks()
        self.assertEqual(drawer.table.item(0, 4).text(), "待核验")
        self.assertEqual(drawer._active_count, 0)
        drawer._status_filter.setCurrentIndex(drawer._status_filter.findData("unverified"))
        self.assertEqual(drawer.table.rowCount(), 1)

    def test_combines_platform_shop_and_status_for_sync_and_learning(self):
        douyin = self.store.create_task(shop_db_id=1)
        pinduoduo = self.store.create_task(shop_db_id=2)
        other_shop = self.store.create_task(shop_db_id=3)
        self.store.update_task(pinduoduo["task_id"], status="succeeded")
        self.store.update_task(other_shop["task_id"], status="succeeded")
        learning = dict(task_id="learn-one", shop_db_id=1, shop_name="Linen 服装店",
                        platform="抖音飞鸽", goods_id="1234567890123456789",
                        status="succeeded", current=1, total=1)
        drawer = self._drawer(
            shop_lookup=lambda: {1: ("Linen 服装店", "douyin"), 2: ("Linen 服装店", "pinduoduo"),
                                 3: ("另一家店", "抖音")},
            learning_tasks=lambda: [learning],
        )
        drawer.load_tasks()

        def task_ids():
            return {drawer.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                    for row in range(drawer.table.rowCount())}

        with patch.object(self.store, "list_tasks", wraps=self.store.list_tasks) as read:
            drawer._platform_filter.setCurrentIndex(drawer._platform_filter.findData("douyin"))
            self.assertEqual(task_ids(), {douyin["task_id"], other_shop["task_id"], "learn-one"})
            drawer._shop_filter.setText("  LINEN  ")
            self.assertEqual(task_ids(), {douyin["task_id"], "learn-one"})
            drawer._status_filter.setCurrentIndex(drawer._status_filter.findData("succeeded"))
            self.assertEqual(task_ids(), {"learn-one"})
            self.assertEqual(drawer.table.item(0, 4).text(), "已核对")
            read.assert_not_called()
        drawer.table.selectRow(0)
        self.store.update_task(douyin["task_id"], status="succeeded")
        drawer.load_tasks()
        self.assertEqual(task_ids(), {douyin["task_id"], "learn-one"})
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), "learn-one")

    def test_same_platform_same_name_tasks_show_their_distinct_shop_ids(self):
        self.store.create_task(shop_db_id=1)
        self.store.create_task(shop_db_id=2)
        drawer = self._drawer(shop_lookup=lambda: {1: ("同名店", "douyin"), 2: ("同名店", "douyin")})
        drawer.load_tasks()
        self.assertEqual(drawer.table.rowCount(), 2)
        cells = [drawer.table.item(row, 0) for row in range(2)]
        self.assertEqual({cell.text() for cell in cells}, {"同名店（1）", "同名店（2）"})
        self.assertEqual({cell.data(Qt.ItemDataRole.AccessibleDescriptionRole) for cell in cells},
                         {"同名店 · 抖音 · 知识库店铺编号 1", "同名店 · 抖音 · 知识库店铺编号 2"})
        drawer.resize(480, 430)
        drawer.show()
        self.addCleanup(drawer.close)
        self.app.processEvents()
        self.assertTrue(drawer.table.isColumnHidden(1))
        self.assertEqual({cell.text() for cell in cells}, {"抖音 · 同名店（1）", "抖音 · 同名店（2）"})

    def test_reset_filters_recovers_loaded_tasks_without_reading_the_store(self):
        self.store.create_task(shop_db_id=1)
        drawer = self._drawer(shop_lookup=lambda: {1: ("样本店", "douyin")})
        drawer.load_tasks()
        with patch.object(self.store, "list_tasks") as read:
            drawer._platform_filter.setCurrentIndex(drawer._platform_filter.findData("pinduoduo"))
            drawer._status_filter.setCurrentIndex(drawer._status_filter.findData("failed"))
            drawer._shop_filter.setText("找不到")
            self.assertEqual(drawer.table.rowCount(), 0)
            self.assertFalse(drawer._reset_filters_button.isHidden())
            drawer._reset_filters_button.click()
            self.assertEqual(drawer.table.rowCount(), 1)
            self.assertTrue(drawer._reset_filters_button.isHidden())
            self.assertIsNone(drawer._platform_filter.currentData())
            self.assertIsNone(drawer._status_filter.currentData())
            self.assertEqual(drawer._shop_filter.text(), "")
            read.assert_not_called()

    def test_columns_match_onedesk_taskdrawer(self):
        drawer = self._drawer()
        self.assertEqual(
            [drawer.table.horizontalHeaderItem(c).text()
             for c in range(drawer.table.columnCount())],
            ["店铺名称", "平台", "进度", "类型", "状态", "创建时间"])

    def test_drawer_bounds_remain_on_small_and_negative_coordinate_screens(self):
        for available, window in (
            (QRect(0, 0, 500, 350), QRect(0, 0, 500, 350)),
            (QRect(-1280, -100, 1280, 800), QRect(-1200, -70, 900, 700)),
            (QRect(1920, 0, 1024, 768), QRect(1950, 50, 900, 650)),
        ):
            with self.subTest(screen=available):
                bounds = _drawer_bounds(window, available, QSize(640, 460))
                self.assertTrue(available.contains(bounds))
                self.assertEqual(bounds.width(), min(640, available.width()))
                self.assertEqual(bounds.height(), min(460, available.height()))

    def test_shown_drawer_uses_available_screen_size(self):
        available = QRect(0, 0, 400, 350)
        class Owner(QWidget):
            def screen(self):
                return SimpleNamespace(availableGeometry=lambda: available)
        owner = Owner()
        owner.setGeometry(available)
        drawer = SyncTaskDrawer(parent=owner, store=self.store, learning_tasks=list)
        self.addCleanup(drawer.deleteLater)
        self.addCleanup(owner.deleteLater)
        drawer.show()
        self.addCleanup(drawer.close)
        self.app.processEvents()
        self.assertTrue(available.contains(drawer.frameGeometry()),
                        (drawer.frameGeometry(), drawer.minimumSize(), drawer.minimumSizeHint()))
        self.assertTrue(drawer._kind_filter.isVisible())

    def test_rows_fill_shop_platform_progress_type_status(self):
        running = self.store.create_task(shop_db_id=2, max_goods=500,
                                         include_existing=True)
        self.store.update_task(running["task_id"], status="running",
                               total=120, current=45, success=40, failed=2)
        done = self.store.create_task(shop_db_id=1, max_goods=200,
                                      include_existing=False)
        self.store.update_task(done["task_id"], status="succeeded",
                               total=80, current=80, success=78, failed=2)

        drawer = self._drawer(
            shop_lookup=lambda: {1: ("A店", "拼多多"), 2: ("B店", "抖音")})
        drawer.load_tasks()

        self.assertEqual(drawer.table.rowCount(), 2)
        # 最新任务在前（store.create_task insert(0)）
        self.assertEqual([drawer.table.item(0, c).text() for c in range(6)],
                         ["A店", "拼多多", "80/80", "增量同步", "已完成",
                          done["created_at"]])
        self.assertEqual([drawer.table.item(1, c).text() for c in range(6)],
                         ["B店", "抖音", "45/120", "全量同步", "进行中",
                          running["created_at"]])
        self.assertIn("进行中 1", drawer._summary_label.text())

    def test_unknown_shop_falls_back_to_placeholder(self):
        self.store.create_task(shop_db_id=99)
        drawer = self._drawer(shop_lookup=lambda: {1: ("A店", "拼多多")})
        drawer.load_tasks()
        self.assertEqual(drawer.table.item(0, 0).text(), "店铺 99")
        self.assertEqual(drawer.table.item(0, 1).text(), "—")

    def test_visible_drawer_refreshes_after_task_finishes_and_stops_when_hidden(self):
        task = self.store.create_task(shop_db_id=1)
        self.store.update_task(task["task_id"], status="running")
        drawer = self._drawer()
        drawer.load_tasks()
        drawer.show()
        self.addCleanup(drawer.close)
        self.assertTrue(drawer._timer.isActive())

        self.store.update_task(task["task_id"], status="succeeded")
        drawer.load_tasks()
        self.assertTrue(drawer._timer.isActive())
        drawer.hide()
        self.assertFalse(drawer._timer.isActive())

    def test_empty_open_drawer_detects_new_task_and_preserves_selection(self):
        drawer = self._drawer()
        drawer.load_tasks()
        drawer.show()
        self.addCleanup(drawer.close)
        self.assertTrue(drawer._timer.isActive())
        first = self.store.create_task(shop_db_id=1)
        drawer._auto_refresh()
        self.assertEqual(drawer.table.rowCount(), 1)
        drawer.table.selectRow(0)
        self.store.create_task(shop_db_id=2)
        drawer._auto_refresh()
        self.assertEqual(drawer.table.rowCount(), 2)
        self.assertEqual(drawer.table.item(drawer.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), first['task_id'])

    def test_learning_progress_updates_during_sync_read_failure(self):
        sync = self.store.create_task(shop_db_id=1)
        learning = {
            "task_id": "learn-fixture", "shop_db_id": 1, "shop_name": "启动时的店铺",
            "platform": "拼多多", "goods_id": "123456789012345",
            "current_goods_name": "示例商品", "current": 0, "total": 1,
            "status": "running", "created_at": sync["created_at"],
        }
        drawer = self._drawer(shop_lookup=lambda: {1: ("当前同步店铺", "抖音")},
                              learning_tasks=lambda: [learning])
        drawer.load_tasks()
        self.assertEqual(drawer.table.rowCount(), 2)
        self.assertEqual(drawer.table.item(0, 0).text(), "启动时的店铺")
        self.assertEqual(drawer.table.item(0, 3).text(), "商品学习")
        self.assertEqual(drawer.table.item(1, 0).text(), "当前同步店铺")
        drawer.table.selectRow(0)

        learning.update(status="unverified", current=1, detail="执行器报告完成，请核对商品")
        with patch.object(self.store, "list_tasks", side_effect=OSError("fixture read failure")):
            drawer.load_tasks()

        self.assertEqual(drawer.table.rowCount(), 2)
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), "learn-fixture")
        self.assertEqual(drawer.table.item(0, 2).text(), "1/1")
        self.assertEqual(drawer.table.item(0, 4).text(), "待核验")
        self.assertIn("123456789012345", drawer.table.item(0, 2).toolTip())
        self.assertIn("同步任务读取失败", drawer._summary_label.text())
        self.assertIn("显示 2 条", drawer._summary_label.text())
        drawer._kind_filter.setCurrentIndex(drawer._kind_filter.findData("learning"))
        self.assertNotIn("同步任务读取失败", drawer._summary_label.text())
        self.assertIn("显示 1 / 已加载 1 条", drawer._summary_label.text())
        drawer._kind_filter.setCurrentIndex(drawer._kind_filter.findData("sync"))
        self.assertIn("同步任务读取失败", drawer._summary_label.text())
        drawer._kind_filter.setCurrentIndex(0)
        drawer._shop_filter.setText("不匹配的店铺")
        self.assertIn("同步任务读取失败", drawer._empty_label.text())
        self.assertIn("没有符合筛选条件的任务", drawer._empty_label.text())
        drawer._shop_filter.clear()
        drawer.table.selectRow(0)
        self.assertTrue(drawer._more_button.isHidden())

        learning.pop("current")
        drawer.load_tasks()
        self.assertEqual(drawer.table.item(0, 2).text(), "1/1")
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), "learn-fixture")
        self.assertIn("商品学习记录读取失败，保留上次结果", drawer._summary_label.text())
        learning.update(current=1)
        drawer.load_tasks()
        self.assertNotIn("商品学习记录读取失败", drawer._summary_label.text())

    def test_task_type_filter_uses_loaded_records_at_narrow_width(self):
        self.store.create_task(shop_db_id=1)
        learning = Mock(return_value=[dict(task_id="learn-fixture", shop_db_id=1, goods_id="101",
                                         current=1, total=1, status="succeeded")])
        drawer = self._drawer(learning_tasks=learning)
        drawer.load_tasks(limit=1)
        drawer.resize(360, 350)
        drawer.show()
        self.addCleanup(drawer.close)
        self.app.processEvents()
        kind = drawer._kind_filter
        self.assertTrue(drawer.rect().contains(kind.rect().translated(kind.mapTo(drawer, QPoint()))))
        kind.setCurrentIndex(kind.findData("learning"))
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertEqual(drawer.table.item(0, 0).data(Qt.ItemDataRole.UserRole), "learn-fixture")
        self.assertTrue(drawer._more_button.isHidden())
        self.assertTrue(drawer._learning_scope.isVisible())
        self.assertNotIn("排队中", drawer._summary_label.text())
        self.assertEqual(drawer._active_count, 1)
        kind.setCurrentIndex(kind.findData("sync"))
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertFalse(drawer._more_button.isHidden())
        self.assertTrue(drawer._learning_scope.isHidden())
        self.assertIn("排队中 1", drawer._summary_label.text())
        drawer._reset_filters()
        self.assertIsNone(kind.currentData())
        self.assertTrue(drawer._learning_scope.isVisible())
        self.assertEqual(drawer.table.rowCount(), 2)
        learning.assert_called_once()
        learning.return_value = []
        drawer.load_tasks()
        kind.setCurrentIndex(kind.findData("learning"))
        self.assertEqual(drawer.table.rowCount(), 0)
        self.assertEqual(drawer._empty_label.text(), "本次运行暂无商品学习任务。")
        self.assertFalse(drawer._reset_filters_button.isHidden())

    def test_batch_learning_shows_running_item_and_partial_failure(self):
        record = {'task_id': 'batch-fixture', 'shop_db_id': 12, 'shop_name': '服装店',
                  'platform': '拼多多', 'batch': True, 'status': 'running',
                  'current': 1, 'total': 2, 'success': 1, 'failed': 0,
                  'goods_id': '123456789012345', 'current_goods_name': '长袖衬衫'}
        drawer = self._drawer(learning_tasks=lambda: [record])
        drawer.load_tasks()
        drawer.table.selectRow(0)
        self.assertEqual(drawer.table.item(0, 2).text(), '1/2')
        self.assertEqual(drawer.table.item(0, 3).text(), '批量学习')
        self.assertIn('长袖衬衫 · 商品 ID 123456789012345', drawer.table.item(0, 2).toolTip())
        self.assertIn("正在学习当前商品", drawer.table.item(0, 2).toolTip())
        for current, expected in ((0, "等待首件商品开始"), (1, "等待下一件商品开始"),
                                  (2, "等待批次结果")):
            record.update(current=current, goods_id="", current_goods_name="")
            drawer.load_tasks()
            self.assertIn(expected, drawer.table.item(0, 2).toolTip())

        record.update(status='failed', current=2, failed=1, goods_id='', current_goods_name='',
                      detail='批量学习已结束。请核对商品知识。')
        drawer.load_tasks()
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), 'batch-fixture')
        drawer._status_filter.setCurrentIndex(drawer._status_filter.findData("failed"))
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertEqual(drawer.table.item(0, 4).text(), '部分失败')
        details = drawer.table.item(0, 2).data(Qt.ItemDataRole.AccessibleDescriptionRole)
        self.assertIn('报告成功 1 件，失败 1 件', details)
        self.assertIn('本次运行记录', details)

    def test_learning_status_shows_database_check_separately_from_worker_report(self):
        record = {'task_id': 'batch-fixture', 'shop_db_id': 12, 'shop_name': '示例店',
                  'platform': '拼多多', 'batch': True, 'current': 2, 'total': 2,
                  'success': 2, 'failed': 0, 'verified': 1, 'unverified': 1, 'status': 'unverified'}
        drawer = self._drawer(learning_tasks=lambda: [record])
        drawer.load_tasks()
        self.assertEqual(drawer.table.item(0, 4).text(), '待核验')
        details = drawer.table.item(0, 2).data(Qt.ItemDataRole.AccessibleDescriptionRole)
        self.assertIn('报告成功 2 件', details)
        self.assertIn('本地已核对 1 件，待核验 1 件', details)
        self.assertIn('未记录进一步的学习结果说明', details)
        self.assertNotIn('正在逐个学习商品', details)

        record.update(status='succeeded', verified=2, unverified=0)
        drawer.load_tasks()
        self.assertEqual(drawer.table.item(0, 4).text(), '已核对')

    def test_refresh_keeps_horizontal_position_and_respects_cleared_selection(self):
        self.store.create_task(shop_db_id=1)
        drawer = self._drawer()
        drawer.show()
        self.addCleanup(drawer.close)
        drawer.load_tasks()
        drawer.table.setColumnWidth(5, 800)
        self.app.processEvents()
        drawer.table.selectRow(0)
        drawer.table.clearSelection()
        slider = drawer.table.horizontalScrollBar()
        slider.setValue(slider.maximum())
        position = slider.value()
        self.assertGreater(position, 0)

        self.store.create_task(shop_db_id=2)
        drawer.load_tasks()
        self.assertFalse(drawer.table.selectedItems())
        self.assertEqual(slider.value(), position)

    def test_visible_timer_discovers_a_task_created_after_opening(self):
        drawer = self._drawer()
        drawer.load_tasks()
        drawer.show()
        self.addCleanup(drawer.close)
        drawer._timer.setInterval(30)
        inserted = QSignalSpy(drawer.table.model().rowsInserted)
        self.store.create_task(shop_db_id=1)
        self.assertTrue(len(inserted) or inserted.wait(2000))
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertTrue(drawer.table.isVisible())

    def test_load_more_preserves_selection_and_limit_during_refresh(self):
        tasks = [self.store.create_task(shop_db_id=i) for i in range(1, 4)]
        drawer = self._drawer()
        drawer.load_tasks(limit=2)
        drawer.show()
        self.addCleanup(drawer.close)
        self.app.processEvents()
        self.assertEqual(drawer.table.rowCount(), 2)
        self.assertEqual(drawer._summary_label.text(), '显示 2 条，排队中 2')
        self.assertEqual(drawer.table.item(0, 4).text(), '排队中')
        self.assertEqual(drawer.table.item(0, 2).text(), '未开始')
        self.assertIn('尚未开始处理', drawer.table.item(0, 2).data(Qt.ItemDataRole.AccessibleDescriptionRole))
        self.assertTrue(drawer._more_button.isVisible())
        drawer.table.selectRow(0)
        drawer._more_button.click()
        self.assertEqual(drawer.table.rowCount(), 3)
        self.assertEqual(drawer.table.item(drawer.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), tasks[-1]['task_id'])
        self.assertFalse(drawer._more_button.isVisible())
        drawer._auto_refresh()
        self.assertEqual(drawer.table.rowCount(), 3)

    def test_narrow_drawer_keeps_platform_visible_for_identical_shop_names(self):
        self.store.create_task(shop_db_id=1)
        self.store.create_task(shop_db_id=2)
        drawer = self._drawer(shop_lookup=lambda: {1: ('同名店', '抖音'), 2: ('同名店', '拼多多')})
        drawer.load_tasks()
        drawer.show()
        self.addCleanup(drawer.close)
        drawer.resize(480, 420)
        self.app.processEvents()
        self.assertTrue(drawer.table.isColumnHidden(1))
        self.assertEqual({drawer.table.item(row, 0).text() for row in range(2)},
                         {'抖音 · 同名店', '拼多多 · 同名店'})
        drawer.table.selectRow(0)
        selected = drawer.table.item(0, 0).data(Qt.ItemDataRole.UserRole)
        drawer.resize(680, 420)
        self.app.processEvents()
        self.assertFalse(drawer.table.isColumnHidden(1))
        self.assertEqual(drawer.table.item(0, 0).text(), '同名店')
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), selected)

    def test_load_more_is_reachable_in_narrow_drawer(self):
        self.store.create_task(shop_db_id=1)
        drawer = self._drawer()
        drawer.load_tasks(limit=1)
        drawer.resize(360, 350)
        drawer.show()
        self.addCleanup(drawer.close)
        self.app.processEvents()
        button = drawer._more_button
        bounds = button.rect().translated(button.mapTo(drawer, QPoint()))
        self.assertTrue(drawer.rect().contains(bounds), (drawer.size(), bounds))
        for control in (drawer._platform_filter, drawer._shop_filter, drawer._status_filter):
            bounds = control.rect().translated(control.mapTo(drawer, QPoint()))
            self.assertTrue(control.isVisible())
            self.assertTrue(drawer.rect().contains(bounds), (drawer.size(), bounds))
        self.assertFalse(drawer.table.isColumnHidden(4))
        self.assertTrue(drawer.table.isColumnHidden(1))
        self.assertTrue(drawer.table.isColumnHidden(5))
        self.assertEqual(drawer.table.horizontalScrollBar().maximum(), 0)
        drawer.resize(640, 350)
        self.app.processEvents()
        self.assertFalse(drawer.table.isColumnHidden(1))
        self.assertFalse(drawer.table.isColumnHidden(5))

    def test_explicit_read_error_keeps_last_results_and_recovers(self):
        self.store.create_task(shop_db_id=1)
        drawer = self._drawer()
        drawer.load_tasks()
        drawer.show()
        self.addCleanup(drawer.close)
        with patch.object(self.store, 'list_tasks', side_effect=OSError('test')):
            drawer._auto_refresh()
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertIn('读取失败', drawer._summary_label.text())
        self.store.create_task(shop_db_id=2)
        drawer._refresh_button.click()
        self.assertEqual(drawer.table.rowCount(), 2)
        self.assertNotIn('读取失败', drawer._summary_label.text())

    def test_shop_metadata_failure_preserves_existing_filtered_task(self):
        task = self.store.create_task(shop_db_id=1)
        lookup = Mock(return_value={1: ("示例店铺", "douyin")})
        drawer = SyncTaskDrawer(store=self.store, shop_lookup=lookup)
        self.addCleanup(drawer.close)
        drawer.load_tasks()
        drawer._shop_filter.setText("示例店铺")
        drawer.table.selectRow(0)

        lookup.side_effect = OSError("fixture read failure")
        drawer.load_tasks()
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), task["task_id"])
        self.assertIn("暂显示上次名称和平台", drawer._summary_label.text())

        lookup.side_effect = None
        lookup.return_value = {1: ("已改名店铺", "douyin")}
        drawer.load_tasks()
        self.assertEqual(drawer.table.rowCount(), 0)
        self.assertIn("没有符合筛选条件", drawer._empty_label.text())

    def test_sync_task_retains_its_shop_when_the_directory_loses_or_rebinds_it(self):
        from types import SimpleNamespace
        from PyQt6.QtWidgets import QDialog, QLabel, QPlainTextEdit
        from sqlalchemy import create_engine, delete
        from sqlalchemy.orm import Session
        from database.models import Channel, Shop
        from ui.Knowledge_ui import KnowledgeUI

        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        Channel.__table__.create(engine)
        Shop.__table__.create(engine)
        with Session(engine) as session, session.begin():
            session.add(Channel(id=5, channel_name="douyin"))
            session.add(Shop(id=1, channel_id=5, shop_id="original", shop_name="原示例店"))
        owner = SimpleNamespace(knowledge_service=SimpleNamespace(get_session=lambda: Session(engine)),
                                _identity_map=KnowledgeUI._identity_map)

        def lookup():
            return KnowledgeUI._shop_name_platform_map(owner, include_binding=True)

        original = self.store.create_task(shop_db_id=1)
        drawer = self._drawer(shop_lookup=lookup)
        drawer.load_tasks()
        drawer._platform_filter.setCurrentIndex(drawer._platform_filter.findData("douyin"))
        drawer.table.selectRow(0)
        with Session(engine) as session, session.begin():
            session.execute(delete(Shop).where(Shop.id == 1))
        drawer.load_tasks()
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), original["task_id"])
        self.assertEqual(drawer.table.item(0, 0).text(), "原示例店")
        self.assertIn("暂显示上次名称和平台", drawer._summary_label.text())

        with Session(engine) as session, session.begin():
            session.add(Shop(id=1, channel_id=5, shop_id="replacement", shop_name="新示例店"))
        new = self.store.create_task(shop_db_id=1)
        drawer.load_tasks()
        rows = {drawer.table.item(row, 0).data(Qt.ItemDataRole.UserRole): row
                for row in range(drawer.table.rowCount())}
        self.assertEqual(set(rows), {original["task_id"], new["task_id"]})
        old_item = drawer.table.item(rows[original["task_id"]], 0)
        new_item = drawer.table.item(rows[new["task_id"]], 0)
        self.assertEqual(old_item.text(), "原示例店")
        self.assertEqual(new_item.text(), "新示例店")
        self.assertIn("绑定已变化", old_item.data(Qt.ItemDataRole.AccessibleDescriptionRole))
        self.assertNotIn("绑定已变化", new_item.data(Qt.ItemDataRole.AccessibleDescriptionRole))
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), original["task_id"])

        def inspect(dialog):
            self.assertIn("原示例店", dialog.findChild(QPlainTextEdit).toPlainText())
            notices = "\n".join(label.text() for label in dialog.findChildren(QLabel))
            self.assertIn("绑定已变化", notices)
            self.assertEqual(notices.count("暂显示上次名称和平台"), 1)
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", inspect):
            drawer._task_details_button.click()

        def inspect_current(dialog):
            self.assertIn("新示例店", dialog.findChild(QPlainTextEdit).toPlainText())
            self.assertFalse(any("店铺资料待核验" in label.text() or "绑定已变化" in label.text()
                                 for label in dialog.findChildren(QLabel)))
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", inspect_current):
            drawer.table.selectRow(rows[new["task_id"]])
            drawer._task_details_button.click()

    def test_first_empty_read_offers_refresh_without_claiming_no_tasks(self):
        drawer = self._drawer()
        with patch.object(self.store, "list_tasks", return_value=[]):
            drawer.load_tasks()
        self.assertEqual(drawer.table.rowCount(), 0)
        self.assertIn("未读到任务记录", drawer._empty_label.text())
        self.assertIn("刷新", drawer._empty_label.text())

    def test_ambiguous_empty_read_preserves_existing_tasks_until_recovery(self):
        task = self.store.create_task(shop_db_id=1)
        drawer = self._drawer()
        drawer.load_tasks()
        drawer.table.selectRow(0)
        with patch.object(self.store, "list_tasks", return_value=[]):
            drawer.load_tasks()
            drawer.load_tasks()
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertIn("保留上次结果", drawer._summary_label.text())
        self.assertEqual(drawer.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), task["task_id"])

        drawer.load_tasks()
        self.assertNotIn("保留上次结果", drawer._summary_label.text())
        self.assertEqual(drawer.table.rowCount(), 1)

    def test_malformed_progress_preserves_previously_loaded_table(self):
        task = self.store.create_task(shop_db_id=1)
        drawer = self._drawer()
        drawer.load_tasks()
        item = drawer.table.item(0, 0)

        with patch.object(self.store, "list_tasks", return_value=[dict(task, current="invalid")]):
            drawer.load_tasks()
        self.assertIs(drawer.table.item(0, 0), item)
        self.assertIn("读取失败", drawer._summary_label.text())

        drawer.load_tasks()
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertNotIn("读取失败", drawer._summary_label.text())

    def test_failed_load_more_retries_same_limit(self):
        drawer = self._drawer()
        limit = drawer._task_limit
        with patch.object(self.store, 'list_tasks', side_effect=OSError('test')) as read:
            drawer._load_more()
            drawer._load_more()
        self.assertEqual([call.args for call in read.call_args_list], [(limit + 50,), (limit + 50,)])
        self.assertEqual(drawer._task_limit, limit)

    def test_failure_filter_can_load_older_tasks_from_empty_filtered_page(self):
        failed = self.store.create_task(shop_db_id=1)
        self.store.update_task(failed['task_id'], status='failed')
        self.store.create_task(shop_db_id=2)
        drawer = self._drawer(shop_lookup=lambda: {1: ("原店铺", "拼多多"), 2: ("新店铺", "抖音")})
        drawer.load_tasks(1)
        drawer._platform_filter.setCurrentIndex(drawer._platform_filter.findData("pinduoduo"))
        drawer._shop_filter.setText("原店铺")
        drawer._status_filter.setCurrentIndex(drawer._status_filter.findData("failed"))
        self.assertEqual(drawer.table.rowCount(), 0)
        self.assertIn('失败 0 / 已加载 1 条', drawer._summary_label.text())
        self.assertNotIn('排队中', drawer._summary_label.text())
        self.assertFalse(drawer._more_button.isHidden())
        drawer._more_button.click()
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertEqual(drawer.table.item(0, 4).text(), '失败')
        self.assertIn('失败 1 / 已加载 2 条', drawer._summary_label.text())
        self.assertNotIn('排队中', drawer._summary_label.text())
        drawer._status_filter.setCurrentIndex(0)
        drawer._shop_filter.clear()
        drawer._platform_filter.setCurrentIndex(0)
        self.assertEqual(drawer.table.rowCount(), 2)

    def test_empty_state_swaps_table_for_hint(self):
        drawer = self._drawer()
        drawer.load_tasks()
        drawer.show()
        self.addCleanup(drawer.close)
        self.assertFalse(drawer.table.isVisible())
        self.assertTrue(drawer._empty_label.isVisible())

        self.store.create_task(shop_db_id=1)
        drawer.load_tasks()
        self.assertTrue(drawer.table.isVisible())
        self.assertFalse(drawer._empty_label.isVisible())

    def test_status_text_and_colors_come_from_theme_tokens(self):
        self.assertEqual(STATUS_TEXT["succeeded"], "已完成")
        self.assertEqual(STATUS_TEXT["interrupted"], "已中断")
        self.assertEqual(STATUS_COLOR["succeeded"], TOKENS.success)
        self.assertEqual(STATUS_COLOR["running"], TOKENS.blue)
        self.assertEqual(STATUS_COLOR["failed"], TOKENS.danger)


if __name__ == "__main__":
    unittest.main()
