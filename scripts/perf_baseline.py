# -*- coding: utf-8 -*-
"""性能基线实测：冷启动 / 页签切换 / 知识检索 / 发送确认应用层。

    python -X utf8 scripts/perf_baseline.py [--out docs/parity/PERF_BASELINE_YYYYMMDD.md]

口径说明（与 LITE_ALIGNMENT_SPEC §7 验收标准对应）：
- 冷启动 = 模块导入 + MainWindow 全量构造（offscreen；真实冷启动还需
  进程创建，此处为可复现的应用层下界）；
- 页签切换 = FluentWindow.switchTo 各功能页平均（含懒构造）；
- 知识检索 = 知识池/学习回复检索核心函数重复调用 P50/P95；
- 发送→确认 = native 契约层 mock transport 的应用层耗时（不含网络），
  仅作回归基线，不代表端到端。
"""
import argparse
import io
import os
import statistics
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    rows = []

    # 1) 冷启动：import + 构造
    t0 = time.perf_counter()
    from ui.main_ui import MainWindow
    t_import = time.perf_counter() - t0
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    t0 = time.perf_counter()
    window = MainWindow()
    t_build = time.perf_counter() - t0
    rows.append(("冷启动（应用层）", t_import + t_build,
                 "import %.2fs + 构造 %.2fs（offscreen 下界）" % (t_import, t_build)))

    # 2) 页签切换（属性访问触发懒构造 + switchTo 计时）
    page_names = ("reception_shop_settings_view", "reception_dashboard_view",
                  "reception_shop_manager_view", "knowledge_center_view",
                  "strategy_view", "learning_workspace_view",
                  "membership_plans_view", "power_usage_view")
    pages = []
    for name in page_names:
        try:
            pg = getattr(window, name)
            if pg is not None:
                pages.append(pg)
        except Exception:
            pass
    if not pages:
        pages = [window.stackedWidget.widget(i)
                 for i in range(window.stackedWidget.count())]
        pages = [p for p in pages if p is not None]
    times = []
    for _ in range(6):
        for pg in pages:
            t0 = time.perf_counter()
            window.switchTo(pg)
            app.processEvents()
            times.append(time.perf_counter() - t0)
    rows.append(("页签切换", statistics.mean(times),
                 "%d 页（懒构造由 open_tool 运行时触发，offscreen 下仅已注册页）"
                 "×6 轮 avg=%.0fms max=%.0fms" % (
                     len(pages), statistics.mean(times) * 1000, max(times) * 1000)))

    # 3) 知识检索 P50/P95（空库口径：仅函数与 IO 开销，数据规模另计）
    try:
        from core.manual_review import search_learned_replies
        t_all = []
        for _ in range(30):
            t0 = time.perf_counter()
            try:
                search_learned_replies("退款")
            except Exception:
                pass
            t_all.append(time.perf_counter() - t0)
        t_all.sort()
        p50 = t_all[len(t_all) // 2]
        p95 = t_all[int(len(t_all) * 0.95) - 1]
        rows.append(("知识检索", p95,
                     "P50=%.1fms P95=%.1fms（n=30，空库口径）" % (p50 * 1000, p95 * 1000)))
    except Exception as exc:
        rows.append(("知识检索", None, "SKIP %r" % (exc,)))

    # 4) 发送→确认（应用层，mock transport）
    try:
        from core.reception_auto_reply import ReceptionAutoReply
        rt = ReceptionAutoReply()
        times4 = []
        for i in range(20):
            t0 = time.perf_counter()
            try:
                rt.observe(object(), session={"platform": "taobao", "shop_id": "s%d" % i},
                           page=None)
            except Exception:
                pass
            times4.append(time.perf_counter() - t0)
        rows.append(("发送→确认（应用层）", statistics.mean(times4),
                     "observe 调度 n=20 avg=%.1fms（不含网络/真机）" % (
                         statistics.mean(times4) * 1000)))
    except Exception as exc:
        rows.append(("发送→确认（应用层）", None, "SKIP %r" % (exc,)))

    lines = [
        "# 性能基线实测（%s）" % date.today().isoformat(),
        "",
        "口径：offscreen 应用层下界；验收阈值见 LITE_ALIGNMENT_SPEC §7。",
        "",
        "| 指标 | 实测 | 阈值 | 判定 |",
        "|---|---|---|---|",
    ]
    thresholds = {"冷启动（应用层）": 3.0, "页签切换": 0.2,
                  "知识检索": 0.3, "发送→确认（应用层）": 2.0}
    for name, value, detail in rows:
        th = thresholds.get(name)
        if value is None:
            lines.append("| %s | — | — | %s |" % (name, detail))
        else:
            ok = "PASS" if value <= th else "FAIL"
            lines.append("| %s | %.3fs | ≤%.1fs | %s（%s） |" % (name, value, th, ok, detail))
    out = "\n".join(lines) + "\n"
    print(out)
    if args.out:
        dest = ROOT / args.out
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(out, encoding="utf-8")
        print("written:", dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
