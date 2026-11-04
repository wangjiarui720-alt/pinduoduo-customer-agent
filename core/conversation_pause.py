"""会话级人工接管（暂停自动回复）的共享状态。

UI（客户工作台）与消息处理链路（AIReplyHandler）通过本模块共享暂停状态，
避免处理器直接依赖 UI 实例。当前为进程内内存状态（重启后清空）。
"""

from __future__ import annotations

import threading
from typing import Set, Tuple

_lock = threading.Lock()
_paused: Set[Tuple[str, str, str]] = set()


def _key(shop_id, customer_uid, conversation_id="") -> Tuple[str, str, str]:
    return (str(shop_id or ""), str(customer_uid or ""), str(conversation_id or ""))


def pause_conversation(shop_id, customer_uid, conversation_id="") -> None:
    with _lock:
        _paused.add(_key(shop_id, customer_uid, conversation_id))


def resume_conversation(shop_id, customer_uid, conversation_id="") -> None:
    with _lock:
        _paused.discard(_key(shop_id, customer_uid, conversation_id))


def toggle(shop_id, customer_uid, conversation_id="") -> bool:
    """切换暂停状态，返回切换后的状态（True=已暂停）。"""
    with _lock:
        k = _key(shop_id, customer_uid, conversation_id)
        if k in _paused:
            _paused.discard(k)
            return False
        _paused.add(k)
        return True


def is_paused(shop_id, customer_uid, conversation_id="") -> bool:
    with _lock:
        return _key(shop_id, customer_uid, conversation_id) in _paused


def all_paused() -> Set[Tuple[str, str, str]]:
    with _lock:
        return set(_paused)


def clear() -> None:
    with _lock:
        _paused.clear()
