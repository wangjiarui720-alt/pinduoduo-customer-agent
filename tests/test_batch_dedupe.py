# -*- coding: utf-8 -*-
"""案例库冗余审计：同店完全/高度相似案例 + 相同答案不同标题。"""
import os
import sys
from collections import defaultdict
from difflib import SequenceMatcher

PROJECT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT)

from sqlalchemy import select

from database.knowledge_service import KnowledgeService
from database.models import CustomerServiceKnowledge

svc = KnowledgeService()
with svc.get_session() as s:
    rows = list(s.scalars(select(CustomerServiceKnowledge).where(
        CustomerServiceKnowledge.enabled.is_(True))))

print(f"enabled cases: {len(rows)}")

same_content = defaultdict(list)
for r in rows:
    key = (r.shop_id, (r.content or "").strip())
    same_content[key].append(r)
dup_content = {k: v for k, v in same_content.items() if len(v) > 1}
print(f"[A] same-content groups: {len(dup_content)}")

same_title = defaultdict(list)
for r in rows:
    key = (r.shop_id, (r.title or "").strip())
    same_title[key].append(r)
dup_title = {k: v for k, v in same_title.items() if len(v) > 1}
print(f"[B] same-title groups: {len(dup_title)}")

shop_rows = defaultdict(list)
for r in rows:
    shop_rows[r.shop_id].append(r)
sim_pairs = []
for shop, items in shop_rows.items():
    items.sort(key=lambda x: x.id or 0)
    for i, a in enumerate(items):
        for b in items[i + 1:]:
            ratio = SequenceMatcher(None, (a.title or ""), (b.title or "")).ratio()
            if ratio >= 0.85:
                sim_pairs.append((shop, a, b, ratio))
print(f"[C] similar-title pairs (>=0.85): {len(sim_pairs)}")

# ---- 存量清理（detached 对象只做决策，持久化重开 session） ----
# [A] 同店同内容组：停用除最早一条外的重复
plan_disable = []
for (shop, content), items in dup_content.items():
    ordered = sorted(items, key=lambda x: x.id or 0)
    keep = ordered[0]
    for extra in ordered[1:]:
        plan_disable.append({"id": extra.id, "shop_id": shop,
                             "title": extra.title, "answer_text": content})
    print(f"[A] keep {keep.id}, disable {[x.id for x in ordered[1:]]} shop={shop}")

# [B] 同标题组：内容几乎相同（ratio>=0.8）保留内容更长的一条；冲突组不动
conflict = []
for (shop, title), items in dup_title.items():
    ordered = sorted(items, key=lambda x: x.id or 0)
    if any(x.enabled is not True for x in ordered):
        continue
    decided = False
    for other in ordered[1:]:
        ratio = SequenceMatcher(None, ordered[0].content or "", other.content or "").ratio()
        if ratio >= 0.8:
            a, b = ordered[0], other
            drop = b if len(a.content or "") >= len(b.content or "") else a
            plan_disable.append({"id": drop.id, "shop_id": shop,
                                 "title": title, "answer_text": drop.content})
            print(f"[B] shop={shop} {title!r} keep "
                  f"{[x.id for x in ordered if x is not drop]} disable {drop.id}")
            decided = True
            break
    if not decided:
        conflict.append((shop, title, ordered))
print(f"[B] conflicts left for manual review: {len(conflict)}")
for shop, title, items in conflict[:6]:
    print(f"  shop={shop} {title!r}: "
          + " | ".join(f"{x.id}:{(x.content or '')[:16]}" for x in items))

# 持久化停用 + 备份
from datetime import datetime
import json as _json
import pathlib
ids = [x["id"] for x in plan_disable]
with svc.get_session() as s2:
    s2.query(CustomerServiceKnowledge).filter(
        CustomerServiceKnowledge.id.in_(ids)
    ).update({"enabled": False}, synchronize_session=False)
    s2.commit()
p = (pathlib.Path(PROJECT) / "runtime" /
     f"dedupe_disabled_{datetime.now():%Y%m%d_%H%M%S}.json")
p.write_text(_json.dumps(plan_disable, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"disabled {len(ids)} rows, backup: {p.name}")







