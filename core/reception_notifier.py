"""新买家消息声音提醒（B-41 对齐，最小实现）。

OneDesk 有跨店提醒/播报字段；本模块先把"新买家消息到达时播放提示音"
接到原生接待观察路径：默认关闭（notifications.sound_enabled=false），
开启后每条新消息只响一次（message_key 内存去重），按店可静音
（notifications.muted_shops 店铺ID列表）。

只做提醒，不弹窗、不改接待状态、不阻塞观察主链（任何异常吞掉）。
"""
from __future__ import annotations

import threading
import time

from utils.logger_loguru import get_logger

logger = get_logger("ReceptionNotifier")

_lock = threading.Lock()
_notified_keys: set[str] = set()
_NOTIFIED_LIMIT = 4096
# 跨店提醒 30 分钟聚合窗口（cross_shop_notice.mode == "30min" 时每店最多一次）。
_cross_shop_last: dict[str, float] = {}
_CROSS_SHOP_WINDOW_SECONDS = 1800.0


def _cross_shop_mode(config_get):
    try:
        mode = config_get("cross_shop_notice.mode", "30min")
    except Exception:
        return "30min"
    return mode if mode in ("realtime", "30min", "off") else "30min"


def notify_new_buyer_message(platform: str, shop_id: str, message_key: str, *,
                             config_get=None) -> bool:
    """新买家消息提醒：返回是否真正播放了提示音。

    跨店提醒节流（cross_shop_notice.mode）：off 不响、30min 每店 30 分钟最多
    响一次、realtime 立即响；与 notifications.sound_enabled 做「与」关系。
    """
    if config_get is None:
        try:
            from config import get_config
        except Exception:
            return False
        config_get = get_config
    if not message_key or platform not in {"pinduoduo", "douyin"} or not shop_id:
        return False
    try:
        muted = config_get("notifications.muted_shops", []) or []
        if str(shop_id) in {str(value) for value in muted}:
            return False
        if not config_get("notifications.sound_enabled", False):
            return False
        mode = _cross_shop_mode(config_get)
        if mode == "off":
            return False
    except Exception:
        return False
    with _lock:
        if message_key in _notified_keys:
            return False
        if mode == "30min":
            now = time.monotonic()
            last = _cross_shop_last.get(shop_id)
            if last is not None and now - last < _CROSS_SHOP_WINDOW_SECONDS:
                return False
            _cross_shop_last[shop_id] = now
        _notified_keys.add(message_key)
        if len(_notified_keys) > _NOTIFIED_LIMIT:
            # 有界集合：保留较新的一半，防止长期运行无限增长。
            for stale in list(_notified_keys)[: _NOTIFIED_LIMIT // 2]:
                _notified_keys.discard(stale)
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
        return True
    except Exception as exc:
        logger.debug(f"提示音播放失败（忽略）: {type(exc).__name__}: {exc}")
        return False


def play_preview_sound() -> bool:
    """试听：只播放一次提示音，不写去重/静音逻辑（设置页「试听」按钮用）。"""
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
        return True
    except Exception:
        return False


_handoff_notified_keys: set[str] = set()


def notify_handoff(platform, shop_id, case_key, *, config_get=None) -> bool:
    """转人工语音提示：出现新的 needs_human 复核行时播报（按 case_key 去重）。

    与 notify_new_buyer_message 分开去重集合，避免消息键与复核键互相挤占。
    """
    if config_get is None:
        try:
            from config import get_config
        except Exception:
            return False
        config_get = get_config
    if not case_key or platform not in {"pinduoduo", "douyin"} or not shop_id:
        return False
    try:
        if not config_get("handoff_notify.voice_enabled", False):
            return False
    except Exception:
        return False
    with _lock:
        if case_key in _handoff_notified_keys:
            return False
        _handoff_notified_keys.add(case_key)
        if len(_handoff_notified_keys) > _NOTIFIED_LIMIT:
            for stale in list(_handoff_notified_keys)[: _NOTIFIED_LIMIT // 2]:
                _handoff_notified_keys.discard(stale)
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
        return True
    except Exception as exc:
        logger.debug(f"转人工提示音播放失败（忽略）: {type(exc).__name__}: {exc}")
        return False
