"""Default-off V5 binary source. Private core frames -> decoder -> owned MST.

No socket, model, database or sender lives here. The decoder's request number
is never a receipt sequence or an official message ID. Only a current private
join can return an independent official server ID for the original core frame.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import copy
import json
import math
from pathlib import Path
import time
import uuid

from PyQt6.QtCore import QTimer

from core.reception_cdp_ingress import CdpTransportEnvelope, MAX_FRAME_BYTES
from core.reception_ingress import OwnedIngressScope, _identifier
from core.reception_store_dispatch import (CDP_BINARY_DELIVERY_CONTRACT, StoreCohort,
    StoreInboundEvent, StoreMessageRef)
from ui.reception_store_cdp_source import OwnedStoreCdpSource, _HEADER, _STATUSES, _DIAGNOSTICS, _integer
from ui.reception_store_runtime import SOURCE_CAPABILITY_CDP_BINARY_V5


_SOURCE = Path(__file__).resolve().parents[1] / "core/reception_douyin_binary_join.js"
_CANDIDATE = frozenset({"client_message_id", "shop_id", "sender_role", "security_conversation_id",
    "security_biz_conversation_id", "wire_type", "content"})
_TOTAL_TIMEOUT = 8.0
_MAX_BUFFERED = 32
_MAX_BUFFERED_BYTES = 1048576
_DIAG_STAGES = ("held", "decoding", "joining", "other")
_AGE_BUCKETS = ("lt1", "1_5", "5_8", "gte8", "negative", "unverified")
_DIAG_COUNTS = ("receipt", "receipt_verified", "precut", "buffered", "decode_submitted", "decode_callbacks",
    "decode_unknown", "decode_candidates", "join_submitted", "join_callbacks", "joined", "pending", "busy", "excluded",
    "deadline_checks", "deadline_failed", "pending_checks", "pending_failed", "first_failures_dropped", "expired")


def _candidate(raw):
    if (type(raw) is not dict or set(raw) != _CANDIDATE
            or any(not _identifier(raw[k]) for k in ("client_message_id", "shop_id", "security_conversation_id", "security_biz_conversation_id"))
            or raw["sender_role"] != "1" or raw["wire_type"] != "text"
            or raw["security_conversation_id"] != raw["security_biz_conversation_id"]
            or type(raw["content"]) is not str or not raw["content"].strip()):
        return False
    try:
        return len(raw["content"].encode("utf-8")) <= 16000
    except UnicodeError:
        return False


def build_binary_join_script(action, cfg, candidate=None, *, reader_source=None, account_script=None):
    """Fixed owned helper only; wire values are JSON data, never source code."""
    if (type(action) is not str or action not in {"preflight", "start", "poll", "join", "stop"}
            or type(cfg) is not dict or set(cfg) != {"shopId", "operatorId", "ownerToken", "documentEpoch", "leaseMs"}
            or not all(_identifier(cfg[k]) for k in ("shopId", "operatorId", "ownerToken"))
            or len(cfg["ownerToken"]) != 32 or any(c not in "0123456789abcdef" for c in cfg["ownerToken"])
            or (cfg["documentEpoch"] is None and action != "preflight")
            or (cfg["documentEpoch"] is not None and not _identifier(cfg["documentEpoch"]))
            or not _integer(cfg["leaseMs"], 300000) or cfg["leaseMs"] < 1000):
        raise ValueError("binary_join_arguments_unverified")
    if action == "join":
        if (type(candidate) is not dict or set(candidate) != _CANDIDATE | {"sequence"}
                or not _candidate({k: candidate[k] for k in _CANDIDATE})
                or not _integer(candidate["sequence"]) or candidate["sequence"] < 1):
            raise ValueError("binary_join_candidate_unverified")
    elif candidate is not None:
        raise ValueError("binary_join_candidate_unverified")
    if account_script is None:
        from core.reception_dom import build_account_identity_script
        account_script = build_account_identity_script("douyin")
    source = _SOURCE.read_text("utf-8") if reader_source is None else reader_source
    return ("/* owned_cdp_binary_join:" + action + " */(()=>{'use strict';const cfg="
        + json.dumps(cfg, ensure_ascii=True, allow_nan=False) + ";"
        + ("cfg.documentEpoch=String(performance.timeOrigin);" if action == "preflight" else "")
        + "const own=(o,k)=>{if(!o||typeof o!=='object')return;const d=Object.getOwnPropertyDescriptor(o,k);"
          "return d&&Object.hasOwn(d,'value')?d.value:undefined;};try{const r=(" + source + ")(" + json.dumps(action)
        + ",cfg," + json.dumps(candidate, ensure_ascii=True, allow_nan=False) + ",()=>" + account_script + ");"
          "if(own(r,'schema_version')!==1||own(r,'platform')!=='douyin'||own(r,'source')!=='owned_cdp_mst_binary_join'||"
          "own(r,'delivery_contract')!==" + json.dumps(CDP_BINARY_DELIVERY_CONTRACT) + "||own(r,'action')!==" + json.dumps(action) + ")return null;"
          "const status=own(r,'status'),epoch=own(r,'document_epoch'),count=own(r,'loaded_id_count');"
          "if(!" + json.dumps(sorted(_STATUSES)) + ".includes(status)||typeof epoch!=='string'||epoch.length>32||"
          "!/^\\d+(?:\\.\\d+)?$/.test(epoch)||!Number.isInteger(count)||count<0||count>32768)return null;"
          "const o={schema_version:1,platform:'douyin',source:'owned_cdp_mst_binary_join',delivery_contract:"
        + json.dumps(CDP_BINARY_DELIVERY_CONTRACT) + ",action:" + json.dumps(action) + ",status,document_epoch:epoch,loaded_id_count:count};"
          "for(const k of ['private_payload','readonly','text_exported','can_send','account_verified','source_verified',"
          "'document_matches','active','loaded_id_exclusion_verified']){const v=own(r,k);if(typeof v!=='boolean')return null;o[k]=v;}"
          "const d=own(r,'diagnostics');o.diagnostics=[];if(!Array.isArray(d)||d.length>16)return null;"
          "for(let i=0;i<d.length;i++){const v=own(d,String(i));o.diagnostics.push("
        + json.dumps(sorted(_DIAGNOSTICS)) + ".includes(v)?v:'CDP_JOIN_READ_UNVERIFIED');}"
          "o.event=null;const e=own(r,'event');if(e!==null&&e!==undefined){o.event={};"
          "for(const k of ['shop_id','buyer_id','conversation_id','message_id','sequence']){const v=own(e,k);"
          "o.event[k]=(typeof v==='string'||typeof v==='number')?v:null;}}return o;}catch(_){return null;}})()")


@dataclass(repr=False)
class _PendingBinary:
    sid: str
    context: object
    run: object
    frame: CdpTransportEnvelope
    scope: OwnedIngressScope
    deadline: float
    stage: str = "held"
    candidate: dict | None = None
    diagnostic_failed: bool = False
    diagnostic_age_bucket: str = "unverified"
    diagnostic_expired: bool | None = None

    def __repr__(self):
        return "PendingBinary(private=True, can_send=False)"


SOURCE_RUN_RETIRE_REASONS = frozenset({"BINARY_SCOPE_OR_DEADLINE", "BINARY_RESULT_STALE",
    "BINARY_CANDIDATE_UNVERIFIED", "BINARY_DEADLINE_EXPIRED", "BINARY_BUFFER_CAPACITY",
    "BINARY_DECODER_REJECTED", "BINARY_DECODER_FAILED", "REQUEST_FAILED", "SOURCE_UNVERIFIED",
    "REQUEST_TIMEOUT", "SCOPE_CHANGED", "TRANSPORT_REPLACED", "OWNED_PAGE_CHANGED",
    "EXPLICIT_STOP", "STOP_RETRY", "DISPOSED", "SESSION_RELEASED", "QUEUE_CAPACITY",
    "SOURCE_RETIRE_UNREPORTED"})
SOURCE_RUN_REQUEST_ACTIONS = frozenset({"none", "preflight", "start", "join", "poll", "stop", "UNREPORTED"})
SOURCE_RUN_RESPONSE_ACTIONS = frozenset({"preflight", "start", "join", "poll", "stop", "NOT_OBSERVED", "UNREPORTED"})
SOURCE_RUN_RESPONSE_STATUSES = frozenset(_STATUSES) | {"NOT_OBSERVED", "UNREPORTED"}
SOURCE_RUN_RESPONSE_DIAGNOSTICS = _DIAGNOSTICS | {"NONE", "NOT_OBSERVED", "UNREPORTED"}
_SOURCE_RUN_NONFAILURE_REASONS = frozenset({"EXPLICIT_STOP", "DISPOSED", "SESSION_RELEASED"})


class OwnedStoreBinarySource(OwnedStoreCdpSource):
    """MRO-compatible owned source; explicit attachment and start only.

    The existing transport manager may precede this class in an MRO. All
    ownership/context checks are inherited; all business headers/events are V5.
    Buffered bytes include held, decoding and joining frames, never just Node's
    four slots. No callback resets the original receipt's eight-second limit.
    """
    _delivery_contract = CDP_BINARY_DELIVERY_CONTRACT
    _join_source = "owned_cdp_mst_binary_join"
    _reader_path = _SOURCE
    _source_capability = SOURCE_CAPABILITY_CDP_BINARY_V5
    _ready_reason = "CDP_BINARY_DELIVERY_READY"

    def __init__(self, host, *, decoder, owns_decoder=True, autostart=False, clock=time.monotonic,
                 timeout=8.0, lease_ms=30000, reader_source=None, account_script=None):
        if type(owns_decoder) is not bool or not callable(getattr(decoder, "submit", None)):
            raise ValueError("binary_decoder_unverified")
        for name in ("capacity_changed", "failure", "finished"):
            if not callable(getattr(getattr(decoder, name, None), "connect", None)):
                raise ValueError("binary_decoder_unverified")
        source = self._reader_path.read_text("utf-8") if reader_source is None else reader_source
        self.decoder, self._owns_decoder = decoder, owns_decoder
        self._binary_pending, self._binary_bytes = OrderedDict(), 0
        self._binary_pumping = self._decoder_failed = self._decoder_dispose_started = False
        self._binary_cleanup, self._binary_blocked, self._binary_official = {}, set(), {}
        self._binary_unconfirmed_at = {}
        self._binary_disposing = False
        self._source_run_retire_records, self._source_run_retire_sequence = {}, 0
        self._binary_diagnostics = {"schema_version": 1, "scope": "source_instance", "failure_limit": 16,
            "counts": dict.fromkeys(_DIAG_COUNTS, 0), "first_failures": [],
            "age_checks": {stage: dict.fromkeys(_AGE_BUCKETS, 0) for stage in _DIAG_STAGES}}
        super().__init__(host, autostart=False, clock=clock, timeout=timeout, lease_ms=lease_ms,
                         reader_source=source, account_script=account_script)
        self.binary_cleanup_timer = QTimer(self._signals)
        self.binary_cleanup_timer.setInterval(100)
        self.binary_cleanup_timer.timeout.connect(self._cleanup_check)
        decoder.capacity_changed.connect(self._capacity_changed)
        decoder.failure.connect(self._decoder_failure)
        decoder.finished.connect(self._decoder_finished)
        try:
            state = decoder.metadata()
            if (type(state) is not dict or state.get("closed") is not False
                    or type(state.get("counts")) is not dict or type(state["counts"].get("failures")) is not int
                    or state["counts"].get("failures") != 0):
                self._decoder_failure("DECODER_UNAVAILABLE")
        except Exception:
            self._decoder_failure("DECODER_UNAVAILABLE")
        if autostart:
            self.start_preflight()

    def capability(self, sid):
        if self._decoder_failed or sid in self._binary_blocked or not self._decoder_ready():
            return None
        try:
            self.current_scope(sid)
            return copy.deepcopy(self._source_capability)
        except Exception:
            return None

    def start(self, sid, run_token):
        if self._disposed or self._decoder_failed or sid in self._binary_blocked or not self._decoder_ready():
            return False
        self._binary_cleanup.pop(sid, None)
        return super().start(sid, run_token)

    def accept_frame(self, *args, **kwargs):
        return False  # V4 text is never relabelled as V5 binary.

    def _publish(self, sid, phase, reason):
        previous, ctx = self.states.get(sid, {}), self._contexts.get(sid)
        self.states[sid] = {"phase": phase, "reason": reason, "contract": self._delivery_contract,
            "can_send": False, "ready": bool(ctx and ctx.ready and not self._decoder_failed and sid not in self._binary_blocked and self._decoder_ready()),
            "last_frame_sequence": ctx.last_sequence if ctx else 0,
            "pending_count": sum(item.sid == sid for item in self._binary_pending.values()),
            "joined_events": len(ctx.joined) if ctx else 0}
        if previous != self.states[sid]:
            self.capability_changed.emit(sid)

    def metadata(self, sid):
        result = dict(self.states.get(sid, {"phase": "OFF", "reason": "NOT_ATTACHED", "contract": self._delivery_contract,
            "can_send": False, "ready": False, "last_frame_sequence": 0, "pending_count": 0, "joined_events": 0}))
        result.update(buffered_frames=len(self._binary_pending), buffered_bytes=self._binary_bytes,
            decoder_failed=self._decoder_failed, binary_cleanup_done=self._binary_cleanup.get(sid, {}).get("done", False),
            binary_cleanup_confirmed=self._binary_cleanup.get(sid, {}).get("confirmed", False),
            diagnostics=copy.deepcopy(self._binary_diagnostics),
            source_run_retirement=self._source_run_retirement(sid),
            startup_retry=self._startup_retry_metadata(sid))
        return result

    def _startup_retry_metadata(self, sid):
        """Current actor proof only; diagnostic retirement history is not authority."""
        ctx = self._contexts.get(sid)
        run = getattr(ctx, "startup_retry_run", None)
        if run is None or ctx.run is not None and ctx.run is not run:
            return None
        return {"schema_version": 1, "run_key": ctx.startup_retry_key,
            "generation": ctx.generation,
            "cache_rejected_before_baseline": (getattr(ctx, "startup_cache_rejected", False) is True
                and run.acknowledged is False and run.active is False and run.cut is None
                and not ctx.queue and not ctx.joined
                and not any(item.context is ctx for item in self._binary_pending.values()))}

    def _startup_cache_rejected(self, sid, ctx, data):
        """Recognize only a parsed start refusal before a renderer slot/baseline exists."""
        run = ctx.run
        return (ctx.request_action == "start" and run is not None
            and getattr(ctx, "startup_retry_run", None) is run
            and run.active is True and run.acknowledged is False and run.cut is None
            and ctx.ready is True and ctx.stopping is False
            and not ctx.queue and not ctx.joined
            and not any(item.context is ctx for item in self._binary_pending.values())
            and data["status"] == "BLOCKED" and data["diagnostics"] == ["CDP_JOIN_CACHE_NOT_READY"]
            and data["account_verified"] is True and data["document_matches"] is True
            and data["document_epoch"] == ctx.renderer_epoch and data["active"] is False
            and data["loaded_id_exclusion_verified"] is False and data["loaded_id_count"] == 0
            and data["event"] is None and self._decoder_ready()
            and self.current_scope(sid) == (run.scope, ctx.generation))

    def _track_source_run(self, sid, ctx):
        """Diagnostic identity only; never read ownership or authorize a run."""
        if self._contexts.get(sid) is not ctx or ctx.run is None:
            return None
        record = self._source_run_retire_records.get(sid)
        if record is None or record["_context"] is not ctx or record["_run"] is not ctx.run:
            if sid not in self._source_run_retire_records and len(self._source_run_retire_records) >= 64:
                # Only diagnostic history of a no-longer-held context is evicted.
                stale = next((key for key, value in self._source_run_retire_records.items()
                    if self._contexts.get(key) is not value["_context"]), None)
                if stale is None:
                    return None
                self._source_run_retire_records.pop(stale, None)
            self._source_run_retire_sequence = min(1000000000, self._source_run_retire_sequence + 1)
            record = {"_context": ctx, "_run": ctx.run, "run_sequence": self._source_run_retire_sequence,
                      "retire_count": 0, "first_retire": None, "first_failure": None}
            self._source_run_retire_records[sid] = record
        return record

    def _record_source_retirement(self, sid, ctx, reason, *, response=None,
                                  response_action=None, response_observed=False):
        """Freeze trusted local fields before cleanup/signals can change them."""
        try:
            record = self._track_source_run(sid, ctx)
            if record is None:
                return
            reason = reason if type(reason) is str and reason in SOURCE_RUN_RETIRE_REASONS else "SOURCE_RETIRE_UNREPORTED"
            action = ctx.request_action
            action = (action if type(action) is str and action in SOURCE_RUN_REQUEST_ACTIONS else
                      "none" if type(action) is str and action == "" else "UNREPORTED")
            # Only this callback's existing result is inspected, never an older
            # successful poll or a new page/ownership/clock read. These codes
            # describe a response; they are not a source verification proof.
            observed = response_observed is True
            status, diagnostic, reply_action = "NOT_OBSERVED", "NOT_OBSERVED", "NOT_OBSERVED"
            if observed:
                reply_action = (response_action if type(response_action) is str
                    and response_action in SOURCE_RUN_RESPONSE_ACTIONS else "UNREPORTED")
                status, diagnostic = "UNREPORTED", "UNREPORTED"
                if type(response) is dict:
                    value = response.get("status")
                    status = value if type(value) is str and value in _STATUSES else "UNREPORTED"
                    values = response.get("diagnostics")
                    if type(values) is list:
                        if not values:
                            diagnostic = "NONE"
                        elif type(values[0]) is str and values[0] in _DIAGNOSTICS:
                            diagnostic = values[0]
            row = {"stage": "SOURCE_RETIRE", "reason": reason, "request_action": action,
                "response_observed": observed, "response_action": reply_action,
                "response_status": status, "first_diagnostic": diagnostic,
                "run_sequence": record["run_sequence"], "run_present": ctx.run is not None,
                "run_active": ctx.run.active is True, "run_acknowledged": ctx.run.acknowledged is True,
                "context_ready": ctx.ready is True, "context_stopping": ctx.stopping is True,
                "request_pending": ctx.request is not None,
                "queue_count": min(1000000000, len(ctx.queue)),
                "binary_pending_count": min(1000000000, sum(item.context is ctx for item in self._binary_pending.values()))}
            record["retire_count"] = min(1000000000, record["retire_count"] + 1)
            if record["first_retire"] is None:
                record["first_retire"] = row
            if record["first_failure"] is None and reason not in _SOURCE_RUN_NONFAILURE_REASONS:
                record["first_failure"] = row
        except Exception:
            pass  # Diagnostic failure cannot alter the original retirement.

    def _source_run_retirement(self, sid):
        record = self._source_run_retire_records.get(sid)
        current = self._contexts.get(sid)
        return {"schema_version": 1, "scope": "source_run", "diagnostic_only": True, "values_redacted": True,
            "run_sequence": record["run_sequence"] if record else 0,
            "current_run": bool(record and current is record["_context"] and current.run is record["_run"]),
            "retire_count": record["retire_count"] if record else 0,
            "first_retire": copy.deepcopy(record["first_retire"]) if record else None,
            "first_failure": copy.deepcopy(record["first_failure"]) if record else None}

    def last_failure(self, sid):
        """Detached diagnostic only; this value never participates in recovery."""
        return self._source_run_retirement(sid)["first_failure"]

    def _diagnostic_count(self, name):
        counts = self._binary_diagnostics["counts"]
        counts[name] = min(1000000000, counts[name] + 1)

    def _diagnostic_failure(self, item, kind, valid, *, measured=False):
        """Trusted RAM flags only. Never call a guard, clock or account API."""
        if type(item) is not _PendingBinary or item.diagnostic_failed:
            return
        item.diagnostic_failed = True
        rows = self._binary_diagnostics["first_failures"]
        if len(rows) >= 16:
            self._diagnostic_count("first_failures_dropped")
            return
        ctx, run = item.context, item.run
        flag = lambda value: value if type(value) is bool else None
        rows.append({"kind": kind if kind in {"DEADLINE_FALSE", "PENDING_LIVE_FALSE", "PENDING_LIVE_ERROR"} else "DIAGNOSTIC_UNVERIFIED",
            "stage": item.stage if item.stage in _DIAG_STAGES else "other",
            "existing_guard_valid": flag(valid), "age_measured_this_check": measured,
            "age_bucket": item.diagnostic_age_bucket if measured else "not_measured",
            "deadline_expired": item.diagnostic_expired if measured else None,
            "flags": {"disposed": flag(self._disposed), "decoder_failed": flag(self._decoder_failed),
                "pending_registered": self._binary_pending.get(id(item.frame)) is item,
                "context_current": self._contexts.get(item.sid) is ctx, "run_current": ctx.run is run,
                "run_active": flag(run.active), "run_acknowledged": flag(run.acknowledged),
                "context_ready": flag(ctx.ready), "context_stopping": flag(ctx.stopping)}})

    def _deadline(self, item, *, _record_failure=True):
        try:
            now = self.clock()
            valid = type(now) in (int, float) and math.isfinite(now) and item.frame.received_monotonic <= now < item.deadline
        except Exception:
            now, valid = None, False
        # Reuse this existing clock read; no timing call is introduced.
        self._diagnostic_count("deadline_checks")
        if type(item) is not _PendingBinary:
            return valid
        age = now - item.frame.received_monotonic if type(now) in (int, float) and math.isfinite(now) else None
        bucket = ("unverified" if age is None else "negative" if age < 0 else "lt1" if age < 1 else
                  "1_5" if age < 5 else "5_8" if age < 8 else "gte8")
        item.diagnostic_age_bucket = bucket
        item.diagnostic_expired = None if age is None else now >= item.deadline
        stage = item.stage if item.stage in _DIAG_STAGES else "other"
        ages = self._binary_diagnostics["age_checks"][stage]
        ages[bucket] = min(1000000000, ages[bucket] + 1)
        if not valid:
            self._diagnostic_count("deadline_failed")
            if _record_failure:
                self._diagnostic_failure(item, "DEADLINE_FALSE", None, measured=True)
        return valid

    def _pending_local(self, item, ctx, run):
        return (not self._disposed and not self._decoder_failed and self._decoder_ready()
            and self._binary_pending.get(id(item.frame)) is item
            and self._contexts.get(item.sid) is ctx and ctx.run is run and run.active and run.acknowledged
            and ctx.ready and not ctx.stopping and item.scope == ctx.transport_scope
            and item.frame.lease is ctx.lease and run.cut is not None and run.cut < item.frame.sequence <= ctx.last_sequence)

    def _pending_owned(self, item):
        ctx, run = item.context, item.run
        return (self._pending_local(item, ctx, run)
            and self.current_scope(item.sid)[0] == run.scope
            and self._pending_local(item, ctx, run))

    def _pending_state(self, item):
        self._diagnostic_count("pending_checks")
        try:
            ctx, run = item.context, item.run
            # current_scope already performs a fresh _valid ownership proof.
            # Recheck local revocation after its IO, without taking it twice.
            valid = self._pending_owned(item)
            result = valid and self._deadline(item, _record_failure=False)  # clock after every ownership IO
            if valid and not self._pending_local(item, ctx, run):
                valid, result = False, False
            if not result:
                self._diagnostic_count("pending_failed")
                self._diagnostic_failure(item, "PENDING_LIVE_FALSE", valid, measured=valid is True)
            return ("LIVE" if result else "STALE" if not valid else
                    "EXPIRED" if item.diagnostic_expired is True else "INVALID")
        except Exception:
            self._diagnostic_count("pending_failed")
            self._diagnostic_failure(item, "PENDING_LIVE_ERROR", None)
            return "STALE"

    def _pending_live(self, item):
        return self._pending_state(item) == "LIVE"

    def _expire_pending(self, item):
        if self._binary_pending.get(id(item.frame)) is not item:
            return
        ctx = item.context
        # A dispatched join belongs to this exact item, never the next queue head.
        if getattr(ctx, "binary_request_item", None) is item:
            ctx.request, ctx.binary_request_item = None, None
        self._diagnostic_count("expired")
        self._release(item)
        self._publish(item.sid, "ACTIVE", "BINARY_FRAME_EXPIRED")

    def _keep_pending(self, item, *, defer_decoding=False):
        if self._binary_pending.get(id(item.frame)) is not item:
            return False  # A synchronous callback already settled this item.
        state = self._pending_state(item)
        if state == "LIVE":
            return True
        if state == "EXPIRED":
            # Keep the in-flight request registered until Node's exact response
            # is consumed, or its conservative no-response timeout closes it.
            if not (defer_decoding and item.stage == "decoding"):
                self._expire_pending(item)
        elif self._contexts.get(item.sid) is item.context and item.context.run is item.run:
            self._retire(item.sid, item.context, "BINARY_SCOPE_OR_DEADLINE")
        return False

    def _decoder_guard(self, item):
        try:
            if self._pending_owned(item):
                return True
        except Exception:
            pass
        if self._contexts.get(item.sid) is item.context and item.context.run is item.run:
            self._retire(item.sid, item.context, "BINARY_SCOPE_OR_DEADLINE")
        return False

    def _decode_expired(self, item, frame, scope):
        if self._binary_pending.get(id(item.frame)) is not item or item.stage != "decoding":
            return
        if frame is not item.frame or scope != item.scope:
            self._retire(item.sid, item.context, "BINARY_RESULT_STALE")
            return
        if self._pending_state(item) == "EXPIRED":
            self._expire_pending(item)
            self._pump_decoder()
        else:
            self._retire(item.sid, item.context, "BINARY_RESULT_STALE")

    def accept_binary_frame(self, frame, raw_transport_scope):
        self._thread()
        self._diagnostic_count("receipt")
        if self._disposed or self._decoder_failed or type(raw_transport_scope) is not OwnedIngressScope:
            return False
        sid, scope = raw_transport_scope.session_id, raw_transport_scope
        ctx = self._contexts.get(sid)
        if (ctx is None or not self._valid(sid, ctx) or scope != ctx.transport_scope or type(frame) is not CdpTransportEnvelope
                or frame.lease is not ctx.lease or frame.status != "DIAGNOSTIC" or frame.reason != "BINARY_UNVERIFIED"
                or frame.data_type != "binary" or type(frame.opcode) is not int or frame.opcode != 2
                or type(frame.binary_payload) is not bytes or type(frame.payload) is not str or frame.payload != ""
                or not _integer(frame.payload_bytes, MAX_FRAME_BYTES) or len(frame.binary_payload) != frame.payload_bytes
                or not _integer(frame.sequence) or frame.sequence < 1 or frame.sequence <= ctx.last_sequence
                or self._read_watermark(ctx.watermark_provider, ctx.lease, frame.sequence) is None
                or type(frame.received_monotonic) not in (int, float) or not math.isfinite(frame.received_monotonic)):
            return False
        self._diagnostic_count("receipt_verified")
        ctx.last_sequence = frame.sequence  # Receipt entry, never completion order.
        run = ctx.run
        if run is None or not run.active or not run.acknowledged or run.cut is None or frame.sequence <= run.cut:
            self._diagnostic_count("precut")
            self._publish(sid, "OFF" if run is None else "STARTING", "FRAME_BEFORE_CUT")
            return False
        item = _PendingBinary(sid, ctx, run, frame, scope, frame.received_monotonic + _TOTAL_TIMEOUT)
        if not self._deadline(item):
            if item.diagnostic_expired is True:
                self._diagnostic_count("expired")
                self._publish(sid, "ACTIVE", "BINARY_FRAME_EXPIRED")
            else:
                self._retire(sid, ctx, "BINARY_DEADLINE_EXPIRED")
            return False
        if len(self._binary_pending) >= _MAX_BUFFERED or self._binary_bytes + frame.payload_bytes > _MAX_BUFFERED_BYTES:
            self._retire(sid, ctx, "BINARY_BUFFER_CAPACITY")
            return False
        self._binary_pending[id(frame)] = item
        self._binary_bytes += frame.payload_bytes
        self._diagnostic_count("buffered")
        self._publish(sid, "ACTIVE", "BINARY_BUFFERED")
        self._pump_decoder()
        return self._binary_pending.get(id(frame)) is item or (ctx.run is run and run.active)

    def _release(self, item):
        if self._binary_pending.get(id(item.frame)) is item:
            self._binary_pending.pop(id(item.frame))
            self._binary_bytes -= item.frame.payload_bytes
            item.candidate = None
        ctx = item.context
        if ctx.queue:
            ctx.queue = type(ctx.queue)(pending for pending in ctx.queue if pending is not item)

    def _capacity(self):
        value = self.decoder.capacity_available
        if type(value) is not int or not 0 <= value <= 4:
            raise ValueError("binary_decoder_capacity_unverified")
        return value

    def _decoder_ready(self):
        try:
            readiness = getattr(self.decoder, "readiness_metadata", None)
            data = readiness() if callable(readiness) else self.decoder.metadata()
            failures = data.get("counts", {}).get("failures") if type(data) is dict and type(data.get("counts")) is dict else None
            return (type(data) is dict and data.get("closed") is False and data.get("worker_ready") is True
                and type(failures) is int and failures == 0)
        except Exception:
            return False

    def _pump_decoder(self):
        if self._binary_pumping or self._disposed or self._decoder_failed:
            return
        self._binary_pumping = True
        try:
            for item in tuple(self._binary_pending.values()):
                if item.stage != "held":
                    continue
                if not self._keep_pending(item):
                    continue
                if self._capacity() == 0:
                    break
                item.stage = "decoding"  # before submit: synchronous callbacks are valid
                self._diagnostic_count("decode_submitted")
                accepted = self.decoder.submit(item.frame, item.scope,
                    guard=lambda p=item: self._decoder_guard(p),
                    on_result=lambda frame, scope, candidate, p=item: self._decoded(p, frame, scope, candidate),
                    on_expired=lambda frame, scope, p=item: self._decode_expired(p, frame, scope))
                if accepted is not True and self._binary_pending.get(id(item.frame)) is item:
                    item.stage = "held"
                    if accepted is not False or self._capacity() != 0:
                        self._retire(item.sid, item.context, "BINARY_DECODER_REJECTED")
                    break
        except Exception:
            self._decoder_failure("DECODER_FAILED")
        finally:
            self._binary_pumping = False

    def _decoded(self, item, frame, scope, candidate):
        self._diagnostic_count("decode_callbacks")
        if self._binary_pending.get(id(item.frame)) is not item or item.stage != "decoding":
            return
        if frame is not item.frame or scope != item.scope:
            self._retire(item.sid, item.context, "BINARY_RESULT_STALE")
            return
        if candidate is not None and (not _candidate(candidate) or candidate["shop_id"] != item.run.scope.shop_id):
            self._retire(item.sid, item.context, "BINARY_CANDIDATE_UNVERIFIED")
            return
        if not self._keep_pending(item):
            return
        if candidate is None:
            self._diagnostic_count("decode_unknown")
            self._release(item)
            self._publish(item.sid, "ACTIVE", "BINARY_FORMAT_UNVERIFIED")
            self._pump_decoder()
            return
        self._diagnostic_count("decode_candidates")
        item.candidate, item.stage = copy.deepcopy(candidate), "joining"
        item.context.queue.append(item)
        self._publish(item.sid, "ACTIVE", "BINARY_JOIN_PENDING")
        self._pump_decoder()

    def _request(self, sid, ctx, action, candidate=None):
        if action == "start":
            if (self._contexts.get(sid) is ctx and ctx.run is not None
                    and getattr(ctx, "startup_retry_run", None) is not ctx.run):
                ctx.startup_retry_run, ctx.startup_retry_key = ctx.run, uuid.uuid4().hex
                ctx.startup_cache_rejected = False
            try:
                self._track_source_run(sid, ctx)
            except Exception:
                pass
        if ctx.request is not None:
            return
        token = object()
        request_item = ctx.queue[0] if action == "join" and ctx.queue else None
        ctx.binary_request_item = request_item
        ctx.request, ctx.request_action, ctx.request_at = token, action, self.clock()
        cfg = {"shopId": ctx.owned[5], "operatorId": ctx.owned[6], "ownerToken": ctx.owner_token,
            "documentEpoch": None if action == "preflight" else ctx.renderer_epoch, "leaseMs": self.lease_ms}
        try:
            code = self._build_join_script(action, cfg, candidate, reader_source=self._reader, account_script=self._account)
            if action != "stop" and (self._disposed or not self._valid(sid, ctx)):
                raise ValueError("scope")
            if action == "join":
                if request_item is None or not ctx.queue or ctx.queue[0] is not request_item:
                    raise ValueError("candidate")
                if not self._keep_pending(request_item):
                    return
            if not self._request_deadline(ctx):
                raise ValueError("deadline")
            if action == "join" and not self._deadline(request_item):
                if request_item.diagnostic_expired is True:
                    self._expire_pending(request_item)
                    return
                raise ValueError("deadline")
            if action == "join":
                self._diagnostic_count("join_submitted")
            from ui.reception_native_input import run_owned_page_script
            run_owned_page_script(ctx.owned[1], code,
                lambda raw: self._received(sid, ctx, token, action, raw),
                timeout_ms=max(1, int(self.timeout * 1000)))
        except Exception:
            if ctx.request is token:
                ctx.request = None
            if action == "stop":
                self._unconfirmed(sid, ctx)
            else:
                self._retire(sid, ctx, "REQUEST_FAILED")

    def _request_deadline(self, ctx):
        try:
            age = self.clock() - ctx.request_at
            return math.isfinite(age) and 0 <= age < self.timeout
        except Exception:
            return False

    def _build_join_script(self, *args, **kwargs):
        return build_binary_join_script(*args, **kwargs)

    @classmethod
    def _parse(cls, raw, action):
        if (type(raw) is not dict or set(raw) != _HEADER or type(raw["schema_version"]) is not int or raw["schema_version"] != 1
                or raw["platform"] != "douyin" or raw["source"] != cls._join_source
                or raw["delivery_contract"] != cls._delivery_contract or raw["action"] != action
                or type(raw["status"]) is not str or raw["status"] not in _STATUSES or not _identifier(raw["document_epoch"])
                or any(type(raw[k]) is not bool for k in ("private_payload", "readonly", "text_exported", "can_send", "account_verified",
                    "source_verified", "document_matches", "active", "loaded_id_exclusion_verified"))
                or raw["private_payload"] is not True or raw["readonly"] is not True or raw["text_exported"] is not False or raw["can_send"] is not False
                or not _integer(raw["loaded_id_count"], 32768) or type(raw["diagnostics"]) is not list or len(raw["diagnostics"]) > 16
                or any(type(x) is not str or x not in _DIAGNOSTICS for x in raw["diagnostics"])):
            raise ValueError("binary_join_result_unverified")
        return raw

    def _candidate_event_matches(self, event, item):
        return event["conversation_id"] == item.candidate["security_conversation_id"]

    def _make_inbound_event(self, run, ctx, item, event, ref):
        return StoreInboundEvent(run.scope, ctx.generation, StoreMessageRef(*ref, event["message_id"]), item.frame.received_monotonic,
            source="verified_cdp_binary_delivery", message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, direction="buyer", registration_sequence=item.frame.sequence,
            delivery_contract=CDP_BINARY_DELIVERY_CONTRACT, cdp_binary_delivery_verified=True,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True)

    def _received(self, sid, ctx, token, action, raw):
        if action == "join":
            self._diagnostic_count("join_callbacks")
        if self._contexts.get(sid) is not ctx or ctx.request is not token:
            return
        request_item = getattr(ctx, "binary_request_item", None)
        ctx.request = None
        ctx.binary_request_item = None
        try:
            if action != "join" and not self._request_deadline(ctx):
                raise ValueError("deadline")
            data = self._parse(raw, action)
            if action == "stop":
                if data["status"] != "STOPPED" or data["active"] is not False or data["event"] is not None:
                    raise ValueError("cleanup")
                ctx.run, ctx.stopping, ctx.ready = None, False, False
                ctx.owner_token = uuid.uuid4().hex
                self._binary_cleanup[sid] = {"done": True, "confirmed": True}
                self._publish(sid, "STOPPED", "OWNED_SLOT_STOPPED")
                self.cleanup_finished.emit(sid)
                self._cleanup_check()
                return
            if (action == "start" and not self._disposed and not self._decoder_failed
                    and self._valid(sid, ctx) and self._startup_cache_rejected(sid, ctx, data)):
                self._retire(sid, ctx, "SOURCE_UNVERIFIED", response=raw,
                    response_action=action, response_observed=True, startup_cache_retry=True)
                return
            if (self._disposed or self._decoder_failed or not self._valid(sid, ctx)
                    or not all(data[k] for k in ("account_verified", "source_verified", "document_matches")) or data["diagnostics"]):
                raise ValueError("scope")
            if action == "preflight":
                if (data["status"] != "READY" or data["active"] or data["loaded_id_exclusion_verified"]
                        or data["event"] is not None or not self._request_deadline(ctx)):
                    raise ValueError("preflight")
                ctx.renderer_epoch, ctx.ready = data["document_epoch"], True
                self._publish(sid, "READY", "PREFLIGHT_READY")
                return
            run = ctx.run
            if (run is None or not run.active or not self._decoder_ready() or data["document_epoch"] != ctx.renderer_epoch or data["active"] is not True
                    or data["loaded_id_exclusion_verified"] is not True or self.current_scope(sid)[0] != run.scope):
                raise ValueError("run")
            if action == "start":
                if data["status"] != "STARTED" or data["event"] is not None:
                    raise ValueError("start")
                watermark = self._read_watermark(ctx.watermark_provider, ctx.lease, ctx.last_sequence)
                if watermark is None or not self._valid(sid, ctx) or not self._request_deadline(ctx):
                    raise ValueError("cut")
                run.cut, ctx.last_sequence, run.acknowledged = watermark, watermark, True
                self.baseline.emit(sid, run.token, StoreCohort(run.scope, ctx.generation, self.clock(),
                    source="verified_nonreplaying_registration_cut", baseline_kind="nonreplaying_registration_cut",
                    registration_sequence=watermark, generation_verified=True, delivery_contract=self._delivery_contract))
            elif action == "join":
                if (data["status"] not in {"JOINED", "PENDING", "BUSY", "EXCLUDED"}
                        or not ctx.queue or ctx.queue[0] is not request_item):
                    raise ValueError("join")
                item = request_item
                self._diagnostic_count(data["status"].lower())
                if data["status"] == "JOINED":
                    e = data["event"]
                    if (type(e) is not dict or set(e) != {"shop_id", "buyer_id", "conversation_id", "message_id", "sequence"}
                            or any(not _identifier(e[k]) for k in ("shop_id", "buyer_id", "conversation_id", "message_id"))
                            or e["shop_id"] != run.scope.shop_id or not self._candidate_event_matches(e, item)
                            or not _integer(e["sequence"]) or e["sequence"] != item.frame.sequence):
                        raise ValueError("event")
                    key, ref = (run.scope.platform, run.scope.shop_id, e["message_id"]), (e["buyer_id"], e["conversation_id"])
                    if key in self._binary_official and self._binary_official[key] != ref:
                        raise ValueError("conflict")
                    if not self._valid(sid, ctx):
                        raise ValueError("deadline")
                    if not self._keep_pending(item):
                        return
                    if not self._request_deadline(ctx):
                        raise ValueError("deadline")
                    duplicate = key in self._binary_official
                    if not duplicate and len(self._binary_official) >= 4096:
                        raise ValueError("capacity")
                    if not duplicate:
                        event = self._make_inbound_event(run, ctx, item, e, ref)
                        if not self._deadline(item) or not self._request_deadline(ctx):
                            if item.diagnostic_expired is True:
                                self._expire_pending(item)
                                return
                            raise ValueError("deadline")
                        self._binary_official[key] = ref
                        ctx.joined.add(e["message_id"])
                        self._release(item)
                        self.event.emit(sid, run.token, event)
                    else:
                        self._release(item)
                elif data["event"] is not None:
                    raise ValueError("event")
                else:
                    if not self._keep_pending(item):
                        return
                    if not self._request_deadline(ctx):
                        raise ValueError("deadline")
                    if data["status"] == "EXCLUDED":
                        self._release(item)
            elif action == "poll" and (data["status"] not in {"ACTIVE", "BUSY"} or data["event"] is not None):
                raise ValueError("poll")
            if self._contexts.get(sid) is ctx and ctx.run is run and run.active and self._valid(sid, ctx) and self._request_deadline(ctx):
                self._publish(sid, "ACTIVE", self._ready_reason)
                self.status.emit(sid, run.token, "READY")
            self._pump_decoder()
        except Exception:
            if action == "stop":
                self._unconfirmed(sid, ctx)
            else:
                self._retire(sid, ctx, "SOURCE_UNVERIFIED", response=raw,
                    response_action=action, response_observed=True)

    def _retire(self, sid, ctx, reason, *, response=None, response_action=None, response_observed=False,
                startup_cache_retry=False):
        if self._contexts.get(sid) is ctx:
            # A synchronous runtime stop is part of this same cleanup. Every
            # other failure (including a later preflight failure) revokes proof.
            if startup_cache_retry is True:
                ctx.startup_cache_rejected = True
            elif reason != "EXPLICIT_STOP" or ctx.stopping is not True:
                ctx.startup_cache_rejected = False
        self._record_source_retirement(sid, ctx, reason, response=response,
            response_action=response_action, response_observed=response_observed)
        for item in tuple(self._binary_pending.values()):
            if item.context is ctx:
                self._release(item)
        super()._retire(sid, ctx, reason)
        if ctx.run is None:
            self._binary_cleanup[sid] = {"done": True, "confirmed": True}

    def _unconfirmed(self, sid, ctx):
        ctx.startup_cache_rejected = False
        ctx.request = None
        self._binary_blocked.add(sid)
        self._binary_unconfirmed_at[sid] = self.clock()
        self._binary_cleanup[sid] = {"done": True, "confirmed": False}
        self._publish(sid, "ERROR", "CLEANUP_UNCONFIRMED")
        self.cleanup_finished.emit(sid)

    def _capacity_changed(self):
        try:
            self._thread()
            for sid, ctx in tuple(self._contexts.items()):
                state = self.states.get(sid, {})
                self._publish(sid, state.get("phase", "OFF"), state.get("reason", "DECODER_CAPACITY_CHANGED"))
            self._pump_decoder()
        except Exception:
            self._decoder_failure("DECODER_FAILED")

    def _decoder_failure(self, _reason):
        if self._decoder_failed:
            return
        self._decoder_failed = True  # before status signals / synchronous reentry
        for sid, ctx in tuple(self._contexts.items()):
            self._retire(sid, ctx, "BINARY_DECODER_FAILED")

    def _decoder_finished(self):
        self._cleanup_check()

    def _cleanup_check(self):
        for sid, ctx in tuple(self._contexts.items()):
            if ctx.stopping and (ctx.request is None or not self._request_deadline(ctx)):
                if self._binary_cleanup.get(sid, {}).get("done") is not True:
                    self._unconfirmed(sid, ctx)
        if self._disposed and self.binary_cleanup_complete:
            self.binary_cleanup_timer.stop()

    @property
    def binary_cleanup_complete(self):
        return (all(self._binary_cleanup.get(sid, {}).get("done") is True for sid in self._contexts)
            and (not self._owns_decoder or getattr(self.decoder, "is_finished", False) is True))

    def binary_cleanup_done(self):
        return self.binary_cleanup_complete

    def tick(self):
        self._thread()
        self._cleanup_check()
        if self._disposed:
            return
        for item in tuple(self._binary_pending.values()):
            self._keep_pending(item, defer_decoding=True)
        for sid, ctx in tuple(self._contexts.items()):
            if ctx.request is not None:
                if not self._request_deadline(ctx):
                    if ctx.stopping:
                        self._unconfirmed(sid, ctx)
                    else:
                        self._retire(sid, ctx, "REQUEST_TIMEOUT")
                continue
            if ctx.stopping or sid in self._binary_blocked or self._decoder_failed:
                # Self-heal: an unconfirmed cleanup leaves the old subscription
                # ambiguous. Once the page is usable again, retry the stop so a
                # later transport attach cannot double-deliver. A cooldown keeps
                # the unconfirmed state observable (dispose can finish it) and
                # avoids hot-retrying while the page is still navigating.
                if (ctx.stopping and ctx.request is None and not self._disposed
                        and self._owned(sid) is not None
                        and self.clock() - self._binary_unconfirmed_at.get(sid, 0.0) >= 5.0):
                    self._binary_blocked.discard(sid)
                    self._binary_unconfirmed_at.pop(sid, None)
                    self._binary_cleanup.pop(sid, None)
                    ctx.stopping = False
                    self._retire(sid, ctx, "STOP_RETRY")
                continue
            if not self._valid(sid, ctx):
                self._retire(sid, ctx, "SCOPE_CHANGED")
                continue
            if ctx.run is not None and ctx.run.active and ctx.run.acknowledged:
                if ctx.queue:
                    item = ctx.queue[0]
                    candidate = {**item.candidate, "sequence": item.frame.sequence}
                    self._request(sid, ctx, "join", candidate)
                else:
                    self._request(sid, ctx, "poll")
            elif self._preflight and not ctx.ready and ctx.run is None:
                self._request(sid, ctx, "preflight")
        self._pump_decoder()

    def dispose(self):
        self._thread()
        if self._binary_disposing:
            return False
        self._binary_disposing = True
        try:
            if not self._disposed:
                self._disposed = True  # no signal may start another run
                self.timer.stop()
                for sid, ctx in tuple(self._contexts.items()):
                    self._retire(sid, ctx, "DISPOSED")
            if self._owns_decoder and not self._decoder_dispose_started:
                self._decoder_dispose_started = True
                try:
                    self.decoder.dispose()
                except Exception:
                    self._decoder_failed = True
                    for sid in self._contexts:
                        self._publish(sid, "ERROR", "DECODER_CLEANUP_UNCONFIRMED")
            self._cleanup_check()
            if not self.binary_cleanup_complete:
                self.binary_cleanup_timer.start()
            return self.binary_cleanup_complete
        finally:
            self._binary_disposing = False
