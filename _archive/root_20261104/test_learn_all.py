"""手动触发所有店铺的聊天学习。"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from database.chat_record_service import ChatRecordService
from database.knowledge_service import KnowledgeService
from database.models import Shop
from sqlalchemy import select


def main():
    service = ChatRecordService()
    knowledge_service = KnowledgeService()

    # 获取所有店铺
    shops = service.get_shop_keys()
    print(f"共有 {len(shops)} 个店铺的聊天记录")

    total_learned = 0
    total_skipped = 0

    with knowledge_service.get_session() as session:
        all_shops = list(session.scalars(select(Shop).order_by(Shop.id)))

    for shop_key, shop_name in shops:
        if shop_key == "shop":
            continue
        print(f"\n--- 店铺: {shop_name or shop_key} ---")

        pairs = service.get_learnable_pairs(shop_key, limit=500)
        print(f"  可学习问答对: {len(pairs)} 个")

        if not pairs:
            continue

        # 找对应的店铺
        shop = None
        for s in all_shops:
            if str(s.shop_id) == str(shop_key):
                shop = s
                break
        if not shop and all_shops:
            shop = all_shops[0]

        if not shop:
            print("  未找到店铺，跳过")
            continue

        # 导入知识库
        rows = []
        learned_ids = []
        for pair in pairs:
            question = pair["question"][:120]
            rows.append({
                "title": question,
                "content": pair["answer"],
                "tags": "聊天学习",
            })
            learned_ids.extend(pair["record_ids"])
            if len(rows) >= 100:
                break

        success, skipped = knowledge_service.batch_import_customer_service(shop.id, rows)
        print(f"  导入成功: {success}，跳过: {skipped}")
        service.mark_learned(learned_ids[:len(rows)*2])
        total_learned += success
        total_skipped += skipped

    print(f"\n{'='*50}")
    print(f"学习完成！共成功 {total_learned} 条，跳过 {total_skipped} 条")


if __name__ == "__main__":
    main()
