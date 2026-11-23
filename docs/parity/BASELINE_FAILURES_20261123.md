# 环境级既有失败基线（串行实测，2026-11-23）

工具：`temp/_rerun_known.py`（逐文件 + 150s 超时，串行无干扰）。

## 已清零（本轮）

| 文件 | 结果 |
|---|---|
| test_reception_dom | **48/48 全绿**（43 项 born-red 清零，`e02d22a`：MST 读取走 MobX 内部链 + values_ Map 语义 + 禁 getter/初始快照回退） |
| test_reception_registry_read_paths | **6/6 全绿**（签名命中仍逐会话重新校验，等价拼写每次读取重新解析） |
| test_reception_experimental_retry | **10/10 全绿**（崩溃恢复降级纳入实验表 + 降级行补写 unsent origin） |
| test_reception_pdd_pending_integration | OK（串行本就通过，并行口径误报） |
| test_reception_pdd_send_phases | OK（同上） |
| test_reception_fleet | OK（同上） |

## 剩余基线（13 FAIL + 1 HANG，串行实测）

| 文件 | 规模 | 初判 |
|---|---|---|
| test_reception_pdd_recovery | 8F+2E | born-red 规格套件 |
| test_reception_pdd_receipt_cut | 1F+1E | born-red |
| test_reception_registry_read_paths | 1F | born-red |
| test_reception_experimental_retry | 3F | born-red |
| test_reception_multi_customer | 2F | born-red |
| test_native_auto_reply | 5F | 环境依赖注入 |
| test_pilot_qt_cdp_integration | 11F | CDP 集成 |
| test_pilot_once_ui | 3F | pilot UI |
| test_pilot_once_factory | 2F | pilot factory |
| test_douyin_avatar_probe_integration | 2F | CDP 集成 |
| test_login_navigation_truth | 22F+2E | 登录导航真值 |
| test_native_recovery_blocker_precedence | 4F | born-red |
| test_pdd_detail_unverified | 3F | born-red |
| test_titlebar_compact_fit | HANG 150s | 串行挂起（此前为 754!=400 断言，需单独排查） |

## 口径说明

- 并行 runner（6 workers）下 Qt/offscreen 测试互相干扰，失败数虚高（80+），**不可作基线口径**；
  基线一律以串行逐文件为准。
- 清零标准：串行逐文件全绿（含 HANG 排查）。
- **born-red 规格群实测延伸**（2026-11-23 第二轮）：出生即红的规格不止上述 13 文件——
  `test_reception_pending_ledger`/`test_reception_receipts`/`test_reception_guarded_retry_ledger`/
  `test_reception_pdd_cancelled_retry`/`test_reception_pdd_receipt_reconcile` 合计另有 ~21 项
  born-red 规格（KeyError/断言族，原仓库同款失败实证非 lite 引入）。完整清零需逐套实现。
- 下一批次工作面：①上述 21 项 born-red（receipt cut/合并凭证/cohort 语义）；②剩余 11 文件
  （recovery 8F+2E、multi_customer 2F、native_auto_reply 5F、pilot 族 18F、
  login_navigation_truth 22F、pdd_detail_unverified 3F、blocker_precedence 4F）；③titlebar HANG。
