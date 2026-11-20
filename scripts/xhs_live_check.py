# -*- coding: utf-8 -*-
"""小红书 Eva 客服工作台 —— 端到端实况工具。

用途：在正式接入 fleet 之前，直接验证「读会话 / 读消息 / 发消息」链路，
也可作为日常排障与人工值守的辅助工具。

前提：千帆客服工作台已启动且已登录（本工具会自动发现其调试端口，
      若未开启调试端口则不擅自重启客户端）。

用法：
    python scripts/xhs_live_check.py status          # 显示客户端、会话、未回复消息
    python scripts/xhs_live_check.py watch [秒]      # 轮询并打印新出现的买家消息
    python scripts/xhs_live_check.py send "要发送的文本"
    python scripts/xhs_live_check.py raw "<js表达式>"  # 临时取页面数据（排障用）
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from core import reception_xiaohongshu_cdp as xhs  # noqa: E402


def _client() -> xhs.EvaCdpClient:
    endpoint = xhs.ensure_endpoint(launch_if_missing=False)
    return xhs.EvaCdpClient(endpoint.port)


def cmd_status() -> int:
    with _client() as client:
        snap = client.snapshot()
    print("店铺:", snap.get("title"))
    print("地址:", snap.get("url"))
    print("会话数:", len(snap.get("conversations") or []))
    for conv in (snap.get("conversations") or [])[:20]:
        flag = "*" if conv.get("active") else " "
        print("  %s %s | %s" % (flag, conv.get("buyer") or "(无昵称)",
                                (conv.get("preview") or "")[:50]))
    msgs = snap.get("messages") or []
    print("-" * 60)
    print("当前会话消息 %d 条（最新 10 条）：" % len(msgs))
    for msg in msgs[-10:]:
        who = "客服" if msg.get("outbound") else ("系统" if msg.get("system") else "买家")
        stamp = time.strftime("%H:%M", time.localtime((msg.get("timestamp") or 0) / 1000.0)) \
            if msg.get("timestamp") else "--:--"
        print("  [%s] %-4s %s" % (stamp, who, (msg.get("text") or "")[:60]))
    waiting = [m for m in msgs if not m.get("outbound") and not m.get("system")]
    last_out = max((m.get("timestamp") or 0) for m in msgs if m.get("outbound")) if any(
        m.get("outbound") for m in msgs) else 0
    pending = [m for m in waiting if (m.get("timestamp") or 0) > last_out]
    print("-" * 60)
    if pending:
        print("待回复买家消息 %d 条：" % len(pending))
        for msg in pending:
            print("  -", (msg.get("text") or "")[:70])
    else:
        print("无待回复的买家消息")
    print("发送按钮可用:", snap.get("sendReady"))
    return 0


def cmd_watch(seconds: int = 0) -> int:
    deadline = time.monotonic() + seconds if seconds > 0 else None
    seen: set[str] = set()
    first = True
    with _client() as client:
        while True:
            snap = client.snapshot()
            msgs = snap.get("messages") or []
            if first:
                for msg in msgs:
                    seen.add(msg.get("message_id") or "")
                first = False
                print("基线 %d 条消息，开始监听…" % len(msgs))
            for msg in msgs:
                mid = msg.get("message_id") or ""
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                if msg.get("outbound") or msg.get("system"):
                    continue
                print("[新买家消息] %s | %s" % (snap.get("current") or "",
                                                (msg.get("text") or "")[:120]))
            if deadline is not None and time.monotonic() >= deadline:
                print("监听结束")
                return 0
            time.sleep(2.0)


def cmd_send(text: str) -> int:
    if not text.strip():
        print("文本为空")
        return 2
    with _client() as client:
        result = client.send_text(text)
    print("发送结果:", json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


def cmd_raw(expression: str) -> int:
    with _client() as client:
        value = client.evaluate(expression)
    if isinstance(value, str):
        try:
            print(json.dumps(json.loads(value), ensure_ascii=False, indent=2)[:4000])
        except ValueError:
            print(value[:4000])
    else:
        print(value)
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in {"status", "watch", "send", "raw"}:
        print(__doc__)
        return 2
    command = argv[0]
    try:
        if command == "status":
            return cmd_status()
        if command == "watch":
            return cmd_watch(int(argv[1]) if len(argv) > 1 and argv[1].isdigit() else 0)
        if command == "send":
            return cmd_send(argv[1] if len(argv) > 1 else "")
        return cmd_raw(argv[1] if len(argv) > 1 else "1")
    except xhs.EvaHostError as exc:
        print("失败:", exc)
        print("提示：确认千帆客服工作台已登录；若提示 eva_not_running，"
              "请用 --remote-debugging-port=9223 重启客户端。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
