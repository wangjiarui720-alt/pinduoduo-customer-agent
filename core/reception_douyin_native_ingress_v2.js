/* Owned-page SDK delivery observer. Default preflight never subscribes.
 * MessageReceive means SDK new delivery, possibly an offline redelivery; it
 * does not attest creation-after-arm, a human buyer, or a complete history.
 * Text stays in this page solely for exact current-model correlation.
 */
(function (action, cfg, readAccount) {
    "use strict";
    const SLOT="__duoduo_native_ingress_v3__", BRAND="duoduo-native-ingress-v3";
    const L={operations:500000,groups:256,messages:16384,groupMessages:4096,symbols:8,
        known:32768,pending:32,queue:64,events:16,content:8000,source:60000,pendingMs:5000,retiredTokens:256};
    const HAS=Map.prototype.has,GET=Map.prototype.get,SET=Map.prototype.set,ENTRIES=Map.prototype.entries,
        SIZE=Object.getOwnPropertyDescriptor(Map.prototype,"size").get,
        NEXT=Object.getPrototypeOf(ENTRIES.call(new Map())).next,FNS=Function.prototype.toString;
    const HALT={},BAD={},object=x=>x!==null&&(typeof x==="object"||typeof x==="function");
    let operations=0;
    const step=()=>{if(++operations>L.operations)throw HALT;};
    const descriptor=(o,k)=>{if(!object(o))return {kind:"missing"};
        try{const d=Object.getOwnPropertyDescriptor(o,k);return !d?{kind:"missing"}:
            Object.prototype.hasOwnProperty.call(d,"value")?{kind:"data",value:d.value}:{kind:"accessor"};}
        catch(_){return {kind:"opaque"};}};
    const own=(o,k)=>{step();return descriptor(o,k);};
    const val=(o,k)=>{const d=own(o,k);return d.kind==="data"?d.value:undefined;};
    const path=(o,keys)=>{for(let i=0;i<keys.length;i++)o=val(o,keys[i]);return o;};
    const named=(o,k)=>{let at=o;for(let depth=0;object(at)&&depth<=4;depth++){
        const d=own(at,k);if(d.kind!=="missing")return {kind:d.kind,value:d.value,owner:at,depth};
        if(depth===4)break;try{at=Object.getPrototypeOf(at);}catch(_){return {kind:"opaque"};}}
        return {kind:"missing"};};
    const id=x=>typeof x==="string"&&x.length>0&&x.length<=256&&x.trim()===x&&
        !/^(?:0|-1|none|null|undefined|unknown)$/i.test(x)&&!/[\x00-\x1f\x7f]/.test(x);
    const clock=()=>{try{const n=performance.now();return Number.isFinite(n)&&n>=0?n:null;}catch(_){return null;}};
    const epoch=()=>{try{const t=performance.timeOrigin;return Number.isFinite(t)&&t>0?String(t):null;}catch(_){return null;}};
    const route=()=>location.protocol==="https:"&&location.hostname==="im.jinritemai.com"&&
        (!location.port||location.port==="443")&&location.pathname.replace(/\/$/,"")==="/pc_seller_v2/main/workspace";
    const has=(m,k)=>{step();return HAS.call(m,k);},get=(m,k)=>{step();return GET.call(m,k);};
    const unwrap=e=>path(e,["value_","storedValue"]);
    const admin=o=>{if(!object(o))return;step();const symbols=Object.getOwnPropertySymbols(o);
        if(symbols.length>L.symbols)throw BAD;let key,count=0;
        for(let i=0;i<symbols.length;i++)if(/mobx/i.test(Symbol.prototype.toString.call(symbols[i]))){key=symbols[i];count++;}
        if(count!==1)return;const a=path(o,[key,"values_"]);try{has(a,null);return a;}catch(e){if(e===HALT)throw e;}};
    const mval=(o,k)=>{const a=admin(o);return a&&has(a,k)?unwrap(get(a,k)):undefined;};
    // MobX-State-Tree keeps unopened messages as current child nodes until the
    // UI materializes their model. Read the same fields from either representation.
    // Initial snapshots and accessors are never a source of inbound identity.
    const messageView=(entry,allowChildren)=>{
        const node=val(entry,"value_"),stored=own(node,"storedValue");
        if(stored.kind!=="data")return null;
        if(object(stored.value))return {model:stored.value,children:null};
        if(!allowChildren||stored.value!==undefined)return null;
        const children=val(node,"_childNodes");
        if(!children||typeof children!=="object")return null;
        const proto=Object.getPrototypeOf(children);
        return proto===null||proto===Object.prototype?{model:null,children}:null;
    };
    const messageField=(view,key)=>{
        if(!view)return undefined;
        if(view.model)return mval(view.model,key);
        const child=own(view.children,key),value=child.kind==="data"?own(child.value,"storedValue"):null;
        if(!value||value.kind!=="data")throw BAD;
        return value.value;
    };
    // Poll scripts may be updated while the old subscription is still active.
    // Only a listener that excluded preloaded child-node IDs may accept them.
    const includedChildNodes=s=>{
        const d=Object.getOwnPropertyDescriptor(s,"messageNodeBaseline");
        return !!d&&d.value===true&&d.writable===false&&d.configurable===false;
    };
    const nativeMap=o=>{try{has(o,null);return o;}catch(e){if(e===HALT)throw e;}
        const a=val(o,"data_");try{has(a,null);return a;}catch(e){if(e===HALT)throw e;}};
    const size=m=>{step();const n=SIZE.call(m);if(!Number.isSafeInteger(n)||n<0||n>1000000)throw BAD;return n;};
    const next=it=>{step();return NEXT.call(it);};
    const account=()=>{if(typeof readAccount!=="function")return false;try{
        const a=readAccount(),i=val(a,"identity"),d=val(a,"account_diagnostics");
        return val(a,"schema_version")===1&&val(a,"platform")==="douyin"&&val(a,"account_identity_verified")===true&&
            Array.isArray(d)&&val(d,"length")===0&&val(i,"shop_id")===cfg.shopId&&val(i,"operator_id")===cfg.operatorId;
        }catch(e){if(e===HALT)throw e;return false;}};
    const refs=()=>{const global=val(window,"__monaGlobalStore"),data=val(global,"data"),context=val(data,"initContextData"),
        root=path(context,["Store","instance"]),info=mval(root,"conversationsInfo"),
        conversations=nativeMap(mval(info,"conversationMap")),fields=admin(info),
        groupEntry=fields&&get(fields,"messagesByConversationId"),groupValue=own(val(groupEntry,"value_"),"storedValue"),
        groups=nativeMap(groupValue.kind==="data"?groupValue.value:undefined),
        groupsUninitialized=groupValue.kind==="data"&&groupValue.value===undefined&&
            own(info,"messagesByConversationId").kind==="accessor",
        im=val(context,"im"),stream=val(im,"_message$");
        return {global,data,context,root,info,conversations,groups,groupEntry,groupsUninitialized,im,stream,
            subscribe:named(stream,"subscribe"),primitive:named(stream,"_subscribe"),createUser:named(im,"createUser")};};
    // A declared but uninitialized group field is locally empty only while
    // the finished, verified conversation map contains no conversations.
    const locallyEmpty=r=>r.groupsUninitialized&&object(r.conversations)&&size(r.conversations)===0;
    const ready=r=>mval(r.info,"isInitPulling")===false&&mval(r.info,"isPullingConversations")===false&&
        object(r.conversations)&&(object(r.groups)||locallyEmpty(r));
    const cacheState=r=>{const initial=mval(r.info,"isInitPulling"),pulling=mval(r.info,"isPullingConversations");
        return {verified:typeof initial==="boolean"&&typeof pulling==="boolean",busy:initial===true||pulling===true};};
    const same=(a,b)=>["global","data","context","root","info","conversations","im","stream"].every(k=>a[k]===b[k])&&
        ["subscribe","primitive","createUser"].every(k=>a[k].kind==="data"&&a[k].value===b[k].value&&a[k].owner===b[k].owner);
    // Conservative token projection: bridge-shaped text in a string/comment
    // cannot establish a source. Unsupported template/regexp syntax is unknown.
    const codeOnly=text=>{let out="",i=0;while(i<text.length){const c=text[i],n=text[i+1];
        if(c==="'"||c==='"'){const q=c;i++;let ended=false;while(i<text.length){if(text[i]==="\\"){i+=2;continue;}
            if(text[i++]===q){ended=true;break;}}if(!ended)return null;out+=" __literal__ ";continue;}
        if(c==='`')return null;
        if(c==='/'&&n==='/'){i+=2;while(i<text.length&&text[i]!=='\n')i++;out+=' ';continue;}
        if(c==='/'&&n==='*'){const end=text.indexOf('*/',i+2);if(end<0)return null;i=end+2;out+=' ';continue;}
        if(c==='/')return null;out+=c;i++;}return out;};
    const sourceProof=r=>{if(!object(r.im)||!object(r.stream)||!ready(r)||
        [r.subscribe,r.primitive,r.createUser].some(x=>x.kind!=="data"||typeof x.value!=="function")||
        val(r.stream,"closed")!==false||val(r.stream,"isStopped")!==false)return false;
        try{const a=FNS.call(r.createUser.value),b=FNS.call(r.primitive.value);if(a.length>L.source||b.length>L.source)return false;
            const ca=codeOnly(a),cb=codeOnly(b);if(ca===null||cb===null)return false;
            return /this\.pigeonIM\.onMessageReceive\s*\(\s*\(?\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\)?\s*=>\s*\{?\s*this\._message\$\.next\s*\(\s*\1\s*\)\s*;?\s*\}?\s*\)/.test(ca)&&
                /\.observers\.push\s*\(/.test(cb)&&!/\._(?:buffer|events)|\.getValue\s*\(/.test(cb);
        }catch(_){return false;}};
    const result=()=>({schema_version:1,platform:"douyin",source:"native_sdk_new_delivery",delivery_contract:"owned_store_sdk_delivery_v3",
        private_payload:true,readonly:true,text_exported:false,can_send:false,action,status:"BLOCKED",
        owner_token:cfg&&typeof cfg.ownerToken==="string"&&/^[0-9a-f]{32}$/.test(cfg.ownerToken)?cfg.ownerToken:"",
        document_epoch:cfg&&typeof cfg.documentEpoch==="string"&&cfg.documentEpoch.length<=32&&/^\d+(?:\.\d+)?$/.test(cfg.documentEpoch)?cfg.documentEpoch:"",
        account_verified:false,source_verified:false,document_matches:false,active:false,subscription_installed:false,handle_verified:false,
        unsubscribe_called:false,cleanup_verified:false,start_acknowledged:false,loaded_id_exclusion_verified:false,loaded_id_count:0,
        registration_cut:null,last_sequence:0,pending_count:0,events:[],diagnostics:[],cleanup_reason:"none",
        ...(action==="stop"?{stop_inspection:null,exported_count:null}:{}),
        ...(action==="start"?{start_inspection:null,poll_replay:null}:{}),...(action==="poll"?{poll_id:null}:{})});
    const fail=code=>{const r=result();r.diagnostics=[code];return r;};
    if(!["preflight","start","poll","stop"].includes(action))return fail("INGRESS_ACTION_INVALID");
    if(!cfg||!id(cfg.shopId)||!id(cfg.operatorId)||typeof cfg.ownerToken!=="string"||!/^[0-9a-f]{32}$/.test(cfg.ownerToken)||
        typeof cfg.documentEpoch!=="string"||!/^\d+(?:\.\d+)?$/.test(cfg.documentEpoch)||cfg.documentEpoch.length>32||
        !Number.isInteger(cfg.durationMs)||cfg.durationMs<1000||cfg.durationMs>300000)return fail("INGRESS_CONFIG_INVALID");
    if(cfg.pollId!==undefined&&!(action==="start"&&cfg.pollId===0||
        action==="poll"&&Number.isInteger(cfg.pollId)&&cfg.pollId>0&&cfg.pollId<=2147483647))
        return fail("INGRESS_CONFIG_INVALID");
    const warn=(s,c)=>{if(!s.diagnostics.includes(c)&&s.diagnostics.length<32)s.diagnostics.push(c);};
    const close=(s,status,reason,code)=>{s.retiring=true;s.active=false;s.status=status;
        s.discarded=Math.min(32,s.discarded+s.pending.length+s.events.length);s.pending=[];s.events=[];
        s.poll_result=null;
        if(s.cleanup_reason==="none")s.cleanup_reason=reason;if(code)warn(s,code);
        if(s.timer!==null){try{clearTimeout(s.timer);}catch(_){}s.timer=null;}
        if(s.installing){s.retiring=false;return;}
        if(s.handle_verified&&!s.unsubscribe_called){s.unsubscribe_called=true;
            try{Reflect.apply(s.unsubscribe,s.handle,[]);const d=descriptor(s.handle,"closed");s.cleanup_verified=d.kind==="data"&&d.value===true;
                if(!s.cleanup_verified)warn(s,"INGRESS_CLEANUP_UNVERIFIED");}catch(_){warn(s,"INGRESS_UNSUBSCRIBE_FAILED");}}
        else if(!s.subscription_attempted)s.cleanup_verified=true;
        s.retiring=false;
    };
    const exportState=(s,expiredScopeVerified=false)=>{const r=result();for(const k of ["status","account_verified","source_verified","document_matches","active",
        "subscription_installed","handle_verified","unsubscribe_called","cleanup_verified","start_acknowledged","loaded_id_exclusion_verified",
        "loaded_id_count","registration_cut","last_sequence","cleanup_reason"])r[k]=s[k];
        r.pending_count=action==="stop"?s.discarded:s.pending.length;
        if(action==="start"){const p=Object.getOwnPropertyDescriptor(s,"start_inspection");if(p&&p.value==="owned-start-inspection-v2"&&p.writable===false&&p.configurable===false&&p.enumerable===false)r.start_inspection=p.value;
            if(Number.isInteger(s.poll_id))r.poll_replay="owned-poll-replay-v1";}
        if(action==="stop"){
            r.exported_count=Number.isInteger(s.exported_count)?s.exported_count:null;
            const proof=Object.getOwnPropertyDescriptor(s,"stop_inspection");
            if(proof&&proof.value==="owned-stop-inspection-v2"&&proof.writable===false&&
                proof.configurable===false&&proof.enumerable===false)
                r.stop_inspection=expiredScopeVerified?"owned-expired-stop-inspection-v3":proof.value;
        }
        r.diagnostics=s.diagnostics.slice();return r;};
    const inspectContext=s=>{
        s.document_matches=epoch()===s.documentEpoch;
        if(!s.document_matches){close(s,"BLOCKED","document_changed","INGRESS_DOCUMENT_CHANGED");return null;}
        s.account_verified=account();if(!s.account_verified){close(s,"BLOCKED","account_changed","INGRESS_ACCOUNT_CHANGED");return null;}
        const current=refs(),cache=cacheState(current),cold=s.refs.groupsUninitialized;
        const groupsMatch=cold?current.groupEntry===s.refs.groupEntry&&
            (current.groupsUninitialized&&!s.hydratingGroups||
             object(current.groups)&&(!s.hydratingGroups||current.groups===s.hydratingGroups)):current.groups===s.refs.groups;
        s.cache_busy=cache.busy||cold;
        // A normal second cache pull is not a new Subject/account/document.
        // Unknown flag types or replaced owned references still retire it.
        s.source_verified=route()&&same(current,s.refs)&&groupsMatch&&cache.verified&&
            val(current.stream,"closed")===false&&val(current.stream,"isStopped")===false;
        if(!s.source_verified){close(s,"BLOCKED","source_changed","INGRESS_SOURCE_CHANGED");return null;}
        return {current,cache,cold};
    };
    const live=s=>{const now=clock();if(now===null){close(s,"ERROR","invalid_state","INGRESS_CLOCK_UNVERIFIED");return false;}
        if(now>=s.expires_at){close(s,"EXPIRED","expired");return false;}
        const observed=inspectContext(s);if(!observed)return false;
        const {current,cache,cold}=observed;
        if(cold&&current.groups){
            s.hydratingGroups=current.groups;
            if(!cache.busy){
                // The first loaded batch can contain history. Exclude those IDs
                // before accepting SDK events; official pending scans can still
                // act on independently verified outstanding conversations.
                const loaded=baseline(current,includedChildNodes(s));
                for(const mid of loaded){if(!s.known.has(mid)&&s.known.size>=L.known)throw HALT;s.known.add(mid);}
                s.loaded_id_count=loaded.size;s.refs=current;s.hydratingGroups=null;s.cache_busy=false;
            }
        }
        return true;};
    const armTimer=s=>{if(s.timer!==null)clearTimeout(s.timer);s.timer=setTimeout(()=>{
        if(!s.active)return;const now=clock();if(now===null||now>=s.expires_at)close(s,now===null?"ERROR":"EXPIRED",now===null?"invalid_state":"expired",now===null?"INGRESS_CLOCK_UNVERIFIED":null);
        else try{armTimer(s);}catch(_){close(s,"ERROR","invalid_state","INGRESS_TIMER_FAILED");}
    },Math.max(1,s.expires_at-clock()));};
    const renewLease=s=>{const at=clock();if(at===null||at>=s.expires_at){
        close(s,at===null?"ERROR":"EXPIRED",at===null?"invalid_state":"expired",at===null?"INGRESS_CLOCK_UNVERIFIED":null);return false;}
        s.expires_at=at+cfg.durationMs;armTimer(s);return true;};
    const baseline=(r,allowChildren=true)=>{const ids=new Set();if(locallyEmpty(r))return ids;
        const gn=size(r.groups);if(gn>L.groups)throw HALT;const gi=ENTRIES.call(r.groups);let total=0;
        for(let g=0;g<gn;g++){const item=next(gi);if(item.done)throw BAD;const key=item.value[0],group=unwrap(item.value[1]);
            if(!id(key))throw BAD;const map=nativeMap(mval(group,"map"));if(!map)throw BAD;const count=size(map);
            if(total+count>L.messages)throw HALT;total+=count;const mi=ENTRIES.call(map);
            for(let m=0;m<count;m++){const item=next(mi);if(item.done)throw BAD;
                const view=messageView(item.value[1],allowChildren);
                if(allowChildren&&!view)throw BAD;
                const server=messageField(view,"serverId"),conv=messageField(view,"conversationId");
                if(id(server)){if(conv!==key)throw BAD;ids.add(server);}}
            if(size(map)!==count)throw BAD;}
        if(size(r.groups)!==gn)throw BAD;return ids;};
    // Feige may provide only the business namespace. A missing alias is
    // optional; a present invalid/accessor/conflicting alias is never ignored.
    // The same rule is independently checked against the owned message model.
    const conversationOf=ext=>{let conv;
        for(const key of ["security_conversation_id","security_biz_conversation_id"]){
            const d=own(ext,key);if(d.kind==="missing")continue;
            if(d.kind!=="data"||!id(d.value)||(conv!==undefined&&conv!==d.value))return null;
            conv=d.value;
        }
        return conv||null;
    };
    // Local counts are diagnostic only; no message text, identity, timestamp
    // or identifier is retained and they never authorize a send.
    const count=(s,key)=>{try{const d=Object.getOwnPropertyDescriptor(s,"diagnostic_counters"),
        values=d&&d.value,c=values&&Object.getOwnPropertyDescriptor(values,key);
        if(c&&Object.prototype.hasOwnProperty.call(c,"value")&&Number.isInteger(c.value)&&c.value>=0)
            values[key]=Math.min(2147483647,c.value+1);
        }catch(_){/* A broken diagnostic must not affect message handling. */}};
    const acceptRaw=(message,seq,at,s)=>{const ext=val(message,"ext"),server=val(message,"serverId"),conv=conversationOf(ext);
        const text=val(message,"content");
        if(!id(server)){count(s,"invalid_server");return null;}
        if(!id(conv)){count(s,"invalid_conversation");return null;}
        if(val(ext,"shop_id")!==cfg.shopId){count(s,"shop_mismatch");return null;}
        if(val(ext,"sender_role")!=="1"){count(s,"role_mismatch");return null;}
        if(val(message,"type")!==1000){count(s,"type_mismatch");return null;}
        if(typeof text!=="string"||!text.trim()||text.length>L.content){count(s,"invalid_content");return null;}
        return {id:server,conv,text,seq,at};};
    const join=(s,p)=>{const r=s.refs,entry=get(r.conversations,p.conv),conversation=unwrap(entry),group=unwrap(get(r.groups,p.conv)),
        cv=mval(conversation,"id"),buyer=mval(conversation,"buyerId"),service=mval(conversation,"serviceEntityId"),map=nativeMap(mval(group,"map"));
        if(cv!==p.conv||!id(buyer)||service!==cfg.shopId||!map)return null;const count=size(map);if(count>L.groupMessages)throw HALT;
        const allowChildren=includedChildNodes(s),iterator=ENTRIES.call(map);
        let matched=null;
        for(let i=0;i<count;i++){
            const item=next(iterator);if(item.done)throw BAD;
            const [key,row]=item.value,view=messageView(row,allowChildren);
            if(allowChildren&&!view)throw BAD;
            if(messageField(view,"serverId")!==p.id)continue;
            if(matched)throw BAD;
            matched={key,row,view};
        }
        if(!matched)return null;
        const view=messageView(get(map,matched.key),allowChildren),ext=messageField(view,"ext");
        if(!view||view.model!==matched.view.model||view.children!==matched.view.children||
            get(map,matched.key)!==matched.row||nativeMap(mval(group,"map"))!==map||size(map)!==count||
            get(r.conversations,p.conv)!==entry||unwrap(entry)!==conversation||unwrap(get(r.groups,p.conv))!==group||
            mval(conversation,"id")!==cv||mval(conversation,"buyerId")!==buyer||mval(conversation,"serviceEntityId")!==service||
            messageField(view,"serverId")!==p.id||messageField(view,"conversationId")!==p.conv||
            messageField(view,"content")!==p.text||messageField(view,"type")!==1000||messageField(view,"isFakeMessage")!==false||
            val(ext,"shop_id")!==cfg.shopId||val(ext,"sender_role")!=="1"||conversationOf(ext)!==p.conv)throw BAD;
        return {shop_id:cfg.shopId,buyer_id:buyer,conversation_id:p.conv,message_id:p.id,seq:p.seq};};
    let state;
    try{
        const slot=own(window,SLOT);
        if(slot.kind!=="missing"&&(slot.kind!=="data"||!object(slot.value)||val(slot.value,"brand")!==BRAND))return fail("INGRESS_SLOT_NOT_OWNED");
        state=slot.kind==="data"?slot.value:null;
        if(action==="stop"){
            if(!state){const r=result();r.status="STOPPED";r.cleanup_verified=true;r.cleanup_reason="not_started";return r;}
            if(state.token!==cfg.ownerToken)return fail("INGRESS_SLOT_NOT_OWNED");
            if(state.documentEpoch!==cfg.documentEpoch||state.shopId!==cfg.shopId||state.operatorId!==cfg.operatorId||epoch()!==cfg.documentEpoch)
                return fail("INGRESS_CONFIG_INVALID");
            // Inspect the current account, route, source and lease before unsubscribe.
            if(state.active)live(state);
            // Inactive state carries old verification flags. Recheck context
            // before allowing an expired lease to prove a lossless handoff.
            const expiredScopeVerified=cfg.inspectExpiredStop===true&&state.cleanup_reason==="expired"&&inspectContext(state)!==null;
            close(state,"STOPPED","explicit_stop");return exportState(state,expiredScopeVerified);
        }
        if(action==="poll"){
            if(!state||state.token!==cfg.ownerToken)return fail("INGRESS_NOT_STARTED");
            if(state.documentEpoch!==cfg.documentEpoch||state.shopId!==cfg.shopId||state.operatorId!==cfg.operatorId)return fail("INGRESS_CONFIG_INVALID");
            if(!state.active)return exportState(state);if(!live(state))return exportState(state);
            const numbered=Number.isInteger(state.poll_id);
            if(numbered!==(cfg.pollId!==undefined))return fail("INGRESS_CONFIG_INVALID");
            // Only the next number acknowledges the stored result. Reusing
            // the current number never removes a second batch.
            if(numbered){
                if(cfg.pollId===state.poll_id){
                    const prior=state.poll_result;
                    if(!prior||(state.cache_busy&&prior.events.length))return fail("INGRESS_CACHE_NOT_READY");
                    // live() has rechecked this same account/document/source.
                    // A lost Qt callback may replay close to the lease limit:
                    // retain its exact batch, but renew the existing listener
                    // as for a successful poll. Never consume another batch.
                    if(!renewLease(state))return exportState(state);
                    return prior;
                }
                if(cfg.pollId!==state.poll_id+1)return fail("INGRESS_CONFIG_INVALID");
            }
            const remaining=[],at=clock();let waiting=false;for(let i=0;i<state.pending.length;i++){const p=state.pending[i];
                // Preserve callback order across polls. A later hydrated model
                // cannot overtake an earlier pending callback and subsequently
                // make its eventual official ID look like a sequence replay.
                // A delayed poll may find the original model already hydrated.
                // Verify it before timing out an unresolved association; never
                // extend a busy cache or let a later callback overtake it.
                const event=!state.cache_busy&&!waiting?join(state,p):null;
                if(event){if(state.events.length>=L.queue){close(state,"ERROR","capacity","INGRESS_CAPACITY_EXCEEDED");return exportState(state);}state.events.push(event);}
                else if(at-p.at>=L.pendingMs){warn(state,"INGRESS_JOIN_EXPIRED");}
                else {remaining.push(p);waiting=true;}}
            state.pending=remaining;if(!live(state))return exportState(state);
            // Renew this exact lease, never the subscription or registration cut.
            if(!renewLease(state))return exportState(state);const r=exportState(state);
            // Busy never dispatches already queued or newly correlated IDs.
            // The next ready poll rechecks the unchanged owned source first.
            r.events=state.cache_busy?[]:state.events.splice(0,L.events);
            if(Number.isInteger(state.exported_count))state.exported_count+=r.events.length;
            if(numbered){r.poll_id=cfg.pollId;state.poll_id=cfg.pollId;state.poll_result=r;}
            return r;
        }
        if(!route())return fail("INGRESS_ROUTE_UNVERIFIED");
        if(epoch()!==cfg.documentEpoch)return fail("INGRESS_DOCUMENT_UNVERIFIED");
        if(!account())return fail("INGRESS_ACCOUNT_UNVERIFIED");
        const held=refs();if(!ready(held)){
            const r=fail("INGRESS_CACHE_NOT_READY");
            // Verified account/document and an empty slot before installation.
            if(action==="start"&&state===null&&cacheState(held).verified&&own(window,SLOT).kind==="missing"){
                r.account_verified=true;r.document_matches=true;
                r.start_inspection="owned-start-cache-not-installed-v1";
            }
            return r;
        }
        if(!sourceProof(held))return fail("INGRESS_SOURCE_UNVERIFIED");
        if(action==="preflight"){const r=result();r.status="READY";r.account_verified=true;r.source_verified=true;r.document_matches=true;return r;}
        if(state){
            if(state.token===cfg.ownerToken){
                if(state.documentEpoch!==cfg.documentEpoch||state.shopId!==cfg.shopId||state.operatorId!==cfg.operatorId){
                    close(state,"BLOCKED","invalid_state","INGRESS_CONFIG_INVALID");return exportState(state);}
                if(state.active)live(state);return exportState(state);}
            if(state.active||!state.cleanup_verified)return fail("INGRESS_SLOT_NOT_OWNED");
            if(state.retiredTokens.has(cfg.ownerToken))return fail("INGRESS_TOKEN_RETIRED");
            if(state.retiredTokens.size>=L.retiredTokens)return fail("INGRESS_CAPACITY_EXCEEDED");
        }
        const retiredTokens=state?new Set([...state.retiredTokens,state.token]):new Set();
        const loaded=baseline(held),at=clock();if(at===null)return fail("INGRESS_CLOCK_UNVERIFIED");
        state={brand:BRAND,token:cfg.ownerToken,shopId:cfg.shopId,operatorId:cfg.operatorId,documentEpoch:cfg.documentEpoch,refs:held,
            status:"STARTED",active:true,installing:true,subscription_attempted:false,subscription_installed:false,handle_verified:false,handle:null,unsubscribe:null,
            unsubscribe_called:false,cleanup_verified:false,start_acknowledged:false,loaded_id_exclusion_verified:false,loaded_id_count:loaded.size,hydratingGroups:null,
            registration_cut:null,last_sequence:0,exported_count:0,poll_id:cfg.pollId===0?0:null,poll_result:null,
            pending:[],events:[],discarded:0,retiring:false,known:new Set(loaded),retiredTokens,diagnostics:[],startup_ambiguous:false,cleanup_reason:"none",timer:null,expires_at:at+cfg.durationMs,
            diagnostic_counters:{invalid_server:0,invalid_conversation:0,shop_mismatch:0,role_mismatch:0,type_mismatch:0,invalid_content:0,known:0,accepted:0},
            account_verified:true,source_verified:true,document_matches:true};
        Object.defineProperty(state,"messageNodeBaseline",{value:true});
        Object.defineProperty(state,"start_inspection",{value:"owned-start-inspection-v2",writable:false,configurable:false,enumerable:false});
        Object.defineProperty(state,"stop_inspection",{value:"owned-stop-inspection-v2",writable:false,configurable:false,enumerable:false});
        Object.defineProperty(window,SLOT,{value:state,writable:false,enumerable:false,configurable:true});
        const callback=message=>{if(!state.active){if(state.retiring)state.discarded=Math.min(32,state.discarded+1);return;}if(state.installing||!state.start_acknowledged){state.startup_ambiguous=true;warn(state,"INGRESS_START_CALLBACK_UNVERIFIED");}operations=0;try{
            if(!live(state)){state.discarded=Math.min(32,state.discarded+1);return;}
            if(state.last_sequence>=2147483647){close(state,"ERROR","capacity","INGRESS_CAPACITY_EXCEEDED");return;}
            const seq=++state.last_sequence,p=acceptRaw(message,seq,clock(),state);if(!p)return;
            for(let i=0;i<state.pending.length;i++)if(state.pending[i].id===p.id){if(state.pending[i].conv!==p.conv||state.pending[i].text!==p.text)
                close(state,"ERROR","invalid_state","INGRESS_MESSAGE_CONFLICT");else count(state,"known");return;}
            if(state.known.has(p.id)){count(state,"known");return;}
            if(state.known.size>=L.known){close(state,"ERROR","capacity","INGRESS_CAPACITY_EXCEEDED");return;}
            if(state.installing||!state.start_acknowledged||!state.refs.groups){state.known.add(p.id);return;}
            if(state.pending.length>=L.pending){close(state,"ERROR","capacity","INGRESS_CAPACITY_EXCEEDED");return;}
            state.known.add(p.id);state.pending.push(p);count(state,"accepted");
        }catch(e){close(state,"ERROR",e===HALT?"capacity":"invalid_state",e===HALT?"INGRESS_BUDGET_EXCEEDED":"INGRESS_READ_FAILED");}};
        if(!live(state)){state.installing=false;close(state,state.status,state.cleanup_reason);return exportState(state);}
        state.subscription_attempted=true;
        try{const handle=Reflect.apply(held.subscribe.value,held.stream,[callback]);state.subscription_installed=true;
            const unsub=named(handle,"unsubscribe"),closed=own(handle,"closed");
            if(!object(handle)||unsub.kind!=="data"||typeof unsub.value!=="function"||closed.kind!=="data"||closed.value!==false)throw BAD;
            state.handle=handle;state.unsubscribe=unsub.value;state.handle_verified=true;
        }catch(_){state.installing=false;close(state,"ERROR","install_failed",state.subscription_installed?"INGRESS_HANDLE_UNVERIFIED":"INGRESS_SUBSCRIBE_FAILED");return exportState(state);}
        state.installing=false;if(!state.active){close(state,state.status,state.cleanup_reason);return exportState(state);}
        if(state.startup_ambiguous){close(state,"BLOCKED","invalid_state","INGRESS_START_CALLBACK_UNVERIFIED");return exportState(state);}
        if(!live(state))return exportState(state);
        if(!ready(state.refs)){close(state,"BLOCKED","install_failed","INGRESS_CACHE_NOT_READY");return exportState(state);}
        const after=baseline(state.refs);for(const x of after){if(state.known.size>=L.known&&!state.known.has(x))throw HALT;state.known.add(x);}
        state.loaded_id_count=new Set([...loaded,...after]).size;
        if(!live(state))return exportState(state);
        if(!ready(state.refs)){close(state,"BLOCKED","install_failed","INGRESS_CACHE_NOT_READY");return exportState(state);}
        state.registration_cut=state.last_sequence;state.loaded_id_exclusion_verified=true;state.start_acknowledged=true;state.status="ACTIVE";
        armTimer(state);const r=exportState(state);r.status="STARTED";return r;
    }catch(e){if(state){close(state,"ERROR",e===HALT?"capacity":"invalid_state",e===HALT?"INGRESS_BUDGET_EXCEEDED":"INGRESS_READ_FAILED");return exportState(state);}
        return fail(e===HALT?"INGRESS_BASELINE_LIMIT":"INGRESS_CACHE_UNVERIFIED");}
})
