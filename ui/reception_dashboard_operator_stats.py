"""Read-only reporting for the dashboard's verified support accounts."""

import sqlite3
from contextlib import closing
from pathlib import Path

from core.reception_dashboard_stats import (
    OVERVIEW_PLATFORMS,
    _db_path,
    _read_douyin_overview_rows,
    _read_receipt_rows,
    _summarize_receipts,
)


def _valid_id(value):
    return (type(value) is str and 0 < len(value) <= 256
            and value.lower() not in {"0", "-1", "null", "undefined", "none", "unknown"}
            and not any(char.isspace() or ord(char) < 32 or 127 <= ord(char) <= 159 for char in value))


def receipt_operator(platform, shop_id, operator_id):
    """Use the exact three identifiers stored with receipt evidence."""
    if platform in OVERVIEW_PLATFORMS and _valid_id(shop_id) and _valid_id(operator_id):
        return platform, shop_id, operator_id
    return None


def _read_pdd_owners(conn, start_ts, end_ts, shop_id):
    return dict(conn.execute("""
        SELECT message_key, CASE WHEN json_valid(context_json) THEN
            CASE WHEN json_extract(context_json, '$.platform') = platform
                   AND json_extract(context_json, '$.shop_id') = shop_id
                   AND json_type(context_json, '$.operator_id') = 'text'
              THEN json_extract(context_json, '$.operator_id') END
        END
        FROM reception_receipts_v1
        WHERE platform = 'pinduoduo' AND shop_id = ? AND created_at >= ? AND created_at < ?
        """, (shop_id, start_ts, end_ts)))


def _read_douyin_owners(conn, start_ts, end_ts, shop_id):
    return {(conversation, source): owner for conversation, source, owner in conn.execute("""
        WITH attempts AS (
            SELECT created_at,
                json_extract(context_json, '$.platform') AS platform,
                json_extract(context_json, '$.shop_id') AS shop,
                json_extract(context_json, '$.conversation_id') AS conversation,
                json_extract(context_json, '$.source_message_id') AS source,
                CASE WHEN json_type(context_json, '$.operator_id') = 'text'
                    THEN json_extract(context_json, '$.operator_id') END AS operator
            FROM douyin_attempt_evidence_v1 WHERE created_at < ?
        )
        SELECT conversation, source,
            CASE WHEN COUNT(operator) = COUNT(*) AND MIN(operator) = MAX(operator)
                 THEN MIN(operator) END
        FROM attempts
        WHERE platform = 'douyin' AND shop = ?
          AND typeof(conversation) = 'text' AND length(trim(conversation)) > 0
          AND typeof(source) = 'text' AND length(trim(source)) > 0
        GROUP BY conversation, source
        HAVING MIN(created_at) >= ?
        """, (end_ts, shop_id, start_ts))}


def _rows_with_owners(conn, start_ts, end_ts, platform, shop_id):
    if platform == "pinduoduo":
        owners = _read_pdd_owners(conn, start_ts, end_ts, shop_id)
        for sid, key, *fields in _read_receipt_rows(
                conn, start_ts, end_ts, platform=platform, shop_id=shop_id):
            if key:
                yield owners.get(key), ((platform, sid), (platform, key), *fields)
    else:
        # Attribute a buyer source only when all its attempts in this snapshot agree.
        owners = _read_douyin_owners(conn, start_ts, end_ts, shop_id)
        for sid, conversation, source, created, answered in _read_douyin_overview_rows(
                conn, start_ts, end_ts, shop_id):
            yield owners.get((conversation, source)), (
                (platform, sid), (platform, sid, conversation, source),
                "CONFIRMED" if answered else "", created, None, None,
            )


def operator_overview_stats(root, start_ts, end_ts, *, operator):
    """Read one account's trend and ranking from the same ledger snapshot."""
    if type(operator) is not tuple or len(operator) != 3 or receipt_operator(*operator) is None:
        raise ValueError("verified overview operator required")
    platform, shop_id, operator_id = operator
    table = "reception_receipts_v1" if platform == "pinduoduo" else "douyin_attempt_evidence_v1"
    path = Path(_db_path(root))
    rows = []
    unattributed = 0
    source = "missing"
    try:
        path.stat()
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.3)) as conn:
            conn.execute("BEGIN")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                for owner, row in _rows_with_owners(conn, start_ts, end_ts, platform, shop_id):
                    if owner == operator_id:
                        rows.append(row)
                    elif not _valid_id(owner):
                        unattributed += 1
                source = "ready"
    except FileNotFoundError:
        pass
    except (OSError, sqlite3.Error):
        return {**_summarize_receipts([], start_ts, include_daily=True), "source": "error"}
    return {**_summarize_receipts(rows, start_ts, include_daily=True), "source": source,
            "unattributed": unattributed}
