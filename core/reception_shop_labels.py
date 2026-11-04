"""Choose an official shop label without changing identity or user remarks.

Callers must first check their live page/profile/request ownership. This pure
function only checks a detached, already-verified identity result against the
current saved binding; it cannot authenticate a page or make a result fresh.
"""
from __future__ import annotations

import re
import unicodedata


_PLATFORMS = {
    "douyin": ("抖音", "douyin_currentuser_v1"),
    "pinduoduo": ("拼多多", "pdd_official_dual_api_v1"),
}
_EMPTY_IDS = frozenset(("0", "-1", "none", "null", "undefined", "unknown"))


def _unsafe_characters(value):
    return any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
               for char in value)


def _identifier(value):
    return (type(value) is str and 0 < len(value) <= 256
            and value == value.strip() and value.lower() not in _EMPTY_IDS
            and not any(char.isspace() for char in value)
            and not _unsafe_characters(value))


def official_shop_label(session, verified_identity, *, expected_shop_id, expected_user_id):
    """Return a replacement only for this session's exact generated label.

    ``verified_identity`` is the existing PDD completion result or a controlled
    Douyin result whose ``shop_name`` came from the same official currentuser
    response as its shop/operator IDs. Both use ``success=True`` and
    ``identity_verified=True``. A page nickname is not an official shop name.

    Expected IDs are mandatory: callers retain the binding they verified, then
    reread ``session`` before calling. A stale/different account, bad shape,
    unknown source or user-edited remark returns None. No registry/DB writes,
    sender authorization, credentials, logging or exception details are emitted.
    """
    if type(session) is not dict or type(verified_identity) is not dict:
        return None
    sid, platform = session.get("session_id"), session.get("platform")
    if (type(sid) is not str or not re.fullmatch(r"[0-9a-f]{32}", sid)
            or type(platform) is not str or platform not in _PLATFORMS
            or session.get("identity_verified") is not True
            or not _identifier(expected_shop_id) or not _identifier(expected_user_id)):
        return None
    if (session.get("shop_id"), session.get("user_id")) != (expected_shop_id, expected_user_id):
        return None
    prefix, source = _PLATFORMS[platform]
    if (type(session.get("display_name")) is not str
            or session["display_name"] != f"{prefix}店铺 {sid[:6]}"):
        return None
    if (verified_identity.get("success") is not True
            or verified_identity.get("identity_verified") is not True
            or verified_identity.get("platform") != platform
            or verified_identity.get("session_id") != sid
            or verified_identity.get("identity_source") != source
            or not _identifier(verified_identity.get("shop_id"))
            or not _identifier(verified_identity.get("user_id"))
            or (verified_identity["shop_id"], verified_identity["user_id"])
                != (expected_shop_id, expected_user_id)):
        return None
    name = verified_identity.get("shop_name")
    if type(name) is not str or _unsafe_characters(name):
        return None
    name = name.strip()
    return name if 0 < len(name) <= 80 else None
