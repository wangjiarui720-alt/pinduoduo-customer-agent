# -*- coding: utf-8 -*-
"""死代码候选的动态引用核验（字符串 import / importlib / 配置引用）。"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
targets = [
    "titan_ws_parser", "cdp_poller", "cdp_network_listener", "base_service",
    "cdp_reconciliation", "cdp_ws_listener", "dom_auto_reply",
    "message_watchdog", "service_providers", "platform_brand",
]
files = [
    p for p in ROOT.rglob("*.py")
    if "tests" not in p.parts and ".venv" not in p.parts and "temp" not in p.parts
    and p.name not in ("_dead_check.py",)
]
for o in targets:
    hits = []
    for p in files:
        try:
            s = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if re.search(r"['\"]" + o + r"['\"]", s) or re.search(r"\bimport\s+" + o + r"\b", s):
            hits.append(str(p.relative_to(ROOT)))
    print(o, "->", hits[:4] if hits else "NO REF AT ALL (dead)")
