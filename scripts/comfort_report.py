# -*- coding: utf-8 -*-
"""人工介入率日报命令行。

用法：
    python scripts/comfort_report.py            # 近 7 天文本报告
    python scripts/comfort_report.py --days 30  # 近 30 天
    python scripts/comfort_report.py --json     # 同时写 runtime/comfort_report_latest.json
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from core.comfort_metrics import daily_stats, render_report  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="人工介入率日报")
    parser.add_argument("--days", type=int, default=7, help="统计天数（默认 7）")
    parser.add_argument("--collect", action="store_true",
                        help="先通过 CDP 采集平台侧待回复积压快照（只读）")
    parser.add_argument("--json", action="store_true", help="写 runtime/comfort_report_latest.json")
    args = parser.parse_args()

    if args.collect:
        from core.comfort_metrics import collect_pending_snapshot
        snaps = collect_pending_snapshot()
        print(f"已采集 {len(snaps)} 个拼多多页面积压快照\n")

    stats = daily_stats(args.days)
    print(render_report(args.days))
    logistics = _logistics_section(args.days)
    if logistics:
        print(logistics)
    quality = _quality_section()
    if quality:
        print(quality)
    if args.json:
        out = PROJECT_ROOT / "runtime" / "comfort_report_latest.json"
        payload = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                   "days": args.days, "stats": stats}
        try:
            from core.logistics_tickets import LogisticsTicketStore
            payload["logistics_tickets"] = LogisticsTicketStore().stats(days=args.days)
        except Exception:
            pass
        try:
            from core.reception_quality import quality_summary
            payload["quality_loop"] = quality_summary()
        except Exception:
            pass
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n已写入 {out}")


def _quality_section() -> str:
    """质检闭环段（B-38）：复核积压 + 策略沉淀；数据源不可用则跳过。"""
    try:
        from core.reception_quality import quality_summary
        summary = quality_summary()
    except Exception:
        return ""
    reviews = summary["risk_reviews"]
    rules = summary["strategy_rules"]
    if reviews["total"] is None and rules["total"] is None:
        return ""
    lines = ["\n质检闭环："]
    if reviews["total"] is not None:
        text = f"  风险复核累计 {reviews['total']} 条（待复核 {reviews['pending']} / 已处理 {reviews['done']}）"
        if reviews["pending"]:
            text += f"，最老待复核 {reviews['oldest_pending_hours']}h"
        lines.append(text)
    if rules["total"] is not None:
        lines.append(f"  沉淀回复规则 {rules['total']} 条（启用 {rules['enabled']}）")
    return "\n".join(lines) if len(lines) > 1 else ""


def _logistics_section(days: int) -> str:
    """物流工单段（P3 统计闭环）；存储不可用时静默跳过。"""
    try:
        from core.logistics_tickets import TYPE_LABELS, LogisticsTicketStore
        report = LogisticsTicketStore().stats(days=days)
    except Exception:
        return ""
    if report["total"] == 0:
        return ""
    lines = [f"\n物流工单（近 {days} 天）：共 {report['total']} 单 · " +
             " / ".join(f"{TYPE_LABELS.get(name, name)} {count}"
                        for name, count in report["by_type"].items())]
    if report["pending_count"]:
        lines.append(f"  待处理 {report['pending_count']} 单（最老 {report['pending_oldest_hours']}h，"
                     f"平均 {report['pending_avg_hours']}h）")
    if report["avg_hours_to_submitted"] is not None:
        lines.append(f"  建单→发群平均 {report['avg_hours_to_submitted']}h")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
