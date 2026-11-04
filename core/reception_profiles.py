"""Production capability profiles; never authenticate, arm, or touch a page."""
from __future__ import annotations

import copy

from core.reception_dom import DEFAULT_PROFILES


def _binding_id(value):
    return (isinstance(value, str) and 0 < len(value) <= 256 and value == value.strip()
            and value.lower() not in {"0", "-1", "none", "null", "undefined", "unknown"}
            and not any(ord(char) < 32 or ord(char) == 127 for char in value))


def production_profile(session):
    """Give verified bindings their independently checked platform send path.

    A stored binding describes capability, not a current login or conversation.
    The controller and held-page reader/sender still verify those at dispatch.
    Unverified bindings remain observers on both supported platforms.
    Every result is a copy so callers cannot enable global diagnostic defaults.
    """
    if not isinstance(session, dict) or not isinstance(session.get("platform"), str):
        return None
    platform = session["platform"]
    profile = copy.deepcopy(DEFAULT_PROFILES.get(platform))
    if platform in {"douyin", "pinduoduo"} and isinstance(profile, dict):
        bound = (session.get("identity_verified") is True
                 and all(_binding_id(session.get(key)) for key in ("session_id", "shop_id", "user_id")))
        if not bound:
            profile.update(read_only=True, allow_send=False)
        elif platform == "douyin":
            profile.update(read_only=False, allow_send=True, send_protocol="native_sdk_v1")
    return profile
