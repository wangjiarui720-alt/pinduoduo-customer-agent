"""Read the response time of confirmed local replies for the overview."""

import math
import sqlite3
from contextlib import closing
from pathlib import Path

from core.reception_dashboard_stats import _db_path
from ui.reception_dashboard_operator_stats import _valid_id


def _elapsed(timestamps, before):
    if (any(type(value) not in (int, float) or not math.isfinite(value) for value in timestamps)
            or not 0 < timestamps[0] <= timestamps[-1] < before
            or tuple(sorted(timestamps)) != timestamps):
        return None
    return timestamps[-1] - timestamps[0]


def _read_pdd_samples(conn, before):
    # SETTLED_SENT mirrors a platform-confirmed local send. CONFIRMED
    # receipts alone also cover answers from other operators or robots.
    rows = conn.execute("""
        SELECT t.first_seen_at, r.created_at, COALESCE(r.submitted_at, r.created_at), m.updated_at
        FROM reception_receipts_v1 AS r
        JOIN reception_messages AS m USING(message_key)
        JOIN reception_reply_wall_timing_v1 AS t USING(message_key)
        WHERE r.platform = 'pinduoduo' AND r.state = 'SETTLED_SENT' AND m.status = 'SENT'
        """)
    return [elapsed for row in rows if (elapsed := _elapsed(row, before)) is not None]


def _read_douyin_samples(conn, before):
    # updated_at belongs to the current ledger generation. A superseded
    # attempt must never borrow the timestamp of a later confirmation.
    rows = conn.execute("""
        WITH attempts AS (
            SELECT a.message_key, a.created_at, a.state, a.outgoing_message_id, m.updated_at,
                CASE WHEN json_valid(a.context_json) THEN a.context_json ELSE '{}' END AS context,
                RANK() OVER (PARTITION BY a.message_key ORDER BY a.created_at DESC) AS recency,
                COUNT(*) OVER (PARTITION BY a.message_key, a.created_at) AS simultaneous
            FROM douyin_attempt_evidence_v1 AS a JOIN reception_messages AS m USING(message_key)
            WHERE m.status = 'SENT'
        )
        SELECT json_extract(a.context, '$.shop_id'), json_extract(a.context, '$.conversation_id'),
            json_extract(a.context, '$.source_message_id'), a.outgoing_message_id,
            t.first_seen_at, a.created_at, a.updated_at
        FROM attempts AS a JOIN reception_reply_wall_timing_v1 AS t USING(message_key)
        WHERE a.recency = 1 AND a.simultaneous = 1 AND a.state = 'SENT'
          AND json_extract(a.context, '$.platform') = 'douyin'
          AND json_type(a.context, '$.shop_id') = 'text'
          AND json_type(a.context, '$.conversation_id') = 'text'
          AND json_type(a.context, '$.source_message_id') = 'text'
          AND COALESCE(json_type(a.context, '$.card_tail'), 'false') = 'false'
        """)
    by_source = {}
    for shop, conversation, source, outgoing, seen, created, confirmed in rows:
        if (_elapsed((seen, created, confirmed), before) is None
                or not all(_valid_id(value) for value in (shop, conversation, source, outgoing))):
            continue
        key = shop, conversation, source
        sample = confirmed, seen
        previous = by_source.get(key)
        if previous is None or sample < previous:
            by_source[key] = sample
    return [confirmed - seen for confirmed, seen in by_source.values()]


def confirmation_response_stats(root, before):
    """Average first local observation to platform-confirmed send from one snapshot."""
    path = Path(_db_path(root))
    status = {"source": "missing", "samples_by_platform": {}, "average_seconds": None}
    readers = (
        ("pinduoduo", "reception_receipts_v1", _read_pdd_samples),
        ("douyin", "douyin_attempt_evidence_v1", _read_douyin_samples),
    )
    by_platform = {}
    durations = []
    unreadable = []
    try:
        path.stat()
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.3)) as conn:
            conn.execute("BEGIN")
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"reception_messages", "reception_reply_wall_timing_v1"} <= tables:
                return status
            for platform, table, read_samples in readers:
                if table not in tables:
                    continue
                try:
                    samples = read_samples(conn, before)
                except sqlite3.Error:
                    unreadable.append(platform)
                    continue
                by_platform[platform] = len(samples)
                durations.extend(samples)
    except FileNotFoundError:
        return status
    except (OSError, sqlite3.Error):
        return {**status, "source": "error"}
    return {
        "source": "ready" if by_platform else "error" if unreadable else "missing",
        "samples_by_platform": by_platform,
        "unreadable_platforms": tuple(unreadable),
        "average_seconds": round(math.fsum(durations) / len(durations), 1) if durations else None,
    }
