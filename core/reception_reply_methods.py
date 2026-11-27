# -*- coding: utf-8 -*-
"""回复方法链（强制回复闭环的执行层抽象）。

把"怎么发"（通道链）与"发什么"（文案链）解耦成可注入的提供者序列：

- 通道链（按平台实际可用性选择第一可用）：SDK sendText → DOM Enter → CDP；
- 文案链（按信息量降级）：AI 理解回复 → 平台事件安抚 → 中性兜底；
- 防刷屏护栏：单义务单 in-flight、文案指纹去重、全局发送间隔与并发上限。

本模块只做编排与护栏判定，不直接触碰 DOM/SDK——所有通道发送器由接入层
（ui/reception_auto_reply 的 page.runJavaScript / CDP 桥）注入，测试可全离线。
所有结果经 ReplyObligationLedger.mark_attempt 落账，失败自动进入指数退避。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from core.reception_reply_obligation import (
    OBLIGATION_STATUS_OPEN,
    ReplyObligationLedger,
    fingerprint_text,
)

__all__ = [
    "CHANNEL_ORDER",
    "ChannelResult",
    "ReplyChannelProvider",
    "ReplyCopyProvider",
    "MethodPlan",
    "ReplyMethodPlanner",
    "make_channel_provider",
    "AiReplyCopyProvider",
    "PlatformComfortCopyProvider",
    "NeutralFallbackCopyProvider",
    "DEFAULT_COPY_CHAIN",
    "DEFAULT_CHANNEL_CHAIN",
]

# 通道优先级：SDK 直发最稳，DOM Enter 次之，CDP 注入最后兜底。
CHANNEL_ORDER = ("sdk_send_text", "dom_enter", "cdp")

# 结果码与 ReplyObligationLedger.mark_attempt 的 result 白名单一致。
RESULT_SENT = "sent"
RESULT_SENT_UNVERIFIED = "sent_unverified"
RESULT_FAILED = "failed"
RESULT_SKIPPED = "skipped"

_CHANNEL_RESULT_STATUSES = frozenset(
    {RESULT_SENT, RESULT_SENT_UNVERIFIED, RESULT_FAILED, RESULT_SKIPPED}
)


@dataclass(frozen=True)
class ChannelResult:
    status: str
    detail: str = ""
    outgoing_message_id: str = ""

    def validated(self) -> "ChannelResult":
        if self.status not in _CHANNEL_RESULT_STATUSES:
            raise ValueError("channel_result_status_unrecognized")
        return self


class ReplyChannelProvider:
    """通道提供者协议（鸭子类型）：name + available(ctx) + send(ctx, text)。"""

    def __init__(self, name: str, available_fn: Callable[[object], bool],
                 send_fn: Callable[[object, str], ChannelResult]):
        if name not in CHANNEL_ORDER:
            raise ValueError("channel_name_unrecognized")
        self.name = name
        self._available_fn = available_fn
        self._send_fn = send_fn

    def available(self, ctx) -> bool:
        try:
            return bool(self._available_fn(ctx))
        except Exception:
            return False

    def send(self, ctx, text: str) -> ChannelResult:
        result = self._send_fn(ctx, text)
        return result if isinstance(result, ChannelResult) else ChannelResult(result)


class ReplyCopyProvider:
    """文案提供者协议：name + produce(ctx) -> 文案文本（空串=本层放弃）。"""

    def __init__(self, name: str, produce_fn: Callable[[object], str]):
        self.name = name
        self._produce_fn = produce_fn

    def produce(self, ctx) -> str:
        try:
            text = self._produce_fn(ctx)
        except Exception:
            return ""
        return text if isinstance(text, str) else ""


def make_channel_provider(name: str, available_fn, send_fn) -> ReplyChannelProvider:
    return ReplyChannelProvider(name, available_fn, send_fn)


@dataclass(frozen=True)
class MethodPlan:
    """一次回复执行计划：文案 × 通道，均按链序第一可用。"""

    obligation_key: str
    channel_name: str
    copy_name: str
    text: str
    fingerprint: str
    attempts_so_far: int = 0

    def redacted_summary(self) -> dict:
        """诊断摘要：绝不携带文案原文（隐私纪律）。"""
        return {
            "obligation_key": self.obligation_key,
            "channel": self.channel_name,
            "copy_kind": self.copy_name,
            "fingerprint": self.fingerprint,
            "attempts_so_far": self.attempts_so_far,
        }


# ----------------------------------------------------------------------
# 内置文案链

class AiReplyCopyProvider(ReplyCopyProvider):
    """第一层：AI 理解回复（由接入层注入 prepare 结果）。"""

    def __init__(self, prepare_fn: Optional[Callable[[object], str]] = None):
        super().__init__("ai_reply", prepare_fn or (lambda ctx: getattr(ctx, "ai_reply", "") or ""))


class PlatformComfortCopyProvider(ReplyCopyProvider):
    """第二层：平台事件安抚（core.platform_event_comfort 白名单）。"""

    def __init__(self):
        super().__init__("platform_comfort", self._produce)

    @staticmethod
    def _produce(ctx) -> str:
        source_text = getattr(ctx, "source_text", "") or ""
        shop_id = getattr(ctx, "shop_id", "") or ""
        customer_uid = getattr(ctx, "customer_uid", "") or ""
        if not source_text.strip() or not shop_id:
            return ""
        from core.platform_event_comfort import comfort_if_platform_event
        return comfort_if_platform_event(source_text, shop_id, customer_uid) or ""


class NeutralFallbackCopyProvider(ReplyCopyProvider):
    """第三层：中性兜底（对齐 core.reception_auto_reply.DEFAULT_FALLBACK_REPLY）。"""

    _FALLBACK_TEXT = "好的，收到～"

    def __init__(self):
        super().__init__("neutral_fallback", self._produce)

    @staticmethod
    def _produce(ctx) -> str:
        try:
            from core.reception_auto_reply import DEFAULT_FALLBACK_REPLY
            return DEFAULT_FALLBACK_REPLY
        except Exception:
            return NeutralFallbackCopyProvider._FALLBACK_TEXT


DEFAULT_COPY_CHAIN = ("ai_reply", "platform_comfort", "neutral_fallback")
DEFAULT_CHANNEL_CHAIN = CHANNEL_ORDER


# ----------------------------------------------------------------------
# 编排器与护栏

class ReplyMethodPlanner:
    """在护栏内选出（文案，通道）组合并执行；全部结果落义务账本。"""

    def __init__(self, ledger: ReplyObligationLedger, *,
                 channels: List[ReplyChannelProvider],
                 copy_providers: Optional[List[ReplyCopyProvider]] = None,
                 clock: Callable[[], float] = time.time,
                 min_attempt_interval: float = 2.0,
                 max_in_flight: int = 4,
                 fingerprint_window: float = 1800.0):
        if not channels:
            raise ValueError("reply_channels_required")
        names = [channel.name for channel in channels]
        if len(set(names)) != len(names) or set(names) - set(CHANNEL_ORDER):
            raise ValueError("reply_channels_invalid")
        self.ledger = ledger
        self.channels = sorted(channels, key=lambda c: CHANNEL_ORDER.index(c.name))
        self.copy_providers = list(copy_providers or DEFAULT_BUILDERS())
        self.clock = clock
        self.min_attempt_interval = max(0.0, float(min_attempt_interval))
        self.max_in_flight = max(1, int(max_in_flight))
        self.fingerprint_window = max(0.0, float(fingerprint_window))
        self.lock = threading.RLock()
        self._last_attempt_at: Optional[float] = None

    def plan(self, obligation_key: str, ctx) -> Optional[MethodPlan]:
        """护栏全过才产出计划；任何护栏拒绝返回 None（调用方跳过本轮）。"""
        now = float(self.clock())
        record = self.ledger.get(obligation_key)
        if (record is None or record.status != OBLIGATION_STATUS_OPEN
                or record.retry_after is not None and now < record.retry_after):
            return None
        counts = self.ledger.counts()
        if counts.get("in_flight", 0) >= self.max_in_flight:
            return None  # 全局并发上限
        with self.lock:
            if (self._last_attempt_at is not None
                    and now - self._last_attempt_at < self.min_attempt_interval):
                return None  # 全局最短发送间隔
        # 文案链：第一层产出未重复的文案
        for provider in self.copy_providers:
            text = provider.produce(ctx)
            if not text.strip():
                continue
            fp = fingerprint_text(text)
            if self.ledger.has_recent_fingerprint(
                    obligation_key, fp, self.fingerprint_window, now):
                continue  # 同文案近期已发过 → 护栏拒绝，降级下一层
            for channel in self.channels:
                if channel.available(ctx):
                    return MethodPlan(
                        obligation_key=obligation_key,
                        channel_name=channel.name,
                        copy_name=provider.name,
                        text=text,
                        fingerprint=fp,
                        attempts_so_far=record.attempts,
                    )
        return None

    def execute(self, plan: MethodPlan, ctx) -> ChannelResult:
        """执行计划并落账。发送器异常按 failed 处理（账本自动退避）。"""
        now = float(self.clock())
        channel = next(c for c in self.channels if c.name == plan.channel_name)
        try:
            result = channel.send(ctx, plan.text).validated()
        except Exception as exc:  # 通道抛异常 ≠ 未尝试，按失败退避
            result = ChannelResult(status=RESULT_FAILED, detail=type(exc).__name__)
        with self.lock:
            self._last_attempt_at = now
        self.ledger.mark_attempt(
            plan.obligation_key,
            result=result.status,
            channel=plan.channel_name,
            copy_kind=plan.copy_name,
            copy_text=plan.text,
            detail=result.detail,
            now=now,
        )
        return result

    def needs_human(self, plan_or_key, *, reason: str) -> bool:
        key = plan_or_key if isinstance(plan_or_key, str) else plan_or_key.obligation_key
        return self.ledger.needs_human(key, reason=reason, now=float(self.clock()))


def DEFAULT_BUILDERS():
    """默认文案链实例（每次新建，避免跨店共享可变状态）。"""
    return [
        AiReplyCopyProvider(),
        PlatformComfortCopyProvider(),
        NeutralFallbackCopyProvider(),
    ]
