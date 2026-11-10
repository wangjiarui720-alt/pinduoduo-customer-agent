# OneDesk 注入 JS 情报（2026-11-10，反编译静态分析）

来源：`temp/onedesk_extract/`（92 轮从 OneDesk AI.dll 清单资源切出）。
四个脚本均为只读观察桥，无一调用页面导出函数，属性描述符探测+可恢复包裹。

## 1. UniChatAI.Services.Douyin.new_ab.js（14KB）——抖音 a_bogus 签名器

完整实现 `getABogus(url, data, userAgent)`：
- SM3 哈希（`get_arr`，初始向量 1937774191… 为标准 SM3）
- RC4 变体字节混洗（KSA 用固定盐 121 / UA 盐 12 两套 S-box）
- 自定义 base64 字母表 `Dkdpgh2ZmsQB80/MfvV36XI1R45-WUAlEixNLwoqYTOPuzKFjJnry79HbGcaStCe`
- 输入=URL 参数串+请求体+UA，混入双时间戳、UA 指纹数组（含 `MacIntel` 字样）

**意义**：OneDesk 可在页面外直接调抖音 Web 接口（签名自算，不依赖页面上下文生成
anti-content）。这正是我们抖音 pilot 缺的能力——我们目前全靠 DOM/CDP，页面重载即
SCOPE_CHANGED 停摆。**采用需用户决策**（平台风控风险+需实机验证），实现参考本文件
纯 JS 可直接移植 Python（hashlib 无 SM3 需自行实现或 gmssl）。

## 2. UniChatAI.Qianniu.SendTrace.js（49KB）——千牛发送追踪

核心架构：**不刮 DOM，订阅千牛工作台 SDK 对象模型**：
- 只读探测 `window.workbench.im.singlemsg / im.bizutil / intelligentservice / robot`、
  `window.imsdk / IMSDK / abilitycenter`（boundaryInventory，属性描述符，
  "绝不调用导出函数或访问器"）
- outgoing 事件读 `cid / originalData.text / mcode.messageId / sendStatus`，
  买家 ID 从会话 ID `xxx.1-…` 前段提取
- 幂等去重：`eventName|cid|messageId|status` 键
- `assessNativeResponse`：沿包装结构最多 3 层解 JSON，检查
  `code/resultCode/errorCode/sub_code/subcode`；注释明言"**不把回调完成当作送达**"
  ——与我们 SENT_UNVERIFIED durable 账本同一哲学，无需对齐改动

## 3. UniChatAI.Qianniu.ManualObserve.js（49KB）——人工行为观察

导出 `window.__onedesk_qn_manual_observe`，五类用途：
- **XHR/fetch/sendBeacon 钩子**（installNetworkHooks，描述符包裹可 restore）
- **WebSocket.prototype.send 包裹**（installSocketHooks，保存原 descriptor）
- **UI 交互捕获**（click/keydown/submit/pointerdown→captureUiInteraction）
- **转人工判定**：classifyTransfer 正则
  `transfer|handoff|assign|takeover|manual.{0,12}service|human.{0,12}service`
  匹配请求方法名，合法标识符直传否则降级 `transfer_keyword_detected`
- **隐私过滤**：safeFieldName 黑名单
  `token|cookie|secret|password|authorization|content|message|text|body|phone|
  address|buyer|user|account|shop|customer`——只上报元数据不上报内容
- 事件 schema：`resource_request{endpointHost,endpointPath,httpMethod,httpStatus,
  elapsedMs,initiator}`，spend() 限流，elapsed 封顶 120s

**可借鉴**：我们的人工兜底学习靠 chat_records 轮询配对（55 轮修复）；OneDesk 在
页面内实时捕获人工发送事件。若未来做淘宝/千牛支持，此架构（SDK 对象订阅+网络钩子）
是 1:1 参考路径；转人工正则可对照我们 config 的 handoff 词表查漏。

## 4. UniChatAI.Qianniu.MediaTrace.js（9.7KB）

小体量媒体事件追踪（图片/视频消息 trace），细节略。

## 5. 混淆载荷 n0RewLFvFsys7nxqxJ.Y9Sjo3wDtMcGHk1UZy（2.5MB）

头 32 字节 `8ed08fbd aebff3ac 91511d4b de708357 …`，首 4KB 256 个字节值全分布
（高熵）——加密或压缩后加密体，非 BAML/ZIP/已知魔数。离线无法进一步定性，保持未解
（疑似授权/配置载荷，运行时由 .NET 侧解密）。

## 采纳清单（需决策/实机的标 ★）

| 项 | 动作 | 状态 |
|---|---|---|
| 发送确认"回调≠送达" | 已是既有设计，无需改 | 关闭 |
| 转人工词表对照 | 对照 classifyTransfer 正则查漏 config handoff 词表 | 可做（低风险） |
| 千牛 SDK 订阅架构 | 未来淘宝支持时参考 | 存档 |
| ★ 抖音 a_bogus 直调接口 | 需用户决策+实机验证 | 挂起 |
| ★ 混淆载荷 | 等网络/动态分析条件 | 挂起 |
