"""Reusable stdio client for the native WebView2 host process.

The host is a small .NET WinForms executable that embeds WebView2 and is driven
over a JSON-lines stdio channel, while also exposing a Chrome DevTools Protocol
(CDP) port (--remote-debugging-port). This module is the Python side of that
protocol. It is pure-Python (threading + queue), independent of Qt, so callers
must not invoke it from the Qt GUI thread with blocking calls (use a worker
thread or short timeouts).

Host protocol (one UTF-8 JSON object per line):
  host -> python (events):  {"type":"ready",...} {"type":"event","evt":"navigation",...}
  python -> host (commands): {"id":N,"cmd":"...", ...}
  host -> python (replies): {"id":N,"ok":bool,"result":...|"error":...}
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading

HOST_EXE_DEFAULT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "temp", "webview2_host",
    "bin", "Release", "net8.0-windows", "WebView2Host.exe",
)


class HostError(RuntimeError):
    """A host command failed or the host reported a fatal error."""


class WebView2HostClient:
    """Drives one native WebView2 host process over JSON-lines stdio."""

    def __init__(self, url, profile_dir, cdp_port, title=None, *, exe=None, timeout=60.0):
        exe = exe or os.environ.get("VUTIDE_WEBVIEW2_HOST_EXE", HOST_EXE_DEFAULT)
        exe = os.path.abspath(exe)
        if not os.path.isfile(exe):
            raise HostError(f"webview2_host_missing: {exe}")
        self.proc = subprocess.Popen(
            [exe, url, profile_dir, str(cdp_port), title or ""],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            # host 是 OutputType=Exe（console 子系统），Popen 会额外弹一个空
            # 控制台窗口（标题=exe 路径）堆叠干扰；CREATE_NO_WINDOW 抑制它，
            # WinForms 表单窗口不受影响（stdio 走管道，与控制台窗口无关）。
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.url = url
        self.profile_dir = profile_dir
        self.cdp_port = cdp_port
        self.timeout = timeout
        self._next_id = 0
        self.events = []
        self._q = queue.Queue()
        self._reader = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader.start()
        self._closed = False

    # -- internal -----------------------------------------------------------
    def _reader_loop(self):
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._q.put(json.loads(line))
            except Exception:
                self._q.put({"raw": line})
        self._q.put(None)  # EOF sentinel

    def read_line(self, timeout=None):
        try:
            msg = self._q.get(timeout=self.timeout if timeout is None else timeout)
        except queue.Empty:
            raise HostError("webview2_host_timeout") from None
        if msg is None:
            raise HostError("webview2_host_closed")
        return msg

    # -- protocol -----------------------------------------------------------
    def wait_ready(self, timeout=None):
        deadline = _deadline(self.timeout if timeout is None else timeout)
        while True:
            msg = self.read_line(timeout=deadline())
            if msg.get("type") == "ready":
                return msg
            if msg.get("type") == "fatal":
                raise HostError(f"webview2_host_fatal: {msg.get('error')}")
            self.events.append(msg)

    def call(self, cmd, timeout=None, **kwargs):
        self._next_id += 1
        req = {"id": self._next_id, "cmd": cmd, **kwargs}
        try:
            self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            raise HostError("webview2_host_closed") from None
        deadline = _deadline(self.timeout if timeout is None else timeout)
        while True:
            msg = self.read_line(timeout=deadline())
            if msg.get("id") == self._next_id:
                if not msg.get("ok"):
                    raise HostError(f"webview2_cmd_failed: {cmd}: {msg.get('error')}")
                return msg
            self.events.append(msg)

    def _drain(self):
        """Move any already-arrived lines from the queue into self.events."""
        while True:
            try:
                msg = self._q.get_nowait()
            except queue.Empty:
                return
            if msg is None:
                self._q.put(None)  # keep EOF sentinel for read_line
                return
            self.events.append(msg)

    def drain_events(self):
        """Return events received so far (navigation etc.) and clear them."""
        self._drain()
        events, self.events = self.events, []
        return events

    def navigation_events(self):
        self._drain()
        return [e for e in self.events if e.get("evt") == "navigation"]

    def shutdown(self, timeout=20.0):
        if self._closed:
            return self.proc.returncode
        self._closed = True
        try:
            self.call("shutdown", timeout=5)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        return self.proc.returncode

    # -- convenience helpers ------------------------------------------------
    def get_cookies(self, uri, timeout=None):
        return self.call("get_cookies", uri=uri, timeout=timeout).get("result", [])

    def get_cookies_multi(self, uris, timeout=None):
        merged, seen = [], set()
        for uri in uris:
            for cookie in self.get_cookies(uri, timeout=timeout):
                key = (cookie.get("name"), cookie.get("domain"), cookie.get("path"))
                if key not in seen:
                    seen.add(key)
                    merged.append(cookie)
        return merged

    def get_hwnd(self, timeout=None):
        return self.call("get_hwnd", timeout=timeout).get("hwnd")

    def eval_js(self, js, timeout=None):
        """Run JS; returns the decoded value (one json.loads applied)."""
        result = self.call("eval", js=js, timeout=timeout).get("result")
        return json.loads(result) if isinstance(result, str) else result


def _deadline(seconds):
    import time
    end = time.monotonic() + seconds
    return lambda: max(0.0, end - time.monotonic())
