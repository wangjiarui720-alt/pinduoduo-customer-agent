# OneDesk 店铺新增 + 渲染架构 对齐基准（2026-12-09）

对齐对象：OneDesk AI 2.5.6（本机 `G:\客服软件\OneDesk AI.dll`，SHA256 `63379de996406b12e2ec920e380aa2cc6e5a75fd55ac01e9ff76f5fd86654864`，WPF .NET 8）。本分支 `onedesk-shop-onboarding` 的目标：店铺新增逻辑（功能链路 + UI）1:1 对齐，渲染架构按 OneDesk 的池化方式改造，交付给低配机器不因硬件卡顿。

逆向方法：craft-anything MCP `managed_members_list`（ILSpy 未安装，用内置 .NET 元数据引擎），直接读取当前 DLL 的 `UniChatAI.Views.Controls.WebViewPool` / `UniChatAI.ViewModels.SessionListViewModel` / `UniChatAI.ViewModels.WebViewModel` 三个类型的成员签名。

---

## 1. 渲染架构（防卡顿的核心）

### 1.1 对标软件的做法：WebViewPool 池化，而非每店常驻

OneDesk 用 `WebViewPool`（`UniChatAI.Views.Controls.WebViewPool`）承载所有店铺的平台网页。核心是**「原生外壳 + WebView2 池化」**，不是「每店一个常驻渲染网页」。

关键公共 API（从方法签名反推）：

| 方法 | 作用 |
|---|---|
| `GetOrCreateAsync(int shopAccountId, string platformKey) -> Task<WebBrowserControl>` | **按需获取或创建**某店的 WebView 控件（池化核心） |
| `Show(int shopAccountId)` | 显示某店 WebView |
| `HideIfInactive(int shopAccountId)` | 不活跃则隐藏 |
| `HideAll()` | 全部隐藏 |
| `Remove(int shopAccountId)` / `LogoutAsync` / `RemoveDeletedShop` / `CleanupAll` | 移除/清理 |
| `GetSharedEnvironmentAsync() -> Task<CoreWebView2Environment>` | **共享环境**（多店共用） |
| `GetShopEnvironmentAsync(int shopAccountId, string platformKey, ct)` | **每店环境**（隔离 profile） |
| `EnsureMonitoringAsync` / `ShowReadyAsync` / `WaitForVisibleDisplayReadyAsync` | 监控就绪 / 显示就绪 |
| `ExecuteScriptAsync(shopAccountId, script)` / `ExecuteScriptWithResultAsync` | 按店执行 JS |
| `IsStartupReady` / `IsActiveSession` / `HasReadySession` / `HasActiveView` | 状态查询 |

### 1.2 池的数据结构（字段，名字混淆但类型清晰）

```
Dictionary<int, WebBrowserControl>              # 池：shopAccountId -> WebView 控件（按需创建）
Dictionary<int, Task<WebBrowserControl>>        # 进行中的创建任务（防并发重复创建）
Dictionary<int, Task>                           # 进行中的其他任务
HashSet<int>                                    # 某集合（活跃店）
Dictionary<int, int>                            # 映射
Dictionary<int, DateTime>                       # 时间戳（最后活跃时间，闲置判定）
SemaphoreSlim ×2                                # 并发控制
int ×2                                          # 计数器（池大小/并发上限）
CoreWebView2Environment (×多个)                  # 共享环境 + 每店环境
Task<CoreWebView2Environment> (×多个)            # 环境创建任务（防重复创建）
```

### 1.3 三种环境创建路径（private 方法，从签名反推）

- `GetSharedEnvironmentAsync`（共享环境）：一个 `CoreWebView2Environment` 供多店复用 —— **共享浏览器进程/渲染进程**，是显存占用低的根因。
- `GetShopEnvironmentAsync(shopAccountId, platformKey)`（每店环境）：需要 cookie/登录隔离的店用独立 `CoreWebView2Environment`（独立 userDataFolder）。
- 多个 `static string` 方法（`KOAfyZo9SA` / `zDGfAaqAbH` / `FnJflBfte5`）与 `CkZfLD43rA(CoreWebView2Environment) -> string`：构造/读取环境目录路径与隔离键。

### 1.4 关键结论

OneDesk **不每店常驻一个渲染进程**，而是：
1. **池化**：`Dictionary<shopAccountId, WebBrowserControl>` + `GetOrCreateAsync`，按需创建、可复用。
2. **显隐**：`Show/HideIfInactive/HideAll`，只有当前活跃店可见/渲染，其余隐藏。
3. **共享环境**：`GetSharedEnvironmentAsync` 让多店共享同一个 WebView2 环境（共享渲染进程），只有需隔离登录态才 `GetShopEnvironmentAsync` 走每店独立环境。
4. **并发与闲置控制**：`SemaphoreSlim` 限并发、`Dictionary<int, DateTime>` 记最后活跃时间做闲置回收。

---

## 2. lite 现状对比

| 维度 | OneDesk | lite（当前） |
|---|---|---|
| 外壳 | WPF 原生控件（会话列表/店铺管理/加店面板 53 个 BAML 页面），零网页渲染 | Qt 原生控件（native_reception.py / reception_shop_manager.py），已具备 |
| 平台网页 | WebView2 池化（WebViewPool + GetOrCreate + Show/Hide） | 每店一个 `QWebEngineProfile`（独立）+ `QWebEngineView`（**常驻渲染**） |
| 渲染进程数 | 共享环境 + 池化 → 少（共享 + 按需） | 每店独立 profile → 9-11 个渲染进程常驻 → 吃满显存 render_dead |
| 登录隔离 | 共享环境为主，需隔离才每店环境 | 每店独立 profile（隔离彻底但代价是每店一个渲染进程） |

**改造方向**：把 lite 的「每店常驻 QWebEngineView + 每店独立 profile」改成「渲染壳池化 + 显隐 + 共享/每店环境」，与 OneDesk 的 WebViewPool 同构。现有 page-pool（`ui/reception_page_pool.py`，默认关闭）是雏形，但方向是「销毁 view 挂起」，需按 OneDesk 的「GetOrCreate 池化 + 显隐 + 共享环境」重做。

---

## 3. 店铺新增链路（功能对齐）

### 3.1 OneDesk 的添加店铺流程（SessionListViewModel）

| 步骤 | 命令/方法 | 说明 |
|---|---|---|
| 显示平台选择面板 | `ShowPlatformSelectionCommand` → `IsSelectingPlatform = true` | 「选择平台类型」面板展开，列出 `Platforms` |
| 选择平台 | `SelectPlatformCommand : IAsyncRelayCommand<IPlatformHandler>` | 点击平台图标，打开该平台登录页（扫码） |
| 登录成功 | `OnLoginCompletedAsync : Task<bool>`（对应 HandleLoginSuccessAsync） | 提取平台账号 → cookie domain → 解析账号 → 保存序列化 cookie → 更新店铺 → 构建客服工作台 URL → Navigate |
| 关闭面板 | `ClosePlatformSelectionCommand` | 取消选择 |
| 店铺上限 | `RecommendedShopLimit : int` | 推荐店铺数上限（配额） |

### 3.2 OneDesk 平台入口（U0 证据 ui-observation.json）

抖音、拼多多、快手、微信、淘宝、天猫、小红书、京东(disabled) —— 8 个平台入口。

### 3.3 OneDesk 添加店铺 UI（sessionlistcontrol.baml，module 26）

- 空态标题：「暂无店铺」（15 号字）
- 空态副文案：「先添加一个平台店铺，扫码登录后即可开始聚合接待和 AI 回复。」（12 号字）
- 按钮：「添加店铺」（124×34，Margin 0,18,0,0）
- 面板标题：「选择平台类型」（16 号字）
- 平台图标：28×28
- 引导步骤文案：「01 添加店铺」「注册登录 → 添加店铺 → 右键基础设置 → AI 与兜底 → 商品导入学习 → 检查店铺开关与策略 → 查看质检与算力」「1 添加店铺并完成平台登录」「2. 在平台页面完成扫码或账号登录，按要求处理安全验证。」

### 3.4 lite 现状对应

- `ui/native_reception.py`：`add_platform()`（自定义网页平台）、`create_shop()`（独立 profile + 平台登录）、`_build_add_shop_sidebar()`（侧边栏平台选择器）
- 扫码登录已实现（B-01，独立 profile），新店自动接待已实现（NEW_SHOP_RECEPTION_SCOPE_20261204）
- 2026-12-09 已对齐：平台入口按 OneDesk 8 平台顺序呈现（抖音飞鸽、拼多多、快手、视频号、淘宝、天猫、小红书、京东(disabled)），图标 28×28，「选择平台类型」标题 16 号字，引导步骤常驻显示；空态为「暂无店铺」15 号字 + 12 号副文案 + 124×34「添加店铺」按钮。

---

## 4. 本分支实施顺序

1. 店铺新增 UI 1:1（「选择平台类型」面板 + 8 平台入口 + 28×28 图标 + 空态/引导文案）
2. 店铺新增功能链路对齐（选平台 → 扫码 → OnLoginCompletedAsync 等价链路 → 身份核验 → 自动接待）
3. 渲染架构改造（QWebEngineView 池化 + 显隐 + 共享/每店 profile），替代每店常驻渲染
4. 回归测试 + 低配机器验收
