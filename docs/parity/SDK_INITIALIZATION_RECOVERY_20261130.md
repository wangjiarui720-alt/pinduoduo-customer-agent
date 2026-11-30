# 飞鸽历史初始化失败：定位、有限恢复与验收

日期：2026-11-30。工作树 `codex/pdd-receipt-recovery-20261026`，起点 `d791b81`。本轮未重写接收、调度、数据库、生成或发送确认。

## 已观察的阻断

正式宿主 42580 的四个飞鸽页面曾同时显示可见、在线和来源 ACTIVE，但 `im.initialized` 的浏览器原生 Promise 状态均为 pending。不能用这些界面状态证明 SDK 已可发送。

同一自有页面的静态函数闭包枚举确认：`InitResult.Succeeded = 3`，`5 = PrepareHistoryForInboxError`。`innerInit` 遇到非成功结果就抛出；外层 facade 的成功分支才解除 initialized。底层 `BytedIM.init` 将收件箱历史准备失败映射到 5。00:19 至 00:33 的独立读取还确认了当前 core 的 `ctx.initResult = 5`。因此这里不是把编号猜作状态，也不是仅凭函数名作判断。

另一次原页面读取已进入 core 状态 1，原错误对象消失，表明平台可能自行重试。故新版要求 facade 和当前 core 同为 5、初始化任务已清空、重试锁关闭，才认定为本项已结束的失败。初始化中的旧结果不作为失败证据。

重启后两个独立页面进一步读到错误类型 1010，脱敏消息为 `req: 2043([id]) max retry times limit exceeded`。这证明收件箱历史请求的重试已耗尽；具体网络、存储或服务端拒绝原因仍为 UNKNOWN。证据为 `temp/sdk-new-error-classify-20261130.log`。随后单页 XHR/Fetch 元数据观察只见 `coreMotionData` HTTP 200，不覆盖 SDK WebSocket 命令 2043，不能据此认定网络正常。本轮没有调用猜测参数的 SDK init、修改平台原型或强行解除 Promise。

## 最小修改

- `core/reception_douyin_sdk_send.js`：发送前只读检查上述明确失败。preflight 在平台检查、SDK 发送及 nonce 创建前返回 `SDK_HISTORY_INITIALIZATION_FAILED`。直接 send 同样保护；旧 nonce 的 outcome 查询和去重语义保持原有优先级。
- `ui/reception_auto_reply.py`：识别固定诊断码。只有宿主尚未排入实际发送指令的 preflight 拒绝才沿用原有 verified-not-sent 路径，不生成新的发送不明保护。
- `ui/reception_sdk_health.py`、`ui/reception_fleet.py`：每店至多每 120 秒检查一次，每个 fleet tick 最多检查一店；未满足条件和读取失败也进入冷却，避免主线程反复读取注册表。仅真实 owned transport 的后台抖音页参与。当前店、试运行、人工暂停、删除、身份未核验、在途生成/发送及未知发送均跳过。
- 同一页面的原只读快照还必须证明账号、文档、输入框为空、无附件且未渲染中。回调在 10 秒内重新核验所有本机绑定，再复用 `capture_page_resume` 和正常 reload。重载每店至少间隔 600 秒；恢复就绪仍需新文档、账号和消息来源重新核验。

读取不能确认空输入或状态时，保持原页面。既有派发、回执、买家防重和人工任务均未清除。DeepSeek 与 JEV 接口未改；JEV 仍仅建议。

## 验证记录

旧版隔离复现：失败状态下 preflight 仍 READY，send 仍调用一次平台检查和发送。修复后的新增检查覆盖零平台调用、零 nonce、失败能力探测、正在重试、core 与 facade 不同、访问器不调用、旧派发回执保留。

- 18 个实际模块、327 项唯一模块用例全部通过，汇总为 `temp/sdk-init-verification-summary-20261130.json`。
- 首次回归误填一个不存在的测试模块名。原错误报告保留，汇总只校验实际存在且全部通过的 18 个明确模块；没有删除或跳过失败用例。
- 自动恢复专项最初暴露旧注入适配器夹具的 set_enabled 会写偏好；生产适配器本来有不写偏好的 stop_runtime。夹具改为准确模拟现有生产契约，原“不写偏好”断言保留。最终专项 8 项通过。
- 原 `scripts/run_regression.py` 的执行流程另验恢复、页面续接、新店接入 3 模块 27 项：ALL OK，报告目录 `temp/sdk-health-run-regression-final-20261130/`。前一轮 26 项报告保留。
- `scripts/verify_delivery.py`：FAIL 0，保留 2 项原有警告。语法与相关 diff 检查通过。

现场旧页面只读能力探测已返回上述错误。单独执行的后台店铺恢复前检查未取得完整空闲快照，因此该探测没有发起页面刷新。正式协调器随后分别于 00:44:39、00:58:03 自然记录 `sdk_initialization_recovery ... action=page_reloaded`。第一轮 00:47:10 八店来源恢复，第二轮背景店铺也重新就绪；这证明受限刷新及重新准入分支实际运行，仍不证明刷新后的 SDK 发送已送达。

00:37:05 正式客户端经正常 Alt+F4 退出，Qt 退出码 0，非守护线程 0；00:38:21 从原 `.venv/Scripts/pythonw.exe app.py` 入口重开为宿主 28404，启动队列恢复原八店偏好。00:43:57、00:47:10 八店来源就绪、零重连。飞鸽内部仍有历史请求重试，后续实店送达与自动刷新分支尚待观察；来源就绪不是发送 SDK 初始化成功。

冷却优化验证后，00:50:48 再次正常退出，退出码与非守护线程均为 0；00:51:16 从同一入口加载最终版本，宿主 **28500**，调试端口 **57360**。01:03:29 八家店全部来源就绪。旧进程退出阶段的 auto=False 由原启动恢复流程还原为八店偏好，没有手工重写账号记录。

最新宿主的四页原生 Promise 独立读取为三 pending、一 fulfilled。成功页为 facade `succeed`、core 与 facade 均 3；其 context 仍留有旧错误对象，证实不能用“有错误对象”代替当前状态判断。证据为 `temp/sdk-final-live-state-20261130.log`。

本次冷启动还复现第八店宿主 page_state=error，但同页真实账号可核验且 SDK 已成功。现有自动启动恢复跳过当前选中页，故该店没有自行重载。本轮在确认是原账号、原文档、运行从未启动且输入为空后，按既有授权请求一次正常页面刷新；01:03:29 身份及来源恢复。该人工等价恢复不作为“冷启动异常全自动恢复已修好”的证据，这一差异继续列为待修复。

重启前账本为 completed 54、needs_human 7、retired 40、open 0。新增结单为 answer_present，仅证明平台有答复；不证明本机发送。两条原开放任务达到失败上限进入人工项，不得据 open 归零宣称积压已自动回复。

01:03 只读对账为 completed 55、needs_human 7、retired 40；新增拼多多结单同样为 answer_present，未独立归因给本机新派发。

## 未完成的验收

1. 同一失败分支的受限刷新已经自然出现，仍需匹配同页 SDK 可发送及最终送达。
2. 八店恢复后的真实买家消息，经 DeepSeek、JEV 建议、实际发送及独立平台确认闭环。
3. 七条人工复核项逐条核对原发送证据及重试资格，继续保留未知发送保护。
4. OneDesk 相同失败下的实机恢复时序与内部实现仍为 UNKNOWN；本轮 REA 为 clean-room，没有绕过参考软件保护，也未声称取得服务端实现。
5. 当前选中店铺冷启动加载失败时，证明安全条件后自动恢复；本轮仅正常刷新验证，尚未修改此分支。

本轮字符扫描性能实验在完整注册表读取中没有稳定收益，已逐字恢复原 `core/embedded_sessions.py`，没有保留该优化。安装验证包未重建，本轮加载的是正式源码客户端。
