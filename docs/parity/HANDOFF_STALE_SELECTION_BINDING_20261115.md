# 选店绑定变化与试运行副作用：交接（2026-11-15）

## 范围与结论

本记录只涉及当前 UI 工作区的证据与 TEMP 假数据研究。禁止把本记录中的原型合入作为完整修复；没有操作真实账号、数据库、平台页面或真实试运行。现有代码的手动选店路径与待办提醒 guard 不同，不能简单把待办 guard 套到手动选择。

工作区：`F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent`。核对时 `ui/native_reception.py` SHA-256：`7bf7075dbea3c2d4bc9bc48c4cb22f5c72eb9dc5f23e923f0d074b78086ff631`。行号是该版本快照，后续修改须重新核对。

## 可复现的晚期绑定变化

1. TEMP 假客户端已打开店 A，假 once 与停止试运行函数均用 Mock。店 B 卡片按原 B 绑定构建。
2. 按店 B 卡体，入口预检和若干前置读取仍返回 B 的原绑定；模拟第 10 次对 B 的注册表读取时，同一 session_id 返回不同 `profile_dir`。
3. 两档 QT_SCALE_FACTOR（1、1.5）均可观察到 `once.cancel()` 和 `_stop_douyin_pilot(A)` 被调用，且用重绑后的 profile 创建了 B 的 FakeBrowser。最终 UI 可能回滚或又切回 A；最终选店正确不能证明中间没有副作用。
4. 这是故意模拟同步重入/绑定变化的假服务测试，不证明生产中已发生同类变化，也不代表任何真实 pilot 被停止。

复现脚本：`%TEMP%\selection-guard-late-toctou-test.py`，SHA-256 `8a00a2bd60677a6d6505faae4088acb362e8087cb3e9613a6e5cfdbbbfee9420`。它导入 `%TEMP%\independent-noop-review-1115\tests\test_noop_refresh_isolated.py`，该隔离夹具从自身 TEMP 根复制 Python/JS 白名单到新 TEMP 子目录，使用假注册表和 FakeBrowser，阻断常见 Python socket/DNS、Qt 网络方法、SQLite 与子进程。当前快照 `%TEMP%\independent-noop-review-1115\ui\native_reception.py` 为研究原型 SHA `4593a3b08ec57f9e5d80c342a6bee3c895086ee897d6487074ca935a3d916f9b`；应先核对它及夹具，再在假环境运行，不要在实际店铺中复现。脚本以“观察到副作用”为通过条件，因此显示 OK 只代表缺陷被复现。该隔离是进程内替身，不是系统级断网沙箱。

运行方式（从任意安全目录；路径为本机当前值）：

```powershell
& 'F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent\.venv\Scripts\python.exe' -X utf8 "$env:TEMP\selection-guard-late-toctou-test.py"
```

## 现有调用链与关键语义

- `_ShopCard.mousePressEvent` 的主体点击在鼠标按下时发出 clicked；`_activate_shop_item`（`ui/native_reception.py:5970`）设置列表当前项，触发 `_selection_changed`（5631）后调用 `open_session`。键盘选项变化也走 `_selection_changed`；状态按钮和右键菜单是独立路径。
- `open_session`（6598）先检查传入的提醒 `guard`；这个 guard 专为待办提醒设计，在其他试运行进行时拒绝切走。普通人工选店没有该限制，不能复用后悄然改变人工切店行为。
- 原手动路径中，`once.cancel()` 在 6624，切离活跃试运行时 `_stop_douyin_pilot(old)` 在 6649；目标记录读取在 6671，`ensure_session_browser` 在 6676。此顺序意味着如果目标绑定在前置核对之后变化，停机副作用可能先发生。
- `ensure_session_browser`（6795）在 6803 再次读取注册表、6811 将那份记录传给 browser factory，并在 6817/6821 绑定登录和自动回复控制。仅在调用 `open_session` 前检查一次，不约束后面的二次读取。
- `PlatformBrowser.__init__`（`ui/platform_browser.py:68,87-89`）会新建 QWebEngineProfile 并设置持久登录资料和缓存目录；`ReceptionAutoReply.bind_browser`（`ui/reception_auto_reply.py:825-831`）会变更目标浏览器绑定、推进 epoch 并调用 `core.invalidate_page`。因此把 `ensure_session_browser` 简单提前，也不是无副作用的只读预检，可能影响目标店资料或接待状态。
- 注册表 `get`（`core/embedded_sessions.py:356-359`）在进程内 `threading.RLock`（82）下读取并返回快照。当前静态证据不足以证明跨进程的原子绑定、条件创建及停止 pilot；不能宣称加一次复读就形成事务。
- 用户手动切店会推进菜单 epoch；目标浏览器同步发 loading 可推进身份 epoch（`ui/native_reception.py:7127` 起），页面 widget 改变也会推进 `_embedded_page_epoch`（6161）。把固定 epoch guard 无差别保留至导航末尾，会误拒本次合法 loading/切页；需区分由本次导航授权的变化与另一个操作造成的变化。

## UI 内原型的证据与限制

研究原型的入口检查可阻止“点击前已经重绑”的鼠标主体和键盘式选择；真实 Qt 加假服务下，切 B 的注册表读取中同步选择 C 时，旧 B 分支不会覆盖 C（该 C 测试的 open_session 使用替身，不等同真实导航）。它还验证正常鼠标选店、模拟 loading、嵌入式设置页返回原聊天、正常键盘切店的 Mock cancel/stop 次数。复现脚本分别为 `%TEMP%\selection-guard-precheck-test.py`、`selection-guard-nested-test.py`、`selection-guard-valid-loading.py`、`selection-guard-pilot-setup-test.py`。按卡体鼠标事件被重复传到列表的竞态也在 TEMP 原型中被测试过；没有生产或真实鼠标验收。

原型仍无法阻止上述第 10 次读取重绑，也没有全量原有 UI 回归；它不是可交付补丁，不应加载到正式客户端或用于开启接待。

## 留给业务/协作方的设计问题

1. 是否能提供跨读/页面创建的身份版本或租约，以及有条件验证/提交机制，使目标 session、profile、browser 归属与实际选店动作有明确的一致性边界？这需要内容/服务方评估，不能由 UI 单方假设 RLock 已解决。
2. 明确切离活跃 pilot、取消 once、保存草稿、创建/绑定目标 browser、打开页面、切换当前页的可接受顺序及失败恢复；特别区分“尚未执行”“已请求停止但未确认”“停止确认”和消息发送结果待核验。
3. 对 UI 使用独立的人工选店 guard 与原有提醒 guard；分阶段核验，保证旧选择不会覆盖读取中发生的较新第三店选择；合法选择、键盘、鼠标、嵌入式设置、加载中、浏览器重建和失败恢复都应有隔离回归。
4. 在授权的隔离店铺做真实端到端验证后，才能宣称该链路在目标平台有效；不得拿模拟测试代替平台送达或全店自动回复成功。

## 可重复的非生产诊断

项目内手动诊断脚本：`docs/parity/tools/stale_selection_diagnostic.py`。请仅在断网、无真实用户资料挂载的隔离环境中运行，并传入源码根目录；例如：

```powershell
python -I -X utf8 -B docs/parity/tools/stale_selection_diagnostic.py --source .
```

脚本复制源码到临时目录并使用假店铺、假浏览器和进程级拦截；这不是操作系统级沙箱。退出码 0 表示合成缺陷被观察到，不表示验收成功；退出码 2 表示未观察到该合成现象，不能据此证明安全。它不属于自动回归套件。

## 菜单 V8 合入后的复核

当前菜单 V8 的 `ui/native_reception.py` SHA-256 为 `3976987765e5d68c060c407d8613c673d03739c3f06499b86379fac5ba57deaa`。假服务按调用者在 `ensure_session_browser` 内注入重绑，仍观察到模拟取消 once、停止 pilot 和按新 profile 创建假浏览器；此次基线最终显示原页及草稿。入口预检研究原型同场景则最终显示另一页面、原草稿不在当前编辑框，因此未合入；这不证明持久草稿被删除或真实平台发生过重绑。

菜单 V8 已提供侧栏可见提示。选店及列表重建提示后续应使用共同的来源/请求代次，避免旧提示覆盖新操作；后续绑定校验仍需业务方明确条件创建、状态停止与版本一致性边界。
