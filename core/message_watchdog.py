"""P0 消息健康巡检器：只读聚合，不执行重试或发送。"""
from datetime import datetime
from core.message_health import get_shop_health
from utils.logger_loguru import get_logger


logger = get_logger("MessageWatchdog")


def inspect_accounts(accounts, *, log_details: bool = True, log_snapshot: bool = True) -> dict:
    """返回当前账号健康快照；单个账号失败不会阻断其他账号。

    ``log_details``/``log_snapshot`` only control observability.  They do not
    change the read-only health calculation.  The UI's periodic poll can use
    the quiet mode so six per-shop INFO lines are not emitted every minute;
    startup and explicit diagnostics keep the detailed default.
    """
    snapshots = []
    errors = []
    for account in accounts or []:
        shop_id = str(account.get("shop_id") or "")
        user_id = str(account.get("user_id") or "")
        if not shop_id:
            errors.append({"shop_id": shop_id, "error": "missing_shop_id"})
            continue
        try:
            snapshot = get_shop_health(shop_id, user_id)
            snapshots.append(snapshot)
            metrics = snapshot.get("metrics") or {}
            if log_details:
                logger.info(
                    f"P0_SHOP_HEALTH shop_id={shop_id} status={snapshot.get('status')} "
                    f"ws_connected={metrics.get('ws_connected')} "
                    f"last_ws_message_at={metrics.get('last_ws_message_at')} "
                    f"last_inbox_message_at={metrics.get('last_inbox_message_at')} "
                    f"last_processed_at={metrics.get('last_processed_at')} "
                    f"last_reply_at={metrics.get('last_reply_at')} "
                    f"local_pending={metrics.get('local_pending_count')} "
                    f"recovered={metrics.get('recovered_message_count')} "
                    f"sent_unverified={metrics.get('sent_unverified_count')} "
                    f"platform_sync={snapshot.get('platform_sync_status', 'UNKNOWN')} "
                    f"platform_unanswered={snapshot.get('platform_unanswered_count', 'UNKNOWN')} "
                    f"degraded_reasons={snapshot.get('degraded_reasons', [])}"
                )
        except Exception as exc:
            errors.append({"shop_id": shop_id, "error": str(exc)})
            logger.error(f"P0_HEALTH_CHECK_FAILED shop_id={shop_id} error={exc}")
    # Older health providers still return the legacy HEALTHY label.  Keep the
    # semantic distinction in snapshots, but normalize only the aggregate
    # counter so legacy callers are not silently omitted from the totals.
    def normalized_status(item):
        return "LOCAL_HEALTHY" if item.get("status") == "HEALTHY" else item.get("status")

    counts = {status: sum(1 for item in snapshots if normalized_status(item) == status)
              for status in ("LOCAL_HEALTHY", "DEGRADED", "RECOVERING", "CRITICAL", "AUTH_EXPIRED")}
    result = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(snapshots), "counts": counts,
        "critical_shops": [item["shop_id"] for item in snapshots
                           if item["status"] in {"CRITICAL", "AUTH_EXPIRED"}],
        "snapshots": snapshots, "errors": errors,
    }
    if log_snapshot:
        logger.info(
            f"P0_HEALTH_SNAPSHOT total={result['total']} counts={counts} "
            f"critical={len(result['critical_shops'])} errors={len(errors)}"
        )
    return result
