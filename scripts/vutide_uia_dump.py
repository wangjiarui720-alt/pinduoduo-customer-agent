# -*- coding: utf-8 -*-
"""本项目主窗口 UIA 取证（真机验证 G-10 第一步）。"""
import json
import sys

from pywinauto import Desktop

OUT = sys.argv[1] if len(sys.argv) > 1 else "temp/onedesk-uia/vutide_tree.json"
TITLE = sys.argv[2] if len(sys.argv) > 2 else "Vutide Agent"


def walk(elem, depth, out, max_depth=14, budget=[5000]):
    if depth > max_depth or budget[0] <= 0:
        return
    try:
        info = elem.element_info
        node = {"d": depth, "type": info.control_type,
                "auto_id": (info.automation_id or "")[:60],
                "name": (info.name or "")[:150],
                "cls": (info.class_name or "")[:50]}
        try:
            r = info.rectangle
            node["rect"] = [r.left, r.top, r.right, r.bottom]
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
    wins = [w for w in desktop.windows() if TITLE in (w.window_text() or "")]
    if not wins:
        print("NO WINDOW:", TITLE)
        return 1
    win = wins[0]
    out = []
    walk(win, 0, out)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump({"title": win.window_text(), "count": len(out), "tree": out},
                  fh, ensure_ascii=False, indent=1)
    print("dumped", len(out), "->", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
