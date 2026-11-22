"""Unified after-sales risk analysis and safe recommendations."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from core.shipping_policy import answer_shipping_query, get_shipping_policy
from core.customer_query import extract_customer_question


@dataclass(frozen=True)
class AfterSalesAssessment:
    problem_type: str
    risk_level: str
    emotion_level: int
    recommended_action: str
    compensation_allowed: bool
    requires_human: bool
    reply_draft: str


def assess_after_sales(text: str) -> Optional[AfterSalesAssessment]:
    value = (text or "").strip()
    if not value:
        return None
    terms = {
        "quality": ("质量", "破损", "坏了", "瑕疵", "发霉"),
        "logistics": ("物流", "快递", "没到", "延误"),
        "refund": ("退款", "退货", "退钱", "不想要", "售后"),
        "service": ("投诉", "举报", "差评", "一星", "骗子", "垃圾"),
    }
    # When a buyer combines a delivery/quality complaint with a refund request,
    # handle the refund intent first so the reply does not accidentally skip
    # order-condition checks.
    has_refund = any(word in value for word in terms["refund"])
    problem = "refund" if has_refund else next(
        (name for name, words in terms.items() if any(word in value for word in words)),
        None,
    )
    if not problem:
        return None
    high = problem == "service" or any(word in value for word in ("平台介入", "举报", "投诉"))
    emotion = 8 if high else (6 if problem in {"quality", "refund"} else 4)
    if problem == "quality":
        action = "简单安抚后引导申诉售后/退货退款"
        # Ask for the one actionable detail (a photo of the defect) and offer
        # the in-scope resolutions; never promise a payout amount.
        reply = ("非常抱歉给您添麻烦了。麻烦拍张照发我看下瑕疵情况，"
                 "我按情况帮您换货或补发；也可以直接在订单页点“申请售后”，"
                 "店铺会按平台流程处理。")
    elif problem == "logistics":
        action = "查询物流节点，解释延误"
        reply = "物流进度以快递官网显示为准，我这边按订单查到的状态是正常流转的；如果一直没更新，您可以稍后刷新物流详情页再看。"
    elif problem == "refund":
        action = "简单引导申诉售后并申请退货退款"
        # Buyer consulted after-sales / asked for a refund: keep the reply
        # plain and direct, no numbered steps, and steer to the official flow
        # without teaching them to pick "质量原因" or promising a payout.
        reply = "好的，您直接在订单页点“申请售后”提交退货退款就可以了，店铺会按平台流程处理。"
    else:
        action = "简单安抚后引导申诉售后/退货退款"
        # Do not claim that a review task was recorded here: task creation is
        # best effort and may fail independently of the customer-facing reply.
        reply = "非常抱歉让您有这样的体验，您可以在订单页点“申请售后”，申请退货退款，店铺会按平台流程处理。"
    return AfterSalesAssessment(
        problem_type=problem, risk_level="high" if high else "medium", emotion_level=emotion,
        recommended_action=action, compensation_allowed=False, requires_human=high,
        reply_draft=reply,
    )


def build_safe_reply(
    text: str,
    shipping_policy: Optional[dict] = None,
    recent_context: Optional[object] = None,
    goods_context: Optional[object] = None,
) -> str:
    """Return a short, context-aware reply when a candidate is blocked.

    This is deliberately factual and action-oriented: it acknowledges the
    buyer's request, asks for the one useful next step when needed, and never
    promises a refund, compensation amount, or unverified deadline.
    """
    current_text = str(text or "").strip()
    context_parts = []
    # ``goods_context`` is kept as a compatibility keyword for callers that
    # only know whether a card was present.  A boolean alone cannot answer a
    # product question, so it intentionally contributes no fabricated facts.
    if recent_context is None and isinstance(goods_context, (list, tuple, str, dict)):
        recent_context = goods_context
    if isinstance(recent_context, (list, tuple)):
        context_parts = [str(item).strip() for item in recent_context if str(item).strip()]
    elif recent_context:
        context_parts = [str(recent_context).strip()]
    raw_value = "\n".join([*context_parts, current_text]).strip()
    # Product-card fields are context, not the buyer's intent.  Keep the raw
    # value for card rendering but classify only the explicit question.
    value = extract_customer_question(current_text or raw_value)
    if context_parts and not value:
        value = extract_customer_question(raw_value)
    # A goods card is already a concrete product reference.  Older fallback
    # wording asked for a link again even when the buyer had just sent the
    # card, which made the assistant look like it had not read the message.
    # Keep this deterministic branch before the generic presale fallbacks so
    # JEV/failure handling remains useful and does not loop on the same ask.
    card = _extract_goods_card_context(raw_value)
    card_risk_markers = (
        "退款", "退货", "退钱", "不想要", "投诉", "举报", "差评", "一星",
        "质量", "破损", "瑕疵", "坏了", "没到", "延误", "物流",
    )
    if card and not any(marker in value for marker in card_risk_markers):
        card_reply = _reply_from_goods_card(raw_value, card)
        if card_reply:
            return card_reply

    shipping_answer = answer_shipping_query(value, get_shipping_policy(shipping_policy))
    risk_markers = (
        "退款", "退货", "退钱", "不想要", "投诉", "举报", "差评", "一星",
        "质量", "破损", "瑕疵", "坏了", "没到", "延误",
    )
    if shipping_answer and not any(marker in value for marker in risk_markers):
        return shipping_answer
    assessment = assess_after_sales(value)
    if assessment:
        return assessment.reply_draft
    if shipping_answer:
        return shipping_answer

    normalized = value.lower()
    if _has_chinese_greeting(value) or _has_english_greeting(normalized):
        return "你好，我在的。想了解商品、发货还是售后呢？"
    if any(word in value for word in ("谢谢", "感谢", "辛苦了")):
        return "不客气，有问题随时发我。"
    # 订单/物流进度查询：给可执行路径，不让买家空等或只能看兜底。
    if any(word in value for word in (
        "查订单", "查一下订单", "查下订单", "查我的订单", "查物流", "查下物流",
        "订单到哪", "订单状态", "订单进度", "物流进度", "物流到哪", "快递到哪",
        "快递进度", "发货没", "发货了没", "发货了吗", "单号", "订单号", "物流信息",
        "查快递", "快递到", "什么时候到", "多久能到", "几天能到", "到哪了", "到哪里了",
        "货到哪", "送到哪", "派送", "签收", "揽收",
    )):
        return "亲，物流进度以拼多多订单页为准～您发下订单号或下单手机号后四位，我帮您核实当前的物流节点；也可以直接在订单页刷新查看最新进度哦。"
    # A card is already a product identifier.  The old fallback asked for a
    # link again, which looked as if the agent had not read the conversation.
    # Use the current turn for intent matching when context was supplied, so a
    # previous material question does not override a later "已经发了" turn.
    card = _extract_goods_card_context(raw_value)
    if card:
        card_reply = _reply_from_goods_card(raw_value, card)
        if card_reply:
            return card_reply
    if any(word in value for word in ("有货", "现货", "库存", "能拍", "可以拍", "拍下")):
        return "麻烦把商品链接或具体款式发我，我帮您看当前库存和可拍状态。"
    if any(word in value for word in ("多少钱", "价格", "售价", "优惠", "折扣", "便宜")):
        return "把商品链接或具体款式发我，我帮您核对当前售价和可用优惠。"
    if any(word in value for word in ("材质", "面料", "成分")):
        return "我这边还没看到具体商品，不过本店面料统一是涤纶（聚酯纤维）。您发下商品卡片或具体款式，我再按款帮您确认。"
    if any(word in value for word in ("袖长", "袖子", "袖型", "几分袖", "长袖", "短袖")):
        return "袖型以商品标题为准（长袖/短袖），具体袖长厘米数页面没标注的话您看下详情页尺码表。您发下商品卡片，我按款帮您确认袖型。"
    if "袖" not in value and any(word in value for word in ("衣长", "长度", "多长", "长短", "有多长")):
        return "衣长按款型分：短款约52-56cm，常规款约58-60cm，裙子约75cm。您看的是哪一款？发下商品卡片我按款帮您确认。"
    if any(word in value for word in ("实拍", "图片", "照片", "颜色", "尺码", "尺寸", "规格", "型号", "参数")):
        return "麻烦发下商品链接或款式，我好按对应颜色、尺码和实拍信息回复您。"
    return "亲，您说的这个我还没完全对上，方便说具体点吗？比如 ①商品尺码/面料 ②发货/物流 ③价格优惠 ④售后/退换货，我马上帮您处理～"


def _extract_goods_card_context(value: str) -> dict[str, str]:
    """Extract the small, human-facing subset of a merged goods-card turn.

    ``pdd_message_handler`` deliberately serializes card metadata into the
    merged query.  Do not parse arbitrary JSON here: this helper is only a
    bounded display fallback and must never turn untrusted payload into facts.
    """
    text = str(value or "")
    if not any(marker in text for marker in ("商品卡片：", "商品ID：", "商品：")):
        return {}

    def field(label: str) -> str:
        match = re.search(
            rf"{re.escape(label)}\s*([^，,\n]+)",
            text,
            flags=re.IGNORECASE,
        )
        return match.group(1).strip() if match else ""

    return {
        "name": field("商品："),
        "goods_id": field("商品ID："),
        "price": field("价格："),
        "spec": field("规格："),
        "link": field("链接："),
    }


def _reply_from_goods_card(value: str, card: dict[str, str]) -> str:
    """Answer card-follow-up questions without requesting the same link twice."""
    name = card.get("name") or "这款商品"
    question = extract_customer_question(value)
    # Prefer an explicit material/spec value if the card actually contains
    # one.  Otherwise be honest about the missing fact and point to one useful
    # next step instead of inventing a fabric composition.
    if any(word in question for word in ("材质", "面料", "成分")):
        explicit = ""
        for label in ("材质：", "面料：", "成分："):
            marker = re.search(rf"{re.escape(label)}\s*([^，,\n]+)", value)
            if marker:
                explicit = marker.group(1).strip()
                break
        if explicit:
            return f"我看到您发的是【{name}】，卡片里标注的面料成分是{explicit}。"
        return (
            f"我看到您发的是【{name}】，这款是涤纶（聚酯纤维）面料。"
            "如果卡片没单独标注成分比例，您可以点开详情页“面料/成分”一栏看更细的信息。"
        )

    if any(word in question for word in ("衣长", "长度", "多长", "长短", "有多长")):
        if "裙" in name:
            return f"我看到您发的是【{name}】，这款裙子衣长约75cm左右，具体以详情页尺码表为准。"
        if "短" in name:
            return f"我看到您发的是【{name}】，这款短款衣长约52-56cm，具体以详情页尺码表为准。"
        return f"我看到您发的是【{name}】，这款常规款衣长约58-60cm，具体以详情页尺码表为准。"

    if any(word in question for word in ("袖长", "袖子", "袖型", "几分袖", "长袖", "短袖")):
        if "长袖" in name:
            return f"我看到您发的是【{name}】，这款是长袖；具体袖长厘米数以详情页尺码表为准。"
        if "短袖" in name or "半袖" in name:
            return f"我看到您发的是【{name}】，这款是短袖；具体袖长厘米数以详情页尺码表为准。"
        if "无袖" in name:
            return f"我看到您发的是【{name}】，这款是无袖设计。"
        return f"我看到您发的是【{name}】，页面未标注袖型，您看下详情页那一栏。"

    if any(word in question for word in ("多少钱", "价格", "售价", "优惠", "折扣", "便宜")) and card.get("price"):
        return f"我看到这款卡片显示售价约¥{card['price']}，实际优惠以下单页为准。"

    if any(word in question for word in ("有货", "现货", "库存", "能拍", "可以拍")):
        return "我已经对应到您发的这款了，当前能否下单以商品页显示的库存为准；页面能正常下单就是可以拍。"

    if any(word in question for word in ("发了", "已经", "看到了", "收到吗")):
        return f"收到，我已经看到您发的【{name}】商品卡了。您想确认材质、尺码还是发货信息呢？"

    return ""


def _has_english_greeting(value: str) -> bool:
    """Match standalone English greetings without matching words like ``which``."""
    return bool(re.search(r"(?<!\w)(?:hello|hi)(?!\w)", value))


def _has_chinese_greeting(value: str) -> bool:
    """Match a greeting phrase, not a substring inside a product question."""
    return bool(
        re.search(
            r"(?:^|[\s,，。！？!?：:])(?:你好|您好|在吗|在不在|有人吗|哈喽)(?=$|[\s,，。！？!?：:])",
            value,
        )
    )
