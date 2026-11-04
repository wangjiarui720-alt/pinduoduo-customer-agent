# OneDesk 自动回复链路 REA 拆解与本项目对齐

日期：2026-10-21。实现目录：`F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent`。

## 当前结论

本轮已从 OneDesk 的实际 CIL 中读到消息来源区分、自动消息回声处理、按店铺账号排队、固定策略与 AI 分流、执行归属及开关复核、人工输入检查、发送失败跟踪等链路。本项目据此实现独立的原生接待自动回复核心、JVE/JEV 决策门禁、Qt 控制器和页面适配边界。

**状态仍为接入开发与现场核验中。抖音当前真实会话的只读消息读取和独立账户身份核验已有现场证据；真实客户新消息自动回复、发送及平台确认闭环尚未验收成功。** 唯一真实受控 QA 已尝试一次：候选通过 JEV，但没有平台新出站 ID，买家明确反馈没有收到；许可已消费，当前暂停且不自动重试。生产 reader 默认只读，不能将读成功、本地测试或模型合成输入检查写成实店自动接待完成。下一步优先恢复 OneDesk 原生/SDK 接入及发送契约。

保留本项目原有 JVE（代码中为 JEV）能力。**没有证据证明 OneDesk 使用 JVE、JEV 或 TypeSafe。** 此处学习的是已经观察到的接待流程；JEV 是本项目自己的决策层。

## 静态证据及边界

目标文件：`G:\客服软件\OneDesk AI.dll`，29,837,312 字节，SHA-256：

`490b6373e9a42cdd59d6df4c781fa47738d480bf1d7046b68a88a75ad04c5d8a`

| 本地证据 | 内容 | 证据标识与范围 |
| --- | --- | --- |
| `temp/onedesk-rea/type-index.json` | REA 6.7.0 自带 metadata readers 静态索引，1946 个 TypeDef | 文件记录 `reader=REA 6.7.0 metadata readers` 与上述 SHA-256；此索引没有独立 evidence_id |
| `temp/onedesk-rea/auto-core-members.json` | AutoReplyService、MessageQueueService、IPlatformHandler、PinduoduoHandler、DouyinHandler | `ev_a3ee67ddea9cb837864d1edd47aeaea300d55095cba2173e1cb32d32934d1dbe`；5 类、396 个方法 |
| `temp/onedesk-rea/auto-state-members.json` | 6 个相关异步状态机的 MoveNext 与 SetStateMachine | `ev_eb49ebfa62a2affc9548dd6ed5fbef945c7c068c7e1ab0ab832b532f3e37ba44`；6 类、12 个方法 |
| `temp/onedesk-rea/auto-learning-summary.json` | 本报告可复核的摘要、方法坐标、已解析调用与现场边界 | 从上述 JSON 提取，不含客户资料或凭据 |

读取方式是解析磁盘中的 PE/.NET 元数据与方法体，**没有加载或执行目标 DLL**。报告中的 token 仅对这一 SHA-256 构建有效，不能跨版本套用。

两个成员证据均报告 `metadata.status=partial`、`coverage.state=partial`。具体问题为 Module 表有 2 行、Assembly 表有 2 行、一个 GUID 堆索引越界。大量方法名、字段名和字符串解析器仍为混淆名称，部分调用目标无法解析。

下表所列关键方法体均为 `status=present`，其声明的指令数与已解码数相同，`truncated_instructions=0`。这说明所选方法体没有被表示预算截断，**不代表所有调用语义、字符串、参数或完整业务分支已经恢复**。

## 从实际 CIL 可确认的链路

坐标中的 IL 偏移采用十进制字节偏移。可在原证据的 `methods[].body.anchors` 与 `call_edges` 中按 token 和目标 token 交叉核对。

| 环节 | 已解析的方法体和调用 | 能确认的内容 | 尚不能据此确认的内容 |
| --- | --- | --- | --- |
| 消息进入 | `AutoReplyService.OnChatMessage`，`0x06001751`，888 条指令；读取 `CdpMessage.SenderType`（IL+48 等）、`IsAutomatedSenderMessage`（+91）、`ShopAccountId`、`MessageId`（+249 等） | 处理链使用消息来源、店铺账号和平台消息标识，不只是按聊天文字触发 | 不可把 sender 类型的混淆字符串值、消息 ID 生成规则或完整去重算法当作已恢复 |
| 自动回声与抑制 | 同一方法实际调用 `IsDifferentConfirmedAutomatedEcho`（+446）、`RememberConfirmedAutomatedEcho`（+476），读取 `SuppressAutoReply`（+713） | 有自动发送回声识别及显式抑制入口 | 未还原回声缓存键的所有组成、失效时间和每个抑制分支 |
| 消息队列与事件扇出 | `MessageQueueService.Enqueue`，`0x06002036`；新全体 caller scan 见 `rea-reply-chain-contract.md`：主 VM `0x06000906` IL+974 Enqueue，另一分支 +1302 OnChatMessage | 内部队列按店铺账号组织；入队与自动回复入口是消息回调中的分别调用 | 没有找到 Dequeue/MarkProcessed 直接调用者，不能认定“队列 consumer 驱动 Process”，也不能据此新增第二个接待器 |
| 策略与 AI | `<ProcessAutoReplyAsync>d__109.MoveNext`，`0x0600196b`，3165 条指令；读取 `ShopAccount.AutoReplyEnabled`（+4718）、`AiEnabled`（+4735），调用 `FindMatchedReplyStrategyAsync`（+5735），读取 `ReplyStrategy.ReplyContent`（+5859 等）及 `DirectReply`（+5919） | 自动处理总开关和 AI 开关是独立值；流程存在匹配固定策略、读取直接回复内容的路径 | 不能把 AI 关闭解释成所有策略关闭；完整匹配条件、优先级和每条混淆分支仍未恢复 |
| 执行资格复核 | `<CanContinueReplyExecutionAsync>d__261.MoveNext`，`0x06001920`，266 条指令；调用 `IsCurrentOwnerSessionAsync`（+161、+655）、`GetOwnedShopByIdAsync`（+286），读取/比较 OwnerUserId，再读取两个开关（+427、+438） | 持有归属、当前所有者会话、取消状态和开关参与继续执行判断 | 此归属校验是 OneDesk 自己的执行上下文，不能直接等同于平台已登录或平台官方身份核验 |
| 人工输入保护 | `<HasPendingManualInputAsync>d__137.MoveNext`，`0x06001961`，241 条指令；调用 `get_CheckInputContent`、委托、`IsNullOrWhiteSpace`、长度判断；另有 `<WaitForManualClearanceBeforeSendAsync>d__119.MoveNext`，`0x06001989` | 发送前有人工输入内容检查及等待人工清空的独立路径 | 没有恢复各平台编辑器选择器、超时阈值和全部异常分支 |
| 发送串行化 | `<SendAutoReplyAsync>d__135.MoveNext`，`0x0600197b`，408 条指令；调用 `ConcurrentDictionary.GetOrAdd`、`SemaphoreSlim.WaitAsync/Release`，保留 convId 和执行对象 | 发送有并发门控，不只是生成完立即无条件点击 | 不能由此保证所有平台上的实际发送次数或完整锁粒度 |
| 发送、失败与记录 | `<SendAutoReplyCoreAsync>d__136.MoveNext`，`0x0600197d`；新静态证据已解析 +5110 构造 `AiReplyRequest`、+5131 取委托、+5138 Invoke | `SendReplyAsync: Func<AiReplyRequest,Task<bool>>` 由主 VM 注入；请求字段来源和宿主 prepare/send/confirm 及 ok/reason/retry 契约已恢复 | 静态契约不能证明当前网页兼容、真实出站 ID 或收费规则完整；DOM 同文可见确认也不能当成本项目的官方消息 ID 确认 |

上述“已解析调用”是方法体里存在具体目标的方法调用证据。新扫描已修正拓扑：消息回调分别通向内部 Enqueue 与 OnChatMessage；不能画成已证实的 `OnChatMessage → 队列 consumer → Process`。文本处理 state `0x0600195d` IL+198 调用 kickoff `0x0600177b`，再装配 Process state `0x0600196b`。详见 `temp/onedesk-rea/rea-reply-chain-contract.md/.json`；反射和动态调用仍不由直接 caller scan 穷尽。

## 平台 Handler 的边界

`IPlatformHandler` 声明了 `get_WebSocketInterceptorScript`（`0x06002d63`）、`ParseChatMessage`（`0x06002d64`）、`ParseBinaryMessage`（`0x06002d65`）、`SendMessageScript`（`0x06002d66`）等接口；其接口声明方法体为 `absent`，这是接口声明证据。

| 平台 | 声明及可读取方法体 | 本轮可据此学习的分工 |
| --- | --- | --- |
| 抖音 | `get_WebSocketInterceptorScript` `0x06002d1b`、`ParseChatMessage` `0x06002d1c`、`ParsePigeonPayload` `0x06002d1d`、`PrepareConversationScript` `0x06002d13`、`SendMessageScript` `0x06002d11`、`ConfirmSentMessageScript` `0x06002d12` | 页面消息接入、平台内容解析、切到目标会话、发送、确认分为不同方法 |
| 拼多多 | `get_WebSocketInterceptorScript` `0x06002ea6`、`ParseChatMessages` `0x06002eab`、`ParseChatMessage` `0x06002ead`、`PrepareConversationScript` `0x06002eb0`、`SendMessageScript` `0x06002eaf`；另有 `ApiSendMessageScript` `0x06002eaa` | 平台差异由适配层承担；不能直接拿抖音的页面规则给拼多多使用 |

后续已经恢复抖音 DOM Send/Confirm/Prepare 三份完整脚本文字、插值参数次序和精确选择器，见 `temp/onedesk-rea/script-recovery/README.md`、`recovered-script-evidence.json` 与三份 `*.recovered.template.js`。19/19 段 GQ 字符串均解析；插值字面量长度/格式参数数分别为 5782/6、2083/3、2493/3，且仅通过语法检查，没有执行。Send 参数为 message/customerName/conversationId/talkId（第4项 DOM 模板未使用），Confirm 为 message/conversationId，Prepare 为 customerName/conversationId。运行参数保留占位，不含真实客户资料。

恢复的输入框/发送控件为 `textarea[data-qa-id="qa-send-message-textarea"]` 与 `[data-qa-id="qa-send-message-button"]`；会话前缀对齐、原生 setter→input/change→click、15 秒同文点击抑制及 `{ok,reason,retry}` 返回均来自实际脚本。宿主还有 SDK 优先分支：`SdkPrepareConversationScript(conversationId)`、`SdkSendMessageScript(message,conversationId,talkId,receiverId,securityUid,shopId)`；字段来源与执行/确认包装已恢复到 CIL 契约，SDK 平台对象与实际调用仍待继续恢复和验证。抖音已恢复不能扩展成拼多多已恢复或当前网页兼容性通过。

原脚本按昵称/文本模糊选客，DOM 确认靠同文节点增加且无失败标记，没有官方出站 message ID；宿主旧 retry 默认还存在未知 JSON 可重试的宽松路径。这些弱证明不原样接入本项目，保留真实身份、人工草稿、单次许可、lease、`SENT_UNVERIFIED` 及新增平台 ID 确认。模板未进入生产，没有复用已消费许可实发。

### 继续静态提取脚本的结果

REA 6.7.0 CLI 的 `inspect-managed-members` 提供 CIL 和 `ldstr` 检查，但没有本混淆程序集的自动字符串恢复专用命令。早期直接 `user_strings` 只读到空字面量；后续使用 REA 自带字节解析器、有限静态算术模拟和资源池校验，已恢复上述抖音模板与 AI 字面量。这里没有加载目标程序集，也没有把普通 PE 资源检查等同于解密。

混淆字符串类证据 `temp/onedesk-rea/string-resolver-members.json`（`ev_f2a70e63b95d157ae9109cc9670e22beb30a346b1bf1fec8276b1c2d78b99961`）仍为 partial。`GQb61Dp8v` 为 `0x06003235`，148 条 CIL 指令；后续静态恢复池有 8545 条合法长度前缀 UTF-16 记录，池 SHA-256 为 `f9f198970d8b605031e6d94ffac403facff4cff6db512e8d46f8b2e595212b84`，见 `script-recovery/pool-static-validation.json`。全部选定脚本段和本次 AI 方法调用已解析，不宣称整个产品所有混淆调用点均恢复。本轮没有运行字符串类、静态构造器或 DLL。

以下资源表记录早期提取阶段。后续已静态恢复混淆 UTF-16 字符串池，并在 AI 候选专项解析 217 个调用，见下方“AI 候选生成的新增恢复”；不能再把“混淆字符串全部未恢复”作为当前结论。使用 REA 自带 `ManagedPeReader` 映射资源 RVA，早期静态切出两个明名 JS，并逐一核对原 `artifact.json` 中资源长度及 SHA-256。原始文件与区域坐标仅存于已忽略的 `temp/onedesk-rea/static-resources/`，没有拷入生产代码或执行。

| 托管资源 | 静态发现 | 对本次接待机制的价值 |
| --- | --- | --- |
| `UniChatAI.Services.Douyin.new_ab.js`，14,275 字节，SHA-256 `b42186dffc62e046e361b5a760f2d6b0ee294978645d65407fd4f4907525460c` | 包含 `getABogus`、UA 混淆及加密相关函数；未发现会话、编辑器、消息回执结构 | 属于签名/风控相关资源，不运行、不移植；没有从它获得客服会话或发送定位依据 |
| `UniChatAI.Qianniu.SendTrace.js`，49,754 字节，SHA-256 `e4782305c3e68918fce283e0f02eb3af9afc3811ac42cef7c6d999d1aa5e0199` | 千牛诊断观察器包含 iframe/可编辑区域计数、`window.onEventNotify` 观察、`cid.ccode`、`mcode.messageId`、`originalData.text`、`sendStatus`、`issendfail` 等结构 | 支持“分别观察会话标识、消息 ID、编辑器、发送失败与回调”的设计分工；这是千牛诊断脚本，不能当作抖音/拼多多字段或可用协议 |
| `OneDesk AI.g.resources`，135 个内部条目 | 静态资源索引未发现 `.js`；相关名字只有平台图标及 `webbrowsercontrol.baml` | 未从此资源找到可复用的抖音或拼多多明文发送脚本 |

抖音 `ParseChatMessage` 调用 `JObject.Parse` 并分到 `ParsePigeonPayload`/`ParseMethodPayload`，后者写入 CdpMessage 会话、消息及来源字段；本报告尚未对这一输入解析支线逐字段完成恢复及真实事件映射。不能将已恢复的 DOM 模板/宿主参数契约扩大为所有上游消息协议已恢复。拼多多 Prepare 短方法体调用 Send，但其平台适配和实际参数仍需独立核实；不凭方法名或空文本猜测实现。

### 拼多多旧接入不能替代原生会话核验

只读核对 `core/titan_ws_parser.py` 的 `normalize_push`：入口先要求 `payload.target_id == user_id`，随后却把 `payload.target_id` 保存为 `conversation_id`。在这条现有规范化路径上，该值是操作员路由 ID，不能充当已核验的真实买家会话 ID。离线合成复现见 `temp/onedesk-rea/pdd-offline-boundary.json`：2 个不同买家、2 条接收消息，归一化后只有 1 个不同的 conversation 值，且等于操作员路由值；未启动旧 channel、调用平台或发送消息。

因此不能把旧 MessageInbox 的该会话字段直接用于原生自动发送核验，也不能为获取事件而启动带自动处理消费者的旧 channel；其接入链路存在立即回复分支。可复用的是离线解码和 `from/to/msg_id` 等结构理解。Qt 持有页面仍需独立证明真实店铺、客服、客户、会话、最新入站事件及平台回执来源。此处记录的是新接入的边界，不修改旧功能行为，也不据此宣称原生拼多多已联调完成。

## 对应到本项目

```mermaid
flowchart LR
    A[当前店铺真实平台页面] --> B[官方身份与消息快照]
    B --> C[基线/去重/人工接管检查]
    C --> D[固定策略优先或现有模型与知识]
    D --> E[JVE/JEV 允许判断]
    E --> F[重新核对店铺/会话/消息/页面/开关]
    F --> G[原页面发送适配器]
    G --> H[平台确认或待核验状态]
```

图中是本项目实现目标及模块分工，不能作为真实平台闭环已经通过的证明。

| 本项目文件 | 对齐行为 | 当前证据层级 |
| --- | --- | --- |
| `core/embedded_sessions.py`、`ui/platform_browser.py` | 店铺独立持久 profile，复用当前店铺真实平台页面；本地备注不是身份 | 已有源码及隔离组件测试；本轮自动回复仍需真实身份及消息资料 |
| `core/reception_dom.py`、`core/reception_dom.js` | 校验 profile 证据、官方身份、平台消息 ID、方向、最新/未回复、编辑框与附件；发送前复查并区分发送与确认 | 已有真实抖音只读 profile 核验；原生 reader 默认只读，实际发送 profile 与闭环仍待验收 |
| `core/reception_auto_reply.py` | `observe → prepare → reserve_send → complete_send`；开启时先建立历史基线，取消过期候选、人工接管，持久去重与待核验发送 | 核心状态机测试；并非 OneDesk 队列实现的字节级复制 |
| `core/reception_reply_engine.py` | 固定策略解析接口优先；总开关和 AI 开关独立；复用现有模型配置、回复风格、精确本店知识与人工样本；禁用平台动作工具 | mock 与隔离知识测试；固定策略 resolver 是可接入接口，不能宣称所有 OneDesk 策略已移植 |
| `Agent/CustomerAgent/custom/jev_client.py`、`jev_gate.py` | 新原生链路显式启用现有 JEV；无配置、不可用或判断拒绝时禁止原生自动发送；旧链路环境变量默认保持 | JEV 合成输入联网可用；无实际客户发送验收 |
| `ui/reception_auto_reply.py` | Qt 主线程持有页面、采集与发送；工作线程只生成及判断；异步返回再核验页面、上下文及超时 | Qt 控制器/模拟 transport 测试，未据此声称实店收发成功 |
| `ui/native_reception.py`、`ui/main_ui.py` | 原生接待作为默认页，店铺独立“本店自动回复/AI”开关与 JVE 草稿；本次显式开启才观察，重启不暗中恢复旧后台发送 | UI/控制器集成测试；仍需用户真实会话现场验收 |

NativeUI 现按控制器实际有效 profile 展示三种能力：生产拼多多为 `unavailable`，自动开关禁用并提示原生自动回复尚未接入；生产抖音为 `read_only`，可开启“观察当前会话”，始终明确“不自动发送”；单次 QA 只有指定抖音店铺的深复制 profile 为 `send`，保留“本店自动回复”和单次说明。profile 查询异常或旧注入控制器没有能力查询时按不可用处理，JVE 手动草稿仍保留。`send` 只表示适配能力，不代表身份、消息、JVE 或平台送达已经核验。

本项目没有照搬 OneDesk 的 WebSocket/API 协议。当前采用已有页面的严格适配边界；页面资料缺失时保持不可用，不按昵称、时间、备注或 URL 推定官方身份。JEV 加入本项目是用户要求保留的能力，与 OneDesk 的模型选择没有证实关系。

### 历史会话与发送提交边界

原生页面可能在同一份文档内切换不同客户。基线现在按真实店铺、客服、客户、会话和页面代次建立；首次打开某个历史客户的未回复消息不能被当成“开启后新到达”。在 A 与 B 之间切换或切回旧会话时，先把当前历史内容建立为基线，随后出现新的平台消息 ID 才有机会创建任务。生成期间切换客户后再切回，也不能恢复已经失效的旧候选。此边界已复核到当前核心与隔离回归，仍不等于真实平台客户切换已经完成现场验收；复核没有调用模型或发送消息。

发送的不可撤回边界是把脚本交给 renderer 执行。交给 renderer 后，即便用户暂停、切店、关闭窗口、页面变化或回调超时，也不能声称已撤回平台操作；状态保持 `SENT_UNVERIFIED`，不自动重发。暂停只停止后续任务，已经提交的这一次仍可能由平台完成。

当前发送脚本有单次 nonce 和最长 5 秒的过期 lease；文档内记录已消耗 nonce，拒绝重复执行。脚本在填写前检查官方身份、会话、消息基线、编辑框及发送控件，填写触发 input 事件后、点击前再次核对上下文、控件及 lease。**lease 是过期与重复执行保护，不是提交后的撤回机制。** 这些边界已有源码与隔离脚本测试依据；实际平台的点击、回执和人工交错仍需现场验证。

## 本轮验证与未完成项

### AI 候选生成的新增恢复

新分析直接读取实际元数据/CIL，而非仅复述旧报告，详见 `temp/onedesk-rea/rea-ai-generation-analysis.md` 与同名 `.json`。新增四份 REA 成员证据、20 个完整目标方法 CIL、217/217 个字符串调用的静态算术恢复均落盘；没有执行目标 DLL 或调用 OneDesk 云服务。完整 1730 字基础客服提示、店铺补充段、348 字收尾规则及固定策略润色规则已经恢复，元数据整体仍为 partial。

实际模型路径为 Process `0x0600196b` IL+7953 → wrapper `0x06001814` → ChatWithConcurrency state `0x06001924` → `AiReplyRequestPolicy.ExecuteAsync` → closure state `0x06001907` → `IAiProvider.ChatAsync(systemPrompt, List<(string,string)> messages, CancellationToken)`，返回 `Task<string>`。本地策略包括固定回复直接/润色分流、会话历史、商品学习及策略上下文、店铺补充提示、并发 semaphore 与取消；请求默认总预算 61 秒、单次 30 秒、transient 首次故障最多重试一次、间隔 350ms。候选请求重试不能套用于不明平台发送，本项目总 job 时限还必须留给 JEV 与发送前复核。

`ServerAiProvider` 实际读取 OneDesk 自己的用户 Token/Session 后 HTTP 提交 SystemPrompt/Messages，解析 response.Ok/Reply，并处理费用与会员。不能移植其凭据或把云服务当成本地逻辑。另有 `DeepSeekProvider` 实现，静态请求模型为 `deepseek-v4-flash`；**provider 实现存在不等于现场实际选用**，也没有证据证明 OneDesk 使用 JEV 或相同 thinking 设置。专项分析开始时 engine 尚缺 `DirectReply=false` 分支；2026-10-22 后续已接入本地策略的固定直接/生成参考分流及每店配置，最终正文统一经 JVE。所有商品/订单缓存过滤及平台能力规则仍未同等接齐；没有将恢复的完整 OneDesk prompt 原样写入生产代码。最新整合边界见 [当前客服整合记录](RECEPTION_INTEGRATION_CURRENT.md)。

本项目按用户最新图接入的是自己的流水线：买家上下文/商品知识参考 → DeepSeek thinking 最终候选 → JEV，阈值 **0.70**。原生模型启用 thinking+low、至少 2048 tokens，旧 LLM 默认行为保持；reasoning 只记长度，不回传给 JEV，也不作为客服正文。真实纯合成联网检查见下表；它与 OneDesk 的静态流程证据分开记录。JEV 插入最终候选及本项目 action guard 之后、平台发送预留之前，固定直接、润色和自由生成都应受同一门禁。

以下是不同代码快照和范围的回归记录，不相加写成一个全量测试总数；最新 UI/控制器/QA 修改已另行复测：

| 验证范围 | 结果 | 说明 |
| --- | --- | --- |
| 较早原生接待相关 13 个测试模块快照 | 261/261，通过，68.419 秒 | 涵盖独立会话、路由、平台目录、模式隔离、草稿、启动入口、NativeUI、自动回复核心、Qt 控制器、DOM/探针、回复引擎及 JEV provider；不是后续修改后的新全量结果 |
| 旧 JEV 最新独立兼容验证 | 36/36，通过 | 新独立进程验证阈值边界与旧默认兼容；与其他范围不加总 |
| 较早 NativeUI、Qt 控制器与单次 QA 快照 | 94/94，通过，27.019 秒 | 包含三态能力、单次运行时启用和持久许可；后续另有 pending baseline/诊断修改，不能当成其后的新全量结果 |
| 当前单次 QA 入口辅助测试 | 31/31，通过；独立复核 4.151 秒 | 新增有限位置元数据与精确白名单传输诊断，合成测试未操作真实页面；与上述范围重叠 |
| 最新 LLMClient 与 ReceptionReplyEngine | 38/38，通过 | thinking opt-in、知识参考、最终正文进入 JEV 的顺序、不传 reasoning 等回归；不是全套平台验收 |

旧 JEV 测试依赖 `asyncio.get_event_loop()`，与 `IsolatedAsyncioTestCase` 混跑时会受后者关闭事件循环影响；分进程通过不应写成混跑问题已修复。以上均不能替代真实客户自动回复及送达确认验收。

### 真实抖音只读现场进展

现场使用软件已持有的 QWebEngine 平台页，没有转用其他浏览器或启动旧自动回复消费者。最新 `temp/onedesk-rea/live-schema/douyin-profile-validation.json` 为 `readonly=true`、`values_redacted=true`，已读取 **7 条消息**；平台 `serverId` 为 16 位。当前店铺、操作员、客户及会话标识均非空，脱敏长度分别为 9、16、88、110，不在本报告保存实际 ID 或消息正文。

操作员身份来自独立的 `__monaGlobalStore.data.initContextData.Store.instance` 中 selfInfo.id 的 MobX/MST `storedValue`，不是从当前买家/消息列表推断。最新现场诊断为 `CURRENT_ACCOUNT_IDENTITY_VERIFIED:true`、`CURRENT_SELF_LOGIN_EXPIRED:boolean:false`、`CURRENT_SELF_NETWORK_ERROR:boolean:false`。NativeUI 代码已接入独立的账户探针及 registry 绑定，支持在本店自动回复关闭时核验账户，并在已绑定身份不匹配时停止本店自动处理；这部分代码及隔离回归不能写成新进程的现场验收已经通过。当前账户状态证据也不代替每次发送前的客户、会话及消息校验。

用户本人发送的受控测试消息已被精确匹配，并确认属于同一个客户和会话；其后已有其他入站/出站消息，因此不把该历史测试消息重新补发。会话里既有的人工或平台机器人回复仍归属原发送方，不能算成本项目新链路生成或发送的结果。本轮观察范围仅为每店已经打开的当前会话，不代表已接入该店全部后台会话或所有客户。最新 validation 的 `at_latest=false`、`replyable=false` 也不能解释成允许自动回复。

`temp/onedesk-rea/live-schema/douyin-live-reader-acceptance.json` 已刷新：`message_count=7`、操作员标识长度 16、`account_identity_verified=true`，与本轮只读账户及消息结构证据一致；同时明确记录 `readonly=true`、`our_send_attempted=false`、`send_ready=false`。这些是只读提取结果，不能写成已完成自动回复或真实发送。

该只读快照来自缓存旧 normalizer 的较早长驻进程，尚不认识新加入的身份来源种类，因此同份脱敏结果仍可见 `IDENTITY_UNVERIFIED:conversation_id/customer_id/operator_id`：这是当时来源证明的规范化/校验仍被拒绝，不能把“已读出非空 ID”直接当成该校验已经通过，也不能忽略它继续发送。该快照还有 `LATEST_POSITION_UNVERIFIED`、`READ_ONLY_NATIVE_ADAPTER` 等独立诊断，不能把全部拒绝原因都归为缓存。后续新 QA 进程的独立账户探针已通过，另见下节；这不把旧只读快照改写为通过，也不证明新进程的自动回复发送闭环通过。

真实发送节点与 onChange/onClick 的静态短源已证明：点击处理器读取 React 闭包中的 state，给 DOM 赋值并触发 input 不能直接证明 React 已采用新文本。因此已接入“两阶段：prepare 后等待 props.value 与目标上下文一致，再 commit”，实际点击前再次核对会话、消息、人工输入和时效。节点 `send_enabled=true` 仅说明该快照里存在可用的发送控件，不表示已送达。后续唯一真实 QA 已进入一次提交或不明副作用边界，但没有平台消息 ID，具体结果见下节；不能再沿用早期“尚无任何尝试”的描述。

拼多多目前没有已核验的原生自动发送适配器，不能用旧 channel/consumer 或不准确的路由会话字段填补这一缺口。

### 当前账号已加载会话的只读队列结构

独立只读取证见 `temp/onedesk-rea/queue-discovery-evidence.md` 与 `temp/onedesk-rea/live-schema/douyin-queue-discovery.json`。当前账户身份核验通过，`conversationsInfo.conversationMap` 与 `messagesByConversationId` 两张原生 Map 均为 21 条；有界采样 4 个会话的 Map key 等于 own `id` 且均有消息组，当前所选会话也存在于两张 Map。发现根 store 不需要逐个切换客户。

这只能称为“当前登录账号已加载会话”的结构证据。尚未证明全店完整覆盖、分配与待接待状态语义、21 组消息完整性或未选中会话的可读消息模型/serverId；不能把 Map 长度、字段名或未读数直接变成待回复队列。当前 sender 仍只处理原生页面已选中的会话，未实现自动轮转或跨会话发送。OneDesk 内部 `MessageQueueService` 的店铺排队证据也不能填补这些平台发现与定位边界。

### 单次 QA 已尝试一次，平台结果未确认

`scripts/run_reception_auto_reply_test.py` 只允许指定已有抖音店铺会话和精确测试新消息，候选由操作者事先审阅；固定候选仍需原 JVE/JEV 判断允许，并核对候选未被改写。默认启动不自动启用；用户明确授权的 `--arm-once` 仅在目标页 ready 后启用一次，暂停、人工介入、身份不匹配或退出后不自动重启。运行时策略只覆盖目标店铺副本，不写 registry 身份、AI 开关或生产默认。固定 `--permit-id` 在 JVE 前经 `O_EXCL` 建立、写入并 flush/fsync，已存在或占用失败就不调用 JVE；失败记录不删除，不自动生成新许可。单次尝试后不重试；已提交且仍在等待平台确认时保持轮询，不能立即暂停并伪称已撤回。实验发送 profile 只为指定店铺深复制。验收 JSON 只记录状态和布尔值，不包含客户文字、回复文案或真实身份。

旧 QA 进程曾正常关闭，退出前为 `attempts=0`、无提交；新进程依据用户已有的单次授权使用固定 permit 与 `--arm-once` 启动，独立账户探针核验通过，随后建立基线并等待新测试消息。这些 attempt0/NOT_AT_LATEST 记录是过程历史，不能作为当前状态。

**当前唯一真实受控测试为 `attempts=1`、候选未改写、`jev_available=true`、`may_auto_send=true`、`send_submitted_or_unknown=true`，但 `platform_message_confirmed=false`。** 封存证据 `temp/onedesk-rea/auto-test2-unverified-result.json` 的 `state=unverified`、`reason=final_delivery_unverified_no_retry`、`permit_state=consumed`、`target.armed=false`、`last_status=PAUSED`；`auto-test2-buyer-feedback.json` 明确 `buyer_reported_received=false`。JEV 允许不等于平台送达，renderer 提交后也不能断言肯定没有副作用。当前暂停，不重试、不自动恢复或重新分配许可；未记录平台自动回复闭环成功。下一步转向 OneDesk 原生/SDK 的会话定位与真实发送契约恢复，发送验收与模型流水线分别处理。

以下真实模型联网检查的输入均为合成内容，没有客户资料或平台动作；它们与上述真实 QA 是不同范围：

| 现场记录 | 结果 | 能证明什么 |
| --- | --- | --- |
| `temp/onedesk-rea/live-jev-check.json`，2026-10-21 20:40:54（上海） | `configured=true`、`available=true`、`may_auto_send=true`、`reason=ok` | 本项目真实 TypeSafe/JEV 接入对该合成输入可用；不是实际平台发送许可 |
| `temp/onedesk-rea/live-native-engine-check.json`，2026-10-21 20:43:30（上海） | 候选回复 16 字、`jev_available=true`、`may_auto_send=false`、`reason=identity_unverified` | 原生模型生成和 JEV 可运行；未核验身份确实阻止自动发送；没有发生平台动作 |
| `temp/onedesk-rea/live-thinking-pipeline-check.json` | `deepseek_request → deepseek_final → jev_gate`；thinking=true、reasoning 118 字符、final 13 字符、JEV available=true；身份未核验故 `may_auto_send=false`、`sent=false` | 本项目真实 DeepSeek 思考与最终候选进入 JEV 的顺序可运行，阈值 0.70；没有证明 OneDesk 相同模型选择或平台发送成功 |

现场仍需完成：持续新入站事件与未回复判据、两阶段 React 状态提交、人工输入与附件保护、双店切换及重新登录/身份不匹配、页面代次失效，以及实际发送后由平台自身的新消息/回执完成确认。当前只读账户与消息结构核验不能替代这些环节，尚不能宣称“已经自动接入并成功回复真实客户新消息”。
