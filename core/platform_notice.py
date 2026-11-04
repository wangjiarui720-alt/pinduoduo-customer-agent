# -*- coding: utf-8 -*-
"""平台通知/事件统一词表（单一事实来源）。

使用方与用途：
- core/platform_event_comfort.py：事件分类与"永不安抚"名单；
- database/chat_record_service.py：学习配对时把平台事件文本挡在学习门外
  （事件是发给商家的通知，不是买家提问，学进案例库会污染检索）。

词表用平台专用长措辞，避免误伤买家正常消息（如买家说"你发错商品了"
不会命中"疑似发错商品"这条平台固定文案）。
"""

# 平台接管/操作类——永不自动安抚（回了反而干扰平台流程或商家操作）。
PLATFORM_INTERVENTION_PHRASES = (
    "平台主动介入",
    "平台已介入",
    "平台暂时介入",
    "机器人已暂停接待",
    "责任澄清单",
    "让机器人学会此回复",
    "机器人点数少于",
)

# 平台通知/事件固定文案（发给商家侧的提示，不是买家聊天）。
PLATFORM_NOTICE_PHRASES = PLATFORM_INTERVENTION_PHRASES + (
    # 机器人运维/接待提示
    "机器人未找到对应的回复",
    "该问题机器人没有答案",
    "机器人回复可能不充分",
    "机器人识别到",
    "本次会话机器人不再回复",
    "您接待过此消费者",
    "为避免插嘴、抢答",
    "您好像还没有配置",
    "可能前往以下回复速度快的店铺",
    "为保障您的购物权益",
    # 售后/物流/订单事件
    "退款成功通知",
    "退货商品已签收",
    "请您尽快处理售后",
    "避免平台介入退款",
    "已为您创建为工单",
    "请处理消费者服务工单",
    "平台已帮您梳理售后",
    "纠纷预警",
    "疑似发错商品",
    "请商家核实",
    "订单已超承诺发货时间",
    "识别到消费者可能反馈商品质量问题",
    "消费者对商品不满意",
    "消费者要求指定快递",
    "消费者催促您",
    "新疆中转订单",
    "[待收货]",
    "对方撤回了一条消息",
)


def is_platform_notice(text) -> bool:
    """判断一段文本是否为平台通知/事件（不是买家提问）。

    JSON 技术载荷（{ 开头）与平台卡片残留（[ 开头）一并视为通知，
    与既有 _is_system_push_message 的保守口径一致。
    """
    text = str(text or "").strip()
    if not text:
        return False
    if text.startswith("{") or text.startswith("["):
        return True
    # 兼容旧口径：不支持的消息类型推送（带/不带 : system_push 后缀）。
    if text.startswith("不支持的消息类型") or ": system_push" in text:
        return True
    return any(phrase in text for phrase in PLATFORM_NOTICE_PHRASES)
