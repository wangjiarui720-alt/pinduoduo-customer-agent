# 抖店二维码 WebView2 迁移规划（2026-12-22）

## 背景与结论

抖店/抖音店铺需重新扫码登录时，登录页切「扫码登录」后只有 app logo、无二维码。
根因已定位（见 memory）：抖店二维码 SDK 依赖 WebGL 生成二维码；vutide-lite 用
PyQt6 QtWebEngine，在 `--disable-gpu` + `WebGLEnabled=False` 下 WebGL 不可用。

三条 QtWebEngine 路径均已实测堵死：
- 软件渲染 `--disable-gpu` → WebGL=NONE，二维码不出（稳定，但无解）
- 硬件 GPU `VUTIDE_WEBENGINE_GPU=1` → GTX 750 1GB 显存不足，render_dead
- `--disable-gpu` 去掉 + SwiftShader → 向日葵虚拟显示下渲染进程卡死

OneDesk AI（.NET WPF + WebView2 / Edge Chromium 131，不用 `--disable-gpu`）
同页面二维码正常、交互流畅 —— 已实锤。**WebView2 是唯一能对齐 OneDesk 的路。**

## 迁移边界（已摸底）

`PlatformBrowser`（`ui/platform_browser.py`，932 行，~60 方法）深度绑定 QtWebEngine，
依赖项：
- `QWebEngineProfile`（每店独立 profile + cookie 隔离）
- `setLifecycleState(Discarded/Active)`（挂起/唤醒，页面池语义）
- `runJavaScript` / `QWebEngineScript`（DOM 注入、身份探针、SDK HTTP 预算）
- CDP 调试端口（`owned_debugging_port`，所有消息扫描/焦点/回执对账走这里）
- popup 管理、download、zoom、eventFilter

上层依赖（改内核会连坐）：
- `ui/native_reception.py`（9577 行）`isinstance(page, QWebEnginePage)`
- `ui/reception_native_input.py` `QWebEngineView.forPage()`
- `ui/reception_sdk_http_budget.py` `QWebEngineScript` 注入
- `core/reception_dom.py` 直接跑在 QWebEnginePage 上
- `ui/reception_store_cdp_transport.py` / `reception_store_runtime.py`

**全量替换 QWebEngineView → WebView2 等于重写大半个接待自动化，风险是 10 店停摆。**

## 方案对比

| 方案 | 做法 | 工程量 | 风险 | 对齐 OneDesk |
|---|---|---|---|---|
| A 全量迁移 | PlatformBrowser 底层全换成 WebView2（comtypes 调 COM） | 极大（重写 platform_browser + native_reception + input + dom + cdp transport，几十文件） | 极高，自动回复可能停摆 | 完全 |
| B 登录页单独 WebView2 | 仅登录页用 WebView2 渲染（能出二维码），扫码成功后 cookie 回灌 QtWebEngine profile，聊天/工作台继续用 QtWebEngine | 中（新增一个 WebView2 登录宿主 + cookie 同步） | 中低，不动聊天自动化 | 登录页完全对齐 |
| C 独立 WebView2 登录器 | 扫码时弹独立 WebView2 窗口，扫完导出 cookie 给 QtWebEngine | 小（独立工具） | 低 | 部分 |

## 推荐：方案 B（登录页单独 WebView2 + cookie 回灌）

理由：二维码只在**登录页**需要；登录成功后的飞鸽工作台（聊天、消息扫描、
自动回复）完全依赖 QtWebEngine 的 CDP 自动化，这部分稳定且与二维码无关。
只把「登录这一步」换成 WebView2，动的地方最小、风险可控，且登录体验与
OneDesk 完全一致（同样的 WebView2 内核出二维码）。

### 关键难点与风险
1. **cookie 回灌**：WebView2 与 QtWebEngine 都是 Chromium，cookie 格式同源，
   但要把 WebView2 用户目录里的抖店 cookie（ttwid/sessionid 等）写回
   QtWebEngine 每店 profile 的 cookie 存储，或直接让 QtWebEngine 登录页
   跳转到工作台（复用 WebView2 已建立的登录态）。需验证。
2. **WebView2 嵌入 Qt 窗口**：用 `QWindow.fromWinId(hwnd)` 包裹 WebView2 的
   HWND，或用独立子窗口；前者更顺滑但需处理焦点/层级。
3. **comtypes 调 WebView2 COM**：venv 已装 comtypes 1.4.17 + pywin32，可行。

### 落地步骤（分阶段、可回退）
1. 写最小 WebView2 登录宿主（`temp/_webview2_login_probe.py`）：comtypes 调
   CoreWebView2，打开抖店登录页，CDP 验证二维码出现 —— 先证明本地可行。
2. 实现 cookie 回灌：扫码后把 WebView2 的抖店 cookie 写回 QtWebEngine profile，
   或导航 QtWebEngine 到已登录工作台，验证免扫码进入。
3. 集成到 `PlatformBrowser.login()` 路径：登录态缺失时走 WebView2，成功后切回
   QtWebEngine 工作台。
4. 回归测试 + 5 家待登录店实测扫码。

## 地基验证结论（2026-12-22 已做）

- `WebView2Loader.dll` 存在于 `G:\客服软件\WebView2Loader.dll`（OneDesk 目录，159KB），
  纯 Python 用 ctypes 可加载（`os.add_dll_directory` + `ctypes.WinDLL`），关键导出
  `CreateCoreWebView2EnvironmentWithOptions` / `GetAvailableCoreWebView2BrowserVersionString`
  均存在 —— **不经 pywebview 也能直接调 WebView2 COM**（venv 已装 comtypes 1.4.17 + pywin32）。
- 系统 WebView2 Runtime 131.0.2903.112 已装，目录内还有 `cookie_exporter.exe`（官方 cookie 导出）。
- OneDesk 同页面二维码正常已实锤 → WebView2 出二维码的前提成立。

## 用户决策（2026-12-22）
选择**方案 A：全量迁移**（PlatformBrowser 底层全换 WebView2，彻底对齐 OneDesk）。

## 方案 A 分阶段路线图（每阶段可独立验证、可回退）

### 阶段 0：地基验证（已部分完成）
- [x] ctypes 加载 WebView2Loader + 确认 COM 导出
- [x] 原生 .NET WebView2 host 打通：二维码渲染成功 + CDP 端口可被 Python 连接（`temp/webview2_host`）
- [x] 验证 WebView2 的 cookie 存取（host `get_cookies` 命令，导出 9 个抖店 cookie）

### 阶段 1：独立 WebView2 登录宿主（不动现有 QtWebEngine）— ✅ 已交付
- `ui/webview2_login_host.py`（登录页加载 + `reception_page_kind` 路由判定 + `export_cookies`）
- `ui/webview2_host_client.py`（subprocess + JSON-lines stdio 协议 + 后台读线程 + 按 id 匹配）
- 实测：route='login' → 导出 9 个抖店 cookie，优雅退出 code=0

### 阶段 2：cookie 回灌 QtWebEngine — ❌ 已废弃（方案 A 全量迁移下不再需要）
- 原方案 B 需要把 WebView2 导出的 cookie 回灌 QtWebEngine；方案 A 直接换内核，
  WebView2 与 QtWebEngine 的 profile 用 `profile_dir + "_wv2"` 隔离、互不共用。

### 阶段 3：PlatformBrowser 底层替换 — ✅ 代码已落地
- `ui/webview2_browser.py`：`WebView2Browser` 鸭子类型 QWidget，实现 PlatformBrowser
  契约（page_state/avatar_ready 等信号 + open/login/suspend/resume/run_page_script/
  reload/dispose 等方法 + session/view/profile/_disposed 属性）。
- 关键语义对齐：`runJavaScript` 异步（后台线程阻塞 eval + QTimer 投递回调）；
  `view.page()`/`profile` 稳定引用；`profile.persistentStoragePath()` 返回
  `session["profile_dir"]`；`page.devToolsId()`/`devtools_port()` 提供 CDP endpoint。

### 阶段 4：上层依赖替换 + 回归 — ⏳ 部分完成，收窄为抖店优先
- **开关已注入到生产浏览器创建点**（2026-12-23 修正）：生产路径 `main_ui.py`
  用 `create_store_reception_bundle` → `OwnedNativeStoreSource`（非 CDP transport），
  浏览器实际在 `ui/native_reception.open_session`（`self.browser_factory` 为 None →
  `PlatformBrowser`）创建；原先只改 `reception_store_cdp_transport._create_browser`
  是**死代码**（该 manager 仅 `create_cdp_store_reception_bundle` 可选路径使用，
  生产不经过）。现已把切换逻辑统一收敛到
  `ui.webview2_browser.webview2_browser_class_for(session)`（开关 + 平台白名单判定），
  并同时注入两个 browser factory 注入点：
  - `ui/native_reception.open_session`（生产，OwnedNativeStoreSource 经它跑读者 JS）
  - `ui/reception_store_cdp_transport._create_browser`（可选 CDP transport 路径）
- **平台白名单可配置**：`VUTIDE_WEBVIEW2_PLATFORMS`（逗号分隔，默认 `douyin`）。
  pinduoduo/kuaishou/weixin_store 的消息扫描走 `OwnedNativeStoreSource` 的
  `runJavaScript` 读者 JS，在 WebView2 host eval 下尚无端到端验证；小红书是外部
  客户端 CDP 托管（EvaEndpoint，无 `.view`），永不在白名单。逐平台验证后再扩。
- `WebView2Browser` 补齐契约：`shop_name_ready` 提取（kuaishou/weixin_store 店名）、
  host 启动失败显式上抛 error（不再静默吞掉）、`_start_host` 失败置关闭态。
  `avatar_ready` 仍声明但未实现提取（头像缓存，纯 UI，待补）。
- 测试：`tests/test_webview2_migration.py`（13 项：`webview2_browser_class_for`
  开关/白名单语义 + `_create_browser` 平台路由 + 契约面 + 包装层冒烟），连同
  CDP transport / 工厂测试（27 项）全绿。

## 待办（下一步）
- 对一家抖店做**真实端到端冒烟**（`VUTIDE_WEBVIEW2_ENABLED=1` 下重启）：
  确认生产路径 `open_session` 实际创建 `WebView2Browser`、登录页真实出二维码、
  消息扫描/回执跑通，再谈扩展到其余平台。
- 逐平台验证后，把 `VUTIDE_WEBVIEW2_PLATFORMS` 扩到
  `douyin,pinduoduo,kuaishou,weixin_store`（或逐个追加）。
- 补齐 `WebView2Browser` 的 `avatar_ready` 头像提取（可选，纯 UI）。
