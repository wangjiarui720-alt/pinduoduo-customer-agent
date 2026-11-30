# 拼多多待回复会话中的商家配置提示

优先级 P0。正式接待恢复后，店铺收到买家文字咨询，末尾紧跟平台发给商家的常见问题配置建议。会话仍有待回复倒计时。旧版先投递配置提示编号，选择买家后无法核实最新的可回复文字。

## 现场依据

- 同一店铺、客服、买家和页面下，列表末尾的 guide_merchant_tips 为 31 型，no_unreply_hint 为 1。官方历史与页面记录都显示，它直接引用同一买家前一条普通文字。平台固定说明建议商家完善常见问题配置，结构版本为 1，两个区块分别为 text 和 menu_item。没有打开配置按钮。见 temp/aged-receipt-postboot-obligations-20261130.jsonl、temp/aged-receipt-guide-shape-20261130.jsonl。
- 随后平台出现商家文字答复，官方提醒消失，原待办退场。不能认定这条答复由本软件发出，也没有补发。另一家店的售后托管卡和工单提示属于不同情况，记录中同样出现了后续商家答复。见 temp/aged-receipt-scoped-current-history-20261130.jsonl。

## 处理方式

监听器仅对已核验的商家配置提示解析直接相连的买家原文。倒计时、同店同买家、真实文字、关联编号和原问题的内容必须成立，重新读取的官方历史也要看到同一对记录。选客和发送前的页面检查复用这组约束。未知文案或结构、倒计时消失、发生人工答复、草稿未清或身份改变都不会发出该候选。普通业务规则、模型调用、去重键和发送 API 沿用现有实现。修改入口为 core/reception_pinduoduo_native_ingress.js、core/reception_pinduoduo_snapshot.js。

## 验证结果

- 在修改前备份上重放，旧版导出了提示卡编号，快照把买家咨询判为不可回复。修改后两个完整用例通过，有效记录只投递原问题一次，后续人工答复、未倒计时及错误的前序消息均在发送前被拦下。正常入口的五项定向测试中四项首次通过，剩余一项因 Node 启动超时，单独用原测试和原限时重跑通过。见 temp/aged-receipt-guide-before-20261130.log、temp/aged-receipt-guide-targeted-20261130.log、temp/aged-receipt-guide-snapshot-standalone-20261130.log。
- 使用同一 Node 引擎并为每个案例建立独立环境，101 次 JavaScript 执行涵盖监听、选客、发送前检查与收据。23 项中的 21 项通过，另两项启动真实 Qt 浏览器超时。原备份、现实现的回放见 temp/aged-receipt-guide-isolated-before-20261130.log 和 temp/aged-receipt-guide-isolated-current-20261130.log。交付自检 9 项，0 项失败，2 项配置提醒。
- 正式发送前检查和轮询每次读取本地脚本。现场四个拼多多页面在更新后均继续轮询。同一时点四店均没有常见问题配置提醒或重复机器人答复提醒仍处于倒计时。额外重放了旧观察器和新轮询的组合，只导出一次买家原问题，旧卡编号没有导出。无需为了加载此项脚本改动中断全部店铺。见 temp/aged-receipt-current-notice-counts-20261130.jsonl 和 temp/aged-receipt-guide-upgrade-20261130.log。

## 同期正式接待

在 JEV 返回 HTTP 403 期间，两家抖音店各一条本软件出站已经独立核对官方消息及候选正文，两店最近一次发送状态记录的 JEV 可用性均为 false。拼多多在本次抽查窗口的三条平台答复均核对了原问题、买家、店铺、候选正文及消息先后顺序。缺少与动作绑定的回执，按 ANSWER_PRESENT 保存。这三条均为普通接待样本。未遇到新的重复机器人提醒或常见问题配置提醒走完整个买家收件流程。见 temp/aged-receipt-second-independent-douyin-21320-20261130.jsonl、temp/aged-receipt-jev-formal-21320-20261130.json、temp/aged-receipt-later-independent-pdd-21320-20261130.jsonl。更早的慢回执见 [回执恢复记录](PDD_AGED_RECEIPT_READ_20261130.md)。

参考软件对这一具体提示类型的内部或外部处理均待实测。通过同平台、同提示和同类买家原问的双向观察后，才可判定其行为一致。

## 买家催客服回复的提醒

21:40 后另一条平台待回复记录实际指向 remind_customer_service_mall 卡。平台固定文案为“消费者催促您，请尽快回复！”，末尾带换行。页面与官方历史均显示版本 1，只有一个文字区块，直接前序为该买家原问题。本地页面省略两条记录的 is_aut，官方历史均明确为 0。此形态与常见问题配置卡分别校验。现场证据见 temp/aged-receipt-new-reminder-history-20261130.jsonl、temp/aged-receipt-service-reminder-shape-20261130.jsonl 和 temp/aged-receipt-service-reminder-flags-20261130.jsonl。

接待采用相同的原问题入队和发送前核验流程。允许页面省略自动标记的前提是官方历史能核实两条记录都为非自动消息。倒计时清除、买家或店铺不匹配、已出现商家后续答复、提示内容改变、官方标记缺失或已自动生成，都不能放行这次提示。

在发布前副本中，原来的两个用例分别复现投递卡编号与无法选客。新版专项和既有路径共 7 项、39 次隔离 JavaScript 执行通过。在项目原测试中，监听检查通过，发送检查一次启动 Node 超时，原限时单独重跑通过。21:53:57 发布已验证的两个脚本，正式读到的文件与副本逐字节一致。更新后四个拼多多页面均继续轮询。证据在 temp/service-reminder-source-20261130.json、temp/service-reminder-staged-20261130.log、temp/service-reminder-original-tests-20261130.log、temp/service-reminder-normal-focus-20261130.log 和 temp/service-reminder-current-notice-counts-20261130.jsonl。

这次正式提醒在发布前已有后续普通商家答复，倒计时已清除。按原消息与会话关联比对，本软件没有对该问题再次提交，旧待办随后以 official_signal_cleared 退出。这个实例用于核验避免重复回复，尚待新的同类待回复验证本软件实际发出和送达。见 temp/service-reminder-historical-source-20261130.jsonl 和 temp/service-reminder-post-release-comparison-20261130.json。

截至 21:50 的完整固定窗口核对了六条拼多多平台答复，见 [回执验证记录](PDD_AGED_RECEIPT_READ_20261130.md)。
