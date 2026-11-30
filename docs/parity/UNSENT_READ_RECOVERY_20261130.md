# 正式待回复在发送前读取超时后的恢复

状态：定向及相关回归通过，已正常重启加载；真实送达继续验收。整体自动回复未完成。

## 已观察到的实际故障

正式宿主 33248 在 2026-11-30 15:10:14 开始生成，15:10:27 返回 PREPARED、may_auto_send=true。
15:11:04 的原始追踪为 `page_request_timeout kind=before_send read_retried=False had_send=False`。
随后同步发出 ERROR、暂停接待并取消旧候选。这次没有生成发送预留或调用发送适配器。

对应代码链：`NativeAutoReplyController.tick` 读取超时 → `StoreProductionNativeAutoReplyController._store_status`
处理 ERROR → `_retire_store(... pause=True)` → 暂停核心及 `_discard_prepared` → CANCELLED。
既有账本不会自动重领 `CANCELLED:OWNED_PRE_SEND`，因此尚未回复的问题可能长期被去重阻挡。

这与 SDK 实际调用后结果未知不同。也不能据此把所有历史 CANCELLED 都认定成同一原因。
原始日志保留在 `logs/app.log` 和 `temp/_reception_trace.log`；本文不复制买家、正文或消息编号。

## 最小修复

- `ui/reception_store_production.py`：只在正式 OwnedPageTransport 的三十秒抖音发送前读取中，沿原 ticket/context 重新读取一次。
  重新读取使用新 token，旧回调不能触发发送。不重调 AI、不延长原发送许可、不直接复用旧页面的发送证明。
- 第二次仍超时：仅对本次拥有、未预留、未发送、官方 pending 任务，调用新增的
  `ReceptionAutoReply.defer_prepared_read_timeout`，复用已有原子清理及单次 local-unsent-retry。
  不改数据库结构、已有服务签名、去重键或发送确认语义。
- `ui/reception_auto_reply.py`：迟到回调先于超时定时器返回时，也走同一有界读取恢复入口。
  已发送/回执等待不会进入这条重读路径。
- 后续必须重新获得当前账号、店铺、买家、会话、消息及未回复证明，重新生成回复并正常发送；旧候选已释放。
  现有 retry 一旦消费，再次失败不能循环领取预算。

不创建许可的情况：显式暂停、人工介入、策略/页面代次失效、严格试运行、身份或 ticket 变化、
已有发送预留/未知结果、过期旧 job、丢失账本所有权、数据库事务失败、非抖音或非官方 pending。
这里“过期旧 job”指已被取消/释放的对象；仍由本次拥有但超过生成时限的任务仅能重新生成，不能使用旧草稿。

三份改动前文件已保存于系统临时目录 `vutide-unsent-read-recovery-20261130-1535`，保留此前未提交修改。
工作分支 `codex/pdd-receipt-recovery-20261026`，基线 HEAD `d791b8121d6f4cd5abff08d91b2f417e7cb64551`。
没有清理真实账号、配置、数据库或历史回执，也没有批量复活旧 CANCELLED。

## 验证与限制

`tests/test_reception_unsent_read_recovery.py`：15 项隔离检查通过，覆盖两次超时、迟到回调、换身份、
显式暂停、单次预算耗尽、跨 owner 竞争、已预留发送、事务失败和试运行拒绝。
组合场景通过真实控制器/核心/临时账本验证：首次草稿未发送 → 有界取消 → 新 pending 票据 → 再生成 →
恰好一次模拟发送 → 模拟平台确认 SENT。此场景不使用真实平台或模型，不能称为正式业务成功。

修复前原红报告和中间两次测试夹具/回调问题报告均保留：
`temp/unsent-read-recovery-red-20261130.log`、`temp/unsent-read-recovery-green-20261130.log`、
`temp/unsent-read-recovery-green2-20261130.log`。
最终定向报告 `temp/unsent-read-recovery-green3-20261130.log`。
相关原回归入口 92 模块共 1493 项通过，报告 `temp/unsent-read-recovery-regression-20261130.log`。
其中 `test_reception_image_flow` 批内未过，原脚本独立重跑通过；没有修改代码、断言或时限来取得该结果。
原回归输出保留该隔离记录。92 模块范围内包含上述 15 项，不重复累加成 1508 项。
`verify_delivery.py`：FAIL 0、WARN 2（原 notifications 配置及店铺商品知识）；不证明真实送达。
三份源码及新增测试编译、diff 空白检查通过。

正式宿主于 15:29 正常退出，Qt 返回 0；未强杀。15:38 从正式入口启动，实际宿主为 26992。
重启前四份源码 SHA-256 对照无漂移；记录在 `temp/unsent-read-recovery-final-source-manifest-20261130.json`。
旧发送数为 SENT 213，不能将待接收来源就绪数计为已回复店铺数。
SDK 历史初始化失败和旧取消记录仍需继续定位，当前没有宣称全店自动回复完成。

15:45:11 正式报告：九店来源就绪、零重连，SENT 仍为 213，未知发送 2；开放义务 3、人工复核 14。
该计数只说明接收侧恢复，没有新增平台出站证据，也尚未自然命中本次二次读取超时恢复分支。
不能用临时测试账本的 SENT 冒充此正式数据库的 SENT。

## 初始化问题的继续定位

`temp/sdk-startup-network-readonly-20261130.jsonl` 在新宿主的两个页面分别观察 90 秒，
多数后台查询返回 HTTP 200，部分请求取消。随后 45 秒带时序诊断
`temp/sdk-network-failure-timing-20261130.jsonl` 读到 `ws.fxg.jinritemai.com/ws/v2` 的
101 握手及双向二进制帧；同一观察页的 get_message_by_init/get_by_conversation/create 请求
多次约 2502–2522 毫秒后被取消。记录没有 CORS 错误或浏览器 blockedReason。
因此不能把先前没有采到帧解释成完全没有连接，也不能由此证明这些历史请求已成功。

只读绑定元数据 `temp/sdk-loaded-time-options-20261130.jsonl`：两个独立核验页面实际
`ctx.options.timeout=2500`、pullInterval=30000。其中一家已稳定为 SDK/core 5/5、任务为空、锁关闭，
错误为 IMSDKError/type 1010、req 2043(10001) max retry times limit exceeded；另一家仍在重试。
这些事实支持继续检查原生请求期限与历史准备链，但尚未证明修改该选项会作用于已构造的传输。
本轮没有强制初始化 SDK、改 SDK 配置、替换网络实现或绕过认证。

`temp/platform-connectivity-readonly-20261130.jsonl` 无任何账号资料的独立探测中，
上述两个域名的 TLS 验证通过，公开 ping 在直连和继承环境配置两种方式均返回 HTTP 200。
这不能替代原账号的二进制历史请求，也没有据此修改代理或系统网络设置。
DeepSeek/JEV 的地址、鉴权、调用方式和 JEV 建议模式均未改动。

后续只读静态读取 `temp/sdk-timeout-static-contract-20261130.jsonl` 确认已加载 SDK 的请求计时器
直接读取 `ctx.options.timeout`，ServiceContainer.resolve 为已登记服务 Map 的查找。
尚未取得 HTTP 分支 `sendByHttp` 的完整读取契约，不等同于已证明修改配置会修好发送。
原生网络服务读取诊断两页均超时，原报告保留，未据此修改 SDK。

15:56:27 来源状态回落为 7 就绪、1 准备、1 重连，说明九店在线尚未稳定。
最终只读报告为 `temp/unsent-read-recovery-live-final-20261130.json`；
当前新宿主仍在运行，业务验收和 SDK 初始化根因继续处理，未以本轮回归通过标记整体交付完成。

## REA 本轮新证据

参考文件 `G:/客服软件/OneDesk AI.dll`，2.5.6.0，SHA-256
`f11a965cef6ebed414adb57d91e5f79f12d9e62dc021a990c4f4cd1bfe93ee79`。
官方 Deep CLI 项目 `temp/onedesk-deep-20261130.cany`，证据
`ev_4173d770d15c57a36e70ef03272c715db90d7f30eeb683741911d0a4553f8a79`，finding `fnd_4`。

静态可确认：`DouyinHandler.get_IsSdkSendEnabled` 实际可达路径为常量 true；
`SendMessageScript` 可达路径调用 `BuildDomSendScript(arg1,arg2,arg3,false)`。
跳转越过的无效 token 调用没有被当作真实执行行为。
主发送状态机中存在 `IPlatformHandler.SendMessageScript` 调用；运行时 SDK/DOM 分支条件、
加密脚本的具体内容、失败后切换机制及服务端逻辑仍为 UNKNOWN。
不能只据包装方法名切换我们已验证的发送协议。

此前页面/worker 网络观察没有完整覆盖初始连接，且域名白名单可能排除实际 IM 服务。
未观察到帧不代表没有连接。新启动诊断仅采集所有 HTTP/WS 的脱敏路径、状态、帧类型/大小，
不保留请求头、查询参数、cookie 或帧正文，不拦截或重放消息。
