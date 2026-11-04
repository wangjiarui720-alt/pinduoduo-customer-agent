"""Read-only ordinary-PDD history observations for backlog discovery.

The sampled list endpoint proves persisted messages, not a complete latest
tail or an unanswered-conversation list. This module therefore cannot issue a
reply permit, enqueue a message, alter Inbox state, or acknowledge delivery.
Only an explicit caller can request one bounded account-scoped observation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import time

from core.reception_pdd_confirmation import HISTORY_URL, _envelope, _id, _operator


_REASONS = frozenset({"PDD_BACKLOG_SCOPE_INVALID", "PDD_BACKLOG_LIMIT_INVALID",
    "PDD_BACKLOG_CLOCK_INVALID", "PDD_BACKLOG_CONTEXT_CHANGED", "PDD_BACKLOG_EXPIRED",
    "PDD_BACKLOG_REQUEST_INVALID", "PDD_BACKLOG_RESPONSE_UNVERIFIED",
    "PDD_BACKLOG_MESSAGES_UNVERIFIED", "PDD_BACKLOG_DIRECTION_UNVERIFIED",
    "PDD_BACKLOG_TARGET_MISMATCH", "PDD_BACKLOG_OPERATOR_UNVERIFIED",
    "PDD_BACKLOG_CONTENT_UNVERIFIED", "PDD_BACKLOG_AMBIGUOUS_MESSAGE",
    "PDD_BACKLOG_READ_FAILED", "PDD_BACKLOG_TAIL_CONTRACT_UNVERIFIED"})


@dataclass(frozen=True)
class PddBacklogMessage:
    """Private RAM-only record; response array order has no verified meaning."""

    server_message_id: str = field(repr=False)
    direction: str
    message_type: int
    content: str = field(repr=False)


@dataclass(frozen=True)
class PddBacklogObservation:
    state: str
    reason: str
    messages: tuple[PddBacklogMessage, ...] = field(default=(), repr=False)
    pagination_marker_type: str = "missing"

    @property
    def can_auto_reply(self):
        return False

    @property
    def tail_verified(self):
        return False

    @property
    def pending_state(self):
        return "UNKNOWN"

    def public_metadata(self):
        """Never export message contents, IDs, account details or raw errors."""
        return {"state": self.state if self.state in {"OBSERVED", "UNKNOWN"} else "UNKNOWN",
            "reason": self.reason if self.reason in _REASONS else "UNREPORTED",
            "read_only": True, "can_auto_reply": False, "tail_verified": False,
            "pending_state": "UNKNOWN", "message_count": len(self.messages),
            "inbound_count": sum(row.direction == "inbound" for row in self.messages),
            "outbound_count": sum(row.direction == "outbound" for row in self.messages),
            "pagination_marker_type": self.pagination_marker_type
                if self.pagination_marker_type in {"missing", "bool", "int", "other"} else "other"}


def _unknown(reason):
    return PddBacklogObservation("UNKNOWN", reason)


def parse_pdd_backlog_history(raw, *, request_id, shop_id, user_id, buyer_id, operator_name):
    """Validate only the sampled ordinary history envelope and exact scope.

    Do not sort by timestamps/IDs, infer a last message, interpret has_more as
    tail completeness, or turn an empty list into zero unanswered customers.
    Another operator's record remains unknown until its mapping is verified.
    """
    shop, user, buyer = (_id(value) for value in (shop_id, user_id, buyer_id))
    if None in (shop, user, buyer) or not _operator(operator_name):
        return _unknown("PDD_BACKLOG_SCOPE_INVALID")
    data = _envelope(raw, request_id, "list")
    if data is None:
        return _unknown("PDD_BACKLOG_RESPONSE_UNVERIFIED")
    messages = data.get("messages")
    if type(messages) is not list or len(messages) > 11 or any(type(row) is not dict for row in messages):
        return _unknown("PDD_BACKLOG_MESSAGES_UNVERIFIED")
    observed, ids = [], set()
    for row in messages:
        msg_id = _id(row.get("msg_id"))
        if msg_id is None:
            return _unknown("PDD_BACKLOG_MESSAGES_UNVERIFIED")
        if msg_id in ids:
            return _unknown("PDD_BACKLOG_AMBIGUOUS_MESSAGE")
        ids.add(msg_id)
        sender, target = row.get("from"), row.get("to")
        if type(sender) is not dict or type(target) is not dict:
            return _unknown("PDD_BACKLOG_DIRECTION_UNVERIFIED")
        roles = (sender.get("role"), target.get("role"))
        if roles == ("user", "mall_cs"):
            if (_id(sender.get("uid")) != buyer or _id(target.get("uid")) != shop
                    or "mall_id" in target and _id(target["mall_id"]) != shop):
                return _unknown("PDD_BACKLOG_TARGET_MISMATCH")
            direction = "inbound"
        elif roles == ("mall_cs", "user"):
            if (_id(sender.get("mall_id")) != shop or _id(target.get("uid")) != buyer
                    or "uid" in sender and _id(sender["uid"]) != shop):
                return _unknown("PDD_BACKLOG_TARGET_MISMATCH")
            if sender.get("csid") != operator_name:
                return _unknown("PDD_BACKLOG_OPERATOR_UNVERIFIED")
            direction = "outbound"
        else:
            return _unknown("PDD_BACKLOG_DIRECTION_UNVERIFIED")
        kind, content = row.get("type"), row.get("content")
        if (type(kind) is not int or not 0 <= kind <= 1000000
                or type(content) is not str or len(content) > 20000):
            return _unknown("PDD_BACKLOG_CONTENT_UNVERIFIED")
        observed.append(PddBacklogMessage(msg_id, direction, kind, content))
    marker = data.get("has_more")
    marker_type = ("missing" if "has_more" not in data else "bool" if type(marker) is bool
                   else "int" if type(marker) is int else "other")
    return PddBacklogObservation("OBSERVED", "PDD_BACKLOG_TAIL_CONTRACT_UNVERIFIED",
                                tuple(observed), marker_type)


def _default_read(shop, user, operator_name, *, payload, timeout, is_current, clock, deadline):
    """One normal authenticated list request, with no reauth/retry/log export."""
    from Channel.pinduoduo.utils.base_request import BaseRequest

    class _SilentLog:
        def __getattr__(self, _name):
            return lambda *_args, **_kwargs: None

    class _ReadOnlyHistoryRequest(BaseRequest):
        def _init_account_info(self):
            self.logger = _SilentLog()
            return super()._init_account_info()

        def _log_request(self, *_args, **_kwargs):
            return None

        def _relogin_and_update_cookies(self):
            return None

        def _execute_with_retry(self, request_func, expect_json=True):
            # Use the ordinary post closure exactly once. Avoid BaseRequest's
            # authentication/offline mutations and raw exception/body logging.
            try:
                response = request_func()
                if getattr(response, "status_code", None) != 200 or expect_json is not True:
                    return None
                if len(response.content) > 262144:
                    return None
                return response.json()
            except Exception:
                return None

    request = _ReadOnlyHistoryRequest(shop_id=shop, user_id=user,
                                     channel_name="pinduoduo", max_retries=0)
    if (request.shop_id != shop or request.user_id != user or request.account_name != operator_name
            or is_current() is not True):
        return None
    now = clock()
    if type(now) not in (int, float) or not math.isfinite(now) or now >= deadline:
        return None
    return request.post(HISTORY_URL, json_data=payload,
                        timeout=min(timeout, deadline - now), allow_redirects=False)


class PddBacklogReadOnlyAdapter:
    """Explicit observation seam; construction never starts a request/worker.

    An injected requester must be bound to the supplied official account, just
    like the original normal BaseRequest. It returns that request's untouched
    raw envelope. This seam never accepts an Inbox row as platform evidence.
    """

    def __init__(self, *, requester=None, clock=time.monotonic, request_id_factory=None):
        self.requester = requester
        self.clock = clock
        self.request_id_factory = request_id_factory

    def read_candidate(self, shop_id, user_id, buyer_id, *, operator_name, is_current, timeout=4.0):
        shop, user, buyer = (_id(value) for value in (shop_id, user_id, buyer_id))
        if (None in (shop, user, buyer) or not _operator(operator_name) or not callable(is_current)
                or self.requester is not None and not callable(self.requester)):
            return _unknown("PDD_BACKLOG_SCOPE_INVALID")
        if (type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 8
                or not callable(self.clock)
                or self.request_id_factory is not None and not callable(self.request_id_factory)):
            return _unknown("PDD_BACKLOG_LIMIT_INVALID")
        try:
            started = self.clock()
            if type(started) not in (int, float) or not math.isfinite(started):
                return _unknown("PDD_BACKLOG_CLOCK_INVALID")
            deadline = started + timeout
            if is_current() is not True:
                return _unknown("PDD_BACKLOG_CONTEXT_CHANGED")
            now = self.clock()
            if type(now) not in (int, float) or not math.isfinite(now) or now < started:
                return _unknown("PDD_BACKLOG_CLOCK_INVALID")
            if now >= deadline:
                return _unknown("PDD_BACKLOG_EXPIRED")
            request_id = (self.request_id_factory() if self.request_id_factory is not None
                          else int(time.time() * 1000))
            if type(request_id) is not int or not 0 < request_id <= 9007199254740991:
                return _unknown("PDD_BACKLOG_REQUEST_INVALID")
            payload = {"data": {"cmd": "list", "request_id": request_id,
                "list": {"with": {"role": "user", "id": buyer},
                         "start_msg_id": None, "start_index": 0, "size": 11},
                "notUpdateUnreplyTs": True}, "client": "WEB"}
            if is_current() is not True:
                return _unknown("PDD_BACKLOG_CONTEXT_CHANGED")
            prepared = self.clock()
            if type(prepared) not in (int, float) or not math.isfinite(prepared) or prepared < now:
                return _unknown("PDD_BACKLOG_CLOCK_INVALID")
            if prepared >= deadline:
                return _unknown("PDD_BACKLOG_EXPIRED")
            now = prepared
            remaining = min(2.0, deadline - now)
            raw = (self.requester(HISTORY_URL, json_data=payload, timeout=remaining)
                   if self.requester is not None else _default_read(shop, user, operator_name,
                       payload=payload, timeout=remaining, is_current=is_current,
                       clock=self.clock, deadline=deadline))
            returned = self.clock()
            if type(returned) not in (int, float) or not math.isfinite(returned) or returned < now:
                return _unknown("PDD_BACKLOG_CLOCK_INVALID")
            if is_current() is not True:
                return _unknown("PDD_BACKLOG_CONTEXT_CHANGED")
            checked = self.clock()
            if type(checked) not in (int, float) or not math.isfinite(checked) or checked < returned:
                return _unknown("PDD_BACKLOG_CLOCK_INVALID")
            if checked >= deadline:
                return _unknown("PDD_BACKLOG_EXPIRED")
            return parse_pdd_backlog_history(raw, request_id=request_id, shop_id=shop, user_id=user,
                                             buyer_id=buyer, operator_name=operator_name)
        except Exception:
            return _unknown("PDD_BACKLOG_READ_FAILED")
