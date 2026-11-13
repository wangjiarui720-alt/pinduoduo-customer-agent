from sqlalchemy import Column, Integer, String, Text, ForeignKey, DateTime, Boolean, UniqueConstraint, Index
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
from datetime import datetime
import json

Base = declarative_base()

class Channel(Base):
    """渠道表，存储电商渠道基本信息"""
    __tablename__ = 'channels'

    id = Column(Integer, primary_key=True, autoincrement=True)
    channel_name = Column(String(50), unique=True, nullable=False, comment='渠道名称')
    description = Column(String(255), comment='渠道描述')

    # 关联关系 - 一个渠道可以有多个店铺
    shops = relationship('Shop', back_populates='channel', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Channel(channel_name='{self.channel_name}')>"


class Shop(Base):
    """店铺表，存储店铺基本信息"""
    __tablename__ = 'shops'

    id = Column(Integer, primary_key=True, autoincrement=True)
    channel_id = Column(Integer, ForeignKey('channels.id'), nullable=False)
    shop_id = Column(String(100), nullable=False, comment='店铺ID')
    shop_name = Column(String(100), nullable=False, comment='店铺名称')
    shop_logo = Column(String(255), nullable=True, comment='店铺logo')
    description = Column(String(255), comment='店铺描述')

    # 关联关系 - 多个店铺属于一个渠道，一个店铺可以有多个账号
    channel = relationship('Channel', back_populates='shops')
    accounts = relationship('Account', back_populates='shop', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Shop(shop_id='{self.shop_id}', shop_name='{self.shop_name}', channel='{self.channel.channel_name if self.channel else None}')>"


class Account(Base):
    """账号表，存储店铺账号信息"""
    __tablename__ = 'accounts'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id'), nullable=False)
    user_id = Column(String(100), nullable=False, comment='用户ID')
    username = Column(String(100), nullable=False, comment='登录用户名')
    password = Column(String(255), nullable=False, comment='登录密码')
    cookies = Column(Text, comment='存储登录cookies信息的JSON字符串')
    status = Column(Integer, default=None, comment='账号状态: None-未验证, 0-休息,1-在线, 3-离线')

    # 账号身份：main-主账号 / sub-子账号 / unknown-未知
    account_type = Column(String(20), default='unknown', comment='主账号/子账号')
    # 每店独立开关
    auto_reply_enabled = Column(Boolean, default=True, nullable=False, comment='该店是否启用自动回复')
    ai_enabled = Column(Boolean, default=True, nullable=False, comment='该店是否启用AI接待')
    # 最后活跃时间
    last_active_at = Column(DateTime, comment='最后活跃时间')

    # 关联关系 - 多个账号属于一个店铺
    shop = relationship('Shop', back_populates='accounts')

    def __repr__(self):
        return f"<Account(username='{self.username}', shop='{self.shop.shop_name if self.shop else None}')>"


class Keyword(Base):
    """关键词表，存储关键词信息"""
    __tablename__ = 'keywords'

    id = Column(Integer, primary_key=True, autoincrement=True)
    keyword = Column(String(100), nullable=False, comment='关键词')

    def __repr__(self):
        return f"<Keyword(keyword='{self.keyword}')>"


class ProductKnowledge(Base):
    """产品知识表，存储LLM提取的商品详细知识"""
    __tablename__ = 'product_knowledge'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id', ondelete='CASCADE'), nullable=False, comment='店铺ID')

    __table_args__ = (
        UniqueConstraint('shop_id', 'goods_id', name='uix_product_knowledge_shop_goods'),
    )
    goods_id = Column(Integer, nullable=False, comment='商品ID')
    goods_name = Column(String(255), nullable=False, comment='商品名称')
    price = Column(String(50), nullable=True, comment='价格范围（文本格式）')
    price_min = Column(Integer, nullable=True, comment='最低价（分）')
    price_max = Column(Integer, nullable=True, comment='最高价（分）')
    sold_quantity = Column(Integer, nullable=True, comment='已售数量')
    thumb_url = Column(String(500), nullable=True, comment='商品缩略图URL')
    specifications = Column(Text, nullable=True, comment='规格信息（JSON格式）')
    extracted_content = Column(Text, nullable=True, comment='LLM提取的详细产品知识')
    # OneDesk 1:1（E03 商品学习）：显式学习状态与结构化学习产物，区别于
    # 「extracted_content 是否有内容」的旧徽章语义。
    learn_status = Column(String(20), nullable=False, default='pending',
                          comment='学习状态: pending/learning/learned/failed')
    learning_result = Column(Text, nullable=True, comment='学习结果（LLM 结构化 JSON：brand/origin/key_points/faq 等）')
    selling_points = Column(Text, nullable=True, comment='商品卖点（JSON 字符串数组）')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')
    last_extracted_at = Column(DateTime, default=datetime.now, comment='上次提取时间')

    # 关联关系
    shop = relationship('Shop', backref='product_knowledge')

    def __repr__(self):
        return f"<ProductKnowledge(goods_id='{self.goods_id}', goods_name='{self.goods_name}')>"


class CustomerServiceKnowledge(Base):
    """客服知识表，存储人工添加的客服话术和规则知识"""
    __tablename__ = 'customer_service_knowledge'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id', ondelete='CASCADE'), nullable=False, comment='店铺ID')
    title = Column(String(255), nullable=False, comment='知识标题')
    content = Column(Text, nullable=False, comment='知识内容')
    tags = Column(String(255), nullable=True, comment='标签（逗号分隔）')
    enabled = Column(Boolean, default=True, nullable=False, comment='是否启用')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')

    # 关联关系
    shop = relationship('Shop', backref='customer_service_knowledge')

    def __repr__(self):
        return f"<CustomerServiceKnowledge(title='{self.title}', enabled={self.enabled})>"


class KnowledgeMetaEntry(Base):
    """知识元数据表，存储场景/子意图/别名/标准答案等结构化信息。"""
    __tablename__ = 'knowledge_meta_entries'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id', ondelete='CASCADE'), nullable=False, comment='店铺ID')
    source_type = Column(String(50), nullable=False, comment='来源类型: product/customer_service')
    source_id = Column(Integer, nullable=False, comment='来源记录ID')
    goods_id = Column(Integer, nullable=True, comment='商品ID，可为空')
    product_family = Column(String(100), nullable=True, comment='商品族/产品系列')
    scenario = Column(String(100), nullable=False, comment='场景')
    sub_intent = Column(String(100), nullable=True, comment='子意图')
    aliases = Column(Text, nullable=False, comment='问法别名集合')
    answer = Column(Text, nullable=False, comment='标准答案')
    section_title = Column(String(255), nullable=True, comment='原始小节标题')
    tags = Column(String(255), nullable=True, comment='补充标签')
    enabled = Column(Boolean, default=True, nullable=False, comment='是否启用')
    priority = Column(Integer, default=0, nullable=False, comment='优先级')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')

    __table_args__ = (
        UniqueConstraint('source_type', 'source_id', 'scenario', 'sub_intent', 'aliases', name='uix_meta_source_alias'),
    )

    shop = relationship('Shop', backref='knowledge_meta_entries')

    def __repr__(self):
        return (
            f"<KnowledgeMetaEntry(source_type='{self.source_type}', source_id='{self.source_id}', "
            f"scenario='{self.scenario}', sub_intent='{self.sub_intent}')>"
        )


class _SceneKnowledgeMixin:
    """场景知识表公共字段。"""
    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id', ondelete='CASCADE'), nullable=False, comment='店铺ID')
    goods_id = Column(Integer, nullable=True, comment='商品ID，NULL=店铺通用')
    product_family = Column(String(50), nullable=True, comment='商品族/产品系列')
    sub_intent = Column(String(100), nullable=True, comment='细分意图')
    aliases = Column(Text, nullable=False, comment='问法列表，/分隔')
    answer = Column(Text, nullable=False, comment='标准答案')
    section_title = Column(String(255), nullable=True, comment='所属分类标题')
    tags = Column(String(255), nullable=True, comment='标签')
    priority = Column(Integer, default=0, nullable=False, comment='优先级')
    enabled = Column(Boolean, default=True, nullable=False, comment='是否启用')
    # 迁移追踪
    source_type = Column(String(50), nullable=True, comment='来源: customer_service/meta_entry/product')
    source_id = Column(Integer, nullable=True, comment='原表主键ID')
    source_meta_id = Column(Integer, nullable=True, comment='原 knowledge_meta_entries.id')
    migrated_at = Column(DateTime, nullable=True, comment='迁移时间')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')


class PresaleKnowledge(Base, _SceneKnowledgeMixin):
    """售前知识表"""
    __tablename__ = 'presale_knowledge'
    __table_args__ = (
        UniqueConstraint('source_type', 'source_id', 'source_meta_id', 'sub_intent', 'aliases', 'answer',
                         name='uix_presale_dedup'),
        Index('ix_presale_goods', 'shop_id', 'goods_id', 'enabled', 'priority'),
        Index('ix_presale_family', 'shop_id', 'product_family', 'enabled'),
        Index('ix_presale_intent', 'shop_id', 'sub_intent', 'enabled'),
    )


class InsaleKnowledge(Base, _SceneKnowledgeMixin):
    """售中知识表"""
    __tablename__ = 'insale_knowledge'
    __table_args__ = (
        UniqueConstraint('source_type', 'source_id', 'source_meta_id', 'sub_intent', 'aliases', 'answer',
                         name='uix_insale_dedup'),
        Index('ix_insale_goods', 'shop_id', 'goods_id', 'enabled', 'priority'),
        Index('ix_insale_family', 'shop_id', 'product_family', 'enabled'),
        Index('ix_insale_intent', 'shop_id', 'sub_intent', 'enabled'),
    )


class AftersaleKnowledge(Base, _SceneKnowledgeMixin):
    """售后知识表"""
    __tablename__ = 'aftersale_knowledge'
    __table_args__ = (
        UniqueConstraint('source_type', 'source_id', 'source_meta_id', 'sub_intent', 'aliases', 'answer',
                         name='uix_aftersale_dedup'),
        Index('ix_aftersale_goods', 'shop_id', 'goods_id', 'enabled', 'priority'),
        Index('ix_aftersale_family', 'shop_id', 'product_family', 'enabled'),
        Index('ix_aftersale_intent', 'shop_id', 'sub_intent', 'enabled'),
    )


class TransferTargetConfig(Base):
    """转人工目标配置表，按店铺账号保存优先转接目标。"""
    __tablename__ = 'transfer_target_configs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(Integer, ForeignKey('shops.id', ondelete='CASCADE'), nullable=False, comment='店铺ID')
    source_user_id = Column(String(100), nullable=False, comment='发起转人工的账号user_id')
    target_user_id = Column(String(100), nullable=False, comment='优先转接目标客服cs_uid')
    target_username = Column(String(100), nullable=True, comment='优先转接目标账号用户名')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')

    __table_args__ = (
        UniqueConstraint('shop_id', 'source_user_id', name='uix_transfer_target_shop_source'),
    )

    shop = relationship('Shop', backref='transfer_target_configs')

    def __repr__(self):
        return (
            f"<TransferTargetConfig(shop_id='{self.shop_id}', source_user_id='{self.source_user_id}', "
            f"target_user_id='{self.target_user_id}')>"
        )


class ChatRecord(Base):
    """聊天记录表，自动收集买家和客服回复，用于后续学习。"""
    __tablename__ = 'chat_records'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_key = Column(String(200), nullable=False, index=True, comment='店铺标识')
    shop_name = Column(String(100), nullable=True, comment='店铺名称')
    customer_uid = Column(String(100), nullable=True, comment='买家UID')
    role = Column(String(20), nullable=False, comment='customer/assistant/human')
    content = Column(Text, nullable=False, comment='消息内容')
    # B-32 可追溯性：原生接待链入库桥写入的平台来源；旧数据为空串。
    # 店铺 ID 在两个平台可能撞号，学习收割按 (platform, shop_key) 分组。
    platform = Column(String(20), nullable=False, default='', server_default='',
                      comment='来源平台 pinduoduo/douyin/空=旧数据')
    is_learned = Column(Boolean, default=False, nullable=False, comment='是否已学习')
    created_at = Column(DateTime, default=datetime.now, comment='记录时间')

    def __repr__(self):
        return f"<ChatRecord(role='{self.role}', content='{self.content[:20]}')>"


class MessageInbox(Base):
    """统一消息收件箱：实时消息和后续平台对账消息共用。"""
    __tablename__ = 'message_inbox'

    id = Column(Integer, primary_key=True, autoincrement=True)
    channel = Column(String(50), nullable=False, default='pinduoduo', index=True)
    shop_id = Column(String(100), nullable=False, index=True)
    buyer_id = Column(String(100), nullable=True, index=True)
    conversation_id = Column(String(200), nullable=True, index=True)
    platform_message_id = Column(String(200), nullable=False)
    message_timestamp = Column(DateTime, nullable=True)
    message_content = Column(Text, nullable=False, default='')
    source = Column(String(30), nullable=False, default='websocket')
    status = Column(String(30), nullable=False, default='RECEIVED', index=True)
    received_at = Column(DateTime, default=datetime.now, nullable=False)
    processed_at = Column(DateTime, nullable=True)
    reply_message_id = Column(String(200), nullable=True)
    reply_status = Column(String(30), nullable=True)
    retry_count = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    __table_args__ = (
        UniqueConstraint('channel', 'shop_id', 'platform_message_id', name='uix_message_inbox_platform_id'),
        Index('ix_message_inbox_pending', 'shop_id', 'status', 'received_at'),
    )


class ManualReviewRecord(Base):
    """人工复核队列：AI 回复含糊/无法直接回答时入队，人工处理后成为学习案例。"""
    __tablename__ = 'manual_review_records'

    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_key = Column(String(100), nullable=False, index=True, comment='店铺ID')
    shop_name = Column(String(100), nullable=True, comment='店铺名称')
    buyer_uid = Column(String(100), nullable=True, index=True, comment='买家UID')
    question_key = Column(String(200), nullable=False, comment='问题去重键')
    question = Column(Text, nullable=False, comment='买家问题')
    ai_reply = Column(Text, nullable=True, comment='AI 当时的回复')
    reason = Column(String(100), nullable=True, comment='触发原因（vague:模式 / ai_fallback）')
    status = Column(String(20), nullable=False, default='pending', index=True, comment='pending/handled/ignored')
    human_reply = Column(Text, nullable=True, comment='人工回复（学习样本）')
    note = Column(Text, nullable=True, comment='备注')
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    handled_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index('ix_manual_review_pending', 'status', 'created_at'),
        Index('ix_manual_review_learned', 'shop_key', 'status'),
    )

    def __repr__(self):
        return f"<ManualReviewRecord(id={self.id}, status='{self.status}', question='{(self.question or '')[:20]}')>"
