# OneDesk AI 原版 UIA 取证记录（G-5/G-9 解锁尝试）

日期：2026-11-24。方法：`scripts/onedesk_uia_dump.py`（pywinauto UIA，只读连接运行中进程，dump 控件树；全程未点击、未改配置）。原始数据：`temp/onedesk-uia/tree_main.json`。

## 取证结果：双墙阻挡

1. **强制更新墙**：主窗口为「发现新版本」模态窗——当前 2.5.4.0 → 最新 2.5.5，文案「本次更新为强制更新，需要更新后才能继续使用」，仅提供「立即更新 / 退出程序」。控件 id：ConfirmButton/CancelButton/NotesText/CurrentVersionText/NewVersionText。
2. **登录墙**：更新窗后是登录页（欢迎回来 / 账号 Edit / PasswordBox / 登录 / 记住密码 / 修改密码）。

结论：**G-5（会话分组）与 G-9（快捷回复页）的原型 UIA 取证被登录墙阻挡**——两者都需要登录后的真实数据界面。凭证不属于本地会话可获取范围，不尝试登录。

## 意外情报：2.5.5 更新说明（NotesText 全文）

> 1、轻享版新增自动转接客服、买家图片识别、添加订单备注。
> 2、商品学习失败优化
> 3、优化拼（截断，滚动条内其余内容）

对照本项目覆盖（全仓检索）：

| 原版 2.5.5 新增 | 本项目对应 | 状态 |
|---|---|---|
| 自动转接客服 | jev_decision / auto_reply_policy / reception_pdd_claim（人工接手与认领决策链） | ✅ 已有 |
| 买家图片识别 | reception_media / reception_reply_engine（图片消息识别与回复链路） | ✅ 已有 |
| 添加订单备注 | core/order_remark.py 独立模块 | ✅ 已有 |
| 商品学习失败优化 | 商品学习链路（learning/knowledge） | ✅ 已有（失败原因诊断与重试在既有验收记录中） |

**结论：原版 2.5.5 新增功能本项目全部已有对应实现，无新对标缺口。**

## G-5/G-9 的可行取证路径（更新 BLOCKED 边界）

- 前置：提供原版登录账号（用户配合），登录后 UIA dump 会话列表（G-5 分组结构与「已自动回复」判定）与快捷回复页（G-9 整页布局、分类树、导出/模版下载链接）。
- 或：跳过 UIA，以用户口述/截图描述原型行为，按描述实施（精度低，不保证 1:1）。
- 工具已就绪：pywinauto 0.6.9 已装（`.venv`），`scripts/onedesk_uia_dump.py` 可复用，登录后一条命令即可补全取证。
