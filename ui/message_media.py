# -*- coding: utf-8 -*-
"""Non-blocking media loading for the customer workspace.

The workspace is refreshed periodically and product cards may contain several
remote images.  Downloads must stay outside the Qt GUI thread; this small
QObject wrapper uses Qt's asynchronous network manager, bounded concurrency,
and a byte/item limited in-memory cache.
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque

from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest


class MessageMediaLoader(QObject):
    loaded = pyqtSignal(str, bytes)
    failed = pyqtSignal(str, str)

    def __init__(
        self,
        parent=None,
        *,
        manager=None,
        max_concurrent=3,
        max_bytes=2 * 1024 * 1024,
        cache_bytes=32 * 1024 * 1024,
        cache_items=128,
        failure_cooldown=30.0,
    ):
        super().__init__(parent)
        self._manager = manager or QNetworkAccessManager(self)
        self._max_concurrent = max(1, int(max_concurrent))
        self._max_bytes = max(1, int(max_bytes))
        self._cache_bytes_limit = max(0, int(cache_bytes))
        self._cache_items_limit = max(0, int(cache_items))
        self._failure_cooldown = max(0.0, float(failure_cooldown))
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._queue = deque()
        self._pending = {}
        self._oversized = set()
        self._failed_until = {}
        self._disposed = False

    def request(self, url):
        """Queue one URL; duplicate in-flight requests share a single GET."""
        if self._disposed:
            return None
        url = str(url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            return None
        cached = self._cache.get(url)
        if cached is not None:
            self._cache.move_to_end(url)
            self.loaded.emit(url, cached)
            return None
        if url in self._pending or url in self._queue:
            return None
        now = time.monotonic()
        failed_until = self._failed_until.get(url, 0.0)
        if now < failed_until:
            return None
        if failed_until:
            self._failed_until.pop(url, None)
        self._queue.append(url)
        self._start_next()
        return None

    def _start_next(self):
        if self._disposed:
            return
        while self._queue and len(self._pending) < self._max_concurrent:
            url = self._queue.popleft()
            if url in self._pending:
                continue
            cached = self._cache.get(url)
            if cached is not None:
                self._cache.move_to_end(url)
                self.loaded.emit(url, cached)
                continue
            try:
                reply = self._manager.get(QNetworkRequest(QUrl(url)))
            except Exception as exc:
                self._mark_failed(url, str(exc))
                continue
            self._pending[url] = reply
            self._connect_reply(url, reply)

    def _connect_reply(self, url, reply):
        finished = getattr(reply, "finished", None)
        if finished is not None and hasattr(finished, "connect"):
            finished.connect(lambda u=url, r=reply: self._on_finished(u, r))
        ready_read = getattr(reply, "readyRead", None)
        if ready_read is not None and hasattr(ready_read, "connect"):
            ready_read.connect(lambda u=url, r=reply: self._on_ready_read(u, r))

    def _on_ready_read(self, url, reply):
        if self._disposed or self._pending.get(url) is not reply:
            return
        try:
            available = int(reply.bytesAvailable())
        except Exception:
            available = 0
        if available > self._max_bytes:
            self._oversized.add(url)
            try:
                reply.abort()
            except Exception:
                pass

    def _on_finished(self, url, reply):
        if self._pending.get(url) is not reply:
            return
        self._pending.pop(url, None)
        try:
            if self._disposed:
                return
            if url in self._oversized:
                self._oversized.discard(url)
                self._mark_failed(url, "image size exceeds limit", cooldown=False)
                return
            error_text = ""
            try:
                error_text = str(reply.errorString() or "")
            except Exception:
                pass
            if error_text:
                self._mark_failed(url, error_text)
                return
            data = bytes(reply.readAll())
            if len(data) > self._max_bytes:
                self._mark_failed(url, "image size exceeds limit", cooldown=False)
                return
            self._put_cache(url, data)
            self.loaded.emit(url, data)
        except Exception as exc:
            self._mark_failed(url, str(exc))
        finally:
            try:
                reply.deleteLater()
            except Exception:
                pass
            self._start_next()

    def _mark_failed(self, url, reason, *, cooldown=True):
        if cooldown and self._failure_cooldown:
            self._failed_until[url] = time.monotonic() + self._failure_cooldown
        else:
            self._failed_until.pop(url, None)
        self.failed.emit(url, str(reason or "media request failed"))

    def _put_cache(self, url, data):
        if not self._cache_bytes_limit or not self._cache_items_limit:
            return
        old = self._cache.pop(url, None)
        if old is not None:
            self._cache_bytes -= len(old)
        if len(data) > self._cache_bytes_limit:
            return
        self._cache[url] = data
        self._cache_bytes += len(data)
        while self._cache and (
            self._cache_bytes > self._cache_bytes_limit
            or len(self._cache) > self._cache_items_limit
        ):
            _, removed = self._cache.popitem(last=False)
            self._cache_bytes -= len(removed)

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self._queue.clear()
        self._failed_until.clear()
        self._oversized.clear()
        pending = list(self._pending.values())
        self._pending.clear()
        for reply in pending:
            try:
                reply.abort()
            except Exception:
                pass


__all__ = ["MessageMediaLoader"]
