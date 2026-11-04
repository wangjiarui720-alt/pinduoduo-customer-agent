# 抖音目标消息模型等待与诊断

## 现场证据

21:06:33 馨之蔓收到官方 SDK 新消息并入队，目标读取后整店以 FOCUS_RECHECK_REJECTED / ACCOUNT_UNVERIFIED 暂停。原日志显示账号匹配检查通过，但文档、输入框和目标证明均未产生。旧日志未保存 reader diagnostics，所以不能将当次失败唯一归因于模型未就绪。

随后对同一官方会话只读复查，账号通过、目标消息可回复。最新待回复为买家反馈同单号两件衣服只收到一件；没有主动发送测试文字或改写去重记录。

## 已复现的缺陷及修改

目标 JS 读取器在 MobX 模型尚未就绪时返回 SDK_TARGET_MODEL_PENDING；这时已经核实账号，但 baseline 为空、composer/attachments 为默认保守值。旧 focus 逻辑先将这些缺失值判为失败，返回空证明，使 runtime 误认为账号验证失败并暂停整店。

`ui/reception_store_focus.py` 新增严格限定的等待分支：仅适用于抖音 SDK 目标模式、正确 schema/来源、账号和店铺/客服一致、唯一诊断为 SDK_TARGET_MODEL_PENDING 的结果。在原时限内重新读取，不选择客户、不修改输入框、不调用发送、不延长截止时间。后续仍需原完整证明。未知诊断、身份失败和过期不能进入此等待分支。

新增白名单化 last_read_diagnostics，失败日志记录固定原因，其他值仅标记 OTHER_READER_DIAGNOSTIC，不写入客户正文。

## 隔离验证

- 新增模型未就绪→只读重试→完整证明、截止时间不延长、账号失败拒绝、未知诊断不泄漏等测试。
- SDK target、JS target、store runtime：48 项通过。
- store focus 35 项存在 4 项原滚动测试失败；使用修改前备份复测，同样 4 项失败，未删除或放宽断言。
- 修改前源码备份及结果日志：temp/douyin-focus-20261028/。

## 真实验证边界

用户确认本轮新增店铺登录完成、允许重启后，旧进程 118380 正常退出，保留账号资料、数据库和去重状态，使用原 start_local.ps1 加载修复。后续以新进程、实际待回复及平台出站记录单独验收；隔离测试不等同业务完成。

## 重启后的实际结果

新进程 31536、CDP 59881。五家已登录抖音店身份均核验通过，监听 ACTIVE、接待 RUNNING；本次没有要求用户重发测试消息。

馨之蔓原待回复 `1880298917264387` 已出现同会话正式客服消息 `1880300129084420`（sender_role=2、isFakeMessage=false），该触发后只观察到一条出站。SQLite 只读核对相同五元身份的去重键为 SENT，时间 2026-10-28 21:25:52。回复内容为“是包裹里只收到一件吗？确认后订单页申请售后。”。这是平台出站和本地账本交叉验证，不等同买家端本轮人工确认。

## 额外定位：官方消息 sender 空值

重启初期同一消息的 sender 是空字符串，ext.security_sender_id 精确等于官方会话 buyerId，消息与两种安全会话命名空间、店铺均一致。待回复读取器及目标读取器只接受 sender===buyer，因此返回 PENDING_MESSAGE_UNVERIFIED / SDK_TARGET_BUYER_CHANGED。

最小修改 `core/reception_douyin_pending.js` 和 `core/reception_douyin_target.js`：仅当 sender 为严格空字符串时，允许自身数据属性 security_sender_id 精确匹配已核验买家。非空冲突、null、undefined、缺失或访问器均不接受。保留原消息 ID、店铺、会话、ObjectNode 成员和二次稳定性检查；没有新增发送路径或更改去重表。待回复扫描每次从磁盘生成脚本，无需再次打断登录重启。

因果边界：21:25:52 的回复早于此 JS 补丁 21:29:28 落盘；之后官方模型已补全 sender。该回复证明重启后的真实接待恢复，不能归因为新空值兼容分支。兼容分支目前由真实字段观察及隔离复现证明，尚无独立真实发送样本。

剩余差异：姿兰仍有一条图片占位消息 `1880299339817036`，随后为超时通知。扫描器把它作为候选，但目标读取器不将 `[图片]` 当可回复文字，已 supersede；该条没有自动回复成功。下一项应审查媒体来源、OCR/视觉上下文与目标证明连接，不能凭占位文字生成商品事实。

回归发现：pending ledger 测试在 PREPARED、DRAFT_REVIEW、ERROR、SKIPPED 四个子场景仍失败；该测试直接调用未在本轮修改的 core/reception_auto_reply.py，不执行本轮修改的 JS 或 focus。未修改这些断言或账本逻辑。不得将相关测试组写为全绿。

本轮证据：`docs/parity/evidence/douyin-focus-sender-20261028.json`。源码备份、修改前两项复现失败、回归日志保存在 `temp/douyin-focus-20261028/`。JVE 仍为 advisory；当前已看到可用售后建议，但它不拦截或执行售后操作。

最终针对性验证：pending、target、SDK target focus、SDK send、store runtime、page resume 共 102 项通过（`final-targeted-tests.log`）。包含空 sender 官方身份精确匹配，以及缺失、错误、访问器、非空冲突、null、undefined 拒绝场景。上述独立账本测试失败仍保留，不包含在这 102 项通过数内。
