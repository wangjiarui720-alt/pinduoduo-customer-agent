# P0 消息可靠性阶段二报告

## 1. 当前消息源分析

- WebSocket 地址：`wss://m-ws.pinduoduo.com/`，连接参数由店铺/账号上下文提供。
- WebSocket 消息当前确认包含：`message.msg_id`、`message.from.uid`、`message.from.role`、`message.to.uid`、`message.time`、消息内容/type。
- `shop_id` 不在已确认的消息基础字段中，来自 WebSocket 连接上下文。
- 原始消息没有确认稳定的 `conversation_id`；当前本地会话键为 `shop_id:buyer_id`。
- 已有 Playwright：用于扫码/账号密码登录、持久化用户目录和 Cookie 刷新；登录流程结束后关闭上下文。
- 当前没有复用已登录页面的 DOM/Network 采集器；新增 `tools/pdd_browser_probe.py` 作为手动、单次、只读诊断工具。

## 2. MessageInbox 设计

实时 WebSocket 和未来后台扫描都必须先转成 `MessageEvent`，再经过统一入口写入 `message_inbox`。入口按 `channel + shop_id + platform_message_id` 幂等，缺少稳定消息 ID 不进入 AI 处理链路。现有 AI 回复逻辑保持不变。

## 3. MessageSource 抽象

新增：

- `core/message_source.py`：`MessageEvent`、`MessageSource`、`WebSocketSource`、`ReconciliationSource`。
- `core/message_ingress.py`：统一 Inbox 持久化入口，仅允许买家消息进入待回复箱。

WebSocket 处理器和对账 Worker 已切换到该入口，未来 Scanner 不需要修改 AI 层。

## 4. Scanner 接入方案

优先级：官方接口 > 后台 XHR 只读接口 > 浏览器 Network 监听 > DOM 只读兜底。接入前必须确认最后一条买家消息、最后一条商家消息、会话 ID、稳定消息 ID和待回复标志。第一阶段只读同步到 Inbox，不自动发送。

## 5. 阻塞点

尚未获得拼多多客服后台真实 XHR/cURL；当前浏览器控制通道暂时不可用。不能猜测接口、参数或字段，也不能用高频请求替代确认。

## 6. 下一步需要人工提供的信息

从已登录后台 Network 中复制“当前待回复人数/会话列表”请求的 cURL，并删除 Cookie、Authorization 和其他敏感值。收到后只做接口解析、字段映射和只读同步。

## 验证

- 新增消息来源/统一入口/浏览器诊断测试：8/8 通过。
- 原有全量回归：35/35 通过。
- 语法检查通过。
