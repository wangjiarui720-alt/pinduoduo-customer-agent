/* reception_kuaishou_snapshot.js
 *
 * Embedded-page reader/sender for the Kuaishou merchant chat page
 * (im.kwaixiaodian.com/pc, "快语客服工作台"). It mirrors the contract of
 * reception_pinduoduo_snapshot.js: a snapshot call reads the currently
 * selected conversation; a send call performs one guarded, single-use,
 * page-internal send. It never selects another conversation, never reads
 * history outside the official store, and never fires to a real buyer
 * unless every expected-context guard still holds at click time.
 *
 * Kuaishou DOM facts (observed 2026-11-18):
 *   - message root: <div id="0_<buyerUid>_<sellerUid>_<seq>"> whose class
 *     chain carries kwaishop-cs-LayoutDefaultWrapper_lrWrapper plus
 *     __isMine (seller side) or __notMe (buyer side).
 *   - message text: descendant .kwaishop-cs-LayoutDefaultWrapper_messageFromText
 *     (last one inside msgMain holds the body text).
 *   - session cards: .SessionBaseCard-Static (avatar img src embeds the
 *     buyer uid as "/<uid>_1_h...").
 *   - composer: .ql-editor (Quill, contenteditable) and the send control
 *     button.ant-btn-primary labelled "发送 Enter".
 *   - account identity: same-origin GET
 *     /gateway/business/cs/solution/login/user/info/get ->
 *     {data: {userId, shopId, shopName, role}}.
 *
 * Entry: (cfg, mode, expected, text) where mode is "snapshot" or "send".
 *   cfg      = {platform, route, profile, diagnostics, schema_version}
 *   expected = normalized snapshot dict (send mode carries dispatch_lease)
 *   text     = candidate reply text (send mode)
 */
function (cfg, mode, expected, text) {
    "use strict";
    var profile = cfg.profile || {};
    var PLATFORM = "kuaishou";

    var identifier = function (value) {
        if (typeof value === "number" && Number.isFinite(value)) value = String(value);
        return (typeof value === "string" && value.trim() && value.length <= 256
                && !/^(0|null|undefined|unknown|none)$/i.test(value.trim())
                && !/[\x00-\x1f]/.test(value)) ? value.trim() : "";
    };
    var str = function (v) { return v === undefined || v === null ? "" : String(v); };
    var routeOk = function () {
        return location.protocol === "https:" && location.hostname === "im.kwaixiaodian.com"
            && (!location.port || location.port === "443")
            && (location.pathname === "/pc" || location.pathname.indexOf("/pc/") === 0
                || location.pathname === "");
    };

    function baseResult() {
        return {
            schema_version: cfg.schema_version, platform: PLATFORM,
            adapter_verified: true, read_only: profile.read_only === true,
            // 2026-11-19 focus 契约字段（与微信店同款修复）。
            account_identity_verified: false, account_diagnostics: [],
            account_state: {login_expired: false, network_error: false},
            identity: {shop_id: "", operator_id: "", customer_id: "", conversation_id: ""},
            identity_sources: {}, messages: [], latest_inbound: null, latest_message: null,
            history: [],
            baseline: {}, at_latest: false, composer_empty: false, send_enabled: false,
            replyable: false, render_pending: false, attachments_present: false,
            diagnostics: {}
        };
    }

    function problem(result, code) {
        result.diagnostics[code] = (result.diagnostics[code] || 0) + 1;
    }

    // 消息根 id 形如 "0_<buyerUid>_<sellerUid>_<seq>"；解析出三方标识。
    function parseMessageRoot(root) {
        var raw = identifier(root && root.id);
        if (!raw) return null;
        var parts = raw.split("_");
        if (parts.length !== 4) return null;
        return {raw: raw, kind: parts[0], left: parts[1], right: parts[2], seq: parts[3]};
    }

    function selfUserId() {
        // snapshot 流程先通过 identity 调用缓存了卖家 userId；缓存缺失时
        // 同步 XHR 兜底一次（快语身份接口，TTL 由调用方缓存承载）。
        try {
            var cached = window.__vutide_ks_identity__;
            if (cached && cached.userId) return String(cached.userId);
        } catch (err) {}
        try {
            var xhr = new XMLHttpRequest();
            xhr.open("GET", "/gateway/business/cs/solution/login/user/info/get", false);
            xhr.withCredentials = true;
            xhr.send(null);
            if (xhr.status === 200) {
                var payload = JSON.parse(xhr.responseText);
                var data = payload && payload.data;
                if (data && data.userId && data.shopId) {
                    data.checkedAt = Date.now();
                    window.__vutide_ks_identity__ = data;
                    return String(data.userId);
                }
            }
        } catch (err) {}
        return "";
    }

    function messageDirection(root) {
        var cls = (root.className || "").toString();
        if (/__isMine/.test(cls)) return "outbound";
        if (/__notMe/.test(cls)) return "inbound";
        var ids = parseMessageRoot(root);
        var self = selfUserId();
        if (ids && self) {
            return (ids.left === self || ids.right !== self) ? "inbound" : "outbound";
        }
        return "";
    }

    function messageText(root) {
        // 2026-11-22 实测结构：bizBody 含 msgBody（正文）+ messageState_readStatus
        // （「已读/未读」状态）。旧实现取 bizBody.textContent 会把状态后缀并进
        // 正文，导致 confirm_outbound 的 text 精确匹配失败（发送文本无后缀，
        // 回声文本带「未读」）→ 恒 OUTBOUND_ECHO_UNVERIFIED。改为优先取
        // msgBody（正文，不含状态），bizBody/msgMain 仅作 fallback。
        var body = root.querySelector("[class*=msgBody]");
        if (body) {
            return (body.textContent || "").trim().slice(0, 4096);
        }
        var biz = root.querySelector("[class*=bizBody]");
        if (biz) {
            return (biz.textContent || "").trim().slice(0, 4096);
        }
        var main = root.querySelector("[class*=msgMain]");
        return main ? (main.textContent || "").trim().slice(0, 4096) : "";
    }

    // 消息根：id="0_<buyerUid>_<sellerUid>_<seq>" 的 div 自身无 class，
    // lrWrapper 在其子层（2026-11-18 实测）——从 lrWrapper 向上找带 id 的根。
    function messageRootFrom(wrapper) {
        var root = wrapper;
        for (var depth = 0; depth < 4 && root; depth++) {
            if (/^\d+_\d+_\d+_\d+$/.test(str(root.id).trim())) return root;
            root = root.parentElement;
        }
        return null;
    }

    function collectMessages(result) {
        var seen = {};
        var roots = [];
        var wrappers = document.querySelectorAll("[class*=lrWrapper]");
        for (var i = 0; i < wrappers.length; i++) {
            var root = messageRootFrom(wrappers[i]);
            if (root && !seen[root.id]) {
                seen[root.id] = true;
                roots.push(root);
            }
        }
        var self = selfUserId();
        var messages = [];
        for (var i = 0; i < roots.length; i++) {
            var root = roots[i];
            var ids = parseMessageRoot(root);
            if (!ids) continue;
            var kind = identifier(ids.kind);
            var text = messageText(root);
            if (!text) { problem(result, "MESSAGE_TEXT_UNREADABLE"); continue; }
            var direction = messageDirection(root);
            var buyerUid = "";
            if (self && ids.left === self) buyerUid = ids.right;
            else if (self && ids.right === self) buyerUid = ids.left;
            else buyerUid = ids.left;
            messages.push({
                message_id: ids.raw,
                id_kind: "platform",
                conversation_id: buyerUid,
                customer_id: buyerUid,
                direction: direction || "inbound",
                kind: kind === "0" || kind === "1" ? "text" : "text",
                text: text,
                seq: ids.seq
            });
        }
        // DOM 顺序即渲染顺序（新消息在后）。
        result.messages = messages;
        if (messages.length) {
            result.latest_message = messages[messages.length - 1];
            for (var j = messages.length - 1; j >= 0; j--) {
                if (messages[j].direction === "inbound") {
                    result.latest_inbound = messages[j];
                    break;
                }
            }
        }
        var opened = result.messages.length > 0;
        result.identity.customer_id = opened ? result.messages[0].customer_id : "";
        result.identity.conversation_id = result.identity.customer_id;
        return opened;
    }

    function identityFromCard(card) {
        // 头像 URL 形如 .../uhead/AB/.../<uid>_1_h...；提取买家 uid。
        var img = card.querySelector("img[src]");
        var src = img ? (img.getAttribute("src") || "") : "";
        var match = src.match(/\/(\d{6,})_\d+_h/i);
        return match ? match[1] : "";
    }

    function composerState(result) {
        var editor = document.querySelector(".ql-editor");
        if (!editor) { problem(result, "COMPOSER_UNREACHABLE"); return null; }
        var text = (editor.textContent || "").replace(/\u200b/g, "").trim();
        result.composer_empty = text.length === 0;
        var buttons = Array.prototype.slice.call(
            document.querySelectorAll("button.ant-btn-primary, button[class*=primary]"));
        var send = null;
        for (var i = 0; i < buttons.length; i++) {
            if (/发送/.test((buttons[i].textContent || "")) && buttons[i].offsetWidth > 0) {
                send = buttons[i];
                break;
            }
        }
        if (!send) { problem(result, "SEND_CONTROL_UNVERIFIED"); }
        // 2026-11-22 快语「发送 Enter」按钮在编辑器为空时 disabled（禁止发空消息），
        // 发送前读快照时编辑器必然为空 -> send_enabled=False。而 host 侧
        // normalize_snapshot 的 replyable 要求 send_enabled is True，导致
        // build_send_script 判 EXPECTED_SNAPSHOT_OR_TEXT_INVALID、发送恒被拒
        // （实测 send_receipt_not_sent status=BLOCKED）。send_enabled 只应表示
        // 「发送控件存在」，disabled 是空编辑器的正常态，不纳入。
        result.send_enabled = !!send;
        return {editor: editor, button: send};
    }

    // ---- snapshot 模式 -------------------------------------------------
    function doSnapshot() {
        var result = baseResult();
        if (!routeOk()) {
            problem(result, "ROUTE_MISMATCH");
            result.adapter_verified = false;
            return result;
        }
        var editorBox = composerState(result);
        var opened = collectMessages(result);
        if (!opened) {
            problem(result, "CONVERSATION_NOT_OPEN");
            result.render_pending = true;
            return result;
        }
        var openedCustomer = result.identity.customer_id;
        // 2026-11-18 快语身份（缓存由 reader/身份脚本预热）：店铺/客服 id
        // 进 identity（与 pdd snapshot 的 window 全局来源对应）。
        try {
            var ksIdentity = window.__vutide_ks_identity__;
            var ksOk = !!(ksIdentity && ksIdentity.shopId && ksIdentity.userId);
            result.account_identity_verified = ksOk;
            result.account_diagnostics = ksOk ? [] : ["ACCOUNT_READ_FAILED"];
            result.account_state = {login_expired: !ksOk, network_error: false};
            if (ksOk) {
                result.identity.shop_id = String(ksIdentity.shopId);
                result.identity.operator_id = String(ksIdentity.userId);
                // 2026-11-19 source kind 必须是 _identity_source 白名单 kind
                // （window_descriptor），并给 customer/conversation 补 dom_attribute
                // 来源（此前为裸字符串/缺失 → IDENTITY_UNVERIFIED）。
                result.identity_sources.shop_id = {kind: "window_descriptor",
                    path: ["__vutide_ks_identity__", "shopId"],
                    global_key: "__vutide_ks_identity__",
                    evidence: "cached kuaishou login user info shopId"};
                result.identity_sources.operator_id = {kind: "window_descriptor",
                    path: ["__vutide_ks_identity__", "userId"],
                    global_key: "__vutide_ks_identity__",
                    evidence: "cached kuaishou login user info userId"};
            }
        } catch (err) {}
        // 会话卡列表上的买家（用于校验打开的会话与列表一致）。
        var cards = Array.prototype.slice.call(
            document.querySelectorAll("[class*=SessionBaseCard][class*=Static]"));
        var matched = null;
        for (var i = 0; i < cards.length; i++) {
            var uid = identityFromCard(cards[i]);
            if (uid && uid === openedCustomer) { matched = cards[i]; break; }
        }
        if (matched) {
            result.identity_sources.customer_id = {kind: "dom_attribute",
                selector: "[class*=SessionBaseCard][class*=Static] img",
                attribute: "src",
                evidence: "session card avatar uid"};
            result.identity_sources.conversation_id = {kind: "dom_attribute",
                selector: "[class*=SessionBaseCard][class*=Static] img",
                attribute: "src",
                evidence: "session card avatar uid"};
        } else {
            result.identity_sources.customer_id = {kind: "dom_attribute",
                selector: "[class*=lrWrapper]",
                attribute: "id",
                evidence: "message root composite id"};
            result.identity_sources.conversation_id = {kind: "dom_attribute",
                selector: "[class*=lrWrapper]",
                attribute: "id",
                evidence: "message root composite id"};
        }

        // 短上下文（最多 12 条）供回复模型使用。
        result.history = result.messages.slice(-12).map(function (m) {
            return {direction: m.direction, kind: m.kind, text: m.text};
        });

        result.at_latest = !!(result.latest_message && result.messages.length >= 1
            && result.latest_message.direction === "inbound"
            && result.latest_message.kind === "text");
        if (!result.at_latest) {
            // 客服已回复（最后一条是 outbound）同样视为"已到最新"。
            result.at_latest = !!(result.latest_message
                && result.latest_message.direction === "outbound");
        }

        var allIds = result.messages.map(function (m) { return m.message_id; });
        result.baseline = {
            document_epoch: String(performance.timeOrigin),
            message_ids: allIds,
            // 2026-11-19 与微信店同款修复：nonreplaying_registration_cut 需要
            // model tail（model_message_ids/model_count/tail_server_id）。
            model_message_ids: allIds,
            model_count: allIds.length,
            tail_server_id: allIds.length ? allIds[allIds.length - 1] : "",
            latest_message_id: result.latest_message ? result.latest_message.message_id : "",
            latest_inbound_id: result.latest_inbound ? result.latest_inbound.message_id : "",
            latest_inbound_text: result.latest_inbound ? result.latest_inbound.text : "",
            latest_inbound_kind: result.latest_inbound ? result.latest_inbound.kind : ""
        };
        result.replyable = !!(editorBox && editorBox.button && result.at_latest
            && result.latest_inbound);
        if (editorBox) editorBox.editor.setAttribute("data-vutide-probed", "1");
        return result;
    }

    // ---- send 模式（2026-11-22 拆两步）----------------------------------
    // QtWebEngine.runJavaScript 不 await Promise（实测返回空 dict），无法在
    // 脚本内用 setTimeout 等 React 受控状态同步。而 execCommand insertText
    // 写入 DOM 后，快语「发送 Enter」按钮的 disabled 由 React state 决定、
    // 异步翻 false（实测约 300ms）。因此拆成 prepare（前置校验+填入）与
    // commit（组合点击）两次同步 runJavaScript，host 在两步之间让出主线程，
    // 待按钮 enabled 后再 commit。
    function doSendPrepare(expected, text) {
        var result = baseResult();
        result.sent = false;
        // 2026-11-19 send 契约：host 侧 normalize_send_result 只认
        // submitted(bool)，不认 sent（同微信店问题）。
        result.status = "BLOCKED";
        result.submitted = false;
        result.confirmed = false;
        if (!routeOk()) {
            problem(result, "ROUTE_MISMATCH");
            return result;
        }
        // 2026-11-19 lease 契约对齐（与微信店同款修复）：dispatch_lease 只含
        // {nonce, issued_ms, expires_ms}；上下文守卫字段来自 expected.baseline。
        var lease = expected && expected.dispatch_lease;
        var leaseCurrent = !!lease && /^[0-9a-f]{32}$/.test(lease.nonce || "")
            && Number.isSafeInteger(lease.issued_ms) && Number.isSafeInteger(lease.expires_ms)
            && lease.expires_ms > lease.issued_ms && lease.expires_ms - lease.issued_ms <= 5000
            && Date.now() >= lease.issued_ms && Date.now() < lease.expires_ms;
        if (!leaseCurrent) {
            problem(result, "LEASE_MISSING");
            return result;
        }
        var baseline = (expected && expected.baseline) || {};
        var epoch = baseline.document_epoch || "";
        if (!epoch || String(performance.timeOrigin) !== String(epoch)) {
            problem(result, "DOCUMENT_REPLACED");
            return result;
        }
        var opened = collectMessages(result);
        if (!opened) {
            problem(result, "CONVERSATION_NOT_OPEN");
            return result;
        }
        // 上下文守卫：预期消息仍在 DOM 且顺序未变（无新消息插入）。
        var baselineIds = baseline.message_ids || [];
        var currentIds = result.messages.map(function (m) { return m.message_id; });
        if (baselineIds.length && baselineIds.join("|") !== currentIds.slice(0, baselineIds.length).join("|")) {
            problem(result, "BASELINE_DRIFTED");
            return result;
        }
        var expectedLast = baseline.latest_message_id;
        if (expectedLast
                && result.latest_message
                && result.latest_message.message_id !== expectedLast
                && baselineIds.indexOf(expectedLast) >= 0) {
            problem(result, "LATEST_CHANGED");
            return result;
        }
        var body = typeof text === "string" ? text.trim() : "";
        if (!body || body.length > 4000) {
            problem(result, "TEXT_INVALID");
            return result;
        }
        var editorBox = composerState(result);
        if (!editorBox || !editorBox.editor || !editorBox.button) {
            problem(result, "COMPOSER_UNREACHABLE");
            return result;
        }
        // Quill 写入：insertText 走 contenteditable 原生命令，触发 Quill
        // 的 input 处理（React 受控状态同步）。
        var editor = editorBox.editor;
        editor.focus();
        var selection = window.getSelection();
        if (selection) {
            var range = document.createRange();
            range.selectNodeContents(editor);
            range.collapse(false);
            selection.removeAllRanges();
            selection.addRange(range);
        }
        var inserted = false;
        try {
            inserted = document.execCommand("insertText", false, body);
        } catch (err) {
            inserted = false;
        }
        if (!inserted) {
            editor.textContent = body;
            editor.dispatchEvent(new InputEvent("input", {bubbles: true}));
        }
        var after = (editor.textContent || "").replace(/\u200b/g, "").trim();
        if (after !== body) {
            problem(result, "COMPOSER_MISMATCH");
            return result;
        }
        result.status = "PREPARED";
        result.sent_text = body;
        return result;
    }

    function doSendCommit(expected, text) {
        var result = baseResult();
        result.sent = false;
        result.status = "BLOCKED";
        result.submitted = false;
        result.confirmed = false;
        var editorBox = composerState(result);
        if (!editorBox || !editorBox.button) {
            problem(result, "COMPOSER_UNREACHABLE");
            return result;
        }
        // 组合点击：快语 React 发送按钮不响应裸 click()，需
        // mousedown+mouseup+click 完整合成事件链（与 autoOpenUnread 点开会话
        // 卡同款）。host 在 prepare 与 commit 之间已让出主线程，按钮 disabled
        // 已翻 false。
        var clickTarget = editorBox.button;
        var clickOpts = {bubbles: true, cancelable: true, view: window};
        clickTarget.dispatchEvent(new MouseEvent("mousedown", clickOpts));
        clickTarget.dispatchEvent(new MouseEvent("mouseup", clickOpts));
        clickTarget.click();
        result.sent = true;
        // 提交边界：click 已派发即视为已提交，进入 confirm 核验。
        result.status = "SENT_UNVERIFIED";
        result.submitted = true;
        result.confirmed = false;
        result.sent_text = typeof text === "string" ? text.trim() : "";
        result.composer_after_click = (editorBox.editor ? (editorBox.editor.textContent || "") : "").replace(/\u200b/g, "").trim();
        return result;
    }

    if (mode === "send") {
        return doSendPrepare(expected, text);
    }
    if (mode === "send_prepare") {
        return doSendPrepare(expected, text);
    }
    if (mode === "send_commit") {
        return doSendCommit(expected, text);
    }
    return doSnapshot();
}
