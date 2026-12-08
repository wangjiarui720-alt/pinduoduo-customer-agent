(function(target, read, readHistory, matchHistory) {
    "use strict";
    const slot = "__vutide_selected_staff_followup";
    window[slot]?.stop?.();
    const composer = target.platform === "pinduoduo" ? "textarea#replyTextarea" : "#im-input-box textarea[class*='inputArea_']";
    const button = target.platform === "pinduoduo" ? "div.send-btn" : "#im-input-box div.xyr2h3Spq6gTVjER_ECV.nADeEUpSWFT1d_qFhP8r";
    let typed = false, intent = null, complete = null, touched = Date.now();
    function snapshot() {
        const s = read(), id = s?.identity;
        if (s?.adapter_verified !== true || s.platform !== target.platform || !id ||
            id.shop_id !== target.shop_id || id.operator_id !== target.operator_id ||
            id.customer_id !== target.buyer_id || id.conversation_id !== target.conversation_id ||
            s.baseline?.document_epoch !== target.epoch || !Array.isArray(s.messages) ||
            !Array.isArray(s.diagnostics) || s.diagnostics.some(v => !["MANUAL_INPUT_PRESENT", "SEND_CONTROL_UNVERIFIED"].includes(v))) return null;
        return s;
    }
    function edit(e) {
        if (e.isTrusted && e.target?.matches?.(composer) && (e.type === "paste" ||
            e.type === "keydown" && !e.isComposing && (e.key.length === 1 || e.key === "Process") ||
            e.type === "compositionend")) typed = true;
    }
    function submit(e) {
        if (!e.isTrusted || !typed || complete || intent || Date.now() - touched > 45000) return;
        const field = document.querySelector(composer);
        if (!field || (e.type === "keydown" ? e.target !== field || e.key !== "Enter" || e.shiftKey || e.isComposing :
            !e.target.closest?.(button))) return;
        const value = field.value.trim();
        if (!value || value.length > 8000) return;
        const before = snapshot();
        if (!before || before.attachments_present === true || !before.baseline?.message_ids) return;
        const latest = before.messages.find(m => m.message_id === before.baseline.latest_inbound_id &&
            m.direction === "inbound" && m.kind === "text" && m.conversation_id === target.conversation_id);
        const boundParents = [target.source_id, target.fallback_id].filter(Boolean);
        const clarification = latest && boundParents.includes(latest.reply_to) && latest.message_id !== target.source_id
            && typeof latest.text === "string" && latest.text.length <= 2000 ? latest.text : "";
        intent = {value, clarification, ids: new Set([...before.baseline.message_ids, ...(before.baseline.model_message_ids || [])]),
                  latestBuyer: before.baseline.latest_inbound_id, operatorName: before.staff_operator_name || "", at: Date.now()};
        typed = false;
    }
    function fromHistory(current, matches) {
        if (target.platform !== "pinduoduo" || typeof readHistory !== "function" || typeof matchHistory !== "function" ||
            current.staff_operator_name !== intent.operatorName || !intent.latestBuyer || matches.length > 24) return "";
        const now = Date.now();
        if (!intent.ticket || now >= intent.ticket.expiresAtMs) {
            if (now < (intent.nextRead || 0) || (intent.reads || 0) >= 8) return "";
            intent.reads = (intent.reads || 0) + 1;
            intent.ticket = {readToken:crypto.randomUUID().replace(/-/g,""), requestId:now, shopId:target.shop_id,
                operatorId:target.operator_id, customerId:target.buyer_id, sourceMessageId:intent.latestBuyer,
                documentEpoch:target.epoch, startedAtMs:now, expiresAtMs:now+12000, ttlMs:12000, timeoutMs:8000};
        }
        const ticket = intent.ticket;
        const result = readHistory(ticket, read);
        if (!result || result.status === "PENDING") return "";
        const matched = matchHistory(target, {ids:matches, text:intent.value, latestBuyer:intent.latestBuyer,
            operatorName:intent.operatorName, at:intent.at}, result, ticket);
        if (!matched) {
            intent.ticket = null;
            intent.nextRead = now + 700;
        }
        return matched;
    }
    function poll() {
        touched = Date.now();
        if (complete) return complete;
        if (!intent) return null;
        if (touched - intent.at > 90000) { intent = null; return null; }
        const s = snapshot();
        if (!s || s.composer_empty !== true || s.baseline.latest_inbound_id !== intent.latestBuyer) return null;
        const found = s.messages.filter(m => m.id_kind === "platform" && m.conversation_id === target.conversation_id &&
            m.kind === "text" && m.direction === "outbound" && typeof m.message_id === "string" && m.message_id &&
            !intent.ids.has(m.message_id) && m.is_automated_sender !== true && m.suppress_auto_reply !== true &&
            m.text === intent.value);
        const sparse = (s.staff_outbound_candidates || []).filter(m => m.text === intent.value && !intent.ids.has(m.message_id));
        if (!found.length && !sparse.length) return null;
        const outgoing = found.length === 1 && !sparse.length ? found[0].message_id :
            fromHistory(s, [...new Set([...found,...sparse].map(m => m.message_id))]);
        if (!outgoing) return null;
        complete = {outgoing_id: outgoing, text: intent.value, latest_buyer: intent.latestBuyer};
        if (intent.clarification) complete.question = intent.clarification;
        intent = null;
        return complete;
    }
    function stop() {
        for (const t of ["keydown", "paste", "compositionend"]) document.removeEventListener(t, edit, true);
        for (const t of ["keydown", "click"]) document.removeEventListener(t, submit, true);
        intent = complete = null;
        if (window[slot]?.token === target.token) delete window[slot];
    }
    if (!snapshot()) return false;
    for (const t of ["keydown", "paste", "compositionend"]) document.addEventListener(t, edit, true);
    for (const t of ["keydown", "click"]) document.addEventListener(t, submit, true);
    window[slot] = {token: target.token, poll, stop};
    return true;
})
