# 功能入口、模块连接与状态差异审计

审计日期：2026-10-26。范围：多多智能客服现有工作区的功能入口、实际调用关系、UI 与运行状态差异，以及与 OneDesk 资源清单的功能覆盖对照。

## 1. 口径与边界

- 本轮是**只读审计**。本文件是本审计分工唯一新增文件；没有为本审计修改业务代码或测试、启动测试、操作平台页面、调用模型、发送消息、重启客户端、写业务库或部署。
- 实际源码根为 `F:/文档/ChatGPT/多多智能客服/pinduoduo-customer-agent`。用户最新指定的 C 盘路径与实际运行源码不一致；主审计已确认 C 盘仅剩 `.git` 残留，不能把那里当作当前完整工程。
- 当前源码包含第一轮审计指令前已写入、尚未完成部署验收的修改，尤其是图片处理与持久化回执恢复。**文件存在不等于运行进程已加载，离线测试不等于真实收发通过。** 本文件将这类情况单独标出。
- 路径后行号引用本轮源码快照。主审计保存的代码哈希与源码压缩包见 `evidence/code-hashes-start.json`、`evidence/source-baseline-20261026.zip`。
- OneDesk 对照来源为 `../ONEDESK_UI_RESOURCE_CONTRACT_20261026.json`，来源 DLL SHA256 为 `638f8a642219aba236a9cdd90ddfda24421c704837c5437761347e2023b91c3f`，其中 `target_executed=false`，共 53 个 BAML 资源。BAML 的控件及文案证明参考界面含该项，**不能单独证明其服务端行为、成功率、权限或完整流程**。
- 老文档 `ONEDESK_FULL_FEATURE_MATRIX_20261021.md` 含多轮追加历史，部分描述已过时（例如早期“仅抖音”“启动 Off”“旧账号管理”）。本清单以当前入口和冻结运行证据为准，不原样继承旧结论。
- 不记录客户原文、真实店铺/客服/买家 ID、Cookie、Token、API Key。店铺使用脱敏序号。

### 分类

| 类别 | 用户定义 | 本文使用方式 |
|---|---|---|
| A | 功能已经一致，无需修改 | 必须有参考行为与本项目运行结果的对应证据。本轮不将任何整项功能直接判 A。 |
| B | 基本实现，但存在行为差异 | 有可追溯实现；列明已经查到的差异。 |
| C | 已实现，但运行异常 | 有当前运行异常证据，不凭测试名称或历史截图推断。 |
| D | UI 存在，业务未接通 | UI/服务可存在，但未连入当前默认接待路径或入口不可达。 |
| E | 完全缺失 | 在已审计生产入口、界面及相关模块中未找到对应实现；不扩大为整个磁盘绝对不存在。 |
| F | 参考行为暂时无法确认 | 静态资源或旧文档不足以证明 OneDesk 当前完整行为。可作为其他类别的附加标记。 |
| G | 依赖外部系统/权限，无法完成验证 | 平台页面、登录、模型、订单/支付等依赖；本轮没有执行这些操作。 |

优先级：P0 为持续接待/不重发/状态真实性；P1 为主流程连接和明确行为缺口；P2 为管理、学习、诊断与使用效率；P3 为用户明确后置的商业系统或当前范围外平台。以下为审计分类候选，不是开发批准清单。

## 2. 已冻结的运行证据

主审计于 **2026-10-26 19:46:25 +08:00** 保存：

- `evidence/runtime-audit-start.json`：3 店，2 个抖音店 `RUNNING/BACKEND_READY`；拼多多店 `STOP_UNVERIFIED/DELIVERY_UNVERIFIED`，其 runtime 为 `PAUSED`、`in_flight=true`，调度转换包含 `HANDOFF_UNVERIFIED`；全局 `PARTIAL`、ready=2。
- `evidence/ledger-audit-start.json`：只读统计表当时仅有 `reception_messages`；累计 `SENT=71`、`SENT_UNVERIFIED=10`，自 18:23 起 `SENT=17`、`SENT_UNVERIFIED=1`。这是状态计数，**不是送达率、不是当时待回复总量，也不能证明全部平台/全部会话持续自动接待**。
- 主审计核对当前进程入口为 `scripts/run_integrated_reception.py`；`start_local.ps1` 使用同入口。脚本第 63–69 行注入 `create_dual_store_reception_bundle`。不能把 `MainWindow` 未注入时的默认 `create_store_reception_bundle` 当作当前实跑来源。
- `runtime/native_reception_status.json` 仍是 2026-10-21 快照，不能用于本次实时完成声明。
- `temp/_reception_trace.log` 混入离线测试产生的随机会话 ID，不用它的 ERROR/SKIPPED 行推算真实客户失败率。

**结论边界：已存在实际自动回复记录，但当前冻结状态并非全店正常自动接待；至少拼多多待核验任务阻断尚未在运行进程中闭环。**

## 3. 当前实际入口图

```text
start_local.ps1 / scripts/run_integrated_reception.py
  → app.main(store_runtime_factory=双源工厂)
  → MainWindow._load_views
      → NativeReceptionUI（默认客户接待页、真实平台浏览器）
          → source / focus / runtime / StoreProduction controller / fleet
          → ReceptionReplyEngine → 原知识库 + 商家配置 → LLM → JVE 建议
          → 发送前复核 → 平台发送 → 原实时回执 → 去重状态
      → 店铺管理 → 同一 NativeReceptionUI / 同一 registry / 同一浏览器
      → 回复策略、店铺 AI 配置、回复范围
      → AI 记录、评价恢复、补偿策略、关键词、知识库、聊天学习
      → 通用设置、使用说明、联系我们
      → 隐藏 AutoReplyUI（automatic_restore=False，仅保留手动审核服务）
          → LogUI（当前无主导航入口）
```

入口依据：`ui/main_ui.py:319–390`、`:442–472`、`:531–579`；`ui/native_reception.py:429–505`。本项目自己的 AI/管理功能与平台页面里的“智能客服/工单/数据”等按钮是不同归属，不应合并计为自研功能。

实际工厂进一步核对：`ui/reception_store_dual_factory.py:31–42` 组合抖音双源与拼多多 OwnedNativeStoreSource，交给同一 StoreProduction controller；`ui/reception_fleet.py:71–73` 的 PinduoduoFleetAdapter 复用原生 runtime，`:113–115` 明确旧 PDD adapter 仅保留绑定回退、状态与 dispose 用途。因而旧 StrictPddReplyHandler 中的 ChatRecord 写入不能直接当作当前原生 PDD 路径已接聊天学习的证据。

## 4. 登录、店铺与浏览器工作台

| ID | 功能/入口 | 已核对的实现与连接 | 差异或未验证边界 | 分类 / 优先级 |
|---|---|---|---|---|
| B-01 | 添加店铺、扫码登录 | `NativeReceptionUI.create_shop` 调 `registry.create`，PDD 显式授权登录控制器，然后打开同一宿主；`ui/native_reception.py:1752–1777`。`core/embedded_sessions.py:256` 创建独立会话，`ui/platform_browser.py:73–76` 独立持久化 profile/cookie。 | 已实现实际承载，不是伪造二维码。本人扫码及不同平台的失败/过期恢复依赖平台；本轮不重新登录。OneDesk 云账户登录与店铺扫码也不能混为一谈。 | B + F/G / P1 |
| B-02 | 旧登录入口移除 | `ui/main_ui.py:346–349` 旧 AutoReplyUI 隐藏且禁止自动恢复；`:364–367` `import_legacy=False`；主导航未挂 `UserManagerWidget`/旧登录页。 | 符合用户统一新入口的方向；旧实现仍在源码作为兼容/审核服务，不能说文件全部删除或旧数据库全部清空。 | B + F / P2 |
| B-03 | 登录后进入聊天、后台与聊天区分 | `core/reception_routes.py:8–58` 区分 login/merchant/chat_url；`ReceptionHandoff` 限定每次用户登录周期一次跳转。`ui/platform_browser.py:339–379` 将登录弹出页进入聊天后提升为主页面，保留 page/profile。 | URL 到聊天地址本身不等于账号已核验、接待已启用。不同平台 SSO 路径仍需运行验收。 | B + G/F / P1 |
| B-04 | 多店切换、独立登录与后台页面 | `ui/native_reception.py:1605–1675` 复用既有 browser；`:351–355` 保留后台页面 viewport；`core/embedded_sessions.py:139` 隔离 profile 路径。 | 当前有 3 店运行证据；不等于任意数量/全部平台可同时接待。后台页面保持布局也不证明每店源持续有效。 | B + G/F / P1 |
| B-05 | 同店多客服账号 | `core/reception_fleet.py:22` 明确备用账号/单店 owner；`:198–224` 拒绝重复 owner。店铺工具提示同店其他客服作为备用，`ui/native_reception.py:331`。 | 当前是单店一个主接待 owner、其他账号备用，不应宣称多个客服并发抢答、员工权限或排班系统。OneDesk 同店并发策略尚未实证。 | B + F / P1 |
| B-06 | 搜索、平台分组、值班/登录状态筛选 | `ui/reception_shop_manager.py:111–122` 筛选连接 refresh；`:354–383` 分开当前页面、账号核验、AI 偏好、fleet 接待状态；主接待页 `ui/native_reception.py:1392–1561`。 | 本地编号与官方 ID 分开。参考管理表仍有独立勾选列等差异；已有离线几何测试不能代替正式平台截图验收。 | B + F / P2 |
| B-07 | 修改备注、单店/批量删除 | `ui/reception_shop_manager.py:315–352` 批删请求复用宿主；`ui/reception_shop_actions.py:24–166` 停接待、校验 shutdown、关 browser、清本地绑定；`ui/native_reception.py:1880–1891` 改备注。 | 待核验发送会阻止删除完成；不会因 UI 点击就把未知发送视为取消。真实清理未在本轮执行。参考的账号缓存/云店铺删除语义未确认。 | B + G/F / P1 |
| B-08 | 店铺管理“进入接待/重新登录/设置/策略” | `ui/reception_shop_manager.py:184–192`、`:385–398`、`:616–650` 均连接真实宿主/配置页，无第二套浏览器。 | 店铺管理中的“隶属客服”显示现有 user_id；不是可配置组织隶属关系。入口文案相似不证明 OneDesk 归属功能已复制。 | B + F / P2 |
| B-09 | 窗口尺寸、启动空白、额外弹窗 | `ui/main_ui.py:259–314` 加载态/失败态，`:588–600` 默认 1480×768、最小 960×600，受可用屏幕约束；`ui/native_reception.py:323–347` 三个 fleet 按钮归入店铺工具。 | 参考尺寸在 mainwindow BAML offset 1560/1570/1581/1591；现有文档记录曾修空白/额外 QPushButton 窗口。当前源码已处理，但本轮未重新截图/启动，不把历史异常自动认定仍存在，也不称所有页面已 1:1。 | B + F / P1 |
| B-10 | 内嵌页面适宽、弹窗、下载 | `ui/platform_browser.py:149–230` 自动/手工缩放，`:82–105` popup，`:339–379` 登录 popup 归并，`:397` 下载；`ui/native_reception.py:2007–2027` 缩放入口。 | 适宽是浏览器整体缩放，不是对飞鸽 DOM 重写。平台主动业务弹窗仍可能出现；不能把平台弹窗都归为外壳故障。各分辨率/平台权限待验。 | B + G/F / P2 |
| B-11 | 自定义平台入口 | `core/platform_catalog.py:117` 可添加官方 HTTPS 网页，`ui/native_reception.py:1336` 提供入口。 | 只证明网页承载；当前自动适配范围为抖音+拼多多。淘宝/天猫千牛、京东、快手、微信、闲鱼、小红书没有由此获得自动消息/发送/回执支持。 | E（其他平台自动链）+ G/F / P3 |

## 5. 接待、AI 与自动化

| ID | 功能/入口 | 已核对的实现与连接 | 差异或未验证边界 | 分类 / 优先级 |
|---|---|---|---|---|
| B-12 | 全店接待、单店开关、全部暂停 | `ui/native_reception.py:323–333` 工具入口；`:904–964` 单店开关；`:1303–1334` 全局/作用域暂停；fleet 负责预检与 owner。 | 冻结证据为 PARTIAL，不能把按钮开启或某个 RUNNING 当全店完成。PDD 当前 STOP_UNVERIFIED/in_flight=true。 | **C + F / P0** |
| B-13 | 新消息与待回复队列 | 双源工厂→StoreReceptionRuntime→StoreDispatchScheduler→focus→原生成/发送。`ui/reception_store_factory.py:14–23` 说明基础组合；实跑使用 integrated 双源注入；`core/reception_store_dispatch.py:823–885` 为交接/完成状态。 | 已有实际 SENT，也有取消/过期/unknown；列表中的平台未读数不等于本系统待处理数。新加 PDD 尾部真实性读取尚不能按运行进程生效来报告。专项根因见主链审计。 | **C + F / P0** |
| B-14 | DeepSeek/主备模型生成 | `core/reception_reply_engine.py:269–290` 复用 AgentConfig/LLMClient；`:535–547` 实际 initialize/chat，无工具调用；设置页 `ui/setting_ui.py:35–169` 主/备 API、模型和超时。 | 支持用户自有 OpenAI 兼容配置；“DeepSeek”文案不证明当前配置或调用一定是该模型。本轮不读密钥、不调用模型。 | B + G/F / P1 |
| B-15 | JVE 建议 | `core/reception_reply_engine.py:559–591` 最多等待 3 秒，evaluate 仅建议；错误/不可用不充当 JVE veto；独立身份/知识/动作声明/范围条件仍控制发送。UI `ui/native_reception.py:195`、`:1259–1262` 明示“不拦截发送”。 | 与用户最新选择一致；不同于早期 0.70 门禁截图。不能把旧 JVE 拒绝计数或旧图作为现状。参考 OneDesk 本身不含用户自有 JVE，属于整合扩展。 | B（用户定制）+ F / P1 |
| B-16 | 手工 JVE 草稿、查看自动草稿 | `ui/native_reception.py:1189–1281` 自动草稿弹窗，`:1893–1925` 手工读取选中文字/生成；编辑草稿会暂停后续自动回复。 | 草稿与实际平台送达分开，复制不是发送。全店质检列表与持久化检索尚未由该弹窗提供。 | B + F / P2 |
| B-17 | 文本回复策略、优先级、商品限定 | `ui/reception_strategy_editor.py:105–150` 字段及按钮；`:417–473` 保存/切换/删除；`core/reception_reply_strategies.py:267` 匹配；reply engine `:397–436` 接直接回复或 AI 参考。 | 是真实消费链；保存规则通过 `main_ui.py:375` 暂停接待，需再启用。没有同等图文策略编辑/发图闭环；商品限定必须有真实 goods_id。 | B + F / P1 |
| B-18 | 全局回复范围 | `ui/auto_reply_policy_ui.py:27–46` 读写；`core/reception_reply_engine.py:579–587` 消费，关闭分类不发。 | 是独立范围条件，不是 JVE 拦截。尚无参考同设置的逐项运行对照。 | B + F / P1 |
| B-19 | 人工输入/已人工回复/代际取消 | `ui/reception_auto_reply.py:433–476` 发送存活判断；StoreProduction 精确 ticket 归属；`core/reception_auto_reply.py` 发送前快照校验与去重。 | 存在硬保护；不等于已复现参考“每次新消息人工优先等待 10–120 秒”的可配置行为。原生流程取消/暂停与该计时配置要区分。 | B + F / P0 |
| B-20 | 普通回复/首次问候延时、人机协作等待 | OneDesk settings BAML offset 12766–14260 明示普通/首次延迟 0–5 秒、人工优先 10–120 秒。当前设置与店铺配置/策略页未找到对应可配置项及调度消费。 | `poll_ms`、JS 超时、回执超时是技术时限，不是这一业务延迟；不能以计时器存在判已实现。 | **E + F / P1** |
| B-21 | 单店/全局兜底 | 参考 settings offset 18504–20871 与 shopfallbackdialog offset 2044–4056 有时间窗、等待 5–86400 秒、AI/固定文案、单店覆盖等文案。 | 本地模型 fallback 是备用模型调用，不等于业务兜底定时器。现有文本直接策略也不等于该单店/全局兜底。未找到对应配置/消费链。 | **E + F / P1** |
| B-22 | 图片/OCR 自动理解 | 当前工作区 `core/reception_media.py:73–142` 有绑定图片上下文和 Windows OCR；reply engine `:530–552` 明示只识别文字，无文字时请求补充。 | 本轮审计前新增修改，未在当前运行进程验证；不是通用视觉理解，不支持所有卡片/视频/音频自动处理，也不能声称图片问题均自动答复。 | B（源码）+ G/F / P1 |
| B-23 | 发送结果不明、迟到回执恢复 | 原实时路径保留 SENT_UNVERIFIED；新增 `ui/reception_receipt_recovery.py`、`core/reception_receipts.py`、StoreProduction 精确退休 slot。 | **审计前未部署完成**。冻结 ledger 仅 reception_messages 表，PDD 仍未知阻断。新增只读历史命中同文答复应为 ANSWER_PRESENT，不能归因为本次自动发送成功或新增 SENT。原生进程是否载入一律未确认。 | **C（现有阻断）+ B（未部署源码）/ P0** |
| B-24 | 平台订单备注助手/自动提交备注 | OneDesk settings offset 17468–18027、shopaitransfer offset 6228–6683 有识别与自动提交文案。 | 当前 native reply engine `:513` 明示无动作工具；未找到新接待链的备注识别/确认/提交入口。店铺备注是本地显示名，不是订单备注。 | **E + G/F / P2** |

## 6. 配置、知识、学习与原有业务融合

| ID | 功能/入口 | 已核对的实现与连接 | 差异或未验证边界 | 分类 / 优先级 |
|---|---|---|---|---|
| B-25 | 每店 AI 配置与共享原知识库 | `ui/reception_shop_settings.py:48–97` 指令、事实、风格、前缀、知识来源；`:345–368` 按已核验 scope 保存并暂停接待；`core/reception_reply_engine.py:63–256` 原库精确查询，`:481–502` 消费。 | 已连入新生成链；知识来源是引用而非复制全部旧账号/客户历史。跨店共享通用知识不解除商品限定。真实知识命中质量与 OneDesk 相同程度未验。 | B + F/G / P1 |
| B-26 | 六步店铺信息助手、基础配置复制 | `ui/reception_shop_setup.py:129–185` 引导/风格/物流/发货/售后/完成；`core/reception_service_profile.py:6–19` 字段，`:88–89` 补偿事实；`ui/reception_shop_settings.py:371–455` 向导与复制。 | 配置确有存储和生成消费；选择“支持退款/补偿”仅提供事实，不执行退款赔付。复制偏好与复制基础配置范围不同；不是复制登录资料。 | B + F / P2 |
| B-27 | 通用提示词、主备 API | `ui/setting_ui.py:622–629` 采集，`core/reception_reply_engine.py:259–290`、`:507–529` 消费主备和 `prompt.instructions`。 | 能连接部分设置。应分别核对每个配置键，不能将设置页整页判为全部对当前链有效。 | B + G/F / P1 |
| B-28 | 营业时间、夜间模式、场景提示词、全局发货设置 | `ui/setting_ui.py:525–528` 创建这些卡片，`:624–629` 保存配置。旧 CustomerAgent 消费场景 prompt、shipping，旧 move_conversation 消费 night_mode。 | 新 native engine 使用自有 system prompt、`prompt.instructions` 和 service_profile；在已审计 native 入口及 `reception*.py` 中未找到这些旧字段消费。保存成功不代表新全店接待会按其营业时间停机或切夜间模式。 | **D + F / P1** |
| B-29 | 产品知识查看/编辑/删除、场景知识 | `ui/Knowledge_ui.py:535–553` 实际仅挂产品/场景两 tab；`:790–865` 列表，`:1011–1071` 商品操作，`:453–477` 场景编辑。KnowledgeService 由新 engine 调用。 | 产品/场景页实际存在。客服知识/元知识的 `_init_cs_tab/_init_meta_tab` 方法存在但未被 `_init_ui` 调用，不能计为已开放的客服知识批量导入入口。 | B；未挂 tab 为 D / P2 |
| B-30 | 商品同步/批量学习 | `ui/Knowledge_ui.py:1073–1189` 同步入口/进度/取消；`:1122–1129` 直接取 `shop.accounts[0]`；`database/product_sync.py:69–100` 调 PDD ProductManager。 | PDD 旧账号模型的真实实现；不是抖音/多平台统一商品学习。多账号取首个账号也未做到与当前已核验店铺 owner 显式绑定。商品详情 API、模型依赖未在本轮调用。 | **B + G/F / P1** |
| B-31 | 统一 AI 产品学习任务中心 | 参考 productlearncontrol offset 3506–3962、10879–11866 有导入、批量学习、任务列表/平台/店铺/状态。 | 本地只有当前 KnowledgeUI 同步 worker/进度条，未找到参考式跨平台持久任务队列/进度抽屉；评价恢复任务不能替代学习任务。 | E + F / P2 |
| B-32 | 聊天学习、5 分钟自动学习 | `ui/chat_learning_ui.py:30–32` 定时器，`:93–130` 从 ChatRecord 问答对导入知识，`:210–230` 唯一店铺匹配与标记；`database/chat_record_service.py:84` 配对。 | 服务非空壳，但当前原生双平台链未找到 ChatRecord 写入；只在旧 `core/reception_pdd_engine.py:218–238` 等路径存在写入。ChatRecord 没有平台维度，同 ID 多平台拒绝选择。因此“边原生自动回复边自动学习”连接未证。 | **D + F / P1** |
| B-33 | 关键词管理/转人工 | `ui/keyword_ui.py:175` 读 DB，增删改导入调用 db_manager；消费点在 `Message/handlers/keyword_handler.py:35`。 | 新 native reply engine 使用另一个 ReceptionReplyStrategyResolver，未消费旧关键词表；“关键词”页不等于原生全店转人工已接通。也无参考单店覆盖、指定子账号、语音提醒连接。 | **D + F / P1** |
| B-34 | 评价恢复任务 | `ui/review_recovery_ui.py:44–56` 明示人工审核/不自动联系；`:78–87` 人工建任务，`:122–149` 只读订单同步；`core/review_recovery.py:45–189` 实际存储/更新。 | 人工任务可用实现；风险自动建单消费在旧 pdd_message_handler/Message AI handler，未找到当前 native chain 同入口。不能用平台工单代称评价恢复，更不能宣称自动联系/改评。 | B（人工）+ D（新链风险联动）+ G/F / P2 |
| B-35 | 补偿建议/策略 | `ui/compensation_policy_ui.py:12–33` 金额、比例、风险与人工审批保存；`ui/review_recovery_ui.py:108–120` 调 calculate_compensation 并记审计。 | 实际建议计算，不是付款/退款执行能力。新 per-shop service_profile 的补偿上限与此 merchant_policy 是两个入口，未找到二者统一同步，易出现“改了一处另一处仍旧值”。 | **B + D/F / P2** |
| B-36 | 售后自动回复与实际售后动作 | 新 engine `:511–515` 以可靠事实答复、禁止声称已做动作；旧 CustomerAgent/after_sales_agent 有另外的售后路由。 | 当前可生成售后文本，不等于自动审核退款、改地址、赔付、发售后卡或创建工单。平台页面可由人工操作；动作自动化在新链未接。 | B（文本）+ E/G（自动动作）+ F / P1 |

## 7. 数据、记录、诊断、外部页面与商业系统

| ID | 功能/入口 | 已核对的实现与连接 | 差异或未验证边界 | 分类 / 优先级 |
|---|---|---|---|---|
| B-37 | AI 记录/对话工作区 | `ui/main_ui.py:361–362` 实例化/改名；`ui/customer_workspace.py:494–565`、`:1096–1128` 查询 PDD MessageInbox 且排除 cdp_dom；`:770–790` 读旧 ChatRecord。 | 是旧数据库工作区，不是当前两平台 native 发送记录统一列表。抖音/原生 ledger、草稿、JVE 结果未因此自动入表；“AI记录”标题容易掩盖数据源差异。 | **D + F / P1** |
| B-38 | 回复质检、买家/对话搜索、修改 | 参考 replyqualitycontrol offset 1742–3507、5340 有平台/店铺/买家/正文/AI回复及修改。 | 本地 AI 记录、草稿和人工审核分散，未找到对应统一、与 source/outbound ID 关联的质检修正流程；不能把任意编辑草稿等同质检修正沉淀。 | E（同等统一流程）+ F / P2 |
| B-39 | 运行日志 | `ui/log_ui.py:96–227` 已实现搜索、暂停、清屏、导出；`main_ui.py:355–356` 构造后交给隐藏 monitor_view；`ui/auto_reply/ui.py:1215–1233` 只在旧页工具栏展开。 | 主导航 `main_ui.py:442–472` 和 open_tool `:544–558` 均无日志项。当前主要外壳没有可达日志入口，属于已有模块未接通；不是日志服务完全不存在。 | **D / P1** |
| B-40 | 数据概览、趋势、排行榜、绩效 | 参考 dashboardcontrol offset 4211/4971/5678 有会话趋势/排行榜/汇总；旧 AutoReplyUI/CustomerWorkspace 有 PDD 统计；当前 runtime reporter 输出状态 JSON。 | 没有统一跨平台/客服维度的 OneDesk 式 dashboard 入口。runtime 状态、平台自带“数据”和本地旧业务统计不可相互替代；SENT 计数也不等于准确接待 KPI。 | D/E + F / P2 |
| B-41 | 消息提醒、跨店通知、语音、通知权限 | 平台原页提供提醒；参考 settings offset 7281–7345、16716–17192 描述跨店提醒/试听/去重播报。 | 本地 UI 状态更新不是通知中心；未找到统一 native 入站→按店配置→系统/语音通知链。是否允许平台网页通知依赖系统/浏览器权限。 | E + G/F / P2 |
| B-42 | 网络诊断、缓存位置/按店清缓存 | 参考 settings offset 8498–11365。当前“检查店铺”会 preflight 账号与消息源，删除店铺会清其本地资料。 | 预检不等于网络诊断面板，删除店铺不等于保留绑定的缓存管理；未找到对应通用页/容量列表/选择性清理 UI。 | E + F / P2 |
| B-43 | 商品卡、订单、物流、历史消息、快捷短语、发图/文件、工单 | `ui/native_reception.py:289` 明示由平台页提供；真实顶层 `PlatformBrowser` 承载飞鸽/PDD 页面。 | **外部页面提供**。本地无需仿造这些卡片，但存在页面不证明 AI 可读取全部结构或自动执行工具；权限/平台版本/具体动作本轮未验。 | G + F / P1 |
| B-44 | 平台智能客服、留言、数据、客服管理 | 用户截图中的平台左侧导航属于飞鸽；本地直接承载。 | 平台机器人开关与本软件全店接待开关不同；客服管理不是本产品员工 RBAC/排班。未找到统一跨平台留言/工单/客服团队中心。 | G + E（统一中心）/ P2 |
| B-45 | 使用说明、联系我们 | `ui/reception_help.py:17–45` 实际内置帮助文档及锚点；`main_ui.py:531–535`、`:602–619` 联系二维码 TeachingTip。 | 真入口已连；参考在线帮助内容、客服服务与自动升级机制未核对。现有联系图不是产品账号/订阅登录。 | B + F/G / P2 |
| B-46 | 本产品账号登录、套餐权益、会员/订阅 | 参考 loginwindow/settings 用户信息以及充值资源存在；本项目主入口为本地应用+平台店铺身份。 | 未找到自有订阅后端、账户体系、权益账本、续期/到期逻辑。用户明确要求最后再改订阅，因此为**明确后置**，不阻塞当前接待专项。 | E + F / P3 |
| B-47 | 算力余额/明细、支付/充值订单、邀请返佣 | 参考 aipowerusage/recharge/myorders/invitereward 等 BAML；主顶栏没有伪造的余额或支付入口。 | 未找到本产品交易服务、支付回调、消费账本、退款/返佣结算。原生电商买家订单不是软件订阅充值订单。保留为商业后置。 | E + G/F / P3 |
| B-48 | 客户端升级、版本/有效期展示 | 当前是本地 launcher/版本源文件与帮助，不是已核实的线上更新服务；参考 updatepromptdialog、topbar 有资源。 | 未找到与参考相同的更新检查/下载校验/回滚/账户到期整链。不能复制 OneDesk 的账号有效期充当本产品数据。 | E + F / P3 |

## 8. 最明显的 UI 与业务状态落差

1. **“全店接待”与全店真正可运行不同。** 冻结证据为 2/3 ready，PDD STOP_UNVERIFIED；`RUNNING` 只证明相应层的就绪状态，不单独证明新咨询/旧待回复均处理、生成成功或送达。当前运行异常定为 C/P0。
2. **“AI记录”仍是旧 PDD 数据视图。** 主导航名称已更新，但查询仍限定 PDD MessageInbox/旧 ChatRecord，不能当成抖音与原生接待的全量记录（B-37）。
3. **“聊天学习”“关键词”“营业时间/夜间模式”有真实 UI 和旧服务，但不意味着接到新接待链。** 各自消费点不在当前 native reply engine 中（B-28/B-32/B-33）。这一差异比继续对齐字体更先影响用户预期。
4. **“商品学习”有 PDD 同步实现，但默认取首个账号。** UI 面向多平台知识列表，实际同步入口没有平台分支、没有显式当前 owner 选择（B-30）。
5. **运行日志功能存在但当前不可从主导航到达。** 它被 reparent 到隐藏旧工作台（B-39）。
6. **“模型兜底”不是“业务超时兜底”。** 目前主备 API 切换与 OneDesk 单店/全局等待若干秒再发固定文案是两套不同功能（B-21）。
7. **平台页上的订单/工单/智能客服不能算自有自动化已经实现。** 浏览器承载与自动 AI 执行动作必须分别验收（B-36/B-43/B-44）。
8. **待核验回执的新源码不能解决尚未加载它的旧进程。** 审计前新增恢复组件有离线证据，但冻结真实 ledger 尚无该上下文表，当前 PDD 未知任务仍在。不能以“代码已写”覆盖 C/P0（B-23）。

## 9. 建议下一轮验收顺序（仅审计建议，不执行）

| 顺序 | 范围 | 判定完成所需的最小证据 |
|---|---|---|
| P0-1 | PDD 待核验任务、队列释放、状态一致 | 源码与运行构建一致；原 source/attempt/出站证据明确；已有答复与本次发送归因分开；原票精确完成、不重发、不覆盖人工暂停；随后队列可继续。 |
| P0-2 | 两平台持续接待与待回复 | 每个平台至少覆盖新文字、原已有待回复、人工先答、重复/晚到事件、切店/多账号 owner、重连；记录每阶段进入/退出原因，不用 RUNNING 当全部成功。 |
| P1-1 | 原软件模块接到新入口 | 明确 ChatRecord/MessageInbox/原生 ledger 的职责，验证 AI记录、聊天学习、关键词、营业/夜间设置到底影响哪条路径；入口不得承诺未连接能力。 |
| P1-2 | 参考核心行为差异 | 对 OneDesk 普通/首次延迟、人机协作、单店/全局兜底分别取得实际配置与触发结果，再决定对齐；不能用 BAML 文案直接推定触发细节。 |
| P1-3 | 商品与知识作用域 | 验证 PDD/抖音店铺与原知识库映射、同店多账号选择、同商品 ID 跨平台隔离；同步/导入不能以首账号或店名猜归属。 |
| P2 | 质检、任务中心、日志、通知、诊断 | 先接到真实数据和可达入口，再做统一视觉；平台自带页与本产品自建模块分别定义。 |
| P3 | 订阅与其他平台 | 按用户决定后置；需自有商业服务或对应平台权限，不影响当前抖音+拼多多客服整合验收。 |

## 10. 未验证清单与审计限制

- 本轮没有向任何买家发送消息、没有扫码/开关平台机器人、没有执行店铺删除/清缓存、没有执行退款/赔付/备注修改。
- 未重新运行 UI/单元/集成测试；已有测试文件只能证明存在离线验证覆盖，不能在本轮重新宣称通过。审计指令前的回执组件 14 项离线验证记录也不能扩大为当前整体构建通过；后续语义改为 ANSWER_PRESENT 后尚未得到本分工完整回归结果。
- 不逐行展示密钥配置或业务表原文；业务数据库结构/状态由主审计的脱敏只读证据支撑。
- 没有操作 OneDesk；对其行为仅保留 BAML 控件文案、已保存 REA 资料和用户提供图像的已知范围。UI 像素、交互后端、服务端可用性、功能是否受套餐限制均不得推断。
- 外部平台页面的页面内按钮权限、富消息类型、下载上传以及售后操作没有逐项实操，因此保持 G/F。
- 未将任何功能评为整项 A，未计算“1:1 完成百分比”。每个 B/C/D/E 项都需要后续指定验收证据，不能以菜单数量计算完成度。

