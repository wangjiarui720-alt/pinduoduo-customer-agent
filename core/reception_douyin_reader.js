function (cfg, mode) {
    "use strict";
    const profile = cfg.profile;
    const readOnly=profile.read_only===true;
    const result = {schema_version: 1, platform: cfg.platform, adapter_verified: true, read_only: readOnly,
        identity: {shop_id:"",operator_id:"",customer_id:"",conversation_id:""}, identity_sources: {},
        messages: [], latest_inbound: null, latest_message: null, baseline: {}, at_latest:false,
        composer_empty:false, send_enabled:false, replyable:false,render_pending:false,
        position_proof:{scroller_count:0,scroll_height:null,client_height:null,scroll_top:null,gap_to_bottom:null,
            rendered_tail_matches_model:false,rendered_message_count:0,model_count:0,
            last_model_server_id_present:false,rendered_tail_kind:"none"},
        account_identity_verified:false,account_diagnostics:[],account_state:{login_expired:null,network_error:null},
        diagnostics:readOnly?["READ_ONLY_NATIVE_ADAPTER"]:[],eligibility_diagnostics:[]};
    if (!["snapshot","account_identity"].includes(mode) || cfg.platform !== "douyin" || location.protocol !== "https:" ||
        location.hostname !== "im.jinritemai.com" || (location.port && location.port !== "443") ||
        location.pathname.replace(/\/$/, "") !== "/pc_seller_v2/main/workspace") {
        result.diagnostics.push("PAGE_ROUTE_MISMATCH");result.account_diagnostics.push("ACCOUNT_PAGE_ROUTE_MISMATCH");return result;
    }
    const own = (object,key) => {
        if (!object || (typeof object !== "object" && typeof object !== "function")) return undefined;
        const descriptor=Object.getOwnPropertyDescriptor(object,key);
        return descriptor && Object.prototype.hasOwnProperty.call(descriptor,"value") ? descriptor.value : undefined;
    };
    const identifier = value => typeof value === "string" && value.trim() && value.length <= 256 &&
        !/^(0|null|undefined|unknown)$/i.test(value) && !/[\x00-\x1f]/.test(value) ? value : "";
    const visible = node => node && node.getClientRects().length > 0 && getComputedStyle(node).display !== "none" &&
        getComputedStyle(node).visibility !== "hidden";
    const fibers = node => {
        const keys=Object.getOwnPropertyNames(node).filter(key=>/^__reactFiber\$|^__reactInternalInstance\$/.test(key));
        return keys.length===1 ? own(node,keys[0]) : undefined;
    };
    const mobxInternalValue = (model,field) => {
        // 规格（2026-11-23）：MST 标量必须走 MobX 管理器内部链
        // $mobx.values_[field].value_.storedValue 直读，**绝不触发页面 getter**
        // （getter 可能返回过期/占位值，且原生读取必须无副作用）。
        // 仅当无 MobX 内部结构时才回退直接属性访问。
        if (!model || typeof model!=="object") return undefined;
        try {
            for (const symbol of Object.getOwnPropertySymbols(model)) {
                const admin = own(model,symbol);
                if (!admin || typeof admin!=="object") continue;
                const values = own(admin,"values_");
                if (!values) continue;
                // MobX 6 的 values_ 是 Map<string,ObservableValue>（老版本为普通对象）
                const node = values instanceof Map
                    ? Map.prototype.get.call(values,field) : own(values,field);
                if (!node || typeof node!=="object") continue;
                const inner = own(node,"value_");
                if (inner && typeof inner==="object") {
                    const stored = own(inner,"storedValue");
                    if (stored!==undefined) return stored;
                }
                const raw = own(node,"value");
                if (raw!==undefined) return raw;
            }
        } catch(_) {}
        return undefined;
    };
    const currentValue = (model,field) => {
        // 2026-11-23 回归规格：优先 MobX 内部链（无 getter 触发）。
        // 有 MobX 管理器的模型：缺失字段如实返回 undefined——直接属性访问
        // 一律不采信（getter 可能是毒药/过期值，初始快照可能过期）。
        // 无管理器的模型（飞鸽 MobX5 直接属性 getter 页面）：回退直接访问。
        if (!model || typeof model!=="object") return undefined;
        const internal = mobxInternalValue(model,field);
        if (internal!==undefined) return internal;
        try {
            if (Object.getOwnPropertySymbols(model).length) return undefined;
            return model[field];
        } catch(_) { return undefined; }
    };
    const source = (selector,ancestor,path,field) => ({kind:"react_mobx_mst",selector,ancestor,path,
        mobx_field:field,evidence:profile.evidence});
    const info=code=>{if(profile.schema_diagnostics===true)result.diagnostics.push(code);};
    const schemaKey=key=>/^[A-Za-z_$][A-Za-z_$0-9]{0,63}$/.test(key)&&!/\d{5,}|[0-9a-fA-F]{24,}/.test(key)?key:"<key>";
    const shape=(value,depth=1)=> {
        if(value===null)return"null";
        if(typeof value==="string")return"string(length="+value.length+")";
        if(typeof value!=="object")return typeof value;
        if(Array.isArray(value))return"array(length="+value.length+")";
        if(value instanceof Map)return"map{"+Array.from(Map.prototype.entries.call(value)).slice(0,25).map(([key,item])=>
            (typeof key==="string"?schemaKey(key):"<non-string-key>")+":"+(depth>0?shape(item,depth-1):typeof item)).join(",")+"}";
        return"object{"+Object.getOwnPropertyNames(value).filter(key=>!/token|cookie|secret|password|credential/i.test(key)).slice(0,45).map(key=>{
            const descriptor=Object.getOwnPropertyDescriptor(value,key);
            return schemaKey(key)+":"+(descriptor&&"value"in descriptor?
                depth>0?shape(descriptor.value,depth-1):typeof descriptor.value:"accessor-not-read");
        }).join(",")+"}";
    };
    try {
        if(profile.schema_diagnostics===true) {
            const context=own(own(own(window,"__monaGlobalStore"),"data"),"initContextData");
            info("LOGGED_CONTEXT_STORE:"+shape(own(context,"Store"),3));
            info("LOGGED_CONTEXT_DI:"+shape(own(context,"DI"),2));
            const self=currentValue(own(own(context,"Store"),"instance"),"selfInfo");
            info("CURRENT_SELF_INFO_MODEL:"+shape(self,0));
            if(self&&typeof self==="object")for(const field of Object.getOwnPropertyNames(self).slice(0,60)) {
                if(/token|cookie|secret|password|credential/i.test(field))continue;
                const value=currentValue(self,field);
                if(value!==undefined)info("CURRENT_SELF_INFO_FIELD:"+schemaKey(field)+":"+shape(value,1));
            }
        }
        // Account identity is independent of the selected customer, scroll
        // position, editor or send controls. Read current root state first.
        const context=own(own(own(window,"__monaGlobalStore"),"data"),"initContextData");
        const instance=own(own(context,"Store"),"instance");
        const self=currentValue(instance,"selfInfo");
        const operatorId=identifier(currentValue(self,"id"));
        if(operatorId) {
            result.identity.operator_id=operatorId;
            result.identity_sources.operator_id={kind:"window_mobx_mst",global_key:"__monaGlobalStore",
                path:["data","initContextData","Store","instance"],mobx_fields:["selfInfo","id"],evidence:profile.evidence};
        } else {result.diagnostics.push("CURRENT_OPERATOR_UNVERIFIED");result.account_diagnostics.push("CURRENT_OPERATOR_UNVERIFIED");}
        const loginExpired=currentValue(self,"loginExpired"),networkError=currentValue(self,"networkError");
        result.account_state.login_expired=typeof loginExpired==="boolean"?loginExpired:null;
        result.account_state.network_error=typeof networkError==="boolean"?networkError:null;
        info("CURRENT_SELF_LOGIN_EXPIRED:"+typeof loginExpired+":"+(typeof loginExpired==="boolean"?loginExpired:"unverified"));
        info("CURRENT_SELF_NETWORK_ERROR:"+typeof networkError+":"+(typeof networkError==="boolean"?networkError:"unverified"));
        if(loginExpired!==false)result.account_diagnostics.push(loginExpired===true?"ACCOUNT_LOGIN_EXPIRED":"ACCOUNT_LOGIN_STATE_UNVERIFIED");
        if(networkError!==false)result.account_diagnostics.push(networkError===true?"ACCOUNT_NETWORK_ERROR":"ACCOUNT_NETWORK_STATE_UNVERIFIED");
        if(profile.schema_diagnostics===true) {
            for(const key of Object.getOwnPropertyNames(window).filter(key=>/store|initial.?state|redux|zustand|pinia|^__.*state/i.test(key)).slice(0,30)) {
                if(/token|cookie|password|secret/i.test(key))continue;
                if(typeof own(window,key)==="object")info("LOGIN_ROOT:"+schemaKey(key)+":"+shape(own(window,key),2));
            }
        }
        // Mona's telemetry shopId can be a short placeholder or a different
        // namespace. Only the current official MST shop model identifies this
        // account; an absent current value must never fall back to telemetry.
        const shop=currentValue(instance,"shopInfo");
        const shopId=identifier(currentValue(shop,"id"));
        if(shopId) {
            result.identity.shop_id=shopId;
            result.identity_sources.shop_id={kind:"window_mobx_mst",global_key:"__monaGlobalStore",
                path:["data","initContextData","Store","instance"],mobx_fields:["shopInfo","id"],evidence:profile.evidence};
        } else {result.diagnostics.push("CURRENT_SHOP_ID_UNVERIFIED");result.account_diagnostics.push("CURRENT_SHOP_ID_UNVERIFIED");}
        result.account_identity_verified=!!(shopId&&operatorId&&result.account_diagnostics.length===0);
        info("CURRENT_ACCOUNT_IDENTITY_VERIFIED:"+result.account_identity_verified);
        if(result.account_diagnostics.length)result.diagnostics.push("ACCOUNT_IDENTITY_UNVERIFIED");
        result.shop_id=result.identity.shop_id;result.operator_id=result.identity.operator_id;
        if(mode==="account_identity")return result;
        const lists=Array.from(document.querySelectorAll(".messageList")).filter(visible);
        if(lists.length!==1){result.diagnostics.push("NATIVE_MESSAGE_LIST_UNAVAILABLE");return result;}
        const list=lists[0];
/* Inserted locally before reading list.data. Returns only local references. */
        const committedPaths = (() => {
            const max={dom:1001,ancestor:128,nodes:40000,depth:256,operations:400000,keys:256};
            let operations=0;
            const fail=code=>{throw code;};
            const read=(object,key)=>{
                if(++operations>max.operations)fail("NATIVE_FIBER_CURRENT_BUDGET_EXHAUSTED");
                return own(object,key);
            };
            const isObject=value=>value!==null&&(typeof value==="object"||typeof value==="function");
            const attached=node=>{
                const keys=Object.getOwnPropertyNames(node);
                if(keys.length>max.keys)fail("NATIVE_FIBER_CURRENT_BUDGET_EXHAUSTED");
                const names=keys.filter(key=>/^__reactFiber\$|^__reactInternalInstance\$/.test(key));
                return names.length===1?read(node,names[0]):undefined;
            };
            const bubbles=Array.from(list.querySelectorAll(".leaveMessage")).filter(visible);
            if(bubbles.length+1>max.dom)fail("NATIVE_FIBER_CURRENT_BUDGET_EXHAUSTED");
            const targets=[list,...bubbles],pairs=new Map(),roots=new Map();
            for(const node of targets){
                const first=attached(node),second=read(first,"alternate");pairs.set(node,[first,second]);
                for(const initial of [first,second]){
                    let fiber=initial;const seen=new Set();
                    for(let depth=0;isObject(fiber)&&depth<max.ancestor;depth++){
                        if(seen.has(fiber))break;seen.add(fiber);
                        const parent=read(fiber,"return");
                        if(parent==null){
                            if(read(fiber,"tag")!==3)break;
                            const state=read(fiber,"stateNode"),current=read(state,"current");
                            if(isObject(state)&&isObject(current)&&read(current,"tag")===3&&
                                read(current,"stateNode")===state)roots.set(state,current);
                            break;
                        }
                        fiber=parent;
                    }
                }
            }
            if(roots.size!==1)fail("NATIVE_FIBER_CURRENT_UNVERIFIED");
            const [rootState,root]=Array.from(roots.entries())[0],parent=new Map(),members=new Set();
            const stack=[{fiber:root,parent:null,depth:0}];
            while(stack.length){
                const entry=stack.pop(),fiber=entry.fiber;if(!isObject(fiber))continue;
                if(entry.depth>max.depth||members.size>=max.nodes)fail("NATIVE_FIBER_CURRENT_BUDGET_EXHAUSTED");
                if(members.has(fiber))fail("NATIVE_FIBER_CURRENT_UNVERIFIED");
                members.add(fiber);parent.set(fiber,entry.parent);
                const sibling=read(fiber,"sibling"),child=read(fiber,"child");
                if(isObject(sibling))stack.push({fiber:sibling,parent:entry.parent,depth:entry.depth});
                if(isObject(child))stack.push({fiber:child,parent:fiber,depth:entry.depth+1});
            }
            const stable=()=>read(rootState,"current")===root;
            if(!stable())fail("NATIVE_FIBER_CURRENT_CHANGED");
            const hosts=new Map();
            for(const node of targets){
                const matches=pairs.get(node).filter(fiber=>isObject(fiber)&&members.has(fiber)&&read(fiber,"stateNode")===node);
                if(matches.length!==1)fail("NATIVE_FIBER_CURRENT_UNVERIFIED");
                hosts.set(node,matches[0]);
            }
            return {bubbles,parent,host:node=>hosts.get(node),stable};
        })();
        const listProps=own(committedPaths.parent.get(committedPaths.host(list)),"memoizedProps");
        const rawData=own(listProps,"data");
        let data;
        if(Array.isArray(rawData)){
            const length=own(rawData,"length");
            if(Number.isInteger(length)&&length>=0&&length<=1000){
                const copy=[];let valid=true;
                for(let i=0;i<length;i++){
                    const descriptor=Object.getOwnPropertyDescriptor(rawData,String(i));
                    if(!descriptor||!Object.prototype.hasOwnProperty.call(descriptor,"value")){valid=false;break;}
                    copy.push(descriptor.value);
                }
                if(valid)data=copy;
            }
        }
        if(!Array.isArray(data)||data.length>1000){result.diagnostics.push("NATIVE_MESSAGE_MODELS_UNAVAILABLE");return result;}
        info("NATIVE_DATA_COUNT:"+data.length);
        if(profile.schema_diagnostics===true&&data.length) {
            const model=data[data.length-1],symbols=Object.getOwnPropertySymbols(model).filter(symbol=>/mobx/i.test(String(symbol)));
            const values=symbols.length===1?own(own(model,symbols[0]),"values_"):null;
            let current=values instanceof Map?own(Map.prototype.get.call(values,"id"),"value_"):null;
            for(let depth=0;current&&depth<9;depth++,current=own(current,"_parent")) {
                const stored=own(current,"storedValue");
                info("MST_PARENT_"+depth+"_STORED:"+shape(stored,0));
                if(stored&&typeof stored==="object") {
                    const keys=Object.getOwnPropertySymbols(stored).filter(symbol=>/mobx/i.test(String(symbol)));
                    if(keys.length===1)info("MST_PARENT_"+depth+"_VALUES:"+shape(own(own(stored,keys[0]),"values_"),2));
                }
            }
        }
        const conversationIds=new Set(data.map(model=>identifier(currentValue(model,"conversationId"))).filter(Boolean));
        if(conversationIds.size===1) {
            result.identity.conversation_id=Array.from(conversationIds)[0];
            const index=data.findIndex(model=>currentValue(model,"conversationId")===result.identity.conversation_id);
            result.identity_sources.conversation_id=source(".messageList",1,["memoizedProps","data",index],"conversationId");
        } else result.diagnostics.push("SELECTED_CONVERSATION_ID_AMBIGUOUS");
        const seen=new Set(),customerIds=new Set(),renderedIndices=[];
        for(const node of committedPaths.bubbles) {
            const inbound=node.classList.contains("messageNotMe"),outbound=node.classList.contains("messageIsMe");
            if(inbound===outbound){result.diagnostics.push("NATIVE_MESSAGE_DIRECTION_UNVERIFIED");continue;}
            let fiber=committedPaths.host(node),model,ancestor=0;
            for(;fiber&&ancestor<=6;ancestor++,fiber=committedPaths.parent.get(fiber)) {
                const possible=own(own(fiber,"memoizedProps"),"message");
                if(possible&&typeof possible==="object"){model=possible;break;}
            }
            if(!model){result.diagnostics.push("RENDERED_MESSAGE_MODEL_MISMATCH");continue;}
            if(!data.includes(model)) {
                // React can commit a new bubble before list.data advances.
                // Never trust that node's identity/message yet, but preserve
                // the complete older models for observation baselines.
                result.render_pending=true;
                if(!result.eligibility_diagnostics.includes("NATIVE_RENDER_PENDING"))
                    result.eligibility_diagnostics.push("NATIVE_RENDER_PENDING");
                continue;
            }
            renderedIndices.push(data.indexOf(model));
            const messageId=identifier(currentValue(model,"serverId"));
            const conversationId=identifier(currentValue(model,"conversationId"));
            if(!messageId||seen.has(messageId)||conversationId!==result.identity.conversation_id) {
                result.diagnostics.push("NATIVE_MESSAGE_ID_OR_CONTEXT_UNVERIFIED");continue;
            }
            seen.add(messageId);
            const sender=identifier(currentValue(model,"sender"));
            if(inbound&&sender)customerIds.add(sender);
            const content=currentValue(model,"content");
            // 2026-11-14 买家商品卡语义提取：content 只有平台占位
            // 「【卡片消息】」，结构化信息在 ext.card_header JSON。解析出商
            // 品摘要后作为普通文本导出（kind='text'），AI 按摘要作答；解析
            // 失败或无商品标识时保持占位文本，走 unverified 不回复。
            let text=typeof content==="string"?content:"";
            let cardExtracted=false;
            if(text==='【卡片消息】'){
                const ext=currentValue(model,"ext");
                const raw=ext&&typeof ext==="object"?own(ext,"card_header"):"";
                if(typeof raw==="string"&&raw.length&&raw.length<=4096){
                    let header;try{header=JSON.parse(raw);}catch(_){header=null;}
                    if(header&&typeof header==="object"&&!Array.isArray(header)
                       &&/goods_?id|goodsname|goods_name|商品id|productid/i.test(raw)){
                        const parts=[];
                        for(const key of ["goodsName","goods_name","title","productName","product_name","content","desc","description"]){
                            const value=header[key];
                            if(typeof value==="string"&&value.trim()&&value.length<=120&&!parts.includes(value.trim()))
                                parts.push(value.trim());
                            if(parts.length>=3)break;
                        }
                        for(const key of ["goodsId","goods_id","productId","product_id"]){
                            const value=header[key];
                            if((typeof value==="string"||typeof value==="number")&&String(value).trim()){
                                parts.push("商品ID："+String(value).trim());break;
                            }
                        }
                        if(parts.length){text="买家发来卡片："+parts.join("；");cardExtracted=true;}
                    }
                }
            }
            const nativeText=String(node.textContent||"").trim();
            result.messages.push({message_id:messageId,id_kind:"platform",direction:inbound?"inbound":"outbound",
                conversation_id:conversationId,text,kind:text&&(nativeText===text.trim()||cardExtracted)?"text":"unverified",
                id_source:source(".leaveMessage",ancestor,["memoizedProps","message"],"serverId"),
                direction_source:{kind:"native_class",selector:inbound?".messageNotMe":".messageIsMe",evidence:profile.evidence}});
        }
        if(customerIds.size===1) {
            result.identity.customer_id=Array.from(customerIds)[0];
            // Exact source is the inbound native bubble's model, never nickname.
            result.identity_sources.customer_id=source(".leaveMessage.messageNotMe",4,["memoizedProps","message"],"sender");
        } else result.diagnostics.push("CURRENT_CUSTOMER_ID_AMBIGUOUS");
        result.latest_message=result.messages.length?result.messages[result.messages.length-1]:null;
        result.latest_inbound=[...result.messages].reverse().find(message=>message.direction==="inbound")||null;
        if(typeof profile.test_marker==="string") {
            result.diagnostics.push("LATEST_INBOUND_MATCHES_TEST:"+!!(result.latest_inbound&&result.latest_inbound.text===profile.test_marker));
            result.diagnostics.push("CURRENT_MODEL_TEST_MATCH_COUNT:"+data.filter(model=>currentValue(model,"content")===profile.test_marker).length);
            for(const model of data.filter(model=>currentValue(model,"content")===profile.test_marker)) {
                info("TEST_MODEL_ROLE:matches_customer="+(currentValue(model,"sender")===result.identity.customer_id)+
                    ":matches_shop="+(currentValue(model,"sender")===result.identity.shop_id)+
                    ":server_id_present="+!!identifier(currentValue(model,"serverId"))+
                    ":conversation_matches="+(currentValue(model,"conversationId")===result.identity.conversation_id));
            }
        }
        info("RENDERED_MODEL_INDICES:"+renderedIndices.join(","));
        result._dbg={rendered_indices:renderedIndices,
          data_texts:data.map(m=>String(currentValue(m,"content")||"").slice(0,18)),
          data_conv_tail:data.map(m=>String(identifier(currentValue(m,"conversationId"))||"").slice(-12))};
        const lastModel=data.length?data[data.length-1]:null;
        const lastServerId=identifier(currentValue(lastModel,"serverId"));
        const scrollers=Array.from(list.querySelectorAll(".scroller")).filter(visible);
        // The owned v32 DOM measurement proves .messageList itself can be the
        // native scroll viewport without a descendant carrying .scroller.
        // Keep the legacy candidates; ambiguity never selects a favorable one.
        if(["scroll","auto"].includes(getComputedStyle(list).overflowY))scrollers.push(list);
        const scrollFound=scrollers.length===1;
        const scrollGeometryValid=scrollFound&&Number.isFinite(scrollers[0].scrollHeight)&&
            Number.isFinite(scrollers[0].clientHeight)&&Number.isFinite(scrollers[0].scrollTop)&&
            scrollers[0].clientHeight>0&&scrollers[0].scrollHeight>=scrollers[0].clientHeight&&
            scrollers[0].scrollTop>=0&&scrollers[0].scrollTop<=scrollers[0].scrollHeight-scrollers[0].clientHeight&&
            scrollers[0].querySelectorAll("#im-input-box").length===0;
        // Diagnostics only: bounded geometry and booleans contain no IDs or
        // message content. Keep all at_latest checks below unchanged.
        const metric=value=>typeof value==="number"&&Number.isFinite(value)?Math.max(-1e9,Math.min(1e9,value)):null;
        result.position_proof={scroller_count:Math.min(scrollers.length,1000),
            scroll_height:scrollFound?metric(scrollers[0].scrollHeight):null,
            client_height:scrollFound?metric(scrollers[0].clientHeight):null,
            scroll_top:scrollFound?metric(scrollers[0].scrollTop):null,
            gap_to_bottom:scrollFound?metric(scrollers[0].scrollHeight-scrollers[0].clientHeight-scrollers[0].scrollTop):null,
            rendered_tail_matches_model:!!(result.latest_message&&result.latest_message.message_id===lastServerId),
            rendered_message_count:result.messages.length,model_count:data.length,
            last_model_server_id_present:!!lastServerId,
            rendered_tail_kind:result.latest_message?(result.latest_message.kind==="text"?"text":"unverified"):"none"};
        if(scrollGeometryValid)result.at_latest=scrollers[0].scrollHeight-scrollers[0].clientHeight-scrollers[0].scrollTop<=3;
        result.at_latest=!!(scrollGeometryValid&&result.at_latest&&result.latest_message&&result.latest_message.message_id===lastServerId);
        if(result.render_pending)result.at_latest=false;
        info("LAST_RENDERED_EQUALS_LAST_MODEL:"+!!(result.latest_message&&result.latest_message.message_id===lastServerId));
        // Valid historical data can establish an observation baseline while
        // this independent eligibility guard still forbids replying.
        if(!result.at_latest)result.eligibility_diagnostics.push("LATEST_POSITION_UNVERIFIED");
        const composers=Array.from(document.querySelectorAll("#im-input-box textarea[class*='inputArea_']")).filter(visible);
        result.composer_empty=composers.length===1&&!String(composers[0].value||"").trim();
        if(composers.length!==1)result.diagnostics.push("NATIVE_COMPOSER_AMBIGUOUS");
        else if(!result.composer_empty)result.diagnostics.push("MANUAL_INPUT_PRESENT");
        const boxes=Array.from(document.querySelectorAll("#im-input-box")).filter(visible);
        let attachmentPresent=boxes.length!==1;
        if(boxes.length===1) {
            attachmentPresent=boxes[0].querySelectorAll("img,video,audio,canvas").length>0;
            for(const input of boxes[0].querySelectorAll("input[type=file]"))attachmentPresent=attachmentPresent||!!(input.files&&input.files.length);
        }
        result.attachments_present=attachmentPresent;
        if(attachmentPresent)result.diagnostics.push("MANUAL_ATTACHMENT_PRESENT");
        const send=Array.from(document.querySelectorAll("#im-input-box div.xyr2h3Spq6gTVjER_ECV.nADeEUpSWFT1d_qFhP8r")).filter(visible);
        result.send_enabled=send.length===1&&String(send[0].textContent||"").replace(/\s+/g,"")==="发送"&&
            typeof own(own(fibers(send[0]),"memoizedProps"),"onClick")==="function";
        if(result.send_enabled)for(let node=send[0],depth=0;node&&depth<3;depth++,node=node.parentElement) {
            const style=getComputedStyle(node);
            if(node.disabled||node.getAttribute("aria-disabled")==="true"||/disabled|inactive|disable/i.test(String(node.className||""))||
                style.pointerEvents==="none"||style.cursor==="not-allowed"||style.opacity==="0")result.send_enabled=false;
        }
        if(!result.send_enabled)result.diagnostics.push("SEND_CONTROL_UNVERIFIED");
        if(profile.schema_diagnostics===true) {
            const boxes=Array.from(document.querySelectorAll("#im-input-box")).filter(visible);
            info("IM_INPUT_BOX_COUNT:"+boxes.length);
            if(boxes.length===1) {
                for(const tag of ["img","video","audio","canvas","input[type=file]"])
                    info("COMPOSER_ATTACHMENT_NODE_COUNT:"+tag+":"+boxes[0].querySelectorAll(tag).length);
                let files=0;
                for(const input of boxes[0].querySelectorAll("input[type=file]"))files+=input.files?input.files.length:0;
                info("COMPOSER_SELECTED_FILE_COUNT:"+files);
            }
            const scrolls=Array.from(document.querySelectorAll("*")).slice(0,10000).filter(node=>visible(node)&&
                (node===list||list.contains(node)||node.contains(list))&&node.scrollHeight>node.clientHeight+1&&
                /auto|scroll/.test(getComputedStyle(node).overflowY||"")).slice(0,15);
            info("TIMELINE_SCROLL_CONTAINER_COUNT:"+scrolls.length);
            for(const scroll of scrolls)info("TIMELINE_SCROLL:"+scroll.tagName+":classes="+String(scroll.className||"").split(/\s+/).filter(key=>/^[A-Za-z_$][A-Za-z0-9_$-]{0,100}$/.test(key)&&!/\d{7,}/.test(key)).join(".")+":height="+scroll.scrollHeight+
                ":client="+scroll.clientHeight+":top="+scroll.scrollTop+":is_ancestor="+scroll.contains(list)+
                ":is_descendant="+list.contains(scroll));
            const back=Array.from(document.querySelectorAll("*")).slice(0,10000).filter(node=>visible(node)&&node.children.length===0&&
                /^(回到最后|回到底部|回到最新|返回最新)$/.test(String(node.textContent||"").replace(/\s+/g,"")));
            info("BACK_TO_LATEST_VISIBLE_COUNT:"+back.length);
            const controls=Array.from(document.querySelectorAll("*")).slice(0,10000).filter(node=>visible(node)&&
                ((String(node.textContent||"").replace(/\s+/g,"")==="发送")||/send|submit/i.test(String(node.className||"")))).slice(0,20);
            info("WHITESPACE_SEND_CANDIDATE_COUNT:"+controls.length);
            for(const node of controls) {
                let current=node;
                const labelIsSend=String(node.textContent||"").replace(/\s+/g,"")==="发送";
                for(let ancestor=0;current&&ancestor<3;ancestor++,current=current.parentElement) {
                    const classes=String(current.className||"").split(/\s+/).filter(key=>/^[A-Za-z_$][A-Za-z0-9_$-]{0,100}$/.test(key)&&!/\d{7,}/.test(key)).join(".");
                    const style=getComputedStyle(current),props=own(fibers(current),"memoizedProps");
                    info("SEND_CONTROL:"+ancestor+":"+current.tagName+":"+classes+":disabled="+!!current.disabled+
                        ":aria_disabled="+(current.getAttribute("aria-disabled")==="true")+":inside_inputbox="+!!current.closest("#im-input-box")+
                        ":label_is_send="+labelIsSend+":react_click="+(typeof own(props,"onClick")==="function")+
                        ":cursor="+style.cursor+":pointer_events="+style.pointerEvents+":opacity="+style.opacity+
                        ":disabled_class="+/disabled|inactive|disable/i.test(classes));
                }
            }
            if(profile.function_sources===true) {
                const sends=Array.from(document.querySelectorAll("#im-input-box div.xyr2h3Spq6gTVjER_ECV.nADeEUpSWFT1d_qFhP8r")).filter(visible);
                info("VERIFIED_SEND_SELECTOR_COUNT:"+sends.length);
                if(sends.length===1) {
                    const handler=own(own(fibers(sends[0]),"memoizedProps"),"onClick");
                    if(typeof handler==="function")info("STATIC_HANDLER_SOURCE_SEND:"+Function.prototype.toString.call(handler).slice(0,12000));
                }
                if(composers.length===1) {
                    const handler=own(own(fibers(composers[0]),"memoizedProps"),"onChange");
                    if(typeof handler==="function")info("STATIC_HANDLER_SOURCE_INPUT_CHANGE:"+Function.prototype.toString.call(handler).slice(0,12000));
                }
            }
        }
        // The virtualized DOM is only a viewport. Preserve every current model's
        // real server ID, including empty placeholders for unacknowledged items;
        // never substitute the local client `id` for a missing serverId.
        if(!committedPaths.stable())throw "NATIVE_FIBER_CURRENT_CHANGED";
        const modelMessageIds=data.map(model=>identifier(currentValue(model,"serverId")));
        result.baseline={document_epoch:String(performance.timeOrigin),message_ids:result.messages.map(message=>message.message_id),
            model_message_ids:modelMessageIds,model_count:data.length,tail_server_id:lastServerId,
            latest_message_id:result.latest_message?result.latest_message.message_id:"",
            latest_inbound_id:result.latest_inbound?result.latest_inbound.message_id:"",
            latest_inbound_text:result.latest_inbound?result.latest_inbound.text:"",
            latest_inbound_kind:result.latest_inbound?result.latest_inbound.kind:""};
        result.replyable=!!(!readOnly&&result.diagnostics.length===0&&result.account_identity_verified&&
            result.at_latest&&result.composer_empty&&!attachmentPresent&&result.send_enabled&&result.latest_message&&
            result.latest_message.direction==="inbound"&&result.latest_message.kind==="text"&&result.latest_message.text);
    } catch(error){
        const code=["NATIVE_FIBER_CURRENT_UNVERIFIED","NATIVE_FIBER_CURRENT_BUDGET_EXHAUSTED",
            "NATIVE_FIBER_CURRENT_CHANGED"].includes(error)?error:"NATIVE_MST_READ_FAILED";
        result.diagnostics.push(code);result.at_latest=false;result.replyable=false;
    }
    for(const key of ["shop_id","operator_id","customer_id","conversation_id"])result[key]=result.identity[key];
    return result;
}
