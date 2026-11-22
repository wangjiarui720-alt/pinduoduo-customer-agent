"""商品知识同步任务中心（B-31 对齐）。

把"同步进度条"升级为可持久化、重启后可追踪的任务记录：

- 每次商品知识同步落一条任务（queued → running → succeeded/failed/cancelled）；
- 应用重启时把遗留的 running/queued 标记为 interrupted（真实子进程已随
  旧进程死亡，不能再假装在跑）；
- 进度（current/total/success/failed、当前商品、last_error）随回调刷新，
  失败不显示学习成功。

只做记录与状态机，不改变既有同步实现；UI 仍由调用方驱动。
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from utils.logger_loguru import get_logger

logger = get_logger("ProductSyncTasks")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TASKS_PATH = PROJECT_ROOT / "runtime" / "product_sync_tasks.json"

ACTIVE_STATUSES = ("queued", "running")
FINAL_STATUSES = ("succeeded", "failed", "cancelled", "interrupted")


def _now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class ProductSyncTaskStore:
    """商品知识同步任务的 JSON 持久化存储（原子写入、线程安全）。"""

    def __init__(self, path: Path | str = DEFAULT_TASKS_PATH, max_records: int = 200):
        self.path = Path(path)
        self.max_records = max_records
        self._lock = threading.RLock()

    # ---------- 存储 ----------

    def _load(self) -> List[Dict[str, Any]]:
        try:
            with open(self.path, "r", encoding="utf-8") as file:
                data = json.load(file)
            records = data.get("tasks", []) if isinstance(data, dict) else []
            return [record for record in records if isinstance(record, dict)]
        except FileNotFoundError:
            return []
        except Exception as exc:
            logger.warning(f"任务存储读取失败，按空处理: {type(exc).__name__}: {exc}")
            return []

    def _save(self, records: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(".tmp")
        with open(temp_path, "w", encoding="utf-8") as file:
            json.dump({"tasks": records}, file, ensure_ascii=False, indent=2)
        os.replace(temp_path, self.path)

    # ---------- 状态机 ----------

    def create_task(self, shop_db_id: int, max_goods: int = 200,
                    include_existing: bool = False) -> Dict[str, Any]:
        task_id = f"task-{int(time.time() * 1000)}-{random.randint(1000, 9999)}"
        record = {
            "task_id": task_id,
            "shop_db_id": int(shop_db_id),
            "max_goods": int(max_goods),
            "include_existing": bool(include_existing),
            "status": "queued",
            "created_at": _now_text(),
            "started_at": "",
            "finished_at": "",
            "current": 0,
            "total": 0,
            "success": 0,
            "failed": 0,
            "current_goods_name": "",
            "last_error": "",
        }
        with self._lock:
            records = self._load()
            records.insert(0, record)
            self._save(records[: self.max_records])
        return dict(record)

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for record in self._load():
                if record.get("task_id") == task_id:
                    return dict(record)
        return None

    def list_tasks(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            records = self._load()
        return [dict(record) for record in records[: max(0, int(limit))]]

    def update_task(self, task_id: str, **fields) -> Optional[Dict[str, Any]]:
        with self._lock:
            records = self._load()
            for record in records:
                if record.get("task_id") != task_id:
                    continue
                record.update({key: value for key, value in fields.items()})
                self._save(records)
                return dict(record)
        return None

    def request_cancel(self, task_id: str) -> bool:
        updated = self.update_task(task_id, cancel_requested=True)
        return updated is not None

    def is_cancel_requested(self, task_id: str) -> bool:
        task = self.get_task(task_id)
        return bool(task and task.get("cancel_requested"))

    def recover_on_boot(self) -> int:
        """启动恢复：遗留的 queued/running 一律标记 interrupted，返回条数。"""
        recovered = 0
        with self._lock:
            records = self._load()
            changed = False
            for record in records:
                if record.get("status") in ACTIVE_STATUSES:
                    record["status"] = "interrupted"
                    record["finished_at"] = _now_text()
                    record.setdefault("last_error", "")
                    record["last_error"] = record["last_error"] or "应用重启，任务中断"
                    recovered += 1
                    changed = True
            if changed:
                self._save(records)
        if recovered:
            logger.info(f"商品知识同步任务恢复：{recovered} 条遗留任务标记为 interrupted")
        return recovered


def run_sync_task(store: ProductSyncTaskStore, product_sync, task_id: str,
                  progress_callback: Optional[Callable[[Any], None]] = None) -> Dict[str, Any]:
    """在调用线程执行同步任务并持久化进度（阻塞调用）。

    product_sync 需提供 sync_shop_via_browser(...) 与 is_cancelled()/cancel()，
    即既有的 ProductSyncService；测试可注入假实现。
    """
    task = store.get_task(task_id)
    if task is None:
        raise ValueError(f"unknown_sync_task: {task_id}")
    store.update_task(task_id, status="running", started_at=_now_text())

    def on_progress(progress):
        store.update_task(
            task_id,
            current=getattr(progress, "current", 0),
            total=getattr(progress, "total", 0),
            success=getattr(progress, "success", 0),
            failed=getattr(progress, "failed", 0),
            current_goods_name=getattr(progress, "current_goods_name", ""),
        )
        if progress_callback is not None:
            try:
                progress_callback(progress)
            except Exception:
                pass
        if store.is_cancel_requested(task_id) and not product_sync.is_cancelled():
            product_sync.cancel()

    try:
        progress = product_sync.sync_shop_via_browser(
            shop_db_id=task["shop_db_id"],
            max_goods=task["max_goods"],
            include_existing=task["include_existing"],
            progress_callback=on_progress,
        )
    except Exception as exc:
        logger.error(f"商品知识同步任务失败: {type(exc).__name__}: {exc}")
        return store.update_task(task_id, status="failed", finished_at=_now_text(),
                                 last_error=f"{type(exc).__name__}: {exc}") or {}

    last_error = getattr(progress, "last_error", "") or ""
    if getattr(progress, "cancelled", False):
        status = "cancelled"
    elif last_error:
        # fatal（会话失效/无 chromium 等）按失败结算，不冒充成功。
        status = "failed"
    else:
        status = "succeeded"
    return store.update_task(
        task_id, status=status, finished_at=_now_text(),
        current=getattr(progress, "current", 0),
        total=getattr(progress, "total", 0),
        success=getattr(progress, "success", 0),
        failed=getattr(progress, "failed", 0),
        current_goods_name=getattr(progress, "current_goods_name", ""),
        last_error=last_error,
    ) or {}
