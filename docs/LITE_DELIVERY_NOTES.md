# Vutide Lite 交付说明（从 0 到 1 三核心模块版）

副本位置：`F:\文档\ChatGPT\多多智能客服\vutide-lite`
原软件（`pinduoduo-customer-agent`）完全未动，两者可并行使用。

## 精简后的形态

```
入口层    店铺管理 / 数据概览 / 通用基础配置(六步档案) / AI产品学习→内容导入 / 套餐 / 订单
模块一    通用基础配置：reception_shop_setup 六步 + GlobalFallbackCard + LLM/Prompt 配置
模块二    文件导入与内容提取：core/content_import.py + Knowledge_ui 导入单页
模块三    自主学习：chat_learning 自动导入（默认开启、无人值守）+ 人工回复采集桥 + 六重门禁
底座      reply_engine + fleet + knowledge_service + embedded_sessions（未动）
```

已删除：回复策略编辑器/回复范围/回复节奏/回复质检/风险复核/赔付引擎 UI/物流工单/
售后执行器/订单备注/评价恢复/商品同步任务抽屉/学习工作台/场景 Prompt 卡/关键词管理/
使用说明书页等（含 core/database 层代码与对应测试）。

## 启动方式

1. `uv sync`（或使用副本内已建好的 `.venv`）
2. `config.json` 填 DeepSeek `llm.api_key`
3. 首次运行先初始化干净库：`python -X utf8 scripts/init_fresh_database.py`（幂等）
4. `python -X utf8 app.py`（或 `start_all.bat`）
5. 软件内：六步基础配置 → 知识库页「内容导入」（txt/csv/聊天记录导出）→ 开启接待

交付自检：`python -X utf8 scripts/verify_delivery.py`（9 项，当前 8 PASS + 1 WARN，
WARN 为空库时商品知识为空，属预期；导入/学习后有数据即转 PASS）。

## 三模块闭环说明

- **通用基础配置**：六步服务档案（发货地/时效/快递/运费险/换货/补偿上限）+ 全局兜底卡
  （独立兜底 LLM）+ 模型/提示词。基础规则种子 12 条占位符模板，未填字段 fail-closed 不输出。
- **内容导入**：txt/csv/聊天记录导出文件 → 相邻问答对提取（兼容「买家:/客服:」全角冒号、
  「问题|答案」行、客服补充话术并入上一组）→ 六重质量门禁 → 入库即时可被 AI 调用；
  导入前有解析预览（多少对/拦截多少），自动掩码订单号/手机号。
- **自主学习**：默认开启、全自动无确认弹窗；人工客服在平台页面打的字经 human_replies
  采集桥写入 assistant 行，与 AI 回复同权收割学习；消费过即标记，扫描窗口不回退。

## 与原软件的关系

- 原 `pinduoduo-customer-agent` 目录、运行实例、runtime/ 均未改动。
- 副本有自己的 `.venv`、`temp/channel_shop.db`（干净库）、`runtime/`（重新生成）。
- 已知既有失败对照：全量回归中剩余 ~49 个失败文件与原目录同套件逐一对照过，
  全部为原仓库同样存在的 offscreen/环境级既有失败（fleet/pdd/douyin 族、几何 flaky），
  非本副本精简引入；副本新增/改写测试（导航/设置/导入/自动学习）全绿。

## 维护注意

- `temp/` 下 `_run_par.py`（并行回归）、`_rerun_fails.py`（失败集复跑）、
  `temp/onedesk-rea/reception-semantics-live-20261022/`（只读生命周期测试夹具）保留可复用。
- 测试纪律：ai_handler 族测试已补 `core.manual_review.enqueue_review` 隔离，
  不再向 `temp/channel_shop.db` 写人工待办污染行（已在原目录同样存在的历史问题）。
