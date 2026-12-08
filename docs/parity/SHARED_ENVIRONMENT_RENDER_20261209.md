# 共享环境渲染改造：QtWebEngine 可行方案（2026-12-09）

分支：`shared-environment`（从 `onedesk-shop-onboarding` 分出）。目标：对标 OneDesk `WebViewPool.GetSharedEnvironmentAsync` 的「共享渲染进程 + 每店 cookie 隔离」，降低低配机器（GTX 750 1GB 显存）跑多店的显存占用，避免 render_dead。

---

## 1. 为什么不能 1:1 复刻 OneDesk 的「共享环境」

OneDesk 用 **WebView2**，其架构是两层：

- `CoreWebView2Environment`（userDataFolder）→ 浏览器进程组（渲染进程按 environment 分）
- `CoreWebView2Environment` 下的多个 **Profile** → 每个 Profile 独立 cookie，但共享浏览器进程

即 WebView2 能把「渲染进程」和「cookie」解耦：共享 environment（共享渲染进程）+ 每店 Profile（隔离 cookie），这就是 `GetSharedEnvironmentAsync`（共享环境）+ `GetShopEnvironmentAsync`（每店环境）的底层。

而 lite 用 **QtWebEngine**，只有一层：

- `QWebEngineProfile`（storageName）→ 同时决定 cookie 存储 **和** 渲染进程分组（绑定在 BrowserContext/StoragePartition 上）

QtWebEngine 没有 WebView2 那种「Environment + Profile」的两层分离，`QWebEngineProfile` 把渲染进程和 cookie 绑死在一层。因此 **无法 1:1 复刻「共享渲染进程 + 每店 cookie 隔离」**。强行让多店共享一个 profile 会导致 cookie 串号（不同商家账号登录态互相覆盖），这是不可接受的。

## 2. 可行方案（QtWebEngine 下最接近「共享环境」）

### 2.1 `--process-per-site`（已加，`app.py`）

QtWebEngine 进程模型三种：`Process-per-Site-Instance`（默认，每店每实例一个渲染进程）、`Process-per-Site`（同 site 共享渲染进程）、`Single-Process`。

lite 5 家拼多多店都访问 `mms.pinduoduo.com`、4 家抖音店都访问 `im.jinritemai.com`。默认模型下 9 店 = 9 个渲染进程；`--process-per-site` 下同 site 共享，理论上约 2 个渲染进程（拼多多 1 + 抖音 1）。

- 实现：`app.py` 在 `QTWEBENGINE_CHROMIUM_FLAGS` 里追加 `--process-per-site`，由 `VUTIDE_PROCESS_PER_SITE` 环境变量控制（默认开启，`0/false/no/off` 关闭回退）。
- **不确定性**：Chromium 的 `Process-per-Site` 是否跨 `QWebEngineProfile`（BrowserContext）共享渲染进程，需真机验证（见 §3）。cookie 仍由 browser 进程按 profile 隔离，渲染进程共享不影响登录态隔离。
- 代价：同 site 店共享渲染进程，一家店的页面崩溃可能拖累同平台其他店（robustness 下降）；安全性略降（但都是用户自己的店铺数据）。

### 2.2 渲染壳池化（`--process-per-site` 之外的第二重保障）

`page-pool`（`ui/reception_page_pool.py`）已默认开启（`VUTIDE_PAGE_POOL=1`），限制同时活跃的渲染壳数量（`max_active=3`），闲置店挂起、有消息/义务唤醒。这是**确定有效**的降显存手段，与 `--process-per-site` 叠加：即使 `--process-per-site` 跨 profile 不生效，池化也能把同时活跃的渲染进程从 9 个压到 3 个。

## 3. 真机验证步骤（需在 GTX 750 或低配机器执行）

1. 用 `pythonw.exe app.py` 启动，跑满 9 家店准入。
2. 观察渲染进程数（任务管理器 / `wmic process where "name='QtWebEngineProcess.exe'"`）：
   - 若 `--process-per-site` 生效：约 2 个 QtWebEngineProcess（拼多多 1 + 抖音 1）
   - 若无效：仍每店 1 个，但 page-pool 会把闲置店挂起（约 `max_active=3` 个常驻）
3. 观察显存（`nvidia-smi`）不再打满、无 render_dead、fleet 收敛 9/9 RUNNING。
4. 若 `--process-per-site` 导致同平台店互相拖累（一家崩全崩），设 `VUTIDE_PROCESS_PER_SITE=0` 回退，仅靠 page-pool 池化。

## 4. 后续可选（未实施）

- 若真机验证确认 QtWebEngine 无法跨 profile 共享渲染进程，且 page-pool 池化仍不够，则唯一根治方向仍是换显存 ≥4GB 的显卡（记忆已记录），或长期迁移到 WebView2/CEF 渲染引擎（大重构，暂不纳入）。
