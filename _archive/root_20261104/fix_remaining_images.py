"""修复遗留图片消息：同买家在 2 分钟窗口内已有 REPLIED 消息，则一并标记。"""
import sqlite3
from datetime import datetime, timedelta

def fmt(dt):
    return dt.strftime('%Y-%m-%d %H:%M:%S.%f')


conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

cursor.execute("""
    SELECT id, shop_id, buyer_id, created_at
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
    ORDER BY created_at
""")
pending = cursor.fetchall()

fixed = 0
for row in pending:
    inbox_id, shop_id, buyer_id, created_at = row
    try:
        t = datetime.fromisoformat(created_at)
    except Exception:
        continue

    start = fmt(t - timedelta(seconds=120))
    end = fmt(t + timedelta(seconds=120))

    # 同买家在 ±120 秒内是否有 REPLIED 消息
    cursor.execute("""
        SELECT COUNT(*) FROM message_inbox
        WHERE shop_id=? AND buyer_id=? AND status='REPLIED'
          AND created_at >= ? AND created_at <= ?
    """, (shop_id, buyer_id, start, end))
    if cursor.fetchone()[0] > 0:
        cursor.execute("""
            UPDATE message_inbox
            SET status='REPLIED', reply_status='SENT_UNVERIFIED',
                processed_at=?, updated_at=?
            WHERE id=?
        """, (fmt(datetime.now()), fmt(datetime.now()), inbox_id))
        fixed += 1

conn.commit()
print(f"修复遗留图片消息: {fixed} 条")

cursor.execute("""
    SELECT status, COUNT(*) FROM message_inbox
    GROUP BY status ORDER BY COUNT(*) DESC
""")
print("\n当前状态分布：")
for row in cursor.fetchall():
    print(f"  {row[0]}: {row[1]}")

# 待回复数
cursor.execute("""
    SELECT COUNT(*) FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
""")
print(f"\n待回复总数: {cursor.fetchone()[0]}")

conn.close()
