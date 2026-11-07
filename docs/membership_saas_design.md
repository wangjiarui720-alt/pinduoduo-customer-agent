# Vutide Agent 会员订阅与额度体系（SaaS 化）设计稿

> 2026-11-07 初稿，待确认后按 P1 开发。
> 决策已确认：正式 SaaS 产品化；额度维度 = AI 回复条数/天 + 店铺数量；
> 超额行为 = 直接暂停接待，次日自动恢复。

## 一、架构总览

```
┌─ 客户端（现有 PyQt 软件，每个商家自己电脑跑） ─────────────┐
│  登录框(启动时) → 账号token                                │
│  会员面板(顶栏/设置页)：套餐、今日剩余AI条数、绑定店铺数    │
│  配额守卫：挂 reply_engine 生成链路（生成前查，发送后报）   │
│  店铺绑定守卫：注册会话时校验"本账号店铺数未超套餐"         │
└──────────────┬──────────────────────────────┘
               │ HTTPS (JWT)
┌──────────────▼──────────────────────────────┐
│ 服务端 FastAPI（一台云服务器即可起步）       │
│  /api/auth/*   注册/登录/刷新token          │
│  /api/quota    查询当前套餐与剩余额度       │
│  /api/usage    回复条数上报扣减（幂等）     │
│  /api/shops    店铺绑定/解绑（校验套餐上限）│
│  /api/admin    手动开通/续费/调整套餐       │
│  SQLite 起步（users/plans/subscriptions/    │
│  usage_daily/bound_shops），量起后换 PG     │
└─────────────────────────────────────────────┘
```

## 二、套餐模型（初版，价格你定）

| 套餐 | AI回复/天 | 店铺数 | 备注 |
|------|-----------|--------|------|
| 试用 | 50 | 1 | 注册即得 7 天 |
| 基础 | 300 | 2 | |
| 专业 | 1000 | 5 | 现有自用 5 店 ≈ 此档 |

- 计数口径：**DeepSeek 实际生成并准备发送的回复**（草稿拒绝、被新鲜度取消的不计；
  发送后上报，服务端按 client_message_id 幂等去重）
- 每日 0 点（客户端本地时区）重置

## 三、配额扣减流程（关键设计）

```
AI 准备自动回复
  → 本地缓存额度(启动时+每10分钟同步) 未超 → 正常生成
  → 发送成功 → POST /api/usage {client_msg_id, count:1}
       服务端幂等：同一 client_msg_id 重复上报只扣一次
  → 服务端返回 {used, limit, exhausted}
  → exhausted=true → 客户端把该账号全部店铺 fleet.pause()
       UI 显示"今日AI额度已用完，明日0点恢复；可转人工处理"
  → 次日0点：客户端本地恢复尝试 + 服务端配额自然重置
```

**离线容忍**（服务端不可达时）：
- 有最近一次同步的缓存额度 → 允许继续用"缓存剩余量"（最多宽限 2 小时）
- 超过宽限期仍连不上 → 暂停接待并显示"无法核验额度"（防白嫖优先）
- 用量上报失败的本地队列重试（最多保留 7 天）

**防作弊边界（诚实说明）**：客户端在用户自己电脑上，本地缓存窗口内存在
少量超额空间（≤2h 用量）；知识库/学习不受额度控制（只控制 AI 生成）。
小规模起步可接受，量大了再加服务端行为审计。

## 四、数据模型（服务端 SQLite 起步）

```
users            id, phone/email, password_hash, created_at, status
plans            id, name, daily_reply_limit, shop_limit, price_monthly
subscriptions    id, user_id, plan_id, starts_at, expires_at, status
usage_daily      user_id, date, ai_replies_used     (唯一键 user_id+date)
bound_shops      user_id, platform, shop_id, bound_at (唯一键 user_id+platform+shop_id)
usage_events     id, user_id, client_msg_id UNIQUE, count, created_at (幂等表)
```

## 五、客户端改造点（现有代码挂载）

| 改造 | 位置 | 说明 |
|------|------|------|
| 登录框 | 启动时 modal（参考现有 shop_login 风格） | token 存本地安全存储 |
| 会员面板 | 顶栏 user_widget（现在是"账户信息未接入"占位） | 套餐名+剩余额度+到期日 |
| 额度守卫 | `reception_reply_engine` 生成入口旁路（同安抚/物流单模式，try/except 不阻断） | exhausted 时抛配额信号 |
| 暂停接待 | 复用 `fleet.pause(all)` + UI 文案"今日AI额度已用完" | 次日自动 resume 尝试 |
| 店铺绑定 | `embedded_sessions` 注册新店时先 `POST /api/shops/bind` | 超套餐上限拒绝注册 |
| 离线队列 | `runtime/usage_outbox.jsonl` | 上报失败暂存重试 |

## 六、实施分期

- **P1（约 4-5 天）**：服务端 FastAPI + 4 个核心接口 + SQLite；客户端登录框 +
  会员面板 + 额度守卫 + 超额暂停；管理员手动开通脚本
- **P2（约 2-3 天）**：店铺绑定校验闭环 + 离线容忍 + 用量对账报表（给你看的
  后台页：各用户今日用量）
- **P3（约 3-5 天）**：支付对接（微信 Native/支付宝当面付，需你的商户资质；
  没有资质前先"转账+管理员手动开通"过渡）

## 七、你需要准备/决定的

1. **一台云服务器**（2核2G 轻量即可，~¥60-100/月；备案域名可选，先用 IP+端口）
2. **套餐价格与试用天数**（影响 plans 表初始数据）
3. **注册方式**：手机号（要短信服务，¥）还是账号密码+邀请码（免费起步推荐）
4. **支付资质**：有无个体户/公司微信商户号（决定 P3 走法）
