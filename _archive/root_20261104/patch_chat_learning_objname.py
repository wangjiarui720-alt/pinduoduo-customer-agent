# -*- coding: utf-8 -*-
from pathlib import Path
p = Path(r"C:\Users\Administrator\pinduoduo-customer-agent\ui\chat_learning_ui.py")
text = p.read_text(encoding="utf-8")
old = "        super().__init__(parent=parent)\n"
new = "        super().__init__(parent=parent)\n        self.setObjectName(\"聊天学习\")\n"
if old not in text:
    raise SystemExit("super init not found")
text = text.replace(old, new, 1)
p.write_text(text, encoding="utf-8")
print("patched objectName")