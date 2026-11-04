"""对比两条近同时消息的内容。"""
import sqlite3
import json

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

for inbox_id in (2839, 2840):
    cursor.execute("""
        SELECT platform_message_id, message_content, source, status
        FROM message_inbox WHERE id=?
    """, (inbox_id,))
    r = cursor.fetchone()
    print(f"\n{'='*60}")
    print(f"inbox_id={inbox_id}  pm_id={r[0]}  source={r[2]}  status={r[3]}")
    content = r[1]
    try:
        parsed = json.loads(content)
        print("内容（解析后）:")
        print(json.dumps(parsed, ensure_ascii=False, indent=2)[:600])
    except Exception:
        print("内容（原始）:", content[:400])

conn.close()
