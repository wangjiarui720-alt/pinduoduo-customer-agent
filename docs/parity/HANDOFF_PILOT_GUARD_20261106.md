# 试运行预检失败与保护锁：业务侧核验交接

## 现象与证据

- 隔离回归 `tests.test_douyin_pilot_ui_controls.PilotUiTests.test_real_coordinator_failed_probe_revokes_only_when_idle` 中，模拟首次预检的 `adapter.inspect` 异常后，协调器快照顶层 `phase` 为 `OFF`，恢复字段为 `recovery_phase=BLOCKED`、`recovery_reason=RECOVERY_RETRY_FAILED`；测试原断言期望顶层 `BLOCKED`。
- `ui/reception_fleet.py` 的异常处理会清理 pending 并调用 `_stop_pending`；若属于非恢复态，则撤销 desired 并记录恢复失败。底层未启用时顶层仍可能是 OFF。以上为代码追踪及合成测试结果，不是对真实平台的成功或失败判断。
- `ui/native_reception.py` 的 `_stop_failed_pilot` 目前只在顶层 BLOCKED/FAILED 等条件成立时尝试结束试运行；释放前还检查店铺、token、运行及在途状态，`_release_pilot_guard_if_idle` 再核对 guard 与 shutdown 状态。不能仅为了让测试变绿，将 OFF 一律映射成 BLOCKED 或跳过这些检查。
- `ui/reception_auto_reply.py` 的 `shutdown_state` 注释区分业务状态与 transport ownership。`enabled/pending/in_flight/unverified_dispatch` 为 false 本身不足以证明所有连接或平台侧副作用已结束；需由业务侧核实清理证明的完整契约。

## 待业务侧核验

1. 明确预检失败、重试耗尽、主动暂停和未确认停止各自的终态与恢复策略；验证 OFF + recovery BLOCKED 是否为预期状态。
2. 明确撤销试运行权限及释放 guard 所需的 store、controller、transport、连接清理和发送确认条件；尤其覆盖仍在途、延迟回调和停止结果未知，不允许重复发送。
3. 代码路径中 `_cancel_intent` 可保留 intent，而 `_tick_restore` 跳过仍在 `_intents` 的店铺；需结合其他清理路径和隔离时钟推进测试判断是否真正影响恢复，不能仅凭静态路径断言。
4. 在无真实发送的隔离测试中覆盖 PREPARING、探测失败、cleanup 未确认、在途及最终清理完成；业务侧确定协议后再决定修改协调器、UI 合作点或测试期望。

此交接不改变现有试运行、JEV、自动回复、数据库或店铺资料；未进行真实店铺发送验证。
