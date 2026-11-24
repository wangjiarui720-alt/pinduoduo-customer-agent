# -*- coding: utf-8 -*-
"""本店接待开关状态读取与开启（用户授权的真机操作）。"""
import sys
import time

from pywinauto import Desktop

TITLE = "Vutide Agent"


def main():
    desktop = Desktop(backend="uia")
    wins = [w for w in desktop.windows() if TITLE in (w.window_text() or "")]
    if not wins:
        print("NO WINDOW")
        return 1
    win = wins[0]

    targets = {}
    for ctrl in win.descendants():
        try:
            name = ctrl.window_text() or ""
        except Exception:
            continue
        if name in ("本店接待启停", "AI 生成", "JVE 辅助") and name not in targets:
            try:
                targets[name] = (ctrl, ctrl.get_toggle_state(), ctrl.rectangle())
            except Exception:
                pass

    for name, (ctrl, state, rect) in targets.items():
        print("%s: toggle=%s rect=%s" % (name, state, (rect.left, rect.top, rect.right, rect.bottom)))

    for name in ("本店接待启停", "AI 生成"):
        if name in targets:
            ctrl, state, _ = targets[name]
            if state == 0:  # unchecked
                print("clicking:", name)
                ctrl.toggle()
                time.sleep(2)
                try:
                    print("after:", ctrl.window_text(), ctrl.get_toggle_state())
                except Exception:
                    pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
