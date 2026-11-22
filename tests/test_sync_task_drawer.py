# -*- coding: utf-8 -*-
"""任务进度抽屉（OneDesk productlearncontrol TaskDrawer 对齐）行为测试。"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QRect, QSize, QPoint  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from database.product_sync_tasks import ProductSyncTaskStore  # noqa: E402
from ui.sync_task_drawer import STATUS_COLOR, STATUS_TEXT, SyncTaskDrawer, _drawer_bounds  # noqa: E402
from ui.theme import TOKENS  # noqa: E402


class SyncTaskDrawerTest(unittest.TestCase):
    def test_activate_task_opens_read_only_plain_text_details(self):
        from PyQt6.QtWidgets import QDialog, QPlainTextEdit

        failed = self.store.create_task(shop_db_id=1)
        self.store.update_task(failed['task_id'], status='failed', last_error='<b>读取失败</b>')
        drawer = self._drawer()
        drawer.load_tasks()

        def inspect(dialog):
            details = dialog.findChild(QPlainTextEdit)
            self.assertTrue(details.isReadOnly())
            self.assertIn('<b>读取失败</b>', details.toPlainText())
            self.assertIn(f"任务编号：{failed['task_id']}", details.toPlainText())
            self.assertIn('状态：失败', details.toPlainText())
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, 'exec', inspect):
            drawer.table.itemActivated.emit(drawer.table.item(0, 0))

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.store = ProductSyncTaskStore(
            path=os.path.join(self._tmpdir.name, "tasks.json"))

    def _drawer(self, shop_lookup=None):
        drawer = SyncTaskDrawer(shop_lookup=shop_lookup, store=self.store)
        self.addCleanup(drawer.deleteLater)
        return drawer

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
        available = QRect(0, 0, 500, 350)
        class Owner(QWidget):
            def screen(self):
                return SimpleNamespace(availableGeometry=lambda: available)
        owner = Owner()
        owner.setGeometry(0, 0, 500, 350)
        drawer = SyncTaskDrawer(parent=owner, store=self.store)
        self.addCleanup(drawer.deleteLater)
        self.addCleanup(owner.deleteLater)
        drawer.show()
        self.addCleanup(drawer.close)
        self.app.processEvents()
        self.assertTrue(available.contains(drawer.frameGeometry()),
                        (drawer.frameGeometry(), drawer.minimumSize(), drawer.minimumSizeHint()))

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
        self.store.create_task(shop_db_id=1)
        QTest.qWait(120)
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
        self.assertEqual(drawer._summary_label.text(), '显示 2 条，进行中 2')
        self.assertTrue(drawer._more_button.isVisible())
        drawer.table.selectRow(0)
        drawer._more_button.click()
        self.assertEqual(drawer.table.rowCount(), 3)
        self.assertEqual(drawer.table.item(drawer.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), tasks[-1]['task_id'])
        self.assertFalse(drawer._more_button.isVisible())
        drawer._auto_refresh()
        self.assertEqual(drawer.table.rowCount(), 3)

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
        drawer = self._drawer()
        drawer.load_tasks(1)
        drawer._failed_only.click()
        self.assertEqual(drawer.table.rowCount(), 0)
        self.assertIn('失败 0 / 已加载 1 条', drawer._summary_label.text())
        self.assertIn('进行中 1', drawer._summary_label.text())
        self.assertFalse(drawer._more_button.isHidden())
        drawer._more_button.click()
        self.assertEqual(drawer.table.rowCount(), 1)
        self.assertEqual(drawer.table.item(0, 4).text(), '失败')
        self.assertIn('失败 1 / 已加载 2 条', drawer._summary_label.text())
        self.assertIn('进行中 1', drawer._summary_label.text())
        drawer._failed_only.click()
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
