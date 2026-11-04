"""Explicit PDD QR completion over one owned Qt profile; credentials stay private.

The UI thread owns cookies, pages and authorization. Workers receive detached
cookie records and an Event cancellation guard, never a Qt browser/profile.
Login verification and original-DB synchronization do not start reception.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.embedded_sessions import verified_embedded_identity


_AUTH_NAMES = frozenset(("PASS_ID", "JSESSIONID"))
_COOKIE_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}\Z")
_FAILURES = frozenset(("PDD_SCAN_AUTHORIZATION_REQUIRED", "PDD_LOGIN_CONTEXT_INVALID",
    "PDD_LOGIN_CONTEXT_CHANGED", "PDD_COOKIE_SCOPE_INVALID", "PDD_COOKIE_SCOPE_AMBIGUOUS",
    "PDD_AUTH_COOKIE_MISSING", "PDD_IDENTITY_ENDPOINT_INVALID", "PDD_IDENTITY_REQUEST_FAILED",
    "PDD_IDENTITY_UNVERIFIED", "PDD_IDENTITY_SCHEMA_INVALID", "PDD_OFFICIAL_SHOP_MISMATCH",
    "PDD_EXISTING_BINDING_MISMATCH", "PDD_DATABASE_IDENTITY_AMBIGUOUS",
    "PDD_LOGIN_VERIFICATION_FAILED", "PDD_LOGIN_BINDING_FAILED", "PDD_LOGIN_COOKIE_LIMIT"))


def _route(url):
    try:
        parsed = urlsplit(str(url))
        return (parsed.scheme == "https" and parsed.hostname == "mms.pinduoduo.com"
            and parsed.port in (None, 443) and not parsed.username and not parsed.password
            and parsed.path.rstrip("/") in {"/chat-merchant/index.html", "/home", "/home/index.html"})
    except (TypeError, ValueError):
        return False


def _signature(record):
    return tuple(record.get(key) for key in
        ("platform", "identity_verified", "shop_id", "user_id", "profile_dir", "cache_dir"))


@dataclass(repr=False)
class _Authorization:
    signature: tuple
    expected_shop: str
    expected_user: str


@dataclass(repr=False)
class _OwnedCookies:
    sid: str
    browser: object
    page: object
    profile: object
    store: object
    timer: object
    added: object = None
    removed: object = None
    cookies: dict = field(default_factory=dict)
    authorization: object = None
    cookie_epoch: int = 0


@dataclass(repr=False)
class _Ticket:
    context: _OwnedCookies
    authorization: _Authorization
    epoch: int
    cookie_epoch: int
    url: str
    cancelled: threading.Event = field(default_factory=threading.Event)


class _PddLoginWorker(QThread):
    result_ready = pyqtSignal(object)

    def __init__(self, ticket, cookie_records, complete_login, parent):
        super().__init__(parent)
        self.ticket = ticket
        self._records = cookie_records
        self._complete_login = complete_login
        # Capture plain request fields on the UI thread. run() never follows
        # the UI-only ticket/context references or reads a Qt page/profile.
        self._request = {"session_id": ticket.context.sid, "current_url": ticket.url,
            "scan_authorized": True, "expected_shop_id": ticket.authorization.expected_shop,
            "expected_user_id": ticket.authorization.expected_user}
        self._cancelled = ticket.cancelled

    def request_stop(self):
        self._cancelled.set()

    def run(self):
        try:
            if self._cancelled.is_set():
                return
            complete = self._complete_login
            if complete is None:
                from core.reception_pdd_login import complete_pdd_native_login
                complete = complete_pdd_native_login
            result = complete(self._records, **self._request,
                is_current=lambda: not self._cancelled.is_set())
            # A successful core result means its original-DB transaction has
            # committed. Even a now-cancelled UI must learn that exact account
            # reference so deleting the shop can forget only that login.
            if (type(result) is dict and result.get("success") is True) or not self._cancelled.is_set():
                self.result_ready.emit(result)
        except Exception:
            if not self._cancelled.is_set():
                self.result_ready.emit({"success": False, "reason": "PDD_LOGIN_VERIFICATION_FAILED"})
        finally:
            self._records.clear()


class PddNativeLoginController(QObject):
    completed = pyqtSignal(str, object)
    failed = pyqtSignal(str, str)

    def __init__(self, host, *, complete_login=None, debounce_ms=500):
        super().__init__(host)
        if type(debounce_ms) is not int or not 0 <= debounce_ms <= 2000:
            raise ValueError("pdd_login_debounce_invalid")
        self.host = host
        self._complete_login = complete_login
        self._debounce_ms = debounce_ms
        self._contexts = {}
        self._authorizations = {}
        self._synced_references = {}
        self._workers = set()
        self._disposed = False

    def _assert_ui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("pdd_login_owner_thread_required")

    def _record(self, sid):
        record = self.host.registry.get(sid)
        if (type(record) is not dict or record.get("session_id") != sid
                or record.get("platform") != "pinduoduo"):
            raise ValueError("pdd_login_session_unverified")
        return record

    def _owned(self, ctx):
        try:
            record = self._record(ctx.sid)
            browser, page, profile = ctx.browser, ctx.page, ctx.profile
            return (not self._disposed and not self.host._disposed
                and not getattr(self.host, "_host_lock_failed", False)
                and self._contexts.get(ctx.sid) is ctx
                and self.host.browsers.get(ctx.sid) is browser and not browser._disposed
                and type(browser.session) is dict and browser.session.get("session_id") == ctx.sid
                and browser.session.get("platform") == "pinduoduo"
                and browser.profile is profile and browser.view.page() is page
                and page.profile() is profile
                and bool(profile.persistentStoragePath())
                and Path(profile.persistentStoragePath()).resolve() == Path(record["profile_dir"]).resolve())
        except Exception:
            return False

    @staticmethod
    def _url(ctx):
        value = ctx.browser.view.url().toString()
        return value if ctx.page.url().toString() == value else ""

    def _eligible(self, ctx):
        try:
            auth = self._authorizations.get(ctx.sid)
            return (self._owned(ctx) and auth is not None and ctx.authorization is auth
                and _signature(self._record(ctx.sid)) == auth.signature
                and self.host.page_states.get(ctx.sid, (None,))[0] == "ready"
                and _route(self._url(ctx)))
        except Exception:
            return False

    def authorize(self, sid):
        """Authorize this explicit scan/relogin only; never trust saved login state."""
        self._assert_ui()
        if self._disposed or self.host._disposed or getattr(self.host, "_host_lock_failed", False):
            return False
        try:
            record = self._record(sid)
            self.cancel(sid)
            auth = _Authorization(_signature(record), str(record.get("shop_id") or ""),
                str(record.get("user_id") or ""))
            self._authorizations[sid] = auth
            browser = self.host.browsers.get(sid)
            if browser is not None and not self.bind_browser(sid, browser):
                self._authorizations.pop(sid, None)
                return False
            ctx = self._contexts.get(sid)
            if ctx is not None and ctx.authorization is not auth:
                ctx.authorization = auth
                ctx.cookies.clear()
                ctx.store.loadAllCookies()
                self._schedule(ctx)
            return True
        except Exception:
            self.cancel(sid)
            return False

    def bind_browser(self, sid, browser):
        self._assert_ui()
        if self._disposed:
            return False
        try:
            record = self._record(sid)
            old = self._contexts.get(sid)
            page, profile = browser.view.page(), browser.profile
            if old is not None and (old.browser, old.page, old.profile) == (browser, page, profile):
                return self._owned(old)
            if old is not None:
                self.cancel(sid)
                self._disconnect(old)
            store = profile.cookieStore()
            timer = QTimer(self)
            timer.setSingleShot(True)
            ctx = _OwnedCookies(sid, browser, page, profile, store, timer)
            self._contexts[sid] = ctx
            if not self._owned(ctx) or _signature(record) != _signature(self._record(sid)):
                self._contexts.pop(sid, None)
                timer.deleteLater()
                return False
            ctx.added = lambda cookie, c=ctx: self._cookie_changed(c, cookie, False)
            ctx.removed = lambda cookie, c=ctx: self._cookie_changed(c, cookie, True)
            store.cookieAdded.connect(ctx.added)
            store.cookieRemoved.connect(ctx.removed)
            timer.timeout.connect(lambda c=ctx: self._start(c))
            auth = self._authorizations.get(sid)
            if auth is not None and auth.signature == _signature(record):
                ctx.authorization = auth
                store.loadAllCookies()
                self._schedule(ctx)
            return True
        except Exception:
            return False

    def _cookie_changed(self, ctx, cookie, removed):
        self._assert_ui()
        if not self._owned(ctx) or self._authorizations.get(ctx.sid) is not ctx.authorization or ctx.authorization is None:
            return
        try:
            domain = str(cookie.domain()).lower().lstrip(".")
            # Both verification endpoints are on the merchant host. Cookie
            # records from sibling hosts never enter the worker or original DB.
            if domain not in {"pinduoduo.com", "mms.pinduoduo.com"} or cookie.path() != "/":
                return
            name, value = bytes(cookie.name()).decode("ascii"), bytes(cookie.value()).decode("latin-1")
            if (not _COOKIE_NAME.fullmatch(name) or len(value) > 16384
                    or any(char in value for char in ("\r", "\n", "\x00"))):
                return
            key = (domain, "/", name)
            previous = ctx.cookies.get(key)
            if removed:
                if previous is None or previous["value"] != value:
                    return
                ctx.cookies.pop(key, None)
            else:
                record = {"name": name, "value": value, "domain": domain, "path": "/"}
                if not cookie.isSessionCookie():
                    expiry = cookie.expirationDate().toSecsSinceEpoch()
                    if expiry > 0 and expiry <= time.time():
                        return
                    record["expires"] = expiry
                if previous == record:
                    return
                if len(ctx.cookies) >= 256 and key not in ctx.cookies:
                    self.cancel(ctx.sid)
                    self.failed.emit(ctx.sid, "PDD_LOGIN_COOKIE_LIMIT")
                    return
                ctx.cookies[key] = record
            if name in _AUTH_NAMES:
                ctx.cookie_epoch += 1
                self._revoke_workers(ctx.sid)
            self._schedule(ctx)
        except Exception:
            return  # Cookie parser exceptions may include private values.

    def page_state_changed(self, sid, kind):
        self._assert_ui()
        ctx = self._contexts.get(sid)
        if ctx is None:
            return
        if not self._owned(ctx):
            self.cancel(sid)
        elif kind != "ready":
            ctx.timer.stop()
            self._revoke_workers(sid)
        elif self._eligible(ctx):
            self._schedule(ctx)
        else:
            ctx.timer.stop()
            self._revoke_workers(sid)

    def _schedule(self, ctx):
        if self._eligible(ctx) and any(record["name"] in _AUTH_NAMES and record["value"]
                for record in ctx.cookies.values()):
            ctx.timer.start(self._debounce_ms)

    def _start(self, ctx):
        self._assert_ui()
        if not self._eligible(ctx) or any(w.ticket.context.sid == ctx.sid for w in self._workers):
            return
        if not any(record["name"] in _AUTH_NAMES and record["value"] for record in ctx.cookies.values()):
            return
        ticket = _Ticket(ctx, ctx.authorization, self.host._identity_epochs.get(ctx.sid, 0),
            ctx.cookie_epoch, self._url(ctx))
        worker = _PddLoginWorker(ticket, copy.deepcopy(list(ctx.cookies.values())), self._complete_login, self)
        self._workers.add(worker)
        self.host.workers.append(worker)
        worker.result_ready.connect(lambda value, w=worker: self._result(w, value))
        worker.finished.connect(lambda w=worker: self._finished(w))
        worker.start()

    def _current(self, ticket):
        ctx = ticket.context
        return (not ticket.cancelled.is_set() and self._eligible(ctx)
            and ctx.authorization is ticket.authorization and ctx.cookie_epoch == ticket.cookie_epoch
            and self.host._identity_epochs.get(ctx.sid, 0) == ticket.epoch and self._url(ctx) == ticket.url)

    def _result(self, worker, raw):
        self._assert_ui()
        ticket, ctx = worker.ticket, worker.ticket.context
        if worker not in self._workers:
            return
        if type(raw) is not dict or raw.get("success") is not True:
            if not self._current(ticket):
                return
            reason = raw.get("reason") if type(raw) is dict else None
            self.cancel(ctx.sid)
            self.failed.emit(ctx.sid, reason if type(reason) is str and reason in _FAILURES
                             else "PDD_LOGIN_VERIFICATION_FAILED")
            return
        binding_started = False
        try:
            if (raw.get("identity_verified") is not True or raw.get("session_id") != ctx.sid
                    or raw.get("identity_source") != "pdd_official_dual_api_v1"):
                raise ValueError("pdd_login_identity_unverified")
            identity = verified_embedded_identity(raw, "pinduoduo", ticket.authorization.expected_shop,
                ticket.authorization.expected_user)
            reference = raw.get("legacy_account")
            if (type(reference) is not dict or set(reference) != {"channel_name", "shop_id", "user_id", "username"}
                    or reference.get("channel_name") != "pinduoduo"
                    or reference.get("shop_id") != identity["shop_id"]
                    or reference.get("user_id") != identity["user_id"]
                    or type(reference.get("username")) is not str):
                raise ValueError("pdd_login_reference_unverified")
            # This is a cleanup reference only, never live browser identity.
            # Validation uses the original worker ticket even after cancel or
            # deletion; no cookie, display name or login-ready flag is kept.
            self._synced_references[ctx.sid] = {key: reference[key] for key in
                ("channel_name", "shop_id", "user_id")}
            # This last UI check precedes both registry writes. The atomic
            # backend binding API independently checks the verified account.
            if not self._current(ticket):
                return
            binding_started = True
            self.host.registry.bind_verified_identity(ctx.sid, {"success": True, "platform": "pinduoduo", **identity})
            self.host.registry.bind_backend_account(ctx.sid, reference,
                expected_shop_id=identity["shop_id"], expected_user_id=identity["user_id"])
            record = self._record(ctx.sid)
            name = raw.get("shop_name")
            if (record["display_name"] == f"拼多多店铺 {ctx.sid[:6]}"
                    and type(name) is str and name.strip()):
                self.host.registry.rename(ctx.sid, name.strip()[:80])
            ctx.browser.session.update(self.host.registry.get(ctx.sid))
            self.host.account_states[ctx.sid] = "verified"
            result = {"success": True, "identity_verified": True, "platform": "pinduoduo",
                "session_id": ctx.sid, **identity, "legacy_account": dict(reference),
                "reason": "PDD_SCAN_IDENTITY_VERIFIED", "identity_source": "pdd_official_dual_api_v1"}
            self.cancel(ctx.sid)
            self.completed.emit(ctx.sid, result)
        except Exception:
            if not binding_started and not self._current(ticket):
                return
            self.cancel(ctx.sid)
            self.host.account_states[ctx.sid] = "unverified"
            self.failed.emit(ctx.sid, "PDD_LOGIN_BINDING_FAILED")

    def _revoke_workers(self, sid):
        for worker in tuple(self._workers):
            if worker.ticket.context.sid == sid:
                worker.request_stop()

    def cancel(self, sid):
        """Wait for queued results and finished cleanup, not just thread exit."""
        self._assert_ui()
        self._authorizations.pop(sid, None)
        ctx = self._contexts.get(sid)
        if ctx is not None:
            ctx.timer.stop()
            ctx.authorization = None
            ctx.cookies.clear()
        self._revoke_workers(sid)
        return not any(w.ticket.context.sid == sid for w in self._workers)

    def synced_reference(self, sid):
        """Only the exact original-DB account already synchronized by this UI.

        This is not an authentication/readiness proof and cannot enable a
        sender. Deletion may use it after cancel when no registry binding was
        installed. A detached copy keeps callers from changing the reference.
        """
        self._assert_ui()
        return copy.deepcopy(self._synced_references.get(sid))

    def account_cleanup_must_retain(self, sid, reference):
        """Conservatively check this controller's other PDD logins on the UI thread.

        This only protects observations in this process; it cannot establish
        exclusivity against another process or after these in-memory facts are lost.
        """
        self._assert_ui()
        from core.reception_shop_accounts import _binding
        binding = _binding(reference)
        if self._disposed or binding is None:
            return True
        for worker in tuple(self._workers):
            if worker.ticket.context.sid != sid:
                return True
        for other_sid, other_reference in tuple(self._synced_references.items()):
            if other_sid == sid:
                continue
            other_binding = _binding(other_reference)
            if other_binding is None or other_binding == binding:
                return True
        return False

    def _finished(self, worker):
        self._assert_ui()
        self._workers.discard(worker)
        if worker in self.host.workers:
            self.host.workers.remove(worker)
        ctx = self._contexts.get(worker.ticket.context.sid)
        worker.deleteLater()
        if ctx is not None:
            self._schedule(ctx)  # Only an unconsumed authorization can resume.

    @staticmethod
    def _disconnect(ctx):
        ctx.timer.stop()
        for name, callback in (("cookieAdded", ctx.added), ("cookieRemoved", ctx.removed)):
            try:
                # A successfully deleted shop has already destroyed its
                # profile and cookie store. Resolve the signal inside the
                # guard so ordinary application shutdown stays idempotent.
                getattr(ctx.store, name).disconnect(callback)
            except (AttributeError, RuntimeError, TypeError):
                pass
        ctx.cookies.clear()
        ctx.timer.deleteLater()

    def dispose(self):
        self._assert_ui()
        self._disposed = True
        for sid in tuple(self._contexts):
            self.cancel(sid)
        self._authorizations.clear()
        if self._workers:
            return False
        for ctx in tuple(self._contexts.values()):
            self._disconnect(ctx)
        self._contexts.clear()
        return True
