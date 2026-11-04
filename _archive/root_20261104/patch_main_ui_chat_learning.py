# -*- coding: utf-8 -*-
from pathlib import Path
p = Path(r"C:\Users\Administrator\pinduoduo-customer-agent\ui\main_ui.py")
text = p.read_text(encoding="utf-8")

old_import = "        from ui.Knowledge_ui import KnowledgeUI\n"
new_import = "        from ui.Knowledge_ui import KnowledgeUI\n        from ui.chat_learning_ui import ChatLearningUI\n"
if old_import not in text:
    raise SystemExit("KnowledgeUI import not found")
text = text.replace(old_import, new_import, 1)

old_view = "        self.knowledge_view = KnowledgeUI(self)\n"
new_view = "        self.knowledge_view = KnowledgeUI(self)\n        self.chat_learning_view = ChatLearningUI(self)\n"
if old_view not in text:
    raise SystemExit("knowledge_view init not found")
text = text.replace(old_view, new_view, 1)

old_nav = "        self.addSubInterface(self.knowledge_view, FIF.DOCUMENT, '知识库')\n"
new_nav = "        self.addSubInterface(self.knowledge_view, FIF.DOCUMENT, '知识库')\n        self.addSubInterface(self.chat_learning_view, FIF.DOCUMENT, '聊天学习')\n"
if old_nav not in text:
    raise SystemExit("knowledge nav not found")
text = text.replace(old_nav, new_nav, 1)

p.write_text(text, encoding="utf-8")
print("patched main_ui.py")