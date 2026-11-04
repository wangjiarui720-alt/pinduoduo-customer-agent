"""统计聊天记录学习情况。"""
import sqlite3

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

# 总记录数
cursor.execute("SELECT COUNT(*) FROM chat_records")
total = cursor.fetchone()[0]
print(f"聊天记录总数: {total}")

# 已学习
cursor.execute("SELECT COUNT(*) FROM chat_records WHERE is_learned = 1")
learned = cursor.fetchone()[0]
print(f"已学习: {learned}")

# 未学习
cursor.execute("SELECT COUNT(*) FROM chat_records WHERE is_learned = 0 OR is_learned IS NULL")
unlearned = cursor.fetchone()[0]
print(f"未学习: {unlearned}")

# 按 role 统计
print("\n按消息类型统计：")
cursor.execute("SELECT role, COUNT(*) FROM chat_records GROUP BY role")
for row in cursor.fetchall():
    print(f"  {row[0]}: {row[1]} 条")

# 按店铺统计
print("\n按店铺统计聊天记录：")
cursor.execute("""
    SELECT shop_key, COUNT(*) as cnt,
           SUM(CASE WHEN is_learned=1 THEN 1 ELSE 0 END) as learned
    FROM chat_records
    GROUP BY shop_key
    ORDER BY cnt DESC
""")
for row in cursor.fetchall():
    print(f"  店铺 {row[0]}: 共 {row[1]} 条，已学习 {row[2]} 条")

# 最新消息时间
print("\n消息时间范围：")
cursor.execute("SELECT MIN(created_at), MAX(created_at) FROM chat_records")
row = cursor.fetchone()
print(f"  最早: {row[0]}")
print(f"  最新: {row[1]}")

conn.close()
