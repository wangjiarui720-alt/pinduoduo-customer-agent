"""宽松匹配修复：基于买家+时间窗口，找消息后最近的 assistant 回复。"""
import sqlite3
import json
from datetime import datetime, timedelta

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
    SELECT id, shop_id, buyer_id, platform_message_id, message_content, created_at
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
""")
pending = cursor.fetchall()

fixed = 0
for inbox in pending:
    inbox_id, shop_id, buyer_id, pm_id, raw_content, inbox_time = inbox
    inbox_text = extract_text(raw_content)

    try:
        ib_dt = datetime.fromisoformat(inbox_time)
    except Exception:
        continue

    # 查找该买家在 inbox 时间前后 2 分钟内的 assistant 回复
    start = (ib_dt - timedelta(seconds=120)).isoformat()
    end = (ib_dt + timedelta(minutes=5)).isoformat()

    cursor.execute("""
        SELECT id, role, content, created_at
        FROM chat_records
        WHERE shop_key=? AND customer_uid=?
          AND role IN ('assistant', 'human')
          AND created_at >= ? AND created_at <= ?
        ORDER BY created_at ASC
        LIMIT 3
    """, (str(shop_id), str(buyer_id), start, end))
    replies = cursor.fetchall()

    if not replies:
        continue

    # 取 inbox 时间之后的第一条回复
    best = None
    for r in replies:
        try:
            r_dt = datetime.fromisoformat(r[3])
            if r_dt >= ib_dt - timedelta(seconds=120):
                best = r
                break
        except Exception:
            best = r
            break
    if not best:
        best = replies[0]

    cursor.execute("""
        UPDATE message_inbox
        SET status='REPLIED', reply_status='SENT_UNVERIFIED',
            processed_at=?, updated_at=?
        WHERE id=?
    """, (datetime.now().isoformat(), datetime.now().isoformat(), inbox_id))
    fixed += 1
    print(f"✅ inbox_id={inbox_id} 店铺={shop_id} 买家={buyer_id}")
    print(f"   问: {inbox_text[:40]}")
    print(f"   答: {best[2][:50]}")

conn.commit()
print(f"\n本次修复 {fixed} 条")

cursor.execute("""
    SELECT status, COUNT(*) FROM message_inbox
    GROUP BY status ORDER BY COUNT(*) DESC
""")
print("\n当前状态分布：")
for row in cursor.fetchall():
    print(f"  {row[0]}: {row[1]}")

conn.close()
