"""
数据概览：回复发送统计（OneDesk 1:1 DataOverview 对齐）
========================================================

数据概览页此前只有店铺汇总/算力/待回复趋势（reception_fleet_status 口径），
缺原程序「数据概览」页的回复发送统计卡（矩阵 L224 缺口）。本模块从
reception_auto_reply.sqlite3 的真实发送账本（reception_messages）统计
近 24 小时的发送结果，只读纯函数，库缺失/损坏时返回零值兜底。
"""
import json
import os
import sqlite3
import time
from typing import Dict

SENT_STATUSES = ("SENT",)
PENDING_STATUSES = ("PENDING", "QUEUED", "ARMED", "PREPARING")
FAILED_STATUSES = ("FAILED", "NOT_SENT", "CANCELLED", "EXPIRED")

_WINDOW_SECONDS = 24 * 3600


def _db_path(root: str) -> str:
    return os.path.join(root, "runtime", "reception_auto_reply.sqlite3")


def reply_send_stats(root: str, *, window_seconds: int = _WINDOW_SECONDS) -> Dict[str, int]:
    """近窗口（默认 24h）回复发送统计。

    返回 {sent, pending, failed, total}；total = sent + pending + failed。
    """
    stats = {"sent": 0, "pending": 0, "failed": 0, "total": 0}
    path = _db_path(root)
    if not os.path.exists(path):
        return stats
    try:
        since = time.time() - window_seconds
        conn = sqlite3.connect(path)
        rows = conn.execute(
            "SELECT status, COUNT(*) FROM reception_messages "
            "WHERE updated_at >= ? GROUP BY status", (since,)).fetchall()
        conn.close()
    except Exception:
        return stats
    for status, count in rows:
        status = str(status or "").upper()
        if status in SENT_STATUSES:
            stats["sent"] += int(count)
        elif status in PENDING_STATUSES:
            stats["pending"] += int(count)
        elif status in FAILED_STATUSES:
            stats["failed"] += int(count)
    stats["total"] = stats["sent"] + stats["pending"] + stats["failed"]
    return stats


def confirm_rate(stats: Dict[str, int]) -> int:
    """回复确认率（百分比整数）：已发送 / (已发送+失败)，无样本时 100。"""
    base = stats.get("sent", 0) + stats.get("failed", 0)
    if base <= 0:
        return 100
    return int(round(stats.get("sent", 0) * 100.0 / base))


def stats_summary_line(root: str) -> str:
    """概览页的统计摘要行文本。"""
    stats = reply_send_stats(root)
    return (f"近24h已发送 {stats['sent']} · 待发送 {stats['pending']} · "
            f"失败 {stats['failed']} · 确认率 {confirm_rate(stats)}%")


def shop_message_ranking(root: str, *, window_seconds: int = _WINDOW_SECONDS) -> list:
    """消息排行榜（OneDesk 1:1 DashboardControl「消息排行榜」收/回）。

    返回 [(shop_id, received, replied), ...] 按 replied 降序：
    - replied「回」：reception_receipts_v1 中 confirmed 回执数（真实账本）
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
        rows = conn.execute(
            "SELECT shop_id, "
            "COUNT(DISTINCT CASE WHEN state='confirmed' THEN message_key END), "
            "COUNT(DISTINCT message_key) "
            "FROM reception_receipts_v1 WHERE created_at >= ? GROUP BY shop_id",
            (since,)).fetchall()
        conn.close()
    except Exception:
        return []
    ranking = [(str(shop_id), int(all_keys), int(confirmed_keys))
               for shop_id, confirmed_keys, all_keys in rows
               if str(shop_id or "").strip()]
    ranking.sort(key=lambda entry: (-entry[2], -entry[1], entry[0]))
    return ranking

