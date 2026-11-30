# REA Deep 开启与 OneDesk 2.5.6 静态链路核对

日期：2026-11-30。用户明确授权：“授权你开启，操作”。本轮只开启分析能力、读取已授权参考程序并保存证据，没有修改客服业务代码、店铺数据或接待开关，没有启动 OneDesk 自动回复。

## 1. 实际开启及验证

- 当前 Codex 使用的 REA/Craft Anything 服务程序为 `C:/Users/Administrator/.craft-anything/app/craft-anything-cli.exe`，版本 `0.5.0`。PATH 中另有安装，不能混用配置路径。
- 使用该程序的官方命令 `settings-set --key deep_mode --value true`。随后 `settings-show` 确认 `deep_mode=true`，`ask_before_running=true` 保持开启。
- 不带 `--deep` 的新 CLI 会话也报告 `analysis_mode=deep`、`clean_room=false`，证明设置已持久生效；没有仅凭设置文件判定能力可用。
- 旧的、已建立连接的 MCP 会话仍报告 `clean-room`，没有重启或强行终止它。本轮实际内部读取通过同一官方 CLI 的新 Deep 会话完成，逐次显式携带 `--deep`，不将旧连接描述成已切换。
- 新分析项目：`temp/onedesk-deep-20261130.cany/`。结束检查时已保留 6 条分析证据；目标句柄不跨单次 CLI 调用保留，因此读取命令明确传入程序集绝对路径。
- 没有开启全局 `--allow-run`，没有关闭执行确认，没有改动许可或登录保护机制。

## 2. 当前参考文件与版本边界

| 项目 | 新鲜读取结果 |
|---|---|
| 文件 | `G:/客服软件/OneDesk AI.dll` |
| 大小 | 43,200,000 字节 |
| SHA-256 | `f11a965cef6ebed414adb57d91e5f79f12d9e62dc021a990c4f4cd1bfe93ee79` |
| 程序集版本 | `2.5.6.0`；目录内版本文件为 `2.5.6` |
| 技术识别 | .NET 8、IL-only、x64；WindowsDesktop 运行时；静态引用 WPF、WebView2、CommunityToolkit.Mvvm、SQLite-net |
| 元数据规模 | 3,526 个类型、24,615 个方法、79 个程序集引用 |
| 识别证据 | `ev_e2b67407d2a612414dc7b56f3829ab0e7ed2afe122c33ef1affdd47e3ad83844` |

以前 2.3.8/2.3.9 和 2026-10-26 的程序集哈希、方法 token、状态机编号均不能直接用于本构建。以下观察只适用于上表哈希。工具对所选类型给出的 `complete` 是该次静态枚举范围，不代表全部混淆、委托、运行时分支或业务结果已经还原。

## 3. 当前读到的链路证据

偏移为十进制 IL 字节偏移。调用出现在方法体中，只能证明静态调用位置；没有逐分支核对的地方，不把偏移顺序写成所有运行必经顺序。

| 环节 | 当前构建的直接观察 | 仍不能据此断言 |
|---|---|---|
| 创建店铺浏览器并挂接消息 | `CreateControlOnceAsync` 的 `MoveNext`，token `0x060009de`：IL1369 订阅 `LoginCompleted`，IL1496 订阅 `ChatMessageReceived`，IL1696 调用 `WebBrowserControl.Initialize(...)`。830 条 IL 均已列出 | 未展开事件委托的全部回调及失败分支；不能声称每个新店都完成监测 |
| 登录结果保存及客服页导航 | `HandleLoginSuccessAsync`，token `0x060008c5`：IL2738 `StoreCookies`、2761 `SerializeCookies`、2935 `UpdateShopAsync`、3738 `BuildServiceUrl`、4248 `CoreWebView2.Navigate`。1,357 条 IL 均已列出 | 不能把同一方法体内存在这些调用视为扫码、身份核验、持久化和在线恢复均已真实成功 |
| 登录后的界面协调 | `MainViewModel/<OnWebBrowserLoginCompleted>d__113.MoveNext`，token `0x06000e8a`：IL99 调 `SessionListViewModel.OnLoginCompletedAsync`；IL199、217 的入口分别创建 `TrySelectInitialShopAsync` 与 `TryOpenInitialShopAiSetupAsync` 状态机 | 后两者是初始选店/配置入口的静态关系，不证明必须人工点击后才会接收消息 |
| 后台恢复 | `RestoreMonitoringInBackgroundAsync`，token `0x06000e9a`：IL563 调 `WebViewModel.EnsureMonitoringAsync`。池的 `EnsureMonitoringAsync`，token `0x060009ee`：IL52 调 `GetOrCreateAsync`，且存在可见性设置及异步等待 | 不能仅凭后台方法存在推定所有平台一直在线，或由可见性调用推定 Vutide 当前 SDK 初始化失败的根因 |
| 接收与回复服务接线 | 主 VM 构造器 `0x06000c83`：IL1372 订阅 WebView 消息；IL1698 设置自动回复服务的 `SendReplyAsync` 委托，IL1928 设置 `PrepareReplyTargetAsync` 委托。主 VM 方法 `0x06000cb3` 在 IL1903 调 `AutoReplyService.OnChatMessage` | 构造器及独立方法的存在尚不足以证明事件在所有分支都流入该方法，需要继续解析绑定委托 |
| 自动回复处理 | `OnChatMessage` `0x06002105` 含接待阻断、owner、消息 ID、店铺和来源检查相关调用，IL5007 调 `ShouldPreservePendingQuestionForUnverifiedCard`；`ProcessAutoReplyAsync` `0x0600286e` 含 IL205 `TryAdd`、5618/5635 读取店铺回复和 AI 开关 | 不能把名称相同视为消息去重、连续消息合并、卡片兜底或历史待回复全量补接已经等价 |
| 发送及未确认状态 | `SendAutoReplyCoreAsync` `0x06002898`：IL4015/11594 读取发送委托，11897/13734 设置账务 scope 的 `Unconfirmed`，18939 调 `IsDouyinSubmittedUnconfirmed`；`SendAiReplyAsync` `0x06000e9c` 含平台发送脚本和宿主脚本执行调用 | `ConfirmSentAsync` 属于账务 scope，不可当作平台送达回执。发送调用、平台确认、买家收件必须分别验收 |
| 回复开关保存后更新 | 命令 getter `0x06001388` 的 `ldftn` 指向 `0x0600134a`，后者启动 `<ToggleAutoReply>d__112`。状态机 IL232 取异步布尔结果，237 真值跳至247，假值242离开；真值路径 IL259 设置界面开关。保存状态机 `0x06001417` IL73 调 `UpdateShopReplySwitchesAsync` | 只证明该条静态控制路径，不能推定 UI 显示开启就等于监听、SDK 和发送链均可用 |

额外界面观察：`SessionListViewModel/<OnLoginCompletedAsync>d__122` 的 `MoveNext`，token `0x0600140b`，包含 `GetOwnedShopByIdAsync`、店铺同步排队、头像和两个开关字段写回。这为扫码后头像与状态刷新提供版本匹配的线索；本轮没有修改头像实现或改变原有登录入口。

## 4. 证据文件

可读索引：[onedesk-deep-summary-20261130.json](evidence/onedesk-deep-summary-20261130.json)。索引核对每份原始记录的目标哈希，保存原始文件 SHA-256、REA 证据 ID、类型/方法 token、IL 哈希、相关调用位置及未解析调用。

| 原始记录（仓库根目录下） | REA 证据 ID |
|---|---|
| `temp/onedesk-deep-assembly-20261130.json` | `ev_e2b67407d2a612414dc7b56f3829ab0e7ed2afe122c33ef1affdd47e3ad83844` |
| `temp/onedesk-deep-entry-members-20261130.json` | `ev_945ea9068987b1a2186d129405f1540303a81aa348bd16b8de4a11eb604ace0a` |
| `temp/onedesk-deep-login-switch-20261130.json` | `ev_06f9617f134e98ac27a2fee35bc8073d78b57ba742c6eca9bf2840bdc8da4027` |
| `temp/onedesk-deep-browser-host-20261130.json` | `ev_d086bb7a22f449d66e69e4cd8008f9f9cad9b86e664cf7171694158e0fe1eabb` |
| `temp/onedesk-deep-execution-chains-20261130.json` | `ev_bef9b2f8c78aadf47eb57d6c079b6921605b6ed607067adcf932ca53f9cbb891` |
| `temp/onedesk-deep-activation-20261130.json` | `ev_004f988085d1fb76ae18d4377982ac36c81550c65002d77ce74c5e2b29b09a64` |

复现采用同一 CLI 的 `managed-assembly-show --path` 和 `managed-members-list`，后者通过 JSON 指定 `path`、精确 `type_names`、`include_il`、`limit`、`max_instructions`，不执行目标 DLL。完整参数也保留在每条 REA 证据的 `params` 字段。

## 5. 限制、下一步与业务完成边界

1. 若干方法入口仍有无法解析的调用 token；本轮所列完整 IL 不代表混淆调用全部恢复。委托、虚调用、反射和混淆字符串需要单独核对。
2. OneDesk 服务端模型选择、权限、收费和后台处理保持 **UNKNOWN**，本轮没有请求其外部服务。
3. 下一步优先追踪“新店控件创建 → 委托转发 → 平台入站 → 自动回复”和抖音发送结果分支，并与 Vutide 既有链路逐项核对。不能直接整段替换当前接入、去重或发送实现。
4. Vutide 的 DeepSeek 和 JEV 调用方式未改；JEV 保持建议模式。历史未知发送记录仍应保留，不能将参考软件静态调用当成解除重复发送保护的依据。
5. 本轮没有业务代码变更，未重复跑业务回归，也未重复要求买家发测试消息。实际运行进程 `44116` 在本轮核对时仍存活，启动时间保持 `2026-11-30 04:34:41`。
6. **已完成的是 Deep 开启及真实内部读取能力验证；不是全店自动回复交付验收。** Vutide 的运行和回执问题仍按 [新店修复记录](NEW_SHOP_NATIVE_MESSAGE_SCOPE_20261130.md) 与 [差异矩阵](FEATURE_PARITY_MATRIX.md) 跟踪，不能由此次分析将未验证项改为完成。
