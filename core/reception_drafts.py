"""Text-only AI assistance for an embedded, platform-owned reception page.

The caller supplies text selected or entered by the operator.  This module has
no platform identity lookup, observation persistence, or sending path.  JVE is
the UI name; the existing JEV component provides optional text-only judgement.
"""
from __future__ import annotations

from Agent.CustomerAgent.custom.jev_gate import JevGate
from Agent.CustomerAgent.custom.jev_client import JevClient
from Agent.CustomerAgent.custom.knowledge_action_router import sanitize_final_reply
from core.reply_workflow import ReplyWorkflow


MAX_RECEPTION_SOURCE_CHARS = 12_000
MAX_PLATFORM_LABEL_CHARS = 80
MAX_SHOP_NAME_CHARS = 200


def _bounded_text(value: str, *, name: str, limit: int, required: bool) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name}_must_be_text")
    text = value.strip()
    if required and not text:
        raise ValueError(f"{name}_required")
    if len(text) > limit:
        raise ValueError(f"{name}_too_long:max_{limit}")
    return text


async def generate_reception_draft(
    source_text: str, platform_label: str, shop_name: str = ""
) -> dict:
    """Return an unsent draft and an optional JEV text judgement.

    Source text is limited to 12,000 characters. Platform and shop labels are
    descriptive operator context, never platform account/customer identities.
    Model failures propagate to the UI; JEV failures preserve the draft with
    an explicitly unavailable judgement, never a fabricated approval.
    """
    source_text = _bounded_text(
        source_text, name="source_text", limit=MAX_RECEPTION_SOURCE_CHARS,
        required=True,
    )
    platform_label = _bounded_text(
        platform_label, name="platform_label", limit=MAX_PLATFORM_LABEL_CHARS,
        required=True,
    )
    shop_name = _bounded_text(
        shop_name, name="shop_name", limit=MAX_SHOP_NAME_CHARS, required=False,
    )
    candidate = await ReplyWorkflow._generate_with_existing_llm(
        source_text, None, {"platform_label": platform_label}
    )
    text = sanitize_final_reply(str(candidate or "").strip()).strip()
    if not text:
        raise RuntimeError("empty_ai_draft")

    try:
        verdict = await JevGate(client=JevClient(enabled=True)).evaluate(
            source_text=source_text, candidate_reply=text, shop_name=shop_name,
        )
        available = bool(verdict.available)
        if available:
            summary = f"JVE/JEV 文本判断：{verdict.summary}；请人工核对后使用。"
        else:
            summary = "JVE/JEV 文本判断未启用或不可用；草稿未经该判断，请人工核对。"
    except Exception:
        # No provider exception/body is displayed: it may contain secrets or
        # business data, and a failed judgement must not look like approval.
        available = False
        summary = "JVE/JEV 文本判断失败；草稿未经该判断，请人工核对。"

    return {"text": text, "jev_summary": summary, "jev_available": available}
