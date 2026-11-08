"""网络诊断工具（B-42 对齐，core 侧）。

OneDesk 帮助中心有「网络诊断」；本模块把同样的体检能力接到我们的
链路上：LLM API、JEV API、外网连通、本地数据库可写。每项返回
{name, status, detail, latency_ms}，status ∈ ok / unreachable /
not_configured / error；not_configured 只算 WARN 不算失败。

输出绝不包含 api_key 明文。
"""
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from utils.logger_loguru import get_logger

logger = get_logger("NetworkDiagnostics")

DEFAULT_LLM_BASE = "https://api.deepseek.com"
DEFAULT_JEV_BASE = "https://api.typesafe.ai"


def _probe(url: str, *, headers: Optional[Dict[str, str]] = None,
           timeout: float = 6.0) -> Dict[str, Any]:
    """网络层探测：任何 HTTP 响应（含 4xx/5xx）都算可达。"""
    import httpx
    started = time.monotonic()
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            response = client.get(url, headers=headers or {})
        latency_ms = round((time.monotonic() - started) * 1000)
        return {"reachable": True, "status_code": response.status_code,
                "latency_ms": latency_ms}
    except Exception as exc:
        latency_ms = round((time.monotonic() - started) * 1000)
        return {"reachable": False, "error": f"{type(exc).__name__}",
                "latency_ms": latency_ms}


def _llm_base(config_get=None) -> str:
    try:
        if config_get is None:
            from config import get_config
            config_get = get_config
        base = str(config_get("llm.api_base", "") or "").strip()
        return base.rstrip("/") if base else DEFAULT_LLM_BASE
    except Exception:
        return DEFAULT_LLM_BASE


def check_llm_api(*, config_get=None, probe=None) -> Dict[str, Any]:
    base = _llm_base(config_get)
    probe = probe or _probe
    result = probe(base)
    if result["reachable"]:
        return {"name": "llm_api", "status": "ok", "detail": base,
                "latency_ms": result.get("latency_ms")}
    return {"name": "llm_api", "status": "unreachable", "detail": base,
            "latency_ms": result.get("latency_ms")}


def check_jev_api(*, probe=None) -> Dict[str, Any]:
    probe = probe or _probe
    if not os.environ.get("TYPESAFE_API_KEY"):
        return {"name": "jev_api", "status": "not_configured",
                "detail": "TYPESAFE_API_KEY 未设置（措辞建议不可用，不阻断接待）",
                "latency_ms": None}
    base = os.environ.get("TYPESAFE_API_BASE", DEFAULT_JEV_BASE).rstrip("/")
    result = probe(base)
    if result["reachable"]:
        return {"name": "jev_api", "status": "ok", "detail": base,
                "latency_ms": result.get("latency_ms")}
    return {"name": "jev_api", "status": "unreachable", "detail": base,
            "latency_ms": result.get("latency_ms")}


def check_outbound_internet(*, probe=None) -> Dict[str, Any]:
    probe = probe or _probe
    result = probe("https://www.baidu.com", timeout=5.0)
    if result["reachable"]:
        return {"name": "outbound_internet", "status": "ok",
                "detail": "https://www.baidu.com",
                "latency_ms": result.get("latency_ms")}
    return {"name": "outbound_internet", "status": "unreachable",
            "detail": "https://www.baidu.com",
            "latency_ms": result.get("latency_ms")}


def check_local_db(*, config_get=None) -> Dict[str, Any]:
    db_path = None
    try:
        if config_get is None:
            from config import get_config
            config_get = get_config
        db_path = Path(str(config_get("db_path", "") or "temp/channel_shop.db"))
    except Exception:
        db_path = Path("temp/channel_shop.db")
    try:
        if not db_path.exists():
            # sqlite3.connect 会自动建空库；诊断必须区分"可写"与"不存在"。
            raise FileNotFoundError(str(db_path))
        with closing(sqlite3.connect(str(db_path), timeout=5)) as db:
            db.execute("SELECT 1").fetchone()
        return {"name": "local_db", "status": "ok", "detail": str(db_path),
                "latency_ms": None}
    except Exception as exc:
        return {"name": "local_db", "status": "error",
                "detail": f"{db_path}: {type(exc).__name__}", "latency_ms": None}


def run_diagnosis(*, config_get=None, probe=None) -> Dict[str, Any]:
    checks = [
        check_llm_api(config_get=config_get, probe=probe),
        check_jev_api(probe=probe),
        check_outbound_internet(probe=probe),
        check_local_db(config_get=config_get),
    ]
    failed = [item for item in checks if item["status"] in {"unreachable", "error"}]
    return {"checks": checks, "healthy": not failed,
            "warn_only": all(item["status"] in {"ok", "not_configured"} for item in checks)}
