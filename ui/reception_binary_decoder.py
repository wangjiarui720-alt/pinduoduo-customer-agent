"""Bounded asynchronous binary decoding. Candidates stay private and in RAM.

The caller owns receipt/cut eligibility and provides a fresh ownership guard.
This decoder never creates an official message ID, schedules or sends a reply.
"""
from __future__ import annotations

from collections import deque
import copy
from dataclasses import dataclass
import base64
import json
import math
import time

from PyQt6.QtCore import QObject, QProcess, QTimer, pyqtSignal

from core.reception_binary_resources import prepare_binary_worker_command
from core.reception_cdp_ingress import CdpConnectionLease, CdpTransportEnvelope, MAX_FRAME_BYTES, _message
from core.reception_ingress import OwnedIngressScope, _identifier, _scope_reason


CAPACITY = 4
OUTPUT_LIMIT = 131072
TOTAL_TIMEOUT = 8.0
CANDIDATE_FIELDS = frozenset({"client_message_id", "shop_id", "sender_role", "security_conversation_id",
    "security_biz_conversation_id", "wire_type", "content"})
_BUCKETS = ("lt1ms", "1_10ms", "10_100ms", "100_1000ms", "1_5s", "5_8s", "gte8s", "unknown")
_CANDIDATE_CODES = frozenset({"METADATA_UNVERIFIED", "COMPRESSION_UNVERIFIED", "DECOMPRESSION_UNVERIFIED",
    "DECOMPRESSED_LIMIT", "OPERATION_LIMIT", "FIELD_LIMIT", "PROTOBUF_INVALID", "PROTOBUF_WIRE_UNVERIFIED",
    "DUPLICATE_PATH_FIELD", "MULTIPLE_PATHS_UNVERIFIED", "CONTENT_UNVERIFIED", "DUPLICATE_CONTENT",
    "METADATA_LIMIT", "METADATA_ENTRY_UNVERIFIED", "DUPLICATE_METADATA_KEY", "METADATA_VALUE_UNVERIFIED",
    "REQUIRED_METADATA_MISSING", "IDENTITY_UNVERIFIED", "CONVERSATION_CONFLICT", "ROLE_UNVERIFIED",
    "TYPE_UNVERIFIED", "READ_FAILED"})
_LAYOUT_CODES = frozenset({"INPUT_INVALID", "FRAME_LIMIT", "FRAME_TOO_SHORT", "DECOMPRESSION_UNVERIFIED",
    "DECOMPRESSED_LIMIT", "OPERATION_LIMIT", "FIELD_LIMIT", "PROTOBUF_INVALID", "PROTOBUF_WIRE_UNVERIFIED",
    "METADATA_LIMIT", "SCHEMA_PATH_NOT_FOUND", "READ_FAILED"})
_PATH_STATUS = frozenset({"NOT_ATTEMPTED", "MATCHED", "FIELD_NOT_FOUND", "FIELD_WIRE_UNVERIFIED",
    "DUPLICATE_FIELD", "PROTOBUF_INVALID", "PROTOBUF_WIRE_UNVERIFIED", "FIELD_LIMIT", "OPERATION_LIMIT"})
_PATHS = (("8/6/500/5", (8, 6, 500, 5)), ("6/2041/1/2", (6, 2041, 1, 2)))
_REQUIRED_METADATA_KEYS = ("s:client_message_id", "shop_id", "sender_role",
    "security_conversation_id", "security_biz_conversation_id")


def _bucket(seconds):
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        return "unknown"
    for limit, name in zip((.001, .01, .1, 1., 5., 8.), _BUCKETS):
        if seconds < limit:
            return name
    return "gte8s"


def _increment(counts, key, amount=1):
    counts[key] = min(1000000000, counts[key] + amount)


def _diagnostics():
    return {"counts": dict.fromkeys(("write_attempts", "writes_accepted", "stdout_callbacks", "stdout_bytes",
                "newline_notifications", "complete_lines", "guard_calls", "guard_rejected", "path_shape_unverified",
                "required_metadata_samples_dropped", "required_metadata_samples_invalid"), 0),
        "duration_buckets": {name: dict.fromkeys(_BUCKETS, 0) for name in
            ("guard", "queue_wait", "process_write", "write_to_first_stdout", "write_to_complete_line", "tick_gap")},
        "candidate_diagnostics": dict.fromkeys(sorted(_CANDIDATE_CODES | {"OTHER"}), 0),
        "layout_diagnostics": dict.fromkeys(sorted(_LAYOUT_CODES | {"OTHER"}), 0),
        "required_metadata_samples": [],
        "known_paths_progress": [{"path": path, "max_matched_prefix": 0,
            "levels": [{"field_number": number, "found_count_max": 0,
                "statuses": dict.fromkeys(sorted(_PATH_STATUS | {"OTHER"}), 0)} for number in numbers]}
            for path, numbers in _PATHS],
        "last_guard_passed": None, "last_receipt_age_bucket": "unknown", "close_snapshot": None}


def _required_metadata_sample(layout):
    """Project only fixed public presence fields, never wire metadata values."""
    if (type(layout) is not dict or type(layout.get("status")) is not str
            or layout["status"] != "METADATA_READ" or type(layout.get("paths")) is not list
            or len(layout["paths"]) != len(_PATHS)):
        return None
    rows = []
    for raw, (path, _) in zip(layout["paths"], _PATHS):
        if (type(raw) is not dict or type(raw.get("path")) is not str or raw["path"] != path
                or type(raw.get("found")) is not bool or type(raw.get("known_key_presence")) is not dict
                or any(type(raw["known_key_presence"].get(key)) is not bool for key in _REQUIRED_METADATA_KEYS)
                or (raw.get("content_nonempty") is not None and type(raw.get("content_nonempty")) is not bool)
                or "content_nonempty" not in raw or type(raw.get("metadata_duplicate_keys")) is not bool
                or any(type(raw.get(key)) is not int or not 0 <= raw[key] <= 128
                    for key in ("metadata_entries", "unknown_metadata_key_count"))):
            return None
        rows.append({"path": path, "found": raw["found"],
            "known_key_presence": {key: raw["known_key_presence"][key] for key in _REQUIRED_METADATA_KEYS},
            "content_nonempty": raw["content_nonempty"], "metadata_entries": raw["metadata_entries"],
            "unknown_metadata_key_count": raw["unknown_metadata_key_count"],
            "metadata_duplicate_keys": raw["metadata_duplicate_keys"]})
    return {"paths": rows} if any(row["found"] for row in rows) else None


def checked_candidate(value):
    if value is None:
        return None
    if (type(value) is not dict or set(value) != CANDIDATE_FIELDS
            or not all(_identifier(value[k]) for k in ("client_message_id", "shop_id",
                "security_conversation_id", "security_biz_conversation_id"))
            or any(ord(c) <= 32 for k in ("client_message_id", "shop_id", "security_conversation_id",
                "security_biz_conversation_id") for c in value[k])
            or value["security_conversation_id"] != value["security_biz_conversation_id"]
            or value["sender_role"] != "1" or value["wire_type"] != "text"
            or type(value["content"]) is not str or not value["content"].strip()
            or len(value["content"]) > 8000):
        raise ValueError("binary_candidate_unverified")
    try:
        if len(value["content"].encode("utf-8")) > 16000:
            raise ValueError("binary_candidate_unverified")
    except UnicodeError:
        raise ValueError("binary_candidate_unverified") from None
    return dict(value)


@dataclass(repr=False)
class _Work:
    sequence: int
    frame: CdpTransportEnvelope
    scope: OwnedIngressScope
    guard: object
    callback: object
    expired_callback: object = None
    queued_perf: float = 0.
    written_perf: float | None = None
    stdout_seen: bool = False
    newline_seen: bool = False


class OwnedBinaryCandidateDecoder(QObject):
    failure = pyqtSignal(str)
    capacity_changed = pyqtSignal()
    finished = pyqtSignal()

    def __init__(self, parent, node_executable, *, process_factory=None, clock=time.monotonic):
        super().__init__(parent)
        command = prepare_binary_worker_command(node_executable)
        self.clock = clock
        self._process = (process_factory or QProcess)(self)
        self._queue, self._active, self._buffer = deque(), None, b""
        self._sequence = 0
        self._ready = self._closed = self._is_finished = False
        self._reason = "WORKER_STARTING"
        self._started_at = self.clock()
        self._counts = dict.fromkeys(("accepted", "decoded", "candidates", "unknown", "stale", "rejected", "failures"), 0)
        self._diagnostics = _diagnostics()
        self._last_tick_perf = None
        self._stdout_pending_bytes = 0
        self._stdout_pending_newline = False
        self._reading_stdout = False
        p = self._process
        p.started.connect(self._started)
        p.readyReadStandardOutput.connect(self._stdout)
        p.readyReadStandardError.connect(self._stderr)
        p.errorOccurred.connect(lambda *_: self._fail("WORKER_ERROR"))
        p.finished.connect(self._exited)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        p.setWorkingDirectory(command.working_directory)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        try:
            p.start(command.program, list(command.arguments))
        except Exception:
            self._fail("WORKER_ERROR")

    def __repr__(self):
        return "OwnedBinaryCandidateDecoder(private=True, can_schedule=False)"

    @property
    def is_finished(self):
        return self._is_finished

    @property
    def capacity_available(self):
        return 0 if self._closed else CAPACITY - len(self._queue) - int(self._active is not None)

    def readiness_metadata(self):
        """Small fresh readiness proof; diagnostics stay off the guard path."""
        return {"closed": self._closed, "worker_ready": self._ready,
                "counts": {"failures": self._counts["failures"]}}

    def metadata(self):
        diagnostics = copy.deepcopy(self._diagnostics)
        diagnostics["queue_state"] = {"active": self._active is not None, "queued": len(self._queue),
                                      "buffered_bytes": len(self._buffer)}
        return {"schema_version": 1, "source": "owned_binary_candidate_decoder", "values_redacted": True,
            "can_schedule": False, "official_id_verified": False, "closed": self._closed,
            "worker_ready": self._ready, "worker_finished": self._is_finished, "reason": self._reason,
            "pending": len(self._queue) + int(self._active is not None), "capacity": CAPACITY,
            "counts": dict(self._counts), "diagnostics": diagnostics}

    def _duration(self, name, seconds):
        _increment(self._diagnostics["duration_buckets"][name], _bucket(seconds))

    def _close_snapshot(self, phase):
        if self._diagnostics["close_snapshot"] is None:
            self._diagnostics["close_snapshot"] = {"phase": phase, "active": self._active is not None,
                "queued": min(CAPACITY, len(self._queue)), "buffered_bytes": min(OUTPUT_LIMIT, len(self._buffer)),
                "stdout_chunk_bytes": min(OUTPUT_LIMIT + 1, self._stdout_pending_bytes),
                "stdout_chunk_has_newline": self._stdout_pending_newline,
                "receipt_age_bucket": self._diagnostics["last_receipt_age_bucket"],
                "last_guard_passed": self._diagnostics["last_guard_passed"],
                "writes_accepted": self._diagnostics["counts"]["writes_accepted"],
                "complete_lines": self._diagnostics["counts"]["complete_lines"]}

    def _worker_metadata(self, meta):
        # Public parser metadata is projected into fixed counters, never copied.
        for field, source, allowed in (("candidate_diagnostics", meta.get("diagnostics"), _CANDIDATE_CODES),
                ("layout_diagnostics", meta.get("metadata", {}).get("diagnostics")
                 if type(meta.get("metadata")) is dict else None, _LAYOUT_CODES)):
            if type(source) is list:
                for value in source[:16]:
                    _increment(self._diagnostics[field], value if type(value) is str and value in allowed else "OTHER")
                if len(source) > 16:
                    _increment(self._diagnostics[field], "OTHER")
            elif source is not None:
                _increment(self._diagnostics[field], "OTHER")
        reasons = meta.get("diagnostics")
        if (type(reasons) is list and len(reasons) == 1 and type(reasons[0]) is str
                and reasons[0] == "REQUIRED_METADATA_MISSING"):
            sample = _required_metadata_sample(meta.get("metadata"))
            if sample is None:
                _increment(self._diagnostics["counts"], "required_metadata_samples_invalid")
            elif len(self._diagnostics["required_metadata_samples"]) < 8:
                self._diagnostics["required_metadata_samples"].append(sample)
            else:
                _increment(self._diagnostics["counts"], "required_metadata_samples_dropped")
        fmt = meta.get("format")
        rows = fmt.get("known_paths") if type(fmt) is dict else None
        if rows is None:
            return
        if type(rows) is not list or len(rows) != len(_PATHS):
            _increment(self._diagnostics["counts"], "path_shape_unverified")
            return
        for index, (path, numbers) in enumerate(_PATHS):
            row, target = rows[index], self._diagnostics["known_paths_progress"][index]
            levels = row.get("levels") if type(row) is dict else None
            if (type(row) is not dict or type(row.get("path")) is not str or row["path"] != path
                    or type(levels) is not list or len(levels) != 4):
                _increment(self._diagnostics["counts"], "path_shape_unverified")
                continue
            prefix = 0
            for offset, number in enumerate(numbers):
                value, level = levels[offset], target["levels"][offset]
                code = value.get("parse_status") if type(value) is dict else None
                found = value.get("found_count") if type(value) is dict else None
                shape = (type(value) is dict and type(value.get("field_number")) is int
                    and value["field_number"] == number and type(found) is int and 0 <= found <= 4096)
                status = code if shape and type(code) is str and code in _PATH_STATUS else "OTHER"
                _increment(level["statuses"], status)
                if shape:
                    level["found_count_max"] = max(level["found_count_max"], found)
                if offset == prefix and status == "MATCHED":
                    prefix += 1
            target["max_matched_prefix"] = max(target["max_matched_prefix"], prefix)

    def _count(self, name):
        self._counts[name] = min(1000000000, self._counts[name] + 1)

    def _age_state(self, frame):
        try:
            now, received = self.clock(), frame.received_monotonic
            self._diagnostics["last_receipt_age_bucket"] = _bucket(now - received) if (
                type(now) in (int, float) and type(received) in (int, float)) else "unknown"
            if (type(now) not in (int, float) or type(received) not in (int, float)
                    or not math.isfinite(now) or not math.isfinite(received) or now < received):
                return "INVALID"
            return "LIVE" if now - received < TOTAL_TIMEOUT else "EXPIRED"
        except Exception:
            return "INVALID"

    def _age_valid(self, frame):
        return self._age_state(frame) == "LIVE"

    def _work_state(self, work):
        try:
            # The guard can perform IO. Read the clock after it returns.
            if self._closed:
                return "STALE"
            started = time.perf_counter()
            _increment(self._diagnostics["counts"], "guard_calls")
            self._diagnostics["last_guard_passed"] = None
            try:
                passed = work.guard() is True
            finally:
                self._duration("guard", time.perf_counter() - started)
            self._diagnostics["last_guard_passed"] = passed
            if not passed:
                _increment(self._diagnostics["counts"], "guard_rejected")
                return "STALE"
            state = self._age_state(work.frame)
            # A guard or clock callback may synchronously retire this decoder.
            return state if not self._closed else "STALE"
        except Exception:
            return "INVALID"

    def _live(self, work):
        return self._work_state(work) == "LIVE"

    def _expired(self, work):
        self._count("stale")
        if work.expired_callback is not None and not self._closed:
            try:
                work.expired_callback(work.frame, work.scope)
            except Exception:
                self._fail("CONSUMER_FAILED")

    @staticmethod
    def _valid_frame(frame, scope):
        return (type(frame) is CdpTransportEnvelope and type(scope) is OwnedIngressScope
            and _scope_reason(scope) is None and scope.platform == "douyin"
            and type(frame.lease) is CdpConnectionLease and type(frame.lease.generation) is int
            and frame.lease.generation >= 1 and frame.lease.document_epoch == scope.document_epoch
            and frame.lease.connection_epoch == scope.connection_epoch
            and type(frame.sequence) is int and 1 <= frame.sequence <= 2147483647
            and frame.status == "DIAGNOSTIC" and frame.reason == "BINARY_UNVERIFIED"
            and type(frame.opcode) is int and frame.opcode == 2 and frame.data_type == "binary"
            and frame.payload == "" and type(frame.binary_payload) is bytes
            and len(frame.binary_payload) <= MAX_FRAME_BYTES and type(frame.payload_bytes) is int
            and frame.payload_bytes == len(frame.binary_payload))

    def submit(self, frame, scope, *, guard, on_result, on_expired=None):
        if (self.capacity_available < 1 or not callable(guard) or not callable(on_result)
                or on_expired is not None and not callable(on_expired)
                or not self._valid_frame(frame, scope) or self._sequence >= 2147483647):
            self._count("rejected")
            return False
        work = _Work(self._sequence + 1, frame, scope, guard, on_result, on_expired)
        state = self._work_state(work)
        if state != "LIVE":
            if state == "EXPIRED": self._expired(work)
            elif state == "INVALID": self._fail("WORKER_TIMEOUT")
            else: self._count("stale")
            return False
        self._sequence += 1
        work.queued_perf = time.perf_counter()
        self._queue.append(work)
        self._count("accepted")
        self._pump()
        return True

    def _started(self):
        self.tick()
        if self._closed:
            return
        self._ready, self._reason = True, "WORKER_READY"
        self._pump()
        self.capacity_changed.emit()

    def _pump(self):
        if self._closed or not self._ready or self._active is not None:
            return
        while self._queue and not self._closed and self._active is None:
            work = self._queue.popleft()
            self._duration("queue_wait", time.perf_counter() - work.queued_perf)
            state = self._work_state(work)
            if state != "LIVE":
                if state == "EXPIRED": self._expired(work)
                elif state == "INVALID": self._fail("WORKER_TIMEOUT")
                else: self._count("stale")
                if self._closed: return
                continue
            wire = (json.dumps({"schema_version": 1, "sequence": work.sequence,
                "payload_base64": base64.b64encode(work.frame.binary_payload).decode("ascii")},
                separators=(",", ":")).encode("ascii") + b"\n")
            state = self._work_state(work)
            if state != "LIVE":
                if state == "EXPIRED": self._expired(work)
                elif state == "INVALID": self._fail("WORKER_TIMEOUT")
                else: self._count("stale")
                if self._closed: return
                continue
            self._active = work
            try:
                work.written_perf = time.perf_counter()
                _increment(self._diagnostics["counts"], "write_attempts")
                try:
                    written = self._process.write(wire)
                finally:
                    self._duration("process_write", time.perf_counter() - work.written_perf)
                if written != len(wire):
                    self._fail("WORKER_WRITE_FAILED")
                else:
                    _increment(self._diagnostics["counts"], "writes_accepted")
            except Exception:
                self._fail("WORKER_WRITE_FAILED")
            return

    def _stdout(self):
        if self._reading_stdout:
            return
        self._reading_stdout = True
        try:
            self._read_stdout()
        finally:
            self._reading_stdout = False

    def _read_stdout(self):
        data = bytes(self._process.readAllStandardOutput())
        if self._closed or not data:
            return
        _increment(self._diagnostics["counts"], "stdout_callbacks")
        _increment(self._diagnostics["counts"], "stdout_bytes", len(data))
        _increment(self._diagnostics["counts"], "newline_notifications", data.count(b"\n"))
        self._stdout_pending_bytes, self._stdout_pending_newline = len(data), b"\n" in data
        work = self._active
        if work is not None and work.written_perf is not None:
            if not work.stdout_seen and data:
                work.stdout_seen = True
                self._duration("write_to_first_stdout", time.perf_counter() - work.written_perf)
            if not work.newline_seen and self._stdout_pending_newline:
                work.newline_seen = True
                self._duration("write_to_complete_line", time.perf_counter() - work.written_perf)
        if len(data) + len(self._buffer) > OUTPUT_LIMIT:
            self._fail("WORKER_OUTPUT_INVALID")
            return
        self._buffer += data
        while b"\n" in self._buffer and not self._closed:
            line, self._buffer = self._buffer.split(b"\n", 1)
            _increment(self._diagnostics["counts"], "complete_lines")
            work = self._active
            try:
                raw = _message(line.decode("utf-8"))
                if (type(raw) is not dict or set(raw) != {"schema_version", "sequence", "status", "reason",
                        "private_payload", "metadata", "private_candidate"}
                        or type(raw["schema_version"]) is not int or raw["schema_version"] != 1
                        or type(raw["sequence"]) is not int or work is None or raw["sequence"] != work.sequence
                        or raw["private_payload"] is not True or raw["status"] != "INSPECTED"
                        or raw["reason"] != "NONE" or type(raw["metadata"]) is not dict):
                    raise ValueError("binary_worker_result_unverified")
                if self._buffer:
                    # Only one request has been written. Extra bytes cannot
                    # belong to a future work item that has not been sent yet.
                    raise ValueError("binary_worker_result_unverified")
                candidate = checked_candidate(raw["private_candidate"])
                meta = raw["metadata"]
                if (type(meta.get("schema_version")) is not int or meta["schema_version"] != 1
                        or meta.get("source") != "onedesk_binary_candidate_metadata"
                        or meta.get("readonly") is not True or meta.get("values_redacted") is not True
                        or meta.get("can_schedule") is not False or meta.get("official_id_verified") is not False
                        or meta.get("candidate_present") is not (candidate is not None)
                        or meta.get("status") != ("CANDIDATE_READ" if candidate is not None else "UNVERIFIED")):
                    raise ValueError("binary_worker_result_unverified")
                self._worker_metadata(meta)
            except Exception:
                self._fail("WORKER_OUTPUT_INVALID")
                return
            # Consume only a fully validated response for this exact request.
            # Eligibility expiry never makes the parser response ambiguous.
            state = self._work_state(work)
            self._active = None
            if state == "LIVE":
                self._count("decoded")
                self._count("unknown" if candidate is None else "candidates")
                try:
                    work.callback(work.frame, work.scope, candidate)
                except Exception:
                    self._fail("CONSUMER_FAILED")
                    return
            elif state == "EXPIRED":
                self._expired(work)
            elif state == "INVALID":
                self._fail("WORKER_TIMEOUT")
                return
            else:
                self._count("stale")
            self._pump()
            self.capacity_changed.emit()
        self._stdout_pending_bytes, self._stdout_pending_newline = 0, False

    def _stderr(self):
        self._process.readAllStandardError()  # Discard; never publish error text.

    def tick(self):
        if self._closed:
            return
        # A timer can run before readyRead after a blocked GUI event loop.
        # Drain one bounded stdout chunk before deciding Node is unresponsive.
        self._stdout()
        if self._closed:
            return
        current_perf = time.perf_counter()
        if self._last_tick_perf is not None:
            self._duration("tick_gap", current_perf - self._last_tick_perf)
        self._last_tick_perf = current_perf
        try:
            now = self.clock()
        except Exception:
            now = None
        if (type(now) not in (int, float) or not math.isfinite(now)
                or not self._ready and not 0 <= now - self._started_at < 5.0):
            self._close_snapshot("WORKER_STARTUP_OR_CLOCK")
            self._fail("WORKER_TIMEOUT")
            return
        if self._active is not None and not self._age_valid(self._active.frame):
            self._close_snapshot("ACTIVE_RECEIPT_EXPIRED")
            self._fail("FRAME_EXPIRED")
            return
        for work in tuple(self._queue):
            state = self._age_state(work.frame)
            if state == "LIVE":
                continue
            if state == "INVALID":
                self._fail("WORKER_TIMEOUT")
                return
            state = self._work_state(work)  # Ownership must still be fresh.
            if self._closed: return
            if not any(queued is work for queued in self._queue): continue
            self._queue.remove(work)
            if state == "EXPIRED": self._expired(work)
            elif state == "INVALID":
                self._fail("WORKER_TIMEOUT")
                return
            elif state == "LIVE":
                self._fail("WORKER_TIMEOUT")
                return
            else: self._count("stale")
            self.capacity_changed.emit()

    def _exited(self, *_):
        if not self._closed:
            self._fail("WORKER_EXITED")
        self._mark_finished()

    def _mark_finished(self):
        if not self._is_finished:
            self._is_finished = True
            self.finished.emit()

    def _fail(self, reason):
        if self._closed:
            return
        self._count("failures")
        self._close_snapshot("OTHER_FAILURE")
        self._close(reason)
        self.failure.emit(reason)

    def _close(self, reason):
        if self._closed:
            return
        self._close_snapshot("DISPOSED" if reason == "CLOSED" else "OTHER_FAILURE")
        self._closed, self._ready, self._reason = True, False, reason
        self.timer.stop()
        self._queue.clear()
        self._active, self._buffer = None, b""
        self._process.terminate()
        if self._process.state() == QProcess.ProcessState.NotRunning:
            self._mark_finished()
        else:
            QTimer.singleShot(1000, self._kill_if_running)
        self.capacity_changed.emit()

    def _kill_if_running(self):
        try:
            if self._process.state() != QProcess.ProcessState.NotRunning:
                self._process.kill()
        except RuntimeError:
            pass

    def dispose(self):
        self._close("CLOSED")
        return self._is_finished
