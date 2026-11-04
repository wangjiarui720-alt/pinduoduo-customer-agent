"""Per-account controls; receive/persist messages before this reply-only gate."""
def automatic_reply_allowed(shop_id, user_id, lookup=None):
    if not shop_id or not user_id:
        return False
    if lookup is None:
        from database.db_manager import db_manager
        lookup = db_manager.get_account
    account = lookup("pinduoduo", str(shop_id), str(user_id))
    if not account:
        return False
    return bool(account.get("auto_reply_enabled", False) and account.get("ai_enabled", False))
