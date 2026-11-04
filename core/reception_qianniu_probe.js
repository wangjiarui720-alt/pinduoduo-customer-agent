function (cfg) {
    "use strict";
    // 千牛（淘宝/天猫）只读探测：只枚举宿主对象是否存在、有哪些方法名。
    // 绝不调用 invoke / SendSmartTipMsg，也不读任何会话内容或账号信息。
    const out = {
        schema_version: "qianniu_probe_v1",
        platform: String(cfg.platform || ""),
        route: {host: String(location.hostname || ""), path: String(location.pathname || "").slice(0, 120)},
        globals: {}, methods: {}, counts: {}, entries: [], diagnostics: []
    };
    const problem = code => { if (!out.diagnostics.includes(code)) out.diagnostics.push(code); };
    const own = (object, key) => {
        if (object === null || (typeof object !== "object" && typeof object !== "function")) return undefined;
        const descriptor = Object.getOwnPropertyDescriptor(object, key);
        return descriptor && Object.prototype.hasOwnProperty.call(descriptor, "value") ? descriptor.value : undefined;
    };
    const NAME = /^[A-Za-z_$][\w$]{0,60}$/;
    const describe = name => {
        let value;
        try { value = own(window, name); } catch (_) { value = undefined; }
        if (value === undefined || value === null) { out.globals[name] = "absent"; return; }
        out.globals[name] = typeof value;
        if (typeof value !== "object" && typeof value !== "function") return;
        try {
            out.methods[name] = Object.getOwnPropertyNames(value)
                .filter(item => NAME.test(item)).slice(0, 40);
        } catch (_) { out.methods[name] = []; }
    };
    ["imsdk", "IMSDK", "intelligentservice", "abilitycenter", "onInvokeNotify", "workbench",
     "Workbench", "qn", "QN"].forEach(describe);
    // 名字里带千牛特征的其他全局入口（页面改版时的备用线索）
    try {
        out.methods.window_candidates = Object.getOwnPropertyNames(window)
            .filter(item => /(qn|qianniu|imsdk|intelligentservice)/i.test(item) && NAME.test(item))
            .slice(0, 20);
    } catch (_) { out.methods.window_candidates = []; }
    const count = selector => {
        try { return document.querySelectorAll(selector).length; } catch (_) { return 0; }
    };
    out.counts.textarea = count("textarea");
    out.counts.contenteditable = count('[contenteditable="true"],[contenteditable=""]');
    out.counts.iframes = count("iframe,frame");
    out.counts.message_like = count('[class*="message"],[class*="msg"]');
    out.counts.session_like = count('[class*="session"],[class*="conversation"],[class*="chat-item"]');
    // 千牛的聊天面板可能藏在菜单/图标里，没有固定 URL。
    // 这里只找"看得见、文字对得上"的入口，报告它叫什么，不点击。
    // 同时统计"存在但不可见"的聊天容器和疑似聊天 iframe：工作台常把面板
    // 预挂成隐藏容器，点开图标才显示，只扫可见元素会漏掉它。
    try {
        const hint = /(聊天|接待|消息中心|会话|在线客服)/;
        const nodes = document.querySelectorAll(
            'a,button,[role="button"],[class*="menu"],[class*="nav"],[class*="tab"],[class*="icon"],[class*="entry"]');
        const seen = {};
        const hidden = {};
        const limit = Math.min(nodes.length, 5000);
        for (let index = 0; index < limit; index++) {
            const node = nodes[index];
            const text = String(node.textContent || "").replace(/\s+/g, " ").trim().slice(0, 16);
            if (!text || !hint.test(text)) continue;
            const key = text + "|" + String(node.tagName);
            const visible = node.isConnected !== false && !!node.getClientRects().length;
            if (!visible) {
                if (!hidden[key]) hidden[key] = true;
                continue;
            }
            if (out.entries.length >= 12 || seen[key]) continue;
            seen[key] = true;
            out.entries.push({
                text: text,
                tag: String(node.tagName || "").toLowerCase().slice(0, 12),
                cls: String(node.className || "").slice(0, 40)
            });
        }
        out.counts.hidden_chat = Object.keys(hidden).length;
    } catch (_) { out.entries = []; out.counts.hidden_chat = 0; }
    // 疑似聊天用的 iframe：src/name 带 chat/im/kf/service/wangwang。
    try {
        const frames = document.querySelectorAll("iframe,frame");
        let chatFrames = 0;
        const frameLimit = Math.min(frames.length, 40);
        for (let index = 0; index < frameLimit; index++) {
            const frame = frames[index];
            const mark = String(frame.getAttribute("src") || "") + " "
                + String(frame.getAttribute("name") || "") + " "
                + String(frame.getAttribute("id") || "");
            if (/(chat|wangwang|\bim\b|kf|service|message)/i.test(mark)) chatFrames += 1;
        }
        out.counts.chat_iframes = chatFrames;
    } catch (_) { out.counts.chat_iframes = 0; }
    if (!out.entries.length) problem("NO_CHAT_ENTRY_VISIBLE");
    if (!out.methods.window_candidates || !out.methods.window_candidates.length) {
        problem("NO_QIANNIU_GLOBAL_FOUND");
    }
    if (out.globals.imsdk !== "object" && out.globals.imsdk !== "function"
            && out.globals.IMSDK !== "object" && out.globals.IMSDK !== "function"
            && out.globals.intelligentservice !== "object" && out.globals.intelligentservice !== "function") {
        problem("SDK_DISPATCHER_ABSENT");
    }
    if (out.counts.iframes > 0) problem("FRAME_BOUNDARY_PRESENT");
    if (cfg.session_verified !== true) problem("SESSION_IDENTITY_UNVERIFIED");
    return out;
}
