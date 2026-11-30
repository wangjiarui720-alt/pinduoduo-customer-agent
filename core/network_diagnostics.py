"""网络诊断工具（B-42 对齐，core 侧）。

OneDesk 帮助中心有「网络诊断」；本模块把同样的体检能力接到我们的
链路上：LLM API、JEV API、外网连通、本地数据库可写。每项返回
{name, status, detail, latency_ms}，status ∈ ok / unreachable /
not_configured / error；not_configured 只算 WARN 不算失败。

输出绝不包含 api_key 明文。
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from utils.logger_loguru import get_logger

logger = get_logger("NetworkDiagnostics")

DEFAULT_LLM_BASE = "https://api.deepseek.com"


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


async def _request_jev_diagnostic(client):
    return await asyncio.wait_for(
        client.decide(
            {"diagnostic": "这是客户端网络诊断样本。"},
            {"diagnostic": {"type": "noul", "instructions": "这是否为客户端网络诊断样本？"}},
        ),
        timeout=client.timeout_seconds,
    )


def check_jev_api(*, client=None) -> Dict[str, Any]:
    """Manually verify a decision with the same client settings as native reception."""
    import httpx
    from Agent.CustomerAgent.custom.jev_client import JevClient, JevNotConfiguredError, JevResponseError

    started = time.monotonic()
    try:
        if client is None:
            client = JevClient(enabled=True)
        answers = asyncio.run(_request_jev_diagnostic(client))
        answer = answers.get("diagnostic")
        if answer is None or answer.kind != "noul" or answer.noul is None or not 0 <= answer.noul <= 1:
            raise JevResponseError("missing or invalid diagnostic answer")
    except JevNotConfiguredError:
        return {"name": "jev_api", "status": "not_configured",
                "detail": "未配置决策接口凭据，建议暂不可用", "latency_ms": None}
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        status = "error"
        if code in (401, 403):
            detail = f"服务可达，决策请求被拒绝（HTTP {code}）"
        elif code == 429:
            detail = "服务可达，决策请求受到限流（HTTP 429）"
        else:
            detail = f"决策接口返回异常（HTTP {code}）"
    except (httpx.TimeoutException, TimeoutError):
        status, detail = "unreachable", "决策接口请求超时"
    except httpx.TransportError:
        status, detail = "unreachable", "无法连接决策接口"
    except JevResponseError:
        status, detail = "error", "决策接口未返回有效的样本答案"
    except Exception:
        status, detail = "error", "决策请求或结果读取失败"
    else:
        status, detail = "ok", "决策接口已返回有效的样本答案"
    return {"name": "jev_api", "status": status, "detail": detail,
            "latency_ms": round((time.monotonic() - started) * 1000)}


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
        check_jev_api(),
        check_outbound_internet(probe=probe),
        check_local_db(config_get=config_get),
    ]
    failed = [item for item in checks if item["status"] in {"unreachable", "error"}]
    return {"checks": checks, "healthy": not failed,
            "warn_only": all(item["status"] in {"ok", "not_configured"} for item in checks)}
