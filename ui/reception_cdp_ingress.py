"""Account checked, exact owned-page CDP input. No reply or persistence hook.

Qt owns the asynchronous socket. The protocol core never enumerates targets,
and this adapter only emits observations after another current account check.
Wire receipt is not evidence of business freshness, role or message ownership.
"""
from __future__ import annotations

import json
import math
import time
import uuid
from urllib.parse import urlsplit

from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtWebSockets import QWebSocket

from core.reception_cdp_ingress import (MAX_FRAME_BYTES, MAX_WIRE_BYTES, CdpTransportEnvelope,
    OwnedCdpPage, OwnedPageCdpIngress)
from core.reception_ingress import OwnedIngressScope, normalize_douyin_ingress


CONTEXT_RETIRE_REASONS = frozenset({
    "ACCOUNT_CHECK_FAILED", "ACCOUNT_CHECK_TIMEOUT", "ACCOUNT_UNVERIFIED", "CDP_BINARY_UNEXPECTED",
    "COMMAND_ERROR", "COMMAND_SEND_FAILED", "COMMAND_TIMEOUT", "DISPOSED", "DOCUMENT_CHANGED",
    "DOCUMENT_READINESS_LOST", "INITIAL_NAVIGATION_FAILED", "NAVIGATION_BEFORE_NETWORK_READY",
    "OWNERSHIP_CHANGED", "OWNERSHIP_UNVERIFIED", "QUEUE_SATURATED", "SOCKET_DISCONNECTED",
    "SOCKET_ERROR", "SOCKET_OPEN_FAILED", "SOCKET_TIMEOUT", "STALE_ACCOUNT_CHECK",
    "STALE_BINARY_FRAME", "STALE_SOCKET_EVENT", "CONTEXT_RETIRE_UNREPORTED",
})
_CONTEXT_RETIRE_FLAGS = ("lease_present", "core_lease_same", "owner_epoch_same", "document_epoch_same",
    "core_owner_epoch_same", "core_document_epoch_same", "pending_present")


def owned_endpoint(config, page, target_id):
    """Owned page 的 CDP endpoint；WebView2 页用独立端口覆盖 config.port。

    QtWebEngine 的 page 没有 ``devtools_port``，走 config.exact_endpoint；
    WebView2 的 page 提供 ``devtools_port()``（host 的 --remote-debugging-port），
    用 config.exact_endpoint_at 生成 ``ws://127.0.0.1:{port}/devtools/page/{id}``。
    """
    port = getattr(page, "devtools_port", None)
    if callable(port):
        try:
            port = port()
        except Exception:
            port = None
    if port is None:
        return config.exact_endpoint(target_id)
    return config.exact_endpoint_at(target_id, port)


def project_context_retire(raw):
    """Copy only fixed retirement codes/counts/booleans; no original values."""
    if (type(raw) is not dict or set(raw) != {"schema_version", "retire_sequence", "reason", *_CONTEXT_RETIRE_FLAGS}
            or type(raw["schema_version"]) is not int or raw["schema_version"] != 1
            or type(raw["retire_sequence"]) is not int or not 1 <= raw["retire_sequence"] <= 1000000000
            or type(raw["reason"]) is not str
            or any(value is not None and type(value) is not bool for value in (raw[k] for k in _CONTEXT_RETIRE_FLAGS))):
        return None
    return {"schema_version": 1, "retire_sequence": raw["retire_sequence"],
        "reason": raw["reason"] if raw["reason"] in CONTEXT_RETIRE_REASONS else "CONTEXT_RETIRE_UNREPORTED",
        **{key: raw[key] for key in _CONTEXT_RETIRE_FLAGS}}


OWNER_COMPARISON_STAGES = frozenset({"ACCOUNT_EXPIRY_COMPARE", "ACCOUNT_OWNED_COMPARE",
    "ACCOUNT_CONTEXT_COMPARE", "BOOTSTRAP_ACCOUNT_COMPARE", "BINARY_BEFORE_EMIT", "BINARY_AFTER_EMIT"})
_OWNER_COMPARISON_FLAGS = ("held_owned_present", "current_owned_present", "held_shape_valid", "current_shape_valid",
    "browser_same", "page_same", "profile_same", "host_identity_epoch_same", "binding_same", "url_same",
    "endpoint_same", "target_same", "context_same", "context_owned_same", "pending_token_current", "controller_epoch_same")


def project_owner_comparison(raw):
    """Independent, content-free comparison; never an ownership/recovery proof."""
    if (type(raw) is not dict or set(raw) != {"schema_version", "retire_sequence", "reason", "stage", *_OWNER_COMPARISON_FLAGS}
            or type(raw["schema_version"]) is not int or raw["schema_version"] != 1
            or type(raw["retire_sequence"]) is not int or not 1 <= raw["retire_sequence"] <= 1000000000
            or type(raw["stage"]) is not str or raw["stage"] not in OWNER_COMPARISON_STAGES
            or type(raw["reason"]) is not str or raw["reason"] not in CONTEXT_RETIRE_REASONS
            or raw["controller_epoch_same"] is not None
            or any(raw[key] is not None and type(raw[key]) is not bool for key in _OWNER_COMPARISON_FLAGS)):
        return None
    return {"schema_version": 1, "retire_sequence": raw["retire_sequence"], "reason": raw["reason"],
            "stage": raw["stage"], **{key: raw[key] for key in _OWNER_COMPARISON_FLAGS}}


def account_check_script(shop_id, operator_id):
    from core.reception_dom import build_account_identity_script
    binding = json.dumps([shop_id, operator_id], ensure_ascii=True)
    return """(()=>{'use strict';const own=(o,k)=>{if(!o||typeof o!=='object')return;
      const d=Object.getOwnPropertyDescriptor(o,k);return d&&'value'in d?d.value:undefined;};
      try{const r=READER,b=BINDING,i=own(r,'identity'),ds=own(r,'account_diagnostics');
      return {account_identity_verified:own(r,'schema_version')===1&&own(r,'platform')==='douyin'&&
        own(r,'account_identity_verified')===true&&Array.isArray(ds)&&ds.length===0,
        binding_matches:own(i,'shop_id')===b[0]&&own(i,'operator_id')===b[1],
        document_ready:document.readyState==='interactive'||document.readyState==='complete'};}
      catch(_){return {account_identity_verified:false,binding_matches:false,document_ready:false};}})()""".replace(
        "READER", build_account_identity_script("douyin"), 1).replace("BINDING", binding, 1)


class OwnedPageCdpObserver(QObject):
    """One existing shop page, explicit loopback config, bounded RAM only.

    Socket callbacks hold their original context. Navigation, profile/binding
    change, account failure or timeout closes it and discards queued frames.
    No account value, endpoint, wire text or customer ID enters metadata.
    """
    status_changed = pyqtSignal(object)
    observation = pyqtSignal(object)
    # Private in-process payload. Keep original lease/receipt sequence; this
    # signal is not a UI log, persistence hook or permission to reply.
    parsed_frame = pyqtSignal(object, object, object)
    # Original opcode-2 bytes, held only in RAM. Same detached fresh-account
    # batch as text; this is not a parsed message or permission to schedule.
    private_binary_frame = pyqtSignal(object, object)

    def __init__(self, host, session_id, config, *, socket_factory=None, autostart=False,
                 clock=time.monotonic, timeout=5.0, retain_binary_payload=False):
        if type(retain_binary_payload) is not bool:
            raise ValueError("owned_cdp_binary_retention_must_be_bool")
        super().__init__(host)
        self.host, self.sid, self.config, self.clock = host, session_id, config, clock
        self.timeout = max(0.1, min(5.0, float(timeout)))
        self._retain_binary_payload = retain_binary_payload
        self._socket_factory = socket_factory or (
            lambda origin, parent: QWebSocket(origin=origin, parent=parent))
        self._disposed, self._context, self._pending = False, None, None
        self._binary_batch_proof = None
        self._owner_epoch, self._document_epoch = uuid.uuid4().hex, uuid.uuid4().hex
        self._held, self._load_view, self._load_handler = None, None, None
        # Budget counts consecutive opens without a healthy business proof.
        self._attempts, self._next_attempt, self._observations = 0, 0.0, 0
        self._retire_owner_comparison, self._last_owner_comparison = None, None
        self._reasons, self._reason = {}, "IDLE"
        self._last_core = {}
        self._last_context_retire, self._context_retire_sequence = None, 0
        self._transport_proof_snapshot, self._transport_retire_snapshot = None, None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.timer.start()

    def _owned(self):
        try:
            if self._disposed or self.host._disposed or self.host._host_lock_failed:
                return None
            # Explicit base dispatch: a preload subclass may accept login or
            # about:blank physically, but cannot widen this workspace helper.
            return OwnedPageCdpObserver._owned_from_record(self, self.host.registry.get(self.sid))
        except Exception:
            return None

    def _owned_from_record(self, session, *, allow_loading=False):
        """Validate one caller-local fresh record without reading the registry."""
        try:
            if self._disposed or self.host._disposed or self.host._host_lock_failed:
                return None
            browser = self.host.browsers.get(self.sid)
            if (browser is None or browser._disposed or not isinstance(session, dict)
                    or session.get("platform") != "douyin" or session.get("identity_verified") is not True
                    or self.host.page_states.get(self.sid, ("", ""))[0] not in (
                        ("ready", "loading") if allow_loading is True else ("ready",))
                    or browser.current_route_kind != "chat_url"):
                return None
            page, profile = browser.view.page(), browser.profile
            if page.profile() is not profile:
                return None
            binding = (session.get("shop_id"), session.get("user_id"))
            if any(type(v) is not str or not v.strip() for v in binding):
                return None
            url = page.url().toString()
            p = urlsplit(url)
            if (len(url) > 2048 or any(ord(c) < 32 for c in url) or p.scheme != "https"
                    or p.hostname != "im.jinritemai.com" or p.port not in (None, 443)
                    or p.username or p.password or p.path.rstrip("/") != "/pc_seller_v2/main/workspace"):
                return None
            target_id = page.devToolsId()
            endpoint = owned_endpoint(self.config, page, target_id)
            return browser, page, profile, self.host._identity_epochs.get(self.sid, 0), binding, url, endpoint, target_id
        except Exception:
            return None

    @staticmethod
    def _same(a, b):
        return (a is not None and b is not None and all(a[i] is b[i] for i in (0, 1, 2))
                and a[3:] == b[3:])

    def _publish(self, reason):
        self._reason = reason
        self.status_changed.emit(self.metadata())

    def transport_watermark(self):
        """Current acknowledged owned stream; never the last parsed callback."""
        context = self._context
        if (context is None or not self._current(context) or context["lease"] is None
                or context["core"].metadata()["network_enabled"] is not True):
            raise ValueError("owned_cdp_transport_unavailable")
        return context["core"].delivery_watermark

    def metadata(self):
        core = self._context["core"].metadata() if self._context is not None else self._last_core
        return {"readonly": True, "values_redacted": True, "disposed": self._disposed,
            "reason": self._reason, "attempts": self._attempts, "observations": self._observations,
            "observation_reasons": dict(self._reasons), "protocol": dict(core),
            "account_check_pending": self._pending is not None,
            "last_context_retire": self.last_context_retire(),
            "last_owner_comparison": self.last_owner_comparison(),
            "can_schedule": False, "history_known": False}

    def last_context_retire(self):
        """Last real-context retirement, retained across status/reconnect noise."""
        return project_context_retire(getattr(self, "_last_context_retire", None))

    def _remember_transport_proof(self, proof, context):
        """RAM-only association of one issued proof with its original context."""
        try:
            core, lease = context["core"], context["lease"]
            if (self._context is not context or type(proof) is not tuple or len(proof) != 3
                    or proof[1] is not lease or core.lease is not lease):
                return
            previous = getattr(self, "_transport_proof_snapshot", None)
            token = (previous[4] if type(previous) is tuple and len(previous) == 6
                and previous[1] is context and previous[2] is core and previous[3] is lease else object())
            self._transport_proof_snapshot = (proof, context, core, lease, token, self._context_retire_sequence)
        except Exception:
            pass  # Association cannot alter the original scope proof.

    def _transport_scope_token(self, proof):
        """Private opaque identity only; never export the context or lease."""
        value = getattr(self, "_transport_proof_snapshot", None)
        if (type(value) is tuple and len(value) == 6 and value[0] is proof
                and self._context is value[1] and value[1]["core"] is value[2]
                and value[1]["lease"] is value[3] and value[2].lease is value[3]
                and type(value[4]) is object and type(value[5]) is int):
            return value[4], value[5]
        return None

    def _retirement_for_transport(self, lease, token, after_sequence):
        """Return fixed flags only for the exact previously proven context."""
        value = getattr(self, "_transport_retire_snapshot", None)
        if (type(value) is not tuple or len(value) != 5 or value[0] is not lease or value[1] is not token
                or type(after_sequence) is not int or value[2] != after_sequence
                or type(value[3]) is not int or value[3] != after_sequence + 1
                or value[3] != self._context_retire_sequence or value[4] is not self._last_context_retire):
            return None
        return project_context_retire(value[4])

    def last_owner_comparison(self):
        return project_owner_comparison(getattr(self, "_last_owner_comparison", None))

    def _prepare_owner_comparison(self, context, stage, reason, held, current, *, context_same, token_current):
        """Stage comparisons of caller-local values for this exact retirement.

        No ownership/registry/clock/JS reads belong here. token_current describes
        the callback's last completed token check, before intentional consume.
        """
        if stage not in OWNER_COMPARISON_STAGES or reason not in CONTEXT_RETIRE_REASONS:
            return
        left = type(held) is tuple and len(held) == 8
        right = type(current) is tuple and len(current) == 8
        row = dict.fromkeys(_OWNER_COMPARISON_FLAGS)
        row.update(held_owned_present=held is not None, current_owned_present=current is not None,
            held_shape_valid=left, current_shape_valid=right,
            context_same=context_same if type(context_same) is bool else None,
            pending_token_current=token_current if type(token_current) is bool else None)
        if left and right:
            row.update(browser_same=held[0] is current[0], page_same=held[1] is current[1],
                       profile_same=held[2] is current[2])
            if type(held[3]) is int and type(current[3]) is int:
                row["host_identity_epoch_same"] = held[3] == current[3]
            if (type(held[4]) is tuple and type(current[4]) is tuple and len(held[4]) == len(current[4]) == 2
                    and all(type(value) is str for value in (*held[4], *current[4]))):
                row["binding_same"] = held[4] == current[4]
            for index, key in ((5, "url_same"), (6, "endpoint_same"), (7, "target_same")):
                if type(held[index]) is str and type(current[index]) is str:
                    row[key] = held[index] == current[index]
        if type(context) is dict:
            context_owned = context.get("owned")
            if type(context_owned) is tuple and len(context_owned) == 8 and right:
                # The bootstrap guard also compares its context-held stamp.
                # This is the already available local tuple, not a new read.
                try:
                    row["context_owned_same"] = OwnedPageCdpObserver._same(context_owned, current)
                except Exception:
                    pass  # A diagnostic must not change the original retirement.
        self._retire_owner_comparison = (context, reason, {"schema_version": 1, "stage": stage,
            "reason": reason, **row})

    def _record_context_retirement(self, context, reason):
        # Local evidence only, before disconnect/close can emit reentrant slots.
        # Never call ownership guards, account scripts, a clock or registry IO.
        sequence = min(1000000000, getattr(self, "_context_retire_sequence", 0) + 1)
        row = {"schema_version": 1, "retire_sequence": sequence,
            "reason": reason if type(reason) is str and reason in CONTEXT_RETIRE_REASONS else "CONTEXT_RETIRE_UNREPORTED",
            **dict.fromkeys(_CONTEXT_RETIRE_FLAGS), "pending_present": self._pending is not None}
        try:
            core, lease = context["core"], context["lease"]
            row["lease_present"] = lease is not None
            row["core_lease_same"] = core.lease is lease
            if lease is not None:
                row["owner_epoch_same"] = lease.owner_epoch == self._owner_epoch
                row["document_epoch_same"] = lease.document_epoch == self._document_epoch
            row["core_owner_epoch_same"] = core.page.owner_epoch == self._owner_epoch
            row["core_document_epoch_same"] = core.page.document_epoch == self._document_epoch
        except Exception:
            pass  # Missing diagnostic-only fields cannot affect retirement.
        self._context_retire_sequence, self._last_context_retire = sequence, row
        self._transport_retire_snapshot = None
        try:
            proof = getattr(self, "_transport_proof_snapshot", None)
            if (type(proof) is tuple and len(proof) == 6 and proof[1] is context
                    and proof[2] is core and proof[3] is lease and type(proof[4]) is object
                    and type(proof[5]) is int and sequence == proof[5] + 1):
                self._transport_retire_snapshot = (lease, proof[4], proof[5], sequence, row)
        except Exception:
            pass  # Reuse only the core/lease locals already read above.
        comparison = getattr(self, "_retire_owner_comparison", None)
        self._retire_owner_comparison = None
        if (type(comparison) is tuple and len(comparison) == 3
                and comparison[0] is context and comparison[1] == reason):
            projected = project_owner_comparison({**comparison[2], "retire_sequence": sequence})
            if projected is not None:
                self._last_owner_comparison = projected

    def _retire(self, reason):
        if self._context is not None:
            self._record_context_retirement(self._context, reason)
        self._transport_proof_snapshot = None
        self._retire_owner_comparison = None
        self._pending = None
        self._binary_batch_proof = None
        context, self._context = self._context, None
        if context is not None:
            context["core"].disconnect()
            self._last_core = context["core"].metadata()
            # Retire before close: Qt may synchronously emit disconnected.
            try:
                context["socket"].close()
                context["socket"].deleteLater()
            except RuntimeError:
                pass
        self._publish(reason)

    def _document_changed(self):
        self._document_epoch = uuid.uuid4().hex
        self._held = None
        self._attempts, self._next_attempt = 0, 0.0
        self._retire("DOCUMENT_CHANGED")

    def _watch_load(self, view):
        if self._load_view is view:
            return
        if self._load_view is not None:
            try:
                self._load_view.loadStarted.disconnect(self._load_handler)
            except (RuntimeError, TypeError):
                pass
        self._load_view, self._load_handler = view, self._document_changed
        view.loadStarted.connect(self._load_handler)

    def tick(self):
        if self._disposed:
            return
        owned = self._owned()
        if owned is None:
            if self._context is not None or self._pending is not None:
                self._retire("OWNERSHIP_UNVERIFIED")
            return
        self._watch_load(owned[0].view)
        if self._held is not None and not self._same(self._held, owned):
            self._document_epoch = uuid.uuid4().hex
            self._attempts, self._next_attempt = 0, 0.0
            self._retire("OWNERSHIP_CHANGED")
        self._held = owned
        now = self.clock()
        if self._context is not None:
            context = self._context
            if context["lease"] is None and now - context["opened_at"] >= self.timeout:
                self._failed(context, "SOCKET_TIMEOUT")
                return
            if context["core"].expire_commands():
                self._failed(context, "COMMAND_TIMEOUT")
                return
        if self._pending is not None:
            if now - self._pending[2] >= self._account_request_timeout(self._pending):
                self._retire("ACCOUNT_CHECK_TIMEOUT")
                self._next_attempt = now + 2
            return
        if self._context is None and (self._attempts >= 3 or now < self._next_attempt):
            return
        if self._idle_account_check_due(owned):
            self._request_account(owned)

    def _idle_account_check_due(self, owned):
        """Only tick's empty polling path may be throttled by an opt-in host.

        Frame-triggered and detached-batch follow-up checks never use this
        hook. All ownership, command and pending deadlines above still run.
        """
        return True

    def _request_account(self, owned):
        if self._pending is not None or not self._same(owned, self._owned()):
            return
        token = object()
        context = self._context
        # Detach the batch before issuing the check. Frames arriving during
        # that check need their own later check, never this older proof.
        frames = context["core"].drain() if context is not None else ()
        self._pending = (token, owned, self.clock(), context, frames)
        try:
            owned[1].runJavaScript(account_check_script(*owned[4]),
                lambda raw: self._account_received(token, raw))
        except Exception:
            self._retire("ACCOUNT_CHECK_FAILED")

    def _account_request_timeout(self, pending):
        """Protected account-only deadline; socket/command limits are separate."""
        return self.timeout

    def _account_received(self, token, raw):
        pending = self._pending
        if pending is None or pending[0] is not token or self._disposed:
            return
        timeout = self._account_request_timeout(pending)
        owned, current = pending[1], self._owned()
        if self._pending is not pending or self._disposed:
            return  # An old callback cannot retire a replacement request.
        same_owned = self._same(owned, current)
        if self.clock() - pending[2] >= timeout:
            context = self._context
            # Expiry alone is a transient failure. A changed context/owner is
            # still stale; no fields from this old raw result are trusted.
            unchanged = (context is pending[3] and OwnedPageCdpObserver._same(owned, current)
                and (context is None or self._same(context["owned"], current)))
            reason = "ACCOUNT_CHECK_TIMEOUT" if unchanged else "STALE_ACCOUNT_CHECK"
            self._prepare_owner_comparison(context, "ACCOUNT_EXPIRY_COMPARE", reason, owned, current,
                context_same=context is pending[3], token_current=True)
            self._retire(reason)
            return
        self._pending = None
        if not same_owned:
            self._prepare_owner_comparison(self._context, "ACCOUNT_OWNED_COMPARE", "STALE_ACCOUNT_CHECK", owned, current,
                context_same=self._context is pending[3], token_current=True)
            self._retire("STALE_ACCOUNT_CHECK")
            return
        if (type(raw) is not dict or raw.get("account_identity_verified") is not True
                or raw.get("binding_matches") is not True):
            self._retire("ACCOUNT_UNVERIFIED")
            self._next_attempt = self.clock() + 2
            return
        if self._context is None:
            self._open(owned)
        else:
            if self._context is not pending[3]:
                self._prepare_owner_comparison(self._context, "ACCOUNT_CONTEXT_COMPARE", "STALE_ACCOUNT_CHECK", owned, current,
                    context_same=False, token_current=True)
                self._retire("STALE_ACCOUNT_CHECK")
                return
            checked_context = self._context
            if self._retain_binary_payload:
                proof = (self._context, pending[4], pending[2], pending[2] + timeout)
                self._binary_batch_proof = proof
                try:
                    self._drain(self._context, pending[4])
                finally:
                    if self._binary_batch_proof is proof:
                        self._binary_batch_proof = None
            else:
                self._drain(self._context, pending[4])
            self._mark_business_connection_healthy(pending, checked_context, timeout)
            context = self._context
            if context is not None and context["core"].metadata()["queued_frames"]:
                self._request_account(owned)

    def _mark_business_connection_healthy(self, pending, context, timeout):
        """Reset only consecutive unproven opens after a fresh workspace ACK.

        Socket/login/merchant ACKs are insufficient. This consumes no old frame,
        obtains no account JS proof and cannot rearm the business controller.
        """
        attempts = getattr(self, "_attempts", None)
        if type(attempts) is int and attempts == 0:
            return False  # No failure budget needs resetting; no extra ownership IO.
        try:
            if (self._disposed or context is None or self._context is not context
                    or type(pending) is not tuple or len(pending) != 5 or pending[3] is not context
                    or self._pending is not None or self._binary_batch_proof is not None
                    or not self._current(context)):
                return False
            core, lease, held_owned = context["core"], context["lease"], context["owned"]
            protocol = core.metadata()
            # Explicit base dispatch enforces ordinary verified workspace-ready
            # ownership even for a bootstrap observer that can transport login.
            current_owned = OwnedPageCdpObserver._owned(self)
            now = self.clock()
            healthy = (not self._disposed and self._context is context and pending[3] is context
                and self._pending is None and self._binary_batch_proof is None
                and context["core"] is core and context["lease"] is lease and lease is not None
                and context["owned"] is held_owned and core.lease is lease
                and protocol.get("network_enabled") is True
                and OwnedPageCdpObserver._same(held_owned, pending[1])
                and OwnedPageCdpObserver._same(pending[1], current_owned)
                and lease.owner_epoch == self._owner_epoch and lease.document_epoch == self._document_epoch
                and core.page.owner_epoch == self._owner_epoch and core.page.document_epoch == self._document_epoch
                and type(now) in (int, float) and math.isfinite(now)
                and type(pending[2]) in (int, float) and math.isfinite(pending[2])
                and type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0
                and 0 <= now - pending[2] < timeout)
            if healthy:
                self._attempts = 0
                return True
        except Exception:
            pass
        return False

    def _open(self, owned):
        self._attempts += 1
        try:
            page = OwnedCdpPage(owned[6], owned[7], self._owner_epoch, self._document_epoch)
            core = OwnedPageCdpIngress(page, clock=self.clock,
                                       retain_binary_payload=self._retain_binary_payload)
            socket = self._socket_factory(self.config.origin, self)
            socket.setMaxAllowedIncomingFrameSize(MAX_WIRE_BYTES)
            socket.setMaxAllowedIncomingMessageSize(MAX_WIRE_BYTES)
            context = {"owned": owned, "core": core, "socket": socket, "lease": None,
                       "opened_at": self.clock()}
            self._context = context
            socket.connected.connect(lambda: self._connected(context))
            socket.disconnected.connect(lambda: self._failed(context, "SOCKET_DISCONNECTED"))
            socket.errorOccurred.connect(lambda *_: self._failed(context, "SOCKET_ERROR"))
            socket.textMessageReceived.connect(lambda raw: self._text(context, raw))
            socket.binaryMessageReceived.connect(lambda *_: self._failed(context, "CDP_BINARY_UNEXPECTED"))
            socket.open(QUrl(page.endpoint))
            if self._current(context):
                self._publish("SOCKET_OPENING")
        except Exception:
            self._retire("SOCKET_OPEN_FAILED")
            self._next_attempt = self.clock() + 2

    def _current(self, context):
        return (not self._disposed and self._context is context
                and self._same(context["owned"], self._owned()))

    def _failed(self, context, reason):
        if self._context is context:
            self._retire(reason)
            self._next_attempt = self.clock() + min(30, 2 ** max(1, self._attempts))

    def _connected(self, context):
        if not self._current(context):
            self._failed(context, "OWNERSHIP_CHANGED")
            return
        context["lease"] = context["core"].connect()
        try:
            for command in context["core"].outbound_network_commands():
                if context["socket"].sendTextMessage(command.to_json()) <= 0:
                    self._failed(context, "COMMAND_SEND_FAILED")
                    return
                if not self._current(context):
                    return
            if self._current(context):
                self._publish("NETWORK_ENABLING")
        except Exception:
            self._failed(context, "COMMAND_SEND_FAILED")

    def _text(self, context, raw):
        if not self._current(context):
            self._failed(context, "OWNERSHIP_CHANGED")
            return
        lease = context["lease"]
        if lease is None:
            self._failed(context, "STALE_SOCKET_EVENT")
            return
        reason = context["core"].receive(raw, generation=lease.generation, connection_epoch=lease.connection_epoch)
        if reason == "EVENT_IGNORED":
            return
        if reason in {"COMMAND_ERROR", "COMMAND_TIMEOUT"}:
            self._failed(context, reason)
            return
        if reason == "QUEUE_SATURATED" and self._retain_binary_payload:
            # A private consumer cannot keep processing a stream after a lost
            # frame. Default observation-only behavior is unchanged.
            self._failed(context, "QUEUE_SATURATED")
            return
        self._publish("NETWORK_OBSERVING" if context["core"].metadata()["network_enabled"] else "NETWORK_ENABLING")
        # The bounded protocol queue is drained only after a fresh owned-page
        # account check. CDP replies and unrelated events do not expose bodies.
        if context["core"].metadata()["queued_frames"] and self._pending is None:
            self._request_account(context["owned"])

    def _drain(self, context, frames):
        proof = self._binary_batch_proof
        if not self._current(context) or context["lease"] is None:
            self._failed(context, "OWNERSHIP_CHANGED")
            return
        owned, lease = context["owned"], context["lease"]
        scope = OwnedIngressScope(platform="douyin", session_id=self.sid,
            shop_id=owned[4][0], operator_id=owned[4][1], document_epoch=lease.document_epoch,
            connection_epoch=lease.connection_epoch, page_url=owned[5],
            session_exists=True, identity_verified=True, owned_page=True)
        for frame in frames:
            if not self._current(context):
                self._failed(context, "OWNERSHIP_CHANGED")
                return
            if frame.status != "TEXT_OBSERVED":
                reason = frame.reason
                if self._retain_binary_payload and frame.data_type == "binary" and frame.opcode == 2:
                    if (type(frame) is not CdpTransportEnvelope or frame.lease is not lease
                            or context["core"].lease is not lease
                            or context["core"].metadata()["network_enabled"] is not True
                            or frame.status != "DIAGNOSTIC" or frame.reason != "BINARY_UNVERIFIED"
                            or type(frame.opcode) is not int or type(frame.binary_payload) is not bytes
                            or type(frame.payload_bytes) is not int
                            or not 0 <= frame.payload_bytes <= MAX_FRAME_BYTES
                            or len(frame.binary_payload) != frame.payload_bytes):
                        self._failed(context, "STALE_BINARY_FRAME")
                        return
                    if not self._binary_proof_current(proof, context, frames):
                        self._failed(context, self._binary_proof_failure_reason(proof, context, frames, lease, stage="BINARY_BEFORE_EMIT"))
                        return
                    self.private_binary_frame.emit(frame, scope)
                    # A synchronous listener may replace/revoke the held page,
                    # lease or account. It cannot authorize the next frame.
                    if (not self._current(context) or self._context is not context
                            or context["lease"] is not lease or context["core"].lease is not lease
                            or context["core"].metadata()["network_enabled"] is not True):
                        self._failed(context, "OWNERSHIP_CHANGED")
                        return
                    if not self._binary_proof_current(proof, context, frames):
                        self._failed(context, self._binary_proof_failure_reason(proof, context, frames, lease, stage="BINARY_AFTER_EMIT"))
                        return
            else:
                observation = normalize_douyin_ingress(frame.payload, scope)
                reason = observation.reason
                self._observations += 1
                self.observation.emit(observation)
                if not self._current(context):
                    self._failed(context, "OWNERSHIP_CHANGED")
                    return
                self.parsed_frame.emit(frame, observation, scope)
            self._reasons[reason] = min(1000000, self._reasons.get(reason, 0) + 1)
        if self._current(context):
            self._publish("NETWORK_OBSERVING")

    def _binary_proof_current(self, proof, context, frames):
        """Pure deadline check after all ownership IO, at each signal boundary."""
        try:
            now = self.clock()
            return (type(proof) is tuple and len(proof) == 4 and proof[0] is context
                and proof is self._binary_batch_proof and self._context is context and type(frames) is tuple
                and proof[1] is frames and type(now) in (int, float) and math.isfinite(now)
                and math.isfinite(proof[2]) and math.isfinite(proof[3]) and proof[2] <= now < proof[3])
        except Exception:
            return False

    def _binary_proof_failure_reason(self, proof, context, frames, lease, *, stage=None):
        """Only an unchanged held batch's elapsed deadline is a timeout.

        Account/ownership IO may synchronously revoke or replace the batch.
        Recheck its exact local objects after that IO and after reading time;
        never acquire a new account proof or extend the old batch's deadline.
        """
        try:
            if not self._current(context):
                return "STALE_ACCOUNT_CHECK"
            held_owned, core = context["owned"], context["core"]
            current_owned = self._owned()
            protocol = core.metadata()
            now = self.clock()
            unchanged = (not self._disposed and self._context is context
                and type(proof) is tuple and len(proof) == 4 and self._binary_batch_proof is proof
                and proof[0] is context and type(frames) is tuple and proof[1] is frames
                and context["owned"] is held_owned and context["core"] is core
                and OwnedPageCdpObserver._same(held_owned, current_owned)
                and context["lease"] is lease and core.lease is lease
                and protocol.get("network_enabled") is True
                and lease.owner_epoch == self._owner_epoch and lease.document_epoch == self._document_epoch
                and core.page.owner_epoch == self._owner_epoch and core.page.document_epoch == self._document_epoch)
            valid_time = (type(now) in (int, float) and math.isfinite(now)
                and type(proof[2]) in (int, float) and type(proof[3]) in (int, float)
                and math.isfinite(proof[2]) and math.isfinite(proof[3]) and proof[2] < proof[3]
                and proof[2] <= now and now >= proof[3]) if unchanged else False
            reason = "ACCOUNT_CHECK_TIMEOUT" if unchanged and valid_time else "STALE_ACCOUNT_CHECK"
            if stage is not None and stage in OWNER_COMPARISON_STAGES:
                self._prepare_owner_comparison(context, stage, reason, held_owned, current_owned,
                    context_same=self._context is context, token_current=None)
            return reason
        except Exception:
            return "STALE_ACCOUNT_CHECK"

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self.timer.stop()
        self._retire("DISPOSED")
        if self._load_view is not None:
            try:
                self._load_view.loadStarted.disconnect(self._load_handler)
            except (RuntimeError, TypeError):
                pass
        self._held = self._load_view = self._load_handler = None
