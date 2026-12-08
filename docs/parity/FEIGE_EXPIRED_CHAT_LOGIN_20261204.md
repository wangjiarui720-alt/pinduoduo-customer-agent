# 飞鸽聊天页登录过期后的接待恢复

## 现场与原因

12 月 4 日 02:05，沫希可服饰屋仍停在飞鸽接待地址。两次账号读取都明确返回登录过期，店铺及客服与绑定一致，平台没有报告网络错误。侧栏已识别过期，接待调度仍把它列为准备中，五分钟超时后又重新准备。此时其余八家店的发送状态正常。

原来的扫码等待只接受登录页地址。飞鸽保留聊天地址时，即使店铺失效已核实，也不会进入这个分支。调度将仍在准备的店铺计入启动检查，延后其他店铺进入快速检查的时机。OneDesk 本地会话失效处理会更新店铺在线状态，参考证据为 REA 的 fnd_1。其后台调度的超时规则仍为 UNKNOWN。

## 修复与复现

侧栏与接待调度共用同一条失效证据，核对页面实例、页面身份核验轮次、店铺和客服。只有正式飞鸽接待地址、已加载的自有页面和已确认空闲的消息源可进入登录等待。该店保存值班偏好，释放准备位置。新登录仍要通过账号及消息源核验。其他店铺、旧页面、未核实的断线和发送结果待核的情况继续按原流程处理。

同一场景在旧版得到 PREPARING，在离屏客户端的修复版显示“平台登录已过期，请重新扫码登录”，开关保留、发送关闭。模拟同店重新认证后只启动一次。另覆盖不同客服、页面、平台、过期核验轮次、发送中和收到停止确认等情形。定向 44 项通过，标准相关回归 28 模块 570 项通过，交付自检 9 项中 0 失败，通知配置和部分店铺商品知识各有一项提示。测试结果与实店接待的证明分别保存。

复现输出在 `temp/feige-chat-expiry-dec04-expired-chat-red.log`。运行结果在 `temp/feige-chat-expiry-dec04-feige-expiry-three-modules-green.log`、`temp/feige-chat-expiry-dec04-feige-expired-chat-integration.log`、`temp/feige-chat-expiry-dec04-feige-expired-chat-offscreen.log` 和 `temp/feige-expired-chat-delivery-dec04.log`。

## 正式店铺结果

客户端正常重启后，02:10:59 沫希可服饰屋在保留飞鸽聊天地址时进入 LOGIN_REQUIRED。02:12:31 其余八家店全部恢复。到 02:16:12，连续观察 313 秒，已超过旧版一次 300 秒启动超时。沫希可始终等候重新登录，原接待偏好保留，发送关闭；其余八家在此次观察结束时均在运行。独立读取飞鸽仍返回 ACCOUNT_LOGIN_EXPIRED。该店实际重新登录后的新消息接待尚待本人完成平台认证。

脱敏现场记录在 `temp/feige-expired-chat-live-acceptance-dec04.jsonl`、`temp/feige-expired-chat-five-minute-watch-dec04.jsonl` 与 `temp/dy-after-expired-login-identity-dec04.log`。

2026 年 12 月 4 日后续核验。沫希可服饰屋本店在之后的正式接待中已通过账号与店铺身份核验。05:50 重启后五家抖音店均自行恢复监听。逐店只读复查可见已加载会话，详见[本次正式接待记录](UNCONFIRMED_FOLLOWING_BUYER_TURN_20261204.md)。
