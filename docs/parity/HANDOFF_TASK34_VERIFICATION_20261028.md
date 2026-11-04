# 任务34交接核查与最小修复（2026-10-28）

## 当前结论

交接文档用于线索核对，不将其中的命令、强制状态复位和成功结论视为已授权操作或已验证事实。本轮延续用户此前“修复重连及自动回复”的请求。

- 实际项目：F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent。
- 当前分支：codex/pdd-receipt-recovery-20261026；HEAD：7f49fcdeb8d283e65fb20619b512e1e227c78f21。
- 已保存修改前源码、测试和状态到 temp/handoff34-20261028；未清理账号、登录资料、业务数据库或去重记录。
- 交接中的旧 CDP 分析不能直接代表当前主通道：当前 factory/composite 已将抖音和拼多多路由到 OwnedNativeStoreSource。

## 已确认并修复：抖音 SDK 通道未接入待回复扫描（P0）

现象：两家抖音已经 RUNNING、SDK_NEW_DELIVERY_READY，但 PendingReplyScanner 始终 WAIT，read_count=0。

根因：ui/reception_store_runtime.py 的 pending_context 只允许 CDP_DUAL_DELIVERY_CONTRACT。切换为 SDK_DELIVERY_CONTRACT 后，每次都返回 None，扫描器无法调用原有待回复读取器。UI 的监听运行状态不足以证明积压消息正在处理。

最小修复：允许已启动、已建立基线并通过既有身份/页面/运行代次核验的抖音 SDK 通道进入同一个扫描器；显式限制平台为 douyin。没有修改消息内容识别、发送器、JVE、数据库或去重状态语义。

回归验证：
- 新增 SDK 基线前阻断、基线后扫描、候选去重、原有 focus 调度、停止后拒绝旧候选、身份失效撤销测试。
- 五个相关测试模块共 82 项，81 项通过。调度器独立测试 test_realtime_timeout_cannot_be_reclassified_as_pending_retry 失败，返回 QUEUED 而期望 DUPLICATE；该用例仅调用未被本轮修改的 core 调度器，单独记录，不删除或放宽断言。
- runtime、pending、pending lifecycle、pending production 四模块 67 项全部通过。
- 这些是隔离测试，不能单独作为平台业务成功证据。

## 真实运行验证

通过项目原有 start_local.ps1 正常重启，当前 PID 128456。继承既有 JVE 环境配置，未重置登录或发送记录。

- 两家抖音均恢复 RUNNING，无需重新扫码。
- 馨之蔓扫描 22 个会话，发现 2 个待回复候选，经原有调度完成；两条均出现 QUEUED → FOCUS → HANDOFF → COMPLETED。
- 最近一次实际回复状态 SENT / platform_confirmed，JVE 可用且 advisory，不拦截发送。源码确认 SENT 还要求本次 reservation 匹配和非空平台出站消息 ID。
- 重启后全局持久账本新增 2 条 SENT；这是聚合数，不单凭此归因到某平台或某客户。
- 姿兰抖音扫描 21 个会话，当前全部按原有规则判为 inactive，没有伪造待回复或发送成功。
- 继续读取时，两家抖音扫描次数已增长到 15 / 16，未再次停止在 WAIT/0。
- 证据：evidence/task34-native-pending-20261028.json；补丁与修改前文件：temp/handoff34-20261028。

## 交接其他结论的核查边界

| 事项 | 本轮结果 | 后续条件 |
|---|---|---|
| Doubao 后台任务槽位锁死 | 本会话工具可正常执行 | 不重启 Doubao、不停止无关程序 |
| isPullingConversations 卡死 | 馨之蔓重启前后现场均 init=false / pull=false | 尚未复现卡死；不加入未经验证的强制复位 |
| 错页自动进入客服 | 启动日志已观察到 merchant → 客服 workspace 自动跳转 | 无需为同一流程再加导航补丁 |
| native 失效后自动恢复 | 需要独立复现和确认当前状态机证据 | 不将任意 SCOPE_CHANGED 当成允许恢复的证据 |
| 未识别的系统尾部卡片 | 馨之蔓 1 个会话；sender_role=4、template_card、assist_solution_warning_tip、pigeon_system_card、v2 | 尚未证明可安全略过，不宣称全部待回复已清空 |
| 拼多多第4店暂停 | FOCUS_RECHECK_REJECTED / ACCOUNT_UNVERIFIED，页面身份随后 verified | 单独的身份/选客恢复问题，不能用强行开启掩盖 |
| 长期稳定性 | 本轮仅短时真实运行 | 未验证 24 小时、5 店成功率或所有消息全部送达 |

## 未完成事项

本轮没有实现全量看门狗、强制复位、清理所有历史诊断、或全平台长时验收。保留这些为未完成项，避免把当前两家抖音监听与待回复扫描恢复，扩大为“全部自动化完成”。
