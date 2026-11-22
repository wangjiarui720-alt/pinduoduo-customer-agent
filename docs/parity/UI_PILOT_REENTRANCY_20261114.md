# 店铺试运行开关的重入核验（2026-11-14）

## 已修复的界面问题

在源码白名单、假 registry/fleet 的离屏测试中，宽屏和窄屏接待开关按下时读取店铺绑定；如果该读取同步触发嵌套点击并改变试运行模式，原实现会在嵌套点击取得锁之前覆写外层按压模式。模拟中，原先在试运行模式下按下的操作可能在模式变化后向假 fleet 发出开启请求。这里的模式变化和嵌套回调均为测试注入，未证明真实运行中发生过。

现在仅在取得同店操作锁后记录按压范围及模式；嵌套点击取得锁失败时不覆盖外层快照。源码范围仅为 `ui/reception_shop_manager.py`，不修改 fleet、AI、数据库或真实账号。新增 `tests/test_shop_manager_pilot_reentrant_press.py` 覆盖宽/窄模式变化及同模式下的正常外层操作。

假数据进程内受限快照：新增测试 2/2、既有试运行测试 9/9、宽屏开关测试 25/25、窄屏开关测试 17/17 分模块通过；新增与试运行测试在 1.5 倍缩放合计 11/11 通过。网络、Qt 网络和子进程由进程内拦截，SQLite 限定临时快照，不等于 OS 级隔离或真实平台验收。

## 合并回归的既有 Qt 崩溃

将上述四个测试模块合并运行时，`test_synchronous_switch_destruction_does_not_leak_policy_lock` 在假 setter 中同步调用 `sip.delete(switch)`，Windows 进程发生访问异常（`0xC0000005`）；原始 HEAD 与本次修改均在相同测试位置复现，故完整合并批次未通过，不能将分模块通过记作整批通过。临时日志为 `combined.log` 和 `baseline_combined.log`，位于 `C:\Users\Administrator\AppData\Local\Temp\codex-pilot-resume-qvdp9noa\snapshot`。

该测试强制在 Qt 开关正在分发信号时同步销毁其 C++ 对象。尚未证明真实 fleet 或普通列表刷新会走到相同销毁时机，也尚不能排除此类生命周期风险。后续应在隔离环境以真实的刷新和控件生命周期追踪验证，必要时让会销毁发信号控件的 UI 更新延后到信号栈退出后，并保留店铺绑定及停止语义；不得通过删除该测试或吞掉崩溃宣称修复。

后续假数据追踪发现：常规 `refresh_sessions()` 替换行后，旧开关会被延迟销毁；若 fake setter 同步进入嵌套 Qt 事件循环，旧开关可能在 setter 返回前被释放。人工派发 DeferredDelete 可在同一信号栈触发访问异常；尚未证明生产 fleet 进入该嵌套循环。临时原型将 UI 自身的列表重建延后，并在提交前复核状态和身份，模拟普通刷新、嵌套事件循环及暂停路径通过，但原有强制 `sip.delete` 测试仍不兼容，且无法阻止外部直接销毁控件。原型保留于 `C:\Users\Administrator\AppData\Local\Temp\codex-pilot-resume-e8za47ky\snapshot`，未合入；不能把模拟结果当作崩溃已修复或真实接待验收。

2026-11-15 后续隔离核验：另一原型尝试在 Qt 原生点击返回后分发业务信号，Python 直接调用、鼠标、键盘和元对象点击的各 5 次独立进程探针未崩溃；但绕过 Python 覆写的 Qt 基类 `click` 和 `animateClick` 分别有 2/5、3/5 次以 `0xC0000005` 退出，仍不覆盖所有公开入口。其 60/60 假数据回归排除了这两个已知崩溃入口，不能作为完整修复证据。原型和日志在 `C:\Users\Administrator\AppData\Local\Temp\codex-switch-dispatch-8luwupmg\snapshot`，未合入；尚未证明真实客户端会走上述强制销毁时序。

同日进一步核验：真实界面的策略 setter 同步进入 fleet，`_change_policy` 的 `finally` 会刷新并可能替换行控件，但尚未观察到真实客户端发生崩溃的精确时序。独立 Qt 探针在后续 `clicked` 槽进入嵌套事件循环时，5/5 次观察到零延迟定时器早于原生 `click()` 返回；现有策略锁也在后续 `released/clicked` 完成前释放。因此，仅延迟至零延时定时器或策略锁释放不足以证明安全。探针位于 `C:\Users\Administrator\AppData\Local\Temp\codex-qt-queued-investigation-6u0v6kzk`，未合入业务修复。

进一步假数据实验表明，仅删除强制重建会使 setter 失败后的开关停留在错误的开启外观；临时原型通过重新读取可信状态可修复该失败场景，但 setter 成功改变状态时仍会重建原开关。模拟 setter 同步刷新并派发延迟删除，可观察到原开关在 setter 返回前被删除；该次实验未崩溃，不能当作真实客户端事故。当前原型未通过直接强制销毁用例，也未合入。后续需要同时处理身份、排序、状态回写和完整 Qt 激活生命周期，而不是无条件保留控件。
