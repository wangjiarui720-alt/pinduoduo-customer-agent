# AI 设置与暂停操作原子性：业务侧交接（2026-11-08）

`ui/reception_fleet.py::ReceptionFleetCoordinator.set_ai_enabled` 内会再次调用 `pause([sid])`，之后写 registry 的 AI 设置。`pause` 返回整体 metadata，正常返回并不证明单店完全停止，可能仍为 STOP_UNVERIFIED；调用内部 pause 后的同步重入、身份变更、写入结果及旧任务状态无法由 UI 调用方在内部阶段重新核验。本轮没有改变该服务契约或真实账户数据。

建议业务侧以临时 registry/假 runtime/fleet 复现：STOP_UNVERIFIED 正常返回、二次 pause、暂停时同步切店/绑定变化、设置写入异常及中途销毁；定义应否允许设置写入、设置值与实际接待状态各自如何持久化和显示，并覆盖并发、未确认发送及恢复。不得将返回或耗时当作平台停止证明；不得通过 UI 推断真实发送结果。

本轮 UI 补了按下与释放的店铺/页面/代次/绑定检查、对暂停与 legacy 写入等返回后的 scope 复核和嵌套 toggled 防护；这不能保证 fleet 内部原子性。隔离 fake Qt 100%/150% 下 AI scope 25/25、接待入口 13/13、重连 UI 15/15；独立审查指出程序化 setChecked 入口和 `_restore_auto_controls()` 自身异常尚未覆盖，真实客户端未验收。
