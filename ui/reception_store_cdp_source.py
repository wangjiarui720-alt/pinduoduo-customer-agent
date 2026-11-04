"""Default-off CDP text candidate -> current owned MST -> V4 private event.

This module opens no socket and owns no sender/model/database. A held CDP
adapter must explicitly attach its acknowledged lease and feed its original
frames. The old observation-only signal lacks sequence proof and is refused.
V4 classifies delivery after a local registration cut, not server creation time
or a human author; offline/redelivered messages remain possible.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import copy
import json
import math
from pathlib import Path
import time
import uuid

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.reception_cdp_ingress import CdpConnectionLease, CdpTransportEnvelope, MAX_FRAME_BYTES
from core.reception_ingress import (OwnedIngressScope, ReadonlyIngressObservation,
    _identifier, _scope_reason, _unwrap, normalize_douyin_ingress)
from core.reception_store_dispatch import (CDP_DELIVERY_CONTRACT, StoreCohort,
    StoreInboundEvent, StoreMessageRef)
from ui.reception_store_runtime import SOURCE_CAPABILITY_CDP_V4


_SOURCE = Path(__file__).resolve().parents[1] / "core/reception_douyin_cdp_join.js"
_STATUSES = {"READY", "STARTED", "ACTIVE", "BUSY", "PENDING", "EXCLUDED", "JOINED", "STOPPED", "EXPIRED", "BLOCKED", "ERROR"}
_DIAGNOSTICS = frozenset("CDP_JOIN_" + name for name in (
    "CONFIG_INVALID", "CLOCK_UNVERIFIED", "DOCUMENT_CHANGED", "ACCOUNT_CHANGED", "SOURCE_CHANGED",
    "SLOT_UNOWNED", "SCOPE_UNVERIFIED", "CACHE_NOT_READY", "TOKEN_RETIRED", "CAPACITY", "SCOPE_CHANGED",
    "NOT_STARTED", "CANDIDATE_UNVERIFIED", "IDENTITY_CONFLICT", "BUDGET_EXCEEDED", "READ_UNVERIFIED"))
_HEADER = {"schema_version", "platform", "source", "delivery_contract", "private_payload", "readonly", "text_exported", "can_send",
    "action", "status", "document_epoch", "account_verified", "source_verified", "document_matches", "active",
    "loaded_id_exclusion_verified", "loaded_id_count", "event", "diagnostics"}


def _integer(value, maximum=2147483647):
    return type(value) is int and 0 <= value <= maximum


def build_cdp_join_script(action, cfg, candidate=None, *, reader_source=None, account_script=None):
    if action not in {"preflight", "start", "poll", "join", "stop"} or type(cfg) is not dict:
        raise ValueError("cdp_join_arguments_unverified")
    if (set(cfg) != {"shopId", "operatorId", "ownerToken", "documentEpoch", "leaseMs"}
            or not all(_identifier(cfg[key]) for key in ("shopId", "operatorId", "ownerToken"))
            or len(cfg["ownerToken"]) != 32 or any(c not in "0123456789abcdef" for c in cfg["ownerToken"])
            or (cfg["documentEpoch"] is None and action != "preflight")
            or (cfg["documentEpoch"] is not None and not _identifier(cfg["documentEpoch"]))
            or not _integer(cfg["leaseMs"], 300000) or cfg["leaseMs"] < 1000):
        raise ValueError("cdp_join_arguments_unverified")
    if account_script is None:
        from core.reception_dom import build_account_identity_script
        account_script = build_account_identity_script("douyin")
    source = _SOURCE.read_text("utf-8") if reader_source is None else reader_source
    return ("/* owned_cdp_store_join:" + action + " */(()=>{'use strict';const cfg=" + json.dumps(cfg, ensure_ascii=True) + ";"
        + ("cfg.documentEpoch=String(performance.timeOrigin);" if action == "preflight" else "")
        + "const own=(o,k)=>{if(!o||typeof o!=='object')return;const d=Object.getOwnPropertyDescriptor(o,k);"
          "return d&&Object.hasOwn(d,'value')?d.value:undefined;};try{const r=(" + source + ")(" + json.dumps(action)
        + ",cfg," + json.dumps(candidate, ensure_ascii=True) + ",()=>" + account_script + ");"
          "if(own(r,'schema_version')!==1||own(r,'platform')!=='douyin'||own(r,'source')!=='owned_cdp_mst_join'||"
          "own(r,'delivery_contract')!==" + json.dumps(CDP_DELIVERY_CONTRACT) + "||own(r,'action')!==" + json.dumps(action) + ")return null;"
          "const status=own(r,'status'),epoch=own(r,'document_epoch'),count=own(r,'loaded_id_count');"
          "if(!" + json.dumps(sorted(_STATUSES)) + ".includes(status)||typeof epoch!=='string'||epoch.length>32||"
          "!/^\\d+(?:\\.\\d+)?$/.test(epoch)||!Number.isInteger(count)||count<0||count>32768)return null;"
          "const o={schema_version:1,platform:'douyin',source:'owned_cdp_mst_join',delivery_contract:"
        + json.dumps(CDP_DELIVERY_CONTRACT) + ",action:" + json.dumps(action) + ",status,document_epoch:epoch,loaded_id_count:count};"
          "for(const k of ['private_payload','readonly','text_exported','can_send','account_verified','source_verified',"
          "'document_matches','active','loaded_id_exclusion_verified']){const v=own(r,k);if(typeof v!=='boolean')return null;o[k]=v;}"
          "const d=own(r,'diagnostics');o.diagnostics=[];if(!Array.isArray(d)||d.length>16)return null;"
          "for(let i=0;i<d.length;i++){const v=own(d,String(i));o.diagnostics.push("
        + json.dumps(sorted(_DIAGNOSTICS)) + ".includes(v)?v:'CDP_JOIN_READ_UNVERIFIED');}"
          "o.event=null;const e=own(r,'event');if(e!==null&&e!==undefined){o.event={};"
          "for(const k of ['shop_id','buyer_id','conversation_id','message_id','sequence']){const v=own(e,k);"
          "o.event[k]=(typeof v==='string'||typeof v==='number')?v:null;}}return o;}catch(_){return null;}})()")


@dataclass(repr=False)
class _Run:
    token: object
    scope: OwnedIngressScope
    cut: int | None = None
    active: bool = True
    acknowledged: bool = False


@dataclass(repr=False)
class _Context:
    owned: tuple
    transport_scope: OwnedIngressScope
    lease: CdpConnectionLease
    generation: int
    last_sequence: int
    watermark_provider: object
    owner_token: str = field(default_factory=lambda: uuid.uuid4().hex)
    renderer_epoch: str = ""
    ready: bool = False
    run: _Run | None = None
    queue: deque = field(default_factory=deque)
    joined: set = field(default_factory=set)
    request: object = None
    request_action: str = ""
    request_at: float = 0.0
    stopping: bool = False


class _Signals(QObject):
    baseline = pyqtSignal(str, object, object)
    delivery = pyqtSignal(str, object, object)
    status = pyqtSignal(str, object, str)
    capability_changed = pyqtSignal(str)
    cleanup_finished = pyqtSignal(str)


class OwnedStoreCdpSource:
    """Explicitly attached transport only; construction never observes or arms."""
    def __init__(self, host, *, autostart=False, clock=time.monotonic, timeout=8.0,
                 lease_ms=30000, reader_source=None, account_script=None):
        self.host, self.clock, self.controller = host, clock, None
        self.timeout, self.lease_ms = max(.1, min(8., float(timeout))), lease_ms
        if not _integer(lease_ms, 300000) or lease_ms < 1000:
            raise ValueError("cdp_source_lease_unverified")
        self._signals = _Signals(host)
        self.baseline, self.event, self.status = self._signals.baseline, self._signals.delivery, self._signals.status
        self.capability_changed, self.cleanup_finished = self._signals.capability_changed, self._signals.cleanup_finished
        self._reader = _SOURCE.read_text("utf-8") if reader_source is None else reader_source
        if account_script is None:
            from core.reception_dom import build_account_identity_script
            account_script = build_account_identity_script("douyin")
        self._account = account_script
        self._contexts, self.states, self._generation = {}, {}, 0
        self._disposed = self._preflight = False
        self.timer = QTimer(self._signals)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.start_preflight()

    def _thread(self):
        if QThread.currentThread() != self._signals.thread():
            raise RuntimeError("cdp_source_owner_thread_required")

    def bind_controller(self, controller):
        self._thread()
        if self.controller is not None or getattr(controller, "host", None) is not self.host or type(getattr(controller, "_epochs", None)) is not dict:
            raise ValueError("cdp_source_controller_unverified")
        self.controller = controller

    def _owned(self, sid):
        try:
            if self._disposed or self.controller is None or self.host._disposed or self.host._host_lock_failed or self.host._host_lock.isLocked() is not True:
                return None
            r, b = self.host.registry.get(sid), self.host.browsers.get(sid)
            if (type(r) is not dict or r.get("session_id") != sid or r.get("platform") != "douyin" or r.get("identity_verified") is not True
                    or not all(_identifier(r.get(k)) for k in ("shop_id", "user_id")) or b is None or b._disposed
                    or b.current_route_kind != "chat_url" or type(b.session) is not dict or b.session.get("session_id") != sid
                    or b.session.get("platform") != "douyin" or self.host.page_states.get(sid, (None,))[0] != "ready"
                    or self.host.account_states.get(sid) != "verified"):
                return None
            page, profile = b.view.page(), b.profile
            if (page is None or profile is None or page.profile() is not profile or not profile.persistentStoragePath()
                    or Path(profile.persistentStoragePath()).resolve() != Path(r["profile_dir"]).resolve()):
                return None
            url = page.url().toString()
            identity_epoch, controller_epoch = self.host._identity_epochs.get(sid, 0), self.controller._epochs.get(sid, 0)
            if not _integer(identity_epoch) or not _integer(controller_epoch):
                return None
            check = OwnedIngressScope(session_id=sid, shop_id=r["shop_id"], operator_id=r["user_id"], page_url=url,
                document_epoch="owned", connection_epoch="owned", session_exists=True, identity_verified=True, owned_page=True)
            if _scope_reason(check):
                return None
            return b, page, profile, identity_epoch, controller_epoch, r["shop_id"], r["user_id"], url
        except Exception:
            return None

    @staticmethod
    def _same(a, b):
        return a is not None and b is not None and all(a[i] is b[i] for i in (0, 1, 2)) and a[3:] == b[3:]

    @staticmethod
    def _same_lease(value, held):
        return (type(value) is CdpConnectionLease and type(value.generation) is int
                and all(type(getattr(value, k)) is str for k in ("owner_epoch", "document_epoch", "connection_epoch"))
                and value == held)

    @staticmethod
    def _read_watermark(provider, lease, minimum):
        """Read the held core's actual receive HWM, including unparsed batches.

        The adapter callback is synchronous and returns (current lease, core
        sequence). A missing/replaced lease or regressing HWM has no fallback.
        """
        try:
            current = provider()
            if (type(current) is tuple and len(current) == 2
                    and OwnedStoreCdpSource._same_lease(current[0], lease)
                    and _integer(current[1]) and current[1] >= minimum):
                return current[1]
        except Exception:
            pass
        return None

    def attach_transport(self, sid, scope, lease, *, current_sequence, network_enabled, watermark_provider=None):
        """Called only by the exact held observer after its Network.enable ACK.

        current_sequence and watermark_provider are the real core frame HWM,
        never a count of already parsed signals. The provider must return the
        held (lease, sequence); startup reads it again after the loaded-ID scan.
        """
        self._thread()
        owned = self._owned(sid)
        if (owned is None or _scope_reason(scope) or type(lease) is not CdpConnectionLease or network_enabled is not True
                or not _integer(current_sequence) or type(lease.generation) is not int or lease.generation < 1
                or not all(_identifier(v) for v in (lease.owner_epoch, lease.document_epoch, lease.connection_epoch))
                or (scope.session_id, scope.shop_id, scope.operator_id, scope.page_url) != (sid, owned[5], owned[6], owned[7])
                or (scope.document_epoch, scope.connection_epoch) != (lease.document_epoch, lease.connection_epoch)
                or not callable(watermark_provider)
                or self._read_watermark(watermark_provider, lease, current_sequence) != current_sequence):
            return False
        old = self._contexts.get(sid)
        if old is None and len(self._contexts) >= 16:
            return False
        if old is not None:
            # Rebinding is explicit; an active/unknown old owned slot is not replaced.
            if (old.run is not None or old.request is not None
                    or old.lease == lease and current_sequence < old.last_sequence):
                return False
        self._generation += 1
        self._contexts[sid] = _Context(owned, scope, lease, self._generation, current_sequence, watermark_provider)
        self._publish(sid, "OFF", "TRANSPORT_ATTACHED")
        return True

    def start_preflight(self):
        self._thread()
        if self._disposed:
            return False
        self._preflight = True
        self.timer.start()
        return True

    def _valid(self, sid, ctx):
        return (self._contexts.get(sid) is ctx and self._same(ctx.owned, self._owned(sid))
                and self._read_watermark(ctx.watermark_provider, ctx.lease, ctx.last_sequence) is not None)

    def current_scope(self, sid):
        ctx = self._contexts.get(sid)
        if ctx is None or not ctx.ready or not self._valid(sid, ctx) or not _identifier(ctx.renderer_epoch) or ctx.stopping:
            raise ValueError("cdp_source_scope_unverified")
        scope = OwnedIngressScope(session_id=sid, shop_id=ctx.owned[5], operator_id=ctx.owned[6], page_url=ctx.owned[7],
            document_epoch=str(ctx.owned[4]) + ":" + ctx.renderer_epoch, connection_epoch=ctx.lease.connection_epoch,
            session_exists=True, identity_verified=True, owned_page=True)
        return scope, ctx.generation

    def capability(self, sid):
        try:
            self.current_scope(sid)
            return copy.deepcopy(SOURCE_CAPABILITY_CDP_V4)
        except Exception:
            return None

    def _publish(self, sid, phase, reason):
        previous = self.states.get(sid, {})
        ctx = self._contexts.get(sid)
        self.states[sid] = {"phase": phase, "reason": reason, "contract": CDP_DELIVERY_CONTRACT, "can_send": False,
            "ready": bool(ctx and ctx.ready), "last_frame_sequence": ctx.last_sequence if ctx else 0,
            "pending_count": len(ctx.queue) if ctx else 0, "joined_events": len(ctx.joined) if ctx else 0}
        if previous != self.states[sid]:
            self.capability_changed.emit(sid)

    def metadata(self, sid):
        return dict(self.states.get(sid, {"phase": "OFF", "reason": "NOT_ATTACHED", "contract": CDP_DELIVERY_CONTRACT,
            "can_send": False, "ready": False, "last_frame_sequence": 0, "pending_count": 0, "joined_events": 0}))

    def start(self, sid, run_token):
        self._thread()
        ctx = self._contexts.get(sid)
        if ctx is None or ctx.run is not None or ctx.request is not None:
            return False
        try:
            scope, _ = self.current_scope(sid)
        except Exception:
            return False
        ctx.run = _Run(run_token, scope)
        self._request(sid, ctx, "start")
        return ctx.run is not None and ctx.run.active

    def accept_frame(self, frame, observation, scope):
        """Consume the real frame; observation is checked, never trusted alone."""
        self._thread()
        if type(scope) is not OwnedIngressScope:
            return False
        sid, ctx = scope.session_id, self._contexts.get(scope.session_id)
        if ctx is None or not self._valid(sid, ctx) or scope != ctx.transport_scope or type(frame) is not CdpTransportEnvelope:
            return False
        try:
            payload_size = len(frame.payload.encode("utf-8")) if type(frame.payload) is str else -1
            timestamp_valid = (type(frame.received_monotonic) in (int, float) and math.isfinite(frame.received_monotonic)
                               and 0 <= self.clock() - frame.received_monotonic <= 5)
        except (ValueError, OverflowError, UnicodeError):
            return False
        if (not self._same_lease(frame.lease, ctx.lease) or frame.status != "TEXT_OBSERVED" or frame.reason != "TEXT_OBSERVED"
                or type(frame.opcode) is not int or frame.opcode != 1
                or frame.data_type != "text" or not _integer(frame.sequence) or frame.sequence < 1
                or frame.sequence <= ctx.last_sequence or type(frame.payload) is not str
                or self._read_watermark(ctx.watermark_provider, ctx.lease, frame.sequence) is None
                or payload_size > MAX_FRAME_BYTES or not _integer(frame.payload_bytes, MAX_FRAME_BYTES)
                or frame.payload_bytes != payload_size or not timestamp_valid):
            return False
        # Advance with original core sequence even while disabled/initializing.
        ctx.last_sequence = frame.sequence
        run = ctx.run
        if run is None or not run.active or not run.acknowledged or run.cut is None or frame.sequence <= run.cut:
            self._publish(sid, "OFF" if run is None else "STARTING", "FRAME_BEFORE_CUT")
            return False
        checked = normalize_douyin_ingress(frame.payload, scope)
        if type(observation) is not ReadonlyIngressObservation or observation != checked:
            self._publish(sid, "ACTIVE", "PARSED_FRAME_MISMATCH")
            return False
        # Only the known explicit Pigeon notification format is admitted here.
        # Missing buyer sender can be filled by independent current MST, never by
        # a nickname, local key, receiver prefix or guessed wire namespace.
        if (checked.source not in {"pigeon_msg", "ws_pigeon_msg"} or checked.status == "SUPPRESSED"
                or checked.reason not in {"OBSERVATION_ONLY", "CUSTOMER_ID_UNVERIFIED"}
                or checked.direction != "inbound" or not all(_identifier(v) for v in (checked.platform_message_id, checked.conversation_id))
                or not checked.source_text.strip() or len(checked.source_text) > 8000):
            self._publish(sid, "ACTIVE", "WIRE_SCHEMA_UNVERIFIED")
            return False
        try:
            root, _ = _unwrap(frame.payload)
            ext = root.get("ext")
            if (type(ext) is not dict or ext.get("shop_id") != scope.shop_id or ext.get("sender_role") != "1"
                    or root.get("serverId") != checked.platform_message_id):
                self._publish(sid, "ACTIVE", "WIRE_IDENTITY_UNVERIFIED")
                return False
            wire_buyer = root.get("sender")
            if wire_buyer not in (None, "") and not _identifier(wire_buyer):
                return False
        except Exception:
            return False
        if len(ctx.queue) >= 32:
            self._retire(sid, ctx, "QUEUE_CAPACITY")
            return False
        ctx.queue.append((frame.received_monotonic, {"message_id": checked.platform_message_id, "conversation_id": checked.conversation_id,
            "shop_id": scope.shop_id, "wire_buyer_id": wire_buyer or None, "protocol_buyer": True,
            "text": checked.source_text, "sequence": frame.sequence}))
        self._publish(sid, "ACTIVE", "CANDIDATE_QUEUED")
        return True

    def _request(self, sid, ctx, action, candidate=None):
        if ctx.request is not None:
            return
        token = object()
        ctx.request, ctx.request_action, ctx.request_at = token, action, self.clock()
        cfg = {"shopId": ctx.owned[5], "operatorId": ctx.owned[6], "ownerToken": ctx.owner_token,
               "documentEpoch": None if action == "preflight" else ctx.renderer_epoch, "leaseMs": self.lease_ms}
        try:
            code = build_cdp_join_script(action, cfg, candidate, reader_source=self._reader, account_script=self._account)
            from ui.reception_native_input import run_owned_page_script
            run_owned_page_script(ctx.owned[1], code,
                lambda raw: self._received(sid, ctx, token, action, raw),
                timeout_ms=max(1, int(self.timeout * 1000)))
        except Exception:
            ctx.request = None
            self._retire(sid, ctx, "REQUEST_FAILED")

    @staticmethod
    def _parse(raw, action):
        if (type(raw) is not dict or set(raw) != _HEADER or type(raw["schema_version"]) is not int or raw["schema_version"] != 1
                or raw["platform"] != "douyin" or raw["source"] != "owned_cdp_mst_join" or raw["delivery_contract"] != CDP_DELIVERY_CONTRACT
                or raw["action"] != action or raw["status"] not in _STATUSES or not _identifier(raw["document_epoch"])
                or any(type(raw[k]) is not bool for k in ("private_payload", "readonly", "text_exported", "can_send", "account_verified",
                    "source_verified", "document_matches", "active", "loaded_id_exclusion_verified"))
                or raw["private_payload"] is not True or raw["readonly"] is not True or raw["text_exported"] is not False or raw["can_send"] is not False
                or not _integer(raw["loaded_id_count"], 32768) or type(raw["diagnostics"]) is not list
                or len(raw["diagnostics"]) > 16 or any(type(x) is not str or x not in _DIAGNOSTICS for x in raw["diagnostics"])):
            raise ValueError("cdp_join_result_unverified")
        return raw

    def _received(self, sid, ctx, token, action, raw):
        if self._contexts.get(sid) is not ctx or ctx.request is not token:
            return
        ctx.request = None
        try:
            if self.clock() - ctx.request_at >= self.timeout:
                raise ValueError("expired")
            data = self._parse(raw, action)
            if action == "stop":
                if data["status"] != "STOPPED" or data["active"] is not False:
                    raise ValueError("cleanup")
                ctx.run, ctx.stopping, ctx.ready = None, False, False
                ctx.owner_token = uuid.uuid4().hex
                self._publish(sid, "STOPPED", "OWNED_SLOT_STOPPED")
                self.cleanup_finished.emit(sid)
                return
            if not self._valid(sid, ctx) or not all(data[k] for k in ("account_verified", "source_verified", "document_matches")) or data["diagnostics"]:
                raise ValueError("scope")
            if action == "preflight":
                if data["status"] != "READY" or data["active"] or data["loaded_id_exclusion_verified"] or data["event"] is not None:
                    raise ValueError("preflight")
                ctx.renderer_epoch, ctx.ready = data["document_epoch"], True
                self._publish(sid, "READY", "PREFLIGHT_READY")
                return
            run = ctx.run
            if run is None or not run.active or data["document_epoch"] != ctx.renderer_epoch or data["active"] is not True or data["loaded_id_exclusion_verified"] is not True:
                raise ValueError("run")
            if self.current_scope(sid)[0] != run.scope:
                raise ValueError("scope")
            if action == "start":
                if data["status"] != "STARTED" or data["event"] is not None:
                    raise ValueError("start")
                # Scan first, then take the actual core receive HWM. Parsed
                # signals may lag behind an async observer account check, so
                # ctx.last_sequence alone is not a trustworthy cut.
                watermark = self._read_watermark(ctx.watermark_provider, ctx.lease, ctx.last_sequence)
                if watermark is None:
                    raise ValueError("transport_watermark")
                run.cut, ctx.last_sequence, run.acknowledged = watermark, watermark, True
                self.baseline.emit(sid, run.token, StoreCohort(run.scope, ctx.generation, self.clock(),
                    source="verified_nonreplaying_registration_cut", baseline_kind="nonreplaying_registration_cut",
                    registration_sequence=run.cut, generation_verified=True, delivery_contract=CDP_DELIVERY_CONTRACT))
            elif action == "join":
                if data["status"] not in {"JOINED", "PENDING", "BUSY", "EXCLUDED"} or not ctx.queue:
                    raise ValueError("join")
                received_at, expected = ctx.queue[0]
                # An in-flight renderer request does not extend the pending
                # candidate's independent five-second association deadline.
                if not 0 <= self.clock() - received_at < 5:
                    ctx.queue.popleft()
                    self._publish(sid, "ACTIVE", "JOIN_EXPIRED")
                    self.status.emit(sid, run.token, "READY")
                    return
                if data["status"] in {"JOINED", "EXCLUDED"}:
                    ctx.queue.popleft()
                if data["status"] == "JOINED":
                    e = data["event"]
                    if (type(e) is not dict or set(e) != {"shop_id", "buyer_id", "conversation_id", "message_id", "sequence"}
                            or any(not _identifier(e[k]) for k in ("shop_id", "buyer_id", "conversation_id", "message_id"))
                            or (e["shop_id"], e["conversation_id"], e["message_id"], e["sequence"]) !=
                            (run.scope.shop_id, expected["conversation_id"], expected["message_id"], expected["sequence"])
                            or not _integer(e["sequence"]) or not run.cut < e["sequence"] <= ctx.last_sequence):
                        raise ValueError("event")
                    if expected["wire_buyer_id"] is not None and e["buyer_id"] != expected["wire_buyer_id"]:
                        raise ValueError("wire_buyer_conflict")
                    if e["message_id"] not in ctx.joined:
                        if len(ctx.joined) >= 4096:
                            raise ValueError("capacity")
                        ctx.joined.add(e["message_id"])
                        event = StoreInboundEvent(run.scope, ctx.generation, StoreMessageRef(e["buyer_id"], e["conversation_id"], e["message_id"]), self.clock(),
                            source="verified_cdp_text_delivery", message_identity_verified=True, association_verified=True, direction_verified=True,
                            generation_verified=True, direction="buyer", registration_sequence=e["sequence"], delivery_contract=CDP_DELIVERY_CONTRACT,
                            cdp_delivery_verified=True, protocol_buyer_verified=True, loaded_id_exclusion_verified=True)
                        self.event.emit(sid, run.token, event)
                elif data["event"] is not None:
                    raise ValueError("unexpected_event")
            elif action == "poll" and (data["status"] not in {"ACTIVE", "BUSY"} or data["event"] is not None):
                raise ValueError("poll")
            if self._valid(sid, ctx) and ctx.run is run and run.active:
                self._publish(sid, "ACTIVE", "CDP_TEXT_DELIVERY_READY")
                self.status.emit(sid, run.token, "READY")
        except Exception:
            self._retire(sid, ctx, "SOURCE_UNVERIFIED")

    def _retire(self, sid, ctx, reason):
        if self._contexts.get(sid) is not ctx:
            return
        ctx.ready = False
        ctx.queue.clear()
        run = ctx.run
        if run is not None:
            run.active = False
        if ctx.stopping:
            # Repeated OFF/dispose must not revoke the one exact cleanup ACK
            # already in flight or emit another synchronous stop notification.
            return
        ctx.request = None  # revoke late callbacks before cleanup dispatch
        if run is None:
            self._publish(sid, "UNAVAILABLE", reason)
            return
        # Qt subscribers can synchronously call stop/tick again. Reserve the
        # original cleanup before any notification, so they see one pending
        # stop rather than an unstarted cleanup or a second delivery request.
        ctx.stopping = True
        self._request(sid, ctx, "stop")
        if self._contexts.get(sid) is ctx and ctx.run is run and ctx.stopping:
            self._publish(sid, "STOPPING" if ctx.request is not None else "ERROR",
                          reason if ctx.request is not None else "CLEANUP_UNCONFIRMED")
        # A synchronous ACK may already have cleared/replaced the context. It
        # must not be overwritten as STOPPING; this token still retires once.
        self.status.emit(sid, run.token, "STOPPED")

    def stop(self, sid, run_token):
        self._thread()
        ctx = self._contexts.get(sid)
        if ctx is None or ctx.run is None or ctx.run.token is not run_token:
            return False
        self._retire(sid, ctx, "EXPLICIT_STOP")
        return True

    def tick(self):
        self._thread()
        for sid, ctx in tuple(self._contexts.items()):
            if ctx.request is not None:
                if self.clock() - ctx.request_at >= self.timeout:
                    if ctx.stopping:
                        ctx.request = None
                        self._publish(sid, "ERROR", "CLEANUP_UNCONFIRMED")
                    else:
                        self._retire(sid, ctx, "REQUEST_TIMEOUT")
                continue
            if self._disposed or ctx.stopping:
                # Self-heal: an unconfirmed cleanup leaves the old subscription
                # ambiguous. Once the page is usable again, retry the stop so a
                # later transport attach cannot double-deliver. The preflight
                # active=False gate remains the final double-delivery guard.
                if (ctx.stopping and ctx.request is None and not self._disposed
                        and self._owned(sid) is not None):
                    ctx.stopping = False
                    self._retire(sid, ctx, "STOP_RETRY")
                continue
            if not self._valid(sid, ctx):
                self._retire(sid, ctx, "SCOPE_CHANGED")
                continue
            if ctx.run is not None and ctx.run.active and ctx.run.acknowledged:
                while ctx.queue and self.clock() - ctx.queue[0][0] >= 5:
                    ctx.queue.popleft()
                    self._publish(sid, "ACTIVE", "JOIN_EXPIRED")
                self._request(sid, ctx, "join" if ctx.queue else "poll", ctx.queue[0][1] if ctx.queue else None)
            elif self._preflight and not ctx.ready and ctx.run is None:
                self._request(sid, ctx, "preflight")

    def dispose(self):
        self._thread()
        if self._disposed:
            return
        self._disposed = True
        self.timer.stop()
        for sid, ctx in tuple(self._contexts.items()):
            self._retire(sid, ctx, "DISPOSED")
