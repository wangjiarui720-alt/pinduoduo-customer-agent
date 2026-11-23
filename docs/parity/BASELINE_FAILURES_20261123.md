# 环境级既有失败基线（串行实测，2026-11-23）

工具：`temp/_rerun_known.py`（逐文件 + 150s 超时，串行无干扰）。

## 已清零（本轮）

| 文件 | 结果 |
|---|---|
| test_reception_dom | **48/48 全绿**（43 项 born-red 清零，`e02d22a`：MST 读取走 MobX 内部链 + values_ Map 语义 + 禁 getter/初始快照回退） |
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
- 下一批次工作面：born-red 规格套件逐套实现/改写（~24 项断言）、pilot/CDP 族环境注入隔离（~18 项）、
  login_navigation_truth 22 项、titlebar HANG 排查。
