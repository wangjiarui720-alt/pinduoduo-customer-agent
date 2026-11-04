"""修复已回复但状态未更新的 inbox 消息。
精确匹配：chat_records 中的 customer 消息内容 + 后续 assistant 回复。
"""
import sqlite3
import json
from datetime import datetime

conn = sqlite3.connect('temp/channel_shop.db')
cursor = conn.cursor()


def extract_text(raw):
    """从消息内容中提取纯文本。"""
    if not raw:
        return ""
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            c = data.get("content", "")
            return str(c).strip()
    except Exception:
        pass
    return str(raw).strip()


# 获取所有待回复 inbox 消息
cursor.execute("""
    SELECT id, shop_id, buyer_id, platform_message_id, message_content, created_at
    FROM message_inbox
    WHERE status IN ('RECEIVED', 'PROCESSING', 'RETRY')
""")
pending = cursor.fetchall()

fixed = 0
for inbox in pending:
    inbox_id, shop_id, buyer_id, pm_id, raw_content, inbox_time = inbox
    inbox_text = extract_text(raw_content)

    # 在 chat_records 中找到该买家对应的 customer 消息（内容匹配）
    cursor.execute("""
        SELECT id, role, content, created_at
        FROM chat_records
        WHERE shop_key=? AND customer_uid=? AND role='customer'
        ORDER BY created_at ASC
    """, (str(shop_id), str(buyer_id)))
    customer_msgs = cursor.fetchall()

    matched_customer = None
    for cm in customer_msgs:
        cm_text = extract_text(cm[2])
        # 内容匹配（取前 50 字符比较，避免格式差异）
        if inbox_text and cm_text and (inbox_text[:50] == cm_text[:50] or
                                       inbox_text[:30] in cm_text or
                                       cm_text[:30] in inbox_text):
            matched_customer = cm
            break

    if not matched_customer:
        # 时间窗口匹配：找 inbox 时间附近的 customer 消息
        for cm in customer_msgs:
            # 时间差在 60 秒内
            try:
                cm_time = datetime.fromisoformat(cm[3])
                ib_time = datetime.fromisoformat(inbox_time)
                if abs((cm_time - ib_time).total_seconds()) < 60:
                    matched_customer = cm
                    break
            except Exception:
                pass

    if not matched_customer:
        continue

    # 找该 customer 消息之后紧邻的 assistant 回复
    cursor.execute("""
        SELECT id, role, content, created_at
        FROM chat_records
        WHERE shop_key=? AND customer_uid=?
        ORDER BY created_at ASC, id ASC
    """, (str(shop_id), str(buyer_id)))
    all_records = cursor.fetchall()

    reply = None
    for i, r in enumerate(all_records):
        if r[0] == matched_customer[0]:
            # 找后续第一条 assistant
            for r2 in all_records[i+1:]:
                if r2[1] == "assistant":
                    reply = r2
                    break
                if r2[1] == "customer":
                    break
            break

    if not reply:
        continue

    # 更新 inbox 状态
    cursor.execute("""
        UPDATE message_inbox
        SET status='REPLIED', reply_status='SENT_UNVERIFIED',
            processed_at=?, updated_at=?
        WHERE id=?
    """, (datetime.now().isoformat(), datetime.now().isoformat(), inbox_id))
    fixed += 1
    print(f"✅ 修复 inbox_id={inbox_id} 店铺={shop_id}")
    print(f"   问: {inbox_text[:40]}")
    print(f"   答: {reply[2][:50]}")

conn.commit()

print(f"\n{'='*60}")
print(f"共修复 {fixed} 条消息状态")

# 验证
cursor.execute("""
    SELECT status, COUNT(*) FROM message_inbox
    GROUP BY status ORDER BY COUNT(*) DESC
""")
print("\n当前状态分布：")
for row in cursor.fetchall():
    print(f"  {row[0]}: {row[1]}")

conn.close()
