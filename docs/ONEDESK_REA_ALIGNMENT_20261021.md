# OneDesk AI 拆解与多多智能客服对齐记录

日期：2026-10-21。实现目录：`F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent`。

## 结论

2026-10-22 已继续整合白蓝窗口、原生店铺管理、每店 AI 配置、回复策略和全局范围。最新入口、验证及现场发送断点见 [当前客服整合记录](RECEPTION_INTEGRATION_CURRENT.md)。下方较早的 Chrome/旧账号链路记录不代表当前默认接待模式；默认仍为独立 Qt profile 承载官方客服页。

用户追加的原生自动回复与 JVE 接入，已另行使用 REA 深入读取自动回复状态机和平台 Handler。最新实现与尚未完成的真实消息/发送核验见 [自动回复 REA 对齐报告](ONEDESK_AUTO_REPLY_REA_20261021.md)。该部分仍在联调，不应从下方已完成的登录/页面嵌入验收推断自动收发已完成。

**后续修正：用户明确要求直接嵌入平台真实接待页，现已改为该结构。** 主入口为 `客户接待`，原自绘工作台移至 `AI 辅助记录`。本文件下方保留第一轮拆解和实现记录；最新实现、登录流程和验证边界请看 [原生平台接待实现记录](NATIVE_RECEPTION_20261021.md)。

OneDesk 的可见结构是“原生店铺会话外壳 + 平台客服网页”。本次桌面实际显示抖音飞鸽，不是拼多多客服后台。对齐应复用多店铺登录、账号隔离、店铺切换和会话接入的结构，平台数据仍使用本项目拼多多链路。截图里的消费金额、订单、客户和售后状态不能复制为本项目数据。

保留用户所称 JVE 辅助回复智能体；本次未替换现有 CustomerAgent、JEV 客户端、JEV 门控或模型配置。新增店铺开关位于自动处理边界，手动生成草稿继续使用原有工作流。

状态：原生接待源码已完成，拼多多与抖音飞鸽的真实扫码进入聊天、重开免扫码、同平台与跨平台切换均已验收，JVE 辅助保留。尚未核验不同店铺/客服的平台身份、客户收发、商品卡/工单业务操作或其他自定义平台，不能标记为全部平台生产联调完成。具体证据见最新原生接待记录。

## REA 实际执行与证据范围

- 使用官方 npm 包 `rea-agents@6.7.0` 的 CLI；未改写 Codex MCP 配置，也不需要为本次 CLI 分析重启客户端。
- 官方来源：[REA](https://rea.tools/)、[morluto/rea](https://github.com/morluto/rea)。使用其托管程序集静态检查能力。
- 目标：`G:\客服软件\OneDesk AI.dll`，29,837,312 字节。
- SHA-256：`490b6373e9a42cdd59d6df4c781fa47738d480bf1d7046b68a88a75ad04c5d8a`。
- 程序集检查证据：`ev_728beef129c2b4278ff1beaec989fb5db197700e53ba54d44a49c0848fbf8fba`。
- 运行目录的 runtimeconfig 声明 .NET 8；目录包含 WebView2 WPF 依赖，实际窗口 UIA 树包含原生 SessionList 与内嵌 webView，以及飞鸽网页控件。

命令通过 npm 缓存中的 `rea-agents/scripts/rea.mjs` 调用，等价命令为：

```powershell
rea inspect-managed-artifact "G:\客服软件\OneDesk AI.dll" --json
rea inspect-managed-members "G:\客服软件\OneDesk AI.dll" --json
rea inspect-managed-members "G:\客服软件\OneDesk AI.dll" --type UniChatAI.Models.ChatSession --type UniChatAI.ViewModels.SessionListViewModel --type UniChatAI.Views.Controls.WebBrowserControl --json
```

整库成员检查触及 64 MiB 表示预算，结果 unavailable；缩小到以上三个类型后获得成员结果，但 metadata coverage 仍为 partial。工具报告 Module、Assembly 表行数和 GUID 堆问题；大量内部方法名经过混淆。以下结论是已观察到的声明与界面结构，不代表完整还原实现或登录协议。

| 发现 | 程序集内位置 | 可支持的结论 |
| --- | --- | --- |
| 登录完成、失效、重复登录事件 | WebBrowserControl：`add_LoginCompleted` 0x0600048c；`add_LoginExpired` 0x0600048e；`add_DuplicateLoginDetected` 0x06000490 | 登录生命周期有独立事件边界 |
| 聊天消息与浏览器故障事件 | `add_ChatMessageReceived` 0x06000494；`add_BrowserProcessFailed` 0x06000496 | 消息接入和浏览器故障不是同一种状态 |
| WebView2 控件 | `get_CoreWebView2` 0x060004a6 | 外壳声明使用 WebView2；与 UIA 观察相符 |
| 自动回复、AI、在线状态分开 | ChatSession：`get_AutoReplyEnabled` 0x060012d6；`get_AiEnabled` 0x060012d9；`get_IsOnline` 0x060012db | 不应将 AI 开关、登录状态和接入状态合并 |
| 筛选、切换、重新加载、店铺管理入口 | SessionListViewModel 的 FilteredSessions、SessionSelected、SessionReloadRequested、OpenShopManageRequested | 店铺会话列表是独立的管理层 |

完整工具输出只保存在本地 `temp/onedesk-rea/`，重点摘要为 `summary.json`；这些输出没有上传或用于修改 OneDesk。尚未证明其浏览器 profile 路径方案、登录令牌更新策略、后台消息协议或完整接待状态机。

后续有界复核还观察到 WebView2 `set_ProfileName`、`NewWindowRequested` 以及 CookieManager 操作的成员引用，只能证明相关依赖存在，不能据此认定每店的目录命名或同 profile 弹窗策略。`EnsureInitializedAsync`（`0x0600049b`）和 `ClearLoginAndCleanupAsync`（`0x0600049f`）现有方法体均为异步状态机启动包装，核心 `MoveNext` 不在本次所选类型结果中。没有宣称完整搬入 OneDesk 的内部实现；本项目采用独立实现并逐层验证实际效果。

## 当前项目发现与落地修改

| 优先级 | 原问题 | 本次实现 |
| --- | --- | --- |
| P0 登录 | 读取不到身份仍以临时 shop ID 保存 | 核验真实 shop_id、user_id；核对预期身份；失败不添加假店铺 |
| P0 登录 | 扫码 Chrome profile 与数据库账号没有持久绑定 | UUID 浏览器目录与端口记录，成功后绑定真实店铺/客服；重启后从同一绑定刷新 |
| P0 登录 | Python hash 端口跨进程不稳定且空间小 | 新登录分配独立端口并检查占用，记录实际端口；旧入口使用稳定摘要计算，不自动迁移旧目录 |
| P0 登录 | 主线程等待身份读取；隐藏所有 Chrome | 登录检查改到 QThread；窗口操作仅经当前会话 CDP，不再枚举隐藏其他浏览器 |
| P0 账号 | 重复扫码只提示已存在，不更新登录信息 | 同一真实店铺/客服更新原账号凭据与浏览器绑定，不新增重复账号 |
| P0 账号 | 批量账号读取丢失 AI/回复开关 | 账号查询返回这些字段；新扫码账号默认关闭自动回复和 AI 接待 |
| P0 接待 | 保存开关后后台仍可能回复 | AI 处理前与发送前检查当前账号两个开关；读取失败暂停自动处理，人工草稿链路保留 |
| P0 身份 | 同店多客服时选择第一个账号发送 | 找不到唯一客服身份时返回不可用，不再按数据库行顺序猜测 |
| P1 工作台 | 缺少截图式店铺会话联动 | 店铺侧栏、搜索、全部/值班/已登录/待登录计数，选择店铺后过滤会话 |
| P1 上下文 | 右栏订单、快捷回复停留在占位 | 新增客户/JVE、订单、商品、短语、搜索标签页；订单后台读取并拒绝过期异步结果 |

主要文件：`core/shop_sessions.py`、`core/shop_reply_policy.py`、`ui/shop_login.py`、`ui/shop_sidebar.py`、`ui/conversation_context.py`，以及原有账号管理、客户工作台、登录刷新与 AI 处理边界。

## 数据流与状态口径

```text
用户打开登录页 → 独立 profile/端口 → 用户自行登录
→ 后台读取店铺/客服身份 → 登录 Cookie + 现有 GetUserInfo 校验
→ 更新/新增真实账号 → 保存浏览器绑定
→ 用户接入消息通道 → 原 PDDChannel → 原 Inbox 持久化
→ 自动处理前检查店铺开关 → 原智能体/JEV → 发送前再次检查

店铺选择 → 按真实 shop_id 过滤现有会话
会话选择 → 以 shop_id + buyer_id + conversation_id 绑定上下文
订单按钮 → 现有订单查询适配器 → 仅展示当前身份对应的返回值
```

- profile 保存成功不代表当前在线；已登录计数来自现存已连接通道，或最近 60 秒成功身份核验。核验结果过期且无连接证据时显示待核验。
- “值班中”要求消息通道已连接且两个自动接待开关均开启。该状态不代表平台已无漏消息，也不等于平台客服接待状态已被修改。
- 账号连接线程已启动但尚未认证时显示连接中；不会按线程存在宣称接入成功。
- 消息仍走原有持久化与去重入口；原 DOM 会话摘要入口保持拒绝缺少身份的消息，不以昵称/列表文本制造 Inbox 数据。
- 浏览器绑定文件不存 Cookie/密码；Cookie 沿用原账号数据库的保存方式，本次没有引入新的凭据存储机制。
- 查询失败与“平台本次没有返回近期订单”分开显示；只读展示，未实现退款、发物流卡、商品修改等操作。
- 商品来自当前会话内带明确 goods_id 的商品卡片；没有 ID 不做推断。快捷短语只填入编辑框，不自动发送。
- 保留原有发送与 `SENT_UNVERIFIED` 确认语义。

## 验证

三组独立进程运行，总计 105 项通过：

1. `python -m unittest tests.test_shop_sessions tests.test_conversation_context tests.test_customer_workspace_refresh tests.test_customer_workspace_records tests.test_customer_workspace_pending -q`：42 项。
2. `python -m unittest test_session_refresh_behavior test_manual_review -q`：32 项。
3. `python -m unittest test_jev_client test_jev_gate -q`：31 项。

JEV 旧测试使用 `asyncio.get_event_loop()`，会受另一测试组 `asyncio.run()` 关闭主线程事件循环影响，因此按上述三组独立运行。最初组合运行暴露这一测试顺序问题，未修改智能体来绕过测试。

修改文件编译检查通过；相关已跟踪文件 `git diff --check` 通过。Impeccable 对 Python 文件的机械扫描返回空列表，这不等于其验证了 Qt 的全部可用性。

Qt 实际组件在 1440×860 与 1100×720 下生成预览。预览入口：`scripts/preview_onedesk_alignment.py`；图片在 `temp/onedesk-rea/workspace-preview.png` 和 `workspace-preview-compact.png`。全部为明确标记的演示数据，不是真实经营或接待结果。

## 仍需现场验收

1. 用户在两家测试店铺分别完成扫码，确认真实店铺和客服身份、重复登录更新和重启后重新打开原 profile。
2. 分别接入两家店铺，测试同名客户不会串店，断线/过期时显示正确状态，且其他 Chrome 窗口不受影响。
3. 两个开关分别关闭时，确认新消息仍持久化，自动回复停止，手动草稿可用；确认生成过程中关闭开关也不会继续发出回复。
4. 核验拼多多当前页面选择器、账号资料字段、读取权限以及原有接口可用性；源码测试不能替代这些平台现场事实。
5. 订单读取、真实图片/商品卡片、用户切换中迟到结果隔离，以及原发送回执分别验收。

本轮沿用现有 PyQt + Chrome + 拼多多适配器，未将 OneDesk 的 WPF/WebView2 内核或抖音飞鸽网页移植进项目。截图的信息结构与主要操作已实现，平台原生网页完整嵌入以及截图内所有平台功能不在已完成范围内。
