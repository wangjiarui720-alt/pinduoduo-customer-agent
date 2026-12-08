"""
回复质检检查器（OneDesk 1:1 E10 ReplyQuality）
================================================

对 AI 生成的回复做内容质检，产出可复核的问题标注。原程序 ReplyQualityVM
提供「回复质量记录 + 编辑修正」，但缺少自动检查维度（矩阵 L201 指出的
缺口）；本模块补齐内容侧自动质检，供质检页渲染行内 ⚠ 标注与复核弹窗。

检查维度（只做确定性规则，不做语义判断）：
- 广告法极限词：产品宣称不得使用绝对化用语（广告法第九条）
- 承诺类敏感词：不可对结果做保证性承诺（售后纠纷高危）
- 时长/程度夸大词
- 回复长度异常（过短无信息量 / 过长触顶）

只读纯函数：不访问数据库、不访问网络；失败不影响调用方。
"""
import re

_ACTION_CLAIMS = ("已转人工", "已转接", "已经转接", "已退款", "已经退款", "已赔付",
                  "已为您修改", "已帮您修改", "已安排补发", "已发送商品卡", "已处理退款")
# A completed handoff can be phrased many ways ("已为您转人工", "已经帮您转接客服").
# This chain cannot perform a platform transfer, so every completed-form
# variation has to be caught, not only the shortest one.
_HANDOFF_CLAIM_RE = re.compile(
    r"已(?:经)?(?:为|帮|替|给)?\s*(?:您|你)?\s*转(?:接|给|到|交|交由)?\s*(?:了)?\s*"
    r"(?:人工|客服|人工客服|专人|专员)")


def claims_unperformed_action(*candidates):
    """True when a candidate states an action this chain cannot perform."""
    for text in candidates:
        if not isinstance(text, str) or not text:
            continue
        if any(claim in text for claim in _ACTION_CLAIMS):
            return True
        if _HANDOFF_CLAIM_RE.search(text):
            return True
    return False


# 广告法极限词（第九条绝对化用语；按词干匹配，容忍变体）
_AD_LAW_TERMS = (
    "最好", "最佳", "最优", "最强", "最先进", "最便宜", "最低价", "最高级",
    "第一品牌", "全网第一", "行业第一", "销量第一", "排名第一", "TOP1",
    "国家级", "世界级", "顶级", "王牌", "独家", "独一无二",
    "全网最低", "史上最", "绝无仅有", "万能",
)
# 承诺类敏感词（结果保证，售后纠纷高危）
_PROMISE_TERMS = (
    "保证", "绝对", "肯定", "必然", "永久", "终身", "包治", "根治",
    "百分百", "100%", "百分之百", "一定", "必定", "绝不",
)
# 程度夸大词（提示性，非违规但需复核）
_EXAGGERATE_TERMS = (
    "神奇", "特效", "神器", "立竿见影", "一次见效", "秒杀全场",
)

_KIND_AD_LAW = "ad_law"
_KIND_PROMISE = "promise"
_KIND_EXAGGERATE = "exaggerate"
_KIND_LENGTH = "length"

_KIND_LABELS = {
    _KIND_AD_LAW: "广告法极限词",
    _KIND_PROMISE: "承诺类敏感词",
    _KIND_EXAGGERATE: "程度夸大词",
    _KIND_LENGTH: "长度异常",
}

_MAX_REPLY_LENGTH = 500
_MIN_REPLY_LENGTH = 4


def _find_terms(text: str, terms) -> list:
    found = []
    lowered = text.lower()
    for term in terms:
        if term.lower() in lowered:
            found.append(term)
    return found


def check_reply(text: str) -> list:
    """质检一条回复，返回问题列表 [{kind, kind_label, term, advice}]。

    无问题时返回空列表。文本为空/非字符串时返回 []（由调用方决定空值语义）。
    """
    if not isinstance(text, str) or not text.strip():
        return []
    issues = []
    for kind, terms in (
        (_KIND_AD_LAW, _AD_LAW_TERMS),
        (_KIND_PROMISE, _PROMISE_TERMS),
        (_KIND_EXAGGERATE, _EXAGGERATE_TERMS),
    ):
        for term in _find_terms(text, terms):
            issues.append({
                "kind": kind,
                "kind_label": _KIND_LABELS[kind],
                "term": term,
                "advice": _advice_for(kind),
            })
    stripped_len = len(text.strip())
    if stripped_len < _MIN_REPLY_LENGTH:
        issues.append({
            "kind": _KIND_LENGTH, "kind_label": _KIND_LABELS[_KIND_LENGTH],
            "term": f"{stripped_len} 字",
            "advice": "回复过短，可能缺少有效信息，请复核。",
        })
    elif stripped_len > _MAX_REPLY_LENGTH:
        issues.append({
            "kind": _KIND_LENGTH, "kind_label": _KIND_LABELS[_KIND_LENGTH],
            "term": f"{stripped_len} 字",
            "advice": "回复过长，买家阅读负担大，建议精简。",
        })
    return issues


def _advice_for(kind: str) -> str:
    return {
        _KIND_AD_LAW: "广告法禁止绝对化用语，建议改为「很适合」「深受欢迎」等表述。",
        _KIND_PROMISE: "对结果的保证性承诺易引发售后纠纷，建议改为「通常」「多数情况下」。",
        _KIND_EXAGGERATE: "程度夸大词需人工确认商品是否真有此效果。",
    }[kind]


def quality_markdown_label(text: str) -> str:
    """质检结果的单行摘要（空字符串表示无问题）。"""
    issues = check_reply(text)
    if not issues:
        return ""
    return "；".join(f"{i['kind_label']}「{i['term']}」" for i in issues)


def dedupe_terms(issues: list) -> list:
    """同词多类命中时去重（保留首个）。"""
    seen = set()
    unique = []
    for issue in issues:
        key = (issue.get("kind"), issue.get("term"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return unique
