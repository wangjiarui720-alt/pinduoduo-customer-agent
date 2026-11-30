# 拼多多托管提示后的商家答复恢复

## 真实问题与证据

2026-11-30，一条已提交超过十小时的拼多多回复一直处于 SENT_UNVERIFIED。独立官方历史中有五条相邻消息，最新回复与候选正文完全匹配，所有消息的前序编号逐条相连，账号、文档、买家和店铺均核验通过。中间依次是 apology_msg_explain_hint、apology_msg_card、aftersales_hosting_warning_card。托管提示与原问题位于发送前基线，道歉与候选回复均位于其后。见 temp/outstanding-pdd-history-20261130.jsonl。

对原提交做时间核对，商家道歉及说明晚约 0.933 秒，候选回复晚约 7.933 秒，托管提示早约 1435 秒。商家道歉为 type=0、manual_reply=1、is_aut=0 的商家答复。它不是一般系统提示。修复前常规与 aged alternate 判定均拒绝顺序证明。脱敏时间记录见 temp/outstanding-pdd-order-timing-20261130.jsonl。

## 根因与最小修改

既有 _alternate_answer 只在已隔离的原买家发送、达到历史恢复年龄、存在提交后唯一商家答复时参与确认，并按 ANSWER_PRESENT 更新原记录。该路径原本允许不同于候选草稿的有效商家答复。但 _history_notice_link 针对托管提示又要求答复正文等于原草稿，导致无法识别提交后的不同商家答复。

本轮仅从提示卡关联辅助函数移除重复的正文相等条件。常规确认入口仍先选择全文相同的候选。其他答复仍须从已有 aged alternate 入口进入，并满足原有角色、店铺、买家、原问题、非自动、人工答复标记、非静默、提交前基线、逐条前序编号、消息唯一性、时间窗口和事务比较条件。发送入口没有新增调用。本轮没有执行平台道歉、补偿或售后操作。

## 隔离与官方记录验证

新用例使用真实临时数据库、正式账本和原买家保护入口，覆盖早于提交、未来时间、自动消息、缺少商家标记、静默、错误买家、错误店铺、缺少基线、断链、字段缺失、错误模板和插入新的买家问题共十二种拒绝情形。修复前正例失败，十二种反例均保留原隔离；修复后全部通过。收据关联、持久收据和读取超时共 71 项通过。见 temp/hosting-alternate-before-20261130.log、temp/hosting-alternate-targeted-20261130.log。

修复后对同一条真实官方记录只读复查，aged alternate 得到 CONFIRMED / RECEIPT_OFFICIAL_ALTERNATE_ANSWER_PRESENT。常规精确候选仍因多条中间消息而拒绝，证明确认来自已有的商家后续答复路径。实际独立核对并未修改正式账本，正式客户端还需正常重启后自行核实。见 temp/hosting-alternate-official-20261130.jsonl。

交付自检九项，零失败，两项既有配置提醒。标准回归已启动二十一模块，报告 temp/hosting-alternate-regression-20261130.log。原源码、原关联测试与差异矩阵已备份，位置和散列在 temp/hosting-alternate-source-20261130.json。

## 正式加载与参考边界

当前宿主重启前九家店的接待偏好均开启。唯一在途标记为一家拼多多店的已暂停等待收据状态，聚焦和队列为空，can_send 为假。正常退出加载修复，原收据与业务记录保留。正式恢复及原记录核验结果继续另行记录。

OneDesk 对相同三类卡片的内部关联及历史确认条件仍为 UNKNOWN。本修复依据自有程序的源码和正式平台记录，尚不代表全部历史复核完成。

相关标准回归最终二十一模块、438 项全部通过（墙钟约 1.5 分钟）。原客户端 25944 于 23:38:13 正常退出，Qt 退出码 0，非守护线程为零；随后从 app.py 正式重开。后续同一条原收据的自动结果持续记录在 temp/hosting-alternate-runtime-20261130.jsonl。

## 正式自动恢复成功

新版正式进程 47932 于 23:39:14 起写入运行心跳，九店接待偏好均为开启。原始收据在 23:41:09 由正式恢复流程转为 CONFIRMED / ANSWER_PRESENT。原提交时间为 12:34:05，间隔 40,024 秒（11 小时 7 分 4 秒）。该原问题只有一条本地收据，原买家隔离记录已归零，平台出站编号已保存。按原问题与原买家关联的待办同步变为 completed / answer_present，并清除了派发绑定。原记录无人工改账或重发操作。此结果核实的是后续商家答复，不归因于本软件的发送动作。见 temp/hosting-alternate-original-final-20261130.json 和 temp/hosting-alternate-runtime-20261130.jsonl。

历史复核总数由十二降为十一，剩余历史项目和多店长时间稳定性继续核验。OneDesk 同条件内部规则仍未知。

23:43:44 正式心跳显示五家抖音、四家拼多多均为 RUNNING，九个保存的接待开关均开启，准备和重连为零。原收据仍为 CONFIRMED / ANSWER_PRESENT，历史复核为十一。记录见 temp/hosting-alternate-runtime-20261130.jsonl。
