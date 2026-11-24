# -*- coding: utf-8 -*-
"""覆盖率缺口静态扫描：找从未被任何测试引用的产品模块。

    python -X utf8 scripts/coverage_gaps.py

方法：产品目录（core/ ui/ Channel/ 及其子包，排除 _archive）下每个
.py 模块，检查其名字是否出现在任意 tests/test_*.py 文本中。0 引用 =
测试盲区。静态近似，不衡量行覆盖率，但能以极低成本暴露「整个模块
无测试触碰」的大缺口。

零引用 ≠ 死代码：需再做两步甄别——①全仓 rglob（含子包/Channel/，
排除 _archive/temp/scripts）找 importer；②importer 自身是否被测试
间接覆盖。教训：只扫 core/ui 顶层会漏 database/__init__、ui/auto_reply/
子包与 Channel/ 的引用，导致误删（见 2026-11-24 死代码误删回归）。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def product_modules():
    mods = []
    for base in ("core", "ui", "Channel"):
        for p in (ROOT / base).rglob("*.py"):
            parts = p.relative_to(ROOT).parts
            if "_archive" in parts or any(x.startswith("__pycache") for x in parts):
                continue
            if p.stem == "__init__":
                mod = ".".join(parts[:-1])
            else:
                mod = ".".join(list(parts[:-1]) + [p.stem])
            if mod and not mod.startswith("_"):
                lines = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
                mods.append((mod, lines))
    return sorted(set(mods))


def main() -> int:
    tests_src = {
        p.stem: p.read_text(encoding="utf-8", errors="replace")
        for p in (ROOT / "tests").glob("test_*.py")
    }
    haystack = "\n".join(tests_src.values())

    rows = []
    for mod, lines in product_modules():
        short = mod.split(".")[-1]
        n = len(re.findall(rf"\b{re.escape(short)}\b", haystack))
        rows.append((n, mod, lines))

    orphans = [(mod, lines) for n, mod, lines in rows if n == 0]
    orphans.sort(key=lambda x: -x[1])
    print(f"产品模块 {len(rows)} | 测试文件 {len(tests_src)}")
    print(f"\n== 零引用模块（测试盲区）{len(orphans)} 个 ==")
    for mod, lines in orphans:
        print(f"  {lines:5d} 行  {mod}")
    single = [(mod, lines) for n, mod, lines in rows if n == 1]
    single.sort(key=lambda x: -x[1])
    print(f"\n== 单一引用模块 {len(single)} 个（可能仅 runner 引用，未逐条核验）==")
    for mod, lines in single[:15]:
        print(f"  {lines:5d} 行  {mod}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
