# 接待入口：停止结果待核验的状态契约待业务侧确认

## 隔离复现

`tests/test_reception_visible_entry.py::ReceptionVisibleEntryRuntimeStatusTests::test_actual_restore_keeps_uncertain_and_pilot_restrictions` 使用假 fleet 和假店铺构造 `phase=STOP_UNVERIFIED`、`desired=False`，同时让 `_auto_capability()` 返回 `can_observe=True`。现有 `_restore_auto_controls()` 允许按钮提交 `fleet.set_enabled(sid, True)`，显示状态仍为待核验；假 fleet 的记录只证明 UI 提交了请求，不证明真实 fleet 会接受、启动接待或发送消息，也不证明该组合在生产可达。

同一测试核对 `desired=True` 时保留停止请求、发送结果待核验时不允许未运行状态启动，以及 `VUTIDE_DOUYIN_PILOT_ONLY=1` 下普通入口不启动。UI 改动保留原决策条件，没有新增或放宽业务准入。

## 需业务侧核查

1. 确认该状态组合是否由真实状态机产生，以及停止未确认后的允许操作与恢复终态。
2. 在不丢失进程内接收/发送待核验记录的前提下，核验真实 fleet 对启动请求的准入与结果；不要把请求提交当作启动或送达成功。
3. 如需改变准入或文案，确定与试运行 authority、停止能力及跨店隔离的契约后，再由业务侧修改并补充真实运行验证。

相关历史问题另见 `HANDOFF_PILOT_GUARD_20261106.md`；本记录不修改数据库、接待引擎或 guard。
