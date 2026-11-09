# HANDOFF：接待异步套件批量失败 — TTL 结算使 updated_at 成为承重字段（2026-11-09）

> **⚠️ 2026-11-09 深夜更新：初版结论已被后续深挖大幅修正，先读文末「第二版结论」。**
> 初版保留作调查过程记录。

## 结论（一句话）【初版，部分过时】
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

---

# 第二版结论（2026-11-09 深夜，深挖+修复完成）

初版把 11 个套件归为一个集群是错的——实际是**三股独立原因叠加**，全部实锤：

## A. 会员配额门禁的网络 fail-closed（影响最大、最隐蔽）
- 现象：prepare 在生成前 CANCELLED（quota_exhausted），测试耗时 ~9.5s（=quota 刷新网络超时），
  且逐轮漂移（网络好时过、差时挂）——这正是"跨提交稳定失败/隔离复跑时好时坏"的真因。
- 实锤：HEAD 上用真实凭据探测 `can_generate()=False`；`pdd-appeal.com` TLS 三连挂
  （同时段 baidu 200 / api.deepseek.com 401 可达）→ 会员服务端线路故障。
- 机制：已登录机器（runtime/membership_credentials.json 存在）+ 服务端刷新失败 +
  无内存快照 → fail-closed → `_quota_block_reason()="quota_exhausted"`（core/reception_auto_reply.py:1542）。
- 修复：11 个套件统一追加模块级 setUpModule，patch `_quota_block_reason` 与
  `_business_hours_block_reason` 为放行（先例：test_native_auto_reply，第 83 轮）。
  合成状态机套件必须与真实凭据/网络/真实 config 解耦。

## B. TTL 哨兵种子（初版结论，仅 douyin_pilot_core 真正踩中）
- `add_legacy` 哨兵 updated_at=1 被构造时结算清掉 → 守卫消失断言失败。
- 修复：种子改 `time.time()`（语义="上一进程刚死留下的守卫"）+ A 的门禁隔离。
  之前"换姿势失败 4 用例"其实就是 A（配额门禁），种子方案本身是对的。
- **douyin_pilot_core 15/15 全绿。** 其余 28 处哨兵撒点在天生红套件里，随 C 一起处理。

## C. 天生红的规格套件（从未通过，非回归）
对 585078b（协作基线）逐套件对齐失败集：以下 7 个套件的失败集与基线**逐字节一致**
（出生即红，是 TDD 规格等待原型实现，文件头自述"experiment MUST NOT be wired into the app"）：
- experimental_retry（3）、multi_customer（2）、pdd_pending_integration（12）、
  pdd_receipt_cut（2）、pdd_recovery（8）、pdd_send_phases（10）、registry_read_paths（1）
- 注意：a6447a7 提交信息声称"536 全量通过"为不实（这 7 个套件基线就是红的）。
  这些套件不在 run_regression 的 CORE 集，所以平时定向回归看不到。

## D. 真回归（已全部修复，4 套件 0 失败）
| 套件 | 引入点 | 修复 |
|---|---|---|
| douyin_pilot_core | d88b06f（TTL 种子） | 种子 time.time() |
| settings_shell_integration | 9d6231a（会员面板挂载，我的提交） | 分区 index 与 shell 按钮断言改动态长度 |
| shop_setup_stale_dialog | 7999833（不确定写入 fail-closed 文案） | 断言对齐新契约（操作结果未确认+草稿保留） |
| pdd_receipt_reconcile | 基线 1 失败 → HEAD 已自愈 | 无需处理 |
| setting_business_hours_scope / titlebar_local_profile / setting_section_navigation | a6447a7 / 9d6231a / 会员面板 | 文案/enforce 字段/分区数断言对齐（另见本轮提交） |
| membership_panel.py worker | 后台刷新与窗口销毁竞态 | emit 包 try/except RuntimeError |

## E. 生产告警（与测试无关，需人工）
- **pdd-appeal.com（会员服务端）TLS 不可达**：已登录客户端快照宽限耗尽后，
  全部接待生成会被 CANCELLED（quota_exhausted）= 自动回复停摆。21:22 实测车队 0/6 RUNNING。
- 处置：检查腾讯云服务器 nginx/vutide-members systemd/CDN 配置；本地代理对该域名的分流也值得看
  （fake-IP 段 198.18.x）。应急开关：客户端 VUTIDE_MEMBERSHIP_ENFORCE=0 仅跳过登录页，
  不解除已登录态的 fail-closed 判定——恢复服务端才是正解。
