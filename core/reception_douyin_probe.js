function (cfg, mode) {
    "use strict";
    if (cfg.profile && cfg.profile.native_snapshot === true) return (function (cfg, mode) {
    "use strict";
    const profile = cfg.profile;
    const readOnly=profile.read_only===true;
    const result = {schema_version: 1, platform: cfg.platform, adapter_verified: true, read_only: readOnly,
        identity: {shop_id:"",operator_id:"",customer_id:"",conversation_id:""}, identity_sources: {},
        messages: [], latest_inbound: null, latest_message: null, baseline: {}, at_latest:false,
        composer_empty:false, send_enabled:false, replyable:false,
        account_identity_verified:false,account_diagnostics:[],account_state:{login_expired:null,network_error:null},
        diagnostics:readOnly?["READ_ONLY_NATIVE_ADAPTER"]:[]};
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
    const currentValue = (model,field) => {
        if (!model || typeof model!=="object") return undefined;
        const symbols=Object.getOwnPropertySymbols(model).filter(symbol=>/mobx/i.test(String(symbol)));
        if(symbols.length!==1)return undefined;
        const values=own(own(model,symbols[0]),"values_");
        if(!(values instanceof Map))return undefined;
        const node=own(Map.prototype.get.call(values,field),"value_");
        // MobX State Tree scalar nodes: storedValue is the current state.
        // _initialSnapshot/_snapshotComputed are intentionally never used.
        return own(node,"storedValue");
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
        for(const key of Object.getOwnPropertyNames(window).filter(key=>/store|initial.?state|redux|zustand|pinia|^__.*state/i.test(key)).slice(0,30)) {
            if(/token|cookie|password|secret/i.test(key))continue;
            if(typeof own(window,key)==="object")info("LOGIN_ROOT:"+schemaKey(key)+":"+shape(own(window,key),2));
        }
        // Match the canonical reader: current MST account, never Mona telemetry.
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
        const listProps=own(own(fibers(list),"return"),"memoizedProps");
        const data=own(listProps,"data");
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
        for(const node of Array.from(list.querySelectorAll(".leaveMessage")).filter(visible).slice(0,1000)) {
            const inbound=node.classList.contains("messageNotMe"),outbound=node.classList.contains("messageIsMe");
            if(inbound===outbound){result.diagnostics.push("NATIVE_MESSAGE_DIRECTION_UNVERIFIED");continue;}
            let fiber=fibers(node),model,ancestor=0;
            for(;fiber&&ancestor<=6;ancestor++,fiber=own(fiber,"return")) {
                const possible=own(own(fiber,"memoizedProps"),"message");
                if(possible&&typeof possible==="object"){model=possible;break;}
            }
            if(!model||!data.includes(model)){result.diagnostics.push("RENDERED_MESSAGE_MODEL_MISMATCH");continue;}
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
            const text=typeof content==="string"?content:"";
            const nativeText=String(node.textContent||"").trim();
            result.messages.push({message_id:messageId,id_kind:"platform",direction:inbound?"inbound":"outbound",
                conversation_id:conversationId,text,kind:text&&nativeText===text.trim()?"text":"unverified",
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
        const lastModel=data.length?data[data.length-1]:null;
        const lastServerId=identifier(currentValue(lastModel,"serverId"));
        const scrollers=Array.from(list.querySelectorAll(".scroller")).filter(visible);
        const scrollFound=scrollers.length===1;
        if(scrollFound)result.at_latest=scrollers[0].scrollHeight-scrollers[0].clientHeight-scrollers[0].scrollTop<=3;
        result.at_latest=!!(scrollFound&&result.at_latest&&result.latest_message&&result.latest_message.message_id===lastServerId);
        info("LAST_RENDERED_EQUALS_LAST_MODEL:"+!!(result.latest_message&&result.latest_message.message_id===lastServerId));
        if(!result.at_latest)result.diagnostics.push("LATEST_POSITION_UNVERIFIED");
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
    } catch(_){result.diagnostics.push("NATIVE_MST_READ_FAILED");}
    for(const key of ["shop_id","operator_id","customer_id","conversation_id"])result[key]=result.identity[key];
    return result;
}
)(cfg, mode);

    const output = {schema_version: 1, platform: cfg.platform, adapter_verified: false,
        identity: {}, identity_sources: {}, messages: [], latest_inbound: null,
        baseline: {}, replyable: false, diagnostics: ["READ_ONLY_BACKING_SCHEMA_PROBE"]};
    if (mode !== "snapshot" || cfg.platform !== "douyin" || location.protocol !== "https:" ||
        location.hostname !== "im.jinritemai.com" ||
        location.pathname.replace(/\/$/, "") !== "/pc_seller_v2/main/workspace") {
        output.diagnostics.push("PROBE_ROUTE_MISMATCH"); return output;
    }
    const own = (object, key) => {
        if (!object || (typeof object !== "object" && typeof object !== "function")) return undefined;
        const descriptor = Object.getOwnPropertyDescriptor(object, key);
        return descriptor && Object.prototype.hasOwnProperty.call(descriptor, "value") ? descriptor.value : undefined;
    };
    const metadataKey = key => /^[A-Za-z_$][A-Za-z_$0-9]{0,45}$/.test(key) && !/\d{5,}/.test(key)
        ? key : "<opaque-key>";
    const typeOf = value => value === null ? "null" : typeof value === "string" ? "string(length=" + value.length + ")"
        : Array.isArray(value) ? "array(length=" + value.length + ")" : typeof value;
    const shape = (value, depth=1) => {
        if (value === null || typeof value !== "object") return typeOf(value);
        return "object{" + Object.getOwnPropertyNames(value).slice(0,35).map(key => {
            const descriptor = Object.getOwnPropertyDescriptor(value,key);
            return metadataKey(key) + ":" + (descriptor && "value" in descriptor
                ? depth > 0 ? shape(descriptor.value,depth-1) : typeOf(descriptor.value) : "accessor-not-read");
        }).join(",") + "}";
    };
    const visible = node => node.getClientRects().length && getComputedStyle(node).display !== "none";
    const fiber = node => {
        const keys = Object.getOwnPropertyNames(node).filter(key => /^__reactFiber\$|^__reactInternalInstance\$/.test(key));
        return keys.length === 1 ? own(node,keys[0]) : undefined;
    };
    try {
        const lists = Array.from(document.querySelectorAll(".messageList")).filter(visible);
        output.diagnostics.push("MESSAGE_LIST_COUNT:" + lists.length);
        if (lists.length === 1) {
            const props = own(own(fiber(lists[0]),"return"),"memoizedProps");
            const data = own(props,"data");
            output.diagnostics.push("MESSAGE_MODEL_ARRAY:" + typeOf(data));
            if (Array.isArray(data)) for (let index = 0; index < Math.min(data.length,2); index++) {
                const model = data[index];
                const symbols = Object.getOwnPropertySymbols(model).filter(symbol => /mobx/i.test(String(symbol)));
                output.diagnostics.push("MODEL_" + index + "_MOBX_SYMBOL_COUNT:" + symbols.length);
                if (symbols.length !== 1) continue;
                const values = own(own(model,symbols[0]),"values_");
                if (!(values instanceof Map)) { output.diagnostics.push("MOBX_VALUES_NOT_MAP"); continue; }
                for (const key of ["id","serverId","originServerId","conversationId","content","sender","userId","buyerId","serviceEntityId","type"]) {
                    const observable = Map.prototype.get.call(values,key);
                    const raw = own(observable,"value_");
                    output.diagnostics.push("MODEL_" + index + "_" + key + "_RAW:" + shape(raw,1));
                }
            }
        }
        const textareas = Array.from(document.querySelectorAll("textarea[class*='inputArea_']")).filter(visible);
        output.diagnostics.push("CHAT_TEXTAREA_COUNT:" + textareas.length);
        if (textareas.length === 1) {
            output.composer_empty = !String(textareas[0].value || "").trim();
            output.diagnostics.push("CHAT_TEXTAREA_DISABLED:" + !!textareas[0].disabled);
            let current = fiber(textareas[0]);
            for (let index = 0; current && index < 9; index++, current = own(current,"return")) {
                output.diagnostics.push("EDITOR_FIBER_" + index + "_PROPS:" + shape(own(current,"memoizedProps"),0));
            }
        }
        const send = Array.from(document.querySelectorAll("*")).slice(0,10000).filter(node =>
            visible(node) && node.children.length === 0 &&
            ((String(node.textContent || "").trim().length < 25 && /^发送(?:\s|\(|（|$)/.test(String(node.textContent || "").trim())) ||
              /send|submit/i.test(String(node.className || "")))).slice(0,12);
        output.diagnostics.push("SEND_CONTROL_CANDIDATES:" + send.length);
        for (const node of send) {
            let current = node;
            for (let ancestor = 0; current && ancestor < 3; ancestor++,current=current.parentElement) {
                const classes = String(current.className || "").split(/\s+/).filter(key =>
                    /^[A-Za-z_$][A-Za-z0-9_$-]{0,100}$/.test(key) && !/\d{7,}/.test(key)).join(".");
                output.diagnostics.push("SEND_CANDIDATE:" + ancestor + ":" + current.tagName + ":" + classes +
                    ":disabled=" + !!current.disabled + ":aria_disabled=" + (current.getAttribute("aria-disabled")==="true"));
            }
        }
    } catch (_) { output.diagnostics.push("BACKING_SCHEMA_READ_FAILED"); }
    return output;
}
