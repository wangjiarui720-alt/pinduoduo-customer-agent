"""Explicit ordinary-PDD pending discovery; never a tail or reply permit.

The normal unreply endpoint supplies one observed page. A private reference
identifies a direction/scope-checked original row, not its current server tail,
an unattempted local message, or permission to generate/send. This module never
touches Inbox, draft state, the receipt sequence, a queue, or an outbound sender.
Imports and construction perform no database, network or Qt operations.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import json
import math
import time

from core.reception_pdd_confirmation import _id, _operator


PDD_PENDING_DISCOVERY_CONTRACT = "official_pdd_pending_discovery_v1"
WHOAMI_URL = "https://mms.pinduoduo.com/janus/api/new/userinfo"
UNREPLY_URL = "https://mms.pinduoduo.com/plateau/chat/unreply_conversations"
MAX_RESPONSE_BYTES = 262144
_REASONS = frozenset({"PDD_PENDING_SCOPE_INVALID", "PDD_PENDING_LIMIT_INVALID",
    "PDD_PENDING_CLOCK_INVALID", "PDD_PENDING_CONTEXT_CHANGED", "PDD_PENDING_EXPIRED",
    "PDD_PENDING_ACCOUNT_MISMATCH", "PDD_PENDING_WHOAMI_UNVERIFIED",
    "PDD_PENDING_RESPONSE_UNVERIFIED", "PDD_PENDING_PAGE_UNVERIFIED",
    "PDD_PENDING_READ_FAILED", "PDD_PENDING_PAGE_OBSERVED"})
_HINT_FIELDS = frozenset({"is_system_hint", "is_system_hint_mall", "is_system_hint_user",
    "system_hint", "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system"})
_ERROR_FIELDS = frozenset({"error", "error_msg", "errorMsg", "risk", "risk_info", "riskInfo",
    "risk_control", "riskControl", "need_login", "needLogin", "auth_expired", "authExpired"})


@dataclass(frozen=True)
class PddPendingReference:
    """Private RAM discovery identity; observed_at is this read, not receipt."""

    shop_id: str = field(repr=False)
    user_id: str = field(repr=False)
    operator_name: str = field(repr=False)
    buyer_id: str = field(repr=False)
    server_message_id: str = field(repr=False)
    content: str = field(repr=False)
    last_unreply_time: int = field(repr=False)
    generation: int = field(repr=False)
    observed_at: float = field(repr=False)
    page: int = field(default=1, repr=False)

    @property
    def can_auto_reply(self):
        return False

    @property
    def tail_verified(self):
        return False


@dataclass(frozen=True)
class PddPendingObservation:
    state: str
    reason: str
    candidates: tuple[PddPendingReference, ...] = field(default=(), repr=False)
    observed_count: int = 0
    rejected_count: int = 0
    duplicate_buyer_count: int = 0
    has_more: bool | None = None
    page: int = field(default=1, repr=False)

    @property
    def candidate_count(self):
        return len(self.candidates)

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
        """Content/IDs/names/generation/raw errors never cross this boundary."""
        return {"contract": PDD_PENDING_DISCOVERY_CONTRACT,
            "state": self.state if self.state in {"OBSERVED", "UNKNOWN"} else "UNKNOWN",
            "reason": self.reason if self.reason in _REASONS else "UNREPORTED",
            "read_only": True, "page": self.page if _page(self.page) else None,
            "page_size": 100, "page_only": True,
            "complete": False, "can_auto_reply": False, "tail_verified": False,
            "pending_state": "UNKNOWN", "candidate_count": len(self.candidates),
            "observed_count": self.observed_count, "rejected_count": self.rejected_count,
            "duplicate_buyer_count": self.duplicate_buyer_count,
            "has_more": self.has_more if type(self.has_more) is bool else None}


def _unknown(reason, *, page=1):
    return PddPendingObservation("UNKNOWN", reason, page=page if _page(page) else 1)


def _positive_generation(value):
    return type(value) is int and 0 < value <= 1000000000


def _page(value):
    return type(value) is int and 1 <= value <= 256


def _normal_payload(raw):
    # Native success=True is necessary. 1000000 alone is never success. These
    # finite normal-read codes do not authorize a reply or relax identity.
    if type(raw) is not dict or raw.get("success") is not True or type(raw.get("result")) is not dict:
        return None
    for node in (raw, raw["result"]):
        if "success" in node and node["success"] is not True:
            return None
        for key in ("error_code", "errorCode"):
            if key in node and (type(node[key]) is not int or node[key] not in {0, 1000000}):
                return None
        for key in _ERROR_FIELDS:
            value = node.get(key)
            if key in node and not (value is None or value is False or type(value) is str and not value):
                return None
    return raw["result"]


def _row_buyers(row):
    """All original buyer identities count, including contradictory bad rows."""
    if type(row) is not dict:
        return set()
    buyers = set()
    for key in ("from", "to"):
        value = row.get(key)
        if type(value) is dict and type(value.get("role")) is str and value["role"] == "user":
            buyer = _id(value.get("uid"))
            if buyer is not None:
                buyers.add(buyer)
    info = row.get("user_info")
    if type(info) is dict:
        buyer = _id(info.get("uid"))
        if buyer is not None:
            buyers.add(buyer)
    return buyers


def _reference(row, *, shop, user, operator_name, generation, observed_at, page):
    if type(row) is not dict or "context" in row or "mall_context" in row:
        return None
    if any(key in row and (type(row[key]) is not int or row[key] != 0) for key in _HINT_FIELDS):
        return None
    sender, target, info = row.get("from"), row.get("to"), row.get("user_info")
    if any(type(value) is not dict for value in (sender, target, info)):
        return None
    if (type(sender.get("role")) is not str or sender["role"] != "user"
            or type(target.get("role")) is not str or target["role"] != "mall_cs"):
        return None
    buyer, message = _id(sender.get("uid")), _id(row.get("msg_id"))
    if (buyer is None or message is None or _id(info.get("uid")) != buyer
            or _id(target.get("uid")) != shop
            or "mall_id" in target and _id(target["mall_id"]) != shop):
        return None
    content, unreply = row.get("content"), row.get("last_unreply_time")
    if (type(row.get("type")) is not int or row["type"] != 0
            or type(content) is not str or not content.strip() or len(content) > 20000
            or type(unreply) is not int or unreply <= 0):
        return None
    return PddPendingReference(shop, user, operator_name, buyer, message, content,
                               unreply, generation, float(observed_at), page)


def parse_pdd_pending_discovery(raw, *, shop_id, user_id, operator_name, generation, observed_at, page=1):
    """Pure one-page parsing. No raw array order is promoted to latest tail."""
    shop, user = _id(shop_id), _id(user_id)
    if not _page(page):
        return _unknown("PDD_PENDING_LIMIT_INVALID")
    if (shop is None or user is None or not _operator(operator_name) or not _positive_generation(generation)
            or type(observed_at) not in (int, float) or not math.isfinite(observed_at) or observed_at < 0):
        return _unknown("PDD_PENDING_SCOPE_INVALID", page=page)
    data = _normal_payload(raw)
    if data is None:
        return _unknown("PDD_PENDING_RESPONSE_UNVERIFIED", page=page)
    rows = data.get("conversations")
    if (type(rows) is not list or len(rows) > 100 or type(data.get("has_more")) is not bool
            or "page" in data and (not _page(data["page"]) or data["page"] != page)):
        return _unknown("PDD_PENDING_PAGE_UNVERIFIED", page=page)
    buyer_counts, message_counts = Counter(), Counter()
    for row in rows:
        buyer_counts.update(_row_buyers(row))
        message = _id(row.get("msg_id")) if type(row) is dict else None
        if message is not None:
            message_counts[message] += 1
    candidates = []
    for row in rows:
        candidate = _reference(row, shop=shop, user=user, operator_name=operator_name,
                               generation=generation, observed_at=observed_at, page=page)
        if (candidate is not None and buyer_counts[candidate.buyer_id] == 1
                and message_counts[candidate.server_message_id] == 1):
            candidates.append(candidate)
    return PddPendingObservation("OBSERVED", "PDD_PENDING_PAGE_OBSERVED", tuple(candidates),
        len(rows), len(rows) - len(candidates), sum(count > 1 for count in buyer_counts.values()), data["has_more"], page)


def _default_request_factory(shop, user, *, clock, deadline):
    """One original DB account; no credentials copied to public metadata."""
    from Channel.pinduoduo.utils.base_request import BaseRequest

    class _SilentLog:
        def __getattr__(self, _name):
            return lambda *_args, **_kwargs: None

    class _DiscoveryRequest(BaseRequest):
        def _init_account_info(self):
            self.logger = _SilentLog()
            return super()._init_account_info()

        def _log_request(self, *_args, **_kwargs):
            return None

        def _relogin_and_update_cookies(self):
            return None

        def _mark_account_offline(self):
            return None

        def _execute_with_retry(self, request_func, expect_json=True):
            response = None
            try:
                if expect_json is not True or clock() >= deadline:
                    return None
                response = request_func()
                if type(response.status_code) is not int or response.status_code != 200:
                    return None
                body = bytearray()
                for chunk in response.iter_content(chunk_size=8192):
                    if clock() >= deadline or type(chunk) is not bytes:
                        return None
                    if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                        return None
                    body.extend(chunk)
                if clock() >= deadline:
                    return None
                return json.loads(body)
            except Exception:
                return None
            finally:
                if response is not None:
                    try:
                        response.close()
                    except Exception:
                        pass

    return _DiscoveryRequest(shop_id=shop, user_id=user, channel_name="pinduoduo", max_retries=0)


class PddPendingDiscoveryAdapter:
    """An explicit page observer; construction never starts a worker/request."""

    def __init__(self, *, request_factory=None, clock=time.monotonic):
        self.request_factory = request_factory
        self.clock = clock

    def read_once(self, shop_id, user_id, *, operator_name, generation, is_current,
                  timeout=12.0, request_timeout=4.0, page=1):
        """Fresh same-account whoami then one explicit normal page/100 read.

        is_current must capture the caller's same SID/account/generation. It is
        checked around construction, every request and parsing. observed_at is
        the read observation time, never a new-receipt timestamp for old text.
        """
        shop, user = _id(shop_id), _id(user_id)
        def unknown(reason):
            return _unknown(reason, page=page)

        if not _page(page):
            return unknown("PDD_PENDING_LIMIT_INVALID")
        if (shop is None or user is None or not _operator(operator_name) or not _positive_generation(generation)
                or not callable(is_current) or not callable(self.clock)
                or self.request_factory is not None and not callable(self.request_factory)):
            return unknown("PDD_PENDING_SCOPE_INVALID")
        if any(type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= maximum
               for value, maximum in ((timeout, 12), (request_timeout, 4))):
            return unknown("PDD_PENDING_LIMIT_INVALID")
        try:
            started = self.clock()
            if type(started) not in (int, float) or not math.isfinite(started) or started < 0:
                return unknown("PDD_PENDING_CLOCK_INVALID")
            deadline, last = started + timeout, started

            def guard():
                nonlocal last
                try:
                    if is_current() is not True:
                        return "PDD_PENDING_CONTEXT_CHANGED"
                except Exception:
                    return "PDD_PENDING_CONTEXT_CHANGED"
                now = self.clock()
                if type(now) not in (int, float) or not math.isfinite(now) or now < last:
                    return "PDD_PENDING_CLOCK_INVALID"
                last = now
                return "PDD_PENDING_EXPIRED" if now >= deadline else ""

            reason = guard()
            if reason:
                return unknown(reason)
            request = (self.request_factory or _default_request_factory)(shop, user, clock=self.clock, deadline=deadline)

            def bound_account():
                return (request.shop_id == shop and request.user_id == user
                        and type(request.account_name) is str and request.account_name == operator_name)

            reason = guard()
            if reason:
                return unknown(reason)
            if not bound_account():
                return unknown("PDD_PENDING_ACCOUNT_MISMATCH")
            whoami = request.post(WHOAMI_URL, data="", timeout=min(request_timeout, deadline - last),
                                  allow_redirects=False, stream=True)
            reason = guard()
            if reason:
                return unknown(reason)
            if not bound_account():
                return unknown("PDD_PENDING_ACCOUNT_MISMATCH")
            account = _normal_payload(whoami)
            if (account is None or _id(account.get("mall_id")) != shop or _id(account.get("id")) != user
                    or type(account.get("username")) is not str or account["username"] != operator_name):
                return unknown("PDD_PENDING_WHOAMI_UNVERIFIED")
            reason = guard()
            if reason:
                return unknown(reason)
            if not bound_account():
                return unknown("PDD_PENDING_ACCOUNT_MISMATCH")
            raw = request.post(UNREPLY_URL, json_data={"page": page, "size": 100},
                               timeout=min(request_timeout, deadline - last), allow_redirects=False, stream=True)
            reason = guard()
            if reason:
                return unknown(reason)
            if not bound_account():
                return unknown("PDD_PENDING_ACCOUNT_MISMATCH")
            observation = parse_pdd_pending_discovery(raw, shop_id=shop, user_id=user,
                operator_name=operator_name, generation=generation, observed_at=last, page=page)
            reason = guard()
            if reason:
                return unknown(reason)
            return observation if bound_account() else unknown("PDD_PENDING_ACCOUNT_MISMATCH")
        except Exception:
            return unknown("PDD_PENDING_READ_FAILED")
