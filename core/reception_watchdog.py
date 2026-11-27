"""巡查各店铺的脱敏状态，不将平台样本或累计入队次数当成当前积压。"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from core.reception_reply_obligation import SUPPORTED_PLATFORMS

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FLEET = ROOT / "runtime/reception_fleet_status.json"
DEFAULT_OUT = ROOT / "runtime/unreplied_watchdog.jsonl"

_thread: threading.Thread | None = None
_stop = threading.Event()
_lock = threading.Lock()
_PHASES = frozenset({"READY", "PARTIAL", "SOURCE_MANAGED", "WAIT", "OFF", "READING",
                    "READ_TIMEOUT", "UNVERIFIED", "UNSUPPORTED"})
_COVERAGES = frozenset({"LOADED_CACHE", "PANEL_FIRST_PAGE", "PARTIAL_SAMPLE"})


def _count(value):
    return value if type(value) is int and 0 <= value <= 1000000000 else None


def sweep_once(fleet_path=DEFAULT_FLEET, out_path=DEFAULT_OUT, now=None):
    """Append counts from the existing status snapshot only."""
    path = Path(fleet_path)
    if not path.exists():
        return 0
    raw = json.loads(path.read_text(encoding="utf-8"))
    stores = raw.get("stores") if type(raw) is dict else None
    if type(stores) is not list or raw.get("host_state") != "running":
        return 0
    at = round(time.time() if now is None else now, 3)
    rows = []
    for store in stores:
        if type(store) is not dict:
            continue
        platform, alias = store.get("platform"), store.get("alias")
        if (type(platform) is not str or platform not in SUPPORTED_PLATFORMS | {"other"}
                or type(alias) is not str or re.fullmatch(r"shop-[1-9][0-9]{0,5}", alias) is None):
            continue
        runtime = store.get("runtime")
        runtime = runtime if type(runtime) is dict else {}
        pending = runtime.get("pending_replies")
        pending = pending if type(pending) is dict else {}
        phase, coverage = pending.get("phase"), pending.get("coverage")
        phase = phase if type(phase) is str and phase in _PHASES else "UNREPORTED"
        coverage = coverage if type(coverage) is str and coverage in _COVERAGES else None
        candidate_count = _count(pending.get("candidate_count")) if phase in {"READY", "PARTIAL", "SOURCE_MANAGED"} else None
        queued = _count(runtime.get("queued"))
        active = runtime.get("in_flight")
        active = active if type(active) is bool else None
        obligations = store.get("obligations")
        keys = ("open", "in_flight", "needs_human")
        obligations = ({key: obligations[key] for key in keys} if type(obligations) is dict
                       and all(_count(obligations.get(key)) is not None for key in keys) else None)
        alerts = _count(pending.get("watchdog_sample_count"))
        stuck = _count(pending.get("stuck_sample_count"))
        if not (candidate_count or queued or active or alerts or stuck or
                (obligations and any(obligations.values())) or phase in {
                    "PARTIAL", "READ_TIMEOUT", "UNVERIFIED", "UNSUPPORTED", "UNREPORTED"}):
            continue
        rows.append({"ts": at, "alias": alias, "platform": platform, "phase": phase,
                     "coverage": coverage, "candidates": candidate_count, "queued": queued,
                     "dispatch_active": active, "watchdog_sample_count": alerts,
                     "stuck_sample_count": stuck, "obligations": obligations})
    if not rows:
        return 0
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as handle:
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
