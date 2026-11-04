"""Titan 业务推送二进制协议 —— 由真实抓包解码得出，非猜测。

帧信封（16B，全部大端）::

    00 0a | 00 66 | seq(4B) | flag(4B) | body_len(4B) ‖ protobuf 体

- flag=1 请求/应答；flag=0 服务端主动推送（notifyDataLite）。
- 应答帧回显请求 seq；客户端每发一个请求 seq +1（浏览器从 101 起）。

业务体 protobuf（top-level）::

    field1  = cmd（请求=2）
    field2  = topic 字符串（titan.session / titan.sync / titan.notifyDataLite / …）
    field3  = 1
    field4  = 0
    field6  = origin（mms.pinduoduo.com）
    field8/9/10 = 嵌套载荷（可能含 gzip 压缩的 protobuf/JSON）
    field11 = seq（回显）

本模块只做离线编解码与识别，不连接、不持久化。
"""
from __future__ import annotations

import gzip
import struct
from typing import Any

# --- 信封常量 --------------------------------------------------------------
ENVELOPE_SIZE = 16
MAGIC1 = b"\x00\x0a"
MAGIC2 = b"\x00\x66"
FLAG_REQUEST = 1
FLAG_PUSH = 0

# --- 业务常量 --------------------------------------------------------------
ORIGIN_MMS = "mms.pinduoduo.com"
TOPIC_SESSION = "titan.session"
TOPIC_SYNC = "titan.sync"
TOPIC_NOTIFY = "titan.notifyDataLite"
TOPIC_NOTIFY_ACK = "titan.notifyDataLite.ack"
# These topics are transport/control traffic.  They must never enter the
# generic customer-message handler, which only understands business pushes.
_CONTROL_TOPICS = frozenset({TOPIC_SESSION, TOPIC_SYNC, TOPIC_NOTIFY_ACK})
# 与浏览器捕获帧一致的 UA 与嵌套固定字段
UA_WEB = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
          "AppleWebKit/537.36 (KHTML, like Gecko) "
          "HeadlessChrome/136.0.0.0 Safari/537.36")
CLIENT_SEQ_START = 101

_MAX_FRAME_BYTES = 4 * 1024 * 1024
_MAX_DEPTH = 8


# --- protobuf 编码 ---------------------------------------------------------
def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _tag(field: int, wire: int) -> bytes:
    return _varint((field << 3) | wire)


def _v(field: int, value: int) -> bytes:
    """varint 字段。"""
    return _tag(field, 0) + _varint(value)


def _b(field: int, data: bytes) -> bytes:
    """length-delimited 字段。"""
    return _tag(field, 2) + _varint(len(data)) + data


def _s(field: int, text: str) -> bytes:
    return _b(field, text.encode("utf-8"))


# --- protobuf 解码 ---------------------------------------------------------
def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    shift = 0
    result = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")
    raise ValueError("truncated varint")


def decode_fields(buf: bytes, depth: int = 0) -> list[tuple[int, int, Any]]:
    """Best-effort protobuf 解码：返回 [(field, wire, value)]。

    wire0 -> int；wire2 -> bytes；wire1/5 -> bytes（原始切片）。解析失败时
    返回已解出的部分并在末尾附 ("ERR", ...)。
    """
    out: list[tuple[int, int, Any]] = []
    pos = 0
    try:
        while pos < len(buf):
            tag, pos = _read_varint(buf, pos)
            field = tag >> 3
            wire = tag & 0x7
            if field == 0:
                break
            if wire == 0:
                val, pos = _read_varint(buf, pos)
                out.append((field, wire, val))
            elif wire == 1:
                out.append((field, wire, buf[pos:pos + 8]))
                pos += 8
            elif wire == 2:
                ln, pos = _read_varint(buf, pos)
                out.append((field, wire, buf[pos:pos + ln]))
                pos += ln
            elif wire == 5:
                out.append((field, wire, buf[pos:pos + 4]))
                pos += 4
            else:
                out.append((field, wire, b""))
                break
            if depth >= _MAX_DEPTH and pos < len(buf):
                break
    except (ValueError, IndexError) as exc:
        out.append(("ERR", "", str(exc)))
    return out


def _first_str(fields: list[tuple[int, int, Any]], field: int) -> str | None:
    for f, w, val in fields:
        if f == field and w == 2 and isinstance(val, bytes):
            try:
                return val.decode("utf-8")
            except UnicodeDecodeError:
                return None
    return None


def _first_varint(fields: list[tuple[int, int, Any]], field: int) -> int | None:
    for f, w, val in fields:
        if f == field and w == 0 and isinstance(val, int):
            return val
    return None


def _gzip_decompress_from_marker(raw: bytes) -> bytes | None:
    idx = raw.find(b"\x1f\x8b\x08")
    if idx < 0:
        return None
    try:
        return gzip.decompress(raw[idx:])
    except Exception:
        return None


# --- 帧构造 ----------------------------------------------------------------
def build_titan_envelope(seq: int, body: bytes, flag: int = FLAG_REQUEST) -> bytes:
    if not isinstance(body, (bytes, bytearray)) or len(body) > 0xFFFFFFFF:
        raise ValueError("body 必须是 bytes 且不超过 4GB")
    return MAGIC1 + MAGIC2 + struct.pack(">III", seq, flag, len(body)) + bytes(body)


def build_titan_session_frame(access_token: str, user_id: str, seq: int,
                              origin: str = ORIGIN_MMS, ua: str = UA_WEB) -> bytes:
    """第 1 帧：titan.session 注册（字段布局与浏览器捕获帧一致）。"""
    inner7 = (
        _s(1, user_id)
        + _s(3, ua)
        + _v(4, 5)
        + _s(5, user_id)
        + _v(11, 0)
        + _s(12, access_token)
        + _v(17, 4)
        + _v(19, 1001)
    )
    field8 = _b(7, inner7) + _v(10, 4) + _v(11, 1) + _v(12, 1)
    body = (
        _v(1, 2)
        + _s(2, TOPIC_SESSION)
        + _v(3, 1)
        + _v(4, 0)
        + _s(6, origin)
        + _b(8, field8)
        + _v(11, seq)
    )
    return build_titan_envelope(seq, body)


def build_titan_sync_frame(seq: int, origin: str = ORIGIN_MMS) -> bytes:
    """第 3 帧：titan.sync 拉取增量。"""
    field9 = _v(3, 1)
    body = (
        _v(1, 2)
        + _s(2, TOPIC_SYNC)
        + _v(3, 1)
        + _v(4, 0)
        + _s(6, origin)
        + _b(9, field9)
        + _v(11, seq)
    )
    return build_titan_envelope(seq, body)


def build_titan_ack_frame(msg_id: str, msg_type: int,
                          extensions: list[tuple[str, str]], seq: int,
                          origin: str = ORIGIN_MMS) -> bytes:
    """第 6 帧：titan.notifyDataLite.ack（回显 msg_id / msg_type / 扩展）。"""
    field9 = (
        _s(1, msg_id)
        + _v(2, msg_type)
        + b"".join(_b(3, _s(1, key) + _s(2, value)) for key, value in extensions)
    )
    body = (
        _v(1, 2)
        + _s(2, TOPIC_NOTIFY_ACK)
        + _v(3, 1)
        + _v(4, 0)
        + _s(6, origin)
        + _b(9, field9)
        + _v(11, seq)
    )
    return build_titan_envelope(seq, body)


# 保活帧：真实抓包确认浏览器每 ~45s 发送一次（无响应、仅维持连接）。
# 16B = 全零魔数(4B) | seq(4B) | flag=1(4B) | body_len=0(4B)，seq 延续
# 会话计数器（session=101 → sync=102 → ack=103 → 保活 104/105/…）。
# 服务器对闲置连接约 55s 回收；保活帧让单连接持续存活。
KEEPALIVE_INTERVAL_SECONDS = 40.0


def build_titan_keepalive_frame(seq: int) -> bytes:
    """构造 16B 保活帧（与浏览器捕获帧逐字节一致）。"""
    return struct.pack(">4I", 0x00000000, seq, 0x00000001, 0x00000000)


# --- 帧识别 ----------------------------------------------------------------
def _envelope_ok(raw: bytes) -> bool:
    return (len(raw) >= ENVELOPE_SIZE
            and raw[:2] == MAGIC1
            and raw[2:4] == MAGIC2)


def describe_titan_frame(frame: Any) -> dict[str, Any]:
    """脱敏描述一帧（信封字段 + 顶层 topic/field2），用于诊断日志。

    不返回任何正文、token 或嵌套载荷内容。
    """
    if not isinstance(frame, (bytes, bytearray, memoryview)):
        return {"kind": type(frame).__name__}
    raw = bytes(frame)
    if not _envelope_ok(raw):
        return {"kind": "unknown", "size": len(raw)}
    head = {
        "seq": int.from_bytes(raw[4:8], "big"),
        "flag": int.from_bytes(raw[8:12], "big"),
        "declared_len": int.from_bytes(raw[12:16], "big"),
        "size": len(raw),
    }
    try:
        fields = decode_fields(raw[ENVELOPE_SIZE:])
    except Exception:
        fields = []
    topic = _first_str(fields, 1)
    field2 = _first_varint(fields, 2)
    if topic:
        head["topic"] = topic
    if field2 is not None:
        head["field2"] = field2
    layout = []
    for f, w, val in fields[:16]:
        if f == "ERR":
            layout.append(["ERR"])
            continue
        if isinstance(val, bytes):
            layout.append([f, w, "bytes", len(val)])
        else:
            layout.append([f, w, "int", val])
    head["fields"] = layout
    return head


def is_titan_control_frame(frame: Any) -> bool:
    """Return whether *frame* is Titan transport/control traffic.

    Titan sockets carry a mixture of 16-byte keepalives, session/sync/ack
    protobuf envelopes, and business notification frames.  The lifecycle
    loop uses this predicate as a narrow pre-dispatch guard so control frames
    do not get reported as ``UNKNOWN_PUSH_TYPE`` customer messages.

    This intentionally recognizes only protocol facts that are already
    observable locally.  Legacy gzip frames and ``titan.notifyDataLite``
    envelopes are left untouched because they may contain business events.
    Unknown binary data is *not* classified as control here.
    """
    if not isinstance(frame, (bytes, bytearray, memoryview)):
        return False
    raw = bytes(frame)

    # Browser keepalive: zero magic/sequence prefix, flag=1, zero body.
    if (
        len(raw) == ENVELOPE_SIZE
        and raw[:4] == b"\x00" * 4
        and raw[8:12] == b"\x00\x00\x00\x01"
        and raw[12:16] == b"\x00" * 4
    ):
        return True

    if not _envelope_ok(raw):
        return False
    fields = decode_fields(raw[ENVELOPE_SIZE:])
    # Captured protocol revisions place topic in field 1 or field 2.  Accept
    # both layouts, but only for the explicit control-topic allow-list.
    topic = _first_str(fields, 1) or _first_str(fields, 2)
    return topic in _CONTROL_TOPICS


def is_titan_session_ok(frame: Any) -> bool:
    """服务端 titan.session 应答：topic 回显 + field2=1 视为业务认证成功。"""
    if not isinstance(frame, (bytes, bytearray, memoryview)):
        return False
    raw = bytes(frame)
    if not _envelope_ok(raw) or len(raw) < ENVELOPE_SIZE:
        return False
    try:
        fields = decode_fields(raw[ENVELOPE_SIZE:])
    except Exception:
        return False
    return (_first_str(fields, 1) == TOPIC_SESSION
            and _first_varint(fields, 2) == 1)


def parse_titan_push_meta(frame: Any) -> dict[str, Any] | None:
    """从 titan.notifyDataLite 推送帧提取 ack 所需元信息。

    返回 {msg_id, msg_type, extensions}；非推送帧或解析失败返回 None。
    """
    if not isinstance(frame, (bytes, bytearray, memoryview)):
        return None
    raw = bytes(frame)
    if not _envelope_ok(raw) or len(raw) < ENVELOPE_SIZE:
        return None
    fields = decode_fields(raw[ENVELOPE_SIZE:])
    if _first_str(fields, 1) != TOPIC_NOTIFY:
        return None
    chunk = None
    for f, w, val in fields:
        if f == 10 and w == 2 and isinstance(val, bytes):
            chunk = val
            break
    if not chunk or len(chunk) > _MAX_FRAME_BYTES:
        return None
    decoded = _gzip_decompress_from_marker(chunk)
    if decoded is None:
        return None
    inner = decode_fields(decoded)
    msg_id = _first_str(inner, 5)
    msg_type = _first_varint(inner, 4)
    if not msg_id or msg_type is None:
        return None
    extensions: list[tuple[str, str]] = []
    for f, w, val in inner:
        if f == 7 and w == 2 and isinstance(val, bytes):
            sub = decode_fields(val)
            key = _first_str(sub, 1)
            value = _first_str(sub, 2)
            if key is not None and value is not None:
                extensions.append((key, value))
    return {"msg_id": msg_id, "msg_type": msg_type, "extensions": extensions}
