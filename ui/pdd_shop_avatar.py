"""Bounded, read-only shop-logo lookup on an already verified PDD page.

This controller never binds an identity, persists credentials or enables a
sender. A caller must separately restrict image downloads and redirects.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit, urlunsplit
import uuid
import weakref

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from ui.pdd_shop_avatar_script import SOURCE as _SOURCE
from utils.logger_loguru import get_logger

# Successful metadata may be re-read only on the same verified page after
# this interval. Failures retain the separate, bounded retry policy below.
_AVATAR_METADATA_REFRESH_SECONDS = 600
_AVATAR_METADATA_REFRESH_MAX_INFLIGHT = 2

_HOSTS = ("pddpic.com", "yangkeduo.com", "pinduoduo.com")
_avatar_logger = get_logger("PddAvatar")
_DIAGNOSTIC_EVENTS = frozenset({
    "lookup_started", "lookup_verified", "logo_empty", "request_failed",
    "page_request_timeout", "host_lookup_timeout",
    "identity_rejected", "context_changed", "protocol_rejected", "logo_rejected",
    "image_received", "image_fetch_failed", "image_decoded", "image_decode_failed", "disk_image_reused",
})
_BLOCKED_REASONS = {
    "EMPTY": "logo_empty", "REQUEST": "request_failed", "TIMEOUT": "page_request_timeout",
    "IDENTITY": "identity_rejected", "CONTEXT": "context_changed", "ROUTE": "context_changed",
}


def pdd_avatar_diagnostic(event):
    """Only fixed public outcomes; never log identifiers, URLs or exceptions."""
    if type(event) is not str or event not in _DIAGNOSTIC_EVENTS:
        return
    try:
        _avatar_logger.info("PDD_AVATAR {}", event)
    except Exception:
        pass  # Optional diagnostics cannot interrupt reception.


def _blocked_event(raw):
    reason = raw.get("reason") if type(raw) is dict else None
    return _BLOCKED_REASONS.get(reason, "protocol_rejected") if type(reason) is str else "protocol_rejected"


def valid_pdd_logo_url(value):
    """Restrict metadata to HTTPS platform CDN domains; never log its URL."""
    if type(value) is not str or not value or len(value) > 2048 or value != value.strip():
        return False
    if any(ord(c) < 33 or ord(c) == 127 for c in value) or "\\" in value:
        return False
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        if (parsed.scheme != "https" or not host or parsed.username is not None or
                parsed.password is not None or parsed.port not in (None, 443) or
                host.endswith(".") or not host.isascii()):
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        return any(host == domain or host.endswith("." + domain) for domain in _HOSTS)
    except (TypeError, ValueError):
        return False


def normalize_pdd_logo_url(value):
    """Upgrade known legacy HTTP image URLs; never return a plaintext URL."""
    if valid_pdd_logo_url(value):
        return value
    if type(value) is not str or not value or len(value) > 2048 or value != value.strip():
        return ""
    if any(ord(c) < 33 or ord(c) == 127 for c in value) or "\\" in value:
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "http" or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 80) or not parsed.hostname):
            return ""
        secure = urlunsplit(("https", parsed.hostname, parsed.path, parsed.query, parsed.fragment))
        return secure if valid_pdd_logo_url(secure) else ""
    except (TypeError, ValueError):
        return ""


def _chat_url(value):
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == "https" and parsed.hostname == "mms.pinduoduo.com"
                and parsed.port in (None, 443) and parsed.username is None and parsed.password is None
                and parsed.path.rstrip("/") == "/chat-merchant/index.html")
    except (TypeError, ValueError):
        return False


@dataclass(repr=False)
class _Lookup:
    sid: str
    browser: object
    page: object
    profile: object
    profile_dir: str
    epoch: int
    shop: str
    user: str
    url: str
    deadline: float
    timer: object
    nonce: str = field(default_factory=lambda: uuid.uuid4().hex)
    document_epoch: str = ""
    reading: bool = False


class PddShopAvatarController(QObject):
    """One initial read plus one delayed transient retry per page binding."""

    completed = pyqtSignal(str, str, str, int, str)  # sid, official shop, operator, identity epoch, URL

    MAX_LOOKUP_TIMEOUT_MS = 15_000

    def __init__(self, host, *, poll_ms=250, timeout_ms=10000, clock=time.monotonic,
                 retry_after_cooldown=False):
        super().__init__(host)
        if (type(poll_ms) is not int or not 10 <= poll_ms <= 2000
                or type(timeout_ms) is not int or not 100 <= timeout_ms <= self.MAX_LOOKUP_TIMEOUT_MS):
            raise ValueError("invalid_avatar_lookup_timing")
        self.host, self.poll_ms, self.timeout_ms, self.clock = host, poll_ms, timeout_ms, clock
        self.retry_after_cooldown = retry_after_cooldown
        self._pending, self._attempted = {}, {}
        self._disposed = False

    def _assert_ui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("pdd_avatar_owner_thread_required")

    def _record(self, sid):
        if type(sid) is not str or not re.fullmatch(r"[0-9a-f]{32}", sid):
            return None
        record = self.host.registry.get(sid)
        if (type(record) is not dict or record.get("session_id") != sid or
                record.get("platform") != "pinduoduo" or record.get("identity_verified") is not True):
            return None
        return record

    def _current(self, item):
        try:
            record = self._record(item.sid)
            return (not self._disposed and not self.host._disposed
                and not getattr(self.host, "_host_lock_failed", False)
                and item.sid not in getattr(self.host, "_deleting_sessions", ())
                and self._pending.get(item.sid) is item
                and self.host.browsers.get(item.sid) is item.browser and not item.browser._disposed
                and type(item.browser.session) is dict and item.browser.session.get("session_id") == item.sid
                and item.browser.session.get("platform") == "pinduoduo"
                and item.browser.view.page() is item.page and item.browser.profile is item.profile
                and item.page.profile() is item.profile
                and Path(item.profile.persistentStoragePath()).resolve() == Path(item.profile_dir).resolve()
                and self.host._identity_epochs.get(item.sid, 0) == item.epoch
                and self.host.account_states.get(item.sid) == "verified"
                and self.host.page_states.get(item.sid, (None,))[0] == "ready"
                and item.browser.current_route_kind == "chat_url" and _chat_url(item.url)
                and item.page.url().toString() == item.url
                and item.browser.view.url().toString() == item.url
                and record is not None and (record.get("shop_id"), record.get("user_id")) == (item.shop, item.user)
                and record.get("profile_dir") == item.profile_dir)
        except Exception:
            return False

    @staticmethod
    def _signature(item):
        # Attempt history must not keep a deleted browser/profile alive. The
        # pending ticket still owns the objects while running; _current checks
        # their actual identity, independently of this numeric budget key.
        return (id(item.browser), id(item.page), id(item.profile), item.epoch,
                item.shop, item.user, item.url, item.profile_dir)

    @staticmethod
    def _script(item, action):
        cfg = {"nonce": item.nonce, "session_id": item.sid, "shop_id": item.shop, "user_id": item.user,
               "page_url": item.url, "document_epoch": item.document_epoch}
        return "(" + _SOURCE + ")(" + json.dumps(cfg, ensure_ascii=True, allow_nan=False) + "," + json.dumps(action) + ")"

    def probe(self, sid, browser):
        self._assert_ui()
        if self._disposed or type(sid) is not str:
            return False
        # Prune deleted/detached sessions on normal future probes. Do not clear
        # an attached session on an ordinary cancel or refresh: its retry
        # budget must survive those events.
        for stale_sid in tuple(self._attempted):
            if stale_sid not in self.host.browsers and stale_sid not in self._pending:
                self._attempted.pop(stale_sid, None)
        if sid in self._pending:
            return self._current(self._pending[sid])
        try:
            record = self._record(sid)
            if record is None:
                return False
            shop, user = record.get("shop_id"), record.get("user_id")
            if not all(type(value) is str and value and len(value) <= 100 for value in (shop, user)):
                return False
            epoch = self.host._identity_epochs.get(sid, 0)
            if type(epoch) is not int:
                return False
            page, profile = browser.view.page(), browser.profile
            timer = QTimer(self)
            timer.setSingleShot(True)
            item = _Lookup(sid, browser, page, profile, record["profile_dir"],
                epoch, shop, user, page.url().toString(),
                self.clock() + self.timeout_ms / 1000, timer)
            self._pending[sid] = item
            signature = self._signature(item)
            previous = self._attempted.get(sid)
            if not self._current(item):
                self._pending.pop(sid, None)
                timer.deleteLater()
                return False
            # Existing initial lookups retain their behavior; cap only
            # periodic refreshes so many shops do not compete with reception.
            if (previous is not None and previous['signature'] == signature
                    and (previous['completed'] or previous.get('refresh_after_success')
                         or (self.retry_after_cooldown and previous['count'] >= 2))
                    and len(self._pending) > _AVATAR_METADATA_REFRESH_MAX_INFLIGHT):
                self._pending.pop(sid, None)
                timer.deleteLater()
                return False
            if previous is not None and previous["signature"] == signature:
                if previous["completed"]:
                    if self.clock() - previous["started_at"] < _AVATAR_METADATA_REFRESH_SECONDS:
                        self._pending.pop(sid, None)
                        timer.deleteLater()
                        return False
                    count = 1
                elif not previous["retryable"]:
                    self._pending.pop(sid, None)
                    timer.deleteLater()
                    return False
                elif previous["count"] >= 2:
                    if (not (previous.get("refresh_after_success") or self.retry_after_cooldown)
                            or self.clock() - previous["started_at"] < _AVATAR_METADATA_REFRESH_SECONDS):
                        self._pending.pop(sid, None)
                        timer.deleteLater()
                        return False
                    count = 1
                elif self.clock() - previous["started_at"] < 30:
                    self._pending.pop(sid, None)
                    timer.deleteLater()
                    return False
                else:
                    count = previous["count"] + 1
            else:
                count = 1
            was_successful = (previous is not None and previous["signature"] == signature
                              and (previous["completed"] or previous.get("refresh_after_success", False)))
            self._attempted[sid] = {"signature": signature, "count": count,
                                    "started_at": self.clock(), "retryable": False, "completed": False,
                                    "refresh_after_success": was_successful}
            # QTimer deletion is deferred by Qt. Do not retain the page,
            # browser and profile via the timeout closure after _finish().
            timer.timeout.connect(lambda owner=weakref.ref(self), ref=weakref.ref(item):
                                  PddShopAvatarController._poll_weak(owner, ref))
            item.reading = True
            timer.start(self.timeout_ms)
            pdd_avatar_diagnostic("lookup_started")
            page.runJavaScript(self._script(item, "start"),
                lambda raw, owner=weakref.ref(self), ref=weakref.ref(item):
                    PddShopAvatarController._received_weak(owner, ref, raw, True))
            return True
        except Exception:
            item = self._pending.get(sid)
            if item is not None and self._current(item):
                self._mark_retryable(item)
                pdd_avatar_diagnostic("request_failed")
            self.cancel(sid)
            return False

    def _mark_retryable(self, item):
        state = self._attempted.get(item.sid)
        if state is not None and state["signature"] == self._signature(item) and not state["completed"]:
            state["retryable"] = True

    def _preserve_success_for_invalid_logo(self, item):
        """Keep a prior success on the normal refresh cadence, without accepting a URL."""
        state = self._attempted.get(item.sid)
        if (self._current(item) and state is not None
                and state.get("signature") == self._signature(item)
                and state.get("refresh_after_success") is True):
            state["completed"] = True

    def _received(self, item, raw, starting=False):
        self._assert_ui()
        item.reading = False
        if not self._current(item):
            if self._pending.get(item.sid) is item:
                pdd_avatar_diagnostic("context_changed")
            self._finish(item)
            return
        if self.clock() >= item.deadline:
            self._mark_retryable(item)
            pdd_avatar_diagnostic("host_lookup_timeout")
            self._finish(item)
            return
        if (type(raw) is not dict or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1
                or raw.get("nonce") != item.nonce or type(raw.get("document_epoch")) is not str
                or not raw["document_epoch"]):
            pdd_avatar_diagnostic("protocol_rejected")
            self._finish(item)
            return
        if starting:
            if raw.get("status") != "STARTED" or raw.get("reason") != "STARTED":
                pdd_avatar_diagnostic(_blocked_event(raw))
                self._finish(item)
                return
            item.document_epoch = raw["document_epoch"]
        elif raw["document_epoch"] != item.document_epoch:
            pdd_avatar_diagnostic("context_changed")
            self._finish(item)
            return
        elif raw.get("status") == "READY" and raw.get("reason") == "VERIFIED":
            logo = normalize_pdd_logo_url(raw.get("logo_url"))
            if (raw.get("session_id"), raw.get("shop_id"), raw.get("user_id")) == (item.sid, item.shop, item.user) and logo:
                state = self._attempted.get(item.sid)
                if state is not None and state["signature"] == self._signature(item):
                    state["completed"] = True
                self._finish(item)
                pdd_avatar_diagnostic("lookup_verified")
                self.completed.emit(item.sid, item.shop, item.user, item.epoch, logo)
                return
            if ((raw.get("session_id"), raw.get("shop_id"), raw.get("user_id"))
                    == (item.sid, item.shop, item.user) and not logo
                    and set(raw) == {"schema_version", "nonce", "document_epoch", "status", "reason",
                                     "session_id", "shop_id", "user_id", "logo_url"}):
                self._preserve_success_for_invalid_logo(item)
            pdd_avatar_diagnostic("identity_rejected" if
                (raw.get("session_id"), raw.get("shop_id"), raw.get("user_id")) !=
                (item.sid, item.shop, item.user) else "logo_rejected")
            self._finish(item)
            return
        elif raw.get("status") != "PENDING" or raw.get("reason") != "PENDING":
            if (raw.get("status") == "BLOCKED" and type(raw.get("reason")) is str
                    and raw.get("reason") in {"REQUEST", "TIMEOUT"}):
                self._mark_retryable(item)
            pdd_avatar_diagnostic(_blocked_event(raw))
            self._finish(item)
            return
        item.timer.start(self.poll_ms)

    @staticmethod
    def _received_weak(owner_reference, reference, raw, starting=False):
        owner, item = owner_reference(), reference()
        if owner is not None and item is not None:
            owner._received(item, raw, starting)

    @staticmethod
    def _poll_weak(owner_reference, reference):
        owner = owner_reference()
        item = reference()
        if owner is not None and item is not None:
            owner._poll(item)

    def _poll(self, item):
        self._assert_ui()
        if not self._current(item):
            if self._pending.get(item.sid) is item:
                pdd_avatar_diagnostic("context_changed")
            self._finish(item)
        elif self.clock() >= item.deadline:
            self._mark_retryable(item)
            pdd_avatar_diagnostic("host_lookup_timeout")
            self._finish(item)
        elif item.reading:
            # A Qt timer can fire before the monotonic deadline.
            item.timer.start(max(1, int((item.deadline - self.clock()) * 1000)))
        else:
            item.reading = True
            try:
                item.timer.start(max(1, int((item.deadline - self.clock()) * 1000)))
                item.page.runJavaScript(self._script(item, "read"),
                    lambda raw, owner=weakref.ref(self), ref=weakref.ref(item):
                        PddShopAvatarController._received_weak(owner, ref, raw))
            except Exception:
                self._mark_retryable(item)
                pdd_avatar_diagnostic("request_failed")
                self._finish(item)

    def _finish(self, item):
        if self._pending.get(item.sid) is not item:
            return
        self._pending.pop(item.sid, None)
        item.timer.stop()
        item.timer.deleteLater()
        try:
            if item.page.url().toString() == item.url and _chat_url(item.url):
                item.page.runJavaScript(self._script(item, "cancel"))
        except (AttributeError, RuntimeError, TypeError):
            pass

    def cancel(self, sid, *, transient=False):
        self._assert_ui()
        item = self._pending.get(sid)
        if item is not None:
            # Identity probe interruption may recover without a navigation or
            # epoch change. Retry only that still-owned pending request and
            # keep the same 30-second / two-attempt budget.
            if transient and self._current(item):
                self._mark_retryable(item)
            self._finish(item)
        if (sid in getattr(self.host, "_deleting_sessions", ())
                or sid not in self.host.browsers):
            self._attempted.pop(sid, None)
        return True

    def dispose(self):
        self._assert_ui()
        self._disposed = True
        for sid in tuple(self._pending):
            self.cancel(sid)
        self._attempted.clear()
        return True
