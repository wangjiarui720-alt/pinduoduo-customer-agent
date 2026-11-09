# OneDesk 侧栏退出与删除入口：当前版本静态证据

## 范围

只读分析 `G:\客服软件\OneDesk AI.dll`，SHA-256 `D17D91995D0CDC3611E0034D4957EFF59F2487DFB2AC44A8E845DC5CDBEB0EC0`。本机 REA 6.7.0 的 `rea-dotnet-static` 返回 `metadata.status=partial`，有未解析调用，token 及 IL 偏移只适用于该构建。未加载或执行目标程序，未访问真实账号、网络及数据库。

当前 DLL 的 `OneDesk AI.g.resources` 哈希、`views/controls/sessionlistcontrol.baml` 提取方式、BAML 哈希和 framing 限制见 [REA_SIDEBAR_BINDING_151_20261108.md](REA_SIDEBAR_BINDING_151_20261108.md)。

## 入口与触发链

- 同版本 `sessionlistcontrol.baml` 记录在 offset 8976 显示“退出店铺登录”，附近 offset 9009 为 `Data.CloseSessionCommand`；offset 9151 显示“删除会话”，附近 offset 9178 为 `Data.DeleteSessionCommand`。这是资源里的控件及绑定线索，并不证明菜单在每种状态下都可用或实际执行成功。
- `UniChatAI.ViewModels.SessionListViewModel.get_CloseSessionCommand`（`0x0600107a`）IL15 创建目标 `0x0600103e` 的委托；`get_DeleteSessionCommand`（`0x0600107b`）IL15 创建目标 `0x06001040` 的委托。两者均为异步包装；状态机字段归属分别对应 `<CloseSessionAsync>d__111` 和 `<DeleteSessionAsync>d__113`。REA 证据 `ev_bef560cdcef5bb41082af2b33246125ba0602ebfbcc284f90e4dbf67af343824`、`ev_a9aec9af1159781ba13073cdc09233f7e1f8b7d2a6992452e20e5d5416851b3b`。
- `<CloseSessionAsync>d__111.MoveNext`（`0x060010ed`）可见 `AllowShopOperation`（IL40）、`LogoutSessionRequested` 委托访问及调用（IL103、147、158）、`MarkSessionExpiredAsync`（IL263）和 `ShowToast`（IL395、462）调用边。它包含异步等待和异常处理；各条件、委托具体内容、Cookie 或平台退出是否完成均为 **UNKNOWN**。
- `<DeleteSessionAsync>d__113.MoveNext`（`0x060010ef`）可见 `AllowShopOperation`（IL39）、`ShowDualConfirm`（IL252）、`DatabaseService.DeleteShopAsync`（IL291）、集合移除、`ResolveSelectionAfterDelete`（IL426）、`set_SelectedSession`（IL431）及 `ShowToast`（IL538）调用边。不同位置可能属于不同条件或异常分支，不能仅凭调用边推断完整顺序、数据库事务、文件清理、取消或失败恢复行为。尤其不能只凭“删除会话”的文案判断其只删除界面显示；它有 `DeleteShopAsync` 调用边，但具体删除范围仍为 **UNKNOWN**。

## 本项目差异及约束

当前 `ui/native_reception.py` 侧栏右键菜单提供“暂停接待并打开登录页”，说明是否退出或需要扫码以平台页面为准，不声称清除了登录状态；删除入口在侧栏“删除店铺”按钮和 `ui/reception_shop_manager.py` 管理页中，右键菜单没有对应删除项。`ui/reception_shop_manager.py::_delete_sessions` 的确认文案明确将请求停止接待和清理本机登录绑定，并保留知识库及 AI 配置；发送结果或停止状态未确认时可能无法完成。这里只说明源码和文案，不代表实际删除或重新登录已验收。

用户已明确要求**保留知识库及 AI 配置**。不得为追求参考外观而扩大删除范围；不能以参考提示或方法名推断参考软件真正删除的全部数据。若增加右键入口，必须复用本项目现有删除确认与失败保护，并在触发、确认及执行前核验原店铺绑定和操作代次；切店或身份改变不得把操作落到其他店铺。真实平台退出、扫码、删除后的重登、异常恢复和双方一致性仍需授权环境中的具体场景验证。
