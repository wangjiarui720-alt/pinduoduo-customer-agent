# OneDesk 店铺侧栏 AI 命令：静态证据（2026-11-08）

## 当前构建

- 目标 `G:\客服软件\OneDesk AI.dll`，SHA-256 `D17D91995D0CDC3611E0034D4957EFF59F2487DFB2AC44A8E845DC5CDBEB0EC0`。本轮重新计算哈希，并使用本机 `rea-agents 6.7.0` 的 `inspect-managed-members` 限定托管类型，只读 DLL。REA 报 `metadata.status=partial`，包含未知调用，token 和偏移仅适用于该构建。
- `UniChatAI.ViewModels.SessionListViewModel.get_ToggleAiCommand`（`0x06001076`）的 IL15 载入 `0x06001039` 委托；该方法为异步包装，访问的状态机字段属于 `<ToggleAi>d__106`。证据 `ev_bef560cdcef5bb41082af2b33246125ba0602ebfbcc284f90e4dbf67af343824`。
- 状态机 `<ToggleAi>d__106` 的父类型为 `SessionListViewModel`（类型 token `0x0200026c`），其 `MoveNext`（`0x06001107`）可见以下调用边：IL55 `MembershipNotice.AllowShopOperation`；IL109 `ChatSession.get_IsOnline`；IL126 `CaptureReportingOwner`；IL160 `GetOwnedShopByIdAsync`；IL475 `IsCurrentOwnerSessionAsync`；IL616/983 `ChatSession.set_AiEnabled`；IL363/627 `RefreshAiEnabledPresentation`；IL407/693/801 `ShowToast`；IL1094 `RefreshSetupStateAsync`。证据 `ev_2e1ac5f15525cac2ca8244cef42f4f83b7f8f2a2b2083e6b01169c27d1909999`。
- 这些调用处于同一异步状态机的不同分支，**不证明它们每次依次执行**。具体条件、隐藏调用、保存提交/回滚、并发操作、平台接待状态与最终执行结果仍为 UNKNOWN。观察到 UI 更新或方法返回不等于实际自动回复成功。
- `SessionListControl.IStyleConnector.Connect`（`0x0600052a`）注册两个 Click 处理器；已解析的 `0x06000522` 有平台分组展开相关调用，`0x06000526` 可见 `RoutedEventArgs.set_Handled`。无法仅凭这些调用将本构建截图中的 AI 开关和上述 ViewModel 命令直接连起来。证据 `ev_539986893eb31dd27e2376cc712bc4f74f8165693d4a71ee44b3d49713f71792`。

## 旧构建补充线索，不当作当前绑定证明

旧样本 SHA-256 `638f8a642219aba236a9cdd90ddfda24421c704837c5437761347e2023b91c3f` 的 `temp/onedesk-rea/visual-20261026/decoded/views__controls__sessionlistcontrol.baml.json` 中，offset 12413 可见 `AiEnabled`、offset 12426 可见 `OneWay`、offset 12449 可见 `DataContext.ToggleAiCommand`。其来源见同目录 `rea-visual-provenance.json`；这说明旧构建同一资源中存在相关绑定线索，但旧 BAML 不可直接用作当前 DLL 的绑定、控件层次或运行效果证据。

## 当前项目差异及边界

- 当前 `ui/native_reception.py` 的 `_ShopCard` 有 AI 偏好开关，但明确 `setEnabled(False)`，只能展示状态；旁边的接待状态入口可打开该店铺管理。静态参考程序具有 AI 命令，但由于当前 BAML 绑定和实际交互未核验，还不能断言完整对齐或下结论称两个控件语义完全相同。
- 管理页 `ui/reception_shop_manager.py::_compact_policy` 通过 `_compact_scope_valid` 复核行、sid 和绑定，随后 `_change_policy` 请求暂停并调用 fleet；该守卫依赖管理页表格实例，不可直接复制为侧栏卡片身份保护。宽表 `_change_policy` 调用不一定带 guard。
- 本项目 `ReceptionFleetCoordinator.set_ai_enabled` 的内部二次暂停及结果原子性限制见 [AI 设置与暂停交接](HANDOFF_AI_POLICY_ATOMIC_146_20261108.md)。不能将普通返回当作店铺已停止或平台已送达；若增加侧栏切换，需先验证按压/释放店铺归属、绑定变更、重入及未知结果恢复，同时保留原有 DeepSeek、JEV 和接待防重语义。

本轮未启动目标程序或访问任何账户、网络、真实数据库；没有修改业务代码或发送消息。下一步须读取当前构建 BAML 或对授权测试环境做安全的可复现 UI 行为观察，验证具体绑定和操作结果。
