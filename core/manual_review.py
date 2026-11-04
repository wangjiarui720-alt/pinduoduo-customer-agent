"""含糊回复检测与人工复核队列。

闭环：AI 回复含糊/无法直接回答 -> 自动入队并提示人工 -> 人工填写回复
（入库为已处理案例）-> 后续相似问题检索命中时注入人工确认过的回复。

所有写库均为尽力而为，失败只记日志，不阻塞自动回复主链路。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

# 强信号：回复承认缺失、推给人工、或空头承诺。命中即判定"无法直接回答"。
VAGUE_STRONG_PATTERNS = [
    r"建议.{0,10}(问[下一下]?客服|咨询客服|联系客服|问下|确认下)",
    r"帮您(问[下一下]?|核实|查询|确认|咨询)",
    r"稍后(回复|联系|告诉|通知|发)您",
    r"页面.{0,4}[没未]标|没有标注|未标注|详情页.{0,4}[没未]写|详情页没有|页面[没未]写",
    r"确实没有|这边确实没有|我们这[边里]没有|我这边[没未]有|我这里[没未]有|确实没[写标注]",
    r"不确定|不太清楚|不清楚|不知道|没法确定|无法确定|无法确认|没法确认|确认不了|核实不了",
    r"需要(核实|再确认|确认一下|查询一下|问一下|问下)",
    r"帮您核实后再联系|核实后再联系您",
    r"等[我我们]确认|等我核实",
    # 信息缺失/无法核实：图片没收到、查不到、没显示等卡住场景
    r"没[有能]?(收到|收到您|收到你)|收不到|未收到|没收到",
    r"核实不到|查不到|确认不到|搜不到|找不到|查询不到|确认不了",
    r"没(显示|显示出来|出来|发成功|成功)|发送失败|发不出去|传不上去",
    r"这边(收|显示|加载)(不|没)|我这边(收|显示|加载)(不|没)",
]

# 弱信号：仅作原因补充，不单独触发（避免误伤"以详情页尺码表为准"等正常补充）。
VAGUE_WEAK_PATTERNS = [
    r"以(详情页|页面|商家)为准",
    r"看详情页",
]


def detect_vague_reply(question: str, reply: str, fallback: bool = False) -> Tuple[bool, str]:
    """检测回复是否含糊/无法直接回答。

    Returns:
        (is_vague, reason)：is_vague 为 True 时应提示人工；reason 为触发原因。
    """
    if fallback:
        return True, "ai_fallback"
    text = str(reply or "")
    if not text.strip():
        return True, "empty_reply"
    for pattern in VAGUE_STRONG_PATTERNS:
        if re.search(pattern, text):
            return True, f"vague:{pattern}"
    for pattern in VAGUE_WEAK_PATTERNS:
        if re.search(pattern, text):
            # 弱信号需要同时存在"无法直接回答"上下文才算含糊
            combined = f"{str(question or '')}\n{text}"
            if any(re.search(p, combined) for p in VAGUE_STRONG_PATTERNS):
                return True, f"vague_weak:{pattern}"
    return False, ""


def _normalize_key(text: str) -> str:
    """入队去重键：去空白、截断。"""
    return re.sub(r"\s+", "", str(text or ""))[:120]


def enqueue_review(
    shop_id: str,
    buyer_uid: str,
    question: str,
    ai_reply: str,
    reason: str,
    shop_name: str = "",
) -> Optional[int]:
    """写入一条待人工复核记录（幂等：同店铺+买家+问题去重）。"""
    try:
        from database.db_manager import db_manager
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy import select
        from database.models import ManualReviewRecord

        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        key = _normalize_key(question)
        with Session() as session:
            existing = session.execute(
                select(ManualReviewRecord).where(
                    ManualReviewRecord.shop_key == str(shop_id or ""),
                    ManualReviewRecord.buyer_uid == str(buyer_uid or ""),
                    ManualReviewRecord.question_key == key,
                    ManualReviewRecord.status == "pending",
                )
            ).scalars().first()
            if existing:
                return None
            record = ManualReviewRecord(
                shop_key=str(shop_id or ""),
                shop_name=str(shop_name or ""),
                buyer_uid=str(buyer_uid or ""),
                question_key=key,
                question=str(question or ""),
                ai_reply=str(ai_reply or ""),
                reason=str(reason or ""),
                status="pending",
            )
            session.add(record)
            session.commit()
            return record.id
    except Exception as exc:  # pragma: no cover - 尽力而为
        try:
            from utils.logger_loguru import get_logger
            get_logger("manual_review").warning(f"入队失败: {exc}")
        except Exception:
            pass
        return None


def list_pending_reviews(limit: int = 50, *, strict: bool = False) -> List[Dict[str, Any]]:
    """列出待人工处理记录；UI 使用 strict 区分读取失败和空队列。"""
    try:
        from database.db_manager import db_manager
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy import select
        from database.models import ManualReviewRecord

        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            rows = session.execute(
                select(ManualReviewRecord)
                .where(ManualReviewRecord.status == "pending")
                .order_by(ManualReviewRecord.created_at.desc())
                .limit(limit)
            ).scalars().all()
            return [
                {
                    "id": row.id,
                    "shop_key": row.shop_key,
                    "shop_name": row.shop_name,
                    "buyer_uid": row.buyer_uid,
                    "question": row.question,
                    "ai_reply": row.ai_reply,
                    "reason": row.reason,
                    "created_at": row.created_at,
                }
                for row in rows
            ]
    except Exception as exc:  # pragma: no cover
        try:
            from utils.logger_loguru import get_logger
            get_logger("manual_review").warning(f"查询待办失败: {exc}")
        except Exception:
            pass
        if strict:
            raise RuntimeError("人工复核列表读取失败，请稍后重新打开") from exc
        return []


def pending_count(*, strict: bool = False) -> int:
    """待人工处理数量；strict 模式将读取失败交给调用方显示。"""
    try:
        from database.db_manager import db_manager
        from sqlalchemy import func, select
        from sqlalchemy.orm import sessionmaker
        from database.models import ManualReviewRecord

        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            return int(
                session.execute(
                    select(func.count(ManualReviewRecord.id)).where(
                        ManualReviewRecord.status == "pending"
                    )
                ).scalar_one()
            )
    except Exception as exc:
        if strict:
            raise RuntimeError("人工复核数量读取失败") from exc
        return 0


def dismiss_review(review_id: int) -> bool:
    """将选中待办移出人工队列，保留记录且不生成学习案例。"""
    try:
        from database.db_manager import db_manager
        from sqlalchemy import select, update
        from sqlalchemy.orm import sessionmaker
        from database.models import ManualReviewRecord

        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            result = session.execute(
                update(ManualReviewRecord)
                .where(
                    ManualReviewRecord.id == int(review_id),
                    ManualReviewRecord.status == "pending",
                )
                .values(status="ignored", handled_at=datetime.now())
            )
            if result.rowcount:
                session.commit()
                return True
            # Repeating the same dismissal is safe, but a stale dialog must
            # never overwrite a review already saved as a learning case.
            return session.execute(
                select(ManualReviewRecord.status).where(ManualReviewRecord.id == int(review_id))
            ).scalar_one_or_none() == "ignored"
    except Exception as exc:
        from utils.logger_loguru import get_logger
        get_logger("manual_review").warning(f"移出人工队列失败: {exc}")
        return False


def resolve_review(review_id: int, human_reply: str, note: str = "") -> bool:
    """标记已处理并保存人工回复（即学习样本）。"""
    try:
        from database.db_manager import db_manager
        from sqlalchemy.orm import sessionmaker
        from database.models import ManualReviewRecord

        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            record = session.get(ManualReviewRecord, int(review_id))
            if not record:
                return False
            record.status = "handled"
            record.human_reply = str(human_reply or "")
            record.note = str(note or "")
            record.handled_at = datetime.now()
            session.commit()
            return True
    except Exception:  # pragma: no cover
        return False


def extract_image_urls(payload) -> List[str]:
    """递归提取 payload 中的 http(s) 图片 URL（人工审核上下文显示缩略图用）。"""
    urls: List[str] = []

    def walk(node):
        if isinstance(node, str):
            match = re.search(r"https?://[^\s\"'<>()\[\]]+", node)
            if match and match.group(0) not in urls:
                urls.append(match.group(0))
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, (list, tuple)):
            for value in node:
                walk(value)

    walk(payload)
    return urls[:3]


def find_shop_user_id(shop_id: str) -> Optional[str]:
    """按店铺ID查找账号 user_id（发送人工回复时需要）。"""
    try:
        from database.db_manager import db_manager
        users = {str(item.get("user_id") or "") for item in db_manager.get_all_accounts_with_details()
                 if item.get("channel_name", "pinduoduo") == "pinduoduo"
                 and str(item.get("shop_id") or "") == str(shop_id or "")}
        users.discard("")
        if len(users) == 1:
            return users.pop()
    except Exception:  # pragma: no cover
        pass
    return None


def send_human_reply(review_id: int, human_reply: str) -> Tuple[bool, str]:
    """人工在弹窗填写的回复直接发给买家，成功后标记已处理（成为学习案例）。

    Returns:
        (success, message)：success 为 True 表示已发送并入库。
    """
    reply = str(human_reply or "").strip()
    if not reply:
        return False, "回复内容为空"
    try:
        from database.db_manager import db_manager
        from sqlalchemy.orm import sessionmaker
        from database.models import ManualReviewRecord

        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            record = session.get(ManualReviewRecord, int(review_id))
            if not record:
                return False, "记录不存在"
            shop_id = str(record.shop_key or "")
            buyer_uid = str(record.buyer_uid or "")
        if not shop_id or not buyer_uid:
            return False, "记录缺少店铺或买家信息"
        user_id = find_shop_user_id(shop_id)
        if not user_id:
            return False, f"未找到店铺 {shop_id} 的登录账号，无法发送"
        from Channel.pinduoduo.utils.API.send_message import SendMessage
        sender = SendMessage(shop_id, user_id)
        result = sender.send_text(buyer_uid, reply)
        if not (isinstance(result, dict) and result.get("success")):
            return False, f"平台发送失败: {str(result)[:160]}"
        if resolve_review(review_id, reply, note="人工发送"):
            return True, "已发送给买家，并保存为人工案例"
        return True, "已发送给买家（案例保存失败，请手动处理）"
    except Exception as exc:  # pragma: no cover
        return False, f"发送异常: {exc}"


def _jaccard_similarity(a: str, b: str) -> float:
    """字符级相似度，用于人工案例与买家问题匹配。"""
    if not a or not b:
        return 0.0
    set_a = set(a)
    set_b = set(b)
    if not set_a or not set_b:
        return 0.0
    inter = len(set_a & set_b)
    union = len(set_a | set_b)
    return inter / union if union else 0.0


def search_learned_replies(shop_id: str, query: str, limit: int = 2) -> List[Dict[str, Any]]:
    """检索人工确认过的已处理案例（学习应用）。

    按问题字符相似度打分返回 topN，供注入系统提示作为强参考。
    """
    try:
        from database.db_manager import db_manager
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy import select
        from database.models import ManualReviewRecord

        q = str(query or "").strip()
        if not q:
            return []
        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            rows = session.execute(
                select(ManualReviewRecord).where(
                    ManualReviewRecord.status == "handled",
                    ManualReviewRecord.human_reply.isnot(None),
                    ManualReviewRecord.human_reply != "",
                    ManualReviewRecord.shop_key == str(shop_id or ""),
                )
            ).scalars().all()
            scored = []
            for row in rows:
                question = str(row.question or "")
                if not question:
                    continue
                score = _jaccard_similarity(q, question)
                # 同时考虑买家问题文本长度差异：短问题相似度偏低，放宽阈值
                if score >= 0.28:
                    scored.append(
                        {
                            "question": question,
                            "human_reply": str(row.human_reply or ""),
                            "score": round(score, 3),
                        }
                    )
            scored.sort(key=lambda item: item["score"], reverse=True)
            return scored[:limit]
    except Exception as exc:  # pragma: no cover
        try:
            from utils.logger_loguru import get_logger
            get_logger("manual_review").warning(f"人工案例检索失败: {exc}")
        except Exception:
            pass
        return []


__all__ = [
    "detect_vague_reply",
    "enqueue_review",
    "list_pending_reviews",
    "pending_count",
    "dismiss_review",
    "resolve_review",
    "search_learned_replies",
    "extract_image_urls",
    "find_shop_user_id",
    "send_human_reply",
]
