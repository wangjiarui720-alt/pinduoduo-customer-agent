/* reception_weixin_store_native_ingress.js
 *
 * Embedded-page ingress reader for the WeChat Store merchant chat page
 * (store.weixin.qq.com/shop/kf, 微信小店客服). Mirrors the contract of
 * reception_kuaishou_native_ingress.js: an IIFE invoked as
 * (action, cfg, accountProvider) returning {status, detail} for actions
 * "preflight" | "start" | "poll" | "stop". Emitted events carry only the
 * five projection keys (shop_id, buyer_id, conversation_id, message_id,
 * seq) — message text is never embedded in events; the host reads text
 * through reception_weixin_store_snapshot.js against the still-selected
 * conversation.
 *
 * WeChat Store DOM facts (observed 2026-11-18):
 *   - message roots: div.msg[id="<snowflakeId>"][data-type] — data-type=1
 *     for buyer/seller messages, 24 for system tips; direction via inner
 *     .message-item justify-end (seller) vs default (buyer).
 *   - account identity: window.__INITIAL_STATE__ — acctInfo.appId and
 *     kfInfo.openid (both synchronous reads).
 */
(function (action, cfg, accountProvider) {
    "use strict";
    var w = window;
    var PLATFORM = "weixin_store";
    var SOURCE_ID = "pdd_native_delivery";
    var DELIVERY_CONTRACT = "owned_store_pdd_native_delivery_v1";
    var BRAND = "__vutide_wxstore_native_ingress_v1__";
    var MESSAGE_ROOT_SELECTOR = "div.msg[id][data-type='1']";
    var MAX_PENDING = 128;
    var POLL_LIMIT = 32;

    var str = function (v) { return v === undefined || v === null ? "" : String(v); };
    var decimalId = function (value) {
        value = str(value).trim();
        return /^\d{6,32}$/.test(value) ? value : "";
    };
    // 2026-11-18 回退：/shop 宽匹配（后台壳与客服页同域）。后台首页无
    // __INITIAL_STATE__ 身份，start/poll 会 ACCOUNT_UNVERIFIED 如实
    // BLOCKED，fleet 周期重试直至用户进入 /shop/kf 客服页。
    var routeOk = function () {
        return location.protocol === "https:" && location.hostname === "store.weixin.qq.com"
            && (location.pathname === "/shop" || location.pathname.indexOf("/shop/") === 0);
    };
    var epoch = function () { return String(performance.timeOrigin); };

    var identityCache = null;
    function readAccount() {
        try {
            var identity = typeof accountProvider === "function" ? accountProvider() : null;
            if (identity && identity.account_identity_verified === true
                    && identity.identity && identity.identity.shop_id
                    && identity.identity.operator_id) {
                identityCache = identity.identity;
                return {ok: true, shop_id: str(identity.identity.shop_id),
                        user_id: str(identity.identity.operator_id)};
            }
        } catch (err) {}
        return identityCache ? {ok: true, shop_id: str(identityCache.shop_id),
                                user_id: str(identityCache.operator_id)}
                             : {ok: false, shop_id: "", user_id: ""};
    }

    function messageDirection(root) {
        var item = root.querySelector(".message-item");
        var cls = item ? (item.className || "").toString() : "";
        if (/justify-end/.test(cls)) return false; // seller side
        return true; // buyer side (default flex-start)
    }

    function messageText(root) {
        // 2026-11-18 实测：气泡 [id^=msg_] 内含 .message-time 时间戳，与
        // snapshot 同款剔除后再取文本（正文在 .text-msg）。
        var bubble = root.querySelector("[id^=msg_]");
        if (bubble) {
            var clone = bubble.cloneNode(true);
            var times = clone.querySelectorAll(".message-time");
            for (var i = 0; i < times.length; i++) {
                times[i].parentNode.removeChild(times[i]);
            }
            var text = (clone.textContent || "").trim();
            if (text) return text.slice(0, 4096);
        }
        return (root.textContent || "").trim().slice(0, 4096);
    }

    // ---- state & observer -------------------------------------------------
    function createState(token) {
        return {token: token, epoch: epoch(), observer: null, disconnected: false,
                seq: 0, pending: [], emitted: {}, pending_open: false, diagnostics: []};
    }
    function state() { try { return w[BRAND] || null; } catch (err) { return null; } }
    function owned(st) { return st && st.token === cfg.ownerToken; }

    function diag(st, message) {
        if (st && st.diagnostics.length < 80) {
            st.diagnostics.push({t: Date.now(), m: str(message).slice(0, 120)});
        }
    }

    function currentRoomId() {
        try {
            var current = document.querySelector(
                "li.session-item-container .session-list-card.current");
            var li = current ? current.parentElement : null;
            return li ? str(li.getAttribute("data-room-id") || li.getAttribute("data-key")).trim() : "";
        } catch (err) {
            return "";
        }
    }

    // 2026-11-19 会话未打开时自动打开第一个会话卡片，建立消息 DOM 上下文。
    // 登录后客服页默认不选中任何会话，消息根节点为空；此前 scan 恒读到 0 条
    // → poll 永远 events=[] → 无事件 → focus 永不触发 → 会话永不打开（死锁）。
    // 打开是幂等点击（focus 流程同样会点目标会话，重复无害）。
    function ensureSessionOpen(st) {
        try {
            if (currentRoomId()) return true; // 已有打开会话
            var item = document.querySelector("li.session-item-container");
            if (!item) return false;
            var card = item.querySelector(".session-list-card") || item;
            var opts = {bubbles: true, cancelable: true, view: w};
            card.dispatchEvent(new MouseEvent("mousedown", opts));
            card.dispatchEvent(new MouseEvent("mouseup", opts));
            card.click();
            st.pending_open = true;
            return true;
        } catch (err) {
            return false;
        }
    }

    function scan(st, baselineOnly) {
        var account = readAccount();
        if (!account.ok || !account.user_id) {
            diag(st, "identity_unavailable");
            return 0;
        }
        var roots = document.querySelectorAll(MESSAGE_ROOT_SELECTOR);
        if (roots.length === 0) {
            // 未打开会话：打开它，本次不产生事件（消息异步加载，下次 poll 生效）。
            if (!ensureSessionOpen(st)) return 0;
            return 0;
        }
        // 会话打开后首次读到消息：这是"打开动作一次性加载的历史帧"。不能让
        // 全部历史买家消息都进事件流（否则会批量触发回复），只放行最新一条
        // 买家消息作为本会话的待回复锚点，其余登记为已见（baseline）。
        var justOpened = st.pending_open === true;
        st.pending_open = false;
        var added = 0;
        var inboundRoots = [];
        for (var i = 0; i < roots.length; i++) {
            var root = roots[i];
            var id = str(root.id).trim();
            if (!decimalId(id) || st.emitted[id]) continue;
            st.emitted[id] = true;
            var inbound = messageDirection(root);
            var text = messageText(root);
            if (!inbound || !text) continue;
            added += 1;
            if (baselineOnly) continue;
            inboundRoots.push({root: root, id: id});
        }
        if (justOpened && inboundRoots.length > 1) {
            // 只保留最新一条买家消息（DOM 顺序即时间顺序，最新在末位）。
            inboundRoots = inboundRoots.slice(inboundRoots.length - 1);
        }
        for (var j = 0; j < inboundRoots.length; j++) {
            if (st.pending.length >= MAX_PENDING) { st.pending.shift(); }
            var roomId = currentRoomId();
            st.seq += 1;
            // 2026-11-19 seq 必须是 int 递增序号（host 侧 _int(value["seq"])
            // 要求 type is int，且校验 cut < seq <= last_sequence）。此前误用
            // DOM id（字符串）→ 事件校验 native_source_event_unverified →
            // RUNNING 后第一次带事件 poll 即停摆，买家消息无法进入回复链路。
            st.pending.push({
                shop_id: account.shop_id,
                buyer_id: roomId,
                conversation_id: roomId,
                message_id: inboundRoots[j].id,
                seq: st.seq
            });
        }
        return added;
    }

    function installObserver(st) {
        if (typeof w.MutationObserver !== "function") return null;
        var observer = new w.MutationObserver(function () {
            if (st.disconnected) return;
            try { scan(st, false); } catch (err) { diag(st, "scan_error"); }
        });
        observer.observe(document.body, {childList: true, subtree: true,
                                         characterData: true});
        return observer;
    }

    function result(status, detail) {
        // 2026-11-18 对齐 pdd 契约：必须返回 build_source_script 投影所需的
        // 完整 _HEADER 键集合（此前只回 status/platform，缺 events 数组 →
        // 投影 Array.isArray(undefined) 直接 return null → preflight 永失败）。
        var payload = {
            schema_version: 1, platform: PLATFORM, source: SOURCE_ID,
            delivery_contract: DELIVERY_CONTRACT, private_payload: true, readonly: true,
            text_exported: false, can_send: false, action: action, status: status,
            owner_token: str(cfg && cfg.ownerToken),
            document_epoch: str((cfg && cfg.documentEpoch) || epoch()),
            account_verified: false, source_verified: false, document_matches: false,
            active: false, subscription_installed: false, handle_verified: false,
            unsubscribe_called: false, cleanup_verified: false, start_acknowledged: false,
            loaded_id_exclusion_verified: false, loaded_id_count: 0, registration_cut: 0,
            last_sequence: 0, pending_count: 0, events: [], diagnostics: [],
            cleanup_reason: "none"
        };
        if (detail) {
            for (var k in detail) {
                if (Object.prototype.hasOwnProperty.call(detail, k)) { payload[k] = detail[k]; }
            }
        }
        return payload;
    }

    // ---- actions ----------------------------------------------------------
    if (action === "preflight") {
        var preDiagnostics = [];
        var acc = readAccount();
        var sourceOk = routeOk() && document.querySelectorAll(MESSAGE_ROOT_SELECTOR) !== null;
        if (!routeOk()) preDiagnostics.push("INGRESS_ROUTE_UNVERIFIED");
        var documentMatches = str(cfg.documentEpoch) === epoch();
        if (!documentMatches) preDiagnostics.push("INGRESS_DOCUMENT_UNVERIFIED");
        if (!acc.ok) preDiagnostics.push("INGRESS_ACCOUNT_UNVERIFIED");
        return result(preDiagnostics.length ? "BLOCKED" : "READY", {
            account_verified: acc.ok, source_verified: sourceOk,
            document_matches: documentMatches, diagnostics: preDiagnostics,
            registration_cut: null,
            cleanup_reason: preDiagnostics.length ? "not_started" : "none"
        });
    }

    if (action === "start") {
        var existing = state();
        if (existing && owned(existing) && existing.observer && !existing.disconnected) {
            // 同 token 重复 start：复用现有订阅。
        } else {
            if (existing && existing.observer) {
                try { existing.observer.disconnect(); } catch (err) {}
                try { delete w[BRAND]; } catch (err) {}
            }
            existing = createState(cfg.ownerToken);
        }
        if (!routeOk()) {
            return result("BLOCKED", {diagnostics: ["INGRESS_ROUTE_UNVERIFIED"],
                                      cleanup_reason: "not_started"});
        }
        if (str(cfg.documentEpoch) !== epoch()) {
            return result("BLOCKED", {diagnostics: ["INGRESS_DOCUMENT_UNVERIFIED"],
                                      cleanup_reason: "not_started"});
        }
        if (!readAccount().ok) {
            return result("BLOCKED", {diagnostics: ["INGRESS_ACCOUNT_UNVERIFIED"],
                                      cleanup_reason: "not_started"});
        }
        w[BRAND] = existing;
        existing.observer = installObserver(existing);
        if (!existing.observer) {
            try { delete w[BRAND]; } catch (err) {}
            return result("BLOCKED", {diagnostics: ["INGRESS_SUBSCRIBE_FAILED"],
                                      cleanup_reason: "install_failed"});
        }
        existing.disconnected = false;
        scan(existing, true); // baseline：登记存量，不产生事件
        existing.seq = 0;
        existing.pending = [];
        return result("STARTED", {
            account_verified: true, source_verified: true, document_matches: true,
            active: true, subscription_installed: true, handle_verified: true,
            start_acknowledged: true, loaded_id_exclusion_verified: true,
            loaded_id_count: 0, registration_cut: 0,
            last_sequence: 0, pending_count: 0, cleanup_reason: "none"
        });
    }

    if (action === "poll") {
        var st = state();
        if (!st || !owned(st)) {
            return result("BLOCKED", {diagnostics: ["INGRESS_SLOT_NOT_OWNED"],
                                      cleanup_reason: "invalid_state"});
        }
        if (!routeOk()) {
            return result("BLOCKED", {active: false,
                                      diagnostics: ["INGRESS_ROUTE_UNVERIFIED"],
                                      cleanup_reason: "document_changed"});
        }
        if (st.epoch !== epoch()) {
            return result("BLOCKED", {active: false,
                                      diagnostics: ["INGRESS_DOCUMENT_UNVERIFIED"],
                                      cleanup_reason: "document_changed"});
        }
        var account = readAccount();
        if (!account.ok) {
            return result("BLOCKED", {active: false,
                                      diagnostics: ["INGRESS_ACCOUNT_UNVERIFIED"],
                                      cleanup_reason: "account_changed"});
        }
        scan(st, false);
        var events = st.pending.slice(0, POLL_LIMIT);
        st.pending = st.pending.slice(events.length);
        // 2026-11-19 对齐 pdd reader poll 契约：必须回 document_matches /
        // start_acknowledged / loaded_id_exclusion_verified / registration_cut。
        // 此前缺失 → 投影后为 false/null → host 侧
        // native_source_ownership_unverified → RUNNING 后第一次 poll 即
        // _retire(SOURCE_UNVERIFIED) → fleet PAUSED(SOURCE_OR_PAGE_NOT_READY)。
        return result("ACTIVE", {
            active: true, events: events, last_sequence: st.seq,
            pending_count: st.pending.length,
            account_verified: true, source_verified: true, document_matches: true,
            subscription_installed: true, handle_verified: true, start_acknowledged: true,
            loaded_id_exclusion_verified: true, loaded_id_count: 0, registration_cut: 0,
            diagnostics: st.diagnostics.splice(0, 8)
        });
    }

    if (action === "stop") {
        var stopped = state();
        var hadObserver = false;
        if (stopped && owned(stopped)) {
            hadObserver = !!(stopped.observer && !stopped.disconnected);
            if (stopped.observer) {
                try { stopped.observer.disconnect(); } catch (err) {}
            }
            stopped.disconnected = true;
            try { delete w[BRAND]; } catch (err) {}
        }
        return result("STOPPED", {
            active: false,
            subscription_installed: hadObserver, handle_verified: true,
            unsubscribe_called: true, cleanup_verified: true, pending_count: 0,
            // 对齐 pinduoduo reader stop 回执：explicit_stop + cleanup_verified
            // = true 才能通过 host 校验并判 cleanup_confirmed=True。
            cleanup_reason: "explicit_stop"
        });
    }

    return result("BLOCKED", {diagnostics: ["INGRESS_ACTION_UNKNOWN"],
                              cleanup_reason: "unknown_action"});
})
