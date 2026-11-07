"""Vutide membership server configuration (env-driven, no secrets in code)."""
import os
from pathlib import Path


def db_path() -> str:
    return os.environ.get("VUTIDE_SERVER_DB", str(Path(__file__).resolve().parents[1] / "vutide_members.sqlite3"))


def token_secret() -> str:
    # Deployments MUST set this; the dev default only exists for local tests.
    return os.environ.get("VUTIDE_TOKEN_SECRET", "dev-secret-change-me")


def token_ttl_seconds() -> int:
    try:
        return int(os.environ.get("VUTIDE_TOKEN_TTL_HOURS", "72")) * 3600
    except ValueError:
        return 72 * 3600


def admin_key() -> str:
    # Admin endpoints require header X-Admin-Key matching this value.
    return os.environ.get("VUTIDE_ADMIN_KEY", "dev-admin-key")


def trial_plan_days() -> int:
    try:
        return int(os.environ.get("VUTIDE_TRIAL_DAYS", "7"))
    except ValueError:
        return 7


def sms_provider() -> str:
    return os.environ.get("VUTIDE_SMS_PROVIDER", "dev")


def code_ttl_seconds() -> int:
    try:
        return int(os.environ.get("VUTIDE_CODE_TTL_SECONDS", "300"))
    except ValueError:
        return 300
