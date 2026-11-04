/* Explicit, single-use native conversation selection. Never sends a message. */
(function (cfg, readSnapshot) {
    "use strict";
    const result = {schema_version:1, status:"BLOCKED", invoked:false, can_send:false, reason:"FOCUS_UNVERIFIED"};
    const SLOT="__duoduo_owned_focus_v1__", BRAND="duoduo-owned-focus-v1";
    const GET=Map.prototype.get, HAS=Map.prototype.has, SET=Map.prototype.set;
    const SIZE=Object.getOwnPropertyDescriptor(Map.prototype,"size").get;
    const APPLY=Reflect.apply;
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
        location.hostname==="mms.pinduoduo.com"&&location.pathname.replace(/\/$/,"")==="/chat-merchant/index.html");
    const snapshotOK=s=>object(s)&&s.schema_version===1&&s.platform===cfg.platform&&s.adapter_verified===true&&
        s.account_identity_verified===true&&Array.isArray(s.account_diagnostics)&&s.account_diagnostics.length===0&&
        s.account_state&&s.account_state.login_expired===false&&s.account_state.network_error===false&&
        Array.isArray(s.diagnostics)&&s.diagnostics.length===0&&s.identity&&
        s.identity.shop_id===cfg.shop_id&&s.identity.operator_id===cfg.operator_id&&
        id(s.identity.customer_id)&&id(s.identity.conversation_id)&&
        s.baseline&&s.baseline.document_epoch===cfg.document_epoch&&
        s.render_pending===false&&s.composer_empty===true&&s.attachments_present===false;
    const lease=()=>Number.isFinite(cfg.issued_ms)&&Number.isFinite(cfg.expires_ms)&&
        cfg.expires_ms>cfg.issued_ms&&cfg.expires_ms-cfg.issued_ms<=5000&&
        Date.now()>=cfg.issued_ms&&Date.now()<cfg.expires_ms;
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
    try {
        if(!object(cfg)||!/^\w{32}$/.test(cfg.nonce)||!/^[0-9a-f]{32}$/.test(cfg.nonce))return result;
        // An attempted selection cannot be undone by route/permission changes.
        // Replays return its original uncertain outcome and never invoke again.
        let state=own(window,SLOT);
        if(state!==undefined) {
            if(own(state,"brand")!==BRAND)return fail("FOCUS_NONCE_UNVERIFIED");
            const records=own(state,"records");
            if(HAS.call(records,cfg.nonce)) {
                const previous=GET.call(records,cfg.nonce);
                if(own(previous,"invoked")===true)return {...result,status:"FOCUS_UNVERIFIED",invoked:true,reason:"FOCUS_ALREADY_INVOKED"};
                return fail("FOCUS_NONCE_UNVERIFIED");
            }
        }
        if(cfg.enabled!==true)return fail("FOCUS_DISABLED");
        if(cfg.platform==="pinduoduo") {
            // Embedded merchant page: the reader reports the ACTIVE conversation.
            // If the target is already selected, confirm and record the nonce.
            // Otherwise click the target .chat-item-box (data-random prefix match)
            // to navigate into it; the follow-up read loop then verifies the
            // selection settled. Fail-closed: never click when the page is unsafe
            // (human draft, attachments, account issue, doc epoch drift) or when
            // no matching row exists in the list.
            if(!route())return fail("FOCUS_ROUTE_UNVERIFIED");
            if(!lease())return fail("FOCUS_LEASE_EXPIRED");
            const before=readSnapshot();
            const accountOk=object(before)&&before.platform==="pinduoduo"&&
                before.adapter_verified===true&&before.account_identity_verified===true&&
                Array.isArray(before.account_diagnostics)&&before.account_diagnostics.length===0&&
                before.account_state&&before.account_state.login_expired===false&&
                before.account_state.network_error===false&&before.identity&&
                before.identity.shop_id===cfg.shop_id&&before.identity.operator_id===cfg.operator_id;
            const onTarget=accountOk&&before.identity.customer_id===cfg.buyer_id&&
                before.identity.conversation_id===cfg.conversation_id;
            if(!onTarget) {
                // An unselected workspace has no composer at all, so the reader
                // cannot prove it empty: it reports composer_empty=false together
                // with SELECTED_CONVERSATION_UNVERIFIED and COMPOSER_UNAVAILABLE.
                // That is an absent composer, not a human draft, and the draft
                // guard must not block selecting the target conversation. A real
                // draft still has a selected conversation and no COMPOSER_UNAVAILABLE.
                const unselectedComposer=before.identity&&
                    !id(before.identity.customer_id)&&!id(before.identity.conversation_id)&&
                    before.composer_empty===false&&Array.isArray(before.diagnostics)&&
                    before.diagnostics.indexOf("SELECTED_CONVERSATION_UNVERIFIED")>=0&&
                    before.diagnostics.indexOf("COMPOSER_UNAVAILABLE")>=0;
                const composerSafe=before.composer_empty===true||unselectedComposer===true;
                const safe=accountOk&&before.render_pending===false&&composerSafe&&
                    before.attachments_present===false&&before.baseline&&
                    before.baseline.document_epoch===cfg.document_epoch;
                if(!safe)return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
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
                if(!matches.length)return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                // Prefer a row that is actually visible in the viewport. The same
                // conv appears once per tab (待回复/全部); a hidden row in an
                // inactive tab does not switch the active conversation.
                const visible=node=>{try{return node.isConnected!==false&&
                    node.getClientRects&&node.getClientRects().length>0;}catch(_){return false;}};
                let targetItem=null;
                for(let i=0;i<matches.length;i++)if(visible(matches[i])){targetItem=matches[i];break;}
                if(!targetItem)targetItem=matches[0];
                if(!route()||!lease())return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");
                try{if(typeof targetItem.scrollIntoView==="function")targetItem.scrollIntoView({block:"nearest"});}catch(_){}
                try{
                    // Element.click() fires a synthetic click; dispatch a full
                    // mouse sequence for pages that listen on mousedown/pointerup.
                    const opts={bubbles:true,cancelable:true,view:window};
                    targetItem.dispatchEvent(new MouseEvent("mousedown",opts));
                    targetItem.dispatchEvent(new MouseEvent("mouseup",opts));
                    targetItem.click();
                }catch(_){return fail("FOCUS_CURRENT_PAGE_UNVERIFIED");}
            }
            if(state===undefined) {
                if(Object.getOwnPropertyDescriptor(window,SLOT))return fail("FOCUS_NONCE_UNVERIFIED");
                state={brand:BRAND,records:new Map()};
                Object.defineProperty(window,SLOT,{value:state,enumerable:false,configurable:true,writable:false});
            }
            const records=own(state,"records");
            if(own(window,SLOT)!==state||own(state,"brand")!==BRAND||SIZE.call(records)>=2048||HAS.call(records,cfg.nonce))
                return fail("FOCUS_NONCE_UNVERIFIED");
            SET.call(records,cfg.nonce,{invoked:true});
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
        if(state===undefined) {
            // Only our own bounded nonce table is written outside the action.
            if(Object.getOwnPropertyDescriptor(window,SLOT))return fail("FOCUS_NONCE_UNVERIFIED");
            state={brand:BRAND,records:new Map()};
            Object.defineProperty(window,SLOT,{value:state,enumerable:false,configurable:true,writable:false});
        }
        const records=own(state,"records");
        if(own(window,SLOT)!==state||own(state,"brand")!==BRAND||SIZE.call(records)>=2048||HAS.call(records,cfg.nonce))
            return fail("FOCUS_NONCE_UNVERIFIED");
        // Consume immediately before invocation. Exceptions/unknown returns do
        // not permit another selection attempt or authorize any message send.
        SET.call(records,cfg.nonce,{invoked:true});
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
