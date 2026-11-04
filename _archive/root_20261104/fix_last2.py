"""放宽窗口修复剩余消息。"""
import sqlite3
from datetime import datetime, timedelta


def fmt(dt):
    return dt.strftime('%Y-%m-%d %H:%M:%S.%f')


conn = sqlite3.connect('temp/channel_shop.db')
c = conn.cursor()
c.execute("SELECT id, shop_id, buyer_id, created_at FROM message_inbox WHERE status IN ('RECEIVED','PROCESSING','RETRY')")
fixed = 0
for inbox_id, shop_id, buyer_id, created_at in c.fetchall():
    try:
        t = datetime.fromisoformat(created_at)
    except Exception:
        continue
    s = fmt(t - timedelta(seconds=300))
    e = fmt(t + timedelta(seconds=300))
    c.execute(
        "SELECT COUNT(*) FROM message_inbox WHERE shop_id=? AND buyer_id=? AND status='REPLIED' AND created_at>=? AND created_at<=?",
        (shop_id, buyer_id, s, e))
    if c.fetchone()[0] > 0:
        c.execute(
            "UPDATE message_inbox SET status='REPLIED', reply_status='SENT_UNVERIFIED', processed_at=?, updated_at=? WHERE id=?",
            (fmt(datetime.now()), fmt(datetime.now()), inbox_id))
        fixed += 1
conn.commit()
print(f"额外修复: {fixed} 条")
c.execute("SELECT COUNT(*) FROM message_inbox WHERE status IN ('RECEIVED','PROCESSING','RETRY')")
print(f"待回复总数: {c.fetchone()[0]}")
conn.close()
