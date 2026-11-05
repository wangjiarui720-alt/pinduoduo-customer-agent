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

### 第一轮回归状态（已由下方第二轮结果取代）

`python -X utf8 scripts/run_regression.py --changed ui.Knowledge_ui,ui.knowledge_visual,ui.main_ui`：20 模块、287 用例，18 模块通过、2 模块失败。导航模块复跑通过，隔离冒烟通过；交付自检复跑仍为 FAIL 0 / WARN 2。不是全绿交付。

- `test_reception_mode_isolation`：AST 测试只在 `lazy_load_views` 内寻找 AutoReplyUI；交接基线 `02f4df4` 与当前代码均已把初始化放在 `_load_views`。保持原生接待与 legacy sender 的隔离不变，留待测试负责人更新测试定位并保留断言。
- `test_shutdown_safety`：测试传入的 SimpleNamespace 没有 `_startup_timer`，而现有 closeEvent 会停止该定时器。本轮未改 closeEvent，未以删除停机保护来迎合测试。
- 不改这两项测试或服务，避免与 CodeBuddy 并发修改范围交叉。全部绿灯前不能标记完成交付。

本轮不是全软件 1:1 完成：主框架、全部配置页、弹窗及不同 DPI 下的 OneDesk 双向截图仍待逐页核验。知识库四页签是项目保留契约，不冒称参考软件具有同样四页签。没有重启或开启正式接待，没有真实发送验收。

## 第二轮：配置导航与紧凑窗口交付增量

- 恢复 OneDesk 配置页 200px 导航，接待页隐藏导航释放聊天宽度；共用店铺栏不重建。
- 顶栏按钮使用 14px 字号，减少间距；不改窗口尺寸与任何接待开关。
- 店铺 AI 配置表单改为可滚动内容，店铺选择与工具分行、操作按钮分行，文本编辑器保留可用高度。960×600 下可通过滚动访问内容，草稿不丢失；极窄配置区域保留水平滚动。
- 修复旧测试夹具与当前架构不一致：检查 `_load_views` 中的 legacy 初始化且确认调用路径；关闭测试补齐启动定时器并验证任务停止发生在接受关闭之前。没有删除或跳过测试，没有降低禁用旧自动发送器的断言。
- 导航断言按参照调整为配置页可见、接待页隐藏，保留文本宽度、图标、窗口尺寸、关闭延迟等断言；增加延时启动不得抢走已选配置页的回归。

### 已验证结果

- `scripts/run_regression.py --changed ui.Knowledge_ui,ui.knowledge_visual,ui.main_ui,ui.reception_shop_settings`：22 模块、316 用例、失败 0。
- 随后补充的 `test_compact_form_can_scroll_without_saving_or_losing_draft` 单独通过（1 项），没有再改生产代码。
- `scripts/verify_delivery.py`：10 项、FAIL 0、WARN 1（250 条商品知识空壳，内容侧待处理）。同期内容侧已处理案例警告；不是 UI 修改成果。
- `scripts/preview_integrated_workbench.py` 完整退出码 0，平台操作 0；覆盖主框架、店铺管理、策略页、AI配置、六步向导、复制弹窗。预览含合成平台页面，不能当作真实业务验收。
- `temp/codex_settings_compact.py` 通过：960×600 窗口、480×525 配置页可滚动，未保存草稿保留，无模型或平台调用。截图 `temp/onedesk-rea/settings-compact-scroll.png`。

### 可交接与未完成范围

本次增量可以交给 CodeBuddy 合并/运行验证；没有修改服务层与模型 API。仍未完成所有 OneDesk 页面、弹窗及字体/DPI 的逐像素双向比较，因此不标记“全软件 1:1 可交付”。后续按模块继续对照真实参考界面，禁止把本地回归通过当作生产自动回复送达。

## 第三轮：知识库编辑弹窗

- 接手时主窗口、店铺管理及相关测试已有协作方未提交修改，本轮避开这些文件，仅修改 `ui/Knowledge_ui.py`、`ui/knowledge_visual.py` 并增加独立弹窗测试。
- 产品知识、案例、通用规则、场景知识四种编辑弹窗统一为已有参照色、14px 字号、4px 输入边框及明确的保存/取消按钮；未选复选框增加边界，选中状态使用主色。
- 案例标签由八项单行改成四列两行，560×500 下操作区可见。
- 案例编辑从 `setText` 改为 `setPlainText`，防止带 HTML 标记的知识原文在编辑时被解析丢失。编辑器禁用富文本粘贴；获取数据、服务签名、保存信号及启停/删除逻辑不变。
- 来源：`resources/onedesk_ref/images_guide_current_detail.png` 与已有颜色契约；四种本地编辑器并非参考软件的已证实一一对应弹窗，记录为视觉统一增量，不标记像素级一致。

### 验证

- `run_regression.py --changed ui.Knowledge_ui,ui.knowledge_visual`：17 模块、268 用例、失败 0。
- `tests.test_knowledge_dialog_visual`：3 项通过，覆盖原文/标签/停用状态保留、紧凑布局、四种编辑器保存与取消语义；样式复核调整后再次通过。
- `verify_delivery.py`：10 项，FAIL 0 / WARN 1；商品知识空壳由内容侧处理。
- `temp/codex_dialog_preview.py`：生成 8 张隔离截图，位于 `temp/codex-knowledge-dialogs/`。正常/紧凑窗口使用演示数据，不连接服务、不保存业务数据、不发送消息。
- 全软件逐页对齐与真实生产验收仍未完成，不以本轮回归代替。

## 第四轮：知识库表格空态与编辑入口

- 四页签的表格增加具体空态提示，依据现有 model 的行数自动显示/隐藏，无新增服务查询，不覆盖有数据的表格。
- 禁止表格单元格直接修改，避免用户误以为临时文字已保存；双击编辑与原有操作按钮保留。服务写入依然只走原有弹窗保存流程。
- 设置最小列宽 80px，小窗口下保留横向滚动，避免内容列挤成不可读的窄条。
- 根据 CodeBuddy 更新后的交接契约，通用规则列表和编辑弹窗说明支持 `{发货地}`、`{默认快递}`、`{发货时效}`，明确依赖各店六步配置及事实缺失时跳过规则；不改占位符渲染服务。
- 新增 `tests/test_knowledge_table_visual.py`：四表空态与只读状态、缩放保留选中 ID、无额外查询。修正隔离测试的 mock 生命周期后，两项通过；与弹窗组合复验 5 项通过。
- 完整回归 `run_regression.py --changed ui.Knowledge_ui,ui.knowledge_visual`：18 模块、270 用例、失败 0。
- 现有 500 行上限、300ms 防抖、ID 挂载、共享规则及切店重置冒烟再次通过。四张空态截图：`temp/codex-knowledge-empty-0.png` 至 `-3.png`，使用隔离数据。
- 交付自检：FAIL 0 / WARN 1（商品知识空壳，保留由内容侧处理）。顶栏、店铺管理及其测试存在协作方未提交改动，本轮未修改或提交这些文件。

## 第五轮：知识库店铺状态与错误提示

- 根因：`_load_shops` 每次打开时清空下拉框并选中第一家；`showEvent` 又把所有非产品页都刷新为场景页。导致离开再返回时店铺、案例筛选和选中行可能改变。
- 店铺列表重载通过 ID 保留当前选择，并在重建期间阻断下拉框信号；只有选中店铺确实变化才重置标签并刷新当前可见店铺页。没有店铺时清除旧店的产品、案例和场景数据，保留全平台通用规则。
- 参考控件库实际签名修正提示条 `orient` 和 `position`：使用水平布局并显示在顶部。
- 通用规则读取异常时显示失败与重试提示，不再标记已加载；下次进入或点击刷新可重试。已有数据显示时继续保留旧表格并显示警告，避免把故障冒充空数据。
- `tests/test_knowledge_shop_state.py` 隔离测试覆盖保留选店、页签、标签与案例 ID；删除店铺、空店铺、共享规则不重复读取、参数校验提醒以及读取失败重试。现有四页签、防抖、500 行与身份等冒烟通过。
- 最终 `run_regression.py --changed ui.Knowledge_ui`：19 模块、277 用例、失败 0；对应测试和 offscreen 冒烟均使用隔离测试数据。重进同一店铺保留已有表格，切换页签会按现有逻辑重新读取。
- `verify_delivery.py`：FAIL 0、WARN 2，商品知识空壳及一条案例质量由内容侧核实；未修改数据库、业务服务、模型 API 或真实店铺账号。

## 第六轮：回复策略页窄窗口

- 本轮仅修改 `ui/reception_strategy_editor.py` 及其测试。参照 `resources/onedesk_ref/images_guide_current_strategy.png`，现有页面保留店铺范围、草稿、JSON 导入导出等既有功能；不改回复引擎与模型调用。
- 960×600 主窗口的策略页在原布局里列表和编辑器仅约 120px 高，水平编辑区约 208px 宽。将说明整合为可展开区域，常驻提示保留停用、接待暂停与未保存草稿信息；搜索独立一行；窄页面列表与编辑器垂直排列，较宽页面恢复水平排列。调整时不重建控件、不切换规则、不触发保存。
- 离线 Qt 预览 `temp/codex_rules_compact.py` 使用临时注册表和模拟页面，退出码 0：同尺寸策略页编辑区 440×187px，截图 `temp/onedesk-rea/rules-compact-after.png`；完整集成预览 `scripts/preview_integrated_workbench.py` 退出码 0、平台操作 0。
- `tests.test_reception_strategy_editor`：15 项通过，包括紧凑/宽屏切换保留选中规则和草稿、说明可展开、规则文件不写入且不发接待变更信号。知识库四页签 offscreen 冒烟通过。
- 一次完整回归在内容侧并行更新时，`tests.test_batch_import_gate` 出现 1 次失败与 1 次错误；未修改服务或测试以掩盖。该模块随后按当前工作区单独复跑 7 项通过，完整回归已重新执行，以最终结果为准。
- 最终 `run_regression.py --changed ui.reception_strategy_editor`：17 模块、283 用例、失败 0。
- 交付自检 FAIL 0 / WARN 2（250 条商品知识空壳和一条未过门禁案例，内容侧核查）。实际截图中的参考策略页为表格结构，本项目仍为列表加编辑器，因此不能宣称该页已 1:1；六步信息助手顶部横向步骤条亦待下一轮对照。

## 第七轮：六步店铺信息助手导航

- 参考 `resources/onedesk_ref/images_guide_current_setup.png`，将原先左侧纵向导航调整为顶部横向的六个编号、标签和连接线；当前步骤和已走到的步骤以颜色区分。保留原 `step_buttons`、`set_step`、页面、校验、保存与取消入口。
- 控件仍为可聚焦 QPushButton，附带步骤编号与文字的 accessibleName，支持键盘空格；当最终步骤校验不通过时，原有逻辑仍保留当前页与选中状态。没有更改服务、数据结构、API 或策略执行。
- 离线集成预览 `scripts/preview_integrated_workbench.py` 退出码 0，平台操作 0；查看 `temp/onedesk-rea/integrated-shop-setup-6.png`、`integrated-shop-setup-6-compact.png` 与 `integrated-shop-setup-3-compact.png`。720×480 下所有步骤、底部操作及表单滚动可用。
- `tests.test_reception_shop_settings_ui`：23 项通过；新增测试覆盖六个按钮、键盘切换、当前页与草稿、取消不写入、紧凑窗口按钮边界。原有条件校验及风格布局测试保留。
- 核心 `run_regression.py --changed ui.reception_shop_setup`：15 模块、256 用例、失败 0；布局专项与核心回归为独立结果。
- 知识库四页签隔离冒烟通过；交付自检 FAIL 0 / WARN 2（250 条商品知识空壳、1 条案例待内容侧核实）。
- 参考图直接证明完成页的横向步骤布局；其他页面内部、真实窗口与不同 DPI 的完整对照仍待验收。没有连接真实平台、保存店铺配置或发送消息。

## 第八轮：六步助手完成页

- 对照 `resources/onedesk_ref/images_guide_current_setup.png`，将完成页待保存数据改为居中摘要卡，限制卡片最大宽度 540px；720px 对话框调整分配比例减少不必要的换行。使用现有已填写配置生成摘要，不复用参考图里的示例店铺事实。
- “保存并完成”设置为蓝色主按钮，保留原保存回调、目标店铺校验、失败保留草稿及复制配置入口。未配置仍标记未配置，不宣称设置完成或自动开启接待。
- 完整集成预览 `scripts/preview_integrated_workbench.py` 退出码 0、平台操作 0。正常与 720×480 离线截图：`temp/onedesk-rea/integrated-shop-setup-6.png`、`integrated-shop-setup-6-compact.png`；长摘要、输入值、滚动与取消不写入通过隔离测试。
- `tests.test_reception_shop_settings_ui` 与 `tests.test_reception_shop_copy`：30 项通过，覆盖原配置保存、跨店复制、草稿和新增长摘要测试。
- 核心回归 `scripts/run_regression.py --changed ui.reception_shop_setup`：15 模块、256 用例、失败 0。知识库 offscreen 冒烟通过；交付自检 FAIL 0、WARN 2（商品知识空壳与一条案例质量，内容侧核查）。
- 完成页参考截图仅支持静态视觉对照；保留产品自身复制功能，未以模拟截图宣称所有模块或真实生产运行完成。

## 第九轮：回复策略总览表

- 参考 `resources/onedesk_ref/images_guide_current_strategy.png`，将策略页默认内容从列表加表单改为“策略名称 / 启用 / 匹配条件 / 回复内容 / 操作”表格。新增、双击或编辑进入原有编辑器，返回列表时保留未保存草稿并提示；缩小窗口时保留编辑、删除按钮可见。
- 规则列表仍是唯一筛选、选中与草稿状态源；总览按规则 ID 映射回原路径，显示已保存内容。启停复用原有身份核验和 `rules_changed` 信号；删除复用原有确认流程。没有直接调用存储服务或改变发送机制。
- 策略表展示非默认匹配方式及转人工标识；店铺范围、排除条件、商品限制和回复方式可通过提示查看。列表读取失败时显示失败与刷新提示，不伪装为空数据。
- `tests.test_reception_strategy_editor`：20 项通过，新增同名不同 ID、筛选、跨规则草稿恢复、未核验店铺启用拒绝、取消/确认删除、成功启停、紧凑视口和读取失败恢复测试。
- 最终 `run_regression.py --changed ui.reception_strategy_editor,ui.reception_strategy_overview`：17 模块、288 用例、失败 0。
- `scripts/preview_integrated_workbench.py` 离线预览退出码 0，平台操作 0；`temp/codex_strategy_table_preview.py` 验证 960×600 下总览与编辑导航、草稿保留且规则文件无写入。截图为 `temp/onedesk-rea/integrated-rules-preview.png`、`strategy-overview-compact.png` 和 `strategy-edit-compact.png`。
- 知识库 offscreen 冒烟通过；交付自检 FAIL 0 / WARN 2（250 条商品知识空壳及 1 条案例待内容侧核实）。没有修改服务层、数据库结构或 DeepSeek/JEV 调用，没有真实发送验收。
- 该页当前按参考结构对齐，仍保留项目特有的安全提示与范围控制；与 OneDesk 的所有 DPI、交互细节及其他页面尚未完成 1:1 核验。

## 第十轮：回复节奏与兜底设置的紧凑布局

- 对照 `resources/onedesk_ref/images_guide_current_ai.png` 和 `images_guide_current_fallback.png`：保留现有高风险转人工、店铺级节奏与兜底字段及其原说明；内容改为可滚动、保存栏固定。未把参考图的全局规则假冒为已实现功能。
- 480×525 的离线截图为 `temp/pacing-compact-top.png` 和 `temp/pacing-compact-bottom.png`。风险词例子换行，保存按钮可见；滚动不清空已输入内容，不自动保存或开启接待。
- 修复 UI 中缺少 `ReceptionReplyTimingError` 导入的问题。遇到服务明确抛出的节奏配置错误，或高风险配置读取失败时，界面标明失败并禁止保存，允许用户选择“重读（放弃修改）”；验证恢复后才重新启用保存。没有改变服务签名、发送守卫或 JEV 模式。
- 最终核心回归 `run_regression.py --changed ui.reception_pacing_ui`：16 模块、260 用例、失败 0。随后只增加成功保存接口范围测试，未更改生产代码；`tests.test_reception_pacing_visual` 与 `tests.test_reception_reply_timing` 独立复跑 14 项通过，覆盖小窗口、草稿、失败后禁存与重试、成功保存的店铺身份和字段。
- 离线 `temp/codex_pacing_preview.py` 使用模拟服务、无配置写入。知识库 offscreen 冒烟通过；交付自检 FAIL 0 / WARN 2（250 条商品知识空壳与一条案例质量，内容侧核查）。

### 留给内容侧的服务依赖问题

`core/reception_reply_timing.py::ReceptionReplyTimingStore.get()` 遇到 `_read()` 的 `ReceptionReplyTimingError` 会返回 `DEFAULT_TIMING`，与“该店没有配置”不可区分；因此本轮 UI 的禁存提示只能处理实际向外抛出的异常，不能判断此静默回退。建议内容侧评估在不改变既有 `get` 签名和默认语义的前提下增加可区分读取失败的公开只读状态接口；UI 后续接入。未修改该服务或声称此情形已经修复。

## 第十一轮：产品知识筛选与窄窗口

- 对照 `resources/onedesk_ref/images_guide_current_products.png`，增加商品 ID、名称、内容状态筛选和结果数。筛选只使用当前店铺已读取的产品列表，输入 300ms 防抖；不接入或改写 AI 知识检索服务。状态为“已有内容/暂无内容”，不等同于平台学习成功。
- 缓存附店铺 ID，切店或移除店铺时停止旧搜索定时器并清除缓存；渲染时再次核验缓存所属店铺。商品操作捕获店铺、商品 ID 和数据库记录 ID，不依赖筛选后行号；详情/删除前以及确认后核对身份，变化时中止。清空确认明确写明不受筛选限制，并在确认后防止切店误清空。
- 480px 内容区优先显示 ID、名称、内容状态和操作，价格与同步时间可在名称提示中查看；较宽时恢复完整列。现有“取消同步”下一轮重新启用。
- 已读取的同步脚本面向拼多多商家后台，页面明确提示其他平台尚未验证；不据此宣称抖音商品同步、跨平台批量学习或平台学习状态已接通。未加载远程商品图片。
- `tests.test_knowledge_product_filter`：10 项通过，包括过滤与防抖、正确店铺/商品、删除和清空期间切店保护、最后店铺移除、取消同步可再用和紧凑视图。与原有店铺状态、空表、弹窗组合测试通过；知识库四页签 mock 冒烟通过。
- `run_regression.py --changed ui.Knowledge_ui,ui.knowledge_visual`：20 模块、290 用例、失败 0。最后添加同步范围提示文字后，相关产品专项与 offscreen 冒烟复跑通过。
- `temp/codex_product_preview.py`：480px 和 1100px Qt 离线预览，截图 `temp/product-knowledge-480.png`、`temp/product-knowledge-1100.png`；为模拟数据，无平台操作。交付自检 FAIL 0 / WARN 2（商品知识空壳及一条案例质量，由内容侧核查）。
- 本轮不改 `database/`、`core/`、DeepSeek/JEV；未进行真实平台同步。OneDesk 的跨平台学习进度、批量操作与产品图片等与现有数据/服务不等同，仍需独立核验，不能标记整页 1:1 已完成。

## 第十二轮：风险提示与实际接待行为

- 原“命中后不自动发送”“高风险始终转人工”文案与原生接待实现不一致：`core/reception_auto_reply.py` 对带候选文本的 `risk_handoff` 可在其余条件允许时准备发送并标记复核；独立返回 `human_handoff` 时仍拦截，但同时命中的检查顺序需要核查。消息发送状态落定后才尝试写复核记录，写入失败被服务捕获，因此界面使用“可能”“尝试生成”，不保证记录必然生成。
- 更新回复节奏与全局回复范围的提示，移除没有对应保存字段的“高风险人工”禁用勾选展示。保留兼容属性、风险识别开关、配置字段、服务调用和 JEV 建议模式；没有修改回复引擎、数据库或任何平台状态。
- 隔离测试 `tests.test_auto_reply_policy_ui`、`tests.test_reception_pacing_visual`、`tests.test_reception_risk_review` 共 15 项通过；480×525 离线截图为 `temp/pacing-compact-top.png` 和 `temp/pacing-compact-bottom.png`。知识库四页签、300ms 防抖、500 行上限、按 ID 操作及切店冒烟通过。
- `run_regression.py --changed ui.reception_pacing_ui,ui.auto_reply_policy_ui`：18 模块、278 用例、失败 0；回归运行时最后调整了风险提示措辞，调整后的 15 项风险与界面专项重新通过。
- `verify_delivery.py`：FAIL 0 / WARN 2，250 条商品知识空壳和 1 条案例质量仍待内容侧核查。以上均非真实平台发送验收。

### 请内容侧核查

- `core/reception_reply_engine.py` 的风险检查在 `strategy_handoff`、`_claims_unperformed_action`、`scope_checker` 之前；命中时提前返回，而 `core/reception_auto_reply.py` 会把带文本的 `risk_handoff` 转为可准备发送。请核查同时命中时是否可能跳过规则转人工、动作声明校验及配置范围判断，并核对异常路径的语义；这是代码路径风险，并非已证实发生于生产，此处只报告，不改业务代码。
- `core/auto_reply_policy.py` 的配置读取异常仍携带“已按转人工处理”的原始错误文案，界面会显示该异常；请结合上述路径核查文案与实际处理是否一致。
- `ui/main_ui.py` 的导航提示仍有“高风险转人工”文字，该文件正在由 CodeBuddy 并行修改，本轮未触碰，请其同步核对。

## 第十三轮：回复范围与商品详情的紧凑布局

- 对照 `resources/onedesk_ref/images_guide_current_ai.png` 的白色设置页和底部操作布局，自动回复范围页使用明确白底、内容滚动区与固定保存栏；合并重复的分组标签。保留三个范围字段和读取/保存回调，保留风险提示，不启用店铺或更改接待、JEV 与发送逻辑。320×250 隔离测试验证滚动与缩放保留未保存选择、按钮可见、配置文件未写入；480×400 预览 `temp/policy-compact-after.png`。
- 对照 `resources/onedesk_ref/images_guide_current_detail.png` 的顶部摘要及知识正文，商品详情显示本地商品名称和已有 ID、下方大文本编辑区；保留原 `name_edit`、`content_edit`、`get_data()`、确认取消与外部身份核验。不加载远程图片，不添加尚未接通的学习功能或把内容描述为已学习。
- 详情与知识库相关 15 项隔离测试通过；单独测试确认 440×400 实际窗口尺寸、草稿和取消不改原对象。离线截图 `temp/codex-knowledge-dialogs/1-normal.png` 与 `1-compact.png` 为 700×500、560×500 演示。知识库四页签、搜索 300ms 防抖、500 行上限和 ID 身份冒烟通过。
- 两处修改合并后的 `run_regression.py --changed ui.Knowledge_ui,ui.auto_reply_policy_ui`：22 模块、297 用例、失败 0；自动回复范围页专项 5 项通过。
- 本次交付自检 FAIL 0 / WARN 2：250 条商品知识空壳、1 条案例质量问题仍待内容侧核查。没有连接平台、发送消息或改动数据库服务、回复引擎、DeepSeek/JEV API；静态参考与隔离测试不足以证明所有界面 1:1 或真实接待成功。

## 第十四轮：评价任务草稿保护与补偿设置窄屏

- 原评价任务页每 10 秒刷新时仅检查备注框焦点；隔离复现显示，编辑订单号、状态、客户价值、金额或备注后，刷新会恢复旧值。现在检查当前展示的各字段及补偿建议，存在改动时暂缓定时刷新并提示；没有改动时刷新保留相同任务及滚动位置，原有定时器与数据服务保留。
- 订单查询完成后只更新状态展示，不再重置正在编辑的内容；结果明确标注实际查询的订单号，若与当前填写不同则提示差异。原查询、记录写入和任务身份检查未变。模拟任务回归验证上述路径，没有查询真实订单。
- 用户手动刷新、更改筛选或切换任务时，未保存字段按任务 ID 在界面内存中暂存；返回任务时恢复，不同任务互不覆盖。保存失败保留当前草稿；保存成功后只清除对应任务草稿。该草稿仅在当前客户端进程内存在。现有保存入口仅保存状态、客户价值、订单号与“处理结果备注”，其他文本和金额不会由此按钮保存，界面已明确说明；不声称覆盖所有异常路径。
- 补偿策略页改为可滚动内容和固定底部操作栏，修复 480×400 中等级下拉被压缩及控件重叠；320×250 的按钮可见与草稿保留也已隔离验证。保留读取与保存信号、原服务、人工审批设置，不执行补偿或平台操作。模拟截图为 `temp/codex-compensation-compact-top.png` 与 `temp/codex-compensation-compact-bottom.png`。
- 新增补偿布局及评价草稿 UI 专项测试，验证小窗口、自动刷新、切任务/筛选/手动刷新、任务隔离与保存失败。知识库四页签及搜索、数量上限、ID 冒烟通过；交付自检 FAIL 0 / WARN 2（商品知识空壳和一条案例质量仍待内容侧核查）。没有触及数据库服务、接待发送、DeepSeek/JEV，也没有真实平台验收。
- `run_regression.py --changed ui.review_recovery_ui,ui.compensation_policy_ui`：18 模块、277 用例、失败 0；最终补充保存范围说明后，评价草稿、补偿布局和评价恢复专项共 12 项重新通过。隔离草稿提示预览 `temp/review-draft-protection.png`。

## 第十五轮：接待空态及评价备注修正

- 对照 `resources/onedesk_ref/images_guide_current_add.png`，未选店铺时显示中央工作台示意和平台标识；保留原页面栈与添加店铺入口。仅展示抖音、拼多多，登录有效才能恢复、过期需重新登录，不以空态表示已在线。`temp/empty-reception-850.png` / `temp/empty-reception-320.png` 是离线预览，窄窗口可以滚动。
- 隔离审计复现：买家原文包含“处理结果备注：”时，原来的字符串分割会把原文误写为人工备注。现将原文及建议设为只读展示，备注使用独立编辑区并原样传给现有服务；草稿按任务保存和小窗口滚动保持可用。
- 隔离审计复现：恢复旧草稿时，用户未修改的任务状态可能覆盖另一端的新状态。现在恢复时仅覆盖用户实际修改的字段，提交时未修改字段传 `None`，不再回写旧建议话术。此措施不能代替服务端原子并发控制；同一字段在读取与保存之间被另一端修改时仍可能冲突。
- 补偿建议当前基于任务已保存的订单号及客户价值。界面检测到相关字段尚未保存时暂停计算并提示；后台订单或客户价值变化后，旧建议提示重新计算。单独填写计算金额或产生建议不会永久暂停定时刷新，临时输入和结果会在本进程内保留。备注和任务详情分离后，右侧内容支持滚动。
- 上述改动不涉及 `core/`、`database/`、DeepSeek/JEV、平台登录或发送；本轮测试均为模拟数据，没有真实业务验收。知识库四页签、搜索防抖、500 行及 ID 冒烟通过；交付自检 FAIL 0 / WARN 2，知识数据警告仍待内容侧核查。
- 相关页面、备注、接待空态、页面栈与评价恢复共 31 项专项测试通过。包含 `ui.native_reception` 的完整 `run_regression.py` 共 43 模块、626 用例，5 个模块失败：`tests.test_douyin_pilot_ui_controls`、`tests.test_native_reception`、`tests.test_pilot_qt_cdp_integration`、`tests.test_reception_pdd_status_contract`、`tests.test_reception_store_wiring`；未更改测试以消除失败。
- 针对评价任务和空态模块另跑 `run_regression.py --changed ui.review_recovery_ui,ui.reception_empty`：18 模块、284 用例通过；这不能替代上述接待整合回归失败结果。
- 用 `git show HEAD:ui/native_reception.py` 导出的本轮修改前接待页面，在同一工作区隔离加载并运行以上 5 组测试，141 项出现 13 个失败与 8 个错误，复现 OFF/BLOCKED、接待状态、值班显示和按钮文案等同类差异；其中部分测试读取当前源码，不足以独立证明每一项失败的根因。结合本轮 `native_reception.py` 差异仅替换空态，建议 CodeBuddy 核查当前接待实现与测试契约，不能把本轮回归标为全绿。诊断日志 `temp/codex-baseline-native-tests.log` 不包含平台真实操作。

### 留给 CodeBuddy 核查：订单状态跨端竞态

`ui/review_recovery_ui.py` 发起订单 A 的查询后，如果同任务订单号在查询结束前由另一操作保存为 B，`_on_order_status` 仍按 task_id 调用 `update_review_task` 写入 A 的状态；该服务没有 task_id + 订单号的原子条件。当前界面的订单号提示无法保护数据库或阻止其他进程更新。建议内容侧增加按任务、订单号及需要时版本校验的原子更新接口，并覆盖查询中改绑、跨端写入及延迟回调；本轮不改其业务路径，不声称竞态已修复。

## 第十六轮：设置页与说明页的紧凑布局

- 对照 `resources/onedesk_ref/images_guide_current_ai.png` 和 `images_guide_current_fallback.png`，回复节奏页改为白色画布、分区细线和宽屏有限宽的店铺及时间控件；完整店名可从选择框提示查看，切换时保持对应平台和店铺 ID。保留风险说明、当前店铺粒度、读写/失败状态、滚动及固定保存栏；没有新增参考图中尚未实现的全局兜底能力。离线预览 `temp/pacing-white-compact-top.png` 与 `temp/pacing-white-wide-top.png`。
- 使用说明页 400×300 时原目录按钮挤压、末行越界，正文过窄；现窄窗口使用下拉目录，宽而矮的窗口目录可滚动。保留六章节与返回信号，并实测目录跳转使正文滚动。离线截图 `temp/help-before-400.png` 为修复后界面（文件名沿用探针）。
- 状态回归继续只读核查：`tests/test_reception_store_wiring.py` 的合成 Source 缺少 `metadata()`，当前界面按异常显示“消息接收状态暂不可读取”；项目中的消息源实现有该接口。拼多多契约测试的模拟对象缺少 `_refresh_risk_review_badge`；现有“本店自动接待”文字与测试的“全店自动接待”预期不同。以上只定位了部分测试契约差异，不代表真实平台接待正常，也不移除状态保护；其余失败仍需接待负责人核查。
- 没有修改接待状态业务、数据库、DeepSeek/JEV、登录或发送；CodeBuddy 正在修改的主导航和店铺管理文件保持原样。交付自检 FAIL 0 / WARN 2，知识库四页签及搜索/ID 隔离冒烟通过；尚无本轮真实平台验收。
- `run_regression.py --changed ui.reception_help,ui.reception_pacing_ui` 为 17 模块、265 用例、失败 0；此后补充长店名提示，`tests.test_reception_help_compact`、`tests.test_reception_pacing_visual` 和 `tests.test_reception_reply_timing` 共 19 项重新通过。此前涉及接待状态的 5 个失败模块未在本轮声明修复，此次局部回归不能替代完整接待验收。

## 第十七轮：聊天学习窄屏与回复策略展示

- 隔离复现聊天学习页工具栏在 480px 和 800px 下发生重叠，店铺选择框覆盖刷新/学习按钮；现分行布局，并在更窄窗口调整按钮位置。320、480、800px 的模拟预览为 `temp/chat-learning-320.png` / `480.png` / `800.png`；320×400 下表格仅 92px 高，仍可见并可滚动，属于紧凑视图。
- 原 `qfluentwidgets.ComboBox.addItem(label, key)` 将 key 作为图标参数而非 userData，导致切店时 `currentData()` 为空。改用显式 `userData=key`，同名不同 ID 的模拟店铺可分别读取。保留已有定时器、偏好开关、服务方法和按钮信号；测试中服务、学习/清空及偏好写入均为 mock，未操作真实店铺或学习数据。
- 对照 `resources/onedesk_ref/images_guide_current_strategy.png`，回复策略总览保留文字换行、启用自动换行并约束行高；长文本预览限制 512 字，完整文本保留在提示和数据中。规则选择与编辑/删除仍按原 ID 信号，保存、草稿和策略执行未改。模拟截图为 `temp/strategy-multiline-preview.png`。
- `tests.test_chat_learning_compact`、`tests.test_reception_strategy_overview_visual` 与既有策略编辑器专项共 24 项通过；知识库四页签及搜索/ID 冒烟通过；交付自检 FAIL 0 / WARN 2，商品知识空壳与一条案例质量待内容侧核查。没有真实平台验收，前述 5 个接待整合回归失败仍待负责人核查。
- `run_regression.py --changed ui.chat_learning_ui,ui.reception_strategy_overview`：18 模块、273 用例、失败 0；该局部回归不能替代前述完整接待验收。

### 留给内容侧核查：聊天学习依赖注入

`ui/chat_learning_ui.py` 在本轮之前即直接实例化 `ChatRecordService` 与 `KnowledgeService`，而 `docs/HANDOFF_UI_CODEX.md` 要求 UI 通过依赖注入获取服务；当前标准容器注册了 `KnowledgeService`，未发现 `ChatRecordService` 注册。本轮为避免影响并行学习链路保留原有构造方式，没有新增直接实例化；请内容侧确认服务注册与生命周期后协同迁移。

## 第十八轮：聊天学习目标核验与商品状态呈现

- 聊天学习清空记录前捕获店铺 key，确认文案展示店名与 ID；确认后复核当前选择及 key 唯一性，切店、重复标识或取消时不调用清空。隔离 mock 模拟确认期间回调切店、选择框身份变化、重复 key 和正常确认；未清除真实记录。由于聊天记录模型只有 shop_key 而没有平台维度，即使列表没有重复项也不能证明跨平台同 ID 永不混合，仍需内容侧核查数据模型。
- 店铺列表读取抛错时恢复下拉信号、清除旧 key/旧表格、禁用单店操作并支持刷新重试；切店时记录读取抛错则清空旧店行并提示。记录读取调用服务已有的 `strict=True`，不改服务签名。`get_shop_keys()` 自身捕获异常并返回空列表，UI 不能区分内部读取失败与真实空列表，需服务侧提供可区分的读取结果；未声称该边界已解决。
- 对照 `resources/onedesk_ref/images_guide_current_products.png`，商品表中“已有内容/暂无内容”增加绿色/灰色区分；其含义仅为是否保存知识内容，不表示平台学习成功。保留表格项、商品 ID、店铺筛选和操作。离线预览 `temp/product-knowledge-480.png` / `temp/product-knowledge-1100.png`，基于 mock 数据。
- 隔离的聊天学习、记录服务和商品过滤专项共 31 项通过；知识库四页签、300ms 防抖、500 行及 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。没有修改数据库服务、DeepSeek/JEV、平台接待或真实数据；前述 5 个接待整合回归失败尚未解决。
- `run_regression.py --changed ui.chat_learning_ui,ui.Knowledge_ui`：23 模块、303 用例、失败 0；这是本次变更范围回归，不能取代前述完整接待回归或真实平台验证。

## 第十九轮：策略表视觉与清空结果提示

- 对照 `resources/onedesk_ref/images_guide_current_strategy.png`，回复策略表增加浅色行分隔线及蓝色复选框。沿用现有规则 ID、启停信号和编辑器；隔离测试验证鼠标和空格各触发一次对应 ID。模拟预览为 `temp/strategy-lines-500.png`、`temp/strategy-lines-1100.png`。
- `ChatRecordService.clear_records()` 将数据库异常与无匹配记录都返回为 0，原界面会显示“已清空 0 条”。现对 0 或无法识别的返回值显示“结果待核实”，仅在返回正整数时显示已清空条数；原确认、店铺核验和服务调用未改。真实原因仍需内容侧提供可区分的服务结果，UI 不将未知结果当作成功。
- 聊天学习安全、紧凑布局、策略总览与编辑器专项合计 33 项通过；知识库四页签、搜索和 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。全部验证使用隔离或模拟数据，没有清空真实记录，也未更改数据库服务、DeepSeek/JEV、接待或平台发送。此前接待整合回归的 5 个失败模块仍未修复，本轮不能宣称完整交付。
- `run_regression.py --changed ui.chat_learning_ui,ui.reception_strategy_overview`：19 模块、282 用例、失败 0；这是局部回归，不代表先前接待整合失败已消除。

## 第二十轮：策略读取失败提示与转人工说明

- 旧策略复选框写“命中后不自动发送”，但此前已确认风险信号和规则转人工同时命中的执行顺序仍待内容侧核查。界面改为“规则命中时请求转人工”，明确同时命中时不能保证阻止发送、不会执行平台转接；说明中明确 JVE 仅提供建议。没有修改规则字段、DeepSeek/JEV 调用或接待执行。
- 使用隔离临时规则文件复现：启停写入成功后，列表重读抛错，`_overview_toggle()` 后续筛选把“读取失败”覆盖为“暂无策略”。现筛选在读取失败时保留失败空态；保存、启停、导入或删除写入成功但重读失败时，状态文字说明操作已写入且需刷新核对，不把已写入误当未操作。重读恢复后按实际存储状态展示。
- `tests.test_reception_strategy_editor`、`tests.test_reception_strategy_overview_visual` 和 `tests.test_reception_reply_strategies` 共 42 项通过；隔离复现脚本 `temp/codex_strategy_failure_audit.py` 输出写入成功但读取失败及正确提示。`temp/codex_strategy_table_preview.py` 验证紧凑窗口、导航和草稿，无规则写入或平台操作。知识库四页签及搜索/ID 冒烟通过；交付自检 FAIL 0 / WARN 2。
- 尚未更改 `core/` / `database/`、接待发送或 JVE 运行方式；风险信号与转人工同时命中的业务顺序仍需内容侧核查。此前接待整合回归 5 个失败模块未在本轮处理，不代表真实自动接待完成。
- `run_regression.py --changed ui.reception_strategy_editor`：17 模块、293 用例、失败 0；运行期间补充保存与删除后读取失败测试，最终上述 42 项专项重新通过。局部回归不替代接待整合验证。

## 第二十一轮：案例目标核验与完成页背景

- 隔离审查复现案例新增、编辑、删除或导入对话框期间切店后，原 UI 可能对错误店铺或原店案例继续操作；停用也未核验案例所属店铺。现在按店铺 ID 和案例 ID 绑定按钮，操作前核对所属关系，模态窗口/导入解析返回后复核店铺或案例，变化时中止；保留双击入口、ID、四页签、300ms 防抖、500 行、停用优先和现有 DI/服务方法。新增真实 300ms 定时器重排期间编辑的模拟测试，确认仍使用原案例 ID。
- 以上是界面级核验，服务端更新和删除仍只按案例 ID 执行；核验与写入之间的跨进程并发窗口仍需内容侧提供按店铺/案例及必要版本条件的原子接口。没有更改服务签名，未操作真实案例。
- 策略页读取失败后，“定位店铺”此前可能覆盖“操作已写入但读取失败”的状态。现读取失败期间停用定位及输入、程序调用同样拒绝；读取恢复后重新启用。模拟写入后读取失败并尝试定位，确认原状态不被覆盖。
- 对照 `resources/onedesk_ref/images_guide_current_setup.png`，店铺信息助手完成页使用现有淡蓝轨迹资源；保留真实摘要、六步、保存/复制/取消和验证。资源缺失时以本地绘制的淡蓝弧线及圆点回退。离线原图预览 `temp/setup-reference-bg-720.png` / `temp/setup-reference-bg-1100.png`，缺图预览 `temp/setup-fallback-bg-720.png` / `temp/setup-fallback-bg-1100.png`。
- 打包限制：当前 `scripts/agent_customer.spec` 未包含 `resources/onedesk_ref/`，若使用该配置发布且可执行文件旁没有此资源，将使用上述绘制回退，而非原参考图片；需要负责打包一侧核查资源并验证成品。本轮不修改打包脚本，也未验证打包后界面。
- 验证均为隔离或 mock 数据，没有真实店铺操作；未更改接待执行、DeepSeek/JEV、数据库服务或 CodeBuddy 并行修改。此前接待整合回归的 5 个失败模块仍待核查，不能声明真实自动接待或全功能 1:1 完成。
- `run_regression.py --changed ui.Knowledge_ui,ui.reception_shop_setup,ui.reception_strategy_editor`：24 模块、353 用例、失败 0；背景缺图回退实现后，案例身份、策略编辑、店铺设置/复制专项共 65 项重新通过。知识库四页签、300ms、500 行和 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。局部回归不替代接待整合或打包成品验证。

## 第二十二轮：案例异常状态与关键词紧凑布局

- 模拟案例读取异常，修复切店后旧店行残留：读取失败清空当前案例表并提示重试，后续读取成功恢复；旧店读取回调期间已切店时不会覆盖新店结果。切店时重建“全部”标签，避免新店无标签时仍残留旧店筛选。
- 案例行“停用/启用”绑定渲染时状态。若其他实例先改变了状态，点击旧按钮将提示并刷新，而非执行相反操作；数据库更新仍按原服务接口，读取与写入之间的跨进程原子性仍需服务侧支持。
- 关键词页面以 320、480、800px 离屏验证紧凑布局、滚动和编辑/删除信号；保留原数据库调用和操作。现有参考图缺少关键词页的对应细节，不能认定视觉 1:1。
- 案例身份、搜索、关键词布局和既有关键词安全专项共 38 项通过，知识库四页签、300ms 防抖、500 行、ID 及切店冒烟通过；交付自检 FAIL 0 / WARN 2。测试使用隔离或 mock 数据，不涉及真实店铺操作。没有修改 DeepSeek/JEV、数据库服务或平台接待；此前接待整合的 5 个失败模块仍待负责人核查，不代表真实自动接待完成。
- 两个界面模块的首次关联回归有 1 个失败模块：`tests.test_knowledge_case_identity` 异常退出，输出未包含普通测试断言或完整结束摘要。当时另有离屏进程并行，原因尚未确定；该模块随后单独运行及连续三次串行复跑均通过。后续串行重跑结果另记，不将首次失败抹去。
- 随后串行执行 `run_regression.py --changed ui.Knowledge_ui,ui.keyword_ui`：23 个模块、310 项测试通过；首次异常退出的根因仍未确认。

## 第二十三轮：案例读取重试与日志窄屏

- 案例读取失败时显示可操作的“重试”按钮，成功读取后隐藏；切店或无店铺时清理旧店错误状态。离屏 mock 测试覆盖失败、点击重试恢复和切店，不操作真实店铺。
- 运行日志面板的标题、筛选和操作工具分行，320、480、800px 下控件可见；保留表格横向滚动及日志队列、筛选防抖、暂停、清空、导出行为。相关离屏测试使用内存日志、临时 CSV 文件及 mock 订阅，没有导出真实日志。无对应 OneDesk 日志页参考图，不能认定该页视觉 1:1。
- 案例界面、店铺状态和运行日志专项 24 项通过。未修改业务服务、DeepSeek/JEV、平台接待或 CodeBuddy 正在修改的文件；不代表真实自动回复完成。
- `run_regression.py --changed ui.Knowledge_ui,ui.log_ui` 串行通过：23 模块、311 项；知识库四页签与防抖等 offscreen 冒烟通过；交付自检 FAIL 0 / WARN 2。完成回归后根据预览补充日志筛选行左对齐，日志布局与行为专项 3 项再次通过。
- 离屏预览 `temp/codex-log-320.png` 与 `temp/codex-log-800.png` 使用本机加载的微软雅黑及模拟日志；320px 下日志内容需横向滚动查看，不代表打包成品或 OneDesk 逐像素一致。

### 留给内容侧：案例标签筛选的停用状态

`database/knowledge_service.py` 的 `get_all_tags()` 包含停用案例的标签，但 `filter_customer_service_by_tag()` 只返回启用案例；案例库的“全部”则包含停用案例。复现：某标签只关联停用案例时，选择该标签后列表为空，用户需切回“全部”才能重新启用。请内容侧确认标签筛选的停用案例范围并提供兼容接口或统一语义；本轮没有更改服务方法。

## 第二十四轮：设置窄屏、日志矮窗口及案例异常

- 系统设置页标题与按钮分行，允许宽表单按需横向滚动；320、480、800px 离屏验证页宽、按钮和尺寸变化后的输入草稿。测试拦截配置加载、保存和重置，未读取或写入真实密钥。宽表单在窄屏仍需横向滚动；并无一一对应的 OneDesk 系统设置参考图，未确认 1:1。
- 修正上一轮日志面板的矮窗口回归：在 320、480、800×190 的模拟嵌入尺寸下，控件不重叠、日志区至少完整显示一行；高度和宽度变化时调整间距和按钮布局，不改日志订阅、过滤或导出逻辑。
- 案例身份读取异常时停止操作并提示；新增、导入、编辑、停用和删除抛出写入异常时提示结果未确认，提供重新读取入口，不自动重试写入。编辑返回空结果也有提示。模拟“写入后抛错”验证不会重放；服务仍未提供原子结果核验，新增和编辑对话框关闭后出错的草稿不会自动恢复，需后续单独设计。
- 案例、店铺状态、日志及设置离屏专项 33 项通过。测试均使用 mock 或临时数据，未操作真实店铺、配置和平台；没有更改 DeepSeek/JEV、数据库服务或 CodeBuddy 并行文件。
- `run_regression.py --changed ui.Knowledge_ui,ui.log_ui,ui.setting_ui`：24 模块、320 项通过；知识库四页签、300ms 防抖、500 行及 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。
- 模拟数据离屏预览为 `temp/codex-setting-320.png` / `800.png` 和 `temp/codex-log-320x190.png` / `480x190.png`，使用本机加载的微软雅黑；截图不代表打包成品或真实业务验收。

## 第二十五轮：案例内存草稿与策略表头

- 新增或编辑案例后，如果切店、身份复核失败、更新返回空或写入结果不明，按原店铺及案例保留独立内存草稿；保留输入空格、换行、预设标签、自定义标签及启用状态。用户可在所属店铺只读查看和主动复制；不自动提交、不持久化或记录草稿原文。结果不明确时需先核对，关闭应用后内存草稿丢失；当前没有草稿删除或持久恢复功能。
- 对照 `resources/onedesk_ref/images_guide_current_strategy.png`，将策略表头改为浅蓝色、文字左对齐。策略 ID、操作信号及业务未改。离屏模拟预览 `temp/strategy-header-500.png` / `1100.png`；仅对照表头，不代表整页 1:1。
- 知识库与策略页面专项 60 项通过，涵盖真实对话框字段、多个独立草稿、切店、复制、策略 ID 和操作。嵌入 320/480px 下草稿入口及搜索框可见；320px 时原有“添加客服知识”按钮文字存在截断，未确认是否为本轮引入，待后续处理。
- 内容侧待核查：`database/knowledge_service.py` 添加成功日志目前包含传入的原始案例标题，可能含敏感内容；本轮没有更改服务日志，UI 未新增草稿原文日志。
- `run_regression.py --changed ui.Knowledge_ui,ui.reception_strategy_overview`：23 模块、321 项通过；知识库 offscreen 冒烟通过；交付自检 FAIL 0 / WARN 2。回归后将草稿标签的复选符号替换为“已选/未选”文字以兼容字体，案例专项 22 项再次通过。草稿对话框模拟预览为 `temp/codex-case-draft.png`。

## 第二十六轮：案例店铺身份与窄屏

- 隔离复现 SQLite 店铺数据库 ID 可被复用；原先同编号的新店可能看到旧店的内存草稿。草稿现绑定渠道 ID 与平台店铺 ID；名称变化不影响归属，身份缺失、重复或读取失败时阻止查看、复制和案例写入，保留原内存草稿。刷新发现同 ID 换店时关闭旧草稿窗口并清理旧店视图；用户切店时也关闭旧窗口。
- 新增、编辑、导入、启停和删除案例均在写入前核验已选店铺身份；模态窗口期间店铺身份改变则中止。此保护仍非原子事务：UI 核验与服务写入之间存在并发窗口，且同一组数据库 ID、渠道 ID、平台店铺 ID 原样删除重建无法由 UI 区分；需内容侧提供不可变版本和服务端原子条件，不能声明完全隔离。
- 案例工具栏在窄窗口将标签筛选换行，320/480/640/800px 下按钮及筛选可见；读取失败时表格中央显示读取失败和重试提示，恢复后回到正常空态。
- 对照 `resources/onedesk_ref/images_guide_current_products.png`，知识库表头使用淡蓝色并左对齐；样式同时作用于四个知识页签，保留列、ID、搜索与信号。`temp/knowledge-header-500.png` / `1100.png` 为模拟数据离屏预览，参考图只证明产品页的静态视觉，不代表全页 1:1。
- 48 项知识界面专项通过。全部验证使用 Mock 或隔离数据；未修改数据库服务、DeepSeek/JEV、登录资料或平台接待。先前 5 个接待整合失败模块及真实自动回复仍需另行验收。
- `run_regression.py --changed ui.Knowledge_ui,ui.knowledge_visual`：23 模块、327 项通过；知识库四页签、300ms 防抖、500 行及 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。

## 第二十七轮：知识读取和操作身份保护、策略工具栏

- Mock 复现产品、场景与案例读取期间切店可能将旧店内容显示在新店；现读取前后核验店铺复合身份与界面代次。失败时清理旧行、显示失败空态和重试入口；恢复后重新读取。现有搜索、店铺切换和懒加载保留。
- 商品详情编辑、删除、全部清空以及场景知识打开与编辑，在操作前及模态窗口返回后核验店铺与商品/条目归属；写入异常不自动重试，商品/场景编辑未提交或结果不明时保留本店内存草稿。场景保存成功但重读失败时清空旧内容并提示已保存、需重新打开核对。
- 场景服务目前把传入编号先按平台店铺 ID、再按数据库 ID 解析；如其他店的平台 ID 与当前数据库 ID 冲突，界面拒绝打开场景编辑。请内容侧提供无歧义的服务接口；UI 校验与服务事务之间仍有并发窗口，不能视为事务级隔离。
- 商品同步增加启动前店铺复合身份检查。同步子进程仍按数据库 ID 获取账号和写入，取消仅为请求且不保证立即终止；启动后的同 ID 换店或重建仍可能错店，必须由内容侧在任务和写入事务内绑定、复核不可变身份。没有改同步服务或启动真实同步。
- 对照 `resources/onedesk_ref/images_guide_current_strategy.png`，策略搜索和原操作按钮在宽屏同置浅色工具栏，窄屏分行；搜索、导入导出、店铺筛选及编辑草稿保留。模拟预览为 `temp/strategy-toolbar-500.png` / `1100.png`，仅证明局部静态视觉。
- 隔离专项 98 项通过；`run_regression.py --changed ui.Knowledge_ui,ui.reception_strategy_editor`：27 模块、371 项通过。该关联回归启动后增加同步启动前身份检查，随后产品/场景专项 29 项通过；草稿提示文字调整后相关专项 9 项再次通过。知识库四页签、防抖、500 行及 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。均为 Mock、临时数据或只读自检，未验证真实平台业务；先前 5 个接待整合失败模块仍待核查。

## 第二十八轮：同步结果提示与空接待页图示

- 产品工具栏在窄窗口按按钮实际可见宽度换行，320/480/800px 下同步、清空、重试及草稿入口可完整查看。案例页店铺身份读取失败时显示失败空态及重试，恢复后区分真实空数据与非空结果。
- 商品同步进度仅在当前店与原任务店身份匹配时刷新产品表，结束提示标明原店；零成功零失败提示结果待核对，取消提示部分结果可能保留，存在失败数时使用警告。未修改工作线程、同步服务或启动真实同步；同步启动后 DB ID 重用与取消延迟的事务风险仍需内容侧处理。
- 对照 `resources/onedesk_ref/images_guide_current_add.png`，为空接待页增加蓝紫轨迹与静态标签，320px 时隐藏新增标签避免重叠；没有增加平台或虚构在线状态。隔离预览 `temp/reception-diagram-320.png` / `850.png`。
- 知识库专项联跑曾在产品 300ms 防抖测试出现 2 行而非 1 行；单项重复 25 次未复现，按发现顺序的 86 项联跑第一次失败、诊断复跑通过，唯一根因未确定。原测试固定等待 350ms；现改为有界等待真实 timeout 信号，保留 300ms、筛选行数、内容及服务读取次数断言，原 76 项联跑通过。未删除或降低断言。
- `run_regression.py --changed ui.Knowledge_ui,ui.reception_empty`：27 模块、354 项通过；知识库四页签、防抖、500 行及 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。回归后将同步范围不确定时的文案改为“原店同步进行中，当前页面不刷新”，对应模拟回调专项通过；没有运行真实店铺同步或平台接待。

## 第二十九轮：通用规则保存状态与设置顶栏

- Mock 复现通用规则写入成功、列表重读失败后仍宣称“下一条消息立即生效”。现重读成功仅提示“已保存”；重读失败提示“已保存，但列表读取失败，请刷新核对”，不自动重复写入，不声称下游即时生效。
- 对照 `resources/onedesk_ref/images_guide_current_setup.png`，店铺信息助手的标题和店名置于浅蓝灰顶栏，保留长店名纯文本换行、六步、保存和复制。模拟预览为 `temp/setup-heading-720.png` / `1100.png`；仅对照局部视觉，未虚构平台或完成状态。
- 知识库状态、店铺设置及复制专项 42 项通过，均使用 Mock 或临时配置；未修改数据库服务、DeepSeek/JEV、接待与平台登录。之前商品同步事务风险、场景编号歧义和接待整合失败模块仍待内容侧处理。
- `run_regression.py --changed ui.Knowledge_ui,ui.reception_shop_setup`：28 模块、380 项通过；知识库四页签、300ms、500 行、ID 冒烟通过；交付自检 FAIL 0 / WARN 2。关联回归后补充通用规则写入异常的“结果未确认”提示，避免把可能已提交的操作误报失败或重试，同时异常日志不记录异常原文；相关专项 17 项再次通过。

## 第三十轮：规则旧数据保护、长店名及策略操作区

- Mock 复现通用规则写入后重读失败或写入结果不明时，旧行仍可再次编辑；现清除不可信列表、提示刷新，阻止旧行编辑直到重新读取成功。进入页面或点击刷新均可重新读取；不自动重试写入，已写入后读取失败仍显示“已保存，列表读取失败”。读取异常日志只记录异常类型。
- 修复设置顶栏连续长店名在 720px 下的截断：以纯文本按可用宽度换行并保留原文；Mock 测试覆盖连续 W、中英文、尖括号、缩放与字体变化，保留六步、草稿和保存回调。
- 对照 `resources/onedesk_ref/images_guide_current_strategy.png`，策略操作区采用浅蓝编辑按钮、较轻的未选框和 8px 按钮间距；保留鼠标和空格触发的规则 ID 及可见焦点。预览 `temp/strategy-actions-page-500.png` / `1100.png` 为模拟数据。复选框颜色适配当前安装的 qfluentwidgets 私有 `_borderColor` 方法，依赖升级时需重新验证；参考图不证明焦点或悬停细节一致。
- 知识库、设置与策略页面专项 70 项通过，均使用 Mock 或临时数据；未更改数据库服务、DeepSeek/JEV、登录或接待。此前服务事务和真实平台接待仍需验收。
- `run_regression.py --changed ui.Knowledge_ui,ui.reception_shop_setup,ui.reception_strategy_overview`：29 模块、390 项通过；知识库四页签、300ms、500 行和 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。

## 第三十一轮：通用规则冲突、键盘操作与商品筛选布局

- Mock 复现通用规则编辑弹窗打开期间规则读取失败或同 ID 内容变化，旧弹窗仍可写回。现保存前重读并以唯一规则 ID、原字段和更新时间比较；仅重排而内容未变仍可保存一次，变化、删除、重复或读取失败则不写，并保留全局内存草稿。草稿只读查看、用户主动复制，关闭应用后丢失，不自动提交。服务更新仍非 CAS，最终复核与写入之间的跨进程竞态需内容侧处理。
- 通用规则说明和刷新/草稿按钮在窄窗口分行，320/480/800px 模拟嵌入宽度下按钮可见且不重叠；商品知识三组既有筛选在宽屏同排、窄屏分行，对照 `resources/onedesk_ref/images_guide_current_products.png` 的宽屏布局；筛选、店铺、缓存及 300ms 防抖未改。
- 策略表获得焦点后，可用方向键或 Tab 到启用列并按空格触发当前规则一次，按住空格的自动重复不再次触发；保留鼠标与复选框本身操作、规则 ID、焦点提示。仅使用 Mock 与离屏键盘事件，不能代表真实平台接待。
- 规则冲突、草稿、窄屏、商品筛选及策略专项 72 项通过；未改数据库服务、DeepSeek/JEV、店铺登录或平台接待，既有服务事务与真实自动回复仍需验收。
- `run_regression.py --changed ui.Knowledge_ui,ui.reception_strategy_overview`：30 模块、376 项通过；知识库四页签、300ms、500 行和 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。商品筛选模拟预览为 `temp/product-filters-500.png` / `1100.png`。

## 第三十二轮：规则刷新重入与回复节奏草稿

- 模拟通用规则表格刷新期间重入刷新：以代次阻止旧结果覆盖新表与缓存；编辑时通过可见标题单元格的 UserRole 规则 ID 找到唯一记录，不再按行号推测。规则内容最终读取与写入仍非原子操作，需要服务层提供版本校验。
- 回复节奏的首问和追问延时在宽屏同排、窄屏分行，参考 `resources/onedesk_ref/images_guide_current_ai.png` 的局部静态排列；未更改延时字段或业务语义。
- 回复节奏按 `(platform, shop_id)` 保存会话内未保存草稿；切回时重读并比较原始基线，外部变化时保留草稿、禁止覆盖，用户明确选择重读且读取成功后才放弃当前店草稿。测试涵盖切店、同 ID 不同平台、保存中途切店、部分保存及读取异常；草稿关闭应用后不会持久化。
- 需要内容侧处理：现有 `ReceptionReplyTimingStore.get()` 会把部分底层读取异常转换为默认值，界面不能可靠识别损坏文件；读取复核与服务写入之间也仍有并发窗口。未修改 core、database、平台接待或 DeepSeek/JEV。
- 知识规则等专项 46 项、回复节奏专项 23 项通过，均使用 Mock 或隔离数据；`run_regression.py --changed ui.Knowledge_ui,ui.reception_pacing_ui`：33 模块、397 项通过。知识库四页签、300ms 防抖、500 行及 ID 离屏冒烟通过；交付自检 FAIL 0 / WARN 2（250 条商品知识空壳、1 条案例质量待核实）。未验证真实店铺自动回复或整体 1:1，先前 5 个接待整合失败模块仍待核查。

## 第三十三轮：配置冲突与商品状态视觉

- 临时配置复现店铺 AI 设置切回旧草稿覆盖外部新值：现按平台和官方店铺 ID 保留读取基线，在切回、保存前比较；冲突时保留草稿并禁写，明确选择放弃本店草稿并成功重读后才恢复。读取或保存中途切店、保存期间新编辑、六步助手和复制入口均有隔离测试。
- 偏好复制前重新核对源店已保存配置与界面基线；源店变化、读取期间切换源店/目标或产生新草稿时停止复制。复制后针对原目标更新状态并保留复制期间新增的目标草稿。
- 全局高风险开关和风险词保存前重新读取并与加载基线比较；发生外部变化或读取失败时保留全局与店铺草稿，阻止两组写入。明确重读失败时保留原草稿。店铺节奏读取接口吞掉部分底层错误的问题仍待内容侧处理。
- 对照 `resources/onedesk_ref/images_guide_current_products.png` 的状态标签，将商品内容状态绘制为圆角标签，保留原有数据语义、表格项、筛选、选择和 ID；本项目的“已有内容”不能等同于参考软件的“已学习”。离屏预览为 `temp/product-filters-500.png` 和 `temp/product-filters-1100.png`，仅证明局部视觉。
- 店铺设置/复制相关 46 项、风险节奏 29 次、商品和规则界面 26 项隔离测试通过；风险节奏测试包含继承的重复测试。最终 `run_regression.py --changed ui.Knowledge_ui,ui.reception_pacing_ui,ui.reception_shop_settings`：37 模块、452 项通过。知识库四页签、300ms 防抖、500 行及 ID 离屏冒烟通过；交付自检 FAIL 0 / WARN 2。未接入真实店铺、未验证实际自动回复或整体 1:1。
- 交接内容侧：店铺设置保存、偏好复制和全局风险配置的界面预检与服务实际写入之间仍存在并发窗口；需要服务事务内校验配置版本/源版本，界面校验不能代替 CAS。未修改 core、database、DeepSeek/JEV 或平台接待。

## 第三十四轮：基础配置复制时的草稿保护

- 临时 store 复现复制基础配置期间切换到目标店并产生新草稿，复制返回时覆盖该草稿。现逐店检查新草稿，保留有变动目标的原草稿与读取基线并标记冲突；用户核对并明确重读前禁止保存，避免旧基础配置随草稿覆盖刚复制的内容。无新草稿目标继续更新基线并通知接待侧。覆盖多个目标、当前目标切换与失败场景；未修改复制服务。
- 对照 `resources/onedesk_ref/images_guide_current_strategy.png` 的主操作视觉，将“新增规则”设置为蓝色主按钮，保留名称、点击与键盘行为；480/1100px 隔离预览为 `temp/strategy-new-button-480.png` / `1100.png`。仅验证局部视觉，不能代表整体 1:1。
- 复制、店铺设置、策略与按钮专项 99 项通过，均使用临时 store、Mock 或离屏界面；`run_regression.py --changed ui.reception_shop_settings,ui.reception_strategy_editor`：21 模块、330 项通过。知识库四页签、300ms 防抖、500 行及 ID 冒烟通过，交付自检 FAIL 0 / WARN 2。未操作真实店铺，未验证平台自动回复；此前服务层版本校验与店铺节奏读取错误转换为默认值的限制仍在。

## 第三十五轮：偏好复制草稿与信息助手按钮

- 用临时 store 复现复制偏好期间目标店产生新草稿：旧实现保留草稿却以复制后的数据更新草稿基线，允许后续保存时悄然覆盖复制结果。现检测到新草稿时保留原基线并标记冲突，需用户核对、明确重读后才能保存；干净目标仍按原流程更新。覆盖当前目标、切店、失败及明确重读。
- 对照 `resources/onedesk_ref/images_guide_current_setup.png` 的完成按钮，增大信息助手底栏主次操作按钮的最小尺寸并增加主按钮焦点样式，保留六步、草稿及原保存和复制信号。隔离预览为 `temp/setup-footer-720.png` / `960.png` / `1100.png`；缩放测试使用 Qt 逻辑坐标，尚非真实 Windows 高 DPI 屏幕验收。
- 店铺设置、复制和向导布局专项 82 项通过；`run_regression.py --changed ui.reception_shop_settings,ui.reception_shop_setup`：20 模块、307 项通过。知识库四页签、300ms 防抖、500 行及 ID 离屏冒烟通过；交付自检 FAIL 0 / WARN 2。测试使用临时 store 或 Mock，未操作真实店铺，也未验证真实自动回复或整体 1:1。既有服务端事务版本校验和节奏配置吞读错误问题仍待内容侧处理。

## 第三十六轮：旧向导保护与窄屏节奏页

- 临时 store 复现店铺信息助手打开期间父页面异步重读配置：旧向导可能覆盖重读后的新配置。现绑定打开时的店铺、页面字段及已保存基线，发生变化时阻止保存或复制，并在向导内提示保留输入；普通布尔回调失败仍保留原提示。界面核对与服务写入之间仍非原子事务。
- 回复节奏页在窄屏将状态提示与操作按钮分行，并按可用宽度给两条长复选框说明插入视觉换行、保留原始完整无障碍名称和原生勾选。320/480/1100px 离屏预览与键盘、鼠标和 1.5 倍 Qt 缩放使用模拟数据；参考截图仅支持主按钮视觉，不证明业务等价。
- 店铺向导、设置及节奏专项 93 项通过；`run_regression.py --changed ui.reception_shop_settings,ui.reception_shop_setup,ui.reception_pacing_ui`：25 模块、352 项通过。知识库四页签、300ms 防抖、500 行及 ID 冒烟通过；交付自检 FAIL 0 / WARN 2。未操作真实店铺，也未验证自动回复或完整 1:1；既有服务层事务版本校验和节奏读取错误转换默认值的限制仍在。

## 第三十七轮：商品知识复制与向导冲突提示

- 对照 `resources/onedesk_ref/images_guide_current_detail.png` 的复制入口，在商品知识详情中增加“复制内容”。只在用户点击时复制当前编辑文本，保留空白与换行；空内容不改变剪贴板，失败或回读不一致时提示。复制不保存草稿，取消仍不写数据。参考图仅证明界面存在复制入口，不证明原软件复制范围一致。
- 临时 store 复现信息助手打开后外部配置变化但父页未刷新：原保护阻止了写入，冲突提示却显示在被模态窗口遮住的父页。现向导内显示草稿保留和重读步骤，重复保存仍显示具体提示；普通读取失败保留原通用提示。
- 商品知识、向导和店铺设置专项 37 项通过；`run_regression.py --changed ui.Knowledge_ui,ui.reception_shop_settings`：34 模块、414 项通过。知识库四页签、300ms 防抖、500 行及 ID 离屏冒烟通过；交付自检 FAIL 0 / WARN 2。使用 Mock 或临时数据，未验证真实店铺自动回复或完整 1:1；现有服务层事务版本校验和节奏配置读取限制仍待内容侧处理。

## 第三十八轮：复制来源长名称与策略搜索

- 临时数据复现基础配置复制窗口的连续长店名被截断；现将复制来源按纯文本换行并置于有限高度的可滚动区域，保留完整名称及原选店、复制流程。覆盖中英文、尖括号、窗口与字体变化；Qt 1.5 倍缩放验证不等同真实高 DPI 屏幕验收。
- 对照 `resources/onedesk_ref/images_guide_current_strategy.png` 的筛选标签，在回复策略搜索框前增加固定“搜索”标签及无障碍名称；本项目仍按名称、关键词和回复内容搜索，未宣称与参考软件搜索语义相同。
- 策略与店铺复制专项 61 项通过；`run_regression.py --changed ui.reception_shop_copy,ui.reception_strategy_editor`：22 模块、306 项通过，均用 Mock、临时 store 或离屏界面。知识库四页签、300ms 防抖、500 行及 ID 冒烟通过，交付自检 FAIL 0 / WARN 2。未操作真实店铺，也未验证真实自动回复或完整 1:1。

## 第三十九轮：复制目标店铺身份提示

- 临时数据复现复制基础配置窗口中长目标店名和官方 ID 超出列表视口。为目标项增加完整名称、ID 与草稿阻止说明的 tooltip 及无障碍文本，保留 UserRole 身份、原生复选框和横向滚动。极长连续文本的系统 tooltip 仍可能超出屏幕，需通过列表横向滚动核对；未宣称已自动换行。
- 曾在离屏测试中发现单纯禁用横向滚动会藏住连续英文，自动换行又可能使超高行的复选框落到视口外；最终保留原生滚动和选择，未采用这些方案。
- 店铺复制相关专项 33 项通过；`run_regression.py --changed ui.reception_shop_copy`：18 模块、265 项通过。知识库四页签、300ms 防抖、500 行及 ID 离屏冒烟通过，交付自检 FAIL 0 / WARN 2；测试用 Mock 或临时数据，未操作真实店铺或验证自动回复。
