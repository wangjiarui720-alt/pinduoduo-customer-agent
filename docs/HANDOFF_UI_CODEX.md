# OneDesk AI 1:1 UI 重构 — Codex 交接清单

> 本文是 UI 重构方的唯一交接依据。UI 重构 agent 负责 `ui/` 与布局层；
> 内容侧（知识库数据、质量门禁、检索与回复逻辑）由另一个 agent 负责，
> 双方以本文的边界为准，越界改动会被回滚。

## 一、你的地盘

- `ui/` 全部文件（布局、导航、主题、交互）
- `app.py` 的启动与布局装配层
- 参照物：OneDesk AI 界面规格由你自行收集；本项目已有部分参考资源在
  `resources/onedesk_ref/` 与 `icon/onedesk_icons/`，可直接取用。

## 二、硬约束（违反会导致内容侧功能回退，不可接受）

1. **不得修改以下服务层文件的任何公开方法签名与语义**（可以新增方法，不能改旧的）：
   - `database/knowledge_service.py`
   - `database/chat_record_service.py`
   - `database/manual_review_service.py` 等其它 `database/` 服务
   - `core/customer_query.py`（学习质量门禁）
   - `core/reception_reply_engine.py`（原生接待检索链路）
2. **UI 必须继续通过依赖注入拿服务**：`from core.di_container import container`，
   然后 `container.get(KnowledgeService)`。不要改成在 UI 里直接实例化服务。
3. **业务逻辑不在你的范围内**：回复引擎、检索打分、学习链路、门禁都不要动。
   你要写的“逻辑”只包括界面状态管理、导航、交互。

## 三、KnowledgeUI 功能契约（重写 `ui/Knowledge_ui.py` 时必须保留）

这是刚修完的一批真实 bug，不写在这里就会被重写回去：

1. **四个页签**：产品知识 / 案例库 / 场景知识库 / 通用规则。
   除「通用规则」外都跟随左上角店铺切换；切店时只刷新当前可见页签（懒加载
   `_product_loaded` / `_cs_loaded` / `_scene_loaded` / `_base_rules_loaded`）。
2. **案例库页签**：
   - 搜索框同时匹配标题与内容、忽略大小写，**300ms 防抖**（QTimer 单发，
     不要逐键全量刷新——大店 500 行刷新约 1.5s）；
   - 过滤逻辑已抽成模块级纯函数 `filter_cs_rows(rows, keyword, limit)`，
     有独立测试 `tests/test_knowledge_cs_filter.py`，保留其签名；
   - **500 行上限**：超出只渲染前 500 行，提示行显示真实总数
     （`共 N 条，仅显示前 500 条，用搜索缩小范围`）；
   - 每行标题单元格挂 `Qt.ItemDataRole.UserRole = cs.id`，编辑/启停/删除
     **优先按 id 操作**（同店同标题有多条，按标题查会改错行）；
   - 操作列三个按钮：编辑 / **停用⇄启用** / 删除。治理坏案例以停用为主
     （可恢复），删除要有确认。
3. **通用规则页签**：全平台共享（`shop_id=0`），**不随店铺切换刷新**；
   双击行打开 `BaseRuleEditDialog` 编辑（场景 / 买家问法（`|` 分隔）/ 处理
   口径 / 启用勾选），保存走 `KnowledgeService.update_base_rule`——该服务
   已强制只允许改 `shop_id==0` 的行、空答案抛 `ValueError`，UI 捕获后用
   InfoBar 提示即可。
4. **切店时**：标签筛选下拉要重置到「全部」（旧店标签在新店不存在会显示 0 条）。
5. 单条案例的新增/编辑走现有 `CsAddEditDialog`，保存走
   `add_customer_service` / `update_customer_service`（写入侧已有买家标识掩码）。

## 四、验收（每轮改完必须全绿，两边共用同一标准）

```powershell
# 回归（15 模块 252 用例；--changed 传你改过的模块名会自动追加关联测试）
python -X utf8 scripts/run_regression.py --changed ui.Knowledge_ui

# 交付自检（10 项，FAIL 0 才算过）
python -X utf8 scripts/verify_delivery.py
```

UI 不在回归覆盖内，**必须自带 offscreen 冒烟**（现成模式）：

```python
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from core.di_container import configure_standard_services
configure_standard_services()
app = QApplication.instance() or QApplication([])
from ui.Knowledge_ui import KnowledgeUI
ui = KnowledgeUI()
ui._switch_to_cs_tab()
assert ui.cs_table.rowCount() > 0
```

改完提交前 `git status` 保持干净，提交信息写清动了哪些页面。

## 五、遇到疑似服务层问题怎么办

不要顺手修 `core/`、`database/`。在 commit message 或交接记录里写明
复现步骤与期望行为，留给内容侧处理。服务层当前基线：

- 学习门禁五重校验（`core/customer_query.py`），案例池已复扫全绿；
- 批量导入有答案侧门禁（`batch_import_customer_service`）；
- 知识检索双链路（UI 侧 `search_knowledge` 与原生接待 `_read_local_knowledge`）
  打分层共享，候选集守卫不同是有意设计，不要试图“统一”。

## 六、商用化：基础规则占位符与新用户冷启动（2026-11-04 新增）

本产品面向商用交付。通用基础规则（`knowledge_meta_entries` 表 shop_id=0）
的答案支持店铺事实占位符，**店铺事实与知识模板已分离**：

- 占位符：`{发货地}`、`{默认快递}`、`{发货时效}`
- 数据源：店铺六步基础配置 `service_profile`（`origins` / `couriers` /
  `shipping_time` 字段），存储于 `runtime/reception_shop_settings.json`
- 渲染逻辑：`core/reception_service_profile.py::render_base_rule_answer`
  —— 双检索链路（原生接待 + UI 检索）已同步接入
- **fail-closed**：被引用的事实缺失时整条规则跳过，不输出未核实的承诺

新用户上线路径（产品目标）：填六步基础配置（发货地/快递/时效等）→
表格导入案例（Excel，有答案侧门禁）→ 聊天自动学习积累 → 即刻可用，
无需逐条调试知识。

UI 侧相关：`ui/reception_shop_setup.py`（六步配置窗口）与
`ui/reception_shop_copy.py`（跨店复制）是既有入口；重写 UI 时保留这两处
功能。若需要新增「基础设置」引导页，服务层接口已就绪
（`ReceptionShopSettingsStore.get/save`），不要新建平行存储。
