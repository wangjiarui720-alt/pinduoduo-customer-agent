# HANDOFF: 回复策略表格批量导入（OneDesk 模板 1:1）— 已完成（UI 已接线）

日期：2026-11-10。核心侧与本文件所述 UI 接线均已完成，留档供后续维护者理解契约。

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

## UI 接线（已完成，实现要点存档）

1. 策略编辑页「导入」：文件对话框接受 `*.json *.csv *.xlsx`；按后缀分流
   `import_tabular` / `import_rules`，未知后缀显式拒绝；成功文案区分两条
   通道（JSON=全部停用、表格=按表格启用状态）。
2. 新增「Excel模板」按钮：调 core 的 `write_template_xlsx(target)`（独占
   创建、绝不覆盖、失败语义与 JSON 模板一致：已存在拒绝/写入待核验闩锁），
   **不在 UI 生成模板内容**——模板内容单一事实源在 core
   （`TABULAR_TEMPLATE_EXAMPLES`/`TEMPLATE_NOTES`）。
3. 表格解析/校验只在 core，UI 零二次解析，整批原子语义保持。
4. 工具栏 500px 预算契约（test_strategy_toolbar_responsive）：按钮文案
   收紧为 新增规则/模板/Excel模板/导入/导出/刷新（完整语义在 tooltip）。

## 注意

- OneDesk 的「店铺ID」是客户端本地编号，我方模板是官方店铺ID（平台真实
  ID），填写说明 Sheet 已写清。7 列旧模板里填了店铺ID但没有平台列时会整批
  拒绝并提示改用 8 列模板（不猜平台，fail-closed）。
- 表格导入不涉及 enabled 默认值变化：JSON 交换格式导入仍是 append disabled
  （既有契约），表格导入按行内「是否启用」列。
