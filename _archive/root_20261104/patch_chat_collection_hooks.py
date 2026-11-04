# -*- coding: utf-8 -*-
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")

# Patch pdd_message_handler.py
p = root / "Channel" / "pinduoduo" / "core" / "pdd_message_handler.py"
text = p.read_text(encoding="utf-8")
old_import = "from database import db_manager\n"
new_import = "from database import db_manager\nfrom database.chat_record_service import ChatRecordService\n"
if old_import not in text:
    raise SystemExit("db_manager import not found")
if "from database.chat_record_service import ChatRecordService" not in text:
    text = text.replace(old_import, new_import, 1)

old_block = "            if context:\n"
new_block = '''            if context:
                try:
                    kwargs = getattr(context, "kwargs", None)
                    from_uid = str(getattr(kwargs, "from_uid", "") or "")
                    customer_content = str(context.content or "").strip()
                    if customer_content:
                        ChatRecordService().add_record(
                            shop_key=str(shop_id),
                            shop_name=username,
                            customer_uid=from_uid,
                            role="customer",
                            content=customer_content,
                        )
                except Exception as chat_record_error:
                    self.logger.warning(f"自动收集买家消息失败: {chat_record_error}")

'''
if old_block not in text:
    raise SystemExit("context block not found")
text = text.replace(old_block, new_block, 1)
p.write_text(text, encoding="utf-8")
print("patched pdd_message_handler.py")

# Patch ai_handler.py to record assistant reply after send success
p2 = root / "Message" / "handlers" / "ai_handler.py"
text2 = p2.read_text(encoding="utf-8")
old_send = "            success = await self._send_reply(context, reply, metadata)\n            if success:\n                await self.log_message(context, \"AI回复发送成功\", f\"回复: {reply}...\")\n"
new_send = '''            success = await self._send_reply(context, reply, metadata)
            if success:
                await self.log_message(context, "AI回复发送成功", f"回复: {reply}...")
                try:
                    from database.chat_record_service import ChatRecordService
                    kwargs = getattr(context, "kwargs", None)
                    ChatRecordService().add_record(
                        shop_key=str(metadata.get("shop_id") or ""),
                        shop_name=str(metadata.get("shop_name") or ""),
                        customer_uid=str(metadata.get("from_uid") or ""),
                        role="assistant",
                        content=reply,
                    )
                except Exception as chat_record_error:
                    self.logger.warning(f"自动收集AI回复失败: {chat_record_error}")
'''
if old_send not in text2:
    raise SystemExit("send success block not found")
text2 = text2.replace(old_send, new_send, 1)
p2.write_text(text2, encoding="utf-8")
print("patched ai_handler.py")