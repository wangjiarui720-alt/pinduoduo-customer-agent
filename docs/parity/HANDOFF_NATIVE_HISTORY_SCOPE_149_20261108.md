# 原生接待与旧记录链路：限定范围只读线索

用户要求沿用现有数据库，并让自动接待与学习、记录形成闭环。对 `ui/reception_auto_reply.py`、`ui/reception_store_dual_factory.py`、`ui/reception_fleet.py`、`core/reception_store_dispatch.py` 这四个文件的文本搜索，未发现 `MessageInbox`、`ChatRecord`、`chat_record_service` 或 `message_inbox` 引用；`ui/reception_auto_reply.py` 有 `PddReceiptRecovery`，但仅凭这一名称不能判断消息已写入旧记录链。

该线索与 `FEATURE_PARITY_MATRIX.md` 的 P-003 相符，但矩阵及本次四文件搜索都不能证明项目其他调用路径绝对没有写入，也不能据此认定实际生产故障。原生入站、生成、发送、未知回执、确认回执分别由何处持久化、是否可供旧聊天学习查询，当前标为 **UNKNOWN**。

请负责业务的 CodeBuddy 在隔离环境核查两平台实际调用链和数据库证据：按平台、店铺、源消息 ID 与官方出站 ID 追踪，验证重放幂等、错店隔离、`SENT_UNVERIFIED` 与已确认送达区分，并保留既有真实数据库和历史记录。未经证据不得改写为成功、重复发送、清理数据库或将 AI 回复当成已审核知识。UI 分工不修改数据库、消息接收器、回复引擎或服务签名。
