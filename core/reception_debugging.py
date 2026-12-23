"""Explicit owned-WebEngine debugging configuration, called before Qt startup.

No socket, port discovery, target enumeration or Qt import occurs here. The
caller owns startup ordering and must pass only this application's environment.
Qt documents the host:port QTWEBENGINE_REMOTE_DEBUGGING form:
https://doc.qt.io/archives/qt-6.9/qtwebengine-debugging.html
"""
from __future__ import annotations

from collections.abc import MutableMapping
from dataclasses import dataclass
import re
import sys

from core.reception_cdp_ingress import validate_owned_endpoint


_REMOTE = "QTWEBENGINE_REMOTE_DEBUGGING"
_FLAGS = "QTWEBENGINE_CHROMIUM_FLAGS"
_CONFLICT = re.compile(r"--remote-(?:debugging|allow-origins)", re.IGNORECASE)
_MISSING = object()


def _port(value):
    # Qt 6.9 DevToolsServerQt requires m_port > 0 && m_port < 65535.
    return type(value) is int and 1 <= value <= 65534


@dataclass(frozen=True, repr=False)
class OwnedDebuggingConfig:
    port: int
    origin: str

    def __post_init__(self):
        if (not _port(self.port) or type(self.origin) is not str
                or self.origin != f"http://127.0.0.1:{self.port}"):
            raise ValueError("owned_debugging_configuration_invalid")

    def exact_endpoint(self, devtools_id):
        if type(devtools_id) is not str:
            raise ValueError("owned_cdp_endpoint_invalid")
        endpoint = f"ws://127.0.0.1:{self.port}/devtools/page/{devtools_id}"
        if not validate_owned_endpoint(endpoint, devtools_id):
            raise ValueError("owned_cdp_endpoint_invalid")
        return endpoint

    def exact_endpoint_at(self, devtools_id, port):
        """同一页面形状，但用给定端口（WebView2 独立 CDP 端口覆盖 config.port）。"""
        if type(devtools_id) is not str or not _port(port):
            raise ValueError("owned_cdp_endpoint_invalid")
        endpoint = f"ws://127.0.0.1:{port}/devtools/page/{devtools_id}"
        if not validate_owned_endpoint(endpoint, devtools_id):
            raise ValueError("owned_cdp_endpoint_invalid")
        return endpoint

    def __repr__(self):
        return "OwnedDebuggingConfig(configured=True)"


def configure_owned_debugging(port, environ, *, argv=None):
    """Set explicit loopback startup flags once, preserving unrelated flags.

    Existing remote-debugging configuration is never reused or overwritten,
    including empty inherited values and command-line variants. argv defaults
    to this process's arguments; tests can inject a tuple without changing them.
    The function does not modify argv and must run before Qt/WebEngine startup.
    """
    if not _port(port):
        raise ValueError("owned_debugging_port_invalid")
    if not isinstance(environ, MutableMapping):
        raise ValueError("owned_debugging_environment_invalid")
    arguments = sys.argv[1:] if argv is None else argv
    if type(arguments) not in (list, tuple) or any(type(item) is not str for item in arguments):
        raise ValueError("owned_debugging_arguments_invalid")
    if _REMOTE in environ or any(_CONFLICT.search(item) for item in arguments):
        raise ValueError("owned_debugging_environment_conflict")
    previous = environ.get(_FLAGS, _MISSING)
    flags = "" if previous is _MISSING else previous
    if type(flags) is not str or any(ord(char) < 32 or ord(char) == 127 for char in flags):
        raise ValueError("owned_debugging_flags_invalid")
    if _CONFLICT.search(flags):
        raise ValueError("owned_debugging_environment_conflict")
    config = OwnedDebuggingConfig(port, f"http://127.0.0.1:{port}")
    updated_flags = flags + (" " if flags else "") + "--remote-allow-origins=" + config.origin
    try:
        environ[_FLAGS] = updated_flags
        environ[_REMOTE] = f"127.0.0.1:{port}"
    except Exception:
        # Fixed errors only. A normal dict/os.environ supports these restores;
        # hostile mappings may also refuse rollback and are not valid hosts.
        try:
            if previous is _MISSING:
                environ.pop(_FLAGS, None)
            else:
                environ[_FLAGS] = previous
            environ.pop(_REMOTE, None)
        except Exception:
            pass
        raise RuntimeError("owned_debugging_configuration_failed") from None
    return config
