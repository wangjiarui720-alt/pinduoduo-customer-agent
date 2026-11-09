# 单店节奏配置的严格读取与部分提交：业务交接

## 已复现的事实

仅使用源码白名单临时快照、假店铺与临时损坏 JSON，给 `ReceptionPacingUI` 注入真实 `ReceptionReplyTimingStore`，从侧栏选店所用的 `select_verified_shop` 路径进入目标店铺：

1. `core/reception_reply_timing.py::ReceptionReplyTimingStore.get` 捕获 `ReceptionReplyTimingError` 后返回禁用状态的 `DEFAULT_TIMING`，没有向调用者暴露读取失败。
2. `ui/reception_pacing_ui.py::load_timing` 仅在 `store.get` 抛出 `ReceptionReplyTimingError` 时设置 `_timing_load_failed`。因此损坏 JSON 的真实 store 返回默认值后，精确选店返回成功、`_timing_load_failed` 为 `False`、保存按钮可用；用户可能把默认值当成原配置。
3. 点击保存后，界面先调用全局高风险设置保存，再调用该店的 `store.save`。探针中全局保存是 Mock，调用了 1 次；实际 timing store 在写入前读取损坏 JSON 时拒绝保存，临时损坏文件内容未发生变化。界面显示全局设置已保存、店铺节奏未保存。因此本次只证明可能产生全局设置部分提交，**没有证明 timing 文件被覆盖**。

探针：`C:\Users\Administrator\AppData\Local\Temp\vutide-fallback153-ecf17d836ce24bcda5a7e97e734779ce\snapshot\tests\test_real_timing_probe.py`。它继承假店铺 fixture，给真实 store 指向 `TemporaryDirectory()` 中手工创建的损坏文件；不使用真实配置。执行 `snapshot\run_isolated.py tests.test_real_timing_probe.RealTimingProbe.test_actual_corrupt_store_is_reported_as_default` 得到 1/1 通过及上述输出。Python/Qt 网络和子进程阻断、SQLite 路径约束均为进程内措施，并非操作系统隔离。临时文件可能被清理，相关代码位置分别为 `get`、`load_timing`、`_save`。

## 影响与建议契约

现有仅让假 store 抛异常的 UI 测试不能证明真实 store 的失败检测有效。请负责业务的 CodeBuddy 在不改变自动接待读取默认值的既有语义下，提供供编辑界面使用的**严格只读结果或明确错误状态**；区分真实无该店配置的默认值、文件不可读/格式损坏与有效配置。界面据此保留原店草稿、标记读取失败、阻止节奏保存并说明原因。

读取与保存之间还需核验同一配置版本或使用安全的比较并保存契约，避免检查后文件变化造成覆盖或将旧草稿提交到新状态；全局高风险与单店节奏分两步保存时应明确分别确认结果和失败状态，避免 UI 声称两者都成功。无真实平台或生产数据库证据表明该问题已经发生；不要修改或清理现有配置文件、账号、数据库或历史业务数据。
