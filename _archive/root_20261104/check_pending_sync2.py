"""检查 message_inbox 表结构和待回复消息。"""
import sqlite3

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 表结构
print("message_inbox 表结构：")
cursor.execute("PRAGMA table_info(message_inbox)")
columns = []
for col in cursor.fetchall():
    print(f"  {col[1]} ({col[2]})")
    columns.append(col[1])

# 找客户标识字段
uid_field = None
for c in columns:
    if 'uid' in c.lower() or 'customer' in c.lower() or 'sender' in c.lower():
        uid_field = c
        break
print(f"\n客户标识字段: {uid_field}")

# 查看最新待回复消息
print("\n最新 15 条待回复消息：")
cursor.execute("""
    SELECT *
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
    ORDER BY created_at DESC
    LIMIT 15
""")
for row in cursor.fetchall():
    print("\n" + "-" * 50)
    for i, col in enumerate(columns):
        val = str(row[i])
        if len(val) > 60:
            val = val[:60] + "..."
        print(f"  {col}: {val}")

conn.close()
