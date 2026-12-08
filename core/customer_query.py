"""Normalize buyer text when a queue item includes structured card context."""
from __future__ import annotations

import json
import re


_QUESTION_LABEL_RE = re.compile(
    r"(?:上一条客户问题|客户消息|当前问题|用户问题|内容)\s*[：:]\s*([^\n]+)"
)
_CARD_MARKERS = ("商品卡片", "商品ID：", "商品ID:", "goods_id", "goodsID")
_PROBE_PATTERN = re.compile(
    r"(?:测试同步|测试消息|测试回复|test(?:[\s_-]+(?:sync|message|reply))?)"
    r"[\s_-]*(?:[0-9]{1,20}|[一二三四五六七八九十百零〇]{1,6})?",
    re.IGNORECASE,
)


def is_probe_message(value: str) -> bool:
    """识别明确的连通性测试文本，避免被误判成商品咨询。"""
    return bool(_PROBE_PATTERN.fullmatch(str(value or "").strip()))


# 平台会经消息通道推送机器回执：身份推送 {"user_id":...}/{"uid":...}、
# 同步结果 {"uid":...,"result":"ok","status":1}。它们不是买家消息，
# 落进聊天记录/学习池只会制造垃圾（2026-11 实测 85 条回执卡死学习窗口）。
_SYSTEM_RECEIPT_KEYS = (
    {"user_id", "uid"},
    {"uid", "result", "status"},
)


def is_system_receipt_payload(value: str) -> bool:
    """判断消息内容是否为平台机器回执 JSON（非买家消息）。"""
    text = str(value or "").strip()
    if not text.startswith("{"):
        return False
    try:
        parsed = json.loads(text)
    except Exception:
        return False
    if not isinstance(parsed, dict):
        return False
    keys = set(parsed.keys())
    return any(keys.issubset(allowed) for allowed in _SYSTEM_RECEIPT_KEYS)


def extract_customer_question(value: str) -> str:
    """Extract the latest explicit buyer utterance from merged context.

    ``pdd_message_handler`` combines text and product cards for the agent.
    Metadata such as ``价格`` and ``商品ID`` must not influence intent/JEV
    classification, so callers should use this result for classification while
    retaining the original value for product context.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    matches = [item.strip() for item in _QUESTION_LABEL_RE.findall(text) if item.strip()]
    if matches:
        question = matches[-1]
        # ``内容：客户消息：...`` contains two labels; peel the outer label
        # so the classifier sees only the buyer's actual sentence.
        nested = _QUESTION_LABEL_RE.search(question)
        while nested:
            question = nested.group(1).strip()
            nested = _QUESTION_LABEL_RE.search(question)
        return question
    if "商品卡片" in text:
        before_card = text.split("商品卡片", 1)[0].strip(" \t\r\n，,：:")
        if before_card:
            return before_card
        # A card and a short acknowledgement can arrive as two queue items;
        # tolerate the unlabelled trailing line (e.g. ``发了已经``) while
        # ignoring the card's own metadata lines.
        tail_lines = text.split("商品卡片", 1)[1].splitlines()[1:]
        for line in tail_lines:
            candidate = line.strip(" \t\r\n，,：:")
            if candidate and not any(marker in candidate for marker in ("商品ID", "价格", "规格", "链接")):
                return candidate
        return ""
    return text


def has_goods_context(value: str) -> bool:
    """Return whether the value contains a serialized product-card summary."""
    text = str(value or "")
    return any(marker in text for marker in _CARD_MARKERS)


# 合并上下文里商品ID的两种真实形态：
#   "商品卡片：商品：xxx，商品ID：958098227677，价格：2486"
#   '{"goods_id": 1020165200783, "goods_name": ...}'
_GOODS_ID_PATTERNS = (
    re.compile(r"商品ID\s*[：:]\s*(\d{6,20})"),
    re.compile(r'"goods_?id"\s*:\s*"?(\d{6,20})"?', re.IGNORECASE),
    re.compile(r"goods_id=(\d{6,20})"),
)


def is_card_only_context(value: str) -> bool:
    """卡片消息是否只有平台回显、没有买家自己的文字。

    买家发商品卡片时，平台会把卡片元数据拼进同一条消息。这种消息是
    上下文而不是提问，不该单独开一条人工复核；调用方应跳过它，等买家
    随后发出的文字再作答。JSON 卡片和「商品卡片：商品：…」文本都算。
    """
    text = str(value or "").strip()
    if not text:
        return False
    if text.startswith("{") and any(
            marker in text.lower() for marker in ("goods_id", "goodsid")):
        return True
    if not has_goods_context(text):
        return False
    return not extract_customer_question(text).strip()


def extract_goods_id(value: str) -> str:
    """从合并上下文里取出买家正在咨询的官方商品ID。

    严格模式：只接受出现过的**唯一**纯数字ID。卡片文本来自平台回显，
    但同一批次可能同时含多张不同商品的卡片（买家连发多个商品），此时
    无法确定买家问的是哪一个，宁可返回空让上层照常询问，也不能锁错
    商品——锁错会让知识库按另一个商品的属性回答。
    """
    text = str(value or "")
    if not text:
        return ""
    found = []
    for pattern in _GOODS_ID_PATTERNS:
        for match in pattern.finditer(text):
            goods_id = match.group(1)
            if goods_id not in found:
                found.append(goods_id)
    return found[0] if len(found) == 1 else ""


# 买家专属单号：分段订单号（如 261019-032275229073450）、连续 9 位以上的
# 订单号/快递单号/手机号。服装知识里的尺码克重（85-95、115-125）等短数字
# 都不会被命中。
_BUYER_IDENTIFIER_RE = re.compile(r"\d{4,}[-—]\d{5,}|\d{9,}")


def mask_buyer_identifiers(value: str) -> str:
    """把文本里的买家专属单号替换为占位符。

    案例库与人工确认回复按店铺共享给**所有**买家。历史自动学习曾把当时
    买家的订单号原样存进案例，检索命中后模型会把上一位买家的单号复述给
    新买家。渲染与写入两侧统一掩码：单号本身对新买家毫无意义，掩掉后
    案例其余文案仍可复用。
    """
    return _BUYER_IDENTIFIER_RE.sub("【单号已隐去】", str(value or ""))


def is_context_acknowledgement(value: str) -> bool:
    """Detect a short acknowledgement commonly sent after a card request."""
    question = extract_customer_question(value).replace(" ", "")
    return bool(re.fullmatch(
        r"(?:发了(?:已经|哦|哈)?|已经发了|发好了|给你了|发过去了|看到了吗|收到了吗|好的|好嘞|嗯嗯|行了)",
        question,
    ))


# 平台工单通知会作为消息落进聊天记录，句式是平台话术不是买家提问。
_PLATFORM_NOTICE_RE = re.compile(
    r"已为您创建为工单|消费者反馈的订单问题|消费者要求(?:换货|退款)|消费者对商品不满意"
    r"|机器人(?:识别到|担心)|请及时跟进")
# 买家发的图片以链接形式落进聊天记录。
_IMAGE_MESSAGE_RE = re.compile(r"^https?://")
# 纯表情/纯标点：[]表情、emoji 或全角标点组成，不含任何文字数字。
_NON_QUESTION_RE = re.compile(r"^(?:\[[^\[\]]{1,8}\]|[^\u4e00-\u9fa5A-Za-z0-9])+$")
# 指代不明的短句（這個/那个/刚才那个/不是给你了吗）：没有可检索的话题，
# 学进去就是一条永远答非所问的条目（真实数据里出现过「這個」→ 拒收话术）。
_AMBIGUOUS_SHORT_RE = re.compile(
    r"^(?:[这這][个個]|[那][个個]|這|这|那|它|他|她|刚才(?:那个|这个)?|刚刚(?:那个|这个)?"
    r"|不是(?:[给給]|[說说])你了?[吗嗎嘛]?)$"
)


def is_test_only_note(value: str) -> bool:
    """An explicit operator label excludes a test conversation from shop knowledge."""
    return isinstance(value, str) and value.strip() == "仅测试"


def is_learnable_question(value: str) -> bool:
    """判断聊天记录里的一条买家消息能否作为问答对学进案例库。

    案例按店铺共享，问句标题同时是检索 key。历史上自动学习把图片链接、
    平台工单通知、纯表情、卡片 JSON 都当成问句存了进去，检索时会被
    相似度误命中、回复时还可能复述坏文案。这是入库前的最后一道门禁。
    """
    text = str(value or "").strip()
    if not text or is_test_only_note(text):
        return False
    if is_card_only_context(text):
        return False
    if text.startswith("{"):
        # 平台同步回执（{"uid":...,"result":"ok","status":1}）、图片元数据
        # （{"type":"image",...}）等机器 JSON 都会以买家消息形态落进聊天
        # 记录，但没有任何 JSON 是买家的自然语言提问。
        return False
    if _IMAGE_MESSAGE_RE.match(text):
        return False
    if _PLATFORM_NOTICE_RE.search(text):
        return False
    if _NON_QUESTION_RE.fullmatch(text):
        return False
    if _AMBIGUOUS_SHORT_RE.fullmatch(text):
        return False
    if _GREETING_RE.fullmatch(text.strip()):
        return False
    question = extract_customer_question(text).strip()
    if len(question) < 2:
        return False
    # 纯确认应答/客套致谢（好的/嗯嗯/谢谢亲）不是提问：作为问句标题会命中
    # 一切同类查询。放在问句门禁内部，任何调用方都拿不到这类标题。
    if is_pure_acknowledgement(question):
        return False
    # 无信息量的口语残句（人呢/无语/收到这个/拍了）：不是可检索的提问，
    # 学进去只会稀释检索结果。「线头」「门襟」这类短名词提问是有效的，
    # 不能用长度一刀切。
    if _JUNK_SHORT_RE.fullmatch(question):
        return False
    return True


# 只有情绪/指代/操作确认、没有业务信息的残句。
_JUNK_SHORT_RE = re.compile(
    r"^(?:人呢?|人哪去了|有人吗|无语|服了|醉了|唉+|哎+|收到这个|发给你了|"
    r"看看这个|看下这个|第二[个条]?|第[一二三四五六七八九十]个|"
    r"已?拍(?:好|下)?了?|已?下单了?|已?付款了?|付了|买了)$"
)
# 问候/寒暄（你好/哈喽/早上好…）：当问句标题会命中一切真实提问，
# 答案又是「有什么可以帮您」式的空话，学进去只会让模型输出寒暄。
_GREETING_RE = re.compile(
    r"^(?:你好|您好|哈喽|哈罗|嗨|hi|hello|早上好|中午好|下午好|晚上好)"
    r"[呀哈哦!！.。~～\s]*$",
    re.IGNORECASE,
)


# 无信息量的确认应答：作为问句标题会命中任何未来的同类查询，污染检索。
_PURE_ACK_RE = re.compile(
    r"^(?:好的|好嘞|嗯嗯?|哦哦?|噢|收到|了解|行吧?|好吧?|OK|ok|okk|是的?|对的?|没错|是呀|是啊|对呀|对啊)"
    r"[呢哈哦呀滴啦亲~～!！.。]*$"
)
# 纯客套致谢（「好的，谢谢」「谢谢亲」...）：答案通常是「不客气」，学进去
# 只会让检索用客套话命中真实问题。
_POLITE_THANKS_RE = re.compile(
    r"^(?:好的?|嗯+|哦+|收到|行|太|非常|真是|真的|很|多|的|你|您|亲|老板|了"
    r"|知道了?|明白了?|懂了"
    r"|[，,\s!！。.~～])*(?:谢谢|谢了|多谢|感谢)"
    r"(?:你|您|亲|老板|啦|哈|哦|呀|呢|了|[，,\s!！。.~～])*$"
)
# 礼节性收尾答案（不客气/不用谢/好的/嗯）：没有可复用的业务信息。
_POLITE_CLOSING_ANSWER_RE = re.compile(
    r"^(?:不客气|不用谢|不谢|好的?|嗯+|哦+|收到|行)[啦哈哦呀呢了!！。.~～]*$"
)


def is_pure_acknowledgement(value: str) -> bool:
    """无信息量的确认应答（好的/嗯嗯/哦哦...），不适合作问句标题。"""
    text = str(value or "").strip()
    return bool(_PURE_ACK_RE.fullmatch(text) or _POLITE_THANKS_RE.fullmatch(text))


# 承接型买家消息：本身是呼叫或对上一轮的应答（「人工」「看到了吗」「好👌🏻」），
# 对它的回复绑定前文细节（如「我这就按3cm给您申请补偿」），单独作为问句
# 标题检索出来必然答非所问。2026-11-04 存量里出现过
# 「人工 -> 裙子安全裤这块我帮您看」「好👌🏻 -> 我这就按3cm给您申请补偿」。
_CONTEXT_BOUND_QUESTION_RE = re.compile(
    r"^(?:人工+|人呢|有人吗|看到了?吗|看见了吗|收到了?吗|已?[看收]到[!！。]*"
    r"|好[的了]?[👌🏻👍✅💪]*[呀呢哈哦~～!！。]*)$"
)


def is_context_bound_question(value: str) -> bool:
    """承接型问句：回复依赖上一轮内容，不能作为独立问答学习。"""
    text = str(value or "").strip()
    if not text:
        return False
    return bool(_CONTEXT_BOUND_QUESTION_RE.fullmatch(text))


# 历史退化回复的内部措辞/万金油反问——作为答案学进去会教模型复述
# 「客户反馈做工问题，先安抚并了解具体部位」这类不该让买家看到的元话语。
# 注意「想了解哪方面」的各种变体（您/的/是 都可能省略）：真实数据里出现过
# 「涤纶面料，薄款正常穿不透。想了解哪方面？」这种答非所问的拼接回复。
_ANSWER_META_RE = re.compile(
    r"先安抚|安抚并|引导买家|内部话术"
    r"|想(?:了解|看|咨询|问)(?:的|是)*哪(?:一)?方面"
    r"|想(?:了解|看|咨询|问).{0,14}(?:还是|哪一个)"
    r"|想(?:了解|看|咨询|问|确认).{0,40}哪一项"
    r"|想(?:了解|看|咨询|问|确认)(?:的|是)?[^。？！?]{0,6}①"
    r"|您是?想.{0,40}哪(?:个|一项)"
    r"|有(?:什么|啥)可以帮您"
    r"|商品卡片里没有显示|我不想凭空猜"
    # 写给客服看的动作指令（「并向买家解释」「不直接承诺仅退款」）：
    # 买家侧正常回复只会说「没法直接承诺」，不会用「向买家」这种第三人称。
    r"|向买家|对买家|买家解释|不直接承诺"
)


def is_learnable_answer(value: str) -> bool:
    """判断一条客服回复能否作为问答对的答案学进案例库。

    问句门禁管「问得像不像问题」，答案门禁管「答得值不值得学」：
    纯确认应答（好的呢/嗯嗯）、内部措辞泄漏、万金油反问兜底都不该进
    案例池；「在的亲」这类合法短答复保留。
    """
    text = str(value or "").strip()
    if len(text) < 3:
        return False
    if is_pure_acknowledgement(text) or _POLITE_CLOSING_ANSWER_RE.fullmatch(text):
        return False
    if _ANSWER_META_RE.search(text):
        return False
    return True


# 问答主题一致性：历史案例库里有「什么面料起球不 -> 这款活动价23.9元」这种
# 完全跑题的配对（检索命中后会把价格答案回给问面料的人）。做法保守：
# 问句只命中单一主题、且答案带有其它主题词却完全不含问句主题时判为跑题。
_TOPIC_KEYWORDS = {
    "面料": ("面料", "材质", "料子", "什么料", "布料", "涤纶", "聚酯", "棉", "针织",
             "起球", "掉色", "缩水", "扎肤", "扎不扎", "薄厚", "透气", "静电",
             "弹力", "弹性", "手感", "瑕疵", "不对称", "一高一低", "长短不一",
             "开线", "走线"),
    "尺码": ("尺码", "码数", "尺码表", "衣长", "胸围", "腰围", "肩宽", "体重",
             "身高", "斤", "版型", "显瘦", "显胖", "大码"),
    "物流": ("物流", "快递", "发货", "发出", "单号", "派送", "到货", "签收",
             "中转", "转运", "催件", "揽收"),
    "售后": ("退货", "退款", "换货", "售后", "补发", "运费险", "退货码",
             "申诉", "工单", "拒收"),
    "价格": ("价格", "元", "优惠", "活动价", "便宜", "优惠券", "满减", "降价", "返现"),
}

def _topics_of(text):
    text = str(text or "")
    return {topic for topic, words in _TOPIC_KEYWORDS.items()
            if any(word in text for word in words)}


# 语义相邻的主题：换码→换货流程、未发货→售后、返现→补偿 都是合理回答，
# 不能按跑题拒掉。只有远距主题（面料↔价格/物流、尺码↔物流、售后↔面料…）
# 才判定为答非所问。
_ADJACENT_TOPIC_PAIRS = {
    frozenset(("尺码", "售后")),
    frozenset(("物流", "售后")),
    frozenset(("价格", "售后")),
}


def is_topic_matched(question: str, answer: str) -> bool:
    """问句与答案是否属于同一主题（保守判定，拿不准一律放行）。"""
    q_topics = _topics_of(question)
    if len(q_topics) != 1:
        return True
    a_topics = _topics_of(answer)
    if not a_topics:
        return True
    if q_topics & a_topics:
        return True
    question_topic = next(iter(q_topics))
    return any(frozenset((question_topic, answer_topic)) in _ADJACENT_TOPIC_PAIRS
               for answer_topic in a_topics)

