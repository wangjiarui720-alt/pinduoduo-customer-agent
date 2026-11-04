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
    if args.json:
        out = PROJECT_ROOT / "runtime" / "comfort_report_latest.json"
        payload = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                   "days": args.days, "stats": stats}
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n已写入 {out}")


if __name__ == "__main__":
    main()
