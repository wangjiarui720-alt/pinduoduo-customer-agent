# P0：拼多多待回复被来源提示挡住

2026-10-26；关联矩阵 P-002。**23:40 已完成本页原面料问题的真实回复；非全部平台/全部消息验收。**

## 现场证据与影响

用户截图中的买家“香**拉”询问“这件衣服是什么面料的？”，仍在平台待回复组。先前新问候的真实送达不能证明这条积压已处理。

只读官方历史显示：真实问题后新增 type=41、template_name=user_source、no_unreply_hint=1、is_aut=0 的“当前用户来自商品详情页”提示。它来自相同买家、相同店铺。原接入器 historyTailMatches 拒绝任何比问题 ID 更新的记录，因此永远不发出该候选。

证据：`temp/pdd-fabric-pending-history-20261026.json`（含客户数据，仅本地）；`temp/pdd-pending-visible-20261026.json`；用户截图。参考 OneDesk 在相同输入下的真实运行结果仍为 UNKNOWN，没有把推测当作参考行为。

## 本轮最小修改

1. `core/reception_pinduoduo_native_ingress.js`：官方历史尾部验证仅豁免具有上述完整字段的来源提示；提示本身仍验证店铺/买家作用域和 ID 唯一性。更新的真实买家文字、客服回复、未知/可回复卡片继续阻断过期候选。
2. `ui/reception_store_source.py`：PDD 请求使用已有的自有页面活动保持器，回调、超时或退休时释放。未显示/切换窗口、未改变其他平台、未延长超时。隔离真实 Chromium 隐藏页前置检查曾复现 REQUEST_FAILED；修改后通过前置检查、启动、轮询、停止及隐藏状态恢复。
3. 新增来源提示正反例和请求资源释放测试。没有修改 JEV、模型、发送授权、身份校验或账本状态。

保护：分支 `codex/pdd-receipt-recovery-20261026`，HEAD `7f49fcdeb8d283e65fb20619b512e1e227c78f21`；保留原脏工作区。代码及数据库备份在 `temp/pending-reply-backup-20261026-221831/`，早期完整源码基线在 `evidence/source-baseline-20261026.zip`。未删除账号、登录状态、数据库或日志。

## 验证结果与仍然存在的阻断

| 层次 | 结果 |
|---|---|
| 接入修复前回归 | 新增正例失败：预期发出一次候选，实际零次 |
| 局部隔离验证 | 67 项通过；另 1 项活动保持释放测试通过 |
| 相关回归 | 27 模块、433 项通过，0 失败、0 错误、0 跳过；`evidence/pending-regression.json` / `.log` |
| 现场入队 | 22:20:05 原面料问题进入 QUEUED → FOCUS → HANDOFF，开始 GENERATING |
| 实际发送 | 未完成。22:20:07 来源被 STOP_REQUESTED；随后 HANDOFF_UNVERIFIED → NOT_SENT，消息账本前缀 aca27ecedd32 为 CANCELLED。没有发送成功证据，未重置去重记录 |
| 后续只读页面 | 同一会话 lastMessage 已变为来源提示，messageList 中仍有原面料问题；`temp/pdd-pending-after-restart.json` |
| 正常客户端恢复 | PID 47272；三店身份重新通过核验。PDD RUNNING；两抖音店在启动等候期间超时后 OFF，尚不能报告全店运行 |

**第二处已确认的代码覆盖缺口**：接入器 buyerEvent/nodeMid/officialTailReady 和 `core/reception_pinduoduo_snapshot.js` 都直接依赖 lastMessage 为文字。来源提示成为 lastMessage 后，即使历史中真实问题仍未回答，候选与快照都会拒绝。仅豁免官方历史中的来源提示不足以闭环。

**尚未确认的因果边界**：旧进程没有记录 22:20:07 最初调用暂停的原因，不能把该次 CANCELLED 的唯一触发因素断言为来源提示。新入口 `evidence/run_pending_reception_audit.py` 沿用正常启动、原发送器和数据库，仅在 `pending-lifecycle.jsonl` 记录不含正文的控制状态、暂停原因及调用位置，以补足证据。

## 下一项修复及验收标准

- 统一接入、选客快照和发送前检查对已证实非回复来源提示的处理；用同会话完整尾部与新鲜官方历史定位最后一条真正可回复问题，不能简单删除所有卡片。
- 检查 CANCELLED 的形成及恢复语义，只能恢复已证明未产生发送副作用、且仍为官方待回复的任务；不得清空账本或重放 SENT / SENT_UNVERIFIED。
- 用截图中的已有面料问题验收，不再用新问候替代：精确源消息 → AI 候选 → 唯一平台出站 → 官方历史确认 → 平台待回复状态更新。
- 覆盖人工先答、新买家消息、其他店铺/客户、未知卡片、隐藏页面、重启，均不得错发或重复。
- 两抖音店重新接待后，分别统计真实待回复的处置。READY、零候选、433 项测试均不等于业务完成。


## 2026-10-26 23:48 更新：原待回复问题已真实送达

本节取代上面的历史“尚未验收”状态，但保留原始故障经过。

### 已定位并修复

- 接入和快照均直接要求 `lastMessage` 为文字；平台来源提示成为尾记录时，真实问题无法入队或无法通过发送前复核。两个模块现使用同一严格语义：只跳过已证实的非回复来源提示，要求同店同买家、完整已加载尾部、唯一递增 ID，并以新鲜官方历史再次复核。未知卡片、新问题或新客服答复不会被略过。
- 原问题曾在无发送副作用时取消，账本 `CANCELLED` 永久挡住后续接待。现仅允许通过新鲜官方历史、原选客票据及完整当前快照验证的 PDD target 路径原子重领；`SENT_UNVERIFIED`、`SENT`、历史 `BASELINE` 不重放。没有清空或手工重置真实账本。
- 修改文件：`core/reception_pinduoduo_native_ingress.js`、`core/reception_pinduoduo_snapshot.js`、`core/reception_auto_reply.py`。保留原 AI、JVE 建议模式、发送器及平台确认链。
- 修改前备份：`temp/pdd-tail-fix-20261026-233130/`，含源码和启动前一致性 SQLite 备份。账号与会话保留。

### 证据分层

| 层次 | 本次结果 |
|---|---|
| 定向测试 | 102 项通过 |
| 相关模块回归 | 458 项通过，0 失败/错误/跳过；测试未发送平台消息 |
| 正式运行 | 正常关闭旧 PID 47272，使用原集成宿主启动 PID 4620；只恢复 PDD，抖音保留暂停 |
| 原问题 | `aca27ecedd32…`，正文“这件衣服是什么面料的？”；没有要求买家再发测试消息 |
| AI 实际回复 | “您看的是哪款衬衫或T恤？发我商品名，我帮您查面料。” |
| 发送与确认 | 23:39:57 提交，23:40:01 平台确认；账本 SENT，回执 SETTLED_SENT；该源仅 1 条回执 |
| 独立只读复核 | 新鲜官方历史 `CONFIRMED / RECEIPT_OFFICIAL_ANSWER_PRESENT`；店铺、客服、客户、源问题与候选全文核对通过；出站 ID 摘要 `8ce79478be4a8812` |
| 平台状态更新 | 当前同买家 lastMessage 为 mall_cs，正文与 AI 回复一致；unReplyTs 为空、unRead=0。平台本地 Vuex ID 与官方出站 ID 不同，送达判据采用官方历史，不拿本地 ID 强行证明 |
| 持续状态 | 复核时 PDD RUNNING、无在途任务、最后结果 SENT；不是后台长时稳定性验收 |

证据：`evidence/pdd-tail-regression.json` / `.log`、`evidence/pdd-fabric-delivery-confirmed.json`、`evidence/pending-lifecycle.jsonl`。独立复核脚本 `evidence/p0_verify_fabric_delivery.py` 为只读，0 发送、0 账本写入。

### 未完成事项

1. 商品上下文仍不足：页面已有商品卡片，AI 却再次询问商品名；当前仅证明回复送达，不能证明已读懂卡片或正确回答面料。继续按 P-005 处理商品事实接入，未知面料不能编造。
2. 两家抖音店本轮暂停；姿兰来源连接异常、馨之蔓旧未知发送尚未闭环，不能宣布多店全通。
3. 未测试所有图片/订单/未知卡片、断网重连和长时后台稳定性；OneDesk 同场景实际行为仍 UNKNOWN。
