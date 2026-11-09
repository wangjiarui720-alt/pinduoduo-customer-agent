# 单店配置通知失败时的全店暂停：业务侧交接（2026-11-08）

`ui/main_ui.py` 将 `ReceptionShopSettingsUI.changed(platform, shop_id)` 连接到 `NativeReceptionUI.pause_native_scope`。成功保存或复制设置后，设置页发出已保存目标店的 `changed`。`pause_native_scope` 正常读取 registry 时按已核验的 platform + official shop ID 精确筛选目标并请求停止；但若 `registry.list_sessions()` 抛异常，则调用 `pause_native_auto()`，后者停止全局自动启动定时器、调用无范围的 `fleet.pause()` 并关闭当前浏览器会话的接待。`ReceptionFleet.pause(None)` 处理当前 `_targets`，并尝试持久化关闭偏好。

此路径可能导致目标范围无法核实的时候其他店也被暂停；只是源码条件路径，尚未证明用户曾遇到的暂停由此造成，也不能由代码判断本次真实店铺状态或停止是否已完成。单店配置的写入提示原文只说明本店暂停，不能据此保证影响范围；现有测试已覆盖正常读取下的精确作用域，尚未发现针对 registry 抛错时全店回退及恢复/提示的 fake 场景。

建议业务侧在无真实数据环境构造两个运行店，分别验证保存成功后配置通知、registry 抛错、全店停止请求、持久状态、未确认发送与页面变化，以及来源恢复后的受控重新启用；明确可审计原因与用户可见恢复方式。不要直接移除 fail-safe：目标仍可能有旧任务在运行，必须先定义任务/身份安全契约。已保存配置、停止请求和平台真实停止是不同结果。

关联 UI 文案本轮仅将偏好复制后的“开关保持不变”改为提示按配置更新流程请求暂停目标店并核对各店；没有修改接待逻辑、服务签名或真实业务数据。Qt fake 配置/草稿/异常测试在无真实数据的隔离快照下两档 QT_SCALE_FACTOR 各 42/42 通过；1.5 未实测 DPR。runner 使用假的知识来源 loader、进程内阻断网络/SQLite/子进程并屏蔽绑定上报，不等同 OS 级隔离。首次未加入 fake reply engine 导入 42 项出错，补入 isolated stub 后缺参考图导致 1 项失败，补齐静态资源后保留全部测试重跑通过。
