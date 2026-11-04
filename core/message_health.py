"""P0 店铺级消息可靠性健康聚合。只读，不执行发送。"""
from core.connection_status import ConnectionState
from database.inbox_service import message_inbox_service
from database.db_manager import db_manager


def _get_persisted_account_status(shop_id: str, user_id: str = ""):
    """Read the last locally persisted account status, if available.

    A process restart clears ``ConnectionStatusManager``.  The account table
    is therefore the only local signal we can use before a new WebSocket
    handshake completes.  This is deliberately best-effort: a database error
    or an account mismatch returns ``None`` and leaves the health state
    ``RECOVERING`` rather than inventing a platform fact.
    """
    try:
        accounts = db_manager.get_accounts_by_shop("pinduoduo", str(shop_id)) or []
    except Exception:
        return None
    if user_id:
        matches = [item for item in accounts if str(item.get("user_id") or "") == str(user_id)]
        if not matches:
            return None
        return matches[0].get("status")
    statuses = [item.get("status") for item in accounts if item.get("status") is not None]
    if statuses and all(value == statuses[0] for value in statuses):
        return statuses[0]
    return None


def get_shop_health(shop_id: str, user_id: str = "") -> dict:
    from core.di_container import container
    from core.connection_status import ConnectionStatusManager
    manager = container.get(ConnectionStatusManager)
    connection = manager.get_status(str(shop_id), str(user_id)) if user_id else None
    inbox = message_inbox_service.health_snapshot(str(shop_id))
    persisted_account_status = _get_persisted_account_status(str(shop_id), str(user_id))
    status = "LOCAL_HEALTHY"
    platform_sync_status = "UNKNOWN"
    platform_unanswered_count = None
    connection_error = str(getattr(connection, "last_error", "") or "").lower()
    titan_state = str(getattr(connection, "titan_state", "UNKNOWN") or "UNKNOWN")
    titan_enabled = bool(getattr(connection, "titan_enabled", False))
    # A restart clears in-memory connection records.  If the account was
    # explicitly persisted offline (status=3), surface a conservative local
    # critical state instead of claiming that it is merely recovering.  This
    # does not assert anything about platform-side unanswered messages.
    if connection is None and persisted_account_status == 3:
        status = "CRITICAL"
    # 没有连接记录且没有明确本地离线标记，可能只是启动阶段尚未完成初始化，
    # 进入恢复中；平台事实仍未知，不能据此推断平台没有待回复消息。
    elif connection is None:
        status = "RECOVERING"
    elif "expired" in connection_error or "session" in connection_error or "cookie" in connection_error:
        status = "AUTH_EXPIRED"
    elif connection and connection.state in {ConnectionState.ERROR, ConnectionState.DISCONNECTED}:
        status = "CRITICAL"
    elif inbox.get("unknown_send_result", 0) or inbox.get("failed", 0):
        status = "CRITICAL"
    elif connection and connection.state in {ConnectionState.CONNECTING, ConnectionState.RECONNECTING}:
        status = "RECOVERING"
    elif inbox.get("processing", 0) or inbox.get("retry", 0) or inbox.get("received", 0) or inbox.get("sent_unverified", 0):
        status = "DEGRADED"
    # A connected m-ws control socket is not enough to claim local health
    # while the browser-equivalent Titan business stream is unverified.
    if connection and connection.state == ConnectionState.CONNECTED and titan_enabled and titan_state not in {"AUTH_OK", "MESSAGE_RECEIVED"}:
        if status == "LOCAL_HEALTHY":
            status = "DEGRADED"
    return {
        "shop_id": str(shop_id), "user_id": str(user_id), "status": status,
        "account_status": persisted_account_status,
        "legacy_status": "HEALTHY" if status == "LOCAL_HEALTHY" else status,
        "connection_state": connection.state.value if connection else "unknown",
        "inbox": inbox,
        "platform_sync_status": platform_sync_status,
        "platform_unanswered_count": platform_unanswered_count,
        "platform_fact_state": "UNKNOWN",
        "degraded_reasons": (
            ["SENT_UNVERIFIED"] * bool(inbox.get("sent_unverified", 0))
            + ["LOCAL_PENDING"] * bool(inbox.get("processing", 0) or inbox.get("retry", 0) or inbox.get("received", 0))
            + ["ACCOUNT_OFFLINE"] * bool(connection is None and persisted_account_status == 3)
            + [f"TITAN_{titan_state}"] * bool(connection and connection.state == ConnectionState.CONNECTED and titan_enabled and titan_state not in {"AUTH_OK", "MESSAGE_RECEIVED"})
        ),
        "health_semantics": "local connection and Inbox only; platform sync unknown",
        "metrics": {
            "ws_connected": bool(connection and connection.state == ConnectionState.CONNECTED),
            "last_ws_message_at": getattr(connection, "last_ws_message_at", None),
            "ws_frame_count": int(getattr(connection, "ws_frame_count", 0) or 0),
            "titan_state": titan_state,
            "titan_enabled": titan_enabled,
            "titan_last_error": getattr(connection, "titan_last_error", None),
            "titan_connected_at": getattr(connection, "titan_connected_at", None),
            "titan_authenticated_at": getattr(connection, "titan_authenticated_at", None),
            "last_titan_frame_at": getattr(connection, "last_titan_frame_at", None),
            "titan_frame_count": int(getattr(connection, "titan_frame_count", 0) or 0),
            "titan_reconnect_count": int(getattr(connection, "titan_reconnect_count", 0) or 0),
            "titan_last_retry_at": getattr(connection, "titan_last_retry_at", None),
            "titan_next_retry_delay": getattr(connection, "titan_next_retry_delay", None),
            "reconnect_count": int(getattr(connection, "reconnect_count", 0) or 0),
            "last_inbox_message_at": inbox.get("last_inbox_message_at"),
            "last_processed_at": inbox.get("last_processed_at"),
            "last_reply_at": inbox.get("last_reply_at"),
            "last_platform_sync_at": inbox.get("last_platform_sync_at"),
            "platform_sync_status": inbox.get("platform_sync_status", "UNKNOWN"),
            "platform_unanswered_count": inbox.get("platform_unanswered_count"),
            "local_pending_count": inbox.get("received", 0) + inbox.get("processing", 0) + inbox.get("retry", 0),
            "recovered_message_count": inbox.get("recovered_message_count", 0),
            "sent_unverified_count": inbox.get("sent_unverified", 0),
            "verified_count": inbox.get("verified", 0),
            "send_failed_count": inbox.get("failed", 0),
        },
    }
