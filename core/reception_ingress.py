"""Pure, read-only Pigeon observation; no queue, persistence or business calls.

Paths come from saved OneDesk CIL, not a verified current Douyin wire schema.
The caller supplies owned-page proof separately from the untrusted payload.
Neither a first-seen ID nor receipt time establishes a new inbound message.
Every JSON string layer has a strict UTF-8 byte limit before decoding; the
decoded structure also has aggregate byte, node and depth budgets.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from urllib.parse import urlsplit
from uuid import UUID


# Each encoded JSON layer is bounded before parsing, as is the total decoded
# structure. JSON padding/escapes must not bypass the raw UTF-8 byte budget.
MAX_PAYLOAD_BYTES = 262144
MAX_CONTENT_CHARS = 16000
MAX_NODES = 4096
MAX_DEPTH = 12
STATUSES = frozenset({"DIAGNOSTIC", "SUPPRESSED", "OBSERVATION_ONLY"})
REASONS = frozenset({
    "SCOPE_UNAVAILABLE", "SCOPE_PLATFORM_UNVERIFIED", "SCOPE_SESSION_UNVERIFIED",
    "SCOPE_ACCOUNT_UNVERIFIED", "SCOPE_PAGE_UNVERIFIED", "SCOPE_ROUTE_UNVERIFIED", "SCOPE_EPOCH_UNVERIFIED",
    "PAYLOAD_OVERSIZE", "PAYLOAD_INVALID", "PAYLOAD_NOT_OBJECT", "ENVELOPE_UNVERIFIED",
    "BINARY_UNVERIFIED", "METHOD_UNVERIFIED", "EXTENSION_UNVERIFIED", "MESSAGE_ID_UNVERIFIED",
    "CONVERSATION_ID_UNVERIFIED", "CONVERSATION_ID_CONFLICT", "CUSTOMER_ID_UNVERIFIED",
    "CUSTOMER_ID_CONFLICT", "SHOP_ID_CONFLICT", "IDENTIFIER_UNVERIFIED", "ROLE_CONFLICT",
    "ROLE_UNVERIFIED", "DIRECTION_FLAG_UNVERIFIED", "CONTENT_UNVERIFIED", "SOURCE_UNVERIFIED",
    "OBSERVATION_ONLY", "MESSAGE_RECALLED", "MESSAGE_NOT_VISIBLE", "SYSTEM_MESSAGE",
    "unverified_automation_hint", "unverified_history_hint", "unverified_suppression_hint",
})
_SOURCES = frozenset({"unknown", "pigeon_payload", "pigeon_msg", "websocket_text", "ws_pigeon_msg"})


@dataclass(frozen=True, repr=False)
class OwnedIngressScope:
    """Caller assertions, not authentication performed by this pure module.

    session_exists must come from the existing registry, identity_verified from
    its current official binding, and owned_page from the held-page lifecycle.
    document/connection epochs must change on reload/reconnect. Payload fields
    cannot fill in or replace any of these values.
    """
    platform: str = "douyin"
    session_id: str = ""
    shop_id: str = ""
    operator_id: str = ""
    document_epoch: str = ""
    connection_epoch: str = ""
    page_url: str = ""
    session_exists: bool = False
    identity_verified: bool = False
    owned_page: bool = False

    def __repr__(self):
        return ("OwnedIngressScope(platform=" + ("douyin" if type(self.platform) is str and self.platform == "douyin" else "unsupported")
                + ", session_exists=" + str(self.session_exists is True)
                + ", identity_verified=" + str(self.identity_verified is True)
                + ", owned_page=" + str(self.owned_page is True) + ")")


@dataclass(frozen=True, repr=False)
class ReadonlyIngressObservation:
    status: str
    reason: str
    platform: str = "douyin"
    source: str = "unknown"
    direction: str = "unknown"
    session_id: str = ""
    shop_id: str = ""
    operator_id: str = ""
    document_epoch: str = ""
    connection_epoch: str = ""
    platform_message_id: str = ""
    conversation_id: str = ""
    customer_id: str = ""
    source_text: str = ""
    visible: bool | None = None
    recalled: bool | None = None
    field_sources: tuple[tuple[str, str], ...] = ()
    # No current wire field has been proved to establish these facts. Even a
    # false unverified hint must never become a known non-bot/realtime value.
    automation: bool | None = field(default=None, init=False)
    history: bool | None = field(default=None, init=False)
    association_verified: bool = field(default=False, init=False)
    can_schedule: bool = field(default=False, init=False)

    def __repr__(self):
        status = self.status if self.status in STATUSES else "DIAGNOSTIC"
        reason = self.reason if self.reason in REASONS else "PAYLOAD_INVALID"
        source = self.source if self.source in _SOURCES else "unknown"
        return f"ReadonlyIngressObservation(status={status!r}, reason={reason!r}, source={source!r}, can_schedule=False)"


class _Reject(ValueError):
    pass


def _identifier(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and value.lower() not in {"0", "-1", "none", "null", "undefined", "unknown"}
            and not any(ord(char) < 32 or ord(char) == 127 for char in value))


# The scope's platform selects the exact owned chat route that a live page
# must match. Douyin keeps its historical route; pinduoduo rides the embedded
# merchant chat page. Unknown platforms never pass.
# 2026-11-18 快语/微信小店接入：scope 路由白名单扩展（此前仅 douyin/
# pinduoduo，导致 OwnedNativeStoreSource._owned 的 _scope_reason 对新平台
# 返回 SCOPE_PLATFORM_UNVERIFIED，preflight 永不执行、_capable 恒 False、
# 预检 ready=False 永卡 LOGIN_AND_SOURCE_CHECK）。
_SCOPE_ROUTES = {
    "douyin": ("im.jinritemai.com", "/pc_seller_v2/main/workspace"),
    "pinduoduo": ("mms.pinduoduo.com", "/chat-merchant/index.html"),
    "kuaishou": ("im.kwaixiaodian.com", "/pc"),
    "weixin_store": ("store.weixin.qq.com", "/shop/kf"),
    # 2026-11-20 小红书接入（已真机验证）：真实客服工作台在**千帆客服工作台
    # 桌面客户端**内，页面地址为 walle.xiaohongshu.com/cstools/seller/...；
    # 该页依赖 Electron preload，QtWebEngine 内嵌渲染为空白，故会话页面由
    # OwnedNativeStoreSource._owned_xhs() 以「CDP 端点」形式提供，不经过
    # QtWebEngine scope 路由校验（此条仅保留平台可识别性）。
    "xiaohongshu": ("walle.xiaohongshu.com", "/cstools"),
}


def _scope_reason(scope):
    if type(scope) is not OwnedIngressScope:
        return "SCOPE_UNAVAILABLE"
    route = _SCOPE_ROUTES.get(scope.platform) if type(scope.platform) is str else None
    if route is None:
        return "SCOPE_PLATFORM_UNVERIFIED"
    try:
        valid_session = _identifier(scope.session_id) and UUID(scope.session_id).hex
    except (ValueError, AttributeError, TypeError):
        valid_session = False
    if scope.session_exists is not True or not valid_session:
        return "SCOPE_SESSION_UNVERIFIED"
    if scope.identity_verified is not True or not all(_identifier(value) for value in (scope.shop_id, scope.operator_id)):
        return "SCOPE_ACCOUNT_UNVERIFIED"
    if scope.owned_page is not True:
        return "SCOPE_PAGE_UNVERIFIED"
    if not all(_identifier(value) for value in (scope.document_epoch, scope.connection_epoch)):
        return "SCOPE_EPOCH_UNVERIFIED"
    expected_host, expected_path = route
    try:
        url = scope.page_url
        parsed = urlsplit(url) if type(url) is str and 0 < len(url) <= 2048 and url == url.strip() else None
        path = parsed.path.rstrip("/") if parsed is not None else ""
        route_ok = path == expected_path
        if not route_ok and scope.platform == "xiaohongshu":
            # 2026-11-21 小红书（CDP 托管千帆客服工作台）：该工作台是 SPA，
            # 登录后页面落在 /cstools/seller/<shop>/dashboard 这类子路径下
            # （<shop> 段随店铺变化），不能用单一固定路径精确匹配。只接受
            # /cstools 前缀内的子路径，且 /cstools/login 仍是未登录页必须拒绝。
            route_ok = path.startswith(expected_path + "/") and path != expected_path + "/login"
        if (parsed is None or any(ord(char) < 32 for char in url) or parsed.scheme != "https"
                or parsed.username or parsed.password or parsed.port not in (None, 443)
                or parsed.hostname != expected_host
                or not route_ok):
            return "SCOPE_ROUTE_UNVERIFIED"
    except (ValueError, TypeError):
        return "SCOPE_ROUTE_UNVERIFIED"
    return None


def _bounded(value):
    stack, nodes, size = [(value, 0)], 0, 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if nodes > MAX_NODES or depth > MAX_DEPTH:
            raise _Reject("PAYLOAD_OVERSIZE")
        if type(item) is dict:
            if len(item) > MAX_NODES:
                raise _Reject("PAYLOAD_OVERSIZE")
            for key, child in item.items():
                if type(key) is not str:
                    raise _Reject("PAYLOAD_INVALID")
                stack.extend(((key, depth + 1), (child, depth + 1)))
        elif type(item) is list:
            if len(item) > MAX_NODES:
                raise _Reject("PAYLOAD_OVERSIZE")
            stack.extend((child, depth + 1) for child in item)
        elif type(item) is str:
            if len(item) > MAX_PAYLOAD_BYTES:
                raise _Reject("PAYLOAD_OVERSIZE")
            try:
                size += len(item.encode("utf-8"))
            except UnicodeError:
                raise _Reject("PAYLOAD_INVALID") from None
        elif item is None or type(item) in (bool, int):
            size += 8
        elif type(item) is float and math.isfinite(item):
            size += 8
        else:
            raise _Reject("PAYLOAD_INVALID")
        if size > MAX_PAYLOAD_BYTES:
            raise _Reject("PAYLOAD_OVERSIZE")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _Reject("PAYLOAD_INVALID")
        result[key] = value
    return result


def _object(value):
    if type(value) is str:
        if len(value) > MAX_PAYLOAD_BYTES:
            raise _Reject("PAYLOAD_OVERSIZE")
        try:
            encoded_size = len(value.encode("utf-8"))
        except UnicodeError:
            raise _Reject("PAYLOAD_INVALID") from None
        if encoded_size > MAX_PAYLOAD_BYTES:
            raise _Reject("PAYLOAD_OVERSIZE")
        try:
            value = json.loads(value, object_pairs_hook=_pairs)
        except _Reject:
            raise
        except (ValueError, TypeError, RecursionError):
            raise _Reject("PAYLOAD_INVALID") from None
    elif type(value) in (bytes, bytearray, memoryview):
        raise _Reject("BINARY_UNVERIFIED")
    if type(value) is not dict:
        raise _Reject("PAYLOAD_NOT_OBJECT")
    _bounded(value)
    return value


def _unwrap(raw):
    root, source = _object(raw), "pigeon_payload"
    if "dataType" in root or root.get("source") == "ws_intercept":
        if root.get("source") != "ws_intercept":
            raise _Reject("ENVELOPE_UNVERIFIED")
        data_type = root.get("dataType")
        if data_type in ("binary", "blob"):
            raise _Reject("BINARY_UNVERIFIED")
        if data_type not in ("text", "pigeon_msg"):
            raise _Reject("ENVELOPE_UNVERIFIED")
        source = "ws_pigeon_msg" if data_type == "pigeon_msg" else "websocket_text"
        root = _object(root.get("data"))
    if root.get("type") == "Pigeon.Msg":
        source = "ws_pigeon_msg" if source in ("websocket_text", "ws_pigeon_msg") else "pigeon_msg"
        root = _object(root.get("payload"))
    if "dataType" in root or root.get("source") == "ws_intercept" or root.get("type") == "Pigeon.Msg":
        raise _Reject("ENVELOPE_UNVERIFIED")
    if "method" in root:
        raise _Reject("METHOD_UNVERIFIED")
    return root, source


def _candidate(value, path, target, values, sources):
    if value is None or value == "":
        return
    if not _identifier(value):
        raise _Reject("IDENTIFIER_UNVERIFIED")
    values.append(value)
    sources.append((target, path))


def _unanimous(values, reason):
    if len(set(values)) > 1:
        raise _Reject(reason)
    return values[0] if values else ""


def _role(value):
    if type(value) is int and value in (1, 2):
        value = str(value)
    if type(value) is not str or not value.strip():
        return "unknown"
    return {"1": "inbound", "buyer": "inbound", "2": "outbound", "agent": "outbound",
            "seller": "outbound", "system": "system"}.get(value.strip().lower(), "unknown")


def normalize_douyin_ingress(raw, scope):
    """Inspect a bounded known format; never claim live provenance or schedule.

    Direct payloads and websocket text without a Pigeon.Msg marker remain
    SOURCE_UNVERIFIED. Recognized wrappers describe a static format only.
    Customer/conversation candidates remain unverified associations. The three
    unverified wire hints below can only suppress; they never prove bot=False
    or a realtime/history classification. No raw exceptions escape the parser.
    """
    reason = _scope_reason(scope)
    if reason:
        return ReadonlyIngressObservation("DIAGNOSTIC", reason)
    fields = {key: getattr(scope, key) for key in
              ("platform", "session_id", "shop_id", "operator_id", "document_epoch", "connection_epoch")}
    try:
        root, source = _unwrap(raw)
        fields["source"] = source
        ext = root.get("ext")
        if ext is None:
            ext = {}
        if type(ext) is not dict:
            raise _Reject("EXTENSION_UNVERIFIED")
        sources = []
        message_id = root.get("serverId")
        if not _identifier(message_id):
            raise _Reject("MESSAGE_ID_UNVERIFIED")
        fields["platform_message_id"] = message_id
        sources.append(("platform_message_id", "root.serverId"))
        shop_candidates = [scope.shop_id]
        _candidate(ext.get("shop_id"), "ext.shop_id", "shop_id", shop_candidates, sources)
        _unanimous(shop_candidates, "SHOP_ID_CONFLICT")
        conversations = []
        for path, value in (("ext.security_conversation_id", ext.get("security_conversation_id")),
                            ("ext.security_biz_conversation_id", ext.get("security_biz_conversation_id")),
                            ("root.bizConversationId", root.get("bizConversationId")),
                            ("root.conversationId", root.get("conversationId"))):
            _candidate(value, path, "conversation_id", conversations, sources)
        fields["conversation_id"] = _unanimous(conversations, "CONVERSATION_ID_CONFLICT")
        roles = []
        for path, value in (("root.senderRole", root.get("senderRole")), ("ext.sender_role", ext.get("sender_role"))):
            if value not in (None, ""):
                sources.append(("direction", path))
                roles.append(_role(value))
        known_roles = {role for role in roles if role != "unknown"}
        if len(known_roles) > 1 or (known_roles and "unknown" in roles):
            raise _Reject("ROLE_CONFLICT")
        direction = next(iter(known_roles), "unknown")
        from_me = root.get("isFromMe")
        if from_me is not None and type(from_me) is not bool:
            raise _Reject("DIRECTION_FLAG_UNVERIFIED")
        if from_me is True:
            sources.append(("direction", "root.isFromMe"))
            if direction in ("inbound", "system"):
                raise _Reject("ROLE_CONFLICT")
            direction = "outbound"
        fields["direction"] = direction
        customers = []
        if direction == "inbound":
            _candidate(root.get("sender"), "root.sender", "customer_id", customers, sources)
        biz_ext = ext.get("biz_ext")
        if biz_ext not in (None, ""):
            try:
                biz_ext = _object(biz_ext)
            except _Reject:
                raise _Reject("EXTENSION_UNVERIFIED") from None
            _candidate(biz_ext.get("receiver_id"), "ext.biz_ext.receiver_id", "customer_id", customers, sources)
        _candidate(ext.get("receiver_id"), "ext.receiver_id", "customer_id", customers, sources)
        fields["customer_id"] = _unanimous(customers, "CUSTOMER_ID_CONFLICT")
        content = root.get("content")
        if type(content) is str and len(content) > MAX_CONTENT_CHARS:
            raise _Reject("PAYLOAD_OVERSIZE")
        fields["source_text"] = content if type(content) is str else ""
        fields["visible"] = root.get("visible") if type(root.get("visible")) is bool else None
        fields["recalled"] = root.get("isRecalled") if type(root.get("isRecalled")) is bool else None
        if "visible" in root:
            sources.append(("visible", "root.visible"))
        if "isRecalled" in root:
            sources.append(("recalled", "root.isRecalled"))
        fields["field_sources"] = tuple(sources)
        suppressed = ("MESSAGE_RECALLED" if fields["recalled"] is True else
                      "MESSAGE_NOT_VISIBLE" if fields["visible"] is False else
                      "SYSTEM_MESSAGE" if direction == "system" else None)
        for key, hint_reason in (("isAutomatedSenderMessage", "unverified_automation_hint"),
                                 ("isHistorySnapshot", "unverified_history_hint"),
                                 ("suppressAutoReply", "unverified_suppression_hint")):
            if root.get(key) is True:
                fields["field_sources"] += (("unverified_hint", "unverified_wire_hint:root." + key),)
                suppressed = suppressed or hint_reason
        if suppressed:
            return ReadonlyIngressObservation("SUPPRESSED", suppressed, **fields)
        if not fields["conversation_id"]:
            raise _Reject("CONVERSATION_ID_UNVERIFIED")
        if direction == "unknown":
            raise _Reject("ROLE_UNVERIFIED")
        if not fields["customer_id"]:
            raise _Reject("CUSTOMER_ID_UNVERIFIED")
        if not fields["source_text"].strip():
            raise _Reject("CONTENT_UNVERIFIED")
        if source in ("pigeon_payload", "websocket_text"):
            return ReadonlyIngressObservation("DIAGNOSTIC", "SOURCE_UNVERIFIED", **fields)
        return ReadonlyIngressObservation("OBSERVATION_ONLY", "OBSERVATION_ONLY", **fields)
    except _Reject as rejected:
        return ReadonlyIngressObservation("DIAGNOSTIC", str(rejected), **fields)
