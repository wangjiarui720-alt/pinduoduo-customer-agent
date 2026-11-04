"""拼多多消息同步只读客户端。

该接口只作为 WebSocket 丢消息后的人工/低频补偿入口，不自动替代 Titan。
响应字段未经真实样本确认时，解析器返回 UNKNOWN，不把空响应当成没有消息。
"""
from __future__ import annotations

from typing import Any, Iterable

from core.reception_ingress import _identifier
from ..base_request import BaseRequest


SYNC_MESSAGE_URL = "https://mms.pinduoduo.com/plateau/sync/message"

# ``1000000`` is the success marker observed on the workbench status endpoint.
# It is intentionally not treated as a generic success code for other APIs.
WORKBENCH_SUCCESS_ERROR_CODE = 1000000


def _walk_dicts(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _walk_dicts_with_parents(value: Any, parents: tuple = ()):
    """Keep only the path to each node; unrelated sibling scopes do not apply."""
    if isinstance(value, dict):
        yield value, parents
        for child in value.values():
            yield from _walk_dicts_with_parents(child, parents + (value,))
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts_with_parents(child, parents)


def _shop_scope_matches(scope: dict, shop_id: str) -> bool:
    if "shop_id" not in scope or scope["shop_id"] is None or scope["shop_id"] == "":
        return True
    value = scope["shop_id"]
    return (not isinstance(value, bool) and isinstance(value, (str, int))
            and str(value) == shop_id)


def normalize_sync_item(raw: dict[str, Any], shop_id: str) -> dict[str, Any] | None:
    """仅映射明确字段；缺少平台消息 ID 或买家 ID 时拒绝入库。"""
    message = raw.get("message") if isinstance(raw.get("message"), dict) else raw
    from_data = message.get("from") if isinstance(message.get("from"), dict) else {}
    content = message.get("content")
    if content is None:
        content = raw.get("content")
    message_id = _first_present(
        message, "msg_id", "message_id", "msgId", "messageId"
    ) or _first_present(raw, "msg_id", "message_id", "msgId", "messageId")
    buyer_id = (
        _first_present(message, "buyer_id", "buyerId", "uid", "user_id", "userId")
        or _first_present(from_data, "uid", "user_id", "userId")
        or _first_present(raw, "buyer_id", "buyerId", "uid", "user_id", "userId")
    )
    if not str(message_id or "").strip() or not str(buyer_id or "").strip():
        return None
    if content is None:
        return None
    return {
        "shop_id": str(raw.get("shop_id") or shop_id),
        "buyer_id": str(buyer_id),
        "conversation_id": str(
            _first_present(message, "conversation_id", "conversationId", "conversation")
            or _first_present(raw, "conversation_id", "conversationId", "conversation")
            or ""
        ),
        "message_id": str(message_id),
        "content": str(content),
        "timestamp": (
            _first_present(message, "ts", "timestamp", "created_at", "create_time", "send_time")
            or _first_present(raw, "ts", "timestamp", "created_at", "create_time", "send_time")
        ),
    }


def _first_present(data: dict[str, Any], *keys: str) -> Any:
    """读取已知字段别名；不做模糊键名推断。"""
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return None


def _strict_nonnegative_int(value: Any) -> bool:
    """Accept only integer sequence/count values, never bool/float/string."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _error_code(response: dict[str, Any], success_codes=(None, 0, "0")) -> Any:
    """Return the first explicit error, checking both independent aliases."""
    for key in ("error_code", "errorCode"):
        value = response.get(key)
        if value not in success_codes:
            return value
    return None


def parse_init_state_response(response: Any) -> dict[str, Any]:
    """Parse a sampled ``sync/get_init_state`` response without creating a cursor.

    The returned sequence values are only an observed initialization baseline. They
    are deliberately marked unusable as a compensation checkpoint until a matching
    ``sync/message`` request/response pair proves how the platform consumes them.
    """
    base = {
        "state": "UNKNOWN",
        "init_sync_value": None,
        "server_time": None,
        "platform_sync_status": "UNKNOWN",
        "usable_as_checkpoint": False,
    }
    if not isinstance(response, dict):
        base["reason"] = "INVALID_RESPONSE"
        return base
    if response.get("success") is False:
        base["state"] = "FAILED"
        base["reason"] = "RESPONSE_SUCCESS_FALSE"
        return base
    code = _error_code(response)
    if code not in (None, 0, "0"):
        base["state"] = "FAILED"
        base["reason"] = f"ERROR_{code}"
        return base
    if response.get("success") is not True:
        base["reason"] = "UNVERIFIED_SUCCESS_FLAG"
        return base

    result = response.get("result")
    if not isinstance(result, dict):
        base["reason"] = "MISSING_RESULT"
        return base
    nested_code = _error_code(result)
    if nested_code not in (None, 0, "0"):
        base["state"] = "FAILED"
        base["reason"] = f"ERROR_{nested_code}"
        return base
    values = result.get("init_sync_value")
    server_time = result.get("server_time")
    if not isinstance(values, list) or not values:
        base["reason"] = "INVALID_INIT_SYNC_VALUE"
        return base
    if not _strict_nonnegative_int(server_time):
        base["reason"] = "INVALID_SERVER_TIME"
        return base

    parsed_values: list[dict[str, int]] = []
    seen_types: set[int] = set()
    for value in values:
        if not isinstance(value, dict):
            base["reason"] = "INVALID_SEQ_ENTRY"
            return base
        seq_type = value.get("seq_type")
        seq_id = value.get("seq_id")
        if not _strict_nonnegative_int(seq_type) or not _strict_nonnegative_int(seq_id):
            base["reason"] = "INVALID_SEQ_VALUE"
            return base
        if seq_type in seen_types:
            base["reason"] = "DUPLICATE_SEQ_TYPE"
            return base
        seen_types.add(seq_type)
        parsed_values.append({"seq_type": seq_type, "seq_id": seq_id})

    base.update({
        "state": "PARSED",
        "init_sync_value": parsed_values,
        "server_time": server_time,
        "reason": "INIT_STATE_RESPONSE",
    })
    return base


def parse_workbench_status_response(response: Any) -> dict[str, Any]:
    """Parse the read-only workbench status snapshot.

    ``waitAnswerCount`` is a platform count fact. A zero is meaningful only for
    this endpoint and does not prove that Titan or the compensation scanner saw
    every message.
    """
    base = {
        "state": "UNKNOWN",
        "count": None,
        "wait_answer_count": None,
        "reply_status": None,
        "latest_msg_date": None,
        "platform_sync_status": "UNKNOWN",
    }
    if not isinstance(response, dict):
        base["reason"] = "INVALID_RESPONSE"
        return base
    if response.get("success") is False:
        base["state"] = "FAILED"
        base["reason"] = "RESPONSE_SUCCESS_FALSE"
        return base
    code = _error_code(response, (None, 0, "0", WORKBENCH_SUCCESS_ERROR_CODE, str(WORKBENCH_SUCCESS_ERROR_CODE)))
    if code not in (None, 0, "0", WORKBENCH_SUCCESS_ERROR_CODE, str(WORKBENCH_SUCCESS_ERROR_CODE)):
        base["state"] = "FAILED"
        base["reason"] = f"ERROR_{code}"
        return base
    if response.get("success") is not True:
        base["reason"] = "UNVERIFIED_SUCCESS_FLAG"
        return base

    result = response.get("result")
    if not isinstance(result, dict):
        base["reason"] = "MISSING_RESULT"
        return base
    nested_code = _error_code(result, (None, 0, "0", WORKBENCH_SUCCESS_ERROR_CODE, str(WORKBENCH_SUCCESS_ERROR_CODE)))
    if nested_code not in (
        None,
        0,
        "0",
        WORKBENCH_SUCCESS_ERROR_CODE,
        str(WORKBENCH_SUCCESS_ERROR_CODE),
    ):
        base["state"] = "FAILED"
        base["reason"] = f"ERROR_{nested_code}"
        return base
    reply_status = result.get("replyStatus")
    latest_msg_date = result.get("latestMsgDate")
    if isinstance(reply_status, bool):
        base["reply_status"] = reply_status
    if _strict_nonnegative_int(latest_msg_date):
        base["latest_msg_date"] = latest_msg_date

    count = result.get("waitAnswerCount")
    if not _strict_nonnegative_int(count):
        base["reason"] = "INVALID_WAIT_ANSWER_COUNT"
        return base
    base.update({
        "state": "YES" if count > 0 else "NO",
        "count": count,
        "wait_answer_count": count,
        "reason": "WORKBENCH_STATUS",
    })
    return base


def parse_sync_response(response: Any, shop_id: str) -> dict[str, Any]:
    """解析同步响应并保留 UNKNOWN 语义，不暴露原始 Cookie/响应体。"""
    if not isinstance(response, dict):
        return {"state": "UNKNOWN", "items": None, "count": None, "reason": "INVALID_RESPONSE"}
    result = response.get("result") if isinstance(response.get("result"), dict) else {}
    for container in (response, result):
        # Both aliases can be present. A string "0" in one field must not
        # mask an explicit nonzero error in the other.
        for key in ("error_code", "errorCode"):
            explicit_error = container.get(key)
            if explicit_error not in (None, 0, "0"):
                return {
                    "state": "FAILED",
                    "items": None,
                    "count": None,
                    "reason": f"ERROR_{explicit_error}",
                }
    # An explicit failed response must not become a successful message batch
    # or a confirmed empty result merely because it also contains a list.
    if response.get("success") is False:
        return {"state": "FAILED", "items": None, "count": None, "reason": "RESPONSE_SUCCESS_FALSE"}
    # A missing/noncanonical target cannot authorize even a structurally empty
    # response. Explicit platform errors above keep their existing priority.
    if (isinstance(shop_id, bool) or not isinstance(shop_id, (str, int))
            or isinstance(shop_id, int) and shop_id <= 0 or not _identifier(str(shop_id))):
        return {"state": "UNKNOWN", "items": None, "count": None, "reason": "SYNC_SHOP_SCOPE_UNVERIFIED"}
    shop_id = str(shop_id)
    # Top-level/result scopes also qualify empty/count markers. Never turn an
    # explicitly foreign or malformed empty result into a confirmed NO.
    if not all(_shop_scope_matches(scope, shop_id) for scope in (response, result)):
        return {"state": "UNKNOWN", "items": None, "count": None, "reason": "SYNC_SHOP_SCOPE_UNVERIFIED"}
    # Validate every candidate and its actual ancestors before deduplicating by
    # ID. Otherwise an inferred parent can hide an explicitly foreign child.
    seen_buyers = {}
    for node, parents in _walk_dicts_with_parents(response):
        item = normalize_sync_item(node, shop_id)
        if not item:
            continue
        scopes = parents + (node,)
        if isinstance(node.get("message"), dict):
            scopes += (node["message"],)
        if not all(_shop_scope_matches(scope, shop_id) for scope in scopes):
            return {"state": "UNKNOWN", "items": None, "count": None, "reason": "SYNC_SHOP_SCOPE_UNVERIFIED"}
        mid, buyer = item["message_id"], item["buyer_id"]
        if mid in seen_buyers and seen_buyers[mid] != buyer:
            return {"state": "UNKNOWN", "items": None, "count": None, "reason": "SYNC_MESSAGE_ID_CONFLICT"}
        seen_buyers[mid] = buyer
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node in _walk_dicts(response):
        item = normalize_sync_item(node, shop_id)
        if item and item["message_id"] not in seen:
            seen.add(item["message_id"])
            items.append(item)
    if items:
        return {"state": "YES", "items": items, "count": len(items), "reason": "SYNC_RESPONSE"}
    # A structurally successful response is NO only when an explicitly empty
    # list or a zero count is present. A non-empty list whose item schema is not
    # understood must stay UNKNOWN, otherwise a field-name change could hide
    # real unread messages.
    saw_marker, saw_empty, invalid, nonempty = False, False, False, False
    positive_counts = []
    for container in (response, result):
        for key in ("messages", "items", "list"):
            if key not in container:
                continue
            saw_marker = True
            value = container.get(key)
            if not isinstance(value, list):
                invalid = True
            elif value:
                nonempty = True
            else:
                saw_empty = True
        for key in ("count", "total"):
            if key not in container:
                continue
            saw_marker = True
            value = container.get(key)
            if isinstance(value, bool):
                invalid = True
                continue
            if isinstance(value, int):
                numeric = value
            elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
                try:
                    numeric = int(value.strip())
                except ValueError:
                    invalid = True
                    continue
            else:
                invalid = True
                continue
            if numeric < 0:
                invalid = True
            elif numeric == 0:
                saw_empty = True
            else:
                positive_counts.append(numeric)
    if invalid:
        return {"state": "UNKNOWN", "items": None, "count": None, "reason": "UNVERIFIED_SCHEMA"}
    if nonempty or positive_counts:
        count = positive_counts[0] if positive_counts and len(set(positive_counts)) == 1 else None
        return {"state": "UNKNOWN", "items": None, "count": count, "reason": "UNVERIFIED_ITEM_SCHEMA"}
    if saw_marker and saw_empty:
        return {"state": "NO", "items": [], "count": 0, "reason": "SYNC_EMPTY"}
    return {"state": "UNKNOWN", "items": None, "count": None, "reason": "UNVERIFIED_SCHEMA"}


class MessageSyncClient(BaseRequest):
    """只读调用器；不会自动启动、不发送消息、不修改订单。"""

    def __init__(self, shop_id: str = None, user_id: str = None, cookies=None, **kwargs):
        super().__init__(shop_id=shop_id, user_id=user_id, **kwargs)
        if cookies:
            self.update_cookies(cookies)

    def sync_message(self, last_msg_id: int | str = 0) -> dict[str, Any]:
        payload = {
            "data": {
                "cmd": "sync_message",
                "request_id": self.generate_request_id(),
                "last_msg_id": last_msg_id,
            },
            "client": "WEB",
        }
        headers = {
            "accept": "application/json, text/plain, */*",
            "origin": "https://mms.pinduoduo.com",
            "referer": "https://mms.pinduoduo.com/chat-merchant/index.html",
        }
        anti_content = self.cookies.get("anti_content") or self.cookies.get("anti-content")
        if anti_content:
            headers["anti-content"] = str(anti_content)
        response = self.post(SYNC_MESSAGE_URL, json_data=payload, headers=headers, timeout=12)
        return parse_sync_response(response, str(self.shop_id or ""))
