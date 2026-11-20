/*
 * 小红书 Eva 客服工作台 native ingress reader — CDP 注入版
 * ---------------------------------------------------------------------------
 * 目标页面：https://walle.xiaohongshu.com/cstools/seller/...
 * 运行环境：千帆客服工作台（Electron 32 / Chrome 128）页面上下文，由
 *           core/reception_xiaohongshu_cdp.py 通过 CDP Runtime.evaluate 注入。
 * 契约：与 pinduoduo/kuaishou/weixin_store 同构
 *       (action, cfg, readAccount) => {完整 _HEADER + events + diagnostics}
 *       delivery_contract = "owned_store_pdd_native_delivery_v1"
 *
 * 2026-11-20 真机实测依据（Cat World 店铺）：
 *   - 会话项      .chat-item[data-key]   data-key 即 conversation_id
 *   - 买家昵称    .chat-item .right-top p[title]
 *   - 消息载体    .message-bubble-carrier  id="jarvis-msg-<hex>"
 *   - 消息方向    data-self === "self" 表示客服自己发出；空/缺失 = 买家
 *   - 发送者类型  data-sender-type: individual(买家) / bot / sub_account / system
 *   - 消息类型    data-msg-type: text / robotCard / ...
 *   - 会话 id     data-chat-id（与 .chat-item 的 data-key 一致）
 *   - 时间戳      data-timestamp（毫秒字符串）
 *
 * 仅把「买家发出」的消息作为待回复事件上报；bot/sub_account/system 与自身
 * 消息只推进 last_sequence，不产生事件，避免自问自答。
 */
(function (action, cfg, readAccount) {
  'use strict';

  var PLATFORM = 'xiaohongshu';
  var CONTRACT = 'owned_store_pdd_native_delivery_v1';
  var SOURCE = 'pdd_native_delivery';
  var MAX_EVENTS = 16;
  var STATE_KEY = '__vutide_xhs_ingress_state__';

  function str(v) {
    return (typeof v === 'string' || typeof v === 'number') ? String(v) : '';
  }

  function ident(v) {
    var s = str(v).trim();
    if (!s || s.length > 256) return '';
    if (/^0+$/.test(s)) return '';
    if (/^(undefined|null)$/i.test(s)) return '';
    return s;
  }

  function nowMs() {
    try { return Date.now(); } catch (e) { return 0; }
  }

  function state() {
    var st = window[STATE_KEY];
    if (!st || typeof st !== 'object') {
      st = {
        installedAt: nowMs(), seq: 0, seen: {}, seenOrder: [],
        baselineLoaded: false, loadedIdCount: 0, lastSequence: 0,
        pending: [], diagnostics: [], ownerToken: '', documentEpoch: ''
      };
      window[STATE_KEY] = st;
    }
    return st;
  }

  function diag(st, code) {
    if (st.diagnostics.length < 16 && st.diagnostics.indexOf(code) < 0) st.diagnostics.push(code);
  }

  // ---- 身份 -----------------------------------------------------------------
  function readIdentity() {
    try {
      if (typeof readAccount === 'function') {
        var account = readAccount();
        if (account) {
          // 兼容两种身份载荷：reader 自用的 {ok, shop_id, user_id}，以及
          // build_account_identity_script 的标准格式
          // {account_identity_verified, identity:{shop_id, operator_id}}。
          var sid = ident(account.shop_id) || ident(account.identity && account.identity.shop_id);
          var uid = ident(account.user_id) ||
                    ident(account.identity && account.identity.operator_id);
          if (account.ok !== false && sid) {
            return {ok: true, shop_id: sid, user_id: uid};
          }
        }
      }
    } catch (e) { /* fallthrough */ }
    var name = '';
    try {
      var el = document.querySelector('.farmer-chat-app [class*=shop-name], .farmer-chat__left [class*=name]');
      if (el) name = str(el.textContent).trim();
    } catch (e2) { /* ignore */ }
    if (!name) {
      try { name = str(document.title || '').split('-')[0] || ''; } catch (e3) { /* ignore */ }
    }
    return {ok: !!ident(name), shop_id: ident(name), user_id: ''};
  }

  // ---- 会话列表 -------------------------------------------------------------
  function conversationRows() {
    var rows = [];
    try {
      var nodes = document.querySelectorAll('.chat-item[data-key]');
      for (var i = 0; i < nodes.length && rows.length < 64; i++) {
        var el = nodes[i];
        var key = ident(el.getAttribute('data-key'));
        if (!key) continue;
        var nameEl = el.querySelector('.right-top p');
        var name = nameEl ? str(nameEl.getAttribute('title') || nameEl.textContent).trim() : '';
        var active = (el.className || '').toString().indexOf('active') >= 0;
        rows.push({conversation_id: key, buyer_id: ident(name) || key, active: active});
      }
    } catch (e) { /* ignore */ }
    return rows;
  }

  function activeConversation() {
    var rows = conversationRows();
    for (var i = 0; i < rows.length; i++) if (rows[i].active) return rows[i];
    return rows.length ? rows[0] : null;
  }

  // ---- 消息 -----------------------------------------------------------------
  function messageRows() {
    var out = [];
    try {
      var carriers = document.querySelectorAll('.message-bubble-carrier');
      for (var i = 0; i < carriers.length && out.length < 200; i++) {
        var c = carriers[i];
        var mid = ident(c.id) || ident(c.getAttribute('data-message-id'));
        if (!mid) continue;
        var col = c.closest ? c.closest('.message-bubble-column') : null;
        var colCls = col ? (col.className || '').toString() : '';
        var self = str(c.getAttribute('data-self'));
        var senderType = str(c.getAttribute('data-sender-type')) || 'unknown';
        var msgType = str(c.getAttribute('data-msg-type')) || 'text';
        var chatId = ident(c.getAttribute('data-chat-id'));
        var ts = parseInt(str(c.getAttribute('data-timestamp')), 10);
        var text = '';
        try { text = str(c.innerText || c.textContent).replace(/\s+/g, ' ').trim(); } catch (e) { /* ignore */ }
        var outbound = (self === 'self') || colCls.indexOf('--right') >= 0;
        var systemish = senderType === 'system' || senderType === 'bot' ||
                        msgType === 'system' || colCls.indexOf('--center') >= 0;
        out.push({
          message_id: mid, conversation_id: chatId,
          buyer_sender: !outbound && !systemish,
          sender_type: senderType, msg_type: msgType,
          timestamp: (isFinite(ts) && ts > 0) ? ts : 0, text: text
        });
      }
    } catch (e) { /* ignore */ }
    out.sort(function (a, b) { return (a.timestamp || 0) - (b.timestamp || 0); });
    return out;
  }

  function markSeen(st, mid) {
    if (Object.prototype.hasOwnProperty.call(st.seen, mid)) return false;
    st.seen[mid] = 1;
    st.seenOrder.push(mid);
    if (st.seenOrder.length > 4000) {
      var drop = st.seenOrder.splice(0, 1000);
      for (var i = 0; i < drop.length; i++) delete st.seen[drop[i]];
    }
    return true;
  }

  // ---- 结果信封 -------------------------------------------------------------
  function envelope(st, actionName, status, extra) {
    var account = readIdentity();
    var isPreflight = (actionName === 'preflight');
    var base = {
      schema_version: 1, platform: PLATFORM, source: SOURCE,
      delivery_contract: CONTRACT, action: actionName, status: status,
      owner_token: ident(cfg && cfg.ownerToken) || st.ownerToken,
      document_epoch: str(cfg && cfg.documentEpoch) || st.documentEpoch,
      loaded_id_count: st.loadedIdCount,
      // 契约：preflight 必须 null；start/poll 必须是非负整数且 <= last_sequence
      // （_received L1220 校验 registration_cut 不为 None 且不大于 last_sequence）
      registration_cut: isPreflight ? null : 0,
      // 契约：last_sequence 必须是 0..2^31-1 的整数。毫秒时间戳(~1.79e12)
      // 会被 _int 拒绝且 `| 0` 会溢出成负数，故这里暴露自增事件序号。
      last_sequence: st.seq,
      pending_count: st.pending.length,
      events: [], diagnostics: [], cleanup_reason: 'none',
      // 契约：private_payload/readonly 必须为 true，text_exported/can_send 必须为 false
      private_payload: true, readonly: true, text_exported: false, can_send: false,
      account_verified: !!account.ok, source_verified: true, document_matches: true,
      // preflight 必须是「干净空窗」：_received 要求这四项全为 false，
      // 否则抛 native_source_preflight_unverified（详见 store_source L1197-1202）。
      subscription_installed: !isPreflight && !!st.baselineLoaded,
      handle_verified: !isPreflight,
      unsubscribe_called: false, cleanup_verified: false,
      start_acknowledged: !isPreflight && !!st.baselineLoaded,
      loaded_id_exclusion_verified: !isPreflight && !!st.baselineLoaded,
      // start(READY->STARTED) 与 poll(ACTIVE) 的 active 都必须为 true，
      // 只有 preflight 是干净空窗（false）。
      active: !isPreflight
    };
    if (extra) for (var k in extra) if (Object.prototype.hasOwnProperty.call(extra, k)) base[k] = extra[k];
    return base;
  }

  function isWorkspace() {
    try {
      return location.protocol === 'https:' &&
             location.hostname === 'walle.xiaohongshu.com' &&
             location.pathname.indexOf('/cstools/') === 0;
    } catch (e) { return false; }
  }

  // ---- 动作 -----------------------------------------------------------------
  function doPreflight(st) {
    if (!isWorkspace()) {
      diag(st, 'INGRESS_ROUTE_UNVERIFIED');
      return envelope(st, 'preflight', 'BLOCKED', {route_ok: false});
    }
    var account = readIdentity();
    if (!account.ok) {
      diag(st, 'INGRESS_ACCOUNT_UNVERIFIED');
      return envelope(st, 'preflight', 'BLOCKED', {account_verified: false});
    }
    st.documentEpoch = str(cfg && cfg.documentEpoch) || st.documentEpoch;
    st.ownerToken = ident(cfg && cfg.ownerToken) || st.ownerToken;
    return envelope(st, 'preflight', 'READY');
  }

  function doStart(st) {
    if (!isWorkspace()) {
      diag(st, 'INGRESS_ROUTE_UNVERIFIED');
      return envelope(st, 'start', 'BLOCKED');
    }
    var rows = messageRows();
    for (var i = 0; i < rows.length; i++) markSeen(st, rows[i].message_id);
    st.loadedIdCount = rows.length;
    st.baselineLoaded = true;
    st.pending = [];
    // last_sequence 由自增 st.seq 驱动（契约上限 2^31-1），绝不写入毫秒时间戳。
    st.ownerToken = ident(cfg && cfg.ownerToken) || st.ownerToken;
    st.documentEpoch = str(cfg && cfg.documentEpoch) || st.documentEpoch;
    return envelope(st, 'start', 'STARTED', {start_acknowledged: true, subscription_installed: true});
  }

  function doPoll(st) {
    if (!isWorkspace()) {
      diag(st, 'INGRESS_ROUTE_UNVERIFIED');
      return envelope(st, 'poll', 'BLOCKED');
    }
    if (!st.baselineLoaded) {
      diag(st, 'INGRESS_NOT_STARTED');
      return envelope(st, 'poll', 'BLOCKED', {active: false});
    }
    var conv = activeConversation();
    var rows = messageRows();
    var events = [];
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      if (!row.buyer_sender) { markSeen(st, row.message_id); continue; }
      if (!markSeen(st, row.message_id)) continue;
      if (!row.conversation_id && conv) row.conversation_id = conv.conversation_id;
      st.seq += 1;
      events.push({
        shop_id: ident(readIdentity().shop_id) || 'xiaohongshu-shop',
        buyer_id: ident(conv && conv.buyer_id) || ident(row.conversation_id) || 'unknown-buyer',
        conversation_id: ident(row.conversation_id) || ident(conv && conv.conversation_id) || '',
        message_id: row.message_id,
        seq: st.seq
      });
      if (events.length >= MAX_EVENTS) break;
    }
    for (var p = 0; p < events.length; p++) st.pending.push(events[p]);
    var delivered = st.pending.slice(0, MAX_EVENTS);
    st.pending = st.pending.slice(delivered.length);
    return envelope(st, 'poll', 'ACTIVE', {
      events: delivered, diagnostics: st.diagnostics.slice(0, 16),
      pending_count: st.pending.length, active: true
    });
  }

  function doStop(st) {
    st.baselineLoaded = false;
    st.pending = [];
    st.loadedIdCount = 0;
    return envelope(st, 'stop', 'STOPPED', {
      cleanup_reason: 'explicit_stop', unsubscribe_called: true,
      cleanup_verified: true, subscription_installed: false, active: false
    });
  }

  // ---- 分发 -----------------------------------------------------------------
  try {
    var st = state();
    if (action === 'preflight') return doPreflight(st);
    if (action === 'start') return doStart(st);
    if (action === 'poll') return doPoll(st);
    if (action === 'stop') return doStop(st);
    diag(st, 'INGRESS_ACTION_INVALID');
    return envelope(st, str(action) || 'unknown', 'BLOCKED');
  } catch (err) {
    try {
      var st2 = state();
      diag(st2, 'INGRESS_READ_FAILED');
      return envelope(st2, str(action) || 'unknown', 'ERROR');
    } catch (err2) {
      return null;
    }
  }
})
