# 风险复核与赔付台账：业务侧交接（2026-11-07）

本交接仅依据代码审查及隔离界面测试，不代表真实台账发生过损坏，也不证明平台打款或消息送达。Codex 此轮仅修改界面；请业务侧核实并修复服务层。

## P0：读取失败后可能覆盖原数据

- `core/reception_risk_review.py` 的 `RiskReviewStore._load()` 在文件读取或 JSON 解析异常、结构不合法时返回空列表；`mark_done()` 在未匹配记录时仍调用 `_save(items)`，再返回 `False`。如果读取失败后写入成功，原文件可能被空队列替换。
- `core/reception_compensation.py` 的 `ReceptionCompensationEngine._load()` 在读取或解析异常、结构不合法时回退空台账；`_update_status()` 即使未匹配记录仍执行 `_save(state)`，再返回 `False`。同样存在覆盖风险。
- 已用 `TemporaryDirectory()` 隔离复现：两份临时 JSON 写入 `{malformed` 后分别调用 `mark_executed('key')`、`mark_done('key')`，均返回 `False`，但分别被覆盖成空赔付台账和空复核队列。未访问真实文件；真实数据是否受影响未知。建议补充读取失败、无匹配、并发修改及写入异常场景；区分文件不存在与文件损坏，并让未知状态停止写入。跨进程并发与原子性需业务侧设计。
- 修复前，风险复核窗口中会调用上述写入的操作暂时关闭，仅允许查看；不影响平台实际发送和 JEV 的影子建议。`core/reception_auto_reply.py` 仍调用 `RiskReviewStore.append`，而 `append` 也先读取后写入；赔付的 `confirm_session_payout` 与 `record_promise` 同样可能在读取回退空状态后写入。界面保护不能覆盖这些后台入口，不能断言台账已安全，需业务侧优先处理。

## P1：复核与赔付的执行结果

`SENT_UNVERIFIED` 是待核验，`ANSWER_PRESENT` 仅表示已有回复，不能当成平台确认本软件送达。赔付台账本地状态也不能当作平台实际打款证明。复核状态更新与规则或台账更新不是同一事务；窗口关闭后，界面内防重复状态不持久。建议业务侧提供结构化结果、可恢复的幂等状态与明确的平台确认。

## P2：案例标签清空

`ui/Knowledge_ui.py` 案例编辑器清空标签时返回 `tags=None`；`database/knowledge_service.py::update_customer_service` 将 `None` 解释为不更新，因此清空全部标签不会生效。请业务侧确认兼容契约及迁移方案。该问题为既有行为，本轮不改数据库签名。

## 知识编辑并发边界

界面保存前对原字段和身份做再次读取与比较，能阻止已发生的可见变更被旧草稿覆盖；检查与更新之间仍有竞争窗口，商品同 session 检查也不等于原子比较并交换。草稿仅保留在界面进程中。需要服务层版本号或条件更新才能解决跨进程并发。
