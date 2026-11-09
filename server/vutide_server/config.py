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


# --- Aliyun 号码认证服务 (dypnsapi) settings, only used when provider=aliyun ---
def aliyun_ak_id() -> str:
    return os.environ.get("VUTIDE_ALIYUN_AK_ID", "")


def aliyun_ak_secret() -> str:
    return os.environ.get("VUTIDE_ALIYUN_AK_SECRET", "")


def aliyun_sms_endpoint() -> str:
    return os.environ.get("VUTIDE_ALIYUN_SMS_ENDPOINT", "https://dypnsapi.aliyuncs.com")


def aliyun_sms_region() -> str:
    return os.environ.get("VUTIDE_ALIYUN_SMS_REGION", "ap-southeast-1")


def aliyun_sms_sign_name() -> str:
    return os.environ.get("VUTIDE_ALIYUN_SMS_SIGN_NAME", "")


def aliyun_sms_template_code() -> str:
    # 100001 = 登录/注册验证码模板 (系统赠送, 已审核通过)
    return os.environ.get("VUTIDE_ALIYUN_SMS_TEMPLATE_CODE", "100001")


def code_ttl_seconds() -> int:
    try:
        return int(os.environ.get("VUTIDE_CODE_TTL_SECONDS", "300"))
    except ValueError:
        return 300
