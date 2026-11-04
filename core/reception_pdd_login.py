"""Verify an explicitly scanned, owned Qt PDD session and sync the original DB.

The caller collects cookies from its own Qt profile on the UI thread. They
remain in memory until persisted into the existing account database; public
results contain no cookie/token values. No browser, login bypass, old profile
refresh, message receiver or sender is started here.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
import re
import time
from urllib.parse import urlparse


# These exact endpoints and response fields are used by the existing
# GetUserInfo/GetShopInfo implementations in Channel/pinduoduo/utils/API.
USER_INFO_URL = "https://mms.pinduoduo.com/janus/api/new/userinfo"
SHOP_INFO_URL = "https://mms.pinduoduo.com/earth/api/merchant/queryMerchantInfoByMallId"
_ALLOWED_PATHS = {"/chat-merchant/index.html", "/home", "/home/index.html"}
_COOKIE_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}\Z")


class PddNativeLoginError(ValueError):
    """Only constant reason codes are exposed to callers."""


def _fail(reason):
    raise PddNativeLoginError(reason)


def _official_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        _fail("PDD_IDENTITY_SCHEMA_INVALID")
    value = str(value)
    if (value != value.strip() or not 0 < len(value) <= 100
            or value.lower() in {"0", "-1", "none", "null", "undefined", "unknown"}
            or any(char.isspace() or ord(char) < 32 for char in value)):
        _fail("PDD_IDENTITY_SCHEMA_INVALID")
    return value


def _display_text(value):
    if (not isinstance(value, str) or not value.strip() or len(value.strip()) > 100
            or any(ord(char) < 32 for char in value)):
        _fail("PDD_IDENTITY_SCHEMA_INVALID")
    return value.strip()


def _merchant_route(value):
    try:
        parsed = urlparse(value)
        return (parsed.scheme == "https" and parsed.hostname == "mms.pinduoduo.com"
                and parsed.port in (None, 443) and not parsed.username and not parsed.password
                and parsed.path.rstrip("/") in _ALLOWED_PATHS)
    except (TypeError, ValueError):
        return False


def merchant_root_cookies(records, *, now=None):
    """Filter only cookies which apply to both known merchant identity APIs.

    Mapping-only cookie jars are refused because they lack origin/path proof.
    Ambiguous duplicate values are refused rather than mixing two accounts.
    This returns private credential material: callers must not log its value.
    """
    if not isinstance(records, (list, tuple)) or not 1 <= len(records) <= 256:
        _fail("PDD_COOKIE_SCOPE_INVALID")
    now = time.time() if now is None else now
    result = {}
    size = 0
    for record in records:
        if not isinstance(record, Mapping):
            _fail("PDD_COOKIE_SCOPE_INVALID")
        domain = record.get("domain")
        path = record.get("path", "/")
        if (not isinstance(domain, str) or domain.lower().lstrip(".") not in
                {"pinduoduo.com", "mms.pinduoduo.com"} or path != "/"):
            continue
        expires = record.get("expires")
        if expires is not None:
            if isinstance(expires, bool) or not isinstance(expires, (int, float)) or not math.isfinite(expires):
                _fail("PDD_COOKIE_SCOPE_INVALID")
            if expires > 0 and expires <= now:
                continue
        name, value = record.get("name"), record.get("value")
        if (not isinstance(name, str) or not _COOKIE_NAME.fullmatch(name)
                or not isinstance(value, str) or len(value) > 16384
                or any(char in value for char in ("\r", "\n", "\x00"))):
            _fail("PDD_COOKIE_SCOPE_INVALID")
        if not value:
            continue
        if name in result and result[name] != value:
            _fail("PDD_COOKIE_SCOPE_AMBIGUOUS")
        result[name] = value
        size += len(name) + len(value)
        if size > 256000:
            _fail("PDD_COOKIE_SCOPE_INVALID")
    if not any(result.get(name) for name in ("PASS_ID", "JSESSIONID")):
        _fail("PDD_AUTH_COOKIE_MISSING")
    return result


def _default_requester(url, *, cookies, data=None, json_data=None):
    """One normal HTTPS request; no redirect, retry, refresh or risk bypass."""
    if url not in {USER_INFO_URL, SHOP_INFO_URL}:
        _fail("PDD_IDENTITY_ENDPOINT_INVALID")
    import requests
    response = requests.post(url, cookies=cookies, data=data, json=json_data,
        headers={"Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"},
        timeout=(5, 10), allow_redirects=False)
    if response.status_code != 200:
        _fail("PDD_IDENTITY_REQUEST_FAILED")
    return response.json()


def _response_result(response):
    if (not isinstance(response, Mapping) or response.get("success") is not True
            or not isinstance(response.get("result"), Mapping)):
        _fail("PDD_IDENTITY_UNVERIFIED")
    return response["result"]


def _sync_account(identity, cookies, *, session_factory, is_current):
    """One transaction by official identity. No auto-reply start or learning edits."""
    from sqlalchemy import select
    from database.models import Channel, Shop, Account
    if session_factory is None:
        from database.db_manager import db_manager
        session_factory = db_manager.Session
    cookie_json = json.dumps(cookies, ensure_ascii=False, separators=(",", ":"))
    with session_factory() as session, session.begin():
        channels = session.scalars(select(Channel).where(Channel.channel_name == "pinduoduo")).all()
        if len(channels) > 1:
            _fail("PDD_DATABASE_IDENTITY_AMBIGUOUS")
        channel = channels[0] if channels else Channel(channel_name="pinduoduo", description="拼多多")
        if not channels:
            session.add(channel)
            session.flush()
        shops = session.scalars(select(Shop).where(
            Shop.channel_id == channel.id, Shop.shop_id == identity["shop_id"])).all()
        if len(shops) > 1:
            _fail("PDD_DATABASE_IDENTITY_AMBIGUOUS")
        shop = shops[0] if shops else Shop(channel_id=channel.id, shop_id=identity["shop_id"])
        if not shops:
            session.add(shop)
        shop.shop_name, shop.shop_logo = identity["shop_name"], identity["shop_logo"]
        session.flush()
        accounts = session.scalars(select(Account).where(
            Account.shop_id == shop.id, Account.user_id == identity["user_id"])).all()
        if len(accounts) > 1:
            _fail("PDD_DATABASE_IDENTITY_AMBIGUOUS")
        account = accounts[0] if accounts else Account(shop_id=shop.id, user_id=identity["user_id"], account_type="unknown")
        if not accounts:
            session.add(account)
        account.username = identity["username"]
        account.password = ""  # Explicit QR authentication has no stored password.
        account.cookies = cookie_json
        account.status = 3  # Backend business ACK, not this response, marks online.
        account.auto_reply_enabled = False
        account.ai_enabled = False
        if is_current() is not True:
            _fail("PDD_LOGIN_CONTEXT_CHANGED")
        session.flush()


def complete_pdd_native_login(cookie_records, *, session_id, current_url,
        scan_authorized, expected_shop_id="", expected_user_id="", is_current=None,
        requester=None, session_factory=None):
    """Run in a worker after explicit scan completion on the held Qt profile.

    is_current is a thread-safe ownership/ticket guard, never a Qt method.
    Root UI must recheck its ticket before binding the returned official
    identity/legacy reference to that same session. Public output never proves
    backend reception readiness and never includes credentials.
    """
    current = is_current or (lambda: True)
    requester = requester or _default_requester
    try:
        if scan_authorized is not True:
            _fail("PDD_SCAN_AUTHORIZATION_REQUIRED")
        if (not isinstance(session_id, str) or not re.fullmatch(r"[0-9a-f]{32}", session_id)
                or not _merchant_route(current_url)):
            _fail("PDD_LOGIN_CONTEXT_INVALID")
        if current() is not True:
            _fail("PDD_LOGIN_CONTEXT_CHANGED")
        cookies = merchant_root_cookies(cookie_records)
        user = _response_result(requester(USER_INFO_URL, cookies=dict(cookies), data=""))
        if current() is not True:
            _fail("PDD_LOGIN_CONTEXT_CHANGED")
        shop = _response_result(requester(SHOP_INFO_URL, cookies=dict(cookies), json_data={}))
        user_id, user_shop_id = _official_id(user.get("id")), _official_id(user.get("mall_id"))
        shop_id = _official_id(shop.get("mallId"))
        if user_shop_id != shop_id:
            _fail("PDD_OFFICIAL_SHOP_MISMATCH")
        if ((expected_shop_id and _official_id(expected_shop_id) != shop_id)
                or (expected_user_id and _official_id(expected_user_id) != user_id)):
            _fail("PDD_EXISTING_BINDING_MISMATCH")
        username, shop_name = _display_text(user.get("username")), _display_text(shop.get("mallName"))
        logo = shop.get("mallLogo")
        logo = logo if isinstance(logo, str) and len(logo) <= 255 and logo.startswith("https://") else ""
        identity = {"platform": "pinduoduo", "session_id": session_id, "shop_id": shop_id,
                    "user_id": user_id, "username": username, "shop_name": shop_name, "shop_logo": logo}
        if current() is not True:
            _fail("PDD_LOGIN_CONTEXT_CHANGED")
        _sync_account(identity, cookies, session_factory=session_factory, is_current=current)
        return {**identity, "success": True, "identity_verified": True,
            "reason": "PDD_SCAN_IDENTITY_VERIFIED", "identity_source": "pdd_official_dual_api_v1",
            "legacy_account": {"channel_name": "pinduoduo", "shop_id": shop_id,
                               "user_id": user_id, "username": username}}
    except PddNativeLoginError as error:
        return {"success": False, "reason": str(error)}
    except Exception:
        # Requests/DB exceptions can embed private headers or parameters.
        return {"success": False, "reason": "PDD_LOGIN_VERIFICATION_FAILED"}
