"""查具体消息的时间对比。"""
import sqlite3

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 查店铺 955573324 买家 1816184457 的所有 inbox 待回复消息
print("inbox 待回复消息：")
cursor.execute("""
    SELECT id, platform_message_id, created_at, status
    FROM message_inbox
    WHERE shop_id='955573324' AND buyer_id='1816184457'
      AND status IN ('RECEIVED', 'PROCESSING', 'RETRY')
    ORDER BY created_at
""")
inbox_msgs = cursor.fetchall()
for r in inbox_msgs:
    print(f"  inbox_id={r[0]} pm_id={r[1]} time={r[2]} status={r[3]}")

# 查 chat_records 里这个买家的所有记录
print("\nchat_records 全部记录：")
cursor.execute("""
    SELECT id, role, content, created_at
    FROM chat_records
    WHERE shop_key='955573324' AND customer_uid='1816184457'
    ORDER BY created_at
""")
for r in cursor.fetchall():
    print(f"  id={r[0]} {r[1]}: {r[2][:45]}")
    print(f"     time={r[3]}")

conn.close()
