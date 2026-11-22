# 店铺工作区只读守卫的重入边界（仅假数据）

研究快照均未合入。工作区菜单 V8 基线 HEAD 97cc826256f838b7ec48ef206e774d0250c03cf8，UI SHA 3976987765e5d68c060c407d8613c673d03739c3f06499b86379fac5ba57deaa。scalar/ui/native_reception.py SHA 947b1507e8bf8d91a7edce2d3f896e4bf87aaf759988eac7989b8c64bda84e30；token/ui/native_reception.py SHA d89460772a0055794dd02265f318f0456dcf1be3d48f679329054081087a77e4；所有代码/诊断哈希见 SHA256.txt。

scalar 在最后一次页面读取后补核工作区代次、页面、店铺和上下文所有权；人工触发 A→分组或 A→分组→A 的两档假 Qt 复现返回 None，读取回调分别 12、20 次；在最终页读取里触发同样的选择往返时 25 次后返回 None。这只是有限输入的结果，不证明任意事件无重入。

scalar 局限：在它最后一次页面读取回调中同时阻断 QListWidget 信号并将高亮 A 静默改 B，页仍 A 且代次不变，两档仍返回 A 绑定。追加一次选择读取只会把窗口推到新的最后一个 Qt 读取，不能证明原子性。

token 研究版监听 selectionModel.currentChanged，记录单调选择版本并在返回前复核；仅阻断 QListWidget 信号的上述静默选 B，两档返回 None。进一步同时阻断 QListWidget 和 selectionModel 信号时，两档仍返回 A 绑定，说明该令牌不能覆盖所有人工重入；实际触发频率及真实辅助技术是否如此操作尚未知。此处不是已确认生产事故。token 稳定分组头、空选择、平台筛选、正常切店和嵌入设置的 2 组假数据双档测试通过，不能替代平台验收。

复现脚本必须在完整 TEMP 源码副本及 Qt 假数据隔离环境执行；快照只包含 UI 与诊断，不是可启动产品。原执行副本分别为 %TEMP%\fold-readguard-final-ps2ktag5 与 %TEMP%\fold-readguard-token-d5ykzxcx。diagnostics 中名称以 fixed 的脚本预期通过；final-page-silent 和 token-model-blocked 脚本预期非零，两个失败均是应保留的边界证据。诊断使用进程级 I/O 阻断而非操作系统级隔离。当前不建议合入任一研究版本；跨 UI/服务的身份原子性、真实辅助技术、生产数据、平台接待和送达均未验证。
