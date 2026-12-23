"""Optional owned-page CDP transport for the existing store reply pipeline.

Construction opens no page/socket and arms no reply. By default the browser's
login navigation is released by its observer after Network.enable ACK. Explicit
preload_transport=False keeps normal browser navigation and attaches only once
the host has verified this exact account and official ready workspace.
Only that observer's account-bound lease and actual core watermark can attach
the private V4 source. This module does not configure global debugging flags.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import time

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtNetwork import QAbstractSocket
from PyQt6.QtWebSockets import QWebSocket

from core.reception_debugging import OwnedDebuggingConfig
from core.reception_cdp_ingress import CdpConnectionLease, CdpTransportEnvelope
from core.reception_ingress import OwnedIngressScope, _scope_reason
from ui.platform_browser import PlatformBrowser
from ui.reception_cdp_bootstrap import PreloadedOwnedPageCdpObserver, SCOPE_FAILURE_CODES
from ui.reception_cdp_ingress import project_context_retire
from ui.reception_store_cdp_source import OwnedStoreCdpSource, _integer


_SCOPE_FAILURE_PROJECTION = {
    code: code.removeprefix("owned_cdp_scope_").upper() for code in SCOPE_FAILURE_CODES
    if code != "owned_cdp_business_stream_unverified"
}
_SCOPE_FAILURE_PROJECTION["owned_cdp_business_stream_unverified"] = "OBSERVER_SCOPE_UNVERIFIED"
_RETIRE_PROOF_LIMIT = 8


def preloaded_browser_class(base):
    """Keep PlatformBrowser's saved profile/login route; defer only Douyin."""
    class PreloadedBrowser(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._initial_open_released = False

        def open(self):
            if self.session.get("platform") != "douyin":
                return super().open()
            if not self._disposed and not self._initial_open_released and self.view.url().isEmpty():
                self.view.load(QUrl("about:blank"))

        def release_initial_open(self):
            if self._disposed or self._initial_open_released or self.session.get("platform") != "douyin":
                return False
            # A user navigation is never replaced by a late bootstrap ACK.
            if self.view.url().toString() not in {"", "about:blank"}:
                self._initial_open_released = True
                return False
            self._initial_open_released = True
            self.view.load(QUrl(self._initial_url))
            return True

    return PreloadedBrowser


PreloadedPlatformBrowser = preloaded_browser_class(PlatformBrowser)


@dataclass(repr=False)
class _Transport:
    browser: object
    page: object
    profile: object
    observer: object
    started: bool = False
    sockets: list = field(default_factory=list)


class OwnedStoreCdpTransportManager(OwnedStoreCdpSource):
    """One passive observer per exact page, with a default-off V4 business actor.

    Installation requires an unused host browser factory. Tests may inject fake
    browsers/observers; production uses the exact preloaded observer. Dispose is
    asynchronous: False means a source cleanup ACK is still pending; True means
    cleanup is done (possibly unconfirmed) and the host may destroy its page.
    """
    def __init__(self, host, config, *, browser_class=None, observer_factory=None,
                 observer_options=None, preload_transport=True, autostart=False,
                 clock=time.monotonic, **source_options):
        if type(preload_transport) is not bool:
            raise ValueError("owned_cdp_preload_flag_must_be_bool")
        if type(config) is not OwnedDebuggingConfig:
            raise ValueError("owned_cdp_configuration_required")
        if getattr(host, "browsers", None) != {} or getattr(host, "browser_factory", None) is not None:
            raise ValueError("owned_cdp_unused_browser_factory_required")
        if type(observer_options) not in (dict, type(None)):
            raise ValueError("owned_cdp_observer_options_invalid")
        options = dict(observer_options or {})
        if set(options) - {"socket_factory", "timeout"}:
            raise ValueError("owned_cdp_observer_options_invalid")
        super().__init__(host, autostart=False, clock=clock, **source_options)
        self.config, self.preload_transport = config, preload_transport
        self._browser_class = browser_class or (PreloadedPlatformBrowser if preload_transport else PlatformBrowser)
        self._observer_factory = observer_factory or PreloadedOwnedPageCdpObserver
        self._observer_options = options
        self._transports, self._syncing, self._blocked = {}, set(), set()
        self._closing = self._scanning = self._disposing = False
        self._cleanup = {}
        self._released_sessions, self._session_releases, self._releasing_sessions = set(), {}, set()
        self._retired_transports = {}
        self._ownership_diagnostics = {}
        self._proof_contexts = {}
        self._factory = self._create_browser
        host.browser_factory = self._factory
        self.cleanup_timer = QTimer(self._signals)
        self.cleanup_timer.setInterval(100)
        self.cleanup_timer.timeout.connect(self._cleanup_tick)
        if autostart:
            self.start_preflight()

    def _create_browser(self, session, parent=None):
        self._thread()
        if self._closing or self._disposed or session.get("session_id") in self._released_sessions:
            raise RuntimeError("owned_cdp_transport_closed")
        platform = session.get("platform")
        browser_class = self._browser_class
        # 白名单平台切 WebView2 内核（对齐 OneDesk）：登录二维码依赖 WebGL，
        # QtWebEngine 在 --disable-gpu 下无法渲染，WebView2（Edge Chromium）同源
        # 能出码。白名单判定统一走 ui.webview2_browser.webview2_browser_class_for
        # （与 native_reception.open_session 的生产注入点同源）；小红书是外部
        # 客户端 CDP 托管（EvaEndpoint，无 .view），本就不过此 factory。
        from ui.webview2_browser import webview2_browser_class_for
        webview2_class = webview2_browser_class_for(session)
        if webview2_class is not None:
            browser_class = webview2_class
        browser = browser_class(session, parent)
        # CDP observer 只托管 douyin（其余平台走 OwnedNativeStoreSource 的
        # runJavaScript 读者，不过此 transport）；douyin 无论内核都注册。
        if platform == "douyin":
            try:
                self._register(session["session_id"], browser)
            except Exception:
                browser.dispose()
                raise
        return browser

    def _register(self, sid, browser):
        if sid in self._released_sessions:
            raise ValueError("owned_cdp_session_released")
        if len(self._transports) >= 16 and sid not in self._transports:
            raise ValueError("owned_cdp_transport_limit")
        retained = self._retired_transports.get(sid, [])
        old = self._transports.get(sid)
        if old is not None:
            retained.append(old)
        self._retired_transports[sid] = [item for item in retained if not self._observer_released(item)]
        page, profile = browser.view.page(), browser.profile
        sockets = []
        socket_factory = self._observer_options.get("socket_factory") or (
            lambda origin, parent: QWebSocket(origin=origin, parent=parent))

        def tracked_socket(origin, parent):
            socket = socket_factory(origin, parent)
            sockets[:] = [state for state in sockets if state["closed"] is not True]
            state = {"socket": socket, "closed": False}
            sockets.append(state)
            # Close is asynchronous for a real QWebSocket. Core revocation alone
            # is not proof that its owned network resource has been released.
            socket.disconnected.connect(lambda state=state: state.update(closed=True))
            socket.destroyed.connect(lambda *_args, state=state: state.update(closed=True))
            return socket

        options = {**self._observer_options, "socket_factory": tracked_socket}
        observer = self._observer_factory(self.host, sid, self.config,
            start_navigation=browser.release_initial_open if self.preload_transport else lambda: None,
            normal_login_transport=True,
            idle_account_interval=0.0 if self.preload_transport else 5.0,
            autostart=False, clock=self.clock, **options)
        item = _Transport(browser, page, profile, observer, sockets=sockets)
        self._transports[sid] = item
        observer.status_changed.connect(lambda *_: self._sync_transport(sid, item))
        observer.parsed_frame.connect(lambda frame, observation, scope: self._frame(sid, item, frame, observation, scope))
        # NativeUI stores/binds/opens the returned browser before this turn.
        QTimer.singleShot(0, lambda: self._tick_transport(sid, item))

    def _physical_owned(self, sid, item):
        try:
            record, browser = self.host.registry.get(sid), item.browser
            return (not self._closing and not self._disposed and not self.host._disposed
                and sid not in self._released_sessions
                and not self.host._host_lock_failed and self.host._host_lock.isLocked() is True
                and self._transports.get(sid) is item and self.host.browsers.get(sid) is browser
                and not browser._disposed and type(record) is dict and record.get("session_id") == sid
                and record.get("platform") == "douyin" and type(browser.session) is dict
                and browser.session.get("session_id") == sid and browser.session.get("platform") == "douyin"
                and browser.view.page() is item.page and browser.profile is item.profile
                and item.page.profile() is item.profile
                and bool(item.profile.persistentStoragePath())
                and Path(item.profile.persistentStoragePath()).resolve() == Path(record["profile_dir"]).resolve())
        except Exception:
            return False

    def _proof(self, sid, item):
        if not self._physical_owned(sid, item):
            self._scope_result(sid, "PHYSICAL_OWNER_UNVERIFIED")
            return None
        if not item.started:
            self._scope_result(sid, "TRANSPORT_NOT_STARTED")
            return None
        try:
            value = item.observer.current_transport_scope()
            if type(value) is tuple and len(value) == 3:
                self._scope_result(sid, "NONE")
                return value
            self._scope_result(sid, "PROOF_SHAPE_INVALID")
        except Exception as exc:
            code = exc.args[0] if type(exc) is ValueError and len(exc.args) == 1 else None
            reason = _SCOPE_FAILURE_PROJECTION.get(code, "OBSERVER_UNKNOWN_ERROR") if type(code) is str else "OBSERVER_UNKNOWN_ERROR"
            self._scope_result(sid, reason)
        return None

    def _scope_result(self, sid, reason):
        # Fixed codes only. These observations never authorize an owned scope.
        state = self._ownership_diagnostics.setdefault(sid, {"last_scope_failure": "NONE",
            "last_proof_result": "NONE", "first_retire": [], "last_retire": None,
            "last_active_retire": None, "retire_dropped": 0})
        state["last_proof_result"] = reason
        if reason != "NONE":
            state["last_scope_failure"] = reason

    def _record_transport_retirement(self, sid, ctx, proof, *, owned_evaluated, owned,
                                     owned_equal, scope_equal, lease_equal, observer_context_retire=None):
        """Freeze comparisons of already-read values; no new ownership IO."""
        state = self._ownership_diagnostics.setdefault(sid, {"last_scope_failure": "NONE",
            "last_proof_result": "NONE", "first_retire": [], "last_retire": None,
            "last_active_retire": None, "retire_dropped": 0})
        run = ctx.run
        row = {"reason": "TRANSPORT_REPLACED", "proof_present": proof is not None,
            "run_present": run is not None, "run_active": bool(run and run.active),
            "run_acknowledged": bool(run and run.acknowledged),
            "proof_failure": state["last_proof_result"] if proof is None else "NONE",
            "owned_evaluated": owned_evaluated, "owned_present": owned is not None if owned_evaluated else None,
            "owned_equal": owned_equal, "browser_same": None, "page_same": None, "profile_same": None,
            "identity_epoch_same": None, "controller_epoch_same": None, "binding_same": None, "url_same": None,
            "scope_equal": scope_equal, "scope_binding_same": None, "scope_document_epoch_same": None,
            "scope_connection_epoch_same": None, "scope_url_same": None,
            "lease_equal": lease_equal, "lease_object_same": None, "lease_generation_same": None,
            "lease_owner_epoch_same": None, "lease_document_epoch_same": None, "lease_connection_epoch_same": None,
            "watermark_valid": None, "watermark_nonregressing": None, "observer_context_retire": None}
        if row["proof_failure"] == "CONTEXT_MISSING":
            # The observer has already cleared this context. Freeze its local
            # cause before later reconnect/status events obscure that boundary.
            try:
                if observer_context_retire is not None:
                    row["observer_context_retire"] = project_context_retire(observer_context_retire)
                else:
                    item = self._transports.get(sid)
                    getter = getattr(getattr(item, "observer", None), "last_context_retire", None)
                    if callable(getter):
                        row["observer_context_retire"] = project_context_retire(getter())
            except Exception:
                pass
        if owned_evaluated:
            if type(owned) is tuple and len(owned) == 8 and type(ctx.owned) is tuple and len(ctx.owned) == 8:
                row.update(browser_same=ctx.owned[0] is owned[0], page_same=ctx.owned[1] is owned[1],
                    profile_same=ctx.owned[2] is owned[2], identity_epoch_same=ctx.owned[3] == owned[3],
                    controller_epoch_same=ctx.owned[4] == owned[4], binding_same=ctx.owned[5:7] == owned[5:7],
                    url_same=ctx.owned[7] == owned[7])
        if type(proof) is tuple and len(proof) == 3:
            scope, lease, sequence = proof
            if type(scope) is OwnedIngressScope and type(ctx.transport_scope) is OwnedIngressScope:
                held = ctx.transport_scope
                row.update(scope_binding_same=(scope.shop_id, scope.operator_id) == (held.shop_id, held.operator_id),
                    scope_document_epoch_same=scope.document_epoch == held.document_epoch,
                    scope_connection_epoch_same=scope.connection_epoch == held.connection_epoch,
                    scope_url_same=scope.page_url == held.page_url)
            if type(lease) is CdpConnectionLease and type(ctx.lease) is CdpConnectionLease:
                row.update(lease_object_same=lease is ctx.lease, lease_generation_same=lease.generation == ctx.lease.generation,
                    lease_owner_epoch_same=lease.owner_epoch == ctx.lease.owner_epoch,
                    lease_document_epoch_same=lease.document_epoch == ctx.lease.document_epoch,
                    lease_connection_epoch_same=lease.connection_epoch == ctx.lease.connection_epoch)
            row["watermark_valid"] = type(sequence) is int and 0 <= sequence <= 2147483647
            if row["watermark_valid"] and type(ctx.last_sequence) is int and 0 <= ctx.last_sequence <= 2147483647:
                row["watermark_nonregressing"] = sequence >= ctx.last_sequence
        state["last_retire"] = row
        if row["run_active"]:
            state["last_active_retire"] = row
        if len(state["first_retire"]) < _RETIRE_PROOF_LIMIT:
            state["first_retire"].append(row)
        else:
            state["retire_dropped"] = min(1000000000, state["retire_dropped"] + 1)

    def _ownership_metadata(self, sid):
        state = self._ownership_diagnostics.get(sid, {})
        last = state.get("last_retire")
        active = state.get("last_active_retire")
        def snapshot(row):
            if row is None:
                return None
            return {**row, "observer_context_retire": project_context_retire(row.get("observer_context_retire"))}
        return {"schema_version": 1, "values_redacted": True, "can_schedule": False,
            "last_scope_failure": state.get("last_scope_failure", "NONE"),
            "last_proof_result": state.get("last_proof_result", "NONE"), "retire_limit": _RETIRE_PROOF_LIMIT,
            "retire_dropped": state.get("retire_dropped", 0),
            "first_retire": [snapshot(row) for row in state.get("first_retire", ())],
            "last_retire": snapshot(last), "last_active_retire": snapshot(active)}

    def _valid(self, sid, ctx):
        try:
            if self._closing or self._disposed or sid in self._released_sessions or self._contexts.get(sid) is not ctx:
                return False
            item = self._transports.get(sid)
            if item is None:
                return False
            held_owned, held_scope, held_lease = ctx.owned, ctx.transport_scope, ctx.lease
            held_run, held_generation = getattr(ctx, "run", None), getattr(ctx, "generation", None)
            # Finish the source's fresh ownership IO before asking the exact
            # observer for its account-bound scope and actual core receive HWM.
            # Its single proof replaces the parent's separate watermark read.
            owned = self._owned(sid)
            if not self._same(held_owned, owned):
                return False
            proof = self._proof(sid, item)
            if type(proof) is not tuple or len(proof) != 3:
                self._freeze_active_proof_failure(sid, item, ctx, held_run, held_generation,
                    held_owned, held_scope, held_lease, owned)
                return False
            scope, lease, sequence = proof
            valid = (type(scope) is OwnedIngressScope and _scope_reason(scope) is None
                and scope == held_scope and self._same_lease(lease, held_lease)
                and _integer(sequence) and _integer(ctx.last_sequence) and sequence >= ctx.last_sequence
                and not self._closing and not self._disposed and self._contexts.get(sid) is ctx
                and self._transports.get(sid) is item and item.started
                and ctx.owned is held_owned and ctx.transport_scope is held_scope and ctx.lease is held_lease)
            if valid:
                self._remember_proof_context(sid, item, ctx, held_run, held_generation,
                    held_owned, held_scope, held_lease, proof)
            return valid
        except Exception:
            return False

    def _remember_proof_context(self, sid, item, ctx, run, generation, owned, scope, lease, proof):
        """Keep an opaque issued-context association, never a cached proof."""
        try:
            getter = getattr(item.observer, "_transport_scope_token", None)
            stamp = getter(proof) if callable(getter) else None
            if (type(stamp) is not tuple or len(stamp) != 2 or type(stamp[0]) is not object
                    or type(stamp[1]) is not int or not 0 <= stamp[1] < 1000000000
                    or self._contexts.get(sid) is not ctx or self._transports.get(sid) is not item
                    or ctx.run is not run or run is None or run.active is not True
                    or ctx.generation != generation or ctx.owned is not owned
                    or ctx.transport_scope is not scope or ctx.lease is not lease):
                return
            records = getattr(self, "_proof_contexts", None)
            if type(records) is not dict:
                self._proof_contexts = records = {}
            if sid not in records and len(records) >= 32:
                stale = next((key for key, value in records.items() if self._contexts.get(key) is not value[1]), None)
                if stale is None:
                    return
                records.pop(stale, None)
            records[sid] = (item, ctx, run, generation, owned, scope, lease, stamp[0], stamp[1])
        except Exception:
            pass  # Tracking failure must not change a successful fresh proof.

    def _freeze_active_proof_failure(self, sid, item, ctx, run, generation, owned, scope, lease, fresh_owned):
        """Freeze only a same-context cause before the source revokes its run."""
        try:
            binding = getattr(self, "_proof_contexts", {}).get(sid)
            if (type(binding) is not tuple or len(binding) != 9
                    or any(binding[i] is not value for i, value in ((0, item), (1, ctx), (2, run),
                        (4, owned), (5, scope), (6, lease)))
                    or type(generation) is not int or binding[3] != generation or ctx.generation != generation
                    or self._closing or self._disposed or sid in self._released_sessions
                    or self._contexts.get(sid) is not ctx or self._transports.get(sid) is not item or not item.started
                    or ctx.run is not run or run is None or run.active is not True or run.acknowledged is not True
                    or ctx.ready is not True or ctx.stopping or ctx.owned is not owned
                    or ctx.transport_scope is not scope or ctx.lease is not lease or not self._same(owned, fresh_owned)
                    or type(scope) is not OwnedIngressScope or scope.platform != "douyin" or scope.session_id != sid
                    or (scope.shop_id, scope.operator_id, scope.page_url) != (owned[5], owned[6], owned[7])
                    or self.host.account_states.get(sid) != "verified"
                    or self.host._identity_epochs.get(sid, 0) != owned[3]
                    or self.controller._epochs.get(sid, 0) != owned[4]
                    or self._ownership_diagnostics.get(sid, {}).get("last_proof_result") != "CONTEXT_MISSING"):
                return
            getter = getattr(item.observer, "_retirement_for_transport", None)
            cause = project_context_retire(getter(lease, binding[7], binding[8])) if callable(getter) else None
            if (cause is None or cause["retire_sequence"] != binding[8] + 1
                    or self._closing or self._disposed or sid in self._released_sessions or not item.started
                    or self._contexts.get(sid) is not ctx or self._transports.get(sid) is not item
                    or ctx.run is not run or run.active is not True or run.acknowledged is not True
                    or ctx.ready is not True or ctx.stopping
                    or ctx.generation != generation or ctx.owned is not owned
                    or ctx.transport_scope is not scope or ctx.lease is not lease
                    or self.host.account_states.get(sid) != "verified"
                    or self.host._identity_epochs.get(sid, 0) != owned[3]
                    or self.controller._epochs.get(sid, 0) != owned[4]
                    or self._ownership_diagnostics.get(sid, {}).get("last_proof_result") != "CONTEXT_MISSING"):
                return
            self._record_transport_retirement(sid, ctx, None, owned_evaluated=True, owned=fresh_owned,
                owned_equal=True, scope_equal=None, lease_equal=None, observer_context_retire=cause)
        except Exception:
            pass  # Unknown/mismatched contexts remain stopped without a cause.

    def attach_transport(self, *args, **kwargs):
        """External callers cannot supply a transport/account proof."""
        return False

    def accept_frame(self, *args, **kwargs):
        return False

    def start(self, sid, run_token):
        if self._closing or sid in self._blocked or sid in self._released_sessions:
            return False
        # A new explicit run needs its own eventual cleanup result.
        self._cleanup.pop(sid, None)
        return super().start(sid, run_token)

    def _sync_transport(self, sid, item):
        if (self._closing or self._disposed or sid in self._released_sessions
                or self._transports.get(sid) is not item or sid in self._syncing):
            return
        self._syncing.add(sid)
        try:
            proof, ctx = self._proof(sid, item), self._contexts.get(sid)
            owned, owned_evaluated = None, False
            scope_equal = proof[0] == ctx.transport_scope if proof and ctx else None
            lease_equal = self._same_lease(proof[1], ctx.lease) if proof and ctx and scope_equal else None
            if proof and ctx and scope_equal and lease_equal:
                owned, owned_evaluated = self._owned(sid), True
            owned_equal = self._same(ctx.owned, owned) if owned_evaluated else None
            unchanged = bool(proof and ctx and scope_equal and lease_equal and owned_equal)
            if ctx is not None and not unchanged:
                self._record_transport_retirement(sid, ctx, proof, owned_evaluated=owned_evaluated,
                    owned=owned, owned_equal=owned_equal, scope_equal=scope_equal, lease_equal=lease_equal)
                self._retire(sid, ctx, "TRANSPORT_REPLACED")
            if not proof or unchanged or sid in self._blocked:
                return
            if ctx is not None and (ctx.run is not None or ctx.request is not None or ctx.stopping):
                return
            scope, lease, sequence = proof
            super().attach_transport(sid, scope, lease, current_sequence=sequence, network_enabled=True,
                                     watermark_provider=item.observer.transport_watermark)
        finally:
            self._syncing.discard(sid)

    def _frame(self, sid, item, frame, observation, scope):
        self._sync_transport(sid, item)
        proof = self._proof(sid, item)
        if proof and type(frame) is CdpTransportEnvelope and scope == proof[0] and self._same_lease(frame.lease, proof[1]):
            return super().accept_frame(frame, observation, scope)
        return False

    def _tick_transport(self, sid, item):
        if self._physical_owned(sid, item):
            if not self.preload_transport and not item.started:
                # The normal PlatformBrowser owns all initial navigation. A new
                # page (including a promoted popup) must earn its own first
                # attachment; saved identity or a chat URL alone is insufficient.
                owned = self._owned(sid)
                if owned is None or any(owned[i] is not value for i, value in enumerate((item.browser, item.page, item.profile))):
                    return
            item.started = True
            item.observer.tick()
            self._sync_transport(sid, item)

    def tick(self):
        self._thread()
        if self._closing or self._disposed or self._scanning:
            return
        self._scanning = True
        try:
            for sid, item in tuple(self._transports.items()):
                if sid in self._released_sessions:
                    continue
                if not self._physical_owned(sid, item):
                    ctx = self._contexts.get(sid)
                    if ctx is not None:
                        self._retire(sid, ctx, "OWNED_PAGE_CHANGED")
                    item.observer.dispose()
                    # A popup promotion keeps the browser but replaces its page.
                    browser = self.host.browsers.get(sid)
                    if (browser is item.browser and not browser._disposed and not self.host._disposed
                            and (browser.view.page() is not item.page or browser.profile is not item.profile)):
                        self._register(sid, browser)
                    continue
                self._tick_transport(sid, item)
            super().tick()
            self._cleanup_tick()
        finally:
            self._scanning = False

    def _received(self, sid, ctx, token, action, raw):
        matching = self._contexts.get(sid) is ctx and ctx.request is token
        super()._received(sid, ctx, token, action, raw)
        if matching and action == "stop":
            confirmed = ctx.run is None and not ctx.stopping
            if confirmed:
                self._cleanup[sid] = {"done": True, "confirmed": True}
            elif ctx.request is None:
                self._blocked.add(sid)
                self._cleanup[sid] = {"done": True, "confirmed": False}
            item = self._transports.get(sid)
            if item and not self._closing:
                self._sync_transport(sid, item)
        if self._closing:
            self._cleanup_tick()

    def _cleanup_tick(self):
        for sid, ctx in tuple(self._contexts.items()):
            if ctx.stopping and (ctx.request is None or self.clock() - ctx.request_at >= self.timeout):
                if self._cleanup.get(sid, {}).get("done"):
                    continue
                ctx.request = None
                self._blocked.add(sid)
                self._cleanup[sid] = {"done": True, "confirmed": False}
                self._publish(sid, "ERROR", "CLEANUP_UNCONFIRMED")
                self.cleanup_finished.emit(sid)
        if self._closing and all(self._cleanup.get(sid, {}).get("done") is True for sid in self._contexts):
            self.cleanup_timer.stop()

    def metadata(self, sid):
        result = super().metadata(sid)
        item = self._transports.get(sid)
        state = item.observer.metadata() if item else {}
        result.update(transport_present=item is not None,
            preload_transport=self.preload_transport,
            transport_started=bool(item and item.started),
            network_enabled=type(state.get("protocol")) is dict and state["protocol"].get("network_enabled") is True,
            account_bound=state.get("account_bound") is True,
            cleanup_done=self._cleanup.get(sid, {}).get("done", False),
            cleanup_confirmed=self._cleanup.get(sid, {}).get("confirmed", False),
            session_release_requested=sid in self._released_sessions,
            session_released=self._session_releases.get(sid, {}).get("confirmed", False),
            release_pending=sid in self._released_sessions and self._session_releases.get(sid, {}).get("confirmed") is not True,
            release_confirmed=self._session_releases.get(sid, {}).get("confirmed", False),
            ownership_diagnostics=self._ownership_metadata(sid))
        return result

    @staticmethod
    def _socket_released(state):
        if state.get("closed") is True:
            return True
        socket = state.get("socket")
        try:
            from PyQt6 import sip
            if sip.isdeleted(socket):
                return True
            current = getattr(socket, "state", None)
            return callable(current) and current() == QAbstractSocket.SocketState.UnconnectedState
        except Exception:
            return False

    def _observer_released(self, item):
        try:
            state = item.observer.metadata()
            if (type(state) is not dict or state.get("disposed") is not True
                    or state.get("account_check_pending") is not False
                    or any(not self._socket_released(socket) for socket in item.sockets)):
                return False
            protocol = state.get("protocol")
            if type(protocol) is not dict:
                return False
            if not protocol:
                return not item.sockets and type(state.get("attempts")) is int and state["attempts"] == 0
            return (protocol.get("connected") is False and protocol.get("network_enabled") is False
                    and all(type(protocol.get(key)) is int and protocol[key] == 0
                            for key in ("pending_commands", "queued_frames")))
        except Exception:
            return False

    def release_session(self, sid):
        """Revoke one session permanently, waiting for confirmed local cleanup.

        False keeps the browser/profile owned for another call. A source stop
        timeout remains unconfirmed and can never become successful merely by
        waiting longer. Other sessions, their observers and the shared binary
        decoder keep running. Released UUIDs remain tombstoned so old Qt/JS
        signals cannot register, rebind or restart the deleted shop.
        """
        self._thread()
        if type(sid) is not str or not 0 < len(sid) <= 256:
            return False
        if sid in self._releasing_sessions:
            return False
        self._released_sessions.add(sid)  # revoke before any synchronous signal
        state = self._session_releases.setdefault(sid, {"confirmed": False, "had_run": False,
                                                        "observer_error": False})
        if state["confirmed"] is True:
            return True
        self._releasing_sessions.add(sid)
        try:
            ctx, item = self._contexts.get(sid), self._transports.get(sid)
            observers = [*self._retired_transports.get(sid, ())]
            if item is not None:
                observers.append(item)
            if ctx is not None:
                state["had_run"] = state["had_run"] or ctx.run is not None or ctx.stopping
                # Dynamic dispatch is deliberate: the binary subclass releases
                # its pending frames before the original source revokes its run.
                self._retire(sid, ctx, "SESSION_RELEASED")
            for transport in observers:
                try:
                    transport.observer.dispose()
                except Exception:
                    state["observer_error"] = True
            self._cleanup_tick()
            ctx = self._contexts.get(sid)
            clean_source = (ctx is None or ctx.run is None and ctx.request is None and not ctx.stopping)
            if state["had_run"] and self._cleanup.get(sid, {}).get("confirmed") is not True:
                clean_source = False
            binary_cleanup = getattr(self, "_binary_cleanup", None)
            if (state["had_run"] and isinstance(binary_cleanup, dict)
                    and binary_cleanup.get(sid, {}).get("confirmed") is not True):
                clean_source = False
            pending = getattr(self, "_binary_pending", {})
            if any(getattr(candidate, "sid", None) == sid for candidate in pending.values()):
                clean_source = False
            if (not clean_source or state["observer_error"]
                    or any(not self._observer_released(transport) for transport in observers)):
                return False
            state["confirmed"] = True
            self._contexts.pop(sid, None)
            self._transports.pop(sid, None)
            self._retired_transports.pop(sid, None)
            self._cleanup[sid] = {"done": True, "confirmed": True}
            self._publish(sid, "STOPPED", "SESSION_RELEASED")
            self.cleanup_finished.emit(sid)
            return True
        finally:
            self._releasing_sessions.discard(sid)

    def dispose(self):
        self._thread()
        if self._disposing:
            return False
        if not self._closing:
            self._closing = self._disposing = True  # Reject synchronous callback reentry.
            try:
                super().dispose()
                for sid, ctx in tuple(self._contexts.items()):
                    self._cleanup.setdefault(sid, {"done": ctx.run is None, "confirmed": ctx.run is None})
                for item in tuple(self._transports.values()):
                    item.observer.dispose()
                if self.host.browser_factory is self._factory:
                    self.host.browser_factory = None
            finally:
                self._disposing = False
        self._cleanup_tick()
        done = all(self._cleanup.get(sid, {}).get("done") is True for sid in self._contexts)
        if not done:
            self.cleanup_timer.start()
        return done
