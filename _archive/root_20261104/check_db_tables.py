"""查看数据库所有表和记录数。"""
import sqlite3

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()

cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in cursor.fetchall()]
print('数据库所有表：')
for t in tables:
    print(f'  - {t}')
    try:
        cursor.execute(f'SELECT COUNT(*) FROM {t}')
        print(f'    记录数: {cursor.fetchone()[0]}')
    except Exception as e:
        print(f'    错误: {e}')

conn.close()
