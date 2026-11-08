"""营业时间门禁（B-28 对齐）。

设置页承诺"非工作时间系统不会自动回复"。开启 ``business_hours.enforce``
后，原生接待链在生成回复前检查当前时间：营业时间外取消自动任务，买家
消息保留给人工接待。

默认关闭（enforce 缺省为 False），行为与历史版本一致；任何配置缺失或
格式异常都不阻断接待（fail-open），与全库守卫原则相同。跨午夜窗口
（start > end）按环绕区间处理；start == end 视为未配置。
"""
from __future__ import annotations

from datetime import datetime, time

BLOCK_REASON = "business_hours_closed"


def _parse_clock(text) -> time:
    return datetime.strptime(str(text), "%H:%M").time()


def business_hours_window(config_get=None):
    """返回 ``(start, end, enforce)``；未配置或非法时 ``enforce=False``。"""
    if config_get is None:
        try:
            from config import get_config
        except Exception:
            return None, None, False
        config_get = get_config
    enforce = bool(config_get("business_hours.enforce", False))
    try:
        start = _parse_clock(config_get("business_hours.start", ""))
        end = _parse_clock(config_get("business_hours.end", ""))
    except Exception:
        return None, None, False
    if start == end:
        return start, end, False
    return start, end, enforce


def is_within_business_hours(now: datetime | None = None, *, config_get=None) -> bool:
    start, end, _enforce = business_hours_window(config_get=config_get)
    if start is None or end is None:
        return True
    current = (now or datetime.now()).time().replace(second=0, microsecond=0)
    if start < end:
        return start <= current < end
    return current >= start or current < end


def business_hours_block_reason(now: datetime | None = None, *, config_get=None):
    """非营业时间且开启 enforce 时返回 :data:`BLOCK_REASON`，否则 None。"""
    try:
        _start, _end, enforce = business_hours_window(config_get=config_get)
        if not enforce:
            return None
        if is_within_business_hours(now, config_get=config_get):
            return None
        return BLOCK_REASON
    except Exception:
        return None
