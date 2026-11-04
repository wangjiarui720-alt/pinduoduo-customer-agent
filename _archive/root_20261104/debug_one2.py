"""查买家在 inbox 的所有消息 + 消息进入处理的链路。"""
import sqlite3

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 这个买家在这个时间段的所有 inbox 消息（全部状态）
print("买家 1816184457 在 18:00-18:10 的所有 inbox 消息：")
cursor.execute("""
    SELECT id, platform_message_id, status, reply_status, created_at, source
    FROM message_inbox
    WHERE shop_id='955573324' AND buyer_id='1816184457'
      AND created_at >= '2026-10-15 18:00:00'
    ORDER BY created_at
""")
for r in cursor.fetchall():
    print(f"  inbox_id={r[0]} pm_id={r[1]}")
    print(f"    status={r[2]} reply_status={r[3]} source={r[5]}")
    print(f"    time={r[4]}")

conn.close()
