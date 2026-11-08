# 物流工单模块设计稿（v1 供确认）

> 目标：买家提出拦截 / 改地址 / 催派等物流操作需求时，AI 自动识别并建工单，
> 员工在系统内一键跳转对应微信/QQ 群、粘贴预设话术处理，全程状态可跟踪、时效可统计。
> **本档不做自动收发消息**——微信/QQ 只被"定位并打开窗口"，发送永远由人完成。

## 1. 范围与边界

| 做 | 不做（本档） |
|---|---|
| AI 识别物流操作意图并自动建单 | 植入账号 / 协议机器人 |
| 提取订单号、快递单号、收件人、新地址等信息 | 自动在微信/QQ 输入框打字 |
| 生成群话术模板（挖槽位填充） | 自动发送任何消息 |
| 一键定位并打开 PC 微信 / QQ 的目标群窗口 | 自动读取群里的回复 |
| 工单状态跟踪与时效统计 | 双向自动闭环 |

风险边界：跳转仅使用窗口激活 + 搜索框定位（打开窗口级别），不模拟发送，
不注入协议，不碰账号——微信/QQ 只当普通软件用，零封号风险。

## 2. 数据模型

### 2.1 工单表 `runtime/logistics_tickets.sqlite3`

```sql
CREATE TABLE logistics_tickets (
    ticket_id      TEXT PRIMARY KEY,      -- LT+时间戳+随机
    created_at     REAL,                  -- 建单时间
    updated_at     REAL,
    shop_id        TEXT,                  -- 店铺
    shop_name      TEXT,
    buyer_uid      TEXT,                  -- 买家标识
    conversation_id TEXT,                 -- 会话（用于回跳买家聊天）
    request_type   TEXT,                  -- intercept/change_address/urge_dispatch/return/other
    order_id       TEXT,                  -- 平台订单号（可空，人工补）
    express_company TEXT,                 -- 快递公司（可自动推断）
    tracking_no    TEXT,                  -- 快递单号（可空，人工补）
    payload        TEXT,                  -- JSON：新地址/电话/备注等
    target_group   TEXT,                  -- 群标识，如 "wechat:中通群"（可空=未定）
    status         TEXT,                  -- pending/submitted/replied/done/cancelled
    status_history TEXT,                  -- JSON [{status,at}] 时效统计用
    operator_note  TEXT                   -- 员工备注（如快递员回复结果）
);
```

### 2.2 群配置 `runtime/logistics_groups.json`（用户可改，热生效）

```json
[
  {"name": "中通售后群", "platform": "wechat", "search_keyword": "中通售后群",
   "match_express": ["中通", "ZTO"], "match_prefix": ["7", "75"]},
  {"name": "圆通发货群", "platform": "qq", "search_keyword": "圆通发货群",
   "match_express": ["圆通", "YTO"], "match_prefix": ["YT"]}
]
```

- `search_keyword`：跳转时在微信/QQ 搜索框输入的关键字
- `match_express`：订单物流数据里的快递公司名匹配
- `match_prefix`：快递单号前缀兜底推断（单号有但快递公司字段缺失时用）

### 2.3 话术模板 `runtime/logistics_templates.json`（同 overrides 机制，热生效）

```json
{
  "intercept": "【拦截】快递单号：{tracking_no}\n收件人：{receiver_name} {receiver_phone}\n原因：买家申请拦截，请核实处理，谢谢！",
  "change_address": "【改地址】快递单号：{tracking_no}\n收件人：{receiver_name} {receiver_phone}\n新地址：{new_address}\n麻烦帮忙改一下，谢谢！",
  "urge_dispatch": "【催派】快递单号：{tracking_no}\n收件人：{receiver_name}\n买家着急，麻烦安排优先派送，谢谢！",
  "return": "【退回】快递单号：{tracking_no}\n原因：{reason}\n麻烦安排退回，谢谢！",
  "_note": "{tracking_no} 为空时显示【待补充】，员工粘贴前自行补全"
}
```

## 3. 意图识别与建单（挂在现有消息链路旁路）

### 3.1 触发位置

与安抚模块同模式：在消息入口（拼多多 `pdd_message_handler` / 抖音接收链路）
以 try/except 旁路挂载，识别失败不影响主链路。

### 3.2 识别规则（关键词 + 订单状态双重判断，避免建错单）

| 买家话术关键词 | 订单状态 | 判定 |
|---|---|---|
| 拦截、别发了、退回去、不要了（已发货） | 已发货/运输中 | intercept |
| 改地址、换个地址、地址错了、发错地方 | 任意 | change_address |
| 催派、怎么还不送、快递不动了、卡在派送 | 已到本地/派送中 | urge_dispatch |
| 退回、拒收 | 运输中 | return |
| **催发货、什么时候发** | —— | **不建物流单**（这是仓库侧，走现有咨询回复） |

关键词表放 `core/logistics_intent.py`，与平台事件词表同风格，可数据驱动扩充。

### 3.3 建单动作与买家侧回复

- 建单成功后，AI 给买家**保守回复**："您的需求已记录，工作人员马上为您核实处理"，**绝不承诺**"已拦截成功/已改好"（群里没确认前不能超承诺）
- 可配置改为"不自动回复，直接转人工提醒"（默认保守回复）
- 去重：同订单 + 同类型 24 小时内只建一单，重复提及则刷新现有工单 updated_at

### 3.4 快递公司与群匹配

1. 优先：订单物流数据的快递公司字段 → `match_express` 匹配
2. 兜底：快递单号前缀 → `match_prefix`
3. 都失败：`target_group=None`，工单面板提示"请手动选择群"

## 4. 员工操作界面（嵌入现有主窗口）

新增"物流工单"标签页：

```
┌ 物流工单 ────────────────────────────────────────────────┐
│ 筛选: [全部|待处理|已发群|已完成]  [店铺▾]  [类型▾]        │
├──────────────────────────────────────────────────────────┤
│ 🔴 拦截 · 姿兰女装 · 2小时前                              │
│    订单 2411xx88  单号 751234567890（中通）               │
│    买家: 张** 138****5678                                │
│    [复制话术] [打开中通售后群] [已发群] [完成] [取消]      │
├──────────────────────────────────────────────────────────┤
│ 🟡 改地址 · 芮依女装 · 10分钟前                           │
│    订单 2411xx92  单号 待补充（圆通?）                    │
│    新地址: 广东省广州市天河区…                            │
│    [复制话术] [选择群▾] [已发群] [完成] [取消]            │
└──────────────────────────────────────────────────────────┘
```

- 待处理排最前、按时间升序（最老的先处理）
- 状态流转按钮只显示下一步合法动作，防误操作
- 每次状态变更写 status_history（时效统计的数据源）

## 5. 群跳转技术实现（P2）

依赖：`uiautomation`（pip 新增，纯 Windows UIA，无注入）。

```
点击 [打开中通售后群]
  1. 检测微信/QQ 是否运行（进程 + 主窗口），未运行则提示
  2. 激活主窗口
  3. 发送 Ctrl+F（微信）或定位搜索框（QQ NT），输入 search_keyword
  4. 回车打开第一个匹配会话
  5. 同时话术已在剪贴板
  6. 人工 Ctrl+V + 发送（系统绝不代按发送）
```

- 搜索无结果/窗口异常 → 降级：仅复制"群名+话术"，提示人工手动找
- 微信与 QQ 窗口类名不同，分别实现 `WeChatLocator` / `QQLocator` 两个小类
- 该功能仅在本机前台触发（员工点了按钮才跑），无后台自动化

## 6. 统计闭环（接日报）

`comfort_report` 增加一段：

```
物流工单（近 7 天）：拦截 5 / 改地址 12 / 催派 30 / 退回 2
平均处理时效：建单→已发群 6.2 分钟；建单→完成 42 分钟
超 30 分钟未发群的工单：2 个（最老: 姿兰女装·拦截·3小时前）
```

## 7. 实施计划

| 阶段 | 内容 | 工作量 |
|---|---|---|
| P1 | 数据模型 + 意图识别 + 建单去重 + 工单面板（复制话术，无跳转） | ~2 天 |
| P2 | 微信/QQ 群窗口定位跳转 | ~1 天 |
| P3 | 日报统计 + 模板/关键词按真实使用打磨 | ~1 天 |

P1 上线即可用（跳转靠复制群名），P2 顺滑，P3 出数据。

## 8. 待确认的开放问题

1. **建单后买家侧**：保守回复 vs 不回复转人工？（默认保守回复）
2. **群配置**：麻烦提供实际的群名清单（微信几个/QQ几个/各对应哪家快递），我按此填初始配置
3. **订单/物流数据**：拦截类需要快递单号——现有订单进度链路能取到已发货订单的快递单号吗？取不到则员工需手工补（面板留空槽提示）
4. **多客服**：目前按单人使用设计（无操作员区分），如多人用同一系统需要加操作员字段

## 9. 实施状态（2026-11-08）

| 模块 | 状态 | 位置 |
|---|---|---|
| 意图识别（关键词+订单状态双判） | 已实现 | `core/logistics_tickets.py::detect_ticket_intent` |
| 工单存储（状态机/历史/24h 去重） | 已实现 | `core/logistics_tickets.py::LogisticsTicketStore` |
| 消息入口旁路建单（拼多多 API 链路） | 已实现 | `Channel/pinduoduo/core/pdd_message_handler.py`（P0_LOGISTICS_TICKET） |
| 原生接待链旁路建单（拼多多+抖音，双平台） | 已实现 | `core/reception_auto_reply.py::_note_message` → `create_ticket_from_text`（unittest 下默认不写库） |
| 派单字段（快递公司/单号/目标群/载荷） | 已实现（幂等迁移） | `set_logistics_info` / `assign_group` |
| 群配置匹配（match_express → match_prefix 兜底） | 已实现 | `core/logistics_dispatch.py::match_group` |
| 话术模板渲染（缺槽位填【待补充】） | 已实现 | `core/logistics_dispatch.py::render_message` |
| 时效统计（按类型/待处理老化/建单→发群耗时） | 已实现，已接日报 | `LogisticsTicketStore.stats` + `scripts/comfort_report.py` |
| 工单面板 UI（列表/按钮/状态流转） | **未实现**（UI 区并行改造中，待合流） | — |
| 微信/QQ 窗口定位跳转（uiautomation） | **未实现**（需 §8.2 群清单后联调） | — |
