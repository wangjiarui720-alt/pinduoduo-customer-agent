/* Read-only, same-origin server-history confirmation for an existing attempt.
 * No credentials leave the logged-in page. Never dispatches or retries a send.
 * Qt polls synchronously; the bounded fetch stores its result for the next poll.
 */
(function(expected,text,readAccount){
    'use strict';
    const buyerVideo=/*pdd_buyer_video*/(()=>false);
    // 2026-11-19 每个卡点出口带原因码（PDD_OFFICIAL_HISTORY_PENDING:<reason>），
    // host 侧 confirm_outbound 原样透传——此前 pending 被吞成
    // CONFIRMATION_CONTEXT_CHANGED，发送后 45 秒核验失败无从定位。
    const pending=(reason)=>({schema_version:1,platform:'pinduoduo',adapter_verified:true,
        diagnostics:['PDD_OFFICIAL_HISTORY_PENDING'+(reason?':'+reason:'')],replyable:false});
    const id=v=>(typeof v==='number'&&Number.isSafeInteger(v))?String(v):typeof v==='string'?v:'';
    const validId=v=>typeof v==='string'&&v.length>0&&v.length<=256&&v===v.trim()&&!/[\x00-\x20]/.test(v)&&!/^(0|null|undefined)$/.test(v);
    const timestamp=v=>(typeof v==='number'||typeof v==='string'&&/^\d{1,16}$/.test(v))&&Number.isSafeInteger(Number(v))&&Number(v)>0?Number(v):NaN;
    const sameFields=(a,b)=>a&&b&&JSON.stringify(Object.keys(a).sort())===JSON.stringify(Object.keys(b).sort())&&
        Object.keys(a).every(key=>JSON.stringify(a[key])===JSON.stringify(b[key]));
    const route=()=>location.protocol==='https:'&&location.hostname==='mms.pinduoduo.com'&&
        (!location.port||location.port==='443')&&location.pathname==='/chat-merchant/index.html';
    const sameAccount=()=>{const a=readAccount();return route()&&a.account_identity_verified===true&&
        a.account_diagnostics.length===0&&a.identity.shop_id===expected.identity.shop_id&&
        a.identity.operator_id===expected.identity.operator_id&&String(performance.timeOrigin)===expected.baseline.document_epoch;};
    try{
        if(!expected?.identity||!expected?.baseline||typeof text!=='string'||!text.trim()||!sameAccount())return pending('ACCOUNT_OR_ROUTE');
        const attempts=window.__duoduo_pdd_send_attempts_v1__;
        if(!(attempts instanceof Map)||attempts.size>4096)return pending('NO_ATTEMPTS');
        const matches=[...attempts.values()].filter(a=>a&&a.status==='submitted'&&a.text===text&&
            sameFields(a.identity,expected.identity)&&sameFields(a.baseline,expected.baseline));
        if(matches.length!==1)return pending('ATTEMPT_NOT_FOUND:'+matches.length);
        const attempt=matches[0],age=Date.now()-attempt.submitted_at;
        if(!Number.isFinite(age)||age<0||age>20000)return pending('ATTEMPT_EXPIRED');
        const conv=expected.identity.conversation_id,shop=expected.identity.shop_id;
        const selectedIds=()=>[...new Set([...document.querySelectorAll('.chat-item-box')]
            .filter(n=>/active|selected|current/i.test(n.className||''))
            .map(n=>String(n.getAttribute('data-random')).split('-')[0]))];
        const active=selectedIds();
        if(active.length!==1||active[0]!==conv)return pending('CONVERSATION_NOT_SELECTED');
        const records=document.querySelector('#app')?.__vue__?.$store?.state?.chatList;
        const found=Array.isArray(records)?records.filter(r=>id(r.userInfo?.uid)===conv):[];
        if(found.length!==1)return pending('CONVERSATION_NOT_IN_STORE');
        const m=found[0].lastMessage;
        const baseline=new Set([...(expected.baseline.message_ids||[]),...(expected.baseline.model_message_ids||[])]);
        // The cache may still hold the inbound or an incomplete optimistic
        // echo. It is neither a prerequisite nor proof of server delivery.
        if(m?.from?.role==='mall_cs'&&(m.is_aut===1||
            (validId(id(m.to?.uid))&&id(m.to.uid)!==conv)))return pending();
        const currentStillMatches=()=>{
            const selected=selectedIds();
            const list=document.querySelector('#app')?.__vue__?.$store?.state?.chatList;
            return sameAccount()&&Array.isArray(list)&&list.includes(found[0])&&found[0].lastMessage===m&&
                selected.length===1&&selected[0]===conv;
        };
        if(attempt.history?.snapshot&&currentStillMatches())return attempt.history.snapshot;
        if(attempt.history?.busy||attempt.history?.reads>=12||Date.now()<(attempt.history?.next_at||0))
            return pending(attempt.history?.last_reason||'THROTTLED');
        const reads=(attempt.history?.reads||0)+1;
        const state=attempt.history={busy:true,reads,next_at:Date.now()+(reads<=3?500:1500)};
        const requestId=Date.now(),abort=new AbortController(),timer=setTimeout(()=>abort.abort(),2000);
        fetch('/plateau/chat/list',{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store',signal:abort.signal,
            headers:{'Content-Type':'application/json'},body:JSON.stringify({client:'WEB',data:{cmd:'list',request_id:requestId,
                // 2026-11-19 size 11→30：买家在我方回复后继续追问会把触发消息
                // 挤出 11 条窗口 → incoming 恒匹配失败 → 永久 pending → 45 秒
                // confirm 超时 → 店铺 STOP_UNVERIFIED。放宽到 30 条。
                list:{with:{role:'user',id:conv},start_msg_id:null,start_index:0,size:30},notUpdateUnreplyTs:true}})})
        .then(async response=>{
            if(response.status!==200){state.last_reason='HTTP_'+response.status;return;}
            const raw=await response.json(),data=raw?.result;
            if(!currentStillMatches()||Date.now()-attempt.submitted_at>20000||raw?.success!==true||data?.response!=='list'||
                data?.result!=='ok'||id(data.request_id)!==String(requestId)||
                [raw,data].some(v=>v.error_code!==undefined&&v.error_code!==0)||!Array.isArray(data.messages)||data.messages.length>30)
                {state.last_reason='RESPONSE_INVALID';return;}
            const rows=data.messages,sourceId=expected.baseline.latest_inbound_id;
            const incoming=rows.filter(r=>id(r?.msg_id)===sourceId);
            if(incoming.length!==1){state.last_reason='SOURCE_NOT_IN_WINDOW:'+incoming.length;return;}
            const outgoing=rows.filter(r=>validId(id(r?.msg_id))&&!baseline.has(id(r.msg_id))&&
                r.type===0&&r.content===text&&r.from?.role==='mall_cs'&&id(r.from.mall_id)===shop&&
                id(r.from.uid)===shop&&r.to?.role==='user'&&id(r.to.uid)===conv&&r.manual_reply===1&&r.is_aut===0&&
                rows.indexOf(r)<rows.indexOf(incoming[0]));
            if(outgoing.length!==1||incoming.length!==1){state.last_reason='REPLY_NOT_IN_WINDOW:'+outgoing.length;return;}
            const sent=outgoing[0],source=incoming[0],server=id(sent.msg_id);
            const image=expected.baseline.latest_inbound_kind==='image';
            const video=expected.baseline.latest_inbound_kind==='video';
            const sourceBody=image?expected.baseline.latest_inbound_image_url:expected.baseline.latest_inbound_text;
            if(rows.filter(r=>id(r?.msg_id)===server).length!==1){state.last_reason='SERVER_ID_DUP';return;}
            if(sent.type!==0||sent.content!==text||sent.from?.role!=='mall_cs'||id(sent.from.mall_id)!==shop||
                id(sent.from.uid)!==shop||!validId(id(sent.from.csid))||sent.to?.role!=='user'||id(sent.to.uid)!==conv||
                sent.manual_reply!==1||sent.is_aut!==0||(video?!buyerVideo(source):source.type!==(image?1:0))||source.from?.role!=='user'||id(source.from.uid)!==conv||
                (video?sourceBody!=='[视频]':source.content!==sourceBody)||source.to?.role!=='mall_cs'||
                (id(source.to.mall_id)!==shop&&id(source.to.uid)!==shop)||rows.indexOf(sent)>=rows.indexOf(source))
                {state.last_reason='RECORD_MISMATCH';return;}
            // Independent history must establish a reply newer than the inbound.
            if(id(sent.pre_msg_id)!==sourceId&&(image||video||!(timestamp(sent.ts)>timestamp(source.ts)))){state.last_reason='ORDER_MISMATCH';return;}
            const snapshot=JSON.parse(JSON.stringify(expected));
            snapshot.messages=[{...expected.latest_inbound},{message_id:server,id_kind:'platform',direction:'outbound',
                conversation_id:conv,text,kind:'text'}];
            snapshot.latest_message=snapshot.messages[1];snapshot.latest_inbound=snapshot.messages[0];
            snapshot.baseline={document_epoch:expected.baseline.document_epoch,message_ids:[sourceId,server],
                latest_message_id:server,latest_inbound_id:sourceId,latest_inbound_text:expected.baseline.latest_inbound_text,
                latest_inbound_kind:expected.baseline.latest_inbound_kind};
            if(image)snapshot.baseline.latest_inbound_image_url=sourceBody;
            snapshot.replyable=false;snapshot.diagnostics=[];snapshot.render_pending=false;
            snapshot.observation_source='official_pdd_history';
            snapshot.delivery_evidence={source:'same_origin_fresh_history',account_verified:true,
                request_correlated:true,submitted_attempt_matched:true,outbound_id:server,inbound_id:sourceId};
            state.snapshot=snapshot;
        }).catch(()=>{state.last_reason='FETCH_ERROR';}).finally(()=>{clearTimeout(timer);state.busy=false;});
        return pending('FETCHING');
    }catch(_){return pending('SCRIPT_ERROR');}
})
