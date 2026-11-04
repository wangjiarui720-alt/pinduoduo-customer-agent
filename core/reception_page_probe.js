function (cfg) {
    "use strict";
    // 只读结构探测：只统计元素数量与类名特征，绝不读取任何消息正文或账号信息。
    const out = {
        schema_version: "page_probe_v1",
        platform: String(cfg.platform || ""),
        route: {host: String(location.hostname || ""), path: String(location.pathname || "").slice(0, 120)},
        title: String(document.title || "").slice(0, 80),
        counts: {}, signatures: {}, attributes: {}, diagnostics: []
    };
    const problem = code => { if (!out.diagnostics.includes(code)) out.diagnostics.push(code); };
    const visible = node => !!node && node.isConnected !== false && node.getClientRects().length > 0;
    const all = selector => {
        try { return Array.from(document.querySelectorAll(selector)).filter(visible); }
        catch (_) { return []; }
    };
    const signature = node => {
        if (!node) return "";
        const cls = String(node.getAttribute("class") || "").split(/\s+/).filter(Boolean).slice(0, 3).join(".");
        const marks = ["data-message-id", "data-msg-id", "data-id", "role", "contenteditable"]
            .filter(name => node.hasAttribute(name));
        return (node.tagName.toLowerCase() + (cls ? "." + cls : "") + (marks.length ? "[" + marks.join(",") + "]" : "")).slice(0, 120);
    };
    const scan = (name, selectors) => {
        let best = null;
        for (const selector of selectors) {
            const nodes = all(selector);
            out.counts[name + ":" + selector] = nodes.length;
            if (nodes.length && (!best || nodes.length > best.count)) best = {selector, count: nodes.length, node: nodes[0]};
        }
        if (best) {
            out.signatures[name] = signature(best.node);
            out.attributes[name] = best.selector;
        }
        return best;
    };
    const messages = scan("message_item", ['[data-message-id]', '[data-msg-id]', '[class*="message-item"]',
        '[class*="msg-item"]', 'li[class*="message"]', '[class*="message"] [class*="content"]']);
    const scope = scan("message_scope", ['[class*="message-list"]', '[class*="messageList"]', '[class*="msg-list"]',
        '[class*="chat-list"]', '[role="log"]', '[class*="conversation"] [class*="list"]']);
    scan("composer", ['[contenteditable="true"]', "textarea", 'div[class*="editor"]', 'input[type="text"]']);
    scan("send_button", ['button[class*="send"]', '[class*="send-btn"]', '[aria-label*="发送"]', '[title*="发送"]']);
    scan("unread_badge", ['[class*="unread"]', '[class*="badge"]', '[class*="dot"]']);
    // 消息项自带哪些 id 属性，决定 profile 能不能给每条消息稳定标识
    if (messages) {
        const marks = ["data-message-id", "data-msg-id", "data-id", "id"].filter(name => messages.node.hasAttribute(name));
        out.counts["message_id_attributes"] = marks.length;
        out.signatures.message_id_attributes = marks.join(",");
        if (!marks.length) problem("MESSAGE_ID_ATTRIBUTE_MISSING");
    } else {
        problem("MESSAGE_ITEM_NOT_FOUND");
    }
    if (!scope) problem("MESSAGE_SCOPE_NOT_FOUND");
    if (!out.signatures.composer) problem("COMPOSER_NOT_FOUND");
    if (!out.signatures.send_button) problem("SEND_BUTTON_NOT_FOUND");
    if (cfg.session_verified !== true) problem("SESSION_IDENTITY_UNVERIFIED");
    return out;
}
