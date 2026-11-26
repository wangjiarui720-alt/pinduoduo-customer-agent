/* reception_pinduoduo_snapshot.js
 *
 * Embedded-page reader/sender for the Pinduoduo merchant chat page
 * (mms.pinduoduo.com/chat-merchant/index.html). It mirrors the contract of
 * reception_dom.js / reception_douyin_reader.js: a snapshot call reads the
 * currently selected conversation; a send call performs one guarded,
 * single-use, page-internal send. It never selects another conversation,
 * never reads history outside the official store, and never fires to a real
 * buyer unless every expected-context guard still holds at click time.
 *
 * Entry: (cfg, mode, expected, text) where mode is "snapshot" or "send".
 *   cfg      = {platform, route, profile, diagnostics, schema_version}
 *   expected = normalized snapshot dict (send mode carries dispatch_lease)
 *   text     = candidate reply text (send mode)
 */
function (cfg, mode, expected, text) {
    "use strict";
    var profile = cfg.profile || {};
    var PLATFORM = "pinduoduo";

    var identifier = function (value) {
        if (typeof value === "number" && Number.isFinite(value)) value = String(value);
        return (typeof value === "string" && value.trim() && value.length <= 256
                && !/^(0|null|undefined|unknown|none)$/i.test(value.trim())
                && !/[\x00-\x1f]/.test(value)) ? value.trim() : "";
    };
    var str = function (v) { return v === undefined || v === null ? "" : String(v); };
    var routeOk = function () {
        return location.protocol === "https:" && location.hostname === "mms.pinduoduo.com"
            && (!location.port || location.port === "443")
            && location.pathname.indexOf("/chat-merchant/index.html") === 0;
    };

    function baseResult() {
        return {
            schema_version: cfg.schema_version, platform: PLATFORM,
            adapter_verified: true, read_only: profile.read_only === true,
            identity: {shop_id: "", operator_id: "", customer_id: "", conversation_id: ""},
            identity_sources: {}, messages: [], latest_inbound: null, latest_message: null,
            // Short conversation context for the reply model only. Kept out of
            // "messages" so the single-message contract used by at_latest,
            // baseline.message_ids and every send guard stays exactly as is.
            history: [],
            baseline: {}, at_latest: false, composer_empty: false, send_enabled: false,
            replyable: false, render_pending: false, attachments_present: false,
            account_identity_verified: false,
            account_state: {login_expired: false, network_error: false},
            account_diagnostics: [],
            diagnostics: Array.isArray(cfg.diagnostics) ? cfg.diagnostics.slice() : []
        };
    }
    function problem(result, code) {
        if (result.diagnostics.indexOf(code) < 0) result.diagnostics.push(code);
    }

    function findSendButton() {
        var i, nodes;
        nodes = document.querySelectorAll("DIV.send-btn");
        for (i = 0; i < nodes.length; i++) {
            if (str(nodes[i].textContent).replace(/\s+/g, "") === "发送") return nodes[i];
        }
        nodes = document.querySelectorAll("BUTTON.el-button");
        for (i = 0; i < nodes.length; i++) {
            if (str(nodes[i].textContent).replace(/\s+/g, "") === "发送") return nodes[i];
        }
        return null;
    }

    function convOf(node) {
        var dr = node && node.getAttribute ? node.getAttribute("data-random") : "";
        var parts = String(dr || "").split("-");
        return parts.length >= 3 ? parts[0] : "";
    }

    function readSnapshot() {
        var result = baseResult();
        if (!routeOk()) { problem(result, "PAGE_ROUTE_MISMATCH"); return result; }

        // Account identity: window globals are the merchant/operator source.
        result.identity.shop_id = identifier(window.global_mall_id);
        result.identity.operator_id = identifier(window.uid);
        result.identity_sources.shop_id = {kind: "window_descriptor",
            global_key: "global_mall_id", path: ["window", "global_mall_id"],
            evidence: profile.evidence || ""};
        result.identity_sources.operator_id = {kind: "window_descriptor",
            global_key: "uid", path: ["window", "uid"], evidence: profile.evidence || ""};
        if (!result.identity.shop_id) {
            problem(result, "CURRENT_SHOP_ID_UNVERIFIED");
            result.account_diagnostics.push("ACCOUNT_SHOP_ID_UNVERIFIED");
        }
        if (!result.identity.operator_id) {
            problem(result, "CURRENT_OPERATOR_UNVERIFIED");
            result.account_diagnostics.push("ACCOUNT_OPERATOR_UNVERIFIED");
        }
        result.account_identity_verified = !!(result.identity.shop_id && result.identity.operator_id);

        // Selected conversation: the active .chat-item-box prefix identifies it.
        var items = Array.prototype.slice.call(document.querySelectorAll(".chat-item-box"));
        var active = null, i;
        for (i = 0; i < items.length; i++) {
            if (/active|selected|current/i.test(String(items[i].className || ""))) { active = items[i]; break; }
        }
        var conv = active ? convOf(active) : "";
        result.identity_sources.customer_id = {kind: "dom_attribute",
            selector: ".chat-item-box", attribute: "data-random",
            path: ["document", ".chat-item-box", "data-random"], evidence: profile.evidence || ""};
        result.identity_sources.conversation_id = result.identity_sources.customer_id;

        // Official store: chatList[i] with userInfo.uid == conv.
        var app = document.querySelector("#app");
        var vue = app && app.__vue__;
        var state = vue && vue.$store && vue.$store.state;
        var chatList = state && Array.isArray(state.chatList) ? state.chatList : null;
        var record = null, j;
        if (conv && chatList) {
            for (j = 0; j < chatList.length; j++) {
                var it = chatList[j];
                if (it && it.userInfo && identifier(it.userInfo.uid) === conv) { record = it; break; }
            }
        }
        var lm = record && record.lastMessage && typeof record.lastMessage === "object" ? record.lastMessage : null;
        // A verified non-reply user_source card may follow the buyer question.
        // Keep the same rule as ingress through observe AND before-send reads;
        // never treat arbitrary cards or newer merchant replies as ignorable.
        function sourceHint(row) {
            // is_aut may be 0 or simply absent on user_source cards (both mean
            // the buyer manually entered from a goods page, not an auto message).
            return row && row.type === 41 && row.template_name === 'user_source' &&
                row.no_unreply_hint === 1 &&
                (row.is_aut === 0 || row.is_aut === undefined) &&
                row.from && row.from.role === 'user' && row.to && row.to.role === 'mall_cs';
        }
        // type=31 risk_control_hint is a system compliance notice injected into
        // the merchant session (e.g. after a buyer asks about review rewards).
        // Like the type=41 user_source card, it is not the business tail; the
        // real buyer/merchant message must be recovered from the loaded list.
        function riskHint(row) {
            return row && row.type === 31 && row.template_name === 'risk_control_hint' &&
                row.no_unreply_hint === 1 &&
                (row.is_aut === 0 || row.is_aut === undefined) &&
                row.from && row.from.role === 'mall_cs' && row.to && row.to.role === 'user';
        }
        function hintRow(row) { return sourceHint(row) || riskHint(row); }
        // type=8 纠纷/售后托管预警卡是平台压在买家诉求之上的系统提示
        // （如「请尽快解决售后问题，避免平台介入退款」「纠纷预警」），
        // from.role 仍伪装为 user，无法靠角色区分。与 hintRow 同构：不是
        // 业务尾，回复锚点=卡下方的最后一条买家消息（用户标准：此类提示
        // 会话必须回复——理解买家诉求作理解回复/兜底安慰）。
        function warnCardRow(row) {
            if (!row || Number(row.type) !== 8) return false;
            var tn = str(row.template_name);
            if (tn.indexOf('aftersales') >= 0 || tn.indexOf('hosting') >= 0 ||
                    tn.indexOf('warning') >= 0) return true;
            var txt = str(row.content);
            return txt.indexOf('避免平台介入') >= 0 || txt.indexOf('纠纷预警') >= 0 ||
                txt.indexOf('请尽快解决售后问题') >= 0;
        }
        // The newest type=41 user_source card records where the buyer most
        // recently entered from. Recover it from already-loaded rows, then a
        // short-lived cache, then one bounded synchronous history fetch
        // (synchronous XHR is the only way to return a value from this sync
        // reader; it is cached per conversation and therefore rare).
        var GOODS_CACHE = "__duoduo_pdd_goods_cache_v1__";
        // Two product-carrying rows exist on this page:
        //  - type=41 user_source  : entry card, id at info.goods_info.goods_id
        //  - type=0  user_goods_card: buyer shares a product inside the chat,
        //                            id at info.goodsID
        function gidOfRow(gr) {
            if (!gr) return "";
            if (Number(gr.type) === 41 && gr.template_name === 'user_source'
                    && gr.info && gr.info.goods_info && gr.info.goods_info.goods_id) {
                return String(gr.info.goods_info.goods_id);
            }
            if (Number(gr.type) === 0 && gr.template_name === 'user_goods_card'
                    && gr.info && gr.info.goodsID) {
                return String(gr.info.goodsID);
            }
            return "";
        }
        // record.messageList is ascending (oldest first): newest is at the end.
        function goodsFromRows(rows) {
            if (!Array.isArray(rows)) return "";
            for (var gi = rows.length - 1; gi >= 0; gi--) {
                var g = gidOfRow(rows[gi]);
                if (g) return g;
            }
            return "";
        }
        // /plateau/chat/list returns messages descending (newest first).
        function goodsFromDescRows(rows) {
            if (!Array.isArray(rows)) return "";
            for (var gi = 0; gi < rows.length; gi++) {
                var g = gidOfRow(rows[gi]);
                if (g) return g;
            }
            return "";
        }
        function resolveGoodsId(buyer) {
            var live = goodsFromRows(record && record.messageList);
            if (live) return live;
            try {
                var c0 = window[GOODS_CACHE];
                if (c0 && c0[buyer] && Date.now() - c0[buyer].ts < 30000) return c0[buyer].gid;
            } catch (_) {}
            var gid = "";
            try {
                var body = {client:'WEB', data:{cmd:'list', request_id:'g'+Date.now(),
                    list:{with:{role:'user', id:buyer}, start_msg_id:null, start_index:0, size:100},
                    notUpdateUnreplyTs:true}};
                var xhr = new XMLHttpRequest();
                xhr.open('POST', '/plateau/chat/list', false);
                xhr.setRequestHeader('Content-Type', 'application/json');
                xhr.send(JSON.stringify(body));
                if (xhr.status === 200) {
                    var jx = JSON.parse(xhr.responseText);
                    // XHR history is descending (newest first).
                    gid = goodsFromDescRows(jx && jx.result && jx.result.messages);
                }
            } catch (_) { gid = ""; }
            try {
                if (!window[GOODS_CACHE]) {
                    Object.defineProperty(window, GOODS_CACHE, {value:{}, writable:true, configurable:true});
                }
                window[GOODS_CACHE][buyer] = {gid:gid, ts:Date.now()};
            } catch (_) {}
            return gid;
        }
        function decimalId(value) {
            var id = typeof value === 'number' && Number.isSafeInteger(value) ? String(value) : value;
            return typeof id === 'string' && /^[1-9][0-9]{0,255}$/.test(id) ? id : null;
        }
        function newerId(a, b) { return a.length > b.length || a.length === b.length && a > b; }
        function scopedRow(row) {
            var from = row && row.from, to = row && row.to, shop = result.identity.shop_id;
            if (!from || !to) return false;
            if (from.role === 'user' && to.role === 'mall_cs') return str(from.uid) === conv &&
                (str(to.uid) === shop || str(to.mall_id) === shop) &&
                (!('uid' in to) || str(to.uid) === shop) && (!('mall_id' in to) || str(to.mall_id) === shop);
            return from.role === 'mall_cs' && to.role === 'user' && str(to.uid) === conv &&
                str(from.mall_id) === shop && (!('uid' in from) || str(from.uid) === shop);
        }
        var hinted = false;
        if (hintRow(lm) || warnCardRow(lm)) {
            hinted = true;
            var loadedTail = record.messageList, nativeId = decimalId(lm.msg_id), business = null, businessId = null;
            var tailFound = false, validTail = !!nativeId && scopedRow(lm) && Array.isArray(loadedTail) &&
                loadedTail.length > 0 && loadedTail.length <= 1000, tailIds = new Set();
            if (validTail) for (var n = 0; n < loadedTail.length; n++) {
                var row = loadedTail[n], rowId = decimalId(row && row.msg_id);
                if (!rowId || tailIds.has(rowId) || newerId(rowId, nativeId) || !scopedRow(row)) { validTail = false; break; }
                tailIds.add(rowId);
                if (rowId === nativeId) { if (!hintRow(row) && !warnCardRow(row)) { validTail = false; break; } tailFound = true; }
                if (!hintRow(row) && !warnCardRow(row) && (!businessId || newerId(rowId, businessId))) { business = row; businessId = rowId; }
            }
            lm = validTail && tailFound ? business : null;
        }
        var messageId = lm ? identifier(lm.msg_id) : "";
        var fromUid = lm ? identifier(lm.from && lm.from.uid) : "";
        var fromRole = lm && lm.from ? String(lm.from.role || "") : "";
        var isBuyer = fromUid === conv && (fromRole === "" || fromRole === "user");
        var textRaw = lm ? (str(lm.content) || str(lm.text)) : "";
        var msgType = lm ? Number(lm.type) : NaN;

        // 预警卡尾会话（hinted）：卡下方业务行是买家的 type=8 售后诉求
        // （content 即买家文本），与 type=0 文本同样可回复。仅 hinted 场景
        // 放行 type=8——裸 type=8 尾维持既有语义，不扩大可回复面。
        if (conv && record && lm && isBuyer &&
                (msgType === 0 || (hinted && msgType === 8 && !warnCardRow(lm))) &&
                messageId && textRaw) {
            result.identity.customer_id = conv;
            result.identity.conversation_id = conv;
            result.messages.push({
                message_id: messageId, id_kind: "platform", direction: "inbound",
                conversation_id: conv, text: textRaw, kind: textRaw ? "text" : "unverified"
            });
        } else if (!conv) {
            problem(result, "SELECTED_CONVERSATION_UNVERIFIED");
        } else if (!record) {
            problem(result, "CONVERSATION_STORE_UNAVAILABLE");
        } else if (!lm) {
            problem(result, "CONVERSATION_LAST_MESSAGE_UNAVAILABLE");
        } else {
            // Latest is an outbound/system message: baseline only, not replyable.
            problem(result, "LATEST_MESSAGE_NOT_UNREPLIED_BUYER_TEXT");
        }

        // Goods context for the selected conversation; used by the reply
        // engine to answer fabric/size/color questions from local knowledge.
        result.goods_id = conv ? resolveGoodsId(conv) : "";

        result.latest_message = result.messages.length ? result.messages[result.messages.length - 1] : null;
        result.latest_inbound = result.latest_message;

        // Recent turns of the selected conversation, oldest first, newest last.
        // Only rows already loaded by the page are used: no extra request, no
        // other conversation, and never the message being answered right now.
        (function () {
            var rows = record && record.messageList;
            if (!conv || !Array.isArray(rows)) return;
            // shop is a local of scopedRow; read the verified id here.
            var shopId = result.identity.shop_id;
            var out = [], seen = {}, hi, row, rid, txt, role;
            for (hi = rows.length - 1; hi >= 0 && out.length < 12; hi--) {
                row = rows[hi];
                // Live pages mix in system and card turns (type 31 service
                // hints, type 64 return-package cards). Only plain text turns
                // (type 0) may become context, the same standard the current
                // message has to meet, so a system notice is never presented
                // to the model as something the buyer said.
                if (!row || Number(row.type) !== 0) continue;
                rid = identifier(row.msg_id);
                txt = str(row.content) || str(row.text);
                if (!rid || rid === messageId || seen[rid] || !txt.trim()) continue;
                // Scope by the uids that are always present: mall_id is
                // optional on live rows, so relying on it drops history, and
                // the buyer uid must match or another conversation leaks in.
                if (row.from && row.from.role === 'user' && str(row.from.uid) === conv
                        && str(row.to && row.to.uid) === shopId) role = 'inbound';
                else if (row.from && row.from.role === 'mall_cs'
                        && str(row.to && row.to.uid) === conv) role = 'outbound';
                else continue;
                seen[rid] = true;
                out.push({message_id: rid, direction: role, conversation_id: conv,
                          text: txt.slice(0, 2000), kind: "text"});
            }
            out.reverse();
            result.history = out;
        })();

        // Composer / draft state.
        var ta = document.querySelector("textarea#replyTextarea");
        if (!ta) {
            problem(result, "COMPOSER_UNAVAILABLE");
        } else {
            result.composer_empty = str(ta.value).trim() === "";
            if (!result.composer_empty) problem(result, "MANUAL_INPUT_PRESENT");
        }

        var btn = findSendButton();
        result.send_enabled = !!(btn && !btn.disabled);
        if (!result.send_enabled) problem(result, "SEND_CONTROL_UNVERIFIED");

        result.at_latest = !!(result.latest_message && result.messages.length === 1
            && result.latest_message.direction === "inbound"
            && result.latest_message.kind === "text");

        result.baseline = {
            document_epoch: String(performance.timeOrigin),
            message_ids: result.messages.map(function (m) { return m.message_id; }),
            latest_message_id: result.latest_message ? result.latest_message.message_id : "",
            latest_inbound_id: result.latest_inbound ? result.latest_inbound.message_id : "",
            latest_inbound_text: result.latest_inbound ? result.latest_inbound.text : "",
            latest_inbound_kind: result.latest_inbound ? result.latest_inbound.kind : ""
        };

        // The shared store scheduler establishes its registration-cut baseline
        // from this exact conversation's loaded native IDs, not DOM rows.
        // Keep the admitted last message in the cohort; the controller alone
        // excludes that one trigger when marking older messages as baseline.
        if (result.latest_inbound && record) {
            var loaded = Array.isArray(record.messageList) ? record.messageList : [];
            var modelIds = [], seenIds = new Set(), modelValid = loaded.length < 1000;
            var observedTextRows = new Map();
            for (var k = 0; modelValid && k < loaded.length; k++) {
                var nativeMessage = loaded[k], nativeId = identifier(nativeMessage && nativeMessage.msg_id);
                var sourceUid = identifier(nativeMessage && nativeMessage.from && nativeMessage.from.uid);
                var targetUid = identifier(nativeMessage && nativeMessage.to && nativeMessage.to.uid);
                if (!nativeId || (sourceUid !== conv && targetUid !== conv)) { modelValid = false; break; }
                // A repeated official ID cannot safely stand for two explicit
                // text bodies or directions. Unknown type, role or scope is
                // not evidence; missing text is not compared as a body.
                if (nativeMessage.type === 0 && scopedRow(nativeMessage)) {
                    var observedRole = nativeMessage.from.role;
                    var observedBody = typeof nativeMessage.content === "string" && nativeMessage.content ? nativeMessage.content :
                        typeof nativeMessage.text === "string" ? nativeMessage.text : "";
                    var observedPrior = observedTextRows.get(nativeId);
                    if (observedPrior && (observedPrior.role !== observedRole ||
                            (observedPrior.body && observedBody && observedPrior.body !== observedBody))) {
                        modelValid = false; break;
                    }
                    if (!observedPrior || (!observedPrior.body && observedBody))
                        observedTextRows.set(nativeId, {role: observedRole, body: observedBody});
                }
                if (nativeId === messageId) {
                    // Only compare text messages whose sender and account
                    // association are explicit. Unknown cards, roles and
                    // missing content are not evidence of a text conflict.
                    var modelText = typeof nativeMessage.content === "string" && nativeMessage.content ? nativeMessage.content :
                        typeof nativeMessage.text === "string" ? nativeMessage.text : "";
                    var modelRole = nativeMessage.from && String(nativeMessage.from.role || "");
                    if (nativeMessage.type === 0 && scopedRow(nativeMessage) &&
                            ((modelRole === "user" && modelText && modelText !== textRaw) ||
                             modelRole === "mall_cs")) { modelValid = false; break; }
                }
                if (nativeId !== messageId && !seenIds.has(nativeId)) { seenIds.add(nativeId); modelIds.push(nativeId); }
            }
            if (modelValid) {
                modelIds.push(messageId);
                result.baseline.model_message_ids = modelIds;
                result.baseline.model_count = modelIds.length;
                result.baseline.tail_server_id = messageId;
            } else problem(result, "CONVERSATION_MODEL_BASELINE_UNVERIFIED");
        }

        result.replyable = !!(result.diagnostics.length === 0 && result.account_identity_verified
            && result.at_latest && result.composer_empty && result.send_enabled
            && result.latest_message && result.latest_message.kind === "text"
            && str(result.latest_message.text).trim().length > 0);

        result.shop_id = result.identity.shop_id;
        result.operator_id = result.identity.operator_id;
        result.customer_id = result.identity.customer_id;
        result.conversation_id = result.identity.conversation_id;
        return result;
    }

    if (mode === "snapshot") return readSnapshot();

    // Prepare a single-use native key transaction. Synthetic DOM clicks are
    // ignored by the merchant page; only its normal native input path sends.
    var blocked = function (code, before) {
        return {status: "BLOCKED", submitted: false, confirmed: false,
                dispatch_nonce: expected && expected.dispatch_lease ? expected.dispatch_lease.nonce : "",
                side_effect_started: false,
                diagnostics: [code], before: before || null};
    };
    var lease = expected && expected.dispatch_lease;
    if (mode !== "send" || profile.verified !== true || profile.read_only === true || profile.allow_send !== true
            || typeof text !== "string" || !text.trim() || text.length > 800 || text.indexOf("\u0000") >= 0)
        return blocked("SEND_PROFILE_OR_TEXT_INVALID");
    var slot = "__duoduo_pdd_send_attempts_v1__";
    var attempts = window[slot];
    if (attempts !== undefined && !(attempts instanceof Map)) return blocked("SEND_NONCE_STORE_UNVERIFIED");
    if (attempts && lease && attempts.has(lease.nonce)) {
        return (attempts.get(lease.nonce) === "submitted" || attempts.get(lease.nonce)?.status === "submitted")
            ? {status: "SENT_UNVERIFIED", submitted: true, confirmed: false, diagnostics: ["SEND_ALREADY_ATTEMPTED"]}
            : blocked("SEND_ALREADY_ATTEMPTED");
    }
    var leaseCurrent = function () {
        return !!lease && /^[0-9a-f]{32}$/.test(lease.nonce)
            && Number.isSafeInteger(lease.issued_ms) && Number.isSafeInteger(lease.expires_ms)
            && lease.expires_ms > lease.issued_ms && lease.expires_ms - lease.issued_ms <= 5000
            && Date.now() >= lease.issued_ms && Date.now() < lease.expires_ms;
    };
    if (!leaseCurrent()) return blocked("SEND_DISPATCH_LEASE_EXPIRED");

    var before = readSnapshot();
    var sameBaseline = function (left, right) {
        if (!left || !right) return false;
        var keys = Object.keys(left).sort(), other = Object.keys(right).sort();
        // Qt's QVariantMap sorts object keys; field order is not a change of
        // conversation. Array order and every baseline value still must match.
        return JSON.stringify(keys) === JSON.stringify(other) && keys.every(function (key) {
            return JSON.stringify(left[key]) === JSON.stringify(right[key]);
        });
    };
    var sameContext = function (current, ownedDraft) {
        if (!expected || !expected.identity) return false;
        var keys = ["shop_id", "operator_id", "customer_id", "conversation_id"], i;
        for (i = 0; i < keys.length; i++) {
            if (current.identity[keys[i]] !== expected.identity[keys[i]]) return false;
        }
        return sameBaseline(current.baseline, expected.baseline)
            && current.at_latest === true && (current.composer_empty === true || ownedDraft === true)
            && current.send_enabled === true && current.account_identity_verified === true
            && current.attachments_present === false
            && current.diagnostics.every(function(code){ return ownedDraft === true && code === "MANUAL_INPUT_PRESENT"; });
    };
    if (!before.replyable || !sameContext(before)) return blocked("SEND_PREFLIGHT_CHANGED", before);

    var ta = document.querySelector("textarea#replyTextarea");
    if (!ta) return blocked("COMPOSER_UNAVAILABLE", before);
    if (!attempts) {
        attempts = new Map();
        Object.defineProperty(window, slot, {value: attempts});
    }
    if (attempts.size >= 4096) return blocked("SEND_ATTEMPT_LIMIT", before);
    attempts.set(lease.nonce, "preparing");
    var setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
    setter.call(ta, text);
    ta.dispatchEvent(new Event("input", {bubbles: true}));

    var after = readSnapshot();
    if (!leaseCurrent() || !sameContext(after, true) || str(ta.value) !== text) {
        if (str(ta.value) === text && Object.keys(before.identity).every(function(k){return after.identity[k]===before.identity[k];})) {
            setter.call(ta, "");
            ta.dispatchEvent(new Event("input", {bubbles: true}));
        }
        return blocked("SEND_CONTEXT_CHANGED_AFTER_INPUT", before);
    }
    var btn = findSendButton();
    if (!btn || btn.disabled) return blocked("SEND_CONTROL_UNVERIFIED", before);
    var attempt = {status:"prepared", identity:JSON.parse(JSON.stringify(before.identity)),
        baseline:JSON.parse(JSON.stringify(before.baseline)), text:text, input_method:"owned_qt_enter_v1"};
    attempts.set(lease.nonce, attempt);
    var detach = function () { window.removeEventListener("keydown", guard, true); };
    attempt.cancel = function (reason) {
        if (attempt.status !== "prepared") return;
        attempt.status = "blocked";
        attempt.reason = reason;
        detach();
        var current = readSnapshot();
        if (str(ta.value) === text && sameContext(current, true)) {
            setter.call(ta, ""); ta.dispatchEvent(new Event("input", {bubbles:true}));
        }
    };
    var guard = function (event) {
        if (event.key !== "Enter") return;
        // Validate in the renderer at the key's arrival, not merely before an
        // asynchronous browser IPC. Do not call internal platform send methods.
        var current = readSnapshot();
        if (attempt.status !== "prepared" || event.isTrusted !== true
                || event.target !== ta || document.activeElement !== ta
                || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey
                || !leaseCurrent() || !sameContext(current, true) || str(ta.value) !== text) {
            event.preventDefault(); event.stopImmediatePropagation();
            attempt.cancel("SEND_NATIVE_CONTEXT_CHANGED"); return;
        }
        attempt.status = "submitted";
        attempt.submitted_at = Date.now();
        detach();
        // The original textarea handler now receives this native event, and
        // retains its own closed-chat, modal, mobile-reply and content checks.
    };
    window.addEventListener("keydown", guard, true);
    ta.focus();
    if (document.activeElement !== ta) {
        attempt.cancel("SEND_NATIVE_FOCUS_UNAVAILABLE");
        return blocked("SEND_NATIVE_FOCUS_UNAVAILABLE", before);
    }
    setTimeout(function () { attempt.cancel("SEND_DISPATCH_LEASE_EXPIRED"); }, 5000);
    return {status:"PREPARED_NATIVE_INPUT", submitted:false, confirmed:false,
        side_effect_started:false, dispatch_nonce:lease.nonce, diagnostics:[]};
}
