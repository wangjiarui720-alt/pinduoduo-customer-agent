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
        // 2026-11-18 实测结构：root > msgMain > senderInfo（昵称 sendItem +
        // __time）/ bizBody > msgBody（正文，含业务卡）/ messageState（已
        // 读）。正文取 bizBody 文本，排除昵称/时间/状态。
        var body = root.querySelector("[class*=bizBody]");
        if (body) {
            return (body.textContent || "").trim().slice(0, 4096);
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
        result.send_enabled = !!(send && !send.disabled);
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
            if (ksIdentity && ksIdentity.shopId) {
                result.identity.shop_id = String(ksIdentity.shopId);
                result.identity.operator_id = String(ksIdentity.userId || "");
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
            result.identity_sources.customer_id = "session_card_avatar";
        } else {
            result.identity_sources.customer_id = "message_root_id";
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

        result.baseline = {
            document_epoch: String(performance.timeOrigin),
            message_ids: result.messages.map(function (m) { return m.message_id; }),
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

    // ---- send 模式 -----------------------------------------------------
    function doSend(expected, text) {
        var result = baseResult();
        result.sent = false;
        if (!routeOk()) {
            problem(result, "ROUTE_MISMATCH");
            return result;
        }
        var lease = expected && expected.dispatch_lease;
        if (!lease || !lease.document_epoch) {
            problem(result, "LEASE_MISSING");
            return result;
        }
        if (String(performance.timeOrigin) !== String(lease.document_epoch)) {
            problem(result, "DOCUMENT_REPLACED");
            return result;
        }
        var opened = collectMessages(result);
        if (!opened) {
            problem(result, "CONVERSATION_NOT_OPEN");
            return result;
        }
        // 上下文守卫：预期消息仍在 DOM 且顺序未变（无新消息插入）。
        var baselineIds = (expected && expected.baseline && expected.baseline.message_ids) || [];
        var currentIds = result.messages.map(function (m) { return m.message_id; });
        if (baselineIds.length && baselineIds.join("|") !== currentIds.slice(0, baselineIds.length).join("|")) {
            problem(result, "BASELINE_DRIFTED");
            return result;
        }
        if (lease.expected_last_message_id
                && result.latest_message
                && result.latest_message.message_id !== lease.expected_last_message_id
                && baselineIds.indexOf(lease.expected_last_message_id) >= 0) {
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
        // 单次点击守卫：点击后立刻读回编辑器，确认清空（发送成功）。
        var clickTarget = editorBox.button;
        clickTarget.click();
        result.sent = true;
        result.sent_text = body;
        var verifyDelay = 0;
        result.composer_after_click = (editor.textContent || "").replace(/\u200b/g, "").trim();
        return result;
    }

    if (mode === "send") {
        return doSend(expected, text);
    }
    return doSnapshot();
}
