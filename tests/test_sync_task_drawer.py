# -*- coding: utf-8 -*-
"""任务进度抽屉（OneDesk productlearncontrol TaskDrawer 对齐）行为测试。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from database.product_sync_tasks import ProductSyncTaskStore  # noqa: E402
from ui.sync_task_drawer import STATUS_COLOR, STATUS_TEXT, SyncTaskDrawer  # noqa: E402
from ui.theme import TOKENS  # noqa: E402


class SyncTaskDrawerTest(unittest.TestCase):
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

    def test_columns_match_onedesk_taskdrawer(self):
        drawer = self._drawer()
        self.assertEqual(
            [drawer.table.horizontalHeaderItem(c).text()
             for c in range(drawer.table.columnCount())],
            ["店铺名称", "平台", "进度", "类型", "状态", "创建时间"])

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

    def test_running_task_keeps_auto_refresh_timer(self):
        task = self.store.create_task(shop_db_id=1)
        self.store.update_task(task["task_id"], status="running")
        drawer = self._drawer()
        drawer.load_tasks()
        self.assertTrue(drawer._timer.isActive())

        self.store.update_task(task["task_id"], status="succeeded")
        drawer.load_tasks()
        self.assertFalse(drawer._timer.isActive())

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
