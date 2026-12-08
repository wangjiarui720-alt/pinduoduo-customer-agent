/* Match a verified staff submission against an independent, account-bound PDD history read. */
(function(target, capture, envelope, ticket) {
    "use strict";
    const id = value => typeof value === "string" ? value : Number.isSafeInteger(value) ? String(value) : "";
    if (!envelope || envelope.status !== "READY" || envelope.source !== "official_pdd_receipt_reconcile" ||
        envelope.account_verified !== true || envelope.can_send !== false ||
        envelope.identity?.shop_id !== target.shop_id || envelope.identity?.operator_id !== target.operator_id ||
        envelope.document_epoch !== target.epoch || envelope.read_token !== ticket.readToken ||
        envelope.request_id !== ticket.requestId || target.buyer_id !== target.conversation_id) return "";
    const raw = envelope.raw, data = raw?.result, rows = data?.messages;
    if (raw?.success !== true || data?.response !== "list" || data?.result !== "ok" ||
        id(data.request_id) !== String(ticket.requestId) || [raw, data].some(o =>
            ["error_code","errorCode"].some(k => o[k] !== undefined && o[k] !== 0)) ||
        !Array.isArray(rows) || rows.length > 66 || rows.some(row => !row || typeof row !== "object") ||
        !Array.isArray(capture.ids) || !capture.ids.length || capture.ids.length > 24 ||
        new Set(capture.ids).size !== capture.ids.length || !capture.text || !Number.isFinite(capture.at)) return "";
    const buyer = end => end?.role === "user" && id(end.uid) === target.buyer_id;
    const shop = end => end?.role === "mall_cs" && [end.uid, end.mall_id].some(v => id(v) === target.shop_id) &&
        [end.uid,end.mall_id].every(v => v == null || id(v) === target.shop_id);
    const anchor = rows.filter(row => id(row.msg_id) === capture.latestBuyer);
    if (anchor.length !== 1 || !buyer(anchor[0].from) || !shop(anchor[0].to)) return "";
    const known = new Set(capture.ids), proven = new Map();
    for (const row of rows) {
        const mid = id(row.msg_id);
        if (!known.has(mid)) continue;
        const ts = Number(row.ts);
        const millis = ts < 1e11 ? ts * 1000 : ts;
        if (proven.has(mid) || rows.indexOf(row) >= rows.indexOf(anchor[0]) || row.type !== 0 ||
            row.content !== capture.text || row.manual_reply !== 1 || row.is_aut !== 0 || row.template_name != null ||
            !shop(row.from) || !buyer(row.to) || !id(row.from.csid) ||
            (id(row.from.csid) !== target.operator_id && row.from.csid !== capture.operatorName) ||
            !Number.isFinite(millis) || millis < capture.at - 3000 || millis > Date.now() + 3000) return "";
        proven.set(mid, id(row.pre_msg_id));
    }
    if (proven.size !== known.size) return "";
    if (proven.size === 1) return capture.ids[0];
    // Repeated clicks can produce several genuine messages with identical wording.
    // Learn the first only when all ids form one chain in the official history.
    const first = [...known].filter(mid => !known.has(proven.get(mid)));
    if (first.length !== 1) return "";
    for (const mid of known) {
        const visited = new Set();
        let cursor = mid;
        while (cursor !== first[0]) {
            if (!known.has(cursor) || visited.has(cursor)) return "";
            visited.add(cursor);
            cursor = proven.get(cursor);
        }
    }
    return first[0];
})
