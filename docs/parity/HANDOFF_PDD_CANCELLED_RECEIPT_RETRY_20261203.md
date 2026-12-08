# 拼多多已撤销的旧回执阻断同一条积压消息

**P0，回执服务，2026-12-03。** 一家拼多多店铺的真实文字咨询连续进入发送流程，DeepSeek 已生成答复，客户端因保存新回执失败而取消发送。官方待回复页仍有这个买家和这条原消息。

## 现场证据

- 12 月 2 日 23:51 和 12 月 3 日 00:05 前后的两次只读检查，都在同一已核验店铺的完整官方待回复列表找到同一条原咨询。列表有一行，买家、原消息编号都唯一匹配。第二次检查时原生监听已注册，也已识别该条目。脱敏记录分别在 `temp/pdd-open-scope-20261202-late.log` 和 `temp/pdd-open-scope-20261203-live.log`。
- 00:08:47 正式客户端记录答复已生成且可自动发送。00:08:52 客户端报告“发送核验上下文未能保存，本轮未提交回复”，随后撤销本次操作。00:09 待办回到 `open / verified_not_sent`。这次生成没有对应的官方出站编号。日志在 `temp/pdd-idle-poll-formal-20261202.stdout.log`。日志中其他买家或店铺的事件不作为本条证据。
- 该生成窗口内可以看到 DeepSeek 客户端请求及返回记录。JEV 在 00:08:46 返回 HTTP 403，随后工作线程仍在 00:08:47 返回 `PREPARED / may_auto_send=True`，符合用户指定的“JEV 可用时给建议”模式。
- 以原店铺、买家和消息查询，原回执为 `CANCELLED`，当前消息账本也为 `CANCELLED`，消息键另有 `OWNED_NOT_SENT` 来源。原回执未设置提交时间、确认时间、页面发送编号或官方出站编号。此次发送前报错的尝试确实没有提交。当前来源按消息键保存，不能单独证明更早一笔预留的结果。

## 独立复现

在项目根目录用项目 Python 执行以下代码。它复用现有测试夹具，只创建临时数据库。先由正常接口保存第一笔回执，再模拟原账本已确认撤销，最后为同一原消息建立新的发送预留。

```python
from dataclasses import replace
from tests.test_reception_receipts import ReceiptStoreTests
from core.reception_receipts import ReceiptConflict

case = ReceiptStoreTests("test_context_key_matches_original_durable_ledger_identity")
case.setUp()
try:
    context = case.context()
    case.ledger(context)
    first = case.store.save_before_send(context)
    case.ledger(context, "CANCELLED")
    cancelled = case.store.settle_from_ledger(first.receipt_id)
    assert cancelled.submitted_at is None
    case.now += 20
    retry = replace(context, reservation_id="new-approved-reservation", created_at=case.now)
    case.ledger(retry)
    try:
        case.store.save_before_send(retry)
    except ReceiptConflict as exc:
        assert str(exc) == "receipt_context_conflict"
        assert case.store.get(first.receipt_id) == cancelled
    else:
        raise AssertionError("当前已能保存新预留，请重新验收正式结果")
finally:
    case.doCleanups()
```

实跑得到 `old_state=CANCELLED`、`previously_submitted=false`、`new_ledger=SENT_UNVERIFIED`、`result=receipt_context_conflict`、`old_receipt_intact=true`。结果在 `temp/pdd-cancelled-receipt-repro-20261203.log`。

## 责任边界和验收

`ui/reception_auto_reply.py` 在发送前调用 `ui/reception_receipt_recovery.py` 的 `capture_before_send`，后者调用 `core/reception_receipts.py` 的 `PddReceiptStore.save_before_send`。服务按原消息唯一保存回执，已有行只允许对完全相符、仍未结案的上下文做幂等登记。原回执虽已撤销，新的合法预留仍会触发冲突。正式客户端当前对多种保存异常使用同一句提示，具体冲突码来自独立复现。

在 `core/reception_auto_reply.py` 中，正常领取待办会把消息推进到生成状态，并在同一事务中消费原消息键上的未发送来源。后续失败又可写入新的来源。回执服务如需要使用这项凭据，需绑定产生它的原预留和实际被批准的新预留。仅检查回执缺少提交时间，或事后按消息键查到 `OWNED_NOT_SENT`，不足以完成这项关联。当前原消息也没有 180 秒超时结算记录。

最初按分工交接给 CodeBuddy CN。随后用户明确将本处回执修复交给 Codex，并让 CodeBuddy CN 暂停编辑该服务。验收条件如下。

1. 只在能证实旧尝试确实未产生外部发送、当前新预留仍属于同店同客同原消息时登记新尝试。保留原回执及其取消依据。
2. 已提交、结果未知、已确认、店铺或身份不符以及并发争用的旧尝试继续受现有保护。迟到的旧回调不能修改新尝试。
3. 覆盖重复登记、并发、重启、数据升级和同店其他买家接待。现有平台消息编号唯一性和原始回执查询继续有效。
4. 用正式客户端自动接手仍在官方待回复列表中的原咨询，核实同一店铺、买家、原消息、答复正文和唯一新出站编号，再记录业务成功。平台已有人工或机器人答复时据实核销，不补发。

## 修复和正式加载

在原分支 `codex/pdd-receipt-recovery-20261026`、提交 `4c1a15f` 的现有工作区上保留了未提交文件备份。2026-12-03 01:39:49 正式客户端正常退出后，用 SQLite 在线备份接口保留了修改前的回执数据库，完整性检查通过。

正式接待在原生适配器证实本预留未开始外部发送、对应账本也确实接收取消时，才持久保存原回执编号、预留编号、上下文和取证时间。带提交时间、发送编号、超时结算、在途保护或其他归属的记录不能凭此重开。原咨询重新被平台提醒和领取后，服务在同一事务中比对新预留的店铺、账本所有者、买家、会话和原消息，保存新回执。原回执可按原编号读取。旧的确认回调和没有预留编号的旧页面导入均不能更新新一代。数据库冲突会回滚整次替换。

原积压条目建立于升级前。旧版原生跟踪在 22:35:01 记录了确切原消息编号，22:35:05 保存回执，22:35:11 在 `WAIT_PREPARE` 返回 `SEND_NATIVE_CANCELLED`，22:35:12 对应正式客户端记录发送前取消。校验还匹配了完整店铺与客服绑定、确切原候选的日志前缀、仅有一个在途预留的时间窗口，以及这条官方待办的买家和消息编号。只有这些依据全部成立才为这一笔补记了历史未发送凭据。证据摘要在 `temp/pdd-qualify-legacy-recorded-20261203.log`。其他旧取消记录按各自证据处理。

01:40:32 从正式入口加载修复，实际宿主进程为 32464。01:45 九店同时就绪。原咨询因旧版六次失败进入既有 30 分钟冷却，最后一次尝试在 01:27:21。正常调度会重新核对官方提醒、买家会话和发送条件。

三个最初失败的用例在修复后通过。真实临时 SQLite、Qt 接待控制器和回执恢复三个模块共 73 项通过，另一个插入冲突回滚用例通过。标准回归覆盖 23 个模块、496 项，零失败。交付自检九项、零失败、两项配置提示。结果见 `temp/pdd-receipt-repeat-integrated-20261203.log`、`temp/pdd-receipt-retry-rollback-20261203.log`、`temp/pdd-receipt-generation-regression-20261203.log` 和 `temp/pdd-receipt-generation-delivery-20261203.log`。

## 原积压咨询已在平台结案

| 北京时间 | 同一原咨询的实际结果 |
| --- | --- |
| 01:45 | 在拼多多官方聊天历史找到唯一原问题。它是最后一条消息，之后商家消息为零。 |
| 01:57:30 | 正式调度自动重开冷却期届满的原待办，领取次数仍为六。 |
| 01:57:35 至 01:57:45 | 接收原消息，进入店铺队列，交给回复引擎并生成允许发送的候选。 |
| 01:57:48 至 01:57:52 | 同一原消息获第七次领取和新的发送预留。数据库新回执为 `SUBMITTED`，旧取消凭据保留。 |
| 01:58:02 | 平台历史确认，回执状态 `CONFIRMED`。同一条待办自动转为 `completed / answer_present`。 |

独立从已认证的官方聊天页再读一次，核对了店铺、客服、买家、原问题和答复正文。原问题之后恰好有一条新商家消息，官方出站编号与回执的编号一致。编号摘要为 `e5587e2bf9f6fc0b`。此处已验证自动提交、官方会话出现答复和本地结案。拼多多原生输入没有绑定发送者的直接 ACK，账本据实保留 `ANSWER_PRESENT`。买家端已读状态未知。

这次全程沿用旧买家的原咨询和同一条待办，未手动点击发送、重置尝试次数或请买家重发。证据分别在 `temp/pdd-receipt-generation-official-before-20261203.log`、`temp/pdd-receipt-generation-official-after-20261203.log` 和 `temp/pdd-receipt-generation-live-20261203.json`。另外五个原生收发兼容模块共 111 项通过。接待页离屏启动及截图通过。

## 结案后的全店复核

12 月 3 日 01:59，读取四家拼多多店已认证的官方待回复列表，逐店验证账号、列表范围和分页终点。三家列表为空，一家有一张 64 型咨询卡。普通买家文字待回复共零条。证据见 `temp/pdd-receipt-generation-four-official-panels-20261203.log`。

02:06 逐店读取飞鸽当前已加载的会话，四家已认证店铺各有 21 条，共 84 条。平台均显式标记会话已关闭，其中三家各有一条关闭时买家消息仍在末尾。此次快照中可派发候选为零。第五家店在本轮读取时未通过认证，尚缺该店的待回复快照。02:08 飞鸽当前账号仍与原店铺和客服绑定相符，官方账号返回 `loginExpired=true` 和 `networkError=false`。这是抖音「姿兰服饰女装店」，已提示用该店账号重新登录。其余四家抖音和四家拼多多当时均已就绪。证据见 `temp/pdd-receipt-generation-douyin-five-pending-20261203.log` 和 `temp/pdd-receipt-generation-douyin-five-scope-20261203.log`。

同一时间本地还有一条未结和五条待复核。未结项属于上述过期店铺，旧发送预留仅经超时结算，是否产生过实际发送仍待核实。五条待复核为抖音三条历史发送、拼多多一条图片发送和一张需人工处理的售后咨询卡。

02:25:09 原售后咨询卡随官方待办信号消失而归档，状态为 `retired / official_signal_cleared`，派发次数为零。02:27 再次逐店读完四家拼多多的官方列表，四家均为零条。此时本地剩一条未结、四条历史待复核。证据见 `temp/pdd-receipt-generation-four-official-panels-cleared-20261203.log`。

02:37 用正式新宿主再次核对，四家拼多多的官方列表均为空，账号和分页均已核验。原积压问题在官方聊天中仍只对应同一个出站编号，答复正文匹配，重启后没有重复发送。证据见 `temp/pdd-receipt-generation-four-official-second-boot-20261203.log` 和 `temp/pdd-receipt-generation-official-second-boot-20261203.log`。

## 跨日统计交接

同一条积压咨询首次接收于 12 月 2 日，重新发送及平台确认发生在 12 月 3 日。对照升级前备份和当前库，首次接收时间始终为 12 月 2 日，但 `core/reception_dashboard_stats.py` 的当日查询按当前发送预留的建立时间筛选，该消息在收件统计中从 12 月 2 日移到了 12 月 3 日。后续验收应核对首次接收归日和实际答复归日。统计服务列入 CodeBuddy CN 的分工，脱敏复现保存在 `temp/pdd-receipt-generation-reporting-window-20261203.json`。
