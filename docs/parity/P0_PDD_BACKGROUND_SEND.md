# P0：拼多多隐藏页面发送超时

日期：2026-10-26；分支 codex/pdd-receipt-recovery-20261026。延续既有修复，不重写登录、WebSocket、AI、数据库及调度架构。

## 真实结果

用户确认新消息已发后，读取到“你好，现在方便咨询吗”（无问号）。消息键摘要 `6bfd53be9f07`，已入队、关联客户、生成12字候选并得到Jev建议。该旧失败仍保留待核验。**后续修复版已连续完成两条新消息发送，并经独立官方历史验证；持续监听另有一次中断，不能宣称全店稳定性完成。**

- 发送前已记录去重事务；Python原生输入等待5秒超时，将可能已触发的操作保留为 SENT_UNVERIFIED。
- 后续当前同一页面只读检查：原renderer attempt为 `blocked / SEND_DISPATCH_LEASE_EXPIRED`，无 submitted_at，输入框已清理；页面 `visibility=hidden`。
- 新鲜官方历史作用域核验通过，但未找到唯一匹配出站记录，返回 RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS。
- 店铺暂停；来源清理又将上层原因覆盖为 SOURCE_OR_PAGE_NOT_READY。这使原回执恢复机制无法正确关联暂停原因。
- 证据：`evidence/p0-new-inbound-history.json`、`evidence/p0-new-inbound-renderer-state.json`。这些后续诊断只读，不发送、不改账本。不以未查到出站记录单独断言绝对未送达。

## 根因与最小修改

1. **后台浏览器运行问题**：原原生输入测试始终show视图，即使不显示在屏幕上，也不等同隐藏店铺。补充真实Chromium隐藏视图后，原脚本回调超过8秒测试超时；显式保持页面运行后通过。官方Qt文档说明页面visible由view可见性管理，并会改变网页Page Visibility API：<https://doc.qt.io/qt-6.11/qwebenginepage.html#visible-prop>。
2. `ui/reception_native_input.py` 增加作用于原拥有页面的短期运行保持；不显示窗口、不切店、不抢输入焦点。操作结束按视图当前可见性恢复，嵌套操作引用计数防止过早恢复。
3. `ui/reception_auto_reply.py` 在PDD发送和只读快照/确认期间使用该保持，超时也释放。原店铺/客户/草稿/许可/nonce校验不变；未知发送不重试。该修改防止新的隐藏页超时，不将历史UNKNOWN直接改为成功或可重发。
4. `core/reception_fleet.py` 在身份仍一致、来源不就绪且存在明确结束的未知发送时，保留 DELIVERY_UNVERIFIED 原因；身份变化仍优先阻断。复现测试修改前 SOURCE_OR_PAGE_NOT_READY != DELIVERY_UNVERIFIED，修改后通过。

## 分层验证

- 24模块376项测试通过，失败0、错误0、跳过0；证据 `evidence/p0-background-tests.json/log`。
- 真实隔离Qt/Chromium、禁网、临时无账号profile：9场景，包括可见/隐藏发送、隐藏时客户变化、人工草稿、撤销许可以及prepare后隐藏。合法情形测试页面只收到一次可信Enter，非法情形0次。**这是本地浏览器证据，不是平台成功。**
- 初次全组测试375/376：旧测试只等host worker退出，没有等controller异步finished回调，偶发过早断言can_accept_target。单独复跑通过；改为原有有界spin等待完整接待边界，保留发送0次和最终可接待断言，未改业务。初次结果保留在 `p0-background-tests-initial.json`。
- 实店修复版PID22748，加载文件SHA与当前修复一致。PDD身份核验通过、fleet RUNNING/BACKEND_READY、runtime RUNNING、source ACTIVE、in_flight=false；抖音两店保持OFF。
- 原隐藏商家页面通过实际传输层执行只读脚本，156ms返回；操作前后页面和widget均隐藏，操作期间Page Visibility为visible，无发送。证据 `evidence/p0-background-live-acceptance.json`、`p0-background-runtime-check.json`。这证明后台回调恢复，不能替代新回复送达验证。
- 上轮重启检查时原消息仍为SENT_UNVERIFIED，SENT总数73；后续两条新消息均完成，SENT总数增至75，UNKNOWN仍10，旧消息未补发。

## 保护与范围

原消息不补发、不清理去重；原数据保留。源码备份：`temp/pdd-background-backup-20261026-213916`；新增真实事务后的SQLite一致性备份：`temp/pdd-background-runtime-backup-20261026-214339`。不使用旧备份覆盖新数据。

当前仅拼多多单店受控验收，抖音两店暂停。用户已确认参考软件自动回复关闭/退出。Jev仍为影子建议，未开启电话、补偿或售后自动执行。

OneDesk同故障的恢复行为没有运行证据，仍为UNKNOWN；本轮不宣称1:1或全店自动化完成。

## 22:00复核：两条真实新回复成功，持续监听仍有独立问题

证据：`evidence/p0-new-delivery-confirmed.json`，只读官方历史复查，发送0次、账本写入0次。

| 新入站 | AI回复 | 提交至平台确认 | 证据 |
|---|---|---|---|
| 商品链接咨询（不公开跟踪参数） | 这款您想了解哪方面？尺码、面料还是发货？ | 7.843秒 | 原renderer submitted；原官方历史出站ID与新的独立历史证明一致；账本SENT |
| 你好，今晚客服在线 | 在的，您想问哪款衣服？ | 5.593秒 | 同店、同客服、同买家、同源消息、候选与唯一新增官方出站一致；账本SENT |

两个独立出站ID已以摘要保存，非本地乐观缓存冒充成功。Jev为建议模式，未拦截或执行售后动作。此次未单独取得买家端收件确认。

随后source因 SOURCE_NOT_READY暂停，cleanup_confirmed=false；既有公共元数据把首个原因覆盖成CLEANUP_UNCONFIRMED。已保留 `p0-after-two-sends-source-paused.json`。当前不能从最终状态倒推一定是隐藏页面超时。

新增禁网真实Qt源生命周期检查：隐藏视图的preflight/start/4次poll/stop均通过，故**没有仅凭怀疑修改监听/恢复策略**。`ui/reception_store_source.py`本次仅增加诊断：记录首个request超时边界、拒绝验证的固定代码、首个run退休原因；不输出消息、Cookie或原始响应。25项source测试通过，包含日志脱敏及首错留存测试。

后续诊断版沿用原架构和账户，只重新开始已授权PDD接待；两条成功记录和旧未知记录均保留。持续运行与断线恢复尚未完成验收。

诊断版最终检查：PID 23352，加载SHA一致，PDD RUNNING；旧10条UNKNOWN保留，两条成功均未重发。完整相关回归402项通过（26模块，0失败/错误/跳过），见 `p0-source-tests.json/log`。源生命周期和日志检查均为隔离验证，不证明长时间运行完成。当前状态证据 `p0-two-sends-final-runtime.json`。
