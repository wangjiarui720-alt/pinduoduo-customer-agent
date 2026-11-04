"""V6 owned text/binary receipts share one current-MST join and exclusion cut.

Text observations only check a retained original opcode-1 frame. They cannot
schedule by themselves. Binary bytes still use the original strict decoder.
The inherited pending pool, ownership checks and receipt deadline are shared.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from core.reception_cdp_ingress import CdpTransportEnvelope, MAX_FRAME_BYTES
from core.reception_ingress import (OwnedIngressScope, ReadonlyIngressObservation,
    _identifier, _unwrap, normalize_douyin_ingress)
from core.reception_store_dispatch import CDP_DUAL_DELIVERY_CONTRACT, StoreInboundEvent, StoreMessageRef
from ui.reception_store_binary_source import (OwnedStoreBinarySource, _PendingBinary,
    _CANDIDATE, _candidate, _TOTAL_TIMEOUT, _MAX_BUFFERED, _MAX_BUFFERED_BYTES)
from ui.reception_store_cdp_source import _STATUSES, _DIAGNOSTICS, _integer
from ui.reception_store_runtime import SOURCE_CAPABILITY_CDP_DUAL_V6


_SOURCE = Path(__file__).resolve().parents[1] / "core/reception_douyin_dual_join.js"
_TEXT_FIELDS = frozenset({"format", "message_id", "conversation_id", "shop_id", "sender_role", "wire_buyer_id", "content"})


def _text_candidate(raw):
    if (type(raw) is not dict or set(raw) != _TEXT_FIELDS or raw["format"] != "text"
            or raw["sender_role"] != "1"
            or any(not _identifier(raw[key]) for key in ("message_id", "conversation_id", "shop_id"))
            or (raw["wire_buyer_id"] is not None and not _identifier(raw["wire_buyer_id"]))
            or type(raw["content"]) is not str or not raw["content"].strip() or len(raw["content"]) > 8000):
        return False
    try:
        return len(raw["content"].encode("utf-8")) <= 16000
    except UnicodeError:
        return False


def build_dual_join_script(action, cfg, candidate=None, *, reader_source=None, account_script=None):
    """Build only the fixed V6 helper, with an explicit candidate format."""
    if (type(action) is not str or action not in {"preflight", "start", "poll", "join", "stop"}
            or type(cfg) is not dict or set(cfg) != {"shopId", "operatorId", "ownerToken", "documentEpoch", "leaseMs"}
            or not all(_identifier(cfg[key]) for key in ("shopId", "operatorId", "ownerToken"))
            or len(cfg["ownerToken"]) != 32 or any(c not in "0123456789abcdef" for c in cfg["ownerToken"])
            or (cfg["documentEpoch"] is None and action != "preflight")
            or (cfg["documentEpoch"] is not None and not _identifier(cfg["documentEpoch"]))
            or not _integer(cfg["leaseMs"], 300000) or cfg["leaseMs"] < 1000):
        raise ValueError("dual_join_arguments_unverified")
    if action == "join":
        valid = False
        if type(candidate) is dict and _integer(candidate.get("sequence")) and candidate["sequence"] >= 1:
            if set(candidate) == _CANDIDATE | {"sequence", "format"} and candidate["format"] == "binary":
                valid = _candidate({key: candidate[key] for key in _CANDIDATE})
            elif set(candidate) == _TEXT_FIELDS | {"sequence"}:
                valid = _text_candidate({key: candidate[key] for key in _TEXT_FIELDS})
        if not valid:
            raise ValueError("dual_join_candidate_unverified")
    elif candidate is not None:
        raise ValueError("dual_join_candidate_unverified")
    if account_script is None:
        from core.reception_dom import build_account_identity_script
        account_script = build_account_identity_script("douyin")
    source = _SOURCE.read_text("utf-8") if reader_source is None else reader_source
    return ("/* owned_cdp_dual_join:" + action + " */(()=>{'use strict';const cfg="
        + json.dumps(cfg, ensure_ascii=True, allow_nan=False) + ";"
        + ("cfg.documentEpoch=String(performance.timeOrigin);" if action == "preflight" else "")
        + "const own=(o,k)=>{if(!o||typeof o!=='object')return;const d=Object.getOwnPropertyDescriptor(o,k);"
          "return d&&Object.hasOwn(d,'value')?d.value:undefined;};try{const r=(" + source + ")(" + json.dumps(action)
        + ",cfg," + json.dumps(candidate, ensure_ascii=True, allow_nan=False) + ",()=>" + account_script + ");"
          "if(own(r,'schema_version')!==1||own(r,'platform')!=='douyin'||own(r,'source')!=='owned_cdp_mst_dual_join'||"
          "own(r,'delivery_contract')!==" + json.dumps(CDP_DUAL_DELIVERY_CONTRACT) + "||own(r,'action')!==" + json.dumps(action) + ")return null;"
          "const status=own(r,'status'),epoch=own(r,'document_epoch'),count=own(r,'loaded_id_count');"
          "if(!" + json.dumps(sorted(_STATUSES)) + ".includes(status)||typeof epoch!=='string'||epoch.length>32||"
          "!/^\\d+(?:\\.\\d+)?$/.test(epoch)||!Number.isInteger(count)||count<0||count>32768)return null;"
          "const o={schema_version:1,platform:'douyin',source:'owned_cdp_mst_dual_join',delivery_contract:"
        + json.dumps(CDP_DUAL_DELIVERY_CONTRACT) + ",action:" + json.dumps(action) + ",status,document_epoch:epoch,loaded_id_count:count};"
          "for(const k of ['private_payload','readonly','text_exported','can_send','account_verified','source_verified',"
          "'document_matches','active','loaded_id_exclusion_verified']){const v=own(r,k);if(typeof v!=='boolean')return null;o[k]=v;}"
          "const d=own(r,'diagnostics');o.diagnostics=[];if(!Array.isArray(d)||d.length>16)return null;"
          "for(let i=0;i<d.length;i++){const v=own(d,String(i));o.diagnostics.push("
        + json.dumps(sorted(_DIAGNOSTICS)) + ".includes(v)?v:'CDP_JOIN_READ_UNVERIFIED');}"
          "o.event=null;const e=own(r,'event');if(e!==null&&e!==undefined){o.event={};"
          "for(const k of ['shop_id','buyer_id','conversation_id','message_id','sequence']){const v=own(e,k);"
          "o.event[k]=(typeof v==='string'||typeof v==='number')?v:null;}}return o;}catch(_){return null;}})()")


class OwnedStoreDualSource(OwnedStoreBinarySource):
    _delivery_contract = CDP_DUAL_DELIVERY_CONTRACT
    _join_source = "owned_cdp_mst_dual_join"
    _reader_path = _SOURCE
    _source_capability = SOURCE_CAPABILITY_CDP_DUAL_V6
    _ready_reason = "CDP_DUAL_DELIVERY_READY"

    def _build_join_script(self, action, cfg, candidate=None, **options):
        if action == "join" and type(candidate) is dict and set(candidate) == _CANDIDATE | {"sequence"}:
            # Only the inherited decoder callback admits this exact V5 shape.
            candidate = {"format": "binary", **candidate}
        return build_dual_join_script(action, cfg, candidate, **options)

    def accept_frame(self, frame, observation, scope):
        """One exact real text frame -> strict parser -> pending owned join."""
        self._thread()
        self._diagnostic_count("receipt")
        if self._disposed or self._decoder_failed or type(scope) is not OwnedIngressScope:
            return False
        sid, ctx = scope.session_id, self._contexts.get(scope.session_id)
        if (ctx is None or not self._valid(sid, ctx) or scope != ctx.transport_scope
                or type(frame) is not CdpTransportEnvelope or frame.lease is not ctx.lease):
            return False
        try:
            size = len(frame.payload.encode("utf-8")) if type(frame.payload) is str else -1
        except UnicodeError:
            return False
        if (frame.status != "TEXT_OBSERVED" or frame.reason != "TEXT_OBSERVED" or frame.data_type != "text"
                or type(frame.opcode) is not int or frame.opcode != 1 or type(frame.binary_payload) is not bytes or frame.binary_payload != b""
                or not _integer(frame.sequence) or frame.sequence < 1 or frame.sequence <= ctx.last_sequence
                or self._read_watermark(ctx.watermark_provider, ctx.lease, frame.sequence) is None
                or not _integer(frame.payload_bytes, MAX_FRAME_BYTES) or size != frame.payload_bytes
                or type(frame.received_monotonic) not in (int, float) or not math.isfinite(frame.received_monotonic)):
            return False
        self._diagnostic_count("receipt_verified")
        ctx.last_sequence = frame.sequence
        run = ctx.run
        if run is None or not run.active or not run.acknowledged or run.cut is None or frame.sequence <= run.cut:
            self._diagnostic_count("precut")
            self._publish(sid, "OFF" if run is None else "STARTING", "FRAME_BEFORE_CUT")
            return False
        checked = normalize_douyin_ingress(frame.payload, scope)
        if type(observation) is not ReadonlyIngressObservation or observation != checked:
            self._publish(sid, "ACTIVE", "PARSED_FRAME_MISMATCH")
            return False
        if (checked.source not in {"pigeon_msg", "ws_pigeon_msg"} or checked.status == "SUPPRESSED"
                or checked.reason not in {"OBSERVATION_ONLY", "CUSTOMER_ID_UNVERIFIED"}
                or checked.direction != "inbound"
                or not all(_identifier(value) for value in (checked.platform_message_id, checked.conversation_id))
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
            buyer = root.get("sender")
            if buyer not in (None, "") and not _identifier(buyer):
                return False
        except Exception:
            return False
        candidate = {"format": "text", "message_id": checked.platform_message_id, "conversation_id": checked.conversation_id,
            "shop_id": scope.shop_id, "sender_role": "1", "wire_buyer_id": buyer or None, "content": checked.source_text}
        if not _text_candidate(candidate):
            return False
        item = _PendingBinary(sid, ctx, run, frame, scope, frame.received_monotonic + _TOTAL_TIMEOUT,
            stage="joining", candidate=candidate)
        if not self._deadline(item):
            if item.diagnostic_expired is True:
                self._diagnostic_count("expired")
                self._publish(sid, "ACTIVE", "JOIN_EXPIRED")
            else:
                self._retire(sid, ctx, "BINARY_DEADLINE_EXPIRED")
            return False
        if len(self._binary_pending) >= _MAX_BUFFERED or self._binary_bytes + frame.payload_bytes > _MAX_BUFFERED_BYTES:
            self._retire(sid, ctx, "BINARY_BUFFER_CAPACITY")
            return False
        self._binary_pending[id(frame)] = item
        self._binary_bytes += frame.payload_bytes
        ctx.queue.append(item)
        self._diagnostic_count("buffered")
        self._publish(sid, "ACTIVE", "CANDIDATE_QUEUED")
        return True

    def _candidate_event_matches(self, event, item):
        candidate = item.candidate
        if item.frame.opcode == 2 and item.frame.data_type == "binary" and _candidate(candidate):
            return super()._candidate_event_matches(event, item)
        return (item.frame.opcode == 1 and item.frame.data_type == "text" and _text_candidate(candidate)
            and event["message_id"] == candidate["message_id"]
            and event["conversation_id"] == candidate["conversation_id"]
            and (candidate["wire_buyer_id"] is None or event["buyer_id"] == candidate["wire_buyer_id"]))

    def _make_inbound_event(self, run, ctx, item, event, ref):
        binary = item.frame.opcode == 2
        return StoreInboundEvent(run.scope, ctx.generation, StoreMessageRef(*ref, event["message_id"]), item.frame.received_monotonic,
            source="verified_cdp_dual_binary_delivery" if binary else "verified_cdp_dual_text_delivery",
            message_identity_verified=True, association_verified=True, direction_verified=True, generation_verified=True,
            direction="buyer", registration_sequence=item.frame.sequence, delivery_contract=CDP_DUAL_DELIVERY_CONTRACT,
            cdp_delivery_verified=not binary, cdp_binary_delivery_verified=binary,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True)
