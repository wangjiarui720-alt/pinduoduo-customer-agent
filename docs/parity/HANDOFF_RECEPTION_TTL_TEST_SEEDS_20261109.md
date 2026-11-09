# HANDOFF：接待异步套件批量失败 — TTL 结算使 updated_at 成为承重字段（2026-11-09）

## 结论（一句话）
`d88b06f`（SENT_UNVERIFIED 超时自动结算，11-07 15:11）让 `reception_messages.updated_at`
首次成为承重字段；15 个测试文件里 28 处 `INSERT INTO reception_messages VALUES (?,?,1)`
用哨兵时间戳（1 / 1.0 / 100.0 / 10.0）播种，在墙钟口径下全部是"远古行"，被构造时/读取时
TTL 结算误清，导致 11 个接待异步套件自 d88b06f 起批量失败。**这不是 d88b06f 的生产逻辑
错误（生产路径用真实墙钟写 updated_at，行为正确），是测试种子与新语义未对齐。**

## 失败清单（全量回归 536 模块中 19 个失败；其中 11 个属本集群）
- douyin_pilot_core / experimental_retry / multi_customer / pdd_pending_integration /
  pdd_receipt_cut / pdd_receipt_reconcile / pdd_recovery / pdd_send_phases / registry_read_paths
- settings_shell_integration、shop_setup_stale_dialog（同窗口内失败，归因待确认）
- 另有 3 个已定性：hold_reconciliation=负载抖动（隔离 18/18 OK）；
  knowledge_case_identity=遗留间歇原生崩溃（0xC0000409，与本集群无关，见下）；
  readonly_diagnostics=缺 node 环境。
- business_hours_scope / titlebar_local_profile：`a6447a7` 改产品文案/字段未跟上测试
  （在 a6447a7^ 通过、HEAD 失败）；setting_section_navigation 在 a6447a7^ 亦失败（更早）。

## 二分证据（worktree 实测）
| 提交 | douyin_pilot_core | 说明 |
|---|---|---|
| 585078b（11-04，测试最后修改点） | PASS | |
| 2743ff6 = d88b06f^ | PASS | |
| **d88b06f** | **FAIL** | 引入点 |
| a81ef58^ / 8fa5aa2^ / 0ae4d43 / a6447a7^ / HEAD | FAIL | 持续 |

## 失败机理（已实测验证）
1. `_Ledger.settle_stale_unverified`（core/reception_auto_reply.py:702）用
   `time.time()` 做 cutoff——与 ledger 全部写入路径（:330/:507 等）同口径，生产正确。
2. ReceptionAutoReply 构造时（:820）与 store_guarded 读取路径（:1145）都会触发结算。
3. 测试播种 `updated_at=1` → 构造即被结算为 CANCELLED + 删守卫行 →
   `test_pilot_is_revoked_on_pause_and_new_core_starts_disabled:235` 断言守卫仍在 → FAIL。
4. 其余 14/15 用例在哨兵种子下"碰巧"通过（结算把种子行清掉反而满足了部分断言）——
   即套件内部的期望在新语义下**自相矛盾**。

## 修复尝试记录（重要：勿重复）
把 `add_legacy` 种子改为 `time.time()` 后：原失败修复，但 4 个用例换姿势失败
（`reserve_send` 得 `prepared_reply_not_active`，prepare 内部对 job 行
ADVANCE→CANCELLED expected=GENERATING，且每次 9.5s ≈ 3×3s JEV wait_for 超时）。
追踪发现：freshness/quota/business_hours 三道门禁均未触发，取消来源未定位。
**已回滚**，套件恢复 HEAD 状态（1/15 失败而非 5/15）。

## 修复方向建议（需设计裁决，属 d88b06f/a81ef58 作者领地）
1. 逐用例裁决种子行语义：代表"上一进程新鲜死亡"的行 → 播种 `time.time()`；
   代表"远古遗留"的行 → 保留哨兵并显式断言被结算。
2. 4 个换姿势失败的用例需要先定位 prepare 内 CANCELLED 的真正来源
   （建议在 `_Ledger.transition_owned` 打 key/status/expected/调用栈），
   不排除 fresh 守卫 + pilot enable 路径存在真实缺陷。
3. `a81ef58` 的 store_guarded 读取路径结算（:1145）与构造时结算叠加，
   测试断言需明确"哪一次读取负责解除守卫"。

## 附：knowledge_case_identity 原生崩溃（独立问题）
`test_debounced_search_reorders_rows_while_edit_is_open` 间歇 0xC0000409（fail-fast，
faulthandler 静默）。HEAD 与 585078b 时代均复现（HEAD ~2/6，585078b ~2/12）。
疑似 `_refresh_cs_table` 重建 setCellWidget 时删除正在发信号的按钮（竞态）。
定位脚本：temp/_kc_step.py、temp/_kc_trace.py（追踪包装下反而不崩）。
