"""Independent bounded fresh-PDD pending/tail V1, without reply authority.

One original account performs whoami, pending page, normal MAX/null history
first batch and pending page again. This is a current first-batch proof, never
complete historical replay or a new WebSocket receipt. No construction/import
starts IO and no path claims Inbox, queues work, generates text or sends it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import time

from core.reception_pdd_confirmation import HISTORY_URL, _envelope, _id, _operator
from core.reception_pdd_pending import (PddPendingReference, WHOAMI_URL, UNREPLY_URL,
    _HINT_FIELDS, _default_request_factory, _normal_payload, _page, parse_pdd_pending_discovery)


PDD_PENDING_TAIL_CONTRACT = "official_pdd_fresh_pending_tail_v1"
_REASONS = frozenset({"PDD_PENDING_TAIL_SCOPE_INVALID", "PDD_PENDING_TAIL_LIMIT_INVALID",
    "PDD_PENDING_TAIL_CLOCK_INVALID", "PDD_PENDING_TAIL_CONTEXT_CHANGED",
    "PDD_PENDING_TAIL_WATERMARK_UNVERIFIED", "PDD_PENDING_TAIL_WATERMARK_CHANGED",
    "PDD_PENDING_TAIL_EXPIRED", "PDD_PENDING_TAIL_ACCOUNT_MISMATCH",
    "PDD_PENDING_TAIL_WHOAMI_UNVERIFIED", "PDD_PENDING_TAIL_PENDING_UNVERIFIED",
    "PDD_PENDING_TAIL_PENDING_CHANGED", "PDD_PENDING_TAIL_HISTORY_UNVERIFIED",
    "PDD_PENDING_TAIL_HISTORY_SCOPE_UNVERIFIED", "PDD_PENDING_TAIL_HISTORY_ID_UNVERIFIED",
    "PDD_PENDING_TAIL_HISTORY_AMBIGUOUS", "PDD_PENDING_TAIL_HISTORY_CANDIDATE_MISMATCH",
    "PDD_PENDING_TAIL_NEWER_OFFICIAL_RECORD", "PDD_PENDING_TAIL_READ_FAILED",
    "PDD_PENDING_TAIL_VERIFIED"})


@dataclass(frozen=True)
class FreshPddPendingProof:
    """RAM proof for a later shared claim; it cannot authorize a sender."""

    reference: PddPendingReference = field(repr=False)
    started_at: float = field(repr=False)
    observed_at: float = field(repr=False)
    receipt_watermark: int = field(repr=False)
    history_message_count: int = field(repr=False)
    expires_at: float = field(repr=False)

    @property
    def can_auto_reply(self):
        return False

    @property
    def tail_verified(self):
        return True


@dataclass(frozen=True)
class PddPendingTailObservation:
    state: str
    reason: str
    proof: FreshPddPendingProof | None = field(default=None, repr=False)
    request_count: int = 0
    history_message_count: int = 0

    @property
    def can_auto_reply(self):
        return False

    @property
    def tail_verified(self):
        return self.state == "VERIFIED" and type(self.proof) is FreshPddPendingProof

    def public_metadata(self):
        return {"contract": PDD_PENDING_TAIL_CONTRACT,
            "state": self.state if self.state in {"VERIFIED", "UNKNOWN"} else "UNKNOWN",
            "reason": self.reason if self.reason in _REASONS else "UNREPORTED", "read_only": True,
            "can_auto_reply": False, "tail_verified": self.tail_verified, "pending_state": "UNKNOWN",
            "first_batch_only": True, "complete": False, "request_count": self.request_count,
            "history_message_count": self.history_message_count}


def _decimal_id(value):
    if type(value) is int:
        value = str(value) if value > 0 else ""
    if (type(value) is not str or not 1 <= len(value) <= 256 or value[0] == "0"
            or not value.isascii() or not value.isdecimal()):
        return None
    return value


def _reference_valid(reference):
    return (type(reference) is PddPendingReference
        and all(_id(value) is not None and _id(value) == value
                for value in (reference.shop_id, reference.user_id, reference.buyer_id))
        and _operator(reference.operator_name)
        and _decimal_id(reference.server_message_id) is not None
        and type(reference.content) is str and bool(reference.content.strip()) and len(reference.content) <= 20000
        and type(reference.last_unreply_time) is int and reference.last_unreply_time > 0
        and type(reference.generation) is int and 0 < reference.generation <= 1000000000
        and _page(reference.page)
        and type(reference.observed_at) in (int, float) and math.isfinite(reference.observed_at)
        and reference.observed_at >= 0)


def _pending_matches(raw, reference, observed_at):
    observation = parse_pdd_pending_discovery(raw, shop_id=reference.shop_id, user_id=reference.user_id,
        operator_name=reference.operator_name, generation=reference.generation, observed_at=observed_at,
        page=reference.page)
    if observation.state != "OBSERVED":
        return "PDD_PENDING_TAIL_PENDING_UNVERIFIED"
    matches = [candidate for candidate in observation.candidates if candidate.buyer_id == reference.buyer_id]
    if len(matches) != 1:
        return "PDD_PENDING_TAIL_PENDING_CHANGED"
    found = matches[0]
    if (found.server_message_id != reference.server_message_id or found.content != reference.content
            or found.last_unreply_time != reference.last_unreply_time):
        return "PDD_PENDING_TAIL_PENDING_CHANGED"
    return ""


def _history_payload(raw, request_id):
    # New V1 recognizes only the already verified finite normal HTTP success
    # wrapper. Preserve raw and the old parser's public contract unchanged.
    payload = _normal_payload(raw)
    if payload is None:
        return None
    normalized = dict(raw)
    normalized["result"] = dict(payload)
    for node in (normalized, normalized["result"]):
        if node.get("error_code") == 1000000:
            node.pop("error_code")
    return _envelope(normalized, request_id, "list")


def _history_direction(row, reference):
    sender, target = row.get("from"), row.get("to")
    if type(sender) is not dict or type(target) is not dict:
        return None
    if type(sender.get("role")) is not str or type(target.get("role")) is not str:
        return None
    roles = sender["role"], target["role"]
    if roles == ("user", "mall_cs"):
        if (_id(sender.get("uid")) == reference.buyer_id and _id(target.get("uid")) == reference.shop_id
                and ("mall_id" not in target or _id(target["mall_id"]) == reference.shop_id)):
            return "inbound"
    elif roles == ("mall_cs", "user"):
        # A different operator's official outbound is still a newer reply.
        # csid is intentionally not used to discard/ignore such records.
        if (_id(sender.get("mall_id")) == reference.shop_id and _id(target.get("uid")) == reference.buyer_id
                and ("uid" not in sender or _id(sender["uid"]) == reference.shop_id)):
            return "outbound"
    return None


def _check_history(raw, request_id, reference):
    data = _history_payload(raw, request_id)
    rows = data.get("messages") if data is not None else None
    if type(rows) is not list or not 1 <= len(rows) <= 11 or any(type(row) is not dict for row in rows):
        return "PDD_PENDING_TAIL_HISTORY_UNVERIFIED", 0
    ids, target, newer = set(), [], False
    candidate_id = _decimal_id(reference.server_message_id)
    candidate_order = (len(candidate_id), candidate_id)
    for row in rows:
        message_id = _decimal_id(row.get("msg_id"))
        if message_id is None:
            return "PDD_PENDING_TAIL_HISTORY_ID_UNVERIFIED", len(rows)
        if message_id in ids:
            return "PDD_PENDING_TAIL_HISTORY_AMBIGUOUS", len(rows)
        ids.add(message_id)
        direction = _history_direction(row, reference)
        if direction is None:
            return "PDD_PENDING_TAIL_HISTORY_SCOPE_UNVERIFIED", len(rows)
        if (len(message_id), message_id) > candidate_order:
            # Initial V1 has no system/no-hint exceptions: every larger
            # original scoped record blocks, regardless of body/type/operator.
            newer = True
        if message_id == candidate_id:
            target.append((row, direction))
    if newer:
        return "PDD_PENDING_TAIL_NEWER_OFFICIAL_RECORD", len(rows)
    if len(target) != 1:
        return "PDD_PENDING_TAIL_HISTORY_CANDIDATE_MISMATCH", len(rows)
    row, direction = target[0]
    if (direction != "inbound" or type(row.get("type")) is not int or row["type"] != 0
            or type(row.get("content")) is not str or row["content"] != reference.content
            or "context" in row or "mall_context" in row
            or any(key in row and (type(row[key]) is not int or row[key] != 0) for key in _HINT_FIELDS)):
        return "PDD_PENDING_TAIL_HISTORY_CANDIDATE_MISMATCH", len(rows)
    return "", len(rows)


class PddPendingTailAdapter:
    def __init__(self, *, request_factory=None, clock=time.monotonic, request_id_factory=None):
        self.request_factory = request_factory
        self.clock = clock
        self.request_id_factory = request_id_factory

    def read_once(self, reference, *, is_current, receipt_watermark, timeout=12.0, request_timeout=4.0):
        """The caller owns real source owner/auth/generation/token guards.

        is_current must bind the reference to that same original worker/SID,
        canonical account, source owner, auth epochs, generation and run token.
        receipt_watermark returns that worker's nonnegative exact integer. This
        module never fabricates either guard, advances a cut, or changes latest.
        """
        requests, history_count = 0, 0

        def unknown(reason):
            return PddPendingTailObservation("UNKNOWN", reason, request_count=requests,
                                             history_message_count=history_count)

        if (not _reference_valid(reference) or not callable(is_current) or not callable(receipt_watermark)
                or not callable(self.clock) or self.request_factory is not None and not callable(self.request_factory)
                or self.request_id_factory is not None and not callable(self.request_id_factory)):
            return unknown("PDD_PENDING_TAIL_SCOPE_INVALID")
        if any(type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= maximum
               for value, maximum in ((timeout, 12), (request_timeout, 4))):
            return unknown("PDD_PENDING_TAIL_LIMIT_INVALID")
        try:
            started = self.clock()
            if type(started) not in (int, float) or not math.isfinite(started) or started < 0:
                return unknown("PDD_PENDING_TAIL_CLOCK_INVALID")
            deadline, last, held_watermark = started + timeout, started, None

            def guard():
                nonlocal held_watermark, last
                try:
                    if is_current() is not True:
                        return "PDD_PENDING_TAIL_CONTEXT_CHANGED"
                    watermark = receipt_watermark()
                    if type(watermark) is not int or not 0 <= watermark <= 9007199254740991:
                        return "PDD_PENDING_TAIL_WATERMARK_UNVERIFIED"
                    if held_watermark is not None and watermark != held_watermark:
                        return "PDD_PENDING_TAIL_WATERMARK_CHANGED"
                    if is_current() is not True:
                        return "PDD_PENDING_TAIL_CONTEXT_CHANGED"
                except Exception:
                    return "PDD_PENDING_TAIL_CONTEXT_CHANGED"
                now = self.clock()
                if type(now) not in (int, float) or not math.isfinite(now) or now < last:
                    return "PDD_PENDING_TAIL_CLOCK_INVALID"
                last = now
                if now >= deadline:
                    return "PDD_PENDING_TAIL_EXPIRED"
                # is_current may synchronously process/revoke source state.
                # Sample again after that callback, without renewing the cut
                # or deadline, so its new receipt cannot leave an old stamp.
                try:
                    after_current = receipt_watermark()
                except Exception:
                    return "PDD_PENDING_TAIL_CONTEXT_CHANGED"
                if type(after_current) is not int or not 0 <= after_current <= 9007199254740991:
                    return "PDD_PENDING_TAIL_WATERMARK_UNVERIFIED"
                if after_current != watermark:
                    return "PDD_PENDING_TAIL_WATERMARK_CHANGED"
                now = self.clock()
                if type(now) not in (int, float) or not math.isfinite(now) or now < last:
                    return "PDD_PENDING_TAIL_CLOCK_INVALID"
                last = now
                if now >= deadline:
                    return "PDD_PENDING_TAIL_EXPIRED"
                held_watermark = after_current
                return ""

            reason = guard()
            if reason:
                return unknown(reason)
            request = (self.request_factory or _default_request_factory)(reference.shop_id, reference.user_id,
                                                                         clock=self.clock, deadline=deadline)

            def bound():
                return (request.shop_id == reference.shop_id and request.user_id == reference.user_id
                    and type(request.account_name) is str and request.account_name == reference.operator_name)

            def check():
                reason = guard()
                return reason or ("" if bound() else "PDD_PENDING_TAIL_ACCOUNT_MISMATCH")

            def post(url, **kwargs):
                nonlocal requests
                requests += 1
                return request.post(url, timeout=min(request_timeout, deadline - last),
                                    allow_redirects=False, stream=True, **kwargs)

            reason = check()
            if reason:
                return unknown(reason)
            whoami = post(WHOAMI_URL, data="")
            reason = check()
            if reason:
                return unknown(reason)
            account = _normal_payload(whoami)
            if (account is None or _id(account.get("id")) != reference.user_id
                    or _id(account.get("mall_id")) != reference.shop_id
                    or type(account.get("username")) is not str or account["username"] != reference.operator_name):
                return unknown("PDD_PENDING_TAIL_WHOAMI_UNVERIFIED")
            reason = check()
            if reason:
                return unknown(reason)
            pending = post(UNREPLY_URL, json_data={"page": reference.page, "size": 100})
            reason = check()
            if reason:
                return unknown(reason)
            reason = _pending_matches(pending, reference, last)
            if reason:
                return unknown(reason)
            request_id = self.request_id_factory() if self.request_id_factory is not None else int(time.time() * 1000)
            if type(request_id) is not int or not 0 < request_id <= 9007199254740991:
                return unknown("PDD_PENDING_TAIL_SCOPE_INVALID")
            reason = check()
            if reason:
                return unknown(reason)
            history = post(HISTORY_URL, json_data={"data": {"cmd": "list", "request_id": request_id,
                "list": {"with": {"role": "user", "id": reference.buyer_id}, "start_msg_id": None,
                         "start_index": 0, "size": 11}, "notUpdateUnreplyTs": True}, "client": "WEB"})
            reason = check()
            if reason:
                return unknown(reason)
            reason, history_count = _check_history(history, request_id, reference)
            if reason:
                return unknown(reason)
            reason = check()
            if reason:
                return unknown(reason)
            pending_again = post(UNREPLY_URL, json_data={"page": reference.page, "size": 100})
            reason = check()
            if reason:
                return unknown(reason)
            reason = _pending_matches(pending_again, reference, last)
            if reason:
                return unknown(reason)
            reason = check()
            if reason:
                return unknown(reason)
            proof = FreshPddPendingProof(reference, float(started), float(last), held_watermark,
                                         history_count, float(deadline))
            return PddPendingTailObservation("VERIFIED", "PDD_PENDING_TAIL_VERIFIED", proof, requests, history_count)
        except Exception:
            return unknown("PDD_PENDING_TAIL_READ_FAILED")
