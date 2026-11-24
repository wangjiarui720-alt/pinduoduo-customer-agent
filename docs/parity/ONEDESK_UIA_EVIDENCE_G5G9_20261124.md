# OneDesk AI 原版 UIA 取证记录（G-5/G-9）

日期：2026-11-24。方法：`scripts/onedesk_uia_dump.py`（pywinauto UIA，只读连接运行中进程；全程未点击发送/付费类操作）。数据：`temp/onedesk-uia/tree_main.json`（未登录）、`tree_logged_in.json`（用户已登录，2.5.5）。

## 第一轮（未登录）：双墙

强制更新墙（2.5.4→2.5.5 强更窗）+ 登录墙——会话/快捷回复界面不可达。

## 第二轮（用户已登录 2.5.5）：取证成功，G-5/G-9 重判定

### 关键发现一：G-5「已自动回复」分组 = 快手工作台网页自带

WebView（im.kwaixiaodian.com）内会话列表的分组结构（SessionListGroupItem）：

1. 请在3分钟内回复 (0)
2. 已超时 (0)
3. 已回复 (0)
4. **已自动回复 (0)** ← 原 G-5「缺口」所在
5. 顶部过滤 tab：我的当前接待 / 子账号接待 / 全部会话；排序「消息时间从近到远」

即：**「已自动回复」是快手官方工作台（kwaixiaodian.com）的网页功能，不是 OneDesk 桌面壳实现**。

### 关键发现二：G-9 快捷回复 = 快手工作台网页自带

WebView 内「快捷回复」面板（tabItem-shortcut）：个人/团队列表两 tab、8 个分类折叠面板（问候语/主动提醒/直播问题/商品咨询/订单交易/物流问题/退货问题/结束语）、双击发送提示条、底部添加/上传/**导出**/模版下载（URL：`https://s.kwaixiaodian.com/rest/app/tts/cs/fastReply/exportExcel` 与 `exportExcelSample`）。同为平台官方网页功能。

### 关键发现三：WPF 侧会话列表 = 登录状态三过滤（本项目已有）

原版 WPF 会话列表（SessionList）：SessionPlatformGroup（平台分组）+ ChatSession（店铺名/登录状态/兜底徽标/「自动回复未开启，前往店铺管理」按钮）+ 三态过滤胶囊 **rbDuty 值班中(7) / rbOnline 已登录(1) / rbOffline 未登录(6)**。

本项目对应：`ui/native_reception.py` L1331 `self._session_filters = (("duty","值班中"), ...)`——**同款三态过滤已实现**；兜底徽标三态（G-1）亦已对齐。

### 关键发现四：G-2 横幅原文（文案 1:1 依据）

TopBar 下方：`Text`「会员仅剩 3 天到期，请及时续费，避免中断店铺接待。」+ `Button`「立即续费」+「联系客服」；TopBar 另有套餐/算力 96.9%/V2.5.5.0/手机号/到期时间。本项目 G-2 横幅文案已按此修正。

### 关键发现五：2.5.5 新增功能零缺口

自动转接客服 / 买家图片识别 / 添加订单备注——本项目全部已有对应实现（jev_decision、reception_media、order_remark）。

## 结论（G-5/G-9 重判定）

| 项 | 旧判定 | 新判定 |
|---|---|---|
| G-5「已自动回复」会话分组 | ⛔ BLOCKED | ✅ **已对齐**——快手工作台网页自带，本项目已嵌入同一工作台（platform_browser.py → im.kwaixiaodian.com/pc） |
| G-9 快捷回复导出/模版下载 | ⛔ BLOCKED | ✅ **已对齐**——同上 |

剩余 BLOCKED 仅：G-11 解除 fail-closed（深逆向）、G-10/G-3/G-4 真机端到端。

## 取证期间修正

- G-2 横幅文案 1:1 对齐原版（「会员仅剩 N 天到期，请及时续费，避免中断店铺接待。」）——tests/test_membership_expiry_banner 同步。
