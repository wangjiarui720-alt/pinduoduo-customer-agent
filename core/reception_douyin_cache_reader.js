/* Loaded-cache observations only. No DOM, application getters/methods or sender. */
(function (opts) {
    if (opts !== undefined) return readPersistent(opts);
    return (function () {
    "use strict";
    const LIMIT = {groups:32, messages:32, operations:20000, symbols:8, map_count:1000000};
    const result = {schema_version:1, platform:"douyin", source:"loaded_cache_current_model",
        readonly:true, status:"UNVERIFIED", cache_initialization_ready:false,
        total_groups:null, groups:[], truncated:false, diagnostics:[]};
    const HAS = Map.prototype.has, GET = Map.prototype.get, ENTRIES = Map.prototype.entries;
    const SIZE = Object.getOwnPropertyDescriptor(Map.prototype,"size").get;
    const NEXT = Object.getPrototypeOf(ENTRIES.call(new Map())).next;
    const EXHAUSTED = {};
    let operations = 0, validMessages = 0;
    const object = value => value !== null && typeof value === "object";
    const warn = code => { if (!result.diagnostics.includes(code)) result.diagnostics.push(code); };
    const partial = code => { result.truncated = true; warn(code); };
    const step = () => {
        if (operations >= LIMIT.operations) {
            partial("CACHE_OPERATION_BUDGET_EXCEEDED"); throw EXHAUSTED;
        }
        operations++;
    };
    const own = (value,key) => {
        if (!object(value)) return {ok:false};
        step();
        try {
            const descriptor = Object.getOwnPropertyDescriptor(value,key);
            return descriptor && Object.prototype.hasOwnProperty.call(descriptor,"value") ?
                {ok:true,value:descriptor.value} : {ok:false};
        } catch (_) { partial("CACHE_FIELD_UNVERIFIED"); return {ok:false}; }
    };
    const path = (value,keys) => {
        for (let index=0; index<keys.length; index++) {
            const next = own(value,keys[index]);
            if (!next.ok) return undefined;
            value = next.value;
        }
        return value;
    };
    const strictId = value => typeof value === "string" && value.length > 0 && value.length <= 256 &&
        value === value.trim() && !/[\x00-\x1f\x7f]/.test(value) &&
        !/^(?:0|-1|none|null|undefined|unknown)$/i.test(value);
    const has = (map,key) => { step(); return HAS.call(map,key); };
    const get = (map,key) => { step(); return GET.call(map,key); };
    const unwrap = entry => {
        const wrapper = own(entry,"value_");
        return wrapper.ok ? own(wrapper.value,"storedValue") : {ok:false};
    };
    const administration = model => {
        if (!object(model)) return undefined;
        step();
        let symbols;
        try { symbols = Object.getOwnPropertySymbols(model); }
        catch (_) { partial("CACHE_FIELD_UNVERIFIED"); return undefined; }
        if (symbols.length > LIMIT.symbols) { partial("CACHE_SYMBOL_BUDGET_EXCEEDED"); return undefined; }
        let found, count=0;
        for (let index=0; index<symbols.length; index++) {
            if (/mobx/i.test(Symbol.prototype.toString.call(symbols[index]))) { found=symbols[index]; count++; }
        }
        if (count !== 1) return undefined;
        const values = path(model,[found,"values_"]);
        try { has(values,null); return values; } catch (error) { if (error === EXHAUSTED) throw error; }
        return undefined;
    };
    const fromValues = (values,key) => values && has(values,key) ? unwrap(get(values,key)) : {ok:false};
    const field = (model,key) => fromValues(administration(model),key);
    const nativeMap = value => {
        try { has(value,null); return value; } catch (error) { if (error === EXHAUSTED) throw error; }
        const backing = own(value,"data_");
        if (backing.ok) {
            try { has(backing.value,null); return backing.value; } catch (error) { if (error === EXHAUSTED) throw error; }
        }
        return undefined;
    };
    const size = map => {
        step();
        const count = SIZE.call(map);
        if (!Number.isSafeInteger(count) || count < 0 || count > LIMIT.map_count) {
            partial("CACHE_FIELD_UNVERIFIED"); return null;
        }
        return count;
    };
    const next = iterator => { step(); return NEXT.call(iterator); };
    const ready = info => {
        const values = administration(info);
        return fromValues(values,"isInitPulling").value === false &&
            fromValues(values,"isPullingConversations").value === false;
    };
    const finish = () => {
        if (!validMessages) { warn("CACHE_NO_CURRENT_MESSAGES"); result.status="UNVERIFIED"; }
        else result.status = result.truncated ? "CACHE_PARTIAL" : "CACHE_READ";
        return result;
    };
    try {
        if (location.protocol !== "https:" || location.hostname !== "im.jinritemai.com" ||
            (location.port && location.port !== "443") ||
            location.pathname.replace(/\/$/,"") !== "/pc_seller_v2/main/workspace") {
            warn("OFFICIAL_WORKSPACE_REQUIRED"); return result;
        }
        const root = path(window,["__monaGlobalStore","data","initContextData","Store","instance"]);
        const info = field(root,"conversationsInfo");
        if (!info.ok || !ready(info.value)) { warn("CACHE_NOT_READY"); return result; }
        result.cache_initialization_ready = true;
        const groupField = field(info.value,"messagesByConversationId");
        const groupMap = groupField.ok ? nativeMap(groupField.value) : undefined;
        if (!groupMap) { partial("CACHE_MAP_UNAVAILABLE"); return result; }
        result.total_groups = size(groupMap);
        if (result.total_groups === null) return result;
        if (result.total_groups > LIMIT.groups) partial("CACHE_SAMPLE_TRUNCATED");
        const groups = ENTRIES.call(groupMap);
        for (let groupIndex=0; groupIndex<Math.min(result.total_groups,LIMIT.groups); groupIndex++) {
            const item = next(groups);
            if (item.done) { partial("CACHE_FIELD_UNVERIFIED"); break; }
            const groupKey = item.value[0], model = unwrap(item.value[1]);
            if (!strictId(groupKey) || !model.ok) { partial("CACHE_FIELD_UNVERIFIED"); continue; }
            const mapField = field(model.value,"map");
            const messageMap = mapField.ok ? nativeMap(mapField.value) : undefined;
            if (!messageMap) { partial("CACHE_MAP_UNAVAILABLE"); continue; }
            const count = size(messageMap);
            if (count === null) continue;
            const group = {conversation_id:groupKey, total_messages:count, messages:[], truncated:false};
            result.groups.push(group);
            if (count > LIMIT.messages) { group.truncated=true; partial("CACHE_SAMPLE_TRUNCATED"); }
            const messages = ENTRIES.call(messageMap);
            for (let messageIndex=0; messageIndex<Math.min(count,LIMIT.messages); messageIndex++) {
                const item = next(messages);
                if (item.done) { group.truncated=true; partial("CACHE_FIELD_UNVERIFIED"); break; }
                // The native message-map key is a cache locator, never an ID source.
                const current = unwrap(item.value[1]);
                const values = current.ok ? administration(current.value) : undefined;
                const server = fromValues(values,"serverId"), conversation = fromValues(values,"conversationId");
                if (!server.ok || !conversation.ok || !strictId(server.value) || !strictId(conversation.value)) {
                    group.truncated=true; partial("CACHE_FIELD_UNVERIFIED"); continue;
                }
                if (conversation.value !== groupKey) {
                    group.truncated=true; partial("CACHE_CONVERSATION_CONFLICT"); continue;
                }
                group.messages.push({observed_server_id:server.value, conversation_id:conversation.value});
                validMessages++;
            }
            if (size(messageMap) !== count) { group.truncated=true; partial("CACHE_FIELD_UNVERIFIED"); }
        }
        const currentRoot = path(window,["__monaGlobalStore","data","initContextData","Store","instance"]);
        const currentInfo = field(currentRoot,"conversationsInfo");
        const currentGroups = currentInfo.ok ? field(currentInfo.value,"messagesByConversationId") : {ok:false};
        if (currentRoot !== root || !currentInfo.ok || currentInfo.value !== info.value ||
            !currentGroups.ok || currentGroups.value !== groupField.value || size(groupMap) !== result.total_groups) {
            result.groups=[]; validMessages=0; partial("CACHE_FIELD_UNVERIFIED");
        }
        if (!currentInfo.ok || !ready(currentInfo.value)) {
            result.cache_initialization_ready=false; result.groups=[]; validMessages=0;
            partial("CACHE_NOT_READY");
        }
    } catch (error) {
        result.truncated=true;
        if (result.groups.length) result.groups[result.groups.length-1].truncated=true;
        if (error !== EXHAUSTED) warn("CACHE_READ_FAILED");
    }
    return finish();
    })();

    function readPersistent(options) {
        "use strict";
        const SLOT="__duoduo_readonly_cache_cursor_v1__", BRAND="duoduo-cache-cursor-v1";
        const LIMIT={groups:32,messages:32,operations:20000,symbols:8,map_count:1000000};
        const MAX_INDEX=2147483647, MAX_MESSAGES=1000000000000;
        const result={schema_version:2,platform:"douyin",source:"loaded_cache_current_model",readonly:true,
            status:"UNVERIFIED",cache_initialization_ready:false,total_groups:null,groups:[],truncated:false,
            diagnostics:[],scan:{schema_version:1,persistent:true,pass_index:1,batch_index:1,
                groups_target:0,groups_started:0,groups_finished:0,messages_examined:0,
                pending_groups:0,finished:false,reset:false}};
        const HAS=Map.prototype.has, GET=Map.prototype.get, ENTRIES=Map.prototype.entries;
        const SIZE=Object.getOwnPropertyDescriptor(Map.prototype,"size").get;
        const NEXT=Object.getPrototypeOf(ENTRIES.call(new Map())).next;
        const EXHAUSTED={}, BAD_CURSOR={}, SOURCE_CHANGED={};
        let operations=0, state, reset=false, completeBatch=false, finalizing=false;
        const processedPrefix=[];
        const object=value=>value!==null&&typeof value==="object";
        const integer=(value,max)=>Number.isSafeInteger(value)&&value>=0&&value<=max;
        const warn=code=>{if(!result.diagnostics.includes(code))result.diagnostics.push(code);};
        const partial=code=>{result.truncated=true;warn(code);};
        const step=()=>{
            const bound=finalizing?LIMIT.operations:LIMIT.operations-Math.min(256,Math.floor(LIMIT.operations/4));
            if(operations>=bound){partial("CACHE_OPERATION_BUDGET_EXCEEDED");throw EXHAUSTED;}operations++;
        };
        const itemBudget=()=>{
            const bound=LIMIT.operations-Math.min(256,Math.floor(LIMIT.operations/4));
            // A fixed group/message read uses fewer than 64 counted operations.
            // Stop before NEXT, so an unfinished item cannot disappear between polls.
            if(bound-operations<64){partial("CACHE_OPERATION_BUDGET_EXCEEDED");throw EXHAUSTED;}
        };
        const own=(value,key)=>{
            if(!object(value))return {ok:false};step();
            try{const d=Object.getOwnPropertyDescriptor(value,key);
                return d&&Object.prototype.hasOwnProperty.call(d,"value")?{ok:true,value:d.value}:{ok:false};
            }catch(_){return {ok:false};}
        };
        const value=(item,key)=>own(item,key).value;
        const path=(item,keys)=>{for(let i=0;i<keys.length;i++)item=value(item,keys[i]);return item;};
        const id=item=>typeof item==="string"&&item.length>0&&item.length<=256&&item===item.trim()&&
            !/[\x00-\x1f\x7f]/.test(item)&&!/^(?:0|-1|none|null|undefined|unknown)$/i.test(item);
        const has=(map,key)=>{step();return HAS.call(map,key);};
        const get=(map,key)=>{step();return GET.call(map,key);};
        const unwrap=entry=>{const node=own(entry,"value_");return node.ok?own(node.value,"storedValue"):{ok:false};};
        const admin=model=>{
            if(!object(model))return undefined;step();
            let symbols;try{symbols=Object.getOwnPropertySymbols(model);}catch(_){return undefined;}
            if(symbols.length>LIMIT.symbols){partial("CACHE_SYMBOL_BUDGET_EXCEEDED");return undefined;}
            let key,count=0;for(let i=0;i<symbols.length;i++)if(/mobx/i.test(Symbol.prototype.toString.call(symbols[i]))){key=symbols[i];count++;}
            if(count!==1)return undefined;
            const values=path(model,[key,"values_"]);
            try{has(values,null);return values;}catch(error){if(error===EXHAUSTED)throw error;return undefined;}
        };
        const fromValues=(values,key)=>values&&has(values,key)?unwrap(get(values,key)):{ok:false};
        const field=(model,key)=>fromValues(admin(model),key);
        const nativeMap=item=>{
            try{has(item,null);return item;}catch(error){if(error===EXHAUSTED)throw error;}
            const backing=own(item,"data_");if(backing.ok)try{has(backing.value,null);return backing.value;}catch(error){if(error===EXHAUSTED)throw error;}
            return undefined;
        };
        const size=map=>{step();const count=SIZE.call(map);if(!integer(count,LIMIT.map_count))throw SOURCE_CHANGED;return count;};
        // Only this captured native intrinsic advances our iterators. Never read state.next.
        const next=iterator=>{step();try{return NEXT.call(iterator);}catch(_){throw BAD_CURSOR;}};
        const initialized=info=>{const values=admin(info);return fromValues(values,"isInitPulling").value===false&&
            fromValues(values,"isPullingConversations").value===false;};
        const scan=()=>{
            if(!state)return;
            result.scan={schema_version:1,persistent:true,pass_index:Math.max(1,state.passIndex),
                batch_index:Math.max(1,state.batchIndex),groups_target:state.target,
                groups_started:state.started,groups_finished:state.finished,messages_examined:state.examined,
                pending_groups:state.active.length,finished:state.hasPass&&!state.needsReset&&
                    state.started===state.target&&state.active.length===0,reset};
        };
        const fail=code=>{result.status="UNVERIFIED";result.groups=[];partial(code);scan();return result;};
        const source=()=>{
            const root=path(window,["__monaGlobalStore","data","initContextData","Store","instance"]);
            const info=field(root,"conversationsInfo");
            if(!info.ok||!initialized(info.value))return null;
            const groups=field(info.value,"messagesByConversationId");
            const map=groups.ok?nativeMap(groups.value):undefined;
            return map?{root,info:info.value,groups:groups.value,map}:null;
        };
        const sameSource=current=>current&&current.root===state.root&&current.info===state.info&&
            current.groups===state.groups&&current.map===state.map;
        const validate=current=>{
            const expected={brand:"string",token:"string",passIndex:"number",batchIndex:"number",hasPass:"boolean",
                needsReset:"boolean",root:"object",info:"object",groups:"object",map:"object",outer:"object",
                remaining:"number",target:"number",started:"number",finished:"number",examined:"number",active:"object"};
            const row={};for(const key of Object.keys(expected)){
                const d=own(current,key);if(!d.ok||typeof d.value!==expected[key])return null;row[key]=d.value;
            }
            if(row.brand!==BRAND||row.token!==token||!integer(row.passIndex,MAX_INDEX)||!integer(row.batchIndex,MAX_INDEX)||
                !integer(row.target,LIMIT.map_count)||!integer(row.remaining,LIMIT.map_count)||
                !integer(row.started,row.target)||!integer(row.finished,row.started)||!integer(row.examined,MAX_MESSAGES)||
                !Array.isArray(row.active)||value(row.active,"length")>LIMIT.groups||
                row.started-row.finished!==value(row.active,"length")||row.remaining!==row.target-row.started||
                (row.hasPass&&(!row.passIndex||!object(row.root)||!object(row.info)||!object(row.groups)||!object(row.map)||!object(row.outer))))return null;
            const keys=new Set();
            for(let i=0;i<row.active.length;i++){
                const cursor=value(row.active,String(i));if(!object(cursor))return null;
                const key=value(cursor,"key"),model=value(cursor,"model"),map=value(cursor,"map"),iterator=value(cursor,"iterator");
                const initial=value(cursor,"initial"),remaining=value(cursor,"remaining"),dirty=value(cursor,"dirty"),chunk=value(cursor,"chunk");
                if(!id(key)||keys.has(key)||!object(model)||!object(map)||!object(iterator)||
                    !integer(initial,LIMIT.map_count)||!integer(remaining,initial)||!integer(chunk,Math.min(LIMIT.messages,remaining))||
                    typeof dirty!=="boolean")return null;
                keys.add(key);
            }
            return current;
        };
        const begin=(current,isReset)=>{
            if(state.passIndex>=MAX_INDEX)throw BAD_CURSOR;
            const target=size(current.map),outer=ENTRIES.call(current.map);
            state.passIndex++;state.hasPass=true;state.needsReset=false;
            state.root=current.root;state.info=current.info;state.groups=current.groups;state.map=current.map;
            state.target=target;state.remaining=target;state.started=0;state.finished=0;state.examined=0;
            state.active=[];state.outer=outer;reset=isReset;
        };
        const activeCurrent=cursor=>{
            if(!has(state.map,cursor.key))return false;
            const group=unwrap(get(state.map,cursor.key));if(!group.ok||group.value!==cursor.model)return false;
            const mapField=field(group.value,"map"),map=mapField.ok?nativeMap(mapField.value):undefined;
            return map===cursor.map;
        };
        let token;
        try{
            token=value(options,"token");const action=value(options,"action");
            if(typeof token!=="string"||!/^[0-9a-f]{32}$/i.test(token)||!["read","cleanup"].includes(action))return fail("CACHE_CURSOR_UNVERIFIED");
            step();const slot=Object.getOwnPropertyDescriptor(window,SLOT);
            if(action==="cleanup"){
                const owned=!!(slot&&Object.prototype.hasOwnProperty.call(slot,"value")&&slot.enumerable===false&&
                    slot.configurable===true&&value(slot.value,"brand")===BRAND&&value(slot.value,"token")===token);
                return {schema_version:1,cleanup_owned:owned?delete window[SLOT]:false};
            }
            if(slot){
                if(!Object.prototype.hasOwnProperty.call(slot,"value")||slot.enumerable!==false||slot.configurable!==true||
                    slot.writable!==false||value(slot.value,"brand")!==BRAND||value(slot.value,"token")!==token)return fail("CACHE_CURSOR_UNVERIFIED");
                state=validate(slot.value);if(!state)return fail("CACHE_CURSOR_UNVERIFIED");
            }else{
                state={brand:BRAND,token,passIndex:0,batchIndex:0,hasPass:false,needsReset:true,
                    root:null,info:null,groups:null,map:null,outer:null,remaining:0,target:0,started:0,finished:0,examined:0,active:[]};
                Object.defineProperty(window,SLOT,{value:state,enumerable:false,configurable:true,writable:false});
            }
            if(state.batchIndex>=MAX_INDEX)throw BAD_CURSOR;state.batchIndex++;
            if(location.protocol!=="https:"||location.hostname!=="im.jinritemai.com"||(location.port&&location.port!=="443")||
                location.pathname.replace(/\/$/,"")!=="/pc_seller_v2/main/workspace"){
                state.needsReset=true;return fail("OFFICIAL_WORKSPACE_REQUIRED");
            }
            const current=source();
            if(!current){state.needsReset=true;return fail("CACHE_NOT_READY");}
            result.cache_initialization_ready=true;
            if(!state.hasPass||state.needsReset||!sameSource(current))begin(current,true);
            else if(state.started===state.target&&state.active.length===0)begin(current,false);
            result.total_groups=size(current.map);
            completeBatch=state.started===0&&state.examined===0;
            let activeIndex=0;
            while(activeIndex<state.active.length){
                const cursor=state.active[activeIndex];
                if(activeCurrent(cursor))activeIndex++;
                else{state.active.splice(activeIndex,1);state.finished++;partial("CACHE_FIELD_UNVERIFIED");}
            }
            let visited=state.active.length;
            const seen=new Set();for(let i=0;i<state.active.length;i++)seen.add(state.active[i].key);
            while(state.remaining>0&&state.active.length<LIMIT.groups&&visited<LIMIT.groups){
                itemBudget();
                const item=next(state.outer);
                if(item.done){state.needsReset=true;return fail("CACHE_FIELD_UNVERIFIED");}
                state.remaining--;state.started++;state.finished++;visited++;
                const key=item.value[0],group=unwrap(item.value[1]);
                if(!id(key)||seen.has(key)||!group.ok){partial("CACHE_FIELD_UNVERIFIED");continue;}
                seen.add(key);
                const mapField=field(group.value,"map"),map=mapField.ok?nativeMap(mapField.value):undefined;
                if(!map){partial("CACHE_FIELD_UNVERIFIED");continue;}
                const initial=size(map);
                state.active.push({key,model:group.value,map,iterator:ENTRIES.call(map),initial,remaining:initial,chunk:0,dirty:false});
                state.finished--;
            }
            let index=0;
            while(index<state.active.length){
                const cursor=state.active[index];
                if(!activeCurrent(cursor)){state.active.splice(index,1);state.finished++;partial("CACHE_FIELD_UNVERIFIED");continue;}
                // V2 total_messages is this cursor's initial traversal quota,
                // not a claim about a live Map size or a complete message list.
                const row={conversation_id:cursor.key,total_messages:cursor.initial,messages:[],
                    truncated:cursor.dirty||cursor.remaining!==cursor.initial||cursor.initial>LIMIT.messages};
                result.groups.push(row);
                if(cursor.chunk===0)cursor.chunk=Math.min(cursor.remaining,LIMIT.messages);
                const quota=cursor.chunk;
                for(let messageIndex=0;messageIndex<quota;messageIndex++){
                    itemBudget();
                    const item=next(cursor.iterator);
                    if(item.done){cursor.remaining=0;cursor.chunk=0;cursor.dirty=true;row.truncated=true;partial("CACHE_SAMPLE_TRUNCATED");break;}
                    cursor.remaining--;cursor.chunk--;state.examined++;
                    const model=unwrap(item.value[1]),values=model.ok?admin(model.value):undefined;
                    const server=fromValues(values,"serverId"),conversation=fromValues(values,"conversationId");
                    if(!server.ok||!conversation.ok||!id(server.value)||!id(conversation.value)){
                        cursor.dirty=true;row.truncated=true;partial("CACHE_FIELD_UNVERIFIED");continue;
                    }
                    if(conversation.value!==cursor.key){cursor.dirty=true;row.truncated=true;partial("CACHE_CONVERSATION_CONFLICT");continue;}
                    row.messages.push({observed_server_id:server.value,conversation_id:conversation.value});
                }
                if(cursor.remaining===0){state.active.splice(index,1);state.finished++;}
                else{processedPrefix.push(cursor);index++;}
                if(row.truncated)partial("CACHE_SAMPLE_TRUNCATED");
            }
            finalizing=true;
            const after=source();
            if(!sameSource(after)){state.needsReset=true;return fail(after?"CACHE_FIELD_UNVERIFIED":"CACHE_NOT_READY");}
            if(size(state.map)!==result.total_groups||result.total_groups!==state.target)partial("CACHE_SAMPLE_TRUNCATED");
            scan();
            if(!result.scan.finished)partial("CACHE_SWEEP_IN_PROGRESS");
            else if(!completeBatch)partial("CACHE_SAMPLE_TRUNCATED");
            result.status=result.truncated?"CACHE_PARTIAL":"CACHE_READ";
            return result;
        }catch(error){
            if(error===BAD_CURSOR)return fail("CACHE_CURSOR_UNVERIFIED");
            if(state&&error!==EXHAUSTED)state.needsReset=true;
            if(error!==EXHAUSTED)return fail(error===SOURCE_CHANGED?"CACHE_FIELD_UNVERIFIED":"CACHE_READ_FAILED");
            if(result.groups.length)result.groups[result.groups.length-1].truncated=true;
            if(state&&processedPrefix.length&&processedPrefix.length<state.active.length){
                const rotated=[];
                for(let i=processedPrefix.length;i<state.active.length;i++)rotated.push(state.active[i]);
                for(let i=0;i<processedPrefix.length;i++)rotated.push(state.active[i]);
                state.active=rotated;
            }
            finalizing=true;
            try{
                if(!state||!state.hasPass||!sameSource(source())){
                    if(state)state.needsReset=true;
                    return fail("CACHE_FIELD_UNVERIFIED");
                }
            }catch(_){if(state)state.needsReset=true;return fail("CACHE_FIELD_UNVERIFIED");}
            scan();partial("CACHE_SWEEP_IN_PROGRESS");result.status=state&&state.hasPass?"CACHE_PARTIAL":"UNVERIFIED";
            return result;
        }
    }
})
