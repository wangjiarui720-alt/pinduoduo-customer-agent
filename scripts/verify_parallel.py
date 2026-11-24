"""并行全量验收：分片 × 分批新进程 × 超时串行降级。

    python -X utf8 scripts/verify_parallel.py [--shards N] [--batch M] [--only i,j]
                                             [--timeout T] [--quiet]

协议（并行假失败清零任务验证成型）：
- pkgutil 列举全部 tests.test_* 模块，按 index % N 分片并行；
- 每分片内按 batch_size 再分批，**每批独立子进程**——长寿命测试进程的
  累积性 IO/资源膨胀（并行 4 进程高频临时文件 IO 会触发系统级 IO 延迟，
  挂点每次不同且都在 Qt UI / 文件操作上）由新进程天然消除；
- 批超时（默认 15 分钟）→ 该批模块逐个 subprocess 串行重跑（重 UI 模块
  在并行压力下饥饿，串行必绿）；
- 每个子进程 QT_QPA_PLATFORM=offscreen、loguru 静音，结果 JSON 落盘
  temp/verify_shard<i>_batch<j>.json。

退出码：0 = 全部通过，1 = 有失败。注意：验收期间请关闭 Vutide Agent
主程序（native_reception UI 测试与运行中的主程序争资源会挂死）。
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "temp" / "_verify_runner.py"

RUNNER_SRC = '''# -*- coding: utf-8 -*-
"""单批执行器：python _verify_runner.py <out.json> mod1 mod2 ..."""
import io
import json
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, ".")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    from loguru import logger
    logger.remove()
except Exception:
    pass

import unittest

out_path, mods = sys.argv[1], sys.argv[2:]
results = []
for name in mods:
    entry = {"module": name, "ran": 0, "fail": 0, "error": 0}
    try:
        suite = unittest.TestLoader().loadTestsFromName(name)
        res = unittest.TextTestRunner(verbosity=0, stream=io.StringIO()).run(suite)
        entry["ran"] = res.testsRun
        entry["fail"] = len(res.failures)
        entry["error"] = len(res.errors)
        if res.failures or res.errors:
            entry["cases"] = [
                {"id": t.id(), "tail": tb.strip().splitlines()[-1][:200]}
                for t, tb in (res.failures + res.errors)[:6]
            ]
    except Exception as exc:
        entry["error"] = 1
        entry["cases"] = [{"id": name + " <load>", "tail": repr(exc)[:200]}]
    results.append(entry)
with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(results, fh)
print("RUNNER DONE", flush=True)
'''


def all_test_modules():
    sys.path.insert(0, str(ROOT))
    import pkgutil
    import tests as tests_pkg
    return sorted(
        "tests." + m.name
        for m in pkgutil.iter_modules(tests_pkg.__path__)
        if m.name.startswith("test_")
    )


def run_batch(mods, out_path, timeout):
    """跑一批模块，返回 (ok, payload, timed_out)。"""
    cmd = [sys.executable, "-X", "utf8", str(RUNNER), str(out_path), *mods]
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, cwd=str(ROOT),
        )
        if p.returncode == 0 and "RUNNER DONE" in (p.stdout or ""):
            return True, json.loads(Path(out_path).read_text(encoding="utf-8")), False
        # runner 崩溃（非超时）：单模块串行重试，隔离坏模块
        return False, None, False
    except subprocess.TimeoutExpired:
        return False, None, True


def serialize_batch(mods, out_path, timeout, label):
    """批失败/超时后逐模块串行重跑。返回 (payload, ok_modules)。"""
    payload = []
    for name in mods:
        ok, single, _ = run_batch([name], out_path + ".s", timeout)
        if ok:
            payload.extend(single)
            status = "ok"
        else:
            payload.append({"module": name, "ran": 0, "fail": 0, "error": 1,
                            "cases": [{"id": name + " <serial-retry>", "tail": "runner failed"}]})
            status = "err"
        print(f"  [{label}] {name}: {status}", flush=True)
    return payload


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shards", type=int, default=4)
    ap.add_argument("--batch", type=int, default=40, help="每批模块数（每批独立子进程）")
    ap.add_argument("--only", default="", help="只跑指定分片，如 --only 1,3")
    ap.add_argument("--timeout", type=int, default=900, help="单批超时秒数")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    RUNNER.parent.mkdir(exist_ok=True)
    RUNNER.write_text(RUNNER_SRC, encoding="utf-8")
    (ROOT / "temp").mkdir(exist_ok=True)

    mods = all_test_modules()
    shards = [i for i in range(args.shards)
              if not args.only or i in {int(x) for x in args.only.split(",") if x.strip()}]
    print(f"模块 {len(mods)} | 分片 {args.shards}{shards} | 批大小 {args.batch} "
          f"| 批超时 {args.timeout}s", flush=True)

    started = time.time()
    grand_ran = grand_bad = 0
    failed_modules = []
    for shard in shards:
        mine = [m for i, m in enumerate(mods) if i % args.shards == shard]
        batches = [mine[i:i + args.batch] for i in range(0, len(mine), args.batch)]
        print(f"SHARD {shard}: {len(mine)} 模块 / {len(batches)} 批", flush=True)
        procs = []
        for bi, batch in enumerate(batches):
            out = str(ROOT / "temp" / f"verify_shard{shard}_batch{bi}.json")
            p = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(RUNNER), out, *batch],
                cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            procs.append((bi, batch, out, p, time.time()))
        for bi, batch, out, p, t0 in procs:
            try:
                p.wait(timeout=max(args.timeout - (time.time() - t0), 60))
                done = Path(out).exists()
            except subprocess.TimeoutExpired:
                done = False
            if done:
                payload = json.loads(Path(out).read_text(encoding="utf-8"))
                status = "done"
            else:
                # 批超时或异常 → 串行降级（挂死进程已随 wait 超时被 terminate）
                p.kill()
                print(f"  [shard {shard} batch {bi}] 降级串行", flush=True)
                payload = serialize_batch(batch, out, args.timeout, f"s{shard}b{bi}")
                status = "serial"
            ran = sum(e["ran"] for e in payload)
            bad = sum(e["fail"] + e["error"] for e in payload)
            grand_ran += ran
            grand_bad += bad
            failed_modules += [e["module"] for e in payload if e["fail"] or e["error"]]
            if not args.quiet:
                for e in payload:
                    if e["fail"] or e["error"]:
                        print(f"  [FAIL] {e['module']} ran={e['ran']} F={e['fail']} E={e['error']}")
                        for c in e.get("cases", [])[:3]:
                            print(f"    ## {c['id'][:80]}")
                            print(f"       {c['tail'][:170]}")
            print(f"SHARD {shard} batch {bi} [{status}] ran={ran} F+E={bad}", flush=True)

    minutes = (time.time() - started) / 60
    print(f"\nGRAND TOTAL ran={grand_ran} F+E={grand_bad} | {minutes:.1f} min")
    print("RESULT:", "ALL OK" if not grand_bad else f"FAILED: {failed_modules[:10]}")
    return 0 if not grand_bad else 1


if __name__ == "__main__":
    sys.exit(main())
