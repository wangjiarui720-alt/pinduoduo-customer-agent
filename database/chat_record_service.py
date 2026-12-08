# -*- coding: utf-8 -*-
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy import select, delete
from sqlalchemy.orm import Session
from database.db_manager import db_manager
from database.models import Base, ChatRecord
from core.customer_query import (
    extract_customer_question,
    is_context_bound_question,
    is_learnable_answer,
    is_learnable_question,
    is_pure_acknowledgement,
    is_topic_matched,
)
from utils.logger_loguru import get_logger

logger = get_logger("ChatRecordService")


class ChatRecordService:
    """聊天记录收集与学习服务。"""

    def __init__(self):
        self.session_factory = db_manager.Session
        Base.metadata.create_all(db_manager.engine)

    def get_session(self) -> Session:
        return self.session_factory()

    def add_record(self, shop_key: str, shop_name: Optional[str], customer_uid: Optional[str], role: str, content: str) -> bool:
        content = (content or "").strip()
        if not content:
            return False
        try:
            with self.get_session() as session:
                record = ChatRecord(
                    shop_key=str(shop_key),
                    shop_name=shop_name,
                    customer_uid=str(customer_uid) if customer_uid is not None else None,
                    role=role,
                    content=content,
                    is_learned=False,
                )
                session.add(record)
                session.commit()
            return True
        except Exception as e:
            logger.error(f"保存聊天记录失败: {e}")
            return False

    def list_records(self, limit: int = 500, shop_key: Optional[str] = None, *, strict: bool = False) -> List[ChatRecord]:
        try:
            with self.get_session() as session:
                stmt = select(ChatRecord).order_by(ChatRecord.created_at.desc(), ChatRecord.id.desc()).limit(limit)
                if shop_key:
                    stmt = stmt.where(ChatRecord.shop_key == shop_key)
                return list(session.scalars(stmt))
        except Exception as e:
            logger.error(f"读取聊天记录失败: {e}")
            if strict:
                raise RuntimeError("读取聊天记录失败") from e
            return []

    def get_conversation(self, shop_key: str, customer_uid: Optional[str], limit: int = 30) -> List[ChatRecord]:
        """按时间升序返回某买家最近的对话上下文（人工复核弹窗用）。"""
        try:
            with self.get_session() as session:
                stmt = (
                    select(ChatRecord)
                    .where(ChatRecord.shop_key == str(shop_key or ""))
                    .order_by(ChatRecord.created_at.asc(), ChatRecord.id.asc())
                )
                if customer_uid:
                    stmt = stmt.where(ChatRecord.customer_uid == str(customer_uid))
                rows = list(session.scalars(stmt))
                return rows[-limit:] if len(rows) > limit else rows
        except Exception as e:
            logger.error(f"读取对话上下文失败: {e}")
            return []

    def get_shop_keys(self) -> List[Tuple[str, str]]:
        try:
            with self.get_session() as session:
                stmt = select(ChatRecord.shop_key, ChatRecord.shop_name).distinct().order_by(ChatRecord.shop_key)
                rows = session.execute(stmt).all()
                return [(str(r[0]), r[1] or "") for r in rows]
        except Exception as e:
            logger.error(f"读取店铺标识失败: {e}")
            return []

    def get_learnable_pairs(self, shop_key: str, limit: int = 200) -> List[Dict[str, str]]:
        """把同一买家连续出现的 customer -> assistant 作为一条可学习问答。"""
        pairs, _ = self.consume_learnable_pairs(shop_key, limit=limit)
        return pairs

    def consume_learnable_pairs(
        self, shop_key: str, limit: int = 200
    ) -> tuple[List[Dict[str, str]], List[int]]:
        """扫描未学习记录并返回 (有效问答对, 已处理记录ID)。

        「已处理」= 本次扫描确认不能构成问答对的记录（同步回执 JSON、
        图片链接、纯表情、落单的 customer/human 记录等）。调用方必须把
        它们标记 is_learned，否则扫描窗口永远停在最老的一批坏记录上，
        后面的正常问答永远进不了 200 条窗口（学习饥饿）。
        """
        try:
            with self.get_session() as session:
                stmt = (
                    select(ChatRecord)
                    .where(ChatRecord.shop_key == shop_key, ChatRecord.is_learned == False)
                    .order_by(ChatRecord.created_at.asc(), ChatRecord.id.asc())
                    .limit(limit)
                )
                records = list(session.scalars(stmt))
                from core.reception_followup import linked_training_pairs
                confirmed = linked_training_pairs(session, [r.id for r in records if r.role == "assistant"])
            # A source already linked to a staff answer is accounted for with that answer.
            source_ids = {original for _, original in confirmed.values()}
            pairs: List[Dict[str, str]] = []
            processed: List[int] = []
            # 平台事件文本（系统通知被记成 customer）不参与配对：它不是买家
            # 提问，且会隔断「真实问题 → 人工兜底回复」的配对——事件夹在
            # 中间时整对被拒出窗，人工答案学不到（人工介入率的反面损失）。
            # 这里透明移除事件记录（标记已处理），让前后真实消息相邻配对。
            scan: List[ChatRecord] = []
            for rec in records:
                if rec.id in source_ids:
                    continue
                if rec.role == "customer" and self._is_system_push_message(rec.content):
                    processed.append(rec.id)
                    continue
                scan.append(rec)
            records = scan
            i = 0
            while i < len(records):
                current = records[i]
                nxt = records[i + 1] if i + 1 < len(records) else None
                if current.id in confirmed:
                    question, source_id = confirmed[current.id]
                    answer_record = current
                    i += 1
                elif (nxt is not None and current.role == "customer" and nxt.role == "assistant"
                      and nxt.id not in confirmed and current.platform == nxt.platform
                      and current.customer_uid == nxt.customer_uid):
                    question, source_id = current.content.strip(), current.id
                    answer_record = nxt
                    i += 2
                else:
                    processed.append(current.id)
                    i += 1
                    continue

                answer = answer_record.content.strip()
                record_ids = [source_id, answer_record.id]
                if (self._is_goods_card_message(question)
                        or self._is_system_push_message(question)
                        or self._is_goods_card_message(answer)
                        or not is_learnable_question(question)
                        or is_pure_acknowledgement(question)
                        or is_context_bound_question(question)
                        or not is_learnable_answer(answer)
                        or not is_topic_matched(question, answer)):
                    processed.extend(record_ids)
                    continue
                cleaned = extract_customer_question(question).strip()
                pairs.append({
                    "shop_key": str(current.shop_key),
                    "shop_name": current.shop_name or "",
                    "customer_uid": str(current.customer_uid or ""),
                    "question": cleaned or question,
                    "answer": answer,
                    "record_ids": record_ids,
                })
            return pairs, processed
        except Exception as e:
            logger.error(f"生成可学习问答失败: {e}")
            return [], []

    @staticmethod
    def _is_goods_card_message(content: str) -> bool:
        """判断一条消息是否为商品卡片（卡片数据不应被当作问答学习）。

        识别两类形态：① 合并进消息的卡片摘要（含“商品卡片/商品ID/商品：”标记）；
        ② 商品卡片 JSON 元数据（含 goods_id/goodsID/goods_name 等典型字段）。
        """
        text = (content or "").strip()
        if not text:
            return True
        if any(marker in text for marker in ("商品卡片：", "商品ID：", "商品：")):
            return True
        if text.startswith("{"):
            lowered = text.lower()
            if any(key in lowered for key in (
                '"goods_id"', '"goodsid"', '"goods_name"', '"goodsname"',
                '"goods_title"', '"image_url"', '"link"',
            )):
                return True
        return False

    @staticmethod
    def _is_system_push_message(content: str) -> bool:
        """平台系统推送/技术载荷被记成买家消息，不是买家提问，不能进入学习。

        保守拦截（2026-11-04 审计）：不支持的消息类型推送、平台工单通知
        （「已为您创建为工单」）、JSON 技术载荷（如 {"user_id": null}，
        单店存量 2228 条）。买家正常消息不会以花括号/方括号开头。

        2026-11-05 扩展：接入 core/platform_notice.py 统一词表——历史 SKIPPED
        审计发现「机器人未找到对应的回复」「避免平台介入退款」「退货商品已签收」
        等不以方括号开头的平台事件也会流入 chat_records，此前会被当买家提问
        配对学习，污染案例库检索。词表用平台专用长措辞，避免误伤买家正常消息。
        """
        from core.platform_notice import is_platform_notice

        return is_platform_notice((content or "").strip())

    def mark_learned(self, record_ids: List[int]) -> int:
        if not record_ids:
            return 0
        try:
            with self.get_session() as session:
                records = session.query(ChatRecord).filter(ChatRecord.id.in_(record_ids)).all()
                for record in records:
                    record.is_learned = True
                session.commit()
                return len(records)
        except Exception as e:
            logger.error(f"标记已学习失败: {e}")
            return 0

    def clear_records(self, shop_key: Optional[str] = None) -> int:
        try:
            with self.get_session() as session:
                stmt = delete(ChatRecord)
                if shop_key:
                    stmt = stmt.where(ChatRecord.shop_key == shop_key)
                result = session.execute(stmt)
                session.commit()
                return int(result.rowcount or 0)
        except Exception as e:
            logger.error(f"清空聊天记录失败: {e}")
            return 0
