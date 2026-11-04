"""Bounded, offline Titan decoding. Does not connect, persist or send."""
import json
import zlib

MAX_BYTES = 2 * 1024 * 1024


def _contains_replacement(value):
    """Detect Unicode replacement characters introduced by a lossy decode.

    A replacement character is not a customer-visible character from Titan;
    it means the original bytes were already damaged. Such content must not
    be handed to the reply model as if it were reliable text.
    """
    if isinstance(value, str):
        return "\ufffd" in value
    if isinstance(value, dict):
        return any(_contains_replacement(key) or _contains_replacement(item)
                   for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_replacement(item) for item in value)
    return False


def _extract_json_object(decoded: bytes):
    """Extract the first valid JSON object before a binary protocol trailer.

    Titan's gzip payload can contain a protobuf envelope before the JSON and
    binary trailer bytes after it.  Decoding the whole payload as UTF-8 is
    unsafe because the trailer is not text.  Search candidate closing braces,
    decode only each JSON-sized slice strictly, and let ``raw_decode`` verify
    the object boundary.
    """
    start = decoded.find(b'{')
    if start < 0:
        return None
    end = len(decoded)
    while True:
        end = decoded.rfind(b'}', start, end)
        if end < start:
            return None
        try:
            text = decoded[start:end + 1].decode('utf-8')
            value, _ = json.JSONDecoder().raw_decode(text)
            if isinstance(value, dict):
                return value
        except (UnicodeError, ValueError, RecursionError):
            pass
        end -= 1


def decode_titan_frame(frame):
    if isinstance(frame, str):
        if len(frame) > MAX_BYTES:
            return None
        try:
            value = json.loads(frame)
            return value if isinstance(value, dict) else None
        except (ValueError, RecursionError):
            return None
    if not isinstance(frame, (bytes, bytearray, memoryview)) or len(frame) > MAX_BYTES:
        return None
    raw = bytes(frame)
    offset = -1
    for _ in range(32):
        offset = raw.find(b'\x1f\x8b\x08', offset + 1)
        if offset < 0:
            break
        try:
            inflater = zlib.decompressobj(31)
            decoded = inflater.decompress(raw[offset:], MAX_BYTES + 1)
            if not inflater.eof or len(decoded) > MAX_BYTES:
                continue
            value = _extract_json_object(decoded)
            if value is not None:
                return value
        except zlib.error:
            continue
    return None


def normalize_push(payload, shop_id, user_id):
    """Validate a push and return compatible legacy message envelopes."""
    accepted, rejected = [], []
    # A failed/degraded decoder must never turn an arbitrary value into an
    # exception in the WebSocket consumer.  The caller normally passes ``{}``
    # for an undecodable frame, but keeping this boundary defensive also
    # protects offline callers and future MessageSource implementations.
    if not isinstance(payload, dict):
        return accepted, ['INVALID_PAYLOAD']
    if payload.get('push_type') != 2:
        return accepted, ['UNKNOWN_PUSH_TYPE']
    if str(payload.get('target_id', '')) != str(user_id):
        return accepted, ['TARGET_MISMATCH']
    push = payload.get('push_data')
    items = push.get('data') if isinstance(push, dict) else None
    if not isinstance(items, list):
        return accepted, ['INVALID_BATCH']
    for item in items:
        msg = item.get('message') if isinstance(item, dict) else None
        sender = msg.get('from') if isinstance(msg, dict) else None
        recipient = msg.get('to') if isinstance(msg, dict) else None
        if not isinstance(msg, dict) or not isinstance(sender, dict) or not isinstance(recipient, dict):
            rejected.append('INVALID_MESSAGE'); continue
        if sender.get('role') != 'user':
            rejected.append('NON_BUYER'); continue
        if recipient.get('role') != 'mall_cs' or str(recipient.get('uid')) != str(shop_id):
            rejected.append('SHOP_MISMATCH'); continue
        if not sender.get('uid') or not msg.get('msg_id'):
            rejected.append('MISSING_ID'); continue
        if _contains_replacement(msg):
            rejected.append('UNSUPPORTED_CONTENT'); continue
        is_text = msg.get('type') == 0 and msg.get('sub_type') not in (0, 1) and isinstance(msg.get('content'), str) and bool(msg['content'].strip())
        is_goods = False
        if msg.get('type') in (41, 64) or (msg.get('type') == 0 and msg.get('sub_type') == 0):
            from Channel.pinduoduo.pdd_message import MessageTypeHandler
            envelope = {'response': 'push', 'message': msg}
            if not MessageTypeHandler.is_system_action_card(envelope):
                fields = MessageTypeHandler._extract_goods_fields(envelope)
                is_goods = bool(fields.get('goods_id'))
        if not is_text and not is_goods:
            rejected.append('UNSUPPORTED_CONTENT'); continue
        normalized = dict(msg)
        # Some Titan payloads include ``time`` as an explicit null while the
        # reliable event timestamp is carried in ``ts``.  Preserve the latter
        # instead of handing a blank timestamp to Inbox/metrics.
        normalized['time'] = msg.get('time') or msg.get('ts')
        # Preserve the platform conversation context for the downstream Inbox
        # event instead of falling back to the less precise ``shop:buyer`` key.
        normalized['conversation_id'] = str(payload.get('target_id') or '')
        accepted.append({'response': 'push', 'message': normalized})
    return accepted, rejected


def extract_message_metadata(payload, shop_id, user_id):
    """Extract safe metadata for every message type without enabling replies.

    Unsupported content is represented explicitly so UI/audit layers can show
    that a message existed while the AI path continues to ignore it.
    """
    events = []
    if not isinstance(payload, dict) or payload.get('push_type') != 2:
        return events
    if str(payload.get('target_id', '')) != str(user_id):
        return events
    push = payload.get('push_data')
    items = push.get('data') if isinstance(push, dict) else []
    for item in items if isinstance(items, list) else []:
        msg = item.get('message') if isinstance(item, dict) else None
        if not isinstance(msg, dict):
            continue
        sender, recipient = msg.get('from'), msg.get('to')
        if not isinstance(sender, dict) or not isinstance(recipient, dict):
            continue
        if sender.get('role') != 'user' or str(recipient.get('uid')) != str(shop_id):
            continue
        msg_type = msg.get('type')
        # Keep this predicate in lockstep with normalize_push().  Titan uses
        # type=0 for several structured sub-types (for example emoji/card
        # payloads); treating every string content as plain text would make
        # those messages skip the UNSUPPORTED_CONTENT Inbox audit path.
        supported = (
            msg_type == 0
            and msg.get('sub_type') not in (0, 1)
            and isinstance(msg.get('content'), str)
            and bool(msg.get('content', '').strip())
        )
        if msg_type in (41, 64) or (msg_type == 0 and msg.get('sub_type') == 0):
            from Channel.pinduoduo.pdd_message import MessageTypeHandler
            envelope = {'response': 'push', 'message': msg}
            if not MessageTypeHandler.is_system_action_card(envelope):
                fields = MessageTypeHandler._extract_goods_fields(envelope)
                supported = bool(fields.get('goods_id'))
        damaged = _contains_replacement(msg)
        # Keep a bounded, display-only copy for Inbox/UI when the message is
        # not safe to send to the AI path (image, emoji, card, or a new
        # platform type).  The normalised ``content`` remains the explicit
        # UNSUPPORTED_CONTENT marker so downstream code cannot accidentally
        # treat this payload as plain text.
        display_payload = None if damaged else msg.get('content')
        if not damaged and (
            display_payload is None
            or (isinstance(display_payload, str) and not display_payload.strip())
            or display_payload in ({}, [])
        ):
            # Structured Titan cards frequently leave ``content`` empty and
            # carry the useful product/image object in ``info``/``data``.
            # Preserve that display-only payload for the workspace instead of
            # dropping the message from the conversation entirely.
            for fallback in (msg.get('info'), msg.get('data')):
                if fallback is None:
                    continue
                if isinstance(fallback, str) and not fallback.strip():
                    continue
                if fallback in ({}, []):
                    continue
                display_payload = fallback
                break
        try:
            encoded_display = json.dumps(display_payload, ensure_ascii=False, separators=(',', ':'))
            if len(encoded_display) > 50000:
                display_payload = None
        except (TypeError, ValueError, RecursionError):
            display_payload = None
        events.append({
            'shop_id': str(shop_id),
            'buyer_id': str(sender.get('uid') or ''),
            'conversation_id': str(payload.get('target_id') or ''),
            'message_id': str(msg.get('msg_id') or ''),
            'timestamp': msg.get('time') or msg.get('ts'),
            'type': msg_type,
            'content': msg.get('content') if supported and not damaged else 'UNSUPPORTED_CONTENT',
            'supported': supported and not damaged,
            'degraded_reason': 'INVALID_UTF8_REPLACEMENT' if damaged else None,
            'raw_type': msg_type,
            'display_payload': display_payload,
        })
    return events
