# -*- coding: utf-8 -*-
import os, sys
from pathlib import Path
from openpyxl import load_workbook

root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")
sys.path.insert(0, str(root))
os.chdir(root)

from database.knowledge_service import KnowledgeService
from database.models import Shop
from sqlalchemy import select

xlsx = root / "客服知识库.xlsx"
wb = load_workbook(xlsx, read_only=True, data_only=True)
ws = wb.active
rows = []
for i, row in enumerate(ws.iter_rows(values_only=True)):
    if i == 0:
        continue
    cat1, cat2, title, content = row[0], row[1], row[2], row[3]
    if not title or not content:
        continue
    rows.append({
        "title": str(title).strip(),
        "content": str(content).strip(),
        "tags": ",".join([str(cat1).strip(), str(cat2).strip()]),
    })

ks = KnowledgeService()
with ks.get_session() as session:
    shops = list(session.scalars(select(Shop).order_by(Shop.id)))
    print("shops:", [(s.id, s.shop_name) for s in shops])

if not shops:
    raise SystemExit("no shops found")

for shop in shops:
    success, skipped = ks.batch_import_customer_service(shop.id, rows)
    print(f"shop {shop.id} {shop.shop_name}: success={success}, skipped={skipped}")
print("done")