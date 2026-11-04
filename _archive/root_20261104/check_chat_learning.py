"""查看聊天记录学习情况。"""
import sqlite3

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 查看 chat_records 表结构
print("=" * 60)
print("chat_records 表结构：")
cursor.execute("PRAGMA table_info(chat_records)")
for col in cursor.fetchall():
    print(f"  {col[1]} ({col[2]})")

# 查看最近 10 条聊天记录
print("\n" + "=" * 60)
print("最近 10 条聊天记录：")
try:
    cursor.execute("""
        SELECT * FROM chat_records
        ORDER BY id DESC LIMIT 10
    """)
    columns = [d[0] for d in cursor.description]
    for row in cursor.fetchall():
        print(f"\n  记录 ID={row[0]}:")
        for i, col in enumerate(columns):
            val = str(row[i])
            if len(val) > 100:
                val = val[:100] + "..."
            print(f"    {col}: {val}")
except Exception as e:
    print(f"  查询失败: {e}")

# 查看 agent_messages 最新时间
print("\n" + "=" * 60)
print("agent_messages 最新 5 条：")
try:
    cursor.execute("PRAGMA table_info(agent_messages)")
    cols = [c[1] for c in cursor.fetchall()]
    print(f"  字段: {cols}")
    cursor.execute("SELECT * FROM agent_messages ORDER BY id DESC LIMIT 5")
    for row in cursor.fetchall():
        print(f"  ID={row[0]}: {str(row)[:150]}")
except Exception as e:
    print(f"  查询失败: {e}")

conn.close()
