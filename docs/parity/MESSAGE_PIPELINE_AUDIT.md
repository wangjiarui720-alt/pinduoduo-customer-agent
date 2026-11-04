# 消息链路专项审计：当前嵌入式接待与旧拼多多渠道

审计日期：2026-10-26。范围：浏览器、收消息、待回复扫描、调度/去重、模型、发送、回执、数据库与学习。工作树：`F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent`。

本轮只读取源文件、既有测试源码、既有测试日志和脱敏运行报告。未运行测试、未实例化业务服务、未读取客户正文或凭据、未操作平台、未修改业务代码或业务数据库。唯一新建文件为本文。行号是本轮工作树静态位置，不代表运行进程加载的版本。

## 结论

当前确实存在自动收发实现，也有脱敏运行报告中的抖音 `last_outcome=SENT`，但不能据此称“抖音＋拼多多多店完整自动化完成”。当前主路径是新的 `embedded_store` 链路；旧拼多多渠道里已有的 `MessageInbox`、完整消息合并、`ChatRecord`、学习和 `CustomerAgent` 工具调用，不会因共用一个项目或知识数据库而自动进入新路径。

本次直接读取的报告时间为 **2026-10-26T11:46:29.846094+00:00（北京时间19:46:29）**，PID 50952：两家抖音运行中，一家拼多多因 `DELIVERY_UNVERIFIED` 处于 `STOP_UNVERIFIED`。全店接待存在明确未闭环店铺。此前已写入的回执恢复/`ANSWER_PRESENT`、分页和图片相关补丁只能按源码与已有离线证据评估，不能称已部署或已真实验收。

证据等级：**S**＝本轮静态调用/字段证明；**T**＝已存在的离线测试源码或日志，不代表真实平台；**R**＝本轮读取的脱敏运行状态；**U**＝需要进一步实测，当前不能确认。

## 1. 实际启动入口与两套架构

默认入口可逐段追踪：

1. `app.py:86-92` 无显式工厂时转 `scripts.run_integrated_reception.main`。
2. `scripts/run_integrated_reception.py:63-69` 注入 `create_dual_store_reception_bundle`。
3. `ui/main_ui.py:363-367` 创建 `NativeReceptionUI(import_legacy=False, store_runtime_factory=...)`；旧 `AutoReplyUI` 在 `346-349` 隐藏且 `automatic_restore=False`。
4. `ui/reception_store_dual_factory.py:26-42` 建立一个复合 source：抖音 CDP 文本/二进制；拼多多 `OwnedNativeStoreSource`；共享 scheduler、controller、runtime；另挂抖音 pending scanner。
5. `ui/reception_fleet.py:113-119` 明确将拼多多接到 `PinduoduoFleetAdapter`（继承嵌入式店铺适配器）。`PddLegacyReceptionAdapter` 仍被构造供旧绑定回退/元数据/释放使用，但不再作为当前拼多多 fleet 执行适配器。
6. `ui/native_reception.py:499-524` 延迟调用 `fleet.start_on_launch()`。源码中存在“default-off”的旧注释，不能覆盖这一真实启动调用。

```mermaid
flowchart TD
    A[app / integrated launcher] --> B[NativeReceptionUI 与多店 fleet]
    B --> C1[抖音 owned CDP WS 文本/二进制]
    B --> C2[拼多多原生页 DOM / Vuex 监听及官方尾部核验]
    C1 --> D[StoreDispatchScheduler]
    C2 --> D
    P[抖音已加载会话待回复扫描] --> D
    D --> E[选客 / 当前账号与消息尾部复核]
    E --> F[ReceptionAutoReply 独立 SQLite 账本]
    F --> G[ReceptionReplyEngine / 现有知识库只读适配]
    G --> H[DeepSeek 或固定规则 → JVE 建议]
    H --> I[最终消息/草稿/身份复核]
    I --> J1[抖音页面自有 sendText]
    I --> J2[拼多多原生输入 Enter]
    J1 --> K[新官方出站 ID 核验]
    J2 --> L[官方 chat/list 独立历史核验]
    K --> M[SENT / SENT_UNVERIFIED / UI 状态]
    L --> M
    N[旧 PDD WebSocket / Titan 渠道] --> O[MessageInbox → debounce合并]
    O --> Q[旧CustomerAgent 或 StrictPddReplyHandler]
    Q --> R[旧SendMessage / Inbox状态 / ChatRecord]
```

**重要区分（S）：**图中旧渠道与新链路不是相互贯通的上下游。不能用旧渠道的单元测试、`MessageInbox` 行数或聊天学习页面存在，证明新链路已入库或正在学习。

## 2. 当前 embedded_store 端到端逐段证据

| 环节 | 抖音 | 拼多多 | 证据与界限 |
|---|---|---|---|
| 浏览器/账号 | 当前自有页面、商家/客服、page/connection epoch | 当前自有页面的 `window.global_mall_id` 与 `window.uid` | `core/reception_dom.py:35-52`；`ui/reception_store_runtime.py:31-48`。S：页面核验不等于已成功回复。 |
| 实时入口 | 自有 CDP 取得 WS 文本或二进制，文本严格解析、二进制解码后与当前 MST 消息身份关联 | DOM MutationObserver＋可见店铺会话节点重扫，再取 Vuex `chatList.lastMessage`；当前新增源码在出队前也独立核对官方历史尾部 | `ui/reception_store_cdp_transport.py:167,432-436`；`ui/reception_store_dual_source.py:101-190`；`core/reception_pinduoduo_native_ingress.js:78-105,145-159,209-247,320-345`。S/R：PDD不是当前CDP WS整店原始消息流。 |
| 历史待回复 | 从已加载 conversationMap 分页检查未关闭、非其他客服占用、稳定最新消息 | 已渲染列表中 `unTimeout/timeout` 行不纳入启动历史基线，后续poll可补接 | `ui/reception_pending.py:32-46,84-123,129-183`；`core/reception_pinduoduo_native_ingress.js:214-247`。S：只覆盖当前加载/渲染数据，未证明服务器所有历史待回复分页已遍历。 |
| 调度与去重 | 两平台共享官方身份去重、同店单票据、逐客轮转 | 同左 | `ui/reception_store_runtime.py:428-475,539-609`；`core/reception_store_dispatch.py:569-675`。S：`RUNNING`表示调度条件成立，不表示队列覆盖全量客户。 |
| 合并 | 队列只保留同客最新event；目标读取另提供原生文字历史 | 队列同样替换较早event，但PDD目标读取只给最后一条买家文字 | `core/reception_store_dispatch.py:642-663`；`ui/reception_store_production.py:229-242`；`ui/reception_auto_reply.py:751-759`。不是旧渠道将多句正文拼接的debounce。 |
| 模型上下文 | 最近最多12条同会话文字；源码新增图片OCR通道 | 当前文字snapshot只有一个incoming，故传入模型的history为空 | `core/reception_douyin_target.js:72-138`；`core/reception_pinduoduo_snapshot.js:117-144`；`ui/reception_auto_reply.py:751-778`。S，图片新补丁部署U。 |
| 知识库 | 读取原数据库中严格平台/店铺绑定或用户显式选择的共享知识来源 | 同左，可读取部分本店已处理人工回复参考 | `core/reception_reply_engine.py:63-128,239-255,471-502`。只读共享已实现；当前商品/订单自动关联未接通，详见问题表。 |
| DeepSeek/JVE | `AgentConfig`→`LLMClient`，模型生成后执行JVE建议 | 同左；固定规则命中可以不调用模型 | `core/reception_reply_engine.py:269-290,397-438,503-591`。`tools=[]/tool_choice='none'`；JVE超时/拒绝建议不否决发送。模型配置存在不等于外部服务此时可用。 |
| 发送 | 自有页面服务 `sendText(conversation_id,candidate,{})`，先消费nonce，不把Promise返回当回执 | 最终页面核验、原生Qt输入/Enter；不是借旧HTTP sender发送 | `ui/reception_auto_reply.py:44-75`；`core/reception_douyin_sdk_send.js:244-282`；`ui/reception_native_input.py`。S：不会因调用返回而自动确认送达。 |
| 平台确认 | 再读目标原生模型，要求同身份、同源、基线外唯一出站平台ID/正文 | `/plateau/chat/list`独立官方历史；请求关联、同店同客、源正文/出站正文/新ID/先后关系 | `core/reception_dom.py:495-528`；`core/reception_pinduoduo_confirmation.js:20-55`；`ui/reception_auto_reply.py:837-842`。PDD当前运行仍有unknown。 |
| UI/持久化 | 三列 `reception_messages` 账本和内存状态/草稿；源码新增PDD最小回执上下文表 | 同左 | `core/reception_auto_reply.py:176-220`；`ui/reception_auto_reply.py:352-353,979-1003`；`ui/native_reception.py:964-973,1189-1194`。当前主链未接 `MessageInbox/ChatRecord`。 |

### 发送状态必须保留的语义

- `reserve_send()` 在真实动作前将原消息标记 `SENT_UNVERIFIED`，防止进程中断造成重复发送（`core/reception_auto_reply.py:762-784`）。
- 只有同一reservation和平台确认ID可进入现有 `SENT`（`795-815`）；明确动作前撤销才是 `CANCELLED/NOT_SENT`。未知结果不能当作失败后直接重试。
- 当前源码新加入的无ACK历史恢复仅将 `SENT_UNVERIFIED` 原子提升为 **`ANSWER_PRESENT`**：表示“官方历史已存在相同答复”，不能归因于原自动发送，更不能计为新的自动发送。理由：同文人工回复也可能满足历史匹配。见 `core/reception_receipts.py:1-8,381-397,443-445`；`core/reception_auto_reply.py:218-220` 对该状态终态保护。这是**禁令前已写补丁**，本轮未执行任何恢复CAS，也未证明它已部署。

## 3. 旧拼多多链路究竟有什么

| 旧模块 | 有的实现 | 当前主链是否调用 |
|---|---|---|
| `Channel/pinduoduo/core/pdd_connection.py:12-29` 与 `pdd_message_handler.py:586` | 旧WebSocket连接/处理入口；Strict渠道另有Titan生命周期戳 | 当前embedded PDD不经此入口；fleet直接走原生页adapter。 |
| `pdd_message_handler.py:663-713` | `WebSocketSource.to_event`→`persist_message_event`/严格claim插入→重复包返回→`ChatRecordService.add_record` | 新store runtime/controller未调用这一分支。 |
| `pdd_message_handler.py:351-403,735-740` | 收集原消息ID，合并文字/卡片摘要，补近期商品卡，再debounce入队 | 新scheduler只有最新事件替换，不复用这一合并器。 |
| 普通 `CustomerAgent` | 商品ID会话缓存、刷新订单、会话管理、知识/人工回复参考、LLM工具循环；`Agent/CustomerAgent/custom/customer_agent.py:205-260,355-402`，`message_builder.py:134-178,263-266` | 新引擎仅复用配置/LLM/JVE/知识函数，不构造或执行此CustomerAgent。 |
| `StrictPddReplyHandler` | 通过Inbox保留原ID，严格发送/确认，成功后写ChatRecord；`core/reception_pdd_engine.py:83-103,218-254,930-961` | 当前fleet不走此handler。且其自身也在`373-379`把goods/history/policy设为空，不能把普通CustomerAgent全部能力归到Strict路径。 |
| 学习页 | `ChatRecord`问答对→批量导入知识；默认不自动学习 | `ui/chat_learning_ui.py:25,31,63,93-125`；新接待不写ChatRecord，故有学习UI不等于新接待持续学习。 |

数据库事实：`MessageInbox` 唯一键为 `(channel, shop_id, platform_message_id)`，有conversation、reply ID/status（`database/models.py:265-290`）；`ChatRecord`只有shop_key/customer/role/content，没有平台、平台消息ID或订单外键（`248-259`）。若未来桥接，不能按昵称/时间/内部ID推断平台商品或订单；也不能把多平台相同shop_key直接混写为可学习样本。

## 4. 本轮运行证据

来源：`runtime/reception_fleet_status.json`，上述19:46:29快照；只摘匿名状态，不抄客户内容。

| 店铺 | fleet | source | pending / outcome | 可以证明与不能证明 |
|---|---|---|---|---|
| shop-1 / douyin | RUNNING / BACKEND_READY | ACTIVE / CDP_DUAL_DELIVERY_READY；frame sequence 714 | read_count 288，candidate_count 0；last_outcome SENT | 该时刻接收调度运行且报告过SENT；不能证明全历史待回复已处理完。 |
| shop-2 / douyin | RUNNING / BACKEND_READY | ACTIVE / CDP_DUAL_DELIVERY_READY；frame sequence 1047 | read_count 287，queued_total 17，candidate_count 0；last_outcome SENT | queued_total是历史累计入队，不是已送达数；不能当作17条已回复。 |
| shop-3 / pinduoduo | STOP_UNVERIFIED / DELIVERY_UNVERIFIED；stop_unverified=true | READY / PREFLIGHT_READY | runtime PAUSED；in_flight=true；last_outcome PAUSED | 账号/页面可读与业务发送恢复是两回事；当前仍被不明发送保护阻断。 |

报告各层 `can_send:false` 是诊断对象不授予发送能力的设计：`ui/reception_store_runtime.py:645-649`固定该字段；不能单凭false推导“自动回复完全没实现”。反过来，`RUNNING`、`read_count>0`、`candidate_count=0`也都不是“所有买家已回复”的证明。PDD待回复由原生source管理，`SOURCE_MANAGED`无候选数代表不提供全量计数（`636-684`），不能伪装为已扫描0条。

## 5. 问题、根因、最小修复方向和验收条件

以下都是审计建议，**本轮不实施**。

| 优先级/编号 | 发现与根因 | 最小修复方向 | 验收条件 |
|---|---|---|---|
| **P0-01 回执未闭环导致整店停止** | R：PDD停在DELIVERY_UNVERIFIED。S：unknown发送保留票据并暂停scope，`ui/reception_store_production.py:333-341,376-378`；原确认依赖当前页/会话和20秒attempt寿命（confirmation.js:23-49），超过后UI停止等待（auto_reply.py:716-719,792-808）。当前源码已扩到PDD20秒、DY12秒，但运行版是否包含不能从文件推断。 | 在保留unknown禁止重发前提下，评审禁令前已写的最小上下文持久化＋独立官方历史只读恢复。无ACK只允许ANSWER_PRESENT，不能冒认原发送。先建立运行版本/补丁指纹。 | 同店同客＋精确原文/候选＋唯一新出站ID＋顺序核验；跨店/换号/换页/迟到回调拒绝；只有三列旧账本不得猜上下文；恢复不会重发或增加新发送计数；一个未知发送不会被普通重启洗掉。至少一次真实PDD延迟确认闭环后才称恢复完成。 |
| **P0-02 尚无全店待回复覆盖证明** | S：DY扫描当前已加载map；PDD扫描可见DOM会话列表。未证实隐藏、未加载、分页之外客户都已被枚举。当前只接受可核验文字；未知卡片/媒体不能按文字自动覆盖。R：READY/0只说明这次候选为0。 | 建立独立“平台待回复总量/已枚举/可回复/已答/不支持/待核验”的匿名覆盖报告，使用已验证原生待回复数据源及分页；不能把未知系统卡一律过滤。 | 300个以上已加载客户能扫到最后一条；列表外/切组/滚动/离线回补场景有明确覆盖或明确不支持；每条待回复最终有确认答复或可见的不可自动处理原因，不以READY0替代。 |
| **P1-01 新主链未接MessageInbox和ChatRecord** | S：main/dual factory→runtime→controller→core的实际调用没有Inbox/ChatRecord写入；独立账本只有hash/status/time。旧工作台仍查询Inbox，聊天学习依赖ChatRecord；`ui/customer_workspace.py:484-527,538-564,762-834`、`database/inbox_service.py:80-110`还限制PDD并排除`cdp_dom`。 | 先定义一个平台/店铺/买家/会话/源消息ID绑定的只写一次接待事件映射，在原去重边界之后记录；发送状态按真实回执更新。不能直接拿旧工作台统计充新主链统计。 | 两平台同ID冲突隔离、重连/重启重复包只记一次；pending/confirmed/unknown/answer_present分开；UI每条记录能定位对应接待生命周期，记录失败不会触发重复发送。 |
| **P1-02 PDD连发多句丢上下文** | S：scheduler只保留同客最新event，较早项SUPERSEDED（dispatch.py:642-663）；PDD snapshot只输出最后一条incoming（snapshot.js:117-144），controller排除该incoming后history恒空（auto_reply.py:751-759）。抖音可取原生有序文字历史，PDD不等价。 | 为PDD接入经同店同客核验的有序短历史/明确同轮消息集合，保留所有官方源ID及最新消息二次复核；不要直接把旧PDD未绑定context文本塞进新scope。 | 买家连发“这件厚吗”→“有黑色吗”时模型收到两句上下文；只发一次；人工抢答/新追问使旧候选失效；重播与多客交错不串会话。 |
| **P1-03 商品、订单知识关联缺口** | S：snapshot构造未传goods_id/knowledge_context/policy_context，默认空（auto_reply.py:761-778；core snapshot:57-60）。KB只有same-shop有效goods_id才查询ProductKnowledge（reply_engine.py:99-121）；新引擎tools=[]，没有调用订单工具。平台右侧商品/订单卡可见不等于模型获得事实。 | 复用原知识数据库，另做经过平台/店铺/买家/商品或订单ID绑定的只读上下文适配。共享知识源只共享通用知识，不假定跨平台goods ID相同。 | 同商品不同平台ID正确隔离；卡片→文字仍保留当前商品；订单事实有官方来源与新鲜度；缺失事实时询问，绝不承诺已退款/改址/发卡；真实模型输入中能审计到正确事实。 |
| **P1-04 学习与人工复核不是新链路闭环** | S：新UI每店仅内存保存最后一份草稿与状态（native_reception.py:964-973,1189-1194），未创建ManualReviewRecord；新引擎只读部分PDD已有handled人工参考（reply_engine.py:239-255），不产生新学习记录。ChatRecord没有platform维度；学习UI遇同shop_key多平台时拒绝选店（chat_learning_ui.py:210-219）。 | 定义带平台身份和原消息/答复ID的人工审核记录，明确人工确认后才进入学习；不要把每次AI输出自动标成可靠知识。复用现有KB导入能力。 | 两平台可追踪“待审核→人工确认→来源保留→知识生效”；重启草稿不丢；错误AI候选不会自己强化；关闭自动学习时绝无学习写入。 |
| **P1-05 长时间运行容量上限** | S：controller全局`_store_baselines`达到256即拒绝新target（store_production.py:205-214），正常COMPLETED不清该set（317-353），只在停用/重启scope等清（116-117,390-431）。DY目标有序历史>1000拒绝（target.js:72-73），SDK nonce达到2048拒绝（sdk_send.js:250-251）。这些是静态可达限制，本轮未证明实页已触发。 | 为不同状态设计有界回收：仅回收无在途任务且持久去重仍有效的旧基线；nonce去重不能被清理后重放；超限有明确状态。 | 不刷新页面连续服务257个以上独立会话、多店合计超过256、超过2048次调用时，仍能进展或给明确保护状态；旧消息/旧nonce仍不能重发，不能用强制重启当唯一恢复机制。 |
| **P1-06 状态语义与统计证据不足** | S/R：`last_outcome`是每店最后状态，不是每条完成记录；累计queued与扫描数不能作为成功率。回执新状态ANSWER_PRESENT也不能算新自动发送。现有首页Inbox统计与新账本不是同一母集。 | 保留运行/覆盖/生成/提交/送达/已存在答复/无法判断的分层状态，补运行版本、按源消息ID去重的匿名计数及未完成原因，不靠“全店运行中”文案代替闭环。 | 统计可用各层记录勾稽；成功数仅平台确认，unknown不混入，人工同文ANSWER_PRESENT不混入；报告能指出当前使用的源与版本。 |

## 6. 测试证据与边界

本轮**未执行任何测试**。只读到的已有证据：

- `temp/pdd-durable-receipts-answer-present-20261026.log`：禁令前离线 **50/50** 通过（5.100秒）；命令为 `.venv\Scripts\python.exe -X utf8 -m unittest tests.test_reception_receipts tests.test_reception_pdd_receipt_reconcile tests.test_reception_pdd_confirmation -q`。用临时SQLite、合成账号/历史、Node fetch fixture；不是生产恢复结果。
- `temp/pending-pagination-notice-targeted-20261026.log`：此前 **110/110** 通过（25.557秒）；无法用它覆盖此后全部工作树变化。
- `temp/pending-pagination-regression-20261026.log`：此前152项、5个失败断言，涉及旧测试对取消/草稿等可重试状态的预期与当前代码不一致。不能报告“全量测试通过”；需单独评审状态契约后决定修代码还是修测试，不可为转绿放宽unknown保护。
- `tests/test_reception_shared_knowledge.py:76-116,209-224` 对精确店铺/跨平台共享/无goods/只读SQL有测试；它们证明知识适配器可处理给定输入，不能证明浏览器已给出真实goods_id。
- `tests/test_reception_reply_engine.py:167-207,249-258,307-332` 覆盖DeepSeek→JVE建议顺序、知识失败、snapshot参数与规则；属于注入引擎测试，非真实模型/平台收发覆盖。
- `tests/test_reception_pinduoduo_confirmation.py:79-143` 有官方历史匹配、延迟、账号/客户变化、禁止DOM假确认；`tests/test_reception_receipts.py:159-216,283` 有持久账本、原子状态、重复ID/人工同文语义。当前组件所有最终变更的联合测试尚无完整新日志，不能沿用旧SENT语义测试计数冒称已通过ANSWER_PRESENT整合。

### 下一轮批准实施后的最小验收顺序

1. 先固定运行版本与匿名生命周期观测；检查当前PDD未知发送，用已拥有上下文只读确认，原记录绝不重发。
2. 双平台分别验证新文字、已加载待回复、隐藏/分页待回复、同客连发、人工抢答、重连/重启和多店交错。验收按每条官方源消息勾稽，不能只看一次问候成功。
3. 再接入Inbox/接待记录统一映射、PDD短历史与商品/订单事实；保留当前身份、回执、去重边界。
4. 最后验证人工审核到学习的闭环，以及长稳容量/连续运行；完成前不能宣称已达到全部功能1:1或“全店无需人工”的标准。

本报告不判断OneDesk私有实现是否与上述机制相同；未经目标软件运行证据或REA静态证据，不使用“一模一样”作为实现结论。
