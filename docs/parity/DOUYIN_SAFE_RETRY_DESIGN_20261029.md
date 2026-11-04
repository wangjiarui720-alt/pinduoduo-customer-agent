# 抖音明确未发送后的单次安全重试设计

**状态：设计，尚未实现或在真实平台验证。** 本文不改变接待、发送、数据库或运行状态。JVE 保持仅提供建议；任何支付、退款、补偿、电话或售后执行均不在本方案内。

## 已核对的当前行为

1. 原消息键由 `(platform, shop_id, customer_uid, conversation_id, message_id)` 序列化后计算 SHA-256；浏览器会话和客服账号不参与键计算。`core/reception_auto_reply.py:_message_key`、`_Ledger.claim_pending` 和普通 `claim` 对已有 `SENT_UNVERIFIED` 不重领。两个现有合成测试覆盖了重启和变更浏览器/客服后，**相同完整身份的同一消息**不会重新生成：`tests/test_reception_auto_reply.py::test_ambiguous_send_is_not_retried_after_restart_or_new_browser_session`、`tests/test_reception_auto_reply_targets.py::test_real_session_ledger_identity_survives_restart_and_ambiguous_send`。它们不是实际平台和完整多店重启验收。
2. `_unverified_dispatches`、scheduler 的 `HANDOFF_UNVERIFIED`、`_explicit_pause` 和接待意图是内存状态。`ui/native_reception.py` 的启动定时器调用 `ui/reception_fleet.py:start_on_launch`，后者为本进程未显式暂停的店重新走启动路径。重新启动后，相同消息的 SQLite 去重可以继续保护，但旧店级未知发送暂停和票据不会自动重建；现有合成测试不证明重启后整个店铺保护等价。日志中 `in_flight` 可以代表保留的未决调度票据，不等于网络请求仍在执行。
3. 曾尝试根据 renderer 的 nonce 与 `side_effect_started=false` 升级为未发送证明，独立合成审查发现无法证明同一 nonce 的完整生命周期，该提升**已撤回**。当前只有 Python 在尚未排队任何 `page.runJavaScript` 时，发现本地授权撤销或本地 builder 固定拒绝，才可认定本次未发送；任何 renderer 返回的 `BLOCKED`、nonce 或 `side_effect_started=false` 均不能作此证明。此修改尚未加载到旧客户端，未在真实平台验收。
4. 确定未发送可使 `core.complete_send` 写入 `CANCELLED`；`StoreProductionNativeAutoReplyController._store_status` 将该 ticket 作为 `CANCELLED` 结束。相同待回复候选可在 scheduler 层被重新接纳，但 `claim_pending` 的 SQL 允许重领 `BASELINE/SKIPPED/ERROR/DRAFT_REVIEW/PREPARED`，**不允许 `CANCELLED`**；核心因此返回 `duplicate_message`，scheduler 随后记为 `SKIPPED`。同一进程中不会形成无限发送循环，但客户可能仍未收到自动回复；新进程可再次扫描一次，核心仍会拦截。以上是代码路径推断，尚未以真实未发送回调验收。并非所有 `CANCELLED` 都携带确定未发送证明；绝不能把所有 `CANCELLED` 无条件加入重领列表。旧记录不得推断可重试。
5. 新建的 `DouyinAttemptStore` 尚未默认注入生产；它与原 ledger 当前分两次事务写入，不能直接作为自动重试许可。它的摘要不能证明平台送达或发送者身份。

## 信任边界

目前只认可 `OwnedPageTransport` 在**尚未排队任何 renderer JavaScript**时、由 Python 本地获得的确定拒绝：授权撤销，或 builder 生成并被本地严格识别的固定拒绝表达式。这证明该次 transport 调用未提交平台操作；它本身不等于允许自动补试。尤其授权撤销可能代表用户暂停或所有权变化，不得自动补试。当前固定 builder 拒绝涉及快照、配置或发送许可无效，也不能仅凭本地拒绝自动重试，须先证明具体原因可恢复并重新取得完整业务许可。

不得将现有 renderer 的 `BLOCKED`、nonce、`side_effect_started=false`、原 `verified_not_sent` 或它们的任意组合用于生成可重试凭据。同一 nonce 在早期阻断时尚未被消费，条件恢复后重放可能调用发送；历史 nonce 状态损坏时，已发生发送的同 nonce 重放也可能返回看似未发送的阻断。以上均有离线 Node 合成复现，**不是**真实平台曾发生该情况的证据。

未来如需使用 renderer 发送前证明，必须先另行设计并验证跨早期拒绝、重复运行、状态损坏、迟到回调、页面/文档替换及重启的 nonce 全生命周期；无法确认任一边界时保持 `SENT_UNVERIFIED`。本方案不假设现有 nonce、字段、固定原因白名单或单次回调足以证明整个 attempt 未发送。

自动补试还应只允许明确可恢复的短暂原因，并经产品和测试确认；无权限、人工暂停、策略关闭、店铺或账号变化、页面切换、异常结构及未知原因应停下供核对。即使是本地 `authorization_revoked`，也不能把用户主动暂停当作自动重试许可。平台 `checkCanSendMessage` 一旦调用，即便返回 false，也不在当前已证明的服务调用前范围内；重复 nonce、超时、错 nonce、缺少回调、发送异常和其他 `SENT_UNVERIFIED` 一律不创建许可。

## 建议的持久状态与事务

在**同一现有 reception ledger SQLite 数据库**增设独立版本表，以原 `message_key` 为唯一范围保存固定证明类型、固定原因、原 reservation 的不可逆标识、重试状态、已消费次数和限频时间；不记录消息正文、草稿、Cookie、token 或完整异常。为跨进程按店保留未知保护，需要另外保存受控店铺关联；它只能从原有已核验 attempt 捕获，不能从三字段哈希反推。旧未知记录若无法确定所属店和会话，需要保留现状、明确提示人工核对，不能为它伪造可重试凭据。

推荐每条消息的补试状态：

| 状态 | 含义 | 可自动补试 |
| --- | --- | --- |
| 无凭据 | 旧记录、未提交证明或结果未知 | 否 |
| `AVAILABLE` | 未来经独立验证的安全证明和明确可恢复原因均已持久化，且未消费 | 仅满足全部新鲜待回复与账号守卫时，最多一次；当前 renderer 字段不能创建此状态 |
| `CONSUMED` | 已将唯一一次补试原子领走，不代表已经发送 | 否 |
| `EXHAUSTED` | 一次补试结束或需人工核对 | 否 |

所有 ledger/proof 状态变化使用同一连接的 `BEGIN IMMEDIATE` 与受条件限制的更新，检查 rowcount 和身份；不得在发出成功状态或重新排队前先部分提交：

1. 未来若存在已经证实符合上述信任边界、且原因获准自动补试的内部证明，并且原活动 reservation 匹配，才考虑在**同一事务**把原 ledger `SENT_UNVERIFIED → CANCELLED` 与新增 `AVAILABLE, count=0` 一起写入；已存在冲突记录、ledger 发生变化、重复回调或事务失败则拒绝证明，保持未知或已有状态。当前 renderer 回调不可触发这一步；本地授权撤销同样不得创建可重试凭据。不得让外部调用者仅凭任意布尔参数创建凭据。
2. 后续由官方待回复扫描重新发现相同 message key，且拥有新鲜有效的 owned scheduler ticket、店铺/客服/买家/会话/消息/文档身份一致、当前仍为最新未回复、无人工接管及无手工草稿、店铺 AI 与自动接待仍被用户允许。经限频后，在**同一事务**把 ledger `CANCELLED → GENERATING` 与 `AVAILABLE → CONSUMED, count=1` 一起完成。并发只允许一个成功；失败时不生成、不发送。不可使用昵称、头像、红点或等待时间单独当身份及已回复证明。
3. 消费一次后，无论再次得到发送前拒绝、模型失败或上下文变化，自动补试额度不重置。保留 `CONSUMED/EXHAUSTED` 和固定原因，UI 明确提示人工核对；其他客户的互斥和去重保持原状。不同的新买家消息使用不同 message key，并继续执行原策略与发送条件。
4. 补试只有经现有 reservation、临发送再核验、一次性 SDK 调用及平台回执规则才能标记 `SENT`。执行后的任何结果不明仍为 `SENT_UNVERIFIED`，不得再次发送；`ANSWER_PRESENT` 仅表示经独立官方历史证据确认存在后续回复，不证明回复一定由本软件发出。

## 崩溃、重启与重入边界

- 崩溃在 SDK 排队或回调前：原 ledger 已是 `SENT_UNVERIFIED`、没有已提交证明；保持未知，不重试。
- 未来确定未发送的本地证明产生后、事务提交前崩溃：事务全部回滚，仍为未知；不能凭 renderer 回调、日志、UI 或失效的内存 nonce 补造证明。
- 首个原子事务成功后崩溃：持久 `CANCELLED + AVAILABLE` 可在重启后由**新鲜**平台待回复和账号守卫重新评估；旧的内存票据或红点不是许可。
- 消费事务提交前崩溃：保持 `AVAILABLE`；若相关资格后来变化必须重新核验，不能沿用旧帧。
- 消费事务成功后、生成/预检查/发送前任意时点崩溃：`CONSUMED` 仍在，绝不第二次自动消费。当前 `_Ledger.recover_in_flight` 会将遗留 `GENERATING/PREPARED` 转为 `DRAFT_REVIEW`，而 `claim_pending` 会重领 `DRAFT_REVIEW`；因此必须在**所有 pending 和普通生成入口**持久检查已消费状态，避免这条恢复路径绕过最多一次。该情况保留人工核对，不因进程重启而重置预算。
- 第二次尝试的 SDK 已可能调用或回执未知：保持 `SENT_UNVERIFIED`；即使后来收到了重复或迟到的阻断回调，也不从未知改为未发送。原回调的 nonce、页面与 reservation 不可被另一次使用。
- 已证明未发送但 ledger 与现有可选证据表 `mark_not_sent` 之间崩溃：不能删除旧 RESERVED；未来统一事务或专门的可证恢复应保守处理。旧数据、会话、业务库、日志均不清理。
- 重启后恢复店级未知暂停与处理其他客户属于另一项功能：要先有可验证的店铺归属、明确运维展示和用户原接待意图，不应因为该补试设计而直接解除整店保护。

## 必要验证

- 先验证当前 renderer 阻断始终不能生成未发送或补试凭据；覆盖同 nonce 早期阻断后重放、nonce 状态损坏后重放、跨文档、重启及迟到回调。未来若设计出可验证的 renderer nonce 全生命周期，再单独测试该方案；不得把现有字段视作证明。
- 针对 Python 本地未排队 JS 的固定拒绝，验证仅记本次未发送；授权撤销不自动重试。未来获明确批准的可恢复原因，才测试 owned transport → Qt 控制器 → scheduler → SQLite → 新鲜 pending 只产生一次凭据、一次重领，第二次阻断与反复扫描均不再调用发送。
- 针对 `SENT_UNVERIFIED`、旧 `CANCELLED`、已调用平台 check、错 nonce、缺回调、重复/迟到回调、文档/账号/店铺切换、人工输入/暂停、策略关闭分别证明不授权补试。
- 临时 SQLite 上注入上述每个崩溃点并重新构造进程；并发两次 claim 仅一次成功；用户数据字段不进入日志；多店、同买家不同店及新消息均隔离。
- 回归现有拼多多、抖音发送与独立回执、人工接管、消息去重、JVE 建议、登录与重连；保留已存在的测试，不用模拟成功代替外部结果。
- 在已授权测试账号与隔离店铺核验真实平台一次未发送分支，再验证新鲜未回复触发一次实际发送、官方新增消息和买家端接收；禁止参考软件与本软件同时自动回复生产客户。测试和本地链路通过不代表真实交付或全店稳定。
