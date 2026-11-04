"""Verified merchant-provided service facts, not platform action permissions."""
import copy
import re
from decimal import Decimal, InvalidOperation

TEXT_FIELDS = {
    "shipping_time": ("发货时效", 300), "insurance_note": ("运费险说明", 500),
    "exchange_note": ("换货条件", 500), "refund_note": ("退货退款条件", 500),
    "gift_description": ("好评活动权益", 300), "gift_process": ("活动参与流程", 500),
    "compensation_note": ("小额补偿条件", 500),
}
BOOL_FIELDS = {
    "custom_courier": "支持指定快递", "insurance": "提供运费险", "exchange": "支持换货",
    "refund": "支持退货退款", "review_gift": "好评有礼活动", "compensation": "支持小额补偿",
}
LIST_FIELDS = {"origins": "发货地", "couriers": "合作快递", "allowed_couriers": "可指定快递"}
DEFAULT_PROFILE = {**{key: "" for key in TEXT_FIELDS}, **{key: None for key in BOOL_FIELDS},
                   **{key: [] for key in LIST_FIELDS}, "insurance_overage": "", "compensation_limit": "",
                   "reply_length": ""}


def normalize_service_profile(value):
    if not isinstance(value, dict) or set(value) != set(DEFAULT_PROFILE):
        raise ValueError("店铺基础配置字段无效")
    result = copy.deepcopy(value)
    for key, (label, limit) in TEXT_FIELDS.items():
        text = value[key]
        if not isinstance(text, str) or len(text) > limit or any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in text):
            raise ValueError(f"{label}格式错误或超过{limit}字")
        result[key] = text.strip()
    for key, label in BOOL_FIELDS.items():
        if value[key] is not None and type(value[key]) is not bool:
            raise ValueError(f"{label}必须选择未配置、是或否")
    for key, label in LIST_FIELDS.items():
        if not isinstance(value[key], list) or len(value[key]) > 20:
            raise ValueError(f"{label}最多20项")
        items = []
        for item in value[key]:
            if not isinstance(item, str) or not item.strip() or len(item) > 120 or any(ord(c) < 32 or ord(c) == 127 for c in item):
                raise ValueError(f"{label}每项须为1至120字")
            if item.strip() not in items:
                items.append(item.strip())
        result[key] = items
    if value["insurance_overage"] not in ("", "商家承担", "买家承担", "双方协商"):
        raise ValueError("运费险超额承担方无效")
    if value["reply_length"] not in ("", "精简", "适中", "自由"):
        raise ValueError("回复长度无效")
    amount = value["compensation_limit"]
    if not isinstance(amount, str) or len(amount) > 16:
        raise ValueError("补偿上限格式无效")
    if amount:
        if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", amount):
            raise ValueError("补偿上限须为非负金额，最多两位小数")
        try:
            number = Decimal(amount)
            if not number.is_finite() or number < 0 or number.as_tuple().exponent < -2:
                raise InvalidOperation
        except InvalidOperation:
            raise ValueError("补偿上限须为非负金额，最多两位小数") from None
        result["compensation_limit"] = format(number, "f")
    if value["custom_courier"] is True and not result["allowed_couriers"]:
        raise ValueError("请选择或填写客户可以指定的快递")
    if value["compensation"] is True and not amount:
        raise ValueError("支持小额补偿时请填写上限；这不会授权自动赔付")
    return result


def service_profile_context(value):
    profile = normalize_service_profile(value)
    lines = []
    for key in ("origins", "couriers"):
        if profile[key]:
            lines.append(f"{LIST_FIELDS[key]}：" + "、".join(profile[key]))
    for key, label in BOOL_FIELDS.items():
        if profile[key] is not None:
            lines.append(f"{label}：{'是' if profile[key] else '否'}")
    conditional = {
        "insurance_note": "insurance", "exchange_note": "exchange", "refund_note": "refund",
        "gift_description": "review_gift", "gift_process": "review_gift", "compensation_note": "compensation",
    }
    for key, (label, _) in TEXT_FIELDS.items():
        if profile[key] and (key not in conditional or profile[conditional[key]] is True):
            lines.append(f"{label}：{profile[key]}")
    if profile["custom_courier"] is True:
        lines.append("客户仅可指定以下快递：" + "、".join(profile["allowed_couriers"]))
    if profile["insurance"] is True and profile["insurance_overage"]:
        lines.append("运费险超额部分：" + profile["insurance_overage"])
    if profile["compensation"] is True:
        lines.append("小额补偿上限：" + profile["compensation_limit"] + "元；具体处理须人工确认，不表示已退款或已赔付。")
    if profile["reply_length"]:
        lines.append("回复长度偏好：" + profile["reply_length"])
    return "\n".join(lines)
