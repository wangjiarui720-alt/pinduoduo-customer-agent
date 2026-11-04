"""Bounded cache-only observations, never a business history baseline or queue.

Only current-model serverId/conversation candidates are retained in RAM. Map
message keys, node identifiers, text, role, customer, time and bot/history facts
are not input fields. The caller owns actual page/account/generation checks.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field

from core.reception_ingress import OwnedIngressScope, _identifier, _scope_reason


MAX_GROUPS = 32
MAX_MESSAGES_PER_GROUP = 32
MAX_COUNT = 1000000
MAX_GENERATION = 2147483647
MAX_EXAMINED = 1000000000000
DIAGNOSTICS = frozenset({
    "OFFICIAL_WORKSPACE_REQUIRED", "CACHE_NOT_READY", "CACHE_MAP_UNAVAILABLE", "CACHE_FIELD_UNVERIFIED",
    "CACHE_CONVERSATION_CONFLICT", "CACHE_SAMPLE_TRUNCATED", "CACHE_OPERATION_BUDGET_EXCEEDED",
    "CACHE_SYMBOL_BUDGET_EXCEEDED", "CACHE_READ_FAILED", "CACHE_NO_CURRENT_MESSAGES", "CACHE_ACCOUNT_UNVERIFIED",
    "CACHE_CURSOR_UNVERIFIED", "CACHE_SWEEP_IN_PROGRESS",
})
_FATAL = frozenset({"OFFICIAL_WORKSPACE_REQUIRED", "CACHE_NOT_READY", "CACHE_MAP_UNAVAILABLE",
                    "CACHE_READ_FAILED", "CACHE_NO_CURRENT_MESSAGES", "CACHE_ACCOUNT_UNVERIFIED",
                    "CACHE_CURSOR_UNVERIFIED"})
_STATUSES = frozenset({"CACHE_READ", "CACHE_PARTIAL", "UNVERIFIED", "CACHE_CONFLICT"})
_REASONS = DIAGNOSTICS | frozenset({
    "CACHE_READ", "CACHE_PARTIAL", "CACHE_OBSERVED", "UNCHANGED_CACHE", "CACHE_INDEX_SATURATED",
    "CACHE_STALE_GENERATION", "CACHE_SCOPE_CHANGED", "CACHE_GENERATION_UNVERIFIED",
    "SCOPE_UNAVAILABLE", "SCOPE_PLATFORM_UNVERIFIED", "SCOPE_SESSION_UNVERIFIED", "SCOPE_ACCOUNT_UNVERIFIED",
    "SCOPE_PAGE_UNVERIFIED", "SCOPE_ROUTE_UNVERIFIED", "SCOPE_EPOCH_UNVERIFIED",
})


def _count(value, maximum=MAX_COUNT):
    return type(value) is int and 0 <= value <= maximum


@dataclass(frozen=True)
class ScanProgress:
    """Loaded-cache cursor metadata, never a business history/event watermark."""
    schema_version: int
    persistent: bool
    pass_index: int
    batch_index: int
    groups_target: int
    groups_started: int
    groups_finished: int
    messages_examined: int
    pending_groups: int
    finished: bool
    reset: bool

    def metadata(self):
        return {key: getattr(self, key) for key in _SCAN_KEYS} if _valid_scan(self) else None


_SCAN_KEYS = ("schema_version", "persistent", "pass_index", "batch_index", "groups_target",
              "groups_started", "groups_finished", "messages_examined", "pending_groups", "finished", "reset")


def _valid_scan(scan):
    return (type(scan) is ScanProgress and type(scan.schema_version) is int and scan.schema_version == 1
            and scan.persistent is True
            and _count(scan.pass_index, MAX_GENERATION) and scan.pass_index > 0
            and _count(scan.batch_index, MAX_GENERATION) and scan.batch_index > 0
            and _count(scan.groups_target) and _count(scan.groups_started, scan.groups_target)
            and _count(scan.groups_finished, scan.groups_started)
            and _count(scan.messages_examined, MAX_EXAMINED) and _count(scan.pending_groups, MAX_GROUPS)
            and scan.groups_started - scan.groups_finished == scan.pending_groups
            and type(scan.finished) is bool and type(scan.reset) is bool
            and scan.finished == (scan.groups_started == scan.groups_target and scan.pending_groups == 0))


def _normalize_scan(value):
    if (type(value) is not dict or any(type(key) is not str for key in value)
            or set(value) != set(_SCAN_KEYS)):
        return None
    scan = ScanProgress(**value)
    return scan if _valid_scan(scan) else None


@dataclass(frozen=True, repr=False)
class ReadonlyCachedMessage:
    observed_server_id: str
    conversation_id: str
    source: str = field(default="loaded_cache_current_model", init=False)
    role: None = field(default=None, init=False)
    customer_id: None = field(default=None, init=False)
    direction: None = field(default=None, init=False)
    automation: None = field(default=None, init=False)
    history: None = field(default=None, init=False)
    can_schedule: bool = field(default=False, init=False)

    def __repr__(self):
        return "ReadonlyCachedMessage(source='loaded_cache_current_model', can_schedule=False)"


@dataclass(frozen=True, repr=False)
class ReadonlyCacheFrame:
    status: str
    reason: str
    valid: bool = False
    scope: OwnedIngressScope | None = None
    generation: int = 0
    total_groups: int | None = None
    sampled_groups: int = 0
    sampled_messages: int = 0
    records: tuple[ReadonlyCachedMessage, ...] = ()
    truncated: bool = False
    diagnostics: tuple[str, ...] = ()
    scan: ScanProgress | None = None
    source: str = field(default="loaded_cache_current_model", init=False)
    can_schedule: bool = field(default=False, init=False)

    def __repr__(self):
        status = self.status if type(self.status) is str and self.status in _STATUSES else "UNVERIFIED"
        return f"ReadonlyCacheFrame(status={status!r}, valid={self.valid is True}, can_schedule=False)"


@dataclass(frozen=True, repr=False)
class ReadonlyCacheSummary:
    status: str
    reason: str
    total_groups: int | None = None
    sampled_groups: int = 0
    sampled_messages: int = 0
    retained_ids: int = 0
    first_seen_cache_ids: int = 0
    truncated: bool = False
    index_saturated: bool = False
    scan: ScanProgress | None = None
    can_schedule: bool = field(default=False, init=False)

    def metadata(self):
        """Only fixed classifications/counts. Never serialize scope or records."""
        result = {
            "status": self.status if type(self.status) is str and self.status in _STATUSES else "UNVERIFIED",
            "reason": self.reason if type(self.reason) is str and self.reason in _REASONS else "CACHE_FIELD_UNVERIFIED",
            **{key: getattr(self, key) if _count(getattr(self, key)) else None for key in
               ("total_groups", "sampled_groups", "sampled_messages", "retained_ids", "first_seen_cache_ids")},
            "truncated": self.truncated is True, "index_saturated": self.index_saturated is True,
            "can_schedule": False,
        }
        if _valid_scan(self.scan):
            result["cache_scan"] = self.scan.metadata()
        return result

    def __repr__(self):
        safe = self.metadata()
        return f"ReadonlyCacheSummary(status={safe['status']!r}, reason={safe['reason']!r}, can_schedule=False)"


def _invalid(reason, *, scope=None, generation=0, status="UNVERIFIED", diagnostics=()):
    return ReadonlyCacheFrame(status=status, reason=reason, scope=scope, generation=generation,
                              diagnostics=tuple(diagnostics))


def normalize_cache_frame(raw, scope, *, generation):
    """Validate v1/v2 without interpreting candidates as customer messages.

    Account booleans are supplied only by the owned collector after independent
    pre/post binding checks. Local generation is not a platform connection fact.
    A v2 empty batch proves only cursor progress. Even a completed cache pass
    does not prove history completeness, freshness, direction or eligibility.
    Unknown/invalid frames have no records and never initialize the RAM index.
    """
    scope_error = _scope_reason(scope)
    if scope_error:
        return _invalid(scope_error)
    if not _count(generation, MAX_GENERATION) or generation == 0:
        return _invalid("CACHE_GENERATION_UNVERIFIED", scope=scope)
    if type(raw) is not dict:
        return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation)
    version = raw.get("schema_version")
    if (type(version) is not int or version not in (1, 2)
            or type(raw.get("platform")) is not str or raw["platform"] != "douyin"
            or type(raw.get("source")) is not str or raw["source"] != "loaded_cache_current_model"
            or raw.get("readonly") is not True):
        return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation)
    if raw.get("account_identity_verified") is not True or raw.get("binding_matches") is not True:
        return _invalid("CACHE_ACCOUNT_UNVERIFIED", scope=scope, generation=generation)
    if raw.get("cache_initialization_ready") is not True:
        return _invalid("CACHE_NOT_READY", scope=scope, generation=generation)
    scan = _normalize_scan(raw.get("scan")) if version == 2 else None
    if (version == 2 and scan is None) or (version == 1 and "scan" in raw):
        return _invalid("CACHE_CURSOR_UNVERIFIED", scope=scope, generation=generation)
    codes = raw.get("diagnostics")
    if (type(codes) is not list or len(codes) > 16
            or any(type(code) is not str or code not in DIAGNOSTICS for code in codes)):
        return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation)
    codes = tuple(dict.fromkeys(codes))
    if any(code in _FATAL for code in codes):
        return _invalid(next(code for code in codes if code in _FATAL), scope=scope,
                        generation=generation, diagnostics=codes)
    if "CACHE_CONVERSATION_CONFLICT" in codes:
        return _invalid("CACHE_CONVERSATION_CONFLICT", scope=scope, generation=generation,
                        status="CACHE_CONFLICT", diagnostics=codes)
    status = raw.get("status")
    if type(status) is not str or status not in ("CACHE_READ", "CACHE_PARTIAL"):
        return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation, diagnostics=codes)
    total, groups, truncated = raw.get("total_groups"), raw.get("groups"), raw.get("truncated")
    if (not _count(total) or type(groups) is not list or not (0 if scan else 1) <= len(groups) <= MAX_GROUPS
            or len(groups) > total or type(truncated) is not bool
            or (status == "CACHE_READ" and truncated)
            or (status == "CACHE_PARTIAL" and not truncated)
            or (scan is None and not truncated and len(groups) != total)
            or (codes and not truncated)):
        return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation, diagnostics=codes)
    if ((scan is not None and not scan.finished and
         (status != "CACHE_PARTIAL" or not truncated or "CACHE_SWEEP_IN_PROGRESS" not in codes))
            or ("CACHE_SWEEP_IN_PROGRESS" in codes and (scan is None or status != "CACHE_PARTIAL"))):
        return _invalid("CACHE_CURSOR_UNVERIFIED", scope=scope, generation=generation, diagnostics=codes)
    records, known_ids, known_groups, sampled = [], {}, set(), 0
    for group in groups:
        if type(group) is not dict:
            return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation)
        conversation, messages, count = group.get("conversation_id"), group.get("messages"), group.get("total_messages")
        group_truncated = group.get("truncated")
        if (not _identifier(conversation) or conversation in known_groups or not _count(count)
                or type(messages) is not list or len(messages) > MAX_MESSAGES_PER_GROUP or len(messages) > count
                or type(group_truncated) is not bool or (group_truncated and not truncated)
                or (not group_truncated and len(messages) != count)):
            return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation)
        known_groups.add(conversation)
        sampled += len(messages)
        for message in messages:
            if type(message) is not dict:
                return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation)
            server_id, message_conversation = message.get("observed_server_id"), message.get("conversation_id")
            if not _identifier(server_id) or not _identifier(message_conversation):
                return _invalid("CACHE_FIELD_UNVERIFIED", scope=scope, generation=generation)
            if message_conversation != conversation or (server_id in known_ids and known_ids[server_id] != conversation):
                return _invalid("CACHE_CONVERSATION_CONFLICT", scope=scope, generation=generation, status="CACHE_CONFLICT")
            if server_id not in known_ids:
                known_ids[server_id] = conversation
                records.append(ReadonlyCachedMessage(server_id, conversation))
    if not records and scan is None:
        return _invalid("CACHE_NO_CURRENT_MESSAGES", scope=scope, generation=generation, diagnostics=codes)
    return ReadonlyCacheFrame(status=status, reason=status, valid=True, scope=scope, generation=generation,
        total_groups=total, sampled_groups=len(groups), sampled_messages=sampled, records=tuple(records),
        truncated=truncated, diagnostics=codes, scan=scan)


@dataclass
class _ScopeState:
    generation: int
    binding: tuple | None
    records: OrderedDict
    scan: ScanProgress | None = None
    batch_records: tuple = ()


class BoundedCacheObservationIndex:
    """RAM display index, not authoritative message dedupe or a history baseline.

    Limits are global. Saturation preserves existing records; it does not evict
    and re-count them as new messages. reset(sid) explicitly forgets a scope;
    callers must reject stale callbacks. reset(sid,generation=N) can retain a
    bounded local generation watermark when that stronger boundary is needed.
    """
    def __init__(self, *, max_records=4096, max_scopes=16):
        if not _count(max_records, 4096) or max_records == 0 or not _count(max_scopes, 16) or max_scopes == 0:
            raise ValueError("cache_index_limits_invalid")
        self.max_records, self.max_scopes = max_records, max_scopes
        self._states = OrderedDict()

    @property
    def retained_count(self):
        return sum(len(state.records) for state in self._states.values())

    @property
    def scope_count(self):
        return len(self._states)

    def cache_initialized(self, session_id):
        state = self._states.get(session_id) if type(session_id) is str else None
        return bool(state and state.binding is not None and state.records)

    def reset(self, session_id, generation=None):
        if not _identifier(session_id):
            raise ValueError("cache_session_invalid")
        if generation is None:
            self._states.pop(session_id, None)
            return
        if not _count(generation, MAX_GENERATION) or generation == 0:
            raise ValueError("cache_generation_invalid")
        state = self._states.get(session_id)
        if state is not None and generation < state.generation:
            return
        if state is not None or len(self._states) < self.max_scopes:
            self._states[session_id] = _ScopeState(generation, None, OrderedDict())

    def _summary(self, frame, *, status=None, reason=None, retained=0, first_seen=0, saturated=False,
                 include_scan=True):
        return ReadonlyCacheSummary(status=status or frame.status, reason=reason or frame.reason,
            total_groups=frame.total_groups, sampled_groups=frame.sampled_groups,
            sampled_messages=frame.sampled_messages, retained_ids=retained,
            first_seen_cache_ids=first_seen, truncated=frame.truncated or saturated, index_saturated=saturated,
            scan=frame.scan if include_scan else None)

    def accept(self, frame):
        if type(frame) is not ReadonlyCacheFrame:
            return ReadonlyCacheSummary("UNVERIFIED", "CACHE_FIELD_UNVERIFIED")
        if frame.valid is not True:
            return self._summary(frame)
        if (_scope_reason(frame.scope) is not None or not _count(frame.generation, MAX_GENERATION)
                or frame.generation == 0 or type(frame.records) is not tuple
                or (not frame.records and frame.scan is None)
                or (frame.scan is not None and not _valid_scan(frame.scan))
                or len(frame.records) > MAX_GROUPS * MAX_MESSAGES_PER_GROUP
                or any(type(record) is not ReadonlyCachedMessage or not _identifier(record.observed_server_id)
                       or not _identifier(record.conversation_id) for record in frame.records)):
            return ReadonlyCacheSummary("UNVERIFIED", "CACHE_FIELD_UNVERIFIED")
        sid = frame.scope.session_id
        binding = tuple(getattr(frame.scope, key) for key in
                        ("platform", "shop_id", "operator_id", "document_epoch", "connection_epoch"))
        state = self._states.get(sid)
        if state is not None and frame.generation < state.generation:
            return self._summary(frame, status="UNVERIFIED", reason="CACHE_STALE_GENERATION")
        if state is not None and frame.generation == state.generation and state.binding not in (None, binding):
            return self._summary(frame, status="UNVERIFIED", reason="CACHE_SCOPE_CHANGED")
        if state is None and len(self._states) >= self.max_scopes:
            return self._summary(frame, status="CACHE_PARTIAL", reason="CACHE_INDEX_SATURATED", saturated=True)
        same_context = state is not None and state.generation == frame.generation and state.binding == binding
        scan, previous_scan = frame.scan, state.scan if same_context else None
        batch_records = tuple((record.observed_server_id, record.conversation_id) for record in frame.records)
        if previous_scan is not None:
            replay = scan is not None and (scan.pass_index, scan.batch_index) == (
                previous_scan.pass_index, previous_scan.batch_index)
            if replay and scan == previous_scan and batch_records == state.batch_records:
                saturated = any(server_id not in state.records for server_id, _ in batch_records)
                return self._summary(frame, status="CACHE_PARTIAL" if saturated else frame.status,
                    reason="CACHE_INDEX_SATURATED" if saturated else "UNCHANGED_CACHE",
                    retained=len(state.records), saturated=saturated)
            invalid_cursor = (scan is None or replay or scan.pass_index < previous_scan.pass_index
                or scan.batch_index <= previous_scan.batch_index)
            if not invalid_cursor and scan.pass_index == previous_scan.pass_index:
                invalid_cursor = (scan.reset or scan.groups_target != previous_scan.groups_target
                    or scan.groups_started < previous_scan.groups_started
                    or scan.groups_finished < previous_scan.groups_finished
                    or scan.messages_examined < previous_scan.messages_examined)
            if invalid_cursor:
                return self._summary(frame, status="UNVERIFIED", reason="CACHE_CURSOR_UNVERIFIED",
                                     include_scan=False)
        clear_records = not same_context or (scan is not None and scan.reset)
        current_records = state.records if state is not None and not clear_records else OrderedDict()
        incoming = {}
        for record in frame.records:
            previous = incoming.get(record.observed_server_id, current_records.get(record.observed_server_id))
            if previous is not None and previous != record.conversation_id:
                return self._summary(frame, status="CACHE_CONFLICT", reason="CACHE_CONVERSATION_CONFLICT",
                                     retained=len(current_records))
            incoming[record.observed_server_id] = record.conversation_id
        if state is None or state.generation != frame.generation:
            state = _ScopeState(frame.generation, binding, OrderedDict())
            self._states[sid] = state
        else:
            state.binding = binding
            if clear_records:
                state.records.clear()
        state.scan, state.batch_records = scan, batch_records
        first_seen, saturated = 0, False
        remaining = self.max_records - self.retained_count
        for server_id, conversation in incoming.items():
            if server_id in state.records:
                continue
            if remaining == 0:
                saturated = True
                continue
            state.records[server_id] = conversation
            first_seen += 1
            remaining -= 1
        return self._summary(frame, status="CACHE_PARTIAL" if saturated else frame.status,
            reason="CACHE_INDEX_SATURATED" if saturated else "CACHE_OBSERVED" if first_seen else "UNCHANGED_CACHE",
            retained=len(state.records), first_seen=first_seen, saturated=saturated)
