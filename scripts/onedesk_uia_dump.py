# -*- coding: utf-8 -*-
"""OneDesk AI.exe 原版 UIA 取证：主窗口控件树 dump（只读，不点击）。

    python -X utf8 scripts/onedesk_uia_dump.py <out.json>

输出控件树：control_type / automation_id / name / class_name / rect /
enabled / depth，用于 G-5（会话分组）与 G-9（快捷回复页）证据比对。
只连接运行中的进程（connect），不启动、不点击、不改配置。
"""
import json
import sys

from pywinauto import Desktop

OUT = sys.argv[1] if len(sys.argv) > 1 else "temp/onedesk-uia/tree.json"


def walk(elem, depth, out, max_depth=14, budget=[6000]):
    if depth > max_depth or budget[0] <= 0:
        return
    try:
        info = elem.element_info
        node = {
            "d": depth,
            "type": info.control_type,
            "auto_id": info.automation_id or "",
            "name": (info.name or "")[:120],
            "cls": info.class_name or "",
        }
        try:
            rect = info.rectangle
            node["rect"] = [rect.left, rect.top, rect.right, rect.bottom]
        except Exception:
            pass
        out.append(node)
        budget[0] -= 1
        for child in elem.children():
            walk(child, depth + 1, out, max_depth, budget)
    except Exception:
        pass


def main():
    desktop = Desktop(backend="uia")
    wins = [w for w in desktop.windows() if "OneDesk" in (w.window_text() or "")]
    if not wins:
        print("NO WINDOW")
        return 1
    win = wins[0]
    out = []
    walk(win, 0, out)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump({"title": win.window_text(), "count": len(out), "tree": out},
                  fh, ensure_ascii=False, indent=1)
    print("dumped", len(out), "nodes ->", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
