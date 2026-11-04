# -*- coding: utf-8 -*-
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")

# 1) Append ChatRecord model
models = root / "database" / "models.py"
text = models.read_text(encoding="utf-8")
if "class ChatRecord(Base):" not in text:
    text += '''

class ChatRecord(Base):
    """聊天记录表，自动收集买家和客服回复，用于后续学习。"""
    __tablename__ = 'chat_records'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_key = Column(String(200), nullable=False, index=True, comment='店铺标识')
    shop_name = Column(String(100), nullable=True, comment='店铺名称')
    customer_uid = Column(String(100), nullable=True, comment='买家UID')
    role = Column(String(20), nullable=False, comment='customer/assistant/human')
    content = Column(Text, nullable=False, comment='消息内容')
    is_learned = Column(Boolean, default=False, nullable=False, comment='是否已学习')
    created_at = Column(DateTime, default=datetime.now, comment='记录时间')

    def __repr__(self):
        return f"<ChatRecord(role='{self.role}', content='{self.content[:20]}')>"
'''
    models.write_text(text, encoding="utf-8")
    print("patched models.py")

# 2) Create chat_record_service.py
service_path = root / "database" / "chat_record_service.py"
service_code = '''# -*- coding: utf-8 -*-
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy import select, delete
from sqlalchemy.orm import Session
from database.db_manager import db_manager
from database.models import Base, ChatRecord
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

    def list_records(self, limit: int = 500, shop_key: Optional[str] = None) -> List[ChatRecord]:
        try:
            with self.get_session() as session:
                stmt = select(ChatRecord).order_by(ChatRecord.created_at.desc(), ChatRecord.id.desc()).limit(limit)
                if shop_key:
                    stmt = stmt.where(ChatRecord.shop_key == shop_key)
                return list(session.scalars(stmt))
        except Exception as e:
            logger.error(f"读取聊天记录失败: {e}")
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
        try:
            with self.get_session() as session:
                stmt = (
                    select(ChatRecord)
                    .where(ChatRecord.shop_key == shop_key, ChatRecord.is_learned == False)
                    .order_by(ChatRecord.created_at.asc(), ChatRecord.id.asc())
                    .limit(limit)
                )
                records = list(session.scalars(stmt))
            pairs = []
            i = 0
            while i < len(records) - 1:
                current = records[i]
                nxt = records[i + 1]
                if current.role == "customer" and nxt.role == "assistant" and current.customer_uid == nxt.customer_uid:
                    pairs.append({
                        "shop_key": str(current.shop_key),
                        "shop_name": current.shop_name or "",
                        "customer_uid": str(current.customer_uid or ""),
                        "question": current.content.strip(),
                        "answer": nxt.content.strip(),
                        "record_ids": [current.id, nxt.id],
                    })
                    i += 2
                else:
                    i += 1
            return pairs
        except Exception as e:
            logger.error(f"生成可学习问答失败: {e}")
            return []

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
'''
service_path.write_text(service_code, encoding="utf-8")
print("created chat_record_service.py")