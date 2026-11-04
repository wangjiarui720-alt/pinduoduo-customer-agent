function (cfg, mode, payload, candidate, readSnapshot) {
    "use strict";
    const key="__jveNativeTwoPhaseV1";
    const fields=["shop_id","operator_id","customer_id","conversation_id"];
    const composerSelector="#im-input-box textarea[class*='inputArea_']";
    const sendSelector="#im-input-box div.xyr2h3Spq6gTVjER_ECV.nADeEUpSWFT1d_qFhP8r";
    const own=(object,property)=>{
        if(!object||(typeof object!=="object"&&typeof object!=="function"))return undefined;
        const descriptor=Object.getOwnPropertyDescriptor(object,property);
        return descriptor&&Object.prototype.hasOwnProperty.call(descriptor,"value")?descriptor.value:undefined;
    };
    const visible=node=>node&&node.isConnected!==false&&node.getClientRects().length>0&&
        getComputedStyle(node).display!=="none"&&getComputedStyle(node).visibility!=="hidden";
    const all=selector=>Array.from(document.querySelectorAll(selector)).filter(visible);
    const props=node=>{
        // React DOM commits current host props separately from the DOM's
        // cached Fiber pointer, which may identify the previous alternate.
        // Match getFiberCurrentPropsFromNode, without invoking any getter or
        // falling back to unverified Fiber.memoizedProps when absent.
        const keys=Object.getOwnPropertyNames(node).filter(name=>/^__reactProps\$/.test(name));
        return keys.length===1?own(node,keys[0]):undefined;
    };
    const response=(status,operationId,diagnostics=[],extra={})=>({status,operation_id:operationId,
        submitted:status==="SENT_UNVERIFIED",confirmed:false,diagnostics,...extra});
    const blocked=(operationId,reason)=>response("BLOCKED",operationId,[reason]);
    const routeOK=cfg.platform==="douyin"&&location.protocol==="https:"&&location.hostname==="im.jinritemai.com"&&
        (!location.port||location.port==="443")&&location.pathname.replace(/\/$/,"")==="/pc_seller_v2/main/workspace";
    if(!routeOK)return blocked("","PAGE_ROUTE_MISMATCH");
    let state=own(window,key);
    if(!state&&mode==="prepare") {
        state={version:1,operations:new Map(),used:new Set()};
        Object.defineProperty(window,key,{value:state,writable:false,enumerable:false,configurable:false});
    }
    if(!state||state.version!==1||!(state.operations instanceof Map)||!(state.used instanceof Set))
        return mode==="abort"?response("ABORTED",String(payload),["OPERATION_NOT_FOUND"],{cleared:false}):blocked("","OPERATION_STATE_UNAVAILABLE");
    const sameTarget=(current,operation)=>current.platform===operation.expected.platform&&
        fields.every(field=>current.identity[field]===operation.expected.identity[field])&&
        current.baseline.document_epoch===operation.expected.baseline.document_epoch;
    // Input can resize the editor and recycle historical DOM bubbles. Compare
    // the ordered native model IDs and latest incoming content, not the visible
    // history window. Any model append/removal/reorder still cancels the send.
    const sameBaseline=(current,operation)=>{
        const before=operation.expected.baseline,after=current.baseline;
        return sameTarget(current,operation)&&Array.isArray(before.model_message_ids)&&
            Array.isArray(after.model_message_ids)&&
            JSON.stringify(after.model_message_ids)===JSON.stringify(before.model_message_ids)&&
            ["model_count","tail_server_id","latest_inbound_id","latest_inbound_text","latest_inbound_kind"]
                .every(field=>after[field]===before[field])&&
            current.at_latest===true&&current.account_identity_verified===true;
    };
    const controls=()=>{
        const composers=all(composerSelector),buttons=all(sendSelector),boxes=all("#im-input-box");
        return composers.length===1&&buttons.length===1&&boxes.length===1
            ?{composer:composers[0],button:buttons[0],box:boxes[0]}:null;
    };
    const editable=node=>node&&node.tagName==="TEXTAREA"&&!node.disabled&&!node.readOnly;
    const setText=(composer,text)=>{
        const setter=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value").set;
        setter.call(composer,text);
        composer.dispatchEvent(new Event("input",{bubbles:true}));
    };
    const clearOwnDraft=operation=>{
        const current=readSnapshot(cfg,"snapshot"),nodes=controls();
        if(sameTarget(current,operation)&&nodes&&nodes.composer===operation.composer&&
            nodes.box===operation.box&&editable(operation.composer)&&operation.composer.value===operation.candidate) {
            setText(operation.composer,operation.originalValue);return true;
        }
        return false;
    };
    const markBlocked=(operation,reason)=>{
        operation.status="BLOCKED";
        return blocked(operation.id,reason);
    };
    if(mode==="prepare") {
        const id=payload&&payload.operation_id;
        if(!/^[0-9a-f]{32}$/.test(id||""))return blocked("","OPERATION_ID_INVALID");
        const now=Date.now();
        if(!Number.isFinite(cfg.issued_ms)||!Number.isFinite(cfg.expires_ms)||cfg.expires_ms-cfg.issued_ms!==5000||
            now<cfg.issued_ms-1000||now>cfg.expires_ms)return blocked(id,"SEND_PREPARE_LEASE_EXPIRED");
        if(state.used.has(id))return blocked(id,"SEND_PREPARE_ALREADY_CONSUMED");
        if(cfg.profile.read_only===true||cfg.profile.allow_send!==true||cfg.profile.send_protocol!=="two_phase_react")
            return blocked(id,"NATIVE_SEND_NOT_APPROVED");
        const before=readSnapshot(cfg,"snapshot");
        const operation={id,expected:payload.expected,candidate,issued:cfg.issued_ms,expires:cfg.expires_ms,status:"PREPARING"};
        if(!operation.expected||!before.replyable||!sameBaseline(before,operation))return blocked(id,"SEND_PREPARE_CONTEXT_CHANGED");
        const nodes=controls();
        if(!nodes||!editable(nodes.composer)||nodes.composer.value!==""||
            own(props(nodes.composer),"value")!==""||typeof own(props(nodes.button),"onClick")!=="function")
            return blocked(id,"SEND_PREPARE_MANUAL_INPUT_OR_CONTROL_CHANGED");
        if(typeof candidate!=="string"||!candidate.trim()||candidate.length>800||candidate.includes("\u0000"))
            return blocked(id,"SEND_TEXT_INVALID");
        if(Array.from(state.operations.values()).some(item=>["PREPARING","PREPARED"].includes(item.status)&&Date.now()<=item.expires))
            return blocked(id,"ANOTHER_SEND_PREPARED");
        operation.composer=nodes.composer;operation.button=nodes.button;operation.box=nodes.box;operation.originalValue="";
        for(const [previousId,previous]of state.operations)if(previous.expires<now&&
            !["PREPARING","PREPARED"].includes(previous.status)) {
            state.operations.delete(previousId);state.used.delete(previousId);
        }
        state.used.add(id);state.operations.set(id,operation);
        try {
            setText(operation.composer,candidate);
            const after=readSnapshot(cfg,"snapshot"),current=controls();
            if(!sameBaseline(after,operation)||after.attachments_present||!current||current.composer!==operation.composer||
                current.button!==operation.button||current.box!==operation.box||operation.composer.value!==candidate) {
                operation.status="BLOCKED";
                try{clearOwnDraft(operation);}catch(_){}
                return blocked(id,"SEND_PREPARE_CHANGED_AFTER_INPUT");
            }
            operation.status="PREPARED";
            return response("PREPARED",id,[],{expires_ms:operation.expires});
        } catch(_) {
            operation.status="BLOCKED";
            try{clearOwnDraft(operation);}catch(_){}
            return blocked(id,"SEND_PREPARE_INPUT_FAILED");
        }
    }
    const id=String(payload||""),operation=state.operations.get(id);
    if(!operation)return mode==="abort"?response("ABORTED",id,["OPERATION_NOT_FOUND"],{cleared:false}):blocked(id,"OPERATION_NOT_FOUND");
    if(operation.status==="DISPATCHED")return response("SENT_UNVERIFIED",id,["SEND_DISPATCH_ALREADY_CONSUMED"]);
    if(mode==="abort") {
        if(operation.status==="ABORTED")return response("ABORTED",id,[],{cleared:false});
        operation.status="ABORTED";
        let cleared=false;try{cleared=clearOwnDraft(operation);}catch(_){}
        return response("ABORTED",id,[],{cleared});
    }
    if(mode!=="commit"||operation.status!=="PREPARED")return blocked(id,"OPERATION_NOT_PREPARED");
    if(cfg.profile.read_only===true||cfg.profile.allow_send!==true||cfg.profile.send_protocol!=="two_phase_react")
        return markBlocked(operation,"NATIVE_SEND_NOT_APPROVED");
    if(Date.now()>operation.expires) {
        operation.status="EXPIRED";try{clearOwnDraft(operation);}catch(_){}
        return blocked(id,"SEND_COMMIT_LEASE_EXPIRED");
    }
    const current=readSnapshot(cfg,"snapshot"),nodes=controls();
    if(!sameBaseline(current,operation)||!nodes||nodes.composer!==operation.composer||
        nodes.button!==operation.button||nodes.box!==operation.box||!editable(operation.composer)||
        operation.composer.value!==operation.candidate||current.attachments_present)
        return markBlocked(operation,"SEND_COMMIT_CONTEXT_CHANGED");
    const issues=current.diagnostics.filter(code=>code!=="MANUAL_INPUT_PRESENT");
    if(issues.length||!current.send_enabled||typeof own(props(operation.button),"onClick")!=="function")
        return markBlocked(operation,"SEND_COMMIT_GUARD_FAILED");
    const controlled=own(props(operation.composer),"value");
    if(controlled!==operation.candidate) {
        return controlled===operation.originalValue?response("WAITING_FOR_REACT",id)
            :markBlocked(operation,"REACT_CONTROLLED_DRAFT_CHANGED");
    }
    if(Date.now()<operation.issued-1000||Date.now()>operation.expires) {
        operation.status="EXPIRED";try{clearOwnDraft(operation);}catch(_){}
        return blocked(id,"SEND_COMMIT_LEASE_EXPIRED");
    }
    // All checks are synchronous in this renderer turn. Consume before click:
    // an exception or missing callback cannot authorize retrying the operation.
    operation.status="DISPATCHED";
    try {
        operation.button.click();
        return response("SENT_UNVERIFIED",id,[],{before:operation.expected,after:readSnapshot(cfg,"snapshot")});
    } catch(_) {
        return response("SENT_UNVERIFIED",id,["SEND_DISPATCH_UNCERTAIN"],{before:operation.expected});
    }
}
