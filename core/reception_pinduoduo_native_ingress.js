/* reception_pinduoduo_native_ingress.js
 *
 * Embedded-page message source for the Pinduoduo merchant chat page
 * (mms.pinduoduo.com/chat-merchant/index.html), mirroring the contract of
 * reception_douyin_native_ingress.js.
 *
 * Unlike the legacy Titan WS channel this reader never opens a second
 * connection: it reuses the embedded browser session by observing the page's
 * own conversation list (left-panel .chat-list / .chat-item-box). When a
 * conversation's last message becomes a plain buyer text message it is
 * checked against fresh same-origin official history before it is reported
 * as one inbound event. Vuex lastMessage is a discovery hint, not tail proof. Sending
 * stays page-internal (replyTextarea + send-btn) and never leaves this
 * session.
 *
 * Entry: (action, cfg, readAccount) -> contract object, where cfg is
 * {shopId, operatorId, ownerToken, documentEpoch, durationMs} and
 * readAccount returns the account-identity object produced by
 * build_account_identity_script("pinduoduo").
 *
 * Actions: preflight / start / poll / stop. State lives on
 * window.__duoduo_pdd_native_ingress_v1__ between calls.
 */
(function (action, cfg, readAccount, verifyPendingTail) {
    "use strict";
    const BRAND="__duoduo_pdd_native_ingress_v1__";
    const PLATFORM="pinduoduo",SOURCE_ID="pdd_native_delivery",DELIVERY_CONTRACT="owned_store_pdd_native_delivery_v1";
    const ROUTE_PROTOCOL="https:",ROUTE_HOST="mms.pinduoduo.com",ROUTE_PATH="/chat-merchant/index.html";
    const LIST_SELECTOR=".chat-list",ITEM_SELECTOR=".chat-item-box",TEXT_SELECTOR=".chat-message-content",APP_SELECTOR="#app";
    const TEXT_MESSAGE_TYPE=0; // 0 = plain text; 31/64 are system notices
    // 2026-11-20 拼多多买家售后诉求 type=8：官方待回复面板把买家售后
    // 场景下的诉求标为 type=8（非 0 纯文本），此前「只认 type=0」把它
    // 当非文本漏掉，导致售后诉求积压。type=8 仍是 from=user→to=mall_cs
    // 的真实买家消息（非 31/64 系统通知），应纳入回复；系统通知仍由
    // hint 字段与 from.role 双重排除。
    const isBuyerTextType=t=>t===0||t===8;
    const MAX_EVENTS_PER_POLL=16;
    const HISTORY_LIMIT=11,HISTORY_TIMEOUT_MS=1500,HISTORY_FRESH_MS=3000,HISTORY_RETRY_MS=2000;
    // A live intervention notice needed 13.6s for its first official history batch.
    // Reserve at most one reader slot for this kind of backlog lookup.
    const INTERVENTION_HISTORY_TIMEOUT_MS=20000,INTERVENTION_GOODS_LIMIT=100;
    const MAX_HISTORY_READS=4,MAX_HISTORY_CACHE=256;
    const UNREPLY_PATH="/plateau/chat/unreply_conversations";
    const PANEL_PAGE_SIZE=100,PANEL_MAX_PAGE=256,PANEL_POLL_MS=20000,PANEL_MAX_CACHE=256;
    // 2026-11-26 官方预警收尾统一（用户权威标准：平台提示=完成标准；与抖
    // 音 sessionSignal/SKIPPED 重接纳同构）：panel 事件投出后 Python 侧可能
    // 失败（调度器 SKIPPED/未发送），reader 无结果反馈通道，同一 buyer+mid
    // 此前被 panelKnown/emitted 永久去重——面板行仍在也永不重投，预警会话
    // 卡死（抖音真机同构铁证）。官方 unreply 面板行仍在 = 平台仍认定该会
    // 话未回复（官方仲裁）；超过 PANEL_REEMIT_MS 允许重新投递。Python 层
    // durable 账本对已 SENT 消息永久去重兜底，不会重复发送。
    const PANEL_REEMIT_MS=120000;
    // 官方 history 复核走 /plateau/chat/list（比 unreply 面板快，但真机
    // 06:4x 仍有 resp-catch AbortError：1.5s 对 panel 路径偏短）。panel
    // 单独放宽到 4s；实时送达路径的 HISTORY_TIMEOUT_MS 保持不变。
    const PANEL_HISTORY_TIMEOUT_MS=4000;
    // 官方待回复面板接口（unreply_conversations）比单会话 list 慢得多，需
    // 独立更长超时；用 1.5s 的 HISTORY_TIMEOUT_MS 会导致接口刚发起就被
    // abort（实测 03:09 店铺恢复后 candidates 恒 0、diag 全是 AbortError）。
    const PANEL_TIMEOUT_MS=6000;
    // A deadline on an owned read earns one longer attempt at the normal
    // cadence. Fast requests, realtime reads and explicit aborts keep their budgets.
    const PANEL_TIMEOUT_RETRY_MS=10000,PANEL_HISTORY_TIMEOUT_RETRY_MS=7000;
    const w=window,d=w.document||{};
    const own=(o,k)=>{if(!o||(typeof o!=="object"&&typeof o!=="function"))return undefined;
        const desc=Object.getOwnPropertyDescriptor(o,k);return desc&&"value"in desc?desc.value:undefined;};
    const has=(o,k)=>Boolean(o)&&Object.prototype.hasOwnProperty.call(o,k);
    const str=v=>v===undefined||v===null?"":String(v);
    const epoch=()=>{try{return str(w.performance&&w.performance.timeOrigin);}catch(_){return "";}};
    const routeOk=()=>{try{return w.location&&w.location.protocol===ROUTE_PROTOCOL
        &&w.location.hostname===ROUTE_HOST&&(!w.location.port||w.location.port==="443")
        &&w.location.pathname===ROUTE_PATH;}catch(_){return false;}};
    const cfgOk=()=>cfg&&typeof cfg==="object"&&typeof cfg.ownerToken==="string"&&cfg.ownerToken.length===32
        &&typeof cfg.shopId==="string"&&cfg.shopId.length>0&&typeof cfg.operatorId==="string"&&cfg.operatorId.length>0;

    const result=(status,extra)=>{const base={schema_version:1,platform:PLATFORM,source:SOURCE_ID,
        delivery_contract:DELIVERY_CONTRACT,private_payload:true,readonly:true,text_exported:false,can_send:false,
        action:action,status:status,owner_token:str(cfg&&cfg.ownerToken),document_epoch:str(cfg&&cfg.documentEpoch||epoch()),
        account_verified:false,source_verified:false,document_matches:false,active:false,subscription_installed:false,
        handle_verified:false,unsubscribe_called:false,cleanup_verified:false,start_acknowledged:false,
        loaded_id_exclusion_verified:false,loaded_id_count:0,registration_cut:0,last_sequence:0,pending_count:0,
        events:[],diagnostics:[],cleanup_reason:"none"};
        if(extra)Object.assign(base,extra);return base;};

    const state=()=>has(w,BRAND)?w[BRAND]:null;
    const createState=()=>{const st={token:str(cfg&&cfg.ownerToken),epoch:str(cfg&&cfg.documentEpoch||epoch()),
        seq:0,cut:0,loaded:0,observer:null,disconnected:false,pending:[],known:{},emitted:{},
        histories:new Map(),historyReads:0,historyRequestId:0,historyControllers:new Set(),historyCursor:0,diag:[],
        panelCandidates:new Map(),panelKnown:{},panelEmittedAt:{},pageEmitted:new Map(),
        panelHistories:new Map(),panelBusy:false,panelLast:0,
        panelNextPage:1,panelDeepPage:2,panelRetryPage:0};
        try{w[BRAND]=st;}catch(_){/* readonly window in odd sandboxes */}return state()||st;};
    const owned=st=>st&&st.token===str(cfg&&cfg.ownerToken)&&st.epoch===str(cfg&&cfg.documentEpoch||epoch());
    const lastExported=st=>Number.isSafeInteger(st.exportedSequence)?st.exportedSequence:st.seq;
    const ensureHistoryState=st=>{
        // A running page can retain the previous reader's owned slot while
        // Python reloads this file. Old queued events still pass the new gate.
        if(!(st.histories instanceof Map)){
            st.histories=new Map();st.historyReads=0;st.historyRequestId=0;
            st.historyControllers=new Set();st.historyCursor=0;
        }
        if(!(st.panelCandidates instanceof Map))st.panelCandidates=new Map();
        if(!(st.panelHistories instanceof Map))st.panelHistories=new Map();
        if(!(st.pageEmitted instanceof Map))st.pageEmitted=new Map();
        if(typeof st.panelKnown!=="object"||st.panelKnown===null)st.panelKnown={};
        if(typeof st.panelEmittedAt!=="object"||st.panelEmittedAt===null)st.panelEmittedAt={};
    };

    const account=()=>{try{const a=readAccount&&readAccount();
        if(!a||typeof a!=="object")return{ok:false};
        return{ok:Boolean(a.schema_version===1&&a.platform===PLATFORM&&a.account_identity_verified===true
            &&Array.isArray(a.account_diagnostics)&&a.account_diagnostics.length===0
            &&str(own(a,"identity")&&a.identity.shop_id)===str(cfg&&cfg.shopId)
            &&str(own(a,"identity")&&a.identity.operator_id)===str(cfg&&cfg.operatorId))};}
        catch(_){return{ok:false};}};

    const storeState=()=>{try{const app=d.querySelector(APP_SELECTOR);
        const vue=app&&app.__vue__;return(vue&&vue.$store&&vue.$store.state)||null;}catch(_){return null;}};
    const storeConversation=conv=>{try{const st=storeState();
        const list=st&&Array.isArray(st.chatList)?st.chatList:null;if(!list)return null;
        for(let i=0;i<list.length;i++){const item=list[i];
            if(item&&item.userInfo&&str(item.userInfo.uid)===conv)return item;}
        return null;}catch(_){return null;}};

    const itemInfo=node=>{try{const dr=node.getAttribute("data-random");if(!dr)return null;
        const parts=dr.split("-");if(parts.length<3)return null;
        const textNode=node.querySelector?node.querySelector(TEXT_SELECTOR):null;
        return{conv:parts[0],seq:parts[1],kind:parts.slice(2).join("-"),
            text:textNode?(textNode.textContent||"").trim():""};}catch(_){return null;}};

    const buyerEvent=info=>{if(!info||!info.text)return null;
        // NOTE: kind is NOT a reliable buyer/merchant marker. On this page the
        // data-random third segment is "reply" for buyer messages (both new and
        // historical) and "unRead"/"all" for robot/system rows, so excluding
        // kind==="reply" would drop real buyer messages. New-vs-old is already
        // decided by the monotonic per-conversation seq, and the checks below
        // (lastMessage.type===0 && from.uid===conv) filter system notices.
        const conv=storeConversation(info.conv);
        if(!conv||!conv.lastMessage||typeof conv.lastMessage!=="object")return null;
        const lm=businessTail(conv,info.conv);if(!lm)return null;
        if(Number(lm.type)!==TEXT_MESSAGE_TYPE)return null;
        if(!lm.from||str(lm.from.uid)!==info.conv)return null;
        const messageId=str(lm.msg_id||"");if(!messageId)return null;
        // official_pending：官方面板（unreply_conversations）候选 = 平台
        // 「未回复」权威信号；实时送达事件为 '0'。Python 侧据此给候选与抖音
        // pending 快照同等的官方提示权威判定（商家尾/系统卡不否决）。
        return{shop_id:str(cfg&&cfg.shopId),buyer_id:info.conv,conversation_id:info.conv,
            message_id:messageId,official_pending:'0'};};

    // PDD data-random seq (second segment) is a FIXED per-conversation value
    // (0) — it is NOT a monotonic message counter, so a new buyer message keeps
    // the same seq and the old seq<=prior check never fires. "New message" is
    // instead decided by lastMessage.msg_id changing; known[conv] now stores
    // the latest msg_id seen for that conversation.
    const convMid=(st,conv)=>has(st.known,conv)?st.known[conv]:null;
    const nodeMid=info=>{try{const c=storeConversation(info.conv);
        if(!c||!c.lastMessage||typeof c.lastMessage!=="object")return null;
        return str(businessTail(c,info.conv)?.msg_id||"");}catch(_){return null;}};

    const decimalId=value=>{const id=typeof value==="number"&&Number.isSafeInteger(value)?String(value):value;
        return typeof id==="string"&&/^[1-9][0-9]{0,255}$/.test(id)?id:null;};
    const newerId=(a,b)=>a.length>b.length||a.length===b.length&&a>b;
    const historyErrorFields=["error","error_msg","errorMsg","risk","risk_info","riskInfo",
        "risk_control","riskControl","need_login","needLogin","auth_expired","authExpired"];
    const historyHintFields=["is_system_hint","is_system_hint_mall","is_system_hint_user","system_hint",
        "no_unreply_hint","no_reply_hint","is_system_message","is_system"];
    const historyPayload=(raw,requestId)=>{
        if(!raw||typeof raw!=="object"||raw.success!==true||!raw.result||typeof raw.result!=="object")return null;
        const data=raw.result;
        for(const node of [raw,data]){
            if(has(node,"success")&&node.success!==true)return null;
            for(const key of ["error_code","errorCode"])
                if(has(node,key)&&(!Number.isInteger(node[key])||![0,1000000].includes(node[key])))return null;
            if(historyErrorFields.some(key=>has(node,key)&&node[key]!==null&&node[key]!==false&&node[key]!==""))return null;
        }
        return data.response==="list"&&data.result==="ok"&&str(data.request_id)===String(requestId)?data:null;
    };
    const scopedHistoryRow=(row,buyer)=>{
        const from=row&&row.from,to=row&&row.to,shop=str(cfg.shopId);
        if(!from||!to)return false;
        if(from.role==="user"&&to.role==="mall_cs")return str(from.uid)===buyer&&
            (str(to.uid)===shop||str(to.mall_id)===shop)&&(!has(to,"mall_id")||str(to.mall_id)===shop)&&
            (!has(to,"uid")||str(to.uid)===shop);
        if(from.role==="mall_cs"&&to.role==="user")return str(to.uid)===buyer&&str(from.mall_id)===shop&&
            (!has(from,"uid")||str(from.uid)===shop);
        return false;
    };
    // is_aut may be 0 or absent on user_source cards; both identify a manual
    // buyer entry from a goods page.
    const sourceHint=row=>row&&row.type===41&&row.template_name==='user_source'&&
        row.no_unreply_hint===1&&(row.is_aut===0||row.is_aut===undefined)&&
        row.from?.role==='user'&&row.to?.role==='mall_cs';
    // type=31 risk_control_hint is a system compliance notice injected into the
    // merchant session (e.g. after a buyer asks about review rewards). It is not
    // a merchant reply to the buyer and must not be treated as a newer actionable
    // tail, otherwise the pending buyer message can never pass official-tail
    // verification and is never auto-answered. It is informational, like the
    // type=41 user_source card.
    const riskHint=row=>row&&row.type===31&&row.template_name==='risk_control_hint'&&
        row.no_unreply_hint===1&&(row.is_aut===0||row.is_aut===undefined)&&
        row.from?.role==='mall_cs'&&row.to?.role==='user';
    // 2026-11-26 真机（4705316197「有弹力吗」）：type=64 机器人选项确认卡
    // merchant_robot_confirming_option_card（content="[请为机器人配置问题
    // 答案]"，confirming_status=confirming）压在买家文本之后。与 t=31 静默
    // 卡同族但**无 conv_silent**（发送通道未关，该会话此前 mall_cs 回复成
    // 功过）——必须放行核验让其进入自动回复，否则又一个真实买家被卡死。
    // 注意它绝不能进 historySilentAfter 的静默判定（见该函数注释）。
    const confirmHint=row=>row&&row.type===64&&
        row.template_name==='merchant_robot_confirming_option_card'&&
        row.no_unreply_hint===1&&(row.is_aut===0||row.is_aut===undefined)&&
        (row.manual_reply===0||row.manual_reply===undefined)&&
        row.from?.role==='user'&&row.to?.role==='mall_cs';
    // 2026-11-26 真机铁证（小麻麻服饰店「已等待31分钟」）：官方 history
    // 在买家文本（msg_id 1795644927137）之后压着 type=31 的商家机器人系统
    // 提示卡 merchant_robot_system_hint_action_button_behind（no_unreply_hint
    // =1、is_aut=0、from user→mall_cs、带 context）。它不是买家新消息、更
    // 不是商家人工回复，但此前不在白名单→historyTailMatches 把它当更新的
    // 业务记录→verified=false→官方面板候选永不投递，平台超时预警一直挂着。
    // 与抖音「平台系统卡不封尾」同构：平台提示出现必须拉起会话回复。
    const robotHint=row=>row&&row.type===31&&
        (row.template_name==='merchant_robot_system_hint_action_button_behind'||
         row.template_name==='merchant_robot_system_hint_to_merchant_button_middle'||
         row.template_name==='merchant_robot_system_hint_to_merchant_alone_text')&&
        row.no_unreply_hint===1&&(row.is_aut===0||row.is_aut===undefined)&&
        (row.manual_reply===0||row.manual_reply===undefined)&&
        row.from?.role==='user'&&row.to?.role==='mall_cs';
    // The platform's payment safety notice lacks a template name and carries
    // a merchant sender. Match its exact platform text AND structured version.
    const paymentSafetyHint=row=>row&&row.type===31&&row.template_name===undefined&&
        row.no_unreply_hint===1&&row.is_aut===0&&row.manual_reply===undefined&&
        row.from?.role==='mall_cs'&&row.to?.role==='user'&&row.info?.version===1&&
        Array.isArray(row.info.mall_item_content)&&row.info.mall_item_content.some(item=>item?.type==='menu_item')&&
        row.content==='为保障您的购物权益和资金安全，请联系商家客服使用小额打款或小额收款。请勿在其他平台与商家进行资金往来！';
    const hintRow=row=>sourceHint(row)||riskHint(row)||robotHint(row)||confirmHint(row)||paymentSafetyHint(row);
    const blocksReply=row=>row&&row.conv_silent!==undefined&&row.conv_silent!==false;
    const manualOrderConfirmation=row=>row?.type===64&&row.template_name==="mall_order_confirm_new"&&
        row.manual_reply===1&&row.is_aut===0&&row.from?.role==="user"&&row.to?.role==="mall_cs";
    const serviceTodoRow=row=>row?.type===31&&row.template_name==='service_todo_system_hint';
    const serviceTodoNotice=row=>serviceTodoRow(row)&&row.no_unreply_hint===1&&row.is_aut===0&&
        (row.manual_reply===undefined||row.manual_reply===0)&&!blocksReply(row)&&
        row.from?.role==='user'&&row.to?.role==='mall_cs';
    const repeatAnswerRow=row=>row?.type===31&&row.template_name==="mall_robot_same_answer";
    const merchantGuideRow=row=>row?.type===31&&row.template_name==="guide_merchant_tips";
    const merchantReminderRow=row=>row?.type===31&&row.template_name==="remind_customer_service_mall";
    const interventionRow=row=>(row?.type===64&&row.template_name==="mall_no_reply_no_silence_v2")||
        repeatAnswerRow(row)||merchantGuideRow(row)||merchantReminderRow(row);
    const exactNoticeContent=row=>{
        if(merchantGuideRow(row)||merchantReminderRow(row)){
            const parts=row.info?.mall_item_content;
            if(row.info?.version!==1||!Array.isArray(parts)||parts[0]?.type!=="text")return false;
            if(merchantReminderRow(row))return parts.length===1&&typeof row.content==="string"&&
                row.content.trimEnd()==="消费者催促您，请尽快回复！";
            return parts.length===2&&parts[1]?.type==="menu_item"&&row.content==="您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置";
        }
        return row.content===(repeatAnswerRow(row)?"机器人反复出现相同的答案内容，请人工检查并跟进":
            "识别到您未解决消费者的问题，平台已介入为消费者提供售后方案");
    };
    const priorRobotAnswer=(row,buyer)=>scopedHistoryRow(row,buyer)&&row.from.role==="mall_cs"&&
        row.type===0&&row.template_name==="mall_robot_text_msg"&&!blocksReply(row)&&
        typeof row.content==="string"&&!!row.content.trim()&&row.content.length<=2000;
    const interventionLink=(notice,question,buyer)=>{
        const mid=decimalId(question?.msg_id), tipId=decimalId(notice?.msg_id);
        return !!(mid&&tipId&&newerId(tipId,mid)&&interventionRow(notice)&&notice.no_unreply_hint===1&&
            exactNoticeContent(notice)&&
            decimalId(notice.pre_msg_id)===mid&&[notice,question].every(row=>
                localBuyerRow(row,buyer)&&(repeatAnswerRow(notice)||merchantReminderRow(notice)||row.is_aut===0)&&!blocksReply(row))&&
            question.type===TEXT_MESSAGE_TYPE&&question.template_name==null&&
            typeof question.content==="string"&&question.content.trim()&&!has(question,"context")&&
            !has(question,"mall_context")&&!historyHintFields.some(key=>has(question,key)&&question[key]!==0));
    };
    const interventionQuestion=(record,buyer)=>{
        if(!decimalId(record?.unReplyTs))return null;
        const rows=verifiedPageRows(record,buyer);
        if(!rows||rows.length<2)return null;
        const [question,tip]=rows.slice(-2),native=record.lastMessage;
        if(repeatAnswerRow(native)&&!priorRobotAnswer(rows.at(-3),buyer))return null;
        return tip.template_name===native.template_name&&decimalId(tip.msg_id)===decimalId(native.msg_id)&&interventionLink(native,question,buyer)&&
            interventionLink(tip,question,buyer)?question:null;
    };
    const businessTail=(record,buyer)=>{
        const last=record&&record.lastMessage;
        // A trailing informational card (type=41 user_source OR type=31
        // risk_control_hint) is not the business tail; walk the loaded list to
        // the newest real buyer/merchant message.
        if(interventionRow(last))return interventionQuestion(record,buyer);
        if(!hintRow(last))return last;
        const rows=record.messageList,lastId=decimalId(last&&last.msg_id);
        if(!lastId||!scopedHistoryRow(last,buyer)||!Array.isArray(rows)||!rows.length||rows.length>1000)return null;
        const seen=new Set();let found=false,tail=null,tailId=null,blockedId=null;
        for(const row of rows){
            const id=decimalId(row&&row.msg_id);
            if(!id||seen.has(id)||newerId(id,lastId)||!scopedHistoryRow(row,buyer))return null;
            seen.add(id);
            if(id===lastId){if(!hintRow(row))return null;found=true;}
            if(blocksReply(row)&&(!blockedId||newerId(id,blockedId)))blockedId=id;
            if(!hintRow(row)&&(!tailId||newerId(id,tailId))){tail=row;tailId=id;}
        }
        // The loaded list only discovers a candidate; officialTailReady still
        // requires a fresh server tail before any event may enter the queue.
        return found&&!(blockedId&&tailId&&(blockedId===tailId||newerId(blockedId,tailId)))?tail:null;
    };
    const historyTailMatches=(raw,requestId,buyer,mid,content,linkedTodoIds,readLimit=HISTORY_LIMIT)=>{
        const data=historyPayload(raw,requestId),batch=data?.messages;
        if(!Array.isArray(batch)||batch.length<1||batch.length>readLimit)return false;
        // The longer product batch has already been checked for descending,
        // unique IDs. Preserve the existing recent-history proof window.
        const rows=batch.length>HISTORY_LIMIT?batch.slice(0,HISTORY_LIMIT):batch;
        // Observed official type-41 user_source cards describe where the
        // buyer came from. They explicitly carry no_unreply_hint=1 and do
        // answer or supersede the pending text. Type-31 risk_control_hint
        // notices are also informational (see hintRow). Unknown cards still block.
        const ids=new Set();let candidate=null,firstActionable=null;
        for(const row of rows){
            const id=decimalId(row&&row.msg_id);
            // Validate scope/uniqueness even for a known informational card.
            // A newer actual buyer or operator message always blocks.
            if(!id||ids.has(id)||!scopedHistoryRow(row,buyer))return false;
            if(!hintRow(row)&&!linkedTodoIds?.has(id)){
                if(firstActionable===null)firstActionable=id;
                if(newerId(id,mid))return false;
            }
            ids.add(id);if(id===mid)candidate=row;
        }
        if(!candidate||firstActionable!==mid||!isBuyerTextType(candidate.type)||
            candidate.from.role!=="user"||typeof candidate.content!=="string"||candidate.content!==content||
            (candidate.type===TEXT_MESSAGE_TYPE&&(has(candidate,"context")||has(candidate,"mall_context"))))return false;
        return !historyHintFields.some(key=>has(candidate,key)&&candidate[key]!==0);
    };
    // 2026-11-26 真机实锤（shop-7 小麻麻 3398746056，CDP 直发 IMSDK 返回
    // httperror + 页面 toast「机器人 [请为机器人配置问题答案]」）：买家消息
    // 之后压着 type=31 no_unreply_hint 机器人提示卡（conv_silent）的会话，
    // 平台侧发送通道已关闭——聊天区不渲染、聚焦点击切换无效都是表象。
    // 这类会话是「正确的不回复」：自动回复永远无法送达，必须停止重投
    // （否则官方面板行仍在 → 120s 重投 → FOCUS 死循环）。检测到即对会话
    // 标记 silent，panelVerifyTail 不再核验/投递，diag 留痕供人工处理
    // （需商家在页面配置机器人答案后平台才恢复发送通道）。
    const interventionGoods=(rows,buyer)=>{
        for(const row of rows){
            if(!scopedHistoryRow(row,buyer)||row.from.role!=="user")continue;
            const gid=row.type===41&&row.template_name==="user_source"?row.info?.goods_info?.goods_id:
                row.type===0&&row.template_name==="user_goods_card"?row.info?.goodsID:null;
            if(decimalId(gid))return decimalId(gid);
        }
        return "";
    };
    const historySilentAfter=(raw,requestId,buyer,mid)=>{
        // 官方 history 的 messages 按新→旧降序排列（真机实测），不能用
        // 遍历顺序判断前后；与 historyTailMatches 同构，按 msg_id 数值
        // 比较判定「提示卡压在买家文本之后」。缺省或明确为 false 时，
        // 不从卡片类型推断静默。未知的显式静默值也保守拦截。
        const data=historyPayload(raw,requestId),rows=data&&data.messages;
        if(!Array.isArray(rows))return false;
        for(const row of rows){
            const id=row&&decimalId(row.msg_id);
            if(!id||!scopedHistoryRow(row,buyer))return false;
            if((id===mid||newerId(id,mid))&&blocksReply(row))return true;
        }
        return false;
    };
    const stopHistory=st=>{if(!st)return;
        for(const controller of st.historyControllers||[]){try{controller.abort();}catch(_){}}
        if(st.histories)st.histories.clear();};
    const officialTailReady=(st,info,mid)=>{
        const record=storeConversation(info.conv),message=businessTail(record,info.conv),nativeTail=record&&record.lastMessage;
        const noticeId=interventionRow(nativeTail)?decimalId(nativeTail.msg_id):null;
        const content=message&&(typeof message.content==="string"?message.content:typeof message.text==="string"?message.text:"");
        const now=Date.now();
        const dlog=m=>{try{if(st&&st.diag){st.diag.push({t:now,m:m});while(st.diag.length>80)st.diag.shift();}}catch(_){}};
        if(!decimalId(mid)||!content||!Number.isSafeInteger(now)||now<=0){dlog('basefail mid='+mid+' content='+!!content);return false;}
        const current=()=>state()===st&&owned(st)&&!st.disconnected&&routeOk()&&epoch()===st.epoch&&account().ok&&
            storeConversation(info.conv)===record&&record.lastMessage===nativeTail&&businessTail(record,info.conv)===message&&str(message.msg_id)===mid&&
            (!noticeId||decimalId(nativeTail.msg_id)===noticeId)&&
            (!info.vuexPending||decimalId(record.unReplyTs)!==null)&&
            Number(message.type)===TEXT_MESSAGE_TYPE&&str(message.from&&message.from.uid)===info.conv&&
            (typeof message.content==="string"?message.content:message.text)===content;
        if(!current()){dlog('currentfail');return false;}
        let held=st.histories.get(info.conv);
        if(held&&held.message===message&&held.mid===mid&&held.content===content&&(held.noticeId??null)===noticeId){
            if(held.verified&&now>=held.checkedAt&&now-held.checkedAt<=HISTORY_FRESH_MS){dlog('verified-true');return true;}
            if(held.busy||now<held.nextAt){dlog('held-wait busy='+held.busy+' verified='+held.verified);return false;}
        }else if(held&&held.busy){dlog('held-mismatch-busy');return false;}
        if(st.historyReads>=MAX_HISTORY_READS||typeof w.fetch!=="function"||typeof w.AbortController!=="function"){dlog('iolimit');return false;}
        if(noticeId&&Array.from(st.histories.values()).some(other=>other.busy&&other.noticeId))return false;
        const timeout=noticeId?INTERVENTION_HISTORY_TIMEOUT_MS:HISTORY_TIMEOUT_MS;
        const readLimit=noticeId?INTERVENTION_GOODS_LIMIT:HISTORY_LIMIT;
        if(!held&&st.histories.size>=MAX_HISTORY_CACHE){
            for(const [key,value] of st.histories){if(!value.busy){st.histories.delete(key);break;}}
            if(st.histories.size>=MAX_HISTORY_CACHE){dlog('cachefull');return false;}
        }
        const controller=new w.AbortController(),requestId=Math.max(now,st.historyRequestId+1);
        st.historyRequestId=requestId;
        held={message,mid,content,noticeId,busy:true,verified:false,checkedAt:0,nextAt:now+HISTORY_RETRY_MS};
        st.histories.set(info.conv,held);st.historyReads+=1;st.historyControllers.add(controller);
        dlog('fetch-start');
        const timer=w.setTimeout(()=>controller.abort(),timeout);
        try{
            // Same logged-in page/account, first server batch, no unread-time
            // mutation, no credentials exported and no send endpoint involved.
            w.fetch('/plateau/chat/list',{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store',signal:controller.signal,
                headers:{'Content-Type':'application/json'},body:JSON.stringify({client:'WEB',data:{cmd:'list',request_id:requestId,
                    list:{with:{role:'user',id:info.conv},start_msg_id:null,start_index:0,size:readLimit},notUpdateUnreplyTs:true}})})
            .then(async response=>{
                if(response.status!==200||controller.signal.aborted||!current()){dlog('resp-currentfail status='+response.status);return;}
                const raw=await response.json(),finished=Date.now();
                if(controller.signal.aborted||!current()||st.histories.get(info.conv)!==held||
                    !Number.isSafeInteger(finished)||finished<now||finished-now>timeout){dlog('resp-currentfail2');return;}
                // A platform intervention only points to the buyer question. Prove the
                // same adjacent pair against fresh history before treating it as pending.
                let transparentIds;
                if(noticeId){
                    const rows=historyPayload(raw,requestId)?.messages;
                    if(!Array.isArray(rows)||rows.length<2||rows.length>readLimit||
                        decimalId(rows[0]?.msg_id)!==noticeId||decimalId(rows[1]?.msg_id)!==mid||
                        !interventionLink(rows[0],rows[1],info.conv)||
                        rows.some((row,i)=>!decimalId(row?.msg_id)||(i>0&&!newerId(decimalId(rows[i-1].msg_id),decimalId(row.msg_id)))))return;
                    if(rows[0].template_name!==nativeTail.template_name)return;
                    // These native rows may omit is_aut. The official pair must identify both as non-automatic.
                    if((repeatAnswerRow(nativeTail)||merchantReminderRow(nativeTail))&&
                        (rows[0].is_aut!==0||rows[1].is_aut!==0))return;
                    if(repeatAnswerRow(nativeTail)){
                        const prior=record.messageList.at(-3);
                        if(!priorRobotAnswer(rows[2],info.conv)||
                            decimalId(rows[2].msg_id)!==decimalId(prior?.msg_id)||rows[2].content!==prior.content)return;
                    }
                    transparentIds=new Set([noticeId]);
                }
                held.verified=historyTailMatches(raw,requestId,info.conv,mid,content,transparentIds,readLimit)&&
                    !historySilentAfter(raw,requestId,info.conv,mid);
                if(noticeId&&held.verified){
                    held.goodsContext={gid:interventionGoods(raw.result.messages,info.conv),
                        shop:str(cfg.shopId),operator:str(cfg.operatorId)};
                }
                held.checkedAt=finished;held.nextAt=finished+(held.verified?HISTORY_FRESH_MS:HISTORY_RETRY_MS);
                dlog('resp-verified='+held.verified);
            }).catch(e=>{dlog('resp-catch '+String(e).slice(0,30));}).finally(()=>{
                if(noticeId&&!held.verified)held.nextAt=Date.now()+HISTORY_RETRY_MS;
                w.clearTimeout(timer);held.busy=false;st.historyReads=Math.max(0,st.historyReads-1);st.historyControllers.delete(controller);
            });
        }catch(_){w.clearTimeout(timer);held.busy=false;st.historyReads=Math.max(0,st.historyReads-1);st.historyControllers.delete(controller);}
        return false;
    };

    // ---- Official "待回复" panel fallback ----
    // The DOM scan only sees conversations already rendered into .chat-list;
    // historical unanswered conversations that the page has not loaded are
    // invisible to it. The official unreply panel endpoint lists every
    // unanswered conversation server-side, so it is polled (same-origin,
    // throttled, bounded) and each candidate's tail is re-verified against
    // /plateau/chat/list via the exact same historyTailMatches proof before it
    // is queued. Candidates enter st.pending as ordinary inbound events; no
    // send endpoint is ever involved and no credentials leave the session.
    const panelRowValid=(row)=>{
        if(!row||typeof row!=="object")return null;
        const serviceTodo=serviceTodoNotice(row);
        // type=0 带 context/mall_context 是卡片/富消息（非纯文本），排除。
        // type=8 是买家售后诉求，其 context/mall_context 是售后上下文
        // （订单/售后单等附加数据），content 才是买家文本诉求——应回复。
        if(row.type===TEXT_MESSAGE_TYPE&&(has(row,"context")||has(row,"mall_context")))return null;
        for(let i=0;i<historyHintFields.length;i++){
            const flag=historyHintFields[i];
            if(has(row,flag)&&row[flag]!==0&&!(serviceTodo&&flag==='no_unreply_hint'))return null;
        }
        const from=row.from,to=row.to,info=row.user_info;
        if(!from||!to||!info||typeof from!=="object"||typeof to!=="object"||typeof info!=="object")return null;
        if(from.role!=="user"||to.role!=="mall_cs")return null;
        const buyer=decimalId(from.uid),mid=decimalId(row.msg_id),shop=str(cfg&&cfg.shopId);
        if(!buyer||!mid||decimalId(info.uid)!==buyer)return null;
        if(decimalId(to.uid)!==shop)return null;
        if(has(to,"mall_id")&&decimalId(to.mall_id)!==shop)return null;
        const content=row.content,unreply=row.last_unreply_time;
        if((!isBuyerTextType(row.type)&&!serviceTodo)||typeof content!=="string"||!content.trim()||
            content.length>20000||!Number.isInteger(unreply)||unreply<=0)return null;
        return{buyer:buyer,mid:mid,content:content.trim(),serviceTodo};
    };
    const panelCandidates=(raw)=>{
        if(!raw||typeof raw!=="object"||raw.success!==true)return null;
        const data=raw.result;
        if(!data||typeof data!=="object")return null;
        for(const node of [raw,data]){
            if(has(node,"success")&&node.success!==true)return null;
            for(const key of ["error_code","errorCode"])
                if(has(node,key)&&(!Number.isInteger(node[key])||[0,1000000].indexOf(node[key])<0))return null;
            if(historyErrorFields.some(k=>has(node,k)&&node[k]!==null&&node[k]!==false&&node[k]!==""))return null;
        }
        const rows=data.conversations;
        if(!Array.isArray(rows)||rows.length>PANEL_PAGE_SIZE)return null;
        // A buyer or message id appearing twice invalidates the whole group,
        // mirroring the server-side parser's duplicate exclusion.
        const buyerCount={},midCount={};
        for(let i=0;i<rows.length;i++){
            const row=rows[i];
            if(!row||typeof row!=="object")return[];
            const buyers=new Set();
            for(const key of ["from","to"]){
                const v=row[key];
                if(v&&typeof v==="object"&&v.role==="user"){
                    const b=decimalId(v.uid);if(b)buyers.add(b);
                }
            }
            if(row.user_info&&typeof row.user_info==="object"){
                const b=decimalId(row.user_info.uid);if(b)buyers.add(b);
            }
            buyers.forEach(b=>{buyerCount[b]=(buyerCount[b]||0)+1;});
            const m=decimalId(row.msg_id);
            if(m)midCount[m]=(midCount[m]||0)+1;
        }
        const out=[];
        for(let i=0;i<rows.length;i++){
            const ref=panelRowValid(rows[i]);
            if(!ref)continue;
            if(buyerCount[ref.buyer]!==1||midCount[ref.mid]!==1)continue;
            out.push(ref);
        }
        return out;
    };
    const completePanelBuyers=(data,shop)=>{
        if(data.has_more!==false)return null;
        const buyers=new Set();
        for(const row of data.conversations){
            const from=row?.from,to=row?.to;
            const inbound=from?.role==='user'&&to?.role==='mall_cs';
            const outbound=from?.role==='mall_cs'&&to?.role==='user';
            if(!inbound&&!outbound)return null;
            const buyer=decimalId((inbound?from:to).uid),seller=inbound?to:from;
            if(!buyer||decimalId(row.user_info?.uid)!==buyer||decimalId(seller.uid)!==shop||
                (has(seller,'mall_id')&&decimalId(seller.mall_id)!==shop))return null;
            buyers.add(buyer);
        }
        return [...buyers];
    };
    const clearedMerchantSessionMarker=(records,id,shop)=>{
        if(!/^[A-Za-z0-9_]{1,256}$/.test(id))return false;
        const matches=records.filter(record=>record?.userInfo?.uid===id);
        if(matches.length!==1||matches[0].unReplyTs!=="")return false;
        const message=matches[0].lastMessage,seller=message?.from,target=message?.to;
        return message?.type===TEXT_MESSAGE_TYPE&&seller?.role==="mall_cs"&&
            (decimalId(seller.uid)===shop||decimalId(seller.mall_id)===shop)&&
            (!has(seller,"uid")||decimalId(seller.uid)===shop)&&
            (!has(seller,"mall_id")||decimalId(seller.mall_id)===shop)&&
            target?.role==="session"&&target.uid===id;
    };
    const panelCoverageWithPagePending=st=>{try{
        if(!st.panelCoverage)return null;
        const [cutoff,covered]=JSON.parse(st.panelCoverage);
        const buyers=new Set(covered),records=storeState()?.chatList;
        if(!Array.isArray(records)||records.length>400)return null;
        // The page can still show a pending countdown after the official
        // panel has stopped listing this buyer. Keep that signal alive.
        for(const record of records){
            if(!record?.unReplyTs||record.unReplyTs==="0")continue;
            const buyer=decimalId(record.userInfo?.uid);
            if(!buyer)return null;
            buyers.add(buyer);
        }
        let examined=0;
        for(const list of d.querySelectorAll(LIST_SELECTOR)){
            for(const node of list.querySelectorAll(ITEM_SELECTOR)){
                if(++examined>1000)return null;
                const parts=node.getAttribute("data-random")?.split("-")||[];
                if(!["unTimeout","timeout"].includes(parts.slice(2).join("-")))continue;
                const buyer=decimalId(parts[0]);
                if(buyer)buyers.add(buyer);
                else if(!clearedMerchantSessionMarker(records,parts[0],str(cfg.shopId)))return null;
            }
        }
        return buyers.size<=200?JSON.stringify([cutoff,[...buyers]]):null;
    }catch(_){return null;}};
    // 2026-11-26 纠纷/售后托管预警卡会话（用户标准：此类提示必须回复——
    // 保回复率+安抚买家）：官方面板行本身是 t=8 平台预警卡（如「请尽快
    // 解决售后问题，避免平台介入退款」），买家真实诉求压在卡下方。生产层
    // 权威语义（reception_store_production 锚点=最后买家消息）下预警卡
    // msg_id 不在聊天区买家消息模型里，聚焦永远死等 ANCHOR_LAZY_LOAD_
    // EXHAUSTED。故对预警卡尾候选，事件锚点改取 history 中卡下方的最后
    // 一条买家文本；预警卡自身只作尾核验与去重键。
    const panelWarnText=txt=>{const t=typeof txt==="string"?txt:"";
        return t.indexOf("避免平台介入")>=0||t.indexOf("纠纷预警")>=0||t.indexOf("请尽快解决售后问题")>=0;};
    const panelWarnRow=row=>{if(!row||Number(row.type)!==8)return false;
        const tn=str(row.template_name);
        return tn.indexOf("aftersales")>=0||tn.indexOf("hosting")>=0||tn.indexOf("warning")>=0||
            panelWarnText(row.content);};
    const panelAnchorOf=(raw,requestId,buyer,mid)=>{
        const data=historyPayload(raw,requestId),rows=data&&data.messages;
        if(!Array.isArray(rows))return "";
        let best="";
        for(const row of rows){
            const id=decimalId(row&&row.msg_id);
            if(!id||!scopedHistoryRow(row,buyer))return "";
            if(hintRow(row)||panelWarnRow(row))continue;
            if(!isBuyerTextType(row.type)||!row.from||row.from.role!=="user")continue;
            const txt=typeof row.content==="string"?row.content.trim():"";
            if(!txt||(row.type===TEXT_MESSAGE_TYPE&&(has(row,"context")||has(row,"mall_context"))))continue;
            if(newerId(id,mid))return "";  // 锚点必须不新于预警卡尾
            if(!best||newerId(id,best))best=id;
        }
        return best;
    };
    // This official pair is an after-sales task, with no new buyer text.
    // Keep its official warning ID so review is durable and deduplicated.
    const panelConsultationReview=(raw,requestId,buyer,mid)=>{
        const rows=historyPayload(raw,requestId)?.messages;
        if(!Array.isArray(rows)||rows.length<2)return false;
        const [warning,card]=rows;
        const cardId=decimalId(card?.msg_id);
        return decimalId(warning?.msg_id)===mid&&warning.type===8&&warning.template_name==='service_todo_warning'&&
            card?.type===64&&card.template_name==='apply_for_consultation_card_new'&&
            cardId!==null&&decimalId(warning.pre_msg_id)===cardId&&newerId(mid,cardId)&&
            [warning,card].every(row=>scopedHistoryRow(row,buyer)&&row.from.role==='user'&&row.is_aut===0&&
                (row.manual_reply===undefined||row.manual_reply===0))&&
            !!card.biz_context&&Object.hasOwn(card.biz_context,'order_sn')&&Object.hasOwn(card.biz_context,'after_sales_id')&&
            !!card.info?.data?.apply_info;
    };
    // This panel row is a service task, not the text to answer. Match the
    // exact current notification chain before treating its buyer text as due.
    const panelServiceTodoAnchor=(raw,requestId,ref)=>{
        const rows=historyPayload(raw,requestId)?.messages;
        if(!Array.isArray(rows)||rows.length<4||rows.length>HISTORY_LIMIT)return "";
        const [top,prior,robot,question]=rows;
        if(!serviceTodoNotice(top)||!serviceTodoNotice(prior)||!robotHint(robot)||
            robot.template_name!=='merchant_robot_system_hint_to_merchant_alone_text'||robot.is_aut!==0||
            question?.type!==0||question.is_aut!==0||!(question.manual_reply===undefined||question.manual_reply===0)||
            typeof question.content!=="string"||!question.content.trim()||
            typeof top.content!=="string"||top.content.trim()!==ref.content)return "";
        const chain=[top,prior,robot,question], ids=chain.map(row=>decimalId(row.msg_id)), anchor=ids[3];
        if(ids[0]!==ref.mid||ids.some(id=>id===null)||
            chain.slice(0,-1).some((row,i)=>decimalId(row.pre_msg_id)!==ids[i+1]||!newerId(ids[i],ids[i+1]))||
            rows.slice(4).some(row=>{const id=decimalId(row?.msg_id);return !id||!newerId(anchor,id);}))return "";
        return historyTailMatches(raw,requestId,ref.buyer,anchor,question.content,new Set(ids.slice(0,2)))&&
            !historySilentAfter(raw,requestId,ref.buyer,anchor)?anchor:"";
    };
    const panelOrderConfirmationAnchor=(raw,requestId,ref)=>{
        const rows=historyPayload(raw,requestId)?.messages;
        if(!Array.isArray(rows)||rows.length<2||rows.length>HISTORY_LIMIT)return "";
        const [tip,card]=rows;
        const cardId=decimalId(card?.msg_id);
        if(!serviceTodoNotice(tip)||decimalId(tip.msg_id)!==ref.mid||
            typeof tip.content!=="string"||tip.content.trim()!==ref.content||
            !cardId||decimalId(tip.pre_msg_id)!==cardId||!manualOrderConfirmation(card)||blocksReply(card))return "";
        // The latest linked platform task requires a human. Keep the card ID
        // for review and verify the entire returned tail belongs to this buyer.
        let previous=null;
        for(const row of rows){
            const id=decimalId(row?.msg_id);
            if(!id||!scopedHistoryRow(row,ref.buyer)||previous!==null&&!newerId(previous,id))return "";
            previous=id;
        }
        return cardId;
    };
    const panelVerifyTail=(st,ref)=>{
        const now=Date.now();
        const dlog=m=>{try{if(st&&st.diag){st.diag.push({t:now,m:m});while(st.diag.length>80)st.diag.shift();}}catch(_){}};
        if(!ref||!decimalId(ref.mid)||!ref.content||!Number.isSafeInteger(now)||now<=0){dlog('panel-basefail');return false;}
        const current=()=>state()===st&&owned(st)&&!st.disconnected&&routeOk()&&epoch()===st.epoch&&account().ok;
        if(!current()){dlog('panel-currentfail');return false;}
        ensureHistoryState(st);
        let held=st.panelHistories.get(ref.buyer),timeout=PANEL_HISTORY_TIMEOUT_MS;
        if(held&&held.silent&&held.mid===ref.mid){dlog('panel-silent-skip');return false;}
        if(held&&held.mid===ref.mid&&held.content===ref.content&&Boolean(held.serviceTodo)===Boolean(ref.serviceTodo)){
            if(held.verified&&now>=held.checkedAt&&now-held.checkedAt<=HISTORY_FRESH_MS){dlog('panel-verified-true');return true;}
            if(held.busy||now<held.nextAt){dlog('panel-held-wait');return false;}
            if(held.retryDeadline===true)timeout=PANEL_HISTORY_TIMEOUT_RETRY_MS;
        }else if(held&&held.busy){dlog('panel-held-mismatch-busy');return false;}
        if(st.historyReads>=MAX_HISTORY_READS||typeof w.fetch!=="function"||typeof w.AbortController!=="function"){dlog('panel-iolimit');return false;}
        if(!held&&st.panelHistories.size>=PANEL_MAX_CACHE){
            for(const [key,value] of st.panelHistories){if(!value.busy){st.panelHistories.delete(key);break;}}
            if(st.panelHistories.size>=PANEL_MAX_CACHE){dlog('panel-cachefull');return false;}
        }
        const controller=new w.AbortController(),requestId=Math.max(now,st.historyRequestId+1);
        st.historyRequestId=requestId;
        held={mid:ref.mid,content:ref.content,serviceTodo:ref.serviceTodo,
            busy:true,verified:false,checkedAt:0,nextAt:now+HISTORY_RETRY_MS};
        st.panelHistories.set(ref.buyer,held);st.historyReads+=1;st.historyControllers.add(controller);
        dlog('panel-fetch-start');
        let deadlineReached=false;
        const timer=w.setTimeout(()=>{deadlineReached=true;controller.abort();},timeout);
        try{
            w.fetch('/plateau/chat/list',{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store',signal:controller.signal,
                headers:{'Content-Type':'application/json'},body:JSON.stringify({client:'WEB',data:{cmd:'list',request_id:requestId,
                    list:{with:{role:'user',id:ref.buyer},start_msg_id:null,start_index:0,size:HISTORY_LIMIT},notUpdateUnreplyTs:true}})})
            .then(async response=>{
                if(response.status!==200||controller.signal.aborted||!current()){dlog('panel-resp-currentfail');return;}
                const raw=await response.json(),finished=Date.now();
                if(controller.signal.aborted||!current()||st.panelHistories.get(ref.buyer)!==held||
                    !Number.isSafeInteger(finished)||finished<now||finished-now>timeout){dlog('panel-resp-currentfail2');return;}
                if(ref.serviceTodo){
                    held.orderConfirmationAnchor=cfg.orderConfirmationReview===true?
                        panelOrderConfirmationAnchor(raw,requestId,ref):"";
                    held.anchor=held.orderConfirmationAnchor||panelServiceTodoAnchor(raw,requestId,ref);
                    held.verified=Boolean(held.anchor);
                }else{
                    held.verified=historyTailMatches(raw,requestId,ref.buyer,ref.mid,ref.content);
                    if(held.verified){
                        held.anchor=panelAnchorOf(raw,requestId,ref.buyer,ref.mid);
                        held.consultationReview=cfg.consultationReview===true&&
                            panelConsultationReview(raw,requestId,ref.buyer,ref.mid);
                        if(panelWarnText(ref.content)&&held.anchor)
                            dlog('panel-anchor='+held.anchor);
                    }
                }
                held.checkedAt=finished;
                if(held.verified&&historySilentAfter(raw,requestId,ref.buyer,ref.mid)){
                    held.silent=true;dlog('panel-silent');
                }
                held.nextAt=finished+(held.silent?PANEL_HISTORY_TIMEOUT_MS*8:
                    (held.verified?HISTORY_FRESH_MS:HISTORY_RETRY_MS));
                dlog('panel-resp-verified='+held.verified+' silent='+(held.silent===true));
            }).catch(e=>{dlog('panel-resp-catch '+String(e).slice(0,30));}).finally(()=>{
                if(deadlineReached&&current()&&st.panelHistories.get(ref.buyer)===held){
                    held.retryDeadline=timeout===PANEL_HISTORY_TIMEOUT_MS;
                    held.nextAt=Date.now()+HISTORY_RETRY_MS;
                }
                w.clearTimeout(timer);held.busy=false;st.historyReads=Math.max(0,st.historyReads-1);st.historyControllers.delete(controller);
            });
        }catch(_){w.clearTimeout(timer);held.busy=false;st.historyReads=Math.max(0,st.historyReads-1);st.historyControllers.delete(controller);}
        return false;
    };
    const panelEmit=(st,ref)=>{if(!ref||st.pending.length>=256)return false;
        const now=Date.now();
        const lastAt=st.panelEmittedAt[ref.buyer];
        // 面板通道去重只认 panelEmittedAt（面板自身投递记录）。emit/pageEmit
        // 跨通道写 st.emitted 但从不写面板时间戳——若把跨通道记录计入 seen，
        // 重投窗口条件因 lastAt 缺失恒不满足，官方面板行仍在也永不重投
        // （2026-11-26 生产实锤：panel-verified-true 但 ev=0 恒零投递，
        // 截图两条待回复 20-38 分钟无人应答）。无面板记录=面板从未投过
        // 该 buyer+mid，放行；dequeue 失败路径已同步清理两个键，语义自洽。
        const seen=Number.isSafeInteger(lastAt)&&
            (st.panelKnown[ref.buyer]===ref.mid||st.emitted[ref.buyer]===ref.mid);
        // 官方仲裁重投窗口：面板行仍在（平台仍认定未回复）且超过窗口期时
        // 允许同一 buyer+mid 重新投递；窗口期内保持去重。
        if(seen&&!(Number.isSafeInteger(now)&&now>0
            &&now>=lastAt&&now-lastAt>=PANEL_REEMIT_MS))return false;
        // Do not spend one of the shared history reads on a row that cannot be emitted yet.
        if(!panelVerifyTail(st,ref))return false;
        const held=st.panelHistories.get(ref.buyer);
        // 预警卡尾：锚点改取卡下方最后买家消息（生产层权威语义）；普通
        // 买家文本尾（type 0|8 诉求）锚点=尾本身，行为不变。
        let mid=ref.mid,pendingKind='1';
        if(cfg.orderConfirmationReview===true&&held?.orderConfirmationAnchor){
            mid=held.orderConfirmationAnchor;pendingKind='order_confirmation_review';
        }else if(cfg.consultationReview===true&&held?.consultationReview===true){
            pendingKind='consultation_review';
        }else if((ref.serviceTodo||panelWarnText(ref.content))&&held?.anchor){
            mid=held.anchor;
        }
        const event={shop_id:str(cfg&&cfg.shopId),buyer_id:ref.buyer,conversation_id:ref.buyer,
            message_id:mid,official_pending:pendingKind};
        st.pending.push({event:event,order:++st.seq,panel:true,tail:ref.mid,content:ref.content,serviceTodo:ref.serviceTodo});
        st.panelKnown[ref.buyer]=ref.mid;st.emitted[ref.buyer]=ref.mid;st.panelEmittedAt[ref.buyer]=now;return true;};
    const scanPanel=st=>{try{
        const now=Date.now();
        const dlog=m=>{try{if(st&&st.diag){st.diag.push({t:now,m:m});while(st.diag.length>80)st.diag.shift();}}catch(_){}};
        if(!Number.isSafeInteger(now)||st.panelBusy||now<st.panelLast+PANEL_POLL_MS)return;
        const current=()=>state()===st&&owned(st)&&!st.disconnected&&routeOk()&&epoch()===st.epoch&&account().ok;
        if(!current()){dlog('panel-scan-currentfail');return;}
        if(st.historyReads>=MAX_HISTORY_READS)return; // never starve tail verification
        const timeout=st.panelRetryDeadline===true?PANEL_TIMEOUT_RETRY_MS:PANEL_TIMEOUT_MS;
        st.panelRetryDeadline=false;
        const controller=new w.AbortController();
        let deadlineReached=false;
        const timer=w.setTimeout(()=>{deadlineReached=true;controller.abort();},timeout);
        st.panelLast=now;st.panelBusy=true;
        st.panelReadController=controller;
        const finish=()=>{
            if(deadlineReached&&current()&&st.panelReadController===controller)
                st.panelRetryDeadline=timeout===PANEL_TIMEOUT_MS;
            w.clearTimeout(timer);st.panelBusy=false;st.panelReadController=null;
        };
        // Always recheck the head before a deep scan, including after a
        // failure. Keep the failed page for one retry after that recheck.
        const page=st.panelNextPage||1;
        const previousComplete=st.panelComplete;
        st.panelComplete=null;
        st.panelCoverage=null;
        st.panelNextPage=1;
        if(page>1){
            const retrying=st.panelRetryPage===page;
            st.panelDeepPage=retrying?2:page;
            st.panelRetryPage=retrying?0:page;
        }
        scanPagePending(st);
        try{
            w.fetch(UNREPLY_PATH,{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store',signal:controller.signal,
                headers:{'Content-Type':'application/json'},body:JSON.stringify({page,size:PANEL_PAGE_SIZE})})
            .then(async response=>{
                if(response.status!==200||controller.signal.aborted||!current()){dlog('panel-scan-status='+response.status);return;}
                const raw=await response.json(),finished=Date.now();
                if(controller.signal.aborted||!current()||!Number.isSafeInteger(finished)||finished<now||finished-now>timeout){dlog('panel-scan-currentfail2');return;}
                st.diag=[]; // 只保留本轮诊断，避免历史残留掩盖当前过滤原因
                const refs=panelCandidates(raw);
                if(refs===null)return;
                // Coverage includes ineligible rows (for example system hints).
                // Require two consecutive complete head reads on this binding.
                const buyers=page===1?completePanelBuyers(raw.result,str(cfg.shopId)):null;
                if(buyers!==null){
                    st.panelComplete={since:now,buyers};
                    if(previousComplete&&now>previousComplete.since&&now-previousComplete.since<=2*PANEL_POLL_MS)
                        st.panelCoverage=JSON.stringify([previousComplete.since,[...new Set([...previousComplete.buyers,...buyers])]]);
                }
                const currentRefs=new Map(refs.map(ref=>[ref.buyer,ref]));
                st.pending=st.pending.filter(item=>!item.panel||currentRefs.get(item.event.buyer_id)?.mid===item.tail);
                // Only an explicit continuation flag permits another page.
                const more=raw.result.has_more===true;
                if(page===1&&more)st.panelNextPage=st.panelDeepPage||2;
                else{
                    st.panelDeepPage=page>1&&more&&page<PANEL_MAX_PAGE?page+1:2;
                    st.panelRetryPage=0;
                }
                st.panelCandidates=currentRefs;
                st.panelCheckedAt=finished;
                dlog('panel-checked');
            }).catch(e=>{dlog('panel-scan-catch '+String(e).slice(0,30));}).finally(finish);
        }catch(_){finish();}
        }catch(_){/* noop */}};

    const emit=(st,info,mid)=>{const event=buyerEvent(info);
        if(!event||event.message_id!==mid||st.emitted[info.conv]===mid||st.pending.length>=256||
            !officialTailReady(st,info,mid))return false;
        const native=storeConversation(info.conv)?.lastMessage;
        const noticeId=interventionRow(native)?decimalId(native.msg_id):null;
        if(noticeId)event.official_pending='1';
        st.pending.push({event,order:++st.seq,vuexPending:info.vuexPending,noticeId});
        st.emitted[info.conv]=mid;return true;};
    // 2026-11-26 用户权威标准（监测层与抖音对齐）：页面「待回复」提示
    // （DOM 待回复/超时分组行 + Vuex unReplyTs 非空倒计时）为标准——页面
    // 提示有待回复会话就必须回复。真机漏回实锤（截图 11:54「已等待6分钟」
    // 买家发图片）：买家尾消息非文本（type=1 图片等）时 buyerEvent 恒 null
    // → emit 永不投递；且平台机器人确认中的会话不在官方 unreply 接口里
    // （CDP 实测 count=0），面板路径也无候选——两路全漏。修复：待回复提示
    // 行 emit 失败时走 pageEmit 必投通道（official_pending='1'，与官方面板
    // 候选同构的页面级官方信号，Python 侧给官方提示权威判定）；能理解的
    // 文本尾仍走原通道（officialTailReady 校验），不能理解的（图片/卡尾）
    // 直接投递由 Python 侧兜底回复。商家人工文本回复尾不投（已回复）。
    const pagePendingTail=(record,conv,mid)=>{const native=record?.lastMessage;
        // 仅收窄形态：native 尾是非文本业务消息（图片 type=1 等，type∉
        // {0,8}，非 hint 卡）且买家发送 → pageEmit 必投（official_pending
        // ='1'，页面级官方信号）。hint 卡尾/incomplete 形状（from 缺失）/
        // 买家或客服文本尾一律交回原通道（emit/officialTailReady/官方接口
        // 候选）——它们的核验语义由既有链路负责，不得绕过。
        // A countdown cannot authorize a reply to a manual order task. The
        // linked official panel/history path still decides review admission.
        return Boolean(native&&str(native.msg_id||"")===mid&&!hintRow(native)&&!serviceTodoRow(native)&&
            !manualOrderConfirmation(native)&&!interventionRow(native)&&
            !isBuyerTextType(native.type)&&native.from&&str(native.from.uid)===conv);};
    const pageCountdown=record=>Boolean(record?.unReplyTs&&record.unReplyTs!=="0");
    const verifiedPageRows=(record,buyer)=>{
        const records=storeState()?.chatList,rows=record?.messageList;
        if(!Array.isArray(records)||records.length>400||
            records.filter(row=>str(row?.userInfo?.uid)===buyer).length!==1||
            !Array.isArray(rows)||!rows.length||rows.length>1000)return null;
        const ids=rows.map(row=>decimalId(row?.msg_id));
        return ids.some((id,index)=>!id||(index>0&&!newerId(id,ids[index-1])))?null:rows;
    };
    const localBuyerRow=(row,buyer)=>scopedHistoryRow(row,buyer)&&row.from.role==="user"&&
        (row.is_aut===undefined||row.is_aut===0)&&(row.manual_reply===undefined||row.manual_reply===0);
    const silentRecommendationTail=(record,buyer,mid)=>{
        const native=record?.lastMessage;
        if(native?.type!==51||native.template_name!=="mall_goods_recommend"||
            native.no_unreply_hint!==1||!decimalId(buyer)||decimalId(native.msg_id)!==mid)return false;
        const rows=verifiedPageRows(record,buyer);
        if(!rows||rows.length<3)return false;
        const [question,hint,card]=rows.slice(-3);
        // Platform recommendation cards carry a buyer role. Only the
        // contiguous, same-account chain below proves a silent conversation.
        return [question,hint,card,native].every(row=>localBuyerRow(row,buyer))&&
            card.type===native.type&&card.template_name===native.template_name&&
            card.no_unreply_hint===1&&!blocksReply(card)&&!blocksReply(native)&&
            decimalId(card.msg_id)===mid&&card.content===native.content&&
            decimalId(card.pre_msg_id)===decimalId(native.pre_msg_id)&&
            hint.type===31&&hint.template_name==="merchant_robot_system_hint_action_button_behind"&&
            hint.no_unreply_hint===1&&hint.conv_silent===true&&
            decimalId(card.pre_msg_id)===decimalId(hint.msg_id)&&decimalId(hint.pre_msg_id)===decimalId(question.msg_id)&&
            question.type===TEXT_MESSAGE_TYPE&&question.template_name==null&&
            typeof question.content==="string"&&Boolean(question.content.trim())&&
            !has(question,"context")&&!has(question,"mall_context")&&!blocksReply(question)&&
            !historyHintFields.some(key=>has(question,key)&&question[key]!==0);
    };
    const pageConsultationTask=(record,buyer,mid)=>{
        const isTask=row=>row?.type===64&&row.template_name==="apply_for_consultation_card_new"&&
            decimalId(row.msg_id)===mid&&localBuyerRow(row,buyer)&&!blocksReply(row)&&
            row.biz_context&&has(row.biz_context,"order_sn")&&has(row.biz_context,"after_sales_id")&&
            !!row.info?.data?.apply_info;
        const native=record?.lastMessage;
        if(!decimalId(buyer)||!isTask(native))return false;
        const rows=verifiedPageRows(record,buyer),loaded=rows?.[rows.length-1];
        return !!(isTask(loaded)&&loaded.content===native.content&&
            loaded.biz_context.order_sn===native.biz_context.order_sn&&
            loaded.biz_context.after_sales_id===native.biz_context.after_sales_id);
    };
    const pageEmit=(st,info,mid)=>{if(!mid||st.pending.length>=256)return false;
        const now=Date.now(),prior=st.pageEmitted.get(info.conv);
        if(!Number.isSafeInteger(now))return false;
        if(st.emitted[info.conv]===mid){
            // Transport export does not prove queue admission. A still-pending
            // page-only row can be submitted again after the same retry window.
            if(prior?.mid!==mid||now-prior.at<PANEL_REEMIT_MS||
                st.pending.some(item=>item.page&&item.event.conversation_id===info.conv&&item.tail===mid))return false;
        }
        if(!pagePendingTail(storeConversation(info.conv),info.conv,mid))return false;
        st.pending.push({event:{shop_id:str(cfg&&cfg.shopId),buyer_id:info.conv,
            conversation_id:info.conv,message_id:mid,official_pending:'1'},order:++st.seq,page:true,tail:mid});
        st.pageEmitted.set(info.conv,{mid,at:now});
        st.emitted[info.conv]=mid;return true;};
    // Vuex 页面级待回复扫描：unReplyTs 非空 = 页面「待回复」倒计时状态
    // （真机探查 chatList 会话项字段）。补 DOM 缺行/虚拟滚动盲区；仅对
    // 非文本买家业务尾经 pageEmit 投递，文本尾由 scan 的官方历史核验处理。
    const scanPagePending=st=>{try{
        const stt=storeState();const list=stt&&Array.isArray(stt.chatList)?stt.chatList:null;
        if(!list)return;
        for(let i=0;i<list.length&&i<400;i++){const c=list[i];
            if(!c||!c.userInfo||!pageCountdown(c))continue;
            const conv=str(c.userInfo.uid);if(!conv)continue;
            const mid=str((c.lastMessage&&c.lastMessage.msg_id)||"");
            pageEmit(st,{conv:conv},mid);}
    }catch(_){/* Vuex mid-update; next poll retries */}};

    const isPendingRow=info=>info.kind==="unTimeout"||info.kind==="timeout";
    const appendVuexPendingText=(st,infos)=>{
        const records=storeState()?.chatList;
        if(!Array.isArray(records))return;
        const rendered=new Set(infos.filter(isPendingRow).map(info=>info.conv));
        for(const record of records.slice(0,400)){
            if(!decimalId(record?.unReplyTs))continue;
            const conv=str(record.userInfo?.uid);
            if(!conv||rendered.has(conv))continue;
            const tail=businessTail(record,conv),mid=decimalId(tail?.msg_id);
            if(!mid||st.emitted[conv]===mid||tail.type!==TEXT_MESSAGE_TYPE||str(tail.from?.uid)!==conv)continue;
            const text=typeof tail.content==="string"?tail.content:tail.text;
            if(typeof text!=="string"||!text.trim())continue;
            rendered.add(conv);
            infos.push({conv,kind:"unTimeout",text,vuexPending:true});
        }
    };

    // Bounded safety net: re-read the visible conversation list and treat any
    // conversation whose lastMessage.msg_id changed as a candidate, catching
    // patches the observer missed. Baseline mode records only the non-pending
    // conversations' latest msg_id; PENDING rows (kind unTimeout/timeout = the
    // "待回复/超时" group) are deliberately NOT absorbed at baseline so that
    // pre-existing unanswered buyer messages get auto-replied once at poll.
    const scan=(st,baselineOnly)=>{const visiblePending=new Set();try{
        const lists=d.querySelectorAll(LIST_SELECTOR),infos=[];
        for(let l=0;l<lists.length;l++){const nodes=lists[l].querySelectorAll?lists[l].querySelectorAll(ITEM_SELECTOR):[];
            for(let i=0;i<nodes.length;i++){const info=itemInfo(nodes[i]);if(info)infos.push(info);}}
        // A countdown can survive a restart before its row is rendered.
        // Discover it through the same bounded, rotating history queue.
        if(!baselineOnly)appendVuexPendingText(st,infos);
        // Slow/failing history for the first few rows must not monopolize the
        // bounded IO slots on every poll and starve later pending buyers.
        const offset=baselineOnly||!infos.length?0:st.historyCursor%infos.length;
        if(!baselineOnly&&infos.length)st.historyCursor=(offset+MAX_HISTORY_READS)%infos.length;
        for(let i=0;i<infos.length;i++){const info=infos[(offset+i)%infos.length];
                const pending=isPendingRow(info);
                const mid=nodeMid(info);
                if(baselineOnly){if(!pending&&mid)st.known[info.conv]=mid;continue;}
                if(!mid)continue;
                if(pending){
                    if(!info.vuexPending)visiblePending.add(info.conv);
                    // Pending (待回复/超时) rows are answered once regardless of
                    // the all-list msg_id baseline (same conv appears as both a
                    // pending and an all node; the all node would otherwise
                    // swallow this via prior===mid).
                    // Commit the seen ID only after admission. DOM text and
                    // Vuex identity can arrive in separate renders; a full
                    // queue must also leave the row retryable on the next poll.
                    if(st.emitted[info.conv]!==mid&&emit(st,info,mid))st.emitted[info.conv]=mid;
                    else if(!info.vuexPending)pageEmit(st,info,mid);
                    continue;
                }
                const prior=convMid(st,info.conv);
                if(prior===mid)continue;
                if(emit(st,info,mid))st.known[info.conv]=mid;}
        }catch(_){/* list may be mid-update; poll retries */}
        return visiblePending;};

    const installObserver=(st,lists)=>{let observer;try{
        observer=new w.MutationObserver(mutations=>{
            for(let m=0;m<mutations.length;m++){const mutation=mutations[m];
                if(mutation.type==="childList"){
                    for(let a=0;a<mutation.addedNodes.length;a++){const node=mutation.addedNodes[a];
                        if(!node||node.nodeType!==1)continue;
                        const info=itemInfo(node);if(!info)continue;
                        const pending=info.kind==="unTimeout"||info.kind==="timeout";
                        const mid=nodeMid(info);if(!mid)continue;
                        if(pending){
                            if(st.emitted[info.conv]===mid)continue;
                            if(emit(st,info,mid))st.emitted[info.conv]=mid;
                            else pageEmit(st,info,mid);
                            continue;
                        }
                        const prior=convMid(st,info.conv);
                        if(prior===mid)continue;
                        if(emit(st,info,mid))st.known[info.conv]=mid;}
                }else if(mutation.type==="attributes"&&mutation.target){
                    const info=itemInfo(mutation.target);if(!info)continue;
                    const pending=info.kind==="unTimeout"||info.kind==="timeout";
                    const mid=nodeMid(info);if(!mid)continue;
                    if(pending){
                        if(st.emitted[info.conv]===mid)continue;
                        if(emit(st,info,mid))st.emitted[info.conv]=mid;
                        else pageEmit(st,info,mid);
                        continue;
                    }
                    const prior=convMid(st,info.conv);
                    if(prior===mid)continue;
                    if(emit(st,info,mid))st.known[info.conv]=mid;}}});
        for(let l=0;l<lists.length;l++)observer.observe(lists[l],
            {childList:true,subtree:true,attributes:true,attributeFilter:["data-random","class"]});
        return observer;}catch(_){
            if(observer){try{observer.disconnect();}catch(_){}}
            return null;
        }};

    const started=st=>result("STARTED",{account_verified:true,source_verified:true,document_matches:true,
        active:true,subscription_installed:true,handle_verified:true,start_acknowledged:true,
        loaded_id_exclusion_verified:true,loaded_id_count:st.loaded,registration_cut:st.cut,
        last_sequence:st.cut,pending_count:0,cleanup_reason:"none"});

    if(!cfgOk()||action!=="preflight"&&!str(cfg&&cfg.documentEpoch)){
        return result("BLOCKED",{diagnostics:["INGRESS_CONFIG_INVALID"],cleanup_reason:"invalid_state"});}

    if(action==="preflight"){
        const diagnostics=[];
        let sourceOk=false;try{sourceOk=Boolean(d.querySelectorAll&&d.querySelectorAll(LIST_SELECTOR).length);}catch(_){}
        if(!routeOk())diagnostics.push("INGRESS_ROUTE_UNVERIFIED");
        if(!(str(cfg.documentEpoch)===epoch()))diagnostics.push("INGRESS_DOCUMENT_UNVERIFIED");
        const acc=account();if(!acc.ok)diagnostics.push("INGRESS_ACCOUNT_UNVERIFIED");
        if(!sourceOk)diagnostics.push("INGRESS_SOURCE_UNVERIFIED");
        return result(diagnostics.length?"BLOCKED":"READY",{account_verified:acc.ok,source_verified:sourceOk,
            document_matches:str(cfg.documentEpoch)===epoch(),diagnostics:diagnostics,
            registration_cut:null,cleanup_reason:diagnostics.length?"not_started":"none"});}

    if(action==="start"){
        if(!routeOk())return result("BLOCKED",{diagnostics:["INGRESS_ROUTE_UNVERIFIED"],cleanup_reason:"not_started"});
        if(str(cfg.documentEpoch)!==epoch())return result("BLOCKED",{diagnostics:["INGRESS_DOCUMENT_UNVERIFIED"],cleanup_reason:"not_started"});
        if(!account().ok)return result("BLOCKED",{diagnostics:["INGRESS_ACCOUNT_UNVERIFIED"],cleanup_reason:"not_started"});
        let st=state();
        if(st&&owned(st)&&st.observer&&!st.disconnected){
            // Replay the original baseline. A fresh scan would consume events
            // that arrived between the first START and the retry.
            return st.baselineReady===true?started(st):result("BLOCKED",{
                diagnostics:["INGRESS_START_CALLBACK_UNVERIFIED"],cleanup_reason:"invalid_state"});
        }
        const lists=d.querySelectorAll(LIST_SELECTOR);
        if(!lists.length){
            if(st===null)return result("BLOCKED",{account_verified:true,document_matches:true,registration_cut:null,
                diagnostics:["INGRESS_SOURCE_UNVERIFIED"],cleanup_reason:"not_started",
                start_inspection:"owned-pdd-list-not-installed-v1"});
            return result("BLOCKED",{diagnostics:["INGRESS_SUBSCRIBE_FAILED"],cleanup_reason:"install_failed"});
        }
        if(st&&st.observer){try{st.observer.disconnect();}catch(_){}stopHistory(st);
            try{delete w[BRAND];}catch(_){}}
        st=createState();
        if(state()!==st||!owned(st))return result("BLOCKED",{
            diagnostics:["INGRESS_SLOT_NOT_OWNED"],cleanup_reason:"invalid_state"});
        ensureHistoryState(st);
        const observer=installObserver(st,lists);
        if(!observer)return result("BLOCKED",{diagnostics:["INGRESS_SUBSCRIBE_FAILED"],cleanup_reason:"install_failed"});
        st.observer=observer;st.disconnected=false;st.pending=[];
        scan(st,true); // baseline: record + number, never emit
        st.loaded=st.seq;st.cut=st.seq;st.pending=[];
        st.exportedSequence=st.cut;
        st.baselineReady=true;
        return started(st);}

    if(action==="poll"){
        const st=state();
        if(!st||!owned(st))return result("BLOCKED",{diagnostics:["INGRESS_SLOT_NOT_OWNED"],cleanup_reason:"invalid_state"});
        if(!routeOk())return result("BLOCKED",{active:false,diagnostics:["INGRESS_ROUTE_UNVERIFIED"],cleanup_reason:"document_changed"});
        if(st.epoch!==epoch())return result("BLOCKED",{active:false,diagnostics:["INGRESS_DOCUMENT_UNVERIFIED"],cleanup_reason:"document_changed"});
        if(!account().ok)return result("BLOCKED",{active:false,diagnostics:["INGRESS_ACCOUNT_UNVERIFIED"],cleanup_reason:"account_changed"});
        ensureHistoryState(st);
        const visiblePending=scan(st,false);
        scanPanel(st);
        const panelFresh=Number.isSafeInteger(st.panelCheckedAt)&&Date.now()>=st.panelCheckedAt
            &&Date.now()-st.panelCheckedAt<=PANEL_POLL_MS+PANEL_TIMEOUT_MS;
        if(panelFresh)for(const ref of st.panelCandidates.values())panelEmit(st,ref);
        const events=[],sequencedAtExport=Number.isSafeInteger(st.exportedSequence);let dropped=0, reviewChecks=0;
        while(st.pending.length&&events.length<MAX_EVENTS_PER_POLL){const item=st.pending.shift();
            if(item.order>st.cut){
                const conv=item.event.conversation_id,mid=item.event.message_id;
                // 预警卡候选的事件锚点=卡下方买家消息，尾核验与去重清理
                // 仍按预警卡尾 id（item.tail）进行。
                const tail=item.tail||mid;
                // A mutation callback can queue before the next poll. Recheck
                // its proof age and the same native record before handoff.
                // item.page（页面待回复提示投递）免 tail 校验：页面提示本身
                // 即页面级权威信号（用户标准：页面提示为标准，有就必须回
                // 复），且非文本尾（图片/卡）无 content 可校验。
                const panelRef=item.panel?st.panelCandidates.get(conv):null;
                const pageRecord=item.page?storeConversation(conv):null;
                const ready=item.panel?panelFresh&&panelRef?.mid===tail&&panelRef.content===item.content&&
                    Boolean(panelRef.serviceTodo)===Boolean(item.serviceTodo)&&panelVerifyTail(st,panelRef)&&
                    (!item.serviceTodo||st.panelHistories.get(conv)?.anchor===mid):
                    item.page?pagePendingTail(pageRecord,conv,mid)&&(visiblePending.has(conv)||pageCountdown(pageRecord)):
                        (!item.noticeId||decimalId(storeConversation(conv)?.lastMessage?.msg_id)===item.noticeId)&&
                        officialTailReady(st,{conv,vuexPending:item.vuexPending},mid);
                const pendingKind=item.event.official_pending,held=st.panelHistories.get(conv);
                const stillReview=pendingKind==='order_confirmation_review'?
                    cfg.orderConfirmationReview===true&&held?.orderConfirmationAnchor===mid:
                    pendingKind!=='consultation_review'||(cfg.consultationReview===true&&held?.consultationReview===true);
                // Enqueue order is local. Only a candidate that passes the
                // final read proof consumes an exported sequence number.
                if(ready&&stillReview){
                    const exported=Object.assign({},item.event,{seq:sequencedAtExport?++st.exportedSequence:item.order});
                    if(item.page&&cfg.silentRecommendationReview===true&&silentRecommendationTail(pageRecord,conv,mid))
                        exported.official_pending='silent_recommendation_review';
                    else if(item.page&&cfg.consultationReview===true&&pageConsultationTask(pageRecord,conv,mid))
                        exported.official_pending='consultation_review';
                    const imageTail=item.page&&pageRecord?.lastMessage?.type===1;
                    if((item.panel||imageTail)&&exported.official_pending==='1'&&
                        typeof verifyPendingTail==='function'&&reviewChecks<MAX_HISTORY_READS){
                        reviewChecks++;
                        try{
                            const mode=imageTail?'verify_buyer_image_tail':'verify_source_card_history';
                            if(verifyPendingTail({shop_id:cfg.shopId,operator_id:cfg.operatorId,
                                buyer_id:exported.buyer_id,conversation_id:conv,message_id:mid,
                                document_epoch:cfg.documentEpoch},mode)===true)
                                exported.official_pending=imageTail?'image_tail_recovery':'source_card_recovery';
                        }catch(_){}
                    }
                    events.push(exported);
                }
                else{
                    if(st.emitted[conv]===tail)delete st.emitted[conv];
                    if(st.known[conv]===tail)delete st.known[conv];
                    if(st.panelKnown[conv]===tail){delete st.panelKnown[conv];delete st.panelEmittedAt[conv];}
                    if(item.page&&st.pageEmitted.get(conv)?.mid===mid)st.pageEmitted.delete(conv);
                }
            }else dropped+=1;}
        if(dropped&&!sequencedAtExport)st.seq-=dropped;
        let panelVerified=0;st.panelHistories.forEach(v=>{if(v.verified)panelVerified+=1;});
        return result("ACTIVE",{account_verified:true,source_verified:true,document_matches:true,
            active:true,subscription_installed:true,handle_verified:true,start_acknowledged:true,
            loaded_id_exclusion_verified:true,loaded_id_count:st.loaded,registration_cut:st.cut,
            last_sequence:lastExported(st),pending_count:st.pending.length,events:events,cleanup_reason:"none",
            panel_candidates:st.panelCandidates.size,panel_known:Object.keys(st.panelKnown).length,
            panel_verified:panelVerified,panel_busy:st.panelBusy,
            panel_coverage:panelFresh?panelCoverageWithPagePending(st):null,
            panel_diag:(panelFresh?"PANEL_SAMPLE_CURRENT":"PANEL_SAMPLE_UNVERIFIED")+
                (st.panelHistories.size&&[...st.panelHistories.values()].some(v=>v.silent===true)?"|panel-silent":"")+
                (events.some(e=>e.official_pending==='1'&&st.panelCandidates.has(e.buyer_id)
                    &&st.panelCandidates.get(e.buyer_id).mid!==e.message_id)?"|panel-anchor":"")});}

    if(action==="stop"){
        const st=state();
        if(!st){
            // Slot absent: the page was reset/navigated and no live subscription
            // exists to remove. A confirmed stop (instead of BLOCKED) breaks the
            // cleanup deadlock: a missing slot can never confirm a stop, and a
            // context that cannot confirm can never rebuild and re-start.
            return result("STOPPED",{active:false,subscription_installed:false,handle_verified:true,
                unsubscribe_called:false,cleanup_verified:true,pending_count:0,cleanup_reason:"not_started"});
        }
        if(!owned(st))return result("BLOCKED",{diagnostics:["INGRESS_NOT_STARTED"],cleanup_reason:"not_started"});
        let stopInspection="pdd-stop-inspection-failed-v1";
        try {
            if(!routeOk()||st.epoch!==epoch())stopInspection="pdd-stop-document-changed-v1";
            else if(!account().ok)stopInspection="pdd-stop-account-unverified-v1";
            else if(st.disconnected||!st.observer)stopInspection="pdd-stop-observer-unverified-v1";
            else if(!Array.isArray(st.pending)||st.pending.length!==0)stopInspection="pdd-stop-events-pending-v1";
            else if(st.historyReads!==0)stopInspection="pdd-stop-history-pending-v1";
            else if(st.panelBusy!==false){
                stopInspection="pdd-stop-panel-pending-v1";
                const read=st.panelReadController;
                // This query is read-only. The next listener scans it again.
                // Never discard queued events or unprocessed DOM changes.
                if(cfg.cancelPanelReadOnIdentityStop===true&&read){
                    if(st.observer.takeRecords().length!==0)stopInspection="pdd-stop-mutations-pending-v1";
                    else{
                        read.abort();
                        if(read.signal.aborted===true&&st.panelReadController===read)
                            stopInspection="owned-pdd-panel-read-cancelled-stop-v1";
                    }
                }
            }
            else if(st.observer.takeRecords().length!==0)stopInspection="pdd-stop-mutations-pending-v1";
            else stopInspection="owned-pdd-idle-stop-v1";
        } catch (_) { /* An ordinary unsubscribe can still proceed without proof of an empty queue. */ }
        let verified=false;
        try{if(st.observer)st.observer.disconnect();verified=true;}catch(_){/* already disconnected */}
        st.disconnected=true;
        stopHistory(st);
        try{delete w[BRAND];}catch(_){}
        return result("STOPPED",{account_verified:true,source_verified:true,document_matches:true,
            active:false,subscription_installed:true,handle_verified:true,unsubscribe_called:true,
            cleanup_verified:verified,loaded_id_count:st.loaded,registration_cut:st.cut,
            last_sequence:lastExported(st),pending_count:0,cleanup_reason:"explicit_stop",stop_inspection:stopInspection});}

    return result("BLOCKED",{diagnostics:["INGRESS_ACTION_INVALID"],cleanup_reason:"invalid_state"});
})
