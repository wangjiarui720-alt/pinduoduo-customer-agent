# OneDesk 当前版本：按店队列的只读 REA 证据（2026-10-30）

## 范围

目标 `G:\客服软件\OneDesk AI.dll`，SHA-256 `f2e6660b0bc56b60b9e4ae19c49ba561fe85821ebb0d5407ea52198eaa1902c0`。此哈希与 2026-10-26 的 `docs/parity/REFERENCE_REA_AUDIT.md` 目标 `638f8a642219aba236a9cdd90ddfda24421c704837c5437761347e2023b91c3f` 不同；本报告只对当前哈希负责，不能继承旧版本 token。

当前无 REA 专用 MCP 工具；本机 `rea-agents` CLI 6.7.0 可使用。下列命令仅解析 PE/CLI 字节与方法体，不加载或运行目标 DLL，不操作平台、不读取账号数据：

```powershell
$reaCli = 'C:\Users\Administrator\AppData\Local\npm-cache\_npx\af752b90495482d7\node_modules\rea-agents\scripts\rea.mjs'
node $reaCli inspect-managed-members 'G:\客服软件\OneDesk AI.dll' --type 'UniChatAI.Services.MessageQueueService' --format json
```

本次结果留存在同目录 `message-queue.json`，证据 ID `ev_528a73f2bfa651ae1c9825acfa714b7e6dd2817cb06b65c2db7502b55948776b`。一次仅选 `UniChatAI.Services.AutoReplyService` 的独立结果为 `auto-reply.json`，证据 ID `ev_9170bde9f45c7c722f3d8971f1c1168a7e95644ea3277251efe2a45cfc1bf82b`。CLI 元数据和选择覆盖均为 partial：Module 和 Assembly 各报告两行、GUID 索引异常；存在未知 call token，不能视为完整反编译。

## 已观察的本地队列方法

当前版本 `UniChatAI.Services.MessageQueueService` 具有 `Enqueue`（方法 token `0x06002489`）、`Dequeue`（`0x0600248a`）、`GetPendingMessages`（`0x0600248b`）、`GetPendingCount`（`0x0600248c`）、`MarkProcessed`（`0x0600248d`）、`Clear` 和 `ClearAll`。这些 token 仅属于上述哈希。

- `Enqueue` 的调用锚点：IL14 `CdpMessage.get_ShopAccountId`，IL53 `ConcurrentDictionary.GetOrAdd`，IL82 `Volatile.Read`，IL87 装载常数 20，IL89 条件分支，IL102 `ConcurrentQueue.TryDequeue`，IL119 `ConcurrentQueue.Enqueue`，IL130 `Interlocked.Increment`，IL151 `Action.Invoke`。它显示队列选择与店铺账号字段、计数检查、入队和事件调用存在本地关联；仅凭这些锚点不确定所有并发路径的最终容量与消息是否被永久丢弃。
- `Dequeue` 的 IL16 调用 `ConcurrentDictionary.TryGetValue`，IL34 调用 `ConcurrentQueue.TryDequeue`，IL50 调用 `Interlocked.Decrement`。这证明本地出队和计数更新的调用链，不证明消息处理或平台发送已完成。
- `GetPendingMessages` 的 IL16 读取字典项，IL26 存在空数组分支，IL38 对并发队列调用 `ToArray`。`GetPendingCount` 的 IL16 查字典、IL35 读计数、IL40 调用 `Math.Max`；此处的 pending 是该对象方法命名，不足以证明代表平台全量历史未回复。
- `MarkProcessed` IL9 调用 `CdpMessage.set_IsProcessed`。单独出现这一调用不能证明平台收到回复或已更新业务数据库。

## 未确认

UI 入口与此队列的确切触发关系、读取源是否覆盖完整平台待回复、账号变更/网络中断/重启后的恢复、队列上限在并发场景的表现、处理结果与发消息回执的因果关系均 UNKNOWN。此次未操作参考应用或实际客户，不证明任何真实消息收发成功。AutoReplyService 单类型扫描未发现直接指向此队列类型的调用边；异步状态机或其他类型可能存在调用，不能据此断言不存在关系。参考软件的云端决策和平台服务端行为仍 UNKNOWN。

## 对当前版本的补充：事件来源与队列调用方

在相同目标哈希下，使用 `queue-callers.mjs` 调用 REA 6.7.0 随包 PE/CIL 静态解析模块，扫描当前 14,501 个 MethodDef 中 14,401 个有文件体的方法，结果 `queue-callers.json` 含 4 个直接调用 `MessageQueueService` 方法的调用方。脚本只读取目标文件字节，不加载或执行目标代码；与上文 CLI 结果同样受元数据 partial 影响，扫描器自报 `issues=0` 不能消除 CLI 的元数据问题。

- `WebViewModel.Initialize`（`0x060012ac`）IL106 将 `WebViewModel.FLDZ7vjctp`（`0x060012bd`）作为委托绑定，IL117 调用 `WebViewPool.add_ChatMessageReceived`。这证明订阅本地事件，不证明上游平台消息覆盖。
- 单类型 CLI 证据 `webview-events.json` 的 ID 是 `ev_9c9fdae9ed2a816da3cdae9018ccb4697418538015a85975f83a429c545ffed6`。其显示 `WebViewModel.add_ChatMessageReceived`（`0x060012aa`）访问字段 `0x040012f2`；`FLDZ7vjctp` 读取同一字段并调用 `Action.Invoke`。说明该本地方法可触发 WebViewModel 事件，不证明每种消息都会经过这里。
- `MainViewModel` 构造函数（`0x06000941`）IL1214 创建 `MEbqwjbd68`（`0x0600096a`）委托，IL1225 订阅 `WebViewModel.add_ChatMessageReceived`；另在 IL1247/1258 以条件分支订阅 `QianniuMessageBridgeService.add_ChatMessageReceived`。
- `MEbqwjbd68` 读取 `CdpMessage` 的 `ShopAccountId`、`SenderType`、`MessageType`、`SuppressAutoReply`、`IsAutomatedSenderMessage` 等字段。IL941–1002 包含 SenderType 比较、SuppressAutoReply 和混淆方法的条件分支；IL1014 调 `MessageQueueService.Enqueue`，IL1026 调 `QueueTrackReceived`；另一组条件分支下 IL1346 调 `AutoReplyService.OnChatMessage`。具体混淆常量、其他条件方法的语义未解密；**两项调用是同一处理方法上的条件分支，不能推断必然先后或队列是直接发送调度器**。
- 相同扫描观察到 `MainViewModel` 的 `0x06000963`、`<LogoutShopAsync>d__114.MoveNext`（`0x06000a5f`）和 `<RebindDouyinShopAsync>d__112.MoveNext`（`0x06000a6b`）调用 `MessageQueueService.Clear`。方法名和调用锚点不证明登出/重绑是否完整结束，也不证明被清除对象均可安全丢弃。

`message-chain-callers.mjs`、`event-send-callers.mjs` 分别复现上游订阅及事件回调调用点，结果与对应脚本同名 `.json`。本次没有证明 `OnChatMessage` 到真实平台发送和确认的闭环；当前构建的多个方法名已混淆，旧哈希分析中的同名方法和 token 不能直接迁移。平台实际回执和云端逻辑仍 UNKNOWN。

## 与本项目队列对照（差异等级：参考行为未确认）

- 参考当前 DLL 的 MessageQueueService.Enqueue 以 ShopAccountId 调字典 GetOrAdd，并出现与 20 的比较及 TryDequeue/Enqueue 锚点；事件处理器里的 Enqueue 与 OnChatMessage 处于不同条件分支，尚未证明该队列是自动回复调度的主队列或平台待回复总量。
- 本项目 `core/reception_store_dispatch.py` 的 StoreDispatchScheduler 构造默认 `max_queue=128`，并针对 target 维护队列；若非替换目标且 queued+active 达限，调用 `_pause(..., "QUEUE_OVERFLOW")`，会结束和取消内存任务。此处为源码静态证据，尚未用同场景对照真实参考软件和生产店铺。
- 两边的队列用途、单位、去重/合并、溢出后业务效果与恢复路径未证明等价；不能单凭常数 20 与 128 就标记为具体行为差异，更不能据此改限额、复制出队或删除用户待回复。当前的优先问题是本项目接收未核验保护不跨重启持久、队列未证明持久接纳与恢复；参考软件在同样断点的实际行为 UNKNOWN，不能归因为已验证的参考差异。
