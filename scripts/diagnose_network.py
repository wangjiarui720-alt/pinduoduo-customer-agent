# -*- coding: utf-8 -*-
"""网络诊断 CLI：python -X utf8 scripts/diagnose_network.py [--json]

体检 LLM API / JEV API / 外网连通 / 本地数据库，任何 unreachable/error
退出码 1（not_configured 只算 WARN）。结果同时写
runtime/network_diagnosis_latest.json 便于人工留存。
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.network_diagnostics import run_diagnosis  # noqa: E402

STATUS_LABELS = {"ok": "正常", "unreachable": "不可达", "not_configured": "未配置",
                 "error": "异常"}


def main() -> int:
    parser = argparse.ArgumentParser(description="网络诊断")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    report = run_diagnosis()
    payload = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), **report}
    out_path = ROOT / "runtime" / "network_diagnosis_latest.json"
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    except Exception as exc:
        print(f"[WARN] 报告写盘失败: {type(exc).__name__}: {exc}")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("网络诊断报告")
        for check in report["checks"]:
            latency = check.get("latency_ms")
            latency_text = f" {latency}ms" if latency is not None else ""
            print(f"  [{STATUS_LABELS.get(check['status'], check['status'])}] "
                  f"{check['name']}{latency_text}  {check['detail']}")
        if not report["healthy"]:
            summary = "部分项目检测未通过"
        elif any(check["status"] == "not_configured" for check in report["checks"]):
            summary = "有未配置项"
        else:
            summary = "各项检测通过"
        print(summary)
    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
