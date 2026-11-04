"""Owned-page CDP input protocol, with no socket implementation or business IO.

The host must obtain devToolsId from its held page and bind the opaque owner /
document epochs independently. No target enumeration, HTTP, credentials,
platform methods, message eligibility, or history baseline exists here.

Official protocol: Network.webSocketFrameReceived.response.payloadData is UTF-8
text for opcode 1; other opcodes contain base64 data. They remain diagnostic.
An explicit opt-in retains opcode 2 bytes privately, with no business proof.
https://chromedevtools.github.io/devtools-protocol/tot/Network/#type-WebSocketFrame
"""
from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass, field
import base64
import binascii
import json
import math
import re
import time
from urllib.parse import urlsplit
import uuid


MAX_FRAME_BYTES = 262144
MAX_WIRE_BYTES = 2097152
MAX_COMMAND_ID = 2147483647
_METHODS = frozenset({"Network.enable", "Network.disable"})
_REASONS = frozenset({
    "IDLE", "CONNECTED", "DISCONNECTED", "OWNER_CHANGED", "DOCUMENT_CHANGED", "CLOSED",
    "COMMAND_QUEUED", "COMMAND_OK", "COMMAND_ERROR", "COMMAND_TIMEOUT", "COMMAND_CANCELLED",
    "COMMAND_UNMATCHED", "COMMAND_LIMIT", "TRANSPORT_SEND_FAILED", "TEXT_OBSERVED",
    "BINARY_UNVERIFIED", "FRAME_INVALID", "FRAME_OVERSIZE", "BINARY_INVALID", "QUEUE_SATURATED",
    "MESSAGE_INVALID", "MESSAGE_OVERSIZE", "EVENT_IGNORED", "NETWORK_DISABLED", "STALE_CONNECTION",
})
_RETIRE_REASONS = frozenset({"DISCONNECTED", "OWNER_CHANGED", "DOCUMENT_CHANGED", "CLOSED", "TRANSPORT_SEND_FAILED"})


def _opaque(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _integer(value, minimum=0, maximum=MAX_COMMAND_ID):
    return type(value) is int and minimum <= value <= maximum


def validate_owned_endpoint(endpoint, devtools_id):
    """Only the exact held-page loopback endpoint; never discovers targets."""
    if (type(endpoint) is not str or len(endpoint) > 512 or endpoint != endpoint.strip()
            or type(devtools_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", devtools_id)
            or any(ord(c) < 33 or ord(c) == 127 for c in endpoint)):
        return False
    try:
        parsed = urlsplit(endpoint)
        return (parsed.scheme == "ws" and parsed.hostname == "127.0.0.1"
            and parsed.username is None and parsed.password is None and not parsed.query and not parsed.fragment
            and _integer(parsed.port, 1, 65535)
            and endpoint == f"ws://127.0.0.1:{parsed.port}/devtools/page/{devtools_id}")
    except (ValueError, TypeError):
        return False


@dataclass(frozen=True, repr=False)
class OwnedCdpPage:
    endpoint: str
    devtools_id: str
    owner_epoch: str
    document_epoch: str

    def __post_init__(self):
        if not validate_owned_endpoint(self.endpoint, self.devtools_id):
            raise ValueError("owned_cdp_endpoint_invalid")
        if not _opaque(self.owner_epoch) or not _opaque(self.document_epoch):
            raise ValueError("owned_cdp_scope_invalid")

    def __repr__(self):
        return "OwnedCdpPage(endpoint_verified=True, scope_hidden=True)"


@dataclass(frozen=True, repr=False)
class CdpConnectionLease:
    generation: int
    owner_epoch: str
    document_epoch: str
    connection_epoch: str

    def __repr__(self):
        return "CdpConnectionLease(scope_hidden=True)"


@dataclass(frozen=True, repr=False)
class CdpNetworkCommand:
    command_id: int
    method: str
    lease: CdpConnectionLease

    def to_wire(self):
        """Only the two fixed Network domain control commands can be emitted."""
        if type(self.method) is not str or self.method not in _METHODS or not _integer(self.command_id, 1):
            raise ValueError("cdp_command_invalid")
        return {"id": self.command_id, "method": self.method, "params": {}}

    def to_json(self):
        return json.dumps(self.to_wire(), separators=(",", ":"))

    def __repr__(self):
        method = self.method if type(self.method) is str and self.method in _METHODS else "unknown"
        return f"CdpNetworkCommand(method={method!r}, scope_hidden=True)"


@dataclass(frozen=True, repr=False)
class CdpCommandResult:
    command_id: int
    method: str
    status: str
    reason: str
    lease: CdpConnectionLease
    error_code: int | None = None

    def __repr__(self):
        status = self.status if type(self.status) is str and self.status in {"SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED"} else "FAILED"
        return f"CdpCommandResult(status={status!r}, scope_hidden=True)"


@dataclass(frozen=True, repr=False)
class CdpTransportEnvelope:
    status: str
    reason: str
    lease: CdpConnectionLease
    sequence: int
    received_monotonic: float
    data_type: str = "unknown"
    opcode: int | None = None
    payload_bytes: int = 0
    payload: str = ""
    binary_payload: bytes = field(default=b"", repr=False)
    source: str = field(default="owned_page_cdp", init=False)
    history: None = field(default=None, init=False)
    live_proven: bool = field(default=False, init=False)
    can_schedule: bool = field(default=False, init=False)

    def metadata(self):
        return {"status": self.status if type(self.status) is str and self.status in {"TEXT_OBSERVED", "DIAGNOSTIC"} else "DIAGNOSTIC",
            "reason": self.reason if type(self.reason) is str and self.reason in _REASONS else "FRAME_INVALID",
            "data_type": self.data_type if type(self.data_type) is str and self.data_type in {"text", "binary", "unknown"} else "unknown",
            "opcode": self.opcode if _integer(self.opcode, 0, 15) else None,
            "payload_bytes": self.payload_bytes if _integer(self.payload_bytes, 0, MAX_FRAME_BYTES) else 0,
            "sequence": self.sequence if _integer(self.sequence, 1, 9007199254740991) else 0,
            "generation": self.lease.generation if type(self.lease) is CdpConnectionLease and _integer(self.lease.generation, 1) else 0,
            "history_known": False, "live_proven": False, "can_schedule": False}

    def __repr__(self):
        safe = self.metadata()
        return f"CdpTransportEnvelope(status={safe['status']!r}, reason={safe['reason']!r}, can_schedule=False)"


@dataclass
class _PendingCommand:
    command: CdpNetworkCommand
    deadline: float


class _Invalid(ValueError):
    pass


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _Invalid("MESSAGE_INVALID")
        result[key] = value
    return result


def _message(raw):
    if type(raw) is str:
        try:
            if len(raw) > MAX_WIRE_BYTES or len(raw.encode("utf-8")) > MAX_WIRE_BYTES:
                raise _Invalid("MESSAGE_OVERSIZE")
            raw = json.loads(raw, object_pairs_hook=_pairs)
        except _Invalid:
            raise
        except (ValueError, UnicodeError, TypeError, RecursionError):
            raise _Invalid("MESSAGE_INVALID") from None
    if type(raw) is not dict:
        raise _Invalid("MESSAGE_INVALID")
    stack, nodes, size = [(raw, 0)], 0, 0
    while stack:
        value, depth = stack.pop()
        nodes += 1
        if nodes > 8192 or depth > 16:
            raise _Invalid("MESSAGE_OVERSIZE")
        if type(value) is dict:
            if len(value) > 8192 or any(type(key) is not str for key in value):
                raise _Invalid("MESSAGE_INVALID")
            for key, child in value.items():
                stack.extend(((key, depth + 1), (child, depth + 1)))
        elif type(value) is list:
            if len(value) > 8192:
                raise _Invalid("MESSAGE_OVERSIZE")
            stack.extend((child, depth + 1) for child in value)
        elif type(value) is str:
            try:
                size += len(value.encode("utf-8"))
            except UnicodeError:
                raise _Invalid("MESSAGE_INVALID") from None
        elif value is None or type(value) in (bool, int):
            size += 8
        elif type(value) is float and math.isfinite(value):
            size += 8
        else:
            raise _Invalid("MESSAGE_INVALID")
        if size > MAX_WIRE_BYTES:
            raise _Invalid("MESSAGE_OVERSIZE")
    return raw


class OwnedPageCdpIngress:
    """Nonblocking assembler. A host supplies transport/open/read/close events.

    connect() marks an already-open, exact owned socket and queues enable. It
    does not open a socket. Drain outbound_network_commands() for an adapter,
    OR call flush_commands() with an injected send_text/close transport. No
    synchronous receive/wait loop consumes events while awaiting command IDs.
    All access is expected on one host thread; this object does not spawn one.
    """
    def __init__(self, page, *, transport=None, max_queue=128, max_queue_bytes=1048576,
                 max_pending=16, command_timeout=5.0, clock=time.monotonic,
                 retain_binary_payload=False):
        if type(page) is not OwnedCdpPage:
            raise ValueError("owned_cdp_scope_invalid")
        if (not _integer(max_queue, 1, 1024) or not _integer(max_queue_bytes, 1, 8388608)
                or not _integer(max_pending, 1, 64) or type(command_timeout) not in (int, float)
                or not math.isfinite(command_timeout) or not 0.1 <= command_timeout <= 60):
            raise ValueError("owned_cdp_limits_invalid")
        if type(retain_binary_payload) is not bool:
            raise ValueError("owned_cdp_binary_retention_must_be_bool")
        self.page, self.transport, self.clock = page, transport, clock
        self._retain_binary_payload = retain_binary_payload
        self.max_queue, self.max_queue_bytes, self.max_pending = max_queue, max_queue_bytes, max_pending
        self.command_timeout = float(command_timeout)
        self._generation, self._next_command, self._sequence = 0, 0, 0
        self._control_command_id = 0
        self._lease = None
        self._connected = self._observing = self._network_enabled = False
        self._queue, self._outbound = deque(), deque()
        self._pending, self._results = {}, OrderedDict()
        self._queued_bytes, self._dropped, self._ignored, self._received, self._stale = 0, 0, 0, 0, 0
        self._last_reason = "IDLE"

    @property
    def lease(self):
        return self._lease

    @property
    def delivery_watermark(self):
        """Actual receipt cut, including frames awaiting account checks/drain.

        Read on the transport owner thread. The lease must travel with this
        counter: reconnect resets the sequence and invalidates the old cut.
        No cache/model identity or message creation time is inferred.
        """
        return self._lease, self._sequence

    @property
    def pending_commands(self):
        return tuple(self._pending)

    def _remember(self, result):
        self._results[result.command_id] = result
        while len(self._results) > self.max_pending * 4:
            self._results.popitem(last=False)

    def _retire(self, reason):
        for pending in self._pending.values():
            command = pending.command
            self._remember(CdpCommandResult(command.command_id, command.method, "CANCELLED", "COMMAND_CANCELLED", command.lease))
        self._pending.clear()
        self._outbound.clear()
        self._queue.clear()
        self._queued_bytes = 0
        self._connected = self._observing = self._network_enabled = False
        self._lease = None
        self._generation += 1
        self._last_reason = reason

    def connect(self):
        self._retire("CONNECTED")
        self._lease = CdpConnectionLease(self._generation, self.page.owner_epoch,
            self.page.document_epoch, uuid.uuid4().hex)
        self._connected = True
        self._sequence = 0
        self.enable_network()
        return self._lease

    def disconnect(self, reason="DISCONNECTED"):
        reason = reason if type(reason) is str and reason in _RETIRE_REASONS else "DISCONNECTED"
        self._retire(reason)
        if self.transport is not None:
            try:
                self.transport.close()
            except Exception:
                pass

    def rebind(self, page):
        if type(page) is not OwnedCdpPage:
            raise ValueError("owned_cdp_scope_invalid")
        reason = "OWNER_CHANGED" if page.owner_epoch != self.page.owner_epoch else "DOCUMENT_CHANGED"
        self.disconnect(reason)
        self.page = page

    def _command(self, method):
        if not self._connected:
            raise RuntimeError("owned_cdp_not_connected")
        if len(self._pending) >= self.max_pending or self._next_command >= MAX_COMMAND_ID:
            self._last_reason = "COMMAND_LIMIT"
            raise RuntimeError("owned_cdp_command_limit")
        self._next_command += 1
        command = CdpNetworkCommand(self._next_command, method, self._lease)
        self._pending[command.command_id] = _PendingCommand(command, self.clock() + self.command_timeout)
        self._outbound.append(command)
        self._control_command_id = command.command_id
        self._last_reason = "COMMAND_QUEUED"
        self._observing = method == "Network.enable"
        return command.command_id

    def enable_network(self):
        return self._command("Network.enable")

    def disable_network(self):
        # Even a full command queue must not leave local frame acceptance on.
        self._observing = self._network_enabled = False
        self._control_command_id = 0  # A late enable ACK cannot undo this intent.
        return self._command("Network.disable")

    def outbound_network_commands(self):
        commands = tuple(self._outbound)
        self._outbound.clear()
        return commands

    def flush_commands(self):
        if self.transport is None:
            raise RuntimeError("owned_cdp_transport_unavailable")
        commands, sent = self.outbound_network_commands(), 0
        for command in commands:
            if command.lease != self._lease or not self._connected:
                break
            try:
                self.transport.send_text(command.to_json())
                sent += 1
            except Exception:
                self.disconnect("TRANSPORT_SEND_FAILED")
                break
        return sent

    def command_result(self, command_id):
        return self._results.get(command_id) if _integer(command_id, 1) else None

    def expire_commands(self):
        now, expired = self.clock(), []
        for command_id, pending in list(self._pending.items()):
            if now >= pending.deadline:
                self._pending.pop(command_id)
                command = pending.command
                result = CdpCommandResult(command_id, command.method, "TIMED_OUT", "COMMAND_TIMEOUT", command.lease)
                self._remember(result)
                expired.append(result)
                self._observing = self._network_enabled = False
        if expired:
            self._last_reason = "COMMAND_TIMEOUT"
            expired_ids = {item.command_id for item in expired}
            self._outbound = deque(item for item in self._outbound if item.command_id not in expired_ids)
        return tuple(expired)

    def _append(self, reason, *, payload="", data_type="unknown", opcode=None, size=0, binary_payload=b""):
        self._sequence += 1
        if len(self._queue) >= self.max_queue or self._queued_bytes + size > self.max_queue_bytes:
            self._dropped += 1
            self._last_reason = "QUEUE_SATURATED"
            return "QUEUE_SATURATED"
        envelope = CdpTransportEnvelope("TEXT_OBSERVED" if reason == "TEXT_OBSERVED" else "DIAGNOSTIC",
            reason, self._lease, self._sequence, self.clock(), data_type, opcode, size, payload, binary_payload)
        self._queue.append(envelope)
        self._queued_bytes += size
        self._last_reason = reason
        return reason

    def receive(self, raw, *, generation, connection_epoch):
        """Feed one CDP message from the exact current socket callback lease."""
        if (not self._connected or self._lease is None or not _integer(generation, 1)
                or generation != self._lease.generation or type(connection_epoch) is not str
                or connection_epoch != self._lease.connection_epoch):
            self._stale += 1
            return "STALE_CONNECTION"
        # Surface expiration to the owner before this receive can overwrite it
        # with an unmatched ACK or unrelated event. The raw message is discarded.
        if self.expire_commands():
            return "COMMAND_TIMEOUT"
        try:
            message = _message(raw)
        except _Invalid as rejected:
            self._last_reason = rejected.args[0]
            return self._last_reason
        if self._retain_binary_payload and "sessionId" in message:
            # This lease is the exact parent page, never a related child CDP
            # session. A child ACK cannot consume the parent's command either.
            self._ignored += 1
            return "EVENT_IGNORED"
        if "id" in message:
            command_id = message["id"]
            if not _integer(command_id, 1) or "method" in message:
                self._last_reason = "MESSAGE_INVALID"
                return self._last_reason
            pending = self._pending.pop(command_id, None)
            if pending is None:
                self._last_reason = "COMMAND_UNMATCHED"
                return self._last_reason
            command = pending.command
            failed = "error" in message or type(message.get("result")) is not dict
            error = message.get("error")
            code = error.get("code") if type(error) is dict else None
            code = code if _integer(code, -2147483648) else None
            reason = "COMMAND_ERROR" if failed else "COMMAND_OK"
            self._remember(CdpCommandResult(command_id, command.method, "FAILED" if failed else "SUCCEEDED",
                reason, command.lease, code))
            if command_id == self._control_command_id:
                self._network_enabled = command.method == "Network.enable" and not failed
                self._observing = self._network_enabled
            self._outbound = deque(item for item in self._outbound if item.command_id != command_id)
            self._last_reason = reason
            return reason
        method = message.get("method")
        if type(method) is not str:
            self._last_reason = "MESSAGE_INVALID"
            return self._last_reason
        if method != "Network.webSocketFrameReceived":
            self._ignored += 1
            return "EVENT_IGNORED"
        if not self._observing:
            self._last_reason = "NETWORK_DISABLED"
            return self._last_reason
        self._received += 1
        params = message.get("params")
        response = params.get("response") if type(params) is dict else None
        if type(response) is not dict:
            return self._append("FRAME_INVALID")
        opcode, payload = response.get("opcode"), response.get("payloadData")
        if not _integer(opcode, 0, 15) or type(payload) is not str:
            return self._append("FRAME_INVALID")
        try:
            payload_limit = MAX_FRAME_BYTES if opcode == 1 else ((MAX_FRAME_BYTES + 2) // 3) * 4
            if len(payload) > payload_limit or len(payload.encode("utf-8")) > payload_limit:
                return self._append("FRAME_OVERSIZE", opcode=opcode)
            if opcode == 1:
                return self._append("TEXT_OBSERVED", payload=payload, data_type="text", opcode=1,
                                    size=len(payload.encode("utf-8")))
            decoded = base64.b64decode(payload, validate=True)
        except (UnicodeError, ValueError, binascii.Error):
            return self._append("BINARY_INVALID" if opcode != 1 else "FRAME_INVALID", opcode=opcode)
        if len(decoded) > MAX_FRAME_BYTES:
            return self._append("FRAME_OVERSIZE", opcode=opcode)
        return self._append("BINARY_UNVERIFIED", data_type="binary", opcode=opcode, size=len(decoded),
                            binary_payload=decoded if self._retain_binary_payload and opcode == 2 else b"")

    def drain(self):
        frames = tuple(self._queue)
        self._queue.clear()
        self._queued_bytes = 0
        return frames

    def metadata(self):
        return {"connected": self._connected, "network_enabled": self._network_enabled,
            "generation": self._generation, "pending_commands": len(self._pending),
            "outbound_commands": len(self._outbound), "completed_commands": len(self._results),
            "queued_frames": len(self._queue), "queued_payload_bytes": self._queued_bytes,
            "received_frames": self._received, "dropped_frames": self._dropped,
            "ignored_events": self._ignored, "stale_messages": self._stale,
            "reason": self._last_reason if self._last_reason in _REASONS else "MESSAGE_INVALID",
            "history_known": False, "live_proven": False, "can_schedule": False}

    def __repr__(self):
        return "OwnedPageCdpIngress(scope_hidden=True, can_schedule=False)"
