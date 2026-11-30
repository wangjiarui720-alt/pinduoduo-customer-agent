# 拼多多长时间待核验的发送记录

2026-11-30，正式客户端，两次正常运行分别记录。时间均为北京时间。

## 商家看到的现象

店铺收到买家图片咨询后已提交回复。在原买家的平台历史里可以找到与候选一致的商家答复，但本地仍显示发送待核验，自动接待一度进入 STOP_UNVERIFIED。历史中存在答复只能证明该会话已有答复。缺少与本次发送动作绑定的平台回执时，记录为 ANSWER_PRESENT。

## 复现和根因

在旧客户端 48088 对四个已核验的拼多多页面只读采样。在同一店铺、客服、买家、原消息及同一次页面加载下，发送记录对应的历史回查由 PENDING 转入 RECEIPT_HISTORY_TIMEOUT。没有发起新发送。现场单次简单页面读取已耗时 9 至 17 秒。旧版票据 15 秒到期，即便已连续几次等待超时也沿用此期限。商家已答复但客户端没有足够时间核对，下一项接待因而可能被推迟。

查看 temp/receipt-current-renderer-20261130.jsonl、temp/aged-receipt-pre-restart-20261130.json 和 temp/aged-receipt-state-20261130.jsonl。采集结果保留状态和时序，省略聊天正文及账号标识。

## 最小改动

- core/reception_receipts.py 只为提交已满五分钟的未决记录创建新回查票据。一般回查仍为 15 秒。新票据最多 30 秒，其中平台历史请求最多使用 24 秒。
- ui/reception_receipt_recovery.py 要求同一记录连续两次实际回查超时。取得其他结论会重置连续超时计数。页面来源、店铺和客服身份仍在回查前后核验。
- core/reception_pdd_receipt_reconcile.js 检查页面请求预算与票据期限。新票据只读取原买家的聊天历史。旧票据回调、身份变化、先后顺序不明或证据不足的记录继续保留待核验状态。

## 隔离验证

三条新增故障用例在原实现上均失败，在修复后均通过，涉及累计超时、真实 JavaScript 票据期限和回查资格。收据与恢复模块 140 项通过，和三条新用例有重合。交付自检 9 项，0 项失败，2 项既有提醒涉及通知配置和店铺商品知识。相关标准回归 26 模块 / 535 项里有一个模块失败，其 Node 子进程触发 10 秒超时。详见 temp/aged-receipt-before-20261130.log、temp/aged-receipt-targeted-20261130.log、temp/aged-receipt-closure-20261130.log、temp/aged-receipt-delivery-20261130.log 和 temp/aged-receipt-regression-20261130.log。

## 正式运行

- 原客户端在 20:56:48 核实上述图片咨询的平台已有答复，距提交约 39 分钟。另一家店的一条文字回复约 15 秒后核实。两项均发生在旧客户端退出前。
- 20:59 原客户端正常退出，九家店的接待偏好保留。21:00:51 启动新版 21320，21:07:23 五家抖音和四家拼多多自动恢复。21:15:43 在已核验的原账号实际观察到新建的 30 秒回查。待核验的更早记录中仍有消息先后关系不能证实的情况。新期限带来的整体耗时变化尚无足够样本。
- 新版运行后检查飞鸽的一条 SENT，经独立原生会话核对，原问题、买家、店铺、客服、出站消息编号、时间顺序和候选正文均匹配。采样见 temp/aged-receipt-independent-douyin-21320-20261130.jsonl。此项证明飞鸽真实发送，不属于拼多多专项的验收样本。
- 两条曾在拼多多待回复区出现的真实会话重新读取了平台历史，均已有后来的商家答复且倒计时已消失。出处见 temp/aged-receipt-scoped-current-history-20261130.jsonl。两条后来均因官方提醒消失退出待办，没有作为本软件新增出站统计。

## 验收边界

OneDesk 内部历史回查时限仍为 UNKNOWN。拼多多重复机器人答复时，DeepSeek 结合原会话生成不同答复，JEV 可用时提供建议。其服务拒绝或超时时，仍按现有发送条件处理候选。该专项的代码、真实模型调用及尚缺的线上样本详见 [重复答复验证](REPEAT_ANSWER_AND_HISTORY_LOAD_20261130.md)。

### 21:50 固定观察窗口

21:00:51 至 21:50:00 的新记录中，抖音有两条 SENT，分属两家店，均已独立核对官方出站和候选正文。四家拼多多处于接待，其中两家店合计六条提交后得到平台历史答复，六条均通过原问题、账号、买家、正文和出站先后关系的独立核对，仍按 ANSWER_PRESENT 计数。另有两条在实际提交前取消。六条从提交到核验耗时 4.8 至 36.1 秒，均未达到五分钟慢回查条件。现场实际使用新 30 秒读取的依据为 temp/aged-receipt-current-renderer-21320-20261130.jsonl。窗口证据为 temp/aged-receipt-closed-window-pdd-20261130.jsonl、temp/aged-receipt-second-independent-douyin-21320-20261130.jsonl。

针对真实 Qt 桥接直接运行隔离浏览器，正常账号最终取得 CONFIRMED / ANSWER_PRESENT，读两次，发送零次。更换账号时得到 WAIT / RECEIPT_ACCOUNT_IDENTITY_UNVERIFIED，保留发送待核验。大组回归的冷启动超时仍然保留在原记录。见 temp/aged-receipt-qt-normal-standalone-20261130.log 与 temp/aged-receipt-real-qt-20261130.log。

### 21:58 拼多多售后托管提示卡与原问题的先后关系

正式客户端提交一条普通买家文字后，平台已返回唯一一条与候选完全相同的新商家答复。买家原话与答复之间插入了售后托管提示。该卡在发送前已存在。旧客户端成功读到一页历史，仍报 RECEIPT_OUTBOUND_ORDER_UNVERIFIED。两次只读核对均见三条相邻记录，店铺、买家、方向及时间一致，每一条均有唯一编号，后条的前序编号指向前条。原始消息和客户资料仅留在业务环境。脱敏结构见 temp/service-reminder-proof-card-20261130.jsonl。

收据核验现在识别这个具体的 8 类模板 aftersales_hosting_warning_card，只用于文字原问题、候选全文一致且平台答复唯一的情况。卡片必须在发送前的基线内，包含售后商品、标题、文本和按钮字段，且平台明确标为非自动、未标记人工回复或静默。账号、方向、顺序、基线和唯一性均由原判定继续核对。核验只更新“平台已有答复”。新版直接读取同一条正式记录后得到 RECEIPT_OFFICIAL_ANSWER_PRESENT，见 temp/hosting-receipt-patched-official-20261130.jsonl。专项测试覆盖 12 种情形，同一用例在旧版本复现失败。与收据、超时诊断和 JEV 可选建议合并执行 51 项通过。交付自检 9 项，0 项失败，2 项既有配置提醒。见 temp/hosting-receipt-baseline-exact-20261130.log、temp/hosting-receipt-final-20261130.log 和 temp/hosting-receipt-delivery-20261130.log。

正式运行中，原客户端 21320 在九家店均没有待执行的发送工作时正常退出，九家接待开关均已保存。22:16 重开正式客户端 46580。21:58:43 提交的原记录在 22:22:14 由新客户端自行完成核验，状态变为 CONFIRMED / ANSWER_PRESENT，已保存平台出站编号。提交到核验历时 23 分 31 秒。同一原问题只有一次本地收据，修复期间没有人工补发或手工修改账本。此次结果证明平台中存在与草稿相同的商家答复，其发送者归属仍缺平台动作回执。见 temp/hosting-receipt-original-final-20261130.json 和 temp/hosting-receipt-runtime-20261130.jsonl。

### 重启后的稳定性观察

22:21:07 又有一家拼多多店提交了新的普通回复。官方回查一度超时，该店暂时停在发送待核验。22:33:49 正式收据自动取得出站编号，状态转为 ANSWER_PRESENT，耗时约 12 分 42 秒。重启后有一段页面恢复期，22:32 的一次采样只有 3 家就绪。22:36:46 五家抖音、四家拼多多全部自行恢复，九个已保存的接待开关均为开启。参见 temp/hosting-receipt-new-closed-20261130.json 和 temp/hosting-receipt-runtime-20261130.jsonl。这是已观察到的恢复实例，长时间稳定性和剩余历史待办仍须核验。

慢时段 191 个 Python 栈样本中，54 个停在 Path.stat，22 个停在 realpath。部分栈来自接待权限检查、店铺注册资料和页面归属读取。两次本机浏览器页面列表读取分别超过 10 秒和 15 秒。该观察还不足以证明这些文件检查是唯一瓶颈。样本见 temp/hosting-receipt-host46580-profile-20261130.txt。

22:37:06 又观察到一条拼多多官方待回复。至 22:49 的观察，其失败位于选择买家的 ACTION 阶段，状态为 REQUEST_EXPIRED，发送尚未开始。独立只读观察中，浏览器列出四个页面用时 26.31 秒，此后逐页的账号读取都在 35 秒超时。22:21:07 那条提交的正式收据仍然已经由客户端在 22:33:49 验证，本次额外独立读取没有取得可用于二次证明的页面数据。这一时段的超时早于 JEV 调用。见 temp/hosting-receipt-next-observation-20261130.jsonl。
