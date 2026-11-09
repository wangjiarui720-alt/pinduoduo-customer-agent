# OneDesk 当前构建店铺侧栏 AI 控件绑定（2026-11-08）

## 取证范围

只读目标 `G:\客服软件\OneDesk AI.dll`，SHA-256 `D17D91995D0CDC3611E0034D4957EFF59F2487DFB2AC44A8E845DC5CDBEB0EC0`。本机 REA 6.7.0 的 `inspect-managed-artifact` 返回 `rea-dotnet-static` 证据 `ev_e24c0da527e7c7faa950d66925f5ed677bf5241815036cf4fe5f159def9b49b7`，元数据覆盖 `partial`。未执行或加载目标程序集，未访问账号、网络或数据库。

REA 标识公开托管资源 `OneDesk AI.g.resources`，长度 28,096,343，SHA-256 `d2258fe02c3a1ca8dfd6d188f0d4c1b68d3bcc57e0ccde41c3f8623478b4b86c`；从该 DLL 文件偏移 7,702,892 读取同长度字节，哈希与 REA 一致。按 .NET resource container 的字节结构只读解析，提取 `views/controls/sessionlistcontrol.baml`，长度 14,573、SHA-256 `f178b5ef02f6cd0613c4118752baa8cdc1d43a083a307d34b21d5f7161ea3ef0`。使用仓库 `scripts/read_onedesk_baml.py` 的 `decode()` 仅解析 BAML framing，共 1,940 条，未构造 WPF 对象；其对已知类型和自定义序列化器的还原有限，不代表完整视图语义。

复核资源及调用证据：

```powershell
$reaCli = 'C:\Users\Administrator\AppData\Local\npm-cache\_npx\af752b90495482d7\node_modules\rea-agents\scripts\rea.mjs'
Get-FileHash -LiteralPath 'G:\客服软件\OneDesk AI.dll' -Algorithm SHA256
node $reaCli inspect-managed-artifact 'G:\客服软件\OneDesk AI.dll' --format json --filter-output 'normalized_result.resources'
node $reaCli inspect-managed-members 'G:\客服软件\OneDesk AI.dll' --type 'UniChatAI.ViewModels.SessionListViewModel' --format json
node $reaCli inspect-managed-members 'G:\客服软件\OneDesk AI.dll' --type '<ToggleAi>d__106' --format json
node $reaCli inspect-managed-members 'G:\客服软件\OneDesk AI.dll' --type '<SaveReplySwitchSafelyAsync>d__107' --format json
```

临时字节提取脚本 `C:\Users\Administrator\AppData\Local\Temp\rea151_extract.py` 及输出 `rea151_sessionlist.baml`、`rea151_sessionlist.json` 是本轮诊断材料，临时目录可能被清理。脚本先校验资源头、版本、索引和数据长度，不使用 CLR 反序列化；可用上述资源哈希重新核对。

## 本构建的控件绑定

同一 BAML 局部记录在 offset 12488 声明 known type 668、宽 40，高 22。对本机系统 `PresentationFramework`（不是目标 DLL）中的 `System.Windows.Markup.KnownElements` 和 `KnownProperties` 反射枚举，可核对 type 668 为 `ToggleButton`，属性 known:135 为 `UIElement.Visibility`、known:7 为 `ButtonBase.Command`、known:8 为 `ButtonBase.CommandParameter`。这属于 WPF known ID 名称映射，不是实际窗口截图或控件运行观察。

| BAML offset | 可观察结构 |
|---|---|
| 12528–12561 | Visibility 的 Binding 包含 `SupportsAutomaticReply`；部分转换记录未完整还原，不能据此推断可见性判定结果。 |
| 12569–12603 | `IsChecked` 的 Binding.Path 为 `AiEnabled`，Mode 为 `OneWay`。 |
| 12605–12669 | Command 的 Binding.Path 为 `DataContext.ToggleAiCommand`，RelativeSource 指向 `UserControl` 祖先。 |
| 12671–12679 | CommandParameter 包含空 Binding，未据此推断完整运行时数据类型。 |

这是当前版本**具体控件到命令**的静态绑定证据，补足了 [REA_SIDEBAR_AI_150_20261108.md](REA_SIDEBAR_AI_150_20261108.md) 对当前 BAML 尚未核验的限制；它仍不证明真实点击、云端或平台执行成功。

## 命令执行的静态分支

`SessionListViewModel.get_ToggleAiCommand`（`0x06001076`）建立目标为 `0x06001039` 的命令委托；其异步状态机为 `<ToggleAi>d__106.MoveNext`（`0x06001107`）。证据分别为 `ev_bef560cdcef5bb41082af2b33246125ba0602ebfbcc284f90e4dbf67af343824`、`ev_2e1ac5f15525cac2ca8244cef42f4f83b7f8f2a2b2083e6b01169c27d1909999`。

该状态机 IL55 调用 `AllowShopOperation`，IL60 的真分支继续、另一分支离开；IL77 有对象类型检查，IL109 检查 `ChatSession.IsOnline` 并选择不同分支。非在线分支可见取得店铺账号、获取所属店铺和核对 owner session 的调用、以及刷新展示和提示路径；混淆方法及异步变化使所有业务含义无法完全确定。

在线分支 IL865 调用 `0x0600103a` 并等待 bool；IL956 取得结果，false 时离开，true 时 IL983 才调用 `ChatSession.set_AiEnabled`。`0x0600103a` 的字段引用属于 `<SaveReplySwitchSafelyAsync>d__107`，字段名包括 `session`、`aiEnabled`、`autoReplyEnabled`。该状态机 `MoveNext`（`0x06001103`）存在 `DatabaseService.UpdateShopReplySwitchesAsync`、`ReplySwitchFailure.ShouldLogError/MessageFor`、`ShowToast`、`RefreshSetupStateAsync` 调用边，证据 `ev_241be59420292bf0871b4c1896d3d0b1444459cf3cc68d2825be1c1a8a96dfff`。

这些证据支持存在按条件保存本地店铺开关和失败提示的路径；不能断言每次操作均按上述调用顺序、数据库提交的完整原子性、监听启动、回执恢复或消息实际发送。参考服务端逻辑、各平台真实行为及人工/自动回复并发仍为 **UNKNOWN**。本项目侧栏要接通时应保留现有店铺身份校验、未知结果与服务边界；不能以 UI 开关变化作为平台接待成功的凭据。
