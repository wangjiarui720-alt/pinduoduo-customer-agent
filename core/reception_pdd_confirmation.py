"""Exact ordinary-PDD send acknowledgement and independent history proof.

Only the ordinary ``chat/list`` server response can confirm persistence here.
An HTTP send ACK remains ACK. These parsers never use text/time similarity,
SDK local echoes, conversation-ID guesses or an alternative outbound sender.
No imports, construction or pure parsing perform DB/network/Qt operations.
"""
from __future__ import annotations

import math
import time
import unicodedata
from dataclasses import dataclass, field


HISTORY_URL = "https://mms.pinduoduo.com/plateau/chat/list"
_EMPTY = frozenset(("0", "-1", "none", "null", "undefined", "unknown"))


def _id(value):
    if type(value) is int:
        value = str(value) if value > 0 else ""
    if (type(value) is not str or not 0 < len(value) <= 256 or value != value.strip()
            or value.lower() in _EMPTY or any(char.isspace() or unicodedata.category(char)
            in {"Cc", "Cf", "Cs"} for char in value)):
        return None
    return value


def _operator(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and not any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in value))


def _result(state, reason, server_id=None):
    return {"state": state, "reason": reason, "server_message_id": server_id}


def _unknown(reason):
    return _result("UNKNOWN", reason)


def _envelope(raw, request_id, response):
    expected = _id(request_id)
    if expected is None or type(raw) is not dict or raw.get("success") is not True:
        return None
    data = raw.get("result")
    if (type(data) is not dict or data.get("response") != response or data.get("result") != "ok"
            or _id(data.get("request_id")) != expected):
        return None
    for container in (raw, data):
        error = container.get("error_code")
        if error is not None and (type(error) is not int or error != 0):
            return None
    return data


def parse_send_ack(raw, *, request_id):
    """Recognize only the exact ordinary send response and official msg_id.

    The caller owns the original account-bound request. This is not delivery
    confirmation and cannot release an unresolved send reservation.
    """
    data = _envelope(raw, request_id, "send_message")
    if data is None:
        return _unknown("PDD_SEND_ACK_UNVERIFIED")
    server_id = _id(data.get("msg_id"))
    return (_result("ACK", "PDD_SEND_ACK_VERIFIED", server_id) if server_id is not None
            else _unknown("PDD_SEND_ACK_ID_MISSING"))


@dataclass(frozen=True)
class PddSubmittedText:
    """Internal account-bound ACK correlation, not a send or delivery permit."""
    shop_id: str = field(repr=False)
    user_id: str = field(repr=False)
    buyer_id: str = field(repr=False)
    operator_name: str = field(repr=False)
    server_message_id: str = field(repr=False)
    text: str = field(repr=False)


def bind_submitted_text(ticket, *, shop_id, user_id, buyer_id, text):
    """Bind the original authenticated sender's ticket and exact submitted body.

    The caller owns that sender and the live account/run guard. Never construct
    this from a page event, a history result, or an old Inbox outbound ID.
    """
    if (type(ticket) is not dict or any(_id(v) != v for v in (shop_id, user_id, buyer_id))
            or any(v is None for v in (shop_id, user_id, buyer_id))
            or (ticket.get('shop_id'), ticket.get('user_id'), ticket.get('buyer_id')) != (shop_id, user_id, buyer_id)
            or not _operator(ticket.get('operator_name'))
            or type(text) is not str or not text.strip() or len(text) > 50000):
        return None
    ack = parse_send_ack(ticket.get('raw'), request_id=ticket.get('request_id'))
    if ack['state'] != 'ACK':
        return None
    return PddSubmittedText(shop_id, user_id, buyer_id, ticket['operator_name'], ack['server_message_id'], text)


def _submission_matches(submission, shop, user, buyer, server, operator):
    return (type(submission) is PddSubmittedText
        and (submission.shop_id, submission.user_id, submission.buyer_id,
             submission.server_message_id, submission.operator_name) == (shop, user, buyer, server, operator)
        and type(submission.text) is str and 0 < len(submission.text) <= 50000 and bool(submission.text.strip()))


def parse_history_confirmation(raw, *, request_id, shop_id, user_id, buyer_id,
                               server_message_id, operator_name, submission=None):
    """Check an exact ordinary outbound in one independent fresh list response.

    operator_name is the official userinfo.username bound to shop_id/user_id,
    not a UI remark. Live request freshness/cancellation belongs to the reader.
    from.uid is a mall alias. csid/cs_uid are chat namespaces, not guaranteed
    aliases of userinfo.username/id. A bound submission correlates the exact ACK
    ID and body; callers without one retain the legacy exact-name restriction.
    """
    shop, user, buyer, server = (_id(value) for value in (shop_id, user_id, buyer_id, server_message_id))
    if None in (shop, user, buyer, server) or not _operator(operator_name):
        return _unknown("PDD_CONFIRM_SCOPE_INVALID")
    if submission is not None and not _submission_matches(submission, shop, user, buyer, server, operator_name):
        return _unknown("PDD_CONFIRM_SUBMISSION_MISMATCH")
    data = _envelope(raw, request_id, "list")
    if data is None:
        return _unknown("PDD_CONFIRM_RESPONSE_UNVERIFIED")
    messages = data.get("messages")
    if type(messages) is not list or len(messages) > 11 or any(type(item) is not dict for item in messages):
        return _unknown("PDD_CONFIRM_MESSAGES_UNVERIFIED")
    matches = [item for item in messages if _id(item.get("msg_id")) == server]
    if not matches:
        return _unknown("PDD_CONFIRM_NOT_FOUND")
    if len(matches) != 1:
        return _unknown("PDD_CONFIRM_AMBIGUOUS")
    message = matches[0]
    sender, target = message.get("from"), message.get("to")
    if (type(sender) is not dict or type(target) is not dict or sender.get("role") != "mall_cs"
            or target.get("role") != "user" or _id(sender.get("mall_id")) != shop
            or ("uid" in sender and _id(sender["uid"]) != shop)
            or not _operator(sender.get("csid")) or _id(target.get("uid")) != buyer
            or submission is None and sender.get("csid") != operator_name):
        return _unknown("PDD_CONFIRM_TARGET_MISMATCH")
    if (type(message.get("type")) is not int or message["type"] != 0
            or type(message.get("content")) is not str or not message["content"].strip()):
        return _unknown("PDD_CONFIRM_TEXT_UNVERIFIED")
    if any(key in message and (type(message[key]) is not int or message[key] != expected)
           for key, expected in (("is_aut", 0), ("manual_reply", 1))):
        return _unknown("PDD_CONFIRM_AUTOMATION_CONFLICT")
    if submission is not None and message['content'] != submission.text:
        return _unknown("PDD_CONFIRM_CONTENT_MISMATCH")
    return _result("CONFIRMED", "PDD_CONFIRM_OFFICIAL_HISTORY", server)


def _default_post(shop_id, user_id, operator_name, *, payload, timeout):
    # A fresh bounded ordinary request uses credentials only inside the original
    # BaseRequest. Explicitly suppress authentication side effects on expiry;
    # the original expiry response still reaches the strict UNKNOWN parser.
    from Channel.pinduoduo.utils.base_request import BaseRequest

    class _ReadOnlyHistoryRequest(BaseRequest):
        def _relogin_and_update_cookies(self):
            return None

    request = _ReadOnlyHistoryRequest(shop_id=shop_id, user_id=user_id,
                                    channel_name="pinduoduo", max_retries=0)
    if (request.shop_id != shop_id or request.user_id != user_id
            or request.account_name != operator_name):
        return None
    return request.post(HISTORY_URL, json_data=payload, timeout=timeout, allow_redirects=False)


def confirm_pdd_delivery(shop_id, user_id, buyer_id, server_message_id, *, operator_name,
                         is_current=None, requester=None, timeout=4.0, max_reads=3,
                         poll_interval=0.25, clock=time.monotonic, sleep=time.sleep,
                         request_id_factory=None, submission=None):
    """Bounded read-only confirmation of one already-submitted server ID.

    requester(url, *, json_data, timeout) may be injected; it must be bound to
    this exact authenticated account and return the original BaseRequest raw
    response. The default uses the original normal post without retries,
    redirects, new anti-fraud headers or reauthentication. No send is performed.
    is_current is mandatory and must guard the original account/generation
    ticket, including after an operator pause. Every I/O return is rechecked
    against that predicate and the total deadline before it can confirm.
    """
    shop, user, buyer, server = (_id(value) for value in (shop_id, user_id, buyer_id, server_message_id))
    if (None in (shop, user, buyer, server) or not _operator(operator_name)
            or not callable(is_current) or (requester is not None and not callable(requester))):
        return _unknown("PDD_CONFIRM_SCOPE_INVALID")
    if submission is not None and not _submission_matches(submission, shop, user, buyer, server, operator_name):
        return _unknown("PDD_CONFIRM_SUBMISSION_MISMATCH")
    if (type(max_reads) is not int or not 1 <= max_reads <= 3
            or type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 8
            or type(poll_interval) not in (int, float) or not math.isfinite(poll_interval)
            or not 0 <= poll_interval <= 0.5 or not callable(clock) or not callable(sleep)
            or (request_id_factory is not None and not callable(request_id_factory))):
        return _unknown("PDD_CONFIRM_LIMIT_INVALID")
    try:
        started = clock()
        if type(started) not in (int, float) or not math.isfinite(started):
            return _unknown("PDD_CONFIRM_CLOCK_INVALID")
        deadline, last_now, last_id = started + timeout, started, 0
        for attempt in range(max_reads):
            now = clock()
            if type(now) not in (int, float) or not math.isfinite(now) or now < last_now:
                return _unknown("PDD_CONFIRM_CLOCK_INVALID")
            last_now = now
            if is_current() is not True:
                return _unknown("PDD_CONFIRM_CONTEXT_CHANGED")
            now = clock()  # A scope check may itself perform original-DB I/O.
            if type(now) not in (int, float) or not math.isfinite(now) or now < last_now:
                return _unknown("PDD_CONFIRM_CLOCK_INVALID")
            last_now = now
            if now >= deadline:
                return _unknown("PDD_CONFIRM_EXPIRED")
            request_id = request_id_factory() if request_id_factory is not None else int(time.time() * 1000)
            if type(request_id) is not int or not 0 < request_id <= 9007199254740991:
                return _unknown("PDD_CONFIRM_REQUEST_INVALID")
            # The original protocol uses positive millisecond request IDs.
            # Distinct reads cannot accidentally reuse one within a millisecond.
            request_id = max(request_id, last_id + 1)
            if request_id > 9007199254740991:
                return _unknown("PDD_CONFIRM_REQUEST_INVALID")
            last_id = request_id
            payload = {"data": {"cmd": "list", "request_id": request_id,
                "list": {"with": {"role": "user", "id": buyer},
                    "start_msg_id": None, "start_index": 0, "size": 11}, "notUpdateUnreplyTs": True},
                "client": "WEB"}
            remaining = min(2.0, deadline - now)
            raw = (requester(HISTORY_URL, json_data=payload, timeout=remaining) if requester is not None else
                _default_post(shop, user, operator_name, payload=payload, timeout=remaining))
            now = clock()
            if type(now) not in (int, float) or not math.isfinite(now) or now < last_now:
                return _unknown("PDD_CONFIRM_CLOCK_INVALID")
            last_now = now
            if is_current() is not True:
                return _unknown("PDD_CONFIRM_CONTEXT_CHANGED")
            now = clock()
            if type(now) not in (int, float) or not math.isfinite(now) or now < last_now:
                return _unknown("PDD_CONFIRM_CLOCK_INVALID")
            last_now = now
            if now >= deadline:
                return _unknown("PDD_CONFIRM_EXPIRED")
            result = parse_history_confirmation(raw, request_id=request_id, shop_id=shop, user_id=user,
                buyer_id=buyer, server_message_id=server, operator_name=operator_name, submission=submission)
            if result["state"] == "CONFIRMED" or result["reason"] != "PDD_CONFIRM_NOT_FOUND":
                return result
            if attempt + 1 < max_reads:
                sleep(min(poll_interval, max(0.0, deadline - now)))
        return _unknown("PDD_CONFIRM_NOT_FOUND")
    except Exception:
        # Exceptions can embed headers, credentials, response bodies or IDs.
        return _unknown("PDD_CONFIRM_READ_FAILED")
