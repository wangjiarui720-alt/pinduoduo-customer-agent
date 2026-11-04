"""Best-effort official Douyin shop naming over an already-owned page.

This controller never authenticates/binds an account or enables a sender.
Normal currentuser responses remain private page memory until a matching,
bounded shop-name result crosses the Qt bridge. Failure cannot alter reception.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import time
import uuid

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.reception_shop_labels import official_shop_label


_SOURCE = Path(__file__).resolve().parents[1] / "core" / "reception_douyin_shop_label.js"
_REASONS = frozenset(("DY_LABEL_ARGUMENTS_INVALID", "DY_LABEL_SLOT_UNVERIFIED", "DY_LABEL_ROUTE_UNVERIFIED",
    "DY_LABEL_ACCOUNT_UNVERIFIED", "DY_LABEL_CONTEXT_CHANGED", "DY_LABEL_ALREADY_STARTED",
    "DY_LABEL_REQUEST_LIMIT", "DY_LABEL_REQUEST_TIMEOUT", "DY_LABEL_RESPONSE_UNVERIFIED",
    "DY_LABEL_OFFICIAL_IDENTITY_MISMATCH", "DY_LABEL_NAME_INVALID", "DY_LABEL_REQUEST_FAILED",
    "DY_LABEL_READ_FAILED", "DY_LABEL_BINDING_FAILED", "DY_LABEL_PROTOCOL_INVALID"))


@dataclass(repr=False)
class _Pending:
    sid: str
    authorization: object
    browser: object
    page: object
    profile: object
    epoch: int
    shop: str
    user: str
    url: str
    profile_dir: str
    timer: object
    deadline: float
    nonce: str = field(default_factory=lambda: uuid.uuid4().hex)
    document_epoch: str = ""
    reading: bool = False


class DouyinShopLabelController(QObject):
    completed = pyqtSignal(str, str)
    failed = pyqtSignal(str, str)

    def __init__(self, host, *, poll_ms=250, timeout_ms=10000, clock=time.monotonic):
        super().__init__(host)
        if (type(poll_ms) is not int or not 10 <= poll_ms <= 2000
                or type(timeout_ms) is not int or not 100 <= timeout_ms <= 15000):
            raise ValueError("douyin_label_timing_invalid")
        self.host, self.poll_ms, self.timeout_ms, self.clock = host, poll_ms, timeout_ms, clock
        self._source = _SOURCE.read_text(encoding="utf-8")
        self._authorizations, self._pending, self._attempted = {}, {}, {}
        self._disposed = False

    def _assert_ui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("douyin_label_owner_thread_required")

    def _record(self, sid):
        if type(sid) is not str or not re.fullmatch(r"[0-9a-f]{32}", sid):
            return None
        record = self.host.registry.get(sid)
        if (type(record) is not dict or record.get("platform") != "douyin"
                or record.get("session_id") != sid):
            return None
        return record

    def authorize(self, sid):
        """Allow one bounded metadata request when this page becomes verified."""
        self._assert_ui()
        try:
            if (type(sid) is not str or self._disposed or self.host._disposed
                    or sid in getattr(self.host, "_deleting_sessions", ())):
                return False
            record = self._record(sid)
            if record is None or record.get("display_name") != f"抖音店铺 {sid[:6]}":
                return False
            self._authorizations.setdefault(sid, object())
            return True
        except Exception:
            return False

    def _current(self, item):
        try:
            record = self._record(item.sid)
            return (not self._disposed and not self.host._disposed
                and not getattr(self.host, "_host_lock_failed", False)
                and item.sid not in getattr(self.host, "_deleting_sessions", ())
                and self._pending.get(item.sid) is item
                and self._authorizations.get(item.sid) is item.authorization
                and self.host.browsers.get(item.sid) is item.browser and not item.browser._disposed
                and type(item.browser.session) is dict
                and item.browser.session.get("session_id") == item.sid
                and item.browser.session.get("platform") == "douyin"
                and item.browser.view.page() is item.page and item.browser.profile is item.profile
                and item.page.profile() is item.profile
                and Path(item.profile.persistentStoragePath()).resolve() == Path(item.profile_dir).resolve()
                and self.host._identity_epochs.get(item.sid, 0) == item.epoch
                and self.host.account_states.get(item.sid) == "verified"
                and self.host.page_states.get(item.sid, (None,))[0] == "ready"
                and item.browser.current_route_kind == "chat_url"
                and item.page.url().toString() == item.url
                and record is not None and record.get("identity_verified") is True
                and (record.get("shop_id"), record.get("user_id")) == (item.shop, item.user)
                and record.get("profile_dir") == item.profile_dir
                and record.get("display_name") == f"抖音店铺 {item.sid[:6]}")
        except Exception:
            return False

    @staticmethod
    def _signature(item):
        return (item.browser, item.page, item.profile, item.epoch, item.shop, item.user, item.url, item.profile_dir)

    def _script(self, item, action):
        cfg = {"nonce": item.nonce, "session_id": item.sid, "shop_id": item.shop, "user_id": item.user,
            "page_url": item.url, "document_epoch": item.document_epoch}
        return "(" + self._source + ")(" + json.dumps(cfg, ensure_ascii=True, allow_nan=False) + "," + json.dumps(action) + ")"

    def probe(self, sid, browser):
        self._assert_ui()
        if type(sid) is not str:
            return False
        if sid in self._pending:
            return self._current(self._pending[sid])
        if self._disposed or sid not in self._authorizations:
            return False
        try:
            record = self._record(sid)
            if record is None:
                return False
            page, profile = browser.view.page(), browser.profile
            timer = QTimer(self)
            timer.setSingleShot(True)
            item = _Pending(sid, self._authorizations[sid], browser, page, profile,
                self.host._identity_epochs.get(sid, 0), record.get("shop_id"), record.get("user_id"),
                page.url().toString(), record.get("profile_dir"), timer,
                self.clock() + self.timeout_ms / 1000)
            self._pending[sid] = item
            if not self._current(item) or self._attempted.get(sid) == self._signature(item):
                self._pending.pop(sid, None)
                timer.deleteLater()
                return False
            # Validate the strict ID/name contract before requesting metadata.
            expected = {"success": True, "identity_verified": True, "platform": "douyin",
                "session_id": sid, "shop_id": item.shop, "user_id": item.user,
                "shop_name": "validated", "identity_source": "douyin_currentuser_v1"}
            if official_shop_label(record, expected, expected_shop_id=item.shop, expected_user_id=item.user) is None:
                self._pending.pop(sid, None)
                timer.deleteLater()
                return False
            self._attempted[sid] = self._signature(item)
            timer.timeout.connect(lambda p=item: self._poll(p))
            timer.start(self.timeout_ms)
            page.runJavaScript(self._script(item, "start"), lambda raw, p=item: self._received(p, raw, True))
            return True
        except Exception:
            self.cancel(sid)
            return False

    def _received(self, item, raw, starting=False):
        self._assert_ui()
        item.reading = False
        if not self._current(item):
            self._finish(item)
            return
        if self.clock() >= item.deadline:
            self._fail(item, "DY_LABEL_REQUEST_TIMEOUT")
            return
        if (type(raw) is not dict or type(raw.get("schema_version")) is not int
                or raw.get("schema_version") != 1 or raw.get("nonce") != item.nonce
                or type(raw.get("document_epoch")) is not str or not raw["document_epoch"]):
            self._fail(item, "DY_LABEL_PROTOCOL_INVALID")
            return
        if starting:
            if raw.get("status") != "STARTED" or raw.get("reason") != "DY_LABEL_REQUEST_STARTED":
                self._fail(item, raw.get("reason"))
                return
            item.document_epoch = raw["document_epoch"]
        elif raw["document_epoch"] != item.document_epoch:
            self._fail(item, "DY_LABEL_CONTEXT_CHANGED")
            return
        elif raw.get("status") == "READY" and raw.get("reason") == "DY_LABEL_OFFICIAL_VERIFIED":
            record = self._record(item.sid)
            label = official_shop_label(record, raw, expected_shop_id=item.shop, expected_user_id=item.user)
            if label is None:
                self._fail(item, "DY_LABEL_PROTOCOL_INVALID")
                return
            try:
                self.host.registry.rename(item.sid, label)
                item.browser.session["display_name"] = label
            except Exception:
                self._fail(item, "DY_LABEL_BINDING_FAILED")
                return
            self._finish(item)
            refresh = getattr(self.host, "refresh_sessions", None)
            if callable(refresh):
                try:
                    refresh()
                except Exception:
                    pass  # Naming cannot change or block the reception chain.
            self.completed.emit(item.sid, label)
            return
        elif raw.get("status") != "PENDING" or raw.get("reason") != "DY_LABEL_PENDING":
            self._fail(item, raw.get("reason"))
            return
        item.timer.start(self.poll_ms)

    def _poll(self, item):
        self._assert_ui()
        if not self._current(item):
            self._finish(item)
        elif self.clock() >= item.deadline:
            self._fail(item, "DY_LABEL_REQUEST_TIMEOUT")
        elif not item.reading:
            item.reading = True
            try:
                # Deadline remains bounded even if Qt never invokes the callback.
                item.timer.start(max(1, int((item.deadline - self.clock()) * 1000)))
                item.page.runJavaScript(self._script(item, "read"), lambda raw, p=item: self._received(p, raw))
            except Exception:
                self._fail(item, "DY_LABEL_READ_FAILED")

    def _fail(self, item, reason):
        if self._pending.get(item.sid) is not item:
            return
        self._finish(item)
        self.failed.emit(item.sid, reason if type(reason) is str and reason in _REASONS else "DY_LABEL_PROTOCOL_INVALID")

    def _finish(self, item):
        if self._pending.get(item.sid) is not item:
            return
        self._pending.pop(item.sid, None)
        self._authorizations.pop(item.sid, None)
        item.timer.stop()
        item.timer.deleteLater()
        try:
            item.page.runJavaScript(self._script(item, "cancel"))
        except (AttributeError, RuntimeError, TypeError):
            pass

    def cancel(self, sid):
        self._assert_ui()
        if type(sid) is not str:
            return True
        item = self._pending.get(sid)
        if item is not None:
            self._finish(item)
        self._authorizations.pop(sid, None)
        return True

    def dispose(self):
        self._assert_ui()
        self._disposed = True
        for sid in tuple(self._pending):
            self.cancel(sid)
        self._authorizations.clear()
        return True
