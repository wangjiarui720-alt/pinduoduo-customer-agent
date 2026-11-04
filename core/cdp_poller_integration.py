"""
CDP DOM 消息读取集成
通过 CDP 执行 JavaScript，直接从拼多多客服后台页面读取消息列表，
发现新消息后写入 Inbox。
"""
import threading
import json
import os
import time
import logging
from datetime import datetime
from typing import List, Dict, Any

logger = logging.getLogger(__name__)

DEBUG_LOG = os.path.join(os.path.dirname(os.path.dirname(__file__)), "temp", "cdp_listener_debug.log")


def _debug_log(msg: str):
    try:
        os.makedirs(os.path.dirname(DEBUG_LOG), exist_ok=True)
        with open(DEBUG_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now()}] {msg}\n")
    except Exception:
        pass


def _parse_session_item(text: str) -> dict:
    """解析会话列表项的文本，提取买家昵称、最后消息、时间。"""
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    if not lines:
        return {}

    buyer_name = lines[0] if lines else ""
    last_message = ""
    time_str = ""

    # 找时间（通常是 HH:MM 格式）
    import re
    time_pattern = re.compile(r'^\d{1,2}:\d{2}$')
    for line in lines:
        if time_pattern.match(line):
            time_str = line
            break

    # 找最后消息（排除机器人提示、转移会话、时间等）
    skip_words = ["机器人", "转移会话", "已等待", "点击添加", "未找到对应的回复"]
    for line in lines[1:]:
        # 跳过时间行
        if time_pattern.match(line):
            continue
        # 跳过系统提示词
        if any(w in line for w in skip_words):
            continue
        last_message = line
        break

    return {
        "buyer_name": buyer_name,
        "last_message": last_message,
        "time_str": time_str,
        "raw_text": text[:200]
    }


def _on_messages_read(sessions: List[dict]):
    """保留旧入口但拒绝把 DOM 会话预览当成真实买家消息。

    DOM 列表没有可靠的店铺、会话、消息 ID 和发送者方向，继续写入
    ``MessageInbox`` 会制造 ``shop_id=main`` 的伪待回复并触发误回复。
    重新接入时必须先转换为带真实身份的 ``MessageEvent``，再走统一入口。
    """
    count = len(sessions or [])
    logger.warning(
        "P0_CDP_DOM_IGNORED sessions=%s reason=missing_verified_shop_conversation_message_identity",
        count,
    )
    _debug_log(f"忽略未核验的 CDP DOM 会话预览: {count} 条")


def _read_once():
    """手动触发一次 CDP 读取 + AI 自动回复（供 UI 按钮调用）。"""
    pass  # 暂时禁用，排查闪退问题


def start_cdp_listener():
    """启动 CDP DOM 读取服务（后台线程）。"""
    pass  # 暂时禁用，排查闪退问题
