"""Bounded, read-only thumbnail loading for known PDD product CDN URLs."""
from __future__ import annotations

from collections import OrderedDict
import ipaddress
import queue
import re
import threading
import time
import urllib.request
from urllib.parse import urlsplit

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

MAX_IMAGE_BYTES = 2 * 1024 * 1024
_DOWNLOAD_SLOTS = threading.BoundedSemaphore(3)


def valid_product_thumbnail_url(value):
    """Only the observed HTTPS PDD image CDN; reject credentials/ports/IPs."""
    if (type(value) is not str or not value or len(value) > 2048 or value != value.strip()
            or any(ord(c) < 33 or ord(c) == 127 for c in value) or '\\' in value):
        return False
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        if (parsed.scheme != 'https' or not host or not host.isascii() or host.endswith('.')
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443)):
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        return bool(len(host) <= 253 and re.fullmatch(
            r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*pddpic\.com', host))
    except (TypeError, ValueError):
        return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _download_product_thumbnail(url):
    """Download once without redirects, cookies, URL logging, or disk writes."""
    if not valid_product_thumbnail_url(url):
        return b''
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        started = time.monotonic()
        with opener.open(request, timeout=6) as response:
            chunks, total = [], 0
            # HTTPResponse.read1 returns after one underlying read rather than
            # waiting to fill the whole buffer on a slow streaming response.
            read_chunk = getattr(response, 'read1', None)
            if not callable(read_chunk):
                return b''
            while total <= MAX_IMAGE_BYTES and time.monotonic() - started < 12:
                chunk = read_chunk(min(65536, MAX_IMAGE_BYTES + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            data = b''.join(chunks)
            if total > MAX_IMAGE_BYTES or time.monotonic() - started >= 12:
                return b''
            declared = response.getheader('Content-Length')
            if declared is not None and (not declared.isdigit() or int(declared) != len(data)):
                return b''
            return data
    except Exception:
        return b''


class ProductThumbnailLoader(QObject):
    """Three in-flight jobs, bounded memory cache; all UI callbacks run on Qt."""
    loaded = pyqtSignal(str, bytes)
    available = pyqtSignal()
    failed = pyqtSignal()
    deferred = pyqtSignal()

    def __init__(self, parent=None, *, downloader=None):
        super().__init__(parent)
        self._download = downloader or _download_product_thumbnail
        self._pending = {}
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._failed = OrderedDict()
        self._disposed = False
        # Workers interact only with this Python queue, never a QObject. A Qt
        # object can be deleted by its parent while a worker is still running.
        self._results = queue.Queue(maxsize=3)
        self._result_timer = QTimer(self)
        self._result_timer.setInterval(25)
        self._result_timer.timeout.connect(self._drain_results)

    def request(self, url):
        if self._disposed or not valid_product_thumbnail_url(url):
            return None
        cached = self._cache.get(url)
        if cached is not None:
            self._cache.move_to_end(url)
            return cached
        if (url in self._pending or len(self._pending) >= 3
                or time.monotonic() < self._failed.get(url, 0)):
            return None
        # Keep the bound across closed/reopened views too: a timed-out DNS or
        # socket operation may outlive its QObject, but keeps its slot until it
        # actually returns. Daemon workers never hold the app open on exit.
        if not _DOWNLOAD_SLOTS.acquire(blocking=False):
            self.deferred.emit()
            return None
        self._pending[url] = True
        results = self._results
        download = self._download

        def run():
            try:
                data = download(url)
                if not isinstance(data, bytes) or len(data) > MAX_IMAGE_BYTES:
                    data = b''
            except Exception:
                data = b''
            finally:
                _DOWNLOAD_SLOTS.release()
            try:
                results.put_nowait((url, data))
            except queue.Full:
                # At most three jobs are pending per loader; this is a
                # defensive guard and must never block a daemon on shutdown.
                pass

        try:
            threading.Thread(target=run, name='product-thumb', daemon=True).start()
            self._result_timer.start()
        except RuntimeError:
            self._pending.pop(url, None)
            _DOWNLOAD_SLOTS.release()
            self._failed[url] = time.monotonic() + 30
            self.failed.emit()
        return None

    def _drain_results(self):
        while not self._disposed:
            try:
                url, data = self._results.get_nowait()
            except queue.Empty:
                break
            self._complete(url, data)
        if self._disposed or not self._pending:
            self._result_timer.stop()

    def _complete(self, url, data):
        self._pending.pop(url, None)
        if self._disposed:
            return
        if data:
            self._cache[url] = data
            self._cache_bytes += len(data)
            while self._cache and (len(self._cache) > 64 or self._cache_bytes > 16 * 1024 * 1024):
                _, old = self._cache.popitem(last=False)
                self._cache_bytes -= len(old)
            self.loaded.emit(url, data)
        else:
            self._failed[url] = time.monotonic() + 30
            self._failed.move_to_end(url)
            while len(self._failed) > 128:
                self._failed.popitem(last=False)
            self.failed.emit()
        self.available.emit()

    def reject_data(self, url):
        """Drop undecodable bytes so a later retry can fetch fresh content."""
        old = self._cache.pop(url, None)
        if old is not None:
            self._cache_bytes -= len(old)
        self._failed[url] = time.monotonic() + 30
        self._failed.move_to_end(url)
        while len(self._failed) > 128:
            self._failed.popitem(last=False)

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self._result_timer.stop()
        self._cache.clear()
        self._cache_bytes = 0
        self._failed.clear()
        self._pending.clear()
