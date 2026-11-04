# OneDesk 自动回复回声：静态 REA 证据（2026-10-30）

目标 G:\客服软件\OneDesk AI.dll SHA-256 F2E6660B0BC56B60B9E4AE19C49BA561FE85821EBB0D5407EA52198EAA1902C0。复用 rea-agents CLI 6.7.0 的静态 PE/CLI 结果 temp/rea-current-20261030/auto-reply.json，证据 ID ev_9170bde9f45c7c722f3d8971f1c1168a7e95644ea3277251efe2a45cfc1bf82b。结果只读取方法结构和 IL，不加载/运行目标、登录或读取任何客户数据。工具本身报告 metadata partial，方法体含未知 call token，不能把方法名解释为完整业务语义。

UniChatAI.Services.AutoReplyService.OnChatMessage（0x060019cb）IL447 调 IsDifferentConfirmedAutomatedEcho（0x06001a14），IL452 有条件跳转；IL477 所在分支调用 RememberConfirmedAutomatedEcho（0x06001a13）。两者方法体均访问 CdpMessage 的 PlatformMessageId、ClientMessageId 和 Content。IsDifferent... 同时访问 HasDistinctAutomatedReplyIdentity，调用 ConcurrentDictionary.TryGetValue；Remember... 调 ConcurrentDictionary.AddOrUpdate。上述静态线索显示进程内存在与消息身份和自动回复回声有关的代码路径，但不能证明任何消息实际上经过该路径、两种 ID 的平台唯一性、历史或跨重启持久、以及平台发送/送达回执。

复现：对上述 JSON 解析 normalized_result.methods 中 token 0x060019cb、0x06001a13、0x06001a14 的 body.anchors 和 normalized_result.call_edges 中对应 caller_token。各方法体的 IL SHA-256 分别为 df72bb6595dbf9f23946e730470a38a81ef820ea34477ee36a7a816715e0cc10、d0c80461b63ce5410c03c981809046d33d6b3ece657d375813e04fc4fd1ae0f3、a10dd8ff436a48ff42970a9f713d9ebf8e25036e51d481c7ea844b41b0a544a7；方法 token 不适用于其他 DLL 哈希。

UNKNOWN：具体上游字段映射、不同平台回声分类条件、字段为空时行为、误判率、消息发送回执及服务端行为；不应依据上述函数名决定抑制或补发真实消息，也不据此更改现有 JEV/DeepSeek API。
