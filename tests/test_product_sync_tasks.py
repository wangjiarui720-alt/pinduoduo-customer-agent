"""商品知识同步任务中心：持久化、重启恢复、状态结算不冒充成功。"""
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path

from database.product_sync_tasks import ProductSyncTaskStore, run_sync_task


@dataclass
class FakeProgress:
    total: int = 0
    current: int = 0
    success: int = 0
    failed: int = 0
    current_goods_name: str = ""
    cancelled: bool = False
    last_error: str = ""


class FakeService:
    def __init__(self, progress=None, error=None, cancel_after=None):
        self.progress = progress or FakeProgress()
        self.error = error
        self.cancel_after = cancel_after
        self.cancelled = False
        self.calls = []

    def is_cancelled(self):
        return self.cancelled

    def cancel(self):
        self.cancelled = True

    def sync_shop_via_browser(self, shop_db_id, max_goods, include_existing, progress_callback):
        self.calls.append({"shop_db_id": shop_db_id, "max_goods": max_goods,
                           "include_existing": include_existing})
        self._callback = progress_callback
        if self.cancel_after is not None:
            self.cancel_after -= 1
            if self.cancel_after < 0:
                self.cancel()
        if self.error:
            raise self.error
        if progress_callback is not None:
            progress_callback(self.progress)
        return self.progress


class ProductSyncTaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = ProductSyncTaskStore(Path(self.folder.name) / "tasks.json")

    def test_create_list_update_round_trip(self):
        task = self.store.create_task(shop_db_id=21, max_goods=200)
        self.assertEqual(task["status"], "queued")
        self.assertEqual(self.store.list_tasks()[0]["task_id"], task["task_id"])
        updated = self.store.update_task(task["task_id"], status="running", success=3)
        self.assertEqual(updated["status"], "running")
        self.assertEqual(self.store.get_task(task["task_id"])["success"], 3)

    def test_corrupt_store_fails_open_as_empty(self):
        self.store.path.write_text("not json", encoding="utf-8")
        self.assertEqual(self.store.list_tasks(), [])
        self.assertIsNone(self.store.get_task("missing"))

    def test_recover_on_boot_marks_active_as_interrupted(self):
        first = self.store.create_task(shop_db_id=10)
        second = self.store.create_task(shop_db_id=11)
        self.store.update_task(second["task_id"], status="succeeded")
        recovered = self.store.recover_on_boot()
        self.assertEqual(recovered, 1)
        self.assertEqual(self.store.get_task(first["task_id"])["status"], "interrupted")
        self.assertEqual(self.store.get_task(second["task_id"])["status"], "succeeded")
        self.assertEqual(self.store.recover_on_boot(), 0)

    def test_run_task_succeeds_and_persists_progress(self):
        task = self.store.create_task(shop_db_id=21, max_goods=99, include_existing=True)
        service = FakeService(FakeProgress(total=10, current=10, success=8, failed=2))
        seen = []
        record = run_sync_task(self.store, service, task["task_id"],
                               progress_callback=seen.append)
        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(record["success"], 8)
        self.assertEqual(seen, [service.progress])
        self.assertEqual(service.calls, [{"shop_db_id": 21, "max_goods": 99,
                                          "include_existing": True}])
        self.assertTrue(self.store.get_task(task["task_id"])["finished_at"])

    def test_run_task_fatal_error_is_failed_not_success(self):
        task = self.store.create_task(shop_db_id=21)
        service = FakeService(FakeProgress(last_error="会话失效"))
        record = run_sync_task(self.store, service, task["task_id"])
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["last_error"], "会话失效")

    def test_run_task_exception_is_failed_with_error_text(self):
        task = self.store.create_task(shop_db_id=21)
        service = FakeService(error=RuntimeError("chromium missing"))
        record = run_sync_task(self.store, service, task["task_id"])
        self.assertEqual(record["status"], "failed")
        self.assertIn("RuntimeError", record["last_error"])

    def test_run_task_cancel_request_triggers_service_cancel(self):
        task = self.store.create_task(shop_db_id=21)
        service = FakeService(FakeProgress(cancelled=True), cancel_after=1)
        self.store.request_cancel(task["task_id"])
        record = run_sync_task(self.store, service, task["task_id"])
        self.assertTrue(service.cancelled)
        self.assertEqual(record["status"], "cancelled")

    def test_unknown_task_id_is_rejected(self):
        with self.assertRaises(ValueError):
            run_sync_task(self.store, FakeService(), "task-missing")


if __name__ == "__main__":
    unittest.main()
