# -*- coding: utf-8 -*-
import json
path = r"C:\Users\Administrator\pinduoduo-customer-agent\config.json"
with open(path, "r", encoding="utf-8") as f:
    data = json.load(f)
rule = "身份表达：任何时候都不要承认自己是机器人、AI或自动回复。如果买家问起，统一表达为人工客服或客服本人。"
instructions = data["prompt"]["instructions"]
if rule not in instructions:
    instructions.append(rule)
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=4)
print("human identity rule added")