/* reception_weixin_store_snapshot.js
 *
 * Embedded-page reader/sender for the WeChat Store merchant chat page
 * (store.weixin.qq.com/shop/kf, 微信小店客服). Mirrors the contract of
 * reception_kuaishou_snapshot.js / reception_pinduoduo_snapshot.js: a
 * snapshot call reads the currently selected conversation; a send call
 * performs one guarded, single-use, page-internal send. It never selects
 * another conversation and never fires to a real buyer unless every
 * expected-context guard still holds at click time.
 *
 * WeChat Store DOM facts (observed 2026-11-18):
 *   - message root: div.msg[id="<snowflakeId>"][data-type] — data-type=1
 *     for buyer/seller text messages, 24 for system tips (no events).
 *     Direction: inner .message-item carries justify-end (seller, right)
 *     or no justify (buyer, left).
 *   - bubble text: child div[id^=msg_] textContent (excludes the time tip).
 *   - session cards: li.session-item-container[data-room-id] with
 *     .unread-badge and .info-box .user-nickname.
 *   - composer: native textarea#input-textarea (class text-area) and the
 *     send control button.weui-desktop-btn labelled 发送.
 *   - account identity: window.__INITIAL_STATE__ — acctInfo.appId (the
 *     shop's WeChat appId) and kfInfo.openid / userInfo.openid (operator).
 *
 * Entry: (cfg, mode, expected, text) where mode is "snapshot" or "send".
 */
function (cfg, mode, expected, text) {
    "use strict";
    var profile = cfg.profile || {};
    var PLATFORM = "weixin_store";

    var str = function (v) { return v === undefined || v === null ? "" : String(v); };
    // 2026-11-18 回退：/shop 宽匹配；后台首页无消息 DOM 时返回
    // CONVERSATION_NOT_OPEN（render_pending），由调用方周期重试。
    var routeOk = function () {
        return location.protocol === "https:" && location.hostname === "store.weixin.qq.com"
            && (location.pathname === "/shop" || location.pathname.indexOf("/shop/") === 0);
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

    // ---- account identity ------------------------------------------------
    function cachedIdentity() {
        try {
            var st = window.__INITIAL_STATE__;
            if (st && st.acctInfo && st.acctInfo.appId && st.kfInfo && st.kfInfo.openid) {
                return {shop_id: str(st.acctInfo.appId), operator_id: str(st.kfInfo.openid)};
            }
        } catch (err) {}
        return null;
    }
    function selfOpenid() {
        var identity = cachedIdentity();
        return identity ? identity.operator_id : "";
    }

    // ---- message parsing -------------------------------------------------
    function messageDirection(root) {
        var item = root.querySelector(".message-item");
        var cls = item ? (item.className || "").toString() : "";
        if (/justify-end|flex-row-reverse|justify-between/.test(cls) && /justify-end|flex-row-reverse/.test(cls)) {
            return "outbound";
        }
        if (/justify-end/.test(cls)) return "outbound";
        if (/items-center|justify-start/.test(cls) && !/justify-end/.test(cls)) return "inbound";
        return "";
    }

    function messageText(root) {
        // 2026-11-18 实测结构：气泡 [id^=msg_] 内含 .message-time（时间戳）
        // 与正文 .text-msg。clone 后剔除时间节点再取文本，避免正文混入
        // "17:28" 前缀。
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

    function collectMessages(result) {
        var roots = Array.prototype.slice.call(document.querySelectorAll("div.msg[id][data-type]"));
        var messages = [];
        for (var i = 0; i < roots.length; i++) {
            var root = roots[i];
            if (root.getAttribute("data-type") !== "1") continue; // 系统提示等不进事件
            var id = str(root.id).trim();
            if (!/^\d{6,32}$/.test(id)) continue;
            var text = messageText(root);
            if (!text) { problem(result, "MESSAGE_TEXT_UNREADABLE"); continue; }
            var direction = messageDirection(root) || "inbound";
            messages.push({
                message_id: id,
                conversation_id: "",
                customer_id: "",
                direction: direction,
                kind: "text",
                text: text,
                seq: id
            });
        }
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
        return messages.length > 0;
    }

    function openedRoomId() {
        // 当前打开的会话：列表里 .session-list-card.current 的 room-id。
        var current = document.querySelector("li.session-item-container .session-list-card.current");
        var li = current ? current.parentElement : null;
        if (li) {
            var roomId = li.getAttribute("data-room-id") || li.getAttribute("data-key");
            if (roomId) return str(roomId).trim();
        }
        return "";
    }

    function composerState(result) {
        var editor = document.getElementById("input-textarea");
        if (!editor) { problem(result, "COMPOSER_UNREACHABLE"); return null; }
        var text = (editor.value || "").trim();
        result.composer_empty = text.length === 0;
        var buttons = Array.prototype.slice.call(
            document.querySelectorAll("button.weui-desktop-btn"));
        var send = null;
        for (var i = 0; i < buttons.length; i++) {
            if (/^发送$/.test((buttons[i].textContent || "").trim()) && buttons[i].offsetWidth > 0) {
                send = buttons[i];
                break;
            }
        }
        if (!send) { problem(result, "SEND_CONTROL_UNVERIFIED"); }
        result.send_enabled = !!(send && !send.disabled);
        return {editor: editor, button: send};
    }

    // ---- snapshot 模式 ---------------------------------------------------
    function doSnapshot() {
        var result = baseResult();
        if (!routeOk()) {
            problem(result, "ROUTE_MISMATCH");
            result.adapter_verified = false;
            return result;
        }
        var identity = cachedIdentity();
        if (identity) {
            result.identity.shop_id = identity.shop_id;
            result.identity.operator_id = identity.operator_id;
            result.identity_sources.shop_id = {kind: "window_state",
                path: ["__INITIAL_STATE__", "acctInfo", "appId"],
                evidence: "live __INITIAL_STATE__.acctInfo.appId"};
            result.identity_sources.operator_id = {kind: "window_state",
                path: ["__INITIAL_STATE__", "kfInfo", "openid"],
                evidence: "live __INITIAL_STATE__.kfInfo.openid"};
        }
        var editorBox = composerState(result);
        var opened = collectMessages(result);
        var roomId = openedRoomId();
        if (roomId) {
            result.identity.customer_id = roomId;
            result.identity.conversation_id = roomId;
            result.identity_sources.customer_id = {kind: "session_card",
                path: ["data-room-id"], evidence: "current session card room id"};
        }
        if (!opened) {
            problem(result, "CONVERSATION_NOT_OPEN");
            result.render_pending = true;
            return result;
        }
        result.history = result.messages.slice(-12).map(function (m) {
            return {direction: m.direction, kind: m.kind, text: m.text};
        });
        result.at_latest = !!(result.latest_message
            && (result.latest_message.direction === "inbound"
                || result.latest_message.direction === "outbound"));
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
        return result;
    }

    // ---- send 模式 -------------------------------------------------------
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
        // 上下文守卫：预期消息仍在 DOM 且前缀顺序未变（无新消息插入）。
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
        // 原生 textarea 写入：React/Vue 受控值需经原生 setter + input 事件。
        var editor = editorBox.editor;
        editor.focus();
        var proto = Object.getPrototypeOf(editor);
        var setter = Object.getOwnPropertyDescriptor(proto, "value");
        if (setter && setter.set) {
            setter.set.call(editor, body);
        } else {
            editor.value = body;
        }
        editor.dispatchEvent(new Event("input", {bubbles: true}));
        var after = (editor.value || "").trim();
        if (after !== body) {
            problem(result, "COMPOSER_MISMATCH");
            return result;
        }
        editorBox.button.click();
        result.sent = true;
        result.sent_text = body;
        result.composer_after_click = (editor.value || "").trim();
        return result;
    }

    if (mode === "send") {
        return doSend(expected, text);
    }
    return doSnapshot();
}
