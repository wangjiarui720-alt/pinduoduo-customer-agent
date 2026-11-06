# 店铺侧栏 AI 开关接入核查

用户提供的 OneDesk 截图可见每店 AI 开关；其具体触发行为和试运行停止语义尚未实测，不能从截图推断。当前 `ui/native_reception.py` 店卡仅展示 AI 生成偏好，开关禁用并提示到店铺管理修改；它不等于自动接待运行状态。

当前店铺管理的 `ReceptionShopManagerUI._change_policy` 通过 session ID 调用 fleet 的 AI 设置方法，并在关闭时请求暂停；`ReceptionFleetCoordinator.set_ai_enabled` 在修改偏好时自身也会暂停。因此不能把“打开 AI”描述成已启动接待，亦不能仅复制 UI 视觉来绕过会话和接待保护。

离线测试使用 fake registry、fake store runtime 和 fake pilot authority，不连接平台：在 coordinator 的 requested 项存在时，通过管理入口关闭 AI 可以观察到暂停请求和模拟 authority 撤销；测试信号为模拟对象，不能代表真实 Qt 状态链。另构造 pilot active 但 coordinator 无 requested/pending 项的边界时，管理入口修改偏好不保证撤销模拟 authority；该组合能否在生产到达未知，不能据此声称线上仍在发送。未核验发送存在时已有测试要求 guard 保持。

建议业务侧确认 pilot authority、fleet requested 和 guard 的生命周期不变量及明确的单店停止接口，再给 UI 提供可复用、可观察成功失败的入口；界面侧再按确认后的行为开放店卡操作，确保错误提示在当前页面可见。须覆盖会话删除、读状态失败、离线店、试运行未核验发送和跨店隔离。不得为了使开关可点击而清理保护或把未知发送标为成功。
