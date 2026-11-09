# Owned-store 暂停错误展示：隔离调查交接

日期：2026-11-08。范围是抖音和新版拼多多共用的 embedded-page owned-store 路径，重点检查自动接待发生错误后的界面状态。此次未读取真实账号、数据库、配置或日志，未操作客户端、连接平台或发送消息，也未更改业务代码或 UI。

## 观察与边界

现有 UI 在本店暂停时可能不展示导致暂停的具体控制器错误。举例来说，`ui/reception_auto_reply.py:898–905` 有“发送核验上下文未能保存，本轮未提交回复”的错误；`ui/native_reception.py:2293–2294,2340–2347,2795–2816` 则可能选择通用暂停或账号及消息源文案。这是状态展示信息不足的证据，不证明消息数据丢失，也不证明线上发生过该错误。

以下两个实验彼此独立，使用合成数据；它们并非同一次全栈业务运行，也不证明平台收发或送达成功。

## 实验一：控制器、runtime 和 UI

- 使用 Qt offscreen 和临时测试 registry，复用 `tests/test_reception_store_runtime.py` 的真实 `StoreProductionNativeAutoReplyController`、真实 `StoreReceptionRuntime` 与 fake source、focus、transport；将控制器状态信号连接到 `tests/test_reception_store_wiring.py` 中真实 `NativeReceptionUI._auto_status_changed`。测试将两个 fixture 的合成店铺 ID 显式映射，runtime trace 通过 patch 禁用。没有真实平台访问。
- 给已就绪的 runtime 发出 `ERROR`，详情为合成字符串。实际捕获的 UI 信号顺序是内层 `PAUSED`，然后外层 `ERROR`；runtime 快照为 `phase=PAUSED, reason=CONTROLLER_PAUSED`。当时 `auto_states` 与 `auto_outcomes` 都记录该 ERROR，但当前状态栏没有展示错误详情。
- 在 UI 侧注入合成 fleet 快照 `phase=PAUSED, reason=BACKEND_NOT_ENABLED, enabled=False, ready=False` 并刷新，实际状态栏为“本店未运行 · 需要核对账号和消息源”，仍不包含错误详情。该 fleet 快照为注入，不是此实验中真实 fleet 的执行结果。
- 随后额外发出合成 `PAUSED` 事件，`auto_states` 与 `auto_outcomes` 均被更新为 PAUSED；原 ERROR 不再可从这两个字典取得。该后续事件是专门构造的覆盖实验，不表示所有生产流程都会发生第二次 PAUSED。
- 使用 ASCII 合成错误、对原生中文标签做 Unicode 字符串断言，实验通过。测试只证明上述受控场景的代码行为。

## 实验二：fleet 原因归一

独立使用真实 `core.reception_fleet.ReceptionFleet`，registry 和 adapter 均是 `tests/test_reception_fleet.py` 中的纯内存 fake。先启用合成拼多多店，再令 adapter metadata 表示 `PAUSED/CONTROLLER_PAUSED`，没有未确认发送：

| fake inspect 的 ready | reconcile 输出 phase | reconcile 输出 reason |
| --- | --- | --- |
| `True` | `PAUSED` | `BACKEND_NOT_ENABLED` |
| `False` | `PAUSED` | `SOURCE_OR_PAGE_NOT_READY` |

这证明 fleet 的结果取决于 inspect 状态，不能只由 `CONTROLLER_PAUSED` 推断唯一最终文案。它也不证明任何真实平台当前处于这两种状态。

## 生命周期关联缺口

- `ui/reception_store_runtime.py:317–318` 每次创建 run 时产生内部 `token`；`_current` 使用对象身份判断有效 run（242–244），source 事件也携带 token。
- runtime 的公开 `metadata()` 返回 phase、reason 等，但未返回 run token 或能与控制器错误绑定的生命周期序号（646–660）。`status_changed` 发布的是 sid 与 metadata（138、246–247）。
- `ui/reception_auto_reply.py:506–507,574–576` 的控制器状态信号只有 sid、kind、text，没有 run token、generation 或错误事件序号。页面 `_epochs` 用于页面绑定和刷新身份校验（775、787–790），不是公开的本次接待暂停标识，不能仅凭当前 epoch 将无 token 的错误归属于某次暂停。
- `ui/native_reception.py:2555–2561` 的 `auto_states` 和 `auto_outcomes` 都按店铺存储最近状态，不保留错误与暂停的关联。同步重入与后续状态覆盖已经在实验一观察到。因此，仅凭 sid、顺序、当前 phase/reason、最后一个 ERROR 或读取私有 `_runs`，无法可靠排除旧错误被错误归于新 run 或新暂停。

## 交接建议

暂不把旧 `auto_outcomes` 或 `auto_states` 中的 ERROR 直接追加到当前暂停文案。请业务侧评估一个可验证的生命周期关联契约：例如让错误事件与暂停快照均携带同一个不含业务隐私的 run 标识和必要的事件序号，并清楚定义重入、重启、切店和旧事件拒收语义。此为待设计方案，并非现有能力；不得通过 UI 猜测补齐。

若后续实施，仅在能证明错误属于当前暂停时展示；独立店铺隔离，避免新 run 沿用旧错误，覆盖同步和延迟事件、重连以及显式暂停。必须保留 `SENT_UNVERIFIED` 的高优先级提示（`ui/native_reception.py:2348–2359`），不得把未知送达渲染为失败或成功。最后另行执行真实平台验收，区分本地测试与平台送达。
