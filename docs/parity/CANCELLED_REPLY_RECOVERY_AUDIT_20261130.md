# 取消回复后的恢复：只读定位

状态：仅审计，未修改核心、去重或实际业务记录。

正式宿主 46696 恢复期间出现候选 PREPARED 后因 paused 取消，随后有 duplicate_message。不能据此直接认定重复消息保护有错，也不能把 PREPARED/CANCELLED 当送达。

只读账本投影在本次启动时间之后找到两条 CANCELLED：均无 owner、无发送 guard，origin 为 OWNED_PRE_SEND、无 local retry。未导出消息、账号或任务 key，证据 `temp/new-generation-ledger-readonly-20261130.json`。该分类不证明任意旧记录都从未发送，也未直接将两条记录绑定到某个 UI 显示行。

源码链路：

- `ReceptionAutoReply.prepare` 及 `reserve_send` 的 paused 分支取消未预留的任务。
- `_Ledger.transition_owned(... release=True)` 可记录 OWNED_PRE_SEND。
- `claim_owned` 对抖音官方 pending 的 CANCELLED，不会因该 origin 自动允许重试；OWNED_NOT_SENT 与已有有界 local retry 是另外的契约。
- 既有 `test_user_or_policy_cancellation_does_not_create_permit` 明确保护用户/策略取消：不得自动生成重试许可。

因此直接放宽全部 CANCELLED、把其改成 BASELINE、清 owner/去重、调用通用 update 或给所有 paused 创建许可均不可取。继续定位时必须先区分用户暂停、策略撤销与已证明的临时来源故障，并保留实际发送预留/未知结果的保护；只能复用有界新票据、同店/同买家/同会话及当前未回复证明。未建立该区别前不修改成熟核心，也不补发历史记录。

当前已先修复来源监听期限冲突，减少进入这条取消路径。真正的新出站、剩余旧任务和完整全店自动回复仍未验收。
