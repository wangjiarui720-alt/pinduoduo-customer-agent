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

        // Inactive tabs can retain a second row marked active. Use the visible
        // selection and require one matching official conversation record.
        var sourceCardReview = mode === "verify_source_card_history";
        var imageTailReview = mode === "verify_buyer_image_tail", conv;
        if (sourceCardReview || imageTailReview) {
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
        function resolveGoodsId(buyer) {
            var live = goodsFromRows(record && record.messageList);
            if (live) return live;
            if (interventionRow(record?.lastMessage)) {
                // The owned pending reader already looked up the same 100 rows.
                // Use its result only for this exact account, question and notice.
                var ingress = window.__duoduo_pdd_native_ingress_v1__;
                var held = ingress?.histories instanceof Map ? ingress.histories.get(buyer) : null;
                var goods = held?.goodsContext, age = Date.now() - held?.checkedAt;
                if (ingress?.disconnected !== true && ingress?.epoch === String(performance.timeOrigin) &&
                    held?.verified === true && goods?.shop === result.identity.shop_id &&
                    goods.operator === result.identity.operator_id && held.mid === decimalId(lm.msg_id) &&
                    held.noticeId === decimalId(record.lastMessage.msg_id) && held.content === lm.content &&
                    age >= 0 && age < 30000 && (goods.gid === "" || decimalId(goods.gid))) return goods.gid;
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
            return row.from.role === 'user' && row.is_aut === 0 && !blocksReply(row) &&
                (row.manual_reply === undefined || row.manual_reply === 0);
        }
        function linkedServiceTodoBuyer(tip, rows) {
            var tipId = decimalId(tip.msg_id);
            if (!tipId || !scopedRow(tip) || !unmutedBuyerRow(tip) || tip.no_unreply_hint !== 1 ||
                    !Array.isArray(rows) || rows.length < 4 || rows.length > 1000) return null;
            var byId = new Map();
            for (var row of rows) {
                var id = decimalId(row?.msg_id);
                if (!id || byId.has(id) || newerId(id, tipId) || !scopedRow(row)) return null;
                byId.set(id, row);
            }
            // The store array's iteration order can vary. Match the newest
            // four IDs and require every link, including the held tip.
            var ids = Array.from(byId.keys()).sort((a, b) => newerId(a, b) ? -1 : 1).slice(0, 4);
            var [head, prior, robot, question] = ids.map(id => byId.get(id));
            var chain = [head, prior, robot, question];
            if (ids[0] !== tipId || head.content !== tip.content || decimalId(tip.pre_msg_id) !== ids[1] ||
                    !serviceTodoRow(head) || !serviceTodoRow(prior) || robot.type !== 31 ||
                    robot.template_name !== 'merchant_robot_system_hint_to_merchant_alone_text' ||
                    !chain.every(unmutedBuyerRow) ||
                    chain.slice(0, 3).some((row, index) =>
                        row.no_unreply_hint !== 1 || decimalId(row.pre_msg_id) !== ids[index + 1])) return null;
            var hintFields = ["is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
                "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system"];
            return question.type === 0 && typeof question.content === "string" && question.content.trim() &&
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

        function interventionBuyer(tip, rows) {
            if (!decimalId(record?.unReplyTs) || !Array.isArray(rows) || rows.length < 2 || rows.length >= 1000)
                return null;
            var [question, loaded] = rows.slice(-2);
            var ids = rows.map(row => decimalId(row?.msg_id));
            if (ids.some((id, index) => !id || (index > 0 && !newerId(id, ids[index - 1])))) return null;
            var sourceId = decimalId(question.msg_id);
            var repeat = repeatAnswerRow(tip);
            var prior = rows.at(-3);
            if (repeat && (cfg.pdd_repeat_answer_review !== true || !scopedRow(prior) || prior.type !== 0 ||
                    prior.from.role !== "mall_cs" || prior.template_name !== "mall_robot_text_msg" ||
                    blocksReply(prior) || typeof prior.content !== "string" || !prior.content.trim() ||
                    prior.content.length > 2000)) return null;
            var sameBuyer = row => scopedRow(row) && row.from.role === "user" && !blocksReply(row) &&
                (row.is_aut === 0 || ((repeat || merchantReminderRow(tip)) && row.is_aut === undefined)) &&
                (row.manual_reply === undefined || row.manual_reply === 0);
            var exactNotice = row => interventionRow(row) && row.template_name === tip.template_name &&
                decimalId(row.msg_id) === ids[ids.length - 1] && decimalId(row.pre_msg_id) === sourceId &&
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
            if (tip?.type !== 8 || tip.template_name !== "no_aftersales_hosting_warning_card" ||
                    !Array.isArray(rows) || rows.length < 4 || rows.length >= 1000) return null;

            // Only this observed contiguous platform sequence is transparent.
            // Earlier entries cannot move past this question or repeat an ID.
            var [question, warning, mediation, hosting] = rows.slice(-4);
            var ids = rows.map(row => decimalId(row?.msg_id));
            if (new Set(ids).size !== ids.length ||
                    ids.some((id, index) => !id || (index > 0 && !newerId(id, ids[index - 1])))) return null;
            var unmuted = row => scopedRow(row) && row.from.role === "user" && !blocksReply(row) &&
                (row.is_aut === undefined || row.is_aut === 0) &&
                (row.manual_reply === undefined || row.manual_reply === 0);
            if (![question, warning, mediation, hosting, tip].every(unmuted) ||
                    hosting.type !== 8 || hosting.template_name !== tip.template_name ||
                    decimalId(tip.msg_id) !== decimalId(hosting.msg_id) || tip.content !== hosting.content ||
                    decimalId(tip.pre_msg_id) !== decimalId(hosting.pre_msg_id) ||
                    warning.type !== 8 || warning.template_name !== "dispute_warning" ||
                    mediation.type !== 64 || mediation.template_name !== "aftersale_mediate_process_chat_v2" ||
                    mediation.no_unreply_hint !== 1 ||
                    [tip, hosting, warning].some(row => (row.no_unreply_hint ?? 0) !== 0) ||
                    decimalId(hosting.pre_msg_id) !== decimalId(mediation.msg_id) ||
                    decimalId(mediation.pre_msg_id) !== decimalId(warning.msg_id) ||
                    decimalId(warning.pre_msg_id) !== decimalId(question.msg_id)) return null;
            return question.type === 0 && question.template_name == null &&
                typeof question.content === "string" && question.content.trim() &&
                !("context" in question) && !("mall_context" in question) &&
                ["is_system_hint", "is_system_hint_mall", "is_system_hint_user", "system_hint",
                 "no_unreply_hint", "no_reply_hint", "is_system_message", "is_system"].every(
                    key => !Object.hasOwn(question, key) || question[key] === 0) ? question : null;
        }

        var afterSalesBuyer = linkedAfterSalesBuyer(lm, record?.messageList);
        var hinted = false, opaqueHistory = new Set();
        if (interventionRow(lm)) {
            lm = interventionBuyer(lm, record.messageList);
        } else if (serviceTodoRow(lm)) {
            lm = linkedServiceTodoBuyer(lm, record.messageList);
        } else if (afterSalesBuyer) {
            lm = afterSalesBuyer;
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
            return !!(record && lm && (opaqueHistory.size || afterSalesBuyer) && scopedRow(lm) && isBuyer && msgType === 0 &&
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
        if (imageUrl) {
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
        if (lm && repeatAnswerRow(record.lastMessage))
            result.baseline.repeat_answer_notice_id = decimalId(record.lastMessage.msg_id);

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
            && str(result.latest_message.text).trim().length > 0);

        result.shop_id = result.identity.shop_id;
        result.operator_id = result.identity.operator_id;
        result.customer_id = result.identity.customer_id;
        result.conversation_id = result.identity.conversation_id;
        if (verifiedPanelAnswer) result.pdd_panel_answer = verifiedPanelAnswer;
        return result;
    }

    if (mode === "snapshot" || mode === "verify_source_card_history" || mode === "verify_buyer_image_tail") return readSnapshot();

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
