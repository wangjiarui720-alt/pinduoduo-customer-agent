"""检查待回复消息是否已在 chat_records 里有回复。"""
import sqlite3
import json

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 获取所有待回复消息
cursor.execute("""
    SELECT id, shop_id, buyer_id, message_content, created_at
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
    ORDER BY created_at DESC
""")
pending = cursor.fetchall()

print(f"待回复消息总数: {len(pending)} 条\n")

already_replied = 0
actually_pending = 0
replied_details = []

for msg in pending:
    inbox_id, shop_id, buyer_id, content, created_at = msg

    # 解析消息内容
    content_text = ""
    try:
        parsed = json.loads(content)
        content_text = parsed.get("content", "")
    except Exception:
        content_text = content or ""

    # 在 chat_records 里查找该买家在此消息之后的回复
    cursor.execute("""
        SELECT role, content, created_at
        FROM chat_records
        WHERE shop_key = ? AND customer_uid = ?
          AND created_at >= ?
        ORDER BY created_at ASC
        LIMIT 5
    """, (str(shop_id), str(buyer_id), created_at))
    records = cursor.fetchall()

    reply = None
    for r in records:
        if r[0] in ("assistant", "human"):
            reply = r
            break

    if reply:
        already_replied += 1
        replied_details.append((inbox_id, shop_id, buyer_id, content_text[:30], reply[1][:40], reply[0]))
    else:
        actually_pending += 1

print("=" * 60)
print(f"✅ 实际上已经回复（但状态未更新）: {already_replied} 条")
print(f"❌ 真正未回复: {actually_pending} 条")

print("\n" + "=" * 60)
print("已回复但状态未同步的消息（前 30 条）：")
for d in replied_details[:30]:
    print(f"\n  店铺 {d[1]} 买家 {d[2]}")
    print(f"    问: {d[3]}")
    print(f"    答({d[5]}): {d[4]}")

conn.close()
