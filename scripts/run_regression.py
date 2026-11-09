"""全量回归：按 import 依赖圈定受影响模块 + subprocess 顺序跑。

    python -X utf8 scripts/run_regression.py [--changed mod1,mod2]

默认跑常驻核心回归集（引擎/风格/学习安全/人工队列/知识门禁/服务层）；
--changed 传入本轮改动的模块名，会自动把引用它们的测试文件也纳入。
退出码：0 = 全部通过，1 = 有失败模块。
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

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


def main() -> int:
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
    mods = sorted((CORE | collect_affected(changed)) if changed else all_test_modules())
    print(f"回归模块: {len(mods)} (timeout={timeout}s)", flush=True)
    results = []
    for m in mods:
        print(f"[run] {m}", flush=True)
        try:
            p = subprocess.run([sys.executable, "-X", "utf8", "-m", "unittest", m],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout, cwd=str(ROOT))
            out = (p.stdout or "") + (p.stderr or "")
            ran = re.search(r"Ran (\d+) tests?", out)
            ok = p.returncode == 0 and "OK" in out
            results.append((m, int(ran.group(1)) if ran else 0, ok))
        except subprocess.TimeoutExpired:
            out = f"timeout after {timeout}s"
            results.append((m, 0, False))
        if not results[-1][2]:
            print(f"\n[FAIL] {m}")
            print("\n".join(l for l in out.splitlines() if l.strip())[-1500:], flush=True)

    total = sum(r for _m, r, _ok in results)
    failed = [m for m, _r, ok in results if not ok]
    print(f"\n模块 {len(results)} | 用例 {total} | 失败模块 {len(failed)}")
    print("RESULT:", "ALL OK" if not failed else f"FAILED: {failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
