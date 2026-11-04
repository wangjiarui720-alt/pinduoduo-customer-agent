"""检查待回复消息的同步情况。"""
import sqlite3
from datetime import datetime

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 1. message_inbox 状态分布
print("=" * 60)
print("message_inbox 状态分布：")
cursor.execute("""
    SELECT status, COUNT(*)
    FROM message_inbox
    GROUP BY status
    ORDER BY COUNT(*) DESC
""")
status_counts = {}
for row in cursor.fetchall():
    print(f"  {row[0]}: {row[1]} 条")
    status_counts[row[0]] = row[1]

pending = sum(v for k, v in status_counts.items() if k in ("RECEIVED", "PROCESSING", "RETRY"))
print(f"\n待回复总数: {pending} 条")

# 2. 按店铺统计待回复
print("\n" + "=" * 60)
print("各店铺待回复统计：")
cursor.execute("""
    SELECT shop_id, status, COUNT(*)
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
    GROUP BY shop_id, status
    ORDER BY shop_id
""")
for row in cursor.fetchall():
    print(f"  店铺 {row[0]}: {row[1]} = {row[2]} 条")

# 3. 检查最新的待回复消息，看看 chat_records 里是否已有回复
print("\n" + "=" * 60)
print("最新 20 条待回复消息（检查是否已有 AI 回复）：")
cursor.execute("""
    SELECT id, shop_id, customer_uid, content, created_at, status
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
    ORDER BY created_at DESC
    LIMIT 20
""")
pending_msgs = cursor.fetchall()

for msg in pending_msgs:
    msg_id, shop_id, customer_uid, content, created_at, status = msg
    content_short = content[:40] if content else ""

    # 查 chat_records 里这条消息之后有没有 assistant 回复
    cursor.execute("""
        SELECT role, content, created_at
        FROM chat_records
        WHERE shop_key = ? AND customer_uid = ?
          AND created_at >= ?
        ORDER BY created_at ASC
        LIMIT 3
    """, (str(shop_id), str(customer_uid), created_at))
    replies = cursor.fetchall()
    has_reply = any(r[0] in ("assistant", "human") for r in replies)

    mark = "✅ 已有回复" if has_reply else "❌ 未回复"
    print(f"\n  [{mark}] {shop_id} 客户{customer_uid}")
    print(f"    消息: {content_short}")
    print(f"    时间: {created_at}")
    if has_reply:
        for r in replies:
            if r[0] in ("assistant", "human"):
                print(f"    回复({r[0]}): {r[1][:50]}")

conn.close()
