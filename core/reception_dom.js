function (cfg, mode, expected, text) {
    "use strict";
    const profile = cfg.profile;
    const identityFields = ["shop_id", "operator_id", "customer_id", "conversation_id"];
    const goodId = value => typeof value === "string" && value.trim().length > 0 &&
        value.length <= 256 && !/^(0|null|undefined|unknown|none)$/i.test(value.trim()) && !/[\x00-\x1f]/.test(value);
    const visible = node => !!node && node.isConnected !== false &&
        node.getClientRects().length > 0 && getComputedStyle(node).display !== "none" &&
        getComputedStyle(node).visibility !== "hidden";
    const all = (selector, scope = document) => Array.from(scope.querySelectorAll(selector)).filter(visible);
    const composerText = node => (node && (node.tagName === "TEXTAREA" || node.tagName === "INPUT")
        ? String(node.value || "") : String(node && node.textContent || ""));
    const editable = node => !!node && !node.disabled && !node.readOnly &&
        ((node.tagName === "TEXTAREA") ||
        (node.tagName === "INPUT" && (!node.type || node.type === "text")) || node.isContentEditable === true);
    const enabled = node => !!node && !node.disabled && node.getAttribute("aria-disabled") !== "true";
    function snapshot() {
        const result = {schema_version: cfg.schema_version, platform: cfg.platform,
            adapter_verified: !!profile, identity: {}, identity_sources: {}, messages: [],
            latest_inbound: null, latest_message: null, baseline: {}, at_latest: false,
            composer_empty: false, send_enabled: false, replyable: false,
            diagnostics: Array.from(cfg.diagnostics || [])};
        const problem = code => { if (!result.diagnostics.includes(code)) result.diagnostics.push(code); };
        if (!profile) return result;
        if (location.protocol !== "https:" || location.hostname !== cfg.route.host ||
            (location.port && location.port !== "443") || location.pathname.replace(/\/$/, "") !== cfg.route.path) {
            problem("PAGE_ROUTE_MISMATCH"); return result;
        }
        const one = (selector, code, scope = document) => {
            const nodes = all(selector, scope);
            if (nodes.length !== 1) { problem(code); return null; }
            return nodes[0];
        };
        const ownValue = (object, key) => {
            if (object === null || (typeof object !== "object" && typeof object !== "function")) return undefined;
            const descriptor = Object.getOwnPropertyDescriptor(object, key);
            return descriptor && Object.prototype.hasOwnProperty.call(descriptor, "value") ? descriptor.value : undefined;
        };
        const readIdentity = (spec, key) => {
            const kind = spec.kind || "dom_attribute";
            if (kind === "dom_attribute") {
                const node = one(spec.selector, "IDENTITY_NODE_AMBIGUOUS:" + key);
                return node ? node.getAttribute(spec.attribute) : undefined;
            }
            let value;
            if (kind === "window_descriptor") value = ownValue(window, spec.global_key);
            else {
                const node = one(spec.selector, "IDENTITY_NODE_AMBIGUOUS:" + key);
                if (!node) return undefined;
                const pattern = kind === "react_props" ? /^__reactProps\$/ : /^__reactFiber\$|^__reactInternalInstance\$/;
                const keys = Object.getOwnPropertyNames(node).filter(name => pattern.test(name));
                if (keys.length !== 1) { problem("FRAMEWORK_SOURCE_AMBIGUOUS:" + key); return undefined; }
                value = ownValue(node, keys[0]);
                if (kind === "react_fiber") {
                    for (let index = 0; index < (spec.ancestor || 0); index++) value = ownValue(value, "return");
                }
            }
            for (const property of spec.path) value = ownValue(value, String(property));
            return value;
        };
        try {
            for (const key of identityFields) {
                const spec = profile.identity[key];
                const raw = readIdentity(spec, key);
                const value = typeof raw === "string" ? raw.trim() :
                    (typeof raw === "number" && Number.isSafeInteger(raw) && raw > 0) ? String(raw) : "";
                result.identity[key] = goodId(value) ? value : "";
                if (!result.identity[key]) problem("IDENTITY_VALUE_MISSING:" + key);
                result.identity_sources[key] = {...spec, kind: spec.kind || "dom_attribute", evidence: profile.evidence};
                result[key] = result.identity[key];
            }
            const spec = profile.messages;
            const scope = one(spec.scope_selector, "MESSAGE_SCOPE_AMBIGUOUS");
            const nodes = scope ? all(spec.selector, scope) : [];
            if (nodes.length > 1000) { problem("MESSAGE_LIMIT_EXCEEDED"); return result; }
            const seen = new Set();
            for (const node of nodes) {
                const id = String(node.getAttribute(spec.id_attribute) || "").trim();
                const rawDirection = node.getAttribute(spec.direction_attribute);
                const direction = spec.inbound_values.includes(rawDirection) ? "inbound" :
                    spec.outbound_values.includes(rawDirection) ? "outbound" :
                    (spec.system_values || []).includes(rawDirection) ? "system" : "unknown";
                const kind = spec.text_values.includes(node.getAttribute(spec.type_attribute)) ? "text" : "nontext";
                if (!goodId(id) || seen.has(id)) problem("MESSAGE_ID_MISSING_OR_DUPLICATE");
                if (direction === "unknown") problem("MESSAGE_DIRECTION_UNKNOWN");
                seen.add(id);
                const textNode = kind === "text" ? one(spec.text_selector, "MESSAGE_TEXT_AMBIGUOUS", node) : null;
                result.messages.push({message_id: id, id_kind: "platform", direction, kind,
                    conversation_id: result.identity.conversation_id,
                    text: textNode ? String(textNode.textContent || "").trim() : ""});
            }
            result.latest_message = result.messages.length ? result.messages[result.messages.length - 1] : null;
            result.latest_inbound = [...result.messages].reverse().find(message => message.direction === "inbound") || null;
            const marker = one(profile.latest.selector, "LATEST_MARKER_AMBIGUOUS");
            result.at_latest = !!marker && profile.latest.values.includes(marker.getAttribute(profile.latest.attribute));
            if (!result.at_latest) problem("LATEST_POSITION_UNVERIFIED");
            const composer = one(profile.composer.selector, "COMPOSER_AMBIGUOUS");
            result.composer_empty = !!composer && composerText(composer).trim() === "" &&
                composer.querySelectorAll("img,video,audio,canvas,svg,input[type=file]").length === 0 &&
                all(profile.composer.attachments_selector).length === 0;
            if (!result.composer_empty) problem("MANUAL_INPUT_PRESENT");
            if (!editable(composer)) problem("COMPOSER_NOT_EDITABLE");
            const button = one(profile.send.selector, "SEND_CONTROL_AMBIGUOUS");
            result.send_enabled = enabled(button);
            if (!result.send_enabled) problem("SEND_CONTROL_DISABLED");
            result.baseline = {document_epoch: String(performance.timeOrigin),
                message_ids: result.messages.map(message => message.message_id),
                latest_message_id: result.latest_message ? result.latest_message.message_id : "",
                latest_inbound_id: result.latest_inbound ? result.latest_inbound.message_id : "",
                latest_inbound_text: result.latest_inbound ? result.latest_inbound.text : "",
                latest_inbound_kind: result.latest_inbound ? result.latest_inbound.kind : ""};
            result.replyable = result.diagnostics.length === 0 && !!result.latest_message &&
                result.latest_message.direction === "inbound" && result.latest_message.kind === "text" &&
                result.latest_message.text.trim().length > 0;
        } catch (_) { problem("DOM_READ_FAILED"); }
        return result;
    }
    if (mode === "snapshot") return snapshot();
    const blocked = (code, before) => ({status: "BLOCKED", submitted: false, confirmed: false,
        diagnostics: [code], before});
    const lease = expected && expected.dispatch_lease;
    const leaseCurrent = () => !!lease && /^[0-9a-f]{32}$/.test(lease.nonce) &&
        Number.isSafeInteger(lease.issued_ms) && Number.isSafeInteger(lease.expires_ms) &&
        lease.expires_ms > lease.issued_ms && lease.expires_ms - lease.issued_ms <= 5000 &&
        Date.now() >= lease.issued_ms && Date.now() < lease.expires_ms;
    if (!leaseCurrent()) return blocked("SEND_DISPATCH_LEASE_EXPIRED");
    const before = snapshot();
    const sameContext = current => identityFields.every(key => current.identity[key] === expected.identity[key]) &&
        JSON.stringify(current.baseline) === JSON.stringify(expected.baseline) && current.at_latest === true;
    if (!expected || !before.replyable || !sameContext(before)) return blocked("SEND_PREFLIGHT_CHANGED", before);
    const composers = all(profile.composer.selector), buttons = all(profile.send.selector);
    if (composers.length !== 1 || buttons.length !== 1) return blocked("SEND_CONTROLS_CHANGED", before);
    const composer = composers[0], button = buttons[0];
    if (!editable(composer) || !enabled(button) || composerText(composer).trim()) return blocked("MANUAL_INPUT_PRESENT", before);
    const leaseKey = Symbol.for("nativeReception.singleUseDispatch.v1");
    const leaseDescriptor = Object.getOwnPropertyDescriptor(window, leaseKey);
    let leases;
    if (!leaseDescriptor) {
        leases = new Map();
        Object.defineProperty(window, leaseKey, {value: leases});
    } else if ("value" in leaseDescriptor && leaseDescriptor.value instanceof Map) leases = leaseDescriptor.value;
    else return blocked("SEND_DISPATCH_STATE_UNAVAILABLE", before);
    if (leases.has(lease.nonce)) return {status: "SENT_UNVERIFIED", submitted: true,
        confirmed: false, diagnostics: ["SEND_DISPATCH_ALREADY_CONSUMED"], before};
    for (const [nonce, expires] of leases) if (expires <= Date.now()) leases.delete(nonce);
    if (!leaseCurrent() || leases.size >= 256) return blocked("SEND_DISPATCH_LEASE_EXPIRED", before);
    leases.set(lease.nonce, lease.expires_ms);
    const setText = value => {
        if (composer.tagName === "TEXTAREA" || composer.tagName === "INPUT") {
            const prototype = composer.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
            const setter = Object.getOwnPropertyDescriptor(prototype, "value").set;
            setter.call(composer, value);
        } else composer.textContent = value;
        composer.dispatchEvent(new Event("input", {bubbles: true}));
    };
    const cleanup = () => { if (composer.isConnected !== false && composerText(composer) === text) setText(""); };
    let clickStarted = false;
    try {
        setText(text);
        // Input handlers can synchronously change the active conversation,
        // append an inbound message, replace controls, or add a human draft.
        const current = snapshot();
        const issues = current.diagnostics.filter(code => code !== "MANUAL_INPUT_PRESENT");
        if (!leaseCurrent() || !sameContext(current) || issues.length || composerText(composer) !== text ||
            all(profile.composer.selector)[0] !== composer || all(profile.send.selector)[0] !== button || !enabled(button)) {
            cleanup(); return blocked("SEND_CONTEXT_CHANGED_AFTER_INPUT", before);
        }
        clickStarted = true;
        button.click();
        return {status: "SENT_UNVERIFIED", submitted: true, confirmed: false,
            diagnostics: [], before, after: snapshot()};
    } catch (_) {
        if (!clickStarted) { try { cleanup(); } catch (_) {} }
        return {status: clickStarted ? "SENT_UNVERIFIED" : "BLOCKED", submitted: clickStarted,
            confirmed: false, diagnostics: [clickStarted ? "SEND_DISPATCH_UNCERTAIN" : "SEND_INPUT_FAILED"], before};
    }
}
