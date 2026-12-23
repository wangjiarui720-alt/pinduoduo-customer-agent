"""Enable an owned page's network observer before its first navigation.

This optional read-only bootstrap does not authenticate an about:blank page.
It discards all frames until the official workspace is ready; every later batch
still goes through the parent's account check. Navigation retires the business
lease while retaining the exact page's CDP socket, so bootstrap connections can
be observed without selecting an unrelated tab or reloading a logged-in page.
"""
from __future__ import annotations

import math
from pathlib import Path
import uuid
from urllib.parse import urlsplit

from PyQt6.QtCore import QTimer

from core.reception_cdp_ingress import OwnedCdpPage, CdpConnectionLease
from core.embedded_sessions import PLATFORMS
from core.reception_ingress import OwnedIngressScope, _identifier
from core.reception_routes import reception_page_kind
from ui.reception_cdp_ingress import OwnedPageCdpObserver, owned_endpoint


SCOPE_FAILURE_CODES = frozenset({
    "owned_cdp_scope_context_missing", "owned_cdp_scope_owner_record_unverified",
    "owned_cdp_scope_profile_path_unverified", "owned_cdp_scope_network_not_ack",
    "owned_cdp_scope_local_state_changed", "owned_cdp_scope_snapshot_changed",
    "owned_cdp_scope_watermark_unverified", "owned_cdp_business_stream_unverified",
})


class PreloadedOwnedPageCdpObserver(OwnedPageCdpObserver):
    def __init__(self, host, session_id, config, *, start_navigation, normal_login_transport=False,
                 idle_account_interval=0.0, **options):
        if not callable(start_navigation):
            raise ValueError("owned_navigation_callback_required")
        if type(normal_login_transport) is not bool:
            raise ValueError("normal_login_transport_must_be_bool")
        if (type(idle_account_interval) not in (int, float) or not 0 <= idle_account_interval <= 15
                or not math.isfinite(idle_account_interval) or (not normal_login_transport and idle_account_interval != 0)):
            raise ValueError("owned_idle_account_interval_invalid")
        self._normal_login_transport = normal_login_transport
        self._idle_account_interval = float(idle_account_interval)
        self._idle_account_stamp, self._idle_account_skipped = None, 0
        self._delivery_stamp = None
        self._ever_account_bound = False
        self._initial_account_stamp = None
        self._start_navigation, self._navigation_requested = start_navigation, False
        self._account_bound = False
        self._renderer_stamp = None
        super().__init__(host, session_id, config, **options)

    @staticmethod
    def _route_kind(url):
        if type(url) is not str or len(url) > 2048 or any(ord(c) < 32 for c in url):
            return "other"
        # Built-in Douyin's official routes only. A saved/custom URL cannot
        # expand a same-page diagnostic socket to another authentication host.
        return reception_page_kind({"platform": "douyin", **PLATFORMS["douyin"]}, url)

    def _owned(self):
        try:
            if self._disposed or self.host._disposed or self.host._host_lock_failed:
                return None
            browser = self.host.browsers.get(self.sid)
            record = self.host.registry.get(self.sid)
            if (browser is None or browser._disposed or type(record) is not dict
                    or record.get("platform") != "douyin"):
                return None
            verified = record.get("identity_verified")
            if (verified is not True and not (self._normal_login_transport and verified is False)):
                return None
            if self._normal_login_transport and record.get("session_id") != self.sid:
                return None
            page, profile = browser.view.page(), browser.profile
            if page.profile() is not profile:
                return None
            binding = (record.get("shop_id", ""), record.get("user_id", ""))
            if any(type(v) is not str or (verified and not v.strip()) for v in binding):
                return None
            url = page.url().toString()
            parsed = urlsplit(url)
            blank = url in ("", "about:blank")
            workspace = (len(url) <= 2048 and not any(ord(c) < 32 for c in url)
                and parsed.scheme == "https" and parsed.hostname == "im.jinritemai.com"
                and parsed.port in (None, 443) and not parsed.username and not parsed.password
                and parsed.path.rstrip("/") == "/pc_seller_v2/main/workspace")
            login_transition = self._normal_login_transport and self._route_kind(url) in {"login", "merchant"}
            if not blank and not workspace and not login_transition:
                return None
            target_id = page.devToolsId()
            return (browser, page, profile, self.host._identity_epochs.get(self.sid, 0), binding,
                    url, owned_endpoint(self.config, page, target_id), target_id)
        except Exception:
            return None

    @staticmethod
    def _same(a, b):
        # The transport belongs to the same held page/profile/account binding.
        # Document/route readiness is separately checked for every business
        # batch; a load signal always retires that batch and rotates its lease.
        return (a is not None and b is not None and all(a[i] is b[i] for i in (0, 1, 2))
                and all(a[i] == b[i] for i in (4, 6, 7)))

    def _business_ready(self):
        return self._business_owned() is not None

    def _binding_verified(self):
        try:
            record = self.host.registry.get(self.sid)
            return (type(record) is dict and record.get("platform") == "douyin"
                    and record.get("identity_verified") is True
                    and all(type(record.get(k)) is str and record[k].strip() for k in ("shop_id", "user_id")))
        except Exception:
            return False

    def _business_owned(self):
        if self._normal_login_transport and not self._binding_verified():
            return None
        if self._normal_login_transport and (self._context is None or self._context["lease"] is None
                or self._context["core"].metadata()["network_enabled"] is not True):
            return None
        owned = self._owned()
        if owned is None or self._route_kind(owned[5]) != "chat_url":
            return None
        if self._normal_login_transport and not OwnedPageCdpObserver._same(owned, self._renderer_stamp):
            return None
        regular = OwnedPageCdpObserver._owned(self)
        if regular is not None:
            return regular
        if (owned is not None and owned[5] not in ("", "about:blank")
                and self.host.page_states.get(self.sid, ("", ""))[0] == "loading"
                and OwnedPageCdpObserver._same(owned, self._renderer_stamp)):
            return owned
        return None

    def metadata(self):
        return {**super().metadata(), "initial_navigation_requested": self._navigation_requested,
                "account_bound": self._account_bound, "renderer_ready_proven": self._renderer_stamp is not None,
                "normal_login_transport": self._normal_login_transport,
                "idle_account_interval_seconds": self._idle_account_interval,
                "idle_account_checks_skipped": self._idle_account_skipped}

    def _idle_account_check_due(self, owned):
        stamp, context = self._idle_account_stamp, self._context
        if (self._idle_account_interval <= 0 or not self._normal_login_transport or not self._account_bound
                or self._pending is not None or stamp is None or context is None
                or context is not stamp[0] or context["lease"] is not stamp[1]
                or self._document_epoch != stamp[2] or not self._current(context)
                or not OwnedPageCdpObserver._same(owned, stamp[3])
                or not OwnedPageCdpObserver._same(owned, self._business_owned())):
            return True
        protocol = context["core"].metadata()
        age = self.clock() - stamp[4]
        if (protocol["network_enabled"] is True and protocol["queued_frames"] == 0
                and math.isfinite(age) and 0 <= age < self._idle_account_interval):
            self._idle_account_skipped = min(1000000, self._idle_account_skipped + 1)
            return False
        return True

    def current_transport_scope(self):
        """Two call-local fresh proofs, then the actual core receipt watermark.

        No proof is cached or supplied by a caller. Account batch delivery and
        transport_watermark() retain their separate existing checks.
        """
        try:
            context = self._context
            if context is None:
                raise ValueError("owned_cdp_scope_context_missing")
            core, lease = context["core"], context["lease"]
            epochs = (self._owner_epoch, self._document_epoch)
            stamps = (self._renderer_stamp, self._delivery_stamp)
            before = self._scope_owned(context, core, lease, epochs, stamps)
            after = self._scope_owned(context, core, lease, epochs, stamps)
            if not OwnedPageCdpObserver._same(before[0], after[0]) or before[1:] != after[1:]:
                raise ValueError("owned_cdp_scope_snapshot_changed")
            owned = after[0]
            # Read only after the final registry/owned snapshot. Frames that
            # arrived during its IO must be included in a registration cut.
            watermark = core.delivery_watermark
            if (type(watermark) is not tuple or len(watermark) != 2 or watermark[0] is not lease
                    or type(watermark[1]) is not int or not 0 <= watermark[1] <= 2147483647):
                raise ValueError("owned_cdp_scope_watermark_unverified")
            if not self._scope_local_current(context, core, lease, epochs, stamps, owned):
                raise ValueError("owned_cdp_scope_local_state_changed")
            scope = OwnedIngressScope(platform="douyin", session_id=self.sid,
                shop_id=owned[4][0], operator_id=owned[4][1], document_epoch=lease.document_epoch,
                connection_epoch=lease.connection_epoch, page_url=owned[5],
                session_exists=True, identity_verified=True, owned_page=True)
            proof = scope, lease, watermark[1]
            try:
                self._remember_transport_proof(proof, context)
            except Exception:
                pass  # Private RAM bookkeeping cannot revoke a valid proof.
            return proof
        except Exception as exc:
            code = exc.args[0] if type(exc) is ValueError and len(exc.args) == 1 else None
            if type(code) is not str or code not in SCOPE_FAILURE_CODES:
                code = "owned_cdp_business_stream_unverified"
            raise ValueError(code) from None

    def _scope_local_current(self, context, core, lease, epochs, stamps, owned):
        """Local comparisons only; no registry, JS, socket or recursive guard."""
        valid = (not self._disposed and not self.host._disposed and not self.host._host_lock_failed
            and self._account_bound is True and self._context is context
            and context["core"] is core and context["lease"] is lease
            and core.lease is lease
            and type(lease) is CdpConnectionLease and type(lease.generation) is int and lease.generation >= 1
            and all(_identifier(value) for value in (lease.owner_epoch, lease.document_epoch, lease.connection_epoch))
            and (self._owner_epoch, self._document_epoch) == epochs
            and (lease.owner_epoch, lease.document_epoch) == epochs
            and core.page.owner_epoch == epochs[0] and core.page.document_epoch == epochs[1]
            and core.page.endpoint == owned[6] and core.page.devtools_id == owned[7]
            and self._renderer_stamp is stamps[0] and self._delivery_stamp is stamps[1]
            and self.host.browsers.get(self.sid) is owned[0] and not owned[0]._disposed
            and owned[0].profile is owned[2] and owned[0].view.page() is owned[1]
            and owned[1].profile() is owned[2] and owned[1].url().toString() == owned[5]
            and owned[1].devToolsId() == owned[7] and owned[0].current_route_kind == "chat_url"
            and type(owned[0].session) is dict and owned[0].session.get("session_id") == self.sid
            and owned[0].session.get("platform") == "douyin"
            and self.host.account_states.get(self.sid) == "verified"
            and self.host._identity_epochs.get(self.sid, 0) == owned[3]
            and (self.host.page_states.get(self.sid, ("", ""))[0] == "ready" or (
                self.host.page_states.get(self.sid, ("", ""))[0] == "loading"
                and OwnedPageCdpObserver._same(owned, stamps[0])))
            and OwnedPageCdpObserver._same(context["owned"], owned)
            and (not self._normal_login_transport or OwnedPageCdpObserver._same(owned, stamps[0]))
            and (stamps[1] is None or (type(stamps[1]) is tuple and len(stamps[1]) == 3
                and stamps[1][0] is context and stamps[1][1] is lease
                and OwnedPageCdpObserver._same(stamps[1][2], owned))))
        # A Qt accessor above can synchronously close/replace the held owner.
        # Finish with RAM comparisons, never another registry or recursive IO.
        return (valid and not self._disposed and not self.host._disposed and not self.host._host_lock_failed
            and self._account_bound is True and self._context is context
            and context["core"] is core and context["lease"] is lease and core.lease is lease
            and core.metadata()["network_enabled"] is True
            and (self._owner_epoch, self._document_epoch) == epochs
            and self._renderer_stamp is stamps[0] and self._delivery_stamp is stamps[1]
            and self.host.browsers.get(self.sid) is owned[0] and not owned[0]._disposed
            and owned[0].profile is owned[2] and self.host.account_states.get(self.sid) == "verified"
            and self.host._identity_epochs.get(self.sid, 0) == owned[3])

    def _scope_owned(self, context, core, lease, epochs, stamps):
        record = self.host.registry.get(self.sid)
        loading = self.host.page_states.get(self.sid, ("", ""))[0] == "loading"
        owned = OwnedPageCdpObserver._owned_from_record(self, record, allow_loading=loading)
        if (type(record) is not dict or record.get("session_id") != self.sid or owned is None
                or not all(_identifier(value) for value in owned[4])
                or self.host.account_states.get(self.sid) != "verified"
                or type(owned[0].session) is not dict or owned[0].session.get("session_id") != self.sid
                or owned[0].session.get("platform") != "douyin"
                or type(owned[3]) is not int or owned[3] < 0
                or (loading and not OwnedPageCdpObserver._same(owned, stamps[0]))):
            raise ValueError("owned_cdp_scope_owner_record_unverified")
        saved = record.get("profile_dir")
        current = owned[2].persistentStoragePath()
        if (type(saved) is not str or not saved or type(current) is not str or not current
                or (current != saved and Path(current).resolve() != Path(saved).resolve())):
            raise ValueError("owned_cdp_scope_profile_path_unverified")
        if core.metadata()["network_enabled"] is not True:
            raise ValueError("owned_cdp_scope_network_not_ack")
        if not self._scope_local_current(context, core, lease, epochs, stamps, owned):
            raise ValueError("owned_cdp_scope_local_state_changed")
        return owned, saved, current

    def _retire(self, reason):
        self._idle_account_stamp = None
        self._account_bound = False
        self._renderer_stamp = None
        self._initial_account_stamp = None
        super()._retire(reason)

    def _current(self, context):
        if not super()._current(context):
            return False
        if self._normal_login_transport and self._delivery_stamp is not None:
            held_context, lease, owned = self._delivery_stamp
            if (context is not held_context or context["lease"] is not lease
                    or not OwnedPageCdpObserver._same(owned, self._business_owned())):
                return False
        # Once a batch has an account-bound workspace stamp, a host identity
        # revocation also invalidates it inside reentrant observation slots.
        stamp = context["owned"]
        if self._account_bound or (stamp[5] not in ("", "about:blank") and self._business_ready()):
            return OwnedPageCdpObserver._same(stamp, self._business_owned())
        return True

    def _sync_transport_location(self, context, owned):
        if not self._normal_login_transport:
            return True
        if self._disposed or self._context is not context:
            return False
        if owned is None or not self._same(context["owned"], owned):
            self._failed(context, "OWNERSHIP_CHANGED")
            return False
        if context["owned"][5] != owned[5]:
            # SPA and redirect URL changes may precede or omit loadStarted.
            # Revoke the business lease before accepting any transition frame.
            self._document_changed()
        elif context["owned"][3] != owned[3]:
            self._failed(context, "OWNERSHIP_CHANGED")
            return False
        return self._context is context

    def _request_account(self, owned):
        if self._normal_login_transport:
            current = self._owned()
            if (not self._binding_verified() or current is None or self._route_kind(current[5]) != "chat_url"
                    or self._context is None or self._context["lease"] is None
                    or self._context["core"].metadata()["network_enabled"] is not True
                    or not OwnedPageCdpObserver._same(owned, current)):
                return
        previous, context = self._pending, self._context
        lease = context["lease"] if context is not None else None
        document_epoch = self._document_epoch
        super()._request_account(owned)
        if (self._normal_login_transport and not self._ever_account_bound and previous is None
                and self._pending is not None and self._pending[3] is context):
            pending = self._pending
            self._initial_account_stamp = (pending[0], context, lease, document_epoch, owned)
            if context is not None:
                context["core"].drain()
            self._pending = (*pending[:4], ())  # Never authenticate the initial waiting batch later.

    def _initial_account_current(self, pending):
        stamp, context = self._initial_account_stamp, self._context
        return (self._normal_login_transport and not self._ever_account_bound and not self._disposed
                and pending is not None and self._pending is pending and stamp is not None and context is not None
                and pending[0] is stamp[0] and pending[3] is context and stamp[1] is context
                and context["lease"] is not None and context["lease"] is stamp[2]
                and stamp[3] == self._document_epoch == context["lease"].document_epoch
                and context["core"].metadata()["network_enabled"] is True
                and OwnedPageCdpObserver._same(stamp[4], pending[1])
                and OwnedPageCdpObserver._same(pending[1], self._owned())
                and self._binding_verified() and self._route_kind(pending[1][5]) == "chat_url"
                and self._current(context))

    def _account_request_timeout(self, pending):
        return 30.0 if self._initial_account_current(pending) else super()._account_request_timeout(pending)

    def _discard_initial_wait(self, pending):
        if not self._initial_account_current(pending):
            return False
        self._context["core"].drain()
        self._pending, self._initial_account_stamp, self._renderer_stamp = None, None, None
        self._publish("WAITING_FOR_ACCOUNT")
        return True

    def _drain(self, context, frames):
        if not self._normal_login_transport:
            return super()._drain(context, frames)
        owned = self._business_owned()
        if owned is None:
            return
        prior = self._delivery_stamp
        self._delivery_stamp = (context, context["lease"], owned)
        try:
            return super()._drain(context, frames)
        finally:
            self._delivery_stamp = prior

    def _navigate(self, context):
        if self._current(context) and self._navigation_requested and not self._disposed:
            try:
                self._start_navigation()
            except Exception:
                self._failed(context, "INITIAL_NAVIGATION_FAILED")

    def _document_changed(self):
        self._idle_account_stamp = None
        self._pending = None
        self._initial_account_stamp = None
        self._account_bound = False
        self._renderer_stamp = None
        self._document_epoch = uuid.uuid4().hex
        context = self._context
        if context is None:
            return
        owned = self._owned()
        if not self._same(context["owned"], owned):
            self._failed(context, "OWNERSHIP_CHANGED")
            return
        if context["lease"] is None:
            self._failed(context, "NAVIGATION_BEFORE_NETWORK_READY")
            return
        # Protocol rebind cancels pending/queued frames, but no injected
        # transport exists there: the Qt socket remains the same exact target.
        context["core"].rebind(OwnedCdpPage(owned[6], owned[7], self._owner_epoch, self._document_epoch))
        context["owned"] = owned
        self._connected(context)
        if self._current(context):
            self._publish("DOCUMENT_LEASE_ROTATED")

    def tick(self):
        if self._disposed:
            return
        owned = self._owned()
        if owned is None:
            if self._context is not None or self._pending is not None:
                self._retire("OWNERSHIP_UNVERIFIED")
            return
        self._watch_load(owned[0].view)
        context = self._context
        if context is None:
            if self._attempts < 3 and self.clock() >= self._next_attempt:
                self._held = owned
                self._open(owned)
            return
        if not self._sync_transport_location(context, owned):
            return
        if not self._current(context):
            self._failed(context, "OWNERSHIP_CHANGED")
            return
        if context["lease"] is None and self.clock() - context["opened_at"] >= self.timeout:
            self._failed(context, "SOCKET_TIMEOUT")
            return
        if context["core"].expire_commands():
            self._failed(context, "COMMAND_TIMEOUT")
            return
        if self._business_ready():
            super().tick()
        elif self._route_kind(owned[5]) == "chat_url" and context["lease"] is not None:
            # Slow peripheral resources can keep Qt's load state pending while
            # the official app is already interactive. A fresh document-ready
            # and account proof can enable read-only observations only.
            if self._pending is not None:
                if self.clock() - self._pending[2] >= self._account_request_timeout(self._pending):
                    if not self._discard_initial_wait(self._pending):
                        self._retire("ACCOUNT_CHECK_TIMEOUT")
            else:
                self._request_account(owned)

    def _text(self, context, raw):
        if self._normal_login_transport and not self._sync_transport_location(context, self._owned()):
            return
        if self._business_ready():
            fresh = self._business_owned()
            if not self._same(context["owned"], fresh):
                self._failed(context, "OWNERSHIP_CHANGED")
                return
            if not self._account_bound:
                # The first post-load frame can precede the periodic account
                # poll. Its check needs the fresh workspace/identity stamp.
                context["owned"] = fresh
            super()._text(context, raw)
            return
        if not self._current(context) or context["lease"] is None:
            self._failed(context, "OWNERSHIP_CHANGED")
            return
        lease = context["lease"]
        reason = context["core"].receive(raw, generation=lease.generation, connection_epoch=lease.connection_epoch)
        context["core"].drain()  # Never attribute blank/loading/login traffic.
        if reason in {"COMMAND_ERROR", "COMMAND_TIMEOUT"}:
            self._failed(context, reason)
            return
        if context["core"].metadata()["network_enabled"] and not self._navigation_requested:
            self._navigation_requested = True
            QTimer.singleShot(0, lambda: self._navigate(context))
        if reason != "EVENT_IGNORED" and self._current(context):
            self._publish("TRANSPORT_READY_BEFORE_ACCOUNT" if context["core"].metadata()["network_enabled"]
                          else "NETWORK_ENABLING")

    def _account_received(self, token, raw):
        pending = self._pending
        if pending is None or pending[0] is not token or self._disposed:
            return
        if self._normal_login_transport:
            context, current = self._context, self._owned()
            if context is None or not self._sync_transport_location(context, current):
                return
            if self._pending is not pending:
                return  # Location rotation has revoked this old callback.
            if not self._binding_verified() or self._route_kind(current[5]) != "chat_url":
                self._pending, self._account_bound, self._renderer_stamp = None, False, None
                context["core"].drain()
                self._publish("WAITING_FOR_WORKSPACE")
                return
        timeout = self._account_request_timeout(pending)
        current = self._owned()
        if self._pending is not pending or self._disposed:
            return
        expired = self.clock() - pending[2] >= timeout
        if expired and self._discard_initial_wait(pending):
            return
        if self._pending is not pending or self._disposed:
            return
        if expired:
            # The initial-wait predicate may re-read local ownership. Its
            # failure must not let an earlier owner snapshot label a change
            # as a recoverable timeout.
            current = self._owned()
            if self._pending is not pending or self._disposed:
                return
        context = self._context
        if (context is not pending[3] or not OwnedPageCdpObserver._same(pending[1], current)
                or context is not None and not self._same(context["owned"], current)):
            self._prepare_owner_comparison(context, "BOOTSTRAP_ACCOUNT_COMPARE", "STALE_ACCOUNT_CHECK", pending[1], current,
                context_same=context is pending[3], token_current=True)
            self._retire("STALE_ACCOUNT_CHECK")
            return
        if expired:
            # Keep the ordinary deadline and discard this batch. Only pure
            # expiry of the same held account/context may be recovered later.
            self._retire("ACCOUNT_CHECK_TIMEOUT")
            return
        verified = type(raw) is dict and raw.get("account_identity_verified") is True
        matched = type(raw) is dict and raw.get("binding_matches") is True
        if (verified and not matched) or (self._account_bound and not verified):
            self._retire("ACCOUNT_UNVERIFIED")
            return
        if self._normal_login_transport and (type(raw) is not dict or raw.get("document_ready") is not True):
            self._renderer_stamp = None
            self._pending = None
            if self._account_bound:
                self._retire("DOCUMENT_READINESS_LOST")
            else:
                self._publish("WAITING_FOR_DOCUMENT_AND_ACCOUNT")
            return
        if self.host.page_states.get(self.sid, ("", ""))[0] == "loading" and (
                type(raw) is not dict or raw.get("document_ready") is not True):
            self._renderer_stamp = None
            self._pending = None
            if self._account_bound:
                self._retire("DOCUMENT_READINESS_LOST")
            else:
                self._publish("WAITING_FOR_DOCUMENT_AND_ACCOUNT")
            return
        if verified and matched and raw.get("document_ready") is True:
            self._renderer_stamp = current
        if not self._business_ready():
            self._pending = None
            self._publish("WAITING_FOR_DOCUMENT_AND_ACCOUNT")
            return
        if not self._account_bound and not verified:
            # Page load completion can precede the platform's account store.
            # Discard this batch and wait; it cannot authenticate any traffic.
            self._pending = None
            self._publish("WAITING_FOR_ACCOUNT")
            return
        if verified and matched:
            self._account_bound = True
        if self._context is pending[3] and self._context is not None:
            self._context["owned"] = pending[1]
        super()._account_received(token, raw)
        if self._account_bound:
            self._ever_account_bound = True
            self._initial_account_stamp = None
            context, current = self._context, self._business_owned()
            if (self._idle_account_interval > 0 and context is pending[3] and context is not None
                    and context["lease"] is not None and self._current(context)
                    and OwnedPageCdpObserver._same(pending[1], current)):
                self._idle_account_stamp = (context, context["lease"], self._document_epoch, current, self.clock())
