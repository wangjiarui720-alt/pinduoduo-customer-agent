# Vutide 真实短信与注册流程接入：给 Codex 的任务说明

核对时间：2026-11-09。服务端已上线并通过真实手机号验证；客户端仍只有「手机号 + 密码登录」，**没有注册入口、没有发验证码**。本单只描述客户端要补的部分与服务端已确定的契约，不授权任何部署或对外公告动作。

## 一、服务端现状（已完成，本次不要改）

| 项 | 值 |
|---|---|
| 客户端用的公网入口 | `https://pdd-appeal.com/vutide-api`（`core/quota_client.py` 里的 `_DEFAULT_BASE` 已指向它，勿改） |
| 网络拓扑 | nginx `location /vutide-api/` → `http://127.0.0.1:8000/`（带前缀剥除），8000 **不对外**，只走 443 |
| 服务 | systemd `vutide-members.service`，目录 `/home/ubuntu/vutide-server`，venv 在 `venv/` |
| 环境文件 | `/home/ubuntu/vutide-server/vutide.env`（600，root:root）；含 `VUTIDE_TOKEN_SECRET`、`VUTIDE_ADMIN_KEY`、`VUTIDE_SERVER_DB`、`VUTIDE_TRIAL_DAYS`、`VUTIDE_SMS_PROVIDER=aliyun` 及 6 个阿里云变量 |
| 数据库 | `/home/ubuntu/vutide-server/data/members.sqlite3`（线上真实数据） |
| 短信通道 | 阿里云「短信认证服务」`SendSmsVerifyCode`，签名 `恒创联众`，模板 `100001`（登录/注册），已实测发出 |
| 验证码存储 | 服务端本地表 `verification_codes`：5 分钟有效、同号最多 5 次尝试、成功后即删 |

**边界**：AccessKey、Admin Key、env 内容一律不进客户端代码、不进仓库、不写进日志。客户端只需要一个 base URL。

## 二、服务端 API 契约（已完成，按此实现即可）

Base：`https://pdd-appeal.com/vutide-api`，全部 JSON（`Content-Type: application/json`）。

### 1. 发送验证码

```
POST /api/auth/request_code
{"phone": "13826122047"}
```

| 状态 | 响应 | 含义 |
|---|---|---|
| 200 | `{"ok": true}` | 已发出真实短信（计费 1 条） |
| 422 | `{"detail":[{"type":"string_pattern_mismatch",...}]}` | 手机号格式不对（必须 `^1\d{10}$`） |
| 4xx/5xx | `{"detail": "..."}` 或纯文本 | `Internal Server Error` 时说明阿里云侧失败，详见服务端日志 |

服务端内部异常会直接抛 500，**客户端必须捕获并给出可读文案**，不能白屏。

### 2. 注册（发码之后）

```
POST /api/auth/register
{"phone": "13826122047", "code": "362158", "password": "至少8位"}
```

| 状态 | 响应 | 含义 |
|---|---|---|
| 200 | `{"token": "...", "expires_at": 1794385271.70}` | 注册成功，直接可用（等价于已登录） |
| 400 | `{"detail": "code_unverified"}` | 验证码错/过期/尝试超 5 次 |
| 409 | `{"detail": "phone_registered"}` | 该手机号已注册，应引导去登录 |
| 422 | `{"detail": [...]}` | 参数不合规：`phone` 11 位、`code` 6 位、`password` 8–64 位 |

注册成功即赠送试用：`trial` 套餐 7 天、每日 50 条、可绑 1 个店铺（`quota.py` 决定，服务端已配）。

### 3. 登录（既有）

```
POST /api/auth/login
{"phone": "13826122047", "password": "..."}
```

200 返回 `{"token","expires_at"}`；401 `credentials_unverified`；403 `account_disabled`。

### 4. 其它既有接口（本次不动）

`GET /api/quota`、`POST /api/usage`、`GET /api/shops`、`POST /api/shops/bind`（超限返回 402 `shop_limit_reached`）、`DELETE /api/shops/{platform}/{shop_id}`。
Token 走 `Authorization: Bearer <token>`，有效期 72 小时。

## 三、客户端要改的地方（本轮全部工作）

### 1. `core/quota_client.py`

新增两个方法，异常语义与现有 `login()` 一致（**失败统一抛 `ValueError(detail)`，UI 直接展示**）：

- `request_code(phone) -> bool`
  - `httpx.post(_base_url() + "/api/auth/request_code", json={"phone": phone}, timeout=_REQUEST_TIMEOUT)`
  - 200 返回 True；非 200 时把 `detail` 抛成 `ValueError`；`detail` 是 list（422）时拼成一句话
  - 阿里云频控返回 500 时，抛 `ValueError("发送过于频繁，请稍后再试")`（对 500 统一这么处理，避免把英文抛给用户）
- `register(phone, code, password) -> bool`
  - 200 后与 `login()` 完全一样地落盘：写 `self._token` / `self._phone` / `self._token_expires_at`、`_save_credentials()`、`refresh_quota()`、`_notify()`
  - 409 抛 `ValueError("phone_registered")`，400 抛 `ValueError("code_unverified")`

保持现有约定：凭据写 `runtime/membership_credentials.json`（`token` / `phone` / `expires_at`），所有新方法异常安全、不打断接待线程。

### 2. `ui/membership_login.py`

在现有 `MembershipLoginDialog` 上加「注册」入口，**不要另建一套风格**（必须沿用 qfluentwidgets 的 `PrimaryPushButton` / `PushButton` / `QLineEdit` 和现有配色字号，UI 需与 OneDesk 风格一致，见项目总原则）。

建议形态（最小实现）：

- 标题下加一行「没有账号？注册」的 `PushButton`（文本按钮），点击切到「注册」态；注册态里有「返回登录」。
- 注册态字段：手机号、验证码（右侧内嵌「获取验证码」按钮）、密码（`EchoMode.Password`）。
- 「获取验证码」：
  - 先本地校验手机号 `^1\d{10}$`，不合格直接提示，不发请求；
  - 调 `quota_client().request_code(phone)`；
  - 成功立即进入 **60 秒倒计时**，按钮文案「重新发送(59s)」并 `setEnabled(False)`，到 0 恢复「获取验证码」；
  - 计时用 `QTimer`（PyQt6），对话框关闭时 `stop()`，避免野定时器。
- 「注册」按钮：校验验证码 6 位数字、密码 8–64 位，然后调 `quota_client().register(...)`；成功 `accept()`；失败把中文文案写进现有 `self.message_label`。
- 提示文案建议固定映射（不要在 UI 里出现英文 detail）：

| detail | 文案 |
|---|---|
| `phone_registered` | 该手机号已注册，请直接登录 |
| `code_unverified` | 验证码不正确或已过期，请重新获取 |
| `credentials_unverified` | 手机号或密码不正确 |
| `account_disabled` | 该账号已被停用，请联系客服 |
| 其它 / 网络异常 | 网络异常，请稍后重试 |

### 3. `app.py`

无需改动（`ensure_membership_login()` 已接好）。若注册成功后要做一次性引导，保持在 `ensure_membership_login` 返回值内，不要新增启动阻塞。

### 4. 测试

在 `tests/` 补两条不打真实网络的用例（`httpx` monkeypatch 或本地假服务）：

- `request_code` 200 → True；422/500 → 抛 `ValueError`。
- `register` 200 → 凭据文件被写入且 `logged_in()` 为 True；409/400 → 抛对应 `ValueError` 且不写凭据。

现有 `tests/test_quota_client.py`、`tests/test_membership_server.py` 不得回归失败。

## 四、验收标准（做完必须逐条核）

1. `python -m pytest tests/test_quota_client.py tests/test_membership_server.py -q` 全绿，新用例全绿。
2. 手动：启动 App → 登录框 → 点「注册」→ 填一个**未注册**手机号 → 点「获取验证码」→ 手机会收到短信（签名显示「恒创联众」）→ 按钮进入 60 秒倒计时 → 填码 + 8 位密码 → 注册成功 → 标题栏显示「剩余 50/50」。
3. 频控：同一手机号 60 秒内再点「获取验证码」，应看到「发送过于频繁，请稍后再试」而不是崩溃/英文报错。
4. 重复注册：对已注册手机号走注册流程，应提示「该手机号已注册，请直接登录」，且不写坏 `runtime/membership_credentials.json`。
5. 用刚注册的账号退出再登录，`GET /api/quota` 仍返回试用版 50/日。

可用来打真实接口的自测命令（**会真扣一条套餐包，按需少跑**）：

```bash
curl -s -X POST https://pdd-appeal.com/vutide-api/api/auth/request_code \
  -H 'Content-Type: application/json' -d '{"phone":"<未注册号码>"}'
```

## 五、不要做的事

- 不改 `server/` 下任何文件，不改服务器 env、不重启服务、不上传文件、不发更新公告（按既定要求，这两件事必须等用户明确统一指示）。
- 不把 AccessKey / Admin Key / `VUTIDE_TOKEN_SECRET` 写进仓库、客户端配置或日志。
- 不动 AI 引擎的 DeepSeek + JEV 调用方式，不动 UI 总体布局与风格（1:1 对齐 OneDesk 是既定原则）。
- 不把 `VUTIDE_MEMBERSHIP_ENFORCE` 默认值从 `0` 改掉；上线灰度由用户决定。

## 六、已知坑（省你重新踩）

1. 阿里云对同一号码有频控，短时间连发返回 `biz.FREQUENCY check frequency failed`（是对端频控，不是权限问题）。所以 60 秒倒计时必须在客户端做，服务端不做限制。
2. 服务端在 `sms.py` 里是先写库再发短信：发送失败时该条码仍会保留到过期，用户拿旧码注册会得到 `code_unverified`，属预期，不要在前端做特殊处理。
3. 线上测试库里已有两个测试账号：`13826122047`（本次真机验证用，试用版）和更早的 `13800009999`。用注册流程测这两个号会稳定返回 409，要换号。
4. `GET /api/quota` 之前的 CDN 缓存问题已由服务端 `Cache-Control: no-store` 中间件解决，客户端已有 `?_=<ms>` 破坏缓存，保留即可。
