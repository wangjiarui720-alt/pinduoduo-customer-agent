"""Read-only V2.0.1 Decision inspection and recent-sample report.

Example:
  python -m Decision.analysis --db temp/channel_shop.db --limit 1000
  python -m Decision.analysis --db temp/channel_shop.db --show-messages --limit 20
  python -m Decision.analysis --db temp/channel_shop.db --sample-out sample.csv
  python -m Decision.analysis --db temp/channel_shop.db --labels reviewed.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sqlite3
from collections import Counter
from pathlib import Path

CATEGORIES = ("normal_inquiry", "aftersale", "complaint", "review_risk")


def connect_read_only(path: str) -> sqlite3.Connection:
    resolved = Path(path).resolve(strict=True)
    connection = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def load_recent(connection: sqlite3.Connection, limit: int = 1000) -> list[dict]:
    if "decision_events" not in _tables(connection):
        return []
    has_input = "decision_input_observations" in _tables(connection)
    has_action = "agent_action_logs" in _tables(connection)
    input_join = "LEFT JOIN decision_input_observations i ON i.event_id=d.event_id" if has_input else ""
    action_join = "LEFT JOIN agent_action_logs a ON a.source_event_id=d.event_id" if has_action else ""
    message_col = "i.message_text" if has_input else "NULL"
    reason_col = "i.fallback_reason" if has_input else "NULL"
    status_col = "a.execution_status" if has_action else "NULL"
    result_col = "a.result_code" if has_action else "NULL"
    query = f"""
        SELECT d.event_id, d.shop_id, d.buyer_id, d.source_message_id,
               d.category, d.confidence, d.evidence_json, d.risk_tags_json,
               d.recommended_action, d.policy_version, d.created_at,
               {message_col} AS message_text, {reason_col} AS fallback_reason,
               {status_col} AS execution_status, {result_col} AS result_code
        FROM (SELECT * FROM decision_events ORDER BY created_at DESC, id DESC LIMIT ?) d
        {input_join} {action_join}
        ORDER BY d.created_at DESC, d.id DESC
    """
    return [dict(row) for row in connection.execute(query, (max(1, min(int(limit), 100000)),))]


def load_labels(path: str | None) -> dict[str, str]:
    if not path:
        return {}
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = csv.DictReader(handle)
        if not {"event_id", "gold_category"}.issubset(rows.fieldnames or ()):
            raise ValueError("标注文件需要 event_id,gold_category 两列")
        return {row["event_id"]: row["gold_category"] for row in rows if row.get("gold_category") in CATEGORIES}


def summarize(rows: list[dict], labels: dict[str, str] | None = None) -> dict:
    labels = labels or {}
    counts = Counter(row["category"] for row in rows)
    fallback = [row for row in rows if row["fallback_reason"] or str(row["result_code"] or "").startswith("fallback_")]
    completed = [row for row in rows if row["execution_status"] in ("executed", "failed")]
    marked = [(row, labels[row["event_id"]]) for row in rows if row["event_id"] in labels]
    correct = sum(row["category"] == gold for row, gold in marked)
    return {
        "sample_size": len(rows),
        "category_counts": {name: counts[name] for name in CATEGORIES},
        "fallback_count": len(fallback),
        "fallback_rate_all": len(fallback) / len(rows) if rows else None,
        "fallback_rate_completed": len(fallback) / len(completed) if completed else None,
        "fallback_reasons": dict(Counter(row["fallback_reason"] or "unknown" for row in fallback)),
        "missing_message_count": sum(row["message_text"] is None for row in rows),
        "missing_action_count": sum(row["execution_status"] is None for row in rows),
        "pending_count": sum(row["execution_status"] == "suggested" for row in rows),
        "labeled_count": len(marked),
        "labeled_correct": correct,
        "sample_accuracy": correct / len(marked) if marked else None,
    }


def sample_for_review(rows: list[dict], size: int = 100) -> list[dict]:
    """Deterministic category-stratified sample for human labeling."""
    randomizer = random.Random(202001)
    groups = {category: [row for row in rows if row["category"] == category] for category in CATEGORIES}
    selected: list[dict] = []
    target = min(size, len(rows))
    for category in CATEGORIES:
        group = groups[category]
        selected.extend(randomizer.sample(group, min(len(group), target // len(CATEGORIES))))
    remaining = [row for row in rows if row not in selected]
    selected.extend(randomizer.sample(remaining, min(len(remaining), target - len(selected))))
    return selected


def write_sample(path: str, rows: list[dict]) -> None:
    columns = ("event_id", "shop_id", "buyer_id", "source_message_id", "message_text",
               "category", "confidence", "evidence", "fallback_reason", "execution_status", "gold_category")
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "event_id": row["event_id"], "shop_id": row["shop_id"],
                "buyer_id": row["buyer_id"], "source_message_id": row["source_message_id"],
                "message_text": row["message_text"] or "", "category": row["category"],
                "confidence": row["confidence"],
                "evidence": "；".join(json.loads(row["evidence_json"] or "[]")),
                "fallback_reason": row["fallback_reason"] or "",
                "execution_status": row["execution_status"] or "", "gold_category": "",
            })


def render_report(stats: dict, chat_record_count: int | None = None) -> str:
    def percent(value):
        return "暂无可计算样本" if value is None else f"{value:.1%}"

    lines = [
        "# V2.0.1 Decision 最近记录分析", "",
        f"- Decision 样本数：{stats['sample_size']}（最多最近 1000 条）",
        f"- 普通咨询：{stats['category_counts']['normal_inquiry']}",
        f"- 售后：{stats['category_counts']['aftersale']}",
        f"- 投诉：{stats['category_counts']['complaint']}",
        f"- 评价风险：{stats['category_counts']['review_risk']}",
        f"- fallback 次数：{stats['fallback_count']}",
        f"- fallback 比例（全部 Decision）：{percent(stats['fallback_rate_all'])}",
        f"- fallback 比例（已完成动作）：{percent(stats['fallback_rate_completed'])}",
        f"- fallback 原因：{stats['fallback_reasons']}",
        f"- 缺少精确消息关联：{stats['missing_message_count']}",
        f"- 缺少动作日志：{stats['missing_action_count']}",
        f"- 未完成动作：{stats['pending_count']}",
        f"- 人工标注：{stats['labeled_count']} 条，正确 {stats['labeled_correct']} 条",
        f"- 抽样准确率：{percent(stats['sample_accuracy'])}", "",
        "说明：置信度不是准确率。准确率只根据人工填写的 gold_category 计算。",
    ]
    if chat_record_count is not None:
        lines.insert(3, f"- 现有 chat_records 总数：{chat_record_count}（不能当作 Decision 样本）")
    if stats["sample_size"] < 1000:
        lines.extend(("", "当前 Decision 记录不足 1000 条，需继续积累后再评估稳定性。"))
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="只读查看 Decision 影子数据")
    parser.add_argument("--db", required=True, help="现有 SQLite 数据库路径")
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--show-messages", action="store_true", help="在终端显示客户身份、原消息与判断")
    parser.add_argument("--sample-out", help="导出含原消息的人工标注 CSV；请保存在受控目录")
    parser.add_argument("--sample-size", type=int, default=100)
    parser.add_argument("--labels", help="已填 gold_category 的标注 CSV")
    parser.add_argument("--report-out", help="保存汇总 Markdown 报告")
    args = parser.parse_args()
    with connect_read_only(args.db) as connection:
        rows = load_recent(connection, args.limit)
        tables = _tables(connection)
        chat_count = connection.execute("SELECT count(*) FROM chat_records").fetchone()[0] if "chat_records" in tables else None
    stats = summarize(rows, load_labels(args.labels))
    report = render_report(stats, chat_count)
    print(report)
    if args.report_out:
        Path(args.report_out).write_text(report, encoding="utf-8")
    if args.sample_out:
        write_sample(args.sample_out, sample_for_review(rows, args.sample_size))
    if args.show_messages:
        for row in rows:
            print(json.dumps({
                "event_id": row["event_id"], "shop_id": row["shop_id"],
                "buyer_id": row["buyer_id"], "message": row["message_text"],
                "category": row["category"], "confidence": row["confidence"],
                "evidence": json.loads(row["evidence_json"] or "[]"),
                "fallback_reason": row["fallback_reason"],
                "action_status": row["execution_status"], "result": row["result_code"],
            }, ensure_ascii=False))


if __name__ == "__main__":
    main()
