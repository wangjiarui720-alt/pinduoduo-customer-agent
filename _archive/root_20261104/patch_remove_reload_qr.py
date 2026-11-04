# -*- coding: utf-8 -*-
from pathlib import Path
p = Path(r"C:\Users\Administrator\pinduoduo-customer-agent\ui\auto_reply\ui.py")
text = p.read_text(encoding="utf-8")
old = "            self.logger.info(f\"账号 '{account_data.get('username')}' 扫码验证成功，已设为在线\")\n            self.reloadAccounts()\n"
new = "            self.logger.info(f\"账号 '{account_data.get('username')}' 扫码验证成功，已设为在线\")\n"
if old not in text:
    raise SystemExit("reload line not found")
text = text.replace(old, new, 1)
p.write_text(text, encoding="utf-8")
print("removed reloadAccounts on QR success")