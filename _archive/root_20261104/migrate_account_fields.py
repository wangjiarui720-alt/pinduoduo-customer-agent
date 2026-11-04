"""给 accounts 表迁移新字段（幂等）。"""
import sqlite3

DB = r'temp/channel_shop.db'

new_columns = [
    ("account_type", "VARCHAR(20) DEFAULT 'unknown'"),
    ("auto_reply_enabled", "BOOLEAN DEFAULT 1 NOT NULL"),
    ("ai_enabled", "BOOLEAN DEFAULT 1 NOT NULL"),
    ("last_active_at", "DATETIME"),
]

conn = sqlite3.connect(DB)
c = conn.cursor()

existing = {r[1] for r in c.execute("PRAGMA table_info(accounts)")}
print("现有列:", sorted(existing))

for name, ddl in new_columns:
    if name not in existing:
        c.execute(f"ALTER TABLE accounts ADD COLUMN {name} {ddl}")
        print(f"  已添加列: {name}")
    else:
        print(f"  列已存在: {name}")

# 主/子账号推断：拼多多子账号 username 通常含 ":"（主账号:子账号）
c.execute("SELECT id, username, account_type FROM accounts")
for row in c.fetchall():
    acc_id, username, atype = row
    inferred = 'sub' if (username and ':' in username) else 'main'
    if not atype or atype == 'unknown':
        c.execute("UPDATE accounts SET account_type=? WHERE id=?", (inferred, acc_id))

conn.commit()

print("\n迁移后账号身份:")
c.execute("SELECT username, account_type, auto_reply_enabled, ai_enabled FROM accounts")
for r in c.fetchall():
    print(f"  {r[0]}: type={r[1]} auto={r[2]} ai={r[3]}")

conn.close()
print("\n迁移完成")
