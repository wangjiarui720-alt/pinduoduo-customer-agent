function (cfg, action) {
    "use strict";
    // Official account metadata only; no customer messages or credentials are
    // read. The normal browser CORS/redirect rules apply to the one GET below.
    const URL = "https://pigeon.jinritemai.com/backstage/currentuser";
    const SLOT = Symbol.for("nativeReception.douyinShopLabel.v1");
    const BRAND = "nativeReception.douyinShopLabel.v1";
    const own = (object, key) => {
        if (!object || (typeof object !== "object" && typeof object !== "function")) return undefined;
        const descriptor = Object.getOwnPropertyDescriptor(object, key);
        return descriptor && Object.prototype.hasOwnProperty.call(descriptor, "value") ? descriptor.value : undefined;
    };
    const safeId = value => typeof value === "string" && value.length > 0 && value.length <= 256 &&
        value === value.trim() && !/^(0|-1|none|null|undefined|unknown)$/i.test(value) &&
        !/[\s\p{Cc}\p{Cf}\p{Cs}]/u.test(value);
    const apiId = value => typeof value === "string" && safeId(value) ? value :
        typeof value === "number" && Number.isSafeInteger(value) && value > 0 ? String(value) : "";
    const name = value => typeof value === "string" && value.trim().length > 0 &&
        value.trim().length <= 80 && !/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(value) ? value.trim() : "";
    const reply = (status, reason) => ({schema_version: 1, nonce: cfg && cfg.nonce,
        status, reason, document_epoch: String(performance.timeOrigin)});
    const field = (model, key) => {
        if (!model || typeof model !== "object") return undefined;
        const symbols = Object.getOwnPropertySymbols(model).filter(symbol => /mobx/i.test(String(symbol)));
        if (symbols.length !== 1) return undefined;
        const values = own(own(model, symbols[0]), "values_");
        if (!(values instanceof Map)) return undefined;
        return own(own(Map.prototype.get.call(values, key), "value_"), "storedValue");
    };
    const route = () => location.protocol === "https:" && location.hostname === "im.jinritemai.com" &&
        (!location.port || location.port === "443") &&
        location.pathname.replace(/\/$/, "") === "/pc_seller_v2/main/workspace" && location.href === cfg.page_url;
    const account = () => {
        const context = own(own(own(window, "__monaGlobalStore"), "data"), "initContextData");
        const instance = own(own(context, "Store"), "instance");
        const shop = field(instance, "shopInfo"), self = field(instance, "selfInfo");
        return {instance, shop, self, shopId: field(shop, "id"), operatorId: field(self, "id"),
            loginExpired: field(self, "loginExpired"), networkError: field(self, "networkError")};
    };
    const matches = current => route() && safeId(current.shopId) && safeId(current.operatorId) &&
        current.shopId === cfg.shop_id && current.operatorId === cfg.user_id &&
        current.loginExpired === false && current.networkError === false;
    try {
        if (!cfg || !/^[0-9a-f]{32}$/.test(cfg.nonce) || !/^[0-9a-f]{32}$/.test(cfg.session_id) ||
            !safeId(cfg.shop_id) || !safeId(cfg.user_id) || typeof cfg.page_url !== "string")
            return reply("BLOCKED", "DY_LABEL_ARGUMENTS_INVALID");
        const descriptor = Object.getOwnPropertyDescriptor(window, SLOT);
        let state = descriptor && "value" in descriptor ? descriptor.value : undefined;
        if (descriptor && (!state || own(state, "brand") !== BRAND || !(own(state, "requests") instanceof Map)))
            return reply("BLOCKED", "DY_LABEL_SLOT_UNVERIFIED");
        if (action === "cancel") {
            const item = state && Map.prototype.get.call(state.requests, cfg.nonce);
            if (item) {
                item.cancelled = true;
                item.result = null;
                item.abort.abort();
                clearTimeout(item.timeout);
                Map.prototype.delete.call(state.requests, cfg.nonce);
            }
            return reply("CANCELLED", "DY_LABEL_CANCELLED");
        }
        if (!route()) return reply("BLOCKED", "DY_LABEL_ROUTE_UNVERIFIED");
        const current = account();
        if (!matches(current)) return reply("BLOCKED", "DY_LABEL_ACCOUNT_UNVERIFIED");
        const epoch = String(performance.timeOrigin);
        if (action === "read") {
            const item = state && Map.prototype.get.call(state.requests, cfg.nonce);
            if (!item || item.epoch !== epoch || item.sessionId !== cfg.session_id ||
                item.shopId !== cfg.shop_id || item.operatorId !== cfg.user_id ||
                item.root !== current.instance || item.shop !== current.shop || item.self !== current.self ||
                cfg.document_epoch !== epoch || item.cancelled)
                return reply("BLOCKED", "DY_LABEL_CONTEXT_CHANGED");
            return item.result || reply("PENDING", "DY_LABEL_PENDING");
        }
        if (action !== "start") return reply("BLOCKED", "DY_LABEL_ARGUMENTS_INVALID");
        if (state && Map.prototype.has.call(state.requests, cfg.nonce))
            return reply("BLOCKED", "DY_LABEL_ALREADY_STARTED");
        if (!state) {
            state = {brand: BRAND, requests: new Map()};
            Object.defineProperty(window, SLOT, {value: state, configurable: true});
        }
        if (state.requests.size >= 16) return reply("BLOCKED", "DY_LABEL_REQUEST_LIMIT");
        const item = {epoch, sessionId: cfg.session_id, shopId: cfg.shop_id, operatorId: cfg.user_id,
            root: current.instance, shop: current.shop, self: current.self,
            cancelled: false, result: null, abort: new AbortController(), timeout: null};
        Map.prototype.set.call(state.requests, cfg.nonce, item);
        const active = () => !item.cancelled && Map.prototype.get.call(state.requests, cfg.nonce) === item &&
            String(performance.timeOrigin) === epoch;
        const fail = reason => { if (active() && !item.result) item.result = reply("BLOCKED", reason); };
        item.timeout = setTimeout(() => { fail("DY_LABEL_REQUEST_TIMEOUT"); item.abort.abort(); }, 8000);
        (async () => {
            try {
                const response = await fetch(URL, {method: "GET", mode: "cors", credentials: "include",
                    redirect: "error", cache: "no-store", signal: item.abort.signal});
                if (!active()) return;
                if (!response.ok || response.status !== 200 || response.url !== URL ||
                    !/application\/json/i.test(response.headers.get("content-type") || "")) {
                    fail("DY_LABEL_RESPONSE_UNVERIFIED"); return;
                }
                const body = await response.json();
                if (!active()) return;
                if (own(body, "code") !== 0) { fail("DY_LABEL_RESPONSE_UNVERIFIED"); return; }
                const data = own(body, "data"), after = account();
                if (!matches(after) || after.instance !== item.root || after.shop !== item.shop ||
                    after.self !== item.self) { fail("DY_LABEL_CONTEXT_CHANGED"); return; }
                // The two owned-page currentuser observations on 2026-10-23
                // independently matched current selfInfo.id to ToutiaoId.
                // SubToutiaoId was different; it is not an alternate ID here.
                const shopId = apiId(own(data, "ShopId")), operatorId = apiId(own(data, "ToutiaoId"));
                const shopName = name(own(data, "ShopName"));
                if (shopId !== cfg.shop_id || operatorId !== cfg.user_id) {
                    fail("DY_LABEL_OFFICIAL_IDENTITY_MISMATCH"); return;
                }
                if (!shopName) { fail("DY_LABEL_NAME_INVALID"); return; }
                item.result = {...reply("READY", "DY_LABEL_OFFICIAL_VERIFIED"), success: true,
                    identity_verified: true, platform: "douyin", session_id: cfg.session_id,
                    shop_id: shopId, user_id: operatorId, shop_name: shopName,
                    identity_source: "douyin_currentuser_v1"};
            } catch (_) { fail("DY_LABEL_REQUEST_FAILED"); }
            finally { clearTimeout(item.timeout); }
        })();
        return reply("STARTED", "DY_LABEL_REQUEST_STARTED");
    } catch (_) { return reply("BLOCKED", "DY_LABEL_READ_FAILED"); }
}
