# -*- coding: utf-8 -*-
"""spec hiddenimports 有效性核验 + 目录存在性。"""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for d in ("database", "bridge", "utils", "config.py"):
    print(d, "exists:", (ROOT / d).exists())
s = (ROOT / "scripts" / "agent_customer.spec").read_text(encoding="utf-8", errors="replace")
mods = re.findall(r"['\"]([\w\.]+)['\"]", s)
missing = []
for m in mods:
    p = ROOT / m.replace(".", os.sep)
    if not (p.with_suffix(".py")).exists() and not p.is_dir():
        missing.append(m)
print("spec 引用", len(mods), "个; 不存在:", missing)
