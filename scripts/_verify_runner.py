# -*- coding: utf-8 -*-
"""单批测试执行器（verify_parallel / run_regression 共用）。

    python -X utf8 scripts/_verify_runner.py <out.json> tests.mod1 tests.mod2 ...

每模块独立 TextTestRunner，结果 JSON 落盘；单模块加载失败记为 1 个
error 而不中断整批。批内共享进程是刻意设计——全量并行验收验证过
（批过长才有累积 IO 风险，由调用方的批大小与超时串行降级兜底）。
"""
import io
import json
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    from loguru import logger
    logger.remove()
except Exception:
    pass

import time as _time

import unittest

if len(sys.argv) == 3 and sys.argv[1] == "--list-cases":
    def case_ids(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                yield from case_ids(item)
            else:
                yield item.id()

    suite = unittest.defaultTestLoader.loadTestsFromName(sys.argv[2])
    print("RUNNER CASES " + json.dumps(list(case_ids(suite))), flush=True)
    sys.exit(0)

out_path, mods = sys.argv[1], sys.argv[2:]
results = []
for name in mods:
    entry = {"module": name, "ran": 0, "fail": 0, "error": 0, "seconds": 0.0}
    t0 = _time.time()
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
    entry["seconds"] = round(_time.time() - t0, 2)
    results.append(entry)
    # Keep the completed prefix available if a later UI test hangs or crashes.
    with open(out_path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(results, fh)
    os.replace(out_path + ".tmp", out_path)
print("RUNNER DONE", flush=True)
