# HANDOFF: 回复策略表格批量导入（OneDesk 模板 1:1）— UI 接线任务书

日期：2026-11-10。核心侧已完成并合入，`ui/` 接线待 Codex（遵守协作冻结边界）。

## 背景证据（craft-anything/REA 对 OneDesk AI V2.3.5.0 静态分析）

OneDesk 内嵌官方商家模板 `UniChatAI.Templates.ReplyStrategyImport.csv/.xlsx`
（提取件：`temp/onedesk_extract/`），七列：
`策略名称,是否启用,匹配条件,回复内容,店铺ID,商品ID,直接回复`。

关键业务规则（注释行原文）：
- 直接回复 `true` 直接发送；`false` 沿用 AI 润色逻辑（与我方引擎
  `direct_reply` / `reference_reply` 双通道一一对应，语义已 1:1）。
- 仅新增不覆盖同名策略；重复导入会新增；任何关联校验失败整批不导入。
- `#` 开头说明行不导入；旧四列模板兼容。

## 核心侧已交付（本轮，已测试）

- `core/reception_reply_strategies.py`：
  - `read_tabular_rows(path)` — 读 .csv（utf-8-sig）或 .xlsx（openpyxl，
    数字单元格转整型字符串，防长 ID 精度丢失）。
  - `parse_tabular_rules(rows)` — 纯函数整批解析：8 列模板
    （多一列 `平台`：全部/拼多多/抖音 或 all/pinduoduo/douyin）与 OneDesk
    原版 7 列 CSV 都接受；`#` 注释行/空行跳过；多店铺ID空格分隔自动拆行；
    限定商品必须填店铺；任何一行失败整批拒绝（错误信息带行号）。
  - `ReceptionReplyStrategyStore.import_tabular(path)` — 整批校验后追加，
    同名不覆盖只新增（OneDesk 语义），沿用 10000 条上限。
- `docs/templates/回复策略导入模板.xlsx` — Sheet1 策略表（8 列+3 示例行，
  默认停用）+ Sheet2 填写说明。
- `tests/test_strategy_tabular_import.py` — 13 项（含用 OneDesk 反编译
  CSV 原件回归）；策略相关 148 项全绿。

## UI 待接线（Codex）

1. 策略编辑页「导入」：文件对话框过滤器加 `*.csv;*.xlsx`；用户选了
   表格文件时走 `store.import_tabular(path)`，成功后刷新列表并提示
   「已导入 N 条（新规则保持表格中的启用状态）」；捕获
   `ReceptionReplyStrategyError` 显示其 message（已是面向商家的中文文案）。
   现有 JSON 导入入口保留不动。
2. 「下载模板」：新增菜单项「Excel 模板」，直接把
   `docs/templates/回复策略导入模板.xlsx` 复制到用户选择的位置
   （打包时注意把该文件收进资源；开发态用仓库相对路径）。
3. 禁止在 UI 层二次解析表格——解析/校验只在 core，保持整批原子语义。

## 注意

- OneDesk 的「店铺ID」是客户端本地编号，我方模板是官方店铺ID（平台真实
  ID），填写说明 Sheet 已写清。7 列旧模板里填了店铺ID但没有平台列时会整批
  拒绝并提示改用 8 列模板（不猜平台，fail-closed）。
- 表格导入不涉及 enabled 默认值变化：JSON 交换格式导入仍是 append disabled
  （既有契约），表格导入按行内「是否启用」列。
