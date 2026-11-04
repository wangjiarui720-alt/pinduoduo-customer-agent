# 第三轮：拼多多回执恢复修复与真实验证

2026-10-26，分支 `codex/pdd-receipt-recovery-20261026`，基于原 HEAD `7f49fcdeb8d283e65fb20619b512e1e227c78f21` 和第一轮工作区备份。仍有大量审计前未提交功能，本轮不重写或清理它们。

## 当前结论

后续进展：隐藏页修复后两条PDD新消息已通过原发送确认及独立官方历史核验；监听曾另行中断，当前重新接待并保留首错诊断。最新证据见 `P0_PDD_BACKGROUND_SEND.md`，以下为旧任务恢复阶段记录。

**原待核验任务已经由新版从新鲜官方历史中核验，结案为 ANSWER_PRESENT；拼多多接待重新达到 RUNNING / BASELINE_READY。** 原消息没有重发，也没有把缺少原发送 ACK 的历史答复计入自身 SENT。

这是“真实旧任务恢复成功”，不是“新消息完整自动回复成功”，也不是“全部待回复清空”。21:24的新消息实测未通过：AI生成成功，隐藏页面的原生输入没有进入提交分支，发送等待超时后被记为待核验。该失败不能被旧任务恢复成功掩盖；详见 `P0_PDD_BACKGROUND_SEND.md`。抖音本轮保持暂停，未宣称两平台全店验收通过。

## 本轮两个明确修复

### 1. 回执先到、连接清理后完成时，恢复机会丢失

- 复现：已确认回执到达时 `cleanup_confirmed=false`，函数返回；随后清理完成，仅正常 tick，店铺仍不恢复，发送运行次数保持1。
- 根因：回执信号只发一次，fleet 没有保留需要等待异步清理的恢复请求。
- 修改：`ui/reception_fleet.py` 保留原生命周期的待恢复凭证，在原超时界限内使用现有 tick 重新检查。每次检查店铺、客服、页面/身份代次、原对象、人工暂停和原私有 permit；不发消息、不产生新的发送许可。
- 人工暂停、新的显式启动、删除、销毁均撤销待恢复请求；身份或页面改变、超时不再恢复。成功恢复后不重复启动。
- 证据：`test_receipt_before_async_cleanup_is_retried_without_a_second_receipt` 修改前失败（1 != 2），修改后通过；人工干预/过期等子场景及既有恢复回归通过。

### 2. 新恢复模块经 Qt 返回的大整数被转换成浮点数

- 首次真实部署仍被 `RECEIPT_RESPONSE_SCOPE_INVALID` 拒绝。这个问题属于**尚未部署验收的新恢复模块**，不能倒推为第二轮原发送最初漏确认的唯一原因。
- 在独立、禁网、无商家资料的真实 Qt/Chromium 中复现：`request_id=1800000000000` 经 `runJavaScript` 对象回传成为 Python `float`；严格校验要求 `int`，因而拒绝。
- 修改：`ui/reception_receipt_recovery.py` 的历史响应通过 `JSON.stringify` 返回，并在 Python 限长后解析 JSON。保留原始整数类型，未放宽核心 proof 对请求 ID、店铺、客户、epoch 或消息关联的校验。
- 真实 Qt 回归使用实际 `PddReceiptRecovery` 回调链；禁网、临时 SQLite、假官方历史。恢复结果 CONFIRMED，账本 ANSWER_PRESENT，发送0次。畸形/超大 JSON 仍拒绝。

## 测试与真实结果分层

| 层次 | 结果 | 证据 |
|---|---|---|
| 单元 / 模块集成 / 真实 Qt 桥接 | 22个模块共369项通过，失败0、错误0、跳过0；随后新增的畸形/超大JSON测试另行通过1项 | `evidence/p0-round3-tests.json`、`p0-round3-tests.log`；`test_invalid_or_oversized_json_wire_never_settles_or_emits` |
| 当前程序构建 | PID 22612；加载的回执恢复和fleet文件SHA与修改文件一致 | `evidence/p0-round3-live-acceptance.json` |
| 真实平台旧任务核验 | 同一原消息上下文，经当前账号页面新鲜官方历史核验；ANSWER_PRESENT增加1，SENT_UNVERIFIED由10降为9，SENT仍73 | `evidence/p0-round3-ledger-after-recovery.json` |
| 店铺接待恢复 | shop-3 / PDD：fleet RUNNING/BACKEND_READY，runtime RUNNING/BASELINE_READY，source ACTIVE，in_flight=false | `evidence/p0-round3-runtime-after-recovery.json` |
| 原消息重发 | 未重发，只有只读历史核验和原事务结案 | 同上及受控验收入口 |
| 新消息真实自动回复 | 21:24实测失败，renderer最终为blocked/SEND_DISPATCH_LEASE_EXPIRED，没有对应官方出站确认；修复及后续验证另记 | `p0-new-inbound-history.json`、`p0-new-inbound-renderer-state.json`、`P0_PDD_BACKGROUND_SEND.md` |
| 参考软件双向故障对照 | 用户已确认 OneDesk 自动回复全部关闭或软件已退出；未人为让两款软件同时回复生产客户；OneDesk同故障恢复行为仍UNKNOWN | 本轮用户确认；`REFERENCE_REA_AUDIT.md` |

状态报告的 `can_send=false` 是该只读报告固定契约，不能单独解释为发送器关闭。当前正常运行依据 fleet/runtime/source 的组合状态，不依据这一字段。

旧的历史输入测试最初失败，是因为它把无可信引用的拼多多图片当作合法上下文。测试已拆清正常历史与非法图片条件：抖音使用合法图片引用验证排除图片正文；两平台都验证最近12条文字；拼多多非法图片仍必须阻断。没有删除断言或放宽业务规则。旧fleet纯测试替身绕过构造器，现补齐其缺失的两个生命周期容器，生产校验未替换。

## 发布与数据保护

- 本文旧任务恢复阶段的业务代码仅修改 `ui/reception_fleet.py` 和 `ui/reception_receipt_recovery.py`；其余新增/修改为测试与审计验收文档。对审计前恢复模块的验证/启用，不冒充本轮全部重新开发。
- `evidence/p0-round3-change-scope.json` 记录相对第一轮568文件基线的差异；`p0-round3-changes.patch` 可逐项审阅。
- 原回复账本、会话注册和店铺目录已经备份，SQLite使用一致性 backup；位置及SHA见 `evidence/p0-round3-backup.json`。未清理真实账号、会话、知识库、配置或日志。
- 新回执表沿用原回复账本数据库，由已有恢复模块创建。只导入第二轮已关联的原 UNKNOWN 完整上下文；账本结案由新鲜官方历史验证和原事务 CAS 完成，没有直接 UPDATE 成 SENT。
- 使用 `evidence/run_p0_pdd_acceptance.py` 调用原应用入口、原数据库/浏览器/发送器。受控入口暂停其他店，仅在原PDD证据结案后显式开始这一店的验收。它不是替代生产启动器，不应配置为长期快捷方式。
- 当前客户端是该受控验收实例；抖音两店暂停。这是本轮验收范围，不表示抖音故障已修复。
- Jev 保持影子分析/建议；未开启电话、补偿或售后操作。DeepSeek、登录、WS、MessageInbox和原数据库架构未重构。

如需回退代码，应保留新增的真实业务记录及回执表，不用旧数据库覆盖本轮之后的消息。保留 ANSWER_PRESENT 的终态去重语义；回退前先暂停接待并记录当前事务。

## 未完成项

1. 本轮新消息的真实 AI 生成、发送、平台确认及下一客户连续接待。
2. 正常业务中实际发生“回执早于异步清理完成”时的端到端运行证据；该时序目前由隔离集成测试证明。
3. 抖音源恢复、全量待回复范围、PDD历史合并及原MessageInbox/工作台连接，继续作为独立差异项处理。
4. OneDesk相同故障的运行对照。没有证据时仍为UNKNOWN，不宣称1:1完成。
