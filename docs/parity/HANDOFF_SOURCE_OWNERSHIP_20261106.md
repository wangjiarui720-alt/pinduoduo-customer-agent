# 消息源身份检查：脱敏线索与复核边界

## 当前运行观察

2026-11-06 22:26（中国时间）读取 `runtime/reception_fleet_status.json`：报告进程仍存活，5 家店中 0 家接待就绪。3 家拼多多与 1 家抖音的 source 显示 `RECEIVE_RESULT_UNVERIFIED`，另 1 家抖音的 source 显示 `PREFLIGHT_READY`，但其 fleet 因 `STORE_DELIVERY_UNVERIFIED` 受阻。接收告警在绑定不能确定时可能保守关联多个店铺，不能据此认定四次独立故障、四条漏收消息或来源故障的具体时间。

## scratch trace 关联线索

`temp/_source_trace.log` 的文件最后修改时间为 22:09:43；文件内容中的时间只有时分秒，不带日期或 PID。按当前 reporter 的 `created_at` / session ID 排序规则，在内存中关联当前店铺记录和 trace、只输出类别而不输出 ID：四个当前 source 带接收待核验标记的记录均出现过 `RESPONSE_REJECTED action=preflight check=native_source_ownership_unverified`；最近此类条目分别为 19:28:13、20:37:28、22:09:43、22:09:43。当前 source 预检就绪的抖音记录未找到这一类别的关联条目。上述四个末次条目的 `diagnostics` 为空。

这些条目仅提供可复查线索：scratch 文件可能混合不同日期、进程和离屏测试产生的记录，店铺列表也可能改变；关联依赖当前快照和当前记录排序。它不证明条目来自当前 PID，不证明这些 preflight 异常导致接收待核验，也不证明实际消息丢失或未送达。不要将文件时间当作告警首次发生时间。

## 源码与下一步

当前源码 `ui/reception_store_source.py:774-777` 对 `native_source_ownership_unverified` 合并了多种条件：source 已销毁、当前页面/账号归属与捕获值不一致、`account_verified` / `source_verified` / `document_matches` 任一不是 true，或出现非软诊断。该单一 check 与空 diagnostics 不足以区分是哪一个条件，且运行中进程启动早于近期源码提交，不能假设它正在运行当前源码。

建议业务侧在隔离环境分别构造并检验这些条件，并记录 PID、带日期时间、生命周期代次、平台以及不含账号、客户或消息内容的布尔结果；核对页面归属漂移和迟到回调，同时追踪 start/poll/stop 的超时、解析及清理路径。对真实会话，应先保存安全、去标识化的关联证据，并以平台消息标识和原事务核对缺失或送达，不能只通过重启、清除标记、preflight 就绪或同文回复认定恢复成功。保持现有未确认发送和停止保护。

本记录没有操作真实店铺、发送消息、读取客户正文或修改数据库、消息源、接待策略及 JEV。
