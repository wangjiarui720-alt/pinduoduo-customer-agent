/* Explicit, single-use native conversation selection. Never sends a message. */
(function (cfg, readSnapshot) {
    "use strict";
    const result = {schema_version:1, status:"BLOCKED", invoked:false, can_send:false, reason:"FOCUS_UNVERIFIED"};
    const LEGACY_SLOT="__duoduo_owned_focus_v1__", LEGACY_BRAND="duoduo-owned-focus-v1";
    const SLOT="__duoduo_owned_focus_v2__", BRAND="duoduo-owned-focus-v2", FOCUS_LIMIT=2048;
    const GET=Map.prototype.get, HAS=Map.prototype.has, SET=Map.prototype.set;
    const ENTRIES=Map.prototype.entries, DELETE=Map.prototype.delete;
    const SIZE=Object.getOwnPropertyDescriptor(Map.prototype,"size").get;
    const APPLY=Reflect.apply;
    let state;
    let operations=0;
    const object=value=>value!==null&&typeof value==="object";
    const own=(value,key)=> {
        if (++operations>2000) throw null;
        if (!object(value)&&typeof value!=="function") return undefined;
        const d=Object.getOwnPropertyDescriptor(value,key);
        return d&&Object.prototype.hasOwnProperty.call(d,"value")?d.value:undefined;
    };
    const path=(value,keys)=>{for(const key of keys)value=own(value,key);return value;};
    const id=value=>typeof value==="string"&&value.length>0&&value.length<=256&&value===value.trim()&&
        !/[\x00-\x1f\x7f]/.test(value)&&!/^(?:0|-1|none|null|undefined|unknown)$/i.test(value);
    const fail=reason=>({...result,reason});
    const values=model=> {
        if (!object(model)) return undefined;
        const symbols=Object.getOwnPropertySymbols(model);
        if(symbols.length>8)throw null;
        const found=symbols.filter(s=>/mobx/i.test(Symbol.prototype.toString.call(s)));
        if(found.length!==1)return undefined;
        const map=path(model,[found[0],"values_"]);
        HAS.call(map,null);return map;
    };
    const field=(model,key)=> {
        const map=values(model);
        return map&&HAS.call(map,key)?path(GET.call(map,key),["value_","storedValue"]):undefined;
    };
    const nativeMap=value=> {
        try{HAS.call(value,null);return value;}catch(_){}
        const map=own(value,"data_");HAS.call(map,null);return map;
    };
    const currentChildren=entry=> {
        try {
            const reads=[];
            const data=(owner,key)=> {
                if(++operations>2000||!object(owner))throw null;
                const d=Object.getOwnPropertyDescriptor(owner,key);
                if(!d||!Object.prototype.hasOwnProperty.call(d,"value"))throw null;
                reads.push([owner,key,d]);return d.value;
            };
            const node=data(entry,"value_");
            // A current unmaterialized ObjectNode is not an initial snapshot.
            if(data(node,"storedValue")!==undefined)return null;
            const children=data(node,"_childNodes");
            if(!object(children))return null;
            const proto=Object.getPrototypeOf(children);
            if(proto!==Object.prototype&&proto!==null)return null;
            const identifiers={};
            for(const key of ["id","buyerId","serviceEntityId"])
                identifiers[key]=data(data(children,key),"storedValue");
            return {identifiers,stable:()=>Object.getPrototypeOf(children)===proto&&reads.every(([owner,key,old])=> {
                const d=Object.getOwnPropertyDescriptor(owner,key);
                return d&&Object.prototype.hasOwnProperty.call(d,"value")&&d.value===old.value&&
                    d.enumerable===old.enumerable&&d.configurable===old.configurable&&d.writable===old.writable;
            })};
        } catch(_){return null;}
    };
    const route=()=>location.protocol==="https:"&&(!location.port||location.port==="443")&&(
        location.hostname==="im.jinritemai.com"&&location.pathname.replace(/\/$/,"")==="/pc_seller_v2/main/workspace"||
        location.hostname==="mms.pinduoduo.com"&&location.pathname.replace(/\/$/,"")==="/chat-merchant/index.html"||
        // 2026-11-19 快语/微信小店：与各自 native reader 的 routeOk 同源。
        location.hostname==="store.weixin.qq.com"&&(location.pathname==="/shop"||location.pathname.indexOf("/shop/")===0)||
        location.hostname==="im.kwaixiaodian.com"&&(location.pathname==="/pc"||location.pathname.indexOf("/pc/")===0||location.pathname===""));
    const snapshotOK=s=>object(s)&&s.schema_version===1&&s.platform===cfg.platform&&s.adapter_verified===true&&
        s.account_identity_verified===true&&Array.isArray(s.account_diagnostics)&&s.account_diagnostics.length===0&&
        s.account_state&&s.account_state.login_expired===false&&s.account_state.network_error===false&&
        Array.isArray(s.diagnostics)&&s.diagnostics.length===0&&s.identity&&
        s.identity.shop_id===cfg.shop_id&&s.identity.operator_id===cfg.operator_id&&
        id(s.identity.customer_id)&&id(s.identity.conversation_id)&&
        s.baseline&&s.baseline.document_epoch===cfg.document_epoch&&
        s.render_pending===false&&s.composer_empty===true&&s.attachments_present===false;
    const lease=(now=Date.now())=>Number.isFinite(cfg.issued_ms)&&Number.isFinite(cfg.expires_ms)&&
        cfg.expires_ms>cfg.issued_ms&&cfg.expires_ms-cfg.issued_ms<=5000&&
        now>=cfg.issued_ms&&now<cfg.expires_ms&&
        (state===undefined||cfg.expires_ms>own(state,"retiredThrough"));
    const consumeSelection=()=> {
        const now=Date.now();
        if(!lease(now))return false;
        if(state===undefined) {
            if(Object.getOwnPropertyDescriptor(window,SLOT))return false;
            state={brand:BRAND,records:new Map(),retiredThrough:-Infinity};
            Object.defineProperty(window,SLOT,{value:state,enumerable:false,configurable:true,writable:false});
        }
        const records=own(state,"records");
        if(own(window,SLOT)!==state||own(state,"brand")!==BRAND||HAS.call(records,cfg.nonce))return false;
        if(SIZE.call(records)>=FOCUS_LIMIT) {
            // Remember the cutoff after eviction so a wall-clock rollback
            // cannot make a discarded lease executable again.
            for(const [nonce, expires] of ENTRIES.call(records)) {
                if(Number.isFinite(expires)&&expires<=now) {
                    DELETE.call(records,nonce);
                    state.retiredThrough=Math.max(state.retiredThrough,expires);
                }
            }
        }
        if(SIZE.call(records)>=FOCUS_LIMIT||!lease())return false;
        SET.call(records,cfg.nonce,cfg.expires_ms);
        return true;
    };
    // An unselected workspace has no message-list/composer snapshot. Its
    // independent proof permits selection only; it never fills reader flags.
    const emptyProof=()=> {
        try {
            const descriptors=[],entries=[],symbols=[];
            const data=(owner,key)=> {
                if(++operations>2000||(!object(owner)&&typeof owner!=="function"))throw null;
                const d=Object.getOwnPropertyDescriptor(owner,key);
                if(!d||!Object.prototype.hasOwnProperty.call(d,"value"))throw null;
                descriptors.push([owner,key,d]);return d.value;
            };
            const through=(owner,keys)=>{for(const key of keys)owner=data(owner,key);return owner;};
            const stored=(model,key)=> {
                if(!object(model))throw null;
                const keys=Object.getOwnPropertySymbols(model);
                if(keys.length>8)throw null;
                const mobx=keys.filter(s=>/mobx/i.test(Symbol.prototype.toString.call(s)));
                if(mobx.length!==1)throw null;
                symbols.push([model,keys]);
                const map=through(model,[mobx[0],"values_"]);
                if(!HAS.call(map,key))throw null;
                const entry=GET.call(map,key);entries.push([map,key,entry]);
                return through(entry,["value_","storedValue"]);
            };
            const root=through(window,["__monaGlobalStore","data","initContextData","Store","instance"]);
            const buyer=stored(root,"buyerMap");
            // Missing fields, accessors, null and empty strings do not prove
            // that the native selection has never acquired a customer.
            if(stored(buyer,"currentTalkingBuyerId")!==undefined||
                stored(buyer,"currentTalkingServiceEntityId")!==undefined)return null;
            const info=stored(root,"conversationsInfo"),self=stored(root,"selfInfo"),shop=stored(root,"shopInfo");
            if(stored(info,"isInitPulling")!==false||stored(info,"isPullingConversations")!==false||
                stored(self,"id")!==cfg.operator_id||stored(shop,"id")!==cfg.shop_id||
                stored(self,"loginExpired")!==false||stored(self,"networkError")!==false||
                typeof data(buyer,"setCurrentTalkingBuyer")!=="function")return null;
            const epoch=performance.timeOrigin;
            if(!Number.isFinite(epoch)||epoch<=0||String(epoch)!==cfg.document_epoch)return null;
            const editable=node=>!!node&&(node.isContentEditable===true||node.tagName==="TEXTAREA"||node.tagName==="INPUT");
            const visible=node=>!!node&&node.isConnected!==false&&node.getClientRects().length>0&&
                getComputedStyle(node).display!=="none"&&getComputedStyle(node).visibility!=="hidden";
            const dom=()=> {
                for(const selector of [".messageList","#im-input-box","#im-input-box textarea[class*='inputArea_']",
                    'input[type="file"]',"#im-input-box img,#im-input-box video,#im-input-box audio,#im-input-box canvas",
                    "textarea,[contenteditable]"])if(document.querySelectorAll(selector).length!==0)return null;
                const modals=document.querySelectorAll('[role="dialog"],.ant-modal');
                if(modals.length>128)return null;
                for(let i=0;i<modals.length;i++)if(visible(modals.item(i)))return null;
                const active=document.activeElement;
                if(editable(active))return null;
                // Native search/order filters outside the chat workspace are
                // not drafts. The independently observed empty chat area must
                // itself contain no editor, including hidden input controls.
                const workspaces=document.querySelectorAll("#workspace-chat");
                if(workspaces.length!==1)return null;
                const workspace=workspaces.item(0);
                if(!visible(workspace)||workspace.querySelectorAll("input,textarea,[contenteditable]").length!==0)return null;
                const matches=document.evaluate("//*[text()[normalize-space(.)='请选择会话，与消费者聊天']]",document,null,
                    XPathResult.ORDERED_NODE_SNAPSHOT_TYPE,null);
                if(matches.snapshotLength!==1)return null;
                const placeholder=matches.snapshotItem(0);
                if(!visible(placeholder)||!workspace.contains(placeholder))return null;
                return {placeholder,workspace,active};
            };
            const initial=dom();if(!initial)return null;
            return ()=> {
                if(!route()||!lease()||performance.timeOrigin!==epoch||String(epoch)!==cfg.document_epoch)return false;
                if(!descriptors.every(([owner,key,old])=> {
                    const d=Object.getOwnPropertyDescriptor(owner,key);
                    return d&&Object.prototype.hasOwnProperty.call(d,"value")&&d.value===old.value&&
                        d.enumerable===old.enumerable&&d.configurable===old.configurable&&d.writable===old.writable;
                })||!entries.every(([map,key,entry])=>HAS.call(map,key)&&GET.call(map,key)===entry)||
                    !symbols.every(([model,old])=>{const now=Object.getOwnPropertySymbols(model);
                        return now.length===old.length&&now.every((key,i)=>key===old[i]);}))return false;
                const current=dom();return !!current&&current.placeholder===initial.placeholder&&
                    current.workspace===initial.workspace&&current.active===initial.active;
            };
        } catch(_){return null;}
    };
    const emptySnapshotOK=s=>object(s)&&s.schema_version===1&&s.platform==="douyin"&&s.adapter_verified===true&&
        s.account_identity_verified===true&&Array.isArray(s.account_diagnostics)&&s.account_diagnostics.length===0&&
        s.account_state&&s.account_state.login_expired===false&&s.account_state.network_error===false&&
        s.identity&&s.identity.shop_id===cfg.shop_id&&s.identity.operator_id===cfg.operator_id&&
        s.identity.customer_id===""&&s.identity.conversation_id===""&&s.render_pending===false&&
        Array.isArray(s.diagnostics)&&s.diagnostics.length===1&&s.diagnostics[0]==="NATIVE_MESSAGE_LIST_UNAVAILABLE";
    // 2026-11-26 官方待回复面板候选可能不在页面已渲染的 .chat-list 里
    // （页面只渲染最近若干会话；真机铁证：shop-5 买家 3865217900 不在
    // chatList/DOM → focus 无处可点 → READ 恒 PENDING 死循环）。商家在
    // 官方面板点开这类会话时，页面走 /plateau/chat/list 拉取历史 → 官方
    // mutation 写 chatList → 官方 action 切换。这里用同一页面的官方
    // store 复刻这一只读打开动作：不调用发送端点、不导出任何消息内容、
    // 凭据不出页面、失败不抛出。节流：同一买家 3s 内至多一次、30s 窗口
    // 内至多 3 次，全局槽位有界（64 买家）。
    const OPEN_BRAND="duoduo-owned-open-v1", OPEN_SLOT="__duoduo_owned_open_v1__";
    const OPEN_COOLDOWN_MS=3000, OPEN_WINDOW_MS=30000, OPEN_WINDOW_MAX=3,
        OPEN_TIMEOUT_MS=3000, OPEN_HISTORY_LIMIT=11, OPEN_BUYER_LIMIT=64;
    // 面板行缓存（ingress 在面板行新鲜时写入 __duoduo_panel_cache__）的有效期。
    // 覆盖面板行消失后的多次 focus 重投退避（每次失败 5 分钟退避，attempts 常
    // 3~4 次，跨 15~20 分钟）。延长到 2 小时：官方面板行分钟级波动后可能长时间
    // 不再出现，缓存越久越能兜住「面板行消失 + fetch 空」的重投窗口；即使重投
    // 间隔更长也不易落入不可靠的 WS 兜底 → focus_deadline_exhausted。
    const PANEL_CACHE_TTL_MS=7200000;
    const decimalId=value=> {
        const text=typeof value==="number"&&Number.isSafeInteger(value)?String(value):value;
        return typeof text==="string"&&/^[1-9][0-9]{0,255}$/.test(text)?text:null;
    };
    const newerId=(a,b)=>a.length>b.length||a.length===b.length&&a>b;
    const pddBuyerVideo=/*pdd_buyer_video*/(()=>false);
    const pddRoute=()=>route()&&location.hostname==="mms.pinduoduo.com";
    const pddAccountOk=s=>object(s)&&s.schema_version===1&&s.platform==="pinduoduo"&&
        s.adapter_verified===true&&s.account_identity_verified===true&&
        Array.isArray(s.account_diagnostics)&&s.account_diagnostics.length===0&&
        s.account_state&&s.account_state.login_expired===false&&s.account_state.network_error===false&&
        s.identity&&s.identity.shop_id===cfg.shop_id&&s.identity.operator_id===cfg.operator_id;
    const pddSelectionSafe=s=> {
        if(!pddAccountOk(s)||s.render_pending!==false||s.attachments_present!==false||
            !s.baseline||s.baseline.document_epoch!==cfg.document_epoch)return false;
        // A verified unselected workspace has no composer. An occupied
        // composer in an active conversation never qualifies.
        return s.composer_empty===true||(s.composer_empty===false&&
            !id(s.identity.customer_id)&&!id(s.identity.conversation_id)&&Array.isArray(s.diagnostics)&&
            s.diagnostics.includes("SELECTED_CONVERSATION_UNVERIFIED")&&s.diagnostics.includes("COMPOSER_UNAVAILABLE"));
    };
    const pddEmptyHistory=s=>pddSelectionSafe(s)&&s.composer_empty===true&&
        s.identity.customer_id===cfg.buyer_id&&s.identity.conversation_id===cfg.conversation_id&&
        s.latest_message===null&&s.latest_inbound===null&&s.replyable===false&&
        Array.isArray(s.diagnostics)&&s.diagnostics.includes("CONVERSATION_NATIVE_HISTORY_EMPTY");
    const pddShopEndpoint=s=>s&&s.role==="mall_cs"&&
        (String(s.uid)===cfg.shop_id||String(s.mall_id)===cfg.shop_id)&&
        (!("uid" in s)||String(s.uid)===cfg.shop_id)&&(!("mall_id" in s)||String(s.mall_id)===cfg.shop_id);
    const pddBuyerEndpoint=s=>s&&s.role==="user"&&String(s.uid)===cfg.buyer_id;
    const replyChannelOpen=row=>row.conv_silent===undefined||row.conv_silent===false;
    const linkedPddSourceCard=(row,anchor)=>row.type===41&&row.template_name==="user_source"&&
        decimalId(row.pre_msg_id)===anchor&&row.no_unreply_hint===1&&replyChannelOpen(row)&&
        (row.is_aut===undefined||row.is_aut===0)&&(row.manual_reply===undefined||row.manual_reply===0)&&
        pddBuyerEndpoint(row.from)&&pddShopEndpoint(row.to);
    const linkedFaqGuide=(row,anchor)=>{
        const parts=row.info?.mall_item_content;
        return row.type===31&&row.template_name==="guide_merchant_tips"&&decimalId(row.pre_msg_id)===anchor&&
            row.no_unreply_hint===1&&row.is_aut===0&&(row.manual_reply===undefined||row.manual_reply===0)&&
            replyChannelOpen(row)&&pddBuyerEndpoint(row.from)&&pddShopEndpoint(row.to)&&
            row.content==="您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置"&&row.info?.version===1&&
            Array.isArray(parts)&&parts.length===2&&parts[0]?.type==="text"&&parts[1]?.type==="menu_item";
    };
    const shippingDelayNotice=row=>{
        const info=row?.info, buyerText="已催促商家尽快发货，请您耐心等待";
        const merchantText="订单已发货延误，消费者催促尽快发货，请您尽快发出，若库存不足，建议您申请缺货。";
        const oneText=(items,text)=>Array.isArray(items)&&items.length===1&&items[0]?.type==="text"&&items[0].text===text;
        return row?.type===31&&row.template_name==="delay_ship_3_d_urge_mall_b_c"&&row.from?.role==="mall_cs"&&row.to?.role==="user"&&
            row.no_unreply_hint===1&&row.is_aut===0&&(row.manual_reply===undefined||row.manual_reply===0)&&
            (row.conv_silent===undefined||row.conv_silent===false)&&row.content===buyerText&&info?.version===0&&
            info.mall_content===merchantText&&oneText(info.item_content,buyerText)&&oneText(info.mall_item_content,merchantText)&&
            ["is_system_hint","is_system_hint_mall","is_system_hint_user","system_hint","no_reply_hint","is_system_message","is_system"]
                .every(key=>!(key in row)||row[key]===0);
    };
    const linkedProductRecommendation=(head,entry,anchor)=>{
        const info=head?.info;
        return !!((!entry||linkedPddSourceCard(entry,anchor))&&head.type===51&&head.template_name==="mall_goods_recommend"&&
            head.no_unreply_hint===1&&head.is_aut===0&&(head.manual_reply===undefined||head.manual_reply===0)&&
            replyChannelOpen(head)&&pddBuyerEndpoint(head.from)&&pddShopEndpoint(head.to)&&
            decimalId(head.pre_msg_id)===(entry?decimalId(entry.msg_id):anchor)&&typeof info?.title==="string"&&
            Number.isFinite(info.valid_time)&&info.params!==null&&typeof info.params==="object"&&
            !Array.isArray(info.params)&&Array.isArray(info.goods_list));
    };
    const openConversation=(before, anchor)=> {
        try {
            if(!pddRoute()||!lease()||!id(cfg.buyer_id)||!id(cfg.conversation_id))return false;
            if(typeof fetch!=="function"||typeof AbortController!=="function")return false;
            const buyerBefore=before.identity.customer_id, conversationBefore=before.identity.conversation_id;
            const unselected=before.composer_empty===false;
            if(!unselected&&(!id(buyerBefore)||!id(conversationBefore)))return false;
            const now=Date.now();
            let slot=own(window,OPEN_SLOT);
            if(slot!==undefined&&own(slot,"brand")!==OPEN_BRAND)slot=undefined;
            if(slot===undefined) {
                if(Object.getOwnPropertyDescriptor(window,OPEN_SLOT))return false;
                slot={brand:OPEN_BRAND,attempts:new Map()};
                Object.defineProperty(window,OPEN_SLOT,{value:slot,enumerable:false,configurable:true,writable:false});
            }
            if(own(window,OPEN_SLOT)!==slot)return false;
            const attempts=own(slot,"attempts");
            if(!attempts)return false;
            const buyer=cfg.buyer_id;
            const previous=GET.call(attempts,buyer)??null;
            if(previous===null&&SIZE.call(attempts)>=OPEN_BUYER_LIMIT) {
                // Retain recent buyers and their retry limits. A record past
                // the full window since its last attempt is also past its lease.
                for(const [key, record] of ENTRIES.call(attempts)) {
                    const lastAttempt=own(record,"at");
                    if(Number.isFinite(lastAttempt)&&now-lastAttempt>=OPEN_WINDOW_MS)
                        DELETE.call(attempts,key);
                }
                if(SIZE.call(attempts)>=OPEN_BUYER_LIMIT)return false;
            }
            if(previous!==null) {
                if(now-own(previous,"at")<OPEN_COOLDOWN_MS)return own(previous,"dispatched")===true;
                if(now-own(previous,"window")>=OPEN_WINDOW_MS)
                    SET.call(attempts,buyer,{at:now,window:now,count:1,dispatched:false});
                else {
                    if(own(previous,"count")>=OPEN_WINDOW_MAX)return false;
                    SET.call(attempts,buyer,{at:now,window:own(previous,"window"),
                        count:own(previous,"count")+1,dispatched:false});
                }
            } else SET.call(attempts,buyer,{at:now,window:now,count:1,dispatched:false});
            const record=GET.call(attempts,buyer);
            const requestId=now, controller=new AbortController();
            const timer=setTimeout(()=>controller.abort(),Math.min(OPEN_TIMEOUT_MS,cfg.expires_ms-now));
            fetch('/plateau/chat/list',{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store',
                signal:controller.signal,headers:{'Content-Type':'application/json'},
                body:JSON.stringify({client:'WEB',data:{cmd:'list',request_id:requestId,
                    list:{with:{role:'user',id:buyer},start_msg_id:null,start_index:0,size:OPEN_HISTORY_LIMIT},
                    notUpdateUnreplyTs:true}})})
            .then(response=>response&&response.status===200?response.json():null)
            .then(raw=> {
                try{clearTimeout(timer);}catch(_){}
                if(!object(raw)||raw.success!==true)return;
                const data=own(raw,"result");
                if(!object(data)||data.response!=="list"||data.result!=="ok"||
                    String(data.request_id)!==String(requestId))return;
                let rows=data.messages;
                // 方案1：HTTP 返回空时，用 ingress 缓存的原始历史（面板行新鲜时
                // 拉到），避免面板行消失后 fetch 空导致聚焦超时。
                if(!Array.isArray(rows)||rows.length<1){
                    try{
                        const cache=window.__duoduo_panel_cache__;
                        const cached=cache&&cache[buyer];
                        if(cached&&Array.isArray(cached.messages)&&cached.messages.length>=1&&
                            Date.now()-cached.at<PANEL_CACHE_TTL_MS)rows=cached.messages;
                    }catch(_){}
                }
                if(!Array.isArray(rows)||rows.length<1||rows.length>OPEN_HISTORY_LIMIT){
                    // 方案2：WS 兜底（best-effort）：官方 latest_user_conversation
                    // 触发 consumerOnMessage 写 chatList，读循环再验证。IMSDK 挂在
                    // Vuex state（#app.__vue__.$store.state.IMSDK），不在 window。
                    try{
                        const root=document.querySelector("#app");
                        const store=root&&root.__vue__&&root.__vue__.$store;
                        const imsdk=store&&store.state&&store.state.IMSDK;
                        if(imsdk&&typeof imsdk.sendCmdMsg==="function"){
                            imsdk.sendCmdMsg({cmd:"latest_user_conversation",request_id:requestId,uid:buyer});
                        }
                    }catch(_){}
                    return;
                }
                for(const row of rows)if(!decimalId(row&&row.msg_id))return;
                let tail=null,tailId=null,anchorRow=null;
                const historyIds=new Set();
                for(const row of rows) {
                    const mid=decimalId(row.msg_id);
                    if(anchor!==undefined) {
                        const inbound=pddBuyerEndpoint(row.from)&&pddShopEndpoint(row.to);
                        const outbound=pddShopEndpoint(row.from)&&pddBuyerEndpoint(row.to);
                        if(!(inbound||outbound)||historyIds.has(mid))return;
                        historyIds.add(mid);
                        if(mid===anchor)anchorRow=row;
                    }
                    if(!tailId||newerId(mid,tailId)){tail=row;tailId=mid;}
                }
                if(anchor!==undefined) {
                    if(!anchorRow||!pddBuyerEndpoint(anchorRow.from)||!pddShopEndpoint(anchorRow.to)||
                        (anchorRow.type!==0 && !(tailId===anchor && pddBuyerVideo(anchorRow)))||
                        typeof anchorRow.content!=="string"||!anchorRow.content.trim()||
                        !replyChannelOpen(anchorRow))return;
                    if(tailId!==anchor){
                        const newer=rows.filter(row=>newerId(decimalId(row.msg_id),anchor));
                        const entry=newer.find(row=>row!==tail);
                        if(!(newer.length===1&&linkedPddSourceCard(tail,anchor))&&
                            !(((newer.length===1&&(linkedFaqGuide(tail,anchor)||(shippingDelayNotice(tail)&&
                                pddShopEndpoint(tail.from)&&pddBuyerEndpoint(tail.to)&&decimalId(tail.pre_msg_id)===anchor)))||
                                ((newer.length===1||newer.length===2)&&linkedProductRecommendation(tail,entry,anchor)))&&anchorRow.template_name==null&&
                              anchorRow.is_aut===0&&(anchorRow.manual_reply===undefined||anchorRow.manual_reply===0)&&
                              !("context" in anchorRow)&&!("mall_context" in anchorRow)&&
                              ["is_system_hint","is_system_hint_mall","is_system_hint_user","system_hint","no_unreply_hint",
                               "no_reply_hint","is_system_message","is_system"].every(k=>!(k in anchorRow)||anchorRow[k]===0)))return;
                    }
                }
                const root=typeof document!=="undefined"&&document&&typeof document.querySelector==="function"?
                    document.querySelector("#app"):null;
                const store=root&&object(root.__vue__)&&root.__vue__.$store;
                if(!tail||!store||typeof store.commit!=="function"||typeof store.dispatch!=="function")return;
                if(controller.signal.aborted||!pddRoute()||!lease()||own(window,OPEN_SLOT)!==slot||
                    GET.call(attempts,buyer)!==record)return;
                const current=readSnapshot();
                if(!pddSelectionSafe(current)||current.identity.customer_id!==buyerBefore||
                    current.identity.conversation_id!==conversationBefore||
                    (unselected&&current.composer_empty!==false)||!pddRoute()||!lease())return;
                if(anchor!==undefined&&(!pddEmptyHistory(current)||own(window,OPEN_SLOT)!==slot||
                    GET.call(attempts,buyer)!==record))return;
                // The selected chat reader consumes the native cache oldest first.
                const messageList=anchor===undefined?rows:rows.slice().sort(
                    (a,b)=>newerId(decimalId(a.msg_id),decimalId(b.msg_id))?1:-1);
                const payload={userInfo:{uid:buyer},messageList,lastMessage:tail};
                store.commit("UPDATE_CHAT_LIST_ONE",payload);
                const returned=store.dispatch("changeCurrentUserInfo",payload);
                record.dispatched=true;
                try{Promise.prototype.then.call(returned,()=>{},()=>{});}catch(_){}
            })
            .catch(()=>{try{clearTimeout(timer);}catch(_){}});
            return true;
        } catch(_) {return false;}
    };
    try {
        if(!object(cfg)||!/^\w{32}$/.test(cfg.nonce)||!/^[0-9a-f]{32}$/.test(cfg.nonce))return result;
        // An attempted selection cannot be undone by route/permission changes.
        // Replays return its original uncertain outcome and never invoke again.
        const legacy=own(window,LEGACY_SLOT);
        if(legacy===undefined) {
            if(Object.getOwnPropertyDescriptor(window,LEGACY_SLOT))return fail("FOCUS_NONCE_UNVERIFIED");
        } else {
            if(own(legacy,"brand")!==LEGACY_BRAND)return fail("FOCUS_NONCE_UNVERIFIED");
            const records=own(legacy,"records");
            if(HAS.call(records,cfg.nonce)) {
                if(own(GET.call(records,cfg.nonce),"invoked")===true)
                    return {...result,status:"FOCUS_UNVERIFIED",invoked:true,reason:"FOCUS_ALREADY_INVOKED"};
                return fail("FOCUS_NONCE_UNVERIFIED");
            }
        }
        state=own(window,SLOT);
        if(state!==undefined) {
            if(own(state,"brand")!==BRAND)return fail("FOCUS_NONCE_UNVERIFIED");
            if(HAS.call(own(state,"records"),cfg.nonce))
                return {...result,status:"FOCUS_UNVERIFIED",invoked:true,reason:"FOCUS_ALREADY_INVOKED"};
        }
        if(cfg.enabled!==true)return fail("FOCUS_DISABLED");
        if(cfg.platform==="pinduoduo") {
            // Embedded merchant page: the reader reports the ACTIVE conversation.
            // If the target is already selected, confirm and record the nonce.
            // Otherwise click the target .chat-item-box (data-random prefix match)
            // to navigate into it; the follow-up read loop then verifies the
            // selection settled. Fail-closed: never click when the page is unsafe
            // (human draft, attachments, account issue, doc epoch drift).
            if(!pddRoute())return fail("FOCUS_ROUTE_UNVERIFIED");
            if(!lease())return fail("FOCUS_LEASE_EXPIRED");
            const before=readSnapshot();
            const onTarget=pddAccountOk(before)&&before.identity.customer_id===cfg.buyer_id&&
                before.identity.conversation_id===cfg.conversation_id;
            const anchor=cfg.pdd_reopen_anchor;
            if(anchor!==undefined) {
                const from=cfg.pdd_reopen_from;
                if(decimalId(anchor)!==anchor||!Array.isArray(from)||from.length!==2||
                    from[0]!==cfg.buyer_id||from[1]!==cfg.conversation_id||!pddEmptyHistory(before))
                    return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                return fail(openConversation(before,anchor)?"FOCUS_OPEN_DISPATCHED":"FOCUS_CURRENT_PAGE_UNVERIFIED");
            }
            if(!onTarget) {
                if(!pddSelectionSafe(before))return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                const reopenFrom=cfg.pdd_reopen_from;
                if(reopenFrom!==undefined) {
                    if(!Array.isArray(reopenFrom)||reopenFrom.length!==2||!reopenFrom.every(id)||
                        reopenFrom[0]!==before.identity.customer_id||reopenFrom[1]!==before.identity.conversation_id)
                        return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                    return fail(openConversation(before)?"FOCUS_OPEN_DISPATCHED":"FOCUS_CURRENT_PAGE_UNVERIFIED");
                }
                const matches=[];
                try {
                    if(typeof document!=="undefined"&&document&&typeof document.querySelectorAll==="function") {
                        const items=document.querySelectorAll(".chat-item-box");
                        const n=items&&typeof items.length==="number"?items.length:0;
                        for(let i=0;i<n;i++){
                            const node=items.item?items.item(i):items[i];
                            if(!node||!node.getAttribute)continue;
                            const dr=String(node.getAttribute("data-random")||"");
                            const parts=dr.split("-");
                            if(parts.length>=3&&parts[0]===cfg.conversation_id)matches.push(node);
                        }
                    }
                } catch(_){matches.length=0;}
                if(!matches.length) {
                    // The official unreply panel can list conversations the
                    // page never rendered into .chat-list. Fire the bounded
                    // official open action (fetch history -> official store
                    // mutation -> official switch) and let the follow-up
                    // read loop verify the selection settled within the
                    // original deadline. Still fail-closed: no selection is
                    // claimed and no message is sent.
                    return fail(openConversation(before)?"FOCUS_OPEN_DISPATCHED":"FOCUS_CURRENT_PAGE_UNVERIFIED");
                }
                // Prefer a row that is actually visible in the viewport. The same
                // conv appears once per tab (待回复/全部); a hidden row in an
                // inactive tab does not switch the active conversation.
                const visible=node=>{try{return node.isConnected!==false&&
                    node.getClientRects&&node.getClientRects().length>0;}catch(_){return false;}};
                let targetItem=null;
                for(let i=0;i<matches.length;i++)if(visible(matches[i])){targetItem=matches[i];break;}
                if(!targetItem)
                    return fail(openConversation(before)?"FOCUS_OPEN_DISPATCHED":"FOCUS_CURRENT_PAGE_UNVERIFIED");
                if(!route()||!lease())return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                if(!consumeSelection())return fail("FOCUS_NONCE_UNVERIFIED");
                try{if(typeof targetItem.scrollIntoView==="function")targetItem.scrollIntoView({block:"nearest"});}catch(_){}
                try{
                    // Element.click() fires a synthetic click; dispatch a full
                    // mouse sequence for pages that listen on mousedown/pointerup.
                    const opts={bubbles:true,cancelable:true,view:window};
                    targetItem.dispatchEvent(new MouseEvent("mousedown",opts));
                    targetItem.dispatchEvent(new MouseEvent("mouseup",opts));
                    targetItem.click();
                }catch(_){return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");}
            } else if(!consumeSelection()) {
                return fail("FOCUS_NONCE_UNVERIFIED");
            }
            result.status="FOCUS_INVOKED";result.invoked=true;result.reason="FOCUS_SNAPSHOT_REQUIRED";
            return result;
        }
        // 2026-11-19 快语/微信小店：会话选择分支（此前缺失，focus 请求恒
        // BLOCKED/FOCUS_UNVERIFIED → FOCUS_RECHECK_REJECTED）。结构与 pdd
        // 分支同源：目标已在当前会话则只登记 nonce；否则点击会话卡片
        // （微信店 li.session-item-container[data-room-id]，快语
        // SessionBaseCard avatar uid 匹配），后续 read loop 验证选择落定。
        // fail-closed：身份/附件/草稿/文档 epoch 任一未证实即拒绝选择。
        if(cfg.platform==="weixin_store"||cfg.platform==="kuaishou") {
            if(!route())return fail("FOCUS_ROUTE_UNVERIFIED");
            if(!lease())return fail("FOCUS_LEASE_EXPIRED");
            const before=readSnapshot();
            const accountOk=object(before)&&before.platform===cfg.platform&&
                before.adapter_verified===true&&before.account_identity_verified===true&&
                Array.isArray(before.account_diagnostics)&&before.account_diagnostics.length===0&&
                before.account_state&&before.account_state.login_expired===false&&
                before.account_state.network_error===false&&before.identity&&
                before.identity.shop_id===cfg.shop_id&&before.identity.operator_id===cfg.operator_id;
            const onTarget=accountOk&&before.identity.customer_id===cfg.buyer_id&&
                before.identity.conversation_id===cfg.conversation_id;
            if(!onTarget) {
                // 未选中会话的空工作区：customer/conversation 均为空且无
                // composer 可证空（微信店空聊天区 composer_empty=false）。
                // 这是"无 composer"，不是人工草稿，不阻断选择目标会话。
                const unselected=before.identity&&
                    !id(before.identity.customer_id)&&!id(before.identity.conversation_id);
                const composerSafe=before.composer_empty===true||unselected===true;
                const safe=accountOk&&before.render_pending===false&&composerSafe&&
                    before.attachments_present===false&&before.baseline&&
                    before.baseline.document_epoch===cfg.document_epoch;
                if(!safe)return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                const matches=[];
                try {
                    if(typeof document!=="undefined"&&document&&typeof document.querySelectorAll==="function") {
                        if(cfg.platform==="weixin_store") {
                            const items=document.querySelectorAll("li.session-item-container");
                            const n=items&&typeof items.length==="number"?items.length:0;
                            for(let i=0;i<n;i++){
                                const node=items.item?items.item(i):items[i];
                                if(!node||!node.getAttribute)continue;
                                if(String(node.getAttribute("data-room-id")||"").trim()===cfg.conversation_id)
                                    matches.push(node);
                            }
                        } else {
                            const cards=document.querySelectorAll("[class*=SessionBaseCard][class*=Static]");
                            const n=cards&&typeof cards.length==="number"?cards.length:0;
                            // 2026-11-22 快语改版：会话卡头像 img src 从明文
                            // "<uid>_N_h" 变成 "B"+base64("<date>_<uid>_<seq>_hd<..>_<..>")
                            // （实测解码 "MjAyNTAy...OTU4MF8xX2hkNzI2Xzg4MA==" ->
                            // "20250210032441_4618219580_1_hd726_880"）。明文匹配与
                            // btoa(uid) 子串匹配都失效（base64 是整段编码，逐段不
                            // 可拆）。改为取文件名 base64 段、去 B 前缀、atob 解码后
                            // 匹配明文 uid；兼容旧明文格式。
                            const matchBuyer = (node) => {
                                const img = node.querySelector("img");
                                if (!img) return false;
                                const src = String(img.getAttribute("src") || img.src || "");
                                if (src.indexOf("/" + cfg.buyer_id + "_") >= 0) return true;
                                try {
                                    const seg = src.split("/").pop();
                                    const b64 = seg.split("_s.")[0];
                                    const raw = (b64.charAt(0) === "B") ? b64.slice(1) : b64;
                                    if (typeof atob === "function" && raw) {
                                        const decoded = atob(raw);
                                        if (decoded.indexOf(cfg.buyer_id) >= 0) return true;
                                    }
                                } catch (_) {}
                                return false;
                            };
                            for(let i=0;i<n;i++){
                                const node=cards.item?cards.item(i):cards[i];
                                if(!node||!node.querySelector)continue;
                                if(matchBuyer(node))matches.push(node);
                            }
                        }
                    }
                } catch(_){matches.length=0;}
                if(!matches.length)return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                const visible=node=>{try{return node.isConnected!==false&&
                    node.getClientRects&&node.getClientRects().length>0;}catch(_){return false;}};
                let targetItem=null;
                for(let i=0;i<matches.length;i++)if(visible(matches[i])){targetItem=matches[i];break;}
                if(!targetItem)targetItem=matches[0];
                if(!route()||!lease())return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                if(!consumeSelection())return fail("FOCUS_NONCE_UNVERIFIED");
                try{if(typeof targetItem.scrollIntoView==="function")targetItem.scrollIntoView({block:"nearest"});}catch(_){}
                try{
                    const opts={bubbles:true,cancelable:true,view:window};
                    targetItem.dispatchEvent(new MouseEvent("mousedown",opts));
                    targetItem.dispatchEvent(new MouseEvent("mouseup",opts));
                    targetItem.click();
                }catch(_){return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");}
            } else if(!consumeSelection()) {
                return fail("FOCUS_NONCE_UNVERIFIED");
            }
            result.status="FOCUS_INVOKED";result.invoked=true;result.reason="FOCUS_SNAPSHOT_REQUIRED";
            return result;
        }
        if(cfg.platform!=="douyin"||![cfg.shop_id,cfg.operator_id,cfg.buyer_id,cfg.conversation_id].every(id)||
            typeof cfg.document_epoch!=="string"||!cfg.document_epoch||typeof readSnapshot!=="function")return result;
        if(!route())return fail("FOCUS_ROUTE_UNVERIFIED");
        if(!lease())return fail("FOCUS_LEASE_EXPIRED");
        const empty=emptyProof();
        const before=readSnapshot();
        const selected=snapshotOK(before);
        if(!selected){
            // Diagnostic-only split of the previous single
            // FOCUS_CURRENT_PAGE_UNVERIFIED: still fail-closed on every path,
            // but report which sub-check failed so a live run can tell a
            // stale composer/attachment state apart from an emptyProof DOM
            // drift (workspace container / empty placeholder / composer anchor).
            if(!empty)return fail("FOCUS_EMPTY_PROOF_UNVERIFIED");
            if(!emptySnapshotOK(before))return fail("FOCUS_EMPTY_SNAPSHOT_MISMATCH");
            if(!empty())return fail("FOCUS_EMPTY_LIVE_MISMATCH");
        }
        const root=path(window,["__monaGlobalStore","data","initContextData","Store","instance"]);
        const info=field(root,"conversationsInfo"), buyerMap=field(root,"buyerMap");
        if(field(info,"isInitPulling")!==false||field(info,"isPullingConversations")!==false)
            return fail("FOCUS_CACHE_NOT_READY");
        const mapField=field(info,"conversationMap"), map=nativeMap(mapField);
        if(!HAS.call(map,cfg.conversation_id))return fail("FOCUS_TARGET_UNVERIFIED");
        const entry=GET.call(map,cfg.conversation_id), model=path(entry,["value_","storedValue"]);
        const lazy=model===undefined?currentChildren(entry):null;
        const targetField=key=>lazy?lazy.identifiers[key]:field(model,key);
        const action=own(buyerMap,"setCurrentTalkingBuyer");
        const mapping=()=>targetField("id")===cfg.conversation_id&&targetField("buyerId")===cfg.buyer_id&&
            targetField("serviceEntityId")===cfg.shop_id;
        if(!mapping()||typeof action!=="function")return fail("FOCUS_TARGET_UNVERIFIED");
        const stable=()=> {
            const currentRoot=path(window,["__monaGlobalStore","data","initContextData","Store","instance"]);
            return currentRoot===root&&field(root,"conversationsInfo")===info&&field(root,"buyerMap")===buyerMap&&
                field(info,"conversationMap")===mapField&&nativeMap(mapField)===map&&
                GET.call(map,cfg.conversation_id)===entry&&path(entry,["value_","storedValue"])===model&&
                (!lazy||lazy.stable())&&own(buyerMap,"setCurrentTalkingBuyer")===action&&mapping()&&
                field(info,"isInitPulling")===false&&field(info,"isPullingConversations")===false;
        };
        if(!selected&&!empty())return fail("FOCUS_PRECOMMIT_CHANGED");
        const latest=readSnapshot();
        const pageStable=selected?snapshotOK(latest)&&latest.identity.customer_id===before.identity.customer_id&&
            latest.identity.conversation_id===before.identity.conversation_id:emptySnapshotOK(latest)&&empty();
        if(!pageStable||!stable()||!route()||!lease())
            return fail("FOCUS_PRECOMMIT_CHANGED");
        // Consume immediately before invocation. Exceptions/unknown returns do
        // not permit another selection attempt or authorize any message send.
        if(!consumeSelection())return fail("FOCUS_NONCE_UNVERIFIED");
        result.status="FOCUS_UNVERIFIED";result.invoked=true;result.reason="FOCUS_ACTION_UNKNOWN";
        try {
            const returned=APPLY(action,buyerMap,[cfg.buyer_id,cfg.shop_id,undefined]);
            // Avoid unhandled native Promise rejections without consulting an
            // application then getter or treating a returned value as proof.
            try{Promise.prototype.then.call(returned,()=>{},()=>{});}catch(_){}
            result.status="FOCUS_INVOKED";result.reason="FOCUS_SNAPSHOT_REQUIRED";
        } catch(_) {}
        return result;
    } catch(_) {return result.invoked?result:fail("FOCUS_READ_FAILED");}
})
