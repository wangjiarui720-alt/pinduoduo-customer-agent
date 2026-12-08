"""聊天学习收割（B-32 对齐，core 侧）。

P-003 统一入库桥把原生接待链收发写入 chat_records 后，本模块把
「买家问题 → 平台确认送达的 AI 回复」配对成学习候选：

- 只配对相邻的 customer→assistant 行（assistant 前的最近一条买家消息），
  role=human 不参与（人工回复不是 AI 自证，按既有约定不自动强化）；
- 只收割未学习行（is_learned=0），收割与标记分离；
- 质量门槛：问题/答案去空白后有最小长度，问答相同不收；
- 去重：同一轮内规范化问题重复的只保留最新一条（以旧回复为准会强化
  过时口径）；
- 只读收割 + 显式标记：知识导入仍走既有 KnowledgeService 人工确认
  链路，本模块绝不自动写知识库（「禁学时零写入」「错误答复不自强化」）。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from utils.logger_loguru import get_logger

logger = get_logger("ChatLearning")

MIN_QUESTION_LEN = 4
MIN_ANSWER_LEN = 2


def _default_session_factory():
    from database.db_manager import db_manager
    return db_manager.Session


def normalize_question(text: str) -> str:
    """规范化问题文本用于去重：去空白与标点差异，小写。"""
    return re.sub(r"[\s，。！？、,.!?：:;；\"'（）()\[\]{}]+", "",
                  str(text or "")).lower()


def _platform_column_available(session) -> bool:
    """旧库可能还没有 chat_records.platform 列（create_all 不加列，
    桥的迁移要等首次写入才跑）；收割是读取路径，遇到旧库按
    platform='' 降级，而不是整体返回空。"""
    from sqlalchemy import inspect as sa_inspect
    try:
        columns = {column["name"] for column in
                   sa_inspect(session.get_bind()).get_columns("chat_records")}
        return "platform" in columns
    except Exception:
        return False


def _load_rows(session, limit):
    from database.models import ChatRecord
    if _platform_column_available(session):
        return session.query(ChatRecord).filter(
            ChatRecord.is_learned.is_(False),
            ChatRecord.role.in_(("customer", "assistant")),
        ).order_by(ChatRecord.shop_key.asc(), ChatRecord.customer_uid.asc(),
                   ChatRecord.created_at.asc(), ChatRecord.id.asc()).limit(limit).all()
    # 旧库：跳过 platform 列，逐列读并按旧数据口径补 platform=''。
    from types import SimpleNamespace
    rows = session.query(
        ChatRecord.id, ChatRecord.shop_key, ChatRecord.shop_name,
        ChatRecord.customer_uid, ChatRecord.role, ChatRecord.content,
    ).filter(
        ChatRecord.is_learned.is_(False),
        ChatRecord.role.in_(("customer", "assistant")),
    ).order_by(ChatRecord.shop_key.asc(), ChatRecord.customer_uid.asc(),
               ChatRecord.created_at.asc(), ChatRecord.id.asc()).limit(limit).all()
    return [SimpleNamespace(id=row.id, shop_key=row.shop_key, shop_name=row.shop_name,
                            customer_uid=row.customer_uid, role=row.role,
                            content=row.content, platform="") for row in rows]


def harvest_pairs(session_factory=None, *, limit: int = 200,
                  min_question_len: int = MIN_QUESTION_LEN,
                  min_answer_len: int = MIN_ANSWER_LEN) -> List[Dict[str, Any]]:
    """收割未学习的学习候选；只读，不改任何行。

    返回按 (platform, shop_key, 时间) 排序的候选列表，每项含
    customer_record_id / assistant_record_id 供精确标记。
    """
    session_factory = session_factory or _default_session_factory
    candidates: List[Dict[str, Any]] = []
    index_by_question: Dict[tuple, int] = {}
    try:
        with session_factory() as session:
            rows = _load_rows(session, limit * 4)
            from core.reception_followup import linked_training_pairs, reusable_staff_pair
            confirmed = linked_training_pairs(session, [row.id for row in rows if row.role == "assistant"])
    except Exception as exc:
        logger.warning(f"学习收割读取失败（返回空）: {type(exc).__name__}: {exc}")
        return []

    pending_customer = None
    for row in rows:
        content = (row.content or "").strip()
        if row.role == "customer":
            pending_customer = row
            continue
        # row.role == "assistant"：与最近的买家消息配对。
        if row.id in confirmed:
            question, customer_id = confirmed[row.id]
            if pending_customer is not None and pending_customer.id == customer_id:
                pending_customer = None
            if not reusable_staff_pair(question, content):
                continue
        else:
            if pending_customer is None:
                continue
            customer_row = pending_customer
            pending_customer = None
            if ((customer_row.shop_key, customer_row.platform, customer_row.customer_uid)
                    != (row.shop_key, row.platform, row.customer_uid)):
                continue
            customer_id = customer_row.id
            question = (customer_row.content or "").strip()
        answer = content
        if len(question) < min_question_len or len(answer) < min_answer_len:
            continue
        if question == answer:
            continue
        key = (str(row.platform or ""), str(row.shop_key or ""), normalize_question(question))
        candidate = {
            "platform": str(row.platform or ""),
            "shop_key": str(row.shop_key or ""),
            "shop_name": row.shop_name or "",
            "customer_uid": row.customer_uid or "",
            "question": question,
            "answer": answer,
            "customer_record_id": customer_id,
            "assistant_record_id": row.id,
        }
        existing = index_by_question.get(key)
        if existing is not None:
            # 同店同问题重复出现：保留最新口径（行按时间升序，后者更新），
            # 旧答案不再进入候选，避免强化过时回复。
            candidates[existing] = candidate
        else:
            index_by_question[key] = len(candidates)
            candidates.append(candidate)
        if len(candidates) >= limit:
            break
    return candidates


def mark_learned(session_factory=None, *, record_ids) -> int:
    """把指定的 assistant 行标记为已学习；返回实际标记条数。

    只接受 assistant 行的 id，防止把买家消息误标。
    """
    ids = [int(value) for value in (record_ids or []) if str(value).strip().lstrip("-").isdigit()]
    if not ids:
        return 0
    session_factory = session_factory or _default_session_factory
    from database.models import ChatRecord
    try:
        with session_factory() as session:
            updated = session.query(ChatRecord).filter(
                ChatRecord.id.in_(ids),
                ChatRecord.role == "assistant",
            ).update({ChatRecord.is_learned: True}, synchronize_session=False)
            session.commit()
        return int(updated or 0)
    except Exception as exc:
        logger.warning(f"学习标记失败: {type(exc).__name__}: {exc}")
        return 0
