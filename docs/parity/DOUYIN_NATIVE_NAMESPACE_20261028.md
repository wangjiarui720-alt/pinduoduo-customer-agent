# 抖音原生收消息会话标识兼容修复

日期：2026-10-28。延续任务34；用户要求本轮先处理抖音。

## 根因与边界

现场官方消息模型存在仅提供 `security_biz_conversation_id` 的买家文字消息。原 `core/reception_douyin_native_ingress.js` 的原始回调和模型关联均要求两个会话标识同时存在且相等，会过滤这种消息。既有 pending/target 读取器已接受单个有效标识。

本次统一原始回调与独立消息模型的标识检查：至少一个存在；存在的字段均须为合法数据属性并相等。空值、显式 undefined、getter、冲突标识仍拒绝。保留店铺、买家方向、消息 ID、模型关联、去重和发送确认检查。没有修改 JVE 建议模式或数据库。

修改前备份：`temp/douyin-auto-20261028/`。现有分支 `codex/pdd-receipt-recovery-20261026`，基线 HEAD `7f49fcdeb8d283e65fb20619b512e1e227c78f21`。未清理原有未提交修改。

## 验证层次

- 原生 JS 收消息专项：28 项通过。新增单标识、原始事件与模型独立组合、去重、异常标识及 getter 拒绝案例。
- 原生接收、source、pending、target 合并回归：91 项，89 通过，2 失败。失败为未修改的 source 超时策略与旧测试断言不一致，独立执行仍失败：`test_timeout_then_late_ack_cannot_arm_or_override_terminal_cleanup`、`test_first_timeout_boundary_is_logged_before_cleanup_replaces_public_state`。保留测试和失败日志，不宣称全绿。
- 现场两店之前均出现 `SENT / platform_confirmed`，这是之前成功回复的证据，不代表本次新测试已成功。

## 本次真实测试跟踪

用户确认已从买家端发送尺码咨询。初次严格匹配预告句子未找到；刷新后的官方模型找到实际句子“你好，我想咨询一件这件衣服的尺码”（开头另有对象替代字符）。不要要求用户重复发同一消息。

该条后面是两条平台客服接入通知和一条 `auto_welcome_tag=1` 的欢迎语，不能将欢迎语视为本软件完成尺码回复。此前其他会话的 SENT 状态也不能替代本条结果。

仅刷新两个抖音页，未关闭客户端、未刷新拼多多培训考试。刷新触发现有 `RECOVERY_BINDING_CHANGED` 停止：页面 epoch 变化被现有恢复规则拒绝，自动接待偏好关闭。需要重新通过正式接待入口准入，不能伪造身份或修改账本为已发送。

桌面点击“全部店铺接待”返回 `coordinate input geometry is unavailable`，已请用户点一次恢复。当前尚未确认本条 AI 回复送达；后续以本条真实入站、生成结果、平台出站 ID 和持久状态为准补记。

## 20:35 真实结果补记：本条已完成平台确认

用户点击全部接待后，两家抖音恢复 RUNNING。针对上述同一条尺码咨询：

- 入站消息 ID `1880295834549274`，关联账本键 `089f8687ae486b534bfc946c0ba7fc3a31f5b1d7c08edeeb0972057bfab8f618`。
- 官方消息模型新增客服回复“哪款？身高体重多少，我帮您看尺码。”，出站 ID `1880296796881939`，`isFakeMessage=false`，同一会话。该回复出现一次。
- 只读查询持久账本，该入站的状态为 `SENT`，更新时间 20:32:56（北京时间）。不是其他客户的聚合计数，也不是平台欢迎语。
- 同期应用日志有 `deepseek-flash` 实际请求及正常返回记录。JVE 仍为 advisory，但本轮 verdict.available=false，不能声称本次 JVE 成功完成判断；没有将它改成阻断发送。
- 20:33 的原生入站日志继续出现 `VERIFIED_REALTIME_INBOUND`。随后两店队列均为 0、无 in_flight，待回复扫描继续增长；当前已加载 22/21 个会话，分别 18/20 个 inactive、4/1 个最后消息非买家，未见扫描阻断诊断。
- 证据：`evidence/douyin-size-reply-20261028.json`。此轮未再次要求买家发送消息；买家设备侧未另行询问收件确认。平台出站与本地关联状态已确认，长期稳定性、离线会话全量覆盖及刷新后自动恢复仍不是本次完成项。
