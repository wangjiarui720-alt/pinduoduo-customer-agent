SOURCE = r'''function (cfg, action) {
    "use strict";
    // Only metadata from the two existing merchant identity endpoints crosses
    // the bridge. Credentials and complete response bodies stay in the page.
    const key = Symbol.for("vutide.pdd.avatar.v1");
    const brand = "vutide.pdd.avatar.v1";
    const response = (status, reason) => ({schema_version: 1, nonce: cfg.nonce,
        document_epoch: String(performance.timeOrigin), status, reason});
    const route = () => location.protocol === "https:" && location.hostname === "mms.pinduoduo.com" &&
        (!location.port || location.port === "443") &&
        location.pathname.replace(/\/$/, "") === "/chat-merchant/index.html" && location.href === cfg.page_url;
    const id = value => {
        if (typeof value === "number") return Number.isSafeInteger(value) && value > 0 ? String(value) : "";
        if (typeof value !== "string" || !value || value.length > 100 || value !== value.trim() ||
            /\s/.test(value) || /[\x00-\x1f\x7f]/.test(value) || /^(0|-1|unknown|null|none|undefined)$/i.test(value)) return "";
        return value;
    };
    try {
        if (!cfg || !/^[0-9a-f]{32}$/.test(cfg.nonce) || !/^[0-9a-f]{32}$/.test(cfg.session_id) ||
            id(cfg.shop_id) !== cfg.shop_id || id(cfg.user_id) !== cfg.user_id) return response("BLOCKED", "ARGUMENTS");
        const descriptor = Object.getOwnPropertyDescriptor(window, key);
        let state = descriptor && "value" in descriptor ? descriptor.value : undefined;
        if (descriptor && (!state || state.brand !== brand || !(state.requests instanceof Map))) return response("BLOCKED", "SLOT");
        if (action === "cancel") {
            const item = state && state.requests.get(cfg.nonce);
            if (item) { item.abort.abort(); clearTimeout(item.timer); state.requests.delete(cfg.nonce); }
            return response("CANCELLED", "CANCELLED");
        }
        if (!route()) return response("BLOCKED", "ROUTE");
        const epoch = String(performance.timeOrigin);
        if (action === "read") {
            const item = state && state.requests.get(cfg.nonce);
            if (!item || item.epoch !== epoch || cfg.document_epoch !== epoch || item.sid !== cfg.session_id ||
                item.shop !== cfg.shop_id || item.user !== cfg.user_id) return response("BLOCKED", "CONTEXT");
            return item.result || response("PENDING", "PENDING");
        }
        if (action !== "start" || state && state.requests.has(cfg.nonce)) return response("BLOCKED", "ARGUMENTS");
        if (!state) { state = {brand, requests: new Map()}; Object.defineProperty(window, key, {value: state, configurable: true}); }
        if (state.requests.size >= 16) return response("BLOCKED", "LIMIT");
        const item = {sid: cfg.session_id, shop: cfg.shop_id, user: cfg.user_id, epoch,
            abort: new AbortController(), timer: null, result: null};
        state.requests.set(cfg.nonce, item);
        const active = () => state.requests.get(cfg.nonce) === item && route() && String(performance.timeOrigin) === epoch;
        const fail = reason => { if (active() && !item.result) item.result = response("BLOCKED", reason); };
        item.timer = setTimeout(() => { fail("TIMEOUT"); item.abort.abort(); }, 8000);
        const post = async (url, body) => {
            const r = await fetch(url, {method: "POST", credentials: "same-origin", mode: "same-origin",
                redirect: "error", cache: "no-store", headers: {"Content-Type": "application/json"},
                body, signal: item.abort.signal});
            if (!r.ok || r.status !== 200 || r.url !== url) throw new Error("response");
            if (!r.body || typeof r.body.getReader !== "function") throw new Error("stream");
            const reader = r.body.getReader(), decoder = new TextDecoder("utf-8", {fatal: true});
            let text = "", size = 0;
            while (true) {
                const chunk = await reader.read();
                if (chunk.done) break;
                size += chunk.value.byteLength;
                if (size > 1000000) { await reader.cancel(); throw new Error("size"); }
                text += decoder.decode(chunk.value, {stream: true});
            }
            text += decoder.decode();
            const data = JSON.parse(text);
            if (!data || data.success !== true || !data.result || typeof data.result !== "object") throw new Error("schema");
            return data.result;
        };
        (async () => {
            try {
                const user = await post("https://mms.pinduoduo.com/janus/api/new/userinfo", "");
                if (!active() || id(user.id) !== cfg.user_id || id(user.mall_id) !== cfg.shop_id) { fail("IDENTITY"); return; }
                const shop = await post("https://mms.pinduoduo.com/earth/api/merchant/queryMerchantInfoByMallId", "{}");
                if (!active() || id(shop.mallId) !== cfg.shop_id) { fail("IDENTITY"); return; }
                if (typeof shop.mallLogo !== "string" || !shop.mallLogo || shop.mallLogo.length > 2048) { fail("EMPTY"); return; }
                item.result = {...response("READY", "VERIFIED"), session_id: cfg.session_id,
                    shop_id: cfg.shop_id, user_id: cfg.user_id, logo_url: shop.mallLogo};
            } catch (_) { fail("REQUEST"); }
            finally { clearTimeout(item.timer); }
        })();
        return response("STARTED", "STARTED");
    } catch (_) { return response("BLOCKED", "ERROR"); }
}
'''
