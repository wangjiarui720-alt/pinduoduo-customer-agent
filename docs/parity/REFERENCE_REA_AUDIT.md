# OneDesk AI 参考程序：REA 只读证据审计

审计日期：2026-10-26。工作区：`F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent`。

本报告只审查参考程序 OneDesk AI（下称“参考程序”）。本轮仅创建本报告，未修改业务代码、业务数据库或账号资料，未重启客户端，未执行目标 DLL，未注入恢复脚本、请求 OneDesk 云接口或发送客户消息。参考程序既有运行中的自动回复开关值没有在本审计中得到证明，不写成“已关闭”。

## 结论与证据边界

1. **可以从当前构建取得相当具体的本地行为证据，但不能据此宣布完整 1:1。** 已有同哈希的 CIL、恢复脚本、BAML，加上本轮重新读取的配置/学习/质检方法体，能够说明部分 UI 绑定、字段组装、调用分支、取消条件和状态写回。
2. 参考程序不是一个“把聊天页面画出来”的壳：它有 WPF/WebView2 宿主、店铺浏览器池、平台接入层、消息事件、自动回复服务、配置和本地资料存储、云服务与付费资格等不同层。平台聊天、订单、商品和工单的页面来自平台工作台；外壳同款不等于接待功能同款。
3. **“方法存在”“调用已发起”“本地状态更新”“平台已接收”“买家实际收到”必须分别列证。** 本轮没有让参考程序在相同测试账号、消息、平台状态下完成接待和恢复。因此不能将任何收发功能标记为等级 A（运行结果一致）。参考行为或结果不明记 F；需要 OneDesk 云端、平台账号、会员/权限或官方结果验证的部分记 G。
4. 当前资料能够证明正在处理期间的待回复记录、消息合并和过时结果取消；**没有证明全部平台历史未回复会话都能被发现、补接和最终清空**。不能根据 `MessageQueueService` 名称推定一个完整历史积压消费器。
5. OneDesk 客户端内确有模型、学习、会员/算力相关调用，但服务端实现、真实选择的模型、计费一致性及外部动作结果仍是 **UNKNOWN**。JVE 是多多智能客服自有机制；本审计没有证明 OneDesk 内有 JVE/JEV 或其阈值。

等级沿用总审计定义：A 一致且有运行结果证明；B 基本实现但行为不同；C 已实现但运行异常；D 只有 UI、业务未接通；E 完全缺失；F 参考行为暂无法确认；G 外部系统或权限依赖无法验证。本报告以“已证明到哪一层”提供参考侧事实，不凭单侧静态资料为本项目分配 A–E。

## 当前目标、版本与工具

| 项目 | 本轮核对结果 |
|---|---|
| 目标 | `G:\客服软件\OneDesk AI.dll` |
| 当前 SHA-256 | `638f8a642219aba236a9cdd90ddfda24421c704837c5437761347e2023b91c3f` |
| 大小 | 31,865,856 字节；本轮 `Get-FileHash` 与已有 `alignment-20261026/subject.json:2–4` 相符 |
| 技术栈 | REA 给出 PE/x86_64；`OneDesk AI.runtimeconfig.json:3–11` 为 .NET 8 / WindowsDesktop 8；当前 TypeRef 含 `System.Windows.Window`、`CommunityToolkit.Mvvm.ComponentModel.ObservableObject`、WebView2、SQLite、Newtonsoft.Json、PaddleOCRSharp。它们是静态依赖证据，不证明每一组件当前运行正常 |
| CLI | 已安装 `rea-agents` 6.7.0：`C:\Users\Administrator\AppData\Local\npm-cache\_npx\af752b90495482d7\node_modules\rea-agents\scripts\rea.mjs`；本轮实际执行 `--help`、`inspect-managed-members --help` 及限定类型的静态读取成功 |
| MCP | 当前 `ALL_TOOLS` 未提供 REA 专属 callable；不能声称本轮通过 REA MCP 操作。使用的是已安装 CLI 和其随包静态 PE/CIL reader |
| 本轮新 REA 证据 | `inspect-managed-members ... --type UniChatAI.Services.OcrEngineService`：`ev_42d7e615c64e9fa011e35c34102d3a6c2ed0a3f5feaafb891b02c836baaea3a5`；目标哈希与当前文件一致；仅解析字节，未加载 CLR 目标 |
| 元数据限制 | 新 CLI 结果仍为 `metadata.status=partial`，Module 表 2 行、Assembly 表 2 行。当前 CIL 扫描摘要的 `issues=[]` 不能覆盖 CLI 的元数据 partial；二者检查范围不同 |
| 当前静态扫描 | 同哈希 `rea-current-full-flow.json` 记录 13,850 个 MethodDef、13,750 个有体 CIL 方法，保留 2,026 个重点方法完整指令；不能把“有体/未截断”解释为所有混淆值、调用语义、反射路径均已恢复 |
| 本轮额外读取 | 只从当前 DLL 字节读取 11 个配置/策略/商品学习/质检/数据概览方法体，核对目标哈希后按当前 metadata RVA 解码；结果要点及方法体哈希列于附录。没有写新提取脚本或运行参考业务代码 |

可复现的只读命令示例（不包含登录凭据，不启动目标程序）：

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath 'G:\客服软件\OneDesk AI.dll'
node 'C:\Users\Administrator\AppData\Local\npm-cache\_npx\af752b90495482d7\node_modules\rea-agents\scripts\rea.mjs' inspect-managed-members 'G:\客服软件\OneDesk AI.dll' --type UniChatAI.Services.OcrEngineService --token-limit 1700
```

`--token-limit` 仅限制工具展示，不能作为方法已完整读出的证据；本报告的完整调用摘要来自已有完整 JSON 或直接的字节 reader。CLI 拒绝同时使用结构化 JSON 和 token 窗口：`UNSUPPORTED_OUTPUT_COMBINATION`，本轮按帮助去掉结构化输出后成功。未安装工具、未改系统执行策略、未访问任何签名/风控调用路径。

旧 `20261021` 报告主要属于 SHA `490b6373…`（29,837,312 字节）；另有 `6432fba0…`、`bcbf73ea…` 阶段样本。它们的 token、RVA、字符串池、窗口参数不能直接套给当前构建。当前正文仅引用 `638f8a64…` 的方法；旧报告仅用于定位线索。

## 证据索引和引用方式

下列相对路径均以仓库根目录为基准；`L` 指文本文件行号，`IL+N` 指方法体内十进制字节偏移，BAML offset 指资源字节偏移。当前全流程 JSON 是单行压缩文件，引用 `L1 + selected[token] + IL`，不伪造不存在的逐方法行号。

| 编号 | 文件与定位 | 能证明的层级 |
|---|---|---|
| E1 | `temp/onedesk-rea/alignment-20261026/subject.json:L2–4` | 当前目标、大小、哈希 |
| E2 | `temp/onedesk-rea/alignment-20261026/rea-current-full-flow.json:L1`，`selected[token].body.instructions`、`methods`、`type_refs`、`callers` | 当前方法体、字段及直接调用边；不是运行结果 |
| E3 | `temp/onedesk-rea/alignment-20261026/current-flow-literals.json:L1–5`；登录方法 L25，删除 L1052，Process L1190，SendCore L1712，图片识别 L2139 | 已恢复的有限字面量与其 token/IL；文字仍需结合调用分支解释 |
| E4 | `temp/onedesk-rea/alignment-20261026/pool-reconstruction-result.json:L1–14` | 当前池哈希 `0b157cea…`、9,004 条 UTF16 记录、256 项静态算术检查；不是全产品解混淆或服务器恢复 |
| E5 | `temp/onedesk-rea/alignment-20261026/get_WebSocketInterceptorScript-IL35.literal.js:L9–59,L65–129` | 抖音 WebSocket 数据桥的可读代码 |
| E6 | `temp/onedesk-rea/alignment-20261026/SdkSendMessageScript-IL86.literal.js:L298–314,L324–391` | 抖音 SDK 目标检查、调用和返回值定义 |
| E7 | `temp/onedesk-rea/alignment-20261026/PddApiProbe.recovered.static.js:L240–295,L933–1017` | PDD 模板记录、时效、正文/目标检查、派发状态；没有在页面运行 |
| E8 | `temp/onedesk-rea/visual-20261026/rea-visual-provenance.json:L1–11`、`visual-resource-index.json`、`baml-coverage.json` | 当前 .g.resources 来源、137 个资源条目、BAML framing |
| E9 | `docs/ONEDESK_UI_RESOURCE_CONTRACT_20261026.json:L1–4` 及各 module 的 offset | 53 个 BAML 资源中的可解析属性；布局结构而非屏幕最终像素 |
| E10 | `temp/onedesk-rea/visual-20261026/decoded/*.baml.json`，下表给行/offset | UI 文字、属性、命令绑定；不是按钮运行结果 |
| E11 | 本报告“本轮新鲜方法体读取”附录 | 同哈希当前 DLL 的直接 CIL 摘要及方法体哈希；没有保存/操作参考业务数据 |

根任务的本轮去标识 UI 观察由 `docs/parity/evidence/ui-observation.json` 承载。本报告不代替其同屏截图、点击前后和 DPI 证据，也不把过去的多多客户端收发日志误标为参考程序结果。

## UI → 触发 → 数据 → 执行 → 状态 → 结果

| 功能 | UI 与触发 | 数据和执行证据 | 状态/结果与待核实项 |
|---|---|---|---|
| 添加店铺、扫码、进入客服页 | SessionList `ShowPlatformSelectionCommand`（E10 `views__controls__sessionlistcontrol.baml.json:L1351`，offset 3024），管理页 `AddShopCommand`（L1623，offset 3454） | `HandleLoginSuccessAsync` state `0x060005f4`：IL441 取平台账号提取脚本；1001 取 cookie domain；1489 解析账号；1948 读当前店铺；2411/2434 保存和序列化 cookie；2607 更新店铺；3321 构建服务页 URL、3815 Navigate。E3 IL3476/3695 明确主页确认后排队/跳转客服页 | 可证本地账号提取、记录更新和工作台导航，不是“扫码后只嵌入商家首页”。具体平台扫码取消、重复登录、账号不一致、失效后复登的最终行为未同场景复验，F/G。OneDesk 自身用户登录与平台店铺登录是不同层，不能混为一次身份核验 |
| 多店浏览器环境 | 左侧选择会话、刷新/关闭/后台菜单；E10 SessionList offsets 6594/7642/7841/8930 | `GetShopEnvironmentAsync` state `0x0600069d` IL171 调 `EnsureProfileBindingAsync`，IL285 等待；WebViewPool 有创建/校验/复用相关方法体。这里只能确认环境绑定校验和池化调用存在，未逐项证明磁盘目录命名和所有隔离键 | 扫码隔离、cookie 互不污染、跨店草稿保留、后台接收持续性、进程恢复后的同环境复用须单独现场验证；静态池类不证明“多账号全部可持续自动回复”，F |
| 删除店铺与关闭会话 | 管理页 `DeleteShopCommand`；左侧另有 `DeleteSessionCommand`（E10 SessionList L5779，offset 9099） | `DeleteShop` state `0x0600108f` IL311 `ShowDualConfirm`，IL343 `DeleteShopAsync`，IL465 事件委托，IL603 Toast。E3 L1052 起的确认文字明确商品/学习资料/相关任务移除、策略解除关联而保留策略内容 | 已证明“确认→删除服务→通知”的控制链；未展开所有数据库事务和文件清理，不把提示语当完整删除实现证明。关闭会话与删除店铺不能等同。本项目此前“保留知识库/AI 配置”的约定应作为差异，不能为1:1擅自删除，F |
| 抖音接收 | 平台 WebView 消息触发，而非一定需要先显示客户气泡 | E5 的 `sendToHost` 使用 WebView postMessage；对 ArrayBuffer 编码、Blob 读取，包装 WebSocket addEventListener/onmessage；另有 Pigeon.Msg 通道。`ParsePigeonPayload` `0x06003074` 有1275条已解码指令；主 VM `.ctor 0x06000908` IL1236/1269 订阅消息事件 | 能确认桥接和解析的本地结构；字段每种类型、断线重连、二进制协议版本、去重命中和最终处理覆盖未做参考程序现场验证，F/G。不能把本项目的CDP监听架构直接写成参考程序同一个实现 |
| PDD 接收 | 平台浏览器与 PDD handler | 当前 `ParseChatMessages 0x06003202`、`ParseBinaryMessages 0x06003203`、消息/二进制单条解析入口存在；恢复的 PDD bridge 还观察平台页面请求/状态。但并未对所有入站类型逐字段串到同一次真实平台消息 | 方法入口和代码结构不等于已证实时消息覆盖。历史待回复列表、分页、系统消息、卡片、图片和已处理消息排除规则仍须独立核对；F/G |
| 入站来源、回声与总入口 | WebView/平台 bridge 消息事件 | 主 VM `0x06000931` IL1020 `Enqueue 0x0600230b`，另分支 IL1337 `OnChatMessage 0x060018b5`。后者 IL48 SenderType、97 IsAutomatedSenderMessage、250 MessageId、443/473 检查/记忆已确认自动回声、711 SuppressAutoReply、905 MessageType | 证明存在按来源/类型/消息标识分流及回声抑制。不能将两条分支画成“Enqueue必经consumer再调用AI”；本次 direct caller 表不证明 Dequeue/MarkProcessed consumer，更不证明全平台历史清空，F |
| 忙碌会话、消息合并、待回复 | 新消息进入自动回复服务 | `ProcessAutoReplyAsync 0x06001ad8` IL42 TryAdd；E3 L1190 起 IL143 为正在处理时记待回复；IL2072/3287/7221/9058 为延迟、请求前、构建上下文、生成后的过时消息取消；IL2500/2847/3034/3915 为人工已回复/仍打字/已有正式回复跳过 | 可以证明这些本地分支存在，不能由日志文字推定所有触发条件或次数正确。尤其不证明启动历史补接扫描、全店分页范围和图卡覆盖率；“待回复0”或“运行中”也不是清空证明，F |
| 策略、AI、上下文、生成 | 管理页两类开关：ToggleAutoReply（E10 L5737）与 ToggleAiEnabled（L6782） | Process `0x06001ad8` IL4693/4710 分别读取开关；IL5710 匹配策略，5894 取 DirectReply。Main ctor IL1442/1488/1534 注入发送、目标准备、输入检查委托；候选核心与WebView执行层分离。生成前后存在账号会话及人工处理复核（E3） | 证明独立策略/AI分流，不能把 AI 关闭解释为所有固定规则关闭。当前云端选择/输出、全部提示词有效性、失败回退次数与真实响应均 UNKNOWN；服务端 G，未实测客户端分支 F |
| 执行资格、人工优先 | 人工编辑、账号/店铺变化、开关变化和取消 | `CanContinueReplyExecutionAsync 0x06001a8b` IL58/621 取消；161/655 当前所有者会话；286 归属店铺；390/410 OwnerUserId；427/438 两种回复开关。`HasPendingManualInputAsync 0x06001acc` 与 `WaitForManualClearanceBeforeSendAsync 0x06001af6` 为独立方法体，E3含等待及取消路径 | 参考程序自己的owner会话校验不等于平台官方账号核验。人工与自动竞争、跨账号过期候选是否零误发，须实际同场景测试；F/G |
| 买家图片 | 消息类型分支→图片处理 | `HandleCustomerImageMessageAsync 0x06001ac6` IL93 `CanUseImageRecognitionAsync`，598 `set_Content`；`TryRecognizeCustomerImageAsync 0x06001af0` IL565下载图字节、846并发等待、962 `OcrEngineService.RecognizeAsync`、1100读取FullText、1332 AvgScore；E3 L2139 起含下载空、OCR空/成功分支。当前 TypeRef 为 PaddleOCRSharp | 证明本地 OCR 通路，不能说全能视觉模型已理解衣服/破损/颜色；也没有证明无文字图片、过期链接、识别失败的最终接待结果。图片资格还依赖参考服务的授权，F/G |
| 商品卡、订单卡、售后卡 | 原平台卡片与自动回复类型分支 | OnChatMessage多次读取 MessageType，数据类型存在 OrderData；图片识别会读取OrderData。这里只能证明类型/数据分支，未把每一种平台payload、业务上下文和后续回复逐项串通 | 不得将卡片名称、平台原生显示、或占位符`[图片]`/卡片文本当成卡片自动处理完成。每种卡片均F；涉及订单/退款实际动作结果G |
| 抖音发送与确认 | 核心组装请求→宿主委托→SDK/页面分支 | `SendAiReplyAsync 0x06000a35` IL6018 调 `SdkSendMessageScript 0x0600306f`，6066 调 Confirm模板 `0x06003069`；E6 L298–314 按conversation目标探测，L350–388 为可发送检查、SDK派发和结果。原生现代route使用sendText，另有兼容route | E6 明确成功返回是 `sdk_send_dispatched`，async值只描述Promise，并非买家收到。必须继续查宿主确认与真实平台出站。静态代码不能授予任何真实发送资格，F/G |
| PDD 发送与确认 | 宿主选路→平台页面/API bridge | `SendAiReplyAsync 0x06000a35` IL6268 调 `ApiSendMessageScript 0x06003201`；E7 L240–295记录模板，L933–950核对bridge、正文、目标、人工草稿、模板和30分钟有效期/显式路由；L1017仅返回请求已派发。恢复脚本含页面组件及请求兼容路径 | 不能把前端乐观追加、HTTP派发或模板捕获当最终平台成功，更不能把这份bridge当跨版本稳定API。签名/权限/模板依赖只记录边界，不执行/移植/绕过；正式PDD同场景送达G |
| 发送记录、失败和算力 | 发出候选后宿主返回结果 | `SendAutoReplyCoreAsync 0x06001aea` 调发送委托，并消费失败原因；E3 L1712起区分人工草稿取消、页面发送失败不写AI记录、发送成功但本地记录失败、成功但扣费失败及免费回复。不是单一布尔状态 | 可以确认代码设计区分本地记录和计费失败；不能由这些分支推出平台Exactly-once、崩溃后准确恢复、扣费事务一致性。服务端计费/回执G，客户端真实故障恢复F |
| 登录失效与WebView恢复 | 登录失效事件、浏览器故障/用户刷新入口 | `MarkLoginExpiredAsync 0x0600060e` IL386取店铺、491更新LoginStatus、503更新数据库、936/959取登录URL；`OnLoginExpired 0x06000a27` IL304标记会话过期、551 RemoveSession。`RestartWebViewAsync 0x060006a9` IL193/240检查时间、796 Cleanup、806 Delay、920 GetOrCreateAsync、1041 Show、1062 SetControllerVisible | 证明有失效/重建流程与冷却判断，不能证明刷新后回执关联和未发送队列精确恢复；单纯能重开窗口不等于自动化恢复。未知发送是否重发、人工暂停能否保持等仍F/G |
| 店铺AI配置及复制 | 六步配置Finish、复制侧栏；E10 Setup L12652/L15499 | 新读 `FinishAsync 0x06001157` 组装店铺ID、风格、物流、保险、换货/退款、返现/赔付、补充prompt和UpdatedTime，IL464保存，559更新SetupCompleted，603Toast。`CopyConfigurationAsync 0x06001155` IL204读源配置、459批量保存、859关抽屉 | 可证UI→配置对象→保存接口→完成状态，未证明配置写入后的每条回复/订单动作一定遵循，复制目标准确性和失败回滚未现场测试；F |
| 回复策略导入/启停 | E10 ReplyStrategy L1008 ImportCommand，另有添加、模板、导出、行编辑 | 新读 `ImportAsync 0x06000e15` IL115当前owner、315文件选择、878/1947确认、1980导入、2077重载、2288Toast；`ToggleEnabledAsync 0x06000e1b` 有Revision写入和重载 | 证明文件选择/确认/导入保存调用链，不证明模板所有列、冲突处理、跨店关联和版本兼容；F。不能只把规则页改名就说等价 |
| AI产品学习/批量学习 | E10 ProductLearn L2117，含Fetch/BatchLearn/详情/策略/分页入口 | 新读 `Learn 0x06000bee` 读取商品与Learn状态，IL710资格检查、986展示编辑对话框、1384保存LearnText、1655启动任务；Batch `0x06000be8` IL205资格检查、546确认、881批量任务 | 本地资料编辑/任务发起已证；商品真实抓取范围、学习任务服务端处理、图片OCR结果、进度和重试实际闭环UNKNOWN，G；详情内容和跨店商品绑定同场景未核实F |
| 回复质检及转策略 | E10 ReplyQuality L3459 EditCommand | 新读 `EditAsync 0x06000dd0` IL205编辑框；338更新AI聊天内容；454读AddToStrategy；481–524组装规则字段/开关；539保存策略；750重载 | 证明可编辑历史AI回复并选转策略，不能认作自动评分模型或学习成功。评分来源、统计口径、编辑是否影响下次生成未知，F/G |
| 数据概览 | Dashboard页面及筛选/统计绑定 | 新读 `LoadDataAsync 0x06000801` IL73取所有店铺，436会话，641消息统计，872写AiReplyCount，900商品统计 | 这是本地统计查询与展示证据。数量口径、机器人/人工/失败/未知发送如何计入、实时一致性和服务端值未同场景验证，F |
| 通用设置、转人工、兜底 | E10 Settings L17472 SaveCommand；通知/缓存/兜底/转人工等不同命令 | 新读 `SaveAsync 0x06000fcc` IL250保存用户偏好、588通知设置、1012全局兜底；`ShopFallback.Save 0x06001012` IL220保存单店delay/AI兜底/文本；`ShopAiTransfer.Save 0x06000ffc` IL270保存关键词/模式/客服子账号，442保存订单备注配置 | 配置保存不证明平台转接或订单备注已经执行。定时兜底触发、取消、静默时段和与人工冲突仍F；真正转接/备注动作结果G |
| 帮助、联系、会员/算力/邀请 | UI/BAML资源与ViewModel存在；根任务本轮UI观察可佐证可达性 | 当前type索引存在ContactUs、AiPowerUsage、Recharge、InviteReward等；本报告未逐一解码全部命令体，也未访问这些服务 | UI存在只算UI证据；会员权益、扣费、兑换、返佣、客服接口均UNKNOWN/G。用户要求订阅商业系统最后再做，本审计不据此扩大实现范围 |

## 工作台与视觉：可提取参数和不可替代的验收

- 当前 `decoded/mainwindow.baml.json:L511/L518` 对应 BAML offset 1560/1570，默认 **1480×768 DIP**；offset 1581/1591 为最小 **960×600 DIP**。L1239 对应offset2795，侧栏宽 **280 DIP**。这是资源声明；启动时保存窗口状态、DPI缩放、可用屏幕、平台网页最小宽度会改变最终效果。
- E8有137个资源条目；E9有53个可解析BAML模块和20个颜色值。当前资源哈希 `OneDesk AI.g.resources = 2139f4a53fbd02f9a6759baba2483528259f26f86a9be5eb74379262f6a091b4`。图标资源名、尺寸、颜色和命令绑定可以精确列证；**BAML framing完成不等于所有known ID、自定义serializer、模板和字体继承已完整还原**。
- `views__controls__shopmanagecontrol.baml.json:L786–787` 为明确13字号属性；不能把该单一属性扩展为全软件统一字号。资源图标提取也不能证明全部状态图标、悬停/禁用/选中图案与像素渲染完全相同。
- UIA读到模块、行列和按钮不代表布局像素一致；截图工具超时或无同尺寸参考截图时，应保留视觉F。比较需要相同DPI、窗口尺寸、账号/店铺状态、平台页面和展开状态；当前没有这些条件下的全模块差分结果。
- 平台工作台的商品卡、工单、消息历史“已经显示”只证明该网页可访问，不能直接证明宿主识别、自动回答和业务动作已接通。外层空白、缩放和滚动问题亦需真实页面核验。

## 本轮新鲜方法体读取：可复核摘要

读取方法：读取当前DLL字节并校验E1哈希；读取E2中当前方法RVA/flags；调用REA包的 `readManagedPeLayout`、`methodBody`、`decodeInstructions`；用当前成员表解析call目标。没有 `Assembly.Load`、目标反射、目标进程注入或目标方法执行。仅输出摘要到工具结果，并将关键证据记入本报告。

| 当前 token / 状态机 | 已解码 / 截断 | IL 原始字节 SHA-256 | 要点 |
|---|---:|---|---|
| `0x06001157` FinishAsync | 250 / 0 | `8e45bf80367acc7fb7837d9f13d7ba278a766c0049cf5ca20008ee523da413e4` | IL464 `0x06001c93 SaveShopAiSettingAsync`；559 SetupCompleted；603Toast |
| `0x06001155` CopyConfigurationAsync | 351 / 0 | `23288b56db4a378282aed0f16d5c126f5e20145fc7f8833aa348b63d4b2b514c` | IL204 `GetShopAiSettingAsync`；459 `0x06001c96 SaveShopAiSettingsAsync` |
| `0x06000e15` ImportAsync | 739 / 0 | `eb60d86f9bac0bedd02e2da4f01d1adf5416e0111f0b62457a80b83f02e4fff3` | IL1980 `0x06001d2b ImportStrategiesAsync`，其前有文件选择和两处确认分支 |
| `0x06000e1b` ToggleEnabledAsync | 220 / 0 | `db3d917773cb0eda79bb7a0ab63f3b67fc11238e2950d168793162e0e4172b0b` | IL385 Revision；530 LoadData；中间匿名/混淆调用未全部命名，不能假装已恢复全部保存条件 |
| `0x06000bee` Learn | 570 / 0 | `67d8c809eb14ebfd6813235b2b01473c6500f1cb4d68b2e2f921cda31a5838d4` | IL710资格；1384资料编辑保存；1655 `0x06002538 StartLearnTaskAsync` |
| `0x06000be8` BatchLearn | 372 / 0 | `121a05bc5b0407a260b0e77d8381c111ef81f40d007f99279df64cf4c2995506` | IL205资格；546确认；881 `0x0600253a StartBatchLearnTaskAsync` |
| `0x06000dd0` EditAsync（质检） | 313 / 0 | `e07150b3d85486a642e77e54fe048bb154c1b4d2ed59a23129db1576e6da221c` | IL338 `0x06001c90 UpdateAiChatMessageContentAsync`；539 `0x06001cdf SaveReplyStrategyAsync` |
| `0x06000801` LoadDataAsync（概览） | 432 / 0 | `8aa6ba8a5a88e23803f43891c4ebe7120e2089523abeded06ac1ef09c1597192` | IL641 `0x06001ceb GetShopMessageStatsAsync`；900 `0x06001cb6 GetProductStatsAsync` |
| `0x06000fcc` SaveAsync（设置） | 458 / 0 | `3079bcb7861a591d29047d18140dd41f77ef5ad073084cdff044c5998d09dea5` | IL250用户偏好；588通知；1012 `0x060027e3 SaveGlobalFallbackSettingAsync` |
| `0x06000ffc` SaveAsync（转人工） | 216 / 0 | `153d46ef778b4b923a660961dd8a5845321da1b103ca677f12600e16c09e70c8` | IL270 `0x06001ca7 SaveShopAiTransferSettingAsync`；442 `0x06001cb1 SaveShopOrderRemarkSettingAsync` |
| `0x06001012` SaveAsync（兜底） | 138 / 0 | `1c6a0a30ea9d0ceb3c15cf5838c1c4ee55158200c94e6e700ee74f6eba635337` | IL220 `0x06001ca3 SaveShopFallbackSettingAsync` |

这些方法的主体读取有行为证据，但其下游DB事务和云服务并没有因为一个调用存在而得到完成证明。字面量日志中的“成功”也只表示程序有该分支，不代表该分支在本轮发生过。

## 完整对齐仍缺的参考侧运行证据

| 需要证明的场景 | 目前缺口 | 归类 |
|---|---|---|
| 新账号扫码、同店免扫码重开、多店隔离、重复登录、登录过期 | 相同环境下的前后账号/页状态与恢复结果；本轮未操作登录 | F/G |
| DY/PDD新文字、连续追问、后台客户、切店、全部历史待回 | 入站ID→候选→具体平台出站→买家到达的同一次链路；完整发现范围和排除原因 | F/G |
| 图片、商品卡、订单卡、售后卡 | 每种真实payload、归属、识别结果、无文字/失败分支、实际最终回复 | F/G |
| 人工正在打字/已回、平台机器人抢答、停止/开关变更 | 候选取消与零重复发送的同场景记录；不能由当前开关UI推断 | F |
| 刷新、断网、WebView崩溃、程序退出重进 | 同一未知发送的只读确认/不可重发、未发送任务恢复、人工暂停保持 | F/G |
| 规则/学习/质检/配置对下次回复的真实影响 | 保存前后同一问题的可解释变化；批量操作回滚、跨店隔离、模板兼容 | F，云学习结果G |
| 全页面视觉 | 同DPI/尺寸/状态的完整参考截图、字体继承与状态图标、默认/最小窗口 | F |
| 模型路由、会员、计费、返佣、外部订单动作 | 服务端接口规范或获授权的同场景真实结果，本地程序集不能回答 | G/UNKNOWN |

静态审计本身不需要用户再提供API密钥。未来若验收外部业务，需要明确的授权测试账号/环境、操作范围和结果凭证；在这些条件未提供前，继续保留UNKNOWN，不通过调用 OneDesk 私有云、读取运行凭据或真实买家发消息填补证据空白。

## 补充：工具的目标类型、未验证能力及服务边界

本轮实际验证的工具链是 **托管 PE / .NET metadata / CIL 静态读取，以及已有同哈希 WPF BAML 资源解码证据的核对**。新执行的是 REA 6.7.0 CLI 的托管类型读取，以及随包 PE/CIL reader 对目标字节的读取；没有通过 REA 动态调试目标程序。BAML 证据来自当前构建的既有提取与解析文件，本轮没有重新启动 WPF 或把 BAML 加载成可执行对象。`OneDesk AI.dll` 是 PE 并不等于其业务方法已做原生机器码反汇编；CIL 方法体读取不能替代原生代码、P/Invoke 实现或服务端程序分析。

下表“帮助声明”是本轮实际运行 `rea --help` 及四个相关子命令 `--help` 所得到的能力说明，**不是对目标执行这些命令后的成功记录**。没有安装或配置新的 provider，没有确认 GNU objdump、Rizin、GDB、Frida 等依赖在本机能完成相应分析。

| 目标 / 能力 | CLI 帮助实际列出的入口 | 本轮验证状态与边界 |
|---|---|---|
| 托管 PE / .NET | `inspect-managed-artifact`、`inspect-managed-members`、`inspect-managed-native-boundaries`、`project-managed-application-graph` | 仅 `inspect-managed-members` 及随包 PE/CIL reader 已用于当前 DLL；metadata.partial 仍保留。native-boundaries 等其他命令只是帮助可见，未据此证明 P/Invoke 下游实现 |
| 原生 PE / 机器码静态分析 | `inspect-binary-layout`、`inspect-with-objdump`、`instructions`、`decompile`、`inspect-native-instruction`、`resolve-native-call-targets` | `inspect-with-objdump --help` 明确支持 file_headers / section_headers / symbols / relocations / dwarf / disassemble / disassemble_all 操作；具体 PE/BFD 架构与外部工具/provider 支持没有实测。本轮没有对当前 DLL 运行原生反汇编或反编译，不能声称原生支持已验证 |
| 原生进程动态调试 / 插桩 | `debug-with-gdb`、`debug-with-rizin`、`instrument-with-frida`、`capture-process` | 顶级帮助列有相关入口，未接入/附加任何参考进程，未执行调试或插桩；平台、权限、工具可用性均未验证，不属于本轮结论来源 |
| JavaScript / Electron 静态重建 | `analyze-javascript-application`、`recover-javascript-sources`、`trace-javascript-semantics`、`inspect-electron-fuses` | 已读 `analyze-javascript-application --help`：输入是本地 ASAR 或已展开目录，包含完整性策略和分析资源上限；没有向它提供应用包或执行分析。当前 OneDesk 的 WPF/WebView2 证据不支持把产品改判为 Electron；从 .NET 字符串恢复平台 JS 也不是 Electron 包分析 |
| Node / Electron 动态观察 | `list-javascript-runtime-targets`、`observe-javascript-runtime`、`reconcile-javascript-runtime` | 已读 `observe-javascript-runtime --help`：需显式 literal-loopback Inspector endpoint 和对应 targetId，声明角色支持 node / electron-main / electron-preload / electron-renderer；帮助明确 Inspector 本身不能认证 Electron 角色。本轮没有请求 Inspector/CDP 端口或附加运行时，因此仅“帮助声明可用”，不是动态调试已验证 |
| Electron 场景操作 | `capture-electron-scenario`、`inspect-electron-page`、`list-electron-targets` | 已读 `capture-electron-scenario --help`，它接受场景 JSON 并运行可取消的自有 Electron 场景；本轮没有提供场景或操作参考程序。不把该功能等同于任意目标的被动只读调试 |
| 网页观察 / 动态场景 | `inspect-web-page`、`observe-web-execution`、`capture-browser-scenario`、`inspect-web-network-capture` | 仅顶级帮助确认入口存在；有的命令会操作页面、重置执行计数或临时改变优化状态。本轮未调用这些命令。平台脚本静态可读不等于本轮已经运行网页场景 |

**现场技术识别：WebView2 正在运行；独立本地服务仍为 UNKNOWN。** 根任务 `docs/parity/evidence/reference-processes.json:L2–4,L6–43,L46–47` 记录 2026-10-26 20:11:53（UTC+08）只读采样：OneDesk 主进程 PID 38144，7 个 `msedgewebview2.exe` 子/后代进程；该采样中这些 PID 未发现 TCP Listen，向端口请求数为0。这补充证明当时的实际 WebView2 运行，不证明不存在命名管道、COM、其他进程或短时监听的独立本地服务。当前 SQLite、WebView2、`Services` 命名空间及进程内服务类只能证明库依赖/代码组织，不能证明独立 HTTP 服务、daemon 或固定端口。反过来，浏览器子进程、调试端口或一个监听 socket 也不能单独证明它承担接待业务。本报告不请求这些端口，不依据类名、空监听列表或外部调用臆测本地架构。

**外部服务：客户端调用可见，服务端实现 UNKNOWN。** 当前 CIL 可见学习资格检查、学习任务启动、生成服务、会员/算力检查及结果处理等客户端边界；“调用存在”不证明服务确已部署、返回什么、使用哪个模型、怎样持久化、是否 Exactly-once 或与本地记录事务一致。商业数据、学习结果、模型路由、权限和真正的订单动作均保留 G/UNKNOWN，不能从客户端静态恢复结果宣布“全部功能已拆出”。
