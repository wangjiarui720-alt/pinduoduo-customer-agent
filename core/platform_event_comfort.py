# -*- coding: utf-8 -*-
"""平台事件自动安抚（v1）。

平台会向买家会话推送事件类通知（退款成功、退货签收、工单创建、纠纷预警）。
这些不是买家问句，AI 不做内容回复（inbox 层照旧 SKIPPED，不进学习库）；
但平台工作台会把会话计入"待回复"，推高人工介入率与 3 分钟回复率考核。
本模块对安全事件自动发送一条中性安抚话术，使会话在平台侧转为"已回复"。

设计约束：
- 话术中性：不认责、不承诺具体时间/金额，只表达"已收到、会跟进"。
- 白名单外的事件一律不发；"平台主动介入"等由平台接管的会话永不发。
- 频控：同一买家同一事件类别当天只发一次（日志落 runtime/platform_comfort_log.jsonl）。
- 话术可覆盖：runtime/comfort_overrides.json 的 {"category": "话术"} 优先，
  便于运营按店铺反馈持续打磨——这就是这类场景的"学习"入口。
"""
import json
import threading
from datetime import date
from pathlib import Path

from core.platform_notice import PLATFORM_INTERVENTION_PHRASES

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OVERRIDES_PATH = PROJECT_ROOT / "runtime" / "comfort_overrides.json"
LOG_PATH = PROJECT_ROOT / "runtime" / "platform_comfort_log.jsonl"
OBSERVE_LOG = PROJECT_ROOT / "runtime" / "platform_event_log.jsonl"

# 不可安抚事件在观察账本里的统一类别名。
NEVER_CATEGORY = "never_comfort"

# 事件类别 -> 默认安抚话术。中性、不认责、不承诺。
DEFAULT_COMFORT_TEXTS = {
    "refund_done": "亲，您的退款已成功处理，款项将按原支付路径退回，请注意查收～如还有其他问题随时联系我们。",
    "return_signed": "亲，您的退货我们已签收，会尽快为您核实处理，有结果第一时间同步您，请耐心等待～",
    "ticket_created": "亲，您反馈的问题我们已收到并登记跟进，会尽快给您答复，请放心～",
    "dispute_warning": "亲，给您带来不便非常抱歉，我们会尽快核实并积极与您沟通处理，请您放心～",
    "after_sales_urge": "亲，您的售后问题我们已收到，正在加急核实处理，会尽快给您答复，请您放心～",
    "after_sales_sorted": "亲，您的售后问题我们正在按流程加急处理，有结果第一时间同步您，请您放心～",
    "after_sales_consultation": "亲，您的售后申请我们已收到，正在加急核实处理，会尽快给您答复，请您放心～",
}

# 明确不回的平台接管/操作类通知（优先级最高，词表见 core/platform_notice.py）。
NEVER_COMFORT_KEYWORDS = PLATFORM_INTERVENTION_PHRASES

# 白名单：事件关键词 -> 类别（取第一个命中）。
EVENT_KEYWORDS = (
    ("refund_done", "退款成功通知"),
    ("return_signed", "退货商品已签收"),
    ("return_signed", "请您尽快处理售后"),
    ("ticket_created", "已为您创建为工单"),
    ("dispute_warning", "纠纷预警"),
    ("after_sales_urge", "避免平台介入退款"),
    ("after_sales_sorted", "平台已帮您梳理售后"),
)

# 买家明确表达的退款/退货/售后诉求（区别于「退款成功了吗」「有运费险吗」等
# 咨询）。命中即发售后安抚，避免买家催退款时 AI 只回「请点申请售后」导致
# 会话在平台侧仍计「待回复」超时。
AFTER_SALES_REQUEST_KEYWORDS = (
    "我要退款", "快点退款", "退款吧", "给我退款", "退钱", "退款给我",
    "我要退货", "申请售后", "我要售后", "给我退", "退货退款",
    "退运费", "怎么还不退款", "为什么不退款", "怎么不退款", "退款",
)

_lock = threading.Lock()


def classify_platform_event(text):
    """识别平台事件类别；返回可安抚类别或 None。

    平台接管/操作类（NEVER 词表）返回 None——不自动安抚。
    """
    category = identify_event(text)
    return None if category == NEVER_CATEGORY else category


def identify_event(text):
    """识别事件类别（含不可安抚类 never_comfort），供观察统计使用。"""
    text = str(text or "")
    if not text:
        return None
    if any(k in text for k in NEVER_COMFORT_KEYWORDS):
        return NEVER_CATEGORY
    for category, keyword in EVENT_KEYWORDS:
        if keyword in text:
            return category
    return None


def record_event_observation(shop_id, buyer_uid, category, action, *, today=None):
    """事件观察账本：无论是否发送都记录，供人工介入率日报统计。

    action ∈ sent / never / invalid_uid / deduped。
    """
    today = today or date.today().isoformat()
    row = {"date": today, "shop_id": str(shop_id), "buyer_uid": str(buyer_uid),
           "category": str(category), "action": str(action)}
    try:
        with _lock:
            OBSERVE_LOG.parent.mkdir(parents=True, exist_ok=True)
            with OBSERVE_LOG.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _load_overrides():
    try:
        data = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def comfort_text(category):
    """取安抚话术：覆盖文件优先，缺省用内置默认。"""
    overrides = _load_overrides()
    text = overrides.get(category)
    if isinstance(text, str) and text.strip():
        return text.strip()
    return DEFAULT_COMFORT_TEXTS.get(category)


def _valid_buyer_uid(shop_id, buyer_uid):
    """广播类通知的 uid 会等于 shop_id 或为空，这类无法定位买家，不发。"""
    uid = str(buyer_uid or "").strip()
    if not uid or not uid.isdigit():
        return False
    if uid == str(shop_id or "").strip():
        return False
    return True


def already_comforted_today(shop_id, buyer_uid, category, *, today=None):
    """当天同一买家同一事件类别只安抚一次。"""
    today = today or date.today().isoformat()
    try:
        with _lock:
            if not LOG_PATH.exists():
                return False
            with LOG_PATH.open(encoding="utf-8") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    if (row.get("date") == today
                            and str(row.get("shop_id")) == str(shop_id)
                            and str(row.get("buyer_uid")) == str(buyer_uid)
                            and row.get("category") == category):
                        return True
    except Exception:
        # 日志不可读时按未安抚处理，宁可重发一条也不漏发。
        return False
    return False


def record_comfort(shop_id, buyer_uid, category, *, today=None):
    today = today or date.today().isoformat()
    row = {"date": today, "shop_id": str(shop_id), "buyer_uid": str(buyer_uid),
           "category": category}
    try:
        with _lock:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def comfort_if_platform_event(text, shop_id, buyer_uid):
    """组合入口：命中安全事件且未超频控时返回安抚话术，否则返回 None。

    所有可识别事件（含不可安抚类）都会写观察账本，供日报统计事件量与
    安抚覆盖率。
    """
    category = identify_event(text)
    if category is None:
        return None
    if category == NEVER_CATEGORY:
        action = "never"
    elif not _valid_buyer_uid(shop_id, buyer_uid):
        action = "invalid_uid"
    elif already_comforted_today(shop_id, buyer_uid, category):
        action = "deduped"
    else:
        action = "sent"
    record_event_observation(shop_id, buyer_uid, category, action)
    if action != "sent":
        return None
    record_comfort(shop_id, buyer_uid, category)
    reply = comfort_text(category)
    return reply or None


def comfort_for_category(category, shop_id, buyer_uid):
    """按事件类别直接安抚（带频控），供无文本关键词的卡片类事件使用。

    售后咨询卡（apply_for_consultation_card_new）没有可匹配关键词的文本
    诉求，dispatch 侧以 kind 标记传入；这里按类别发中性安抚，使会话在
    平台侧转为「已回复」，同时仍保留人工复核（由 dispatch/义务账本负责）。
    """
    if category not in DEFAULT_COMFORT_TEXTS:
        return None
    if not _valid_buyer_uid(shop_id, buyer_uid):
        return None
    if already_comforted_today(shop_id, buyer_uid, category):
        return None
    record_event_observation(shop_id, buyer_uid, category, "sent")
    record_comfort(shop_id, buyer_uid, category)
    return comfort_text(category) or None
