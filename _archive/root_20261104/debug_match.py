"""调试为什么匹配不上：对比 buyer_id 和 customer_uid。"""
import sqlite3
import json
from datetime import datetime

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()


def extract_text(raw):
    if not raw:
        return ""
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return str(data.get("content", "")).strip()
    except Exception:
        pass
    return str(raw).strip()


cursor.execute("""
    SELECT id, shop_id, buyer_id, conversation_id, message_content, created_at
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
    ORDER BY created_at DESC
""")
pending = cursor.fetchall()

shown = 0
for inbox in pending:
    inbox_id, shop_id, buyer_id, conv_id, raw_content, inbox_time = inbox
    inbox_text = extract_text(raw_content)

    # 看看 chat_records 里这个店铺的所有 customer_uid 有哪些
    cursor.execute("""
        SELECT DISTINCT customer_uid FROM chat_records
        WHERE shop_key=?
    """, (str(shop_id),))
    uids = [r[0] for r in cursor.fetchall()]

    # 看看 buyer_id 是否在 uids 里
    if str(buyer_id) in uids:
        continue

    # 找时间附近的所有记录
    cursor.execute("""
        SELECT customer_uid, role, content, created_at
        FROM chat_records
        WHERE shop_key=? AND created_at >= ?
        ORDER BY created_at ASC LIMIT 5
    """, (str(shop_id), inbox_time))
    nearby = cursor.fetchall()

    has_reply = any(r[1] in ("assistant", "human") for r in nearby)
    if not has_reply:
        continue

    print(f"\n{'='*60}")
    print(f"inbox_id={inbox_id} 店铺={shop_id}")
    print(f"buyer_id={buyer_id}  conversation_id={conv_id}")
    print(f"消息: {inbox_text[:50]}")
    print(f"时间: {inbox_time}")
    print(f"该店铺 chat_records 的 customer_uid 列表: {uids[:10]}")
    print(f"时间附近的记录：")
    for r in nearby:
        print(f"  uid={r[0]} {r[1]}: {r[2][:40]} ({r[3]})")

    shown += 1
    if shown >= 8:
        break

conn.close()
