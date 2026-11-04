"""只读 WebSocket 诊断探针。

该工具用于确认已登录客服页面是否建立了 WebSocket，以及连接的握手、
收发帧类型、数量和帧结构。它不会发送页面消息、刷新页面或保存任何
敏感正文。URL 只保留协议、主机、路径和查询参数名；查询参数值、
Cookie、token、文本正文和二进制正文均不会原样进入返回值或日志。

两种页面模式：
- status: 打开 /chat-service/status（原有默认行为，仅页面 target）
- chat:   打开 /chat-merchant/index.html（真实聊天工作台），可选择
          附加 Service Worker target，捕获 Titan 业务推送连接的首帧。

帧结构（structure）只记录 JSON 字段名、类型、长度和顺序；字符串值仅
在白名单控制词（auth/ok/success/failed/error/ping/pong 等）时保留字面
量，其余一律只保留长度，token/Cookie/uid 等内容永不落盘。

用法:
  python tools/pdd_ws_probe.py <已有登录账号目录名>
  python tools/pdd_ws_probe.py <账号目录名> --page chat --workers --wait-ms 30000 --out temp/probe.json
请在该账号的登录/刷新浏览器已关闭后运行，避免持久化 profile 锁冲突。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import gzip
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


STATUS_URL = "https://mms.pinduoduo.com/chat-service/status"
CHAT_URL = "https://mms.pinduoduo.com/chat-merchant/index.html"
MAX_EVENTS = 200
KNOWN_WS_HOSTS = {"m-ws.pinduoduo.com", "titan-ws.pinduoduo.com"}
SAFE_QUERY_KEYS = {"access_token", "role", "client", "version"}
SAFE_PAGE_PATHS = {"/login", "/login/", "/chat-service/status", "/chat-merchant/index.html"}
MAX_CONTROL_BYTES = 65536
MAX_DIGEST_BYTES = 262144
MAX_DIGEST_DEPTH = 10
MAX_STRUCTURE_NODES = 300
# 协议控制词：只有这些短字面量会被保留到 structure/control 摘要中，
# 其余字符串一律只保留长度。用于识别握手帧类型，不暴露凭据。
CONTROL_WORDS = frozenset({
    "auth", "ok", "success", "failed", "error",
    "ping", "pong", "subscribe", "register", "unsubscribe",
    "chat", "close", "hello", "ready",
})


def bundled_chromium_executable(app_dir: Path) -> str | None:
    """Find a checked-in Chromium binary without relying on Playwright's cache."""
    bundled = app_dir / ".browsers"
    candidates = sorted(bundled.glob("chromium-*/chrome-win*/chrome.exe"), reverse=True)
    candidates.append(bundled / "chromium" / "chrome-win" / "chrome.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def sanitize_ws_url(raw_url: str) -> dict[str, Any]:
    """Return a URL descriptor that cannot expose query values or credentials."""
    try:
        parsed = urlsplit(str(raw_url))
    except Exception:
        return {"scheme": None, "host": None, "path": None, "query_keys": [], "other_query_key_count": 0}
    keys = sorted({key for key, _ in parse_qsl(parsed.query, keep_blank_values=True)})
    host = parsed.hostname.lower() if parsed.hostname else None
    return {
        "scheme": parsed.scheme.lower() if parsed.scheme.lower() in {"ws", "wss"} else None,
        "host": host if host in KNOWN_WS_HOSTS else "REDACTED",
        "path": "/" if (parsed.path or "/") == "/" else "REDACTED",
        "query_keys": [key for key in keys if key in SAFE_QUERY_KEYS],
        "other_query_key_count": len([key for key in keys if key not in SAFE_QUERY_KEYS]),
    }


def _payload_size(payload: Any, opcode: int | None = None) -> tuple[str, int | None, bool | None]:
    if type(opcode) is not int or opcode not in {1, 2, 8, 9, 10}:
        return "unknown", None, None
    if opcode != 1 and isinstance(payload, str):
        # Chrome DevTools Protocol exposes binary payloadData as base64 text.
        # Decode only in memory so the probe can report an accurate size and
        # gzip marker without retaining the binary body.
        try:
            raw = base64.b64decode(payload, validate=True)
        except (ValueError, TypeError):
            return "binary" if opcode == 2 else "control", None, None
        return "binary" if opcode == 2 else "control", len(raw), b"\x1f\x8b\x08" in raw
    if isinstance(payload, str):
        return "text", len(payload.encode("utf-8", errors="replace")), False
    if isinstance(payload, (bytes, bytearray, memoryview)):
        raw = bytes(payload)
        return "binary", len(raw), b"\x1f\x8b\x08" in raw
    # CDP normally supplies text for text frames and a string containing a
    # base64 payload for binary frames. Never retain that value.
    return "unknown", None, None


def _raw_payload(payload: Any, opcode: int | None) -> bytes | str | None:
    """Decode a CDP payload into bytes (binary) or str (text) without retention."""
    if opcode == 1 and isinstance(payload, str):
        return payload
    if opcode == 2 and isinstance(payload, str):
        try:
            return base64.b64decode(payload, validate=True)
        except (ValueError, TypeError):
            return None
    if isinstance(payload, (bytes, bytearray, memoryview)):
        return bytes(payload)
    return None


def _decompress_gzip(raw: bytes) -> bytes | None:
    """Decompress the gzip member located at the first gzip marker."""
    idx = raw.find(b"\x1f\x8b\x08")
    if idx < 0:
        return None
    try:
        return gzip.decompress(raw[idx:])
    except Exception:
        return None


def auth_summary_from_obj(value: dict[str, Any]) -> dict[str, str] | None:
    """Extract only the two auth labels needed for diagnosis; never retain body."""
    response = value.get("response")
    auth = value.get("auth")
    result = auth.get("result") if isinstance(auth, dict) else None
    summary: dict[str, str] = {}
    if isinstance(response, str) and response in {"auth", "error", "ping", "pong"}:
        summary["response"] = response
    if response == "auth" and isinstance(result, str) and result in {"ok", "success", "failed", "error"}:
        summary["auth_result"] = result
    return summary or None


def auth_summary(text_payload: str) -> dict[str, str] | None:
    if not isinstance(text_payload, str) or len(text_payload.encode("utf-8", errors="replace")) > MAX_CONTROL_BYTES:
        return None
    try:
        value = json.loads(text_payload)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(value, dict):
        return None
    return auth_summary_from_obj(value)


def _str_digest(value: str, node_budget: list[int]) -> dict[str, Any]:
    if value in CONTROL_WORDS and len(value) <= 64:
        node_budget[0] -= 1
        return {"type": "str", "value": value}
    return {"type": "str", "len": len(value)}


def _value_digest(value: Any, depth: int, node_budget: list[int]) -> dict[str, Any] | None:
    """Return an ordered, value-safe schema digest for a JSON value."""
    if depth > MAX_DIGEST_DEPTH:
        return {"type": "truncated"}
    if node_budget[0] <= 0:
        return {"type": "truncated"}
    node_budget[0] -= 1

    if isinstance(value, bool):
        return {"type": "bool", "value": value}
    if isinstance(value, int):
        return {"type": "int"}
    if isinstance(value, float):
        return {"type": "float"}
    if value is None:
        return {"type": "null"}
    if isinstance(value, str):
        return _str_digest(value, node_budget)

    if isinstance(value, list):
        length = len(value)
        if length == 0:
            return {"type": "array", "len": 0}
        first = _value_digest(value[0], depth + 1, node_budget)
        mixed = False
        if first is not None:
            for item in value[1:]:
                other = _value_digest(item, depth + 1, node_budget)
                if other is not None and other != first:
                    mixed = True
                    break
        digest: dict[str, Any] = {"type": "array", "len": length}
        if first is not None:
            digest["items"] = first
        if mixed:
            digest["mixed"] = True
        return digest

    if isinstance(value, dict):
        keys: list[dict[str, Any]] = []
        for key, item in value.items():
            child = _value_digest(item, depth + 1, node_budget)
            keys.append({"key": str(key), "value": child} if child is not None else {"key": str(key)})
        return {"type": "object", "keys": keys}

    return {"type": "unknown"}


def structure_digest(payload: str | bytes | None, is_binary: bool) -> dict[str, Any] | None:
    """Build an ordered, token-safe structural digest of a JSON frame.

    Binary frames are decompressed from the first gzip marker before parsing.
    Returns None when the payload is not JSON (or exceeds the digest size cap).
    """
    if payload is None:
        return None
    try:
        if is_binary:
            raw = payload if isinstance(payload, bytes) else base64.b64decode(payload, validate=True)
            if len(raw) > MAX_DIGEST_BYTES:
                return None
            text = _decompress_gzip(raw)
            if text is None:
                return None
            try:
                text = text.decode("utf-8")
            except UnicodeDecodeError:
                return None
        else:
            if isinstance(payload, bytes):
                text = payload.decode("utf-8", errors="replace")
            else:
                text = payload
            if len(text.encode("utf-8", errors="replace")) > MAX_DIGEST_BYTES:
                return None
        value = json.loads(text)
    except (ValueError, TypeError, RecursionError, UnicodeDecodeError):
        return None
    return _value_digest(value, 0, [MAX_STRUCTURE_NODES])


def frame_descriptor(payload: Any, direction: str, opcode: int | None = None,
                     with_structure: bool = False) -> dict[str, Any]:
    """Describe a frame without exposing its content.

    With ``with_structure=True``, text and decompressible binary JSON frames
    additionally carry a token-safe ``structure`` digest (field names, types,
    lengths, order) and an auth ``control`` summary when applicable.
    """
    kind, size, gzip_magic = _payload_size(payload, opcode)
    item: dict[str, Any] = {"direction": direction, "kind": kind, "size": size}
    if size is None:
        item["decode_status"] = "UNKNOWN"
    if kind == "binary":
        item["gzip_marker_present"] = gzip_magic
    elif kind == "text":
        summary = auth_summary(payload)
        if summary:
            item["control"] = summary
    if kind == "unknown":
        item["decode_status"] = "UNKNOWN"
        return item

    if with_structure and kind in {"text", "binary"}:
        raw = _raw_payload(payload, opcode)
        digest = structure_digest(raw, is_binary=(kind == "binary"))
        if digest is not None:
            item["structure"] = digest
            # Also surface the auth control summary from a decompressed
            # binary JSON frame without retaining any body.
            if kind == "binary" and isinstance(raw, bytes):
                text = _decompress_gzip(raw)
                if text is not None:
                    try:
                        obj = json.loads(text.decode("utf-8"))
                        if isinstance(obj, dict):
                            summary = auth_summary_from_obj(obj)
                            if summary:
                                item["control"] = summary
                    except (ValueError, TypeError, UnicodeDecodeError):
                        pass
    return item


def observation_status(final_path: str, sockets: list[dict[str, Any]]) -> str:
    """A zero capture is not evidence of an empty platform inbox."""
    if final_path in {"/login", "/login/"}:
        return "LOGIN_REQUIRED"
    if not sockets:
        return "NO_SOCKET_OBSERVED"
    if any(item.get("frame_error") for item in sockets):
        return "SOCKET_CAPTURE_DEGRADED"
    if any(item.get("handshake_status") not in {101} for item in sockets):
        return "SOCKET_CAPTURE_UNKNOWN"
    return "SOCKETS_OBSERVED"


def _close_descriptor(params: dict[str, Any]) -> dict[str, Any]:
    code = params.get("code")
    item: dict[str, Any] = {"closed": True}
    if isinstance(code, int):
        item["close_code"] = code
    # A raw close reason can contain server details or credentials. Keep only
    # whether a reason existed.
    reason = params.get("reason")
    if reason:
        item["close_reason_present"] = True
    return item


SANITIZATION_SCOPE = {
    "query_values": "dropped (query keys only)",
    "cookies": "never read or recorded",
    "text_bodies": "never recorded; JSON schema only (keys/types/lengths/order)",
    "string_values": "length-only except allowlisted control words: auth/ok/success/failed/error/ping/pong/subscribe/register/unsubscribe/chat/close/hello/ready",
    "binary_bodies": "gzip decompressed in memory; JSON schema only; raw bytes never written",
    "close_reason": "presence flag only",
}


def _make_cdp_registry(sockets: dict[str, dict[str, Any]], event_count: dict[str, int],
                       tag: str, max_events: int = MAX_EVENTS) -> Any:
    """Return per-CDP-session WebSocket event handler registration functions.

    Socket ids are namespaced by ``tag`` so page and worker targets cannot
    collide on CDP requestIds. The returned ``register(cdp)`` callable binds
    handlers that mutate the shared ``sockets`` / ``event_count`` dicts.

    """

    def socket_item(socket_id: str) -> dict[str, Any]:
        key = f"{tag}:{socket_id}"
        item = sockets.get(key)
        if item is None:
            item = {
                "id": f"ws-{len(sockets) + 1}",
                "target": tag,
                "url": None,
                "handshake_status": None,
                "frames": [],
                "close": None,
                "frames_received": 0,
                "frames_sent": 0,
                "frame_error": False,
            }
            sockets[key] = item
        return item

    def on_created(params: dict[str, Any]) -> None:
        socket_id = str(params.get("requestId", ""))
        if not socket_id:
            return
        item = socket_item(socket_id)
        item["url"] = sanitize_ws_url(params.get("url", ""))
        event_count["created"] += 1

    def on_handshake_response(params: dict[str, Any]) -> None:
        socket_id = str(params.get("requestId", ""))
        item = socket_item(socket_id)
        response = params.get("response") or {}
        status = response.get("status")
        if isinstance(status, int):
            item["handshake_status"] = status
        if item.get("url") is None:
            item["url"] = sanitize_ws_url(response.get("url", ""))
        event_count["handshake"] += 1

    def on_frame(params: dict[str, Any], direction: str) -> None:
        socket_id = str(params.get("requestId", ""))
        item = socket_item(socket_id)
        frame = params.get("response") or {}
        payload = frame.get("payloadData", "")
        opcode = frame.get("opcode")
        descriptor = frame_descriptor(payload, direction, opcode, with_structure=True)
        count_key = "frames_received" if direction == "received" else "frames_sent"
        item[count_key] += 1
        if len(item["frames"]) < max_events:
            item["frames"].append(descriptor)
        event_count[count_key] += 1

    def on_closed(params: dict[str, Any]) -> None:
        socket_id = str(params.get("requestId", ""))
        socket_item(socket_id)["close"] = _close_descriptor(params)
        event_count["closed"] += 1

    def on_frame_error(params: dict[str, Any]) -> None:
        socket_id = str(params.get("requestId", ""))
        socket_item(socket_id)["frame_error"] = True
        event_count["frame_errors"] += 1

    def register(cdp: Any) -> None:
        cdp.on("Network.webSocketCreated", on_created)
        cdp.on("Network.webSocketHandshakeResponseReceived", on_handshake_response)
        cdp.on("Network.webSocketFrameReceived", lambda p: on_frame(p, "received"))
        cdp.on("Network.webSocketFrameSent", lambda p: on_frame(p, "sent"))
        cdp.on("Network.webSocketFrameError", on_frame_error)
        cdp.on("Network.webSocketClosed", on_closed)

    return register


async def probe(account_name: str, wait_ms: int = 5000, page_url: str = STATUS_URL,
                include_workers: bool = False, worker_wait_ms: int = 15000,
                extra_cookies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Open one saved profile once and capture sanitized CDP WebSocket facts."""
    from tools.pdd_browser_probe import configure_playwright_browser_path

    # This is a standalone diagnostic script, so avoid importing the full
    # application package (and its optional runtime dependencies) just to
    # resolve the repository directory.
    app_dir = PROJECT_ROOT
    configure_playwright_browser_path(app_dir)
    from playwright.async_api import async_playwright

    profile = (app_dir / "user_data" / account_name).resolve()
    if profile.parent != (app_dir / "user_data").resolve() or not profile.is_dir():
        raise ValueError("账号浏览器资料目录不存在或不在本项目 user_data 内")
    if not isinstance(wait_ms, int) or wait_ms < 0 or wait_ms > 30000:
        raise ValueError("wait_ms 必须在 0 到 30000 之间")
    if not isinstance(worker_wait_ms, int) or worker_wait_ms < 0 or worker_wait_ms > 30000:
        raise ValueError("worker_wait_ms 必须在 0 到 30000 之间")

    sockets: dict[str, dict[str, Any]] = {}
    event_count = {"created": 0, "handshake": 0, "frames_received": 0,
                   "frames_sent": 0, "frame_errors": 0, "closed": 0}
    worker_stats = {"observed": 0, "attached": 0, "attach_failed": 0, "seen_urls": [], "errors": []}
    async with async_playwright() as playwright:
        context = None
        try:
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": ["--disable-notifications"],
            }
            executable = bundled_chromium_executable(app_dir)
            if executable:
                launch_kwargs["executable_path"] = executable
            context = await playwright.chromium.launch_persistent_context(str(profile), **launch_kwargs)
            if extra_cookies:
                # 注入数据库中的强认证 Cookie（PASS_ID/JSESSIONID 等）。
                # 仅用于本地只读诊断；值不写入任何返回/日志。
                await context.add_cookies(extra_cookies)
            page = await context.new_page()
            cdp = await context.new_cdp_session(page)
            await cdp.send("Network.enable")
            register_page = _make_cdp_registry(sockets, event_count, tag="page")
            register_page(cdp)

            attached_worker_sessions: dict[int, Any] = {}
            seen_worker_urls: set[str] = set()

            async def attach_worker(worker: Any) -> None:
                wid = id(worker)
                if wid in attached_worker_sessions:
                    return
                worker_stats["observed"] += 1
                url = getattr(worker, "url", None)
                url_key = str(url) if url else f"<worker:{wid}>"
                if url_key not in seen_worker_urls:
                    seen_worker_urls.add(url_key)
                    try:
                        parsed = urlsplit(str(url or ""))
                        if parsed.hostname:
                            safe_url = f"{parsed.hostname}{parsed.path}"
                            if safe_url not in worker_stats["seen_urls"]:
                                worker_stats["seen_urls"].append(safe_url)
                    except Exception:  # noqa: BLE001 - diagnostic only
                        pass
                try:
                    session = await context.new_cdp_session(worker)
                    await session.send("Network.enable")
                    register_worker = _make_cdp_registry(sockets, event_count, tag="worker")
                    register_worker(session)
                    attached_worker_sessions[wid] = session
                    worker_stats["attached"] += 1
                except Exception as exc:  # noqa: BLE001 - diagnostic only
                    worker_stats["attach_failed"] += 1
                    if len(worker_stats["errors"]) < 5:
                        worker_stats["errors"].append({"type": type(exc).__name__})

            if include_workers:
                context.on("serviceworker", lambda w: asyncio.create_task(attach_worker(w)))

            await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
            # Keep observing during the whole wait window; attach any lazily
            # registered service workers as they appear.
            deadline = worker_wait_ms if include_workers else 0
            waited_worker = 0
            step = 500
            while waited_worker < deadline:
                if include_workers:
                    for worker in context.service_workers:
                        await attach_worker(worker)
                await page.wait_for_timeout(step)
                waited_worker += step
            if wait_ms > 0:
                await page.wait_for_timeout(wait_ms)
            final = urlsplit(page.url)
            capture_scope = "PAGE_AND_WORKER_TARGETS" if include_workers else "PAGE_TARGET_ONLY"
            worker_coverage = ("COVERED" if worker_stats["attached"] else
                               ("OBSERVED_ATTACH_FAILED" if worker_stats["attach_failed"] else
                                ("NONE_OBSERVED" if include_workers else "UNKNOWN")))
            result: dict[str, Any] = {
                "final_path": final.path if final.path in SAFE_PAGE_PATHS else "REDACTED",
                "login_required": final.path in {"/login", "/login/"},
                "observation_status": observation_status(final.path, list(sockets.values())),
                "capture_scope": capture_scope,
                "worker_coverage": worker_coverage,
                "worker_stats": worker_stats,
                "oopif_coverage": "UNKNOWN",
                "platform_sync_status": "UNKNOWN",
                "sanitization": SANITIZATION_SCOPE,
                "event_count": event_count,
                "websockets": list(sockets.values()),
            }
            return result
        except Exception as exc:
            import traceback as _tb
            result_error: dict[str, Any] = {
                "capture_error": type(exc).__name__,
                "observation_status": "CAPTURE_FAILED",
                "capture_scope": "PAGE_AND_WORKER_TARGETS" if include_workers else "PAGE_TARGET_ONLY",
                "worker_coverage": "UNKNOWN", "worker_stats": worker_stats,
                "oopif_coverage": "UNKNOWN",
                "platform_sync_status": "UNKNOWN",
                "sanitization": SANITIZATION_SCOPE,
                "event_count": event_count,
                "websockets": list(sockets.values()),
            }
            return result_error
        finally:
            if context is not None:
                await context.close()


def db_cookies_for_shop(shop_id: str) -> list[dict[str, Any]]:
    """Read one shop's stored cookies from the app database as Playwright cookies.

    Values are used only in memory to open the chat page for a read-only
    diagnostic; they are never returned or logged. The flat cookie dict is
    mapped to the pinduoduo domain so subdomains (mms / chat-service) match.
    """
    from database.db_manager import db_manager

    rows = db_manager.get_all_accounts_with_details()
    row = next((r for r in rows if str(r.get("shop_id")) == str(shop_id)), None)
    if row is None:
        raise ValueError(f"数据库中没有 shop_id={shop_id} 的账号")
    raw = row.get("cookies")
    if not raw:
        raise ValueError(f"shop_id={shop_id} 没有存储 cookies")
    data = json.loads(raw)
    cookies: list[dict[str, Any]] = []
    for name, value in data.items():
        if isinstance(name, str) and isinstance(value, str):
            cookies.append({"name": name, "value": value, "domain": ".pinduoduo.com", "path": "/"})
    if not cookies:
        raise ValueError(f"shop_id={shop_id} 的 cookies 为空")
    return cookies


def main() -> None:
    parser = argparse.ArgumentParser(description="拼多多客服 WebSocket 只读诊断")
    parser.add_argument("account_name", help="本项目 user_data 下已有登录账号目录名")
    parser.add_argument("--page", choices=["status", "chat"], default="status",
                        help="status=状态页(默认)；chat=真实聊天工作台页面")
    parser.add_argument("--workers", action="store_true",
                        help="附加 Service Worker target（Titan 业务推送连接可能位于 Worker）")
    parser.add_argument("--wait-ms", type=int, default=5000,
                        help="页面自然加载后的观察时长，默认 5000 毫秒，最大 30000")
    parser.add_argument("--worker-wait-ms", type=int, default=15000,
                        help="Service Worker 轮询附加时长，默认 15000 毫秒，最大 30000")
    parser.add_argument("--out", default=None,
                        help="把脱敏观测结果写入本地 JSON 文件（默认只打印到 stdout）")
    parser.add_argument("--inject-db-cookies", default=None, metavar="SHOP_ID",
                        help="从应用数据库读取该店铺的强认证 Cookie 并注入上下文（仅本地只读诊断）")
    args = parser.parse_args()
    page_url = CHAT_URL if args.page == "chat" else STATUS_URL
    extra_cookies = db_cookies_for_shop(args.inject_db_cookies) if args.inject_db_cookies else None
    result = asyncio.run(probe(
        args.account_name,
        wait_ms=args.wait_ms,
        page_url=page_url,
        include_workers=args.workers,
        worker_wait_ms=args.worker_wait_ms,
        extra_cookies=extra_cookies,
    ))
    if args.out:
        out_path = Path(args.out).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[out] 脱敏结果已写入: {out_path}")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
