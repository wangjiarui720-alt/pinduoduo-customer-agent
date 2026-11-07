"""Password hashing (PBKDF2, stdlib) and HMAC tokens (stdlib, no JWT dep)."""
import base64
import hashlib
import hmac
import json
import secrets
import time

from . import config

_PBKDF2_ITERATIONS = 120_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_b64, digest_b64 = stored.split("$", 1)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def issue_token(user_id: int) -> tuple[str, float]:
    expires_at = time.time() + config.token_ttl_seconds()
    payload = base64.urlsafe_b64encode(json.dumps(
        {"uid": user_id, "exp": expires_at}, separators=(",", ":")).encode()).decode()
    signature = hmac.new(config.token_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + signature, expires_at


def verify_token(token: str) -> int | None:
    try:
        payload, signature = token.rsplit(".", 1)
        expected = hmac.new(config.token_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        data = json.loads(base64.urlsafe_b64decode(payload.encode()))
        if data.get("exp", 0) < time.time():
            return None
        uid = data.get("uid")
        return int(uid) if isinstance(uid, int) else None
    except Exception:
        return None
