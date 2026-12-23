"""全量回归：按 import 依赖圈定受影响模块 + 并行批处理执行。

    python -X utf8 scripts/run_regression.py [--changed mod1,mod2]
                                            [--batch N] [--timeout T] [--workers N]

默认跑常驻核心回归集（引擎/风格/学习安全/人工队列/知识门禁/服务层）；
--changed 传入本轮改动的模块名，会自动把引用它们的测试文件也纳入。
执行协议与 scripts/verify_parallel.py 一致：模块分批、每批独立子进程
（批内共享进程消除模块级字体/style 注册的重复开销），批失败或超时
自动降级为批内逐模块串行重试，隔离坏模块。

退出码：0 = 全部通过，1 = 有失败模块。
"""
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "_verify_runner.py"
SHOP_CARD_ISOLATION = "tests.test_shop_card_menu_v8_isolated"

# 常驻核心回归（引擎/风格/学习安全/人工队列/知识检索与门禁/服务层）
CORE = {
    "tests.test_reception_reply_engine",
    "tests.test_reception_pdd_engine",
    "tests.test_auto_reply_policy",
    "tests.test_reception_reply_strategies",
    "tests.test_learning_keyword_safety",
    "tests.test_reply_naturalness",
    "tests.test_manual_review_refresh",
    "tests.test_customer_query",
    "tests.test_chat_record_service",
    "tests.test_base_rules_injection",
    "tests.test_base_rule_admin",
    "tests.test_knowledge_cs_filter",
    "tests.test_verify_delivery",
    "tests.test_batch_import_gate",
    "tests.test_check_knowledge_pool",
}


def collect_affected(changed):
    if not changed:
        return set()
    tests_dir = ROOT / "tests"
    affected = set()
    for tf in tests_dir.glob("test_*.py"):
        src = tf.read_text(encoding="utf-8", errors="replace")
        if any(re.search(rf"\b{m}\b", src) for m in changed):
            affected.add("tests." + tf.stem)
    return affected


def all_test_modules():
    """Every test file under tests/ — the default scope for a full run.

    A fixed CORE list silently skipped newly added test files (a whole
    migration landed untested); default to everything instead.
    """
    return {"tests." + p.stem for p in (ROOT / "tests").glob("test_*.py")}


def _read_batch_report(path, modules, *, partial=False):
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if type(rows) is not list:
        return None
    expected = range(1, len(modules)) if partial else (len(modules),)
    if len(rows) not in expected:
        return None
    for row, module in zip(rows, modules):
        if (type(row) is not dict or row.get("module") != module
                or any(type(row.get(key)) is not int or row[key] < 0
                       for key in ("ran", "fail", "error"))):
            return None
    return rows


def run_batch(mods, out_path, timeout):
    cmd = [sys.executable, "-X", "utf8", str(RUNNER), str(out_path), *mods]
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, cwd=str(ROOT),
        )
        if p.returncode == 0 and "RUNNER DONE" in (p.stdout or ""):
            return _read_batch_report(out_path, mods), False
        return None, False
    except subprocess.TimeoutExpired:
        return None, True


def main() -> int:
    if "-h" in sys.argv or "--help" in sys.argv:
        print("用法: python -X utf8 scripts/run_regression.py "
              "[--changed mod1,mod2] [--batch N] [--timeout 秒] [--workers N]")
        print("省略 --changed 时运行全部测试模块。")
        return 0
    changed = set()
    if "--changed" in sys.argv:
        idx = sys.argv.index("--changed")
        if idx + 1 < len(sys.argv):
            changed = {m for m in sys.argv[idx + 1].split(",") if m.strip()}
    timeout = 240
    if "--timeout" in sys.argv:
        tidx = sys.argv.index("--timeout")
        if tidx + 1 < len(sys.argv):
            timeout = int(sys.argv[tidx + 1])
    batch_size = 40
    if "--batch" in sys.argv:
        bidx = sys.argv.index("--batch")
        if bidx + 1 < len(sys.argv):
            batch_size = int(sys.argv[bidx + 1])
    workers = 4
    if "--workers" in sys.argv:
        try:
            workers = int(sys.argv[sys.argv.index("--workers") + 1])
            if workers < 1:
                raise ValueError
        except (IndexError, ValueError):
            print("--workers 需要正整数。", file=sys.stderr)
            return 2
    mods = sorted((CORE | collect_affected(changed)) if changed else all_test_modules())
    print(f"回归模块: {len(mods)} (batch={batch_size}, timeout={timeout}s, workers={workers})", flush=True)
    with tempfile.TemporaryDirectory(prefix="vutide-regression-") as reports:
        return _run_modules(mods, batch_size, timeout, Path(reports), workers=workers)


def _start_batch_groups(batches, out_dir, workers=4):
    # Qt WebEngine tests can each spawn browser subprocesses.
    for offset in range(0, len(batches), workers):
        processes = []
        for index, batch in enumerate(batches[offset:offset + workers], start=offset):
            out = str(out_dir / f"reg_batch{index}.json")
            process = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(RUNNER), out, *batch],
                cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            processes.append((index, batch, out, process))
        yield from processes


def _run_navigation_cases(module, timeout, out_dir):
    # The Qt fixture retains its windows until process exit. Keep each process
    # small while still executing every case registered in the module.
    result = {"module": module, "ran": 0, "fail": 0, "error": 0, "seconds": 0.0, "cases": []}
    try:
        discovery = subprocess.run(
            [sys.executable, "-X", "utf8", str(RUNNER), "--list-cases", module],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, check=True,
        )
        names = json.loads(next(line.removeprefix("RUNNER CASES ") for line in
                                discovery.stdout.splitlines() if line.startswith("RUNNER CASES ")))
        if (not isinstance(names, list) or not names
                or not all(isinstance(name, str) and name.startswith(module + ".") for name in names)
                or len(set(names)) != len(names)):
            raise ValueError("invalid discovered navigation cases")
    except (OSError, subprocess.SubprocessError, StopIteration, ValueError):
        result["error"] = 1
        result["cases"].append({"id": module, "tail": "navigation test discovery failed"})
        return result
    for offset in range(0, len(names), 6):
        group = names[offset:offset + 6]
        rows, _ = run_batch(group, out_dir / f"{module}-{offset}.json", timeout)
        if rows is None:
            result["error"] += 1
            result["cases"].append({"id": group[0], "tail": "navigation test group did not produce a report"})
        else:
            for row in rows:
                for key in ("ran", "fail", "error", "seconds"):
                    result[key] += row[key]
                result["cases"].extend(row.get("cases", []))
                if row["ran"] != 1 and not row["error"]:
                    result["error"] += 1
                    result["cases"].append({"id": row["module"], "tail": "expected one navigation test result"})
        print(f"{module} cases {offset + 1}-{offset + len(group)} complete", flush=True)
    return result


def _run_modules(mods, batch_size, timeout, out_dir, *, workers=4):
    started = time.time()
    payload_all = []
    window_modules = ("tests.test_main_navigation", "tests.test_settings_shell_integration")
    for module in window_modules:
        if module in mods:
            payload_all.append(_run_navigation_cases(module, timeout, out_dir))
    mods = [name for name in mods if name not in window_modules]
    if SHOP_CARD_ISOLATION in mods:
        mods.remove(SHOP_CARD_ISOLATION)
        # This module starts a fresh Qt process for every scenario and scale.
        # Its child processes retain their own per-scenario timeout.
        rows, _ = run_batch([SHOP_CARD_ISOLATION], out_dir / "shop_card_isolation.json", timeout * 4)
        if not rows or not rows[0]["ran"]:
            rows = [{"module": SHOP_CARD_ISOLATION, "ran": 0, "fail": 0, "error": 1,
                     "seconds": 0.0, "cases": [{"id": SHOP_CARD_ISOLATION, "tail": "runner failed"}]}]
        payload_all.extend(rows)
        print(f"{SHOP_CARD_ISOLATION} ran={rows[0]['ran']}", flush=True)
    batches = [mods[i:i + batch_size] for i in range(0, len(mods), batch_size)]
    for bi, batch, out, p in _start_batch_groups(batches, out_dir, workers):
        try:
            code = p.wait(timeout=max(timeout * len(batch) // batch_size * 2, 120))
            payload = _read_batch_report(out, batch) if code == 0 else None
        except subprocess.TimeoutExpired:
            payload = None
        if payload is not None:
            status = "done"
            shared_count = len(payload)
        else:
            # 批超时/异常 → 批内逐模块串行重试（隔离坏模块）
            if p.poll() is None:
                p.kill()
                p.wait()
            payload = _read_batch_report(out, batch, partial=True) or []
            shared_count = len(payload)
            print(f"batch {bi}: 降级串行", flush=True)
            for name in batch[len(payload):]:
                single, _ = run_batch([name], out + ".s", timeout)
                if single:
                    payload += single
                    st = "ok"
                else:
                    payload.append({"module": name, "ran": 0, "fail": 0, "error": 1,
                                    "seconds": 0.0,
                                    "cases": [{"id": name, "tail": "runner failed"}]})
                    st = "err"
                print(f"  {name}: {st}", flush=True)
            status = "serial"
        ran = sum(e["ran"] for e in payload)
        # 批失败模块单跑复核：批内共享进程会有文件句柄/sqlite 连接等
        # 状态泄漏（前序模块未释放 → 后序模块 TemporaryDirectory 清理
        # 报 WinError 32）。单跑绿 = 批内干扰，按通过计；单跑红 = 真失败。
        for e in [x for x in payload[:shared_count] if x["fail"] or x["error"]]:
            single, _ = run_batch([e["module"]], out + ".r", timeout)
            if single and not (single[0]["fail"] or single[0]["error"]):
                print(f"  [flaky-in-batch] {e['module']}: 单跑绿 → 批内干扰，按通过计",
                      flush=True)
                payload[payload.index(e)] = single[0]
            else:
                print(f"  [real-fail] {e['module']}: 单跑仍红", flush=True)
        payload_all += payload
        ran = sum(e["ran"] for e in payload)
        print(f"batch {bi} [{status}] ran={ran}", flush=True)

    total = sum(e["ran"] for e in payload_all)
    total_sec = sum(e.get("seconds", 0.0) for e in payload_all)
    failed = [e for e in payload_all if e["fail"] or e["error"]]
    for e in failed:
        print(f"\n[FAIL] {e['module']} ran={e['ran']} F={e['fail']} E={e['error']}")
        for c in e.get("cases", [])[:3]:
            print(f"  ## {c['id'][:80]}")
            print(f"     {c['tail'][:170]}")
    top = sorted(payload_all, key=lambda e: -e.get("seconds", 0.0))[:8]
    print("\n最慢模块:")
    for e in top:
        print(f"  {e.get('seconds', 0):7.2f}s  {e['module']}")
    minutes = (time.time() - started) / 60
    print(f"\n模块 {len(payload_all)} | 用例 {total} (净跑 {total_sec:.0f}s) "
          f"| 失败模块 {len(failed)} | 墙钟 {minutes:.1f} min")
    print("RESULT:", "ALL OK" if not failed else f"FAILED: {[e['module'] for e in failed][:10]}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
