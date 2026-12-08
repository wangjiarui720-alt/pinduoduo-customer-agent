function (cfg, mode, payload, candidate, readSnapshot) {
    "use strict";
    // Independent implementation of the recovered modern positional contract.
    // Only already-loaded data descriptors are inspected. No module loading,
    // webpack hooks, application getters, receiver guessing or DOM send fallback.
    const response=(status,code)=>({status,submitted:status==="SENT_UNVERIFIED",confirmed:false,
        diagnostics:code?[code]:[]});
    const blocked=code=>response("BLOCKED",code);
    const object=value=>value!==null&&(typeof value==="object"||typeof value==="function");
    const descriptor=(value,key)=>{
        if(!object(value))return {kind:"missing"};
        try {
            const found=Object.getOwnPropertyDescriptor(value,key);
            if(!found)return {kind:"missing"};
            return Object.prototype.hasOwnProperty.call(found,"value")
                ?{kind:"data",value:found.value}:{kind:"accessor"};
        }catch(_){return {kind:"opaque"};}
    };
    const CONTEXT_PATH=["__monaGlobalStore","data","initContextData","im"];
    const initializationIssue=()=>{
        let owner=window;
        for(const key of CONTEXT_PATH){
            const part=descriptor(owner,key);
            if(part.kind!=="data"||!object(part.value))return "";
            owner=part.value;
        }
        const sdk=descriptor(owner,"pigeonIM");
        if(sdk.kind!=="data"||!object(sdk.value))return "";
        const result=descriptor(sdk.value,"initResult"),task=descriptor(sdk.value,"_initPromise"),
            lock=descriptor(sdk.value,"_initOrFallbackLock");
        const core=descriptor(sdk.value,"_coreIM"),context=core.kind==="data"?descriptor(core.value,"ctx"):{},
            coreResult=context.kind==="data"?descriptor(context.value,"initResult"):{};
        // Observed platform enum: 3=Succeeded, 5=PrepareHistoryForInboxError.
        // innerInit rejects before the facade resolves initialized. A settled
        // failure must not enter sendText, which would wait indefinitely.
        // Missing fields, accessors and an active retry are not this proof.
        if(result.kind==="data"&&result.value===5&&coreResult.kind==="data"&&coreResult.value===5&&
            task.kind==="data"&&task.value===null&&
            lock.kind==="data"&&lock.value===false)return "SDK_HISTORY_INITIALIZATION_FAILED";
        // The facade resolves initialized on success and then sets initialStatus
        // to "succeed". During core creation or fallback its lock can be open
        // while the facade is still "ready" and sendText would wait indefinitely.
        const facadeStatus=descriptor(owner,"initialStatus");
        if(facadeStatus.kind==="data"&&facadeStatus.value==="ready"&&
            result.kind==="data"&&[0,5].includes(result.value))return "SDK_INITIALIZATION_PENDING";
        // Earlier facades may only expose the underlying initialization task.
        return result.kind==="data"&&[0,5].includes(result.value)&&
            coreResult.kind==="data"&&coreResult.value===1&&task.kind==="data"&&object(task.value)&&
            lock.kind==="data"&&lock.value===true?"SDK_INITIALIZATION_PENDING":"";
    };
    const routeOK=()=>cfg&&cfg.schema_version===1&&cfg.platform==="douyin"&&
        location.protocol==="https:"&&location.hostname==="im.jinritemai.com"&&
        (!location.port||location.port==="443")&&
        location.pathname.replace(/\/$/,"")==="/pc_seller_v2/main/workspace";
    if(!["probe","preflight","send","outcome"].includes(mode))return blocked("SDK_MODE_UNSUPPORTED");
    const key="__jveNativeSdkSendV1";
    const nonceLimit=2048, receiptRetentionMs=120000;
    const consumed=()=>{
        if(!payload||typeof payload.nonce!=="string")return null;
        const state=descriptor(window,key);
        if(state.kind!=="data")return null;
        const version=descriptor(state.value,"version"),entries=descriptor(state.value,"records");
        if(version.kind!=="data"||version.value!==1||entries.kind!=="data")return null;
        try{
            if(!Map.prototype.has.call(entries.value,payload.nonce))return null;
            const record=Map.prototype.get.call(entries.value,payload.nonce);
            const previous=descriptor(record,"status");
            const result=response(previous.kind==="data"&&previous.value==="BLOCKED"?"BLOCKED":"SENT_UNVERIFIED",
                "SDK_SEND_NONCE_ALREADY_CONSUMED");
            // The application call's own promise outcome is delivery evidence about
            // this attempt only; the receipt lookup may carry it to the operator
            // trace. Fulfillment is still never an official receipt.
            const outcome=descriptor(record,"sdk_outcome");
            if(outcome.kind==="data"&&["pending","fulfilled","rejected"].includes(outcome.value))
                result.sdk_outcome=outcome.value;
            const receipt=descriptor(record,"sdk_receipt_id");
            if(mode==="outcome"&&result.sdk_outcome==="fulfilled"&&receipt.kind==="data"&&typeof receipt.value==="string")
                result.sdk_receipt_id=receipt.value;
            return result;
        }catch(_){return null;}
    };
    // This is a receipt lookup, not permission for another application call.
    // Route, permission, page state and lease changes cannot retract a prior
    // dispatch. Only a new nonce proceeds to all current sending guards.
    if(mode==="send"){const previous=consumed();if(previous)return previous;}
    if(!routeOK())return blocked("SDK_OFFICIAL_WORKSPACE_REQUIRED");
    if(mode==="outcome")return consumed()||blocked("SDK_SEND_OUTCOME_NOT_FOUND");
    const profile=cfg.profile;
    if(!profile||profile.verified!==true||profile.reader!=="douyin_native_mst_v1")
        return blocked("SDK_PROFILE_UNVERIFIED");
    const approved=profile.read_only===false&&profile.allow_send===true&&profile.send_protocol==="native_sdk_v1";
    if((mode==="send"||mode==="preflight")&&!approved)return blocked("SDK_SEND_NOT_APPROVED");
    const leaseOK=()=>payload&&typeof payload.nonce==="string"&&/^[0-9a-f]{32}$/.test(payload.nonce)&&
        Number.isSafeInteger(cfg.issued_ms)&&Number.isSafeInteger(cfg.expires_ms)&&
        cfg.expires_ms-cfg.issued_ms===(cfg.lease_ms??5000)&&Date.now()>=cfg.issued_ms-1000&&Date.now()<=cfg.expires_ms;
    const fields=["shop_id","operator_id","customer_id","conversation_id"];
    const validId=value=>typeof value==="string"&&value.length>0&&value.length<=256&&
        value===value.trim()&&!/[\x00-\x1f]/.test(value)&&!/^(?:0|null|undefined|unknown|none)$/i.test(value);
    const imageURL=value=>{if(typeof value!=='string'||!value.length||value.length>8192||/[\x00-\x20\x7f]/.test(value))return false;
        try{const u=new URL(value);return u.protocol==='https:'&&!u.username&&!u.password&&!u.hash&&(!u.port||u.port==='443')&&
            ['p3-pigeon-sign.ecombdimg.com','p6-pigeon-sign.ecombdimg.com','p9-pigeon-sign.ecombdimg.com'].includes(u.hostname);}catch(_){return false;}};
    const snapshotIssue=snapshot=>{
        if(!snapshot)return "SNAPSHOT_UNAVAILABLE";
        if(snapshot.schema_version!==1||snapshot.platform!=="douyin")return "SNAPSHOT_INVALID";
        if(snapshot.account_identity_verified!==true||!Array.isArray(snapshot.account_diagnostics)||
            snapshot.account_diagnostics.length||!snapshot.account_state||
            snapshot.account_state.login_expired!==false||snapshot.account_state.network_error!==false)
            return "ACCOUNT_UNVERIFIED";
        if(snapshot.replyable!==true||snapshot.at_latest!==true||snapshot.render_pending!==false||
            snapshot.composer_empty!==true||snapshot.attachments_present!==false||snapshot.send_enabled!==true)
            return "PAGE_NOT_READY";
        if(snapshot.adapter_verified!==true||!Array.isArray(snapshot.diagnostics)||snapshot.diagnostics.length||
            !snapshot.identity||!fields.every(field=>validId(snapshot.identity[field])))return "SNAPSHOT_INVALID";
        const baseline=snapshot.baseline,latest=snapshot.latest_message,inbound=snapshot.latest_inbound;
        const inputKindOK=!!(baseline&&latest&&inbound&&(
            latest.kind==='text'&&inbound.kind==='text'&&baseline.latest_inbound_kind==='text'||
            cfg.profile.sdk_target&&snapshot.observation_source==='native_sdk_target'&&latest.kind==='image'&&inbound.kind==='image'&&
            latest.text==='[图片]'&&inbound.text==='[图片]'&&baseline.latest_inbound_kind==='image'&&imageURL(latest.image_url)&&
            latest.image_url===inbound.image_url&&baseline.latest_inbound_image_url===latest.image_url));
        const ignored=baseline&&baseline.ignored_notification_tail_ids;
        const nativeTail=!!(cfg.profile.sdk_target&&snapshot.observation_source==='native_sdk_target'&&
            baseline&&Array.isArray(ignored)&&Array.isArray(baseline.model_message_ids)&&
            ignored.length<baseline.model_message_ids.length&&ignored.every(validId)&&
            JSON.stringify(ignored)===JSON.stringify(baseline.model_message_ids.slice(baseline.model_message_ids.length-ignored.length))&&
            baseline.business_tail_server_id===baseline.model_message_ids[baseline.model_message_ids.length-ignored.length-1]&&
            latest&&latest.message_id===baseline.business_tail_server_id);
        if(!baseline||typeof baseline.document_epoch!=="string"||!baseline.document_epoch||baseline.document_epoch.length>128||
            !Array.isArray(baseline.model_message_ids)||!baseline.model_message_ids.length||baseline.model_message_ids.length>1000||
            !baseline.model_message_ids.every(validId)||new Set(baseline.model_message_ids).size!==baseline.model_message_ids.length||
            baseline.model_count!==baseline.model_message_ids.length||baseline.tail_server_id!==baseline.model_message_ids.at(-1)||
            !latest||!inbound||(!nativeTail&&latest.message_id!==baseline.tail_server_id))return "BASELINE_INVALID";
        // 官方预警权威收尾（reader 的 official_pending_reply 形态标记）：尾部
        // 是商家/平台侧消息、最后买家消息带文本。仅放宽「买家消息在尾部 +
        // text/image 形态 + 与尾同文」的形状校验；live 与 expected 的 baseline
        // 仍由 snapshotChange 全量比较，普通回复（买家尾）走原有严格路径。
        const signoff=snapshot.official_pending_reply===true;
        if((!signoff&&inbound.message_id!==latest.message_id)||
            inbound.direction!=="inbound"||
            (!signoff&&latest.direction!=="inbound")||
            (!inputKindOK&&!(signoff&&typeof latest.text==="string"&&latest.text.length<=20000))||
            inbound.conversation_id!==snapshot.identity.conversation_id||latest.conversation_id!==snapshot.identity.conversation_id||
            inbound.id_kind!=="platform"||latest.id_kind!=="platform"||typeof inbound.text!=="string"||!inbound.text.trim()||
            inbound.text.length>20000||
            (!signoff&&latest.text!==inbound.text)||baseline.latest_message_id!==latest.message_id||
            baseline.latest_inbound_id!==inbound.message_id||baseline.latest_inbound_text!==inbound.text||
            (!signoff&&baseline.latest_inbound_kind!==latest.kind))return "SOURCE_INVALID";
        return "";
    };
    const snapshotChange=(current,expected)=>{
        const issue=snapshotIssue(current);
        if(issue)return issue;
        if(snapshotIssue(expected))return "EXPECTED_INVALID";
        if(current.identity.shop_id!==expected.identity.shop_id||current.identity.operator_id!==expected.identity.operator_id)
            return "ACCOUNT_CHANGED";
        if(current.identity.customer_id!==expected.identity.customer_id||
            current.identity.conversation_id!==expected.identity.conversation_id)return "CONVERSATION_CHANGED";
        const before=expected.baseline,after=current.baseline;
        if(before.document_epoch!==after.document_epoch)return "DOCUMENT_CHANGED";
        if(["latest_message_id","latest_inbound_id","latest_inbound_text","latest_inbound_kind"]
            .some(field=>before[field]!==after[field])||
            (before.latest_inbound_image_url||'')!==(after.latest_inbound_image_url||''))return "SOURCE_CHANGED";
        if(before.model_count!==after.model_count||before.tail_server_id!==after.tail_server_id||
            JSON.stringify(before.model_message_ids)!==JSON.stringify(after.model_message_ids))return "MODEL_CHANGED";
        return "";
    };
    const snapshot=()=>{
        const readConfig=mode==="preflight"?{...cfg,suppress_history_requests:true}:cfg;
        try{return typeof readSnapshot==="function"?readSnapshot(readConfig,"snapshot"):null;}catch(_){return null;}
    };
    const contextBlock=(stage,detail)=>detail?{
        ...blocked("SDK_SEND_CONTEXT_CHANGED"),context_stage:stage,context_detail:detail
    }:null;
    // Emit this binding only on the owned path before discovery, nonce reservation
    // and both platform calls. A consumed or unreadable nonce cannot be certified.
    const initializingResult=(issue,live)=>{
        const result=blocked(issue);
        if(issue!=="SDK_INITIALIZATION_PENDING")return result;
        result.dispatch_nonce=payload.nonce;
        if(mode==="preflight")return result;
        const state=descriptor(window,key);
        if(state.kind!=="missing"){
            if(state.kind!=="data")return result;
            const version=descriptor(state.value,"version"),entries=descriptor(state.value,"records");
            const retired=descriptor(state.value,"retired_through_ms");
            if(version.value!==1||entries.kind!=="data"||(retired.kind!=="missing"&&
                (retired.kind!=="data"||!Number.isSafeInteger(retired.value)||retired.value<0||retired.value>=cfg.issued_ms)))return result;
            try{if(Map.prototype.has.call(entries.value,payload.nonce))return result;}catch(_){return result;}
        }
        const {shop_id,operator_id,customer_id,conversation_id}=live.identity;
        result.before_sdk_call={shop_id,operator_id,customer_id,conversation_id,
            document_epoch:live.baseline.document_epoch,source_message_id:live.latest_inbound.message_id};
        return result;
    };
    if(mode==="preflight"){
        if(!leaseOK())return blocked("SDK_SEND_LEASE_EXPIRED");
        const live=snapshot(),expected=payload.expected,target=profile.sdk_target;
        const change=snapshotChange(live,expected);
        if(change==="PAGE_NOT_READY"&&target&&!snapshotIssue(expected)&&
            live.observation_source==="native_sdk_target"&&live.render_pending===true&&
            live.diagnostics?.length===1&&live.diagnostics[0]==="SDK_TARGET_HISTORY_LOADING"&&
            live.identity?.shop_id===target.shop_id&&live.identity.operator_id===target.operator_id&&
            expected.identity.shop_id===target.shop_id&&expected.identity.operator_id===target.operator_id&&
            expected.identity.customer_id===target.buyer_id&&expected.identity.conversation_id===target.conversation_id&&
            expected.baseline.document_epoch===target.document_epoch&&expected.latest_inbound.message_id===target.source_message_id)
            return {...contextBlock("BEFORE_DISCOVERY","TARGET_HISTORY_LOADING"),dispatch_nonce:payload.nonce};
        if(change)return contextBlock("BEFORE_DISCOVERY",change);
        const initIssue=initializationIssue();if(initIssue)return initializingResult(initIssue,live);
        return {...response("READY","SDK_SEND_PREFLIGHT_READY"),dispatch_nonce:payload.nonce};
    }
    if(mode==="send") {
        if(!leaseOK())return blocked("SDK_SEND_LEASE_EXPIRED");
        if(typeof candidate!=="string"||!candidate.trim()||candidate.length>800||candidate.includes("\u0000"))
            return blocked("SDK_SEND_TEXT_INVALID");
        const live=snapshot(),context=contextBlock("BEFORE_DISCOVERY",snapshotChange(live,payload.expected));
        if(context)return context;
        const initIssue=initializationIssue();if(initIssue)return initializingResult(initIssue,live);
    }
    const LIMIT={objects:600,members:5000,entries:300,keys:160,depth:3,prototype:4,candidates:8};
    const scan={objects:0,data_members:0,map_entries:0,accessors_rejected:0,budget_exhausted:false};
    let opaque=false;
    const seen=new Set(),owners=new Map();
    const own=(value,key)=>{
        const found=descriptor(value,key);
        if(found.kind==="accessor")scan.accessors_rejected++;
        if(found.kind==="opaque")opaque=true;
        return found;
    };
    const methodInfo=(value,name)=>{
        let current=value;
        for(let depth=0;object(current)&&depth<=LIMIT.prototype;depth++) {
            const found=own(current,name);
            // An accessor shadows a prototype method; never look through it.
            if(found.kind!=="missing"){
                if(found.kind!=="data"||typeof found.value!=="function")return null;
                const length=own(found.value,"length");
                return {fn:found.value,prototype_depth:depth,argument_count:length.kind==="data"&&
                    Number.isSafeInteger(length.value)&&length.value>=0&&length.value<=64?length.value:null};
            }
            if(depth===LIMIT.prototype)break;
            try{current=Object.getPrototypeOf(current);}catch(_){opaque=true;return null;}
        }
        return null;
    };
    const method=(value,name)=>{const found=methodInfo(value,name);return found?found.fn:null;};
    // 2026-11-19 飞鸽前端升级：sendText 4→5 参（新增引用消息 o 与尾参 i，
    // 现有 3 参调用 [conversation_id, text, ext] 在新签名下兼容——o/i 均可
    // 省略：`null==o?void 0:o.referenceMessageOrServerId`）、sendImage 6→7
    // 参（尾参 pigeonBizType）。arity 改为候选白名单，兼容新旧两版。
    const CONTEXT_SHAPE={sendText:[4,5],checkCanSendMessage:1,sendTextByRobot:3,pullMessagesByConversationId:1,sendImage:[6,7]};
    const arityOK=(found,arity)=>Array.isArray(arity)
        ?arity.includes(found.argument_count):found.argument_count===arity;
    const nativeContext=()=>{
        let value=window;
        for(const field of CONTEXT_PATH){
            const part=own(value,field);
            if(part.kind==="missing")return {state:"missing"};
            if(part.kind!=="data"||!object(part.value))return {state:"invalid",reason:"SDK_NATIVE_CONTEXT_PATH_UNVERIFIED"};
            value=part.value;
        }
        if(typeof value==="function")return {state:"invalid",reason:"SDK_NATIVE_CONTEXT_INSTANCE_REQUIRED"};
        const constructor=own(value,"constructor");
        if(constructor.kind==="data"&&typeof constructor.value==="function"){
            const prototype=own(constructor.value,"prototype");
            if(prototype.kind==="data"&&prototype.value===value)
                return {state:"invalid",reason:"SDK_NATIVE_CONTEXT_INSTANCE_REQUIRED"};
        }
        const methods={},shape={};
        for(const [name,arity]of Object.entries(CONTEXT_SHAPE)){
            const found=methodInfo(value,name);
            if(!found||!arityOK(found,arity)||found.prototype_depth!==1)
                return {state:"invalid",reason:"SDK_NATIVE_CONTEXT_SHAPE_CHANGED"};
            methods[name]=found.fn;shape[name]={argument_count:found.argument_count,prototype_depth:found.prototype_depth};
        }
        return {state:"ready",owner:value,methods,shape};
    };
    const inspect=(value,depth)=>{
        if(!object(value)||seen.has(value))return;
        if(scan.objects>=LIMIT.objects){scan.budget_exhausted=true;return;}
        seen.add(value);scan.objects++;
        const send=method(value,"sendText");
        if(send&&["checkCanSendMessage","sendTextByRobot","sendImage","pullMessagesByConversationId"].some(name=>method(value,name))) {
            if(owners.size>=LIMIT.candidates)scan.budget_exhausted=true;
            else owners.set(value,{send,check:method(value,"checkCanSendMessage")});
        }
        let keys;
        try{keys=Object.getOwnPropertyNames(value);}catch(_){opaque=true;return;}
        if(keys.length>LIMIT.keys)scan.budget_exhausted=true;
        for(const key of keys.slice(0,LIMIT.keys)) {
            if(!/im|pigeon|message|service|sdk|instance|model/i.test(key)||/cookie|token|secret|password|credential/i.test(key))continue;
            if(scan.data_members>=LIMIT.members){scan.budget_exhausted=true;break;}
            const item=own(value,key);
            if(item.kind!=="data")continue;
            scan.data_members++;
            if(depth<LIMIT.depth)inspect(item.value,depth+1);
        }
    };
    const instanceMap=value=>{
        if(!object(value))return;
        let native=false;
        try{Map.prototype.has.call(value,null);native=true;}catch(_){}
        if(native) {
            let index=0;
            for(const entry of Map.prototype.entries.call(value)) {
                if(index++>=LIMIT.entries){scan.budget_exhausted=true;break;}
                scan.map_entries++;inspect(entry[1],0);
            }
        }else{
            let keys;
            try{keys=Object.getOwnPropertyNames(value);}catch(_){opaque=true;return;}
            if(keys.length>LIMIT.entries)scan.budget_exhausted=true;
            for(const key of keys.slice(0,LIMIT.entries)) {
                const item=own(value,key);
                if(item.kind==="data"){scan.map_entries++;inspect(item.value,0);}
            }
        }
    };
    const preferred=nativeContext();
    if(mode==="send"&&preferred.state!=="ready")return blocked("SDK_NATIVE_CONTEXT_REQUIRED");
    if(preferred.state==="ready")owners.set(preferred.owner,{send:preferred.methods.sendText,
        check:preferred.methods.checkCanSendMessage,methods:preferred.methods,shape:preferred.shape});
    // Loaded-root compatibility is diagnostic only. Its wrappers do not have
    // the observed native-context instance's verified positional contract.
    else if(mode==="probe"&&preferred.state==="missing")try{
        const mera=own(window,"Mera");
        if(mera.kind==="data") {
            const master=own(mera.value,"meraMaster"),instances=own(mera.value,"instanceMap");
            if(master.kind==="data")inspect(master.value,0);
            if(instances.kind==="data")instanceMap(instances.value);
        }
        for(const name of ["pigeonIMSDK","__pigeonIMSDK","im"]) {
            const root=own(window,name);
            if(root.kind==="data")inspect(root.value,0);
        }
    }catch(_){opaque=true;}
    const issue=(preferred.state==="ready"?initializationIssue():"")||(preferred.state==="invalid"?preferred.reason:scan.budget_exhausted?"SDK_DISCOVERY_BUDGET_EXHAUSTED":opaque?"SDK_DISCOVERY_UNVERIFIED":
        owners.size>1?"SDK_MULTIPLE_SERVICE_OWNERS":owners.size===0?"SDK_MODERN_SERVICE_NOT_FOUND":"");
    if(mode==="probe")return {schema_version:1,platform:"douyin",readonly:true,capability_only:true,
        values_redacted:true,available:!issue&&preferred.state==="ready",
        send_approved:approved&&!issue&&preferred.state==="ready",candidate_count:owners.size,
        source:preferred.state==="ready"?"native_context_im":preferred.state==="missing"?"known_loaded_roots":"none",
        native_context_state:preferred.state,method_shapes:preferred.shape||{},scan,
        diagnostics:preferred.state==="ready"?(issue?[issue]:[]):Array.from(new Set([...(issue?[issue]:[]),"SDK_NATIVE_CONTEXT_REQUIRED"]))};
    if(issue)return blocked(issue);
    if(!leaseOK())return blocked("SDK_SEND_LEASE_EXPIRED");
    const afterDiscovery=contextBlock("AFTER_DISCOVERY",routeOK()?snapshotChange(snapshot(),payload.expected):"ROUTE_CHANGED");
    if(afterDiscovery)return afterDiscovery;
    const [owner,resolved]=owners.entries().next().value;
    const serviceUnchanged=()=>{
        const current=nativeContext();
        return current.state==="ready"&&current.owner===owner&&!initializationIssue()&&
            Object.keys(CONTEXT_SHAPE).every(name=>current.methods[name]===resolved.methods[name]);
    };
    if(!serviceUnchanged())
        return blocked("SDK_SERVICE_CHANGED");
    let state=descriptor(window,key);
    if(state.kind==="missing") {
        try{
            Object.defineProperty(window,key,{value:{version:1,records:new Map()},writable:false,enumerable:false,configurable:false});
            state=descriptor(window,key);
        }catch(_){return blocked("SDK_NONCE_STATE_UNAVAILABLE");}
    }
    const version=state.kind==="data"?descriptor(state.value,"version"):{kind:"missing"};
    const entries=state.kind==="data"?descriptor(state.value,"records"):{kind:"missing"};
    if(version.kind!=="data"||version.value!==1||entries.kind!=="data")
        return blocked("SDK_NONCE_STATE_UNAVAILABLE");
    const records=entries.value;
    try{Map.prototype.has.call(records,null);}catch(_){return blocked("SDK_NONCE_STATE_UNAVAILABLE");}
    const beforeNonce=contextBlock("BEFORE_NONCE",routeOK()?snapshotChange(snapshot(),payload.expected):"ROUTE_CHANGED");
    if(beforeNonce)return beforeNonce;
    if(!serviceUnchanged())return blocked("SDK_SERVICE_CHANGED");
    if(!leaseOK())return blocked("SDK_SEND_LEASE_EXPIRED");
    const previous=consumed();if(previous)return previous;
    const retirement=descriptor(state.value,"retired_through_ms");
    let retiredThrough=retirement.kind==="missing"?0:retirement.value;
    if(!Number.isSafeInteger(retiredThrough)||retiredThrough<0)return blocked("SDK_NONCE_STATE_UNAVAILABLE");
    if(cfg.issued_ms<=retiredThrough)return blocked("SDK_SEND_LEASE_EXPIRED");
    const recordCount=Reflect.apply(Object.getOwnPropertyDescriptor(Map.prototype,"size").get,records,[]);
    if(recordCount>=nonceLimit){
        const cutoff=Date.now()-receiptRetentionMs, expired=[];
        for(const [nonce,record] of Map.prototype.entries.call(records)){
            const expiry=descriptor(record,"expires_ms");
            if(expiry.kind!=="data"||!Number.isSafeInteger(expiry.value)||expiry.value<=0||expiry.value>cutoff)continue;
            retiredThrough=Math.max(retiredThrough,expiry.value);
            expired.push(nonce);
        }
        if(!expired.length)return blocked("SDK_NONCE_BUDGET_EXHAUSTED");
        // Reject retired leases even if the wall clock later moves backwards.
        try{Object.defineProperty(state.value,"retired_through_ms",{value:retiredThrough,writable:true});}
        catch(_){return blocked("SDK_NONCE_STATE_UNAVAILABLE");}
        for(const nonce of expired)Map.prototype.delete.call(records,nonce);
        if(cfg.issued_ms<=retiredThrough||!leaseOK())return blocked("SDK_SEND_LEASE_EXPIRED");
    }
    // Consume before either application call. Reentrancy, exceptions, missing
    // callback and Promise rejection cannot turn this into another send.
    const record={status:"SENT_UNVERIFIED",expires_ms:cfg.expires_ms};
    Map.prototype.set.call(records,payload.nonce,record);
    if(resolved.check) {
        try{
            const checkOutcome=Reflect.apply(resolved.check,owner,[payload.expected.identity.conversation_id]);
            if(checkOutcome===false) {
                record.status="BLOCKED";return blocked("SDK_CONVERSATION_NOT_SENDABLE");
            }
            if(checkOutcome!==true) {
                try{Promise.prototype.then.call(checkOutcome,()=>undefined,()=>undefined);}catch(_){}
                return response("SENT_UNVERIFIED","SDK_CHECK_UNVERIFIED");
            }
        }catch(_){return response("SENT_UNVERIFIED","SDK_CHECK_UNCERTAIN");}
        const contextIssue=!leaseOK()?"LEASE_EXPIRED":!routeOK()?"ROUTE_CHANGED":snapshotChange(snapshot(),payload.expected);
        if(contextIssue)return {...response("SENT_UNVERIFIED","SDK_CONTEXT_CHANGED_AFTER_CHECK"),
            context_stage:"AFTER_PLATFORM_CHECK",context_detail:contextIssue};
        if(!serviceUnchanged())
            return response("SENT_UNVERIFIED","SDK_SERVICE_CHANGED_AFTER_CHECK");
    }
    try{
        const outcome=Reflect.apply(resolved.send,owner,[payload.expected.identity.conversation_id,candidate,{}]);
        // Qt's synchronous callback cannot await delivery. Only attach native
        // Promise handlers, never arbitrary thenables. Only the known fields
        // of the returned native message are read for independent history
        // correlation. The native result by itself leaves delivery unverified.
        try{
            Promise.prototype.then.call(outcome,
                value=>{
                    record.sdk_outcome="fulfilled";
                    try{
                        const target=payload.expected.identity, id=value?.serverId;
                        if(validId(id)&&value.conversationId===target.conversation_id&&value.sender===target.operator_id&&
                            value.content===candidate&&value.isFakeMessage===false&&
                            !payload.expected.baseline.model_message_ids.includes(id))
                            record.sdk_receipt_id=id;
                    }catch(_){/* A different SDK result shape carries no receipt. */}
                },
                ()=>{record.sdk_outcome="rejected";});
            record.sdk_outcome="pending";
        }catch(_){}
        return response("SENT_UNVERIFIED","SDK_SEND_DISPATCHED");
    }catch(_){return response("SENT_UNVERIFIED","SDK_SEND_UNCERTAIN");}
}
