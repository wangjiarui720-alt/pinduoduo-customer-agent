"""数据概览从本地回复账本和平台回执汇总统计。"""
import math
import os
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Dict

SENT_STATUSES = ("SENT",)
PENDING_STATUSES = ("PENDING", "QUEUED", "ARMED", "PREPARING", "GENERATING", "PREPARED")
FAILED_STATUSES = ("FAILED", "NOT_SENT", "CANCELLED", "EXPIRED")
# Live sends and reconciled replies can close through different receipt paths.
_ANSWERED_RECEIPT_STATES = ("CONFIRMED", "SETTLED_SENT", "SETTLED_ANSWER_PRESENT")
OVERVIEW_PLATFORMS = ("pinduoduo", "douyin")

_WINDOW_SECONDS = 24 * 3600


def _db_path(root: str) -> str:
    return os.path.join(root, "runtime", "reception_auto_reply.sqlite3")


def reply_send_stats(root: str, *, window_seconds: int = _WINDOW_SECONDS) -> Dict[str, int | str]:
    """近窗口（默认 24h）回复发送统计。

    total = sent + pending + failed。unverified 单独计数，ANSWER_PRESENT 不归入本机已发送。
    source 为 ready、missing 或 error，只有 ready 的零值表示已成功查询。
    """
    stats = {"sent": 0, "pending": 0, "failed": 0, "total": 0, "unverified": 0, "source": "ready"}
    path = Path(_db_path(root))
    try:
        path.stat()
        now = time.time()
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) FROM reception_messages "
                "WHERE updated_at >= ? AND updated_at <= ? GROUP BY status",
                (now - window_seconds, now),
            ).fetchall()
    except FileNotFoundError:
        stats["source"] = "missing"
        return stats
    except (OSError, sqlite3.Error):
        stats["source"] = "error"
        return stats
    for status, count in rows:
        status = str(status or "").upper()
        if status in SENT_STATUSES:
            stats["sent"] += int(count)
        elif status in PENDING_STATUSES:
            stats["pending"] += int(count)
        elif status in FAILED_STATUSES:
            stats["failed"] += int(count)
        elif status == "SENT_UNVERIFIED":
            stats["unverified"] += int(count)
    stats["total"] = stats["sent"] + stats["pending"] + stats["failed"]
    return stats


def confirm_rate(stats: Dict[str, int | str]) -> int:
    """回复确认率（百分比整数）：已发送 / (已发送+失败)，无样本时 100。"""
    sent = int(stats.get("sent", 0))
    base = sent + int(stats.get("failed", 0))
    if base <= 0:
        return 100
    return int(round(sent * 100.0 / base))


def stats_summary_line(root: str) -> str:
    """概览页的统计摘要行文本。"""
    stats = reply_send_stats(root)
    if stats["source"] != "ready":
        return "近24h回复统计不可用"
    rate = f"{confirm_rate(stats)}%" if stats["sent"] or stats["failed"] else "—"
    return (f"近24h已发送 {stats['sent']} · 待发送 {stats['pending']} · "
            f"待核验 {stats['unverified']} · 失败 {stats['failed']} · 确认率 {rate}")


def shop_message_ranking(root: str, *, window_seconds: int = _WINDOW_SECONDS) -> list:
    """消息排行榜（OneDesk 1:1 DashboardControl「消息排行榜」收/回）。

    返回 [(shop_id, received, replied), ...] 按 replied 降序：
    - replied「回」：reception_receipts_v1 中已证实有答复的消息数
    - received「收」：AI 首次接到的买家消息数（reception_reply_timing_v1
      经 receipts 关联到店铺；漏回且从未生成回执的消息无法归店，故为
      下界口径）
    库缺失/损坏返回空列表。
    """
    path = _db_path(root)
    if not os.path.exists(path):
        return []
    since = time.time() - window_seconds
    try:
        conn = sqlite3.connect(path)
        state_slots = ", ".join("?" for _ in _ANSWERED_RECEIPT_STATES)
        rows = conn.execute(
            "SELECT shop_id, "
            f"COUNT(DISTINCT CASE WHEN UPPER(state) IN ({state_slots}) THEN message_key END), "
            "COUNT(DISTINCT message_key) "
            "FROM reception_receipts_v1 WHERE created_at >= ? GROUP BY shop_id",
            (*_ANSWERED_RECEIPT_STATES, since)).fetchall()
        conn.close()
    except Exception:
        return []
    ranking = [(str(shop_id), int(all_keys), int(confirmed_keys))
               for shop_id, confirmed_keys, all_keys in rows
               if str(shop_id or "").strip()]
    ranking.sort(key=lambda entry: (-entry[2], -entry[1], entry[0]))
    return ranking


def day_message_stats(root: str, start_ts: float, end_ts: float) -> Dict[str, object]:
    """按「稳定店铺标识 + 日期窗口」聚合真实收发数据（2026-11-23 指标口径修正）。

    取代数据概览页此前的「抖音历史巡查候选」（runtime/unreplied_watchdog.jsonl
    无稳定店铺身份与当时接待状态，不能当作收发统计）。口径与
    shop_message_ranking 一致，数据源是回执账本 reception_receipts_v1：

    - 收（received）：窗口内回执账本中出现的买家消息数（DISTINCT message_key），
      按小时桶返回趋势；漏回且从未生成回执的消息无法归店，为下界口径；
    - 回（replied）：窗口内已有平台答复证据的消息数；
    - ai_avg_seconds：已核验本机发送的消息，从本机首次接收到提交的平均时长。
      无有效提交或首见时间的消息不计入。

    返回 {"by_shop": [(shop_id, received, replied), ...]（replied 降序）,
          "by_hour": [24 个整数]（按 start_ts 所在日的小时桶）,
          "received": int, "replied": int, "ai_avg_seconds": float|None,
          "source": "ready" | "missing" | "error"}。
    只有 ready 的零值表示已核验的空时间窗。
    """
    return _receipt_day_stats(root, start_ts, end_ts)


def shop_day_message_stats(root: str, start_ts: float, end_ts: float, shop_id: str) -> Dict[str, object]:
    """使用已核验的拼多多店铺 ID，返回同口径的单店回执统计。"""
    if not isinstance(shop_id, str) or not shop_id.strip():
        raise ValueError("verified Pinduoduo shop ID required")
    return _receipt_day_stats(root, start_ts, end_ts, platform="pinduoduo", shop_id=shop_id)


def pinduoduo_message_stats(root: str, start_ts: float, end_ts: float, *,
                            shop_id: str | None = None) -> Dict[str, object]:
    """Return Pinduoduo overview totals, shop ranks and local-day counts from the same read."""
    if shop_id is not None and (not isinstance(shop_id, str) or not shop_id.strip()):
        raise ValueError("verified Pinduoduo shop ID required")
    return _receipt_day_stats(root, start_ts, end_ts, platform="pinduoduo", shop_id=shop_id,
                              include_daily=True)


def _read_receipt_rows(conn, start_ts, end_ts, *, platform=None, shop_id=None):
    conditions = ["r.created_at >= ?", "r.created_at < ?"]
    params = [start_ts, end_ts]
    if platform is not None:
        conditions.append("r.platform = ?")
        params.append(platform)
    if shop_id is not None:
        conditions.append("r.shop_id = ?")
        params.append(shop_id)
    where = " AND ".join(conditions)
    has_wall_timing = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reception_reply_wall_timing_v1'"
    ).fetchone()
    first_seen = "t.first_seen_at" if has_wall_timing else "NULL"
    timing_join = (" LEFT JOIN reception_reply_wall_timing_v1 t ON t.message_key = r.message_key"
                   if has_wall_timing else "")
    return conn.execute(
        "SELECT r.shop_id, r.message_key, r.state, r.created_at, r.submitted_at, "
        f"{first_seen} FROM reception_receipts_v1 r{timing_join} WHERE {where}", params).fetchall()


def _receipt_day_stats(root, start_ts, end_ts, *, platform=None, shop_id=None, include_daily=False):
    path = Path(_db_path(root))
    try:
        path.stat()
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            rows = _read_receipt_rows(conn, start_ts, end_ts, platform=platform, shop_id=shop_id)
    except FileNotFoundError:
        return {**_summarize_receipts([], start_ts, include_daily=include_daily), "source": "missing"}
    except (OSError, sqlite3.Error):
        return {**_summarize_receipts([], start_ts, include_daily=include_daily), "source": "error"}
    return _summarize_receipts(rows, start_ts, include_daily=include_daily)


def _read_douyin_overview_rows(conn, start_ts, end_ts, shop_id):
    # Daily totals use the first local send-attempt time. A retry on a later
    # day and a card-tail dispatch for the same buyer source count once.
    return conn.execute("""
        WITH attempts AS (
            SELECT a.message_key, a.created_at, a.state, a.outgoing_message_id,
                json_extract(a.context_json, '$.platform') AS platform,
                json_extract(a.context_json, '$.shop_id') AS shop,
                json_extract(a.context_json, '$.conversation_id') AS conversation,
                json_extract(a.context_json, '$.source_message_id') AS source
            FROM douyin_attempt_evidence_v1 AS a WHERE a.created_at < ?
        )
        SELECT a.shop, a.conversation, a.source, MIN(a.created_at),
            MAX(CASE WHEN a.state IN ('SENT', 'ANSWER_PRESENT') AND m.status = a.state
                      AND typeof(a.outgoing_message_id) = 'text'
                      AND length(trim(a.outgoing_message_id)) BETWEEN 1 AND 256
                      AND a.outgoing_message_id = trim(a.outgoing_message_id)
                      AND lower(a.outgoing_message_id) NOT IN ('0', '-1', 'null', 'none', 'undefined', 'unknown')
                THEN 1 ELSE 0 END)
        FROM attempts AS a LEFT JOIN reception_messages AS m USING(message_key)
        WHERE a.platform = 'douyin' AND (? IS NULL OR a.shop = ?)
          AND typeof(a.shop) = 'text' AND length(trim(a.shop)) > 0
          AND typeof(a.conversation) = 'text' AND length(trim(a.conversation)) > 0
          AND typeof(a.source) = 'text' AND length(trim(a.source)) > 0
        GROUP BY a.shop, a.conversation, a.source
        HAVING MIN(a.created_at) >= ?
        """, (end_ts, shop_id, shop_id, start_ts)).fetchall()


def overview_message_stats(root: str, start_ts: float, end_ts: float, *, shop=None) -> Dict[str, object]:
    """Read the two local evidence sources in a single SQLite snapshot."""
    if shop is not None and (type(shop) is not tuple or len(shop) != 2 or shop[0] not in OVERVIEW_PLATFORMS
            or not isinstance(shop[1], str) or not shop[1].strip()):
        raise ValueError("verified overview shop required")
    platform, shop_id = shop if shop is not None else (None, None)
    requested = (platform,) if platform else OVERVIEW_PLATFORMS
    path = Path(_db_path(root))
    rows, available = [], []
    try:
        path.stat()
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("BEGIN")
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "pinduoduo" in requested and "reception_receipts_v1" in tables:
                for sid, key, *fields in _read_receipt_rows(conn, start_ts, end_ts,
                                                           platform="pinduoduo", shop_id=shop_id):
                    if sid and key:
                        rows.append((("pinduoduo", str(sid)), ("pinduoduo", key), *fields))
                available.append("pinduoduo")
            if "douyin" in requested and "douyin_attempt_evidence_v1" in tables:
                for sid, conversation, source, created, answered in _read_douyin_overview_rows(
                        conn, start_ts, end_ts, shop_id):
                    rows.append((("douyin", sid), ("douyin", sid, conversation, source),
                                 "CONFIRMED" if answered else "", created, None, None))
                available.append("douyin")
    except FileNotFoundError:
        pass
    except (OSError, sqlite3.Error):
        return {**_summarize_receipts([], start_ts, include_daily=True), "source": "error"}
    stats = _summarize_receipts(rows, start_ts, include_daily=True)
    stats["source"] = "ready" if available else "missing"
    stats["platforms"] = tuple(available)
    stats["missing_platforms"] = tuple(name for name in requested if name not in available)
    return stats


def _summarize_receipts(rows, start_ts, *, include_daily):
    day_index = time.strftime("%Y-%m-%d", time.localtime(start_ts))
    by_hour = [0] * 24
    hour_seen = set()          # (message_key, hour)：同消息跨行只计首见小时桶
    shop_map = {}
    received_keys = set()
    replied_keys = set()
    latencies = {}
    receipt_times = {}
    for row_shop_id, message_key, state, created_at, submitted_at, seen_at in rows:
        if not str(row_shop_id or "").strip() or not message_key:
            continue
        received_keys.add(message_key)
        shop = row_shop_id if isinstance(row_shop_id, tuple) else str(row_shop_id)
        entry = shop_map.setdefault(shop, {"received": set(), "replied": set()})
        entry["received"].add(message_key)
        receipt_time = time.localtime(created_at)
        if time.strftime("%Y-%m-%d", receipt_time) == day_index:
            hour_seen.add((message_key, receipt_time.tm_hour))
        if include_daily:
            receipt_times[message_key] = min(created_at, receipt_times.get(message_key, created_at))
        receipt_state = str(state or "").upper()
        if receipt_state in _ANSWERED_RECEIPT_STATES:
            entry["replied"].add(message_key)
            replied_keys.add(message_key)
        # Historical CONFIRMED receipts prove that the buyer received an answer,
        # while SETTLED_SENT is set from the ledger's verified local send.
        if (receipt_state == "SETTLED_SENT"
                and isinstance(seen_at, (int, float)) and isinstance(submitted_at, (int, float))
                and 0 < seen_at <= submitted_at and math.isfinite(submitted_at)):
            elapsed = submitted_at - seen_at
            latencies[message_key] = min(elapsed, latencies.get(message_key, elapsed))
    for _, hour in hour_seen:
        by_hour[hour] += 1
    by_shop = [(shop, len(v["received"]), len(v["replied"]))
               for shop, v in shop_map.items()]
    by_shop.sort(key=lambda entry: (-entry[2], -entry[1], entry[0]))
    stats = {"by_shop": by_shop, "by_hour": by_hour,
             "received": len(received_keys), "replied": len(replied_keys), "source": "ready",
             "ai_avg_seconds": (round(sum(latencies.values()) / len(latencies), 1)
                                if latencies else None)}
    if include_daily:
        stats["by_day"] = dict(Counter(time.strftime("%Y-%m-%d", time.localtime(ts))
                                       for ts in receipt_times.values()))
    return stats

