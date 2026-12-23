"""Register an official shop in the original knowledge database."""
from sqlalchemy import select, text

from core.di_container import container
from core.reception_shop_settings import _scope
from database.db_manager import DatabaseManager
from database.models import Channel, Shop


KNOWLEDGE_SHOP_PLATFORMS = {"douyin": "抖音", "pinduoduo": "拼多多"}


def ensure_shop_knowledge(platform, shop_id, display_name, *, scope_current):
    """Create only the shop metadata and return its database ID and creation status."""
    _scope(platform, shop_id)
    if (platform not in KNOWLEDGE_SHOP_PLATFORMS or not isinstance(display_name, str)
            or not display_name.strip() or len(display_name) > 100):
        raise ValueError("invalid knowledge shop")
    if scope_current() is not True:
        raise ValueError("knowledge shop changed")
    database = container.get(DatabaseManager)
    with database.session_scope() as session:
        # The original shops table has no unique index on (channel_id, shop_id).
        # Hold the SQLite writer lock across checking and inserting the scope.
        session.execute(text("BEGIN IMMEDIATE"))
        if scope_current() is not True:
            raise ValueError("knowledge shop changed")
        existing = session.scalars(select(Shop.id).join(Channel).where(
            Channel.channel_name == platform, Shop.shop_id == shop_id).limit(2)).all()
        if len(existing) > 1:
            raise ValueError("ambiguous knowledge shop")
        if existing:
            return existing[0], False
        channel = session.scalar(select(Channel).where(Channel.channel_name == platform))
        if channel is None:
            channel = Channel(channel_name=platform, description=KNOWLEDGE_SHOP_PLATFORMS[platform])
        shop = Shop(channel=channel, shop_id=shop_id, shop_name=display_name)
        session.add(shop)
        session.flush()
        if scope_current() is not True:
            raise ValueError("knowledge shop changed")
        return shop.id, True
