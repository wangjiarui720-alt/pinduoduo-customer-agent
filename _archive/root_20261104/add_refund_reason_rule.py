# -*- coding: utf-8 -*-
import os, sys, json
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")
sys.path.insert(0, str(root))
os.chdir(root)

# 1) Add to prompt instructions
cfg_path = root / "config.json"
with cfg_path.open("r", encoding="utf-8") as f:
    data = json.load(f)
rule = "退款原因引导：买家申请退货退款时，不要主动替其选择“质量问题”。如果买家没有明确质量问题，可建议其按实际情况选择“不喜欢/不想要”或“七天无理由”。若买家明确反馈质量问题、破损或发错，应正常按质量问题处理，不诱导买家隐瞒。"
instructions = data["prompt"]["instructions"]
if rule not in instructions:
    instructions.append(rule)
with cfg_path.open("w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=4)

# 2) Add to customer service knowledge
from database.knowledge_service import KnowledgeService
from database.models import Shop
from sqlalchemy import select
ks = KnowledgeService()
row = {
    "title": "退款原因怎么选",
    "content": "如果您要申请退货，请按实际情况选择原因；没有质量问题可以选不喜欢、不想要或七天无理由。如果商品确实有质量问题、破损或发错，请直接说明，我们会正常处理。",
    "tags": "售后,退款原因",
}
with ks.get_session() as session:
    shops = list(session.scalars(select(Shop).order_by(Shop.id)))
for shop in shops:
    success, skipped = ks.batch_import_customer_service(shop.id, [row])
    print(f"shop {shop.id}: success={success}, skipped={skipped}")
print("done")