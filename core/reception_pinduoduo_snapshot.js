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
    const buyerVideo = /*pdd_buyer_video*/(()=>false);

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

        // Inactive tabs can retain a second row marked active. Use the visible
        // selection and require one matching official conversation record.
        var sourceCardReview = mode === "verify_source_card_history";
        var imageTailReview = mode === "verify_buyer_image_tail", videoTailReview = mode === "verify_buyer_video_tail", conv;
        if (sourceCardReview || imageTailReview || videoTailReview) {
            if (!expected || !result.account_identity_verified ||
                    expected.shop_id !== result.identity.shop_id || expected.operator_id !== result.identity.operator_id ||
                    expected.document_epoch !== String(performance.timeOrigin) ||
                    expected.buyer_id !== expected.conversation_id ||
                    identifier(expected.buyer_id) !== expected.buyer_id || !expected.buyer_id) return false;
            conv = expected.conversation_id;
        } else {
            var items = Array.prototype.slice.call(document.querySelectorAll(".chat-item-box"));
            var selectedIds = new Set(), i;
            for (i = 0; i < items.length; i++) {
                var item = items[i];
                if (!/\b(active|selected|current)\b/i.test(String(item.className || "")) ||
                        !item.getClientRects || !item.getClientRects().length) continue;
                selectedIds.add(identifier(convOf(item)));
            }
            conv = selectedIds.size === 1 ? selectedIds.values().next().value : "";
        }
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
                if (!it || !it.userInfo || identifier(it.userInfo.uid) !== conv) continue;
                if (record) { record = null; break; }
                record = it;
            }
        }
        if (record) {
            result.identity.customer_id = conv;
            result.identity.conversation_id = conv;
        }
        // 直读（不聚焦）：目标会话不在 chatList（record 为 null）时，用 ingress
        // 的 held（/plateau/chat/list 直读 + historyTailMatches 校验，面板行新鲜
        // 时写入）构造 record 等价物，让后续 messages/baseline/at_latest 产生
        // 逻辑照常执行，避免「聚焦点击目标会话」这一步（focus_deadline_exhausted 根因）。
        if (cfg.direct_read === true && mode === "snapshot") {
            var expectedBuyer = identifier(expected && expected.buyer_id);
            var expectedMid = identifier(expected && expected.message_id);
            var ingressState = window.__duoduo_pdd_native_ingress_v1__;
            // 面板候选由 panelVerifyTail 写入 st.panelHistories，直读优先读它；
            // 保留 st.histories 兜底（officialTailReady 对可见会话写入）。
            var heldRec = ingressState && ingressState.panelHistories instanceof Map
                ? ingressState.panelHistories.get(expectedBuyer) : null;
            if (!heldRec && ingressState && ingressState.histories instanceof Map) {
                heldRec = ingressState.histories.get(expectedBuyer) || null;
            }
            if (expectedBuyer && (conv === "" || conv === expectedBuyer) && !record && heldRec
                    && ingressState.disconnected !== true
                    && ingressState.epoch === String(performance.timeOrigin)
                    && heldRec.verified === true && expectedMid && identifier(heldRec.mid) === expectedMid
                    && Date.now() - heldRec.checkedAt <= 7200000
                    && Array.isArray(heldRec.messages) && heldRec.messages.length >= 1) {
                conv = expectedBuyer;
                var heldAscending = heldRec.messages.slice().reverse();
                record = {messageList: heldAscending, lastMessage: heldAscending[heldAscending.length - 1]};
                result.identity.customer_id = conv;
                result.identity.conversation_id = conv;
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
        function robotHint(row) {
            if (!row || row.no_unreply_hint !== 1 || (row.is_aut !== 0 && row.is_aut !== undefined) ||
                    (row.manual_reply !== 0 && row.manual_reply !== undefined) ||
                    row.from?.role !== 'user' || row.to?.role !== 'mall_cs') return false;
            return (row.type === 31 && (row.template_name === 'merchant_robot_system_hint_action_button_behind' ||
                row.template_name === 'merchant_robot_system_hint_to_merchant_button_middle' ||
                row.template_name === 'merchant_robot_system_hint_to_merchant_alone_text')) ||
                (row.type === 64 && row.template_name === 'merchant_robot_confirming_option_card');
        }
        function paymentSafetyHint(row) {
            // Same verified type-31 system notice as the official history check.
            return row && row.type === 31 && row.template_name === undefined &&
                row.no_unreply_hint === 1 && row.is_aut === 0 && row.manual_reply === undefined &&
                row.from?.role === 'mall_cs' && row.to?.role === 'user' && row.info?.version === 1 &&
                Array.isArray(row.info.mall_item_content) && row.info.mall_item_content.some(item => item?.type === 'menu_item') &&
                row.content === '为保障您的购物权益和资金安全，请联系商家客服使用小额打款或小额收款。请勿在其他平台与商家进行资金往来！';
        }
        function hintRow(row) { return sourceHint(row) || riskHint(row) || robotHint(row) || paymentSafetyHint(row); }
        function blocksReply(row) { return row && row.conv_silent !== undefined && row.conv_silent !== false; }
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
        function currentInterventionHistory(buyer, question, notice) {
            var ingress = window.__duoduo_pdd_native_ingress_v1__;
            var held = ingress?.histories instanceof Map ? ingress.histories.get(buyer) : null;
            var goods = held?.goodsContext, age = Date.now() - held?.checkedAt;
            return ingress?.disconnected !== true && ingress?.epoch === String(performance.timeOrigin) &&
                held?.verified === true && goods?.shop === result.identity.shop_id &&
                goods.operator === result.identity.operator_id && held.mid === decimalId(question?.msg_id) &&
                held.noticeId === decimalId(notice?.msg_id) && held.content === question?.content &&
                age >= 0 && age < 30000 ? held : null;
        }
        function resolveGoodsId(buyer) {
            var live = goodsFromRows(record && record.messageList);
            if (live) return live;
            if (interventionRow(record?.lastMessage)) {
                // The owned pending reader already looked up the same 100 rows.
                // Use its result only for this exact account, question and notice.
                var goods = currentInterventionHistory(buyer, lm, record.lastMessage)?.goodsContext;
                if (goods && (goods.gid === "" || decimalId(goods.gid))) return goods.gid;
            }
            try {
                var c0 = window[GOODS_CACHE];
                if (c0 && c0[buyer] && Date.now() - c0[buyer].ts < 30000) return c0[buyer].gid;
            } catch (_) {}
            if (cfg.skip_remote_goods_history === true) return "";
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
        // The automatic-send snapshot only projects unanswered inbound messages.
        // Staff confirmation also needs the current merchant's outgoing rows.
        if (mode === "staff_followup") {
            const rows = record?.messageList, field = document.querySelector("textarea#replyTextarea");
            const epoch = String(performance.timeOrigin);
            result.baseline = {document_epoch:epoch, message_ids:[], latest_inbound_id:""};
            if (!record || !Array.isArray(rows) || rows.length > 4096 || !field) {
                problem(result,"FOLLOWUP_CONVERSATION_NOT_READY"); return result;
            }
            // Official outgoing rows can name the employee instead of repeating window.uid.
            // Establish the username only from the signed-in account for this mall.
            const me = state.userInfo;
            const operatorName = me && identifier(me.id) === result.identity.operator_id &&
                identifier(me.mall_id) === result.identity.shop_id &&
                (me.mall?.mall_id == null || identifier(me.mall.mall_id) === result.identity.shop_id) &&
                (me.cs_id == null || (identifier(window.cs_id) && identifier(me.cs_id) === identifier(window.cs_id))) &&
                typeof me.username === "string" ? identifier(me.username) : "";
            result.staff_operator_name = operatorName || "";
            result.staff_outbound_candidates = [];
            const seen = new Set();
            let lastBuyer = "";
            for (const row of rows) {
                const mid = decimalId(row?.msg_id);
                if (!mid) continue;
                const fullScope = scopedRow(row);
                const mine = row.from?.role === "mall_cs" && row.to?.role === "user" && str(row.to.uid) === conv &&
                    (str(row.from.csid) === result.identity.operator_id || (operatorName && row.from.csid === operatorName));
                const staffText = mine && row.type === 0 && typeof row.content === "string" &&
                    row.content.length > 0 && row.content.length <= 8000 && row.manual_reply === 1 && row.is_aut === 0 && !row.template_name;
                // Optimistic merchant echoes can omit both mall fields. Keep the id in the
                // baseline, but require the independent official history before accepting it.
                const sparse = staffText && !fullScope && [row.from.uid, row.from.mall_id].every(
                    value => value == null || str(value) === result.identity.shop_id);
                if (!fullScope && !sparse) continue;
                if (seen.has(mid)) { problem(result,"DUPLICATE_MESSAGE_ID"); return result; }
                seen.add(mid);
                if (row.from.role === "user" && !row.template_name && !blocksReply(row) && (!lastBuyer || newerId(mid,lastBuyer))) lastBuyer = mid;
                if (row.from.role === "user" && row.type === 0 && typeof row.content === "string" && !row.template_name
                        && !row.is_aut && !blocksReply(row) && row.content.trim() && row.content.length <= 2000)
                    result.messages.push({message_id:mid,id_kind:"platform",direction:"inbound",kind:"text",conversation_id:conv,
                        text:row.content,reply_to:decimalId(row.pre_msg_id) || ""});
                if (sparse) {
                    result.staff_outbound_candidates.push({message_id:mid,text:row.content});
                } else if (staffText) {
                    result.messages.push({message_id:mid,id_kind:"platform",direction:"outbound",kind:"text",
                        conversation_id:conv,text:row.content});
                }
            }
            result.composer_empty = !str(field.value).trim();
            result.baseline.message_ids = Array.from(seen);
            result.baseline.latest_inbound_id = lastBuyer;
            return result;
        }
        function panelAnswer() {
            var sourceId = expected && decimalId(expected.pdd_panel_source);
            if (mode !== "snapshot" || cfg.skip_remote_goods_history !== true || !sourceId || !lm) return null;
            var rows = record && record.messageList;
            if (!Array.isArray(rows) || rows.length < 2 || rows.length >= 1000) return null;
            var question = rows[rows.length - 2], answer = rows[rows.length - 1];
            var answerId = decimalId(answer?.msg_id);
            if (decimalId(question?.msg_id) !== sourceId || !answerId || !newerId(answerId, sourceId) ||
                    decimalId(lm.msg_id) !== answerId) return null;
            var typed = row => row?.type === 0 && row.template_name == null && !blocksReply(row) &&
                ["no_unreply_hint", "no_reply_hint", "is_system_hint", "is_system_hint_mall",
                 "is_system_hint_user", "system_hint", "is_system_message", "is_system"].every(
                    key => !Object.hasOwn(row, key) || row[key] === 0) &&
                typeof row.content === "string" && row.content.trim() && scopedRow(row);
            var sellerAnswer = row => typed(row) && row.from.role === "mall_cs" &&
                typeof row.from.csid === "string" && !!identifier(row.from.csid) &&
                row.is_aut === 0 && row.manual_reply === 1 && decimalId(row.pre_msg_id) === sourceId;
            if (!typed(question) || !unmutedBuyerRow(question) || "context" in question || "mall_context" in question ||
                    !sellerAnswer(answer) || !sellerAnswer(lm) ||
                    answer.content !== lm.content || answer.from.csid !== lm.from.csid ||
                    !routeOk() || str(window.global_mall_id) !== result.identity.shop_id ||
                    str(window.uid) !== result.identity.operator_id || record.messageList !== rows ||
                    record.lastMessage !== lm) return null;
            // The two official IDs must identify exactly one exchange.
            var ids = rows.map(row => decimalId(row?.msg_id));
            if (ids.filter(id => id === sourceId).length !== 1 ||
                    ids.filter(id => id === answerId).length !== 1) return null;
            return {source_message_id: sourceId, outgoing_message_id: answerId};
        }
        var verifiedPanelAnswer = panelAnswer();
        function buyerImageUrl(row) {
            if (row?.type !== 1 || row.from?.role !== "user" || !scopedRow(row) || blocksReply(row) ||
                    row.template_name != null || (row.is_aut !== undefined && row.is_aut !== 0) ||
                    (row.manual_reply !== undefined && row.manual_reply !== 0) ||
                    (row.no_unreply_hint !== undefined && row.no_unreply_hint !== 0)) return "";
            var url = row.content;
            if (typeof url !== "string" || !url || url.length > 8192 || /[\x00-\x20\x7f\\]/.test(url)) return "";
            try {
                var parsed = new URL(url);
                return parsed.protocol === "https:" && parsed.hostname === "chat-img.pddugc.com" &&
                    !parsed.username && !parsed.password && !parsed.port && !url.includes("#") ? url : "";
            } catch (_) { return ""; }
        }
        function incompleteSellerEcho(row) {
            var from = row && row.from, to = row && row.to;
            return row?.type === 0 && row.is_aut === 0 && !blocksReply(row) &&
                from?.role === "mall_cs" && !("uid" in from) && !("mall_id" in from) &&
                typeof from.csid === "string" && !!identifier(from.csid) &&
                to?.role === "user" && str(to.uid) === conv;
        }
        function serviceTodoRow(row) {
            return row?.type === 31 && row.template_name === 'service_todo_system_hint';
        }
        function unmutedBuyerRow(row) {
            return row.from.role === 'user' && (row.is_aut === 0 || row.is_aut === undefined) && !blocksReply(row) &&
                (row.manual_reply === undefined || row.manual_reply === 0);
        }
        function linkedServiceTodoBuyer(tip, rows) {
            var tipId = decimalId(tip.msg_id);
            if (!tipId || !scopedRow(tip) || !unmutedBuyerRow(tip) || tip.no_unreply_hint !== 1 ||
                    !Array.isArray(rows) || rows.length < 3 || rows.length > 1000) return null;
            var byId = new Map();
            for (var row of rows) {
                var id = decimalId(row?.msg_id);
                if (!id || byId.has(id) || newerId(id, tipId) || !scopedRow(row)) return null;
                byId.set(id, row);
            }
            // Find the entire uninterrupted chain, independent of Vue's array order.
            var ids = Array.from(byId.keys()).sort((a, b) => newerId(a, b) ? -1 : 1);
            var robotIndex = ids.findIndex(id => !serviceTodoRow(byId.get(id)));
            if (robotIndex < 1 || robotIndex + 1 >= ids.length) return null;
            var chain = ids.slice(0, robotIndex + 2).map(id => byId.get(id));
            var head = chain[0], robot = chain[robotIndex], question = chain[robotIndex + 1];
            // A live list projection can omit automation flags. In that case the
            // official history must independently identify this complete chain.
            if (tip.is_aut === undefined || chain.some(row => row.is_aut === undefined)) {
                var evidence = currentPanelQuestion(tip), notices = evidence?.proof.noticeIds;
                if (!decimalId(record?.unReplyTs) || !evidence || evidence.ref.buyer !== conv ||
                        evidence.ref.serviceTodo !== true || evidence.source !== ids[robotIndex + 1] ||
                        evidence.question.content !== question.content || !Array.isArray(notices) ||
                        notices.length !== robotIndex + 1 || notices.some((id, i) => id !== ids[i])) return null;
            }
            if (ids[0] !== tipId || head.content !== tip.content || decimalId(tip.pre_msg_id) !== ids[1] ||
                    robot.type !== 31 || robot.template_name !== 'merchant_robot_system_hint_to_merchant_alone_text' ||
                    !chain.every(unmutedBuyerRow) || chain.slice(0, -1).some((row, index) =>
                        row.no_unreply_hint !== 1 || decimalId(row.pre_msg_id) !== ids[index + 1])) return null;
            var hintFields = ["is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
                "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system"];
            return question.type === 0 && question.template_name == null && typeof question.content === "string" && question.content.trim() &&
                !("context" in question) && !("mall_context" in question) &&
                !hintFields.some(key => Object.hasOwn(question, key) && question[key] !== 0) ? question : null;
        }

        function repeatAnswerRow(row) {
            return row?.type === 31 && row.template_name === "mall_robot_same_answer";
        }
        function merchantGuideRow(row) {
            return row?.type === 31 && row.template_name === "guide_merchant_tips";
        }
        function merchantReminderRow(row) {
            return row?.type === 31 && row.template_name === "remind_customer_service_mall";
        }
        function interventionRow(row) {
            return (row?.type === 64 && row.template_name === "mall_no_reply_no_silence_v2") ||
                repeatAnswerRow(row) || merchantGuideRow(row) || merchantReminderRow(row);
        }
        function exactNoticeContent(row) {
            if (merchantGuideRow(row) || merchantReminderRow(row)) {
                var parts = row.info?.mall_item_content;
                if (row.info?.version !== 1 || !Array.isArray(parts) || parts[0]?.type !== "text") return false;
                if (merchantReminderRow(row)) return parts.length === 1 && typeof row.content === "string" &&
                    row.content.trimEnd() === "消费者催促您，请尽快回复！";
                return parts.length === 2 && parts[1]?.type === "menu_item" &&
                    row.content === "您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置";
            }
            return row.content === (repeatAnswerRow(row) ? "机器人反复出现相同的答案内容，请人工检查并跟进" :
                "识别到您未解决消费者的问题，平台已介入为消费者提供售后方案");
        }

        function productRecommendation(row) {
            return row?.type === 51 && row.template_name === "mall_goods_recommend" && row.no_unreply_hint === 1 &&
                typeof row.info?.title === "string" && Number.isFinite(row.info.valid_time) &&
                row.info.params !== null && typeof row.info.params === "object" && !Array.isArray(row.info.params) &&
                Array.isArray(row.info.goods_list);
        }
        function currentPanelQuestion(tip, hydratedShipping = false) {
            var ingress = window.__duoduo_pdd_native_ingress_v1__, now = Date.now();
            var ref = ingress?.panelCandidates instanceof Map ? ingress.panelCandidates.get(conv) : null;
            var held = ingress?.panelHistories instanceof Map ? ingress.panelHistories.get(conv) : null;
            var proof = held?.coveredQuestion, question = proof?.question, source = decimalId(question?.msg_id);
            var historyLifetime = 120000;
            // A fully loaded shipping handoff has an independent native wait timer. Its caller
            // checks every local ID, link and sender against the same official history below.
            var panelLifetime = hydratedShipping && proof?.noticeIds?.length === 3 ? historyLifetime : 26000;
            if (!source || !ref || ingress.disconnected !== false || ingress.epoch !== String(performance.timeOrigin) ||
                    !Number.isSafeInteger(ingress.panelCheckedAt) || now < ingress.panelCheckedAt ||
                    now - ingress.panelCheckedAt > panelLifetime || !Number.isSafeInteger(held.checkedAt) ||
                    now < held.checkedAt || now - held.checkedAt > historyLifetime || held.verified !== true || held.silent ||
                    proof.shop !== result.identity.shop_id || proof.operator !== result.identity.operator_id ||
                    ref.mid !== decimalId(tip.msg_id) || held.mid !== ref.mid || ref.content !== tip.content ||
                    held.anchor !== source || !scopedRow(question)) return null;
            return {ref, proof, question, source};
        }
        function pendingCoveredBuyer(tip, rows) {
            var guide = merchantGuideRow(tip);
            var shipping = tip?.type === 31 && tip.template_name === "delay_ship_3_d_urge_mall_b_c";
            if ((!guide && !shipping && !productRecommendation(tip)) || !Array.isArray(rows) || !rows.length || rows.length >= 1000) return null;
            var hydratedShipping = shipping && !!decimalId(record?.unReplyTs) && rows.length >= 4 &&
                tip.is_aut === 0 && rows.slice(-4).every(row => row?.is_aut === 0);
            var evidence = currentPanelQuestion(tip, hydratedShipping);
            if (!evidence) return null;
            var {ref, proof, question, source} = evidence;
            var entryId = guide ? decimalId(proof.guideSourceId) : "";
            var shippingIds = shipping ? proof.noticeIds : undefined;
            if (shippingIds !== undefined && (!Array.isArray(shippingIds) || shippingIds.length !== 3 ||
                    ref.buyer !== conv || shippingIds[0] !== ref.mid || shippingIds[1] !== ref.noticeSource ||
                    shippingIds.some(id => !decimalId(id)) || !newerId(shippingIds[0], shippingIds[1]) ||
                    !newerId(shippingIds[1], shippingIds[2]) || !newerId(shippingIds[2], source))) return null;
            var predecessor = shippingIds ? shippingIds[1] : entryId || source;
            if (((guide || shipping) ? ref.noticeSource : ref.recommendationSource) !== predecessor ||
                    (entryId && !newerId(entryId, source))) return null;
            var ids = rows.map(row => decimalId(row?.msg_id));
            if (ids.some((id, i) => !id || (i > 0 && !newerId(id, ids[i - 1]))) || ids.at(-1) !== ref.mid) return null;
            // For a merchant-facing shipping notice both displayed texts must agree with the official proof.
            var shippingCopy = row => {
                var info = row?.info, merchant = proof.shippingMerchantText;
                var oneText = (items, text) => Array.isArray(items) && items.length === 1 && items[0]?.type === "text" && items[0].text === text;
                return row?.type === 31 && row.template_name === tip.template_name && typeof merchant === "string" &&
                    info?.version === 0 && info.mall_content === merchant && oneText(info.mall_item_content, merchant) &&
                    oneText(info.item_content, ref.content) &&
                    ["is_system_hint","is_system_hint_mall","is_system_hint_user","system_hint","no_reply_hint",
                     "is_system_message","is_system"].every(k => !(k in row) || row[k] === 0);
            };
            var exact = row => (shipping ? shippingCopy(row) : guide ? merchantGuideRow(row) && exactNoticeContent(row) : productRecommendation(row)) &&
                row.content === ref.content &&
                decimalId(row.msg_id) === ref.mid && decimalId(row.pre_msg_id) === predecessor &&
                row.no_unreply_hint === 1 && scopedRow(row) && row.from.role === (shipping ? "mall_cs" : "user") &&
                (row.is_aut === 0 || (!shipping && (!guide || entryId) && row.is_aut === undefined)) &&
                (row.manual_reply === undefined || row.manual_reply === 0) && !blocksReply(row);
            if (!exact(tip) || !exact(rows.at(-1))) return null;
            // The native list may show only a suffix of the chain verified in official history.
            if (shippingIds) {
                var templates = ["service_todo_system_hint", "merchant_robot_system_hint_to_merchant_alone_text"];
                for (var offset = 1; offset <= 2 && offset < rows.length; offset++) {
                    var notice = rows.at(-1 - offset), next = offset === 1 ? shippingIds[2] : source;
                    if (ids.at(-1 - offset) !== shippingIds[offset] || decimalId(notice.pre_msg_id) !== next ||
                            notice.type !== 31 || notice.template_name !== templates[offset - 1] ||
                            notice.no_unreply_hint !== 1 || !scopedRow(notice) || !unmutedBuyerRow(notice)) return null;
                }
            }
            if (entryId && rows.length >= 2) {
                var entry = rows.at(-2);
                if (ids.at(-2) !== entryId || decimalId(entry.pre_msg_id) !== source ||
                        !sourceHint(entry) || !scopedRow(entry) || blocksReply(entry) ||
                        (entry.manual_reply !== undefined && entry.manual_reply !== 0)) return null;
            }
            var index = shippingIds ? -4 : entryId ? -3 : -2, local = rows.at(index);
            var target = rows.length < -index ? question : ids.at(index) === source && scopedRow(local) && local.from.role === "user" && local.type === 0 &&
                local.template_name == null && local.content === question.content && (local.is_aut === 0 || ((!guide || entryId) && local.is_aut === undefined)) &&
                (local.manual_reply === undefined || local.manual_reply === 0) && !blocksReply(local) &&
                !("context" in local) && !("mall_context" in local) &&
                ["is_system_hint","is_system_hint_mall","is_system_hint_user","system_hint","no_unreply_hint",
                 "no_reply_hint","is_system_message","is_system"].every(k => !(k in local) || local[k] === 0) ? local : null;
            if (target && shippingIds) verifiedShippingChain = {source, notices: shippingIds};
            return target;
        }
        // A counted buyer may be all that Vue has loaded before focus. The official
        // history still binds the customer's reminder to this exact question.
        function pendingReminderBuyer(projected, rows, evidence) {
            var noticeId = decimalId(evidence?.proof?.reminderNoticeId);
            if (!noticeId || !newerId(noticeId, evidence.source) || !decimalId(record?.unReplyTs) ||
                    !Array.isArray(rows) || !rows.length || rows.length >= 1000) return null;
            var matches = row => scopedRow(row) && unmutedBuyerRow(row) && row.type === 0 &&
                row.template_name == null && decimalId(row.msg_id) === evidence.source &&
                row.content === evidence.question.content && !("context" in row) && !("mall_context" in row) &&
                ["is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
                 "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system"].every(
                    key => !Object.hasOwn(row, key) || row[key] === 0);
            if (!matches(projected)) return null;
            var entryId = decimalId(evidence.proof.reminderSourceId);
            if (Object.hasOwn(evidence.proof, "reminderSourceId") &&
                    (!entryId || !newerId(entryId, evidence.source) || !newerId(noticeId, entryId))) return null;
            var tail = rows.at(-1);
            if (decimalId(tail?.msg_id) === noticeId) {
                var buyer = merchantReminderRow(tail) ? interventionBuyer(tail, rows, null, entryId) : null;
                return matches(buyer) ? buyer : null;
            }
            if (!rows.every((row, i) => scopedRow(row) && decimalId(row.msg_id) &&
                    (i === 0 || newerId(decimalId(row.msg_id), decimalId(rows[i - 1].msg_id))))) return null;
            if (entryId && decimalId(tail.msg_id) === entryId && matches(rows.at(-2)) &&
                    reminderEntryMatches(tail, evidence.source, entryId)) return rows.at(-2);
            return matches(tail) ? tail : null;
        }
        function reminderEntryMatches(entry, sourceId, officialEntryId) {
            return sourceHint(entry) && scopedRow(entry) && unmutedBuyerRow(entry) &&
                (entry.is_aut === 0 || (entry.is_aut === undefined && decimalId(entry.msg_id) === officialEntryId)) &&
                decimalId(entry.pre_msg_id) === sourceId;
        }
        function interventionBuyer(tip, rows, expectedRepeat, expectedEntryId) {
            if (!decimalId(record?.unReplyTs) || !Array.isArray(rows) || rows.length < 2 || rows.length >= 1000)
                return null;
            var [question, loaded] = rows.slice(-2);
            var ids = rows.map(row => decimalId(row?.msg_id));
            if (ids.some((id, index) => !id || (index > 0 && !newerId(id, ids[index - 1])))) return null;
            var entry = merchantReminderRow(tip) && sourceHint(question) ? question : null;
            if (entry) question = rows.at(-3);
            if (!question) return null;
            var sourceId = decimalId(question.msg_id);
            var entryId = entry ? decimalId(entry.msg_id) : null;
            if (entry && entry.is_aut === undefined && expectedEntryId === undefined) {
                // Vue drops is_aut on projected rows. Bind the missing flag to the same three official IDs.
                var evidence = currentPanelQuestion(question);
                if (evidence?.proof?.reminderNoticeId === decimalId(tip.msg_id)) {
                    expectedEntryId = decimalId(evidence.proof.reminderSourceId);
                } else {
                    expectedEntryId = currentInterventionHistory(conv, question, tip)?.reminderSourceId;
                }
            }
            if ((entry && !reminderEntryMatches(entry, sourceId, expectedEntryId)) ||
                    (expectedEntryId !== undefined && expectedEntryId !== entryId)) return null;
            var repeat = repeatAnswerRow(tip);
            var prior = rows.at(-3);
            if (repeat && prior?.type === 74 && prior.template_name === "merchant_robot_open_guide_hint") {
                var guide = prior, robot = rows.at(-4);
                if (!scopedRow(guide) || guide.from.role !== "mall_cs" || guide.no_unreply_hint !== 1 ||
                        guide.manual_reply !== undefined || blocksReply(guide) || (guide.is_aut !== 0 && guide.is_aut !== undefined) ||
                        !Array.isArray(guide.info?.content) || !guide.info.content.length || typeof guide.content !== "string" ||
                        !guide.content.includes("机器人") || !guide.content.includes("接待") ||
                        decimalId(question.pre_msg_id) !== decimalId(guide.msg_id) || !decimalId(robot?.msg_id) ||
                        decimalId(guide.pre_msg_id) !== decimalId(robot.msg_id)) return null;
                prior = robot;
            }
            if (repeat && (cfg.pdd_repeat_answer_review !== true || !scopedRow(prior) || prior.type !== 0 ||
                    prior.from.role !== "mall_cs" || prior.template_name !== "mall_robot_text_msg" ||
                    blocksReply(prior) || typeof prior.content !== "string" || !prior.content.trim() ||
                    prior.content.length > 2000)) return null;
            if (expectedRepeat && (decimalId(prior?.msg_id) !== expectedRepeat.priorRobotId ||
                    prior?.content !== expectedRepeat.priorRobotText)) return null;
            var sameBuyer = row => scopedRow(row) && row.from.role === "user" && !blocksReply(row) &&
                (row.is_aut === 0 || ((repeat || merchantReminderRow(tip)) && row.is_aut === undefined)) &&
                (row.manual_reply === undefined || row.manual_reply === 0);
            var exactNotice = row => interventionRow(row) && row.template_name === tip.template_name &&
                decimalId(row.msg_id) === ids[ids.length - 1] && decimalId(row.pre_msg_id) === (entryId || sourceId) &&
                exactNoticeContent(row) &&
                row.no_unreply_hint === 1 && sameBuyer(row);
            if (!exactNotice(loaded) || !exactNotice(tip) || !sameBuyer(question))
                return null;
            return question.type === 0 && question.template_name == null && typeof question.content === "string" &&
                question.content.trim() && !("context" in question) && !("mall_context" in question) &&
                ["is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
                 "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system"].every(
                    key => !Object.hasOwn(question, key) || question[key] === 0) ? question : null;
        }

        function linkedAfterSalesBuyer(tip, rows) {
            if (tip?.type !== 8) return null;
            var hosted = tip.template_name === "aftersales_hosting_warning_card";
            if ((!hosted && tip.template_name !== "no_aftersales_hosting_warning_card") ||
                    !Array.isArray(rows) || rows.length < (hosted ? 3 : 4) || rows.length >= 1000) return null;

            // The page appends merchant-facing notices to the buyer's message.
            // Recheck the complete tail and its predecessor links on every read.
            var chain = rows.slice(hosted ? -3 : -4), question = chain[0], hosting = chain.at(-1);
            var ids = rows.map(row => decimalId(row?.msg_id));
            if (ids.some((id, i) => !id || (i > 0 && !newerId(id, ids[i - 1])))) return null;
            var unmuted = row => scopedRow(row) && row.from.role === "user" && !blocksReply(row) &&
                (row.is_aut === undefined || row.is_aut === 0) &&
                (row.manual_reply === undefined || row.manual_reply === 0);
            if (![...chain, tip].every(unmuted) || hosting.type !== 8 || hosting.template_name !== tip.template_name ||
                    decimalId(tip.msg_id) !== ids.at(-1) || tip.content !== hosting.content ||
                    decimalId(tip.pre_msg_id) !== decimalId(hosting.pre_msg_id) ||
                    [tip, hosting].some(row => (row.no_unreply_hint ?? 0) !== 0) ||
                    chain.slice(1).some((row, i) => decimalId(row.pre_msg_id) !== decimalId(chain[i].msg_id))) return null;

            if (hosted) {
                var todo = chain[1], info = todo.info, parts = info?.mall_item_content, card = hosting.info;
                if (!decimalId(record?.unReplyTs) || ![...chain, tip].every(row => row.is_aut === 0) ||
                        !serviceTodoRow(todo) || todo.no_unreply_hint !== 1 ||
                        todo.content !== "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理" ||
                        info?.version !== 1 || info.mall_content !== todo.content || !Array.isArray(parts) ||
                        parts.length !== 2 || parts[0]?.type !== "text" || parts[1]?.type !== "menu_item" ||
                        hosting.content !== "请尽快解决售后问题，避免平台介入退款" ||
                        typeof card?.title !== "string" || !card.goods_info || typeof card.goods_info !== "object" ||
                        Array.isArray(card.goods_info) || !Array.isArray(card.text_list) || !Array.isArray(card.mbtn_list)) return null;
            } else {
                var [, warning, mediation] = chain;
                if (warning.type !== 8 || warning.template_name !== "dispute_warning" ||
                        (warning.no_unreply_hint ?? 0) !== 0 || mediation.type !== 64 ||
                        mediation.template_name !== "aftersale_mediate_process_chat_v2" ||
                        mediation.no_unreply_hint !== 1) return null;
            }
            return question.type === 0 && question.template_name == null &&
                typeof question.content === "string" && question.content.trim() &&
                !("context" in question) && !("mall_context" in question) &&
                ["is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
                 "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system"].every(
                    key => !Object.hasOwn(question, key) || question[key] === 0) ? question : null;
        }

        function recommendationBuyer(tip, rows) {
            if (tip?.type !== 51 || tip.template_name !== "mall_goods_recommend" ||
                    !decimalId(record?.unReplyTs) || !Array.isArray(rows) || rows.length < 3 || rows.length >= 1000)
                return null;
            var [question, entry, loaded] = rows.slice(-3);
            var ids = rows.map(row => decimalId(row?.msg_id));
            if (ids.some((id, index) => !id || (index > 0 && !newerId(id, ids[index - 1])))) return null;
            var activeBuyer = row => scopedRow(row) && row.from.role === "user" && !blocksReply(row) &&
                (row.is_aut === undefined || row.is_aut === 0) && (row.manual_reply === undefined || row.manual_reply === 0);
            var matchesTip = row => productRecommendation(row) && decimalId(row.msg_id) === ids.at(-1) &&
                decimalId(row.pre_msg_id) === ids.at(-2) && row.content === tip.content;
            if (![tip, loaded, entry, question].every(activeBuyer) || !matchesTip(tip) || !matchesTip(loaded) ||
                    !sourceHint(entry) || decimalId(entry.pre_msg_id) !== ids.at(-3)) return null;
            return question.type === 0 && question.template_name == null && typeof question.content === "string" &&
                question.content.trim() && !("context" in question) && !("mall_context" in question) &&
                ["is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
                 "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system"].every(
                    key => !Object.hasOwn(question, key) || question[key] === 0) ? question : null;
        }

        // Once official history identified a repeat-answer reminder, an older
        // buyer-only list projection must not downgrade it to an ordinary text.
        var expectedRepeat = null;
        if (lm?.type === 0) {
            var sourceId = decimalId(lm.msg_id), state = window.__duoduo_pdd_native_ingress_v1__;
            var cached = state?.panelHistories instanceof Map ? state.panelHistories.get(conv) : null;
            if (sourceId && cached?.mid === sourceId && cached.coveredQuestion?.reminderNoticeId) {
                lm = pendingReminderBuyer(lm, record?.messageList, currentPanelQuestion(lm));
            } else if (sourceId && cached?.mid === sourceId && cached.coveredQuestion?.repeatNoticeId) {
                var evidence = currentPanelQuestion(lm), loadedTip = record?.messageList?.at(-1);
                expectedRepeat = evidence?.proof;
                lm = evidence && repeatAnswerRow(loadedTip) && decimalId(loadedTip.msg_id) === evidence.proof.repeatNoticeId
                    && decimalId(loadedTip.pre_msg_id) === sourceId ? loadedTip : null;
            }
        }
        var repeatNoticeId = repeatAnswerRow(lm) ? decimalId(lm.msg_id) : null;
        var verifiedShippingChain = null;
        var linkedBuyerText = pendingCoveredBuyer(lm, record?.messageList) ||
            linkedAfterSalesBuyer(lm, record?.messageList) || recommendationBuyer(lm, record?.messageList);
        var hinted = false, opaqueHistory = new Set();
        if (interventionRow(lm)) {
            lm = linkedBuyerText || interventionBuyer(lm, record.messageList, expectedRepeat);
        } else if (serviceTodoRow(lm)) {
            lm = linkedServiceTodoBuyer(lm, record.messageList);
        } else if (linkedBuyerText) {
            lm = linkedBuyerText;
        } else if (hintRow(lm) || warnCardRow(lm)) {
            hinted = true;
            var loadedTail = record.messageList, nativeId = decimalId(lm.msg_id), business = null, businessId = null;
            var linkedSourceId = sourceHint(lm) ? decimalId(lm.pre_msg_id) : null;
            var linkedTipMatches = false;
            var blockedId = null, tailFound = false, validTail = !!nativeId && scopedRow(lm) && Array.isArray(loadedTail) &&
                loadedTail.length > 0 && loadedTail.length <= 1000, tailIds = new Set();
            if (validTail) for (var n = 0; n < loadedTail.length; n++) {
                var row = loadedTail[n], rowId = decimalId(row && row.msg_id);
                if (!rowId || tailIds.has(rowId) || newerId(rowId, nativeId)) { validTail = false; break; }
                tailIds.add(rowId);
                if (!scopedRow(row)) {
                    // The selected Vue record can retain old seller echoes
                    // with only csid. Keep their IDs, never their contents.
                    if (!linkedSourceId || !newerId(linkedSourceId, rowId) || !incompleteSellerEcho(row)) {
                        validTail = false;
                        break;
                    }
                    opaqueHistory.add(rowId);
                    continue;
                }
                if (rowId === nativeId) {
                    if (!hintRow(row) && !warnCardRow(row)) { validTail = false; break; }
                    tailFound = true;
                    linkedTipMatches = !!linkedSourceId && sourceHint(row) && decimalId(row.pre_msg_id) === linkedSourceId;
                }
                if (blocksReply(row) && (!blockedId || newerId(rowId, blockedId))) blockedId = rowId;
                if (!hintRow(row) && !warnCardRow(row) && (!businessId || newerId(rowId, businessId))) { business = row; businessId = rowId; }
            }
            var linkedBuyer = businessId === linkedSourceId && business?.type === 0 && business.from?.role === "user" &&
                (business.is_aut === 0 || business.is_aut === undefined) &&
                (business.manual_reply === 0 || business.manual_reply === undefined);
            lm = validTail && tailFound && !blocksReply(lm) && (!opaqueHistory.size || (linkedTipMatches && linkedBuyer)) &&
                !(blockedId && businessId && (blockedId === businessId || newerId(blockedId, businessId))) ? business : null;
        }
        var messageId = lm ? identifier(lm.msg_id) : "";
        var fromUid = lm ? identifier(lm.from && lm.from.uid) : "";
        var fromRole = lm && lm.from ? String(lm.from.role || "") : "";
        var isBuyer = fromUid === conv && (fromRole === "" || fromRole === "user");
        var textRaw = lm ? (str(lm.content) || str(lm.text)) : "";
        var msgType = lm ? Number(lm.type) : NaN;

        // A corroborating proof for the official panel, without a UI action
        // or a history request. Real selection is still verified before send.
        if (sourceCardReview) {
            return !!(record && lm && (opaqueHistory.size || linkedBuyerText) && scopedRow(lm) && isBuyer && msgType === 0 &&
                textRaw.trim() && decimalId(expected.message_id) === messageId &&
                routeOk() && str(window.global_mall_id) === expected.shop_id &&
                str(window.uid) === expected.operator_id && String(performance.timeOrigin) === expected.document_epoch);
        }

        // 预警卡尾会话（hinted）：卡下方业务行是买家的 type=8 售后诉求
        // （content 即买家文本），与 type=0 文本同样可回复。仅 hinted 场景
        // 放行 type=8——裸 type=8 尾维持既有语义，不扩大可回复面。
        var imageUrl = conv && record && lm === record.lastMessage && isBuyer && decimalId(messageId) ? buyerImageUrl(lm) : "";
        if (imageUrl) {
            var imageHistory = record.messageList, imageTail = imageHistory?.[imageHistory.length - 1];
            if (!Array.isArray(imageHistory) || imageHistory.length > 1000 || decimalId(imageTail?.msg_id) !== messageId ||
                    buyerImageUrl(imageTail) !== imageUrl ||
                    imageHistory.filter(row => decimalId(row?.msg_id) === messageId).length !== 1) imageUrl = "";
        }
        if (imageTailReview) {
            return !!(imageUrl && decimalId(expected.message_id) === messageId &&
                routeOk() && str(window.global_mall_id) === expected.shop_id &&
                str(window.uid) === expected.operator_id && String(performance.timeOrigin) === expected.document_epoch);
        }
        var video = false;
        if (conv && record && lm === record.lastMessage && isBuyer && decimalId(messageId) &&
                buyerVideo(lm) && scopedRow(lm) && !blocksReply(lm)) {
            const rows = record.messageList, tail = Array.isArray(rows) ? rows.at(-1) : null;
            video = !!(tail && rows.length <= 1000 && decimalId(tail.msg_id) === messageId &&
                buyerVideo(tail) && scopedRow(tail) && !blocksReply(tail) && tail.content === lm.content &&
                rows.filter(row => decimalId(row?.msg_id) === messageId).length === 1);
        }
        if (videoTailReview) return video && decimalId(expected.message_id) === messageId && routeOk() &&
            str(window.global_mall_id) === expected.shop_id && str(window.uid) === expected.operator_id &&
            String(performance.timeOrigin) === expected.document_epoch;
        if (video) {
            result.messages.push({message_id: messageId, id_kind: "platform", direction: "inbound",
                conversation_id: conv, text: "[视频]", kind: "video"});
        } else if (imageUrl) {
            result.messages.push({message_id: messageId, id_kind: "platform", direction: "inbound",
                conversation_id: conv, text: "[图片]", kind: "image", image_url: imageUrl});
        } else if (conv && record && lm && isBuyer && !blocksReply(lm) &&
                (msgType === 0 || (hinted && msgType === 8 && !warnCardRow(lm))) &&
                messageId && textRaw) {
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
            if (cfg.skip_remote_goods_history === true && record.lastMessage == null &&
                    Array.isArray(record.messageList) && record.messageList.length === 0) {
                problem(result, "CONVERSATION_NATIVE_HISTORY_EMPTY");
            }
        } else {
            // Latest is an outbound/system message: baseline only, not replyable.
            problem(result, "LATEST_MESSAGE_NOT_UNREPLIED_BUYER_TEXT");
        }

        // Product enrichment belongs to the reply snapshot. The send guard
        // must finish using the current page state without a history request.
        result.goods_id = mode === "snapshot" && result.messages.length ? resolveGoodsId(conv) : "";

        result.latest_message = result.messages.length ? result.messages[result.messages.length - 1] : null;
        result.latest_inbound = result.latest_message;

        // Recent turns of the selected conversation, oldest first, newest last.
        // Only rows already loaded by the page are used: no extra request, no
        // other conversation, and never the message being answered right now.
        (function () {
            var rows = record && record.messageList;
            if (!conv || !Array.isArray(rows)) return;
            var shopId = result.identity.shop_id;
            if (!shopId) return;
            var out = [], seen = new Set();
            var hi, row, rid, txt, buyer, customer, seller;
            for (hi = rows.length - 1; hi >= 0 && out.length < 12; hi--) {
                row = rows[hi];
                // Live pages mix in system and card turns (type 31 service
                // hints, type 64 return-package cards). Only plain text turns
                // (type 0) may become context, the same standard the current
                // message has to meet, so a system notice is never presented
                // to the model as something the buyer said.
                if (!row || (row.type !== 0 && row.type !== '0') || row.template_name === 'user_goods_card') continue;
                rid = identifier(row.msg_id);
                if (opaqueHistory.has(rid)) continue;
                txt = str(row.content) || str(row.text);
                if (!rid || rid === messageId || seen.has(rid) || !txt.trim()) continue;
                buyer = row.from?.role === 'user';
                customer = buyer ? row.from : row.to;
                seller = buyer ? row.to : row.from;
                if (customer?.role !== 'user' || str(customer.uid) !== conv || seller?.role !== 'mall_cs' ||
                        (str(seller.uid) !== shopId && str(seller.mall_id) !== shopId) ||
                        ('uid' in seller && str(seller.uid) !== shopId) ||
                        ('mall_id' in seller && str(seller.mall_id) !== shopId)) continue;
                seen.add(rid);
                out.push({message_id: rid, direction: buyer ? 'inbound' : 'outbound', conversation_id: conv,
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
            && result.latest_message.direction === "inbound");

        result.baseline = {
            document_epoch: String(performance.timeOrigin),
            message_ids: result.messages.map(function (m) { return m.message_id; }),
            latest_message_id: result.latest_message ? result.latest_message.message_id : "",
            latest_inbound_id: result.latest_inbound ? result.latest_inbound.message_id : "",
            latest_inbound_text: result.latest_inbound ? result.latest_inbound.text : "",
            latest_inbound_kind: result.latest_inbound ? result.latest_inbound.kind : ""
        };
        if (imageUrl) result.baseline.latest_inbound_image_url = imageUrl;
        if (lm && repeatNoticeId) result.baseline.repeat_answer_notice_id = repeatNoticeId;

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
                if (verifiedShippingChain?.source === messageId) {
                    for (const noticeId of verifiedShippingChain.notices) {
                        if (!seenIds.has(noticeId)) modelIds.push(noticeId);
                    }
                }
                modelIds.push(messageId);
                result.baseline.model_message_ids = modelIds;
                result.baseline.model_count = modelIds.length;
                result.baseline.tail_server_id = messageId;
            } else problem(result, "CONVERSATION_MODEL_BASELINE_UNVERIFIED");
        }

        result.replyable = !!(result.diagnostics.length === 0 && result.account_identity_verified
            && result.at_latest && result.composer_empty && result.send_enabled
            && str(result.latest_message.text).trim().length > 0);

        result.shop_id = result.identity.shop_id;
        result.operator_id = result.identity.operator_id;
        result.customer_id = result.identity.customer_id;
        result.conversation_id = result.identity.conversation_id;
        if (verifiedPanelAnswer) result.pdd_panel_answer = verifiedPanelAnswer;
        return result;
    }

    if (mode === "snapshot" || mode === "staff_followup" || mode === "verify_source_card_history" || mode === "verify_buyer_image_tail" || mode === "verify_buyer_video_tail") return readSnapshot();

    // Prepare a single-use native key transaction. Synthetic DOM clicks are
    // ignored by the merchant page; only its normal native input path sends.
    var blocked = function (code, before, detail) {
        var result = {status: "BLOCKED", submitted: false, confirmed: false,
                dispatch_nonce: expected && expected.dispatch_lease ? expected.dispatch_lease.nonce : "",
                side_effect_started: false,
                diagnostics: [code], before: before || null};
        if (detail) result.preflight_detail = detail;
        return result;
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
    var contextIssue = function (current, ownedDraft) {
        if (!expected || !expected.identity || current.account_identity_verified !== true ||
                current.identity.shop_id !== expected.identity.shop_id ||
                current.identity.operator_id !== expected.identity.operator_id) return "PDD_SEND_ACCOUNT_CHANGED";
        if (current.identity.customer_id !== expected.identity.customer_id ||
                current.identity.conversation_id !== expected.identity.conversation_id)
            return "PDD_SEND_CONVERSATION_CHANGED";
        var live = current.baseline, held = expected.baseline;
        if (!live || !held || live.document_epoch !== held.document_epoch)
            return "PDD_SEND_DOCUMENT_CHANGED";
        if (current.at_latest !== true || live.latest_message_id !== held.latest_message_id ||
                live.latest_inbound_id !== held.latest_inbound_id ||
                live.latest_inbound_text !== held.latest_inbound_text ||
                live.latest_inbound_kind !== held.latest_inbound_kind ||
                live.latest_inbound_image_url !== held.latest_inbound_image_url) return "PDD_SEND_TAIL_CHANGED";
        if (held.repeat_answer_notice_id) {
            const previous = expected.history?.at(-1), currentPrevious = current.history?.at(-1);
            if (previous?.direction !== "outbound" || currentPrevious?.direction !== "outbound" ||
                previous.message_id !== currentPrevious.message_id || previous.text !== currentPrevious.text)
                return "PDD_SEND_HISTORY_CHANGED";
        }
        if (!sameBaseline(live, held)) return "PDD_SEND_HISTORY_CHANGED";
        if (current.attachments_present !== false ||
                (current.composer_empty !== true && ownedDraft !== true)) return "PDD_SEND_DRAFT_OR_ATTACHMENT";
        if (current.send_enabled !== true) return "PDD_SEND_CONTROL_UNAVAILABLE";
        if (!current.diagnostics.every(function(code) {
                return ownedDraft === true && code === "MANUAL_INPUT_PRESENT";
            })) return "PDD_SEND_SNAPSHOT_UNVERIFIED";
        return "";
    };
    var beforeIssue = contextIssue(before);
    if (!before.replyable || beforeIssue)
        return blocked("SEND_PREFLIGHT_CHANGED", before, beforeIssue || "PDD_SEND_SNAPSHOT_UNVERIFIED");
    var sameContext = function (current, ownedDraft) { return !contextIssue(current, ownedDraft); };

    var ta = document.querySelector("textarea#replyTextarea");
    if (!ta) return blocked("COMPOSER_UNAVAILABLE", before);
    if (!attempts) {
        attempts = new Map();
        Object.defineProperty(window, slot, {value: attempts});
    }
    if (attempts.size >= 4096) return blocked("SEND_ATTEMPT_LIMIT", before);
    attempts.set(lease.nonce, "preparing");
    var setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
    // Sending needs a fresh platform history. Releasing our own unsent text
    // only needs the original textarea, document, account and customer.
    var ownsDraft = true;
    function noticeEdit(event) {
        if (event.isTrusted === true || ta.value !== text) ownsDraft = false;
    }
    function stopTrackingDraft() { ta.removeEventListener?.("input", noticeEdit, true); }
    function releaseOwnedDraft(current) {
        stopTrackingDraft();
        if (!ownsDraft || ta.value !== text || document.querySelector("textarea#replyTextarea") !== ta ||
                String(performance.timeOrigin) !== before.baseline.document_epoch ||
                current.account_identity_verified !== true ||
                !Object.keys(before.identity).every(function (key) { return current.identity[key] === before.identity[key]; })) return;
        ownsDraft = false;
        setter.call(ta, "");
        ta.dispatchEvent(new Event("input", {bubbles:true}));
    }
    ta.addEventListener?.("input", noticeEdit, true);
    setter.call(ta, text);
    ta.dispatchEvent(new Event("input", {bubbles: true}));

    var after = readSnapshot();
    if (!leaseCurrent() || !ownsDraft || !sameContext(after, true) || ta.value !== text) {
        releaseOwnedDraft(after);
        return blocked("SEND_CONTEXT_CHANGED_AFTER_INPUT", before);
    }
    var btn = findSendButton();
    if (!btn || btn.disabled) {
        releaseOwnedDraft(after);
        return blocked("SEND_CONTROL_UNVERIFIED", before);
    }
    var attempt = {status:"prepared", identity:JSON.parse(JSON.stringify(before.identity)),
        baseline:JSON.parse(JSON.stringify(before.baseline)), text:text, input_method:"owned_qt_enter_v1"};
    attempts.set(lease.nonce, attempt);
    var detach = function () { window.removeEventListener("keydown", guard, true); };
    attempt.cancel = function (reason) {
        if (attempt.status !== "prepared") return;
        attempt.status = "blocked";
        attempt.reason = reason;
        detach();
        releaseOwnedDraft(readSnapshot());
    };
    var guard = function (event) {
        if (event.key !== "Enter") return;
        // Validate in the renderer at the key's arrival, not merely before an
        // asynchronous browser IPC. Do not call internal platform send methods.
        var current = readSnapshot();
        if (attempt.status !== "prepared" || event.isTrusted !== true
                || event.target !== ta || document.activeElement !== ta
                || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey
                || !leaseCurrent() || !ownsDraft || !sameContext(current, true) || ta.value !== text) {
            event.preventDefault(); event.stopImmediatePropagation();
            attempt.cancel("SEND_NATIVE_CONTEXT_CHANGED"); return;
        }
        stopTrackingDraft();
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
