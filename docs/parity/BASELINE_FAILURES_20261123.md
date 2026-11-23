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

## 剩余基线（8 FAIL + 1 HANG，shop_name_ready 根因修复后实测）

| 文件 | 规模 | 初判 |
|---|---|---|
| test_reception_pdd_recovery | 8F+2E | born-red 规格套件 |
| test_reception_pdd_receipt_cut | 1F+1E | born-red |
| test_reception_multi_customer | 2F | A-B-A fresh target 规格 |
| test_native_auto_reply | 1E | fake async request 残留 |
| test_pilot_qt_cdp_integration | 11F | CDP 集成 |
| test_login_navigation_truth | 4F | 登录导航真值（22F+2E→4F） |
| test_native_recovery_blocker_precedence | 5F | blocker id 显示规格 |
| test_pdd_detail_unverified | 2F | 摘要管线镜像规格 |
| test_titlebar_compact_fit | HANG 150s | 串行挂起（需单独排查） |

## 根因修复记录

- **`shop_name_ready` 信号缺失防御**（本轮最大杠杆）：`open_session` 无防御访问
  `browser.shop_name_ready`，夹具 FakeBrowser 无该信号 → AttributeError → 整次切店
  回滚 → 大批 born-red UI 规格连锁失败（pdd_detail 摘要/blocker 显示/导航真值/pilot 族）。
  修复后：pilot_once_ui/factory、douyin_avatar_probe 转绿，login_navigation 22F+2E→4F，
  native_auto_reply 5F→1E，pdd_detail 3F→2F，全局 ~64→~36。

## 口径说明

- **offscreen Qt 测试必须严格串行**（2026-11-23 重要更正）：任何并发 unittest 进程
  （并行 runner、后台串行批、手工验证）都会造成污染——KeyError/断言虚高（此前误判
  为「born-red 群 +21 项」的 5 套件 47 项在纯净环境下 **F=0 E=0 全绿**）。
  基线与验证一律：无任何其他 python 测试进程时串行逐文件。
- 清零标准：串行逐文件全绿（含 HANG 排查）。
- 下一批次工作面：剩余文件（recovery 8F+2E、multi_customer 2F、native_auto_reply 5F、
  pilot 族 18F、login_navigation_truth 22F、pdd_detail_unverified 3F、
  blocker_precedence 4F）+ titlebar HANG 排查。
