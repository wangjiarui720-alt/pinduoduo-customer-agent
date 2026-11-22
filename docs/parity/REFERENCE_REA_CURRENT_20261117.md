# OneDesk 当前版本：店铺列表静态证据

2026-11-17 补充头像线索：对同一 DLL 使用 REA 6.7.0 的 `inspect-managed-members` 检查 `UniChatAI.Models.ChatSession`，证据 `ev_b4d1f17dfa123b03c54d77cccd2b2121dcc33c7abaf52bfbbbbeffe4a75815a4` 中可见 `get/set_CustomerAvatar`、`get/set_ShopAvatar`、`get/set_ShopAvatarFallback` 方法。名称表明模型存在可区分的头像相关入口；仅凭名称不能断言数据来源、缓存归属、失效策略或当前 UI 绑定，更不能证明实际头像是平台原图。当前样本元数据覆盖此前报告为 partial；需进一步追踪调用链并用测试账号实测。

进一步查看上述同一 REA 证据中的方法体摘要：`get_ShopAvatar` 的可见指令包含读取字段 `0x04001786`，`get_ShopAvatarFallback` 包含读取另一字段 `0x04001787`；每个方法记录 5 条指令且均已解码。两者分别读取不同字段，是模型层的静态证据；该摘要不说明字段由谁赋值或何时采用备用值，也不能证明头像下载、持久化或账号绑定行为。字段 token 仅适用于该 DLL 的哈希和版本。

复核同一证据的字段访问列表：`ChatSession` 构造函数包含分别写入这两个头像字段的指令。该摘要未给出这里写入的具体值，也没有识别后续调用者，不能据此认定实际显示了平台头像或明确备用策略。本次对整程序集不带类型筛选的 REA 检查触及元数据 64 MiB 表示预算，覆盖为 unavailable（`ev_7d02230ecc76ac1b76250e138e51dd272533964ed29a6823f3bd5e700d862dd7`）；不应据此推断没有调用方。限定 `ChatSession` 的检查仍为 partial，后续需采用有界类型追踪或当前页面只读观察。

进一步用 REA 的方法体读取器解码构造函数，56 条指令全部解出：给两个头像字段赋值前均读取成员引用 `0x0a000357`，限定类型证据把该成员解析为 `System.String.Empty`。因此可观察到该构造路径将头像与备用头像字段初始化为空字符串；不推断后续是否赋值或界面如何回退。[局部指令证据](evidence/rea-v238-avatar-constructor-il-20261117.json)只适用于本段所列程序集哈希，整体元数据仍为 partial。

对已有 `SessionListViewModel` 的限定类型 REA 证据 `ev_ef30135756068f7264cbf3c2ab359fab4f525fff2bf2d93d8e663fa50f7f1b33` 重新检查调用边：`ReconcileLoadedSessions` 同时访问会话与 `SessionLoadSnapshot` 的两个头像属性，并调用会话的两个头像 setter；`OnApiDataReceived` 也包含这两个 setter 的调用。可见参考程序存在加载会话协调和 API 数据接收两条可能更新头像的静态路径；仅凭调用边不能确认实际触发条件、数据来源、调用顺序、身份验证或回退行为，仍需有界检查方法体和运行对照。

进一步解码这两个方法的完整指令（分别为 283/283、199/199 条；[头像赋值附近的指令](evidence/rea-v238-avatar-callers-il-20261117.jsonl)）：会话协调路径分别比较当前头像与加载快照中的对应字符串，相等才将另一会话对象的对应头像值写入当前对象；不相等时跳过该次赋值。这提供了避免异步加载覆盖更新值的静态线索。API 数据接收路径在写入两个头像字段前，均将候选值和当前字段值交给同一个辅助方法；该辅助方法的调用边包含 `FirstOrDefault` 与字符串 `Trim`，但候选值的键被混淆，不能仅凭方法名断言其具体来源或优先级。以上依然不是运行时验证，也不能证明身份绑定、地址合法性和跨进程缓存安全。

对该辅助方法和谓词进一步限定解码，分别得到 22/22、7/7 条指令（[证据](evidence/rea-v238-avatar-choice-il-20261117.jsonl)，谓词类型证据 `ev_95a0ee990e3160ea832eb359c45bfd99c0bde13106df49efb5947b582bb9fc54`）。谓词排除 null 和全空白字符串；辅助方法返回候选数组中首个符合条件的值并去除两端空白，若无值则返回空字符串。API 方法给该辅助方法传入了当前头像作为候选之一，但其他候选的具体含义和真实数据仍未确认；这不能证明它必然是平台店铺原头像。

2026-11-17 新增当前 DLL 的 `UniChatAI.ViewModels.ShopManageViewModel` 静态检查，REA 证据 `ev_c684b4e37d5672ca03ce93433370ea63b0a6528d607dcc75f040630a7cfbdadd`：该类型包含 `IsAllSelected` 属性、`DeleteSelectedShopsCommand`、`DeleteShopCommand`、`ToggleSelectAllCommand` 和 `RowSelectionChangedCommand`。这说明当前程序集存在批量选择及删除相关的命令入口，增强了历史参考图的线索；方法名不证明当前 UI 的绑定、显示顺序、删除范围或结果。解析覆盖为 partial（Module/Assembly 行及 GUID 异常），需结合当前页面及异步方法体复核，不能将这份结果当作业务验收。

同一证据中，`get_DeleteSelectedShopsCommand` 的函数指针指向本类型的混淆名称方法 token `0x060013d9`；全选与行选择变化命令分别指向 `0x060013dd`、`0x060013de`。这些入口关联比名称更具体，但混淆和 partial 元数据使实际选择集合、确认、删除及恢复状态仍为 UNKNOWN；token 仅适用于上述 DLL 哈希。

使用 REA 静态解析器按状态机字段行定位，字段 `0x0400150a` 归属嵌套类型 `<DeleteSelectedShops>d__69`（`0x020002f9`）；随后 REA 对该类型的证据为 `ev_5e381c76a1d1d9245e2829b154e1ab4c3687922f1cd4cccb263f49b3bc1c14f8`。其 `MoveNext` 调用边包含读取 `FilteredShops`、LINQ 筛选和列表化、`ShowToast`、`ShowDualConfirm`、枚举列表及读取店铺 ID。这些调用可能处于不同分支，不能单凭调用边确认执行先后、筛选谓词或删除结果；元数据仍为 partial，需要逐条指令和运行时对照。

同一状态机调用边还包含 `DatabaseService.DeleteShopAsync`、任务等待器、错误日志和刷新相关的混淆方法入口。它提供了数据库删除及异常处理的静态线索，但不能确定确认按钮与删除之间的控制流、失败是否继续下一个店铺或外部账号/浏览器如何释放。项目当前异步删除身份绑定问题仍需业务侧处理，不可将名称相同的服务调用直接视为行为一致。

对 `Where` 所用方法 token `0x06001404` 的单独 REA 检查（证据 `ev_95a0ee990e3160ea832eb359c45bfd99c0bde13106df49efb5947b582bb9fc54`）显示：可见方法体将参数传给 `ShopRowItem.get_IsSelected` 并返回，指向“从已筛选列表取已勾选行”的静态路径。元数据仍是 partial，不能证明并发刷新时集合如何变化，也不能证明确认或删除结果；实现时应保留被确认对象的稳定身份，不把筛选外店铺推入操作范围。

同一版本证据 `ev_c684b4e37d5672ca03ce93433370ea63b0a6528d607dcc75f040630a7cfbdadd` 中，全选命令关联的方法调用 `get_IsAllSelected`、`get_FilteredShops`、枚举器及行的 `set_IsSelected`；行选择变化命令与全选方法都调用同一个混淆方法。可见调用支持“全选作用于筛选列表”的线索；混淆方法和分支仍未还原，不证明筛选变化后的选择保留规则。

该共享更新方法还对 `FilteredShops` 调用 `All`、`Any` 并设置可空的 `IsAllSelected`；相关两个谓词调用行的 `get_IsSelected`（类型检查证据 `ev_95a0ee990e3160ea832eb359c45bfd99c0bde13106df49efb5947b582bb9fc54`）。这些调用提示全选框可能具有部分选中状态，但尚未逐分支核对空列表、全选、部分选中各自的返回值，也不能确认更改筛选时旧行是否保留选中。

继续逐条解码共享更新方法（[53 条指令](evidence/rea-v238-shop-selection-il-20261117.json)，全部解码；元数据仍为 partial）：筛选列表为空时设置 `false`；非空且 `All` 选中时设置 `true`；否则若 `Any` 选中则设置空的可空布尔值；其余设置 `false`。这是静态状态计算，不证明筛选切换时是否保留隐藏行选中状态，也不证明当前界面绑定正常。

筛选相关混淆方法 `0x060013d2` 的调用边包含平台、搜索、状态条件及多个 `Where`，并调用上述全选状态更新方法；该方法的可见调用边没有直接调用 `set_IsSelected`。这不排除被调方法或集合事件改变行状态，因此筛选切换后的隐藏选择保留仍为 UNKNOWN，不能仅据调用边决定本项目实现。

进一步追踪同一筛选方法：它通过 `Select` 映射后调用 `BatchObservableCollection.ReplaceAll`；映射方法（证据 `ev_769c04890739f9d66a94a306975c83a0611a6ed74dd85ebbff307de80fb30017`）的可见方法体构造新的 `ShopRowItem` 并调用策略显示填充方法。行构造器与选中属性证据 `ev_44f51c76f39168b35fca6664742200d76c4ef758fff2d4e1aff381a66401b021` 显示选中字段与构造器直接写入字段不同，但间接调用和 partial 覆盖尚未排除选择恢复机制；不能把重建行直接等同于清空选择。

后续确认构造器的 `0x060013b3` 间接调用是 `set_ReplyStrategySummary`，调用边指向 `ObservableObject.SetProperty`；未在该调用边中直接发现选中状态的设置。仍有混淆调用及集合事件未还原，因此尚不能用这一观察断言运行时筛选后一定清空选择。

对 `MoveNext` 用 REA 逐条解码得到 [395 条指令](evidence/rea-v238-batch-shop-il-20261117.json)，395 条均解码；不消除元数据 partial。初始执行路径中，偏移 361 调用 `ShowDualConfirm`，返回假时偏移 371 离开方法，返回真时进入枚举，偏移 458 调用 `DeleteShopAsync`。这是静态控制流观察，不能单独证明确认文案、每次运行的用户操作、数据库删除成功或浏览器资料清理；异步恢复和异常分支仍需进一步核对。

可复现读取脚本：[批量删除指令读取器](evidence/rea-v238-batch-shop-reader.mjs)。运行前需用 REA 为 `<DeleteSelectedShops>d__69` 生成 `%TEMP%/onedesk-batch-shop-v238.json`；脚本核对 DLL 哈希、证据 ID、方法 token 和解码条数后才输出。它依赖本机 REA 6.7.0 的安装位置，版本或路径变化时需要重新核对。

异常区域覆盖偏移 430–612 的逐项处理，处理器位于 613–734；其中调用错误日志后 `leave 735`，随后在偏移 748 调用枚举器 `MoveNext` 并在有下一项时跳回循环。这表明逐项异常处理器正常执行完毕的路径继续枚举；若记录异常本身失败或触发其他异常，外层异常分支可能介入。不能由此断言所有失败都会继续，也不能断言删除结果。

2026-11-17 补充：REA `inspect-pe-resources` 对当前 DLL（SHA-256 `ba86ae7cecb8c3e99355b0ce95cecb24ea04254290fb25af8b415af4ecf88db9`）报告 PE 原生资源目录完整覆盖，证据 ID `ev_17da54a7a7a5b34f3d0c31ff54dfae3feb78ad79b1e570be73c887b44db5d92e`，共 4 个资源条目及 1 个图标组。该解析器只枚举 PE 原生资源、其他载荷不解码，不能据此推断 WPF 托管资源、菜单顺序或运行行为；图标关联也不证明实际窗口使用了它。

2026-11-17 使用本机 REA CLI 6.7.0 对 `G:\客服软件\OneDesk AI.dll` 进行静态 PE/CLI 读取；没有加载或执行目标程序、操作平台账户或发送消息。启动程序的文件版本为 2.3.8.0；DLL SHA-256 为 `ba86ae7cecb8c3e99355b0ce95cecb24ea04254290fb25af8b415af4ecf88db9`，与既有旧版本审计文件不同。不能把旧版本的 token 或行为直接套到这个版本。

命令：`rea inspect-managed-members <当前 DLL> --type UniChatAI.ViewModels.SessionListViewModel --format json`。REA 原证据编号为 `ev_ef30135756068f7264cbf3c2ab359fab4f525fff2bf2d93d8e663fa50f7f1b33`；本地保留的[摘要](evidence/rea-v238-session-summary-20261117.json)从原结果提取指定方法、调用边及覆盖信息，不是完整原始结果。

- 当前样本的 `get_ToggleAutoReplyCommand`（`0x060011b4`）和 `get_ToggleAiCommand`（`0x060011b5`）分别构造异步命令，绑定到两个不同的方法。对应方法 `0x06001177` 和 `0x06001178` 的可见方法体创建并启动异步状态机。这个观察只说明本地命令与异步入口是分开的，不证明其最终状态、持久化、接待启停或发送行为。
- `get_FilteredSessions` 与 `get_FilteredSessionEntries` 的方法体仅显示各自读取字段；没有从 getter 证明“未登录”“值班中”的分类条件。筛选的实际规则仍为 UNKNOWN。
- REA 报告元数据和覆盖状态为 `partial`，包括 Module/Assembly 行数与 GUID 索引异常；解析出的 token 只适用于此 DLL 的哈希。未分析完整异步状态机，也未验证当前版本的 UI 命令绑定及线上结果，因此不能宣称参考逻辑或本软件已经 1:1。

本轮另一项隔离核验：策略模板窗口销毁的三个原测试场景，在临时源码副本和假数据下分别于 100% / 150% 缩放通过；详见 [设置检查记录](SETTINGS_RESTORE_AUDIT_20261115.md)。测试未操作真实规则或店铺。

## 异步开关链补充

在同一 DLL 哈希下，使用 REA 静态元数据读取器按字段行定位两个入口的状态机：`<ToggleAi>d__106`、`<ToggleAutoReply>d__105`；两个状态机的 `MoveNext` 均调用同一异步入口 `0x06001179`，该入口的状态机为 `<SaveReplySwitchSafelyAsync>d__107`。字段归属的[派生结果](evidence/rea-v238-state-owner-20261117.json)使用 REA 6.7.0 本地读取器计算；读取器内部报告无类型范围错误，但不能覆盖下述元数据问题。

对两个开关状态机再次运行 `inspect-managed-members`，得到证据 `ev_b91becbc81f068ef625ed5f0e31836a7c438bf1e6f82d6e670e0ee1e1745fb56`（[摘要](evidence/rea-v238-toggle-states-20261117.json)）。可观察调用包括：AI 状态机访问店铺及所有者相关服务、刷新 AI 显示并设置 `ChatSession.AiEnabled`；自动回复状态机设置 `ChatSession.AutoReplyEnabled` 并调用策略提示服务。两者都有会员检查调用；商业系统已由用户明确后置，不据此复制会员流程。

共享保存状态机的 REA 证据为 `ev_d73966a8efc7667eacb5cb4a271b6a6a214471136a5b38408e4ed536b999bf8b`（[摘要](evidence/rea-v238-save-switch-20261117.json)）：`MoveNext` 包含 `DatabaseService.UpdateShopReplySwitchesAsync`、失败消息及界面提示相关调用。调用可能位于不同条件分支；仅从调用边不能确定每次点击是否写入、异常时的完整恢复、重启后的状态，或是否暂停/启动平台接待。

两个 REA 结果的覆盖均为 `partial`，并非运行验证。当前项目店铺管理中的 AI 关闭会先请求暂停接待，而参考程序相同场景是否暂停仍为 UNKNOWN；侧栏开关不能仅凭这份静态证据直接接线。后续应由业务协作方核对店铺身份、保存确认、暂停和重入契约，使用授权测试店铺比对实际状态；不要改动 DeepSeek/JEV API 或将保存成功当作平台送达。

## 保存结果与界面更新顺序

继续使用 REA 6.7.0 的 PE/CIL 读取器，在上述同哈希样本中导出三个 `MoveNext` 的[逐条指令](evidence/rea-v238-switch-il-20261117.json)；[读取脚本](evidence/rea-v238-switch-il-reader.mjs)要求先生成上节两份 REA 原始 JSON，运行时核对目标哈希且不加载目标代码。三个方法分别解码 386、171、154 条指令，与方法体记录的指令数量相同；这不消除 REA 报告的元数据 `partial`。

- 自动回复状态机在 IL 144 调用共享保存入口，等待结果后在 IL 232–242 对返回值分支：真值进入 IL 259 的 `set_AutoReplyEnabled`，否则离开该路径。
- AI 状态机在 IL 865 调用同一保存入口，等待结果后在 IL 956–966 对返回值分支：真值进入 IL 983 的 `set_AiEnabled`，否则离开该路径。该方法另有其他设置 AI 显示的分支，不能将此概括成所有 AI 状态变化都走同一路径。
- 保存状态机在 IL 73 调用 `UpdateShopReplySwitchesAsync`；其正常等待结果路径在 IL 169–171 设置真值返回，异常处理路径包含失败提示调用并在 IL 386–388 设置假值返回。错误提示本身再次失败时仍可能由外层异常处理，因此不能承诺所有异常都返回假值。

这是静态控制流证据，尚未核对数据库事务范围、其他进程并发、参考程序实际 UI 触发、平台在线状态或买家收到的消息。业务侧应将“保存请求返回成功后才更新该界面分支”作为对照条件，不能据此推定自动接待已运行或发送成功。

## 退出会话与删除会话

REA 当前哈希证据 `ev_41ff4b85a9f43d0cc7029b074a465f23381a1da2e1e863a5079d2687ceab5878`（[摘要](evidence/rea-v238-close-delete-20261117.json)）显示，侧栏 `get_CloseSessionCommand` 与 `get_DeleteSessionCommand` 绑定不同的异步入口。字段归属的[派生结果](evidence/rea-v238-close-delete-owners-20261117.json)分别定位到 `<CloseSessionAsync>d__111`、`<DeleteSessionAsync>d__113`。

REA 逐条解码的[方法体](evidence/rea-v238-close-delete-il-20261117.json)显示：删除状态机在 IL 276 调用双重确认入口，IL 281 的真值分支进入后续路径，假值在 IL 286 离开；后续路径包含 IL 315 的 `DatabaseService.DeleteShopAsync` 调用，以及列表中当前选择更新相关调用。退出状态机包含退出请求及会话过期标记相关调用。以上是静态控制流，不等于真实删除已经成功，也不能推断所有异常处理、文件清理或数据库事务范围。REA 元数据仍为 `partial`；[派生读取脚本](evidence/rea-v238-close-delete-reader.mjs)要求匹配当前哈希。

当前项目 UI 的删除确认明确保留知识库和 AI 配置，遵循用户既有要求；不能为了对齐参考软件而改变该数据保留范围。项目删除请求的身份快照尚未贯穿后台全部异步重试，见 [业务侧交接](HANDOFF_SHOP_DELETE_IDENTITY_20261107.md)；该风险未因参考路径出现确认框而解决。本轮没有执行真实退出或删除。
