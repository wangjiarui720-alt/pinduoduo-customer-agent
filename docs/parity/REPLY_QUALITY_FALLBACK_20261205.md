# 回复质量：基础问题只回兜底根因 + 商品属性数据缺口

2026-12-05。基线 `262a2f6`，工作树分支 `codex/pdd-receipt-recovery-20261026`。目标：排查「很多常见基础问题只回了兜底」的回复质量问题。

## 一、现象（生产实况取证）

`temp/channel_shop.db` 的 `reception_followup_v1` 共 69 条兜底单例，reason 分布：

| reason | 条数 | 含义 |
| --- | --- | --- |
| `answer_unclear` | **61** | 咨询内容需要人工核实 |
| `generation_unavailable` | 3 | AI 未能生成有效答复 |
| `buyer_video` | 3 | 买家发视频 |
| `image_no_text` | 2 | 图片未识别文字 |

61 条 `answer_unclear` 全是基础常见问题：`衣长是多少`、`起球吗`、`有弹力吗`、`什么时候发货`、`什么料子`、`加绒吗`、`胸围120能穿吗`、`运费呢`、`S码衣长`、`会不会起球`、`衣服有多长`、`有运费险么`…… 兜底文案清一色是「收到您的咨询。您可以补充一下具体情况，方便客服进一步核实。」（或更早的「你好」）。

## 二、根因链（CDP/代码铁证）

1. AI 对这些基础问题生成了**诚实但含「未标注 / 帮您核实」措辞**的回答——因为商品详情页/知识库里没有衣长、起球、弹力、加绒等具体属性数据，而生成规则明确「不得编造克重/成分/厘米数」。
2. `core/manual_review.py::detect_vague_reply` 命中 `VAGUE_STRONG_PATTERNS`（`帮您核实`、`未标注`、`不确定`）→ 判含糊 → `followup_reason=answer_unclear`。
3. `core/reception_reply_engine.py` 把 AI 已生成、且已通过 `_claims_unperformed_action` 动作声明检查的**非空回答强制替换**成固定兜底「收到您的咨询…」。

即：AI 本就给了相关回答，被第 3 步毁成了答非所问的兜底。这是代码缺陷，非模型能力问题。

## 三、修复（已落地 + 测试）

| 文件 | 改动 |
| --- | --- |
| `core/reception_reply_engine.py` | `answer_unclear` 分支**保留 AI 非空回答**，只有 AI 输出为空才回固定兜底；店铺配了澄清文案仍优先用店铺文案 |
| `core/reception_followup.py` | 补 `_ensure_column` schema 迁移——旧表缺 `retry_after` 列导致 `record(retry_after=…)`/`retryable()` 静默失败，二次复核在旧实例上不生效 |
| `ui/reception_fleet.py` | `_tick_restore` 挂接 `recheck_retryable_fallbacks()`（复用 5 分钟节流）+ 重理解结果日志 |
| `core/reception_auto_reply.py` | `recheck_retryable_fallbacks()` 二次复核重理解循环 |

测试：`test_reception_reply_engine` 58 项（新增 2）、`test_reception_followup` 19 项（新增 1 + 6 上一轮）、`test_reception_auto_reply` 43 项、`test_reception_fleet_ui` 70 项、综合回归 202 项，全绿零新增红。

## 四、数据侧根治（代码之外的缺口）

代码只能保证「不编造 + 诚实回答」。要让这些基础属性问题给出**具体数值答案**，必须补齐商品数据：

- **已内置事实注入**（会具体回答）：面料=涤纶（`97cc826` 面料兜底）、发货政策（`config.json::shipping_policy`：广州 / 48h / 申通）。
- **缺失、需商家补齐**：衣长、袖长、胸围、肩宽等**尺码数值**；起球、弹力、加绒、缩水等**材质工艺属性**；运费险、别针等**配件/服务**。这些数据应进商品详情页或知识库（`core/reception_reply_engine` 的 `knowledge_loader` 读的就是本店知识库）。
- 补齐前，这类问题 AI 只能诚实回「详情页未标注，帮您核实」——这是规则强制，不是 bug。

## 五、验证 / 遗留

- 代码改动需重启应用生效（`restart.bat` 优雅退出，见 e4eb5b2；勿用 `taskkill //F` 会损坏显卡导致 render_dead）。
- 重启后观察：`logs/app.log` 出现 `recheck_fallback reunderstood/recheck_fallback failed`；`answer_unclear` 单例不再以固定兜底发送，而是带 AI 诚实回答 + 仍进人工复核面板。
- 二次复核「自动重理解」已接，补发走人工面板确认（HumanFollowup）；自动裸发因无实时页面快照（`reserve_send` 新鲜度守卫依赖）未开启，避免重复打扰买家。
