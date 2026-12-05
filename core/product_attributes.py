"""服装商品属性（尺码数值 / 材质工艺 / 配件服务）的统一读取与事实注入。

与 ``core.shipping_policy`` 平行：商家在 ``config.json`` 一次性填本店统一
商品属性，买家问到尺码/材质/配件时注入事实，让 AI 给出具体答案，而不是
只能诚实回「详情页未标注」。fail-closed：字段为空则不注入、不输出承诺。

面料成分仍由 ``reception_reply_engine`` 提示词里的涤纶兜底覆盖（本店面料
统一），本模块只管尺码数值、材质工艺、配件服务这三类此前无事实来源的属性。
"""
from __future__ import annotations

from typing import Any

DEFAULT_PRODUCT_ATTRIBUTES = {
    "size_note": "",        # 尺码数值（衣长/袖长/胸围/肩宽/腰围…，逐码或范围）
    "material_note": "",    # 材质工艺（起球/弹力/加绒/缩水/掉色/透气…）
    "accessory_note": "",   # 配件服务（别针/备用扣/赠品/配饰…）
}

_FIELD_LABELS = {
    "size_note": "尺码数值",
    "material_note": "材质工艺",
    "accessory_note": "配件服务",
}

# 问法关键词 → 字段。命中的字段才注入，避免占用上下文；面料/成分（涤纶兜底）
# 与发货/快递/运费（shipping_policy + 服务档案）不在此列，各司其职。
_SIZE_KEYWORDS = ("衣长", "袖长", "胸围", "肩宽", "腰围", "臀围", "尺码", "尺寸",
                  "码数", "几码", "多大", "多长", "长度", "大小", "肥瘦", "宽松",
                  "修身", "版型", "裙长", "裤长")
_MATERIAL_KEYWORDS = ("起球", "弹力", "弹性", "加绒", "缩水", "掉色", "褪色",
                      "变形", "透气", "闷", "扎", "磨", "起皱", "褶皱")
_ACCESSORY_KEYWORDS = ("别针", "配件", "赠品", "附带", "配饰", "胸针", "备用扣",
                       "包装", "吊牌")


def get_product_attributes(raw: Any = None) -> dict[str, Any]:
    """归一化商品属性配置；缺失或非法值回到安全空默认（fail-closed）。"""
    result = dict(DEFAULT_PRODUCT_ATTRIBUTES)
    if not isinstance(raw, dict):
        return result
    for key in DEFAULT_PRODUCT_ATTRIBUTES:
        value = raw.get(key)
        if isinstance(value, str):
            result[key] = value.strip()
    return result


def _relevant_keys(query: str) -> list[str]:
    text = str(query or "")
    keys: list[str] = []
    if any(word in text for word in _SIZE_KEYWORDS):
        keys.append("size_note")
    if any(word in text for word in _MATERIAL_KEYWORDS):
        keys.append("material_note")
    if any(word in text for word in _ACCESSORY_KEYWORDS):
        keys.append("accessory_note")
    return keys


def product_attribute_facts(query: str, raw: Any = None) -> str:
    """买家问到尺码/材质/配件时，返回可注入 LLM 的事实块；无相关事实返回空串。

    仅注入与问法相关且商家已填写的字段；一个字段都不匹配或全为空时返回 ""，
    调用方据此不注入任何内容（与 shipping_facts 的触发式注入同一原则）。
    """
    text = str(query or "")
    if not text.strip():
        return ""
    attrs = get_product_attributes(raw)
    parts: list[str] = []
    for key in _relevant_keys(text):
        note = attrs.get(key, "")
        if note:
            parts.append(f"{_FIELD_LABELS[key]}：{note}")
    if not parts:
        return ""
    return ("【本店商品属性（商家已核实；商品页专门标注优先）】" + "；".join(parts))
