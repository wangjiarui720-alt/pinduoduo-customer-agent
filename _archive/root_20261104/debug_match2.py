"""调试 2839 和 2840 的匹配。"""
import sqlite3

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 直接查 2839 和 2840
for i in (2839, 2840):
    cursor.execute("""
        SELECT id, shop_id, buyer_id, status, created_at
        FROM message_inbox WHERE id=?
    """, (i,))
    r = cursor.fetchone()
    print(f"id={r[0]} shop='{r[1]}' buyer='{r[2]}' status='{r[3]}' time='{r[4]}'")
    print(f"  buyer repr: {repr(r[2])}")

# 模拟 fix_remaining_images 的查询
t = '2026-10-15T18:06:33.035739'
from datetime import datetime, timedelta
dt = datetime.fromisoformat(t)
start = (dt - timedelta(seconds=120)).isoformat()
end = (dt + timedelta(seconds=120)).isoformat()
print(f"\n窗口: {start} ~ {end}")

cursor.execute("""
    SELECT id, status, buyer_id, created_at FROM message_inbox
    WHERE shop_id=? AND buyer_id=? AND status='REPLIED'
      AND created_at >= ? AND created_at <= ?
""", ('955573324', '1816184457', start, end))
rows = cursor.fetchall()
print(f"匹配到 REPLIED: {len(rows)} 条")
for r in rows:
    print(f"  id={r[0]} buyer={repr(r[2])} time={r[3]}")

conn.close()
