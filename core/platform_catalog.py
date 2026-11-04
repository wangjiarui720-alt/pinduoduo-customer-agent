"""User-supplied official workbench addresses, separate from browser sessions.

Only a display name and a public HTTPS address are stored. The catalog neither
authenticates the address as official nor opens it; the operator supplies their
platform's official reception URL. Built-in platform definitions stay intact.
"""
from __future__ import annotations

import copy
import ipaddress
import json
import os
import re
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from core.embedded_sessions import DEFAULT_PATH, EmbeddedSessionRegistry


CATALOG_PATH = DEFAULT_PATH.parent / "reception_platforms.json"
_LOCK = threading.RLock()


def _name(value):
    if not isinstance(value, str):
        raise ValueError("平台名称必须是文本")
    value = value.strip()
    if not value or len(value) > 80 or any(ord(char) < 32 for char in value):
        raise ValueError("请输入 1 至 80 字的平台名称")
    return value


def _entry_url(value):
    if not isinstance(value, str):
        raise ValueError("平台接待地址必须是文本")
    value = value.strip()
    if not value or len(value) > 2048 or any(char.isspace() or ord(char) < 32 for char in value):
        raise ValueError("平台接待地址为空、过长或包含空白字符")
    if "\\" in value or "?" in value or "#" in value:
        raise ValueError("请使用不含查询参数、片段或登录凭据的官方接待地址")
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
        if parsed.scheme != "https" or not hostname or parsed.username is not None or parsed.password is not None or port == 0:
            raise ValueError("平台接待地址必须是无账号凭据的 HTTPS 地址")
        hostname = hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError) as exc:
        raise ValueError("平台接待地址必须是有效的 HTTPS 地址") from exc
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        raise ValueError("请使用平台官方域名，不接受 IP 地址")
    labels = hostname.split(".")
    if (len(hostname) > 253 or len(labels) < 2
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
            or not re.search(r"[a-z]", labels[-1])
            or labels[-1] in {"localhost", "local", "internal", "invalid", "test"}):
        raise ValueError("平台接待地址必须包含有效的公开域名")
    netloc = hostname + (f":{port}" if port is not None and port != 443 else "")
    return urlunsplit(("https", netloc, parsed.path or "/", "", ""))


class PlatformCatalog:
    """Atomic, injectable catalog of additional embedded reception platforms."""

    def __init__(self, path=CATALOG_PATH):
        self.path = Path(path).expanduser().resolve()

    def _read(self):
        if not self.path.exists():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("其他平台配置文件损坏，请保留原文件后检查") from exc
        if (not isinstance(payload, dict) or set(payload) != {"schema_version", "platforms"}
                or type(payload["schema_version"]) is not int or payload["schema_version"] != 1
                or not isinstance(payload["platforms"], dict)):
            raise ValueError("其他平台配置文件版本或格式不受支持")
        result = {}
        for key, definition in payload["platforms"].items():
            if not isinstance(key, str) or not re.fullmatch(r"web_[0-9a-f]{32}", key):
                raise ValueError("自定义平台标识无效，不能修改内置平台")
            if not isinstance(definition, dict) or set(definition) != {"name", "entry_url"}:
                raise ValueError("平台配置只允许名称和官方接待地址，不得包含凭据")
            result[key] = {"name": _name(definition["name"]), "entry_url": _entry_url(definition["entry_url"])}
        return result

    @staticmethod
    def _definitions(custom):
        # Use the same constructor validation as the embedded session registry.
        # Constructing it performs no disk read, browser launch or login action.
        return EmbeddedSessionRegistry(platforms=custom).platforms()

    def load(self):
        """Return built-in and custom definitions; absence creates no file."""
        with _LOCK:
            return self._definitions(self._read())

    def _write(self, custom):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump({"schema_version": 1, "platforms": custom}, handle, ensure_ascii=False, indent=2, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def add(self, name, entry_url):
        """Persist an operator-provided official address and return key/definitions.

        Exact display-name/address duplicates reuse the existing platform key,
        including built-in entries. No account, profile or message engine starts.
        """
        definition = {"name": _name(name), "entry_url": _entry_url(entry_url)}
        with _LOCK:
            custom = self._read()
            definitions = self._definitions(custom)
            for key, existing in definitions.items():
                if existing["name"] == definition["name"] and _entry_url(existing["entry_url"]) == definition["entry_url"]:
                    return key, copy.deepcopy(definitions)
            key = "web_" + uuid.uuid4().hex
            while key in definitions:
                key = "web_" + uuid.uuid4().hex
            custom[key] = definition
            definitions = self._definitions(custom)
            self._write(custom)
            return key, definitions
