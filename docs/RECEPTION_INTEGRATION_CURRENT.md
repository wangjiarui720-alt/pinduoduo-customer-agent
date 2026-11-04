# 多多智能客服整合进度与验收

## 未回复积压核对与选客重试修复（2026-10-25）

当前不能宣称全店自动回复已跑通或积压已清除。用户反馈“没有回复成功，还有很多待回复”后，直接读取现有两家抖音页面和持久化账本，没有要求买家再发测试消息。只读检查发现一页无符合当前最新买家文字条件的候选，另一页有三条：一条 DRAFT_REVIEW、一条 CANCELLED、一条账本未领取的图片占位消息。拼多多现有候选也被原准入/JVE 状态挡下。运行中、扫描次数和个别过去的送达确认都不能替代这些积压的实际发送结果。

修复了 scheduler 在未交给生成/发送控制器前选客超时，却将待回复消息永久记录为 CANCELLED 的问题。现在只允许重新取得超时之后的官方待回复证据，再建立新的选客请求；旧证明和迟到回调不能恢复旧请求。每个消息最多三次选客超时，随后保留 PENDING_FOCUS_RETRY_EXHAUSTED，避免不支持的尾部无限切换/重读，其他买家和新消息仍可排队。实时事件的原终态、持久化 CANCELLED/DRAFT_REVIEW、未知发送和已发送记录没有被重开。

进一步核对纠正了“未滚到底部”的初步判断：实际滚动距底部均小于 3px，但原读取器只覆盖文字气泡，模型尾部还包含平台提醒和买家图片，导致 rendered_tail_matches_model=false。图片候选没有被当成文字冒发；尚未完成图片接待、平台提醒与业务消息的完整区分，也未解决已取消候选和 JVE 留审候选的自动恢复。本轮未取得这些积压的新发送成功证据。

相关 8 模块 132 项测试通过，日志 `temp/onedesk-rea/pending-focus-retry-final-tests-20261025.log`；测试不调用真实平台/模型，不等于实店送达验收。原抖音 2 条、拼多多 83 条未知发送记录逐项保持，未改写为成功或补发。只读定位资料保存在 `unreplied-backlog-page-reasons-20261024.json`、`unreplied-backlog-page-reasons-after-20261025.json`、`pending-focus-tail-models-20261025.json`。包含原消息文字的 task-only 私有诊断不作为公开附件。

## 截图反馈：接待已停但顶部仍显示运行中（2026-10-24）

22:53新鲜状态确认 PID 14888 三店均已暂停：一家抖音重连启动阶段未建立基线后被记为 RECOVERY_CAUSE_REJECTED，另一家停止清理未确认；拼多多的旧 MWS 消息循环异常结束，随后虽然后台恢复可读，接待授权仍被连续性核验取消。此前22:46—22:48的运行快照与买家真实收件不能代替后续持续运行。本轮未放松身份、JVE、发送回执、停止清理条件，也没有重开旧未知发送记录。

本轮修复两个可复现问题。界面不再把单独 ready 当作正在接待，顶部以全店协调器的启用、就绪、暂停及恢复状态为准，显示具体阻断原因，旧成功提示不能盖过当前暂停；当前客户、页面和草稿保持不变。抖音重连在启动被接受后继续保持恢复状态，直到新来源基线 ready 才结束恢复；启动阶段再次失败时仍先等待原连接清理确认，再经原预检建立新来源，不将未完成的重连当成新的已运行周期。

新增基线反例在修复前明确失败。最终6模块149/149通过（含真实Qt界面状态、接待协调器、回执等待及两平台状态契约），日志 `temp/onedesk-rea/status-recovery-final-tests-20261024.log`；不是全仓库回归，不调用模型或平台。另保留早期界面80项和协调器109项结果，不与149累加。

任务诊断客户端 PID 21240 在23:05和23:07检查时三店运行，23:09通过原暂停入口确认两家抖音停止回调分别约46ms和31ms，原请求匹配、STOPPED且active=false，来源清理均确认。这是正常暂停的实测，不证明旧超时故障已消失。证据 `temp/onedesk-rea/reception-stop-callbacks-20261024.jsonl` 和 `status-truth-before-upgrade-20261024.json`。最终修复部署状态随后记录。

后续现场复查：PID 27872 的一家抖音在23:13正常清理后仍发生 BACKEND_ENABLE_FAILED，原协调器把一次重连启用异常直接取消为 RECOVERY_RETRY_FAILED。增加原已获准重连中的明确失败分支：原 fleet 已停下该次启用、状态 PAUSED、无未知停止时保留用户接待意图并退避；下一次仍必须通过原清理确认、同一归属和新预检。人工暂停、发送未知、清理失败、身份变化保持阻断。反例修复前失败；最终6模块151/151通过，原149项日志保留，最新日志 `temp/onedesk-rea/status-recovery-final-v2-tests-20261024.log`。新加例覆盖启用失败后等待清理、恢复成功，以及未知发送/失败清理/人工暂停不得重启。

任务诊断尚未再次捕获启用异常的具体类型，不能据此宣布其底层原因已经解决。数次实际停止回调均匹配原请求并返回STOPPED，最长观察约4.969秒、未超过8秒上限；没有放宽上限或接收过期回执。并行回归与客户端运行存在资源竞争可能，最后现场观察将不再并行跑测试；不将这一可能性当作已证明的故障根因。

最终部署与独立运行观察：PID 22256 可见客户端已加载最终修复，原“全部接待”入口启用三店。23:23:39第一份快照中一家抖音尚在预检；23:24:09至23:28:40的10份新鲜快照均为两家抖音、一家拼多多 RUNNING，待回复读取次数分别从1/2/4推进至19/20/22，未观察到再次暂停或重连。期间不再并行测试，原83条未知发送记录逐项指纹保留，客户端保持打开。证据 `temp/onedesk-rea/status-recovery-final-v2-live-20261024.json`。这是约4分半的离散运行检查；本轮未新增买家送达验收，也未在最终版触发真实超时重连，长期稳定性及此前未明异常根因仍未完成验证。

## 当前修复：拼多多已实际送达，修正客服标识导致的确认失败（2026-10-24）

用户本轮发送的实际测试文字为“你好，现在方便咨询吗”（无末尾问号）。原正式客户端于22:01:03收到该文字，经过真实 DeepSeek/JVE 和原发送器后取得官方出站消息 ID，随后因历史确认失败停店。用户已明确确认买家端收到新回复。独立只读查询还确认：同一个官方出站 ID 在该买家的平台历史中唯一存在，店铺、买家、方向、普通文字标志匹配，正文与原数据库唯一的本次 AI 回复逐字一致。这是本次真实自动回复成功的证据；初始只读监听器匹配的是带问号文字，因此它的 matched_count=0 不能解释成平台未收到消息。

失败原因已定位到确认器错误要求平台聊天 from.csid 等于登录 userinfo.username。真实记录的这两个值不同，cs_uid 也不等于 userinfo.id；不能把聊天标识直接当作登录账号别名。本版在原发送器的精确 ACK 校验后，绑定本次店铺、登录账号、买家、官方出站 ID 和原提交正文；独立历史确认按这个原始提交记录核对同一 ID、完整正文、店铺、买家、方向及普通文字标志。提交记录仍受原账户/运行绑定、截止时间和暂停检查约束；缺原 ACK、跨账号/买家/消息、正文不同、重复 ID 或机器人标志均不确认。没有绑定提交记录的旧调用继续保留原限制，不从历史响应或旧 Inbox 伪造原始 ACK。

本次旧消息的数据库状态保留为 SENT_UNVERIFIED，未用人工 SQL 改成成功、未补发，也未重开之前被 JVE 拒绝的待回复。实际送达证据保存在 `temp/onedesk-rea/pdd-auto-success-submission-history-20261024.json`，并有用户本轮买家收件确认。源码修复与重新部署正在本节后续记录；下方状态均属于各自检查时间，不能作为长期持续接待证明。

最终统一定向回归为 **12模块276/276**，每个模块独立进程、全部退出0，253个 Python/JS/CJS 文件在测试前后及再次核对时哈希一致；不是全仓库回归，没有测试调用真实平台或模型。新增11项覆盖原提交记录绑定、跨店/买家/消息拒绝、正文不一致、重复消息ID、原取消条件，以及正式 handler 连续两条回复独立确认。初次统一检查的两份旧模拟数据仅给简化 ACK，另一份独立历史正文与模拟发送正文不同；已补成完整匹配的模拟平台记录并保留原全部断言，首次失败记录另存，没有通过放松生产判断使其通过。日志和冻结结果在 `temp/onedesk-rea/pdd-submission-identity-final-20261024-tests.log`、`pdd-submission-identity-final-source-freeze-20261024.json`。

该修复已在 PID 14340 的可见客户端加载并恢复拼多多接待，83条历史未知发送记录指纹保留，未重发本次买家已收到的消息。两家抖音在随后重连时进入 CLEANUP_UNCONFIRMED，不能把这次启动称为三店持续运行。进一步复现了原 CDP/双通道消息源的停止重入：STOPPED 通知先于停止状态和清理请求登记，订阅者同步再次 stop 时会发出重复通知。新增4项回归在修复前有2项明确失败；修复后连同三种消息源共77项通过。现在先登记并发起唯一清理请求，再发布停止状态及原运行 token 的一次通知；重入不重发请求，同步清理 ACK 不被覆盖成 STOPPING，清理失败仍阻断重连。这是后续源码修复，最终统一回归与部署结果另记。

合并最终回归为 **22模块423/423**，每个模块独立进程且全部退出0；254个代码文件在测试前后及部署前再次核对哈希一致。覆盖拼多多原提交确认、两条连续回复、三种抖音消息源与传输、停止重入、来源退役和全店重连；不是全仓库回归，也没有真实平台或模型调用。证据 `temp/onedesk-rea/auto-reply-stability-final-20261024.json` 与对应 source-freeze、tests 日志。原窗口已退出，下面将记录合并版重新启动的实际状态。

合并版已部署到可见客户端 PID 14888，窗口1480×768，复用原三家店铺和登录，通过原“全部接待”入口启用。22:46:48和22:47:48两次新鲜状态均为两家抖音、一家拼多多 RUNNING；两家抖音来源 ACTIVE，拼多多后台认证与接收就绪、待回复扫描从3增至7次。拼多多原生页面未打开，因此页面身份字段为 unverified，不等于后台认证失败；旧唯一候选继续因准入不符被保留。原83条未知发送记录逐项指纹仍在，不改写状态、不补发。证据 `temp/onedesk-rea/auto-reply-stability-live-observation-20261024.json` 和 `auto-reply-stability-ledger-preservation-20261024.json`；启动清单 SHA256 为 `9b6dca92f80d383881bfadc2a5f979d6b69aba2584d95d9af2bc152645fe4d1b`。这是短时离散状态检查，尚未发生可用于实测新确认器的新回复，也未触发新的真实来源退役来实测重入修复；不能宣称长期稳定或所有待回复已发送。客户端保持开启。

## 当前修复：单个待回复会话不再拖停整店（2026-10-24）

用户提供多位客户等待18分钟至4小时的飞鸽截图后，实时健康报告确认当时三家店均已停止接待。两家抖音分别留有 FOCUS_START_REJECTED 和 FOCUS_RECHECK_REJECTED，后者的 ACCOUNT_UNVERIFIED 不能直接解释为真实账号变化：旧 focus._fail 会把读取超时等所有失败包装成全 False 账户证明。旧客户端19:44启动，也早于20:51的最终拼多多修复；本轮已用正常关闭快捷键退出该实例，没有强制结束进程或清理登录。

本版给选客失败增加不具备发送权的独立结果。读取自身的5秒预算耗尽时，当前候选仅等待调度器原有期限结束，不再造账户失败证明、不重新选客或延长期限；期间同一请求迟到的成功结果也不能重新准入。到原请求期限后，只清该请求及对应回调，继续其他客户。未交给生成/发送器的过期队列项也局部结束，不清空整店队列。当前完整、新鲜、同一客户的证明显示已被回复或已有更新时，只终结旧候选。

本地账户、页面、运行归属失效优先于超时处理；人工输入、账户未核验、结构不明的返回及发送结果未知仍保持原暂停。所有发送仍需完整新证明、DeepSeek、JVE 和原唯一发送器。核验调用可能同步触发 Qt 重入，因此返回后再次核对原 run/request 对象，旧回调不能抹掉新客户的选客状态。

本版定向回归为 **18模块333/333**，各模块独立进程且全部退出0，测试前后源码哈希一致；记录在 `temp/onedesk-rea/focus-candidate-verified-20261024-tests.log` 和对应 source-freeze.json。首轮332项仅旧纯AST诊断fixture漏新类型导入，失败材料保留；独立审查追加同步重入反例及修复后完成最终333项。此数字不与前版969项相加，没有真实平台或模型调用。旧客户端关闭前的固定状态和账本汇总保存在 `temp/onedesk-rea/pending-screenshot-live-before-20261024.json`；两条原未知发送记录保留。本轮没有要求买家再发测试消息。

现场部署：修复版正常客户端 PID 38856 已打开，窗口可见，尺寸 1480×768，复用原三家店和登录资料。按原“全部接待”入口启用后，21:33:57、21:36:34、21:39:10、21:42:38（北京时间）的四次状态快照均为两家抖音 RUNNING；这是约9分钟跨度的离散检查，不冒充全时段或长期稳定性证明。其中一家实际出现 READ / DEADLINE_EXPIRED，之后仍继续核对待回复并增加入队数，没有再次因该读取超时停整店。最终只读账本相对启动前新增6条 DRAFT_REVIEW、1条 CANCELLED，SENT 仍为4、SENT_UNVERIFIED 仍为2；原两条未知记录的指纹均保留。最近候选的 JVE 状态为售后 risk_intent，但不从最后一条判断推断六条草稿各自原因。本轮没有新增确认发送。现场证据为 `temp/onedesk-rea/focus-candidate-live-observation-20261024.json`，启动清单 SHA256 为 `37936a54f9dc517b0d5230e2f992487061ee0ad9bc0dae273562cb68829950a1`。

拼多多本轮仍被后台认证阻断，状态码为 PDD_AUTH_EXPIRED，日志仅见 TOKEN_UNAVAILABLE，不能据此断言所有凭据已确定过期。原生页面处于聊天路由但当前身份未核验，尚未取得本版拼多多真实接收或送达证明。已请用户通过原店铺工具完成正常登录认证；桌面点击工具返回 coordinate input geometry is unavailable，未清账号、复制 Cookie 或强行绕过认证。客户端保持打开，两家抖音继续接待。

后续登录恢复（2026-10-24 21:46—21:51）：用户完成拼多多聊天页登录后，实时身份已核验。通过原“全部接待”按钮恢复拼多多；该入口跳过已 requested 的两家抖音，没有重建它们的接待。PID 38856 保持不变，三店身份均 verified、AI/自动接待均开启，21:47及21:51两次检查均为3/3 RUNNING。拼多多待回复扫描累计18次，官方首列表含3项、其中1个文字候选；独立只读对照发现该候选的原 Inbox 已有同买家、同正文记录，reply_status=NULL、status=RECEIVED、有旧 last_error。该记录不符合“新记录或明确 PDD_BASELINE_V1”的准入条件，与现场 ELIGIBILITY_REJECTED 相符；未重开旧记录或重复发送，也未把该候选称为已完成回复。原后台认证阻断已解除，本轮仍没有新拼多多送达回执，不以 RUNNING 代替送达验收。证据 `temp/onedesk-rea/pdd-login-resumed-live-20261024.json`、`pdd-resumed-pending-eligibility-20261024.json`。本阶段无生产源码修改、无新增买家测试请求，客户端保持打开。

截图中的媒体会话仍有明确能力边界：当前抖音待回复发现只接受原生最新买家文字；最后一条是图片或订单卡时不会回溯早先文字自动发送，且不具备自动识图答复。候选计数是当前有界扫描结果，不等于飞鸽的全部未回复数；等待时间长本身不是拒绝理由。此项没有被本轮持续接待修复冒充为完成。

## 当前版本：拼多多待回复与原接待链合流（2026-10-24）

本节为当前源码状态，下方保留的各次现场和回归记录属于各自冻结版本。当前版本已把拼多多普通待回复分页读层连接到原 worker、原 consumer 和原 DeepSeek → JVE → 唯一发送器；不是新增第二套模型或发送进程。抖音仍使用原官方消息源和已有待回复准入。共用多多智能客服现有数据库、知识库和配置，没有清理已登录账号或重开历史审核记录。

拼多多在原来源就绪、账号和运行绑定有效时启动同 worker 的待回复轮询，无需等下一条 WebSocket 消息触发。先读普通未回复页，再核同买家最新官方消息和未回复状态；实时入站优先。生成前及 JVE 通过后重新核验待回复，发前仍检查来源、账号、代际、人工暂停和最新买家条件。读层的 proof 本身不构成发送许可。

待回复与实时消息使用 MessageInbox 的原唯一键竞争同一条记录，只有本轮新建的已知队列/基线标记可以晋级；旧 SENT、SENT_UNVERIFIED、GENERATING、DRAFT_REVIEW 和 CANCELLED 不重开。同批文本与商品卡保留完整接收新旧关系，但只为真正文本申请回复，避免把商品卡当问题。异步读取取消后仍等待实际 I/O 结束，不能用旧回调重新激活已停店铺。

正式拼多多工厂现在默认启用独立送达确认：提交前使用最新消息与未回复证明，提交后仅按本次 ticket、原账号和运行绑定核对官方 ACK 及独立历史查询。自身发出的消息回显或提交后新买家消息不会把已经提交的正确 ticket 误判失效。离线正式工厂连续两条回归均完成确认、释放发送占位，旧草稿和未知记录保持不变；尚未进行本版拼多多真实发送验收。

另在原 MWS/Titan 买家过滤前观察同店明确 mall_cs→user 的普通文字出站；同买家官方 ID 比候选更新时，只拦下尚未提交的候选，原因码 SELLER_OUTBOUND_NEWER。不会把 ACK、历史预载、旧连接或不明方向当新客服回复，也不会把机器人或其他客服排除。当前只覆盖已核契约的普通文字，未宣称所有多媒体或系统消息类型均有此保护。

界面和只读健康报告已区分“核对待回复”“候选未入队”“状态暂未核实”“已有较新客服消息”，读取中的 I/O 不显示为正在发送，也不把候选数当作待发送数。报告仅含固定状态和计数，不包含账号、客户、消息标识、正文或凭据。

本版统一冻结回归为 **54 模块 969/969**：每个模块独立进程，全部退出 0，250 个 Python/JS/CJS 文件在测试前后及最终核对时哈希一致。覆盖最后的正式工厂确认默认值、出站观察修复及待回复状态显示；不是全仓库回归，没有真实模型或平台调用。结果在 `temp/onedesk-rea/pdd-auto-reply-final-20261024-tests.log` 和对应 source-freeze.json。此前 53 模块 951 项属于最后发送修复前版本，另行保留，不与本版或下方旧计数累加。

独立并发复核沿当前原 consumer 的 max_concurrent=4、Strict handler 及临时 SQLite Gate 执行：4 位不同买家同时生成，发送和独立确认最多并行 1 条，4/4 VERIFIED、人工草稿 0、无未知出站。初始和生成后的两次在途等待会保留后续客户任务，不因全局发送占位终结其他客户；证据 `temp/onedesk-rea/pdd-multi-buyer-serial-20261024.json`。此实验同样没有访问真实平台。

该阶段历史部署边界：当时桌面控制返回用户物理 Escape 停止信号后，已停止桌面输入，未通过强制关窗或重复启动绕过停止。该阶段结束时源码尚未在新客户端重新启用；后续用户新一轮截图触发的修复与部署见本文首节。之前用户确认的抖音单次真实收件仍只属于之前版本；先前短时 3/3 RUNNING 不是当前版本送达证明。

REA 使用已安装工具和当前 OneDesk DLL、平台公开静态资源核对接入结构；没有执行恢复出的第三方脚本、调用 OneDesk 云服务或复制会员/充值系统。本版目标仍为两平台客服自动化，商业订阅后续处理。

## 持续接待与待回复的现场收尾（2026-10-24，历史冻结阶段）

第二次统一冻结回归完成：**50 模块 870/870、模块进程隔离、全部退出 0、前后源码哈希一致**。覆盖精确退役关联、拼多多同 worker 恢复/接收切点、原两平台后端、Fleet/Native/店铺生命周期、消息同步与去重，以及新的分页待答发现和 fresh-tail reader；不是全仓库回归，没有调用真实模型或平台。日志 `temp/onedesk-rea/reception-final-recovery-20261024-tests.log` 和对应 source-freeze.json。首轮868项有两份旧 fixture 漏新状态/使用旧tuple形状，失败材料另存；只补 fixture 保留原断言。独立复核另发现最终 is_current 可能同步推进水位，已在同一期限内再次精确核水位，新增负例后才完成本次870项。数字不与414/1151/166相加。

本次已冻结的抖音修复在原 proof 失败、活动 run 尚未被撤销时记录原因，并要求 observer 私有原 proof/context/lease token 及紧邻退役序号精确关联。拼多多新增的恢复只支持同一个原 worker/channel/handler/engine、持续有效的原 MWS 物理 socket 与认证 epoch、新的原生 Titan AUTH epoch 和清理/无在途/无未知条件；沿原 enable 建新接收切点，绝不 prepare 或重建 worker。入站凭据在 ACK await/semaphore 前绑定真实原 socket 与原 context cohort；握手预载、旧 socket、重投同ID的新context都不能给旧context补新凭据。人工暂停、AI关闭、删除、绑定或原 worker/MWS 改变撤回恢复意图；单条 JVE hold 不会被当作断连。独立审查未见新增错误放行，尚需新客户端现场观察。

拼多多待答读层为独立 `core/reception_pdd_pending.py` / `_pending_tail.py`，当前**尚未连接生成/发送队列**。发现按原生 page1..256、每页100读取，私有引用保留页号；只选择原始同店 user→mall_cs、同买家 user_info.uid、type0、有效官方ID及正 last_unreply_time 的文本，重复/提示或未知记录拒绝。Fresh V1 在同原账号与调用者真实 source/auth/generation/currenttoken/接收水位下依次 userinfo、待答页、MAX/null 最新首批11条、同页待答重核；按精确十进制官方ID比较，拒绝任何更大真实入站/出站、未知范围、重复、页面掉出、回包变化、水位变化和期限经过。它只证明这次有界最新首批观察，不声称完整历史/全店枚举；`can_auto_reply=False`。下一步仍须同一 worker/consumer 的持久赢家准入和发前 fresh 复核，不能把只读 proof 冒充真实新入站或第二个发送器。

持续观察追加：414 项修复版正常关闭 PID 40464 退出 0 后，PID 19316 用同一登录资料启动、原“全部接待”开启。打开拼多多原生页面后恢复接待的 727.838 秒内，6 个已保存样本均为 3/3 ready/RUNNING；一家抖音出现两次 ACCOUNT_CHECK_TIMEOUT 后重新核验恢复，账本无新增 SENT、两条未知发送均保留，证据 `temp/onedesk-rea/reception-stability-live-final-20261024.json`。这不是逐事件连续跟踪或新送达证明。继续到约十八分钟时抖音再次出现暂停，因此不能把前述短时观察扩大成长期完成，后续样本9保留在 live-observation.json。

原方法纯 AST 已复现活动退役记录的顺序缺口：poll 先因证明失效把 run.active 清为 false，随后 transport sync 才保存退役，导致 last_active_retire 仍为前一序号；sync 先执行则能正确保存当前活动原因。现场相隔的 observer 元数据不能代替同次关联证明。正在增加仅 RAM 的原 lease/context/proof 私有令牌关联，在相同原运行的失败位置提前冻结原因；不以最新一条红acted原因替代原证明，不增加 Fleet 恢复白名单。另有一次同 PID 的 retry_count 回零和新运行，缺按钮调用来源记录，不能称为本轮自动恢复。

拼多多后续暂停已确认与浏览器 identity=unverified 或单条 JVE 拒绝没有直接关联：PDD 本身不做该网页周期身份探测，独立 backend.inspect 依据原 MWS/Titan 认证和 socket。原 Strict channel 在消息源短暂非 ready 时禁用自身并换代；Fleet 随后撤 requested，原生连接回 ready 后只监控，不自动重启 PDD。该平台当前尚未接入抖音已有的 RAM 恢复意图，正在设计保留原账号/worker/auth、清理确认与未知发送守卫的独立恢复。

待答发现取得新的实连证据：当前原生 merchantApp/index 两份公开静态业务资源已下载并按 hash 记录，未执行脚本；其中确有普通 `POST /plateau/chat/unreply_conversations` 的 page/size 分页入口。沿原账号 BaseRequest、同一请求实例先普通 userinfo 核对 shop/user/username，再只读 page1,size100，实际返回4条 conversations 及 has_more。原始响应/ID/正文不落盘；固定安全结构在 `temp/onedesk-rea/pdd-owned-unreply-live-schema-20261024.json`，技术诊断在 `pdd-owned-unreply-live-schema-diagnostics-20261024.json`。原生 HTTP wrapper 明确优先看 exact success 标志；此次实际 success=true、error_code=1000000，但1000000不是独立成功许可，认证/风险码仍拒绝。现仍只观察，未生成、入队或发送这4条，待核真实方向、店铺归属和最新未答条件。

真实 API 观察复用原数据库的只读 SQLAlchemy 会话：绕过原构造器、禁止 create_all/迁移，SQLite mode=ro/query_only、只回滚、仅本地临时 DI 注册。相关 TEMP bootstrap 的7项测试验证原查询和代理可用、DML/DDL拒绝及WAL新提交可读；只读请求/固定技术投影另20项纯 fake 测试，无平台发送。这些不累计进414项修复版。

分页版正常客户端 PID 40464 通过原“全部接待”入口启用后，两家抖音各发现并进入队列一条当前已加载的待回复；各执行一次选客，完整 reader 检查均通过，后续各新增一份 DRAFT_REVIEW。这证明已有待回复能够进入生成审核链，未取得这两条的新发送证明。两份草稿的具体历史 JVE 判断未被旧版健康报告保存，不用计数推断拒绝原因。账本两条 SENT_UNVERIFIED 始终保留，未重开、补发或删除。随后两家抖音均因 SOURCE_NOT_READY 暂停，拼多多后端仍 RUNNING；不能把稍后的 observer NETWORK_OBSERVING 当作业务来源恢复。证据 `temp/onedesk-rea/pending-reception-live-observation-20261024.json`。

已修复两条确定的持续连接缺口。第一，二进制批次处理期间同一账户证明的原截止时间经过，在 lease、物理归属、文档及上下文均未改变时，原来统一记为 STALE_ACCOUNT_CHECK；现在只将纯期限经过准确记为现有 ACCOUNT_CHECK_TIMEOUT，丢弃余下过期帧，再走原重新核验。证明替换、归属变化、非法或倒退时钟仍拒绝。第二，原三次连接预算累计一生的打开次数；现在只在原 Network ACK、原截止时间内的真实普通客服工作区账户核验通过后清零连续失败预算。仅连上 socket、登录页或商家页不算成功，三次连续不健康连接仍停止。没有增加恢复白名单或延长原账户、消息和发送期限。

新增只读固定诊断，分别保留每轮消息来源的首个真实失败，以及 observer 在原比较位置的具体差异布尔值。停止、清理及后来恢复观察不能覆盖首失败；诊断不作为发送或自动恢复授权。健康报告另分别投影最新结果码和已有草稿的 JVE 固定分数/拒绝码，避免只见“已生成”而找不到未发送原因。所有新字段不包含账户/客户/消息标识、正文、URL 或凭据，读取不调用页面或模型。未知投影类型先检查精确类型，不执行其比较方法。

REA 当前构建的静态结果已进一步与拼多多真实原生页面核对。只读 V8 闭包诊断在同一自有 PID、监听端口、默认 root frame、文档 epoch 下取得 Vue2 缓存值，不调用应用 getter；已验证 state.userInfo 对象与当前已加载 chatList 数组 87 项，currentUserInfo 缓存为 null，已知待答列表和尾部完备字段未出现。169 条只读 CDP 命令前后归属、原描述符和闭包值稳定。结果仍明确 SCHEMA_ONLY / pending UNKNOWN / tail_verified false / can_auto_reply false，不能据此把 87 条会话全当作待答。证据 `temp/onedesk-rea/pdd-vue-minified-scope-live-schema-extended-budget-20261024.json`。没有执行恢复的 OneDesk 平台脚本或请求 OneDesk 云服务。

本次修复最终同一次统一回归为 **29 模块 414/414，模块进程隔离，全部退出 0，测试前后源码哈希一致**。不是全仓库回归，没有真实模型或平台调用；日志 `temp/onedesk-rea/reception-stability-final-20261024-tests.log` 和对应 source-freeze.json。首轮一个旧 scope 测试仍要求通用拒绝码，26 个子场景实际均被现有精确拒绝码挡住；仅按原场景收紧到精确断言，生产守卫未改，首轮失败另存保留。414 项不与基础 1151 或分页 166 相加。新客户端持续观察正在完成；以下各节数字属于各自的旧冻结版本。

## 待回复接入（2026-10-24，本轮验收中）

用户本轮明确要求“包含待回复”，因此增加当前官方仍未答会话的独立准入。旧的实时帧接入仍仅处理登记切点后的投递，不能把缓存首见或旧消息改名为新帧。新 `core/reception_douyin_pending.js` 只读取官方当前模型：同账号和文档、原生会话映射、已缓存且干净的 lastMessage 计算结果、唯一官方 serverId/clientId 及真实消息对象、买家文本方向、非伪消息和明确会话归属。一个安全命名空间可真正缺失，实际存在的安全命名空间必须为 own data 且精确匹配，访问器、undefined 或冲突均拒绝；读取后重核原引用和描述符。不执行应用 getter、选客或发送动作，不把它声称为消息新到达或全店完整枚举。

现场只读已在正常客户端 PID 34396 核验账号和文档：当前已加载 22 组会话、22 个物化模型，其中 12 个开放会话有干净 lastMessage 缓存，1 个买家文本候选通过唯一官方消息匹配。该候选确实只有 security_biz_conversation_id，另一项为真正缺失；证据 `temp/onedesk-rea/pending-real-page-shapes-20261024.json` 仅含计数和布尔值。这只证明候选发现，尚未证明已选客、生成或送达。该只读客户端自动回复关闭，已通过正常窗口关闭退出 0。

`PendingReplyScanner` 仅在本轮显式开启且原来源就绪的店铺运行，每店最多每 15 秒读取一次、最多 32 个候选，原实时队列和在途任务优先，读取有 5 秒期限。回调前后按同一 scope/generation/run token/物理页面复核；暂停、换账号、刷新、重建或退出不能被旧回调重新激活。候选经独立 `observe_pending` 进入同一调度器，仍须原 focus 和完整 reader 再证明最新买家未回复、空输入框、无附件及同一客户，之后才走原 DeepSeek、JVE、唯一发送器和官方出站确认。已变更候选局部跳过，不把一般不再待答误作整店故障。

持久账本只为这条显式待回复路径新增原子首次 claim 或 BASELINE→GENERATING；两个 SQLite 连接竞争只能成功一个。SENT、SENT_UNVERIFIED、GENERATING、PREPARED、DRAFT_REVIEW、CANCELLED 等既有记录均不重开、不清账。新入口有独立合同和快照授权，原 V1–V6 实时消息不能冒用；没有第二个模型或发送器。UI 显示实际待回复候选数及排队数，来源无法核验时明确提示。

拼多多新增 `core/reception_pdd_backlog.py` 是只读普通 chat/list 适配器，不是自动补答器。当前仍缺官方“仍待回复”列表和最新尾部顺序/完备契约，本地 Inbox 状态不够；结果明确 pending=UNKNOWN、tail_verified=False、can_auto_reply=False。本机 REA 6.7 已对当前 bcbf 构建的 PDD 80 个方法与解析器相关 54 个方法做新的静态检查，证据在 `temp/onedesk-rea/pdd-backlog-rea-20261024/`，未运行 DLL、平台脚本或 OneDesk 云服务。

随后仅使用当前构建元数据、CIL 和有限白名单运算，静态恢复 1,762,184 字节新池并验证全部 8,671 条记录；独立对照当前 mix 的 256 个输入，入口 null/non-null 两路径得到相同池 SHA，未套用旧构建池。已恢复两个 PDD getter 的约 50KB 字面量：实际上为 API 出站桥，ApiProbe 只多调用 probeJson，不能凭 getter 名称当作已恢复实时接收和待答列表。脚本 pending 均为出站 Promise；unReplyTs 唯一用途是本地发送后写 0，不能当作严格官方待答谓词。它通过编辑器 DOM 祖先的 Vue `$store.state.currentUserInfo` 读取 `userInfo.uid` 和 `messageList`，但没有给出账号绑定、列表顺序、加载完成或尾部分页合同。本地补写 lastMessage/messageList 和 is_history=false 也不是独立平台送达证明。详见 `pool-reconstruction-result.json`、两份 `*.recovered.static.js` 和 `CURRENT_PDD_SCRIPT_FIELDS.md`，静态分析没有执行恢复脚本。

本轮扩展回归的首轮完成 69 模块、1151 项，其中一个旧 Native UI 测试仍期望草稿窗仅有两个编辑器，实际已存在独立 JVE 判断区；生产代码未因该失败改动。测试改为按三个具名只读编辑区分别验证本店问题、草稿及 JVE 判断，原跨店/手工 JVE 保留断言不变，该模块 48/48 复测通过。随后完整重新运行，基础待回复版本 **69 模块 1151/1151 全部通过、模块进程隔离、全部退出 0、运行前后源码哈希一致**；没有调用真实模型或平台，非全仓库回归。日志 `temp/onedesk-rea/pending-reception-final-20261024-tests.log` 及对应 source-freeze.json。原失败和第一次因真实命名空间差异中止的部分回归均已另存，没有当作通过。

复核另发现固定每次前 32 个候选的轮转缺口，以及 READ 混入致命诊断码的严格合同缺口。补丁已引入独立当前运行游标，每批至多检查 32 个会话，到尾后归零；空候选、全部重复或受阻的页面也推进，后续页不被前面的持久草稿饿住。新运行/代际、暂停或退出清游标，旧回调不能推进新游标。READ 只允许正常的 PENDING_LATEST_UNVERIFIED 提示，账户、缓存、状态变化或预算失败即使混成 READ 也整批拒绝。没有把分页完成当作全店完整历史证明。

补丁后同一次 **11 模块 166/166 通过、模块进程隔离、全部退出 0、运行前后源码哈希一致**，覆盖 reader、scanner、独立负测试、runtime、factory、Native UI、状态报告和原 pending core/ledger/production。日志 `temp/onedesk-rea/pending-pagination-final-20261024-tests.log` 及对应 source-freeze.json；不是全仓库回归，也无真实平台/模型调用。基础 69 模块 1151 项及本次 166 项保留为两个版本的结果，不相加或冒充补丁后的大批结果。真实待回复发送及部署验收仍待收尾。

## 实际自动回复与持续接待修复（2026-10-24，当前阶段）

本轮“馨之蔓”新问候已取得 owned CDP 的真实 opcode2 帧，固定 primary `8/6/500/5` 四层均匹配；本店新候选、官方关联和原选客各 1 次，选客后全部 reader 检查通过，后续官方页面读到新出站，用户已从买家端确认收到新的客服回复。该次平台确认流程被全店协调提前暂停，原 `SENT_UNVERIFIED` 记录保留，不重放、不清账。证据 `temp/onedesk-rea/cdp-dual-first-actual-reply-20261024.json`；原始帧只在本机私有诊断目录，公开记录只有格式、数量和布尔值。

已确认的状态错误：`has_unverified_dispatch()` 同时包含终态未知和正常 `_sends.committed` 等待。旧 fleet 每 500ms 将后者也视为 `DELIVERY_UNVERIFIED`，撤销原发送与确认。现在新增独立 `dispatch_pending()`，仅认本次 reservation、同 pending/context、原 JS/确认期限内且没有终态未知的实际等待；普通 reconcile 保留原 owner 等待回执。回调本身也复核原截止时间，防止迟到 send 回调先于 Qt timer 到达时重新开启确认窗口；迟到 confirm 不覆写终态。原未知函数、手工暂停、身份检查和删除/退出阻断不变，没有第二个发送器或重试。UI 区分“等待平台回执”和“结果待核验”，不把 pending 写成已送达。

抖音临时断连恢复仅保留本轮显式开启的 RAM 意图与代际，固定账号、profile、页面和 epoch；仅五类确定临时退役原因可重核，先确认双来源清理及 controller 全部停止、无未知和在途，再通过原 prepare/inspect/enable 创建新 run/cut。每个可能同步回调的 proof、metadata、偏好写入和 enable 前后复核原意图，避免暂停后多开准备或收编变化后的绑定。手工编辑、范围暂停、重新登录、AI 关闭、账号变化、删除及退出先撤意图；同店备用账号不能抢占。拼多多保持原接待后端，本次未增加自动重建。

第一版现场观察到 shop-2 的 `ACCOUNT_CHECK_TIMEOUT` 后真实自动重新核验，retry_count=1 并回到 ACTIVE/RUNNING；shop-3 的 `STALE_ACCOUNT_CHECK` 则按未知原因拒绝恢复，两家运行、一家暂停。证据 `temp/onedesk-rea/reception-continuity-first-live-recovery-20261024.json`。进一步只读定位发现，同一核验请求、同一上下文和同一物理归属的纯超时被混入 stale。现仅将这类超时精确归为原 `ACCOUNT_CHECK_TIMEOUT`；每次同步读取后重核 token/pending，旧回调、连接或归属变化仍为 stale，超时后不读取旧认证结果或交付旧帧。未增加恢复白名单、延长期限或改变首次 30 秒等待；最新修订的部署观察见下段。

最终源码冻结回归为 **58 模块 966/966，模块进程隔离，全部退出 0**，源码在测试前后保持一致。日志 `temp/onedesk-rea/reception-continuity-final-20261024-tests.log`，逐模块结果及源码证明 `reception-continuity-final-20261024-source-freeze.json`。不是全仓库回归，没有真实模型或平台调用。第一次合并运行的 24 个错误均为 Native 纯 AST fixture 缺新依赖，补真实 helper 后 34/34；随后合并 Qt 进程在 source fixture 新建 QTimer 时原生 access violation，日志已保存，未当作通过。最终逐模块隔离全部通过，不据此宣称已确定 native 崩溃根因。修订前 49 模块 855/855 已另存 `reception-continuity-before-account-expiry-20261024-tests.log` 及对应源码证明，不与最终测试相加。

新版已按原关闭、启动及“全部接待”入口部署：旧 PID 29460 正常退出 0，新 PID 7304 的窗口可见且 1480×768。2026-10-24 01:38:22 至 01:40:55（北京时间）三次新鲜状态采样跨度约 153 秒，两家抖音和一家拼多多均 enabled/ready/RUNNING，两个抖音 runtime 均 BASELINE_READY。最新修订采样内 retry_count 均为 0，没有宣称在该版本再次实测重连。原两条 SENT_UNVERIFIED 的不透明键和值状态均仍保留，不补发；没有再要求用户发测试消息。证据 `temp/onedesk-rea/reception-account-expiry-live-observation-20261024.json`。本机任务观察器的 last_control 后来保留 CONTROL_OR_STATUS_UNAVAILABLE，未将该标记当作送达或失败证明；采样使用新鲜的原状态报告，记录了该标记原值。

本次已确认买家实收，但修后没有新增发送，不能宣称已重新完成官方回执验收；所有账号、拼多多新消息、长时间连续接待和 OneDesk 全部功能仍未完成全部验收。客户端保持打开并启用全店接待。

## 双格式接收与首客选入（2026-10-24，前阶段封存）

针对“页面有问候，但没有进入回复队列”的真实结果，补齐已确定的协议覆盖缺口：新 V6 独立合同同时接原 owned observer 的 opcode1 文本和 opcode2 二进制，保持单一 page/profile、lease、接收序号、注册切点、待处理池、官方消息 ID 去重和原接收起 8 秒期限。文本复用严格 Pigeon normalizer，并以 wire 官方 serverId 在当前 MST 唯一关联；二进制仍经原 decoder，以 client ID 独立关联官方 serverId。两种事件明确区分来源和互斥 proof，不将文本重标成 binary，也不由缓存首见制造入站。原 V4/V5 默认合同及 builder 保留。默认启动入口现使用 `create_dual_store_reception_bundle`；原数据库、DeepSeek、JVE、完整选客后 reader 和唯一平台发送链继续复用。

首客准入使用真实 shop-2 空工作区证据：两个 canonical buyer/service scalar 的 own data storedValue 精确 undefined，账号、初始化、document epoch、5 秒 lease 和所有对象描述符稳定；`#workspace-chat` 唯一可见、含唯一固定占位且无编辑器，另要求全局无聊天 textarea/contenteditable、文件和可见模态、无活动编辑器。平台搜索和订单筛选位于聊天区域之外，不能把这些 inactive input 误判为聊天草稿；未读取其值。目标会话亦支持已证明的 current ObjectNode children，三官方标识与 descriptor 必须前后稳定，不调用 getter 或物化方法。这个独立 proof 只准许原三参选客动作一次，不修改 snapshot/composer 标志；选中后仍需原完整身份、位置、草稿、未回复和发送检查。证据：`empty-workspaces-20261023-current.json`、`empty-placeholder-container-20261023.json`、`empty-editor-schema-20261023.json`。

最终同一次 **45 模块 790/790（171.202 秒，退出 0）**，源码哈希在运行前后一致，日志 `temp/onedesk-rea/cdp-dual-final-20261023-tests.log`、源码稳定性 `cdp-dual-final-20261023-source-freeze.json`。包含新旧来源、真实 observer/core 的 fake socket 交接、两格式互斥、跨格式官方 ID 去重、共同容量与期限、迟到回调、默认启动、原 controller、首客/已选客和 UI/关闭。不是全仓库回归，没有真实模型或平台发送。早先 source 批 70 项中的 factory 失败来自构造失败 mock 在首次导入时污染类身份；测试预先加载真实 FocusAdapter 后两版 factory 8/8，最终统一运行也通过，未因此修改生产守卫。

现场旧 PID 34520 由最初 3/3 运行变为两抖音 `SOURCE_NOT_READY` 暂停、PDD 仍运行；后续 source 再就绪不代表 runtime 已恢复。该次具体首因没有足够留存，不归因于取证工具或新格式。旧窗口已正常关闭退出 0，V6 PID 35496 已复用登录运行，实际窗口可见且 1480×768，最初 3/3 运行并建立基线。后续 shop-2 暂停，shop-1 PDD 与 shop-3 抖音仍运行。新固定 ownership 记录确定 shop-2 是 observer context 先消失、manager 再撤销 active source，未进入 epoch/身份对象比较；原始 context 退役原因已被后续 `NETWORK_OBSERVING` 覆盖，不能把 sticky `LOCAL_STATE_CHANGED` 当作首因。证据 `temp/onedesk-rea/cdp-dual-initial-live-20261024.json`。

当前共享 decoder 的 `SCHEMA_PATH_NOT_FOUND` 与候选层 `METADATA_UNVERIFIED` 是同一批帧的两层拒绝计数，不是两批失败，也未证明这些帧就是买家问候。旧 v34/v36 的 primary 路径曾真实产生候选和送达；不能据普通通知解析失败就开放递归启发式或把 MST 缓存新增当作入站。用户已确认前次问候发至 shop-3（馨之蔓）；该消息在旧版本被纳入历史基线，不重放。**本次 V6 新消息真实生成和送达仍待核验**。不能把旧 v34 单条送达、3/3 就绪或本次离线测试扩大成持续双平台全店完成。

## 实际未回复截图的断点修复（2026-10-23，当前阶段）

用户提供飞鸽客户等待 27 分钟的截图后，重新只读核验运行状态：一店抖音已因 `FOCUS_RECHECK_REJECTED` 暂停，另一店仍 ARMED；拼多多收到 2 条入站并生成候选，但 `jev_rejected`，原数据库保留 1 份待人工草稿。前一阶段的 3/3 就绪是其封存时状态，不能扩大为持续三店自动送达。

原页面 V5 actor 的只读计数证实：暂停抖音店新增关联 1 条官方消息、原选客动作执行 1 次；另一抖音店新增关联 0。暂停店的原 reader 同次读取账号、消息尾部、空输入框和附件均有效，但唯一 scroller 的 `clientHeight=0`，位置核验失败；随后只读几何已恢复为正高度。外层 viewport 本身高度正常，不能把它归因成整个后台浏览器为零高，也不能改用有利滚动节点或放宽位置守卫。证据：`temp/onedesk-rea/reply-gap-20261023-before-fix-page-metadata.json`、`reply-gap-20261023-scroller-geometries.json`。截图对应的当前会话后来已有官方出站，而本软件 actor 关联数为 0，不把既有出站认作本软件 AI 回复。

本轮最小功能修复让选客后仍未稳定的位置在原期限内只读重核；只有最新仍是买家入站、原身份及人工输入守卫全过时等待，不重复选客、不自动滚动、不延长期限，也不补发历史消息。另保留焦点复核的原始拒绝码，扩充隐私过滤后的帧/解码/关联计数和 focus 布尔检查；PDD 将 JVE 拦截明确显示为“草稿待人工”，不把监听运行显示成回复成功。

本机 Qt 6.9 的本地 HTML 四组实验进一步证实隐藏页可停滞 rAF 测量，即使外层 viewport 正常；仅切 Active 无效，page.setVisible 只恢复一次，StackAll 可保持真实布局和测量。实验使用两个 off-the-record 本地页、外部请求 0、exit 0，属于机制验证，不替代平台验收。接待页因此使用原 Qt StackAll：背景店铺正常显示在当前页下层，当前店保持最前；新增背景页面重新抬高当前页，空页使用不透明背景。真实 Qt fake 控件验证前后选中店、草稿、页面对象和尺寸保持，非 DOM 几何伪造。实验：`temp/onedesk-rea/background-layout-20261023/summary.md`。

StackAll 的非当前页面仍可能接受键盘焦点，现增加专用页栈保护：Tab/ShiftTab 沿原 Qt 焦点链跳过被覆盖页面，后台程序焦点恢复到当前页或外层合法控件；包含动态 WebEngine focus proxy，不改原 focusPolicy、enabled、visible，也不接管当前 WebEngine 内部 Tab。真实 Qt 控件先复现，再验证 12 项通过；后台输入框获焦后键入字符仍留在当前编辑器，空态按钮也不能被误触。

补齐 decoder 固定拒绝码之后，最新同一次针对性回归 **35 模块 675/675（106.300 秒，退出 0）**，Python/JS/CJS 文件测试前后哈希一致；覆盖位置等待、人工介入和超时、首因保留、PDD 状态提示、隐私计数、后台布局/前景遮挡、非当前页键盘保护及 decoder 隐私投影。日志 `temp/onedesk-rea/reply-gap-decoder-final-20261023-tests.log`。此前 671 项和 659 项分别属于补诊断、补键盘保护前的版本，日志保留，不相加。不是全仓库回归，没有平台或模型调用。

布局修复版 PID 18704 已现场显示 3/3 enabled、ready、RUNNING，窗口可见且 1480×768，两个抖音页面均 document visible；原正高度 scroller 和位置守卫有效。用户确认新问候发送至 shop-3（馨之蔓）；起初当前完整缓存未见该文字，后续只读扫描见 2 条匹配买家入站、双会话字段和官方 serverId 有效，均未进入 actor known。监听二进制帧仍在增加，但该阶段 candidate/join/生成/本软件送达均为 0，不能把页面既有出站算成本软件回复，也不将缓存首见改造成新入站或补发资格。证据 `temp/onedesk-rea/reply-gap-fixed-live-before-decoder-20261023.json`。

另确认默认唯一 V5 source 的 `accept_frame` 直接返回 False，导致 observer 已解析的 opcode1 文本帧不进入业务队列；OneDesk 静态证据同时有 opcode1/2 两条解析分支。这是明确的代码覆盖缺口，但本次测试的实时 opcode 尚未取得，不能仅由缓存变化或 binary unknown 认定原因。只读 reporter 新增已有 decoder 固定诊断，任务启动器补原 owned observer 的文本观测计数；不导出消息内容、ID、错误或凭据。独立 V6 双格式来源开始开发，旧 V4/V5 不重标；通过完整回归和平台验收之前不称全店自动化完成。以下为前阶段封存结果。

## 新账号登录后的接待整合（2026-10-23，前阶段封存）

用户完成新入口登录后，当前登记为 3 个独立店铺会话：抖音 2、拼多多 1，保存身份均已核验。两家抖音的店铺和客服标识互不相同；拼多多通过原正常身份接口同步到原数据库。此前旧账号清理已经完成，本阶段没有再次清除账号、绑定、登录资料、知识库或 AI 配置。

主程序 `app.py` 现在默认复用统一启动入口，在加载 Qt、页面和服务之前准备既有二进制监听及多店工厂，避免从不同入口启动时漏接全店调度。左侧直接提供“检查店铺”“全部接待”“全部暂停”；检查只建立和核对消息源，不启用回复，也不把保存的登录标志当作当前可用。每店显示检查、准备、运行和待核验结果，未知发送优先展示。PDD 关闭逐店请求停止，等待自有 worker 退出后清理，不同步阻塞每店 5 秒，也不停止外来替换 worker。

抖音默认名称可在原账号核验成功后，通过本店原页面的正常 `currentuser` 接口取得正式名称；要求官方 ShopId、ToutiaoId 与当前页面和保存绑定精确一致。现场两店各一次只读请求均成功，并证明 SubToutiaoId 属于不同标识，未把它作为客服身份替代。只替换系统生成的默认名，保留人工备注；异步回调在切页、删除和退出时失效。诊断文件仅记录固定 schema、数量和匹配布尔值。

拼多多已现场核对普通买家会话的正常发送与独立历史读取契约。发送成功响应必须同时包含本次 request_id 和官方 msg_id；独立 `/plateau/chat/list` 必须匹配查询 request_id，以及该消息的店铺、官方登录账号 `from.csid`、买家、方向和消息类型。Titan 推送 ACK 和 SDK 本地消息缓存不作为发送确认；`from.uid` 在此路径是店铺维度，不等于数据库客服 ID。新增路径只发送一次，禁止隐式重试、重定向和自动刷新后重发；无回执或身份不符继续保留未知状态。

PDD 严格 worker 的关闭证明包含 asyncio task 清理、默认 executor 排空和 loop.close 完成。取消 asyncio.to_thread 的 await 不代表 HTTP 已停止；等待发生在账号 worker 内，Qt 主线程继续 150ms 重试。只有显式 cleanup 完成且自有 worker 已退出、manager 释放后才确认清理；失败保留 CLEANUP_UNCONFIRMED，不关闭对应登录资料。纯 fake executor 测试只用 threading.Event 模拟阻塞 I/O，没有验证真实平台网络退出耗时；未知发送的 Inbox 事实始终保留。

最终同一次针对性回归 **27 模块 475/475（47.077 秒，退出 0）** 通过，182 个 Python/JS/CJS 文件在测试前后哈希一致；不是全仓库回归，没有真实平台或模型调用。日志 `temp/onedesk-rea/logged-store-final-20261023-tests.log`，源码稳定性证据 `logged-store-final-20261023-source-freeze.json`。首轮 474 项集成也通过，但末尾增加退出重试竞态修复后已重新运行最终版本，不累计为测试总数。

新版实际启动后已通过原“全部接待”按钮启用：2026-10-23 21:14:38（本地时间）封存显示 **3/3 店 enabled、ready、RUNNING**，两家抖音均为真实聊天页、当前账号已核验、二进制消息源 ACTIVE；拼多多原账号后台认证与 Titan 来源均就绪，未核验发送标记为 false。该 PDD 后端准备不要求先打开嵌入网页，浏览器身份字段 not_opened/unverified 不代替后台的独立身份证明。窗口可见且 **1480×768**，3 家保存身份全部核验，系统生成的默认店名剩余 0；人工备注规则不变。客户端保持运行。证据：`temp/onedesk-rea/logged-stores-running-20261023.json`。另一家抖音初始登录/商家页加载较慢，沿原有一次交接自动进入聊天，无新扫码或额外导航。

3/3 运行就绪仍不等于三店新的真实自动送达验收完成。本阶段没有要求新增买家测试消息，没有人工调用平台发送；独立历史读取使用 `data.notUpdateUnreplyTs:true`（与 list 同级），不更新未回复计时。自动接待启用后的新咨询继续经过原 DeepSeek → JVE → 平台确认链，具体送达应按各次回执解释。当前状态以只读健康报告为准，旧空列表快照不能覆盖新登录事实。新增 reporter 仅输出店铺别名、平台、固定状态和数量，不输出账号标识、消息正文或凭据。

以下保留前阶段的当时记录；其中“新账号待登录”和“拼多多独立确认尚未实现”只描述旧版本，不作为本阶段最终验收结论。

## 统一店铺扫码与旧账号清理（2026-10-23，历史阶段）

用户明确选择“只清旧账号、绑定和登录状态”。当前业务入口统一为客户接待左侧的 `+`：选择平台、在该店独立页面扫码、核验官方店铺和客服身份、保存本店登录资料。重新扫码会先暂停该店接待，身份变化不得覆盖旧绑定；应另加店铺。拼多多扫码完成后通过原平台的两个正常身份接口核对并同步原数据库，自动发送仍须由接待开关启用。抖音保留原平台登录、身份核验与消息链，DeepSeek → JVE 不改。

Main 的“旧版账号”“店铺管理”和旧“自动回复”店铺卡入口已移除，更多功能菜单同步移除；手工审核服务继续复用。原账号自动导入默认关闭，空列表启动不会恢复旧店。左侧直接提供修改备注和删除店铺，删除只停止目标店、等待该店工作和网络观察者释放，再关闭其 page/profile、归档登录目录、移除绑定及不再被其它会话使用的精确账号凭据。删除当前店回到空页面，不自动跳到另一店；未确认出站会阻止删除，不抹去 `SENT_UNVERIFIED`。

实际清理已完成：旧账号 8 → 0、注册绑定 10 → 0；7 个已登记 Qt profile 与 8 个按原账号精确归属的旧登录目录移入恢复归档。数据库先作 SQLite 完整备份；24 张保留表的行内容逐表 SHA256 前后一致，保留 15 个知识归属 Shop、1,800 条知识记录、8,615 条 ChatRecord、6,769 条 Inbox，以及审核、学习、去重和未知发送台账。DeepSeek/JVE 配置文件校验一致。19 个未映射旧目录、系统浏览器目录没有修改。证据：`temp/onedesk-rea/old-store-login-reset-20261023-result.json`；该文件含本机恢复路径，仅供本地维护。

本阶段尚未用新账号完成双平台实连验收，未发送真实客户消息，也没有把历史单条抖音送达扩大为多店、多平台完成。拼多多独立送达确认仍未实现，接口接受后按 `SENT_UNVERIFIED` 停止后续发送。以下章节为旧阶段记录，其中“保留 15 个入口”“旧版账号重新登录”和旧客户端仍运行等表述均不代表本阶段现状。

最终针对性回归为同一次运行 **17 模块 313/313（24.229 秒，退出 0）**，全部使用临时资料/注入平台输入，不含真实模型或平台发送；日志 `temp/onedesk-rea/unified-shop-login-final-20261023-tests.log`。覆盖创建/扫码/重开/取消、成功提交后的取消竞态、删除当前店与后台店、其它店草稿保留、CookieStore 销毁后正常退出、来源停止回执及网络释放、原 DeepSeek/JVE 发送守卫、账号去重和未知出站保护。没有与旧阶段测试累计，也不是全仓库回归。

## 窗口与界面元素对齐（2026-10-23，本轮 UI）

REA 从当前 OneDesk bcbf 构建的 MainWindow BAML 读出默认 **1480×768 DIP**、最小 **960×600 DIP**、标题承载区 **75 DIP** 和居中配置。多多 Main 已采用这些尺寸，屏幕不足时自动缩小至可用区域；v40 起移除调试启动器的强制最大化。证据在 `temp/onedesk-rea/window-size-audit-20261023/`，只解析资源，没有运行第三方 DLL。

接待页移除三排额外顶栏，真实平台页面紧接主标题栏；店铺栏默认 276，搜索、添加和收起按钮同排，自动接待及 AI 生成开关直接可见。登录、聊天、刷新、缩放和诊断集中到“店铺工具”，原有 15 个功能页保留。JVE 辅助、草稿、原 page/profile、店铺选择及业务信号继续复用。

实际 v40 发现外层宽 1203、内部工作区宽 1280，root/body 未反映内部横向溢出。现只沿唯一、可见、非浮层的整视口容器链最多 8 层读取自身宽度，避免把商品卡片或消息内容当整页。没有新增计时器、发送逻辑或放宽原回调守卫。v41 已复用原登录，真实窗口 **1480×768**、平台区域 **1203×693**，自动适宽 **0.93984375**；截图右栏及输入区完整，客户端保留打开，自动接待仍为启动 Off。原数据库、DeepSeek 和 JVE 链未改，本轮未调用模型或发送消息。

验证为三次不重叠运行：Main/工厂/wiring **25/25（6.567 秒）**、Native **34/34（4.813 秒）**、缩放及真实 Node DOM fixture **21/21（1.438 秒）**，合计覆盖 **5 模块 80 项**，不是全库回归，不与旧阶段累计。最小 Native 960×525 下默认、JVE 展开和工具菜单均可操作。唯一修复确认轮的真实 Qt/WebEngine 本地合成页面在 1480×768、1280×720、960×600 全部显示订单区右边界；退出时临时 profile 清理出现 WinError145，进程退出 1，不写成干净退出。首轮临时清理 WinError32、初次测试模块名拼错导致的 import error 也保留。v40 正常关闭命令的进程退出码为 0，但退出期间记录 COM 0x8001010d，不宣称无原生异常。

最新 UI 现场证据：`reception-semantics-live-20261022/cdp-workbench-v41-ui-acceptance.json` 与 `cdp-workbench-v41-layout.png`；本地确认预览见 `ui-reference-size-20261023-fit-confirmation/`。本节只验收本轮外壳、窗口与适宽，不扩大此前单条抖音送达为全平台、连续跨客或全部 OneDesk 功能已完成。以下保留以前阶段的当时记录，当前 UI 状态以本节为准。

v39 最新实际观察：窗口运行至 **962.063 秒**，原按钮启用后的 runtime 仍为 RUNNING/ready，账号及来源核验通过；累计 **190 帧解码、0 解码故障、0 活动连接退休记录**。本轮合格客户候选、模型生成、官方送达及不明提交均为 0；它验证该时段监听持续运行，不是连续客户回复或全平台验收。证据 `cdp-workbench-v39-final-running-observation.json`，SHA256 `3e2187d76eefda466d95df87e623bfd04a84a8211d5aa9c9ec20b6f1fe587039`。单次空态只读核验时页面已有选中客户和输入框，结果为 NOT_APPLICABLE，未取得空态资格，未据此改动选客守卫。客户端保持运行。

## 外壳对齐与持续接待状态（2026-10-23）

已把接待页重复的 Main 全局侧栏收起，原有 15 个功能入口统一保留在顶栏“更多功能”，管理页恢复原侧栏。真实 Fluent 布局在 1280、1484 两种宽度均回收 120 像素；未更改原平台 page/profile、店铺栏、JVE、适宽、草稿或接待链。Main navigation **7/7（7.803 秒）** 通过，日志 `shell-navigation-20261023/main-navigation-targeted.log`。原本地 HTML 预览首轮退出 0；1484 首帧截图晚于几何，唯一确认轮已呈现完整右边界，但清理临时 WebEngine profile 时出现 WinError32 并退出 1，保留日志，不将确认轮称为干净退出。预览没有连接账号或调用平台、模型、发送。

v38 通过原按钮开启，账号、Network ACK、基线及 RUNNING 曾全部通过；随后 **27 帧全部解码、0 解码故障、0 单帧过期、0 合格候选、0 模型、0 发送**，仍因归属证明变化暂停为 `SOURCE_NOT_READY`。证据 `cdp-workbench-v38-auto-paused-before-ui.json`，SHA256 `a8e6cf63229bbc70a76b445de5e8c0619e93afe40d1aaeb29c9074855c02951a`。后来 observer 恢复连接和账号不能反推退役瞬间同 lease，也未触发自动恢复。未证明具体是哪一归属条件改变，不把账号周期检查 pending 本身定为根因；v38 已正常关闭退出 0。

现为原归属判断添加固定分支诊断，在原判断处冻结 scope/lease/既有归属差异，未取证字段为 null；保留 `last_active_retire` 防止后来的 READY 覆盖首个活动运行失效。原短路调用与 IO/时钟次数、严格停止规则及六参数 MRO 回调保留；没有放宽身份/来源或增加自动重启。bootstrap/controller/CDP transport/binary transport/factory **5 模块 67/67（23.867 秒）** 通过，日志 `reception-semantics-live-20261022/ownership-diagnostics-targeted.log`。与独立 Main 7 项为两次不重叠运行，合计覆盖 **6 模块 74 项**，不是全库回归，不与前一阶段 157、146、131 相加。v39 现场观察待进行，本轮没有新增真实送达。

本机 OneDesk DLL 已变为 SHA256 `bcbf73ea826136d5e527502f270b47e968daa40ea4c43b3bb7c4804a072ae3d7`。新版独立 metadata/CIL 恢复见 `temp/onedesk-rea/first-customer-focus-bcbf-20261023/README.md`，没有执行 DLL；构造绑定 Prepare `00939`、CheckInput `0093b`，Prepare state machine `009e2`、输入检查 `01967`。其入口没有先要求当前客户/输入框；SDK 目标探测失败后有 DOM 准备回退。旧构建的逐字脚本不冒充新版字面量。当前平台已实采 SDK 仍要求目标被选中，不能仅替换 ID 实现后台直发；严格空工作区选客、跨客持续性、其他平台和其余全功能视觉仍待逐项对齐。现有证据未证明启动时有历史未回复预热，不补发旧测试咨询。

以下保留前一阶段的修复与验收记录，均按各自构建、源码和现场范围解释。

## 当前状态：v37 单帧过期修复与稳定入口（2026-10-23）

按用户决定，先对齐已恢复的 OneDesk 接收、排队、选客和发送行为，保留原数据库、DeepSeek 与 JVE，先跑通完整流程，再优化；订阅商业功能最后处理。

v37 的指定咨询未进入 AI。解码器已读到 3356 字节 stdout 和换行，但旧顺序先执行 tick，以 active 已达 8 秒判定 `FRAME_EXPIRED`，终止 Node 并使 source 永久失败、全店 `SOURCE_NOT_READY`。这不能证明 Node 计算超过 8 秒；观测到的 GUI 最大间隔 12.35 秒也不能单独确定根因。该轮发送为 0，窗口已正常退出 0。脱敏证据 `temp/onedesk-rea/reception-semantics-live-20261022/cdp-workbench-v37-source-not-ready-after-specific-question.json`，SHA256 `526c6cef0924a18d02b18f03c8029d893817680f1c0cda40e742701d92ca318b`。

四文件 TTL 逻辑修复已完成：完整且协议有效的过期结果先消费、再丢弃单项并释放 source，后续 fresh 项继续；held、queued、join 阶段过期也逐项释放，回调按 exact item/token 隔离。**8 秒不延长**，malformed、scope 失效及没有完整结果的 active 过期仍停止；不补发历史、不降低 JVE 或发送资格。父接口恢复前的历史专项 **66/66（13.585 秒）** 通过，日志 `reception-semantics-live-20261022/binary-expiry-consume-drop-targeted.log`，SHA256 `466d697da3f15b0149952d2be33a19c5e1b5b7009e00249a9184c908d466a61c`；这 66 项不与最终 134 项相加。

稳定入口 `scripts/run_integrated_reception.py` 已接原 MainWindow 的 V5 工厂；`app.py` 仅透传工厂，`core/application_instance.py` 提供 import app/Qt 前的共享单实例门禁，loopback 配置在 Qt 前完成。`start_local.ps1` 与 `start_local.bat` 均指向此入口，`preload_transport=False`，仍使用原 DB/profile、启动 Off、原 UI 显式启用；直接调用 app.py 的默认工厂保持不变。入口独立 **4 模块 23/23（0.663 秒，无 Qt）** 通过，日志 `reception-semantics-live-20261022/integrated-entry-final-targeted.log`。5 模块、68 项组合首轮出现 5 个 errors：source 新 7 参 `_received` 回调先命中 manager 的 6 参接口，属真实产品 MRO 继承接口回归。现已恢复原 6 参接口，exact ctx/token 匹配后再读取绑定的 `ctx.binary_request_item`，父级 stop/cleanup 不绕过；失败日志 `reception-semantics-live-20261022/binary-expiry-integration-targeted.log` 保留。修后根串行运行 **7 个 Qt 模块 134/134（15.117 秒）** 通过，覆盖 decoder、source、factory、binary transport、CDP transport、runtime、store production，无客户端并行；日志 `reception-semantics-live-20261022/binary-expiry-final-targeted.log`，SHA256 `be601294fed9409621b366e2d922f5a42c624e02c91ae8690b163c296ec8c5ee`。与入口 23 项是两次不重叠的独立运行，合计 **157 项覆盖 11 模块**，不是全库统一回归，不与旧 66/146/131 项累加。v38 实际观察待做，本轮新增真实送达为 0。v34 单条真实 DeepSeek→JVE→官方送达且买家确认的历史证据仍成立，不扩大为持续跨客或重启恢复验收。

| 真实待做项 | 当前边界／生产入口 |
|---|---|
| 稳定启动后的连续接待 | V5 稳定入口已落；TTL 修复后的 v38 实际运行、跨客和重启恢复待验，入口为 integrated launcher、decoder/source/runtime。 |
| 空工作区首次选客 | focus 仍要求既有当前会话及可验证空输入区；`core/reception_douyin_focus.js` 不把缺输入框当空。 |
| OneDesk 对应操作与 UI | 接待、规则、AI 配置、原库知识和聊天学习已有；统一学习任务、质检、业务兜底及实际转接仍未完整对齐。 |
| 商品与富媒体自动链 | 商品限定需要真实 goods_id；自动图文/OCR→发送尚无完整平台闭环，入口为策略、reply engine 与平台发送适配。 |
| 平台覆盖 | 当前 V5 为抖音文本；PDD native 自动适配及其他平台接收、发送和确认仍待接通。 |

## 历史阶段记录

以下保留 v36 及更早阶段的当时结论；当前状态以上节为准。

v36 的第二条指定测试问候已真实形成 **1 个候选、1 次当前 MST 关联**，focus 核验通过且无 focus 失败（idle 检查 4 次、fresh 检查 6 次），随后完成 1 次原 DeepSeek 最终主路由生成和 1 次 JVE 放行：auto=0.93、refund_risk=0.02、gate=ok，原 0.70 门槛、无 override。但官方发送与不明发送仍均为 0，随后出现 ERROR 和 `CONTROLLER_PAUSED`，不能将模型与门禁通过写成已送达。暂停后的只读核对确认第二条测试问候及最新入站匹配，且问候之后已有店铺侧出站；身份、账号与位置核验完整，本软件没有因此补发。证据 `v36-focus-ai-jve-no-send-acceptance.json`、`cdp-workbench-v36-after-new-message-before-send-stopped.json`、`owned-greeting-cache-v36f-result.json`。

原始帧对照的 180 秒观察在第二条实际测试消息之前已经结束，未捕获该消息的 raw，不能说这次采集证明了漏接；第二次 collector 又因生成 in-flight／暂停的初始 ready 守卫而拒绝，没有产生输出。对实际方法的纯离线 AST/fake 复现发现一条取消竞态：已取消票据仍保留 pending，旧回调进入基类动态 snapshot 后可导致 ERROR 并暂停全店；这提供了可修复的具体路径，但仅凭最后 core code 仍不能认定就是 v36 当次 ERROR 的唯一根因。正式修复已完成：draining 期间停止额外读取，取消未提交票据时撤销旧回调及候选，worker 结果按原 ticket/job 对归属；旧任务释放后，下一客户仍可生成并完成合成送达。店铺侧已回复仍取消本轮，未知提交仍不重发。最新 5 模块 102/102（15.205 秒）通过，日志 `store-draining-20261023/store-lifecycle-targeted-fixed.log`；连同未改变 UI 的独立 44/44，当前为两组 146 项、7 模块，不是全库统一回归，也不与此前 131 项相加。初次专项的一项新增 fixture 遗留了 FakeTransport 的旧 before_send FIFO 回调，已模拟其晚返回后再给新客户响应；没有为此修改产品发送资格，初次失败日志保留。不放宽 JVE、发送许可或已有店铺侧出站的抑制条件。v36 已正常退出 0，修后 v37 真实新消息仍待核验。

v36 较早阶段已通过原登录核验并进入 ACTIVE、RUNNING/BASELINE_READY，但用户第一次指定新问候后，合格候选、MST join、LLM、JVE 和发送仍全部为 0；此前 131 项离线通过不等于实时漏接已经修复。较早只读 A/B 当前缓存为 22 组、234 条、精确问候匹配 0，稍后的 reader 与当前缓存为 22 组、244 条、精确匹配 1，role=1、type=1000 以及双 security conversation、model/group conversation、shop 关系均匹配。这是不同时点的已加载状态，只证明后来可读，不能证明来源在到达时实时收到。当前 reader 可见该问候之后已有平台配置欢迎语，本软件未生成该回复。证据为 `owned-selected-marker-v36-redacted-evidence.json`、`owned-greeting-cache-v36b2-result.json` 及 `cdp-workbench-v36-after-confirmed-greeting-no-candidate.json`。REA 复核的 HTTP 分支仅用于账号，差异文本解析与 recursive fallback 尚未实现；现有证据不能将漏接归因于 HTTP、字段缺失或乱码。同一 owned page 的被动诊断已取得 Network ACK，首 180 秒自然流量未出现测试问候且无解析故障，下一条测试仍待核验。当前不宣称稳定送达已修复，也不从缓存补发；历史 v34 单条真实送达及用户收件确认保持原范围。

当前 v35 已完成布局现场查看，但新一轮自动接待在 focus READ 阶段停止：取得 1 个合格候选和 1 次当前 MST 关联，Python 回调守卫返回 false；该轮 LLM、JVE 和发送均为 0。reader 的身份及目标比较随后全部匹配，但结果是在该请求退休后晚到，按原守卫未再采纳。失败记录中的 `ACCOUNT_UNVERIFIED` 是缺少有效 proof 时的占位码，不能解释为实际账号不同；现有证据也不能确定是哪一个 deadline 或 stamp 条件失败。证据 `cdp-workbench-v35-auto-missing-focus-read.json`。

本轮定位到 100 毫秒 idle tick 重复进行全量 capture，registry 读取约 35 万次、累计约 353 秒；另观测到 4.58 秒 GUI gap，但没有与当次失败对应的时间证据，不能据此断言 focus 超时。源码已完成空闲轮询本地轻量检查、真正回调完整新鲜证明核验，以及 IO 后截止时间复核；新增固定 reason 诊断，不输出正文或身份值。原 5 秒期限、账号/页面/资料/目标/输入安全条件不放宽。界面已显示 focus 失败、生成、JVE、已确认和草稿等阶段。离线验证为两个独立组：native 与 wiring 44/44，focus/runtime 87/87（4.784 秒），合计覆盖 6 模块 131 项，不能称为一次统一全库回归；日志分别为 `focus-read-20261023/ui-status-targeted.log` 与 `focus-runtime-targeted-fixed.log`。首轮专项的新增 fixture 曾误用 `ai_enabled=False` 表示撤权，现已改为原合同的 `auto_reply_enabled=False`，没有改变生产资格，失败日志保留。修后真实新消息仍待核验，不据离线通过宣布实时接待完成。

此前 v34 的单条真实动态抖音回复、DeepSeek 最终主路由、JVE 放行、官方出站确认及用户确认收到均继续成立；v35 的布局成功也不等于本次消息生成成功。持续多条、跨客户接待、重启恢复和其他平台自动发送仍未完成验收。

本轮补充接待外壳的布局适宽：店铺栏可收起和展开，原分隔栏可拖动、JVE 区域切换保留；缩放可选“适应宽度”及 75/80/90/100/110/125%。自动适宽只读测量当前 viewport/scrollWidth，120 毫秒防抖；手动选择覆盖自动模式，页面/资料所有权和原路由接口保留，不重载页面，不改来源、模型、JVE 或发送逻辑。

验证分为两次**不重叠的独立进程**：native 布局 32/32（5.225 秒），缩放 15 项与路由 25 项共 40/40（0.032 秒）；合计覆盖 3 个模块的 72 项，不能称为一次统一 72 项运行。日志在 `layout-fit-20261023/native-layout-targeted.log` 与 `browser-zoom-routes-targeted.log`。真实 Main/native/WebEngine 外壳加载的是**本地合成 HTML**，1484×962 和 1280×800 两种尺寸的预览均完整显示订单区右侧蓝线，`order_within_viewport=true`；账户连接、平台动作、模型及发送器调用均为 0。预览为 `reception-layout-preview/reception-layout-preview.json` 及两张对应 PNG，不能代替真实飞鸽页面的视觉验收或发送证明。

本轮没有新增真实发送；此前已确认的单店、单条抖音动态回复证据继续保留。v34 已正常退出 0，后续 v35 仅延续原显式 V5 工厂与 UI 单次启用守卫、使用新的诊断输出和一次布局截图，不将本轮 UI 测试写成新增平台送达、连续跨客接待或重启恢复验收。原应用默认工厂与启动 Off 行为不变。

**单条真实动态抖音 AI 回复已通过送达验收，用户已确认“已收到新回复”。** v34 的本次新入站取得 1 个合格二进制候选、1 次当前 MST 关联、1 次真实 DeepSeek 最终主路由生成；JVE 可用并放行，intent=other、意图置信 1.0、auto=0.92、anger=0、refund_risk=0.02、gate=ok，原 0.70 门槛且没有 override。随后同一处理过程先出现 `SENT_UNVERIFIED`，再取得 `SENT/platform_confirmed` 与 1 条官方出站确认；前者是确认前的中间状态，不是另发一条，也不代表还有一条未解决发送。此次使用真实动态生成、原 JVE 和原 SDK，未使用固定候选或 QA 许可，未放宽任何来源资格。

证据为 `cdp-workbench-v34-dynamic-delivery-confirmed.json` 与 `real-dynamic-douyin-delivery-acceptance-v34.json`，后者明确记录用户的直接收件确认。冻结快照中客户端仍为 RUNNING/已启用；这仅证明该快照状态，登记工具不查询或改变当前客户端。**范围仅为单店、单条抖音回复**，持续多条、跨客户连续接待、重启后的恢复和 PDD 原生自动发送仍未验收，不能写成全平台或完全自动化已完成。原应用默认 SDK 工厂与启动 Off 行为不变。

此前拒绝样本曾缺少 `security_conversation_id`，不能将那些样本认作目标买家问候，也没有据此放宽双会话字段约束；本次新问候在原资格规则下成功。前一阶段 3 模块 60/60、滚动位置阶段 9 模块 154/154，以及更早回归均为各自历史范围；本次仅登记真实证据和更新文档，生产代码与测试没有变更，没有重新运行回归或新增模型/发送调用。

上一阶段为二进制候选拒绝原因的**固定诊断补充**，不是已确认的消息解析修复，也没有改变候选资格、loader/codec、8 秒总期限或 JVE 0.70 门槛。解码器新增 required-metadata 的固定 presence 信息和首 8 条拒绝样本，未知字段不导出，真实值、正文、身份与凭据不落盘；明确 **3 模块 60/60（6.579 秒）** 通过：binary decoder 26、binary source 30、binary factory 4，日志 `cdp-required-metadata-targeted.log`。范围仅 decoder、对应测试和这三份文档，原滚动视口修复的 9 模块 154/154 保留为上一阶段记录，不与本轮相加。

v33 用户报告已看到新问候，但本轮没有形成合格候选。较早快照为 37 帧全部解码、候选 0；随后暂停快照为 71 帧全部解码、71 个 unknown，其中固定原因 `METADATA_UNVERIFIED` 57、`REQUIRED_METADATA_MISSING` 10、`CONTENT_UNVERIFIED` 4，解码故障为 0。候选、MST join、模型生成、JVE 判断、官方送达及不明发送均为 0。上述数字属于各自采样时点，不能相加；unknown 也不表示已经证明这些帧包含目标问候。证据 `cdp-workbench-v33-after-buyer-no-candidate.json` 与 `cdp-workbench-v33-after-buyer-source-paused.json`。

独立的只读问候核对仅检查 reader 返回的 **6 条 rendered 消息**，页面模型计数为 16，底部差值 64 像素、`at_latest=false`，问候匹配 0。`messages_scan_complete=true` 仅表示这 6 条返回记录已检查，不能改写成全部 16 条当前模型没有该消息；该测量没有主动滚动或补拉历史。证据 `owned-greeting-snapshot-v33-result.json`。监听曾重建后运行因 `SOURCE_NOT_READY` 暂停，根因仍待诊断；已有退休计数不能解释为同样次数的重连，也没有证据将其归因于独立工具或 Runtime.evaluate。暂停守卫继续阻止旧 run 自动恢复，窗口随后正常退出 0。另一次独立 collect 工具在 preflight 已见 source Off、未连接、平台动作 0，且没有 result 文件，属于未成功取证，不能列为成功网络采集。

后续 v34 仅延续原显式 Binary V5 工厂、`preload_transport=False`、启动 Off 与原 UI 单次启用守卫，增加固定诊断可见性；不替换解析结果、不加历史补发或自动重试。该诊断阶段尚未完成真实动态送达；随后取得的 v34 单条结果见本文顶部，跨客持续回复仍未验收。

上一阶段已修复正式 reader 的滚动视口定位：此前仅查消息列表后代 `.scroller`，实际唯一可见 `.messageList` 本身却是 `overflow-y: scroll` 的原生视口。现将已证实的列表自身与旧后代候选合并，要求唯一候选、有限且有效的滚动几何、正可见高度、合法滚动范围、候选不含输入区；原 ≤3 像素底部差值、DOM 正式尾 ID 等于当前完整模型尾、无 render-pending 及全部身份/输入守卫保留。没有增加祖先或全局猜选、主动滚动、历史补发或替代发送器。profile 更新为 `douyin-native-mst-20261023-v4-self-scroll`，默认仍只读。正式 **9 模块 154/154（41.162 秒）** 通过，日志 `cdp-scroll-position-targeted.log`；其中 DOM 模块 46 项，含新增 7 项几何行为回归。

本次真实断点已取得固定证据：v32 的新入站完成 1 次候选与当前 MST 关联，但 focus 的 `at_latest=false`、`scroller_count=0` 导致 `FOCUS_CHANGED` 并暂停全店；店铺、客服、客户、会话、消息及文档比较全部通过，输入为空、无附件或 render-pending，模型/JVE/送达均为 0。经操作系统核验当前客户端及其 loopback 调试端口所有权后，仅在既有暂停页面做 DOM 几何与双 reader 只读测量；没有另开资料或平台动作。当前列表本身高度 1680、可见高 413、滚动位置 1267、底部差值 0。新旧 reader 使用同一默认只读 profile，同一次页面执行中由旧 count0/at_latest=false 变为新 count1/at_latest=true；身份、最新正式 ID、正文、两组历史基线及方向/类型均页内比较相等，只返回布尔和几何，未导出其值。全树诊断因有界祖先/后代/行数而标 PARTIAL，不能当全 DOM 覆盖；本身视口字段与双 reader 对比结果完整。证据 `owned-scroll-geometry-v32-result.json`、`owned-reader-position-v33-result.json`。该只读核验不能替代平台实发；v32 随后正常退出 0；该阶段准备的 v33 后续结果见本文顶部。

前一阶段修复自动回复草稿弹窗：全局 QDialog 透明背景使截图中的标签和 JVE 摘要呈黑底，现仅对该弹窗设置不透明白蓝主题；客户问题、候选回复和完整 JVE 判断各为只读纯文本区，长判断可选择、滚动及单独复制。原“复制草稿，由我核对发送”仍只复制候选；新“复制 JVE 判断”只复制摘要，无生成、启用或发送动作。明确 **4 模块 60/60（13.118 秒）** 通过，日志 `cdp-draft-dialog-targeted.log`；640×520 与紧凑尺寸真实 Qt 离线预览可读。前一轮 23 模块 292/292 属同次 scope 优化阶段的历史记录，不与本轮计数相加；原先完整 75 模块回归的原生崩溃未据此宣布解决。

此前客户端现场：v31 取得 5 个二进制买家候选、5 次当前 MST 关联、4 次实际 DeepSeek 主通道生成；4 次 JVE 可用但全部拒绝，官方送达和不明发送均为 0。约 5721 秒快照中已暂停，runtime 原因为 `FOCUS_RECHECK_REJECTED`；原始具体 focus 失败码曾被暂停清理覆盖，不能只凭总码归因。解码器 1219 帧全部完成、故障和 source 总截止失败均为 0；该轮不能将累计 4 次判断逐条归于用户最后一条消息。用户随后提供的草稿是“质量问题怎么办”及退货退款建议；截图没有可读分数，不能据此反推该轮 gate 实值。客户端在约 6344 秒正常关闭退出 0。下一版新增固定 JVE 分数/原因与 focus 复核诊断，原业务决策和 0.70 阈值保持。

另完成 2 次明确的合成输入检查（无真实客户内容、无数据库连接、无平台来源或发送器）：问候由主 DeepSeek 返回，JVE intent=other、auto=0.93、refund_risk=0.04，gate=ok；质量咨询 intent=aftersale、auto=0.92、refund_risk=0.26，gate=risk_intent:aftersale，按原规则拒绝。结果 `synthetic-generation-diagnosis-v32-result.json`。该检查说明普通问候可以通过原门禁，不是平台实发或此前 4 次判断的重建；真实动态送达与跨客持续回复仍待验收。

更新时间：2026-10-23。以本文件所列源码、测试与现场证据分别判断完成程度。

本轮现场更新：v23 长时监听解析出 4 个二进制买家候选，但当前 MST 关联未通过，模型和发送仍为 0。v24/v26 定位到当前消息节点惰性物化：旧读法漏掉尚无 `storedValue` 对象、但已有当前 `_childNodes` 的节点。随后 v27 在保持 Off 的真实页面完成 21 组、183 条记录扫描，166 条由当前 child 字段取得、17 条由已物化当前模型取得；消息 ID、正式 serverId、会话 ID 和 ext.client 均 183/183 有效，零不可读、零重复，client ID 与正式 serverId 全部不同。各轮条数属于独立采样时点，不合并为一次扫描。诊断未读取初始快照内容、调用物化方法、生成或发送，窗口均正常关闭。

基于上述字段证据，新增显式可选 V5 二进制来源：原始帧 → 有界 Node 解码 → 当前 MST 唯一关联及正式 serverId → 原全店队列 → 原回复控制器。它保留原接收序号、注册切点、8 秒总期限、已加载 ID 排除、账号/文档/连接核验；正文只作内存比较，模型输入仍由聚焦后原 reader 取得。显式工厂 `ui/reception_store_binary_factory.py` 默认 Off、正常登录后附加，原应用默认仍为 SDK V3。独立离线终审 50/50 通过（actor 24、JS 17、transport 5、factory 4），75 模块统一回归 **918/918（116.335 秒）** 通过，日志 `cdp-binary-v5-regression.log`；该专项包含于统一范围，不相加。**V5 真实入站、DeepSeek → JVE → 官方送达及跨客持续回复仍待现场验收。**

当前优先级由用户明确为：**直接共享多多智能客服现有数据库，先运行 AI 自动回复，再逐步学习优化**。继续使用 `temp/channel_shop.db`，不复制或迁移知识、客户、订单；后续定向 REA 围绕全店入站和选客的实际断点进行。现有数据库只读盘点为 250 条商品知识、1317 条客服知识；新原生店铺可在“店铺 AI 配置”显式引用原库店铺的通用客服知识。跨店或跨平台引用不复用目标店的商品 ID、客户记录或历史会话，商品知识必须有同店同商品证据。

用户随后要求继续全店自动接待。**正式 `MainWindow` 已通过 `ui/reception_store_factory.py` 接入唯一一组 V3 消息源、原生选客、调度器和运行协调层；启动仅做 preflight，默认 Off，不自动订阅或恢复值班。** V3 接收 SDK 在注册后投递的消息，区别于缓存拉取/更新；可能包含离线补投，不宣称消息创建于启用后，也不认证买家一定是人。账号统一读取当前 MST 业务店铺 ID，不改保存绑定、不重新扫码。最新 75 模块接待范围回归 **918/918（116.335 秒）** 通过；真实全店动态生成、跨客户持续回复仍未验收。

用户最新要求优先按 REA 恢复 OneDesk 实际流程。本轮已核实其 CDP WebSocket 接收、独立登录资料 HTTP 分支、准备目标和 SDK 发送委托；新增独立 CDP V4 来源、当前 MST 唯一关联、启动已加载 ID 排除和真实接收水位切点，并让原调度/runtime 接纳该独立合同。**V4 尚未接入默认工厂或真实发送。** 原 observer 已保留原帧序号和连接代际，异步账号批次中的注册前旧帧也能排除；未知消息角色、历史和自动化标记不填成已验证。默认账号核验的无关诊断对象遍历已修复，canonical MST 读取保持不变。详见 `ONEDESK_REPLY_PORT_20261023.md`。

正常登录监听模式和独立 `create_cdp_store_reception_bundle(host, config)` 已落地；正式 MainWindow 可显式注入该工厂，默认仍使用 SDK 工厂。正常登录路径重开已通过账号、MST、聊天区核验，并开启过 SDK 监听，但该轮无新入站或发送。随后 v12 正常登录的独立只读诊断保住连接，却在 90 秒内停留于空白登录页；已正常退出并释放锁。下一项现场核验在真正 MainWindow 中使用可选 CDP 工厂，尚不把“连接已建立”算作自动接待验收。

本轮真实观察仍未达到自动化标准：此前启用后的 SDK 合格序号为 0；只读重开页面已找到问候的当前模型和官方 ID，但不代替原监听的接收证明。登录后附加 CDP 的 v16 曾完成 ACK、当前账号核验与 V4 预检，随后因账号检查超时退出；实际捕获 2 条二进制帧、0 条文本帧，尚不符合现有文本 V4 的业务解析合同，生成与发送均为 0。必须先补齐真实入站、动态生成、JVE 与官方送达的同一链路证据，不能把 796 项离线回归或旧固定候选送达当作本轮成功。

v19 将账号脚本执行与回调等待分开：10 次脚本计算均小于 1 毫秒，但 3 次回调为 5–30 秒，且页面可见、生命周期 Active。现已仅对可选登录后 CDP 模式的空闲账号探测设置 5 秒间隔；新帧仍立即核验，原 5 秒核验超时不变。同时减少隐藏统计页和客户工作台的界面轮询，显示时补刷，后台接收和发送任务不变。这是负载优化，尚未证明现场延迟根因或持续接待修复；新增 15 项已包含上述 796 项统一回归。

随后固定方法计时查到重复 registry 路径解析占用 GUI 线程，已去掉同一规范字符串的重复 resolve，仍每次重新读取完整 JSON、校验全部记录，没有加入账号缓存。修后 v22 约 175 秒实测只用 1 次连接，36/36 次账号核验均在 5 秒内，没有过期回调或 Qt 心跳超过额定周期 5 秒的停顿；runtime 保持 Off。13 条实际二进制帧尚未建立客户候选，另 3 条短文本不是合格消息，下一项仍是新买家消息的真实入站及回复闭环。完整路径不匹配不代表根 field8 缺失，详见迁移核对记录。

此前已用合成问候完成 **1 次真实配置的 DeepSeek 生成 → 真实 JVE**，约 3.91 秒、候选通过；未使用真实客户内容，也没有平台发送器。连续多轮生产控制器闭环已通过离线假传输验证；当前仍不能据此称真实客户的动态生成、连续发送或全店接待已验收。

已确认的发送里程碑：抖音自己的测试会话已完成 **1 次固定候选 → 真实 JVE → 原生 SDK → 新增官方出站 ID** 的闭环，随后自动停止，原单次许可已消费。用户进一步明确确认买家端已收到指定回复。之后的只读核验已取得 4 个未选中缓存会话、16 条当前模型字段的结构及关联证据；缓存消息键与模型 `serverId` 不相等，不能混用。该结论不覆盖 DeepSeek 实时生成、全店持续消息接入或其他平台；正式工作台接线结果与默认暂停保护在后文单独记录。

此前现场监听烟测：第二轮 preflight、startAck、V3 baseline 均为 `true`，同一句柄持续 ACTIVE **33.14 秒**、跨过初始 30 秒租约并续期；停止时实际 `cleanupDone/cleanupConfirmed=true`，退出 0、宿主锁释放。该历史轮次入站事件、模型调用、发送器调用和 controller arm 均为 0，只证明当时版本的监听及清理生命周期，不能证明跨客回复。第一轮 ACTIVE 3.45 秒后 `SOURCE_UNVERIFIED` 的历史结果保留，失败原因没有足够 header 证据，不据第二轮成功倒推根因。详见末节。

## 当前范围

先整合客服功能和窗口视觉，参考 OneDesk 的白蓝外壳、店铺列表和管理入口。保留多多智能客服的 JVE、商品/场景知识、聊天学习、补偿政策、评价恢复及消息可靠性机制。会员、充值、算力计费和返佣后接；会员最终采用订阅制，最后实施。

接待区承载各平台真正的客服页面。订单、商品卡、历史消息、工单等由原生页面展示和操作。平台商家主页与客服聊天页分别识别，扫码后导航到官方客服入口。

## 已接入源码的功能

| 功能 | 当前行为与限制 |
|---|---|
| 白蓝窗口外壳 | `MainWindow` 保留现有页面，顶栏进入通用设置、每店 AI 配置、知识库和聊天学习；默认打开原生接待。 |
| 店铺资料与接待 | 每店独立 Qt profile；店铺搜索、平台过滤、全部/值班中/已核验/待接入状态。切店保留各店已打开网页与输入内容，保存绑定与当前在线核验分开显示。全店开关按 runtime.enabled，值班按完成真实源启动及 baseline 的 runtime.ready；启动中不计值班。AI 关闭仍可能有固定规则，只读观察独立标明。 |
| 原生店铺管理 | 复用同一 registry 和浏览器宿主，添加、改名、进入接待及显式重新登录；不另造第二套账户。旧账号管理独立保留。 |
| 抖音发送通道 | 正式 MainWindow 已安装 V3 全店入口，默认 Off，需显式开启；仍复用原生产控制器、JVE、SDK 和官方出站 ID 确认。选客前后核验账号、页面、精确客户/会话、最新未回复及空输入；不明结果不转 DOM 重发。一次固定候选已真实送达，全店动态生成及跨客持续回复尚未现场验收。未核验抖音只读，拼多多尚无原生发送适配。 |
| 每店 AI 配置 | 按平台和已核验官方店铺 ID 保存商家指令、事实、风格、回复前缀，可显式选择原库知识来源；本页切店保留未保存草稿。复制仅使用已保存偏好，目标店铺事实和知识来源保持原值；保存/复制暂停受影响店铺。 |
| 回复策略 | 全局或精确平台/店铺范围；关键词、排除词、优先级、固定直接回复或生成参考。支持 JSON 导入/导出：完整校验后原子追加，全部停用，重复 UUID 整批拒绝不覆盖；切换/刷新保留未保存草稿。商品限定只有取得真实商品 ID 时才匹配，当前原生接待未提供该字段。 |
| 生成与 JVE | 买家消息、当前店铺商品知识和策略参考进入 DeepSeek；仅最终正文进入 JVE，阈值 0.70。回复前缀在 JVE 之前加入。固定直接回复同样经 JVE。 |
| 全局回复范围 | 物流/售前/商品开关实际持久化，JVE 后和提交前再次限制；保存不启用店铺。读取或配置异常阻断自动处理。 |
| 知识与学习隔离 | 直接读取原数据库；默认按平台和官方店铺 ID 精确映射。可显式引用另一原库店铺的通用客服知识，来源三元绑定失效不自动换店；跨店商品专属知识、客户及历史记录不共享。抖音不读取旧拼多多人工学习记录；自动聊天学习默认关闭。 |
| 暂停与发送状态 | 人工输入、页面/身份/会话变化及设置变更会使旧任务失效。发送提交或结果不明保持 `SENT_UNVERIFIED`，仅新增官方出站消息 ID 可确认 `SENT`，不明结果不重试。 |
| SDK 全店入站 V3 | `reception_douyin_native_ingress.js` → `OwnedNativeStoreSource` → `StoreReceptionRuntime` 已接正式工厂；注册切点后 SDK 投递、当前 MST 精确关联、已加载正式 ID 排除、代际和可退订分别核验。排除店铺侧回声/系统，未知历史/买家自动来源不伪填旧强证明；可能离线补投。 |
| Pigeon 归一化基础 | 独立纯函数验证 owned scope、官方店铺/客服及文档/连接代际，区分 server ID、未知角色、历史和自动来源。该旧 Pigeon 输入模块仍未连接真实传输、Inbox 或调度器，不与新 SDK V3 来源混称。 |

配置文件位于 `runtime/reception_reply_strategies.json` 和 `runtime/reception_shop_settings.json`，不包含登录 Cookie、Token 或密码。读取缺失配置不会自动创建示例规则或事实。

## 回归与视觉证据

当前版本为 51 模块 **680/680**；上一版 **618/618** 是旧基线。Source JS/Qt actor **44/44**、工厂/接线 **8/8**、导航/关闭 **4/4** 是各自专项范围，与统一回归可能重叠，不相加。以下 369/36、预览及初次启动结果为历史阶段证据，当前计数及新监听结果见末节。

- 2026-10-22 最终统一局部回归 **369/369** 通过（63.235 秒），含导入导出、规则草稿、SDK 直接实例/拒绝回退、单次验收会话锁定/绑定撤销和固定规则值班状态，覆盖接待核心/控制器、SDK/DOM、策略/每店配置、店铺管理、导航、配置范围、学习保护及 LLM。日志：`temp/onedesk-rea/integrated-final-check.log`。
- 旧 JEV 客户端/门禁以独立进程验证 **36/36** 通过。日志：`temp/onedesk-rea/integrated-jev-check.log`。两组测试范围分开记录，不当作所有业务模块的全量测试。
- `scripts/preview_integrated_workbench.py` 在真实 Qt 外壳及管理页生成 1600×900、1280×720 预览。预览使用明确标注的演示店铺/平台内容，连接账号、模型调用、平台动作均为 0。图见 `temp/onedesk-rea/integrated-*-preview*.png` 及 `integrated-workbench-preview*.png`。
- 真实 `app.py` 启动烟测通过，全部新管理页及原知识/学习页正常初始化，默认选中原生接待，自动启用店铺数为 0；随后正常关闭、dispose 并释放 profile 锁。证据：`temp/onedesk-rea/full-workbench-smoke.json`。该烟测未请求模型或发送消息。
- 页面截图和合成测试不能证明真实客户消息已经自动回复。

## 现场接入与剩余断点

1. 拼多多和抖音扫码、重开免扫码及切店曾由用户配合验证；不等于每个平台自动收发均通过。拼多多仍没有已核验的原生自动发送适配器。
2. 抖音官方账户身份、正式消息 ID 及 V3 source/focus/runtime 的正式入口均已接入；第二轮监听跨初始租约持续 33.14 秒并实际确认退订。本轮没有入站事件或回复，尚未验收全店动态生成与跨客户持续接待。
3. 早期 DOM 单次测试未收到；后来经另一次明确授权的原生 SDK 单次验收已确认新增官方出站 ID，用户也确认买家收到。两次许可均已消费，不重发、不自动重新启用；历史过程在下文保留。
4. REA 恢复的 `sendText(conversationId, content, {})` 契约已适配到当前飞鸽直接原生上下文；正式工作台仅对已核验绑定提供 SDK 能力，启动仍暂停。默认诊断 profile 继续只读。旧模块编号不作为发送定位器，不扫描兼容弱服务后备发送。
5. 其他平台优先复用各自官方接待页；自动适配器、全店跨会话实际运行、图文/OCR 闭环、平台转人工、统一质检和运营统计仍需分别验收，不能因已有入口或单次送达标为全部实现。

## 历史阶段记录：新版 OneDesk 与飞鸽核对

以下按实施顺序保留当时的取证、待办、测试计数与 QA 状态；“尚未接入/当前/最新”仅指各节记录时点，不能覆盖文首及末节的 2026-10-23 当前状态。尤其早期未送达、source/focus 未接、未订阅及 613 项结果均已由后续独立证据更新。

对当前不同哈希的 DLL 另建 `temp/onedesk-rea/current-build` 做了独立 REA 静态解析，未使用旧 RVA。14/14 SDK 字符串恢复，5 份 SDK 脚本语法检查通过；与旧样本对比，5 份脚本逐字节相同。因此当前 DLL 并没有更新旧模块号或 SDK 调用契约，不能把找不到服务归因于本次 DLL 新增了另一条发送接口。

当前飞鸽的只读发现已找到三个发送相关对象，其中唯一完整现代方法组含 `sendText`、`checkCanSendMessage`、`sendTextByRobot`、`pullMessagesByConversationId`、`sendImage`。定向检查完整遍历 5241 个已加载缓存条目、无截断，唯一强实例位于模块 `435149` 的 `im` 导出；独立原生上下文检查找到直接 own-data 路径 `window.__monaGlobalStore.data.initContextData.im`。

三份方法静态定义均未截断，证实 `sendText` 第四参数仅用于可选引用，三参数调用仍兼容。`checkCanSendMessage` 同步选择当前会话的 `canSendMessage` 并以 `false` 兜底；尚未调用该方法或读取该字段实际值，提交仍要求返回严格 `true`。方法源码与路径证据分别见 `live-schema/douyin-sdk-targeted.json`、`douyin-sdk-native-locator.json` 及 `sdk-targeted-send-contract-evidence.md`（均位于 `temp/onedesk-rea`）。

生产适配器直接路径只读现场验证已通过：`douyin-sdk-capability.json` 记录 `available=true`、`candidate_count=1`、`source=native_context_im`、完整 5 方法形状、无诊断/截断、当前账号独立核验通过、`write_profile_enabled=false`，退出后 profile 锁释放。这证明实际软件能定位当前平台消息服务，仍不证明调用或送达。独立代码复核发现原有“直接路径缺失时仍可发送到弱全局兼容对象”的问题，已修复为仅已核验直接实例允许提交；缺失路径的兼容根只供诊断，不作为发送后备。SDK 专项 **24/24** 通过，含完整真实方法形状、路径缺失/变化、检查时替换、非布尔检查、已消耗 nonce 和不明结果保持。

单次验收入口现支持显式 `--send-protocol native_sdk_v1`，仍必须有新的一次明确授权、固定新许可和用户审阅候选。SDK 模式不允许启动时自动启用；用户点击“锁定当前测试会话并开始本次验收”后，只读核验当前官方四身份、页面、最新位置及空输入/无附件，内存锁定该会话并建立历史基线。原自动开关禁用，店铺 registry 不写入，切客、换页或暂停后不重新锁定。观测和实际提交授权都重核原始 registry；绑定清空、删除、未核验或变更即永久停止本轮，恢复绑定也不自动恢复。回执等待 12 秒，未知结果不重发。选择协议本身不启用店铺或创建许可；旧许可继续拒绝复用。入口及许可/范围/诊断回归 **49/49** 通过，并已纳入上述最终 369 项；独立审查已复现并确认绑定撤销缺口关闭。

用户已在新的确认中答复“同意，仅这次指定测试”。本次授权独立保存在 `temp/onedesk-rea/sdk-authorization-call_4fbe49ded43e4bab9de100510ab8c695.json`，新许可 ID 固定保存，旧许可不复用；候选为 `sdk-reviewed-candidate.txt` 的“在的，有什么问题直接说。”。已启动 SDK 验收窗口，启动时不启用，等待用户锁定自己的抖音测试会话并从买家端新发“自动回复测试2”。初始证据为 `attempts=0`、`permit_state=available`、未锁定、未发送；实际结果由 `live-auto-reply-test2.json` 和 `sdk-authorized-qa-run.log` 记录，不能提前标为送达。

随后用户报告“买家端已发送”。核对当时结果仍是 `armed=false`、`test_conversation_locked=false`、`baseline_ready=false`、`attempts=0`、`permit_state=available`，没有进入 JVE 或发送。本轮 QA 进程仍存活，未重试；事实记录为 `temp/onedesk-rea/sdk-buyer-test2-observation.json`。代码审查发现锁定失败/超时提示只更新窗口 QLabel，不进入现有结果 JSON 或日志，故不能仅凭当前日志区分未点击、早期拒绝或异步核验失败；已请求用户提供现有窗口提示，暂不要求再次发买家消息。桌面读取窗口失败，返回 `foreground window did not report a process id`。

用户随后实际点击锁定并反馈“当前会话、位置或输入条件未通过核验”。这次已有快照：身份核验通过、输入框为空；滚动高度 1630、视口 277、位置 1353，距底部为 0，不能再归因于用户没有滚到底。已接纳 DOM 消息 9、模型数组 16，最后 DOM 气泡的官方消息 ID 与数组最后模型 ID 不同，故 `at_latest=false`，本轮仍为 0 次发送、许可可用。`is_unreplied=false` 也依赖此资格判断，不能单独据此断言客户已被回复。已将结果及 QA/reader 源哈希固化为 `temp/onedesk-rea/sdk-pin-rejected-tail-mismatch-20261022.json`。可能是未渲染模型尾、DOM/数组排序或 React 当前数据来源差异，现有字段不能区分，保持尾部一致性守卫；不再要求盲滚或重发。下一步需旧窗口正常关闭释放资料锁，再复用现有登录做一次仅元数据的尾部诊断。原未消费许可保留，不生成替代许可、不自动启用。

用户已关闭旧窗口，原 QA 进程正常退出（exit 0）；关闭结果另存 `temp/onedesk-rea/sdk-one-shot-closed-unused-20261022.json`，0 次尝试、无提交、实际许可仍可用。随后已将只增加诊断的提案应用到正式 QA 入口：固定锁定阶段/拒绝码、pending/retired、布尔核验结果进入脱敏日志；同时收集资格诊断，使尾部未核验输出 `NOT_AT_LATEST`。不改变锁定、启用、基线、许可或发送守卫。原验收与新增诊断回归 **54/54** 通过（4.241 秒），日志 `temp/onedesk-rea/qa-pin-telemetry-applied-check.log`；该局部结果不替代前述完整整合局部 369 项基线。只读尾部采集器仍与 QA/许可独立，尚待现场采集。

只读尾部采集现已由用户点击完成，采集器正常退出并释放宿主锁：`live-schema/douyin-tail-position-metadata.json` 中一次采集、前后账号核验通过、保存绑定未变、`host_lock_released=true`。当前帧模型 15、DOM 消息 9，索引 `[2,3,5,7,9,10,11,13,14]` 严格递增、距底部 0，DOM 尾与模型尾相等、`render_pending=false`；两条 alternate 的尾部与 primary 同对象，但仍仅作诊断。旧帧 16 与新帧 15 不是同一模型集合，不能由本次恢复一致倒推出旧帧根因或宣称发送已修复。说明见 `temp/onedesk-rea/tail-position-live-summary.md`。临时诊断的 19 项合成/helper/闭包回归及独立复核通过，未调用 JVE/SDK 或占用许可。

之后已沿用原授权文件和原未消费许可重新打开 SDK 单次验收，未生成替代许可、未自动启用。启动证据 `temp/onedesk-rea/sdk-authorized-resume-20261022.json`，日志 `sdk-authorized-qa-resume-run.log`；初始状态为 `pin_phase=not_requested`、`pin_request_count=0`、`attempts=0`、许可可用。先等待用户锁定自己的测试会话并核对完整快照及基线，再决定是否通知买家端发送新的指定测试文字；当前不补发任何历史消息。

已新增真实 reader → normalize → SDK 锁定的离线集成回归 `tests/test_reception_pin_reader_integration.py`：同为 16 模型/9 DOM，隐藏尾部仍拒绝；尾部一致允许显式锁定但只建立历史基线；尾部恢复不自动启用，既有测试文字不补发。与验收及诊断统一运行 **57/57** 通过（4.538 秒），日志 `temp/onedesk-rea/qa-pin-reader-final-check.log`。测试使用临时 registry、Node/Qt fake，未请求 JVE、发送或占用真实许可。

等待答复期间已继续核验未选中会话的消息结构。`live-schema/douyin-message-reference-schema.json` 为账号核验通过、无业务调用的一次 4 组×4 条有限采样，退出后释放 profile 锁；16 条的节点 `storedValue` 为 `undefined`，未取得当前消息模型或官方消息 ID。仅发现节点值的 getter 和类型读取函数描述符，没有调用或解析。采样明确截断，不能据此推断全店缓存类型、队列覆盖或引用目标。该结果进一步说明全店入站队列尚不能直接接入自动发送，后续须先验证节点生命周期及当前数据来源，不猜消息内容或 ID。

下一份节点生命周期只读诊断已准备于 `temp/onedesk-rea/queue-message-lifecycle-discovery.js`，合成测试 7/7，通过旧探针组合回归 14/14。它仅取固定描述符、有限生命周期字段及两份精确函数的静态定义，不调用 getter 或解析引用；初始快照不被当成当前正式消息。尚未在真实页面运行，也没有连接占用中的单次验收窗口。说明见同目录 `queue-message-lifecycle-discovery.README.md`。

REA 已从当前构建独立核实非 DOM 入站主链：订阅 CDP `Network.webSocketFrameReceived`，将 opcode 1 文本交 `ParseChatMessage`，opcode 2 经 base64 解码交 `ParseBinaryMessage`，解析结果经 listener 短时去重后发出 `ChatMessageReceived`，再由主窗口分别转给 `Enqueue` 和 `OnChatMessage`。这条链不依赖当前选中聊天，但只证明页面登录账号可见事件的接入机制，不证明当前飞鸽仍提供全部待分配、其他客服、离线或断线回补消息。直接调用扫描未找到 `Dequeue` 等消费入口，不能把本地队列类型当作已证实的自动处理驱动。各级 token/IL 与扫描边界见[宿主调用契约](../temp/onedesk-rea/ingress-recovery/host-contract.md)。

另已完整恢复 3220 字符的 WebSocket/`Pigeon.Msg` hook 脚本，旧/当前构建逐字节相同，仅做语法检查。它通过 WebView2 桥投递 `{source:'ws_intercept',data,dataType}`，但当前主页面及 frame 的 WebMessage 回调把原字符串直接交给 `ParseChatMessage`，后者没有解开这个封装，不能识别该 wrapper。因此 **hook 脚本文字存在不等于这条宿主闭环已通**；上述 CDP 主链独立于该缺口。Qt 也没有现成的 WebView2 桥，不能直接粘贴执行。恢复文件、字段出处和兼容缺口见[入站恢复报告](../temp/onedesk-rea/ingress-recovery/README.md)。

当前最强静态字段路径是 Pigeon payload 的 `root.serverId` → 独立 `PlatformMessageId`；旧通用 `MessageId` 会回落到 client ID/GUID，空角色默认客户，店铺不符仅记警告，不能照搬这些推断。二进制解析分支没有独立赋 `PlatformMessageId`，当前抖音解析及宿主链也未发现机器人/抑制属性的直接赋值，不能声称未知机器人或历史来源已被保守阻断。后续须先显式解开传输封装，绑定 owned page 与已核验的官方店铺/客服，核对会话、客户和 server ID，跨通道去重、建立逐会话基线，再进入队列及人工/bot 抑制判断；未知分支留在诊断层。分层输入、拒绝分支和发送边界见[独立实现契约](../temp/onedesk-rea/ingress-recovery/implementation-contract.md)。本轮未在真实页面安装恢复 hook，当前产品仍为每店已选会话观察；后续只读观察在本次验收结束、profile 锁释放后按既有授权独立进行，与指定单次发送许可分开。

## 历史阶段：2026-10-22 单次验收状态

已修正 QA 监视器的终态报告：SDK 模式在尚未尝试前因页面、会话或绑定变化而永久退休时，报告 `stopped / test_context_retired_before_attempt`，不再一直显示等待；已经提交的任务仍按原流程继续核对回执。本次变更只涉及监视器，不改变会话锁定、历史基线、JVE 或发送条件。验收、诊断、真实 reader 集成及终态回归统一 **59/59** 通过（5.246 秒），日志 `temp/onedesk-rea/qa-state-final-check.log`；与先前 57 项存在包含关系，不相加。

用户确认前一次锁定后操作过“切换客户／刷新／停止或关闭”，该现场已正常退出、0 次尝试、许可未消费。当前窗口沿用同一原授权和未消费许可重新显式锁定；日志确认 `pin_phase=locked`、`baseline_ready=true`，没有因看不到提示而重新发放许可或补发历史消息。

用户随后从买家端发来新的指定文字，并确认“新消息已出现，平台机器人已回复”。当前日志仍是 0 次尝试、许可可用、会话锁定和基线有效，但最新消息不满足待回复条件，没有调用本软件的 JVE 或 SDK。这与用户确认的已有平台回复一致；当前 reader 并未独立识别该出站回复一定来自机器人，来源判断依据用户现场确认。因此这次没有验证 SDK 发送失败或成功，下一步先处理测试买家的平台自动回复冲突，再在有效锁定和基线下验收一次新的指定消息，不放宽已有回复的防重复条件。脱敏观察记录见 `temp/onedesk-rea/sdk-platform-bot-preemption-20261022.json`。

用户已关闭当前测试买家的平台自动回复。随后再次核对会话仍锁定、基线有效、0 次尝试且许可可用，才通知买家端发一条新的指定消息；用户发送后，QA 最后快照变为身份/消息未核验的空帧并永久停止，进程随后以退出码 1 结束。用户明确确认窗口自行消失，没有把这次现象归因于用户切客。旧日志没有 traceback 或可识别的退出原因，附近 Windows Application 1000/1001 事件未找到匹配；这些只能说明现有证据不足，不能证明没有原生故障。现场、原加载源哈希和未消费许可摘要已保存为 `temp/onedesk-rea/sdk-qa-unexpected-exit-unused-20261022.json`。本轮仍是 0 次 JVE/SDK 尝试，不补发、不替换许可。

已补齐两类独立诊断：QA 输出原 reader 的固定码、身份/文档字段存在性和触发退休时的布尔守卫；缺失字段为未知，不能当作已证明身份发生变化。运行诊断记录固定 Qt 严重级别、renderer 终止和应用退出阶段，并可单独保存不含局部变量的 Python 故障堆栈。默认不替换 Python 异常钩子，保留 PyQt 的默认异常语义；不输出客户正文、真实标识、令牌或完整网址。这些变更不改变退休、启用、历史基线、JVE 或发送条件。

新增 `scripts/run_reception_readonly_diagnostics.py` 复用同一已保存登录，关闭自动回复控制器及身份巡检；正文、标识和网址在 renderer 内移除后才回到 Python。实测 90 秒、82 帧、请求超时 0、退出码 0、宿主锁释放；最初 4 帧尚未核验店铺账号，之后 78 帧账号及保存绑定匹配，初始聊天结构也逐步就绪。生命周期日志未记录 Qt 严重消息或 renderer 终止。本次没有要求发送新的买家消息，没有复现原自行退出，不能据此宣布崩溃根因或真实发送已经修复。证据：`readonly-runtime-observation.json`、`readonly-runtime-lifecycle.jsonl`、`readonly-runtime-run.log`，均位于 `temp/onedesk-rea`。

产品提示也已落地：仅当完整同会话快照、账号和真实消息尾均已核验，且最新官方消息确为店铺侧出站时，显示“已检测到店铺侧后续回复，本轮跳过以免重复；继续等待新消息”。不会仅凭不可回复状态声称平台机器人。运行诊断的后续复核还补齐了启动中途报错、清理抛错时恢复诊断 hooks 的边界；这是诊断生命周期修复，不能当作旧自行退出的根因修复。上述提示、原生控制器、QA 全流程/尾部/退休诊断、运行诊断、只读采样及生命周期统一局部回归 **141/141** 通过（21.212 秒），日志 `temp/onedesk-rea/runtime-and-qa-unified-check.log`。与前述 59、50、15 等局部运行有包含关系，不相加，也不当作全仓测试。

之后已沿用原授权和实际可用的同一许可重开验收；`sdk-authorized-resume-3-20261022.json` 固化本轮 26 个已复核文件哈希，运行日志 `sdk-authorized-qa-resume-3-run.log`。启动未启用、未锁定、0 次尝试；生命周期诊断已启用且 Python 异常钩子关闭。当前先等待用户选择自己的测试会话，再由桌面辅助功能操作明确的锁定按钮并核对基线；不以窗口出现或旧测试文字作为发送资格。

完整旧构建静态盘点及证据：`docs/ONEDESK_FULL_FEATURE_MATRIX_20261021.md`、`docs/ONEDESK_AUTO_REPLY_REA_20261021.md`。未使用 OneDesk 云账户、付费接口或凭据。

## 历史阶段：2026-10-22 currentRoot 修复与当时验收边界

本节接续上述现场记录。最近一次锁定仍由原守卫拒绝：模型 5 条、已接纳渲染消息 4 条、距底部 0、尾部匹配，但 `render_pending=true`；当时 0 次尝试、无提交、原许可未消费。该快照已封存为 `temp/onedesk-rea/sdk-pin-rejected-render-pending-20261022.json`。随后 root 通过原窗口的 Alt+F4 正常关闭，进程退出码 0，未重试发送。

独立 currentRoot 只读诊断随后取得 80 帧，其中 76 帧账号及当前根证明有效，64 帧证明附着 list Fiber 属于旧分支、alternate 属于当前分支。它核实了“DOM 上附着的 Fiber 指针不一定是当前已提交分支”这一源码缺口；但本轮旧 reader 的 `render_pending` 为 0 帧，稳定帧中的附着/当前 data 数组也相等，**没有复现上次锁定拒绝**。因此先前 5/4 拒绝的具体根因和更早退出码 1 的自行退出根因仍未确认，不能从这些结构统计倒推。只读诊断正常到期退出 0 并释放宿主锁；未要求买家发送新消息。汇总见 `temp/onedesk-rea/fiber-current-diagnosis/before-reader-fix-summary.json`。

正式原生 reader 已改用经过完整、有界 currentRoot 前向遍历证明的 list/message 路径；没有按 DOM 内容或消息 ID 相似度选择分支。消息模型仍须属于同一当前 data 数组，同官方 ID 的另一模型对象仍拒绝；账号独立只读核验和默认 `read_only` 行为保留。该修复不放宽最新位置、未回复、历史基线、身份、输入框或发送守卫，也不证明全店消息队列已经接入。

本轮正式局部回归 **219/219** 通过（58.459 秒），日志 `temp/onedesk-rea/current-fiber-qa-final-check.log`。首次运行命令曾因测试模块名拼写错误在导入阶段失败，更正名称后已完整复跑通过；该命令错误不作为产品运行故障。219 项与前述回归范围存在包含关系，不相加，也不当作全仓测试。

SDK 验收面板现提供可见的 `Ctrl+Alt+L` 窗口内快捷键，真实 `QShortcut` 使用 `WindowShortcut`，激活后仅调用原锁定按钮的 `start.click()`。按钮禁用时不产生新的锁定请求，仍经原 `lock_current_test_conversation` 的完整只读核验及基线流程，不绕过许可或启用条件。新增真实 Qt 键盘事件回归 **3/3** 通过，已包含在本轮 219 项中：通过帧到达前不启用、不占用许可、不调用 JVE/发送；有效帧只建立历史基线；重复按键、不合格帧及其他活动窗口均不能绕过限制。

截至本节追加时，currentRoot 修复及快捷键已通过源码复核和离线回归，**尚未进行修复后的现场单次验收**。后续现场结果另行追加；当前不能标为真实发送或送达成功，也不会补发历史测试文字。

随后新版 reader 完成独立 60 秒现场只读核验：49 帧、47 帧账号及保存绑定匹配、45 帧客户和会话字段齐全，已核验帧的 `render_pending` 均为 false，进程到期退出 0、宿主锁释放。没有取得消息尾部证明（尾部就绪 0 帧），不能据此称基线可用。此入口没有自动回复控制器、JVE 或发送；证据单独保存于 `temp/onedesk-rea/fiber-current-diagnosis`：`postfix-observation.json`、`postfix-summary.json`、`postfix-lifecycle.jsonl` 和 `postfix-run.log`，旧阶段证据保持原样。

之后沿用原授权及仍未消费的同一许可打开第四轮 SDK 验收窗口，31 个已复核文件的 manifest 在启动时核对通过，启动未启用、未锁定、0 次尝试。`temp/onedesk-rea/sdk-authorized-resume-4-20261022.json` 记录授权原哈希与本轮 manifest，运行日志为 `sdk-authorized-qa-resume-4-run.log`。当前等待用户选择自己的测试会话并滚到最新位置；我方再用正常窗口快捷键请求锁定并从日志核对基线，未要求再次发送买家消息。

用户随后确认自己的测试会话已就绪。Sky 能识别真实验收窗口与锁定按钮，但正常快捷键及重新激活后重试均未产生请求（`pin_request_count=0`）；点击返回 `coordinate input geometry is unavailable`。这说明离线 Qt 快捷键测试通过，尚不能当作此现场自动操作成功。已请求用户在同一窗口手动点击一次锁定按钮，未要求新买家消息；当时仍未启用、0 次尝试、原许可可用。脱敏证据：`temp/onedesk-rea/sdk-resume-4-native-control-untriggered-20261022.json`。此处是桌面输入工具的现场阻断，不是许可不足，不通过新增控制路径绕过。

用户手动点击后，第四轮真实日志已确认 `pin_phase=locked`、`armed=true`、`baseline_ready=true`，11 项锁定检查全部通过，0 次尝试、实际许可仍可用。当前已有店铺侧回复，因此标准化快照的 `is_latest=false`（它还要求最新入站等于最后一条消息）；这与原始页面的底部及尾部证明是不同字段，不能把旧出站当作待回复入站。旧指定测试文字已建立历史基线，不回补。随后才请求买家端新发一条同样的指定文字，仍只使用原授权的一次固定候选并经过真实 JVE。封存：`temp/onedesk-rea/sdk-resume-4-pin-baseline-ready-20261022.json`。截至封存尚未调用 JVE/SDK，未验证送达。

用户从买家端发送新的指定消息后，第四轮实际结果为 `passed / platform_outbound_id_confirmed`，`attempts=1`、`jev_available=true`、`may_auto_send=true`、`candidate_unchanged=true`。日志先记录 `SDK_SEND_DISPATCHED / SENT_UNVERIFIED`，再经过独立读取确认新增官方出站 ID 后升级；没有将 SDK 提交直接算成功。确认要求同店铺/客服/买家/会话和文档代际、原入站不变、排除全部历史模型 ID、唯一新增的官方文本出站且正文等于指定候选，并为当前末尾消息。

本次候选仅为事先审阅的“在的，有什么问题直接说。”，真实 JVE 放行后仅提交一次。完成后 `armed=false`、上下文退休，磁盘许可记录已消费，不会重试或重新发放许可。31 个实际加载源文件哈希与启动复核一致，独立只读审阅也核对了状态时序及确认语义。证据：`temp/onedesk-rea/sdk-resume-4-passed-20261022.json`、`sdk-resume-4-pass-milestones-20261022.json`、`integrated-code-manifest-resume4-at-pass.json`。这是固定候选的真实 JVE/SDK 验收，不是 DeepSeek 实时生成验收；用户买家端是否收到仍单独核对，不将平台出站确认表述成买家已读。

用户随后直接回复“已收到这句回复”（`call_7ab88a4c17ac4b1db07fefcee9ec97cb`），买家端收件得到用户确认，已追加到本轮结果证据。该反馈证明收到指定正文，不延伸为买家已读回执。之后通过原窗口 Alt+F4 正常退出，进程退出码 0、生命周期诊断正常关闭；原许可已消费且没有再开验收。下一步仅将已验证能力接入正式工作台、验证默认暂停和能力变更必须重新显式开启，不继续执行真实消息测试。

## 历史阶段：当前会话生产接线与暂停核验

`core/reception_profiles.py` 以纯函数为有效、已核验的抖音店铺/客服绑定生成独立 SDK profile 副本；未核验抖音仍只读，拼多多仍无原生发送器。它不认证账号、不读取页面、不改 registry，也不依赖 QA 许可。`DEFAULT_PROFILES` 继续只读，供诊断和显式工具使用。`NativeReceptionUI` 仅在默认 factory 分支改用 `ProductionNativeAutoReplyController`，自定义 factory 及 QA 的原路径保持。

正式控制器每次显式启用时，把同一次验证后的绑定和 profile 冻结在内存中；实际页面请求仅取冻结副本。新读取的配置只用于撤销判断，不会在请求中途替换发送能力。tick、请求、回调和发送授权都检查变更；账号标志被撤销但 ID 未变、profile 变更或只读观察升级为可发送时，必须先暂停、撤销旧候选，用户重新显式开启后才能采用新能力。已提交结果不明仍保持 `SENT_UNVERIFIED` 且不重发。进程启动不恢复 `_armed`，正常回复仍使用原 `ReceptionReplyEngine` 的店铺知识/策略 → DeepSeek → JVE 路径，没有把验收的固定候选写入正式回复规则。

独立审查用离线假传输复现了“provider 在守卫与实际请求之间短暂变化”的问题，新增两条回归先失败、冻结修复后通过；实际传给页面的能力现在与显式启用时一致。正式生产回归 11 项已包含在最新统一定向回归 **343/343** 中（75.196 秒），覆盖正常基线/候选/确认、撤销、迟到回调和未知结果；日志 `temp/onedesk-rea/production-reception-final-check.log`。与前述 219、85、11 等运行有包含关系，不相加，也不当作全仓测试。后续没有再次运行真实消息测试。

已通过真实 `app.py → MainWindow` 启动完整工作台，未使用替代页面。桌面辅助功能读到“多多智能客服”窗口、正式设置/AI 配置入口、DeepSeek/JEV 0.70 流程、当前账号核验通过及“值班中 0”；本轮未点击启用开关。启动日志完成真实业务视图初始化，未出现 Python traceback。启动时会正常加载平台页面并进行账号只读核验；这不是离线预览。记录见 `temp/onedesk-rea/production-workbench-launch-20261022.json`，40 个复核文件的哈希在启动前核对通过。窗口保留供用户查看。

该阶段尚未接入全店会话队列；后续正式 V3 入口见末节。拼多多及其他平台同等发送能力、全部 OneDesk 学习/质检/运营扩展和 DeepSeek 实时生成的真实发送仍未分别验收。会员最终改订阅制、最后实施。单次固定候选的成功不作为上述缺口全部完成的证明。

## 历史阶段：未选中会话取证及正式缓存观察层

本轮沿用已有登录，未要求新买家消息、未调用 JVE 或发送。首轮有界读取正常结束，5 帧、前后账号与保存绑定核验通过、6 个已加载缓存组，但当时没有当前选中会话证明；它只能说明样本结构，不能标为未选中会话。对应源、schema、结果和执行 manifest 已保存在 `temp/onedesk-rea/queue-lifecycle-20261022/first-capture`。

第二轮改为等待严格的当前选中证明，7 帧后完成，退出码 0、宿主锁释放。当前帧有 21 个缓存组，仅采样 4 组、16 条，4 组均不等于已核验的选中会话；16 条的当前模型 backing 可读，模型 conversationId 与所在组键全部相等。消息 Map 键及节点 identifier 与模型 serverId 则各有 16 次严格不相等；没有证明这些缓存键具体是 client ID、model.id 或其它含义。后续只能读取模型自己的 serverId 候选，不能拿缓存键替代平台消息 ID。结果见 `selection-summary.json`；有限、截断的缓存样本仍不证明实时事件、最新未回复、历史/机器人来源或全店覆盖。

新增 `core/reception_ingress.py` 是独立 Pigeon 输入只读归一化：验证 scope 和代际、严格解封装、显式来源/角色/字段冲突和逐层 UTF-8 字节预算。未知历史和自动来源保留 None，不把未验证提示的 false 当作已知非机器人。它尚未连接实际传输、旧 Inbox 或生成任务；正式与只读诊断相关回归 **37/37** 通过。本目录新采集器/探针独立 **26/26** 通过，两组与此前 343 项分开记录，不相加为全仓结果。

已进一步实现正式的缓存观察路径：`core/reception_douyin_cache_reader.js` 仅取当前 own-model 的 serverId/conversationId，双重初始化检查、官方路由、32 组×32 条和操作预算；不执行平台 getter、解析引用或用初始快照补值。`core/reception_cache_observer.py` 严格归一化，并在 RAM 内最多保留 4096 条、16 个 scope；首次发现只表示缓存观察，冲突不覆盖，饱和不自动淘汰再计数，所有记录不可调度。

`ui/reception_cache_observer.py` 绑定现有 browser、实际 page/profile、官方账号与本地文档代际，一次 JS 完成独立账号 pre → 读取 → post，再按白名单投影。仅候选 ID 进入本地 RAM，UI 和日志仅固定计数；不读客户正文。刷新、换页、账号失效、超时、迟到回调或关闭会清旧结果。组件默认不运行，仅正式 MainWindow 显式启用；QA/诊断入口默认不安装。正式接待左栏显示“会话缓存”的读取范围和只读状态，原生选中客户、滚动、输入、自动回复开关及当前会话的 DeepSeek/JVE 路径独立保留。

这条新路径不连接 Inbox、生成、JVE 或发送器，不将 first-seen 当作实时新入站。完整跨会话自动接待仍需补齐事件/客户归属、方向、历史和机器人来源、完整业务基线及目标会话发送条件，当前不能宣称 OneDesk 全部功能已完成。

最新统一定向回归 **139/139** 通过（36.466 秒），覆盖新 reader/核心/桥/控制器/真实 NativeUI 接线及原生接待、导航、生产暂停保护、店铺管理、模式隔离和启动配置；独立交叉复核 **48/48**（19.288 秒）是其中的子集，不相加。Node 语法及 Python 编译通过。审查发现并修复了新 UI 在店铺记录为空时的异常，新增实际状态槽回归。第一次统一运行有 1 项临时 registry 的 `os.replace` 遇到 WinError 5，外部占用者未证明；容量测试将不必要的 38 次临时写收敛为一次真实批量写，未修改正式 registry、未吞异常，最终完整复跑通过。首轮失败日志也单独保留。

53 个已复核文件在启动前哈希匹配，之后通过真实 `app.py → MainWindow` 恢复正式工作台；本轮没有额外买家测试、模型请求或发送请求。桌面辅助功能已读到当前账号核验通过、值班中 0、原 DeepSeek/JEV 0.70 流程，以及新状态栏的 **21/21 个已加载缓存会话、只读、部分读取**。这表示组计数读取到全部已加载组，但消息采样仍不完整，不能写成全店或实时覆盖。启动日志完成业务视图初始化，未见 Python traceback；窗口保留运行。证据：`temp/onedesk-rea/production-cache-workbench-observation-20261022.json`、`production-cache-workbench-start.log`、`cache-observer-unified-check.log`、`cache-observer-independent-review.log`。

## 历史阶段：缓存续读与覆盖修复

后续审查用 5 个合成反例证明：上一版每次都从 Map 开头读取前 32 组、每组前 32 条。在顺序稳定时，后面的组或新追加到后段的条目可能持续遗漏；店铺层面的轮询游标不能修复组内遗漏。见 `temp/onedesk-rea/cache-semantics-20261022/coverage-contract.md`。为更新会在轮询时读取的源码，旧开发工作台已正常关闭、退出码 0；未清登录或改店铺资料。

正式工作台改用 v2 持久续读：每个已有 owned page 的自有、可清理状态槽保存原生 Map iterator，绑定唯一随机 token、实际 root/info/groupMap 与本地文档代际。最多 32 个 active 组，每组一个有限 chunk；初始组数/消息数作为本轮步数上限，持续追加不无限延长当前轮次。预算耗尽前预留完整条目读取和尾部核验空间，不在 native NEXT 已推进后丢掉未处理条目；未完成 chunk 跨批续读，已完成 chunk 的 active 前缀让位给未处理组。没有把 Map 尾部称作最新消息，没有替换平台 getter、业务方法或事件。

renderer 每次仍做独立账号 pre → cache read → post，Python 再核 held page/profile、registry、文档代际、deadline 和 scan 的 pass/batch 单调性。相同批次重放不重复计数，倒退/内容冲突会撤销本轮；超时、账号失败、刷新、换页和 dispose 只 best-effort 清理本软件 exact-token 状态槽，旧 token 不覆盖/删除新 token。组件构造时冻结 reader/account 源码，运行中的游标不会热切到正在修改的文件。清理后的公开 retained/first-seen 计数归零，不留下旧读数。

v2 只增加固定扫描进度，空批次也可以表示合法的本地遍历进展；v1 单帧诊断接口保持兼容。UI 显示“已扫描 X/Y 个 · 只读 · 续读中/本轮结束”，截断仍显示“部分读取”。完成只表示本地有限遍历计划结束，不是平台同步结束、完整消息历史或实时接待基线；动态删除/重插、作用域中断、不透明字段及超过支持上限仍不承诺完整覆盖。极重的 active 组也会推迟后续组，不承诺每会话每 10 秒或全店低延迟。

统一定向回归 **174/174**（39.638 秒）通过，独立子集 **82/82**（21.982 秒），Node/Python 语法检查通过。覆盖稳定 33 组×33 条的 1089 个候选 ID 最终可达、预算断点完整性、低预算下两个长组都取得进展、无效前段后仍可观察第 33 组、追加不扩大初始 quota、源变化、账号后核验失败和旧 token 清理隔离。测试中的 ID 均为合成数据，没有真实买家消息或发送。日志：`cache-semantics-20261022/continuation-unified-check.log` 与 `continuation-independent-review.log`，均位于 `temp/onedesk-rea`。这些测试有包含关系，不相加为全仓结果。

本轮也定向复核了 REA / 既有页面来源：conversation 的 buyerId/serviceEntityId 以及 message.sender 存在当前字段线索，但相等关系尚不能直接认证方向、店铺归属或机器人来源；computed canReply/latestBuyerMessage 等没有被执行。逐会话客服分配、业务历史基线及跨会话发送资格仍未完成，新扫描器不进入 Inbox、DeepSeek、JVE 或发送器。来源与后续分界见 `cache-semantics-20261022/source-contract.md`、`reception-eligibility-contract.md`。

上述源码复核后，53 个文件在启动前哈希匹配，已重新运行真实 `app.py → MainWindow`。桌面辅助功能读到账号核验通过、值班中 0、原 DeepSeek/JEV 0.70 流程，以及 v2 标签“已扫描 21/21 个 · 只读 · 本轮结束（部分读取）”。这证明正式页面在运行新扫描层，不延伸为实时新消息、所有历史消息或全店接待已完成。启动日志业务视图初始化完成，未见 Python traceback，观察时源码哈希仍匹配；窗口继续保留运行。证据：`temp/onedesk-rea/cache-semantics-20261022/continuation-workbench-observation.json`、`continuation-workbench-start.log`。本轮未请求新买家测试消息、模型生成或真实回复。

## 历史阶段：原数据库共享与优先运行 AI（2026-10-22）

用户明确“多多智能客服现有数据库”，因此知识查询复用当前 `database.db_manager.db_manager.Session` 和 `temp/channel_shop.db`，没有建立第二套业务数据库。原有自动回复幂等账本保留其职责，不迁移稳定发送状态。本轮没有复制、修改原库知识或客户记录。

“店铺 AI 配置”增加显式知识来源选择，标签带平台、店名、官方店铺 ID，避免同名误选。保存只持久化原库内部店铺 ID、渠道及官方店铺 ID 的三元引用；每次读取都重新验证。默认仍仅查本店，未选择时不猜测其他店；来源失效、读取失败保留选择和草稿，不自动换库。复制偏好不会复制知识来源，保存变更暂停受影响店铺。真实新抖音店铺目前没有原库绑定，需要在此页明确选择来源；未选择时仍可根据当前消息处理通用问候。

引用其他店铺仅共享通用客服知识，不使用当前店商品 ID 去匹配来源店商品，不读来源客户、订单或历史会话。CS、元数据、场景各行自身的商品和 family 限制必须同时满足；另一条关联记录不能覆盖自身冲突。商品正文只从同平台同店精确商品记录取值；未建立商品映射的跨平台/跨店引用不使用商品专属内容。原始客服知识和通用元数据现在使用现有纯本地 ranker 检索，不初始化向量网络客户端、不执行数据库写入。

生产页面即使长时间未收到 `loadFinished`，现在可由既有 15 秒身份轮询，在独立确认文档就绪、官方聊天路由、同一持有 page/profile/代际及原保存账号完全匹配后恢复接待就绪。加载中的未绑定店铺不走此恢复；超时、刷新或账号变化使结果失效。该修复不会自动开启回复。

验证分层记录：

- 最终接待模块回归 **526/526**（104.538 秒），`reception-shared-database-final.log`；原生接待、主导航和启动整合 **55/55**（18.693 秒），`shared-database-app-integration.log`。两组是定向范围，不当作全仓测试。
- 原库来源 UI/配置定向 **23/23**；共享知识核心/引擎/配置 **67/67** 是上述范围的重叠子集，不相加。独立复核的 7 个商品冲突/来源变更/仅 SELECT 反例全部通过。
- 实际 Qt 外壳 1280×720/1600×900 预览通过；预览显式注入合成知识来源，不连接真实原库、账号、模型或发送器。图：`temp/onedesk-rea/integrated-shop-ai-preview.png`。
- 真实配置 DeepSeek → JVE 的合成测试一次通过，耗时约 3.91 秒；只保存调用次数、长度和结果布尔等元数据，未保存候选正文或思考内容。没有真实客户信息和平台发送器，结果为 `synthetic-generation-result.json`。
- 连续多轮生产控制器集成测试使用真实引擎/JVE 门禁逻辑及假模型、假传输：同一次启用可完成两个新入站及独立出站确认；重复消息不重复发，第三条被 JVE 拦截进入审核，人工草稿/暂停使后续任务取消。这证明持续机制的离线行为，不是现场连续发送验收。

以上日志和合成测试结果均在 `temp/onedesk-rea/reception-semantics-live-20261022/`。原单次真实 QA 许可已消费且保留，未重发或重新生成。在该共享数据库阶段，正式功能当时仍只处理每店已打开会话，独立目标基线尚未接为全店调度；后续正式 V3 工厂接入见末节。拼多多原生自动发送和其他平台仍需分别验证。

## 历史阶段：V1 全店调度与生产控制器适配

V1 最初新增 `core/reception_store_dispatch.py`：显式启用后等待独立证明的全店 cohort；只接收账号/文档/连接代际、消息 ID、客户/会话关联、方向、实时性、非历史和非自动来源均核定的买家事件。未知、缓存首见或缓存扫描结束不提升为新入站。每店串行、不同客户公平轮转，同客待处理连发合并至最新一条，旧 ID 保留去重；在聚焦前先读到同客新消息，只退休旧请求，不清其他客户队列，也不据新快照擅自入队新 ID。

新增 `ui/reception_store_production.py` 复用 `ProductionNativeAutoReplyController`：只有调度器持有的实际 ticket、独立 scope provider 和已开启的本次生产控制器同时满足才接收目标；检查保存 profile 路径、browser.session、held page/profile、账号、路由、完整文档 epoch、客户/会话、空输入和最新未回复。以已核 cohort 旧 ID 初始化独立目标基线，随后保留原回复引擎、JVE、预留、SDK、官方出站 ID 确认链路。无 ticket 时不会退回当前选中会话发送。

人工输入、账号/页面/AI 配置变化撤销旧任务。相同客户生成期间发来新消息会使旧候选失效，待新消息独立事件的票据接管；不会把读到的新文本直接当已核事件。提交结果不明时暂停全店并保留占用，既不重试，也不继续下一客；仅原控制器确认完成或明确未提交后才能释放。队列与去重记录有上限，满额暂停而不悄悄淘汰后继续。当前只为已核抖音范围提供合同，其他平台仍拒绝。

最终测试：接待范围 **555/555**（96.463 秒），`store-dispatch-reviewed-final.log`；core14+适配10 专项 **24/24** 及独立同范围终审通过，另有真实 `ReceptionReplyEngine`/`JevGate` 配合合成 DeepSeek/JVE 决策客户端及假传输的两客户闭环 1 项。上述 25 项与只读加载采样 22 项均包含在 555 项内，不相加为全仓结果。测试未调用真实模型、真实 JVE 服务、原知识库或平台。另行真实原库只读 smoke 为 7 SELECT、0 写入、上下文非空；它不调用模型或发送。

只读静态工具新增会话选择定义、DOM 行内部节点和 SDK `im.pigeonIM` 事件入口探针：对应 18、7 项合成测试通过，组合采集的语法与闭合投影 4 项通过。这些探针不点击、不调用 SDK、不安装事件 hook，所有调度资格仍 false；目前尚无本轮组合探针的真实定义结果。可选当前账号静态模式只在用户确认目标账号后获取定义，账号 ID 留在 renderer，原保存绑定匹配标志仍保持真实结果，不重绑、不启用业务。

此前 CDP v4 在原 profile 上只读运行，收到账号已核但绑定不匹配后正常退出 0、释放锁，0 条平台帧、0 条业务观察、0 生成/发送。用户随后说明同店同客服并已从买家端发送测试；该人类反馈不能替代程序所缺的实时事件证据，不再请求重发。正式客户端曾通过原 `app.py → MainWindow` 重开，启动日志确认窗口显示和延迟业务视图初始化完成，无 traceback；随后用户关闭客户端，释放原 profile 供本轮连续只读采集。当时全店功能尚未接正式 factory、未启用真实运行；后续接线已完成，但仍不将离线成功标为真实全店接待完成。

## 历史阶段：连续账号与接口核验

用户关闭客户端后，组合采集完成 84 个样本：前 7 个仍加载、身份未核；后 77 个独立前后账号核验、店铺绑定、客服绑定与当前引用稳定性全部通过。可选的当前账号静态模式始终未触发，没有替换保存身份。结果为 `store-contract-observation.json`，退出 0，宿主锁已释放。早先不一致只能保留为未复现记录，现有证据不足以断言其具体原因。

该阶段精确静态采集分别取得 `im.onMessage/init`、消息流 `subscribe/next/_subscribe` 及 buyerMap 选择包装器：消息流确实存在，但公开 `onMessage` 不返回订阅；底层定义有返回 subscriber 的结构，当时尚未实际订阅或验证清理句柄，选客 action 还只有 MST 包装器；后续已取得原始定义并完成真实订阅/退订烟测，见后文。`currentConversation` 所调用的 `getInfo` 包含取黑名单的业务分支，因此没有把它当被动 getter 执行。所有采集只输出脱敏代码结构，未进入模型、JVE、调度或发送。

原公开 chunk 数组为空后，显式复用了此前 SDK 诊断验证过的空模块 runtime callback，仅读 `req.c` 已加载条目对应的 `req.m` 工厂源，不 `require(id)`、执行工厂或选择客户。此操作会写入页面内存，结果如实记录 `hook_used/page_memory_instrumented=true`。首次因 90000 descriptor 预算不足撤销全批；修正后 v2 退出 0、释放锁、引用与账号前后核验通过，Acorn 8.15.0 在隔离的本地 `module.exports` 中解析，未增加 `window.acorn`。

`native-runtime-factory-contract-v2-observation.json` 的模块 435149 完整 `createUser` 定义证实：`pigeonIM.onMessageReceive(msg => this._message$.next(msg))`；批量更新另走 `_batchUpsert$/_conversationUpsert$/_messagesUpsert$`，消息更新和删除也有独立 subject。它不产生 `Pigeon.Msg` 包装，不能把回调伪装成旧 WebSocket 解析器输入。静态来源已经明确，但实时性、角色、历史/自动来源仍需实际回调验证。扫描中有 9 个超长工厂未解析，因此整批仍是 partial，不声称完整模块覆盖或唯一性证明。

同批在模块 960730 恢复了 `setCurrentTalkingBuyerId`、`setCurrentTalkingBuyerFrom`、`setCurrentTalkingBuyerByNewId` 和 `updateCurrentTalkingBuyerId` 的完整定义。低层 setter 会更新 messageBox 和当前 buyer；`ByNewId` 则先解出 buyer/serviceEntity 二元组，再调用三参局部函数。当时完整 `setCurrentTalkingBuyer` 入口还需恢复局部别名函数，不能用低层 setter 省略 serviceEntity；后续已恢复真实三参入口并实现 focus 适配器。

新增 `ui/reception_store_runtime.py` 串起可注入的实际消息源、聚焦适配器、全店队列和原生产控制器。该 V1 阶段默认无启用店铺，也尚无真实 source/focus factory；当时的来源合同要求独立证明实时入站、方向、会话关联、历史/自动来源、完整基线、代际及可清理性。暂停或重开使用独立本地 token 撤销旧回调；停止与释放期间的同步回调不能重新启用；结果不明保留占用且不重试。四个全店模块的定向测试 **35/35** 通过，其中新增 runtime 10 项使用合成消息源/选客器与假平台。新增 runtime 后的接待统一回归 **565/565**（99.540 秒）通过，记录为 `store-runtime-final.log`；35 项包含在 565 项内，不能据此称真实全店接待已经运行。

## 历史阶段：规范店铺身份、真实入站与选客进展

后续被动观察重新复现账号差异，并取得独立字段轴：165 个样本中，156 帧的 MST 业务店铺与客服都精确匹配原保存值；158 帧 Mona 店铺字段与 MST 店铺不同。Mona 字段当时仅为长度 2 的字符串，而 MST 业务店铺 ID 长度 9。由此定位为读取来源错误，不能归因于用户换店。`reception_douyin_reader.js` 和 `reception_douyin_probe.js` 统一读取同一当前 MST 根的 `shopInfo.id`，不再以 Mona 字段兜底；保存的 registry、官方身份和登录资料均未重绑。账号、reader、SDK 和缓存定向 **115/115** 通过。

新增的 `core/reception_douyin_focus.js` / `ui/reception_store_focus.py` 使用实际取得的三参 `setCurrentTalkingBuyer(buyer, serviceEntity, options)`，不调用省略服务实体的低层 setter。动作前核对精确缓存关联、规范账号、当前页面、空输入和无附件；nonce 在唯一一次选择调用前消费，之后只用原 reader 重读核验。取消、超时和迟到回调不会重选，不触发 handoff 或发送。**21/21** 离线测试及独立复核通过；尚未真实选客验收，空工作区仍拒绝，不能宣称首次来客已可自动接待。

新的真实被动监听在用户发出“全店接待测试2”之后收到 **1 条原生回调**。167 个采样中，158 帧独立前后账号与原保存绑定均通过，首个回调在观察开始约 104.8 秒出现。该消息有 own-data `serverId`（长度 16）、`ext.shop_id` 精确匹配、`ext.sender_role='1'`，两个 secure conversation 字段长度均为 110。实际对象的 `type` 是数字、`createdAt` 是对象；`conversationId`、`sender`、`originExt` 没有 own descriptor，尚未排除原型访问器，不能直接断言 SDK 对象完全没有这些成员，也不能直接套旧 Pigeon 字段或把 `type==='text'` 当既成事实。回调收到了不代表其 SDK→MST 关联、新旧边界和调度资格已经核定。

只读框架修复退出顺序：先请求并等待观察者清理回调，再退出和释放页面。真实清理结果为 `status=confirmed`、`callback_received=true`、`unsubscribe_called=true`、`cleanup_verified=true`；进程退出 0，宿主锁已释放。该修复的生命周期范围 **29/29**，Subject 观察脚本与 runner **30/30** 通过。此阶段接待统一回归 **597/597（107.893 秒）** 通过，补齐 runtime 选客器启停生命周期后为 **604/604（92.758 秒）**，原 runtime 10 项增加为 17 项；后者日志已另存 `canonical-focus-lifecycle-604-check.log`。各子集包含在统一范围内，不相加；临时 Subject 脚本的测试范围另外记录。入站证据为同目录的 `native-subject-observation.json`、`native-subject-cleanup.json`、`native-subject-lifecycle.jsonl`。本轮控制器不存在、没有模型调用或发送，来源仍不向调度器宣告合格。

无需买家重发的精确缓存采集随后在约 19.33 秒完成：18 个已加载组、90 条模型中，仅 1 条正文内部等于已发送测试标记。该模型的正式 server/会话 ID、所属 conversationMap 的买家 ID 均存在，模型会话、组键、conversation.id、两处 secure conversation 字段精确对应；serviceEntityId 和 ext.shop_id 都匹配当前规范店铺。消息类型为数值 1000，当前 MST `createTime` 为毫秒范围数值；不能据此反推上一回调 `createdAt` 的对象类型或同一原始 serverId。缓存 `sender` 未取得严格字符串，尚不能判定它与已提交渲染模型是否同形，不修改原 reader。当前方法定义另证实 `onMessageReceive → MessageReceive`、`onMessageUpsert → MessageUpsert`、`onBatchDataUpsert → ConvsAndMsgsUpsert` 的独立订阅枚举；仅消费者通道分开仍不等于已证明消息产生条件。此采集不订阅、不执行 getter、选择、pull 或发送。源码/投影 **5/5** 通过，真实采集退出 0、释放锁；结果与源码已保存在 `v1-subject-cache-correlation-*` 及对应 hash 侧车。

## 历史阶段：V2 监听注册切点与目标历史基线

现有全店调度路径增加显式 `nonreplaying_registration_cut`，与原 `complete_store_cohort` 两种模式分别校验。新切点必须来自独立核定的不重放订阅，`complete=False`、消息集合为空，不把空集合宣称为全店完整历史；只接受该注册序号之后的回调序号，布尔、缺失、越界、旧代际或切点前事件均拒绝。消息的新旧、自动来源、方向及关联证明仍逐条独立要求，未知不提升为合格。runtime 的 v2 闭合合同保留 `complete_cohort=False`，另要求切点资格；运行中改变合同或混入另一模式会暂停，v1 完整 cohort 保留原规则。

切点票据首次进入买家会话时，仍由原 reader 取得完整当前模型及正式 ID，严格要求票据消息恰在模型中且是最新未回复入站；只排除本次票据 ID，其余当前模型 ID 用于旧消息基线，再交给同一回复核心、账本、JVE 和 SDK，不用 wire 正文合成聊天快照。新消息取代旧目标、重复事件、平台/人工已回复、空输入和附件等原检查保留。调度器 17、生产适配器 13、runtime 20，专项 **50/50**，作者与独立复核均通过；包括真实临时账本、原生产控制器、合成模型/平台的两客链路，未调用真实服务或发送。该 V2 阶段 6 个源码/测试文件冻结时，尚未连接真实 source、MainWindow 或启用店铺；不能将此旧接线状态用于描述后续 V3。

6 文件冻结后的接待统一回归 **613/613（163.971 秒）** 通过，日志为 `canonical-focus-finish-final.log`。代码 manifest 已更新至 84 个实际源码/测试文件，并分别记录真实 callback、账号匹配、实际退订和缓存匹配证据，当时全店实发及正式 factory 接入资格仍为 false；后续正式 factory 已安装，全店持续回复的现场验收仍未完成。该统一结果与此前 597、604 是连续版本的回归快照，不相加为全仓测试数量。


## 当前正式 V3 接线与监听验收（2026-10-23）

`ui/main_ui.py` 的正式 `MainWindow` 显式使用 `ui/reception_store_factory.py`，组合 `OwnedNativeStoreSource`、`StoreDispatchScheduler`、`StoreProductionNativeAutoReplyController`、`OwnedStoreFocusAdapter` 与 `StoreReceptionRuntime`。NativeUI 的其他默认/自定义 QA 构造路径不冒充该正式全店工厂。构造与启动仅 preflight，自动回复默认 Off；只有用户显式开启后才按账号、持有 page/profile、完整文档代际及原保存绑定启用本次运行。UI 开关表示 runtime.enabled；只有 source 启动确认、V3 baseline 到达且调度器 READY/运行中才计 runtime.ready和值班。启动失败不另外恢复当前会话发送器或旧 consumer。

显式合同为 `owned_store_sdk_delivery_v3`：`delivery_origin=sdk_message_receive`、`history_semantics=not_cache_pull_upsert`、`freshness_semantics=callback_after_registration`、`automation_semantics=exclude_merchant_echo_system`。完整历史 cohort 为 false，使用独立注册切点；只接收切点后序号、严格当前 MST 关联及已加载正式 ID 排除证明。可能有断线后的离线补投，不认证消息创建于启用后或买家是人；旧 realtime/history/nonbot 强布尔不会被伪填为 true。V1/V2 仍按各自旧合同校验，不能混用 V3 事件。缓存扫描本身继续只读且不可调度。

每店一个 active job，保留真实 sid、官方消息 ID 与原账本；跨目标公平处理、同客连发合并和序号高水位均已接入。选客使用恢复出的真实三参入口，动作后仍用原 reader 重核目标、最新未回复和空草稿；无可核当前会话的空工作区仍拒绝，不宣称首客自动接待已支持。生成/JVE/发送复用原链路。人工输入、身份/页面/配置变化使任务失效；提交后结果不明保留占用并暂停，不重发、不转备用发送通道。

现场监听证据分两轮记录：

- 首轮 preflight/startAck/V3 baseline 为 true，ACTIVE 约 3.45 秒后 `SOURCE_UNVERIFIED`，实际退订已确认。该轮没有足够失败 header 证据，根因不能确定；保留为历史失败，不以第二轮成功倒推。
- 第二轮 `v2-native-store-source-smoke.json`：preflight/startAck/V3 baseline 均 true，同一订阅句柄 ACTIVE **33.14 秒**，跨过初始 30 秒 lease 并续期；停止时 `cleanupDone/cleanupConfirmed=true`，正常退出 0，宿主锁释放。入站 events、模型调用、sender 调用、controller arm 均为 0。它验证了这段真实监听与清理生命周期，未验证新消息资格、实际选客、动态生成或全店跨客持续送达。

最新统一回归为 **51 模块 680/680（110.633 秒）**。上一版 **618/618** 仅作历史基线；Source JS/Qt actor **44/44**、工厂/接线 **8/8**、导航/关闭 **4/4** 为各自专项，可能包含在统一范围内，不相加。历史 613、597、565 等数字仍仅表示对应源码时点。

当前可确认一次固定候选真实送达，以及新正式入口、监听续期与清理；**真实全店动态生成、跨客户持续自动回复尚未验收**。拼多多原生自动回复尚未适配，其他平台与商业/订阅模块仍后续实施。

### 正式启动后的二次同步修复

正式 MainWindow 的首次现场记录 `v1-store-live-workbench-closed.json` 复现了启动成功后 `INGRESS_SOURCE_CHANGED`，随后 preflight 连续报告 `INGRESS_CACHE_NOT_READY`；账号、文档及 Qt page/profile 核验仍通过。本轮没有入站、生成或发送，开发控制入口正常关闭了主窗口，退出 0。源码把缓存同步中的 true 标志和消息服务失效合并，导致正常同步会停止监听。

已将运行期缓存同步与消息服务身份分开：初次 preflight、订阅安装及最终注册切点仍要求初始化双标志 false；注册后只允许严格 boolean 的暂忙值，暂忙时保留同一订阅并续期，不关联或交付事件；恢复后继续原有精确关联。原 5 秒待关联期限、容量、已加载 ID 排除、账号/文档/引用变更阻断均保留。JS 26、Qt source 18 的组合 **44/44**，独立 JS 复核 **26/26**，最新统一 **680/680（110.633 秒）**。日志另存 `reception-regression-680-20261023.log`。上面的 33.14 秒只读结果属于修复前版本，不混称本次新代码的全店实发结果。

修复后已重新打开真实 MainWindow，复用原登录，由原 UI 按钮显式启用。现场观察到 source ACTIVE/订阅确认、runtime RUNNING/READY 和注册基线；独立工作区读取核验当前客户/会话、最新位置、空输入框、无附件和账号绑定。已请求一条新买家问候进行真实动态生成验收，原历史测试消息不回补，最终送达结果仍待平台官方 ID 及买家核对。
