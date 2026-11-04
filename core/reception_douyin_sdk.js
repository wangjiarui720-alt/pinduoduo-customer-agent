function (cfg, mode, readSnapshot) {
    "use strict";
    // Capability discovery only. No service/app function, module factory,
    // getter, webpack hook, event or send operation is invoked or installed.
    const result={schema_version:1,platform:"douyin",readonly:true,values_redacted:true,capability_only:true,
        send_implemented:false,available:false,status:"unavailable",route:"",service_path:"",
        candidate_count:0,candidates:[],identity_check:"not_requested",diagnostics:[],
        scan:{objects:0,data_members:0,map_entries:0,accessors_rejected:0,budget_exhausted:false}};
    const warn=code=>{if(!result.diagnostics.includes(code))result.diagnostics.push(code);};
    if(mode!=="probe") {result.status="blocked";warn("SDK_PROBE_ONLY");return result;}
    if(!cfg||cfg.platform!=="douyin"||location.protocol!=="https:"||location.hostname!=="im.jinritemai.com"||
        (location.port&&location.port!=="443")||location.pathname.replace(/\/$/,"")!=="/pc_seller_v2/main/workspace") {
        result.status="blocked";warn("SDK_OFFICIAL_WORKSPACE_REQUIRED");return result;
    }
    if(typeof readSnapshot==="function") {
        let account;
        try {account=readSnapshot(cfg,"account_identity");}catch(_){account=null;}
        result.identity_check=account&&account.account_identity_verified===true&&
            Array.isArray(account.account_diagnostics)&&account.account_diagnostics.length===0?"verified":"unverified";
        if(result.identity_check!=="verified") {result.status="blocked";warn("SDK_ACCOUNT_IDENTITY_UNVERIFIED");return result;}
    }
    const LIMIT={objects:600,members:5000,entries:300,ownKeys:160,depth:3,prototype:4,candidates:8};
    const seen=new Set(),owners=new Map();
    const object=value=>!!value&&(typeof value==="object"||typeof value==="function");
    const own=(value,key)=>{
        if(!object(value))return {kind:"missing"};
        try {
            const descriptor=Object.getOwnPropertyDescriptor(value,key);
            if(!descriptor)return {kind:"missing"};
            if(!Object.prototype.hasOwnProperty.call(descriptor,"value")) {
                result.scan.accessors_rejected++;return {kind:"accessor"};
            }
            return {kind:"data",value:descriptor.value};
        }catch(_){warn("SDK_DESCRIPTOR_UNAVAILABLE");return {kind:"opaque"};}
    };
    const namedMethod=(value,name)=>{
        let current=value;
        for(let depth=0;object(current)&&depth<=LIMIT.prototype;depth++) {
            const descriptor=own(current,name);
            // An own accessor shadows inherited data; never read through it.
            if(descriptor.kind!=="missing")return {kind:descriptor.kind,
                is_function:descriptor.kind==="data"&&typeof descriptor.value==="function",prototype_depth:depth};
            if(depth===LIMIT.prototype)break;
            try {current=Object.getPrototypeOf(current);}catch(_){warn("SDK_PROTOTYPE_UNAVAILABLE");return {kind:"opaque"};}
        }
        return {kind:"missing",is_function:false};
    };
    const safeSegment=key=>/^[A-Za-z_$][A-Za-z0-9_$]{0,50}$/.test(key)&&
        !/\d{5,}|[0-9a-fA-F]{24,}|cookie|token|secret|password|credential/i.test(key)?key:"member";
    const exhaust=()=>{result.scan.budget_exhausted=true;};
    const candidate=(value,path)=>{
        const send=namedMethod(value,"sendText");
        if(!send.is_function)return;
        let companion=null;
        for(const name of ["checkCanSendMessage","sendTextByRobot","sendImage","pullMessagesByConversationId"]) {
            const found=namedMethod(value,name);
            if(found.is_function){companion={name,prototype_depth:found.prototype_depth};break;}
        }
        // The original bridge also accepts a truthy pigeonIM marker. That is
        // insufficient to prove this modern positional sendText service route.
        if(!companion)return;
        const existing=owners.get(value);
        if(existing){if(existing.alias_paths.length<4&&!existing.alias_paths.includes(path))existing.alias_paths.push(path);return;}
        if(owners.size>=LIMIT.candidates){exhaust();return;}
        owners.set(value,{path,alias_paths:[path],send_text_prototype_depth:send.prototype_depth,
            companion_method:companion.name,companion_prototype_depth:companion.prototype_depth});
    };
    const inspect=(value,path,depth)=>{
        if(!object(value))return;
        candidate(value,path);
        if(seen.has(value)||depth>LIMIT.depth)return;
        seen.add(value);
        if(result.scan.objects>=LIMIT.objects){exhaust();return;}
        result.scan.objects++;
        let keys;
        try {keys=Object.getOwnPropertyNames(value);}catch(_){warn("SDK_MEMBERS_UNAVAILABLE");return;}
        if(keys.length>LIMIT.ownKeys)exhaust();
        for(const key of keys.slice(0,LIMIT.ownKeys)) {
            if(!/im|pigeon|message|service|sdk|instance|model/i.test(key)||
                /cookie|token|secret|password|credential/i.test(key))continue;
            if(result.scan.data_members>=LIMIT.members){exhaust();break;}
            const member=own(value,key);
            if(member.kind!=="data")continue;
            result.scan.data_members++;
            if(depth<LIMIT.depth)inspect(member.value,path+"."+safeSegment(key),depth+1);
        }
    };
    const instanceMap=(value,path)=>{
        if(!object(value))return;
        let native=false;
        try {Map.prototype.has.call(value,null);native=true;}catch(_){}
        if(native) {
            let index=0;
            for(const entry of Map.prototype.entries.call(value)) {
                if(index>=LIMIT.entries){exhaust();break;}
                // Never serialize the real key, including service/cache IDs.
                result.scan.map_entries++;
                inspect(entry[1],path+".entry["+(index++)+"]",0);
            }
            return;
        }
        let keys;
        try {keys=Object.getOwnPropertyNames(value);}catch(_){warn("SDK_INSTANCE_MAP_UNAVAILABLE");return;}
        if(keys.length>LIMIT.entries)exhaust();
        for(const [index,key]of keys.slice(0,LIMIT.entries).entries()) {
            const entry=own(value,key);
            if(entry.kind!=="data")continue;
            result.scan.map_entries++;
            inspect(entry.value,path+".member["+index+"]",0);
        }
    };
    try {
        const mera=own(window,"Mera");
        if(mera.kind==="data") {
            const master=own(mera.value,"meraMaster");
            if(master.kind==="data")inspect(master.value,"window.Mera.meraMaster",0);
            const instances=own(mera.value,"instanceMap");
            if(instances.kind==="data")instanceMap(instances.value,"window.Mera.instanceMap");
        }
        for(const name of ["pigeonIMSDK","__pigeonIMSDK","im"]) {
            const root=own(window,name);
            if(root.kind==="data")inspect(root.value,"window."+name,0);
        }
    }catch(_){warn("SDK_DISCOVERY_FAILED");}
    result.candidate_count=owners.size;
    result.candidates=Array.from(owners.values());
    if(result.scan.budget_exhausted){result.status="scan_incomplete";warn("SDK_DISCOVERY_BUDGET_EXHAUSTED");}
    else if(result.diagnostics.length){result.status="unverified";}
    else if(owners.size>1){result.status="ambiguous";warn("SDK_MULTIPLE_SERVICE_OWNERS");}
    else if(owners.size===1) {
        result.available=true;result.status="available";result.route="modern_im_sendText";
        result.service_path=result.candidates[0].path;
    } else {result.status="missing";warn("SDK_MODERN_SERVICE_NOT_FOUND");}
    if(result.scan.accessors_rejected)warn("SDK_ACCESSORS_NOT_READ");
    return result;
}
