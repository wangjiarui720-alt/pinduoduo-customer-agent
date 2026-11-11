"""超时未回复巡查（3 分钟一次的常驻排查动作）。

平台在飞鸽侧显著提示"超时未回复"（3 分钟人工回复率考核），而扫描器对
其中一部分形态（图片消息、未核验消息、平台卡封尾）无法产生候选。本模块
周期读取车队状态，把"有候选待发/有被封会话/有巡查行"的抖店快照追加落盘，
让这些会话始终可见、可追溯，也为后续门禁扩展提供观察样本。

只读 fleet JSON + 追加本地 jsonl，不触碰页面与接待状态机。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FLEET = ROOT / "runtime/reception_fleet_status.json"
DEFAULT_OUT = ROOT / "runtime/unreplied_watchdog.jsonl"

_thread: threading.Thread | None = None
_stop = threading.Event()
_lock = threading.Lock()


def sweep_once(fleet_path=DEFAULT_FLEET, out_path=DEFAULT_OUT, now=None):
    """单次巡查：返回写入的行数（无异常路径对外抛错由调用方决定）。"""
    path = Path(fleet_path)
    if not path.exists():
        return 0
    raw = json.loads(path.read_text(encoding="utf-8"))
    stores = raw.get("stores") if isinstance(raw, dict) else None
    if not isinstance(stores, list):
        return 0
    rows = []
    for store in stores:
        if not isinstance(store, dict) or store.get("platform") != "douyin":
            continue
        pending = store.get("runtime", {}).get("pending_replies") if isinstance(store.get("runtime"), dict) else None
        if not isinstance(pending, dict):
            continue
        candidates = pending.get("candidate_count")
        sealed = pending.get("system_tail_unverified")
        watchdog = pending.get("watchdog")
        queued = pending.get("queued_total")
        interesting = (isinstance(candidates, int) and candidates > 0) \
            or (isinstance(sealed, int) and sealed > 0) \
            or (isinstance(queued, int) and queued > 0) \
            or isinstance(watchdog, list) and watchdog
        if not interesting:
            continue
        rows.append({"ts": round(now if now is not None else time.time(), 3),
                     "alias": store.get("alias"), "phase": pending.get("phase"),
                     "candidates": candidates if isinstance(candidates, int) else 0,
                     "system_tail": sealed if isinstance(sealed, int) else 0,
                     "queued": queued if isinstance(queued, int) else 0,
                     "watchdog": watchdog if isinstance(watchdog, list) else []})
    if not rows:
        return 0
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(rows)


def _loop(fleet_path, out_path, interval, stop):
    while not stop.wait(interval):
        try:
            sweep_once(fleet_path, out_path)
        except Exception:
            pass  # 单次异常不终止循环（与池巡检同纪律）。


def start_watchdog(interval_seconds=180.0, *, fleet_path=DEFAULT_FLEET, out_path=DEFAULT_OUT,
                   first_delay_seconds=60.0):
    """幂等启动常驻巡查；返回线程或 None（已在跑）。"""
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return None
        interval = max(30.0, float(interval_seconds))
        stop = threading.Event()
        _stop = stop
        _thread = threading.Thread(target=_loop, args=(fleet_path, out_path, interval, stop),
                                   daemon=True, name="reception-unreplied-watchdog")
        _thread.start()
    return _thread


def stop_watchdog():
    """置位停止标记；不强杀线程（daemon 随主进程退出）。"""
    _stop.set()
