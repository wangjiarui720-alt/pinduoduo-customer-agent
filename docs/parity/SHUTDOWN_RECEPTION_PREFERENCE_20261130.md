# 正常退出误写自动接待偏好

状态：实际退出证据、旧版失败复现及最小修复完成，相关回归通过，正式宿主 28520 已加载。
新版本再次正常退出、下次启动和全店积压覆盖仍待真实验收；不能用隔离测试代替该业务结果。

## 现象与证据

旧正式宿主 43392 在关闭前九来源多次运行。用户于 17:29 正常关闭；专属 stdout 记录
17:29:39 shutdown_main_window_accepted、Qt event loop code 0、non_daemon_threads 0，独立进程检查已不存在。
随后只读登记文件得到九家 AI 偏好开启、九家自动接待偏好均关闭：
原执行 stdout（会话 47171）及 `temp/background-refresh-prelaunch-recovered-20261130.json`。
原统计脚本后来用于启动后采样时覆盖了默认输出，已保留该后采样副本，并按原始执行输出恢复前采样、注明来源；
这不是重新读取出的“启动前”状态。辅助脚本现改为独占创建输出，防止再次覆盖；未写业务库或店铺记录。

这说明本次正常退出改写了店铺偏好。现有 start_on_launch 中有补偿恢复逻辑，
因此不能仅凭九个 False 推断重启必然无法接待。本修复纠正退出的状态语义，保留原启动补偿和完整准入。

## 根因调用链

1. MainWindow.closeEvent 先调用 NativeReceptionUI.pause_native_auto()。
2. 默认 persist=False 原本仍调用 coordinator.pause()，后者默认 explicit=True。
3. 即使传 explicit=False，原 coordinator.pause 仍统一调用 core fleet.disable(ids)。
4. disable 以 EXPLICIT_PAUSE 调用 adapter.set_enabled(False)，适配器会保存自动开关 False。
5. coordinator.dispose 和 core fleet.dispose 又分别使用默认 pause/disable，直接退出以及停止未确认时也会写偏好。

原来的窗口 dispose 单项测试只验证 explicit=False 被传给一个 mock，未验证下游真实保存动作。
新增实际 UI 方法 → 协调器 → core fleet → 抖音/拼多多实际适配器的隔离链路，
旧版五项中六个断言/子场景失败，均为本应保留 True 却写成 False：
`temp/shutdown-preference-red-20261130.log`。主动停店的场景原本通过，继续保留。

## 最小修复

- ui/native_reception.py：非持久暂停调用 fleet.pause(explicit=False)；用户暂停按钮仍传 persist=True。
- ui/reception_fleet.py：explicit=False 使用已有 pause_runtime(ids)，用户明确暂停仍用 disable(ids)；dispose 使用非明确暂停。
- core/reception_fleet.py：dispose 使用已有 pause_runtime()，保留全部停止确认和 STOP_UNVERIFIED。

没有新服务签名、额外发送入口、重新启用步骤或跳过停止确认。旧适配器仍按原有兼容停止逻辑处理。
没有恢复当前真实文件的开关、清理未知发送或修改用户主动暂停文件；后续启动继续使用原 start_on_launch。
DeepSeek/JEV、回复/检索/门禁、账号、会话、数据库结构及 MessageInbox 不变。

修改前相关源码完整备份在系统临时目录 vutide-shutdown-preference-20261130。
既有 NativeReception 测试只更正临时暂停的精确调用契约，保留启动撤销、定时器、手动暂停及退出断言。

## 验证范围

- 新调用链及原有开关、停止失败、用户重入、退出安全共 153 项通过：
  `temp/shutdown-preference-focused-20261130.log`。
- 标准回归 `--changed core.reception_fleet,ui.reception_fleet --batch 20`：32 模块 591 项全部通过，
  `temp/shutdown-preference-regression-20261130.log`。该轮包含新增前五项。
- 随后新增真实 Qt 与临时 EmbeddedSessionRegistry 九店集成：一店用户主动暂停，
  经过实际暂停/三级 dispose 后重新打开登记文件，其余八店 True、主动暂停店 False，所有运行后端已停止。
  新增模块最终六项全部通过，见 `temp/shutdown-preference-final-focused-20261130.log`。
  临时文件和假平台后端只证明本地保存/停机流程，不是生产平台发送验收。
- 侧栏阶段相关 117 模块 1770 项通过；两阶段的覆盖及时间边界分别记录，不把早期版本测试冒充新版本全量验证。
- 最终编译、diff 检查通过；交付自检 FAIL 0 / WARN 2，原警告保留。

最终六份源码/测试哈希为 `temp/shutdown-preference-final-manifest-20261130.json`，加载前核实无漂移。
17:44:10 正常启动实际宿主 28520；只观察原账号重新准入，不重新扫码或要求重复买家测试。
下一步验证九店恢复与原生消息/待回复真实处理，再在可操作窗口中完成新版正常退出的生产偏好核对。
OneDesk 的内部偏好保存/退出实现为 UNKNOWN，当前按其外部持续接待目标修复自有实现。

17:50 后新宿主九来源恢复、零准备/重连，全部原登记自动偏好由原启动流程恢复为 True。
该恢复不替代新版再次正常退出后的偏好保存验证；尚未取得本次重开后的新增平台送达。
最终状态与源码哈希核对见 `temp/shutdown-preference-final-runtime-20261130.json`，目标仍未完成。

17:53 曾回落为八就绪、一家准备；17:58 又恢复九就绪、零重连，说明仍有运行波动。
后一点单独保存在 `temp/shutdown-preference-final-observation-20261130-1758.json`，不覆盖前一观察。
17:59 的只读业务核对显示仍是 SENT 218 / ANSWER_PRESENT 119 / SENT_UNVERIFIED 2，
本次启动后两平台均无新的派发凭证，不能声称本轮新增送达。
`temp/shutdown-preference-live-evidence-summary-20261130.jsonl` 保存该结果。

拼多多 shop-6 在 17:50:52 进入 GENERATING，17:51:00 内部撤销并暂停，17:54 又 ARMED，保存偏好仍 True。
没有 worker_ready、send 或对应 page_request_timeout 的确定记录，不能把八秒间隔直接当成读取超时，
也不能归因 JEV 或假定候选已生成完成。下一步需要为实际目标上下文/读取拒绝分支取得固定原因证据，
核对是否为监听代次、账号页面、归属绑定或观察解析变化后，才作对应最小修改。
当前十四条复核、两条开放义务仍未闭环。
