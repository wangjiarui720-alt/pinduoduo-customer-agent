# 抖音「待回复」列表枚举 + 拼多多面板新鲜度现场核验

2026-12-04。基线 `4c1a15f`，工作树分支 `codex/pdd-receipt-recovery-20261026`。目标：修复「积压消息 + 新消息接管不主动回复」，对齐 OneDesk 的全量待回复队列。

## 一、根因（CDP 现场探测，只读）

真机 `im.jinritemai.com` 根 store `__monaGlobalStore.data.initContextData.Store.instance`：

- `conversationsInfo.conversationMap` 只装**当前 tab 已加载会话**；左侧「待回复」筛选下的会话**不在 conversationMap 里**（此前真机铁证：conversationMap size=1、待回复 5 全部漏扫）。
- 「待回复/未关闭」会话的权威来源是 `conversationsInfo` 上的 **MobX6 computed 字段**，经 `.get()` 读取：
  - `unClosedConversations`（未关闭会话）
  - `top2WaitingConversations`（top 2 等待）
  - `closedConversations`（已关闭）、`normalCurrentConversations`、`totalUnreadCount`
- computed 列表元素 = 会话 model（storedValue），字段含 `id / buyerId / closed / unreadCount / countdownTime / lastMessage`，与 conversationMap 条目同构。
- 现场（22:xx）5 家抖音店 `unClosed=0`、`conversationMap` 全为 `closed=true`——当前**无开放待回复会话**，积压为「超时关闭」的会话（平台禁止发送，`sessionSignal` 契约已正确跳过）。

## 二、修复（抖音，已落地 + 测试）

`core/reception_douyin_pending.js`：

1. 新增 `computedArray(model,key)`：经 MobX `.get()` 读 computed 字段，字段缺失/非 computed（旧页面或 MobX5 harness）时返回 `undefined`。
2. `refs()`/`same()` 纳入 `unclosed`/`waiting` 两个 computed 引用（computed 有缓存，引用稳定，纳入稳定性核验）。
3. 主循环后新增**待回复列表枚举通道**：遍历 `unclosed`+`waiting`，对「不在 conversationMap、`closed=false`、有买家尾消息」的会话产出候选，走独立 `waiting_candidates` 字段（不扰动 conversationMap 的分页/`scanned_count`/`coverage`）。历史缺失走既有 `historyReader`（`im.pullMessagesByConversationId`）。全部身份/scope/正文校验与主循环一致，fail-closed。

`ui/reception_pending.py`：

- `_RESULT` 加入 `waiting_candidates`；`_received` 校验其（≤8、同 `_REF` 形状）并合并进候选 `refs`（按 message_id 去重）。

## 三、拼多多面板（核验，无需改代码）

`core/reception_pinduoduo_native_ingress.js` 的 `scanPanel`（`/plateau/chat/unreply_conversations`）+ `scanPagePending`（Vuex `unReplyTs`）双通道已存在。现场读 ingress slot `__duoduo_pdd_native_ingress_v1__`：

- shop-0/2：`panelCheckedAt` 新鲜、`panelCandidates=0`（**确实无待回复**）。
- shop-1/3：`panel-scan-catch AbortError`（面板 fetch 被超时定时器 abort，`panelCheckedAt` 停滞 30s+）——**渲染进程停顿症状**，非代码缺陷；现有 `cec5e00` 身份探针超时重载 / `reception_fleet.py` 运行时停顿重载会自愈。

结论：PDD `coverage=null` 是渲染停顿导致面板未新鲜采样，恢复后自愈，无需改代码。

## 四、验证

- `tests/test_reception_douyin_pending.py`：52 项通过（新增 `waiting` / `waitingClosed` 两用例：待回复列表外会话产出 `waiting_candidates`、已关闭会话跳过）。
- `tests/test_reception_pending.py` 54 项、`test_reception_pending_{batch_status,coverage_label,ui_status}` 44 项、`test_reception_pending_{diagnostics,read_race,busy,submit_ownership,context_failure}` 32 项，全绿零新增红。
- Python AST / JS 语法通过。

## 五、聚焦读取停顿重载兜底（2026-12-04 补）

真机复现「有现货吗」不回复：检测/生成/发送链路通（23:17:51 已 SENT 一条），但后续会话卡在 `reception_store_focus.py::_read` 的 SDK 目标读取——`runJavaScript` 回调不返回 → `[focus] deadline phase=READ result=PENDING`（`SDK_TARGET_READ` + `invoked=False` 是 douyin SDK 模式的正常标记，非错误）。渲染进程停顿是根因（CDP 探测 5 店 3 分 22 秒、pending scan 回调 12 秒）。

既有 `_tick_runtime_stalls` 只覆盖 `PAGE_LOAD_FAILED`/`RECEIVE_RESULT_UNVERIFIED`/`POLL_CALLBACK_TIMEOUT`，且 `dispatch_pending=True` 守卫会跳过正在聚焦的店——聚焦停顿未被覆盖。修复（`ui/reception_fleet.py`）：

1. 新增 `_focus_read_stalled(sid)`：`store_focus.metadata(sid)` 的 `last_read_result=="PENDING"` 且 `last_failure.reason∈{DEADLINE_EXPIRED,REQUEST_EXPIRED}` 即判聚焦读取停顿。
2. `_tick_runtime_stalls` 增加 `FOCUS_READ_STALLED` cause，并对该 cause **放行 `dispatch_pending` 守卫**（READ 阶段无发送副作用，可安全 reload）。

测试：`RuntimeStallReloadTests` 9 项（新增 `test_focus_read_stall_reloads_even_with_dispatch_pending` / `test_focus_recovered_does_not_reload`）、`test_reception_fleet_startup_retry` 28 项、`test_reception_fleet_reconnect` 32 项全绿。**Python 改动需重启应用生效**（应用无干净热重启，唯一干净重启=重启电脑+`start_all.bat`）。

## 六、遗留

- 实机验证需真实新消息触发：买家发消息 → `unClosedConversations` 出现开放会话 → 扫描器经 `waiting_candidates` 产出候选 → AI 回复。
- 「切标签页」兜底路径（用户确认的第二种方式）未实现——无侵入读 store 已能拿到待回复列表，切 tab 仅在无侵入读取不到时才需要；如真机发现 `unClosedConversations` 未水合，再补 Vuex `currentTab` 切换。
- 已关闭的积压会话（`closed=true`）平台禁止发送，属平台约束，非代码缺陷；`stuck` 通道已记录供人工复核。
