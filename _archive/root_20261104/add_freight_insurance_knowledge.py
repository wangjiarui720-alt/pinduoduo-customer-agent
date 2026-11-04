# -*- coding: utf-8 -*-
import os, sys
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")
sys.path.insert(0, str(root))
os.chdir(root)
from database.knowledge_service import KnowledgeService
from database.models import Shop
from sqlalchemy import select

ks = KnowledgeService()
rows = [{
    "title": "有没有运费险",
    "content": "亲，小店暂时没有退货包运费服务，但是质量是有保证的奥，顾客的口碑还是不错的奥，请放心购买奥",
    "tags": "售前,运费险",
}]
with ks.get_session() as session:
    shops = list(session.scalars(select(Shop).order_by(Shop.id)))
for shop in shops:
    success, skipped = ks.batch_import_customer_service(shop.id, rows)
    print(f"shop {shop.id} {shop.shop_name}: success={success}, skipped={skipped}")
print("done")