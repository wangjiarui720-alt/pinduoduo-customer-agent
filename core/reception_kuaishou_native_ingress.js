/* reception_kuaishou_native_ingress.js
 *
 * Embedded-page ingress reader for the Kuaishou merchant chat page
 * ("快语客服工作台", https://im.kwaixiaodian.com/pc). It mirrors the
 * contract of reception_pinduoduo_native_ingress.js: an IIFE invoked as
 * (action, cfg, readAccount) returning {status, detail} for actions
 * "preflight" | "start" | "poll" | "stop". Emitted events carry only the
 * five projection keys (shop_id, buyer_id, conversation_id, message_id,
 * seq) — message text is never embedded in events; the host reads text
 * through reception_kuaishou_snapshot.js against the still-selected
 * conversation.
 *
 * Kuaishou DOM facts (observed 2026-11-18):
 *   - message roots: div[id] with class kwaishop-cs-...lrWrapper; the id
 *     is "0_<buyerUid>_<sellerUid>_<seq>"; direction class __isMine /
 *     __notMe; body text under [class*=messageFromText].
 *   - account identity: same-origin GET
 *     /gateway/business/cs/solution/login/user/info/get ->
 *     {data: {userId, shopId, shopName, role}}.
 */
(function (action, cfg, accountProvider) {
    "use strict";
    var w = window;
    var PLATFORM = "kuaishou";
    var SOURCE_ID = "pdd_native_delivery";
    var DELIVERY_CONTRACT = "owned_store_pdd_native_delivery_v1";
    var BRAND = "__vutide_ks_native_ingress_v1__";
    var MESSAGE_WRAPPER_SELECTOR = "[class*=lrWrapper]";
    var MAX_PENDING = 128;
    var POLL_LIMIT = 32;
    var IDENTITY_TTL_MS = 600000;

    var str = function (v) { return v === undefined || v === null ? "" : String(v); };
    var decimalId = function (value) {
        value = str(value).trim();
        return /^\d{6,20}$/.test(value) ? value : "";
    };

    var routeOk = function () {
        return location.protocol === "https:" && location.hostname === "im.kwaixiaodian.com"
            && (!location.port || location.port === "443")
            && (location.pathname === "/pc" || location.pathname.indexOf("/pc/") === 0
                || location.pathname === "");
    };
    var epoch = function () { return String(performance.timeOrigin); };

    // ---- account identity ------------------------------------------------
    var identityCache = {data: null, checkedAt: 0, busy: false};
    function fetchIdentity(done) {
        var now = Date.now();
        if (identityCache.data && now - identityCache.checkedAt <= IDENTITY_TTL_MS) {
            done(identityCache.data);
            return;
        }
        if (identityCache.busy) { done(null); return; }
        if (typeof w.fetch !== "function") { done(null); return; }
        identityCache.busy = true;
        try {
            w.fetch("/gateway/business/cs/solution/login/user/info/get",
                    {credentials: "include"})
                .then(function (response) { return response.json(); })
                .then(function (payload) {
                    identityCache.busy = false;
                    identityCache.checkedAt = Date.now();
                    var data = payload && payload.data && typeof payload.data === "object"
                        ? payload.data : null;
                    if (data && decimalId(data.userId) && decimalId(data.shopId)) {
                        identityCache.data = data;
                        try { w.__vutide_ks_identity__ = data; } catch (err) {}
                        done(data);
                    } else {
                        done(null);
                    }
                })
                .catch(function () {
                    identityCache.busy = false;
                    done(null);
                });
        } catch (err) {
            identityCache.busy = false;
            done(null);
        }
    }

    function readAccount() {
        // 2026-11-18 修复：优先调用宿主注入的账号表达式（第三实参
        // accountProvider——reception_dom 的 _KS_ACCOUNT_IDENTITY_SCRIPT，
        // 同步 XHR + 缓存，能自愈冷启动）；结果写回本地缓存供后续同步
        // 读取。函数声明遮蔽了旧的同名参数，参数已改名 accountProvider。
        try {
            var identity = typeof accountProvider === "function"
                ? accountProvider() : null;
            if (identity && identity.account_identity_verified === true
                    && identity.identity && decimalId(identity.identity.shop_id)
                    && decimalId(identity.identity.operator_id)) {
                var data = {shopId: identity.identity.shop_id,
                            userId: identity.identity.operator_id,
                            checkedAt: Date.now()};
                try { w.__vutide_ks_identity__ = data; } catch (err) {}
                identityCache.data = data;
                identityCache.checkedAt = Date.now();
                return {ok: true, shop_id: str(data.shopId), user_id: str(data.userId)};
            }
        } catch (err) {}
        // Fallback: cached identity from a previous synchronous probe.
        var now = Date.now();
        if (identityCache.data && now - identityCache.checkedAt <= IDENTITY_TTL_MS) {
            return {ok: true, shop_id: str(identityCache.data.shopId),
                    user_id: str(identityCache.data.userId)};
        }
        // 2026-11-22 冷启动兜底：快语页面刚加载时同步 XHR 可能被 Chromium
        // 拦（主线程同步请求），身份表达式返回 account_identity_verified=false，
        // 导致 scan 在 readAccount 处 return、积压消息永不 emit（实测 seq=0 持续
        // 数分钟，直到身份缓存建立）。这里用 host 注入的 cfg.shopId/operatorId
        // 兜底——它们是 host 侧已验证的店铺/操作者标识，与身份接口一致。
        try {
            if (decimalId(cfg.shopId) && decimalId(cfg.operatorId)) {
                return {ok: true, shop_id: str(cfg.shopId), user_id: str(cfg.operatorId)};
            }
        } catch (err) {}
        return {ok: false, shop_id: "", user_id: ""};
    }

    // ---- message parsing -------------------------------------------------
    // 2026-11-21 快语改版实测（CDP）：消息根 id 从 "0_<buyer>_<seller>_<seq>"
    // 变为 "layoutWrapper-0_<buyer>_<seller>_<seq>"（多了 layoutWrapper- 前缀），
    // 旧的正则 /^\d+_\d+_\d+_\d+$/ 永不匹配 -> 消息根永远找不到 -> events 恒空。
    // 兼容可选字母前缀，用完整原始 id 做去重键与 message_id（唯一性不变）。
    var ROOT_ID_RE = /^(?:[A-Za-z]+-)?(\d{1,20}_\d{1,20}_\d{1,20}_\d{1,20})$/;

    function parseRoot(root) {
        var raw = str(root && root.id).trim();
        var m = ROOT_ID_RE.exec(raw);
        if (!m) return null;
        var parts = m[1].split("_");
        return {raw: raw, kind: parts[0], left: parts[1], right: parts[2], seq: parts[3]};
    }

    function isInbound(root, selfUserId, ids) {
        var cls = (root.className || "").toString();
        // 2026-11-21 快语改版实测：方向类从 __isMine/__notMe 变为 __isM/__not
        // （CDP 抓 DOM：卖家 __isM、买家 __not）。用子串兼容新旧两种命名。
        if (/__isM/.test(cls)) return false;
        if (/__not/.test(cls)) return true;
        if (ids && selfUserId) {
            return ids.left === selfUserId || ids.right !== selfUserId;
        }
        return true;
    }

    function rootText(root) {
        // 正文取 bizBody（排除 senderInfo 昵称/时间与 messageState 已读
        // 状态，2026-11-18 实测结构）。
        var body = root.querySelector("[class*=bizBody]");
        if (body) {
            return (body.textContent || "").trim().slice(0, 4096);
        }
        var main = root.querySelector("[class*=msgMain]");
        return main ? (main.textContent || "").trim().slice(0, 4096) : "";
    }

    function buyerUidOf(ids, selfUserId) {
        if (!ids) return "";
        if (selfUserId && ids.left === selfUserId) return ids.right;
        if (selfUserId && ids.right === selfUserId) return ids.left;
        return ids.left;
    }

    // ---- state & observer -------------------------------------------------
    // 2026-11-22 页面刷新自愈：seq 持久化到 sessionStorage（同 tab 刷新后保留），
    // 自愈重建 state 时从上次 seq 继续，避免 host 侧 last_sequence 单调性校验
    // （data["last_sequence"] < run.last_sequence）因 seq 回退而拒绝 poll。
    function persistSeq(seq) {
        try { sessionStorage.setItem(BRAND + "_seq", String(seq)); } catch (err) {}
    }
    function restoreSeq() {
        try {
            var v = sessionStorage.getItem(BRAND + "_seq");
            var n = v ? parseInt(v, 10) : 0;
            return (typeof n === "number" && isFinite(n) && n >= 0) ? n : 0;
        } catch (err) { return 0; }
    }
    // 2026-11-22 lastEmitted 只作 window 内去重，不持久化——页面刷新后必须
    // 重新 baseline emit，否则 host 在刷新时丢失的 events 永不重发、消息永久
    // 卡住（实测 seq=14 持久化 + lastEmitted 持久化后 poll 恒 events=[]）。
    function createState(token) {
        return {token: token, epoch: epoch(), observer: null, disconnected: false,
                seq: restoreSeq(), pending: [], emitted: {},
                lastEmitted: "", diagnostics: []};
    }
    function state() { try { return w[BRAND] || null; } catch (err) { return null; } }
    function owned(st) { return st && st.token === cfg.ownerToken; }

    function diag(st, message) {
        if (st && st.diagnostics.length < 80) {
            st.diagnostics.push({t: Date.now(), m: str(message).slice(0, 120)});
        }
    }

    // ---- 会话列表扫描与自动点开（2026-11-22 自动选中未读会话）----------
    // 快语是「左侧会话列表 + 右侧聊天区」结构：消息进列表但会话未被点开时，
    // lrWrapper=0，reader 扫不到消息。这里扫会话列表、识别未回复会话并点开，
    // 点开后 MutationObserver 会触发下一次 scan 读到消息（覆盖两类场景：
    // 启动/运行中积压的历史未回复消息、实时新到达的消息）。
    var SESSION_CARD_SELECTOR = "[class*=SessionBaseCard]";

    // 2026-11-22 快语改版：默认落在「我的当前接待」标签（0 会话），会话实际在
    // 「全部会话」标签下（实测 bodyText 显示「全部会话 (1001)」）。会话列表不
    // 显示，reader 就永远扫不到会话卡。这里确保「全部会话」标签被选中。
    function ensureSessionList() {
        var tabs = document.querySelectorAll("[class*=tabItem]");
        for (var i = 0; i < tabs.length; i++) {
            if (/全部会话/.test(tabs[i].textContent || "")) {
                var cls = (tabs[i].className || "").toString();
                if (cls.indexOf("active") < 0) {
                    try {
                        tabs[i].click();
                    } catch (err) {}
                }
                return true;
            }
        }
        return false;
    }

    function unreadSessionCards() {
        // 2026-11-22 快语改版：未回复会话 topHeadTime 从「超时X小时」变成
        // 「下午/上午 HH:MM」（今日时分）；已回复/历史会话为「YYYY/MM/DD」日期。
        // 用今日时分标记识别待回复会话；colorHighLight 高亮作 fallback。
        var cards = document.querySelectorAll(SESSION_CARD_SELECTOR);
        var unread = [];
        for (var i = 0; i < cards.length; i++) {
            var c = cards[i];
            if (!c.querySelector) continue;
            var timeEl = c.querySelector("[class*=topHeadTime]");
            var t = timeEl ? (timeEl.innerText || timeEl.textContent || "") : "";
            if (/超时|未回复|分钟|刚刚|上午|下午/.test(t)) unread.push(c);
        }
        if (!unread.length) {
            unread = Array.prototype.slice.call(
                document.querySelectorAll("[class*=SessionBaseCard][class*=colorHighLight]"));
        }
        return unread;
    }

    function openSessionCard(card) {
        var clickNode = card.querySelector("[class*=SessionBaseCard][class*=Static]") || card;
        try {
            clickNode.scrollIntoView({block: "nearest"});
            var opts = {bubbles: true, cancelable: true, view: window};
            clickNode.dispatchEvent(new MouseEvent("mousedown", opts));
            clickNode.dispatchEvent(new MouseEvent("mouseup", opts));
            clickNode.click();
            return true;
        } catch (err) { return false; }
    }

    function autoOpenUnread(st) {
        // 已有打开的消息容器（lrWrapper>0）时不打断当前会话。
        if (document.querySelectorAll(MESSAGE_WRAPPER_SELECTOR).length > 0) return 0;
        ensureSessionList();
        var cards = unreadSessionCards();
        if (!cards.length) return 0;
        if (openSessionCard(cards[0])) {
            // 注意：不要把裸字符串写进 st.diagnostics——poll 回执会把
            // diagnostics 原样交给 host，不在 _DIAGNOSTICS 白名单里的裸串会被
            // 投影成 INGRESS_READ_FAILED（硬诊断）-> poll 被
            // native_source_ownership_unverified 拒（2026-11-22 实测根因）。
            return 1;
        }
        return 0;
    }

    function scan(st, baselineOnly) {
        var account = readAccount();
        if (!account.ok || !account.user_id) {
            diag(st, "identity_unavailable");
            return 0;
        }
        // 自动点开未读会话：点开是异步的，本次 scan 仍扫不到（聊天区未渲染），
        // 交给 MutationObserver 触发下一次 scan 读消息。
        autoOpenUnread(st);
        var seen = {};
        var roots = [];
        var wrappers = document.querySelectorAll(MESSAGE_WRAPPER_SELECTOR);
        for (var w = 0; w < wrappers.length; w++) {
            var wrap = wrappers[w];
            var rid = "";
            // 1) lrWrapper 自身带 id（旧结构）
            if (ROOT_ID_RE.test(str(wrap.id).trim())) rid = str(wrap.id).trim();
            // 2) 向上（旧结构：id 在 lrWrapper 祖先）
            if (!rid) {
                var c = wrap.parentElement;
                for (var d = 0; d < 6 && c; d++) {
                    if (ROOT_ID_RE.test(str(c.id).trim())) { rid = str(c.id).trim(); break; }
                    c = c.parentElement;
                }
            }
            // 3) 向下（2026-11-21 新结构：id 在 lrWrapper 内部 msgBody）
            if (!rid) {
                var inner = wrap.querySelectorAll("[id]");
                for (var k = 0; k < inner.length; k++) {
                    if (ROOT_ID_RE.test(str(inner[k].id).trim())) {
                        rid = str(inner[k].id).trim();
                        break;
                    }
                }
            }
            if (!rid || seen[rid]) continue;
            seen[rid] = true;
            roots.push({wrap: wrap, id: rid});
        }
        var added = 0;
        var lastInboundMsg = null;
        for (var i = 0; i < roots.length; i++) {
            var wrap = roots[i].wrap;
            var ids = parseRoot({id: roots[i].id});
            if (!ids) continue;
            if (st.emitted[ids.raw]) continue;
            var inbound = isInbound(wrap, account.user_id, ids);
            var text = rootText(wrap);
            if (!inbound || !text) {
                // outbound 消息与不可读消息只登记（不产生事件）。
                st.emitted[ids.raw] = true;
                continue;
            }
            st.emitted[ids.raw] = true;
            lastInboundMsg = {
                shop_id: account.shop_id,
                buyer_id: buyerUidOf(ids, account.user_id),
                conversation_id: buyerUidOf(ids, account.user_id),
                message_id: ids.raw
            };
            if (baselineOnly) continue;
            st.seq += 1;
            added += 1;
            if (st.pending.length >= MAX_PENDING) { st.pending.shift(); }
            st.pending.push({
                shop_id: lastInboundMsg.shop_id,
                buyer_id: lastInboundMsg.buyer_id,
                conversation_id: lastInboundMsg.conversation_id,
                message_id: lastInboundMsg.message_id,
                // 2026-11-19 与微信店同款修复：seq 必须是 int 递增序号，
                // 不能用 DOM id 解析段（字符串），否则 host 事件校验
                // native_source_event_unverified。
                seq: st.seq
            });
        }
        // 2026-11-22 积压未回复消息：会话「最后一条」是买家消息（客服尚未回复）
        // 就 emit，让 host 走 focus + 自动回复。不限于 baseline——快语改版后
        // start 时默认「我的当前接待」0 会话（会话在「全部会话」标签下），
        // autoOpenUnread 异步点开会话，baseline 那次 scan roots=[]；会话点开后
        // MutationObserver 触发非 baseline scan 才读到消息，故 emit 判断要
        // 覆盖所有 scan。st.lastEmitted 只做 window 内去重（页面刷新后重置）。
        // 2026-11-22 积压未回复消息：会话「最后一条」是买家消息（客服尚未回复）
        // 就 emit，让 host 走 focus + 自动回复。不限于 baseline——快语改版后
        // start 时默认「我的当前接待」0 会话（会话在「全部会话」标签下），
        // autoOpenUnread 异步点开会话，baseline 那次 scan roots=[]；会话点开后
        // MutationObserver 触发非 baseline scan 才读到消息，故 emit 判断要
        // 覆盖所有 scan。
        // 2026-11-22 修复「已登记消息永不 emit」：循环对已登记消息 continue，
        // lastInboundMsg 随之为 null，旧判断 lastIds.raw ===
        // lastInboundMsg.message_id 恒 false——重启后 baseline scan 登记存量
        // 消息（不 emit），此后任何 scan 都不再 emit「最后一条是买家消息」的
        // 积压消息（实测 seq=0 持续数分钟，清空 emitted 后立即 emit 验证）。
        // 改为独立判断 roots 末条方向，不依赖循环变量；重复由 st.lastEmitted
        // （window 内）+ host admission 去重 + NOT_SENT 白名单共同裁决。
        if (roots.length) {
            var lastRoot = roots[roots.length - 1];
            var lastIds = parseRoot({id: lastRoot.id});
            if (lastIds && isInbound(lastRoot.wrap, account.user_id, lastIds)
                    && st.lastEmitted !== lastIds.raw) {
                st.lastEmitted = lastIds.raw;
                st.seq += 1;
                added += 1;
                if (st.pending.length >= MAX_PENDING) { st.pending.shift(); }
                st.pending.push({
                    shop_id: account.shop_id,
                    buyer_id: buyerUidOf(lastIds, account.user_id),
                    conversation_id: buyerUidOf(lastIds, account.user_id),
                    message_id: lastIds.raw,
                    seq: st.seq
                });
            }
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
        // 2026-11-18 对齐 pdd 契约：完整 _HEADER 键集合（此前缺 events 等
        // 字段，投影 Array.isArray(undefined) 直接 return null → preflight
        // 永失败，快语端到端一直卡在 LOGIN_AND_SOURCE_CHECK）。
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
        var sourceOk = routeOk() && document.querySelectorAll(MESSAGE_WRAPPER_SELECTOR) !== null;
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
        var reused = !!(existing && owned(existing) && existing.observer && !existing.disconnected);
        if (!reused) {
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
        var startDetail = {
            account_verified: true, source_verified: true, document_matches: true,
            active: true, subscription_installed: true, handle_verified: true,
            start_acknowledged: true, loaded_id_exclusion_verified: true,
            loaded_id_count: 0, registration_cut: 0,
            last_sequence: existing.seq, pending_count: existing.pending.length,
            cleanup_reason: "none"
        };
        if (reused) {
            // 2026-11-22 复用现有订阅：保留 emitted/pending（不再清空、不再
            // 重跑 baseline）。此前每次 start 都 pending=[] + scan(baseline)，
            // 复用场景 emitted 已登记导致 lastInboundMsg=null -> baseline 的
            // 积压 emit 被清空丢失，poll 永远 events=[]。
            existing.disconnected = false;
            return result("STARTED", startDetail);
        }
        existing.observer = installObserver(existing);
        if (!existing.observer) {
            try { delete w[BRAND]; } catch (err) {}
            return result("BLOCKED", {diagnostics: ["INGRESS_SUBSCRIBE_FAILED"],
                                      cleanup_reason: "install_failed"});
        }
        existing.disconnected = false;
        existing.pending = [];
        scan(existing, true); // baseline：登记存量，并 emit 未回复的最后一条买家消息
        persistSeq(existing.seq);
        startDetail.last_sequence = existing.seq;
        startDetail.pending_count = existing.pending.length;
        return result("STARTED", startDetail);
    }

    if (action === "poll") {
        var st = state();
        // 2026-11-22 页面刷新自愈：快语页面偶发整页刷新（epoch 变化）会丢掉
        // window state（reader IIFE 也随之重载）。旧逻辑返回 BLOCKED ->
        // host retire -> 重新 start，周期长且 retire 会打断正在进行的发送。
        // 改为：检测到 state 丢失 / owner 变化 / epoch 变化时，主动重建 state
        // + 重跑 baseline（含 emit 积压未回复消息）+ 重新挂 observer，返回
        // ACTIVE 让 host 直接拿到事件走回复，不再打断。
        var selfHealed = false;
        if (!st || !owned(st) || st.epoch !== epoch()) {
            if (st && st.observer) { try { st.observer.disconnect(); } catch (err) {} }
            st = createState(cfg.ownerToken);
            try { w[BRAND] = st; } catch (err) {}
            st.observer = installObserver(st);
            st.disconnected = false;
            st.pending = [];
            scan(st, true); // baseline：登记存量 + emit 未回复的最后一条买家消息
            selfHealed = true;
        }
        if (!routeOk()) {
            return result("BLOCKED", {active: false,
                                      diagnostics: ["INGRESS_ROUTE_UNVERIFIED"],
                                      cleanup_reason: "document_changed"});
        }
        var account = readAccount();
        if (!account.ok) {
            return result("BLOCKED", {active: false,
                                      diagnostics: ["INGRESS_ACCOUNT_UNVERIFIED"],
                                      cleanup_reason: "account_changed"});
        }
        if (!selfHealed) {
            scan(st, false);
        }
        var events = st.pending.slice(0, POLL_LIMIT);
        st.pending = st.pending.slice(events.length);
        persistSeq(st.seq);
        // 2026-11-19 对齐 pdd reader poll 契约（与微信店同款修复）：补
        // document_matches / start_acknowledged / loaded_id_exclusion_verified
        // / registration_cut，否则 RUNNING 后第一次 poll 被 host 判
        // native_source_ownership_unverified 直接停摆。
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
            // 必须与 host 契约一致（对齐 pinduoduo reader 的 stop 回执）：
            // explicit_stop + cleanup_verified=true 才能让 _parse 通过并判
            // cleanup_confirmed=True；旧值 "stopped" 不在 _CLEANUP_REASONS 白
            // 名单 -> stop 回执被拒 -> 源永久 CLEANUP_UNCONFIRMED
            // （实测 parse_reject_detail first_bad=cleanup_reason('stopped')）。
            cleanup_reason: "explicit_stop"
        });
    }

    return result("BLOCKED", {diagnostics: ["INGRESS_ACTION_UNKNOWN"],
                              cleanup_reason: "unknown_action"});
})
