# P0 消息可靠性专项：第一阶段审计记录

## 当前结论

现有系统的实时链路为：

`Pinduoduo WebSocket → PDDChatMessage → Context → Message Queue → Consumer → Keyword/AI Handler → SendMessage`

WebSocket 消息会带有 `message.msg_id`、`message.from.uid`、`message.to.uid` 和 `message.time`，并被转换到 Context kwargs。消费者会按 `channel + shop_id + user_id + from_uid` 串行处理。

## 已确认的可靠性问题

1. WebSocket 曾出现大量 1006 断开。重连后会继续监听，但当前没有断线窗口补账。
2. 启动恢复曾因空账号查询误报 0/0，已修复为保留有效账号快照；当前已验证 5/5 账号启动。
3. 当前没有统一 Message Inbox。WebSocket 直接进入队列，平台历史待回复消息没有统一入口。
4. 当前没有客服后台 reconciliation worker，因此后台已有“待回复人数”不会自动进入 AI 链路。
5. `SendMessage.send_text` 当前可返回接口结果，但尚未建立统一的 SENT/VERIFIED 状态和平台侧回读确认。
6. 当前消息过滤会排除空、系统身份包、system_push 和若干平台账号 UID；该过滤只影响记录，但需要纳入 Inbox 前重新审计，避免误丢买家消息。

## 已确认的身份字段

- shop_id：自动回复账号及 WebSocket 连接参数
- buyer_id：`message.from.uid`，进入 Context 的 `kwargs.from_uid`
- platform_message_id：`message.msg_id`，当前已进入 Context kwargs
- message_timestamp：`message.time`
- conversation_key：当前消费者使用 `channel + shop_id + user_id + from_uid`

## 当前平台扫描能力审计

已确认登录后的拼多多后台存在实时管理页面：

`https://mms.pinduoduo.com/chat-service/status`

该页面可读到“当前待回复人数”。实际测试中后台曾显示待回复人数为 1，而本地 WebSocket 日志没有对应消息，证明平台侧待回复状态可以作为对账信号。

尚未确认的字段：未回复会话列表、会话历史、最后一条客户消息、最后一条商家消息、稳定平台消息 ID。下一步必须在该页面或其网络请求中确认，不能直接猜测 DOM/API。

## 当前改动边界

- 已暂停 V2.0.2、评价恢复、Jev、电话和 UI 新增功能。
- 不修改 CustomerAgent 的回复策略。
- 不替换现有 WebSocket 链路。
- 不在未确认平台字段前启动高频扫描或自动发送。

## 2026-09-27 验证记录

- 已加入 `core/message_reconciliation.py` 对账框架：扫描器通过依赖注入，未配置时安全跳过。
- 对账结果按 `shop_id + platform_message_id` 写入统一 Inbox，重复消息幂等跳过，缺少平台消息 ID 的项目不进入处理链路。
- 已新增 3 项自动化测试：新消息恢复/重复与缺失 ID 跳过、扫描器异常隔离、未配置扫描器安全跳过。
- 针对性测试 3/3 通过，全量回归 35/35 通过。
- 覆盖重启后 5/5 店铺建立 `P0_WS_CONNECTED`，自动回复启动日志为 5/5。
- 仍未接入真实平台扫描器：后台待回复列表与稳定消息字段尚未完成只读确认，因此当前不会声称“已自动扫描后台待回复”。

## 下一阶段实现顺序

1. 记录 WebSocket 入站统一事件，建立 Inbox 表及平台消息幂等键。
2. 完成平台客服后台只读扫描，先只记录发现结果，不发送。
3. 将扫描发现事件接入同一 Inbox/Consumer 链路。
4. 增加断线重连后补账和启动补账。
5. 增加发送状态与平台确认状态。
6. 添加故障注入测试 A-M，并做 5 店铺回归。

