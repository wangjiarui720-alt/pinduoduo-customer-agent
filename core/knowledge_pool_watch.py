"""案例池质量定时巡检（daemon 线程，复用 scripts.check_knowledge_pool.scan_pool）。

与 core/comfort_metrics 的周期采集同一模式：幂等启动、单次异常不终止循环、
daemon 随主进程退出。结果落 runtime/knowledge_pool_check_latest.json，
可疑条目 >0 时记 WARN 日志。巡检只发现候选，处置仍由人工在知识库界面
停用/启用（与 scripts/check_knowledge_pool.py 的口径一致）。
"""
import json
import threading
import time
from pathlib import Path

from utils.logger_loguru import get_logger

logger = get_logger("KnowledgePoolWatch")

_OUTPUT = Path("runtime/knowledge_pool_check_latest.json")

_watcher_thread = None
_watcher_lock = threading.Lock()
_stop_event = threading.Event()


def run_pool_check(output_path=None, scanner=None) -> dict:
    """执行一次扫描并落盘，返回带 checked_at 的结果。

    scanner 可注入（测试/定制）；默认构造 KnowledgeService 现扫真实库。
    scanner 抛异常时向上传播（周期循环里统一兜底）。
    """
    path = Path(output_path) if output_path else _OUTPUT
    if scanner is None:
        from scripts.check_knowledge_pool import scan_pool

        from database.knowledge_service import KnowledgeService

        service = KnowledgeService()
        scanner = lambda: scan_pool(service)  # noqa: E731
    result = scanner()
    payload = dict(result, checked_at=time.time())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    bad = result.get("bad") or []
    if bad:
        logger.warning(
            f"案例池巡检发现 {len(bad)} 条可疑"
            f"（明细见 {path.name}，人工核实勿自动停用）")
    else:
        logger.info(f"案例池巡检通过（启用 {result.get('total', 0)} 条）")
    return payload


def start_pool_watch(interval_hours=24.0, first_delay_seconds=180.0,
                     output_path=None, scanner=None) -> bool:
    """幂等启动定时巡检；已在运行返回 False。"""
    global _watcher_thread
    with _watcher_lock:
        if _watcher_thread is not None and _watcher_thread.is_alive():
            return False
        _stop_event.clear()
        interval = max(float(interval_hours), 0.01) * 3600.0
        first_delay = max(float(first_delay_seconds), 0.0)

        def _loop():
            if first_delay and _stop_event.wait(first_delay):
                return
            while not _stop_event.is_set():
                try:
                    run_pool_check(output_path=output_path, scanner=scanner)
                except Exception as exc:
                    logger.warning(
                        f"案例池巡检失败（不影响运行）: {type(exc).__name__}: {exc}")
                if _stop_event.wait(interval):
                    return

        _watcher_thread = threading.Thread(
            target=_loop, daemon=True, name="knowledge-pool-watch")
        _watcher_thread.start()
        return True


def stop_pool_watch():
    """置位停止标志；daemon 线程在当前等待点退出，不强杀。"""
    _stop_event.set()
