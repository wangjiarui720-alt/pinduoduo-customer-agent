"""
JEV 决策客户端模块

封装 TypeSafe AI 的 System One 决策模型（JEV）调用。

JEV 是"系统一"决策模型：接收 state（待判断文本/JSON）与一组带类型的
questions，返回结构化 answers（含概率），不生成文本、不执行任何动作。
动作（发送/转人工/落库）一律由本项目的调用方代码决定。

官方接入（2026-10 核实）：
- 端点: POST https://api.typesafe.ai/v1/systemone
- 鉴权: Authorization: Bearer <API_KEY>（TYPESAFE_API_KEY）
- 请求: {"state": {...}, "model": "jev-latest", "questions": {...}}
- 返回: {"model": "...", "answers": {...}, "usage": {...}}

三种问题原语（questions 的 type）：
- choice: N 选一；answers 返回 choice + probabilities + confidence
- noul:   是/否概率；answers 返回 noul（0~1，表示"是"的概率）
- score:  有序等级评分；answers 返回 score + legend + probabilities + confidence

门控与安全：
- 默认关闭（env PDD_JEV_ENABLED != '1' 时不初始化、不联网）
- API key 只从环境变量读取，任何日志不输出其值
- 本客户端只读：不发起任何平台动作，是否发送由上层决策
"""
from __future__ import annotations

import os
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from utils.logger_loguru import get_logger

logger = get_logger("JevClient")

DEFAULT_API_BASE = "https://api.typesafe.ai"
DEFAULT_MODEL = "jev-latest"
DEFAULT_TIMEOUT_SECONDS = 15.0


class JevError(Exception):
    """JEV 调用错误基类"""


class JevNotConfiguredError(JevError):
    """未配置 API key / 未启用"""


class JevResponseError(JevError):
    """响应解析错误（结构不符合预期）"""


@dataclass
class JevAnswer:
    """JEV 单个问题的结构化答案"""
    question_id: str
    kind: str  # choice | noul | score
    choice: Optional[str] = None
    probabilities: Optional[Dict[str, float]] = None  # choice 全选项概率
    confidence: Optional[float] = None  # choice/score 有，noul 无
    noul: Optional[float] = None  # noul 的"是"概率，0~1
    score: Optional[float] = None  # score 概率加权结果
    legend: Optional[List[str]] = None  # score 等级标签
    level_probabilities: Optional[List[float]] = None  # score 各等级概率

    @property
    def is_yes(self) -> bool:
        """noul 是否为"是"（阈值由上层定，这里只给出语义辅助）"""
        return self.noul is not None and self.noul >= 0.5


class JevClient:
    """TypeSafe JEV 只读决策客户端。

    - ``enabled=None`` 沿用 ``PDD_JEV_ENABLED=1`` 门控，默认关闭。
      独立原生接待链路可显式传入 ``enabled=True``，不改变旧链路默认值。
    - TypeSafe 使用 ``TYPESAFE_API_KEY``；仅当 api_base 明确指向
      ``openrouter.ai`` 时读取 ``OPENROUTER_API_KEY``，避免凭据串用。
    - ``api_base``/``model`` 可用环境变量覆盖，便于官方 ↔ OpenRouter 切换。
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        api_base: str = "",
        model: str = "",
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        *,
        enabled: Optional[bool] = None,
        jev_proxy: Optional[str] = None,
    ) -> None:
        if enabled is not None and not isinstance(enabled, bool):
            raise TypeError("enabled must be a bool or None")
        self.api_base = (api_base or os.getenv("PDD_JEV_API_BASE") or DEFAULT_API_BASE).rstrip("/")
        # Do not send an OpenRouter credential to the TypeSafe endpoint (or
        # vice versa) when only one provider-specific environment variable is
        # present.  An explicit api_key still wins for injected test clients.
        if api_key:
            self.api_key = api_key
        elif "openrouter.ai" in self.api_base.lower():
            self.api_key = os.getenv("OPENROUTER_API_KEY", "")
        else:
            self.api_key = os.getenv("TYPESAFE_API_KEY", "")
        self.model = model or os.getenv("PDD_JEV_MODEL") or DEFAULT_MODEL
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        # JEV-only egress proxy. TypeSafe blocks some regions (HTTP 451
        # "not available in your region"); routing just this read-only
        # decision client through a local proxy avoids the block without
        # changing the platform (PDD/Douyin) sender transport. Empty by
        # default so users in allowed regions / other deployments are
        # unaffected.
        self.jev_proxy = (jev_proxy or os.getenv("PDD_JEV_PROXY") or "").strip()
        # 仅测试注入：正常使用为 None，走真实网络
        self._transport = transport
        self.enabled = (os.getenv("PDD_JEV_ENABLED", "") == "1"
                        if enabled is None else enabled)
        if not self.enabled:
            logger.info("JEV 决策客户端未启用，保持只读空转")

    def _endpoint(self) -> str:
        return f"{self.api_base}/v1/systemone"

    async def decide(
        self,
        state: Any,
        questions: Dict[str, Dict[str, Any]],
        model: Optional[str] = None,
    ) -> Dict[str, JevAnswer]:
        """一次调用并行判断多个问题。

        Args:
            state: 待判断上下文（str / dict / list，任意可 JSON 序列化结构）
            questions: {问题ID: {"type": "choice|noul|score", "instructions": ...,
                                 "criteria": ...}}
            model: 覆盖默认模型（一般不传，用 self.model）

        Returns:
            {问题ID: JevAnswer}

        Raises:
            JevNotConfiguredError: 未启用或缺少 API key
            JevResponseError: 响应无法解析
            httpx 异常: 网络/超时/HTTP 错误（交由上层决定降级策略）
        """
        if not self.enabled:
            raise JevNotConfiguredError("JEV 未启用（需显式 enabled=True 或 PDD_JEV_ENABLED=1）")
        if not self.api_key:
            raise JevNotConfiguredError("缺少 JEV API key（TYPESAFE_API_KEY / OPENROUTER_API_KEY）")

        payload: Dict[str, Any] = {
            "state": state,
            "model": model or self.model,
            "questions": questions,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        logger.debug(
            f"JEV 请求: endpoint={self._endpoint()} model={model or self.model} "
            f"questions={sorted(questions.keys())} state_chars={len(str(state))}"
        )

        client_kwargs: Dict[str, Any] = {
            "timeout": self.timeout_seconds,
            "transport": self._transport,
        }
        # Apply the egress proxy only for real network calls, never for an
        # injected test transport.
        if self.jev_proxy and self._transport is None:
            client_kwargs["proxy"] = self.jev_proxy
        async with httpx.AsyncClient(**client_kwargs) as client:
            response = await client.post(self._endpoint(), json=payload, headers=headers)

        if response.status_code != 200:
            # 只记录状态码与响应体长度，不回显正文（可能含业务敏感信息）
            logger.error(
                f"JEV 请求失败: status={response.status_code} "
                f"body_len={len(response.text)} model={self.model}"
            )
            response.raise_for_status()

        try:
            data = response.json()
        except Exception as exc:
            raise JevResponseError(f"JEV 响应不是合法 JSON: {exc}") from exc

        answers_raw = data.get("answers")
        if not isinstance(answers_raw, dict):
            raise JevResponseError(f"JEV 响应缺少 answers 对象: keys={sorted(data.keys())}")

        usage = data.get("usage")
        if isinstance(usage, dict):
            logger.debug(
                f"JEV 用量: model={data.get('model')} input_tokens={usage.get('input_tokens')} "
                f"output_tokens={usage.get('output_tokens')} cost={usage.get('cost')}"
            )
        else:
            logger.debug(f"JEV 用量缺失: keys={sorted(data.keys())}")

        parsed: Dict[str, JevAnswer] = {}
        for qid, raw in answers_raw.items():
            parsed[qid] = self._parse_answer(qid, raw)
        return parsed

    @staticmethod
    def _parse_answer(question_id: str, raw: Any) -> JevAnswer:
        if not isinstance(raw, dict):
            raise JevResponseError(f"问题 {question_id} 的答案不是对象: {type(raw).__name__}")
        kind = raw.get("type")
        if kind == "choice":
            confidence = _to_float(raw.get("confidence"))
            if raw.get("confidence") is not None and confidence is None:
                raise JevResponseError(f"问题 {question_id} 的 confidence 不是有限数字")
            return JevAnswer(
                question_id=question_id,
                kind="choice",
                choice=raw.get("choice"),
                probabilities=raw.get("probabilities"),
                confidence=confidence,
            )
        if kind == "noul":
            noul = _to_float(raw.get("noul"))
            if raw.get("noul") is not None and noul is None:
                raise JevResponseError(f"问题 {question_id} 的 noul 不是有限数字")
            return JevAnswer(
                question_id=question_id,
                kind="noul",
                noul=noul,
            )
        if kind == "score":
            score = _to_float(raw.get("score"))
            confidence = _to_float(raw.get("confidence"))
            if raw.get("score") is not None and score is None:
                raise JevResponseError(f"问题 {question_id} 的 score 不是有限数字")
            if raw.get("confidence") is not None and confidence is None:
                raise JevResponseError(f"问题 {question_id} 的 confidence 不是有限数字")
            return JevAnswer(
                question_id=question_id,
                kind="score",
                score=score,
                legend=list(raw.get("legend") or []),
                level_probabilities=raw.get("probabilities"),
                confidence=confidence,
            )
        raise JevResponseError(f"问题 {question_id} 返回未知 type={kind!r}")


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None
