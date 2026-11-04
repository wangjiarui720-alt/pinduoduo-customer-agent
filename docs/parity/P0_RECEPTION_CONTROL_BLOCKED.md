# 接待按钮不可用：界面与业务阻断分离

2026-10-26 23:19（Asia/Shanghai）。当前进程 PID 47272，未在本轮重启。

## 现场结论

- 姿兰服饰女装店：账号已核验；曾恢复 ARMED/RUNNING，但反复 SOURCE_NOT_READY，随后 RECOVERY_CLEANUP_UNCONFIRMED 停止。来源诊断记录 TRANSPORT_REPLACED。不能将连接异常解释为没有扫码，也不能宣布自动恢复已稳定。
- 馨之蔓服装店：约 23:04—23:05，一条待回复 SENT；下一条提交后 SENT_UNVERIFIED，随后 STOP_UNVERIFIED。界面禁止再次开启源于未确认发送，不能靠清除状态强制放开。
- 拼多多姿兰女装精选店：RUNNING 表示监听就绪；上一份 P0_PDD_PENDING_SOURCE_HINT.md 中的积压问题仍未闭环。
- 来源：`runtime/reception_fleet_status.json`、`evidence/pending-lifecycle.jsonl`，店铺注册表按 created_at/session_id 映射匿名 shop-N，不能把 shop-1 直接猜为馨之蔓。

## 已修改源码

`ui/native_reception.py`：

1. 单店控制从“全店自动接待”改为“本店自动接待”。原开关始终只传当前 session_id，本次未改接待范围。
2. 店铺列表下新增常驻“全部店铺接待”，调用原 `start_native_auto → fleet.start()`，保留各店独立准入和未确认发送阻断；原工具菜单入口保留。
3. 已核验身份、非删除、无终止未知状态的店铺，即便消息源暂不可观察，也允许点击“重试本店接待”。它只请求原协调器重新检查，不设置 ready、不授予发送许可。
4. 确认存在未完成发送且当前未请求接待时，按钮明确显示“本店待核验”及原因，仍禁用。

根因：原 `_restore_auto_controls` 用 `can_observe` 决定启动入口能否点击。消息源故障导致 can_observe=False，而重新准备消息源又依赖 start；界面因此隐藏了本应允许的重试路径。未知发送属于独立阻断，不能用同一放开规则处理。

## 验证与部署边界

- 修改前复制源码/测试到 `temp/reception-controls-20261026-231404/`；保留现有分支和全部业务数据。
- `tests.test_native_reception`、`tests.test_native_auto_reply`、`tests.test_reception_fleet_delivery_pending`：114 项通过，0 失败。
- 新测试验证全店快捷入口调用原协调器、无额外桌面窗口；身份已核验的来源失败可重试、未知发送不可重启；没有真实平台发送。
- **当前进程未加载源码变更**。未重启，以保留馨之蔓未确认发送的内存上下文。没有伪造平台确认、清空账本或修改真实回复状态。
- 待完成：馨之蔓原发送的平台结果核对及精准恢复；姿兰来源连接退休/清理原因定位；之后加载新版界面并做真实窗口验收。UI 测试不能替代这些业务验收。


## 2026-10-26 23:48 部署更新

旧进程已正常关闭，新集成客户端 PID 4620 已加载修复源码。启动使用原宿主与原数据，仅恢复拼多多；两家抖音暂停，未重置任何未知发送。PDD 原面料待回复已经官方确认并清除平台等待标记，详见 `P0_PDD_PENDING_SOURCE_HINT.md`。本节取代上面的“当前进程未加载”状态；原生按钮点击和两抖音业务恢复尚未验收，不宣称全部店铺接待成功。
