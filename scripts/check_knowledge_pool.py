"""案例池质量巡检：用学习门禁的标准复查全部启用案例。

    python -X utf8 scripts/check_knowledge_pool.py          # 打印明细，有问题退出 1

门禁五重（与 database/chat_record_service.py 的自动学习入口一致）：
纯确认应答 / 承接型问句 / 问句不合格 / 答案内部语或万金油 / 问答案跑题。

注意：门禁是保守的，个别「可疑」条目人工确认后可能合理（例如
「商品的质量，颜色，布料全部不一样 -> 引导申诉售后」是合格回复，
但按主题词判定为跑题）。本脚本用于**发现候选**，最终去留由人工在
知识库界面停用/启用，不要写成自动停用。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.customer_query import (  # noqa: E402
    is_context_bound_question,
    is_learnable_answer,
    is_learnable_question,
    is_pure_acknowledgement,
    is_topic_matched,
)

# 人工确认保留的保守误报（2026-11-04 逐条核实，备份在 runtime/*.json）。
# 门禁按主题词交集判"跑题"，但人工客服常有跨主题的合理处置：
#   - 2253: 质量问题 -> 引导申诉售后（售后处置，不带质量词）
#   - 1816: 弹力紧绷 -> 建议换大一码（尺码方案，不带面料词）
# 出现在这里 ≠ 永久豁免：若案例内容被编辑过需重新人工核实。
KNOWN_FALSE_POSITIVES = {
    2253: "质量问题引导申诉售后，跨主题但合理（2026-11-04 人工确认）",
    1816: "弹力紧绷建议换码，跨主题但合理（2026-11-04 人工确认改写后保留）",
}


def scan_pool(service) -> dict:
    """扫描全部启用案例，返回 {total, breakdown, bad}。

    bad 每项含 id/shop_id/title/reason，按严重度排序（跑题 > 答案 >
    问句 > 承接型 > 纯确认）。KNOWN_FALSE_POSITIVES 中已人工确认的
    条目不计入 bad（避免 WARN 信号疲劳），总数仍含它们。
    """
    from sqlalchemy import select

    from database.models import CustomerServiceKnowledge

    with service.get_session() as session:
        rows = list(session.scalars(select(CustomerServiceKnowledge).where(
            CustomerServiceKnowledge.enabled == True)))  # noqa: E712

    return evaluate_pool((row.id, row.shop_id, row.title, row.content) for row in rows)


def evaluate_pool(rows) -> dict:
    """Evaluate already-loaded rows without opening a database session."""
    checks = (
        ("跑题", lambda q, a: not is_topic_matched(q, a)),
        ("答案不合格", lambda q, a: not is_learnable_answer(a)),
        ("问句不合格", lambda q, a: not is_learnable_question(q)),
        ("承接型", lambda q, a: is_context_bound_question(q)),
        ("纯确认", lambda q, a: is_pure_acknowledgement(q)),
    )
    breakdown = {name: 0 for name, _ in checks}
    bad = []
    total = 0
    for row_id, shop_id, title, content in rows:
        total += 1
        question = (title or "").strip()
        answer = (content or "").strip()
        reason = None
        for name, check in checks:
            if check(question, answer):
                reason = name
                break
        if reason is not None and row_id in KNOWN_FALSE_POSITIVES:
            continue
        if reason is not None:
            breakdown[reason] += 1
            bad.append({
                "id": row_id, "shop_id": shop_id,
                "title": question, "answer": answer,
                "reason": reason,
            })
    return {"total": total, "breakdown": breakdown, "bad": bad}


def main() -> int:
    from database.knowledge_service import KnowledgeService

    result = scan_pool(KnowledgeService())
    print(f"启用案例 {result['total']} 条")
    for name, count in result["breakdown"].items():
        print(f"  {name}: {count}")
    if result["bad"]:
        print(f"\n可疑明细（人工到知识库界面核实，勿自动停用）:")
        for item in result["bad"][:30]:
            print(f"  id={item['id']} shop={item['shop_id']} [{item['reason']}] "
                  f"{item['title'][:22]!r} -> {item['answer'][:44]!r}")
        if len(result["bad"]) > 30:
            print(f"  ... 共 {len(result['bad'])} 条")
        return 1
    print("全部通过现有门禁")
    return 0


if __name__ == "__main__":
    sys.exit(main())
