# AI 偏好开关身份竞态：业务侧交接（2026-11-07）

## 证据与范围

OneDesk 参考截图 `resources/onedesk_ref/images_guide_current_menu.png` 有店铺卡片 AI 开关；本软件侧栏开关目前仅作禁用的状态展示，店铺管理通过 `ReceptionShopManagerUI._change_policy` 调用现有 fleet 方法。参考静图不能证明 OneDesk 实际副作用。

`ui/reception_fleet.py::ReceptionFleetCoordinator.set_ai_enabled` 的现有流程先 `pause([sid])` 再调用 registry 的 `set_reply_policy(sid, ai_enabled=...)`。`core/embedded_sessions.py` 的更新仅按 session ID 定位，不携带预期店铺/账号绑定或版本。现有 UI guard 只能在 setter 调用前后运行，不能插入该方法内部的暂停与写入之间；管理页关闭偏好虽然有额外暂停前后 guard，setter 自己仍会再次暂停后写入。

已在纯内存中使用假 coordinator、假 registry 和同步回调复现：初始绑定为 A，模拟 `pause` 期间同一 sid 重绑为 B，调用 `set_ai_enabled(sid, True)` 后，假 registry 记录的写入目标是 B。未访问真实账号或真实数据，真实平台是否发生过该竞态未知；跨进程并发和身份替换也未验证。

## 业务侧建议

1. 为偏好变更定义预期平台、店铺、账号与版本/代次，并在暂停后、写入前验证；检查和写入应具备防止并发替换的原子条件，不能只在 UI 两次读取比较。
2. 提供结构化的已写入、明确未写入、结果未确认等返回值；明确暂停结果及是否有在途任务，不把 AI 偏好、接待运行和平台送达混为一谈。
3. 用临时 registry/fleet 验证同 sid 重绑、暂停重入、删除、异常/写后异常、跨进程变更及重复操作，再进行授权测试环境验证。
4. 服务契约就绪后，UI 才能让侧栏直连并准确提示“切换偏好可能暂停接待”；禁止因切换偏好自行启动自动接待。

目前侧栏保持只读，避免新增一条可能写错店铺的入口；这不解决既有店铺管理宽/窄入口及 `ui/native_reception.py` 当前工作台入口的服务层竞态。请业务侧一并排查所有调用者，不能仅修侧栏。
