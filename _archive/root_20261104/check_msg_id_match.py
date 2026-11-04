"""检查待回复消息的 platform_message_id 匹配情况。"""
import sqlite3
import json

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 待回复消息的 platform_message_id 情况
cursor.execute("""
    SELECT id, shop_id, buyer_id, platform_message_id, message_content, created_at
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
    ORDER BY created_at DESC
""")
pending = cursor.fetchall()

print(f"待回复总数: {len(pending)}")

missing_id = 0
has_id = 0
already_replied = 0
reply_missing_inbox_id = 0

for row in pending:
    inbox_id, shop_id, buyer_id, pm_id, content, created_at = row
    if not pm_id:
        missing_id += 1
    else:
        has_id += 1

    # 检查 chat_records 里有没有回复
    cursor.execute("""
        SELECT role FROM chat_records
        WHERE shop_key=? AND customer_uid=? AND created_at >= ?
        ORDER BY created_at ASC LIMIT 5
    """, (str(shop_id), str(buyer_id), created_at))
    roles = [r[0] for r in cursor.fetchall()]
    if any(r in ("assistant", "human") for r in roles):
        already_replied += 1
        if not pm_id:
            reply_missing_inbox_id += 1

print(f"\n有 platform_message_id: {has_id}")
print(f"缺少 platform_message_id: {missing_id}")
print(f"\n实际已回复: {already_replied}")
print(f"已回复但缺少 inbox 消息ID: {reply_missing_inbox_id}")

# 看看最新的几条已回复但状态未更新的消息
print("\n" + "=" * 60)
print("已回复但状态未更新的消息（检查 platform_message_id）：")
count = 0
for row in pending:
    inbox_id, shop_id, buyer_id, pm_id, content, created_at = row
    cursor.execute("""
        SELECT role, content FROM chat_records
        WHERE shop_key=? AND customer_uid=? AND created_at >= ?
        ORDER BY created_at ASC LIMIT 5
    """, (str(shop_id), str(buyer_id), created_at))
    recs = cursor.fetchall()
    if any(r[0] in ("assistant", "human") for r in recs):
        reply = next((r[1] for r in recs if r[0] in ("assistant", "human")), "")
        print(f"\n  inbox_id={inbox_id} 店铺={shop_id}")
        print(f"  platform_message_id: {pm_id}")
        print(f"  回复: {reply[:50]}")
        count += 1
        if count >= 10:
            break

conn.close()
