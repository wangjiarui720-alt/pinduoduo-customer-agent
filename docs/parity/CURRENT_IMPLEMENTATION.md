# 观潮 Vutide Agent：当前实现与真实运行审计

日期：2026-10-26；轮次：第一轮，只分析。结论依据为本轮源码、当前进程/状态、只读数据库及带版本的历史证据。**没有改业务代码、重启客户端、发送测试消息或写业务数据库。** 转入本轮之前已经存在的未提交修复另列，不视为已验收版本。

## 1. 审计对象、版本与保护

| 项目 | 核实结果 |
|---|---|
| 用户指定目录 | `C:/Users/Administrator/pinduoduo-customer-agent` 当前仅见 `.git` 残留，`git rev-parse` 失败，没有可审计的完整源码 |
| 实际源码 | `F:/文档/ChatGPT/多多智能客服/pinduoduo-customer-agent`，不是 C 盘目录的链接 |
| 分支/HEAD | `main`；`7f49fcdeb8d283e65fb20619b512e1e227c78f21`，2026-10-08，`fix: validate refreshed sessions before online state` |
| 历史 | 仅找到两次提交；另一次为 2026-06-06 README。最新提交修改旧 PDD 登录刷新、base_request 和测试；没有证据能将它认定为当前双平台接待的“最后正常版本” |
| 工作区 | 基线有 5,445 条 Git 状态项：41 个跟踪文件修改、5,404 个未跟踪路径；重新读取原始porcelain确认41个未暂存、0个已暂存；Git跟踪文件112个。大量当前功能不在HEAD内，**只备份HEAD不足以保护现状** |
| 代码备份 | `evidence/source-baseline-20261026.zip`，568 个代码/构建/测试文件；SHA256 `a161ac7d591d1a1964dfd3f76a04ded5a3ea75a68d40a33ef73b5fc9a7518de5` |
| 保留范围 | 账号、登录 profile、配置 JSON、业务数据库、日志原地保留，不清理、不导入、不迁移。备份仅覆盖代码；不是业务数据备份 |
| 基线证据 | `evidence/baseline.json`、`git-status-start.txt`、`code-hashes-start.json`、`source-symbol-index.json` |
| 运行入口 | PID 50952，`scripts/run_integrated_reception.py`；窗口 `Vutide Agent`。入口强制切至自身 PROJECT_ROOT，再建立单实例、调试配置、工厂、app/DB/UI |
| 版本偏差 | 运行进程自 18:23 起未重启，随后 Python 源文件已有修改；部分 JS 为运行时读取。当前进程不等于磁盘最新源码，不能整体宣布“补丁已生效” |

本轮不创建修复分支、不提交混杂改动；已建立上述可靠代码备份。进入第三轮修改前应在此快照上建立独立 `codex/` 修复分支，并明确纳入哪些既有未跟踪业务文件。

## 2. 技术架构与实际启动路径

Python 3.11 + PyQt6/qfluentwidgets 外壳；Qt WebEngine 承载平台真实客服页；抖音通过自有页面的 CDP 文本/二进制消息源及模型核验接入；拼多多当前通过嵌入页原生数据接入。Node 子进程负责指定二进制解码。SQLite/SQLAlchemy 维护原业务数据库，另有原生接待账本、店铺注册文件及浏览器资料。

入口证据：`start_local.ps1:1-14`、`scripts/run_integrated_reception.py:21-69`、`app.py:86-125`、`ui/reception_store_dual_factory.py:5-56`。启动脚本顶部仍写“启动不启用自动回复”，但 `ui/native_reception.py:493-523` 已设置延迟 `start_on_launch()`；注释不再代表实际行为，应作为文档/运行契约差异记录。

```mermaid
flowchart TD
    Launcher[start_local / integrated launcher] --> App[原 app / 依赖注入 / 数据库 / MainWindow]
    App --> Native[NativeReceptionUI]
    Native --> Registry[每店注册信息 + 独立浏览器 profile]
    Registry --> Browser[平台真实聊天页面]
    Browser --> DY[抖音：CDP 文本及二进制源]
    Browser --> PDD[拼多多：嵌入页原生消息源]
    DY --> Composite[Composite source / 身份与范围核验]
    PDD --> Composite
    Composite --> Scheduler[内存 StoreDispatchScheduler]
    Scheduler --> Controller[StoreProduction / fresh snapshot]
    Controller --> Reply[ReceptionReplyEngine / DeepSeek / Jev 建议]
    Reply --> Guard[发送前目标与新鲜度检查]
    Guard --> Send[抖音 SDK / 拼多多原生输入]
    Send --> Confirm[官方出站或历史确认]
    Confirm --> Ledger[reception_auto_reply.sqlite3]
    Confirm --> UI[运行状态 / 界面]
    Legacy[旧 PDD Channel / Titan / Message] --> Inbox[MessageInbox / ChatRecord / Decision]
    Inbox --> Workspace[旧工作台 / 聊天学习 / 日志]
    BusinessDB[原知识库 / 店铺 AI 设置] --> Reply
```

图中没有画 `Composite → MessageInbox` 连线，因为当前默认嵌入式路径未找到这个持久化调用。旧链与新链并存不能解释为两条都在处理同一批消息。

## 3. 功能入口与业务模块全量目录

逐项功能、UI 入口、业务文件、连接状态与证据详见 [FUNCTION_INVENTORY.md](FUNCTION_INVENTORY.md)。它涵盖当前主导航、原生接待、店铺登录/删除、AI 配置、回复策略、商品知识、聊天学习、关键词、评价恢复、补偿建议、日志、平台原生订单/工单、商业功能与额外平台。

关键功能分组：

| 功能组 | UI/启动入口 | 业务实现与真实数据源 | 当前闭环边界 |
|---|---|---|---|
| 店铺添加、扫码、切店、删除 | `ui/native_reception.py`、店铺管理/向导 | `core/embedded_sessions.py`、`ui/platform_browser.py`、独立持久 profile、平台账号核验 | 三个账号当前 verified；未在本轮重做扫码/删除/重开 |
| 多店接待与恢复 | `ui/reception_fleet.py` | composite source、runtime、scheduler、identity/source epoch | 两抖音运行、拼多多因未知发送停止；不能称全店完成 |
| 抖音实时消息 | `ui/reception_store_dual_factory.py` | CDP transport、binary decoder、官方模型 join | 有当前运行与历史送达；完整断线补接覆盖率未知 |
| 拼多多消息 | 同一工厂中的 `OwnedNativeStoreSource` | `core/reception_pinduoduo_native_ingress.js`、页面 chatList、只读历史核验的新改动 | 不等同于旧 Titan/MessageInbox 渠道；当前店停止 |
| 待回复补接 | `ui/reception_pending.py`、runtime | 抖音 pending 模型扫描；拼多多原生源扫描已加载候选 | “候选零”不等于平台积压清空；未知/卡片/分页必须单独列 |
| AI 回复 | `ui/reception_auto_reply.py` | `core/reception_reply_engine.py`、原 CustomerAgent/LLM 配置、原知识库 | DeepSeek 生成已有链路；商品/订单事实与 PDD 历史未完整输入 |
| Jev/JVE | 回复引擎及辅助面板 | `Agent/CustomerAgent/custom/jev_gate.py` → `jev_client.py`；`Decision/` 为独立旧决策模块，当前新链连接未证实 | 影子分析/建议；不执行电话、退款、补偿，低分不充当发送门禁 |
| 发送与确认 | `ui/reception_store_production.py` / `ui/reception_auto_reply.py` | 抖音原生 SDK；PDD 页面输入及官方历史；独立发送账本 | 未确认保持未知且不重发；当前 PDD 无自动恢复闭环 |
| 知识库与商品资料 | 主导航知识/商品页 | 原 `temp/channel_shop.db` 与知识检索服务 | 已有资料；当前 snapshot 未提供 goods_id/订单事实，不能保证商品专属命中 |
| 聊天学习、旧工作台 | 主导航学习/工作台 | 原 ChatRecord / MessageInbox | 当前原生消息没有写入这两表的桥接，旧能力不能自动覆盖当前会话 |
| 评价恢复/补偿/关键词 | 原业务页面 | 现有规则、策略与审核记录 | 各自有实现，不能等同 OneDesk 同名/近似功能；外部执行与当前链连接另验 |
| 平台订单、商品卡、工单、留言 | 嵌入的真实客服页面 | 平台负责显示、权限与人工操作 | “页面能看到”不表示 AI 已获得事实或本产品能自动执行 |
| UI 外壳 | `ui/main_ui.py`、`ui/native_reception.py` | 当前 OneDesk BAML 证据与 Qt 布局 | 已对齐部分尺寸资源；没有本轮逐像素全页验收 |

## 4. 数据来源、存储与跨模块依赖

| 存储/来源 | 职责 | 本轮只读发现 |
|---|---|---|
| `temp/channel_shop.db` | 原店铺/知识/MessageInbox/ChatRecord/Decision 等 | 表存在不是新链已入库的证明；只读结构见 `evidence/business-db-structure.json` |
| `runtime/embedded_sessions.json` | 当前独立店铺会话、账号绑定、AI/接待偏好 | 三店，未清空；账号与登录资料不复制到报告 |
| `runtime/embedded_sessions.directory.sqlite3` | 店铺目录辅助存储 | 与发送账本/原知识库分工不同 |
| `runtime/embedded_profiles/` | 每店 Chromium 登录、缓存及原平台页面 | 不枚举/导出 Cookie 或 Token |
| `runtime/reception_auto_reply.sqlite3` | 当前原生接待去重与发送状态 | 本轮只有 `reception_messages` 表，尚未初始化新回执表；仅3列无正文/完整原发送上下文 |
| 页面已加载 cache | 当前会话、目标模型、原生列表 | 不等同完整服务器消息历史；已加载覆盖不能推成全店覆盖 |
| 平台官方历史/SDK | 发送确认及部分消息证据 | 页面乐观追加、HTTP 200、SDK 调用本身都不足以单独证明买家收到 |
| DeepSeek/Jev | 模型与建议外部服务 | 有既有配置/调用实现；本轮不展示密钥、不发送新模型请求；服务端内部实现 UNKNOWN |

只读聚合：MessageInbox 6,884 行、ChatRecord 9,398 行、Decision events 4,012 行、客服知识 1,317 行、商品知识 250 行。数据可能包含历史/测试记录，**不能当作本轮真实接待次数**。原库最新时间字段原样记录：MessageInbox `2026-10-25 14:15:13.866383`；ChatRecord `2026-10-26 03:41:21.345138`；Decision `2026-10-21 15:54:47.205135`。未推测其时区，未将其直接解释为线上最后一次服务时间。

依赖：Qt 线程与自有 page/profile 生命周期；真实账号与消息归属；Node 解码器；原 DB/知识检索；现有模型配置及网络；平台页面/SDK 结构与权限。WinRT OCR 新依赖已写入工作区，当前客户端是否载入该新链尚未证明。

## 5. 五条端到端业务流程

完整调用证据和两平台差别见 [MESSAGE_PIPELINE_AUDIT.md](MESSAGE_PIPELINE_AUDIT.md)。以下是本轮结论，箭头不代表该步骤已经实店验收。

1. **登录**：registry 建立店铺 → 独立 browser/profile → 平台本人登录 → account probe 读取平台 shop/operator → verified → 接待源准备 → UI 状态。当前三账号认证成立；重启复用为既往用户确认，不是本轮重测。在线和能发送须分开。
2. **实时消息**：抖音 CDP 文本/二进制或 PDD 原生源 → scope/ID/角色核验 → 内存调度去重 → fresh snapshot。当前没有统一写 MessageInbox、未读库与旧工作台的完整后段。
3. **自动回复**：调度 → 目标关联 → 历史/知识/配置 → DeepSeek → Jev 建议 → 发送前复核 → 平台发送 → 出站确认 → 独立账本/UI。缺口：PDD 单条 snapshot 导致 history 为空；同客 supersede 不是内容合并；商品订单事实没注入；未知回执会停店。
4. **消息恢复**：source retirement/账号失效 → stop/cleanup → 同 scope 的有限恢复 → 重新建立基线。当前有恢复代码及测试，但没有服务器断线期间完整 backfill 的 A/B 同场景实测；内存队列和基线不应宣称持久恢复所有消息。
5. **工作台**：选择店铺 → 原平台真实聊天 → 平台管理客户、历史、订单、工单、资料。旧自有工作台依赖原库，不能视为原生工作台内容已同步；AI 读事实与人工看卡片是两条不同能力。

## 6. 当前运行证据：为什么不能认定自动化完成

19:46:25 本轮基线（`evidence/runtime-audit-start.json`、`ledger-audit-start.json`）：

| 店铺匿名别名 | 平台 | 账号/页面 | 接待 | 关键问题 |
|---|---|---|---|---|
| shop-1 | 抖音 | verified / ready | RUNNING / BACKEND_READY | 最近记录 SENT；已有 retry_count=4，未证明完整恢复覆盖 |
| shop-2 | 抖音 | verified / ready | RUNNING / BACKEND_READY | 最近记录 SENT；已有 retry_count=3，未证明全部未回复清空 |
| shop-3 | 拼多多 | verified / ready | STOP_UNVERIFIED / DELIVERY_UNVERIFIED | runtime.source_started=false、source仍READY/PREFLIGHT_READY；不能单凭标记证明资源已释放；scheduler in_flight=true，runtime又显示EXPLICIT_PAUSE，原因表达不一致 |

账本累计：`SENT=71`，`SENT_UNVERIFIED=10`，`BASELINE=369`，`DRAFT_REVIEW=17`，`CANCELLED=5`，`SKIPPED=6`。18:23 进程启动后更新记录中 `SENT=17`、`SENT_UNVERIFIED=1`。这是软件账本状态，不是独立买家送达确认，不是成功率；没有完整合格入站分母，不能用 `SENT/(SENT+UNKNOWN)` 计算业务成功率。

历史平台 E2E：用户曾分别确认抖音与拼多多测试消息收到新回复；PDD 2026-10-26 05:38—05:49 的平台历史/输入证据见 `docs/ONEDESK_RECEPTION_PARITY_20261026.md:5-13`。仅能证明对应单条、对应版本与会话；当前持续待回复、多店稳定性和新修复不能沿用为通过。

状态报告中的 `can_send:false` 是只读诊断数据的属性（见 `ui/reception_status_reporter.py`），不能单凭它判断实际发送器被禁用。真正停止证据是 fleet phase、reason、runtime/source 与账本的组合。

## 7. 已发现错误、根因与未闭环能力

按业务影响排序的完整矩阵见 [FEATURE_PARITY_MATRIX.md](FEATURE_PARITY_MATRIX.md)。确定问题及静态风险分别表述：

- **P0 现场成立**：PDD 未知回执使整店停止，未形成后台自动确认/恢复闭环。原账本只有三列；不能凭旧成功记录猜测10条未知均已送达。
- **P0 风险/待实测**：PDD 入站依赖页面列表尾部；原数据源缺独立最新历史证明。转审计前已增加尾部核验代码，尚未证明当前部署完整使用它。
- **P1 静态成立**：原生路径与 MessageInbox/ChatRecord 分离；学习、旧日志及旧工作台未自动共享当前收发结果。
- **P1 静态成立**：PDD snapshot 仅最后一条；history 构造排除本条后为空；队列保留最新 ID 会丢掉模型上下文中的前句，尚需实店连续消息用例确认表现。
- **P1 静态成立**：当前 snapshot 没有注入 goods_id/商品订单事实；不能把可见订单卡当作 AI 已理解。
- **P1 静态容量风险**：`ui/reception_store_production.py:205-214` 的 `_store_baselines` 总量达256后拒绝；正常任务完成不直接释放。不是已在生产触发的事实，需隔离长期多会话用例验证。
- **P1/P2**：运行状态 `DELIVERY_UNVERIFIED` 与 `EXPLICIT_PAUSE` 不一致；新 `RECEIPT_CONFIRMED` 未在现有 reporter outcome 白名单中体现，整合未验收。
- **P1 交付风险**：未跟踪文件众多、当前 Python/JS 载入时机不同、日志混入模拟测试，缺可复现的同版本端到端基线。

历史 `logs/app.log` 有旧 PDD AUTH_EXPIRED、连接循环退出、stop_all_connections KeyError、数据库服务未注册等错误；均标明日期和旧路径，不能直接当作当前嵌入式主链根因。`temp/_reception_trace.log` 已混入单元测试随机 session 记录，没有 run/PID 隔离时不作为真实客户失败计数。

## 8. 测试覆盖与证据层级

本轮只做 AST 静态索引：541 个 Python 文件可解析、239 个文件含测试、2,967 个 `test_*` 方法。**这是静态数量，不是运行通过数、代码覆盖率或业务完成数。** 没有执行全库测试，避免未经审查的测试写真实库/启动真实账号。

转入本轮前已有日志：

| 证据文件 | 当时结果 | 适用边界 |
|---|---|---|
| `temp/pending-pagination-notice-targeted-20261026.log` | 110项通过 | 抖音分页/通知/目标读取的离线回归 |
| `temp/media-image-flow-tests-20261026.log` | 27项通过 | 包含本机合成中文图 OCR；没有真实客户图片→平台送达 |
| `temp/receipt-fleet-restore-tests-20261026.log` | 39项通过 | 恢复许可、暂停优先、重入保护的注入测试 |
| `temp/pdd-durable-receipts-answer-present-20261026.log` | 50项通过 | 无 ACK 只证明已有同文答复；SQLite/JS fixture；未写真实账本 |
| `temp/receipt-window-tests-20261026.log` | 74项，19个失败 | 包含 PDD profile 范围契约等问题；随后源码变更但最终组合回归未完成，不能宣称全部修复 |
| `logs/full_test_out.txt` | 2026-10-10 的281项通过 | 旧版本结果，不能代表10月26日双平台/新补丁 |

现有测试有真实 Qt 本地页、mock source、fake SDK、SQLite 临时库等不同层次。每条证据必须附其类型；含“真实浏览器”的本地合成页面仍不是平台实店 E2E。

## 9. 转审计前的未完成改动

以下在收到“第一轮禁止修改”前已经存在，本轮保留，不回滚、不部署：抖音通知/分页处理；PDD 入站尾部核验；OCR 图片链；发送确认窗口调整；PDD 身份 profile 限制；持久化回执/精准任务退休/fleet 恢复；部分测试预期调整。

新回执的无 ACK 恢复语义是 `ANSWER_PRESENT`，只表示官方历史已有精确答复，不归因原自动发送、不计 `SENT`。这套组件尚未在当前运行库初始化；跨模块最终回归及实店恢复未完成。不能用它覆盖当前 PDD 停止的事实。

第二轮先定位一个明确 P0 问题，不把这些未验收变化一次性视为发布包。下一阶段应先核对基线、选择最小补丁、审查剩余变更的依赖，再执行隔离验证。

## 10. 第一轮输出及下一轮边界

- [FEATURE_PARITY_MATRIX.md](FEATURE_PARITY_MATRIX.md)：按 P0/P1/P2 排序，逐项列 A—G、差异/原因/方案/验收。
- [REFERENCE_REA_AUDIT.md](REFERENCE_REA_AUDIT.md)：当前 A 的技术栈、REA 可用性、版本与六条证据链；服务端 UNKNOWN。
- [MESSAGE_PIPELINE_AUDIT.md](MESSAGE_PIPELINE_AUDIT.md)：当前主链与旧链的实际连接区别。
- [FUNCTION_INVENTORY.md](FUNCTION_INVENTORY.md)：所有已识别功能入口与实现目录。
- [VALIDATION_PLAN.md](VALIDATION_PLAN.md)：10类相同场景、数据记录及六维完成度标准。

本轮结论：已有大量可复用实现和两平台单条实店成功，但**全店持续自动接待、数据闭环和 A/B 全功能等价均未完成验收**。先解决 PDD 未确认发送停店，再验证待回复与连续消息、数据/事实桥接；UI 对齐排在业务 P0 之后。没有证据支持重写整套登录、浏览器、消息、数据库或 Jev 系统。


### 2026-10-27 00:43 运行状态补充

原未回复 3 条抖音积压已自动发送并独立核验平台出站；当前三店扫描无可接待待回复，三店 RUNNING。已加载的背景脚本活动保持在约 4 分钟观察中没有再次触发来源暂停，84 项加载后相关回归通过；不能外推为全天稳定。报告见 [P0_DOUYIN_PENDING_NOTICES.md](P0_DOUYIN_PENDING_NOTICES.md)。现有商品/订单事实输入和旧未知发送历史对账仍未完成；原回归 5 个断言失败保留。
