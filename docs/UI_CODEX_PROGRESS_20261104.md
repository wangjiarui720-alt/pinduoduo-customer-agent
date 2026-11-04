# Codex UI 对齐交接 — 2026-11-04

## 分工与基线

- 交接依据：`docs/HANDOFF_UI_CODEX.md`。
- 接手时工作区干净，HEAD `02f4df4`；保留基线引用 `codex/ui-onedesk-baseline-20261104`。
- CodeBuddy CN 继续负责业务与服务层；Codex 本轮仅改知识库呈现与主窗口导航。
- 本轮未修改 `core/`、`database/`、模型 API、自动回复、JEV 或生产账号资料。共享工作区内内容侧有独立提交；不要用整体回滚恢复 UI。

## 本轮实现

- `ui/knowledge_visual.py`：独立页面样式，使用已有 OneDesk 颜色契约，字号采用逻辑像素；覆盖 Fluent 主按钮自身样式，避免回退到青色。
- `ui/Knowledge_ui.py`：保留四页签，增加页面标题，标签靠左且可收缩；数量提示独立一行，避免挤压搜索框。
- `ui/main_ui.py`：延时启动跳转仅在加载页仍为当前页时执行，避免用户进入配置页后被抢回接待页。

## 受保护契约

DI 获取 KnowledgeService；产品知识/案例库/场景知识库/通用规则四页签；300ms 单次搜索防抖；标题与内容大小写不敏感过滤；500 行上限和真实总数；UserRole 保存案例 ID；编辑/停用或启用/删除原有信号；删除确认；通用规则 shop_id=0 且不随切店刷新；切店重置标签。原有处理方法与签名保持不变。

## 验证与证据

- 隔离 offscreen 冒烟：`temp/codex_ui_smoke.py`、`temp/codex-ui-smoke.log`。仅 mock 服务，验证四页签、500 行/501 总数、同标题不同 ID、300ms、防抖触发、空搜索、共享规则不随切店刷新及标签重置。
- 真实 Qt 控件隔离截图：`temp/knowledge-ui-680.png`、`temp/knowledge-ui-1100.png`。数据为演示数据；offscreen 显式加载本机雅黑字体，不证明字体已与 OneDesk 完全一致。
- 首次回归 262 用例，导航模块 1 项失败：`test_more_menu_excludes_obsolete_login_and_shop_pages`，已据此修复延时导航。
- 交付自检首次结果：10 项，FAIL 0、WARN 2。警告为 250 条商品知识空壳、2 条案例未过学习门禁；不在 UI 范围，留内容侧核实，未清理数据。

## 尚未验收

### 最终回归状态

`python -X utf8 scripts/run_regression.py --changed ui.Knowledge_ui,ui.knowledge_visual,ui.main_ui`：20 模块、287 用例，18 模块通过、2 模块失败。导航模块复跑通过，隔离冒烟通过；交付自检复跑仍为 FAIL 0 / WARN 2。不是全绿交付。

- `test_reception_mode_isolation`：AST 测试只在 `lazy_load_views` 内寻找 AutoReplyUI；交接基线 `02f4df4` 与当前代码均已把初始化放在 `_load_views`。保持原生接待与 legacy sender 的隔离不变，留待测试负责人更新测试定位并保留断言。
- `test_shutdown_safety`：测试传入的 SimpleNamespace 没有 `_startup_timer`，而现有 closeEvent 会停止该定时器。本轮未改 closeEvent，未以删除停机保护来迎合测试。
- 不改这两项测试或服务，避免与 CodeBuddy 并发修改范围交叉。全部绿灯前不能标记完成交付。

本轮不是全软件 1:1 完成：主框架、全部配置页、弹窗及不同 DPI 下的 OneDesk 双向截图仍待逐页核验。知识库四页签是项目保留契约，不冒称参考软件具有同样四页签。没有重启或开启正式接待，没有真实发送验收。
