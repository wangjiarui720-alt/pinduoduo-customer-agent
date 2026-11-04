# -*- coding: utf-8 -*-
import os, sys, json
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")
sys.path.insert(0, str(root))
os.chdir(root)

# Update prompt
cfg_path = root / "config.json"
with cfg_path.open("r", encoding="utf-8") as f:
    data = json.load(f)
rule = "当买家要求联系人工或转人工时，先回复：“有什么问题可以直接跟我说哈”，然后继续尝试解决；只有确实无法处理时才转人工。"
instructions = data["prompt"]["instructions"]
if rule not in instructions:
    instructions.append(rule)
with cfg_path.open("w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=4)

# Add knowledge
from database.knowledge_service import KnowledgeService
from database.models import Shop
from sqlalchemy import select
ks = KnowledgeService()
row = {
    "title": "要求人工客服怎么回",
    "content": "有什么问题可以直接跟我说哈",
    "tags": "人工,转人工",
}
with ks.get_session() as session:
    shops = list(session.scalars(select(Shop).order_by(Shop.id)))
for shop in shops:
    success, skipped = ks.batch_import_customer_service(shop.id, [row])
    print(f"shop {shop.id}: success={success}, skipped={skipped}")
print("done")