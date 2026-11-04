"""Forget only a specifically identified PDD account's login material.

The caller owns the shop-removal workflow and must first release its receiver
and ensure no other active profile uses this reference. Shop rows anchor the
retained knowledge/history and are deliberately never deleted here.
"""
from collections.abc import Mapping


def _binding(reference):
    if (not isinstance(reference, Mapping) or reference.get("channel_name") != "pinduoduo"
            or set(reference) - {"channel_name", "shop_id", "user_id", "username", "account_id"}):
        return None
    ids = tuple(reference.get(key) for key in ("shop_id", "user_id"))
    if any(type(value) is not str or value != value.strip() or not 0 < len(value) <= 100
           or value.lower() in {"0", "-1", "none", "null", "undefined", "unknown"}
           or any(char.isspace() or ord(char) < 32 for char in value) for value in ids):
        return None
    return ids


def forget_pdd_login(reference, *, session_factory=None):
    """Atomically delete one exact account, keeping shop/knowledge/chat rows.

    Missing already-forgotten identities succeed idempotently. Invalid or
    ambiguous identities fail closed. No username fallback, file operation,
    network request, receiver start or broad reset occurs in this function.
    """
    binding = _binding(reference)
    if binding is None:
        return False
    try:
        from sqlalchemy import select
        from database.models import Channel, Shop, Account
        if session_factory is None:
            from database.db_manager import db_manager
            session_factory = db_manager.Session
        with session_factory() as session, session.begin():
            channels = session.scalars(select(Channel).where(Channel.channel_name == "pinduoduo")).all()
            if not channels:
                return True
            if len(channels) != 1:
                return False
            shops = session.scalars(select(Shop).where(
                Shop.channel_id == channels[0].id, Shop.shop_id == binding[0])).all()
            if not shops:
                return True
            if len(shops) != 1:
                return False
            accounts = session.scalars(select(Account).where(
                Account.shop_id == shops[0].id, Account.user_id == binding[1])).all()
            if not accounts:
                return True
            if len(accounts) != 1:
                return False
            session.delete(accounts[0])
            session.flush()
        return True
    except Exception:
        return False
